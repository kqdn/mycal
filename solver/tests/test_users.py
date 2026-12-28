"""Users in the API (Milestone 11d): signing in with a token, new-user setup, and deleting an account.

The API checks real tokens here: these tests remove the conftest's stand-in
sign-in and give the API a verifier whose keys are made in the test.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from mycal import FlexPreset, Item, api, auth, store
from test_auth import PROJECT, Keys

pytestmark = pytest.mark.usefixtures("conn")

WEEK = "2026-11-16"


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[Keys]:
    keys = Keys()
    monkeypatch.setattr(auth, "_verifier", auth.Verifier(PROJECT, fetch=keys.jwks))
    saved = dict(api.app.dependency_overrides)
    api.app.dependency_overrides.clear()  # the real sign-in check, not the tests' stand-in
    yield keys
    api.app.dependency_overrides.update(saved)


@pytest.fixture
def client(keys: Keys, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(api, "now", lambda: datetime(2026, 11, 15, 12, tzinfo=UTC))  # before the week
    return TestClient(app=api.app)


def signed_in(keys: Keys, user: object, timezone: str | None = "America/Los_Angeles") -> dict[str, str]:
    headers = {"Authorization": f"Bearer {keys.token(sub=str(user))}"}
    if timezone is not None:
        headers["X-Timezone"] = timezone
    return headers


def rows_of(user: object) -> int:
    """How many rows the user owns across every user table, counted as that user."""
    with store.session(user_id=user) as conn:  # type: ignore[arg-type]
        tables = store.USER_TABLES + ("state", "proposal")
        return sum(conn.execute(f"SELECT count(*) AS n FROM {t} WHERE user_id = app_user()").fetchone()["n"] for t in tables)


# Signing in


def test_no_token_is_401(client: TestClient) -> None:
    response = client.get(f"/api/weeks/{WEEK}")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("header", ["Bearer", "Bearer not-a-token", "Basic dXNlcjpwYXNz", "token-without-scheme"])
def test_a_bad_authorization_header_is_401(client: TestClient, header: str) -> None:
    assert client.get(f"/api/weeks/{WEEK}", headers={"Authorization": header}).status_code == 401


def test_an_expired_token_is_401(client: TestClient, keys: Keys) -> None:
    token = keys.token(sub=str(uuid4()), exp=1)
    assert client.get(f"/api/weeks/{WEEK}", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# New users


def test_a_new_user_starts_with_their_timezone_and_a_weekday_frame(client: TestClient, keys: Keys) -> None:
    user = uuid4()
    response = client.get(f"/api/weeks/{WEEK}", headers=signed_in(keys, user, "Europe/Berlin"))
    assert response.status_code == 200, response.text
    week = response.json()
    assert week["timezone"] == "Europe/Berlin" and week["blocks"] == []
    frames = client.get("/api/frames", headers=signed_in(keys, user)).json()
    assert [(f["name"], f["weekdays"], f["start_time"], f["end_time"]) for f in frames] == [
        ("Weekdays", [0, 1, 2, 3, 4], "09:00:00", "18:00:00")
    ]


@pytest.mark.parametrize("timezone", [None, "", "Mars/Olympus_Mons", "../../etc/passwd", "UTC; DROP TABLE items"])
def test_a_missing_or_unknown_timezone_falls_back_to_utc(client: TestClient, keys: Keys, timezone: str | None) -> None:
    response = client.get(f"/api/weeks/{WEEK}", headers=signed_in(keys, uuid4(), timezone))
    assert response.status_code == 200
    assert response.json()["timezone"] == "UTC"


def test_setting_up_twice_changes_nothing(conn: store.Connection) -> None:
    """Two first requests at once both try to set the user up; every insert after the first does nothing."""
    with store.session(user_id=uuid4()) as inside:
        assert store.set_up_user(inside, "America/Los_Angeles")
        version = store.data_version(inside)
        assert not store.set_up_user(inside, "Europe/Berlin")
        assert store.load_settings(inside).timezone == "America/Los_Angeles"  # type: ignore[union-attr]
        assert len(store.list_work_frames(inside)) == 1
        assert store.data_version(inside) == version


def test_users_see_only_their_own_weeks(client: TestClient, keys: Keys) -> None:
    alice, bob = uuid4(), uuid4()
    added = client.post(
        "/api/items",
        json={"week_start": WEEK, "title": "Alice's essay", "preset": "day", "day": "2026-11-18", "estimate_min": 60},
        headers=signed_in(keys, alice),
    )
    assert added.status_code == 201, added.text
    alice_week = client.get(f"/api/weeks/{WEEK}", headers=signed_in(keys, alice)).json()
    bob_week = client.get(f"/api/weeks/{WEEK}", headers=signed_in(keys, bob)).json()
    assert [b["title"] for b in alice_week["blocks"]] == ["Alice's essay"]
    assert bob_week["blocks"] == []

# Deleting an account


def test_deleting_an_account_deletes_everything_it_owns(client: TestClient, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    removed: list[object] = []
    monkeypatch.setattr(api, "delete_login", removed.append)
    user = uuid4()
    headers = signed_in(keys, user)
    client.post(
        "/api/items",
        json={"week_start": WEEK, "title": "Essay", "preset": "day", "day": "2026-11-18", "estimate_min": 60},
        headers=headers,
    )
    assert rows_of(user) > 0

    assert client.delete("/api/account", headers=headers).status_code == 204
    assert rows_of(user) == 0
    assert removed == [user]  # the Supabase login goes too


def test_an_old_token_cant_bring_a_deleted_account_back(client: TestClient, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "delete_login", lambda user: None)
    user = uuid4()
    headers = signed_in(keys, user)  # still valid after the deletion
    assert client.get(f"/api/weeks/{WEEK}", headers=headers).status_code == 200
    assert client.delete("/api/account", headers=headers).status_code == 204

    for method, path in (("GET", f"/api/weeks/{WEEK}"), ("GET", "/api/frames"), ("DELETE", "/api/account")):
        response = client.request(method, path, headers=headers)
        assert response.status_code == 401
        assert "deleted" in response.json()["detail"]
    assert rows_of(user) == 0  # no new-user setup happened


def test_deleting_one_account_leaves_others_alone(client: TestClient, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "delete_login", lambda user: None)
    alice, bob = uuid4(), uuid4()
    with store.session(user_id=bob) as inside:
        store.set_up_user(inside, "UTC")
        store.put_item(inside, Item("Bob's errand", FlexPreset.DAY, preset_params={"day": "2026-11-18"}, estimate_min=30))
    bob_rows = rows_of(bob)
    client.get(f"/api/weeks/{WEEK}", headers=signed_in(keys, alice))
    assert client.delete("/api/account", headers=signed_in(keys, alice)).status_code == 204
    assert rows_of(bob) == bob_rows


def login_deleted_at(user: object) -> object:
    """The account's deletion record: its login_deleted_at (None while the login is still to go)."""
    with store.session(user_id=user) as conn:  # type: ignore[arg-type]
        row = conn.execute("SELECT login_deleted_at FROM deleted_users WHERE user_id = app_user()").fetchone()
    assert row is not None, "no deletion record"
    return row["login_deleted_at"]


