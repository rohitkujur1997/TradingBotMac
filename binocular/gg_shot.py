"""GG-SHOT Dev Mode signal model, adapted from the user-supplied Pine source."""

from collections import deque
from statistics import mean, pstdev

from .strategy import Event, RMA, Signal


class GGShot:
    def __init__(self, config):
        self.closes = deque(maxlen=config.gg_sensitivity)
        self.gains = RMA(7)
        self.losses = RMA(7)
        self.atr = RMA(14)
        self.previous = None
        self.trend_line = None
        self.direction = 0
        self.last_long_atr = None

    def update(self, engine, candle):
        config = engine.config
        close = candle.close
        previous = self.previous
        self.previous = close
        self.closes.append(close)
        true_range = candle.high - candle.low
        rsi = None
        if previous is not None:
            change = close - previous
            gain = self.gains.update(max(0, change))
            loss = self.losses.update(max(0, -change))
            true_range = max(true_range, abs(candle.high - previous), abs(candle.low - previous))
            if gain is not None and loss is not None:
                rsi = int((100 * gain / (gain + loss) if gain + loss else 100) * 100) / 100
        atr = self.atr.update(true_range)
        reversal = 0
        if len(self.closes) == self.closes.maxlen:
            center = mean(self.closes)
            width = pstdev(self.closes) * config.gg_offset
            old_line = self.trend_line
            if close > center + width:
                self.trend_line = candle.low if old_line is None else max(old_line, candle.low)
            elif close < center - width:
                self.trend_line = candle.high if old_line is None else min(old_line, candle.high)
            if old_line is not None and self.trend_line != old_line:
                direction = 1 if self.trend_line > old_line else -1
                if self.direction == -direction:
                    reversal = direction
                self.direction = direction
        engine.indicators.update(rsi=rsi, atr=atr, gg_trend_line=self.trend_line,
                                 trend={1: "Bullish", -1: "Bearish", 0: "Mixed"}[self.direction])
        permitted = (reversal == 1 and config.direction != "Short only"
                     or reversal == -1 and config.direction != "Long only")
        if permitted and reversal == 1 and rsi is not None and rsi > 0:
            self.last_long_atr = atr
        if engine.active:
            event = engine.evaluate_exit(candle)
            if event is None and reversal == -engine.active.side:
                event = Event("REVERSAL", candle.start, engine.active, close)
                engine.active = None
            return event
        if not permitted or rsi is None or rsi <= 0:
            return None
        # The supplied Pine script anchors ATR-based short levels to its last buy.
        reference_atr = atr if reversal == 1 else self.last_long_atr
        if config.gg_level_mode == "Percentage":
            stop_distance = close * .02
            target_distances = (close * ratio for ratio in (.03, .05, .07, .08))
        elif reference_atr is not None and reference_atr > 0:
            stop_distance = reference_atr * 6
            target_distances = (reference_atr * ratio for ratio in (1.5, 3, 5, 9))
        else:
            return None
        if stop_distance < config.tick:
            return None
        stop = engine.tick_round(close - reversal * stop_distance)
        targets = tuple(engine.tick_round(close + reversal * distance) for distance in target_distances)
        if stop <= 0 or min(targets) <= 0:
            return None
        engine.active = Signal(reversal, candle.start, close, stop, targets)
        return Event("LONG" if reversal == 1 else "SHORT", candle.start, engine.active, close)
