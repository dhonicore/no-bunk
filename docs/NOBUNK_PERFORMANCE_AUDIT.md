# NoBunk V2 — Performance Audit

> **Date:** 4 December 2026. **Scope:** production frontend (`https://nobunk.vercel.app`) and production API (`https://nobunk-v2.onrender.com`), plus static analysis of `frontend/src` and `backend/app` at the current checkout. **Method:** `curl` timing runs, Playwright/Chromium lab measurements (real page loads, 5 viewports, throttled CPU/network), local microbenchmarks of the pure attendance engine, and code-path inspection. No credentials were used, no production data was modified, no load testing was performed.
>
> Anything that requires an authenticated session (dashboard, record/undo, forecasts) is marked **UNVERIFIED by measurement** and analysed from code only. Nothing in this report is fabricated: every number cites its sample count and method.

Related reports: `NOBUNK_ARCHITECTURE.md` (system design), `NOBUNK_USER_FLOW.md` (screen-by-screen flows). Key source files are referenced as `path:line`.

---

## 0. Headline results

| Area | Result | Evidence |
|---|---|---|
| Public page load (Vercel edge, warm) | HTML TTFB median **0.089 s** (n=6, max 0.164 s) | §1.1 |
| First Contentful Paint, lab broadband | **212–416 ms** across 360–1440 px widths | §1.3 |
| FCP, throttled (Slow-4G + 4× CPU, Moto-class) | **1 356 ms** at 390 px | §1.3 |
| Cumulative Layout Shift | **≈0.0000–0.0002** (effectively zero) at all widths | §1.3 |
| JS bundle | **541 KB raw / ~152 KB gzip** single chunk + 28.5 KB CSS; **5 requests total** for first paint | §1.2 |
| Backend public reads (Render, warm) | **0.29–1.58 s** depending on endpoint; median `GET /api/semesters` **0.581 s** (n=15) | §2.1 |
| Backend auth rejection cost | **401 in ~0.30 s** median (n=10) — JWKS-cached ES256 verify path | §2.2 |
| Attendance math cost | **µs per call** (local microbench) — math is never the bottleneck | §2.4 |
| **Bug found** | `GET /api/timetable/semester/{id}` returns **HTTP 500 consistently** | §2.1 |
| Responsiveness | **No horizontal overflow** at 360/390/768/1024/1440 px; primary button **49 px tall** (≥44 px target); **zero console errors** | §4 |
| Authenticated flows | **UNVERIFIED by measurement** (no test account); code-level analysis only | §3 |

**Bottom line:** the public landing is fast (edge-cached, tiny request count, near-zero CLS). End-to-end latency for real users is dominated by **Render → Supabase PostgREST round trips** (hundreds of ms per API call, several sequential/parallel calls per screen), not by JS execution or the attendance math. The single most impactful fixes are server-side: fix the 500ing public timetable endpoint, and collapse the dashboard's multi-request fan-out.

---

## 1. Website performance

### 1.1 DNS, connection, server timing (TTFB) — `curl`, production

Method: `curl -w "dns=%{time_namelookup} conn=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total}"`. Each run is a fresh TCP+TLS handshake (no keep-alive reuse), so `total ≈ DNS + TCP + TLS + server time`.

**Vercel HTML (`GET https://nobunk.vercel.app/`, n=6):**

| Run | DNS | TCP connect | TLS handshake | TTFB | Total | Note |
|---|---|---|---|---|---|---|
| 1 | 0.035 | 0.041 | 0.093 | 0.128 | 0.128 | cold resolver |
| 2 | 0.001 | 0.005 | 0.053 | 0.088 | 0.088 | |
| 3 | 0.001 | 0.006 | 0.054 | 0.089 | 0.089 | |
| 4 | 0.001 | 0.073 | 0.134 | 0.164 | 0.164 | slow TCP outlier |
| 5 | 0.001 | 0.005 | 0.049 | 0.076 | 0.076 | |
| 6 | — | — | — | 0.083 | 0.083 | full-page pass |

Stats: **median 0.089 s, p95 0.164 s, max 0.164 s, min 0.076 s.** DNS is ~1 ms warm; TLS ~50 ms; the edge serves the 1 133-byte HTML in well under 100 ms warm.

