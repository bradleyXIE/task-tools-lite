"use client";
import { useCallback, useSyncExternalStore } from "react";

/** Live result of a media query. `fallback` is what the server (and a browser without `matchMedia`) sees. */
export function useMedia(query: string, fallback = false): boolean {
  const subscribe = useCallback((notify: () => void) => {
    if (typeof window === "undefined" || !window.matchMedia) return () => {};
    const mq = window.matchMedia(query);
    mq.addEventListener("change", notify);
    return () => mq.removeEventListener("change", notify);
  }, [query]);
  const snapshot = useCallback(
    () => (typeof window !== "undefined" && window.matchMedia ? window.matchMedia(query).matches : fallback),
    [query, fallback],
  );
  return useSyncExternalStore(subscribe, snapshot, () => fallback);
}
