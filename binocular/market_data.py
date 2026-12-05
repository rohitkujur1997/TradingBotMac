"""Read-only forming candles on the shared public market socket."""
import asyncio
from collections import deque
from dataclasses import asdict
import json
from math import isfinite
from time import time

import httpx

from .bingx import INTERVALS, market_candle, native_interval
from .domain import Candle, bucket_start
from .liquidity import levels

STALE_MS = 15_000
DAY_MS = 86_400_000
MARKET_INTERVALS = {**INTERVALS, "1w": 7 * DAY_MS}


def market_interval(interval):
    # The epoch began on a Thursday. Four days later is Monday 00:00 UTC.
    return ("1d", MARKET_INTERVALS[interval], 4 * DAY_MS) if interval == "1w" else (
        native_interval(interval), MARKET_INTERVALS[interval], 0)



class MarketFeed:
    def __init__(self, exchange, symbol, interval):
        self.exchange = exchange
        self.symbol = symbol
        self.native, self.width, self.origin = market_interval(interval)
        self.parts = {}
        self.bucket = None
        self.stamp = self.received_at = None
        self.connected = False
        self.listeners = set()
        self.recovery = None
        self.trade_prices = deque(maxlen=2048)

    def notify(self):
        for listener in self.listeners:
            listener.set()

    def status(self, connected):
        self.connected = connected
        self.trade_prices.clear()
        self.bucket, self.parts, self.stamp, self.received_at = None, {}, None, None
        if self.recovery:
            self.recovery.cancel()
        self.recovery = asyncio.create_task(self.seed()) if connected and self.exchange is not None else None
        self.notify()

    async def seed(self):
        try:
            stamp = await self.exchange.time()
            start = bucket_start(stamp, self.width, self.origin)
            rows = await self.exchange.candles(self.symbol, self.native, limit=16, startTime=start, endTime=stamp)
        except (ValueError, KeyError, httpx.HTTPError):
            return
        if self.bucket is None or self.bucket < start:
            self.bucket, self.parts = start, {}
            self.stamp = self.received_at = None
        if self.bucket == start:
            active = False
            for row in rows:
                if start <= row.start <= stamp < start + self.width:
                    if row.start not in self.parts:
                        self.parts[row.start] = row
                        active |= stamp < row.end
            if active and self.stamp is None and self.received_at is None:
                # Trades can update a REST-seeded candle before its first socket kline.
                self.stamp = stamp
                self.received_at = int(time() * 1000)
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
        bucket = bucket_start(row.start, self.width, self.origin)
        if self.bucket is not None and bucket < self.bucket:
            return
        if bucket != self.bucket:
            self.bucket, self.parts = bucket, {}
            if self.exchange is not None and row.start > bucket and (self.recovery is None or self.recovery.done()):
                self.recovery = asyncio.create_task(self.seed())
        if previous == row and stamp and stamp == self.stamp:
            return
        self.parts[row.start] = row
        if stamp:
            self.stamp = stamp
            while self.trade_prices and self.trade_prices[0][0] <= stamp:
                self.trade_prices.popleft()
        self.received_at = int(time() * 1000)
        self.notify()

    def trade(self, stamp, price, received_at):
        if abs(received_at - stamp) > STALE_MS:
            return
        self.trade_prices.append((stamp, price))
        bucket = bucket_start(stamp, self.width, self.origin)
        if (self.connected and self.exchange is not None and (self.bucket is None or bucket > self.bucket)
                and (self.recovery is None or self.recovery.done())):
            self.recovery = asyncio.create_task(self.seed())

    def snapshot(self):
        rows = sorted(self.parts.values(), key=lambda row: row.start)
        preview = None
        received = getattr(self, "received_at", None)
        now = int(time() * 1000)
        updated_at = self.stamp or received
        price = rows[-1].close if received and rows else None
        if rows and rows[0].start == self.bucket and all(a.end == b.start for a, b in zip(rows, rows[1:])):
            row = Candle(self.bucket, self.width, rows[0].open, max(part.high for part in rows),
                         min(part.low for part in rows), rows[-1].close, sum(part.volume for part in rows))
            # Klines own cumulative volume. Trade and kline packets do not share a sequence
            # watermark that proves which quantities are already included in the kline.
            watermark = self.stamp or received or 0
            trades = [(stamp, price) for stamp, price in self.trade_prices
                      if max(watermark + 1, row.start) <= stamp < row.end]
            if trades:
                _, (updated_at, price) = max(enumerate(trades), key=lambda item: (item[1][0], item[0]))
                prices = [trade_price for _, trade_price in trades]
                row = Candle(row.start, row.interval, row.open, max(row.high, max(prices)),
                             min(row.low, min(prices)), price, row.volume)
            preview = asdict(row)
        stale = (not self.connected or updated_at is None or now - updated_at > STALE_MS
                 or (preview is not None and now >= preview["start"] + preview["interval"]))
        return dict(preview=preview, price=price, connected=self.connected, stale=stale, updated_at=updated_at)


def ticker_snapshot(packet, now):
    data = packet["data"]
    stamp = int(packet.get("ts") or data.get("E") or now)
    price, change = (float(data[key]) for key in ("c", "P"))
    if not all(map(isfinite, (price, change))) or price <= 0:
        return None
    ticker = dict(price=price, change=change, time=stamp)
    for source, name in (("h", "high"), ("l", "low"), ("v", "base_volume"), ("q", "volume")):
        try:
            value = float(data[source])
        except (KeyError, TypeError, ValueError):
            continue
        if isfinite(value) and value >= 0:
            ticker[name] = value
    return ticker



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
        stamp = int(packet.get("ts") or (data.get("E") or data.get("T") if isinstance(data, dict) else None) or now)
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
            ticker = ticker_snapshot(packet, now)
            if ticker and (self.ticker is None or ticker["time"] >= self.ticker["time"]):
                self.ticker = ticker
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
                for feed in self.feeds:
                    feed.trade(trade_time, price, now)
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
                    trades=sorted((trade for trade in self.trades if abs(now - trade["time"]) <= STALE_MS),
                                  key=lambda trade: trade["time"], reverse=True)[:20],
                    quote=dict(bid=book["bids"][0][0], ask=book["asks"][0][0], time=book["time"]) if book else None)


class MarketDataHub:
    def __init__(self, socket, exchange):
        self.socket = socket
        self.exchange = exchange
        self.feeds = {}
        self.symbols = {}
        self.clients = 0

    async def tickers(self, symbols):
        """Use the same public socket as chart streams with one SSE client per watchlist."""
        owner = object()
        values = {}

        def receive(packet):
            symbol = packet["dataType"].split("@", 1)[0]
            ticker = ticker_snapshot(packet, int(time() * 1000))
            if ticker and (symbol not in values or ticker["time"] >= values[symbol]["time"]):
                values[symbol] = ticker

        self.socket.attach(owner, [f"{symbol}@ticker" for symbol in symbols],
                           receive, lambda connected: values.clear())
        try:
            while True:
                now = int(time() * 1000)
                fresh = {symbol: ticker for symbol, ticker in values.items()
                         if abs(now - ticker["time"]) <= STALE_MS}
                yield "data: " + json.dumps(fresh) + "\n\n"
                await asyncio.sleep(1)
        finally:
            self.socket.detach(owner)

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
