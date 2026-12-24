# Assumptions and decisions

| Decision | Why | Change it in |
|---|---|---|
| Floors are 70% (Parlay 1) and 55% or 60% (Parlay 2), compared unrounded | Your spec | `config/profiles.yaml` |
| "25+" means 25 or more. "Over 24.5" is the same bet and is converted. | Exact market meaning | Code |
| A line needs a price from the last 15 minutes to join a ticket | Prices move | `config/freshness.yaml` |
| At most one leg per player and 5 per game | Limits hidden correlation | `config/profiles.yaml` |
| Negative-value legs are left out | Your spec | `config/profiles.yaml` |
| Refunds and overtime rules are treated as unknown until you read the Michigan house rules | Rules differ and change | `config/profiles.yaml`, `settlement` |
| A forecast is conditional on the player playing | A player who sits is marked "did not play", not a miss | Code |
| Retraining puts a new model in use without asking, but only after it passes every check | Unattended server | Remove `weekly_model` from `config/schedule.yaml` |
| SQLite, not DuckDB or Parquet | The web app and scheduler both write | Code |
| Workers are ordinary functions with no AI calls | $0 budget and repeatable results | Code |
| Finished forecasts and tickets cannot be edited. The database refuses. | Honest record | Migration |
