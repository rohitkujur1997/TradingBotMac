"""Incremental market structure evaluated only on completed bars."""


def update_structure(state, bar, strength):
    """Publish each pivot after its right-hand bars and consume levels on close breaks."""
    if state.get("strength") != strength or (
        state.get("end") is not None and state["end"] != bar.start
    ):
        state.clear()
        state.update(strength=strength, bars=[], trend=0)
    state["end"] = bar.end

    breaks, sweeps = [], []
    for side, name, extreme in ((1, "high", bar.high), (-1, "low", bar.low)):
        level = state.get(name)
        if not level or level["broken"]:
            continue
        pivot = level["price"]
        if side * (bar.close - pivot) > 0:
            level["broken"] = True
            kind = "CHoCH" if state["trend"] == -side else "BOS"
            state["trend"] = side
            breaks.append(dict(kind=kind, side=side, boundary=pivot, extreme=pivot, time=bar.end))
        elif side * (extreme - pivot) > 0 and not level["swept"]:
            level["swept"] = True
            opposite = state.get("low" if side == 1 else "high")
            target = opposite["price"] if opposite and not opposite["broken"] else None
            sweeps.append(dict(kind="Sweep", side=-side, boundary=pivot, extreme=extreme,
                               target=target, time=bar.end))

    window = state["bars"]
    window.append([bar.start, bar.high, bar.low])
    del window[:-(2 * strength + 1)]
    if len(window) == 2 * strength + 1:
        for name, index, sign in (("high", 1, 1), ("low", 2, -1)):
            center = window[strength][index]
            best = max(range(len(window)), key=lambda i: (sign * window[i][index], i))
            if best == strength:
                previous = state.get(name)
                movement = ("H" if center > previous["price"] else "L" if center < previous["price"] else "E") if previous else ""
                state[name] = dict(price=center, start=window[strength][0], confirmed=bar.end,
                                   label=movement + name[0].upper(), broken=False, swept=False)

    return breaks + sweeps


def summarize_structure(candles, strength=3):
    """Summarize the latest uninterrupted, completed sequence for chart analysis."""
    if strength < 1:
        raise ValueError("Pivot strength must be positive")
    state, pivots, events, ranges = {}, {"high": [], "low": []}, [], []
    last_close = None
    for bar in candles:
        if state.get("end") is not None and state["end"] != bar.start:
            pivots = {"high": [], "low": []}
            events, ranges, last_close = [], [], None
        ranges.append(max(bar.high - bar.low, abs(bar.high - last_close), abs(bar.low - last_close))
                      if last_close is not None else bar.high - bar.low)
        del ranges[:-14]
        last_close = bar.close
        events.extend(update_structure(state, bar, strength))
        del events[:-16]
        for side in pivots:
            mark = state.get(side)
            if mark and mark["confirmed"] == bar.end:
                pivots[side].append(dict(mark))
                del pivots[side][:-12]
    if not ranges:
        return dict(as_of=None, regime="UNDETERMINED", pivots=pivots, events=[], trendlines=[])
    atr = sum(ranges) / len(ranges)
    anchors = {}
    for side in pivots:
        price = state.get(side)
        anchors[side] = price["price"] if price and not price["broken"] else None
    regime = {1: "BULLISH_TREND", -1: "BEARISH_TREND"}.get(state["trend"], "UNDETERMINED")
    last_event = events[-1] if events and events[-1]["time"] == state["end"] else None
    if last_event and last_event["kind"] == "CHoCH":
        regime = "REVERSAL_CANDIDATE"
    elif last_event and last_event["kind"] == "BOS":
        regime = "BREAKOUT"
    elif regime == "UNDETERMINED" and all(value is not None for value in anchors.values()):
        regime = "RANGE"
    trendlines = [
        trendline for side, points in pivots.items()
        if (trendline := fit_trendline(points, side, atr, state["end"], bar.interval, last_close))
    ]
    return dict(as_of=state["end"], trend=state["trend"], regime=regime, pivots=pivots, events=events, trendlines=trendlines,
                support=anchors["low"], resistance=anchors["high"], atr=atr)


def fit_trendline(points, side, atr, as_of, interval, close):
    """Accept a line through confirmed pivots only with three ATR-normalized touches."""
    if atr <= 0 or len(points) < 3:
        return None
    direction = 1 if side == "high" else -1
    tolerance = atr * 0.35
    candidates = []
    for index, first in enumerate(points[:-2]):
        for current in points[index + 2:]:
            age = (as_of - current["confirmed"]) // interval
            if age > 32:
                continue
            slope = (current["price"] - first["price"]) / (current["start"] - first["start"])
            if not 0.02 <= abs(slope * interval / atr) <= 2:
                continue
            def estimate(stamp):
                return first["price"] + slope * (stamp - first["start"])
            residuals = [point["price"] - estimate(point["start"]) for point in points[index:]]
            if any(direction * residual > tolerance for residual in residuals):
                continue
            if direction * (close - estimate(as_of - interval)) > tolerance:
                continue
            residuals = [abs(residual) for residual in residuals if abs(residual) <= tolerance]
            if len(residuals) < 3:
                continue
            deviation = sum(residuals) / len(residuals)
            rank = len(residuals), -deviation, -age
            candidates.append((rank, dict(side=side, start=first["start"], start_price=first["price"],
                                          end=as_of - interval, end_price=estimate(as_of - interval),
                                          confirmed=current["confirmed"], touches=len(residuals),
                                          residual_atr=deviation / atr, age_bars=age,
                                          atr_per_bar=slope * interval / atr)))
    return max(candidates, key=lambda item: item[0])[1] if candidates else None
