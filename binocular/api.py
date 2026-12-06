import asyncio
from copy import deepcopy
from contextlib import aclosing, asynccontextmanager, suppress
from dataclasses import asdict, replace
from datetime import datetime, time as clock_time
import json
from time import time
import os
import re
from pathlib import Path
from time import monotonic
from math import isfinite
import ssl
from uuid import uuid4
import sqlite3
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, Response, StreamingResponse
import httpx
import truststore
from pydantic import BaseModel, Field, field_validator

from .account import AccountReader, KeychainCredentialError, keychain_credentials
from .bingx import GOLD_CONTRACT, PublicBingX, INTERVALS, MarketSocket, gold_contract, market_candle, native_interval, notifications
from .domain import Candle, aggregate, bucket_start
from .entry import Policy
from .gold_optimization import GoldOptimization, FIELDS as GOLD_FILTER_FIELDS
from .gold_consensus import ConsensusQuery, LeaderboardQuery, analyze
from .gold_presets import GoldPresets, PresetPayload, PresetRecord, PresetWrite, effective_config, json_snapshot
from .gold_optimization import period_bounds
from .gold_search import PARAMETERS, SearchOptions, search_plan
from .gold import GoldConfig, MINUTE
from .gold_runtime import GoldRuntime, minutes
from .gold_ny import NewYorkConfig
from .gold_unified import GoldSignalFamily, GOLD_MAX_PAPER_LEVERAGE, SESSION_STRATEGY_FIELDS, SessionName, UnifiedGoldConfig, instrument_terms
from .liquidity import LiquidityService, structure
from .finealgo.api import router as finealgo_router
from .finealgo.service import PERMISSION_SETTING, FineAlgo
from .notifications import NotificationEvent, Notice, NotificationPreferences, NotificationService, paper_guard
from .paper import Paper, Risk
from .paper_reset import PaperReset
from .sessions import IST
from .portfolio import BINOCULAR, GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED
from .market_data import MARKET_INTERVALS, MarketDataHub, market_interval
from .structural_analysis import STRUCTURAL_INTERVALS
from .scenario_service import StructureService, replay_scenarios
from .channel_geometry import ChannelSettings
from .macos_notifications import NativePreferences
from .telegram_keychain import TelegramKeychain, valid_token
from .telegram_transport import TelegramTransport
from .persistence import backend_lock, database_session
from .replay import gold_window_trial, compare, compare_liquidity, optimize_profile, walk_forward
from .risk_quote import RiskQuote
from .strategy import Config, DAY, Strategy
from .supervision import AutomationSupervisor
from .research import history as research_history
from .research_api import experiment_slot, router as research_router, run_cancellable


class Watchlist(BaseModel):
    symbols: list[str] = Field(default_factory=lambda: ["BTC-USDT", "ETH-USDT", "SOL-USDT"],
                               min_length=1, max_length=32)
    intervals: list[str] = Field(default_factory=lambda: ["5m", "15m", "1h"],
                                 min_length=1, max_length=12)
    subscription_limit: int = Field(default=24, ge=1, le=64)

    @field_validator("intervals")
    @classmethod
    def valid_intervals(cls, values):
        if any(v not in INTERVALS for v in values):
            raise ValueError("Unsupported timeframe")
        return list(dict.fromkeys(values))

    @field_validator("symbols")
    @classmethod
    def valid_symbols(cls, values):
        if any(not s.endswith("-USDT") or not s[:-5].isalnum() or s.upper() != s
               for s in values):
            raise ValueError("Expected uppercase USDT-M contracts")
        return list(dict.fromkeys(values))

    def subscriptions(self):
        return sorted({(symbol, native_interval(interval))
                       for symbol in self.symbols for interval in self.intervals})


