# Free API setup

Budget: $0. Choose the permanent free plan each time. Never start a trial or enter a card. If a site asks for payment, stop there: the app
works without that source.

| Source | Key | Gives you | Without it |
|---|---|---|---|
| NBA Stats | None | Schedule, rosters, box scores | No forecasts |
| NBA injury report | None | Player availability | Every status is unknown, so nothing qualifies |
| [The Odds API](https://the-odds-api.com/) | Free, 500 credits a month | Game lines, and PRA prices where the book offers them | Type prices in yourself |
| [BALLDONTLIE](https://www.balldontlie.io/) | Free, optional | A second schedule to cross-check | The cross-check is skipped |

Put keys in `.env` on the machine that runs the app, never in a chat, screenshot or commit. Restart the app, then run `doctor`.

## How credits are protected

- Only the final refresh before a tip, or you, can spend a credit.
- Each credit is reserved in the database before the request is sent. A crashed request stays counted.
- The app stops at `ODDS_MONTHLY_CREDIT_CAP` minus `ODDS_RESERVED_CREDITS`. Setting the cap above 500 is refused.

## Check that the Michigan prices are right

The Odds API lists theScore Bet as `espnbet`. Nobody has shown that its prices match the Michigan app, so its quotes stay blocked until
you compare some:

1. `python -m app.cli odds-check` lists games and is free.
2. `python -m app.cli odds-check --event-id ID --max-credits 1` spends one credit on one game.
3. On the Data connections page, enter the price your app shows for each line. Quotes unlock after 5 matches.

If it offers no PRA lines, enter prices by hand on the same page or import a CSV with these columns:
`game_id,player_id,line,operator,odds_american,observed_at`, plus optional `sportsbook,jurisdiction,note`. `operator` is `gte` for a "25+"
line. `observed_at` needs a time zone, such as `2026-01-15T18:30:00-05:00`. Imported rows need your confirmation before they count.
