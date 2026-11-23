"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, errMsg } from "@/lib/api";
import type { SideQuestion } from "@/lib/types";
import { useLoop } from "@/lib/useLoop";
import { announcement, mergeLatest, newRequestId, normalize, settledBetween, upsert } from "./sideLogic";

const POLL_MS = 1000;
/** While nothing runs the loop is parked (this delay is "never"): it only ticks on demand - mount, open, after a change. */
const PARKED_MS = 2_000_000_000;

/** Remembers across chat sessions of one page visit whether the panel was open (a view preference, not data). */
export const sidePref = { open: false };

export type AskResult = { ok: true; item: SideQuestion } | { ok: false; status: number; error: string };

export interface SideQuestions {
  /** Ascending by id. Rows keep their object identity between polls while they do not change. */
  items: SideQuestion[];
  /** The first page arrived (or a question was just accepted). */
  loaded: boolean;
  /** Why the first page could not be loaded ("" when fine). */
  loadError: string;
  /** The refresh of a running answer keeps failing ("" when fine). */
  pollError: string;
  hasMore: boolean;
  loadingOlder: boolean;
  olderError: string;
  /** The one question being answered, if any. */
  running: SideQuestion | null;
  sending: boolean;
  stopping: boolean;
  /** Last failed action (send, stop) as text for the user; "" when fine. */
  error: string;
  /** An answer settled while the panel was closed. */
  attention: boolean;
  /** Bumps when a question was accepted: the list jumps to the bottom. */
  pinSignal: number;
  /** Text for a polite live region: the last answer that settled. */
  announce: string;
  ask: (question: string) => Promise<AskResult>;
  stop: () => Promise<void>;
  /** Cancels a running answer and deletes all side questions of the session. Throws when the server refuses. */
  clear: () => Promise<void>;
  loadOlder: () => Promise<void>;
  refresh: () => Promise<void>;
  clearError: () => void;
}

/**
 * Side questions (`/btw`) of one chat session. Loads the latest page on mount and whenever the panel opens, and polls
 * every second only while an answer is running. Mount it once per session (key the component by session id) - it
 * must outlive the panel, so a finished answer can mark the header button and its text can go back into the draft.
 *
 * `onSettled` is called once for every question that was seen running and is not any more (completed, failed,
 * stopped, interrupted); it is never called for history that was merely loaded.
 */
