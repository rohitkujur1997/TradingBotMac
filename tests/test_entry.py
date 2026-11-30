import sqlite3

import pytest

from binocular.entry import EntryProtection, Quote, decide_entry
from binocular.paper import Paper, Risk
from binocular.strategy import Config


def decide(quote, **overrides):
    params = dict(now=1000, confirmed=900, side=1, intended=100, stop=98, target=105,
                  slippage_bps=2, fee_bps=5, exit_adverse=.0002, boundary=99)
    return decide_entry("MARKET", quote, **{**params, **overrides})


@pytest.mark.parametrize(("side", "bid", "ask", "expected"), [
    (1, 99.96, 99.97, 99.97 * 1.0002),
    (-1, 100.03, 100.04, 100.03 * .9998),
])
def test_market_uses_executable_side(side, bid, ask, expected):
    result, reason = decide(Quote(bid, ask, 1000), side=side, stop=100-2*side,
                            target=100+5*side, boundary=100-side)
    assert reason is None
    assert result.price == pytest.approx(expected)


@pytest.mark.parametrize(("quote", "overrides", "expected"), [
    (Quote(100.49, 100.50, 1000), {}, "Adverse entry deviation too high"),
    (Quote(98.90, 98.91, 1000), {}, "Signal invalidated at executable quote"),
    (Quote(100, 100.01, 800), {}, "Executable quote is stale"),
    (Quote(99.90, 100.10, 1000), {}, "Spread too high"),
    (Quote(100, 100.01, 1000), {"slippage_bps": 6}, "Estimated slippage too high"),
    (Quote(100, 100.01, 1000), {"target": 100.08}, "Net reward-to-risk below execution minimum"),
    (Quote(100, 100.01, 1000), {"now": 125000}, "Signal expired"),
])
def test_execution_rejections(quote, overrides, expected):
    assert decide(quote, **overrides) == (None, expected)


def test_pending_is_restored_and_uses_next_open_with_updated_size(tmp_path):
    path = tmp_path / "paper.sqlite"
    db = sqlite3.connect(path)
    risk = Risk(entry_policy="SMART_HYBRID")
    config = Config()
    contract = dict(quantityPrecision=4, tradeMinQuantity=.0001, tradeMinUSDT=1)
    confirmation = dict(start=0, interval=60000, open=100, high=101, low=99, close=100)
    event = dict(state="LONG", time=0, price=100,
                 signal=dict(side=1, price=100, time=0, stop=99, targets=[103, 105, 107]))
    symbol = "BTC-USDT"
    paper = Paper(db, risk)
    paper.process_candle(symbol, "1m", confirmation, event, 60000, contract, config, allow_entry=True, historical=True)
    assert not paper.position(symbol)
    db.close()
    db = sqlite3.connect(path)
    paper = Paper(db, risk)
    next_bar = dict(start=60000, interval=60000, open=99.8, high=101, low=99.7, close=100.8)
    paper.process_candle(symbol, "1m", next_bar, None, 120000, contract, config, allow_entry=True, historical=True)
    paper.process_candle(symbol, "1m", next_bar, None, 120000, contract, config, allow_entry=True, historical=True)
    entry, = paper.orders()
    assert entry["execution_type"] == "MARKET"
    assert entry["fill_price"] == pytest.approx(99.8 * 1.0002)
    assert entry["time"] == 60000
    assert entry["active_risk"] <= risk.cash_risk
    assert entry["fill_price"] != next_bar["close"]
    assert db.execute("SELECT COUNT(*) FROM paper_entry_pending").fetchone()[0] == 0
    db.close()


def test_hybrid_waits_on_late_price_then_uses_intended_limit():
    params = dict(now=1000, confirmed=900, side=1, intended=100, stop=98, target=105,
                  slippage_bps=2, fee_bps=5, exit_adverse=.0002, protection=EntryProtection())
    assert decide_entry("SMART_HYBRID", Quote(100.2,100.21,1000), **params)[1] == "Adverse entry deviation too high"
    result, reason = decide_entry("SMART_HYBRID", Quote(99.98,99.99,1000), **params, waiting=True)
    assert reason is None
    assert result.kind == "LIMIT"
    assert result.price == 100


