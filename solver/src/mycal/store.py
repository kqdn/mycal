"""Postgres storage for items, series, blocks, work frames, constraints and settings (Milestones 3 and 11c).

Not part of the solver: like api.py and demo.py, this module is a caller. The
core modules never import it.

Storage rules:
    - Every entity is keyed by its UUID, stored as uuid (rule 3).
    - Exact moments are timestamptz; the session time zone is UTC, so they
      load as UTC datetimes (rule 4).
    - Work-frame times stay a local `time` plus an IANA timezone (rule 4).
    - Items, series, work frames and constraints list in the order they were
      added, kept by an identity column (seq), as SQLite's rowid did.
    - Item.windows is not stored: it is compiled from the preset whenever we
      solve (rule 6). Loaded items come back with no windows.
    - Blocks keep completed_at, actual_min and missed_action (rule 8).
    - Items and constraints remember their `source`: the week file they were
      imported from, or None if added in the app. Saving one again keeps its
      source, so re-importing that file still finds it. Source lives only in
      the database, not on the model classes.
    - Series (Milestone 6) store their rule and template as JSON, and remember
      their source like items. Occurrences point to their series by
      series_id, without a foreign key: occurrences imported before series
      were stored point to series that were never saved.
    - Items remember whether they were edited by hand (hand_edited), so a
      series edit leaves an occurrence changed on its own alone. Like source,
      it lives only in the database.
    - Items with check-in history are archived instead of deleted (Milestone
      7). list_items and list_blocks skip archived items and their blocks
      unless asked for them, so the app never plans or shows them.
    - preset_params and constraint params are jsonb. Values JSON has no type
      for (datetimes, dates, times, UUIDs, windows) are tagged, for example
      {"$type": "date", "value": "2026-11-16"}, so they load back exactly
      (every connection loads json with load_json).

Migrations are numbered SQL files in migrations/ (001_initial.sql, ...). The
schema_migrations table records the ones a database has had. Only
`uv run mycal-migrate` (migrate.py) runs them; the API and scripts check with
check_schema and refuse to start on a database that is missing one, or has
one this code doesn't.

Transactions: connections are in autocommit mode, and session() wraps one
unit of work (a request, an import) in a transaction. The store's functions
never commit; they run inside the caller's transaction.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import set_json_loads

from mycal.model import (
    Block,
    BlockStatus,
    Constraint,
    FlexPreset,
    Item,
    ItemTemplate,
    OnMiss,
    Rule,
    Series,
    Window,
    WorkFrame,
)
from mycal.settings import SolverSettings

Connection = psycopg.Connection[dict[str, Any]]

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# Every table that holds a user's data: what a proposal's snapshot holds and
# Accept replaces. Parents before the tables that point to them.
USER_TABLES = (
    "settings", "series", "items", "item_deps", "blocks",
    "work_frames", "constraints", "planned_weeks", "shortfall_acks",
)
# How each user table is ordered in a snapshot: its seq where it has one (the order rows were added).
_ORDER = {
    "settings": "key", "series": "seq", "items": "seq", "item_deps": "item_id, position",
    "blocks": "start, id", "work_frames": "seq", "constraints": "seq",
    "planned_weeks": "week_start", "shortfall_acks": "item_id",
}
SEQ_TABLES = ("series", "items", "work_frames", "constraints")

# The API and the store connect as mycal_app, which can't get past row-level security; migrations
# connect as the tables' owner (Milestone 11d).
URL_ENV = "MYCAL_DATABASE_URL"
DEFAULT_URL = "postgresql://mycal_app@localhost:5433/mycal"
ADMIN_URL_ENV = "MYCAL_ADMIN_DATABASE_URL"
DEFAULT_ADMIN_URL = "postgresql://localhost:5433/mycal"

# The advisory lock key migrations take (pg_advisory_xact_lock's two-int form: a namespace, then what).
# User locks use the one-bigint form, a hash of the user id, so the two never collide.
_LOCKS = 0x6D63  # "mc"
_MIGRATE_LOCK = 0

# Rows that existed before users (Milestone 11d) belong to this placeholder until claimed.
PLACEHOLDER_USER = UUID(int=0)


def database_url() -> str:
    """Where the database is, as the API's role: $MYCAL_DATABASE_URL, or mycal_app on the local Postgres 17 (5433)."""
    return os.environ.get(URL_ENV, DEFAULT_URL)


def admin_database_url() -> str:
    """The same database as the tables' owner, for migrations: $MYCAL_ADMIN_DATABASE_URL, or the local default."""
    return os.environ.get(ADMIN_URL_ENV, DEFAULT_ADMIN_URL)


# Connection, sessions and migrations


# Tests share one connection that sits inside a transaction rolled back after
# each test (see tests/conftest.py). While it is set, connect() hands it out and
# session() nests in it as a savepoint. Nothing else sets it.
_shared: Connection | None = None


@contextmanager
def shared(conn: Connection) -> Iterator[Connection]:
    """Make every connect() and session() use `conn` inside the block (tests only)."""
    global _shared
    _shared = conn
    try:
        yield conn
    finally:
        _shared = None


def connect(url: str | None = None) -> Connection:
    """Open a connection to `url` (default: database_url()). Migrations are separate: see migrate_database().

    The connection is in autocommit mode: wrap work in session() or
    conn.transaction() to make it one transaction. The session time zone is
    UTC and json loads with load_json.
    """
    if _shared is not None:
        return _shared
    conn = psycopg.connect(url or database_url(), autocommit=True, row_factory=dict_row, prepare_threshold=None)
    _configure(conn)
    return conn


def migrate_database(admin_url: str | None = None) -> list[str]:
    """Bring the schema up to date, connected as the tables' owner (default: admin_database_url()).

    Only `uv run mycal-migrate`, the tests and the one-off SQLite copy call it; everything else uses check_schema.
    Returns the migrations it ran.
    """
    if _shared is not None:
        return []  # tests migrate once per run (tests/conftest.py)
    conn = psycopg.connect(admin_url or admin_database_url(), autocommit=True, row_factory=dict_row)
    try:
        prepare(conn)
        ran = migrate(conn)
        grants, policies = unexpected_access(conn), missing_policies(conn)
        if grants or policies:
            raise AccessProblem(ran, grants, policies)
        return ran
    finally:
        conn.close()


class AccessProblem(Exception):
    """After migrating, who can use our objects isn't right: someone other than the owner, mycal_app and
    mycal_job has a grant, or one of our roles has a grant on a row-level-security table no policy covers."""

    def __init__(self, ran: list[str], grants: list[str], policies: list[str] | None = None) -> None:
        self.ran = ran
        self.grants = grants
        self.policies = policies or []
        problems = []
        if grants:
            problems.append(
                "only the owner, mycal_app and mycal_job should have access, and these grants remain: " + "; ".join(grants)
            )
        if self.policies:
            problems.append(
                "these grants have no row-level security policy, so the role would see no rows: " + "; ".join(self.policies)
            )
        applied = f"Applied {', '.join(ran)}, but " if ran else ""
        super().__init__(applied + "; and ".join(problems))


_OUR_ROLES = ("mycal_app", "mycal_job")


def unexpected_access(conn: Connection) -> list[str]:
    """Who, other than each object's owner, mycal_app and mycal_job, may use a table, sequence or
    function in public (PUBLIC included), as "<grantee> on <kind> <name>" lines. Empty is right
    (migration 007); `mycal-migrate` refuses to call a migrated database done otherwise.
    """
    rows = conn.execute(
        """
        SELECT kind, name, CASE WHEN grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(grantee) END AS grantee
        FROM (
            SELECT CASE c.relkind WHEN 'S' THEN 'sequence' ELSE 'table' END AS kind, c.relname::text AS name,
                   c.relowner AS owner, acl.grantee
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN LATERAL aclexplode(c.relacl) acl
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
            UNION ALL
            SELECT 'function', p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')',
                   p.proowner, acl.grantee
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl
            WHERE n.nspname = 'public'
        ) grants
        WHERE grantee <> owner AND (grantee = 0 OR pg_get_userbyid(grantee) <> ALL(%s))
        GROUP BY 1, 2, 3
        ORDER BY 3, 1, 2
        """,
        (list(_OUR_ROLES),),
    ).fetchall()
    return [f"{row['grantee']} on {row['kind']} {row['name']}" for row in rows]


