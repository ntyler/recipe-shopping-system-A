"""Calendar-quarter grocery recap with the previous quarter for comparison."""
from . import spending_periods

PREFERENCE = "quarterly_spending"
TITLE = "AI Pantry | Quarterly spending"
DEFAULT = {"hour": 11, "timezone": "UTC"}
MONTHS = 3


def summary(data, plans, day):
    return spending_periods.summary(data, plans, *spending_periods.periods(day, MONTHS))


def build(day):
    return spending_periods.build(day, MONTHS)
