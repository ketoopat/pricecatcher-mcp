# Proposal: data contract v1.3 (for Phase 6)

Status: **approved by Aiman on 2026-12-14** and merged into `docs/data-contract.md` as v1.3 (C10–C13).
Written 2026-12-13, checked against the data and updated 2026-12-14 (28 days to 13 Dec 2026).

The website shows only numbers from the published files (PLAN.md Phase 6). Three features in the
plan need numbers the summaries don't make yet, so each needs a contract rule first, plus a check
in `checks/recompute.sql`, like every other number. A fourth item records a number the website
already shows that doesn't come from PriceCatcher.

## 1. Prices by shop type ("compare shop types")

**New table `item_prices_by_type`:** the same as `item_prices`, split by shop type.
- Same 28-day window, "one shop, one vote" median, p25/p75, slip exclusion and confidence rule (C5).
- Only the 5 shop types in B2.
- **Levels: national and state only.**

**Checked 2026-12-14:** how many item × area × shop-type numbers each level would have.

| Level | Combinations | With a number (5+ shops) | Normal confidence (15+) |
|---|---|---|---|
| National | 1,461 | 87% | 77% |
| State | 16,342 | 67% | 34% |
| District | 82,061 | 19% | 1% |

District is left out: 4 in 5 would show no number.

**Why:** "Is chicken dearer at the wet market?" is a question people ask. Today the only way to
answer it is reading the ranking table by eye. Example, whole chicken (1), Perak: wet markets
RM10.35 (34 shops), supermarkets RM8.50 (54), mini markets RM8.42 (18), sundry shops RM8.30 (6),
hypermarkets RM8.18 (10). *(Corrected: the first draft used Hulu Perak, a district, where only
supermarkets reach 5 shops.)*

**Must be said on the page:** shop types are compared on the same item code, but different shops,
so it's a guide to where prices tend to be lower, not a promise for any one shop.

## 2. Each shop's latest price

**Two new columns in `shop_rankings`:** `latest_price` and `latest_date`, the shop's most recent
report in the window (after the slip exclusion).
- The ranking itself stays on the 28-day median, so one odd day can't move a shop to the top.
- The date is always shown next to the latest price.

**Checked 2026-12-14** (171,151 ranked shop–item pairs):
- the latest price equals the 28-day median for 78%; differs by 5% or more for 16%; by 10% or more for 10%
- the latest report is from the last 7 days for 99%; typically 6 days old (only 23% are from 13 Dec)
- no shop reports one item twice on the same day, so "latest" is never a tie

**Why:** found on 2026-12-13. In Hulu Perak most supermarkets were RM1.00–1.50 dearer on 13 Dec than
their 28-day median, and Econsave Gerik was RM6.55 against a median of RM7.69. A visitor asking
"where is it cheapest now?" needs both numbers.

## 3. Basket cost

**Proposed rule:**
- A basket is a list of items and one area.
- Total = the sum of each item's median in that area.
- Shown only if **every** item in it has a number there. Otherwise, name the items without one and
  suggest the state. Never mix areas in one total.
- Its confidence is the lowest confidence among its items.

**Checked 2026-12-14** with the 12 everyday items as a basket:
- all 12 have a number in 14 of 16 states (13 with normal confidence), but in only 68 of 165
  districts (41%), and 7 with normal confidence. Most district baskets will say "try the state".
- Malaysia: RM159.22 for the 12.

**Must be said on the page:** this is the cost if you paid the typical price for each item. It is not
the price of the basket at any one shop, because each item's median comes from a different set of
shops.

**How it's built:** the browser adds up published medians, from one small file per state. No new
table is needed, but the rule above goes into the contract so the website and the MCP
(`basket_cost`) give the same answer.

## 4. Numbers that don't come from PriceCatcher (record what's already built)

The home page's "Fixed prices set by KPDN" box shows KPDN's listed prices from
`config/price_controlled.csv` (packet cooking oil RM2.50, coarse sugar RM2.85, fine sugar RM2.95),
not a number we calculate.

**Proposed rule:**
- Such a number is shown only with its source named (KPDN) and kept in a hand-checked config file
  with the date it was checked.
- An item is listed only when KPDN's list **and** the data agree (nearly every shop at that price).
- The build warns, without blocking, when an item's typical price stops matching its listed price.

## Decision needed

Approve all four, some, or none. Once approved: contract v1.3, then summaries, recompute checks,
golden answers, then the website pages.
