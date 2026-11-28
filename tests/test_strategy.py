from math import log
import unittest

from binocular.domain import Candle, aggregate
from binocular.strategy import Config, Signal, Strategy
from binocular.replay import compare


def bar(index, close=100, high=None, low=None, interval=60_000):
    return Candle(index * interval, interval, close,
                  close + 1 if high is None else high,
                  close - 1 if low is None else low, close, 10)


class StrategyTests(unittest.TestCase):
    def seeded(self, side):
        engine = Strategy()
        candle = bar(0)
        engine.update(candle, candle.end)
        engine.active = Signal(side, 0, 100, 100 - side * 5,
                               tuple(100 + side * i for i in (5, 10, 15)))
        return engine

    def test_indicator_fixture(self):
        engine = Strategy(Config(fast=2, slow=3, atr_length=2, adx_length=2, rsi_length=2))
        for i, close in enumerate([100, 103, 102, 105]):
            candle = bar(i, close)
            engine.update(candle, candle.end)
        self.assertAlmostEqual(engine.indicators["ema_fast"], 104.0)
        self.assertAlmostEqual(engine.indicators["ema_slow"], 103.375)
        self.assertAlmostEqual(engine.indicators["atr"], 3.25)
        self.assertAlmostEqual(engine.indicators["vwap"], 102.5)
        self.assertAlmostEqual(engine.indicators["rsi"], 90)
        self.assertAlmostEqual(engine.indicators["adx"], 65.0)

    def test_no_update_from_unfinished_candle(self):
        engine = self.seeded(1)
        candle = bar(1, 100)
        self.assertIsNone(engine.update(candle, candle.end - 1))
        self.assertEqual(engine.index, 0)
        self.assertEqual(engine.update(candle, candle.end).state, "EARLY EXIT")

    def test_follow_through_once_for_both_sides(self):
        for side in (1, -1):
            with self.subTest(side=side):
                engine = self.seeded(side)
                next_bar = bar(1, 100 + side)
                self.assertEqual(engine.update(next_bar, next_bar.end).state, "CONFIRMED")
                later = bar(2, 100 - side)
                self.assertIsNone(engine.update(later, later.end))
                self.assertIsNotNone(engine.active)

    def test_equal_price_fails_for_both_sides(self):
        for side in (1, -1):
            engine = self.seeded(side)
            candle = bar(1)
            self.assertEqual(engine.update(candle, candle.end).state, "EARLY EXIT")
            self.assertIsNone(engine.active)

    def test_same_bar_stop_precedes_target(self):
        for side in (1, -1):
            engine = self.seeded(side)
            candle = bar(1, high=111, low=89)
            self.assertEqual(engine.update(candle, candle.end).state, "STOP LOSS")

    def test_no_gap_can_skip_follow_through(self):
        engine = self.seeded(1)
        missing = bar(2)
        with self.assertRaisesRegex(ValueError, "Missing"):
            engine.update(missing, missing.end)
        recovered = bar(1)
        self.assertEqual(engine.update(recovered, recovered.end).state, "EARLY EXIT")

    def test_duplicate_candle_is_idempotent(self):
        engine = self.seeded(1)
        candle = bar(1, 101)
        engine.update(candle, candle.end)
        self.assertIsNone(engine.update(candle, candle.end))
        self.assertEqual(engine.index, 1)

    def test_aggregate_ignores_duplicates_gaps_and_unfinished_buckets(self):
        rows = [bar(i, 100 + i) for i in (0, 1, 2, 3, 5, 6, 7, 8)]
        candles = aggregate(rows + rows[:1], 180_000, 539_999)
        self.assertEqual(candles, [Candle(0, 180_000, 100, 103, 99, 102, 30)])

    def test_cooldown_boundary_and_closed_signal(self):
        config = Config(cooldown=8, fast=2, slow=3, use_vwap=False, use_major=False,
                        breakout=2, atr_length=2, adx_length=2, rsi_length=2)
        for gap, expected in ((7, None), (8, "LONG")):
            engine = Strategy(config)
            for i in range(10):
                candle = bar(i)
                engine.update(candle, candle.end)
            engine.last_signal = 10 - gap
            candle = bar(10, 105)
            self.assertIsNone(engine.update(candle, candle.end - 1))
            event = engine.update(candle, candle.end)
            self.assertEqual(event.state if event else None, expected)

    def test_replay_comparison_without_signals(self):
        result = compare([bar(i) for i in range(20)], Config())
        self.assertEqual(result["enabled"]["metrics"], result["disabled"]["metrics"])
        self.assertEqual(result["enabled"]["metrics"]["closed_trades"], 0)

    def test_daily_expected_move_excludes_current_daily_close(self):
        from binocular.strategy import DAY
        engine = Strategy(Config(hv_length=2))
        engine.external_daily = {0: 100, 1: 110, 2: 120, 3: 999}
        candle = Candle(3*DAY, 60_000, 100, 101, 99, 100, 10)
        engine.update(candle, candle.end)
        self.assertEqual(engine.indicators["previous_daily_close"], 120)
        self.assertAlmostEqual(engine.indicators["expected_move"], 60 * (log(1.1) - log(120 / 110)))

    def test_walk_forward_has_nonoverlapping_evaluation_windows(self):
        from binocular.replay import walk_forward
        windows = walk_forward([bar(i) for i in range(20)], Config(), windows=3)
        self.assertEqual(len(windows), 3)
        self.assertEqual(windows[0]["start"], 600_000)
        self.assertEqual(windows[-1]["end"], 1_200_000)
        self.assertEqual(windows[0]["end"], windows[1]["start"])

    def test_gg_shot_triggers_on_closed_trend_reversals_with_its_own_exits(self):
        config = Config(indicator="GG Shot", gg_sensitivity=5, gg_offset=.7,
                        gg_level_mode="Percentage")
        strategy = Strategy(config)
        prices = [100, 101, 102, 103, 104, 105, 106, 107, 106, 105, 104, 103,
                  102, 101, 100, 101, 102]
        events = []
        for index, price in enumerate(prices):
            candle = Candle(index * 60_000, 60_000, price, price + .1, price - .1, price, 10)
            self.assertIsNone(strategy.update(candle, candle.end - 1))
            event = strategy.update(candle, candle.end)
            if event:
                events.append(event)
        self.assertEqual([event.state for event in events], ["SHORT", "REVERSAL"])
        self.assertEqual(events[0].signal.time, 9 * 60_000)
        self.assertEqual(events[0].signal.stop, 107.1)
        self.assertEqual(events[0].signal.targets, (101.85, 99.75, 97.65, 96.6))
        self.assertFalse(config.effective_follow_through)
