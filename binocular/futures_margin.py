"""Read-only BingX inputs for the futures margin calculator."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


def number(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Invalid BingX decimal")
    return result


def wire(value):
    return format(value, "f")


async def maintenance_tiers(reader, symbol):
    data = await reader.read("/openApi/swap/v1/maintMarginRatio", symbol=symbol)
    rows = data["tiers"] if isinstance(data, dict) else data
    tiers = []
    floor = Decimal(0)
    for row in sorted(rows, key=lambda item: number(item["minPositionVal"])):
        if row.get("symbol", symbol) != symbol:
            raise ValueError("BingX returned tiers for another contract")
        cap = number(row["maxPositionVal"])
        rate = number(row["maintMarginRatio"])
        deduction = number(row["maintAmount"])
        if floor != number(row["minPositionVal"]) or cap <= floor or not 0 <= rate < 1 or deduction < 0:
            raise ValueError("Invalid BingX maintenance tiers")
        floor = cap
        tier = dict(cap=wire(cap), rate=wire(rate * 100), deduction=wire(deduction))
        if row.get("maxLeverage"):
            tier["maxLeverage"] = int(row["maxLeverage"])
        tiers.append(tier)
    if not tiers:
        raise ValueError("BingX did not return maintenance tiers")
    return tiers


async def read_margin_context(reader, symbol, contracts):
    balances, positions, mode = await asyncio.gather(
        reader.read("/openApi/swap/v3/user/balance"),
        reader.positions(),
        reader.read("/openApi/swap/v1/trade/assetMode"),
    )
    if mode.get("assetMode") != "singleAssetMode":
        raise ValueError("Connected estimates require a BingX single-asset USDT account.")
    balance = next((row for row in balances if row["asset"] == "USDT"), None)
    if balance is None:
        raise ValueError("BingX did not return a USDT futures balance.")
    equity = number(balance["equity"])
    available = number(balance["availableMargin"])
    collateral = number(balance["balance"]) - number(balance["freezedMargin"])
    active = [row for row in positions if row["currency"] == "USDT" and number(row["positionAmt"]) != 0]
    cross = [row for row in active if row["isolated"] is False]
    if any(not isinstance(row["isolated"], bool) for row in active):
        raise ValueError("BingX did not identify the position margin mode.")

    async def optional(operation):
        try:
            return await operation
        except (ValueError, KeyError, TypeError, InvalidOperation):
            return None

    symbols = sorted({symbol, *(row["symbol"] for row in cross)})
    responses = await asyncio.gather(
        *(optional(maintenance_tiers(reader, item)) for item in symbols),
        optional(reader.read("/openApi/swap/v2/trade/leverage", symbol=symbol)),
        optional(reader.read("/openApi/swap/v2/user/commissionRate")),
    )
    tabs = dict(zip(symbols, responses))
    leverage, commission = responses[-2:]
    commission = (commission or {}).get("commission", {}).get("takerCommissionRate")
    contract_fees = {row["symbol"]: row.get("takerFeeRate") for row in contracts}
    for row in active:
        if row["isolated"]:
            collateral -= number(row["positionMargin"] if "positionMargin" in row else row["initialMargin"])

    cross_equity = collateral + sum((number(row["unrealizedProfit"]) for row in cross), Decimal(0))
    cross_error = None
    if any(row["symbol"] == symbol for row in active):
        cross_error = "The selected contract already has a position. Scenario sizing requires a new contract without an existing position."
    elif any(row["symbol"] == item["symbol"] for i, row in enumerate(cross) for item in cross[:i]):
        cross_error = "Connected cross estimates require unhedged existing cross positions."
    elif any(tabs[row["symbol"]] is None or
             (commission is None and contract_fees.get(row["symbol"]) is None) for row in cross):
        cross_error = "BingX tiers or closing fees are unavailable for existing cross positions."
    else:
        for row in cross:
            notional = abs(number(row["positionValue"]))
            tiers = tabs[row["symbol"]]
            tier = next((tier for tier in tiers if notional <= number(tier["cap"])), tiers[-1])
            maintenance = max(Decimal(0), notional * number(tier["rate"]) / 100 - number(tier["deduction"]))
            fee = number(commission if commission is not None else contract_fees[row["symbol"]])
            collateral += number(row["unrealizedProfit"]) - maintenance - notional * fee

    return dict(
        equity=wire(equity), available=wire(available), crossCollateral=wire(collateral), crossExposure=wire(cross_equity),
        accountNotional=wire(sum((abs(number(row["positionValue"])) for row in active), Decimal(0))),
        crossPositions=len(cross), sameContract=any(row["symbol"] == symbol for row in active),
        crossError=cross_error, tiers=tabs[symbol], leverage=leverage,
        takerFee=None if commission is None else wire(number(commission) * 100),
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
