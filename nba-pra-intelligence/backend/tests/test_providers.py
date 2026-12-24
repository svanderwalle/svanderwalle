import io
from datetime import datetime

import pandas as pd
import pytest
from conftest import STAMP

from app import db
from app.agents import slate
from app.clock import iso, now, parse
from app.providers import base, manual, nba_injuries, nba_stats
from app.providers.identity import match_player, match_team

X = {"date": 23, "time": 120, "matchup": 200, "team": 262, "player": 422, "status": 584, "reason": 662}
DAY = "2026-01-15"
GAME = "0029900001"


def make_pdf(lines, header=True, stamp="Injury Report: 01/15/26 05:30 PM"):
    """lines: (y, {column: text}). Laid out like the official report."""
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(842, 595))
    c.setFont("Helvetica", 8)
    c.drawString(300, 560, stamp)
    if header:
        for k, t in {"date": "Game Date", "time": "Game Time", "matchup": "Matchup", "team": "Team", "player": "Player Name",
                     "status": "Current Status", "reason": "Reason"}.items():
            c.drawString(X[k], 530, t)
    pages = lines if lines and isinstance(lines[0], list) else [lines]
    for i, page in enumerate(pages, 1):
        if i > 1:                               # like the real file: later pages repeat the stamp but not the header
            c.showPage()
            c.setFont("Helvetica", 8)
            c.drawString(300, 560, stamp)
        for y, cells in page:
            for k, t in cells.items():
                c.drawString(X[k], y, t)
        c.drawString(X["team"] - 20, 30, f"Page {i} of {len(pages)}")
    c.save()
    return buf.getvalue()


FULL = [(500, {"date": "01/15/2026", "time": "07:00 (ET)", "matchup": "PEB@NOR", "team": "Pebble Coast", "player": "Larkin, Bo",
               "status": "Out", "reason": "Injury/Illness - Left Ankle; Sprain"}),
        (478, {"reason": "Injury/Illness - Right Knee; a long"}),
        (470, {"team": "North Quarry", "player": "Marlowe Jr., Zed", "status": "Questionable"}),
        (462, {"reason": "explanation that wraps"}),
        (440, {"player": "Asbury, Jon", "status": "Probable", "reason": "Rest"}),
        (420, {"player": "Nobody, Known", "status": "Out", "reason": "G League"})]


def test_team_carries_over_a_page_break(con):
    rep = nba_injuries.parse_pdf(make_pdf([FULL[:1], [(500, {"player": "Asbury, Jon", "status": "Out", "reason": "Rest"})]]))
    assert [(r.team, r.player) for r in rep.rows] == [("Pebble Coast", "Larkin, Bo"), ("Pebble Coast", "Asbury, Jon")]


def test_unmatched_name_that_could_be_a_teammate_blocks_the_team(con):
    row = nba_injuries.Row(DAY, "North Quarry", "Kestrel, Ivan", "out", "Rest")       # the roster has Ivo Kestrel
    nba_injuries.store(con, b"y", nba_injuries.Report(datetime(2026, 1, 15, 17, 30, tzinfo=nba_injuries.ET), [row]), "u")
    assert nba_injuries.availability(con, DAY, [1], "2026-01-15T23:00:00Z")["teams"][1]["unread_rows"] == 1


@pytest.mark.parametrize("stored", ["LA", "Los Angeles"])
def test_clippers_match_under_either_name(con, stored):
    con.execute("INSERT INTO teams VALUES(9,'LAC',?,'Clippers')", (stored,))
    assert match_team(con, "LA Clippers") == match_team(con, "Los Angeles Clippers") == match_team(con, "LAC") == 9


def test_row_without_a_known_team_blocks_the_day(con):
    row = nba_injuries.Row("2026-01-15", "Unreadable", "Larkin, Bo", "out", "Rest")
    ok = nba_injuries.Row("2026-01-15", "Pebble Coast", "Larkin, Bo", "probable", "Rest")
    at = datetime(2026, 1, 15, 17, 30, tzinfo=nba_injuries.ET)
    nba_injuries.store(con, b"x", nba_injuries.Report(at, [ok, row]), "u")
    team = con.execute("SELECT team_id FROM teams WHERE city='Pebble'").fetchone()[0]
    assert nba_injuries.availability(con, "2026-01-15", [team], "2026-01-15T23:00:00Z")["teams"][team]["unread_rows"] == 1


