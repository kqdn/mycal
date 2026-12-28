"""Projects through the API (Milestone 10), on a small made-up week."""

from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from mycal import FlexPreset, SolverSettings, WorkFrame, api, store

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
    yield TestClient(app=api.app)  # the proposal lives in each test's own transaction


def lab(**changes: object) -> dict:
    """Due Fri Nov 20 at 5pm: a 2h design, then 3h to build and 1h to write up."""
    return {
        "title": "Lab report",
        "deadline_date": "2026-11-20",
        "deadline_time": "17:00:00",
        "in_order": True,
        "subtasks": [
            {"title": "Design", "estimate_min": 120},
            {"title": "Build", "estimate_min": 180, "max_chunk_min": 90},
            {"title": "Write up", "estimate_min": 60},
        ],
    } | changes


def added(client: TestClient, request: dict) -> dict:
    response = client.post(f"/api/projects?week={WEEK}", json=request)
    assert response.status_code == 201, response.text
    return response.json()


def the_project(client: TestClient) -> dict:
    response = client.get("/api/projects")
    assert response.status_code == 200, response.text
    [project] = response.json()
    return project


def blocks_of(week: dict, title: str) -> list[dict]:
    return sorted((b for b in week["blocks"] if b["title"] == title), key=lambda b: b["start"])


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def test_a_project_plans_its_subtasks_in_order_before_it_is_due(client: TestClient) -> None:
    week = added(client, lab())

    design, build, write = (blocks_of(week, t) for t in ("Design", "Build", "Write up"))
    assert sum((when(b["end"]) - when(b["start"])).seconds for b in build) == 3 * 3600
    assert max(when(b["end"]) for b in design) <= min(when(b["start"]) for b in build)
    assert max(when(b["end"]) for b in build) <= min(when(b["start"]) for b in write)
    assert max(when(b["end"]) for b in write) <= local(20, 17)
    # The project itself has no session, and each subtask's session names it.
    assert not blocks_of(week, "Lab report")
    assert {b["project_title"] for b in design + build + write} == {"Lab report"}


def test_a_project_reports_its_progress(client: TestClient, clock: Clock) -> None:
    week = added(client, lab())
    project = the_project(client)
    assert [s["title"] for s in project["subtasks"]] == ["Design", "Build", "Write up"]
    assert (project["done_count"], project["done_min"], project["total_min"], project["at_risk"]) == (0, 0, 360, False)

    first, *rest = blocks_of(week, "Design")
    clock.moment = when(first["end"])
    for block in [first, *rest]:
        clock.moment = max(clock.moment, when(block["end"]))
        response = client.post(f"/api/blocks/{block['id']}/check-in?week={WEEK}", json={"answer": "yes"})
        assert response.status_code == 200, response.text

    project = the_project(client)
    assert (project["done_count"], project["done_min"]) == (1, 120)
    assert project["subtasks"][0]["done"] and not project["subtasks"][1]["done"]


def test_a_subtask_names_its_session_waiting_for_a_check_in(client: TestClient, clock: Clock) -> None:
    week = added(client, lab())
    first = blocks_of(week, "Design")[0]
    assert the_project(client)["subtasks"][0]["check_in_start"] is None

    # Ended and not answered yet (the 4 hours before it counts as unanswered haven't passed).
    clock.moment = when(first["end"])
    design = the_project(client)["subtasks"][0]
    assert when(design["check_in_start"]) == when(first["start"])
    assert not design["done"] and design["left_over"] is None

    response = client.post(f"/api/blocks/{first['id']}/check-in?week={WEEK}", json={"answer": "yes"})
    assert response.status_code == 200, response.text
    assert the_project(client)["subtasks"][0]["check_in_start"] is None


def test_a_subtask_row_opens_its_check_in_and_one_left_unanswered_late(client: TestClient, clock: Clock) -> None:
    week = added(client, lab())
    first = blocks_of(week, "Design")[0]
    assert the_project(client)["subtasks"][0]["check_in_block_id"] is None  # nothing to answer yet

    clock.moment = when(first["end"])
    design = the_project(client)["subtasks"][0]
    assert (design["check_in_block_id"], design["check_in_week"]) == (first["id"], WEEK)

    # Four hours on, the check-in counts as unanswered: the row still opens it, to answer late.
    clock.moment = when(first["end"]) + timedelta(hours=5)
    assert client.get("/api/check-ins").status_code == 200  # applies the 4-hour rule
    design = the_project(client)["subtasks"][0]
    assert design["check_in_start"] is None
    assert design["check_in_block_id"] == first["id"]

    response = client.post(f"/api/blocks/{first['id']}/check-in?week={WEEK}", json={"answer": "yes"})
    assert response.status_code == 200, response.text
    assert the_project(client)["subtasks"][0]["check_in_block_id"] is None


