# NoBunk V2 — Git & GitHub Repository Hygiene Audit

> **Audit only. Nothing was deleted, rewritten, committed or pushed.**
> Generated: 2026-12-04. Local `main` at `6c008ef`, identical to `origin/main`
> (`git rev-parse HEAD` == `git rev-parse origin/main`; `git diff --stat HEAD origin/main` empty).
> Secret values below are redacted. `scan_secrets.py` run 2026-12-04: **PASS**
> (tracked + untracked + staged + history + gitignored `.env` files).

- Tracked files: **166** (`git ls-files | wc -l`)
- Git size: **`.git` ≈ 24 MB** (`count-objects`: 1188 objects, 20.98 MiB loose+pack; largest
  historical blob ≈ 109 KB — no LFS need)
- Worktree: **≈ 299 MB**, of which ignored `frontend/node_modules/` + `frontend/dist/` dominate;
  no tracked bloat (no tracked file > 200 KB by `git cat-file -s` scan)

---

## 1. Local vs `origin/main`

| Check | Result |
|---|---|
| `git status --porcelain` | Clean except `?? NOBUNK_ARCHITECTURE.md`, `?? NOBUNK_USER_FLOW.md` (the two untracked docs under review) |
| `git log origin/main..HEAD` / `HEAD..origin/main` | Both empty — fully in sync, nothing to pull/push |
| `git diff --stat` (worktree) | Empty — no local modifications |
| Remotes | `origin  git@github.com:dhonicore/no-bunk.git` (fetch+push) — single remote, no fork confusion |
| Branches | `* main`; `remotes/origin/HEAD -> origin/main`; `remotes/origin/main`; **`remotes/origin/dhonicore-patch-1`** (stale, see §6) |

---

## 2. Tracked / untracked / ignored inventory

### 2.1 Tracked (166 files) — structure is clean

```
.github/workflows/security.yml   # sole workflow
.gitignore / README.md
backend/.env.example  backend/.gitignore  backend/.python-version
backend/README.md
backend/app/{core,models,routes,services}/**/*.py   # 13 routers, no pyc tracked
backend/docs/{CREDENTIAL_ROTATION,DEPLOYMENT_CONFIG,MANUAL_merge_stale_user}.md
backend/docs/inspect_live_rls.sql
backend/migrations/000..012.sql                     # 13 files, quarantines documented
backend/scripts/{backfill_baseline_as_of,check_migrations,scan_secrets,verify_rls_policies}.py
backend/tests/*.py                                  # 30 test files + helpers
backend/requirements*.txt
docs/archive/{ARCHITECTURE_AUDIT,IMPLEMENTATION_PLAN}.md
frontend/.env.example  frontend/.gitignore  frontend/.oxlintrc.json
frontend/README.md  frontend/index.html  frontend/package.json  frontend/package-lock.json
frontend/public/favicon.svg  frontend/vercel.json  frontend/vite.config.ts
frontend/tsconfig*.json
frontend/docs/SESSION_HARDENING.md
frontend/src/**/*.{ts,tsx,css}                      # App + 6 pages + 11 components + 6 lib + types
```

Verified: `git ls-files | grep -E "\.env$|dist/|node_modules|__pycache__|\.pyc"` → **zero hits**.
No build outputs, caches, logs, screenshots, temp files or debug scripts are tracked.

### 2.2 Untracked (2 files — the only hygiene issue at root)

| File | Size | Local | GitHub | History | Purpose / evidence | Recommendation | Risk of action |
|---|---|---|---|---|---|---|---|
| `NOBUNK_ARCHITECTURE.md` | ~27 KB | Yes | No | No | Extended architecture notes, Dec-2026 code citations; overlaps `README.md` + `backend/README.md` | **ARCHIVE or TRACK**: either `git add docs/NOBUNK_ARCHITECTURE.md` + link from `README.md`, or fold unique content into `backend/docs/` and delete. Do not leave duplicated source-of-truth at root | Low — docs only; risk is drift/confusion if left untracked |
| `NOBUNK_USER_FLOW.md` | ~17 KB | Yes | No | No | Same as above (user journeys) | Same | Low |

These two files are also why `git status` shows `??`. Everything else untracked is correctly ignored (below).

### 2.3 Ignored (correctly ignored — verified with `git check-ignore -v`)