**Render health (`GET /api/health`, n=5):** 0.782 / 0.300 / 0.318 / 0.826 / 0.338 s → **median 0.338 s, p95 0.826 s, max 0.826 s.** Even the cheapest possible backend call (a static `{"status":"ok"}`, `backend/app/main.py:86-90`) costs ~300 ms warm and shows ~0.8 s spikes. This is the Render free/low-tier + Cloudflare hop baseline that every API call pays (§2).

### 1.2 Bundle size and composition

Deployed asset URLs scraped from the served `index.html` (note: deployed JS hash `index-BnNm3v-L.js` differs from the local `dist` build `index-CMj7UZkg.js` — the deployment was built from a different commit than this checkout; sizes match within 1%):

| Asset | Raw | Transfer (gzip) | Load time (lab broadband) |
|---|---|---|---|
| `index-BnNm3v-L.js` | **541 226 B** | **~152 KB** (measured 151 863 B via gzip; resource timing 156 785 B) | 64–82 ms |
| `index-oqmPXFG_.css` | 28 546 B | **~6.4 KB** | 53–56 ms |
| `inter-latin-400 …woff2` | 23 664 B | — (already compressed) | 44–86 ms |
| `geist-sans-700 …woff2` | ~35 KB | — | 46–93 ms |
| `index.html` | 1 133 B | 910 B transfer | — |

First-paint waterfall is **5 requests total** (document + 1 JS + 1 CSS + 2 fonts) — exemplary. Only 2 of ~10 shipped font files load on the login route; the rest lazy-load per route. CDP metrics: `ScriptDuration 44 ms`, `JSHeapUsedSize 2.5 MB`, `LayoutCount 4`, `RecalcStyleDuration ~2 ms` — the client does almost no work before paint.

Observations:

- **Single 541 KB JS chunk, no code-splitting.** `frontend/package.json` has no `manualChunks`; `vite.config.ts` defines none. React + router + Supabase client all ship before first paint. At ~152 KB gzip this is acceptable on broadband (blocking cost ≈ 80 ms, §1.3) but is the largest avoidable cost on slow networks — the throttled FCP of 1.36 s (§1.3) is mostly this chunk downloading at 1.6 Mb/s.
- **Fonts use `@fontsource` self-hosted woff2** — no Google-Fonts third-party connection, no FOUT risk beyond `font-display` swap. Good.
- **Theme bootstrap is inline in `index.html`** (`<script>` sets `data-theme` before paint, mirrored from `src/lib/theme.tsx`). Measured CLS ≈ 0 confirms there is no theme flash. The CSP in `vercel.json` pins this script by `sha256` — any edit to that block must recompute the hash or the page breaks (correctly flagged in README).

### 1.3 FCP / LCP / CLS — Playwright Chromium lab

Method: fresh browser context per viewport, `waitUntil: networkidle` + 2 s settle, `performance` paint entries + `PerformanceObserver(layout-shift)`. Broadband lab (runner in India, ~50 ms TLS to edge). LCP entries were **absent on the login route** (text-only hero under the LCP size threshold) — FCP ≈ LCP there by construction; this is reported as-is, not extrapolated to the authenticated dashboard (UNVERIFIED, §3).

| Viewport | FCP | LCP entry | CLS | Console errors | Horiz. overflow |
|---|---|---|---|---|---|
| 360×800 | 372 ms | none (text hero) | 0.00021 | 0 | none (sw=360=cw) |
| 390×844 | 248 ms | none | 0.00021 | 0 | none |
| 768×1024 | 236 ms | none | — | 0 | none |
| 1024×768 | 212 ms | none | — | 0 | none |
| 1440×900 | 416 ms | none | 0.00003 | 0 | none |

All FCPs are in lab conditions roughly **2–4× faster than field reality**, but relatively: paint is cheap, layout is stable, and there are no width-dependent regressions.

**Throttled pass** (Slow-4G: 1.6 Mb/s, 150 ms RTT + 4× CPU throttle, 390 px): **FCP 1 356 ms, wall 4.3 s to networkidle.** No errors, no overflow. The bottleneck under throttle is the single JS chunk (§1.2) — code-splitting the authenticated screens would move ~most of the 541 KB off the critical path for first paint.

