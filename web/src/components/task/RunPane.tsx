"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { time } from "@/lib/format";
import type { Session, TaskEvent } from "@/lib/types";
import { Markdown } from "../Markdown";
import { Card, Empty, ErrorNote, Loading } from "../ui";
import { Disclosure, JsonBlock, ToolRow, Tokens, outputOk } from "./shared";

const VERBOSE_KEY = "runpane.verbose";

/** Extra fields of an `llm` event output, written by the runner for the verbose view (absent on older runs). */
interface LlmRecord {
  stop_reason?: string | null;
  content?: { type: string; text?: string; thinking?: string; id?: string; name?: string; input?: unknown }[];
  request?: { messages?: number; tools?: string[]; system?: string };
}
const llmRecord = (ev?: TaskEvent): LlmRecord => (ev?.output as LlmRecord | null) ?? {};

type Item =
  | { type: "step"; step: number; llm?: TaskEvent; tools: TaskEvent[] }
  | { type: "note"; ev: TaskEvent }
  | { type: "manual"; ev: TaskEvent };

function buildTimeline(events: TaskEvent[], manual: boolean): Item[] {
  const items: Item[] = [];
  const steps = new Map<number, Extract<Item, { type: "step" }>>();
  for (const ev of events) {
    if (manual) { items.push({ type: "manual", ev }); continue; }
    if (ev.step != null && (ev.kind === "llm" || ev.kind === "tool_call")) {
      let g = steps.get(ev.step);
      if (!g) { g = { type: "step", step: ev.step, tools: [] }; steps.set(ev.step, g); items.push(g); }
      if (ev.kind === "llm") g.llm = ev; else g.tools.push(ev);
    } else items.push({ type: "note", ev });
  }
  return items;
}

const usage = (ev?: TaskEvent) => {
  const u = (ev?.output as { usage?: { input_tokens?: number; output_tokens?: number } } | null)?.usage;
  return { i: u?.input_tokens ?? 0, o: u?.output_tokens ?? 0 };
};
const llmText = (ev?: TaskEvent) => {
  const t = (ev?.output as { text?: unknown } | null)?.text;
  return typeof t === "string" ? t : "";
};

const toolData = (e: TaskEvent) => ({
  id: e.id, name: e.tool_name || e.kind, ok: outputOk(e.output, e.kind), input: e.input, output: e.output,
  askable: e.kind === "tool_call",
});

