"""Compare two completed 14-day periods and show the current month's budget pace."""
from . import spending_periods


PREFERENCE = "biweekly_spending"
TITLE = "AI Pantry | Biweekly spending"
DEFAULT = {"weekday": 0, "hour": 9, "timezone": "UTC"}
DAYS = 14


def summary(data, plans, day):
    return spending_periods.recent_summary(data, plans, day, days=DAYS)


def build(day):
    return spending_periods.build_recent(day, days=DAYS)
