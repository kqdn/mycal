"""Connections through Supabase's transaction pooler (Milestone 11e step 4).

The pooler hands each transaction to whichever server connection is free, so the API's connections
set nothing per session and prepare no statements, and every timestamp comes back in UTC whatever
time zone the server connection was left in. A connection URL with a Tokyo time zone stands in for a
server connection another client left that way.

These tests open their own connections (no shared `conn` fixture) and roll back by raising.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from mycal import Block, FlexPreset, Item, store
from conftest import TEST_URL

TOKYO_URL = TEST_URL + "?options=-c%20TimeZone%3DAsia/Tokyo"
MON_9AM = datetime(2026, 11, 16, 17, 0, tzinfo=UTC)


class Undo(Exception):
    """Raised at the end of a session to roll it back."""


def test_the_apis_connections_set_nothing_per_session_and_prepare_nothing() -> None:
    raw = store.connect(TOKYO_URL)
    try:
        assert raw.prepare_threshold is None  # a prepared statement may be missing on the next server connection
        assert raw.execute("SHOW TimeZone").fetchone()["TimeZone"] == "Asia/Tokyo"  # no SET TIME ZONE left behind
    finally:
        raw.close()


def test_a_session_on_a_connection_left_in_another_time_zone_reads_utc() -> None:
    owner = Item("Task", FlexPreset.DAY, preset_params={"day": date(2026, 11, 16)})
    block = Block(owner.id, MON_9AM, MON_9AM + timedelta(minutes=45), completed_at=MON_9AM + timedelta(minutes=50))
    with pytest.raises(Undo), store.session(TOKYO_URL, uuid4()) as conn:
        assert conn.execute("SHOW TimeZone").fetchone()["TimeZone"] == "UTC"  # set for this transaction only
        store.ensure_state(conn)
        store.put_item(conn, owner)
        store.put_blocks(conn, [block])
        # As if the server (or what psycopg believes about it) were in Tokyo after all: reads still come back in UTC.
        conn.execute("SELECT set_config('TimeZone', 'Asia/Tokyo', true)")
        [loaded] = store.list_blocks(conn)
        assert loaded.start.tzinfo is UTC and loaded.end.tzinfo is UTC
        assert loaded.completed_at is not None and loaded.completed_at.tzinfo is UTC
        assert loaded == block
        raise Undo


def test_utc_for_a_transaction_leaves_nothing_behind_for_the_next_client() -> None:
    raw = store.connect(TOKYO_URL)
    try:
        with raw.transaction():
            store._utc_for_this_transaction(raw)
            assert raw.execute("SHOW TimeZone").fetchone()["TimeZone"] == "UTC"
        assert raw.execute("SHOW TimeZone").fetchone()["TimeZone"] == "Asia/Tokyo"
    finally:
        raw.close()
