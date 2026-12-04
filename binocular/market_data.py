"""Read-only forming candles on the shared public market socket."""
import asyncio
from dataclasses import asdict
import json
from math import isfinite
from time import time

import httpx

from .bingx import INTERVALS, market_candle, native_interval
from .domain import Candle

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
        self.quote = None
        self.listeners = set()
        self.recovery = None

    def notify(self):
        for listener in self.listeners:
            listener.set()

    def status(self, connected):
        self.connected = connected
        self.quote = None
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
        if "@depth" in packet["dataType"]:
            book = packet["data"]
            stamp = int(packet.get("ts") or time() * 1000)
            bid = max((float(level[0]) for level in book["bids"]), default=0.)
            ask = min((float(level[0]) for level in book["asks"]), default=0.)
            if (0 < bid <= ask and isfinite(ask) and
                    (self.quote is None or stamp >= self.quote["time"])):
                self.quote = dict(bid=bid, ask=ask, time=stamp)
                self.notify()
            return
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
                    connected=self.connected, stale=stale, updated_at=self.stamp or received,
                    quote=self.quote if self.quote and now - self.quote["time"] <= STALE_MS else None)


class MarketDataHub:
    def __init__(self, socket, exchange):
        self.socket = socket
        self.exchange = exchange
        self.feeds = {}
        self.clients = 0

    async def stream(self, symbol, interval):
        key = symbol, interval
        feed = self.feeds.get(key)
        if feed is None:
            feed = self.feeds[key] = MarketFeed(self.exchange, symbol, interval)
            self.socket.attach(feed, [f"{symbol}@kline_{feed.native}", f"{symbol}@depth50@500ms"], feed.packet, feed.status)
        listener = asyncio.Event()
        feed.listeners.add(listener)
        try:
            while True:
                listener.clear()
                yield "data: " + json.dumps(feed.snapshot()) + "\n\n"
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
