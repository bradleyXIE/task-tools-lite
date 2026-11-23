import type { ChatMessage } from "@/lib/types";

/** Turn the flat, append-only message log into the blocks the transcript renders (pure, no React). */

export type ToolState = "running" | "queued" | "ok" | "failed" | "interrupted";

export type Block =
  | { type: "user"; key: string; row: ChatMessage }
  | { type: "text"; key: string; row: ChatMessage }
  | { type: "thinking"; key: string; row: ChatMessage }
  | { type: "tool"; key: string; use: ChatMessage | null; result: ChatMessage | null; state: ToolState }
  | { type: "error"; key: string; row: ChatMessage }
  /** The `result` row that closes a turn: token caption plus, for unusual endings, a note. */
  | { type: "end"; key: string; row: ChatMessage; note: boolean };

/** Message ids are BIGSERIAL values sent as strings; compare them numerically. */
export const idNum = (id: string) => Number(id);

/**
 * Pairs `tool_use` with `tool_result` by `tool_use_id` (the pair renders at the position of the use). Within a turn that
 * is still open, the first unanswered tool call is "running" and the rest are "queued" (tools run one after another);
 * in a settled turn an unanswered call is "interrupted". Keys are the row ids, so they never change between polls.
 */
export function buildBlocks(rows: readonly ChatMessage[]): Block[] {
  const settled = new Set<number>();
  const failed = new Set<number>();
  const uses = new Set<string>();
  const results = new Map<string, ChatMessage>();
  for (const r of rows) {
    if (r.kind === "result") settled.add(r.turn);
    else if (r.kind === "error") failed.add(r.turn);
    else if (r.kind === "tool_use" && r.tool_use_id) uses.add(r.tool_use_id);
    else if (r.kind === "tool_result" && r.tool_use_id) results.set(r.tool_use_id, r);
  }

  const out: Block[] = [];
  const hasRunning = new Set<number>();
  for (const r of rows) {
    const key = `m${r.id}`;
    switch (r.kind) {
      case "user":
        out.push({ type: "user", key, row: r });
        break;
      case "text":
      case "thinking":
        if (r.detail.trim()) out.push({ type: r.kind, key, row: r });
        break;
      case "tool_use": {
        const result = (r.tool_use_id && results.get(r.tool_use_id)) || null;
        let state: ToolState;
        if (result) state = result.is_error ? "failed" : "ok";
        else if (settled.has(r.turn)) state = "interrupted";
        else if (hasRunning.has(r.turn)) state = "queued";
        else { hasRunning.add(r.turn); state = "running"; }
        out.push({ type: "tool", key, use: r, result, state });
        break;
      }
      case "tool_result":
        // Orphan: its tool_use is older than the loaded window (or missing).
        if (!r.tool_use_id || !uses.has(r.tool_use_id)) {
          out.push({ type: "tool", key, use: null, result: r, state: r.is_error ? "failed" : "ok" });
        }
        break;
      case "error":
        out.push({ type: "error", key, row: r });
        break;
      case "result":
        out.push({ type: "end", key, row: r, note: r.summary !== "completed" && !(r.summary === "error" && failed.has(r.turn)) });
        break;
    }
  }
  return out;
}

/** True while the newest turn has no `result` row yet (the agent may still be writing rows). */
export function turnOpen(rows: readonly ChatMessage[]): boolean {
  const last = rows[rows.length - 1];
  return !!last && last.kind !== "result";
}
