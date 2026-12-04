"""One bounded Gold research job per backend, with independent chronological replays."""
import asyncio
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict
import gzip
from functools import lru_cache
from itertools import chain, islice, product
import json
import logging
from threading import Event
from time import time
from uuid import uuid4

from .domain import Candle
from .gold import MINUTE, _volume_profile, profile_cache
from types import SimpleNamespace
from shutil import disk_usage
import sqlite3
from pathlib import Path
from contextlib import closing
from .gold_search import CONFIRM_AT, SearchOptions, refine_candidates, search_candidates, search_plan
from .gold_presets import effective_config
from .gold_unified import DAY, UnifiedGoldConfig, instrument_terms
from .replay import replay_gold
from .research import history

FIELDS = ("enforce_min_net_rr", "enforce_session_risk_limit", "require_positive_net_reward")
VERSION = "Unified Gold market replay / Boolean filters v1"
EXITS = {"Target", "Stop", "Early exit", "Manual close", "Liquidation"}
log = logging.getLogger(__name__)
RUN_STORAGE_LIMIT = 128 * 1024**2


def combinations():
    return tuple(dict(zip(FIELDS, flags)) for flags in product((False, True), repeat=len(FIELDS)))


def pack(value):
    return gzip.compress(json.dumps(value, separators=(",", ":")).encode(), compresslevel=3)


def unpack(value):
    return json.loads(gzip.decompress(value))


class JobCancelled(Exception):
    pass


def check_cancel(flag):
    if flag.is_set():
        raise JobCancelled()


def _equity_peaks(equity, initial):
    peak = initial
    for point in equity:
        peak = max(peak, point["equity"])
        yield point, peak


