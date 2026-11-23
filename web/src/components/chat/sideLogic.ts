import type { SideQuestion, SideStatus } from "@/lib/types";

/**
 * Pure helpers of the side-question panel (CONTRACT5). No React and no runtime imports: `sideLogic.test.ts` runs this
 * file directly with `node --test`.
 */

/** Server limit of one side question (raw text, mention tokens included). */
export const MAX_SIDE_CHARS = 4000;

/** Drafts live in the shared `ChatDrafts` store; the side composer of a session uses this key next to the session id. */
export const sideDraftKey = (sessionId: string) => `side:${sessionId}`;

const idNum = (id: string) => Number(id);

const BTW = /^\/btw(?:\s|$)/;

/**
 * The `/btw` command in a draft: `null` when the draft is not a command, `""` for a bare `/btw`, else the question.
 * Leading whitespace is ignored.
 */
export function parseSideCommand(draft: string): string | null {
  const t = draft.trimStart();
  return BTW.test(t) ? t.slice(4).trim() : null;
}

/**
 * Request id of one submit (the server de-duplicates on it). `crypto.randomUUID` only exists in secure contexts, so a
 * page opened over plain http on a LAN address falls back to random bytes. Always matches `[A-Za-z0-9._:-]{1,128}`.
 */
export function newRequestId(): string {
  const c: Crypto | undefined = typeof crypto === "undefined" ? undefined : crypto;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  const bytes = new Uint8Array(16);
  if (c && typeof c.getRandomValues === "function") c.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export const STATUS_META: Record<SideStatus, { label: string; cls: string }> = {
  running: { label: "Answering", cls: "bg-sky-500/15 text-sky-700 dark:text-sky-300" },
  completed: { label: "Completed", cls: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" },
  failed: { label: "Failed", cls: "bg-red-500/15 text-red-700 dark:text-red-300" },
  cancelled: { label: "Stopped", cls: "bg-stone-500/15 text-stone-600 dark:text-stone-300" },
  interrupted: { label: "Interrupted", cls: "bg-amber-500/15 text-amber-800 dark:text-amber-300" },
};

/** Statuses whose question text goes back into the draft. */
export const isRetryable = (s: SideStatus) => s === "failed" || s === "cancelled" || s === "interrupted";

const p2 = (n: number) => String(n).padStart(2, "0");

/** `HH:mm` in local time ("" for an invalid date). */
export function hhmm(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : `${p2(d.getHours())}:${p2(d.getMinutes())}`;
}

/** Markdown without its markup, cut for a screen-reader announcement. */
export const plain = (md: string): string =>
  md.replace(/```[\s\S]*?```/g, " code block ").replace(/[`*_#>|~]/g, "").replace(/\s+/g, " ").trim().slice(0, 300);

/** What a screen reader hears when a side question settles. */
export function announcement(q: SideQuestion): string {
  switch (q.status) {
    case "completed": return q.answer.trim() ? `Side answer: ${plain(q.answer)}` : "The side question was answered.";
    case "failed": return q.error ? `The side question failed: ${plain(q.error)}` : "The side question failed.";
    case "cancelled": return "The side question was stopped.";
    case "interrupted": return "The side question was interrupted.";
    default: return "";
  }
}

/** Rows come straight from the server: a null text field would crash a render. Returns the row itself when it is fine. */
export function normalize(q: SideQuestion): SideQuestion {
  return q.question == null || q.answer == null || q.error == null || q.model == null
    ? { ...q, question: q.question ?? "", answer: q.answer ?? "", error: q.error ?? "", model: q.model ?? "" }
    : q;
}

/** Insert or replace by id, keeping the list ascending. Returns a new array. */
export function upsert(list: readonly SideQuestion[], item: SideQuestion): SideQuestion[] {
  const at = list.findIndex((q) => q.id === item.id);
  if (at >= 0) {
    const next = list.slice();
    next[at] = item;
    return next;
  }
  const n = idNum(item.id);
  const before = list.findIndex((q) => idNum(q.id) > n);
  return before < 0 ? [...list, item] : [...list.slice(0, before), item, ...list.slice(before)];
}

const same = (a: SideQuestion, b: SideQuestion) =>
  a.status === b.status && a.answer === b.answer && a.error === b.error && a.model === b.model && a.question === b.question &&
  a.finished_at === b.finished_at && a.input_tokens === b.input_tokens && a.output_tokens === b.output_tokens &&
  a.context_at === b.context_at;

/**
 * Apply a fresh "latest page" to the list we hold. Rows of the page replace ours (an unchanged row keeps its object, so
 * memoised cards do not re-render on every poll); rows older than the page (earlier pages the user loaded) stay; rows
 * inside the page's range that the server no longer returns were deleted elsewhere and go. When the server has no
 * rows at all the list is emptied. Returns `prev` itself when nothing changed.
 */
export function mergeLatest(prev: SideQuestion[], fresh: SideQuestion[], hasMore: boolean): SideQuestion[] {
  if (!fresh.length) return hasMore || !prev.length ? prev : [];
  const floor = Math.min(...fresh.map((q) => idNum(q.id)));
  const old = new Map(prev.map((q) => [q.id, q]));
  const head = prev.filter((q) => idNum(q.id) < floor);
  const tail = fresh.map((q) => {
    const o = old.get(q.id);
    return o && same(o, q) ? o : q;
  });
  const next = [...head, ...tail];
  return next.length === prev.length && next.every((q, i) => q === prev[i]) ? prev : next;
}

/** Rows that were running in `prev` and are not any more in `next`. */
export function settledBetween(prev: readonly SideQuestion[], next: readonly SideQuestion[]): SideQuestion[] {
  const was = new Map(prev.map((q) => [q.id, q.status]));
  return next.filter((q) => was.get(q.id) === "running" && q.status !== "running");
}
