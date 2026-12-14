# Harga Terbuka MCP server (Phase 7)

A remote MCP server with 8 read-only tools: `search_items`, `price_summary`, `price_trend`,
`cheapest_shops`, `compare_shop_types`, `basket_cost`, `data_status`, `about_data`. It runs on
Cloudflare Workers, is stateless, and reads only the data files the nightly site
build uploads to the website (`/mcp/`, written by `src/pricecatcher/mcp_data.py`). Every answer
carries the data-as-of date, shop counts, confidence, source and licence, caveats, and
`verify_sql`: a DuckDB query that recomputes the number from data.gov.my's own files
(templates in `sql/`).

## Run it on this PC

```bash
uv run pricecatcher-site --serve --port 8000      # the site, with data/site/mcp/
cd mcp && npm ci
printf 'SESSION_KEY=%s\n' "$(openssl rand -hex 32)" > .dev.vars   # once; gitignored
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

Live on the Cloudflare Workers free plan since 14 Dec 2026:
`https://harga-terbuka-mcp.akardata-site.workers.dev/mcp`.

```bash
cd mcp && npx wrangler deploy                                        # upload a new version
uv run pricecatcher-mcp-check --url https://harga-terbuka-mcp.akardata-site.workers.dev/mcp
```

## Rate limits

Claude connects from Anthropic's cloud, so many people share a few IP addresses. Limits are
therefore per chat (`src/limits.ts`, numbers in `wrangler.jsonc`):

| Limit | What it counts | Per minute |
|---|---|---|
| `SESSION_LIMIT` | one chat: the server hands out a signed session ID when a client connects | 60 |
| `IP_LIMIT` | requests with no valid session ID (new connections, forged IDs), per IP | 60 |
| `ALL_LIMIT` | everyone together | 600 |

Over a limit, the answer is HTTP 429 with "Please wait a minute and try again." Cloudflare
counts per location and approximately, so a burst can go a little over. The session IDs are
signed with one secret, `SESSION_KEY`: set it with `openssl rand -hex 32 | npx wrangler secret put
SESSION_KEY` (never printed, never committed). Without it the server gives out no session IDs and
only the IP and overall limits apply.

Not covered: blocked requests still count toward the free plan's 100,000 requests a day. A flood
that uses them up stops the server until midnight UTC (08:00 MYT). It can't cost money.
