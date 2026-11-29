"""SessionFilter compatibility interface over the Killzone calendar."""
from killzone_engine import KillZoneEngine


class SessionFilter:
    def __init__(self, calendar=None):
        self.calendar = calendar or KillZoneEngine()

    def check(self, timestamp_ms, *, context=None):
        session = context if context is not None else self.calendar.detect(timestamp_ms)
        result = {key: session[key] for key in (
            "active", "weekend", "london", "newyork", "overlap", "weekday", "hour", "enabled",
        )}
        if not result["enabled"]:
            result["active"] = result["active"] and not result["weekend"]
        return result