def test_injury_pdf(con):
    rep = nba_injuries.parse_pdf(make_pdf(FULL))
    assert iso(rep.reported_at) == "2026-01-15T22:30:00Z"
    got = {r.player: (r.team, r.designation, r.reason) for r in rep.rows}
    assert got["Larkin, Bo"] == ("Pebble Coast", "out", "Injury/Illness - Left Ankle; Sprain")
    assert got["Marlowe Jr., Zed"] == ("North Quarry", "questionable", "Injury/Illness - Right Knee; a long explanation that wraps")
    nba_injuries.store(con, b"a", rep, "u")
    assert nba_injuries.store(con, b"a", rep, "u") == 0             # the same file is stored once
    rows = {r["player_name_raw"]: r for r in db.rows(con, "SELECT * FROM injuries")}
    assert rows["Asbury, Jon"]["player_id"] == 103                  # accents and name order
    assert rows["Nobody, Known"]["needs_review"] == 0               # shares no name with the roster
    assert db.one(con, "SELECT 1 x FROM identity_review_queue WHERE raw_value='Nobody, Known'")
    av = nba_injuries.availability(con, DAY, [1, 2], "2026-01-15T23:00:00Z")
    assert av["players"][203]["designation"] == "out" and av["teams"][1]["submitted"]
    before = nba_injuries.availability(con, DAY, [1, 2], "2026-01-15T22:00:00Z")
    assert not before["players"] and not before["teams"][1]["submitted"]   # not visible before it was published


def test_not_yet_submitted_is_unknown_not_healthy(con):
    rep = nba_injuries.parse_pdf(make_pdf([(500, {"date": "01/15/2026", "matchup": "PEB@NOR", "team": "Pebble Coast", "reason": "NOT YET SUBMITTED"})]))
    nba_injuries.store(con, b"b", rep, "u")
    assert not nba_injuries.availability(con, DAY, [2], "2026-01-15T23:00:00Z")["teams"][2]["submitted"]


@pytest.mark.parametrize("body", [b"", b"<html>denied</html>", b"%PDF-1.4 broken"])
def test_unreadable_pdf(body):
    with pytest.raises(base.ProviderError):
        nba_injuries.parse_pdf(body)


def test_pdf_with_another_layout_is_refused():
    with pytest.raises(base.ProviderError):
        nba_injuries.parse_pdf(make_pdf([(500, {"team": "Something else"})], header=False, stamp="Newsletter"))


def test_links_come_from_the_page_and_only_official_hosts():
    page = """<a href="https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-01-15_01PM.pdf">a</a>
      <a href="https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-01-15_05_30PM.pdf">b</a>
      <a href="https://evil.example/Injury-Report_2026-01-16_05_30PM.pdf">c</a>"""
    got = nba_injuries.discover(page, "https://www.nba.com/injury-report")
    assert [u.split("2026-01-")[1] for u in got] == ["15_05_30PM.pdf", "15_01PM.pdf"] and all("evil" not in u for u in got)


def test_identity(con):
    assert match_team(con, "Pebble Coast") == match_team(con, "PEB") == 2 and match_team(con, "Nowhere") is None
    assert match_player(con, "Zed Marlowe", [1], "t") == 101        # suffix left out
    assert match_player(con, "Sam Twinning", [2], "t") is None      # two of them
    assert match_player(con, "Ivo Kestrel", [2], "t") is None       # wrong team
    assert db.one(con, "SELECT count(*) n FROM identity_review_queue")["n"] == 2


def quote(**kw):
    return manual.ManualQuote(**{"game_id": GAME, "player_id": 101, "line": 20, "odds_american": -150, "observed_at": "2026-01-15T19:55:00Z",
                                 "confirmed": True} | kw)


