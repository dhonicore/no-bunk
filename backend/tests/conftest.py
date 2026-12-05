"""Shared test isolation for process-level caches."""

import pytest

from app.routes.attendance import reset_session_index_capability


@pytest.fixture(autouse=True)
def _reset_attendance_schema_capability():
    """Keep the pre/post-migration capability probe isolated per test."""
    reset_session_index_capability()
    yield
    reset_session_index_capability()