def test_a_project_that_does_not_fit_is_refused_or_proposed(client: TestClient) -> None:
    huge = lab(subtasks=[{"title": "Everything", "estimate_min": 60 * 60}])

    response = client.post(f"/api/projects?week={WEEK}", json=huge)
    assert response.status_code == 422
    assert client.get("/api/projects").json() == []

    week = added(client, huge | {"propose": True})
    assert week["proposal"]["summary"] == "Add Lab report"
    assert [left["title"] for left in week["proposal"]["left_over"]] == ["Everything"]


def test_moving_the_deadline_moves_subtasks_due_with_it(client: TestClient) -> None:
    request = lab(in_order=False)
    request["subtasks"][0] |= {"deadline_date": "2026-11-18", "deadline_time": "12:00:00"}  # Design: due Wed noon
    added(client, request)
    project = the_project(client)
    assert [s["own_deadline"] for s in project["subtasks"]] == [True, False, False]

    edit = {"title": "Lab", "deadline_date": "2026-11-19", "deadline_time": "17:00:00", "in_order": False}
    response = client.put(f"/api/projects/{project['id']}?week={WEEK}", json=edit)
    assert response.status_code == 200, response.text

    project = the_project(client)
    assert project["title"] == "Lab"
    deadlines = [when(s["deadline"]) for s in project["subtasks"]]
    assert deadlines == [local(18, 12), local(19, 17), local(19, 17)]


def test_reordering_and_adding_subtasks_keep_the_chain(client: TestClient) -> None:
    added(client, lab())
    project = the_project(client)
    design, build, write = (UUID(s["id"]) for s in project["subtasks"])
    edit = {"title": "Lab report", "deadline_date": "2026-11-20", "deadline_time": "17:00:00", "in_order": True,
            "order": [str(build), str(design), str(write)]}
    assert client.put(f"/api/projects/{project['id']}?week={WEEK}", json=edit).status_code == 200

    response = client.post(f"/api/projects/{project['id']}/subtasks?week={WEEK}", json={"title": "Submit", "estimate_min": 15})
    assert response.status_code == 201, response.text

    conn = store.connect()
    deps = {s.title: s.depends_on for s in store.list_subtasks(conn, UUID(project["id"]))}
    submit = next(s.id for s in store.list_subtasks(conn, UUID(project["id"])) if s.title == "Submit")
    assert deps == {"Build": [], "Design": [build], "Write up": [design], "Submit": [write]}
    assert [s["title"] for s in the_project(client)["subtasks"]] == ["Build", "Design", "Write up", "Submit"]

    # Deleting one in the middle closes the gap.
    assert client.delete(f"/api/items/{design}?week={WEEK}").status_code == 200
    deps = {s.id: s.depends_on for s in store.list_subtasks(conn, UUID(project["id"]))}
    assert deps == {build: [], write: [build], submit: [write]}


def test_not_in_order_means_no_chain(client: TestClient) -> None:
    added(client, lab(in_order=False))
    conn = store.connect()
    [project] = store.list_projects(conn)
    assert all(s.depends_on == [] for s in store.list_subtasks(conn, project.id))


def test_deleting_a_project_deletes_its_subtasks(client: TestClient) -> None:
    added(client, lab())
    project = the_project(client)

    response = client.delete(f"/api/projects/{project['id']}?week={WEEK}")

    assert response.status_code == 200, response.text
    assert response.json()["blocks"] == []
    assert client.get("/api/projects").json() == []
    assert store.list_items(store.connect()) == []


def test_deleting_a_project_with_history_archives_it(client: TestClient, clock: Clock) -> None:
    week = added(client, lab())
    first = blocks_of(week, "Design")[0]
    clock.moment = when(first["end"])
    assert client.post(f"/api/blocks/{first['id']}/check-in?week={WEEK}", json={"answer": "yes"}).status_code == 200
    project = the_project(client)

    assert client.delete(f"/api/projects/{project['id']}?week={WEEK}").status_code == 200

    assert client.get("/api/projects").json() == []
    shown = client.get(f"/api/weeks/{WEEK}").json()["blocks"]
    assert [(b["id"], b["deleted"]) for b in shown] == [(first["id"], True)]  # kept as a record


