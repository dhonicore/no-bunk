"""Request-size and field-length bounds for expensive endpoints (M1)."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_oversized_request_body_rejected_before_parsing():
    response = client.post(
        "/api/attendance/record/bulk",
        content=b'{"records":' + b'"x" * ' + b'A' * 70_000 + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_oversized_subject_id_rejected_by_model_validation():
    from app.models.attendance import AttendanceRecordCreate
    from pydantic import ValidationError

    try:
        AttendanceRecordCreate(subject_id="x" * 65, date="2026-01-01", status="present")
    except ValidationError:
        return
    raise AssertionError("oversized subject_id was accepted")
