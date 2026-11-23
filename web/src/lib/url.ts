/**
 * Change the query string of the current page without a server round trip. Next.js (14.1+) wires the native
 * `history.replaceState` into its router, so `useSearchParams()` updates at once. Client-side only.
 */
export function replaceQuery(mutate: (params: URLSearchParams) => void): void {
  const url = new URL(window.location.href);
  mutate(url.searchParams);
  // `:` is legal in a query string; keep deep links readable (`session=chat:12`).
  window.history.replaceState(null, "", `${url.pathname}${url.search.replace(/%3A/gi, ":")}${url.hash}`);
}
