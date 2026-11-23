"use client";
import type { MentionItem, MentionKind } from "@/lib/types";
import { Spinner } from "./icons";
import { KIND_META } from "./mentions";

export type PickerRow =
  | { type: "category"; kind: MentionKind }
  | { type: "item"; item: MentionItem };

export const optionId = (listId: string, i: number) => `${listId}-opt-${i}`;

/**
 * The `@` picker: a listbox of categories (Goal, Finding, ...) and then of records of the chosen kind. It is purely
 * presentational: the textarea owns the state and keeps focus (`aria-activedescendant` points at the active option).
 */
export function MentionPopup({
  listId, rows, active, kind, loading, loadingMore, error, limitReached, noCategory,
  onPick, onHover, onBack, onRetry, onNearEnd,
}: {
  listId: string;
  rows: PickerRow[];
  active: number;
  kind: MentionKind | null;
  loading: boolean;
  loadingMore: boolean;
  error: string;
  limitReached: boolean;
  noCategory: boolean;
  onPick: (row: PickerRow) => void;
  onHover: (index: number) => void;
  onBack: () => void;
  onRetry: () => void;
  onNearEnd: () => void;
}) {
  const label = kind ? KIND_META[kind].label : "";
  let status = "";
  if (limitReached) status = "You can reference at most 10 records per message.";
  else if (kind && loading) status = "Searching...";
  else if (kind && !error && !rows.length) status = `No ${label.toLowerCase()} matches.`;
  else if (!kind && noCategory) status = "No category matches. Type goal, finding, fact, asset or tool.";

  return (
    <div className="absolute inset-x-0 bottom-full z-20 mb-2 overflow-hidden rounded-lg border border-line bg-surface shadow-lg">
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5 text-xs text-muted">
        {kind ? (
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={onBack}
            className="rounded px-1 font-medium text-accent hover:underline"
            aria-label="Back to categories"
          >
            <span aria-hidden="true">&larr; </span>Categories
          </button>
        ) : (
          <span>Reference a record</span>
        )}
        {kind && <span className="font-medium text-fg">{label}</span>}
        <span className="ml-auto hidden sm:inline">Up/Down to move, Enter to select, Esc to close</span>
      </div>
      {!limitReached && rows.length > 0 && (
        <ul
          id={listId}
          role="listbox"
          aria-label={kind ? `${label} results` : "Record categories"}
          onScroll={(e) => {
            const el = e.currentTarget;
            if (el.scrollHeight - el.scrollTop - el.clientHeight < 48) onNearEnd();
          }}
          className="max-h-60 overflow-y-auto overscroll-contain py-1"
        >
          {rows.map((row, i) => {
            const meta = KIND_META[row.type === "category" ? row.kind : row.item.kind];
            const on = i === active;
            return (
              <li
                key={row.type === "category" ? `c-${row.kind}` : `i-${row.item.id}`}
                id={optionId(listId, i)}
                role="option"
                aria-selected={on}
                onMouseDown={(e) => e.preventDefault()}
                onMouseMove={() => { if (!on) onHover(i); }}
                onClick={() => onPick(row)}
                title={row.type === "item" ? row.item.label : undefined}
                className={`flex cursor-pointer items-center gap-2 px-3 py-1.5 text-sm ${on ? "bg-accent/10" : ""}`}
              >
                <span aria-hidden="true" className={`grid size-5 shrink-0 place-items-center rounded text-xs ${meta.tone}`}>{meta.glyph}</span>
                {row.type === "category" ? (
                  <>
                    <span className="font-medium">{meta.label}</span>
                    <span className="min-w-0 truncate text-xs text-muted">{meta.hint}</span>
                  </>
                ) : (
                  <>
                    <span className="min-w-0 flex-1 truncate">{row.item.label || `${meta.label} #${row.item.id}`}</span>
                    <span className="shrink-0 text-xs tabular-nums text-muted">#{row.item.id}</span>
                    {row.item.description && <span className="hidden max-w-[40%] shrink-0 truncate text-xs text-muted sm:inline">{row.item.description}</span>}
                  </>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <div aria-live="polite" className={status || error || loadingMore ? "flex items-center gap-2 px-3 py-2 text-xs text-muted" : "sr-only"}>
        {(loading || loadingMore) && <Spinner className="size-3" />}
        {status || (loadingMore ? "Loading more..." : rows.length ? `${rows.length} results` : "")}
        {error && (
          <>
            <span className="text-red-600 dark:text-red-400">{error}</span>
            <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={onRetry} className="font-medium text-accent hover:underline">Retry</button>
          </>
        )}
      </div>
    </div>
  );
}
