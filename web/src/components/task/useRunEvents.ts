"use client";
import { useEffect, useRef, useState } from "react";
import { api, errMsg } from "@/lib/api";
import type { TaskEvent } from "@/lib/types";

/**
 * All task events, fetched incrementally (only rows after the last seen id) every 2 s while `active`. The loaded
 * events are kept while paused, so switching between a chat and a run does not start from scratch.
 */
export function useRunEvents(taskId: string, active: boolean) {
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const lastId = useRef("0");

  useEffect(() => {
    setEvents([]);
    lastId.current = "0";
    setLoading(true);
  }, [taskId]);

  useEffect(() => {
    if (!active) return;
    let alive = true;
    const tick = async () => {
      try {
        const fresh = await api.tasks.events(taskId, lastId.current);
        if (!alive) return;
        setError("");
        if (fresh.length) {
          lastId.current = fresh[fresh.length - 1].id;
          setEvents((prev) => [...prev, ...fresh]);
        }
      } catch (e) {
        if (alive) setError(errMsg(e));
      } finally {
        if (alive) setLoading(false);
      }
    };
    void tick();
    const t = setInterval(tick, 2000);
    return () => { alive = false; clearInterval(t); };
  }, [taskId, active]);

  return { events, error, loading };
}
