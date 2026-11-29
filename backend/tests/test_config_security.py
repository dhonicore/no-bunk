"""CORS configuration validation tests (fail closed on wildcard origins)."""

import pytest

from app.core.config import CORS_ALLOWED_HEADERS, CORS_ALLOWED_METHODS, Settings
from app.main import create_app


def test_wildcard_origin_rejected():
    with pytest.raises(ValueError, match="cannot contain"):
        Settings(cors_origins="*").cors_origin_list


def test_wildcard_inside_origin_rejected():
    with pytest.raises(ValueError, match="cannot contain"):
        Settings(cors_origins="https://*.example.com").cors_origin_list


def test_relative_or_path_origin_rejected():
    with pytest.raises(ValueError, match="absolute http"):
        Settings(cors_origins="example.com").cors_origin_list
    with pytest.raises(ValueError, match="without path"):
        Settings(cors_origins="https://app.example.com/dashboard").cors_origin_list


def test_explicit_origins_parsed():
    settings = Settings(cors_origins="https://app.example.com, https://www.example.com")
    assert settings.cors_origin_list == [
        "https://app.example.com", "https://www.example.com"
    ]


def test_dev_defaults_are_localhost_only():
    assert Settings().cors_origin_list == [
        "http://localhost:5173", "http://localhost:5174"
    ]


def test_methods_and_headers_are_enumerated():
    settings = Settings()
    assert settings.cors_methods == CORS_ALLOWED_METHODS
    assert settings.cors_headers == CORS_ALLOWED_HEADERS
    assert "*" not in settings.cors_methods
    assert "*" not in settings.cors_headers


def test_no_shared_secret_auth_fields_exist():
    """The HS256 compatibility path was removed, not merely disabled."""
    fields = set(Settings.model_fields)
    assert "allow_legacy_hs256" not in fields
    assert "supabase_jwt_secret" not in fields


def test_app_uses_validated_cors_settings(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.com")
    get_settings.cache_clear()
    try:
        app = create_app()
        cors = next(m for m in app.user_middleware if m.cls.__name__ == "CORSMiddleware")
        assert cors.kwargs["allow_origins"] == ["https://app.example.com"]
        assert cors.kwargs["allow_methods"] == CORS_ALLOWED_METHODS
        assert cors.kwargs["allow_headers"] == CORS_ALLOWED_HEADERS
        assert cors.kwargs["allow_credentials"] is True
    finally:
        get_settings.cache_clear()
