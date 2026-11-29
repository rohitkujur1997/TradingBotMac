"""Replay Lab data and experiments. This module never writes a paper ledger."""
from dataclasses import asdict, replace
from hashlib import sha256
from itertools import groupby
import json

from .bingx import INTERVALS, NATIVE, native_interval
from .domain import Candle, aggregate
from .replay import replay, replay_gold


async def history(exchange, db, symbol, interval, start, end):
    native = native_interval(interval)
    width, target = NATIVE[native], INTERVALS[interval]
    if start < 0 or start % target or end % target or not 0 < end - start <= 12_000 * width:
        raise ValueError("Choose aligned UTC boundaries covering at most 12,000 native candles")
    now = await exchange.time()
    if end > now:
        raise ValueError("Choose an end time at or before the latest completed candle")
    values = db.execute("""SELECT start, interval, open, high, low, close, volume FROM research_candle
                         WHERE symbol=? AND interval=? AND start>=? AND start<? ORDER BY start""",
                        (symbol, width, start, end)).fetchall()
    rows = {value[0]: Candle(*value) for value in values}
    downloaded = 0
    for present, stamps in groupby(range(start, end, width), key=rows.__contains__):
        if present:
            continue
        missing = list(stamps)
        for index in range(0, len(missing), 500):
            first = missing[index]
            last = missing[min(index + 499, len(missing) - 1)] + width
            page = await exchange.candles(symbol, native, limit=(last-first)//width,
                                          startTime=first, endTime=last-1)
            valid = {row.start: row for row in aggregate(
                (row for row in page if first <= row.start < last), width, now)}
            with db:
                db.executemany("""INSERT OR IGNORE INTO research_candle VALUES (?,?,?,?,?,?,?,?,?,?)""",
                               ((symbol, width, row.start, row.open, row.high, row.low, row.close,
                                 row.volume, now, "BingX REST") for row in valid.values()))
            rows.update(valid)
            downloaded += len(valid)
    candles = aggregate(rows.values(), target, now)
    return candles, dict(expected=(end-start)//target, available=len(candles),
                         downloaded_native=downloaded, cached_native=len(values), source="BingX REST")


def lab_series(candles, config, strategy, start, end, funding=(), daily=None, capital=None, leverage=None):
    if strategy == "binocular":
        result = replay(candles, config, start=start, end=end, funding=funding, daily=daily,
                        **({"equity": capital, "leverage": leverage} if capital is not None else {}))
        exits = {trade["time"]: trade["pnl"] for trade in result["trades"]}
        frames = [{"time": bar["start"] + bar["interval"], "kind": bar["event"]["state"],
                   "price": bar["event"]["price"],
                   **({"pnl": exits[bar["start"]], "closed": True} if bar["start"] in exits else {})} for bar in result["series"]
                  if bar["start"] >= start and bar["event"]]
    else:
        if capital is not None:
            config = config.model_copy(update={"starting_balance": capital, "leverage": leverage})
        result = replay_gold(candles, config, start=None, end=end, funding=funding, audit_profile=True, trade_from=start)
        frames = [{"time": event["time"], "kind": event["kind"], "price": event.get("fill", event.get("price")),
                   **({"closed": True} if event["kind"] in ("Target", "Stop") else {}),
                   **{name: event[name] for name in ("vah", "val", "poc", "pnl", "reason", "detail", "stop", "target", "net_reward_per_unit", "net_risk_per_unit") if name in event}}
                  for event in result["events"] if event["time"] > start or (event["time"] == start and event["kind"] == "Profile frozen")]
    return sorted(frames, key=lambda item: item["time"])


def experiment(candles, config, strategy, *, train, test, embargo, holdout, expanding, funding=(), daily=None, capital=None, leverage=None, cancelled=lambda: False):
    if min(train, test, holdout) < 1 or embargo < 0 or train + test + embargo + holdout > len(candles):
        raise ValueError("Insufficient candles for the selected training, test, embargo and holdout windows")
    if strategy == "binocular":
        candidates = [config, replace(config, follow_through=not config.follow_through)]
        labels = ["Configured follow-through", "Alternate follow-through"]
    elif strategy == "gold_ny_breakout":
        labels = ["Opening range", "Previous session"]
        candidates = [config.model_copy(update={"profile_variant": variant})
                      for variant in ("opening_range", "previous_session")]
    else:
        from datetime import datetime, timedelta
        profile_end = (datetime.combine(datetime.today(), config.profile_end) + timedelta(minutes=5)).time()
        candidates = [config, type(config)(**{**config.model_dump(), "profile_end": profile_end})]
        labels = ["Configured profile", "Profile ends five minutes later"]

    def evaluate(rows, candidate, first, end):
        if strategy == "binocular":
            result = replay(rows, candidate, start=first, end=end, funding=funding, daily=daily,
                            **({"equity": capital, "leverage": leverage} if capital is not None else {}))
            return {**result["metrics"], "trades": result["trades"]}
        if capital is not None:
            candidate = candidate.model_copy(update={"starting_balance": capital, "leverage": leverage})
        result = replay_gold(rows, candidate, start=first, end=end, funding=funding)
        return {key: result[key] for key in ("net_pnl", "max_drawdown", "closed_trades",
                                             "win_rate", "profit_factor", "expectancy", "events")}

    def fold(left, split, first, end):
        if cancelled():
            raise ValueError("Experiment cancelled")
        training = candles[left:split]
        scores = [evaluate(training, candidate, training[0].start, training[-1].end)
                  for candidate in candidates]
        selected = max(range(len(scores)), key=lambda index: (scores[index]["net_pnl"], -index))
        # Only data through the evaluation end reaches the evaluator. Earlier bars warm indicators.
        rows = candles[left:end]
        run = evaluate(rows, candidates[selected], candles[first].start, rows[-1].end)
        baseline = evaluate(rows, candidates[0], candles[first].start, rows[-1].end)
        return dict(training_start=training[0].start, training_end=training[-1].end,
                    test_start=candles[first].start, test_end=rows[-1].end,
                    selected=labels[selected], training_pnl=[score["net_pnl"] for score in scores],
                    evaluation=run, baseline_pnl=baseline["net_pnl"])

    dev_end = len(candles) - holdout
    folds = []
    for first in range(train+embargo, dev_end-test+1, test):
        split = first - embargo
        folds.append(fold(0 if expanding else split-train, split, first, first+test))
    split = dev_end - embargo
    if split < train:
        raise ValueError("Insufficient training candles before the final holdout")
    final = fold(0 if expanding else split-train, split, dev_end, len(candles))
    setup = dict(train=train, test=test, embargo=embargo, holdout=holdout, expanding=expanding)
    identity = [strategy, str(config), setup, [asdict(row) for row in candles], funding, daily, capital, leverage]
    return dict(id=sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:20],
                folds=folds, holdout=final, labels=labels,
                out_of_sample_pnl=sum(row["evaluation"]["net_pnl"] for row in folds))
