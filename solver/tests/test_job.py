"""The check-in job (Milestone 11e): notify sessions that just ended, once, and apply the 4-hour rule.

The job logs in as mycal_job. Here each test runs on an owner connection inside a transaction that is
rolled back, with SET LOCAL ROLE mycal_job, so the job's queries go through that role's policies
exactly as on the real database, and nothing is committed.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
import pytest

from mycal import FlexPreset, Item, auth, job, store
from mycal.model import Block, BlockStatus, OnMiss
from conftest import TEST_URL, open_admin_connection

NOW = datetime(2026, 11, 18, 18, 0, tzinfo=UTC)  # Wed 10am in Los Angeles
APPLE = "https://web.push.apple.com/device-a"


@pytest.fixture
def jobconn(test_database: store.Connection) -> Iterator[store.Connection]:
    """An owner connection acting as mycal_job, inside a transaction that is rolled back."""
    conn = open_admin_connection()
    try:
        with conn.transaction(force_rollback=True):
            conn.execute("SET LOCAL ROLE mycal_job")
            yield conn
    finally:
        conn.close()


def as_job(conn: store.Connection) -> None:
    conn.execute("SET LOCAL ROLE mycal_job")


def new_user(conn: store.Connection, *, subscribed: bool = True) -> UUID:
    user = uuid4()
    store.act_as(conn, user)
    store.set_up_user(conn, "America/Los_Angeles")
    if subscribed:
        store.save_push_subscription(conn, store.PushSubscription(f"{APPLE}-{user}", "BNcR", "tBHI"))
    as_job(conn)
    return user


def session(conn: store.Connection, user: UUID, ended_ago: timedelta, title: str = "Lecture", checkable: bool = True) -> Block:
    """A checkable session that ended `ended_ago` before NOW."""
    store.act_as(conn, user)
    item = Item(
        title, FlexPreset.DAY, preset_params={"day": date(2026, 11, 18)}, estimate_min=60,
        checkable=checkable, on_miss=OnMiss.SKIP,
    )
    store.put_item(conn, item)
    block = Block(item.id, NOW - ended_ago - timedelta(hours=1), NOW - ended_ago)
    store.put_blocks(conn, [block])
    as_job(conn)
    return block


class Recorder:
    """Stands in for the push service."""

    def __init__(self, fail: Exception | None = None) -> None:
        self.sent: list[job.Outgoing] = []
        self.fail = fail

    def __call__(self, outgoing: job.Outgoing) -> None:
        self.sent.append(outgoing)
        if self.fail is not None:
            raise self.fail


def endpoints(conn: store.Connection) -> set[str]:
    return {row["endpoint"] for row in conn.execute("SELECT endpoint FROM push_subscriptions")}


def status_of(conn: store.Connection, user: UUID, block: Block) -> BlockStatus:
    store.act_as(conn, user)
    found = next(b for b in store.list_blocks(conn, include_archived=True) if b.id == block.id)
    as_job(conn)
    return found.status


# Notifying


def test_a_session_that_just_ended_is_notified_once(jobconn: store.Connection) -> None:
    user = new_user(jobconn)
    block = session(jobconn, user, timedelta(minutes=5))
    send = Recorder()

    assert job.tick(jobconn, NOW, send) == 1
    assert job.tick(jobconn, NOW + timedelta(minutes=1), send) == 0  # claimed: never twice

    [push] = send.sent
    assert push.payload["title"] == "Check in: Lecture"
    assert push.payload["body"] == "Ended 9:55am. How did it go?"
    assert push.payload["url"] == f"/?check-in={block.id}&week=2026-11-16"  # the page reads both (checkInLink.ts)
    assert push.payload["tag"] == f"check-in-{block.id}"
    assert push.ttl == int((block.end + timedelta(hours=4) - NOW).total_seconds())


def test_a_subtask_session_says_so_for_its_notification_actions(jobconn: store.Connection) -> None:
    user = new_user(jobconn)
    plain = session(jobconn, user, timedelta(minutes=5))
    store.act_as(jobconn, user)
    deadline = datetime(2026, 11, 20, 1, tzinfo=UTC)
    project = Item("Essay", FlexPreset.PROJECT, deadline=deadline, preset_params={"in_order": False, "order": []})
    draft = Item("Draft", FlexPreset.BEFORE_DEADLINE, estimate_min=60, deadline=deadline, parent_id=project.id, checkable=True)
    store.put_item(jobconn, project)
    store.put_item(jobconn, draft)
    part = Block(draft.id, NOW - timedelta(minutes=65), NOW - timedelta(minutes=5))
    store.put_blocks(jobconn, [part])
    as_job(jobconn)
    send = Recorder()

    job.tick(jobconn, NOW, send)

    payloads = {push.payload["tag"]: push.payload for push in send.sent}
    assert payloads[f"check-in-{part.id}"]["subtask"] is True  # web/public/sw.js adds its two actions
    assert "subtask" not in payloads[f"check-in-{plain.id}"]


@pytest.mark.parametrize("ended_ago", [timedelta(minutes=16), timedelta(hours=2), timedelta(minutes=-5)])
def test_nothing_is_sent_outside_the_last_15_minutes(jobconn: store.Connection, ended_ago: timedelta) -> None:
    user = new_user(jobconn)
    session(jobconn, user, ended_ago)
    send = Recorder()
    job.tick(jobconn, NOW, send)
    assert send.sent == []


def test_sessions_that_arent_checkable_or_users_without_devices_get_nothing(jobconn: store.Connection) -> None:
    session(jobconn, new_user(jobconn), timedelta(minutes=5), checkable=False)
    session(jobconn, new_user(jobconn, subscribed=False), timedelta(minutes=5))
    send = Recorder()
    job.tick(jobconn, NOW, send)
    assert send.sent == []


def test_a_gone_subscription_is_deleted(jobconn: store.Connection) -> None:
    user = new_user(jobconn)
    session(jobconn, user, timedelta(minutes=5))
    job.tick(jobconn, NOW, Recorder(fail=job.PushGone("410")))
    assert endpoints(jobconn) == set()


def test_another_failure_keeps_the_subscription_and_the_claim(jobconn: store.Connection) -> None:
    user = new_user(jobconn)
    session(jobconn, user, timedelta(minutes=5))
    job.tick(jobconn, NOW, Recorder(fail=RuntimeError("push service down")))
    assert len(endpoints(jobconn)) == 1
    again = Recorder()
    job.tick(jobconn, NOW + timedelta(minutes=1), again)
    assert again.sent == []  # a crash or failure may miss one; it never sends twice


def test_a_busy_user_is_skipped_until_the_next_tick(jobconn: store.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    """The API holds the user's lock (store.try_lock_user fails; test_store checks the lock across connections)."""
    user = new_user(jobconn)
    session(jobconn, user, timedelta(minutes=5))
    monkeypatch.setattr(store, "try_lock_user", lambda conn: False)
    send = Recorder()
    job.tick(jobconn, NOW, send)
    assert send.sent == []
    monkeypatch.undo()
    job.tick(jobconn, NOW + timedelta(minutes=1), send)
    assert len(send.sent) == 1  # nothing was claimed while it was busy


