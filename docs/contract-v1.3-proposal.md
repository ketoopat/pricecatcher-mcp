# Proposal: data contract v1.3 (for Phase 6)

Status: **proposal, not approved.** Written 2026-12-13. Nothing here is built yet.

The website shows only numbers from the published files (PLAN.md Phase 6). Three features in the
plan need numbers the summaries don't make yet, so each needs a contract rule first, plus a check
in `checks/recompute.sql`, like every other number.

## 1. Prices by shop type ("compare shop types")

**New table `item_prices_by_type`:** the same as `item_prices`, split by shop type.
- Same 28-day window, "one shop, one vote" median, p25/p75, slip exclusion and confidence rule (C5).
- Only the 5 shop types in B2.
- **Levels: national and state only.** Split by district as well, almost every number would fall
  under 5 shops.
- About 340 items × 17 areas × 5 types ≈ 29,000 rows.

**Why:** "Wet markets cost the most for whole chicken in Hulu Perak" is a question people ask. Today
the only way to answer it is reading the ranking table by eye.

## 2. Each shop's latest price

**Two new columns in `shop_rankings`:** `latest_price` and `latest_date`, the shop's most recent
report in the window (after the slip exclusion).
- The ranking itself stays on the 28-day median, so one odd day can't move a shop to the top.

**Why:** found on 2026-12-13. In Hulu Perak most supermarkets were RM1.00–1.50 dearer on 13 Dec than
their 28-day median, and Econsave Gerik was RM6.55 against a median of RM7.69. A visitor asking
"where is it cheapest now?" needs both numbers.

## 3. Basket cost

**Proposed rule:**
- A basket is a list of items and one area.
- Total = the sum of each item's median in that area.
- Shown only if **every** item in it has a number there. Otherwise, name the items without one and
  suggest the state.
- Its confidence is the lowest confidence among its items.

**Must be said on the page:** this is the cost if you paid the typical price for each item. It is not
the price of the basket at any one shop, because each item's median comes from a different set of
shops.

**How it's built:** the browser adds up published medians, from one small file per state. No new
table is needed, but the rule above goes into the contract so the website and the MCP
(`basket_cost`) give the same answer.

## Decision needed

Approve all three, some, or none. Once approved: contract v1.3, then summaries, recompute checks,
golden answers, then the website pages.
