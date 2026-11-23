"use client";
import {
  Fragment, memo, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore,
  type KeyboardEvent, type ReactNode, type RefObject,
} from "react";
import { errMsg } from "@/lib/api";
import { duration } from "@/lib/format";
import type { SideQuestion } from "@/lib/types";
import { useMedia } from "@/lib/useMedia";
import { Markdown } from "../Markdown";
import { Button, ErrorNote } from "../ui";
import { ConfirmDialog } from "./Dialog";
import type { ChatDrafts } from "./drafts";
import { AlertIcon, ArrowUpIcon, CloseIcon, Spinner, StopIcon, TrashIcon } from "./icons";
import { MentionChip } from "./MentionChip";
import { MAX_MENTIONS, parseMentions, splitMentions } from "./mentions";
import { MentionTextarea } from "./MentionTextarea";
import { SidePanelIcon } from "./sideIcons";
import { MAX_SIDE_CHARS, STATUS_META, hhmm, parseSideCommand, sideDraftKey } from "./sideLogic";
import type { SideQuestions } from "./useSideQuestions";

const DESKTOP = "(min-width: 768px)"; // Tailwind `md`: below it the panel is a bottom sheet
const PIN_PX = 80; // within this distance of the bottom the list follows new content
const MIN_PX = 280;
const MAX_FRAC = 0.65; // the chat keeps at least 35 %
const DEFAULT_FRAC = 0.38;
const FRAC_KEY = "task-tools.side-panel.frac";

function Kbd({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <kbd className={`rounded border border-line bg-line/40 px-1 py-px font-mono text-[10px] font-medium text-muted ${className}`}>{children}</kbd>
  );
}

/** Header button of the chat: toggles the panel. Shows a spinner while an answer is being written and a dot when one arrived unseen. */
export function SideToggle({
  open, running, attention, controls, onToggle,
}: { open: boolean; running: boolean; attention: boolean; controls: string; onToggle: () => void }) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      aria-controls={open ? controls : undefined}
      title="Ask a side question while the review agent keeps working (/btw)"
      className={`relative inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs font-medium transition ${
        open ? "border-accent bg-accent/10 text-accent" : "border-line bg-surface hover:bg-line/50"
      }`}
    >
      {running ? <Spinner className="size-3.5" /> : <SidePanelIcon className="size-3.5" />}
      Side question
      <Kbd className="hidden sm:inline">/btw</Kbd>
      {running && <span className="sr-only">(answering)</span>}
      {attention && !open && (
        <>
          <span aria-hidden="true" className="absolute -right-1 -top-1 size-2.5 rounded-full bg-accent ring-2 ring-surface" />
          <span className="sr-only">(new answer)</span>
        </>
      )}
    </button>
  );
}

