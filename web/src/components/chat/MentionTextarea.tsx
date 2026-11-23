"use client";
import {
  useEffect, useId, useLayoutEffect, useMemo, useRef, useState,
  type KeyboardEvent, type RefObject,
} from "react";
import type { MentionKind } from "@/lib/types";
import { MentionChip } from "./MentionChip";
import { MentionPopup, optionId, type PickerRow } from "./MentionPopup";
import {
  MAX_MENTIONS, MENTION_KINDS, categoryMatches, findTrigger, mentionToken, parseMentions, removeMention,
} from "./mentions";
import { useMentionSearch } from "./useMentionSearch";

const MAX_HEIGHT = 192; // px, about 8 lines; longer drafts scroll

/**
 * Auto-growing textarea with `@` references. Typing `@` opens a picker (categories first, then a search of that kind);
 * a pick inserts `@[kind#id label] ` into the text. The text is the single source of truth: the chips below it are
 * parsed from it, and removing a chip removes its token. Enter submits, Shift+Enter inserts a newline; while the
 * picker offers something, Enter/Tab select, Up/Down move (wrapping) and Escape closes it. IME composition is respected.
 */
export function MentionTextarea({
  taskId, value, onChange, onSubmit, inputRef, disabled = false, placeholder, describedBy, label, maxLength,
}: {
  taskId: string;
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  disabled?: boolean;
  placeholder?: string;
  describedBy?: string;
  label: string;
  /** Hard limit of typed and pasted text (a picked reference can still go over it: validate before sending). */
  maxLength?: number;
}) {
  const uid = useId();
  const listId = `${uid}-list`;
  const [focused, setFocused] = useState(false);
  const [caret, setCaret] = useState(-1);
  const [chosen, setChosen] = useState<{ start: number; kind: MentionKind } | null>(null);
  const [dismissed, setDismissed] = useState<{ start: number; query: string } | null>(null);
  const [active, setActive] = useState(0);
  const pendingCaret = useRef<number | null>(null);

  const mentions = useMemo(() => parseMentions(value), [value]);
  const limitReached = mentions.length >= MAX_MENTIONS;
  const trigger = useMemo(
    () => (disabled || caret < 0 ? null : findTrigger(value, Math.min(caret, value.length))),
    [value, caret, disabled],
  );
  const hasTrigger = trigger !== null;
  const kind = trigger && chosen?.start === trigger.start ? chosen.kind : null;
  const hidden = !!trigger && dismissed?.start === trigger.start && dismissed.query === trigger.query;
  const open = focused && !!trigger && !hidden;

  const search = useMentionSearch(taskId, kind, trigger?.query ?? "", open && !limitReached);
  const categories = useMemo(
    () => (kind ? [] : MENTION_KINDS.filter((k) => categoryMatches(k, trigger?.query ?? ""))),
    [kind, trigger?.query],
  );
  const rows = useMemo<PickerRow[]>(
    () => (limitReached ? [] : kind ? search.items.map((item) => ({ type: "item", item })) : categories.map((k) => ({ type: "category", kind: k }))),
    [limitReached, kind, search.items, categories],
  );
  const at = rows.length ? Math.min(active, rows.length - 1) : -1;

  // Leaving the `@query` forgets the chosen category and an Escape.
  useEffect(() => {
    if (!hasTrigger) { setChosen(null); setDismissed(null); }
  }, [hasTrigger]);
  // A new query, kind or `@` starts at the top of the list.
  useEffect(() => { setActive(0); }, [kind, trigger?.query, trigger?.start]);
  // Keep the active option visible, and fetch the next page when the keyboard gets near the end.
  useEffect(() => {
    if (!open || at < 0) return;
    document.getElementById(optionId(listId, at))?.scrollIntoView({ block: "nearest" });
    if (kind && at >= rows.length - 3) search.loadMore();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, at, rows.length, kind, listId]);

  // Grow with the content (up to MAX_HEIGHT) and place a caret that a pick asked for.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    // An empty box stays one row high, however long its placeholder is.
    el.style.height = value ? `${Math.min(el.scrollHeight, MAX_HEIGHT)}px` : "";
    el.style.overflowY = value && el.scrollHeight > MAX_HEIGHT ? "auto" : "hidden";
    if (pendingCaret.current !== null) {
      el.setSelectionRange(pendingCaret.current, pendingCaret.current);
      pendingCaret.current = null;
    }
  }, [value, inputRef]);

  const syncCaret = (el: HTMLTextAreaElement) => setCaret(el.selectionStart === el.selectionEnd ? el.selectionStart : -1);
  const apply = (next: string, nextCaret: number) => {
    setCaret(nextCaret);
    if (next === value) {
      inputRef.current?.setSelectionRange(nextCaret, nextCaret); // no re-render will come to place it
      return;
    }
    pendingCaret.current = nextCaret;
    onChange(next);
  };

  function pick(row: PickerRow) {
    if (!trigger) return;
    if (row.type === "category") {
      // Keep the `@`, drop what was typed after it and switch to the records of that kind.
      setChosen({ start: trigger.start, kind: row.kind });
      apply(value.slice(0, trigger.start + 1) + value.slice(trigger.end), trigger.start + 1);
      return;
    }
    const already = mentions.some((m) => m.kind === row.item.kind && m.id === row.item.id);
    const token = already ? "" : `${mentionToken(row.item)} `;
    const rest = value.slice(trigger.end).replace(/^ /, "");
    apply(value.slice(0, trigger.start) + token + rest, trigger.start + token.length);
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return; // IME is composing: Enter confirms the candidate
    if (open && trigger) {
      const n = rows.length;
      if (e.key === "ArrowDown" && n) { e.preventDefault(); setActive((at + 1) % n); return; }
      if (e.key === "ArrowUp" && n) { e.preventDefault(); setActive((at - 1 + n) % n); return; }
      if ((e.key === "Enter" || (e.key === "Tab" && !e.shiftKey)) && n) { e.preventDefault(); pick(rows[at]); return; }
      if (e.key === "Enter" && kind && search.loading) { e.preventDefault(); return; } // results are on their way
      if (e.key === "Escape") { e.preventDefault(); setDismissed({ start: trigger.start, query: trigger.query }); return; }
      if (e.key === "Backspace" && kind && !trigger.query) { e.preventDefault(); setChosen(null); return; }
    }
    if (e.key === "Enter" && !e.shiftKey && !e.altKey) { e.preventDefault(); onSubmit(); }
  }

  const showList = open && rows.length > 0;
  return (
    <div className="relative">
      {open && (
        <MentionPopup
          listId={listId}
          rows={rows}
          active={at}
          kind={kind}
          loading={search.loading}
          loadingMore={search.loadingMore}
          error={kind ? search.error : ""}
          limitReached={limitReached}
          noCategory={!kind && categories.length === 0}
          onPick={pick}
          onHover={setActive}
          onBack={() => { setChosen(null); inputRef.current?.focus(); }}
          onRetry={search.retry}
          onNearEnd={search.loadMore}
        />
      )}
      <div className={`rounded-lg border bg-bg transition focus-within:border-accent focus-within:ring-1 focus-within:ring-accent ${disabled ? "border-line opacity-60" : "border-line"}`}>
        <textarea
          ref={inputRef}
          value={value}
          rows={1}
          disabled={disabled}
          maxLength={maxLength}
          placeholder={placeholder}
          aria-label={label}
          aria-describedby={describedBy}
          role="combobox"
          aria-autocomplete="list"
          aria-haspopup="listbox"
          aria-expanded={showList}
          aria-controls={showList ? listId : undefined}
          aria-activedescendant={showList && at >= 0 ? optionId(listId, at) : undefined}
          enterKeyHint="send"
          onChange={(e) => { onChange(e.target.value); syncCaret(e.target); }}
          onSelect={(e) => syncCaret(e.currentTarget)}
          onKeyDown={onKeyDown}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          className="chat-input block max-h-48 min-h-[2.5rem] w-full resize-none bg-transparent px-3 py-2 text-sm placeholder:text-muted disabled:cursor-not-allowed"
        />
        {mentions.length > 0 && (
          <ul aria-label="Referenced records" className="flex flex-wrap items-center gap-1.5 px-2.5 pb-2">
            {mentions.map((m) => (
              <li key={`${m.kind}#${m.id}`} className="max-w-full">
                <MentionChip
                  kind={m.kind}
                  id={m.id}
                  label={m.label}
                  onRemove={disabled ? undefined : () => { onChange(removeMention(value, m.kind, m.id)); inputRef.current?.focus(); }}
                />
              </li>
            ))}
            <li className="text-[11px] tabular-nums text-muted" aria-label={`${mentions.length} of ${MAX_MENTIONS} references`}>{mentions.length}/{MAX_MENTIONS}</li>
          </ul>
        )}
      </div>
    </div>
  );
}
