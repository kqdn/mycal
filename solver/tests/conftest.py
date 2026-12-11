"""The test database (Milestone 11c): a real Postgres, each test inside a transaction that is rolled back.

Tests that touch the database ask for the `conn` fixture (or mark the module
with pytestmark = pytest.mark.usefixtures("conn")). Inside it, store.connect()
returns that same connection and store.session() nests in it as a savepoint,
so the API, the importer and the test all see one database and nothing is
ever committed. The schema is migrated (and committed) once per run.

The database is $MYCAL_TEST_DATABASE_URL, by default mycal_test on the local
Postgres 17 (port 5433). Create it once with
/opt/homebrew/opt/postgresql@17/bin/createdb -p 5433 mycal_test.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
import pytest
from psycopg.rows import dict_row

from mycal import store

TEST_URL = os.environ.get("MYCAL_TEST_DATABASE_URL", "postgresql://localhost:5433/mycal_test")


@pytest.fixture(scope="session")
def test_database() -> Iterator[store.Connection]:
    conn = store.connect(TEST_URL)
    yield conn
    conn.close()


# The user every test acts for, unless it sets another.
TEST_USER = store.PLACEHOLDER_USER


@pytest.fixture
def conn(test_database: store.Connection) -> Iterator[store.Connection]:
    with test_database.transaction(force_rollback=True), store.shared(test_database):
        store.set_user(test_database, TEST_USER)
        store.ensure_state(test_database)
        yield test_database


def open_connection() -> store.Connection:
    """Another real connection to the test database, for tests about locks between connections. Close it after."""
    other = psycopg.connect(TEST_URL, autocommit=True, row_factory=dict_row)
    store.prepare(other)
    return other
