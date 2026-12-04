import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Bind to loopback by default. Opt in to LAN exposure only in a trusted
// development network with VITE_DEV_HOST (e.g. a phone on the same Wi-Fi).
const devHost = process.env.VITE_DEV_HOST || '127.0.0.1'
// Vite 8 rejects unknown Host headers by default; keep an explicit allowlist.
// For LAN testing, add the machine's LAN IP via VITE_DEV_ALLOWED_HOSTS — a
// phone sends that IP (not 0.0.0.0) in its Host header.
const extraHosts = (process.env.VITE_DEV_ALLOWED_HOSTS ?? '')
  .split(',')
  .map((host) => host.trim())
  .filter(Boolean)
const loopback = devHost === '127.0.0.1' || devHost === 'localhost'
const allowedHosts = [
  'localhost',
  '127.0.0.1',
  ...(loopback ? [] : [devHost]),
  ...extraHosts,
]

const securityHeaders = {
  // Dev-only parity with vercel.json. 'unsafe-inline' is unavoidable here
  // because Vite injects inline module scripts for HMR; production uses an
  // exact sha256 hash for the inline theme bootstrap instead.
  'Content-Security-Policy': [
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: https:",
    "font-src 'self' data:",
    "connect-src 'self' https://*.supabase.co wss://*.supabase.co https://nobunk-v2.onrender.com https://*.onrender.com ws: wss:",
    "frame-ancestors 'none'",
    "object-src 'none'",
    "base-uri 'self'",
  ].join('; '),
  'Referrer-Policy': 'no-referrer',
  'X-Content-Type-Options': 'nosniff',
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Build-time deploy marker: `import { BUILD_SHA } from './buildInfo'`.
  // Resolved from Vercel/Render/generic env at build time; baked into the JS
  // bundle so a stale CDN deploy is detectable without touching /api/health.
  define: {
    __GIT_SHA__: JSON.stringify(
      process.env.VERCEL_GIT_COMMIT_SHA ||
        process.env.RENDER_GIT_COMMIT ||
        process.env.VITE_GIT_SHA ||
        process.env.GIT_SHA ||
        'dev',
    ),
  },
  // `vite preview` must not silently drop the headers the dev server sets.
  preview: {
    port: 4173,
    host: devHost,
    headers: securityHeaders,
  },
  server: {
    port: 5173,
    host: devHost,
    allowedHosts,
    headers: securityHeaders,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    exclude: ['node_modules', 'dist', 'e2e/**'],
    // Local-only, non-routable placeholders so tests never contact a real
    // Supabase project. Production builds are unaffected.
    env: {
      VITE_SUPABASE_URL: 'http://127.0.0.1:54321',
      VITE_SUPABASE_ANON_KEY: 'test-anon-key-not-a-secret',
    },
  },
})