def missing_policies(conn: Connection) -> list[str]:
    """Tables under row-level security where one of our roles is granted a command no policy lets it use,
    as "<table>: <role> <COMMAND>" lines. Empty is right.

    Who is supposed to use a table comes from its grants, so a table only mycal_job is granted needs only
    a mycal_job policy. Without a matching policy, Postgres doesn't refuse: the role silently sees and
    changes no rows (Supabase's ensure_rls trigger did that to schema_migrations; migration 008).
    A policy counts for a role if it names the role, a role it inherits (ours inherit none), or PUBLIC.
    """
    rows = conn.execute(
        """
        SELECT c.relname AS table_name, r.role, cmd.name AS command
        FROM pg_class c
        CROSS JOIN unnest(%s::text[]) AS r(role)
        CROSS JOIN (VALUES ('SELECT', 'r'), ('INSERT', 'a'), ('UPDATE', 'w'), ('DELETE', 'd')) AS cmd(name, code)
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND c.relrowsecurity
          AND EXISTS (SELECT FROM pg_roles WHERE rolname = r.role)
          AND has_table_privilege(r.role, c.oid, cmd.name)
          AND NOT EXISTS (
              SELECT FROM pg_policy p
              WHERE p.polrelid = c.oid AND p.polcmd IN ('*', cmd.code)
                AND EXISTS (
                    SELECT FROM unnest(p.polroles) AS applies(oid)
                    WHERE applies.oid = 0 OR pg_has_role(r.role, applies.oid, 'USAGE')
                )
          )
        ORDER BY 1, 2, array_position(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE'], cmd.name)
        """,
        (list(_OUR_ROLES),),
    ).fetchall()
    return [f"{row['table_name']}: {row['role']} {row['command']}" for row in rows]


def _configure(conn: Connection) -> None:
    """What every connection needs on the client side: tagged json, and no prepared statements.

    The API's connections may go through Supabase's transaction pooler, which hands each transaction
    to whichever server connection is free: a statement prepared on one may not exist on the next,
    and a session setting (SET ...) would stay behind on a server connection someone else gets next.
    So they set nothing per session; session() sets UTC per transaction, and every timestamp is turned
    into UTC as it's read (_from_moment), whatever time zone psycopg thinks the connection has.
    """
    conn.prepare_threshold = None
    set_json_loads(load_json, conn)


def prepare(conn: Connection) -> None:
    """A direct (or session-mode pooled) connection: _configure, plus UTC for the whole session.

    Migrations, the scripts and the check-in job connect this way; never use it through the
    transaction pooler (see _configure).
    """
    _configure(conn)
    conn.execute("SET TIME ZONE 'UTC'")


def _utc_for_this_transaction(conn: Connection) -> None:
    conn.execute("SELECT set_config('TimeZone', 'UTC', true)")


@contextmanager
def session(url: str | None = None, user_id: UUID | None = None) -> Iterator[Connection]:
    """One transaction on its own connection: committed when the block ends, rolled back if it raises.

    With `user_id`, the transaction acts for that user (see set_user). Without
    it, no user is set and every user table reads as empty (tests' shared
    connection already has one).
    """
    if _shared is not None:
        previous = current_user(_shared)
        try:
            with _shared.transaction():
                _utc_for_this_transaction(_shared)
                if user_id is not None:
                    set_user(_shared, user_id)
                yield _shared
        finally:
            if user_id is not None and previous is not None:
                set_user(_shared, previous)  # a released savepoint keeps the setting; the test's user comes back
        return
    conn = connect(url)
    try:
        with conn.transaction():
            _utc_for_this_transaction(conn)
            if user_id is not None:
                set_user(conn, user_id)
            yield conn
    finally:
        conn.close()


def set_user(conn: Connection, user_id: UUID) -> None:
    """Act for `user_id` until the transaction ends: app_user() returns it, so queries, defaults and policies use it."""
    conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))


def current_user(conn: Connection) -> UUID | None:
    return conn.execute("SELECT app_user() AS user_id").fetchone()["user_id"]


def lock_user(conn: Connection) -> None:
    """Wait for, then hold until the transaction ends, the current user's lock: one request writes a user's data at a time.

    A change is tried and solved inside its transaction (see trial()), so it
    holds row locks for the whole solve; with this lock, only the same user's
    requests wait for it, and they would wait on its rows anyway. Other users never wait.
    """
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(_required_user(conn)),))


def try_lock_user(conn: Connection) -> bool:
    """Take the current user's lock if it's free, without waiting (for background jobs, which skip a busy user)."""
    row = conn.execute(
        "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0)) AS got", (str(_required_user(conn)),)
    ).fetchone()
    return bool(row and row["got"])


def _required_user(conn: Connection) -> UUID:
    user_id = current_user(conn)
    if user_id is None:
        raise RuntimeError("no user is set for this transaction (see set_user)")
    return user_id


def migrations() -> list[tuple[int, str]]:
    """Every migration file as (version, file name), in order."""
    found = [(int(path.name.split("_", 1)[0]), path.name) for path in MIGRATIONS_DIR.glob("[0-9]*.sql")]
    return sorted(found)


SCHEMA_VERSION = max(version for version, _ in migrations())


class SchemaMismatch(RuntimeError):
    """The database's migrations don't match this code's; the message names them and what to do."""


@dataclass(frozen=True)
class SchemaStatus:
    missing: list[str]  # this code's migrations the database hasn't had
    unknown: list[str]  # migrations the database had that this code doesn't have (say, after rolling the code back)


def _migrations_table_exists(conn: Connection) -> bool:
    return conn.execute("SELECT to_regclass('public.schema_migrations') AS t").fetchone()["t"] is not None


def _applied(conn: Connection) -> dict[int, str]:
    if not _migrations_table_exists(conn):
        return {}
    return {row["version"]: row["name"] for row in conn.execute("SELECT version, name FROM schema_migrations")}


def schema_status(conn: Connection) -> SchemaStatus:
    """How the database's migrations compare with this code's. A version under another file name counts as both."""
    applied, ours = _applied(conn), dict(migrations())
    missing = [name for version, name in sorted(ours.items()) if applied.get(version) != name]
    unknown = [name for version, name in sorted(applied.items()) if ours.get(version) != name]
    return SchemaStatus(missing, unknown)


def _refuse_unknown(status: SchemaStatus) -> None:
    if status.unknown:
        raise SchemaMismatch(
            f"The database has migrations this code doesn't: {', '.join(status.unknown)}. "
            "Run the code that has them, or restore the database; nothing was changed."
        )


def migrate(conn: Connection) -> list[str]:
    """Run every migration the database hasn't had yet, in one transaction (one migrator at a time).

    Refuses (SchemaMismatch) a database with a migration this code doesn't have. Returns what it ran.
    """
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s, %s)", (_LOCKS, _MIGRATE_LOCK))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version integer PRIMARY KEY, name text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        status = schema_status(conn)
        _refuse_unknown(status)
        for name in status.missing:
            conn.execute((MIGRATIONS_DIR / name).read_text())
            conn.execute("INSERT INTO schema_migrations (version, name) VALUES (%s, %s)", (int(name.split("_", 1)[0]), name))
        return status.missing


def check_schema(url: str | None = None) -> None:
    """Refuse (SchemaMismatch) unless the database has exactly this code's migrations. Never migrates.

    The API, the importer and the claim script call it, so a migration reaches a database only through
    `uv run mycal-migrate`. Works as mycal_app (migration 005 lets it read schema_migrations).
    """
    if _shared is not None:
        return  # tests migrate once per run (tests/conftest.py)
    with psycopg.connect(url or database_url(), autocommit=True, row_factory=dict_row, prepare_threshold=None) as conn:
        check_schema_on(conn)


