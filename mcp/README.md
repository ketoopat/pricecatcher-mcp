# Harga Terbuka MCP server (Phase 7)

A remote MCP server with 8 read-only tools: `search_items`, `price_summary`, `price_trend`,
`cheapest_shops`, `compare_shop_types`, `basket_cost`, `data_status`, `about_data`. It runs on
Cloudflare Workers, is stateless, has no secrets, and reads only the data files the nightly site
build uploads to the website (`/mcp/`, written by `src/pricecatcher/mcp_data.py`). Every answer
carries the data-as-of date, shop counts, confidence, source and licence, caveats, and
`verify_sql`: a DuckDB query that recomputes the number from data.gov.my's own files
(templates in `sql/`).

## Run it on this PC

```bash
uv run pricecatcher-site --serve --port 8000      # the site, with data/site/mcp/
cd mcp && npm ci
npx wrangler dev --port 8787 --var DATA_BASE:http://localhost:8000/mcp
```

The server is then at `http://localhost:8787/mcp`.

- **Check it** (from the repo root): `uv run pricecatcher-mcp-check` asks the 20 golden questions
  (`checks/mcp_golden.csv`), compares every answer with the live published tables, and runs each
  `verify_sql` on our copies of data.gov.my's files. `--no-sql` skips the SQL part.
- **Try it in Claude Code:** `claude mcp add --transport http harga-local http://localhost:8787/mcp`
  (remove it after with `claude mcp remove harga-local`).
- **Type-check:** `npx tsc --noEmit` (also run in CI).

## Online

Not deployed yet: deploying needs Aiman's OK (PLAN.md Phase 7, build plan step 5).
