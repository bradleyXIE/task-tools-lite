import type { MentionKind } from "@/lib/types";
import { CloseIcon } from "./icons";
import { KIND_META } from "./mentions";

/** A referenced record: `<glyph> #id label`. With `onRemove` it gets a remove button (composer); without, it is static (bubbles). */
export function MentionChip({
  kind, id, label, onRemove, className = "",
}: { kind: MentionKind; id: string; label: string; onRemove?: () => void; className?: string }) {
  const meta = KIND_META[kind];
  return (
    <span
      title={`${meta.label} #${id}${label ? `: ${label}` : ""}`}
      className={`inline-flex max-w-full items-center gap-1 rounded-md px-1.5 py-0.5 align-baseline text-xs font-medium ${meta.tone} ${className}`}
    >
      <span aria-hidden="true">{meta.glyph}</span>
      <span className="sr-only">{meta.label}</span>
      <span className="shrink-0 tabular-nums">#{id}</span>
      {label && <span className="min-w-0 max-w-[16rem] truncate font-normal">{label}</span>}
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${meta.label} #${id}`}
          className="-mr-0.5 ml-0.5 rounded p-0.5 opacity-70 hover:bg-black/10 hover:opacity-100 dark:hover:bg-white/10"
        >
          <CloseIcon className="size-3" />
        </button>
      )}
    </span>
  );
}
