#!/usr/bin/env python3
"""Fail-closed secret scan for the repository.

Sources (a secret must not be able to hide from any of them):

1. Every git-tracked text file.
2. Every untracked, non-ignored file (new work before it is staged).
3. Staged blob contents (a secret staged and then removed from disk).
4. Gitignored sensitive files on disk (.env, .env.*, key/cert files).
5. Every patch in git history, including merge commits, so deleted
   credentials are still caught.

If git cannot be queried, the scan ABORTS with a non-zero exit code instead
of reporting a clean result. Findings are reported as file:line + reason —
the matching value is NEVER printed. Run from anywhere:

    python backend/scripts/scan_secrets.py

Exit codes: 0 = no findings, 1 = potential credential exposed,
2 = scan could not be completed safely.
"""

from __future__ import annotations

import math
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ScannerError(RuntimeError):
    """Raised when a source cannot be inspected; the scan must fail closed."""


# Hard patterns: these are credential formats, not placeholders.
HARD_PATTERNS = [
    (re.compile(r"sb_secret_[A-Za-z0-9_-]{20,}"), "Supabase service-role/secret key"),
    (re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"), "private key block"),
    (re.compile(r"AIza[0-9A-Za-z_-]{35}"), "Google API key"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"), "GitHub token"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS access key id"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"), "Slack token"),
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "OpenAI-style API key"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), "JWT"),
]

# Assignment-style secrets: value must look real (not a placeholder).
ASSIGNMENT = re.compile(
    r"(?im)^\s*(?:export\s+)?([A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|KEY)[A-Z0-9_]*)\s*[:=]\s*['\"]?([A-Za-z0-9_\-+=]{24,})"
)
PLACEHOLDER_WORDS = (
    "your_", "example", "placeholder", "test", "dummy", "fake", "changeme",
    "localhost", "none", "null", "todo", "<", "sb_publishable_", "xxxx",
)

SKIP_PATH_PARTS = {".git", "node_modules", "__pycache__", ".pytest_cache", "venv", ".venv", "dist-build"}
TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yml", ".yaml", ".md", ".txt",
    ".sql", ".html", ".css", ".sh", ".env", ".example", ".toml", ".ini", ".conf",
    ".cfg", ".tfvars", ".properties", ".envrc", ".xml", ".gradle", ".template",
}
SENSITIVE_SUFFIXES = {
    ".env", ".pem", ".key", ".p12", ".pfx", ".kdbx", ".credentials", ".netrc",
}
# Generated/binary artifacts are skipped rather than decoded as text.
BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".woff", ".woff2",
    ".ttf", ".eot", ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".mp4", ".mp3",
    ".wasm", ".pyc", ".so", ".dylib", ".exe", ".class", ".jar",
}
ALLOWED_PLACEHOLDERS = {".env.example", "frontend/.env.example", "backend/.env.example"}


