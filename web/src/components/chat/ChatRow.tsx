"use client";
import { memo, useEffect, useRef, useState, type ReactNode } from "react";
import { errMsg } from "@/lib/api";
import { shortTime } from "@/lib/format";
import type { ChatSession } from "@/lib/types";
import { PencilIcon, Spinner, TrashIcon } from "./icons";
import { sessionTitle } from "./sessionTitle";

function IconButton({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className="grid size-6 place-items-center rounded text-muted transition hover:bg-line hover:text-fg"
    >
      {children}
    </button>
  );
}

function RenameForm({ initial, placeholder, onCommit, onCancel }: {
  initial: string;
  placeholder: string;
  onCommit: (title: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(initial);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const finished = useRef(false);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    input.current?.focus();
    input.current?.select();
  }, []);

  async function commit() {
    if (finished.current || saving) return;
    const title = value.trim();
    if (!title || title === initial.trim()) { finished.current = true; onCancel(); return; }
    setSaving(true);
    setError("");
    try {
      await onCommit(title);
      finished.current = true;
    } catch (e) {
      setError(errMsg(e));
      setSaving(false);
    }
  }

  return (
    <form onSubmit={(e) => { e.preventDefault(); void commit(); }} className="p-2">
      <input
        ref={input}
        aria-label="Session title"
        value={value}
        maxLength={120}
        disabled={saving}
        placeholder={placeholder}
        onChange={(e) => setValue(e.target.value)}
        onBlur={() => void commit()}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.nativeEvent.isComposing || e.keyCode === 229)) e.preventDefault(); // IME candidate, not a submit
          else if (e.key === "Escape") { e.preventDefault(); finished.current = true; onCancel(); }
        }}
        className="w-full rounded border border-line bg-bg px-2 py-1 text-sm"
      />
      {error && <p role="alert" className="mt-1 text-xs text-red-700 dark:text-red-300">{error}</p>}
    </form>
  );
}

/** One session in the list: select, inline rename (Enter saves, Escape cancels) and delete (asks the parent to confirm). */
export const ChatRow = memo(function ChatRow({
  s, on, running, editing, onSelect, onStartRename, onStopRename, onRename, onAskDelete,
}: {
  s: ChatSession;
  on: boolean;
  running: boolean;
  editing: boolean;
  onSelect: (id: string) => void;
  onStartRename: (id: string) => void;
  onStopRename: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onAskDelete: (s: ChatSession) => void;
}) {
  const main = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (wasEditing.current && !editing) main.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  const title = sessionTitle(s);
  return (
    <li className="chat-row shrink-0 md:shrink">
      <div className={`relative w-56 rounded-lg border transition md:w-full ${on ? "border-accent bg-accent/10" : "border-line bg-surface hover:bg-line/40"}`}>
        {editing ? (
          <RenameForm initial={s.title} placeholder={title} onCommit={(t) => onRename(s.id, t)} onCancel={onStopRename} />
        ) : (
          <>
            <button
              ref={main}
              type="button"
              aria-current={on ? "true" : undefined}
              onClick={() => onSelect(s.id)}
              className="block w-full rounded-lg p-3 text-left text-xs"
            >
              <span className="flex items-center gap-2 pr-14">
                <span className="truncate text-sm font-semibold" title={title}>{title}</span>
                {running && (
                  <>
                    <Spinner className="size-3.5 shrink-0 text-sky-600 dark:text-sky-300" />
                    <span className="sr-only">working</span>
                  </>
                )}
              </span>
              <span className="mt-1 block truncate tabular-nums text-muted">
                {shortTime(s.updated_at)}
                {s.title.trim() && <> &middot; #{s.seq}</>}
                {s.turns > 0 && <> &middot; {s.turns} {s.turns === 1 ? "turn" : "turns"}</>}
              </span>
            </button>
            <div className="row-actions absolute right-1.5 top-2 flex gap-0.5">
              <IconButton label={`Rename ${title}`} onClick={() => onStartRename(s.id)}><PencilIcon className="size-3.5" /></IconButton>
              <IconButton label={`Delete ${title}`} onClick={() => onAskDelete(s)}><TrashIcon className="size-3.5" /></IconButton>
            </div>
          </>
        )}
      </div>
    </li>
  );
});