def check_schema_on(conn: Connection) -> None:
    """check_schema on an open connection, as whichever role it is."""
    status = schema_status(conn)
    _refuse_unknown(status)
    if status.missing and len(status.missing) == len(migrations()) and _migrations_table_exists(conn):
        # migrate() creates the table and records the migrations in one transaction, so an existing
        # table with no rows visible means they're hidden from this role, not missing.
        raise SchemaMismatch(
            "schema_migrations exists, but this role sees none of its rows: row-level security is probably "
            "on for it without a policy for this role (migration 008 adds one). Nothing was changed."
        )
    if status.missing:
        raise SchemaMismatch(
            f"The database is missing migrations: {', '.join(status.missing)}. "
            "Apply them with `uv run mycal-migrate` (add --database-url for another database)."
        )


def schema_version(conn: Connection) -> int:
    row = conn.execute("SELECT max(version) AS version FROM schema_migrations").fetchone()
    return (row and row["version"]) or 0


# Imports


def has_source(conn: Connection, source: str) -> bool:
    """Whether anything was imported from `source` (a week file's name)."""
    query = (
        "SELECT 1 FROM items WHERE source = %s AND user_id = app_user()"
        " UNION ALL SELECT 1 FROM constraints WHERE source = %s AND user_id = app_user()"
        " UNION ALL SELECT 1 FROM series WHERE source = %s AND user_id = app_user() LIMIT 1"
    )
    return conn.execute(query, (source, source, source)).fetchone() is not None


def import_source(
    conn: Connection,
    source: str,
    settings: SolverSettings,
    frames: list[WorkFrame],
    items: list[Item],
    constraints: list[Constraint],
    series: Sequence[Series] = (),
) -> tuple[int, bool]:
    """Import one week file's contents (the caller commits, so it lands as one transaction).

    Returns how many earlier items it replaced, and whether it set the
    settings and work frames. Items, series and constraints from an earlier
    import of the same `source` are replaced (their blocks go with them, and so
    do occurrences the planner created for those series). Everything else
    stays: other files' items and series, and things added in the app. The timezone, slot
    size and work frames are set only by the first import into an empty
    database; after that they are edited in the app, and imports leave them
    alone. Engine settings never come from a file. If anything fails, nothing
    changes.
    """
    first = load_settings(conn) is None
    clear_plans(conn)  # items change, so every week re-plans
    replaced = conn.execute("DELETE FROM items WHERE source = %s AND user_id = app_user()", (source,)).rowcount
    conn.execute("DELETE FROM series WHERE source = %s AND user_id = app_user()", (source,))
    conn.execute("DELETE FROM constraints WHERE source = %s AND user_id = app_user()", (source,))
    if first:
        _write_settings(conn, settings, FILE_SETTINGS)
        for frame in frames:
            _write_work_frame(conn, frame)
    # Item rows before dependency links, and parents before their subtasks,
    # since foreign keys are checked right away.
    for item in _parents_first(items):
        _write_item(conn, item, source)
    for item in items:
        _write_deps(conn, item)
    for one in series:
        _write_series(conn, one, source)
    for constraint in constraints:
        _write_constraint(conn, constraint, source)
    # Last, so a rule from the app naming a series that came back with the
    # same id keeps it.
    _drop_deleted_targets(conn)
    return replaced, first


def _parents_first(items: list[Item]) -> list[Item]:
    """Items ordered so each parent comes before its subtasks; otherwise in the given order."""
    by_id = {item.id: item for item in items}
    ordered: list[Item] = []
    placed: set[UUID] = set()

    def place(item: Item) -> None:
        if item.id in placed:
            return
        if item.parent_id in by_id:
            place(by_id[item.parent_id])
        placed.add(item.id)
        ordered.append(item)

    for item in items:
        place(item)
    return ordered


# Plans


def plan_status(conn: Connection, week_start: date) -> bool | None:
    """Whether the stored plan for the week is feasible, or None if the week has no stored plan."""
    row = conn.execute("SELECT feasible FROM planned_weeks WHERE week_start = %s AND user_id = app_user()", (week_start,)).fetchone()
    return None if row is None else bool(row["feasible"])


def save_plan(
    conn: Connection,
    drop: list[UUID],
    blocks: list[Block],
    marks: dict[date, bool],
    planned_at: datetime,
) -> None:
    """Store a plan: drop the old plan's blocks, write the new ones, mark weeks.

    `marks` maps a week's Monday to whether it fit. Weeks not in it keep their mark (or lack of one).
    """
    _many(conn, "DELETE FROM blocks WHERE id = %s AND user_id = app_user()", [(str(i),) for i in drop])
    _write_blocks(conn, blocks)
    _many(conn, 
        "INSERT INTO planned_weeks (week_start, feasible, planned_at) VALUES (%s, %s, %s)"
        " ON CONFLICT (user_id, week_start) DO UPDATE SET feasible = excluded.feasible, planned_at = excluded.planned_at",
        [(week, fit, planned_at) for week, fit in marks.items()],
    )


def planned_weeks(conn: Connection) -> list[date]:
    """Every week (its Monday) that has a stored plan, earliest first."""
    return [row["week_start"] for row in conn.execute("SELECT week_start FROM planned_weeks WHERE user_id = app_user() ORDER BY week_start")]


def clear_plans(conn: Connection) -> None:
    """Forget which weeks are planned, so each one re-plans when next viewed. Blocks stay as the current plan."""
    conn.execute("DELETE FROM planned_weeks WHERE user_id = app_user()")


# Settings


# The settings a week file sets (on the first import). The rest belong to the
# engine and come from SolverSettings' defaults unless saved on purpose.
FILE_SETTINGS = ("timezone", "slot_min")
ALL_SETTINGS = FILE_SETTINGS + ("engine", "earliness_slack_min", "work_limit")


def save_settings(conn: Connection, settings: SolverSettings) -> None:
    """Store every setting, engine ones included (tests use it to set a small work limit)."""
    _write_settings(conn, settings, ALL_SETTINGS)


def _write_settings(conn: Connection, settings: SolverSettings, keys: tuple[str, ...]) -> None:
    _many(conn, 
        "INSERT INTO settings (key, value) VALUES (%s, %s) ON CONFLICT (user_id, key) DO UPDATE SET value = excluded.value",
        [(key, json.dumps(getattr(settings, key))) for key in keys],
    )


def load_settings(conn: Connection) -> SolverSettings | None:
    """The saved settings, or None before any are saved (there is no default timezone).

    Settings that aren't stored take SolverSettings' defaults.
    """
    values = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM settings WHERE user_id = app_user()")}
    if "timezone" not in values:
        return None
    return SolverSettings(**values)


# Items


def put_item(conn: Connection, item: Item, source: str | None = None) -> None:
    """Insert or update an item and its dependencies. Its windows are not stored.

    `source` is recorded when the item is new; an update keeps the item's source.
    """
    _write_item(conn, item, source)
    _write_deps(conn, item)


def _write_item(conn: Connection, item: Item, source: str | None) -> None:
    conn.execute(
        """
        INSERT INTO items (id, title, flex_preset, preset_params, checkable, estimate_min, deadline,
                           parent_id, max_chunk_min, one_block_per_day, on_miss, catch_up_of,
                           series_id, occurrence_date, source, keep_length, min_chunk_min, completed_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            title = excluded.title, flex_preset = excluded.flex_preset,
            preset_params = excluded.preset_params, checkable = excluded.checkable,
            estimate_min = excluded.estimate_min, deadline = excluded.deadline,
            parent_id = excluded.parent_id, max_chunk_min = excluded.max_chunk_min,
            one_block_per_day = excluded.one_block_per_day, on_miss = excluded.on_miss,
            catch_up_of = excluded.catch_up_of, series_id = excluded.series_id,
            occurrence_date = excluded.occurrence_date, keep_length = excluded.keep_length,
            min_chunk_min = excluded.min_chunk_min, completed_at = excluded.completed_at
        """,
        (
            str(item.id),
            item.title,
            item.flex_preset.value,
            dump_json(item.preset_params),
            item.checkable,
            item.estimate_min,
            _moment(item.deadline),
            _id(item.parent_id),
            item.max_chunk_min,
            item.one_block_per_day,
            item.on_miss.value,
            _id(item.catch_up_of),
            _id(item.series_id),
            item.occurrence_date,
            source,
            item.keep_length,
            item.min_chunk_min,
            _moment(item.completed_at),
        ),
    )


