from copy import deepcopy

import pytest

from binocular.domain import Candle
from binocular.gold import MINUTE
from binocular.gold_unified import UnifiedGoldConfig
from binocular.market_structure import update_structure


def test_structure_publishes_pivots_on_confirmation_and_breaks_once():
    rows = [
        (104, 98, 101), (108, 95, 104), (105, 98, 103),
        (109, 100, 107), (111, 100, 110), (112, 101, 111),
        (105, 92, 93),
    ]
    structure = {}

    def step(index, target=structure):
        high, low, close = rows[index]
        return update_structure(target, Candle(index * MINUTE, MINUTE, close, high, low, close, 1), 1)

    assert not step(0)
    assert not step(1)
    assert "high" not in structure
    assert not step(2)
    assert structure["high"]["confirmed"] == 3 * MINUTE
    snapshot = deepcopy(structure)
    assert step(3) == [dict(kind="Sweep", side=-1, boundary=108, extreme=109, target=95, time=4 * MINUTE)]
    assert step(4)[0]["kind"] == "BOS"
    assert not step(5)
    assert step(6)[0]["kind"] == "CHoCH"
    assert step(3, snapshot)[0]["kind"] == "Sweep"
    step(5, snapshot)
    assert "high" not in snapshot and snapshot["trend"] == 0


@pytest.mark.parametrize(("family", "event", "side"), [
    ("structure_breakout", "BOS", 1), ("structure_reversal", "CHoCH", 1),
    ("liquidity_sweep", "Sweep", -1), ("hybrid", "BOS", 1),
])
def test_gold_structure_candidate_requires_later_confirmation(family, event, side):
    config = UnifiedGoldConfig(signal_family=family, confirmation_minutes=1)
    primary_close = 104 if side == 1 else 99
    boundary = 102 if side == 1 else 100
    history = [dict(start=i * MINUTE, interval=MINUTE, open=primary_close, high=106, low=98,
                    close=primary_close, volume=1) for i in range(15)]
    primary_end = 15 * MINUTE
    session = dict(levels=dict(val=95, vah=103, poc=100), accepted=0)
    candidate = dict(kind=event, side=side, boundary=boundary, extreme=boundary, target=95)
    assert config.confirm(session, history, Candle(**history[-1]), [2] * 14,
                          ([candidate], side)) is None
    assert session["pending"]["family"] == family
    close = primary_close + side
    confirm = Candle(primary_end, MINUTE, close, close+1, close-1, close, 1)
    signal = config.confirm(session, history[1:] + [None], confirm, [2] * 14)
    assert signal["family"] == family and signal["side"] == side
    assert side * (signal["target"] - close) > 0


def test_structure_summary_uses_only_confirmed_pivots_and_resets_on_missing_bars():
    from binocular.domain import Candle
    from binocular.market_structure import summarize_structure

    def bar(index, high):
        return Candle(index * 60_000, 60_000, 100, high, 90, 100, 1)

    candles = [bar(0, 110), bar(1, 115), bar(2, 120), bar(3, 115), bar(4, 110)]
    assert summarize_structure(candles[:-1], strength=2)["pivots"]["high"] == []
    summary = summarize_structure(candles, strength=2)
    assert summary["pivots"]["high"][0]["confirmed"] == candles[-1].end
    assert summary["resistance"] == 120
    assert summarize_structure(candles + [bar(7, 112)], strength=2)["resistance"] is None


def test_trendline_requires_multiple_touches_and_rejects_invalidated_boundary():
    from binocular.market_structure import fit_trendline

    points = [dict(start=stamp, confirmed=stamp + 2, price=price)
              for stamp, price in [(1, 100), (3, 102), (5, 104)]]
    assert fit_trendline(points[:2], "high", 2, 8, 1, 105) is None
    line = fit_trendline(points, "high", 2, 8, 1, 105)
    assert (line["touches"], line["residual_atr"], line["end_price"]) == (3, 0, 106)
    assert fit_trendline(points, "high", 2, 8, 1, 110) is None