function IconButton({ label, disabled, onClick, children }: { label: string; disabled?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className="grid size-8 shrink-0 place-items-center rounded-md text-muted transition hover:bg-line hover:text-fg disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-muted"
    >
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ shells: split column (desktop) and bottom sheet (mobile) */

function readFrac(): number {
  try {
    const v = Number(window.localStorage.getItem(FRAC_KEY));
    if (v >= 0.2 && v <= MAX_FRAC) return v;
  } catch {}
  return DEFAULT_FRAC;
}

function saveFrac(f: number) {
  try { window.localStorage.setItem(FRAC_KEY, f.toFixed(3)); } catch {}
}

/** A share of the pane's width, at least `MIN_PX` and at most `MAX_FRAC`. */
const clampFrac = (f: number, width: number) =>
  Math.min(MAX_FRAC, Math.max(width > 0 ? Math.min(MAX_FRAC, MIN_PX / width) : 0.2, f));

/**
 * Focus moves into the panel when it opens (the message box, or the panel itself on touch screens, where it would
 * raise the keyboard) and back to what had it before when it closes. A dialog root is opened as a modal here and always
 * takes the focus; with `enabled` false an inline panel leaves the focus alone (it was carried over from another chat session).
 */
function useFocusScope(ref: RefObject<HTMLElement | null>, enabled = true) {
  const opener = useRef<HTMLElement | null | undefined>(undefined);
  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    if (!enabled && !(root instanceof HTMLDialogElement)) return;
    if (opener.current === undefined) { // not again in React's dev-mode second run
      const a = document.activeElement;
      opener.current = a instanceof HTMLElement && a !== document.body ? a : null;
    }
    if (root instanceof HTMLDialogElement && !root.open) root.showModal();
    const touch = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
    const input = touch ? null : root.querySelector<HTMLElement>("textarea:not([disabled])");
    (input ?? root).focus({ preventScroll: true });
    return () => {
      const back = opener.current;
      if (back?.isConnected) back.focus({ preventScroll: true });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref]);
}

/** Drag, arrow keys (Shift = bigger steps) or double-click (reset) to resize. The handle is the panel's left edge (inside it, so it never covers the chat's scrollbar). */
function SplitHandle({ frac, onChange }: { frac: number; onChange: (f: number) => void }) {
  const latest = useRef(frac);
  latest.current = frac;
  const dragging = useRef(false);
  const pane = (el: Element) => el.closest<HTMLElement>("[data-side-split]");
  const mark = (el: Element, on: boolean) => {
    const p = pane(el);
    if (!p) return;
    if (on) p.dataset.dragging = "true"; else delete p.dataset.dragging;
  };
  const end = (el: Element) => {
    if (!dragging.current) return;
    dragging.current = false;
    mark(el, false);
    saveFrac(latest.current);
  };
  const step = (el: Element, delta: number) => {
    const w = pane(el)?.getBoundingClientRect().width ?? 0;
    const next = clampFrac(latest.current + delta, w);
    onChange(next);
    saveFrac(next);
  };
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize side question panel"
      aria-valuemin={20}
      aria-valuemax={Math.round(MAX_FRAC * 100)}
      aria-valuenow={Math.round(frac * 100)}
      tabIndex={0}
      title="Drag to resize, double-click to reset"
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        dragging.current = true;
        mark(e.currentTarget, true);
      }}
      onPointerMove={(e) => {
        if (!dragging.current) return;
        const box = pane(e.currentTarget)?.getBoundingClientRect();
        if (box && box.width > 0) onChange(clampFrac((box.right - e.clientX) / box.width, box.width));
      }}
      onPointerUp={(e) => end(e.currentTarget)}
      onPointerCancel={(e) => end(e.currentTarget)}
      onLostPointerCapture={(e) => end(e.currentTarget)}
      onDoubleClick={() => { onChange(DEFAULT_FRAC); saveFrac(DEFAULT_FRAC); }}
      onKeyDown={(e) => {
        const big = e.shiftKey ? 0.1 : 0.03;
        if (e.key === "ArrowLeft") { e.preventDefault(); step(e.currentTarget, big); }
        else if (e.key === "ArrowRight") { e.preventDefault(); step(e.currentTarget, -big); }
      }}
      className="group absolute inset-y-0 -left-px z-10 w-2 cursor-col-resize touch-none outline-none"
    >
      <span className="absolute inset-y-0 left-0 w-0.5 bg-transparent transition group-hover:bg-accent/50 group-focus-visible:bg-accent group-active:bg-accent" />
    </div>
  );
}

