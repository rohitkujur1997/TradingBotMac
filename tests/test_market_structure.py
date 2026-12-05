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
