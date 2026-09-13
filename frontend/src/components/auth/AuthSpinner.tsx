export function AuthSpinner() {
  return (
    <div className="min-h-dvh bg-bg flex flex-col items-center justify-center gap-3">
      <div className="w-5 h-5 border-2 border-ink border-t-transparent rounded-full animate-spin" />
      <span className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint">
        Loading
      </span>
    </div>
  );
}
