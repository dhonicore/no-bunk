import { useAuth } from "../lib/auth";

export function Login() {
  const { login } = useAuth();

  return (
    <div className="min-h-dvh bg-bg flex flex-col">
      {/* Top bar */}
      <div className="px-4 py-3 border-b-2 border-border bg-surface">
        <span className="font-display text-[13px] font-bold uppercase tracking-[0.18em]">
          NoBunk
        </span>
      </div>

      {/* Center content */}
      <div className="flex-1 flex flex-col items-center justify-center px-6 py-12">
        <div className="w-full max-w-[340px]">
          {/* Brand */}
          <div className="mb-10">
            <h1 className="font-display text-[42px] font-bold tracking-[-0.04em] leading-none text-ink">
              NoBunk
            </h1>
          </div>

          {/* Tagline */}
          <div className="mb-10">
            <p className="font-display text-[17px] font-semibold text-ink leading-snug mb-2">
              Know before you bunk.
            </p>
            <p className="font-body text-[14px] text-ink-muted leading-relaxed">
              Your attendance. Your buffer. Your decision.
            </p>
          </div>

          {/* Login button */}
          <button
            onClick={() => login()}
            className="nb-btn nb-btn-primary w-full py-3.5 text-[14px] font-bold"
          >
            Continue with Google
          </button>

          {/* Bottom note */}
          <p className="mt-8 font-body text-[12px] text-ink-faint text-center leading-relaxed">
            Built for students who don&apos;t want to guess.
          </p>
        </div>
      </div>
    </div>
  );
}
