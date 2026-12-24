import pytest
from conftest import Reply
from pydantic import ValidationError

from app import db, jobs
from app.clock import iso, real_now
from app.orchestration import quota
from app.providers import balldontlie_free, base, odds_api_free


@pytest.mark.parametrize("bad", [{"FREE_ONLY": "false"}, {"ALLOW_PAID_APIS": "true"}, {"LLM_API_ENABLED": "true"},
                                 {"ODDS_MONTHLY_CREDIT_CAP": "501"}, {"APP_BIND_HOST": "0.0.0.0"},
                                 {"APP_BIND_HOST": "0.0.0.0", "APP_ACCESS_TOKEN": "short"}])
def test_paid_or_exposed_settings_refuse_to_start(setenv, bad):
    with pytest.raises(ValidationError):
        setenv(**bad)


def test_blank_keys_still_start(con):
    status = {p["provider"]: p["status"] for p in jobs.health(con)}
    assert status["odds_api"] == status["balldontlie"] == "missing_key"
    for f in (lambda: odds_api_free.events(con), lambda: balldontlie_free.get("/v1/games")):
        with pytest.raises(base.ProviderError) as e:
            f()
        assert e.value.status == "missing_key"


@pytest.mark.parametrize("text", ["https://x/y?apiKey=abc123secret&b=1", "Authorization: Bearer abc123secret", "{'Authorization': 'abc123secret'}",
                                  '{"api_key": "abc123secret"}', "loose abc123secret text"])
def test_secrets_are_masked(setenv, text):
    setenv(ODDS_API_KEY="abc123secret")
    assert "abc123secret" not in base.redact(text)


def test_bearer_token_is_masked_even_when_unknown():
    assert "tok_value" not in base.redact("Authorization: Bearer tok_value")


def test_reserve_then_settle(con):
    i = quota.reserve(con, "/x", {"apiKey": "k", "m": 1}, 3)
    assert quota.state(con).committed == 3                         # held before the request leaves
    quota.settle(con, i, {"x-requests-remaining": "497", "x-requests-used": "3", "x-requests-last": "1"})
    s = quota.state(con)
    assert s.committed == 1 and s.provider_remaining == 497 and s.spendable == 497 - 25


def test_crashed_request_stays_reserved(con):
    quota.reserve(con, "/x", {}, 2)
    assert quota.state(con).committed == 2


def test_reserve_floor_is_never_spent(con, setenv):
    setenv(ODDS_MONTHLY_CREDIT_CAP="30")
    for _ in range(5):
        quota.reserve(con, "/x", {}, 1)
    with pytest.raises(quota.QuotaRefused):
        quota.reserve(con, "/x", {}, 1)
    assert quota.state(con).committed == 5


def test_provider_count_wins_when_stricter(con):
    i = quota.reserve(con, "/x", {}, 1)
    quota.settle(con, i, {"x-requests-remaining": "25", "x-requests-used": "475", "x-requests-last": "1"})
    assert quota.state(con).spendable == 0
    with pytest.raises(quota.QuotaRefused):
        quota.reserve(con, "/x", {}, 1)


def test_period_rolls_over_when_the_provider_resets(con):
    a = quota.reserve(con, "/x", {}, 1)
    quota.settle(con, a, {"x-requests-remaining": "100", "x-requests-used": "400", "x-requests-last": "1"})
    b = quota.reserve(con, "/x", {}, 1)
    quota.settle(con, b, {"x-requests-remaining": "499", "x-requests-used": "1", "x-requests-last": "1"})
    s = quota.state(con)
    assert s.committed == 1 and s.provider_remaining == 499


def test_key_never_reaches_the_ledger(con):
    quota.reserve(con, "/x", {"apiKey": "abc123secret"}, 1)
    assert "abc123secret" not in str(db.rows(con, "SELECT * FROM provider_quota_ledger"))


HEAD = {"x-requests-remaining": "499", "x-requests-used": "1", "x-requests-last": "1"}
EVENTS = [{"id": "ev1", "home_team": "North Quarry", "away_team": "Pebble Coast", "commence_time": "2026-01-16T00:10:00Z"},
          {"id": "ev2", "home_team": "Elsewhere United", "away_team": "Pebble Coast", "commence_time": "2026-01-16T00:10:00Z"}]


