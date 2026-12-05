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
