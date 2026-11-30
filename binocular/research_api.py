"""HTTP entry points for isolated research requests."""
import asyncio
from dataclasses import asdict, replace
import json
import re
from threading import Event

import httpx
from fastapi import APIRouter, HTTPException, Query, Request

from .entry import Policy
from .bingx import INTERVALS, gold_contract
from .notifications import Notice
from .research import experiment, history, lab_series, paper_timeline

router = APIRouter(prefix="/api/research")
experiment_slot = asyncio.Lock()


async def run_cancellable(request, function, *args, **kwargs):
    stop = Event()
    worker = asyncio.create_task(asyncio.to_thread(function, *args, cancelled=stop.is_set, **kwargs))
    try:
        while not worker.done():
            if await request.is_disconnected():
                stop.set()
            await asyncio.wait((worker,), timeout=.25)
        return worker.result()
    finally:
        stop.set()
        if not worker.done():
            worker.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)


@router.get("/replay")
async def research_replay(request: Request, strategy: str, symbol: str, interval: str,
                          start: int, end: int, train: int = 0, test: int = 100,
                          embargo: int = 0, holdout: int = 100, expanding: bool = False,
                          capital: float = Query(1000, ge=1, le=1e9),
                          leverage: float = Query(1, ge=1, le=20), paper_rules: bool = False, entry_policy: Policy | None = None):
    scanner = request.app.state.scanner
    exchange = scanner.exchange
    if interval not in INTERVALS or not re.fullmatch(r"[A-Z0-9-]{2,50}-USDT", symbol):
        raise HTTPException(422, "Select a USDT contract and supported interval")
    if strategy not in ("binocular", "gold_asian_reversal", "gold_ny_breakout"):
        raise HTTPException(422, "Unknown replay strategy")
    notifier = request.app.state.notifier
    key = f"{strategy}:{symbol}:{interval}:{start}:{end}:{capital}:{leverage}"
    try:
        config = scanner.config
        if strategy != "binocular":
            runtime = request.app.state.gold if strategy == "gold_asian_reversal" else request.app.state.ny
            config = runtime.config
            symbol = await gold_contract(exchange, config.symbol)
            interval = config.native_interval
        metadata = next((row for row in await exchange.contracts() if row.get("symbol") == symbol), {})
        if not metadata:
            raise ValueError("Select a contract listed by BingX")
        caps = [float(metadata[key]) for key in ("maxLongLeverage", "maxShortLeverage")
                if metadata.get(key) and float(metadata[key]) > 0]
        if caps and leverage > min(caps):
            raise ValueError(f"Leverage is limited to {min(caps):g}× for this contract")
        if strategy == "binocular" and metadata.get("pricePrecision") is not None:
            config = replace(config, tick=10 ** -int(metadata["pricePrecision"]))
        paper_model = None
        if strategy == "binocular" and paper_rules:
            for options in (("quantityPrecision",), ("minSizeCoin", "tradeMinQuantity"),
                            ("minSizeUsd", "tradeMinUSDT")):
                if not any(metadata.get(key) is not None for key in options):
                    raise ValueError("Paper-rule replay requires exchange quantity precision and order minimums")
            risk = replace(scanner.paper.risk, starting_balance=capital, leverage=leverage,
                           entry_policy=entry_policy or scanner.paper.risk.entry_policy)
            if leverage > risk.max_leverage:
                raise ValueError(f"Leverage exceeds the saved paper limit ({risk.max_leverage:g}×)")
            paper_model = (risk, metadata, symbol, interval)
        warmup = max(0, start - 250 * INTERVALS[interval])
        if strategy != "binocular":
            prior_day = config.local(start).date()
            warmup = min(start, config.bounds(prior_day)[0])
            if config.uses_previous_profile or strategy == "gold_ny_breakout":
                warmup = min(warmup, config.reference_window(prior_day)[0])
        if end <= start or start % INTERVALS[interval] or end % INTERVALS[interval]:
            raise ValueError("Align the start and end to the selected candle interval")
        candles, quality = await history(exchange, scanner.database, symbol, interval, max(0, warmup), end, disconnected=request.is_disconnected)
        visible = [row for row in candles if row.start >= start]
        expected = start
        gaps = []
        for row in visible:
            if row.start > expected:
                gaps.append((expected, row.start))
            expected = row.end
        if expected < end:
            gaps.append((expected, end))
        quality.update(available=len(visible), expected=(end-start)//INTERVALS[interval],
                       gap_count=len(gaps), missing_ranges=gaps[:12])
        if not visible:
            raise ValueError("No completed candles in this range")
        daily = None
        if strategy == "binocular" and start >= 86_400_000:
            day = 86_400_000
            first = max(0, start // day * day - (config.hv_length + 2) * day)
            daily_end = end // day * day
            if first < daily_end:
                days, _ = await history(exchange, scanner.database, symbol, "1d", first, daily_end, disconnected=request.is_disconnected)
                daily = {row.start // day: row.close for row in days}
        observed = await exchange.time()
        if metadata:
            with scanner.database:
                scanner.database.execute("INSERT OR IGNORE INTO research_contract VALUES (?,?,?,?)",
                                         (symbol, observed // 86_400_000, observed,
                                          json.dumps(metadata, sort_keys=True)))
        funding, funding_status = (), "Binocular paper rules exclude funding"
        if not paper_model:
            funding_status = "Exchange returned no funding records"
            try:
                funding = await exchange.funding(symbol, start, end)
                if funding:
                    funding_status = "BingX funding records returned for the requested range"
            except (ValueError, KeyError, httpx.HTTPError):
                funding_status = "Historical funding unavailable"
        if (train or paper_model) and gaps:
            raise ValueError("Paper-rule replay and walk-forward require contiguous evaluation candles")
        if train:
            if test < 20 or train < 20 or holdout < 20 or len(visible)//test > 32:
                raise ValueError("Use at least 20 bars per window and at most 32 evaluation folds")
            if experiment_slot.locked():
                raise HTTPException(429, "One walk-forward experiment is already running")
            async with experiment_slot:
                result = await run_cancellable(
                    request, experiment, visible, config, strategy, train=train, test=test,
                    embargo=embargo, holdout=holdout, expanding=expanding, funding=funding, daily=daily,
                    capital=capital, leverage=leverage, paper_model=paper_model)
                notifier.publish(Notice.WALK_FORWARD, f"PAPER RESEARCH · {strategy} walk-forward completed",
                                 f"walk-forward:{result['id']}", scope=strategy)
                return result
        if paper_model:
            fills, metrics = await run_cancellable(request, paper_timeline, candles, config, *paper_model, start, end, daily)
            events = [dict(time=row["time"], kind=row["state"],
                           price=row.get("exit_fill", row["fill_price"]), pnl=row["pnl"],
                           closed="exit_fill" in row and row["state"] != "PARTIAL EXIT",
                           **{field: row[field] for field in ("execution_type", "execution_source", "intended_entry",
                               "confirmation_time", "delay_ms", "entry_deviation_bps", "entry_slippage_bps") if field in row})
                      for row in fills]
            events.extend(metrics["entry_audit"])
            events.sort(key=lambda event: event["time"])
        else:
            events = await asyncio.to_thread(lab_series, candles, config, strategy, start, end, funding, daily, capital, leverage)
        notifier.publish(Notice.REPLAY, f"PAPER RESEARCH · {symbol} {interval} replay ready",
                         f"replay:{key}", scope=strategy)
        return dict(symbol=symbol, interval=interval,
                    assumptions=dict(capital=capital, leverage=leverage, paper_rules=bool(paper_model),
                                     risk_fraction=None if strategy == "binocular" else config.risk_fraction),
                    candles=[asdict(row) for row in visible],
                    events=events, quality=quality, funding=funding, funding_status=funding_status, metadata_observed_at=observed,
                    metadata={key: metadata[key] for key in ("pricePrecision", "quantityPrecision",
                              "tradeMinQuantity", "tradeMinUSDT", "maxLongLeverage", "maxShortLeverage")
                              if key in metadata})
    except (ValueError, KeyError, TypeError, httpx.HTTPError) as error:
        if train and not await request.is_disconnected():
            notifier.publish(Notice.OPTIMIZATION_FAILED, f"PAPER RESEARCH · {strategy} experiment failed",
                             f"experiment-failed:{key}:{train}:{test}:{holdout}:{embargo}", scope=strategy)
        raise HTTPException(422, str(error)) from error
