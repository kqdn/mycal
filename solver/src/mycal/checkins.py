"""Check-ins and on-miss policies (Milestone 7).

Not part of the solver: a caller, like planner.py and store.py. It turns an
answer (Yes, Partly, No) into a block's new status and, for a missed part,
the on-miss policy that runs on it. The solver never sees a policy: the
block's missed_action sets how many minutes of work it still covers (see
covered_min), and that is how the plan changes.

Working out an answer (resolve, expire_all) reads the database but writes
nothing, so the API can try it on a copy first; apply writes it.

A checkable block that has ended and is still planned is waiting for a
check-in. Until it is answered it counts as done, like any past block. After
CHECK_IN_GRACE it becomes unanswered and counts as No. An unanswered block of
an Ask item keeps waiting (missed_action None) until it is answered.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from enum import Enum
from uuid import UUID
from zoneinfo import ZoneInfo

from mycal import store
from mycal.store import Connection
from mycal.model import MISSABLE, Block, BlockStatus, FlexPreset, Item, OnMiss
from mycal.planner import open_from_moment
from mycal.problem import ceil_slot, floor_slot, slot_start
from mycal.recurrence import occurrence_dates, occurrence_on
from mycal.settings import SolverSettings

CHECK_IN_GRACE = timedelta(hours=4)
# How far back a session checked off early looks for a free stretch to sit in (see done_early).
EARLY_LOOKBACK = timedelta(days=1)
CATCH_UP_PREFIX = "Catch up: "
# A missed exact-time item is usually caught up from a recording, which takes longer.
RECORDING_FACTOR = 1.25
# A catch-up deadline closer than this leaves too little room, so the next choice is used.
MIN_CATCH_UP_LEAD = timedelta(days=1)
CATCH_UP_FALLBACK = timedelta(days=7)
# How far ahead to look for a series' next occurrence.
NEXT_OCCURRENCE_LOOKAHEAD = timedelta(days=366)


class Answer(Enum):
    YES = "yes"
    PARTLY = "partly"
    NO = "no"


class Refused(ValueError):
    """An answer that can't be recorded, with a sentence the page can show."""


class NeedsChoice(Refused):
    """An Ask item answered Partly or No without saying what to do with the missed part."""


@dataclass(slots=True)
class Resolution:
    """What answering does: the block's new state, a catch-up item to add, catch-up items to delete."""

    block: Block
    catch_up: Item | None = None
    drop: list[UUID] = field(default_factory=list)


# Which blocks wait for a check-in


def awaits_check_in(block: Block, item: Item, moment: datetime) -> bool:
    """A checkable block that has ended and has no answer yet. A completed item's sessions don't ask:
    marking it done answered them, so they never turn into unanswered ones either."""
    return item.checkable and item.completed_at is None and block.status is BlockStatus.PLANNED and block.end <= moment


def awaits_choice(block: Block) -> bool:
    """An unanswered (or missed) block of an Ask item: nothing moves until a choice is made."""
    return block.status in MISSABLE and block.missed_action is None


def pending(conn: Connection, moment: datetime) -> list[tuple[Block, Item]]:
    """Blocks to ask about, earliest end first: ended and unanswered, or waiting on an Ask choice."""
    items = {i.id: i for i in store.list_items(conn)}
    found = [
        (b, items[b.item_id])
        for b in store.list_blocks(conn)
        if awaits_check_in(b, items[b.item_id], moment) or awaits_choice(b)
    ]
    return sorted(found, key=lambda pair: (pair[0].end, str(pair[0].id)))


# Answering


def policy_for(item: Item, chosen: OnMiss | None = None) -> OnMiss:
    """The policy that runs on a missed part: the choice made, else the item's own.

    An exact-time item can't move, so Reschedule means Skip for it.
    """
    policy = chosen if chosen is not None else item.on_miss
    if policy is OnMiss.RESCHEDULE and item.flex_preset is FlexPreset.EXACT:
        return OnMiss.SKIP
    return policy


