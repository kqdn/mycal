"""Push subscriptions (Milestone 11e): one row per device, saved through the API, kept apart per user.

The endpoint is the key, so a device saved by another user moves to them. Writes go through the
save_push_subscription() function in the database; mycal_app can't insert or update the table.
"""

from __future__ import annotations

from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from mycal import api, store
from conftest import TEST_USER

pytestmark = pytest.mark.usefixtures("conn")

APPLE = "https://web.push.apple.com/QGuQyavXutnMlU8jEHDdgsU9"
GOOGLE = "https://fcm.googleapis.com/fcm/send/dpH5lCsTSSM:APA91bH"


def subscription(endpoint: str = APPLE, p256dh: str = "BNcRdreALRFX", auth: str = "tBHItJI5svbpez7K") -> store.PushSubscription:
    return store.PushSubscription(endpoint, p256dh, auth)


def body(sub: store.PushSubscription) -> dict[str, object]:
    return {"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}, "expirationTime": None}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app=api.app)


# The store


def test_saving_twice_updates_the_keys(conn: store.Connection) -> None:
    store.save_push_subscription(conn, subscription())
    store.save_push_subscription(conn, subscription(auth="newer"))
    assert store.push_subscriptions(conn) == [subscription(auth="newer")]


def test_another_user_saving_the_same_endpoint_takes_it_over(conn: store.Connection) -> None:
    store.save_push_subscription(conn, subscription())
    other = uuid4()
    with store.session(user_id=other) as theirs:
        store.save_push_subscription(theirs, subscription(auth="theirs"))
        assert store.push_subscriptions(theirs) == [subscription(auth="theirs")]
    assert store.push_subscriptions(conn) == []


def test_users_see_and_delete_only_their_own(conn: store.Connection) -> None:
    store.save_push_subscription(conn, subscription())
    with store.session(user_id=uuid4()) as theirs:
        store.save_push_subscription(theirs, subscription(GOOGLE))
    assert conn.execute("SELECT endpoint FROM push_subscriptions").fetchall() == [{"endpoint": APPLE}]  # no filter, on purpose
    assert conn.execute("DELETE FROM push_subscriptions WHERE endpoint = %s", (GOOGLE,)).rowcount == 0
    assert not store.delete_push_subscription(conn, GOOGLE)
    assert store.delete_push_subscription(conn, APPLE)
    assert store.push_subscriptions(conn) == []


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO push_subscriptions (endpoint, user_id, p256dh, auth) VALUES ('https://x.push.apple.com/a', app_user(), 'k', 'a')",
        "UPDATE push_subscriptions SET user_id = app_user()",
    ],
)
def test_the_api_role_cant_write_the_table_directly(conn: store.Connection, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"), conn.transaction():
        conn.execute(statement)


def test_saving_needs_a_signed_in_user(conn: store.Connection) -> None:
    conn.execute("SELECT set_config('app.user_id', '', true)")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="no signed-in user"), conn.transaction():
            conn.execute("SELECT save_push_subscription('https://x.push.apple.com/a', 'k', 'a')")
    finally:
        store.set_user(conn, TEST_USER)


def test_deleting_an_account_deletes_its_subscriptions(conn: store.Connection) -> None:
    store.save_push_subscription(conn, subscription())
    store.delete_user(conn)
    assert conn.execute("SELECT count(*) AS n FROM push_subscriptions").fetchone()["n"] == 0


# The API


def test_put_saves_and_delete_removes(client: TestClient, conn: store.Connection) -> None:
    assert client.put("/api/push-subscription", json=body(subscription())).status_code == 204
    assert store.push_subscriptions(conn) == [subscription()]
    assert client.request("DELETE", "/api/push-subscription", json={"endpoint": APPLE}).status_code == 204
    assert store.push_subscriptions(conn) == []
    assert client.request("DELETE", "/api/push-subscription", json={"endpoint": APPLE}).status_code == 204


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://web.push.apple.com/abc",
        "https://api.push.apple.com/abc",
        "https://fcm.googleapis.com/fcm/send/abc",
        "https://updates.push.services.mozilla.com/wpush/v2/abc",
        "https://wns2-by3p.notify.windows.com/w/?token=abc",
        "https://WEB.PUSH.APPLE.COM:443/abc",
    ],
)
def test_known_push_services_are_accepted(endpoint: str) -> None:
    assert api.is_push_service(endpoint)


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://attacker.example/push",
        "http://web.push.apple.com/abc",
        "https://push.apple.com/abc",
        "https://evilpush.apple.com/abc",
        "https://web.push.apple.com.example/abc",
        "https://fcm.googleapis.com.example/abc",
        "https://fcm.googleapis.com:8443/abc",
        "https://user:pass@fcm.googleapis.com/abc",
        "https://notify.windows.com/abc",
        "not a url",
        "https://[::1/abc",
    ],
)
def test_other_hosts_are_refused(endpoint: str) -> None:
    assert not api.is_push_service(endpoint)


def test_put_refuses_an_unknown_host_and_saves_nothing(client: TestClient, conn: store.Connection) -> None:
    response = client.put("/api/push-subscription", json=body(subscription("https://attacker.example/push")))
    assert response.status_code == 422
    assert response.json()["detail"] == api.NOT_A_PUSH_SERVICE
    assert store.push_subscriptions(conn) == []


def test_put_needs_both_keys(client: TestClient) -> None:
    response = client.put("/api/push-subscription", json={"endpoint": APPLE, "keys": {"p256dh": "k"}})
    assert response.status_code == 422
