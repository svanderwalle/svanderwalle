# Status

## Built and checked

Every page, ticket building, settlement, the audit, exports, sign-in, scheduler rules and the credit ledger, using an invented league.
The Docker image was built and run in demo and live mode, including sign-in and a restart.

The injury report reader was checked against one real report (February 27, 2026): all 100 players and 20 teams match its text.

## Built, not yet proven on real data

- Downloads from NBA Stats, The Odds API and BALLDONTLIE, and finding the newest injury report. The NBA's sites refused the cloud machine
  this was built on, so test them from a home connection first. Tests use recorded shapes, not live answers.
- How the injury report shows a team with nobody listed. If it leaves the team out, the app treats that team as unknown and picks no one
  from it.
- Model accuracy on real games.
- Whether The Odds API offers PRA lines for theScore Bet, and whether they match Michigan.
- The PowerShell start script. It was written without a Windows machine to run it on.

## Not built

- NBA Fantasy News, starting lineups and minutes limits.
- Player tracking and on/off data.
- Market total as a model input.
- Training on past injury reports. Past absences come from box scores.
- Parquet, DuckDB and Databricks storage.
- Bet placement, stake advice and bookmaker login. These are left out on purpose.
