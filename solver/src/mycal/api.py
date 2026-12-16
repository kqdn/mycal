"""The week API: serve a week's stored plan as JSON (Milestone 3).

Not part of the solver: like demo.py and store.py, this module is a caller.
It reads the database and serves HTTP; planning goes through planner.py,
which calls solve(). The core modules never import it.

A week is planned the first time it is viewed and the plan is stored, so
later views are instant and the plan survives restarts. A week re-plans when
its plan is cleared (an import clears every week's plan), and adding or
deleting an item re-plans the weeks it touches right away.

Each request is one transaction (see database()). Adding or editing an item
is all or nothing: the change is tried inside a savepoint (store.trial), and
only kept if all of the item's work fits
and no other item ends up with more work left over (without blocks) than
before. A week always gets a plan; work that doesn't fit is listed in the
week's unscheduled items with the reason.

Work frames and rules apply to every week, so changing one re-plans every
week from this one on that has a plan, the same all-or-nothing way, and
clears the plans of earlier weeks so they re-plan when next viewed.

Series (Milestone 6) are added, changed and deleted here too. A series
reaches every week, so adding or changing one re-plans like a work frame
change; the planner creates its occurrences in each week it plans.

Proposals (Milestone 8). A change sent with propose=true is worked out in a
savepoint as usual, but instead of being kept, a snapshot of the user tables
after it is stored as the waiting proposal (Milestone 11b: in the database,
so it survives a restart) and the savepoint is undone. Week responses carry
its version of the week (`proposal`), worked out by restoring the snapshot
in a savepoint that is undone again. Accept writes the snapshot over the
user tables, only if nothing was saved since it was made (the data version,
else 409 and it's dropped); Discard drops it. Work it leaves over is listed
instead of refused. One proposal waits at a time, and other changes get 409
until it is accepted or discarded. While it waits, nothing but Accept,
Discard and unanswered check-ins writes: a week with no plan is planned in a
savepoint that is undone after the response is built. A check-in that goes
unanswered still saves on its own; it drops the waiting proposal and the
next response says so (`notice`). Without propose, changes save right away
as before.

Check-ins (Milestone 7) are answered here, through checkins.py, all or
nothing like adding an item. Viewing a week or listing check-ins first turns
check-ins left too long into unanswered ones (checkins.CHECK_IN_GRACE).

All times in responses are UTC. The page converts them to the week's
timezone only for display.
"""

from __future__ import annotations

import json
import logging
import os
from time import perf_counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from mycal import auth, checkins, planner, projects, store
from mycal.solve import STAGE_B, WORK_LIMIT
from mycal.store import Connection
from mycal.model import Block, BlockStatus, Constraint, FlexPreset, Item, ItemTemplate, OnMiss, Rule, Series, WorkFrame
from mycal.presets import every_day_session
from mycal.problem import floor_slot, is_kept, slot_start
from mycal.recurrence import occurrence_dates, occurrence_on
from mycal.planner import (
    create_occurrences,
    effective_item,
    effective_items,
    occurrence_last_day,
    due_week,
    duration_text,
    frame_spans,
    local_monday,
    MAX_SPAN_WEEKS,
    monday,
    open_from_moment,
    left_over,
    left_over_message,
    left_over_min,
    plan_weeks,
    planned_down,
    remaining_min,
    span_for_item,
    PlannerTimeout,
    placed_min,
    Shortfall,
    shortfalls,
    span_for_view,
    trim_locked,
    week_horizon,
    week_title,
    weeks_of_blocks,
    weeks_touched,
    WEEK as ONE_WEEK,
)
from mycal.settings import SolverSettings
from mycal.checkins import finishable_early

# A child of uvicorn's logger, so lines show in the server console at INFO
# (uvicorn configures its loggers in the worker process, even with reload).
log = logging.getLogger("uvicorn.error.mycal")

# The signed-in user a request acts for, and the browser's timezone for a new user's settings (see authenticate).
_user: ContextVar[UUID] = ContextVar("user")
_timezone: ContextVar[str] = ContextVar("timezone", default="UTC")

SIGN_IN = "Sign in to see your schedule."
ACCOUNT_DELETED = "This account was deleted. Sign in again to start a new one."


async def authenticate(request: Request) -> None:
    """Check the request's access token (auth.Verifier) and act for its user; 401 without a good one.

    Every route depends on it (see app). Async, so the user it sets is seen
    by the route, which runs in a worker thread with a copy of this context.
    Fetching the signing keys blocks, so it runs in a thread too.
    """
    if request.url.path == "/health":
        return  # public: says only whether the job is ticking
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail=SIGN_IN, headers={"WWW-Authenticate": "Bearer"})
    try:
        verifier = auth.verifier()
    except RuntimeError as error:
        log.error("%s", error)
        raise HTTPException(status_code=503, detail="Sign-in isn't set up on this server yet.") from error
    try:
        user = await run_in_threadpool(verifier.user_id, token)
    except auth.TokenError as error:
        log.info("refused a token: %s", error)
        raise HTTPException(status_code=401, detail=SIGN_IN, headers={"WWW-Authenticate": "Bearer"}) from error
    _user.set(user)
    _timezone.set(known_timezone(request.headers.get("x-timezone")))


