"""The test database (Milestone 11c): a real Postgres, each test inside a transaction that is rolled back.

Tests that touch the database ask for the `conn` fixture (or mark the module
with pytestmark = pytest.mark.usefixtures("conn")). Inside it, store.connect()
returns that same connection and store.session() nests in it as a savepoint,
so the API, the importer and the test all see one database and nothing is
ever committed. The schema is migrated (and committed) once per run.

The shared connection logs in as mycal_app, the API's role, so row-level
security applies in every test. The schema is migrated as the owner.
$MYCAL_TEST_DATABASE_URL and $MYCAL_TEST_ADMIN_DATABASE_URL point elsewhere;
by default it is mycal_test on the local Postgres 17 (port 5433). Create it
once with /opt/homebrew/opt/postgresql@17/bin/createdb -p 5433 mycal_test.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from uuid import UUID

import psycopg
import pytest
from psycopg.rows import dict_row

from mycal import api, store

TEST_URL = os.environ.get("MYCAL_TEST_DATABASE_URL", "postgresql://mycal_app@localhost:5433/mycal_test")
TEST_ADMIN_URL = os.environ.get("MYCAL_TEST_ADMIN_DATABASE_URL", "postgresql://localhost:5433/mycal_test")


@pytest.fixture(scope="session")
def test_database() -> Iterator[store.Connection]:
    store.migrate_database(TEST_ADMIN_URL)
    conn = store.connect(TEST_URL)
    yield conn
    conn.close()


# The user every test acts for, unless it sets another.
TEST_USER = UUID("00000000-0000-4000-8000-00000000000a")


async def signed_in_as_test_user() -> None:
    """Stands in for api.authenticate: every request acts for TEST_USER (test_users.py checks real tokens)."""
    api._user.set(TEST_USER)
    api._timezone.set("America/Los_Angeles")


@pytest.fixture
def conn(test_database: store.Connection) -> Iterator[store.Connection]:
    api.app.dependency_overrides[api.authenticate] = signed_in_as_test_user
    try:
        with test_database.transaction(force_rollback=True), store.shared(test_database):
            store.set_user(test_database, TEST_USER)
            store.ensure_state(test_database)
            yield test_database
    finally:
        api.app.dependency_overrides.pop(api.authenticate, None)


def open_connection(url: str = TEST_URL) -> store.Connection:
    """Another real connection to the test database (as mycal_app), for tests about locks between connections. Close it after."""
    other = psycopg.connect(url, autocommit=True, row_factory=dict_row)
    store.prepare(other)
    return other


def open_admin_connection() -> store.Connection:
    """A real connection as the tables' owner, for tests about migrations. Close it after."""
    return open_connection(TEST_ADMIN_URL)
