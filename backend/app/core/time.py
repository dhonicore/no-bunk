"""Single source of truth for the institution's calendar day.

The app is used in India (Asia/Kolkata). A server running in UTC would see a
different calendar day between 00:00 and 05:30 IST — enough to show yesterday's
timetable, derive the wrong baseline cutoff, or let tomorrow's classes be
marked. Every "today" in the API goes through :func:`today_local`.
"""

from datetime import date as _date
from datetime import datetime as _datetime
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Asia/Kolkata")


def today_local() -> _date:
    """Current calendar day in the institution's timezone."""
    return _datetime.now(LOCAL_TZ).date()
