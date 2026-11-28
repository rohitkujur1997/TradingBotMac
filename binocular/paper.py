from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
import json
from math import isfinite
import sqlite3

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
                if (current or not 0 <= now - stamp <= rules.max_delay_ms
                        or len(positions) >= rules.max_positions
                        or not 1 <= rules.leverage <= rules.max_leverage):
                    return
                realized = self.db.execute("SELECT COALESCE(SUM(pnl),0) FROM paper_order WHERE day=?",
                                           (stamp // DAY,)).fetchone()[0]
                if realized <= -rules.daily_loss:
                    return
                exposure = sum(p["fill_price"] * p["quantity"] for p in positions)
                balance = 1000 + self.db.execute("SELECT COALESCE(SUM(pnl),0) FROM paper_order").fetchone()[0]
                fill = event["price"] * (1 + direction * slippage)
                per_unit_risk = abs(fill - signal["stop"]) + fee * (fill + signal["stop"])
                if per_unit_risk <= 0 or (fill - signal["stop"]) * direction <= 0:
                    return
                quantity = min(rules.cash_risk / per_unit_risk,
                               (min(balance, rules.max_margin) * rules.leverage - exposure) / fill,
                               (rules.max_exposure - exposure) / fill)
                precision = int(contract["quantityPrecision"])
                quantity = float(Decimal(str(quantity)).quantize(
                    Decimal(1).scaleb(-precision), rounding=ROUND_DOWN))
                minimum_coin = float(contract.get("minSizeCoin", contract.get("tradeMinQuantity")))
                minimum_usdt = float(contract.get("minSizeUsd", contract.get("tradeMinUSDT")))
                if quantity <= 0 or quantity < minimum_coin or quantity * fill < minimum_usdt:
                    return
                payload = dict(id=identifier, symbol=symbol, interval=interval, state=action,
                               signal_time=signal["time"], time=stamp, side=direction,
                               signal_price=signal["price"], fill_price=fill, stop=signal["stop"],
                               targets=signal["targets"], quantity=quantity,
                               exit_target=config.effective_exit_target if config else 2,
                               follow_through=config.effective_follow_through if config else True,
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
