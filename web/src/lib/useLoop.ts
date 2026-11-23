"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { errMsg, isAbort } from "./api";

const TICK_TIMEOUT_MS = 15000; // a hung request must not stall the loop

/**
 * Polling loop for the review chat. Runs `tick` now and then every `delayMs` (a setTimeout chain, so ticks never
 * overlap). Restarts - with an immediate tick - when `delayMs` or `deps` change, skips ticks while the tab is hidden,
 * and aborts the in-flight request on cleanup. `run()` requests an extra tick now; it is coalesced with a tick that
 * is already in flight (one more tick runs right after it). A failing tick (or one that takes over 15 s) is
 * counted, never thrown, and the next attempt backs off to at least 3 s.
 */
export function useLoop(
  tick: (signal: AbortSignal) => Promise<void>,
  delayMs: number,
  deps: readonly unknown[] = [],
): { failures: number; error: string; run: () => Promise<void> } {
  const [state, setState] = useState({ failures: 0, error: "" });
  const tickRef = useRef(tick);
  tickRef.current = tick;
  const runRef = useRef<() => Promise<void>>(async () => {});
  const run = useCallback(() => runRef.current(), []);

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let inflight: Promise<void> | null = null;
    let queued = false;
    let fails = 0;
    const ctl = new AbortController();

    const once = async () => {
      const own = new AbortController();
      const cancel = () => own.abort();
      ctl.signal.addEventListener("abort", cancel);
      const deadline = setTimeout(() => own.abort(new DOMException("The server did not answer in time", "TimeoutError")), TICK_TIMEOUT_MS);
      try {
        await tickRef.current(own.signal);
        fails = 0;
        if (alive) setState((s) => (s.failures || s.error ? { failures: 0, error: "" } : s));
      } catch (e) {
        if (!alive || isAbort(e)) return;
        fails += 1;
        setState({ failures: fails, error: errMsg(e) });
      } finally {
        clearTimeout(deadline);
        ctl.signal.removeEventListener("abort", cancel);
      }
    };
    const go = (): Promise<void> => {
      if (inflight) {
        queued = true;
        return inflight;
      }
      const p = (async () => {
        do {
          queued = false;
          await once();
        } while (queued && alive);
      })().finally(() => {
        if (inflight === p) inflight = null;
      });
      inflight = p;
      return p;
    };
    const schedule = () => {
      clearTimeout(timer);
      if (!alive) return;
      timer = setTimeout(cycle, fails ? Math.max(delayMs, 3000) : delayMs);
    };
    const cycle = async () => {
      if (!document.hidden) await go();
      schedule();
    };
    const onVisible = () => {
      if (!document.hidden && alive) {
        clearTimeout(timer);
        void cycle();
      }
    };

    runRef.current = go;
    void cycle();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive = false;
      clearTimeout(timer);
      ctl.abort();
      document.removeEventListener("visibilitychange", onVisible);
      runRef.current = async () => {};
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [delayMs, ...deps]);

  return { failures: state.failures, error: state.error, run };
}
