import type {
  Asset, ChatMessage, ChatMessagesPage, ChatSendResult, ChatSession, ChatSessionsData, ChatStatus,
  Fact, Finding, GraphData, MentionKind, MentionsPage, ReportData, SessionsData, SideQuestion, SideQuestionsPage,
  Goal, Hint, LlmSettings, LlmSettingsPatch, LlmTestResult, NewTask, NewTemplate, NewTool, Task, TaskEvent,
  TaskTemplate, Tool, ToolCallResult,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** FastAPI `detail` is a string, or a list of validation errors. */
function detailText(d: unknown): string {
  if (typeof d === "string") return d;
  if (Array.isArray(d)) {
    return d.map((x) => (x && typeof x === "object" && "msg" in x ? String((x as { msg: unknown }).msg) : JSON.stringify(x))).join("; ");
  }
  return JSON.stringify(d);
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
    cache: "no-store",
  });
  if (!res.ok) {
    let msg = res.statusText || `HTTP ${res.status}`;
    try {
      const j = await res.json();
      if (j?.detail) msg = detailText(j.detail);
    } catch {}
    throw new ApiError(res.status, msg);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

const body = (data: unknown) => JSON.stringify(data);
const qs = (p: Record<string, string | number | null | undefined>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(p)) if (v !== undefined && v !== null && v !== "") s.set(k, String(v));
  const out = s.toString();
  return out ? `?${out}` : "";
};

