import asyncio

import pytest

from binocular.futures_margin import maintenance_tiers, read_margin_context


TIERS = [
    {"minPositionVal": "1000", "maxPositionVal": "50000", "maintMarginRatio": ".01", "maintAmount": "5"},
    {"minPositionVal": "0", "maxPositionVal": "1000", "maintMarginRatio": ".005", "maintAmount": "0"},
]
CROSS = {"symbol": "ETH-USDT", "positionAmt": "1.5", "currency": "USDT", "isolated": False,
         "positionValue": "2000", "unrealizedProfit": "20"}
ISOLATED = {"symbol": "SOL-USDT", "positionAmt": "2", "currency": "USDT", "isolated": True,
            "positionValue": "200", "positionMargin": "25", "initialMargin": "20"}


class Reader:
    def __init__(self, positions=None, asset_mode="singleAssetMode", missing_tiers=()):
        self.active = positions if positions is not None else [CROSS, ISOLATED]
        self.mode = asset_mode
        self.missing_tiers = missing_tiers

    async def positions(self):
        return self.active

    async def read(self, path, **params):
        if path.endswith("/balance"):
            return [{"asset": "USDT", "equity": "520", "balance": "500",
                     "availableMargin": "380", "freezedMargin": "10"}]
        if path.endswith("/assetMode"):
            return {"assetMode": self.mode}
        if path.endswith("/maintMarginRatio"):
            if params["symbol"] in self.missing_tiers:
                raise ValueError("Unavailable")
            return {"tiers": TIERS} if params["symbol"] == "BTC-USDT" else TIERS
        if path.endswith("/commissionRate"):
            return {"commission": {"takerCommissionRate": ".0005"}}
        if path.endswith("/leverage"):
            return {"maxLongLeverage": 100, "maxShortLeverage": 75}
        raise AssertionError(path)


def test_bingx_context_reserves_existing_maintenance_and_close_fees():
    result = asyncio.run(read_margin_context(Reader(), "BTC-USDT", []))
    assert result["equity"] == "520"
    assert result["available"] == "380"
    assert float(result["crossCollateral"]) == 469
    assert float(result["crossExposure"]) == 485
    assert result["accountNotional"] == "2200"
    assert result["crossPositions"] == 1
    assert result["crossError"] is None
    assert result["takerFee"] == "0.0500"
    assert result["tiers"][1]["deduction"] == "5"
    assert result["leverage"]["maxShortLeverage"] == 75


def test_bingx_context_exposes_missing_tiers_and_blocks_missing_existing_reserve():
    reader = Reader(missing_tiers=("BTC-USDT", "ETH-USDT"))
    result = asyncio.run(read_margin_context(reader, "BTC-USDT", []))
    assert result["tiers"] is None
    assert "unavailable" in result["crossError"]


def test_bingx_context_guards_same_contract_hedges_and_multi_asset_accounts():
    same = asyncio.run(read_margin_context(Reader(), "ETH-USDT", []))
    assert same["sameContract"] is True
    hedged = asyncio.run(read_margin_context(Reader([CROSS, CROSS]), "BTC-USDT", []))
    assert "unhedged" in hedged["crossError"]
    with pytest.raises(ValueError, match="single-asset"):
        asyncio.run(read_margin_context(Reader(asset_mode="multiAssetsMode"), "BTC-USDT", []))


def test_bingx_tiers_validate_shape_and_sort_by_floor():
    tiers = asyncio.run(maintenance_tiers(Reader(), "BTC-USDT"))
    assert [tier["cap"] for tier in tiers] == ["1000", "50000"]
    assert tiers[0]["rate"] == "0.500"
