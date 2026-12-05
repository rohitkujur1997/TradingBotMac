import pytest
from datetime import datetime, time, timezone
import json

from fastapi.testclient import TestClient

from binocular.api import app
from binocular.domain import Candle
from binocular.entry import Quote
from binocular.gold import MINUTE
from binocular.gold_unified import SessionWindow, UnifiedGoldConfig, paper_quantity
from binocular.paper import GoldPaper


TERMS = dict(precision=4, minimum="0.0006", notional="2")


def stamp(value):
    return int(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp() * 1000)


def test_session_dst_and_overnight_identity():
    ny = SessionWindow(name="New York", opens=time(9, 30), closes=time(16))
    for day, starts in (("2026-03-06", "14:30"), ("2026-03-09", "13:30")):
        session = list(ny.occurrences(stamp(day + "T16:00")))[1]
        assert session["start"] == stamp(day + "T" + starts)
        assert session["freeze"] - session["start"] == 60 * MINUTE
    sydney = SessionWindow(name="Sydney", opens=time(22), closes=time(3))
    prior = list(sydney.occurrences(stamp("2026-07-13T16:00")))[0]
    assert prior["start"] < stamp("2026-07-13T16:00") < prior["end"]
    assert prior["end"] - prior["start"] == 300 * MINUTE
    assert not prior["closed"]


def scenario(missing=None):
    config = UnifiedGoldConfig(sessions=(SessionWindow(name="London", opens=time(8), closes=time(10),
                                                       opening_minutes=15),))
    opened = stamp("2026-01-12T08:00")
    bounds = config.bounds(config.local(opened).date())
    state, events = {}, []
    for offset in range(120):
        if offset == missing:
            continue
        price = 100 if offset < 15 else 103 if offset < 30 else 104 if offset < 35 else 100.2
        radius = .1 if offset >= 35 else 1
        bar = Candle(opened + offset * MINUTE, MINUTE, price, price + radius, price - radius, price, 20)
        events += GoldPaper.step(state, bar, bounds, config, contract=TERMS,
                                 quote=Quote.historical(bar.close,bar.end,config.spread_bps))
        if offset == 34:
            state = json.loads(json.dumps(state))
        assert not GoldPaper.step(state, bar, bounds, config, contract=TERMS)
    return opened, state, events


def test_frozen_profile_breakout_recovery_and_early_exit():
    opened, state, events = scenario()
    frozen, = [event for event in events if event["kind"] == "Profile frozen"]
    entry, = [event for event in events if event["kind"] == "Entry"]
    exit_, = [event for event in events if event["kind"] == "Early exit"]
    assert frozen["time"] == opened + 15 * MINUTE
    assert entry["time"] == opened + 35 * MINUTE
    assert entry["family"] == "breakout" and entry["session_name"] == "London"
    assert exit_["entry_id"] == entry["id"]
    assert state["position"] is None
    assert state["gold_references"][0]["id"] == frozen["session_id"]


def test_gap_disqualifies_session_and_paper_size_rounds_down():
    _, state, events = scenario(missing=2)
    assert not state["gold_references"]
    assert not any(event["kind"] in ("Profile frozen", "Entry") for event in events)
    assert paper_quantity(.00059, 3660, TERMS) == 0
    assert paper_quantity(.000699, 3660, TERMS) == .0006


def test_unified_api_defaults_to_paused_and_exact_contract(monkeypatch, tmp_path):
    monkeypatch.setenv("BINOCULAR_DB", str(tmp_path / "paper.sqlite"))
    with TestClient(app, base_url="http://localhost") as client:
        info = client.get("/api/gold/unified").json()
        assert not info["enabled"]
        assert info["config"]["symbol"] == "NCCOGOLD2USD-USDT"
        assert len(info["calendar"]["sessions"]) == 4
        assert client.post("/api/portfolios/gold_ny_breakout/start", json={}).status_code == 409
        info["config"]["symbol"] = "XAU-USDT"
        assert client.put("/api/gold/unified", json={"config": info["config"], "enabled": False}).status_code == 422