def test_manual_quote(con):
    assert manual.add_quote(con, quote()) == {"stored": True, "threshold": 20, "eligible_milestone": True}
    assert not manual.add_quote(con, quote())["stored"]
    assert not manual.add_quote(con, quote(line=22))["eligible_milestone"]
    with pytest.raises(ValueError, match="after tip-off"):
        manual.add_quote(con, quote(observed_at="2026-01-16T00:00:00Z"))
    with pytest.raises(ValueError, match="roster"):
        manual.add_quote(con, quote(player_id=999))


@pytest.mark.parametrize("kw", [{"odds_american": 50}, {"odds_american": 0}, {"line": -5}, {"observed_at": "2026-01-15T19:55:00"},
                                {"observed_at": "2999-01-01T00:00:00Z"}, {"period": "first_half"}])
def test_bad_manual_quotes(kw):
    with pytest.raises(ValueError):
        quote(**kw)


def test_quote_gates(con):
    at = "2026-01-15T20:00:00Z"
    manual.add_quote(con, quote())
    q = slate.current_quotes(con, DAY, at)[101, 20]
    assert slate.quote_blocks(q, at, False) == []
    assert slate.quote_blocks(None, at, False) == ["NO_QUOTE"]
    assert slate.quote_blocks(q, "2026-01-15T20:10:00Z", False) == []                 # exactly 15 minutes old
    assert slate.quote_blocks(q, "2026-01-15T20:10:01Z", False) == ["QUOTE_STALE"]
    assert slate.quote_blocks({**q, "confirmed": 0}, at, False) == ["QUOTE_UNCONFIRMED"]
    assert slate.quote_blocks({**q, "source": "odds_api"}, at, False) == ["BOOK_UNVERIFIED"]
    assert slate.quote_blocks({**q, "source": "odds_api"}, at, True) == []
    assert slate.quote_blocks({**q, "line_operator": "gt"}, at, False) == ["NOT_A_MILESTONE"]
    assert slate.current_quotes(con, DAY, "2026-01-15T19:00:00Z") == {}               # not known yet
    manual.add_quote(con, quote(sportsbook="another_book", line=25))
    assert (101, 25) not in slate.current_quotes(con, DAY, at)


def test_csv_import_is_unconfirmed(con):
    text = ("\ufeffgame_id,player_id,line,operator,odds_american,observed_at\n"
            f"{GAME},101,20,gte,-150,2026-01-15T19:55:00Z\n{GAME},101,25,gte,12,2026-01-15T19:55:00Z\n{GAME},999,20,gte,-150,2026-01-15T19:55:00Z\n")
    r = manual.import_csv(con, text)
    assert r["stored"] == 1 and [e["line"] for e in r["errors"]] == [3, 4]
    q = db.one(con, "SELECT * FROM market_quotes")
    assert q["confirmed"] == 0 and manual.confirm_quote(con, q["quote_id"])
    with pytest.raises(ValueError, match="missing columns"):
        manual.import_csv(con, "a,b\n1,2\n")


def test_feed_needs_five_matches_and_no_mismatch(con):
    row = {"source": "odds_api", "book_id": "thescore_bet", "jurisdiction": None, "game_id": GAME, "player_id": 101, "market_type": "player_pra",
           "side": "over", "line_operator": "gt", "odds_american": -110, "odds_decimal": 1.909, "source_as_of": STAMP, "ingested_at": STAMP}
    db.insert(con, "market_quotes", [row | {"line": 4.5 + 5 * i, "threshold": 5 + 5 * i} for i in range(6)])
    for i in range(1, 5):
        assert not manual.coverage_check(con, i, -110)["verified"]
    assert manual.coverage_check(con, 5, 100)["verified"]           # -110 and +100 are 10 cents apart
    assert not manual.coverage_check(con, 6, None)["verified"]      # not offered in the app


def test_manual_status_replaces_only_older_reports(con):
    rep = nba_injuries.parse_pdf(make_pdf(FULL))
    nba_injuries.store(con, b"a", rep, "u")
    a = {"game_id": GAME, "player_id": 101, "designation": "out", "source_note": "team post"}
    manual.add_availability(con, manual.ManualAvailability(**a, observed_at="2026-01-15T21:00:00Z"))
    late = "2026-01-15T23:30:00Z"
    assert nba_injuries.availability(con, DAY, [1, 2], late)["players"][101]["designation"] == "questionable"
    manual.add_availability(con, manual.ManualAvailability(**a, observed_at="2026-01-15T23:00:00Z"))
    assert nba_injuries.availability(con, DAY, [1, 2], late)["players"][101]["designation"] == "out"


