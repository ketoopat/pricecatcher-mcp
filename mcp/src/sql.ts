// verify_sql: a DuckDB query anyone can run to recompute an answer straight from data.gov.my's
// files. The templates live in ../sql/ so the Python check (pricecatcher-mcp-check) runs the very
// same text against the raw files we hold.
import BASE from "../sql/base.sql";
import PRICE from "../sql/price.sql";
import BASKET from "../sql/basket.sql";
import TREND from "../sql/trend.sql";
import CHEAPEST from "../sql/cheapest.sql";

export const TEMPLATES = { price: PRICE, basket: BASKET, trend: TREND, cheapest: CHEAPEST };

export interface Area { level: "national" | "state" | "district"; state?: string; district?: string }

const lit = (s: string) => `'${s.replace(/'/g, "''")}'`;

export function areaWhere(a: Area, prefix = ""): string {
  if (a.level === "national") return "TRUE";
  const st = `${prefix}state = ${lit(a.state!)}`;
  return a.level === "state" ? st : `${st} AND ${prefix}district = ${lit(a.district!)}`;
}

export function months(lo: string, hi: string): string[] {
  const out: string[] = [];
  let [y, m] = lo.slice(0, 7).split("-").map(Number);
  const [hy, hm] = hi.slice(0, 7).split("-").map(Number);
  while (y < hy || (y === hy && m <= hm)) {
    out.push(`${y}-${String(m).padStart(2, "0")}`);
    m += 1; if (m > 12) { m = 1; y += 1; }
  }
  return out;
}

export interface Window { name: string; lo: string; hi: string }

export function buildSql(kind: keyof typeof TEMPLATES, o: {
  title: string; asOf: string; sourceFiles: string; items: number[]; windows: Window[];
  area: Area; shopType?: string; limit?: number;
}): string {
  const base = o.sourceFiles.replace(/\/?$/, "/");
  // Only the months each window touches: a year-ago comparison needs 5 monthly files, not the 14 in between.
  const needed = [...new Set(o.windows.flatMap(w => months(w.lo, w.hi)))].sort();
  const files = needed.map(m => lit(`${base}pricecatcher_${m}.parquet`));
  const typeCond = o.shopType ? ` AND shop_type = ${lit(o.shopType)}` : "";
  const vars: Record<string, string> = {
    title: o.title.replace(/[\r\n\u2028\u2029]+/g, " "), as_of: o.asOf,
    premise_file: `${base}lookup_premise.parquet`,
    price_files: `[${files.join(", ")}]`,
    windows: o.windows.map(w => `(${lit(w.name)}, DATE ${lit(w.lo)}, DATE ${lit(w.hi)})`).join(", "),
    item_codes: o.items.map(n => String(Math.trunc(n))).join(", "),
    area: areaWhere(o.area) + typeCond,
    area_a: areaWhere(o.area, "a."),
    area_s: areaWhere(o.area, "s."),
    type_filter: o.shopType ? `shop_type = ${lit(o.shopType)}` : "TRUE",
    limit: String(o.limit ?? 10),
  };
  const fill = (t: string) => t.replace(/\{\{(\w+)\}\}/g, (_, k) => vars[k] ?? `{{${k}}}`);
  return fill(BASE).trimEnd() + "\n" + fill(TEMPLATES[kind]).trim() + "\n";
}
