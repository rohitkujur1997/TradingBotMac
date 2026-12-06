from dataclasses import asdict

from binocular.domain import Candle
from binocular.gold_unified import UnifiedGoldConfig
from binocular.structural_analysis import analyze_structure, channel_reversal, cluster_zones, detect_channels

WIDTH = 900_000


def pivot(index, price):
    return dict(start=index * WIDTH, confirmed=(index + 2) * WIDTH, price=price)


def fixture():
    bars = [Candle(index * WIDTH, WIDTH, 105 + index * .1, 106 + index * .1,
                   104 + index * .1, 105 + index * .1, 1) for index in range(40)]
    return bars, {
        "low": [pivot(index, 100 + index * .1) for index in (1, 15, 30)],
        "high": [pivot(index, 110 + index * .1) for index in (4, 18, 33)],
    }


def test_channels_require_both_walls_and_timestamp_invalidation():
    bars, pivots = fixture()
    assert not detect_channels(dict(pivots, high=pivots["high"][:1]), bars, 2)
    major = next(item for item in detect_channels(pivots, bars, 2) if item["kind"] == "major")
    assert major["direction"] == "ascending"
    assert major["confirmed"] == 35 * WIDTH
    assert major["touches"] == 6
    assert major["projected_low"] > major["current_low"]
    next_bar = Candle(40 * WIDTH, WIDTH, 105, 120, 104, 118, 1)
    broken = next(item for item in detect_channels(pivots, bars + [next_bar], 2) if item["kind"] == "major")
    assert broken["invalidated_at"] == next_bar.end
    assert major["invalidated_at"] is None


def test_zone_creation_uses_latest_confirmation_and_invalidation_needs_close():
    bars, _ = fixture()
    pivots = {"low": [pivot(1, 100), pivot(4, 100.1), pivot(8, 100.2)], "high": []}
    wick = Candle(40 * WIDTH, WIDTH, 102, 104, 98, 101, 1)
    close = Candle(41 * WIDTH, WIDTH, 101, 102, 97, 98, 1)
    zone, = cluster_zones(pivots, bars + [wick], 2)
    assert zone["valid"] and zone["created"] == 10 * WIDTH and zone["touches"] == 3
    broken, = cluster_zones(pivots, bars + [wick, close], 2)
    assert not broken["valid"] and broken["invalidated_at"] == close.end


def test_channel_reaction_uses_preexisting_geometry_and_existing_gold_confirmation():
    config = UnifiedGoldConfig(signal_family="channel_profile_reversal", confirmation_minutes=1)
    minute = 60_000
    trigger = Candle(0, WIDTH, 100.5, 103, 99.8, 102, 15)
    channel = dict(kind="major", invalidated_at=None, current_low=100, current_high=112,
                   direction="horizontal", touches=4)
    zone = dict(valid=True, side="support", lower=99.9, upper=100.2, touches=2)
    snapshot = dict(as_of=0, atr=2, channels=[channel], zones=[zone])
    setup = channel_reversal(snapshot, trigger)
    assert setup["side"] == 1
    assert channel_reversal(dict(snapshot, as_of=trigger.end), trigger) is None
    assert channel_reversal(dict(snapshot, zones=[]), trigger) is None

    recent = [asdict(Candle(index * minute, minute, 100.5, 103, 99.8, 102, 1)) for index in range(15)]
    session = dict(levels=dict(val=100, vah=109, poc=104), pending=None, accepted=0)
    ranges = [2] * config.atr_period
    assert config.confirm(session, recent, Candle(**recent[-1]), ranges, channel_setup=setup) is None
    assert session["pending"]["family"] == "channel_profile_reversal"
    following = Candle(WIDTH, minute, 102, 104, 101.5, 103, 1)
    signal = config.confirm(session, recent + [asdict(following)], following, ranges)
    assert signal["target"] == 112 and signal["stop"] < 99.8
    assert signal["structural_evidence"]["as_of"] == trigger.start
    assert config.confirm(session, recent + [asdict(following)], following, ranges) is None


def test_analysis_drops_noncontiguous_history():
    bars, _ = fixture()
    latest = Candle(42 * WIDTH, WIDTH, 103, 110, 100, 102, 1)
    with_gap = analyze_structure(bars + [latest])
    assert with_gap.pop("debug")["contiguous"] == 1
    single = analyze_structure([latest])
    single.pop("debug")
    assert with_gap == single


def test_minor_channel_is_nested_only_if_both_projected_walls_stay_inside_major():
    bars, pivots = fixture()
    pivots["low"].extend(pivot(index, 103 + index * .1) for index in (17, 22, 27, 32))
    pivots["high"].extend(pivot(index, 108 + index * .1) for index in (19, 24, 29, 34))
    channels = detect_channels(pivots, bars, 2)
    assert any(item["kind"] == "minor" and item["nested"] for item in channels)
