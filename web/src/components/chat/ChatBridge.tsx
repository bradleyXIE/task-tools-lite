"use client";
import { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import { api, errMsg } from "@/lib/api";
import type { MentionKind } from "@/lib/types";
import { replaceQuery } from "@/lib/url";
import { ChatDrafts } from "./drafts";
import { ChatIcon, Spinner } from "./icons";
import { KIND_META, mentionToken, type MentionRef } from "./mentions";

/** What the task page offers to every tab: "Ask in chat" and the shared composer drafts. */
export interface ChatBridge {
  drafts: ChatDrafts;
  /**
   * Open the chat of this task and add a reference to its composer draft: the session the user looked at last
   * (else the newest, else a new one) is selected via `?tab=sessions&session=chat:<id>` and its composer is focused.
   */
  askInChat: (ref: MentionRef) => Promise<void>;
  /** The Sessions tab reports which chat session is open, so a later "Ask" goes to the same conversation. */
  noteViewed: (sessionId: string) => void;
}

const Ctx = createContext<ChatBridge | null>(null);
export const ChatBridgeProvider = Ctx.Provider;
/** `null` outside a task page: callers render nothing. */
export const useChatBridge = () => useContext(Ctx);

/** Build the bridge for one task page. Call it once in the page shell and pass the result to `ChatBridgeProvider`. */
export function useChatBridgeValue(taskId: string, onError: (message: string) => void): ChatBridge {
  const drafts = useMemo(() => new ChatDrafts(), [taskId]);
  const viewed = useRef<string | null>(null);
  const busy = useRef(false);
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;

  const askInChat = useCallback(async (ref: MentionRef) => {
    if (busy.current) return;
    busy.current = true;
    try {
      const data = await api.chat.sessions(taskId);
      const known = viewed.current && data.sessions.some((s) => s.id === viewed.current) ? viewed.current : null;
      const sid = known ?? data.current ?? data.sessions[0]?.id ?? (await api.chat.createSession(taskId)).id;
      drafts.append(sid, `${mentionToken(ref)} `);
      drafts.requestFocus(sid);
      viewed.current = sid;
      replaceQuery((sp) => {
        sp.set("tab", "sessions");
        sp.set("session", `chat:${sid}`);
      });
    } catch (e) {
      onErrorRef.current(errMsg(e));
    } finally {
      busy.current = false;
    }
  }, [taskId, drafts]);

  const noteViewed = useCallback((sessionId: string) => { viewed.current = sessionId; }, []);
  return useMemo(() => ({ drafts, askInChat, noteViewed }), [drafts, askInChat, noteViewed]);
}

/** Small "Ask" button that opens the chat with a reference to one record (goal, finding, fact, asset or tool call). */
export function AskButton({
  kind, id, label, className = "",
}: { kind: MentionKind; id: string; label: string; className?: string }) {
  const bridge = useChatBridge();
  const [pending, setPending] = useState(false);
  if (!bridge) return null;
  const meta = KIND_META[kind];
  return (
    <button
      type="button"
      disabled={pending}
      title="Ask in chat"
      aria-label={`Ask in chat about ${meta.label.toLowerCase()} #${id}`}
      onClick={async (e) => {
        e.stopPropagation();
        setPending(true);
        try { await bridge.askInChat({ kind, id, label }); } finally { setPending(false); }
      }}
      className={`inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-muted transition hover:bg-accent/10 hover:text-accent disabled:opacity-60 ${className}`}
    >
      {pending ? <Spinner className="size-3.5" /> : <ChatIcon className="size-3.5" />}
      Ask
    </button>
  );
}
