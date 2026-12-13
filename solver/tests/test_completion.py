"""Completion per session and per subtask (Part B): the logic under the API, on small made-up days."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from mycal import Block, BlockStatus, FlexPreset, Item, OnMiss, SolverSettings, WorkFrame, checkins, projects
from mycal.checkins import CHECK_IN_GRACE
from mycal.planner import effective_item

LA = "America/Los_Angeles"
ZONE = ZoneInfo(LA)
SETTINGS = SolverSettings(LA)
FRAMES = [WorkFrame("Weekdays", [0, 1, 2, 3, 4], time(9), time(18), LA)]


def local(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=ZONE).astimezone(UTC)


PROJECT = Item("Project 3", FlexPreset.PROJECT, deadline=local(20, 17), preset_params={"in_order": False, "order": []})


def subtask(title: str = "Write tests", estimate_min: int = 180, **fields) -> Item:  # type: ignore[no-untyped-def]
    return Item(title, FlexPreset.BEFORE_DEADLINE, estimate_min=estimate_min, deadline=local(20, 17),
                parent_id=PROJECT.id, checkable=True, on_miss=OnMiss.RESCHEDULE, **fields)


def session(item: Item, start: datetime, minutes: int = 60, **fields) -> Block:  # type: ignore[no-untyped-def]
    return Block(item.id, start, start + timedelta(minutes=minutes), **fields)


def done(item: Item, start: datetime, minutes: int = 60, **fields) -> Block:  # type: ignore[no-untyped-def]
    end = start + timedelta(minutes=minutes)
    return Block(item.id, start, end, status=BlockStatus.DONE, actual_min=minutes, completed_at=end, **fields)


# Checking off a session early


def test_any_session_ahead_of_a_subtask_can_be_checked_off_early_when_asked() -> None:
    work = subtask()
    lone = Item("Essay", FlexPreset.BEFORE_DEADLINE, estimate_min=60, deadline=local(20, 17), checkable=True)
    thursday = local(19, 14)
    now = local(16, 10)  # Monday
    assert checkins.finishable_early(session(work, thursday), work, SETTINGS, now, any_day=True)
    assert not checkins.finishable_early(session(work, thursday), work, SETTINGS, now)  # the re-planning path: today only
    assert not checkins.finishable_early(session(lone, thursday), lone, SETTINGS, now, any_day=True)  # not a subtask
    assert checkins.finishable_early(session(lone, local(16, 15)), lone, SETTINGS, now)


def test_done_early_goes_in_the_latest_free_stretch_before_now() -> None:
    work = subtask()
    other = Item("Read", FlexPreset.BEFORE_DEADLINE, estimate_min=60, deadline=local(20, 17))
    now = local(16, 12, 10)
    around = [done(other, local(16, 11), 60)]  # 11am to noon was spent on something else

    moved = checkins.done_early(session(work, local(19, 14)), SETTINGS, now, around)

    assert (moved.start, moved.end) == (local(16, 10), local(16, 11))
    assert (moved.status, moved.actual_min, moved.early, moved.completed_at) == (BlockStatus.DONE, 60, True, now)


def test_done_early_during_a_running_block_ends_where_it_began() -> None:
    work = subtask()
    gym = Item("Workout", FlexPreset.EXACT, preset_params={"start": local(16, 6), "end": local(16, 7)})
    now = local(16, 6, 30)  # checked off during the workout, with no free hour before it today
    around = [session(gym, local(16, 6), 60), done(work, local(16, 5), 60)]

    moved = checkins.done_early(session(work, local(19, 14), 120), SETTINGS, now, around)

    assert moved.end == local(16, 5)  # the latest free 2h ending by the workout's start
    assert moved.start == local(16, 3)


def test_done_early_looks_back_past_midnight_for_room() -> None:
    work = subtask()
    gym = Item("Workout", FlexPreset.EXACT, preset_params={"start": local(16, 0, 30), "end": local(16, 2)})
    now = local(16, 1)  # only 30m of the day before the workout

    moved = checkins.done_early(session(work, local(19, 14), 60), SETTINGS, now, [session(gym, local(16, 0, 30), 90)])

    assert (moved.start, moved.end) == (local(15, 23, 30), local(16, 0, 30))  # never on top of the workout


def test_done_early_prefers_a_free_stretch_well_before_now_to_overlapping() -> None:
    a, b = subtask("a"), subtask("b")
    now = local(16, 4, 15)  # Monday 4:15am: a was checked off early into 2:45 to 3:45
    around = [done(a, local(16, 2, 45), 60), done(a, local(16, 0, 45), 120)]  # 12:45 to 3:45 taken

    moved = checkins.done_early(session(b, local(19, 14), 60), SETTINGS, now, around)

    assert (moved.start, moved.end) == (local(15, 23, 45), local(16, 0, 45))  # the evening before, not on a


def test_done_early_overlaps_only_when_the_last_day_has_no_room() -> None:
    work = subtask()
    other = Item("Read", FlexPreset.BEFORE_DEADLINE, estimate_min=60, deadline=local(20, 17))
    now = local(16, 12)
    # Busy from yesterday 11:30am on, with a session running now since 11:30am.
    around = [done(other, local(15, 11, 30), 24 * 60), session(other, local(16, 11, 30), 90)]

    moved = checkins.done_early(session(work, local(19, 14), 60), SETTINGS, now, around)

    assert moved.end == local(16, 11, 30)  # ends where the block in progress began


def test_logged_time_is_no_obstacle_for_an_early_session() -> None:
    work = subtask()
    now = local(16, 12)
    logged = done(work, local(16, 11), 60, logged=True)
    moved = checkins.done_early(session(work, local(19, 14)), SETTINGS, now, [logged])
    assert moved.end == local(16, 12)


# Waiting and unchecking


def test_a_completed_subtask_stops_asking_for_check_ins() -> None:
    work = subtask()
    ended = session(work, local(16, 10))
    assert checkins.awaits_check_in(ended, work, local(16, 12))
    finished, _ = projects.complete(work, [ended], local(16, 12))
    assert not checkins.awaits_check_in(ended, finished, local(16, 12))


@pytest.mark.usefixtures("conn")
def test_unchecking_an_early_session_deletes_it(conn) -> None:  # type: ignore[no-untyped-def]
    work = subtask()
    early = checkins.done_early(session(work, local(19, 14)), SETTINGS, local(16, 12))
    assert checkins.uncheck(conn, SETTINGS, early, work, local(16, 12, 5)) is None


@pytest.mark.usefixtures("conn")
def test_unchecking_inside_the_check_in_window_waits_for_an_answer_again(conn) -> None:  # type: ignore[no-untyped-def]
    work = subtask()
    answered = done(work, local(16, 10))
    within = answered.end + CHECK_IN_GRACE - timedelta(minutes=1)

    back = checkins.uncheck(conn, SETTINGS, answered, work, within)

    assert back is not None
    assert (back.block.status, back.block.actual_min, back.block.completed_at, back.block.missed_action) == (
        BlockStatus.PLANNED, None, None, None)
    assert checkins.awaits_check_in(back.block, work, within)  # a mis-tap records no miss


@pytest.mark.usefixtures("conn")
def test_unchecking_after_the_window_counts_it_missed(conn) -> None:  # type: ignore[no-untyped-def]
    work = subtask()
    answered = done(work, local(16, 10))

    back = checkins.uncheck(conn, SETTINGS, answered, work, answered.end + CHECK_IN_GRACE)

    assert back is not None
    assert (back.block.status, back.block.missed_action) == (BlockStatus.MISSED, OnMiss.RESCHEDULE)


@pytest.mark.usefixtures("conn")
def test_only_a_session_marked_done_can_be_unchecked(conn) -> None:  # type: ignore[no-untyped-def]
    work = subtask()
    for block in (session(work, local(16, 10)), done(work, local(16, 10), logged=True)):
        with pytest.raises(checkins.Refused):
            checkins.uncheck(conn, SETTINGS, block, work, local(16, 12))


# A subtask done as a whole


def test_completing_removes_only_the_sessions_ahead() -> None:
    work = subtask()
    past = done(work, local(16, 10))
    running = session(work, local(16, 11, 30))
    ahead = [session(work, local(17, 10)), session(work, local(18, 10))]
    now = local(16, 12)

    finished, gone = projects.complete(work, [past, running, *ahead], now)

    assert finished.completed_at == now
    assert gone == ahead


def test_a_completed_item_has_no_work_left_to_place() -> None:
    work = subtask(estimate_min=180)
    now = local(16, 12)
    blocks = [done(work, local(16, 10))]
    finished = effective_item(projects.complete(work, blocks, now)[0], blocks, FRAMES, SETTINGS, now)
    assert finished.estimate_min == 60  # what its sessions cover, so nothing is left


def test_the_last_session_done_finishes_the_subtask() -> None:
    work = subtask(estimate_min=120)
    first, second = done(work, local(16, 10)), session(work, local(17, 10))
    assert not projects.finished_by_sessions(work, 120, [first, second])
    assert projects.finished_by_sessions(work, 120, [first, done(work, local(17, 10))])


def test_a_marked_done_subtask_shows_done_whatever_its_sessions_hold() -> None:
    work = subtask(estimate_min=180, completed_at=local(16, 12))
    progress = projects.subtask_progress(work, 180, [done(work, local(16, 10))], local(16, 13))
    assert progress.done


# Log time


def minutes(block: Block) -> int:
    return (block.end - block.start) // timedelta(minutes=1)


def test_log_time_drops_the_latest_sessions_first() -> None:
    work = subtask()
    ahead = [session(work, local(17, 10), 60), session(work, local(18, 10), 60), session(work, local(19, 10), 60)]
    shortened, removed = projects.trim_sessions(ahead, 120, 30, SETTINGS.slot_min)
    assert (shortened, removed) == ([], [ahead[2]])


def test_log_time_shortens_the_last_one_kept_but_not_below_its_shortest() -> None:
    work = subtask()
    ahead = [session(work, local(17, 10), 90), session(work, local(18, 10), 90)]

    shortened, removed = projects.trim_sessions(ahead, 105, 30, SETTINGS.slot_min)
    assert removed == [] and [minutes(b) for b in shortened] == [30]  # 15m would be under the shortest

    shortened, removed = projects.trim_sessions(ahead, 135, 30, SETTINGS.slot_min)
    assert removed == [] and [minutes(b) for b in shortened] == [45]

    shortened, removed = projects.trim_sessions(ahead, 60, 30, SETTINGS.slot_min)
    assert removed == [ahead[1]] and [minutes(b) for b in shortened] == [60]

    shortened, removed = projects.trim_sessions(ahead, 15, 30, SETTINGS.slot_min)
    assert removed == [ahead[1]] and [minutes(b) for b in shortened] == [15]  # the remainder, under the shortest


# Freed time


def test_freed_time_merges_touching_sessions_and_skips_the_past() -> None:
    work = subtask()
    now = local(16, 12)
    gone = [session(work, local(18, 15), 60), session(work, local(18, 14), 60), session(work, local(16, 9), 60)]
    assert projects.freed_intervals(gone, now) == [(local(18, 14), local(18, 16))]


def test_the_next_subtask_with_a_later_session_is_offered() -> None:
    first, second, third = subtask("Design", completed_at=local(16, 9)), subtask("Build"), subtask("Review")
    blocks = [session(first, local(19, 10)), session(second, local(17, 10)), session(third, local(19, 10))]
    assert projects.next_to_pull([first, second, third], blocks, local(18, 9)) == third  # Design is done
    assert projects.next_to_pull([first, second, third], blocks, local(16, 9)) == second
    assert projects.next_to_pull([first, second], blocks, local(18, 9)) is None
