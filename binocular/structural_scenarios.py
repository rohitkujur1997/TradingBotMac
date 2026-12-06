"""Versioned, non-executable plans and deterministic closed-candle transitions."""
from hashlib import sha256
from json import dumps
from math import isfinite

TERMINAL_STATES = frozenset({"Target reached", "Invalidated", "Expired"})


def channel_line(channel, name, at):
    fixed = {"support": channel["lower"], "resistance": channel["upper"],
             "midpoint": (channel["lower"] + channel["upper"]) / 2}[name]
    slope = channel["slope"] / channel["interval"]
    return fixed + slope * (at - channel["start"]), slope


def structural_context(channels, alternatives, bars, atr):
    if not bars or not atr:
        return []
    last = bars[-1]
    major = next((item for item in channels if item["kind"] == "major"), None)
    minor = next((item for item in channels if item["kind"] == "minor"), None)
    findings = []
    if major and minor:
        pair = major["direction"], minor["direction"]
        labels = {
            ("descending", "ascending"): ("bearish_recovery", "Minor bullish recovery inside or interacting with broader bearish structure"),
            ("ascending", "descending"): ("bullish_correction", "Minor bearish correction inside or interacting with broader bullish structure"),
            ("horizontal", "ascending"): ("range_rally", "Minor bullish channel within a broader sideways structure"),
            ("horizontal", "descending"): ("range_decline", "Minor bearish channel within a broader sideways structure"),
            ("ascending", "ascending"): ("aligned_bullish", "Major and minor channels slope upward"),
            ("descending", "descending"): ("aligned_bearish", "Major and minor channels slope downward"),
        }
        if pair in labels:
            code, explanation = labels[pair]
            findings.append(dict(code=code, explanation=explanation, time=last.end))
        relative = (minor["slope"] - major["slope"]) / last.interval
        for outer, inner in (("resistance", "support"), ("support", "resistance")):
            first = channel_line(major, outer, last.end)[0]
            second = channel_line(minor, inner, last.end)[0]
            if abs(relative * last.interval) < atr * .01:
                continue
            closing_gap = (second - first) * relative < 0
            findings.append(dict(code="converging" if closing_gap else "diverging",
                                 explanation=f"Major {outer} and minor {inner} are {'converging' if closing_gap else 'diverging'}",
                                 time=last.end))
    for channel in channels:
        lower = channel_line(channel, "support", last.start)[0]
        upper = channel_line(channel, "resistance", last.start)[0]
        for side, boundary, extreme in ((1, upper, last.high), (-1, lower, last.low)):
            penetration = side * (extreme - boundary)
            if penetration >= -.15 * atr and side * (last.close - boundary) <= 0:
                sweep = penetration > .15 * atr
                findings.append(dict(code="potential_sweep" if sweep else "boundary_test", time=last.end,
                                     explanation=f"{channel['kind'].title()} {'resistance' if side == 1 else 'support'} "
                                                 f"{'wick penetration and close back inside' if sweep else 'tested'}"))
    for channel in alternatives:
        broken_at = channel["invalidated_at"]
        if broken_at is None or not 0 <= last.end - broken_at <= 8 * last.interval:
            continue
        broken_bar = next((bar for bar in bars[-9:] if bar.end == broken_at), None)
        if broken_bar is None:
            continue
        up = broken_bar.close > channel_line(channel, "resistance", broken_bar.start)[0]
        boundary = channel_line(channel, "resistance" if up else "support", last.start)[0]
        outside = last.close > boundary if up else last.close < boundary
        if not outside:
            code, text = "reclaim", "Price closed back inside a recently broken channel"
        elif last.end == broken_at:
            code = "breakout" if up else "breakdown"
            text = f"{channel['kind'].title()} channel {code}"
            if major and channel["kind"] == "minor":
                floor = channel_line(major, "support", broken_bar.start)[0]
                ceiling = channel_line(major, "resistance", broken_bar.start)[0]
                if floor < broken_bar.close < ceiling:
                    text += " inside major structure"
        elif (last.low <= boundary + .2 * atr if up else last.high >= boundary - .2 * atr):
            code, text = "retest", "Price retested the broken boundary and closed on the breakout side"
        else:
            continue
        findings.append(dict(code=code, explanation=text, time=last.end))
    return findings


