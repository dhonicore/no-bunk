"""Database call boundary: classify failures and never hide them.

Every Supabase/PostgREST call in request paths goes through ``read`` or
``write``. The helpers:

  * translate transport/upstream failures into ``DependencyUnavailable``
    (HTTP 503) and schema/permission failures into ``DependencyIncompatible``
    (HTTP 500);
  * retry only transient READ failures, with bounded exponential backoff and
    jitter (writes are never retried here — attendance mutations must be
    reconciled by the caller, not blindly replayed);
  * keep the original exception chained for server logs while exposing only a
    fixed public message.

A successful query that returns zero rows is a legitimate empty result and is
returned as-is. A failed query always raises.
"""

from __future__ import annotations

import logging
import random
import time
from typing import Callable, TypeVar

import httpx

from app.core.config import get_settings
from app.core.errors import (
    AmbiguousWriteError,
    DependencyIncompatible,
    DependencyUnavailable,
)
from app.core.observability import get_request_id

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Postgres/PostgREST codes that mean "the request is incompatible with the
# deployed schema or grants" rather than "try again".
_INCOMPATIBLE_CODES = {
    "42501",   # insufficient_privilege
    "42703",   # undefined_column
    "42P01",   # undefined_table
    "42883",   # undefined_function
    "42P17",   # invalid_object_definition (bad policy/trigger)
    "PGRST100",  # query parse error
    "PGRST102",  # invalid request body
    "PGRST106",  # schema not exposed
    "PGRST108",  # filter on nonexistent column
    "PGRST116",  # singular response with multiple rows
    "PGRST200",  # relationship not found
    "PGRST202",  # function not found
    "PGRST204",  # column not found in schema cache
    "PGRST205",  # table not found in schema cache
}

# Postgres codes that are transient by definition.
_TRANSIENT_CODES = {
    "08000",  # connection_exception
    "08003",  # connection_does_not_exist
    "08006",  # connection_failure
    "40001",  # serialization_failure
    "40P01",  # deadlock_detected
    "53300",  # too_many_connections
    "57014",  # query_canceled (statement_timeout)
    "57P01",  # admin_shutdown
    "57P02",  # crash_shutdown
    "57P03",  # cannot_connect_now
}

_TRANSIENT_MARKERS = (
    "timeout",
    "timed out",
    "connection reset",
    "connection refused",
    "connection aborted",
    "temporarily unavailable",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "too many requests",
    "network",
    "eof occurred",
)


def _error_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if code is None:
        return ""
    return str(code).strip().upper()


def _error_text(exc: BaseException) -> str:
    parts = [
        str(getattr(exc, "message", "") or ""),
        str(getattr(exc, "details", "") or ""),
        str(exc),
    ]
    return " ".join(parts).lower()


def is_transient(exc: BaseException) -> bool:
    """True when retrying the same read could plausibly succeed."""
    if isinstance(exc, (httpx.RequestError, TimeoutError,
                        ConnectionError, OSError)):
        return True
    code = _error_code(exc)
    if code in _TRANSIENT_CODES:
        return True
    if code in _INCOMPATIBLE_CODES:
        return False
    text = _error_text(exc)
    return any(marker in text for marker in _TRANSIENT_MARKERS)


def is_incompatible(exc: BaseException) -> bool:
    """True when the dependency answered but this release cannot use it."""
    return _error_code(exc) in _INCOMPATIBLE_CODES


def translate(exc: BaseException, operation: str, *, write: bool = False):
    """Map a raw dependency exception to the typed API error."""
    if is_incompatible(exc):
        return DependencyIncompatible(operation, cause=exc)
    if write and not is_transient(exc):
        # A non-transient write failure is a definite rejection (constraint,
        # validation, permission). Let the route's own handling see it.
        return None
    if write:
        # Transport failure during a write: the server may have committed.
        return AmbiguousWriteError(operation, cause=exc)
    return DependencyUnavailable(operation, cause=exc)


def _backoff(attempt: int) -> float:
    settings = get_settings()
    base = max(0.0, settings.db_retry_base_delay)
    cap = max(base, settings.db_retry_max_delay)
    delay = min(cap, base * (2 ** (attempt - 1)))
    # Full jitter avoids synchronized retries across workers.
    return random.uniform(0.0, delay)


def read(operation: str, fn: Callable[[], T]) -> T:
    """Run a read, retrying only transient failures.

    ``fn`` must perform exactly one logical read (it may issue one HTTP
    request). The retry budget is bounded by settings and never applies to
    writes.
    """
    settings = get_settings()
    attempts = max(1, settings.db_read_attempts)
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - classified below
            last = exc
            if not is_transient(exc) or attempt >= attempts:
                break
            delay = _backoff(attempt)
            logger.warning(
                "transient database read failure request_id=%s operation=%s "
                "attempt=%d/%d error=%s retry_in_ms=%.0f",
                get_request_id(), operation, attempt, attempts,
                type(exc).__name__, delay * 1000,
            )
            time.sleep(delay)
    assert last is not None
    raise translate(last, operation, write=False) from last


def write(operation: str, fn: Callable[[], T]) -> T:
    """Run a write exactly once.

    Attendance writes are never retried blindly: a lost response is an
    ambiguous outcome, not a safe retry. Routes reconcile by re-reading the
    authoritative row.
    """
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - classified below
        mapped = translate(exc, operation, write=True)
        if mapped is None:
            raise
        raise mapped from exc
