"""Shared fixtures. All names and numbers are invented. No test touches the network."""
from __future__ import annotations

import socket

import pytest

from app import config, db

STAMP = "2026-01-15T20:00:00Z"
SRC = {"source_name": "test", "ingested_at": STAMP}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path_factory):
    """Ignore the developer's .env and environment, and refuse outside connections."""
    monkeypatch.setitem(config.Settings.model_config, "env_file", None)
    for name in config.Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path_factory.mktemp("data")))
    config.get_settings.cache_clear()
    real = socket.socket.connect

    def guarded(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"a test tried to reach {address}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    yield
    config.get_settings.cache_clear()


@pytest.fixture
def setenv(monkeypatch):
    def f(**kw):
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        config.get_settings.cache_clear()
        return config.get_settings()
    return f


@pytest.fixture
def con(setenv):
    """A live-mode database with two teams and one game that evening."""
    setenv(APP_MODE="live")
    c = db.connect()
    db.migrate(c)
    db.insert(c, "teams", [{"team_id": 1, "abbr": "NOR", "city": "North", "name": "Quarry"},
                           {"team_id": 2, "abbr": "PEB", "city": "Pebble", "name": "Coast"}])
    names = {101: "Zed Marlowe Jr.", 102: "Ivo Kestrel", 103: "Jón Ásbury", 201: "Sam Twinning", 202: "Sam Twinning", 203: "Bo Larkin"}
    db.insert(c, "players", [{"player_id": k, "display_name": v, "position": "G", "pos_group": "G", **SRC} for k, v in names.items()])
    db.insert(c, "team_roster_history", [{"player_id": k, "team_id": k // 100, "valid_from": "2025-10-01", "valid_to": None,
                                          "recorded_at": STAMP, "source_name": "test"} for k in names])
    db.insert(c, "games", {"game_id": "0029900001", "season": "2025-26", "season_type": "Regular Season", "game_date": "2026-01-15",
                           "tip_utc": "2026-01-16T00:00:00Z", "home_team_id": 1, "away_team_id": 2, "status": "scheduled",
                           "arena": "Test", "neutral": 0, **SRC})
    yield c
    c.close()


class Reply:
    """Stand-in for requests.Response."""

    def __init__(self, data=None, status=200, headers=None, content=b"{}"):
        self._data, self.status_code, self.headers, self.content = data, status, headers or {}, content
        self.text = content.decode("latin-1")

    def json(self):
        return self._data
