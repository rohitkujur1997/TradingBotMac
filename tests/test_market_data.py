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
        assert len(socket.listeners) == 1
        await first.aclose()
        assert len(socket.listeners) == 1
        await second.aclose()
        assert not socket.listeners and not hub.feeds

    asyncio.run(scenario())
