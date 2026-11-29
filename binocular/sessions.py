"""Strategy calendar and evidence-based venue availability."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
TOKYO = ZoneInfo("Asia/Tokyo")
NEW_YORK = ZoneInfo("America/New_York")


class SessionCalendar:
    def __init__(self, config):
        self.config = config

    def schedule(self, stamp):
        instant = datetime.fromtimestamp(stamp / 1000, timezone.utc)
        tokyo = instant.astimezone(TOKYO)
        new_york = instant.astimezone(NEW_YORK)
        local = self.config.local(stamp)
        day = local.date()
        windows = []
        skipped = None
        for offset in range(3):
            candidate = day + timedelta(days=offset)
            try:
                windows.append(self.config.bounds(candidate))
            except ValueError as error:
                if offset == 0:
                    skipped = str(error)
        def next_event(select):
            return next((value for bounds in windows if (value := select(bounds)) >= stamp), None)
        return dict(
            next_observation=next_event(lambda bounds: bounds[0]),
            next_profile=next_event(lambda bounds: self.config.evaluation_start(bounds)),
            next_signal=next_event(self.config.evaluation_start),
            local_date=day.isoformat(),
            current_session="Asian experiment" if self.config.morning_reversal else "New York experiment",
            skipped=skipped, weekend=local.weekday() >= 5, display_timezone=IST.key,
            ist=instant.astimezone(IST).isoformat(),
            reference_markets=[
                dict(name="Osaka gold futures daytime", local=tokyo.isoformat(),
                     regular_hours="08:45–15:45 JST", regular_window=tokyo.weekday() < 5 and
                     time(8, 45) <= tokyo.time() < time(15, 45)),
                dict(name="CME Globex gold futures", local=new_york.isoformat(),
                     regular_hours="18:00–17:00 ET, Sunday evening through Friday afternoon",
                     regular_window=((new_york.weekday() in (6, 0, 1, 2, 3) and new_york.time() >= time(18)) or
                                     (new_york.weekday() < 5 and new_york.time() < time(17)))),
            ],
        )


class MarketAvailabilityService:
    @staticmethod
    def status(exchange_now, cursor, width, error):
        # A strategy's calendar window and the venue's ability to trade are separate.
        if error:
            return {"status": "Data degraded", "reason": error}
        if exchange_now is not None and cursor and 0 <= exchange_now - cursor < 2*width:
            return {"status": "Recent completed candles", "reason": "Verified against the BingX clock"}
        return {"status": "Unverified", "reason": "No recent verified completed candle. Venue closure is unknown."}
