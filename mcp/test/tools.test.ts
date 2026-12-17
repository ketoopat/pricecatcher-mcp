import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { UserError, areaNote, resolveArea, resolveShopType, searchItems, suggestQuery } from "../src/tools";
import { buildSql } from "../src/sql";
import type { Index } from "../src/data";
import { INDEX } from "./fixture";

const codes = (q: string, idx: Index = INDEX) => searchItems(idx.items, q).map(i => i.code);

describe("search_items", () => {
  it("puts the exact grade first, in BM and English", () => {
    expect(codes("telur gred A")[0]).toBe(1109);
    expect(codes("eggs grade A")[0]).toBe(1109);
    expect(codes("telur gred B")[0]).toBe(1110);
  });
  it("doesn't match a one-letter word to the start of a longer one", () => {
    expect(codes("telur gred A")).not.toContain(1110); // 'a' must not match 'ayam'
  });
  it("still matches the start of a longer word", () => {
    expect(codes("tel")).toContain(1109);
    expect(codes("ayam")).toContain(1);
  });
  it("suggests a spelling for a typo", () => {
    expect(codes("chiken")).toEqual([]);
    expect(suggestQuery(INDEX.items, "chiken")).toBe("chicken");
    expect(suggestQuery(INDEX.items, "garlik")).toBe("garlic");
    expect(suggestQuery(INDEX.items, "chicken")).toBeUndefined(); // nothing to correct
    expect(suggestQuery(INDEX.items, "zzzzzz")).toBeUndefined();  // too far from anything
  });
});

describe("areas", () => {
  it("knows everyday state names", () => {
    expect(resolveArea(INDEX, "KL")).toEqual({ level: "state", state: "W.P. Kuala Lumpur" });
    expect(resolveArea(INDEX, "Penang")).toEqual({ level: "state", state: "Pulau Pinang" });
    expect(resolveArea(INDEX, "Wilayah Persekutuan Kuala Lumpur").state).toBe("W.P. Kuala Lumpur");
    expect(resolveArea(INDEX, "N. Sembilan").state).toBe("Negeri Sembilan");
    expect(resolveArea(INDEX, "kuala lumpur").state).toBe("W.P. Kuala Lumpur");
    expect(() => resolveArea(INDEX, "Atlantis")).toThrow(UserError);
  });
  it("knows PJ", () => {
    expect(resolveArea(INDEX, "Selangor", "PJ")).toEqual({ level: "district", state: "Selangor", district: "Petaling Jaya" });
  });
  it("warns that Petaling and Petaling Jaya are separate districts", () => {
    expect(areaNote(INDEX, resolveArea(INDEX, "Selangor", "Petaling"))).toContain("Petaling Jaya as a separate district");
    expect(areaNote(INDEX, resolveArea(INDEX, "Selangor", "Petaling Jaya"))).toContain("Petaling as a separate district");
    expect(areaNote(INDEX, resolveArea(INDEX, "Selangor", "Klang"))).toBeUndefined();
    expect(areaNote(INDEX, resolveArea(INDEX, "Selangor"))).toBeUndefined();
  });
});

describe("shop types", () => {
  it("takes whole names and single clear words", () => {
    expect(resolveShopType(INDEX, "wet market")).toBe("Pasar Basah");
    expect(resolveShopType(INDEX, "Supermarket")).toBe("Pasar Raya / Supermarket");
    expect(resolveShopType(INDEX, "runcit")).toBe("Kedai Runcit");
    expect(resolveShopType(INDEX, "mini")).toBe("Pasar Mini");
  });
  it("asks when a word could be more than one type", () => {
    expect(() => resolveShopType(INDEX, "pasar")).toThrow(/could be/);
    expect(() => resolveShopType(INDEX, "market")).toThrow(/could be/);
    expect(() => resolveShopType(INDEX, "kiosk")).toThrow(/Unknown shop type/);
  });
});

describe("verify_sql", () => {
  it("reads only the months the trend windows touch", () => {
    const sql = buildSql("trend", { title: "t", asOf: "2026-12-16", sourceFiles: "https://s.test/", items: [1], area: { level: "national" },
      windows: [{ name: "now", lo: "2026-11-19", hi: "2026-12-16" }, { name: "prev_28d", lo: "2026-10-22", hi: "2026-11-18" },
        { name: "year_ago", lo: "2025-11-19", hi: "2025-12-16" }] });
    const files = [...sql.matchAll(/pricecatcher_(\d{4}-\d{2})\.parquet/g)].map(m => m[1]);
    expect(files).toEqual(["2025-11", "2025-12", "2026-10", "2026-11", "2026-12"]);
  });
  it("keeps a title on its comment line", () => {
    const sql = buildSql("price", { title: "a DROP TABLE x;\nb", asOf: "2026-12-16", sourceFiles: "https://s.test/", items: [1],
      area: { level: "national" }, windows: [{ name: "now", lo: "2026-11-19", hi: "2026-12-16" }] });
    expect(sql.split("\n")[0]).toBe("-- a DROP TABLE x; b");
  });
});

// The same search checks on the real published index, when it's on this PC (not in CI).
const REAL = new URL("../../data/site/mcp/index.json", import.meta.url);
describe.skipIf(!existsSync(REAL))("search on the real published index", () => {
  const idx = existsSync(REAL) ? JSON.parse(readFileSync(REAL, "utf8")) as Index : INDEX;
  it("grade A eggs first", () => {
    expect(codes("telur gred A", idx)[0]).toBe(1109);
    expect(codes("eggs grade A", idx)[0]).toBe(1109);
  });
  it("chicken is item 1, typo or not", () => {
    expect(codes("ayam", idx)).toContain(1);
    expect(codes(suggestQuery(idx.items, "chiken") ?? "", idx)).toContain(1);
  });
});
