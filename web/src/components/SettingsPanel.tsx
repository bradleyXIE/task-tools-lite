"use client";
import { useEffect, useState } from "react";
import { api, errMsg } from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import type { LlmFormat, LlmSettings, LlmSettingsPatch, LlmSource, LlmTestResult, TaskTemplate } from "@/lib/types";
import { Button, Card, Empty, ErrorNote, Field, Loading, inputCls } from "./ui";
import { TemplateFields, emptyTemplate, type TemplateDraft, draftToTemplate, templateToDraft } from "./TemplateFields";

export function SettingsPanel() {
  return (
    <div className="mx-auto w-full max-w-7xl space-y-6 px-4 py-6 lg:px-6">
      <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
        <LlmCard />
        <TemplatesCard />
      </div>
    </div>
  );
}

const SOURCE_LABEL: Record<LlmSource, string> = { settings: "saved here", env: "from .env", default: "default" };

function Source({ s }: { s: LlmSource }) {
  const tone = s === "settings" ? "bg-accent/15 text-accent" : "bg-line/60 text-muted";
  return <span className={`ml-2 shrink-0 whitespace-nowrap rounded px-1.5 py-px text-[10px] font-medium ${tone}`}>{SOURCE_LABEL[s]}</span>;
}

function LlmCard() {
  const [cfg, setCfg] = useState<LlmSettings | null>(null);
  const [format, setFormat] = useState<LlmFormat>("anthropic");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [test, setTest] = useState<LlmTestResult | null>(null);

  function apply(c: LlmSettings) {
    setCfg(c); setFormat(c.format); setBaseUrl(c.base_url); setModel(c.model); setApiKey("");
  }
  useEffect(() => { api.settings.llm().then(apply).catch((e) => setError(errMsg(e))); }, []);

  async function run(fn: () => Promise<LlmSettings>, done: string) {
    setBusy(true); setError(""); setNotice(""); setTest(null);
    try { apply(await fn()); setNotice(done); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  function save(e: React.FormEvent) {
    e.preventDefault();
    if (!cfg) return;
    // Only send what changed, so values that come from .env are not copied into the database.
    const p: LlmSettingsPatch = {};
    if (format !== cfg.format) p.format = format;
    if (baseUrl.trim() !== cfg.base_url) p.base_url = baseUrl.trim();
    if (model.trim() !== cfg.model) p.model = model.trim();
    if (apiKey.trim()) p.api_key = apiKey.trim();
    if (!Object.keys(p).length) { setNotice("Nothing changed."); return; }
    run(() => api.settings.saveLlm(p), "Saved. The next LLM call uses these settings.");
  }

  async function runTest() {
    setBusy(true); setError(""); setNotice(""); setTest(null);
    try { setTest(await api.settings.testLlm()); } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  const anySaved = cfg && Object.values(cfg.saved).some(Boolean);

  return (
    <Card className="h-fit space-y-4">
      <div>
        <h2 className="font-semibold">LLM</h2>
        <p className="text-xs text-muted">Used by the task runner and the review chat. Values saved here override <code>.env</code>.</p>
      </div>
      {!cfg ? (error ? <ErrorNote message={error} /> : <Loading />) : (
        <form onSubmit={save} className="space-y-3">
          <Field label="Format">
            <span className="sr-only">Source: {SOURCE_LABEL[cfg.sources.format]}</span>
            <div className="flex items-center">
              <select value={format} onChange={(e) => setFormat(e.target.value as LlmFormat)} className={inputCls}>
                <option value="anthropic">Anthropic (Messages API)</option>
                <option value="openai">OpenAI-compatible (Chat Completions)</option>
              </select>
              <Source s={cfg.sources.format} />
            </div>
          </Field>
          <Field label="Base URL" hint={format === "openai" ? "e.g. https://api.openai.com/v1, a DeepSeek / Qwen / Ollama endpoint" : "e.g. https://api.anthropic.com"}>
            <div className="flex items-center">
              <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} className={`${inputCls} font-mono text-xs`} spellCheck={false} />
              <Source s={cfg.sources.base_url} />
            </div>
          </Field>
          <Field label="Model">
            <div className="flex items-center">
              <input value={model} onChange={(e) => setModel(e.target.value)} className={`${inputCls} font-mono text-xs`} spellCheck={false} />
              <Source s={cfg.sources.model} />
            </div>
          </Field>
          <Field label="API key" hint={cfg.api_key_set ? "A key is set. Leave blank to keep it." : "No key set: tasks will not run."}>
            <div className="flex items-center">
              <input type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)}
                placeholder={cfg.api_key_set ? "•••••••• (unchanged)" : "Paste a key"} className={`${inputCls} font-mono text-xs`} />
              <Source s={cfg.sources.api_key} />
            </div>
          </Field>
          <ErrorNote message={error} />
          {notice && <p className="text-xs text-muted">{notice}</p>}
          {test && (
            <p role="status" className={`rounded-md px-3 py-2 text-xs ${test.ok ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" : "bg-red-500/10 text-red-700 dark:text-red-300"}`}>
              {test.ok
                ? `Connected to ${test.model}. ${test.tool_calling ? "Tool calling works." : "Reachable, but the model did not call the test tool."}`
                : test.error}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="primary" disabled={busy}>Save</Button>
            <Button onClick={runTest} disabled={busy || !cfg.api_key_set}>Test connection</Button>
            {anySaved && (
              <Button variant="danger" disabled={busy} className="ml-auto"
                onClick={() => confirm("Remove all values saved here and use .env again?") &&
                  run(() => api.settings.saveLlm({ format: "", base_url: "", model: "", api_key: "" }), "Reset to .env values.")}>
                Reset to .env
              </Button>
            )}
          </div>
          <p className="text-[11px] text-muted">The key is stored in the local database and is never sent back to the browser.</p>
        </form>
      )}
    </Card>
  );
}

function TemplatesCard() {
  const { data, error, loading, reload } = usePoll(api.templates.list);
  const [editing, setEditing] = useState<TaskTemplate | "new" | null>(null);
  const [actionError, setActionError] = useState("");

  return (
    <Card className="min-w-0 space-y-4">
      <div className="flex items-start gap-3">
        <div className="mr-auto">
          <h2 className="font-semibold">Task templates</h2>
          <p className="text-xs text-muted">Pick one in the New task form to prefill it.</p>
        </div>
        {editing === null && <Button onClick={() => setEditing("new")}>New template</Button>}
      </div>
      <ErrorNote message={actionError || error} />
      {editing !== null && (
        <TemplateEditor key={editing === "new" ? "new" : editing.id} initial={editing === "new" ? null : editing}
          onDone={() => { setEditing(null); reload(); }} onCancel={() => setEditing(null)} />
      )}
      {loading && !data ? <Loading /> : !data?.length ? (
        editing === null && <Empty>No templates yet. Save one from the New task form, or create one here.</Empty>
      ) : (
        <ul className="divide-y divide-line rounded-md border border-line">
          {data.map((t) => (
            <li key={t.id} className="flex items-start gap-3 p-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium">{t.name}</p>
                <p className="truncate text-xs text-muted">{t.goal}</p>
                <p className="text-[11px] text-muted">{t.goals.length} goal{t.goals.length === 1 ? "" : "s"}{t.timeout_seconds ? ` · timeout ${t.timeout_seconds}s` : ""}</p>
              </div>
              <Button onClick={() => setEditing(t)}>Edit</Button>
              <Button variant="danger" onClick={async () => {
                if (!confirm(`Delete template "${t.name}"?`)) return;
                setActionError("");
                try { await api.templates.remove(t.id); reload(); } catch (e) { setActionError(errMsg(e)); }
              }}>Delete</Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function TemplateEditor({ initial, onDone, onCancel }: { initial: TaskTemplate | null; onDone: () => void; onCancel: () => void }) {
  const [draft, setDraft] = useState<TemplateDraft>(initial ? templateToDraft(initial) : emptyTemplate());
  const [name, setName] = useState(initial?.name ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const t = { ...draftToTemplate(draft), name: name.trim() };
      if (initial) await api.templates.update(initial.id, t); else await api.templates.create(t);
      onDone();
    } catch (e) { setError(errMsg(e)); } finally { setBusy(false); }
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-md border border-line bg-bg/40 p-3">
      <Field label="Template name *"><input required value={name} onChange={(e) => setName(e.target.value)} className={inputCls} /></Field>
      <TemplateFields draft={draft} onChange={setDraft} />
      <ErrorNote message={error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" disabled={busy || !name.trim() || !draft.goal.trim()}>{initial ? "Save template" : "Create template"}</Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}
