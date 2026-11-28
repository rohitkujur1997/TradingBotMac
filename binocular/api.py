import asyncio
from copy import deepcopy
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, replace
from datetime import time as clock_time
import json
from time import time
import os
from pathlib import Path
from time import monotonic
from math import isfinite
import ssl

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
import httpx
import truststore
from pydantic import BaseModel, Field, field_validator

from .account import AccountReader, KeychainCredentialError, keychain_credentials
from .bingx import GOLD_CONTRACT, PublicBingX, INTERVALS, MarketSocket, gold_contract, market_candle, native_interval, notifications
from .domain import Candle, aggregate
from .gold import GoldConfig, MINUTE
from .gold_runtime import GoldRuntime, minutes
from .liquidity import LiquidityService, structure
from .notifications import Notice, NotificationPreferences, NotificationService
from .paper import Paper, Risk
from .telegram_keychain import TelegramKeychain, valid_token
from .telegram_transport import TelegramTransport
from .persistence import backend_lock, database_session
from .replay import replay_gold, compare, compare_liquidity, optimize_profile, walk_forward
from .risk_quote import RiskQuote
from .strategy import Config, DAY, Strategy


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
        self.paper = Paper(database, Risk(**json.loads(self.load("risk") or "{}")))
        self.mode = self.load("mode") or "Paper"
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
        self.notice = lambda *args, **kwargs: None
        self.needs_recovery_notice = False

    def load(self, key):
        row = self.database.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def save(self, key, value):
        with self.database:
            self.database.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    async def pause(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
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

    async def refresh(self, symbol, interval):
        key = symbol, interval
        checkpoint = self.engines.get(key)
        if checkpoint and checkpoint.previous:
            now = await self.exchange.time()
            starts = checkpoint.previous.end
            native = native_interval(interval)
            width = INTERVALS[native]
            block_end = min(now // INTERVALS[interval] * INTERVALS[interval], starts+1440*width)
            if block_end <= starts:
                return
            if block_end < now // INTERVALS[interval] * INTERVALS[interval]:
                raise ValueError(f"Unrecovered history for {symbol} {interval} exceeds the incremental window")
            rows = await self.exchange.candles(symbol, native, limit=max(1, (block_end-starts)//width),
                                               startTime=starts, endTime=block_end-1)
            candles = aggregate(rows, INTERVALS[interval], now)
            if not candles or candles[0].start != starts or candles[-1].end != block_end:
                raise ValueError(f"Waiting for completed BingX candles for {symbol} {interval}")
        else:
            candles, now = await self.history(
                symbol, interval, recent_contiguous=symbol == GOLD_CONTRACT and interval == "1d")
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
        watermark = self.watermark.get(key, now)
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
                            f"signal:{config.indicator}:{symbol}:{interval}:{event.time}:{event.state}",
                            stamp=candle.end // 1000)
        if self.mode == "Paper":
            events = {candle["start"]: candle["event"] for candle in series}
            for candle in candles:
                data = asdict(candle)
                self.paper.settle(symbol, interval, data, now)
                event = events.get(candle.start)
                if event and event["state"] == "REVERSAL":
                    self.paper.order(symbol, interval, data, event, now, contract, config)
                if (contract and event and event["state"] in ("LONG", "SHORT")
                        and candle.end > watermark):
                    reason = self.paper.order(symbol, interval, data, event, now, contract, config)
                    if reason:
                        self.notice(Notice.RISK, f"PAPER · {symbol} {interval} entry blocked · {reason}",
                                    f"risk:{symbol}:{interval}:{candle.end}", stamp=candle.end // 1000,
                                    critical=True)
        self.engines[key] = engine
        self.data[key] = dict(series=series[-600:], active=asdict(engine.active) if engine.active else None)
        self.watermark[key] = candles[-1].end

    async def run(self):
        streams = self.watchlist.subscriptions()
        last_bucket = {}
        self.status = "Connecting"
        previews = {}
        changed = asyncio.Event()
        connected = False
        session = 0
        generation = 0

        def disconnected(error):
            nonlocal connected
            if connected:
                self.notice(Notice.CONNECTION, "Scanner · BingX WebSocket connection lost", critical=True)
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
            nonlocal connected, session
            if is_connected:
                if not connected:
                    status = "restored" if session else "connected"
                    self.notice(Notice.CONNECTION, f"Scanner · BingX WebSocket {status}")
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
            while True:
                changed.clear()
                if session != generation:
                    generation = session
                    last_bucket.clear()
                for (symbol, native), preview in list(previews.items()):
                    if connected:
                        await self.process_preview(symbol, native, preview, last_bucket)
                if connected and self.data and self.status in ("Synchronizing", "REST polling"):
                    self.status = "Connected"
                elif not connected and self.data:
                    self.status = "REST polling"
                try:
                    await asyncio.wait_for(changed.wait(), timeout=15 if not connected else 45)
                except TimeoutError:
                    if not connected or not self.data:
                        await self.synchronize()
        finally:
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
            for symbol in self.watchlist.symbols:
                for interval in self.watchlist.intervals:
                    try:
                        await self.refresh(symbol, interval)
                    except (ValueError, httpx.HTTPError, KeyError, TypeError) as error:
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
                        await self.refresh(*key)
                    if self.watermark[key] >= bucket * INTERVALS[interval]:
                        last_bucket[key] = bucket
            if len(self.data) == len(self.watchlist.symbols) * len(self.watchlist.intervals):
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
                                      trust_env=False) as telegram_client):
            app.state.scanner = Scanner(PublicBingX(client), database.driver_connection, context)
            market_socket = MarketSocket(context)
            app.state.scanner.market_socket = market_socket
            app.state.liquidity = LiquidityService(context, market_socket, path.with_name(path.stem + "-depth.sqlite"),
                                                   app.state.scanner.load("liquidity_settings"))
            app.state.gold = GoldRuntime(app.state.scanner, market_socket)
            notifier = NotificationService(app.state.scanner, app.state.gold,
                                           TelegramTransport(telegram_client), TelegramKeychain())
            app.state.notifier = notifier
            app.state.scanner.notice = notifier.publish
            app.state.gold.start()
            notifier.start()
            try:
                yield
            finally:
                await notifier.close()
                await app.state.gold.close()
                await app.state.liquidity.close()
                await app.state.scanner.pause()
                await market_socket.close()


app = FastAPI(title="BinocularTradingTerminal", lifespan=lifespan)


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
    return dict(mode=s.mode, account=s.paper.account(marks), risk=asdict(s.paper.risk), status=s.status, emergency_stop=s.stop, rows=rows,
                logs=s.logs, watchlist=s.watchlist, strategy=asdict(s.config),
                intervals=list(INTERVALS), subscriptions=len(s.watchlist.subscriptions()) if s.task and not s.task.done() else 0)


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
    if s.paper.positions():
        raise HTTPException(409, "Close paper positions before changing the watchlist")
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
    if running and not s.stop:
        s.task = asyncio.create_task(s.run())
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
    if running and not s.stop:
        s.task = asyncio.create_task(s.run())
    return await state()


@app.post("/api/scanner/{action}")
async def scanner_action(action: str):
    s = scanner()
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
        s.task = asyncio.create_task(s.run())
        s.notice(Notice.SCANNER, "Binocular scanner started")
    elif action == "stop":
        s.stop = True
        s.save("stop", "true")
        await s.pause()
        await app.state.gold.close()
        app.state.gold.apply(app.state.gold.config, False)
        s.notice(Notice.SCANNER, "Binocular scanner stopped · emergency stop", critical=True)
    elif action == "reset":
        s.stop = False
        s.save("stop", "false")
        await s.pause()
    elif action == "pause":
        running = s.task is not None and not s.task.done()
        await s.pause()
        if running:
            s.notice(Notice.SCANNER, "Binocular scanner paused")
    elif action != "start":
        raise HTTPException(404, "Unknown scanner action")
    return await state()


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
    gold = app.state.gold
    if settings.enabled and scanner().stop:
        raise HTTPException(409, "Clear emergency stop before starting Gold")
    if not settings.enabled:
        await gold.close()
    gold.apply(settings.config, settings.enabled)
    gold.start()
    return gold.state()


@app.get("/api/gold/replay")
async def gold_replay(start: int, end: int, candidate_profile_start: str | None = None,
                      candidate_profile_end: str | None = None):
    gold = app.state.gold
    if start < 0 or start % MINUTE or end % MINUTE or not 0 < end - start <= 7 * DAY:
        raise HTTPException(422, "Choose UTC minute boundaries within a seven-day range")
    try:
        now = await gold.exchange.time()
        if end > now:
            raise ValueError("Replay end must be in the past")
        config = gold.config
        market = await gold_contract(gold.exchange, config.symbol)
        candles = await minutes(gold.exchange, market, start, end, now)
        try:
            funding = await gold.exchange.funding(market, start, end - 1)
            funding_status = "BingX funding records returned" if funding else "No funding records returned"
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            funding, funding_status = (), "Funding unavailable"
        baseline = replay_gold(candles, config, funding=funding, start=start, end=end)
        result = dict(baseline=baseline, market_symbol=market, funding_status=funding_status,
                      windows=[config.model_dump(mode="json")])
        if candidate_profile_start or candidate_profile_end:
            if not candidate_profile_start or not candidate_profile_end:
                raise ValueError("Supply both candidate profile times")
            candidate = GoldConfig(**{**config.model_dump(),
                                      "profile_start": clock_time.fromisoformat(candidate_profile_start),
                                      "profile_end": clock_time.fromisoformat(candidate_profile_end)})
            result["candidate"] = replay_gold(candles, candidate, funding=funding, start=start, end=end)
            result["windows"].append(candidate.model_dump(mode="json"))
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


@app.get("/api/liquidity/{symbol}/{interval}/structure")
async def liquidity_structure(symbol: str, interval: str):
    service = scanner()
    if symbol not in service.watchlist.symbols or interval not in INTERVALS:
        raise HTTPException(404, "Unknown watchlist contract or timeframe")
    cached = service.data.get((symbol, interval))
    if cached and cached["series"]:
        candles = [Candle(**{key: row[key] for key in Candle.__dataclass_fields__})
                   for row in cached["series"][-150:]]
    else:
        try:
            candles, _ = await service.history(symbol, interval)
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            raise HTTPException(502, "Could not load BingX candle history") from None
    candles = candles[-150:]
    metadata = service.liquidity_metadata.get(symbol)
    if not metadata or monotonic()-metadata[0] >= 60:
        interest, funding = await asyncio.gather(
            service.exchange.get("/openApi/swap/v2/quote/openInterest", symbol=symbol),
            service.exchange.get("/openApi/swap/v2/quote/premiumIndex", symbol=symbol),
            return_exceptions=True,
        )
        metadata = monotonic(), dict(
            open_interest=interest.get("openInterest") if isinstance(interest, dict) else None,
            funding=funding.get("lastFundingRate") if isinstance(funding, dict) else None,
        )
        service.liquidity_metadata[symbol] = metadata
    anchor = candles[-1].end if candles else 0
    previous = service.daily_ranges.get(symbol, {}).get(anchor // DAY - 1)
    return dict(candles=[asdict(bar) for bar in candles], zones=structure(candles),
                metadata=metadata[1], previous_day=previous)


@app.get("/api/chart/{symbol}/{interval}")
async def chart(symbol: str, interval: str):
    s = scanner()
    result = s.data.get((symbol, interval))
    if result is None:
        raise HTTPException(404, "No chart data")
    preview = s.previews.get((symbol, interval))
    return {**result, "preview": preview}


@app.get("/api/backtest/{symbol}/{interval}")
async def backtest(symbol: str, interval: str, out_of_sample: bool = True,
                   start_at: int | None = Query(None, ge=0), end_at: int | None = Query(None, ge=0),
                   equity: float = Query(1000, gt=0, le=1e12), fee_bps: float = Query(5, ge=0, le=100),
                   slippage_bps: float = Query(2, ge=0, le=100), include_funding: bool = True,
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
        config = s.config
        assumptions = dict(daily=daily, funding=funding, equity=equity, fee_bps=fee_bps,
                           slippage_bps=slippage_bps)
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
        return {**result, "funding_available": funding_available, "walk_forward": folds,
                "indicator": config.indicator, "liquidity_study": study, "optimization": optimization}
    except (ValueError, httpx.HTTPError) as error:
        raise HTTPException(502, str(error)) from error


@app.put("/api/risk")
async def risk(settings: Risk):
    s = scanner()
    if settings.leverage > settings.max_leverage:
        raise HTTPException(422, "Selected leverage exceeds the leverage limit")
    s.save("risk", json.dumps(asdict(settings)))
    s.paper.risk = settings
    return await state()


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


@app.get("/api/diagnostics")
async def diagnostics():
    s = scanner()
    liquidity = app.state.liquidity
    return dict(scanner=s.status, candle_streams=len(s.watchlist.subscriptions()),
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
