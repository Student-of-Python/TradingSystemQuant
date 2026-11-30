'''
src/data/market_hours.py

Regular US stock market hours: weekdays, 9:30 am to 4:00 pm New York time.
Stdlib only. Does NOT know holidays or half days yet -- the trading calendar
(count-based start dates, see the session notes) will replace this.
'''
from datetime import datetime, time
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
OPEN = time(9, 30)
CLOSE = time(16, 0)


def regular_hours(moment: datetime) -> bool:
    '''True if a timezone-aware moment falls inside a regular weekday session'''
    local = moment.astimezone(NEW_YORK)    # handles EST/EDT switches
    return local.weekday() < 5 and OPEN <= local.time() < CLOSE
