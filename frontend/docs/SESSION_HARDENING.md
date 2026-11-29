# Session storage, PKCE and CSP — applied configuration

PKCE, security headers and identity-scoped cache resets are now applied in the
code. They still require a live Google OAuth round trip in the deployed
environment to confirm the callback, refresh, logout and cross-tab flows.

## Applied configuration

- `src/lib/supabase.ts` calls `createClient(url, key, { auth: { flowType:
  "pkce", detectSessionInUrl: true, persistSession: true } })`. Sessions are
  still persisted by supabase-js (a `localStorage` refresh token remains
  XSS-readable), so strict CSP and the absence of XSS sinks are compensating
  controls. Switching to a `sessionStorage` adapter would disable cross-tab
  sync and is a product decision, not a security requirement.
- `vercel.json` sets a Content-Security-Policy with a sha256 hash for the
  inline theme bootstrap in `index.html`, plus `Referrer-Policy: no-referrer`,
  `X-Content-Type-Options: nosniff`, HSTS and `frame-ancestors 'none'`. The
  hash must be recomputed if that inline script changes.
- `src/lib/useCachedQuery.ts` prefixes **every** cache key with the verified
  user id and also bumps an identity epoch on logout / identity change. Even
  if a clear is missed, user A's cached response can never be read under user
  B's identity. `setCacheIdentity()` is called on every auth event; supabase-js
  broadcasts session changes across tabs via BroadcastChannel, so the same
  auth callback (and cache flush) runs in every open tab.
- `src/lib/api.ts` maps HTTP statuses to fixed messages and discards raw error
  bodies. The 409 account-conflict path also uses a fixed client-side message
  rather than rendering the backend `detail` string.
- No `dangerouslySetInnerHTML`, `innerHTML`, `eval`, `new Function`,
  `document.write` or dynamic `src`/`href` exists in `src/`; server and user
  data render as React text.

## Live verification still required

1. Google login → callback → first API call with the PKCE code exchange.
2. Access-token refresh after expiry.
3. Logout clears the session in every tab.
4. Cross-tab identity switch clears/refetches cached user data.
5. Confirm the deployed origin and redirect URL are registered in Supabase Auth.
6. Confirm CSP `connect-src` covers the real Supabase and backend origins;
   `vercel.json` uses wildcard subdomains because Vercel headers are static.