/** Timeline of one run of the task agent (steps with the model's text and its tool calls). Mount with `key=<run>`. */
export function RunPane({
  session, events, loading, error, sessionsError, live,
}: {
  session: Session;
  events: TaskEvent[];
  loading: boolean;
  error: string;
  sessionsError: string;
  live: boolean;
}) {
  const runEvents = useMemo(
    () => events.filter((e) => (session.run_no == null ? e.run_no == null : e.run_no === session.run_no)),
    [events, session.run_no],
  );
  const timeline = useMemo(() => buildTimeline(runEvents, session.run_no == null), [runEvents, session.run_no]);

  // Follow the bottom only while the reader is there.
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const onScroll = () => {
    const el = scroller.current;
    if (el) pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  };
  useEffect(() => {
    const el = scroller.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [runEvents.length]);

  const [open, setOpen] = useState<Set<string>>(new Set());
  const [verbose, setVerbose] = useState(false);
  useEffect(() => { try { setVerbose(localStorage.getItem(VERBOSE_KEY) === "1"); } catch {} }, []);
  const flipVerbose = () => setVerbose((v) => {
    try { localStorage.setItem(VERBOSE_KEY, v ? "0" : "1"); } catch {}
    return !v;
  });
  // Verbose shows everything expanded; a row the reader explicitly toggled stays as they left it.
  const isOpen = (k: string) => (verbose ? !open.has(k) : open.has(k));
  const toggle = (k: string) => setOpen((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });

  return (
    <Card className="flex min-h-0 min-w-0 flex-1 flex-col gap-3">
      <div className="flex items-center gap-3">
        <h2 className="text-sm font-semibold">{session.label}</h2>
        {live && <span className="inline-flex items-center gap-1 text-xs text-sky-600 dark:text-sky-300"><span className="size-1.5 animate-pulse rounded-full bg-current" aria-hidden />Live</span>}
        <Tokens input={session.input_tokens} output={session.output_tokens} className="ml-auto text-xs text-muted" />
        <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted" title="Show each step's full LLM response, the request it answered, and every tool result expanded">
          <input type="checkbox" role="switch" aria-label="Verbose" checked={verbose} onChange={() => { setOpen(new Set()); flipVerbose(); }} className="size-3.5 accent-[var(--accent)]" />
          Verbose
        </label>
      </div>
      <ErrorNote message={error || sessionsError} />
      {loading && !events.length ? <Loading /> : !timeline.length ? <Empty>No events in this session.</Empty> : (
        <div ref={scroller} onScroll={onScroll} tabIndex={0} aria-label="Session timeline" className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
          {timeline.map((it, idx) => {
            if (it.type === "note") return <Note key={`n${it.ev.id}`} ev={it.ev} />;
            if (it.type === "manual") return (
              <ul key={`m${it.ev.id}`}><ToolRow t={toolData(it.ev)} open={isOpen(it.ev.id)} onToggle={() => toggle(it.ev.id)} /></ul>
            );
            const u = usage(it.llm);
            const text = llmText(it.llm);
            const lk = `l${it.step}-${idx}`;
            const rec = llmRecord(it.llm);
            return (
              <section key={`s${it.step}`} aria-label={`Step ${it.step}`} className="space-y-2">
                <header className="flex items-center gap-2 text-xs">
                  <h3 className="rounded bg-line/60 px-1.5 py-0.5 font-semibold">Step {it.step}</h3>
                  {it.llm && <time className="text-muted">{time(it.llm.created_at)}</time>}
                  {verbose && rec.stop_reason && <code className="rounded bg-line/40 px-1 text-[11px] text-muted" title="stop_reason">{rec.stop_reason}</code>}
                  {verbose && rec.request?.messages != null && (
                    <span className="text-muted" title="Messages sent / tools offered in this request">{rec.request.messages} msgs · {rec.request.tools?.length ?? 0} tools</span>
                  )}
                  {it.llm && <Tokens input={u.i} output={u.o} className="ml-auto text-muted" />}
                </header>
                {verbose && <VerboseStep rec={rec} hasLlm={!!it.llm} />}
                {text && (
                  <div className="rounded-md bg-violet-500/5 p-2 text-sm">
                    <div className={isOpen(lk) ? "" : "line-clamp-3"}><Markdown className="prose-md-sm">{text}</Markdown></div>
                    {(text.length > 220 || text.split("\n").length > 3) && (
                      <button type="button" aria-expanded={isOpen(lk)} onClick={() => toggle(lk)} className="mt-1 text-xs font-medium text-accent hover:underline">
                        {isOpen(lk) ? "Show less" : "Show more"}
                      </button>
                    )}
                  </div>
                )}
                {it.tools.length > 0 && (
                  <ul className="space-y-1.5">
                    {it.tools.map((e) => (
                      <ToolRow key={e.id} t={toolData(e)} open={isOpen(e.id)} onToggle={() => toggle(e.id)} />
                    ))}
                  </ul>
                )}
              </section>
            );
          })}
        </div>
      )}
    </Card>
  );
}

/** Verbose extras for one step: thinking, the request summary (system prompt on step 1) and the raw response blocks. */
function VerboseStep({ rec, hasLlm }: { rec: LlmRecord; hasLlm: boolean }) {
  if (!hasLlm) return null;
  if (!rec.content) {
    return <p className="text-[11px] text-muted">Full response not recorded for this run (it ran before verbose logging was added).</p>;
  }
  const thinking = rec.content.filter((b) => b.type === "thinking" && b.thinking).map((b) => b.thinking).join("\n\n");
  return (
    <div className="space-y-2 rounded-md border border-dashed border-line p-2">
      {thinking && (
        <div>
          <div className="text-[11px] font-medium uppercase tracking-wide text-muted">Thinking</div>
          <p className="mt-0.5 max-h-72 overflow-auto whitespace-pre-wrap break-words text-xs italic text-muted">{thinking}</p>
        </div>
      )}
      {rec.request?.system && (
        <Disclosure label={`System prompt (${rec.request.system.length.toLocaleString()} chars, same for every step of this run)`}>
          <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded bg-line/40 p-2 font-mono text-xs">{rec.request.system}</pre>
        </Disclosure>
      )}
      {!!rec.request?.tools?.length && (
        <Disclosure label={`Tools offered (${rec.request.tools.length})`}>
          <p className="break-words font-mono text-[11px] text-muted">{rec.request.tools.join(", ")}</p>
        </Disclosure>
      )}
      <Disclosure label={`Raw response (${rec.content.length} block${rec.content.length === 1 ? "" : "s"})`}>
        <JsonBlock label="content" v={rec.content} />
      </Disclosure>
    </div>
  );
}

function Note({ ev }: { ev: TaskEvent }) {
  const o = ev.output as { status?: string; message?: string; text?: string } | string | null;
  const msg = typeof o === "string" ? o : o?.message ?? o?.text ?? o?.status ?? "";
  const color = ev.kind === "error" ? "text-red-600 dark:text-red-400" : "text-sky-600 dark:text-sky-400";
  return (
    <div className="flex flex-wrap items-baseline gap-x-2 border-l-2 border-line pl-2 text-xs text-muted">
      <span className={`font-medium ${color}`}>{ev.kind}</span>
      {msg ? <span className="min-w-0 break-words">{String(msg)}</span> : <JsonBlock label="data" v={ev.output ?? ev.input} />}
      <time className="ml-auto">{time(ev.created_at)}</time>
    </div>
  );
}