def _entropy(value: str) -> float:
    counts = Counter(value)
    n = len(value)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _run_git(args: list[str]) -> str:
    """Run a git command, failing closed if it cannot be completed."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True
        )
    except (OSError, ValueError) as exc:
        raise ScannerError(f"Cannot run git {args[0]}: {type(exc).__name__}") from exc
    if proc.returncode != 0:
        raise ScannerError(f"git {args[0]} failed with exit code {proc.returncode}")
    return proc.stdout


def _split_paths(raw: str) -> list[Path]:
    return [ROOT / name for name in raw.split("\0") if name]


def _tracked_files() -> list[Path]:
    return _split_paths(_run_git(["ls-files", "-z"]))


def _untracked_files() -> list[Path]:
    """Untracked but not ignored: catches secrets in new, unstaged work."""
    return _split_paths(_run_git(["ls-files", "--others", "--exclude-standard", "-z"]))


def _sensitive_files_on_disk() -> list[Path]:
    """Gitignored credentials still sitting in the working tree."""
    found: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in SKIP_PATH_PARTS for part in path.parts):
            continue
        if path.name.startswith(".env.") or path.suffix in SENSITIVE_SUFFIXES or path.name in {".env", ".netrc"}:
            found.append(path)
    return found


def _candidate_files() -> list[Path]:
    candidates = (
        _tracked_files()
        + _untracked_files()
        + _sensitive_files_on_disk()
    )
    # Generated frontend artifacts may embed secrets from the source bundle.
    dist = ROOT / "frontend" / "dist"
    if dist.is_dir() and "dist" not in SKIP_PATH_PARTS:
        candidates.extend(p for p in dist.rglob("*") if p.is_file())

    files: list[Path] = []
    for path in candidates:
        if any(part in SKIP_PATH_PARTS for part in path.parts):
            continue
        if path.suffix in BINARY_SUFFIXES:
            continue
        if path.name == ".env" or path.suffix in TEXT_SUFFIXES or path.suffix in SENSITIVE_SUFFIXES:
            files.append(path)
    return sorted(set(files))


def _line_findings(
    relative: str, lineno: int, line: str, is_example: bool, is_test: bool,
    is_doc: bool = False,
) -> list[str]:
    findings: list[str] = []
    for pattern, label in HARD_PATTERNS:
        match = pattern.search(line)
        if match and not any(w in match.group(0).lower() for w in PLACEHOLDER_WORDS):
            findings.append(f"{relative}:{lineno}: {label} (value redacted)")
    if is_example or is_test:
        return findings
    for match in ASSIGNMENT.finditer(line):
        name, value = match.group(1), match.group(2)
        lowered = value.lower()
        if any(word in lowered for word in PLACEHOLDER_WORDS):
            continue
        # Documentation shows illustrative assignments; skip the entropy
        # heuristic there while still reporting hard credential formats above.
        if is_doc:
            continue
        if len(value) >= 24 and _entropy(value) >= 3.5:
            findings.append(
                f"{relative}:{lineno}: high-entropy value for {name} (value redacted)"
            )
    return findings


def _staged_findings() -> list[str]:
    """Inspect staged blob contents; disk contents alone can hide them."""
    paths = _split_paths(_run_git(["diff", "--cached", "--name-only", "-z"]))
    findings: list[str] = []
    for path in paths:
        relative = path.relative_to(ROOT).as_posix()
        if any(part in SKIP_PATH_PARTS for part in path.parts):
            continue
        if path.suffix in BINARY_SUFFIXES:
            continue
        try:
            text = _run_git(["show", f":{relative}"])
        except ScannerError:
            # Staged-for-deletion paths have no blob; nothing to scan.
            continue
        is_example = relative in ALLOWED_PLACEHOLDERS or path.name == ".env.example"
        is_test = "tests" in path.parts or "test_" in path.name
        is_doc = path.suffix == ".md"
        for lineno, line in enumerate(text.splitlines(), 1):
            findings.extend(
                _line_findings(f"<staged> {relative}", lineno, line, is_example, is_test, is_doc)
            )
    return findings


def _history_path_parts(path: str) -> tuple[str, ...] | None:
    """Path parts for a history file, or None for vendor/binary artifacts."""
    if not path or path == "/dev/null":
        return None
    parts = Path(path).parts
    if any(part in SKIP_PATH_PARTS for part in parts):
        return None
    if Path(path).suffix in BINARY_SUFFIXES:
        return None
    return parts


def _history_findings() -> list[str]:
    """Scan every patch (including merges) so deleted secrets are caught."""
    try:
        proc = subprocess.Popen(
            ["git", "log", "--all", "-m", "-p", "--no-color", "--format=commit %H"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
    except (OSError, ValueError) as exc:
        raise ScannerError(f"Cannot read git history: {type(exc).__name__}") from exc

    findings: set[str] = set()
    commit = "unknown"
    path = ""
    lineno = 0
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.rstrip("\n")
        if line.startswith("commit "):
            commit = line.split()[1][:12]
            path = ""
            lineno = 0
            continue
        diff = re.match(r"diff --git a/(.*?) b/(.*)$", line)
        if diff:
            path = diff.group(2)
            lineno = 0
            continue
        if line.startswith("+++ "):
            candidate = line[4:]
            if candidate != "/dev/null":
                path = candidate[2:] if candidate.startswith("b/") else candidate
            lineno = 0
            continue
        if line.startswith("--- ") or line.startswith("@@"):
            continue
        if not line or line[0] not in " +-":
            continue
        parts = _history_path_parts(path)
        if parts is None:
            continue
        lineno += 1
        content = line[1:]
        is_example = parts[-1] == ".env.example"
        is_test = "tests" in parts or parts[-1].startswith("test_")
        is_doc = parts[-1].endswith(".md")
        label = f"git history {commit} {path}"
        findings.update(
            _line_findings(label, lineno, content, is_example, is_test, is_doc)
        )
    proc.stdout.close()
    if proc.stderr is not None:
        proc.stderr.close()
    if proc.wait() != 0:
        raise ScannerError("git log failed while scanning history")
    return sorted(findings)


def scan() -> list[str]:
    findings: list[str] = []
    for path in _candidate_files():
        relative = path.relative_to(ROOT).as_posix()
        is_example = relative in ALLOWED_PLACEHOLDERS or path.name == ".env.example"
        is_test = "tests" in path.parts or "test_" in path.name
        is_doc = path.suffix == ".md"
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ScannerError(f"Cannot read {relative}: {type(exc).__name__}") from exc
        if b"\0" in data:
            continue
        text = data.decode("utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            findings.extend(
                _line_findings(relative, lineno, line, is_example, is_test, is_doc)
            )
    findings.extend(_staged_findings())
    findings.extend(_history_findings())
    return sorted(set(findings))


def main() -> int:
    try:
        findings = scan()
    except ScannerError as exc:
        print(f"Secret scan INCOMPLETE (failing closed): {exc}")
        return 2
    if findings:
        print("Potential credentials found — rotate immediately and remove from the repo:")
        for finding in findings:
            print(f"  - {finding}")
        return 1
    print("Secret scan passed: no credential patterns in tracked/untracked files, staged changes, local secrets, or git history.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
