# PriceCatcher MCP

Aiman's personal project. It is **not related to StreetYaki or akardata**, so don't connect them.

**The goal:**
- a tested daily pipeline over data.gov.my PriceCatcher (Malaysian retail prices)
- feeding a public EN | BM website
- and a remote MCP server

It's also portfolio work: Aiman is a data engineer aiming for a higher level of engineering rigour.

## Where things are
- `PLAN.md`: the agreed plan (Phases 0–8). It's the source of truth for decisions. Update it when a decision changes.
- `docs/data-contract.md`: the approved data contract (v1.2). Later tests check against it. Changes need a new version and Aiman's approval.
- `explore/contract_checks.sql`: queries behind the contract's source facts.
- `src/pricecatcher/gates.py`: Phase 2 quality checks. Run: `uv run pricecatcher-gates` (writes to `data/quality/`; `accepted.json` = last good load).
- `src/pricecatcher/clean.py`: Phase 3 clean tables. Run: `uv run pricecatcher-clean` (writes `data/clean/` from the accepted data only).
- `src/pricecatcher/summaries.py`: Phase 4 summaries. Run: `uv run pricecatcher-summarise` (writes `data/summary/`). `uv run pricecatcher-verify` checks them against `checks/recompute.sql` (independent SQL on the raw files) and `checks/golden.csv` (frozen past answers).
- `src/pricecatcher/publish.py`: Phase 5 publish. `uv run pricecatcher-publish` writes `data/publish/v/<date>/` and moves `latest.json` only if every gate passes (including no uncommitted pipeline code). `--status`, `--rollback --reason`, `--release`.
- `src/pricecatcher/site.py`: Phase 6 website. `uv run pricecatcher-site` builds `data/site/` from the live published folder; `--serve` previews it on localhost. Interface text: `site/strings.csv`; templates: `site/templates/`; site address: `site/config.json`. Base UI controls: `site/ui/` (`npm ci && npm run build` there writes `site/static/islands.js`, which is committed).
- `mcp/`: Phase 7 remote MCP server (Cloudflare Worker, TypeScript). Data files come from `src/pricecatcher/mcp_data.py` (part of the site build, `/mcp/` on the site). Check: `uv run pricecatcher-mcp-check` against a running server (see `mcp/README.md`).
- `glossary/`: shared BM ↔ EN glossary (items, shop types, terms). `uv run pricecatcher-glossary-sync` adds new rows. English item names are Aiman's (ILMU + hand review).
- `config/`: hand-edited holiday corrections and item-hold releases (see `config/README.md`).
- `src/pricecatcher/ingest.py`: Phase 1 ingest. Run: `uv run pricecatcher-ingest` (writes to `data/raw/`, gitignored). Tests: `uv run pytest`.
- `explore/tests.sql`: Aiman's reliability test queries (T0–T6). Run them from `explore/data`.
- `explore/data/`: sample Parquet files (lookups, Jun 2023, Nov 2025 – Dec 2026). Gitignored, and re-downloadable from `https://storage.data.gov.my/pricecatcher/`.

## How to work here
- **Build one phase at a time, then stop** at its stop point so Aiman can verify it himself. Don't build ahead.
- **Check claims against the data** before acting on them, including pasted reports and AI output. Several outside claims turned out partly wrong.
- **Ask before anything that costs money** or needs accounts or credentials (Cloudflare, domain, Workers Paid).
- **Commit only when asked.**

## Decisions already made (details in PLAN.md)
- **Order:** pipeline (Phases 0–5) → website with "Copy for AI" (Route 2) → remote MCP (Route 1).
- **Stack:** Python + DuckDB, run daily on Aiman's Ubuntu PC (systemd timer, `ops/`). GitHub Actions (public repo, free) only for tests and a watchdog alert. Website and MCP on Cloudflare from Phase 6 (MCP on Workers, ~USD 5/month). Netlify and BoxCompute were ruled out. (Changed 2026-12-12 from "pipeline in GitHub Actions, summaries on R2".)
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
  - **All BM text is drafted by ILMU** (`scripts/translate_terms.py`, model ilmu-glm-5.3), which sends `glossary/style-bm.md` (Aiman's "ringkas & padat" style guide) and every approved term with each request. Don't hand-write BM; fix the prompt or the style guide instead. Text Aiman writes himself is marked `reviewed = yes` and is never redrafted.

## Next step
Phase 5 stop point passed 2026-12-12: the pipeline (Phases 0–5) is done and publishes nightly to `data/publish/`. Phase 6 (website) started 2026-12-13: the local build works (price check, trends, cheapest shops, Methods, Status, EN | BM, Copy for AI, CSV), plus UX Stages A and B (my area, plain words, my list, prices moving, share, filters, add to home screen), the 12 design rules, and My shops (see PLAN.md). Contract v1.3 (shop types, latest shop price, basket) approved and built 2026-12-14. BM interface text and the CPI item matches: ILMU's drafts are used as they are (Aiman, 2026-12-14), no hand review. Next: the Phase 6 stop point (2–3 people try the site in both languages). The site, named **Harga Terbuka**, is online on Cloudflare Pages (free) at https://harga-terbuka.pages.dev since 2026-12-14, uploaded nightly by `ops/daily.sh`. The MCP server is online on the Workers free plan at https://harga-terbuka-mcp.hargaterbuka.workers.dev/mcp (the account's workers.dev name was renamed from `akardata-site` to `hargaterbuka` on 2026-12-16; the old address no longer works). A domain and Workers Paid cost money: ask Aiman first.
