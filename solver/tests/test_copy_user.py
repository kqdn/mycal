"""Copying an account's rows to another database (Milestone 11e: the Mac's to Supabase), store.copy_user.

The real copy keeps the same user, and the same row ids, on two databases. Here there's one database,
inside a transaction that is rolled back: the user's rows are read (read_user), then cleared and set up
again as a first sign-in on Supabase would leave them, then written back (write_user).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from mycal import Block, FlexPreset, Item, store
from conftest import open_admin_connection

pytestmark = pytest.mark.usefixtures("test_database")  # migrated

MON_9AM = datetime(2026, 11, 16, 17, tzinfo=UTC)


@pytest.fixture
def admin() -> Iterator[store.Connection]:
    conn = open_admin_connection()
    try:
        with conn.transaction(force_rollback=True):
            yield conn
    finally:
        conn.close()


def a_project(conn: store.Connection, user: UUID) -> None:
    """`user`'s rows: settings, a frame, and a project with two subtasks, one after the other, each with a block."""
    store.set_user(conn, user)
    store.set_up_user(conn, "America/Los_Angeles")
    deadline = datetime(2026, 11, 21, 7, 59, tzinfo=UTC)
    project = Item("Lab report", FlexPreset.BEFORE_DEADLINE, deadline=deadline)
    draft = Item("Draft", FlexPreset.BEFORE_DEADLINE, estimate_min=120, deadline=deadline, parent_id=project.id)
    revise = Item("Revise", FlexPreset.BEFORE_DEADLINE, estimate_min=60, deadline=deadline, parent_id=project.id, depends_on=[draft.id])
    for item in (project, draft, revise):
        store.put_item(conn, item)
    store.put_blocks(
        conn,
        [
            Block(draft.id, MON_9AM, MON_9AM + timedelta(hours=2), locked=True),
            Block(revise.id, MON_9AM + timedelta(days=1), MON_9AM + timedelta(days=1, hours=1)),
        ],
    )


def first_sign_in_elsewhere(conn: store.Connection, user: UUID) -> None:
    """As the account looks on a database it has only signed in to: its rows there are only the defaults."""
    store.set_user(conn, user)
    for table in reversed(store.USER_TABLES):
        conn.execute(f"DELETE FROM {table} WHERE user_id = app_user()")
    store.set_up_user(conn, "UTC")


def everything(conn: store.Connection, user: UUID) -> Any:
    store.set_user(conn, user)
    items = sorted((str(i.id), i.title, i.parent_id, tuple(i.depends_on)) for i in store.list_items(conn) + store.list_projects(conn))
    blocks = sorted((str(b.id), b.item_id, b.start, b.end, b.locked) for b in store.list_blocks(conn))
    frames = [(f.name, f.weekdays, f.start_time, f.end_time, f.timezone) for f in store.list_work_frames(conn)]
    return items, blocks, frames, store.load_settings(conn).timezone


def test_an_account_is_copied_intact(admin: store.Connection) -> None:
    user = uuid4()
    a_project(admin, user)
    before = everything(admin, user)
    saved = store.read_user(admin, user)
    first_sign_in_elsewhere(admin, user)

    counts = store.write_user(admin, user, saved)

    assert everything(admin, user) == before  # ids, links, blocks, frames and settings, not the defaults
    assert counts == {table: len(rows) for table, rows in json.loads(saved).items()}
    assert counts["items"] == 3 and counts["blocks"] == 2 and counts["item_deps"] == 1


def test_copy_user_reads_one_side_and_writes_the_other(admin: store.Connection) -> None:
    user = uuid4()
    a_project(admin, user)
    before = everything(admin, user)
    store.copy_user(admin, admin, user, replace=True)  # one database here, so it writes over the same rows
    assert everything(admin, user) == before


def test_items_already_there_need_replace(admin: store.Connection) -> None:
    user = uuid4()
    a_project(admin, user)
    before = everything(admin, user)
    saved = store.read_user(admin, user)
    first_sign_in_elsewhere(admin, user)
    store.put_item(admin, Item("Rehearsal item", FlexPreset.DAY, preset_params={"day": date(2026, 11, 16)}))

    with pytest.raises(store.CopyRefused, match="already has 1 items there. Add --replace"):
        store.write_user(admin, user, saved)
    store.write_user(admin, user, saved, replace=True)
    assert everything(admin, user) == before  # the rehearsal item is gone


def test_the_version_only_goes_up_and_a_waiting_proposal_is_dropped(admin: store.Connection) -> None:
    user = uuid4()
    a_project(admin, user)
    saved = store.read_user(admin, user)
    first_sign_in_elsewhere(admin, user)
    admin.execute(
        "INSERT INTO proposal (user_id, summary, left_over, weeks, blocks_before, base_version, snapshot)"
        " SELECT %s, 'Add Essay', '[]', '[]', '[]', 0, '{}'",
        (user,),
    )
    version = store.data_version(admin)

    store.write_user(admin, user, saved)

    assert store.data_version(admin) > version  # a page open on the old rows sees they changed
    assert admin.execute("SELECT count(*) AS n FROM proposal WHERE user_id = %s", (user,)).fetchone()["n"] == 0


def test_a_deleted_account_or_an_empty_one_is_refused(admin: store.Connection) -> None:
    user = uuid4()
    with pytest.raises(store.CopyRefused, match="no items to copy"):
        store.read_user(admin, user)
    a_project(admin, user)
    saved = store.read_user(admin, user)
    admin.execute("INSERT INTO deleted_users (user_id) VALUES (%s)", (user,))
    with pytest.raises(store.CopyRefused, match="was deleted"):
        store.write_user(admin, user, saved, replace=True)
