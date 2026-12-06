from math import pi, sin

import pytest

from binocular.channel_geometry import ChannelSettings, significant_pivots
from binocular.domain import Candle
from binocular.structural_analysis import analyze_structure

WIDTH = 900_000


def wave(slope, scale=1):
    bars = []
    for index in range(300):
        price = (100 + slope * index + 3 * sin(index * 2 * pi / 24)) * scale
        bars.append(Candle(index * WIDTH, WIDTH, price, price + .25 * scale, price - .25 * scale, price, 1))
    return bars


@pytest.mark.parametrize(("slope", "direction"), [(.025, "ascending"), (-.025, "descending"), (0, "horizontal")])
def test_parallel_walls_start_at_historical_pivots_and_ignore_duplicate_minor(slope, direction):
    result = analyze_structure(wave(slope), settings=ChannelSettings(projection=36))
    major, = result["channels"]
    assert major["kind"] == "major"
    assert major["direction"] == direction
    anchors = [point for wall in major["anchors"].values() for point in wall]
    assert major["start"] == min(point["start"] for point in anchors)
    assert major["confirmed"] == max(point["confirmed"] for point in anchors)
    assert major["confirmed"] - major["start"] > 200 * WIDTH
    assert major["projected_at"] - result["as_of"] == 36 * WIDTH
    assert major["projected_high"] - major["projected_low"] == pytest.approx(major["upper"] - major["lower"])
    assert result["debug"]["rejected"]["overlapping duplicate"] > 0


def test_price_scale_invariance_and_low_price_precision():
    normal, = analyze_structure(wave(.025, 1))["channels"]
    micro, = analyze_structure(wave(.025, 1e-7))["channels"]
    assert micro["start"] == normal["start"]
    assert micro["current_low"] == pytest.approx(normal["current_low"] * 1e-7, rel=1e-10)
    assert micro["width_atr"] == pytest.approx(normal["width_atr"])


def test_pivot_is_not_available_until_right_shoulder_is_complete():
    bars = wave(0)
    assert significant_pivots(bars[:10], 4, .5, 4, .5)["high"] == []
    pivot, = significant_pivots(bars[:11], 4, .5, 4, .5)["high"]
    assert pivot["start"] == 6 * WIDTH
    assert pivot["confirmed"] == bars[10].end


def test_broken_channel_is_excluded_from_primary_and_retains_invalidation_timestamp():
    bars = wave(0)
    old, = analyze_structure(bars)["channels"]
    final = Candle(bars[-1].end, WIDTH, 105, 106, 104, 105, 1)
    result = analyze_structure(bars + [final])
    assert not result["channels"]
    broken = next(item for item in result["alternatives"] if item["kind"] == "major")
    assert broken["invalidated_at"] == final.end
    assert broken["start"] == old["start"]


def test_flat_history_has_no_structurally_valid_channel():
    bars = [Candle(index*WIDTH, WIDTH, 100, 101, 99, 100, 1) for index in range(300)]
    result = analyze_structure(bars)
    assert not result["channels"]
    assert not result["scenarios"]


def test_minor_channel_is_nested_when_both_walls_stay_inside_major():
    bars = []
    for index in range(420):
        oscillation = 3 * sin(index * 2 * pi / 24) if index < 315 else 1.5 + 1.4 * sin((index - 315) * 2 * pi / 15)
        price = 100 + .02 * index + oscillation
        bars.append(Candle(index * WIDTH, WIDTH, price, price + .25, price - .25, price, 1))
    major, minor = analyze_structure(bars)["channels"]
    assert major["kind"] == "major" and minor["kind"] == "minor" and minor["nested"]
    assert major["start"] < minor["start"]
    assert major["projected_low"] < minor["projected_low"] < minor["projected_high"] < major["projected_high"]


def test_scenario_uses_projected_walls_at_each_waypoint():
    result = analyze_structure(wave(.025))
    channel, = result["channels"]
    long = next(scenario for scenario in result["scenarios"] if scenario["side"] == "Long")
    assert long["created"] < long["trigger_at"] < long["midpoint_at"] < long["horizon"]
    assert long["trigger"] > channel["current_low"]
    assert long["target"] == channel["projected_high"]
    assert long["invalidation"] < long["trigger"]
