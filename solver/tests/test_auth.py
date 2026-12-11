"""Checking Supabase access tokens (Milestone 11d), with signing keys made here and served as a fake JWKS."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from email.message import Message
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from mycal.auth import REFETCH_SECONDS, AdminError, TokenError, Verifier, delete_login

PROJECT = "https://example-project.supabase.co"
ISSUER = f"{PROJECT}/auth/v1"


class Keys:
    """A project's signing keys, the JWKS it serves, and a count of fetches."""

    def __init__(self) -> None:
        self.private: dict[str, ec.EllipticCurvePrivateKey] = {}
        self.fetches = 0
        self.add("key-1")

    def add(self, kid: str) -> None:
        self.private[kid] = ec.generate_private_key(ec.SECP256R1())

    def jwks(self, url: str) -> dict[str, Any]:
        assert url == f"{ISSUER}/.well-known/jwks.json"
        self.fetches += 1
        entries = []
        for kid, key in self.private.items():
            entry = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
            entries.append(entry | {"kid": kid, "alg": "ES256", "use": "sig"})
        return {"keys": entries}

    def token(self, kid: str = "key-1", **claims: Any) -> str:
        body = {"sub": str(USER), "aud": "authenticated", "iss": ISSUER, "exp": int(time.time()) + 3600, "role": "authenticated"}
        body |= claims
        body = {name: value for name, value in body.items() if value is not None}
        return jwt.encode(body, self.private[kid], algorithm="ES256", headers={"kid": kid})


USER = uuid4()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def keys() -> Keys:
    return Keys()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def verifier(keys: Keys, clock: Clock) -> Verifier:
    return Verifier(PROJECT, fetch=keys.jwks, clock=clock)


def test_a_good_token_gives_its_user(keys: Keys, verifier: Verifier) -> None:
    assert verifier.user_id(keys.token()) == USER


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "anon"},
        {"aud": None},
        {"iss": "https://other-project.supabase.co/auth/v1"},
        {"iss": None},
        {"exp": int(time.time()) - 10},
        {"exp": None},
        {"sub": None},
        {"sub": "not-a-uuid"},
    ],
)
def test_a_token_with_a_wrong_or_missing_claim_is_refused(keys: Keys, verifier: Verifier, claims: dict[str, Any]) -> None:
    with pytest.raises(TokenError):
        verifier.user_id(keys.token(**claims))


def test_a_token_signed_by_another_key_is_refused(keys: Keys, verifier: Verifier) -> None:
    stranger = Keys()
    with pytest.raises(TokenError):
        verifier.user_id(stranger.token())  # same kid, other key


def test_the_token_cant_choose_its_algorithm(keys: Keys, verifier: Verifier) -> None:
    """Only ES256: an unsigned token ("none") and one signed with HS256 using the public key are refused."""
    claims = {"sub": str(USER), "aud": "authenticated", "iss": ISSUER, "exp": int(time.time()) + 3600}
    unsigned = jwt.encode(claims, None, algorithm="none", headers={"kid": "key-1"})
    with pytest.raises(TokenError):
        verifier.user_id(unsigned)
    public_jwk = json.dumps(keys.jwks(verifier.jwks_url)["keys"][0]).encode()
    with pytest.raises(TokenError):
        verifier.user_id(_hs256(claims, public_jwk))  # PyJWT won't make this token, so it's signed by hand


def test_keys_are_cached_and_fetched_again_for_a_new_key_id(keys: Keys, verifier: Verifier, clock: Clock) -> None:
    verifier.user_id(keys.token())
    verifier.user_id(keys.token())
    assert keys.fetches == 1  # cached

    keys.add("key-2")  # the project rotated its keys
    clock.now += REFETCH_SECONDS
    assert verifier.user_id(keys.token("key-2")) == USER
    assert keys.fetches == 2


def test_unknown_key_ids_dont_refetch_more_than_once_a_minute(keys: Keys, verifier: Verifier, clock: Clock) -> None:
    verifier.user_id(keys.token())
    for _ in range(5):
        with pytest.raises(TokenError, match="unknown signing key"):
            verifier.user_id(_with_kid(keys, "made-up"))
    assert keys.fetches == 1  # within a minute of the first fetch
    clock.now += REFETCH_SECONDS
    with pytest.raises(TokenError):
        verifier.user_id(_with_kid(keys, "made-up"))
    assert keys.fetches == 2


def _hs256(claims: dict[str, Any], secret: bytes) -> str:
    def part(data: dict[str, Any]) -> bytes:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=")

    signing_input = part({"alg": "HS256", "typ": "JWT", "kid": "key-1"}) + b"." + part(claims)
    signature = base64.urlsafe_b64encode(hmac.new(secret, signing_input, hashlib.sha256).digest()).rstrip(b"=")
    return (signing_input + b"." + signature).decode()


def _with_kid(keys: Keys, kid: str) -> str:
    """A token signed with key-1 but naming another key id."""
    body = {"sub": str(USER), "aud": "authenticated", "iss": ISSUER, "exp": int(time.time()) + 3600}
    return jwt.encode(body, keys.private["key-1"], algorithm="ES256", headers={"kid": kid})


def test_a_garbled_token_is_refused(verifier: Verifier) -> None:
    for token in ("", "not.a.token", "a.b"):
        with pytest.raises(TokenError):
            verifier.user_id(token)


def test_the_user_id_is_a_uuid(keys: Keys, verifier: Verifier) -> None:
    assert isinstance(verifier.user_id(keys.token()), UUID)


# Deleting a login


@pytest.fixture
def admin_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", PROJECT + "/")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "secret-key")


@pytest.mark.usefixtures("admin_env")
def test_deleting_a_login_calls_the_admin_api_with_the_service_key() -> None:
    sent: list[urllib.request.Request] = []
    user = uuid4()
    delete_login(user, send=sent.append)
    [request] = sent
    assert request.get_method() == "DELETE"
    assert request.full_url == f"{ISSUER}/admin/users/{user}"
    assert request.get_header("Apikey") == "secret-key"
    assert request.get_header("Authorization") == "Bearer secret-key"


def _answer(code: int) -> Any:
    def send(request: urllib.request.Request) -> None:
        raise urllib.error.HTTPError(request.full_url, code, "", Message(), None)

    return send


@pytest.mark.usefixtures("admin_env")
def test_a_login_already_gone_counts_as_deleted() -> None:
    delete_login(uuid4(), send=_answer(404))


@pytest.mark.usefixtures("admin_env")
def test_a_refused_or_unreachable_delete_is_an_admin_error() -> None:
    def unreachable(request: urllib.request.Request) -> None:
        raise urllib.error.URLError("no route to host")

    for send in (_answer(401), _answer(500), unreachable):
        with pytest.raises(AdminError):
            delete_login(uuid4(), send=send)


def test_deleting_a_login_needs_the_service_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    with pytest.raises(AdminError):
        delete_login(uuid4(), send=lambda request: None)
