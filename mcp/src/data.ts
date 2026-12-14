// Reads the data files the nightly site build uploads to /mcp/ on the website (see
// src/pricecatcher/mcp_data.py). Nothing here calculates a number: it finds published ones.

export interface Env {
  DATA_BASE: string;      // e.g. https://harga-terbuka.pages.dev/mcp
  SOURCE_FILES: string;   // data.gov.my's file folder, for verify_sql
}

export interface ItemInfo {
  code: number; name_bm: string; name_en: string; known: boolean; unit: string; group: string;
  synonyms: string; n_shops: number; n_reports: number; page: string;
}

export interface Index {
  as_of: string; version: string;
  window: { start: string; end: string; days: number };
  comparisons: Record<string, { before_start: string; before_end: string }>;
  rules: Record<string, unknown>;
  source: { name: string; publisher: string; url: string; files: string; licence: string; credit: string };
  caveats: string[]; site: string; methods_page: string; status_page: string;
  items: ItemInfo[];
  areas: Record<string, string[]>;
  state_files: Record<string, string>;
  shop_types: { bm: string; en: string }[];
  status: Record<string, unknown> & { data_as_of: string };
}

export interface PriceRow {
  level: string; state: string | null; district: string | null; n_shops: number; n_reports: number;
  middle_price: number | null; p25: number | null; p75: number | null; confidence: string;
}
export interface TrendRow {
  comparison: string; level: string; state: string | null; district: string | null;
  before_start: string; before_end: string; matched_shops: number;
  middle_now: number | null; middle_before: number | null; change: number | null; confidence: string;
}
export interface TypeRow {
  level: string; state: string | null; shop_type_bm: string; shop_type_en: string; n_shops: number;
  n_reports: number; middle_price: number | null; p25: number | null; p75: number | null; confidence: string;
}
export interface ItemData {
  code: number; as_of: string; prices: PriceRow[]; trends: TrendRow[]; types: TypeRow[];
  shops: Record<string, [string, number, number, number | null, string | null]>; // state, price, reports, latest, date
  ranks: Record<string, [number, number][]>;                                       // area key -> [shop code, rank]
  n_ranked: Record<string, number>;
}
export interface StateShops { state: string; shops: Record<string, [string, string, string, string]> } // name, address, type, district

// A copy per Worker instance for a few minutes: the files change once a night.
const TTL_MS = 5 * 60 * 1000;
const memo = new Map<string, { at: number; value: unknown }>();

export class NotFound extends Error {}

export async function getJson<T>(env: Env, path: string): Promise<T> {
  const url = `${env.DATA_BASE.replace(/\/$/, "")}/${path}`;
  const hit = memo.get(url);
  if (hit && Date.now() - hit.at < TTL_MS) return hit.value as T;
  const res = await fetch(url, { cf: { cacheTtl: 300 } } as RequestInit);
  if (res.status === 404) throw new NotFound(path);
  if (!res.ok) throw new Error(`data file ${path}: HTTP ${res.status}`);
  const value = (await res.json()) as T;
  memo.set(url, { at: Date.now(), value });
  if (memo.size > 64) memo.delete(memo.keys().next().value as string); // keep memory small
  return value;
}

export const index = (env: Env) => getJson<Index>(env, "index.json");
export const item = (env: Env, code: number) => getJson<ItemData>(env, `items/${code}.json`);
export const stateShops = (env: Env, idx: Index, state: string) =>
  getJson<StateShops>(env, idx.state_files[state] ?? "shops/none.json");
