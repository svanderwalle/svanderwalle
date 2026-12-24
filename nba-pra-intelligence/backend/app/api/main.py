"""HTTP API and static frontend. Local by default; a token is required for anything wider."""
from __future__ import annotations

import hmac
import logging
import sqlite3
import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import jobs
from ..agents import pipeline
from ..clock import iso, real_now
from ..config import ROOT, get_settings, load_yaml
from ..db import connect, migrate, one
from ..orchestration.lock import Busy, job_lock
from ..providers import manual
from ..providers.base import redact
from . import views

log = logging.getLogger("api")
app = FastAPI(title="NBA PRA Intelligence", version="1.1", docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
COOKIE = "pra_session"
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def _limited(who: str, kind: str, limit: int, seconds: int = 60) -> bool:
    with _hits_lock:
        q, t = _hits[who, kind], time.monotonic()
        while q and q[0] < t - seconds:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(t)
        return False


@app.middleware("http")
async def guard(request: Request, call_next) -> Response:
    path, token = request.url.path, get_settings().app_access_token.get_secret_value()
    who = request.client.host if request.client else "?"
    writes = request.method not in ("GET", "HEAD", "OPTIONS")

    def refuse(code: int, detail: str) -> JSONResponse:
        return JSONResponse({"detail": detail}, code)

    if path.startswith("/api"):
        if writes:
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return refuse(403, "Requests from other sites are not accepted.")
            if _limited(who, "login" if path == "/api/session" else "write", 8 if path == "/api/session" else 60):
                return refuse(429, "Too many requests. Wait a minute.")
        if token and path not in ("/api/session", "/api/health"):
            given = request.cookies.get(COOKIE) or request.headers.get("authorization", "").removeprefix("Bearer ")
            if not hmac.compare_digest(given.encode(), token.encode()):
                return refuse(401, "Enter the access token to continue.")
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    if not path.startswith("/api/docs"):
        r.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    if path.startswith("/api"):
        r.headers["Cache-Control"] = "no-store"
    return r


app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*get_settings().allowed_hosts, "testserver"])


@app.exception_handler(Exception)
async def crashed(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled: %s", redact(repr(exc)))
    return JSONResponse({"detail": "Something failed on the server. The log has the details."}, 500)


@app.exception_handler(ValueError)
async def invalid(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"detail": redact(str(exc))}, 422)


_ready = threading.Event()


def db() -> Iterator[sqlite3.Connection]:
    con = connect()
    try:
        if not _ready.is_set():
            migrate(con)
            _ready.set()
        yield con
    finally:
        con.close()


Con = Annotated[sqlite3.Connection, Depends(db)]


class Token(BaseModel):
    token: str = Field(max_length=500)


