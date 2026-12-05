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
