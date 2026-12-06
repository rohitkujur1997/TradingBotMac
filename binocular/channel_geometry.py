"""Display channel geometry from confirmed, significant swing evidence."""
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from statistics import mean, median


@dataclass(frozen=True)
class ChannelSettings:
    major_lookback: int = 480
    minor_lookback: int = 120
    major_prominence: float = 1.2
    minor_prominence: float = .65
    projection: int = 24


def significant_pivots(candles, radius, prominence, separation, atr):
    """Measure swing prominence against both shoulders using only bars already closed."""
    pivots = {"low": [], "high": []}
    for index in range(radius, len(candles) - radius):
        bar = candles[index]
        before = candles[index-radius:index]
        after = candles[index+1:index+radius+1]
        for side, sign in (("low", -1), ("high", 1)):
            price = getattr(bar, side)
            left = [sign * getattr(row, side) for row in before]
            right = [sign * getattr(row, side) for row in after]
            if sign * price < max(left) or sign * price <= max(right):
                continue
            reaction = min(sign * price - min(left), sign * price - min(right))
            if reaction < prominence * atr:
                continue
            point = dict(start=bar.start, price=price, confirmed=after[-1].end,
                         prominence_atr=round(reaction / atr, 3))
            group = pivots[side]
            if group and bar.start - group[-1]["start"] < separation * bar.interval:
                if reaction / atr <= group[-1]["prominence_atr"]:
                    continue
                group.pop()
            group.append(point)
    return pivots


def _parallel_fit(walls, origin, interval):
    coordinates = [[((point["start"] - origin) / interval, point["price"]) for point in wall] for wall in walls]
    centers = [(mean(x for x, _ in wall), mean(y for _, y in wall)) for wall in coordinates]
    variance = sum((x - mx)**2 for wall, (mx, _) in zip(coordinates, centers) for x, _ in wall)
    if not variance:
        return None
    slope = sum((x - mx) * (y - my) for wall, (mx, my) in zip(coordinates, centers) for x, y in wall) / variance
    lower, upper = (my - slope * mx for mx, my in centers)
    return lower, upper, slope


def _price(channel, stamp, side):
    return channel[side] + channel["slope"] * (stamp - channel["start"]) / channel["interval"]


def _duplicate(first, second, atr):
    start = max(first["start"], second["start"])
    end = min(first["confirmed"], second["confirmed"])
    if end <= start:
        return False
    shorter = min(item["confirmed"] - item["start"] for item in (first, second))
    width = min(item["upper"] - item["lower"] for item in (first, second))
    tolerance = max(atr * .65, width * .12)
    overlapping = (end - start) / shorter >= .65
    near = all(abs(_price(first, stamp, side) - _price(second, stamp, side)) <= tolerance
               for stamp in (start, end) for side in ("lower", "upper"))
    similar_slope = abs(first["slope"] - second["slope"]) * (end - start) / first["interval"] <= tolerance
    anchors = [{(side, point["start"]) for side, points in item["anchors"].items() for point in points}
               for item in (first, second)]
    shared_pivots = len(anchors[0] & anchors[1]) >= min(map(len, anchors)) / 2
    return overlapping and near and (similar_slope or shared_pivots)


