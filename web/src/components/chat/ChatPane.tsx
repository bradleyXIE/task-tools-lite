"use client";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { ApiError, api, errMsg } from "@/lib/api";
import { fmtTokens } from "@/lib/format";
import type { ChatSession, SideQuestion } from "@/lib/types";
import { Button } from "../ui";
import { ChatEmpty } from "./ChatEmpty";
import { Composer } from "./Composer";
import type { ChatDrafts } from "./drafts";
import { Spinner } from "./icons";
import { sessionTitle } from "./sessionTitle";
import { SidePanel, SideToggle } from "./SidePanel";
import { isRetryable, sideDraftKey } from "./sideLogic";
import { Transcript } from "./Transcript";
import type { ChatLive } from "./useChatLive";
import { sidePref, useSideQuestions } from "./useSideQuestions";
import { useTranscript } from "./useTranscript";

function LivePill({ ok, active }: { ok: boolean; active: boolean }) {
  return ok ? (
    <span role="status" className="inline-flex items-center gap-1.5 rounded-full bg-sky-500/15 px-2 py-0.5 text-xs font-medium text-sky-700 dark:text-sky-300">
      <span className={`size-1.5 rounded-full bg-current ${active ? "animate-pulse" : ""}`} aria-hidden="true" />
      Live
    </span>
  ) : (
    <span role="status" className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/15 px-2 py-0.5 text-xs font-medium text-amber-800 dark:text-amber-300">
      <Spinner className="size-3" />
      Reconnecting
    </span>
  );
}

function TokenChip({ label, n }: { label: string; n: number }) {
  if (n <= 0) return null;
  return (
    <span className="rounded-md bg-line/60 px-1.5 py-0.5 tabular-nums text-muted" title={`${n.toLocaleString()} ${label} tokens`}>
      {label} <span className="font-medium text-fg">{fmtTokens(n)}</span>
    </span>
  );
}

/**
 * One chat session: header (title, side-question toggle, model, token chips, polling health), the transcript and the
 * composer, plus the side-question panel (`/btw`, CONTRACT5) as a column on the right. Mount it with `key={sessionId}`:
 * all polling state belongs to one session.
 */
