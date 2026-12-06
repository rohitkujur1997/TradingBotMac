"""Shared structural snapshots and restart-safe, analysis-only monitoring."""
import asyncio
from collections import OrderedDict
import json
import logging
from time import monotonic

import httpx

from .bingx import INTERVALS
from .channel_geometry import ChannelSettings
from .structural_analysis import analyze_structure
from .structural_scenarios import TERMINAL_STATES, advance, build_plans, intersections, structural_context

log = logging.getLogger(__name__)


class ScenarioJournal:
    def __init__(self, database):
        self.database = database

    def active_frames(self):
        return self.database.execute("""SELECT symbol,timeframe,MIN(json_extract(outcome,'$.last_bar'))
            FROM structural_scenario WHERE active=1 GROUP BY symbol,timeframe ORDER BY 3""").fetchall()

    def record(self, plans):
        with self.database:
            for plan in plans:
                state = dict(state="Developing", last_bar=plan["created"])
                created = self.database.execute("""INSERT OR IGNORE INTO structural_scenario VALUES (?,?,?,?,?,?,?,?)""",
                    (plan["id"], plan["symbol"], plan["interval"], plan["role"], plan["created"], 1,
                     json.dumps(plan), json.dumps(state)))
                if created.rowcount:
                    self._transition(plan["id"], dict(time=plan["created"], state="Developing",
                                                       reason="Plan recorded before subsequent candle outcomes"))

    def _transition(self, identifier, event):
        self.database.execute("INSERT INTO structural_transition (scenario_id,stamp,payload) VALUES (?,?,?)",
                              (identifier, event["time"], json.dumps(event)))

    def update(self, symbol, timeframe, bars, now):
        active = self.database.execute("""SELECT id,plan,outcome FROM structural_scenario
            WHERE active=1 AND symbol=? AND timeframe=?""", (symbol, timeframe)).fetchall()
        with self.database:
            for identifier, raw_plan, raw_outcome in active:
                plan, outcome = json.loads(raw_plan), json.loads(raw_outcome)
                changed = outcome
                for bar in bars:
                    if bar.end > now or bar.end <= changed["last_bar"]:
                        continue
                    if bar.start != changed["last_bar"]:
                        break
                    changed, event = advance(plan, changed, bar)
                    if event:
                        self._transition(identifier, event)
                    if changed["state"] in TERMINAL_STATES:
                        break
                if changed["state"] not in TERMINAL_STATES and now >= plan["horizon"]:
                    changed = dict(changed, state="Expired")
                    self._transition(identifier, dict(time=plan["horizon"], state="Expired",
                        reason="Projection horizon elapsed" if changed["last_bar"] >= plan["horizon"]
                        else "Projection horizon elapsed with missing completed market data"))
                if changed != outcome:
                    self.database.execute("UPDATE structural_scenario SET active=?,outcome=? WHERE id=?",
                        (int(changed["state"] not in TERMINAL_STATES), json.dumps(changed), identifier))

    def snapshot(self, symbol, timeframe, *, history=False):
        clause = "" if history else " AND active=1"
        rows = self.database.execute(f"""SELECT id,plan,outcome FROM structural_scenario
            WHERE symbol=? AND timeframe=?{clause} ORDER BY created DESC, role DESC LIMIT ?""",
            (symbol, timeframe, 50 if history else 2)).fetchall()
        response = []
        for identifier, plan, outcome in rows:
            item = json.loads(plan) | json.loads(outcome)
            item["transitions"] = [json.loads(payload) for payload, in self.database.execute(
                "SELECT payload FROM structural_transition WHERE scenario_id=? ORDER BY stamp,id", (identifier,))]
            response.append(item)
        return response


