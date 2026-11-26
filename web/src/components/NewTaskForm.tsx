"use client";
import { useEffect, useState } from "react";
import { api, errMsg } from "@/lib/api";
import type { Task, TaskTemplate } from "@/lib/types";
import { TemplateFields, draftToTemplate, emptyTemplate, templateToDraft, type TemplateDraft } from "./TemplateFields";
import { Button, ErrorNote, Field, inputCls } from "./ui";

export function NewTaskForm({ onCreated }: { onCreated: (t: Task) => void }) {
  const [name, setName] = useState("");
  const [draft, setDraft] = useState<TemplateDraft>(emptyTemplate());
  const [templates, setTemplates] = useState<TaskTemplate[]>([]);
  const [templateId, setTemplateId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadTemplates = () => api.templates.list().then(setTemplates).catch((e) => setError(errMsg(e)));
  useEffect(() => { loadTemplates(); }, []);

  function pick(id: string) {
    setTemplateId(id);
    setNotice("");
    const t = templates.find((x) => x.id === id);
    if (!t) return;
    const dirty = draft.goal.trim() || draft.description.trim() || draft.goalsText.trim();
    if (dirty && !confirm(`Replace the form with template "${t.name}"?`)) { setTemplateId(""); return; }
    setDraft(templateToDraft(t));
    if (!name.trim()) setName(t.name);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setNotice("");
    try {
      const d = draftToTemplate(draft);
      const t = await api.tasks.create({
        goal: d.goal, name: name.trim() || undefined, description: d.description || undefined,
        goals: d.goals, timeout_seconds: d.timeout_seconds, start: true,
      });
      setName(""); setDraft(emptyTemplate()); setTemplateId("");
      onCreated(t);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  async function saveAsTemplate() {
    const current = templates.find((x) => x.id === templateId);
    const tplName = prompt("Template name", current?.name || name.trim() || "")?.trim();
    if (!tplName) return;
    setError(""); setNotice("");
    try {
      const existing = templates.find((x) => x.name.toLowerCase() === tplName.toLowerCase());
      const body = { ...draftToTemplate(draft), name: tplName };
      if (existing) {
        if (!confirm(`Overwrite template "${existing.name}"?`)) return;
        await api.templates.update(existing.id, body);
        setTemplateId(existing.id);
      } else {
        setTemplateId((await api.templates.create(body)).id);
      }
      await loadTemplates();
      setNotice(`Saved template "${tplName}".`);
    } catch (e) {
      setError(errMsg(e));
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Template">
          <select value={templateId} onChange={(e) => pick(e.target.value)} className={inputCls}>
            <option value="">{templates.length ? "Start from scratch" : "No templates yet"}</option>
            {templates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </Field>
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} className={inputCls} placeholder="Optional" /></Field>
      </div>
      <TemplateFields draft={draft} onChange={setDraft} />
      <ErrorNote message={error} />
      {notice && <p className="text-xs text-muted">{notice}</p>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={busy || !draft.goal.trim()}>{busy ? "Creating…" : "Create and start"}</Button>
        <Button onClick={saveAsTemplate} disabled={!draft.goal.trim()}>Save as template</Button>
      </div>
    </form>
  );
}
