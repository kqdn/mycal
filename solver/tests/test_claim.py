"""Claiming the rows from before accounts (Milestone 11d, scripts/claim_data.py): they move to the account intact.

Claiming gets past row-level security, so these tests use a connection as the
tables' owner, in a transaction that is rolled back.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from mycal import Block, FlexPreset, Item, store
from conftest import open_admin_connection, open_connection

pytestmark = pytest.mark.usefixtures("test_database")  # migrated

PLACEHOLDER = store.PLACEHOLDER_USER
MON_9AM = datetime(2026, 11, 16, 17, tzinfo=UTC)


@pytest.fixture
def admin() -> Iterator[store.Connection]:
    conn = open_admin_connection()
    try:
        with conn.transaction(force_rollback=True):
            yield conn
    finally:
        conn.close()


def as_user(conn: store.Connection, user: UUID) -> store.Connection:
    store.set_user(conn, user)
    return conn


def placeholder_project(conn: store.Connection) -> tuple[Item, Item, Item]:
    """The placeholder's rows: settings, a frame, and a project with two subtasks, one after the other, each with a block."""
    as_user(conn, PLACEHOLDER)
    store.set_up_user(conn, "America/Los_Angeles")
    deadline = datetime(2026, 11, 21, 7, 59, tzinfo=UTC)
    project = Item("Lab report", FlexPreset.BEFORE_DEADLINE, deadline=deadline)
    draft = Item("Draft", FlexPreset.BEFORE_DEADLINE, estimate_min=120, deadline=deadline, parent_id=project.id)
    revise = Item(
        "Revise", FlexPreset.BEFORE_DEADLINE, estimate_min=60, deadline=deadline, parent_id=project.id, depends_on=[draft.id]
    )
    for item in (project, draft, revise):
        store.put_item(conn, item)
    store.put_blocks(
        conn,
        [
            Block(draft.id, MON_9AM, MON_9AM + timedelta(hours=2), locked=True),
            Block(revise.id, MON_9AM + timedelta(days=1), MON_9AM + timedelta(days=1, hours=1)),
        ],
    )
    return project, draft, revise


def owned(conn: store.Connection, user: UUID, table: str) -> int:
    return conn.execute(f"SELECT count(*) AS n FROM {table} WHERE user_id = %s", (user,)).fetchone()["n"]


def test_a_project_with_subtasks_dependencies_and_blocks_moves_intact(admin: store.Connection) -> None:
    project, draft, revise = placeholder_project(admin)
    blocks_before = sorted((b.item_id, b.start, b.locked) for b in store.list_blocks(admin))
    account = uuid4()
    as_user(admin, account)
    store.set_up_user(admin, "UTC")  # its first sign-in: default settings and a Weekdays frame

    counts = store.claim_placeholder(admin, account)

    as_user(admin, account)
    items = {i.id: i for i in store.list_items(admin)}
    assert [i.title for i in items.values()] == ["Lab report", "Draft", "Revise"]
    assert items[draft.id].parent_id == project.id and items[revise.id].parent_id == project.id
    assert items[revise.id].depends_on == [draft.id]
    assert sorted((b.item_id, b.start, b.locked) for b in store.list_blocks(admin)) == blocks_before
    assert store.load_settings(admin).timezone == "America/Los_Angeles"  # the claimed settings, not the defaults
    assert [f.name for f in store.list_work_frames(admin)] == ["Weekdays"]  # one frame: the default one was replaced
    assert counts["items"] == 3 and counts["blocks"] == 2 and counts["item_deps"] == 1 and counts["state"] == 1
    for table in store.USER_TABLES + ("state", "proposal"):
        assert owned(admin, PLACEHOLDER, table) == 0, table


def test_a_waiting_proposal_is_dropped(admin: store.Connection) -> None:
    placeholder_project(admin)
    admin.execute(
        "INSERT INTO proposal (user_id, summary, left_over, weeks, blocks_before, base_version, snapshot)"
        " SELECT %s, 'Add Essay', '[]', '[]', '[]', 0, '{}'",
        (PLACEHOLDER,),
    )
    account = uuid4()
    store.claim_placeholder(admin, account)
    assert owned(admin, account, "proposal") == 0
    assert owned(admin, PLACEHOLDER, "proposal") == 0


def test_an_account_with_items_is_refused_and_nothing_moves(admin: store.Connection) -> None:
    placeholder_project(admin)
    account = uuid4()
    as_user(admin, account)
    store.set_up_user(admin, "UTC")
    store.put_item(admin, Item("Already here", FlexPreset.DAY, preset_params={"day": date(2026, 11, 16)}))

    with pytest.raises(store.ClaimRefused, match="already has items"):
        store.claim_placeholder(admin, account)
    assert owned(admin, PLACEHOLDER, "items") == 3
    assert owned(admin, account, "items") == 1


def test_claiming_needs_an_account_a_placeholder_with_rows_and_the_owner(admin: store.Connection) -> None:
    with pytest.raises(store.ClaimRefused, match="nothing to claim"):
        store.claim_placeholder(admin, uuid4())
    placeholder_project(admin)
    with pytest.raises(store.ClaimRefused, match="placeholder's"):
        store.claim_placeholder(admin, PLACEHOLDER)
    deleted = uuid4()
    admin.execute("INSERT INTO deleted_users (user_id) VALUES (%s)", (deleted,))
    with pytest.raises(store.ClaimRefused, match="deleted"):
        store.claim_placeholder(admin, deleted)


def test_the_apis_role_cant_claim() -> None:
    app = open_connection()  # mycal_app: row-level security hides the placeholder's rows from it
    try:
        with app.transaction(force_rollback=True), pytest.raises(store.ClaimRefused, match="owner"):
            store.claim_placeholder(app, uuid4())
    finally:
        app.close()
