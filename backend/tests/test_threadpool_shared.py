"""Tests for the process-wide, bounded shared ThreadPoolExecutor.

The dashboard and the semester service used to create a fresh executor on
every request (up to five per forecast request), which exhausts threads and
memory under load. These tests lock in that a single executor is created
lazily, reused by every caller, and never shut down per request.
"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import get_current_user_id
from app.core.database import get_user_db
from app.main import app
from app.services import semester

USER_ID = "55555555-5555-5555-5555-555555555555"
SEMESTER_ID = "a0000000-0000-0000-0000-000000000001"
SUBJECT_ID = "subj-math-001"


class _FakeQuery:
    """Minimal PostgREST stand-in with eq/lte/gte filtering."""

    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._eq = {}
        self._ranges = []

    def select(self, *args):
        return self

    def eq(self, key, value):
        self._eq[key] = value
        return self

    def lte(self, key, value):
        self._ranges.append((key, "lte", value))
        return self

    def gte(self, key, value):
        self._ranges.append((key, "gte", value))
        return self

    def limit(self, *a, **kw):
        return self

    def execute(self):
        rows = self._db.store.get(self._table, [])

        def matches(row):
            if any(row.get(k) != v for k, v in self._eq.items()):
                return False
            for key, op, value in self._ranges:
                actual = row.get(key)
                if actual is None:
                    return False
                if op == "lte" and actual > value:
                    return False
                if op == "gte" and actual < value:
                    return False
            return True

        return SimpleNamespace(data=[dict(r) for r in rows if matches(r)])


class _FakeDB:
    def __init__(self, store=None):
        self.store = store or {}

    def table(self, name):
        return _FakeQuery(self, name)


def _seed_store():
    return {
        "semester_config": [{
            "id": SEMESTER_ID,
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
        }],
        "users": [{
            "id": USER_ID,
            "email": "test@example.com",
            "name": "Test User",
            "section": "A",
            "batch": None,
            "attendance_target": 85,
            "onboarded": True,
            "semester_id": SEMESTER_ID,
        }],
        "subjects": [{
            "id": SUBJECT_ID,
            "semester_id": SEMESTER_ID,
            "name": "Math",
            "is_lab": False,
        }],
    }


def _executor_factory(created):
    real_cls = ThreadPoolExecutor

    def factory(*args, **kwargs):
        executor = real_cls(*args, **kwargs)
        created.append(executor)
        return executor

    return factory


def test_get_executor_is_lazy_singleton_and_bounded():
    """get_executor() constructs one bounded pool on first use, then reuses it."""
    semester.reset_executor_for_tests()
    try:
        with patch.object(
            semester, "ThreadPoolExecutor", wraps=ThreadPoolExecutor
        ) as constructor:
            assert constructor.call_count == 0  # lazy: nothing built yet
            first = semester.get_executor()
            second = semester.get_executor()

            assert first is second
            assert constructor.call_count == 1
            max_workers = constructor.call_args.kwargs["max_workers"]
            assert 5 <= max_workers <= 8  # covers the 5-way fan-out, still bounded
    finally:
        semester.reset_executor_for_tests()


def test_service_calls_reuse_executor_without_shutdown():
    """All semester-service call sites share one pool; none shuts it down."""
    semester.reset_executor_for_tests()
    created = []
    db = _FakeDB(_seed_store())
    semester.invalidate_semester_cache()
    try:
        with patch.object(
            semester,
            "ThreadPoolExecutor",
            side_effect=_executor_factory(created),
        ) as constructor:
            semester.load_attendance_totals(db, USER_ID, [SUBJECT_ID])
            semester.load_attendance_totals_and_today_status(
                db, USER_ID, [SUBJECT_ID], "2026-01-05"
            )
            semester.load_semester_context(db, SEMESTER_ID)

            assert constructor.call_count == 1
            executor = created[0]
            assert semester.get_executor() is executor

            with patch.object(executor, "shutdown") as shutdown_spy:
                semester.load_attendance_totals(db, USER_ID, [SUBJECT_ID])
                semester.load_attendance_totals_and_today_status(
                    db, USER_ID, [SUBJECT_ID], "2026-01-05"
                )
                semester.invalidate_semester_cache()
                semester.load_semester_context(db, SEMESTER_ID)
                assert shutdown_spy.call_count == 0
    finally:
        semester.invalidate_semester_cache()
        semester.reset_executor_for_tests()


def test_dashboard_requests_reuse_executor_without_shutdown():
    """Repeated dashboard requests do not create or shut down executors."""
    semester.reset_executor_for_tests()
    created = []
    db = _FakeDB(_seed_store())
    semester.invalidate_semester_cache()
    app.dependency_overrides[get_current_user_id] = lambda: USER_ID
    app.dependency_overrides[get_user_db] = lambda: db
    try:
        with patch.object(
            semester,
            "ThreadPoolExecutor",
            side_effect=_executor_factory(created),
        ) as constructor:
            client = TestClient(app)
            for _ in range(2):
                response = client.get(
                    "/api/dashboard", headers={"Authorization": "Bearer x"}
                )
                assert response.status_code == 200, response.text

            assert constructor.call_count == 1
            executor = created[0]
            assert semester.get_executor() is executor

            with patch.object(executor, "shutdown") as shutdown_spy:
                response = client.get(
                    "/api/dashboard", headers={"Authorization": "Bearer x"}
                )
                assert response.status_code == 200, response.text
                assert shutdown_spy.call_count == 0
    finally:
        app.dependency_overrides.clear()
        semester.invalidate_semester_cache()
        semester.reset_executor_for_tests()
