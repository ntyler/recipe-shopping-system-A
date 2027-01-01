"""Compare January–June or July–December with the preceding six months."""
from . import spending_periods

PREFERENCE = "semiannual_spending"
TITLE = "AI Pantry | Semiannual spending"
DEFAULT = {"hour": 12, "timezone": "UTC"}
MONTHS = 6


def summary(data, plans, day):
    return spending_periods.summary(data, plans, *spending_periods.periods(day, MONTHS))


def build(day):
    return spending_periods.build(day, MONTHS)
