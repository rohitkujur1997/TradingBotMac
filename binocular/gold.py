"""Closed-minute Asian session signals. No market transport or execution dependencies."""
from contextvars import ContextVar
from datetime import date, datetime, time, timezone
from typing import ClassVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .portfolio import GOLD_ASIAN

MINUTE = 60_000
GOLD = "gold_asian_volume_profile"


class GoldConfig(BaseModel):
    strategy_id: ClassVar[str] = GOLD_ASIAN
    candle_interval: ClassVar[int] = MINUTE
    native_interval: ClassVar[str] = "1m"
    morning_reversal: ClassVar[bool] = True
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)
    symbol: str = Field("XAU-USDT", pattern=r"^[A-Z0-9]+-USDT$")
    timezone: str = "Asia/Kolkata"
    observation_start: time = time(3, 30)
    profile_start: time = time(5, 30)
    profile_end: time = time(5, 45)
    signal_end: time = time(12)
    profile_mode: str = Field("ohlcv_estimated", pattern="^(ohlcv_estimated|trade_level)$")
    value_area: float = Field(.70, gt=0, le=1)
    bins: int = Field(40, ge=2, le=200)
    trend_bps: float = Field(0, ge=0)
    confirmation_closes: int = Field(1, ge=1, le=10)
    allow_same_candle: bool = True
    atr_period: int = Field(14, ge=2, le=60)
    atr_buffer: float = Field(.25, ge=0, le=10)
    starting_balance: float = Field(1000, gt=0)
    break_even_r: float = Field(0, ge=0, le=20)
    loss_streak_limit: int = Field(0, ge=0, le=20)
    loss_cooldown_minutes: int = Field(60, ge=1, le=1440)
    leverage: float = Field(1, ge=1, le=20)
    min_reward_risk: float = Field(0, ge=0, le=20)
    risk_fraction: float = Field(.005, gt=0, le=.1)
    daily_loss_fraction: float = Field(.02, gt=0, le=1)
    max_drawdown: float = Field(1, gt=0, le=1)
    max_trades: int = Field(1, ge=1, le=20)
    partial_fraction: float = Field(0, ge=0, lt=1)
    trailing_atr: float = Field(1, ge=0)
    spread_bps: float = Field(2, ge=0, le=100)
    slippage_bps: float = Field(2, ge=0, le=100)
    fee_bps: float = Field(5, ge=0, le=100)

    @field_validator("symbol", mode="before")
    @classmethod
    def normalize_symbol(cls, value):
        if isinstance(value, str):
            value = value.strip().upper()
            if value.endswith("USDT") and "-" not in value:
                value = value[:-4] + "-USDT"
        return value

    @model_validator(mode="after")
    def validate_session(self):
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("Expected an IANA session timezone") from error
        times = self.observation_start, self.profile_start, self.profile_end, self.signal_end
        start, profile_start, profile_end, end = times
        if (any(t.tzinfo or t.second or t.microsecond for t in times)
                or not start <= profile_start < profile_end < end
                or (self.morning_reversal and start == profile_start)):
            raise ValueError("Use correctly ordered local minute boundaries")
        return self

    def local(self, stamp):
        return datetime.fromtimestamp(stamp / 1000, timezone.utc).astimezone(ZoneInfo(self.timezone))

    def bounds(self, day: date):
        stamps = []
        for clock in (self.observation_start, self.profile_start, self.profile_end, self.signal_end):
            local = datetime.combine(day, clock, ZoneInfo(self.timezone))
            alternate = local.replace(fold=1)
            if local.utcoffset() != alternate.utcoffset():
                raise ValueError("Session boundary falls in a DST transition")
            stamps.append(int(local.timestamp() * 1000))
        if any(stamp % self.candle_interval for stamp in stamps):
            raise ValueError("Session boundaries do not align to exchange candles")
        return stamps

    @property
    def uses_previous_profile(self):
        return False

    def evaluation_start(self, bounds):
        return bounds[2]

    def levels(self, candles, bounds):
        return session_levels(candles, bounds, self)

    def signal(self, state, candle):
        return update_signal(state, candle, self)


