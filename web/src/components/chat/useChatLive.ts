"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useLoop } from "@/lib/useLoop";
import type { ChatSession, ChatSessionsData, ChatStatus } from "@/lib/types";

const sameSession = (a: ChatSession, b: ChatSession) =>
  a.title === b.title && a.updated_at === b.updated_at && a.messages === b.messages && a.turns === b.turns &&
  a.input_tokens === b.input_tokens && a.output_tokens === b.output_tokens && a.running === b.running && a.seq === b.seq;

/** Keep the identity of sessions that did not change, so memoised rows do not re-render on every poll. */
function reuse(prev: ChatSession[] | undefined, next: ChatSession[]): ChatSession[] {
  const old = new Map((prev ?? []).map((s) => [s.id, s]));
  return next.map((raw) => {
    const s = raw.title == null ? { ...raw, title: "" } : raw;
    const o = old.get(s.id);
    return o && sameSession(o, s) ? o : s;
  });
}

export interface ChatLive {
  /** Task-wide chat status; `null` until the first answer. */
  status: ChatStatus | null;
  /** Chat sessions, newest first; `null` until the first answer. */
  sessions: ChatSession[] | null;
  current: string | null;
  totals: ChatSessionsData["totals"] | null;
  /** Error of the last sessions refresh ("" when fine). */
  error: string;
  /** Error of the last status poll ("" when fine). While `status` is still `null` this says why. */
  statusError: string;
  /** Consecutive failed polls of status or sessions (0 = healthy). */
  failures: number;
  stopping: boolean;
  reloadSessions: () => Promise<void>;
  reloadStatus: () => Promise<void>;
  /** Apply a confirmed server change (create, rename, delete) to the list without waiting for the next poll. */
  patchSessions: (fn: (list: ChatSession[]) => ChatSession[]) => void;
  /** A message was just accepted: show the turn as running now instead of at the next status poll. */
  markBusy: (sessionId: string) => void;
  stop: () => Promise<void>;
}

/**
 * Task-level chat state: status (is a turn running, is the LLM configured) and the session list. Both are polled,
 * fast (1-2 s) while a turn runs and slowly (4-5 s) otherwise.
 */
export function useChatLive(taskId: string): ChatLive {
  const [status, setStatus] = useState<ChatStatus | null>(null);
  const [data, setData] = useState<ChatSessionsData | null>(null);
  const [stopping, setStopping] = useState(false);
  // Bumped by local optimistic changes: a poll that started before one is stale and must not overwrite it.
  const epoch = useRef(0);
  const sigs = useRef({ status: "", sessions: "" });
  const fast = !!status?.running;

  const statusLoop = useLoop(async (signal) => {
    const e = epoch.current;
    const s = await api.chat.status(taskId, signal);
    if (e !== epoch.current) return;
    const sig = JSON.stringify(s);
    if (sig !== sigs.current.status) { sigs.current.status = sig; setStatus(s); }
  }, fast ? 1000 : 4000, [taskId, fast]);

  const sessionsLoop = useLoop(async (signal) => {
    const e = epoch.current;
    const d = await api.chat.sessions(taskId, signal);
    if (e !== epoch.current) return;
    const sig = JSON.stringify(d);
    if (sig !== sigs.current.sessions) {
      sigs.current.sessions = sig;
      setData((prev) => ({ ...d, sessions: reuse(prev?.sessions, d.sessions) }));
    }
  }, fast ? 2000 : 5000, [taskId, fast]);

  const running = !!status?.running;
  useEffect(() => { if (!running) setStopping(false); }, [running]);

  const patchSessions = useCallback((fn: (list: ChatSession[]) => ChatSession[]) => {
    epoch.current += 1;
    sigs.current.sessions = ""; // the next server answer must win, even if it equals the previous one
    setData((prev) => {
      if (!prev) return prev;
      const sessions = fn(prev.sessions);
      return { ...prev, sessions, current: sessions[0]?.id ?? null };
    });
  }, []);

  const markBusy = useCallback((sessionId: string) => {
    epoch.current += 1;
    sigs.current.status = ""; // a very short turn may leave the server status unchanged: still overwrite the guess
    setStatus((prev) => (prev ? { ...prev, running: true, session_id: sessionId, started_at: new Date().toISOString() } : prev));
  }, []);

  const { run: reloadStatus } = statusLoop;
  const { run: reloadSessions } = sessionsLoop;
  const stop = useCallback(async () => {
    setStopping(true);
    try {
      await api.chat.stop(taskId);
      await reloadStatus();
    } catch (e) {
      setStopping(false);
      throw e;
    }
  }, [taskId, reloadStatus]);

  return {
    status,
    sessions: data?.sessions ?? null,
    current: data?.current ?? null,
    totals: data?.totals ?? null,
    error: sessionsLoop.error,
    statusError: statusLoop.error,
    failures: Math.max(statusLoop.failures, sessionsLoop.failures),
    stopping,
    reloadSessions,
    reloadStatus,
    patchSessions,
    markBusy,
    stop,
  };
}
