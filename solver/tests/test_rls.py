"""Row-level security (Milestone 11d): the policies keep users apart even when a query has no user_id filter.

The tests' shared connection logs in as mycal_app, the role the API uses, so
every query here goes through the policies. Raw SQL stands in for a store
function that forgot its filter.
"""

from datetime import date
from uuid import uuid4

import psycopg
import pytest

from mycal import FlexPreset, Item, store

pytestmark = pytest.mark.usefixtures("conn")


def item(title: str) -> Item:
    return Item(title, FlexPreset.DAY, preset_params={"day": date(2026, 11, 16)}, estimate_min=30)


def titles(conn: store.Connection) -> list[str]:
    return sorted(row["title"] for row in conn.execute("SELECT title FROM items"))  # no user_id filter, on purpose


def test_the_api_role_owns_nothing_and_cant_bypass_policies(conn: store.Connection) -> None:
    row = conn.execute(
        "SELECT current_user AS name, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert (row["name"], row["rolsuper"], row["rolbypassrls"]) == ("mycal_app", False, False)
    owned = conn.execute("SELECT count(*) AS n FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user").fetchone()
    assert owned["n"] == 0


def test_user_a_cant_read_user_bs_rows_without_a_filter(conn: store.Connection) -> None:
    store.put_item(conn, item("A's essay"))
    with store.session(user_id=uuid4()) as other:
        store.ensure_state(other)
        store.put_item(other, item("B's errand"))
        assert titles(other) == ["B's errand"]
    assert titles(conn) == ["A's essay"]


def test_no_user_set_reads_no_rows(conn: store.Connection) -> None:
    store.put_item(conn, item("A's essay"))
    user = store.current_user(conn)
    conn.execute("SELECT set_config('app.user_id', '', true)")
    try:
        assert titles(conn) == []
        assert conn.execute("SELECT count(*) AS n FROM settings").fetchone()["n"] == 0
    finally:
        store.set_user(conn, user)  # type: ignore[arg-type]
    assert titles(conn) == ["A's essay"]


def test_user_a_cant_write_a_row_for_user_b(conn: store.Connection) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"), conn.transaction():
        conn.execute(
            "INSERT INTO items (id, title, flex_preset, preset_params, checkable, one_block_per_day, on_miss, user_id)"
            " VALUES (%s, 'Planted', 'day', '{}', false, false, 'reschedule', %s)",
            (uuid4(), uuid4()),
        )


def test_user_a_cant_change_or_delete_user_bs_rows(conn: store.Connection) -> None:
    theirs = item("B's errand")
    with store.session(user_id=uuid4()) as other:
        store.put_item(other, theirs)
    assert conn.execute("UPDATE items SET title = 'Taken' WHERE id = %s", (theirs.id,)).rowcount == 0
    assert conn.execute("DELETE FROM items WHERE id = %s", (theirs.id,)).rowcount == 0


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE items DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE items NO FORCE ROW LEVEL SECURITY",
        "DROP POLICY own_rows ON items",
        "ALTER TABLE items ADD COLUMN sneaky text",
        "CREATE POLICY everything ON items USING (true)",
    ],
)
def test_the_api_role_cant_change_tables_or_policies(conn: store.Connection, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="must be owner"), conn.transaction():
        conn.execute(statement)


def test_the_api_role_cant_turn_row_security_off(conn: store.Connection) -> None:
    """With row_security off, a query that policies would filter fails instead of seeing everything."""
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"), conn.transaction():
        conn.execute("SET LOCAL row_security = off")
        conn.execute("SELECT title FROM items")
