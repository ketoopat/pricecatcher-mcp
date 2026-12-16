# Contributing

Thanks for your interest. This is a one-person project, built in phases (see [PLAN.md](PLAN.md)),
so the best way to help is:

- **Wrong price, bad translation, or a bug?** Open an issue. Say which page or MCP tool, the area
  and item, and what you expected.
- **A code change?** Open an issue first so we can agree on it, then send a pull request.
  `main` only accepts pull requests whose tests pass (`uv run pytest`, and `npx tsc --noEmit`
  in `mcp/`).

A few rules the numbers rely on (details in [docs/data-contract.md](docs/data-contract.md)):

- One shop, one vote: medians are taken over shops, not over reports.
- Never mix different items in one median; trends compare the same shops.
- Fewer than 5 shops: show no number. 5 to 14 shops: low confidence.
- Outliers are flagged, never deleted.

**Translations:** Bahasa Melayu text is drafted with one shared glossary (`glossary/`) and style
guide (`glossary/style-bm.md`). To fix a translation, suggest a change to the glossary or style
guide rather than to a single page.

By contributing you agree that your code is released under the [MIT licence](LICENSE) and your
writing under [CC BY 4.0](LICENSES/CC-BY-4.0.txt), like the rest of the project.
