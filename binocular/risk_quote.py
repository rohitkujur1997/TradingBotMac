"""Hypothetical sizing for linear contracts, separate from paper admission."""
from pydantic import BaseModel, Field


class RiskQuote(BaseModel):
    entry: float = Field(gt=0, le=1e12)
    stop: float = Field(gt=0, le=1e12)
    target: float = Field(gt=0, le=1e12)
    side: int = Field(ge=-1, le=1)
    balance: float = Field(gt=0, le=1e12)
    margin: float = Field(gt=0, le=1e12)
    leverage: float = Field(ge=1, le=125)
    fee_bps: float = Field(ge=0, le=100)
    slippage_bps: float = Field(ge=0, le=100)

    def calculate(self):
        if not self.side or self.margin > self.balance:
            raise ValueError("Margin must fit inside account balance and a direction is required.")
        distance = (self.entry - self.stop) * self.side
        reward = (self.target - self.entry) * self.side
        if min(distance, reward) <= 0:
            raise ValueError("Stop and target must bracket the entry in the selected direction.")
        notional = self.margin * self.leverage
        quantity = notional / self.entry
        fees = (self.entry + self.stop) * quantity * self.fee_bps / 10_000
        slippage = (self.entry + self.stop) * quantity * self.slippage_bps / 10_000
        risk = quantity * distance + fees + slippage
        target_cost = (self.entry + self.target) * quantity * (self.fee_bps + self.slippage_bps) / 10_000
        return dict(margin=self.margin, notional=notional, quantity=quantity, fees=fees,
                    slippage=slippage, estimated_risk=risk, account_risk_pct=100*risk/self.balance,
                    net_reward_to_risk=(quantity*reward-target_cost)/risk)
