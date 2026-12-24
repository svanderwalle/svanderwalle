CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- Identity ---------------------------------------------------------------
CREATE TABLE teams(team_id INTEGER PRIMARY KEY, abbr TEXT NOT NULL, city TEXT NOT NULL, name TEXT NOT NULL);
CREATE TABLE players(
  player_id INTEGER PRIMARY KEY, display_name TEXT NOT NULL,
  position TEXT, pos_group TEXT NOT NULL DEFAULT 'U' CHECK(pos_group IN ('G','F','C','U')),
  source_name TEXT NOT NULL, ingested_at TEXT NOT NULL);
CREATE TABLE team_roster_history(
  player_id INTEGER NOT NULL REFERENCES players, team_id INTEGER NOT NULL REFERENCES teams,
  valid_from TEXT NOT NULL, valid_to TEXT, recorded_at TEXT NOT NULL, source_name TEXT NOT NULL,
  PRIMARY KEY(player_id, valid_from));
CREATE UNIQUE INDEX one_current_team ON team_roster_history(player_id) WHERE valid_to IS NULL;
CREATE TABLE external_ids(
  provider TEXT NOT NULL, kind TEXT NOT NULL, external_id TEXT NOT NULL, canonical_id TEXT NOT NULL,
  recorded_at TEXT NOT NULL, PRIMARY KEY(provider, kind, external_id));
CREATE TABLE identity_review_queue(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, kind TEXT NOT NULL, raw_value TEXT NOT NULL,
  context TEXT, state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open','resolved')),
  created_at TEXT NOT NULL, UNIQUE(provider, kind, raw_value, context));

-- Games and results ------------------------------------------------------
CREATE TABLE games(
  game_id TEXT PRIMARY KEY, season TEXT NOT NULL, season_type TEXT NOT NULL,
  game_date TEXT NOT NULL, tip_utc TEXT, home_team_id INTEGER NOT NULL REFERENCES teams,
  away_team_id INTEGER NOT NULL REFERENCES teams,
  status TEXT NOT NULL CHECK(status IN ('scheduled','live','final','postponed')),
  arena TEXT, neutral INTEGER NOT NULL DEFAULT 0, source_name TEXT NOT NULL, ingested_at TEXT NOT NULL,
  CHECK(home_team_id <> away_team_id));
CREATE INDEX games_by_date ON games(game_date);
CREATE TABLE team_boxscores(
  game_id TEXT NOT NULL, team_id INTEGER NOT NULL REFERENCES teams, opp_team_id INTEGER NOT NULL,
  season TEXT NOT NULL, game_date TEXT NOT NULL, home INTEGER NOT NULL, minutes REAL NOT NULL,
  pts INTEGER NOT NULL, reb INTEGER, ast INTEGER, fga INTEGER, fta INTEGER, oreb INTEGER, tov INTEGER,
  source_name TEXT NOT NULL, ingested_at TEXT NOT NULL, PRIMARY KEY(game_id, team_id));
CREATE TABLE player_boxscores(
  game_id TEXT NOT NULL, player_id INTEGER NOT NULL REFERENCES players, team_id INTEGER NOT NULL,
  opp_team_id INTEGER NOT NULL, season TEXT NOT NULL, game_date TEXT NOT NULL, home INTEGER NOT NULL,
  seconds INTEGER NOT NULL, seconds_exact INTEGER NOT NULL DEFAULT 0, played INTEGER NOT NULL,
  starter INTEGER, pts INTEGER NOT NULL, reb INTEGER NOT NULL, ast INTEGER NOT NULL,
  fga INTEGER, fta INTEGER, tov INTEGER, oreb INTEGER, pf INTEGER, dnp_reason TEXT,
  version INTEGER NOT NULL DEFAULT 1, source_name TEXT NOT NULL, ingested_at TEXT NOT NULL,
  PRIMARY KEY(game_id, player_id), CHECK(played = (seconds > 0)));
CREATE INDEX box_by_player ON player_boxscores(player_id, game_date);
CREATE TABLE box_corrections(
  id INTEGER PRIMARY KEY, game_id TEXT, player_id INTEGER, old_json TEXT, new_json TEXT, corrected_at TEXT);

