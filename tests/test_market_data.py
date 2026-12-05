import asyncio
from unittest.mock import AsyncMock

from binocular.domain import Candle
from binocular.market_data import MarketDataHub, MarketFeed

MINUTE = 60_000


def packet(interval, start, close, volume, stamp):
    return {"dataType": f"BTC-USDT@kline_{interval}", "data": {
        "E": stamp, "K": {"t": start, "o": 100, "h": 110, "l": 90, "c": close, "v": volume},
    }}


def test_live_native_candles_replace_cumulative_volume_before_close():
    for interval, width in [("1m", MINUTE), ("1h", 60*MINUTE), ("1d", 1440*MINUTE)]:
        feed = MarketFeed(None, "BTC-USDT", interval)
        feed.packet(packet(interval, 0, 101, 2, 1000))
        feed.packet(packet(interval, 0, 103, 4, 3000))
        feed.packet(packet(interval, 0, 102, 4, 2000))
        assert feed.snapshot()["preview"]["close"] == 103
        assert feed.snapshot()["preview"]["volume"] == 4
        feed.packet(packet(interval, width, 104, 1, width+1000))
        feed.packet(packet(interval, 0, 103, 5, width+2000))
        assert feed.snapshot()["preview"]["start"] == width
        assert feed.snapshot()["preview"]["volume"] == 1


def test_synthetic_candles_recover_prefix_without_double_counting():
    async def scenario():
        for interval, native, width in [("10m", "5m", 5*MINUTE), ("45m", "15m", 15*MINUTE)]:
            exchange = AsyncMock()
            exchange.time.return_value = width + 1000
            exchange.candles.return_value = [Candle(0, width, 100, 110, 90, 101, 3)]
            feed = MarketFeed(exchange, "BTC-USDT", interval)
            feed.packet(packet(native, width, 103, 1, width+1000))
            assert feed.snapshot()["preview"] is None
            await feed.seed()
            update = packet(native, width, 104, 2, width+2000)
            feed.packet(update)
            feed.packet(update)
            assert feed.snapshot()["preview"]["volume"] == 5
            assert feed.snapshot()["preview"]["close"] == 104

    asyncio.run(scenario())


def test_stream_subscribers_share_feed_and_detach_after_last_client():
    class Socket:
        def __init__(self):
            self.listeners = {}

        def attach(self, owner, channels, packet, status):
            self.listeners[owner] = channels

        def detach(self, owner):
            del self.listeners[owner]

    async def scenario():
        socket = Socket()
        hub = MarketDataHub(socket, None)
        first = hub.stream("BTC-USDT", "1m")
        second = hub.stream("BTC-USDT", "1m")
        assert '"preview": null' in await anext(first)
        await anext(second)
        assert len(socket.listeners) == 2
        await first.aclose()
        assert len(socket.listeners) == 2
        await second.aclose()
        assert not socket.listeners and not hub.feeds

    asyncio.run(scenario())


def test_order_flow_rejects_old_and_crossed_snapshots_and_clears_on_reconnect():
    from time import time

    from binocular.market_data import SymbolMarket

    market = SymbolMarket()
    now = int(time() * 1000)

    def depth(stamp, bid, ask):
        market.packet(dict(dataType="BTC-USDT@depth50@500ms", ts=stamp,
                           data=dict(bids=[[bid, 3]], asks=[[ask, 2]])))

    depth(now - 1, 100, 101)
    depth(now - 2, 98, 99)
    depth(now, 102, 101)
    assert market.snapshot()["quote"] == dict(bid=100, ask=101, time=now - 1)
    for index in range(45):
        trade = dict(t=index, T=now, p="100", q="2")
        packet = dict(dataType="BTC-USDT@trade", data=[trade, trade])
        market.packet(packet)
    assert len(market.trades) == 40
    market.packet(dict(dataType="BTC-USDT@markPrice", ts=now, data=dict(p="100.5")))
    assert market.snapshot()["mark"]["price"] == 100.5
    market.status(False)
    assert market.snapshot() == dict(book=None, mark=None, quote=None, trades=[], ticker=None, funding=None)
    depth(now - 20_000, 99, 100)
    assert market.snapshot()["quote"] is None


