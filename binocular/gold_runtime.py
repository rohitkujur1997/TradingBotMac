"""Public-data reconciliation for the Gold paper account."""
import asyncio
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
import sqlite3
from time import monotonic, time
from uuid import uuid4

import httpx

from .bingx import gold_contract, market_candle
from .domain import aggregate
from .gold import GOLD, MINUTE, GoldConfig, volume_profile
from .gold_unified import instrument_terms
from .notifications import Notice
from .paper import GoldPaper
from .portfolio import GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED
from .sessions import IST, MarketAvailabilityService, SessionCalendar


async def minutes(exchange, symbol, start, end, now, *, width=MINUTE, native="1m"):
    rows = []
    for cursor in range(start, end, 480 * width):
        stop = min(end, cursor + 480 * width)
        chunk = await exchange.candles(symbol, native, limit=(stop - cursor) // width,
                                       startTime=cursor, endTime=stop - 1)
        rows.extend(bar for bar in chunk if cursor <= bar.start < stop)
    return aggregate(rows, width, now)


class GoldRuntime:
    def __init__(self, scanner, socket, config_class=GoldConfig):
        self.scanner = scanner
        self.exchange = scanner.exchange
        self.socket = socket
        self.config_class = config_class
        self.generation = scanner.load("paper_generation") or "legacy"
        self.reset_floor = int(scanner.load("paper_reset_floor") or 0)
        self.last_exchange = None
        self.portfolio = config_class.strategy_id
        self.label = {GOLD_UNIFIED: "Unified Gold", GOLD_NY: "Gold New York", GOLD_ASIAN: "Gold Asian"}[self.portfolio]
        self.settings_key = GOLD if self.portfolio == GOLD_ASIAN else self.portfolio
        self.enabled_key = "gold_enabled" if self.portfolio == GOLD_ASIAN else self.portfolio + "_enabled"
        self.paper = GoldPaper(scanner.database, self.portfolio)
        self.checkpoint = self.paper.load()
        self.config = config_class.model_validate_json(scanner.load(self.settings_key) or "{}")
        self.enabled = scanner.load(self.enabled_key) == "true"
        self.chart_symbol = self.checkpoint.get("market_symbol")
        self.chart = deque(self.paper.candles(self.chart_symbol), maxlen=600)
        self.task = None
        self.connected = False
        self.heartbeat = None
        self.last_data = self.checkpoint.get("last_market_update")
        self.error = None
        self.funding_status = "Awaiting an open position"
        self.market = None
        self.requested_symbol = None
        self.had_connection = False
        self.retiring = False
        self.seek = 0
        self.sync_pending = False
        self.sync_failed = False
        self.synced_once = bool(self.checkpoint.get("cursor"))

    def start(self):
        if self.enabled and not self.scanner.stop and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self.run())

    async def close(self):
        task = self.task
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.task is not task:
                return
            self.task = None
        self.connected = False
        self.market = None

    def apply(self, config, enabled):
        with self.scanner.database:
            self.scanner.database.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)",
                                              ((self.settings_key, config.model_dump_json()),
                                               (self.enabled_key, json.dumps(enabled))))
        self.config = config
        self.enabled = enabled

    def effective_config(self, stamp):
        if self.checkpoint.get("config"):
            prior = self.config_class(**self.checkpoint["config"])
            if (self.checkpoint.get("position")
                    or self.checkpoint["session"] == prior.local(stamp - 1).date().isoformat()):
                return prior
        return self.config

    async def reconcile(self):
        clock = int(time() * 1000)
        local_config = self.effective_config(clock)
        position = self.checkpoint.get("position")
        if not position:
            local_bounds = local_config.bounds(local_config.local(clock).date())
            cursor = self.checkpoint.get("cursor", 0)
            awaiting_session_tail = local_bounds[0] < cursor < local_bounds[-1]
            if not (local_bounds[0] <= clock < local_bounds[-1] + MINUTE or awaiting_session_tail):
                if self.market:
                    self.socket.detach(self)
                    self.market = None
                    self.connected = False
                return
        stamp = await self.exchange.time()
        fetched_at = monotonic()
        self.last_exchange = stamp, fetched_at
        config = self.effective_config(stamp)
        day = config.local(stamp - 1).date()
        bounds = None if position else config.bounds(day)
        cursor = self.checkpoint.get("cursor", 0)
        same_day = self.checkpoint.get("session") == day.isoformat()
        start = cursor if position else max(bounds[0], cursor, self.seek)
        if self.portfolio == GOLD_UNIFIED and not position:
            active = [w["start"] for w in config.windows(stamp) if w["enabled"] and not w["closed"]
                      and w["start"] <= stamp and bounds[0] < w["end"]]
            start = max(cursor, self.seek, min([bounds[0], *active]))
        width = config.candle_interval
        last_closed = stamp // width * width
        end = min(last_closed, start + 480 * width)
        if not position:
            end = min(end, bounds[-1])
        if start >= end and self.portfolio != GOLD_UNIFIED:
            return
        if not self.market or self.requested_symbol != config.symbol:
            market = await gold_contract(self.exchange, config.symbol)
            prior_market = self.checkpoint.get("market_symbol")
            if (position or same_day) and prior_market and prior_market != market:
                raise ValueError(f"Gold checkpoint requires {prior_market}; BingX resolved {market}")
            self.requested_symbol, self.market = config.symbol, market
            if self.chart_symbol != market:
                self.chart.clear()
                self.chart.extend(self.paper.candles(market))
                self.chart_symbol = market
            self.socket.attach(self, [f"{market}@kline_{config.native_interval}"], self.on_packet, self.on_status)
        if start >= end:
            if cursor >= last_closed and self.portfolio == GOLD_UNIFIED:
                self.publish_sync(config, stamp)
            return
        contract = None
        if self.portfolio == GOLD_UNIFIED:
            try:
                contract = await instrument_terms(self.exchange)
            except (ValueError, KeyError, TypeError, httpx.HTTPError):
                pass  # Existing paper positions still need exit monitoring.
        rows = await minutes(self.exchange, self.market, start, end, stamp,
                             width=width, native=config.native_interval)
        funding = ()
        funding_unavailable = False
        if position:
            try:
                funding = await self.exchange.funding(self.market, start, end - 1)
                self.funding_status = "BingX records returned" if funding else "No funding records returned"
            except (ValueError, KeyError, TypeError, httpx.HTTPError):
                funding_unavailable = True
                self.funding_status = "Funding unavailable"
        references = {}
        expected = start
        for candle in rows:
            if candle.start != expected and (self.portfolio != GOLD_UNIFIED or self.checkpoint.get("position")):
                break
            # A cancellation can only happen between network awaits. Each minute commits
            # its state and events together before any next reconciliation.
            state = json.loads(json.dumps(self.checkpoint))
            state["generation"] = self.generation
            try:
                candle_bounds = config.bounds(config.local(candle.start).date())
            except ValueError:
                candle_bounds = None
            age_ms = stamp - candle.end + (monotonic() - fetched_at) * 1000
            eligible = (not self.retiring and candle.end == last_closed and age_ms <= 30_000
                        and candle.end > max(self.reset_floor, state.get("manual_close_at", 0)))
            candle_day = config.local(candle.start).date()
            if (config.uses_previous_profile and candle_bounds and candle_day.isoformat() != state.get("session")
                    and candle_day not in references):
                references[candle_day] = await self.previous_profile(config, candle_day, stamp)
                # Re-read after I/O in case a manual close changed the checkpoint.
                state = json.loads(json.dumps(self.checkpoint))
                state["generation"] = self.generation
                eligible &= (stamp - candle.end + (monotonic()-fetched_at)*1000 <= 30_000
                             and candle.end > max(self.reset_floor, state.get("manual_close_at", 0)))
            quote = None
            quote_now = int(stamp + (monotonic() - fetched_at) * 1000)
            if (eligible and self.portfolio == GOLD_UNIFIED
                    and (state.get("pending_entry") or (candle.end % (5 * MINUTE) == 0
                         and any(getattr(config, f"{family}_execution") != "LEGACY"
                                 for family in ("breakout", "reversal"))))):
                try:
                    quote = await self.exchange.entry_quote(self.market)
                    quote_now = await self.exchange.time()
                except (ValueError, KeyError, TypeError, httpx.HTTPError):
                    quote = None
                    quote_now = int(stamp + (monotonic() - fetched_at) * 1000)
                state = json.loads(json.dumps(self.checkpoint))
                state["generation"] = self.generation
                eligible = (quote_now - candle.end <= 30_000
                            and candle.end > max(self.reset_floor, state.get("manual_close_at", 0)))
            if self.portfolio == GOLD_UNIFIED:
                state["runtime_trace"] = True
            events = self.paper.step(state, candle, candle_bounds, config, eligible=eligible,
                                     funding=funding, reference=references.get(candle_day), contract=contract,
                                     quote=quote, quote_now=quote_now)
            if funding_unavailable and self.checkpoint.get("position"):
                state["funding_unverified_minutes"] = state.get("funding_unverified_minutes", 0) + candle.interval // MINUTE
            state["config"] = config.model_dump(mode="json")
            state["market_symbol"] = self.market
            state["last_market_update"] = int(time() * 1000)
            if candle.end <= self.reset_floor:
                events = []
            for event in events:
                event["symbol"] = config.symbol
                event["portfolio_id"] = self.portfolio
                if (self.portfolio == GOLD_UNIFIED and event["kind"] in ("Stop", "Target", "Partial", "Early exit")
                        and stamp - candle.end > 30_000):
                    event["modeled_recovery"] = True
            self.paper.commit(state, events, candle=candle)
            self.checkpoint = state
            self.chart.append(asdict(candle))
            self.last_data = state["last_market_update"]
            expected = candle.end
        if expected != end:
            if self.portfolio == GOLD_UNIFIED and not self.checkpoint.get("position") and end < last_closed:
                self.seek = end
            raise ValueError(f"Waiting for missing completed {config.native_interval} candle at {datetime.fromtimestamp(expected / 1000, timezone.utc).isoformat()}")

        if self.portfolio == GOLD_UNIFIED and expected == last_closed:
            self.publish_sync(config, stamp)

        if self.retiring and not self.checkpoint.get("position"):
            self.apply(self.config, False)

    def publish_sync(self, config, stamp):
        notice = getattr(self.scanner, "notice", None)
        if not notice or not (self.sync_pending or self.sync_failed):
            return
        active = [w for w in config.windows(stamp - 1) if w["enabled"] and not w["closed"]
                  and w["start"] <= stamp - 1 < w["end"]]
        sessions = self.checkpoint.get("gold_sessions", {})
        lines, unavailable = [], False
        for window in active:
            progress = sessions.get(window["id"], {})
            profile = progress.get("levels") if progress.get("valid") else None
            awaiting_first = stamp < window["start"] + config.candle_interval and not progress
            missing = (not progress.get("valid") or (stamp >= window["freeze"] and not profile)) and not awaiting_first
            unavailable |= missing
            status = "Opening profile unavailable" if missing else "Opening profile building"
            if profile:
                status = f"Frozen VAH {profile['vah']:.2f} · VAL {profile['val']:.2f} · POC {profile['poc']:.2f}"
            reference = progress.get("previous_chronological")
            if reference:
                status += f" · Previous {reference['name']} {reference['local_date']}"
            lines.append(f"{window['name']} {window['local_date']} · {status}")
        transition = "Synchronized after recovery" if self.sync_failed or self.synced_once else "Startup synchronized"
        if unavailable:
            transition = "Synchronized candles · session profile unavailable"
        text = "\n".join(lines) if lines else "No configured session currently open"
        now = datetime.fromtimestamp(stamp / 1000, IST).strftime("%d %b %H:%M:%S IST")
        position = int(bool(self.checkpoint.get("position")))
        notice(Notice.MISSING if unavailable else Notice.CONNECTION,
               f"PAPER · {config.symbol} · {transition} · {now}\n{text}\n"
               f"Breakout {config.breakout_execution} · Reversal {config.reversal_execution} · Open paper positions {position}",
               f"gold-sync:{uuid4().hex}", scope=self.portfolio)
        self.sync_pending = False
        self.sync_failed = False
        self.synced_once = True

    async def previous_profile(self, config, day, now):
        try:
            first, end = config.reference_window(day)
        except ValueError:
            return None
        bars = await minutes(self.exchange, self.market, first, end, now,
                             width=config.candle_interval, native=config.native_interval)
        try:
            return volume_profile(bars, first, end, config)
        except ValueError:
            return None

    def manual_close(self, entry_id, now):
        state = json.loads(json.dumps(self.checkpoint))
        position = state.get("position")
        if not position or position["entry_id"] != entry_id:
            raise ValueError("Paper position has already changed")
        config = self.effective_config(now)
        if not 0 <= now - state["cursor"] < config.candle_interval:
            raise ValueError("A fresh completed paper mark is required")
        side, quantity, mark = position["side"], position["quantity"], state["mark"]
        costs = position["costs"]
        fill = self.paper.fill(mark, -side, costs)
        fee = fill * quantity * costs["fee_bps"] / 10_000
        pnl = quantity * side * (fill - position["fill"]) - fee
        slippage = quantity * mark * costs["slippage_bps"] / 10_000
        spread = quantity * mark * costs["spread_bps"] / 20_000
        state.update(position=None, realized=state["realized"] + pnl, daily=state["daily"] + pnl,
                     manual_close_at=now, fee=state.get("fee", 0) + fee,
                     slippage=state.get("slippage", 0) + slippage, spread=state.get("spread", 0) + spread)
        if self.portfolio == GOLD_UNIFIED and state["daily"] <= -state.get("day_open_equity", state["start_balance"]) * config.daily_loss_fraction:
            state["daily_locked"] = True
        state["peak_realized"] = max(state.get("peak_realized", 0), state["realized"])
        event = dict(id=f"{self.portfolio}:manual:{entry_id}", entry_id=entry_id, session=state["session"],
                     time=now, kind="Manual close", side=side, quantity=quantity, fill=fill, price=mark,
                     symbol=config.symbol, pnl=pnl, fee=fee, slippage=slippage, spread=spread,
                     portfolio_id=self.portfolio, trade_pnl=position["trade_pnl"]+pnl)
        self.paper.commit(state, [event])
        self.checkpoint = state

    def on_packet(self, packet):
        # REST stays authoritative. A new exchange minute can wake the loop once.
        _, _, candle = market_candle(packet)
        if candle.start != self.bucket:
            self.bucket = candle.start
            self.wake.set()

    def on_status(self, connected):
        notice = getattr(self.scanner, "notice", None)
        if notice and self.connected != connected:
            if connected and self.portfolio == GOLD_UNIFIED:
                self.sync_pending |= self.had_connection
            elif connected:
                status = "restored" if self.had_connection else "connected"
                notice(Notice.CONNECTION, f"{self.label} worker · BingX WebSocket {status}", scope=self.portfolio)
            else:
                notice(Notice.CONNECTION, f"{self.label} worker · BingX WebSocket connection lost",
                       critical=True, scope=self.portfolio)
        self.had_connection |= connected
        self.connected = connected
        self.wake.set()

    async def run(self):
        self.wake = asyncio.Event()
        self.bucket = None
        self.sync_pending = self.portfolio == GOLD_UNIFIED
        try:
            while self.enabled:
                self.wake.clear()
                self.heartbeat = int(time() * 1000)
                try:
                    await self.reconcile()
                    self.error = None
                except (ValueError, KeyError, TypeError, httpx.HTTPError, sqlite3.OperationalError) as error:
                    self.error = str(error)
                    if self.portfolio == GOLD_UNIFIED and not self.sync_failed:
                        self.sync_failed = True
                        notice = getattr(self.scanner, "notice", None)
                        if notice:
                            notice(Notice.MISSING, f"PAPER · {self.config.symbol} · Gold market data synchronization failed",
                                   f"gold-sync-error:{uuid4().hex}", critical=True, scope=self.portfolio)
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=10 if self.portfolio == GOLD_UNIFIED else 15 if self.error else 30)
                except TimeoutError:
                    pass
        finally:
            self.connected = False
            self.socket.detach(self)

    def session_status(self, now, config, events):
        local = config.local(now)
        calendar = SessionCalendar(config).schedule(now)
        if self.portfolio == GOLD_UNIFIED:
            windows = config.windows(now)
            tracked = self.checkpoint.get("gold_sessions", {})
            profiles = self.checkpoint.get("gold_references", [])
            visible = []
            signals = {}
            for event in events:
                if event["kind"] == "Confirmed" and event.get("session_id"):
                    signals.setdefault(event["session_id"], event)
            for session in config.sessions:
                occurrences = [w for w in windows if w["name"] == session.name and w["start"] <= now]
                if not occurrences:
                    continue
                window = max(occurrences, key=lambda w: w["start"])
                upcoming = [w for w in windows if w["name"] == session.name and w["start"] > now
                            and not w["closed"]]
                if not window["closed"] and window["end"] <= now and upcoming:
                    window = min(upcoming, key=lambda w: w["start"])
                progress = tracked.get(window["id"], {})
                phase = ("Disabled" if not self.enabled or not window["enabled"] else
                         "Market closed (strategy calendar)" if window["closed"] else
                         "Upcoming" if now < window["start"] else
                         "Session closed" if now >= window["end"] else
                         "Recovering" if self.error and self.checkpoint.get("position") else
                         "Data unavailable" if self.error or progress.get("valid") is False else
                         "Signal monitoring" if progress.get("levels") else "Profile building")
                completed = [ref for ref in profiles if ref["end"] <= window["start"]]
                same = next((ref for ref in reversed(completed) if ref["name"] == window["name"]), None)
                visible.append(dict(window, phase=phase, levels=progress.get("levels") if progress.get("valid") else None, previous_same=same,
                                    latest_signal=signals.get(window["id"]),
                                    developing=progress.get("developing"), previous_chronological=max(
                                        completed, key=lambda ref: ref["end"], default=None)))
            future = [w for w in windows if w["enabled"] and not w["closed"]]
            calendar.update(current_session="Unified Gold", skipped=None, sessions=visible,
                            next_observation=min((w["start"] for w in future if w["start"] >= now), default=None),
                            next_profile=min((w["freeze"] for w in future if w["freeze"] >= now), default=None),
                            next_signal=min((w["freeze"] for w in future if w["freeze"] >= now), default=None))
        unavailable = next((event.get("reason") for event in events
                            if event["kind"] == "Profile unavailable" and event["session"] == local.date().isoformat()), None)
        calendar["skipped"] = calendar["skipped"] or unavailable
        if self.portfolio != GOLD_UNIFIED and self.enabled and calendar["skipped"] is None:
            try:
                if now >= config.bounds(local.date())[-1] and (self.checkpoint.get("session") != local.date().isoformat()
                                                               or not self.checkpoint.get("levels")):
                    calendar["skipped"] = "Session ended without all required profile data"
            except ValueError:
                pass
        if calendar["skipped"] is None and self.error and "missing completed" in self.error:
            calendar["skipped"] = self.error
        exchange_now = (self.last_exchange[0]+(monotonic()-self.last_exchange[1])*1000
                        if self.last_exchange else None)
        market_availability = MarketAvailabilityService.status(
            exchange_now, self.checkpoint.get("cursor"), config.candle_interval, self.error)
        return calendar, market_availability

    def state(self):
        now = int(time() * 1000)
        config = self.effective_config(now)
        local = config.local(now)
        state = self.checkpoint
        current = state.get("session") == local.date().isoformat()
        levels = state.get("levels") if current else None
        try:
            bounds = config.bounds(local.date())
            start, profile, evaluate, end = bounds
            evaluate = config.evaluation_start(bounds)
            if now >= end:
                phase = "Session ended" if levels else "Session ended without a complete profile"
            elif now < start:
                phase = "Waiting for session"
            elif now < profile and not config.uses_previous_profile:
                phase = "Observing morning direction" if config.morning_reversal else "Waiting for opening range"
            elif now < evaluate:
                phase = "Building profile"
            else:
                phase = "Evaluating signals" if levels else "Waiting for complete profile"
        except ValueError as error:
            phase = str(error)
        account = self.paper.account(state, config)
        if not current:
            account["daily"] = 0
        if self.portfolio == GOLD_UNIFIED:
            phase = "Monitoring completed minute candles"
            account["daily_locked"] = bool(current and state.get("daily_locked"))
        if self.portfolio == GOLD_UNIFIED and account["position"]:
            position = account["position"]
            account["estimated_margin"] = position["quantity"] * position["fill"] / position["costs"]["leverage"]
        events = self.paper.events()
        confirmation = next((event["kind"] for event in events
                             if event["session"] == local.date().isoformat()
                             and event["kind"] in ("Confirmed", "Sweep", "Profile unavailable")), None)
        if current and state.get("extreme") is not None:
            confirmation = f"Waiting for close ({state['closes']}/{config.confirmation_closes})"
        if self.scanner.stop:
            status = "Emergency stop"
        elif not self.task:
            status = "Paused"
        elif self.task.done():
            status = "Worker stopped"
        else:
            status = "Degraded" if self.error else "Running"
        calendar, market_availability = self.session_status(now, config, events)
        diagnostics = {}
        if self.portfolio == GOLD_UNIFIED:
            counts = {(window.name, family): dict(session=window.name, family=family, candidates=0,
                      confirmations=0, rejections=0, entries=0, targets=0, stops=0, early_exits=0, pnl=0.)
                      for window in config.sessions for family in ("breakout", "reversal")}
            entries = {event["id"]: event for event in events if event["kind"] == "Entry"}
            for event in events:
                origin = entries.get(event.get("entry_id"), event)
                bucket = counts.get((origin.get("session_name"), origin.get("family")))
                if bucket is None:
                    continue
                key = {"Candidate": "candidates", "Confirmed": "confirmations", "Entry skipped": "rejections",
                       "Entry": "entries", "Target": "targets", "Stop": "stops", "Early exit": "early_exits"}.get(event["kind"])
                if key:
                    bucket[key] += 1
                bucket["pnl"] += event.get("pnl", 0.)
            diagnostics = dict(pending_order=state.get("pending_entry"), session_activity=list(counts.values()))
        return dict(**diagnostics, identifier=self.portfolio, timeframe=config.native_interval,
                    interpretation=("Four session calendars · breakout and reversal" if self.portfolio == GOLD_UNIFIED else
                                    "Morning sweep and reversal" if config.morning_reversal else
                                    "Previous completed New York session profile" if config.uses_previous_profile else
                                    "Frozen completed opening-range profile"),
                    calendar=calendar, market_availability=market_availability,
                    execution_mode="Observation" if getattr(config,"observation_only",False) else "Experimental paper", config=self.config, effective_config=config, enabled=self.enabled,
                    phase=phase, local_time=(local.astimezone(IST) if self.portfolio == GOLD_UNIFIED else local).isoformat(), levels=levels, confirmation=confirmation,
                    morning_side=state.get("morning_side") if current else None,
                    market_symbol=self.market or state.get("market_symbol"),
                    account=account, events=events, candles=list(self.chart), heartbeat=self.heartbeat,
                    last_market_update=self.last_data, error=self.error, websocket=self.connected,
                    funding_status=self.funding_status, status=status,
                    funding_unverified_minutes=state.get("funding_unverified_minutes", 0),
                    context=state.get("gold_context"),
                    service=os.getenv("BINOCULAR_SERVICE", "manual"))
