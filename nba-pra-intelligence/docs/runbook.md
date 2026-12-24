# Runbook

Start with the **Data connections** page. It shows each source, its last success, and every step of the last run.

| You see | It means | Do this |
|---|---|---|
| NBA Stats cannot connect | Site down, or it refuses your network | Wait and retry. Do not work around a refusal. Try from a home connection. |
| "No model yet" | Nothing trained | `backfill`, then `train` |
| "Research preview only" | The model failed a check on unseen games | Read Model evidence. Tickets stay empty until a model passes. |
| Everyone "status unknown" | Report not published, or not read | Check the time. If the report is out, compare it with the parsed rows. |
| No prices | No key, no credits, or the book has no line | See [free_api_setup](free_api_setup.md), or enter prices by hand |
| "Prices are out of date" | The ticket used old prices | Refresh prices, or check them in the app yourself |
| "An injury status changed" | New injury news since the forecast | Refresh the slate. The old ticket is kept but should not be used. |
| "Another job is running" | Jobs run one at a time | Wait. The lock clears itself if the job dies. |
| Name needs review | A source name matched no player, or two | Resolve it on Data connections. The app never guesses. |

## Bad model

`python -m app.cli train --rollback VERSION` returns to an earlier version that passed. Versions are on Model evidence.

## Restore a backup

Stop the app and scheduler, copy the chosen file from `data/live/backups/` over `data/live/app.sqlite`, delete `app.sqlite-wal` and
`app.sqlite-shm` if present, then start again.

## Leaked key

Replace it on the provider's site first, then update `.env` and restart. For the access token, change `APP_ACCESS_TOKEN` and restart. This
signs out every browser.