class StructureService:
    def __init__(self, exchange, database, history, profile):
        self.exchange = exchange
        self.history = history
        self.profile = profile
        self.journal = ScenarioJournal(database)
        self.cache = OrderedDict()
        self.watched = OrderedDict()
        self.locks = tuple(asyncio.Lock() for _ in range(16))
        self.task = None

    async def snapshot(self, symbol, timeframe, now, strength, settings, *, watch=True):
        width = INTERVALS[timeframe]
        cutoff = now // width * width
        key = symbol, timeframe, strength, settings
        async with self.locks[hash(key) % len(self.locks)]:
            cached = self.cache.get(key)
            if cached is None or cached[0] != cutoff or monotonic() >= cached[1]:
                bars = await self.history(symbol, timeframe, now, max(settings.major_lookback, settings.minor_lookback))
                result = await asyncio.to_thread(analyze_structure, bars, strength, settings=settings)
                context = structural_context(result["channels"], result["alternatives"], bars, result.get("atr"))
                profile = self.profile(symbol, result["as_of"]) if result["as_of"] else None
                result["relationships"] = context
                result["intersections"] = (intersections(result["channels"], result["zones"], profile,
                    result["as_of"], result["price"], result.get("atr", 0),
                    result["as_of"] + settings.projection * width) if result["as_of"] else [])
                self.journal.update(symbol, timeframe, bars, now)
                if result["as_of"] == cutoff:
                    # Analysis fetched after the close is recorded before any subsequent close can qualify.
                    self.journal.record(build_plans(symbol, timeframe, result["channels"], result["zones"],
                        cutoff, result["price"], result.get("atr") or 0, profile, context))
                self.cache[key] = cutoff, float("inf") if result["as_of"] == cutoff else monotonic()+15, bars, result
                self.cache.move_to_end(key)
                if len(self.cache) > 64:
                    self.cache.popitem(last=False)
                cached = self.cache[key]
            _, retry_at, bars, result = cached
            if watch or (symbol, timeframe) in self.watched:
                self.watched[symbol, timeframe] = strength, settings, cutoff + width, retry_at
                self.watched.move_to_end((symbol, timeframe))
                if len(self.watched) > 24:
                    self.watched.popitem(last=False)
            scenarios = self.journal.snapshot(symbol, timeframe)
            confirmed = [item for item in scenarios if item["state"] == "Confirmed"]
            conflict = ("Opposing structural scenarios are confirmed; no order was generated"
                        if len({item["direction"] for item in confirmed}) > 1 else None)
            return bars, dict(result, scenarios=scenarios, scenario_conflict=conflict)


    async def run(self):
        while True:
            await asyncio.sleep(5)
            try:
                active = self.journal.active_frames()
                if not active and not self.watched:
                    continue
                now = await self.exchange.time()
                due = {}
                for symbol, frame, last in active:
                    if last + INTERVALS[frame] <= now:
                        due[symbol, frame] = self.watched.get((symbol, frame), (3, ChannelSettings(), 0, 0))[:2]
                for (symbol, frame), (strength, settings, boundary, retry_at) in self.watched.items():
                    if now >= boundary or monotonic() >= retry_at:
                        due[symbol, frame] = strength, settings
                for (symbol, frame), (strength, settings) in list(due.items())[:8]:
                    try:
                        await self.snapshot(symbol, frame, now, strength, settings, watch=False)
                    except (ValueError, KeyError, TypeError, httpx.HTTPError) as error:
                        self.journal.update(symbol, frame, (), now)
                        log.warning("Scenario market data unavailable for %s %s: %s", symbol, frame, type(error).__name__)
            except (ValueError, KeyError, TypeError, httpx.HTTPError) as error:
                log.warning("Scenario clock unavailable: %s", type(error).__name__)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


def replay_scenarios(symbol, timeframe, bars, strength, settings, evaluation_bars, *, cancelled=lambda: False):
    """Run the same plan creation and confirmation functions over chronological prefixes."""
    from collections import Counter
    active = {}
    records = {}
    width = INTERVALS[timeframe]
    lookback = max(settings.major_lookback, settings.minor_lookback)
    first = max(1, len(bars) - evaluation_bars)
    observed = 0
    for index in range(first, len(bars)):
        if cancelled():
            raise ValueError("Scenario replay cancelled")
        bar = bars[index]
        observed += 1
        for role, identifier in list(active.items()):
            plan, state = records[identifier]
            outcome, _ = advance(plan, state, bar)
            if outcome["state"] not in TERMINAL_STATES and bar.end >= plan["horizon"]:
                outcome = dict(outcome, state="Expired")
            records[identifier] = plan, outcome
            if outcome["state"] in TERMINAL_STATES:
                active.pop(role)
        prefix = bars[max(0, index+1-lookback):index+1]
        snapshot = analyze_structure(prefix, strength, settings=settings)
        findings = structural_context(snapshot["channels"], snapshot["alternatives"], prefix, snapshot.get("atr"))
        proposals = build_plans(symbol, timeframe, snapshot["channels"], snapshot["zones"],
                                bar.end, bar.close, snapshot.get("atr", 0), relationships=findings)
        for plan in proposals:
            if plan["id"] in records or plan["role"] in active:
                continue
            active[plan["role"]] = plan["id"]
            records[plan["id"]] = plan, dict(state="Developing", last_bar=bar.end)
    outcomes = Counter(state["state"] for _, state in records.values())
    return dict(symbol=symbol, interval=timeframe, bars=observed, scenarios=len(records),
                confirmed=sum("confirmed_at" in state for _, state in records.values()),
                decision_zones_reached=sum("zone_reached" in state for _, state in records.values()),
                outcomes=dict(outcomes), start=bars[first].start if observed else None,
                end=bars[-1].end if observed else None, interval_ms=width, execution="analysis_only")
