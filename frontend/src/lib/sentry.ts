// Optional Sentry error reporting (free tier). No-op unless VITE_SENTRY_DSN
// is set. The SDK is dynamically imported so the login route stays small when
// observability is disabled.
import { BUILD_SHA } from "../buildInfo";

export async function initSentry(): Promise<void> {
  const dsn = import.meta.env.VITE_SENTRY_DSN as string | undefined;
  if (!dsn) return;
  try {
    const Sentry = await import("@sentry/react");
    Sentry.init({
      dsn,
      environment: import.meta.env.MODE,
      release: BUILD_SHA,
      tracesSampleRate: 0,
      // Never attach request bodies, cookies or auth headers.
      beforeSend(event) {
        const request = event.request;
        if (request) {
          delete request.data;
          delete request.cookies;
          if (request.headers) {
            for (const name of Object.keys(request.headers)) {
              if (["authorization", "apikey", "cookie", "set-cookie"].includes(name.toLowerCase())) {
                delete request.headers[name];
              }
            }
          }
        }
        return event;
      },
    });
  } catch {
    console.warn("[sentry] VITE_SENTRY_DSN set but @sentry/react failed to load");
  }
}
