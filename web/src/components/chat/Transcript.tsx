"use client";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ChatMessage } from "@/lib/types";
import { buildBlocks, idNum } from "./blocks";
import { ArrowDownIcon, Spinner } from "./icons";
import { AssistantText, EndRow, ErrorRow, ReasoningBlock, UserBubble, WorkingRow } from "./Rows";
import { ToolBlock } from "./ToolBlock";

const PIN_PX = 60; // within this distance of the bottom the view follows new rows

/** Markdown without its markup, cut for a screen-reader announcement. */
const plain = (md: string) =>
  md.replace(/```[\s\S]*?```/g, " code block ").replace(/[`*_#>|~]/g, "").replace(/\s+/g, " ").trim().slice(0, 300);

export function Transcript({
  taskId, rows, loaded, error, olderError, hasMore, loadingOlder, working, startedAt, pinSignal, empty, onLoadOlder, onRetry,
}: {
  taskId: string;
  rows: ChatMessage[];
  loaded: boolean;
  error: string;
  olderError: string;
  hasMore: boolean;
  loadingOlder: boolean;
  working: boolean;
  startedAt: string | null;
  /** Bump to jump to the bottom and follow again (the user just sent a message). */
  pinSignal: number;
  /** Shown when the session has no rows yet. */
  empty: ReactNode;
  onLoadOlder: () => void;
  onRetry: () => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const lastHeight = useRef(0);
  const firstId = useRef<string | undefined>(undefined);
  const [away, setAway] = useState(false);
  const blocks = useMemo(() => buildBlocks(rows), [rows]);

  // Screen readers: the log itself is silent (a reload or "load earlier" would read out pages of history); instead
  // the end of every new turn is announced once, with the start of the answer.
  const [said, setSaid] = useState("");
  const announced = useRef<number | null>(null);
  useEffect(() => {
    if (!loaded) return;
    const newest = rows.length ? idNum(rows[rows.length - 1].id) : 0;
    if (announced.current === null) { announced.current = newest; return; }
    const seen = announced.current;
    announced.current = newest;
    const end = rows.findLast((r) => r.kind === "result" && idNum(r.id) > seen);
    if (!end) return;
    const turn = rows.filter((r) => r.turn === end.turn);
    const answer = turn.findLast((r) => r.kind === "text");
    const failure = turn.findLast((r) => r.kind === "error");
    setSaid(answer ? `Review agent: ${plain(answer.detail)}` : failure ? `Error: ${plain(failure.detail)}` : "The review agent finished.");
  }, [rows, loaded]);

  const toBottom = useCallback(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, []);

  // After every change of the log: keep the view where the user is. Older rows prepended above push the content
  // down by exactly the height they add; otherwise follow the bottom while pinned.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const first = rows[0]?.id;
    const prepended = firstId.current !== undefined && first !== undefined && idNum(first) < idNum(firstId.current);
    if (prepended) el.scrollTop += el.scrollHeight - lastHeight.current;
    else if (pinned.current) el.scrollTop = el.scrollHeight;
    firstId.current = first;
    lastHeight.current = el.scrollHeight;
  }, [rows, working, loaded]);

  // Late layout changes (a composer banner, Markdown, a block opening) keep a pinned view at the bottom.
  useEffect(() => {
    const el = scroller.current;
    const inner = content.current;
    if (!el || !inner || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (pinned.current) el.scrollTop = el.scrollHeight;
      lastHeight.current = el.scrollHeight;
    });
    ro.observe(el);
    ro.observe(inner);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    if (!pinSignal) return;
    pinned.current = true;
    setAway(false);
    toBottom();
  }, [pinSignal, toBottom]);

  const measure = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight <= PIN_PX;
    pinned.current = near;
    lastHeight.current = el.scrollHeight;
    setAway(!near);
    return el;
  }, []);

  function onScroll() {
    const el = measure();
    if (el && el.scrollTop <= 80 && hasMore && !loadingOlder) onLoadOlder();
  }

  // Opening or closing a block is the user reading: stop following the bottom.
  function onClickCapture(e: React.MouseEvent) {
    if ((e.target as Element).closest?.("button[aria-expanded]")) {
      pinned.current = false;
      requestAnimationFrame(measure);
    }
  }

  let prevTool = false;
  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={scroller}
        role="log"
        aria-live="off"
        aria-label="Conversation"
        tabIndex={0}
        onScroll={onScroll}
        onClickCapture={onClickCapture}
        className="scroll-contain absolute inset-0 overflow-y-auto"
      >
        <div ref={content} className="mx-auto flex w-full max-w-3xl flex-col gap-3 px-3 py-4 sm:px-4">
          {!loaded ? (
            error ? (
              <div className="space-y-2 py-8 text-center text-sm">
                <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>
                <button type="button" onClick={onRetry} className="rounded-md border border-line bg-surface px-3 py-1.5 font-medium hover:bg-line/50">Retry</button>
              </div>
            ) : (
              <p className="py-8 text-center text-sm text-muted" aria-busy="true">Loading&hellip;</p>
            )
          ) : (
            <>
              {hasMore && (
                <div className="text-center">
                  <button
                    type="button"
                    onClick={onLoadOlder}
                    disabled={loadingOlder}
                    className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1 text-xs font-medium text-muted hover:text-fg disabled:opacity-60"
                  >
                    {loadingOlder && <Spinner className="size-3" />}
                    {loadingOlder ? "Loading earlier messages..." : "Load earlier messages"}
                  </button>
                  {olderError && <p role="alert" className="mt-1 text-xs text-red-700 dark:text-red-300">{olderError}</p>}
                </div>
              )}
              {!rows.length && !working && empty}
              {blocks.map((b) => {
                const isTool = b.type === "tool";
                const tight = isTool && prevTool;
                prevTool = isTool;
                switch (b.type) {
                  case "user": return <UserBubble key={b.key} row={b.row} />;
                  case "text": return <AssistantText key={b.key} row={b.row} />;
                  case "thinking": return <ReasoningBlock key={b.key} taskId={taskId} row={b.row} />;
                  case "tool":
                    return (
                      <div key={b.key} className={tight ? "-mt-1.5" : undefined}>
                        <ToolBlock taskId={taskId} use={b.use} result={b.result} state={b.state} />
                      </div>
                    );
                  case "error": return <ErrorRow key={b.key} row={b.row} />;
                  case "end": return <EndRow key={b.key} row={b.row} note={b.note} />;
                }
              })}
              {working && <WorkingRow startedAt={startedAt} />}
              {error && <p role="alert" className="text-xs text-red-700 dark:text-red-300">Could not refresh: {error}</p>}
            </>
          )}
        </div>
      </div>
      <p role="status" className="sr-only">{said}</p>
      {away && (
        <button
          type="button"
          onClick={() => { pinned.current = true; toBottom(); setAway(false); }}
          aria-label="Scroll to the latest message"
          className="absolute bottom-3 left-1/2 inline-flex -translate-x-1/2 items-center gap-1 rounded-full border border-line bg-surface px-3 py-1 text-xs font-medium shadow-md hover:bg-line/50"
        >
          <ArrowDownIcon className="size-3.5" />
          Latest
        </button>
      )}
    </div>
  );
}