export function useSideQuestions(
  taskId: string,
  sessionId: string,
  open: boolean,
  onSettled: (q: SideQuestion) => void,
): SideQuestions {
  const [items, setItems] = useState<SideQuestion[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [olderError, setOlderError] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [attention, setAttention] = useState(false);
  const [announce, setAnnounce] = useState("");
  const [pinSignal, setPinSignal] = useState(0);

  // Mutable mirror of the list: handlers read the newest value without being re-created on every poll.
  // `epoch` is bumped by local changes; a poll that started before one is stale and must not overwrite it.
  const cur = useRef({
    items: [] as SideQuestion[],
    loaded: false,
    /** The latest page was fetched once, so `hasMore` is known. */
    paged: false,
    hasMore: false,
    epoch: 0,
    asking: false,
    stopping: false,
    olderBusy: false,
    pending: null as { text: string; id: string } | null,
  });
  const openRef = useRef(open);
  openRef.current = open;
  const settledRef = useRef(onSettled);
  settledRef.current = onSettled;

  const commit = useCallback((next: SideQuestion[]) => {
    const prev = cur.current.items;
    if (next === prev) return;
    cur.current.items = next;
    setItems(next);
    const done = settledBetween(prev, next);
    for (const q of done) settledRef.current(q);
    if (done.length) {
      setAnnounce(announcement(done[done.length - 1]));
      if (!openRef.current) setAttention(true);
    }
  }, []);

  const load = useCallback(async (signal: AbortSignal) => {
    const epoch = cur.current.epoch;
    const page = await api.chat.sideQuestions(taskId, sessionId, {}, signal);
    if (epoch !== cur.current.epoch) return;
    if (!cur.current.paged) {
      cur.current.paged = true;
      cur.current.hasMore = page.has_more;
      setHasMore(page.has_more);
    }
    if (!cur.current.loaded) {
      cur.current.loaded = true;
      setLoaded(true);
    }
    commit(mergeLatest(cur.current.items, page.items.map(normalize), page.has_more));
  }, [taskId, sessionId, commit]);

  const running = useMemo(() => items.find((q) => q.status === "running") ?? null, [items]);
  const loop = useLoop(load, running ? POLL_MS : PARKED_MS, [taskId, sessionId]);
  const refresh = loop.run;

  // Opening the panel shows the newest state; the very first load is the loop's own first tick.
  useEffect(() => {
    if (!open) return;
    setAttention(false);
    if (cur.current.loaded) void refresh();
  }, [open, refresh]);

  const ask = useCallback(async (raw: string): Promise<AskResult> => {
    const text = raw.trim();
    if (!text) return { ok: false, status: 0, error: "Type a question first." };
    if (cur.current.asking) return { ok: false, status: 0, error: "A question is already being sent." };
    cur.current.asking = true;
    setSending(true);
    setError("");
    // A retry of the same text reuses its request id: a request that did reach the server is never answered twice.
    const pending = cur.current.pending?.text === text ? cur.current.pending : { text, id: newRequestId() };
    cur.current.pending = pending;
    try {
      const item = normalize(await api.chat.askSide(taskId, sessionId, text, pending.id));
      cur.current.pending = null; // accepted: the same text typed again later is a new question
      cur.current.epoch += 1;
      if (!cur.current.loaded) {
        cur.current.loaded = true;
        setLoaded(true);
      }
      commit(upsert(cur.current.items, item));
      setPinSignal((n) => n + 1);
      return { ok: true, item };
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      const message = errMsg(e);
      if (status === 0 || status >= 500) {
        // The request may have reached the server and only the answer got lost: look at the real state first.
        await refresh();
        const landed = cur.current.items.find((q) => q.client_request_id === pending.id);
        if (landed) {
          cur.current.pending = null;
          setError("");
          setPinSignal((n) => n + 1);
          return { ok: true, item: landed };
        }
      } else if (status === 409) {
        void refresh(); // another question is running: show it, with its Stop button
      }
      setError(status === 0 ? `Could not send the question: ${message}` : message);
      return { ok: false, status, error: message };
    } finally {
      cur.current.asking = false;
      setSending(false);
    }
  }, [taskId, sessionId, commit, refresh]);

  const stop = useCallback(async () => {
    const q = cur.current.items.find((x) => x.status === "running");
    if (!q || cur.current.stopping) return;
    cur.current.stopping = true;
    setStopping(true);
    setError("");
    try {
      await api.chat.cancelSide(taskId, sessionId, q.id);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      await refresh();
      cur.current.stopping = false;
      setStopping(false);
    }
  }, [taskId, sessionId, refresh]);

  const clear = useCallback(async () => {
    await api.chat.clearSide(taskId, sessionId);
    cur.current.epoch += 1;
    cur.current.pending = null;
    cur.current.items = [];
    cur.current.loaded = true;
    cur.current.paged = true;
    cur.current.hasMore = false;
    setItems([]);
    setLoaded(true);
    setHasMore(false);
    setError("");
  }, [taskId, sessionId]);

  const loadOlder = useCallback(async () => {
    const first = cur.current.items[0];
    if (!first || !cur.current.hasMore || cur.current.olderBusy) return;
    cur.current.olderBusy = true;
    setLoadingOlder(true);
    setOlderError("");
    try {
      const page = await api.chat.sideQuestions(taskId, sessionId, { beforeId: first.id });
      const head = cur.current.items[0];
      const older = page.items.filter((q) => !head || Number(q.id) < Number(head.id)).map(normalize);
      if (older.length) commit([...older, ...cur.current.items]);
      cur.current.hasMore = page.has_more && older.length > 0;
      setHasMore(cur.current.hasMore);
    } catch (e) {
      setOlderError(errMsg(e));
    } finally {
      cur.current.olderBusy = false;
      setLoadingOlder(false);
    }
  }, [taskId, sessionId, commit]);

  const clearError = useCallback(() => setError(""), []);

  return {
    items, loaded, hasMore, loadingOlder, olderError, running, sending, stopping, error, attention, pinSignal, announce,
    loadError: loaded ? "" : loop.error,
    pollError: loaded && loop.failures >= 2 ? loop.error : "",
    ask, stop, clear, loadOlder, refresh, clearError,
  };
}
