# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
# Rebuilt from Binocular (original attribution: Jib1979).
# Python adaptation of Binocular Pro F&O v2 | Follow-through Exit.
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from math import isfinite, log, sqrt
from statistics import pstdev
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .domain import Candle

DAY = 86_400_000


@dataclass(frozen=True, slots=True)
class Config:
    setup: str = "Breakout"
    direction: str = "Both"
    cooldown: int = 8
    follow_through: bool = True
    use_vwap: bool = True
    use_major: bool = True
    use_volume: bool = False
    volume_length: int = 20
    fast: int = 21
    slow: int = 55
    major: int = 200
    rsi_length: int = 14
    rsi_long: float = 55
    rsi_short: float = 45
    adx_length: int = 14
    adx_min: float = 18
    atr_length: int = 14
    atr_multiple: float = 1.5
    breakout: int = 10
    pivot: int = 10
    targets: tuple[float, float, float] = (1, 2, 3)
    exit_target: int = 2
    tick: float = .01
    hv_length: int = 21
    move_days: float = 1
    indian_session: bool = False
    indicator: str = "Binocular"
    gg_sensitivity: int = 100
    gg_offset: float = 1.5
    gg_level_mode: str = "ATR"
    gg_exit_target: int = 4

    @property
    def effective_exit_target(self):
        return self.gg_exit_target if self.indicator == "GG Shot" else self.exit_target

    @property
    def effective_follow_through(self):
        return self.indicator == "Binocular" and self.follow_through

    def __post_init__(self):
        if (not all(map(isfinite, (*self.targets, self.tick, self.atr_multiple, self.move_days,
                                  self.rsi_long, self.rsi_short, self.adx_min)))
                or self.indicator not in ("Binocular", "GG Shot")
                or not 2 <= self.gg_sensitivity <= 400
                or not isfinite(self.gg_offset) or self.gg_offset < .01
                or self.gg_level_mode not in ("ATR", "Percentage")
                or self.gg_exit_target not in (1, 2, 3, 4)
                or self.setup not in ("Breakout", "EMA reclaim")
                or self.direction not in ("Both", "Long only", "Short only")
                or self.exit_target not in (1, 2, 3)
                or len(self.targets) != 3 or min(self.targets) <= 0
                or min(self.tick, self.atr_multiple, self.move_days) <= 0
                or self.cooldown < 0 or self.fast < 1
                or min(self.slow, self.major, self.rsi_length, self.adx_length,
                       self.atr_length, self.volume_length, self.breakout,
                       self.pivot, self.hv_length) < 2):
            raise ValueError("Invalid strategy configuration")


class RMA:
    def __init__(self, length):
        self.length = length
        self.count = 0
        self.total = 0
        self.value = None

    def update(self, value):
        if self.value is None:
            self.count += 1
            self.total += value
            if self.count == self.length:
                self.value = self.total / self.length
        else:
            self.value += (value - self.value) / self.length
        return self.value


@dataclass(frozen=True, slots=True)
class Signal:
    side: int
    time: int
    price: float
    stop: float
    targets: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Event:
    state: str
    time: int
    signal: Signal
    price: float


