from dataclasses import asdict
from datetime import datetime, timezone

import pytest

from binocular.domain import Candle
from binocular.gold import MINUTE
from binocular.gold_unified import UnifiedGoldConfig
from binocular.notifications import Notice, paper_notice
from binocular.paper import GoldPaper

TERMS = dict(precision=4, minimum="0.0006", notional="2")
UTC = int(datetime(2026, 11, 30, 12, tzinfo=timezone.utc).timestamp()*1000)


@pytest.mark.parametrize("name", ("Sydney", "Tokyo", "London", "New York"))
@pytest.mark.parametrize("family", ("breakout", "reversal"))
@pytest.mark.parametrize("side", (1, -1))
def test_session_direction_confirmation_and_exit_matrix(name, family, side, monkeypatch):
    config = UnifiedGoldConfig(fee_bps=0, slippage_bps=0, spread_bps=0)
    window = next(w for w in config.windows(UTC) if w["name"] == name and w["local_date"] == "2026-11-30")
    trigger = window["freeze"] + 15 * MINUTE
    initial = 100 + side * (12 if family == "breakout" else -9)
    subsequent = initial + side
    extreme = initial - side * (1.1 if family == "reversal" else .1)
    bars = [Candle(trigger+(i-15)*MINUTE, MINUTE, initial,
                   max(initial+.1, extreme), min(initial-.1, extreme), initial, 10) for i in range(15)]
    session = dict(levels=dict(val=90, vah=110, poc=100), accepted=0)
    assert config.confirm(session, [asdict(bar) for bar in bars], bars[-1], [2]*14) is None
    assert session["pending"]["family"] == family and session["pending"]["side"] == side
    candle = Candle(trigger+4*MINUTE, MINUTE, subsequent, subsequent, subsequent, subsequent, 10)
    invalid = Candle(candle.start, MINUTE, initial, initial, initial, initial, 10)
    assert config.confirm(dict(session), [None]*5, invalid, [2]*14) is None
    signal = config.confirm(session, [None]*5, candle, [2]*14)
    signal.update(session_id=window["id"], session_name=name)
    assert signal["side"] == side and signal["family"] == family
    assert side*(candle.close-signal["stop"]) > 0
    assert side*(signal["target"]-candle.close) > 0

    def evaluate(_, state, bar, contiguous):
        return ([dict(kind="Confirmed", price=bar.close, **signal)], dict(signal)) if bar == candle else ([], None)

    monkeypatch.setattr(UnifiedGoldConfig, "evaluate", evaluate)
    bounds = config.bounds(config.local(candle.start).date())
    state = {}
    confirmed, executed = GoldPaper.step(state, candle, bounds, config, contract=TERMS)
    assert executed["kind"] == "Entry"
    assert confirmed["signal_id"] == executed["signal_id"]
    assert paper_notice("unified_gold_event", confirmed).kind == Notice.SIGNAL
    assert paper_notice("unified_gold_event", executed).kind == Notice.OPENED
    assert not GoldPaper.step(state, candle, bounds, config, contract=TERMS)
    blocked = GoldPaper.step({}, candle, bounds, config, eligible=False, contract=TERMS)
    assert blocked[-1]["reason_code"] == "STALE_SIGNAL"
    from copy import deepcopy
    for threshold, kind in ((signal["stop"], "Stop"), (signal["target"], "Target")):
        restored = deepcopy(state)
        following = Candle(candle.end, MINUTE, candle.close, max(candle.close, threshold),
                           min(candle.close, threshold), candle.close, 10)
        closed, = GoldPaper.step(restored, following, bounds, config, contract=TERMS)
        assert closed["kind"] == kind and closed["entry_id"] == executed["id"]
        assert closed["pnl"] < 0 if kind == "Stop" else closed["pnl"] > 0
        assert restored["position"] is None
        assert not GoldPaper.step(restored, following, bounds, config, contract=TERMS)


def test_flat_restart_backfills_session_opening_across_utc_midnight(monkeypatch, tmp_path):
    import asyncio
    from datetime import time
    from types import SimpleNamespace

    from binocular import gold_runtime
    from binocular.gold_unified import SessionWindow
    from binocular.persistence import database_session

    now = int(datetime(2026, 12, 1, 0, 10, 1, tzinfo=timezone.utc).timestamp()*1000)
    config = UnifiedGoldConfig(sessions=(SessionWindow(name="New York", opens=time(18), closes=time(3)),))
    window = next(w for w in config.windows(now) if w["start"] < now < w["end"])
    old_cursor = window["start"] - 15*MINUTE
    calls, notices = [], []
    class Exchange:
        async def time(self):
            return now

        async def contracts(self):
            return [dict(symbol=config.symbol, status=1, apiStateOpen=True,
                         quantityPrecision=4, tradeMinQuantity=.0006, tradeMinUSDT=2)]

        async def candles(self, symbol, interval, limit, startTime, endTime):
            calls.append(startTime)
            return [Candle(stamp, MINUTE, 100, 101, 99, 100, 20)
                    for stamp in range(startTime, endTime+1, MINUTE)]

    monkeypatch.setattr(gold_runtime, "time", lambda: now/1000)
    with database_session(tmp_path/"overnight.sqlite") as db:
        scanner = SimpleNamespace(database=db.driver_connection, exchange=Exchange(), stop=False,
            load=lambda key: config.model_dump_json() if key=="gold_unified" else "true" if key=="gold_unified_enabled" else None,
            notice=lambda *args, **kwargs: notices.append(args))
        socket = SimpleNamespace(attach=lambda *_: None)
        worker = gold_runtime.GoldRuntime(scanner, socket, UnifiedGoldConfig)
        state = dict(cursor=old_cursor, session="2026-11-30", session_start=config.bounds(config.local(old_cursor).date())[0],
                     ranges=[], previous_close=None, gap=False, daily=0., day_open_equity=1000.,
                     market_symbol=config.symbol, config=config.model_dump(mode="json"))
        worker.paper.commit(state)
        worker = gold_runtime.GoldRuntime(scanner, socket, UnifiedGoldConfig)
        worker.sync_pending = True
        asyncio.run(worker.reconcile())
        asyncio.run(worker.reconcile())
        assert calls == [window["start"]]
        assert worker.checkpoint["gold_sessions"][window["id"]]["levels"]
        assert [event["kind"] for event in worker.paper.events()].count("Profile frozen") == 1
        assert len(notices) == 1 and "Frozen VAH" in notices[0][1]


@pytest.mark.parametrize("side", (1, -1))
def test_recovery_candle_stop_precedes_target_and_prefill_funding_is_ignored(side):
    config = UnifiedGoldConfig(fee_bps=0, spread_bps=0, slippage_bps=0)
    candle = Candle(UTC, MINUTE, 100-side*3, 105, 95, 100, 10)
    bounds = config.bounds(config.local(UTC).date())
    state = dict(cursor=UTC, position=dict(side=side, fill=100, stop=100-side*2,
                 target=100+side*2, opened_at=UTC+1000, costs=config.model_dump(),
                 quantity=1, entry_id="open", trade_pnl=0, partial=False))
    events = GoldPaper.step(state, candle, bounds, config, funding=((UTC, 100, .01),))
    exit_event, = events
    assert exit_event["kind"] == "Stop"
    assert exit_event["fill"] == candle.open
    assert exit_event["pnl"] == -3
    assert state["position"] is None
    assert state["realized"] == -3
