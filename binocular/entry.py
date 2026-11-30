"""Shared, side-aware admission for paper quotes and causal historical estimates."""
from dataclasses import dataclass
from math import isfinite
from typing import Literal

Policy = Literal["LEGACY", "LIMIT", "MARKET", "SMART_HYBRID"]
POLICIES = ("LEGACY", "LIMIT", "MARKET", "SMART_HYBRID")


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    time: int
    bid_size: float | None = None
    ask_size: float | None = None
    source: str = "BingX top of book"

    @classmethod
    def historical(cls, opening, time, spread_bps):
        half = spread_bps / 20_000
        return cls(opening * (1 - half), opening * (1 + half), time, source="Estimated next candle open")


@dataclass(frozen=True)
class EntryProtection:
    """Experimental bounds shared by both paper ledgers."""
    max_deviation_bps: float = 10
    max_atr_deviation: float = .5
    max_spread_bps: float = 8
    max_slippage_bps: float = 5
    min_net_rr: float = .5
    max_age_ms: int = 120_000
    quote_age_ms: int = 5_000

    def __post_init__(self):
        if not (all(isfinite(value) and value >= 0 for value in (
                self.max_deviation_bps, self.max_atr_deviation, self.max_spread_bps,
                self.max_slippage_bps, self.min_net_rr)) and self.max_age_ms >= 1 and self.quote_age_ms >= 1):
            raise ValueError("Invalid entry protection")


@dataclass(frozen=True)
class Execution:
    price: float
    kind: str
    quote: Quote
    intended: float
    confirmed: int
    slippage_bps: float
    side: int

    @property
    def max_quantity(self):
        size = self.quote.ask_size if self.side == 1 else self.quote.bid_size
        return float("inf") if size is None else size

    def audit(self):
        return dict(execution_type=self.kind, execution_source=self.quote.source,
                    intended_entry=self.intended, confirmation_time=self.confirmed,
                    execution_time=self.quote.time, delay_ms=self.quote.time - self.confirmed,
                    entry_deviation_bps=self.side * (self.price / self.intended - 1) * 10_000,
                    entry_slippage_bps=self.slippage_bps)


def decide_entry(policy, quote, *, now, confirmed, side, intended, stop, target, slippage_bps,
                 fee_bps, exit_adverse, atr=None, boundary=None, protection=EntryProtection(), waiting=False):
    """Return a single estimated fill or an explicit reason. Never move strategy levels."""
    if not 0 <= now - confirmed <= protection.max_age_ms:
        return None, "Signal expired"
    if quote is None:
        return None, "Executable quote unavailable"
    if not confirmed <= quote.time <= now or now - quote.time > protection.quote_age_ms:
        return None, "Executable quote is stale"
    if not (isfinite(quote.bid) and isfinite(quote.ask) and 0 < quote.bid <= quote.ask):
        return None, "Invalid executable quote"
    market = quote.ask if side == 1 else quote.bid
    mid = (quote.bid + quote.ask) / 2
    if side * (mid - stop) <= 0 or side * (target - mid) <= 0 or (
            boundary is not None and side * (mid - boundary) <= 0):
        return None, "Signal invalidated at executable quote"
    if (quote.ask - quote.bid) / mid * 10_000 > protection.max_spread_bps:
        return None, "Spread too high"
    limit = policy == "LIMIT" or (policy == "SMART_HYBRID" and waiting)
    if limit and side * (market - intended) > 0:
        return None, "Waiting for valid retest"
    if not limit and slippage_bps > protection.max_slippage_bps:
        return None, "Estimated slippage too high"
    adverse = 0 if limit else slippage_bps
    fill = intended if limit else market * (1 + side * adverse / 10_000)
    if boundary is not None and side * (fill - boundary) <= 0:
        return None, "Signal invalidated at estimated fill"
    deviation = side * (fill - intended)
    if deviation > intended * protection.max_deviation_bps / 10_000 or (
            atr is not None and atr > 0 and deviation > atr * protection.max_atr_deviation):
        return None, "Adverse entry deviation too high"
    stop_fill, target_fill = (level * (1 - side * exit_adverse) for level in (stop, target))
    fee = fee_bps / 10_000
    risk = side * (fill - stop_fill) + fee * (fill + stop_fill)
    reward = side * (target_fill - fill) - fee * (fill + target_fill)
    if side * (fill - stop) <= 0 or risk <= 0 or reward <= 0 or reward / risk < protection.min_net_rr:
        return None, "Net reward-to-risk below execution minimum"
    result = Execution(fill, "LIMIT" if limit else "MARKET", quote, intended, confirmed, adverse, side)
    if result.max_quantity <= 0 or (result.max_quantity != float("inf") and not isfinite(result.max_quantity)):
        return None, "Insufficient top-of-book liquidity"
    return result, None


def may_wait(policy, reason):
    return policy in ("LIMIT", "SMART_HYBRID") and reason in (
        "Waiting for valid retest", "Adverse entry deviation too high", "Spread too high",
        "Estimated slippage too high", "Net reward-to-risk below execution minimum",
    )
