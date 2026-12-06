"""Bounded structural snapshots from completed, chronological market candles."""
from dataclasses import asdict, dataclass
from statistics import mean

from .market_structure import summarize_structure
from .channel_geometry import ChannelSettings, fit_channels

STRUCTURAL_INTERVALS = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")


@dataclass(frozen=True, slots=True)
class Channel:
    start: int
    confirmed: int
    lower: float
    upper: float
    slope: float
    interval: int
    touches: int
    residual_atr: float
    containment: float
    invalidated_at: int | None

    def at(self, stamp):
        drift = self.slope * (stamp - self.start) / self.interval
        return self.lower + drift, self.upper + drift


def detect_channels(pivots, candles, atr):
    """Fit parallel envelopes with confirmed evidence on both boundaries."""
    if not candles or atr <= 0:
        return []
    as_of, interval = candles[-1].end, candles[-1].interval
    tolerance = .35 * atr
    found = {}
    for kind, span in (("major", 120), ("minor", 32)):
        for low in pivots["low"]:
            for high in pivots["high"]:
                start = min(low["start"], high["start"])
                age = (as_of - start) // interval
                if not (32 if kind == "major" else 8) <= age <= span:
                    continue
                for second in pivots["low"]:
                    distance = (second["start"] - low["start"]) / interval
                    if distance < 3:
                        continue
                    slope = (second["price"] - low["price"]) / distance
                    if abs(slope) > atr:
                        continue
                    lower = low["price"] - slope * (low["start"] - start) / interval
                    upper = high["price"] - slope * (high["start"] - start) / interval
                    if not 1.5 * atr <= upper - lower <= 24 * atr:
                        continue
                    touches = [[point for point in pivots[side] if point["start"] >= start and
                                abs(point["price"] - intercept - slope * (point["start"] - start) / interval) <= tolerance]
                               for side, intercept in (("low", lower), ("high", upper))]
                    if min(map(len, touches)) < 2:
                        continue
                    confirmed = max(point["confirmed"] for side in touches for point in side)
                    if as_of - confirmed > 24 * interval:
                        continue
                    channel = Channel(start, confirmed, lower, upper, slope, interval, sum(map(len, touches)),
                                      mean(abs(point["price"] - intercept - slope * (point["start"] - start) / interval)
                                           for side, intercept in zip(touches, (lower, upper)) for point in side) / atr,
                                      0, None)
                    sample = [bar for bar in candles if start <= bar.start and bar.end <= confirmed]
                    inside = 0
                    for bar in sample:
                        floor, ceiling = channel.at(bar.start)
                        inside += floor - tolerance <= bar.close <= ceiling + tolerance
                    if not sample:
                        continue
                    containment = inside / len(sample)
                    if containment < .8:
                        continue
                    invalidated = None
                    for bar in candles:
                        if bar.start < confirmed:
                            continue
                        floor, ceiling = channel.at(bar.start)
                        if not floor - tolerance <= bar.close <= ceiling + tolerance:
                            invalidated = bar.end
                            break
                    key = (kind, round(lower / tolerance), round(upper / tolerance), round(slope / atr, 2))
                    rank = (invalidated is None, channel.touches, containment, -channel.residual_atr)
                    if key not in found or rank > found[key][0]:
                        current_low, current_high = channel.at(as_of)
                        projected_low, projected_high = channel.at(as_of + 12 * interval)
                        found[key] = rank, dict(asdict(channel), kind=kind, containment=containment,
                            invalidated_at=invalidated, current_low=current_low, current_high=current_high,
                            midpoint=(current_low + current_high) / 2, projected_low=projected_low,
                            projected_high=projected_high, projected_at=as_of + 12 * interval,
                            direction="horizontal" if abs(slope) < .02 * atr else "ascending" if slope > 0 else "descending")
    ranked = sorted(found.values(), key=lambda item: item[0], reverse=True)
    major = [item for _, item in ranked if item["kind"] == "major"][:3]
    minor = [item for _, item in ranked if item["kind"] == "minor"][:3]
    for item in minor:
        item["nested"] = any(
            parent["invalidated_at"] is None and parent["start"] < item["start"]
            and parent["current_low"] <= item["current_low"] < item["current_high"] <= parent["current_high"]
            and parent["projected_low"] <= item["projected_low"] < item["projected_high"] <= parent["projected_high"]
            for parent in major)
    return major + minor


def cluster_zones(pivots, candles, atr):
    if not candles or atr <= 0:
        return []
    zones = []
    tolerance = atr * .3
    for side, points in pivots.items():
        clusters = []
        for point in sorted(points, key=lambda item: item["price"]):
            if not clusters or point["price"] - clusters[-1][0]["price"] > tolerance:
                clusters.append([])
            clusters[-1].append(point)
        for group in clusters:
            if len(group) < 2:
                continue
            lower = group[0]["price"] - tolerance / 2
            upper = group[-1]["price"] + tolerance / 2
            confirmations = sorted(point["confirmed"] for point in group)
            created = confirmations[-1]
            broken = next((bar.end for bar in candles if bar.start >= created and
                           (bar.close < lower if side == "low" else bar.close > upper)), None)
            zones.append(dict(lower=lower, upper=upper, side="support" if side == "low" else "resistance",
                              touches=len(group), strength=min(100, 20 * len(group)), created=created,
                              last_reaction=max(point["start"] for point in group),
                              invalidated_at=broken, valid=broken is None))
    return sorted(zones, key=lambda zone: (-zone["touches"], -zone["last_reaction"]))


