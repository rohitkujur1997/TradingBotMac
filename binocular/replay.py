from dataclasses import asdict, replace
from math import sqrt
from statistics import mean, stdev

import numpy as np
import pandas as pd

from .strategy import Strategy


def replay(candles, config, *, start=0, fee_bps=5, slippage_bps=2, quantity=1,
           equity=1000, funding=(), daily=None, end=None, entry_filter=None):
    """Apply the source event sequence and separately price simulated fills."""
    engine = Strategy(config)
    engine.external_daily = daily or {}
    positions = None
    trades, series = [], []
    adverse = slippage_bps / 10_000
    fee = fee_bps / 10_000
    for candle in candles:
        if end is not None and candle.start >= end:
            break
        event = engine.update(candle, candle.end)
        series.append({**asdict(candle), **engine.indicators,
                       "event": asdict(event) if event else None})
        if not event:
            continue
        direction = event.signal.side
        if event.state in ("LONG", "SHORT") and candle.start >= start:
            if entry_filter is None or entry_filter(candle.end, direction):
                positions = event.time, event.price * (1 + direction * adverse)
        elif event.state in ("STOP LOSS", "TARGET HIT", "EARLY EXIT", "REVERSAL") and positions:
            entry_time, fill = positions
            exit_fill = event.price * (1 - direction * adverse)
            fees = quantity * (fill + exit_fill) * fee
            funding_paid = sum(direction * quantity * price * rate for stamp, price, rate in funding
                               if entry_time + candle.interval < stamp <= event.time + candle.interval)
            pnl = quantity * (exit_fill - fill) * direction - fees - funding_paid
            trades.append(dict(**asdict(event), signal_price=event.signal.price, fill_price=fill,
                               exit_fill=exit_fill, fees=fees, funding=funding_paid, pnl=pnl))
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
    is_gg = config.indicator == "GG Shot"
    parameter = "gg_sensitivity" if is_gg else "atr_multiple"
    original = getattr(config, parameter)
    candidates = sorted({max(2, min(400, round(original*factor))) if is_gg
                         else round(max(.1, original*factor), 3)
                         for factor in (.75, 1, 1.25)})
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
