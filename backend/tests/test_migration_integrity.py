"""Tests for the authoritative migration inventory check (H4)."""

from __future__ import annotations

import shutil
from pathlib import Path

from scripts import check_migrations


def _copy_migrations(tmp_path: Path) -> Path:
    target = tmp_path / "migrations"
    shutil.copytree(check_migrations.MIGRATIONS, target)
    return target


def test_authoritative_inventory_is_consistent():
    assert check_migrations.check() == []


def test_missing_migration_detected(tmp_path):
    directory = _copy_migrations(tmp_path)
    (directory / "009_shared_tables_read_only.sql").unlink()
    problems = check_migrations.check(directory)
    assert any("missing migration: 009" in p for p in problems)


def test_duplicate_number_detected(tmp_path):
    directory = _copy_migrations(tmp_path)
    (directory / "013_extra_hardening.sql").write_text("BEGIN;\nCOMMIT;\n")
    problems = check_migrations.check(directory)
    assert any("unexpected migration" in p for p in problems)
    assert any("out-of-order" in p for p in problems)


def test_destructive_guard_removal_detected(tmp_path):
    directory = _copy_migrations(tmp_path)
    path = directory / "000_full_reset.sql"
    text = path.read_text().replace("current_setting('nobunk.allow_full_reset', true)", "true")
    path.write_text(text)
    problems = check_migrations.check(directory)
    assert any("000_full_reset.sql: missing fail-closed" in p for p in problems)


def test_non_transactional_production_migration_detected(tmp_path):
    directory = _copy_migrations(tmp_path)
    path = directory / "009_shared_tables_read_only.sql"
    path.write_text(path.read_text().replace("BEGIN;\n", "", 1))
    problems = check_migrations.check(directory)
    assert any("009_shared_tables_read_only.sql: missing BEGIN" in p for p in problems)


def test_final_state_reassertion_removal_detected(tmp_path):
    directory = _copy_migrations(tmp_path)
    path = directory / "012_hardening.sql"
    path.write_text(path.read_text().replace("AUTHORITATIVE production end state", "optional"))
    problems = check_migrations.check(directory)
    assert any("final-state marker" in p for p in problems)
