export type TaskStatus = "created" | "running" | "paused" | "done" | "failed" | "timeout";

export interface Task {
  id: string;
  name: string;
  description: string;
  goal: string;
  status: TaskStatus;
  paused: boolean;
  pause_reason: string;
  stop_reason: string;
  timeout_seconds: number;
  run_seconds: number;
  deadline_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  goals_total: number;
  goals_met: number;
  summary_report: string;
}

export interface Goal {
  id: string;
  task_id: string;
  text: string;
  met: boolean;
  evidence: string;
  report: string;
  met_at: string | null;
  created_at: string;
}

export interface Hint {
  id: string;
  task_id: string;
  text: string;
  created_at: string;
}

export interface TaskEvent {
  id: string;
  task_id: string | null;
  kind: string;
  tool_name: string;
  input: unknown;
  output: unknown;
  run_no: number | null;
  step: number | null;
  created_at: string;
}

export type ToolKind = "builtin" | "http" | "script";

export interface Tool {
  id: string;
  name: string;
  kind: ToolKind;
  description: string;
  input_schema: Record<string, unknown>;
  config: Record<string, unknown>;
  read_only: boolean;
  enabled: boolean;
  builtin_default_description?: string;
}

export interface ToolCallResult {
  ok: boolean;
  output: unknown;
  error?: string;
}

export interface NewTask {
  name?: string;
  description?: string;
  goal: string;
  timeout_seconds?: number;
  start?: boolean;
  goals?: string[];
}

export interface NewTool {
  name: string;
  kind: "http" | "script";
  description: string;
  input_schema: Record<string, unknown>;
  config: Record<string, unknown>;
  read_only?: boolean;
  enabled?: boolean;
}

export interface Session {
  run_no: number | null;
  label: string;
  started_at: string;
  ended_at: string | null;
  steps: number;
  tool_calls: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
}
export interface SessionTotals {
  steps: number; tool_calls: number; errors: number; input_tokens: number; output_tokens: number;
}
export interface SessionsData { sessions: Session[]; totals: SessionTotals }

export type GraphNodeType = "task" | "goal" | "step" | "fact" | "finding" | "asset";
export interface GraphNode {
  id: string;
  type: GraphNodeType;
  label: string;
  status: string;
  run_no: number | null;
  step: number | null;
  data: Record<string, unknown>;
}
export interface GraphEdge {
  id: string; source: string; target: string;
  kind: "flow" | "proves" | "creates" | "plan";
}
export interface GraphData { nodes: GraphNode[]; edges: GraphEdge[]; truncated?: boolean }

export interface Finding {
  id: string; task_id: string; vulnclass: string; name: string; severity: string;
  summary: string; evidence: string; report: string; status: string;
  created_at: string; updated_at: string;
}
export interface Fact {
  id: string; task_id: string; summary: string; detail: string; status: string; created_at: string;
}
export interface Asset {
  id: string; task_id: string; type: string; value: string;
  attrs: Record<string, unknown>; tested: boolean; created_at: string;
}
export interface ReportData { markdown: string; generated_at: string }

/* ---- Review chat (CONTRACT4) ---- */
export type MentionKind = "goal" | "finding" | "fact" | "asset" | "event";

export interface ChatSession {
  id: string;
  task_id: string;
  seq: number;
  title: string;
  created_at: string;
  updated_at: string;
  messages: number;
  turns: number;
  input_tokens: number;
  output_tokens: number;
  running: boolean;
}
export interface ChatSessionsData {
  sessions: ChatSession[];
  current: string | null;
  totals: { input_tokens: number; output_tokens: number };
}

export type ChatKind = "user" | "text" | "thinking" | "tool_use" | "tool_result" | "result" | "error";
export interface ChatMention { kind: MentionKind; id: string; label: string }
export interface ChatMessage {
  id: string;
  session_id: string;
  turn: number;
  step: number | null;
  kind: ChatKind;
  tool_name: string;
  tool_use_id: string;
  is_error: boolean;
  summary: string;
  detail: string;
  detail_truncated: boolean;
  metadata: { llm_text?: string; mentions?: ChatMention[] } | null;
  input_tokens: number;
  output_tokens: number;
  created_at: string;
}
export interface ChatMessagesPage { messages: ChatMessage[]; has_more: boolean; last_id: string }
export interface ChatStatus {
  available: boolean;
  reason: string | null;
  running: boolean;
  session_id: string | null;
  started_at: string | null;
  model: { format: string; name: string } | null;
}
export interface ChatSendResult { status: string; session_id: string; message_id: string }
export interface MentionItem { kind: MentionKind; id: string; label: string; description: string }
export interface MentionsPage { items: MentionItem[]; next_cursor: string | null }

/* ---- Side questions, `/btw` (CONTRACT5) ---- */
export type SideStatus = "running" | "completed" | "failed" | "cancelled" | "interrupted";
export interface SideQuestion {
  id: string;
  session_id: string;
  task_id: string;
  client_request_id: string;
  question: string;
  answer: string;
  status: SideStatus;
  error: string;
  /** The model that answered. */
  model: string;
  /** When the context snapshot of the main conversation was taken. */
  context_at: string;
  input_tokens: number;
  output_tokens: number;
  created_at: string;
  finished_at: string | null;
}
export interface SideQuestionsPage { items: SideQuestion[]; has_more: boolean; running: boolean }

export type LlmFormat = "anthropic" | "openai";
export type LlmSource = "settings" | "env" | "default";

/** GET /api/settings/llm. Never contains the API key itself. */
export interface LlmSettings {
  format: LlmFormat;
  base_url: string;
  model: string;
  api_key_set: boolean;
  sources: Record<"format" | "base_url" | "model" | "api_key", LlmSource>;
  saved: Record<"format" | "base_url" | "model" | "api_key", boolean>;
}

/** PUT body: omitted = unchanged, "" = remove the saved value (fall back to env). */
export type LlmSettingsPatch = Partial<{ format: LlmFormat | ""; base_url: string; model: string; api_key: string }>;

export interface LlmTestResult {
  ok: boolean;
  error?: string;
  tool_calling?: boolean;
  model?: string;
  usage?: { input_tokens: number; output_tokens: number };
}

export interface TaskTemplate {
  id: string;
  name: string;
  description: string;
  goal: string;
  goals: string[];
  timeout_seconds: number;
  created_at: string;
  updated_at: string;
}

export type NewTemplate = Omit<TaskTemplate, "id" | "created_at" | "updated_at">;
