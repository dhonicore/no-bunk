// Optional Sentry error reporting (free tier). No-op unless VITE_SENTRY_DSN
// is set AND @sentry/react is installed (`npm i @sentry/react`). Keeps the
// bundle unchanged for local dev while making prod wiring a one-line env set.
export async function initSentry(): Promise<void> {
  const dsn = import.meta.env.VITE_SENTRY_DSN as string | undefined;
  if (!dsn) return;
  try {
    // @ts-expect-error: @sentry/react is optional until `npm i @sentry/react`.
    const Sentry = await import("@sentry/react");
    Sentry.init({ dsn, sendDefaultPii: false, tracesSampleRate: 0 });
  } catch {
    console.warn("[sentry] VITE_SENTRY_DSN set but @sentry/react not installed");
  }
}
