import asyncio
from time import time

from binocular.domain import Candle
from binocular.liquidity import LiquidityFeed, structure


def test_book_replaces_snapshot_and_estimates_are_marked_as_scenarios(monkeypatch):
    async def idle(self):
        return None

    async def run():
        monkeypatch.setattr(LiquidityFeed, "run", idle)
        feed = LiquidityFeed("BTC-USDT", None)
        now = int(time() * 1000) // 2000 * 2000
        channel = "BTC-USDT@depth50@500ms"
        feed.ingest({"dataType": channel, "ts": now,
                     "data": {"bids": [["99", "8"]], "asks": [["101", "2"]]}}, now)
        feed.ingest({"dataType": channel, "ts": now + 200,
                     "data": {"bids": [["98", "2"]], "asks": [["102", "3"]]}}, now + 200)
        feed.ingest({"dataType": "BTC-USDT@markPrice", "data": {"p": "100"}}, now)
        feed.ingest({"dataType": "BTC-USDT@trade", "data": [
            {"T": now, "p": "100", "q": "2", "m": False},
            {"T": now, "p": "100", "q": "2", "m": True},
        ]}, now)
        snapshot = feed.snapshot()
        assert len(snapshot["book"]) == 1
        assert snapshot["walls"]["bids"] == (98, 2)
        assert snapshot["bid_share"] == 196 / 502
        assert snapshot["mark"] == 100
        assert all(zone["price"] < 100 if zone["side"] == "long" else zone["price"] > 100
                   for zone in snapshot["liquidations"])
        assert len(snapshot["liquidations"]) == 8
        feed.status = "Reconnecting"
        assert feed.snapshot()["bid_share"] is None
        assert feed.snapshot()["liquidations"] == []
        await feed.task

    asyncio.run(run())


def test_pivots_require_three_closed_bars_and_record_a_later_sweep():
    highs = [102, 103, 104, 110, 105, 104, 103, 111]
    candles = [Candle(i * 60_000, 60_000, 100, high, 99, 100, 1)
               for i, high in enumerate(highs)]
    assert structure(candles[:6]) == []
    pivot = next(zone for zone in structure(candles[:7]) if zone["side"] == "high")
    assert pivot["price"] == 110
    assert pivot["confirmed"] == 420_000
    assert pivot["swept"] is None
    assert next(zone for zone in structure(candles) if zone["side"] == "high")["swept"] == 480_000


def test_background_recording_survives_page_inactivity_and_restart(tmp_path):
    from binocular.liquidity import LiquidityService

    class Transport:
        def __init__(self):
            self.subscriptions = {}

        def attach(self, owner, channels, packet, status):
            self.subscriptions[owner] = list(channels), packet

        def detach(self, owner):
            self.subscriptions.pop(owner)

    async def run():
        path = tmp_path / "depth.sqlite"
        transport = Transport()
        service = LiquidityService(None, transport, path, '{"symbols":["BTC-USDT"],"retention_hours":24}')
        feed = service.feeds["BTC-USDT"]
        channels, ingest = transport.subscriptions[feed]
        assert len(channels) == 3
        now = int(time() * 1000)
        ingest({"dataType": channels[0], "ts": now,
                "data": {"bids": [["99", "2"]], "asks": [["101", "4"]]}})
        assert service.watch("BTC-USDT") is feed
        assert len(transport.subscriptions) == 1
        await service.close()
        assert not transport.subscriptions
        restarted = LiquidityService(None, transport, path)
        history = restarted.history("BTC-USDT", 10)
        assert len(history) == 1 and history[0]["time"] == now
        assert history[0]["bids"] == [[99, 2]]
        await restarted.close()

    asyncio.run(run())


def test_liquidity_replay_never_uses_a_snapshot_after_signal_close(tmp_path):
    from binocular.liquidity import LiquidityService

    async def run():
        service = LiquidityService(None, database_path=tmp_path/"depth.sqlite",
                                   saved='{"symbols":[],"retention_hours":24}')
        service.settings["symbols"] = ["BTC-USDT"]
        now = int(time()*1000)
        service.record("BTC-USDT", {"time":now-2000,"bids":[[100,3]],"asks":[[100,1]]})
        service.record("BTC-USDT", {"time":now+1000,"bids":[[100,1]],"asks":[[100,3]]})
        service.flush()
        assert service.replay_shares("BTC-USDT", [now-3000, now, now+1001]) == {now:.75, now+1001:.25}
        await service.close()

    asyncio.run(run())


def test_liquidation_heatmap_samples_only_live_timestamped_estimates():
    async def run():
        feed = LiquidityFeed("BTC-USDT", None, managed=True)
        now = int(time() * 1000)
        depth = {"dataType": "BTC-USDT@depth50@500ms",
                 "data": {"bids": [["99", "2"]], "asks": [["101", "4"]]}}
        feed.ingest(depth, now)
        assert not feed.liquidation_history
        feed.ingest({"dataType": "BTC-USDT@trade",
                     "data": [{"T": now, "p": "100", "q": "2", "m": False}]}, now)
        feed.ingest(depth, now + 100)
        feed.ingest(depth, now + 200)
        feed.ingest(depth, now + 5500)
        frames = feed.snapshot()["liquidation_history"]
        assert [frame["time"] for frame in frames] == [now + 100, now + 5500]
        assert all(frame["levels"] for frame in frames)
        assert feed.snapshot(latest_only=True)["liquidation_history"] == []

    asyncio.run(run())
