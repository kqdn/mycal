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
from datetime import datetime
from uuid import UUID

from mycal import checkins, store
from mycal.store import Connection
from mycal.model import Block, BlockStatus, FlexPreset, Item, OnMiss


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


def subtask_progress(subtask: Item, estimate_min: int, blocks: list[Block], moment: datetime) -> SubtaskProgress:
    """How far along a subtask is. `estimate_min` is its whole work, read through effective_item."""
    mine = [b for b in blocks if b.item_id == subtask.id]
    done_min = sum(b.actual_min or 0 for b in mine if b.status in (BlockStatus.DONE, BlockStatus.PARTIAL))
    done = estimate_min > 0 and done_min >= estimate_min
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
    )