def test_public_book_ticker_normalizes_exact_contract_response():
    import asyncio
    from unittest.mock import AsyncMock
    from binocular.bingx import PublicBingX

    public = PublicBingX(None)
    public.get = AsyncMock(return_value={"book_ticker": {
        "symbol": "NCCOGOLD2USD-USDT", "bid_price": 3662.34, "ask_price": 3662.35,
        "bid_qty": 60.934, "ask_qty": 32.5305, "time": 1796030367777,
    }})
    quote = asyncio.run(public.entry_quote("NCCOGOLD2USD-USDT"))
    assert (quote.bid, quote.ask, quote.ask_size) == (3662.34, 3662.35, 32.5305)
    with pytest.raises(ValueError, match="requested contract"):
        asyncio.run(public.entry_quote("BTC-USDT"))


def test_gold_market_replay_uses_open_and_preserves_strategy_levels():
    from datetime import datetime, time, timezone
    from binocular.domain import Candle
    from binocular.gold_unified import SessionWindow, UnifiedGoldConfig
    from binocular.replay import replay_gold

    minute = 60_000
    opened = int(datetime(2026, 1, 12, 8, tzinfo=timezone.utc).timestamp() * 1000)
    config = UnifiedGoldConfig(breakout_execution="MARKET", sessions=(
        SessionWindow(name="London", opens=time(8), closes=time(10), opening_minutes=15),
    ))
    candles = []
    for offset in range(40):
        price = 100 if offset < 15 else 103 if offset < 30 else 104
        opening = 103.96 if offset == 35 else price
        candles.append(Candle(opened + offset*minute, minute, opening, price+1, price-1, price, 20))
    args = dict(start=opened, contract=dict(precision=4, minimum="0.0006", notional="2"), visual=True)
    short = replay_gold(candles, config, end=candles[34].end, **args)
    assert not any(event["kind"] == "Entry" for event in short["events"])
    full = replay_gold(candles, config, end=candles[-1].end, **args)
    confirmation, = (event for event in full["events"] if event["kind"] == "Confirmed")
    entry, = (event for event in full["events"] if event["kind"] == "Entry")
    assert entry["signal_id"] == confirmation["signal_id"]
    assert entry["time"] == candles[35].start
    assert entry["fill"] == pytest.approx(103.96 * 1.0001 * 1.0002)
    assert (entry["stop"], entry["target"]) == (confirmation["stop"], confirmation["target"])
    assert entry["initial_risk"] <= config.starting_balance * config.risk_fraction


@pytest.mark.parametrize("side", (1, -1))
def test_reported_gold_distances_are_valid_before_costs(side):
    from binocular.entry import economics_rejection, entry_economics

    intended = 3663.55
    stop = intended - side * 2.50679
    target = intended + side * 3.816
    values = dict(side=side, intended=intended, stop=stop, target=target, min_net_rr=1.25)
    zero = entry_economics(**values, fill=intended, fee_rate=0, slip_bps=0, spread_bps=0)
    assert zero["gross_risk"] == pytest.approx(2.50679)
    assert zero["gross_reward"] == pytest.approx(3.816)
    assert economics_rejection(zero) is None
    fee_only = entry_economics(**values, fill=intended, fee_rate=.0005, slip_bps=0, spread_bps=0)
    assert fee_only["net_reward"] > 0
    assert economics_rejection(fee_only)[0] == "NET_RR_BELOW_MINIMUM"
    for adverse in (0, .3, -.3):
        cost = entry_economics(**values, fill=intended*(1+side*.0003)+side*adverse,
                               fee_rate=.0005, slip_bps=2, spread_bps=2)
        assert economics_rejection(cost)[0] == "NONPOSITIVE_NET_REWARD"
    for level, name in (("stop", "STOP"), ("target", "TARGET")):
        invalid = entry_economics(**{**values, level: intended}, fill=intended,
                                  fee_rate=0, slip_bps=0, spread_bps=0)
        assert economics_rejection(invalid)[0] == f"INVALID_{name}_DIRECTION"