def _write_deps(conn: Connection, item: Item) -> None:
    conn.execute("DELETE FROM item_deps WHERE item_id = %s AND user_id = app_user()", (str(item.id),))
    _many(conn, 
        "INSERT INTO item_deps (item_id, depends_on, position) VALUES (%s, %s, %s)",
        [(str(item.id), str(dep), i) for i, dep in enumerate(item.depends_on)],
    )


def get_item(conn: Connection, item_id: UUID) -> Item | None:
    row = conn.execute("SELECT * FROM items WHERE id = %s AND user_id = app_user()", (str(item_id),)).fetchone()
    return _items(conn, [row])[0] if row else None


def item_source(conn: Connection, item_id: UUID) -> str | None:
    """The week file an item was imported from, or None if it was added in the app (or is gone)."""
    row = conn.execute("SELECT source FROM items WHERE id = %s AND user_id = app_user()", (str(item_id),)).fetchone()
    return row["source"] if row else None


def list_items(conn: Connection, include_archived: bool = False) -> list[Item]:
    """Every item that holds work, in the order added. Archived items only with include_archived.

    Projects are left out: they hold no work of their own, so nothing that plans,
    checks in or shows blocks needs them (see list_projects).
    """
    where = " WHERE user_id = app_user() AND flex_preset != 'project'" + ("" if include_archived else " AND NOT archived")
    return _items(conn, conn.execute(f"SELECT * FROM items{where} ORDER BY seq").fetchall())


def list_projects(conn: Connection) -> list[Item]:
    """Every project that isn't archived, in the order added (Milestone 10)."""
    rows = conn.execute("SELECT * FROM items WHERE user_id = app_user() AND flex_preset = 'project' AND NOT archived ORDER BY seq")
    return _items(conn, rows.fetchall())


def list_subtasks(conn: Connection, parent_id: UUID) -> list[Item]:
    """An item's subtasks that aren't archived, in the order added."""
    rows = conn.execute("SELECT * FROM items WHERE parent_id = %s AND user_id = app_user() AND NOT archived ORDER BY seq", (str(parent_id),))
    return _items(conn, rows.fetchall())


def archive_item(conn: Connection, item_id: UUID, moment: datetime) -> list[Block]:
    """Archive an item and its subtasks, keeping their history. Returns the blocks removed.

    Archived items leave the app: list_items and list_blocks skip them and
    their blocks, so nothing plans or shows them. Their planned blocks that
    haven't started are deleted, other items stop depending on them, and
    constraints stop naming them (see _drop_deleted_targets).
    """
    ids = _with_subtasks(conn, item_id)
    removed = [
        b for b in list_blocks(conn) if b.item_id in ids and b.status is BlockStatus.PLANNED and b.start > moment
    ]
    marks = [(str(i),) for i in ids]
    _many(conn, "UPDATE items SET archived = true WHERE id = %s AND user_id = app_user()", marks)
    _many(
        conn,
        "DELETE FROM item_deps WHERE (depends_on = %s OR item_id = %s) AND user_id = app_user()",
        [(m[0], m[0]) for m in marks],
    )
    _many(conn, "DELETE FROM blocks WHERE id = %s AND user_id = app_user()", [(str(b.id),) for b in removed])
    _drop_deleted_targets(conn)
    return removed


def is_archived(conn: Connection, item_id: UUID) -> bool:
    row = conn.execute("SELECT archived FROM items WHERE id = %s AND user_id = app_user()", (str(item_id),)).fetchone()
    return bool(row and row["archived"])


def _with_subtasks(conn: Connection, item_id: UUID) -> set[UUID]:
    ids, frontier = {item_id}, [item_id]
    while frontier:
        rows = conn.execute("SELECT id FROM items WHERE parent_id = %s AND user_id = app_user()", (str(frontier.pop()),)).fetchall()
        for row in rows:
            child = row["id"]
            if child not in ids:
                ids.add(child)
                frontier.append(child)
    return ids


def delete_item(conn: Connection, item_id: UUID) -> None:
    """Delete an item. Its blocks, subtasks and dependency links go with it, and so does
    every constraint's reference to it (see _drop_deleted_targets)."""
    conn.execute("DELETE FROM items WHERE id = %s AND user_id = app_user()", (str(item_id),))
    _drop_deleted_targets(conn)


def _drop_deleted_targets(conn: Connection) -> None:
    """Remove ids of items and series that no longer exist (or are archived) from every constraint's targets.

    A series counts as existing while it is stored or any item still points to
    it, since occurrences imported before series were stored point to series
    that were never saved. A constraint left with no targets at all is
    deleted: no targets would mean "every item", turning a rule for one item
    into a rule for everything. The solver refuses unknown ids on purpose, so
    without this, deleting an item a constraint names would stop every week
    from planning.
    """
    items = {str(row["id"]) for row in conn.execute("SELECT id FROM items WHERE user_id = app_user() AND NOT archived")}
    series = {str(row["id"]) for row in conn.execute("SELECT id FROM series WHERE user_id = app_user()")}
    series |= {str(row["series_id"]) for row in conn.execute("SELECT series_id FROM items WHERE user_id = app_user() AND series_id IS NOT NULL")}
    for row in conn.execute("SELECT id, params FROM constraints WHERE user_id = app_user()").fetchall():
        params = row["params"]
        item_ids, series_ids = params.get("item_ids") or [], params.get("series_ids") or []
        kept_items = [i for i in item_ids if str(i) in items]
        kept_series = [i for i in series_ids if str(i) in series]
        if len(kept_items) == len(item_ids) and len(kept_series) == len(series_ids):
            continue
        if not kept_items and not kept_series:
            conn.execute("DELETE FROM constraints WHERE id = %s AND user_id = app_user()", (row["id"],))
            continue
        for key, kept in (("item_ids", kept_items), ("series_ids", kept_series)):
            if key in params:
                params[key] = kept
        conn.execute("UPDATE constraints SET params = %s WHERE id = %s AND user_id = app_user()", (dump_json(params), row["id"]))


def mark_hand_edited(conn: Connection, item_id: UUID) -> None:
    """Record that an item was edited directly, so a series edit won't rebuild it."""
    conn.execute("UPDATE items SET hand_edited = true WHERE id = %s AND user_id = app_user()", (str(item_id),))


def hand_edited(conn: Connection, item_id: UUID) -> bool:
    row = conn.execute("SELECT hand_edited FROM items WHERE id = %s AND user_id = app_user()", (str(item_id),)).fetchone()
    return bool(row and row["hand_edited"])


def _items(conn: Connection, rows: list[dict[str, Any]]) -> list[Item]:
    """Items from their rows, with every row's dependencies loaded in one query, not one per item: each
    query is a round trip, and through a pooler in another region that's tens of milliseconds each."""
    if not rows:
        return []
    deps: dict[UUID, list[UUID]] = {row["id"]: [] for row in rows}
    for dep in conn.execute(
        "SELECT item_id, depends_on FROM item_deps WHERE item_id = ANY(%s) AND user_id = app_user() ORDER BY item_id, position",
        ([row["id"] for row in rows],),
    ):
        deps[dep["item_id"]].append(dep["depends_on"])
    return [_item(row, deps[row["id"]]) for row in rows]


def _item(row: dict[str, Any], depends_on: list[UUID]) -> Item:
    return Item(
        id=row["id"],
        title=row["title"],
        flex_preset=FlexPreset(row["flex_preset"]),
        preset_params=row["preset_params"],
        checkable=row["checkable"],
        estimate_min=row["estimate_min"],
        deadline=_from_moment(row["deadline"]),
        parent_id=row["parent_id"],
        depends_on=depends_on,
        max_chunk_min=row["max_chunk_min"],
        min_chunk_min=row["min_chunk_min"],
        one_block_per_day=row["one_block_per_day"],
        keep_length=row["keep_length"],
        on_miss=OnMiss(row["on_miss"]),
        catch_up_of=row["catch_up_of"],
        series_id=row["series_id"],
        occurrence_date=row["occurrence_date"],
        completed_at=_from_moment(row["completed_at"]),
    )


# Series


def put_series(conn: Connection, series: Series, source: str | None = None) -> None:
    """Insert or update a series. Like items, an update keeps its source."""
    _write_series(conn, series, source)


