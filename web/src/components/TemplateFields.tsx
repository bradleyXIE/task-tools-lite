"use client";
import type { NewTemplate, TaskTemplate } from "@/lib/types";
import { Field, inputCls } from "./ui";

/** Editable task content shared by the New task form and the template editor. */
export interface TemplateDraft {
  description: string;
  goal: string;
  goalsText: string; // one goal per line
  timeout: string; // seconds, "" or "0" = none
}

export const emptyTemplate = (): TemplateDraft => ({ description: "", goal: "", goalsText: "", timeout: "" });

/**
 * Turn the Goals textarea into a list: one goal per line. Pasted Markdown lists also work, so
 * "- foo", "* foo", "1. foo" and "1) foo" all become "foo"; blank lines are dropped.
 */
export function parseGoals(text: string): string[] {
  return text
    .split("\n")
    .map((l) => l.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "").trim())
    .filter(Boolean);
}

export function templateToDraft(t: Pick<TaskTemplate, "description" | "goal" | "goals" | "timeout_seconds">): TemplateDraft {
  return { description: t.description, goal: t.goal, goalsText: t.goals.join("\n"), timeout: t.timeout_seconds ? String(t.timeout_seconds) : "" };
}

export function draftToTemplate(d: TemplateDraft): Omit<NewTemplate, "name"> {
  const n = Number.parseInt(d.timeout, 10);
  return { description: d.description.trim(), goal: d.goal.trim(), goals: parseGoals(d.goalsText), timeout_seconds: Number.isFinite(n) && n > 0 ? n : 0 };
}

export function TemplateFields({ draft, onChange }: { draft: TemplateDraft; onChange: (d: TemplateDraft) => void }) {
  const set = (k: keyof TemplateDraft) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    onChange({ ...draft, [k]: e.target.value });
  const goalCount = parseGoals(draft.goalsText).length;
  return (
    <div className="space-y-3">
      <Field label="Goal *">
        <textarea required rows={2} value={draft.goal} onChange={set("goal")} className={inputCls}
          placeholder="What should the agent accomplish?" />
      </Field>
      <Field label="Description" hint="Context for the agent: target, scope, rules, credentials to use, what to avoid. Markdown is fine.">
        <textarea rows={10} value={draft.description} onChange={set("description")}
          className={`${inputCls} min-h-40 resize-y font-mono text-[13px] leading-relaxed`}
          placeholder={"Target: …\nScope: …\nRules: …"} />
      </Field>
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_9rem]">
        <Field label={`Goals${goalCount ? ` (${goalCount})` : ""}`} hint="One per line. The task finishes when every goal is proven.">
          <textarea rows={4} value={draft.goalsText} onChange={set("goalsText")} className={`${inputCls} resize-y`}
            placeholder={"Find an SQL injection\nLog in as admin"} />
        </Field>
        <Field label="Timeout (seconds)" hint="0 = none">
          <input type="number" min={0} inputMode="numeric" value={draft.timeout} onChange={set("timeout")} className={inputCls} placeholder="0" />
        </Field>
      </div>
    </div>
  );
}