| Path | Size (approx) | Status | Recommendation |
|---|---|---|---|
| `backend/.env` (mode 600, ~843 B, live secrets) | < 1 KB | Local only, ignored by `backend/.gitignore:1` + root `.gitignore` | **KEEP ignored**. Redacted here. Never track |
| `frontend/.env` | < 1 KB | Local only, ignored | **KEEP ignored** |
| `frontend/dist/` (build output, 29 Nov) | few MB | Local only, ignored (`frontend/.gitignore:11`) | **KEEP ignored**. Rebuilt by CI/Vercel |
| `frontend/node_modules/` | ~270 MB | Local only, ignored | **KEEP ignored**. Reproducible via `package-lock.json` + `npm ci` |
| `backend/__pycache__/`, `backend/.pytest_cache/`, `**/__pycache__/` | few MB | Local only, ignored | **KEEP ignored** |

---

## 3. Files that should not be on GitHub (none found) + near-misses

| Check | Result |
|---|---|
| Build outputs / caches / logs / screenshots / tmp / debug scripts tracked | **None found** (full `git ls-files` scan above) |
| `.env` / `.pem` / `.key` / credentials tracked now or in history filenames | **None** — only `*.env.example` tracked; history filename scan for `\.env$|\.pem|\.key|secret|credential|\.log` hits only `CREDENTIAL_ROTATION.md`, `scan_secrets.py`, `test_secret_scanner.py` (the scanner itself) plus ancient `node_modules/` paths from an early commit before `node_modules` was ignored (no live secrets; dependency filenames only) |
| Real secret values in history | **None** — `scan_secrets.py` (patterns for Supabase JWTs, AWS, GCP, GitHub, Stripe, generic API keys, private-key blocks) passes on working tree + staged + full history; `git log -S "sk-"` shows only the scanner's own test vectors |
| Outdated docs / duplicate configs / abandoned implementations | `docs/archive/*` correctly superseded + labelled (see §5); `backend/.gitignore` + `frontend/.gitignore` duplicate root rules — harmless, leave unless editing gitignore anyway; `frontend/.env.example` + `backend/.env.example` placeholders only — **KEEP** |
| Obsolete scripts / configs | **None** — every script is referenced: `scan_secrets.py` + `check_migrations.py` + `pytest` in CI; `verify_rls_policies.py` in main-only preflight; `backfill_baseline_as_of.py` in rotation/backfill docs |

---

## 4. `.gitignore` audit

