"""Completion through the API (Part B): check-offs without re-planning, Undo, uncheck, Log time and Pull in."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient

from mycal import FlexPreset, Item, SolverSettings, WorkFrame, api, planner, store
from mycal.checkins import CHECK_IN_GRACE

pytestmark = pytest.mark.usefixtures("conn")

LA = "America/Los_Angeles"
ZONE = ZoneInfo(LA)
WEEK = "2026-11-16"


def local(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=ZONE).astimezone(UTC)


class Clock:
    def __init__(self) -> None:
        self.moment = local(15, 12)  # Sunday noon, the day before the week

    def __call__(self) -> datetime:
        return self.moment


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(api, "now", clock)
    conn = store.connect()
    store.save_settings(conn, SolverSettings(LA))
    store.put_work_frame(conn, WorkFrame("Weekdays", [0, 1, 2, 3, 4], time(9), time(18), LA))
    return clock


@pytest.fixture
def client(clock: Clock) -> Iterator[TestClient]:
    yield TestClient(app=api.app)


def lab(in_order: bool = True) -> dict:
    """Due Fri Nov 20 at 5pm: a 2h design, then 3h to build in 30m to 90m sessions, and 1h to write up."""
    return {
        "title": "Lab report",
        "deadline_date": "2026-11-20",
        "deadline_time": "17:00:00",
        "in_order": in_order,
        "subtasks": [
            {"title": "Design", "estimate_min": 120},
            {"title": "Build", "estimate_min": 180, "min_chunk_min": 30, "max_chunk_min": 90},
            {"title": "Write up", "estimate_min": 60},
        ],
    }


def ok(response) -> dict:  # type: ignore[no-untyped-def]
    assert response.status_code in (200, 201), response.text
    return response.json()


def week(client: TestClient) -> dict:
    return ok(client.get(f"/api/weeks/{WEEK}"))


def blocks_of(shown: dict, title: str) -> list[dict]:
    return sorted((b for b in shown["blocks"] if b["title"] == title), key=lambda b: b["start"])


def subtask_named(client: TestClient, title: str) -> dict:
    [project] = ok(client.get("/api/projects"))
    return next(s for s in project["subtasks"] if s["title"] == title)


def spans(shown: dict, besides: set[str] = frozenset()) -> dict[str, tuple[str, str]]:  # type: ignore[assignment]
    return {b["id"]: (b["start"], b["end"]) for b in shown["blocks"] if b["id"] not in besides}


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def minutes(block: dict) -> int:
    return (when(block["end"]) - when(block["start"])) // timedelta(minutes=1)


def set_up(client: TestClient, in_order: bool = True) -> dict:
    ok(client.post(f"/api/projects?week={WEEK}", json=lab(in_order)))
    return week(client)


# A session checked off


def test_a_future_session_checked_off_moves_back_and_nothing_else_moves(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)  # Monday 8am, before work starts

    shown = ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))

    [done] = [b for b in shown["blocks"] if b["id"] == last["id"]]
    assert (done["status"], done["early"], done["done_min"]) == ("done", True, minutes(last))
    assert when(done["end"]) == local(16, 8)  # the latest free stretch ending by now
    assert spans(shown, {last["id"]}) == spans(before, {last["id"]})  # no re-plan
    assert shown["undo"] == "Checked off Build"
    assert shown["freed"]["spans"] == [{"start": last["start"], "end": last["end"]}]
    assert shown["freed"]["minutes"] == minutes(last)
    assert not subtask_named(client, "Build")["done"]


def test_the_last_of_a_subtasks_work_marks_it_done(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    [session] = blocks_of(before, "Write up")
    clock.moment = when(session["end"])

    shown = ok(client.post(f"/api/blocks/{session['id']}/check-in?week={WEEK}", json={"answer": "yes"}))

    assert shown["undo"] == "Marked Write up done"
    assert shown["freed"] is None  # it ended on time: nothing freed
    line = subtask_named(client, "Write up")
    assert line["done"] and when(line["completed_at"]) == clock.moment


def test_finished_the_whole_subtask_removes_its_sessions_ahead(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    first, *rest = blocks_of(before, "Build")
    assert rest, "the 3h build gets more than one session"
    clock.moment = when(first["end"])

    shown = ok(client.post(f"/api/blocks/{first['id']}/check-in?week={WEEK}", json={"answer": "yes", "finish": True}))

    assert [b["id"] for b in blocks_of(shown, "Build")] == [first["id"]]
    assert shown["freed"]["minutes"] == sum(minutes(b) for b in rest)
    assert subtask_named(client, "Build")["done"]
    assert ok(client.get("/api/check-ins")) == []


def test_finishing_is_only_for_a_subtask_and_with_yes(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    [session] = blocks_of(before, "Write up")
    clock.moment = when(session["end"])
    response = client.post(f"/api/blocks/{session['id']}/check-in?week={WEEK}", json={"answer": "no", "finish": True})
    assert response.status_code == 422


# Undo


def test_undo_puts_back_exactly_what_a_check_off_changed(client: TestClient, clock: Clock) -> None:
    planned = set_up(client)
    first, *rest = blocks_of(planned, "Build")
    clock.moment = when(first["end"])
    [design] = blocks_of(planned, "Design")  # answered, so the 4-hour rule leaves the plan alone
    ok(client.post(f"/api/blocks/{design['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    before = week(client)
    ok(client.post(f"/api/blocks/{first['id']}/check-in?week={WEEK}", json={"answer": "yes", "finish": True}))

    finished = subtask_named(client, "Build")
    assert finished["completed_at"] is not None and blocks_of(week(client), "Build")[1:] == []

    shown = ok(client.post(f"/api/undo?week={WEEK}"))

    assert spans(shown) == spans(before)  # the deleted sessions are back, same ids, same slots
    assert [b["id"] for b in blocks_of(shown, "Build")] == [b["id"] for b in [first, *rest]]
    assert [b["status"] for b in blocks_of(shown, "Build")] == ["planned"] * (1 + len(rest))
    line = subtask_named(client, "Build")
    assert (line["completed_at"], line["done"]) == (None, False)
    assert [c["block_id"] for c in ok(client.get("/api/check-ins"))] == [first["id"]]  # its check-in asks again
    assert client.post(f"/api/undo?week={WEEK}").status_code == 409  # only once


def test_undo_is_refused_once_what_it_changed_changed_again(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)
    ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    conn = store.connect()
    [moved] = [b for b in store.list_blocks(conn) if b.id == UUID(last["id"])]
    store.put_blocks(conn, [moved.__class__(**{**{f: getattr(moved, f) for f in moved.__slots__}, "actual_min": 30})])

    response = client.post(f"/api/undo?week={WEEK}")

    assert (response.status_code, response.json()["detail"]) == (409, api.UNDO_CHANGED)


def test_undo_is_not_blocked_by_planning_elsewhere(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)
    ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    ok(client.get("/api/weeks/2026-11-30"))  # a week planned for the first time moves the data version

    assert client.post(f"/api/undo?week={WEEK}").status_code == 200


def test_a_check_off_and_its_undo_never_solve(
    client: TestClient, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)
    store.clear_plans(store.connect())  # the viewed week has no stored plan: viewing it would plan it
    solves: list[int] = []
    real = planner.solve
    monkeypatch.setattr(planner, "solve", lambda *a, **k: solves.append(1) or real(*a, **k))

    shown = ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    back = ok(client.post(f"/api/undo?week={WEEK}"))

    assert solves == []
    assert spans(back) == spans(before)
    assert spans(shown, {last["id"]}) == spans(before, {last["id"]})  # the week as stored


def test_undo_is_refused_once_the_freed_time_was_filled(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)
    ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    # A re-plan (say, after a check-in that went unanswered) puts other work in the freed time.
    conn = store.connect()
    [design] = [b for b in store.list_blocks(conn) if str(b.id) == blocks_of(before, "Design")[0]["id"]]
    fields = {f: getattr(design, f) for f in design.__slots__}
    store.put_blocks(conn, [design.__class__(**{**fields, "start": when(last["start"]), "end": when(last["end"])})])

    response = client.post(f"/api/undo?week={WEEK}")

    assert (response.status_code, response.json()["detail"]) == (409, api.UNDO_FILLED)


def test_undo_puts_back_what_already_shared_the_time(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)
    conn = store.connect()
    # Something already overlapped the session before the check-off (a fixed event added over it).
    [design] = [b for b in store.list_blocks(conn) if str(b.id) == blocks_of(before, "Design")[0]["id"]]
    fields = {f: getattr(design, f) for f in design.__slots__}
    store.put_blocks(conn, [design.__class__(**{**fields, "start": when(last["start"]), "end": when(last["end"])})])
    ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))

    assert client.post(f"/api/undo?week={WEEK}").status_code == 200


def test_undo_is_refused_after_ten_minutes(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)
    ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    clock.moment += api.UNDO_FOR + timedelta(minutes=1)

    response = client.post(f"/api/undo?week={WEEK}")

    assert (response.status_code, response.json()["detail"]) == (409, api.UNDO_TOO_LATE)


# A subtask done as a whole, and unchecked


def test_the_projects_checkbox_marks_a_subtask_done_and_offers_the_next(client: TestClient) -> None:
    before = set_up(client)
    build = subtask_named(client, "Build")

    shown = ok(client.post(f"/api/items/{build['id']}/complete?week={WEEK}"))

    assert blocks_of(shown, "Build") == []
    assert spans(shown) == {k: v for k, v in spans(before).items() if k not in {b["id"] for b in blocks_of(before, "Build")}}
    assert shown["freed"]["minutes"] == 180
    assert shown["freed"]["pull"]["title"] == "Write up"
    assert subtask_named(client, "Build")["done"]
    assert client.post(f"/api/items/{build['id']}/complete?week={WEEK}").status_code == 422


def test_unchecking_a_subtask_plans_its_work_again(client: TestClient) -> None:
    set_up(client)
    build = subtask_named(client, "Build")
    ok(client.post(f"/api/items/{build['id']}/complete?week={WEEK}"))

    shown = ok(client.delete(f"/api/items/{build['id']}/complete?week={WEEK}"))

    assert shown["proposal"]["summary"] == "Plan Build again"
    assert sum(minutes(b) for b in blocks_of({"blocks": shown["proposal"]["blocks"]}, "Build")) == 180
    accepted = ok(client.post(f"/api/proposal/accept?week={WEEK}&version={shown['proposal']['version']}"))
    assert sum(minutes(b) for b in blocks_of(accepted, "Build")) == 180
    assert not subtask_named(client, "Build")["done"]


def test_subtasks_finish_in_any_order(client: TestClient) -> None:
    set_up(client, in_order=True)
    ok(client.post(f"/api/items/{subtask_named(client, 'Build')['id']}/complete?week={WEEK}"))
    store.clear_plans(store.connect())  # plan everything again from scratch

    shown = week(client)

    assert sum(minutes(b) for b in blocks_of(shown, "Design")) == 120
    assert sum(minutes(b) for b in blocks_of(shown, "Write up")) == 60
    assert shown["unscheduled"] == []


# Unchecking a session


def test_unchecking_inside_the_window_waits_for_the_answer_again(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    [session] = blocks_of(before, "Design")
    clock.moment = when(session["end"])
    ok(client.post(f"/api/blocks/{session['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    clock.moment += CHECK_IN_GRACE - timedelta(minutes=1)

    shown = ok(client.post(f"/api/blocks/{session['id']}/uncheck?week={WEEK}"))

    assert [(b["status"], b["missed_action"]) for b in blocks_of(shown, "Design")] == [("planned", None)]
    assert [c["block_id"] for c in ok(client.get("/api/check-ins"))] == [session["id"]]
    assert shown["proposal"] is None  # nothing to place again


def test_unchecking_after_the_window_counts_it_missed_and_plans_it_again(client: TestClient, clock: Clock) -> None:
    # Not in order: in order, Build's sessions that started since would have to come after Design's work.
    before = set_up(client, in_order=False)
    [session] = blocks_of(before, "Design")
    clock.moment = when(session["end"])
    ok(client.post(f"/api/blocks/{session['id']}/check-in?week={WEEK}", json={"answer": "yes"}))
    clock.moment += CHECK_IN_GRACE

    shown = ok(client.post(f"/api/blocks/{session['id']}/uncheck?week={WEEK}"))

    [missed] = [b for b in shown["blocks"] if b["id"] == session["id"]]
    assert (missed["status"], missed["missed_action"]) == ("missed", "reschedule")
    assert shown["proposal"]["summary"] == "Plan Design again"
    assert [b["title"] for b in shown["unscheduled"]] == ["Design"]  # until accepted
    proposed = [b for b in shown["proposal"]["blocks"] if b["title"] == "Design" and b["status"] == "planned"]
    assert sum(minutes(b) for b in proposed) == 120
    discarded = ok(client.post(f"/api/proposal/discard?week={WEEK}"))
    assert [b["title"] for b in discarded["unscheduled"]] == ["Design"]  # the uncheck stays; its work waits


def test_unchecking_an_early_session_deletes_it_and_plans_its_work_again(client: TestClient, clock: Clock) -> None:
    before = set_up(client)
    last = blocks_of(before, "Build")[-1]
    clock.moment = local(16, 8)
    ok(client.post(f"/api/blocks/{last['id']}/check-in?week={WEEK}", json={"answer": "yes"}))

    shown = ok(client.post(f"/api/blocks/{last['id']}/uncheck?week={WEEK}"))

    assert last["id"] not in {b["id"] for b in shown["blocks"]}
    planned = shown["proposal"]["blocks"] if shown["proposal"] else shown["blocks"]
    assert sum(minutes(b) for b in blocks_of({"blocks": planned}, "Build")) == 180


# Log time


def test_log_time_shrinks_the_sessions_ahead(client: TestClient) -> None:
    before = set_up(client)
    sessions = blocks_of(before, "Build")
    build = subtask_named(client, "Build")

    shown = ok(client.post(f"/api/items/{build['id']}/log?week={WEEK}", json={"minutes": 90}))

    assert sum(minutes(b) for b in blocks_of(shown, "Build")) == 90  # the logged 90m isn't drawn
    assert shown["undo"].startswith("Logged ") and shown["freed"]["minutes"] == sum(minutes(b) for b in sessions) - 90
    line = subtask_named(client, "Build")
    assert (line["logged_min"], line["done_min"], line["done"]) == (90, 90, False)


def test_logging_all_the_work_left_marks_it_done(client: TestClient) -> None:
    set_up(client)
    build = subtask_named(client, "Build")
    shown = ok(client.post(f"/api/items/{build['id']}/log?week={WEEK}", json={"minutes": 180}))
    assert blocks_of(shown, "Build") == []
    assert subtask_named(client, "Build")["done"]


# Pull in


def test_pull_in_moves_the_offered_session_into_the_freed_time(client: TestClient) -> None:
    set_up(client, in_order=False)
    design = subtask_named(client, "Design")
    freed = ok(client.post(f"/api/items/{design['id']}/complete?week={WEEK}"))["freed"]
    assert freed["pull"] is not None
    span = freed["spans"][0]

    shown = ok(client.post(f"/api/freed/pull?week={WEEK}", json={**span, "item_id": freed["pull"]["id"]}))

    pulled = shown["proposal"]["blocks"] if shown["proposal"] else shown["blocks"]
    moved = [b for b in pulled if b["item_id"] == freed["pull"]["id"] and b["start"] == span["start"]]
    assert moved and moved[0]["locked"]


# Round trips


def statements_for_post(client: TestClient, path: str, monkeypatch: pytest.MonkeyPatch, **body: object) -> int:
    count = 0
    execute = psycopg.Cursor.execute

    def counting(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal count
        count += 1
        return execute(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(psycopg.Cursor, "execute", counting)
        response = client.post(path, json=body or None)
        assert response.status_code == 200, response.text
    return count


def test_a_check_off_and_its_undo_dont_grow_with_the_items(
    client: TestClient, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def counts() -> tuple[int, int]:
        last = blocks_of(week(client), "Build")[-1]
        clock.moment = local(16, 8)
        off = statements_for_post(client, f"/api/blocks/{last['id']}/check-in?week={WEEK}", monkeypatch, answer="yes")
        back = statements_for_post(client, f"/api/undo?week={WEEK}", monkeypatch)
        clock.moment = local(15, 12)
        return off, back

    set_up(client)
    before = counts()
    conn = store.connect()
    for n in range(25):
        store.put_item(conn, Item(f"Later {n}", FlexPreset.DAY, preset_params={"day": date(2026, 12, 9)}))
    week(client)
    ok(client.get("/api/weeks/2026-12-07"))
    assert counts() == before
