import logging

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
from fastapi.responses import JSONResponse
from app.build_info import APP_VERSION, BUILD_SHA
from app.core.auth import get_current_user_id
from app.core.config import get_settings
from app.core.error_handling import UnhandledExceptionMiddleware
from app.core.errors import DependencyError
from app.core.deadline import RequestDeadlineMiddleware
from app.core.http_security import SecurityHeadersApp, ServerTimingMiddleware
from app.core.ratelimit import RateLimitMiddleware
from app.core.observability import RequestContextMiddleware, get_request_id
from app.core.schema import get_schema_status
from app.core.database import get_db

logger = logging.getLogger(__name__)
from app.routes import (
    users,
    subjects,
    attendance,
    dashboard,
    forecast,
    home,
    semesters,
    phases,
    timetable,
    overrides,
    events,
    holidays,
    onboarding,
    upcoming,
)


def create_app() -> FastAPI:
    settings = get_settings()

    if settings.rate_limit_enabled and settings.is_production:
        if not settings.rate_limit_redis_url:
            logger.warning(
                "Rate limiting uses a per-process in-memory bucket. This is "
                "NOT authoritative with multiple workers/replicas: set "
                "RATE_LIMIT_REDIS_URL or enforce limits at the edge proxy."
            )
        if not settings.trust_proxy_headers:
            logger.warning(
                "Rate limiting is keyed on the direct client address. Set "
                "TRUST_PROXY_HEADERS=true behind your proxy so clients are not "
                "grouped into a single bucket."
            )

    docs_disabled = settings.is_production
    if settings.sentry_dsn:
        try:
            import sentry_sdk

            def _scrub_event(event, _hint):
                # Never send credentials, cookies or request bodies to Sentry.
                request = event.get("request")
                if isinstance(request, dict):
                    request.pop("data", None)
                    request.pop("cookies", None)
                    headers = request.get("headers")
                    if isinstance(headers, dict):
                        for name in list(headers):
                            if name.lower() in {
                                "authorization", "apikey", "cookie", "set-cookie",
                            }:
                                headers.pop(name, None)
                return event

            sentry_sdk.init(
                dsn=settings.sentry_dsn,
                environment=settings.environment,
                release=BUILD_SHA or APP_VERSION,
                traces_sample_rate=0.0,
                send_default_pii=False,
                max_request_body_size="never",
                before_send=_scrub_event,
            )
        except Exception as e:
            logger.warning("Sentry init failed: %s: %s", type(e).__name__, e)
    app = SecurityHeadersApp(
        title="NoBunk API",
        version="2.0.0",
        description="Attendance tracking that actually helps.",
        docs_url=None if docs_disabled else "/docs",
        redoc_url=None if docs_disabled else "/redoc",
        openapi_url=None if docs_disabled else "/openapi.json",
        max_body_size=settings.max_request_body_bytes,
    )
    app.add_middleware(ServerTimingMiddleware, enabled=settings.server_timing_enabled)

    # Middleware added last is outermost. CORS must wrap the throttler so 429
    # responses still carry the correct CORS headers for browser clients.
    # UnhandledExceptionMiddleware sits inside CORS so its JSON 500 is also
    # decorated; otherwise browsers report a CORS failure instead of a 500.
    app.add_middleware(RateLimitMiddleware, settings=settings)
    app.add_middleware(
        RequestDeadlineMiddleware,
        timeout_seconds=settings.request_deadline_seconds,
    )
    app.add_middleware(UnhandledExceptionMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=settings.cors_methods,
        allow_headers=settings.cors_headers,
        expose_headers=["X-Request-ID"],
    )
    if settings.enforce_https:
        app.add_middleware(HTTPSRedirectMiddleware)
    if settings.allowed_host_list:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)
    # Outermost: every response (including CORS/rate-limit rejections) gets a
    # request ID and one structured access log line.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(users.router)
    app.include_router(subjects.router)
    app.include_router(attendance.router)
    app.include_router(dashboard.router)
    app.include_router(forecast.router)
    app.include_router(home.router)
    app.include_router(semesters.router)
    app.include_router(phases.router)
    app.include_router(timetable.router)
    app.include_router(overrides.router)
    app.include_router(events.router)
    app.include_router(holidays.router)
    app.include_router(onboarding.router)
    app.include_router(upcoming.router)

    @app.exception_handler(DependencyError)
    async def dependency_error_handler(request: Request, exc: DependencyError):
        # The cause is logged with its type only; the response carries a
        # fixed public message. 503 responses advertise a retry delay.
        logger.warning(
            "dependency failure request_id=%s method=%s path=%s operation=%s kind=%s cause=%s",
            get_request_id(),
            request.method,
            request.url.path,
            exc.operation,
            type(exc).__name__,
            type(exc.cause).__name__ if exc.cause else "unknown",
        )
        headers = {"Retry-After": "2"} if exc.status_code == 503 else None
        return JSONResponse(
            {"detail": exc.public_detail},
            status_code=exc.status_code,
            headers=headers,
        )

    @app.get("/api/health")
    def health():
        # Liveness only: the process is up and serving. Deliberately minimal:
        # no commit SHA, host, version detail, or any other information useful
        # for targeting a known vulnerable deploy. Readiness is /api/ready.
        return {"status": "ok"}

    @app.get("/api/ready")
    def ready():
        """Readiness: database reachable and required schema present.

        Returns 200 for ready/degraded (pre-013 is a supported rolling-deploy
        state) and 503 when a required dependency or schema object is missing.
        """
        try:
            status = get_schema_status(get_db())
        except Exception as exc:  # noqa: BLE001 - readiness must never 500
            logger.warning("readiness probe failed: %s", type(exc).__name__)
            return JSONResponse(
                {"status": "not_ready", "database": "unavailable"},
                status_code=503,
                headers={"Retry-After": "5"},
            )
        if not status.ready:
            logger.warning(
                "readiness: required schema missing: %s",
                ",".join(status.missing_required),
            )
            return JSONResponse(
                {
                    "status": "not_ready",
                    "database": "ok",
                    "schema_version": status.schema_version,
                    "required_schema_version": status.as_dict()["required_schema_version"],
                },
                status_code=503,
                headers={"Retry-After": "5"},
            )
        return {
            "status": "degraded" if status.degraded else "ready",
            "database": "ok",
            "schema_version": status.schema_version,
            "required_schema_version": status.as_dict()["required_schema_version"],
            "capabilities": status.capabilities,
        }

    @app.get("/api/version")
    def version(user_id: str = Depends(get_current_user_id)):
        # Authenticated deploy verification: compare `sha` against the commit
        # you intended to deploy (`git rev-parse HEAD`). If prod's SHA differs
        # from your local build (e.g. the BnNm3v-L vs CMj7UZkg JS-hash skew),
        # Render/Vercel is still serving a stale deploy — redeploy and re-check
        # here. Kept behind auth so the SHA is not disclosed to unauth callers.
        return {"version": APP_VERSION, "sha": BUILD_SHA}

    return app


app = create_app()
