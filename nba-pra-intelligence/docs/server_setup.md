# Server setup

Runs the web app and the scheduled jobs in Docker on one machine. Nothing here costs money.

**Before you start:** Docker with Compose, this repository on the machine, and about 3 GB of free disk. Training on data near NBA size took about 90
seconds and 450 MB of memory in a test, so a mini PC is enough. Use a home machine if you can.
The NBA's stats site often refuses cloud and data-center addresses.

## 1. Settings

In the `nba-pra-intelligence` folder, copy `.env.example` to `.env` and set:

| Setting | Value |
|---|---|
| `APP_ACCESS_TOKEN` | A long random value. Create one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. You type it once per browser. |
| `APP_MODE` | `demo` for the first start, then `live` |
| `ODDS_API_KEY`, `BALLDONTLIE_API_KEY` | Optional free keys |

Never commit `.env` or paste its contents into a chat.

## 2. Start in demo mode

```bash
docker compose up -d --build
```

Open http://localhost:8000 on that machine and sign in with the token.

## 3. Go live

Set `APP_MODE=live`, then:

```bash
docker compose --profile live up -d --build
docker compose exec app python -m app.cli doctor
docker compose exec app python -m app.cli backfill
docker compose exec app python -m app.cli train
docker compose exec app python -m app.cli refresh
```

Stop if `doctor` cannot reach NBA Stats: nothing else will work until it can.

From then on the scheduler works on its own, in `APP_TIMEZONE`:

| When | What |
|---|---|
| 9:00 AM | Back up, get last night's results, settle paper tickets, forecast today |
| 3:00 PM | Refresh injuries and forecasts |
| Hourly in the 5 hours before tip | Refresh again |
| 20 minutes before each tip time | Final refresh, the only one that may spend odds credits |
| Tuesday 5:00 AM | Retrain. The new model is used only if it passes every check. |

Change the times in `config/schedule.yaml`, then rebuild.

## 4. Reach it from your phone or laptop

The app listens on that machine only. Do not open a port on your router. Two safer ways, neither tested with this app yet:

- **SSH tunnel:** `ssh -L 8000:127.0.0.1:8000 you@server`, then open http://localhost:8000.
- **A private network such as Tailscale:** let it forward to `127.0.0.1:8000`, and add the machine's name to `APP_ALLOWED_HOSTS`.

## Day to day

| Task | Command |
|---|---|
| See what the scheduler is doing | `docker compose logs -f scheduler` |
| Update after a `git pull` | `docker compose --profile live up -d --build` |
| Stop, keeping data | `docker compose --profile live down` |
| Back up now | `docker compose exec app python -m app.cli backup` |
| Copy backups off the machine | `docker compose cp app:/srv/data/live/backups ./pra-backups` |

`docker compose down -v` deletes the database. The newest 14 backups are kept in the same volume, so copy some elsewhere.
