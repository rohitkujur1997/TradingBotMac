from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class Candle:
    start: int
    interval: int
    open: float
    high: float
    low: float
    close: float
    volume: float

    def __post_init__(self):
        if (self.start < 0 or self.interval <= 0
                or not all(map(isfinite, (self.open, self.high, self.low, self.close, self.volume)))
                or not 0 < self.low <= min(self.open, self.close)
                or self.high < max(self.open, self.close) or self.volume < 0):
            raise ValueError("Invalid OHLCV candle")

    @property
    def end(self):
        return self.start + self.interval


def bucket_start(stamp, interval, origin=0):
    return (stamp - origin) // interval * interval + origin


def aggregate(candles, interval, exchange_time, *, origin=0):
    """Aggregate only complete UTC-aligned buckets from uniform native candles."""
    unique = {}
    for candle in candles:
        previous = unique.setdefault(candle.start, candle)
        if previous != candle:
            raise ValueError("Conflicting duplicate candle")
    rows = sorted(unique.values(), key=lambda row: row.start)
    if not rows:
        return []
    base = rows[0].interval
    if interval <= 0 or interval % base or any(
        row.interval != base or row.start % base for row in rows
    ):
        raise ValueError("Incompatible candle intervals")
    buckets = {}
    for row in rows:
        if row.end <= exchange_time:
            buckets.setdefault(bucket_start(row.start, interval, origin), []).append(row)
    return [
        Candle(start, interval, group[0].open, max(c.high for c in group),
               min(c.low for c in group), group[-1].close, sum(c.volume for c in group))
        for start, group in buckets.items()
        if start + interval <= exchange_time and len(group) == interval // base
    ]
