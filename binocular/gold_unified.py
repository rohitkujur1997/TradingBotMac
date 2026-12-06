"""Session scheduling and closed-candle signals shared by Gold paper and replay."""
from dataclasses import asdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from functools import cached_property
from hashlib import sha256
import json
from typing import ClassVar, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .bingx import GOLD_CONTRACT
from .domain import Candle, aggregate
from .entry import entry_economics
from .gold import MINUTE, GoldConfig, volume_profile
from .portfolio import GOLD_UNIFIED
from .market_structure import update_structure
from .structural_analysis import analyze_structure, channel_reversal

DAY = 1440 * MINUTE
GOLD_MAX_PAPER_LEVERAGE = 75
GOLD_LV1_NOTIONAL = 500_000
GOLD_LV1_MAINTENANCE_RATE = 0.0005


async def instrument_terms(exchange):
    row = next((item for item in await exchange.contracts() if item["symbol"] == GOLD_CONTRACT), None)
    if not row or int(row["status"]) != 1 or str(row["apiStateOpen"]).lower() != "true":
        raise ValueError("Exact BingX Gold contract is unavailable for new entries")
    precision = int(row["quantityPrecision"])
    price_precision = int(row.get("pricePrecision", 2))
    minimum, notional = (Decimal(str(row[key])) for key in ("tradeMinQuantity", "tradeMinUSDT"))
    if not (0 <= precision <= 12 and 0 <= price_precision <= 12) or not all(value.is_finite() and value > 0 for value in (minimum, notional)):
        raise ValueError("BingX Gold sizing terms are invalid")
    taker = Decimal(str(row["takerFeeRate"])) if row.get("takerFeeRate") is not None else None
    if taker is not None and (not taker.is_finite() or not 0 <= taker < 1):
        raise ValueError("BingX Gold taker fee is invalid")
    return dict(precision=precision, minimum=str(minimum), notional=str(notional),
                price_precision=price_precision, taker_fee_bps=float(taker * 10_000) if taker is not None else None)


def paper_quantity(quantity, fill, terms):
    if terms is None:
        return 0
    units = Decimal(str(quantity)).quantize(Decimal(1).scaleb(-terms["precision"]), rounding=ROUND_DOWN)
    if units < Decimal(terms["minimum"]) or units * Decimal(str(fill)) < Decimal(terms["notional"]):
        return 0
    return float(units)


def paper_margin_budget(config, equity):
    budget = equity * config.margin_fraction
    if config.sizing_mode == "fixed_margin":
        budget = min(budget, config.fixed_margin_usdt)
    elif config.sizing_mode == "equity_fraction":
        budget = min(budget, equity * config.equity_sizing_fraction)
    if config.max_margin_usdt is not None:
        budget = min(budget, config.max_margin_usdt)
    return budget


class SessionWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: Literal["Sydney", "Tokyo", "London", "New York"]
    opens: time
    closes: time
    opening_minutes: int = Field(60, ge=15, le=180)
    enabled: bool = True
    closed_dates: frozenset[str] = frozenset()
    zones: ClassVar = dict(Sydney="Australia/Sydney", Tokyo="Asia/Tokyo",
                           London="Europe/London", **{"New York": "America/New_York"})

    @model_validator(mode="after")
    def aligned(self):
        if any(t.tzinfo or t.second or t.microsecond or t.minute % 15 for t in (self.opens, self.closes)):
            raise ValueError("Session clocks must align to local quarter hours")
        duration = ((self.closes.hour * 60 + self.closes.minute)
                    - (self.opens.hour * 60 + self.opens.minute)) % 1440
        if not self.opening_minutes < duration or self.opening_minutes % 15:
            raise ValueError("Opening profile must end on a quarter hour before session close")
        return self

    def occurrences(self, stamp):
        zone = ZoneInfo(self.zones[self.name])
        today = datetime.fromtimestamp(stamp / 1000, zone).date()
        for day in (today - timedelta(days=1), today, today + timedelta(days=1)):
            end_day = day + timedelta(days=self.closes < self.opens)
            start = datetime.combine(day, self.opens, zone)
            end = datetime.combine(end_day, self.closes, zone)
            if any(value.utcoffset() != value.replace(fold=1).utcoffset() for value in (start, end)):
                continue
            first, last = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
            freeze = first + self.opening_minutes * MINUTE
            if freeze >= last:
                continue
            yield dict(id=f"{self.name}:{first}", name=self.name, start=first,
                       freeze=freeze, end=last, local_date=day.isoformat(), closed=day.weekday() >= 5 or day.isoformat() in self.closed_dates,
                       enabled=self.enabled)


