from datetime import date, time
from types import SimpleNamespace

import pytest

from binocular.domain import Candle
from binocular.gold_ny import NewYorkConfig
from binocular.gold_runtime import GoldRuntime
from binocular.paper import GoldPaper
from binocular.persistence import database_session
from binocular.portfolio import GOLD_ASIAN, GOLD_NY
from binocular.replay import replay_gold

DAY = date(2026, 11, 25)
CONFIG = NewYorkConfig(bins=4, fee_bps=0, spread_bps=0, slippage_bps=0)
START, _, PROFILE_END, _ = CONFIG.bounds(DAY)
WIDTH = CONFIG.candle_interval


def bar(index, open_, high, low, close, vol=1):
    return Candle(START + index * WIDTH, WIDTH, open_, high, low, close, vol)


OPENING = [bar(i, 105, 120, 100, 105, 40) for i in range(4)]


def test_frozen_profile_and_closed_breakout_stop_first():
    setup = OPENING + [bar(4, 114, 118, 113, 117)]
    report = replay_gold(setup, CONFIG)
    assert [event["kind"] for event in report["events"]] == ["Confirmed", "Entry"]
    position = report["account"]["position"]
    assert position["side"] == 1
    assert position["stop"] == 100
    assert position["target"] == 142.5
    assert all(event["time"] > PROFILE_END for event in report["events"])
    report = replay_gold(setup + [bar(5, 117, 160, 99, 159)], CONFIG)
    assert report["events"][-1]["kind"] == "Stop"
    assert report["average_holding_minutes"] == 15
    assert report["net_pnl"] < 0
    assert not replay_gold(OPENING[:3]+setup[-1:], CONFIG)["events"] or (
        replay_gold(OPENING[:3]+setup[-1:], CONFIG)["closed_trades"] == 0 and
        replay_gold(OPENING[:3]+setup[-1:], CONFIG)["account"]["position"] is None)


def test_new_york_rearms_only_after_inside_close_and_supports_shorts():
    cfg = CONFIG.model_copy(update={"max_trades": 2})
    rows = OPENING + [
        bar(4, 113, 118, 113, 117), bar(5, 117, 150, 113, 145),
        bar(6, 145, 150, 120, 140), bar(7, 140, 141, 98, 99),
        bar(8, 105, 111, 103, 106), bar(9, 104, 105, 98, 99),
    ]
    entries = [event for event in replay_gold(rows, cfg)["events"] if event["kind"] == "Entry"]
    assert [event["side"] for event in entries] == [1,-1]
    assert entries[-1]["stop"] == 115
    assert entries[-1]["target"] == 75


def test_new_york_clock_follows_dst_and_checks_alignment():
    def utc_hours(day):
        return CONFIG.bounds(day)[0] % (24*60*60_000) / 3_600_000
    assert utc_hours(date(2026, 3, 7)) == 14.5
    assert utc_hours(date(2026, 3, 8)) == 13.5
    with pytest.raises(ValueError, match="15-minute"):
        NewYorkConfig(profile_start=time(9, 31))
    assert not replay_gold(OPENING,CONFIG)["account"]["position"]


def test_manual_close_is_scoped_and_restart_safe(tmp_path):
    path = tmp_path / "paper.sqlite"
    with database_session(path) as connection:
        db = connection.driver_connection
        asian, ny = GoldPaper(db,GOLD_ASIAN), GoldPaper(db,GOLD_NY)
        state = {}
        for candle in OPENING + [bar(4,114,118,113,117)]:
            ny.commit(state,ny.step(state,candle,CONFIG.bounds(DAY),CONFIG))
        asian.commit({"position":{"entry_id":"asian-entry"},"start_balance":1100})
        worker = GoldRuntime(SimpleNamespace(exchange=None,database=db, load=lambda _: None), None, NewYorkConfig)
        entry = state["position"]["entry_id"]
        with pytest.raises(ValueError,match="fresh"):
            worker.manual_close(entry,state["cursor"]+WIDTH)
        worker.manual_close(entry,state["cursor"]+1)
        with pytest.raises(ValueError,match="already changed"):
            worker.manual_close(entry,state["cursor"]+2)
        assert asian.load()["position"]["entry_id"] == "asian-entry"
    with database_session(path) as connection:
        ledger = GoldPaper(connection.driver_connection,GOLD_NY)
        assert ledger.load()["position"] is None
        assert ledger.events()[0]["kind"] == "Manual close"
        assert ledger.performance(1000)["closed_trades"] == 1


