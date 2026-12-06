"""Local read-only research endpoints and FineAlgo preferences."""
import json
import logging
import os
import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.routing import APIRoute

from .domain import Preferences, ProviderApproval, public_scan
from .service import MAX_BODY, ProviderError

class DatabaseRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def guarded(request):
            try:
                return await handle(request)
            except sqlite3.Error:
                logging.getLogger(__name__).exception("FineAlgo database request failed")
                raise HTTPException(503, "FineAlgo database error. Verify the local database and migration 0014.") from None
        return guarded


router = APIRouter(prefix="/api/finealgo", route_class=DatabaseRoute)
MAX_STAMP = 10**17
HISTORY_API_VERSION = 2
MAX_HISTORY_HOURS = 30 * 24


@router.get("/settings")
async def settings(request: Request):
    return request.app.state.finealgo.settings()


@router.put("/settings")
async def configure(request: Request, preferences: Preferences):
    return request.app.state.finealgo.configure(preferences)


@router.put("/provider")
async def save_provider(request: Request, approval: ProviderApproval):
    return request.app.state.finealgo.configure_provider(approval)


@router.post("/provider/revoke")
async def revoke_provider(request: Request):
    return request.app.state.finealgo.configure_provider()


@router.post("/monitor/{action}")
async def control(request: Request, action: Literal["start", "stop", "refresh"]):
    try:
        return request.app.state.finealgo.control(action)
    except ProviderError as error:
        raise HTTPException(403 if error.blocked else 409, str(error)) from None


@router.post("/test", status_code=202)
async def test_delivery(request: Request):
    service = request.app.state.finealgo
    try:
        service.notifier.test_notification(
            text="FineAlgo Market Scanner · Private Telegram delivery test", scope="finealgo_test", private=True)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return {"queued": True}


@router.post("/import", status_code=201)
async def import_snapshot(request: Request):
    service = request.app.state.finealgo
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise HTTPException(413, "FineAlgo snapshot exceeds the upload limit.")
    try:
        snapshot = public_scan(json.loads(body), int(service.clock()))
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, "Select a valid anonymous FineAlgo engine JSON snapshot.") from None
    return service.ingest(snapshot)


@router.get("/overview")
async def overview(request: Request):
    service = request.app.state.finealgo
    count = service.store.db.execute("SELECT COUNT(*) FROM finealgo_scan").fetchone()[0]
    pairs = service.store.db.execute("SELECT COUNT(*) FROM finealgo_pair").fetchone()[0]
    return dict(snapshot=service.store.snapshot(), health=service.status(), snapshots=count, observations=pairs,
                telegram=service.telegram_status(), backend=dict(version=request.app.version,
                finealgo_api=HISTORY_API_VERSION, pid=os.getpid()))


def history_range(service, start, end, window_hours):
    if window_hours is None:
        return start, end
    now = int(service.clock() * 1_000_000)
    return max(start, now - window_hours * 3_600_000_000), min(end, now)


@router.get("/activity")
async def activity(request: Request, start: int = Query(0, ge=0, le=MAX_STAMP),
                   end: int = Query(MAX_STAMP, ge=0, le=MAX_STAMP), window_hours: int | None = Query(None, ge=1, le=MAX_HISTORY_HOURS)):
    service = request.app.state.finealgo
    return service.store.events(*history_range(service, start, end, window_hours))


@router.get("/history")
async def history(request: Request, bot: str = Query(min_length=1, max_length=80),
                  symbol: str = Query(min_length=1, max_length=80), start: int = Query(0, ge=0, le=MAX_STAMP),
                  end: int = Query(MAX_STAMP, ge=0, le=MAX_STAMP), window_hours: int | None = Query(None, ge=1, le=MAX_HISTORY_HOURS),
                  before: int | None = Query(None, ge=0, le=MAX_STAMP), limit: int = Query(300, ge=1, le=300)):
    service = request.app.state.finealgo
    lower, upper = history_range(service, start, end, window_hours)
    return service.store.history_page(bot, symbol, lower, upper, before, limit)


@router.get("/analytics")
async def analytics(request: Request, start: int = Query(0, ge=0, le=MAX_STAMP),
                    end: int = Query(MAX_STAMP, ge=0, le=MAX_STAMP), window_hours: int | None = Query(None, ge=1, le=MAX_HISTORY_HOURS)):
    service = request.app.state.finealgo
    db = service.store.db
    start, end = history_range(service, start, end, window_hours)
    columns = ("bot", "observations", "pairs", "average_score", "running", "looking", "paused", "up", "down")
    rows = db.execute("""SELECT bot, COUNT(*), COUNT(DISTINCT symbol),
               AVG(CASE WHEN CAST(json_extract(payload,'$.total') AS INTEGER)>0
                    AND json_extract(payload,'$.passed') <= json_extract(payload,'$.total')
                    THEN 100.0 * json_extract(payload,'$.passed') / json_extract(payload,'$.total') END),
               SUM(json_extract(payload,'$.state')='RUNNING'), SUM(json_extract(payload,'$.state')='LOOKING'),
               SUM(json_extract(payload,'$.state')='PAUSED'), SUM(COALESCE(json_extract(payload,'$.trend')='UP',0)),
               SUM(COALESCE(json_extract(payload,'$.trend')='DOWN',0))
               FROM finealgo_pair WHERE stamp BETWEEN ? AND ? GROUP BY bot ORDER BY bot""", (start, end))
    return [dict(zip(columns, row)) for row in rows]


@router.get("/deliveries")
async def deliveries(request: Request):
    columns = ("id", "scope", "status", "attempts", "updated", "error")
    rows = request.app.state.finealgo.store.db.execute(
        f"""SELECT {','.join(columns)} FROM notification_outbox WHERE scope GLOB 'finealgo_*'
            ORDER BY updated DESC,rowid DESC LIMIT 100""")
    return [dict(zip(columns, row)) for row in rows]