def test_a_project_is_changed_on_its_own_page_not_as_an_item(client: TestClient) -> None:
    added(client, lab())
    project = the_project(client)

    assert client.delete(f"/api/items/{project['id']}?week={WEEK}").status_code == 422
    item = client.get(f"/api/items/{project['subtasks'][0]['id']}").json()
    item["deadline_date"] = "2026-11-21"  # after the project
    response = client.put(f"/api/items/{project['subtasks'][0]['id']}?week={WEEK}", json=item)
    assert response.status_code == 422
    assert response.json()["detail"] == "A subtask can't be due after its project."


def test_projects_stay_out_of_planning(client: TestClient) -> None:
    added(client, lab(subtasks=[]))
    conn = store.connect()
    assert store.list_items(conn) == []
    [project] = store.list_projects(conn)
    assert project.flex_preset is FlexPreset.PROJECT
    assert the_project(client)["subtasks"] == []


def test_a_project_needs_a_title_and_a_deadline_ahead(client: TestClient) -> None:
    for request, message in (
        (lab(title=" "), "Give the project a title."),
        (lab(deadline_date=None), "Pick a due date."),
        (lab(deadline_date="2026-11-13"), "That deadline has already passed."),
        (lab(subtasks=[{"title": "Design"}]), "Add an estimate, like 45m or 1h 30m."),
        (lab(subtasks=[{"title": "Design", "estimate_min": 60, "deadline_date": "2026-11-21", "deadline_time": "09:00:00"}]),
         "A subtask can't be due after its project."),
        (lab(subtasks=[{"title": "Design", "estimate_min": 120, "min_chunk_min": 30}]), "Pick a longest session."),
        (lab(subtasks=[{"title": "Design", "estimate_min": 120, "min_chunk_min": 0, "max_chunk_min": 60}]),
         "Pick a shortest session."),
        (lab(subtasks=[{"title": "Design", "estimate_min": 120, "min_chunk_min": 90, "max_chunk_min": 60}]),
         "The shortest session can't be longer than the longest."),
    ):
        response = client.post(f"/api/projects?week={WEEK}", json=request)
        assert response.status_code == 422, request
        assert response.json()["detail"] == message


def test_one_edit_changes_adds_and_removes_subtasks(client: TestClient) -> None:
    added(client, lab())
    project = the_project(client)
    design, build, write = project["subtasks"]
    edit = {
        "title": "Lab report", "deadline_date": "2026-11-20", "deadline_time": "17:00:00", "in_order": True,
        "subtasks": [
            {"id": build["id"], "title": "Build it", "estimate_min": 120},
            {"title": "Proofread", "estimate_min": 30},
            {"id": write["id"], "title": "Write up", "estimate_min": 60},
        ],
        "propose": True,
    }

    response = client.put(f"/api/projects/{project['id']}?week={WEEK}", json=edit)

    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["summary"] == "Change Lab report"
    assert client.post(f"/api/proposal/accept?week={WEEK}").status_code == 200
    project = the_project(client)
    assert [(s["title"], s["estimate_min"]) for s in project["subtasks"]] == [
        ("Build it", 120), ("Proofread", 30), ("Write up", 60),
    ]
    conn = store.connect()
    assert store.get_item(conn, UUID(design["id"])) is None  # deleted: it had no history
    by_title = {s.title: s for s in store.list_subtasks(conn, UUID(project["id"]))}
    assert by_title["Proofread"].depends_on == [by_title["Build it"].id]
    assert by_title["Write up"].depends_on == [by_title["Proofread"].id]


def test_lowering_a_subtask_after_more_time_takes_the_extra_back(client: TestClient, clock: Clock) -> None:
    added(client, lab())
    [design] = blocks_of(client.get(f"/api/weeks/{WEEK}").json(), "Design")  # one 2h session
    end = when(design["end"]).astimezone(ZONE)
    event = {"week_start": WEEK, "title": "Seminar", "preset": "exact", "day": end.date().isoformat(),
             "start_time": end.strftime("%H:%M"), "end_time": end.replace(hour=end.hour + 1).strftime("%H:%M")}
    assert client.post("/api/items", json=event).status_code == 201
    [design] = blocks_of(client.get(f"/api/weeks/{WEEK}").json(), "Design")
    clock.moment = when(design["start"]) + (when(design["end"]) - when(design["start"])) / 2  # halfway through
    extended = client.post(f"/api/blocks/{design['id']}/extend?week={WEEK}", json={"propose": True})
    assert extended.status_code == 200, extended.text
    if extended.json()["proposal"]:
        assert client.post(f"/api/proposal/accept?week={WEEK}").status_code == 200
    assert the_project(client)["subtasks"][0]["estimate_min"] == 135  # runs 15 minutes into the seminar
    project = the_project(client)
    design_s, build, write = project["subtasks"]
    edit = {
        "title": "Lab report", "deadline_date": "2026-11-20", "deadline_time": "17:00:00", "in_order": True,
        "subtasks": [
            {"id": design_s["id"], "title": "Design", "estimate_min": 120},
            {"id": build["id"], "title": "Build", "estimate_min": 180, "max_chunk_min": 90},
            {"id": write["id"], "title": "Write up", "estimate_min": 60},
        ],
        "propose": True,
    }

    response = client.put(f"/api/projects/{project['id']}?week={WEEK}", json=edit)

    assert response.status_code == 200, response.text
    shown = response.json()["proposal"] or response.json()
    trimmed = next(b for b in shown["blocks"] if b["id"] == design["id"])
    assert (trimmed["end"], trimmed["locked"]) == (design["end"], True)  # back where it ended
    assert not any(design["id"] in pair for pair in shown["overlaps"])


