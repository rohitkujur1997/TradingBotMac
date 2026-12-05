import asyncio
from collections import OrderedDict
import gzip
import json
import logging
from random import uniform
from time import monotonic
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .domain import Candle

REST = "https://open-api.bingx.com"
WS = "wss://open-api-swap.bingx.com/swap-market"
GOLD_CONTRACT = "NCCOGOLD2USD-USDT"
NATIVE = {name: minutes * 60_000 for name, minutes in
          {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60,
           "2h": 120, "4h": 240, "6h": 360, "8h": 480, "12h": 720, "1d": 1440}.items()}
INTERVALS = {**NATIVE, "10m": 600_000, "45m": 2_700_000}
log = logging.getLogger(__name__)


def native_interval(interval):
    duration = INTERVALS[interval]
    return max((name for name, width in NATIVE.items() if duration % width == 0),
               key=NATIVE.get)


class BingXRateLimited(ValueError):
    pass


class PublicBingX:
    def __init__(self, client):
        self.client = client
        self.locks = {}
        self.next_request = {}
        self.cache = OrderedDict()
        self.requests = self.cache_hits = 0

    async def get(self, path, *, normalize_candles=False, **params):
        ttl = (1 if path.endswith("/server/time") else 300 if path.endswith("/contracts")
               else 2 if path.endswith("/klines") else 45 if path.endswith("/premiumIndex") else 0)
        key = path, normalize_candles, tuple(sorted(params.items()))
        lock = self.locks.setdefault(path, asyncio.Lock())
        async with lock:
            cached = self.cache.get(key) if ttl else None
            if cached and cached[0] > monotonic():
                self.cache.move_to_end(key)
                self.cache_hits += 1
                return cached[1]
            await asyncio.sleep(max(0, self.next_request.get(path, 0) - monotonic()))
            self.next_request[path] = monotonic() + 1.05
            self.requests += 1
            response = await self.client.get(REST + path, params=params)
            if response.status_code == 429:
                self.next_request[path] = monotonic() + 3
            response.raise_for_status()
            payload = response.json()
            if str(payload["code"]) == "100410":
                self.next_request[path] = monotonic() + 3
                raise BingXRateLimited("BingX error 100410")
            if str(payload["code"]) != "0":
                raise ValueError(f"BingX error {payload['code']}")
            data = payload["data"]
            if normalize_candles:
                width = NATIVE[params["interval"]]
                data = tuple(Candle(int(row["time"]), width,
                                    *(float(row[field]) for field in ("open", "high", "low", "close", "volume")))
                             for row in data)
            if ttl:
                self.cache[key] = (monotonic() + ttl, data)
                self.cache.move_to_end(key)
                if len(self.cache) > 32:
                    self.cache.popitem(last=False)
            return data

    async def entry_quote(self, symbol):
        from .entry import Quote

        row = await self.get("/openApi/swap/v2/quote/bookTicker", symbol=symbol)
        if isinstance(row, dict) and "book_ticker" in row:
            row = row["book_ticker"]
        if isinstance(row, list):
            row = next((item for item in row if item.get("symbol") == symbol), None)
        if not row or row.get("symbol") != symbol:
            raise ValueError("BingX did not return the requested contract quote")
        def field(camel, snake):
            return row[camel] if camel in row else row[snake]

        return Quote(float(field("bidPrice", "bid_price")), float(field("askPrice", "ask_price")),
                     int(row["time"]), float(field("bidQty", "bid_qty")), float(field("askQty", "ask_qty")))

    async def contracts(self):
        return await self.get("/openApi/swap/v2/quote/contracts")

    async def time(self):
        return int((await self.get("/openApi/swap/v2/server/time"))["serverTime"])

    async def candles(self, symbol, interval, limit=480, **bounds):
        version = "v2" if symbol == GOLD_CONTRACT else "v3"
        for attempt in range(3):
            try:
                rows = await self.get(f"/openApi/swap/{version}/quote/klines", symbol=symbol,
                                      interval=interval, limit=limit, normalize_candles=True, **bounds)
                break
            except BingXRateLimited:
                if attempt == 2:
                    raise
            except httpx.HTTPStatusError as error:
                if attempt == 2 or error.response.status_code != 429:
                    raise
        return list(rows)


    async def funding(self, symbol, start, end):
        rows = await self.get("/openApi/swap/v2/quote/fundingRate", symbol=symbol,
                              startTime=start, endTime=end, limit=1000)
        by_time = {int(row["fundingTime"]): (float(row["markPrice"]), float(row["fundingRate"]))
                   for row in rows}
        return [(stamp, *by_time[stamp]) for stamp in sorted(by_time) if start <= stamp <= end]


async def gold_contract(exchange, symbol):
    """Resolve the Gold display symbol against BingX's public listing."""
    rows = {row["symbol"]: row for row in await exchange.contracts()}
    if symbol in rows:
        return symbol
    if symbol == "XAU-USDT":
        if rows.get(GOLD_CONTRACT, {}).get("displayName") == "GOLD(XAU)-USDT":
            return GOLD_CONTRACT
    raise ValueError(f"BingX did not list {symbol} as a USDT-M contract")


