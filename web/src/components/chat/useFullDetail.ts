"use client";
import { useCallback, useState } from "react";
import { api, errMsg } from "@/lib/api";
import type { ChatMessage } from "@/lib/types";

/**
 * List responses cut the `detail` of tool and reasoning rows (`detail_truncated`). This hook shows what the row has
 * and fetches the complete message on demand.
 */
export function useFullDetail(taskId: string, row: ChatMessage | null) {
  const [full, setFull] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const sid = row?.session_id;
  const mid = row?.id;

  const load = useCallback(async () => {
    if (!sid || !mid) return;
    setLoading(true);
    setError("");
    try {
      setFull((await api.chat.message(taskId, sid, mid)).detail);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setLoading(false);
    }
  }, [taskId, sid, mid]);

  return {
    text: full ?? row?.detail ?? "",
    truncated: !!row?.detail_truncated && full === null,
    loading,
    error,
    load,
  };
}

export type FullDetail = ReturnType<typeof useFullDetail>;
