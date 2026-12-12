"""Running hosted (Milestone 11e step 5): the browser's CORS checks, and `mycal-serve` for Fly."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mycal import api, planner
from mycal.solve import WORK_LIMIT

PAGES = "https://mycal-8yr.pages.dev"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv(api.WEB_ORIGINS_ENV, f"{PAGES}, http://localhost:5173/")
    return TestClient(api.app)


def preflight(client: TestClient, origin: str, method: str = "PUT") -> Any:
    return client.options(
        "/api/items/00000000-0000-4000-8000-000000000001",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization, content-type, x-timezone",
        },
    )


def test_the_web_app_may_ask_first(client: TestClient) -> None:
    response = preflight(client, PAGES)
    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == PAGES
    assert set(response.headers["access-control-allow-methods"].split(", ")) == {"GET", "POST", "PUT", "DELETE"}
    allowed = {h.lower() for h in response.headers["access-control-allow-headers"].split(", ")}
    assert allowed == {"authorization", "content-type", "x-timezone"}
    assert "access-control-allow-credentials" not in response.headers  # a bearer token, never cookies


def test_a_listed_origin_matches_without_its_trailing_slash(client: TestClient) -> None:
    assert preflight(client, "http://localhost:5173").status_code == 204


def test_any_other_origin_is_refused(client: TestClient) -> None:
    for origin in ("https://evil.example", "https://mycal-8yr.pages.dev.example", "http://mycal-8yr.pages.dev"):
        response = preflight(client, origin)
        assert response.status_code == 403
        assert "access-control-allow-origin" not in response.headers


def test_answers_carry_the_origin_only_for_the_web_app(client: TestClient) -> None:
    allowed = client.get("/health", headers={"Origin": PAGES})
    assert allowed.headers["access-control-allow-origin"] == PAGES
    assert allowed.headers["vary"] == "Origin"
    other = client.get("/health", headers={"Origin": "https://evil.example"})
    assert other.status_code == 200 and "access-control-allow-origin" not in other.headers


def test_without_the_setting_no_origin_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(api.WEB_ORIGINS_ENV, raising=False)
    client = TestClient(api.app)
    assert preflight(client, PAGES).status_code == 403  # locally, Vite's proxy keeps the page on the API's origin
    assert "access-control-allow-origin" not in client.get("/health", headers={"Origin": PAGES}).headers


def test_the_web_app_still_needs_a_token(client: TestClient) -> None:
    # CORS only lets the browser read the answer; the API still checks the sign-in on every request.
    response = client.get("/api/check-ins", headers={"Origin": PAGES})
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == PAGES  # so the page can read "sign in"


def test_health_counts_solver_fallbacks(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    counted = planner.Fallbacks()
    monkeypatch.setattr(planner, "fallbacks", counted)
    assert client.get("/health").json()["solver"] == {
        "work_limit_fallbacks": 0,
        "stage_b_fallbacks": 0,
        "last_fallback": None,
    }
    counted.add(WORK_LIMIT, datetime(2026, 12, 12, 15, tzinfo=UTC))
    counted.add(WORK_LIMIT, datetime(2026, 12, 12, 16, tzinfo=UTC))
    solver = client.get("/health").json()["solver"]
    assert (solver["work_limit_fallbacks"], solver["stage_b_fallbacks"]) == (2, 0)
    assert datetime.fromisoformat(solver["last_fallback"]) == datetime(2026, 12, 12, 16, tzinfo=UTC)


def test_mycal_serve_listens_everywhere_on_one_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: calls.append({"app": app, **options}))
    monkeypatch.setenv("PORT", "9000")
    api.serve()
    [call] = calls
    assert call["app"] == "mycal.api:app"
    assert call["host"] == "0.0.0.0" and call["port"] == 9000
    assert call["workers"] == 1 and "reload" not in call
    assert call["proxy_headers"] is True