def resolve(
    conn: Connection,
    settings: SolverSettings,
    block: Block,
    item: Item,
    answer: Answer,
    moment: datetime,
    done_min: int | None = None,
    chosen: OnMiss | None = None,
    any_day: bool = False,
) -> Resolution:
    """What answering a block does. Raises Refused (or NeedsChoice) with a sentence for the page.

    Answering again replaces the earlier answer: its catch-up item is dropped,
    unless one of that item's sessions has started or is finished. `any_day`
    lets Yes come early on any day for a subtask (see finishable_early).
    """
    if not item.checkable:
        raise Refused("This item doesn't take check-ins.")
    if block.start > moment:
        if answer is not Answer.YES or not finishable_early(block, item, settings, moment, any_day):
            raise Refused("It hasn't started yet.")
        around = store.list_blocks(
            conn, moment - EARLY_LOOKBACK - timedelta(minutes=settings.slot_min),
            moment + timedelta(minutes=settings.slot_min), include_archived=True,
        )
        return Resolution(done_early(block, settings, moment, around))
    drop = _undo(conn, block, moment)
    length = _length(block)
    if answer is Answer.YES:
        done = replace(block, status=BlockStatus.DONE, actual_min=length, completed_at=moment, missed_action=None)
        return Resolution(done, drop=drop)

    policy = policy_for(item, chosen)
    if policy is OnMiss.ASK:
        raise NeedsChoice("Pick what happens to the time you missed.")
    if answer is Answer.PARTLY:
        if done_min is None or not 0 < done_min < length:
            raise Refused(f"Enter how much you got done, between 1m and {length - 1}m.")
        new = replace(block, status=BlockStatus.PARTIAL, actual_min=done_min, completed_at=moment, missed_action=policy)
    else:
        new = replace(block, status=BlockStatus.MISSED, actual_min=None, completed_at=None, missed_action=policy)
    missed = length - (done_min if answer is Answer.PARTLY and done_min else 0)
    catch_up = catch_up_item(conn, settings, block, item, missed, moment) if policy is OnMiss.CATCH_UP else None
    return Resolution(new, catch_up, drop)


def finishable_early(
    block: Block, item: Item, settings: SolverSettings, moment: datetime, any_day: bool = False
) -> bool:
    """A work session that hasn't started can be marked done early: one later today (Milestone 10), or,
    with `any_day`, any session ahead of a subtask (Part B), since a subtask's work is often finished
    before its session comes. `any_day` is only for the check-off that saves without re-planning.

    Not a fixed event: it happens at its own time, so it is answered once it starts.
    """
    if item.flex_preset is FlexPreset.EXACT or block.status is not BlockStatus.PLANNED:
        return False
    if any_day and item.parent_id is not None:
        return True
    zone = ZoneInfo(settings.timezone)
    return block.start.astimezone(zone).date() == moment.astimezone(zone).date()


