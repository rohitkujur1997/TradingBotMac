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
    max_deviation_bps: float | None = 10
    max_atr_deviation: float = .5
    max_spread_bps: float = 8
    max_slippage_bps: float = 5
    min_net_rr: float = .5
    max_age_ms: int = 120_000
    quote_age_ms: int = 5_000
    enforce_min_net_rr: bool = True
    require_positive_net_reward: bool = True

    def __post_init__(self):
        if not (all(isfinite(value) and value >= 0 for value in (
                self.max_atr_deviation, self.max_spread_bps,
                self.max_slippage_bps, self.min_net_rr)) and (self.max_deviation_bps is None or
                (isfinite(self.max_deviation_bps) and self.max_deviation_bps >= 0)) and self.max_age_ms >= 1 and self.quote_age_ms >= 1):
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
                 fee_bps, exit_adverse, atr=None, boundary=None, protection=EntryProtection(), waiting=False, diagnostics=None, diagnostic_cost_bps=(0, 0), limit_price=None, adjust_market_target=None):
    """Return a single estimated fill or an explicit reason. An explicitly supplied paper target rule may reprice on the same validated quote."""
    if diagnostics is not None and quote is not None:
        diagnostics.update(bid=quote.bid if isfinite(quote.bid) else None,
                           ask=quote.ask if isfinite(quote.ask) else None, quote_time=quote.time)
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
    limit = policy == "LIMIT" or (policy == "SMART_HYBRID" and waiting)
    adverse = 0 if limit else slippage_bps
    limit_price = intended if limit_price is None else limit_price
    fill = limit_price if limit else market * (1 + side * adverse / 10_000)
    if (not limit and adjust_market_target is not None and
            side * (target - (max(fill, mid) if side == 1 else min(fill, mid))) <= 0 and
            side * (mid - stop) > 0 and side * (fill - stop) > 0 and
            (boundary is None or min(side * (mid - boundary), side * (fill - boundary)) > 0) and
            (quote.ask - quote.bid) / mid * 10_000 <= protection.max_spread_bps and
            slippage_bps <= protection.max_slippage_bps):
        adjusted = adjust_market_target(fill, mid)
        if adjusted is not None:
            new_target, adjustment_reason = adjusted
            if diagnostics is not None:
                diagnostics.update(original_target=target, adjusted_target=new_target,
                                   target_adjustment_reason=adjustment_reason)
            target = new_target
    if diagnostics is not None:
        slip_bps, spread_bps = diagnostic_cost_bps
        diagnostics.pop("estimated_from_signal_close", None)
        diagnostics.pop("reference_entry_estimate", None)
        diagnostics.update(entry_economics(side=side, intended=intended, fill=fill, stop=stop, target=target,
            fee_rate=fee_bps / 10_000, slip_bps=slip_bps, spread_bps=spread_bps,
            min_net_rr=protection.min_net_rr, quote=quote, kind="LIMIT" if limit else "MARKET"))
    if side * (mid - stop) <= 0 or side * (target - mid) <= 0 or (
            boundary is not None and side * (mid - boundary) <= 0):
        return None, "Signal invalidated at executable quote"
    if (quote.ask - quote.bid) / mid * 10_000 > protection.max_spread_bps:
        return None, "Spread too high"
    if limit and side * (market - limit_price) > 0:
        return None, "Waiting for valid retest"
    if not limit and slippage_bps > protection.max_slippage_bps:
        return None, "Estimated slippage too high"
    if boundary is not None and side * (fill - boundary) <= 0:
        return None, "Signal invalidated at estimated fill"
    deviation = side * (fill - intended)
    price_cap = (intended * protection.max_deviation_bps / 10_000
                 if protection.max_deviation_bps is not None else None)
    atr_cap = atr * protection.max_atr_deviation if atr is not None and atr > 0 else None
    if diagnostics is not None:
        diagnostics.update(adverse_entry_deviation=deviation, price_deviation_cap=price_cap,
                           atr_deviation_cap=atr_cap)
    if (price_cap is not None and deviation > price_cap) or (atr_cap is not None and deviation > atr_cap):
        return None, "Adverse entry deviation too high"
    cost = entry_economics(side=side, intended=intended, fill=fill, stop=stop, target=target,
                           fee_rate=fee_bps / 10_000, slip_bps=0, spread_bps=0,
                           min_net_rr=protection.min_net_rr, exit_adverse=exit_adverse)
    if economics_rejection(cost, enforce_min_net_rr=protection.enforce_min_net_rr,
                           require_positive_net_reward=protection.require_positive_net_reward):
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