-- Availability -----------------------------------------------------------
CREATE TABLE injury_reports(
  report_id INTEGER PRIMARY KEY, source_name TEXT NOT NULL, url TEXT, sha256 TEXT NOT NULL UNIQUE,
  reported_at TEXT NOT NULL, ingested_at TEXT NOT NULL, row_count INTEGER NOT NULL);
CREATE TABLE injuries(
  id INTEGER PRIMARY KEY, report_id INTEGER NOT NULL REFERENCES injury_reports,
  game_date TEXT NOT NULL, team_id INTEGER, player_id INTEGER, player_name_raw TEXT,
  designation TEXT NOT NULL
    CHECK(designation IN ('out','doubtful','questionable','probable','available','not_submitted')),
  reason TEXT, reported_at TEXT NOT NULL, needs_review INTEGER NOT NULL DEFAULT 0);
CREATE INDEX injuries_lookup ON injuries(game_date, team_id, reported_at);

-- Markets ----------------------------------------------------------------
CREATE TABLE market_quotes(
  quote_id INTEGER PRIMARY KEY, source TEXT NOT NULL CHECK(source IN ('odds_api','manual','synthetic')),
  book_id TEXT NOT NULL, jurisdiction TEXT, game_id TEXT NOT NULL, player_id INTEGER,
  market_type TEXT NOT NULL CHECK(market_type IN ('player_pra','h2h','spread','total')),
  period TEXT NOT NULL DEFAULT 'full_game', side TEXT NOT NULL, line REAL,
  line_operator TEXT CHECK(line_operator IN ('gte','gt')), threshold INTEGER,
  odds_american INTEGER NOT NULL, odds_decimal REAL NOT NULL, source_as_of TEXT NOT NULL,
  ingested_at TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0, note TEXT, raw_json TEXT);
CREATE INDEX quotes_lookup ON market_quotes(game_id, market_type, player_id, threshold, source_as_of);
CREATE UNIQUE INDEX quotes_dedupe ON market_quotes(
  source, book_id, game_id, ifnull(player_id,0), market_type, side, ifnull(line,0), ifnull(line_operator,''),
  odds_american, source_as_of);
CREATE TABLE book_coverage_checks(
  id INTEGER PRIMARY KEY, quote_id INTEGER NOT NULL UNIQUE REFERENCES market_quotes,
  observed_american INTEGER, matched INTEGER NOT NULL, checked_at TEXT NOT NULL);
CREATE TABLE provider_quota_ledger(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, period_key TEXT NOT NULL, endpoint TEXT NOT NULL,
  request_hash TEXT NOT NULL, reserved INTEGER NOT NULL, actual INTEGER,
  state TEXT NOT NULL CHECK(state IN ('reserved','settled','released')),
  remaining_header INTEGER, used_header INTEGER, created_at TEXT NOT NULL, settled_at TEXT);

-- Sources and operations -------------------------------------------------
CREATE TABLE ingestion_snapshots(
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL,
  sha256 TEXT NOT NULL, row_count INTEGER, ingested_at TEXT NOT NULL);
CREATE TABLE source_health(
  provider TEXT PRIMARY KEY, status TEXT NOT NULL, last_attempt TEXT, last_success TEXT,
  source_as_of TEXT, last_error TEXT, details TEXT);
CREATE TABLE data_quality_events(
  id INTEGER PRIMARY KEY, run_id TEXT, severity TEXT NOT NULL, code TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL);
CREATE TABLE runs(
  run_id TEXT PRIMARY KEY, kind TEXT NOT NULL, slate_date TEXT, as_of TEXT NOT NULL, state TEXT NOT NULL,
  model_version TEXT, calibration_version TEXT, input_hash TEXT, summary_json TEXT, created_at TEXT NOT NULL);
CREATE TABLE task_runs(
  run_id TEXT NOT NULL, task_id TEXT NOT NULL, attempt INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('QUEUED','RUNNING','PASSED','BLOCKED','FAILED','SKIPPED')),
  message TEXT, output_hash TEXT, started_at TEXT, finished_at TEXT, PRIMARY KEY(run_id, task_id));

-- Forecasts (append-only, triggers below) --------------------------------
CREATE TABLE feature_snapshots(
  run_id TEXT NOT NULL, player_id INTEGER NOT NULL, game_id TEXT NOT NULL, features_json TEXT NOT NULL,
  PRIMARY KEY(run_id, player_id));