export function ChatPane({
  taskId, sessionId, session, live, drafts, onGone, onOpenSession,
}: {
  taskId: string;
  sessionId: string;
  /** From the session list; `null` while the list has not caught up (a session just created elsewhere). */
  session: ChatSession | null;
  live: ChatLive;
  drafts: ChatDrafts;
  onGone: () => void;
  onOpenSession: (id: string) => void;
}) {
  const { status, markBusy, reloadSessions, reloadStatus, stop } = live;
  const runningHere = !!status?.running && status.session_id === sessionId;
  const elsewhere = !!status?.running && status.session_id !== sessionId;
  const busySession = elsewhere ? live.sessions?.find((s) => s.id === status?.session_id) : undefined;
  const busyElsewhere = elsewhere
    ? { id: status?.session_id ?? null, title: busySession ? sessionTitle(busySession) : "another session" }
    : null;

  const tr = useTranscript(taskId, sessionId, runningHere);
  const [pinSignal, setPinSignal] = useState(0);
  const [error, setError] = useState("");

  // Side questions (`/btw`): independent of the main turn, so they work while the agent is busy. The state lives here
  // (not in the panel) so a finished answer can mark the header button while the panel is closed.
  const sideId = useId();
  const sideKey = sideDraftKey(sessionId);
  const [sideOpen, setSideOpenState] = useState(() => sidePref.open);
  // A panel that stayed open from another chat session must not take the focus; one the user just opened does.
  const sideFocus = useRef(false);
  const setSideOpen = useCallback((v: boolean) => {
    sidePref.open = v;
    sideFocus.current = v;
    setSideOpenState(v);
  }, []);
  // A question that failed, was stopped or was interrupted goes back into the side draft (unless something is typed there).
  const onSideSettled = useCallback((q: SideQuestion) => {
    if (isRetryable(q.status) && !drafts.getText(sideKey).trim()) drafts.setText(sideKey, q.question);
  }, [drafts, sideKey]);
  const side = useSideQuestions(taskId, sessionId, sideOpen, onSideSettled);
  const { ask: askSide } = side;
  const onAside = useCallback(async (question: string) => {
    if (!sideOpen) setSideOpen(true);
    else if (!question) drafts.requestFocus(sideKey); // a bare `/btw` with the panel open: go to its box
    if (!question) return;
    const r = await askSide(question);
    if (r.ok) return;
    // Never lose typed text: it goes to the side box (after what is typed there, if anything) and the panel shows why.
    const cur = drafts.getText(sideKey);
    drafts.setText(sideKey, cur.trim() ? `${cur}\n${question}` : question);
  }, [sideOpen, setSideOpen, drafts, sideKey, askSide]);

  const last = tr.rows[tr.rows.length - 1];
  const working = runningHere && (!last || last.kind !== "result");

  // A finished turn changes the session list (tokens, title) and the status: refresh both now, not at the next poll.
  const lastResult = useMemo(() => {
    for (let i = tr.rows.length - 1; i >= 0; i--) if (tr.rows[i].kind === "result") return tr.rows[i].id;
    return null;
  }, [tr.rows]);
  const seenResult = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (!tr.loaded) return;
    if (seenResult.current === undefined) { seenResult.current = lastResult; return; }
    if (lastResult !== seenResult.current) {
      seenResult.current = lastResult;
      void reloadSessions();
      void reloadStatus();
    }
  }, [tr.loaded, lastResult, reloadSessions, reloadStatus]);

  useEffect(() => { if (tr.gone) void reloadSessions(); }, [tr.gone, reloadSessions]);

  const { refresh } = tr;
  const sending = useRef(false); // two quick clicks or Enter presses must not post the same message twice
  const send = useCallback(async (text: string): Promise<boolean> => {
    if (sending.current) return false;
    sending.current = true;
    setError("");
    try {
      const r = await api.chat.send(taskId, text, sessionId);
      if (drafts.getText(sessionId).trim() === text) drafts.setText(sessionId, "");
      markBusy(r.session_id);
      setPinSignal((n) => n + 1);
      void refresh();
      void reloadSessions();
      return true;
    } catch (e) {
      setError(errMsg(e));
      if (e instanceof ApiError && (e.status === 409 || e.status === 503)) void reloadStatus();
      return false;
    } finally {
      sending.current = false;
    }
  }, [taskId, sessionId, drafts, markBusy, refresh, reloadSessions, reloadStatus]);

  const onStop = useCallback(async () => {
    setError("");
    try { await stop(); } catch (e) { setError(errMsg(e)); }
  }, [stop]);

  const quickDisabled = status === null || !status.available || status.running;
  const onPrompt = useCallback((prompt: string) => {
    if (!drafts.getText(sessionId).trim()) { void send(prompt); return; }
    drafts.append(sessionId, prompt);
    drafts.requestFocus(sessionId);
  }, [drafts, sessionId, send]);

  if (tr.gone) {
    return (
      <section className="chat-pane grid place-items-center rounded-lg border border-line bg-surface p-6 text-center">
        <div className="space-y-3">
          <p className="text-sm text-muted">This chat session no longer exists.</p>
          <Button onClick={onGone}>Back to sessions</Button>
        </div>
      </section>
    );
  }

  const title = session ? sessionTitle(session) : "Chat";
  const healthy = tr.failures < 2 && live.failures < 2;
  return (
    <section aria-label={`Chat: ${title}`} data-side-split className="chat-pane flex min-w-0 rounded-lg border border-line bg-surface">
      {/* A container, so the header adapts to the room the chat itself has (the side panel takes some of the pane). */}
      <div className="@container flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center gap-x-2 gap-y-1.5 border-b border-line px-3 py-2.5">
          <div className="order-1 min-w-0 flex-1">
            <h2 className="truncate text-sm font-semibold" title={title}>{title}</h2>
            <p className="text-xs text-muted">Interactive</p>
          </div>
          <div className="order-2 @[44rem]:order-3"><LivePill ok={healthy} active={runningHere} /></div>
          <div className="order-3 flex basis-full flex-wrap items-center gap-1.5 text-xs @[44rem]:order-2 @[44rem]:basis-auto">
            <SideToggle
              open={sideOpen}
              running={side.running !== null}
              attention={side.attention}
              controls={sideId}
              onToggle={() => setSideOpen(!sideOpen)}
            />
            {status?.model && (
              <span className="max-w-[12rem] truncate rounded-md border border-line px-1.5 py-0.5 text-muted" title={`Model: ${status.model.name} (${status.model.format})`}>
                {status.model.name}
              </span>
            )}
            <TokenChip label="input" n={session?.input_tokens ?? 0} />
            <TokenChip label="output" n={session?.output_tokens ?? 0} />
          </div>
        </header>
        <Transcript
          taskId={taskId}
          rows={tr.rows}
          loaded={tr.loaded}
          error={tr.error}
          olderError={tr.olderError}
          hasMore={tr.hasMore}
          loadingOlder={tr.loadingOlder}
          working={working}
          startedAt={status?.started_at ?? null}
          pinSignal={pinSignal}
          empty={<ChatEmpty disabled={quickDisabled} onPrompt={onPrompt} />}
          onLoadOlder={tr.loadOlder}
          onRetry={tr.refresh}
        />
        <Composer
          taskId={taskId}
          sessionId={sessionId}
          drafts={drafts}
          status={status}
          statusError={live.statusError}
          runningHere={runningHere}
          busyElsewhere={busyElsewhere}
          stopping={live.stopping}
          error={error}
          onSend={send}
          onStop={onStop}
          onOpenBusy={() => { if (busyElsewhere?.id) onOpenSession(busyElsewhere.id); }}
          onEdit={() => setError("")}
          onAside={onAside}
        />
      </div>
      {sideOpen && (
        <SidePanel
          id={sideId}
          taskId={taskId}
          sessionId={sessionId}
          side={side}
          drafts={drafts}
          modelName={status?.model?.name ?? null}
          unavailable={status && !status.available ? (status.reason ?? "") : null}
          moveFocus={sideFocus.current}
          onClose={() => setSideOpen(false)}
        />
      )}
    </section>
  );
}
