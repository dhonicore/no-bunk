"""A write whose response is lost must be reported as ambiguous, not retried.

The fake table commits the row and then raises a transport timeout, modelling
a timeout-after-write. The route must return 503 (ambiguous), and a retry must
update the same row rather than insert a duplicate.
"""

from datetime import date
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from tests.test_baseline_cutoff import (
    SUBJ_MATH,
    USER_ID,
    _FakeDB,
    _FakeTable,
    _client,
    _release_client,
    _week1_store,
)


class _FailOnceTable(_FakeTable):
    def execute(self):
        if (
            self._table == "attendance_records"
            and self._insert_rows is not None
            and not self._db.failed_once
        ):
            self._db.failed_once = True
            rows = self._db.store.setdefault(self._table, [])
            for row in self._insert_rows:
                committed = dict(row)
                committed.setdefault("id", f"committed-{len(rows)}")
                rows.append(committed)
            raise httpx.ReadTimeout("response lost after commit")
        return super().execute()


class _FailOnceDB(_FakeDB):
    def __init__(self, store):
        super().__init__(store)
        self.failed_once = False

    def table(self, name):
        return _FailOnceTable(self, name)


def test_lost_write_response_is_ambiguous_and_retry_is_idempotent():
    db = _FailOnceDB(_week1_store())
    try:
        client = _client(USER_ID, db)
        with patch("app.routes.attendance.today_local", return_value=date(2026, 9, 15)):
            first = client.post(
                "/api/attendance/record",
                json={"subject_id": SUBJ_MATH, "date": "2026-09-15", "status": "present"},
            )
            assert first.status_code == 503, first.text
            assert "could not be confirmed" in first.json()["detail"].lower()
            assert len(db.store["attendance_records"]) == 1

            second = client.post(
                "/api/attendance/record",
                json={"subject_id": SUBJ_MATH, "date": "2026-09-15", "status": "absent"},
            )
            assert second.status_code == 200, second.text
            assert len(db.store["attendance_records"]) == 1
            assert db.store["attendance_records"][0]["status"] == "absent"
    finally:
        _release_client()
