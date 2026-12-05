"""Read-only forming candles on the shared public market socket."""
import asyncio
from collections import deque
from dataclasses import asdict
import json
from math import isfinite
from time import time

import httpx

from .bingx import INTERVALS, market_candle, native_interval
from .domain import Candle
from .liquidity import levels

STALE_MS = 15_000


class MarketFeed:
    def __init__(self, exchange, symbol, interval):
        self.exchange = exchange
        self.symbol = symbol
        self.native = native_interval(interval)
        self.width = INTERVALS[interval]
        self.parts = {}
        self.bucket = None
        self.stamp = None
        self.connected = False
        self.listeners = set()
        self.recovery = None

    def notify(self):
        for listener in self.listeners:
            listener.set()

    def status(self, connected):
        self.connected = connected
        self.bucket, self.parts, self.stamp, self.received_at = None, {}, None, None
        if self.recovery:
            self.recovery.cancel()
        self.recovery = asyncio.create_task(self.seed()) if connected and self.width != INTERVALS[self.native] else None
        self.notify()

    async def seed(self):
        try:
            stamp = await self.exchange.time()
            start = stamp // self.width * self.width
            rows = await self.exchange.candles(self.symbol, self.native, limit=16, startTime=start, endTime=stamp)
        except (ValueError, KeyError, httpx.HTTPError):
            return
        if self.bucket is None or self.bucket < start:
            self.bucket, self.parts = start, {}
        if self.bucket == start:
            for row in rows:
                if start <= row.start and row.end <= stamp:
                    self.parts.setdefault(row.start, row)
            self.notify()

    def packet(self, packet):
        _, _, row = market_candle(packet)
        payload = packet["data"]
        payload = payload[-1] if isinstance(payload, list) else payload
        stamp = int(payload.get("E") or packet.get("ts") or 0)
        latest = max(self.parts, default=-1)
        if row.start < latest or (stamp and self.stamp and stamp < self.stamp):
            return
        previous = self.parts.get(row.start)
        if previous and (row.volume < previous.volume or row.high < previous.high or row.low > previous.low):
            return
        bucket = row.start // self.width * self.width
        if self.bucket is not None and bucket < self.bucket:
            return
        if bucket != self.bucket:
            self.bucket, self.parts = bucket, {}
            if row.start > bucket and (self.recovery is None or self.recovery.done()):
                self.recovery = asyncio.create_task(self.seed())
        if previous == row and (not stamp or stamp == self.stamp):
            return
        self.parts[row.start] = row
        if stamp:
            self.stamp = stamp
        self.received_at = int(time() * 1000)
        self.notify()

    def snapshot(self):
        rows = sorted(self.parts.values(), key=lambda row: row.start)
        preview = None
        received = getattr(self, "received_at", None)
        now = int(time() * 1000)
        stale = not self.connected or received is None or now - (self.stamp or received) > STALE_MS
        if rows and rows[0].start == self.bucket and all(a.end == b.start for a, b in zip(rows, rows[1:])):
            preview = asdict(Candle(self.bucket, self.width, rows[0].open, max(row.high for row in rows),
                                    min(row.low for row in rows), rows[-1].close, sum(row.volume for row in rows)))
        return dict(preview=preview, price=rows[-1].close if received and rows else None,
                    connected=self.connected, stale=stale, updated_at=self.stamp or received)


