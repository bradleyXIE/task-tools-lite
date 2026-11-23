import { ChatIcon } from "./icons";

export const QUICK_PROMPTS = [
  "Summarize what happened",
  "Why did it fail or stall?",
  "List the findings with their evidence",
  "What should we change for the next run?",
] as const;

/** Empty transcript: what the chat is for, and four one-click starting questions. */
export function ChatEmpty({ disabled, onPrompt }: { disabled: boolean; onPrompt: (prompt: string) => void }) {
  return (
    <div className="mx-auto flex w-full max-w-md flex-col items-center gap-4 py-6 text-center">
      <span className="grid size-10 place-items-center rounded-full bg-accent/10 text-accent">
        <ChatIcon className="size-5" />
      </span>
      <div>
        <h3 className="text-sm font-semibold">Review this task with the agent</h3>
        <p className="mt-1 text-sm text-muted">
          Ask what happened, why it failed, or which evidence supports a finding. Type @ to reference a goal, finding, fact, asset or tool call.
        </p>
      </div>
      <ul aria-label="Quick prompts" className="grid w-full gap-2 sm:grid-cols-2">
        {QUICK_PROMPTS.map((p) => (
          <li key={p}>
            <button
              type="button"
              disabled={disabled}
              onClick={() => onPrompt(p)}
              className="h-full w-full rounded-lg border border-line bg-surface px-3 py-2 text-left text-sm transition hover:bg-line/40 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {p}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