def intersections(channels, zones, profile, as_of, price, atr, horizon):
    if atr <= 0 or horizon <= as_of:
        return []
    lines = {}
    for channel in channels:
        for name in ("support", "resistance", "midpoint"):
            lines[f"{channel['kind']} {name}"] = channel_line(channel, name, as_of)
    levels = [(f"{zone['side']} zone", (zone["lower"] + zone["upper"]) / 2, zone["touches"])
              for zone in zones if zone["valid"]]
    levels.extend((name.upper(), profile[name], 2) for name in ("vah", "val", "poc")
                  if profile and isinstance(profile.get(name), (float, int)) and profile[name] > 0)
    pairs = [(first, second, lines[first], lines[second], 2) for first, second in (
        ("major resistance", "minor support"), ("major support", "minor resistance"),
        ("major midpoint", "minor midpoint")) if first in lines and second in lines]
    pairs.extend((name, label, line, (level, 0), touches) for name, line in lines.items()
                 if not name.endswith("midpoint") for label, level, touches in levels)
    found = []
    for first, second, (base, rate), (other, other_rate), touches in pairs:
        if abs((rate - other_rate) * (horizon - as_of)) < .1 * atr:
            continue
        delta = (other - base) / (rate - other_rate)
        level = base + rate * delta
        distance = abs(level - price)
        if not isfinite(delta) or not 0 < delta <= horizon - as_of or level <= 0 or distance > 6 * atr:
            continue
        found.append(dict(price=level, time=as_of + round(delta), distance=distance, distance_atr=distance / atr,
                          structures=[first, second], significance=min(100, 40+8*touches), expires=horizon,
                          valid_if="Supporting boundaries remain valid; projected time is approximate"))
    return sorted(found, key=lambda item: (-item["significance"], item["distance_atr"], item["time"]))[:12]


def build_plans(symbol, interval, channels, zones, as_of, price, atr, profile=None, relationships=()):
    major = next((item for item in channels if item["kind"] == "major"), None)
    minor = next((item for item in channels if item["kind"] == "minor"), None)
    channel = major or minor
    if not channel or atr <= 0:
        return []
    horizon = channel["projected_at"]
    if horizon <= as_of:
        return []
    lower = channel_line(channel, "support", as_of)[0]
    upper = channel_line(channel, "resistance", as_of)[0]
    if not lower < price < upper:
        return []
    step = (horizon - as_of) // 3
    midpoint = channel_line(channel, "midpoint", as_of + 2*step)[0]
    if channel["direction"] == "descending":
        side = -1
    elif channel["direction"] == "ascending":
        side = 1
    else:
        side = 1 if price-lower <= upper-price else -1
    result = []
    for role, rule, direction in (("primary", "rejection", side), ("alternative", "breakout_retest", -side)):
        wall = "support" if side == 1 else "resistance"
        trigger = channel_line(channel, wall, as_of + step)[0]
        buffer = .3 * atr
        target = channel_line(channel, "resistance" if side == 1 else "support", horizon)[0]
        intermediate = midpoint
        if rule == "breakout_retest":
            outside = [zone["lower"] if direction == 1 else zone["upper"] for zone in zones if zone["valid"]
                       and zone["side"] == ("resistance" if direction == 1 else "support")]
            if profile:
                outside += [profile[name] for name in ("vah", "val", "poc") if name in profile]
            outside = [level for level in outside if atr <= direction * (level - trigger) <= 10 * atr]
            if not outside:
                continue
            target = min(outside, key=lambda value: abs(value-trigger))
            intermediate = None
        invalidation = trigger - direction * .65 * atr
        if min(trigger-buffer, target, invalidation) <= 0 or direction * (target-trigger) < atr:
            continue
        if intermediate is not None and not (0 < direction*(intermediate-trigger) < direction*(target-trigger)):
            intermediate = None
        evidence = dict(kind=channel["kind"], anchored_at=channel["start"], confirmed=channel["confirmed"],
                        touches=channel["touches"], boundary=wall, supporting_timeframe=interval,
                        relationship=relationships[0]["code"] if relationships else None)
        # A geometry version depends on confirmed evidence, not the market price or poll time.
        anchors = channel.get("anchors", {})
        fingerprint = sha256(dumps([symbol, interval, role, rule, direction, channel["start"], channel["confirmed"],
                                    channel["lower"], channel["upper"], channel["slope"], anchors],
                                   sort_keys=True).encode()).hexdigest()[:24]
        requires_minor_break = (role == "primary" and major is not None and minor is not None and
                                (major["direction"], minor["direction"]) in
                                (("descending", "ascending"), ("ascending", "descending")))
        confirmation_line = None
        if requires_minor_break:
            boundary = "support" if direction == -1 else "resistance"
            level, rate = channel_line(minor, boundary, as_of)
            confirmation_line = dict(price=level, rate=rate, anchor=as_of, boundary=boundary)
            evidence["minor_confirmation"] = dict(boundary=boundary, anchored_at=minor["start"],
                                                  confirmed=minor["confirmed"], touches=minor["touches"])
            fingerprint = sha256(dumps([fingerprint, minor["start"], minor["confirmed"], minor["lower"], minor["upper"], minor["slope"]]).encode()).hexdigest()[:24]
        condition = ("Test the decision zone and close back inside the channel" if rule == "rejection" else
                     "Close beyond the channel, then retest and hold the broken boundary")
        if requires_minor_break:
            condition += f", then close beyond minor {confirmation_line['boundary']}"
        waypoints = [dict(time=as_of, value=price)]
        if rule == "breakout_retest":
            breakout_level = trigger + direction * min(.55 * atr, abs(target-trigger) * .5)
            waypoints.extend([dict(time=as_of+step, value=breakout_level),
                              dict(time=as_of+2*step, value=trigger)])
        else:
            waypoints.append(dict(time=as_of+step, value=trigger))
            if intermediate is not None:
                waypoints.append(dict(time=as_of+2*step, value=intermediate))
        waypoints.append(dict(time=horizon, value=target))
        result.append(dict(id=fingerprint, symbol=symbol, interval=interval, role=role, rule=rule, direction=direction,
                           side="Long" if direction == 1 else "Short", created=as_of, horizon=horizon, origin_price=price,
                           trigger=trigger, trigger_at=as_of+step, midpoint_at=as_of+2*step, intermediate=intermediate,
                           target=target, invalidation=invalidation, decision_low=trigger-buffer,
                           decision_high=trigger+buffer, atr=atr, evidence=evidence, state="Developing",
                           condition=condition, confirmation_line=confirmation_line, waypoints=waypoints,
                           expiration="Unresolved at projection horizon"))
    return result


