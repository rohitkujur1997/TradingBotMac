"""One bounded Gold research job per backend, with independent chronological replays."""
import asyncio
from bisect import bisect_left
from collections import Counter
from dataclasses import asdict
import gzip
from itertools import product
import json
import logging
from threading import Event
from time import time
from uuid import uuid4

from .gold import MINUTE
from .gold_unified import DAY, instrument_terms
from .replay import replay_gold
from .research import history

FIELDS = ("enforce_min_net_rr", "enforce_session_risk_limit", "require_positive_net_reward")
VERSION = "Unified Gold market replay / Boolean filters v1"
EXITS = {"Target", "Stop", "Early exit", "Manual close"}
log = logging.getLogger(__name__)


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


def metrics(run, initial, start):
    events = [event for event in run["events"] if event["time"] >= start]
    counts = Counter(event["kind"] for event in events)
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
        ending_equity=run["ending_equity"], drawdown=drawdown, win_rate=run["win_rate"],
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


def evaluate_combination(rows, funding, terms, config, manifest, flag):
    start, split, end = (manifest[key] for key in ("start", "split", "end"))
    kwargs = dict(funding=funding, contract=terms, visual=True, cancel=lambda: check_cancel(flag))
    train = replay_gold(rows, config, start=start, end=split, **kwargs)
    warmup_index = bisect_left(rows, max(0, split-DAY), key=lambda bar: bar.start)
    validation = replay_gold(rows[warmup_index:], config, start=split, end=end, **kwargs)
    summary = dict(train=metrics(train, config.starting_balance, start),
                   validation=metrics(validation, config.starting_balance, split))
    matches = {"train": counterfactual(train, start), "validation": counterfactual(validation, split)}
    check_cancel(flag)
    raw = {period: {key: run[key] for key in
                    ("events", "session_instances", "equity_points", "configuration_id", "breakdown")}
           for period, run in (("train", train), ("validation", validation))}
    return summary, pack(raw), matches


class GoldOptimization:
    def __init__(self, worker):
        self.worker = worker
        self.db = worker.scanner.database
        self.task = None
        self.flag = None
        self.active = None
        with self.db:
            self.db.execute("UPDATE gold_filter_run SET status='interrupted' WHERE status IN ('loading','running')")

    def start(self, config, start, end):
        if self.task and not self.task.done():
            raise ValueError("A Gold optimization is already running")
        if start < 0 or start % MINUTE or end % MINUTE or not 2 * DAY <= end - start <= 180 * DAY:
            raise ValueError("Choose minute-aligned dates spanning 2 to 180 days")
        identifier = uuid4().hex
        manifest = dict(start=start, end=end, warmup=max(0, start-DAY),
                        split=start+(end-start)//MINUTE*7//10*MINUTE,
                        config=config.model_dump(mode="json"), version=VERSION)
        with self.db:
            self.db.execute("INSERT INTO gold_filter_run VALUES (?,?,'loading',?,NULL)",
                            (identifier, int(time()), json.dumps(manifest)))
        self.active, self.flag = identifier, Event()
        self.task = asyncio.create_task(self.run(identifier, config, manifest, self.flag))
        return self.read(identifier)

    def status(self, identifier, status, manifest):
        with self.db:
            self.db.execute("UPDATE gold_filter_run SET status=?,manifest=? WHERE id=?",
                            (status, json.dumps(manifest), identifier))

    async def run(self, identifier, config, manifest, flag):
        start, end = manifest["start"], manifest["end"]
        try:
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
            manifest.update(contract=terms, funding_records=len(funding),
                            coverage={period: dict(expected=(last-first)//MINUTE,
                                                  available=sum(first <= bar.start < last for bar in rows))
                                      for period, first, last in (("train", start, manifest["split"]),
                                                                  ("validation", manifest["split"], end))})
            if any(not item["available"] for item in manifest["coverage"].values()):
                raise ValueError("No candles available in one or both evaluation periods")
            candles = await asyncio.to_thread(lambda: pack([asdict(bar) for bar in rows]))
            check_cancel(flag)
            with self.db:
                self.db.execute("UPDATE gold_filter_run SET candles=? WHERE id=?", (candles, identifier))
            self.status(identifier, "running", manifest)
            baseline = None
            for number, flags in enumerate(combinations(), 1):
                check_cancel(flag)
                summary, replay, matched = await asyncio.to_thread(
                    evaluate_combination, rows, funding, terms, config.model_copy(update=flags), manifest, flag)
                check_cancel(flag)
                if baseline is None:
                    baseline = matched
                for period in ("train", "validation"):
                    fills = baseline[period][0]
                    rejected = matched[period][1]
                    values = [fills[key] for key in fills.keys() & rejected.keys()]
                    summary[period]["paired_vs_all_off"] = dict(matched=len(values), profitable=sum(v>0 for v in values),
                                                                 losing=sum(v<0 for v in values), net=sum(values))
                summary.update(id=number, filters=flags)
                with self.db:
                    self.db.execute("INSERT INTO gold_filter_result VALUES (?,?,?,?)",
                                    (identifier, number, json.dumps(summary), replay))
            self.status(identifier, "completed", manifest)
        except JobCancelled:
            self.status(identifier, "cancelled", manifest)
        except Exception as error:
            if flag.is_set():
                self.status(identifier, "cancelled", manifest)
            else:
                log.warning("Gold optimization failed (%s)", type(error).__name__)
                manifest["error"] = str(error) if isinstance(error, ValueError) else "Gold history or replay unavailable"
                self.status(identifier, "failed", manifest)

    @staticmethod
    async def cancelled(flag):
        return flag.is_set()

    def cancel(self, identifier):
        if identifier == self.active and self.task and not self.task.done():
            self.flag.set()
        return self.read(identifier)

    async def close(self):
        if self.task and not self.task.done():
            self.flag.set()
            await self.task

    def read(self, identifier):
        row = self.db.execute("SELECT created,status,manifest FROM gold_filter_run WHERE id=?", (identifier,)).fetchone()
        if row is None:
            return None
        return dict(id=identifier, created=row[0], status=row[1], **json.loads(row[2]),
                    results=[json.loads(result[0]) for result in self.db.execute(
                        "SELECT summary FROM gold_filter_result WHERE run_id=? ORDER BY combination", (identifier,))])

    def list(self):
        return [dict(id=row[0], created=row[1], status=row[2], start=meta["start"], end=meta["end"])
                for row in self.db.execute("SELECT id,created,status,manifest FROM gold_filter_run ORDER BY created DESC LIMIT 30")
                for meta in [json.loads(row[3])]]

    async def detail(self, identifier, combination, period):
        job = self.db.execute("SELECT manifest,candles FROM gold_filter_run WHERE id=?", (identifier,)).fetchone()
        result = self.db.execute("SELECT replay FROM gold_filter_result WHERE run_id=? AND combination=?",
                                 (identifier, combination)).fetchone()
        if not job or not result:
            return None

        def decode():
            manifest = json.loads(job[0])
            start, end = ((manifest["start"], manifest["split"]) if period == "train"
                          else (manifest["split"], manifest["end"]))
            rows = [bar for bar in unpack(job[1]) if max(0,start-DAY) <= bar["start"] < end]
            return dict(rows=rows, run=unpack(result[0])[period], start=start,
                        initial=manifest["config"]["starting_balance"], market=manifest["config"]["symbol"])

        return await asyncio.to_thread(decode)
