"""Public BingX depth, hypothetical liquidation levels and confirmed structure."""
import asyncio
from collections import defaultdict, deque
import gzip
import json
import sqlite3
import zlib
from math import isfinite
from time import monotonic, time
from uuid import uuid4

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .bingx import WS

LEVERAGES = (10, 25, 50, 100)
MAINTENANCE = .005


def levels(rows):
    parsed = []
    for raw_price, raw_size in rows:
        price, size = float(raw_price), float(raw_size)
        if isfinite(price) and isfinite(size) and price > 0 and size > 0:
            parsed.append((price, size))
    return parsed


def structure(candles):
    """A pivot becomes visible only after three more completed candles."""
    zones = []
    for index in range(3, len(candles) - 3):
        center = candles[index]
        window = candles[index - 3:index + 4]
        for side, price, contenders in (
            ("high", center.high, [bar.high for bar in window]),
            ("low", center.low, [bar.low for bar in window]),
        ):
            best = max(contenders) if side == "high" else min(contenders)
            if price != best or 3 != max(i for i, value in enumerate(contenders) if value == best):
                continue
            confirmed = window[-1].end
            later = candles[index + 4:]
            swept = next((bar.end for bar in later if (
                bar.high > price and bar.close < price if side == "high"
                else bar.low < price and bar.close > price)), None)
            touches = 1 + sum(z["side"] == side and abs(z["price"] - price) <= price * .0008
                              for z in zones)
            zones.append(dict(price=price, side=side, confirmed=confirmed, swept=swept, touches=touches))
    return zones[-24:]


