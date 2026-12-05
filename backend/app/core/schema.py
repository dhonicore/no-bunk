"""Schema capability and readiness checks.

The API is deliberately compatible with a pre-013 database: the aggregate
attendance path only needs ``session_count`` (010/012), while per-slot writes
need ``session_index`` (013). Readiness therefore distinguishes:

  * not ready  — a required table/column is missing (HTTP 503);
  * degraded   — required schema is present, 013 is not (HTTP 200, with
                 ``per_slot_attendance: false``);
  * ready      — every capability is present (HTTP 200).

This is a capability probe, not a migration ledger. The authoritative
catalog check is ``scripts/check_schema_readiness.py`` (CI) and
``scripts/verify_rls_policies.py`` (deployed database).
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from app.core import db_ops
from app.core.errors import DependencyError, DependencyIncompatible

logger = logging.getLogger(__name__)

# Bump when a release requires a new schema object. 12 is the minimum for
# this release (session_count + 012 guard objects). 13 is optional.
REQUIRED_SCHEMA_VERSION = 12
OPTIONAL_SCHEMA_VERSION = 13

_READINESS_TTL = 30.0
_readiness_cache: tuple[float, "SchemaStatus"] | None = None
_readiness_lock = threading.Lock()
# Readiness runs on platform health checks. Probe independent columns in
# parallel so a cold Render instance pays one round trip, not five.
_probe_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="nobunk-ready")


@dataclass
class SchemaStatus:
    ready: bool
    degraded: bool
    schema_version: int
    missing_required: list[str] = field(default_factory=list)
    capabilities: dict[str, bool] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "ready": self.ready,
            "degraded": self.degraded,
            "schema_version": self.schema_version,
            "required_schema_version": REQUIRED_SCHEMA_VERSION,
            "missing_required": self.missing_required,
            "capabilities": self.capabilities,
        }


def _missing_column(exc: BaseException) -> bool:
    code = str(getattr(exc, "code", "") or "")
    text = f"{getattr(exc, 'message', '')} {exc}".lower()
    return code == "42703" or "column" in text and "does not exist" in text


def _missing_relation(exc: BaseException) -> bool:
    code = str(getattr(exc, "code", "") or "")
    text = f"{getattr(exc, 'message', '')} {exc}".lower()
    return code in ("42P01", "PGRST205") or "relation" in text and "does not exist" in text


def _probe_column(db, table: str, column: str) -> bool:
    """True when ``table.column`` is selectable; False when it is missing.

    Any other failure (timeout, permissions, missing table) is a dependency
    failure and propagates: readiness must not report "degraded" when the
    database is simply unreachable.
    """
    try:
        db_ops.read(
            f"probe {table}.{column}",
            lambda: db.table(table).select(column).limit(1).execute(),
        )
        return True
    except DependencyIncompatible as exc:
        if exc.cause is not None and (
            _missing_column(exc.cause) or _missing_relation(exc.cause)
        ):
            return False
        raise
    except DependencyError:
        raise


def _probe_capability(db, capability: str) -> bool:
    """True when 014's capability registry contains ``capability``.

    A missing table/column is the pre-014 state, not a dependency failure.
    """
    try:
        result = db_ops.read(
            f"probe capability {capability}",
            lambda: (
                db.table("schema_capabilities")
                .select("capability")
                .eq("capability", capability)
                .limit(1)
                .execute()
            ),
        )
        return bool(result.data)
    except DependencyIncompatible as exc:
        if exc.cause is not None and (
            _missing_column(exc.cause) or _missing_relation(exc.cause)
        ):
            return False
        raise
    except DependencyError:
        raise


def probe_schema(db) -> SchemaStatus:
    """Probe the deployed schema through PostgREST (read-only)."""
    required = {
        "users.semester_id": ("users", "semester_id"),
        "attendance_baselines.as_of_date": ("attendance_baselines", "as_of_date"),
        "attendance_records.session_count": ("attendance_records", "session_count"),
    }
    missing: list[str] = []
    futures = {
        _probe_pool.submit(_probe_column, db, table, column): label
        for label, (table, column) in required.items()
    }
    for future, label in futures.items():
        if not future.result():
            missing.append(label)

    slot = False
    boundary = False
    if not missing:
        slot_future = _probe_pool.submit(
            _probe_column, db, "attendance_records", "session_index"
        )
        boundary_future = _probe_pool.submit(
            _probe_capability, db, "database_boundary_rules"
        )
        slot = slot_future.result()
        boundary = boundary_future.result()

    ready = not missing
    return SchemaStatus(
        ready=ready,
        degraded=ready and (not slot or not boundary),
        schema_version=(
            14 if boundary else (OPTIONAL_SCHEMA_VERSION if slot else REQUIRED_SCHEMA_VERSION)
        ),
        missing_required=missing,
        capabilities={
            "aggregate_attendance": ready,
            "per_slot_attendance": slot,
            "database_boundary_rules": boundary,
        },
    )


def get_schema_status(db, *, force: bool = False) -> SchemaStatus:
    """Return a short-lived cached readiness result."""
    global _readiness_cache
    now = time.monotonic()
    if not force:
        with _readiness_lock:
            cached = _readiness_cache
        if cached is not None and now - cached[0] < _READINESS_TTL:
            return cached[1]
    status = probe_schema(db)
    with _readiness_lock:
        _readiness_cache = (now, status)
    return status


def reset_schema_cache() -> None:
    """Test helper: forget the cached readiness result."""
    global _readiness_cache
    with _readiness_lock:
        _readiness_cache = None