def test_reversal_requires_follow_through_back_inside_value():
    config = UnifiedGoldConfig()
    close = stamp("2026-01-12T09:05")
    bar = Candle(close - MINUTE, MINUTE, 106, 107, 105, 106, 20)
    previous = dict(side=-1, family="reversal", boundary=110, extreme=111, close=108, expires=close)
    levels = dict(val=90, vah=110, poc=100)
    assert config.confirm(dict(levels=levels, pending=previous), [None] * 5, bar, [2] * 14) == dict(
        side=-1, stop=111.5, target=100, family="reversal", boundary=110)
    assert config.confirm(dict(levels=levels, pending={**previous, "close": 104}),
                          [None] * 5, bar, [2] * 14) is None


def test_daily_loss_lockout_survives_serialization_and_rolls_at_utc_midnight():
    config = UnifiedGoldConfig()
    start = stamp("2026-01-12T12:00")
    state = {}
    bar = Candle(start, MINUTE, 100, 101, 99, 100, 2)
    bounds = config.bounds(config.local(start).date())
    GoldPaper.step(state, bar, bounds, config, contract=TERMS)
    state["position"] = dict(side=1, stop=99, target=110, fill=100, quantity=1, partial=False,
                             costs=config.model_dump(), entry_id="test-risk", trade_pnl=0)
    crash_gap = Candle(bar.end, MINUTE, 85, 85, 85, 85, 2)
    events = GoldPaper.step(state, crash_gap, bounds, config, contract=TERMS)
    assert any(row["kind"] == "Daily loss lockout" for row in events)
    resumed = json.loads(json.dumps(state))
    later = Candle(crash_gap.end, MINUTE, 85, 86, 84, 85, 2)
    GoldPaper.step(resumed, later, bounds, config, contract=TERMS)
    assert resumed["daily_locked"]
    midnight = stamp("2026-01-13T00:00")
    first = Candle(midnight, MINUTE, 85, 86, 84, 85, 2)
    GoldPaper.step(resumed, first, config.bounds(config.local(midnight).date()), config, contract=TERMS)
    assert not resumed.get("daily_locked")
    assert resumed["day_open_equity"] < 1000