def _odds(when, **over):
    out = [{"name": "Over", "description": "Zed Marlowe", "price": -150, "point": 19.5},
           {"name": "Over", "description": "Zed Marlowe", "price": 120, "point": 20},
           {"name": "Under", "description": "Zed Marlowe", "price": 110, "point": 19.5},
           {"name": "Over", "description": "Sam Twinning", "price": 110, "point": 19.5}]
    return {"id": "ev1", "bookmakers": [{"key": "espnbet", "last_update": when, "markets": [
        {"key": odds_api_free.PRA_ALT, "last_update": when, "outcomes": out}]}]} | over


LINES = {"id": "ev1", "bookmakers": [{"key": "espnbet", "last_update": "2026-01-15T20:00:00Z", "markets": [
    {"key": "spreads", "outcomes": [{"name": "North Quarry", "price": -110, "point": -4.5}, {"name": "Pebble Coast", "price": -110, "point": 4.5}]}]}]}


def test_odds_refresh_is_budgeted_and_exact(con, setenv, monkeypatch):
    setenv(ODDS_API_KEY="abc123secret")
    calls = []

    def fake(url, **kw):
        calls.append(url)
        if url.endswith("/events"):
            return Reply(EVENTS)
        return Reply([LINES] if url.endswith("basketball_nba/odds") else _odds(iso(real_now())), headers=HEAD)

    monkeypatch.setattr(odds_api_free, "http_get", fake)
    con.execute("UPDATE games SET tip_utc='2026-01-16T00:00:00Z'")
    r = odds_api_free.refresh_slate(con, ["0029900001"], automatic=False)
    assert r["events_matched"] == 1                                 # the unknown matchup is left out
    q = db.rows(con, "SELECT * FROM market_quotes WHERE market_type='player_pra' ORDER BY threshold")
    # Under is ignored, and a name shared by two players is queued instead of guessed.
    assert [(x["threshold"], x["odds_american"], x["jurisdiction"]) for x in q] == [(20, -150, None), (21, 120, None)]
    assert q[0]["book_id"] == "thescore_bet" and not q[0]["confirmed"]
    assert db.one(con, "SELECT raw_value v FROM identity_review_queue")["v"] == "Sam Twinning"
    assert {x["side"]: x["line"] for x in db.rows(con, "SELECT * FROM market_quotes WHERE market_type='spread'")} == {"home": -4.5, "away": 4.5}
    n = len(calls)
    odds_api_free.refresh_slate(con, ["0029900001"], automatic=False)
    assert not [c for c in calls[n:] if "ev1/odds" in c]            # still fresh, so no second charge


def test_rejected_key_releases_the_credit(con, setenv, monkeypatch):
    setenv(ODDS_API_KEY="abc123secret")

    def refuse(*a, **k):
        raise base.ProviderError("invalid_key", "HTTP 401")

    monkeypatch.setattr(odds_api_free, "http_get", refuse)
    with pytest.raises(base.ProviderError):
        odds_api_free.fetch_pra(con, "0029900001", "ev1")
    assert quota.state(con).committed == 0


def test_paid_requests_are_never_retried(con, setenv, monkeypatch):
    setenv(ODDS_API_KEY="abc123secret")
    seen = {}
    monkeypatch.setattr(odds_api_free, "http_get", lambda *a, **k: seen.update(k) or Reply(_odds(iso(real_now())), headers=HEAD))
    odds_api_free.fetch_pra(con, "0029900001", "ev1")
    assert seen["retries"] == 0


@pytest.mark.parametrize("path", ["/v1/stats", "/v1/player_injuries", "/v1/odds", "/v2/odds", "/v1/lineups", "/v1/season_averages"])
def test_balldontlie_paid_paths_are_unreachable(setenv, monkeypatch, path):
    setenv(BALLDONTLIE_API_KEY="k")
    monkeypatch.setattr(balldontlie_free, "http_get", lambda *a, **k: pytest.fail("a request left"))
    with pytest.raises(base.ProviderError):
        balldontlie_free.get(path)


def test_balldontlie_stays_below_its_rate_limit():
    assert balldontlie_free._gate.seconds >= 12


@pytest.mark.parametrize("code,status", [(401, "invalid_key"), (403, "blocked"), (429, "throttled"), (404, "unexpected_response")])
def test_http_errors_are_classified_without_retry(monkeypatch, code, status):
    calls = []
    monkeypatch.setattr(base.requests, "get", lambda *a, **k: calls.append(1) or Reply(status=code))
    with pytest.raises(base.ProviderError) as e:
        base.http_get("https://example.invalid")
    assert e.value.status == status and len(calls) == 1
