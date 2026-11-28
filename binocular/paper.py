from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_DOWN
import json
from math import isfinite
import sqlite3

from .domain import Candle
from .gold import GOLD, MINUTE, morning_direction, session_levels, update_signal
from .strategy import DAY


@dataclass(frozen=True)
class Risk:
    cash_risk: float = 10
    max_margin: float = 250
    leverage: float = 2
    max_leverage: float = 3
    max_positions: int = 3
    max_exposure: float = 500
    daily_loss: float = 30
    max_delay_ms: int = 120_000

    def __post_init__(self):
        amounts = (self.cash_risk, self.max_margin, self.leverage, self.max_leverage,
                   self.max_exposure, self.daily_loss)
        if (any(not isfinite(value) or value <= 0 for value in amounts)
                or self.leverage < 1 or self.max_leverage < 1
                or self.max_positions < 1 or self.max_delay_ms < 1):
            raise ValueError("Risk limits must be finite and positive")


class Paper:
    """Local account using deterministic event IDs and atomic position updates."""

    def __init__(self, db: sqlite3.Connection, risk=Risk()):
        self.db = db
        self.risk = risk
        db.executescript("""
            CREATE TABLE IF NOT EXISTS paper_position
                (symbol TEXT PRIMARY KEY, interval TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paper_order
                (id TEXT PRIMARY KEY, day INTEGER NOT NULL, pnl REAL NOT NULL, payload TEXT NOT NULL);
        """)

    def positions(self):
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM paper_position ORDER BY symbol")]

    def orders(self):
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM paper_order ORDER BY rowid DESC LIMIT 250")]

    def order(self, symbol, interval, candle, event, now, contract, config=None):
        action = event["state"]
        if action == "CONFIRMED":
            return
        signal = event["signal"]
        stamp = candle["start"] + candle["interval"]
        identifier = f"{symbol}:{interval}:{event['time']}:{action}"
        direction = signal["side"]
        slippage = .0002
        fee = .0005
        with self.db:
            if self.db.execute("SELECT 1 FROM paper_order WHERE id=?", (identifier,)).fetchone():
                return
            positions = self.positions()
            current = next((p for p in positions if p["symbol"] == symbol), None)
            pnl = 0.
            if action in ("LONG", "SHORT"):
                rules = self.risk
                if not 0 <= now - stamp <= rules.max_delay_ms:
                    return
                if current:
                    return "Position already open for this symbol"
                if len(positions) >= rules.max_positions:
                    return "Maximum open positions reached"
                if not 1 <= rules.leverage <= rules.max_leverage:
                    return "Leverage exceeds the paper limit"
                realized = self.db.execute("SELECT COALESCE(SUM(pnl),0) FROM paper_order WHERE day=?",
                                           (stamp // DAY,)).fetchone()[0]
                if realized <= -rules.daily_loss:
                    return "Daily loss limit reached"
                exposure = sum(p["fill_price"] * p["quantity"] for p in positions)
                balance = 1000 + self.db.execute("SELECT COALESCE(SUM(pnl),0) FROM paper_order").fetchone()[0]
                fill = event["price"] * (1 + direction * slippage)
                per_unit_risk = abs(fill - signal["stop"]) + fee * (fill + signal["stop"])
                if per_unit_risk <= 0 or (fill - signal["stop"]) * direction <= 0:
                    return "Stop is invalid after modeled costs"
                quantity = min(rules.cash_risk / per_unit_risk,
                               (min(balance, rules.max_margin) * rules.leverage - exposure) / fill,
                               (rules.max_exposure - exposure) / fill)
                precision = int(contract["quantityPrecision"])
                quantity = float(Decimal(str(quantity)).quantize(
                    Decimal(1).scaleb(-precision), rounding=ROUND_DOWN))
                minimum_coin = float(contract.get("minSizeCoin", contract.get("tradeMinQuantity")))
                minimum_usdt = float(contract.get("minSizeUsd", contract.get("tradeMinUSDT")))
                if quantity <= 0 or quantity < minimum_coin or quantity * fill < minimum_usdt:
                    return "Position size is below the minimum within paper exposure and risk limits"
                payload = dict(id=identifier, symbol=symbol, interval=interval, state=action,
                               signal_time=signal["time"], time=stamp, side=direction,
                               signal_price=signal["price"], fill_price=fill, stop=signal["stop"],
                               targets=signal["targets"], quantity=quantity,
                               exit_target=config.exit_target if config else 2,
                               follow_through=config.follow_through if config else True,
                               watermark=stamp,
                               active_risk=quantity * per_unit_risk, pnl=0.)
                self.db.execute("INSERT INTO paper_position VALUES (?,?,?)",
                                (symbol, interval, json.dumps(payload)))
            else:
                if not current or current["interval"] != interval or current["signal_time"] != signal["time"]:
                    return
                fill = event["price"] * (1 - direction * slippage)
                entry, quantity = current["fill_price"], current["quantity"]
                pnl = quantity * ((fill - entry) * direction - fee * (entry + fill))
                payload = {**current, "id": identifier, "state": action, "time": stamp,
                           "exit_fill": fill, "pnl": pnl}
                self.db.execute("DELETE FROM paper_position WHERE symbol=?", (symbol,))
            self.db.execute("INSERT INTO paper_order VALUES (?,?,?,?)",
                            (identifier, stamp // DAY, pnl, json.dumps(payload)))

    def settle(self, symbol, interval, candle, now):
        position = next((p for p in self.positions()
                         if p["symbol"] == symbol and p["interval"] == interval), None)
        if not position or candle["start"] < position.get("watermark", position["time"]):
            return
        if candle["start"] > position.get("watermark", position["time"]):
            raise ValueError(f"Paper position {symbol} requires missing candle recovery")
        side = position["side"]
        stop = position["stop"]
        target = position["targets"][position.get("exit_target", 2) - 1]
        close = candle["close"]
        if candle["low"] <= stop if side == 1 else candle["high"] >= stop:
            state, price = "STOP LOSS", stop
        elif candle["high"] >= target if side == 1 else candle["low"] <= target:
            state, price = "TARGET HIT", target
        elif (position.get("follow_through", True) and candle["start"] == position["time"]
              and side * (close - position["signal_price"]) <= 0):
            state, price = "EARLY EXIT", close
        else:
            position["watermark"] = candle["start"] + candle["interval"]
            with self.db:
                self.db.execute("UPDATE paper_position SET payload=? WHERE symbol=?",
                                (json.dumps(position), symbol))
            return
        event = dict(state=state, price=price, time=candle["start"],
                     signal=dict(side=side, time=position["signal_time"]))
        self.order(symbol, interval, candle, event, now, None)

    def account(self, marks):
        positions = self.positions()
        realized = self.db.execute("SELECT COALESCE(SUM(pnl),0) FROM paper_order").fetchone()[0]
        unrealized = sum((marks.get((p["symbol"], p["interval"]), p["fill_price"])
                          - p["fill_price"]) * p["side"] * p["quantity"] for p in positions)
        return dict(positions=positions, orders=self.orders(), balance=1000 + realized,
                    realized=realized, unrealized=unrealized,
                    exposure=sum(p["quantity"] * p["fill_price"] for p in positions),
                    active_risk=sum(p["active_risk"] for p in positions))


class GoldPaper:
    """Gold's isolated virtual account, shared by the scanner and chronological replay."""

    def __init__(self, db):
        self.db = db

    def load(self):
        row = self.db.execute("SELECT payload FROM gold_state WHERE id=1").fetchone()
        return json.loads(row[0]) if row else {}

    def commit(self, state, events=(), *, candle=None):
        with self.db:
            for event in events:
                self.db.execute("INSERT INTO gold_event VALUES (?,?,?,?)",
                                (event["id"], event["session"], event["time"], json.dumps(event)))
            if candle:
                symbol = state["market_symbol"]
                self.db.execute("INSERT OR REPLACE INTO gold_candle VALUES (?,?,?)",
                                (symbol, candle.start, json.dumps(asdict(candle))))
                self.db.execute("DELETE FROM gold_candle WHERE symbol=? AND start < ?",
                                (symbol, candle.end - 600 * candle.interval))
            self.db.execute("INSERT OR REPLACE INTO gold_state VALUES (1,?)", (json.dumps(state),))

    def candles(self, symbol):
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM gold_candle WHERE symbol=? ORDER BY start", (symbol,))]

    def events(self, limit=200):
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM gold_event ORDER BY stamp DESC, rowid DESC LIMIT ?", (limit,))]

    @staticmethod
    def fill(price, side, config):
        return price * (1 + side * (config["slippage_bps"] + config["spread_bps"] / 2) / 10_000)

    @classmethod
    def step(cls, state, candle, bounds, config, *, eligible=True, funding=()):
        if (candle.interval != MINUTE or candle.start % MINUTE
                or candle.end <= state.get("cursor", 0)):
            return []
        day = config.local(candle.start).date().isoformat()
        session_start = bounds[0] if bounds else None
        new_session = state.get("session") != day or state.get("session_start") != session_start
        position = state.get("position")
        contiguous = state.get("cursor") == candle.start
        if position and not contiguous:
            raise ValueError("Open Gold position requires missing minute recovery")
        if new_session:
            state.update(session=day, session_start=session_start, bars=[], ranges=[], levels=None, extreme=None,
                         closes=0, trades=0, daily=0., gap=False, previous_close=None, morning_side=None)
        elif not contiguous:
            state.update(gap=state["gap"] or (bounds is not None and candle.start > session_start), ranges=[],
                         previous_close=None, extreme=None, closes=0)
        state.update(cursor=candle.end, mark=candle.close)
        state.setdefault("realized", 0.)
        state.setdefault("start_balance", config.starting_balance)
        events = []

        def record(kind, **fields):
            event = dict(id=f"{GOLD}:{day}:{candle.start}:{len(events)}",
                         session=day, time=candle.end, kind=kind, **fields)
            events.append(event)
            state["realized"] += event.get("pnl", 0)
            state["daily"] += event.get("pnl", 0)
            for cost in ("fee", "slippage", "spread"):
                if cost in event:
                    state[cost] = state.get(cost, 0) + event[cost]
            if kind == "Funding":
                state["funding_pnl"] = state.get("funding_pnl", 0) + event["pnl"]

        previous = state["previous_close"]
        true_range = candle.high - candle.low
        if previous is not None:
            true_range = max(true_range, abs(candle.high - previous), abs(candle.low - previous))
        state["ranges"] = (state["ranges"] + [true_range])[-config.atr_period:]
        state["previous_close"] = candle.close

        if position:
            side = position["side"]
            stop, target = position["stop"], position["target"]
            costs = position["costs"]
            for stamp, mark, rate in funding:
                if candle.start <= stamp < candle.end:
                    pnl = -side * position["quantity"] * mark * rate
                    position["trade_pnl"] += pnl
                    record("Funding", pnl=pnl, price=mark, funding_rate=rate, funding_time=stamp,
                           side=side, quantity=position["quantity"], entry_id=position["entry_id"])
            hit_stop = candle.low <= stop if side == 1 else candle.high >= stop
            hit_target = candle.high >= target if side == 1 else candle.low <= target
            if hit_stop or (hit_target and not position["partial"]):
                fraction = costs["partial_fraction"] if not hit_stop else 0
                quantity = position["quantity"] * (fraction or 1)
                price = (min(stop, candle.open) if side == 1 else max(stop, candle.open)) if hit_stop else target
                fill = cls.fill(price, -side, costs)
                fee = fill * quantity * costs["fee_bps"] / 10_000
                pnl = side * quantity * (fill - position["fill"]) - fee
                position["trade_pnl"] += pnl
                kind = "Stop" if hit_stop else "Partial" if fraction else "Target"
                record(kind, fill=fill, price=price, side=side, quantity=quantity, pnl=pnl, fee=fee,
                       slippage=quantity * price * costs["slippage_bps"] / 10_000,
                       spread=quantity * price * costs["spread_bps"] / 20_000,
                       entry_id=position["entry_id"], trade_pnl=position["trade_pnl"])
                if fraction:
                    position["quantity"] -= quantity
                    position["partial"] = True
                else:
                    state["position"] = None
            if state.get("position") and position["partial"] and costs["trailing_atr"] > 0 and len(state["ranges"]) == config.atr_period:
                atr = sum(state["ranges"]) / config.atr_period
                candidate = candle.close - side * atr * costs["trailing_atr"]
                if side * (candidate - position["stop"]) > 0:
                    position["stop"] = candidate
                    record("Trail", stop=candidate, entry_id=position["entry_id"])

        if bounds is None:
            return events
        start, profile_start, profile_end, signal_end = bounds
        if start <= candle.start < profile_end:
            state["bars"].append(asdict(candle))
            if candle.end == profile_start:
                try:
                    state["morning_side"] = morning_direction([Candle(**row) for row in state["bars"]],
                                                             start, profile_start, config)
                except ValueError:
                    state["morning_side"] = None
            if candle.end == profile_end:
                try:
                    state["levels"] = session_levels([Candle(**row) for row in state["bars"]], bounds, config)
                except ValueError as error:
                    record("Profile unavailable", reason=str(error))
                state["bars"] = []
        if (position or not profile_end <= candle.start < signal_end
                or state["gap"] or not state["levels"]):
            return events
        signal_state = {**state, **state["levels"]}
        signals, signal = update_signal(signal_state, candle, config)
        for key in ("extreme", "closes"):
            state[key] = signal_state[key]
        for item in signals:
            record(**item)
        if not signal:
            return events
        equity = state["start_balance"] + state["realized"]
        remaining_loss = state["start_balance"] * config.daily_loss_fraction + state["daily"]
        side, stop, target = signal["side"], signal["stop"], signal["target"]
        costs = config.model_dump(mode="json")
        fill = cls.fill(candle.close, side, costs)
        stop_fill, target_fill = (cls.fill(price, -side, costs) for price in (stop, target))
        fee_rate = config.fee_bps / 10_000
        risk = side * (fill - stop_fill) + fee_rate * (fill + stop_fill)
        reward = side * (target_fill - fill) - fee_rate * (fill + target_fill)
        if not eligible:
            record("Entry skipped", reason="Historical or stale confirmation")
        elif state["trades"] >= config.max_trades or min(equity, remaining_loss) <= 0:
            record("Entry skipped", reason="Session risk limit")
        elif stop <= 0 or side * (fill - stop) <= 0 or min(risk, reward) <= 0:
            record("Entry skipped", reason="Invalid stop or nonpositive net reward")
        else:
            quantity = min(equity * config.risk_fraction / risk, remaining_loss / risk, equity / fill)
            fee = fill * quantity * fee_rate
            record("Entry", fill=fill, price=candle.close, side=side, quantity=quantity,
                   stop=stop, target=target, fee=fee, pnl=-fee,
                   slippage=quantity * candle.close * config.slippage_bps / 10_000,
                   spread=quantity * candle.close * config.spread_bps / 20_000)
            state["position"] = dict(**signal, fill=fill, quantity=quantity, costs=costs,
                                     partial=False, trade_pnl=-fee, entry_id=events[-1]["id"])
            state["trades"] += 1
        return events

    @classmethod
    def account(cls, state, config):
        position = state.get("position")
        unrealized = 0.
        if position:
            side = position["side"]
            costs = position["costs"]
            fill = cls.fill(state["mark"], -side, costs)
            unrealized = position["quantity"] * (side * (fill - position["fill"])
                                                  - fill * costs["fee_bps"] / 10_000)
        realized = state.get("realized", 0)
        return dict(position=position, realized=realized, daily=state.get("daily", 0),
                    unrealized=unrealized, balance=state.get("start_balance", config.starting_balance) + realized,
                    fees=state.get("fee", 0), slippage=state.get("slippage", 0),
                    spread=state.get("spread", 0), funding_pnl=state.get("funding_pnl", 0))
