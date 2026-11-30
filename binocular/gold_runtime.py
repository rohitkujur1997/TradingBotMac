"""Public-data reconciliation for the Gold paper account."""
import asyncio
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
import sqlite3
from time import monotonic, time

import httpx

from .bingx import gold_contract, market_candle
from .domain import aggregate
from .gold import GOLD, MINUTE, GoldConfig, volume_profile
from .notifications import Notice
from .paper import GoldPaper
from .portfolio import GOLD_ASIAN, GOLD_NY
from .sessions import MarketAvailabilityService, SessionCalendar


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
        self.label = "Gold New York" if self.portfolio == GOLD_NY else "Gold Asian"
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
        start = cursor if position else max(bounds[0], cursor)
        width = config.candle_interval
        last_closed = stamp // width * width
        end = min(last_closed, start + 480 * width)
        if not position:
            end = min(end, bounds[-1])
        if start >= end:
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
            if candle.start != expected:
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
            eligible = (candle.end == last_closed and age_ms <= 30_000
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
            events = self.paper.step(state, candle, candle_bounds, config, eligible=eligible,
                                     funding=funding, reference=references.get(candle_day))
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
            self.paper.commit(state, events, candle=candle)
            self.checkpoint = state
            self.chart.append(asdict(candle))
            self.last_data = state["last_market_update"]
            expected = candle.end
        if expected != end:
            raise ValueError(f"Waiting for missing completed {config.native_interval} candle at {datetime.fromtimestamp(expected / 1000, timezone.utc).isoformat()}")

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
            if connected:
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
        try:
            while True:
                self.wake.clear()
                self.heartbeat = int(time() * 1000)
                try:
                    await self.reconcile()
                    self.error = None
                except (ValueError, KeyError, TypeError, httpx.HTTPError, sqlite3.OperationalError) as error:
                    self.error = str(error)
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=15 if self.error else 30)
                except TimeoutError:
                    pass
        finally:
            self.connected = False
            self.socket.detach(self)

    def session_status(self, now, config, events):
        local = config.local(now)
        calendar = SessionCalendar(config).schedule(now)
        unavailable = next((event.get("reason") for event in events
                            if event["kind"] == "Profile unavailable" and event["session"] == local.date().isoformat()), None)
        calendar["skipped"] = calendar["skipped"] or unavailable
        if self.enabled and calendar["skipped"] is None:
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
        return dict(identifier=self.portfolio, timeframe=config.native_interval,
                    interpretation=("Morning sweep and reversal" if config.morning_reversal else
                                    "Previous completed New York session profile" if config.uses_previous_profile else
                                    "Frozen completed opening-range profile"),
                    calendar=calendar, market_availability=market_availability,
                    execution_mode="Observation" if getattr(config,"observation_only",False) else "Experimental paper", config=self.config, effective_config=config, enabled=self.enabled,
                    phase=phase, local_time=local.isoformat(), levels=levels, confirmation=confirmation,
                    morning_side=state.get("morning_side") if current else None,
                    market_symbol=self.market or state.get("market_symbol"),
                    account=account, events=events, candles=list(self.chart), heartbeat=self.heartbeat,
                    last_market_update=self.last_data, error=self.error, websocket=self.connected,
                    funding_status=self.funding_status, status=status,
                    funding_unverified_minutes=state.get("funding_unverified_minutes", 0),
                    service=os.getenv("BINOCULAR_SERVICE", "manual"))