def entry_economics(*, side, intended, fill, stop, target, fee_rate, slip_bps, spread_bps,
                    min_net_rr, quote=None, kind="LEGACY", exit_adverse=None):
    """Price and round-trip cost estimates in USDT per base-asset unit."""
    if side not in (1, -1):
        raise ValueError("Expected numeric long (+1) or short (-1) direction")
    if exit_adverse is None:
        exit_adverse = (slip_bps + spread_bps / 2) / 10_000
    stop_fill = stop * (1 - side * exit_adverse)
    target_fill = target * (1 - side * exit_adverse)
    entry_fee = fill * fee_rate
    target_fee = target_fill * fee_rate
    stop_fee = stop_fill * fee_rate
    gross_risk = side * (intended - stop)
    gross_reward = side * (target - intended)
    net_risk = side * (fill - stop_fill) + fee_rate * (fill + stop_fill)
    net_reward = side * (target_fill - fill) - fee_rate * (fill + target_fill)
    entry_spread = intended * spread_bps / 20_000
    entry_slippage = intended * slip_bps / 10_000
    market_move = 0.
    if quote is not None:
        if kind == "LIMIT":
            entry_slippage = entry_spread = 0.
        else:
            market = quote.ask if side == 1 else quote.bid
            mid = (quote.ask + quote.bid) / 2
            entry_spread = (quote.ask - quote.bid) / 2
            entry_slippage = side * (fill - market)
            market_move = side * (mid - intended)
    spread = entry_spread + target * spread_bps / 20_000
    slippage = entry_slippage + target * slip_bps / 10_000
    return dict(signal_price=intended, intended_entry=intended, evaluated_entry=fill, side=side,
                bid=quote.bid if quote else None, ask=quote.ask if quote else None,
                stop=stop, target=target, stop_fill=stop_fill, target_fill=target_fill,
                gross_risk=gross_risk, gross_reward=gross_reward, entry_fee=entry_fee,
                estimated_exit_fee=target_fee, estimated_stop_fee=stop_fee, spread_cost=spread,
                slippage_cost=slippage, market_move=market_move, funding_estimate=None, fee_rate=fee_rate,
                total_execution_cost=entry_fee + target_fee + spread + slippage,
                net_risk=net_risk, net_reward=net_reward, min_net_rr=min_net_rr,
                gross_rr=gross_reward / gross_risk if gross_risk > 0 else None,
                net_rr=net_reward / net_risk if net_risk > 0 else None)


def economics_rejection(cost, *, enforce_min_net_rr=True, require_positive_net_reward=True):
    side = "Long" if cost["side"] == 1 else "Short"
    direction = cost["side"]
    entry = cost["evaluated_entry"]
    if cost["stop"] <= 0 or direction * (entry - cost["stop"]) <= 0 or cost["net_risk"] <= 0:
        return "INVALID_STOP_DIRECTION", f"{side} stop is invalid for the evaluated entry"
    if cost["target"] <= 0 or direction * (cost["target"] - entry) <= 0:
        return "INVALID_TARGET_DIRECTION", f"{side} target is invalid for the evaluated entry"
    if require_positive_net_reward and cost["net_reward"] <= 0:
        return "NONPOSITIVE_NET_REWARD", "The target leaves no positive reward after modeled trading costs"
    if enforce_min_net_rr and cost["net_rr"] < cost["min_net_rr"]:
        return "NET_RR_BELOW_MINIMUM", "Net reward-to-risk below configured minimum"
    return None


def execution_reason_code(reason):
    return {
        "Signal expired": "STALE_SIGNAL",
        "Executable quote unavailable": "QUOTE_UNAVAILABLE",
        "Executable quote is stale": "STALE_QUOTE",
        "Invalid executable quote": "INVALID_QUOTE",
        "Signal invalidated at executable quote": "SIGNAL_INVALIDATED",
        "Signal invalidated at estimated fill": "SIGNAL_INVALIDATED",
        "Spread too high": "EXCESSIVE_SPREAD",
        "Waiting for valid retest": "WAITING_FOR_RETEST",
        "Estimated slippage too high": "EXCESSIVE_SLIPPAGE",
        "Adverse entry deviation too high": "ENTRY_PRICE_DEVIATION",
        "Net reward-to-risk below execution minimum": "NET_RR_BELOW_MINIMUM",
        "Insufficient top-of-book liquidity": "INSUFFICIENT_LIQUIDITY",
    }[reason]


def protective_limit(*, side, intended, stop, target, boundary, fee_rate, exit_adverse, min_net_rr, price_precision):
    """Find the nearest favorable tick that retains the original setup and net R."""
    from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
    if side not in (-1, 1) or not 0 <= fee_rate < 1 or side * (target-stop) <= 0:
        return None
    stop_fill, target_fill = (level * (1-side*exit_adverse) for level in (stop, target))
    threshold = ((target_fill + min_net_rr*stop_fill) * (1-side*fee_rate)
                 / ((1+min_net_rr)*(1+side*fee_rate)))
    tick = Decimal(1).scaleb(-price_precision)
    desired = min(intended, threshold) if side == 1 else max(intended, threshold)
    candidate = Decimal(str(desired)).quantize(tick, rounding=ROUND_FLOOR if side==1 else ROUND_CEILING)
    for fill in (float(candidate), float(candidate - side*tick)):
        if (min(fill, stop, target) <= 0 or side*(fill-stop) <= 0 or side*(target-fill) <= 0
                or (boundary is not None and side*(fill-boundary) <= 0)):
            continue
        cost = entry_economics(side=side, intended=intended, fill=fill, stop=stop, target=target,
                               fee_rate=fee_rate, slip_bps=0, spread_bps=0, min_net_rr=min_net_rr,
                               exit_adverse=exit_adverse)
        if not economics_rejection(cost):
            return fill
    return None
