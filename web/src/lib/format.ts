export function duration(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h}h ${m}m` : m ? `${m}m ${r}s` : `${r}s`;
}

export function time(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "—";
}

export function pretty(v: unknown): string {
  if (v === null || v === undefined || v === "") return "";
  return typeof v === "string" ? v : JSON.stringify(v, null, 2);
}

/** Compact token count: 840, 2.8k, 61k, 1.2M. */
export const fmtTokens = (n: number) =>
  n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 10_000 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);

const p2 = (n: number) => String(n).padStart(2, "0");

/** `MM/DD HH:mm` in local time (chat session rows). */
export function shortTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${p2(d.getMonth() + 1)}/${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
}

/** `HH:mm` for today, `MM/DD HH:mm` for any other day (chat message timestamps). */
export function clock(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return sameDay ? `${p2(d.getHours())}:${p2(d.getMinutes())}` : shortTime(iso);
}