def test_timeframe_switch_reuses_symbol_market_and_resets_candles_on_reconnect():
    class Socket:
        def __init__(self):
            self.listeners = {}

        def attach(self, owner, channels, receive, status):
            self.listeners[owner] = channels
            status(True)

        def detach(self, owner):
            del self.listeners[owner]

    async def scenario():
        socket = Socket()
        hub = MarketDataHub(socket, None)
        minute = hub.stream("BTC-USDT", "1m")
        hour = hub.stream("BTC-USDT", "1h")
        await anext(minute)
        await anext(hour)
        assert len(socket.listeners) == 3
        feed = hub.feeds["BTC-USDT", "1m"]
        feed.packet(packet("1m", 0, 103, 4, 3000))
        feed.status(False)
        feed.status(True)
        assert feed.snapshot()["preview"] is None and feed.snapshot()["stale"]
        feed.packet(packet("1m", 0, 101, 2, 2000))
        assert feed.snapshot()["preview"]["close"] == 101
        await minute.aclose()
        assert len(socket.listeners) == 2
        await hour.aclose()
        assert not socket.listeners and not hub.symbols

    asyncio.run(scenario())


def test_ticker_is_timestamp_ordered_and_funding_task_follows_symbol_lifetime():
    from time import time

    from binocular.market_data import SymbolMarket

    async def scenario():
        symbol = SymbolMarket()
        now = int(time() * 1000)
        symbol.packet(dict(dataType="BTC-USDT@ticker", data=dict(E=now, c="105", P="5", q="1000")))
        symbol.packet(dict(dataType="BTC-USDT@ticker", data=dict(E=now - 1, c="103", P="3", q="1000")))
        assert symbol.snapshot()["ticker"]["price"] == 105

        class Socket:
            def attach(self, *args):
                pass

            def detach(self, *args):
                pass

        exchange = AsyncMock()
        exchange.get.return_value = dict(symbol="BTC-USDT", lastFundingRate="0.0001",
                                         nextFundingTime=now + MINUTE)
        hub = MarketDataHub(Socket(), exchange)
        stream = hub.stream("BTC-USDT", "1m")
        await anext(stream)
        market = hub.symbols["BTC-USDT"]
        await asyncio.sleep(0)
        assert market.snapshot()["funding"]["rate"] == .0001
        await stream.aclose()
        assert market.funding_task.done()
        assert not hub.symbols

    asyncio.run(scenario())


