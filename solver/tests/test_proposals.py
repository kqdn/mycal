"""Proposals (Milestone 8): a change sent with propose=true waits for Accept or Discard instead of saving."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from mycal import FlexPreset, Item, api, store
from mycal.importer import import_week

pytestmark = pytest.mark.usefixtures("conn")

EXAMPLE = Path(__file__).parent.parent / "examples" / "week.toml"
WEEK, WEEK_2 = "2026-11-16", "2026-11-23"
BEFORE_THE_WEEK = datetime(2026, 11, 15, 12, tzinfo=UTC)
ESSAY = {"week_start": WEEK, "title": "Essay", "preset": "day", "day": "2026-11-18", "estimate_min": 60}


@pytest.fixture
def db(conn: store.Connection, monkeypatch: pytest.MonkeyPatch) -> store.Connection:
    monkeypatch.setattr(api, "now", lambda: BEFORE_THE_WEEK)
    import_week(EXAMPLE)
    conn = store.connect()
    for series in store.list_series(conn):  # keep later weeks empty, as in the API tests
        store.put_series(conn, replace(series, end_date=date(2026, 11, 22)))
    return conn


@pytest.fixture
def client(db: store.Connection) -> Iterator[TestClient]:
    yield TestClient(app=api.app)  # the proposal lives in each test's own transaction


def titles(blocks: list[dict]) -> set[str]:
    return {b["title"] for b in blocks}


def stored_titles(db: store.Connection) -> set[str]:
    return {i.title for i in store.list_items(store.connect())}


def get(client: TestClient, week: str = WEEK) -> dict:
    response = client.get(f"/api/weeks/{week}")
    assert response.status_code == 200, response.text
    return response.json()


def propose_essay(client: TestClient, **changes: object) -> dict:
    response = client.post("/api/items", json=ESSAY | {"propose": True} | changes)
    assert response.status_code == 201, response.text
    return response.json()


def test_a_proposed_change_waits_and_accept_saves_it(client: TestClient, db: store.Connection) -> None:
    week = propose_essay(client)

    assert week["proposal"]["summary"] == "Add Essay"
    assert "Essay" in titles(week["proposal"]["blocks"]) and "Essay" not in titles(week["blocks"])
    assert "Essay" not in stored_titles(db)
    assert get(client)["proposal"]["summary"] == "Add Essay"  # it waits across requests

    accepted = client.post("/api/proposal/accept", params={"week": WEEK})

    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["proposal"] is None
    assert "Essay" in titles(accepted.json()["blocks"]) and "Essay" in stored_titles(db)


def test_discard_changes_nothing(client: TestClient, db: store.Connection) -> None:
    before = get(client)["blocks"]
    propose_essay(client)

    discarded = client.post("/api/proposal/discard", params={"week": WEEK})

    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["proposal"] is None and discarded.json()["blocks"] == before
    assert "Essay" not in stored_titles(db)


def test_other_changes_wait_until_the_proposal_is_answered(client: TestClient) -> None:
    propose_essay(client)
    other = ESSAY | {"title": "Errand"}
    assert client.post("/api/items", json=other | {"propose": True}).status_code == 409
    assert client.post("/api/items", json=other).status_code == 409  # saving right away too
    some_item = get(client)["blocks"][0]["item_id"]
    assert client.delete(f"/api/items/{some_item}", params={"week": WEEK}).status_code == 409
    client.post("/api/proposal/discard", params={"week": WEEK})
    assert client.post("/api/items", json=other).status_code == 201


def test_a_proposal_survives_an_api_restart(client: TestClient, db: store.Connection) -> None:
    """It lives in the database (Milestone 11b), not in the API's process."""
    propose_essay(client)
    assert store.load_proposal(store.connect()) is not None

    restarted = TestClient(app=api.app)  # a new client, and every request opens the database afresh
    assert get(restarted)["proposal"]["summary"] == "Add Essay"
    assert restarted.post("/api/proposal/accept", params={"week": WEEK}).status_code == 200
    assert "Essay" in stored_titles(db)


