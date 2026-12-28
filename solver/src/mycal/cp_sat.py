"""OR-Tools CP-SAT engine.

Each chunk gets a start variable whose domain is its candidate start slots
(windows and deadline are already built in), plus an interval variable
[start, start + size). One NoOverlap constraint covers all the intervals.
Kept blocks and fixed events never move, so instead of adding them as
intervals, any start that would overlap a slot they touch is removed from the
domain up front.

Each chunk also gets one true/false variable per local day it could start on;
exactly one is true, and when it is, the start must be one of that day's
candidates. This is reification: a constraint that only holds when a boolean
is true (OnlyEnforceIf). The day variables express one_block_per_day as "at
most one per item per day" and daily limits as "minutes on this day at most
the limit", and make the score below linear.

A splittable item (Chunk.min_size set) gets several candidate sessions
instead of fixed chunks. Each is an optional interval: a `present` boolean
and a size variable, either 0 (left out) or from the shortest to the longest
session, and the placed sizes add up to the item's remaining work. Which
lengths fit at a start is a table, (start, most slots that fit there), worked
out ahead of time from the windows, the deadline and the kept blocks. The day
booleans add up to `present` instead of to one, and a session's slots on a
day become a "size on day d" variable that is 0 unless it starts on d, which
keeps daily limits and the score linear. Candidates of one item start in
order, and a later one is placed only if an earlier one is, so the search
never tries the same sessions in another order.

A problem with splittable items is solved in two stages. Stage A is that
model without the lowest score tier (earlier in the frame): it settles how
many sessions each splittable item gets and how long each is, exactly in
every other tier. Stage B is the ordinary model with those sessions fixed,
scored in full, with stage A's plan as a hint. Stage A's plan satisfies
every constraint of stage B, so stage B always finds a plan; if it ever
didn't, search returns stage A's plan, flagged STAGE_B. In one model the optional
variable-length sessions keep CP-SAT from closing the lowest tier's gap
before the work limit. Before solving, a slot count (_overloaded) proves an
overfull week infeasible, which CP-SAT's own overlap reasoning can't do
when sessions are optional.

Score, minimized, in strict priority order. Each tier's weight is at least
the most all lower tiers can add up to, plus the slack, plus one, so a plan
that is worse in any higher tier always scores more than `slack` above the
best plan:
    1. stability: blocks moved away from their current start (or, for a
       splittable item's session, resized or left out)
    2. spread: extra blocks of the same item on one local day
    3. preferences: weighted soft constraints (time_preference: a block's
       slots on the wrong side of its preferred or avoided windows;
       rest_between: sessions too few days apart)
    4. earlier week: each block's slots times how many weeks after the first
       week it starts in. It only picks the week, never the day: every day
       of the first week costs nothing. So work lands in the earliest week
       with room and spills into a later week only when it has to. A
       one-week solve has nothing to choose here.
    5. fewer sessions: how many sessions the splittable items get. Below
       earlier week, so two sessions this week beat one next week; above
       balance, so evening out the days never chops work into more pieces.
    6. balance: the fullest local day, as load / work-frame minutes, kept
       blocks included (a day with no work frame is left out)
    7. earlier in the frame: slots from the start of the work-frame
       occurrence (else the item window) holding each block's start

Partial placement (only when the full model is infeasible) takes two solves,
most important goal first (a lexicographic solve):
    1. Shrink: a separate model where every chunk is optional with a size
       variable, from 0 to its full size (a splittable item's sessions from
       0 or its shortest to its longest, adding up to at most its work). The
       score is the slots left out, then on a tie the current blocks moved or
       cut (stability), so new work doesn't push out work that already has
       its place, then the fewest sessions. A block keeps its start and loses
       slots from the end; the same (start, most slots) tables limit the size.
    2. Place: the ordinary model above, on the chunks cut to the sizes the
       first solve chose (left-out chunks dropped, sessions fixed at their
       chosen lengths), with its plan as a hint.
The first solve settles how much fits, the second scores where it goes.
Putting "slots left out" on top of the tiers in one model makes its weight
so large that the gap limit never stops the search: on an overfull sample
week that ran out the work limit twice over and still left out more.

Stopping is deterministic: one worker, a fixed seed, no wall-clock limit.
CP-SAT stops when it proves its plan is within `slack` of the best (the gap
limit), where slack is earliness_slack_min per flexible block, in slots.
Because of the weights above, only tier 7 can come out worse, and by at most
`slack` slots summed over the week. Proving the exact tier-7 optimum can take
minutes, since many arrangements tie in the tiers above. A deterministic
work limit is the backstop. Same input and same OR-Tools version, same plan.

A dependency holds between placed work, and against planned kept blocks
(locked, fixed). A dependent's work that is already done, out of order,
doesn't push its prerequisite's work before it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import cache
from uuid import UUID
from zoneinfo import ZoneInfo

from ortools.sat.python import cp_model

from mycal.model import Block, BlockStatus, Window
from mycal.problem import (
    Chunk,
    Problem,
    STAGE_B,
    SearchResult,
    TimePreference,
    ceil_slot,
    day_limit_min,
    floor_slot,
    kept_minutes_by_day,
    session_min,
    shrink_caps,
    slot_start,
    start_candidates,
)
from mycal.windows import day_capacity_min, work_frame_windows

Interval = tuple[int, int]


@dataclass(slots=True)
class BuiltModel:
    """The CP-SAT model for a problem: one start and size per chunk, and the slack in slots.

    `chunks` are the chunks in the model, in the order of `starts`. A chunk
    with no room at all is left out of a partial model, as is a splittable
    item's candidate session with no room. `sizes` holds a size variable for
    each chunk whose length is chosen, and the fixed length for the others.
    """

    model: cp_model.CpModel
    starts: list[cp_model.IntVar]
    slack: int
    chunks: list[Chunk] = field(default_factory=list)
    sizes: list[cp_model.LinearExprT] = field(default_factory=list)


def search(problem: Problem, partial: bool = False) -> SearchResult:
    """Return new blocks for every chunk, or no blocks if CP-SAT proves no arrangement fits.

    With `partial`, return blocks for as much of the work as fits, in two
    solves (see the module docstring), each with the full work limit. The
    status is FEASIBLE if either solve stopped before proving its answer.

    Raises RuntimeError if the work limit runs out before any arrangement is
    found, since that is not a proof of infeasibility.
    """
    hints: list[int] = []
    shrink_status = "OPTIMAL"
    if partial:
        problem, hints, shrink_status = _shrink(problem)
    elif problem.split_totals:
        sized = _size_sessions(problem)
        if sized is None:
            return SearchResult(None, "INFEASIBLE")
        problem, hints, shrink_status = sized
        try:
            return _place(problem, hints, shrink_status)
        except (_StageBFailed, RuntimeError):
            # Never expected: stage A's plan satisfies every constraint of stage B's model, so it
            # can't be infeasible, and with that plan as a full hint it can't come back empty.
            # Stage A's plan is valid in every hard constraint and scored in all but the lowest tier.
            return SearchResult(_blocks(problem, hints), "FEASIBLE", fallback=STAGE_B)
    try:
        return _place(problem, hints, shrink_status)
    except _StageBFailed:
        return SearchResult(None, "INFEASIBLE")


class _StageBFailed(Exception):
    """The placing solve proved no arrangement fits (or its model can't be built)."""


def _place(problem: Problem, hints: list[int], shrink_status: str) -> SearchResult:
    """Place fixed-size chunks with the full score, `hints` (if any) as each chunk's start.

    Raises _StageBFailed if no arrangement fits, and RuntimeError (from _run)
    if the work limit runs out with none found.
    """
    built = build_model(problem)
    if built is None:
        raise _StageBFailed
    if hints:
        built.model.clear_hints()  # stage 1's plan replaces the previous-start hints
        for start, hint in zip(built.starts, hints):
            built.model.add_hint(start, hint)

    solver, status = _run(built.model, problem.settings.work_limit, built.slack)
    if status == "INFEASIBLE":
        raise _StageBFailed
    sizes = [solver.value(size) for size in built.sizes]
    starts = [solver.value(start) for start in built.starts]
    placed = replace(problem, chunks=built.chunks)
    blocks = _blocks(placed, starts, sizes)
    return SearchResult(blocks, "FEASIBLE" if shrink_status == "FEASIBLE" else status)


def _blocks(problem: Problem, starts: list[int], sizes: list[int] | None = None) -> list[Block]:
    """A block per chunk of `problem` at its start (sizes default to the chunks' own); size 0 is left out."""
    slot_min = problem.settings.slot_min
    blocks = []
    for i, chunk in enumerate(problem.chunks):
        size = chunk.size if sizes is None else sizes[i]
        if size == 0:
            continue  # a splittable item's candidate session that isn't used
        blocks.append(
            Block(
                item_id=chunk.item_id,
                start=slot_start(starts[i], slot_min),
                end=slot_start(starts[i] + size, slot_min),
                id=chunk.block_id,
            )
        )
    return blocks


def _shrink(problem: Problem) -> tuple[Problem, list[int], str]:
    """Stage 1 of a partial search: the problem with each chunk cut to the length that fits, each start, and the status.

    Left-out chunks are dropped, and a splittable item's sessions become
    ordinary chunks of the lengths chosen. Equal-length chunks of one item get
    their starts in index order, which the full model's symmetry breaking
    requires.
    """
    built = build_model(problem, partial=True)
    assert built is not None  # a partial model always exists
    solver, status = _run(built.model, problem.settings.work_limit, gap=0)
    return (*_fixed_sizes(problem, built, solver), status)


def _size_sessions(problem: Problem) -> tuple[Problem, list[int], str] | None:
    """Stage A for a problem with splittable items: the problem with each session's length fixed, the starts, and the status.

    The full model without its lowest tier (earlier in the frame) picks how
    many sessions each splittable item gets and how long each is, exactly in
    every other tier. Stage B, the ordinary fixed-size model, then places them
    with the whole score, stage A's plan as its hint. Scored in one model, the
    optional variable-length sessions kept CP-SAT from closing the gap on the
    lowest tier: a real week with three splittable subtasks ran out its work
    limit (8s) where fixed sessions took 1.8s. None if no arrangement fits.
    """
    built = build_model(problem, earliness=False)
    if built is None:
        return None
    solver, status = _run(built.model, problem.settings.work_limit, gap=0)
    if status == "INFEASIBLE":
        return None
    return (*_fixed_sizes(problem, built, solver), status)


def _fixed_sizes(problem: Problem, built: BuiltModel, solver: cp_model.CpSolver) -> tuple[Problem, list[int]]:
    """The problem with every chunk at the length `solver` chose, and the starts it chose.

    Left-out chunks are dropped, and a splittable item's sessions become
    ordinary chunks. Equal-length chunks of one item get their starts in index
    order, which the full model's symmetry breaking requires.
    """
    slot_min = problem.settings.slot_min
    placed: list[tuple[Chunk, int]] = []
    for i, chunk in enumerate(built.chunks):
        size = solver.value(built.sizes[i])
        if size:
            item = problem.items[chunk.item_id]
            resized = replace(
                chunk, size=size, candidates=start_candidates(item, size, slot_min), min_size=None, previous_size=None
            )
            placed.append((resized, solver.value(built.starts[i])))
    groups: dict[tuple[UUID, int], list[int]] = defaultdict(list)
    for k, (chunk, _) in enumerate(placed):
        groups[(chunk.item_id, chunk.size)].append(k)
    starts = [start for _, start in placed]
    for members in groups.values():
        for k, start in zip(members, sorted(starts[k] for k in members)):
            starts[k] = start
    return replace(problem, chunks=[chunk for chunk, _ in placed], split_totals={}), starts


def _run(model: cp_model.CpModel, work_limit: float, gap: int) -> tuple[cp_model.CpSolver, str]:
    """Solve deterministically (one worker, fixed seed, work limit); return the solver and its status name.

    Raises RuntimeError when it stops with no arrangement and no proof that none exists.
    """
    solver = cp_model.CpSolver()
    solver.parameters.max_deterministic_time = work_limit
    solver.parameters.absolute_gap_limit = gap
    solver.parameters.num_workers = 1  # deterministic: same week, same schedule
    solver.parameters.random_seed = 0
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE, cp_model.INFEASIBLE):
        raise RuntimeError(
            f"CP-SAT found no arrangement within work_limit {work_limit} (status {solver.status_name(status)})"
        )
    return solver, solver.status_name(status)


