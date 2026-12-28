"""Move a SQLite mycal database into Postgres, once (Milestone 11c).

Run from solver/:

    uv run python scripts/sqlite_to_postgres.py data/mycal.db
    uv run python scripts/sqlite_to_postgres.py data/mycal.db --database-url postgresql://localhost:5433/mycal

The SQLite file is only copied, never opened: it stays as a backup. The last
SQLite version of mycal (a temporary git worktree at SQLITE_COMMIT) opens the
copy first, which brings an older schema up to SQLITE_SCHEMA. The target must
be empty (a fresh database, migrated here). Everything is copied in one
transaction, keeping ids and the order rows were added (SQLite's rowid
becomes seq), then checked two ways before it commits:

    - Row counts: every table has as many rows as in SQLite.
    - One planned week: the week is planned again from both databases and the
      plans must match session for session. SQLite's side runs the old
      version on the copy; Postgres's side runs in a savepoint that is undone.
      The solver is deterministic, so the same data gives the same plan.

A waiting proposal isn't copied (its snapshot is in SQLite's format): accept
or discard it first. The one-time notice and the data version are copied.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from mycal import store
from mycal.planner import plan_weeks

SQLITE_COMMIT = "511135f"  # the last commit with the SQLite store
SQLITE_SCHEMA = 10
BOOLEANS = {
    "items": ("checkable", "one_block_per_day", "keep_length", "hand_edited", "archived"),
    "blocks": ("locked",),
    "constraints": ("hard",),
    "planned_weeks": ("feasible",),
}
JSON_ARRAYS = {"work_frames": ("weekdays",)}  # JSON text in SQLite, integer[] in Postgres


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("sqlite", type=Path, help="the SQLite file, for example data/mycal.db")
    parser.add_argument("--database-url", default=None, help=f"Postgres URL (default: {store.DEFAULT_URL})")
    parser.add_argument("--week", type=date.fromisoformat, default=None, help="the week to compare (default: the latest planned)")
    args = parser.parse_args(argv)
    try:
        print(move(args.sqlite, args.database_url, args.week))
    except (RuntimeError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


def move(path: Path, url: str | None, week: date | None) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"{path} doesn't exist")
    with tempfile.TemporaryDirectory(prefix="mycal-sqlite-") as scratch, _sqlite_mycal(Path(scratch) / "mycal") as old_mycal:
        copy = Path(scratch) / "copy.db"
        shutil.copyfile(path, copy)
        old_mycal(SQLITE_UPGRADE, str(copy))
        return _move(path, copy, old_mycal, url, week)


def _move(path: Path, copy: Path, old_mycal: OldMycal, url: str | None, week: date | None) -> str:
    old = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
    old.row_factory = sqlite3.Row
    try:
        version = old.execute("PRAGMA user_version").fetchone()[0]
        if version != SQLITE_SCHEMA:
            raise RuntimeError(f"{path} is at schema {version} after the upgrade, not {SQLITE_SCHEMA}")
        if old.execute("SELECT 1 FROM proposal").fetchone():
            raise RuntimeError("a proposed change is waiting in the SQLite database: accept or discard it first")
        rows = {table: [dict(row) for row in old.execute(f'SELECT rowid AS "rowid", * FROM {table} ORDER BY rowid')] for table in store.USER_TABLES}
        state = dict(old.execute("SELECT data_version, notice FROM state").fetchone())
        planned = [date.fromisoformat(r["week_start"]) for r in rows["planned_weeks"]]
    finally:
        old.close()
    if week is None:
        if not planned:
            raise RuntimeError("no week has a stored plan to compare; pass --week")
        week = max(planned)

    store.migrate_database()
    conn = store.connect(url)
    try:
        with conn.transaction():
            store.set_user(conn, store.PLACEHOLDER_USER)  # the rows go to the placeholder owner; see claim_data.py
            store.ensure_state(conn)
            store.lock_user(conn)
            filled = [t for t in store.USER_TABLES if conn.execute(f"SELECT 1 FROM {t} WHERE user_id = app_user() LIMIT 1").fetchone()]
            if filled:
                raise RuntimeError(f"the placeholder owner already has rows ({', '.join(filled)}); use a fresh database")
            _copy(conn, rows, state)
            counts = _check_counts(conn, rows)
            moment = datetime.now(UTC)
            postgres_plan = _plan_in_postgres(conn, week, moment)
            sqlite_plan = [tuple(b) for b in json.loads(old_mycal(SQLITE_PLANNER, str(copy), week.isoformat(), moment.isoformat()))]
            if postgres_plan != sqlite_plan:
                raise RuntimeError(_plan_diff(sqlite_plan, postgres_plan))
    finally:
        conn.close()
    lines = [f"Moved {path} into Postgres. Rows per table (same in both):"]
    lines += [f"  {table}: {count}" for table, count in counts.items()]
    lines.append(f"Planned the week of {week} again in both: {len(postgres_plan)} blocks, identical.")
    return "\n".join(lines)


def _copy(conn: store.Connection, rows: dict[str, list[dict[str, Any]]], state: dict[str, Any]) -> None:
    conn.execute("SET CONSTRAINTS ALL DEFERRED")  # rows go in table order, not dependency order
    for table in store.USER_TABLES:
        for row in rows[table]:
            values = _converted(table, row)
            columns = ", ".join(f'"{name}"' for name in values)
            marks = ", ".join("%s" for _ in values)
            conn.execute(f"INSERT INTO {table} ({columns}) OVERRIDING SYSTEM VALUE VALUES ({marks})", list(values.values()))
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    store.reset_sequences(conn)
    conn.execute(
        "UPDATE state SET data_version = %s, notice = %s WHERE user_id = app_user()", (state["data_version"], state["notice"])
    )


def _converted(table: str, row: dict[str, Any]) -> dict[str, Any]:
    """A SQLite row as Postgres values: rowid becomes seq (where the table has one), 0/1 become booleans."""
    values = dict(row)
    rowid = values.pop("rowid")
    if table in store.SEQ_TABLES:
        values["seq"] = rowid
    for name in BOOLEANS.get(table, ()):
        values[name] = bool(values[name])
    for name in JSON_ARRAYS.get(table, ()):
        values[name] = json.loads(values[name])
    return values  # ISO moments, dates and JSON text cast to timestamptz, date and jsonb on insert


def _check_counts(conn: store.Connection, rows: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    counts = {}
    for table in store.USER_TABLES:
        count = conn.execute(f"SELECT count(*) AS n FROM {table} WHERE user_id = app_user()").fetchone()["n"]
        if count != len(rows[table]):
            raise RuntimeError(f"{table}: {len(rows[table])} rows in SQLite but {count} in Postgres")
        counts[table] = count
    return counts


Plan = list[tuple[str, str, str, str]]  # item id, start, end (UTC ISO), status, sorted (new blocks get new ids)


def _plan_in_postgres(conn: store.Connection, week: date, moment: datetime) -> Plan:
    with store.trial(conn):  # undone: only the copy is kept
        settings = store.load_settings(conn)
        if settings is None:
            raise RuntimeError("no settings in the database")
        store.clear_plans(conn)
        plan_weeks(conn, settings, week, week, moment)
        return _week_blocks(store.list_blocks(conn), week)


def _week_blocks(blocks: list[Any], week: date) -> Plan:
    start = datetime.combine(week - timedelta(days=1), datetime.min.time(), UTC)  # a day of margin each side
    end = start + timedelta(days=9)
    return sorted(
        (str(b.item_id), b.start.astimezone(UTC).isoformat(), b.end.astimezone(UTC).isoformat(), b.status.value)
        for b in blocks
        if start <= b.start < end
    )


# Runs inside the SQLite-era worktree: plan `week` on the copy and print its blocks as JSON.
SQLITE_PLANNER = """
import json, sys
from datetime import UTC, date, datetime, timedelta
from mycal import store
from mycal.planner import plan_weeks
path, week, moment = sys.argv[1], date.fromisoformat(sys.argv[2]), datetime.fromisoformat(sys.argv[3])
conn = store.connect(path)
settings = store.load_settings(conn)
store.clear_plans(conn)
plan_weeks(conn, settings, week, week, moment)
start = datetime.combine(week - timedelta(days=1), datetime.min.time(), UTC)
end = start + timedelta(days=9)
print(json.dumps(sorted(
    [str(b.item_id), b.start.astimezone(UTC).isoformat(), b.end.astimezone(UTC).isoformat(), b.status.value]
    for b in store.list_blocks(conn) if start <= b.start < end
)))
"""


OldMycal = Callable[..., str]  # runs Python code in the SQLite-era worktree with arguments, returns its output


@contextmanager
def _sqlite_mycal(worktree: Path) -> Iterator[OldMycal]:
    """A temporary git worktree at SQLITE_COMMIT, and a way to run code in it (removed afterwards)."""
    repo = Path(__file__).resolve().parents[2]
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(worktree), SQLITE_COMMIT], check=True, capture_output=True)

    def run(code: str, *args: str) -> str:
        command = ["uv", "run", "--quiet", "--directory", str(worktree / "solver"), "python", "-c", code, *args]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"the SQLite-era mycal failed:\n{result.stderr}")
        return result.stdout

    try:
        yield run
    finally:
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(worktree)], check=True, capture_output=True)


# Runs inside the SQLite-era worktree: open the copy, which migrates it, and commit.
SQLITE_UPGRADE = """
import sys
from mycal import store
store.connect(sys.argv[1]).commit()
"""


def _plan_diff(sqlite_plan: Plan, postgres_plan: Plan) -> str:
    only_sqlite = sorted(set(sqlite_plan) - set(postgres_plan))
    only_postgres = sorted(set(postgres_plan) - set(sqlite_plan))
    lines = ["the week planned differently from the two databases, so nothing was committed:"]
    lines += [f"  only from SQLite:   {b}" for b in only_sqlite]
    lines += [f"  only from Postgres: {b}" for b in only_postgres]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
