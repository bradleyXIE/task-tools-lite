import type { MentionKind } from "@/lib/types";

/** Pure helpers for `@[kind#id label]` mention tokens (CONTRACT4). No React in here. */

export const MENTION_KINDS: readonly MentionKind[] = ["goal", "finding", "fact", "asset", "event"];
export const MAX_MENTIONS = 10;
export const MAX_MESSAGE_CHARS = 20000;
const MAX_QUERY = 220;
const MAX_LABEL = 100;

// Kind glyphs match the graph legend (goal, finding, fact, asset); the gear stands for a tool call.
export const KIND_META: Record<MentionKind, { label: string; glyph: string; tone: string; hint: string }> = {
  goal: { label: "Goal", glyph: "○", tone: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300", hint: "A goal of this task" },
  finding: { label: "Finding", glyph: "⚑", tone: "bg-orange-500/10 text-orange-700 dark:text-orange-300", hint: "A reported finding" },
  fact: { label: "Fact", glyph: "§", tone: "bg-violet-500/10 text-violet-700 dark:text-violet-300", hint: "A recorded fact" },
  asset: { label: "Asset", glyph: "◇", tone: "bg-sky-500/10 text-sky-700 dark:text-sky-300", hint: "A discovered asset" },
  event: { label: "Tool call", glyph: "⚙", tone: "bg-stone-500/15 text-stone-700 dark:text-stone-300", hint: "One tool call made by the task agent" },
};

export interface MentionRef { kind: MentionKind; id: string; label: string }

/** Display-only label: no brackets, collapsed whitespace, max 100 chars. Only kind and id are trusted by the server. */
export function cleanLabel(s: string): string {
  return s.replace(/\[/g, "(").replace(/\]/g, ")").replace(/\s+/g, " ").trim().slice(0, MAX_LABEL);
}

/** The text stored in the message: `@[kind#id label]`. */
export function mentionToken(m: MentionRef): string {
  const label = cleanLabel(m.label);
  return `@[${m.kind}#${m.id}${label ? ` ${label}` : ""}]`;
}

const TOKEN_SRC = String.raw`@\[(goal|finding|fact|asset|event)#([0-9]+)(?: ([^\]\r\n]*))?\]`;

export type Part =
  | { type: "text"; text: string }
  | { type: "mention"; kind: MentionKind; id: string; label: string; raw: string };

/** Split a message into plain text and mention tokens, in order. */
export function splitMentions(text: string): Part[] {
  const out: Part[] = [];
  let last = 0;
  for (const m of text.matchAll(new RegExp(TOKEN_SRC, "g"))) {
    const at = m.index ?? 0;
    if (at > last) out.push({ type: "text", text: text.slice(last, at) });
    out.push({ type: "mention", kind: m[1] as MentionKind, id: m[2], label: (m[3] ?? "").trim(), raw: m[0] });
    last = at + m[0].length;
  }
  if (last < text.length) out.push({ type: "text", text: text.slice(last) });
  return out;
}

/** Distinct references in first-seen order. */
export function parseMentions(text: string): MentionRef[] {
  const seen = new Set<string>();
  const out: MentionRef[] = [];
  for (const p of splitMentions(text)) {
    if (p.type !== "mention") continue;
    const k = `${p.kind}#${p.id}`;
    if (seen.has(k)) continue;
    seen.add(k);
    out.push({ kind: p.kind, id: p.id, label: p.label });
  }
  return out;
}

/** Remove every token for kind+id, plus one space that followed it. */
export function removeMention(text: string, kind: MentionKind, id: string): string {
  let out = "";
  let dropped = false; // the previous part was a removed token
  for (const p of splitMentions(text)) {
    if (p.type === "mention") {
      dropped = p.kind === kind && p.id === id;
      if (!dropped) out += p.raw;
    } else {
      out += dropped ? p.text.replace(/^ /, "") : p.text;
      dropped = false;
    }
  }
  return out;
}

export interface Trigger { start: number; end: number; query: string }

/**
 * Find the `@query` the caret is in. `@` must not follow `[\w.+/-]` (so e-mail addresses and paths do not trigger),
 * the query may not contain `[`, `]`, `@` or a newline, and is at most 220 chars.
 */
export function findTrigger(text: string, caret: number): Trigger | null {
  for (let i = caret - 1; i >= 0; i--) {
    const ch = text[i];
    if (ch === "@") {
      if (i > 0 && /[\w.+/-]/.test(text[i - 1])) return null;
      const query = text.slice(i + 1, caret);
      return query.length > MAX_QUERY ? null : { start: i, end: caret, query };
    }
    if (ch === "[" || ch === "]" || ch === "\n" || ch === "\r") return null;
    if (caret - i > MAX_QUERY + 1) return null;
  }
  return null;
}

/** Does a category row (Goal, Finding, ...) match what the user typed after `@`? */
export function categoryMatches(kind: MentionKind, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const meta = KIND_META[kind];
  return `${meta.label} ${kind} ${kind === "event" ? "tool call" : ""}`.toLowerCase().includes(q);
}