@pytest.mark.parametrize("policy", ["LEGACY", "MARKET", "LIMIT", "SMART_HYBRID"])
def test_worker_reconciles_existing_paper_position_after_restart(monkeypatch, tmp_path, policy):
    import asyncio
    from types import SimpleNamespace
    from binocular import gold_runtime
    from binocular.persistence import database_session

    opened = stamp("2026-01-12T08:00")
    config = UnifiedGoldConfig(sessions=(SessionWindow(name="London", opens=time(8), closes=time(10),
                                                       opening_minutes=15),))
    now = opened + 35 * MINUTE + 1000
    bars = []
    for offset in range(-480, 40):
        price = 100 if offset < 15 else 103 if offset < 30 else 104 if offset < 35 else 100.2
        radius = .1 if offset >= 35 else 1
        bars.append(Candle(opened + offset * MINUTE, MINUTE, price, price + radius, price - radius, price, 20))

    class Exchange:
        async def time(self):
            return now

        async def contracts(self):
            return [dict(symbol=config.symbol, status=1, apiStateOpen="true",
                         quantityPrecision=4, tradeMinQuantity=.0006, tradeMinUSDT=2)]

        async def candles(self, symbol, interval, limit, startTime, endTime):
            assert (symbol, interval) == (config.symbol, "1m")
            return [row for row in bars if startTime <= row.start <= endTime][:limit]

        async def entry_quote(self, _):
            from binocular.entry import Quote
            return Quote(103.98, 103.99, now, 50, 50)

        async def funding(self, *_):
            return []

    monkeypatch.setattr(gold_runtime, "time", lambda: now / 1000)
    with database_session(tmp_path / "worker.sqlite") as db:
        scanner = SimpleNamespace(exchange=Exchange(), database=db.driver_connection, stop=False,
                                  load=lambda key: raw if key == "gold_unified" else None)
        raw = json.dumps({**config.model_dump(mode="json"), "breakout_execution": policy,
                          "reversal_execution": "LIMIT", "max_entry_age_ms": 120000,
                          "max_confirmation_age_ms": 60000})
        with db.driver_connection:
            db.driver_connection.execute("INSERT INTO settings VALUES ('gold_unified',?)", (raw,))
        socket = SimpleNamespace(attach=lambda *_: None)
        worker = gold_runtime.GoldRuntime(scanner, socket, UnifiedGoldConfig)
        saved = json.loads(db.driver_connection.execute("SELECT value FROM settings WHERE key='gold_unified'").fetchone()[0])
        assert not {"breakout_execution", "reversal_execution", "max_entry_age_ms",
                    "max_confirmation_age_ms"} & saved.keys()
        assert saved["sessions"] == config.model_dump(mode="json")["sessions"]
        asyncio.run(worker.reconcile())
        asyncio.run(worker.reconcile())
        assert worker.checkpoint["position"]
        legacy_config = {**worker.checkpoint["config"], "max_confirmation_age_ms": 60000}
        worker.paper.commit({**worker.checkpoint, "config": legacy_config})
        restored = gold_runtime.GoldRuntime(scanner, socket, UnifiedGoldConfig)
        now = opened + 40 * MINUTE + 1000
        asyncio.run(restored.reconcile())
        asyncio.run(restored.reconcile())
        assert restored.checkpoint["position"] is None
        fill, = [event for event in restored.paper.events() if event["kind"] == "Entry"]
        assert fill["execution_type"] == fill["execution_policy"] == "MARKET"
        assert not any(event["kind"] == "Entry pending" for event in restored.paper.events())
        assert [event["kind"] for event in restored.paper.events()].count("Early exit") == 1


def test_active_wallet_totals_exclude_archived_cash_and_keep_history(monkeypatch, tmp_path):
    from binocular.persistence import database_session

    path = tmp_path / "wallets.sqlite"
    monkeypatch.setenv("BINOCULAR_DB", str(path))
    with database_session(path) as connection:
        with connection.driver_connection as db:
            for table in ("gold", "ny_gold"):
                db.execute(f"INSERT INTO {table}_state VALUES (1, ?)", ('{"start_balance":5000,"realized":-40}',))
                event = dict(id=table, time=1, kind="Target", pnl=35, trade_pnl=35)
                db.execute(f"INSERT INTO {table}_event VALUES (?,?,?,?)", (table, "2026-01-12", 1, json.dumps(event)))
            db.execute("INSERT INTO settings VALUES ('gold_enabled','true')")
    with TestClient(app, base_url="http://localhost") as client:
        dashboard = client.get("/api/portfolios").json()
        state = client.get("/api/state").json()
        assert state["combined"] == dashboard["combined"]
        assert dashboard["combined"]["equity"] == 2000
        assert dashboard["combined"]["realized"] == 0
        assert dashboard["combined"]["available_balance"] == 2000
        assert dashboard["combined"]["margin_used"] == 0
        activity = client.get("/api/portfolios?include_activity=true&include_ledger=true").json()
        assert activity["equity_history"] == [2000]
        assert activity["recent_events"] == activity["ledger"] == []
        assert {item["id"] for item in dashboard["portfolios"]} == {"binocular", "gold_unified"}
        archive = client.get("/api/portfolios/archive/gold").json()
        assert all(item["account"]["balance"] == 4960 for item in archive)
        assert {item["orders"][0]["id"] for item in archive} == {"gold", "ny_gold"}
        assert all(not item["running"] for item in archive)
        assert not client.app.state.gold.socket.clients
        assert all(not row["orders"] for row in client.get("/api/portfolios/archive/gold?offset=1").json())
        assert client.post("/api/portfolios/gold_asian_reversal/start", json={}).status_code == 409