@dataclass(slots=True)
class _Vars:
    """The variables of the chunks in a model, by chunk index."""

    starts: list[cp_model.IntVar] = field(default_factory=list)
    sizes: list[cp_model.LinearExprT] = field(default_factory=list)  # a variable, or the fixed size
    present: list[cp_model.IntVar | None] = field(default_factory=list)  # None: always placed
    days: list[dict[date, cp_model.IntVar]] = field(default_factory=list)
    loads: list[dict[date, cp_model.LinearExprT]] = field(default_factory=list)  # slots on each day


def build_model(problem: Problem, partial: bool = False, earliness: bool = True) -> BuiltModel | None:
    """Variables, hard constraints and score for a problem, or None if some work has nowhere to go.

    Without `earliness`, the score leaves out its lowest tier (stage A of a
    problem with splittable items).

    A partial model (stage 1 of a partial search) is never None, since a
    chunk with no room is left out of it, and its only score is the slots
    left unplaced.
    """
    chunks = problem.chunks
    items = problem.items
    settings = problem.settings
    slot_min = settings.slot_min
    zone = ZoneInfo(settings.timezone)

    @cache
    def local_day(slot: int) -> date:
        return slot_start(slot, slot_min).astimezone(zone).date()

    busy: list[Interval] = []
    kept_by_item: dict[UUID, list[Interval]] = defaultdict(list)
    planned_by_item: dict[UUID, list[Interval]] = defaultdict(list)  # kept blocks still planned (locked, fixed)
    kept_days: dict[UUID, set[date]] = defaultdict(set)
    for block in problem.pinned:
        interval = (floor_slot(block.start, slot_min), ceil_slot(block.end, slot_min))
        busy.append(interval)
        kept_by_item[block.item_id].append(interval)
        if block.status is BlockStatus.PLANNED:
            planned_by_item[block.item_id].append(interval)
        if session_min(block) > 0:
            kept_days[block.item_id].add(local_day(interval[0]))

    dependents: dict[UUID, list[UUID]] = defaultdict(list)
    for item in items.values():
        for dep in item.depends_on:
            dependents[dep].append(item.id)

    def allowed(chunk: Chunk, start: int, size: int | None = None) -> bool:
        """Checks against fixed things only: kept blocks and their days."""
        end = start + (chunk.size if size is None else size)
        item = items[chunk.item_id]
        if any(a < end and start < b for a, b in busy):
            return False
        if any(b > start for dep in item.depends_on for _, b in kept_by_item[dep]):
            return False
        if any(a < end for later in dependents[chunk.item_id] for a, _ in planned_by_item[later]):
            return False
        return not (item.one_block_per_day and local_day(start) in kept_days[chunk.item_id])

    def room(chunk: Chunk, start: int, cap: int) -> int:
        """The most slots, up to `cap`, the chunk can hold from `start` around kept blocks."""
        if not allowed(chunk, start, 1):
            return 0
        end = start + cap
        for a, _ in busy:
            if start < a < end:
                end = a
        for later in dependents[chunk.item_id]:
            for a, _ in planned_by_item[later]:
                end = min(end, max(a, start))
        return end - start

    def sized(chunk: Chunk) -> bool:
        """Whether the model picks this chunk's length: every chunk in a partial model, a splittable item's always."""
        return partial or chunk.flexible

    # Start slots per chunk. A chunk whose length is picked also knows the most slots each start can hold.
    domains: list[list[int]] = []
    caps: list[dict[int, int]] = []
    for chunk in chunks:
        item = items[chunk.item_id]
        if sized(chunk):
            if chunk.flexible:
                smallest = chunk.min_size or 1
                fit = shrink_caps(item, chunk.size, slot_min, smallest)
            else:
                smallest = chunk.size if item.keep_length else 1
                fit = shrink_caps(item, chunk.size, slot_min)
            cap = {s: r for s, c in fit.items() if (r := room(chunk, s, c)) >= smallest}
            caps.append(cap)
            domains.append(list(cap))
        else:
            caps.append({})
            domains.append([s for s in chunk.candidates if allowed(chunk, s)])
    kept_indexes = []
    for i, chunk in enumerate(chunks):
        if domains[i]:
            kept_indexes.append(i)
        elif not sized(chunk):
            return None  # a fixed chunk with nowhere to go
    chunks = [chunks[i] for i in kept_indexes]
    domains = [domains[i] for i in kept_indexes]
    caps = [caps[i] for i in kept_indexes]
    if not partial and any(not any(c.item_id == item_id for c in chunks) for item_id in problem.split_totals):
        return None  # a splittable item with no room for even one session
    if not partial and _overloaded(chunks, domains, caps, problem.split_totals):
        return None

    model = cp_model.CpModel()
    v = _Vars()
    intervals: list[cp_model.IntervalVar] = []

    for i, chunk in enumerate(chunks):
        values = domains[i]
        item = items[chunk.item_id]
        start = model.new_int_var_from_domain(cp_model.Domain.from_values(values), f"start_{i}")
        v.starts.append(start)
        if sized(chunk):
            if chunk.flexible:
                lengths = [0, *range(chunk.min_size or 1, chunk.size + 1)]
            elif item.keep_length:
                lengths = [0, chunk.size]  # don't shorten sessions: the size is all or nothing
            else:
                lengths = list(range(chunk.size + 1))
            size = model.new_int_var_from_domain(cp_model.Domain.from_values(lengths), f"size_{i}")
            cap = model.new_int_var(1, chunk.size, f"cap_{i}")
            model.add_allowed_assignments([start, cap], list(caps[i].items()))
            model.add(size <= cap)
            is_present = model.new_bool_var(f"present_{i}")
            model.add(size >= 1).only_enforce_if(is_present)
            model.add(size == 0).only_enforce_if(~is_present)
            end = model.new_int_var(min(values), max(values) + chunk.size, f"end_{i}")
            intervals.append(model.new_optional_interval_var(start, size, end, is_present, f"block_{i}"))
            v.sizes.append(size)
            v.present.append(is_present)
        else:
            intervals.append(model.new_fixed_size_interval_var(start, chunk.size, f"block_{i}"))
            v.sizes.append(chunk.size)
            v.present.append(None)

        by_day: dict[date, list[int]] = defaultdict(list)
        for s in values:
            by_day[local_day(s)].append(s)
        days: dict[date, cp_model.IntVar] = {}
        for day, day_values in by_day.items():
            on_day = model.new_bool_var(f"chunk_{i}_on_{day}")
            model.add_linear_expression_in_domain(
                start, cp_model.Domain.from_values(day_values)
            ).only_enforce_if(on_day)
            days[day] = on_day
        day_load: dict[date, cp_model.LinearExprT] = {}
        present = v.present[i]
        if present is not None:
            model.add(sum(days.values()) == present)  # a left-out chunk is on no day
            for day, on_day in days.items():
                on_day_size = model.new_int_var(0, chunk.size, f"chunk_{i}_size_on_{day}")
                model.add(on_day_size <= chunk.size * on_day)
                day_load[day] = on_day_size
            model.add(sum(day_load.values()) == v.sizes[i])
        else:
            model.add_exactly_one(days.values())
            day_load = {day: chunk.size * on_day for day, on_day in days.items()}
        v.days.append(days)
        v.loads.append(day_load)

    model.add_no_overlap(intervals)

    def when_present(*indexes: int) -> list[cp_model.IntVar]:
        """Enforcement literals: a constraint between chunks holds only if all of them are placed."""
        return [p for k in indexes if (p := v.present[k]) is not None]

    chunks_of: dict[UUID, list[int]] = defaultdict(list)
    for i, chunk in enumerate(chunks):
        chunks_of[chunk.item_id].append(i)

    for item_id, mine in chunks_of.items():
        item = items[item_id]
        # Dependencies between chunks: start after every chunk of each dependency ends.
        for dep in item.depends_on:
            for i in mine:
                for j in chunks_of.get(dep, []):
                    model.add(v.starts[i] >= v.starts[j] + v.sizes[j]).only_enforce_if(when_present(i, j))
        # Symmetry breaking: equal-size chunks of one item (and a splittable item's candidate
        # sessions, which all share one size range) start in index order, and when chunks can be
        # left out, an earlier one is placed if a later one is.
        for i, j in zip(mine, mine[1:]):
            if chunks[i].size == chunks[j].size:
                model.add(v.starts[i] < v.starts[j]).only_enforce_if(when_present(i, j))
                p_i, p_j = v.present[i], v.present[j]
                if p_i is not None and p_j is not None:
                    model.add_implication(p_j, p_i)
        if item.one_block_per_day:
            for day in {d for i in mine for d in v.days[i]}:
                model.add_at_most_one(v.days[i][day] for i in mine if day in v.days[i])

    # A splittable item's sessions hold its remaining work: all of it, or in a partial model at most all.
    for item_id, total in problem.split_totals.items():
        mine = [i for i in chunks_of.get(item_id, []) if chunks[i].flexible]
        if not mine:
            continue  # partial only: no room for any of it
        placed_total = sum(v.sizes[i] for i in mine)
        if partial:
            model.add(placed_total <= total)
        else:
            model.add(placed_total == total)
            for i in mine[: -(-total // chunks[mine[0]].size)]:
                present = v.present[i]
                assert present is not None
                model.add(present == 1)  # at least the fewest sessions that can hold it

    # Daily limits: placed minutes on a day fit in what kept blocks leave free.
    # If kept blocks alone are over, nothing more goes there (not infeasible).
    kept_min = kept_minutes_by_day(problem.pinned, settings.timezone)
    for day in {d for vars_ in v.days for d in vars_}:
        limit = day_limit_min(problem.daily_limits, day)
        if limit is not None:
            placed = sum(load[day] for load in v.loads if day in load)
            model.add(slot_min * placed <= max(0, limit - kept_min[day]))

    if partial:
        # Fewest slots left out, and on a tie, fewest current blocks moved or cut,
        # so new work never pushes out work that already has its place. Weighting
        # unplaced slots by (blocks that could move + 1) keeps them first.
        moved = []
        for i, chunk in enumerate(chunks):
            if chunk.previous_start is None:
                continue
            old_size = chunk.previous_size if chunk.flexible else chunk.size
            model.add_hint(v.starts[i], chunk.previous_start)
            if old_size is not None:
                model.add_hint(v.sizes[i], old_size)
            stays = model.new_bool_var(f"stays_{i}")
            model.add(v.starts[i] == chunk.previous_start).only_enforce_if(stays)
            model.add(v.sizes[i] == (old_size or 0)).only_enforce_if(stays)
            moved.append(1 - stays)
        unplaced: list[cp_model.LinearExprT] = [
            chunk.size - v.sizes[i] for i, chunk in enumerate(chunks) if not chunk.flexible
        ]
        for item_id, total in problem.split_totals.items():
            unplaced.append(total - sum(v.sizes[i] for i in chunks_of.get(item_id, []) if chunks[i].flexible))
        # Then, on a tie, fewest sessions of splittable items, so an hour that fits isn't two halves.
        sessions = [p for chunk, p in zip(chunks, v.present) if chunk.flexible and p is not None]
        w_moved = len(sessions) + 1
        w_unplaced = (len(moved) + 1) * w_moved
        model.minimize(w_unplaced * sum(unplaced) + w_moved * sum(moved) + sum(sessions))
        return BuiltModel(model, v.starts, 0, chunks, v.sizes)
    slack = _add_score(model, problem, chunks, v, chunks_of, busy, local_day, earliness)
    return BuiltModel(model, v.starts, slack, chunks, v.sizes)


def _overloaded(
    chunks: list[Chunk], domains: list[list[int]], caps: list[dict[int, int]], split_totals: dict[UUID, int]
) -> bool:
    """Whether some work can't fit before its last slot, by counting slots alone (no search).

    Each piece of work (a fixed chunk, or a splittable item's whole total) may
    only use the free slots its starts reach. Taken in order of the last slot
    each can use, the work so far must fit in the union of the slots it can
    use. Failing that proves the full model infeasible. This matters for
    splittable items: their sessions are optional with variable lengths, so
    CP-SAT's own overlap reasoning counts them as 0 slots until placed, and on
    an overfull week it can run out its work limit without proving anything.
    """
    regions: dict[UUID | int, set[int]] = {}
    demand: dict[UUID | int, int] = {}
    for i, chunk in enumerate(chunks):
        key: UUID | int = chunk.item_id if chunk.flexible else i
        reach = regions.setdefault(key, set())
        for s in domains[i]:
            reach.update(range(s, s + (caps[i][s] if caps[i] else chunk.size)))
        demand[key] = split_totals[chunk.item_id] if chunk.flexible else chunk.size
    used: set[int] = set()
    needed = 0
    for key in sorted(regions, key=lambda k: max(regions[k], default=0)):
        used |= regions[key]
        needed += demand[key]
        if needed > len(used):
            return True
    return False


def _add_score(
    model: cp_model.CpModel,
    problem: Problem,
    chunks: list[Chunk],
    v: _Vars,
    chunks_of: dict[UUID, list[int]],
    busy: list[Interval],
    local_day: Callable[[int], date],
    earliness: bool = True,
) -> int:
    """Add the seven score terms (six without `earliness`), minimize them in priority order, and return the slack in slots."""
    slot_min = problem.settings.slot_min
    zone = ZoneInfo(problem.settings.timezone)

    # 1. Stability: a chunk is "moved" unless it starts where its old block did (and a
    #    splittable item's session keeps its old length too, and stays placed).
    moved: list[cp_model.LinearExprT] = []
    for i, chunk in enumerate(chunks):
        if chunk.previous_start is None:
            continue
        model.add_hint(v.starts[i], chunk.previous_start)
        present = v.present[i]
        if present is None:
            is_moved = model.new_bool_var(f"moved_{i}")
            model.add(v.starts[i] == chunk.previous_start).only_enforce_if(~is_moved)
            moved.append(is_moved)
            continue
        if chunk.previous_size is not None:
            model.add_hint(v.sizes[i], chunk.previous_size)
        stays = model.new_bool_var(f"stays_{i}")
        model.add(v.starts[i] == chunk.previous_start).only_enforce_if(stays)
        model.add(v.sizes[i] == (chunk.previous_size or 0)).only_enforce_if(stays)
        model.add_implication(stays, present)
        moved.append(1 - stays)

    # 2. Spread: per item and day, new blocks beyond the first. A day that already
    #    has a kept block of the item makes every new block there an extra; the
    #    kept blocks' own extras are a constant, so they're left out. That keeps
    #    `extra` within 0..len(on_day), which the tier weights assume.
    kept_count: dict[tuple[UUID, date], int] = defaultdict(int)
    for block in problem.pinned:
        kept_count[(block.item_id, block.start.astimezone(zone).date())] += 1
    extras = []
    for item_id, mine in chunks_of.items():
        if problem.items[item_id].one_block_per_day:
            continue  # already at most one per day
        for day in {d for i in mine for d in v.days[i]}:
            on_day = [v.days[i][day] for i in mine if day in v.days[i]]
            free = 0 if kept_count[(item_id, day)] else 1  # new blocks allowed before one is extra
            if len(on_day) <= free:
                continue
            extra = model.new_int_var(0, len(on_day), f"extra_{item_id}_{day}")
            model.add(extra >= sum(on_day) - free)
            extras.append(extra)

    # 3. Preferences: weighted soft constraints.
    times, max_times = _time_preference_penalties(model, problem, chunks, v)
    rests, max_rests = _rest_penalties(model, problem, chunks, v.days, chunks_of)
    preferences, max_preferences = times + rests, max_times + max_rests

    # 4. Earlier week: a chunk's slots on day d cost d's week number, counted from
    #    the Monday of the earliest day any chunk could start on. Linear in the
    #    per-day loads, like balance. Every day of that first week costs nothing.
    later, max_later = _later_week_penalty(chunks, v.days, v.loads)

    # 5. Fewer sessions: candidate sessions of splittable items that are placed.
    sessions = [p for chunk, p in zip(chunks, v.present) if chunk.flexible and p is not None]

    # 6. Balance: the fullest day, in thousandths of that day's work-frame minutes.
    #    "fullest >= load / capacity" is a division, but capacity is a constant per
    #    day, so it multiplies out to the linear "fullest * capacity >= 1000 * load".
    #    Days with no work-frame time have no capacity and are left out.
    days = {d for vars_ in v.days for d in vars_}
    kept_load: dict[date, int] = defaultdict(int)
    for a, b in busy:
        kept_load[local_day(a)] += b - a
    capacity = {day: day_capacity_min(problem.work_frames, day, problem.settings.timezone) for day in days}
    total_min = (sum(c.size for c in chunks) + sum(kept_load.values())) * slot_min
    smallest = min((c for c in capacity.values() if c > 0), default=0)
    max_fullest = 1000 * total_min // smallest + 1 if smallest else 0
    fullest = model.new_int_var(0, max_fullest, "fullest_day")
    for day in days:
        if capacity[day] == 0:
            continue
        load = sum(loads[day] for loads in v.loads if day in loads)
        model.add(fullest * capacity[day] >= 1000 * slot_min * (load + kept_load[day]))

    # 7. Earlier in the frame: slots from the start of the work-frame occurrence
    #    holding each start, so a 12pm to 2am frame prefers 12pm over 12am. The
    #    whole occurrence counts, even the part before the planning week, and a
    #    start outside every frame counts from the start of its item window.
    #    The anchor changes from frame to frame, so "start minus anchor" is not
    #    linear; a table constraint lists the allowed (start, offset) pairs. A
    #    candidate session that isn't placed counts nothing.
    all_starts = [s for c in chunks for s in c.candidates] if earliness else []
    frames: list[Interval] = []
    if all_starts:
        first, last = local_day(min(all_starts)), local_day(max(all_starts))
        frames = _spans(
            [w for f in problem.work_frames for w in work_frame_windows(f, first - timedelta(days=1), last)],
            slot_min,
        )
    offsets = []
    max_offset_total = 0
    for i, chunk in enumerate(chunks if earliness else []):
        own = _spans(problem.items[chunk.item_id].windows, slot_min)
        pairs = [(s, s - _anchor_of(s, frames, own)) for s in chunk.candidates]
        max_offset = max(o for _, o in pairs)
        max_offset_total += max_offset
        offset = model.new_int_var(0, max_offset, f"offset_{i}")
        model.add_allowed_assignments([v.starts[i], offset], pairs)
        present = v.present[i]
        if present is None:
            offsets.append(offset)
            continue
        counted = model.new_int_var(0, max_offset, f"counted_offset_{i}")
        model.add(counted == offset).only_enforce_if(present)
        model.add(counted == 0).only_enforce_if(~present)
        offsets.append(counted)

    # Only blocks with a choice of start can come out later than optimal. Without the
    # earliness tier there is nothing to be slack about: every tier is solved exactly.
    flexible = sum(1 for chunk in chunks if len(chunk.candidates) > 1)
    slack = flexible * problem.settings.earliness_slack_min // slot_min if earliness else 0
    w_offset, w_balance, w_sessions, w_later, w_preferences, w_spread, w_stability = tier_weights(
        [max_offset_total, max_fullest, len(sessions), max_later, max_preferences, len(chunks), len(moved)], slack
    )
    model.minimize(
        w_stability * sum(moved)
        + w_spread * sum(extras)
        + w_preferences * preferences
        + w_later * later
        + w_sessions * sum(sessions)
        + w_balance * fullest
        + w_offset * sum(offsets)
    )
    return slack


def tier_weights(max_totals: list[int], slack: int) -> list[int]:
    """Weights for score tiers given lowest first, with each tier's largest possible total.

    The lowest tier gets weight 1. Every other tier's weight is the most all
    lower tiers can add up to, plus `slack`, plus one. So being 1 worse in a
    tier costs more than any gain below it plus the slack, and a plan within
    `slack` of the best can only differ in the lowest tier.
    """
    weights: list[int] = []
    lower_total = 0
    for max_total in max_totals:
        weight = lower_total + slack + 1 if weights else 1
        weights.append(weight)
        lower_total += weight * max_total
    return weights


def _time_preference_penalties(
    model: cp_model.CpModel, problem: Problem, chunks: list[Chunk], v: _Vars
) -> tuple[cp_model.LinearExprT, int]:
    """Sum of each chunk's preference penalty, and the most it can add up to.

    A chunk's penalty depends only on its start (and, when its length is
    chosen, its length), so like the offsets it is a table of (start,
    penalty) or (start, length, penalty) rows worked out ahead of time. A
    length of 0 (left out) costs nothing.
    """
    slot_min = problem.settings.slot_min
    inside = [
        {t for a, b in _spans(list(pref.windows), slot_min) for t in range(a, b)}
        for pref in problem.preferences
    ]
    penalties: list[cp_model.IntVar] = []
    bound = 0
    for i, chunk in enumerate(chunks):
        item = problem.items[chunk.item_id]
        mine = [(p, inside[k]) for k, p in enumerate(problem.preferences) if p.target.matches(item)]
        if not mine:
            continue
        if v.present[i] is None:
            pairs = [(s, _preference_cost(s, chunk.size, mine)) for s in chunk.candidates]
            top = max(cost for _, cost in pairs)
            if top == 0:
                continue
            penalty = model.new_int_var(0, top, f"preference_{i}")
            model.add_allowed_assignments([v.starts[i], penalty], pairs)
        else:
            lengths = range(chunk.size + 1)
            rows = [(s, n, _preference_cost(s, n, mine)) for s in chunk.candidates for n in lengths]
            top = max(cost for _, _, cost in rows)
            if top == 0:
                continue
            penalty = model.new_int_var(0, top, f"preference_{i}")
            model.add_allowed_assignments([v.starts[i], v.sizes[i], penalty], rows)
        penalties.append(penalty)
        bound += top
    return sum(penalties), bound


def _later_week_penalty(
    chunks: list[Chunk],
    day_vars: list[dict[date, cp_model.IntVar]],
    loads: list[dict[date, cp_model.LinearExprT]],
) -> tuple[cp_model.LinearExprT, int]:
    """Sum of slots times week number over chunks' start days, and the most it can add up to."""
    all_days = [day for vars_ in day_vars for day in vars_]
    if not all_days:
        return 0, 0
    first = min(all_days)
    monday = first - timedelta(days=first.weekday())
    terms: list[cp_model.LinearExprT] = []
    bound = 0
    for chunk, load in zip(chunks, loads):
        weeks = {day: (day - monday).days // 7 for day in load}
        terms += [week * load[day] for day, week in weeks.items() if week]
        bound += max(weeks.values(), default=0) * chunk.size
    return sum(terms), bound


def _rest_penalties(
    model: cp_model.CpModel,
    problem: Problem,
    chunks: list[Chunk],
    day_vars: list[dict[date, cp_model.IntVar]],
    chunks_of: dict[UUID, list[int]],
) -> tuple[cp_model.LinearExprT, int]:
    """Weighted cost of session pairs that sit too few days apart.

    One boolean per pair of sessions. For every pair of days that would be too
    close, "chunk i on day d and chunk j on day e" implies the boolean, written
    as the clause (not d) or (not e) or too_close. Minimizing keeps the boolean
    false unless some close pair really happens. A kept session is a fixed day.
    A splittable item's session counts at its shortest length, since its
    length isn't known ahead of time (and one left out is on no day).
    """
    zone = ZoneInfo(problem.settings.timezone)
    slot_min = problem.settings.slot_min
    terms: list[cp_model.LinearExprT] = []
    bound = 0

    def nominal(chunk: Chunk) -> int:
        return chunk.min_size if chunk.min_size is not None else chunk.size

    for r, rest in enumerate(problem.rests):
        for item_id, mine in chunks_of.items():
            if not rest.target.matches(problem.items[item_id]):
                continue
            kept = [
                (b.start.astimezone(zone).date(), max(1, session_min(b) // slot_min))
                for b in problem.pinned
                if b.item_id == item_id and session_min(b) > 0
            ]
            for a, i in enumerate(mine):
                size_i = nominal(chunks[i])
                others = [(day_vars[j], nominal(chunks[j])) for j in mine[a + 1 :]]
                others += [({day: None}, size) for day, size in kept]
                for days_j, size_j in others:
                    close = [
                        (d, e)
                        for d in day_vars[i]
                        for e in days_j
                        if abs((d - e).days) <= rest.min_gap_days
                    ]
                    if not close:
                        continue
                    too_close = model.new_bool_var(f"rest_{r}_{i}_{len(terms)}")
                    for d, e in close:
                        literals = [~day_vars[i][d], too_close]
                        if days_j[e] is not None:
                            literals.append(~days_j[e])
                        model.add_bool_or(literals)
                    cost = rest.weight * min(size_i, size_j)
                    terms.append(cost * too_close)
                    bound += cost
    return sum(terms), bound


def _preference_cost(start: int, size: int, prefs: list[tuple[TimePreference, set[int]]]) -> int:
    """Weighted slots of [start, start + size) on the wrong side of each preference."""
    cost = 0
    for pref, inside in prefs:
        hits = sum(1 for t in range(start, start + size) if t in inside)
        cost += pref.weight * (hits if pref.avoid else size - hits)
    return cost


def _spans(windows: list[Window], slot_min: int) -> list[Interval]:
    """Each window as (first start slot, end slot), sorted by start."""
    return sorted((ceil_slot(w.start, slot_min), floor_slot(w.end, slot_min)) for w in windows)


def _anchor_of(slot: int, frames: list[Interval], own: list[Interval]) -> int:
    """First slot of the earliest frame occurrence holding `slot`, else of its item window."""
    for a, b in frames + own:
        if a <= slot < b:
            return a
    return slot
