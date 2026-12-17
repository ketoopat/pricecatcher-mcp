// The whole server, through its fetch handler, with the data files served by a fake fetch.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index";
import { SESSION_MAX_AGE_S, checkSessionId, newSessionId } from "../src/limits";
import { BASE, fakeFetch } from "./fixture";

const env = { DATA_BASE: BASE, SOURCE_FILES: "https://s.test/" };
const HEADERS = { "content-type": "application/json", accept: "application/json, text/event-stream" };

const post = (body: unknown, e: object = env) =>
  worker.fetch(new Request("https://mcp.test/mcp", { method: "POST", headers: HEADERS, body: JSON.stringify(body) }), e as never);

async function call(name: string, args: object) {
  const res = await post({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } });
  const msg = await res.json() as { result: { content: { text: string }[]; isError?: boolean } };
  const text = msg.result.content[0].text;
  return msg.result.isError ? { error: text } : JSON.parse(text);
}

beforeEach(() => { vi.stubGlobal("fetch", fakeFetch); vi.spyOn(console, "error").mockImplementation(() => {}); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("requests", () => {
  it("refuses a batch, so one request can't run many tool calls", async () => {
    const one = { jsonrpc: "2.0", method: "tools/list" };
    const res = await post([{ ...one, id: 1 }, { ...one, id: 2 }]);
    expect(res.status).toBe(400);
    expect((await res.json() as { error: { message: string } }).error.message).toMatch(/Batches/);
  });
  it("answers a single message, and hands out a session ID on initialize", async () => {
    const res = await post({ jsonrpc: "2.0", id: 1, method: "initialize",
      params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "1" } } },
      { ...env, SESSION_KEY: "k".repeat(64) });
    expect(res.status).toBe(200);
    expect(await checkSessionId("k".repeat(64), res.headers.get("mcp-session-id"))).toBeTruthy();
  });
});

describe("session IDs", () => {
  const key = "secret-key";
  it("accepts a fresh one and refuses an old, future, forged or changed one", async () => {
    const now = Date.parse("2026-12-17T00:00:00Z");
    const id = await newSessionId(key, now);
    expect(await checkSessionId(key, id, now + 3600_000)).toBe(id);
    expect(await checkSessionId(key, id, now + (SESSION_MAX_AGE_S + 1) * 1000)).toBeUndefined();
    expect(await checkSessionId(key, id, now - 3600_000)).toBeUndefined();
    expect(await checkSessionId("other-key", id, now)).toBeUndefined();
    const [rand, , sig] = id.split(".");
    const later = Math.floor(now / 1000 + 10 * 86400).toString(36); // try to move the time forward
    expect(await checkSessionId(key, `${rand}.${later}.${sig}`, now)).toBeUndefined();
  });
});

describe("basket_cost", () => {
  it("counts a repeated item once and says so", async () => {
    const r = await call("basket_cost", { item_codes: [1, 1], state: "Selangor" });
    expect(r.total).toBe(8.88);
    expect(r.repeated_codes_counted_once).toEqual([1]);
    expect(r.note).toMatch(/Listed more than once: item 1/);
  });
  it("lists an unknown code under missing instead of failing the whole list", async () => {
    const r = await call("basket_cost", { item_codes: [1, 99999], state: "Selangor" });
    expect(r.error).toBeUndefined();
    expect(r.total).toBeNull();
    expect(r.missing).toEqual(["unknown item code 99999"]);
    expect(r.items.map((i: { item_code: number }) => i.item_code)).toEqual([1, 99999]);
    expect(r.verify_sql).toMatch(/item_code IN \(1\)/);
  });
  it("still fails when no code is known", async () => {
    expect((await call("basket_cost", { item_codes: [99999] })).error).toMatch(/None of these item codes/);
  });
  it("names missing items with size and code, and offers the state total", async () => {
    const r = await call("basket_cost", { item_codes: [1, 1564], state: "Selangor", district: "Petaling" });
    expect(r.total).toBeNull();
    expect(r.missing).toEqual(["Garlic (imported, China), 1kg (code 1564)"]);
    expect(r.state_total.total).toBe(16.88);
    expect(r.area_note).toMatch(/Petaling Jaya/);
  });
});

describe("other tools", () => {
  it("search suggests a spelling", async () => {
    const r = await call("search_items", { query: "chiken" });
    expect(r.did_you_mean).toBe("chicken");
    expect(r.results[0].item_code).toBe(1);
  });
  it("price_summary takes 'KL'-style names and warns about Petaling", async () => {
    const r = await call("price_summary", { item_code: 1, state: "selangor", district: "Petaling" });
    expect(r.middle_price).toBe(8.9);
    expect(r.area_note).toMatch(/Petaling Jaya as a separate district/);
  });
  it("a broken data file gives the general message and is logged", async () => {
    vi.stubGlobal("fetch", async () => new Response("oops", { status: 500 }));
    const r = await call("price_summary", { item_code: 1110 }); // index.json is cached by now; this file is not
    expect(r.error).toMatch(/Something went wrong/);
    expect(console.error).toHaveBeenCalled();
  });
});
