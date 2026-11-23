"use client";
import { useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { duration, fmtTokens, time } from "@/lib/format";
import type { Goal, Hint, SessionTotals, Task } from "@/lib/types";
import { AskButton } from "../chat/ChatBridge";
import { Markdown } from "../Markdown";

/**
 * Overview, laid out as an operator console: a metrics strip, the goal checklist as the main column,
 * and a narrow rail for the brief, hints and timeline. Hairline sections instead of nested cards.
 */
export function OverviewTab({
  task, totals, goals, hints, loadingGoals, loadingHints, terminal, act,
}: {
  task: Task;
  totals?: SessionTotals;
  goals: Goal[] | null;
  hints: Hint[] | null;
  loadingGoals: boolean;
  loadingHints: boolean;
  terminal: boolean;
  act: (fn: () => Promise<unknown>, after?: () => void) => Promise<void>;
}) {
  const id = task.id;
  return (
    <div className="space-y-4">
      <MetricsStrip task={task} totals={totals} />

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-4">
          <Panel title="Goals" aside={<span className="font-mono tabular-nums">{task.goals_met}/{task.goals_total} met</span>}>
            {loadingGoals && !goals ? <Quiet>Loading…</Quiet> : !goals?.length ? <Quiet>No goals defined.</Quiet> : (
              <ol className="divide-y divide-line">
                {goals.map((g, i) => (
                  <GoalRow key={g.id} g={g} n={i + 1} canMark={!g.met && !terminal}
                    onMark={() => { const ev = prompt("Evidence (optional)") ?? undefined; act(() => api.tasks.markGoalMet(id, g.id, ev)); }} />
                ))}
              </ol>
            )}
            <InlineAdd label="New goal" placeholder="Add a goal…" action="Add"
              onSubmit={(text, done) => act(() => api.tasks.addGoals(id, [text]), done)} />
          </Panel>

          {task.summary_report && (
            <Panel title="Summary">
              <div className="px-4 py-3"><Markdown className="prose-md-sm">{task.summary_report}</Markdown></div>
            </Panel>
          )}
        </div>

        <aside className="min-w-0 space-y-4">
          <Panel title="Brief">
            <div className="space-y-2 px-4 py-3 text-xs leading-relaxed">
              <p className="break-words">{task.goal}</p>
              {task.description && <p className="border-l-2 border-accent/60 pl-3 text-muted">{task.description}</p>}
            </div>
          </Panel>

          <Panel title="Hints" aside={hints?.length ? <span className="font-mono tabular-nums">{hints.length}</span> : null}>
            {loadingHints && !hints ? <Quiet>Loading…</Quiet> : hints?.length ? (
              <ul className="max-h-60 divide-y divide-line overflow-y-auto">
                {hints.map((h) => (
                  <li key={h.id} className="px-4 py-2 text-xs">
                    <p className="break-words">{h.text}</p>
                    <time className="mt-0.5 block font-mono text-[10px] text-muted">{time(h.created_at)}</time>
                  </li>
                ))}
              </ul>
            ) : null}
            <InlineAdd label="New hint" placeholder={hints?.length ? "Nudge the agent…" : "No hints yet. Nudge the agent…"} action="Send"
              onSubmit={(text, done) => act(() => api.tasks.addHint(id, text), done)} />
          </Panel>

          <Panel title="Timeline">
            <dl className="space-y-1.5 px-4 py-3 text-xs">
              <Kv k="Created" v={time(task.created_at)} />
              {task.completed_at && <Kv k="Completed" v={time(task.completed_at)} />}
              <Kv k="Timeout" v={task.timeout_seconds ? duration(task.timeout_seconds) : "none"} />
              {task.stop_reason && <Kv k="Stop reason" v={<code className="font-mono">{task.stop_reason}</code>} />}
            </dl>
          </Panel>
        </aside>
      </div>
    </div>
  );
}

/* ── metrics ─────────────────────────────────────────────── */

function MetricsStrip({ task, totals }: { task: Task; totals?: SessionTotals }) {
  const pct = task.goals_total ? Math.round((task.goals_met / task.goals_total) * 100) : 0;
  return (
    <dl className="grid grid-cols-2 overflow-hidden rounded-lg border border-line bg-surface sm:grid-cols-4 [&>div]:border-line max-sm:[&>div:nth-child(odd)]:border-r max-sm:[&>div:nth-child(-n+2)]:border-b sm:[&>div:not(:last-child)]:border-r">
      <Metric label="Goals" value={<>{task.goals_met}<span className="text-muted">/{task.goals_total}</span></>}>
        <div className="mt-2 flex gap-0.5" aria-hidden>
          {Array.from({ length: Math.max(task.goals_total, 1) }, (_, i) => (
            <span key={i} className={`h-1 flex-1 rounded-full ${i < task.goals_met ? "bg-accent" : "bg-line"}`} />
          ))}
        </div>
        <span className="sr-only">{pct}% of goals met</span>
      </Metric>
      <Metric label="Run time" value={duration(task.run_seconds)}
        sub={task.timeout_seconds ? `of ${duration(task.timeout_seconds)} budget` : "no timeout"} />
      <Metric label="Steps" value={totals ? totals.steps : "–"} sub={totals ? `${totals.tool_calls} tool calls` : "no runs yet"} />
      <Metric label="Tokens" value={totals ? fmtTokens(totals.input_tokens + totals.output_tokens) : "–"}
        sub={totals ? `↑${fmtTokens(totals.input_tokens)} in · ↓${fmtTokens(totals.output_tokens)} out` : ""} />
    </dl>
  );
}

function Metric({ label, value, sub, children }: { label: string; value: ReactNode; sub?: string; children?: ReactNode }) {
  return (
    <div className="min-w-0 px-4 py-3">
      <dt className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">{label}</dt>
      <dd className="mt-1 font-mono text-xl font-semibold leading-none tabular-nums tracking-tight">{value}</dd>
      {sub && <dd className="mt-1.5 truncate text-[11px] text-muted">{sub}</dd>}
      {children}
    </div>
  );
}

/* ── goals ───────────────────────────────────────────────── */

function GoalRow({ g, n, canMark, onMark }: { g: Goal; n: number; canMark: boolean; onMark: () => void }) {
  const [open, setOpen] = useState(false);
  const more = !!(g.evidence || g.report);
  return (
    <li className="chat-row group px-4 py-2.5">
      <div className="flex items-start gap-3">
        <span className="mt-px w-5 shrink-0 font-mono text-[11px] tabular-nums text-muted">{String(n).padStart(2, "0")}</span>
        <span aria-hidden className={`mt-0.5 grid size-4 shrink-0 place-items-center rounded-full border text-[10px] font-bold ${g.met ? "border-transparent bg-accent text-bg" : "border-muted/60 text-transparent"}`}>✓</span>
        <span className="sr-only">{g.met ? "met" : "not met"}</span>
        <div className="min-w-0 flex-1">
          <button type="button" disabled={!more} aria-expanded={more ? open : undefined} onClick={() => setOpen((o) => !o)}
            className="block w-full text-left text-sm leading-snug disabled:cursor-default">
            <span className={g.met ? "text-fg/80" : ""}>{g.text}</span>
          </button>
          {g.evidence && !open && <p className="mt-0.5 truncate text-xs text-muted">{g.evidence}</p>}
          {open && (
            <div className="mt-2 space-y-2">
              {g.evidence && <p className="whitespace-pre-wrap break-words text-xs text-muted"><span className="font-semibold text-fg/70">Evidence · </span>{g.evidence}</p>}
              {g.report && <div className="rounded-md border border-line bg-bg px-3 py-2"><Markdown className="prose-md-sm">{g.report}</Markdown></div>}
            </div>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {g.met && g.met_at && <time className="hidden font-mono text-[10px] text-muted xl:block">{time(g.met_at)}</time>}
          <span className="row-actions flex items-center gap-1">
            <AskButton kind="goal" id={g.id} label={g.text} />
            {canMark && (
              <button type="button" onClick={onMark}
                className="rounded-md border border-line px-1.5 py-0.5 text-xs font-medium text-muted hover:border-accent hover:text-accent">Mark met</button>
            )}
          </span>
          {more && (
            <button type="button" aria-label={open ? "Collapse goal" : "Expand goal"} onClick={() => setOpen((o) => !o)}
              className="grid size-6 place-items-center rounded text-muted hover:bg-line/50 hover:text-fg">
              <span aria-hidden className={`text-xs transition-transform ${open ? "rotate-90" : ""}`}>▸</span>
            </button>
          )}
        </div>
      </div>
    </li>
  );
}

/* ── primitives ──────────────────────────────────────────── */

function Panel({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="overflow-hidden rounded-lg border border-line bg-surface">
      <header className="flex items-center gap-2 border-b border-line px-4 py-2">
        <h2 className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">{title}</h2>
        {aside && <div className="ml-auto text-[11px] text-muted">{aside}</div>}
      </header>
      {children}
    </section>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <p className="px-4 py-4 text-xs text-muted">{children}</p>;
}

function Kv({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-muted">{k}</dt>
      <dd className="min-w-0 truncate text-right tabular-nums">{v}</dd>
    </div>
  );
}

/** One-line input that sits flush at the bottom of a panel. */
function InlineAdd({ label, placeholder, action, onSubmit }: {
  label: string; placeholder: string; action: string; onSubmit: (text: string, done: () => void) => void;
}) {
  const [text, setText] = useState("");
  return (
    <form className="flex items-center gap-2 border-t border-line px-2 py-1.5 transition focus-within:bg-accent/5 focus-within:shadow-[inset_2px_0_0_var(--accent)]"
      onSubmit={(e) => { e.preventDefault(); const v = text.trim(); if (v) onSubmit(v, () => setText("")); }}>
      <span aria-hidden className="pl-2 font-mono text-sm text-accent">+</span>
      <input aria-label={label} value={text} onChange={(e) => setText(e.target.value)} placeholder={placeholder}
        className="min-w-0 flex-1 bg-transparent py-1 text-sm placeholder:text-muted focus-visible:outline-none" />
      <button type="submit" disabled={!text.trim()}
        className="rounded-md px-2 py-1 text-xs font-medium text-accent hover:bg-accent/10 disabled:text-muted disabled:opacity-0">{action}</button>
    </form>
  );
}
