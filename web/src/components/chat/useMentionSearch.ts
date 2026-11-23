"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, errMsg, isAbort } from "@/lib/api";
import type { MentionItem, MentionKind } from "@/lib/types";

const DEBOUNCE_MS = 180;

export interface MentionSearch {
  items: MentionItem[];
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  error: string;
  loadMore: () => void;
  retry: () => void;
}

/**
 * Search the records of one kind for the `@` picker. The query is debounced (180 ms), a newer query aborts the older
 * request (and its late answer is ignored), and `loadMore` follows `next_cursor` for infinite scrolling.
 * Nothing is requested while `enabled` is false or no kind is chosen.
 */
export function useMentionSearch(taskId: string, kind: MentionKind | null, query: string, enabled: boolean): MentionSearch {
  const [items, setItems] = useState<MentionItem[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const gen = useRef(0);
  const moreCtl = useRef<AbortController | null>(null);
  const q = query.trim().slice(0, 200);
  const active = enabled && kind !== null;

  useEffect(() => {
    const my = ++gen.current;
    moreCtl.current?.abort();
    setItems([]);
    setNext(null);
    setError("");
    setLoadingMore(false);
    if (!active || !kind) { setLoading(false); return; }
    setLoading(true);
    const ctl = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const page = await api.chat.mentions(taskId, { kind, q }, ctl.signal);
        if (my !== gen.current) return;
        setItems(page.items);
        setNext(page.next_cursor);
        setLoading(false);
      } catch (e) {
        if (isAbort(e) || my !== gen.current) return;
        setError(errMsg(e));
        setLoading(false);
      }
    }, q ? DEBOUNCE_MS : 0);
    return () => { clearTimeout(timer); ctl.abort(); };
  }, [taskId, kind, q, active, attempt]);

  const loadMore = useCallback(() => {
    if (!active || !kind || !next || loading || loadingMore) return;
    const my = gen.current;
    const ctl = new AbortController();
    moreCtl.current = ctl;
    setLoadingMore(true);
    api.chat.mentions(taskId, { kind, q, cursor: next }, ctl.signal)
      .then((page) => {
        if (my !== gen.current) return;
        setItems((prev) => {
          const have = new Set(prev.map((i) => i.id));
          return [...prev, ...page.items.filter((i) => !have.has(i.id))];
        });
        setNext(page.next_cursor);
        setLoadingMore(false);
      })
      .catch((e) => {
        if (isAbort(e) || my !== gen.current) return;
        setError(errMsg(e));
        setLoadingMore(false);
      });
  }, [active, kind, next, loading, loadingMore, taskId, q]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { items, loading, loadingMore, hasMore: next !== null, error, loadMore, retry };
}
