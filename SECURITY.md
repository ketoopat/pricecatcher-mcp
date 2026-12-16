# Security

## Reporting a problem

Please don't open a public issue for a security problem. Report it privately instead:
on GitHub, open the **Security** tab of this repository and choose **Report a vulnerability**.

Useful things to include: what you found, where (website, MCP server or pipeline), and the steps
to see it. I aim to reply within a week.

## What's in scope

- The website: https://harga-terbuka.pages.dev
- The MCP server: https://harga-terbuka-mcp.akardata-site.workers.dev/mcp
- The code in this repository

Both online services are read-only and serve public data. There are no accounts and no personal
data to steal, so the most useful reports are about things like code running on the website,
wrong numbers that could mislead people, a way around the MCP rate limits, or a leaked secret.

Please don't run load tests or floods against the online services: they run on free plans and
would stop for everyone.
