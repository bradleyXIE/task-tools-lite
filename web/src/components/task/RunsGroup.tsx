"use client";
import { time } from "@/lib/format";
import type { SessionsData } from "@/lib/types";
import { Tokens } from "./shared";

/** Selection key of a run session: `r<no>`, or `manual` for calls made outside a run. */
export const runKey = (run: number | null) => (run == null ? "manual" : `r${run}`);

/** The default run: the latest numbered one, else the last entry (manual calls). */
export function defaultRunKey(data: SessionsData | null): string | null {
  const list = data?.sessions ?? [];
  if (!list.length) return null;
  return runKey((list.filter((x) => x.run_no != null).at(-1) ?? list[list.length - 1]).run_no);
}

/** "Runs" group of the Sessions list: one card per run of the task agent, plus totals. */
export function RunsGroup({
  data, selected, live, onSelect,
}: { data: SessionsData | null; selected: string | null; live: boolean; onSelect: (key: string) => void }) {
  const list = data?.sessions ?? [];
  const latest = list.filter((x) => x.run_no != null).at(-1)?.run_no;
  return (
    <nav aria-label="Runs" className="space-y-2">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Runs</h3>
      {!list.length ? (
        <p className="rounded-lg border border-dashed border-line p-3 text-xs text-muted">
          {data ? "No runs yet. The agent has not run." : "Loading…"}
        </p>
      ) : (
        <ul className="flex gap-2 overflow-x-auto pb-1 md:flex-col md:overflow-visible md:pb-0">
          {list.map((s) => {
            const k = runKey(s.run_no);
            const on = k === selected;
            return (
              <li key={k} className="shrink-0 md:shrink">
                <button
                  type="button"
                  aria-current={on ? "true" : undefined}
                  onClick={() => onSelect(k)}
                  className={`w-44 rounded-lg border p-3 text-left text-xs transition md:w-full ${on ? "border-accent bg-accent/10" : "border-line bg-surface hover:bg-line/40"}`}
                >
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold">{s.label}</span>
                    {live && s.run_no != null && s.run_no === latest && (
                      <span className="inline-flex items-center gap-1 text-sky-600 dark:text-sky-300"><span className="size-1.5 animate-pulse rounded-full bg-current" aria-hidden />Live</span>
                    )}
                  </div>
                  <div className="mt-1 text-muted">{s.steps} steps · {s.tool_calls} calls{s.errors ? <span className="text-red-600 dark:text-red-400"> · {s.errors} err</span> : null}</div>
                  <Tokens input={s.input_tokens} output={s.output_tokens} className="mt-0.5 block text-muted" />
                  <div className="mt-0.5 text-muted">{time(s.started_at)}</div>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {data && list.length > 0 && (
        <p className="hidden rounded-lg border border-dashed border-line p-3 text-xs text-muted md:block">
          <span className="font-medium text-fg">Total</span><br />
          {data.totals.steps} steps · {data.totals.tool_calls} calls · {data.totals.errors} errors<br />
          <Tokens input={data.totals.input_tokens} output={data.totals.output_tokens} />
        </p>
      )}
    </nav>
  );
}