function InlineShell({
  id, titleId, moveFocus, onClose, children,
}: { id: string; titleId: string; moveFocus: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  const [frac, setFrac] = useState(readFrac);
  useFocusScope(ref, moveFocus);
  return (
    <aside
      ref={ref}
      id={id}
      aria-labelledby={titleId}
      tabIndex={-1}
      onKeyDown={(e: KeyboardEvent) => {
        // Escape closes the panel unless something inside already used it (the @ picker) or a dialog on top is closing.
        if (e.key !== "Escape" || e.defaultPrevented || e.nativeEvent.isComposing) return;
        if ((e.target as Element).closest("dialog")) return;
        e.preventDefault();
        onClose();
      }}
      style={{ width: `${(frac * 100).toFixed(2)}%`, minWidth: MIN_PX, maxWidth: `${MAX_FRAC * 100}%` }}
      className="relative flex shrink-0 flex-col border-l border-line outline-none"
    >
      <SplitHandle frac={frac} onChange={setFrac} />
      {children}
    </aside>
  );
}

function SheetShell({ id, titleId, onClose, children }: { id: string; titleId: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useFocusScope(ref);
  // The native dialog gives the focus trap, the inert page behind it and Escape (which fires `close`).
  return (
    <dialog
      ref={ref}
      id={id}
      aria-labelledby={titleId}
      tabIndex={-1}
      onClose={onClose}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      className="side-sheet fixed inset-x-0 bottom-0 top-auto m-0 h-[85dvh] max-h-[85dvh] w-full max-w-full overflow-hidden rounded-t-2xl border-0 border-t border-line bg-surface p-0 text-fg shadow-2xl outline-none backdrop:bg-black/40"
    >
      <div className="flex h-full min-h-0 flex-col">
        <span aria-hidden="true" className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-line" />
        {children}
      </div>
    </dialog>
  );
}

/* ------------------------------------------------------------------ one exchange */

function Note({ tone, children }: { tone: "red" | "amber"; children: ReactNode }) {
  const cls = tone === "red"
    ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
    : "border-amber-500/30 bg-amber-500/10 text-amber-900 dark:text-amber-200";
  return (
    <div className={`flex items-start gap-2 rounded-md border px-3 py-2 text-sm ${cls}`}>
      <AlertIcon className="mt-0.5 size-4 shrink-0" />
      <p className="min-w-0 whitespace-pre-wrap break-words">{children}</p>
    </div>
  );
}

function Answering({ since }: { since: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const started = Date.parse(since);
  return (
    <div className="flex items-center gap-2 text-sm text-muted">
      <Spinner className="size-4" />
      <span>Answering...</span>
      {!Number.isNaN(started) && <span className="text-xs tabular-nums">{duration((now - started) / 1000)}</span>}
    </div>
  );
}

/** A question (muted bubble, right), its status, model and context time, then the answer as Markdown or the failure. */
const SideCard = memo(function SideCard({ q }: { q: SideQuestion }) {
  const parts = useMemo(() => splitMentions(q.question), [q.question]);
  const meta = STATUS_META[q.status] ?? STATUS_META.failed;
  const ctx = hhmm(q.context_at);
  const tokens = q.input_tokens > 0 || q.output_tokens > 0 ? `${q.input_tokens} input tokens, ${q.output_tokens} output tokens` : "";
  return (
    <li className="space-y-2">
      <div className="flex justify-end">
        <div className="max-w-[88%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-line/60 px-3.5 py-2 text-sm">
          {parts.map((p, i) => (
            <Fragment key={i}>
              {p.type === "text" ? p.text : <MentionChip kind={p.kind} id={p.id} label={p.label} className="mx-0.5" />}
            </Fragment>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
        <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 font-medium ${meta.cls}`}>
          {q.status === "running" && <Spinner className="size-3" />}
          {meta.label}
        </span>
        {q.model && <span className="max-w-[10rem] truncate" title={tokens ? `${q.model} - ${tokens}` : q.model}>{q.model}</span>}
        {ctx && (
          <span className="tabular-nums" title={`The context snapshot was taken at ${new Date(q.context_at).toLocaleString()}`}>
            Context {ctx}
          </span>
        )}
      </div>
      {q.status === "running" && <Answering since={q.created_at} />}
      {q.answer.trim() ? (
        <div className="min-w-0"><Markdown className="prose-chat">{q.answer}</Markdown></div>
      ) : q.status === "completed" ? (
        <p className="text-sm text-muted">(no answer)</p>
      ) : null}
      {q.status === "failed" && <Note tone="red">{q.error || "The side question failed."}</Note>}
      {q.status === "interrupted" && <Note tone="amber">{q.error || "Interrupted by a server restart."}</Note>}
      {q.status === "cancelled" && <p className="text-xs text-muted">Stopped before an answer was finished.</p>}
    </li>
  );
});

/* ------------------------------------------------------------------ list */

function EmptyState() {
  return (
    <div className="mx-auto flex w-full max-w-xs flex-col items-center gap-3 py-8 text-center">
      <span className="grid size-10 place-items-center rounded-full bg-accent/10 text-accent">
        <SidePanelIcon className="size-5" />
      </span>
      <div>
        <h3 className="text-sm font-semibold">Ask a quick question anytime</h3>
        <p className="mt-1 text-sm text-muted">Works while the review agent is still working. It does not change the main conversation.</p>
      </div>
    </div>
  );
}

function SideList({ side }: { side: SideQuestions }) {
  const { items, loaded, loadError, pollError, hasMore, loadingOlder, olderError, pinSignal, loadOlder, refresh } = side;
  const scroller = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const lastHeight = useRef(0);
  const firstId = useRef<string | undefined>(undefined);

  // Follow the newest exchange: its bottom when it fits, else its top - an answer longer than the list is read from the
  // start, not from its last line.
  const follow = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const last = content.current?.querySelector<HTMLElement>("ol > li:last-child");
    const bottom = el.scrollHeight - el.clientHeight;
    el.scrollTop = last ? Math.max(0, Math.min(bottom, last.offsetTop - 12)) : bottom;
  }, []);

  // After every change of the list: older rows prepended above push the content down by exactly the height they add
  // (keep the view where it was); otherwise follow the bottom while the user has not scrolled away from it.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const first = items[0]?.id;
    const prepended = firstId.current !== undefined && first !== undefined && Number(first) < Number(firstId.current);
    if (prepended) el.scrollTop += el.scrollHeight - lastHeight.current;
    else if (pinned.current) follow();
    firstId.current = first;
    lastHeight.current = el.scrollHeight;
  }, [items, loaded, follow]);

  // Late layout changes (Markdown settling, a row growing) keep a pinned view at the bottom.
  useEffect(() => {
    const el = scroller.current;
    const inner = content.current;
    if (!el || !inner || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (pinned.current) follow();
      lastHeight.current = el.scrollHeight;
    });
    ro.observe(el);
    ro.observe(inner);
    return () => ro.disconnect();
  }, [follow]);

  // The user just sent a question: show it and follow again.
  useEffect(() => {
    if (!pinSignal) return;
    pinned.current = true;
    follow();
  }, [pinSignal, follow]);

  function onScroll() {
    const el = scroller.current;
    if (!el) return;
    pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight <= PIN_PX;
    lastHeight.current = el.scrollHeight;
    if (el.scrollTop <= 80 && hasMore && !loadingOlder) void loadOlder();
  }

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={scroller}
        role="log"
        aria-live="off"
        aria-label="Side questions and answers"
        tabIndex={0}
        onScroll={onScroll}
        className="scroll-contain absolute inset-0 overflow-y-auto"
      >
        <div ref={content} className="flex w-full flex-col gap-4 px-3 py-4">
          {!loaded ? (
            loadError ? (
              <div className="space-y-2 py-8 text-center text-sm">
                <p role="alert" className="text-red-700 dark:text-red-300">{loadError}</p>
                <button type="button" onClick={() => void refresh()} className="rounded-md border border-line bg-surface px-3 py-1.5 font-medium hover:bg-line/50">Retry</button>
              </div>
            ) : (
              <p className="py-8 text-center text-sm text-muted" aria-busy="true">Loading&hellip;</p>
            )
          ) : (
            <>
              {hasMore && (
                <div className="text-center">
                  <button
                    type="button"
                    onClick={() => void loadOlder()}
                    disabled={loadingOlder}
                    className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1 text-xs font-medium text-muted hover:text-fg disabled:opacity-60"
                  >
                    {loadingOlder && <Spinner className="size-3" />}
                    {loadingOlder ? "Loading earlier questions..." : "Load earlier questions"}
                  </button>
                  {olderError && <p role="alert" className="mt-1 text-xs text-red-700 dark:text-red-300">{olderError}</p>}
                </div>
              )}
              {items.length === 0 ? (
                <EmptyState />
              ) : (
                <ol aria-label="Side questions" className="flex flex-col gap-6">
                  {items.map((q) => <SideCard key={q.id} q={q} />)}
                </ol>
              )}
              {pollError && <p role="alert" className="text-xs text-red-700 dark:text-red-300">Could not refresh: {pollError}</p>}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ composer */

function SideComposer({
  taskId, sessionId, drafts, side, unavailable, inputRef,
}: {
  taskId: string;
  sessionId: string;
  drafts: ChatDrafts;
  side: SideQuestions;
  /** Why side questions cannot be asked ("" = no reason given); `null` when they can. */
  unavailable: string | null;
  inputRef: RefObject<HTMLTextAreaElement | null>;
}) {
  const key = sideDraftKey(sessionId);
  const text = useSyncExternalStore(drafts.subscribe, () => drafts.getText(key), () => "");
  const wantsFocus = useSyncExternalStore(drafts.subscribe, () => drafts.wantsFocus(key), () => false);
  const hintId = useId();
  const { running, sending, stopping, ask, stop, clearError } = side;

  // `/btw` typed with the panel already open (and the end of "clear") ask for focus here.
  useEffect(() => {
    if (!wantsFocus) return;
    drafts.clearFocus(key);
    inputRef.current?.focus();
  }, [wantsFocus, drafts, key, inputRef]);

  // A habit from the main box: a leading `/btw` is not part of the question.
  const trimmed = (parseSideCommand(text) ?? text).trim();
  const refs = useMemo(() => parseMentions(text).length, [text]);
  const tooLong = trimmed.length > MAX_SIDE_CHARS;
  const tooMany = refs > MAX_MENTIONS;
  const off = unavailable !== null;
  const canSend = !off && !running && !sending && !!trimmed && !tooLong && !tooMany;
  const problem = tooLong
    ? `The question is too long: ${trimmed.length.toLocaleString()} of ${MAX_SIDE_CHARS.toLocaleString()} characters.`
    : tooMany ? `At most ${MAX_MENTIONS} records can be referenced per question.` : "";

  async function submit() {
    if (!canSend) return;
    const r = await ask(trimmed);
    // Only a question that was accepted leaves the box, and only if it was not edited meanwhile.
    if (r.ok && (parseSideCommand(drafts.getText(key)) ?? drafts.getText(key)).trim() === trimmed) drafts.setText(key, "");
  }

  return (
    <div className="side-composer @container space-y-2 border-t border-line p-3">
      {off && (
        <div role="status" className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-900 dark:text-amber-200">
          <AlertIcon className="mt-0.5 size-4 shrink-0" />
          <p className="min-w-0">
            Side questions are unavailable{unavailable ? `: ${unavailable}` : ""}. Add the missing setting to <code className="rounded bg-line/60 px-1">.env</code>, then
            run <code className="rounded bg-line/60 px-1">make restart</code>.
          </p>
        </div>
      )}
      <ErrorNote message={side.error} />
      <MentionTextarea
        taskId={taskId}
        value={text}
        onChange={(v) => { drafts.setText(key, v); clearError(); }}
        onSubmit={() => void submit()}
        inputRef={inputRef}
        disabled={off}
        label="Side question"
        describedBy={hintId}
        maxLength={MAX_SIDE_CHARS}
        placeholder={off ? "Side questions are unavailable" : running ? "Answering - type the next one" : "Ask aside (@ to reference)"}
      />
      <div className="flex items-center gap-3">
        <p id={hintId} className={`min-w-0 flex-1 text-[11px] ${problem ? "text-red-700 dark:text-red-300" : "text-muted"}`}>
          {problem || <span className="hidden @[22rem]:inline">Enter to send, Shift+Enter for a new line.</span>}
        </p>
        {running ? (
          <button
            type="button"
            onClick={() => void stop()}
            disabled={stopping}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-transparent bg-red-600 px-3 py-1.5 text-sm font-medium text-white transition hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-red-500 dark:hover:bg-red-600"
          >
            {stopping ? <Spinner /> : <StopIcon />}
            {stopping ? "Stopping..." : "Stop"}
          </button>
        ) : (
          <Button variant="primary" disabled={!canSend} onClick={() => void submit()} aria-keyshortcuts="Enter" className="inline-flex shrink-0 items-center gap-1.5">
            {sending ? <Spinner /> : <ArrowUpIcon />}
            Send
          </Button>
        )}
      </div>
      <p className="text-center text-[11px] text-muted">Separate Q&amp;A - No tools run - Not added to the main conversation</p>
    </div>
  );
}

/* ------------------------------------------------------------------ panel */

function SideBody({
  taskId, sessionId, titleId, side, drafts, modelName, unavailable, onClose, onAskClear,
}: {
  taskId: string;
  sessionId: string;
  titleId: string;
  side: SideQuestions;
  drafts: ChatDrafts;
  modelName: string | null;
  unavailable: string | null;
  onClose: () => void;
  onAskClear: () => void;
}) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const model = useMemo(() => side.items.findLast((q) => q.model)?.model || modelName || "", [side.items, modelName]);
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <header className="flex items-center gap-1 border-b border-line py-2 pl-3 pr-2">
        <h2 id={titleId} className="truncate text-sm font-semibold">Side question</h2>
        <Kbd className="shrink-0">/btw</Kbd>
        <span className="flex-1" />
        <IconButton label="Clear side question history" disabled={side.items.length === 0 || side.sending} onClick={onAskClear}>
          <TrashIcon className="size-4" />
        </IconButton>
        <IconButton label="Close side question panel" onClick={onClose}>
          <CloseIcon className="size-4" />
        </IconButton>
      </header>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-line bg-line/20 px-3 py-1.5 text-xs text-muted">
        {model && (
          <span className="max-w-[10rem] truncate rounded-md border border-line bg-surface px-1.5 py-0.5" title={`Model: ${model}`}>{model}</span>
        )}
        <span>{"Answers use this chat's context so far - no tools run"}</span>
      </div>
      <SideList side={side} />
      <p role="status" className="sr-only">{side.announce}</p>
      <SideComposer taskId={taskId} sessionId={sessionId} drafts={drafts} side={side} unavailable={unavailable} inputRef={inputRef} />
    </div>
  );
}

/**
 * The side-question panel of a chat session (CONTRACT5). Desktop (>= 768 px): a resizable column on the right of the
 * chat pane (the pane element needs `data-side-split`). Mobile: a bottom sheet, 85 % of the screen high, on a backdrop.
 * Escape and the close button close it; focus moves in on open and back on close. The data comes from `useSideQuestions`,
 * which lives in the chat pane so it survives the panel being closed.
 */
export function SidePanel({
  id, taskId, sessionId, side, drafts, modelName, unavailable, moveFocus, onClose,
}: {
  /** DOM id of the panel, for the header button's `aria-controls`. */
  id: string;
  taskId: string;
  sessionId: string;
  side: SideQuestions;
  drafts: ChatDrafts;
  /** Model of the chat, shown until an answer names the model that wrote it. */
  modelName: string | null;
  /** Why side questions cannot be asked ("" = no reason given); `null` when they can. */
  unavailable: string | null;
  /** The user just opened the panel: focus moves into it. False for a panel that stayed open when the chat session changed. */
  moveFocus: boolean;
  onClose: () => void;
}) {
  const desktop = useMedia(DESKTOP, true);
  const titleId = useId();
  const [confirm, setConfirm] = useState(false);
  const [pending, setPending] = useState(false);
  const [confirmError, setConfirmError] = useState("");

  // After a clear the trash button is disabled, so the browser cannot hand the focus back to it: the caret goes to the
  // message box, once the dialog is really closed (while it is modal the box cannot take the focus).
  const refocus = useRef(false);
  const closeConfirm = () => { setConfirm(false); setConfirmError(""); };
  const onConfirmClosed = () => {
    closeConfirm();
    if (refocus.current) {
      refocus.current = false;
      drafts.requestFocus(sideDraftKey(sessionId));
    }
  };
  async function clearAll() {
    setPending(true);
    setConfirmError("");
    try {
      await side.clear();
      refocus.current = true;
      closeConfirm();
    } catch (e) {
      setConfirmError(errMsg(e));
    } finally {
      setPending(false);
    }
  }

  const body = (
    <SideBody
      taskId={taskId}
      sessionId={sessionId}
      titleId={titleId}
      side={side}
      drafts={drafts}
      modelName={modelName}
      unavailable={unavailable}
      onClose={onClose}
      onAskClear={() => setConfirm(true)}
    />
  );
  return (
    <>
      {desktop
        ? <InlineShell id={id} titleId={titleId} moveFocus={moveFocus} onClose={onClose}>{body}</InlineShell>
        : <SheetShell id={id} titleId={titleId} onClose={onClose}>{body}</SheetShell>}
      <ConfirmDialog
        open={confirm}
        title="Clear side question history?"
        confirmLabel="Clear"
        danger
        pending={pending}
        error={confirmError}
        onConfirm={() => void clearAll()}
        onCancel={onConfirmClosed}
      >
        Deletes the side questions of this chat and stops any answer in progress. The main conversation is kept.
      </ConfirmDialog>
    </>
  );
}
