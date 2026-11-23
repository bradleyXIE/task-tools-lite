"use client";
import { useCallback, useRef, useState } from "react";
import { errMsg } from "@/lib/api";
import { fmtTokens } from "@/lib/format";
import type { ChatSession } from "@/lib/types";
import { Button } from "../ui";
import { ChatRow } from "./ChatRow";
import { ConfirmDialog } from "./Dialog";
import { PlusIcon, Spinner } from "./icons";
import { sessionTitle } from "./sessionTitle";

type Dialog = { type: "new" } | { type: "delete"; session: ChatSession } | null;

/**
 * "Chat" group of the Sessions list: New button (with confirmation once a conversation exists), one row per chat
 * session (select, inline rename, delete with confirmation) and the empty / loading / error states.
 */
export function ChatGroup({
  sessions, runningId, error, selectedId, totals, onSelect, onCreate, onRename, onDelete, onRetry,
}: {
  /** `null` until the first answer. */
  sessions: ChatSession[] | null;
  /** The session whose turn is running right now (from the status poll, which is faster than the list). */
  runningId: string | null;
  error: string;
  selectedId: string | null;
  totals: { input_tokens: number; output_tokens: number } | null;
  onSelect: (id: string) => void;
  onCreate: () => Promise<void>;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onRetry: () => void;
}) {
  const [dialog, setDialog] = useState<Dialog>(null);
  const [pending, setPending] = useState(false);
  const [dialogError, setDialogError] = useState("");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [createError, setCreateError] = useState("");
  const [creating, setCreating] = useState(false);
  const newButton = useRef<HTMLButtonElement>(null);
  const list = sessions ?? [];

  async function createNow() {
    setCreating(true);
    setCreateError("");
    try { await onCreate(); } catch (e) { setCreateError(errMsg(e)); } finally { setCreating(false); }
  }

  function closeDialog() {
    setDialog(null);
    setDialogError("");
  }

  async function confirm() {
    if (!dialog) return;
    setPending(true);
    setDialogError("");
    try {
      if (dialog.type === "new") await onCreate();
      else await onDelete(dialog.session.id);
      closeDialog();
      if (dialog.type === "delete") newButton.current?.focus();
    } catch (e) {
      setDialogError(errMsg(e));
    } finally {
      setPending(false);
    }
  }

  const stopRename = useCallback(() => setRenaming(null), []);
  const askDelete = useCallback((session: ChatSession) => setDialog({ type: "delete", session }), []);
  const renameRow = useCallback(async (id: string, title: string) => {
    await onRename(id, title);
    setRenaming(null);
  }, [onRename]);

  const doomed = dialog?.type === "delete" ? dialog.session : null;
  return (
    <nav aria-label="Chat sessions" className="space-y-2">
      <div className="flex items-center gap-2">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">Chat</h3>
        <button
          ref={newButton}
          type="button"
          disabled={creating || sessions === null}
          onClick={() => (list.length ? setDialog({ type: "new" }) : void createNow())}
          className="ml-auto inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-accent transition hover:bg-accent/10 disabled:opacity-50"
        >
          {creating ? <Spinner className="size-3.5" /> : <PlusIcon className="size-3.5" />}
          New
        </button>
      </div>

      {(error || createError) && (
        <div role="alert" className="rounded-md bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300">
          {createError || error}{" "}
          {!createError && <button type="button" onClick={onRetry} className="font-medium underline">Retry</button>}
        </div>
      )}

      {sessions === null ? (
        !error && <p className="py-2 text-xs text-muted" aria-busy="true">Loading&hellip;</p>
      ) : !list.length ? (
        <div className="rounded-lg border border-dashed border-line p-3 text-xs text-muted">
          <p>No chat yet. Start one to review this task.</p>
          <Button variant="primary" disabled={creating} onClick={() => void createNow()} className="mt-2 !px-2.5 !py-1 text-xs">Start</Button>
        </div>
      ) : (
        <ul className="flex gap-2 overflow-x-auto pb-1 md:flex-col md:overflow-visible md:pb-0">
          {list.map((s) => (
            <ChatRow
              key={s.id}
              s={s}
              on={s.id === selectedId}
              running={s.running || s.id === runningId}
              editing={renaming === s.id}
              onSelect={onSelect}
              onStartRename={setRenaming}
              onStopRename={stopRename}
              onRename={renameRow}
              onAskDelete={askDelete}
            />
          ))}
        </ul>
      )}

      {totals && (totals.input_tokens > 0 || totals.output_tokens > 0) && (
        <p className="hidden text-xs tabular-nums text-muted md:block">
          All chats: input {fmtTokens(totals.input_tokens)} &middot; output {fmtTokens(totals.output_tokens)}
        </p>
      )}

      <ConfirmDialog
        open={dialog?.type === "new"}
        title="Start a new session?"
        confirmLabel="Start new session"
        pending={pending}
        error={dialogError}
        onConfirm={() => void confirm()}
        onCancel={closeDialog}
      >
        The current conversation stays readable. The agent continues with a clean context. Task data is unchanged.
      </ConfirmDialog>
      <ConfirmDialog
        open={doomed !== null}
        title="Delete this session?"
        confirmLabel="Delete"
        danger
        pending={pending}
        error={dialogError}
        disabled={!!doomed && (doomed.running || doomed.id === runningId)}
        onConfirm={() => void confirm()}
        onCancel={closeDialog}
      >
        {doomed && (
          <>
            &ldquo;{sessionTitle(doomed)}&rdquo; and its {doomed.messages} {doomed.messages === 1 ? "message" : "messages"} will be deleted for good. Task data is unchanged.
            {(doomed.running || doomed.id === runningId) && <strong className="mt-2 block text-amber-700 dark:text-amber-300">A turn is running in this session. Stop it first.</strong>}
          </>
        )}
      </ConfirmDialog>
    </nav>
  );
}
