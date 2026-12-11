"""Copy one account's rows from one database to another (Milestone 11e: the Mac's to Supabase), once.

    uv run python scripts/copy_user.py <user-id> --to <url> [--from <url>] [--replace]

Both URLs are the tables' owner (--from defaults to MYCAL_ADMIN_DATABASE_URL, the local mycal). Put
passwords in PGPASSWORD or ~/.pgpass, not in the URLs. The account is the same Supabase user on both
sides, so its sign-in finds the copy. It runs in one transaction on each database: everything is copied
or nothing is, and it rolls back if the copied row counts differ from the source's. The account's rows
on the target are replaced; if it has items there, only with --replace. Both databases must have exactly
this code's migrations. See store.copy_user.
"""

from __future__ import annotations

import argparse
import sys
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from mycal import store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("user_id", type=UUID, help="the account's Supabase user id")
    parser.add_argument("--to", required=True, help="the database to copy into, as the tables' owner")
    parser.add_argument("--from", dest="source", help="the database to copy from, as the tables' owner (default: MYCAL_ADMIN_DATABASE_URL)")
    parser.add_argument("--replace", action="store_true", help="replace the account's items on the target")
    args = parser.parse_args(argv)

    source_url = args.source or store.admin_database_url()
    with (
        psycopg.connect(source_url, autocommit=True, row_factory=dict_row) as source,
        psycopg.connect(args.to, autocommit=True, row_factory=dict_row) as target,
    ):
        store.prepare(source)
        store.prepare(target)
        try:
            for conn in (source, target):
                store.check_schema_on(conn)
            with source.transaction(), target.transaction():
                counts = store.copy_user(source, target, args.user_id, replace=args.replace)
        except (store.SchemaMismatch, store.CopyRefused) as refused:
            print(f"Nothing changed. {refused}", file=sys.stderr)
            return 1
    print(f"Copied {args.user_id}:")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