def test_trades_update_native_hourly_and_daily_previews_without_counting_volume_twice(monkeypatch):
    from binocular import market_data

    now = 40_000_000
    monkeypatch.setattr(market_data, "time", lambda: now / 1000)
    market = market_data.SymbolMarket()
    for interval, width in [("1h", 60 * MINUTE), ("1d", 1440 * MINUTE)]:
        feed = MarketFeed(None, "BTC-USDT", interval)
        feed.connected = True
        feed.packet(packet(interval, now // width * width, 103, 4, now - 100))
        market.feeds.add(feed)
    recent = dict(t="recent", T=now - 20, p="114", q="5")
    out_of_order = dict(t="older", T=now - 40, p="88", q="2")
    market.packet(dict(dataType="BTC-USDT@trade", data=[recent, out_of_order, recent]))
    for feed in market.feeds:
        candle = feed.snapshot()["preview"]
        assert (candle["high"], candle["low"], candle["close"], candle["volume"]) == (114, 88, 114, 4)
        feed.packet(packet(feed.native, candle["start"], 109, 11, now))
        assert feed.snapshot()["preview"]["close"] == 109
        assert feed.snapshot()["preview"]["volume"] == 11
    assert len(market.trades) == 2


def test_weekly_candles_align_to_monday_and_require_complete_history():
    from datetime import datetime, timezone

    from binocular.domain import aggregate
    from binocular.market_data import DAY_MS, market_interval

    monday = int(datetime(2026, 11, 30, tzinfo=timezone.utc).timestamp() * 1000)
    native, width, origin = market_interval("1w")
    assert native == "1d"
    days = [Candle(monday + i * DAY_MS, DAY_MS, 100, 110, 90, 101, 3) for i in range(7)]
    assert not aggregate(days[:-1], width, monday + width, origin=origin)
    assert not aggregate(days, width, monday + width - 1, origin=origin)
    assert aggregate(days, width, monday + width, origin=origin) == [
        Candle(monday, width, 100, 110, 90, 101, 21),
    ]

    async def scenario():
        exchange = AsyncMock()
        exchange.time.return_value = monday + 2 * DAY_MS + 1000
        exchange.candles.return_value = days[:2]
        feed = MarketFeed(exchange, "BTC-USDT", "1w")
        feed.packet(packet("1d", monday + 2 * DAY_MS, 105, 7, monday + 2 * DAY_MS + 500))
        await feed.seed()
        assert feed.snapshot()["preview"] == dict(
            start=monday, interval=width, open=100, high=110, low=90, close=105, volume=13)

    asyncio.run(scenario())


def test_watchlist_snapshot_deduplicates_channels_and_releases_subscription():
    import json
    from time import time

    class Socket:
        owner = None

        def attach(self, owner, channels, callback, status):
            self.owner = owner
            assert set(channels) == {"BTC-USDT@ticker", "ETH-USDT@ticker"}
            now = int(time() * 1000)
            for stamp, price in [(now, "122"), (now - 100, "111")]:
                callback(dict(dataType="BTC-USDT@ticker", data=dict(E=stamp, c=price, P="5", q="1000")))

        def detach(self, owner):
            assert self.owner is owner
            self.owner = None

    async def scenario():
        socket = Socket()
        hub = MarketDataHub(socket, None)
        stream = hub.tickers(("BTC-USDT", "ETH-USDT"))
        snapshot = json.loads((await anext(stream)).removeprefix("data: "))
        assert snapshot["BTC-USDT"]["price"] == 122
        assert "ETH-USDT" not in snapshot
        await stream.aclose()
        assert socket.owner is None

    asyncio.run(scenario())


def test_long_timeframe_seeds_forming_candle_before_first_websocket_kline(monkeypatch):
    from binocular import market_data

    async def scenario():
        start = 86_400_000
        stamp = start + 120_000
        monkeypatch.setattr(market_data, "time", lambda: (stamp + 1000) / 1000)
        exchange = AsyncMock()
        exchange.time.return_value = stamp
        exchange.candles.return_value = [Candle(start, start, 100, 105, 90, 102, 8)]
        feed = MarketFeed(exchange, "BTC-USDT", "1d")
        feed.status(True)
        await feed.recovery
        assert feed.snapshot()["preview"]["close"] == 102
        feed.trade(stamp + 500, 108, stamp + 1000)
        snapshot = feed.snapshot()
        assert not snapshot["stale"]
        assert snapshot["preview"]["close"] == 108
        assert snapshot["preview"]["volume"] == 8

    asyncio.run(scenario())


def test_trade_preview_updates_after_untimestamped_kline(monkeypatch):
    from binocular import market_data

    stamp = 100_000
    monkeypatch.setattr(market_data, "time", lambda: stamp / 1000)
    feed = MarketFeed(None, "BTC-USDT", "1h")
    feed.status(True)
    feed.packet(packet("1h", 0, 102, 5, None))
    feed.trade(stamp + 500, 110, stamp + 500)
    assert feed.snapshot()["preview"]["close"] == 110
