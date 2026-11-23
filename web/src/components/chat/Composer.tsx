"use client";
import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type { ChatStatus } from "@/lib/types";
import { Button, ErrorNote } from "../ui";
import type { ChatDrafts } from "./drafts";
import { AlertIcon, ArrowUpIcon, Spinner, StopIcon } from "./icons";
import { MAX_MENTIONS, MAX_MESSAGE_CHARS, parseMentions } from "./mentions";
import { MentionTextarea } from "./MentionTextarea";
import { SidePanelIcon } from "./sideIcons";
import { MAX_SIDE_CHARS, parseSideCommand } from "./sideLogic";

function Banner({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-sm text-amber-900 dark:text-amber-200">
      <AlertIcon className="size-4 shrink-0" />
      <p className="min-w-0 flex-1 basis-56">{children}</p>
      {action}
    </div>
  );
}

/**
 * Message box of one chat session. The draft lives in the shared store (survives tab switches and is filled by
 * "Ask in chat"). Enter sends; while a turn of this session runs the textarea stays editable and Send turns into
 * Stop. Disabled with a banner when the LLM is not configured, and with a note while another session of the task works.
 * A draft that starts with `/btw` is a side question (CONTRACT5): Enter hands it to `onAside` - also while the review
 * agent is busy - and it is never sent to the agent.
 */
