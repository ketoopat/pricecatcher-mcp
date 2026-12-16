<img src="site/static/icon.svg" alt="" width="80" align="right">

# Harga Terbuka

Open, checked prices for everyday items in Malaysia, in English and Bahasa Melayu.

Harga Terbuka ("open prices") takes KPDN's PriceCatcher survey (more than 300 everyday items, reported by
shops all over Malaysia and published daily on [data.gov.my](https://data.gov.my)) and turns it into
plain answers: what an item usually costs in your area, whether it's going up or down, and which
shops sell it cheapest.

- **Website:** https://harga-terbuka.pages.dev (EN | BM)
- **MCP server** (for Claude and other AI assistants):
  `https://harga-terbuka-mcp.akardata-site.workers.dev/mcp`. In Claude Code:
  `claude mcp add --transport http harga-terbuka https://harga-terbuka-mcp.akardata-site.workers.dev/mcp`

An unofficial project, not affiliated with KPDN or data.gov.my.

## How it works

A pipeline runs every night and stops if anything looks wrong:

1. **Ingest** (`src/pricecatcher/ingest.py`): download the source files and keep an untouched copy.
2. **Quality checks** (`gates.py`): block a load only for our own errors. A gap in the source is
   reported as "source stale", not treated as a failure.
3. **Clean** (`clean.py`) and **summarise** (`summaries.py`): one shop, one vote medians; trends
   that compare the same shops; outliers flagged, never deleted.
4. **Verify** (`verify.py`): every summary is recomputed by independent SQL on the raw files
   (`checks/recompute.sql`) and compared with frozen past answers (`checks/golden.csv`).
5. **Publish** (`publish.py`): a new dated version goes live only if every check passed, and it
   can be rolled back.
6. **Website** (`site.py`) and **MCP server** (`mcp/`): built from the published version only.

Every MCP answer carries its data-as-of date, shop count, confidence, and a `verify_sql` query
you can run in DuckDB to recompute the number straight from data.gov.my's files.

The rules are written down in [docs/data-contract.md](docs/data-contract.md) and the decisions in
[PLAN.md](PLAN.md).

## Run it yourself

You need [uv](https://docs.astral.sh/uv/) and Python 3.12+ (Node 22 for the MCP server).

```bash
uv sync
uv run pytest                    # tests use small made-up data, no download needed
uv run pricecatcher-ingest       # download the source files to data/raw/
uv run pricecatcher-gates && uv run pricecatcher-clean && uv run pricecatcher-summarise
uv run pricecatcher-verify && uv run pricecatcher-publish
uv run pricecatcher-site --serve # build the website and preview it on localhost
```

The nightly job is [ops/daily.sh](ops/daily.sh). The MCP server has its own guide:
[mcp/README.md](mcp/README.md).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem privately, see
[SECURITY.md](SECURITY.md). Privacy: [PRIVACY.md](PRIVACY.md).

## Licence

- **Code:** [MIT](LICENSE).
- **Writing and translations:** the glossary (`glossary/`), docs (`docs/`), interface text
  (`site/strings.csv`) and the Markdown files are [CC BY 4.0](LICENSES/CC-BY-4.0.txt). Reuse them
  freely; credit "Harga Terbuka".
- **Other people's work keeps its own licence:**
  - Price data: PriceCatcher by KPDN, via data.gov.my, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  - CPI weights in `config/cpi_weights.csv`: DOSM (source in [config/README.md](config/README.md)).
  - Public Sans font: [SIL Open Font License](site/static/fonts/OFL.txt).
