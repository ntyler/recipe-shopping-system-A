"""Calendar-year grocery recap with the previous year for comparison."""
from . import spending_periods

PREFERENCE = "yearly_spending"
TITLE = "AI Pantry | Yearly spending"
DEFAULT = {"hour": 10, "timezone": "UTC"}
MONTHS = 12


def summary(data, plans, day):
    return spending_periods.summary(data, plans, *spending_periods.periods(day, MONTHS))


def build(day):
    return spending_periods.build(day, MONTHS)