# The 4-hour rule


def test_the_job_counts_old_check_ins_as_unanswered(jobconn: store.Connection) -> None:
    user = new_user(jobconn)
    block = session(jobconn, user, timedelta(hours=5))
    send = Recorder()
    job.tick(jobconn, NOW, send)
    assert status_of(jobconn, user, block) is BlockStatus.UNANSWERED
    assert send.sent == []  # too old to notify


# Row-level security


def test_acting_for_one_user_the_job_cant_touch_anothers_rows(jobconn: store.Connection) -> None:
    alice, bob = new_user(jobconn), new_user(jobconn)
    theirs = session(jobconn, bob, timedelta(minutes=5))
    store.act_as(jobconn, alice)
    assert all(b.id != theirs.id for b in store.list_blocks(jobconn, include_archived=True))
    assert jobconn.execute("UPDATE blocks SET status = 'done' WHERE id = %s", (theirs.id,)).rowcount == 0
    as_job(jobconn)


@pytest.mark.parametrize("statement", ["UPDATE blocks SET locked = true", "DELETE FROM items", "SELECT * FROM proposal"])
def test_the_job_role_itself_can_only_read_what_it_needs(jobconn: store.Connection, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), jobconn.transaction():
        jobconn.execute(statement)


# Finishing account deletions (migration 009)


def deleted_account(conn: store.Connection) -> UUID:
    """An account whose data Delete account removed, its login still to go (login_deleted_at empty)."""
    user = new_user(conn)
    store.act_as(conn, user)
    store.delete_user(conn)
    as_job(conn)
    conn.execute("SELECT set_config('app.user_id', '', true)")  # the job acts for nobody here, as in tick
    return user


def waiting(conn: store.Connection) -> set[UUID]:
    return set(store.deletions_waiting(conn, limit=100))