@app.post("/api/session")
def login(body: Token, request: Request, response: Response) -> dict:
    token = get_settings().app_access_token.get_secret_value()
    if token and not hmac.compare_digest(body.token.encode(), token.encode()):
        raise HTTPException(401, "That token is not right.")
    response.set_cookie(COOKIE, body.token, httponly=True, samesite="strict", max_age=30 * 86400,
                        secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
    return {"ok": True}


@app.get("/api/health")
def healthz() -> dict:
    return {"ok": True}


@app.get("/api/meta")
def meta(con: Con) -> dict:
    return views.meta(con)


@app.get("/api/slate")
def get_slate(con: Con, date: str | None = None) -> dict:
    return views.slate_view(con, views.parse_day(date))


@app.get("/api/games/{game_id}")
def get_game(con: Con, game_id: str) -> dict:
    g = one(con, "SELECT game_date FROM games WHERE game_id=?", (game_id,))
    if not g:
        raise HTTPException(404, "No such game.")
    return next(x for x in views.slate_view(con, g["game_date"])["games"] if x["game_id"] == game_id)


@app.get("/api/players/{player_id}/research")
def get_player(con: Con, player_id: int, game_id: str, run_id: str | None = None) -> dict:
    v = views.player_view(con, player_id, game_id, run_id)
    if v is None:
        raise HTTPException(404, "No forecast for that player in that game.")
    return v


@app.get("/api/markets")
def get_markets(con: Con, game_id: str) -> list[dict]:
    if not one(con, "SELECT 1 x FROM games WHERE game_id=?", (game_id,)):
        raise HTTPException(404, "No such game.")
    return [q for q in views.quotes_view(con, "q.market_type='player_pra'", 5000) if q["game_id"] == game_id]


class ParlayRequest(BaseModel):
    date: str
    profile: Literal["conservative", "higher_risk"]
    floor: float | None = None
    target: int | None = Field(None, ge=1, le=20)
    bundle_american: int | None = None


@app.post("/api/research/parlays")
def post_parlay(con: Con, body: ParlayRequest) -> dict:
    run = pipeline.latest_run(con, views.parse_day(body.date))
    if run is None:
        raise HTTPException(409, "This slate has no published forecast yet. Refresh it first.")
    if pipeline.newer_availability(con, run):
        raise HTTPException(409, "An injury status changed after this forecast. Refresh the slate first.")
    r = pipeline.build_ticket(con, run["run_id"], body.profile, floor=body.floor, target=body.target,
                              bundle_american=body.bundle_american)
    return views.ticket_view(con, r)


@app.get("/api/research/parlays/latest")
def latest_parlay(con: Con, date: str, profile: Literal["conservative", "higher_risk"], floor: float | None = None) -> dict | None:
    """The newest ticket for this slate and floor, or null when none has been built."""
    run = pipeline.latest_run(con, views.parse_day(date))
    floor = floor or load_yaml("profiles")["profiles"][profile]["min_hit_probability"]
    r = run and one(con, "SELECT * FROM parlay_runs WHERE run_id=? AND profile=? AND floor=? ORDER BY rowid DESC LIMIT 1",
                    (run["run_id"], profile, floor))
    return views.ticket_view(con, r) if r else None


def _parlay(con: sqlite3.Connection, parlay_id: str) -> dict:
    r = one(con, "SELECT * FROM parlay_runs WHERE parlay_id=?", (parlay_id,))
    if not r:
        raise HTTPException(404, "No such ticket.")
    return r


@app.get("/api/research/parlays/{parlay_id}")
def get_parlay(con: Con, parlay_id: str) -> dict:
    return views.ticket_view(con, _parlay(con, parlay_id))


@app.get("/api/research/parlays/{parlay_id}/export")
def export_parlay(con: Con, parlay_id: str, format: Literal["csv", "json", "md"] = "csv") -> Response:
    body, kind = views.export(con, _parlay(con, parlay_id), format)
    return Response(body, media_type=kind, headers={"Content-Disposition": f'attachment; filename="pra-{parlay_id}.{format}"'})


@app.get("/api/research/history")
def get_history(con: Con) -> dict:
    return views.history_view(con)


@app.get("/api/models/status")
def get_models(con: Con) -> dict:
    return views.model_view(con)


@app.get("/api/data/quality")
def get_quality(con: Con) -> dict:
    return views.quality_view(con)


def _manual_allowed() -> None:
    if not get_settings().manual_quotes_enabled:
        raise HTTPException(403, "Manual quotes are turned off in .env.")


@app.post("/api/quotes/manual", dependencies=[Depends(_manual_allowed)])
def post_quote(con: Con, body: manual.ManualQuote) -> dict:
    return manual.add_quote(con, body)


@app.post("/api/quotes/import", dependencies=[Depends(_manual_allowed)])
async def import_quotes(con: Con, file: UploadFile) -> dict:
    raw = await file.read(2_000_001)
    if len(raw) > 2_000_000:
        raise HTTPException(413, "The file is larger than 2 MB.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "The file is not UTF-8 text.") from None
    return manual.import_csv(con, text)


@app.post("/api/quotes/{quote_id}/confirm", dependencies=[Depends(_manual_allowed)])
def confirm(con: Con, quote_id: int) -> dict:
    if not manual.confirm_quote(con, quote_id):
        raise HTTPException(404, "No such manual quote.")
    return {"ok": True}


class Compared(BaseModel):
    observed_american: int | None = None


@app.post("/api/quotes/{quote_id}/compare")
def compare(con: Con, quote_id: int, body: Compared) -> dict:
    return manual.coverage_check(con, quote_id, body.observed_american)


@app.post("/api/availability/manual", dependencies=[Depends(_manual_allowed)])
def post_availability(con: Con, body: manual.ManualAvailability) -> dict:
    manual.add_availability(con, body)
    return {"ok": True}


@app.post("/api/providers/{name}/test")
def test_provider(con: Con, name: Literal["nba_stats", "nba_injuries", "odds_api", "balldontlie"]) -> dict:
    return jobs.test_provider(con, name)


# Refresh runs in the background because downloads and simulation take a while.
_job: dict = {"state": "idle"}


class RefreshRequest(BaseModel):
    date: str | None = None
    spend_odds_credits: bool = False


def _refresh(day: str, spend: bool) -> None:
    con = connect()
    try:
        with job_lock():
            r = pipeline.refresh(con, day, use_odds=spend)
        _job.update(state="done" if r["published"] else "blocked", tasks=r["tasks"], error=None)
    except Busy as e:
        _job.update(state="failed", error=str(e))
    except Exception as e:
        log.exception("refresh failed")
        _job.update(state="failed", error=redact(str(e)))
    finally:
        _job["finished_at"] = iso(real_now())
        con.close()


_start = threading.Lock()


@app.post("/api/refresh", status_code=202)
def post_refresh(body: RefreshRequest) -> dict:
    day = views.parse_day(body.date)
    with _start:
        if _job["state"] == "running":
            raise HTTPException(409, "A refresh is already running.")
        _job.clear()
        _job.update(state="running", date=day, started_at=iso(real_now()))
    threading.Thread(target=_refresh, args=(day, body.spend_odds_credits), daemon=True).start()
    return _job


@app.get("/api/refresh")
def get_refresh() -> dict:
    return _job


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
def unknown(rest: str) -> None:
    raise HTTPException(404, "No such endpoint.")


DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> FileResponse:
        f = (DIST / path).resolve()
        ok = path and f.is_file() and f.is_relative_to(DIST.resolve())
        return FileResponse(f if ok else DIST / "index.html")
