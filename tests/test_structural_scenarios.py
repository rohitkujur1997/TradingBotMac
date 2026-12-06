import asyncio
import json

from binocular.domain import Candle
from binocular.persistence import database_session
from binocular.scenario_service import ScenarioJournal, StructureService
from binocular.structural_scenarios import advance, build_plans, intersections, structural_context

MINUTE = 60_000


def bar(index, open_, high, low, close):
    return Candle(index*MINUTE, MINUTE, open_, high, low, close, 5)


def plan(rule="rejection", horizon=10*MINUTE):
    return dict(id=rule, symbol="BTC-USDT", interval="1m", role="primary", created=0, horizon=horizon,
                rule=rule, direction=1, decision_low=99, decision_high=101, invalidation=97,
                target=110, intermediate=106, atr=2)


def channel(kind, direction, slope, lower, upper):
    return dict(kind=kind, direction=direction, slope=slope, lower=lower, upper=upper, interval=MINUTE,
                start=0, confirmed=2*MINUTE, projected_at=15*MINUTE, touches=6, invalidated_at=None)


def test_intersection_requires_future_relevant_price_and_nonparallel_lines():
    major = channel("major", "descending", -1, 90, 112)
    minor = channel("minor", "ascending", 1, 100, 106)
    result = intersections([major,minor],[],{"poc":108},2*MINUTE,107,3,12*MINUTE)
    crossing = next(item for item in result if item["structures"]==["major resistance","minor support"])
    assert crossing["price"] == 106
    assert crossing["time"] == 6*MINUTE
    assert crossing["distance_atr"] == 1/3
    assert intersections([major], [], {"poc": 80}, 2*MINUTE, 107, 3, 12*MINUTE) == []
    codes = [item["code"] for item in structural_context([major,minor],[],[bar(1,105,108,103,106)],3)]
    assert "bearish_recovery" in codes and "converging" in codes


def test_plan_ids_ignore_poll_time_and_require_evidence_for_alternative():
    geometry = channel("major", "ascending", .15, 98, 112)
    first = build_plans("BTC-USDT","1m",[geometry],[],2*MINUTE,104,2)
    assert [item["role"] for item in first] == ["primary"]
    second = build_plans("BTC-USDT","1m",[geometry],[dict(valid=True,side="support",lower=92,upper=93)],
                         3*MINUTE,105,2)
    assert [item["role"] for item in second] == ["primary","alternative"]
    assert first[0]["id"] == second[0]["id"] and first[0]["created"] != second[0]["created"]


def test_rejection_follow_through_and_stop_before_target_with_no_post_stop_outcome():
    spec = plan()
    state = dict(state="Developing",last_bar=0)
    state, event = advance(spec,state,bar(0,100,103,99,102))
    assert event["state"] == "Rejection detected"
    assert advance(spec,state,bar(0,100,103,99,102)) == (state,None)
    state, event = advance(spec,state,bar(1,102,104,101,103))
    assert event["state"] == "Confirmed" and not state["signal"]["executable"]
    state, event = advance(spec,state,bar(2,103,108,102,106))
    assert event is None and state["mfe"] == 5 and state["intermediate_reached"] == 3*MINUTE
    state, event = advance(spec,state,bar(3,105,111,96,108))
    assert event["state"] == "Invalidated" and state["mfe"] == 5
    assert advance(spec,state,bar(4,108,112,105,110)) == (state,None)


def test_breakout_requires_later_retest_and_gap_cannot_confirm():
    spec = plan("breakout_retest")
    state, event = advance(spec,dict(state="Developing",last_bar=0),bar(0,100,104,99,103))
    assert event["state"] == "Breakout detected"
    assert advance(spec,state,bar(2,103,105,100,104)) == (state,None)
    state, event = advance(spec,state,bar(1,103,104,102,103))
    assert event["state"] == "Awaiting retest"
    state, event = advance(spec,state,bar(2,103,105,100,104))
    assert event["state"] == "Confirmed"
    assert state["confirmed_at"] == 3*MINUTE


def test_journal_preserves_plan_after_restart_and_records_horizon_gap(tmp_path):
    path = tmp_path/"scenarios.sqlite"
    spec = plan(horizon=3*MINUTE)
    with database_session(path) as connection:
        journal=ScenarioJournal(connection.driver_connection)
        journal.record([spec])
        journal.update(spec["symbol"],spec["interval"],[bar(0,100,103,99,102)],MINUTE)
    with database_session(path) as connection:
        journal=ScenarioJournal(connection.driver_connection)
        journal.record([dict(spec,trigger=150,created=MINUTE)])
        journal.update(spec["symbol"],spec["interval"],[bar(2,105,111,98,108)],3*MINUTE)
        saved = journal.snapshot(spec["symbol"],spec["interval"],history=True)[0]
        assert saved["created"] == 0 and "trigger" not in saved
        assert [item["state"] for item in saved["transitions"]] == ["Developing","Rejection detected","Expired"]
        assert "missing" in saved["transitions"][-1]["reason"]
        assert not journal.active_frames()
        raw, = connection.driver_connection.execute("SELECT plan FROM structural_scenario").fetchone()
        assert json.loads(raw) == spec


def test_shared_snapshot_does_not_refit_or_record_again_within_same_close(tmp_path):
    async def run(connection):
        from binocular.channel_geometry import ChannelSettings
        calls = []
        async def history(symbol, interval, now, count):
            calls.append(now)
            return [bar(0,100,101,99,100)]
        service = StructureService(None, connection, history, lambda *_: None)
        args=("BTC-USDT","1m")
        await asyncio.gather(
            service.snapshot(*args,MINUTE+500,3,ChannelSettings()),
            service.snapshot(*args,MINUTE+2000,3,ChannelSettings()),
        )
        assert len(calls) == 1

    with database_session(tmp_path/"scenarios.sqlite") as connection:
        asyncio.run(run(connection.driver_connection))


def test_countertrend_recovery_requires_break_of_minor_support_after_rejection():
    major = channel("major","descending",-.1,90,110)
    minor = channel("minor","ascending",.1,103,109)
    result = build_plans("BTC-USDT","1m",[major,minor],[],2*MINUTE,106,2)
    primary, = result
    assert primary["direction"] == -1
    assert primary["confirmation_line"]["boundary"] == "support"
    next_primary, = build_plans("BTC-USDT","1m",[major,minor],[],3*MINUTE,106,2)
    assert next_primary["id"] == primary["id"]
    state, event = advance(primary,dict(state="Developing",last_bar=2*MINUTE),
                           bar(2,109.5,110,106,107))
    assert event["state"] == "Rejection detected"
    state, event = advance(primary,state,bar(3,107,108,105,106))
    assert event is None and state["state"] == "Rejection detected"
    state, event = advance(primary,state,bar(4,106,106,102,103))
    assert event["state"] == "Confirmed"


def test_replay_is_deterministic_and_evaluates_only_requested_tail():
    from math import pi, sin
    from binocular.channel_geometry import ChannelSettings
    from binocular.scenario_service import replay_scenarios

    candles = []
    for index in range(180):
        price = 100 + .02 * index + 3 * sin(index * 2 * pi / 24)
        candles.append(bar(index,price,price+.25,price-.25,price))
    args = "BTC-USDT","1m",candles,3,ChannelSettings(),24
    first = replay_scenarios(*args)
    assert first == replay_scenarios(*args)
    assert first["execution"] == "analysis_only"
    assert first["scenarios"] >= 1
    assert first["bars"] == 24 and first["start"] == candles[-24].start