def _logs():
    t = {"GAME_ID": "0029900000", "GAME_DATE": "2026-01-13", "MIN": 240, "FGA": 85, "FTA": 20, "OREB": 9, "TOV": 12, "REB": 44, "AST": 25}
    team = pd.DataFrame([{**t, "TEAM_ID": 1, "TEAM_ABBREVIATION": "NOR", "TEAM_NAME": "Quarry", "MATCHUP": "NOR vs. PEB", "PTS": 110},
                         {**t, "TEAM_ID": 2, "TEAM_ABBREVIATION": "PEB", "TEAM_NAME": "Coast", "MATCHUP": "PEB @ NOR", "PTS": 102}])
    p = {**t, "PF": 2, "MATCHUP": "NOR vs. PEB", "TEAM_ID": 1, "FGA": 15, "FTA": 4, "OREB": 1, "TOV": 2}
    player = pd.DataFrame([{**p, "PLAYER_ID": 101, "PLAYER_NAME": "Zed Marlowe Jr.", "MIN": 34, "PTS": 20, "REB": 5, "AST": 6},
                           {**p, "PLAYER_ID": 102, "PLAYER_NAME": "Ivo Kestrel", "MIN": 0, "PTS": 0, "REB": 0, "AST": 0}])
    return team, player


def test_log_storage_and_corrections(con):
    team, player = _logs()
    nba_stats.store_logs(con, "2025-26", "Regular Season", team, player)
    assert [r["player_id"] for r in db.rows(con, "SELECT player_id FROM player_boxscores")] == [101]    # 0 minutes is not a game played
    g = db.one(con, "SELECT home_team_id h, status FROM games WHERE game_id='0029900000'")
    assert g == {"h": 1, "status": "final"}

    def side(tid, players):
        return {"teamId": tid, "players": players}

    s = {"points": 21, "reboundsTotal": 5, "assists": 6, "fieldGoalsAttempted": 15, "freeThrowsAttempted": 4, "turnovers": 2,
         "reboundsOffensive": 1, "foulsPersonal": 2}
    zero = dict.fromkeys(s, 0)
    nba_stats.store_final_box(con, {"gameId": "0029900000", "homeTeam": side(1, [
        {"personId": 101, "name": "Zed Marlowe Jr.", "starter": "1", "statistics": {**s, "minutes": "PT34M21.00S"}},
        {"personId": 102, "name": "Ivo Kestrel", "starter": "0", "statistics": {**zero, "minutes": "PT00M00.00S"}, "notPlayingReason": "INACTIVE_INJURY"}]),
        "awayTeam": side(2, [])})
    b = {r["player_id"]: r for r in db.rows(con, "SELECT * FROM player_boxscores")}
    assert (b[101]["pts"], b[101]["seconds"], b[101]["version"]) == (21, 2061, 2)
    assert b[102]["played"] == 0 and b[102]["dnp_reason"] == "INACTIVE_INJURY"
    assert db.one(con, "SELECT count(*) n FROM box_corrections")["n"] == 1
    nba_stats.store_logs(con, "2025-26", "Regular Season", team, player)      # rounded minutes do not replace exact ones
    assert db.one(con, "SELECT seconds s FROM player_boxscores WHERE player_id=101")["s"] == 2061


def test_empty_download_keeps_what_is_stored(con):
    team, player = _logs()
    nba_stats.store_logs(con, "2025-26", "Regular Season", team, player)
    nba_stats.store_logs(con, "2025-26", "Regular Season", team.iloc[:0], player.iloc[:0])
    assert db.one(con, "SELECT count(*) n FROM player_boxscores")["n"] == 1


def test_season_label():
    assert nba_stats.season_of(parse("2026-01-15T00:00:00Z").date()) == "2025-26"
    assert nba_stats.season_of(parse("2026-10-25T00:00:00Z").date()) == "2026-27"
    assert now().tzinfo is not None
