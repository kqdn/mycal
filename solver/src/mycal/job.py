"""The check-in job (Milestone 11e): every minute, for every user, without anyone viewing a week.

Not part of the solver: like api.py, a caller. Each tick:

1. finds users with a checkable session still unanswered that ended in the last NOTIFY_WITHIN
   (to notify) or CHECK_IN_GRACE ago or more (the 4-hour rule), reading across users as
   mycal_job through that role's own policies (migration 006);
2. for each, in one short transaction acting as that user under mycal_app's policies
   (store.act_as), skipping a user whose lock is taken (the API is busy for them, so the next
   tick tries again): applies the 4-hour rule as viewing a week does (api.expire_check_ins,
   which keeps a waiting proposal), then claims each just-ended session
   (store.claim_notification), and only after the transaction commits sends to the user's
   devices. A crash between the two misses a notification; nothing is ever sent twice;
3. deletes a subscription the push service says is gone (404 or 410), and old notification marks;
4. deletes the Supabase login of any deleted account still waiting for it (finish_deletions).

One instance runs at a time: the job's connection holds a session-level advisory lock for its
whole life (so it connects directly or through Supabase's session-mode pooler, never the
transaction pooler). A tick that fails is logged and the next one runs anyway; `last_tick` is the
last one that finished, which /health shows.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from mycal import api, auth, checkins, store
from mycal.model import Block, BlockStatus, Item
from mycal.planner import local_monday

log = logging.getLogger("uvicorn.error.mycal.job")

NOTIFY_WITHIN = timedelta(minutes=15)  # older sessions aren't notified, so a restart doesn't send a flood
CLEAR_AFTER = timedelta(days=2)
INTERVAL_SECONDS = 60.0
# Ticks run this long after each whole minute: sessions end on slot boundaries (whole minutes), so one
# that ends at 12:45:00 is sent at about 12:45:03, not whenever in the minute the job happened to start.
TICK_OFFSET_SECONDS = 3.0
_JOB_LOCK = 1  # with store._LOCKS: pg_try_advisory_lock's two-int form, apart from migrations (0)

VAPID_KEY_ENV = "VAPID_PRIVATE_KEY"
VAPID_SUBJECT_ENV = "VAPID_SUBJECT"


class PushGone(Exception):
    """The push service says the subscription no longer exists (404 or 410)."""


@dataclass(frozen=True)
class Outgoing:
    subscription: store.PushSubscription
    payload: dict[str, str | bool]
    ttl: int  # seconds the push service keeps trying; the check-in can't be answered after that


Sender = Callable[[Outgoing], None]


def vapid_configured() -> bool:
    return bool(os.environ.get(VAPID_KEY_ENV) and os.environ.get(VAPID_SUBJECT_ENV))


def send_push(outgoing: Outgoing) -> None:
    """Send through the subscription's push service, signed with the VAPID key. PushGone on 404 or 410."""
    from pywebpush import WebPushException, webpush

    sub = outgoing.subscription
    try:
        webpush(
            {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
            json.dumps(outgoing.payload),
            vapid_private_key=os.environ[VAPID_KEY_ENV],
            vapid_claims={"sub": os.environ[VAPID_SUBJECT_ENV]},
            ttl=outgoing.ttl,
            headers={"Urgency": "high"},
            timeout=10,
        )
    except WebPushException as error:
        status = error.response.status_code if error.response is not None else None
        if status in (404, 410):
            raise PushGone(str(status)) from error
        raise


def notification(block: Block, item: Item, timezone: str, moment: datetime) -> tuple[dict[str, str | bool], int]:
    """The push's payload for a session that just ended, and how long it stays worth delivering."""
    ended = block.end.astimezone(ZoneInfo(timezone))
    when = f"{ended:%-I:%M}{ended:%p}".lower().replace(":00", "")
    payload: dict[str, str | bool] = {
        "title": f"Check in: {item.title}",
        "body": f"Ended {when}. How did it go?",
        # The page opens it on Week (web/src/checkInLink.ts), so the link names the session's local week.
        "url": f"/?check-in={block.id}&week={local_monday(block.start, timezone).isoformat()}",
        "tag": f"check-in-{block.id}",  # the same session never shows twice on a device
    }
    if item.parent_id is not None:
        # A subtask's session (Part B): the service worker adds "Done" and "Finished the whole subtask".
        payload["subtask"] = True
    ttl = int((block.end + checkins.CHECK_IN_GRACE - moment).total_seconds())
    return payload, max(ttl, 60)


def _just_ended(block: Block, item: Item, moment: datetime) -> bool:
    return item.checkable and block.status is BlockStatus.PLANNED and moment - NOTIFY_WITHIN < block.end <= moment


def work_for(conn: store.Connection, user: UUID, moment: datetime) -> list[Outgoing]:
    """One user's tick, in one transaction: the 4-hour rule, then claim what to send. [] if they're busy."""
    job_role = conn.execute("SELECT current_user AS name").fetchone()["name"]
    with conn.transaction():
        store.act_as(conn, user)
        outgoing: list[Outgoing] = []
        settings = store.load_settings(conn) if store.try_lock_user(conn) else None
        if settings is not None:
            api.expire_check_ins(conn, settings, moment)
            subscriptions = store.push_subscriptions(conn)
            if subscriptions:
                for block, item in checkins.pending(conn, moment):
                    if _just_ended(block, item, moment) and store.claim_notification(conn, block.id):
                        payload, ttl = notification(block, item, settings.timezone, moment)
                        outgoing += [Outgoing(sub, payload, ttl) for sub in subscriptions]
        # Back to the job's own role (SET LOCAL lasts to the end of the outermost transaction).
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(job_role)))
        return outgoing


