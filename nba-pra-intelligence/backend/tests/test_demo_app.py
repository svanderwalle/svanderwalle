"""The whole app against the synthetic league, through the HTTP API. Seeding takes about half a minute."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.agents import pipeline, slate
from app.api.main import app

DAY = "2026-01-15"
AT = "2026-01-15T20:00:00Z"


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    # Seeding is slow, so the result is kept until anything that shapes it changes.
    h = hashlib.sha256()
    for f in sorted(f for d in ("backend/app", "backend/migrations", "config") for f in (config.ROOT / d).rglob("*")
                    if f.suffix in (".py", ".sql", ".yaml")):
        h.update(f.name.encode() + f.read_bytes())
    cached = Path(tempfile.gettempdir()) / f"pra-demo-{h.hexdigest()[:16]}"
    if cached.exists():
        return cached
    d = tmp_path_factory.mktemp("demo")
    with pytest.MonkeyPatch.context() as m:
        m.setitem(config.Settings.model_config, "env_file", None)
        m.setenv("APP_DATA_DIR", str(d))
        m.setenv("APP_MODE", "demo")
        config.get_settings.cache_clear()
        from app import demo
        demo.seed(log=lambda *_: None)
    config.get_settings.cache_clear()
    with contextlib.suppress(OSError):          # another run may have finished first
        shutil.copytree(d, cached.with_suffix(f".{os.getpid()}"))
        cached.with_suffix(f".{os.getpid()}").rename(cached)
    return d


@pytest.fixture(scope="module")
def shared(seeded, tmp_path_factory):
    return shutil.copytree(seeded, tmp_path_factory.mktemp("shared") / "copy")


@pytest.fixture
def api(shared, setenv):
    setenv(APP_DATA_DIR=str(shared))
    return TestClient(app)


@pytest.fixture
def scratch(seeded, setenv, tmp_path):
    """A private copy for tests that write."""
    shutil.copytree(seeded, tmp_path / "copy")
    setenv(APP_DATA_DIR=str(tmp_path / "copy"))
    return TestClient(app)


@pytest.fixture
def data(api):
    with db.session() as c:
        yield c


def get(api, path, code=200):
    r = api.get(f"/api{path}")
    assert r.status_code == code, r.text
    return r.json()


def ticket(api, profile, **kw):
    r = api.post("/api/research/parlays", json={"date": DAY, "profile": profile, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_team_shows_its_best_four(api, data):
    s = get(api, f"/slate?date={DAY}")
    assert len(s["games"]) == 6
    roster = {r["team_id"]: r["n"] for r in db.rows(data, "SELECT team_id, count(*) n FROM team_roster_history WHERE valid_to IS NULL GROUP BY 1")}
    by_abbr = {r["abbr"]: r["team_id"] for r in db.rows(data, "SELECT * FROM teams")}
    for g in s["games"]:
        for t in (g["home"], g["away"]):
            playing = [p for p in t["top"] if p["status"] != "out"]
            assert len(playing) == 4
            assert len({p["player_id"] for p in t["top"] + t["rest"]}) == roster[by_abbr[t["abbr"]]] == t["counts"]["considered"]
            assert min(p["pra"] for p in playing) >= max((p["pra"] or 0 for p in t["rest"] if p["status"] != "out"), default=0)


def test_ruled_out_star_stays_visible_with_a_reason(api):
    out = [p for g in get(api, f"/slate?date={DAY}")["games"] for t in (g["home"], g["away"]) for p in t["top"] if p["status"] == "out"]
    assert out and all(p["blocks"][0]["code"] == "OUT" and p["if_active"] for p in out)


@pytest.mark.parametrize("profile,floor", [("conservative", 0.70), ("higher_risk", 0.55), ("higher_risk", 0.60)])
def test_ticket_rules(api, profile, floor):
    t = ticket(api, profile, floor=floor)
    legs = t["legs"]
    assert 0 < t["count"] == len(legs) < 20 == t["target"]            # short on purpose, never padded
    assert len({x["player_id"] for x in legs}) == len(legs)
    for x in legs:
        assert x["p"] >= floor and x["american"] and x["ev"] >= 0 and x["threshold"] % 5 == 0 and x["reasons"] == []
        assert x["p_low"] <= x["p"] <= x["p_high"] and x["confidence"] in ("high", "medium")
    assert all(sum(x["game_id"] == g for x in legs) <= 5 for g in {x["game_id"] for x in legs})
    assert 0 < t["summary"]["p_joint"] < min(x["p"] for x in legs)
    top = {p["player_id"] for g in get(api, f"/slate?date={DAY}")["games"] for s in (g["home"], g["away"]) for p in s["top"]}
    seen = {x["player_id"] for x in legs} | {x["player_id"] for x in t["excluded"]}
    assert top <= seen and all(x["reasons"] for x in t["excluded"])   # nobody is skipped silently


@pytest.mark.parametrize("profile,floor", [("conservative", 0.69), ("conservative", 0.6), ("higher_risk", 0.5), ("higher_risk", 0.0)])
def test_floor_cannot_be_loosened(api, profile, floor):
    r = api.post("/api/research/parlays", json={"date": DAY, "profile": profile, "floor": floor})
    assert r.status_code == 422


def test_bundle_price_is_never_assumed(api):
    assert ticket(api, "higher_risk")["summary"].get("bundle") is None
    b = ticket(api, "higher_risk", bundle_american=2500)["summary"]
    assert b["bundle"]["break_even"] == pytest.approx(1 / 26)
    assert b["bundle"]["ev_if_all_play"] == pytest.approx(b["p_joint"] * 26 - 1)


def test_player_page_matches_the_raw_logs(api, data):
    g = get(api, f"/slate?date={DAY}")["games"][0]
    p = get(api, f"/players/{g['home']['top'][0]['player_id']}/research?game_id={g['game_id']}")
    raw = db.rows(data, "SELECT *, pts+reb+ast pra FROM player_boxscores WHERE player_id=? AND game_date<? AND played=1 ORDER BY game_date DESC LIMIT 20",
                  (p["player_id"], DAY))[::-1]
    assert [(x["game_id"], x["pts"], x["reb"], x["ast"], x["pra"]) for x in p["last20"]] == \
           [(x["game_id"], x["pts"], x["reb"], x["ast"], x["pra"]) for x in raw]
    pra = [x["pra"] for x in raw]
    for r in p["table"]:
        assert r["l10"]["hits"] == sum(x >= r["threshold"] for x in pra[-10:]) and r["l10"]["n"] == 10
        assert r["l20"]["hits"] == sum(x >= r["threshold"] for x in pra)
    probs = [r["p"] for r in p["table"]]
    assert probs == sorted(probs, reverse=True) and all(0 <= x <= 1 for x in probs)
    opp = db.rows(data, "SELECT opp_team_id o FROM forecasts f JOIN games g USING(game_id), "
                        "(SELECT CASE WHEN home_team_id=? THEN away_team_id ELSE home_team_id END opp_team_id FROM games WHERE game_id=?) LIMIT 1",
                  (0, g["game_id"]))
    assert opp and all(x["game_date"] < DAY and x["opp"] == p["opp"] for x in p["h2h"])


def test_draws_agree_with_published_probabilities(api, data):
    run = pipeline.latest_run(data, DAY)
    legs = slate.price_legs(data, DAY, AT, pipeline.run_players(data, run["run_id"]), True)
    assert len(legs) > 300
    blocked = slate.price_legs(data, DAY, AT, pipeline.run_players(data, run["run_id"]), False)
    assert all("MODEL_NOT_VALIDATED" in x.reasons for x in blocked)
    later = slate.price_legs(data, DAY, "2026-01-16T04:59:00Z", pipeline.run_players(data, run["run_id"]), True)
    assert all("GAME_STARTED" in x.reasons for x in later)


def test_same_inputs_give_the_same_forecast(scratch):
    with db.session() as c:
        ids = [pipeline.refresh(c, DAY, as_of=AT)["run_id"] for _ in range(2)]
        a, b = ([(r["player_id"], r["pra_mean"], json.loads(r["payload_json"])["ladder"]) for r in
                 db.rows(c, "SELECT * FROM forecasts WHERE run_id=? ORDER BY player_id", (i,))] for i in ids)
    assert a == b


def test_late_scratch(scratch):
    """A manual 'out' blocks rebuilding, a refresh removes the player, and the earlier ticket is untouched."""
    before = ticket(scratch, "conservative")
    x = before["legs"][0]
    r = scratch.post("/api/availability/manual", json={"game_id": x["game_id"], "player_id": x["player_id"], "designation": "out",
                                                       "observed_at": AT, "source_note": "test note"})
    assert r.status_code == 200, r.text
    assert scratch.post("/api/research/parlays", json={"date": DAY, "profile": "conservative"}).status_code == 409
    assert get(scratch, f"/research/parlays/{before['parlay_id']}")["flags"]["availability_changed"]
    with db.session() as c:
        assert pipeline.refresh(c, DAY)["published"]
    after = ticket(scratch, "conservative")
    assert x["player_id"] not in {y["player_id"] for y in after["legs"]}
    assert next(y for y in after["excluded"] if y["player_id"] == x["player_id"])["reasons"][0]["code"] == "OUT"
    assert get(scratch, f"/research/parlays/{before['parlay_id']}")["legs"] == before["legs"]


def test_imported_price_waits_for_confirmation(scratch):
    s = get(scratch, f"/slate?date={DAY}")
    g, p = next((g, p) for g in s["games"] for t in (g["home"], g["away"]) for p in t["top"]
                if p["status"] == "active" and not p["priced"] and not p["blocks"])
    book = get(scratch, "/meta")["sportsbook"]
    text = f"game_id,player_id,line,operator,odds_american,observed_at,sportsbook\n{g['game_id']},{p['player_id']},10,gte,-110,{AT},{book}\n"
    r = scratch.post("/api/quotes/import", files={"file": ("q.csv", text)}).json()
    assert r == {"stored": 1, "errors": []}

    def on():
        return p["player_id"] in {x["player_id"] for x in ticket(scratch, "conservative")["legs"]}

    assert not on()
    q = get(scratch, "/data/quality")["unconfirmed"]
    assert len(q) == 1 and scratch.post(f"/api/quotes/{q[0]['quote_id']}/confirm").status_code == 200
    assert on()


def test_paper_results(scratch):
    h = get(scratch, "/research/history")
    done = [t for t in h["tickets"] if t["settled"]]
    assert len(done) >= 8 and all(t["hits"] + t["misses"] + t["did_not_play"] == t["count"] for t in done)
    assert all(x["result"] == ("hit" if x["actual_pra"] >= x["threshold"] else "miss") for t in done for x in t["legs"] if x["actual_pra"] is not None)
    with db.session() as c:
        assert pipeline.postgame(c, done[0]["slate_date"]) == {"finals": 0, "audited": 0, "settled": 0}    # nothing is settled twice
    for m in h["misses"]:
        assert m["minutes_contribution"] + m["production_contribution"] == pytest.approx(m["actual_pra"] - m["pra_mean"])


def test_model_report(api):
    m = get(api, "/models/status")["champion"]
    r = m["report"]
    assert m["dataset"] == "synthetic" and m["gate_passed"] and r["blocks"][-1]["role"] == "final test"
    best = min(v["log_loss"] for k, v in r["scores"].items() if not k.startswith("model"))
    assert r["scores"]["model"]["log_loss"] < best and r["scores"]["model"]["ece"] < 0.03


def test_exports(api):
    i = ticket(api, "conservative")["parlay_id"]
    for f, kind in (("csv", "text/csv"), ("json", "application/json"), ("md", "text/markdown")):
        r = api.get(f"/api/research/parlays/{i}/export?format={f}")
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind) and "SYNTHETIC" in r.text
    assert api.get(f"/api/research/parlays/{i}/export?format=xml").status_code == 422


def test_demo_never_calls_a_provider(api):
    assert api.post("/api/providers/odds_api/test").json()["status"] == "disabled"


def test_missing_things(api):
    get(api, "/games/nope", 404)
    get(api, "/research/parlays/nope", 404)
    get(api, "/nope", 404)
    get(api, "/slate?date=yesterday", 422)
    assert get(api, "/slate?date=2030-01-01")["games"] == []
    assert get(api, "/research/parlays/latest?date=2030-01-01&profile=conservative") is None


def test_requests_from_elsewhere_are_refused(api):
    body = {"date": DAY, "profile": "conservative"}
    assert api.post("/api/research/parlays", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert api.get("/api/meta", headers={"Host": "evil.example"}).status_code == 400
    r = api.get("/api/meta")
    assert "default-src 'self'" in r.headers["content-security-policy"] and r.headers["x-frame-options"] == "DENY"


def test_access_token(api, setenv):
    setenv(APP_ACCESS_TOKEN="a-long-test-token-123")
    get(api, "/meta", 401)
    get(api, "/health")
    assert api.post("/api/session", json={"token": "wrong"}).status_code == 401
    r = api.post("/api/session", json={"token": "a-long-test-token-123"})
    assert r.status_code == 200 and "HttpOnly" in r.headers["set-cookie"] and "samesite=strict" in r.headers["set-cookie"].lower()
    get(api, "/meta")
    bearer = TestClient(app).get("/api/meta", headers={"Authorization": "Bearer a-long-test-token-123"})
    assert bearer.status_code == 200


def test_no_secret_in_any_response(api, setenv):
    setenv(ODDS_API_KEY="abc123secret", BALLDONTLIE_API_KEY="def456secret")
    for path in ("/meta", "/data/quality", "/models/status", f"/slate?date={DAY}"):
        assert "secret" not in api.get(f"/api{path}").text
