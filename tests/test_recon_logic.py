import pytest

from compendium.recon import (
    FetchedPage,
    collect_sitemap_urls,
    crawl_seed,
    in_scope,
    needs_render,
    normalize_url,
    parse_robots,
    parse_sitemap,
    triage_units,
)


class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def fetch(self, url):
        self.calls.append(url)
        if url not in self.pages:
            return FetchedPage(url=url, status=404, headers={}, body="", chain=(url,))
        return self.pages[url]


def page(url, body="", status=200, chain=None, content_type="text/html"):
    return FetchedPage(
        url=url,
        status=status,
        headers={"content-type": content_type},
        body=body,
        chain=(url,) if chain is None else chain,
    )


def base_site():
    origin = "http://example.invalid"
    return {
        origin + "/robots.txt": page(
            origin + "/robots.txt",
            "User-agent: *\nDisallow: /private/\nSitemap: /sitemap.xml\n",
            content_type="text/plain",
        ),
        origin + "/sitemap.xml": page(
            origin + "/sitemap.xml",
            "<?xml version='1.0'?><urlset>"
            "<url><loc>/</loc></url>"
            "<url><loc>/a.html</loc></url>"
            "<url><loc>/login.html</loc></url>"
            "<url><loc>/js.html</loc></url>"
            "<url><loc>/private/x.html</loc></url>"
            "<url><loc>/a.html</loc></url>"
            "<url><loc>/go</loc></url>"
            "</urlset>",
            content_type="application/xml",
        ),
        origin + "/": page(
            origin + "/",
            "<p>index</p><a href='/a.html'>a</a><a href='/b.html'>b</a>"
            "<a href='/private/x.html'>x</a>"
            "<a href='https://other.invalid/z'>z</a>",
        ),
        origin + "/a.html": page(origin + "/a.html", "<p>synthetic page a</p>"),
        origin + "/b.html": page(origin + "/b.html", "<p>synthetic page b</p>"),
        origin + "/login.html": page(
            origin + "/login.html", "<form><input type='password'></form>"
        ),
        origin + "/js.html": page(
            origin + "/js.html",
            "<div id='app'></div><script>document.querySelector('#app')</script>",
        ),
        origin + "/go": page(
            origin + "/go",
            "<p>synthetic redirect target</p>",
            chain=(origin + "/go", origin + "/mid", origin + "/done.html"),
        ),
        origin + "/done.html": page(origin + "/done.html", "<p>done</p>"),
    }


def test_normalize_url_strips_fragment_and_lowercases_host():
    assert (
        normalize_url("HTTP://Example.INVALID/a.html?x=1#part")
        == "http://example.invalid/a.html?x=1"
    )


def test_in_scope_requires_same_origin_and_path_prefix():
    seed = "http://example.invalid/docs/start.html"
    assert in_scope("http://example.invalid/docs/page.html", seed)
    assert in_scope("http://example.invalid/docs/deep/page.html", seed)
    assert not in_scope("http://example.invalid/other.html", seed)
    assert not in_scope("http://other.invalid/docs/page.html", seed)
    assert not in_scope("https://example.invalid/docs/page.html", seed)


def test_robots_longest_match_wins_and_allow_breaks_ties():
    rules = parse_robots(
        "User-agent: *\n"
        "Disallow: /private/\n"
        "Allow: /private/public/\n"
        "Sitemap: /sitemap.xml\n"
    )
    assert not rules.allowed("/private/secret.html")
    assert rules.allowed("/private/public/a.html")
    assert rules.allowed("/index.html")
    assert rules.sitemaps == ("/sitemap.xml",)


def test_robots_specific_user_agent_group_wins_over_star():
    text = (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: compendium-recon\nDisallow: /nope\n"
    )
    rules = parse_robots(text, user_agent="compendium-recon/0.1")
    assert rules.allowed("/page.html")
    assert not rules.allowed("/nope/x.html")


def test_parse_sitemap_urlset_resolves_relative_and_absolute_locs():
    doc = parse_sitemap(
        "<?xml version='1.0'?><urlset>"
        "<url><loc>/a.html</loc></url>"
        "<url><loc>https://example.invalid/b.html</loc></url>"
        "</urlset>",
        base_url="https://example.invalid/sitemap.xml",
    )
    assert doc.kind == "urlset"
    assert doc.urls == (
        "https://example.invalid/a.html",
        "https://example.invalid/b.html",
    )
    assert doc.children == ()