async def notifications(streams, *, socket_connect=connect, delay=asyncio.sleep,
                        ssl_context=None, on_disconnect=None):
    """Candle updates wake REST reconciliation. Ping and server timestamps are exchange-owned."""
    backoff = 1
    while True:
        try:
            async with socket_connect(WS, open_timeout=10, ssl=ssl_context) as socket:
                for symbol, interval in streams:
                    await socket.send(json.dumps(dict(id=str(uuid4()), reqType="sub",
                                                      dataType=f"{symbol}@kline_{interval}")))
                yield None
                while True:
                    frame = await asyncio.wait_for(socket.recv(), timeout=45)
                    if isinstance(frame, bytes):
                        frame = gzip.decompress(frame).decode() if frame.startswith(b"\x1f\x8b") else frame.decode()
                    backoff = 1
                    if frame == "Ping":
                        await socket.send("Pong")
                        continue
                    packet = json.loads(frame)
                    if str(packet.get("code", 0)) != "0":
                        raise ValueError(f"Subscription error {packet['code']}")
                    channel = packet.get("dataType", "")
                    if "@kline_" in channel and packet.get("data"):
                        yield market_candle(packet)
        except (OSError, TimeoutError, ValueError, KeyError, TypeError, EOFError,
                IndexError, WebSocketException) as error:
            log.warning("BingX WebSocket reconnecting: %s", error)
            if on_disconnect:
                on_disconnect(f"BingX WebSocket: {error}")
        await delay(backoff)
        backoff = min(backoff * 2, 30)


class MarketSocket:
    """One transport for public candle and liquidity listeners."""

    def __init__(self, ssl_context):
        self.ssl_context = ssl_context
        self.clients = {}
        self.connections = 0
        self.received = self.malformed = 0
        self.dispatch_ms = 0.
        self.changed = asyncio.Event()
        self.connected = False
        self.task = None

    def attach(self, owner, channels, on_packet, on_status):
        self.clients[owner] = (set(channels), on_packet, on_status)
        self.changed.set()
        if self.connected:
            on_status(True)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run())

    def detach(self, owner):
        self.clients.pop(owner, None)
        self.changed.set()

    def status(self, connected):
        self.connected = connected
        for _, _, callback in tuple(self.clients.values()):
            callback(connected)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def run(self):
        backoff = 1
        while self.clients:
            try:
                async with connect(WS, open_timeout=10, ssl=self.ssl_context) as socket:
                    self.connections += 1
                    subscribed = set()
                    self.status(True)
                    while self.clients:
                        self.changed.clear()
                        wanted = set().union(*(client[0] for client in self.clients.values()))
                        for action, channels in (("unsub", subscribed - wanted), ("sub", wanted - subscribed)):
                            for channel in sorted(channels):
                                await socket.send(json.dumps(dict(id=str(uuid4()), reqType=action,
                                                                  dataType=channel)))
                        subscribed = wanted
                        reader = asyncio.create_task(socket.recv())
                        changed = asyncio.create_task(self.changed.wait())
                        try:
                            done, _ = await asyncio.wait((reader, changed), timeout=35,
                                                         return_when=asyncio.FIRST_COMPLETED)
                            if not done:
                                raise TimeoutError
                            if reader not in done:
                                continue
                            raw = reader.result()
                        finally:
                            for task in (reader, changed):
                                if not task.done():
                                    task.cancel()
                            await asyncio.gather(reader, changed, return_exceptions=True)
                        if isinstance(raw, bytes):
                            raw = gzip.decompress(raw).decode() if raw.startswith(b"\x1f\x8b") else raw.decode()
                        backoff = 1
                        if raw == "Ping":
                            await socket.send("Pong")
                            continue
                        packet = json.loads(raw)
                        channel = packet.get("dataType", "")
                        if str(packet.get("code", 0)) != "0":
                            raise ValueError(f"BingX subscription declined ({packet['code']})")
                        if not channel or not packet.get("data"):
                            continue
                        received_at = monotonic()
                        self.received += 1
                        for channels, callback, _ in tuple(self.clients.values()):
                            if channel in channels:
                                try:
                                    callback(packet)
                                except (ValueError, TypeError, KeyError, IndexError):
                                    self.malformed += 1
                                    log.warning("Ignoring malformed market update on %s", channel)
                        self.dispatch_ms += .05 * ((monotonic() - received_at) * 1000 - self.dispatch_ms)
            except (OSError, ValueError, TimeoutError, WebSocketException):
                self.status(False)
                if self.clients:
                    await asyncio.sleep(min(30, backoff + uniform(0, .5)))
                    backoff = min(30, backoff * 2)
            finally:
                if self.connected:
                    self.status(False)


def market_candle(packet):
    if "_normalized_candle" in packet:
        return packet["_normalized_candle"]
    symbol, interval = packet["dataType"].split("@kline_", 1)
    payload = packet["data"]
    data = payload[-1] if isinstance(payload, list) else payload
    row = data.get("K", data)
    start = int(row["t"] if "t" in row else row["T"])
    candle = Candle(start, NATIVE[interval],
                    *(float(row[key]) for key in ("o", "h", "l", "c", "v")))
    result = symbol, interval, candle
    packet["_normalized_candle"] = result
    return result
