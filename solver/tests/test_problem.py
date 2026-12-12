"""Problem setup: settings, chunk splitting, remaining work and slot rounding."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from mycal import Block, BlockStatus, Constraint, FlexPreset, Item, OnMiss, SolverSettings, Window
from mycal.problem import (
    EXTRA_SPLIT_SESSIONS,
    Target,
    build_problem,
    covered_min,
    fixed_split,
    session_bounds,
    session_min,
    slot_start,
    split_slots,
)

LA = "America/Los_Angeles"
SETTINGS = SolverSettings(timezone=LA)
MON_9AM = datetime(2026, 11, 16, 17, tzinfo=UTC)  # 9am PST
DAY = Window(MON_9AM, MON_9AM + timedelta(hours=8))


def task(minutes: int | None, max_chunk_min: int | None = None, windows: list[Window] = [DAY]) -> Item:
    return Item("Task", FlexPreset.CUSTOM, windows=windows, estimate_min=minutes, max_chunk_min=max_chunk_min)


def splittable(minutes: int, shortest: int, longest: int) -> Item:
    return Item(
        "Essay", FlexPreset.CUSTOM, windows=[DAY], estimate_min=minutes, min_chunk_min=shortest, max_chunk_min=longest
    )


@pytest.mark.parametrize(
    "shortest, longest, total, bounds",
    [
        (30, 120, 12, (2, 8)),  # 3h of 30m to 2h sessions
        (20, 50, 12, (2, 3)),  # shortest rounds up, longest down
        (60, 60, 6, (3, 4)),  # 90m in exactly-1h sessions can't be done: the shortest gives way
        (30, 120, 1, (1, 8)),  # less work than one shortest session
    ],
)
def test_session_bounds_in_slots(shortest: int, longest: int, total: int, bounds: tuple[int, int]) -> None:
    assert session_bounds(splittable(total * 15, shortest, longest), total, 15) == bounds


def test_a_splittable_item_gets_candidate_sessions_sharing_one_total() -> None:
    problem = build_problem([splittable(180, 30, 120)], [], [], SETTINGS)
    assert len(problem.chunks) == 2 + EXTRA_SPLIT_SESSIONS  # 3h needs at least two 2h sessions
    assert all(c.flexible and (c.min_size, c.size) == (2, 8) for c in problem.chunks)
    assert list(problem.split_totals.values()) == [12]


def test_candidate_sessions_never_outnumber_what_the_shortest_allows() -> None:
    # 1h of 30m to 2h sessions: one 1h session or two of 30m, never more.
    assert len(build_problem([splittable(60, 30, 120)], [], [], SETTINGS).chunks) == 2


def test_a_splittable_item_whose_work_is_one_session_gets_an_ordinary_chunk() -> None:
    [chunk] = build_problem([splittable(45, 30, 120)], [], [], SETTINGS).chunks
    assert (chunk.flexible, chunk.size) == (False, 3)


def test_fixed_split_gives_the_fewest_near_equal_sessions() -> None:
    problem = fixed_split(build_problem([splittable(300, 30, 120)], [], [], SETTINGS))
    assert sorted(c.size for c in problem.chunks) == [6, 7, 7]
    assert problem.split_totals == {}


@pytest.mark.parametrize("fields", [{"earliness_slack_min": -1}, {"work_limit": 0}, {"slot_min": 0}])
def test_bad_settings_rejected(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        SolverSettings(timezone=LA, **fields)


def test_settings_need_a_timezone() -> None:
    with pytest.raises(TypeError):
        SolverSettings()  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        SolverSettings(timezone="Not/AZone")


@pytest.mark.parametrize(
    ("total", "max_chunk_min", "sizes"),
    [
        (20, None, [20]),
        (16, 120, [8, 8]),  # 4h, 2h max: 2h + 2h
        (20, 120, [7, 7, 6]),  # 5h, 2h max: 105 + 105 + 90 min
        (3, 120, [3]),
    ],
)
def test_split_slots_is_even(total: int, max_chunk_min: int | None, sizes: list[int]) -> None:
    assert split_slots(total, max_chunk_min, 15) == sizes


def test_done_and_locked_blocks_reduce_remaining_work() -> None:
    item = task(240, max_chunk_min=120)
    sunday = MON_9AM - timedelta(days=1)
    done = Block(item.id, sunday, sunday + timedelta(hours=2), status=BlockStatus.DONE, actual_min=90)
    locked = Block(item.id, MON_9AM, MON_9AM + timedelta(hours=1), locked=True)
    problem = build_problem([item], [done, locked], [], SETTINGS)

    assert [c.size for c in problem.chunks] == [6]  # 240 - 90 - 60 = 90 min
    assert problem.kept == [done, locked]


def test_unlocked_planned_block_passes_on_its_id() -> None:
    item = task(60)
    old = Block(item.id, MON_9AM, MON_9AM + timedelta(hours=1))
    problem = build_problem([item], [old], [], SETTINGS)

    assert problem.kept == []
    assert problem.chunks[0].block_id == old.id


def test_window_edges_round_inward_to_slots() -> None:
    window = Window(MON_9AM + timedelta(minutes=15), MON_9AM + timedelta(minutes=105))
    problem = build_problem([task(60, windows=[window])], [], [], SolverSettings(LA, slot_min=30))

    starts = [slot_start(s, 30) for s in problem.chunks[0].candidates]
    assert starts == [MON_9AM + timedelta(minutes=30)]


def test_item_without_estimate_needs_a_single_window() -> None:
    two_windows = [DAY, Window(DAY.start + timedelta(days=1), DAY.end + timedelta(days=1))]
    with pytest.raises(ValueError, match="estimate"):
        build_problem([task(None, windows=two_windows)], [], [], SETTINGS)


def test_unsupported_hard_constraint_rejected() -> None:
    with pytest.raises(ValueError, match="buffer"):
        build_problem([], [], [Constraint(kind="buffer", hard=True)], SETTINGS)


def test_daily_limit_defaults_to_every_day() -> None:
    limit = Constraint(kind="daily_limit", params={"max_min": 180}, hard=True)
    [parsed] = build_problem([], [], [limit], SETTINGS).daily_limits
    assert (parsed.max_min, parsed.weekdays) == (180, (0, 1, 2, 3, 4, 5, 6))


@pytest.mark.parametrize(
    ("params", "hard"),
    [
        ({"max_min": 180}, False),  # soft is not supported yet
        ({}, True),
        ({"max_min": -1}, True),
        ({"max_min": 180, "weekdays": [7]}, True),
        ({"max_min": 180, "days": [5]}, True),
    ],
)
def test_bad_daily_limit_rejected(params: dict[str, Any], hard: bool) -> None:
    with pytest.raises(ValueError, match="daily_limit"):
        build_problem([], [], [Constraint(kind="daily_limit", params=params, hard=hard)], SETTINGS)


def time_preference(**params: Any) -> Constraint:
    return Constraint(kind="time_preference", params={"windows": [DAY], **params})


def test_time_preference_weight_is_scaled_to_an_integer() -> None:
    pref = time_preference(mode="avoid")
    pref.weight = 1.5
    [parsed] = build_problem([], [], [pref], SETTINGS).preferences
    assert (parsed.avoid, parsed.weight, parsed.target) == (True, 150, Target())


@pytest.mark.parametrize(
    "constraint",
    [
        Constraint(kind="time_preference", params={"windows": [DAY]}, hard=True),
        Constraint(kind="time_preference", params={"weekdays": [0], "start_time": "x", "end_time": "y"}),
        time_preference(mode="sometimes"),
        time_preference(item_ids=[uuid4()]),  # no such item
        time_preference(days=[0]),
        Constraint(kind="time_preference", params={"windows": [DAY]}, weight=-1),
    ],
)
def test_bad_time_preference_rejected(constraint: Constraint) -> None:
    with pytest.raises(ValueError, match="time_preference"):
        build_problem([], [], [constraint], SETTINGS)


def test_target_matches_items_and_series_occurrences() -> None:
    plain = task(60)
    series_id = uuid4()
    occurrence = Item("Gym", FlexPreset.CUSTOM, series_id=series_id, occurrence_date=MON_9AM.date())
    assert Target().matches(plain)
    assert Target(item_ids=frozenset({plain.id})).matches(plain)
    assert not Target(item_ids=frozenset({plain.id})).matches(occurrence)
    assert Target(series_ids=frozenset({series_id})).matches(occurrence)
    assert not Target(series_ids=frozenset({series_id})).matches(plain)


def test_rest_between_defaults_to_one_free_day() -> None:
    [parsed] = build_problem([], [], [Constraint(kind="rest_between")], SETTINGS).rests
    assert (parsed.min_gap_days, parsed.weight) == (1, 100)


@pytest.mark.parametrize(
    "constraint",
    [
        Constraint(kind="rest_between", hard=True),
        Constraint(kind="rest_between", params={"min_gap_days": 0}),
        Constraint(kind="rest_between", params={"min_gap_days": 1.5}),
        Constraint(kind="rest_between", params={"gap": 1}),
        Constraint(kind="rest_between", params={"series_ids": ["gym"]}),
    ],
)
def test_bad_rest_between_rejected(constraint: Constraint) -> None:
    with pytest.raises(ValueError, match="rest_between"):
        build_problem([], [], [constraint], SETTINGS)


HOUR_BLOCK = {"start": MON_9AM, "end": MON_9AM + timedelta(hours=1)}
R, S, C = OnMiss.RESCHEDULE, OnMiss.SKIP, OnMiss.CATCH_UP


@pytest.mark.parametrize(
    ("fields", "session", "covered"),
    [
        ({}, 0, 0),  # planned: the solver places it
        ({"locked": True}, 60, 60),
        ({"status": BlockStatus.DONE}, 60, 60),
        ({"status": BlockStatus.DONE, "actual_min": 75}, 75, 75),
        ({"status": BlockStatus.MISSED, "missed_action": R}, 0, 0),
        ({"status": BlockStatus.MISSED, "missed_action": S}, 0, 60),
        ({"status": BlockStatus.MISSED, "missed_action": C}, 0, 60),
        ({"status": BlockStatus.MISSED}, 0, 60),  # waiting on Ask: nothing moves
        ({"status": BlockStatus.UNANSWERED, "missed_action": R}, 0, 0),
        ({"status": BlockStatus.PARTIAL, "actual_min": 20, "missed_action": R}, 20, 20),
        ({"status": BlockStatus.PARTIAL, "actual_min": 20, "missed_action": S}, 20, 60),
    ],
)
def test_session_and_covered_minutes(fields: dict[str, Any], session: int, covered: int) -> None:
    block = Block(uuid4(), **HOUR_BLOCK, **fields)
    assert (session_min(block), covered_min(block)) == (session, covered)