def _write_series(conn: Connection, series: Series, source: str | None) -> None:
    rule = {"freq": series.rule.freq, "interval": series.rule.interval, "weekdays": series.rule.weekdays}
    t = series.template
    template = {
        "flex_preset": t.flex_preset.value,
        "preset_params": t.preset_params,
        "estimate_min": t.estimate_min,
        "deadline_time": t.deadline_time,
        "checkable": t.checkable,
        "on_miss": t.on_miss.value,
        "max_chunk_min": t.max_chunk_min,
        "one_block_per_day": t.one_block_per_day,
        "keep_length": t.keep_length,
    }
    conn.execute(
        """
        INSERT INTO series (id, title, rule, timezone, start_date, end_date, skipped_dates, template, source)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            title = excluded.title, rule = excluded.rule, timezone = excluded.timezone,
            start_date = excluded.start_date, end_date = excluded.end_date,
            skipped_dates = excluded.skipped_dates, template = excluded.template
        """,
        (
            str(series.id),
            series.title,
            dump_json(rule),
            series.timezone,
            series.start_date,
            series.end_date,
            dump_json(series.skipped_dates),
            dump_json(template),
            source,
        ),
    )


def get_series(conn: Connection, series_id: UUID) -> Series | None:
    row = conn.execute("SELECT * FROM series WHERE id = %s AND user_id = app_user()", (str(series_id),)).fetchone()
    return _series(row) if row else None


def series_source(conn: Connection, series_id: UUID) -> str | None:
    """The week file a series was imported from, or None if it was added in the app (or is gone)."""
    row = conn.execute("SELECT source FROM series WHERE id = %s AND user_id = app_user()", (str(series_id),)).fetchone()
    return row["source"] if row else None


def list_series(conn: Connection) -> list[Series]:
    return [_series(row) for row in conn.execute("SELECT * FROM series WHERE user_id = app_user() ORDER BY seq")]


def delete_series(conn: Connection, series_id: UUID) -> None:
    """Delete a series and every occurrence of it (their blocks go with them), and drop it from constraints."""
    conn.execute("DELETE FROM items WHERE series_id = %s AND user_id = app_user()", (str(series_id),))
    conn.execute("DELETE FROM series WHERE id = %s AND user_id = app_user()", (str(series_id),))
    _drop_deleted_targets(conn)


def _series(row: dict[str, Any]) -> Series:
    rule = row["rule"]
    t = row["template"]
    template = ItemTemplate(
        flex_preset=FlexPreset(t["flex_preset"]),
        preset_params=t["preset_params"],
        estimate_min=t["estimate_min"],
        deadline_time=t["deadline_time"],
        checkable=t["checkable"],
        on_miss=OnMiss(t["on_miss"]),
        max_chunk_min=t["max_chunk_min"],
        one_block_per_day=t["one_block_per_day"],
        keep_length=t.get("keep_length", False),  # added later than the other fields
    )
    return Series(
        id=row["id"],
        title=row["title"],
        rule=Rule(rule["freq"], rule["interval"], rule["weekdays"]),
        timezone=row["timezone"],
        start_date=row["start_date"],
        end_date=row["end_date"],
        skipped_dates=row["skipped_dates"],
        template=template,
    )


# Blocks


def acknowledge_shortfall(conn: Connection, item_id: UUID, gets: int) -> None:
    """Remember that an item getting `gets` sessions was accepted, so its banner hides."""
    conn.execute(
        "INSERT INTO shortfall_acks (item_id, gets) VALUES (%s, %s) ON CONFLICT (item_id) DO UPDATE SET gets = excluded.gets",
        (item_id, gets),
    )


def shortfall_acks(conn: Connection) -> dict[UUID, int]:
    """Accepted shortfalls: item id to the number of sessions that was accepted."""
    return {row["item_id"]: row["gets"] for row in conn.execute("SELECT item_id, gets FROM shortfall_acks WHERE user_id = app_user()")}


def put_blocks(conn: Connection, blocks: list[Block]) -> None:
    """Insert or replace blocks."""
    _write_blocks(conn, blocks)


def _write_blocks(conn: Connection, blocks: list[Block]) -> None:
    _many(conn, 
        """
        INSERT INTO blocks (id, item_id, start, "end", locked, status, completed_at, actual_min, missed_action, logged, early)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            item_id = excluded.item_id, start = excluded.start, "end" = excluded."end", locked = excluded.locked,
            status = excluded.status, completed_at = excluded.completed_at, actual_min = excluded.actual_min,
            missed_action = excluded.missed_action, logged = excluded.logged, early = excluded.early
        """,
        [
            (
                str(b.id),
                str(b.item_id),
                _moment(b.start),
                _moment(b.end),
                b.locked,
                b.status.value,
                _moment(b.completed_at),
                b.actual_min,
                None if b.missed_action is None else b.missed_action.value,
                b.logged,
                b.early,
            )
            for b in blocks
        ],
    )


def list_blocks(
    conn: Connection,
    start: datetime | None = None,
    end: datetime | None = None,
    include_archived: bool = False,
) -> list[Block]:
    """Blocks by start time. With `start` and `end`, only blocks that overlap [start, end).

    Blocks of archived items only with include_archived.
    """
    query = "SELECT blocks.* FROM blocks JOIN items ON items.user_id = blocks.user_id AND items.id = blocks.item_id"
    conditions: list[str] = ["blocks.user_id = app_user()"] + ([] if include_archived else ["NOT items.archived"])
    args: list[str | None] = []
    if start is not None and end is not None:
        conditions.append('blocks.start < %s AND blocks."end" > %s')
        args = [_moment(end), _moment(start)]
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    rows = conn.execute(query + " ORDER BY blocks.start, blocks.id", args)
    return [
        Block(
            id=row["id"],
            item_id=row["item_id"],
            start=_from_moment(row["start"]),
            end=_from_moment(row["end"]),
            locked=row["locked"],
            status=BlockStatus(row["status"]),
            completed_at=_from_moment(row["completed_at"]),
            actual_min=row["actual_min"],
            missed_action=None if row["missed_action"] is None else OnMiss(row["missed_action"]),
            logged=row["logged"],
            early=row["early"],
        )
        for row in rows
    ]


def delete_blocks(conn: Connection, block_ids: list[UUID]) -> None:
    _many(conn, "DELETE FROM blocks WHERE id = %s AND user_id = app_user()", [(str(i),) for i in block_ids])


# Work frames


def put_work_frame(conn: Connection, frame: WorkFrame) -> None:
    _write_work_frame(conn, frame)


def _write_work_frame(conn: Connection, frame: WorkFrame) -> None:
    conn.execute(
        """
        INSERT INTO work_frames (id, name, weekdays, start_time, end_time, timezone)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            name = excluded.name, weekdays = excluded.weekdays, start_time = excluded.start_time,
            end_time = excluded.end_time, timezone = excluded.timezone
        """,
        (
            str(frame.id),
            frame.name,
            list(frame.weekdays),
            frame.start_time,
            frame.end_time,
            frame.timezone,
        ),
    )


def list_work_frames(conn: Connection) -> list[WorkFrame]:
    return [
        WorkFrame(
            id=row["id"],
            name=row["name"],
            weekdays=row["weekdays"],
            start_time=row["start_time"],
            end_time=row["end_time"],
            timezone=row["timezone"],
        )
        for row in conn.execute("SELECT * FROM work_frames WHERE user_id = app_user() ORDER BY seq")
    ]


def delete_work_frame(conn: Connection, frame_id: UUID) -> None:
    conn.execute("DELETE FROM work_frames WHERE id = %s AND user_id = app_user()", (str(frame_id),))


# Constraints


def put_constraint(conn: Connection, constraint: Constraint, source: str | None = None) -> None:
    """Insert or update a constraint. Like items, an update keeps its source."""
    _write_constraint(conn, constraint, source)


def _write_constraint(conn: Connection, constraint: Constraint, source: str | None) -> None:
    conn.execute(
        """
        INSERT INTO constraints (id, kind, params, weight, hard, source) VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            kind = excluded.kind, params = excluded.params, weight = excluded.weight, hard = excluded.hard
        """,
        (str(constraint.id), constraint.kind, dump_json(constraint.params), constraint.weight, constraint.hard, source),
    )