def test_reported_short_rejection_matches_persisted_values():
    from binocular.entry import economics_rejection, entry_economics

    price = 3663.55
    result = entry_economics(side=-1, intended=price, fill=price*.9997, stop=3666.0567857142855,
                             target=3659.7340000000004, fee_rate=.0005, slip_bps=2, spread_bps=2,
                             min_net_rr=1.25)
    assert result["net_reward"] == pytest.approx(-2.0426266275999416)
    assert result["net_risk"] == pytest.approx(8.37047151887452)
    assert result["gross_reward"] - result["total_execution_cost"] == pytest.approx(result["net_reward"])
    assert economics_rejection(result)[0] == "NONPOSITIVE_NET_REWARD"


@pytest.mark.parametrize(("fee", "slip", "spread", "exit_kind"), [(5, 2, 2, None), (0, 0, 0, "Target"), (0, 0, 0, "Stop")])
def test_reported_signal_paper_ledger_and_notification_lifecycle(monkeypatch, tmp_path, fee, slip, spread, exit_kind):
    from binocular.domain import Candle
    from binocular.gold_unified import UnifiedGoldConfig
    from binocular.notifications import Notice, paper_notice
    from binocular.paper import GoldPaper
    from binocular.persistence import database_session

    price, stop, target = 3663.55, 3666.0567857142855, 3659.7340000000004
    timestamp = 1796031240000
    config = UnifiedGoldConfig(fee_bps=fee, slippage_bps=slip, spread_bps=spread, require_positive_net_reward=True)
    signal = dict(side=-1, stop=stop, target=target, family="reversal", boundary=3663.682,
                  session_id="London:1796025600000", session_name="London")
    def evaluate(_, state, candle, contiguous):
        if candle.start == timestamp:
            return [dict(kind="Confirmed", price=price, **signal)], dict(signal)
        return [], None
    monkeypatch.setattr(UnifiedGoldConfig, "evaluate", evaluate)
    terms = dict(precision=4, minimum="0.0006", notional="2")
    candle = Candle(timestamp, 60000, price, price+.2, price-.2, price, 100)
    bounds = config.bounds(config.local(timestamp).date())
    with database_session(tmp_path / "decision.sqlite") as db:
        ledger = GoldPaper(db.driver_connection, config.strategy_id)
        state = dict(market_symbol=config.symbol)
        events = GoldPaper.step(state, candle, bounds, config, contract=terms,
                                quote=Quote.historical(price,candle.end,spread))
        ledger.commit(state, events, candle=candle)
        confirmed, decision = events
        assert confirmed["signal_id"] == decision["signal_id"]
        assert confirmed["diagnostics"] == decision["diagnostics"]
        assert not GoldPaper.step(state, candle, bounds, config, contract=terms)
        if exit_kind is None:
            assert decision["reason_code"] == "NONPOSITIVE_NET_REWARD"
            assert ledger.load().get("position") is None
            assert GoldPaper.account(state, config)["balance"] == config.starting_balance
            notice = paper_notice("unified_gold_event", decision)
            assert notice.kind == Notice.REJECTED
            assert "no positive reward" in notice.text and "NONPOSITIVE_NET_REWARD" not in notice.text
        else:
            assert decision["kind"] == "Entry"
            row = dict(decision, symbol=config.symbol)
            assert paper_notice("unified_gold_event", row).kind == Notice.SHORT_OPENED
            restored = ledger.load()
            assert restored["position"]["entry_id"] == decision["id"]
            following = Candle(candle.end, 60000, price, stop+.1 if exit_kind=="Stop" else price+.1,
                               target-.1 if exit_kind=="Target" else price-.1, price, 100)
            exit_event, = GoldPaper.step(restored, following, bounds, config, contract=terms)
            ledger.commit(restored, [exit_event], candle=following)
            assert exit_event["kind"] == exit_kind
            assert paper_notice("unified_gold_event", dict(exit_event, symbol=config.symbol)).kind == (
                Notice.TAKE_PROFIT if exit_kind == "Target" else Notice.STOP_LOSS)
            assert ledger.load()["position"] is None
            balance = GoldPaper.account(restored, config)["balance"]
            assert (balance > config.starting_balance) == (exit_kind == "Target")