def test_a_waiting_login_is_deleted_and_marked(jobconn: store.Connection) -> None:
    alice, bob = deleted_account(jobconn), deleted_account(jobconn)
    deleted: list[UUID] = []
    job.tick(jobconn, NOW, Recorder(), delete_login=deleted.append)
    assert set(deleted) == {alice, bob}
    assert not waiting(jobconn) & {alice, bob}


def test_a_failing_login_deletion_waits_for_the_next_tick(jobconn: store.Connection) -> None:
    user = deleted_account(jobconn)
    attempts: list[UUID] = []

    def flaky(deleting: UUID) -> None:
        attempts.append(deleting)
        if len(attempts) == 1:
            raise auth.AdminError("couldn't reach Supabase: timed out")

    job.tick(jobconn, NOW, Recorder(), delete_login=flaky)
    assert user in waiting(jobconn)
    job.tick(jobconn, NOW + timedelta(minutes=1), Recorder(), delete_login=flaky)
    assert attempts == [user, user]
    assert user not in waiting(jobconn)


def test_one_failing_account_doesnt_stop_the_next(jobconn: store.Connection) -> None:
    alice, bob = deleted_account(jobconn), deleted_account(jobconn)

    def refuse_alice(deleting: UUID) -> None:
        if deleting == alice:
            raise auth.AdminError("Supabase answered 500 deleting a login")

    job.tick(jobconn, NOW, Recorder(), delete_login=refuse_alice)
    assert alice in waiting(jobconn) and bob not in waiting(jobconn)


def test_without_a_service_key_nothing_is_marked(jobconn: store.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(auth.SERVICE_ROLE_KEY_ENV, raising=False)
    user = deleted_account(jobconn)
    job.tick(jobconn, NOW, Recorder())
    assert user in waiting(jobconn)


def test_the_job_role_can_only_mark_a_waiting_deletion_finished(jobconn: store.Connection) -> None:
    user = deleted_account(jobconn)
    assert user in waiting(jobconn)  # it reads every account's record (job_reads_deletions)
    store.mark_login_deleted(jobconn, user)  # through job_finishes_deletions: USING and WITH CHECK both pass
    row = jobconn.execute("SELECT login_deleted_at FROM deleted_users WHERE user_id = %s", (user,)).fetchone()
    assert row["login_deleted_at"] is not None
    # A finished one can't be touched again (USING), so it can't be put back to waiting either.
    assert jobconn.execute("UPDATE deleted_users SET login_deleted_at = now() WHERE user_id = %s", (user,)).rowcount == 0
    other = deleted_account(jobconn)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), jobconn.transaction():  # WITH CHECK: only to finished
        jobconn.execute("UPDATE deleted_users SET login_deleted_at = NULL WHERE user_id = %s", (other,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), jobconn.transaction():  # only that column
        jobconn.execute("UPDATE deleted_users SET deleted_at = now() WHERE user_id = %s", (other,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), jobconn.transaction():
        jobconn.execute("DELETE FROM deleted_users WHERE user_id = %s", (other,))


# The loop


@pytest.mark.parametrize(
    ("now", "wait"),
    [
        (datetime(2026, 11, 18, 12, 44, 28, tzinfo=UTC), 35.0),  # 12:45:03, just after a session ends at 12:45
        (datetime(2026, 11, 18, 12, 45, 0, tzinfo=UTC), 3.0),
        (datetime(2026, 11, 18, 12, 45, 3, tzinfo=UTC), 60.0),  # exactly on a tick: the next one, never 0
        (datetime(2026, 11, 18, 12, 45, 3, 500_000, tzinfo=UTC), 59.5),
    ],
)
def test_ticks_run_just_after_each_whole_minute(now: datetime, wait: float) -> None:
    assert job.seconds_to_next_tick(now) == pytest.approx(wait)


def test_a_tick_that_raises_doesnt_stop_the_job(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    ticked = threading.Event()

    def step(self: job.Job) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the database went away")
        self.last_tick = NOW
        ticked.set()

    monkeypatch.setattr(job.Job, "step", step)
    running = job.Job("postgresql://unused", interval=0.01)
    running.start()
    try:
        assert ticked.wait(5)
        assert running.running
        assert running.last_tick == NOW
    finally:
        running.stop()
    assert not running.running


def test_only_one_instance_runs_the_job(test_database: store.Connection) -> None:
    url = TEST_URL.replace("mycal_app@", "mycal_job@")
    first, second = job.Job(url, send=Recorder()), job.Job(url, send=Recorder())
    try:
        first.step()
        second.step()
        assert first.leader and first.last_tick is not None
        assert not second.leader and second.last_tick is None
    finally:
        first.stop()
        second.stop()
