"use client";
import { Fragment, memo, useEffect, useId, useMemo, useState } from "react";
import { clock, duration, fmtTokens } from "@/lib/format";
import type { ChatMessage } from "@/lib/types";
import { Markdown } from "../Markdown";
import { AlertIcon, ChevronIcon, Spinner } from "./icons";
import { MentionChip } from "./MentionChip";
import { splitMentions } from "./mentions";
import { useFullDetail } from "./useFullDetail";

/** The user's message: plain text (never Markdown), with `@[kind#id label]` tokens shown as small chips. */
export const UserBubble = memo(function UserBubble({ row }: { row: ChatMessage }) {
  const parts = useMemo(() => splitMentions(row.detail), [row.detail]);
  return (
    <div className="flex justify-end pt-2">
      <div className="max-w-[88%] sm:max-w-[80%]">
        <div className="whitespace-pre-wrap break-words rounded-2xl rounded-br-md border border-accent/25 bg-accent/10 px-3.5 py-2 text-sm">
          {parts.map((p, i) => (
            <Fragment key={i}>
              {p.type === "text" ? p.text : <MentionChip kind={p.kind} id={p.id} label={p.label} className="mx-0.5" />}
            </Fragment>
          ))}
        </div>
        <time dateTime={row.created_at} title={new Date(row.created_at).toLocaleString()} className="mt-1 block text-right text-[11px] tabular-nums text-muted">
          {clock(row.created_at)}
        </time>
      </div>
    </div>
  );
});

/** An assistant text block, rendered as Markdown (raw HTML is dropped by the renderer). */
export const AssistantText = memo(function AssistantText({ row }: { row: ChatMessage }) {
  return (
    <div className="min-w-0 max-w-[48rem]">
      <Markdown className="prose-chat">{row.detail}</Markdown>
    </div>
  );
});

/** Collapsed "Reasoning" row for a thinking block (UI only, never replayed to the model). */
export const ReasoningBlock = memo(function ReasoningBlock({ taskId, row }: { taskId: string; row: ChatMessage }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const d = useFullDetail(taskId, row);
  return (
    <div className="text-xs">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1 rounded text-muted hover:text-fg"
      >
        <ChevronIcon className={`size-3.5 transition-transform ${open ? "rotate-90" : ""}`} />
        Reasoning
      </button>
      {open && (
        <div id={id} className="mt-1 max-h-72 overflow-auto border-l-2 border-line pl-3 text-muted">
          <p className="whitespace-pre-wrap break-words italic">{d.text}</p>
          {d.truncated && (
            <button type="button" onClick={d.load} disabled={d.loading} className="mt-1 font-medium not-italic text-accent hover:underline disabled:opacity-60">
              {d.loading ? "Loading..." : "Load full text"}
            </button>
          )}
          {d.error && <p role="alert" className="mt-1 text-red-600 dark:text-red-400">{d.error}</p>}
        </div>
      )}
    </div>
  );
});

/** A failure inside a turn (LLM, HTTP or internal). */
export const ErrorRow = memo(function ErrorRow({ row }: { row: ChatMessage }) {
  return (
    <div className="flex max-w-[48rem] items-start gap-2 rounded-md border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-700 dark:text-red-300">
      <AlertIcon className="mt-0.5 size-4 shrink-0" />
      <p className="min-w-0 whitespace-pre-wrap break-words"><span className="font-semibold">Error: </span>{row.detail || row.summary}</p>
    </div>
  );
});

const END_NOTE: Record<string, string> = {
  stopped: "Stopped before the agent finished.",
  max_steps: "Reached the step limit for one message. Ask the agent to continue.",
  interrupted: "Interrupted before a final answer.",
  error: "The turn ended with an error.",
};

/** The end of a turn: a muted note for unusual endings and the token caption of the turn. */
export const EndRow = memo(function EndRow({ row, note }: { row: ChatMessage; note: boolean }) {
  const tokens = row.input_tokens > 0 || row.output_tokens > 0;
  if (!note && !tokens) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted">
      {note && (
        <span className="inline-flex items-center gap-1">
          <AlertIcon className="size-3.5" />
          {END_NOTE[row.summary] ?? row.summary}{row.detail ? ` ${row.detail}` : ""}
        </span>
      )}
      {tokens && (
        <span className="tabular-nums" title={`${row.input_tokens} input tokens, ${row.output_tokens} output tokens`}>
          input {fmtTokens(row.input_tokens)} &middot; output {fmtTokens(row.output_tokens)}
        </span>
      )}
    </div>
  );
});

/** Shown at the end of the transcript while a turn of this session runs. */
export function WorkingRow({ startedAt }: { startedAt: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const started = startedAt ? Date.parse(startedAt) : NaN;
  return (
    <div className="flex items-center gap-2 text-sm text-muted">
      <Spinner className="size-4" />
      <span>Working&hellip;</span>
      {!Number.isNaN(started) && <span className="text-xs tabular-nums">{duration((now - started) / 1000)}</span>}
    </div>
  );
}