GoldSignalFamily = Literal["both", "breakout", "reversal", "structure_breakout",
                           "structure_reversal", "liquidity_sweep", "hybrid", "channel_reversal", "channel_profile_reversal"]
CHANNEL_FAMILIES = ("channel_reversal", "channel_profile_reversal")
STRUCTURE_FAMILIES = ("structure_breakout", "structure_reversal", "liquidity_sweep", "hybrid", *CHANNEL_FAMILIES)
SessionName = Literal["Sydney", "Tokyo", "London", "New York"]
SESSION_STRATEGY_FIELDS = ("signal_family", "pivot_strength", "confirmation_minutes", "atr_period", "atr_buffer",
                           "target_r", "bins", "value_area", "profile_mode", "partial_fraction",
                           "trailing_atr", "break_even_r", "enforce_min_net_rr", "min_reward_risk",
                           "require_positive_net_reward", "enforce_session_risk_limit", "max_trades")


class SessionStrategy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    preset_id: str
    revision: int = Field(ge=1)
    parameters: dict


class UnifiedGoldConfig(GoldConfig):
    strategy_id: ClassVar[str] = GOLD_UNIFIED
    morning_reversal: ClassVar[bool] = False
    symbol: Literal["NCCOGOLD2USD-USDT"] = GOLD_CONTRACT
    timezone: Literal["UTC"] = "UTC"
    risk_fraction: float = Field(.0025, gt=0, le=.01)
    daily_loss_fraction: float = Field(.01, gt=0, le=.03)
    max_drawdown: float = Field(.10, gt=0, le=.25)
    max_margin_usdt: float | None = Field(None, gt=0)
    margin_fraction: float = Field(.25, gt=0, le=.25)
    sizing_mode: Literal["risk", "fixed_margin", "equity_fraction"] = "risk"
    fixed_margin_usdt: float = Field(100, gt=0, le=1e9)
    equity_sizing_fraction: float = Field(.10, gt=0, le=.25)
    # UTC millisecond intervals from a user-supplied economic calendar.
    news_blackouts: tuple[tuple[int, int], ...] = ()
    margin_mode: Literal["cross", "isolated"] = "cross"
    leverage: float = Field(1, ge=1, le=GOLD_MAX_PAPER_LEVERAGE)
    enforce_min_net_rr: bool = False
    enforce_session_risk_limit: bool = False
    require_positive_net_reward: bool = False
    min_reward_risk: float = Field(1.25, gt=0, le=20)
    max_trades: int = Field(3, ge=1, le=10)
    break_even_r: float = 1
    loss_streak_limit: int = 2
    confirmation_minutes: Literal[1, 5, 15] = 5
    target_r: float = Field(2, gt=0, le=10)
    max_entry_spread_bps: float = Field(8, ge=0, le=100)
    max_entry_slippage_bps: float = Field(5, ge=0, le=100)
    sync_alert_seconds: int = Field(30, ge=5, le=300)
    quote_age_ms: int = Field(5_000, ge=1, le=30_000)
    signal_family: GoldSignalFamily = "both"
    pivot_strength: int = Field(3, ge=1, le=12)
    session_filter: Literal["all", "Sydney", "Tokyo", "London", "New York"] = "all"
    session_strategies: dict[SessionName, SessionStrategy] = Field(default_factory=dict)
    sessions: tuple[SessionWindow, ...] = (
        SessionWindow(name="Sydney", opens=time(8), closes=time(17)),
        SessionWindow(name="Tokyo", opens=time(9), closes=time(18)),
        SessionWindow(name="London", opens=time(8), closes=time(17)),
        SessionWindow(name="New York", opens=time(9, 30), closes=time(16)),
    )

    @model_validator(mode="before")
    @classmethod
    def migrate_market_execution(cls, data):
        if isinstance(data, dict):
            obsolete = {"breakout_execution", "reversal_execution", "max_entry_deviation_bps",
                        "max_entry_atr", "max_entry_age_ms", "max_confirmation_age_ms"}
            return {key: value for key, value in data.items() if key not in obsolete}
        return data

    @model_validator(mode="after")
    def unique_sessions(self):
        if len({item.name for item in self.sessions}) != len(self.sessions):
            raise ValueError("Session names must be unique")
        if any(start < 0 or start >= end for start, end in self.news_blackouts):
            raise ValueError("News blackout intervals must be ordered UTC milliseconds")
        for selection in self.session_strategies.values():
            if not selection.parameters.keys() <= set(SESSION_STRATEGY_FIELDS):
                raise ValueError("Session presets can override strategy parameters only")
            type(self).model_validate(self.model_dump() | selection.parameters | {"session_strategies": {}})
        return self

    @cached_property
    def configuration_revision(self):
        data = self.model_dump(mode="json")
        if data["pivot_strength"] == 3:
            data.pop("pivot_strength")
        for session in data["sessions"]:
            session["closed_dates"].sort()
        return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]

    @cached_property
    def session_configurations(self):
        base = self.model_dump() | {"session_strategies": {}}
        return {name:type(self).model_validate(base | selection.parameters)
                for name,selection in self.session_strategies.items()}

    @cached_property
    def strategy_atr_history(self):
        return max([self.atr_period, *(item.atr_period for item in self.session_configurations.values())])

    def bounds(self, day):
        midnight = int(datetime.combine(day, time(), timezone.utc).timestamp() * 1000)
        return midnight, midnight, midnight, midnight + DAY

    def all_session_windows(self, stamp):
        return [window for session in self.sessions for window in session.occurrences(stamp)]

    def session_execution_enabled(self, name):
        return name is not None and self.session_filter in ("all", name)

    def execution_windows(self, stamp):
        return [window for window in self.all_session_windows(stamp)
                if self.session_execution_enabled(window["name"]) and window["enabled"] and not window["closed"]]

    def active_market_sessions(self, stamp):
        return [window for window in self.all_session_windows(stamp)
                if window["enabled"] and not window["closed"] and window["start"] <= stamp < window["end"]]

    def active_execution_sessions(self, stamp):
        return [window for window in self.active_market_sessions(stamp)
                if self.session_execution_enabled(window["name"])]

    def evaluate(self, state, candle, contiguous):
        """Update every overlapping session before selecting at most one candidate."""
        book = state.setdefault("gold_sessions", {})
        references = state.setdefault("gold_references", [])
        recent = state.setdefault("gold_minutes", [])
        events, candidates = [], []
        if not contiguous:
            recent.clear()
            state.pop("market_structure", None)
            state.pop("structural_channel_bars", None)
            events.extend(dict(kind="Profile invalidated", session_id=key, window=session.get("window"),
                               reason="Missing candles")
                          for key, session in book.items() if session.get("valid"))
            for item in book.values():
                item.update(valid=False, pending=None)
        recent.append(asdict(candle))
        del recent[:-60]
        structure_modes = {strategy.pivot_strength for strategy in (self, *self.session_configurations.values())
                           if strategy.signal_family in STRUCTURE_FAMILIES}
        channel_modes = {strategy.pivot_strength for strategy in (self, *self.session_configurations.values())
                         if strategy.signal_family in CHANNEL_FAMILIES}
        channel_setups = {}
        if not channel_modes:
            state.pop("structural_channel_bars", None)
        elif candle.end % (15 * MINUTE) == 0 and len(recent) >= 15:
            completed = aggregate([Candle(**row) for row in recent[-15:]], 15 * MINUTE, candle.end)
            if completed:
                primary = completed[-1]
                history = state.setdefault("structural_channel_bars", [])
                if history and history[-1]["start"] + primary.interval != primary.start:
                    history.clear()
                if len(history) >= 24:
                    bars = [Candle(**row) for row in history]
                    for strength in channel_modes:
                        channel_setups[strength] = channel_reversal(analyze_structure(bars, strength, legacy_execution=True), primary)
                history.append(asdict(primary))
                del history[:-120]
        structure = {}
        if not structure_modes:
            state.pop("market_structure", None)
        if structure_modes and candle.end % (15 * MINUTE) == 0 and len(recent) >= 15:
            book_structure = state.setdefault("market_structure", {})
            for key in list(book_structure):
                if int(key) not in structure_modes:
                    book_structure.pop(key)
            primary = aggregate([Candle(**row) for row in recent[-15:]], 15 * MINUTE, candle.end)
            hourly = aggregate([Candle(**row) for row in recent], 60 * MINUTE, candle.end)
            if primary:
                for strength in structure_modes:
                    track = book_structure.setdefault(str(strength), {"primary": {}, "hourly": {}})
                    events_at_close = update_structure(track["primary"], primary[-1], strength)
                    if hourly:
                        update_structure(track["hourly"], hourly[-1], strength)
                    structure[strength] = (events_at_close, track["hourly"].get("trend", 0))

        active = {window["id"]: window for window in self.active_market_sessions(candle.start)}
        for key in list(book.keys() - active.keys()):
            session = book.pop(key)
            if not session.get("complete") and session.get("window"):
                events.append(dict(kind="Session ended", session_id=key, window=session["window"],
                                   reason="Complete session profile unavailable"))
        for key, window in active.items():
            name = window["name"]
            strategy = self.session_configurations.get(name, self)
            binding = self.session_strategies.get(name)
            if key not in book:
                completed = [ref for ref in references if ref["end"] <= window["start"]]
                book[key] = dict(valid=candle.start == window["start"], bars=[], levels=None,
                                 pending=None, accepted=0,
                                 previous_same=next((ref for ref in reversed(completed)
                                                     if ref["name"] == window["name"]), None),
                                 previous_chronological=completed[-1] if completed else None)
                book[key]["window"] = window
                events.extend([
                    dict(kind="Session started", session_id=key, window=window, at=candle.start,
                         previous=book[key]["previous_chronological"], joined=candle.start > window["start"]),
                    dict(kind="Analysis started", session_id=key, window=window, at=candle.start),
                ])
                if not book[key]["valid"]:
                    events.append(dict(kind="Profile unavailable", session_id=key, reason="Missing opening candles"))
                if completed:
                    prior = completed[-1]
                    events.append(dict(kind="Previous profile", session_id=key, reference_session_id=prior["id"], reference_window=prior, window=window, at=candle.start,
                                       **prior["levels"]))
            session = book[key]
            parameters = {field:getattr(strategy,field) for field in SESSION_STRATEGY_FIELDS}
            previous = session.get("strategy_parameters")
            if previous is not None and {"pivot_strength": 3, **previous} != parameters:
                pending = session.pop("pending",None)
                if pending:
                    events.append(dict(kind="Expired",session_id=key,window=window,
                                       signal_id=pending.get("signal_id"),side=pending["side"],family=pending["family"],
                                       configuration_revision=pending.get("configuration_revision"),
                                       reason="Strategy revision changed before confirmation"))
                if any(previous[field] != parameters[field] for field in ("bins","value_area","profile_mode")
                       if field in previous):
                    session.update(valid=False,levels=None)
                    events.append(dict(kind="Profile invalidated",session_id=key,window=window,
                                       reason="Profile settings changed during the session"))
                session["accepted"] = 0
            session["strategy_parameters"] = parameters
            if not session["valid"]:
                continue
            session["bars"].append(asdict(candle))
            is_boundary = candle.end in (window["freeze"], window["end"])
            will_update = candle.end % (15 * MINUTE) == 0
            if is_boundary or will_update:
                try:
                    levels = volume_profile([Candle(**bar) for bar in session["bars"]],
                                            window["start"], candle.end, strategy)
                except ValueError as error:
                    if is_boundary:
                        events.append(dict(kind="Profile unavailable", reason=str(error), session_id=key))
                    continue
                session["developing"] = levels
                session["developing_at"] = candle.end
                events.append(dict(kind="Developing profile", session_id=key, window=window, **levels))
                if candle.end == window["freeze"]:
                    session["levels"] = levels
                    opening_range = dict(range_high=max(bar["high"] for bar in session["bars"]),
                                         range_low=min(bar["low"] for bar in session["bars"]))
                    events.append(dict(kind="Profile frozen", session_id=key, window=window, signal_family=strategy.signal_family, **levels, **opening_range))
                    events.append(dict(kind="Profile activated", session_id=key, window=window))
                if candle.end == window["end"]:
                    references.append(dict(window, levels=levels))
                    del references[:-32]
                    session["complete"] = True
                    if session["levels"]:
                        events.append(dict(kind="Profile validity ended", session_id=key, window=window))
                    events.append(dict(kind="Session completed", session_id=key, window=window, **levels))
            if candle.start >= window["freeze"] and session["levels"] and candle.end < window["end"]:
                pending = session.get("pending")
                ranges = state["ranges"][-strategy.atr_period:]
                if strategy.signal_family in CHANNEL_FAMILIES:
                    signal = strategy.confirm(session, recent, candle, ranges,
                                              channel_setup=channel_setups.get(strategy.pivot_strength))
                elif strategy.signal_family in STRUCTURE_FAMILIES:
                    signal = strategy.confirm(session, recent, candle, ranges, structure.get(strategy.pivot_strength))
                else:
                    signal = strategy.confirm(session, recent, candle, ranges)
                next_pending = session.get("pending")
                trace = dict(session_id=key, session_name=name, configuration_revision=strategy.configuration_revision,
                             execution_eligible=self.session_execution_enabled(name))
                if binding:
                    trace.update(preset_id=binding.preset_id, preset_revision=binding.revision)
                trace["session_local_date"] = window["local_date"]
                trace.update(levels=session["levels"], profile_available_at=window["freeze"],
                             context=state.get("gold_context"), signal_interval="15m")
                if next_pending and next_pending is not pending:
                    signal_id = f"{key}:{candle.end}:{next_pending['family']}"
                    next_pending["signal_id"] = signal_id
                    next_pending["configuration_revision"] = strategy.configuration_revision
                    events.append(dict(kind="Candidate", **trace, signal_id=signal_id,
                                       price=candle.close, side=next_pending["side"], family=next_pending["family"],
                                       **({"structural_evidence": next_pending["structural_evidence"]}
                                          if "structural_evidence" in next_pending else {})))
                if pending and next_pending is not pending and not signal:
                    events.append(dict(kind="Expired", **trace, signal_id=pending.get("signal_id"), price=candle.close,
                                       side=pending["side"], family=pending["family"],
                                       reason_code=pending.get("reason_code", "FOLLOW_THROUGH_FAILED"),
                                       reason=pending.get("reason", "Follow-through did not confirm within the allowed window"),
                                       diagnostics=pending.get("diagnostics")))
                if signal and pending:
                    trace["signal_id"] = pending.get("signal_id")
                if signal:
                    candidates.append(dict(signal, **trace))
        for event in events:
            window = event.get("window") or active.get(event.get("session_id")) or book.get(event.get("session_id"), {}).get("window")
            if window:
                event.update(session_name=window["name"], session_local_date=window["local_date"])
        hourly = aggregate([Candle(**row) for row in recent], 60 * MINUTE, candle.end)
        if hourly:
            bar = hourly[-1]
            change = bar.close - bar.open
            state["gold_context"] = dict(as_of=bar.end, direction="Bullish" if change > 0 else
                                         "Bearish" if change < 0 else "Balanced", range=bar.high - bar.low)
        state["levels"] = next((book[key]["levels"] for key in active if book[key]["valid"] and book[key]["levels"]), None)
        events.extend(dict(kind="Monitoring only", price=candle.close, reason_code="SESSION_EXECUTION_DISABLED",
                           reason="Session excluded by the effective execution filter", **candidate)
                      for candidate in candidates if not candidate["execution_eligible"])
        candidates = [candidate for candidate in candidates if candidate["execution_eligible"]]
        if len({candidate["side"] for candidate in candidates}) > 1:
            events.extend(dict(kind="Confirmed", price=candle.close, **candidate) for candidate in candidates)
            events.extend(dict(kind="Entry skipped", reason="Opposing session signals",
                               price=candle.close, **candidate) for candidate in candidates)
            return events, None
        if not candidates:
            return events, None
        chosen = min(candidates, key=lambda candidate: abs(candle.close - candidate["stop"]) /
                     abs(candidate["target"] - candle.close))
        events.extend(dict(kind="Confirmed", price=candle.close, **candidate) for candidate in candidates)
        events.extend(dict(kind="Entry skipped", reason="Higher reward-to-risk candidate selected",
                           price=candle.close, **candidate) for candidate in candidates if candidate is not chosen)
        return events, chosen

    def confirm(self, session, recent, candle, ranges, structure=None, *, channel_setup=None):
        if len(ranges) < self.atr_period:
            return None
        atr = sum(ranges) / len(ranges)
        levels = session["levels"]
        val, vah = levels["val"], levels["vah"]
        pending = session.get("pending")
        if pending and candle.end >= pending["expires"]:
            session.pop("pending")
            side, boundary, family = pending["side"], pending["boundary"], pending["family"]
            continued = side * (candle.close - pending["close"]) > 0
            within_value = val < candle.close < vah
            valid_location = side * (candle.close - boundary) > 0
            if family == "reversal":
                valid_location = within_value
            elif family == "channel_profile_reversal":
                valid_location = valid_location and within_value
            if candle.end != pending["expires"] or len(recent) < self.confirmation_minutes or not continued or not valid_location:
                pending.update(reason_code="FOLLOW_THROUGH_FAILED", reason="Follow-through close did not confirm the setup",
                               diagnostics=dict(signal_price=pending["close"], confirmation_close=candle.close,
                                                followed_through=continued, valid_profile_location=valid_location,
                                                confirmation_minutes=self.confirmation_minutes))
            else:
                stop = pending["extreme"] - side * atr * self.atr_buffer
                target = (levels["poc"] if family == "reversal" else pending.get("target"))
                if target is None:
                    target = candle.close + side * self.target_r * abs(candle.close - stop)
                reference_fill = candle.close * (1 + side * (self.slippage_bps + self.spread_bps / 2) / 10_000)
                diagnostics = entry_economics(side=side, intended=candle.close, fill=reference_fill,
                    stop=stop, target=target, fee_rate=self.fee_bps / 10_000, slip_bps=self.slippage_bps,
                    spread_bps=self.spread_bps, min_net_rr=self.min_reward_risk)
                diagnostics["estimated_from_signal_close"] = True
                if side * (target - candle.close) <= 0:
                    pending.update(reason_code="VALID_TARGET_NOT_FOUND",
                                   reason="Structural target does not offer reward from the confirmation close",
                                   diagnostics=diagnostics)
                else:
                    signal = dict(side=side, stop=stop, target=target, family=family, boundary=boundary)
                    if pending.get("structural_evidence"):
                        signal["structural_evidence"] = pending["structural_evidence"]
                    return signal
        if candle.end % (15 * MINUTE) or len(recent) < 15:
            return None
        bars = aggregate([Candle(**bar) for bar in recent[-15:]], 15 * MINUTE, candle.end)
        if not bars:
            return None
        primary = bars[0]
        outside = 1 if primary.close > vah else -1 if primary.close < val else 0
        prior = session["accepted"]
        session["accepted"] = outside
        swept_high, swept_low = primary.high > vah, primary.low < val
        if self.signal_family in CHANNEL_FAMILIES:
            if not channel_setup:
                return None
            side = channel_setup["side"]
            if self.signal_family == "channel_profile_reversal":
                reclaimed = (primary.low <= val < primary.close < vah if side == 1
                             else primary.high >= vah > primary.close > val)
                if not reclaimed:
                    return None
            session["pending"] = dict(channel_setup, family=self.signal_family, close=primary.close,
                                      expires=candle.end + self.confirmation_minutes * MINUTE)
            return None
        if self.signal_family in STRUCTURE_FAMILIES:
            events, regime = structure or ([], 0)
            kind = {"structure_breakout": "BOS", "structure_reversal": "CHoCH",
                    "liquidity_sweep": "Sweep", "hybrid": "BOS"}[self.signal_family]
            matches = [event for event in events if event["kind"] == kind and (
                self.signal_family != "hybrid" or event["side"] == outside == regime and outside != prior)]
            if len(matches) != 1:
                return None
            event = matches[0]
            side, family = event["side"], self.signal_family
            boundary, extreme = event["boundary"], event["extreme"]
            if family == "hybrid":
                boundary = max(boundary, vah) if side == 1 else min(boundary, val)
                extreme = boundary
        elif outside and outside != prior and self.signal_family != "reversal":
            side, family = outside, "breakout"
        elif not outside and swept_high != swept_low and not prior and self.signal_family != "breakout":
            side, family = (-1 if swept_high else 1), "reversal"
        else:
            return None
        if family in ("breakout", "reversal"):
            boundary = vah if (side == 1) == (family == "breakout") else val
            extreme = boundary if family == "breakout" else primary.low if side == 1 else primary.high
        session["pending"] = dict(side=side, family=family, boundary=boundary, extreme=extreme,
                                  close=primary.close, expires=candle.end + self.confirmation_minutes * MINUTE)
        if family == "liquidity_sweep" and event.get("target") is not None:
            session["pending"]["target"] = event["target"]
        return None
