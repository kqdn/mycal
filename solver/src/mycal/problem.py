"""Turn solve() inputs into a slot-based problem that every engine searches.

Time is a grid of slots of `slot_min` minutes, numbered from the Unix epoch
in UTC. Each Chunk is one block still to be placed; its candidates are the
start slots where it fits entirely inside one of its item's windows and ends
by the item's deadline.

An item with no estimate is a fixed event: one block at its window's real
times, never moved or rounded to the grid. Like a kept block, it takes every
slot it touches, rounded outward, away from other work.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from mycal.model import MISSABLE, Block, BlockStatus, Constraint, Item, OnMiss, Window, WorkFrame
from mycal.settings import SolverSettings

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Chunk:
    """One piece of an item's remaining work, to become one block.

    A chunk of a splittable item is flexible (`min_size` set): it is one of
    several candidate sessions, each placed or left out, with a size from
    `min_size` to `size` slots. The item's placed sessions add up to its
    total in Problem.split_totals. `candidates` are then the starts where
    `min_size` fits. Other chunks have exactly `size` slots.
    """

    item_id: UUID
    block_id: UUID
    size: int
    candidates: tuple[int, ...]
    previous_start: int | None = None
    min_size: int | None = None
    previous_size: int | None = None  # the old block's length in slots, when it had one

    @property
    def flexible(self) -> bool:
        return self.min_size is not None


@dataclass(frozen=True, slots=True)
class SearchResult:
    """What an engine returns: new blocks for every chunk (None if none fit) and how the search ended.

    `status` is CP-SAT's status name (OPTIMAL, FEASIBLE when stopped at the time
    limit, INFEASIBLE), or FOUND / INFEASIBLE for backtracking.

    A partial search always returns blocks, but only for the chunks it could
    place, some of them shorter than their chunk. Backtracking's status for
    it is PARTIAL.

    `fallback` names a safety net the search had to use (see SolveResult).
    """

    blocks: list[Block] | None
    status: str
    fallback: str | None = None


# SearchResult.fallback and SolveResult.fallback values.
WORK_LIMIT = "work_limit"
STAGE_B = "stage_b"


@dataclass(frozen=True, slots=True)
class DailyLimit:
    """Hard cap on scheduled minutes on matching local days (a daily_limit Constraint).

    Every block counts toward the local day it starts on: fixed, kept and newly
    placed blocks alike.
    """

    max_min: int
    weekdays: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Target:
    """Which items a soft constraint applies to. Both sets empty means every item.

    A series id matches all of that series' occurrences, so a rule keeps
    applying when next week's occurrence gets a new item id.
    """

    item_ids: frozenset[UUID] = frozenset()
    series_ids: frozenset[UUID] = frozenset()

    def matches(self, item: Item) -> bool:
        if not self.item_ids and not self.series_ids:
            return True
        return item.id in self.item_ids or item.series_id in self.series_ids


@dataclass(frozen=True, slots=True)
class TimePreference:
    """Soft: matching blocks should sit inside `windows` (or outside them, if `avoid`).

    The penalty is the number of a block's slots on the wrong side, times `weight`.
    """

    target: Target
    avoid: bool
    windows: tuple[Window, ...]
    weight: int


@dataclass(frozen=True, slots=True)
class RestBetween:
    """Soft: two sessions of a matching item should be more than `min_gap_days` local days apart.

    Each pair that is too close costs the shorter session's length in slots,
    times `weight`, so a missed rest day weighs about as much as one session at
    a non-preferred time. Kept blocks that count as done work count as sessions.
    """

    target: Target
    min_gap_days: int
    weight: int


@dataclass(slots=True)
class Problem:
    settings: SolverSettings
    items: dict[UUID, Item]
    kept: list[Block]
    chunks: list[Chunk]
    fixed: list[Block] = field(default_factory=list)  # fixed events, at their real times
    work_frames: list[WorkFrame] = field(default_factory=list)
    daily_limits: list[DailyLimit] = field(default_factory=list)
    preferences: list[TimePreference] = field(default_factory=list)
    rests: list[RestBetween] = field(default_factory=list)
    # Slots each splittable item's flexible chunks must add up to (its remaining work).
    split_totals: dict[UUID, int] = field(default_factory=dict)

    @property
    def pinned(self) -> list[Block]:
        """Blocks no engine may move: kept blocks and fixed events."""
        return self.kept + self.fixed


def pinned_overlaps(problem: Problem) -> list[tuple[UUID, UUID]]:
    """Block id pairs where a fixed event's real times overlap another fixed event or a kept block.

    These are allowed (double booking, like two classes at the same hour) and
    only reported. Real times, not slots: 9:00 to 9:10 and 9:10 to 10:00 share
    a slot but don't overlap. Pairs come in start order, earlier block first.
    """
    fixed_ids = {b.id for b in problem.fixed}
    pinned = sorted(problem.pinned, key=lambda b: (b.start, b.end, str(b.id)))
    pairs: list[tuple[UUID, UUID]] = []
    for i, a in enumerate(pinned):
        for b in pinned[i + 1 :]:
            if b.start >= a.end:
                break
            if a.id in fixed_ids or b.id in fixed_ids:
                pairs.append((a.id, b.id))
    return pairs


def day_limit_min(limits: list[DailyLimit], day: date) -> int | None:
    """The tightest limit for this local day, or None if no limit applies."""
    caps = [limit.max_min for limit in limits if day.weekday() in limit.weekdays]
    return min(caps) if caps else None


def kept_minutes_by_day(kept: list[Block], timezone: str) -> dict[date, int]:
    """Minutes of kept blocks per local start day."""
    zone = ZoneInfo(timezone)
    minutes: dict[date, int] = defaultdict(int)
    for block in kept:
        minutes[block.start.astimezone(zone).date()] += (block.end - block.start) // timedelta(minutes=1)
    return minutes


def floor_slot(moment: datetime, slot_min: int) -> int:
    return (moment - EPOCH) // timedelta(minutes=slot_min)


def ceil_slot(moment: datetime, slot_min: int) -> int:
    return -((EPOCH - moment) // timedelta(minutes=slot_min))


def slot_start(slot: int, slot_min: int) -> datetime:
    return EPOCH + slot * timedelta(minutes=slot_min)


def is_kept(block: Block) -> bool:
    """Locked blocks and completion history are kept; unlocked planned blocks get re-placed."""
    return block.locked or block.status is not BlockStatus.PLANNED


def _length_min(block: Block) -> int:
    return int((block.end - block.start) / timedelta(minutes=1))


def session_min(block: Block) -> int:
    """Minutes of a session this kept block holds: work done, or a locked plan.

    A missed part holds none, so a missed or skipped session doesn't use up its
    day (one block per day) or count toward rest days.
    """
    length = _length_min(block)
    if block.status is BlockStatus.PLANNED:
        return length if block.locked else 0
    if block.actual_min is not None:
        return block.actual_min
    return length if block.status in (BlockStatus.DONE, BlockStatus.PARTIAL) else 0


def covered_min(block: Block) -> int:
    """Minutes of an item's work this kept block accounts for, so they aren't placed again.

    That is its session, plus its missed part unless the missed part was
    rescheduled: a skipped part is dropped, a caught-up part moved to a
    catch-up item, and a part waiting on Ask stays put until answered.
    """
    held = session_min(block)
    if block.status not in MISSABLE or block.missed_action is OnMiss.RESCHEDULE:
        return held
    return max(held, _length_min(block))


def build_problem(
    items: list[Item],
    blocks: list[Block],
    constraints: list[Constraint],
    settings: SolverSettings,
    work_frames: list[WorkFrame] = [],
) -> Problem:
    """Work out the kept blocks and the chunks still to place.

    Work frames are passed through only so engines can measure each day's
    capacity; placement still follows item windows alone.

    Raises ValueError for a constraint kind no engine supports yet (unknown
    soft kinds are ignored), so a rule is never silently dropped, for bad
    constraint params, and for an item with no estimate and more than one window.
    """
    daily_limits, preferences, rests = _parse_constraints(constraints, {item.id for item in items})

    kept = [b for b in blocks if is_kept(b)]
    replaced = sorted((b for b in blocks if not is_kept(b)), key=lambda b: b.start)

    chunks: list[Chunk] = []
    fixed: list[Block] = []
    split_totals: dict[UUID, int] = {}
    for item in items:
        item_kept = [b for b in kept if b.item_id == item.id]
        item_old = [b for b in replaced if b.item_id == item.id]
        if item.estimate_min is None:
            fixed.extend(_fixed_event(item, item_kept, item_old))
            continue
        mine = _item_chunks(item, item_kept, item_old, settings.slot_min)
        if any(chunk.flexible for chunk in mine):
            split_totals[item.id] = -(-work_left_min(item, item_kept) // settings.slot_min)
        chunks.extend(mine)

    return Problem(
        settings,
        {item.id: item for item in items},
        kept,
        chunks,
        fixed=fixed,
        work_frames=list(work_frames),
        daily_limits=daily_limits,
        preferences=preferences,
        rests=rests,
        split_totals=split_totals,
    )


def _parse_constraints(
    constraints: list[Constraint], item_ids: set[UUID]
) -> tuple[list[DailyLimit], list[TimePreference], list[RestBetween]]:
    limits, preferences, rests = [], [], []
    for constraint in constraints:
        if constraint.kind == "daily_limit":
            if not constraint.hard:
                raise ValueError("Soft daily_limit is not supported yet; set hard = true")
            limits.append(_parse_daily_limit(constraint.params))
        elif constraint.kind == "time_preference":
            preferences.append(_parse_time_preference(constraint, item_ids))
        elif constraint.kind == "rest_between":
            rests.append(_parse_rest_between(constraint, item_ids))
        elif constraint.hard:
            raise ValueError(f"Hard constraint kind {constraint.kind!r} is not supported yet")
    return limits, preferences, rests


def _soft_basics(constraint: Constraint, allowed: set[str], item_ids: set[UUID]) -> tuple[Target, int]:
    """Checks shared by soft kinds; returns the target and the weight in hundredths.

    CP-SAT only takes integer coefficients, so weights are scaled by 100 and rounded.
    """
    kind, params = constraint.kind, constraint.params
    if constraint.hard:
        raise ValueError(f"Hard {kind} is not supported yet; leave hard = false")
    if unknown := set(params) - allowed - {"item_ids", "series_ids"}:
        raise ValueError(f"{kind} has unknown params {sorted(unknown)}")
    targets = {key: params.get(key, []) for key in ("item_ids", "series_ids")}
    for key, ids in targets.items():
        if not isinstance(ids, list) or not all(isinstance(i, UUID) for i in ids):
            raise ValueError(f"{kind} {key} must be a list of UUIDs, got {ids!r}")
    if missing := set(targets["item_ids"]) - item_ids:
        raise ValueError(f"{kind} names unknown item ids {sorted(map(str, missing))}")
    weight = constraint.weight
    if not isinstance(weight, int | float) or isinstance(weight, bool) or weight < 0:
        raise ValueError(f"{kind} weight must be a non-negative number, got {weight!r}")
    target = Target(frozenset(targets["item_ids"]), frozenset(targets["series_ids"]))
    return target, round(weight * 100)


def _parse_time_preference(constraint: Constraint, item_ids: set[UUID]) -> TimePreference:
    """Params: windows (compiled UTC windows), mode ("prefer" or "avoid"), optional targets."""
    params = constraint.params
    if "windows" not in params and {"ranges", "weekdays", "start_time", "end_time"} & set(params):
        raise ValueError("time_preference has local times; turn them into windows with compile_constraint first")
    target, weight = _soft_basics(constraint, {"windows", "mode"}, item_ids)
    mode = params.get("mode", "prefer")
    if mode not in ("prefer", "avoid"):
        raise ValueError(f"time_preference mode must be 'prefer' or 'avoid', got {mode!r}")
    windows = params.get("windows")
    if not isinstance(windows, list) or not all(isinstance(w, Window) for w in windows):
        raise ValueError(f"time_preference windows must be a list of Window, got {windows!r}")
    return TimePreference(target, mode == "avoid", tuple(windows), weight)


def _parse_rest_between(constraint: Constraint, item_ids: set[UUID]) -> RestBetween:
    """Params: min_gap_days (free days wanted between sessions, default 1), optional targets."""
    target, weight = _soft_basics(constraint, {"min_gap_days"}, item_ids)
    gap = constraint.params.get("min_gap_days", 1)
    if not isinstance(gap, int) or isinstance(gap, bool) or gap < 1:
        raise ValueError(f"rest_between min_gap_days must be a positive integer, got {gap!r}")
    return RestBetween(target, gap, weight)


def _parse_daily_limit(params: dict[str, Any]) -> DailyLimit:
    """Params: max_min (minutes, required) and weekdays (0 = Monday; default every day)."""
    if unknown := set(params) - {"max_min", "weekdays"}:
        raise ValueError(f"daily_limit has unknown params {sorted(unknown)}")
    max_min = params.get("max_min")
    if not isinstance(max_min, int) or isinstance(max_min, bool) or max_min < 0:
        raise ValueError(f"daily_limit max_min must be a non-negative integer, got {max_min!r}")
    weekdays = params.get("weekdays", list(range(7)))
    if not isinstance(weekdays, list) or any(day not in range(7) for day in weekdays):
        raise ValueError(f"daily_limit weekdays must be a list of 0..6, got {weekdays!r}")
    return DailyLimit(max_min, tuple(sorted(set(weekdays))))


def work_left_min(item: Item, kept: list[Block]) -> int:
    """Minutes of an item's estimate that its kept blocks don't already cover (may be zero or less)."""
    assert item.estimate_min is not None  # items with no estimate are fixed events
    return item.estimate_min - sum(covered_min(b) for b in kept if b.item_id == item.id)


def _item_chunks(item: Item, kept: list[Block], old: list[Block], slot_min: int) -> list[Chunk]:
    """Chunks for one item. Old unlocked blocks pass their id and start on to a chunk (see _match_old_blocks)."""
    if not item.windows:
        return []  # not scheduled yet; stays in the task list

    remaining = work_left_min(item, kept)
    if remaining <= 0:
        return []
    total_slots = -(-remaining // slot_min)
    if item.splittable:
        flexible = _flexible_chunks(item, total_slots, old, slot_min)
        if flexible is not None:
            return flexible
    sizes = split_slots(total_slots, item.max_chunk_min, slot_min)

    chunks = []
    for size, previous in _match_old_blocks(sizes, old, slot_min):
        chunks.append(
            Chunk(
                item_id=item.id,
                block_id=previous.id if previous else uuid4(),
                size=size,
                candidates=start_candidates(item, size, slot_min),
                previous_start=ceil_slot(previous.start, slot_min) if previous else None,
            )
        )
    return chunks


# Candidate sessions per splittable item: the fewest that can hold its work, plus this many more for
# fitting around a broken-up week. More candidates made a real week's re-plan about 4x slower.
EXTRA_SPLIT_SESSIONS = 2


def session_bounds(item: Item, total: int, slot_min: int) -> tuple[int, int]:
    """A splittable item's shortest and longest session in slots, for `total` slots of work.

    The longest rounds down and the shortest up, as in effective_item. When
    no number of sessions within those bounds adds up to `total` (5 slots of
    work with sessions of exactly 4, or less work than one shortest session),
    the shortest gives way: to what the fewest sessions of at most the
    longest leave each one when split evenly.
    """
    assert item.min_chunk_min is not None and item.max_chunk_min is not None
    longest = max(1, item.max_chunk_min // slot_min)
    shortest = min(-(-item.min_chunk_min // slot_min), longest)
    fewest = -(-total // longest)
    if fewest * shortest > total:
        shortest = total // fewest
    return shortest, longest


def _flexible_chunks(item: Item, total: int, old: list[Block], slot_min: int) -> list[Chunk] | None:
    """Candidate sessions of a splittable item, or None when its work can only be one session.

    Each is placed or left out by the engine and sized between the session
    bounds; together the placed ones hold `total` slots. Old blocks, in start
    order, pass their id, start and length on to the candidates in order.
    """
    shortest, longest = session_bounds(item, total, slot_min)
    count = min(total // shortest, -(-total // longest) + EXTRA_SPLIT_SESSIONS)
    if count == 1:
        return None  # one session of the whole work: an ordinary chunk
    candidates = start_candidates(item, shortest, slot_min)
    chunks = []
    for k in range(count):
        previous = old[k] if k < len(old) else None
        chunks.append(
            Chunk(
                item_id=item.id,
                block_id=previous.id if previous else uuid4(),
                size=longest,
                candidates=candidates,
                previous_start=ceil_slot(previous.start, slot_min) if previous else None,
                min_size=shortest,
                previous_size=round((previous.end - previous.start) / timedelta(minutes=slot_min)) if previous else None,
            )
        )
    return chunks


def fixed_split(problem: Problem) -> Problem:
    """The problem with each splittable item's candidate sessions replaced by its fewest near-equal sessions.

    For engines that don't choose session lengths (backtracking). The fewest
    sessions of at most the longest, split evenly, never fall below the
    shortest session (see session_bounds), so the split is always allowed.
    """
    if not problem.split_totals:
        return problem
    slot_min = problem.settings.slot_min
    chunks: list[Chunk] = []
    done: set[UUID] = set()
    for chunk in problem.chunks:
        if not chunk.flexible:
            chunks.append(chunk)
            continue
        if chunk.item_id in done:
            continue
        done.add(chunk.item_id)
        item = problem.items[chunk.item_id]
        mine = [c for c in problem.chunks if c.item_id == chunk.item_id]
        sizes = split_slots(problem.split_totals[chunk.item_id], chunk.size * slot_min, slot_min)
        for size, candidate in zip(sizes, mine):
            chunks.append(
                Chunk(
                    item_id=item.id,
                    block_id=candidate.block_id,
                    size=size,
                    candidates=start_candidates(item, size, slot_min),
                    previous_start=candidate.previous_start,
                )
            )
    return replace(problem, chunks=chunks, split_totals={})


def _match_old_blocks(sizes: list[int], old: list[Block], slot_min: int) -> list[tuple[int, Block | None]]:
    """Pair chunk sizes with old blocks (in start order), so re-planning can keep them in place.

    Each old block gets back a chunk of its own length when one is left, else
    the next one. Sessions can differ in length (5h at a 2h max is 105, 105 and
    90 min) and the shorter one may have been placed first; pairing by position
    alone would hand a 90 min block a 105 min chunk and stretch it.
    """
    remaining = list(sizes)
    pairs: list[tuple[int, Block | None]] = []
    for previous in old:
        if not remaining:
            break
        length = round((previous.end - previous.start) / timedelta(minutes=slot_min))
        size = length if length in remaining else remaining[0]
        remaining.remove(size)
        pairs.append((size, previous))
    return pairs + [(size, None) for size in remaining]


def _fixed_event(item: Item, kept: list[Block], old: list[Block]) -> list[Block]:
    """A fixed event's one block, at its window's real times, keeping its old id. Nothing if it is already kept."""
    if not item.windows:
        return []  # not scheduled yet; stays in the task list
    if len(item.windows) > 1:
        raise ValueError(
            f"Item {item.title!r} has no estimate_min but {len(item.windows)} windows; "
            "set an estimate"
        )
    if kept:
        return []
    window = item.windows[0]
    return [Block(item_id=item.id, start=window.start, end=window.end, id=old[0].id if old else uuid4())]


def split_slots(total: int, max_chunk_min: int | None, slot_min: int) -> list[int]:
    """Split `total` slots into the fewest near-equal chunks no longer than max_chunk_min.

    5h with a 2h max at 15-minute slots is 20 slots in 3 chunks: 7 + 7 + 6.
    """
    if max_chunk_min is None:
        return [total]
    max_slots = max(1, max_chunk_min // slot_min)
    count = -(-total // max_slots)
    base, extra = divmod(total, count)
    return [base + 1] * extra + [base] * (count - extra)


def shrink_caps(item: Item, size: int, slot_min: int, smallest: int | None = None) -> dict[int, int]:
    """Each start slot inside a window, with the most slots (up to `size`) that fit from there.

    For partial placement, a block keeps its start and shrinks from the end,
    so it may hold fewer slots than its chunk when its window closes or the
    deadline comes first. A splittable item's session uses it too: its length
    is chosen, up to the cap. Kept blocks are not taken into account here;
    engines trim for them. An item with `keep_length` only gets starts where
    the whole chunk fits; with `smallest` (a splittable item's shortest
    session), only starts where at least that much fits.
    """
    latest_end = floor_slot(item.deadline, slot_min) if item.deadline else None
    caps: dict[int, int] = {}
    for window in item.windows:
        first = ceil_slot(window.start, slot_min)
        end = floor_slot(window.end, slot_min)
        if latest_end is not None:
            end = min(end, latest_end)
        for start in range(first, end):
            caps[start] = max(caps.get(start, 0), min(size, end - start))
    if smallest is not None:  # a splittable item's session: at least its shortest, whatever keep_length says
        caps = {start: cap for start, cap in caps.items() if cap >= smallest}
    elif item.keep_length:
        caps = {start: cap for start, cap in caps.items() if cap == size}
    return dict(sorted(caps.items()))


def start_candidates(item: Item, size: int, slot_min: int) -> tuple[int, ...]:
    """Start slots where a block of `size` slots fits in a window and ends by the deadline.

    Window edges that are not on the slot grid are rounded inward.
    """
    latest_end = floor_slot(item.deadline, slot_min) if item.deadline else None
    starts: set[int] = set()
    for window in item.windows:
        first = ceil_slot(window.start, slot_min)
        end = floor_slot(window.end, slot_min)
        if latest_end is not None:
            end = min(end, latest_end)
        starts.update(range(first, end - size + 1))
    return tuple(sorted(starts))
