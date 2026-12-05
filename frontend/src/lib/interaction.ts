import { useCallback, useRef } from "react";
import {
  primeAudio,
  playTap,
  vibrateTap,
  useSoundEnabled,
  type TapTone,
} from "./sound";

/**
 * One tap, one acknowledgement. Sound and haptics are invoked synchronously
 * inside the activation handler, before any await, so they share the same
 * user-activation window as the optimistic visual update. They acknowledge
 * the tap, not the server write; confirmation/failure is communicated by
 * the reconciled UI.
 */
export function useTapFeedback(): (tone?: TapTone) => void {
  const [soundOn] = useSoundEnabled();
  return useCallback(
    (tone: TapTone = "neutral") => {
      if (!soundOn) return;
      primeAudio();
      playTap(tone);
      vibrateTap(tone);
    },
    [soundOn],
  );
}

export interface ActionToken {
  key: string;
  seq: number;
  epoch: number;
}

/**
 * Small synchronous gate for attendance actions.
 *
 * - `begin` rejects a duplicate tap for the same key before React has
 *   re-rendered the disabled state.
 * - `isCurrent` rejects callbacks from an older request or from a screen
 *   whose date changed while the request was in flight.
 * - `resetEpoch` invalidates every in-flight callback (call on date change).
 */
export function useActionGate() {
  const inFlight = useRef(new Set<string>());
  const seq = useRef(new Map<string, number>());
  const epoch = useRef(0);

  const begin = useCallback((key: string): ActionToken | null => {
    if (inFlight.current.has(key)) return null;
    inFlight.current.add(key);
    const next = (seq.current.get(key) ?? 0) + 1;
    seq.current.set(key, next);
    return { key, seq: next, epoch: epoch.current };
  }, []);

  const isCurrent = useCallback(
    (token: ActionToken): boolean =>
      seq.current.get(token.key) === token.seq &&
      epoch.current === token.epoch,
    [],
  );

  const end = useCallback((token: ActionToken) => {
    if (seq.current.get(token.key) === token.seq) {
      inFlight.current.delete(token.key);
    }
  }, []);

  const resetEpoch = useCallback(() => {
    epoch.current += 1;
  }, []);

  return { begin, isCurrent, end, resetEpoch };
}
