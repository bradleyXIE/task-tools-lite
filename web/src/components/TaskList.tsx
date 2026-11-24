"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, errMsg } from "@/lib/api";
import { duration, shortTime } from "@/lib/format";
import { usePoll } from "@/lib/usePoll";
import type { Goal, Task } from "@/lib/types";
import { NewTaskForm } from "./NewTaskForm";
import { Button, Card, Empty, ErrorNote, Loading, StatusBadge, inputCls } from "./ui";

const FILTERS = ["", "running", "paused", "created", "done", "failed", "timeout"];

export function TaskList() {
  const [status, setStatus] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [actionError, setActionError] = useState("");
  const { data, error, loading, reload } = usePoll(() => api.tasks.list(status || undefined), 3000, [status]);

  async function act(fn: () => Promise<unknown>) {
    setActionError("");
    try { await fn(); await reload(); } catch (e) { setActionError(errMsg(e)); }
  }

  return (
    <div className="mx-auto w-full max-w-7xl space-y-4 px-4 py-6 lg:px-6">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold tracking-tight">Tasks</h1>
        <select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)} className={`${inputCls} !w-auto`}>
          {FILTERS.map((f) => <option key={f} value={f}>{f || "all statuses"}</option>)}
        </select>
        <Button variant="primary" onClick={() => setShowForm((v) => !v)}>{showForm ? "Close" : "New task"}</Button>
      </div>

      {showForm && (
        <Card>
          <NewTaskForm onCreated={() => { setShowForm(false); reload(); }} />
        </Card>
      )}

      <ErrorNote message={actionError || error} />

      {loading && !data ? <Loading /> : !data?.length ? (
        <Empty>{status ? `No ${status} tasks.` : "No tasks yet. Create one to get started."}</Empty>
      ) : (
        <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
          {data.map((t) => <Row key={t.id} t={t} act={act} />)}
        </ul>
      )}
    </div>
  );
}

function Row({ t, act }: { t: Task; act: (fn: () => Promise<unknown>) => void }) {
  const terminal = ["done", "failed", "timeout"].includes(t.status);
  const [open, setOpen] = useState(false);
  return (
    <li>
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 p-3">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
        aria-label={open ? "Hide description and goals" : "Show description and goals"}
        title={open ? "Hide details" : "Review description and goals"}
        className="-ml-1 grid size-6 shrink-0 place-items-center rounded text-muted hover:bg-line/50 hover:text-fg">
        <span aria-hidden className={`text-xs transition-transform ${open ? "rotate-90" : ""}`}>▸</span>
      </button>
      <div className="min-w-0 flex-1 basis-64">
        <Link href={`/tasks/${t.id}`} className="block truncate font-medium hover:underline">{t.name || t.goal}</Link>
        <p className="truncate text-xs text-muted">{t.name ? t.goal : t.description}</p>
      </div>
      <StatusBadge status={t.status} />
      <span className="w-16 text-xs tabular-nums text-muted" title="Goals met">{t.goals_met}/{t.goals_total} goals</span>
      <span className="w-14 text-xs tabular-nums text-muted" title="Active run time">{duration(t.run_seconds)}</span>
      <div className="flex gap-2">
        {!terminal && (t.status === "paused"
          ? <Button onClick={() => act(() => api.tasks.control(t.id, "resume"))}>Resume</Button>
          : t.status === "running" && <Button onClick={() => act(() => api.tasks.control(t.id, "pause"))}>Pause</Button>)}
        <Button variant="danger" disabled={t.status === "running"} title={t.status === "running" ? "Pause before deleting" : "Delete"}
          onClick={() => confirm("Delete this task?") && act(() => api.tasks.remove(t.id))}>Delete</Button>
      </div>
    </div>
    {open && <Details t={t} />}
    </li>
  );
}

/** Read-only review of a task's brief and goals, loaded when the row is expanded. */
function Details({ t }: { t: Task }) {
  const [goals, setGoals] = useState<Goal[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    api.tasks.goals(t.id).then((g) => live && setGoals(g)).catch((e) => live && setError(errMsg(e)));
    return () => { live = false; };
  }, [t.id, t.goals_met, t.goals_total]);

  return (
    <div className="grid gap-4 border-t border-line bg-bg/40 px-3 py-3 pl-10 text-sm md:grid-cols-2">
      <section className="min-w-0 space-y-3">
        <div>
          <h3 className="text-[11px] font-medium uppercase tracking-wider text-muted">Goal</h3>
          <p className="mt-1 whitespace-pre-wrap break-words">{t.goal}</p>
        </div>
        <div>
          <h3 className="text-[11px] font-medium uppercase tracking-wider text-muted">Description</h3>
          {t.description
            ? <p className="mt-1 max-h-60 overflow-y-auto whitespace-pre-wrap break-words border-l-2 border-accent/60 pl-3 text-muted">{t.description}</p>
            : <p className="mt-1 text-xs text-muted">No description.</p>}
        </div>
        <p className="text-xs text-muted tabular-nums">
          Created {shortTime(t.created_at)}
          {t.completed_at && <> · Completed {shortTime(t.completed_at)}</>}
          {t.stop_reason && <> · {t.stop_reason}</>}
        </p>
      </section>
      <section className="min-w-0">
        <h3 className="text-[11px] font-medium uppercase tracking-wider text-muted">
          Goals {goals && <span className="tabular-nums">({goals.filter((g) => g.met).length}/{goals.length} met)</span>}
        </h3>
        {error ? <ErrorNote message={error} /> : !goals ? <p className="mt-1 text-xs text-muted">Loading…</p>
          : !goals.length ? <p className="mt-1 text-xs text-muted">No goals.</p> : (
          <ol className="mt-1 space-y-1.5">
            {goals.map((g, i) => (
              <li key={g.id} className="flex gap-2">
                <span className="w-5 shrink-0 text-xs tabular-nums text-muted">{String(i + 1).padStart(2, "0")}</span>
                <span aria-label={g.met ? "met" : "not met"} className={`mt-0.5 grid size-4 shrink-0 place-items-center rounded-full border text-[10px] ${g.met ? "border-accent bg-accent text-bg" : "border-line"}`}>{g.met ? "✓" : ""}</span>
                <div className="min-w-0">
                  <p className={`break-words ${g.met ? "" : "text-fg"}`}>{g.text}</p>
                  {g.evidence && <p className="line-clamp-2 break-words text-xs text-muted">{g.evidence}</p>}
                </div>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}
