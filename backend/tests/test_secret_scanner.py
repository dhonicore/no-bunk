"""Regression tests for the fail-closed secret scanner."""

from __future__ import annotations

import subprocess

import pytest

from scripts import scan_secrets

FAKE_SECRET = "sb_secret_" + "A" * 30
FAKE_JWT = "eyJ" + "A" * 16 + "." + "B" * 16 + "." + "C" * 16
FAKE_ENTROPY_SECRET = "aB3xK9mQ2pL7vN4rT6wY8zC1dF5gH0j"


def _git(root, *args):
    subprocess.run(
        ["git", "-c", "user.email=test@example.invalid", "-c", "user.name=test", *args],
        cwd=root, check=True, capture_output=True, text=True,
    )


@pytest.fixture
def repo(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text(".env\n")
    (tmp_path / "README.md").write_text("# test\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "init")
    monkeypatch.setattr(scan_secrets, "ROOT", tmp_path)
    return tmp_path


def test_detects_secret_in_gitignored_env(repo):
    (repo / ".env").write_text(f"SUPABASE_SERVICE_ROLE_KEY={FAKE_SECRET}\n")
    findings = scan_secrets.scan()
    assert any("Supabase service-role/secret key" in f for f in findings)
    assert all(FAKE_SECRET not in f for f in findings)


def test_detects_secret_removed_from_history(repo):
    secret_file = repo / "old-config.txt"
    secret_file.write_text(f"TOKEN={FAKE_SECRET}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add secret")
    secret_file.unlink()
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "remove secret")
    findings = scan_secrets.scan()
    assert any("git history" in f for f in findings)
    assert all(FAKE_SECRET not in f for f in findings)


def test_deleted_jwt_in_history_is_flagged(repo):
    token_file = repo / "legacy-token.txt"
    token_file.write_text(f"Authorization: Bearer {FAKE_JWT}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add jwt")
    token_file.unlink()
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "remove jwt")
    findings = scan_secrets.scan()
    assert any("git history" in f and "JWT" in f for f in findings)
    assert all(FAKE_JWT not in f for f in findings)


def test_deleted_high_entropy_secret_in_history_is_flagged(repo):
    secret_file = repo / "legacy-config.txt"
    secret_file.write_text(f"APP_SECRET={FAKE_ENTROPY_SECRET}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add entropy secret")
    secret_file.unlink()
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "remove entropy secret")
    findings = scan_secrets.scan()
    assert any("git history" in f and "high-entropy" in f for f in findings)
    assert all(FAKE_ENTROPY_SECRET not in f for f in findings)


def test_placeholders_are_not_flagged(repo):
    (repo / ".env").write_text(
        "SUPABASE_SERVICE_ROLE_KEY=your_service_role_key\n"
        "SUPABASE_KEY=sb_publishable_example\n"
    )
    assert scan_secrets.scan() == []


def test_detects_secret_in_untracked_non_sensitive_file(repo):
    """A secret in a brand-new, unstaged source file must not be invisible."""
    (repo / "new_module.py").write_text(f"TOKEN = '{FAKE_SECRET}'\n")
    findings = scan_secrets.scan()
    assert any("new_module.py:1" in f for f in findings)
    assert all(FAKE_SECRET not in f for f in findings)


def test_detects_secret_staged_then_removed_from_disk(repo):
    """Staged blob contents are scanned even after the disk copy is cleaned."""
    staged = repo / "staged.py"
    staged.write_text(f"TOKEN = '{FAKE_SECRET}'\n")
    _git(repo, "add", "staged.py")
    staged.write_text("TOKEN = 'clean'\n")
    findings = scan_secrets.scan()
    assert any("<staged> staged.py" in f for f in findings)
    assert all(FAKE_SECRET not in f for f in findings)


def test_scan_fails_closed_when_git_is_unavailable(repo, monkeypatch):
    def _boom(*args, **kwargs):
        raise FileNotFoundError("git not installed")

    monkeypatch.setattr(scan_secrets.subprocess, "run", _boom)
    with pytest.raises(scan_secrets.ScannerError):
        scan_secrets.scan()


def test_history_finding_includes_real_file_path(repo):
    secret_file = repo / "old-config.txt"
    secret_file.write_text(f"TOKEN={FAKE_SECRET}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add secret")
    secret_file.unlink()
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "remove secret")
    findings = scan_secrets.scan()
    assert any("git history" in f and "old-config.txt:" in f for f in findings)


def test_detects_aws_access_key_id(repo):
    aws = "AKIA" + "A" * 16
    (repo / "config.ini").write_text(f"aws_access_key_id = {aws}\n")
    findings = scan_secrets.scan()
    assert any("AWS access key id" in f for f in findings)


def test_binary_file_is_skipped(repo):
    (repo / "blob.key").write_bytes(b"\x00\x01\x02" + FAKE_SECRET.encode())
    assert scan_secrets.scan() == []
