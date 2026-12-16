# Privacy

## Backup app ("pricecatcher-backup")

This project uses a Google sign-in app called **pricecatcher-backup** for one job: copying the project's own data files (public PriceCatcher price data from data.gov.my) from the maintainer's computer to the maintainer's own Google Drive, as a backup.

- **Who uses it:** only the project's maintainer. It isn't offered to anyone else.
- **What it can access:** only files it created itself (Google Drive scope `drive.file`). It can't see any other files in the Drive.
- **What it collects:** nothing about anyone. No personal data is collected, stored, sold or shared.
- **Where data goes:** only to the maintainer's own Google Drive.

## Website and MCP server

**Website** (https://harga-terbuka.pages.dev): no accounts, no forms, no ads, and no cookies. Your area, list, shops and light or dark choice are saved in your own browser and never sent to us. Page views are counted with Cloudflare Web Analytics, which shows totals (how many people opened each page, from which country, on what kind of device). It doesn't follow individual visitors or build profiles. The same note is on the website's Methods page.

**MCP server**: no accounts. It doesn't store your questions. To apply its rate limits it gives each connection a random session ID and counts requests per session ID and, for new connections, per IP address. Those counts are held briefly by Cloudflare's rate limiter and aren't kept by us. Request logging is off.

Cloudflare hosts both, and sees your IP address when you connect, as any web host does.

## Contact

Open an issue at https://github.com/ketoopat/pricecatcher-mcp/issues.