export const api = {
  tasks: {
    list: (status?: string) =>
      req<{ tasks: Task[] }>(`/tasks${qs({ status })}`).then((r) => r.tasks),
    get: (id: string) => req<Task>(`/tasks/${id}`),
    create: (t: NewTask) => req<Task>("/tasks", { method: "POST", body: body(t) }),
    update: (id: string, p: { name?: string; description?: string }) =>
      req<Task>(`/tasks/${id}`, { method: "PATCH", body: body(p) }),
    remove: (id: string) => req<{ ok: boolean }>(`/tasks/${id}`, { method: "DELETE" }),
    control: (id: string, action: "pause" | "resume") =>
      req<Task>(`/tasks/${id}/control`, { method: "POST", body: body({ action }) }),
    goals: (id: string) => req<{ goals: Goal[] }>(`/tasks/${id}/goals`).then((r) => r.goals),
    addGoals: (id: string, texts: string[]) =>
      req<{ goals: Goal[] }>(`/tasks/${id}/goals`, { method: "POST", body: body({ texts }) }),
    markGoalMet: (id: string, gid: string, evidence?: string) =>
      req<Goal>(`/tasks/${id}/goals/${gid}`, {
        method: "PATCH",
        body: body({ met: true, evidence }),
      }),
    hints: (id: string) => req<{ hints: Hint[] }>(`/tasks/${id}/hints`).then((r) => r.hints),
    addHint: (id: string, text: string) =>
      req<Hint>(`/tasks/${id}/hints`, { method: "POST", body: body({ text }) }),
    events: (id: string, afterId?: string) =>
      req<{ events: TaskEvent[] }>(`/tasks/${id}/events${qs({ after_id: afterId })}`).then(
        (r) => r.events,
      ),
    sessions: (id: string) => req<SessionsData>(`/tasks/${id}/sessions`),
    graph: (id: string) => req<GraphData>(`/tasks/${id}/graph`),
    findings: (id: string) => req<{ findings: Finding[] }>(`/tasks/${id}/findings`).then((r) => r.findings),
    facts: (id: string) => req<{ facts: Fact[] }>(`/tasks/${id}/facts`).then((r) => r.facts),
    assets: (id: string) => req<{ assets: Asset[] }>(`/tasks/${id}/assets`).then((r) => r.assets),
    report: (id: string) => req<ReportData>(`/tasks/${id}/report`),
    reportDownloadUrl: (id: string) => `/api/tasks/${id}/report${qs({ download: 1 })}`,
  },
  /** Review chat (CONTRACT4). All ids are strings; `signal` lets pollers cancel stale requests. */
  chat: {
    sessions: (taskId: string, signal?: AbortSignal) =>
      req<ChatSessionsData>(`/tasks/${taskId}/chat/sessions`, { signal }),
    createSession: (taskId: string, title?: string) =>
      req<ChatSession>(`/tasks/${taskId}/chat/sessions`, { method: "POST", body: body(title ? { title } : {}) }),
    renameSession: (taskId: string, sid: string, title: string) =>
      req<ChatSession>(`/tasks/${taskId}/chat/sessions/${sid}`, { method: "PATCH", body: body({ title }) }),
    deleteSession: (taskId: string, sid: string) =>
      req<{ ok: boolean }>(`/tasks/${taskId}/chat/sessions/${sid}`, { method: "DELETE" }),
    /** No params: latest page. `after_id`: rows newer than the id. `before_id`: the page just older than the id. */
    messages: (
      taskId: string, sid: string,
      p: { after_id?: string; before_id?: string; limit?: number } = {},
      signal?: AbortSignal,
    ) => req<ChatMessagesPage>(`/tasks/${taskId}/chat/sessions/${sid}/messages${qs(p)}`, { signal }),
    message: (taskId: string, sid: string, mid: string) =>
      req<ChatMessage>(`/tasks/${taskId}/chat/sessions/${sid}/messages/${mid}`),
    send: (taskId: string, message: string, sessionId?: string) =>
      req<ChatSendResult>(`/tasks/${taskId}/chat`, { method: "POST", body: body({ message, session_id: sessionId }) }),
    status: (taskId: string, signal?: AbortSignal) => req<ChatStatus>(`/tasks/${taskId}/chat/status`, { signal }),
    stop: (taskId: string) => req<{ status: "stopping" | "idle" }>(`/tasks/${taskId}/chat/stop`, { method: "POST", body: body({}) }),
    mentions: (
      taskId: string,
      p: { kind: MentionKind; q?: string; cursor?: string | null },
      signal?: AbortSignal,
    ) => req<MentionsPage>(`/tasks/${taskId}/chat/mentions${qs(p)}`, { signal }),
    /** Side questions (`/btw`, CONTRACT5): the latest page, or the page just older than `beforeId`. Rows are ascending. */
    sideQuestions: (
      taskId: string, sid: string,
      p: { beforeId?: string; limit?: number } = {},
      signal?: AbortSignal,
    ) => req<SideQuestionsPage>(
      `/tasks/${taskId}/chat/sessions/${sid}/side-questions${qs({ before_id: p.beforeId, limit: p.limit })}`, { signal },
    ),
    /** 202 with a new `running` row; 200 with the existing row when `clientRequestId` and the question repeat. */
    askSide: (taskId: string, sid: string, question: string, clientRequestId: string) =>
      req<SideQuestion>(`/tasks/${taskId}/chat/sessions/${sid}/side-questions`, {
        method: "POST",
        body: body({ question, client_request_id: clientRequestId }),
      }),
    cancelSide: (taskId: string, sid: string, qid: string) =>
      req<{ cancelled: boolean }>(`/tasks/${taskId}/chat/sessions/${sid}/side-questions/${qid}/cancel`, { method: "POST", body: body({}) }),
    /** Stops a running answer and deletes every side question of the session. */
    clearSide: (taskId: string, sid: string) =>
      req<{ ok: boolean; deleted: number }>(`/tasks/${taskId}/chat/sessions/${sid}/side-questions`, { method: "DELETE" }),
  },
  templates: {
    list: () => req<{ templates: TaskTemplate[] }>("/templates").then((r) => r.templates),
    create: (t: NewTemplate) => req<TaskTemplate>("/templates", { method: "POST", body: body(t) }),
    update: (id: string, p: Partial<NewTemplate>) =>
      req<TaskTemplate>(`/templates/${id}`, { method: "PATCH", body: body(p) }),
    remove: (id: string) => req<{ ok: boolean }>(`/templates/${id}`, { method: "DELETE" }),
  },
  settings: {
    llm: () => req<LlmSettings>("/settings/llm"),
    saveLlm: (p: LlmSettingsPatch) => req<LlmSettings>("/settings/llm", { method: "PUT", body: body(p) }),
    testLlm: () => req<LlmTestResult>("/settings/llm/test", { method: "POST" }),
  },
  tools: {
    list: () => req<{ tools: Tool[] }>("/tools").then((r) => r.tools),
    create: (t: NewTool) => req<Tool>("/tools", { method: "POST", body: body(t) }),
    update: (id: string, p: Partial<Pick<Tool, "description" | "input_schema" | "enabled" | "config" | "read_only">>) =>
      req<Tool>(`/tools/${id}`, { method: "PATCH", body: body(p) }),
    remove: (id: string) => req<{ ok: boolean }>(`/tools/${id}`, { method: "DELETE" }),
    call: (name: string, args: Record<string, unknown>, taskId?: string) =>
      req<ToolCallResult>(`/tools/${encodeURIComponent(name)}/call`, {
        method: "POST",
        body: body({ args, task_id: taskId }),
      }),
  },
};

export const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));
/** True for the error a cancelled fetch rejects with. */
export const isAbort = (e: unknown) => e instanceof DOMException && e.name === "AbortError";