class Strategy:
    def __init__(self, config=Config()):
        self.config = config
        self.previous = None
        self.ema = None
        self.atr = RMA(config.atr_length)
        self.gain, self.loss = (RMA(config.rsi_length) for _ in range(2))
        self.dmi_tr, self.plus, self.minus, self.adx = (RMA(config.adx_length) for _ in range(4))
        self.prior_di = (0., 0.)
        self.window = deque(maxlen=max(config.breakout, config.volume_length, 2 * config.pivot) + 1)
        self.previous_bounds = (None, None)
        self.day = None
        self.pv = self.volume = 0.
        self.daily = deque(maxlen=config.hv_length + 1)
        self.external_daily = {}
        self.support = self.resistance = None
        self.active = None
        self.index = -1
        self.last_signal = -config.cooldown
        self.indicators = {}
        self.gg = None
        if config.indicator == "GG Shot":
            from .gg_shot import GGShot
            self.gg = GGShot(config)

    def tick_round(self, value):
        tick = Decimal(str(self.config.tick))
        return float((Decimal(str(value)) / tick + Decimal("0.5"))
                     .to_integral_value(rounding=ROUND_FLOOR) * tick)

    def update(self, candle: Candle, exchange_time: int):
        if candle.end > exchange_time:
            return None
        previous = self.previous
        if previous and candle.start <= previous.start:
            return None
        if previous and (candle.start != previous.end or candle.interval != previous.interval):
            raise ValueError("Missing or incompatible candle")
        self.index += 1
        self.previous = candle
        cfg = self.config
        close = candle.close
        old_ema = self.ema
        self.ema = tuple(close if old_ema is None else
                         value + 2 * (close - value) / (length + 1)
                         for length, value in zip((cfg.fast, cfg.slow, cfg.major),
                                                  old_ema or (0, 0, 0)))
        fast, slow, major = self.ema
        tr = candle.high - candle.low
        rsi = plus_di = minus_di = adx = None
        if previous:
            tr = max(tr, abs(candle.high - previous.close), abs(candle.low - previous.close))
            change = close - previous.close
            gain = self.gain.update(max(change, 0))
            loss = self.loss.update(max(-change, 0))
            if gain is not None and loss is not None:
                rsi = 100 if loss == 0 else 100 * gain / (gain + loss)
            up, down = candle.high - previous.high, previous.low - candle.low
            smoothed_tr = self.dmi_tr.update(tr)
            plus = self.plus.update(up if up > max(down, 0) else 0)
            minus = self.minus.update(down if down > max(up, 0) else 0)
            if smoothed_tr is not None:
                if smoothed_tr:
                    self.prior_di = (100 * plus / smoothed_tr, 100 * minus / smoothed_tr)
                plus_di, minus_di = self.prior_di
                adx = self.adx.update(100 * abs(plus_di - minus_di) / (plus_di + minus_di or 1))
        atr = self.atr.update(tr)
        day = candle.start // DAY
        if day != self.day:
            if previous and previous.end == day * DAY:
                self.daily.append(previous.close)
            self.day = day
            self.pv = self.volume = 0.
        self.volume += candle.volume
        self.pv += (candle.high + candle.low + close) / 3 * candle.volume
        vwap = self.pv / self.volume if self.volume else None
        days = sorted(self.external_daily)
        cutoff = bisect_left(days, day)
        daily = ([self.external_daily[key] for key in days[max(0, cutoff - cfg.hv_length - 1):cutoff]]
                 if self.external_daily else list(self.daily))
        expected = (daily[-1] * pstdev([log(b / a) for a, b in zip(daily, daily[1:])])
                    * sqrt(cfg.move_days) if len(daily) > cfg.hv_length else None)
        prior = list(self.window)[-cfg.breakout:]
        upper = max((bar.high for bar in prior), default=None)
        lower = min((bar.low for bar in prior), default=None)
        old_upper, old_lower = self.previous_bounds
        self.previous_bounds = upper, lower
        self.window.append(candle)
        window = list(self.window)
        if len(window) >= 2 * cfg.pivot + 1:
            bars = window[-(2 * cfg.pivot + 1):]
            center = bars[cfg.pivot]
            left, right = bars[:cfg.pivot], bars[cfg.pivot + 1:]
            if all(center.high >= b.high for b in left) and all(center.high > b.high for b in right):
                self.resistance = center.high
            if all(center.low <= b.low for b in left) and all(center.low < b.low for b in right):
                self.support = center.low
        bull = fast > slow and close > fast and (not cfg.use_major or close > major)
        bear = fast < slow and close < fast and (not cfg.use_major or close < major)
        self.indicators = dict(ema_fast=fast, ema_slow=slow, ema_major=major, rsi=rsi, adx=adx,
                               plus_di=plus_di, minus_di=minus_di, atr=atr, vwap=vwap,
                               previous_daily_close=daily[-1] if daily else None,
                               expected_move=expected, support=self.support, resistance=self.resistance,
                               trend="Bullish" if bull else "Bearish" if bear else "Mixed")

        if self.gg:
            return self.gg.update(self, candle)
        if self.active:
            return self.evaluate_exit(candle)

        if (previous is None or adx is None or rsi is None or atr is None
                or atr * cfg.atr_multiple < cfg.tick or self.index - self.last_signal < cfg.cooldown):
            return None
        if cfg.indian_session:
            local = datetime.fromtimestamp(candle.start / 1000, tz=timezone.utc).astimezone(
                ZoneInfo("Asia/Kolkata"))
            if not 555 <= local.hour * 60 + local.minute < 930:
                return None
        volumes = window[-cfg.volume_length:]
        if cfg.use_volume and (len(volumes) < cfg.volume_length
                               or candle.volume <= sum(b.volume for b in volumes) / cfg.volume_length):
            return None
        if cfg.setup == "Breakout":
            long_trigger = old_upper is not None and close > upper and previous.close <= old_upper
            short_trigger = old_lower is not None and close < lower and previous.close >= old_lower
        else:
            long_trigger = close > fast and previous.close <= old_ema[0]
            short_trigger = close < fast and previous.close >= old_ema[0]
        long = (cfg.direction != "Short only" and bull and long_trigger
                and rsi >= cfg.rsi_long and adx >= cfg.adx_min and plus_di > minus_di
                and (not cfg.use_vwap or vwap is not None and close > vwap))
        short = (cfg.direction != "Long only" and bear and short_trigger
                 and rsi <= cfg.rsi_short and adx >= cfg.adx_min and minus_di > plus_di
                 and (not cfg.use_vwap or vwap is not None and close < vwap))
        if not (long or short):
            return None
        side = 1 if long else -1
        stop = self.tick_round(close - side * atr * cfg.atr_multiple)
        distance = abs(close - stop)
        targets = tuple(self.tick_round(close + side * distance * ratio) for ratio in cfg.targets)
        self.active = Signal(side, candle.start, close, stop, targets)
        self.last_signal = self.index
        return Event("LONG" if long else "SHORT", candle.start, self.active, close)

    def evaluate_exit(self, candle):
        signal = self.active
        if candle.start <= signal.time:
            return None
        target = signal.targets[self.config.effective_exit_target - 1]
        is_long = signal.side == 1
        stop_touched = candle.low <= signal.stop if is_long else candle.high >= signal.stop
        target_touched = candle.high >= target if is_long else candle.low <= target
        if stop_touched:
            state, price = "STOP LOSS", signal.stop
        elif target_touched:
            state, price = "TARGET HIT", target
        elif self.config.effective_follow_through and candle.start == signal.time + candle.interval:
            if (candle.close - signal.price) * signal.side > 0:
                return Event("CONFIRMED", candle.start, signal, candle.close)
            state, price = "EARLY EXIT", candle.close
        else:
            return None
        self.active = None
        return Event(state, candle.start, signal, price)
