"use client";
import { useCallback, useRef, useState } from "react";
import { ApiError, api, errMsg } from "@/lib/api";
import { useLoop } from "@/lib/useLoop";
import type { ChatMessage } from "@/lib/types";
import { idNum } from "./blocks";

export interface Transcript {
  /** Ascending by id. Rows are never mutated, so existing objects keep their identity between polls. */
  rows: ChatMessage[];
  /** True once the first page arrived. */
  loaded: boolean;
  /** Older rows exist on the server. */
  hasMore: boolean;
  loadingOlder: boolean;
  /** The session does not exist (any more). */
  gone: boolean;
  /** Last polling error ("" when fine). */
  error: string;
  /** Last error while paging back ("" when fine). */
  olderError: string;
  /** Consecutive failed polls (0 = healthy). */
  failures: number;
  /** Fetch rows newer than the last one now (coalesced with a poll in flight). */
  refresh: () => Promise<void>;
  loadOlder: () => Promise<void>;
}

/**
 * Rows come straight from the server: make sure the text fields are strings (a null would crash a render) and drop a
 * user row's `metadata.llm_text`, which can be hundreds of KiB (record snapshots) and is never shown.
 */
function prepare(m: ChatMessage): ChatMessage {
  let metadata = m.metadata ?? null;
  if (metadata && "llm_text" in metadata) {
    const { llm_text: _drop, ...rest } = metadata;
    metadata = rest;
  }
  return {
    ...m, tool_name: m.tool_name ?? "", tool_use_id: m.tool_use_id ?? "", summary: m.summary ?? "", detail: m.detail ?? "", metadata,
  };
}

/**
 * Polls the messages of one session. First load = the latest page; then `after_id=<last id>` every `fast ? 1 s : 4 s`
 * (and straight away when `refresh` is called); older pages come from `loadOlder` (`before_id`). Mount it once per
 * session (key the component by session id).
 */
export function useTranscript(taskId: string, sessionId: string, fast: boolean): Transcript {
  const [rows, setRows] = useState<ChatMessage[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [gone, setGone] = useState(false);
  const [olderError, setOlderError] = useState("");
  const rowsRef = useRef<ChatMessage[]>([]);
  const hasMoreRef = useRef(false);
  const olderBusy = useRef(false);
  const loadedRef = useRef(false);
  const goneRef = useRef(false);

  const commit = useCallback((next: ChatMessage[]) => {
    rowsRef.current = next;
    setRows(next);
  }, []);

  const loop = useLoop(async (signal) => {
    if (goneRef.current) return;
    try {
      if (!loadedRef.current) {
        const page = await api.chat.messages(taskId, sessionId, {}, signal);
        commit(page.messages.map(prepare));
        hasMoreRef.current = page.has_more;
        setHasMore(page.has_more);
        loadedRef.current = true;
        setLoaded(true);
        return;
      }
      for (let i = 0; i < 20; i++) {
        const after = rowsRef.current[rowsRef.current.length - 1]?.id ?? "0";
        const page = await api.chat.messages(taskId, sessionId, { after_id: after, limit: 500 }, signal);
        const base = rowsRef.current;
        const tail = base[base.length - 1];
        const fresh = page.messages.filter((m) => !tail || idNum(m.id) > idNum(tail.id));
        if (fresh.length) commit([...base, ...fresh.map(prepare)]);
        if (!page.has_more || !fresh.length) break;
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        goneRef.current = true;
        setGone(true);
        return;
      }
      throw e;
    }
  }, fast ? 1000 : 4000, [taskId, sessionId, fast]);

  const loadOlder = useCallback(async () => {
    const first = rowsRef.current[0];
    if (!first || !hasMoreRef.current || olderBusy.current) return;
    olderBusy.current = true;
    setLoadingOlder(true);
    setOlderError("");
    try {
      const page = await api.chat.messages(taskId, sessionId, { before_id: first.id, limit: 200 });
      const base = rowsRef.current;
      const head = base[0];
      const older = page.messages.filter((m) => !head || idNum(m.id) < idNum(head.id));
      if (older.length) commit([...older.map(prepare), ...base]);
      hasMoreRef.current = page.has_more && older.length > 0;
      setHasMore(hasMoreRef.current);
    } catch (e) {
      setOlderError(errMsg(e));
    } finally {
      olderBusy.current = false;
      setLoadingOlder(false);
    }
  }, [taskId, sessionId, commit]);

  return {
    rows, loaded, hasMore, loadingOlder, gone,
    error: loop.error,
    olderError,
    failures: loop.failures,
    refresh: loop.run,
    loadOlder,
  };
}