def test_visual_replay_matches_execution_and_links_profile_signal_and_trade():
    from binocular.replay import replay_gold

    opened = stamp("2026-01-12T08:00")
    config = UnifiedGoldConfig(sessions=(SessionWindow(name="London", opens=time(8), closes=time(10),
                                                       opening_minutes=15),))
    rows = []
    for offset in range(120):
        price = 100 if offset < 15 else 103 if offset < 30 else 104 if offset < 35 else 100.2
        radius = .1 if offset >= 35 else 1
        rows.append(Candle(opened+offset*MINUTE, MINUTE, 104 if offset==35 else price,
                           104 if offset==35 else price+radius, price-radius, price, 20))
    params = dict(start=opened, end=rows[-1].end, contract=TERMS)
    run = replay_gold(rows, config, **params, visual=True)
    assert run == replay_gold(rows, config, **params, visual=True)
    baseline = replay_gold(rows, config, **params)
    assert run["equity_curve"] == baseline["equity_curve"]
    assert run["closed_trades"] == baseline["closed_trades"] == 1
    profile, = [event for event in run["events"] if event["kind"] == "Profile frozen"]
    setup, = [event for event in run["events"] if event["kind"] == "Candidate"]
    fill, = [event for event in run["events"] if event["kind"] == "Entry"]
    exit_, = [event for event in run["events"] if event["kind"] == "Early exit"]
    assert profile["time"] == opened + 15 * MINUTE < setup["time"]
    assert setup["levels"] == {key: profile[key] for key in ("val", "vah", "poc")}
    assert fill["signal_id"] == setup["signal_id"]
    assert exit_["entry_id"] == fill["id"]
    assert fill["stop"] < fill["fill"] < fill["target"]
    assert run["breakdown"][0]["entries"] == 1
    live, live_state = [], {}
    for index, bar in enumerate(rows):
        executable = rows[index+1].open if index+1 < len(rows) else bar.close
        live.extend(GoldPaper.step(live_state, bar, config.bounds(config.local(bar.start).date()),
                    config, contract=TERMS, quote=Quote.historical(executable, bar.end, config.spread_bps)))
    types = {"Session started", "Analysis started", "Developing profile", "Profile frozen", "Profile activated",
             "Profile validity ended", "Session completed", "Candidate", "Confirmed", "Expired"}
    projection = lambda events: [
        tuple(event.get(key) for key in ("kind", "time", "session_id", "session_local_date", "vah", "val", "poc",
                                         "stop", "target", "side", "family"))
        for event in events if event["kind"] in types
    ]
    assert projection(live) == projection(run["events"])
    live_fill, = [event for event in live if event["kind"] == "Entry"]
    assert live_fill["fill"] == fill["fill"]
    assert live_fill["initial_risk"] == fill["initial_risk"]
    assert live_state["realized"] == pytest.approx(run["net_pnl"])
    assert fill["observed_at"] == fill["time"] + MINUTE
    prefix = replay_gold(rows, config, **{**params, "end": setup["time"]}, visual=True)
    assert prefix["events"] == [event for event in run["events"] if event["time"] <= setup["time"]]
    assert prefix["equity_points"] == [point for point in run["equity_points"] if point["time"] <= setup["time"]]
    rejected = replay_gold(rows, config, **{**params, "contract": None}, visual=True)
    skip, = [event for event in rejected["events"] if event["kind"] == "Entry skipped"]
    assert skip["signal_id"] == setup["signal_id"]
    assert not any(event["kind"] == "Entry" for event in rejected["events"])