def constraint_source(conn: Connection, constraint_id: UUID) -> str | None:
    """The week file a constraint was imported from, or None if it was added in the app (or is gone)."""
    row = conn.execute("SELECT source FROM constraints WHERE id = %s AND user_id = app_user()", (str(constraint_id),)).fetchone()
    return row["source"] if row else None


def list_constraints(conn: Connection) -> list[Constraint]:
    return [
        Constraint(
            id=row["id"],
            kind=row["kind"],
            params=row["params"],
            weight=row["weight"],
            hard=row["hard"],
        )
        for row in conn.execute("SELECT * FROM constraints WHERE user_id = app_user() ORDER BY seq")
    ]


def delete_constraint(conn: Connection, constraint_id: UUID) -> None:
    conn.execute("DELETE FROM constraints WHERE id = %s AND user_id = app_user()", (str(constraint_id),))


# Trials, the data version and the waiting proposal (Milestone 11b)


class Trial:
    """A savepoint that is rolled back when its block ends, unless keep() was called."""

    def __init__(self) -> None:
        self.kept = False

    def keep(self) -> None:
        self.kept = True


@contextmanager
def trial(conn: Connection) -> Iterator[Trial]:
    """Try changes inside the caller's transaction, then undo them unless kept (always undone on an error).

    A savepoint (a nested conn.transaction()), so a trial can open inside
    another. Nothing is committed either way.
    """
    attempt = Trial()
    with conn.transaction() as savepoint:
        yield attempt
        if not attempt.kept:
            raise psycopg.Rollback(savepoint)


def data_version(conn: Connection) -> int:
    """A number that goes up with every write to a user table (triggers bump it), so a proposal knows if it's stale."""
    return conn.execute("SELECT data_version FROM state WHERE user_id = app_user()").fetchone()["data_version"]


def snapshot(conn: Connection) -> str:
    """Every user table's rows as JSON, seq values included (lists come back in the order rows were added)."""
    parts = []
    for table in USER_TABLES:
        row = conn.execute(
            f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY {_ORDER[table]}), '[]')::text AS rows FROM {table} t WHERE t.user_id = app_user()"
        ).fetchone()
        parts.append(f"{json.dumps(table)}: {row['rows']}")
    return "{" + ", ".join(parts) + "}"


def restore(conn: Connection, saved: str) -> None:
    """Replace every user table's rows with a snapshot's. Foreign keys are checked once every row is back."""
    tables = json.loads(saved)
    conn.execute("SET CONSTRAINTS ALL DEFERRED")  # rows go back in table order, not dependency order
    for table in reversed(USER_TABLES):
        conn.execute(f"DELETE FROM {table} WHERE user_id = app_user()")
    for table in USER_TABLES:
        conn.execute(
            f"INSERT INTO {table} OVERRIDING SYSTEM VALUE SELECT * FROM jsonb_populate_recordset(NULL::{table}, %s) WHERE user_id = app_user()",
            (json.dumps(tables[table]),),
        )
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")  # checks the rows now, and the rest of the transaction right away
    reset_sequences(conn)


def reset_sequences(conn: Connection) -> None:
    """Move each seq column's sequence past the highest value stored, after rows were inserted with explicit seqs.

    Only ever forward: a sequence is shared by every user, and the rows this
    transaction can see may all be older than other users' rows.
    """
    for table in SEQ_TABLES:
        sequence = conn.execute("SELECT pg_get_serial_sequence(%s, 'seq') AS name", (table,)).fetchone()["name"]
        conn.execute(
            f"SELECT setval(%s, top) FROM (SELECT max(seq) AS top FROM {table}) highest"
            f" WHERE top > (SELECT last_value FROM {sequence})",
            (sequence,),
        )


@dataclass(slots=True)
class StoredProposal:
    """A change worked out and held until Accept or Discard (Milestone 8), kept in the database."""

    summary: str
    left_over: list[tuple[UUID, int]]  # items with more work left over than before, and how many minutes
    weeks: list[date]  # the weeks the change re-planned
    blocks_before: list[tuple[UUID, datetime, datetime]]  # every block before the change: id, start, end
    snapshot: str  # the user tables after the change (see snapshot())
    base_version: int  # the data version it was made from; Accept refuses it once that moved on


def save_proposal(conn: Connection, proposal: StoredProposal) -> None:
    conn.execute(
        """
        INSERT INTO proposal (summary, left_over, weeks, blocks_before, snapshot, base_version)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE SET
            summary = excluded.summary, left_over = excluded.left_over, weeks = excluded.weeks,
            blocks_before = excluded.blocks_before, snapshot = excluded.snapshot, base_version = excluded.base_version
        """,
        (
            proposal.summary,
            dump_json([[item_id, minutes] for item_id, minutes in proposal.left_over]),
            dump_json(proposal.weeks),
            dump_json([list(block) for block in proposal.blocks_before]),
            proposal.snapshot,
            proposal.base_version,
        ),
    )


def load_proposal(conn: Connection) -> StoredProposal | None:
    row = conn.execute("SELECT * FROM proposal WHERE user_id = app_user()").fetchone()
    if row is None:
        return None
    return StoredProposal(
        summary=row["summary"],
        left_over=[(item_id, minutes) for item_id, minutes in row["left_over"]],
        weeks=row["weeks"],
        blocks_before=[(block_id, start, end) for block_id, start, end in row["blocks_before"]],
        snapshot=row["snapshot"],
        base_version=row["base_version"],
    )


def proposal_waiting(conn: Connection) -> bool:
    return conn.execute("SELECT 1 FROM proposal WHERE user_id = app_user()").fetchone() is not None


def drop_proposal(conn: Connection) -> None:
    conn.execute("DELETE FROM proposal WHERE user_id = app_user()")


@dataclass(slots=True)
class UndoAction:
    """The last check-off (Part B), kept for its Undo toast."""

    summary: str  # "Marked Write tests done"
    snapshot: str  # the rows it touched, before and after (see touched_rows), as JSON
    data_version: int  # the data version right after it, for the record
    created_at: datetime  # UTC


def save_undo(conn: Connection, summary: str, saved: str, data_version: int, moment: datetime) -> None:
    """Keep `saved` (what a check-off touched) as the user's one undo, replacing any older one."""
    conn.execute(
        """
        INSERT INTO undo_actions (summary, snapshot, data_version, created_at) VALUES (%s, %s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE SET
            summary = excluded.summary, snapshot = excluded.snapshot,
            data_version = excluded.data_version, created_at = excluded.created_at
        """,
        (summary, saved, data_version, _moment(moment)),
    )


def load_undo(conn: Connection) -> UndoAction | None:
    row = conn.execute("SELECT * FROM undo_actions WHERE user_id = app_user()").fetchone()
    if row is None:
        return None
    return UndoAction(row["summary"], row["snapshot"], row["data_version"], _from_moment(row["created_at"]))


def drop_undo(conn: Connection) -> None:
    conn.execute("DELETE FROM undo_actions WHERE user_id = app_user()")


def touched_rows(conn: Connection, item_ids: list[UUID], block_ids: list[UUID]) -> dict[str, dict[str, Any]]:
    """The stored rows of these items and blocks, by id, as JSON values (a missing one is left out).

    Taken before and after a check-off, so Undo can put back exactly what it changed, and only
    while those rows are still as it left them. Two statements, however many rows.
    """
    rows: dict[str, dict[str, Any]] = {}
    for table, ids in (("items", item_ids), ("blocks", block_ids)):
        found = conn.execute(
            f"SELECT id::text AS id, to_jsonb(t) AS row FROM {table} t WHERE t.user_id = app_user() AND t.id = ANY(%s)",
            ([str(i) for i in ids],),
        ).fetchall()
        rows[table] = {r["id"]: r["row"] for r in found}
    return rows


