"""`uv run mycal-migrate`: apply the migrations a database hasn't had yet, as the tables' owner.

The only way a migration reaches a database outside the tests: the API and the scripts check the schema
and refuse to start until it matches (store.check_schema). Run it from a Mac with the owner's URL,
never from a hosted machine, which only gets mycal_app's and the job role's URLs.
"""

from __future__ import annotations

import argparse
import sys

from mycal import auth, store


def main(argv: list[str] | None = None) -> int:
    auth.load_env_file()
    parser = argparse.ArgumentParser(prog="mycal-migrate", description=__doc__.split("\n")[0])
    parser.add_argument(
        "--database-url",
        default=None,
        help=f"the database as the tables' owner (default: ${store.ADMIN_URL_ENV} or {store.DEFAULT_ADMIN_URL})",
    )
    args = parser.parse_args(argv)
    try:
        ran = store.migrate_database(args.database_url)
    except (store.SchemaMismatch, store.AccessProblem) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"Applied {', '.join(ran)}." if ran else f"Already up to date (version {store.SCHEMA_VERSION}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