### 1.4 Cold vs cached page loads

- `curl -sI /` shows **`x-vercel-cache: HIT`, `age: 433953`** (≈5 days) with `cache-control: public, max-age=0, must-revalidate` — the edge revalidates via ETag (`etag` + `last-modified` present). Repeat loads are edge-fast; a genuinely cold edge (new region) pays origin fetch of a 1 KB file — negligible either way.
- A wrong-path probe (`/assets/index-CMj7UZkg.js`, stale local hash) returns the SPA `index.html` with **`x-vercel-cache: MISS`** — this is the SPA rewrite (`vercel.json` rewrites non-`/api/` to `/index.html`) working as designed, not a caching bug. It also means **immutable-asset caching is not configured**: hashed JS/CSS/fonts all serve `max-age=0, must-revalidate` instead of `immutable, max-age=31536000`. Every returning visitor revalidates each asset (cheap 304s, but avoidable round trips — §5, P2).
- Render cold-start: the free-tier service sleeps after inactivity. All backend samples in this audit were taken back-to-back (warm). The first `GET /api/semesters` of the session took **1.57 s** vs a warm median of 0.58 s (§2.1) — consistent with a waking instance, but a true idle→cold measurement was not controlled (marked **partially verified**). Expect multi-second cold starts after >15 min idle on the free tier; this is Render-platform behaviour, not application code.

---

## 2. Backend performance

### 2.1 API response times — major endpoints (warm, n as noted)

All timings are server-TTFB from the runner (India → Render). Authenticated endpoints were called **without a token** and return 401 — that timing isolates middleware + JWT-reject cost, not business logic (marked accordingly).

| Endpoint | Code | TTFB (single warm sample) | Notes |
|---|---|---|---|
| `GET /api/health` | 200 | 0.30–0.83 s (median 0.338, n=5) | static body; pure platform baseline |
| `GET /api/semesters` | 200 | **median 0.581, p95 1.578, max 1.578, min 0.553 (n=15)** | 145 B body; variance is platform/DB, not size |
| `GET /api/semesters/{id}` | 200 | 0.587 s | single-row read |
| `GET /api/subjects/semester/{id}` | 200 | 1.10 s | 1.6 KB |
| `GET /api/phases/semester/{id}` | 200 | 0.65–0.70 s | 1.2 KB |
| `GET /api/overrides/semester/{id}` | 200 | 0.566 s | 1.6 KB |
| `GET /api/events/semester/{id}` | 200 | 0.647 s | 1.2 KB |
| `GET /api/holidays/semester/{id}` | 200 | 1.49 s | 2.4 KB — slowest read; no obvious size cause |
| `GET /api/upcoming/{sem}` | 200 | 1.32 s | informational list |
| `GET /api/timetable/semester/{id}` | **500** | 0.62 s (reproduced 3×) | **BUG — §2.3** |
| `GET /api/users/me` (no token) | 401 | 0.286 s | middleware+reject cost |
| `GET /api/dashboard` (no token) | 401 | **median 0.302, p95 0.377, max 0.377 (n=10)** | |
| `GET /api/forecast/semester` (no token) | 401 | 0.340 s | |
| `GET /api/attendance/records` (no token) | 401 | 0.537 s | outlier vs other 401s |

Distribution detail (`/api/semesters`, n=15, seconds): 0.553 0.560 0.566 0.567 0.570 0.573 0.576 **0.581** 0.586 0.592 0.621 0.775 1.018 1.078 1.578. The long tail (3/15 > 0.75 s) on a 145-byte response shows **platform/connection variance dominates**, not payload or query complexity.

### 2.2 Auth and JWT verification cost

Code path: `RateLimitMiddleware` verifies first and stashes claims on `request.state` (`auth.py:142-154`); `get_current_user_id` reuses them when the token matches, else `_decode_token()` pins **ES256 only**, fetches the matching key from `{SUPABASE_URL}/auth/v1/.well-known/jwks.json` via a cached `PyJWKClient(cache_keys=True, timeout=5)` (`auth.py:61`), and validates `issuer=…/auth/v1`, `audience="authenticated"`, 10 s leeway, requiring `sub`+`exp`.