def test_parse_sitemap_index_exposes_child_sitemaps():
    doc = parse_sitemap(
        "<?xml version='1.0'?><sitemapindex>"
        "<sitemap><loc>/one.xml</loc></sitemap>"
        "<sitemap><loc>/two.xml</loc></sitemap>"
        "</sitemapindex>",
        base_url="https://example.invalid/sitemap.xml",
    )
    assert doc.kind == "sitemapindex"
    assert doc.urls == ()
    assert doc.children == (
        "https://example.invalid/one.xml",
        "https://example.invalid/two.xml",
    )


def test_collect_sitemap_urls_is_recursive_and_depth_capped():
    origin = "https://example.invalid"
    docs = {
        origin + "/root.xml": "<sitemapindex><sitemap><loc>/mid.xml</loc></sitemap></sitemapindex>",
        origin + "/mid.xml": "<sitemapindex><sitemap><loc>/leaf.xml</loc></sitemap></sitemapindex>",
        origin + "/leaf.xml": "<urlset><url><loc>/a.html</loc></url></urlset>",
    }
    fetcher = FakeFetcher(
        {
            url: page(url, body, content_type="application/xml")
            for url, body in docs.items()
        }
    )
    shallow = collect_sitemap_urls([origin + "/root.xml"], fetcher, depth_cap=1)
    deep = collect_sitemap_urls([origin + "/root.xml"], fetcher, depth_cap=3)
    assert shallow.urls == ()
    assert deep.urls == (origin + "/a.html",)


def test_render_comparison_flags_pages_that_gain_text_only_when_rendered():
    static_page = "<p>synthetic static text long enough to be a real fixture page</p>"
    shell = "<div id='app'></div><script>document.querySelector('#app')</script>"
    rendered = "<p>" + ("synthetic rendered text " * 20) + "</p>"
    assert not needs_render(static_page)
    assert needs_render(shell)
    assert needs_render(shell, rendered)
    assert not needs_render(static_page, static_page)


def test_triage_units_rounds_up_at_twenty_five_pages():
    assert triage_units(0) == 0
    assert triage_units(1) == 1
    assert triage_units(25) == 1
    assert triage_units(26) == 2


def test_crawl_seed_counts_scope_robots_login_js_duplicates_and_redirects():
    fetcher = FakeFetcher(base_site())
    report = crawl_seed("W99", "http://example.invalid/", fetcher, rate_s=0)
    counts = report.counts
    assert counts["in_scope"] == 7
    assert counts["fetched"] == 6
    assert counts["disallowed"] == 1
    assert counts["login_only"] == 1
    assert counts["js_only"] == 1
    assert counts["duplicates"] == 4
    assert counts["out_of_scope"] == 1
    assert counts["redirect_chains"] == 1
    assert counts["redirect_hops"] == 2
    assert counts["triage_units"] == 1
    assert report.redirects[0]["to"] == "http://example.invalid/done.html"
    assert report.redirects[0]["hops"] == 2


def test_crawl_seed_never_fetches_disallowed_or_login_pages_twice():
    fetcher = FakeFetcher(base_site())
    crawl_seed("W99", "http://example.invalid/", fetcher, rate_s=0)
    assert "http://example.invalid/private/x.html" not in fetcher.calls
    assert fetcher.calls.count("http://example.invalid/login.html") == 1


def test_crawl_seed_sleeps_between_requests_at_fixed_rate():
    fetcher = FakeFetcher(base_site())
    sleeps = []
    crawl_seed(
        "W99",
        "http://example.invalid/",
        fetcher,
        rate_s=0.5,
        sleep=sleeps.append,
    )
    assert sleeps == [0.5] * (len(fetcher.calls) - 1)


@pytest.mark.parametrize("status", [401, 403])
def test_login_only_detected_from_http_status(status):
    fetcher = FakeFetcher(
        {
            "http://example.invalid/robots.txt": page(
                "http://example.invalid/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            "http://example.invalid/": page(
                "http://example.invalid/", "", status=status
            ),
        }
    )
    report = crawl_seed("W99", "http://example.invalid/", fetcher, rate_s=0)
    assert report.counts["login_only"] == 1
    assert report.counts["fetched"] == 1
