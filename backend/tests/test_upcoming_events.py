"""Upcoming endpoint: IAT range parsing and blackout-event classification."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from app.routes.upcoming import get_upcoming

SEMESTER_ID = "sem-1"


class _Table:
    def __init__(self, rows):
        self._rows = rows

    def select(self, *args):
        return self

    def eq(self, key, value):
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def in_(self, key, values):
        return self

    def execute(self):
        return SimpleNamespace(data=[dict(r) for r in self._rows])


class _DB:
    def __init__(self, events=None, holidays=None):
        self.store = {
            "events": events or [],
            "holidays": holidays or [],
        }

    def table(self, name):
        return _Table(self.store[name])


def test_iat_end_date_parsed_like_engine_and_exhibition_is_blackout():
    db = _DB(
        events=[
            {"title": "IAT-1", "date": "2026-10-01", "category": "iat",
             "notes": "End date: 2026-10-10 (tentative)"},
            {"title": "Exhibition", "date": "2026-10-05", "category": "exhibition", "notes": ""},
            {"title": "Parents Meet", "date": "2026-10-06", "category": "parents_meet", "notes": ""},
            {"title": "Old Exam", "date": "2026-09-01", "category": "exam", "notes": ""},
        ],
        holidays=[{"date": "2026-10-07", "name": "Diwali"}],
    )
    with patch("app.routes.upcoming.get_db", return_value=db), \
         patch("app.routes.upcoming.today_local", return_value=date(2026, 9, 20)):
        items = get_upcoming(SEMESTER_ID)["items"]

    iat = next(i for i in items if i["title"] == "IAT-1")
    assert iat["end_date"] == "2026-10-10"
    assert iat["type"] == "exam"

    exhibition = next(i for i in items if i["title"] == "Exhibition")
    assert exhibition["type"] == "exam"

    parents = next(i for i in items if i["title"] == "Parents Meet")
    assert parents["type"] == "event"

    holiday = next(i for i in items if i["title"] == "Diwali")
    assert holiday["type"] == "holiday"

    assert all(i["title"] != "Old Exam" for i in items)
