"""Today's spending so far versus yesterday, using the recipient's local date."""
from . import spending_periods

PREFERENCE = "daily_spending"
TITLE = "AI Pantry | Daily spending"
DEFAULT = {"hour": 20, "timezone": "UTC"}


def summary(data, plans, day):
    return spending_periods.recent_summary(data, plans, day, days=1)


def build(day):
    return spending_periods.build_recent(day, days=1)
