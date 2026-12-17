# Data contract

**Status:** APPROVED v1.3.2 (wording, Aiman, 2026-12-17; v1.3.1 wording 2026-12-14; v1.3 signed off 2026-12-14; v1.2 on 2026-12-12). Any change from here needs a new version and Aiman's approval. Changes are listed at the end.
**Scope:** what the source gives us (Part A), and what this project promises (Part B). Every later test checks against this page. If the data or a decision changes, change this page first.

Facts in Part A were checked on 2026-12-12 against `explore/data` (Jun 2023, Nov 2025 – 11 Dec 2026) and the server's HTTP headers. You can re-run the queries in `explore/contract_checks.sql`.

---

## Part A: What the source provides

### Files
| File | URL (`https://storage.data.gov.my/pricecatcher/…`) | Changes |
|---|---|---|
| Prices, one per month | `pricecatcher_YYYY-MM.parquet`, from 2022-01 | Current month: rewritten daily at about **12:00 UTC (20:00 MYT)**, with data up to that same day. Past months: last modified on their final day, and not rewritten since. |
| Items | `lookup_item.parquet` | Only the latest version is served (last modified 2026-09-09) |
| Shops | `lookup_premise.parquet` | Only the latest version is served (last modified 2026-12-07) |

### Columns and types
| Table | Column | Type | Rule seen in the data |
|---|---|---|---|
| prices | `date` | DATE | Never null. Always inside the file's month. |
| | `premise_code` | BIGINT | Never null |
| | `item_code` | BIGINT | Never null |
| | `price` | DOUBLE | Never null, always > 0, at most 2 decimals. Ringgit, per the item's `unit`. |
| items | `item_code` | BIGINT | Unique. 797 rows. |
| | `item`, `unit`, `item_group`, `item_category` | VARCHAR | BM text. No stray spaces. |
| shops | `premise_code` | BIGINT | Unique. 3,933 rows. |
| | `premise`, `address`, `premise_type`, `state`, `district` | VARCHAR | 16 states, 178 districts |

- **Key:** `(date, premise_code, item_code)` is unique. It had 0 duplicates in all 15 months checked.
- **Placeholder rows:** `item_code = -1` (all fields null) and `premise_code = -1` ("Unknown Premise", null type/state/district). No price row uses either code.

### Known quirks
| Quirk | Size |
|---|---|
| **Missing days** | 30 calendar days with no rows since Nov 2025, e.g. 1–9 Oct 2026, 19–23 Mar 2026, 2–3 Dec 2026. Gaps of up to 9 days happen. |
| **Weekly rhythm** | One big survey day a week, ~185–215k rows from ~2,000–2,100 shops. Usually Monday, but it moves: in the week of 2 Nov 2026 it was Thursday 5 Nov, and Monday 9 Nov had only 337 shops. Other days: ~33–40k rows from ~1,130 shops. |
| **Monthly size** | 1.36–1.98M rows; 2,122–2,142 shops; 323–353 items (501 in Jun 2023) |
| **Orphan items** | **17 codes** with no lookup entry: 2023, 2035, 2048, 2053, 2057, 2059, 2064, 2065, 2070, 2089–2096. 1.30–1.72% of rows a month (Nov 2025 – Dec 2026); 0% in Jun 2023. |
| **Orphan shops** | 0 rows in the months checked. An outside report found 273 rows in Feb 2024 (code 20927). |
| **Shop types** | `"Pasar Basah "` (22 shops) alongside `"Pasar Basah"` (338). Only 5 types have prices: Pasar Raya / Supermarket, Pasar Mini, Kedai Runcit, Pasar Basah, Hypermarket. Restaurants, food courts and Kedai Serbaneka have none. **Corrected in v1.2:** one Borong shop (18707, PASAR AWAM REMBAU) reported 369 prices from 21 Nov 2025 to 9 Feb 2026 and none since; the earlier check didn't reach back that far. It stays out of summaries (B2). |
| **Same product, several codes** | e.g. eggs Grade A ×10 (code 118) vs ×30 (code 1109) |
| **Outliers** | Highs that look like decimal slips (RM6,049 ginger); lows that look like a different pack size, repeated by the same shop |
| **Holidays** | National holidays remove the whole country; state holidays remove one or more states, while the rest report normally. 167 state-days fell below 30% of the state's usual shop count (Nov 2025 – 11 Dec 2026). Examples: Selangor on 11 Dec 2025 and 2026 (Sultan's birthday); all states except Johor, Kedah, Kelantan and Terengganu on 1 Jan 2026; Thaipusam states on 1–2 Feb 2026; all except Sarawak and Terengganu on 8–9 Nov 2026 (Deepavali); Sabah and Sarawak on 3 Apr 2026 (Good Friday). Past files are final, so these gaps are never filled in. Some gaps are outages, not holidays (1–9 Oct 2026, 2–3 Dec 2026, 15 Nov 2025). The holiday matches are by eye, not yet checked against a gazetted calendar. |
| **Uneven coverage** | See B4: about half of districts have fewer than 5 shops for common items |