export function Composer({
  taskId, sessionId, drafts, status, statusError, runningHere, busyElsewhere, stopping, error, onSend, onStop, onOpenBusy, onEdit, onAside,
}: {
  taskId: string;
  sessionId: string;
  drafts: ChatDrafts;
  status: ChatStatus | null;
  /** Why `status` could not be loaded ("" while it is just loading). */
  statusError: string;
  /** A turn of THIS session is running. */
  runningHere: boolean;
  /** A turn of another session of this task is running. */
  busyElsewhere: { id: string | null; title: string } | null;
  stopping: boolean;
  error: string;
  onSend: (text: string) => Promise<boolean>;
  onStop: () => void;
  onOpenBusy: () => void;
  /** The draft changed (the user is fixing what the last send complained about). */
  onEdit: () => void;
  /** `/btw <question>` was submitted: open the side panel and ask. `question` is "" for a bare `/btw` (just open it). */
  onAside: (question: string) => void;
}) {
  const text = useSyncExternalStore(drafts.subscribe, () => drafts.getText(sessionId), () => "");
  const wantsFocus = useSyncExternalStore(drafts.subscribe, () => drafts.wantsFocus(sessionId), () => false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const hintId = useId();
  const [sending, setSending] = useState(false);

  const unavailable = status !== null && !status.available;
  const inputDisabled = status === null || unavailable;
  const refs = useMemo(() => parseMentions(text).length, [text]);
  const trimmed = text.trim();
  const aside = useMemo(() => parseSideCommand(text), [text]); // null: an ordinary message
  const asking = aside !== null;
  const tooLong = asking ? aside.length > MAX_SIDE_CHARS : trimmed.length > MAX_MESSAGE_CHARS;
  const tooMany = refs > MAX_MENTIONS;
  const canSend = !asking && !inputDisabled && !busyElsewhere && !runningHere && !sending && !!trimmed && !tooLong && !tooMany;
  // A side question does not wait for the review agent: only the LLM setup and the draft itself matter.
  const canAside = asking && !inputDisabled && !tooLong && !tooMany;

  // "Ask in chat" and "New session" ask for focus: put the caret after the draft.
  useEffect(() => {
    if (!wantsFocus || inputDisabled) return;
    drafts.clearFocus(sessionId);
    const el = inputRef.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [wantsFocus, inputDisabled, drafts, sessionId]);

  async function submit() {
    if (asking) {
      if (!canAside) return;
      drafts.setText(sessionId, ""); // the panel keeps the text if the question cannot be sent
      onAside(aside);
      return;
    }
    if (!canSend) return;
    setSending(true);
    try { await onSend(trimmed); } finally { setSending(false); }
  }

  const limit = asking ? MAX_SIDE_CHARS : MAX_MESSAGE_CHARS;
  const length = asking ? aside.length : trimmed.length;
  const problem = tooLong
    ? `The ${asking ? "side question" : "message"} is too long: ${length.toLocaleString()} of ${limit.toLocaleString()} characters.`
    : tooMany ? `At most ${MAX_MENTIONS} records can be referenced per message.` : "";
  const nearLimit = length > limit * 0.9;

  return (
    <div className="space-y-2 border-t border-line p-3">
      {unavailable && (
        <Banner>
          Chat is unavailable{status?.reason ? `: ${status.reason}` : ""}. Add the missing setting to <code className="rounded bg-line/60 px-1">.env</code>, then
          run <code className="rounded bg-line/60 px-1">make restart</code>. Earlier conversations stay readable.
        </Banner>
      )}
      {status === null && statusError && (
        <Banner>Could not load the chat status: {statusError}. Retrying&hellip;</Banner>
      )}
      {busyElsewhere && !unavailable && (
        <Banner action={busyElsewhere.id ? <Button className="!px-2 !py-1 text-xs" onClick={onOpenBusy}>Open session</Button> : undefined}>
          The review agent is busy in &ldquo;{busyElsewhere.title}&rdquo;. A task answers one message at a time: wait for it to finish, or open that session to stop it.
          You can keep writing here, and /btw still asks a side question.
        </Banner>
      )}
      <ErrorNote message={error} />
      <MentionTextarea
        taskId={taskId}
        value={text}
        onChange={(v) => { drafts.setText(sessionId, v); onEdit(); }}
        onSubmit={submit}
        inputRef={inputRef}
        disabled={inputDisabled}
        label="Message to the review agent"
        describedBy={hintId}
        placeholder={
          unavailable ? "Chat is unavailable"
            : status === null ? (statusError ? "Chat status is not available" : "Connecting...")
            : runningHere || busyElsewhere ? "The review agent is working. Use /btw to ask a side question..."
            : "Ask about this task (@ to reference)"
        }
      />
      <div className="flex items-center gap-3">
        <p id={hintId} className={`min-w-0 flex-1 text-[11px] ${problem ? "text-red-700 dark:text-red-300" : "text-muted"}`}>
          {problem || (asking
            ? <span>{aside ? "Enter asks a side question in the panel. It is not sent to the review agent." : "Enter opens the side question panel. Type your question after /btw."}</span>
            : <span className="hidden @[26rem]:inline">Enter to send, Shift+Enter for a new line. Type @ to reference a goal, finding, fact, asset or tool call, or /btw to ask a side question.</span>)}
          {nearLimit && !problem && <span className="ml-2 tabular-nums">{length.toLocaleString()} / {limit.toLocaleString()}</span>}
        </p>
        {runningHere ? (
          <div className="flex shrink-0 items-center gap-2">
            {asking && (
              <button
                type="button"
                onClick={() => void submit()}
                disabled={!canAside}
                aria-label="Ask aside"
                title="Ask a side question (/btw) while the agent works"
                className="grid size-8 place-items-center rounded-md border border-line bg-surface text-fg transition hover:bg-line/50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <SidePanelIcon />
              </button>
            )}
            <button
              type="button"
              onClick={onStop}
              disabled={stopping}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-transparent bg-red-600 px-3 py-1.5 text-sm font-medium text-white transition hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-red-500 dark:hover:bg-red-600"
            >
              {stopping ? <Spinner /> : <StopIcon />}
              {stopping ? "Stopping…" : "Stop"}
            </button>
          </div>
        ) : asking ? (
          <Button
            variant="primary"
            disabled={!canAside}
            onClick={() => void submit()}
            aria-keyshortcuts="Enter"
            className="inline-flex shrink-0 items-center gap-1.5"
          >
            <SidePanelIcon />
            Ask aside
          </Button>
        ) : (
          <Button
            variant="primary"
            disabled={!canSend}
            onClick={submit}
            aria-keyshortcuts="Enter"
            className="inline-flex shrink-0 items-center gap-1.5"
          >
            {sending ? <Spinner /> : <ArrowUpIcon />}
            Send
          </Button>
        )}
      </div>
    </div>
  );
}