def known_timezone(name: str | None) -> str:
    """`name` if it is an IANA timezone this machine knows, else UTC."""
    if not name or len(name) > 64:
        return "UTC"
    try:
        ZoneInfo(name)
    except (ValueError, KeyError, ZoneInfoNotFoundError):
        return "UTC"
    return name


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Refuse to serve unless the database has exactly this code's migrations. Never migrates: that's
    `uv run mycal-migrate`, run by hand, so a reload never changes the real database."""
    try:
        store.check_schema()
    except store.SchemaMismatch as error:
        log.error("%s", error)
        raise
    global _job
    _job = _start_job()
    try:
        yield
    finally:
        if _job is not None:
            _job.stop()
            _job = None


_job: Any = None  # the check-in job's thread (job.Job), when this process runs it


def _start_job() -> Any:
    """Start the check-in job (job.py) on a thread here when $MYCAL_JOB_DATABASE_URL and the VAPID key are set."""
    from mycal import job

    url = os.environ.get(store.JOB_URL_ENV)
    if not url:
        log.info("the check-in job is off (%s isn't set)", store.JOB_URL_ENV)
        return None
    if not job.vapid_configured():
        log.error("the check-in job is off: set %s and %s", job.VAPID_KEY_ENV, job.VAPID_SUBJECT_ENV)
        return None
    running = job.Job(url)
    running.start()
    log.info("started the check-in job")
    return running


app = FastAPI(title="mycal", lifespan=lifespan, dependencies=[Depends(authenticate)])

WEB_ORIGINS_ENV = "MYCAL_WEB_ORIGINS"
CORS_METHODS = "GET, POST, PUT, DELETE"
CORS_HEADERS = "Authorization, Content-Type, X-Timezone"  # what web/src/auth.ts apiFetch sends


def web_origins() -> set[str]:
    """The web app's origins allowed to call the API from a browser ($MYCAL_WEB_ORIGINS, comma-separated).

    Hosted, the page (Cloudflare Pages) and the API (Fly) are on different origins, so browsers ask first
    (CORS). Locally it's empty: Vite forwards /api, so the page and the API share an origin. Requests carry
    a bearer token, never cookies, so no credentials are allowed.
    """
    return {origin.strip().rstrip("/") for origin in os.environ.get(WEB_ORIGINS_ENV, "").split(",") if origin.strip()}


@app.middleware("http")
async def cors(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    origin = request.headers.get("origin")
    allowed = origin is not None and origin in web_origins()
    if request.method == "OPTIONS" and origin is not None and "access-control-request-method" in request.headers:
        if not allowed:
            return Response(status_code=403)
        return Response(
            status_code=204,
            headers={
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": CORS_METHODS,
                "Access-Control-Allow-Headers": CORS_HEADERS,
                "Access-Control-Max-Age": "600",
                "Vary": "Origin",
            },
        )
    response = await call_next(request)
    if allowed:
        response.headers["Access-Control-Allow-Origin"] = origin  # type: ignore[assignment]
    response.headers["Vary"] = "Origin"
    return response


class JobHealthOut(BaseModel):
    running: bool  # this process runs the job's thread
    leader: bool  # and holds the job lock (another instance may hold it instead)
    last_tick: datetime | None  # the last tick that finished; old means notifications have stopped
    # Deleted accounts whose Supabase login is still to go (a count, no ids); staying above 0 means the
    # login deletion keeps failing (a revoked service key, say). None until the job has ticked.
    deletions_waiting: int | None = None


class SolverHealthOut(BaseModel):
    # Solves since this process started that needed a safety net (counts only, no user data; see
    # SolveResult.fallback). work_limit: the full search ran out and partial placement made the plan,
    # so work that would have fit may be left out. stage_b: never expected, a bug if above 0.
    work_limit_fallbacks: int
    stage_b_fallbacks: int
    last_fallback: datetime | None


class HealthOut(BaseModel):
    ok: bool
    job: JobHealthOut
    solver: SolverHealthOut


@app.get("/health")
def health() -> HealthOut:
    """Public, no sign-in: the API is up, when the check-in job last finished a tick, and solver fallbacks."""
    running = _job is not None and _job.running
    counts, last_fallback = planner.fallbacks.counts()
    return HealthOut(
        ok=True,
        job=JobHealthOut(
            running=running,
            leader=running and _job.leader,
            last_tick=_job.last_tick if _job else None,
            deletions_waiting=_job.deletions_waiting if _job else None,
        ),
        solver=SolverHealthOut(
            work_limit_fallbacks=counts[WORK_LIMIT],
            stage_b_fallbacks=counts[STAGE_B],
            last_fallback=last_fallback,
        ),
    )


PROPOSAL_WAITING = "Accept or discard the proposed change first."
NO_PROPOSAL = "There is no proposed change waiting."
PROPOSAL_DROPPED = "A check-in went unanswered and saved on its own, so the proposed change was dropped. Make it again."
PROPOSAL_STALE = "Your schedule changed after this was proposed, so it was dropped. Make the change again."
PROPOSAL_UPDATED = "A check-in went unanswered while you were looking, so the new plan was updated. Look it over, then accept again."


def _no_proposal_waiting(conn: Connection) -> None:
    """409 while a proposal waits: Accept replaces the user tables, so another change would be lost."""
    if store.proposal_waiting(conn):
        raise HTTPException(status_code=409, detail=PROPOSAL_WAITING)


def _drop_proposal(conn: Connection, notice: str | None = None) -> None:
    """Drop the waiting proposal, if any, leaving `notice` for the next week response."""
    if store.proposal_waiting(conn):
        store.drop_proposal(conn)
        store.set_notice(conn, notice)


@contextmanager
def _viewing(conn: Connection) -> Iterator[None]:
    """While a proposal waits, undo whatever planning a view does once its response is built.

    Saving a plan would move the data version on, and Accept would then refuse the proposal.
    """
    if not store.proposal_waiting(conn):
        yield
        return
    with store.trial(conn):
        yield


@app.exception_handler(RequestValidationError)
async def readable_validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    """422 with one sentence, like every other error, so the page can show `detail` as is."""
    first = error.errors()[0]
    field = ".".join(str(part) for part in first["loc"] if part not in ("body", "path", "query"))
    return JSONResponse(status_code=422, content={"detail": f"Check {field or 'the request'}: {first['msg']}."})


SESSION_STATUSES = frozenset({BlockStatus.PLANNED, BlockStatus.DONE, BlockStatus.PARTIAL, BlockStatus.UNANSWERED})


class BlockOut(BaseModel):
    id: UUID
    item_id: UUID
    title: str
    start: datetime
    end: datetime
    fixed: bool  # an exact event, not work the solver placed
    locked: bool = False  # moved by hand: the planner keeps it where it is (Milestone 9)
    # "Session 2 of 4": the item's sessions in every week, in start order, counting only blocks that
    # hold its work (planned, done, partly done, or waiting for a check-in). A missed block is session
    # 0: its work went back to planning (or was dropped), so it has no number.
    session: int
    sessions: int
    placed_min: int  # minutes of the item's work placed so far, in every week
    estimate_min: int | None  # None for an exact-time item
    editable: bool  # whether the edit dialog can change the item (not Custom)
    series_id: UUID | None = None  # set on an occurrence of a stored series
    occurrence_date: date | None = None  # an occurrence's date, so two of one series can be told apart
    due: datetime | None = None  # a "before a deadline" item's deadline
    # The project a subtask belongs to (Milestone 10), so the page can name it and show its due date once.
    project_id: UUID | None = None
    project_title: str | None = None
    # Check-ins (Milestone 7): planned, done, partial, missed or unanswered, the
    # minutes done (partial or done), and the policy that ran on the missed part.
    checkable: bool = False
    status: str = BlockStatus.PLANNED.value
    done_min: int | None = None
    missed_action: str | None = None
    history: bool = False  # it has check-in history, so deleting it archives it instead
    on_miss: str = "reschedule"  # what a No does (Skip for an exact item set to Reschedule)
    # Deleting an item with history keeps its sessions that started: how many, in every week.
    kept: int = 0
    deleted: bool = False  # a kept session of a deleted (archived) item, shown as a record only
    # "This session" can delete it alone (deletes_alone, with another session); the page also checks it has no answer yet.
    deletes_alone: bool = False
    # Completion (Part B): checked off before its planned start (unchecking deletes it), its item marked
    # done as a whole, and whether its circle can check it off now though it hasn't started.
    early: bool = False
    item_done: bool = False
    finishable: bool = False


class FreedOut(BaseModel):
    """Time a check-off freed (Part B), for "Freed 1h Sat 2pm. Pull something earlier?". Nothing re-plans on its own."""

    spans: list[SpanOut]  # the freed time from now on, merged, in order
    minutes: int
    pull: ItemRef | None = None  # the project's next subtask with a session after it, to offer pulling in


class CheckInOut(BaseModel):
    """A block waiting for a check-in, or for a choice about its missed part (an Ask item)."""

    block_id: UUID
    item_id: UUID
    title: str
    start: datetime
    end: datetime
    fixed: bool
    status: str  # planned (not answered yet) or the answer that waits for a choice
    done_min: int | None
    on_miss: str  # what a No does: the item's policy, with Reschedule as Skip for an exact item
    choices: list[str]  # what the missed part can do instead
    subtask: bool = False  # a project's subtask: its check-in offers "Finished the whole subtask" (Part B)


class CheckInIn(BaseModel):
    """An answer. `done_min` is for Partly; `action` is the choice for the missed part, needed for Ask items."""

    answer: Literal["yes", "partly", "no"]
    done_min: int | None = None
    action: Literal["reschedule", "catch_up", "skip"] | None = None
    accept_shortfall: bool = False  # see ItemIn
    # The catch-up item as changed in the item dialog, in place of the one the policy makes.
    # Only when the missed part is caught up. Its week_start is the viewed week.
    catch_up: ItemIn | None = None
    propose: bool = False  # see ItemIn
    # "Finished the whole subtask" (Part B): with Yes, the subtask is marked done and its sessions ahead go.
    finish: bool = False


class CheckInPreviewOut(BaseModel):
    """What an answer would do to the missed time, for the check-in dialog. Nothing is saved.

    `action` is the policy that would run (None for Yes, or an Ask with no choice yet).
    A catch-up comes as the item dialog's fields, with its deadline's reason ("next
    session", "Project 3 is due", "a week from now") and whether its estimate is the
    missed time times RECORDING_FACTOR (for an exact-time item).
    """

    action: Literal["reschedule", "catch_up", "skip"] | None
    missed_min: int
    item_title: str
    catch_up: ItemFormOut | None = None
    due_reason: str | None = None
    recording: bool = False


class SpanOut(BaseModel):
    start: datetime
    end: datetime


class ItemRef(BaseModel):
    id: UUID
    title: str
    estimate_min: int | None  # None when the item has no estimate
    reason: str | None = None  # why it isn't scheduled, when some of its work didn't fit
    sessions: int = 0  # how many blocks it has in every week
    editable: bool = False  # whether the edit dialog can change the item (not Custom)
    series_id: UUID | None = None  # set on an occurrence of a stored series
    history: bool = False  # it has check-in history, so deleting it archives it instead
    kept: int = 0  # its sessions that started, which deleting keeps when it has history


class RepeatOut(BaseModel):
    """How a series repeats, for the details popover's "Repeats" line.

    A days item ("any of these days", "every one of these days") repeats as a
    whole week: `per_week` is true and `weekdays` is empty.
    """

    id: UUID
    freq: Literal["daily", "weekly"]
    interval: int
    weekdays: list[int]
    per_week: bool
    end_date: date | None


class ShortfallOut(BaseModel):
    """An "N times a week" item in the week that gets fewer sessions than it needs, not yet accepted."""

    item_id: UUID
    title: str
    sessions: int
    gets: int
    message: str  # "Workout gets 2 of 3 sessions this week: only Wed and Fri are left."


class LeftOverOut(BaseModel):
    """Work a proposal leaves without blocks, more than before the change."""

    item_id: UUID
    title: str
    minutes: int
    message: str  # "1h won't fit before Fri 5pm"


class OtherWeekOut(BaseModel):
    """Another week the proposal changes, and how many of its blocks are new, move, change length or go."""

    week_start: date
    changes: int


class ProposalOut(BaseModel):
    """The waiting proposal's version of the viewed week (Milestone 8)."""

    summary: str  # "Add Essay"
    version: int  # sent back with Accept; it moves on when unanswered check-ins are carried into the proposal
    blocks: list[BlockOut]
    unscheduled: list[ItemRef]
    left_over: list[LeftOverOut]  # across every week the change re-planned
    overlaps: list[tuple[UUID, UUID]]  # block pairs in the week that overlap (double booking)
    other_weeks: list[OtherWeekOut]  # re-planned weeks besides the viewed one with blocks that change


class WeekOut(BaseModel):
    week_start: date
    timezone: str
    slot_min: int  # so the page can show planned lengths without hardcoding 15
    feasible: bool  # always True since Milestone 8: a week always gets a plan, maybe partial
    blocks: list[BlockOut]
    frames: list[SpanOut]  # work-frame time inside the week, merged
    unscheduled: list[ItemRef]
    series: list[RepeatOut] = []  # how each series with an occurrence in the week repeats
    shortfalls: list[ShortfallOut] = []
    proposal: ProposalOut | None = None  # set while a proposed change waits for Accept or Discard
    notice: str | None = None  # said once, like "the waiting proposal was dropped"
    # Block pairs in the week that overlap: double-booked fixed events, or a session given +15 min
    # that ran into one (Milestone 9). A proposal lists its own.
    overlaps: list[tuple[UUID, UUID]] = []
    # Right after a check-off (Part B): the time it freed, and the Undo toast's text ("Marked Write tests done").
    freed: FreedOut | None = None
    undo: str | None = None



def now() -> datetime:
    """The current time. Tests replace it to plan as of a fixed moment."""
    return datetime.now(UTC)


@contextmanager
def database() -> Iterator[tuple[Connection, SolverSettings]]:
    """A connection plus the signed-in user's settings, setting a new user up first.

    The request is one transaction (store.session): committed when it
    returns, rolled back if it raises. It holds the user's lock
    (store.lock_user) from the start, so one request plans or writes at a
    time: the page prefetches neighbor weeks, and two requests planning the
    same week at once would both write a plan.
    """
    user = _user.get()
    with store.session(user_id=user) as conn:
        if store.was_deleted(conn, user):
            raise HTTPException(status_code=401, detail=ACCOUNT_DELETED, headers={"WWW-Authenticate": "Bearer"})
        store.lock_user(conn)
        settings = store.load_settings(conn)
        if settings is None:
            # A new user: default settings in the browser's timezone and a weekday frame (else nothing flexible fits).
            if store.set_up_user(conn, _timezone.get()):
                log.info("set up a new user")
            settings = store.load_settings(conn)
            assert settings is not None
        yield conn, settings


LOGIN_PENDING = "Your data is deleted. Your sign-in will be removed in a few minutes."


def delete_login(user: UUID) -> None:
    """Delete the user's Supabase login. Tests replace it, so they never call Supabase."""
    auth.delete_login(user)


class AccountDeletion(BaseModel):
    detail: str


@app.delete("/api/account", status_code=204, responses={202: {"model": AccountDeletion}})
def delete_account() -> Response:
    """Delete everything the signed-in user owns, then their Supabase login, in that order.

    The rows' deletion and the deleted_users record commit first, so from then on every token for the
    account gets 401. Only then is the login deleted: 204. If Supabase can't be reached or refuses, the
    record stays with login_deleted_at empty and the check-in job retries the login every minute (202).
    So a login is never deleted while the data is still there, and a stopped deletion finishes on its own.
    """
    user = _user.get()
    with database() as (conn, _):
        store.delete_user(conn)
    log.info("deleted an account's data")
    try:
        delete_login(user)
    except auth.AdminError as error:
        log.error("deleting a login (the job will retry): %s", error)
        return JSONResponse(status_code=202, content={"detail": LOGIN_PENDING})
    with store.session(user_id=user) as conn:
        store.mark_login_deleted(conn, user)
    log.info("deleted an account's login")
    return Response(status_code=204)


# Push subscriptions (Milestone 11e). The check-in job POSTs to whatever endpoint is stored, so only
# known push services are accepted: a host equal to one of these, or under one ("*." entries).
PUSH_SERVICES = ("*.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com", "*.notify.windows.com")
NOT_A_PUSH_SERVICE = "Notifications can only be sent through Apple's, Google's, Mozilla's or Microsoft's push service."


def is_push_service(endpoint: str) -> bool:
    """Whether `endpoint` is an https URL on a known push service (PUSH_SERVICES)."""
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError:
        return False
    host = (url.hostname or "").lower()
    if url.scheme != "https" or url.username or url.password or port not in (None, 443) or not host:
        return False
    for service in PUSH_SERVICES:
        if service.startswith("*."):
            if host.endswith(service[1:]) and len(host) > len(service) - 1:
                return True
        elif host == service:
            return True
    return False


class PushKeysIn(BaseModel):
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class PushSubscriptionIn(BaseModel):
    """A browser's PushSubscription.toJSON(), less expirationTime."""

    endpoint: str = Field(min_length=1, max_length=1000)
    keys: PushKeysIn


class PushEndpointIn(BaseModel):
    endpoint: str = Field(min_length=1, max_length=1000)


@app.put("/api/push-subscription", status_code=204)
def save_push_subscription(body: PushSubscriptionIn) -> Response:
    """Save this device's subscription for the signed-in user; a device signed in as someone else moves over."""
    if not is_push_service(body.endpoint):
        raise HTTPException(status_code=422, detail=NOT_A_PUSH_SERVICE)
    with database() as (conn, _):
        store.save_push_subscription(conn, store.PushSubscription(body.endpoint, body.keys.p256dh, body.keys.auth))
    return Response(status_code=204)


@app.delete("/api/push-subscription", status_code=204)
def delete_push_subscription(body: PushEndpointIn) -> Response:
    """Stop sending to this device. 204 even if it wasn't saved (or belongs to someone else now)."""
    with database() as (conn, _):
        store.delete_push_subscription(conn, body.endpoint)
    return Response(status_code=204)


@app.get("/api/weeks/{week_start}")
def get_week(week_start: date) -> WeekOut:
    """The week's stored plan, planning it first if it has none. Work that doesn't fit is listed in unscheduled."""
    with database() as (conn, settings):
        moment = now()
        expire_check_ins(conn, settings, moment)
        with _viewing(conn):
            try:
                _ensure_planned(conn, settings, week_start, moment)
            except PlannerTimeout as error:
                log.warning("%s: %s", week_start, error)
                raise HTTPException(status_code=503, detail=VIEW_TIMED_OUT) from error
            # Planning a week for the first time can place blocks that ended long ago (a past lecture).
            # Not while a proposal waits: that plan is undone after this response, so its blocks aren't real yet.
            if not store.proposal_waiting(conn) and expire_check_ins(conn, settings, moment):
                return _view(conn, settings, week_start, moment)
            out = week_out(conn, settings, week_start, moment, with_proposal=False)
        return _with_proposal(conn, settings, out, week_start, moment)


@app.post("/api/proposal/accept", response_model=WeekOut)
def accept_proposal(week: date, version: int | None = None) -> WeekOut | JSONResponse:
    """Save the waiting proposal over the user tables and return the viewed `week`. 404 if none waits.

    409 if anything was saved since it was made (another device): the proposal is dropped then,
    since writing it over the tables would undo that. `version` is the proposal's version the page
    showed: if the proposal moved on since (unanswered check-ins carried into it, _carry_proposal),
    409 with code "proposal_updated" and nothing changes, so the page shows the new one first.
    """
    with database() as (conn, settings):
        proposal = store.load_proposal(conn)
        if proposal is None:
            raise HTTPException(status_code=404, detail=NO_PROPOSAL)
        if store.data_version(conn) != proposal.base_version:
            log.info("refused stale proposal %s", proposal.summary)
            _drop_proposal(conn)
            # Returned, not raised: an error would roll the request back, and the drop must stay.
            return JSONResponse(status_code=409, content={"detail": PROPOSAL_STALE})
        if version is not None and version != proposal.base_version:
            log.info("asked to accept an older version of %s", proposal.summary)
            return JSONResponse(status_code=409, content={"detail": PROPOSAL_UPDATED, "code": "proposal_updated"})
        store.restore(conn, proposal.snapshot)
        _drop_proposal(conn)
        log.info("accepted %s", proposal.summary)
        return _view(conn, settings, week, now())


@app.post("/api/proposal/discard")
def discard_proposal(week: date) -> WeekOut:
    """Drop the waiting proposal, changing nothing, and return the viewed `week`. 404 if none waits."""
    with database() as (conn, settings):
        proposal = store.load_proposal(conn)
        if proposal is None:
            raise HTTPException(status_code=404, detail=NO_PROPOSAL)
        log.info("discarded %s", proposal.summary)
        _drop_proposal(conn)
        return _view(conn, settings, week, now())


class ItemIn(BaseModel):
    """A new item as the New item dialog collects it: local dates and times in my timezone.

    `week_start` is the week being viewed (its Monday). A "days" or "every_day" item
    belongs to it, and it is the week the response shows. An "every_day" item is a
    days item with one session of `session_min` on each chosen day.
    """

    week_start: date
    title: str
    preset: Literal["exact", "day", "day_range", "days", "every_day", "before_deadline"]
    day: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    weekdays: list[int] | None = None
    deadline_date: date | None = None
    deadline_time: time | None = None
    estimate_min: int | None = None
    max_chunk_min: int | None = None
    one_block_per_day: bool = False
    keep_length: bool = False
    session_min: int | None = None
    # Check-ins (Milestone 7). Left out: checkable unless it is an exact-time item, and Reschedule
    # (Skip for an exact-time item, which can't move). Left out when editing: kept as stored.
    checkable: bool | None = None
    on_miss: Literal["reschedule", "catch_up", "skip", "ask"] | None = None
    # Set when sending again after a 409 that said an "N times a week" item gets fewer sessions.
    accept_shortfall: bool = False
    propose: bool = False  # make a proposal to accept or discard instead of saving (Milestone 8)


class ItemFormOut(BaseModel):
    """A stored item in the dialog's terms, to fill in the edit dialog. Lengths are as typed, not rounded.

    `week_start` is the item's own week for "days" and "every_day" items (send it
    back as is). `editable` is false for Custom items, which the dialog can't show.
    """

    id: UUID
    source: str | None  # the week file it was imported from, or None if added in the app
    editable: bool
    series_id: UUID | None = None  # set on an occurrence of a series, which can't be made to repeat again
    week_start: date
    title: str
    preset: Literal["exact", "day", "day_range", "days", "every_day", "before_deadline", "custom"]
    day: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    weekdays: list[int] | None = None
    deadline_date: date | None = None
    deadline_time: time | None = None
    estimate_min: int | None = None
    max_chunk_min: int | None = None
    one_block_per_day: bool = False
    keep_length: bool = False
    session_min: int | None = None
    checkable: bool = False
    on_miss: Literal["reschedule", "catch_up", "skip", "ask"] = "reschedule"


class Invalid(ValueError):
    """A request the dialog should explain in words; it becomes a 422 with that message."""


NO_DAY_LEFT = "None of these days has room left this week."
DOES_NOT_FIT = (
    "It doesn't fit: there isn't enough free time in its days and work frames. "
    "Try more days, a later deadline or a smaller estimate."
)


# A planner timeout is not "doesn't fit": the solver ran out of work budget
# before finding any arrangement, which proves nothing either way.
VIEW_TIMED_OUT = "The planner ran out of time planning this week. Its old plan is kept."
ADD_TIMED_OUT = (
    "The planner ran out of time before finishing, so nothing was added. "
    "Try again with fewer days or a smaller estimate."
)
EDIT_TIMED_OUT = (
    "The planner ran out of time before finishing, so nothing was changed. "
    "Try again with fewer days or a smaller estimate."
)
CUSTOM_NOT_EDITABLE = "Change a Custom item in its week file."
ALREADY_CHECKED_IN = "It's already checked in, so its time can't change."
ITEM_GONE = "That item no longer exists."


@app.post("/api/items", status_code=201)
def add_item(request: ItemIn) -> WeekOut:
    """Add an item, re-plan the weeks it touches and return the viewed week. 422 if it doesn't fit."""
    with database() as (conn, settings):
        moment = now()
        try:
            item = to_item(request, settings, moment)
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if request.preset == "every_day":
            frames = store.list_work_frames(conn)
            if effective_item(item, [], frames, settings, moment).estimate_min == 0:
                raise HTTPException(status_code=422, detail=NO_DAY_LEFT)

        first, last = span_for_item(item, settings.timezone, moment)
        _put_and_plan(
            conn, settings, item, first, last, moment, ADD_TIMED_OUT, request.accept_shortfall,
            propose=f"Add {item.title}" if request.propose else None,
        )
        log.info("added %r, re-planned %s to %s", item.title, first, last)
        return _view(conn, settings, request.week_start, moment)


@app.delete("/api/items/{item_id}")
def delete_item(item_id: UUID, week: date, propose: bool = False) -> WeekOut:
    """Delete an item and its blocks, re-plan the weeks they were in, and return the viewed `week`.

    An item with check-in history is archived instead: its finished blocks stay
    as history, its sessions ahead are removed and it leaves the week view.
    Deleting a catch-up item marks its missed block as skipped.
    """
    with database() as (conn, settings):
        item = store.get_item(conn, item_id)
        if item is None or store.is_archived(conn, item_id):
            raise HTTPException(status_code=404, detail=ITEM_GONE)
        if item.flex_preset is FlexPreset.PROJECT:
            raise HTTPException(status_code=422, detail=NOT_A_PROJECT_ITEM)
        _no_proposal_waiting(conn)
        moment = now()
        blocks = store.list_blocks(conn)
        weeks = weeks_of_blocks([b for b in blocks if b.item_id == item_id], settings.timezone)
        history = item_id in _with_history(blocks)

        def change(target: Connection) -> None:
            _skip_occurrence(target, item_id)
            if history:
                store.archive_item(target, item_id, moment)
            else:
                checkins.skip_deleted_catch_up(target, item)
                store.delete_item(target, item_id)
            if item.parent_id is not None:
                projects.tidy(target, item.parent_id)  # a subtask: the project's order and chain close the gap

        if propose and weeks:
            _change_and_plan(
                conn, settings, change, weeks[0], weeks[-1], moment, log_name=f"deleting {item.title!r}",
                timed_out=CHANGE_TIMED_OUT, broke=items_would_not_fit, propose=f"Delete {item.title}",
            )
            return _view(conn, settings, week, moment)
        change(conn)
        try:
            if weeks:
                plan_weeks(conn, settings, weeks[0], weeks[-1], moment)
        except PlannerTimeout as error:
            # The item is gone either way. Weeks that didn't finish stay unmarked
            # and re-plan when next viewed.
            log.warning("re-planning after deleting %s: %s", item_id, error)
        return _view(conn, settings, week, moment)


@app.get("/api/items/{item_id}")
def get_item(item_id: UUID) -> ItemFormOut:
    """An item in the dialog's terms, to fill in the edit dialog."""
    with database() as (conn, settings):
        item = store.get_item(conn, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=ITEM_GONE)
        return from_item(item, store.item_source(conn, item_id), settings)


@app.put("/api/items/{item_id}")
def update_item(item_id: UUID, request: ItemIn, week: date) -> WeekOut:
    """Change an item, re-plan the weeks its old and new sessions touch, and return the viewed `week`.

    Like adding, it's all or nothing: 422 if the change doesn't fit, and then
    nothing changes. Fields the dialog doesn't show (dependencies, parent,
    series, source) are kept, and so are checkable and on_miss when left out. Sessions that already started
    or are done stay and count toward the work.
    """
    with database() as (conn, settings):
        old = store.get_item(conn, item_id)
        if old is None:
            raise HTTPException(status_code=404, detail=ITEM_GONE)
        if old.flex_preset is FlexPreset.PROJECT:
            raise HTTPException(status_code=422, detail=NOT_A_PROJECT_ITEM)
        if not editable(old):
            raise HTTPException(status_code=422, detail=CUSTOM_NOT_EDITABLE)
        _no_proposal_waiting(conn)
        moment = now()
        blocks = [b for b in store.list_blocks(conn) if b.item_id == item_id]
        moved = _when(request) != _when(from_item(old, None, settings))
        try:
            # A changed time must still lie ahead; an unchanged one may have passed (fix a past item's title).
            new = _edited(old, to_item(request, settings, moment, check_past=moved))
            if request.checkable is None:
                new.checkable = old.checkable
            if request.on_miss is None:
                new.on_miss = old.on_miss
            parent = store.get_item(conn, old.parent_id) if old.parent_id is not None else None
            if parent is not None and parent.deadline is not None and new.deadline is not None and new.deadline > parent.deadline:
                raise Invalid("A subtask can't be due after its project.")
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        # A fixed event that started can still change its time until it's checked in (nothing is recorded
        # for it yet); its started session is dropped and the changed item is planned like any other.
        started = [b for b in blocks if b.start <= moment] if moved and old.flex_preset is FlexPreset.EXACT else []
        if any(b.status is not BlockStatus.PLANNED for b in started):
            raise HTTPException(status_code=422, detail=ALREADY_CHECKED_IN)
        if moved and request.preset == "every_day":
            if effective_item(new, [], store.list_work_frames(conn), settings, moment).estimate_min == 0:
                raise HTTPException(status_code=422, detail=NO_DAY_LEFT)

        # A lower estimate cuts back locked sessions that now cover more than it, say after "+15 min"
        # ran into a fixed event (see trim_locked); nothing else shortens a locked session.
        shortened, trimmed = trim_locked(new, blocks, moment, settings.slot_min)

        # Weeks in play: where its current plan is now, where its trimmed sessions are, and where the
        # changed item can go.
        open_from = open_from_moment(moment, settings.slot_min)
        current = [b for b in blocks if b.status is BlockStatus.PLANNED and not b.locked and b.start >= open_from]
        trimmed_blocks = shortened + [b for b in blocks if b.id in set(trimmed)]
        weeks = weeks_of_blocks(current + started + trimmed_blocks, settings.timezone)
        if weeks_touched(new, settings.timezone, moment):
            weeks += span_for_item(new, settings.timezone, moment)
        if weeks:
            _put_and_plan(
                conn, settings, new, min(weeks), max(weeks), moment, EDIT_TIMED_OUT, request.accept_shortfall,
                propose=f"Change {new.title}" if request.propose else None, drop=[b.id for b in started] + trimmed,
                put=shortened, hand_edited=new.series_id is not None,
            )
        else:
            store.put_item(conn, new)  # nothing left to place, say a past item's new title
            if new.series_id is not None:
                store.mark_hand_edited(conn, new.id)  # a series edit leaves it alone from now on
        log.info("edited %r, re-planned %s", new.title, f"{min(weeks)} to {max(weeks)}" if weeks else "nothing")
        return _view(conn, settings, week, moment)


# Check-ins (Milestone 7)


BLOCK_GONE = "That session no longer exists."
CHECK_IN_DOES_NOT_FIT = "There isn't room left for the time you missed. Pick Skip or Catch up instead."
CATCH_UP_DOES_NOT_FIT = "There isn't room for a catch-up before it's due. Pick Skip instead."
CHECK_IN_TIMED_OUT = "The planner ran out of time before finishing, so the answer wasn't saved. Try again."


@app.get("/api/check-ins")
def list_check_ins() -> list[CheckInOut]:
    """Checkable blocks that ended without an answer, and Ask blocks waiting for a choice, earliest first."""
    with database() as (conn, settings):
        moment = now()
        expire_check_ins(conn, settings, moment)
        return [_check_in_out(block, item) for block, item in checkins.pending(conn, moment)]


@app.post("/api/blocks/{block_id}/check-in")
def check_in(block_id: UUID, request: CheckInIn, week: date) -> WeekOut:
    """Answer a check-in (or change an answer), run the on-miss policy, re-plan, and return the viewed `week`.

    All or nothing, like adding an item: 422 with a sentence if the missed part
    can't go anywhere, and then nothing is saved.

    A first Yes is a check-off (Part B): saved without re-planning, with Undo, and with the time
    it frees (an early one, or one that finishes the subtask). It changes no work left to place:
    an ended session counts as done until answered, and an early one is moved, not removed.
    """
    with database() as (conn, settings):
        moment = now()
        block = next((b for b in store.list_blocks(conn) if b.id == block_id), None)
        if block is None:
            raise HTTPException(status_code=404, detail=BLOCK_GONE)
        item = store.get_item(conn, block.item_id)
        assert item is not None  # blocks go with their item
        if request.finish and (request.answer != "yes" or item.parent_id is None):
            raise HTTPException(status_code=422, detail=FINISH_NEEDS_SUBTASK)
        first_yes = request.answer == "yes" and block.status is BlockStatus.PLANNED and request.catch_up is None
        if first_yes and not request.propose:
            return _check_off_session(conn, settings, block, item, moment, week, request.finish)
        resolution = _resolve(conn, settings, block, item, request, moment)
        if request.catch_up is not None:
            if resolution.catch_up is None:
                raise HTTPException(status_code=422, detail="Only a catch-up item can be changed when answering.")
            try:
                custom = to_item(request.catch_up, settings, moment)
            except Invalid as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            resolution = replace(resolution, catch_up=replace(custom, catch_up_of=block.id))
        _save_check_ins(
            conn, settings, [resolution], moment, f"check-in for {item.title!r}", request.accept_shortfall,
            propose=f"Check in {item.title}" if request.propose else None,
        )
        log.info("checked in %r: %s", item.title, request.answer)
        return _view(conn, settings, week, moment)


@app.post("/api/blocks/{block_id}/check-in/preview")
def preview_check_in(block_id: UUID, request: CheckInIn) -> CheckInPreviewOut:
    """What answering would do to the missed time, worked out without saving or planning. 422 if it would be refused."""
    with database() as (conn, settings):
        moment = now()
        block = next((b for b in store.list_blocks(conn) if b.id == block_id), None)
        if block is None:
            raise HTTPException(status_code=404, detail=BLOCK_GONE)
        item = store.get_item(conn, block.item_id)
        assert item is not None  # blocks go with their item
        chosen = None if request.action is None else OnMiss(request.action)
        try:
            resolution = checkins.resolve(
                conn, settings, block, item, checkins.Answer(request.answer), moment, request.done_min, chosen
            )
        except checkins.NeedsChoice:
            return CheckInPreviewOut(action=None, missed_min=0, item_title=item.title)  # an Ask with no choice yet
        except checkins.Refused as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        new = resolution.block
        if new.missed_action is None:
            return CheckInPreviewOut(action=None, missed_min=0, item_title=item.title)
        length = (block.end - block.start) // timedelta(minutes=1)
        missed = length - (new.actual_min or 0)
        preview = CheckInPreviewOut(action=new.missed_action.value, missed_min=missed, item_title=item.title)
        if resolution.catch_up is not None:
            _, why = checkins.catch_up_due(conn, settings, block, item, moment)
            preview.catch_up = from_item(resolution.catch_up, None, settings)
            preview.due_reason = why
            preview.recording = item.flex_preset is FlexPreset.EXACT
        return preview


# Completion (Part B): checking off sessions and subtasks, Log time, Undo, and pulling work into freed time.
# A check-off never re-plans: it frees time and offers to fill it. Unchecking puts work back through a new plan.


UNDO_FOR = timedelta(minutes=10)
NOTHING_TO_UNDO = "There's nothing to undo."
UNDO_TOO_LATE = "It's too late to undo that. Uncheck it instead."
UNDO_CHANGED = "Something changed since. Uncheck it instead."
UNDO_FILLED = "That time has been filled since. Uncheck it instead."
FINISH_NEEDS_SUBTASK = "Only a project's subtask can be finished as a whole, with Yes."
NOT_A_SUBTASK = "Only a project's subtask can be marked done here."
ALREADY_DONE = "It's already marked done."
NOT_DONE = "It isn't marked done."
NOTHING_TO_PULL = "It has no session after that time to pull in."
PULL_TOO_LONG = "Its next session is longer than the freed time."


@dataclass(slots=True)
class _CheckOff:
    """What a check-off writes, for saving it with its undo and working out the time it frees."""

    summary: str  # "Marked Write tests done", the Undo toast's text
    completed: dict[UUID, datetime | None]  # items whose completed_at changes, and to what
    put: list[Block]  # blocks added or changed
    gone: list[Block]  # blocks deleted
    freed: list[Block]  # blocks at the times they held before (moved or deleted), for the freed time
    item: Item  # the item checked off, for what to offer pulling in


def _save_check_off(
    conn: Connection, settings: SolverSettings, moment: datetime, week: date, off: _CheckOff
) -> WeekOut:
    """Write a check-off with no re-plan, keep its undo, and return the viewed week with the freed time.

    The undo holds the rows it touched as they were before and after (store.touched_rows), not the
    whole account: viewing an unplanned week saves its plan, and that must not block Undo.
    """
    _no_proposal_waiting(conn)
    item_ids = list(off.completed)
    block_ids = [b.id for b in off.put + off.gone]
    before = store.touched_rows(conn, item_ids, block_ids)
    # Blocks already in the touched blocks' old times, so Undo can tell time filled since from what was there.
    there = _in_old_times(conn, before, {str(i) for i in block_ids}, moment)
    store.put_blocks(conn, off.put)
    store.delete_blocks_by_id(conn, [b.id for b in off.gone])
    for item_id, at in off.completed.items():
        store.set_completed(conn, item_id, at)
    after = store.touched_rows(conn, item_ids, block_ids)
    saved = {
        "before": before, "after": after, "there": sorted(there),
        "items": [str(i) for i in item_ids], "blocks": [str(i) for i in block_ids],
    }
    store.save_undo(conn, off.summary, json.dumps(saved), store.data_version(conn), moment)
    log.info("%s", off.summary)
    out = _stored_view(conn, settings, week, moment)
    return out.model_copy(update={"freed": _freed_out(conn, settings, off, moment), "undo": off.summary})


def _stored_view(conn: Connection, settings: SolverSettings, week: date, moment: datetime) -> WeekOut:
    """The viewed week as stored, never planned: a check-off and its Undo don't solve, even when the
    viewed week has no plan yet (the page plans it when it next loads it)."""
    return week_out(conn, settings, week, moment)


def _in_old_times(conn: Connection, before: dict[str, dict[str, Any]], touched: set[str], moment: datetime) -> set[str]:
    """Ids of blocks, other than `touched`, in the times the `before` blocks that are planned and not over held.

    One statement: the blocks between the earliest start and the latest end, overlaps checked here.
    """
    spans = [
        (datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]))
        for row in before["blocks"].values()
        if row["status"] == BlockStatus.PLANNED.value and datetime.fromisoformat(row["end"]) > moment
    ]
    if not spans:
        return set()
    near = store.list_blocks(conn, min(s for s, _ in spans), max(e for _, e in spans), include_archived=True)
    return {
        str(b.id) for b in near
        if str(b.id) not in touched and any(b.start < end and start < b.end for start, end in spans)
    }


