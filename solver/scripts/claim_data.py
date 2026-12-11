"""Give the rows from before accounts to your account (Milestone 11d), once.

Every row that existed before users belongs to a placeholder owner (the nil
UUID) until it is claimed. Sign in once, so the account exists, then:

    uv run python scripts/claim_data.py <your-user-id>

Your user id is in Supabase: Authentication > Users. It runs in one
transaction as the tables' owner (MYCAL_ADMIN_DATABASE_URL, or
--database-url): everything moves or nothing does. It refuses if the account
already has items; what its first sign-in set up (default settings, the
Weekdays frame) is replaced by your own. See store.claim_placeholder.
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
    parser.add_argument("--database-url", help="the database as the tables' owner (default: MYCAL_ADMIN_DATABASE_URL)")
    args = parser.parse_args(argv)

    url = args.database_url or store.admin_database_url()
    try:
        store.check_schema(url)
    except store.SchemaMismatch as error:
        print(f"Nothing changed. {error}", file=sys.stderr)
        return 1
    with psycopg.connect(url, autocommit=True, row_factory=dict_row) as conn:
        store.prepare(conn)
        try:
            with conn.transaction():
                counts = store.claim_placeholder(conn, args.user_id)
        except store.ClaimRefused as refused:
            print(f"Nothing changed. {refused}", file=sys.stderr)
            return 1
    print(f"Claimed for {args.user_id}:")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
