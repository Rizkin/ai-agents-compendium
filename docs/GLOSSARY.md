# Glossary

Recon terms used by the C-05 crawl spike and the later crawler.

- **seed**: one starting URL for reconnaissance, identified by an id such as `W01`; the seed table is the CSV file `id,url` kept under `COMPENDIUM_DATA`, never in git.
- **in-scope**: same scheme and host (including port) as the seed, and a path under the seed's directory prefix; links outside it are counted as out-of-scope and not crawled.
- **robots allow/disallow**: the longest matching `Allow`/`Disallow` prefix in `robots.txt` decides whether a path may be fetched; an allow wins a length tie. A disallowed URL is counted and never requested.
- **sitemap urlset**: a sitemap document whose `<urlset>` lists page URLs.
- **sitemap index**: a sitemap document whose `<sitemapindex>` lists child sitemap URLs; the spike expands these recursively with a depth cap so a cyclic index cannot loop.
- **static fetch**: a plain HTTP request that reads the response body as served, without running JavaScript.
- **rendered fetch**: a browser fetch (Playwright, local only) that runs the page's JavaScript before reading the DOM.
- **JS-only page**: a page whose served HTML has little or no text but whose rendered DOM gains text; when no renderer is used the spike flags a script-bearing page with little static text.
- **login-only page**: a page that answers 401/403, redirects to a login/signin path, or serves a password input. The spike records it and never attempts a login or sends credentials.
- **redirect chain**: the ordered URLs followed from a requested URL to its final response; `hops` is the number of redirects in that chain.
- **duplicate URL**: a second or later occurrence of an already-seen normalized URL (fragment removed, host lowercased), from a seed, sitemap or link; counted and fetched once.
- **triage unit**: an estimate of GLM Lite triage load, counted as one unit per 25 in-scope pages (rounded up). The 25-page assumption is an ESTIMATE, not a measured batch size.
- **politeness rate**: the fixed minimum delay the CLI sleeps between HTTP requests, and the reason the spike never bursts a host.