def fit_channels(candles, atr, strength, settings):
    as_of, interval = candles[-1].end, candles[-1].interval
    starts = [bar.start for bar in candles]
    candidates = []
    rejected = Counter()
    pivots = {}
    for kind, lookback, prominence, separation, duration, touch_min in (
        ("major", settings.major_lookback, settings.major_prominence, 8, 56, 3),
        ("minor", settings.minor_lookback, settings.minor_prominence, 4, 20, 2),
    ):
        radius = max(strength * 2, 8) if kind == "major" else max(strength, 3)
        pivots[kind] = points = significant_pivots(candles[-lookback:], radius, prominence, separation, atr)
        if min(map(len, points.values())) < touch_min:
            rejected[f"{kind}: insufficient significant pivots"] += 1
            continue
        tolerance = atr * (.55 if kind == "major" else .38)
        # Keep enough high-quality anchors from across the lookback while bounding pair search.
        walls = [sorted(sorted(points[side], key=lambda point: point["prominence_atr"], reverse=True)[:18],
                        key=lambda point: point["start"]) for side in ("low", "high")]
        fitted = set()
        for lead in (0, 1):
            for first, second in combinations(walls[lead], 2):
                span = (second["start"] - first["start"]) / interval
                if span < duration / 2:
                    continue
                slope = (second["price"] - first["price"]) / span
                if abs(slope) > .65 * atr or (lead == 0 and slope < -.02 * atr) or (lead == 1 and slope > .02 * atr):
                    continue
                for opposite in walls[1-lead]:
                    intercepts = [None, None]
                    intercepts[lead] = first["price"]
                    intercepts[1-lead] = opposite["price"] - slope * (opposite["start"] - first["start"]) / interval
                    if not 1.7 * atr <= intercepts[1] - intercepts[0] <= 40 * atr:
                        rejected["width outside ATR limits"] += 1
                        continue
                    touches = [[point for point in wall if
                                abs(point["price"] - intercept - slope * (point["start"] - first["start"]) / interval) <= tolerance]
                               for wall, intercept in zip(walls, intercepts)]
                    if min(map(len, touches)) < touch_min:
                        rejected["insufficient evidence on both boundaries"] += 1
                        continue
                    signature = tuple(tuple(point["start"] for point in wall) for wall in touches)
                    if signature in fitted:
                        continue
                    fitted.add(signature)
                    start = min(wall[0]["start"] for wall in touches)
                    last_touch = max(wall[-1]["start"] for wall in touches)
                    if last_touch - start < duration * interval:
                        rejected["supporting swings span too few bars"] += 1
                        continue
                    fit = _parallel_fit(touches, start, interval)
                    if fit is None:
                        continue
                    lower, upper, slope = fit
                    if lower <= 0 or not 1.7 * atr <= upper - lower <= 40 * atr:
                        rejected["refitted width outside ATR limits"] += 1
                        continue
                    residuals = [abs(point["price"] - intercept - slope * (point["start"] - start) / interval)
                                 for wall, intercept in zip(touches, (lower, upper)) for point in wall]
                    if max(residuals) > tolerance:
                        rejected["parallel refit misses a supporting pivot"] += 1
                        continue
                    confirmed = max(point["confirmed"] for wall in touches for point in wall)
                    sample = candles[bisect_left(starts, start):bisect_left(starts, confirmed)]
                    contained = wick_contained = 0
                    for bar in sample:
                        drift = slope * (bar.start - start) / interval
                        contained += lower + drift - tolerance <= bar.close <= upper + drift + tolerance
                        wick_contained += bar.low >= lower + drift - tolerance and bar.high <= upper + drift + tolerance
                    containment = contained / len(sample)
                    wick_ratio = wick_contained / len(sample)
                    if containment < .9 or wick_ratio < .7:
                        rejected["historical containment below threshold"] += 1
                        continue
                    invalidated = None
                    for bar in candles[bisect_left(starts, confirmed):]:
                        drift = slope * (bar.start - start) / interval
                        if not lower + drift - tolerance <= bar.close <= upper + drift + tolerance:
                            invalidated = bar.end
                            break
                    residual = mean(residuals) / atr
                    prominence_score = median(point["prominence_atr"] for wall in touches for point in wall)
                    current = slope * (as_of - start) / interval
                    future = current + slope * settings.projection
                    distance = max(lower + current - candles[-1].close, candles[-1].close - upper - current, 0) / atr
                    count = sum(map(len, touches))
                    quality = (35 * containment + 15 * wick_ratio + 18 * min(1, count / 10)
                               + 14 * min(1, (last_touch - start) / (interval * lookback * .65))
                               + 10 * min(1, prominence_score / 4) + 8 * max(0, 1 - residual)
                               - min(15, 3 * distance))
                    candidates.append(dict(kind=kind, start=start, confirmed=confirmed, lower=lower, upper=upper,
                        slope=slope, interval=interval, touches=count, residual_atr=residual, containment=containment,
                        wick_containment=wick_ratio, quality=round(quality, 2), invalidated_at=invalidated,
                        current_low=lower+current, current_high=upper+current, midpoint=(lower+upper)/2+current,
                        projected_low=lower+future, projected_high=upper+future,
                        projected_at=as_of+settings.projection*interval, as_of=as_of, distance_atr=distance,
                        width_atr=(upper-lower)/atr, anchors=dict(zip(("low", "high"), touches)),
                        direction="horizontal" if abs(slope) < .02 * atr else "ascending" if slope > 0 else "descending"))
    selected, alternatives = [], []
    survivors = []
    for channel in sorted(candidates, key=lambda item: (item["invalidated_at"] is None, item["kind"] == "major", item["quality"]), reverse=True):
        if any(_duplicate(other, channel, atr) for other in survivors):
            rejected["overlapping duplicate"] += 1
            continue
        survivors.append(channel)
        if channel["invalidated_at"] is None and all(other["kind"] != channel["kind"] for other in selected):
            selected.append(channel)
        elif len(alternatives) < 8:
            alternatives.append(channel)
    major = next((item for item in selected if item["kind"] == "major"), None)
    for item in selected + alternatives:
        if item["kind"] == "minor":
            item["nested"] = bool(major and major["start"] < item["start"] and
                all(_price(major, stamp, "lower") <= _price(item, stamp, "lower")
                    < _price(item, stamp, "upper") <= _price(major, stamp, "upper")
                    for stamp in (item["start"], as_of, item["projected_at"])))
    return selected, alternatives, dict(pivots=pivots, rejected=dict(rejected), candidates=len(candidates))