def test_accept_refuses_a_proposal_made_before_a_saved_change(client: TestClient, db: store.Connection) -> None:
    """Writing it over the tables would undo the change saved since, so it's dropped instead."""
    propose_essay(client)
    conn = store.connect()  # another device, say, saving in between
    [lab] = [i for i in store.list_items(conn) if i.title == "Chemistry lab"]
    store.put_item(conn, replace(lab, title="Chem lab"))

    refused = client.post("/api/proposal/accept", params={"week": WEEK})

    assert refused.status_code == 409
    assert refused.json()["detail"] == api.PROPOSAL_STALE
    assert store.load_proposal(conn) is None  # dropped, so the page can carry on
    assert "Essay" not in stored_titles(db) and "Chem lab" in stored_titles(db)
    assert get(client)["proposal"] is None


def test_viewing_while_a_proposal_waits_writes_nothing(client: TestClient, db: store.Connection) -> None:
    """A week with no plan is planned for the response only, so Accept still finds the data it was made from."""
    propose_essay(client)
    conn = store.connect()
    version, planned = store.data_version(conn), store.planned_weeks(conn)
    assert date.fromisoformat(WEEK_2) not in planned

    later = get(client, WEEK_2)
    get(client, WEEK_2)
    client.get("/api/projects")

    assert later["proposal"]["summary"] == "Add Essay"
    assert store.data_version(conn) == version and store.planned_weeks(conn) == planned
    assert client.post("/api/proposal/accept", params={"week": WEEK}).status_code == 200


def test_a_week_first_planned_in_the_proposal_keeps_its_blocks_through_accept(client: TestClient, db: store.Connection) -> None:
    """Block ids are random, so the proposal keeps the plan it showed instead of planning the week again."""
    week_3 = "2026-11-30"
    store.put_item(store.connect(), Item("Read", FlexPreset.DAY, preset_params={"day": date(2026, 12, 2)}, estimate_min=60))
    propose_essay(client)
    shown = get(client, week_3)["proposal"]["blocks"]
    assert titles(shown) == {"Read"}  # planned for the first time, in the proposal
    assert get(client, week_3)["proposal"]["blocks"] == shown  # the same blocks, ids included

    accepted = client.post("/api/proposal/accept", params={"week": week_3})

    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["blocks"] == shown


def test_answering_with_nothing_waiting_is_404(client: TestClient) -> None:
    assert client.post("/api/proposal/accept", params={"week": WEEK}).status_code == 404
    assert client.post("/api/proposal/discard", params={"week": WEEK}).status_code == 404


def test_work_that_does_not_fit_is_proposed_with_what_is_left_over(client: TestClient, db: store.Connection) -> None:
    assert client.post("/api/items", json=ESSAY | {"estimate_min": 20 * 60}).status_code == 422  # saving: refused

    week = propose_essay(client, estimate_min=20 * 60)

    # One long Essay block may also squeeze another item's session (fewest minutes left out overall).
    left = {item["title"]: item for item in week["proposal"]["left_over"]}
    assert 0 < left["Essay"]["minutes"] < 20 * 60
    assert left["Essay"]["message"].endswith("won't fit on Wed")
    assert "Essay" in titles(week["proposal"]["blocks"])  # as much as fits
    client.post("/api/proposal/accept", params={"week": WEEK})
    assert "Essay" in stored_titles(db)  # accepted with the rest left over


def test_other_weeks_show_the_proposal_too(client: TestClient) -> None:
    propose_essay(client)
    later = get(client, WEEK_2)
    assert later["proposal"]["summary"] == "Add Essay"


def test_a_proposal_names_the_other_weeks_it_changes(client: TestClient) -> None:
    # Due next week, so the change re-plans both weeks; with room this week, the report lands here.
    report = {"week_start": WEEK, "title": "Report", "preset": "before_deadline", "deadline_date": "2026-11-25",
              "deadline_time": "17:00", "estimate_min": 60, "propose": True}
    response = client.post("/api/items", json=report)
    assert response.status_code == 201, response.text
    here = response.json()["proposal"]
    assert "Report" in titles(here["blocks"])
    assert here["other_weeks"] == []  # nothing moves next week

    later = get(client, WEEK_2)["proposal"]

    assert later["other_weeks"] == [{"week_start": WEEK, "changes": 1}]