def _freed_out(conn: Connection, settings: SolverSettings, off: _CheckOff, moment: datetime) -> FreedOut | None:
    """The time from now on that the check-off freed, and the project's next subtask to offer pulling in."""
    spans = projects.freed_intervals(off.freed, moment)
    if not spans:
        return None
    pull = None
    if off.item.parent_id is not None and (project := store.get_item(conn, off.item.parent_id)) is not None:
        found = _to_pull(conn, settings, project, spans[0], moment)
        if found is not None:
            pull = ItemRef(id=found.id, title=found.title, estimate_min=found.estimate_min)
    return FreedOut(
        spans=[SpanOut(start=start, end=end) for start, end in spans],
        minutes=sum((end - start) // timedelta(minutes=1) for start, end in spans),
        pull=pull,
    )


def _to_pull(
    conn: Connection, settings: SolverSettings, project: Item, span: tuple[datetime, datetime], moment: datetime
) -> Item | None:
    """The subtask to offer for the freed `span`: the first in the project's order with a session after it
    that Pull in can actually move there (see _pull_blocks). In an in-order project only the first one with
    a session after it is tried: pulling a later subtask ahead of earlier work would break the order."""
    subtasks = projects.ordered(project, store.list_subtasks(conn, project.id))
    blocks = store.list_blocks(conn)
    frames = store.list_work_frames(conn)
    for subtask in subtasks:
        if projects.next_to_pull([subtask], blocks, span[1]) is None:
            continue
        sized = _pull_blocks(conn, settings, subtask, blocks, frames, span[0], span[1], moment, check_way=False)
        if not isinstance(sized, str):
            # The one query-backed check, once: what's in the way is the same for every subtask that fits.
            way = _pull_blocks(conn, settings, subtask, blocks, frames, span[0], span[1], moment)
            return None if isinstance(way, str) else subtask
        if projects.in_order(project):
            return None
    return None


def _check_off_session(
    conn: Connection, settings: SolverSettings, block: Block, item: Item, moment: datetime, week: date, finish: bool
) -> WeekOut:
    """A first Yes: the session done (moved back to when it was likely done, if early), saved without
    re-planning. With `finish`, or when it was the last of a subtask's work, the subtask is done too,
    and with `finish` its sessions ahead go."""
    try:
        resolution = checkins.resolve(conn, settings, block, item, checkins.Answer.YES, moment, any_day=True)
    except checkins.Refused as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    done = resolution.block
    blocks = [done if b.id == done.id else b for b in store.list_blocks(conn)]
    gone: list[Block] = []
    completed: dict[UUID, datetime | None] = {}
    if item.parent_id is not None and item.completed_at is None:
        if finish:
            _, gone = projects.complete(item, blocks, moment)
            completed[item.id] = moment
        else:
            estimate = effective_item(item, blocks, store.list_work_frames(conn), settings, moment).estimate_min or 0
            if projects.finished_by_sessions(item, estimate, blocks):
                completed[item.id] = moment
    summary = f"Marked {item.title} done" if completed else f"Checked off {item.title}"
    freed = ([block] if done.early else []) + gone
    return _save_check_off(conn, settings, moment, week, _CheckOff(summary, completed, [done], gone, freed, item))


def _subtask_or_422(conn: Connection, item_id: UUID) -> Item:
    item = store.get_item(conn, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=ITEM_GONE)
    if item.parent_id is None:
        raise HTTPException(status_code=422, detail=NOT_A_SUBTASK)
    return item


@app.post("/api/items/{item_id}/complete")
def complete_item(item_id: UUID, week: date) -> WeekOut:
    """Mark a subtask done as a whole (the Projects checkbox): its sessions ahead go, with no re-plan."""
    with database() as (conn, settings):
        moment = now()
        item = _subtask_or_422(conn, item_id)
        if item.completed_at is not None:
            raise HTTPException(status_code=422, detail=ALREADY_DONE)
        _, gone = projects.complete(item, store.list_blocks(conn), moment)
        off = _CheckOff(f"Marked {item.title} done", {item.id: moment}, [], gone, gone, item)
        return _save_check_off(conn, settings, moment, week, off)


@app.delete("/api/items/{item_id}/complete")
def uncomplete_item(item_id: UUID, week: date) -> WeekOut:
    """Uncheck a subtask: not done any more, and the work it has left goes back into planning as a new plan."""
    with database() as (conn, settings):
        moment = now()
        _no_proposal_waiting(conn)
        item = _subtask_or_422(conn, item_id)
        if item.completed_at is None:
            raise HTTPException(status_code=422, detail=NOT_DONE)
        span = _planned_span(conn, settings, item, moment)
        _plan_again(conn, settings, span, moment, f"Plan {item.title} again", lambda c: store.set_completed(c, item.id, None))
        return _view(conn, settings, week, moment)


@app.post("/api/blocks/{block_id}/uncheck")
def uncheck_block(block_id: UUID, week: date) -> WeekOut:
    """Take back a session's Yes (see checkins.uncheck). Its subtask is no longer done, and work that
    needs a place again goes back into planning as a new plan (saved right away if nothing moves)."""
    with database() as (conn, settings):
        moment = now()
        _no_proposal_waiting(conn)
        block, item = _block_and_item(conn, block_id)
        try:
            resolution = checkins.uncheck(conn, settings, block, item, moment)
        except checkins.NeedsChoice as error:
            raise HTTPException(status_code=422, detail="Answer its check-in again to pick what happens to it.") from error
        except checkins.Refused as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        span = _planned_span(conn, settings, item, moment)

        def take_back(target: Connection) -> None:
            if resolution is None:
                store.delete_blocks_by_id(target, [block.id])
            else:
                checkins.apply(target, [resolution])
            if item.completed_at is not None:
                store.set_completed(target, item.id, None)

        waiting_again = resolution is not None and resolution.block.status is BlockStatus.PLANNED
        if waiting_again:  # an ended session waiting for its answer counts as done, so nothing moves
            take_back(conn)
        else:
            _plan_again(conn, settings, span, moment, f"Plan {item.title} again", take_back)
        log.info("unchecked %r", item.title)
        return _view(conn, settings, week, moment)


def _planned_span(conn: Connection, settings: SolverSettings, item: Item, moment: datetime) -> tuple[date, date]:
    """The weeks an uncheck re-plans: this one on, and the item's own."""
    first = local_monday(moment, settings.timezone)
    return first, max([first + (MAX_SPAN_WEEKS - 1) * ONE_WEEK, *weeks_touched(item, settings.timezone, moment)])


def _plan_again(
    conn: Connection,
    settings: SolverSettings,
    span: tuple[date, date],
    moment: datetime,
    summary: str,
    take_back: Callable[[Connection], None],
) -> None:
    """An uncheck (`take_back`) and the re-plan of `span` it needs, as one new plan to accept or discard,
    like any other change: saved right away when no block moves. Discard undoes the uncheck too, so the
    session or subtask stays checked off and no work is left without a place."""
    first, last = span
    _change_and_plan(
        conn, settings, take_back, first, last, moment, log_name=summary, timed_out=CHANGE_TIMED_OUT,
        broke=items_would_not_fit, propose=summary, save_if_only=set(),
    )


class LogIn(BaseModel):
    minutes: int = Field(gt=0, le=24 * 60)


@app.post("/api/items/{item_id}/log")
def log_time(item_id: UUID, request: LogIn, week: date) -> WeekOut:
    """Log time worked on a subtask outside its sessions: a done block ending now, kept as history.

    Its sessions ahead shrink to the work left (projects.trim_sessions), with no re-plan; when no
    work is left, the subtask is done.
    """
    with database() as (conn, settings):
        moment = now()
        item = _subtask_or_422(conn, item_id)
        if item.completed_at is not None:
            raise HTTPException(status_code=422, detail=ALREADY_DONE)
        slot = settings.slot_min
        end = slot_start(floor_slot(moment, slot), slot)
        length = -(-request.minutes // slot) * slot  # on the slot grid; actual_min keeps what was typed
        logged = Block(
            item.id, end - timedelta(minutes=length), end, status=BlockStatus.DONE,
            actual_min=request.minutes, completed_at=moment, logged=True,
        )
        blocks = store.list_blocks(conn) + [logged]
        sized = effective_item(item, blocks, store.list_work_frames(conn), settings, moment)
        ahead = projects.sessions_ahead(item.id, blocks, moment)
        ahead_ids = {b.id for b in ahead}
        keep = max(0, (sized.estimate_min or 0) - placed_min(item, [b for b in blocks if b.id not in ahead_ids]))
        shortened, removed = projects.trim_sessions(ahead, keep, sized.min_chunk_min, slot)
        old = {b.id: b for b in ahead}
        freed = removed + [replace(old[b.id], start=b.end) for b in shortened]
        completed: dict[UUID, datetime | None] = {item.id: moment} if keep == 0 else {}
        summary = f"Logged {duration_text(request.minutes)} on {item.title}"
        return _save_check_off(conn, settings, moment, week, _CheckOff(summary, completed, [logged, *shortened], removed, freed, item))


class PullIn(BaseModel):
    start: datetime  # the freed time
    end: datetime
    item_id: UUID  # whose next session after it moves in
    propose: bool = True  # shown as a new plan when other sessions move; saved right away when none do


def _pull_blocks(
    conn: Connection,
    settings: SolverSettings,
    item: Item,
    blocks: list[Block],
    frames: list[WorkFrame],
    start: datetime,
    end: datetime,
    moment: datetime,
    check_way: bool = True,
) -> tuple[Block, list[Block]] | str:
    """How Pull in would move `item`'s next session after [start, end) into it: (that session, the blocks
    to save), or why it can't. The offer and the button both ask this, so an offered Pull in never fails.

    A session no longer than the freed time moves in at its start (the rest stays free). A longer one is
    split, only if the item is splittable and both pieces are at least its shortest: a piece that fills the
    freed time, and the rest where the session was.
    """
    start = max(start.astimezone(UTC), open_from_moment(moment, settings.slot_min))
    end = end.astimezone(UTC)
    later = [b for b in projects.sessions_ahead(item.id, blocks, moment) if b.start >= end]
    if not later or end <= start:
        return NOTHING_TO_PULL
    session = later[0]
    length, room = session.end - session.start, end - start
    if length <= room:
        put = [replace(session, start=start, end=start + length, locked=True)]
    else:
        sized = effective_item(item, blocks, frames, settings, moment)
        shortest = timedelta(minutes=sized.min_chunk_min or 0)
        if sized.min_chunk_min is None or room < shortest or length - room < shortest:
            return PULL_TOO_LONG
        put = [Block(item.id, start, end, locked=True), replace(session, end=session.start + (length - room))]
    if check_way and (blocker := _in_the_way(conn, put[0], moment)) is not None:
        return f"{blocker} is there already."
    return session, put


@app.post("/api/freed/pull")
def pull_in(request: PullIn, week: date) -> WeekOut:
    """Move the item's next session after the freed time into it, locked there ("Pull in").

    A splittable session longer than the freed time is split: a piece that fills it, and the rest,
    both at least its shortest. Saved right away when nothing else moves, else a new plan.
    """
    with database() as (conn, settings):
        moment = now()
        item = store.get_item(conn, request.item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=ITEM_GONE)
        blocks = store.list_blocks(conn)
        frames = store.list_work_frames(conn)
        pulled = _pull_blocks(conn, settings, item, blocks, frames, request.start, request.end, moment)
        if isinstance(pulled, str):
            raise HTTPException(status_code=422, detail=pulled)
        session, put = pulled
        summary = f"Pull in {item.title}"
        weeks = weeks_of_blocks([session, *put], settings.timezone) + list(span_for_item(item, settings.timezone, moment))
        first = max(min(weeks), local_monday(moment, settings.timezone))
        held = _change_and_plan(
            conn, settings, lambda target: store.put_blocks(target, put), first, max(first, max(weeks)), moment,
            log_name=summary, timed_out=CHANGE_TIMED_OUT, broke=items_would_not_fit,
            propose=summary if request.propose else None, save_if_only={b.id for b in put},
        )
        log.info("%s (%s)", summary, "proposed" if held else "saved")
        return _view(conn, settings, week, moment)


@app.post("/api/undo")
def undo(week: date) -> WeekOut:
    """Undo the last check-off: the rows it touched go back as they were, with no re-plan.

    Refused (409) after UNDO_FOR, once any of those rows changed since, or once something else took the time
    a session it would put back held (UNDO_FILLED: a re-plan filled the freed time). Uncheck instead then.
    Like the check-off, it never solves: the viewed week comes back as stored.
    """
    with database() as (conn, settings):
        moment = now()
        _no_proposal_waiting(conn)
        action = store.load_undo(conn)
        if action is None:
            raise HTTPException(status_code=409, detail=NOTHING_TO_UNDO)
        if moment - action.created_at > UNDO_FOR:
            raise HTTPException(status_code=409, detail=UNDO_TOO_LATE)
        saved = json.loads(action.snapshot)
        item_ids = [UUID(i) for i in saved["items"]]
        block_ids = [UUID(i) for i in saved["blocks"]]
        if store.touched_rows(conn, item_ids, block_ids) != saved["after"]:
            raise HTTPException(status_code=409, detail=UNDO_CHANGED)
        # Its freed time may have been filled since (a check-in that went unanswered re-planned, say):
        # putting the sessions back would double-book it.
        touched = {str(i) for i in block_ids}
        if not _in_old_times(conn, saved["before"], touched, moment) <= set(saved["there"]):
            raise HTTPException(status_code=409, detail=UNDO_FILLED)
        store.put_back(conn, saved["before"], block_ids)
        store.drop_undo(conn)
        log.info("undid %s", action.summary)
        return _stored_view(conn, settings, week, moment)


# Moving blocks by hand (Milestone 9)


class MoveIn(BaseModel):
    start: datetime  # the new start; the session keeps its length
    propose: bool = False  # see ItemIn


class UnlockIn(BaseModel):
    propose: bool = False  # see ItemIn


MOVE_ONLY_WORK = "Only a work session the planner placed can be moved here. Move a fixed event by changing its time."
MOVE_NOT_OPEN = "Only a session that isn't over, or ended and isn't checked in yet, can be moved."
MOVE_IN_PAST = "A session has to end after now."
MOVE_OFF_GRID = "A session has to start on the slot grid."


@app.post("/api/blocks/{block_id}/move")
def move_block(block_id: UUID, request: MoveIn, week: date) -> WeekOut:
    """Move a work session to `start`, keeping its length, and lock it there.

    Like "+15 min", it works until the session is answered: before it starts, while it runs,
    or (with check-ins) after it ends and before its check-in. The new spot has to end after
    now, so a running session can move to when it really started.

    The planner keeps a locked block where it is, so it plans the rest around it.
    A session the planner placed that is in the way gets placed again. A fixed
    event, a finished session or another locked one refuses the spot (422).
    """
    with database() as (conn, settings):
        moment = now()
        block, item = _block_and_item(conn, block_id)
        if item.flex_preset is FlexPreset.EXACT:
            raise HTTPException(status_code=422, detail=MOVE_ONLY_WORK)
        # One without check-ins never gets an answer, so once it ends it's history.
        over = block.end <= moment and not item.checkable
        if block.status is not BlockStatus.PLANNED or over:
            raise HTTPException(status_code=422, detail=MOVE_NOT_OPEN)
        start = request.start.astimezone(UTC)
        if start + (block.end - block.start) <= moment:
            raise HTTPException(status_code=422, detail=MOVE_IN_PAST)
        if slot_start(floor_slot(start, settings.slot_min), settings.slot_min) != start:
            raise HTTPException(status_code=422, detail=MOVE_OFF_GRID)
        moved = replace(block, start=start, end=start + (block.end - block.start), locked=True)
        if (blocker := _in_the_way(conn, moved, moment)) is not None:
            raise HTTPException(status_code=422, detail=f"{blocker} is there already. Pick a free spot.")
        _re_plan_block(conn, settings, item, block, moved, moment, f"Move {item.title}", request.propose)
        log.info("moved %r to %s", item.title, start)
        return _view(conn, settings, week, moment)


@app.post("/api/blocks/{block_id}/unlock")
def unlock_block(block_id: UUID, request: UnlockIn, week: date) -> WeekOut:
    """Hand a locked session that hasn't started back to the planner, which may move it again."""
    with database() as (conn, settings):
        moment = now()
        block, item = _block_and_item(conn, block_id)
        if not block.locked or block.status is not BlockStatus.PLANNED or block.start <= moment:
            raise HTTPException(status_code=422, detail="Only a locked session that hasn't started can be unlocked.")
        unlocked = replace(block, locked=False)
        _re_plan_block(conn, settings, item, block, unlocked, moment, f"Unlock {item.title}", request.propose)
        log.info("unlocked %r", item.title)
        return _view(conn, settings, week, moment)


class ExtendIn(BaseModel):
    propose: bool = False  # show a new plan when other sessions move; saved right away when none do


EXTEND_NOT_OPEN = "Only a session or event that isn't over, or ended and isn't checked in yet, can get more time."


@app.post("/api/blocks/{block_id}/extend")
def extend_block(block_id: UUID, request: ExtendIn, week: date) -> WeekOut:
    """"+15 min": a session with no answer yet (not started, running, or waiting for its check-in)
    grows by one slot and locks.

    The item's estimate grows by the same amount, since the work took longer. A
    fixed event's end moves one slot later instead (this date only, for a series).
    Running into a fixed event is allowed and shows as an overlap; a finished,
    locked or running session in the way refuses it (422). With `propose`, it
    is saved right away when no other session moves, else held as a new plan.
    """
    with database() as (conn, settings):
        moment = now()
        block, item = _block_and_item(conn, block_id)
        # Before it starts, while it runs, or (with check-ins) until it's answered. One without
        # check-ins never gets an answer, so once it ends it's over.
        over = block.end <= moment and not item.checkable
        if block.status is not BlockStatus.PLANNED or over:
            raise HTTPException(status_code=422, detail=EXTEND_NOT_OPEN)
        slot = timedelta(minutes=settings.slot_min)
        longer = replace(block, end=block.end + slot, locked=True)
        tail = replace(block, start=block.end, end=longer.end)
        if (blocker := _in_the_way(conn, tail, moment, fixed_ok=True)) is not None:
            raise HTTPException(status_code=422, detail=f"It would run into {blocker}.")
        fixed = item.flex_preset is FlexPreset.EXACT
        if fixed:
            # A fixed event's end moves (this date only, for a series); its started session is
            # placed again at the new times, as when its time is edited.
            grown = replace(item, preset_params={**item.preset_params, "end": item.preset_params["end"] + slot})
        else:
            grown = replace(item, estimate_min=(item.estimate_min or 0) + settings.slot_min)

        def change(target: Connection) -> None:
            store.put_item(target, grown)
            if grown.series_id is not None:
                store.mark_hand_edited(target, grown.id)  # a series edit leaves this date's change alone
            if fixed:
                store.delete_blocks(target, [block.id])
            else:
                store.put_blocks(target, [longer])

        summary = f"Add {duration_text(settings.slot_min)} to {item.title}"
        weeks = weeks_of_blocks([longer], settings.timezone) + list(span_for_item(item, settings.timezone, moment))
        first = max(min(weeks), local_monday(moment, settings.timezone))
        held = _change_and_plan(
            conn, settings, change, first, max(first, max(weeks)), moment, log_name=summary, timed_out=CHANGE_TIMED_OUT,
            broke=items_would_not_fit, propose=summary if request.propose else None,
            save_if_only={block.id}, save_if_only_items={item.id} if fixed else None,
        )
        log.info("%s (%s)", summary, "proposed" if held else "saved")
        return _view(conn, settings, week, moment)


SESSION_NOT_DELETABLE = "Only a session with no answer yet, of an item with other sessions, can be deleted on its own."


def _every_day(item: Item) -> bool:
    return item.flex_preset is FlexPreset.DAYS and bool(item.preset_params.get("every_day", False))


def deletes_alone(item: Item) -> bool:
    """Whether one session of `item` can be deleted on its own: flexible work, not a fixed event.
    Its work is a stored estimate, or (every one of these days) its days. It also needs another
    session (see delete_block)."""
    if item.flex_preset in (FlexPreset.EXACT, FlexPreset.PROJECT):
        return False
    return _every_day(item) or item.estimate_min is not None


def _minutes(block: Block) -> int:
    return int((block.end - block.start).total_seconds() // 60)


@app.delete("/api/blocks/{block_id}")
def delete_block(block_id: UUID, week: date, propose: bool = False) -> WeekOut:
    """"This session": delete one session with no answer yet (before it starts, while it runs, or,
    with check-ins, until it's checked in), and take it off the item's work, so an "N times a week"
    item gets one fewer session that week: its minutes come off the estimate, or, for "every one of
    these days", its day comes off the chosen days. With `propose`, it is saved right away when no
    other session moves, else held as a new plan.
    """
    with database() as (conn, settings):
        moment = now()
        block, item = _block_and_item(conn, block_id)
        others = [b for b in store.list_blocks(conn, include_archived=True) if b.item_id == item.id and b.id != block.id]
        over = block.end <= moment and not item.checkable
        if block.status is not BlockStatus.PLANNED or over or not others or not deletes_alone(item) or store.is_archived(conn, item.id):
            raise HTTPException(status_code=422, detail=SESSION_NOT_DELETABLE)
        smaller = _without_session(item, block, settings.timezone)
        if smaller is None:
            raise HTTPException(status_code=422, detail=SESSION_NOT_DELETABLE)

        def change(target: Connection) -> None:
            store.put_item(target, smaller)
            if smaller.series_id is not None:
                store.mark_hand_edited(target, smaller.id)  # a series edit leaves this week's change alone
            store.delete_blocks(target, [block.id])

        summary = f"Delete a session of {item.title}"
        weeks = weeks_of_blocks([block], settings.timezone) + list(span_for_item(item, settings.timezone, moment))
        first = max(min(weeks), local_monday(moment, settings.timezone))
        held = _change_and_plan(
            conn, settings, change, first, max(first, max(weeks)), moment, log_name=summary, timed_out=CHANGE_TIMED_OUT,
            broke=items_would_not_fit, propose=summary if propose else None, save_if_only={block.id},
        )
        log.info("%s (%s)", summary, "proposed" if held else "saved")
        return _view(conn, settings, week, moment)


def _without_session(item: Item, block: Block, timezone: str) -> Item | None:
    """The item with `block`'s session taken off its work, or None if that would leave it none:
    the block's local day off an "every one of these days" item's days, else its minutes off the estimate."""
    if _every_day(item):
        day = block.start.astimezone(ZoneInfo(timezone)).weekday()
        days = list(item.preset_params["weekdays"])
        if day not in days or len(days) < 2:
            return None
        return replace(item, preset_params={**item.preset_params, "weekdays": [d for d in days if d != day]})
    left = (item.estimate_min or 0) - _minutes(block)
    return replace(item, estimate_min=left) if left > 0 else None


def _block_and_item(conn: Connection, block_id: UUID) -> tuple[Block, Item]:
    """The stored block and its item, or 404."""
    block = next((b for b in store.list_blocks(conn) if b.id == block_id), None)
    if block is None:
        raise HTTPException(status_code=404, detail=BLOCK_GONE)
    item = store.get_item(conn, block.item_id)
    assert item is not None  # blocks go with their item
    return block, item


def _in_the_way(conn: Connection, moved: Block, moment: datetime, fixed_ok: bool = False) -> str | None:
    """The title of a block `moved` would overlap that the planner keeps where it is, if any:
    a fixed event (unless `fixed_ok`), a finished or locked session, or one that already started.

    Sessions the planner placed that haven't started don't count: they are placed again around it.
    """
    for other in store.list_blocks(conn, moved.start, moved.end):
        if other.id == moved.id:
            continue
        other_item = store.get_item(conn, other.item_id)
        assert other_item is not None
        if other_item.flex_preset is FlexPreset.EXACT:
            if not fixed_ok:
                return other_item.title
        elif is_kept(other) or other.start <= moment:
            return other_item.title
    return None


def _re_plan_block(
    conn: Connection,
    settings: SolverSettings,
    item: Item,
    old: Block,
    new: Block,
    moment: datetime,
    summary: str,
    propose: bool,
) -> None:
    """Save `new` in place of `old` and re-plan the weeks of both spots and the item's own weeks, all or nothing."""
    weeks = weeks_of_blocks([old, new], settings.timezone) + list(span_for_item(item, settings.timezone, moment))
    first = max(min(weeks), local_monday(moment, settings.timezone))
    _change_and_plan(
        conn, settings, lambda target: store.put_blocks(target, [new]), first, max(first, max(weeks)), moment,
        log_name=summary, timed_out=CHANGE_TIMED_OUT, broke=items_would_not_fit, propose=summary if propose else None,
    )


def _resolve(
    conn: Connection, settings: SolverSettings, block: Block, item: Item, request: CheckInIn, moment: datetime
) -> checkins.Resolution:
    """The answer's result, without saving it. 422 with the sentence if it can't be recorded."""
    chosen = None if request.action is None else OnMiss(request.action)
    try:
        return checkins.resolve(
            conn, settings, block, item, checkins.Answer(request.answer), moment, request.done_min, chosen
        )
    except checkins.Refused as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def expire_check_ins(conn: Connection, settings: SolverSettings, moment: datetime) -> bool:
    """Count check-ins left unanswered too long as No. If their policies can't fit, they wait for a choice instead.

    Viewing a week and the check-in job (job.py) both call it. A waiting proposal survives
    (Milestone 11e): the same rule is applied inside its snapshot and it moves to the new data
    version (_carry_proposal). Returns whether any expired.
    """
    resolutions = checkins.expire_all(conn, settings, moment)
    if not resolutions:
        return False
    proposal = store.load_proposal(conn)
    if proposal is not None:
        store.drop_proposal(conn)  # for now: saving refuses while one waits (_no_proposal_waiting)
    _save_expired(conn, settings, resolutions, moment)
    if proposal is not None:
        _carry_proposal(conn, settings, proposal, moment)
    log.info("%d check-in(s) went unanswered", len(resolutions))
    return True


def _save_expired(conn: Connection, settings: SolverSettings, resolutions: list[checkins.Resolution], moment: datetime) -> None:
    """Save unanswered check-ins with their policies and re-plan, or, if that can't fit, as waiting for a choice."""
    try:
        _save_check_ins(conn, settings, resolutions, moment, "unanswered check-ins")
    except HTTPException:
        checkins.apply(conn, [checkins.waiting(r) for r in resolutions])


def _carry_proposal(conn: Connection, settings: SolverSettings, proposal: store.StoredProposal, moment: datetime) -> None:
    """Keep a waiting proposal across check-ins that just went unanswered.

    The 4-hour rule runs inside the proposal's snapshot as well (restored in a savepoint that is
    undone), and the proposal is stored again with that snapshot, the saved blocks as its "before",
    and the new data version, so Accept takes it. The page still showing the old version is told to
    reload (Accept's `version`). If anything goes wrong, it's dropped with the old notice instead.
    """
    try:
        with store.trial(conn):
            store.restore(conn, proposal.snapshot)
            inside = checkins.expire_all(conn, settings, moment)
            if inside:
                _save_expired(conn, settings, inside, moment)
            carried = store.snapshot(conn)
    except (PlannerTimeout, HTTPException) as error:
        log.warning("dropped the proposal %s: %s", proposal.summary, error)
        store.set_notice(conn, PROPOSAL_DROPPED)
        return
    proposal.snapshot = carried
    proposal.blocks_before = [(b.id, b.start, b.end) for b in store.list_blocks(conn, include_archived=True)]
    proposal.base_version = store.data_version(conn)
    store.save_proposal(conn, proposal)
    log.info("carried the proposal %s past unanswered check-ins", proposal.summary)


def _save_check_ins(
    conn: Connection,
    settings: SolverSettings,
    resolutions: list[checkins.Resolution],
    moment: datetime,
    log_name: str,
    accept_shortfall: bool | None = None,
    propose: str | None = None,
) -> None:
    """Store answers and re-plan from this week on, all or nothing (HTTPException and nothing saved).

    With `propose` (its summary), the answer becomes the waiting proposal instead (see _change_and_plan).

    Refused if a week that fit stops fitting, a catch-up isn't placed in full,
    or an item has more unplaced work than before. An answer that leaves an
    "N times a week" item with fewer sessions needs accept_shortfall (else
    409); None, for check-ins that went unanswered, asks nothing and leaves
    it to the week's banner.
    """
    items = {i.id: i for i in store.list_items(conn)}
    answered = [items[r.block.item_id] for r in resolutions]
    catch_ups = [r.catch_up for r in resolutions if r.catch_up is not None]
    first = local_monday(moment, settings.timezone)
    touched = [w for i in answered + catch_ups for w in weeks_touched(i, settings.timezone, moment)]
    last = max([first + (MAX_SPAN_WEEKS - 1) * ONE_WEEK, *touched])

    def unplaced(at: Connection, item: Item) -> int:
        blocks = store.list_blocks(at)
        return remaining_min(effective_item(item, blocks, store.list_work_frames(at), settings, moment), blocks)

    before = {i.id: unplaced(conn, i) for i in answered}
    short_before = _shortfalls(conn, settings, moment)

    def all_placed(trial: Connection) -> None:
        if accept_shortfall is not None:
            _confirm_shortfalls(trial, settings, moment, short_before, accept_shortfall, {i.id for i in answered})
        if any(unplaced(trial, c) > 0 for c in catch_ups):
            raise HTTPException(status_code=422, detail=CATCH_UP_DOES_NOT_FIT)
        if any(unplaced(trial, i) > before[i.id] for i in answered):
            raise HTTPException(status_code=422, detail=CHECK_IN_DOES_NOT_FIT)

    _change_and_plan(
        conn,
        settings,
        lambda trial: checkins.apply(trial, resolutions),
        first,
        last,
        moment,
        log_name=log_name,
        timed_out=CHECK_IN_TIMED_OUT,
        broke=lambda _weeks: CHECK_IN_DOES_NOT_FIT,
        check=all_placed,
        propose=propose,
    )


# Fewer sessions for "N times a week" items


@app.post("/api/shortfalls/{item_id}/accept")
def accept_shortfall(item_id: UUID, week: date) -> WeekOut:
    """Hide the banner for an item getting fewer sessions, until it drops further. Returns the viewed `week`."""
    with database() as (conn, settings):
        _no_proposal_waiting(conn)
        moment = now()
        short = next((s for s in _shortfalls(conn, settings, moment) if s.item_id == item_id), None)
        if short is not None:
            store.acknowledge_shortfall(conn, item_id, short.gets)
        return _view(conn, settings, week, moment)


def _shortfalls(conn: Connection, settings: SolverSettings, moment: datetime) -> list[Shortfall]:
    return shortfalls(store.list_items(conn), store.list_blocks(conn), store.list_work_frames(conn), settings, moment)


def _confirm_shortfalls(
    trial: Connection,
    settings: SolverSettings,
    moment: datetime,
    before: list[Shortfall],
    accept: bool,
    changed: set[UUID],
) -> None:
    """409 with the sentence to confirm if the change leaves a changed item with fewer sessions than before.

    Only the changed items count: a shortfall depends on the item's own days,
    so a change can't cause one in another item. Once accepted, the change
    counts as acknowledged, so no banner follows it.
    """
    was = {s.item_id: s.gets for s in before}
    found = _shortfalls(trial, settings, moment)
    new = [s for s in found if s.item_id in changed and s.gets < was.get(s.item_id, s.sessions)]
    if not new:
        return
    if not accept:
        raise HTTPException(status_code=409, detail=" ".join(shortfall_message(s, settings, moment) for s in new))
    for s in new:
        store.acknowledge_shortfall(trial, s.item_id, s.gets)


def shortfall_message(short: Shortfall, settings: SolverSettings, moment: datetime) -> str:
    """"Workout gets 2 of 3 sessions this week: only Wed and Fri are left." """
    this_week = short.week == local_monday(moment, settings.timezone)
    when = "this week" if this_week else f"the week of {week_title(short.week)}"
    names = [f"{day:%a}" for day in short.days_left]
    if not names:
        left = "none of its days are left"
    elif len(names) == 1:
        left = f"only {names[0]} is left"
    else:
        left = f"only {', '.join(names[:-1])} and {names[-1]} are left"
    return f"{short.title} gets {short.gets} of {short.sessions} sessions {when}: {left}."


def _with_history(blocks: list[Block]) -> set[UUID]:
    """Items with check-in history: a block that was answered (done, partial, missed or unanswered)."""
    return {b.item_id for b in blocks if b.status is not BlockStatus.PLANNED}


def _check_in_out(block: Block, item: Item) -> CheckInOut:
    policy = checkins.policy_for(item)
    choices = [OnMiss.CATCH_UP, OnMiss.SKIP] if item.flex_preset is FlexPreset.EXACT else [OnMiss.RESCHEDULE, OnMiss.CATCH_UP, OnMiss.SKIP]
    return CheckInOut(
        block_id=block.id,
        item_id=item.id,
        title=item.title,
        start=block.start,
        end=block.end,
        fixed=item.flex_preset is FlexPreset.EXACT,
        status=block.status.value,
        done_min=block.actual_min,
        on_miss=policy.value,
        choices=[c.value for c in choices],
        subtask=item.parent_id is not None,
    )


# Series


class SeriesIn(ItemIn):
    """A repeating item: the New item dialog's fields plus how it repeats.

    The item fields describe every occurrence; their dates are ignored, since
    each occurrence's date fills them in. `repeat_weekdays` are the days a
    weekly series falls on. A days item ("days", "every_day") repeats as a
    whole week, so it takes no repeat days and its series starts on the Monday
    of `start_date`'s week.
    """

    freq: Literal["daily", "weekly"] = "weekly"
    interval: int = 1
    repeat_weekdays: list[int] = []
    start_date: date
    end_date: date | None = None
    # Editing: the skipped dates from today on to keep. Leaving one out brings it back; a
    # date can't be added here (deleting that date's occurrence skips it). None keeps them all.
    skipped_dates: list[date] | None = None


class SeriesFormOut(BaseModel):
    """A stored series in the dialog's terms, to fill in the edit dialog."""

    id: UUID
    source: str | None
    title: str
    preset: Literal["exact", "day", "day_range", "days", "every_day", "before_deadline"]
    start_time: time | None = None
    end_time: time | None = None
    weekdays: list[int] | None = None
    deadline_time: time | None = None
    estimate_min: int | None = None
    max_chunk_min: int | None = None
    one_block_per_day: bool = False
    keep_length: bool = False
    session_min: int | None = None
    checkable: bool = False
    on_miss: Literal["reschedule", "catch_up", "skip", "ask"] = "reschedule"
    freq: Literal["daily", "weekly"]
    interval: int
    repeat_weekdays: list[int]
    start_date: date
    end_date: date | None = None
    skipped_dates: list[date] = []  # dates from today on that were skipped (an occurrence deleted)


SERIES_GONE = "That repeating item no longer exists."
ALREADY_REPEATS = "It already repeats. Edit the series instead."
SERIES_TIMED_OUT = (
    "The planner ran out of time before finishing, so nothing was changed. "
    "Try again, or change fewer weeks at once."
)


@app.post("/api/series", status_code=201)
def add_series(request: SeriesIn) -> WeekOut:
    """Add a repeating item and re-plan every week from this one on, like a work frame. 422 if a week stops fitting."""
    with database() as (conn, settings):
        try:
            series = to_series(request, settings, now())
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return _change_everywhere(
            conn, settings, lambda trial: store.put_series(trial, series), request.week_start, repr(series.title),
            propose=f"Add repeating {series.title}" if request.propose else None,
        )


@app.post("/api/items/{item_id}/repeat")
def repeat_item(item_id: UUID, request: SeriesIn, week: date) -> WeekOut:
    """Turn a one-off item into a series, with the item as its occurrence on the item's own date.

    The item keeps its id and its sessions, so done work stays. If it hasn't
    started and the rule falls on its date, it is rebuilt from the new
    template; otherwise it stays as it is and counts as edited by hand. Its
    date may have passed; only a start date other than the item's own has to
    lie ahead. Re-plans like adding a series, all or nothing.
    """
    with database() as (conn, settings):
        old = store.get_item(conn, item_id)
        if old is None:
            raise HTTPException(status_code=404, detail=ITEM_GONE)
        if old.series_id is not None:
            raise HTTPException(status_code=422, detail=ALREADY_REPEATS)
        if not editable(old):
            raise HTTPException(status_code=422, detail=CUSTOM_NOT_EDITABLE)
        moment = now()
        day = _item_date(old, settings)
        if request.preset in ("days", "every_day"):
            day = monday(day)
        try:
            series = to_series(request, settings, moment, check_past=request.start_date != day)
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        rebuild = old.id in {i.id for i in _not_started_items([old], conn, settings, moment)} and bool(
            occurrence_dates(series, day, day)
        )
        base = occurrence_on(series, day) if rebuild else old
        linked = replace(
            base,
            id=old.id,
            parent_id=old.parent_id,
            depends_on=old.depends_on,
            catch_up_of=old.catch_up_of,
            series_id=series.id,
            occurrence_date=day,
        )

        def change(trial: Connection) -> None:
            store.put_series(trial, series)
            store.put_item(trial, linked)
            if not rebuild:
                store.mark_hand_edited(trial, linked.id)

        return _change_everywhere(
            conn, settings, change, week, repr(series.title), propose=f"Repeat {old.title}" if request.propose else None
        )


def _item_date(item: Item, settings: SolverSettings) -> date:
    """The local date a one-off item belongs to: its day, its week's Monday, or its due date."""
    form = from_item(item, None, settings)
    if form.preset in ("days", "every_day"):
        return form.week_start
    if form.preset == "before_deadline":
        assert form.deadline_date is not None
        return form.deadline_date
    assert form.day is not None
    return form.day


@app.get("/api/series/{series_id}")
def get_series(series_id: UUID) -> SeriesFormOut:
    with database() as (conn, settings):
        series = store.get_series(conn, series_id)
        if series is None:
            raise HTTPException(status_code=404, detail=SERIES_GONE)
        form = from_series(series, store.series_source(conn, series_id))
        today = now().astimezone(ZoneInfo(settings.timezone)).date()
        return form.model_copy(update={"skipped_dates": [d for d in series.skipped_dates if d >= today]})


@app.put("/api/series/{series_id}")
def update_series(series_id: UUID, request: SeriesIn, week: date) -> WeekOut:
    """Change a series. Occurrences that haven't started are rebuilt from the new template,
    except ones edited by hand; started and past ones stay as they are. All or nothing."""
    with database() as (conn, settings):
        old = store.get_series(conn, series_id)
        if old is None:
            raise HTTPException(status_code=404, detail=SERIES_GONE)
        moment = now()
        try:
            # An unchanged start may have passed, so an old series can still be edited.
            new = to_series(request, settings, moment, check_past=request.start_date != old.start_date)
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        try:
            skipped = _kept_skips(old, request.skipped_dates, moment.astimezone(ZoneInfo(settings.timezone)).date())
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        new = replace(new, id=old.id, skipped_dates=skipped)

        def change(trial: Connection) -> None:
            started = _started_to_move(trial, settings, series_id, new, moment)
            store.put_series(trial, new)
            for occurrence in _not_started(trial, settings, series_id, moment):
                if not store.hand_edited(trial, occurrence.id):
                    store.delete_item(trial, occurrence.id)  # the planner creates it again from the new template
            for moved, sessions in started:  # today's, started but not answered: to its new time
                store.delete_blocks(trial, sessions)
                store.put_item(trial, moved)

        return _change_everywhere(
            conn, settings, change, week, repr(new.title), propose=f"Change repeating {new.title}" if request.propose else None
        )


class SplitIn(SeriesIn):
    """The series from `from_date` on, as the edit form sends it ("This and following events", Milestone 9)."""

    from_date: date  # the first date that changes: the dragged occurrence's date, or where it was dropped if earlier


@app.post("/api/series/{series_id}/split")
def split_series(series_id: UUID, request: SplitIn, week: date) -> WeekOut:
    """Change a series from `from_date` on, keeping the dates before it as they are.

    The old series ends the day before, and a new one with the request's fields
    starts on `from_date`, ending when the old one did. Skipped dates go to the
    side they fall on. Occurrences from that date on that haven't started are
    rebuilt from the new series, except ones edited by hand, which move to it
    with their own times. When nothing comes before `from_date`, it is an
    ordinary series edit. All or nothing, re-planned like a series edit.
    """
    with database() as (conn, settings):
        old = store.get_series(conn, series_id)
        if old is None:
            raise HTTPException(status_code=404, detail=SERIES_GONE)
        moment = now()
        split = max(request.from_date, old.start_date)
        try:
            later = to_series(request.model_copy(update={"start_date": split}), settings, moment)
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        later = replace(later, end_date=old.end_date, skipped_dates=[d for d in old.skipped_dates if d >= split])
        # Nothing before it (dragging the first date): the whole series changes, keeping its id.
        earlier = None
        if split == old.start_date:
            later = replace(later, id=old.id)
        else:
            earlier = replace(old, end_date=split - timedelta(days=1), skipped_dates=[d for d in old.skipped_dates if d < split])

        def change(trial: Connection) -> None:
            moving = [o for o in _not_started(trial, settings, series_id, moment) if (o.occurrence_date or split) >= split]
            started = [
                (moved, sessions)
                for moved, sessions in _started_to_move(trial, settings, series_id, later, moment)
                if moved.occurrence_date is not None and moved.occurrence_date >= split
            ]
            if earlier is not None:
                store.put_series(trial, earlier)
            store.put_series(trial, later)
            for occurrence in moving:
                if store.hand_edited(trial, occurrence.id):
                    store.put_item(trial, replace(occurrence, series_id=later.id))  # keeps its own time
                else:
                    store.delete_item(trial, occurrence.id)  # the planner creates it again from the new series
            for moved, sessions in started:  # started but not answered: to its new time, in the new series
                store.delete_blocks(trial, sessions)
                store.put_item(trial, moved)
            # Dates from the split on that stay as they are (started, answered, or deleted with history)
            # belong to the new series too, so it doesn't create those dates a second time.
            handled = {o.id for o in moving} | {moved.id for moved, _ in started}
            for item in store.list_items(trial, include_archived=True):
                day = item.occurrence_date
                if item.series_id == series_id and item.id not in handled and day is not None and day >= split:
                    store.put_item(trial, replace(item, series_id=later.id))

        title = repr(later.title)
        return _change_everywhere(
            conn, settings, change, week, title, propose=f"Change {later.title} from {split:%a %b} {split.day}" if request.propose else None
        )


NOT_SKIPPED = "Only a skipped date can be brought back here. To skip a date, delete it from its week."


def _kept_skips(old: Series, requested: list[date] | None, today: date) -> list[date]:
    """The series' skipped dates after an edit: past ones stay, and of those from today on, the ones requested.

    A date left out of `requested` comes back (the planner creates its occurrence again).
    Raises Invalid for a requested date that wasn't skipped.
    """
    if requested is None:
        return old.skipped_dates
    if set(requested) - set(old.skipped_dates):
        raise Invalid(NOT_SKIPPED)
    return sorted({d for d in old.skipped_dates if d < today} | set(requested))


@app.delete("/api/series/{series_id}")
def delete_series(series_id: UUID, week: date, propose: bool = False) -> WeekOut:
    """End a series: occurrences that haven't started are deleted, and past and started ones stay
    (completion history). A series with nothing left is deleted whole."""
    with database() as (conn, settings):
        series = store.get_series(conn, series_id)
        if series is None:
            raise HTTPException(status_code=404, detail=SERIES_GONE)
        _no_proposal_waiting(conn)
        moment = now()
        gone = {o.id for o in _not_started(conn, settings, series_id, moment)}
        weeks = weeks_of_blocks([b for b in store.list_blocks(conn) if b.item_id in gone], settings.timezone)

        def change(target: Connection) -> None:
            for item_id in gone:
                store.delete_item(target, item_id)
            left = [i.occurrence_date for i in store.list_items(target) if i.series_id == series_id and i.occurrence_date]
            if left:
                store.put_series(target, replace(series, end_date=max(left)))
            else:
                store.delete_series(target, series_id)

        if propose and weeks:
            _change_and_plan(
                conn, settings, change, weeks[0], weeks[-1], moment, log_name=f"ending {series.title!r}",
                timed_out=SERIES_TIMED_OUT, broke=items_would_not_fit, propose=f"Stop repeating {series.title}",
            )
            return _view(conn, settings, week, moment)
        change(conn)
        try:
            if weeks:
                plan_weeks(conn, settings, weeks[0], weeks[-1], moment)
        except PlannerTimeout as error:
            log.warning("re-planning after ending series %s: %s", series_id, error)
        log.info("ended %r", series.title)
        return _view(conn, settings, week, moment)


def _started_to_move(
    conn: Connection, settings: SolverSettings, series_id: UUID, new: Series, moment: datetime
) -> list[tuple[Item, list[UUID]]]:
    """Fixed occurrences that started but aren't answered, which a series change moves too.

    Things can change until they're answered (Nov 20), so a series change also
    moves an occurrence from today on that started with no check-in answer, as
    long as the new series still falls on its date, its new time ends after
    now, and it wasn't edited on its own. Each comes back as the item at its
    new time (same id) with its old sessions to drop. Others stay as they are.
    """
    today = moment.astimezone(ZoneInfo(settings.timezone)).date()
    waiting = {o.id for o in _not_started(conn, settings, series_id, moment)}
    blocks = store.list_blocks(conn)
    result: list[tuple[Item, list[UUID]]] = []
    for item in store.list_items(conn):
        day = item.occurrence_date
        if item.series_id != series_id or item.id in waiting or item.flex_preset is not FlexPreset.EXACT:
            continue
        if day is None or day < today or store.hand_edited(conn, item.id):
            continue
        own = [b for b in blocks if b.item_id == item.id]
        if any(b.status is not BlockStatus.PLANNED for b in own) or not occurrence_dates(new, day, day):
            continue
        moved = replace(occurrence_on(new, day), id=item.id)
        if moved.preset_params["end"] > moment:
            result.append((moved, [b.id for b in own]))
    return result


def _not_started(conn: Connection, settings: SolverSettings, series_id: UUID, moment: datetime) -> list[Item]:
    """The series' occurrences that still lie ahead: none of their sessions started and they have a day left."""
    occurrences = [i for i in store.list_items(conn) if i.series_id == series_id]
    return _not_started_items(occurrences, conn, settings, moment)


def _not_started_items(
    items: list[Item], conn: Connection, settings: SolverSettings, moment: datetime
) -> list[Item]:
    """The items (occurrences, or one being made an occurrence) none of whose sessions started, with a day left."""
    today = moment.astimezone(ZoneInfo(settings.timezone)).date()
    started = {b.item_id for b in store.list_blocks(conn) if b.start <= moment or b.status is not BlockStatus.PLANNED}

    def last_day(item: Item) -> date:
        if item.occurrence_date is not None:
            return occurrence_last_day(item)
        day = _item_date(item, settings)
        return day + timedelta(days=6) if item.flex_preset is FlexPreset.DAYS else day

    return [
        i
        for i in items
        if i.id not in started
        and last_day(i) >= today
        and not (i.flex_preset is FlexPreset.EXACT and i.preset_params["start"] <= moment)
    ]


def _skip_occurrence(conn: Connection, item_id: UUID) -> None:
    """Before deleting an occurrence, add its date to its series' skipped dates, so the planner doesn't create it again."""
    item = store.get_item(conn, item_id)
    if item is None or item.series_id is None or item.occurrence_date is None:
        return
    series = store.get_series(conn, item.series_id)
    if series is not None:
        store.put_series(conn, replace(series, skipped_dates=sorted({*series.skipped_dates, item.occurrence_date})))


def to_series(request: SeriesIn, settings: SolverSettings, moment: datetime, check_past: bool = True) -> Series:
    """Turn the dialog's fields into a Series. Raises Invalid with a message for the dialog.

    The template's lengths and checks come from to_item on the first
    occurrence, so a series is refused for the same reasons as a one-off item.
    """
    title = request.title.strip()
    if not title:
        raise Invalid("Give the item a title.")
    if request.interval < 1:
        raise Invalid("Repeat every 1 or more.")
    per_week = request.preset in ("days", "every_day")
    start = request.start_date
    if per_week:
        if request.freq != "weekly":
            raise Invalid("An item on chosen days repeats every week, not every day.")
        start = monday(start)
        rule = Rule("weekly", request.interval, [0])  # one occurrence a week, dated its Monday
    elif request.freq == "weekly":
        weekdays = sorted(set(request.repeat_weekdays))
        if not weekdays or any(d not in range(7) for d in weekdays):
            raise Invalid("Pick at least one day to repeat on.")
        rule = Rule("weekly", request.interval, weekdays)
    else:
        rule = Rule("daily", request.interval)

    today = moment.astimezone(ZoneInfo(settings.timezone)).date()
    if check_past and start < (monday(today) if per_week else today):
        raise Invalid("A repeating item can't start in the past.")
    if request.end_date is not None and request.end_date < start:
        raise Invalid("The end date is before the start date.")

    # The first occurrence, checked like a one-off item. A rule repeats within interval weeks.
    probe = Series(title, rule, settings.timezone, start, ItemTemplate(FlexPreset.DAY), request.end_date)
    horizon = start + timedelta(weeks=request.interval + 1)
    first = next(iter(occurrence_dates(probe, start, min(horizon, request.end_date or horizon))), None)
    if first is None:
        raise Invalid("No day between the start and end dates matches how it repeats.")
    sample = request.model_copy(update={"day": first, "deadline_date": first, "week_start": monday(first)})
    item = to_item(sample, settings, moment, check_past=False)

    params: dict[str, Any] = {}
    if request.preset in ("exact", "day_range"):
        params = {"start_time": request.start_time, "end_time": request.end_time}
    elif per_week:
        params = {k: v for k, v in item.preset_params.items() if k != "week"}
    template = ItemTemplate(
        flex_preset=item.flex_preset,
        preset_params=params,
        estimate_min=item.estimate_min,
        deadline_time=request.deadline_time if item.flex_preset is FlexPreset.BEFORE_DEADLINE else None,
        max_chunk_min=item.max_chunk_min,
        one_block_per_day=item.one_block_per_day,
        keep_length=item.keep_length,
        checkable=item.checkable,
        on_miss=item.on_miss,
    )
    return Series(title, rule, settings.timezone, start, template, request.end_date)


def from_series(series: Series, source: str | None) -> SeriesFormOut:
    """The series in the dialog's terms: the inverse of to_series."""
    t = series.template
    params = t.preset_params
    fields: dict[str, Any] = {
        "id": series.id,
        "source": source,
        "title": series.title,
        "preset": t.flex_preset.value,
        "start_time": params.get("start_time"),
        "end_time": params.get("end_time"),
        "deadline_time": t.deadline_time,
        "estimate_min": t.estimate_min,
        "max_chunk_min": t.max_chunk_min,
        "one_block_per_day": t.one_block_per_day,
        "keep_length": t.keep_length,
        "checkable": t.checkable,
        "on_miss": t.on_miss.value,
        "freq": series.rule.freq,
        "interval": series.rule.interval,
        "repeat_weekdays": series.rule.weekdays,
        "start_date": series.start_date,
        "end_date": series.end_date,
    }
    if t.flex_preset is FlexPreset.DAYS:
        fields |= {"weekdays": list(params["weekdays"]), "repeat_weekdays": []}
        if (session := every_day_session(params)) is not None:
            fields |= {"preset": "every_day", "session_min": session, "estimate_min": None, "max_chunk_min": None}
            fields["one_block_per_day"] = False  # every-day items set it themselves
    return SeriesFormOut(**fields)


def repeat_out(series: Series) -> RepeatOut:
    per_week = series.template.flex_preset is FlexPreset.DAYS
    return RepeatOut(
        id=series.id,
        freq=series.rule.freq,
        interval=series.rule.interval,
        weekdays=[] if per_week else series.rule.weekdays,
        per_week=per_week,
        end_date=series.end_date,
    )


# Projects (Milestone 10)


class SubtaskIn(BaseModel):
    """A subtask as the project dialog collects it. Its deadline is the project's unless one is given (it can only be earlier).

    With `min_chunk_min` it is split into sessions the planner picks, each from min_chunk_min to
    max_chunk_min long (both needed). With only max_chunk_min, it is split evenly into the fewest
    sessions of at most that length; with neither, it is one session.
    """

    title: str
    estimate_min: int | None = None
    max_chunk_min: int | None = None
    min_chunk_min: int | None = None
    deadline_date: date | None = None
    deadline_time: time | None = None


class ProjectIn(BaseModel):
    """A new project: a title, a deadline in my timezone, whether its subtasks run in order, and its subtasks."""

    title: str
    deadline_date: date | None = None
    deadline_time: time | None = None
    in_order: bool = False
    subtasks: list[SubtaskIn] = []
    propose: bool = False  # see ItemIn


class SubtaskEditIn(SubtaskIn):
    """A subtask in a project edit: an existing one by `id`, or a new one without."""

    id: UUID | None = None


class ProjectEditIn(BaseModel):
    """A changed project, as one change (one new plan to accept).

    `subtasks`, when given, is the whole list in its new order: existing subtasks by id (changed
    as given), new ones without an id, and any left out are deleted (archived with history).
    Otherwise `order` can list the subtask ids in a new order; left out, the order stays.
    """

    title: str
    deadline_date: date | None = None
    deadline_time: time | None = None
    in_order: bool = False
    order: list[UUID] | None = None
    subtasks: list[SubtaskEditIn] | None = None
    propose: bool = False


class NewSubtaskIn(SubtaskIn):
    propose: bool = False


class SubtaskOut(BaseModel):
    id: UUID
    title: str
    estimate_min: int  # the work it has in all, as of now
    done_min: int  # minutes done so far
    done: bool  # all of its work is done
    deadline: datetime
    own_deadline: bool  # due before the project is
    deadline_date: date  # its deadline, local, for the dialog's Due field (shown only when own_deadline)
    deadline_time: time
    max_chunk_min: int | None = None  # its longest session as stored (not rounded to the slot grid)
    min_chunk_min: int | None = None  # its shortest session; set means splittable
    next_start: datetime | None = None  # its next session that hasn't ended
    next_end: datetime | None = None
    locked: bool = False  # that session was placed by hand
    left_over: str | None = None  # "1h won't fit before Fri 5pm" when some of its work has no session
    check_in_start: datetime | None = None  # its earliest ended session still waiting for a check-in
    # The session a click on its row opens the check-in for: that one, else its latest session counted as
    # unanswered (to answer late). With the local Monday of its week, as in a notification's link.
    check_in_block_id: UUID | None = None
    check_in_week: date | None = None
    completed_at: datetime | None = None  # marked done as a whole, for "Done Thu, Dec 10" (Part B)
    logged_min: int = 0  # time from Log time, part of done_min
    skipped_min: int = 0  # missed time answered with Skip, never placed again (0 once done)


class ProjectOut(BaseModel):
    id: UUID
    title: str
    deadline: datetime
    deadline_date: date  # local, for the dialog
    deadline_time: time
    in_order: bool
    subtasks: list[SubtaskOut]
    done_count: int  # subtasks done
    done_min: int  # minutes done across its subtasks, each counted up to its estimate (all of it once done)
    total_min: int  # minutes of work across its subtasks
    at_risk: bool  # some of its work didn't fit before it's due, or was skipped and isn't placed


PROJECT_GONE = "That project no longer exists."
NOT_A_PROJECT_ITEM = "That's a project. Change it on its page in Projects."
PROJECT_DOES_NOT_FIT = (
    "Not all of it fits before it's due: there isn't enough free time in your work frames. "
    "Try a later deadline or smaller estimates."
)


@app.get("/api/projects")
def list_projects() -> list[ProjectOut]:
    """Every project, soonest deadline first, with its subtasks and progress."""
    with database() as (conn, settings), _viewing(conn):
        moment = now()
        _plan_this_week(conn, settings, moment)
        projects = [_project_out(conn, settings, p, moment) for p in store.list_projects(conn)]
        return sorted(projects, key=lambda p: (p.deadline, p.title))


@app.get("/api/projects/{project_id}")
def get_project(project_id: UUID) -> ProjectOut:
    with database() as (conn, settings), _viewing(conn):
        moment = now()
        project = _project_or_404(conn, project_id)
        _plan_this_week(conn, settings, moment)
        return _project_out(conn, settings, project, moment)


@app.post("/api/projects", status_code=201)
def add_project(request: ProjectIn, week: date) -> WeekOut:
    """Add a project and its subtasks, re-plan the weeks they reach and return the viewed `week`.

    Like adding an item, it's all or nothing: 422 if its work doesn't fit before it's due
    (with `propose`, the new plan lists what didn't fit instead).
    """
    with database() as (conn, settings):
        moment = now()
        _no_proposal_waiting(conn)
        try:
            deadline = _project_deadline(request, settings, moment)
            project = projects.project_item(_project_title(request.title), deadline, request.in_order)
            subtasks = [_subtask(s, project, settings, moment) for s in request.subtasks]
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        subtasks = projects.chained(project, subtasks)
        project = projects.with_order(project, subtasks)

        def change(target: Connection) -> None:
            store.put_item(target, project)
            for subtask in subtasks:
                store.put_item(target, subtask)

        _change_project_and_plan(
            conn, settings, change, subtasks, [], moment, f"Add {project.title}" if request.propose else None, ADD_TIMED_OUT
        )
        log.info("added project %r with %d subtasks", project.title, len(subtasks))
        return _view(conn, settings, week, moment)


@app.put("/api/projects/{project_id}")
def update_project(project_id: UUID, request: ProjectEditIn, week: date) -> WeekOut:
    """Change a project's title, deadline, order or whether it runs in order, and re-plan its subtasks.

    A subtask due when the project was moves with the deadline; one with an earlier deadline of its own
    keeps it, unless the project's new deadline is earlier still.
    """
    with database() as (conn, settings):
        old = _project_or_404(conn, project_id)
        _no_proposal_waiting(conn)
        moment = now()
        try:
            deadline = _project_deadline(request, settings, moment, check_past=False)
            if deadline != old.deadline and deadline <= moment:
                raise Invalid("That deadline has already passed.")
            title = _project_title(request.title)
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        current = projects.ordered(old, store.list_subtasks(conn, project_id))
        if request.order is not None:
            if sorted(request.order) != sorted(s.id for s in current):
                raise HTTPException(status_code=422, detail="The order has to list each of the project's subtasks once.")
            by_id = {s.id: s for s in current}
            current = [by_id[i] for i in request.order]
        params = old.preset_params | {"in_order": request.in_order}
        project = replace(old, title=title, deadline=deadline, preset_params=params)
        moved = [replace(s, deadline=projects.moved_deadline(s, old.deadline, deadline)) for s in current]
        removed: list[Item] = []
        if request.subtasks is not None:
            moved, removed = _edited_subtasks(request.subtasks, moved, project, settings, moment)
        subtasks = projects.chained(project, moved, {s.id for s in removed})
        project = projects.with_order(project, subtasks)
        all_blocks = store.list_blocks(conn)
        history = _with_history(all_blocks)
        # A subtask's lower estimate cuts back its locked sessions that now cover more (see trim_locked).
        shortened: list[Block] = []
        trimmed: list[UUID] = []
        for subtask in subtasks:
            cut, gone = trim_locked(subtask, all_blocks, moment, settings.slot_min)
            shortened += cut
            trimmed += gone

        def change(target: Connection) -> None:
            store.put_item(target, project)
            for gone in removed:
                if gone.id in history:
                    store.archive_item(target, gone.id, moment)
                else:
                    store.delete_item(target, gone.id)
            for subtask in subtasks:
                store.put_item(target, subtask)
            store.delete_blocks(target, trimmed)
            store.put_blocks(target, shortened)

        _change_project_and_plan(
            conn, settings, change, subtasks, current, moment,
            f"Change {project.title}" if request.propose else None, EDIT_TIMED_OUT,
        )
        log.info("edited project %r", project.title)
        return _view(conn, settings, week, moment)


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: UUID, week: date, propose: bool = False) -> WeekOut:
    """Delete a project and its subtasks. With check-in history, they are archived instead (like an item)."""
    with database() as (conn, settings):
        project = _project_or_404(conn, project_id)
        _no_proposal_waiting(conn)
        moment = now()
        subtask_ids = {s.id for s in store.list_subtasks(conn, project_id)}
        blocks = store.list_blocks(conn)
        weeks = weeks_of_blocks([b for b in blocks if b.item_id in subtask_ids], settings.timezone)
        history = bool(subtask_ids & _with_history(blocks))

        def change(target: Connection) -> None:
            if history:
                store.archive_item(target, project_id, moment)
            else:
                store.delete_item(target, project_id)  # its subtasks and their blocks go with it

        if propose and weeks:
            _change_and_plan(
                conn, settings, change, weeks[0], weeks[-1], moment, log_name=f"deleting {project.title!r}",
                timed_out=CHANGE_TIMED_OUT, broke=items_would_not_fit, propose=f"Delete {project.title}",
            )
            return _view(conn, settings, week, moment)
        change(conn)
        try:
            if weeks:
                plan_weeks(conn, settings, weeks[0], weeks[-1], moment)
        except PlannerTimeout as error:
            log.warning("re-planning after deleting project %s: %s", project_id, error)
        return _view(conn, settings, week, moment)


@app.post("/api/projects/{project_id}/subtasks", status_code=201)
def add_subtask(project_id: UUID, request: NewSubtaskIn, week: date) -> WeekOut:
    """Add a subtask at the end of the project and plan it. Change or delete one through /api/items."""
    with database() as (conn, settings):
        project = _project_or_404(conn, project_id)
        _no_proposal_waiting(conn)
        moment = now()
        try:
            subtask = _subtask(request, project, settings, moment)
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        def change(target: Connection) -> None:
            store.put_item(target, subtask)
            projects.tidy(target, project_id)

        _change_project_and_plan(
            conn, settings, change, [subtask], [], moment, f"Add {subtask.title}" if request.propose else None, ADD_TIMED_OUT
        )
        log.info("added subtask %r to %r", subtask.title, project.title)
        return _view(conn, settings, week, moment)


def _edited_subtasks(
    listed: list[SubtaskEditIn], current: list[Item], project: Item, settings: SolverSettings, moment: datetime
) -> tuple[list[Item], list[Item]]:
    """The subtasks as listed (existing ones changed, new ones added), and the current ones left out.

    `current` already has the project's new deadline applied. An existing subtask given no deadline keeps
    the one it has; any given deadline must lie ahead. Raises HTTPException (422) with a sentence.
    """
    by_id = {s.id: s for s in current}
    ids = [s.id for s in listed if s.id is not None]
    if len(set(ids)) != len(ids) or any(i not in by_id for i in ids):
        raise HTTPException(status_code=422, detail="Each subtask can be listed once, and only this project's.")
    result = []
    for request in listed:
        try:
            built = _subtask(request, project, settings, moment)
        except Invalid as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if request.id is None:
            result.append(built)
            continue
        old = by_id[request.id]
        own = request.deadline_date is not None or request.deadline_time is not None
        result.append(
            replace(
                old,
                title=built.title,
                estimate_min=built.estimate_min,
                max_chunk_min=built.max_chunk_min,
                min_chunk_min=built.min_chunk_min,
                deadline=built.deadline if own else old.deadline,
            )
        )
    return result, [s for s in current if s.id not in set(ids)]


def _project_or_404(conn: Connection, project_id: UUID) -> Item:
    project = store.get_item(conn, project_id)
    if project is None or project.flex_preset is not FlexPreset.PROJECT or store.is_archived(conn, project_id):
        raise HTTPException(status_code=404, detail=PROJECT_GONE)
    return project


def _project_title(title: str) -> str:
    if not title.strip():
        raise Invalid("Give the project a title.")
    return title.strip()


def _project_deadline(request: ProjectIn | ProjectEditIn, settings: SolverSettings, moment: datetime, check_past: bool = True) -> datetime:
    day = _need(request.deadline_date, "Pick a due date.")
    clock = _need(request.deadline_time, "Pick a due time.")
    deadline = datetime.combine(day, clock, tzinfo=ZoneInfo(settings.timezone)).astimezone(UTC)
    if check_past and deadline <= moment:
        raise Invalid("That deadline has already passed.")
    return deadline


def _subtask(request: SubtaskIn, project: Item, settings: SolverSettings, moment: datetime) -> Item:
    """A subtask through the same checks as a "before a deadline" item. Raises Invalid with a message for the dialog."""
    assert project.deadline is not None
    due = project.deadline.astimezone(ZoneInfo(settings.timezone))
    own = request.deadline_date is not None or request.deadline_time is not None
    form = ItemIn(
        week_start=monday(due.date()),
        title=request.title,
        preset="before_deadline",
        deadline_date=request.deadline_date or due.date(),
        deadline_time=request.deadline_time or due.time(),
        estimate_min=request.estimate_min,
        max_chunk_min=request.max_chunk_min,
    )
    item = to_item(form, settings, moment)
    if own and item.deadline is not None and item.deadline > project.deadline:
        raise Invalid("A subtask can't be due after its project.")
    shortest = request.min_chunk_min
    if shortest is not None:
        if item.max_chunk_min is None:
            raise Invalid("Pick a longest session.")
        if shortest <= 0:
            raise Invalid("Pick a shortest session.")
        if shortest > item.max_chunk_min:
            raise Invalid("The shortest session can't be longer than the longest.")
    return projects.subtask_item(
        project, item.title, item.estimate_min or 0, item.max_chunk_min, item.deadline if own else None, shortest
    )


def _change_project_and_plan(
    conn: Connection,
    settings: SolverSettings,
    change: Callable[[Connection], None],
    subtasks: list[Item],
    before: list[Item],
    moment: datetime,
    propose: str | None,
    timed_out: str,
) -> None:
    """Apply a project change and re-plan the weeks its subtasks were and can be in, all or nothing.

    Refused (422) if a subtask's work doesn't all fit before it's due; with `propose`, the new plan
    lists it instead. With no subtask to plan, the change is saved without planning.
    """
    blocks = store.list_blocks(conn)
    open_from = open_from_moment(moment, settings.slot_min)
    ids = {s.id for s in before}
    current = [b for b in blocks if b.item_id in ids and b.status is BlockStatus.PLANNED and not b.locked and b.start >= open_from]
    weeks = weeks_of_blocks(current, settings.timezone)
    for subtask in subtasks:
        if weeks_touched(subtask, settings.timezone, moment):
            weeks += span_for_item(subtask, settings.timezone, moment)
    if not weeks:
        change(conn)
        return

    def all_placed(trial: Connection) -> None:
        trial_blocks = store.list_blocks(trial)
        frames = store.list_work_frames(trial)
        if any(remaining_min(effective_item(s, trial_blocks, frames, settings, moment), trial_blocks) > 0 for s in subtasks):
            raise HTTPException(status_code=422, detail=PROJECT_DOES_NOT_FIT)

    _change_and_plan(
        conn, settings, change, min(weeks), max(weeks), moment, log_name=repr(propose or "project change"),
        timed_out=timed_out, broke=items_would_not_fit, check=all_placed, propose=propose,
    )


def _plan_this_week(conn: Connection, settings: SolverSettings, moment: datetime) -> None:
    """Plan this week (and the deadline weeks it reaches) if it isn't yet, so left-over work is known."""
    try:
        _ensure_planned(conn, settings, local_monday(moment, settings.timezone), moment)
    except PlannerTimeout as error:
        log.warning("planning this week for projects: %s", error)


def _project_out(conn: Connection, settings: SolverSettings, project: Item, moment: datetime) -> ProjectOut:
    assert project.deadline is not None
    blocks = store.list_blocks(conn)
    frames = store.list_work_frames(conn)
    subtasks = projects.ordered(project, store.list_subtasks(conn, project.id))
    first = local_monday(moment, settings.timezone)
    last = max(first, due_week(replace(project, flex_preset=FlexPreset.BEFORE_DEADLINE), settings.timezone) or first)
    left = left_over_min(conn, settings, first, last, moment)
    out = []
    for subtask in subtasks:
        # Its whole estimate as typed, rounded to the slot grid like the planner's (done work included). Read as
        # if not completed: the planner shrinks a completed one to what its sessions covered, which would
        # shrink a subtask marked done early (or grow one logged past its estimate) on the page.
        estimate = effective_item(replace(subtask, completed_at=None), blocks, frames, settings, moment).estimate_min or 0
        progress = projects.subtask_progress(subtask, estimate, blocks, moment)
        nxt = progress.next_block
        missing = left.get(subtask.id)
        subtask_due = (subtask.deadline or project.deadline).astimezone(ZoneInfo(settings.timezone))
        out.append(
            SubtaskOut(
                id=subtask.id,
                title=subtask.title,
                estimate_min=estimate,
                done_min=progress.done_min,
                done=progress.done,
                deadline=subtask.deadline or project.deadline,
                own_deadline=subtask.deadline is not None and subtask.deadline < project.deadline,
                deadline_date=subtask_due.date(),
                deadline_time=subtask_due.time(),
                max_chunk_min=subtask.max_chunk_min,
                min_chunk_min=subtask.min_chunk_min,
                next_start=nxt.start if nxt else None,
                next_end=nxt.end if nxt else None,
                locked=bool(nxt and nxt.locked),
                left_over=left_over_message(missing[0], missing[1], settings.timezone) if missing else None,
                check_in_start=progress.check_in_block.start if progress.check_in_block else None,
                check_in_block_id=progress.answerable_block.id if progress.answerable_block else None,
                check_in_week=(
                    local_monday(progress.answerable_block.start, settings.timezone) if progress.answerable_block else None
                ),
                completed_at=subtask.completed_at,
                logged_min=sum(b.actual_min or 0 for b in blocks if b.item_id == subtask.id and b.logged),
                skipped_min=progress.skipped_min,
            )
        )
    due = project.deadline.astimezone(ZoneInfo(settings.timezone))
    return ProjectOut(
        id=project.id,
        title=project.title,
        deadline=project.deadline,
        deadline_date=due.date(),
        deadline_time=due.time(),
        in_order=projects.in_order(project),
        subtasks=out,
        done_count=sum(s.done for s in out),
        # Each subtask counts up to its estimate: a done one counts all of it (even marked done early),
        # and time logged past it doesn't fill the bar for the others.
        done_min=sum(s.estimate_min if s.done else min(s.done_min, s.estimate_min) for s in out),
        total_min=sum(s.estimate_min for s in out),
        at_risk=any(s.left_over or s.skipped_min for s in out),
    )


# Work frames


class FrameIn(BaseModel):
    """A work frame as the Frame dialog collects it: local times in my timezone.

    An end before the start crosses midnight; each weekday is the day the frame starts on.
    """

    name: str
    weekdays: list[int]
    start_time: time
    end_time: time
    propose: bool = False  # see ItemIn


class FrameOut(FrameIn):
    id: UUID


FRAME_GONE = "That work frame no longer exists."
CHANGE_TIMED_OUT = "The planner ran out of time before finishing, so nothing was changed. Try again."


def items_would_not_fit(titles: list[str]) -> str:
    named = ", ".join(titles[:-1]) + f" and {titles[-1]}" if len(titles) > 1 else titles[0]
    return f"Nothing changed: {named} wouldn't fit any more. Loosen the change, or make room first."


@app.get("/api/frames")
def list_frames() -> list[FrameOut]:
    """Every work frame, by first weekday and then start time."""
    with database() as (conn, _settings):
        frames = sorted(store.list_work_frames(conn), key=lambda f: (min(f.weekdays, default=7), f.start_time))
        return [FrameOut(id=f.id, name=f.name, weekdays=sorted(f.weekdays), start_time=f.start_time, end_time=f.end_time) for f in frames]


@app.post("/api/frames", status_code=201)
def add_frame(request: FrameIn, week: date) -> WeekOut:
    """Add a work frame, re-plan every planned week from this one on, and return the viewed `week`."""
    with database() as (conn, settings):
        frame = _to_frame(request, settings)
        return _change_everywhere(
            conn, settings, lambda trial: store.put_work_frame(trial, frame), week, f"frame {frame.name!r}",
            propose=f"Add work frame {frame.name}" if request.propose else None,
        )


@app.put("/api/frames/{frame_id}")
def update_frame(frame_id: UUID, request: FrameIn, week: date) -> WeekOut:
    """Change a work frame, re-plan, and return the viewed `week`. 422 and no change if a week would stop fitting."""
    with database() as (conn, settings):
        if frame_id not in {f.id for f in store.list_work_frames(conn)}:
            raise HTTPException(status_code=404, detail=FRAME_GONE)
        frame = replace(_to_frame(request, settings), id=frame_id)
        return _change_everywhere(
            conn, settings, lambda trial: store.put_work_frame(trial, frame), week, f"frame {frame.name!r}",
            propose=f"Change work frame {frame.name}" if request.propose else None,
        )


@app.delete("/api/frames/{frame_id}")
def delete_frame(frame_id: UUID, week: date, propose: bool = False) -> WeekOut:
    """Delete a work frame, re-plan, and return the viewed `week`. 422 and no change if a week would stop fitting."""
    with database() as (conn, settings):
        if frame_id not in {f.id for f in store.list_work_frames(conn)}:
            raise HTTPException(status_code=404, detail=FRAME_GONE)
        name = next(f.name for f in store.list_work_frames(conn) if f.id == frame_id)
        return _change_everywhere(
            conn, settings, lambda trial: store.delete_work_frame(trial, frame_id), week, f"frame {frame_id}",
            propose=f"Delete work frame {name}" if propose else None,
        )


def _to_frame(request: FrameIn, settings: SolverSettings) -> WorkFrame:
    """The dialog's fields as a WorkFrame in my timezone, or a 422 with the dialog's message."""
    name = request.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Give it a name, like Weekdays.")
    if not request.weekdays or any(day not in range(7) for day in request.weekdays):
        raise HTTPException(status_code=422, detail="Pick at least one day.")
    if request.start_time == request.end_time:
        raise HTTPException(status_code=422, detail="Start and end can't be the same time.")
    return WorkFrame(name, sorted(set(request.weekdays)), request.start_time, request.end_time, settings.timezone)


# Rules (constraints)

RuleKind = Literal["daily_limit", "time_preference", "rest_between"]
KIND_NAMES = {"daily_limit": "daily limit", "time_preference": "time preference", "rest_between": "rest days"}
MAX_RANGES = 6


class RangeIn(BaseModel):
    """Local times of day on some weekdays (0 = Monday). An end before the start crosses midnight."""

    weekdays: list[int]
    start_time: time
    end_time: time


class RuleIn(BaseModel):
    """A rule as the Rule dialog collects it. Only the fields of its kind are used.

    `every_item` covers every item; otherwise `item_ids` and `series_ids` name
    what it covers, and at least one is needed. A daily limit counts the whole
    day, so it has no targets.
    """

    kind: RuleKind
    max_min: int | None = None  # daily_limit
    weekdays: list[int] | None = None  # daily_limit
    mode: Literal["prefer", "avoid"] = "prefer"  # time_preference
    ranges: list[RangeIn] | None = None  # time_preference
    min_gap_days: int | None = None  # rest_between
    every_item: bool = False
    item_ids: list[UUID] = []
    series_ids: list[UUID] = []
    propose: bool = False  # see ItemIn


class TargetOut(BaseModel):
    id: UUID
    kind: Literal["item", "series"]
    title: str
    week_start: date | None = None  # a one-off item's week; None for a series


class RuleOut(BaseModel):
    """A stored rule in the dialog's terms. `source` is the week file it came from, or None."""

    id: UUID
    kind: RuleKind
    source: str | None
    max_min: int | None = None
    weekdays: list[int] | None = None
    mode: Literal["prefer", "avoid"] | None = None
    ranges: list[RangeIn] | None = None
    min_gap_days: int | None = None
    every_item: bool = False
    targets: list[TargetOut] = []


RULE_GONE = "That rule no longer exists."
KIND_FIXED = "A rule's kind can't change. Delete it and add another."
PICK_TARGETS = "Pick at least one item, or choose Every item."


@app.get("/api/rules")
def list_rules() -> list[RuleOut]:
    """Every rule: daily limits, then time preferences, then rest days, each in the order added."""
    with database() as (conn, settings):
        targets = _targets_by_id(store.list_items(conn), store.list_series(conn), settings, now())
        order = list(KIND_NAMES)
        rules = [c for c in store.list_constraints(conn) if c.kind in KIND_NAMES]
        rules.sort(key=lambda c: order.index(c.kind))  # stable: the order added within a kind
        return [_rule_out(c, store.constraint_source(conn, c.id), targets) for c in rules]


@app.get("/api/rules/targets")
def list_targets() -> list[TargetOut]:
    """What a rule can name: series first, then one-off items with work or blocks from this week on, each by title.

    Items a rule already names are always listed, so editing that rule shows them.
    """
    with database() as (conn, settings):
        moment = now()
        items = store.list_items(conn)
        targets = _targets_by_id(items, store.list_series(conn), settings, moment)
        this_week = local_monday(moment, settings.timezone)
        named = {i for c in store.list_constraints(conn) for i in c.params.get("item_ids", [])}
        named_series = {i for c in store.list_constraints(conn) for i in c.params.get("series_ids", [])}
        today = moment.astimezone(ZoneInfo(settings.timezone)).date()
        ended = {s.id for s in store.list_series(conn) if s.end_date is not None and s.end_date < today}
        ends: dict[UUID, datetime] = {}
        for b in store.list_blocks(conn):
            ends[b.item_id] = max(ends.get(b.item_id, b.end), b.end)
        week_start = week_horizon(this_week, settings.timezone).start
        current = {
            i.id
            for i in items
            if i.series_id is None
            and (
                i.id in named
                or any(w >= this_week for w in weeks_touched(i, settings.timezone, moment))
                or ends.get(i.id, week_start) > week_start
            )
        }
        series = sorted(
            (t for t in targets.values() if t.kind == "series" and (t.id not in ended or t.id in named_series)),
            key=lambda t: t.title.lower(),
        )
        one_offs = sorted((targets[i] for i in current), key=lambda t: t.title.lower())
        return series + one_offs


@app.post("/api/rules", status_code=201)
def add_rule(request: RuleIn, week: date) -> WeekOut:
    """Add a rule, re-plan every planned week from this one on, and return the viewed `week`."""
    with database() as (conn, settings):
        rule = _to_rule(conn, request, settings)

        def change(trial: Connection) -> None:
            store.put_constraint(trial, rule)
            _free_covered(trial, [rule], settings)

        return _change_everywhere(
            conn, settings, change, week, f"rule {rule.kind}", propose="Add a rule" if request.propose else None
        )


@app.put("/api/rules/{rule_id}")
def update_rule(rule_id: UUID, request: RuleIn, week: date) -> WeekOut:
    """Change a rule, keeping its kind, weight and source; re-plan and return the viewed `week`."""
    with database() as (conn, settings):
        old = next((c for c in store.list_constraints(conn) if c.id == rule_id), None)
        if old is None:
            raise HTTPException(status_code=404, detail=RULE_GONE)
        if old.kind != request.kind:
            raise HTTPException(status_code=422, detail=KIND_FIXED)
        rule = replace(_to_rule(conn, request, settings), id=old.id, weight=old.weight)

        def change(trial: Connection) -> None:
            store.put_constraint(trial, rule)
            _free_covered(trial, [old, rule], settings)

        return _change_everywhere(
            conn, settings, change, week, f"rule {rule.kind}", propose="Change a rule" if request.propose else None
        )


@app.delete("/api/rules/{rule_id}")
def delete_rule(rule_id: UUID, week: date, propose: bool = False) -> WeekOut:
    """Delete a rule, re-plan, and return the viewed `week`."""
    with database() as (conn, settings):
        old = next((c for c in store.list_constraints(conn) if c.id == rule_id), None)
        if old is None:
            raise HTTPException(status_code=404, detail=RULE_GONE)

        def change(trial: Connection) -> None:
            store.delete_constraint(trial, rule_id)
            _free_covered(trial, [old], settings)

        return _change_everywhere(conn, settings, change, week, f"rule {old.kind}", propose="Delete a rule" if propose else None)


def _to_rule(conn: Connection, request: RuleIn, settings: SolverSettings) -> Constraint:
    """The dialog's fields as a Constraint, stored the way week files store it, or a 422 with the dialog's message."""
    if request.kind == "daily_limit":
        if request.every_item is False and (request.item_ids or request.series_ids):
            raise HTTPException(status_code=422, detail="A daily limit counts the whole day, so it names no items.")
        return Constraint("daily_limit", {"max_min": _limit_min(request.max_min, settings), "weekdays": _days(request.weekdays)}, hard=True)

    params: dict[str, Any] = {}
    if request.kind == "time_preference":
        if not request.ranges:
            raise HTTPException(status_code=422, detail="Add at least one range of times.")
        if len(request.ranges) > MAX_RANGES:
            raise HTTPException(status_code=422, detail=f"Use at most {MAX_RANGES} ranges.")
        ranges = []
        for r in request.ranges:
            if r.start_time == r.end_time:
                raise HTTPException(status_code=422, detail="Start and end can't be the same time.")
            ranges.append({"weekdays": _days(r.weekdays), "start_time": r.start_time, "end_time": r.end_time})
        params = {"mode": request.mode, "ranges": ranges}
    else:
        gap = request.min_gap_days
        if gap is None or not 1 <= gap <= 6:
            raise HTTPException(status_code=422, detail="Use a whole number of days from 1 to 6.")
        params = {"min_gap_days": gap}

    if not request.every_item:
        if not request.item_ids and not request.series_ids:
            raise HTTPException(status_code=422, detail=PICK_TARGETS)
        items = store.list_items(conn)
        series_ids = {i.series_id for i in items} | {s.id for s in store.list_series(conn)}
        if set(request.item_ids) - {i.id for i in items} or set(request.series_ids) - series_ids:
            raise HTTPException(status_code=422, detail="One of the picked items no longer exists. Pick again.")
        if request.item_ids:
            params["item_ids"] = list(dict.fromkeys(request.item_ids))
        if request.series_ids:
            params["series_ids"] = list(dict.fromkeys(request.series_ids))
    return Constraint(request.kind, params)


def _free_covered(conn: Connection, rules: list[Constraint], settings: SolverSettings) -> None:
    """Drop the planned sessions ahead of the items soft rules cover, so they are placed again under the change.

    Stability is the top score tier, so without this a new wish would never
    move work that is already planned. Hard rules (daily limits) leave the
    plan alone: they move only what they must, like a work frame. Done,
    started and locked sessions stay.
    """
    soft = [r for r in rules if r.kind in ("time_preference", "rest_between")]
    if not soft:
        return
    items = store.list_items(conn)
    covered: set[UUID] = set()
    for rule in soft:
        item_ids, series_ids = set(rule.params.get("item_ids", [])), set(rule.params.get("series_ids", []))
        every = not item_ids and not series_ids
        covered |= {i.id for i in items if every or i.id in item_ids or (i.series_id is not None and i.series_id in series_ids)}
    open_from = open_from_moment(now(), settings.slot_min)
    store.delete_blocks(
        conn,
        [
            b.id
            for b in store.list_blocks(conn)
            if b.item_id in covered and b.status is BlockStatus.PLANNED and not b.locked and b.start >= open_from
        ],
    )


def _days(weekdays: list[int] | None) -> list[int]:
    if not weekdays or any(day not in range(7) for day in weekdays):
        raise HTTPException(status_code=422, detail="Pick at least one day.")
    return sorted(set(weekdays))


def _limit_min(max_min: int | None, settings: SolverSettings) -> int:
    """A daily limit's minutes, rounded down to the slot grid like the dialog's "Planned as"."""
    if max_min is None or max_min <= 0:
        raise HTTPException(status_code=422, detail="Use a length longer than 0m.")
    if max_min > 24 * 60:
        raise HTTPException(status_code=422, detail="A day only has 24h.")
    return planned_down(max_min, settings.slot_min)


def _targets_by_id(
    items: list[Item], series: list[Series], settings: SolverSettings, moment: datetime
) -> dict[UUID, TargetOut]:
    """Every item and series a rule could name, by id. A series takes its latest occurrence's title."""
    targets: dict[UUID, TargetOut] = {}
    latest: dict[UUID, date] = {}
    for item in items:
        if item.series_id is not None and item.occurrence_date is not None:
            if item.occurrence_date >= latest.get(item.series_id, item.occurrence_date):
                latest[item.series_id] = item.occurrence_date
                targets[item.series_id] = TargetOut(id=item.series_id, kind="series", title=item.title)
        else:
            week = due_week(item, settings.timezone) or next(iter(weeks_touched(item, settings.timezone, moment)), None)
            targets[item.id] = TargetOut(id=item.id, kind="item", title=item.title, week_start=week)
    for one in series:  # a stored series goes by its own title, and counts before it has occurrences
        targets[one.id] = TargetOut(id=one.id, kind="series", title=one.title)
    return targets


def _rule_out(rule: Constraint, source: str | None, targets: dict[UUID, TargetOut]) -> RuleOut:
    """A stored rule in the dialog's terms. A single top-level range (week files allow it) becomes `ranges`."""
    params = rule.params
    ids = [*params.get("item_ids", []), *params.get("series_ids", [])]
    out = RuleOut(
        id=rule.id,
        kind=rule.kind,  # type: ignore[arg-type]
        source=source,
        every_item=rule.kind != "daily_limit" and not ids,
        targets=[targets[i] for i in ids if i in targets],
    )
    if rule.kind == "daily_limit":
        out.max_min = params.get("max_min")
        out.weekdays = sorted(params.get("weekdays", range(7)))
    elif rule.kind == "time_preference":
        raw = params.get("ranges") or [{k: params[k] for k in ("weekdays", "start_time", "end_time") if k in params}]
        out.mode = params.get("mode", "prefer")
        out.ranges = [RangeIn(**r) for r in raw]
    else:
        out.min_gap_days = params.get("min_gap_days", 1)
    return out


def _change_everywhere(
    conn: Connection,
    settings: SolverSettings,
    change: Callable[[Connection], None],
    week: date,
    log_name: str,
    propose: str | None = None,
) -> WeekOut:
    """Apply a change that reaches every week (a work frame or a rule), all or nothing, and return the viewed week.

    With `propose` (its summary), the change becomes the waiting proposal instead (see _change_and_plan).
    """
    moment = now()
    first, last = _weeks_from_now(conn, settings, moment)
    _change_and_plan(
        conn,
        settings,
        change,
        first,
        last,
        moment,
        log_name=log_name,
        timed_out=CHANGE_TIMED_OUT,
        broke=items_would_not_fit,
        clear_plans=True,
        propose=propose,
    )
    log.info("changed %s, re-planned %s to %s", log_name, first, last)
    return _view(conn, settings, week, moment)


def _weeks_from_now(conn: Connection, settings: SolverSettings, moment: datetime) -> tuple[date, date]:
    """This week through the last week that has a plan or planned blocks, and at least the planning span."""
    first = local_monday(moment, settings.timezone)
    open_from = open_from_moment(moment, settings.slot_min)
    ahead = [b for b in store.list_blocks(conn) if b.status is BlockStatus.PLANNED and b.start >= open_from]
    later = store.planned_weeks(conn) + weeks_of_blocks(ahead, settings.timezone)
    return first, max([first + (MAX_SPAN_WEEKS - 1) * ONE_WEEK, *later])


def _put_and_plan(
    conn: Connection,
    settings: SolverSettings,
    item: Item,
    first: date,
    last: date,
    moment: datetime,
    timed_out: str,
    accept_shortfall: bool = False,
    *,
    propose: str | None = None,
    drop: list[UUID] | None = None,
    put: list[Block] | None = None,
    hand_edited: bool = False,
) -> None:
    """Store the item (new or changed) and re-plan [first..last], or raise HTTPException and change nothing.

    Kept only if no other item ends up with more work left over and all of the item's work is placed.
    An "N times a week" item it leaves with fewer sessions needs accept_shortfall (else 409).
    With `propose` (its summary), it becomes the waiting proposal instead (see _change_and_plan).
    `drop` are blocks removed first: a fixed event's started session when its time changes, or a
    locked session trimmed away (trim_locked). `put` are blocks stored as given: trimmed sessions.
    `hand_edited` marks a series occurrence edited on its own, as part of the change, so a proposal
    holds the mark too (Accept keeps it, Discard drops it).
    """
    before = _shortfalls(conn, settings, moment)

    def all_placed(trial: Connection) -> None:
        _confirm_shortfalls(trial, settings, moment, before, accept_shortfall, {item.id})
        trial_blocks = store.list_blocks(trial)
        placed = effective_item(item, trial_blocks, store.list_work_frames(trial), settings, moment)
        if remaining_min(placed, trial_blocks) > 0:
            raise HTTPException(status_code=422, detail=DOES_NOT_FIT)

    def change(trial: Connection) -> None:
        store.delete_blocks(trial, drop or [])
        store.put_blocks(trial, put or [])
        store.put_item(trial, item)
        if hand_edited:
            store.mark_hand_edited(trial, item.id)

    _change_and_plan(
        conn,
        settings,
        change,
        first,
        last,
        moment,
        log_name=repr(item.title),
        timed_out=timed_out,
        broke=lambda _titles: DOES_NOT_FIT,
        check=all_placed,
        propose=propose,
    )


def _change_and_plan(
    conn: Connection,
    settings: SolverSettings,
    change: Callable[[Connection], None],
    first: date,
    last: date,
    moment: datetime,
    *,
    log_name: str,
    timed_out: str,
    broke: Callable[[list[str]], str],
    check: Callable[[Connection], None] | None = None,
    clear_plans: bool = False,
    propose: str | None = None,
    save_if_only: set[UUID] | None = None,
    save_if_only_items: set[UUID] | None = None,
) -> bool:
    """Apply `change` and re-plan [first..last], or raise HTTPException and change nothing.

    Returns whether the change is held as a proposal rather than saved.

    Tried inside a savepoint (store.trial) on the request's own connection,
    which `change` and `check` get as their argument. It is kept only if no
    item due in the span ends up with more work left over than before (else
    422 with `broke(titles)`) and `check`, if given, raises nothing. With
    `clear_plans`, every week's plan mark is cleared after the change, so
    weeks outside the span re-plan when next viewed.

    With `propose` (the change's summary, "Add Essay"), a snapshot of the
    user tables after the change is stored as the waiting proposal and the
    change itself is undone, and work left over is listed in it rather than
    refused (a 422 from `check` too). Other errors, like a 409 asking to
    confirm fewer sessions, still come back. 409 while another proposal
    waits. With `save_if_only` too (block ids), it is saved right away
    instead when no other block changed and no work is left over (+15 min).
    `save_if_only_items` also leaves out every block of those items (a fixed
    event's session is placed again with a new id).

    The savepoint holds row locks while the solver runs. Only the same
    user's requests could wait on them, and those already wait for the
    user's lock (see database()).
    """
    _no_proposal_waiting(conn)
    held: store.StoredProposal | None = None
    try:
        with store.trial(conn) as attempt:
            _plan_baseline(conn, settings, first, last, moment)
            before = left_over_min(conn, settings, first, last, moment)
            blocks_before = store.list_blocks(conn, include_archived=True)
            change(conn)
            if clear_plans:
                store.clear_plans(conn)
            plan_weeks(conn, settings, first, last, moment)
            after = left_over_min(conn, settings, first, last, moment)
            worse = [(item, minutes) for item_id, (item, minutes) in after.items() if minutes > before.get(item_id, (item, 0))[1]]
            if worse and propose is None:
                raise HTTPException(status_code=422, detail=broke(sorted(item.title for item, _ in worse)))
            if check is not None:
                try:
                    check(conn)
                except HTTPException as error:
                    if propose is None or error.status_code != 422:
                        raise
            quiet = (
                save_if_only is not None
                and not worse
                and not _moved_besides(blocks_before, conn, save_if_only, save_if_only_items or set())
            )
            if propose is None or quiet:
                attempt.keep()
            else:
                weeks = [first + timedelta(weeks=n) for n in range((last - first).days // 7 + 1)]
                left = sorted(worse, key=lambda pair: pair[0].title)
                held = store.StoredProposal(
                    summary=propose,
                    left_over=[(item.id, minutes) for item, minutes in left],
                    weeks=weeks,
                    blocks_before=[(b.id, b.start, b.end) for b in blocks_before],
                    snapshot=store.snapshot(conn),
                    base_version=0,  # set below, once the change is undone
                )
    except PlannerTimeout as error:
        log.warning("saving %s: %s", log_name, error)
        raise HTTPException(status_code=503, detail=timed_out) from error
    if held is None:
        return False
    held.base_version = store.data_version(conn)
    store.save_proposal(conn, held)
    log.info("proposed %s, re-planned %s to %s", propose, first, last)
    return True


def _moved_besides(before: list[Block], trial: Connection, ids: set[UUID], items: set[UUID]) -> bool:
    """Whether any block other than `ids` (or a block of `items`) is new, gone, or at other times in `trial`."""

    def spans(blocks: list[Block]) -> dict[UUID, tuple[datetime, datetime]]:
        return {b.id: (b.start, b.end) for b in blocks if b.id not in ids and b.item_id not in items}

    return spans(before) != spans(store.list_blocks(trial, include_archived=True))


def _edited(old: Item, new: Item) -> Item:
    """The changed item: the dialog's fields from `new`, everything the dialog doesn't show from `old`.

    Check-in and If missed come from `new`; the caller keeps the old ones when the request left them out.

    A deadline is the dialog's for "before a deadline". On other presets the
    dialog has no deadline field, so an imported item's deadline is kept, unless
    it came from the "before a deadline" preset being changed away.
    """
    if new.flex_preset is FlexPreset.BEFORE_DEADLINE:
        deadline = new.deadline
    else:
        deadline = None if old.flex_preset is FlexPreset.BEFORE_DEADLINE else old.deadline
    # The dialog has no shortest session: a splittable item stays splittable while it keeps a
    # longest session, its shortest capped at that.
    shortest = None
    if old.min_chunk_min is not None and new.max_chunk_min is not None:
        shortest = min(old.min_chunk_min, new.max_chunk_min)
    return replace(
        new,
        id=old.id,
        deadline=deadline,
        min_chunk_min=shortest,
        parent_id=old.parent_id,
        depends_on=old.depends_on,
        catch_up_of=old.catch_up_of,
        series_id=old.series_id,
        occurrence_date=old.occurrence_date,
    )


def _when(form: ItemIn | ItemFormOut) -> tuple[Any, ...]:
    """The fields that say when an item can go. The week only counts for items that belong to one."""
    week = form.week_start if form.preset in ("days", "every_day") else None
    weekdays = sorted(set(form.weekdays or [])) if form.preset in ("days", "every_day") else None
    return (form.preset, week, form.day, form.start_time, form.end_time, weekdays, form.deadline_date, form.deadline_time)


def _is_planned(conn: Connection, week_start: date) -> bool:
    """Whether the week has a stored plan. A week stored as "can't be planned" (before Milestone 8) re-plans."""
    return bool(store.plan_status(conn, week_start))


def _ensure_planned(conn: Connection, settings: SolverSettings, week_start: date, moment: datetime) -> None:
    """Plan the week (and the weeks its deadline items reach) if it has no stored plan."""
    if _is_planned(conn, week_start):
        return
    # Occurrences first, so a repeating deadline item due next week can stretch the span.
    create_occurrences(conn, settings, week_start, week_start + (MAX_SPAN_WEEKS - 1) * ONE_WEEK, moment)
    first, last = span_for_view(conn, settings, week_start, moment)
    began = perf_counter()
    plan_weeks(conn, settings, first, last, moment)
    log.info("%s to %s planned in %.2fs", first, last, perf_counter() - began)


def _view(conn: Connection, settings: SolverSettings, week_start: date, moment: datetime) -> WeekOut:
    """The viewed week after a change that already happened: planned if needed, else (on a timeout) as stored.

    While a proposal waits, the planning is undone after the response is built (see _viewing).
    """
    with _viewing(conn):
        try:
            _ensure_planned(conn, settings, week_start, moment)
        except PlannerTimeout as error:
            log.warning("%s: %s", week_start, error)
        out = week_out(conn, settings, week_start, moment, with_proposal=False)
    return _with_proposal(conn, settings, out, week_start, moment)


def _plan_baseline(conn: Connection, settings: SolverSettings, first: date, last: date, moment: datetime) -> None:
    """Plan the span before a change if any of its weeks has no stored plan, so left-over work can be compared."""
    weeks = [first + timedelta(weeks=n) for n in range((last - first).days // 7 + 1)]
    if not all(_is_planned(conn, week) for week in weeks):
        plan_weeks(conn, settings, first, last, moment)


def to_item(request: ItemIn, settings: SolverSettings, moment: datetime, check_past: bool = True) -> Item:
    """Turn the dialog's local fields into an Item in UTC. Raises Invalid with a message for the dialog.

    With check_past false, a time, deadline or week that has already passed is
    allowed: editing a past item without changing when it is.
    """
    zone = ZoneInfo(settings.timezone)

    def at(day: date, clock: time) -> datetime:
        return datetime.combine(day, clock, tzinfo=zone).astimezone(UTC)

    title = request.title.strip()
    if not title:
        raise Invalid("Give the item a title.")
    if request.preset == "every_day":
        return _every_day_item(request, title, _days_params(request, at, moment, check_past))
    preset = FlexPreset(request.preset)
    exact = preset is FlexPreset.EXACT
    if exact and (request.estimate_min is not None or request.max_chunk_min is not None):
        raise Invalid("An exact-time item takes its length from its start and end, so it has no estimate.")
    if not exact and (request.estimate_min is None or request.estimate_min <= 0):
        raise Invalid("Add an estimate, like 45m or 1h 30m.")
    if request.max_chunk_min is not None and request.max_chunk_min <= 0:
        raise Invalid("Use a session length like 45m or 1h 30m.")

    params: dict[str, Any] = {}
    deadline = None
    if preset in (FlexPreset.EXACT, FlexPreset.DAY, FlexPreset.DAY_RANGE):
        day = _need(request.day, "Pick a date.")
        ends = at(day + timedelta(days=1), time())  # the end of that day
        if preset is FlexPreset.DAY:
            params = {"day": day}
        else:
            start, end = _time_pair(request)
            if start is None or end is None:
                raise Invalid("Give a start and an end time.")
            ends = at(day + timedelta(days=1 if end <= start else 0), end)  # end before start: the next day
            if exact:
                params = {"start": at(day, start), "end": ends}
            else:
                params = {"day": day, "start_time": start, "end_time": end}
        if check_past and ends <= moment:
            raise Invalid("That time has already passed.")
    elif preset is FlexPreset.DAYS:
        params = _days_params(request, at, moment, check_past)
    else:
        due_day = _need(request.deadline_date, "Pick a due date.")
        deadline = at(due_day, _need(request.deadline_time, "Pick a due time."))
        if check_past and deadline <= moment:
            raise Invalid("That deadline has already passed.")

    checkable, on_miss = _check_in_fields(request, exact)
    return Item(
        title=title,
        flex_preset=preset,
        preset_params=params,
        estimate_min=request.estimate_min,
        deadline=deadline,
        max_chunk_min=request.max_chunk_min,
        one_block_per_day=request.one_block_per_day,
        keep_length=request.keep_length,
        checkable=checkable,
        on_miss=on_miss,
    )


def _check_in_fields(request: ItemIn, exact: bool) -> tuple[bool, OnMiss]:
    """Whether it asks for check-ins and what a miss does, with the defaults for its preset."""
    checkable = request.checkable if request.checkable is not None else not exact
    default = OnMiss.SKIP if exact else OnMiss.RESCHEDULE
    on_miss = OnMiss(request.on_miss) if request.on_miss is not None else default
    if exact and on_miss is OnMiss.RESCHEDULE:
        raise Invalid("An exact-time item can't move, so pick Catch up, Skip or Ask me if it's missed.")
    return checkable, on_miss


def _days_params(
    request: ItemIn, at: Callable[[date, time], datetime], moment: datetime, check_past: bool = True
) -> dict[str, Any]:
    """preset_params for an item on chosen days of the viewed week."""
    weekdays = sorted(set(request.weekdays or []))
    if not weekdays or any(d not in range(7) for d in weekdays):
        raise Invalid("Pick at least one day.")
    if request.week_start.weekday() != 0:
        raise Invalid("week_start must be a Monday.")
    params: dict[str, Any] = {"week": request.week_start, "weekdays": weekdays}
    start, end = _time_pair(request)
    if start is not None and end is not None:
        params |= {"start_time": start, "end_time": end}
    if check_past and at(request.week_start + timedelta(days=7), time()) <= moment:
        raise Invalid("That week has already passed.")
    return params


def _every_day_item(request: ItemIn, title: str, params: dict[str, Any]) -> Item:
    """One session of session_min on each chosen day. Weekdays are kept as picked; the planner
    works out which are still open and rounds the session to the slot grid (effective_item)."""
    if request.estimate_min is not None or request.max_chunk_min is not None:
        raise Invalid("An every-day item takes its length from Each day, so it has no estimate or longest session.")
    session = _need(request.session_min, "Add a length for each day, like 30m or 1h.")
    if session <= 0:
        raise Invalid("Use a length like 30m or 1h.")
    checkable, on_miss = _check_in_fields(request, exact=False)
    return Item(
        title=title,
        flex_preset=FlexPreset.DAYS,
        preset_params=params | {"every_day": True, "session_min": session},
        estimate_min=session * len(params["weekdays"]),
        max_chunk_min=session,
        one_block_per_day=True,
        keep_length=request.keep_length,
        checkable=checkable,
        on_miss=on_miss,
    )


def editable(item: Item) -> bool:
    """Whether the edit dialog can show and change the item: not Custom, and with the fields its preset needs."""
    preset = item.flex_preset
    if preset is FlexPreset.CUSTOM or (preset is FlexPreset.BEFORE_DEADLINE and item.deadline is None):
        return False
    every_day = preset is FlexPreset.DAYS and every_day_session(item.preset_params) is not None
    return preset is FlexPreset.EXACT or every_day or item.estimate_min is not None


def from_item(item: Item, source: str | None, settings: SolverSettings) -> ItemFormOut:
    """The item in the dialog's terms: the inverse of to_item. Local dates and times are in my timezone."""
    zone = ZoneInfo(settings.timezone)
    params = item.preset_params
    fields: dict[str, Any] = {
        "id": item.id,
        "source": source,
        "editable": editable(item),
        "series_id": item.series_id,
        "title": item.title,
        "estimate_min": item.estimate_min,
        "max_chunk_min": item.max_chunk_min,
        "one_block_per_day": item.one_block_per_day,
        "keep_length": item.keep_length,
        "checkable": item.checkable,
        "on_miss": item.on_miss.value,
    }
    preset = item.flex_preset
    if preset is FlexPreset.EXACT:
        start, end = params["start"].astimezone(zone), params["end"].astimezone(zone)
        fields |= {"preset": "exact", "day": start.date(), "start_time": start.time(), "end_time": end.time()}
        fields["week_start"] = monday(start.date())
    elif preset in (FlexPreset.DAY, FlexPreset.DAY_RANGE):
        fields |= {"preset": preset.value, "day": params["day"], "week_start": monday(params["day"])}
        if preset is FlexPreset.DAY_RANGE:
            fields |= {"start_time": params["start_time"], "end_time": params["end_time"]}
    elif preset is FlexPreset.DAYS:
        fields |= {"preset": "days", "week_start": params["week"], "weekdays": list(params["weekdays"])}
        fields |= {"start_time": params.get("start_time"), "end_time": params.get("end_time")}
        if (session := every_day_session(params)) is not None:
            fields |= {"preset": "every_day", "session_min": session, "estimate_min": None, "max_chunk_min": None}
            fields["one_block_per_day"] = False  # every-day items set it themselves
    elif preset is FlexPreset.BEFORE_DEADLINE and item.deadline is not None:
        due = item.deadline.astimezone(zone)
        fields |= {"preset": "before_deadline", "deadline_date": due.date(), "deadline_time": due.time()}
        fields["week_start"] = monday(due.date())
    else:  # Custom, or a deadline preset with no deadline: not editable in the dialog
        fields |= {"preset": "custom", "week_start": monday(now().astimezone(zone).date())}
    return ItemFormOut(**fields)


def _need(value: Any, message: str) -> Any:
    if value is None:
        raise Invalid(message)
    return value


def _time_pair(request: ItemIn) -> tuple[time | None, time | None]:
    """Start and end times: both or neither, and not the same time."""
    start, end = request.start_time, request.end_time
    if (start is None) != (end is None):
        raise Invalid("Give both a start and an end time, or neither.")
    if start is not None and start == end:
        raise Invalid("The start and end times are the same.")
    return start, end


def week_out(
    conn: Connection, settings: SolverSettings, week_start: date, moment: datetime, with_proposal: bool = True
) -> WeekOut:
    """The week's stored blocks and frames as a response. Estimates are the work items have as of `moment`.

    `with_proposal` adds the waiting proposal's version of the week and takes the one-time notice
    (see _with_proposal). Leave it off inside a savepoint that is undone, or the notice comes back.
    """
    out = _week_out(conn, settings, week_start, moment)
    out.overlaps = _overlaps(out.blocks)
    if not with_proposal:
        return out
    return _with_proposal(conn, settings, out, week_start, moment)


def _with_proposal(conn: Connection, settings: SolverSettings, out: WeekOut, week_start: date, moment: datetime) -> WeekOut:
    """The week response with the waiting proposal's version of the week and the one-time notice (taken, so it shows once)."""
    notice = store.take_notice(conn)
    return out.model_copy(update={"proposal": _proposal_out(conn, settings, week_start, moment), "notice": notice})


def _proposal_out(conn: Connection, settings: SolverSettings, week_start: date, moment: datetime) -> ProposalOut | None:
    """The waiting proposal's version of the week, planning the week in it first if it has no plan there.

    Worked out by restoring the proposal's snapshot in a savepoint that is undone afterwards.
    A week planned here for the first time goes into the proposal's snapshot (not the user
    tables), so later views show the same blocks and Accept keeps what was shown.
    """
    proposal = store.load_proposal(conn)
    if proposal is None:
        return None
    with store.trial(conn):
        store.restore(conn, proposal.snapshot)
        restored = store.data_version(conn)
        try:
            _ensure_planned(conn, settings, week_start, moment)
        except PlannerTimeout as error:
            log.warning("%s in the proposal: %s", week_start, error)
        planned = store.data_version(conn) != restored
        if planned:
            proposal.snapshot = store.snapshot(conn)
        week = week_out(conn, settings, week_start, moment, with_proposal=False)
        after = store.list_blocks(conn, include_archived=True)
        left: list[LeftOverOut] = []
        for item_id, minutes in proposal.left_over:
            item = store.get_item(conn, item_id)
            if item is not None:
                left.append(LeftOverOut(item_id=item.id, title=item.title, minutes=minutes, message=left_over_message(item, minutes, settings.timezone)))
    if planned:
        store.save_proposal(conn, proposal)  # the proposal row only: the data version stays put
    return ProposalOut(
        summary=proposal.summary,
        version=proposal.base_version,
        blocks=week.blocks,
        unscheduled=week.unscheduled,
        left_over=left,
        overlaps=_overlaps(week.blocks),
        other_weeks=[
            OtherWeekOut(week_start=other, changes=count)
            for other in proposal.weeks
            if other != week_start and (count := _changed_blocks(proposal.blocks_before, after, other, settings.timezone))
        ],
    )


def _changed_blocks(
    before: list[tuple[UUID, datetime, datetime]], after: list[Block], week_start: date, timezone: str
) -> int:
    """How many of the week's blocks the proposal adds, moves, resizes or removes, matched by id like the page does."""
    week = week_horizon(week_start, timezone)

    def spans(blocks: list[tuple[UUID, datetime, datetime]]) -> dict[UUID, tuple[datetime, datetime]]:
        return {block_id: (start, end) for block_id, start, end in blocks if start < week.end and end > week.start}

    old = spans(before)
    new = spans([(b.id, b.start, b.end) for b in after])
    return sum(1 for block_id in old.keys() | new.keys() if old.get(block_id) != new.get(block_id))


def _overlaps(blocks: list[BlockOut]) -> list[tuple[UUID, UUID]]:
    """Block pairs that overlap, earlier first. Only fixed events can (double booking).

    Only blocks still planned count. A session already checked in (done, partly
    done, missed, unanswered, rescheduled or skipped) or kept as a record of a
    deleted item is history, so its overlap isn't flagged: an early Yes, for
    one, moves a session to end now, which can run over the one before it.
    """
    live = [b for b in blocks if b.status == BlockStatus.PLANNED.value and not b.deleted]
    ordered = sorted(live, key=lambda b: (b.start, b.end, str(b.id)))
    pairs: list[tuple[UUID, UUID]] = []
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            if b.start >= a.end:
                break
            pairs.append((a.id, b.id))
    return pairs


def _week_out(conn: Connection, settings: SolverSettings, week_start: date, moment: datetime) -> WeekOut:
    """The week's stored blocks and frames as a response, without the proposal (see week_out)."""
    week = week_horizon(week_start, settings.timezone)
    # Deleted (archived) items' kept sessions show too, as a record of what happened.
    blocks = store.list_blocks(conn, week.start, week.end, include_archived=True)
    waiting = left_over(conn, settings, week_start, moment)
    # Sessions are counted across every week, so look at all blocks, in start order.
    every_block = store.list_blocks(conn, include_archived=True)
    frames = store.list_work_frames(conn)
    live = {item.id for item in store.list_items(conn)}
    every_item = store.list_items(conn, include_archived=True)
    items = {item.id: item for item in effective_items(every_item, every_block, frames, settings, moment)}
    kept: dict[UUID, int] = {}
    for b in every_block:
        if b.status is not BlockStatus.PLANNED or b.start <= moment:  # what archive_item keeps
            kept[b.item_id] = kept.get(b.item_id, 0) + 1
    sessions: dict[UUID, list[UUID]] = {}
    numbered: dict[UUID, list[UUID]] = {}  # "Session 2 of 3" counts only blocks that hold the work
    for b in every_block:
        sessions.setdefault(b.item_id, []).append(b.id)
        if b.status in SESSION_STATUSES and not b.logged:  # logged time isn't a session
            numbered.setdefault(b.item_id, []).append(b.id)
    session_of = {block_id: n for ids in numbered.values() for n, block_id in enumerate(ids, 1)}
    placed = {item_id: placed_min(items[item_id], every_block) for item_id in sessions}
    stored_series = {s.id: s for s in store.list_series(conn)}
    acks = store.shortfall_acks(conn)
    history = _with_history(every_block)
    in_week = {items[b.item_id].series_id for b in blocks} | {i.series_id for i in items.values() if i.id in waiting}
    parents = {items[b.item_id].parent_id for b in blocks} - {None}
    project_titles = {p.id: p.title for p in (store.get_item(conn, i) for i in parents if i) if p and p.flex_preset is FlexPreset.PROJECT}
    return WeekOut(
        week_start=week_start,
        timezone=settings.timezone,
        slot_min=settings.slot_min,
        feasible=True,
        blocks=[
            BlockOut(
                id=b.id,
                item_id=b.item_id,
                title=items[b.item_id].title,
                start=b.start,
                end=b.end,
                fixed=items[b.item_id].flex_preset is FlexPreset.EXACT,
                locked=b.locked,
                session=session_of.get(b.id, 0),
                sessions=len(numbered.get(b.item_id, [])),
                placed_min=placed[b.item_id],
                estimate_min=items[b.item_id].estimate_min,
                editable=b.item_id in live and editable(items[b.item_id]),
                series_id=_stored(items[b.item_id].series_id, stored_series),
                occurrence_date=items[b.item_id].occurrence_date,
                due=items[b.item_id].deadline if items[b.item_id].flex_preset is FlexPreset.BEFORE_DEADLINE else None,
                project_id=items[b.item_id].parent_id if items[b.item_id].parent_id in project_titles else None,
                project_title=project_titles.get(items[b.item_id].parent_id) if items[b.item_id].parent_id else None,
                checkable=items[b.item_id].checkable,
                status=b.status.value,
                done_min=b.actual_min if b.status in (BlockStatus.DONE, BlockStatus.PARTIAL) else None,
                missed_action=None if b.missed_action is None else b.missed_action.value,
                history=b.item_id in history,
                on_miss=checkins.policy_for(items[b.item_id]).value,
                kept=kept.get(b.item_id, 0),
                deleted=b.item_id not in live,
                deletes_alone=b.item_id in live and len(sessions[b.item_id]) > 1 and deletes_alone(items[b.item_id])
                and _without_session(items[b.item_id], b, settings.timezone) is not None,
                early=b.early,
                item_done=items[b.item_id].completed_at is not None,
                finishable=finishable_early(b, items[b.item_id], settings, moment, any_day=True),
            )
            for b in blocks
            if not b.logged  # time from Log time is history, not a session on the calendar
        ],
        frames=[
            SpanOut(start=w.start, end=w.end)
            for w in frame_spans(frames, week_start, settings.timezone)
        ],
        # Items that can't be placed: a custom preset with no windows painted yet, and
        # items with work that didn't fit in their week (with the reason).
        unscheduled=[
            ItemRef(
                id=i.id,
                title=i.title,
                estimate_min=i.estimate_min,
                reason=waiting.get(i.id),
                sessions=len(sessions.get(i.id, [])),
                editable=editable(i),
                series_id=_stored(i.series_id, stored_series),
                history=i.id in history,
                kept=kept.get(i.id, 0),
            )
            for i in items.values()
            if i.id in live
            and ((i.flex_preset is FlexPreset.CUSTOM and not i.preset_params.get("windows")) or i.id in waiting)
        ],
        series=[repeat_out(s) for s in stored_series.values() if s.id in in_week],
        shortfalls=[
            ShortfallOut(
                item_id=s.item_id,
                title=s.title,
                sessions=s.sessions,
                gets=s.gets,
                message=shortfall_message(s, settings, moment),
            )
            for s in _shortfalls(conn, settings, moment)
            if s.week == week_start and s.gets < acks.get(s.item_id, s.sessions)
        ],
    )


def _stored(series_id: UUID | None, stored: dict[UUID, Series]) -> UUID | None:
    """The series id, if that series is stored (occurrences imported before series were stored have none)."""
    return series_id if series_id in stored else None


def main() -> None:
    """Run the API on this machine only, reloading on code changes. Settings come from the environment and .env."""
    import uvicorn

    auth.load_env_file()

    uvicorn.run("mycal.api:app", host="127.0.0.1", port=8000, reload=True)


def serve() -> None:
    """`mycal-serve`, the hosted API (Fly, solver/Dockerfile): every address on $PORT, one worker, no reloading.

    One worker, because the check-in job runs on a thread in the process (its lock would also stop a second
    one). Fly's proxy terminates HTTPS, so the forwarded headers are trusted. Settings come from the
    environment (Fly secrets); there is no .env in the image.
    """
    import uvicorn

    uvicorn.run(
        "mycal.api:app",
        host="0.0.0.0",  # noqa: S104 - inside the machine, behind Fly's proxy
        port=int(os.environ.get("PORT", "8080")),
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