@pytest.mark.parametrize("mode", ["cross", "isolated"])
def test_gold_paper_collateral_funding_and_release(mode):
    config = UnifiedGoldConfig(starting_balance=400, margin_mode=mode, leverage=3,
                               fee_bps=0, slippage_bps=0, spread_bps=0)
    now = stamp("2026-01-12T14:01")
    position = dict(side=1, fill=100, stop=90, target=120, quantity=3, opened_at=now-MINUTE,
                    costs=config.model_dump(), partial=False, trade_pnl=0., entry_id="gold")
    state = dict(cursor=now, position=position, mark=100, start_balance=400)
    bounds = config.bounds(config.local(now).date())
    candle = Candle(now, MINUTE, 100, 101, 99, 100, 1)
    GoldPaper.step(state, candle, bounds, config, funding=((now, 100, .01),))
    account = GoldPaper.account(state, config)
    assert account["balance"] == 397
    assert account["reserved_margin"] == (97 if mode == "isolated" else 100)
    assert account["position_collateral_equity"] == (97 if mode == "isolated" else 397)
    assert account["unallocated_wallet_balance"] + account["reserved_margin"] == 397
    close = Candle(candle.end, MINUTE, 100, 120, 99, 110, 1)
    GoldPaper.step(state, close, bounds, config)
    closed = GoldPaper.account(state, config)
    assert closed["balance"] == closed["unallocated_wallet_balance"] == 457
    assert closed["reserved_margin"] == 0
    assert closed["funding_pnl"] == -3