def deliver(conn: store.Connection, outgoing: list[Outgoing], send: Sender) -> None:
    """Send each push (outside any transaction). A gone subscription is deleted; other failures are logged."""
    for push in outgoing:
        try:
            send(push)
        except PushGone:
            store.forget_dead_subscription(conn, push.subscription.endpoint)
            log.info("deleted a subscription its push service no longer has")
        except Exception as error:  # noqa: BLE001 - one device's failure never stops the others
            log.warning("a push failed: %s", error)


LoginDeleter = Callable[[UUID], None]


def _configured_deleter() -> LoginDeleter | None:
    """auth.delete_login when the server can call Supabase's admin API, else None (locally, usually)."""
    if os.environ.get(auth.SUPABASE_URL_ENV) and os.environ.get(auth.SERVICE_ROLE_KEY_ENV):
        return auth.delete_login
    return None


def finish_deletions(conn: store.Connection, delete_login: LoginDeleter | None) -> None:
    """Delete the Supabase login of each deleted account still waiting for it (api.delete_account commits
    the data's deletion first and leaves the login to this when Supabase fails), and mark it done.

    Runs as mycal_job, with no user set: migration 009's policies let it read every account's record and
    mark one finished. A login already gone (404) counts as deleted. One account failing never stops the
    next; it stays waiting for the next tick.
    """
    waiting = store.deletions_waiting(conn)
    if not waiting:
        return
    if delete_login is None:
        log.warning("%d deleted accounts still have a login; set %s to delete them", len(waiting), auth.SERVICE_ROLE_KEY_ENV)
        return
    for user in waiting:
        try:
            delete_login(user)
        except Exception as error:  # noqa: BLE001 - AdminError or anything else: retried next tick
            log.error("deleting a deleted account's login (retried next tick): %s", error)
            continue
        store.mark_login_deleted(conn, user)
        log.info("deleted a deleted account's login")


def tick(
    conn: store.Connection, moment: datetime, send: Sender = send_push, delete_login: LoginDeleter | None = None
) -> int:
    """One pass over every user with something due, then accounts whose login still has to go.
    Returns how many pushes went out (or were tried). `delete_login` defaults to auth.delete_login when
    configured."""
    sent = 0
    for user in store.users_with_due_check_ins(conn, moment, NOTIFY_WITHIN, checkins.CHECK_IN_GRACE):
        try:
            outgoing = work_for(conn, user, moment)
        except Exception:  # noqa: BLE001 - one user's failure never stops the others
            log.exception("the check-in job failed for one user")
            continue
        deliver(conn, outgoing, send)
        sent += len(outgoing)
    store.clear_notifications(conn, moment - CLEAR_AFTER)
    try:
        finish_deletions(conn, delete_login or _configured_deleter())
    except Exception:  # noqa: BLE001 - never stops notifications; the next tick tries again
        log.exception("finishing account deletions failed")
    return sent


