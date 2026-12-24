"""Shared provider plumbing: classified errors, redaction, bounded retry, raw snapshots, health records."""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sqlite3
import time
from typing import Any

import requests

from ..clock import iso, real_now
from ..config import get_settings, load_yaml
from ..db import insert

SECRET = re.compile(r"""(api_?key['"]?\s*[=:]\s*['"]?)[^&\s'",}]+|(authorization['"]?\s*[:=]\s*['"]?)[^'",}\n]+""", re.I)


def redact(text: object) -> str:
    s = SECRET.sub(lambda m: (m[1] or m[2]) + "***", str(text))
    st = get_settings()
    for key in (st.odds_api_key, st.balldontlie_api_key, st.app_access_token):
        if v := key.get_secret_value():
            s = s.replace(v, "***")
    return s[:500]


class ProviderError(Exception):
    """`status` is one of the factual states shown on the Data connections page."""

    def __init__(self, status: str, message: str):
        self.status = status
        super().__init__(redact(message))


STATUS_TEXT = {
    "ok": "Working", "disabled": "Turned off", "missing_key": "No key set", "invalid_key": "Key rejected",
    "blocked": "Access refused", "throttled": "Rate limited", "timeout": "Timed out",
    "unreachable": "Could not connect", "unexpected_response": "Unexpected response",
    "no_offers": "Connected, nothing offered", "quota_exhausted": "Free credits used up",
    "never_run": "Not tested yet",
}


def policy(name: str) -> dict[str, Any]:
    return load_yaml("provider_policies")[name]


class RateGate:
    """Minimum spacing between requests in this process."""

    def __init__(self, seconds: float):
        self.seconds, self._last = seconds, 0.0

    def wait(self) -> None:
        delay = self._last + self.seconds - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._last = time.monotonic()


def classify(exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, requests.exceptions.Timeout):
        return ProviderError("timeout", "The provider did not answer in time.")
    if isinstance(exc, requests.exceptions.ConnectionError):
        return ProviderError("unreachable", f"Could not connect: {type(exc).__name__}")
    if isinstance(exc, (json.JSONDecodeError, KeyError, ValueError)):
        return ProviderError("unexpected_response", f"The response was not in the documented shape: {exc!r}")
    return ProviderError("unexpected_response", repr(exc))


def http_get(url: str, *, params: dict | None = None, headers: dict | None = None, timeout: float = 20,
             gate: RateGate | None = None, retries: int = 2) -> requests.Response:
    """GET with bounded retry. 401/403 never retry; 429 honours Retry-After once, up to a minute."""
    for attempt in range(retries + 1):
        if gate:
            gate.wait()
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
        except requests.exceptions.RequestException as e:
            if attempt == retries:
                raise classify(e) from None
            time.sleep(2**attempt)
            continue
        if r.status_code == 401:
            raise ProviderError("invalid_key", "HTTP 401 from provider")
        if r.status_code == 403:
            raise ProviderError("blocked", "HTTP 403 from provider")
        if r.status_code == 429:
            wait = r.headers.get("Retry-After", "")
            if attempt == 0 and wait.isdigit() and int(wait) <= 60:
                time.sleep(int(wait))
                continue
            raise ProviderError("throttled", "HTTP 429 from provider")
        if r.status_code >= 500 and attempt < retries:
            time.sleep(2**attempt)
            continue
        if r.status_code != 200:
            raise ProviderError("unexpected_response", f"HTTP {r.status_code} from provider")
        return r
    raise ProviderError("unreachable", "no attempts left")


def save_snapshot(con: sqlite3.Connection, provider: str, kind: str, body: bytes, suffix: str,
                  row_count: int | None = None) -> str:
    """Store the response exactly as received, once per distinct content."""
    digest = hashlib.sha256(body).hexdigest()
    stamp = real_now()
    d = get_settings().data_dir / "bronze" / provider / kind / stamp.strftime("%Y-%m")
    path = d / f"{stamp.strftime('%Y%m%dT%H%M%S')}_{digest[:12]}{suffix}.gz"
    if not con.execute("SELECT 1 FROM ingestion_snapshots WHERE provider=? AND kind=? AND sha256=?",
                       (provider, kind, digest)).fetchone():
        d.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(body))
        tmp.replace(path)
        insert(con, "ingestion_snapshots", {
            "provider": provider, "kind": kind, "path": path.relative_to(get_settings().data_dir).as_posix(),
            "sha256": digest, "row_count": row_count, "ingested_at": iso(stamp)})
    return digest


def record_health(con: sqlite3.Connection, provider: str, status: str, *, source_as_of: str | None = None,
                  error: str | None = None, details: dict | None = None) -> None:
    t = iso(real_now())
    good = status in ("ok", "no_offers")
    con.execute(
        """INSERT INTO source_health(provider,status,last_attempt,last_success,source_as_of,last_error,details)
           VALUES(?,?,?,?,?,?,?) ON CONFLICT(provider) DO UPDATE SET status=excluded.status,
           last_attempt=excluded.last_attempt, last_success=coalesce(excluded.last_success,last_success),
           source_as_of=coalesce(excluded.source_as_of,source_as_of), last_error=excluded.last_error,
           details=coalesce(excluded.details,details)""",
        (provider, status, t, t if good else None, source_as_of, redact(error) if error else None,
         json.dumps(details) if details else None))
