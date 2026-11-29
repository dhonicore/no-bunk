import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
from app.core.config import get_settings
from app.core.http_security import SecurityHeadersApp
from app.core.ratelimit import RateLimitMiddleware

logger = logging.getLogger(__name__)
from app.routes import (
    users,
    subjects,
    attendance,
    dashboard,
    forecast,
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
    app = SecurityHeadersApp(
        title="NoBunk API",
        version="2.0.0",
        description="Attendance tracking that actually helps.",
        docs_url=None if docs_disabled else "/docs",
        redoc_url=None if docs_disabled else "/redoc",
        openapi_url=None if docs_disabled else "/openapi.json",
        max_body_size=settings.max_request_body_bytes,
    )

    # Middleware added last is outermost. CORS must wrap the throttler so 429
    # responses still carry the correct CORS headers for browser clients.
    app.add_middleware(RateLimitMiddleware, settings=settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=settings.cors_methods,
        allow_headers=settings.cors_headers,
    )
    if settings.enforce_https:
        app.add_middleware(HTTPSRedirectMiddleware)
    if settings.allowed_host_list:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)

    app.include_router(users.router)
    app.include_router(subjects.router)
    app.include_router(attendance.router)
    app.include_router(dashboard.router)
    app.include_router(forecast.router)
    app.include_router(semesters.router)
    app.include_router(phases.router)
    app.include_router(timetable.router)
    app.include_router(overrides.router)
    app.include_router(events.router)
    app.include_router(holidays.router)
    app.include_router(onboarding.router)
    app.include_router(upcoming.router)

    @app.get("/api/health")
    def health():
        # Deliberately minimal: no commit SHA, host, version detail, or any
        # other information useful for targeting a known vulnerable deploy.
        return {"status": "ok"}

    return app


app = create_app()
