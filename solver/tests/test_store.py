"""Postgres store: every entity round-trips exactly, deletes cascade, and the schema migrates."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4

import psycopg
import pytest

from mycal import Block, BlockStatus, Constraint, FlexPreset, Item, OnMiss, SolverSettings, Window, WorkFrame
from mycal import store
from mycal.model import ItemTemplate, Rule, Series
from fastapi.testclient import TestClient

from mycal import api, migrate
from conftest import TEST_ADMIN_URL, TEST_URL, open_admin_connection, open_connection

pytestmark = pytest.mark.usefixtures("conn")

LA = "America/Los_Angeles"
MON_9AM = datetime(2026, 11, 16, 17, tzinfo=UTC)  # 9am PST


def item(title: str = "Task", preset: FlexPreset = FlexPreset.DAY, **fields) -> Item:  # type: ignore[no-untyped-def]
    fields.setdefault("preset_params", {"day": date(2026, 11, 16)})
    return Item(title, preset, **fields)


# Items


@pytest.mark.parametrize(
    ("preset", "params"),
    [
        (FlexPreset.EXACT, {"start": MON_9AM, "end": MON_9AM + timedelta(hours=1, minutes=30)}),
        (FlexPreset.DAY, {"day": date(2026, 11, 18)}),
        (FlexPreset.DAY_RANGE, {"day": date(2026, 11, 19), "start_time": time(17), "end_time": time(21)}),
        (FlexPreset.DAYS, {"weekdays": [0, 2, 4], "start_time": time(16), "end_time": time(21)}),
        (FlexPreset.BEFORE_DEADLINE, {}),
        (FlexPreset.CUSTOM, {"windows": [Window(MON_9AM, MON_9AM + timedelta(hours=2))]}),
    ],
)
def test_item_round_trips_with_its_preset_params(conn: store.Connection, preset: FlexPreset, params: dict) -> None:
    original = item("Gym", preset, preset_params=params, estimate_min=60)
    store.put_item(conn, original)
    assert store.get_item(conn, original.id) == original


def test_item_round_trips_every_field(conn: store.Connection) -> None:
    parent = item("Project 3")
    design = item("Design")
    store.put_item(conn, parent)
    store.put_item(conn, design)
    full = Item(
        "Implement",
        FlexPreset.BEFORE_DEADLINE,
        checkable=True,
        estimate_min=300,
        deadline=datetime(2026, 11, 23, 0, tzinfo=UTC),
        parent_id=parent.id,
        depends_on=[design.id, parent.id],  # order is kept
        max_chunk_min=120,
        min_chunk_min=30,
        one_block_per_day=True,
        keep_length=True,
        on_miss=OnMiss.CATCH_UP,
        catch_up_of=uuid4(),
        series_id=uuid4(),
        occurrence_date=date(2026, 11, 16),
        completed_at=datetime(2026, 11, 20, 18, tzinfo=UTC),
    )
    store.put_item(conn, full)
    assert store.get_item(conn, full.id) == full
    assert [i.title for i in store.list_items(conn)] == ["Project 3", "Design", "Implement"]


def test_migration_010_makes_subtasks_with_a_longest_session_splittable(conn: store.Connection) -> None:
    project = item("Project 3", FlexPreset.PROJECT, preset_params={})
    split = item("Implement", FlexPreset.BEFORE_DEADLINE, preset_params={}, parent_id=project.id, estimate_min=300, max_chunk_min=120)
    short = item("Review", FlexPreset.BEFORE_DEADLINE, preset_params={}, parent_id=project.id, estimate_min=40, max_chunk_min=20)
    whole = item("Write up", FlexPreset.BEFORE_DEADLINE, preset_params={}, parent_id=project.id, estimate_min=60)
    gym = item("Gym", estimate_min=180, max_chunk_min=60)  # not a subtask: keeps its fixed split
    for each in (project, split, short, whole, gym):
        store.put_item(conn, each)
    sql = (store.MIGRATIONS_DIR / "010_split_sessions.sql").read_text()
    backfill = sql[sql.index("UPDATE items"):]
    conn.execute(backfill)
    assert store.get_item(conn, split.id).min_chunk_min == 30
    assert store.get_item(conn, short.id).min_chunk_min == 20  # never past the longest
    assert store.get_item(conn, whole.id).min_chunk_min is None
    assert store.get_item(conn, gym.id).min_chunk_min is None


def test_migration_011_marks_subtasks_whose_sessions_hold_all_their_work_done(conn: store.Connection) -> None:
    project = item("Project 3", FlexPreset.PROJECT, preset_params={})
    finished = item("Design", FlexPreset.BEFORE_DEADLINE, preset_params={}, parent_id=project.id, estimate_min=90)
    halfway = item("Build", FlexPreset.BEFORE_DEADLINE, preset_params={}, parent_id=project.id, estimate_min=120)
    lone = item("Read", FlexPreset.BEFORE_DEADLINE, preset_params={}, estimate_min=60)  # not a subtask
    for each in (project, finished, halfway, lone):
        store.put_item(conn, each)
    first, last = datetime(2026, 11, 16, 18, tzinfo=UTC), datetime(2026, 11, 17, 18, tzinfo=UTC)
    store.put_blocks(conn, [
        Block(finished.id, first - timedelta(hours=1), first, status=BlockStatus.DONE, actual_min=60, completed_at=first),
        Block(finished.id, last - timedelta(minutes=45), last, status=BlockStatus.PARTIAL, actual_min=30,
              completed_at=last, missed_action=OnMiss.SKIP),
        Block(halfway.id, first - timedelta(hours=1), first, status=BlockStatus.DONE, actual_min=60, completed_at=first),
        Block(lone.id, first - timedelta(hours=1), first, status=BlockStatus.DONE, actual_min=60, completed_at=first),
    ])
    sql = (store.MIGRATIONS_DIR / "011_completion.sql").read_text()
    conn.execute(sql[sql.index("UPDATE items"):])
    assert store.get_item(conn, finished.id).completed_at == last  # as of its last session's answer
    assert store.get_item(conn, halfway.id).completed_at is None
    assert store.get_item(conn, lone.id).completed_at is None


def test_a_logged_or_early_block_round_trips(conn: store.Connection) -> None:
    work = item("Essay", FlexPreset.BEFORE_DEADLINE, preset_params={}, estimate_min=120)
    store.put_item(conn, work)
    logged = Block(work.id, MON_9AM, MON_9AM + timedelta(minutes=30), status=BlockStatus.DONE, actual_min=30,
                   completed_at=MON_9AM + timedelta(minutes=30), logged=True)
    early = Block(work.id, MON_9AM + timedelta(hours=1), MON_9AM + timedelta(hours=2), status=BlockStatus.DONE,
                  actual_min=60, completed_at=MON_9AM + timedelta(hours=2), early=True)
    store.put_blocks(conn, [logged, early])
    assert store.list_blocks(conn) == [logged, early]


def test_the_last_check_off_is_kept_for_undo_and_replaced_by_the_next(conn: store.Connection) -> None:
    assert store.load_undo(conn) is None
    store.save_undo(conn, "Marked Design done", "{}", 7, MON_9AM)
    store.save_undo(conn, "Marked Build done", '{"items": []}', 9, MON_9AM + timedelta(minutes=1))
    kept = store.load_undo(conn)
    assert kept == store.UndoAction("Marked Build done", '{"items": []}', 9, MON_9AM + timedelta(minutes=1))
    store.drop_undo(conn)
    assert store.load_undo(conn) is None


def test_the_database_refuses_a_shortest_session_without_a_longer_longest(conn: store.Connection) -> None:
    conn.execute("SAVEPOINT bounds")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO items (id, title, flex_preset, preset_params, checkable, one_block_per_day, on_miss, max_chunk_min, min_chunk_min)"
            " VALUES (%s, 'Bad', 'before_deadline', '{}', false, false, 'reschedule', 30, 60)",
            (str(uuid4()),),
        )
    conn.execute("ROLLBACK TO SAVEPOINT bounds")


def test_windows_are_not_stored(conn: store.Connection) -> None:
    compiled = item(windows=[Window(MON_9AM, MON_9AM + timedelta(hours=8))])
    store.put_item(conn, compiled)
    assert store.get_item(conn, compiled.id).windows == []


def test_putting_an_item_again_updates_it(conn: store.Connection) -> None:
    first = item("Draft", estimate_min=30)
    store.put_item(conn, first)
    first.title, first.estimate_min = "Final", 45
    store.put_item(conn, first)
    assert [(i.title, i.estimate_min) for i in store.list_items(conn)] == [("Final", 45)]


def test_deleting_an_item_takes_its_blocks_and_links(conn: store.Connection) -> None:
    keep, gone = item("Keep"), item("Gone")
    store.put_item(conn, gone)
    keep.depends_on = [gone.id]
    store.put_item(conn, keep)
    store.put_blocks(conn, [Block(gone.id, MON_9AM, MON_9AM + timedelta(hours=1))])

    store.delete_item(conn, gone.id)

    assert store.get_item(conn, gone.id) is None
    assert store.list_blocks(conn) == []
    assert store.get_item(conn, keep.id).depends_on == []


def test_listing_items_keeps_each_ones_dependencies_in_order(conn: store.Connection) -> None:
    first, second, third = item("First"), item("Second"), item("Third")
    for saved in (first, second, third):
        store.put_item(conn, saved)
    both, reversed_ = item("Both", depends_on=[first.id, second.id]), item("Reversed", depends_on=[third.id, first.id])
    store.put_item(conn, both)
    store.put_item(conn, reversed_)
    listed = {i.title: i.depends_on for i in store.list_items(conn)}
    assert listed == {
        "First": [],
        "Second": [],
        "Third": [],
        "Both": [first.id, second.id],
        "Reversed": [third.id, first.id],
    }
    assert store.get_item(conn, reversed_.id).depends_on == [third.id, first.id]  # type: ignore[union-attr]


def test_two_occurrences_of_a_series_cannot_share_a_date(conn: store.Connection) -> None:
    series_id = uuid4()
    store.put_item(conn, item("Gym", series_id=series_id, occurrence_date=date(2026, 11, 16)))
    with pytest.raises(psycopg.errors.IntegrityError):
        store.put_item(conn, item("Gym", series_id=series_id, occurrence_date=date(2026, 11, 16)))


# Series


def lecture(**fields) -> Series:  # type: ignore[no-untyped-def]
    template = ItemTemplate(FlexPreset.EXACT, {"start_time": time(11), "end_time": time(12, 30)}, checkable=True)
    return Series("Lecture", Rule("weekly", 1, [1, 3]), LA, date(2026, 11, 16), template, **fields)


@pytest.mark.parametrize(
    "template",
    [
        ItemTemplate(FlexPreset.EXACT, {"start_time": time(11), "end_time": time(12, 30)}, checkable=True),
        ItemTemplate(FlexPreset.DAY_RANGE, {"start_time": time(17), "end_time": time(21)}, estimate_min=30),
        ItemTemplate(
            FlexPreset.DAYS,
            {"weekdays": [0, 2, 4], "every_day": True, "session_min": 30},
            estimate_min=90,
            max_chunk_min=30,
            one_block_per_day=True,
            keep_length=True,
            on_miss=OnMiss.SKIP,
        ),
        ItemTemplate(FlexPreset.BEFORE_DEADLINE, estimate_min=240, deadline_time=time(23, 59)),
    ],
)
def test_series_round_trips_with_its_template(conn: store.Connection, template: ItemTemplate) -> None:
    original = Series(
        "Weekly thing",
        Rule("weekly", 2, [1, 3]),
        LA,
        date(2026, 11, 16),
        template,
        end_date=date(2026, 12, 18),
        skipped_dates=[date(2026, 11, 26)],
    )
    store.put_series(conn, original)
    assert store.get_series(conn, original.id) == original
    assert store.list_series(conn) == [original]


def test_a_daily_series_with_no_end_round_trips(conn: store.Connection) -> None:
    piano = Series("Piano", Rule("daily", 1), LA, date(2026, 11, 16), ItemTemplate(FlexPreset.DAY, estimate_min=30))
    store.put_series(conn, piano)
    assert store.get_series(conn, piano.id) == piano


def test_saving_a_series_again_updates_it_and_keeps_its_source(conn: store.Connection) -> None:
    series = lecture()
    store.put_series(conn, series, source="2026-11-16.toml")
    series.end_date = date(2026, 12, 18)
    store.put_series(conn, series)
    assert store.get_series(conn, series.id) == series
    assert store.series_source(conn, series.id) == "2026-11-16.toml"


def test_deleting_a_series_takes_its_occurrences_and_their_blocks(conn: store.Connection) -> None:
    series = lecture()
    store.put_series(conn, series)
    tue = item("Lecture", series_id=series.id, occurrence_date=date(2026, 11, 17))
    other = item("Other")
    store.put_item(conn, tue)
    store.put_item(conn, other)
    store.put_blocks(conn, [Block(tue.id, MON_9AM, MON_9AM + timedelta(hours=1))])

    store.delete_series(conn, series.id)

    assert store.get_series(conn, series.id) is None
    assert store.list_items(conn) == [other]
    assert store.list_blocks(conn) == []


def test_deleting_a_series_drops_it_from_rules(conn: store.Connection) -> None:
    series = lecture()
    store.put_series(conn, series)
    gym = item("Gym")
    store.put_item(conn, gym)
    only_series = Constraint(kind="rest_between", params={"series_ids": [series.id]})
    both = Constraint(kind="rest_between", params={"item_ids": [gym.id], "series_ids": [series.id]})
    store.put_constraint(conn, only_series)
    store.put_constraint(conn, both)

    store.delete_series(conn, series.id)

    [left] = store.list_constraints(conn)  # a rule with no targets left is deleted, never "every item"
    assert left.id == both.id
    assert left.params == {"item_ids": [gym.id], "series_ids": []}


def test_a_series_known_only_from_its_occurrences_stays_a_rule_target(conn: store.Connection) -> None:
    # Occurrences imported before series were stored point to a series that was never saved.
    series_id = uuid4()
    store.put_item(conn, item("Lecture", series_id=series_id, occurrence_date=date(2026, 11, 17)))
    other = item("Other")
    store.put_item(conn, other)
    rule = Constraint(kind="rest_between", params={"series_ids": [series_id]})
    store.put_constraint(conn, rule)

    store.delete_item(conn, other.id)

    assert store.list_constraints(conn) == [rule]


def test_an_item_remembers_being_edited_by_hand(conn: store.Connection) -> None:
    occurrence = item("Lecture", series_id=uuid4(), occurrence_date=date(2026, 11, 17))
    store.put_item(conn, occurrence)
    assert not store.hand_edited(conn, occurrence.id)

    store.mark_hand_edited(conn, occurrence.id)
    occurrence.title = "Lecture (moved)"
    store.put_item(conn, occurrence)  # saving again keeps the mark

    assert store.hand_edited(conn, occurrence.id)


# Blocks


def test_block_round_trips_with_its_history(conn: store.Connection) -> None:
    owner = item()
    store.put_item(conn, owner)
    done = Block(
        owner.id,
        MON_9AM,
        MON_9AM + timedelta(minutes=45),
        locked=True,
        status=BlockStatus.PARTIAL,
        completed_at=MON_9AM + timedelta(minutes=50),
        actual_min=30,
        missed_action=OnMiss.CATCH_UP,
    )
    store.put_blocks(conn, [done])
    [loaded] = store.list_blocks(conn)
    assert loaded == done
    assert loaded.start.tzinfo is not None and loaded.start.utcoffset() == timedelta(0)


def test_blocks_can_be_listed_by_time_range(conn: store.Connection) -> None:
    owner = item()
    store.put_item(conn, owner)
    hour = timedelta(hours=1)
    early = Block(owner.id, MON_9AM, MON_9AM + hour)
    overnight = Block(owner.id, MON_9AM + 14 * hour, MON_9AM + 18 * hour)  # 11pm to 3am
    later = Block(owner.id, MON_9AM + 48 * hour, MON_9AM + 49 * hour)
    store.put_blocks(conn, [later, early, overnight])

    assert store.list_blocks(conn) == [early, overnight, later]
    assert store.list_blocks(conn, MON_9AM + 15 * hour, MON_9AM + 16 * hour) == [overnight]
    assert store.list_blocks(conn, MON_9AM + hour, MON_9AM + 14 * hour) == []  # touching is not overlapping


def test_a_block_needs_an_existing_item(conn: store.Connection) -> None:
    with pytest.raises(psycopg.errors.IntegrityError):
        store.put_blocks(conn, [Block(uuid4(), MON_9AM, MON_9AM + timedelta(hours=1))])


def test_blocks_can_be_deleted(conn: store.Connection) -> None:
    owner = item()
    store.put_item(conn, owner)
    a, b = (Block(owner.id, MON_9AM + timedelta(hours=h), MON_9AM + timedelta(hours=h + 1)) for h in (0, 2))
    store.put_blocks(conn, [a, b])
    store.delete_blocks(conn, [a.id])
    assert store.list_blocks(conn) == [b]


# Work frames, constraints, settings


def test_work_frame_round_trips(conn: store.Connection) -> None:
    night = WorkFrame("Weekday night", [0, 1, 2, 3, 4], time(21), time(2), LA)
    store.put_work_frame(conn, night)
    assert store.list_work_frames(conn) == [night]
    store.delete_work_frame(conn, night.id)
    assert store.list_work_frames(conn) == []


def test_constraint_round_trips_with_nested_params(conn: store.Connection) -> None:
    pref = Constraint(
        kind="time_preference",
        params={
            "mode": "prefer",
            "item_ids": [uuid4()],
            "series_ids": [uuid4()],
            "ranges": [{"weekdays": [5, 6], "start_time": time(12), "end_time": time(14)}],
        },
        weight=1.5,
    )
    limit = Constraint(kind="daily_limit", params={"max_min": 120, "weekdays": [5, 6]}, hard=True)
    store.put_constraint(conn, pref)
    store.put_constraint(conn, limit)
    assert store.list_constraints(conn) == [pref, limit]
    store.delete_constraint(conn, pref.id)
    assert store.list_constraints(conn) == [limit]


def test_settings_round_trip(conn: store.Connection) -> None:
    assert store.load_settings(conn) is None  # no default timezone, on purpose
    settings = SolverSettings(LA, slot_min=30, earliness_slack_min=10, work_limit=5.0)
    store.save_settings(conn, settings)
    assert store.load_settings(conn) == settings


def test_unstorable_values_are_refused() -> None:
    with pytest.raises(TypeError):
        store.dump_json({"when": object()})


# Schema


def test_the_schema_is_current_and_migrating_again_changes_nothing() -> None:
    admin = open_admin_connection()
    try:
        assert store.schema_version(admin) == store.SCHEMA_VERSION
        store.migrate(admin)  # migrations don't run twice
        count = admin.execute("SELECT count(*) AS n FROM schema_migrations").fetchone()["n"]
        assert count == len(store.migrations())
    finally:
        admin.close()


def test_a_session_commits_its_work_or_rolls_it_all_back(conn: store.Connection) -> None:
    with pytest.raises(ValueError), store.session() as inside:
        store.put_item(inside, item("Rolled back"))
        raise ValueError("an error drops the whole session")
    assert store.list_items(conn) == []
    with store.session() as inside:
        store.put_item(inside, item("Kept"))
    assert [i.title for i in store.list_items(conn)] == ["Kept"]


def test_another_connection_never_sees_uncommitted_work(conn: store.Connection) -> None:
    store.put_item(conn, item("Not committed"))  # the test's transaction is rolled back, never committed
    other = open_connection()
    try:
        assert store.list_items(other) == []
    finally:
        other.close()


def test_a_session_is_in_utc(conn: store.Connection) -> None:
    with store.session() as inside:
        assert inside.execute("SHOW TimeZone").fetchone()["TimeZone"] == "UTC"
        saved = item("Due", deadline=datetime(2026, 11, 20, 23, 59, tzinfo=UTC))
        store.put_item(inside, saved)
        assert store.get_item(inside, saved.id).deadline.utcoffset() == timedelta(0)  # type: ignore[union-attr]


def test_only_the_owner_and_our_roles_can_use_our_objects() -> None:
    admin = open_admin_connection()
    try:
        assert store.unexpected_access(admin) == []
        with admin.transaction(force_rollback=True):
            admin.execute("CREATE FUNCTION later_one() RETURNS int LANGUAGE sql AS 'SELECT 1'")
            assert store.unexpected_access(admin) == []  # functions made later don't go to PUBLIC (migration 007)
            admin.execute("CREATE SEQUENCE later_seq")
            admin.execute("GRANT USAGE ON SEQUENCE later_seq TO PUBLIC")
            admin.execute("GRANT SELECT ON items TO PUBLIC")
            admin.execute("GRANT EXECUTE ON FUNCTION later_one() TO PUBLIC")
            assert store.unexpected_access(admin) == [
                "PUBLIC on function later_one()",
                "PUBLIC on sequence later_seq",
                "PUBLIC on table items",
            ]
    finally:
        admin.close()


def test_the_versions_are_under_row_level_security_and_our_roles_read_them() -> None:
    admin = open_admin_connection()
    try:
        row = admin.execute("SELECT relrowsecurity FROM pg_class WHERE oid = 'schema_migrations'::regclass").fetchone()
        assert row["relrowsecurity"]  # as Supabase's ensure_rls trigger leaves it (migration 008)
        for role in ("mycal_app", "mycal_job"):
            with admin.transaction(force_rollback=True):
                admin.execute(f"SET LOCAL ROLE {role}")
                assert store.schema_status(admin) == store.SchemaStatus([], [])
    finally:
        admin.close()


def test_versions_hidden_by_row_level_security_are_named_as_such() -> None:
    admin = open_admin_connection()
    try:
        with admin.transaction(force_rollback=True):
            admin.execute("DROP POLICY schema_versions_readable ON schema_migrations")  # Supabase before 008
            assert store.missing_policies(admin) == [
                "schema_migrations: mycal_app SELECT",
                "schema_migrations: mycal_job SELECT",
            ]
            admin.execute("SET LOCAL ROLE mycal_app")
            with pytest.raises(store.SchemaMismatch, match="sees none of its rows: row-level security"):
                store.check_schema_on(admin)
    finally:
        admin.close()


def test_the_policy_check_follows_each_tables_grants() -> None:
    admin = open_admin_connection()
    try:
        assert store.missing_policies(admin) == []
        with admin.transaction(force_rollback=True):
            admin.execute("CREATE TABLE job_only (id int)")
            admin.execute("ALTER TABLE job_only ENABLE ROW LEVEL SECURITY")
            admin.execute("GRANT SELECT, DELETE ON job_only TO mycal_job")
            assert store.missing_policies(admin) == ["job_only: mycal_job SELECT", "job_only: mycal_job DELETE"]
            admin.execute("CREATE POLICY job_reads ON job_only FOR SELECT TO mycal_job USING (true)")
            assert store.missing_policies(admin) == ["job_only: mycal_job DELETE"]
            admin.execute("CREATE POLICY job_deletes ON job_only FOR DELETE TO mycal_job USING (true)")
            assert store.missing_policies(admin) == []  # mycal_app has no grant on it, so needs no policy
            admin.execute("GRANT SELECT ON job_only TO mycal_app")
            assert store.missing_policies(admin) == ["job_only: mycal_app SELECT"]  # mycal_job's policy isn't mycal_app's
    finally:
        admin.close()


def test_mycal_migrate_names_grants_without_a_policy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def leaves_a_table_unreadable(url: str | None = None) -> list[str]:
        raise store.AccessProblem([], [], ["schema_migrations: mycal_app SELECT"])

    monkeypatch.setattr(store, "migrate_database", leaves_a_table_unreadable)
    assert migrate.main([]) == 1
    error = capsys.readouterr().err
    assert "no row-level security policy" in error and "schema_migrations: mycal_app SELECT" in error


def test_mycal_migrate_refuses_extra_grants(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def leaves_a_grant(url: str | None = None) -> list[str]:
        raise store.AccessProblem(["007_no_supabase_api_access.sql"], ["anon on table items"])

    monkeypatch.setattr(store, "migrate_database", leaves_a_grant)
    assert migrate.main([]) == 1
    error = capsys.readouterr().err
    assert "Applied 007_no_supabase_api_access.sql, but" in error and "anon on table items" in error


def test_a_database_with_a_migration_this_code_lacks_is_refused() -> None:
    admin = open_admin_connection()
    try:
        with admin.transaction(force_rollback=True):
            admin.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (%s, '099_from_the_future.sql')", (store.SCHEMA_VERSION + 1,)
            )
            assert store.schema_status(admin) == store.SchemaStatus(missing=[], unknown=["099_from_the_future.sql"])
            with pytest.raises(store.SchemaMismatch, match="099_from_the_future.sql"):
                store.migrate(admin)
    finally:
        admin.close()


def test_a_migration_under_another_name_counts_as_missing_and_unknown() -> None:
    admin = open_admin_connection()
    first = store.migrations()[0][1]
    try:
        with admin.transaction(force_rollback=True):
            admin.execute("UPDATE schema_migrations SET name = '001_renamed.sql' WHERE version = 1")
            assert store.schema_status(admin) == store.SchemaStatus(missing=[first], unknown=["001_renamed.sql"])
    finally:
        admin.close()


def test_the_api_role_reads_the_schema_and_it_matches() -> None:
    other = open_connection()
    try:
        assert store.schema_status(other) == store.SchemaStatus(missing=[], unknown=[])
    finally:
        other.close()


def test_a_missing_migration_is_named() -> None:
    admin = open_admin_connection()
    newest = store.migrations()[-1][1]
    try:
        with admin.transaction(force_rollback=True):
            admin.execute("DELETE FROM schema_migrations WHERE name = %s", (newest,))
            assert store.schema_status(admin) == store.SchemaStatus(missing=[newest], unknown=[])
    finally:
        admin.close()


def test_mycal_migrate_says_when_there_is_nothing_to_do(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(store, "_shared", None)
    assert migrate.main(["--database-url", TEST_ADMIN_URL]) == 0
    assert capsys.readouterr().out == f"Already up to date (version {store.SCHEMA_VERSION}).\n"


def test_the_startup_check_passes_a_matching_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "_shared", None)  # a real connection as mycal_app, as the API makes
    store.check_schema(TEST_URL)


@pytest.mark.parametrize(
    ("status", "words"),
    [
        (store.SchemaStatus(missing=["006_next.sql"], unknown=[]), ["missing", "006_next.sql", "mycal-migrate"]),
        (store.SchemaStatus(missing=[], unknown=["099_rolled_back.sql"]), ["doesn't", "099_rolled_back.sql"]),
    ],
)
def test_the_api_refuses_to_start_naming_the_migrations(
    monkeypatch: pytest.MonkeyPatch, status: store.SchemaStatus, words: list[str]
) -> None:
    monkeypatch.setattr(store, "_shared", None)
    monkeypatch.setenv(store.URL_ENV, TEST_URL)  # never the real database
    monkeypatch.setattr(store, "schema_status", lambda conn: status)
    with pytest.raises(store.SchemaMismatch) as refused, TestClient(api.app):
        pass  # entering the client runs the API's startup
    for word in words:
        assert word in str(refused.value)


def test_the_user_lock_makes_others_wait_and_a_try_skips_a_busy_user() -> None:
    """Two real connections (outside the test transaction): one holds the lock, the other can't take it."""
    user = uuid4()
    holder, other = open_connection(), open_connection()
    try:
        with holder.transaction():
            store.set_user(holder, user)
            store.lock_user(holder)
            with other.transaction():
                store.set_user(other, user)
                assert not store.try_lock_user(other)  # a job skips the busy user
                other.execute("SET LOCAL lock_timeout = '200ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    store.lock_user(other)  # a request waits (here until the timeout)
        with other.transaction():  # the holder's transaction ended, and the lock with it
            store.set_user(other, user)
            assert store.try_lock_user(other)
    finally:
        holder.close()
        other.close()


def test_users_never_wait_for_each_others_lock() -> None:
    holder, other = open_connection(), open_connection()
    try:
        with holder.transaction(), other.transaction():
            store.set_user(holder, uuid4())
            store.lock_user(holder)
            store.set_user(other, uuid4())
            assert store.try_lock_user(other)
    finally:
        holder.close()
        other.close()


def test_the_user_setting_lasts_only_for_its_transaction(conn: store.Connection) -> None:
    """set_user uses set_config(..., true): once the transaction ends, no user is set and every table reads as empty."""
    store.put_item(conn, item("Mine"))
    other = open_connection()
    try:
        with other.transaction():
            store.set_user(other, uuid4())
            assert store.current_user(other) is not None
        assert store.current_user(other) is None
        with other.transaction():  # no user set: nothing matches, and the lock refuses
            assert store.list_items(other) == [] and store.load_settings(other) is None
            with pytest.raises(RuntimeError, match="no user"):
                store.lock_user(other)
    finally:
        other.close()


def test_another_users_rows_are_out_of_sight(conn: store.Connection) -> None:
    mine = item("Mine")
    store.put_item(conn, mine)
    with store.session(user_id=uuid4()) as inside:
        store.ensure_state(inside)
        store.put_item(inside, item("Theirs"))
        assert [i.title for i in store.list_items(inside)] == ["Theirs"]
        assert store.get_item(inside, mine.id) is None
    assert [i.title for i in store.list_items(conn)] == ["Mine"]


def test_a_block_cant_point_at_another_users_item(conn: store.Connection) -> None:
    theirs = item("Theirs")
    with store.session(user_id=uuid4()) as inside:
        store.put_item(inside, theirs)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        store.put_blocks(conn, [Block(theirs.id, MON_9AM, MON_9AM + timedelta(hours=1))])


def test_saving_again_keeps_the_source(conn: store.Connection) -> None:
    imported = item("From a week file")
    store.put_item(conn, imported, source="2026-11-16.toml")
    imported.title = "Edited in the app"
    store.put_item(conn, imported)  # an edit passes no source
    row = conn.execute("SELECT source FROM items WHERE id = %s", (imported.id,)).fetchone()
    assert row["source"] == "2026-11-16.toml"
    assert store.has_source(conn, "2026-11-16.toml")
    assert not store.has_source(conn, "2026-11-23.toml")


def test_a_rule_that_also_targets_a_series_keeps_it_when_its_item_goes(conn: store.Connection) -> None:
    gym = item("Gym")
    store.put_item(conn, gym)
    series_id = lecture().id
    store.put_series(conn, lecture(id=series_id))
    rule = Constraint(kind="rest_between", params={"item_ids": [gym.id], "series_ids": [series_id]})
    store.put_constraint(conn, rule)

    store.delete_item(conn, gym.id)

    [left] = store.list_constraints(conn)
    assert left.params == {"item_ids": [], "series_ids": [series_id]}


def test_archiving_hides_an_item_and_frees_what_named_it(conn: store.Connection) -> None:
    owner, other, sub = item(), item(), item()
    sub.parent_id = owner.id
    other.depends_on = [owner.id]
    for i in (owner, sub, other):
        store.put_item(conn, i)
    rule = Constraint(kind="rest_between", params={"min_gap_days": 1, "item_ids": [owner.id, other.id]})
    store.put_constraint(conn, rule)
    hour = timedelta(hours=1)
    done = Block(owner.id, MON_9AM, MON_9AM + hour, status=BlockStatus.DONE, actual_min=60)
    ahead = Block(owner.id, MON_9AM + 48 * hour, MON_9AM + 49 * hour)
    store.put_blocks(conn, [done, ahead])

    removed = store.archive_item(conn, owner.id, MON_9AM + 2 * hour)

    assert removed == [ahead]
    assert [i.id for i in store.list_items(conn)] == [other.id]  # its subtask is archived too
    assert {i.id for i in store.list_items(conn, include_archived=True)} == {owner.id, sub.id, other.id}
    assert store.list_blocks(conn) == [] and store.list_blocks(conn, include_archived=True) == [done]
    assert store.get_item(conn, other.id).depends_on == []  # type: ignore[union-attr]
    [kept] = store.list_constraints(conn)
    assert kept.params["item_ids"] == [other.id]


def test_a_series_saved_before_keep_length_loads_with_it_off(conn: store.Connection) -> None:
    series = Series("Weekly thing", Rule("weekly", 1, [1]), LA, date(2026, 11, 16), ItemTemplate(FlexPreset.DAY, estimate_min=60))
    store.put_series(conn, series)
    template = conn.execute("SELECT template FROM series").fetchone()["template"]
    del template["keep_length"]
    conn.execute("UPDATE series SET template = %s", (store.dump_json(template),))
    assert store.get_series(conn, series.id) == series


# Trials, the data version and the waiting proposal (Milestone 11b)


def test_a_trial_is_undone_unless_kept(conn: store.Connection) -> None:
    with store.trial(conn):
        store.put_item(conn, item("Tried"))
        assert [i.title for i in store.list_items(conn)] == ["Tried"]
    assert store.list_items(conn) == []

    with store.trial(conn) as attempt:
        store.put_item(conn, item("Kept"))
        attempt.keep()
    assert [i.title for i in store.list_items(conn)] == ["Kept"]


def test_a_trial_is_undone_on_an_error_and_nests(conn: store.Connection) -> None:
    with pytest.raises(ValueError), store.trial(conn) as outer:
        store.put_item(conn, item("Outer"))
        with store.trial(conn):
            store.put_item(conn, item("Inner"))  # undone when the inner trial ends
        assert [i.title for i in store.list_items(conn)] == ["Outer"]
        outer.keep()
        raise ValueError("an error undoes even a kept trial")
    assert store.list_items(conn) == []


def test_every_write_to_a_user_table_bumps_the_data_version(conn: store.Connection) -> None:
    start = store.data_version(conn)
    saved = item("Essay")
    store.put_item(conn, saved)
    after_put = store.data_version(conn)
    assert after_put > start
    store.save_plan(conn, [], [], {date(2026, 11, 16): True}, MON_9AM)
    assert store.data_version(conn) > after_put
    before_trial = store.data_version(conn)
    with store.trial(conn):
        store.delete_item(conn, saved.id)
    assert store.data_version(conn) == before_trial  # undone with the change

    store.set_notice(conn, "A note")
    store.drop_proposal(conn)
    assert store.data_version(conn) == before_trial  # the API's own state isn't user data


def test_a_snapshot_restores_every_user_table_in_order(conn: store.Connection) -> None:
    store.save_settings(conn, SolverSettings(LA))
    store.put_work_frame(conn, WorkFrame("Weekdays", [0, 1, 2, 3, 4], time(9), time(17), LA))
    parent, child = item("Project"), item("Subtask")
    child.parent_id = parent.id
    store.put_item(conn, parent)
    store.put_item(conn, child)
    later = item("Later", depends_on=[child.id])
    store.put_item(conn, later)
    block = Block(child.id, MON_9AM, MON_9AM + timedelta(hours=1))
    store.save_plan(conn, [], [block], {date(2026, 11, 16): True}, MON_9AM)
    saved = store.snapshot(conn)
    items_before, blocks_before = store.list_items(conn), store.list_blocks(conn)

    store.delete_item(conn, parent.id)  # takes the subtask and its block with it
    store.put_item(conn, item("Added after"))
    store.restore(conn, saved)

    assert store.list_items(conn) == items_before  # same rows, same order
    assert store.list_blocks(conn) == blocks_before
    assert store.planned_weeks(conn) == [date(2026, 11, 16)]
    assert store.load_settings(conn) == SolverSettings(LA)


def test_rows_added_after_a_restore_come_after_the_restored_ones(conn: store.Connection) -> None:
    """restore() puts seq values back as they were, then moves each sequence past them."""
    first, second = item("First"), item("Second")
    store.put_item(conn, first)
    store.put_item(conn, second)
    saved = store.snapshot(conn)
    store.delete_item(conn, first.id)
    store.delete_item(conn, second.id)
    store.restore(conn, saved)
    store.put_item(conn, item("Third"))
    assert [i.title for i in store.list_items(conn)] == ["First", "Second", "Third"]


def test_a_proposal_round_trips_and_is_dropped(conn: store.Connection) -> None:
    assert store.load_proposal(conn) is None
    assert not store.proposal_waiting(conn)
    proposal = store.StoredProposal(
        summary="Add Essay",
        left_over=[(uuid4(), 30)],
        weeks=[date(2026, 11, 16), date(2026, 11, 23)],
        blocks_before=[(uuid4(), MON_9AM, MON_9AM + timedelta(hours=1))],
        snapshot=store.snapshot(conn),
        base_version=store.data_version(conn),
    )
    store.save_proposal(conn, proposal)
    assert store.load_proposal(conn) == proposal
    assert store.proposal_waiting(conn)
    store.drop_proposal(conn)
    assert store.load_proposal(conn) is None


def test_the_notice_is_read_once(conn: store.Connection) -> None:
    assert store.take_notice(conn) is None
    store.set_notice(conn, "The proposed change was dropped.")
    assert store.take_notice(conn) == "The proposed change was dropped."
    assert store.take_notice(conn) is None
