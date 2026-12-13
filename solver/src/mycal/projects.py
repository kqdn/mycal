"""Projects (Milestone 10).

Not part of the solver: a caller, like checkins.py. A project is an Item with
the PROJECT preset: a title and a deadline, and no work of its own. Its
subtasks are ordinary "before a deadline" items whose parent_id is the
project, so the solver plans them like any other item and never sees the
project (store.list_items leaves projects out).

A subtask is due when the project is, unless it was given an earlier
deadline. The project keeps the subtasks' order in preset_params["order"],
and with preset_params["in_order"] each subtask depends on the one before it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from mycal import checkins, store
from mycal.store import Connection
from mycal.model import MISSABLE, Block, BlockStatus, FlexPreset, Item, OnMiss
from mycal.problem import covered_min, session_min


def project_item(title: str, deadline: datetime, in_order: bool) -> Item:
    return Item(title, FlexPreset.PROJECT, deadline=deadline, preset_params={"in_order": in_order, "order": []})


def in_order(project: Item) -> bool:
    return bool(project.preset_params.get("in_order", False))


def subtask_item(
    project: Item,
    title: str,
    estimate_min: int,
    max_chunk_min: int | None,
    deadline: datetime | None,
    min_chunk_min: int | None = None,
) -> Item:
    """A subtask: work before the project's deadline, or an earlier one of its own. Checkable, rescheduled if missed.

    With `min_chunk_min` (and `max_chunk_min`) it is splittable: the planner picks its sessions,
    each from the shortest to the longest.
    """
    assert project.deadline is not None
    due = project.deadline if deadline is None else min(deadline, project.deadline)
    return Item(
        title,
        FlexPreset.BEFORE_DEADLINE,
        estimate_min=estimate_min,
        max_chunk_min=max_chunk_min,
        min_chunk_min=min_chunk_min,
        deadline=due,
        parent_id=project.id,
        checkable=True,
        on_miss=OnMiss.RESCHEDULE,
    )


def ordered(project: Item, subtasks: list[Item]) -> list[Item]:
    """The subtasks in the project's order. Ones it doesn't list yet come last, in the order added."""
    position = {UUID(str(i)): n for n, i in enumerate(project.preset_params.get("order", []))}
    return sorted(subtasks, key=lambda s: position.get(s.id, len(position)))


def with_order(project: Item, subtasks: list[Item]) -> Item:
    """The project listing exactly these subtasks, in this order."""
    return replace(project, preset_params=project.preset_params | {"order": [str(s.id) for s in subtasks]})


def chained(project: Item, subtasks: list[Item], removed: set[UUID] | None = None) -> list[Item]:
    """The subtasks (in order) with dependencies to match: each after the one before it when the
    project runs in order, else none between them. Other dependencies are kept, except on `removed`
    subtasks (ones being deleted)."""
    ids = {s.id for s in subtasks} | (removed or set())
    result = []
    for n, subtask in enumerate(subtasks):
        others = [d for d in subtask.depends_on if d not in ids]
        before = [subtasks[n - 1].id] if in_order(project) and n > 0 else []
        result.append(replace(subtask, depends_on=others + before))
    return result


def tidy(conn: Connection, project_id: UUID) -> None:
    """Store the project's order and its subtasks' dependencies as its current subtasks call for.

    Called after any change to a project or its subtasks (adding, deleting, a new order).
    """
    project = store.get_item(conn, project_id)
    if project is None or project.flex_preset is not FlexPreset.PROJECT:
        return
    subtasks = ordered(project, store.list_subtasks(conn, project_id))
    store.put_item(conn, with_order(project, subtasks))
    for subtask in chained(project, subtasks):
        store.put_item(conn, subtask)


def moved_deadline(subtask: Item, old: datetime | None, new: datetime) -> datetime | None:
    """A subtask's deadline after its project's moves from `old` to `new`: it follows the project
    unless it had an earlier one of its own, and is never later than the project's."""
    if subtask.deadline is None or subtask.deadline == old:
        return new
    return min(subtask.deadline, new)


@dataclass(slots=True)
class SubtaskProgress:
    done_min: int  # minutes done (done and partly done sessions)
    done: bool  # all its work is done
    next_block: Block | None  # its next session that hasn't ended
    check_in_block: Block | None  # its earliest session waiting for a check-in (or an Ask choice)
    # The session its row opens the check-in for: check_in_block, else its latest session the 4-hour rule
    # counted as unanswered (answered late, as from a notification). None when there's nothing to answer.
    answerable_block: Block | None = None
    # Minutes of missed sessions answered with Skip. The planner counts them as covered and never places
    # them again, so while it isn't done the page says they aren't placed and the project is at risk.
    skipped_min: int = 0


def skipped_min(item_id: UUID, blocks: list[Block]) -> int:
    """The missed part of the item's sessions that were skipped: their length beyond what was done."""
    return sum(
        covered_min(b) - session_min(b)
        for b in blocks
        if b.item_id == item_id and b.status in MISSABLE and b.missed_action is OnMiss.SKIP
    )


