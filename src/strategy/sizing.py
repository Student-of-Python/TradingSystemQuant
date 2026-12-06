'''Dollar sizing: turn a cash budget into whole shares at the bar price.'''
from decimal import ROUND_DOWN, Decimal


def units_for_budget(budget: Decimal | None, fallback: Decimal, price: Decimal) -> Decimal:
    '''
    If `budget` is set, return how many whole shares that notional buys at `price`.
    Otherwise return the fixed `fallback` share count.
    '''
    if budget is None or price <= 0:
        return fallback
    units = (budget / price).to_integral_value(rounding=ROUND_DOWN)
    if units < 1:
        return Decimal("1")
    return units