Root `.gitignore` covers: `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `.mypy/.ruff/.coverage`,
`htmlcov/`, `build/`, `dist/`, `.venv/`, `venv/`, `node_modules/`, npm/yarn/pnpm logs + caches,
`.env` / `.env.*` (with `!.env.example` carve-out), `*.pem/*.key/*.p12/*.pfx/*.kdbx`, `.netrc`,
`*.log`, `logs/`, `*.tmp/*.temp/*.bak/*~/*.swp`, `.DS_Store`, `Thumbs.db`, `.vscode/*`, `.idea/`.

| Gap / overlap | Severity | Recommendation |
|---|---|---|
| No gap for standard artefacts: `.env*`, keys, venv, `node_modules`, `dist`, logs, OS/editor droppings all covered; `git check-ignore` confirms `frontend/dist/index.html`, `backend/.env` ignored | — | **KEEP** |
| `backend/.gitignore` + `frontend/.gitignore` restate root rules | Cosmetic | **KEEP** (harmless; subfolder checkouts still protected). Optional **IGNORE-cleanup**: trim to folder-specific lines only |
| Missing (nice-to-have, not a leak): `.coverage.*`, `htmlcov/` covered; consider adding `*.sqlite3`, `*.db`, `pgdata/`, `supabase/.branches`, `.vercel/`, `frontend/coverage/` if those tools are ever adopted | Low | **INVESTIGATE** — add pre-emptively only when the tool lands; do not pad gitignore speculatively |
| `!.env.example` carve-outs present in root + both sub-ignores | Correct | **KEEP** — examples must stay tracked |

---

## 5. Git history — secrets, size, large files

- **Secrets:** PASS. `python backend/scripts/scan_secrets.py` → exit 0 on 2026-12-04.
  History walk (`git log --all -p`) + staged + gitignored `.env` files scanned. No `SUPABASE_*`
  live values, no JWT secrets (repo is ES256-via-JWKS by design — `core/auth.py` has no HS256 path;
  `SUPABASE_JWT_SECRET` appears only in test fixtures + rotation doc, correctly), no private keys.
- **Unusually large files:** none. Largest historical blob ≈ 109 KB (markdown); `verify-pack` top-15
  all < 110 KB. Current `git cat-file -s` scan for blobs > 200 KB → zero. Worktree giants
  (`@rolldown`, `@oxlint`, `lightningcss`, `typescript.js`, all > 1 MB) all live under ignored
  `frontend/node_modules/` — correctly untracked.
- **History size:** `.git` 24 MB for a college project is modest; no shallow-clone, filter-repo or
  LFS action needed. **KEEP** full history (migrations + RLS chain must stay replayable).

---

## 6. Branches, tags, releases, Actions

| Item | State | Recommendation |
|---|---|---|
| `origin/dhonicore-patch-1` (remote-only; local has no tracking branch) | Stale: 5 commits, tip `113768a "Clarify project purpose in README"`; `git diff origin/main..origin/dhonicore-patch-1 --stat` = 2 files (`verify_rls_policies.py` −44/+13, `test_rls_policy_verifier.py` −27/+58 — a simplification already superseded on `main`) | **INVESTIGATE then ARCHIVE**: confirm the simplification is subsumed by `main`, then delete the remote branch (`git push origin --delete dhonicore-patch-1`). Risk: low — commits remain reachable via reflog/history if ever needed; leaving it invites accidental PRs |
| Tags | None (`git tag` empty) | **KEEP** as-is (no releases cut). Optional: tag `v2.0` when Render+Vercel prod pair is verified |
| Releases | None published (API has no release artefact; deploys via Render/Vercel) | **KEEP** as-is |
| `.github/workflows/security.yml` (sole workflow) | Active, 4 jobs: `secret-scan` (full history), `backend-tests` (pytest + migration guard), `rls-policies` (main-only, `production-database` env, fail-closed without DSN), `frontend` (test/lint/build). No stale/duplicate workflows | **KEEP**. Correctly avoids handing the DB DSN to PR builds |

---

## 7. README & structure accuracy

- `README.md` (135 lines): accurate — problem statement, student flow, feature list (incl. the
  `(user,subject,date)` same-day-session limitation), stack table, architecture diagram
  (`lib/api.ts` → `core/` → Supabase), local-dev commands, env tables, test commands, deploy notes
  (Render backend, Vercel + `vercel.json` CSP hash, manual numeric migrations through `012`,
  quarantines `000/002/003/004`), security summary. Two nits:
  1. `backend/.python-version` pins **3.12.10** while README/CI claim **3.14** (README explains
     "until Render's runtime is confirmed" — **INVESTIGATE**: confirm Render runtime, then bump pin or reword docs);
  2. closing line *"this is just for my college and for my department."* — informal leftover;
     **SIMPLIFY** (reword to "Built for CMRIT ISE." or delete).
- `backend/README.md` (81 lines) + `frontend/README.md` (39 lines): consistent with root; **KEEP**.
- `backend/docs/DEPLOYMENT_CONFIG.md`: notes `render.yaml` absent (deploy env on platform) and records
  verified Vercel origin — **KEEP**. `CREDENTIAL_ROTATION.md`, `MANUAL_merge_stale_user.md`,
  `inspect_live_rls.sql` (12 read-only queries), `frontend/docs/SESSION_HARDENING.md` — all live; **KEEP**.
- `docs/archive/*`: headers correctly state "HISTORICAL — SUPERSEDED ... Do not use/act on" — **KEEP archived**.

---

## 8. Deployment / dependencies / tests / security / migrations — necessity check

| Area | Verdict |
|---|---|
| `frontend/vercel.json` (SPA rewrite + CSP/HSTS/referrer/no-sniff; CSP `sha256-…` pinned to `index.html` theme bootstrap) | **KEEP** — genuinely necessary; recompute hash if the inline script changes |
| `frontend/vite.config.ts` (loopback default, `/api→:8000` proxy, LAN opt-in, dev CSP parity, test placeholders) | **KEEP** |
| `backend/requirements.txt` pins (incl. `redis==7.4.1` for shared limiter) + `requirements-dev.txt` (`pytest`, `psycopg[binary]` for the RLS verifier) | **KEEP** — all imported; `overrides: source-map-js, undici` in frontend are security backports, keep |
| Backend tests (30 files) + frontend tests (15 files) + `test-setup.ts` | **KEEP** — they pin RLS, baseline-cutoff, session-count, cache-identity and target-sync behaviour |
| Security controls (`scan_secrets.py`, `verify_rls_policies.py`, `check_migrations.py`, ES256-only auth, per-user DB client, FORCE RLS, triggers) | **KEEP** — never file as bloat; see complexity audit §6 |
| Migrations `001,005–012` | **KEEP** — prod chain; `000,002,003,004` **KEEP quarantined** (refuse-by-default; history must stay replayable) |

---

## 9. Per-finding summary (largest first by importance)

| # | File | Size | Local / GitHub / History | Evidence | Action | Risk of removal |
|---|---|---|---|---|---|---|
| 1 | `NOBUNK_ARCHITECTURE.md` | 27 KB | Local only / No / No | `??` in status; overlaps README | **ARCHIVE or TRACK** (§2.2) | Low (docs) |
| 2 | `NOBUNK_USER_FLOW.md` | 17 KB | Local only / No / No | Same | **ARCHIVE or TRACK** | Low |
| 3 | `origin/dhonicore-patch-1` | ~2-file diff | Remote branch / No local tracking | `git branch -a`; diff stat §6 | **INVESTIGATE then delete branch** | Low (history retained) |
| 4 | `README.md:135` informal closing line | 1 line | Tracked | Read §7 | **SIMPLIFY** wording | None |
| 5 | `backend/.python-version` (3.12.10) vs docs (3.14) | 1 line | Tracked | `cat`, CI yaml | **INVESTIGATE** runtime | None (pin change needs deploy check) |
| 6 | `backend/.env`, `frontend/.env` | < 1 KB each | Local only / ignored / never tracked | `check-ignore`, `ls-files` | **KEEP ignored** | Critical if tracked — never do |
| 7 | `frontend/node_modules/`, `frontend/dist/`, `__pycache__/` | ~280 MB combined | Local only / ignored | `du`, `check-ignore` | **KEEP ignored** | High if tracked (bloat) — correctly excluded |
| 8 | Everything else tracked (161 files) | — | Tracked = GitHub = history | `git ls-files`, clean diff | **KEEP** | — |

---

## 10. Proposed clean repository structure (no code moves required)

Only change vs today: resolve the two untracked docs (pick **one**):

```text
NoBunk-v2/
├── README.md                        # KEEP (fix closing line + python-version note)
├── .gitignore                       # KEEP
├── .github/workflows/security.yml   # KEEP
├── docs/
│   ├── NOBUNK_ARCHITECTURE.md       # OPTION A: move untracked file here + link from README
│   ├── NOBUNK_USER_FLOW.md          # OPTION A: move untracked file here + link from README
│   └── archive/                     # KEEP as-is (superseded snapshots)
├── backend/
│   ├── app/                         # KEEP
│   ├── migrations/000..012.sql      # KEEP (quarantines stay)
│   ├── scripts/                     # KEEP (all 4 referenced)
│   ├── docs/                        # KEEP
│   ├── tests/                       # KEEP
│   ├── requirements*.txt .env.example README.md .python-version  # KEEP (resolve version nit)
│   └── .gitignore                   # KEEP (harmless dup)
└── frontend/
    ├── src/                         # KEEP (dead-code removal is a code change, not a repo change)
    ├── docs/SESSION_HARDENING.md     # KEEP
    ├── vercel.json vite.config.ts package.json package-lock.json  # KEEP
    └── .env.example .gitignore README.md  # KEEP
```

**Option B** (equally acceptable): `git add NOBUNK_*.md` at root + link from `README.md:133`.
Do not keep them untracked — that is the single dirt in an otherwise clean tree.

---

## 11. Consolidated actions (repo only — no history rewrites, no config changes made)

1. **Decide `NOBUNK_*.md` placement** (track under `docs/` or root) — the only untracked-file issue.
2. **Delete remote branch `dhonicore-patch-1`** after confirming its verifier simplification is subsumed.
3. **Reword `README.md` closing line; resolve `.python-version` 3.12 vs 3.14 note** (confirm Render runtime).
4. **KEEP everything else**: gitignore coverage, no tracked secrets/bloat, single active workflow,
   full migration history, archived superseded docs, all deployment/test/security artefacts.
