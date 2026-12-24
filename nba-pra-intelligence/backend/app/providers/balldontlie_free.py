"""BALLDONTLIE free tier: teams, players and games only. Used to cross-check the schedule."""
from __future__ import annotations

from ..config import get_settings
from .base import ProviderError, RateGate, http_get, policy

BASE = "https://api.balldontlie.io"
_gate = RateGate(60 / policy("balldontlie")["requests_per_minute"])


def get(path: str, params: dict | None = None, max_pages: int = 5) -> list[dict]:
    p, s = policy("balldontlie"), get_settings()
    if path not in p["allowed_paths"]:
        raise ProviderError("disabled", f"{path} is not on the free-tier allowlist")
    if not s.balldontlie_enabled:
        raise ProviderError("disabled", "BALLDONTLIE_ENABLED is false")
    if not (key := s.balldontlie_api_key.get_secret_value()):
        raise ProviderError("missing_key", "BALLDONTLIE_API_KEY is empty")
    out, cursor = [], None
    for _ in range(max_pages):
        q = {**(params or {}), "per_page": 100, **({"cursor": cursor} if cursor else {})}
        body = http_get(BASE + path, params=q, headers={"Authorization": key},
                        timeout=p["timeout_seconds"], gate=_gate).json()
        if not isinstance(body.get("data"), list):
            raise ProviderError("unexpected_response", "no data list")
        out += body["data"]
        cursor = (body.get("meta") or {}).get("next_cursor")
        if not cursor:
            break
    return out


def schedule_mismatches(games: list[tuple[str, str]], date: str) -> list[str]:
    """Compare (home, away) abbreviations with this source. Returns human-readable differences."""
    theirs = {(g["home_team"]["abbreviation"], g["visitor_team"]["abbreviation"])
              for g in get("/v1/games", {"dates[]": date})}
    ours = set(games)
    return ([f"{a} at {h} is only in NBA Stats" for h, a in ours - theirs]
            + [f"{a} at {h} is only in BALLDONTLIE" for h, a in theirs - ours])
