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
