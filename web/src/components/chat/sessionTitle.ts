import type { ChatSession } from "@/lib/types";

/** The title a session shows: its own, or `Chat - Session #<seq>` while it has none. */
export const sessionTitle = (s: Pick<ChatSession, "title" | "seq">): string => s.title.trim() || `Chat - Session #${s.seq}`;
