# NBA PRA Intelligence

Research app for NBA points + rebounds + assists (PRA) milestones. It forecasts every game on a slate, shows why each top player does or
does not qualify, and builds two paper tickets. It never places a bet, needs no sportsbook login, and uses free data only.

**A probability here is a model estimate, not a promise.** The model has only been validated on an invented league so far. It must be
trained on real seasons, and pass its checks, before a real line can qualify.

## Start it

Needs Python 3.12 or newer and Node 22 or newer. The first start opens **demo mode**: an invented league, no keys, no network.

| Windows (PowerShell) | macOS or Linux |
|---|---|
| `powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1` | `./scripts/start-local.sh` |

Then open http://localhost:8000. The first start takes a few minutes, mostly downloads.

For an always-on machine, use Docker: [docs/server_setup.md](docs/server_setup.md).

## Use real data

1. Get the free keys you want: [docs/free_api_setup.md](docs/free_api_setup.md). The app also runs without any.
2. In `.env`, set `APP_MODE=live`.
3. Run these from the `backend` folder:

| Step | Windows | macOS or Linux |
|---|---|---|
| Check every connection | `..\.venv\Scripts\python -m app.cli doctor` | `../.venv/bin/python -m app.cli doctor` |
| Download past seasons | `..\.venv\Scripts\python -m app.cli backfill` | `../.venv/bin/python -m app.cli backfill` |
| Validate and train | `..\.venv\Scripts\python -m app.cli train` | `../.venv/bin/python -m app.cli train` |
| Forecast today | `..\.venv\Scripts\python -m app.cli refresh` | `../.venv/bin/python -m app.cli refresh` |

4. Start the app again. Live mode never falls back to demo data: with nothing downloaded, it is empty and says so.

`refresh` spends no odds credits. Add `--odds` to let it, inside the monthly cap. All commands: `python -m app.cli --help`.

## What you see

- **Dashboard**: every game, each team's top four, and anyone ruled out who would normally be there.
- **Parlay 1, Conservative**: legs at 70% or better. **Parlay 2, Higher risk**: 55% or better, or 60% if you choose.
- **Compare, Model evidence, Paper results, Data connections**: the checks behind the numbers.

Click any player for their last 10 or 20 games, head-to-head, minutes, the forecast range, and how often a line fails.

Each ticket aims for 20 legs and stops early when nothing else qualifies. A short or empty ticket is a normal result.

## Develop

```bash
.venv/bin/python -m pip install --require-hashes -r backend/requirements-dev.txt
cd backend  && ../.venv/bin/ruff check . && ../.venv/bin/python -m pytest
cd frontend && npm ci && npx playwright install chromium && npm run build && npm run e2e
```

For live reload, run the app, then `npm run dev` in `frontend`. API reference: http://localhost:8000/api/docs.

## Documents

| | |
|---|---|
| [server_setup](docs/server_setup.md) | Run it all day on your own machine |
| [free_api_setup](docs/free_api_setup.md) | Keys, limits, and how the credit cap works |
| [runbook](docs/runbook.md) | What to do when something is stale, blocked or wrong |
| [status](docs/status.md) | What is built, checked, blocked and not built |
| [model_card](docs/model_card.md), [validation](docs/validation.md) | How forecasts work, and the evidence |
| [assumptions](docs/assumptions.md), [sources](docs/sources.md) | Decisions made, and where data and methods come from |
| [data_dictionary](docs/data_dictionary.md), [agent_contracts](docs/agent_contracts.md) | Tables, fields and worker responsibilities |

If gambling stops being fun, call or text 1-800-GAMBLER (US).
