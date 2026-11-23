"use client";
import Link from "next/link";
import { useRouter, useSearchParams, usePathname } from "next/navigation";
import { Suspense, useCallback, useRef, type KeyboardEvent } from "react";
import { useState } from "react";
import { api, errMsg } from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { ChatBridgeProvider, useChatBridgeValue } from "../chat/ChatBridge";
import { Button, ErrorNote, Loading, StatusBadge } from "../ui";
import { FindingsTab } from "./FindingsTab";
import { GraphTab } from "./GraphTab";
import { OverviewTab } from "./OverviewTab";
import { ReportTab } from "./ReportTab";
import { SessionsTab } from "./SessionsTab";

const TABS = [
  { key: "overview", label: "Overview" },
  { key: "sessions", label: "Sessions" },
  { key: "graph", label: "Graph" },
  { key: "findings", label: "Findings" },
  { key: "report", label: "Report" },
] as const;
type TabKey = (typeof TABS)[number]["key"];
/** Tabs whose content sizes itself to the panel instead of scrolling. */
const FILL = new Set<TabKey>(["sessions", "graph"]);

export function TaskShell({ id }: { id: string }) {
  return (
    <Suspense fallback={<Loading />}>
      <Shell key={id} id={id} />
    </Suspense>
  );
}

function Shell({ id }: { id: string }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const raw = params.get("tab");
  const tab: TabKey = TABS.some((t) => t.key === raw) ? (raw as TabKey) : "overview";

  const task = usePoll(() => api.tasks.get(id), 2000, [id]);
  const goals = usePoll(() => api.tasks.goals(id), 2000, [id]);
  const hints = usePoll(() => api.tasks.hints(id), 4000, [id]);
  const sessions = usePoll(() => api.tasks.sessions(id), task.data?.status === "running" ? 3000 : 0, [id, task.data?.status]);
  const [actionError, setActionError] = useState("");
  const bridge = useChatBridgeValue(id, setActionError);
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  const setTab = useCallback((k: TabKey) => {
    const sp = new URLSearchParams(params.toString());
    if (k === "overview") sp.delete("tab"); else sp.set("tab", k);
    if (k !== "sessions") sp.delete("session");
    const q = sp.toString();
    router.replace(q ? `${pathname}?${q}` : pathname, { scroll: false });
  }, [params, pathname, router]);

  async function act(fn: () => Promise<unknown>, after?: () => void) {
    setActionError("");
    try { await fn(); after?.(); await Promise.all([task.reload(), goals.reload(), hints.reload()]); }
    catch (e) { setActionError(errMsg(e)); }
  }

  function onKey(e: KeyboardEvent) {
    const i = TABS.findIndex((t) => t.key === tab);
    let n = -1;
    if (e.key === "ArrowRight") n = (i + 1) % TABS.length;
    else if (e.key === "ArrowLeft") n = (i + TABS.length - 1) % TABS.length;
    else if (e.key === "Home") n = 0;
    else if (e.key === "End") n = TABS.length - 1;
    if (n < 0) return;
    e.preventDefault();
    setTab(TABS[n].key);
    tabRefs.current[TABS[n].key]?.focus();
  }

  if (task.loading && !task.data) return <div className="p-6"><Loading /></div>;
  if (!task.data) return <div className="p-6"><ErrorNote message={task.error || "Task not found"} /></div>;
  const t = task.data;
  const terminal = ["done", "failed", "timeout"].includes(t.status);
  const totals = sessions.data?.totals;

  return (
    <ChatBridgeProvider value={bridge}>
      <div className="flex min-h-0 flex-1 flex-col">
        {/* One compact row: breadcrumb + status on the left, tabs right after it, controls at the far end. */}
        <header className="no-print mx-auto w-full max-w-7xl shrink-0 px-4 lg:px-6">
          <div className="flex flex-wrap items-center gap-x-4 border-b border-line">
            <div className="flex h-10 min-w-0 max-w-full items-center gap-2 text-sm sm:max-w-[26rem]">
              <Link href="/tasks" className="shrink-0 text-muted hover:text-fg">Tasks</Link>
              <span aria-hidden className="text-line">/</span>
              <h1 className="min-w-0 truncate font-semibold" title={t.goal}>{t.name || `Task ${t.id}`}</h1>
              <StatusBadge status={t.status} />
            </div>
            <span aria-hidden className="hidden h-4 w-px bg-line sm:block" />
            <div role="tablist" aria-label="Task sections" onKeyDown={onKey} className="-mb-px flex min-w-0 overflow-x-auto max-sm:order-last max-sm:basis-full">
              {TABS.map((x) => {
                const sel = x.key === tab;
                return (
                  <button
                    key={x.key}
                    ref={(el) => { tabRefs.current[x.key] = el; }}
                    role="tab"
                    id={`tab-${x.key}`}
                    aria-selected={sel}
                    aria-controls={`panel-${x.key}`}
                    tabIndex={sel ? 0 : -1}
                    onClick={() => setTab(x.key)}
                    className={`h-10 whitespace-nowrap border-b-2 px-2.5 text-[13px] font-medium transition ${sel ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg"}`}
                  >
                    {x.label}
                  </button>
                );
              })}
            </div>
            <div className="ml-auto flex items-center gap-2">
              {t.pause_reason && t.status === "paused" && <span className="hidden max-w-[16rem] truncate text-xs text-amber-700 md:inline dark:text-amber-300" title={t.pause_reason}>Paused: {t.pause_reason}</span>}
              {!terminal && t.status === "paused" && <Button className="!px-2.5 !py-1 text-xs" variant="primary" onClick={() => act(() => api.tasks.control(id, "resume"))}>Resume</Button>}
              {!terminal && t.status === "running" && <Button className="!px-2.5 !py-1 text-xs" onClick={() => act(() => api.tasks.control(id, "pause"))}>Pause</Button>}
            </div>
          </div>
          {(actionError || task.error) && <div className="pt-2"><ErrorNote message={actionError || task.error} /></div>}
        </header>

        {/* The panel takes the rest of the screen; full-height tabs (sessions, graph) fill it, the others scroll inside it. */}
        <div
          role="tabpanel"
          id={`panel-${tab}`}
          aria-labelledby={`tab-${tab}`}
          tabIndex={-1}
          className={`min-h-0 flex-1 py-4 ${FILL.has(tab) ? "flex flex-col overflow-y-auto md:overflow-hidden" : "overflow-y-auto"}`}
        >
          {/* Centred column: content keeps a readable width instead of spanning the whole screen. */}
          <div className={`mx-auto w-full max-w-7xl px-4 lg:px-6 ${FILL.has(tab) ? "flex min-h-0 flex-1 flex-col" : ""}`}>
          {tab === "overview" && (
            <OverviewTab task={t} totals={totals} goals={goals.data} hints={hints.data} loadingGoals={goals.loading} loadingHints={hints.loading} terminal={terminal} act={act} />
          )}
          {tab === "sessions" && <SessionsTab task={t} sessions={sessions.data} sessionsError={sessions.error} />}
          {tab === "graph" && <GraphTab task={t} />}
          {tab === "findings" && <FindingsTab task={t} />}
          {tab === "report" && <ReportTab task={t} />}
          </div>
        </div>
      </div>
    </ChatBridgeProvider>
  );
}
