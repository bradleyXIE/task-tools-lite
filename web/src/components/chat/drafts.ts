/**
 * Unsent composer drafts, one per chat session, kept outside the React tree of the Sessions tab so that a draft
 * survives tab switches and so "Ask in chat" can fill a composer that is not mounted yet. A tiny external store:
 * read it with `useSyncExternalStore(drafts.subscribe, () => drafts.getText(id))`.
 */
export class ChatDrafts {
  private text = new Map<string, string>();
  private focus = new Set<string>();
  private listeners = new Set<() => void>();

  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    return () => { this.listeners.delete(fn); };
  };

  private emit() {
    this.listeners.forEach((fn) => fn());
  }

  getText = (sid: string): string => this.text.get(sid) ?? "";

  setText(sid: string, value: string) {
    if (value === this.getText(sid)) return;
    if (value) this.text.set(sid, value); else this.text.delete(sid);
    this.emit();
  }

  /** Append a snippet, separated from the existing text by one space unless it already ends in whitespace. */
  append(sid: string, snippet: string) {
    const cur = this.getText(sid);
    this.setText(sid, `${cur}${!cur || /\s$/.test(cur) ? "" : " "}${snippet}`);
  }

  /** Ask the composer of this session to take focus (consumed with `clearFocus`). */
  requestFocus(sid: string) {
    this.focus.add(sid);
    this.emit();
  }
  wantsFocus = (sid: string): boolean => this.focus.has(sid);
  clearFocus(sid: string) {
    if (this.focus.delete(sid)) this.emit();
  }

  /** Forget a session (deleted). */
  drop(sid: string) {
    const had = this.text.delete(sid);
    this.focus.delete(sid);
    if (had) this.emit();
  }
}
