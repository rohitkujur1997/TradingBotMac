from collections import defaultdict
from dataclasses import asdict, replace
from datetime import timedelta
from hashlib import sha256
import json
from math import sqrt
from statistics import mean, stdev

from .gold_unified import STRUCTURE_FAMILIES
from .gold import MINUTE, volume_profile
from .paper import GoldPaper, execution_price
from .strategy import Strategy


def replay_candles(candles, end=None):
    """Traverse candles up to an exclusive replay boundary."""
    for candle in candles:
        if end is not None and candle.end > end:
            break
        yield candle


def replay(candles, config, *, start=0, fee_bps=5, slippage_bps=2, quantity=1,
           equity=1000, funding=(), daily=None, end=None, entry_filter=None, leverage=None):
    """Apply the source event sequence and separately price simulated fills."""
    import numpy as np

    engine = Strategy(config)
    engine.external_daily = daily or {}
    positions = None
    trades, series = [], []
    adverse = slippage_bps / 10_000
    fee = fee_bps / 10_000
    balance_at_entry = equity
    for candle in replay_candles(candles, end):
        event = engine.update(candle, candle.end)
        series.append({**asdict(candle), **engine.indicators,
                       "event": asdict(event) if event else None})
        if not event:
            continue
        direction = event.signal.side
        if event.state in ("LONG", "SHORT") and candle.start >= start:
            if entry_filter is None or entry_filter(candle.end, direction):
                fill = execution_price(event.price, direction, adverse)
                size = quantity if leverage is None else max(0, balance_at_entry) * leverage / (fill * (1 + fee * leverage))
                if size > 0:
                    positions = event.time, fill, size
        elif event.state in ("STOP LOSS", "TARGET HIT", "EARLY EXIT", "REVERSAL") and positions:
            entry_time, fill, size = positions
            exit_fill = execution_price(event.price, -direction, adverse)
            fees = size * (fill + exit_fill) * fee
            funding_paid = sum(direction * size * price * rate for stamp, price, rate in funding
                               if entry_time + candle.interval < stamp <= event.time + candle.interval)
            pnl = size * (exit_fill - fill) * direction - fees - funding_paid
            balance_at_entry += pnl
            trades.append(dict(**asdict(event), quantity=size, signal_price=event.signal.price, fill_price=fill,
                               exit_fill=exit_fill, fees=fees, funding=funding_paid, pnl=pnl,
                               holding_minutes=(event.time-entry_time)/MINUTE))
            positions = None
    pnl = [trade["pnl"] for trade in trades]
    equity_curve = equity + np.cumsum(np.asarray(pnl, dtype=float))
    balances = np.concatenate(([equity], equity_curve))
    drawdown = float(np.max(np.maximum.accumulate(balances) - balances))
    balance = equity
    streak = consecutive = 0
    returns = []
    for result in pnl:
        if balance > 0:
            returns.append(result / balance)
        balance += result
        streak = streak + 1 if result < 0 else 0
        consecutive = max(consecutive, streak)
    profits = sum(result for result in pnl if result > 0)
    losses = -sum(result for result in pnl if result < 0)
    volatility = stdev(returns) if len(returns) > 1 else 0
    daily_sharpe = None
    if trades and series:
        import pandas as pd

        close_times = pd.to_datetime([trade["time"] + series[-1]["interval"] for trade in trades],
                                     unit="ms", utc=True)
        daily_index = pd.date_range(
            pd.Timestamp(max(series[0]["start"], start), unit="ms", tz="UTC").normalize(),
            pd.Timestamp(series[-1]["start"] + series[-1]["interval"], unit="ms", tz="UTC").normalize(),
            freq="D")
        daily_pnl = pd.Series(pnl, index=close_times).groupby(close_times.normalize()).sum()
        daily_pnl = daily_pnl.reindex(daily_index, fill_value=0.)
        daily_equity = equity + daily_pnl.cumsum().shift(fill_value=0.)
        daily_returns = daily_pnl[daily_equity > 0] / daily_equity[daily_equity > 0]
        daily_volatility = daily_returns.std()
        if len(daily_returns) > 1 and daily_volatility > 0:
            daily_sharpe = float(sqrt(365) * daily_returns.mean() / daily_volatility)
    return dict(series=series, trades=trades, equity_curve=balances.tolist(), active=asdict(engine.active) if engine.active else None,
                metrics=dict(net_pnl=sum(pnl), max_drawdown=drawdown,
                             profit_factor=profits / losses if losses else None,
                             expectancy=mean(pnl) if pnl else None,
                             average_holding_minutes=mean(trade["holding_minutes"] for trade in trades) if trades else None,
                             trade_sharpe=mean(returns) / volatility if volatility else None,
                             daily_realized_sharpe_annualized=daily_sharpe,
                             win_rate=sum(p > 0 for p in pnl) / len(pnl) if pnl else None,
                             consecutive_losses=consecutive,
                             early_exits=sum(t["state"] == "EARLY EXIT" for t in trades),
                             closed_trades=len(trades)))


