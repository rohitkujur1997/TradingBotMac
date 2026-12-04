from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_DOWN
import json
from math import isfinite
import sqlite3

from .domain import Candle
from .entry import (EntryProtection, POLICIES, Quote, decide_entry, economics_rejection,
                    entry_economics, execution_reason_code, may_wait)
from .gold import morning_direction
from .gold_unified import GOLD_LV1_MAINTENANCE_RATE, GOLD_LV1_NOTIONAL, paper_margin_budget, paper_quantity
from .portfolio import BINOCULAR, GOLD_ASIAN, GOLD_NY, GOLD_UNIFIED, performance
from .strategy import DAY


def adverse_fraction(slippage_bps, spread_bps):
    return (slippage_bps + spread_bps / 2) / 10_000


def execution_price(price, side, adverse):
    return price * (1 + side * adverse)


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
    starting_balance: float = 1000
    fee_bps: float = 5
    slippage_bps: float = 2
    spread_bps: float = 0
    max_trades_per_day: int = 100
    max_drawdown: float = 1
    partial_fraction: float = 0
    trailing_pct: float = 0
    break_even_r: float = 0
    loss_streak_limit: int = 0
    loss_cooldown_minutes: int = 60

    entry_policy: str = "LEGACY"
    max_entry_deviation_bps: float = 10
    max_entry_atr: float = .5
    max_entry_spread_bps: float = 8
    max_entry_slippage_bps: float = 5
    min_entry_net_rr: float = .5
    quote_age_ms: int = 5_000

    def entry_protection(self):
        return EntryProtection(self.max_entry_deviation_bps, self.max_entry_atr, self.max_entry_spread_bps,
                               self.max_entry_slippage_bps, self.min_entry_net_rr, self.max_delay_ms, self.quote_age_ms)

    def __post_init__(self):
        self.entry_protection()
        if self.entry_policy not in POLICIES:
            raise ValueError("Unknown paper execution policy")
        amounts = (self.cash_risk, self.max_margin, self.leverage, self.max_leverage,
                   self.max_exposure, self.daily_loss, self.starting_balance)
        if (any(not isfinite(value) or value <= 0 for value in amounts)
                or self.leverage < 1 or self.max_leverage < 1
                or not 0 < self.max_drawdown <= 1 or not 0 <= self.partial_fraction < 1
                or not 0 <= self.trailing_pct <= 100 or not 0 <= self.break_even_r <= 20
                or not 0 <= self.loss_streak_limit <= 20 or not 1 <= self.loss_cooldown_minutes <= 1440
                or not all(0 <= value <= 100 for value in (self.fee_bps, self.slippage_bps, self.spread_bps))
                or self.max_trades_per_day < 1 or self.max_positions < 1 or self.max_delay_ms < 1):
            raise ValueError("Risk limits must be finite and positive")


# Retired orders remain available through the historical archive.
ACTIVE_SCANNER_ORDER = """COALESCE(json_array_length(payload,'$.targets'),0) != 4
    AND COALESCE(json_extract(payload,'$.portfolio_id'),'') != 'gg_shot'"""