CREATE TABLE forecasts(
  forecast_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, game_id TEXT NOT NULL,
  player_id INTEGER NOT NULL, team_id INTEGER NOT NULL, as_of TEXT NOT NULL, model_version TEXT,
  rank_all INTEGER, rank_eligible INTEGER, availability TEXT NOT NULL, confidence TEXT,
  minutes_mean REAL, pra_mean REAL, payload_json TEXT NOT NULL, UNIQUE(run_id, player_id));
CREATE TABLE leg_evaluations(
  leg_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, game_id TEXT NOT NULL,
  player_id INTEGER NOT NULL, threshold INTEGER NOT NULL, quote_id INTEGER REFERENCES market_quotes,
  p_hit REAL, p_low REAL, p_high REAL, ev_conditional REAL, confidence TEXT,
  reasons_json TEXT NOT NULL, UNIQUE(run_id, player_id, threshold));
CREATE TABLE coverage_audit(
  run_id TEXT NOT NULL, player_id INTEGER NOT NULL, status TEXT NOT NULL, detail TEXT,
  PRIMARY KEY(run_id, player_id));
CREATE TABLE parlay_runs(
  parlay_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, profile TEXT NOT NULL, floor REAL NOT NULL,
  as_of TEXT NOT NULL, state TEXT NOT NULL, target_count INTEGER NOT NULL, actual_count INTEGER NOT NULL,
  p_joint REAL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE parlay_legs(
  parlay_id TEXT NOT NULL REFERENCES parlay_runs, seq INTEGER NOT NULL, game_id TEXT NOT NULL,
  player_id INTEGER NOT NULL, threshold INTEGER NOT NULL, p_hit REAL NOT NULL, odds_american INTEGER NOT NULL,
  quote_id INTEGER, PRIMARY KEY(parlay_id, seq), UNIQUE(parlay_id, player_id));
CREATE TABLE settlements(
  parlay_id TEXT NOT NULL, seq INTEGER NOT NULL, rule_version TEXT NOT NULL,
  result TEXT NOT NULL CHECK(result IN ('hit','miss','did_not_play')), actual_pra INTEGER, settled_at TEXT NOT NULL,
  PRIMARY KEY(parlay_id, seq));
CREATE TABLE error_attribution(
  forecast_id INTEGER PRIMARY KEY REFERENCES forecasts, played INTEGER NOT NULL, actual_minutes REAL,
  actual_pra INTEGER, minutes_contribution REAL, production_contribution REAL,
  category TEXT NOT NULL, detail_json TEXT, audited_at TEXT NOT NULL);

-- Models -----------------------------------------------------------------
CREATE TABLE model_registry(
  version TEXT PRIMARY KEY, created_at TEXT NOT NULL, variant TEXT NOT NULL, dataset TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('champion','challenger','retired','rejected')),
  gate_passed INTEGER NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL, report_json TEXT NOT NULL);
CREATE TABLE calibration_metrics(
  version TEXT NOT NULL, segment TEXT NOT NULL, bucket TEXT NOT NULL, player_games INTEGER NOT NULL,
  mean_p REAL, observed REAL, ci_low REAL, ci_high REAL, supported INTEGER NOT NULL,
  PRIMARY KEY(version, segment, bucket));
CREATE TABLE model_promotion_reviews(
  id INTEGER PRIMARY KEY, version TEXT NOT NULL, decision TEXT NOT NULL, reasons TEXT NOT NULL, reviewed_at TEXT NOT NULL);

-- Published research is immutable.
CREATE TRIGGER forecasts_frozen BEFORE UPDATE ON forecasts BEGIN SELECT RAISE(ABORT,'forecasts are immutable'); END;
CREATE TRIGGER legs_frozen BEFORE UPDATE ON leg_evaluations BEGIN SELECT RAISE(ABORT,'leg evaluations are immutable'); END;
CREATE TRIGGER parlays_frozen BEFORE UPDATE ON parlay_runs BEGIN SELECT RAISE(ABORT,'parlays are immutable'); END;
CREATE TRIGGER parlay_legs_frozen BEFORE UPDATE ON parlay_legs BEGIN SELECT RAISE(ABORT,'parlay legs are immutable'); END;
