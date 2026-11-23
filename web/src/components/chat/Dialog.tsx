"use client";
import { useEffect, useId, useRef, type ReactNode } from "react";
import { Button } from "../ui";
import { Spinner } from "./icons";

/**
 * Modal built on the native <dialog>: focus trap, Escape, inert background and focus restore come from the browser.
 * An element with `data-autofocus` inside gets the initial focus, else the first focusable one.
 */
export function Dialog({
  open, onClose, title, children,
}: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      d.showModal();
      d.querySelector<HTMLElement>("[data-autofocus]")?.focus();
    } else if (!open && d.open) d.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      onClose={onClose}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      className="m-auto w-[min(26rem,calc(100vw_-_2rem))] rounded-xl border border-line bg-surface p-0 text-fg shadow-xl backdrop:bg-black/40"
    >
      {open && (
        <div className="space-y-4 p-5">
          <h2 id={titleId} className="text-base font-semibold tracking-tight">{title}</h2>
          {children}
        </div>
      )}
    </dialog>
  );
}

/** Confirm / cancel dialog. `onConfirm` may reject: the message is shown inside the dialog and it stays open. */
export function ConfirmDialog({
  open, title, children, confirmLabel, danger = false, pending = false, error = "", disabled = false, onConfirm, onCancel,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  pending?: boolean;
  error?: string;
  disabled?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Dialog open={open} onClose={onCancel} title={title}>
      <div className="text-sm text-muted">{children}</div>
      {error && <p role="alert" className="rounded-md bg-red-500/10 px-3 py-2 text-sm text-red-700 dark:text-red-300">{error}</p>}
      <div className="flex justify-end gap-2">
        {/* Destructive actions start on Cancel, so a stray Enter cannot delete anything. */}
        <Button onClick={onCancel} data-autofocus={danger ? "" : undefined}>Cancel</Button>
        <Button
          variant={danger ? "danger" : "primary"}
          disabled={pending || disabled}
          onClick={onConfirm}
          data-autofocus={danger ? undefined : ""}
          className="inline-flex items-center gap-1.5"
        >
          {pending && <Spinner />}
          {confirmLabel}
        </Button>
      </div>
    </Dialog>
  );
}
