"""Explicitly gated execution library. The production app does not instantiate this adapter."""
from dataclasses import dataclass
from decimal import Decimal
import asyncio
import hashlib
import hmac
import json
import re
import sqlite3

from .account import AccountReader

ORDER = "/openApi/swap/v2/trade/order"


@dataclass(frozen=True, slots=True)
class Entry:
    client_id: str
    symbol: str
    side: str
    quantity: Decimal
    signal_price: Decimal
    stop: Decimal
    target: Decimal

    def parameters(self):
        prices = (self.quantity, self.signal_price, self.stop, self.target)
        if (not re.fullmatch(r"[a-z0-9-]{1,40}", self.client_id)
                or not re.fullmatch(r"[A-Z0-9]+-USDT", self.symbol)
                or self.side not in ("BUY", "SELL")
                or not all(value.is_finite() and value > 0 for value in prices)):
            raise ValueError("Invalid order intent")
        if not (self.stop < self.signal_price < self.target if self.side == "BUY"
                else self.target < self.signal_price < self.stop):
            raise ValueError("Stop and target must bracket the original signal")
        return dict(symbol=self.symbol, side=self.side, type="MARKET", positionSide="BOTH",
                    quantity=format(self.quantity, "f"), clientOrderId=self.client_id,
                    stopLoss=protection("STOP_MARKET", self.stop),
                    takeProfit=protection("TAKE_PROFIT_MARKET", self.target))

    def fingerprint(self):
        data = {**self.parameters(), "signal_price": str(self.signal_price)}
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def protection(kind, price):
    # Decimal has already been validated; preserve its precision as a JSON number.
    return '{"type":"' + kind + '","stopPrice":' + format(price, "f") + ',"workingType":"MARK_PRICE"}'


@dataclass(frozen=True, slots=True)
class Approval:
    fingerprint: str
    expires_at: int
    text: str


class BingXTradingGateway(AccountReader):
    async def place(self, params):
        return await self._request("POST", ORDER, **params)

    async def lookup(self, entry):
        result = await self.read(ORDER, symbol=entry.symbol, clientOrderId=entry.client_id)
        return result.get("order", result)


class LiveExecution:
    """A persistent single-account journal with no submission retry path."""

    def __init__(self, database: sqlite3.Connection, gateway, *, validator=None, enabled=False):
        self.database = database
        self.gateway = gateway
        self.validator = validator
        self.enabled = enabled
        self.lock = asyncio.Lock()
        with database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS live_entry
                (id TEXT PRIMARY KEY, symbol TEXT NOT NULL, fingerprint TEXT NOT NULL,
                 state TEXT NOT NULL, payload TEXT)
            """)

    async def submit(self, entry, approval):
        if not self.enabled or self.validator is None:
            raise PermissionError("Live execution disabled")
        async with self.lock:
            if self.database.execute("SELECT 1 FROM live_entry WHERE id=?", (entry.client_id,)).fetchone():
                return await self.reconcile(entry)
            fingerprint = entry.fingerprint()
            await self.check_approval(approval, fingerprint)
            if self.database.execute("""
                SELECT 1 FROM live_entry WHERE symbol=? AND state NOT IN ('CANCELLED', 'FAILED')
                """, (entry.symbol,)).fetchone():
                raise PermissionError("Symbol has an existing or unresolved live intent")
            # The host's validator must check account mode, authorization, positions,
            # protection capability, contract rules, and portfolio admission.
            if await self.validator(entry) is not True:
                raise PermissionError("Live account or order validation failed")
            await self.check_approval(approval, fingerprint)
            with self.database:
                self.database.execute("INSERT INTO live_entry VALUES (?,?,?,?,NULL)",
                                      (entry.client_id, entry.symbol, fingerprint, "UNKNOWN"))
            try:
                await self.gateway.place(entry.parameters())
            except (ValueError, TimeoutError, OSError):
                pass
            return await self.reconcile(entry)

    async def check_approval(self, approval, fingerprint):
        now = await self.gateway.clock()
        if (approval.text != "CONFIRM" or not now < approval.expires_at <= now + 120_000
                or not hmac.compare_digest(fingerprint, approval.fingerprint)):
            raise PermissionError("Live approval is missing, expired or for a different intent")

    async def reconcile(self, entry):
        row = self.database.execute("SELECT fingerprint FROM live_entry WHERE id=?",
                                    (entry.client_id,)).fetchone()
        if row is None or not hmac.compare_digest(entry.fingerprint(), row[0]):
            raise ValueError("Live intent does not match the durable journal")
        try:
            result = await self.gateway.lookup(entry)
        except (ValueError, TimeoutError, OSError):
            return {"state": "UNKNOWN", "client_id": entry.client_id}
        state = result.get("status")
        if state not in ("NEW", "PENDING", "PARTIALLYFILLED", "FILLED", "CANCELLED", "FAILED"):
            return {"state": "UNKNOWN", "client_id": entry.client_id}
        filled = Decimal(str(result.get("executedQty", "0")))
        if not filled.is_finite() or not 0 <= filled <= entry.quantity:
            raise ValueError("Exchange returned an invalid filled quantity")
        # A cancelled order with a partial fill still owns exposure on this symbol.
        journal_state = "PARTIALLYFILLED" if state in ("CANCELLED", "FAILED") and filled else state
        with self.database:
            self.database.execute("UPDATE live_entry SET state=?, payload=? WHERE id=?",
                                  (journal_state, json.dumps(result), entry.client_id))
        return {"state": journal_state, "exchange_state": state, "client_id": entry.client_id,
                "filled": str(filled), "average_price": result.get("avgPrice"),
                "protection_verified": False}