def test_new_york_runtime_confirms_only_closed_native_candle(tmp_path, monkeypatch):
    import asyncio
    from binocular import gold_runtime

    setup = OPENING + [bar(4,114,118,113,117)]
    now = setup[-1].end - 1
    market = "NCCOGOLD2USD-USDT"

    class PublicFeed:
        async def time(self):
            return now

        async def contracts(self):
            return [{"symbol":market,"displayName":"GOLD(XAU)-USDT"}]

        async def candles(self, symbol, interval, **bounds):
            assert (symbol,interval) == (market,"15m")
            return [row for row in setup if bounds["startTime"] <= row.start <= bounds["endTime"]]

    class Socket:
        def attach(self, owner, channels, *args):
            assert channels == [f"{market}@kline_15m"]

    async def run():
        nonlocal now
        monkeypatch.setattr(gold_runtime,"time",lambda:now/1000)
        with database_session(tmp_path/"ny.sqlite") as database:
            db=database.driver_connection
            runtime=GoldRuntime(SimpleNamespace(exchange=PublicFeed(),database=db,load=lambda _:None),
                                Socket(),NewYorkConfig)
            runtime.config=CONFIG
            await runtime.reconcile()
            assert runtime.checkpoint["cursor"] == PROFILE_END
            assert not runtime.paper.load().get("position")
            now += 1
            await runtime.reconcile()
            await runtime.reconcile()
            assert runtime.paper.load()["position"]["side"] == 1
            assert [event["kind"] for event in runtime.paper.events()] == ["Entry","Confirmed"]

    asyncio.run(run())


def test_all_three_paper_accounts_can_hold_the_same_contract(tmp_path):
    from binocular.gold import GoldConfig
    from binocular.paper import Paper

    market = "NCCOGOLD2USD-USDT"
    asian_config = GoldConfig(timezone="UTC", observation_start=time(14,30),
                             profile_start=time(14,32), profile_end=time(14,34),
                             signal_end=time(16), bins=4, atr_period=2)
    asian_prices = [(111,113,109,112,1),(112,114,108,113,1),(100,100,100,100,20),
                    (120,120,120,120,80),(116,117,114,116,1)]
    with database_session(tmp_path/"triple.sqlite") as connection:
        db = connection.driver_connection
        scanner, asian, ny = Paper(db), GoldPaper(db,GOLD_ASIAN), GoldPaper(db,GOLD_NY)
        entry = dict(state="LONG", time=START, price=116,
                     signal=dict(side=1,time=START,price=116,stop=110,targets=[121,128,135]))
        scanner.order(market,"1m",dict(start=START,interval=60_000),entry,START+60_000,
                      dict(quantityPrecision=3,minSizeCoin=.001,minSizeUsd=1))
        asian_state = {}
        for index, prices in enumerate(asian_prices):
            candle = Candle(START+index*60_000,60_000,*prices)
            asian.commit(asian_state,asian.step(asian_state,candle,asian_config.bounds(DAY),asian_config))
        ny_state = {}
        for candle in OPENING+[bar(4,114,118,113,117)]:
            ny.commit(ny_state,ny.step(ny_state,candle,CONFIG.bounds(DAY),CONFIG))
        ids = {scanner.position(market)["id"],asian.load()["position"]["entry_id"],ny.load()["position"]["entry_id"]}
        assert len(ids) == 3
        assert all(identifier.split(":")[0] in {"binocular",GOLD_ASIAN,GOLD_NY} for identifier in ids)
