import { useAuth } from "../lib/auth";

export function Login() {
  const { login } = useAuth();

  return (
    <div className="min-h-dvh bg-bg flex flex-col items-center justify-center px-6">
      <div className="w-full max-w-[320px]">
        <h1 className="font-display text-[36px] font-bold tracking-[-0.03em] text-ink mb-2">
          NoBunk
        </h1>
        <p className="font-body text-[15px] text-ink-muted leading-relaxed mb-10">
          Know before you bunk.
        </p>

        <button
          onClick={() => login()}
          className="nb-btn nb-focusable nb-btn-primary w-full py-3.5 text-[14px] font-bold"
        >
          Continue with Google
        </button>

        <p className="mt-12 font-body text-[12px] text-ink-faint text-center leading-relaxed">
          Built for students who don&apos;t want to guess.
        </p>
      </div>
    </div>
  );
}
