"""Checking Supabase access tokens (Milestone 11d).

Not part of the solver: a caller, like api.py. The page signs in with
Supabase (Google) and sends its access token as `Authorization: Bearer
<token>`. A token is accepted only if:

    - its signature checks out against one of the project's public keys
      (the JWKS at <SUPABASE_URL>/auth/v1/.well-known/jwks.json), with an
      algorithm from ALGORITHMS. The token's own header never picks the
      algorithm, so a token can't switch to "none" or to a shared-secret
      algorithm keyed with the public key;
    - aud is "authenticated", iss is <SUPABASE_URL>/auth/v1, and exp hasn't
      passed (all three, and sub, must be there).

Its `sub` is the user id. The keys are cached. A token naming a key id the
cache doesn't have makes it fetch the keys again (after a key rotation), but
at most once every REFETCH_SECONDS, so made-up key ids can't make it fetch on
every request.

It also deletes a user's Supabase login when they delete their account
(delete_login), with the service role key, which stays on the server.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import jwt

SUPABASE_URL_ENV = "SUPABASE_URL"
ALGORITHMS = ["ES256"]  # Supabase's asymmetric signing keys (P-256)
AUDIENCE = "authenticated"
REFETCH_SECONDS = 60.0

Fetch = Callable[[str], dict[str, Any]]


class TokenError(Exception):
    """The token can't be trusted; the message says why (for logs, not for the response)."""


def fetch_json(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 (a fixed https URL from settings)
        return json.load(response)


class Verifier:
    """Checks tokens from one Supabase project, keeping its public keys between requests."""

    def __init__(self, project_url: str, fetch: Fetch = fetch_json, clock: Callable[[], float] = time.monotonic) -> None:
        base = project_url.rstrip("/")
        self.issuer = f"{base}/auth/v1"
        self.jwks_url = f"{self.issuer}/.well-known/jwks.json"
        self._fetch = fetch
        self._clock = clock
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._lock = threading.Lock()

    def user_id(self, token: str) -> UUID:
        """The user the token was issued to. Raises TokenError if it can't be trusted."""
        try:
            kid = jwt.get_unverified_header(token).get("kid")  # only to find the key; never the algorithm
            claims = jwt.decode(
                token,
                self._key(kid),
                algorithms=ALGORITHMS,
                audience=AUDIENCE,
                issuer=self.issuer,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
            return UUID(claims["sub"])
        except (jwt.PyJWTError, ValueError, TypeError) as error:
            raise TokenError(str(error)) from error

    def _key(self, kid: object) -> Any:
        if not isinstance(kid, str):
            raise TokenError("the token names no signing key")
        with self._lock:
            if kid not in self._keys and self._may_fetch():
                self._refresh()
            key = self._keys.get(kid)
        if key is None:
            raise TokenError(f"unknown signing key {kid}")
        return key

    def _may_fetch(self) -> bool:
        return self._fetched_at is None or self._clock() - self._fetched_at >= REFETCH_SECONDS

    def _refresh(self) -> None:
        self._fetched_at = self._clock()
        keys: dict[str, Any] = {}
        for entry in self._fetch(self.jwks_url).get("keys", []):
            if entry.get("kid") and entry.get("alg", ALGORITHMS[0]) in ALGORITHMS:
                keys[entry["kid"]] = jwt.PyJWK(entry).key
        self._keys = keys


SERVICE_ROLE_KEY_ENV = "SUPABASE_SERVICE_ROLE_KEY"

Send = Callable[[urllib.request.Request], None]


class AdminError(Exception):
    """Supabase's admin API couldn't do what was asked; the message says why (for logs)."""


def send_request(request: urllib.request.Request) -> None:
    with urllib.request.urlopen(request, timeout=10):  # noqa: S310 (a fixed https URL from settings)
        pass


def delete_login(user: UUID, send: Send = send_request) -> None:
    """Delete the user's Supabase login (DELETE /auth/v1/admin/users/<id>) with the service role key.

    A login that is already gone (404) counts as deleted. Raises AdminError
    if the server isn't set up for it or Supabase refuses.
    """
    url, key = os.environ.get(SUPABASE_URL_ENV), os.environ.get(SERVICE_ROLE_KEY_ENV)
    if not url or not key:
        raise AdminError(f"Set {SUPABASE_URL_ENV} and {SERVICE_ROLE_KEY_ENV} (solver/.env) to delete accounts")
    request = urllib.request.Request(
        f"{url.rstrip('/')}/auth/v1/admin/users/{user}",
        method="DELETE",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},  # as supabase-js sends it
    )
    try:
        send(request)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise AdminError(f"Supabase answered {error.code} deleting a login") from error
    except OSError as error:
        raise AdminError(f"couldn't reach Supabase: {error}") from error


def load_env_file(path: Path = Path(".env")) -> None:
    """Put KEY=value lines from `path` (solver/.env, gitignored) into the environment, keeping values already set.

    For local runs only: SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY live there.
    Blank lines and lines starting with # are skipped; quotes around a value are dropped.
    """
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        os.environ.setdefault(key, value.strip("'\""))


_verifier: Verifier | None = None


def verifier() -> Verifier:
    """The verifier for $SUPABASE_URL, made on first use."""
    global _verifier
    if _verifier is None:
        url = os.environ.get(SUPABASE_URL_ENV)
        if not url:
            raise RuntimeError(f"Set {SUPABASE_URL_ENV} (solver/.env) to check sign-ins")
        _verifier = Verifier(url)
    return _verifier