def test_reported_market_replay_hits_atr_cap_before_net_reward_check():
    from binocular.entry import economics_rejection, execution_reason_code

    diagnostics = {}
    result, reason = decide_entry(
        "MARKET", Quote.historical(3663.55, 1796031300000, 2),
        now=1796031300000, confirmed=1796031300000, side=-1, intended=3663.55,
        stop=3666.0567857142855, target=3659.7340000000004, boundary=3663.682,
        slippage_bps=2, fee_bps=5, exit_adverse=.0003, atr=1.5871428571428754,
        protection=EntryProtection(min_net_rr=1.25), diagnostics=diagnostics,
        diagnostic_cost_bps=(2, 2),
    )
    assert result is None
    assert execution_reason_code(reason) == "ENTRY_PRICE_DEVIATION"
    assert diagnostics["atr_deviation_cap"] == pytest.approx(.79357143)
    assert diagnostics["adverse_entry_deviation"] == pytest.approx(1.09899173)
    assert diagnostics["adverse_entry_deviation"] < diagnostics["price_deviation_cap"]
    assert economics_rejection(diagnostics)[0] == "NONPOSITIVE_NET_REWARD"


@pytest.mark.parametrize(("side", "price", "stop", "target", "risk", "reward"), [
    (-1, 3663.55, 3666.0567857142855, 3659.734, 8.370471518875, -2.0426266276),
    (1, 3667.15, 3663.343785714286, 3674.7624285714287, 9.670609885218, 1.738899770436),
    (-1, 3650.03, 3658.3126071428574, 3633.464785714286, 14.129282470962, 10.738420941926),
    (-1, 3647.05, 3653.934821428571, 3627.72525, 12.725610318437, 13.504932698713),
])
def test_recorded_gold_decisions(side, price, stop, target, risk, reward):
    from binocular.entry import entry_economics, economics_rejection
    result = entry_economics(side=side, intended=price, fill=price * (1+side*.0003), stop=stop, target=target,
                             fee_rate=.0005, slip_bps=2, spread_bps=2, min_net_rr=1.25)
    assert result["net_risk"] == pytest.approx(risk)
    assert result["net_reward"] == pytest.approx(reward)
    assert economics_rejection(result)[0] == ("NONPOSITIVE_NET_REWARD" if reward<=0 else "NET_RR_BELOW_MINIMUM")


def test_protective_limit_preserves_cost_floor_and_original_boundary():
    from binocular.entry import protective_limit, entry_economics, economics_rejection
    params = dict(side=-1, intended=3646.00, stop=3653.934821428571, target=3627.72525,
                  boundary=3648.52, fee_rate=.0005, exit_adverse=.0003, min_net_rr=1.25, price_precision=2)
    limit = protective_limit(**params)
    assert params["intended"] < limit < params["boundary"]
    cost = dict(side=-1, intended=params["intended"], stop=params["stop"], target=params["target"],
                fee_rate=params["fee_rate"], slip_bps=2, spread_bps=2, min_net_rr=1.25)
    assert economics_rejection(entry_economics(fill=limit, **cost)) is None
    assert economics_rejection(entry_economics(fill=limit-.01, **cost))[0] == "NET_RR_BELOW_MINIMUM"
    assert protective_limit(**{**params, "boundary": limit-.01}) is None