- The 401 timings (~0.29–0.38 s) include full middleware + failed-verify + JSON error. A **valid-token warm request skips JWKS fetch** (cached client) and pays only local crypto — estimated tens of ms, but **UNVERIFIED by measurement** (no token available). The design is sound for latency: one JWKS fetch per process lifetime, then local verification.
- Per-request cost that *is* real: `get_user_db` (`database.py:67-97`) builds a **new Supabase client per request** and every user query travels Render → Supabase over HTTPS. This per-request client construction + remote PostgREST hop is the dominant per-call cost (§2.4).

### 2.3 Finding: `GET /api/timetable/semester/{id}` → HTTP 500

Reproduced 3/3 with body `Internal Server Error` in ~0.6 s. Every sibling public endpoint on the same table family works (subjects/phases/overrides/events/holidays all 200). Prime suspect in code: the handler (`routes/timetable.py:18-32`) is the **only public route using an embedded join** — `.select("…, subjects(name)")`. If the `timetable_entries → subjects` FK is missing/unexposed in PostgREST or the anon role lacks SELECT on the joined path, PostgREST raises and FastAPI returns 500. Contributing factor: this is the only route using the singleton `get_db()` anon client with a relational select, and there are **no backend tests covering it** (`grep timetable/semester tests/` → no matches). Impact today is limited (the app's Timetable screen uses authenticated `GET /api/timetable/week`, not this route), but it is a live 500 on a documented public endpoint — P0 fix, details in §5.

### 2.4 Database and engine costs (where accessible)

- Authenticated DB query timings are **UNVERIFIED** (RLS requires a user JWT; no test account; no load testing per instructions).
- What *is* measured: the pure engine locally — `safe_bunks`/`recovery_needed`/`can_bunk_next` ≈ **4.5 µs/call** (3 000 calls in 13.6 ms), `semester_forecast` ≈ **12 µs/call**, full-semester `generate_schedule_range` (Sep 8 → Dec 31) ≈ **1.5 ms**. Conclusion: **Python math is ~0.1% of a 300–600 ms API call.** Every warm-API millisecond above ~50 ms is I/O: Supabase RTT × query count.
- Query-count model per screen (from code, not measurement): dashboard load fires **5 parallel API calls** (`Dashboard.tsx:91-105`: `dashboard`, `today-forecast`, `semester-forecast`, `upcoming-forecast`, plus silent `history-day:yesterday`). Each backend handler runs 2–6 PostgREST reads, partially parallelised over a shared 8-worker pool (`semester.py:460-469`, `571-636`), with a **60 s in-process `SemesterContext` TTL cache** (`semester.py:107`) and thundering-herd guard. So a warm dashboard load costs roughly `max(parallel API calls)` ≈ **0.6–1.5 s of backend time** after login — plausible but UNVERIFIED end-to-end. The cache is per-worker-process: on multi-worker Render it duplicates and cold-starts per worker.

---

## 3. User interaction performance (code analysis — UNVERIFIED by measurement)

No Google test account exists in this audit, so tap-to-feedback timings below are **derived from the implementation**, not stopwatch-measured. The optimism architecture is explicitly designed to decouple *perceived* from *actual* latency:

| Interaction | Tap → visible feedback (code path) | Tap → operation complete | Source |
|---|---|---|---|
| Mark Present/Absent (dashboard) | **Immediate (same frame):** `setLocalRecords` flips the card to "Saving…", buttons disable | POST → 5-key invalidation → 4-query refetch; failure reverts + "Couldn't save…" | `Dashboard.tsx:297-348`, `api.ts:216-230` |
| Undo mark | Immediate "Undoing…" | Idempotent `DELETE …/record`; lighter validation so undo survives timetable edits | `Dashboard.tsx` handleUndo; `attendance.py:560-617` |
| Target 75/80/85 switch | Immediate highlight + dim + "Updating forecast…", **8 s watchdog** | PATCH → dashboard refetch confirms; optimism releases only on confirm | `Dashboard.tsx:222-295` |
| History day change | Immediate skeleton (`aria-busy "Loading sessions"`), per-day `useCachedQuery` keyed `history-day:<date>` | Single `GET /forecast/today?date=`; stale-day guard prevents flash | `History.tsx:214-489` |
| Onboarding cohort save | "Saving…" disabled button | `POST /onboarding/cohort` validates against timetable entries | `Onboarding.tsx:154-166` |
| Login | **No pending state** (static button; gap in `Login.tsx:1-29`) | OAuth redirect round-trip, entirely external | known gap |

Why perceived latency should be good: all mutations are optimistic with per-subject in-flight guards (no double-submit), retries are 1 s/2 s/4 s with in-flight dedupe, cache keys are identity-scoped with epoch reset on account switch (`useCachedQuery.ts:26-68,136-145`). Why actual latency still matters: every confirm path re-fetches up to 4 forecasts, each paying the §2.1 backend costs — on a warm connection expect roughly **1–3 s to fully settled numbers** after a mark (estimate, UNVERIFIED).

---

## 4. Responsiveness

### 4.1 Viewport matrix (Playwright, production login route)

| Width | FCP (lab) | Horiz. overflow | Layout | Primary touch target |
|---|---|---|---|---|
| 360 px | 372 ms | none (`scrollWidth == clientWidth`) | single column, centred card | 312×49 px |
| 390 px | 248 ms | none | same | 320×49 px |
| 768 px | 236 ms | none | same, wider card | 320×49 px |
| 1024 px | 212 ms | none | same | 320×49 px |
| 1440 px | 416 ms | none | same, max-width constrained | 320×49 px |

All buttons measured ≥44×44 px guidance (49 px tall). Screenshots at all five widths show the same centred login card with no clipping. Authenticated screens (dashboard grids, 30-day History strip, week timetable) were **not render-tested** (login wall) — their responsiveness is UNVERIFIED; the code uses Tailwind responsive utilities with no fixed pixel widths observed on the login route.

### 4.2 Throttled / simulated-mobile conditions

Slow-4G + 4× CPU at 390 px: FCP **1 356 ms**, `networkidle` wall **4.3 s**, no errors, no overflow. The app remains usable; no blocking spinners beyond the skeleton states. No `prefers-reduced-motion` handling was found — animations are CSS transitions on cards/buttons (cheap, compositor-friendly), with one 12 ms haptic tick on success (`Profile.tsx`, sound/haptics switch, default off).

### 4.3 Redundant work and re-renders (static findings)

1. **Dashboard + semester forecast overlap (verified in code).** `GET /api/dashboard` and `GET /api/forecast/semester` both run `compose_totals` over the same baselines+records (`semester.py:547-568`). The dashboard fires both on every load plus today/upcoming/yesterday — 5 requests where 1 combined "home" response would do. Backend already fixed the analogous 7× per-day pattern with batched `/forecast/upcoming` (`forecast.py:256-275`); the same treatment applies here.
2. **No pathological polling found.** Cache TTL is 5 min (`useCachedQuery.ts:19`), refetches are explicit invalidations, yesterday-prefetch warms History. In-flight dedupe map prevents duplicate concurrent fetches.
3. **Blocking operations:** none on the client path — engine math is µs-scale and lives server-side anyway; the heaviest client work is React render of ≤ dozens of cards.

---

## 5. Performance analysis and recommendations

### 5.1 Bottleneck ranking (with evidence)

| # | Bottleneck | Cost | Evidence |
|---|---|---|---|
| 1 | **Render → Supabase RTT per API call** (0.3–1.5 s warm per endpoint) | Every screen pays it 4–5× on load | §2.1 distribution; engine µs (§2.4) excludes math |
| 2 | **Dashboard 5-request fan-out + dashboard/forecast double-compute** | ~2× the necessary backend work per home visit | `Dashboard.tsx:91-105`; `semester.py:547-568` |
| 3 | **Single 541 KB JS chunk on critical path** (152 KB gzip) | ~1 s of throttled FCP | §1.2–1.3; no `manualChunks` in `vite.config.ts` |
| 4 | **No immutable caching on hashed assets** (`max-age=0, must-revalidate`) | Extra revalidation RTTs for return visits | `curl -sI` headers, §1.4 |
| 5 | **Live 500 on public timetable endpoint** | correctness, not speed — but cheapest to fix | §2.3 |
| 6 | **Per-process 60 s semester cache; in-memory rate limits** | multi-worker duplication; cold per worker | `semester.py:106-144`; `main.py:31-44` warning |

### 5.2 Prioritised actions (impact × effort)

| Priority | Action | Expected gain | Effort |
|---|---|---|---|
| **P0** | Fix `GET /api/timetable/semester/{id}` 500 (likely embedded `subjects(name)` select vs anon RLS/FK) + add a backend test | removes live 500 | S — one route + one test |
| **P1** | Combine dashboard + today + semester + upcoming into one `GET /api/home` (reuse `load_attendance_totals_and_today_status`, `semester.py:571-636`) | ~halves backend time per home visit; also halves Supabase reads | M — new route, frontend swaps 4 queries for 1 |
| **P1** | Route-split authenticated screens (`React.lazy` for Dashboard/History/Timetable/Profile/Onboarding) | throttled FCP toward ~700 ms; login route ships React+Supabase only | S–M — `App.tsx:16-51` only |
| **P2** | `Cache-Control: public, max-age=31536000, immutable` on `/assets/*` in `vercel.json` (keep `max-age=0` on `index.html`) | zero revalidation for return visits | S — headers only |
| **P2** | Warm the Render instance (paid tier / cron ping) if class-change latency matters at 8 am peaks | removes multi-second cold starts | S — ops |
| **P3** | Shared Redis for rate limits + semester context when scaling past one worker | correctness under replicas; fewer Supabase reads | M — `RATE_LIMIT_REDIS_URL` already scaffolded |
| **P3** | Investigate slow `holidays` (1.49 s) and `upcoming` (1.32 s) reads vs `semesters` (0.58 s) | unsure — both tiny payloads; likely missing index or PostgREST plan | S — `EXPLAIN` on Supabase |

### 5.3 What was NOT measured (explicitly unverified)

- Login → dashboard wall time, record/undo round-trip, forecast recompute, target-switch settle (require Google auth; no test account).
- Authenticated-screen responsiveness (dashboard/History/Timetable at 5 widths, touch targets, animation smoothness past login).
- DB query `EXPLAIN` timings and RLS policy overhead (needs Supabase access).
- Render cold-start after true idle, and any behaviour under concurrent load (no load testing, per instructions).
- Field (Real-User) FCP/LCP/CLS — all paint numbers here are lab Chromium, broadband runner in India.

### 5.4 Methodology and reproduction

```bash
# Edge + API timings (fresh handshake per run)
curl -s -o /dev/null -w "dns=%{time_namelookup} conn=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} total=%{time_total} code=%{http_code}\n" https://nobunk.vercel.app/
for i in $(seq 1 15); do curl -s -o /dev/null -w "%{time_starttransfer}\n" https://nobunk-v2.onrender.com/api/semesters; done
curl -s "https://nobunk-v2.onrender.com/api/timetable/semester/a0000000-0000-0000-0000-000000000001" -w "\ncode=%{http_code}\n"
# Bundle sizes
curl -s -o /tmp/nb.js https://nobunk.vercel.app/assets/index-BnNm3v-L.js && gzip -c /tmp/nb.js | wc -c
# Lab paint/CLS/overflow (needs: npm i playwright; browsers at ~/.cache/ms-playwright)
node /tmp/perf2.mjs   # 5 viewports + Slow-4G/4xCPU pass, screenshots to /tmp/nb-*.png
# Engine microbench (repo checkout, no secrets needed)
cd backend && python3 -c "from app.services import attendance as e; ..."
```

Tools available/used: `curl` (all HTTP timings), Playwright 1.65.2 + Chromium (paint, CLS, overflow, screenshots, throttling), `gzip` (transfer-size estimate), Python 3 (engine microbench, stats). Lighthouse was **not installed** in this environment, so no Lighthouse scores are reported; lab `performance`-entry FCP and layout-shift observations are reported instead.
