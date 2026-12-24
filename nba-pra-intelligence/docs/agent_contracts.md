# Agent contracts

Each "agent" is a typed Python function. One orchestrator (`backend/app/orchestration/dag.py`) runs them in a fixed order and records
every attempt in `task_runs`. No worker calls a language model, and no free text decides whether a line qualifies.

The machine-readable version is `config/agents.yaml`, and a test checks that both the file and the code it names exist.

| Worker | What it does | Code | Providers | Hard limits |
|---|---|---|---|---|
| NBA Data Ingestion | Download the schedule, rosters and box scores in league-wide pulls. | `app.agents.pipeline:ingest_stats` | nba_stats | Never one request per player. Never replace good data with an empty response. |
| Data Engineering and QA | Reconcile player totals with team totals and record every difference. | `app.agents.pipeline:quality_check` | none | Record problems, never edit a box score to fit. |
| Injury Intelligence | Read the official injury report as it stood at a point in time. | `app.agents.pipeline:ingest_injuries` | nba_injuries | Not submitted is unknown, never healthy. No diagnosis and no guessed file names. |
| Rotation Intelligence | Measure minutes left by absent players and taken back by returning ones. | `app.modeling.features:_rotation` | none | Uses only games before the slate. |
| Player Performance | Summarise recent windows, rates and how often a player falls short. | `app.agents.slate:windows` | none | Games not played are never counted as zeros. |
| Team Matchup | Estimate what an opponent allows each position, pulled toward the league. | `app.modeling.features:_opponent_allowance` | none | Small samples are shrunk. |
| Game Environment | Estimate pace, rest and expected margin. | `app.modeling.features:_team_features` | none | A market spread is used only when it was stored before the cutoff. |
| Player Coverage | Check that every team shows its leading players, with a reason for each one left out. | `app.agents.pipeline:coverage_check` | none | A gap is reported, never hidden. |
| Sportsbook Market | Collect exact prices inside the free credit budget. | `app.agents.pipeline:ingest_markets` | odds_api | Reserve a credit before every paid request. Never infer a price. Never log in to a bookmaker. |
| Forecast and Simulation | Forecast minutes and production, then simulate each game as a whole. | `app.agents.pipeline:forecast_players` | none | Same inputs and seed give the same answer. Minutes add up to the team total. |
| Historical Validation | Score forecasts on games the model had not seen. | `app.modeling.validate:walk_forward` | none | Train strictly before test. Several lines for one player count once. |
| Correlation Research | Estimate how legs in one game move together. | `app.agents.tickets:joint` | none | Never multiply same-game legs as if unrelated. |
| Candidate Builder | Assemble each ticket from lines that pass every hard check. | `app.agents.pipeline:build_ticket` | none | Floors are compared at full precision. Fewer legs rather than weaker ones. |
| Independent Review | Recompute a finished ticket from raw values and block it if anything disagrees. | `app.agents.tickets:review` | none | Trusts no upstream result. |
| Postgame Audit | Settle paper tickets and split each miss into minutes and production. | `app.agents.pipeline:postgame` | nba_stats | Published forecasts never change. No cause is claimed without evidence in the box score. |
| Model Improvement | Train a challenger and promote it only when the gates pass. | `app.modeling.registry:train` | none | Gates decide, not the model that was trained. |

## Order of a refresh

1. Download stats, then cross-check the schedule and reconcile box scores.
2. Download the injury report.
3. Set the cutoff time. Nothing that arrives later can reach this forecast.
4. Check rosters, forecast, check coverage, publish.
5. Get prices if credits were approved, then build and review both tickets.

A step that needs a failed step is marked `BLOCKED`, not run with missing data. A failed injury download does not stop the forecast: teams
without a report are shown as unknown and cannot qualify.

## Statuses

`RUNNING`, `PASSED`, `BLOCKED` (cannot give a trustworthy result), `FAILED` (something broke), `SKIPPED` (nothing to do).
