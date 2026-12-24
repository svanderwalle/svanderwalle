# Data dictionary

One SQLite file per mode: `data/demo/app.sqlite` and `data/live/app.sqlite`. Times are UTC. Probabilities run from 0 to 1. Empty means
unknown, never zero. The full schema is `backend/migrations/001_init.sql`.

## Key fields

| Field | Meaning |
|---|---|
| `pra` | `pts + reb + ast` from the box score |
| `seconds`, `played` | Time on court. Games not played have `played = 0` and are left out of averages. |
| `threshold` | Milestone. 25 means 25 or more. |
| `line`, `line_operator` | The line as offered: 25 with `gte`, or 24.5 with `gt` |
| `source_as_of`, `ingested_at` | When the source published it, and when the app received it |
| `as_of` | Cutoff of a forecast. Later information cannot be used. |
| `p_hit`, `p_low`, `p_high` | Chance of reaching the milestone if the player plays, and its uncertainty range |
| `p_joint` | Chance that every leg hits, if everyone plays |
| `ev_conditional` | Expected profit per unit at the stored price, if the player plays |
| `rank_all`, `rank_eligible` | Rank on the team by forecast PRA: everyone, and everyone not ruled out |
| `confidence` | high, medium or low. Separate from probability. |

## Tables

| Group | Tables |
|---|---|
| League | `teams`, `players`, `team_roster_history`, `external_ids`, `identity_review_queue`, `games`, `team_boxscores`, `player_boxscores`, `box_corrections` |
| Availability | `injury_reports`, `injuries` |
| Prices | `market_quotes`, `book_coverage_checks`, `provider_quota_ledger` |
| Operations | `ingestion_snapshots`, `source_health`, `data_quality_events`, `runs`, `task_runs`, `meta` |
| Research (cannot be edited) | `forecasts`, `leg_evaluations`, `parlay_runs`, `parlay_legs` |
| Research | `feature_snapshots`, `coverage_audit`, `settlements`, `error_attribution` |
| Models | `model_registry`, `calibration_metrics`, `model_promotion_reviews` |
