import asyncio

from binocular.domain import Candle
from binocular.persistence import database_session
from binocular.research import experiment, history
from binocular.strategy import Config


def candles(start=0, end=200):
    return [Candle(i*60_000, 60_000, 99, 102, 97, 100+i%2, 20) for i in range(start, end)]


def test_research_history_pages_cache_and_gap(tmp_path):
    class Exchange:
        requests = 0

        async def time(self):
            return 1000*60_000

        async def candles(self, symbol, interval, limit, startTime, endTime):
            self.requests += 1
            return [row for row in candles(startTime//60_000, endTime//60_000+1)
                    if row.start != 510*60_000][::-1]

    with database_session(tmp_path / "research.sqlite") as db:
        exchange = Exchange()
        async def run():
            rows, quality = await history(exchange, db.driver_connection, "BTC-USDT", "1m", 0, 550*60_000)
            assert len(rows) == 549
            assert quality["available"] == 549
            assert rows[0].start == 0 and rows[-1].start == 549*60_000
            assert exchange.requests == 2
            rows_again, quality = await history(exchange, db.driver_connection, "BTC-USDT", "1m", 0, 550*60_000)
            assert rows_again == rows
            assert exchange.requests == 3 and quality["cached_native"] == 549
        asyncio.run(run())


def test_rolling_holdout_and_embargo_are_isolated():
    rows = candles()
    setup = dict(train=60, test=25, embargo=5, holdout=30, expanding=False)
    first = experiment(rows, Config(), "binocular", **setup)
    changed = rows[:-30] + [Candle(row.start, row.interval, 400, 405, 395, 402, 20) for row in rows[-30:]]
    second = experiment(changed, Config(), "binocular", **setup)
    assert first["id"] != second["id"]
    assert first["folds"] == second["folds"]
    final = first["holdout"]
    assert final["training_end"] == final["test_start"] - 5*60_000
    assert final["training_pnl"] == second["holdout"]["training_pnl"]
    assert final["test_start"] == rows[-30].start


def test_research_api_keeps_paper_state_separate(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from binocular.api import app
    from binocular.bingx import PublicBingX

    path = tmp_path / "api.sqlite"
    monkeypatch.setenv("BINOCULAR_DB", str(path))

    async def time(self):
        return 1000*60_000

    async def contracts(self):
        return [{"symbol": "BTC-USDT", "pricePrecision": 2, "maxLongLeverage": 25,
                 "quantityPrecision": 3, "tradeMinQuantity": .001, "tradeMinUSDT": 2}]

    async def fetch(self, symbol, interval, limit, startTime, endTime):
        return candles(startTime//60_000, endTime//60_000+1)

    async def funding(self, symbol, start, end):
        return [(120*60_000, 100, .001)]

    for name, method in (("time", time), ("contracts", contracts), ("candles", fetch), ("funding", funding)):
        monkeypatch.setattr(PublicBingX, name, method)

    with TestClient(app, base_url="http://localhost") as client:
        params = dict(strategy="binocular", symbol="BTC-USDT", interval="1m", start=0, end=200*60_000)
        initial = client.get("/api/portfolios").json()["portfolios"]
        tape = client.get("/api/research/replay", params=params)
        assert tape.status_code == 200, tape.text
        assert tape.json()["quality"]["available"] == 200
        assert tape.json()["metadata"]["maxLongLeverage"] == 25
        study = client.get("/api/research/replay", params={**params, "train": 80, "test": 30, "holdout": 30})
        assert study.status_code == 200, study.text
        assert study.json()["holdout"]["test_start"] == 170*60_000
        paper = client.get("/api/research/replay", params={**params, "paper_rules": True})
        assert paper.is_success and paper.json()["assumptions"]["paper_rules"]
        assert paper.json()["funding"] == []
        paper_study = client.get("/api/research/replay", params={**params, "paper_rules": True,
                                                                  "train": 80, "test": 30, "holdout": 30})
        assert paper_study.is_success and "selection_counts" in paper_study.json()
        assert client.get("/api/research/replay", params={**params, "paper_rules": True,
                                                          "leverage": 10}).status_code == 422
        after = client.get("/api/portfolios").json()["portfolios"]
        assert [p["account"] for p in initial] == [p["account"] for p in after]


def test_experiment_checks_cooperative_cancellation():
    import pytest
    with pytest.raises(ValueError, match="cancelled"):
        experiment(candles(), Config(), "binocular", train=80, test=25, embargo=5,
                   holdout=30, expanding=True, cancelled=lambda: True)


def test_replay_timeline_preserves_strategy_rejections_and_pnl(monkeypatch):
    import binocular.research as research

    rows = candles(0, 2)
    monkeypatch.setattr(research, "replay_gold", lambda *args, **kwargs: {"events": [
        {"kind": "Profile frozen", "time": 60_000, "vah": 102},
        {"kind": "Entry skipped", "time": 120_000, "price": 101, "reason": "Too little reward",
         "detail": "Costs exceed reward", "target": 102, "net_reward_per_unit": -.1},
        {"kind": "Target", "time": 120_000, "fill": 102, "pnl": 2.5},
    ]} if kwargs["trade_from"] == 60_000 else {"events": []})
    events = research.lab_series(rows, None, "gold_asian_reversal", 60_000, 120_000)
    assert events[0]["vah"] == 102
    assert events[1]["reason"] == "Too little reward" and events[1]["net_reward_per_unit"] == -.1
    assert events[2]["price"] == 102 and events[2]["pnl"] == 2.5 and events[2]["closed"]

    monkeypatch.setattr(research, "replay", lambda *args, **kwargs: {
        "trades": [{"time": 60_000, "pnl": 4.5}],
        "series": [{"start": 60_000, "interval": 60_000, "event": {"state": "TARGET HIT", "price": 102}}],
    })
    assert research.lab_series(rows, None, "binocular", 60_000, 120_000)[0]["pnl"] == 4.5


def test_binocular_capital_sizes_positions_when_leverage_is_selected(monkeypatch):
    import importlib
    import pytest
    from binocular.strategy import Event, Signal

    module = importlib.import_module("binocular.replay")

    class FixedStrategy:
        active = None
        indicators = {}

        def __init__(self, config):
            pass

        def update(self, candle, now):
            signal = Signal(1, 0, 100, 90, (110,))
            return Event("LONG", candle.start, signal, 100) if candle.start == 0 else Event(
                "TARGET HIT", candle.start, signal, 110)

    monkeypatch.setattr(module, "Strategy", FixedStrategy)
    rows = candles(0, 2)
    def run(capital, leverage):
        return module.replay(rows, Config(), equity=capital, leverage=leverage, fee_bps=0, slippage_bps=0)

    assert run(1000, None)["metrics"]["net_pnl"] == 10
    assert run(1000, 1)["metrics"]["net_pnl"] == 100
    assert run(2000, 1)["metrics"]["net_pnl"] == 200
    assert run(1000, 2)["trades"][0]["quantity"] == pytest.approx(20)


def test_paper_timeline_matches_runtime_settlement_and_cannot_see_future(monkeypatch):
    from dataclasses import asdict, dataclass
    import sqlite3
    from binocular import research
    from binocular.paper import Paper, Risk
    from binocular.strategy import Config

    @dataclass
    class Entry:
        time: int
        state: str = "LONG"
        price: float = 100
        signal: dict = None

    class FixtureStrategy:
        def __init__(self, config):
            pass

        def update(self, candle, exchange_time):
            if candle.start == 0:
                return Entry(0, signal=dict(side=1, time=0, price=100, stop=95, targets=[105, 110, 115]))

    rows = [Candle(i * 60_000, 60_000, max(100, low), high, low, close, 1)
            for i, (high, low, close) in enumerate([(102, 99, 100), (111, 99, 107), (110, 106, 109), (107, 99, 100)])]
    contract = dict(quantityPrecision=3, minSizeCoin=.001, minSizeUsd=1)
    risk = Risk(partial_fraction=.5, trailing_pct=1)
    config = Config()
    monkeypatch.setattr(research, "Strategy", FixtureStrategy)
    fills, metrics = research.paper_timeline(rows, config, risk, contract, "BTC-USDT", "1m", 0, rows[-1].end)
    prefix, _ = research.paper_timeline(rows, config, risk, contract, "BTC-USDT", "1m", 0, rows[1].end)
    assert prefix == fills[:2]
    assert [row["state"] for row in fills] == ["LONG", "PARTIAL EXIT", "TRAIL STOP", "STOP LOSS"]
    with sqlite3.connect(":memory:") as db:
        paper = Paper(db, risk)
        strategy = FixtureStrategy(config)
        for row in rows:
            event = strategy.update(row, row.end)
            paper.process_candle("BTC-USDT", "1m", asdict(row), asdict(event) if event else None,
                                 row.end, contract, config, allow_entry=True)
        assert fills == list(reversed(paper.orders()))
        assert metrics["net_pnl"] == paper.realized()


def test_cancelled_history_restarts_from_durable_page_boundary(tmp_path):
    import pytest

    class Exchange:
        requests = []
        fail = True

        async def time(self):
            return 1000 * 60_000

        async def candles(self, symbol, interval, limit, startTime, endTime):
            self.requests.append(startTime)
            if self.fail and startTime > 0:
                raise asyncio.CancelledError
            return candles(startTime // 60_000, endTime // 60_000 + 1)

    path = tmp_path / "research.sqlite"
    exchange = Exchange()
    with database_session(path) as db:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(history(exchange, db.driver_connection, "BTC-USDT", "1m", 0, 600 * 60_000))
    exchange.fail = False
    with database_session(path) as db:
        rows, quality = asyncio.run(history(exchange, db.driver_connection, "BTC-USDT", "1m", 0, 600 * 60_000))
    assert len(rows) == 600 and quality["cached_native"] == 500
    assert exchange.requests == [0, 500 * 60_000, 500 * 60_000]


def test_replay_boundary_excludes_candle_that_finishes_after_cutoff():
    from binocular.replay import replay_candles

    rows = candles(0, 3)
    assert list(replay_candles(rows, rows[1].end - 1)) == rows[:1]