class Paper:
    """Local account using deterministic event IDs and atomic position updates."""

    def __init__(self, db: sqlite3.Connection, risk=Risk(), portfolio=BINOCULAR):
        self.db = db
        self.risk = risk
        self.portfolio = portfolio
        self.generation = "legacy"
        self.metrics_cache = None
        self.position_table, self.order_table = {
            BINOCULAR: ("paper_position", "paper_order"),
        }[portfolio]
        # Allow the standalone in-memory paper engine used by the replay tests.
        if portfolio == BINOCULAR:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS paper_position
                    (symbol TEXT PRIMARY KEY, interval TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS paper_entry_pending
                    (symbol TEXT PRIMARY KEY, interval TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS paper_order
                    (id TEXT PRIMARY KEY, day INTEGER NOT NULL, pnl REAL NOT NULL, payload TEXT NOT NULL);
            """)

    def positions(self):
        return [json.loads(row[0]) for row in self.db.execute(
            f"SELECT payload FROM {self.position_table} ORDER BY symbol")]

    def orders(self):
        return [json.loads(row[0]) for row in self.db.execute(
            f"""SELECT payload FROM {self.order_table}
                WHERE {ACTIVE_SCANNER_ORDER}
                ORDER BY rowid DESC LIMIT 250""")]

    def order(self, symbol, interval, candle, event, now, contract, config=None, *, execution=None, watermark=None):
        action = event["state"]
        if action == "CONFIRMED":
            return
        signal = event["signal"]
        stamp = execution.quote.time if execution else candle["start"] + candle["interval"]
        legacy_identifier = f"{symbol}:{interval}:{event['time']}:{action}"
        namespace = self.portfolio if self.generation == "legacy" else f"{self.portfolio}:{self.generation}"
        identifier = f"{namespace}:{legacy_identifier}"
        direction = signal["side"]
        rules = self.risk
        slippage = adverse_fraction(rules.slippage_bps, rules.spread_bps)
        fee = rules.fee_bps / 10_000
        with self.db:
            if self.db.execute(f"SELECT 1 FROM {self.order_table} WHERE id IN (?,?)",
                               (identifier, legacy_identifier)).fetchone():
                return
            current = self.position(symbol)
            pnl = 0.
            if action in ("LONG", "SHORT"):
                positions = self.positions()
                if not 0 <= now - stamp <= rules.max_delay_ms:
                    return
                if current:
                    return "Position already open for this symbol"
                if len(positions) >= rules.max_positions:
                    return "Maximum open positions reached"
                if not 1 <= rules.leverage <= rules.max_leverage:
                    return "Leverage exceeds the paper limit"
                realized = self.realized(day=stamp // DAY)
                if rules.loss_streak_limit and self.loss_cooldown(stamp, rules):
                    return "Loss cooldown active"
                if realized <= -rules.daily_loss:
                    return "Daily loss limit reached"
                trades_today = self.db.execute(
                    f"""SELECT COUNT(*) FROM {self.order_table} WHERE day=?
                        AND {ACTIVE_SCANNER_ORDER} AND json_extract(payload,'$.state') IN ('LONG','SHORT')""", (stamp // DAY,)).fetchone()[0]
                if trades_today >= rules.max_trades_per_day:
                    return "Daily trade limit reached"
                exposure = sum(p["fill_price"] * p["quantity"] for p in positions)
                balance = rules.starting_balance + self.realized()
                if rules.max_drawdown < 1:
                    peak = self.db.execute(f"""SELECT MAX(equity) FROM (
                        SELECT SUM(pnl) OVER (ORDER BY rowid) AS equity FROM {self.order_table} WHERE {ACTIVE_SCANNER_ORDER})""").fetchone()[0]
                    peak = rules.starting_balance + max(0, peak or 0)
                    if balance <= peak * (1 - rules.max_drawdown):
                        return "Paper drawdown limit reached"
                fill = execution.price if execution else execution_price(event["price"], direction, slippage)
                stop_fill = execution_price(signal["stop"], -direction, slippage) if execution else signal["stop"]
                per_unit_risk = direction * (fill - stop_fill) + fee * (fill + stop_fill)
                if per_unit_risk <= 0 or (fill - signal["stop"]) * direction <= 0:
                    return "Stop is invalid after modeled costs"
                trade_budget = min(rules.cash_risk, rules.daily_loss + realized)
                available_notional = min(min(balance, rules.max_margin) * rules.leverage,
                                         rules.max_exposure) - exposure
                quantity = min(trade_budget / per_unit_risk, available_notional / fill)
                if execution:
                    quantity = min(quantity, execution.max_quantity)
                precision = int(contract["quantityPrecision"])
                quantity = float(Decimal(str(quantity)).quantize(
                    Decimal(1).scaleb(-precision), rounding=ROUND_DOWN))
                minimum_coin = float(contract.get("minSizeCoin", contract.get("tradeMinQuantity")))
                minimum_usdt = float(contract.get("minSizeUsd", contract.get("tradeMinUSDT")))
                if quantity <= 0 or quantity < minimum_coin or quantity * fill < minimum_usdt:
                    minimum_notional = max(minimum_usdt, minimum_coin * fill)
                    if available_notional < minimum_notional:
                        return (f"Only {max(0., available_notional):.4f} USDT of paper exposure is available. "
                                f"This contract requires at least {minimum_notional:.4f} USDT.")
                    return (f"Risk sizing and quantity precision allow {max(0., quantity * fill):.4f} USDT. "
                            f"This contract requires at least {minimum_notional:.4f} USDT.")
                payload = dict(id=identifier, symbol=symbol, interval=interval, state=action,
                               signal_time=signal["time"], time=stamp, side=direction,
                               signal_price=signal["price"], fill_price=fill, stop=signal["stop"],
                               targets=signal["targets"], quantity=quantity,
                               portfolio_id=self.portfolio, entry_id=identifier, leverage=rules.leverage,
                               exit_target=config.exit_target if config else 2,
                               follow_through=config.follow_through if config else True,
                               adverse=slippage, fee_rate=fee, partial_fraction=rules.partial_fraction,
                               trailing_pct=rules.trailing_pct, break_even_r=rules.break_even_r,
                               initial_stop=signal["stop"],
                               watermark=stamp if watermark is None else watermark,
                               **({**execution.audit(), "entry_bar": watermark} if execution else {}),
                               active_risk=quantity * per_unit_risk, pnl=0.)
                self.db.execute(f"INSERT INTO {self.position_table} VALUES (?,?,?)",
                                (symbol, interval, json.dumps(payload)))
            else:
                if not current or current["interval"] != interval or current["signal_time"] != signal["time"]:
                    return
                fill = execution_price(event["price"], -direction, current.get("adverse", .0002))
                fee = current.get("fee_rate", .0005)
                entry, quantity = current["fill_price"], current["quantity"]
                if action == "PARTIAL EXIT":
                    quantity *= current["partial_fraction"]
                pnl = quantity * ((fill - entry) * direction - fee * (entry + fill))
                payload = {**current, "id": identifier, "state": action, "time": stamp,
                           "exit_fill": fill, "pnl": pnl, "quantity": quantity}
                if action == "PARTIAL EXIT":
                    remainder = current["quantity"] - quantity
                    current.update(quantity=remainder, partial=True, watermark=stamp,
                                   active_risk=current["active_risk"] * remainder / current["quantity"])
                    self.save_position(symbol, current)
                else:
                    self.db.execute(f"DELETE FROM {self.position_table} WHERE symbol=?", (symbol,))
            self.db.execute(f"INSERT INTO {self.order_table} VALUES (?,?,?,?)",
                            (identifier, stamp // DAY, pnl, json.dumps(payload)))

    def process_candle(self, symbol, interval, candle, event, now, contract, config, *, allow_entry,
                       quote=None, quote_now=None, historical=False, atr=None):
        """Apply fills at a causal execution time, then settle positions in candle order."""
        policy = self.risk.entry_policy
        if policy == "LEGACY":
            self.settle(symbol, interval, candle, now)
            if event and (event["state"] == "REVERSAL" or
                          (allow_entry and contract and event["state"] in ("LONG", "SHORT"))):
                return self.order(symbol, interval, candle, event, now, contract, config)
            return None

        close = candle["start"] + candle["interval"]
        row = self.db.execute("SELECT interval,payload FROM paper_entry_pending WHERE symbol=?", (symbol,)).fetchone()
        intent = json.loads(row[1]) if row else None
        if intent and (intent["generation"] != self.generation or intent.get("policy") != policy
                       or (row[0] != interval and now - intent["confirmed"] > self.risk.max_delay_ms)):
            with self.db:
                self.db.execute("DELETE FROM paper_entry_pending WHERE symbol=?", (symbol,))
            row = intent = None
        pending = intent if row and row[0] == interval else None
        market_time = quote_now if quote_now is not None else now

        def attempt(intent, snapshot, observed, cursor):
            original = intent["event"]
            setup = original["signal"]
            result, reason = decide_entry(policy, snapshot, now=observed, confirmed=intent["confirmed"],
                side=setup["side"], intended=original["price"], stop=setup["stop"],
                target=setup["targets"][config.exit_target - 1], slippage_bps=self.risk.slippage_bps,
                fee_bps=self.risk.fee_bps, exit_adverse=adverse_fraction(self.risk.slippage_bps, self.risk.spread_bps),
                atr=intent["atr"], protection=self.risk.entry_protection(), waiting=intent.get("waiting", False))
            if result:
                return self.order(symbol, interval, candle, original, observed, contract, config,
                                  execution=result, watermark=cursor), False
            return reason, may_wait(policy, reason)

        def save_pending(intent):
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO paper_entry_pending VALUES (?,?,?)",
                                (symbol, interval, json.dumps(intent)))

        if not historical:
            self.settle(symbol, interval, candle, now)
        reason = None
        invalidated = bool(pending and event and event["state"] in
                           ("REVERSAL", "STOP LOSS", "TARGET HIT", "EARLY EXIT") and
                           event["signal"]["time"] == pending["event"]["signal"]["time"])
        if invalidated and not historical:
            with self.db:
                self.db.execute("DELETE FROM paper_entry_pending WHERE symbol=?", (symbol,))
            pending = None
            reason = "Signal invalidated by strategy exit"
        if pending and historical and candle["start"] != pending.get("next_open", pending["confirmed"]):
            with self.db:
                self.db.execute("DELETE FROM paper_entry_pending WHERE symbol=?", (symbol,))
            pending = None
            reason = "Signal expired across missing market data"
        if pending and (historical or allow_entry):
            snapshot = Quote.historical(candle["open"], candle["start"], self.risk.spread_bps) if historical else quote
            if contract and not self.position(symbol):
                reason, waiting = attempt(pending, snapshot, candle["start"] if historical else market_time,
                                          candle["start"] if historical else close)
            else:
                reason, waiting = "Entry unavailable during pending reconciliation", False
            if waiting:
                save_pending(dict(pending, waiting=True, next_open=close))
            if not waiting:
                with self.db:
                    self.db.execute("DELETE FROM paper_entry_pending WHERE symbol=?", (symbol,))
                pending = None
        if historical:
            self.settle(symbol, interval, candle, now)
        if invalidated and pending:
            with self.db:
                self.db.execute("DELETE FROM paper_entry_pending WHERE symbol=?", (symbol,))
            pending = None
            reason = "Signal invalidated by strategy exit"
        if event and event["state"] == "REVERSAL":
            self.order(symbol, interval, candle, event, now, contract, config)
        if not allow_entry or not event or event["state"] not in ("LONG", "SHORT"):
            return reason
        if not contract:
            return "Contract sizing metadata unavailable"
        if self.position(symbol):
            return "Position already open for this symbol"
        if row and row[0] != interval:
            return "Another timeframe has a pending signal for this symbol"
        if pending:
            return reason or "A valid retest is already pending"
        if not 0 <= now - close <= self.risk.max_delay_ms:
            return "Signal expired"
        intent = dict(event=event, confirmed=close, atr=atr, generation=self.generation, policy=policy)
        if not historical:
            reason, waiting = attempt(intent, quote, market_time, close)
            if not waiting:
                return reason
            intent["waiting"] = True
        save_pending(intent)
        return reason

    def loss_cooldown(self, stamp, rules):
        rows = self.db.execute(f"""SELECT payload FROM {self.order_table}
            WHERE json_extract(payload,'$.exit_fill') IS NOT NULL
            AND json_extract(payload,'$.state')!='PARTIAL EXIT'
            AND {ACTIVE_SCANNER_ORDER}
            ORDER BY rowid DESC LIMIT ?""", (rules.loss_streak_limit,)).fetchall()
        if len(rows) != rules.loss_streak_limit:
            return False
        trades = [json.loads(row[0]) for row in rows]
        if stamp - trades[0]["time"] >= rules.loss_cooldown_minutes * 60_000:
            return False
        for trade in trades:
            partial = 0
            if trade.get("entry_id"):
                partial = self.db.execute(f"""SELECT COALESCE(SUM(pnl),0) FROM {self.order_table}
                    WHERE {ACTIVE_SCANNER_ORDER} AND json_extract(payload,'$.entry_id')=?
                    AND json_extract(payload,'$.state')='PARTIAL EXIT'""",
                    (trade["entry_id"],)).fetchone()[0]
            if trade["pnl"] + partial >= 0:
                return False
        return True

    def position(self, symbol):
        row = self.db.execute(f"SELECT payload FROM {self.position_table} WHERE symbol=?", (symbol,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_position(self, symbol, position):
        self.db.execute(f"UPDATE {self.position_table} SET payload=? WHERE symbol=?",
                        (json.dumps(position), symbol))

    def settle(self, symbol, interval, candle, now):
        if candle["start"] + candle["interval"] > now:
            return
        position = self.position(symbol)
        if not position or position["interval"] != interval or candle["start"] < position.get("watermark", position["time"]):
            return
        if candle["start"] > position.get("watermark", position["time"]):
            raise ValueError(f"Paper position {symbol} requires missing candle recovery")
        side = position["side"]
        stop = position["stop"]
        target = position["targets"][position.get("exit_target", 2) - 1]
        close = candle["close"]
        if candle["low"] <= stop if side == 1 else candle["high"] >= stop:
            gap_open = candle.get("open", stop)
            state, price = "STOP LOSS", min(stop, gap_open) if side == 1 else max(stop, gap_open)
        elif (not position.get("partial") and candle["start"] >= position["time"]
              and (candle["high"] >= target if side == 1 else candle["low"] <= target)):
            state = "PARTIAL EXIT" if position.get("partial_fraction") else "TARGET HIT"
            price = target
        elif (position.get("follow_through", True) and candle["start"] == position.get("entry_bar", position["time"])
              and side * (close - position["signal_price"]) <= 0):
            state, price = "EARLY EXIT", close
        else:
            position["watermark"] = candle["start"] + candle["interval"]
            trail = None
            trigger = position.get("break_even_r",0)
            initial_risk = abs(position["fill_price"] - position.get("initial_stop", stop))
            if (trigger and initial_risk > 0
                    and side * (close - position["fill_price"]) >= trigger * initial_risk
                    and side * (position["fill_price"] - stop) > 0):
                position["stop"] = trail = position["fill_price"]
                position["active_risk"] = 0
            if position.get("partial") and position.get("trailing_pct"):
                candidate = close * (1 - side * position["trailing_pct"] / 100)
                if side * (candidate - position["stop"]) > 0:
                    position["stop"] = trail = candidate
                    position["active_risk"] = max(0., side * (position["fill_price"] - trail)) * position["quantity"]
            with self.db:
                self.save_position(symbol, position)
                if trail is not None:
                    stamp = position["watermark"]
                    identifier = f"{self.portfolio}:{self.generation}:{symbol}:{interval}:{candle['start']}:TRAIL STOP"
                    event = {**position, "id": identifier, "state": "TRAIL STOP", "time": stamp}
                    self.db.execute(f"INSERT OR IGNORE INTO {self.order_table} VALUES (?,?,?,?)",
                                    (identifier, stamp // DAY, 0., json.dumps(event)))
            return
        event = dict(state=state, price=price, time=candle["start"],
                     signal=dict(side=side, time=position["signal_time"]))
        self.order(symbol, interval, candle, event, now, None)

    def realized(self, *, day=None, since=None):
        query = f"SELECT COALESCE(SUM(pnl),0) FROM {self.order_table} WHERE {ACTIVE_SCANNER_ORDER}"
        if day is not None:
            return self.db.execute(query + " AND day=?", (day,)).fetchone()[0]
        if since is not None:
            return self.db.execute(query + " AND day>=? AND json_extract(payload,'$.time')>=?",
                                   (since // DAY, since)).fetchone()[0]
        return self.db.execute(query).fetchone()[0]

    def performance(self):
        last = self.db.execute(f"SELECT MAX(rowid) FROM {self.order_table}").fetchone()[0]
        key = last, self.risk.starting_balance
        if self.metrics_cache is None or self.metrics_cache[0] != key:
            rows = self.db.execute(f"SELECT payload FROM {self.order_table} WHERE {ACTIVE_SCANNER_ORDER} ORDER BY rowid")
            self.metrics_cache = key, performance((json.loads(row[0]) for row in rows), key[1])
        return self.metrics_cache[1]

    def account(self, marks, *, include_orders=True):
        positions = self.positions()
        realized = self.realized()
        unrealized = 0.
        for position in positions:
            entry = position["fill_price"]
            side = position["side"]
            mark = marks.get((position["symbol"], position["interval"]), entry)
            exit_fill = execution_price(mark, -side, position.get("adverse", .0002))
            unrealized += position["quantity"] * ((exit_fill - entry) * side
                          - position.get("fee_rate", .0005) * (exit_fill + entry))
        return dict(positions=positions, orders=self.orders() if include_orders else [], balance=self.risk.starting_balance + realized,
                    realized=realized, unrealized=unrealized,
                    exposure=sum(p["quantity"] * p["fill_price"] for p in positions),
                    active_risk=sum(p["active_risk"] for p in positions))


def estimated_gold_liquidation_price(position, balance):
    if position.get("liquidation_model") != "gold_lv1":
        return None
    costs = position["costs"]
    quantity = position["quantity"]
    entry = position["fill"]
    side = position["side"]
    collateral = balance
    if costs["margin_mode"] == "isolated":
        collateral = entry * quantity / costs["leverage"] + position.get("isolated_funding_pnl", 0.)
    maintenance_and_fee = GOLD_LV1_MAINTENANCE_RATE + costs["fee_bps"] / 10_000
    threshold = (side * entry - collateral / quantity) / (side - maintenance_and_fee)
    return threshold if threshold > 0 else None


class GoldPaper:
    """Gold's isolated virtual account, shared by the scanner and chronological replay."""

    def __init__(self, db, portfolio=GOLD_ASIAN):
        self.db = db
        self.state_table, self.event_table, self.candle_table = {
            GOLD_ASIAN: ("gold_state", "gold_event", "gold_candle"),
            GOLD_UNIFIED: ("unified_gold_state", "unified_gold_event", "unified_gold_candle"),
            GOLD_NY: ("ny_gold_state", "ny_gold_event", "ny_gold_candle"),
        }[portfolio]
        self.metrics_cache = None

    def load(self):
        row = self.db.execute(f"SELECT payload FROM {self.state_table} WHERE id=1").fetchone()
        return json.loads(row[0]) if row else {}

    def commit(self, state, events=(), *, candle=None):
        with self.db:
            for event in events:
                self.db.execute(f"INSERT INTO {self.event_table} VALUES (?,?,?,?)",
                                (event["id"], event["session"], event["time"], json.dumps(event)))
            if candle:
                symbol = state["market_symbol"]
                self.db.execute(f"INSERT OR REPLACE INTO {self.candle_table} VALUES (?,?,?)",
                                (symbol, candle.start, json.dumps(asdict(candle))))
                self.db.execute(f"DELETE FROM {self.candle_table} WHERE symbol=? AND start < ?",
                                (symbol, candle.end - 600 * candle.interval))
            self.db.execute(f"INSERT OR REPLACE INTO {self.state_table} VALUES (1,?)", (json.dumps(state),))

    def performance(self, starting_balance):
        last = self.db.execute(f"SELECT MAX(rowid) FROM {self.event_table}").fetchone()[0]
        key = last, starting_balance
        if self.metrics_cache is None or self.metrics_cache[0] != key:
            rows = self.db.execute(f"SELECT payload FROM {self.event_table} ORDER BY rowid")
            self.metrics_cache = key, performance((json.loads(row[0]) for row in rows), starting_balance, gold=True)
        return self.metrics_cache[1]

    def candles(self, symbol):
        return [json.loads(row[0]) for row in self.db.execute(
            f"SELECT payload FROM {self.candle_table} WHERE symbol=? ORDER BY start", (symbol,))]

    def events(self, limit=200):
        return [json.loads(row[0]) for row in self.db.execute(
            f"SELECT payload FROM {self.event_table} ORDER BY stamp DESC, rowid DESC LIMIT ?", (limit,))]

    def performance_events(self):
        return [json.loads(row[0]) for row in self.db.execute(
            f"SELECT payload FROM {self.event_table} WHERE json_extract(payload,'$.kind') IN "
            "('Candidate','Confirmed','Entry skipped','Entry expired','Expired','Entry','Funding','Partial',"
            "'Stop','Target','Early exit','Manual close','Liquidation') ORDER BY stamp,rowid")]

    def history_page(self, *, start, end, before, limit, filters):
        clauses, params = ["stamp>=?", "stamp<?", "rowid<=?"], [start, end, before]
        expressions = {
            "session_name": "COALESCE(json_extract(payload,'$.session_name'),json_extract(payload,'$.window.name'),"
                            "substr(json_extract(payload,'$.session_id'),1,instr(json_extract(payload,'$.session_id'),':')-1))",
            "family": "json_extract(payload,'$.family')",
            "side": "json_extract(payload,'$.side')",
            "kind": "json_extract(payload,'$.kind')",
            "policy": "json_extract(payload,'$.execution_policy')",
        }
        for key, value in filters.items():
            if value is not None:
                clauses.append(f"{expressions[key]}=?")
                params.append(value)
        rows = self.db.execute(f"SELECT rowid,payload FROM {self.event_table} "
                               f"WHERE {' AND '.join(clauses)} ORDER BY rowid DESC LIMIT ?",
                               (*params, limit+1)).fetchall()
        result = [json.loads(raw) for _, raw in rows[:limit]]
        for event in result:
            session_id = event.get("session_id")
            if not session_id or not event.get("family"):
                continue
            profile = self.db.execute(f"""SELECT payload FROM {self.event_table}
                WHERE stamp<=? AND json_extract(payload,'$.session_id')=?
                AND json_extract(payload,'$.kind') IN ('Profile frozen','Profile invalidated')
                ORDER BY stamp DESC, rowid DESC LIMIT 1""", (event["time"], session_id)).fetchone()
            if profile:
                row = json.loads(profile[0])
                if row["kind"] == "Profile frozen":
                    event.setdefault("levels", {key: row[key] for key in ("vah", "val", "poc")})
                    event["profile_available_at"] = row["time"]
        return dict(events=result, next_before=rows[limit-1][0]-1 if len(rows)>limit else None)

    def history_detail(self, identifier):
        stored = self.db.execute(f"SELECT payload FROM {self.event_table} WHERE id=?", (identifier,)).fetchone()
        if not stored:
            return None
        event = json.loads(stored[0])
        clauses, params = ["id=?"], [identifier]
        signal = event.get("signal_id")
        if signal:
            clauses.append("json_extract(payload,'$.signal_id')=?")
            params.append(signal)
        entry = event.get("entry_id") or (identifier if event["kind"] == "Entry" else None)
        if not entry and signal:
            linked = self.db.execute(f"""SELECT id FROM {self.event_table}
                WHERE json_extract(payload,'$.signal_id')=? AND json_extract(payload,'$.kind')='Entry' LIMIT 1""",
                (signal,)).fetchone()
            entry = linked[0] if linked else None
        if entry:
            clauses.extend(("id=?", "json_extract(payload,'$.entry_id')=?"))
            params.extend((entry, entry))
        return [json.loads(row[0]) for row in self.db.execute(
            f"SELECT payload FROM {self.event_table} WHERE {' OR '.join(clauses)} ORDER BY stamp,rowid", params)]

    @staticmethod
    def fill(price, side, config):
        return execution_price(price, side, adverse_fraction(config["slippage_bps"], config["spread_bps"]))

    @classmethod
    def step(cls, state, candle, bounds, config, *, eligible=True, funding=(), reference=None, audit_profile=False, contract=None, quote=None, quote_now=None, historical=False):
        if (candle.interval != config.candle_interval or candle.start % config.candle_interval
                or candle.end <= state.get("cursor", 0)):
            return []
        day = config.local(candle.start).date().isoformat()
        session_start = bounds[0] if bounds else None
        new_session = state.get("session") != day or state.get("session_start") != session_start
        unified = config.strategy_id == GOLD_UNIFIED
        taker_bps = (contract or {}).get("taker_fee_bps")
        if unified and taker_bps is not None and taker_bps > config.fee_bps:
            config = config.model_copy(update={"fee_bps": taker_bps})
        position = state.get("position")
        contiguous = state.get("cursor") == candle.start
        if position and not contiguous:
            raise ValueError("Open Gold position requires missing minute recovery")
        if new_session:
            if unified:
                state["day_open_equity"] = max(0, state.get("start_balance", config.starting_balance)
                                               + state.get("realized", 0))
            state.pop("daily_locked", None)
            state.update(session=day, session_start=session_start, bars=[], ranges=[],
                         levels=reference if config.uses_previous_profile else None, extreme=None,
                         closes=0, breakout_side=0, trades=0, daily=0., gap=False, previous_close=None, morning_side=None)
        elif not contiguous:
            state.update(gap=state["gap"] or (bounds is not None and candle.start > session_start), ranges=[],
                         previous_close=None, extreme=None, closes=0)
        state.update(cursor=candle.end, mark=candle.close)
        state.setdefault("realized", 0.)
        state.setdefault("start_balance", config.starting_balance)
        events = []

        def record(kind, *, at=None, **fields):
            generation = state.get("generation")
            if unified:
                origin = state.get("position")
                if origin and fields.get("entry_id") == origin.get("entry_id"):
                    for key in ("session_id","session_name","session_local_date","configuration_revision","preset_id","preset_revision"):
                        if key in origin:
                            fields.setdefault(key,origin[key])
            namespace = f"{config.strategy_id}:{generation}" if generation and generation != "legacy" else config.strategy_id
            event = dict(id=f"{namespace}:{day}:{candle.start}:{len(events)}",
                         session=day, time=candle.end if at is None else at, kind=kind, **fields)
            events.append(event)
            state["realized"] += event.get("pnl", 0)
            state["daily"] += event.get("pnl", 0)
            if unified and state["daily"] <= -state["day_open_equity"] * config.daily_loss_fraction:
                state["daily_locked"] = True
            state["peak_realized"] = max(state.get("peak_realized", 0), state["realized"])
            for cost in ("fee", "slippage", "spread"):
                if cost in event:
                    state[cost] = state.get(cost, 0) + event[cost]
            if historical and kind in ("Entry", "Entry skipped") and event["time"] < candle.end:
                event["observed_at"] = candle.end
            if unified and kind in ("Entry", "Stop", "Target", "Partial", "Early exit"):
                event["wallet_balance"] = state["start_balance"] + state["realized"]
            if kind == "Funding":
                state["funding_pnl"] = state.get("funding_pnl", 0) + event["pnl"]

        previously_locked = state.get("daily_locked", False)
        if audit_profile and new_session:
            record("Session start")
        if audit_profile and new_session and bounds and config.uses_previous_profile and reference is not None:
            record("Profile frozen", **{key: state["levels"][key] for key in ("vah", "val", "poc")})
        if new_session and bounds and config.uses_previous_profile and reference is None:
            record("Profile unavailable", reason="Previous configured session is missing completed candles")

        def entry_link(signal):
            return {key: signal[key] for key in ("session_id", "session_name", "session_local_date", "family", "signal_id", "side", "configuration_revision", "preset_id", "preset_revision")
                    if key in signal}

        def strategy_for(signal):
            return config.session_configurations.get(signal.get("session_name"), config) if unified else config

        def filters_for(strategy):
            return dict(enforce_min_net_rr=strategy.enforce_min_net_rr if unified else True,
                        require_positive_net_reward=strategy.require_positive_net_reward if unified else True)

        def session_limit(strategy, signal):
            if not unified:
                return False
            if config.enforce_session_risk_limit and state["trades"] >= config.max_trades:
                return True
            if strategy is not config and strategy.enforce_session_risk_limit:
                book = state.get("gold_sessions", {}).get(signal.get("session_id"), {})
                return book.get("entries",0) >= strategy.max_trades
            return False

        def annotate_filter_warnings(cost, strategy, signal):
            filters = filters_for(strategy)
            enforce_session_limit = config.enforce_session_risk_limit or strategy.enforce_session_risk_limit
            book = state.get("gold_sessions", {}).get(signal.get("session_id"), {})
            would_exceed = (state["trades"] >= config.max_trades if strategy is config else
                            book.get("entries",0) >= strategy.max_trades or
                            (config.enforce_session_risk_limit and state["trades"] >= config.max_trades))
            checks = (
                ("Minimum net R:R", cost.get("net_rr") is not None and cost["net_rr"] < strategy.min_reward_risk,
                 filters["enforce_min_net_rr"]),
                ("Positive net reward", cost.get("net_reward", 1) <= 0,
                 filters["require_positive_net_reward"]),
                ("Session trade count limit", would_exceed, enforce_session_limit),
            )
            cost["entry_filter_warnings"] = [label for label, fails, _ in checks if fails]
            cost["bypassed_entry_filters"] = [label for label, fails, enabled in checks if fails and not enabled]

        def signal_diagnostics(signal, intended):
            strategy = strategy_for(signal)
            costs = config.model_dump(mode="json")
            estimate = entry_economics(side=signal["side"], intended=intended,
                fill=cls.fill(intended, signal["side"], costs), stop=signal["stop"], target=signal["target"],
                fee_rate=config.fee_bps / 10_000, slip_bps=config.slippage_bps, spread_bps=config.spread_bps,
                min_net_rr=strategy.min_reward_risk)
            estimate.update(filters_for(strategy))
            estimate["estimated_from_signal_close"] = True
            estimate["reference_entry_estimate"] = estimate.pop("evaluated_entry")
            return estimate

        def update_confirmation(signal, diagnostics):
            if unified and signal.get("signal_id"):
                for item in reversed(events):
                    if item["kind"] == "Confirmed" and item.get("signal_id") == signal["signal_id"]:
                        item["diagnostics"] = diagnostics
                        break

        def execute(signal, eligible, execution=None, market_diagnostics=None):
            strategy = strategy_for(signal)
            filters = filters_for(strategy)
            entry_time = execution.quote.time if execution else candle.end
            equity = state["start_balance"] + state["realized"]
            remaining_loss = state.get("day_open_equity", state["start_balance"]) * config.daily_loss_fraction + state["daily"]
            side, stop, target = signal["side"], signal["stop"], signal["target"]
            costs = config.model_dump(mode="json")
            if unified:
                for key in ("atr_period","partial_fraction","trailing_atr","break_even_r"):
                    costs[key] = getattr(strategy, key)
            fill = execution.price if execution else cls.fill(candle.close, side, costs)
            fee_rate = config.fee_bps / 10_000
            economics = entry_economics(
                side=side, intended=execution.intended if execution else candle.close, fill=fill,
                stop=stop, target=target, fee_rate=fee_rate, slip_bps=config.slippage_bps,
                spread_bps=config.spread_bps, min_net_rr=strategy.min_reward_risk,
                quote=execution.quote if execution else None, kind=execution.kind if execution else "LEGACY")
            if market_diagnostics is not None:
                economics.update(market_diagnostics)
            economics.update(filters)
            if unified:
                annotate_filter_warnings(economics, strategy, signal)
            update_confirmation(signal, economics)
            risk, reward = economics["net_risk"], economics["net_reward"]
            signal_link = entry_link(signal) if unified or state.get("visual") else {}
            if unified:
                signal_link["execution_policy"] = "MARKET"

            def skip(reason, detail=None, *, code="RISK_LIMIT_EXCEEDED"):
                diagnostics = dict(reason_code=code, diagnostics=economics) if unified else {}
                record("Entry skipped", reason=reason, detail=detail, price=economics["signal_price"],
                       stop=stop, target=target, net_reward_per_unit=reward,
                       net_risk_per_unit=risk, **signal_link, **diagnostics)

            rejection = economics_rejection(economics, **filters)
            if getattr(config, "observation_only", False):
                skip("Observation mode", code="OBSERVATION_MODE")
            elif not eligible:
                skip("Historical or stale confirmation", code="STALE_SIGNAL")
            elif entry_time < state.get("cooldown_until", 0):
                skip("Loss cooldown active")
            elif equity <= (state["start_balance"] + state.get("peak_realized", 0)) * (1 - config.max_drawdown):
                skip("Paper drawdown limit reached")
            elif unified and any(start <= entry_time < end for start, end in config.news_blackouts):
                skip("Economic news blackout")
            elif unified and state.get("daily_locked"):
                skip("Daily loss lockout")
            elif unified and remaining_loss <= 0:
                skip("Account daily loss budget exhausted")
            elif unified and equity <= 0:
                skip("No paper equity available", code="INSUFFICIENT_MARGIN")
            elif (session_limit(strategy, signal) or (not unified and
                  (state["trades"] >= config.max_trades or min(equity, remaining_loss) <= 0))):
                skip("Session risk limit")
            elif rejection:
                code, reason = rejection
                skip(reason, code=code)
            else:
                margin_budget = equity * getattr(config, "margin_fraction", 1)
                if unified:
                    margin_budget = paper_margin_budget(config, equity)
                margin_quantity = margin_budget * config.leverage / fill
                if unified:
                    # Reserve position margin and pay the opening fee from the same wallet.
                    margin_quantity = min(margin_quantity, equity / (fill * (1 / config.leverage + fee_rate)))
                quantity = min(equity * config.risk_fraction / risk, remaining_loss / risk, margin_quantity)
                if execution:
                    quantity = min(quantity, execution.max_quantity)
                if unified:
                    if config.leverage > 3:
                        quantity = min(quantity, GOLD_LV1_NOTIONAL / max(fill, stop, target))
                    quantity = paper_quantity(quantity, fill, contract)
                    if not quantity:
                        if contract and not paper_quantity(margin_quantity, fill, contract):
                            skip("Available paper margin cannot meet the exchange order minimum", code="INSUFFICIENT_MARGIN")
                        else:
                            skip("BingX paper order minimum or sizing terms unavailable", code="INVALID_POSITION_SIZE")
                        return
                fee = fill * quantity * fee_rate
                record("Entry", at=entry_time, fill=fill, price=execution.intended if execution else candle.close,
                       side=side, quantity=quantity, **(execution.audit() if execution else {}),
                       **(dict(diagnostics=economics, execution_policy=signal_link["execution_policy"]) if unified else {}),
                       **{key: signal[key] for key in ("session_id", "session_name", "session_local_date", "family", "signal_id", "levels", "configuration_revision", "preset_id", "preset_revision") if key in signal},
                       **(dict(leverage=config.leverage, notional=quantity*fill,
                               margin=quantity*fill/config.leverage, margin_mode=config.margin_mode) if unified else {}),
                       stop=stop, target=target, initial_risk=quantity*risk, fee=fee, pnl=-fee,
                       slippage=quantity * (abs(fill-(execution.quote.ask if side == 1 else execution.quote.bid))
                                            if execution and execution.kind == "MARKET" else
                                            0 if execution else candle.close * config.slippage_bps / 10_000),
                       spread=quantity * ((execution.quote.ask-execution.quote.bid)/2
                                          if execution and execution.kind == "MARKET" else
                                          0 if execution else candle.close * config.spread_bps / 20_000))
                state["position"] = dict(**signal, fill=fill, quantity=quantity, costs=costs,
                                         partial=False, initial_stop=stop, trade_pnl=-fee, opened_at=entry_time, entry_id=events[-1]["id"])
                if unified:
                    entry_event = events[-1]
                    state["position"]["trade_execution_cost"] = sum(entry_event[key] for key in ("fee","spread","slippage"))
                    state["position"]["isolated_funding_pnl"] = 0.
                    state["position"]["entry_diagnostics"] = economics
                    if config.leverage > 3:
                        state["position"]["liquidation_model"] = "gold_lv1"
                state["trades"] += 1
                if unified:
                    session = state.get("gold_sessions", {}).get(signal.get("session_id"))
                    if session is not None:
                        session["entries"] = session.get("entries",0)+1

        def attempt(signal, executable, now, intended, confirmed):
            strategy = strategy_for(signal)
            filters = filters_for(strategy)
            protection = EntryProtection(
                max_deviation_bps=None, max_atr_deviation=0,
                max_spread_bps=config.max_entry_spread_bps, max_slippage_bps=config.max_entry_slippage_bps,
                min_net_rr=strategy.min_reward_risk, max_age_ms=30_000, quote_age_ms=config.quote_age_ms,
                **filters)
            diagnostics = signal_diagnostics(signal, intended)
            market_session = next((window for window in config.active_market_sessions(now)
                                   if window["id"] == signal.get("session_id")), None)
            if market_session and not config.session_execution_enabled(market_session["name"]):
                record("Monitoring only", reason_code="SESSION_EXECUTION_DISABLED", price=intended,
                       reason="Session excluded by the effective execution filter",
                       execution_eligible=False, diagnostics=diagnostics, **entry_link(signal))
                return
            window_open = market_session is not None
            if not window_open:
                record("Entry expired", reason_code="STALE_SIGNAL", price=intended, reason="Session ended",
                       diagnostics=diagnostics, execution_policy="MARKET", **entry_link(signal))
                return
            def market_target(fill, mid):
                side, stop, original = signal["side"], signal["stop"], signal["target"]
                initial_risk = side * (intended - stop)
                # Reprice only a previously valid setup, within one original R past its target.
                if initial_risk <= 0 or side * (original - intended) <= 0:
                    diagnostics["target_adjustment_block"] = "The original setup had invalid stop or target geometry."
                    return None
                if side * (fill - original) > initial_risk:
                    diagnostics["target_adjustment_block"] = "The quote moved more than one original risk distance beyond the target."
                    return None
                target = fill + side * strategy.target_r * side * (fill - stop)
                if signal.get("family") == "reversal":
                    levels = signal.get("levels") or {}
                    edge = levels.get("vah" if side == 1 else "val")
                    if edge is None:
                        diagnostics["target_adjustment_block"] = "The originating session value-area edge is unavailable."
                        return None
                    target = min(target, edge) if side == 1 else max(target, edge)
                    reason = "Original POC crossed at the quote; Target R fallback bounded by the session value area"
                else:
                    reason = "Original breakout target crossed at the quote; Target R recalculated from the market fill"
                if target > 0 and min(side * (target - fill), side * (target - mid)) > 0:
                    return target, reason
                diagnostics["target_adjustment_block"] = "No directional target remains within the permitted setup range."
                return None

            result, reason = decide_entry("MARKET", executable, now=now, confirmed=confirmed,
                side=signal["side"], intended=intended, stop=signal["stop"], target=signal["target"],
                slippage_bps=config.slippage_bps, fee_bps=config.fee_bps,
                exit_adverse=adverse_fraction(config.slippage_bps, config.spread_bps),
                boundary=signal.get("boundary"), protection=protection,
                diagnostics=diagnostics, diagnostic_cost_bps=(config.slippage_bps, config.spread_bps),
                adjust_market_target=market_target)
            if "evaluated_entry" in diagnostics:
                annotate_filter_warnings(diagnostics, strategy, signal)
            update_confirmation(signal, diagnostics)
            if result:
                adjusted = diagnostics.get("adjusted_target")
                if adjusted is not None:
                    signal = {**signal, "target": adjusted}
                execute(signal, True, result, diagnostics)
                return
            code = execution_reason_code(reason)
            code = {"QUOTE_UNAVAILABLE": "MARKET_UNAVAILABLE", "INVALID_QUOTE": "MARKET_UNAVAILABLE",
                    "STALE_QUOTE": "STALE_MARKET_QUOTE"}.get(code, code)
            if "evaluated_entry" in diagnostics and code in ("NET_RR_BELOW_MINIMUM", "SIGNAL_INVALIDATED"):
                rejection = economics_rejection(diagnostics, **filters)
                if rejection and (code == "NET_RR_BELOW_MINIMUM" or rejection[0].startswith("INVALID_")):
                    code, reason = rejection
            record("Entry skipped", price=intended, stop=signal["stop"], target=diagnostics["target"],
                   reason=reason, reason_code=code, diagnostics=diagnostics,
                   detail=diagnostics.get("target_adjustment_block"),
                   execution_policy="MARKET", **entry_link(signal))

        if unified:
            # An older persisted limit intent must never become a new market order.
            state.pop("pending_entry", None)
        next_open = state.pop("replay_market_entry", None)
        if historical and next_open and not position:
            signal, intended, confirmed = next_open
            if contiguous and eligible and candle.start == confirmed:
                attempt(signal, Quote.historical(candle.open, candle.start, config.spread_bps),
                        candle.start, intended, confirmed)
                position = state.get("position")
            else:
                record("Entry expired", reason_code="MARKET_UNAVAILABLE", price=intended,
                       reason="The first executable minute after confirmation is missing or ineligible",
                       execution_policy="MARKET", **entry_link(signal))

        previous = state["previous_close"]
        true_range = candle.high - candle.low
        if previous is not None:
            true_range = max(true_range, abs(candle.high - previous), abs(candle.low - previous))
        atr_history = config.strategy_atr_history if unified else config.atr_period
        if position:
            atr_history = max(atr_history, position["costs"].get("atr_period", config.atr_period))
        state["ranges"] = (state["ranges"] + [true_range])[-atr_history:]
        state["previous_close"] = candle.close

        if position:
            side = position["side"]
            stop, target = position["stop"], position["target"]
            costs = position["costs"]
            for stamp, mark, rate in funding:
                if max(candle.start, position.get("opened_at", candle.start)) <= stamp < candle.end:
                    pnl = -side * position["quantity"] * mark * rate
                    position["trade_pnl"] += pnl
                    if unified and costs.get("margin_mode", "cross") == "isolated":
                        position["isolated_funding_pnl"] = position.get("isolated_funding_pnl", 0.) + pnl
                    record("Funding", pnl=pnl, price=mark, funding_rate=rate, funding_time=stamp,
                           side=side, quantity=position["quantity"], entry_id=position["entry_id"])
            hit_stop = candle.low <= stop if side == 1 else candle.high >= stop
            hit_target = candle.high >= target if side == 1 else candle.low <= target
            failed_breakout = (unified and position.get("family") == "breakout"
                               and candle.end % (5 * config.candle_interval) == 0
                               and side * (candle.close - position["boundary"]) <= 0)
            exit_order = None
            liquidation = estimated_gold_liquidation_price(position, state["start_balance"] + state["realized"])
            adverse = candle.low if side == 1 else candle.high
            if liquidation is not None and side * (adverse - liquidation) <= 0 and (
                not hit_stop or side * (stop - liquidation) <= 0 or side * (candle.open - liquidation) <= 0
            ):
                price = min(liquidation, candle.open) if side == 1 else max(liquidation, candle.open)
                exit_order = "Liquidation", price, 0
            elif hit_stop:
                price = min(stop, candle.open) if side == 1 else max(stop, candle.open)
                exit_order = "Stop", price, 0
            elif hit_target and not position["partial"] and position.get("opened_at", candle.start) <= candle.start:
                fraction = costs["partial_fraction"]
                exit_order = ("Partial" if fraction else "Target"), target, fraction
            elif failed_breakout:
                exit_order = "Early exit", candle.close, 0
            if exit_order:
                kind, price, fraction = exit_order
                quantity = position["quantity"] * (fraction or 1)
                fill = cls.fill(price, -side, costs)
                fee = fill * quantity * costs["fee_bps"] / 10_000
                pnl = side * quantity * (fill - position["fill"]) - fee
                position["trade_pnl"] += pnl
                if unified and "trade_execution_cost" in position:
                    position["trade_execution_cost"] = (position["trade_execution_cost"] + fee
                        + quantity * price * adverse_fraction(costs["slippage_bps"], costs["spread_bps"]))
                record(kind, fill=fill, price=price, side=side, quantity=quantity, pnl=pnl, fee=fee,
                       slippage=quantity * price * costs["slippage_bps"] / 10_000,
                       spread=quantity * price * costs["spread_bps"] / 20_000,
                       **{key: position[key] for key in ("session_id", "session_name", "session_local_date", "family", "signal_id", "execution_policy", "configuration_revision", "preset_id", "preset_revision") if key in position},
                       **(dict(protection=position.get("protection"), stop=stop, target=target, entry_fill=position["fill"],
                               gross_pnl=side * quantity * (fill - position["fill"]),
                               trade_execution_cost=position.get("trade_execution_cost"),
                               diagnostics=position.get("entry_diagnostics")) if unified else {}),
                       entry_id=position["entry_id"], trade_pnl=position["trade_pnl"])
                if fraction:
                    position["quantity"] -= quantity
                    if unified and "isolated_funding_pnl" in position:
                        position["isolated_funding_pnl"] *= 1 - fraction
                    position["partial"] = True
                else:
                    state["position"] = None
                    state["loss_streak"] = state.get("loss_streak", 0) + 1 if position["trade_pnl"] < 0 else 0
                    if config.loss_streak_limit and state["loss_streak"] >= config.loss_streak_limit:
                        state["cooldown_until"] = candle.end + config.loss_cooldown_minutes * 60_000
            if state.get("position") and costs.get("break_even_r", 0):
                initial_risk = abs(position["fill"] - position.get("initial_stop", stop))
                if (initial_risk > 0 and side * (candle.close - position["fill"]) >= initial_risk * costs["break_even_r"]
                        and side * (position["fill"] - position["stop"]) > 0):
                    protective = position["fill"]
                    if unified:
                        fee = costs["fee_bps"] / 10_000
                        adverse = adverse_fraction(costs["slippage_bps"], costs["spread_bps"])
                        protective *= (1 + side * fee) / ((1 - side * fee) * (1 - side * adverse))
                    if side * (candle.close - protective) > 0 and side * (protective - position["stop"]) > 0:
                        position["stop"] = protective
                        if unified:
                            position["protection"] = "Break-even"
                        record("Trail", stop=protective, entry_id=position["entry_id"], reason="Break-even")
            if state.get("position") and position["partial"] and costs["trailing_atr"] > 0 and len(state["ranges"]) >= costs.get("atr_period", config.atr_period):
                period = costs.get("atr_period", config.atr_period)
                atr = sum(state["ranges"][-period:]) / period
                candidate = candle.close - side * atr * costs["trailing_atr"]
                if side * (candidate - position["stop"]) > 0:
                    position["stop"] = candidate
                    if unified:
                        position["protection"] = "ATR trail"
                    record("Trail", stop=candidate, entry_id=position["entry_id"])

        if unified:
            if state.get("daily_locked") and not previously_locked:
                record("Daily loss lockout")
            signals, signal = config.evaluate(state, candle, contiguous)
            for item in signals:
                if item["kind"] in ("Confirmed", "Monitoring only"):
                    signal_id = item.get("signal_id") or f"{item['session_id']}:{candle.end}:{item['family']}"
                    item.update(signal_id=signal_id, diagnostics=signal_diagnostics(item, item["price"]),
                                execution_policy="MARKET")
                elif item["kind"] == "Entry skipped":
                    item.update(reason_code="RISK_LIMIT_EXCEEDED",
                                diagnostics=signal_diagnostics(item, item["price"]))
                if item["kind"] == "Confirmed":
                    if signal and item["session_id"] == signal["session_id"]:
                        signal["signal_id"] = signal_id
                        signal["execution_policy"] = item["execution_policy"]
                record(**item)
            if position or state.get("position"):
                if signal:
                    reason = "Position already open"
                    record("Entry skipped", reason=reason, reason_code="POSITION_ALREADY_OPEN", price=candle.close,
                           diagnostics=signal_diagnostics(signal, candle.close), **signal)
                return events
        else:
            signal = None
        if bounds is None:
            return events
        start, profile_start, profile_end, signal_end = bounds
        if not config.uses_previous_profile and start <= candle.start < profile_end:
            state["bars"].append(asdict(candle))
            if config.morning_reversal and candle.end == profile_start:
                try:
                    state["morning_side"] = morning_direction([Candle(**row) for row in state["bars"]],
                                                             start, profile_start, config)
                except ValueError:
                    state["morning_side"] = None
            if candle.end == profile_end:
                try:
                    state["levels"] = config.levels([Candle(**row) for row in state["bars"]], bounds)
                    if audit_profile and state["levels"]:
                        record("Profile frozen", **{key: state["levels"][key] for key in ("vah", "val", "poc")})
                except ValueError as error:
                    record("Profile unavailable", reason=str(error))
                state["bars"] = []
        if not unified:
            if (position or not config.evaluation_start(bounds) <= candle.start < signal_end
                    or state["gap"] or not state["levels"]):
                return events
            signal_state = {**state, **state["levels"]}
            signals, signal = config.signal(signal_state, candle)
            for key in ("extreme", "closes", "breakout_side"):
                state[key] = signal_state.get(key, 0 if key == "breakout_side" else None)
            for item in signals:
                record(**item)
        if not signal:
            return events
        if not unified or not eligible:
            execute(signal, eligible)
        elif historical:
            state["replay_market_entry"] = (signal, candle.close, candle.end)
        else:
            attempt(signal, quote, quote_now if quote_now is not None else candle.end, candle.close, candle.end)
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
        balance = state.get("start_balance", config.starting_balance) + realized
        margin = {}
        if config.strategy_id == GOLD_UNIFIED:
            mode = position["costs"].get("margin_mode", "cross") if position else config.margin_mode
            notional = position["quantity"] * position["fill"] if position else 0.
            initial = notional / position["costs"]["leverage"] if position else 0.
            isolated = (max(0., initial + position.get("isolated_funding_pnl", 0.))
                        if mode == "isolated" and position else 0.)
            reserved = isolated if mode == "isolated" else initial
            margin = dict(estimated_liquidation_price=estimated_gold_liquidation_price(position, balance) if position else None,
                          margin_mode=mode, entry_notional=notional, estimated_margin=initial,
                          reserved_margin=reserved, isolated_collateral=isolated,
                          unallocated_wallet_balance=max(0., balance - reserved),
                          position_collateral_equity=(isolated if mode == "isolated" else balance) + unrealized if position else None)
        return dict(**margin, position=position, realized=realized, daily=state.get("daily", 0),
                    unrealized=unrealized, balance=balance,
                    fees=state.get("fee", 0), slippage=state.get("slippage", 0),
                    spread=state.get("spread", 0), funding_pnl=state.get("funding_pnl", 0))
