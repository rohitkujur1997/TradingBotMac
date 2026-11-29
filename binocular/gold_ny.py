"""Frozen New York opening-range or previous-session volume-profile breakout."""
from datetime import time, timedelta
from typing import ClassVar, Literal

from pydantic import model_validator

from .gold import MINUTE, GoldConfig, volume_profile
from .portfolio import GOLD_NY


class NewYorkConfig(GoldConfig):
    strategy_id: ClassVar[str] = GOLD_NY
    candle_interval: ClassVar[int] = 15 * MINUTE
    native_interval: ClassVar[str] = "15m"
    morning_reversal: ClassVar[bool] = False
    timezone: str = "America/New_York"
    observation_start: time = time(9, 30)
    profile_start: time = time(9, 30)
    profile_end: time = time(10, 30)
    signal_end: time = time(16)
    profile_variant: Literal["opening_range", "previous_session"] = "opening_range"
    observation_only: bool = False

    @model_validator(mode="after")
    def quarter_hour_boundaries(self):
        clocks = self.observation_start, self.profile_start, self.profile_end, self.signal_end
        if any(clock.minute % 15 for clock in clocks):
            raise ValueError("New York boundaries must align to 15-minute candles")
        return self

    @property
    def uses_previous_profile(self):
        return self.profile_variant == "previous_session"

    def evaluation_start(self, bounds):
        return bounds[0] if self.uses_previous_profile else bounds[2]

    def reference_window(self, day):
        bounds = self.bounds(day - timedelta(days=1))
        return bounds[0], bounds[-1]

    def levels(self, candles, bounds):
        _, start, end, _ = bounds
        return volume_profile([bar for bar in candles if start <= bar.start < end], start, end, self)

    def signal(self, state, candle):
        side = 1 if candle.close > state["vah"] else -1 if candle.close < state["val"] else 0
        already_outside = state.get("breakout_side", 0)
        state["breakout_side"] = side
        if not side or already_outside:
            return [], None
        stop = state["val"] if side == 1 else state["vah"]
        target = candle.close + side * 1.5 * abs(candle.close - stop)
        return [dict(kind="Confirmed", price=candle.close, side=side)], dict(side=side, stop=stop, target=target)