def test_a_proposed_delete_keeps_the_item_until_accepted(client: TestClient, db: store.Connection) -> None:
    item = next(b for b in get(client)["blocks"] if not b["fixed"] and b["series_id"] is None)

    response = client.delete(f"/api/items/{item['item_id']}", params={"week": WEEK, "propose": True})

    assert response.status_code == 200, response.text
    assert response.json()["proposal"]["summary"] == f"Delete {item['title']}"
    assert item["id"] not in {b["id"] for b in response.json()["proposal"]["blocks"]}
    assert item["title"] in stored_titles(db)
    client.post("/api/proposal/accept", params={"week": WEEK})
    assert item["title"] not in stored_titles(db)


SAT_NOON = datetime(2026, 11, 21, 20, tzinfo=UTC)  # the week's checkable sessions went unanswered


def unanswered(blocks: list[dict]) -> set[str]:
    return {b["id"] for b in blocks if b.get("status") == "unanswered"}


def test_check_ins_going_unanswered_carry_into_the_proposal(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    get(client)  # plan the week before anything ends
    before = propose_essay(client)["proposal"]
    monkeypatch.setattr(api, "now", lambda: SAT_NOON)

    week = get(client)

    proposal = week["proposal"]
    assert proposal is not None and proposal["summary"] == "Add Essay"
    assert proposal["version"] != before["version"]
    assert week["notice"] is None
    assert unanswered(week["blocks"])  # saved
    assert unanswered(week["blocks"]) <= unanswered(proposal["blocks"])  # and inside the proposal
    assert "Essay" in titles(proposal["blocks"])


def test_accepting_the_version_shown_before_it_moved_asks_to_look_again(client: TestClient, db: store.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    get(client)
    shown = propose_essay(client)["proposal"]["version"]
    monkeypatch.setattr(api, "now", lambda: SAT_NOON)
    current = get(client)["proposal"]["version"]  # what the job does each minute, done by a view here

    old = client.post("/api/proposal/accept", params={"week": WEEK, "version": shown})
    assert old.status_code == 409
    assert old.json() == {"detail": api.PROPOSAL_UPDATED, "code": "proposal_updated"}
    assert "Essay" not in stored_titles(db)
    assert get(client)["proposal"]["version"] == current  # still waiting, unchanged

    accepted = client.post("/api/proposal/accept", params={"week": WEEK, "version": current})
    assert accepted.status_code == 200, accepted.text
    assert "Essay" in stored_titles(db)
    assert unanswered(accepted.json()["blocks"])  # Accept kept the check-ins that went unanswered


def test_if_the_proposal_cant_take_the_check_ins_it_is_dropped_as_before(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    get(client)
    propose_essay(client)
    monkeypatch.setattr(api, "now", lambda: SAT_NOON)
    saved = api._save_expired
    calls: list[int] = []

    def saved_rows_only(*args: object) -> None:
        calls.append(1)
        if len(calls) > 1:  # the second call is inside the proposal's snapshot
            raise api.PlannerTimeout("too slow")
        saved(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(api, "_save_expired", saved_rows_only)

    week = get(client)

    assert week["proposal"] is None
    assert week["notice"] == api.PROPOSAL_DROPPED
    assert unanswered(week["blocks"])
    assert get(client)["notice"] is None  # said once


def test_an_occurrence_edited_in_a_proposal_is_marked_only_once_accepted(client: TestClient, db: store.Connection) -> None:
    occurrence = next(b for b in get(client)["blocks"] if b["title"] == "Algorithms lecture")  # a series occurrence
    form = client.get(f"/api/items/{occurrence['item_id']}").json()
    changed = form | {"title": "Renamed", "propose": True}

    def marked() -> bool:
        return store.hand_edited(store.connect(), UUID(occurrence["item_id"]))

    response = client.put(f"/api/items/{occurrence['item_id']}", params={"week": WEEK}, json=changed)
    assert response.status_code == 200, response.text
    assert not marked()  # still only a proposal
    client.post("/api/proposal/discard", params={"week": WEEK})
    assert not marked()  # discarded with it

    assert client.put(f"/api/items/{occurrence['item_id']}", params={"week": WEEK}, json=changed).status_code == 200
    client.post("/api/proposal/accept", params={"week": WEEK})
    assert marked()  # so a later series edit leaves it alone
