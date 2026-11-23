"use client";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import type { SessionsData, Task } from "@/lib/types";
import { replaceQuery } from "@/lib/url";
import { ChatDrafts } from "../chat/drafts";
import { ChatGroup } from "../chat/ChatGroup";
import { useChatBridge } from "../chat/ChatBridge";
import { ChatBoundary } from "../chat/ChatBoundary";
import { ChatPane } from "../chat/ChatPane";
import { useChatLive } from "../chat/useChatLive";
import { Card, Empty, ErrorNote, Loading } from "../ui";
import { RunPane } from "./RunPane";
import { RunsGroup, defaultRunKey, runKey } from "./RunsGroup";
import { useRunEvents } from "./useRunEvents";

const CHAT_PARAM = /^chat:(\d+)$/;

type Selection = { kind: "chat"; id: string } | { kind: "run"; key: string } | null;

/**
 * Sessions tab: a list on the left (chat conversations about the task, then the runs of the task agent) and the
 * selected one on the right. `?session=chat:<id>` selects a conversation; without it the latest run is shown, as before.
 */
export function SessionsTab({
  task, sessions, sessionsError,
}: { task: Task; sessions: SessionsData | null; sessionsError: string }) {
  const taskId = task.id;
  const params = useSearchParams();
  const bridge = useChatBridge();
  const fallbackDrafts = useMemo(() => new ChatDrafts(), []);
  const drafts = bridge?.drafts ?? fallbackDrafts;
  const live = useChatLive(taskId);
  const { patchSessions, reloadSessions } = live;
  const [runSel, setRunSel] = useState<string | null>(null);

  const urlChat = CHAT_PARAM.exec(params.get("session") ?? "")?.[1] ?? null;
  const runs = sessions?.sessions ?? [];
  const chats = live.sessions;
  const runChoice = runSel && runs.some((r) => runKey(r.run_no) === runSel) ? runSel : defaultRunKey(sessions);
  const sel: Selection = urlChat ? { kind: "chat", id: urlChat }
    : runChoice ? { kind: "run", key: runChoice }
    : sessions && chats?.length ? { kind: "chat", id: live.current ?? chats[0].id }
    : null;
  const chatId = sel?.kind === "chat" ? sel.id : null;
  const run = useRunEvents(taskId, sel?.kind === "run");

  // Handlers read the selection through a ref so they keep their identity (memoised rows) when it changes.
  const current = useRef({ chatId, hasParam: !!params.get("session") });
  current.current = { chatId, hasParam: !!params.get("session") };
  const go = useCallback((session: string | null) => {
    replaceQuery((sp) => {
      sp.set("tab", "sessions");
      if (session) sp.set("session", session); else sp.delete("session");
    });
  }, []);
  const selectChat = useCallback((id: string) => go(`chat:${id}`), [go]);
  const selectRun = useCallback((key: string) => {
    setRunSel(key);
    if (current.current.hasParam) go(null);
  }, [go]);

  useEffect(() => {
    if (chatId) bridge?.noteViewed(chatId);
  }, [chatId, bridge]);

  // A deep link or "Ask" can name a session the list has not seen yet: refresh the list once per id.
  const asked = useRef(new Set<string>());
  useEffect(() => {
    if (!urlChat || !chats || chats.some((s) => s.id === urlChat) || asked.current.has(urlChat)) return;
    asked.current.add(urlChat);
    void reloadSessions();
  }, [urlChat, chats, reloadSessions]);

  const createChat = useCallback(async () => {
    const s = await api.chat.createSession(taskId);
    patchSessions((list) => [s, ...list.filter((x) => x.id !== s.id)]);
    drafts.requestFocus(s.id);
    go(`chat:${s.id}`);
  }, [taskId, patchSessions, drafts, go]);

  const renameChat = useCallback(async (id: string, title: string) => {
    const s = await api.chat.renameSession(taskId, id, title);
    patchSessions((list) => list.map((x) => (x.id === id ? s : x)));
  }, [taskId, patchSessions]);

  const deleteChat = useCallback(async (id: string) => {
    await api.chat.deleteSession(taskId, id);
    drafts.drop(id);
    patchSessions((list) => list.filter((x) => x.id !== id));
    if (current.current.chatId === id) go(null);
  }, [taskId, patchSessions, drafts, go]);

  const leaveChat = useCallback(() => go(null), [go]);

  const status = live.status;
  let pane: ReactNode;
  if (sel?.kind === "chat") {
    pane = (
      <ChatBoundary key={sel.id}>
        <ChatPane
          taskId={taskId}
          sessionId={sel.id}
          session={chats?.find((s) => s.id === sel.id) ?? null}
          live={live}
          drafts={drafts}
          onGone={leaveChat}
          onOpenSession={selectChat}
        />
      </ChatBoundary>
    );
  } else if (sel?.kind === "run") {
    const session = runs.find((r) => runKey(r.run_no) === sel.key);
    pane = session ? (
      <RunPane
        key={sel.key}
        session={session}
        events={run.events}
        loading={run.loading}
        error={run.error}
        sessionsError={sessionsError}
        live={task.status === "running"}
      />
    ) : null;
  } else if (!sessions || !chats) {
    pane = <Loading />;
  } else {
    pane = <Card><ErrorNote message={sessionsError} /><Empty>No sessions yet. The agent has not run. Start a chat to review this task.</Empty></Card>;
  }

  return (
    <div className="grid min-h-0 flex-1 gap-4 md:grid-cols-[15rem_minmax(0,1fr)] md:grid-rows-[minmax(0,1fr)]">
      <div className="min-w-0 space-y-5 md:overflow-y-auto md:pr-1">
        <ChatGroup
          sessions={chats}
          runningId={status?.running ? status.session_id : null}
          error={live.error}
          selectedId={chatId}
          totals={live.totals}
          onSelect={selectChat}
          onCreate={createChat}
          onRename={renameChat}
          onDelete={deleteChat}
          onRetry={reloadSessions}
        />
        <RunsGroup data={sessions} selected={sel?.kind === "run" ? sel.key : null} live={task.status === "running"} onSelect={selectRun} />
      </div>
      <div className="session-pane flex min-h-0 min-w-0 flex-col">{pane}</div>
    </div>
  );
}
