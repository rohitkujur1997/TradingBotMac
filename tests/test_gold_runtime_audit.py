from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone

import pytest

from binocular.domain import Candle
from binocular.entry import Quote
from binocular.gold import MINUTE
from binocular.gold_unified import UnifiedGoldConfig
from binocular.notifications import Notice, paper_notice
from binocular.paper import GoldPaper

TERMS = dict(precision=4, minimum="0.0006", notional="2")
UTC = int(datetime(2026, 11, 30, 12, tzinfo=timezone.utc).timestamp()*1000)


@pytest.mark.parametrize("name", ("Sydney", "Tokyo", "London", "New York"))
@pytest.mark.parametrize("family", ("breakout", "reversal"))
@pytest.mark.parametrize("side", (1, -1))
@pytest.mark.parametrize("confirmation", (1, 5, 15))
def test_session_direction_confirmation_and_exit_matrix(name, family, side, confirmation, monkeypatch):
    config = UnifiedGoldConfig(fee_bps=0, slippage_bps=0, spread_bps=0,
                               confirmation_minutes=confirmation, starting_balance=400, max_margin_usdt=10)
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
    candle = Candle(trigger+(confirmation-1)*MINUTE, MINUTE, subsequent, subsequent, subsequent, subsequent, 10)
    invalid = Candle(candle.start, MINUTE, initial, initial, initial, initial, 10)
    invalid_session = deepcopy(session)
    failed = invalid_session["pending"]
    recent = bars[1:] + [invalid]
    assert config.confirm(invalid_session, [asdict(bar) for bar in recent], invalid, [2]*14) is None
    assert failed["reason_code"] == "FOLLOW_THROUGH_FAILED"
    if family == "reversal":
        no_target = deepcopy(session)
        no_target["levels"]["poc"] = subsequent
        missed = no_target["pending"]
        assert config.confirm(no_target, [asdict(bar) for bar in recent], candle, [2]*14) is None
        assert missed["reason_code"] == "VALID_TARGET_NOT_FOUND"
    signal = config.confirm(session, [asdict(bar) for bar in recent], candle, [2]*14)
    signal.update(session_id=window["id"], session_name=name)
    assert signal["side"] == side and signal["family"] == family
    assert side*(candle.close-signal["stop"]) > 0
    assert side*(signal["target"]-candle.close) > 0

    def evaluate(_, state, bar, contiguous):
        return ([dict(kind="Confirmed", price=bar.close, **signal)], dict(signal)) if bar == candle else ([], None)

    monkeypatch.setattr(UnifiedGoldConfig, "evaluate", evaluate)
    bounds = config.bounds(config.local(candle.start).date())
    state = {}
    confirmed, executed = GoldPaper.step(state, candle, bounds, config, contract=TERMS,
                                        quote=Quote(candle.close,candle.close,candle.end))
    assert executed["kind"] == "Entry"
    assert executed["margin"] <= 10 and executed["initial_risk"] <= 400 * config.risk_fraction
    assert confirmed["signal_id"] == executed["signal_id"]
    assert paper_notice("unified_gold_event", confirmed).kind == Notice.CONFIRMED
    assert paper_notice("unified_gold_event", executed).kind == (Notice.LONG_OPENED if side == 1 else Notice.SHORT_OPENED)
    assert not GoldPaper.step(state, candle, bounds, config, contract=TERMS)
    blocked = GoldPaper.step({}, candle, bounds, config, eligible=False, contract=TERMS)
    assert blocked[-1]["reason_code"] == "STALE_SIGNAL"
    unavailable = GoldPaper.step({}, candle, bounds, config, contract=TERMS)
    assert unavailable[-1]["reason_code"] == "MARKET_UNAVAILABLE"
    stale = GoldPaper.step({}, candle, bounds, config, contract=TERMS,
                           quote=Quote(candle.close,candle.close,candle.end-1))
    assert stale[-1]["reason_code"] == "STALE_MARKET_QUOTE"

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
            notice=lambda *args, **kwargs: notices.append(kwargs["details"]))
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
        assert len(notices) == 1 and notices[0]["active_sessions"][0]["status"] == "Finalized"


@pytest.mark.parametrize("side", (1, -1))
def test_recovery_candle_stop_precedes_target_and_prefill_funding_is_ignored(side):
    config = UnifiedGoldConfig(fee_bps=0, spread_bps=0, slippage_bps=0)
    candle = Candle(UTC, MINUTE, 100-side*3, 105, 95, 100, 10)
    bounds = config.bounds(config.local(UTC).date())
    state = dict(cursor=UTC, position=dict(side=side, fill=100, stop=100-side*2,
                 target=100+side*2, opened_at=UTC+1000, costs=config.model_dump(),
                 quantity=1, entry_id="open", trade_pnl=0, partial=False))
    events = GoldPaper.step(state, candle, bounds, config, funding=((UTC, 100, .01),))
    exit_event, = [event for event in events if event["kind"]=="Stop"]
    assert exit_event["kind"] == "Stop"
    assert exit_event["fill"] == candle.open
    assert exit_event["pnl"] == -3
    assert state["position"] is None
    assert state["realized"] == -3


def test_overlap_and_history_keep_independent_point_in_time_profiles(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from binocular import gold_runtime
    from binocular.api import app

    now = int(datetime(2026, 11, 30, 16, 52, tzinfo=timezone.utc).timestamp()*1000)
    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path/"history.sqlite"))
    monkeypatch.setattr(gold_runtime, "time", lambda: now/1000)
    with TestClient(app, base_url="http://localhost") as client:
        worker = app.state.unified
        config = worker.config
        windows = {w["name"]:w for w in config.windows(now) if w["start"]<=now<w["end"]}
        assert set(windows) == {"London", "New York"}
        worker.checkpoint["gold_sessions"] = {
            w["id"]:dict(valid=True, levels=dict(vah=110+index, val=90+index, poc=100+index))
            for index,w in enumerate(windows.values())
        }
        rows = []
        for index,win in enumerate(windows.values()):
            rows.append(dict(id=f"profile-{index}", time=win["freeze"], kind="Profile frozen", session=win["local_date"],
                session_id=win["id"], window=win, **worker.checkpoint["gold_sessions"][win["id"]]["levels"]))
            for number in range(35):
                rows.append(dict(id=f"signal-{index}-{number}", time=win["freeze"]+MINUTE+number,
                    kind="Confirmed", session=win["local_date"], session_id=win["id"], session_name=win["name"],
                    family="reversal", side=-1, execution_policy="MARKET"))
        worker.paper.commit(worker.checkpoint, rows)
        state = client.get("/api/gold/unified").json()
        active = {w["name"]:w["levels"] for w in state["calendar"]["sessions"] if w["active"]}
        assert active["London"] != active["New York"]
        params = {"session":"London", "family":"reversal", "side":-1, "policy":"MARKET", "limit":26}
        first = client.get("/api/gold/unified/history", params=params).json()
        second = client.get("/api/gold/unified/history", params={**params,"before":first["next_before"]}).json()
        history = first["events"]+second["events"]
        assert len({row["id"] for row in history}) == 35
        assert all(row["levels"]==active["London"] and row["profile_available_at"]<row["time"] for row in history)
    with TestClient(app, base_url="http://localhost") as client:
        result = client.get("/api/gold/unified/history/detail", params={"id":"signal-0-0"})
        assert result.status_code == 200 and result.json()[0]["kind"] == "Confirmed"