def put_back(conn: Connection, before: dict[str, dict[str, Any]], block_ids: list[UUID]) -> None:
    """Undo a check-off: the blocks in `block_ids` go back to their `before` rows (or go, if they had
    none), and each item's completed_at goes back to its `before` value, the one item field a check-off
    changes."""
    conn.execute("DELETE FROM blocks WHERE user_id = app_user() AND id = ANY(%s)", ([str(i) for i in block_ids],))
    conn.execute(
        "INSERT INTO blocks SELECT * FROM jsonb_populate_recordset(NULL::blocks, %s) WHERE user_id = app_user()",
        (json.dumps(list(before["blocks"].values())),),
    )
    conn.execute(
        "UPDATE items t SET completed_at = r.completed_at FROM jsonb_populate_recordset(NULL::items, %s) r"
        " WHERE t.id = r.id AND t.user_id = app_user()",
        (json.dumps(list(before["items"].values())),),
    )


def set_completed(conn: Connection, item_id: UUID, moment: datetime | None) -> None:
    """Mark an item done as a whole (Part B), or not done with None."""
    conn.execute(
        "UPDATE items SET completed_at = %s WHERE id = %s AND user_id = app_user()",
        (_moment(moment) if moment else None, str(item_id)),
    )


def delete_blocks_by_id(conn: Connection, block_ids: list[UUID]) -> None:
    """Delete these blocks in one statement."""
    if block_ids:
        conn.execute("DELETE FROM blocks WHERE user_id = app_user() AND id = ANY(%s)", ([str(i) for i in block_ids],))


def set_notice(conn: Connection, notice: str | None) -> None:
    """The one-time note for the next week response (say, why a proposal was dropped)."""
    conn.execute("UPDATE state SET notice = %s WHERE user_id = app_user()", (notice,))


def take_notice(conn: Connection) -> str | None:
    """The one-time note, cleared as it's read."""
    notice = conn.execute("SELECT notice FROM state WHERE user_id = app_user()").fetchone()["notice"]
    if notice is not None:
        set_notice(conn, None)
    return notice


# Users (Milestone 11d)


def ensure_state(conn: Connection) -> None:
    """Give the current user a state row (data version and notice), if they have none yet."""
    conn.execute("INSERT INTO state (data_version) VALUES (0) ON CONFLICT (user_id) DO NOTHING")


def set_up_user(conn: Connection, timezone: str) -> bool:
    """Start a new user off: a state row, default settings in `timezone`, and a weekday work frame.

    Every insert does nothing if the row is already there, so two first
    requests at once can't conflict. The frame is added only by the request
    that added the settings, so a user who deleted their frames doesn't get it
    back. Returns whether this call set the user up.
    """
    ensure_state(conn)
    settings = SolverSettings(timezone)
    added = conn.execute(
        "INSERT INTO settings (key, value) VALUES (%s, %s), (%s, %s) ON CONFLICT (user_id, key) DO NOTHING",
        ("timezone", json.dumps(settings.timezone), "slot_min", json.dumps(settings.slot_min)),
    ).rowcount
    if added == 0:
        return False
    _write_work_frame(conn, WorkFrame("Weekdays", [0, 1, 2, 3, 4], time(9), time(18), timezone))
    return True


def was_deleted(conn: Connection, user_id: UUID) -> bool:
    """Whether the account was deleted, so an old token must not set it up again."""
    return conn.execute("SELECT 1 FROM deleted_users WHERE user_id = %s", (user_id,)).fetchone() is not None


def delete_user(conn: Connection) -> None:
    """Delete every row the current user owns and remember the account as deleted, its login still to go
    (login_deleted_at empty until mark_login_deleted; see api.delete_account and job.finish_deletions)."""
    user_id = _required_user(conn)
    for table in reversed(USER_TABLES + ("state", "proposal", "push_subscriptions", "check_in_notifications", "undo_actions")):
        conn.execute(f"DELETE FROM {table} WHERE user_id = app_user()")
    conn.execute("INSERT INTO deleted_users (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (user_id,))


def mark_login_deleted(conn: Connection, user_id: UUID) -> None:
    """Record that a deleted account's Supabase login is gone too, so nothing retries it."""
    conn.execute(
        "UPDATE deleted_users SET login_deleted_at = now() WHERE user_id = %s AND login_deleted_at IS NULL", (user_id,)
    )


DELETIONS_PER_TICK = 10


def deletions_waiting(conn: Connection, limit: int = DELETIONS_PER_TICK) -> list[UUID]:
    """Deleted accounts whose login may still be there, oldest first (the job's role reads every account's)."""
    rows = conn.execute(
        "SELECT user_id FROM deleted_users WHERE login_deleted_at IS NULL ORDER BY deleted_at LIMIT %s", (limit,)
    )
    return [row["user_id"] for row in rows]


def count_deletions_waiting(conn: Connection) -> int:
    return conn.execute("SELECT count(*) AS n FROM deleted_users WHERE login_deleted_at IS NULL").fetchone()["n"]


# Push subscriptions (Milestone 11e). Not a user table: proposals and Accept never touch them.


@dataclass(frozen=True)
class PushSubscription:
    """One device's Web Push subscription: where to send, and the keys that encrypt for it."""

    endpoint: str
    p256dh: str
    auth: str


def save_push_subscription(conn: Connection, subscription: PushSubscription) -> None:
    """Save this device's subscription for the current user, taking the endpoint over from any other user.

    Goes through save_push_subscription() in the database (migration 004), which may move a row
    row-level security hides from the caller; mycal_app can't insert or update the table itself.
    """
    _required_user(conn)
    conn.execute(
        "SELECT save_push_subscription(%s, %s, %s)", (subscription.endpoint, subscription.p256dh, subscription.auth)
    )


def delete_push_subscription(conn: Connection, endpoint: str) -> bool:
    """Forget the current user's subscription for `endpoint`. Whether there was one."""
    return conn.execute("DELETE FROM push_subscriptions WHERE endpoint = %s AND user_id = app_user()", (endpoint,)).rowcount > 0


def push_subscriptions(conn: Connection) -> list[PushSubscription]:
    """The current user's subscriptions, oldest first."""
    rows = conn.execute(
        "SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = app_user() ORDER BY created_at, endpoint"
    )
    return [PushSubscription(row["endpoint"], row["p256dh"], row["auth"]) for row in rows]


# The check-in job (Milestone 11e). It connects as mycal_job (migration 006): the functions marked "as the
# job" read across users through that role's policies; act_as() switches to mycal_app for one user's work.

JOB_URL_ENV = "MYCAL_JOB_DATABASE_URL"


def users_with_due_check_ins(conn: Connection, moment: datetime, notify_within: timedelta, grace: timedelta) -> list[UUID]:
    """As the job: users with a checkable session still unanswered that ended within `notify_within`
    (to notify) or `grace` ago or more (to count as unanswered)."""
    rows = conn.execute(
        """
        SELECT DISTINCT b.user_id FROM blocks b JOIN items i ON i.user_id = b.user_id AND i.id = b.item_id
        WHERE i.checkable AND b.status = 'planned' AND b."end" <= %(now)s
          AND (b."end" > %(now)s - %(within)s OR b."end" <= %(now)s - %(grace)s)
        ORDER BY 1
        """,
        {"now": moment, "within": notify_within, "grace": grace},
    )
    return [row["user_id"] for row in rows]


def act_as(conn: Connection, user_id: UUID) -> None:
    """As the job, inside a transaction: act for `user_id` under the API's own role and policies until it ends."""
    conn.execute("SET LOCAL ROLE mycal_app")
    _utc_for_this_transaction(conn)
    set_user(conn, user_id)


def claim_notification(conn: Connection, block_id: UUID) -> bool:
    """Mark the current user's session as notified. True only for the one transaction that marks it first."""
    row = conn.execute(
        "INSERT INTO check_in_notifications (user_id, block_id) VALUES (app_user(), %s)"
        " ON CONFLICT DO NOTHING RETURNING block_id",
        (block_id,),
    ).fetchone()
    return row is not None


def clear_notifications(conn: Connection, before: datetime) -> int:
    """As the job: forget notification marks older than `before` (their sessions are long past the window)."""
    return conn.execute("DELETE FROM check_in_notifications WHERE notified_at < %s", (before,)).rowcount


def forget_dead_subscription(conn: Connection, endpoint: str) -> bool:
    """As the job: delete a subscription the push service says is gone (404 or 410), whoever it belongs to."""
    return conn.execute("DELETE FROM push_subscriptions WHERE endpoint = %s", (endpoint,)).rowcount > 0


class ClaimRefused(Exception):
    """The placeholder's rows can't be claimed; the message says why and nothing changed."""


# The tables whose rows are moved by hand when claiming. item_deps, blocks and shortfall_acks point at
# items by (user_id, item_id) with ON UPDATE CASCADE, so they follow their items (as subtasks follow
# their project through parent_id).
_CLAIM_DIRECTLY = ("state", "settings", "series", "items", "work_frames", "constraints", "planned_weeks")


def claim_placeholder(conn: Connection, user_id: UUID) -> dict[str, int]:
    """Give every row the placeholder owns (rows from before users) to `user_id`, the account's first owner.

    Run as a role that gets past row-level security (the tables' owner on the
    local Postgres), inside the caller's transaction. The account must have no
    items yet; whatever its first sign-in set up (default settings, the
    Weekdays frame, its state) is replaced by the placeholder's own. A waiting
    proposal is dropped: its snapshot names the old owner. Returns how many
    rows the account owns afterwards, per table.
    """
    if user_id == PLACEHOLDER_USER:
        raise ClaimRefused("Give the account's own user id, not the placeholder's.")
    bypasses = conn.execute(
        "SELECT rolsuper OR rolbypassrls AS bypasses FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    if not bypasses or not bypasses["bypasses"]:
        raise ClaimRefused("Run it as the tables' owner (MYCAL_ADMIN_DATABASE_URL): row-level security hides other users' rows.")
    for owner in (user_id, PLACEHOLDER_USER):  # no request for either account writes meanwhile
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(owner),))
    if conn.execute("SELECT 1 FROM deleted_users WHERE user_id = %s", (user_id,)).fetchone():
        raise ClaimRefused("That account was deleted.")
    if not _owns_any(conn, PLACEHOLDER_USER, USER_TABLES):  # its state row alone is nothing to claim
        raise ClaimRefused("There is nothing to claim: no rows belong to the placeholder.")
    if conn.execute("SELECT 1 FROM items WHERE user_id = %s LIMIT 1", (user_id,)).fetchone():
        raise ClaimRefused("That account already has items. Claim into an account that has only signed in.")

    conn.execute("SET CONSTRAINTS ALL DEFERRED")  # links are checked once every row has moved
    for table in reversed(USER_TABLES + ("state", "proposal")):
        conn.execute(f"DELETE FROM {table} WHERE user_id = %s", (user_id,))
    conn.execute("DELETE FROM proposal WHERE user_id = %s", (PLACEHOLDER_USER,))
    for table in _CLAIM_DIRECTLY:
        conn.execute(f"UPDATE {table} SET user_id = %s WHERE user_id = %s", (user_id, PLACEHOLDER_USER))
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    if _owns_any(conn, PLACEHOLDER_USER, USER_TABLES + ("state", "proposal")):
        raise RuntimeError("some rows still belong to the placeholder after claiming")
    return {
        table: conn.execute(f"SELECT count(*) AS n FROM {table} WHERE user_id = %s", (user_id,)).fetchone()["n"]
        for table in USER_TABLES + ("state",)
    }


