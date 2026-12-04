import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import "./index.css";
import App from "./App";
import { BUILD_SHA } from "./buildInfo";

// Deploy marker: verify served bundle matches backend /api/version `sha`.
// Shows in devtools console; also available as window.__NOBUNK_SHA__.
if (typeof window !== "undefined") {
  (window as unknown as { __NOBUNK_SHA__?: string }).__NOBUNK_SHA__ = BUILD_SHA;
  // Stale-chunk recovery: after a deploy an old tab may request a lazy chunk
  // hash that no longer exists (now a real 404, not index.html). Reload once
  // to pick up the fresh bundle instead of breaking until a hard reload.
  window.addEventListener("vite:preloadError", () => window.location.reload());
}
console.info(`[nobunk] build ${BUILD_SHA}`);

// Sentry is dynamically imported only when the DSN is set, so @sentry/react
// never lands in the main chunk for users without it.
if (import.meta.env.VITE_SENTRY_DSN) {
  void import("./lib/sentry").then((m) => m.initSentry());
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>
);