def subtask_progress(subtask: Item, estimate_min: int, blocks: list[Block], moment: datetime) -> SubtaskProgress:
    """How far along a subtask is. `estimate_min` is its whole work, read through effective_item."""
    mine = [b for b in blocks if b.item_id == subtask.id]
    done_min = sum(b.actual_min or 0 for b in mine if b.status in (BlockStatus.DONE, BlockStatus.PARTIAL))
    # Marked done counts as all of it; sessions that already hold all the work count as done too.
    done = subtask.completed_at is not None or (estimate_min > 0 and done_min >= estimate_min)
    upcoming = sorted((b for b in mine if b.status is BlockStatus.PLANNED and b.end > moment), key=lambda b: b.start)
    waiting = sorted(
        (b for b in mine if checkins.awaits_check_in(b, subtask, moment) or checkins.awaits_choice(b)),
        key=lambda b: (b.end, str(b.id)),
    )
    unanswered = sorted((b for b in mine if b.status is BlockStatus.UNANSWERED), key=lambda b: (b.end, str(b.id)))
    check_in = waiting[0] if waiting else None
    late = unanswered[-1] if unanswered and subtask.checkable and not done else None
    return SubtaskProgress(
        done_min,
        done,
        upcoming[0] if upcoming else None,
        check_in,
        check_in or late,
        0 if done else skipped_min(subtask.id, blocks),
    )


# Completion (Part B). Nothing here solves: completing frees time, and the page offers to fill it.

Interval = tuple[datetime, datetime]


def sessions_ahead(item_id: UUID, blocks: list[Block], moment: datetime) -> list[Block]:
    """The item's planned sessions that haven't started, in start order."""
    return sorted((b for b in blocks if b.item_id == item_id and b.status is BlockStatus.PLANNED and b.start > moment), key=lambda b: b.start)


def complete(subtask: Item, blocks: list[Block], moment: datetime) -> tuple[Item, list[Block]]:
    """The subtask marked done now, and its sessions ahead, which go. Started and past ones stay as history,
    and since it is done, its past ones stop waiting for a check-in (checkins.awaits_check_in)."""
    return replace(subtask, completed_at=moment), sessions_ahead(subtask.id, blocks, moment)


def finished_by_sessions(subtask: Item, estimate_min: int, blocks: list[Block]) -> bool:
    """Whether its sessions now hold all its work and none is still planned, so it is done as a whole.

    Checked after a session is checked off: the last one completes the subtask. `estimate_min` is its
    whole work, read through effective_item.
    """
    mine = [b for b in blocks if b.item_id == subtask.id]
    done_min = sum(b.actual_min or 0 for b in mine if b.status in (BlockStatus.DONE, BlockStatus.PARTIAL))
    return estimate_min > 0 and done_min >= estimate_min and not any(b.status is BlockStatus.PLANNED for b in mine)


def trim_sessions(
    sessions: list[Block], keep_min: int, shortest_min: int | None, slot_min: int
) -> tuple[list[Block], list[Block]]:
    """Cut sessions ahead (in start order) down to `keep_min` minutes in all: (shortened, removed).

    After Log time lowers the work left. The latest go first, whole, then the last one kept is
    shortened from its end, on the slot grid. A splittable item's session never goes below its
    shortest (`shortest_min`), so it may keep a little more than `keep_min`; when that is all
    that's left, one session holds just the remainder. The next re-plan sizes them properly.
    """
    total = sum(_minutes(b) for b in sessions)
    excess = total - keep_min
    shortened: list[Block] = []
    removed: list[Block] = []
    kept = list(sessions)
    while excess > 0 and kept:
        last = kept[-1]
        length = _minutes(last)
        if length <= excess:
            removed.append(kept.pop())
            excess -= length
            continue
        new = -(-(length - excess) // slot_min) * slot_min
        if shortest_min is not None and len(kept) > 1:
            new = max(new, min(shortest_min, length))
        if new < length:
            shortened.append(replace(last, end=last.start + timedelta(minutes=new)))
        break
    return shortened, removed


def freed_intervals(gone: list[Block], moment: datetime) -> list[Interval]:
    """The time `gone` sessions held from now on, merged where they touch, in order."""
    spans = sorted((max(b.start, moment), b.end) for b in gone if b.end > moment)
    merged: list[Interval] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def next_to_pull(subtasks: list[Item], blocks: list[Block], after: datetime) -> Item | None:
    """What to offer for freed time: the first subtask in the project's order (`subtasks`, as stored
    now) that isn't done and has a planned session starting at or after `after`. That can be the one
    just checked off, when a later session of it is left."""
    for subtask in subtasks:
        if subtask.completed_at is not None:
            continue
        if any(b.item_id == subtask.id and b.status is BlockStatus.PLANNED and b.start >= after for b in blocks):
            return subtask
    return None


def _minutes(block: Block) -> int:
    return (block.end - block.start) // timedelta(minutes=1)