def done_early(block: Block, settings: SolverSettings, moment: datetime, around: list[Block] = []) -> Block:
    """The session done, moved back to when it was likely done, keeping its length (so it counts the same).

    It was done before its planned time, so its planned spot frees up. When is only a guess, so it goes
    where it can't claim time spent on something else: the latest stretch of its length in the last
    EARLY_LOOKBACK (a day), on the slot grid, that ends by now and that none of `around` (blocks in that
    time, its own aside) touches, even if that ends well before now (yesterday evening, say). Only with
    no such stretch does it end where the block in progress now began (or at now, with none), and may
    overlap earlier ones; it never sits on top of what is happening now. Logged time isn't on the
    calendar, so it is no obstacle.
    """
    slot = settings.slot_min
    size = -(-_length(block) // slot)  # its length in whole slots
    # What has already begun takes its slots (whole slots it touches); later blocks can't be in the way.
    others = [b for b in around if b.id != block.id and not b.logged and b.start < moment]
    busy = [(floor_slot(b.start, slot), ceil_slot(b.end, slot)) for b in others]
    latest = min([floor_slot(moment, slot), *(floor_slot(b.start, slot) for b in others if b.end > moment)])
    first = ceil_slot(moment - EARLY_LOOKBACK, slot)
    end_slot = latest  # no free stretch today: it ends where what is running began, or at now
    for candidate in range(latest, first + size - 1, -1):
        if all(candidate <= start or candidate - size >= stop for start, stop in busy):
            end_slot = candidate
            break
    end = slot_start(end_slot, slot)
    return replace(
        block, start=end - (block.end - block.start), end=end, status=BlockStatus.DONE,
        actual_min=_length(block), completed_at=moment, missed_action=None, early=True,
    )


def uncheck(conn: Connection, settings: SolverSettings, block: Block, item: Item, moment: datetime) -> Resolution | None:
    """Take back a session's Yes or Partly (Part B). None means delete the block; else its new state.

    - Checked off early: it never happened where it sits, so it goes (None), and its work goes
      back into planning.
    - Checked off at its own time, its check-in still open (CHECK_IN_GRACE after it ended): back
      to waiting for its answer, as if never answered, so a mis-tap records no miss. Its
      notification was already sent and isn't sent again.
    - Past that: answered No instead, with its item's policy (a subtask's work is rescheduled).
      An Ask item raises NeedsChoice, as a No would.
    Raises Refused for anything else (logged time is taken back with Undo, not here).
    """
    if block.status not in (BlockStatus.DONE, BlockStatus.PARTIAL) or block.logged:
        raise Refused("Only a session marked done can be unchecked.")
    if block.early:
        return None
    if moment < block.end + CHECK_IN_GRACE:
        waiting_again = replace(block, status=BlockStatus.PLANNED, actual_min=None, completed_at=None, missed_action=None)
        return Resolution(waiting_again, drop=_undo(conn, block, moment))
    return resolve(conn, settings, block, item, Answer.NO, moment)


def expire_all(conn: Connection, settings: SolverSettings, moment: datetime) -> list[Resolution]:
    """Check-ins left unanswered past CHECK_IN_GRACE: each counts as No, with its item's policy.

    An Ask item's block becomes unanswered with no policy yet, so it keeps waiting.
    """
    resolutions = []
    for block, item in pending(conn, moment):
        if block.status is not BlockStatus.PLANNED or block.end + CHECK_IN_GRACE > moment:
            continue
        policy = policy_for(item)
        action = None if policy is OnMiss.ASK else policy
        new = replace(block, status=BlockStatus.UNANSWERED, actual_min=None, completed_at=None, missed_action=action)
        catch_up = catch_up_item(conn, settings, block, item, _length(block), moment) if action is OnMiss.CATCH_UP else None
        resolutions.append(Resolution(new, catch_up))
    return resolutions


def waiting(resolution: Resolution) -> Resolution:
    """The same answer with nothing run on the missed part yet, for when its policy can't fit."""
    if resolution.block.status not in MISSABLE:
        return resolution
    return Resolution(replace(resolution.block, missed_action=None), None, resolution.drop)


def apply(conn: Connection, resolutions: list[Resolution]) -> None:
    """Write answers: delete dropped catch-up items, add new ones, then store the blocks."""
    for resolution in resolutions:
        for item_id in resolution.drop:
            store.delete_item(conn, item_id)
        if resolution.catch_up is not None:
            store.put_item(conn, resolution.catch_up)
    store.put_blocks(conn, [r.block for r in resolutions])


def _undo(conn: Connection, block: Block, moment: datetime) -> list[UUID]:
    """The catch-up items made for an earlier answer, which a new answer drops. Refused if one has begun."""
    if block.missed_action is not OnMiss.CATCH_UP:
        return []
    made = [i for i in store.list_items(conn) if i.catch_up_of == block.id]
    ids = {i.id for i in made}
    if any(b.item_id in ids and (b.status is not BlockStatus.PLANNED or b.start <= moment) for b in store.list_blocks(conn)):
        raise Refused("Its catch-up has already started, so this answer can't change.")
    return [i.id for i in made]


def skip_deleted_catch_up(conn: Connection, item: Item) -> None:
    """A deleted catch-up item means the missed time is skipped, so its missed block says so.

    Nothing in the plan changes: catch-up and skip both leave the missed minutes covered.
    """
    if item.catch_up_of is None:
        return
    missed = [b for b in store.list_blocks(conn) if b.id == item.catch_up_of and b.missed_action is OnMiss.CATCH_UP]
    store.put_blocks(conn, [replace(b, missed_action=OnMiss.SKIP) for b in missed])


def _length(block: Block) -> int:
    return (block.end - block.start) // timedelta(minutes=1)


# Catch-up items


def catch_up_item(
    conn: Connection, settings: SolverSettings, block: Block, item: Item, missed_min: int, moment: datetime
) -> Item:
    """A flexible item to make up for a missed part, placed in the normal work frames before its deadline.

    A missed exact-time item takes RECORDING_FACTOR longer, rounded up to whole slots.
    """
    estimate = missed_min
    if item.flex_preset is FlexPreset.EXACT:
        estimate = math.ceil(missed_min * RECORDING_FACTOR / settings.slot_min) * settings.slot_min
    title = item.title.removeprefix(CATCH_UP_PREFIX)
    return Item(
        title=f"{CATCH_UP_PREFIX}{title}",
        flex_preset=FlexPreset.BEFORE_DEADLINE,
        estimate_min=estimate,
        deadline=catch_up_deadline(conn, settings, block, item, moment),
        max_chunk_min=item.max_chunk_min,
        keep_length=item.keep_length,
        checkable=True,
        on_miss=OnMiss.RESCHEDULE,
        catch_up_of=block.id,
    )


def catch_up_deadline(
    conn: Connection, settings: SolverSettings, block: Block, item: Item, moment: datetime
) -> datetime:
    return catch_up_due(conn, settings, block, item, moment)[0]


def catch_up_due(
    conn: Connection, settings: SolverSettings, block: Block, item: Item, moment: datetime
) -> tuple[datetime, str]:
    """A catch-up's deadline and why, for the page: "<item> is due", "next session" or "a week from now".

    By the missed item's own deadline while it is still ahead (homework is caught up before it is
    due, however close that is). Else before the series' next occurrence, else before the earliest
    item that depends on it, else a week on. Of those, a choice less than MIN_CATCH_UP_LEAD away
    leaves too little room, so the next one is used.
    """
    if item.deadline is not None and item.deadline > moment:
        return item.deadline, f"{item.title} is due"
    choices: list[tuple[datetime | None, str]] = [(_next_occurrence_start(conn, settings, item), "next session")]
    dependents = [i for i in store.list_items(conn) if item.id in i.depends_on and i.deadline is not None]
    if dependents:
        first = min(dependents, key=lambda i: i.deadline or moment)
        choices.append((first.deadline, f"{first.title} is due"))
    for choice, why in choices:
        if choice is not None and choice >= moment + MIN_CATCH_UP_LEAD:
            return choice, why
    # Up to a slot boundary, so the item dialog shows 7:30pm rather than 7:24pm.
    return open_from_moment(max(block.end, moment) + CATCH_UP_FALLBACK, settings.slot_min), "a week from now"


def _next_occurrence_start(conn: Connection, settings: SolverSettings, item: Item) -> datetime | None:
    """When the series' next occurrence after this one begins: an exact item's start, else its day's midnight."""
    if item.series_id is None or item.occurrence_date is None:
        return None
    series = store.get_series(conn, item.series_id)
    if series is None:
        return None
    after = item.occurrence_date + timedelta(days=1)
    dates = occurrence_dates(series, after, after + NEXT_OCCURRENCE_LOOKAHEAD)
    if not dates:
        return None
    occurrence = occurrence_on(series, dates[0])
    if occurrence.flex_preset is FlexPreset.EXACT:
        start: datetime = occurrence.preset_params["start"]
        return start
    return _local_midnight(dates[0], settings.timezone)


def _local_midnight(day: date, timezone: str) -> datetime:
    return datetime.combine(day, time(), tzinfo=ZoneInfo(timezone)).astimezone(UTC)