def test_a_splittable_subtask_gets_sessions_within_its_lengths(client: TestClient) -> None:
    request = lab(in_order=False)
    request["subtasks"][1] = {"title": "Build", "estimate_min": 180, "min_chunk_min": 30, "max_chunk_min": 120}
    week = added(client, request)

    lengths = [(when(b["end"]) - when(b["start"])).seconds // 60 for b in blocks_of(week, "Build")]
    assert sum(lengths) == 180 and all(30 <= n <= 120 for n in lengths)
    build = the_project(client)["subtasks"][1]
    assert (build["min_chunk_min"], build["max_chunk_min"]) == (30, 120)
    numbers = [(b["session"], b["sessions"]) for b in blocks_of(week, "Build")]
    assert numbers == [(n, len(lengths)) for n in range(1, len(lengths) + 1)]


def test_an_edit_keeps_or_changes_session_lengths_and_due_as_sent(client: TestClient) -> None:
    request = lab(in_order=False)
    request["subtasks"][0] |= {"deadline_date": "2026-11-18", "deadline_time": "12:00:00"}
    request["subtasks"][1] |= {"min_chunk_min": 30}
    added(client, request)
    project = the_project(client)
    design, build, write = project["subtasks"]
    assert (design["deadline_date"], design["deadline_time"]) == ("2026-11-18", "12:00:00")
    assert (write["deadline_date"], write["deadline_time"], write["own_deadline"]) == ("2026-11-20", "17:00:00", False)

    # The dialog sends every row back as shown: Build no longer splittable, Design due with the project.
    edit = {
        "title": "Lab report", "deadline_date": "2026-11-20", "deadline_time": "17:00:00", "in_order": False,
        "subtasks": [
            {"id": design["id"], "title": "Design", "estimate_min": 120, "deadline_date": "2026-11-20", "deadline_time": "17:00:00"},
            {"id": build["id"], "title": "Build", "estimate_min": 180, "max_chunk_min": 90},
            {"id": write["id"], "title": "Write up", "estimate_min": 60},
        ],
    }
    response = client.put(f"/api/projects/{project['id']}?week={WEEK}", json=edit)
    assert response.status_code == 200, response.text

    design, build, _ = the_project(client)["subtasks"]
    assert design["own_deadline"] is False
    assert (build["min_chunk_min"], build["max_chunk_min"]) == (None, 90)


def test_the_item_dialog_keeps_a_subtask_splittable(client: TestClient) -> None:
    request = lab(in_order=False)
    request["subtasks"][1] |= {"min_chunk_min": 60}  # Build: 60m to 90m sessions
    added(client, request)
    build_id = the_project(client)["subtasks"][1]["id"]
    form = client.get(f"/api/items/{build_id}").json()
    edit = form | {"week_start": WEEK, "max_chunk_min": 45}
    response = client.put(f"/api/items/{build_id}?week={WEEK}", json=edit)
    assert response.status_code == 200, response.text

    build = the_project(client)["subtasks"][1]
    assert (build["min_chunk_min"], build["max_chunk_min"]) == (45, 45)  # the shortest capped at the new longest


def test_an_edit_lists_only_the_projects_own_subtasks(client: TestClient) -> None:
    added(client, lab())
    project = the_project(client)
    edit = {"title": "Lab report", "deadline_date": "2026-11-20", "deadline_time": "17:00:00",
            "subtasks": [{"id": str(UUID(int=1)), "title": "Elsewhere", "estimate_min": 60}]}

    response = client.put(f"/api/projects/{project['id']}?week={WEEK}", json=edit)

    assert response.status_code == 422
