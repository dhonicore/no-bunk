from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import os
from app.core.config import get_settings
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

    app = FastAPI(
        title="NoBunk API",
        version="2.0.0",
        description="Attendance tracking that actually helps.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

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
        # RENDER_GIT_COMMIT is auto-injected by Render on every deploy,
        # so this always identifies the exact commit serving traffic.
        return {
            "status": "ok",
            "version": "2.0.0",
            "commit": os.environ.get("RENDER_GIT_COMMIT", "local"),
        }

    return app


app = create_app()