profile_cache = ContextVar("gold_research_profile_cache", default=None)


def volume_profile(candles, start, end, config):
    cache = profile_cache.get()
    if cache is None:
        return _volume_profile(candles, start, end, config)
    return dict(cache(tuple(candles), start, end, config.candle_interval, config.profile_mode,
                      config.bins, config.value_area))


def _volume_profile(candles, start, end, config):
    """Spread each candle's volume uniformly over its high–low range."""
    if config.profile_mode == "trade_level":
        raise ValueError("Verified complete trade-level history is unavailable")
    if (any(bar.interval != config.candle_interval for bar in candles)
            or [bar.start for bar in candles] != list(range(start, end, config.candle_interval))):
        raise ValueError("Incomplete volume profile")
    if not candles or not any(bar.volume for bar in candles):
        raise ValueError("Volume profile has no volume")
    low = min(bar.low for bar in candles)
    high = max(bar.high for bar in candles)
    if high == low:
        return dict(val=low, vah=high, poc=low)
    width = (high - low) / config.bins
    edges = [low + i * width for i in range(config.bins)] + [high]
    volumes = [0.] * config.bins
    for bar in candles:
        if bar.high == bar.low:
            volumes[min(config.bins - 1, int((bar.low - low) / width))] += bar.volume
        else:
            for i, (left, right) in enumerate(zip(edges, edges[1:])):
                overlap = max(0, min(right, bar.high) - max(left, bar.low))
                volumes[i] += bar.volume * overlap / (bar.high - bar.low)
    poc = left = right = max(range(config.bins), key=volumes.__getitem__)
    covered = volumes[poc]
    required_volume = sum(volumes) * config.value_area
    while covered < required_volume and (left > 0 or right + 1 < config.bins):
        below = volumes[left - 1] if left else -1
        above = volumes[right + 1] if right + 1 < config.bins else -1
        if below >= above:
            left -= 1
            covered += below
        else:
            right += 1
            covered += above
    return dict(val=edges[left], vah=edges[right + 1], poc=(edges[poc] + edges[poc + 1]) / 2)


def morning_direction(morning, start, end, config):
    if [bar.start for bar in morning] != list(range(start, end, config.candle_interval)):
        raise ValueError("Incomplete morning observation")
    change = (morning[-1].close / morning[0].open - 1) * 10_000
    return int(change > config.trend_bps) - int(change < -config.trend_bps)


def session_levels(candles, bounds, config):
    start, profile_start, profile_end, _ = bounds
    morning = [bar for bar in candles if start <= bar.start < profile_start]
    side = morning_direction(morning, start, profile_start, config)
    profile = [bar for bar in candles if profile_start <= bar.start < profile_end]
    return dict(side=side, **volume_profile(profile, profile_start, profile_end, config))


def update_signal(state, candle, config):
    """Return audit events and a candidate entry; state belongs to the caller."""
    side = state["side"]
    if not side:
        return [], None
    boundary = state["val" if side == 1 else "vah"]
    extreme = candle.low if side == 1 else candle.high
    events = []
    swept = side * (extreme - boundary) < 0
    first_sweep = swept and state.get("extreme") is None
    if swept:
        if first_sweep:
            events.append(dict(kind="Sweep", price=extreme, side=side))
            state["closes"] = 0
        else:
            extreme = min(extreme, state["extreme"]) if side == 1 else max(extreme, state["extreme"])
        state["extreme"] = extreme
    if state.get("extreme") is None:
        return events, None
    reclaimed = side * (candle.close - boundary) > 0
    if first_sweep and not config.allow_same_candle:
        reclaimed = False
    state["closes"] = state["closes"] + 1 if reclaimed else 0
    if state["closes"] < config.confirmation_closes or len(state["ranges"]) < config.atr_period:
        return events, None
    atr = sum(state["ranges"]) / config.atr_period
    stop = state["extreme"] - side * atr * config.atr_buffer
    state.update(extreme=None, closes=0)
    events.append(dict(kind="Confirmed", price=candle.close, side=side))
    return events, dict(side=side, stop=stop, target=state["vah" if side == 1 else "val"])
