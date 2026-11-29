# NoBunk frontend

React single-page app for the attendance dashboard, timetable, history, onboarding and profile. See the [root README](../README.md) for product behaviour, architecture and deployment.

## Scripts

```bash
npm ci                 # install from the committed lockfile
npm run dev            # Vite dev server on :5173, proxies /api to localhost:8000
npm test -- --run      # Vitest + Testing Library (jsdom)
npm run lint           # Oxlint
npm run build          # tsc -b && vite build -> dist/
npm run preview        # serve the built app on :4173
```

Node 22 is used in CI.

## Environment

Copy `.env.example` to `.env` (gitignored). `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` are public by design; `VITE_API_BASE` should be empty locally and set to the backend origin in production. `VITE_DEV_HOST` / `VITE_DEV_ALLOWED_HOSTS` opt in to LAN dev exposure; the default is loopback only.

## Layout

```
src/
  main.tsx, App.tsx          app bootstrap and routes
  pages/                     Login, Onboarding, Dashboard, Timetable, History, Profile, AccountIssue
  components/auth/           route guards and spinner
  components/dashboard/      today's classes, subjects overview, upcoming schedule, navigation
  components/design/         shared small UI primitives
  lib/                       API client, auth provider, Supabase client, cache, theme, sound
  __tests__/                 component and flow tests
```

`src/lib/api.ts` is the only HTTP client. `src/lib/auth.tsx` bootstraps the profile and scopes the cache to the verified user id. `src/lib/useCachedQuery.ts` handles deduplication, retry and stale-response suppression.

## Deployment security

`vercel.json` supplies the SPA rewrite and security headers. Its Content-Security-Policy allows the inline theme bootstrap in `index.html` by an exact sha256 hash; recompute that hash if the script changes, otherwise the theme will not apply in production. Details in `docs/SESSION_HARDENING.md`.