class SymbolMarket:
    """Latest authoritative depth snapshot and bounded recent market activity."""

    def __init__(self):
        self.feeds = set()
        self.book = None
        self.mark = self.ticker = self.funding = self.funding_task = None
        self.trades = deque(maxlen=40)
        self.trade_ids = deque(maxlen=256)

    def status(self, connected):
        self.book = self.mark = self.ticker = None
        self.trades.clear()
        self.trade_ids.clear()
        for feed in self.feeds:
            feed.notify()

    def packet(self, packet):
        channel, data = packet["dataType"], packet["data"]
        now = int(time() * 1000)
        stamp = int(packet.get("ts") or (data.get("E") if isinstance(data, dict) else None) or now)
        if channel.endswith("@depth50@500ms"):
            if self.book and stamp <= self.book["time"]:
                return
            bids = sorted(levels(data["bids"]), reverse=True)[:12]
            asks = sorted(levels(data["asks"]))[:12]
            if not bids or not asks or bids[0][0] > asks[0][0]:
                return
            self.book = dict(time=stamp, bids=bids, asks=asks)
        elif channel.endswith("@markPrice"):
            price = float(data["p"])
            if not isfinite(price) or price <= 0 or (self.mark and stamp < self.mark["time"]):
                return
            self.mark = dict(price=price, time=stamp)
        elif channel.endswith("@ticker"):
            price, change, volume = (float(data[key]) for key in ("c", "P", "q"))
            if not all(map(isfinite, (price, change, volume))) or price <= 0 or volume < 0:
                return
            if self.ticker and stamp < self.ticker["time"]:
                return
            self.ticker = dict(price=price, change=change, volume=volume, time=stamp)
        else:
            for trade in data:
                parsed = levels([(trade["p"], trade["q"])])
                if not parsed:
                    continue
                trade_time = int(trade["T"])
                identity = trade.get("t", trade.get("id"))
                if identity is not None and identity in self.trade_ids:
                    continue
                if identity is not None:
                    self.trade_ids.append(identity)
                price, quantity = parsed[0]
                self.trades.append(dict(time=trade_time, price=price, quantity=quantity))
        for feed in self.feeds:
            feed.notify()

    async def refresh_funding(self, exchange, symbol):
        while True:
            try:
                data = await exchange.get("/openApi/swap/v2/quote/premiumIndex", symbol=symbol)
                rate, next_time = float(data["lastFundingRate"]), int(data["nextFundingTime"])
                if data["symbol"] == symbol and isfinite(rate) and next_time > 0:
                    self.funding = dict(rate=rate, next_time=next_time, time=int(time() * 1000))
                    for feed in self.feeds:
                        feed.notify()
            except (ValueError, KeyError, TypeError, httpx.HTTPError):
                pass
            await asyncio.sleep(60)

    def snapshot(self):
        now = int(time() * 1000)
        book = self.book if self.book and abs(now - self.book["time"]) <= STALE_MS else None
        mark = self.mark if self.mark and abs(now - self.mark["time"]) <= STALE_MS else None
        ticker = self.ticker if self.ticker and abs(now - self.ticker["time"]) <= STALE_MS else None
        funding = self.funding if self.funding and now - self.funding["time"] < 120_000 else None
        return dict(book=book, mark=mark, ticker=ticker, funding=funding,
                    trades=sorted(self.trades, key=lambda trade: trade["time"], reverse=True)[:20],
                    quote=dict(bid=book["bids"][0][0], ask=book["asks"][0][0], time=book["time"]) if book else None)


class MarketDataHub:
    def __init__(self, socket, exchange):
        self.socket = socket
        self.exchange = exchange
        self.feeds = {}
        self.symbols = {}
        self.clients = 0

    async def stream(self, symbol, interval):
        key = symbol, interval
        feed = self.feeds.get(key)
        if feed is None:
            feed = self.feeds[key] = MarketFeed(self.exchange, symbol, interval)
            market = self.symbols.get(symbol)
            if market is None:
                market = self.symbols[symbol] = SymbolMarket()
                self.socket.attach(market, [f"{symbol}@{channel}" for channel in
                                           ("depth50@500ms", "trade", "markPrice", "ticker")],
                                   market.packet, market.status)
                if self.exchange is not None:
                    market.funding_task = asyncio.create_task(market.refresh_funding(self.exchange, symbol))
            market.feeds.add(feed)
            self.socket.attach(feed, [f"{symbol}@kline_{feed.native}"], feed.packet, feed.status)
        market = self.symbols[symbol]
        listener = asyncio.Event()
        feed.listeners.add(listener)
        try:
            while True:
                listener.clear()
                yield "data: " + json.dumps({**feed.snapshot(), **market.snapshot()}) + "\n\n"
                try:
                    await asyncio.wait_for(listener.wait(), timeout=2)
                except TimeoutError:
                    pass
                await asyncio.sleep(.1)
        finally:
            feed.listeners.remove(listener)
            if not feed.listeners:
                self.socket.detach(feed)
                if feed.recovery:
                    feed.recovery.cancel()
                self.feeds.pop(key)
                market.feeds.remove(feed)
                if not market.feeds:
                    self.socket.detach(market)
                    self.symbols.pop(symbol)
                    if market.funding_task:
                        market.funding_task.cancel()
                        await asyncio.gather(market.funding_task, return_exceptions=True)