class CopyRefused(Exception):
    """copy_user won't copy: the message says why. Nothing was changed."""


def copy_user(source: Connection, target: Connection, user_id: UUID, replace: bool = False) -> dict[str, int]:
    """Copy every row `user_id` owns from `source` into `target` (Milestone 11e: the Mac's database to
    Supabase), inside the callers' transactions. The same Supabase user, and the same row ids, on both.

    It acts as the user (set_user), so the row policies limit it to their rows whichever role runs it.
    Returns the rows the user owns in `target` afterwards, per table. See read_user and write_user.
    """
    return write_user(target, user_id, read_user(source, user_id), replace)


def read_user(conn: Connection, user_id: UUID) -> str:
    """Every row `user_id` owns, as snapshot()'s JSON. Refuses (CopyRefused) an account with no items."""
    set_user(conn, user_id)
    lock_user(conn)
    saved = snapshot(conn)
    if not json.loads(saved)["items"]:
        raise CopyRefused(f"{user_id} has no items to copy.")
    return saved


def write_user(conn: Connection, user_id: UUID, saved: str, replace: bool = False) -> dict[str, int]:
    """Replace `user_id`'s rows with read_user's copy; with items there already, only when `replace` is set.

    The state row stays (its data version only goes up, so a page open on the old rows sees they changed)
    and a waiting proposal and the last check-off's undo are dropped (their snapshots are of the old rows).
    Push subscriptions and notification
    marks belong to devices and the hosted job, so they're neither copied nor touched. Refuses (CopyRefused)
    a deleted account, and raises if the rows written differ in number from the copy's, so the caller's
    transaction rolls back.
    """
    set_user(conn, user_id)
    lock_user(conn)
    if conn.execute("SELECT 1 FROM deleted_users WHERE user_id = app_user()").fetchone():
        raise CopyRefused("That account was deleted.")
    there = conn.execute("SELECT count(*) AS n FROM items WHERE user_id = app_user()").fetchone()["n"]
    if there and not replace:
        raise CopyRefused(f"That account already has {there} items there. Add --replace to replace everything it owns.")

    conn.execute("DELETE FROM proposal WHERE user_id = app_user()")
    drop_undo(conn)
    ensure_state(conn)
    restore(conn, saved)

    expected = {table: len(rows) for table, rows in json.loads(saved).items()}
    written = {
        table: conn.execute(f"SELECT count(*) AS n FROM {table} WHERE user_id = app_user()").fetchone()["n"]
        for table in USER_TABLES
    }
    if written != expected:
        raise RuntimeError(f"the rows written don't match the copy: {written} != {expected}")
    return written


def _owns_any(conn: Connection, user_id: UUID, tables: tuple[str, ...]) -> bool:
    return any(conn.execute(f"SELECT 1 FROM {table} WHERE user_id = %s LIMIT 1", (user_id,)).fetchone() for table in tables)


# JSON with tagged values


def dump_json(value: Any) -> str:
    return json.dumps(_tag(value), sort_keys=True)


def load_json(text: str) -> Any:
    return json.loads(text, object_hook=_untag)


def _tag(value: Any) -> Any:
    """Turn values JSON has no type for into {"$type": ..., "value": ...}."""
    if isinstance(value, datetime):  # before date: a datetime is also a date
        return {"$type": "datetime", "value": _moment(value)}
    if isinstance(value, date):
        return {"$type": "date", "value": value.isoformat()}
    if isinstance(value, time):
        return {"$type": "time", "value": value.isoformat()}
    if isinstance(value, UUID):
        return {"$type": "uuid", "value": str(value)}
    if isinstance(value, Window):
        return {"$type": "window", "start": _moment(value.start), "end": _moment(value.end)}
    if isinstance(value, dict):
        return {key: _tag(v) for key, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_tag(v) for v in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError(f"Can't store {type(value).__name__} in JSON: {value!r}")


def _untag(obj: dict[str, Any]) -> Any:
    kind = obj.get("$type")
    if kind == "datetime":
        return _from_moment(obj["value"])
    if kind == "date":
        return date.fromisoformat(obj["value"])
    if kind == "time":
        return time.fromisoformat(obj["value"])
    if kind == "uuid":
        return UUID(obj["value"])
    if kind == "window":
        return Window(_from_moment(obj["start"]), _from_moment(obj["end"]))
    return obj


# Column helpers


def _moment(value: datetime | None) -> str | None:
    """A UTC moment as ISO text (in tagged JSON, and as a timestamptz parameter)."""
    return value.astimezone(UTC).isoformat() if value is not None else None


def _from_moment(value: datetime | str | None) -> datetime | None:
    """A timestamptz column's value, or ISO text from tagged JSON, as a UTC datetime."""
    if value is None:
        return None
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    return moment.astimezone(UTC)


def _many(conn: Connection, query: str, rows: Sequence[Sequence[Any]]) -> None:
    """Run `query` once per row (psycopg's connections have no executemany; cursors do)."""
    if rows:
        with conn.cursor() as cursor:
            cursor.executemany(query, rows)


def _id(value: UUID | None) -> str | None:
    return str(value) if value is not None else None
