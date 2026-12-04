# NoBunk V2 — User Flow Audit

> Source of truth: `frontend/src/` implementation. Backend endpoints and DB rules cited where they constrain what the user can do.

> **Dec 2026 production verification (read-only audit):** the login route was render-tested live at 360/390/768/1024/1440 px — no overflow, no console errors, 49 px primary button, lab FCP 212–416 ms (1 356 ms throttled Slow-4G + 4× CPU). All mutations are optimistic (tap → same-frame feedback), so perceived latency is decoupled from the 0.3–1.5 s API calls. Authenticated screens could not be render-tested (Google login wall). Full measurements: `NOBUNK_PERFORMANCE_AUDIT.md`.

**Mental model:** NoBunk has 4 authenticated tabs (Home, Timetable, History, Profile) behind a 3-step onboarding gate. The Home tab is the whole product: hero percentage → target switcher → today's verdicts → subject budgets → upcoming week. Everything else is support (fix the past, see the week, change settings).

---

## 1. User flow diagram

```mermaid
flowchart TB
    L[Login screen<br/>pages/Login.tsx<br/>Continue with Google] -->|OAuth PKCE| B{Bootstrap<br/>lib/auth.tsx}
    B -->|no session| L
    B -->|409 email taken| AI[Account Issue<br/>pages/AccountIssue.tsx]
    B -->|no profile row| OB[Onboarding 1/3 Profile<br/>pages/Onboarding.tsx]
    B -->|onboarded=false| OB
    B -->|onboarded=true| D[Dashboard Home<br/>components/dashboard/Dashboard.tsx]
    OB -->|1. save cohort POST /onboarding/cohort| OB2[Onboarding 2/3 Sync attendance<br/>GET /onboarding/scheduled-counts]
    OB2 -->|2. enter present per subject| OB3[Onboarding 3/3 Ready summary]
    OB3 -->|3. POST /attendance/baseline then PATCH /users/me| D
    D -->|mark Present/Absent| D
    D -->|Undo| D
    D -->|switch 75/80/85| D
    D -->|Complete yesterday nudge| H[History<br/>pages/History.tsx<br/>30-day strip]
    D -->|tabs| T[Timetable<br/>pages/Timetable.tsx<br/>read-only week]
    D -->|tabs| P[Profile<br/>pages/Profile.tsx<br/>sound/theme/logout]
    H -->|tap status = undo<br/>else mark| H
    T --> D
    P -->|logout| L
```

Guards enforcing this: `components/auth/ProtectedRoute.tsx` (app shell → login / account-issue / onboarding), `GuestRoute.tsx` (login → dashboard / onboarding when already signed in), `OnboardingRoute.tsx` (onboarding ⇄ dashboard based on `user.onboarded`), `App.tsx:16-51` route table, `AppLayout.tsx` + `BottomNav.tsx` shell.

---

## 2. First-time user onboarding

**Entry:** `/login` shows only "NoBunk / Know before you bunk. / Continue with Google" (`Login.tsx:1-29` — no loading, error, or disabled state; failures surface after redirect).

