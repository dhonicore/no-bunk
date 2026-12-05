"""DB boundary retry/idempotency policy regressions."""

import httpx
import pytest

from app.core import db_ops
from app.core.errors import AmbiguousWriteError, DependencyIncompatible, DependencyUnavailable


class _APIError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


def test_read_retries_transient_failure_then_succeeds():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("down")
        return "ok"

    assert db_ops.read("test read", fn) == "ok"
    assert calls["n"] == 2


def test_read_does_not_retry_schema_mismatch():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise _APIError("column does not exist", code="42703")

    with pytest.raises(DependencyIncompatible):
        db_ops.read("test read", fn)
    assert calls["n"] == 1


def test_read_exhausts_bounded_attempts():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise httpx.ReadTimeout("slow")

    with pytest.raises(DependencyUnavailable):
        db_ops.read("test read", fn)
    assert calls["n"] == 2  # default db_read_attempts


def test_write_is_never_retried_and_is_ambiguous_on_transport_failure():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise httpx.ConnectError("lost response")

    with pytest.raises(AmbiguousWriteError):
        db_ops.write("test write", fn)
    assert calls["n"] == 1


def test_write_reraises_definite_rejection():
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise ValueError("validation")

    with pytest.raises(ValueError):
        db_ops.write("test write", fn)
    assert calls["n"] == 1


def test_transient_classification():
    assert db_ops.is_transient(httpx.ConnectError("x"))
    assert db_ops.is_transient(_APIError("deadlock", code="40P01"))
    assert not db_ops.is_transient(_APIError("missing column", code="42703"))
    assert not db_ops.is_transient(ValueError("bad input"))