def analyze_structure(candles, strength=3, *, settings=ChannelSettings(), legacy_execution=False):
    """Keep all derived objects on the latest contiguous completed sequence."""
    available = len(candles)
    start = len(candles) - 1
    while start > 0 and candles[start - 1].end == candles[start].start:
        start -= 1
    candles = candles[max(0, start):]
    summary = summarize_structure(candles, strength)
    if not candles:
        return dict(summary, channels=[], alternatives=[], zones=[], scenarios=[], price=None,
                    debug=dict(available=available, contiguous=0, settings=asdict(settings)))
    atr = summary["atr"]
    alternatives = []
    debug = dict(available=available, contiguous=len(candles), settings=asdict(settings))
    if legacy_execution or atr <= 0:
        channels = detect_channels(summary["pivots"], candles, atr)
        zones = cluster_zones(summary["pivots"], candles, atr)
    else:
        structural_bars = candles[-max(settings.major_lookback, settings.minor_lookback):]
        channels, alternatives, diagnostics = fit_channels(structural_bars, atr, strength, settings)
        debug.update(diagnostics)
        pivots = {side: list({point["start"]: point for scale in diagnostics["pivots"].values()
                              for point in scale[side]}.values()) for side in ("high", "low")}
        zones = cluster_zones(pivots, structural_bars, atr)
        for zone in zones:
            zone["channel_confluence"] = any(
                zone["lower"] - atr * .35 <= channel[boundary] <= zone["upper"] + atr * .35
                for channel in channels for boundary in ("current_low", "current_high"))
        zones.sort(key=lambda zone: (zone["valid"], zone["channel_confluence"], zone["touches"],
                                      -abs((zone["upper"] + zone["lower"]) / 2 - candles[-1].close)), reverse=True)
        active = [zone for zone in zones if zone["valid"]]
        zones = [zone for side in ("support", "resistance") for zone in [item for item in active if item["side"] == side][:3]] + [
            zone for zone in zones if not zone["valid"]][:8]
    primary = next((channel for channel in channels if channel["invalidated_at"] is None), None)
    price = candles[-1].close
    scenarios = []
    if primary and primary["current_low"] < price < primary["current_high"]:
        low, high = primary["current_low"], primary["current_high"]
        as_of = candles[-1].end
        span = primary["projected_at"] - as_of
        slope = primary["slope"] / primary["interval"]
        for side, boundary, opposite, direction in (("Long", low, high, 1), ("Short", high, low, -1)):
            trigger = boundary + slope * (span // 3)
            middle = (high + low) / 2 + slope * (2 * span // 3)
            target = opposite + slope * span
            stop = trigger - direction * .35 * atr
            if min(trigger, target, stop) <= 0 or direction * (target - trigger) <= 0:
                continue
            scenarios.append(dict(side=side, created=as_of, trigger=trigger,
                condition="Boundary test followed by a close back inside the channel",
                intermediate=middle if direction * (middle - trigger) > 0 and direction * (target - middle) > 0 else None,
                target=target, invalidation=stop, trigger_at=as_of + span // 3,
                midpoint_at=as_of + 2 * span // 3, boundary_distance=abs(price - boundary),
                evidence=dict(kind=primary["kind"], anchored_at=primary["start"], confirmed=primary["confirmed"],
                              touches=primary["touches"]), horizon=primary["projected_at"]))
        scenarios.sort(key=lambda item: item["boundary_distance"])
    events = summary["events"]
    latest = next((event for event in reversed(events) if event["time"] == candles[-1].end), None)
    trend = summary["trend"]
    if latest and latest["kind"] in ("BOS", "CHoCH"):
        regime = ("Potential reversal" if latest["kind"] == "CHoCH" else
                  "Structural breakout" if latest["side"] == 1 else "Structural breakdown")
    elif trend:
        aligned = primary and trend * primary["slope"] >= .02 * atr and primary["touches"] >= 5
        regime = f"{'Strong' if aligned else 'Weak'} {'bullish' if trend == 1 else 'bearish'} trend"
    else:
        regime = "Consolidation" if primary or summary["regime"] == "RANGE" else "Insufficient data"
    return dict(summary, channels=channels, alternatives=alternatives, zones=zones, scenarios=scenarios, price=price, classification=regime, debug=debug)


def channel_reversal(snapshot, trigger):
    """Evaluate a closed rejection against geometry established before the trigger."""
    if snapshot.get("as_of") != trigger.start or not snapshot.get("atr"):
        return None
    tolerance = .35 * snapshot["atr"]
    setups = {}
    for channel in snapshot["channels"]:
        if channel["kind"] != "major" or channel["invalidated_at"] is not None:
            continue
        floor, ceiling = channel["current_low"], channel["current_high"]
        for side, boundary, opposite, extreme, zone_side in (
            (1, floor, ceiling, trigger.low, "support"),
            (-1, ceiling, floor, trigger.high, "resistance"),
        ):
            if side * (trigger.close - trigger.open) <= 0:
                continue
            if abs(extreme - boundary) > tolerance or not floor < trigger.close < ceiling:
                continue
            zone = next((zone for zone in snapshot["zones"] if zone["valid"] and zone["side"] == zone_side
                         and zone["lower"] - tolerance <= boundary <= zone["upper"] + tolerance), None)
            if zone is not None and side not in setups:
                setups[side] = dict(side=side, boundary=boundary, extreme=extreme, target=opposite,
                    structural_evidence=dict(as_of=snapshot["as_of"], channel_touches=channel["touches"],
                                             zone_touches=zone["touches"], channel_direction=channel["direction"]))
    return next(iter(setups.values())) if len(setups) == 1 else None