def advance(plan, state, bar):
    """Consume one chronological completed bar. Ambiguous stop/target bars take the stop."""
    previous = state["last_bar"]
    if bar.start < previous or state["state"] in TERMINAL_STATES:
        return state, None
    if bar.start != previous:
        return state, None
    updated = dict(state, last_bar=bar.end)
    phase = state["state"]
    side = plan["direction"]
    low, high = plan["decision_low"], plan["decision_high"]
    touches = bar.low <= high and bar.high >= low
    reaction = bar.close > high if side == 1 else bar.close < low
    stop = bar.low <= plan["invalidation"] if side == 1 else bar.high >= plan["invalidation"]

    def transition(next_phase, reason):
        updated["state"] = next_phase
        return updated, dict(time=bar.end, state=next_phase, reason=reason)

    if bar.end > plan["horizon"]:
        return transition("Expired", "Projection horizon elapsed")
    if touches and "zone_reached" not in updated:
        updated["zone_reached"] = bar.end
    def confirm(reason):
        if side * (plan["target"] - bar.close) <= 0:
            return transition("Invalidated", "No reward remains at the confirmation close")
        updated.update(confirmed_at=bar.end, confirmed_price=bar.close)
        updated["signal"] = dict(id=plan["id"], time=bar.end, side=side, reference_price=bar.close,
                                 stop=plan["invalidation"], target=plan["target"], executable=False)
        return transition("Confirmed", reason)

    if phase == "Confirmed":
        if stop:
            adverse = max(side * (state["confirmed_price"] - plan["invalidation"]),
                          side * (state["confirmed_price"] - bar.open))
            updated["mae"] = max(state.get("mae", 0), adverse)
            return transition("Invalidated", "Price touched the invalidation level after confirmation")
        favorable = bar.high - state["confirmed_price"] if side == 1 else state["confirmed_price"] - bar.low
        adverse = state["confirmed_price"] - bar.low if side == 1 else bar.high - state["confirmed_price"]
        updated["mfe"] = max(state.get("mfe", 0), favorable)
        updated["mae"] = max(state.get("mae", 0), adverse)
        middle = plan["intermediate"]
        if middle is not None and (bar.high >= middle if side == 1 else bar.low <= middle):
            updated.setdefault("intermediate_reached", bar.end)
        if bar.high >= plan["target"] if side == 1 else bar.low <= plan["target"]:
            return transition("Target reached", "Final target touched after confirmation")
        return updated, None
    if plan["rule"] == "rejection" or phase in ("Breakout detected", "Awaiting retest"):
        if stop:
            return transition("Invalidated", "Price violated the decision zone invalidation level")
    if phase == "Rejection detected":
        if reaction and side * (bar.close - state["reaction_close"]) > 0:
            line = plan.get("confirmation_line")
            if line is None:
                return confirm("A subsequent close followed through on the rejection")
            level = line["price"] + line["rate"] * (bar.start - line["anchor"])
            if side * (bar.close - level) > 0:
                return confirm(f"Rejection followed by a completed close beyond minor {line['boundary']}")
    elif phase in ("Breakout detected", "Awaiting retest"):
        if touches and reaction:
            return confirm("A later candle retested the breakout boundary and held")
        if phase == "Breakout detected":
            return transition("Awaiting retest", "Breakout confirmed by close; retest still required")
    else:
        if plan["rule"] == "breakout_retest" and reaction:
            return transition("Breakout detected", "A completed candle closed beyond the decision zone")
        if plan["rule"] == "rejection" and touches and reaction and side * (bar.close - bar.open) > 0:
            updated["reaction_close"] = bar.close
            return transition("Rejection detected", "Decision zone touched and reclaimed on a directional close")
        if touches and phase != "Awaiting reaction":
            return transition("Awaiting reaction", "Price touched the decision zone")
        distance = max(low-bar.close, bar.close-high, 0)
        if phase == "Developing" and distance <= plan["atr"]:
            return transition("Approaching decision zone", "Price moved within one ATR of the zone")
    return updated, None