@pytest.mark.parametrize("leverage", [1, 3, 75])
def test_gold_market_margin_and_trade_loss_budgets_are_independent(leverage, monkeypatch):
    config = UnifiedGoldConfig(starting_balance=400, max_margin_usdt=100, leverage=leverage,
                               fee_bps=0, slippage_bps=0, spread_bps=0)
    now = stamp("2026-01-12T14:01")
    window = next(w for w in config.all_session_windows(now) if w["name"] == "London" and w["start"] <= now < w["end"])
    signal = dict(session_id=window["id"], session_name="London", family="breakout",
                  side=1, stop=99, target=102)
    monkeypatch.setattr(UnifiedGoldConfig,"evaluate",lambda *_:(
        [dict(kind="Confirmed",price=100,**signal)],dict(signal)))
    bar = Candle(now, MINUTE, 100, 101, 99, 100, 1)
    events = GoldPaper.step({}, bar, config.bounds(config.local(now).date()), config, contract=TERMS,
                            quote=Quote(100,100,bar.end))
    fill, = [event for event in events if event["kind"]=="Entry"]
    assert fill["quantity"] == 1
    assert fill["initial_risk"] == 1
    assert fill["margin"] == pytest.approx(100/leverage)


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize("enforce", [False, True])
@pytest.mark.parametrize("stop, target, blocked", [
    (99, 101, None), (99, 100.05, "NONPOSITIVE_NET_REWARD"),
    (99, 99, "INVALID_TARGET_DIRECTION"), (101, 102, "INVALID_STOP_DIRECTION"),
])
def test_optional_gold_net_rr_only_changes_the_minimum_gate(monkeypatch, historical, enforce, stop, target, blocked):
    config = UnifiedGoldConfig(enforce_min_net_rr=enforce, require_positive_net_reward=True,
                               fee_bps=5, spread_bps=0, slippage_bps=0)
    # Gold loads the saved JSON after restart and old rows omit the new field.
    assert UnifiedGoldConfig.model_validate_json(config.model_dump_json()).enforce_min_net_rr is enforce
    assert UnifiedGoldConfig.model_validate_json('{"min_reward_risk":1.25}').enforce_min_net_rr is False
    now = stamp("2026-01-12T14:01")
    window = next(w for w in config.all_session_windows(now) if w["name"] == "London" and w["start"] <= now < w["end"])
    signal = dict(session_id=window["id"], session_name="London", family="breakout",
                  side=1, stop=stop, target=target)
    first = Candle(now, MINUTE, 100, 100, 100, 100, 1)
    second = Candle(first.end, MINUTE, 100, 100, 100, 100, 1)
    monkeypatch.setattr(UnifiedGoldConfig, "evaluate", lambda self, state, bar, contiguous:
        ([dict(kind="Confirmed", price=100, **signal)], dict(signal)) if bar == first else ([], None))
    state = {}
    bounds = config.bounds(config.local(now).date())
    events = GoldPaper.step(state, first, bounds, config, contract=TERMS,
                            quote=Quote(100, 100, first.end), historical=historical)
    if historical:
        events += GoldPaper.step(state, second, bounds, config, contract=TERMS, historical=True)
    decision, = [event for event in events if event["kind"] in ("Entry", "Entry skipped")]
    expected = blocked or ("NET_RR_BELOW_MINIMUM" if enforce else None)
    assert decision.get("reason_code") == expected
    diagnostics = decision["diagnostics"]
    assert diagnostics["enforce_min_net_rr"] is enforce
    assert diagnostics["evaluated_entry"] == 100
    if stop < 100:
        assert diagnostics["gross_rr"] == pytest.approx(target-100)
        assert diagnostics["net_rr"] < config.min_reward_risk
    else:
        assert diagnostics["gross_rr"] is None
    if expected is None:
        assert decision["execution_type"] == "MARKET"
        assert decision["fee"] > 0
        from binocular.notification_formatters import mac_gold_notification, telegram_gold_text
        assert all(token in mac_gold_notification(decision)[2] for token in ("Entry", "SL", "TP", "Gross R:R", "Net R:R"))
        assert all(token in telegram_gold_text(decision) for token in ("Entry", "Stop Loss", "Take Profit", "Gross R:R", "Net R:R"))
        next_time = second.end if historical else first.end
        exit_bar = Candle(next_time, MINUTE, 100, 101, 100, 101, 1)
        closed, = [event for event in GoldPaper.step(state, exit_bar, bounds, config, historical=historical)
                   if event["kind"] == "Target"]
        assert closed["diagnostics"] == diagnostics
        assert closed["entry_fill"] == 100 and closed["stop"] == 99 and closed["target"] == 101
    else:
        assert not state.get("position")


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize("checked, reason", [
    ("", None), ("require_positive_net_reward", "NONPOSITIVE_NET_REWARD"),
    ("enforce_session_risk_limit", "Session risk limit"), ("daily", "Daily loss lockout"),
])
def test_gold_optional_session_and_positive_reward_filters_preserve_account_limits(monkeypatch, historical, checked, reason):
    config = UnifiedGoldConfig(fee_bps=5, spread_bps=0, slippage_bps=0, max_trades=1)
    assert not config.enforce_min_net_rr and not config.enforce_session_risk_limit and not config.require_positive_net_reward
    if checked and checked != "daily":
        config = UnifiedGoldConfig.model_validate_json(config.model_copy(update={checked: True}).model_dump_json())
        assert getattr(config, checked)
    now = stamp("2026-01-12T14:01")
    window = next(w for w in config.all_session_windows(now) if w["name"] == "London" and w["start"] <= now < w["end"])
    signal = dict(session_id=window["id"], session_name="London", family="reversal",
                  side=1, stop=99, target=100.05)
    bar = Candle(now, MINUTE, 100, 100, 100, 100, 1)
    monkeypatch.setattr(UnifiedGoldConfig, "evaluate", lambda self, state, candle, contiguous:
        ([dict(kind="Confirmed", price=100, **signal)], dict(signal)) if candle == bar else ([], None))
    bounds = config.bounds(config.local(now).date())
    state = {}
    GoldPaper.step(state, Candle(now-MINUTE, MINUTE, 100, 100, 100, 100, 1), bounds, config)
    state["trades"] = config.max_trades
    if checked == "daily":
        state.update(daily=-100, daily_locked=True)
    events = GoldPaper.step(state, bar, bounds, config, contract=TERMS,
                            quote=Quote(100,100,bar.end), historical=historical)
    if historical:
        events += GoldPaper.step(state, Candle(bar.end, MINUTE, 100, 100, 100, 100, 1),
                                 bounds, config, contract=TERMS, historical=True)
    result, = [event for event in events if event["kind"] in ("Entry", "Entry skipped")]
    if reason:
        assert result["kind"] == "Entry skipped"
        assert reason in (result.get("reason_code"), result.get("reason"))
    else:
        assert result["execution_type"] == "MARKET"
        assert result["diagnostics"]["net_reward"] < 0
        assert set(result["diagnostics"]["bypassed_entry_filters"]) == {
            "Minimum net R:R", "Positive net reward", "Session trade count limit"}
        assert result["pnl"] == -result["fee"]