def test_a_deleted_login_is_recorded(client: TestClient, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "delete_login", lambda user: None)
    user = uuid4()
    headers = signed_in(keys, user)
    client.get(f"/api/weeks/{WEEK}", headers=headers)
    assert client.delete("/api/account", headers=headers).status_code == 204
    assert login_deleted_at(user) is not None  # nothing left for the job to retry


def test_if_supabase_refuses_the_data_is_still_deleted_and_the_login_waits(
    client: TestClient, keys: Keys, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(user: object) -> None:
        raise auth.AdminError("Supabase answered 401 deleting a login")  # a revoked key, say

    monkeypatch.setattr(api, "delete_login", refuse)
    user = uuid4()
    headers = signed_in(keys, user)
    client.get(f"/api/weeks/{WEEK}", headers=headers)
    assert rows_of(user) > 0

    response = client.delete("/api/account", headers=headers)
    assert response.status_code == 202
    assert response.json()["detail"] == api.LOGIN_PENDING
    assert rows_of(user) == 0
    assert login_deleted_at(user) is None  # the job retries it (job.finish_deletions)
    assert client.get(f"/api/weeks/{WEEK}", headers=headers).status_code == 401  # the login can't get back in


def test_the_login_is_only_deleted_once_the_data_is(client: TestClient, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    user = uuid4()
    seen: list[tuple[int, object]] = []

    def check_then_delete(deleting: object) -> None:
        # Called after the data's deletion has committed: the rows are gone and the deletion is recorded.
        seen.append((rows_of(deleting), login_deleted_at(deleting)))

    monkeypatch.setattr(api, "delete_login", check_then_delete)
    headers = signed_in(keys, user)
    client.post(
        "/api/items",
        json={"week_start": WEEK, "title": "Essay", "preset": "day", "day": "2026-11-18", "estimate_min": 60},
        headers=headers,
    )
    assert client.delete("/api/account", headers=headers).status_code == 204
    assert seen == [(0, None)]