def metrics(run, initial, start):
    events = [event for event in run["events"] if event["time"] >= start]
    counts = Counter(event["kind"] for event in events if event.get("execution_eligible") is not False)
    entries = [event for event in events if event["kind"] == "Entry"]
    closes = [event for event in events if event["kind"] in EXITS]
    costs = run["account"]
    equity = run["equity_points"]
    stride = max(1, len(equity) // 400)
    sampled = equity[::stride]
    if equity and sampled[-1] != equity[-1]:
        sampled.append(equity[-1])
    realized = run["net_pnl"]
    drawdown = run["max_drawdown"]
    return dict(
        candidates=counts["Candidate"], confirmed=counts["Confirmed"], rejected=counts["Entry skipped"],
        expired=counts["Entry expired"], entries=len(entries), longs=sum(e["side"] == 1 for e in entries),
        shorts=sum(e["side"] == -1 for e in entries), tp=counts["Target"], sl=counts["Stop"],
        early=counts["Early exit"], closed=len(closes), gross=sum(e.get("gross_pnl", 0) for e in events),
        fees=costs["fees"], spread=costs["spread"], slippage=costs["slippage"], funding=costs["funding_pnl"],
        net=realized, return_pct=(run["ending_equity"] / initial - 1) * 100,
        ending_equity=run["ending_equity"], drawdown=drawdown,
        drawdown_pct=max((100*(peak-p["equity"])/peak for p, peak in _equity_peaks(equity, initial)), default=0), win_rate=run["win_rate"],
        profit_factor=run["profit_factor"], expectancy=run["expectancy"], losses=run["max_consecutive_losses"],
        risk_adjusted=realized / drawdown if drawdown > 0 else None, blocked=run["blocked"],
        candles=run["candles"], equity=sampled, breakdown=run["breakdown"],
        direction=[dict(side=side, trades=len(items), net=sum(e["trade_pnl"] for e in items))
                   for side in (1, -1) for items in [[e for e in closes if e["side"] == side]]],
        warnings=dict(Counter(w for event in events if event["kind"] in ("Entry", "Entry skipped")
                              for w in (event.get("diagnostics") or {}).get("entry_filter_warnings", ()))),
        rejection_reasons=dict(Counter(event.get("reason_code") or event.get("reason") or "Unknown"
                                       for event in events if event["kind"] == "Entry skipped")),
    )


def counterfactual(run, start):
    closed = {event.get("entry_id"): event["trade_pnl"] for event in run["events"]
              if event["kind"] in EXITS and event["time"] >= start}
    return ({event["signal_id"]: closed[event["id"]] for event in run["events"] if event["kind"] == "Entry"
             and event.get("signal_id") and event["id"] in closed},
            {event["signal_id"]: event["reason"] for event in run["events"]
             if event["kind"] == "Entry skipped" and event.get("signal_id") and
             (event.get("reason_code") in ("NET_RR_BELOW_MINIMUM", "NONPOSITIVE_NET_REWARD")
              or event.get("reason") == "Session risk limit") and event["time"] >= start})


def period_bounds(manifest, period):
    if period == "train":
        return manifest["start"], manifest["split"]
    if period == "validation":
        return manifest["split"], manifest.get("test_start", manifest["end"])
    return manifest["test_start"], manifest["end"]


def replay_period(rows, funding, terms, config, manifest, period, flag):
    start, end = period_bounds(manifest, period)
    first = bisect_left(rows, max(0, start-DAY), key=lambda bar: bar.start)
    last = bisect_left(rows, end, key=lambda bar: bar.start)
    return replay_gold(rows[first:last], config, start=start, end=end, funding=funding,
                       contract=terms, visual=True, cancel=lambda: check_cancel(flag))


def evaluate_combination(rows, funding, terms, config, manifest, flag, retain=True):
    start, split = manifest["start"], manifest["split"]
    train = replay_period(rows, funding, terms, config, manifest, "train", flag)
    validation = replay_period(rows, funding, terms, config, manifest, "validation", flag)
    summary = dict(train=metrics(train, config.starting_balance, start),
                   validation=metrics(validation, config.starting_balance, split))
    matches = {"train": counterfactual(train, start), "validation": counterfactual(validation, split)}
    check_cancel(flag)
    raw = {period: {key: run[key] for key in
                    ("events", "session_instances", "equity_points", "configuration_id", "breakdown")}
           for period, run in (("train", train), ("validation", validation))}
    return summary, pack(raw) if retain else b"", matches


def research_candidates(config, search, blocks, effective, training):
    candidates = search_candidates(config, search, blocks, effective)
    if search.mode != "advanced":
        yield from candidates
        return
    total = min(search.budget, effective)
    initial = max(1, total * 3 // 4)
    seen = set()
    for candidate, settings in islice(candidates, initial):
        seen.add(tuple(sorted(settings.items())))
        yield candidate, settings
    if len(seen) >= total:
        return
    leaders = sorted(training, key=lambda item: (-item[0], item[1]))[:5]
    neighbors = refine_candidates(config, blocks, (item[2] for item in leaders))
    for candidate, settings in chain(neighbors, candidates):
        key = tuple(sorted(settings.items()))
        if key not in seen:
            seen.add(key)
            yield candidate, settings
        if len(seen) >= total:
            break


class GoldOptimization:
    def __init__(self, worker):
        self.worker = worker
        self.db = worker.scanner.database
        self.task = None
        self.flag = None
        self.active = None
        self.holdout_lock = asyncio.Lock()
        self.query_slots = asyncio.Semaphore(2)
        with self.db:
            self.db.execute("UPDATE gold_filter_run SET status='interrupted' WHERE status IN ('loading','running')")

    def start(self, config, start, end, search=None):
        if self.holdout_lock.locked() or (self.task and not self.task.done()):
            raise ValueError("A Gold research job is already running")
        if start < 0 or start % MINUTE or end % MINUTE or not 2 * DAY <= end - start <= 180 * DAY:
            raise ValueError("Choose minute-aligned dates spanning 2 to 180 days")
        search = search or SearchOptions()
        raw, effective, total, blocks = search_plan(config, search)
        if total > 2**63-1:
            raise ValueError("Search space exceeds SQLite configuration ID capacity")
        if total >= CONFIRM_AT and not search.confirmed_large_job:
            raise ValueError(f"Confirm this {total}-configuration research job")
        identifier = uuid4().hex
        manifest = dict(start=start, end=end, warmup=max(0, start-DAY),
                        split=start+(end-start)//MINUTE*(6 if search.robust else 7)//10*MINUTE,
                        search=search.model_dump(), raw=raw, effective=effective, total=total,
                        config=config.model_dump(mode="json"), version=VERSION if search.mode == "quick" else "Unified Gold parameter search v2")
        if search.robust:
            manifest["test_start"] = start+(end-start)//MINUTE*8//10*MINUTE
        with self.db:
            self.db.execute("INSERT INTO gold_filter_run VALUES (?,?,'loading',?,NULL)",
                            (identifier, int(time()), json.dumps(manifest)))
        self.active, self.flag = identifier, Event()
        self.task = asyncio.create_task(self.run(identifier, config, manifest, self.flag, search, blocks, effective))
        return self.read(identifier, 0)

    def status(self, identifier, status, manifest):
        with self.db:
            self.db.execute("UPDATE gold_filter_run SET status=?,manifest=? WHERE id=?",
                            (status, json.dumps(manifest), identifier))

    async def run(self, identifier, config, manifest, flag, search, blocks, effective):
        start, end = manifest["start"], manifest["end"]
        try:
            saved = self.db.execute("SELECT candles FROM gold_filter_run WHERE id=?", (identifier,)).fetchone()[0]
            if saved and "funding_input" in manifest:
                candles = saved
                rows = await asyncio.to_thread(lambda: tuple(Candle(**bar) for bar in unpack(saved)))
                funding, terms = manifest["funding_input"], manifest["contract"]
            else:
                exchange = self.worker.exchange
                if end > await exchange.time():
                    raise ValueError("Choose a completed historical end time")
                terms = await instrument_terms(exchange)
                funding = []
                try:
                    for first in range(start, end, 30 * DAY):
                        check_cancel(flag)
                        funding.extend(await exchange.funding(config.symbol, first, min(end, first+30*DAY)-1))
                except JobCancelled:
                    raise
                except (ValueError, KeyError, OSError) as error:
                    raise ValueError("BingX funding history unavailable") from error
                rows = []
                for first in range(manifest["warmup"], end, 7 * DAY):
                    check_cancel(flag)
                    chunk, _ = await history(exchange, self.db, config.symbol, "1m", first,
                                             min(end, first+7*DAY), disconnected=lambda: self.cancelled(flag))
                    rows.extend(chunk)
                check_cancel(flag)
                rows = tuple(rows)
                funding = tuple(sorted(set(funding)))
                periods = ("train", "validation", "test") if search.robust else ("train", "validation")
                manifest.update(contract=terms, funding_records=len(funding), funding_input=funding,
                                coverage={period: dict(expected=(last-first)//MINUTE,
                                                      available=sum(first <= bar.start < last for bar in rows))
                                          for period in periods for first, last in [period_bounds(manifest, period)]})
                if any(not item["available"] for item in manifest["coverage"].values()):
                    raise ValueError("No candles available in one or both evaluation periods")
                candles = await asyncio.to_thread(lambda: pack([asdict(bar) for bar in rows]))
                check_cancel(flag)
                with self.db:
                    self.db.execute("UPDATE gold_filter_run SET candles=?,manifest=? WHERE id=?",
                                    (candles,json.dumps(manifest),identifier))
            manifest.pop("error", None)
            self.status(identifier, "running", manifest)
            baseline = None
            stored_bytes = len(candles)
            shortlist, training_scores = [], []
            completed = 0
            if search.mode == "grid":
                completed, size = self.db.execute("""SELECT coalesce(max(combination),0),
                    coalesce(sum(length(summary)+length(replay)),0) FROM gold_filter_result WHERE run_id=?""",
                    (identifier,)).fetchone()
                stored_bytes += size
                if completed:
                    from .gold_consensus import ConsensusQuery
                    _, leaders = self.ranked(identifier, ConsensusQuery(period="train", minimum_closed=search.minimum_trades), limit=5)
                    shortlist = [(row, effective_config(manifest,row)) for row in leaders]
                candidates = search_candidates(config, search, blocks, effective, completed)
            else:
                candidates = research_candidates(config, search, blocks, effective, training_scores)

            @lru_cache(maxsize=128)
            def cached_profile(bars, first, last, interval, mode, bins, area):
                return _volume_profile(bars, first, last, SimpleNamespace(
                    candle_interval=interval, profile_mode=mode, bins=bins, value_area=area))

            def evaluate(candidate):
                token = profile_cache.set(cached_profile)
                try:
                    return evaluate_combination(rows, funding, terms, candidate, manifest, flag, search.mode=="quick")
                finally:
                    profile_cache.reset(token)

            async def trials():
                batch_size = 2 if search.mode == "grid" else 1
                while batch := list(islice(candidates, batch_size)):
                    check_cancel(flag)
                    outcomes = await asyncio.gather(*(asyncio.to_thread(evaluate, candidate)
                                                      for candidate, _ in batch), return_exceptions=True)
                    for result in outcomes:
                        if isinstance(result, BaseException):
                            raise result
                    for (candidate, settings), outcome in zip(batch, outcomes):
                        yield candidate, settings, outcome

            number = completed
            async for candidate, settings, (summary, replay, matched) in trials():
                number += 1
                if number % 32 == 1:
                    location = self.db.execute("PRAGMA database_list").fetchone()[2]
                    if location and disk_usage(location).free < 256*1024**2:
                        raise ValueError("Insufficient free disk space. Free space before resuming this research job.")
                if search.mode == "grid":
                    for phase in ("train", "validation"):
                        summary[phase]["equity"] = []
                        for group in summary[phase]["breakdown"]:
                            group.pop("realized_curve", None)
                check_cancel(flag)
                if search.mode == "quick" and baseline is None:
                    baseline = matched
                for period in ("train", "validation"):
                    fills = baseline[period][0] if baseline is not None else {}
                    rejected = matched[period][1]
                    values = [fills[key] for key in fills.keys() & rejected.keys()]
                    summary[period]["paired_vs_all_off"] = dict(matched=len(values), profitable=sum(v>0 for v in values),
                                                                 losing=sum(v<0 for v in values), net=sum(values))
                summary.update(id=number, filters={key: settings[key] for key in FIELDS}, parameters=settings)
                if summary["train"]["closed"] >= search.minimum_trades and not summary["train"]["blocked"]:
                    shortlist.append((summary, candidate))
                    shortlist.sort(key=lambda item: (-item[0]["train"]["net"], item[0]["id"]))
                    del shortlist[5:]
                    if search.mode == "advanced":
                        training_scores.append((summary["train"]["net"], number, settings))
                encoded = json.dumps(summary, separators=(",", ":"))
                stored_bytes += len(encoded.encode()) + len(replay)
                if search.mode != "grid" and stored_bytes > RUN_STORAGE_LIMIT:
                    raise ValueError("Research storage limit reached. Completed configurations are saved.")
                with self.db:
                    self.db.execute("INSERT INTO gold_filter_result VALUES (?,?,?,?)",
                                    (identifier, number, encoded, replay))
            if search.robust and shortlist:
                training = sorted(shortlist, key=lambda item: (-item[0]["train"]["net"], item[0]["id"]))[:5]
                eligible = [item for item in training if item[0]["validation"]["closed"] >= search.minimum_trades
                            and not item[0]["validation"]["blocked"]]
                if not eligible:
                    self.status(identifier, "completed", manifest)
                    return
                winner, candidate = max(eligible, key=lambda item: (item[0]["validation"]["net"], -item[0]["id"]))
                test = await asyncio.to_thread(replay_period, rows, funding, terms, candidate, manifest, "test", flag)
                check_cancel(flag)
                winner["test"] = metrics(test, candidate.starting_balance, manifest["test_start"])
                manifest["selected"] = winner["id"]
                with self.db:
                    self.db.execute("UPDATE gold_filter_result SET summary=? WHERE run_id=? AND combination=?",
                                    (json.dumps(winner), identifier, winner["id"]))
            if search.walk_forward and shortlist:
                best, candidate = min(shortlist, key=lambda item: (-item[0]["train"]["net"], item[0]["id"]))
                first, last = period_bounds(manifest, "validation")
                boundaries = [first, first+(last-first)//MINUTE//2*MINUTE, last]
                folds = []
                for left, right in zip(boundaries, boundaries[1:]):
                    check_cancel(flag)
                    fold = manifest | {"split": left, "test_start": right}
                    trial = await asyncio.to_thread(replay_period, rows, funding, terms, candidate, fold, "validation", flag)
                    folds.append(dict(start=left, end=right, net=trial["net_pnl"],
                                      drawdown=trial["max_drawdown"], closed=trial["closed_trades"], blocked=trial["blocked"]))
                manifest["walk_forward"] = dict(configuration=best["id"], folds=folds)
            self.status(identifier, "completed", manifest)
        except JobCancelled:
            self.status(identifier, "cancelled", manifest)
        except Exception as error:
            if flag.is_set():
                self.status(identifier, "cancelled", manifest)
            else:
                log.warning("Gold optimization failed (%s)", type(error).__name__)
                manifest["error"] = str(error) if isinstance(error, ValueError) else "Gold history or replay unavailable; see local backend logs"
                self.status(identifier, "failed", manifest)

    def resume(self, identifier):
        if self.holdout_lock.locked() or (self.task and not self.task.done()):
            raise ValueError("A Gold research job is already running")
        job = self.db.execute("SELECT status,manifest FROM gold_filter_run WHERE id=?", (identifier,)).fetchone()
        if not job or job[0] not in ("cancelled", "interrupted", "failed"):
            raise ValueError("This optimization cannot be resumed")
        manifest = json.loads(job[1])
        search = SearchOptions.model_validate(manifest.get("search", {}))
        if search.mode != "grid":
            raise ValueError("Resume is available for exhaustive jobs")
        config = UnifiedGoldConfig.model_validate(manifest["config"])
        _, effective, total, blocks = search_plan(config, search)
        if total != manifest.get("total"):
            raise ValueError("Search definition changed. Start a new optimization.")
        self.active, self.flag = identifier, Event()
        self.status(identifier, "loading", manifest)
        self.task = asyncio.create_task(self.run(identifier, config, manifest, self.flag, search, blocks, effective))
        return self.read(identifier, 0)

    @staticmethod
    async def cancelled(flag):
        return flag.is_set()

    def cancel(self, identifier):
        if identifier == self.active and self.task and not self.task.done():
            self.flag.set()
        return self.read(identifier, 0)

    async def close(self):
        if self.task and not self.task.done():
            self.flag.set()
            await self.task

    def result(self, identifier, combination):
        row = self.db.execute("SELECT summary FROM gold_filter_result WHERE run_id=? AND combination=?",
                              (identifier, combination)).fetchone()
        return json.loads(row[0]) if row else None

    async def ranked_page(self, identifier, query, **options):
        return await self.ranked_query(identifier, query, lambda count, rows: dict(total=count, results=list(rows)),
                                       **options)

    async def ranked_query(self, identifier, query, consume, **options):
        location = self.db.execute("PRAGMA database_list").fetchone()[2]
        if not location:
            return consume(*self.ranked(identifier, query, **options))
        def work():
            with closing(sqlite3.connect(Path(location).as_uri()+"?mode=ro", uri=True)) as reader:
                reader.execute("BEGIN")
                proxy = object.__new__(GoldOptimization)
                proxy.db = reader
                return consume(*proxy.ranked(identifier, query, **options))
        async with self.query_slots:
            return await asyncio.to_thread(work)

    def ranked(self, identifier, query, *, offset=0, limit=None, positive_only=False):
        period = query.period
        score = f"json_extract(summary,'$.{period}.{query.metric}')"
        leaderboard = hasattr(query,"descending")
        clauses = ["run_id=?", f"json_extract(summary,'$.{period}.closed')>=?"]
        if not leaderboard:
            clauses.extend((f"{score} IS NOT NULL",f"json_extract(summary,'$.{period}.blocked') IS NULL"))
        params = [identifier, query.minimum_closed]
        manifest = self.read(identifier, 0)
        config = manifest.get("config", {}) if manifest else {}
        for key, wanted in (("session_filter",query.session), ("signal_family",query.family)):
            if wanted is not None:
                clauses.append(f"coalesce(json_extract(summary,'$.parameters.{key}'),?)=?")
                params.extend((config.get(key), wanted))
        if query.maximum_drawdown is not None:
            clauses.append(f"json_extract(summary,'$.{period}.drawdown')<=?")
            params.append(query.maximum_drawdown)
        if positive_only:
            clauses.append(f"json_extract(summary,'$.{period}.net')>0")
        if query.positive_validation:
            clauses.append("json_extract(summary,'$.validation.net')>0")
        where = " AND ".join(clauses)
        count = self.db.execute(f"SELECT count(*) FROM gold_filter_result WHERE {where}", params).fetchone()[0]
        direction = "DESC" if getattr(query, "descending", query.metric != "drawdown") else "ASC"
        cursor = self.db.execute(f"""SELECT summary FROM gold_filter_result WHERE {where}
            ORDER BY {score} {direction} NULLS LAST, combination LIMIT ? OFFSET ?""",
            (*params, -1 if limit is None else limit, offset))
        def decoded():
            for (payload,) in cursor:
                result = json.loads(payload)
                if leaderboard:
                    higher = self.db.execute("""SELECT count(*) FROM gold_filter_result WHERE run_id=?
                        AND json_extract(summary,'$.train.net')>?""", (identifier,result["train"]["net"])).fetchone()[0]
                    result["training_rank"] = higher+1
                yield result
        return count, decoded()

    def read(self, identifier, limit=None):
        row = self.db.execute("SELECT created,status,manifest FROM gold_filter_run WHERE id=?", (identifier,)).fetchone()
        if row is None:
            return None
        manifest = json.loads(row[2])
        manifest.pop("funding_input", None)
        return dict(id=identifier, created=row[0], status=row[1], **manifest,
                    completed=self.db.execute("SELECT count(*) FROM gold_filter_result WHERE run_id=?", (identifier,)).fetchone()[0],
                    results=[json.loads(result[0]) for result in self.db.execute(
                        "SELECT summary FROM gold_filter_result WHERE run_id=? ORDER BY combination LIMIT ?",
                        (identifier, -1 if limit is None else limit))])

    def list(self):
        return [dict(id=row[0], created=row[1], status=row[2], start=meta["start"], end=meta["end"])
                for row in self.db.execute("SELECT id,created,status,manifest FROM gold_filter_run ORDER BY created DESC LIMIT 30")
                for meta in [json.loads(row[3])]]

    async def replay_consensus(self, identifier, proposal):
        if self.holdout_lock.locked():
            raise ValueError("A consensus holdout is already running")
        async with self.holdout_lock:
            return await self._replay_consensus(identifier, proposal)

    async def _replay_consensus(self, identifier, proposal):
        if self.task and not self.task.done():
            raise ValueError("Wait for the active Gold research job")
        job = self.db.execute("SELECT manifest,candles,status FROM gold_filter_run WHERE id=?", (identifier,)).fetchone()
        original = self.result(identifier, proposal.original_result)
        if not job or job[2] != "completed" or not original:
            raise ValueError("Choose a completed source run")
        manifest = json.loads(job[0])
        if "funding_input" not in manifest or not job[1]:
            raise ValueError("This run predates reproducible research inputs")
        trial = UnifiedGoldConfig.model_validate(manifest["config"] | proposal.parameters)
        baseline = effective_config(manifest, original)
        if proposal.start is None and proposal.end is None:
            def evaluate_source():
                rows = tuple(Candle(**bar) for bar in unpack(job[1]))
                return {label:{phase:metrics(replay_period(rows, manifest["funding_input"], manifest["contract"],
                                                            config, manifest,phase,Event()), config.starting_balance,
                                             period_bounds(manifest,phase)[0]) for phase in ("train","validation")}
                        for label,config in (("Proposal",trial),("Original",baseline))}
            return await asyncio.to_thread(evaluate_source)
        start, end = proposal.start, proposal.end
        if (start is None or end is None or start < manifest["end"] or start % MINUTE or end % MINUTE
                or not 0 < end-start <= 7*DAY):
            raise ValueError("Choose a new minute-aligned holdout after the source run, spanning up to seven days")
        exchange = self.worker.exchange
        if end > await exchange.time():
            raise ValueError("Holdout end must be in the past")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            collision = self.db.execute("""SELECT 1 FROM gold_consensus_holdout WHERE start<? AND end>?
                UNION ALL SELECT 1 FROM gold_filter_run
                WHERE json_extract(manifest,'$.start')<? AND json_extract(manifest,'$.end')>?
                LIMIT 1""", (end, start, end, start)).fetchone()
            if collision:
                raise ValueError("This holdout overlaps an existing Gold research period")
            self.db.execute("INSERT INTO gold_consensus_holdout(run_id,start,end,created) VALUES (?,?,?,?)",
                            (identifier,start,end,int(time())))
        try:
            rows, _ = await history(exchange, self.db, trial.symbol, "1m", max(0,start-DAY), end)
            funding = await exchange.funding(trial.symbol,start,end-1)
            if not any(start <= bar.start < end for bar in rows):
                raise ValueError("No candles available in the holdout")
            holdout = manifest | {"test_start":start,"end":end}
            def evaluate():
                saved = tuple(Candle(**bar) for bar in unpack(job[1]))
                return {label:{phase:metrics(replay_period(bars, rates, manifest["contract"], config, context, phase, Event()),
                                             config.starting_balance, period_bounds(context,phase)[0])
                               for phase,bars,rates,context in (("train",saved,manifest["funding_input"],manifest),
                                  ("validation",saved,manifest["funding_input"],manifest),("test",tuple(rows),funding,holdout))}
                        for label,config in (("Proposal",trial),("Original",baseline))}
            evaluation = await asyncio.to_thread(evaluate)
            for periods in evaluation.values():
                periods["test"]["expected_candles"] = (end-start)//MINUTE
            report = dict(config=trial.model_dump(mode="json"),
                          periods={phase:period_bounds(holdout if phase=="test" else manifest,phase)
                                   for phase in ("train","validation","test")},
                          metrics=evaluation["Proposal"])
            with self.db:
                self.db.execute("UPDATE gold_consensus_holdout SET report=? WHERE run_id=? AND start=? AND end=?",
                                (json.dumps(report),identifier,start,end))
            return evaluation
        except BaseException:
            with self.db:
                self.db.execute("DELETE FROM gold_consensus_holdout WHERE run_id=? AND start=? AND end=?",
                                (identifier,start,end))
            raise

    async def detail(self, identifier, combination, period):
        job = self.db.execute("SELECT manifest,candles FROM gold_filter_run WHERE id=?", (identifier,)).fetchone()
        result = self.db.execute("SELECT replay,summary FROM gold_filter_result WHERE run_id=? AND combination=?",
                                 (identifier, combination)).fetchone()
        if not job or not result:
            return None

        def decode():
            manifest = json.loads(job[0])
            summary = json.loads(result[1])
            if period == "test" and "test" not in summary:
                return None
            start, end = period_bounds(manifest, period)
            rows = [bar for bar in unpack(job[1]) if max(0,start-DAY) <= bar["start"] < end]
            if result[0] and period != "test":
                replay = unpack(result[0])[period]
            else:
                candidate = effective_config(manifest, summary)
                replay = replay_period(tuple(Candle(**bar) for bar in rows), manifest["funding_input"],
                                       manifest["contract"], candidate, manifest, period, Event())
                replay = {key: replay[key] for key in
                          ("events", "session_instances", "equity_points", "configuration_id", "breakdown")}
            return dict(rows=rows, run=replay, start=start,
                        initial=manifest["config"]["starting_balance"], market=manifest["config"]["symbol"])

        return await asyncio.to_thread(decode)
