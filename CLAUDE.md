# PriceCatcher MCP

Aiman's personal project. It is **not related to StreetYaki or akardata**, so don't connect them.

**The goal:**
- a tested daily pipeline over data.gov.my PriceCatcher (Malaysian retail prices)
- feeding a public EN | BM website
- and a remote MCP server

It's also portfolio work: Aiman is a data engineer aiming for a higher level of engineering rigour.

## Where things are
- `PLAN.md`: the agreed plan (Phases 0–8). It's the source of truth for decisions. Update it when a decision changes.
- `docs/data-contract.md`: the approved data contract (v1.0). Later tests check against it. Changes need a new version and Aiman's approval.
- `explore/contract_checks.sql`: queries behind the contract's source facts.
- `explore/tests.sql`: Aiman's reliability test queries (T0–T6). Run them from `explore/data`.
- `explore/data/`: sample Parquet files (lookups, Jun 2023, Nov 2025 – Dec 2026). Gitignored, and re-downloadable from `https://storage.data.gov.my/pricecatcher/`.

## How to work here
- **Build one phase at a time, then stop** at its stop point so Aiman can verify it himself. Don't build ahead.
- **Check claims against the data** before acting on them, including pasted reports and AI output. Several outside claims turned out partly wrong.
- **Ask before anything that costs money** or needs accounts or credentials (Cloudflare, domain, Workers Paid).
- **Commit only when asked.**

## Decisions already made (details in PLAN.md)
- **Order:** pipeline (Phases 0–5) → website with "Copy for AI" (Route 2) → remote MCP (Route 1).
- **Stack:** Python + DuckDB in GitHub Actions; summaries on Cloudflare R2; website on Cloudflare; MCP on Cloudflare Workers (~USD 5/month). Netlify and BoxCompute were ruled out.
- **Data rules:**
  - "One shop, one vote" medians.
  - Never pool different items in one median.
  - Trends use the same shops and the same items.
  - Overall price level uses an item-level index (geometric mean).
  - Confidence rule: under 5 shops, show no number; 5–14 shops, low confidence.
  - Default window: 28 calendar days ending on the data-as-of date (the latest date in the source).
  - Source gaps aren't failures: block only on our own errors; no new source data = "source stale", alert after 3 days.
- **Outliers:** flag, never delete. Two targeted rules, no blanket IQR filter.
- **Holidays:** Python `holidays` library (pinned), plus a JPM gazette check and an override file. Used only for labelling gaps and quality checks, never in calculations.
- **Lookup history:** snapshot the lookups daily from day 1. Build SCD2 only if edits actually show up.
- **MCP:**
  - read-only fixed tools, no free-form SQL in version 1
  - every answer carries its source, data-as-of date, shop count, confidence and `verify_sql`
  - rate limits per session (Claude connects from Anthropic's cloud, so per-IP limits don't work)
- **Language:** EN | BM website, translated at build time with Aiman's ILMU model and reviewed by hand. One shared glossary (Kedai Runcit = Sundry shop). No separate BM version of the MCP.

## Next step
Phase 0: the data contract is approved (v1.0, 2026-12-12). Still to do: accounts (a public GitHub repo first; Cloudflare and a domain aren't needed until Phase 6). Then Phase 1: Ingest.
