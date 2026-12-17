// A small made-up data set in the shape of the published /mcp/ files (src/data.ts), so the tests
// don't need the real files (they're built nightly and not in git).
import type { Index, ItemData, ItemInfo, StateShops } from "../src/data";

const item = (code: number, name_en: string, name_bm: string, n_reports: number, unit = "1kg"): ItemInfo => ({
  code, name_en, name_bm, known: true, unit, group: "Test", synonyms: "", n_shops: 100, n_reports, page: `https://example.test/items/${code}/`,
});

export const INDEX: Index = {
  as_of: "2026-12-16", version: "test",
  window: { start: "2026-11-19", end: "2026-12-16", days: 28 },
  comparisons: {
    prev_28d: { before_start: "2026-10-22", before_end: "2026-11-18" },
    year_ago: { before_start: "2025-11-19", before_end: "2025-12-16" },
  },
  rules: {},
  source: { name: "PriceCatcher", publisher: "KPDN", url: "", files: "", licence: "CC BY 4.0", credit: "Source: test" },
  caveats: [], site: "", methods_page: "", status_page: "",
  items: [
    item(1, "Whole dressed chicken - standard", "AYAM BERSIH - STANDARD", 9000),
    item(1109, "Chicken eggs grade A", "TELUR AYAM GRED A", 5000, "30 biji"),
    item(1110, "Chicken eggs grade B", "TELUR AYAM GRED B", 6000, "30 biji"),
    item(1111, "Chicken eggs grade C", "TELUR AYAM GRED C", 5500, "30 biji"),
    item(118, "Chicken eggs grade A (weight 65.0 g to 69.9 g each)", "TELUR AYAM GRED A (BERAT 65.0 GM HINGGA 69.9 GM SEBIJI)", 10, "10 biji"),
    item(1941, "Alif brand pure cooking oil", "MINYAK MASAK TULEN CAP ALIF", 20, "2 kg"),
    item(1942, "Alif brand pure cooking oil", "MINYAK MASAK TULEN CAP ALIF", 30, "5 kg"),
    item(1564, "Garlic (imported, China)", "BAWANG PUTIH IMPORT (CHINA)", 8000),
  ],
  areas: {
    "Selangor": ["Klang", "Petaling", "Petaling Jaya"],
    "W.P. Kuala Lumpur": ["Kuala Lumpur"],
    "Pulau Pinang": ["Timur Laut"],
    "Negeri Sembilan": ["Seremban"],
  },
  state_files: { "Selangor": "shops/selangor.json" },
  shop_types: [
    { bm: "Hypermarket", en: "Hypermarket" }, { bm: "Kedai Runcit", en: "Sundry shop" },
    { bm: "Pasar Basah", en: "Wet market" }, { bm: "Pasar Mini", en: "Mini market" },
    { bm: "Pasar Raya / Supermarket", en: "Supermarket" },
  ],
  status: { data_as_of: "2026-12-16" },
};

const price = (level: string, state: string | null, district: string | null, n_shops: number, middle_price: number | null) => ({
  level, state, district, n_shops, n_reports: n_shops * 10, middle_price, p25: middle_price, p75: middle_price,
  confidence: n_shops < 5 ? "none" : n_shops < 15 ? "low" : "normal",
});

const itemData = (code: number, selangor: number, petaling: number | null): ItemData => ({
  code, as_of: "2026-12-16",
  prices: [
    price("national", null, null, 500, selangor + 0.1),
    price("state", "Selangor", null, 100, selangor),
    price("district", "Selangor", "Petaling", petaling === null ? 3 : 29, petaling),
  ],
  trends: [], types: [], shops: {}, ranks: {}, n_ranked: {},
});

export const ITEMS: Record<number, ItemData> = {
  1: itemData(1, 8.88, 8.9),
  1110: itemData(1110, 12.5, 12.4),
  1564: itemData(1564, 8.0, null),
};

export const SHOPS: Record<string, StateShops> = { "shops/selangor.json": { state: "Selangor", shops: {} } };

/** A fetch that serves the files above from DATA_BASE. */
export const BASE = "https://data.test/mcp";
export async function fakeFetch(input: RequestInfo | URL): Promise<Response> {
  const path = String(input instanceof Request ? input.url : input).slice(BASE.length + 1);
  const json = (v: unknown) => new Response(JSON.stringify(v), { headers: { "content-type": "application/json" } });
  if (path === "index.json") return json(INDEX);
  const m = /^items\/(\d+)\.json$/.exec(path);
  if (m && ITEMS[Number(m[1])]) return json(ITEMS[Number(m[1])]);
  if (SHOPS[path]) return json(SHOPS[path]);
  return new Response("not found", { status: 404 });
}