class Scanner:
    def __init__(self, exchange, database, ssl_context=None):
        self.exchange = exchange
        self.ssl_context = ssl_context
        self.market_socket = None
        self.database = database
        self.watchlist = Watchlist.model_validate_json(self.load("watchlist") or "{}")
        self.config = Config(**json.loads(self.load("strategy") or "{}"))
        self.stop = self.load("stop") == "true"
        self.generation = self.load("paper_generation") or "legacy"
        self.reset_floor = int(self.load("paper_reset_floor") or 0)
        self.papers = {BINOCULAR: Paper(database, Risk(**json.loads(self.load("risk") or "{}")))}
        self.mode = self.load("mode") or "Paper"
        self.paper.generation = self.generation
        self.contracts = {}
        self.daily_cache = {}
        self.daily_ranges = {}
        self.tickers = (0, [])
        self.liquidity_metadata = {}
        self.ticker_lock = asyncio.Lock()
        self.watermark = {}
        self.data = {}
        self.engines = {}
        self.previews = {}
        self.status = "Paused"
        self.logs = []
        self.task = None
        self.heartbeat = self.last_data = None
        self.notice = lambda *args, **kwargs: None
        self.needs_recovery_notice = False
        self.retry_after = {}
        self.rejections = {}

    @property
    def portfolio_id(self):
        return BINOCULAR

    @property
    def paper(self):
        return self.papers[self.portfolio_id]

    def load(self, key):
        row = self.database.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def save(self, key, value):
        with self.database:
            self.database.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    async def pause(self):
        task = self.task
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.task is not task:
                return
            self.task = None
        self.status = "Emergency stop" if self.stop else "Paused"

    async def history(self, symbol, interval, *, start=None, end=None, recent_contiguous=False):
        native = native_interval(interval)
        stamp = await self.exchange.time()
        bounds = {"endTime": min(stamp, end) - 1 if end else stamp - 1}
        if start is not None:
            # Keep pre-range candles for indicators and cap upstream fetches.
            bounds["startTime"] = max(0, start - 250 * INTERVALS[interval])
            if (bounds["endTime"] - bounds["startTime"]) // INTERVALS[native] >= 1440:
                raise ValueError("Choose a shorter date range or a larger timeframe (1,440 native candles including warm-up)")
        rows = await self.exchange.candles(symbol, native, limit=1440, **bounds) if start is not None else await self.exchange.candles(symbol, native, **bounds)
        duration = INTERVALS[interval]
        candles = aggregate(rows, duration, stamp)
        if recent_contiguous:
            # Older Gold daily data predates weekend trading. Warm up on the
            # latest uninterrupted run without treating closed days as candles.
            for index in range(len(candles) - 1, 0, -1):
                if candles[index - 1].end != candles[index].start:
                    return candles[index:], stamp
            return candles, stamp
        for first, second in zip(candles, candles[1:]):
            if first.end != second.start:
                width = INTERVALS[native]
                cursor = first.end
                while cursor < second.start:
                    end = min(cursor + 480 * width, second.start)
                    rows.extend(await self.exchange.candles(symbol, native, limit=480,
                                                            startTime=cursor, endTime=end - 1))
                    cursor = end
        return aggregate(rows, duration, stamp), stamp

    async def daily(self, symbol, now):
        day = now // DAY
        cached = self.daily_cache.get(symbol)
        if not cached or cached[0] != day:
            rows = await self.exchange.candles(symbol, "1d", endTime=day * DAY - 1)
            cached = day, {row.start // DAY: row.close for row in rows if row.end <= day * DAY}
            self.daily_cache[symbol] = cached
            self.daily_ranges[symbol] = {row.start // DAY: (row.high, row.low)
                                         for row in rows if row.end <= day * DAY}
        return cached[1]

    async def refresh(self, symbol, interval, now=None):
        key = symbol, interval
        checkpoint = self.engines.get(key)
        if checkpoint and checkpoint.previous:
            now = now if now is not None else await self.exchange.time()
            starts = checkpoint.previous.end
            native = native_interval(interval)
            width = INTERVALS[native]
            block_end = min(now // INTERVALS[interval] * INTERVALS[interval], starts+1440*width)
            if block_end <= starts:
                self.retry_after.pop(key, None)
                return
            rows = await self.exchange.candles(symbol, native, limit=max(1, (block_end-starts)//width),
                                               startTime=starts, endTime=block_end-1)
            candles = aggregate(rows, INTERVALS[interval], now)
            if not candles or candles[0].start != starts or candles[-1].end != block_end:
                raise ValueError(f"Waiting for completed BingX candles for {symbol} {interval}")
        else:
            candles, now = await self.history(
                symbol, interval, recent_contiguous=symbol == GOLD_CONTRACT and interval == "1d")
            position = self.paper.position(symbol) if self.mode == "Paper" else None
            if candles and position and position["interval"] == interval:
                cursor = position.get("watermark", position["time"])
                if cursor < candles[0].start:
                    native = native_interval(interval)
                    width = INTERVALS[native]
                    end = min(candles[0].start, cursor + (1440 * width // INTERVALS[interval]) * INTERVALS[interval])
                    rows = await self.exchange.candles(symbol, native, limit=(end-cursor)//width,
                                                       startTime=cursor, endTime=end-1)
                    for candle in aggregate(rows, INTERVALS[interval], now):
                        self.paper.settle(symbol, interval, asdict(candle), now)
                    if (restored := self.paper.position(symbol)) and restored.get("watermark", cursor) < candles[0].start:
                        raise ValueError(f"Unrecovered history for {symbol} {interval} before the current window")
        contract = self.contracts.get(symbol)
        config = self.config
        if contract and "pricePrecision" in contract:
            config = replace(config, tick=10 ** -int(contract["pricePrecision"]))
        if not candles:
            raise ValueError(f"No completed candles for {symbol} {interval}")
        if any(a.end != b.start for a, b in zip(candles, candles[1:])):
            raise ValueError(f"Missing history for {symbol} {interval}")
        engine = deepcopy(self.engines.get(key))
        previous = engine.previous if engine else None
        if previous and candles[0].start > previous.end:
            raise ValueError(f"Scanner history no longer reaches {symbol} {interval} checkpoint")
        series = self.data[key]["series"][:] if engine else []
        if not engine:
            engine = Strategy(config)
        engine.external_daily = await self.daily(symbol, now)
        watermark = max(self.reset_floor, self.watermark.get(key, now))
        for candle in candles:
            if previous and candle.start <= previous.start:
                continue
            event = engine.update(candle, now)
            series.append({**asdict(candle), **engine.indicators,
                           "event": asdict(event) if event else None})
            if (event and event.state in ("LONG", "SHORT") and candle.end > watermark
                    and 0 <= now - candle.end <= self.paper.risk.max_delay_ms):
                label = "PAPER" if self.mode == "Paper" else "PAPER · scanner signal (analysis only)"
                self.notice(Notice.SIGNAL, f"{label} · {config.indicator} {symbol} {interval} {event.state} at {event.price:g}",
                            f"signal:{self.generation}:{config.indicator}:{symbol}:{interval}:{event.time}:{event.state}",
                            stamp=candle.end // 1000, scope=self.portfolio_id)
        if self.mode == "Paper":
            evaluated = {bar["start"]: bar for bar in series}
            active_paper = self.paper
            for candle in candles:
                bar = evaluated.get(candle.start, {})
                signal_event = bar.get("event")
                quote = None
                quote_now = now
                if (active_paper.risk.entry_policy != "LEGACY" and candle.end > watermark
                        and 0 <= now - candle.end <= active_paper.risk.max_delay_ms
                        and ((signal_event and signal_event["state"] in ("LONG", "SHORT"))
                             or active_paper.db.execute(
                                 "SELECT 1 FROM paper_entry_pending WHERE symbol=? AND interval=?",
                                 (symbol, interval)).fetchone())):
                    try:
                        quote = await self.exchange.entry_quote(symbol)
                        quote_now = await self.exchange.time()
                    except (ValueError, KeyError, TypeError, httpx.HTTPError):
                        quote = None
                    if self.stop or self.mode != "Paper":
                        return
                reason = active_paper.process_candle(
                    symbol, interval, asdict(candle), signal_event, now, contract, config,
                    allow_entry=candle.end > watermark, quote=quote, quote_now=quote_now,
                    atr=bar.get("atr"))
                if reason:
                    self.rejections[key] = {"reason": reason, "time": candle.end}
                    stamp = candle.end // 1000
                    guard = paper_guard(reason, self.portfolio_id, stamp, generation=self.generation)
                    if guard:
                        kind, identifier = guard
                        self.notice(kind, f"PAPER · {config.indicator} risk guard · {reason}",
                                    identifier, stamp=stamp, critical=True, scope=self.portfolio_id)
        self.engines[key] = engine
        self.data[key] = dict(series=series[-600:], active=asdict(engine.active) if engine.active else None)
        self.watermark[key] = candles[-1].end
        self.last_data = max(self.last_data or 0, candles[-1].end)
        self.retry_after.pop(key, None)

    async def run_supervised(self):
        delay = 2
        while True:
            try:
                await self.run()
                return
            except Exception as error:
                self.degraded(f"Scanner worker failed: {type(error).__name__}")
                self.notice(Notice.SERVICE, "Scanner worker failed and will retry", critical=True)
                await asyncio.sleep(delay)
                delay = min(30, delay * 2)

    async def run(self):
        self.heartbeat = int(time() * 1000)
        streams = self.watchlist.subscriptions()
        last_bucket = {}
        self.status = "Connecting"
        previews = {}
        changed = asyncio.Event()
        connected = False
        session = 0
        generation = 0
        disruption = None
        disruption_announced = False
        startup_pending = True
        reconnected_at = None

        def gold_reports_connection():
            worker = getattr(self, "unified_connection_reporter", None)
            return bool(self.market_socket and worker and worker.enabled)

        async def announce_disruption():
            nonlocal disruption_announced
            worker = getattr(self, "unified_connection_reporter", None)
            await asyncio.sleep(worker.config.sync_alert_seconds if worker else 30)
            if not connected and not gold_reports_connection():
                self.notice(Notice.CONNECTION_LOST, "Scanner · BingX WebSocket connection lost", critical=True)
                disruption_announced = True

        def disconnected(error):
            nonlocal connected, disruption
            if disruption is None:
                disruption = asyncio.create_task(announce_disruption())
            connected = False
            previews.clear()
            changed.set()
            self.degraded(error)

        async def receive():
            nonlocal connected, session
            async for update in notifications(streams, ssl_context=self.ssl_context,
                                              on_disconnect=disconnected):
                if update is None:
                    shared_status(True)
                else:
                    symbol, interval, candle = update
                    previews[symbol, interval] = candle
                changed.set()

        def shared_status(is_connected):
            nonlocal connected, session, disruption, reconnected_at
            if is_connected:
                if not connected:
                    reconnected_at = monotonic()
                    if disruption is not None:
                        disruption.cancel()
                        disruption = None
                connected = True
                session += 1
                changed.set()
            else:
                disconnected("BingX public stream reconnecting")

        def shared_packet(packet):
            symbol, native, candle = market_candle(packet)
            previews[symbol, native] = candle
            changed.set()

        if self.market_socket:
            self.market_socket.attach(self, (f"{symbol}@kline_{native}" for symbol, native in streams),
                                      shared_packet, shared_status)
        receiver = None if self.market_socket else asyncio.create_task(receive())
        try:
            await self.synchronize()
            last_sync = monotonic()
            while True:
                self.heartbeat = int(time() * 1000)
                changed.clear()
                if session != generation:
                    generation = session
                    last_bucket.clear()
                for (symbol, native), preview in list(previews.items()):
                    if connected:
                        await self.process_preview(symbol, native, preview, last_bucket)
                if monotonic() - last_sync >= (60 if connected else 15):
                    await self.synchronize()
                    last_sync = monotonic()
                recovered = disruption_announced and reconnected_at is not None and last_sync >= reconnected_at
                if connected and (startup_pending or recovered) and self.status != "Degraded":
                    if not gold_reports_connection():
                        topic = Notice.CONNECTION_RESTORED if recovered else Notice.STARTUP
                        self.notice(topic, "Scanner · BingX market data synchronized")
                    startup_pending = False
                    if recovered:
                        disruption_announced = False
                if connected and self.data and self.status in ("Synchronizing", "REST polling"):
                    self.status = "Connected"
                elif not connected and self.data:
                    self.status = "REST polling"
                try:
                    await asyncio.wait_for(changed.wait(), timeout=15 if not connected else 45)
                except TimeoutError:
                    continue
        finally:
            if disruption is not None:
                disruption.cancel()
            if self.market_socket:
                self.market_socket.detach(self)
            elif receiver:
                receiver.cancel()
                with suppress(asyncio.CancelledError):
                    await receiver

    def degraded(self, error):
        self.status = "Degraded"
        message = str(error)
        self.logs = (self.logs + [message])[-100:]
        self.needs_recovery_notice = True
        if message.startswith(("Missing history", "No completed candles", "Waiting for completed BingX candles",
                               "Unrecovered history", "Scanner history no longer reaches")):
            self.notice(Notice.MISSING, f"Scanner · {message}", f"missing:{int(time()) // 900}:{message}")

    def recovered(self):
        if self.needs_recovery_notice:
            self.notice(Notice.SCANNER, "Binocular scanner recovered")
            self.needs_recovery_notice = False

    async def synchronize(self):
        self.status = "Synchronizing"
        try:
            self.contracts = {row["symbol"]: row for row in await self.exchange.contracts()}
            stamp = await self.exchange.time()
            for symbol in self.watchlist.symbols:
                for interval in self.watchlist.intervals:
                    self.heartbeat = int(time() * 1000)
                    try:
                        await self.refresh(symbol, interval, stamp)
                    except (ValueError, httpx.HTTPError, KeyError, TypeError) as error:
                        self.retry_after[symbol, interval] = monotonic() + 5
                        self.degraded(error)
            if self.status == "Synchronizing":
                self.status = "REST polling"
                self.recovered()
        except (ValueError, httpx.HTTPError, KeyError, TypeError) as error:
            self.degraded(error)

    async def process_preview(self, symbol, native, preview, last_bucket):
        try:
            self.previews[symbol, native] = asdict(preview)
            for interval in self.watchlist.intervals:
                if native_interval(interval) != native:
                    continue
                key = symbol, interval
                bucket = preview.start // INTERVALS[interval]
                if last_bucket.get(key) != bucket:
                    if self.watermark.get(key, 0) < bucket * INTERVALS[interval] or key not in self.data:
                        if monotonic() < self.retry_after.get(key, 0):
                            continue
                        self.retry_after[key] = monotonic() + 5
                        await self.refresh(*key)
                    if self.watermark[key] >= bucket * INTERVALS[interval]:
                        last_bucket[key] = bucket
            if not self.retry_after and len(self.data) == len(self.watchlist.symbols) * len(self.watchlist.intervals):
                self.status = "Connected"
                self.recovered()
        except (ValueError, httpx.HTTPError, KeyError, TypeError) as error:
            self.degraded(error)


@asynccontextmanager
async def lifespan(app):
    path = Path(os.getenv("BINOCULAR_DB", "~/Library/Application Support/BinocularTradingTerminal/settings.sqlite")).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with backend_lock(path), database_session(path) as database:
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        async with (httpx.AsyncClient(timeout=10, verify=context) as client,
                    httpx.AsyncClient(timeout=httpx.Timeout(8, connect=4), verify=context,
                                      trust_env=False) as telegram_client,
                    httpx.AsyncClient(timeout=httpx.Timeout(12, connect=5), verify=context,
                                      trust_env=False) as finealgo_client):
            app.state.scanner = Scanner(PublicBingX(client), database.driver_connection, context)
            market_socket = MarketSocket(context)
            app.state.scanner.market_socket = market_socket
            app.state.market_data = MarketDataHub(market_socket, app.state.scanner.exchange)
            app.state.liquidity = LiquidityService(context, market_socket, path.with_name(path.stem + "-depth.sqlite"),
                                                   app.state.scanner.load("liquidity_settings"))
            app.state.gold = GoldRuntime(app.state.scanner, market_socket)
            app.state.ny = GoldRuntime(app.state.scanner, market_socket, NewYorkConfig)
            app.state.unified = GoldRuntime(app.state.scanner, market_socket, UnifiedGoldConfig)
            runtime_scanner = app.state.scanner

            def frozen_profile(symbol, stamp):
                if symbol != GOLD_CONTRACT:
                    return None
                windows = app.state.unified.checkpoint.get("gold_sessions", {}).values()
                eligible = [session for session in windows if session.get("valid") and session.get("levels")
                            and session["window"]["freeze"] <= stamp < session["window"]["end"]]
                if not eligible:
                    return None
                return max(eligible, key=lambda session: session["window"]["freeze"])["levels"]

            async def scenario_history(symbol, interval, now, lookback):
                return await structural_history(runtime_scanner, symbol, interval, now, lookback)

            app.state.structure_service = StructureService(runtime_scanner.exchange, runtime_scanner.database,
                                                           scenario_history, frozen_profile)
            app.state.structure_service.task = asyncio.create_task(app.state.structure_service.run())
            app.state.scanner.unified_connection_reporter = app.state.unified
            app.state.gold_optimizer = GoldOptimization(app.state.unified)
            for legacy in (app.state.gold, app.state.ny):
                legacy.retiring = True
                if legacy.enabled and not legacy.checkpoint.get("position"):
                    legacy.apply(legacy.config, False)
            gold_workers = (app.state.gold, app.state.ny, app.state.unified)
            notifier = NotificationService(app.state.scanner, app.state.gold,
                                           TelegramTransport(telegram_client), TelegramKeychain(), ny=app.state.ny)
            app.state.notifier = notifier
            finealgo = app.state.finealgo = FineAlgo(
                runtime_scanner.database, finealgo_client, notifier,
                authorized=os.getenv(PERMISSION_SETTING) == "granted")
            notifier.finealgo = finealgo
            finealgo.start()
            app.state.paper_reset = PaperReset(path, app.state.scanner, gold_workers, notifier)
            app.state.scanner.notice = notifier.publish
            app.state.gold.start()
            app.state.ny.start()
            app.state.unified.start()
            runtime = app.state.scanner
            if runtime.load("scanner_enabled") == "true" and not runtime.stop:
                runtime.task = asyncio.create_task(runtime.run_supervised())
            notifier.start()
            automation = app.state.automation = AutomationSupervisor(
                runtime, gold_workers, app.state.paper_reset)
            automation.task = asyncio.create_task(automation.run())
            if runtime.load("backend_active") == "true":
                notifier.publish(Notice.SERVICE, "Trading backend recovered after an unexpected shutdown",
                                 critical=True)
            runtime.save("backend_active", "true")
            try:
                yield
            finally:
                await app.state.structure_service.close()
                await app.state.gold_optimizer.close()
                await automation.close()
                await finealgo.close()
                await notifier.close()
                await app.state.gold.close()
                await app.state.ny.close()
                await app.state.unified.close()
                await app.state.liquidity.close()
                await app.state.scanner.pause()
                await market_socket.close()
                runtime.save("backend_active", "false")


app = FastAPI(title="BinocularTradingTerminal", lifespan=lifespan)
app.include_router(research_router)
app.include_router(finealgo_router)


ORIGINS = ["http://127.0.0.1:1420", "tauri://localhost", "http://tauri.localhost"]
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS,
                   allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"])


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = request.headers.get("host", "").split(":")[0]
    origin = request.headers.get("origin")
    if host not in ("127.0.0.1", "localhost") or origin and origin not in ORIGINS:
        return JSONResponse({"detail": "Origin denied"}, status_code=403)
    if request.method in ("PUT", "POST") and request.headers.get("content-type") != "application/json":
        return JSONResponse({"detail": "JSON required"}, status_code=415)
    return await call_next(request)


def scanner():
    return app.state.scanner


def active_paper_summary(s, scanner_account, gold_account, daily_from):
    """Each active strategy owns one independent virtual wallet."""
    scanner_daily = s.paper.realized(since=daily_from)
    gold_daily = s.database.execute("""SELECT COALESCE(SUM(json_extract(payload,'$.pnl')),0)
        FROM unified_gold_event WHERE stamp>=?""", (daily_from,)).fetchone()[0]
    position = gold_account.get("position")
    totals = {key: scanner_account[key] + gold_account[key]
              for key in ("balance", "realized", "unrealized")}
    scanner_margin = sum(
        order["quantity"] * order["fill_price"] / (order.get("leverage") or s.paper.risk.leverage)
        for order in scanner_account["positions"]
    )
    available = max(0., scanner_account["balance"] - scanner_margin) + gold_account["unallocated_wallet_balance"]
    return dict(**totals, equity=totals["balance"] + totals["unrealized"],
                margin_used=scanner_margin + gold_account["reserved_margin"], available_balance=available,
                daily=scanner_daily + gold_daily, positions=len(scanner_account["positions"]) + bool(position),
                exposure=scanner_account["exposure"] + (position["quantity"] * position["fill"] if position else 0),
                wallet_scope="independent_virtual_wallets")


def paper_day_start(now):
    return int(datetime.combine(datetime.fromtimestamp(now / 1000, IST).date(),
                                clock_time(), IST).timestamp() * 1000)


@app.get("/api/state")
async def state():
    s = scanner()
    rows = []
    for (symbol, interval), result in s.data.items():
        if not result["series"]:
            continue
        last = result["series"][-1]
        event = last["event"]
        active = result["active"]
        status = event["state"] if event else "WAIT"
        if active and s.config.follow_through and active["time"] == last["start"]:
            status = "PENDING CONFIRMATION"
        elif active and not event:
            status = "CONFIRMED" if s.config.follow_through else ("LONG" if active["side"] == 1 else "SHORT")
        rows.append(dict(symbol=symbol, interval=interval, time=last["start"], trend=last["trend"],
                         rsi=last["rsi"], adx=last["adx"], status=status, active=active,
                         price=last["close"]))
    marks = {k: v["series"][-1]["close"] for k, v in s.data.items() if v["series"]}
    account = s.paper.account(marks)
    gold = app.state.unified
    now = int(time() * 1000)
    gold_account = gold.paper.account(gold.checkpoint, gold.effective_config(now))
    latest = max([gold.checkpoint.get("cursor", 0), *s.watermark.values()])
    return dict(mode=s.mode, account=account, combined=active_paper_summary(s, account, gold_account, paper_day_start(now)),
                latest_candle=latest or None, bingx_connected=bool(s.market_socket and s.market_socket.connected), risk=asdict(s.paper.risk), status=s.status, emergency_stop=s.stop, rows=rows,
                logs=s.logs, watchlist=s.watchlist, strategy=asdict(s.config),
                intervals=list(INTERVALS), subscriptions=len(s.watchlist.subscriptions()) if s.task and not s.task.done() else 0)


class PaperResetConfirmation(BaseModel):
    ticket: str
    phrase: str


def require_paper_unlocked():
    if app.state.paper_reset.blocked:
        raise HTTPException(409, "Confirm or cancel the prepared paper reset first")


@app.get("/api/paper-reset")
async def paper_reset_status():
    return app.state.paper_reset.status()


@app.post("/api/paper-reset/prepare")
async def prepare_paper_reset():
    try:
        return await app.state.paper_reset.prepare()
    except (ValueError, OSError, sqlite3.Error):
        raise HTTPException(503, "Paper workers paused but the SQLite backup could not be verified") from None


@app.post("/api/paper-reset/confirm")
async def confirm_paper_reset(confirmation: PaperResetConfirmation):
    try:
        return await app.state.paper_reset.confirm(confirmation.ticket, confirmation.phrase)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


@app.post("/api/paper-reset/cancel")
async def cancel_paper_reset():
    return await app.state.paper_reset.cancel()


@app.get("/api/portfolios")
async def portfolios(include_activity: bool = False, include_ledger: bool = False):
    s = scanner()
    marks = {key: value["series"][-1]["close"] for key, value in s.data.items() if value["series"]}
    accounts = []
    now = int(time() * 1000)
    daily_from = paper_day_start(now)
    for identifier, name in ((BINOCULAR, "Binocular"),):
        paper = s.papers[identifier]
        account = paper.account(marks, include_orders=False)
        account["daily"] = paper.realized(since=daily_from)
        selected = identifier == s.portfolio_id
        accounts.append(dict(id=identifier, name=name, selected=selected,
                             running=selected and s.mode == "Paper" and s.task is not None and not s.task.done(),
                             strategy_id=identifier, risk=asdict(paper.risk),
                             account=account, metrics=paper.performance()))
    for gold, name in ((app.state.unified, "Unified Gold"),):
        config = gold.effective_config(now)
        account = gold.paper.account(gold.checkpoint, config)
        if account["position"]:
            account["position"] = dict(account["position"], symbol=config.symbol)
        account["positions"] = [account["position"]] if account["position"] else []
        account["orders"] = gold.paper.events()
        account["daily"] = s.database.execute(f"""SELECT COALESCE(SUM(json_extract(payload,'$.pnl')),0)
            FROM {gold.paper.event_table} WHERE stamp>=?""", (daily_from,)).fetchone()[0]
        calendar, availability = gold.session_status(now, config, account["orders"])
        account["orders"] = []
        accounts.append(dict(id=gold.portfolio, name=name, strategy_id=gold.portfolio,
                             running=gold.task is not None and not gold.task.done(),
                             selected=not gold.retiring or account["position"] is not None,
                             risk=config, account=account, calendar=calendar, availability=availability,
                             metrics=gold.paper.performance(gold.checkpoint.get("start_balance", config.starting_balance))))
    combined = active_paper_summary(s, accounts[0]["account"], accounts[1]["account"], daily_from)
    activity = {}
    if include_activity:
        scanner_orders = s.paper.orders()
        gold_orders = app.state.unified.paper.events(limit=250)
        events = sorted(scanner_orders + gold_orders, key=lambda event: event["time"])
        # Align the visible window to the shortest available ledger when a batch is truncated.
        cutoff = max((rows[-1]["time"] for rows in (scanner_orders, gold_orders) if len(rows) == 250), default=0)
        changes = [event["pnl"] for event in events if event["time"] > cutoff and event.get("pnl")]
        equity = combined["balance"] - sum(changes)
        curve = [equity]
        for change in changes:
            equity += change
            curve.append(equity)
        important = [event for event in reversed(events) if event.get("kind") in
                     ("Entry", "Stop", "Target", "Early exit", "Manual close", "Entry skipped")
                     or event.get("state") in ("LONG", "SHORT", "STOP LOSS", "TARGET HIT", "EARLY EXIT", "MANUAL CLOSE")]
        activity = dict(equity_history=curve, recent_events=important[:5])
    if include_ledger:
        gold = app.state.unified
        scanner_orders = s.paper.orders()
        gold_orders = gold.paper.events(limit=250)
        ledger = [dict(order, engine=BINOCULAR) for order in scanner_orders
                  if order.get("exit_fill") is not None and order.get("state") != "PARTIAL EXIT"]
        ledger.extend(dict(order, engine=GOLD_UNIFIED) for order in gold_orders if order["kind"] in
                      ("Target", "Stop", "Early exit", "Manual close", "Candidate", "Confirmed",
                       "Expired", "Entry skipped", "Entry expired"))
        for symbol, interval, raw in s.database.execute("SELECT symbol,interval,payload FROM paper_entry_pending"):
            stored = json.loads(raw)
            if (stored.get("generation") == s.paper.generation and stored.get("policy") == s.paper.risk.entry_policy
                    and 0 <= now - stored["confirmed"] <= s.paper.risk.max_delay_ms):
                event = stored["event"]
                ledger.append(dict(id=f"pending:{symbol}:{interval}", symbol=symbol, time=stored["confirmed"],
                                   side=event["signal"]["side"], price=event["price"], kind="Entry pending", engine=BINOCULAR))
        for (symbol, interval), evaluated in s.data.items():
            signal = evaluated.get("active")
            if signal:
                ledger.append(dict(id=f"active:{symbol}:{interval}", symbol=symbol, time=signal["time"],
                                   side=signal["side"], price=signal["price"], kind="Active call", engine=BINOCULAR))
        activity["ledger"] = sorted(ledger, key=lambda event: event["time"], reverse=True)
    return dict(**activity, portfolios=accounts, scanner=s.status, emergency_stop=s.stop,
                service=os.getenv("BINOCULAR_SERVICE", "manual"),
                websocket=bool(s.market_socket and s.market_socket.connected),
                subscriptions=len(s.watchlist.subscriptions()) if s.task and not s.task.done() else 0,
                strategy_streams=len(s.data),
                rest_requests=getattr(s.exchange, "requests", 0),
                rest_cache_hits=getattr(s.exchange, "cache_hits", 0),
                gold_heartbeat=app.state.gold.heartbeat, ny_heartbeat=app.state.ny.heartbeat,
                workers=app.state.automation.snapshot(),
                resources=app.state.automation.resources(),
                websocket_reconnects=max(0, getattr(s.market_socket, "connections", 0) - 1),
                market_metrics=market_diagnostics(s.market_socket, getattr(app.state, "market_data", None)),
                pending_deliveries={table: s.database.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE status='pending'").fetchone()[0]
                    for table in ("notification_outbox", "mac_notification")},
                combined=combined)


@app.post("/api/portfolios/{identifier}/{action}")
async def portfolio_action(identifier: str, action: str):
    s = scanner()
    if action not in ("start", "pause"):
        raise HTTPException(404, "Unknown portfolio action")
    if identifier in (GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED, "gold_asian"):
        worker = gold_worker(identifier)
        return await apply_gold(worker, worker.config, action == "start")
    if identifier not in s.papers:
        raise HTTPException(404, "Unknown portfolio")
    if identifier != s.portfolio_id:
        raise HTTPException(409, "Select this indicator in Strategies before starting its scanner")
    if action == "start":
        require_paper_unlocked()
        if s.stop:
            raise HTTPException(409, "Clear emergency stop first")
        s.mode = "Paper"
        s.save("mode", "Paper")
    return await scanner_action(action)


class ManualPaperClose(BaseModel):
    symbol: str | None = None
    entry_id: str


@app.post("/api/portfolios/{identifier}/close")
async def manual_paper_close(identifier: str, request: ManualPaperClose):
    require_paper_unlocked()
    s = scanner()
    if identifier not in (BINOCULAR, GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED):
        raise HTTPException(404, "Unknown paper portfolio")
    try:
        now = await s.exchange.time()
    except (ValueError, httpx.HTTPError, KeyError):
        raise HTTPException(503, "Exchange clock unavailable") from None
    require_paper_unlocked()
    if identifier == BINOCULAR:
        position = s.paper.position(request.symbol)
        if not position or position["id"] != request.entry_id:
            raise HTTPException(409, "Paper position has already changed")
        series = s.data.get((request.symbol, position["interval"]), {}).get("series", [])
        mark = series[-1] if series else None
        if (not mark or not 0 <= now - mark["start"] - mark["interval"] < mark["interval"]
                or mark["start"] + mark["interval"] < position.get("watermark", position["time"])):
            raise HTTPException(409, "A fresh completed paper mark is required")
        s.paper.order(request.symbol, position["interval"],
                      {"start": now - mark["interval"], "interval": mark["interval"]},
                      {"state": "MANUAL CLOSE", "time": now, "price": mark["close"],
                       "signal": {"side": position["side"], "time": position["signal_time"]}},
                      now, None)
    else:
        runtime = gold_worker(identifier)
        try:
            runtime.manual_close(request.entry_id, now)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
    return {"closed": True}


@app.get("/api/contracts")
async def contracts():
    try:
        return await scanner().exchange.contracts()
    except (ValueError, httpx.HTTPError) as error:
        raise HTTPException(502, str(error)) from error


@app.get("/api/market-tickers")
async def market_tickers():
    s = scanner()
    async with s.ticker_lock:
        if monotonic()-s.tickers[0] >= 30 or not s.tickers[1]:
            try:
                rows = await s.exchange.get("/openApi/swap/v2/quote/ticker")
            except (ValueError, httpx.HTTPError):
                if not s.tickers[1]:
                    raise HTTPException(502, "BingX ticker statistics unavailable") from None
                return s.tickers[1]
            items = []
            for row in rows:
                try:
                    price = float(row["lastPrice"])
                    change = float(str(row["priceChangePercent"]).rstrip("%"))
                    volume = float(row["quoteVolume"])
                    if all(map(isfinite, (price, change, volume))) and row["symbol"].endswith("-USDT"):
                        items.append(dict(symbol=row["symbol"], price=price, change=change,
                                          volume=volume, close_time=int(row["closeTime"])))
                except (ValueError, KeyError, TypeError):
                    continue
            s.tickers = monotonic(), items
        return s.tickers[1]


@app.put("/api/watchlist")
async def watchlist(settings: Watchlist):
    s = scanner()
    if any(paper.positions() for paper in s.papers.values()):
        raise HTTPException(409, "Close scanner paper positions before changing the watchlist")
    subscriptions = len(settings.subscriptions())
    if subscriptions > settings.subscription_limit:
        raise HTTPException(422, f"This watchlist needs {subscriptions} feeds. "
                                 f"The selected limit is {settings.subscription_limit} and the maximum is 64.")
    running = s.task is not None
    await s.pause()
    s.watchlist = settings
    s.save("watchlist", settings.model_dump_json())
    s.data.clear()
    s.engines.clear()
    s.watermark.clear()
    s.previews.clear()
    s.retry_after.clear()
    s.rejections.clear()
    if running and not s.stop and not app.state.paper_reset.blocked:
        s.task = asyncio.create_task(s.run_supervised())
    return await state()


@app.put("/api/strategy")
async def strategy(settings: Config):
    s = scanner()
    if s.paper.positions():
        raise HTTPException(409, "Close paper positions before changing the strategy")
    running = s.task is not None
    await s.pause()
    s.config = settings
    s.save("strategy", json.dumps(asdict(settings)))
    s.data.clear()
    s.engines.clear()
    s.watermark.clear()
    s.previews.clear()
    s.retry_after.clear()
    s.rejections.clear()
    if running and not s.stop and not app.state.paper_reset.blocked:
        s.task = asyncio.create_task(s.run_supervised())
    return await state()


@app.post("/api/scanner/{action}")
async def scanner_action(action: str):
    s = scanner()
    if action == "start":
        require_paper_unlocked()
    if action in ("paper", "scan"):
        mode = "Paper" if action == "paper" else "Scanner"
        if mode == "Scanner" and s.paper.positions():
            raise HTTPException(409, "Paper positions are still open")
        s.mode = mode
        s.save("mode", mode)
        s.watermark.clear()
        return await state()
    if action == "start" and s.stop:
        raise HTTPException(409, "Clear emergency stop first")
    if action == "start" and (s.task is None or s.task.done()):
        s.save("scanner_enabled", "true")
        s.task = asyncio.create_task(s.run_supervised())
        s.notice(Notice.SCANNER, f"{s.config.indicator} scanner started")
    elif action == "stop":
        s.stop = True
        s.save("stop", "true")
        s.save("scanner_enabled", "false")
        await s.pause()
        await app.state.gold.close()
        app.state.gold.apply(app.state.gold.config, False)
        await app.state.ny.close()
        app.state.ny.apply(app.state.ny.config, False)
        await app.state.unified.close()
        app.state.unified.apply(app.state.unified.config, False)
        s.notice(Notice.SCANNER, "Binocular scanner stopped · emergency stop", critical=True)
    elif action == "reset":
        s.stop = False
        s.save("stop", "false")
        await s.pause()
    elif action == "pause":
        running = s.task is not None and not s.task.done()
        s.save("scanner_enabled", "false")
        await s.pause()
        if running:
            s.notice(Notice.SCANNER, "Binocular scanner paused")
    elif action != "start":
        raise HTTPException(404, "Unknown scanner action")
    return await state()


@app.get("/api/notifications/mac")
async def mac_notifications():
    return app.state.notifier.mac.snapshot()


@app.put("/api/notifications/mac")
async def save_mac_notifications(preferences: NativePreferences):
    notifier = app.state.notifier
    with notifier.outbox.db:
        if preferences.enabled and not (notifier.preferences.enabled or notifier.mac.prefs.enabled):
            notifier.seed_ledgers()
    notifier.mac.configure(preferences)
    return notifier.mac.snapshot()


@app.post("/api/notifications/mac/permission")
async def mac_permission(prompt: bool = False):
    channel = app.state.notifier.mac
    await channel.check(prompt)
    return channel.snapshot()


@app.post("/api/notifications/mac/test", status_code=202)
async def test_mac_notification():
    notifier = app.state.notifier
    with notifier.outbox.db:
        now = int(notifier.clock())
        last = notifier.outbox.cursor("mac_last_test")
        if last is not None and now < last + 10:
            raise HTTPException(429, "Wait ten seconds before another test")
        notifier.outbox.checkpoint("mac_last_test", now)
        notifier.mac.enqueue(NotificationEvent(uuid4().hex, Notice.TEST, "macOS notification test", now, True), now)
    return notifier.mac.snapshot()


@app.post("/api/notifications/mac/navigation")
async def mac_notification_navigation():
    return app.state.notifier.mac.navigation() or {}


@app.get("/api/telegram")
async def telegram_settings():
    return app.state.notifier.snapshot()


@app.put("/api/telegram")
async def save_telegram_settings(request: Request):
    # Validate manually so neither an invalid input nor a Keychain failure can echo a secret.
    try:
        payload = await request.json()
        if not isinstance(payload, dict) or not set(payload) <= {"preferences", "token"}:
            raise ValueError
        preferences = NotificationPreferences.model_validate(payload["preferences"])
        token = payload.get("token")
        if token is not None and not valid_token(token):
            raise ValueError
    except (TypeError, KeyError, ValueError):
        raise HTTPException(422, "Invalid Telegram settings or bot token format") from None
    try:
        await app.state.notifier.configure(preferences, token)
    except KeychainCredentialError as error:
        raise HTTPException(409, str(error)) from None
    return app.state.notifier.snapshot()


@app.post("/api/telegram/test", status_code=202)
async def test_telegram_delivery():
    try:
        app.state.notifier.test_notification()
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return app.state.notifier.snapshot()


class GoldSettings(BaseModel):
    config: GoldConfig
    enabled: bool


@app.get("/api/gold")
async def gold_state():
    return app.state.gold.state()


@app.put("/api/gold")
async def gold_settings(settings: GoldSettings):
    return await apply_gold(app.state.gold, settings.config, settings.enabled)


class NewYorkSettings(BaseModel):
    config: NewYorkConfig
    enabled: bool


@app.get("/api/gold/ny")
async def new_york_state():
    return app.state.ny.state()


@app.put("/api/gold/ny")
async def new_york_settings(settings: NewYorkSettings):
    return await apply_gold(app.state.ny, settings.config, settings.enabled)


def gold_worker(identifier):
    return {GOLD_UNIFIED: app.state.unified, GOLD_NY: app.state.ny}.get(identifier, app.state.gold)


class UnifiedGoldSettings(BaseModel):
    config: UnifiedGoldConfig
    enabled: bool


@app.get("/api/gold/unified")
async def unified_gold_state():
    return app.state.unified.state()


@app.put("/api/gold/unified")
async def unified_gold_settings(settings: UnifiedGoldSettings):
    return await apply_gold(app.state.unified, settings.config, settings.enabled)


@app.get("/api/gold/unified/performance")
async def gold_paper_performance():
    gold = app.state.unified
    from .replay import gold_breakdown
    events = gold.paper.performance_events()
    groups = await asyncio.to_thread(gold_breakdown, events, gold.config)
    return dict(groups=groups, net=sum(event.get("pnl", 0) for event in events))


@app.get("/api/gold/unified/history")
async def unified_gold_history(start: int = Query(0, ge=0), end: int = Query(9_000_000_000_000, ge=1),
                               before: int = Query(9_000_000_000, ge=0), limit: int = Query(100, ge=1, le=200),
                               session: str | None = None, family: str | None = None, side: int | None = None,
                               kind: str | None = None, policy: Policy | None = None):
    if start >= end:
        raise HTTPException(422, "History end must be after start")
    return app.state.unified.paper.history_page(start=start, end=end, before=before, limit=limit,
        filters=dict(session_name=session, family=family, side=side, kind=kind, policy=policy))


@app.get("/api/gold/unified/history/detail")
async def unified_gold_history_detail(id: str):
    records = app.state.unified.paper.history_detail(id)
    if records is None:
        raise HTTPException(404, "Gold paper event not found")
    return records


@app.get("/api/gold/unified/history/candles")
async def unified_gold_history_candles(end: int = Query(ge=60_000), minutes: int = Query(600, ge=1, le=1440)):
    worker = app.state.unified
    finish = end // 60_000 * 60_000
    start = max(0, finish-minutes*60_000)
    try:
        rows, _ = await research_history(worker.exchange, worker.scanner.database, worker.config.symbol, "1m", start, finish)
    except (ValueError, httpx.HTTPError) as error:
        raise HTTPException(422, str(error)) from error
    return dict(candles=[asdict(row) for row in rows], before=start)


@app.get("/api/gold/unified/replay")
async def unified_gold_replay(start: int, end: int, holdout: bool = False,
                              capital: float | None = Query(None, ge=1, le=1e9),
                              leverage: float | None = Query(None, ge=1, le=GOLD_MAX_PAPER_LEVERAGE),
                              session: Literal["all", "Sydney", "Tokyo", "London", "New York"] = "all",
                              family: GoldSignalFamily = "both",
                              entry_policy: Policy | None = None,
                              confirmation_minutes: int | None = None,
                              entry_filters: Literal["saved", "on", "off"] = "saved",
                              preset_id: str | None = None, preset_revision: int | None = None,
                              source_run: str | None = None, source_result: int | None = None):
    if confirmation_minutes not in (None, 1, 5, 15):
        raise HTTPException(422, "Choose 1, 5, or 15 confirmation minutes")
    updates = dict(session_filter=session, signal_family=family)
    if entry_filters != "saved":
        enabled = entry_filters == "on"
        updates.update(enforce_min_net_rr=enabled, enforce_session_risk_limit=enabled,
                       require_positive_net_reward=enabled)
    if confirmation_minutes is not None:
        updates["confirmation_minutes"] = confirmation_minutes
    if capital is not None:
        updates["starting_balance"] = capital
    if leverage is not None:
        updates["leverage"] = leverage
    if preset_id:
        preset = find_preset(preset_id, preset_revision)
        updates = preset["payload"]["config"]
    elif source_run and source_result is not None:
        optimizer = app.state.gold_optimizer
        run = optimizer.read(source_run, 0)
        row = optimizer.result(source_run, source_result)
        if not run or not row:
            raise HTTPException(404, "Source optimization result not found")
        updates = effective_config(run,row).model_dump()
    # Old replay links may supply a policy. Unified Gold always uses market entry.
    return await replay_gold_api(app.state.unified, start, end, None, None, holdout, updates=updates)


class GoldOptimizationRequest(BaseModel):
    start: int
    end: int
    capital: float = Field(gt=0, le=1e9)
    session: Literal["all", "Sydney", "Tokyo", "London", "New York"] = "all"
    family: GoldSignalFamily = "both"
    leverage: float | None = Field(None, ge=1, le=GOLD_MAX_PAPER_LEVERAGE)
    margin_mode: Literal["cross", "isolated"] | None = None
    risk_fraction: float | None = Field(None, gt=0, le=.01)
    max_margin_usdt: float | None = Field(None, gt=0)
    confirmation_minutes: Literal[1, 5, 15] | None = None


    sizing_mode: Literal["risk", "fixed_margin", "equity_fraction"] | None = None
    fixed_margin_usdt: float | None = Field(None, gt=0, le=1e9)
    equity_sizing_fraction: float | None = Field(None, gt=0, le=.25)
    preset_id: str | None = None
    preset_revision: int | None = Field(None, ge=1)
    search: SearchOptions = Field(default_factory=SearchOptions)


def optimization_config(options, saved):
    overrides = options.model_dump(exclude_none=True, exclude={"start", "end", "capital", "session", "family", "search", "preset_id", "preset_revision"})
    if "max_margin_usdt" in options.model_fields_set:
        overrides["max_margin_usdt"] = options.max_margin_usdt
    if options.preset_id:
        return type(saved).model_validate(find_preset(options.preset_id, options.preset_revision)["payload"]["config"])
    return type(saved).model_validate(saved.model_dump() | dict(starting_balance=options.capital,
                                      session_filter=options.session, signal_family=options.family, **overrides))


@app.post("/api/gold/unified/optimizations/preview")
async def preview_gold_optimization(options: GoldOptimizationRequest):
    try:
        raw, effective, total, _ = search_plan(optimization_config(options, app.state.unified.config), options.search)
        return dict(raw=raw, effective=effective, total=total)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.post("/api/gold/unified/optimizations", status_code=202)
async def start_gold_optimization(options: GoldOptimizationRequest):
    try:
        config = optimization_config(options, app.state.unified.config)
        return app.state.gold_optimizer.start(config, options.start, options.end, options.search)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.get("/api/gold/unified/optimizations")
async def list_gold_optimizations():
    return app.state.gold_optimizer.list()


@app.get("/api/gold/unified/optimizations/{identifier}")
async def get_gold_optimization(identifier: str):
    result = app.state.gold_optimizer.read(identifier, 50)
    if result is None:
        raise HTTPException(404, "Gold optimization run not found")
    if (result.get("search") or {}).get("mode") != "grid":
        return app.state.gold_optimizer.read(identifier)
    return result


@app.post("/api/gold/unified/optimizations/{identifier}/cancel")
async def cancel_gold_optimization(identifier: str):
    app.state.gold_optimizer.cancel(identifier)
    return await get_gold_optimization(identifier)


@app.post("/api/gold/unified/optimizations/{identifier}/resume", status_code=202)
async def resume_gold_optimization(identifier: str):
    try:
        return app.state.gold_optimizer.resume(identifier)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@app.post("/api/gold/unified/optimizations/{identifier}/leaderboard")
async def gold_leaderboard(identifier: str, filters: LeaderboardQuery,
                           page: int = Query(1, ge=1, le=2**53), size: int = Query(10, ge=1, le=100),
                           positive_only: bool = False):
    optimizer = app.state.gold_optimizer
    if optimizer.read(identifier, 0) is None:
        raise HTTPException(404, "Gold optimization run not found")
    return await optimizer.ranked_page(identifier, filters, offset=(page-1)*size, limit=size,
                                       positive_only=positive_only)


@app.post("/api/gold/unified/optimizations/{identifier}/consensus")
async def gold_consensus(identifier: str, filters: ConsensusQuery):
    optimizer = app.state.gold_optimizer
    run = optimizer.read(identifier, 0)
    if run is None:
        raise HTTPException(404, "Gold optimization run not found")
    return await optimizer.ranked_query(identifier, filters, lambda _, rows: analyze(run, rows, filters))


class ConsensusReplayRequest(BaseModel):
    parameters: dict[str, bool | float | str]
    original_result: int = Field(ge=1)
    start: int | None = None
    end: int | None = None


@app.post("/api/gold/unified/optimizations/{identifier}/consensus/replay")
async def replay_gold_consensus(identifier: str, proposal: ConsensusReplayRequest):
    if not proposal.parameters.keys() <= set(PARAMETERS) | set(GOLD_FILTER_FIELDS):
        raise HTTPException(422, "Unsupported consensus parameters")
    try:
        return await app.state.gold_optimizer.replay_consensus(identifier, proposal)
    except (ValueError, httpx.HTTPError) as error:
        raise HTTPException(422, str(error)) from error


def preset_repository():
    return GoldPresets(scanner().database)


def find_preset(identifier, revision=None):
    preset = preset_repository().get(identifier, revision)
    if preset is None:
        raise HTTPException(404, "Gold preset not found")
    return preset


def preset_payload(write):
    if write.payload is not None and not write.run_id:
        # Imported performance is not trusted as a local research result.
        return PresetPayload(config=write.payload.config, methodology="Imported configuration")
    if write.run_id and write.holdout_start is not None and write.holdout_end is not None:
        row = scanner().database.execute("""SELECT report FROM gold_consensus_holdout
            WHERE run_id=? AND start=? AND end=?""", (write.run_id,write.holdout_start,write.holdout_end)).fetchone()
        if not row or not row[0]:
            raise ValueError("Evaluate this consensus proposal before saving its research")
        data = json.loads(row[0])
        data["metrics"] = {phase:{key:value for key,value in values.items() if key not in ("equity","breakdown")}
                           for phase,values in data["metrics"].items()}
        return PresetPayload(**data, source_run=write.run_id, methodology="Consensus replay with fresh holdout",
                             status="historically_evaluated")
    optimizer = app.state.gold_optimizer
    run = optimizer.read(write.run_id, 0) if write.run_id else None
    row = optimizer.result(write.run_id, write.result_id) if run and write.result_id else None
    if not row:
        raise ValueError("Choose a completed configuration or provide a preset payload")
    phases = [phase for phase in ("train","validation","test") if phase in row]
    return PresetPayload(config=effective_config(run,row), engine_version=run["version"],
                         source_run=write.run_id, source_result=write.result_id,
                         periods={phase:period_bounds(run,phase) for phase in phases},
                         metrics={phase:{key:value for key,value in row[phase].items() if key not in ("equity","breakdown")}
                                  for phase in phases}, status="historically_evaluated")


@app.get("/api/gold/unified/presets", response_model=list[PresetRecord])
async def list_gold_presets(archived: bool = False):
    return preset_repository().list(archived)


class SessionPresetReference(BaseModel):
    id: str
    revision: int = Field(ge=1)


class GoldSessionPlan(BaseModel):
    bindings: dict[SessionName, SessionPresetReference]
    current: UnifiedGoldConfig
    confirmed: bool = False


@app.post("/api/gold/unified/session-plan")
async def configure_gold_session_plan(plan: GoldSessionPlan):
    gold = app.state.unified
    if plan.current != gold.config:
        raise HTTPException(409, "Paper settings changed. Reload the session plan.")
    bindings = {}
    for name, reference in plan.bindings.items():
        preset = find_preset(reference.id, reference.revision)
        source = preset["payload"]["config"]
        if preset["archived"] or source["session_filter"] not in ("all", name):
            raise HTTPException(422, f"Preset is unavailable or not applicable to {name}")
        bindings[name] = dict(preset_id=reference.id, revision=reference.revision,
                              parameters={key:source[key] for key in SESSION_STRATEGY_FIELDS})
    config = UnifiedGoldConfig.model_validate(gold.config.model_dump() |
                 {"session_strategies": bindings, "session_filter": "all"})
    if plan.confirmed:
        require_paper_unlocked()
        if scanner().stop:
            raise HTTPException(409, "Clear emergency stop before changing Gold settings")
        gold.apply(config,gold.enabled)
    return dict(config=json_snapshot(config), effective_revision=gold.effective_config(int(time()*1000)).configuration_revision,
                pending_revision=config.configuration_revision)


@app.get("/api/gold/unified/presets/{identifier}", response_model=PresetRecord)
async def read_gold_preset(identifier: str, revision: int | None = None):
    return find_preset(identifier, revision)


@app.post("/api/gold/unified/presets", status_code=201, response_model=PresetRecord)
async def create_gold_preset(write: PresetWrite):
    try:
        return preset_repository().save(write, preset_payload(write))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.put("/api/gold/unified/presets/{identifier}", response_model=PresetRecord)
async def revise_gold_preset(identifier: str, write: PresetWrite):
    try:
        prior = find_preset(identifier)
        payload = (preset_payload(write) if write.run_id or write.payload else
                   PresetPayload.model_validate(prior["payload"]))
        return preset_repository().save(write, payload, identifier)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@app.post("/api/gold/unified/presets/{identifier}/duplicate", status_code=201, response_model=PresetRecord)
async def duplicate_gold_preset(identifier: str, write: PresetWrite):
    try:
        return preset_repository().save(write, PresetPayload.model_validate(find_preset(identifier)["payload"]))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@app.post("/api/gold/unified/presets/{identifier}/archive", response_model=PresetRecord)
async def archive_gold_preset(identifier: str, revision: int = Query(ge=1)):
    try:
        return preset_repository().archive(identifier, revision)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@app.get("/api/gold/unified/presets/{identifier}/export", response_model=PresetRecord)
async def export_gold_preset(identifier: str):
    return find_preset(identifier)


class ApplyGoldPreset(BaseModel):
    confirmed: Literal[True]
    revision: int = Field(ge=1)
    current: UnifiedGoldConfig


@app.post("/api/gold/unified/presets/{identifier}/apply")
async def apply_gold_preset(identifier: str, approval: ApplyGoldPreset):
    gold = app.state.unified
    preset = find_preset(identifier)
    if preset["archived"] or preset["revision"] != approval.revision or approval.current != gold.config:
        raise HTTPException(409, "Preset or paper settings changed. Review before applying.")
    require_paper_unlocked()
    if scanner().stop:
        raise HTTPException(409, "Clear emergency stop before changing Gold settings")
    gold.apply(UnifiedGoldConfig.model_validate(preset["payload"]["config"] |
                 {"starting_balance":gold.config.starting_balance}), gold.enabled)
    return gold.state()


@app.get("/api/gold/unified/optimizations/{identifier}/results/{combination}")
async def get_gold_optimization_replay(identifier: str, combination: int,
                                      period: Literal["train", "validation", "test"] = "train"):
    detail = await app.state.gold_optimizer.detail(identifier, combination, period)
    if detail is None:
        raise HTTPException(404, "Replay result not found")
    return Response(await asyncio.to_thread(json.dumps, detail), media_type="application/json")


class ApplyGoldFilters(BaseModel):
    confirmed: Literal[True]
    current: dict[str, bool | int | float | str]
    fields: list[str] | None = None


@app.post("/api/gold/unified/optimizations/{identifier}/results/{combination}/apply")
async def apply_gold_optimization(identifier: str, combination: int, approval: ApplyGoldFilters):
    run = await get_gold_optimization(identifier)
    result = app.state.gold_optimizer.result(identifier, combination)
    if run["status"] != "completed" or result is None:
        raise HTTPException(409, "Choose a result from a completed optimization")
    gold = app.state.unified
    parameters = result.get("parameters", result["filters"])
    approved = set(approval.fields if approval.fields is not None else GOLD_FILTER_FIELDS)
    if not approved or not approved <= parameters.keys() or not approved <= set(PARAMETERS) | set(GOLD_FILTER_FIELDS):
        raise HTTPException(422, "Choose supported strategy settings from this result")
    current = {field: getattr(gold.config, field) for field in approved}
    if approval.current != current:
        raise HTTPException(409, "Gold settings changed. Review the current settings before applying.")
    try:
        config = type(gold.config).model_validate(gold.config.model_dump() |
                                                {field: parameters[field] for field in approved})
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    require_paper_unlocked()
    if scanner().stop:
        raise HTTPException(409, "Clear emergency stop before changing Gold settings")
    gold.apply(config, gold.enabled)
    return {field: getattr(gold.config, field) for field in approved}


async def apply_gold(gold, config, enabled):
    require_paper_unlocked()
    if enabled and scanner().stop:
        raise HTTPException(409, "Clear emergency stop before starting Gold")
    if enabled and gold.retiring and not gold.checkpoint.get("position"):
        raise HTTPException(409, "Use Unified Gold for new paper trades")
    gold.apply(config, enabled)
    if not enabled:
        await gold.close()
    gold.start()
    return gold.state()


@app.get("/api/portfolios/archive")
async def archived_scanner():
    database = scanner().database
    return dict(label="Legacy GG Shot archive",
                orders=[json.loads(row[0]) for row in database.execute("""
                    SELECT payload FROM gg_paper_order
                    UNION ALL SELECT payload FROM paper_order
                    WHERE json_array_length(payload,'$.targets')=4 OR json_extract(payload,'$.portfolio_id')='gg_shot'
                """)],
                positions=[json.loads(row[0]) for row in database.execute(
                    "SELECT payload FROM gg_paper_position UNION ALL SELECT payload FROM archived_scanner_position")])


@app.get("/api/portfolios/archive/gold")
async def archived_gold(offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=500)):
    now = int(time() * 1000)
    rows = []
    for worker in (app.state.gold, app.state.ny):
        config = worker.effective_config(now)
        account = worker.paper.account(worker.checkpoint, config)
        rows.append(dict(id=worker.portfolio, name=worker.label, running=bool(worker.task and not worker.task.done()),
                         account=account, symbol=config.symbol,
                         orders=[json.loads(row[0]) for row in scanner().database.execute(
                             f"SELECT payload FROM {worker.paper.event_table} ORDER BY stamp DESC, rowid DESC LIMIT ? OFFSET ?",
                             (limit, offset))]))
    return rows


@app.get("/api/gold/replay")
async def gold_replay(start: int, end: int, candidate_profile_start: str | None = None,
                      candidate_profile_end: str | None = None, holdout: bool = False):
    return await replay_gold_api(app.state.gold, start, end, candidate_profile_start, candidate_profile_end, holdout)


@app.get("/api/gold/ny/replay")
async def new_york_replay(start: int, end: int, candidate_profile_start: str | None = None,
                          candidate_profile_end: str | None = None, holdout: bool = False,
                          compare_variants: bool = False):
    return await replay_gold_api(app.state.ny, start, end, candidate_profile_start, candidate_profile_end,
                                 holdout, compare_variants=compare_variants)


async def replay_gold_api(gold, start, end, candidate_profile_start, candidate_profile_end, holdout,
                          *, compare_variants=False, updates=None):
    width = gold.config.candle_interval
    if start < 0 or start % width or end % width or not 0 < end - start <= 7 * DAY:
        raise HTTPException(422, f"Choose UTC {gold.config.native_interval} boundaries within a seven-day range")
    try:
        now = await gold.exchange.time()
        if end > now:
            raise ValueError("Replay end must be in the past")
        config = type(gold.config).model_validate(gold.config.model_dump() | (updates or {}))
        market = await gold_contract(gold.exchange, config.symbol)
        try:
            funding = await gold.exchange.funding(market, start, end - 1)
            funding_status = "BingX funding records returned" if funding else "No funding records returned"
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            funding, funding_status = (), "Funding unavailable"
        contract = await instrument_terms(gold.exchange) if gold.portfolio == GOLD_UNIFIED else None
        configs = [config]
        if compare_variants:
            configs = [config.model_copy(update={"profile_variant":variant})
                       for variant in ("opening_range","previous_session")]
        elif candidate_profile_start or candidate_profile_end:
            if not candidate_profile_start or not candidate_profile_end:
                raise ValueError("Supply both candidate profile times")
            configs.append(gold.config_class(**{**config.model_dump(),
                                         "profile_start": clock_time.fromisoformat(candidate_profile_start),
                                         "profile_end": clock_time.fromisoformat(candidate_profile_end)}))
        history_start = start
        if any(item.uses_previous_profile for item in configs):
            history_start = max(0, min(start, config.reference_window(config.local(start).date())[0]))
        visual = gold.portfolio == GOLD_UNIFIED
        if visual:
            history_start = max(0, start - DAY)
            candles, quality = await research_history(gold.exchange, gold.scanner.database, market, "1m", history_start, end)
            if not candles:
                raise ValueError("BingX returned no completed Gold candles for the requested range")
        else:
            candles = await minutes(gold.exchange, market, history_start, end, now, width=width, native=config.native_interval)
        runs, folds, cutoff = await asyncio.to_thread(
            gold_window_trial, candles, configs, funding=funding, start=start, end=end, holdout=holdout, contract=contract, visual=visual)
        app.state.notifier.publish(Notice.BACKTEST, f"PAPER RESEARCH · {gold.label} backtest completed",
                                   f"gold-backtest:{gold.portfolio}:{start}:{end}:{holdout}:{compare_variants}",
                                   scope=gold.portfolio)
        result = dict(baseline=runs[0], market_symbol=market, funding_status=funding_status,
                      windows=[item.model_dump(mode="json") for item in configs],
                      walk_forward=folds, evaluation_start=cutoff, holdout=holdout)
        if visual:
            result.update(candles=[asdict(bar) for bar in candles], quality=quality,
                          execution_interval="1m", start=start, end=end)
        if len(runs) == 2:
            result["candidate"] = runs[1]
        return result
    except (ValueError, KeyError, TypeError, httpx.HTTPError) as error:
        raise HTTPException(422, str(error)) from error


class LiquidityPreferences(BaseModel):
    symbols: list[str] = Field(default_factory=list, max_length=2)
    retention_hours: int = Field(default=24, ge=1, le=168)
    leverage_weights: dict[str, float] = Field(default_factory=lambda: {"10": 1, "25": 1, "50": 1, "100": 1})
    maintenance_pct: float = Field(default=.5, ge=0, le=.9)
    half_life_seconds: int = Field(default=60, ge=5, le=180)

    @field_validator("leverage_weights")
    @classmethod
    def weights(cls, value):
        if set(value) != {"10", "25", "50", "100"} or not all(0 <= item <= 100 for item in value.values()) or not any(value.values()):
            raise ValueError("Assign weights from 0 to 100 and keep at least one positive scenario")
        return value


@app.get("/api/liquidity-settings")
async def liquidity_settings():
    return app.state.liquidity.settings


@app.put("/api/liquidity-settings")
async def save_liquidity_settings(settings: LiquidityPreferences):
    if len(set(settings.symbols)) != len(settings.symbols) or any(
        symbol not in scanner().watchlist.symbols for symbol in settings.symbols
    ):
        raise HTTPException(422, "Select up to two distinct watchlist contracts")
    payload = settings.model_dump()
    scanner().save("liquidity_settings", settings.model_dump_json())
    app.state.liquidity.configure(payload)
    return payload


@app.get("/api/liquidity/{symbol}")
async def liquidity(symbol: str, minutes: int = 0, latest: bool = False):
    if symbol not in scanner().watchlist.symbols:
        raise HTTPException(404, "Add this contract to the watchlist first")
    return app.state.liquidity.watch(symbol).snapshot(min(10080, max(0, minutes)), latest_only=latest)


async def structural_history(service, symbol, interval, now, lookback):
    width = INTERVALS[interval]
    cutoff = now // width * width
    cached = service.data.get((symbol, interval), {}).get("series", [])
    if len(cached) >= lookback and cached[-1]["start"] + width == cutoff:
        return [Candle(**{key: row[key] for key in Candle.__dataclass_fields__}) for row in cached[-lookback:]]
    native = native_interval(interval)
    # Request enough native observations to fill the display timeframe.
    rows = await service.exchange.candles(symbol, native, limit=min(1440, lookback * width // INTERVALS[native]),
                                         endTime=cutoff - 1)
    return aggregate(rows, width, cutoff)[-lookback:]


def structural_settings(major: int = Query(480, ge=100, le=720),
                        minor: int = Query(120, ge=40, le=240),
                        major_prominence: float = Query(1.2, ge=.25, le=6),
                        minor_prominence: float = Query(.65, ge=.15, le=4),
                        projection: int = Query(24, ge=4, le=60)):
    return ChannelSettings(major, minor, major_prominence, minor_prominence, projection)


def structural_strategy_comparison(symbol, interval, now, scenarios):
    confirmed = {item["direction"] for item in scenarios if item["state"] == "Confirmed"}
    if not confirmed:
        return "No confirmed structural signal on this timeframe"
    if symbol == GOLD_CONTRACT:
        sessions = app.state.unified.checkpoint.get("gold_sessions", {}).values()
        directions = {pending["side"] for item in sessions if (pending := item.get("pending"))
                      and pending.get("expires", 0) >= now}
    else:
        active = scanner().data.get((symbol, interval), {}).get("active")
        directions = ({active["side"]} if active and
                      0 <= now-active["time"] <= 2 * INTERVALS[interval] else set())
    if not directions:
        return "Structural confirmation only; no fresh existing strategy candidate to compare"
    if len(confirmed | directions) > 1:
        return "Structural confirmation and an existing strategy candidate disagree; analysis only"
    return "Structural confirmation and the existing strategy candidate agree; analysis only"


@app.get("/api/liquidity/{symbol}/{interval}/structure")
async def liquidity_structure(symbol: str, interval: str, strength: int = Query(3, ge=1, le=12),
                              settings: ChannelSettings = Depends(structural_settings)):
    service = scanner()
    if symbol not in {*service.watchlist.symbols, GOLD_CONTRACT} or interval not in INTERVALS:
        raise HTTPException(404, "Unknown watchlist contract or timeframe")
    try:
        now = await service.exchange.time()
        history, analysis = await app.state.structure_service.snapshot(symbol, interval, now, strength, settings)
    except (ValueError, KeyError, TypeError, httpx.HTTPError):
        raise HTTPException(502, "Could not load BingX candle history") from None
    analysis["strategy_comparison"] = structural_strategy_comparison(symbol, interval, now, analysis["scenarios"])
    candles = history[-150:]
    metadata = service.liquidity_metadata.get(symbol)
    if not metadata or monotonic()-metadata[0] >= 60:
        interest, funding, contracts = await asyncio.gather(
            service.exchange.get("/openApi/swap/v2/quote/openInterest", symbol=symbol),
            service.exchange.get("/openApi/swap/v2/quote/premiumIndex", symbol=symbol),
            service.exchange.contracts(),
            return_exceptions=True,
        )
        contract = next((row for row in contracts if row.get("symbol") == symbol), {}) if isinstance(contracts, list) else {}
        metadata = monotonic(), dict(
            price_precision=contract.get("pricePrecision"),
            open_interest=interest.get("openInterest") if isinstance(interest, dict) else None,
            funding=funding.get("lastFundingRate") if isinstance(funding, dict) else None,
        )
        service.liquidity_metadata[symbol] = metadata
    anchor = candles[-1].end if candles else 0
    previous = service.daily_ranges.get(symbol, {}).get(anchor // DAY - 1)
    return dict(candles=[asdict(bar) for bar in candles], zones=structure(candles),
                metadata=metadata[1], previous_day=previous, analysis=analysis)


@app.get("/api/structural-analysis/{symbol}")
async def structural_analysis(symbol: str, strength: int = Query(3, ge=1, le=12),
                              settings: ChannelSettings = Depends(structural_settings)):
    service = scanner()
    if symbol not in {*service.watchlist.symbols, GOLD_CONTRACT}:
        raise HTTPException(404, "Unknown structural analysis instrument")
    try:
        now = await service.exchange.time()
    except (ValueError, httpx.HTTPError) as error:
        raise HTTPException(502, "Exchange clock unavailable") from error

    async def frame(interval):
        width = INTERVALS[interval]
        try:
            rows, result = await app.state.structure_service.snapshot(symbol, interval, now, strength, settings)
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            return dict(interval=interval, error="Exchange candle history unavailable")
        result["strategy_comparison"] = structural_strategy_comparison(symbol, interval, now, result["scenarios"])
        return dict(interval=interval, **result, stale=not rows or now - rows[-1].end >= 2 * width)

    frames = await asyncio.gather(*(frame(interval) for interval in STRUCTURAL_INTERVALS))
    higher = [item for item in frames if item["interval"] in ("1h", "4h", "1d") and not item.get("stale", True)]
    lower = [item for item in frames if item["interval"] in ("1m", "5m", "15m", "30m") and not item.get("stale", True)]
    high_votes = sum(item.get("trend", 0) for item in higher)
    low_votes = sum(item.get("trend", 0) for item in lower)
    direction = lambda value: "bullish" if value > 0 else "bearish" if value < 0 else "balanced"
    if not higher or not lower:
        agreement = "Insufficient fresh multi-timeframe coverage"
    elif high_votes * low_votes < 0:
        agreement = "Lower timeframes oppose higher-timeframe bias; countertrend correction is possible"
    elif high_votes * low_votes > 0:
        agreement = "Lower and higher timeframe groups show directional agreement"
    else:
        agreement = "At least one timeframe group is neutral"
    return dict(symbol=symbol, exchange_time=now, frames=frames,
                context=dict(higher=direction(high_votes), lower=direction(low_votes), explanation=agreement))


@app.get("/api/structural-scenarios/{symbol}/{interval}")
async def structural_scenario_history(symbol: str, interval: str):
    if symbol not in {*scanner().watchlist.symbols, GOLD_CONTRACT} or interval not in INTERVALS:
        raise HTTPException(404, "Unknown structural analysis instrument or timeframe")
    return app.state.structure_service.journal.snapshot(symbol, interval, history=True)


@app.get("/api/structural-scenarios/{symbol}/{interval}/replay")
async def structural_scenario_replay(request: Request, symbol: str, interval: str,
                                     bars: int = Query(96, ge=24, le=120),
                                     strength: int = Query(3, ge=1, le=12),
                                     settings: ChannelSettings = Depends(structural_settings)):
    service = scanner()
    if symbol not in {*service.watchlist.symbols, GOLD_CONTRACT} or interval not in INTERVALS:
        raise HTTPException(404, "Unknown structural analysis instrument or timeframe")
    if experiment_slot.locked():
        raise HTTPException(429, "A research task is already running")
    async with experiment_slot:
        try:
            now = await service.exchange.time()
            history = await structural_history(service, symbol, interval, now,
                                               max(settings.major_lookback, settings.minor_lookback) + bars)
            return await run_cancellable(request, replay_scenarios, symbol, interval, history, strength, settings, bars)
        except (ValueError, KeyError, TypeError, httpx.HTTPError) as error:
            raise HTTPException(422, f"Structural replay unavailable: {type(error).__name__}") from error


@app.get("/api/market-history/{symbol}/{interval}")
async def market_history(symbol: str, interval: str, before: int | None = Query(None, gt=0)):
    if interval not in MARKET_INTERVALS or not re.fullmatch(r"[A-Z0-9]{1,32}-USDT", symbol):
        raise HTTPException(422, "Invalid contract or interval")
    exchange = scanner().exchange
    try:
        now = await exchange.time()
        cutoff = min(now, before) if before else now
        native, width, origin = market_interval(interval)
        cutoff = bucket_start(cutoff, width, origin)
        rows = await exchange.candles(symbol, native, limit=360, endTime=cutoff-1)
    except (ValueError, httpx.HTTPError) as error:
        raise HTTPException(502, "Market history unavailable") from error
    return [asdict(row) for row in aggregate(rows, width, cutoff, origin=origin)]


@app.get("/api/watchlist-stream")
async def watchlist_stream():
    return market_events(app.state.market_data.tickers(tuple(scanner().watchlist.symbols)))


@app.get("/api/market-stream/{symbol}/{interval}")
async def market_stream(symbol: str, interval: str):
    if interval not in MARKET_INTERVALS or not re.fullmatch(r"[A-Z0-9]{1,32}-USDT", symbol):
        raise HTTPException(422, "Invalid contract or interval")
    return market_events(app.state.market_data.stream(symbol, interval))


def market_events(source):
    hub = app.state.market_data
    if hub.clients >= 16:
        raise HTTPException(429, "Too many market streams")
    hub.clients += 1

    async def events():
        try:
            async with aclosing(source) as stream:
                async for event in stream:
                    yield event
        finally:
            hub.clients -= 1

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@app.get("/api/chart/{symbol}/{interval}")
async def chart(symbol: str, interval: str):
    s = scanner()
    result = s.data.get((symbol, interval))
    if result is None:
        raise HTTPException(404, "No chart data")
    preview = s.previews.get((symbol, interval))
    return {**result, "preview": preview, "rejection": s.rejections.get((symbol, interval))}


@app.get("/api/backtest/{symbol}/{interval}")
async def backtest(symbol: str, interval: str, out_of_sample: bool = True,
                   start_at: int | None = Query(None, ge=0), end_at: int | None = Query(None, ge=0),
                   equity: float = Query(1000, gt=0, le=1e12), fee_bps: float = Query(5, ge=0, le=100),
                   slippage_bps: float = Query(2, ge=0, le=100), include_funding: bool = True,
                   spread_bps: float = Query(0, ge=0, le=100),
                   indicator: str | None = None, test_liquidity: bool = False,
                   liquidity_threshold: float = Query(.55, ge=.5, le=1), optimize: bool = False):
    if interval not in INTERVALS or not symbol.endswith("-USDT"):
        raise HTTPException(422, "Invalid contract or interval")
    s = scanner()
    if (start_at is None) != (end_at is None) or (start_at is not None and end_at <= start_at):
        raise HTTPException(422, "Select a start and end date in chronological order")
    if indicator not in (None, "Binocular"):
        raise HTTPException(422, "Unknown strategy")
    try:
        candles, now = await s.history(symbol, interval, start=start_at, end=end_at)
        daily = await s.daily(symbol, now)
        funding = []
        funding_available = True
        if candles and include_funding:
            try:
                funding = await s.exchange.funding(symbol, candles[0].start, candles[-1].end)
            except (ValueError, httpx.HTTPError, KeyError):
                funding_available = False
        evaluation = [bar for bar in candles if start_at is None or bar.start >= start_at]
        if not evaluation:
            raise HTTPException(422, "No completed candles in the selected range")
        start = evaluation[int(len(evaluation) * .7)].start if out_of_sample else evaluation[0].start
        config = replace(s.config, indicator=indicator) if indicator else s.config
        assumptions = dict(daily=daily, funding=funding, equity=equity, fee_bps=fee_bps,
                           slippage_bps=slippage_bps + spread_bps / 2)
        result, folds = await asyncio.to_thread(
            lambda: (compare(candles, config, start=start, **assumptions),
                     walk_forward(candles, config, evaluation_start=evaluation[0].start, **assumptions)))
        study = None
        if test_liquidity:
            shares = app.state.liquidity.replay_shares(symbol, (bar.end for bar in evaluation if bar.start >= start))
            study = await asyncio.to_thread(compare_liquidity, candles, config, shares, result,
                                           threshold=liquidity_threshold, start=start, **assumptions)
        optimization = await asyncio.to_thread(optimize_profile, candles, config,
                                               evaluation_start=evaluation[0].start, **assumptions) if optimize else None
        app.state.notifier.publish(Notice.BACKTEST, f"PAPER RESEARCH · {symbol} {interval} backtest completed",
                                   f"backtest:{symbol}:{interval}:{start_at}:{end_at}:{out_of_sample}", scope=BINOCULAR)
        return {**result, "funding_available": funding_available, "walk_forward": folds,
                "indicator": config.indicator, "liquidity_study": study, "optimization": optimization}
    except (ValueError, httpx.HTTPError) as error:
        raise HTTPException(502, str(error)) from error


@app.put("/api/risk")
async def risk(settings: Risk):
    s = scanner()
    if settings.leverage > settings.max_leverage:
        raise HTTPException(422, "Selected leverage exceeds the leverage limit")
    if settings.entry_policy != s.paper.risk.entry_policy:
        with s.database:
            s.database.execute("DELETE FROM paper_entry_pending")
    s.save("risk", json.dumps(asdict(settings)))
    s.paper.risk = settings
    return await state()


@app.post("/api/futures-margin/context/{symbol}")
async def futures_margin_context(symbol: str):
    from decimal import InvalidOperation

    from .futures_margin import read_margin_context

    s = scanner()
    try:
        contracts = await s.exchange.contracts()
        if not symbol.endswith("-USDT") or not any(row["symbol"] == symbol for row in contracts):
            raise HTTPException(404, "BingX did not list this USDT futures contract.")
        reader = AccountReader(s.exchange.client, s.exchange.time, await keychain_credentials())
        return await read_margin_context(reader, symbol, contracts)
    except KeychainCredentialError as error:
        raise HTTPException(409, str(error)) from None
    except TimeoutError:
        raise HTTPException(504, "macOS Keychain did not respond.") from None
    except (ValueError, OSError, KeyError, TypeError, InvalidOperation, httpx.HTTPError):
        raise HTTPException(502, "BingX account data is unavailable or the account is outside single-asset USDT mode.") from None


@app.post("/api/account/read")
async def account_read(positions_only: bool = False):
    s = scanner()
    try:
        credentials = await keychain_credentials()
        reader = AccountReader(s.exchange.client, s.exchange.time, credentials)
        if positions_only:
            return {"positions": await reader.positions()}
        return await reader.snapshot()
    except KeychainCredentialError as error:
        raise HTTPException(409, str(error)) from None
    except TimeoutError:
        raise HTTPException(504, "macOS Keychain did not respond. Check for an access prompt.") from None
    except (ValueError, OSError, KeyError, TypeError, httpx.HTTPError):
        raise HTTPException(502, "BingX rejected the account read or could not be reached. "
                            "Check API key permissions, key status and IP restrictions.") from None


@app.get("/api/chart/{symbol}/{interval}/preview")
async def chart_preview(symbol: str, interval: str):
    s = scanner()
    return {"preview": s.previews.get((symbol, interval))}


def market_diagnostics(socket, hub):
    now = int(time() * 1000)
    lags = [max(0, feed.received_at - feed.stamp) for feed in hub.feeds.values()
            if feed.stamp and getattr(feed, "received_at", None) and now - feed.received_at < 15_000] if hub else []
    return dict(streams=hub.clients if hub else 0, instruments=len(hub.symbols) if hub else 0,
                packets=getattr(socket, "received", 0), malformed_dispatches=getattr(socket, "malformed", 0),
                dispatch_ms=round(getattr(socket, "dispatch_ms", 0.), 3),
                largest_recent_candle_lag_ms=max(lags, default=None))


@app.get("/api/diagnostics")
async def diagnostics():
    s = scanner()
    liquidity = app.state.liquidity
    return dict(scanner=s.status, candle_streams=len(s.watchlist.subscriptions()),
                market_metrics=market_diagnostics(s.market_socket, getattr(app.state, "market_data", None)),
                active_chart_windows=len(s.data), sockets=int(bool(s.market_socket and s.market_socket.connected)),
                recorded_contracts=liquidity.settings["symbols"], retention_hours=liquidity.settings["retention_hours"])


@app.post("/api/risk/quote")
async def risk_quote(quote: RiskQuote):
    try:
        return quote.calculate()
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


@app.get("/api/strategy/defaults")
async def strategy_defaults():
    return asdict(Config())