class LiquidityFeed:
    def __init__(self, symbol, ssl_context, managed=False, record=None):
        self.symbol = symbol
        self.ssl_context = ssl_context
        self.book = deque(maxlen=120)
        self.trades = deque(maxlen=4000)
        self.liquidation_history = deque(maxlen=240)
        self.mark = None
        self.updated = None
        self.last_seen = monotonic()
        self.status = "Connecting"
        self.task = None if managed else asyncio.create_task(self.run())
        self.record = record
        self.history_reader = None
        self.model = {"leverage_weights": {str(i): 1 for i in LEVERAGES}, "maintenance_pct": MAINTENANCE * 100,
                      "half_life_seconds": 60}

    @property
    def is_live(self):
        return self.status == "Live" and self.updated is not None and time() * 1000 - self.updated < 8_000

    def ingest(self, packet, now):
        channel = packet.get("dataType", "")
        data = packet.get("data")
        if str(packet.get("code", 0)) != "0":
            raise ValueError("BingX declined a liquidity subscription")
        if not data:
            return
        if channel == f"{self.symbol}@depth50@500ms":
            bids, asks = levels(data["bids"]), levels(data["asks"])
            if not bids or not asks:
                return
            stamp = int(packet.get("ts") or now)
            if self.book and stamp < self.book[-1]["time"]:
                return
            self.updated = now
            self.status = "Live"
            frame = dict(time=stamp, bids=bids, asks=asks)
            if self.book and stamp // 2000 == self.book[-1]["time"] // 2000:
                self.book[-1] = frame
            else:
                self.book.append(frame)
                if self.record:
                    self.record(self.symbol, frame)
            if not self.liquidation_history or now - self.liquidation_history[-1]["time"] >= 5000:
                mark = self.mark or (max(price for price, _ in bids) + min(price for price, _ in asks)) / 2
                estimates = self.estimated_zones(now, mark, future_tolerance=0)
                if estimates:
                    self.liquidation_history.append({"time": now, "levels": estimates})
        elif channel == f"{self.symbol}@markPrice":
            value = float(data["p"])
            if isfinite(value) and value > 0:
                self.mark = value
        elif channel == f"{self.symbol}@trade":
            for trade in data:
                values = levels([(trade["p"], trade["q"])])
                if values:
                    price, quantity = values[0]
                    self.trades.append((int(trade["T"]), price, quantity, bool(trade["m"])))

    def estimated_zones(self, now, mark, future_tolerance=5000):
        if not self.is_live or mark is None:
            return []
        step = mark * .0007
        buckets = defaultdict(float)
        weights = self.model["leverage_weights"]
        total_weight = sum(weights.values())
        maintenance = self.model["maintenance_pct"] / 100
        half_life = self.model["half_life_seconds"]
        for stamp, price, quantity, seller in self.trades:
            if not now - 180_000 <= stamp <= now + future_tolerance:
                continue
            decay = 2 ** (-max(0, now-stamp) / (1000*half_life))
            for raw_leverage, activity_weight in weights.items():
                if not activity_weight:
                    continue
                leverage = int(raw_leverage)
                if seller:
                    projected = price * (1 + 1/leverage) / (1 + maintenance)
                    side = "short"
                else:
                    projected = price * (1 - 1/leverage) / (1 - maintenance)
                    side = "long"
                if abs(projected - mark) / mark <= .12:
                    bucket = round(projected / step)
                    buckets[side, bucket] += price * quantity * decay * activity_weight / total_weight
        ranked = sorted(buckets.items(), key=lambda item: item[1], reverse=True)[:32]
        return [dict(side=side, price=bucket * step, weight=weight)
                for (side, bucket), weight in ranked]

    def snapshot(self, minutes=0, latest_only=False):
        latest = self.book[-1] if self.book else None
        midpoint = (max(x[0] for x in latest["bids"]) + min(x[0] for x in latest["asks"])) / 2 if latest else None
        mark = self.mark or midpoint
        walls = {}
        notional = {}
        if latest and self.is_live:
            for side in ("bids", "asks"):
                side_levels = latest[side]
                notional[side] = sum(price * size for price, size in side_levels)
                walls[side] = max(side_levels, key=lambda level: level[0] * level[1])
        total = sum(notional.values())
        return dict(status=self.status if self.is_live or self.status != "Live" else "Stale",
                    updated=self.updated, mark=mark,
                    book=([latest] if latest else []) if latest_only else
                    self.history_reader(self.symbol, minutes) if minutes and self.history_reader else list(self.book),
                    walls=walls,
                    bid_share=notional["bids"] / total if total else None,
                    liquidations=self.estimated_zones(int(time() * 1000), mark),
                    liquidation_history=[] if latest_only else list(self.liquidation_history),
                    model=self.model, model_version="trade-proxy/v2", observed_trades=len(self.trades))

    async def run(self):
        delay = 1
        while monotonic() - self.last_seen < 25:
            try:
                async with connect(WS, ssl=self.ssl_context, open_timeout=8) as socket:
                    self.status = "Connecting"
                    self.mark = None
                    self.trades.clear()
                    for name in ("depth50@500ms", "trade", "markPrice"):
                        await socket.send(json.dumps(dict(id=str(uuid4()), reqType="sub",
                                                          dataType=f"{self.symbol}@{name}")))
                    while monotonic() - self.last_seen < 25:
                        frame = await asyncio.wait_for(socket.recv(), timeout=8)
                        if isinstance(frame, bytes):
                            frame = gzip.decompress(frame).decode() if frame.startswith(b"\x1f\x8b") else frame.decode()
                        if frame == "Ping":
                            await socket.send("Pong")
                        else:
                            self.ingest(json.loads(frame), int(time() * 1000))
                            if self.status == "Live":
                                delay = 1
            except (OSError, TimeoutError, ValueError, TypeError, KeyError, EOFError, WebSocketException):
                self.status = "Reconnecting"
                await asyncio.sleep(delay)
                delay = min(delay * 2, 12)
        self.status = "Idle"


