"use client";
import { memo, useId, useMemo, useState } from "react";
import type { ChatMessage } from "@/lib/types";
import type { ToolState } from "./blocks";
import { CheckIcon, ChevronIcon, CloseIcon, Spinner } from "./icons";
import { useFullDetail, type FullDetail } from "./useFullDetail";

const STATE_TEXT: Record<ToolState, { label: string; cls: string }> = {
  running: { label: "running", cls: "text-sky-600 dark:text-sky-300" },
  queued: { label: "queued", cls: "text-muted" },
  ok: { label: "ok", cls: "text-emerald-600 dark:text-emerald-400" },
  failed: { label: "failed", cls: "text-red-600 dark:text-red-400" },
  interrupted: { label: "interrupted", cls: "text-amber-600 dark:text-amber-400" },
};

function StateMark({ state }: { state: ToolState }) {
  const t = STATE_TEXT[state];
  return (
    <span className={`inline-flex w-4 shrink-0 justify-center ${t.cls}`}>
      {state === "running" ? <Spinner className="size-3.5" />
        : state === "ok" ? <CheckIcon className="size-3.5" />
        : state === "failed" ? <CloseIcon className="size-3.5" />
        : <span aria-hidden="true">&middot;</span>}
      <span className="sr-only">{t.label}</span>
    </span>
  );
}

/** `summary` is "<tool> <compact input>": keep the arguments. */
function compactArgs(use: ChatMessage | null, name: string): string {
  if (!use) return "";
  const s = (use.summary.startsWith(name) ? use.summary.slice(name.length) : use.summary).trim();
  return s === "{}" ? "" : s;
}

/** Pretty-print JSON when the text is JSON (tool inputs always are; outputs often); anything else stays as it is. */
function prettyDetail(text: string): string {
  const t = text.trimStart();
  if (t.length > 200_000 || !(t.startsWith("{") || t.startsWith("["))) return text;
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text; // truncated or not JSON
  }
}

function Section({ label, d, empty }: { label: string; d: FullDetail; empty: string }) {
  const text = useMemo(() => prettyDetail(d.text), [d.text]);
  return (
    <div>
      <div className="text-[11px] font-medium uppercase tracking-wide text-muted">{label}</div>
      {text ? (
        <pre className="mt-0.5 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-line/40 p-2 font-mono text-xs">{text}</pre>
      ) : (
        <p className="mt-0.5 text-muted">{empty}</p>
      )}
      {d.truncated && (
        <p className="mt-1 text-muted">
          Only the first part is shown.{" "}
          <button type="button" onClick={d.load} disabled={d.loading} className="font-medium text-accent hover:underline disabled:opacity-60">
            {d.loading ? "Loading..." : "Load full text"}
          </button>
        </p>
      )}
      {d.error && (
        <p role="alert" className="mt-1 text-red-600 dark:text-red-400">
          {d.error}{" "}
          <button type="button" onClick={d.load} className="font-medium underline">Retry</button>
        </p>
      )}
    </div>
  );
}

/** One tool call: header (state, name, compact arguments) that expands to the input and the output. */
export const ToolBlock = memo(function ToolBlock({
  taskId, use, result, state,
}: { taskId: string; use: ChatMessage | null; result: ChatMessage | null; state: ToolState }) {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const name = use?.tool_name || result?.tool_name || "tool";
  const input = useFullDetail(taskId, use);
  const output = useFullDetail(taskId, result);
  const note = STATE_TEXT[state];
  const emptyOutput = state === "running" ? "Waiting for the result..." : state === "queued" ? "Waiting for earlier tool calls..." : state === "interrupted" ? "No result was recorded." : "(no output)";
  return (
    <div className="rounded-md border border-line bg-surface text-xs">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left hover:bg-line/30"
      >
        <StateMark state={state} />
        <code className="shrink-0 font-semibold">{name}</code>
        <span className="min-w-0 flex-1 truncate font-mono text-muted">{compactArgs(use, name)}</span>
        {state !== "ok" && <span aria-hidden="true" className={`shrink-0 ${note.cls}`}>{note.label}</span>}
        <ChevronIcon className={`size-3.5 shrink-0 text-muted transition-transform ${open ? "rotate-90" : ""}`} />
      </button>
      {open && (
        <div id={bodyId} className="space-y-2 border-t border-line px-2.5 pb-2.5 pt-2">
          {use && <Section label="Input" d={input} empty="(no input)" />}
          <Section label={state === "failed" ? "Error" : "Output"} d={output} empty={emptyOutput} />
        </div>
      )}
    </div>
  );
});
