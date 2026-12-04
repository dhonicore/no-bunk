import { useState } from "react";
import { useAuth } from "../lib/auth";

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <path
        fill="#4285F4"
        d="M17.64 9.205c0-.638-.057-1.252-.164-1.841H9v3.481h4.844a4.14 4.14 0 0 1-1.797 2.716v2.258h2.909c1.702-1.567 2.684-3.875 2.684-6.614Z"
      />
      <path
        fill="#34A853"
        d="M9 18c2.43 0 4.468-.806 5.956-2.181l-2.909-2.258c-.806.54-1.836.859-3.047.859-2.344 0-4.328-1.585-5.037-3.715H.956v2.332A9 9 0 0 0 9 18Z"
      />
      <path
        fill="#FBBC05"
        d="M3.963 10.705A5.41 5.41 0 0 1 3.681 9c0-.592.102-1.167.282-1.705V4.963H.956A9 9 0 0 0 0 9c0 1.452.347 2.827.956 4.037l3.007-2.332Z"
      />
      <path
        fill="#EA4335"
        d="M9 3.58c1.321 0 2.507.454 3.441 1.346l2.581-2.581C13.464.892 11.426 0 9 0A9 9 0 0 0 .956 4.963l3.007 2.332C4.672 5.165 6.656 3.58 9 3.58Z"
      />
    </svg>
  );
}

export function Login() {
  const { login } = useAuth();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleLogin = async () => {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await login();
      // OAuth redirects away; pending stays true until navigation.
    } catch {
      setError("Couldn't start sign-in. Please try again.");
      setPending(false);
    }
  };

  return (
    <div className="min-h-dvh bg-bg flex flex-col px-5 py-5">
      <div className="mx-auto flex w-full max-w-sm flex-1 flex-col">
        <div className="font-display text-[16px] font-semibold tracking-[-0.02em] text-ink">
          NoBunk
        </div>

        <div className="flex flex-1 flex-col justify-center py-8">
          <h1 className="font-display text-[34px] font-semibold tracking-[-0.035em] leading-[1.08] text-ink">
            Know before
            <br />
            you bunk.
          </h1>
          <p className="mt-3 max-w-[19rem] text-[14px] leading-relaxed text-ink-muted">
            See whether you can miss a class, need to be there, or are recovering toward your goal.
          </p>

          <div className="nb-card-static mt-7 px-4 py-4" aria-label="Product preview">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-semibold uppercase tracking-[0.1em] text-ink-faint">
                Overall attendance
              </span>
              <span className="text-[10px] font-medium text-ink-faint">Example</span>
            </div>
            <div className="mt-1 flex items-baseline gap-1">
              <span className="font-display text-[34px] font-semibold tracking-[-0.03em] text-ink tabular-nums leading-none">
                86.2
              </span>
              <span className="text-[16px] font-semibold text-ink-muted">%</span>
            </div>
            <div className="nb-progress mt-3">
              <div className="nb-progress-fill" style={{ width: "86.2%" }} />
              <span className="nb-progress-marker" style={{ left: "85%" }} />
            </div>
            <div className="mt-3 flex items-center justify-between rounded-xl border border-safe/25 bg-safe-dim px-3 py-2">
              <span className="text-[12px] font-medium text-ink">Data Structures</span>
              <span className="text-[11px] font-semibold text-safe">Safe to miss</span>
            </div>
            <div className="mt-1.5 flex items-center justify-between rounded-xl border border-danger/25 bg-danger-dim px-3 py-2">
              <span className="text-[12px] font-medium text-ink">Operating Systems</span>
              <span className="text-[11px] font-semibold text-danger">Attend</span>
            </div>
          </div>

          <button
            onClick={handleLogin}
            disabled={pending}
            aria-disabled={pending}
            aria-busy={pending}
            className="nb-pressable nb-focusable mt-6 flex min-h-12 w-full items-center justify-center gap-2.5 rounded-xl border border-border bg-surface px-4 text-[14px] font-semibold text-ink hover:bg-surface-elevated disabled:opacity-60"
          >
            <GoogleMark />
            {pending ? "Redirecting…" : "Continue with Google"}
          </button>

          {error && (
            <p role="alert" className="mt-4 text-[13px] text-danger text-center">
              {error}
            </p>
          )}

          <p className="mt-4 text-center text-[11px] leading-relaxed text-ink-faint">
            Private by default. No spam, ever.
          </p>
        </div>
      </div>
    </div>
  );
}
