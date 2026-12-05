"""Typed dependency failures shared by services and routes.

The API must never turn a failed database read into an empty result. A
legitimate empty result and a failed request are different facts, and the
attendance engine's advice is only safe when every input was actually read.

``DependencyError`` is raised by the database boundary and translated to an
HTTP response by the application exception handler:

  * 503 — the dependency is temporarily unavailable (timeout, connection
    failure, upstream 5xx/429). The client may retry.
  * 500 — the dependency answered, but the answer is incompatible with this
    release (missing column/table, permission error). Retrying will not help;
    the deployment/schema must be fixed.

The exception message is for server logs only. ``public_detail`` is the fixed,
non-sensitive text returned to clients.
"""

from __future__ import annotations


class DependencyError(Exception):
    """A required dependency could not serve a request."""

    status_code: int = 503
    public_detail: str = "A required service is temporarily unavailable. Please retry."
    retryable: bool = True

    def __init__(self, operation: str, *, cause: BaseException | None = None):
        self.operation = operation
        self.cause = cause
        super().__init__(f"{operation}: {type(cause).__name__ if cause else 'unknown'}")

    def __str__(self) -> str:  # never include the cause text in logs by default
        return f"{self.operation} failed ({type(self.cause).__name__ if self.cause else 'unknown'})"


class DependencyUnavailable(DependencyError):
    """Transient dependency failure — safe to retry."""

    status_code = 503
    public_detail = "A required service is temporarily unavailable. Please retry."
    retryable = True


class DependencyIncompatible(DependencyError):
    """The dependency is reachable but its schema/permissions do not match."""

    status_code = 500
    public_detail = "The service is temporarily misconfigured. Please try again later."
    retryable = False


class AmbiguousWriteError(DependencyError):
    """A write may have committed even though its response was lost.

    Callers must reconcile authoritative server state before retrying. This
    is deliberately distinct from a rejected write (4xx), which definitely
    did not change data.
    """

    status_code = 503
    public_detail = "The result of your change could not be confirmed. Refreshing the latest state."
    retryable = False
