// Unit tests of the pure side-question helpers. Run from `web/`:  node --test src/components/chat/sideLogic.test.ts
// (Node strips the types itself; the `.ts` import below is why the next line needs the ignore for `tsc`.)
import assert from "node:assert/strict";
import test from "node:test";
// @ts-ignore TS5097: an explicit extension is needed so that Node can load the module without a build step
import * as L from "./sideLogic.ts";

type Q = {
  id: string; session_id: string; task_id: string; client_request_id: string; question: string; answer: string;
  status: "running" | "completed" | "failed" | "cancelled" | "interrupted"; error: string; model: string; context_at: string;
  input_tokens: number; output_tokens: number; created_at: string; finished_at: string | null;
};

const q = (id: number, over: Partial<Q> = {}): Q => ({
  id: String(id), session_id: "1", task_id: "1", client_request_id: `r${id}`, question: `Question ${id}`, answer: "", status: "completed",
  error: "", model: "m", context_at: "2026-01-02T03:04:00Z", input_tokens: 0, output_tokens: 0, created_at: "2026-01-02T03:04:00Z",
  finished_at: "2026-01-02T03:04:05Z", ...over,
});

test("parseSideCommand recognises /btw only as a whole word at the start", () => {
  assert.equal(L.parseSideCommand("/btw"), "");
  assert.equal(L.parseSideCommand("/btw "), "");
  assert.equal(L.parseSideCommand("/btw   what now?  "), "what now?");
  assert.equal(L.parseSideCommand("/btw\nsecond line"), "second line");
  assert.equal(L.parseSideCommand("  /btw x"), "x");
  assert.equal(L.parseSideCommand("/btw @[goal#1 Find it] why?"), "@[goal#1 Find it] why?");
  for (const not of ["", "hello", "/btwx", "/btw2", "hello /btw", "/BTW x", "btw x", "/ btw x"]) {
    assert.equal(L.parseSideCommand(not), null, JSON.stringify(not));
  }
});

test("newRequestId is a valid, unique id with and without crypto.randomUUID", () => {
  const ok = /^[A-Za-z0-9._:-]{1,128}$/;
  const a = L.newRequestId();
  assert.match(a, ok);
  assert.notEqual(a, L.newRequestId());
  const saved = Object.getOwnPropertyDescriptor(globalThis, "crypto");
  try {
    // Plain-http pages have no randomUUID; a very old browser has no crypto at all.
    Object.defineProperty(globalThis, "crypto", { value: { getRandomValues: (b: Uint8Array) => b.fill(171) }, configurable: true });
    assert.match(L.newRequestId(), ok);
    Object.defineProperty(globalThis, "crypto", { value: undefined, configurable: true });
    const b = L.newRequestId();
    assert.match(b, ok);
    assert.notEqual(b, L.newRequestId());
  } finally {
    if (saved) Object.defineProperty(globalThis, "crypto", saved);
  }
});

test("upsert keeps the list ascending by numeric id", () => {
  const list = [q(2), q(9)];
  assert.deepEqual(L.upsert(list, q(10)).map((x: Q) => x.id), ["2", "9", "10"]);
  assert.deepEqual(L.upsert(list, q(5)).map((x: Q) => x.id), ["2", "5", "9"]);
  const replaced = L.upsert(list, q(9, { answer: "new" }));
  assert.equal(replaced.length, 2);
  assert.equal(replaced[1].answer, "new");
  assert.equal(list[1].answer, "", "the input is not mutated");
});

test("mergeLatest reuses unchanged rows, applies changes and drops rows deleted elsewhere", () => {
  const prev = [q(1), q(2), q(3, { status: "running" })];
  const same = L.mergeLatest(prev, prev.map((x: Q) => ({ ...x })), false);
  assert.equal(same, prev, "nothing changed: the very same array");

  const done = L.mergeLatest(prev, [q(1), q(2), q(3, { answer: "A", finished_at: "2026-01-02T03:05:00Z" })], false);
  assert.equal(done[0], prev[0]);
  assert.equal(done[1], prev[1]);
  assert.equal(done[2].status, "completed");

  // older pages the user loaded stay when the latest page does not reach back to them
  const older = L.mergeLatest([q(1), q(2), q(3)], [q(3), q(4)], true);
  assert.deepEqual(older.map((x: Q) => x.id), ["1", "2", "3", "4"]);

  // a row inside the page range that the server no longer returns is gone
  assert.deepEqual(L.mergeLatest([q(2), q(3), q(4)], [q(2), q(4)], false).map((x: Q) => x.id), ["2", "4"]);

  // history cleared in another tab
  assert.deepEqual(L.mergeLatest(prev, [], false), []);
  assert.equal(L.mergeLatest(prev, [], true), prev, "older rows exist but the page came back empty: keep what we have");
  const empty: Q[] = [];
  assert.equal(L.mergeLatest(empty, [], false), empty);
});

test("settledBetween reports only rows that were seen running", () => {
  const prev = [q(1, { status: "running" }), q(2, { status: "running" }), q(3)];
  const next = [q(1, { status: "failed", error: "boom" }), q(2, { status: "running" }), q(3), q(4, { status: "failed" })];
  assert.deepEqual(L.settledBetween(prev, next).map((x: Q) => x.id), ["1"]);
  assert.deepEqual(L.settledBetween([], next), [], "history that was merely loaded is not a settle");
});

test("status helpers", () => {
  for (const s of ["failed", "cancelled", "interrupted"] as const) assert.equal(L.isRetryable(s), true, s);
  for (const s of ["running", "completed"] as const) assert.equal(L.isRetryable(s), false, s);
  assert.deepEqual(Object.values(L.STATUS_META).map((m: { label: string }) => m.label), ["Answering", "Completed", "Failed", "Stopped", "Interrupted"]);
  assert.match(L.announcement(q(1, { answer: "**Yes**, see `run 2`." })), /^Side answer: Yes, see run 2\.$/);
  assert.match(L.announcement(q(1, { status: "failed", error: "Timed out after 120 s" })), /failed: Timed out/);
  assert.equal(L.announcement(q(1, { status: "running" })), "");
});

test("normalize turns null text fields into empty strings and keeps a good row as it is", () => {
  const good = q(1);
  assert.equal(L.normalize(good), good);
  const bad = L.normalize({ ...q(2), answer: null, error: null, model: null } as unknown as Q);
  assert.equal(bad.answer, "");
  assert.equal(bad.error, "");
  assert.equal(bad.model, "");
  assert.equal(bad.question, "Question 2");
});

test("hhmm and sideDraftKey", () => {
  assert.equal(L.hhmm(new Date(2026, 0, 2, 3, 4).toISOString()), "03:04");
  assert.equal(L.hhmm("nonsense"), "");
  assert.equal(L.sideDraftKey("12"), "side:12");
  assert.equal(L.MAX_SIDE_CHARS, 4000);
});