def seconds_to_next_tick(now: datetime, interval: float = INTERVAL_SECONDS, offset: float = TICK_OFFSET_SECONDS) -> float:
    """How long to wait from `now` until the next tick time: `offset` seconds past a whole multiple of
    `interval` (for a minute, 3 seconds past each whole minute). Never 0, so a tick never runs twice."""
    wait = (offset - now.timestamp()) % interval
    return wait if wait > 1e-6 else interval


class Job:
    """The every-minute loop, on a thread of its own in the API process (see api.lifespan)."""

    def __init__(
        self,
        url: str,
        send: Sender = send_push,
        interval: float = INTERVAL_SECONDS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.url, self.send, self.interval, self.clock = url, send, interval, clock
        self.last_tick: datetime | None = None  # the last tick that finished, for /health
        self.deletions_waiting: int | None = None  # deleted accounts whose login is still to go, for /health
        self.leader = False  # whether this instance holds the job lock
        self._conn: store.Connection | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="check-in job", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        self._close()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run(self) -> None:
        """Tick at once, then at each tick time (seconds_to_next_tick) until stopped. Nothing a tick
        raises ends the loop."""
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:  # noqa: BLE001 - logged; the next tick tries again
                log.exception("a check-in job tick failed")
                self._close()  # the connection may be broken: start over next time
            self._stop.wait(seconds_to_next_tick(datetime.now(UTC), self.interval))

    def step(self) -> None:
        """Take the job lock if not held yet, then run one tick (if this instance is the one running)."""
        conn = self._connection()
        if not self.leader:
            got = conn.execute("SELECT pg_try_advisory_lock(%s, %s) AS got", (store._LOCKS, _JOB_LOCK)).fetchone()["got"]
            self.leader = bool(got)
            if not self.leader:
                return  # another instance runs the job; try again next minute
            store.check_schema(self.url)
        moment = self.clock()
        tick(conn, moment, self.send)
        self.deletions_waiting = store.count_deletions_waiting(conn)
        self.last_tick = moment

    def _connection(self) -> store.Connection:
        if self._conn is None or self._conn.closed:
            self.leader = False  # a new connection holds no lock yet
            self._conn = psycopg.connect(self.url, autocommit=True, row_factory=dict_row)
            store.prepare(self._conn)
        return self._conn

    def _close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
        self._conn = None
        self.leader = False


def main(argv: list[str] | None = None) -> int:
    """`uv run mycal-job --once`: run one tick now against $MYCAL_JOB_DATABASE_URL (or --database-url)."""
    import argparse
    import sys

    from mycal import auth

    auth.load_env_file()
    parser = argparse.ArgumentParser(prog="mycal-job", description="Run the check-in job's tick once.")
    parser.add_argument("--once", action="store_true", required=True, help="run one tick and exit")
    parser.add_argument("--database-url", default=None, help=f"the database as mycal_job (default: ${store.JOB_URL_ENV})")
    args = parser.parse_args(argv)
    url = args.database_url or os.environ.get(store.JOB_URL_ENV)
    if not url:
        print(f"error: set {store.JOB_URL_ENV} or pass --database-url", file=sys.stderr)
        return 1
    if not vapid_configured():
        print(f"error: set {VAPID_KEY_ENV} and {VAPID_SUBJECT_ENV} (solver/.env)", file=sys.stderr)
        return 1
    logging.basicConfig(level=logging.INFO)
    try:
        store.check_schema(url)
    except store.SchemaMismatch as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    with psycopg.connect(url, autocommit=True, row_factory=dict_row) as conn:
        store.prepare(conn)
        print(f"Sent {tick(conn, datetime.now(UTC))} push(es).")
    return 0