### What the source does not tell us
- whether past rows are ever restated (Phase 1's hashes will show this)
- whether lookup rows are edited in place, or only added (Phase 1's daily snapshots will show this)

---

## Part B: What this project promises

### B1. Freshness
- The pipeline runs daily at **13:00 UTC (21:00 MYT)**, after the source update.
- **Data-as-of** = the latest `date` in the source. Every number shows it.
- If the pipeline is healthy, new source data is published **the same day**.
- A source with no new data is **not a pipeline failure** (gaps of 9 days have happened). Nothing new is published, and the site and MCP say "source last updated *date*". *(Approved, C1.)*
- If our own pipeline fails, the last good data stays up, marked stale, and an alert is sent.

### B2. What's in and out
- **In:** prices from the 5 shop types listed in Part A, for every item code in the source.
- **Orphan items** stay in, shown as "Unknown item (code 2057)". They never silently disappear.
- **Out of summaries:** single reports flagged as decimal slips (B6). The raw rows are kept.
- Shop names and addresses are shown exactly as published, never translated.

### B3. Definitions
| Term | Definition |
|---|---|
| **Area** | The whole country (national), a state, or a district within a state (from `lookup_premise`, trimmed). District names are always paired with their state. Shops with no state in the lookup are left out of every area, and counted. *(National added in v1.2, C7.)* |
| **Window** | A range of calendar days ending on the data-as-of date. **Default: 28 days** (approved, C2). Missing source days are not filled in. An earlier window (for a trend) is used only if every month it touches has an accepted month file: days missing inside a month are source gaps, not missing history. |
| **Report** | One price row (one shop, one item, one day) |
| **Shop count** | Distinct shops with at least one report for that item, in that area and window, after excluding decimal slips |
| **Shop price** | The median of a shop's reports for one item over the window |
| **Median price** | The median of shop prices across shops: **"one shop, one vote"** |
| **Typical range** | The 25th to 75th percentile of shop prices |
| **Percentiles** | Linear interpolation (DuckDB `quantile_cont`; `median` is the same at 0.5) |
| **Rounding** | Full precision in all calculations. Round to 2 decimals (sen) only at output. |
| **One item** | Every number is for **one item code**. Different codes (even 10 vs 30 eggs) are never pooled. |

### B4. Minimum shops (confidence, approved, C5)
| Shops behind the number | What users see |
|---|---|
| Fewer than 5 | No number. In a district: "Not enough data (*n* shops). Try *state*." If the state also has fewer than 5: "Not enough data for this item in *state*." No further fallback. |
| 5–14 | The number, labelled **low confidence** |
| 15 or more | The number |

The same rule applies to the typical range, trends (counted on matched shops, B5) and each item in a basket.

**What it means in practice (28 days to 11 Dec 2026, 178 districts):**

| Item | No number | Low confidence | Normal |
|---|---|---|---|
| Chicken (1) | 85 | 66 | 27 |
| Eggs ×30 (1109) | 92 | 64 | 22 |
| Sugar (1589) | 57 | 67 | 54 |
| Cooking oil (918) | 105 | 66 | 7 |

At state level, only W.P. Labuan (and Perlis for eggs) falls under 15. Labuan has 1 shop for chicken.

### B5. Trends and price level
- **Trend** for one item: compare the **same shops** (with reports in both windows) and the same item code. Shops joining or leaving can't create a trend. The confidence rule uses the matched shop count. *(Defined in v1.2, C8.)*
  - change = median of the matched shops' prices now ÷ median of the same shops' prices before − 1
  - compared against: the **previous 28 days**, and the **same 28 days 52 weeks earlier** (364 days back, so each window holds the same weekdays)
- **Overall price level** (e.g. "X% dearer than last year"), for the whole country and each state:
  1. compute each item's change on its own matched shops (as above)
  2. an item enters only with **≥15 matched shops** in that area *(C4a)*
  3. combine **every item that qualifies**, each counted equally, with a **geometric mean** *(C4b)*. There are no spending weights, so this is not a CPI, and the methods page says so.
  4. an area's index is shown only if **≥50 items** qualify; otherwise the item count is shown with no number *(C4c)*
- Never the median of all prices pooled together.

### B6. Outliers
- Rows are **flagged, never deleted.**
- **Decimal slip:** a single report ≥ **20×** the item's median price in that **state** over the same **28-day window**. Only checked where the state has **≥5 shops** for the item, because with fewer shops the slip itself pulls the median up. Left out of all summaries.
- **Suspicious low shop price:** a shop price ≤ **⅓** of the item's median price in that **state** over the same **28-day window**. Kept in medians, left out of "cheapest shops", and labelled "possibly a different pack size".
- Both rules compare against a **median**, never an average. One typo moves an average a lot: in Nov 2026, Perak ginger (2,910 reports) had an average of RM10.22 with the single RM6,049 report and RM8.14 without it, while the median was RM7.99.
- No blanket IQR filter.

### B7. Shop rankings
- A shop needs ≥ **4 reports** in the window.
- Shops flagged as suspicious low prices are left out.
- A ranking is shown only if **≥5 shops remain after** both filters above.
- Rankings are per **state** and per **district** only, never across the whole country: the cheapest shop in Malaysia may be far from the visitor.
- **Latest price (v1.3, C11):** each ranked shop also carries its most recent report in the window (`latest_price`, `latest_date`, after the decimal-slip exclusion). The rank stays on the 28-day shop price, so one odd day can't move a shop to the top. The date is always shown next to a latest price. A shop never reports one item twice on one day (the `key_uniqueness` check blocks it), so the latest report is never a tie.

### B7a. Prices by shop type (v1.3, C10)
- Table `item_prices_by_type`: the same numbers as `item_prices` (28-day window, one shop one vote, p25/p75, slips and held items out, confidence rule C5), split by the 5 shop types of B2.
- **National and state only.** By district, 19% of item–type combinations would have 5 shops and 1% would have 15 (28 days to 13 Dec 2026), so districts are left out.
- Shown with: "compared on the same item, but different shops: a guide to where prices tend to be lower, not a promise for any one shop."

### B7b. Basket cost (v1.3, C12)
- A basket is a list of items and **one** area. Areas are never mixed in one total.
- Total = the sum of each item's published median in that area.
- Shown only if **every** item has a number there; otherwise the items without one are named and the state is suggested.
- Confidence = the lowest confidence among its items.
- Shown with: "the cost if you paid the median price for each item, not the price at any one shop."
- No new table: built from published medians, so the website and the MCP (`basket_cost`) give the same answer.

### B8. Attribution and disclaimers
Shown on every page, every MCP answer and every CSV. The BM versions are to be drafted with ILMU and reviewed by hand.

- **Credit:** "Source: PriceCatcher (KPDN) via data.gov.my, CC BY 4.0"
- **Not official:** "Not affiliated with KPDN or data.gov.my."
- **Not shelf prices:** "These are survey prices reported to KPDN, not guaranteed shelf prices."
- No government logos.

### B8a. Numbers that don't come from PriceCatcher (v1.3, C13)
- Shown only with their source named, from a hand-checked config file that records the date checked.
- Today: KPDN's fixed prices (`config/price_controlled.csv`: packet cooking oil 1kg RM2.50, coarse white sugar 1kg RM2.85, fine white sugar 1kg RM2.95). An item is listed only when KPDN's list **and** the data agree (nearly every shop at that price).
- The website build warns, without blocking, when an item's median price stops matching its listed price.

### B9. What we don't promise
- that a price is what you'll pay today in a given shop
- complete coverage of every district, item or day
- that the source never changes the past (we detect and report it, B1 / Phase 1)

---

## Part C: Decisions

| # | Decision | Status |
|---|---|---|
| C1 | **Freshness:** Block only on our own failures (a file shrank, the latest date went backwards). A source with no new data is **source stale**: not a failure, shown on the Status page and in `data_status`, with an alert after **3 days** of no new data. | Approved 2026-12-12 |
| C1b | **Volume:** Block if a month's file has fewer rows than in the previous run. That assumes rows are only ever added, which Phase 1 will confirm or refute. **Per state (v1.1):** warn when a state's distinct shops over the last 28 days fall below **80%** of the previous 28 days. Single-day gaps are handled by the holiday-aware missing-state-day check (C6). | Approved 2026-12-12, changed in v1.1 |
| C2 | **Default window:** 28 calendar days ending on the data-as-of date | Approved 2026-12-12 |
| C3 | **Data-as-of** = the latest date. 11 Dec 2026's low count was the Selangor state holiday, not a partial day. Phase 1 snapshots will still show whether late reports arrive. | Resolved 2026-12-12 |
| C5 | **Minimum shops:** fewer than 5 = no number; 5–14 = low confidence; 15 or more = normal. About half of districts will say "try the state level" for common items. | Approved 2026-12-12 |
| C6 | **Holidays:** Python `holidays` library, pinned to one version. Used **only** to label gaps and to set what the quality checks expect, never in calculating a number. A state with no shops on a day is a warning: "expected (holiday)" or "unexplained". Islamic dates are checked each year against the JPM gazette (kabinet.gov.my), and a small override file holds one-off special holidays. Evidence: for Nov 2025 – 11 Dec 2026, all 362 state-days the library lists as holidays were empty in the data. It missed 15 single-state gaps plus the nationwide outages (v0.110, tested 2026-12-12). | Approved 2026-12-12 |
| C4 | **Overall price level:** (a) an item enters the index with **≥15 matched shops** (314 of about 340 items qualify nationally, 28 days to 11 Dec 2026); (b) **every qualifying item, equally weighted**, not a hand-picked basket; (c) an area's index is shown only with **≥50 items** (Labuan had 8–9; every other state 102 or more). | Approved 2026-12-12 (v1.2) |
| C7 | **National level:** the whole country is an area, alongside states and districts. | Approved 2026-12-12 (v1.2) |
| C8 | **Trend definition:** median of matched shops now ÷ median of the same shops before − 1; compared against the previous 28 days and the same 28 days 52 weeks earlier. | Approved 2026-12-12 (v1.2) |
| C9 | **History:** load Nov 2025 – Sep 2026 so year-on-year trends work, through the normal ingest and checks. | Approved 2026-12-12 (v1.2) |
| C10 | **Prices by shop type** (B7a): national and state only. Checked 28 days to 13 Dec 2026: 87% of national and 67% of state combinations have a number; districts 19%. | Approved 2026-12-14 (v1.3) |
| C11 | **Latest shop price** (B7): two columns in `shop_rankings`; the rank stays on the 28-day price. Checked: the latest price differs from the 28-day shop price by 5% or more for 16% of ranked pairs; 99% of latest reports are from the last 7 days. | Approved 2026-12-14 (v1.3) |
| C12 | **Basket cost** (B7b): one area, every item must have a number, lowest confidence. Checked with the 12 everyday items: complete in 14 of 16 states but 68 of 165 districts. | Approved 2026-12-14 (v1.3) |
| C13 | **Numbers not from PriceCatcher** (B8a): KPDN fixed prices, source named, hand-checked, build warns on mismatch. | Approved 2026-12-14 (v1.3) |

---

## Changes

| Version | Date | Change |
|---|---|---|
| v1.0 | 2026-12-12 | First approved version |
| v1.1 | 2026-12-12 | C1b: per-state volume compares **28-day** shop counts (warn below 80% of the previous 28 days) instead of rolling 7-day totals. Measured on Jan–Dec 2026: 7-day counts halve in any week without its big survey day, giving 127 false alarms in a year; the 28-day rule gave none, including through the 9-day October outage. |
| v1.3 | 2026-12-14 | Phase 6 decisions. C10 / B7a: prices by shop type (national, state). C11 / B7: each ranked shop's latest price and date; rankings stated as state and district only. C12 / B7b: basket cost rule. C13 / B8a: KPDN fixed prices shown from a hand-checked file. |
| v1.3.1 | 2026-12-14 | Wording only, no rule changes: the median is shown on pages as "market price" / "harga pasaran" (was "typical price" / "harga biasa", which shoppers read as the price before a promotion). Aiman. |
| v1.3.2 | 2026-12-17 | Wording only, no rule changes: the median is called "median price" / "harga median" everywhere, on pages and in Copy for AI and the Methods page (was "market price" / "harga pasaran" on pages and "middle price" / "harga pertengahan" in the precise places); the Methods page now explains what a median is. A ranked shop's latest price (B7) is shown as "price at the shop on <date>", always dated, never "current" (it can be weeks old; was "latest" / "terkini"). Aiman. |
| v1.2 | 2026-12-12 | Phase 4 decisions. C4: index items need ≥15 matched shops, every qualifying item counts equally, an area index needs ≥50 items. C7: national level added to Area (B3). C8: trend formula and comparison windows (B5). C9: load a year of history. B3 Window: when an earlier window counts as covered. Part A fact corrected: one Borong shop did report prices (Nov 2025 – Feb 2026); B2 already keeps it out. |
