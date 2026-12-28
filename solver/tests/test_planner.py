"""Planning spans of weeks from the database, below the API."""

import logging
from dataclasses import replace
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from mycal import Block, BlockStatus, FlexPreset, Item, ItemTemplate, Rule, Series, SolverSettings, WorkFrame, planner, store
from mycal.solve import STAGE_B, WORK_LIMIT
from mycal.planner import (
    MAX_SPAN_WEEKS,
    create_occurrences,
    effective_item,
    left_over,
    left_over_message,
    left_over_min,
    plan_weeks,
    trim_locked,
)

pytestmark = pytest.mark.usefixtures("conn")

LA = "America/Los_Angeles"
W1, W2, W3, W4 = date(2026, 11, 16), date(2026, 11, 23), date(2026, 11, 30), date(2026, 12, 7)
NOW = datetime(2026, 11, 15, 12, tzinfo=UTC)


def pacific(month: int, day: int, hour: int) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=ZoneInfo(LA)).astimezone(UTC)


def test_an_overfull_week_gets_a_partial_plan_and_lists_what_is_left_over() -> None:
    assert MAX_SPAN_WEEKS == 2
    conn = store.connect()
    store.save_settings(conn, SolverSettings(LA))
    store.put_work_frame(conn, WorkFrame("Mornings", [0, 1, 2, 3, 4], time(9), time(10), LA))  # 5h a week
    # Two hours of work in one hour on Tue Nov 24: an hour is left over.
    params = {"day": date(2026, 11, 24), "start_time": time(9), "end_time": time(10)}
    prep = Item("Exam prep", FlexPreset.DAY_RANGE, estimate_min=120, preset_params=params)
    store.put_item(conn, prep)
    # 4h due Fri Dec 4, which weeks 2 and 3 hold together.
    task = Item("Course", FlexPreset.BEFORE_DEADLINE, estimate_min=4 * 60, max_chunk_min=60, deadline=pacific(12, 4, 17))
    store.put_item(conn, task)
    settings = store.load_settings(conn)
    assert settings is not None

    plan_weeks(conn, settings, W2, W3, NOW)

    assert (store.plan_status(conn, W2), store.plan_status(conn, W3)) == (True, None)  # one span, first week marked
    blocks = store.list_blocks(conn)
    minutes = {i.title: sum((b.end - b.start).seconds // 60 for b in blocks if b.item_id == i.id) for i in (prep, task)}
    assert minutes == {"Exam prep": 60, "Course": 4 * 60}
    assert {i: m for i, (_, m) in left_over_min(conn, settings, W2, W3, NOW).items()} == {prep.id: 60}
    assert left_over(conn, settings, W2, NOW) == {prep.id: "1h won't fit on Tue"}
    assert left_over(conn, settings, W3, NOW) == {}


def test_a_solver_fallback_is_logged_and_counted(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    conn = store.connect()
    store.save_settings(conn, SolverSettings(LA))
    store.put_work_frame(conn, WorkFrame("Mornings", [0, 1, 2, 3, 4], time(9), time(10), LA))
    store.put_item(conn, Item("Read", FlexPreset.BEFORE_DEADLINE, estimate_min=60, deadline=pacific(11, 27, 17)))
    settings = store.load_settings(conn)
    assert settings is not None
    real = planner.solve

    def falls_back(*args, **kwargs):  # type: ignore[no-untyped-def]
        return replace(real(*args, **kwargs), fallback=WORK_LIMIT)

    counted = planner.Fallbacks()
    monkeypatch.setattr(planner, "solve", falls_back)
    monkeypatch.setattr(planner, "fallbacks", counted)

    with caplog.at_level(logging.WARNING, logger="uvicorn.error.mycal.planner"):
        plan_weeks(conn, settings, W2, W2, NOW)

    assert counted.counts() == ({WORK_LIMIT: 1, STAGE_B: 0}, NOW)
    assert "Solver fallback work_limit planning 2026-11-23 to 2026-11-23" in caplog.text


def test_a_left_over_message_names_one_session_per_day() -> None:
    due = pacific(11, 20, 17)
    homework = Item("Homework", FlexPreset.BEFORE_DEADLINE, estimate_min=360, max_chunk_min=120, deadline=due)
    assert left_over_message(homework, 120, LA) == "2h won't fit before Fri 5pm"
    homework.one_block_per_day = True
    assert left_over_message(homework, 120, LA) == "2h won't fit before Fri 5pm (one session per day)"


@pytest.mark.parametrize(
    "item, start, end",
    [
        (
            Item("Phone call", FlexPreset.DAY_RANGE, estimate_min=30,
                 preset_params={"day": date(2026, 11, 17), "start_time": time(17), "end_time": time(20)}),
            time(17),
            time(20),
        ),
        (
            Item("Piano", FlexPreset.DAYS, estimate_min=150, max_chunk_min=30, one_block_per_day=True,
                 preset_params={"week": W1, "weekdays": [0, 1, 2, 3, 4], "start_time": time(18), "end_time": time(20)}),
            time(18),
            time(20),
        ),
    ],
    ids=["day_range", "days"],
)
def test_a_time_range_overrides_the_work_frames(item: Item, start: time, end: time) -> None:
    # Work frames end at 6pm, but the item's own range is used instead of them (PRD decision log, Nov 15).
    conn = store.connect()
    store.save_settings(conn, SolverSettings(LA))
    store.put_work_frame(conn, WorkFrame("Weekdays", [0, 1, 2, 3, 4], time(9), time(18), LA))
    store.put_item(conn, item)

    plan_weeks(conn, store.load_settings(conn), W1, W1, NOW)

    zone = ZoneInfo(LA)
    blocks = [b for b in store.list_blocks(conn) if b.item_id == item.id]
    assert blocks
    for b in blocks:
        local_start, local_end = b.start.astimezone(zone), b.end.astimezone(zone)
        assert local_start.date() == local_end.date()
        assert start <= local_start.time() and local_end.time() <= end
    assert any(b.start.astimezone(zone).time() >= time(18) for b in blocks)  # outside the 9 to 6 frames


def test_a_fixed_event_across_a_span_edge_is_saved_whole() -> None:
    # Sun Nov 22, 11pm to Mon Nov 23, 1am: the span for week 1 ends at Sunday midnight.
    conn = store.connect()
    store.save_settings(conn, SolverSettings(LA))
    start, end = pacific(11, 22, 23), pacific(11, 23, 1)
    late = Item("Late shift", FlexPreset.EXACT, preset_params={"start": start, "end": end})
    store.put_item(conn, late)

    plan_weeks(conn, store.load_settings(conn), W1, W1, NOW)
    [first] = [b for b in store.list_blocks(conn) if b.item_id == late.id]
    plan_weeks(conn, store.load_settings(conn), W2, W2, NOW)
    [again] = [b for b in store.list_blocks(conn) if b.item_id == late.id]

    assert (first.start, first.end) == (start, end)
    assert (again.id, again.start, again.end) == (first.id, start, end)


@pytest.mark.parametrize(
    "slot, estimate, longest, planned",
    [
        (15, 20, 20, (30, 15)),  # estimate up, longest session down
        (15, 20, 10, (30, 15)),  # a longest session is never below one slot
        (15, 60, 30, (60, 30)),  # on the grid: unchanged
        (10, 25, 25, (30, 20)),  # the slot size is a setting
    ],
)
def test_effective_item_rounds_lengths_to_the_slot_grid(slot: int, estimate: int, longest: int, planned: tuple[int, int]) -> None:
    item = Item("Read", FlexPreset.DAY, preset_params={"day": date(2026, 11, 17)}, estimate_min=estimate, max_chunk_min=longest)
    settings = SolverSettings(LA, slot_min=slot)

    rounded = effective_item(item, [], [], settings, NOW)

    assert (rounded.estimate_min, rounded.max_chunk_min) == planned
    assert (item.estimate_min, item.max_chunk_min) == (estimate, longest)  # the stored item never changes


@pytest.mark.parametrize(
    "shortest, longest, planned",
    [
        (20, 120, (30, 120)),  # shortest session up
        (20, 20, (15, 15)),  # but never past the longest, which rounds down
        (30, 50, (30, 45)),
    ],
)
def test_effective_item_rounds_a_splittable_items_session_bounds(shortest: int, longest: int, planned: tuple[int, int]) -> None:
    item = Item(
        "Essay", FlexPreset.DAY, preset_params={"day": date(2026, 11, 17)},
        estimate_min=180, max_chunk_min=longest, min_chunk_min=shortest,
    )
    rounded = effective_item(item, [], [], SolverSettings(LA), NOW)
    assert (rounded.min_chunk_min, rounded.max_chunk_min) == planned


def test_a_stored_estimate_off_the_grid_keeps_its_value_after_planning() -> None:
    conn = store.connect()
    store.save_settings(conn, SolverSettings(LA))
    store.put_work_frame(conn, WorkFrame("Weekdays", [0, 1, 2, 3, 4], time(9), time(18), LA))
    item = Item("Read", FlexPreset.DAY, preset_params={"day": date(2026, 11, 17)}, estimate_min=20)
    store.put_item(conn, item)

    plan_weeks(conn, store.load_settings(conn), W1, W1, NOW)

    [block] = store.list_blocks(conn)
    assert (block.end - block.start).seconds // 60 == 30
    assert store.list_items(conn)[0].estimate_min == 20


# Series occurrences (Milestone 6)


def series_db() -> tuple[store.Connection, Series, Series]:
    """A Tue/Thu lecture and a Gym "3 times a week" (one occurrence per week, on Monday), both from Nov 2."""
    conn = store.connect()
    store.save_settings(conn, SolverSettings(LA))
    store.put_work_frame(conn, WorkFrame("Weekdays", [0, 1, 2, 3, 4], time(9), time(18), LA))
    lecture = Series(
        "Lecture",
        Rule("weekly", 1, [1, 3]),
        LA,
        date(2026, 11, 2),
        ItemTemplate(FlexPreset.EXACT, {"start_time": time(11), "end_time": time(12, 30)}),
    )
    gym = Series(
        "Gym",
        Rule("weekly", 1, [0]),
        LA,
        date(2026, 11, 2),
        ItemTemplate(FlexPreset.DAYS, {"weekdays": [0, 2, 4]}, estimate_min=180, max_chunk_min=60, one_block_per_day=True),
    )
    store.put_series(conn, lecture, source="week.toml")
    store.put_series(conn, gym)
    return conn, lecture, gym


def occurrences(conn: store.Connection) -> list[tuple[str, date]]:
    return sorted((i.title, i.occurrence_date) for i in store.list_items(conn) if i.occurrence_date)


def test_planning_creates_each_weeks_occurrences_and_places_them() -> None:
    conn, lecture, _ = series_db()

    plan_weeks(conn, store.load_settings(conn), W1, W2, NOW)

    assert occurrences(conn) == [
        ("Gym", W1), ("Gym", W2),
        ("Lecture", date(2026, 11, 17)), ("Lecture", date(2026, 11, 19)),
        ("Lecture", date(2026, 11, 24)), ("Lecture", date(2026, 11, 26)),
    ]
    titles = {i.id: i.title for i in store.list_items(conn)}
    assert sorted(titles[b.item_id] for b in store.list_blocks(conn)).count("Gym") == 6  # 3 sessions a week
    # An occurrence takes its series' source, so replacing that file removes it too.
    lecture_ids = [i.id for i in store.list_items(conn) if i.series_id == lecture.id]
    assert {store.item_source(conn, i) for i in lecture_ids} == {"week.toml"}


def test_creating_occurrences_twice_creates_nothing_new() -> None:
    conn, _, _ = series_db()
    settings = store.load_settings(conn)
    create_occurrences(conn, settings, W1, W1, NOW)
    first = store.list_items(conn)
    create_occurrences(conn, settings, W1, W1, NOW)
    assert store.list_items(conn) == first


def test_the_past_is_never_filled_in_but_this_weeks_gym_still_comes() -> None:
    conn, _, _ = series_db()
    wednesday = pacific(11, 18, 12)

    create_occurrences(conn, store.load_settings(conn), date(2026, 11, 9), W1, wednesday)

    # No week of Nov 9 at all, no Tuesday lecture; Thursday's lecture and this week's Gym (dated Monday) come.
    assert occurrences(conn) == [("Gym", W1), ("Lecture", date(2026, 11, 19))]


def test_a_days_occurrence_with_none_of_its_weekdays_left_is_not_created() -> None:
    conn, _, _ = series_db()
    saturday = pacific(11, 21, 12)

    create_occurrences(conn, store.load_settings(conn), W1, W2, saturday)

    # The Mon/Wed/Fri Gym has no day left this week, so only next week's comes.
    assert [day for title, day in occurrences(conn) if title == "Gym"] == [W2]


def test_skipped_dates_and_the_end_date_are_respected() -> None:
    conn, lecture, _ = series_db()
    lecture.skipped_dates = [date(2026, 11, 19)]
    lecture.end_date = date(2026, 11, 24)
    store.put_series(conn, lecture)

    create_occurrences(conn, store.load_settings(conn), W1, W2, NOW)

    assert [d for t, d in occurrences(conn) if t == "Lecture"] == [date(2026, 11, 17), date(2026, 11, 24)]


# Cutting locked sessions back to a lower estimate (trim_locked)


def at(hour: int, minute: int = 0) -> datetime:
    """Nov 18, 2026 at a local time, as UTC."""
    return datetime(2026, 11, 18, hour, minute, tzinfo=ZoneInfo(LA)).astimezone(UTC)


def report(estimate: int) -> Item:
    return Item("Report", FlexPreset.BEFORE_DEADLINE, estimate_min=estimate, deadline=pacific(11, 20, 17))


def test_a_lower_estimate_cuts_the_extra_off_a_locked_session() -> None:
    item = report(120)  # was 2h 15m after "+15 min"
    session = Block(item.id, at(14), at(16, 15), locked=True)

    shortened, removed = trim_locked(item, [session], NOW, 15)

    assert ([(b.id, b.start, b.end, b.locked) for b in shortened], removed) == ([(session.id, at(14), at(16), True)], [])


def test_nothing_is_cut_while_the_estimate_still_covers_the_locked_sessions() -> None:
    item = report(180)  # a locked 2h 15m and more work for the planner to place
    assert trim_locked(item, [Block(item.id, at(14), at(16, 15), locked=True)], NOW, 15) == ([], [])


def test_the_latest_locked_session_goes_first_and_whole() -> None:
    item = report(60)
    early = Block(item.id, at(9), at(10), locked=True)
    late = Block(item.id, at(14), at(15), locked=True)

    assert trim_locked(item, [late, early], NOW, 15) == ([], [late.id])


def test_a_running_session_is_not_cut_back_before_the_next_slot() -> None:
    item = report(30)
    session = Block(item.id, at(14), at(16), locked=True)  # 2h, running since 2pm

    shortened, removed = trim_locked(item, [session], at(14, 50), 15)

    assert ([b.end for b in shortened], removed) == ([at(15)], [])  # not before 3pm, the next slot after now


def test_finished_and_unlocked_sessions_are_never_cut() -> None:
    item = report(30)
    done = Block(item.id, at(9), at(10), status=BlockStatus.DONE, actual_min=60)
    planned = Block(item.id, at(14), at(15))  # the planner's own: it moves or drops it itself

    assert trim_locked(item, [done, planned], NOW, 15) == ([], [])