def compare(candles, config, **settings):
    return {label: replay(candles, replace(config, follow_through=enabled), **settings)
            for label, enabled in (("enabled", True), ("disabled", False))}


def walk_forward(candles, config, *, windows=3, evaluation_start=0, **settings):
    """Chronological fixed-parameter evaluations with expanding indicator warm-up."""
    if windows < 1 or len(candles) < windows + 1:
        return []
    first_evaluation = next((i for i, bar in enumerate(candles) if bar.start >= evaluation_start), len(candles))
    warm_up = max(1, first_evaluation + (len(candles) - first_evaluation)//2)
    if warm_up >= len(candles):
        return []
    remaining = len(candles) - warm_up
    windows = min(windows, remaining)
    reports = []
    for index in range(windows):
        first = warm_up + remaining * index // windows
        last = warm_up + remaining * (index + 1) // windows
        start, end = candles[first].start, candles[last - 1].end
        result = compare(candles, config, start=start, end=end, **settings)
        reports.append(dict(start=start, end=end,
                            metrics={key: value["metrics"] for key, value in result.items()}))
    return reports


def compare_liquidity(candles, config, shares, baseline, *, threshold=.55, **settings):
    """Only compare on a complete set of pre-close snapshots for candidate entries."""
    start = settings.get("start", 0)
    candidates = {bar["start"] + bar["interval"] for run in baseline.values()
                  for bar in run["series"] if bar["start"] >= start and bar["event"]
                  and bar["event"]["state"] in ("LONG", "SHORT")}
    available = len(candidates.intersection(shares))
    if not candidates or available != len(candidates):
        return dict(covered=available, candidates=len(candidates), variants=None)

    def allows(stamp, side):
        bid_share = shares[stamp]
        return (bid_share if side == 1 else 1 - bid_share) >= threshold

    variants = compare(candles, config, entry_filter=allows, **settings)
    return dict(covered=available, candidates=len(candidates), variants={
        "liquidity_only": variants["disabled"]["metrics"],
        "combined": variants["enabled"]["metrics"],
    })


def optimize_profile(candles, config, *, evaluation_start=0, **settings):
    """Rank a small grid on training only, then score the winner chronologically."""
    eligible = [bar for bar in candles if bar.start >= evaluation_start]
    if len(eligible) < 30:
        return None
    train_start = eligible[0].start
    validation_start = eligible[len(eligible)*3//5].start
    test_start = eligible[len(eligible)*4//5].start
    parameter = "atr_multiple"
    candidates = sorted({round(max(.1, config.atr_multiple * factor), 3) for factor in (.75, 1, 1.25)})
    training = []
    for value in candidates:
        candidate = replace(config, **{parameter: value})
        stats = replay(candles, candidate, start=train_start, end=validation_start, **settings)["metrics"]
        training.append(dict(value=value, metrics=stats))
    eligible_models = [row for row in training if row["metrics"]["closed_trades"] >= 3]
    winner = max(eligible_models, key=lambda row: row["metrics"]["net_pnl"], default=None)
    if winner is None:
        return dict(parameter=parameter, candidate_runs=training, winner=None)
    selected = replace(config, **{parameter: winner["value"]})
    return dict(parameter=parameter, candidate_runs=training, winner=winner["value"],
                validation=replay(candles, selected, start=validation_start, end=test_start, **settings)["metrics"],
                test=replay(candles, selected, start=test_start, **settings)["metrics"])


def replay_gold(candles, config, *, funding=(), start=None, end=None, audit_profile=False, trade_from=None, contract=None, visual=False, cancel=None):
    """Replay ordered closed minutes through the same Gold execution rules as the scanner."""
    state, events, sessions = {"visual": True} if visual else {}, [], {}
    windows, equity_points = {}, []
    configuration_id = None
    if visual:
        snapshot = config.model_dump(mode="json")
        for session in snapshot["sessions"]:
            session["closed_dates"].sort()
        configuration_id = sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()[:16]
    if start is not None and end is not None:
        day = config.local(start).date()
        last_day = config.local(end - 1).date()
        while day <= last_day:
            try:
                bounds = config.bounds(day)
                if bounds[0] < end and bounds[-1] > start:
                    sessions[day.isoformat()] = dict(net_pnl=0., trades=0, status="No session data")
            except ValueError as error:
                sessions[day.isoformat()] = dict(net_pnl=0., trades=0, status=str(error))
            day += timedelta(days=1)
    if getattr(config, "observation_only", False):
        config = config.model_copy(update={"observation_only":False})
    candles_by_start = {row.start: row for row in candles} if config.uses_previous_profile else {}
    references = {}
    funding_by_minute = defaultdict(list)
    for stamp, mark, rate in funding:
        funding_by_minute[stamp // config.candle_interval * config.candle_interval].append((stamp, mark, rate))
    equity = peak = config.starting_balance
    drawdown = consecutive = max_consecutive = 0
    outcomes = []
    holding = []
    entry_times = {}
    previous = None
    equity_curve = [config.starting_balance]
    rejected = defaultdict(int)
    risk_multiples = []
    weekday = defaultdict(float)
    gap_count = 0
    blocked = None
    unified = hasattr(config, "windows")
    for index, candle in enumerate(replay_candles(candles, end)):
        if cancel is not None and index % 128 == 0:
            cancel()
        warming = unified and start is not None and candle.start < start
        if start is not None and candle.start < start and not unified:
            continue
        if previous and candle.start <= previous.start:
            raise ValueError("Replay requires chronological unique candles")
        if previous and previous.end != candle.start:
            gap_count += 1
        previous = candle
        if visual and (candle.start % (60 * MINUTE) == 0 or not windows):
            for window in config.all_session_windows(candle.start):
                if (start is None or window["end"] > start) and (end is None or window["start"] < end):
                    windows[window["id"]] = window
        day = config.local(candle.start).date()
        key = day.isoformat()
        try:
            bounds = config.bounds(day)
        except ValueError as error:
            bounds = None
            sessions.setdefault(key, dict(net_pnl=0., trades=0, status=str(error)))
        if not unified and not state.get("position") and (bounds is None or not bounds[0] <= candle.start < bounds[-1]):
            continue
        summary = sessions.setdefault(key, dict(net_pnl=0., trades=0, status="Incomplete session"))
        if config.uses_previous_profile and bounds and day not in references:
            try:
                first, last = config.reference_window(day)
                if last > candle.start:
                    raise ValueError("Profile reference has not closed")
                source = [candles_by_start[stamp] for stamp in range(first,last,config.candle_interval)]
                references[day] = volume_profile(source, first, last, config)
            except (KeyError, ValueError):
                references[day] = None
        try:
            updates = GoldPaper.step(state, candle, bounds, config,
                                     funding=funding_by_minute.get(candle.start, ()), reference=references.get(day),
                                     eligible=not warming and (trade_from is None or candle.start >= trade_from),
                                     audit_profile=audit_profile, contract=contract, historical=True)
        except ValueError as error:
            blocked = str(error)
            summary["status"] = "Blocked by position data gap"
            break
        if bounds:
            summary["status"] = ("Incomplete session" if state["gap"] or not state["levels"]
                                 else "Profile available")
        if warming:
            events.extend(event for event in updates if event.get("window") is not None)
            continue
        events.extend(updates)
        for event in updates:
            summary["net_pnl"] += event.get("pnl", 0)
            weekday[day.strftime("%A")] += event.get("pnl", 0)
            if event["kind"] in ("Entry skipped", "Profile unavailable"):
                rejected[event["reason"]] += 1
            if event["kind"] == "Entry":
                entry_times[event["id"]] = (event["time"], event.get("initial_risk"))
            if event["kind"] in ("Target", "Stop", "Early exit", "Liquidation"):
                opened, risk = entry_times.pop(event["entry_id"], (event["time"], None))
                holding.append(event["time"] - opened)
                pnl = event["trade_pnl"]
                if risk:
                    risk_multiples.append(pnl / risk)
                outcomes.append(pnl)
                summary["trades"] += 1
                consecutive = consecutive + 1 if pnl < 0 else 0
                max_consecutive = max(consecutive, max_consecutive)
        account = GoldPaper.account(state, config)
        equity = account["balance"] + account["unrealized"]
        equity_curve.append(equity)
        if visual:
            equity_points.append(dict(time=candle.end, equity=equity, realized=account["balance"]))
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    gain = sum(p for p in outcomes if p > 0)
    loss = -sum(p for p in outcomes if p < 0)
    count = len(outcomes)
    presentation = {}
    if visual:
        entries = [event for event in events if event["kind"] == "Entry"]
        confirmations = sum(event["kind"] == "Confirmed" for event in events)
        execution = dict(confirmed=confirmations, executed=len(entries),
                         rejected=sum(event["kind"] == "Entry skipped" for event in events),
                         expired=sum(event["kind"] == "Entry expired" for event in events),
                         pending_at_end=bool(state.get("replay_market_entry")),
                         execution_rate=len(entries) / confirmations if confirmations else None)
        for key in ("entry_deviation_bps", "entry_slippage_bps", "delay_ms"):
            values = [event[key] for event in entries if key in event]
            execution[f"average_{key}"] = mean(values) if values else None
        presentation = dict(session_instances=sorted(windows.values(), key=lambda row: (row["start"], row["name"])),
                            equity_points=equity_points, configuration_id=configuration_id, execution=execution,
                            breakdown=gold_breakdown(events, config))
    return dict(**presentation, events=events, sessions=sessions, candles=sum((start is None or row.start >= start) and (end is None or row.end <= end) for row in candles), gaps=gap_count,
                blocked=blocked, account=GoldPaper.account(state, config), closed_trades=count,
                complete_profiles=sum(row["status"] == "Profile available" for row in sessions.values()),
                win_rate=sum(p > 0 for p in outcomes) / count if count else None,
                profit_factor=gain / loss if loss else None, max_drawdown=drawdown,
                net_pnl=state.get("realized", 0), ending_equity=equity,
                expectancy=sum(outcomes) / count if count else None,
                average_holding_minutes=mean(holding) / MINUTE if holding else None,
                max_consecutive_losses=max_consecutive, equity_curve=equity_curve,
                weekday_pnl=dict(weekday), rejected_signals=dict(rejected), realized_r=risk_multiples,
                profile_method="OHLCV estimate. Volume is spread across each candle's price range.")


def gold_breakdown(events, config):
    active = {event.get("family") for event in events}
    families = ("breakout", "reversal", *(family for family in STRUCTURE_FAMILIES if family in active))
    groups = {(session.name, family): dict(session=session.name, family=family, candidates=0,
              confirmed=0, rejected=0, entries=0, wins=0, losses=0, net=0., fees=0., gross=0.,
              profit_factor=None, expectancy=None, win_rate=None, realized_r=None, max_drawdown=None,
              expired=0, closed=0, longs=0, shorts=0, breakeven=0, tp=0, sl=0, early=0,
              funding=0., spread=0., slippage=0., long_net=0., short_net=0., realized_curve=[])
              for session in config.sessions for family in families}
    entries = {event["id"]: event for event in events if event["kind"] == "Entry"}
    outcomes, multiples = defaultdict(list), defaultdict(list)
    for event in events:
        kind = event["kind"]
        entry = entries.get(event.get("entry_id"), event)
        key = entry.get("session_name"), entry.get("family")
        if key not in groups:
            continue
        group = groups[key]
        name = {"Candidate": "candidates", "Confirmed": "confirmed", "Entry skipped": "rejected", "Entry": "entries", "Entry expired": "expired", "Expired": "expired",
                "Target": "tp", "Stop": "sl", "Early exit": "early"}.get(kind)
        if name:
            group[name] += 1
        if kind == "Entry" and event.get("side") in (1, -1):
            group["longs" if event["side"] == 1 else "shorts"] += 1
        if kind == "Funding":
            group["funding"] += event.get("pnl", 0)
        for cost in ("spread", "slippage"):
            group[cost] += event.get(cost, 0)
        if entry.get("side") in (1, -1):
            group["long_net" if entry["side"] == 1 else "short_net"] += event.get("pnl", 0)
        group["net"] += event.get("pnl", 0)
        if event.get("pnl"):
            group["realized_curve"].append(dict(time=event["time"], net=group["net"]))
        group["peak"] = max(group.get("peak", 0), group["net"])
        group["max_drawdown"] = max(group["max_drawdown"] or 0, group["peak"] - group["net"])
        group["fees"] += event.get("fee", 0)
        if kind != "Funding":
            group["gross"] += event.get("pnl", 0) + event.get("fee", 0)
        if kind in ("Stop", "Target", "Early exit", "Manual close", "Liquidation") and "trade_pnl" in event:
            pnl = event["trade_pnl"]
            group["closed"] += 1
            group["breakeven"] += abs(pnl) < 1e-9
            group["wins"] += pnl >= 1e-9
            group["losses"] += pnl <= -1e-9
            outcomes[key].append(pnl)
            if entry.get("initial_risk"):
                multiples[key].append(pnl / entry["initial_risk"])
    for key, pnl in outcomes.items():
        loss = -sum(value for value in pnl if value < 0)
        groups[key]["profit_factor"] = sum(value for value in pnl if value > 0) / loss if loss else None
        groups[key]["expectancy"] = mean(pnl)
        groups[key]["win_rate"] = groups[key]["wins"] / len(pnl)
        groups[key]["realized_r"] = mean(multiples[key]) if multiples[key] else None
    for group in groups.values():
        group.pop("peak", None)
        curve = group["realized_curve"]
        if len(curve) > 200:
            group["realized_curve"] = [curve[index * (len(curve)-1)//199] for index in range(200)]
    return list(groups.values())


def gold_window_trial(candles, configs, *, funding, start, end, holdout=False, contract=None, visual=False):
    """Compare fixed windows on identical local-session boundaries."""
    config = configs[0]
    first_day, last_day = config.local(start).date(), config.local(end - 1).date()
    day = first_day
    boundaries = []
    while day <= last_day:
        try:
            observation, _, _, close = config.bounds(day)
            if start <= observation and close <= end:
                boundaries.append(observation)
        except ValueError:
            pass
        day += timedelta(days=1)
    if holdout and len(boundaries) < 3:
        raise ValueError("Gold holdout needs at least three full session windows")
    cutoff = boundaries[len(boundaries)*2//3] if holdout else start
    runs = [replay_gold(candles, settings, funding=funding, start=cutoff, end=end, contract=contract, visual=visual)
            for settings in configs]
    folds = []
    for index in range(1, len(boundaries)):
        first = boundaries[index]
        last = boundaries[index+1] if index+1 < len(boundaries) else end
        audits = [replay_gold(candles, settings, funding=funding, start=first, end=last, contract=contract)
                  for settings in configs]
        folds.append(dict(start=first, end=last, windows=[
            {key: audit[key] for key in ("net_pnl", "closed_trades", "complete_profiles", "blocked")}
            for audit in audits]))
    return runs, folds, cutoff