class LiquidityService:
    def __init__(self, ssl_context, transport=None, database_path=None, saved=None):
        self.ssl_context = ssl_context
        self.feeds = {}
        self.transport = transport
        self.settings = {"symbols": [], "retention_hours": 24, "leverage_weights": {str(i): 1 for i in LEVERAGES},
                         "maintenance_pct": MAINTENANCE*100, "half_life_seconds": 60}
        if saved:
            self.settings.update(json.loads(saved))
        self.database = sqlite3.connect(database_path or ":memory:")
        self.database.execute("""CREATE TABLE IF NOT EXISTS depth (
            symbol TEXT NOT NULL, time INTEGER NOT NULL, payload BLOB NOT NULL,
            PRIMARY KEY(symbol,time)) WITHOUT ROWID""")
        self.database.execute("CREATE INDEX IF NOT EXISTS depth_time ON depth(time)")
        self.pending = []
        self.maintenance = asyncio.create_task(self.maintain())
        self.configure(self.settings)

    def configure(self, settings):
        self.settings = settings
        for feed in self.feeds.values():
            model = {key: settings[key] for key in ("leverage_weights", "maintenance_pct", "half_life_seconds")}
            if model != feed.model:
                feed.liquidation_history.clear()
                feed.model = model
        for symbol in settings["symbols"]:
            self.watch(symbol)

    def record(self, symbol, frame):
        if symbol in self.settings["symbols"]:
            self.pending.append((symbol, frame["time"], zlib.compress(json.dumps(frame).encode())))

    def flush(self):
        cutoff = int(time() * 1000) - self.settings["retention_hours"] * 3_600_000
        with self.database:
            self.database.executemany("INSERT OR REPLACE INTO depth VALUES (?,?,?)", self.pending)
            self.database.execute("DELETE FROM depth WHERE time < ?", (cutoff,))
        self.pending.clear()

    def history(self, symbol, minutes):
        cutoff = int(time() * 1000) - minutes * 60_000
        # Use time bins to bound render and transport costs on long windows.
        width = max(2000, minutes * 60_000 // 235)
        rows = self.database.execute("""
            SELECT payload FROM depth WHERE symbol=? AND time IN (
                SELECT max(time) FROM depth WHERE symbol=? AND time>=? GROUP BY time / ?
            ) ORDER BY time
        """, (symbol, symbol, cutoff, width))
        frames = {frame["time"]: frame for frame in
                  (json.loads(zlib.decompress(payload)) for (payload,) in rows)}
        if symbol in self.feeds:
            frames.update((frame["time"], frame) for frame in self.feeds[symbol].book
                          if frame["time"] >= cutoff)
        return [frames[key] for key in sorted(frames)]

    def replay_shares(self, symbol, candle_ends):
        shares = {}
        for cutoff in candle_ends:
            row = self.database.execute(
                "SELECT payload FROM depth WHERE symbol=? AND time BETWEEN ? AND ? ORDER BY time DESC LIMIT 1",
                (symbol, cutoff-5000, cutoff),
            ).fetchone()
            if not row:
                continue
            frame = json.loads(zlib.decompress(row[0]))
            bids = sum(price * size for price, size in frame["bids"])
            asks = sum(price * size for price, size in frame["asks"])
            if bids + asks:
                shares[cutoff] = bids / (bids + asks)
        return shares

    async def maintain(self):
        while True:
            await asyncio.sleep(10)
            self.flush()
            for symbol, feed in list(self.feeds.items()):
                if symbol not in self.settings["symbols"] and monotonic() - feed.last_seen > 25:
                    self.release(symbol)

    def release(self, symbol):
        feed = self.feeds.pop(symbol)
        if self.transport:
            self.transport.detach(feed)
        elif feed.task:
            feed.task.cancel()

    async def close(self):
        self.maintenance.cancel()
        await asyncio.gather(self.maintenance, return_exceptions=True)
        tasks = [item.task for item in self.feeds.values() if item.task]
        for symbol in list(self.feeds):
            self.release(symbol)
        await asyncio.gather(*tasks, return_exceptions=True)
        self.flush()
        self.database.close()

    def watch(self, symbol):
        feed = self.feeds.get(symbol)
        if feed and (feed.task is None or not feed.task.done()):
            feed.last_seen = monotonic()
            return feed
        temporary = [key for key in self.feeds if key not in self.settings["symbols"]]
        if len(temporary) >= 2 and symbol not in self.feeds:
            self.release(min(temporary, key=lambda key: self.feeds[key].last_seen))
        feed = LiquidityFeed(symbol, self.ssl_context, managed=bool(self.transport), record=self.record)
        feed.history_reader = self.history
        feed.model = {key: self.settings[key] for key in ("leverage_weights", "maintenance_pct", "half_life_seconds")}
        self.feeds[symbol] = feed
        if self.transport:
            def status(connected):
                feed.status = "Connecting" if connected else "Reconnecting"
                feed.mark = None
                feed.trades.clear()
            self.transport.attach(feed, (f"{symbol}@{channel}" for channel in
                                  ("depth50@500ms", "trade", "markPrice")),
                                  lambda packet: feed.ingest(packet, int(time() * 1000)), status)
        return feed