@pytest.mark.parametrize("historical", [False, True])
@pytest.mark.parametrize("side,family", [(1, "breakout"), (-1, "reversal")])
@pytest.mark.parametrize("distance", [1.3, 2.5])
def test_gold_crossed_target_is_repriced_only_inside_original_setup(monkeypatch, historical, side, family, distance):
    config = UnifiedGoldConfig(fee_bps=0, spread_bps=0, slippage_bps=0)
    now = stamp("2026-01-12T14:01")
    window = next(w for w in config.all_session_windows(now) if w["name"] == "London" and w["start"] <= now < w["end"])
    original_target = 100 + side
    stop = 100 - side
    signal = dict(session_id=window["id"], session_name="London", family=family, side=side,
                  stop=stop, target=original_target, boundary=100-2*side,
                  levels=dict(vah=103, val=97, poc=original_target))
    bar = Candle(now, MINUTE, 100, 100, 100, 100, 1)
    fill = 100 + side * distance
    monkeypatch.setattr(UnifiedGoldConfig, "evaluate", lambda self, state, candle, contiguous:
        ([dict(kind="Confirmed", price=100, **signal)], dict(signal)) if candle == bar else ([], None))
    bounds = config.bounds(config.local(now).date())
    state = {}
    events = GoldPaper.step(state, bar, bounds, config, contract=TERMS,
                            quote=Quote(fill,fill,bar.end), historical=historical)
    if historical:
        events += GoldPaper.step(state, Candle(bar.end, MINUTE, fill, fill, fill, fill, 1),
                                 bounds, config, contract=TERMS, historical=True)
    event, = [event for event in events if event["kind"] in ("Entry", "Entry skipped")]
    if distance > 2:
        assert event["reason_code"] == "INVALID_TARGET_DIRECTION"
        assert "one original risk distance" in event["detail"]
        assert not state.get("position")
        return
    assert event["execution_type"] == "MARKET"
    assert side*(event["target"]-fill)>0
    assert event["stop"] == stop
    assert event["diagnostics"]["original_target"] == original_target
    assert event["diagnostics"]["adjusted_target"] == event["target"] == state["position"]["target"]
    assert event["diagnostics"]["target_adjustment_reason"]
    if family == "reversal":
        assert signal["levels"]["val"] <= event["target"] <= signal["levels"]["vah"]


@pytest.mark.parametrize("case, open_price, stop, expected", [
    ("isolated", 100, 95, "Liquidation"),
    ("isolated", 100, 99, "Stop"),
    ("isolated", 97, 99, "Liquidation"),
    ("cross", 100, 95, "Stop"),
])
def test_gold_high_leverage_liquidation_and_stop_order(case, open_price, stop, expected):
    config = UnifiedGoldConfig(starting_balance=400, margin_mode=case, leverage=75,
                               fee_bps=0, slippage_bps=0, spread_bps=0)
    now = stamp("2026-01-12T14:01")
    position = dict(side=1, fill=100, stop=stop, target=120, quantity=10, opened_at=now-MINUTE,
                    costs=config.model_dump(), partial=False, trade_pnl=0., entry_id="gold",
                    liquidation_model="gold_lv1")
    state = dict(cursor=now, position=position, mark=100, start_balance=400)
    threshold = GoldPaper.account(state, config)["estimated_liquidation_price"]
    assert threshold == pytest.approx((100 - (100/75 if case == "isolated" else 40)) / .9995)
    bar = Candle(now, MINUTE, open_price, 101, 94, 98, 1)
    events = GoldPaper.step(state, bar, config.bounds(config.local(now).date()), config)
    close, = [event for event in events if event["kind"] in ("Stop", "Liquidation")]
    assert close["kind"] == expected
    assert close["fill"] == pytest.approx(min(open_price, threshold if expected == "Liquidation" else stop))
    assert state["position"] is None