**Bootstrap** (`lib/auth.tsx:111-190 `AuthProvider.onAuthStateChange`): first event must be `INITIAL_SESSION`; every event scopes the API cache to the session user id (`setCacheIdentity`) and stores the token; then `GET /api/users/me`. Backend provisions the row on first call (`routes/users.py:79-136 ensure_user_exists`: email from verified claims, name from metadata, section A / batch A2 / target 85 / latest semester). 404 → local placeholder profile; 409 (email belongs to another id) → fixed client message → `/account-issue` with Try-again (reload) + Sign-out (`AccountIssue.tsx:25-51`).

**Step 1/3 — Profile** (`Onboarding.tsx:277-395 ProfileStep`): name input, Section select (only `A`), Batch select (`A1|A2|A3`), target toggle 75/80/85. Continue calls `POST /api/onboarding/cohort` **first** (`continueFromProfile`, `:154-166` via `api.ts:setCohort`). Backend validates section/batch against actual timetable entries and rejects unknown cohorts or missing batch (`routes/onboarding.py:41-57`). Button shows "Saving…", error renders as `role=alert`.

**Step 2/3 — Sync attendance** (`:397-564 AttendanceStep`): on first entry fetches `GET /api/onboarding/scheduled-counts` (`:168-199` with cancel flag; loading card "Calculating your schedule…"). Each row: subject name, LAB badge, "`N classes scheduled`" (or "No classes scheduled yet → —" when 0), Present number input (`min 0, max scheduled`, minus signs stripped), live per-row % (`pctLabel`). Header shows live overall % + `done/total`. Validation (`validateBaseline :64-75`): empty → "Enter how many…", negative → "can't be negative", over scheduled → "Can't exceed N". Continue is **disabled** until every scheduled subject is filled and valid (`canContinue`, `:416`). Going Back then Continue re-POSTs cohort but does **not** refetch counts (stale-cohort edge until remount).

**Step 3/3 — Ready** (`:566-650 ReadyStep`): three cards — Baseline %, Attended `present/scheduled`, Target %. "Get Started" runs `completeOnboardingFlow` (`:82-113`): **`setBaselines` first** (only subjects with `scheduled>0`), **then** `patchUser({... onboarded:true})`, then `refreshProfile()`, then local `completeOnboarding()`. The order is deliberate (comment `:77-80`): a failed baseline must never leave the user flagged onboarded. Backend (`routes/attendance.py:214-322 set_baseline`) sets `as_of_date` = last class day strictly before today (same schedule engine as everything else), rejects `conducted > scheduled`, rejects cutoff moves that would orphan already-logged records, then flips `onboarded=True` only on success. Success navigates to `/dashboard` (replace).

**Assumption to know:** a baseline created today covers attendance *through yesterday's last class day* — today's sessions stay unmarked for the student to record (`services/semester.py:315-334 baseline_as_of_date`). Onboarding on/before semester start yields a cutoff of `start − 1` (covers nothing).

## 3. Returning user experience

Login → bootstrap finds `onboarded=true` → `/dashboard`. `GuestRoute` bounces signed-in users away from `/login`; `OnboardingRoute` bounces onboarded users away from `/onboarding`.

**Dashboard load** (`Dashboard.tsx:85-148`): fires 4 cached queries in parallel — `dashboard` (`GET /api/dashboard`), `today-forecast` (`GET /api/forecast/today`), `semester-forecast`, `upcoming-forecast?days=7` — plus a silent 5th (`history-day:<yesterday>`) that warms the History screen and powers the "Complete yesterday" nudge. Only dashboard + today-forecast block the screen; semester/upcoming fill in progressively. Cache: 5-minute fresh window, in-flight dedupe, 3 retries with 1s/2s/4s backoff, identity-scoped keys so user A's data can never render under user B (`lib/useCachedQuery.ts`, `lib/auth.tsx:119-136`).

**Reading the Home screen top-to-bottom** (`Dashboard.tsx:468-643`):

1. `Header` — weekday, name, `section-batch`, full date.
2. Hero — "Overall attendance" big %, status line from backend counts only: `{dangerCount} below target` (red) / `On target · N borderline` (amber) / `On track` (green); hidden when no subjects or `totalConducted=0`. Then target switcher 75/80/85 bound to the **planning goal** (`effectiveTarget = pendingTarget ?? dash.planningTarget ?? dash.target ?? user target ?? 85`, `:155-160`). When the phase floor differs from the goal the label spells it out: `"IAT 1 requires 75% · Your goal: 85%"` (`:526-530`). While saving/refetching, numbers dim (`opacity-60`) and "Updating forecast…" shows (`forecastStale`). Footer: `{present}/{conducted} attended` + `{remaining} remaining this semester`.
3. "Complete yesterday" nudge (`:570-589`) — only when yesterday had unmarked sessions (holidays/blackouts/empty excluded); deep-links to `/history?date=<yesterday>`.
4. "Today" — per-class verdict cards (see §4), or `Holiday today.` / blackout title / `No classes today. Enjoy your day off.`
5. "All subjects" (`SubjectsOverview.tsx`) — sorted danger → borderline → safe; each row: `present/conducted · remaining left`, %, planning line (`Attend X of Y remaining` / `Target out of reach` / `Can miss N more` / `No absences left` / `No attendance recorded`).
6. "Upcoming" (`UpcomingSchedule.tsx`) — next 7 days with holiday / blackout-title / `{Day} timetable` override labels.

Target switching (`handleTargetChange`, `:222-295`): optimistic highlight + 8s watchdog, `PATCH /api/users/me {attendance_target}`, confirm tick + haptic, invalidate 5 cache keys, refetch dashboard first (owns on-screen numbers) then the other three; optimism releases only when the dashboard confirms the new value (prevents highlight snap-back). Failure restores the old target + "Failed to save target."

## 4. Attendance recording and editing

**Today (dashboard cards, `TodayClassCard.tsx:36-148` + `Dashboard.tsx:297-407`):**

- Unmarked card: border reflects status × verdict (amber `Borderline`, green `safe`, red `danger`); verdict line is the backend `reason` ("Skipping drops to X% — below target Y%" or "Skipping drops to X% (target Y%)"); Present/Absent button grid.
- Tap Present/Absent → card flips immediately with "Saving…", buttons disabled (no double-submit). `POST /api/attendance/record {subject_id, date, status}`. Backend validates user enrolled, subject in semester, and — through the **same engine** as forecasts — that a real session exists for this cohort today (future dates, out-of-semester dates, holidays, off-days, unscheduled subjects all → 400), plus baseline-overlap protection and `(user, subject, date)` upsert with `session_count` (2 on double-session days). Success → confirm tick, 5-key invalidation, 4-query refetch. Failure → optimistic key dropped (revert), "Couldn't save attendance. Try again.", resync.
- Recorded card: verdict becomes a button (`Check + Present today / Absent today + Undo icon`, `aria-label Undo …`). Tapping **Undo** (`handleUndo`) does optimistic unmark ("Undoing…") → `DELETE /api/attendance/record?subject_id&date` (idempotent; lighter validation so undo survives timetable edits). Failure → "Couldn't undo. Try again."
- Optimism rules: local state wins while its key exists (a `null` value = explicit undo marker, checked with `hasOwn` not `??`); server arrivals never clear it (avoids flash-back); it clears on failure or day change.

**Past (History, `History.tsx:214-489`):**

- 30-day strip (clamped to semester start; future semesters keep a sane lower bound), `?date=` deep-link that follows links without fighting taps and keeps the URL truthful, clamp effect, per-day `useCachedQuery(history-day:<date>)` that only trusts payloads stamped with the selected date (no previous-day flash). Multi-session days are **grouped into one markable row** (`groupSessions :50-72`) because the backend stores one record per (subject, date) — separate rows would share one record and flip each other. Each group lists per-session `time–time · room` lines.
- **Tap-active-status = undo**: tapping Present on a Present row deletes the record instead of re-marking (one control per shared record). Same POST/DELETE pair, same optimism shape, same revert-on-failure. Errors: "Couldn't save attendance. Try again." / "Couldn't undo. Try again." Sessions footnote: "Sessions follow the current timetable."
- Future dates are coerced to yesterday; selecting a holiday/blackout/empty day shows the corresponding empty card (see §6).

**Timetable (`Timetable.tsx:8-108`)** is read-only: current Mon–Sun resolved week for the student's own cohort (query params can't override). No marking, no per-day verdicts — use Home/History for actions.

**Profile (`Profile.tsx:8-149`)**: Name / Email / Section-Batch cards, Sound & haptics switch (per-device, default off; tick + 12 ms vibration on successful saves only), Appearance System/Light/Dark (client-only, no API), Log Out (global sign-out + cache/identity/token reset → `/login`). Target is edited on Home, not here.

## 5. Attendance forecasting and bunk decisions

Two questions, two endpoints, one engine (`backend/app/services/attendance.py` — frontend computes nothing):

- **"Can I bunk the NEXT class?"** → `GET /api/forecast/today` (`routes/forecast.py:159-253`). Per class: after-skip fraction `P/(C+1)` compared **exactly** (`Fraction`, no float buffers) to the planning target → `can_bunk_today` + human reason. No data (`C=0`) → `can_bunk=false`, "No attendance recorded yet" (never NaN/danger). Card border/badge/reason render this directly; a recorded Present forces the card to safe-display, Absent to danger-display (the mark already happened).
- **"How much buffer do I have left?"** → `GET /api/forecast/semester` (`:37-156`). Per subject: `remaining` (sessions strictly after today → semester end, same schedule engine), `max_future_absences = floor(P+R−T(C+R))` clamped `[0,R]`, `required_remaining_attendance = ceil(T(C+R)−P)`, `attainable = required ≤ R`, `best/worst/final-if-using-budget` display percentages. Overall reuses the same math on summed totals (never an average of percentages). Batch `GET /api/forecast/upcoming?days=7` (`:256-329`) resolves the next N days' classes from one loaded context (no verdicts, one phase query).
- **Two targets, two jobs** (`services/target.py:30-52` + dashboard/forecast call sites): the active **phase floor** (e.g. IAT 1 = 75) drives eligibility (`status`, `danger_count`, hero color); the user's **planning goal** (default 85) drives every planning number (`can_bunk`, `needs`, `max_future_absences`, bunk verdicts). The UI labels both when they differ.

## 6. Loading, empty, and error states

| Screen | Loading | Empty | Error |
|---|---|---|---|
| Route guards | `Loading...` pulse (all three guards + AccountIssue) | — | conflict → `/account-issue` (fixed message, never backend detail) |
| Dashboard | Full skeleton (hero + 2 cards), `aria-busy`, `data-testid="dashboard-skeleton"`, only while dashboard/today load | holiday/blackout → title + "No classes scheduled."; no classes → "No classes today. Enjoy your day off."; no subjects → SubjectsOverview hidden; upcoming `[]` → "Nothing coming up."; zero-data hero status hidden | `Something went wrong` + message + Retry (reload) when dashboard/today fail and nothing rendered; per-action inline `role=alert` ("Couldn't save…", "Couldn't undo…", "Failed to save target…"); semester/upcoming failures are silent (sections stay skeleton/empty) |
| History | 3 skeleton cards `aria-busy "Loading sessions"` (covers fetch **and** date-mismatch) | Holiday → "Holiday / No classes to mark."; blackout → "{title} / No classes to mark."; no classes → "No sessions / Nothing scheduled for your section and batch."; override banner "{Day} timetable" | `Couldn't load this day.` + message + Retry (refetch); save/undo failures inline |
| Timetable | 3 skeleton cards `data-testid="timetable-skeleton"`; header reserves line-height for section label | Per-day: `Holiday — no attendance classes.` vs `No attendance classes.` | Raw error card, no retry |
| Onboarding | Step 2: "Calculating your schedule…"; buttons "Saving…/Saving..." disabled | 0-count subjects render "—" and are excluded from baselines | `role=alert` banners (cohort save, counts fetch — fetch error takes precedence over validation, baseline save); Continue disabled until valid |
| Profile | `Loading profile...` | "Not set" fallbacks | None (logout errors swallowed; pending shows "Signing out...") |
| Login | None (static) | — | None inline; post-redirect via guards |

Hygiene: backend detail never reaches the UI — `api.ts:31-49 STATUS_MESSAGES` maps status → fixed copy without reading the body; 409 copy is fixed client-side (`auth.tsx:72-78`). `console.error` exists only on dashboard record/undo paths; History fails silently apart from its banner.

---

## 7. Implemented vs. assumed vs. missing (user-visible)

- **Implemented:** Google login + first-login provisioning + 409 conflict screen; cohort-validated 3-step onboarding with live scheduled counts; Home hero with dual-target label; per-class bunk verdicts; optimistic present/absent + idempotent undo; yesterday nudge; 30-day editable history with grouped multi-session rows; read-only week timetable with holiday/override/blackout labels; 7-day upcoming strip; 75/80/85 target switching with stale-dimming + watchdog; sound/haptics + theme; full skeleton/empty/error coverage; back-button-safe `?date=` links.
- **Assumed product rules (not user choices):** only Section A / batches A1–A3 / targets 75-80-85 exist; baseline covers through yesterday (today is always markable); labs = 1 session; zero-data subjects show 0.0% but count as safe; phases change only the target, never the attendance window; History edits past days only (future coerced to yesterday; future records rejected 400).
- **Known gaps:** two same-day sessions of one subject share one mark (Friday Java ×2 → one Present/Absent row weighted ×2; per-slot detail impossible without a schema change — backend TODO `routes/attendance.py:360-367`); no skip path in onboarding; History cohort-change-after-load goes stale until remount; Timetable error card has no retry; Login shows no pending state during OAuth redirect; semester/upcoming partial failures are silent.
