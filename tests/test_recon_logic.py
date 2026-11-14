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


def page(url, body="", status=200, chain=None, content_type="text/html", location=None):
    headers = {"content-type": content_type}
    if location:
        headers["location"] = location
    return FetchedPage(
        url=url,
        status=status,
        headers=headers,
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
    assert counts["in_scope"] == 9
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


def test_robots_same_agent_groups_are_merged():
    text = (
        "User-agent: compendium-recon\nDisallow: /one\n\n"
        "User-agent: compendium-recon\nDisallow: /two\n\n"
        "User-agent: *\nDisallow: /\n"
    )
    rules = parse_robots(text, user_agent="compendium-recon/0.1")
    assert not rules.allowed("/one/x.html")
    assert not rules.allowed("/two/x.html")
    assert rules.allowed("/three/x.html")


def test_crawl_seed_matches_robots_against_path_and_query():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow: /blocked?x=1\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/", "<a href='/blocked?x=1'>blocked</a>"
            ),
            origin + "/blocked?x=1": page(origin + "/blocked?x=1", "<p>blocked</p>"),
        }
    )
    report = crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert origin + "/blocked?x=1" not in fetcher.calls
    assert report.counts["disallowed"] == 1


def test_crawl_seed_skips_default_sitemap_disallowed_by_robots():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow: /sitemap.xml\n",
                content_type="text/plain",
            ),
            origin + "/sitemap.xml": page(origin + "/sitemap.xml", "<urlset/>"),
            origin + "/": page(origin + "/", "<p>index</p>"),
        }
    )
    crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert origin + "/sitemap.xml" not in fetcher.calls


def test_collect_sitemap_urls_checks_child_sitemaps_against_robots():
    origin = "https://example.invalid"
    robots = parse_robots("User-agent: *\nDisallow: /secret.xml\n")
    fetcher = FakeFetcher(
        {
            origin + "/root.xml": page(
                origin + "/root.xml",
                "<sitemapindex><sitemap><loc>/secret.xml</loc></sitemap></sitemapindex>",
                content_type="application/xml",
            ),
            origin + "/secret.xml": page(
                origin + "/secret.xml",
                "<urlset><url><loc>/a.html</loc></url></urlset>",
                content_type="application/xml",
            ),
        }
    )
    scan = collect_sitemap_urls([origin + "/root.xml"], fetcher, robots=robots)
    assert origin + "/secret.xml" not in fetcher.calls
    assert scan.urls == ()


def test_collect_sitemap_urls_counts_malformed_and_html_200_as_errors():
    origin = "https://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/bad.xml": page(
                origin + "/bad.xml", "<urlset><url>", content_type="application/xml"
            ),
            origin + "/html.xml": page(
                origin + "/html.xml",
                "<html><body>error</body></html>",
                content_type="text/html",
            ),
        }
    )
    scan = collect_sitemap_urls(
        [origin + "/bad.xml", origin + "/html.xml"], fetcher
    )
    assert scan.errors == 2
    assert scan.urls == ()


def test_crawl_seed_resolves_rendered_links_against_rendered_final_url():
    origin = "http://example.invalid"
    static_fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/start": page(
                origin + "/start",
                "<div id='app'></div><script>render()</script>",
            ),
            origin + "/docs/page.html": page(
                origin + "/docs/page.html", "<p>rendered link target</p>"
            ),
        }
    )
    render_fetcher = FakeFetcher(
        {
            origin + "/start": page(
                origin + "/docs/index.html", "<a href='page.html'>page</a>"
            ),
        }
    )
    crawl_seed(
        "W99",
        origin + "/start",
        static_fetcher,
        rate_s=0,
        render_fetcher=render_fetcher,
    )
    assert origin + "/docs/page.html" in static_fetcher.calls
    assert origin + "/page.html" not in static_fetcher.calls


def test_crawl_seed_checks_each_redirect_hop_against_scope():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/start": page(
                origin + "/start", status=302, location="https://other.invalid/x"
            ),
        }
    )
    report = crawl_seed("W99", origin + "/start", fetcher, rate_s=0)
    assert "https://other.invalid/x" not in fetcher.calls
    assert report.counts["out_of_scope"] == 1


def test_crawl_seed_checks_each_redirect_hop_against_robots():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow: /private/\n",
                content_type="text/plain",
            ),
            origin + "/start": page(
                origin + "/start", status=302, location="/private/secret.html"
            ),
            origin + "/private/secret.html": page(
                origin + "/private/secret.html", "<p>secret</p>"
            ),
        }
    )
    report = crawl_seed("W99", origin + "/start", fetcher, rate_s=0)
    assert origin + "/private/secret.html" not in fetcher.calls
    assert report.counts["disallowed"] == 1


def test_crawl_seed_rate_limits_each_redirect_hop():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/start": page(
                origin + "/start", status=302, location="/mid"
            ),
            origin + "/mid": page(origin + "/mid", status=302, location="/final"),
            origin + "/final": page(origin + "/final", "<p>final</p>"),
        }
    )
    sleeps = []
    crawl_seed(
        "W99", origin + "/start", fetcher, rate_s=0.5, sleep=sleeps.append
    )
    assert origin + "/mid" in fetcher.calls
    assert origin + "/final" in fetcher.calls
    assert sleeps == [0.5] * (len(fetcher.calls) - 1)


def test_crawl_seed_marks_redirect_targets_seen_so_duplicates_are_counted():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/",
                "<a href='/start'>start</a><a href='/later'>later</a>",
            ),
            origin + "/start": page(
                origin + "/start", status=302, location="/target.html"
            ),
            origin + "/target.html": page(origin + "/target.html", "<p>target</p>"),
            origin + "/later": page(
                origin + "/later", "<a href='/target.html'>target</a>"
            ),
        }
    )
    report = crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert fetcher.calls.count(origin + "/target.html") == 1
    assert report.counts["duplicates"] == 1


def test_crawl_seed_extracts_links_from_rendered_dom():
    origin = "http://example.invalid"
    static_fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/",
                "<div id='app'></div><script>render()</script>",
            ),
            origin + "/rendered.html": page(
                origin + "/rendered.html", "<p>rendered page</p>"
            ),
        }
    )
    render_fetcher = FakeFetcher(
        {
            origin + "/": page(
                origin + "/",
                "<div id='app'><a href='/rendered.html'>rendered</a></div>",
            ),
            origin + "/rendered.html": page(
                origin + "/rendered.html", "<p>rendered page</p>"
            ),
        }
    )
    crawl_seed(
        "W99",
        origin + "/",
        static_fetcher,
        rate_s=0,
        render_fetcher=render_fetcher,
    )
    assert origin + "/rendered.html" in static_fetcher.calls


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


def test_crawl_seed_follows_bounded_robots_redirects():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt", status=302, location="/robots-alt.txt"
            ),
            origin + "/robots-alt.txt": page(
                origin + "/robots-alt.txt",
                "User-agent: *\nDisallow: /private/\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/", "<a href='/private/x.html'>x</a><a href='/ok.html'>ok</a>"
            ),
            origin + "/private/x.html": page(
                origin + "/private/x.html", "<p>private</p>"
            ),
            origin + "/ok.html": page(origin + "/ok.html", "<p>ok</p>"),
        }
    )
    report = crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert origin + "/private/x.html" not in fetcher.calls
    assert origin + "/ok.html" in fetcher.calls
    assert report.counts["disallowed"] == 1


def test_crawl_seed_treats_robots_4xx_as_allow_all():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt", status=404, content_type="text/plain"
            ),
            origin + "/": page(origin + "/", "<p>index</p>"),
        }
    )
    report = crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert origin + "/" in fetcher.calls
    assert report.counts["fetched"] == 1


def test_crawl_seed_fails_closed_on_robots_5xx():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt", status=500, content_type="text/plain"
            ),
            origin + "/": page(origin + "/", "<p>index</p>"),
        }
    )
    report = crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert origin + "/" not in fetcher.calls
    assert report.counts["fetched"] == 0


def test_crawl_seed_fails_closed_on_robots_network_error():
    origin = "http://example.invalid"

    class BrokenRobots(FakeFetcher):
        def fetch(self, url):
            if url == origin + "/robots.txt":
                self.calls.append(url)
                raise OSError("network down")
            return super().fetch(url)

    fetcher = BrokenRobots({origin + "/": page(origin + "/", "<p>index</p>")})
    report = crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert origin + "/" not in fetcher.calls
    assert report.counts["fetched"] == 0


def test_collect_sitemap_urls_skips_out_of_scope_child_and_counts_it():
    origin = "https://example.invalid"
    other = "https://other.invalid/child.xml"
    fetcher = FakeFetcher(
        {
            origin + "/root.xml": page(
                origin + "/root.xml",
                "<sitemapindex><sitemap><loc>/mid.xml</loc></sitemap>"
                f"<sitemap><loc>{other}</loc></sitemap></sitemapindex>",
                content_type="application/xml",
            ),
            origin + "/mid.xml": page(
                origin + "/mid.xml",
                "<urlset><url><loc>/a.html</loc></url></urlset>",
                content_type="application/xml",
            ),
            other: page(
                other,
                "<urlset><url><loc>https://other.invalid/z.html</loc></url></urlset>",
                content_type="application/xml",
            ),
        }
    )
    scan = collect_sitemap_urls(
        [origin + "/root.xml"], fetcher, seed_url=origin + "/"
    )
    assert other not in fetcher.calls
    assert scan.out_of_scope == 1
    assert scan.urls == (origin + "/a.html",)


def test_collect_sitemap_urls_follows_sitemap_redirects():
    origin = "https://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/root.xml": page(
                origin + "/root.xml", status=302, location="/moved.xml"
            ),
            origin + "/moved.xml": page(
                origin + "/moved.xml",
                "<urlset><url><loc>/a.html</loc></url></urlset>",
                content_type="application/xml",
            ),
        }
    )
    scan = collect_sitemap_urls(
        [origin + "/root.xml"], fetcher, seed_url=origin + "/"
    )
    assert origin + "/moved.xml" in fetcher.calls
    assert scan.urls == (origin + "/a.html",)


def test_collect_sitemap_urls_resolves_locs_against_redirected_sitemap_url():
    origin = "https://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/root.xml": page(
                origin + "/root.xml", status=302, location="/maps/index.xml"
            ),
            origin + "/maps/index.xml": page(
                origin + "/maps/index.xml",
                "<urlset><url><loc>child.xml</loc></url></urlset>",
                content_type="application/xml",
            ),
        }
    )
    scan = collect_sitemap_urls(
        [origin + "/root.xml"], fetcher, seed_url=origin + "/"
    )
    assert scan.urls == (origin + "/maps/child.xml",)


def test_collect_sitemap_urls_rejects_out_of_scope_redirect_target():
    origin = "https://example.invalid"
    target = "https://other.invalid/sitemap.xml"
    fetcher = FakeFetcher(
        {
            origin + "/root.xml": page(
                origin + "/root.xml", status=302, location=target
            ),
            target: page(
                target,
                "<urlset><url><loc>https://other.invalid/a.html</loc></url></urlset>",
                content_type="application/xml",
            ),
        }
    )
    scan = collect_sitemap_urls(
        [origin + "/root.xml"], fetcher, seed_url=origin + "/"
    )
    assert target not in fetcher.calls
    assert scan.out_of_scope == 1
    assert scan.urls == ()


def test_collect_sitemap_urls_rejects_disallowed_redirect_target():
    origin = "https://example.invalid"
    robots = parse_robots("User-agent: *\nDisallow: /secret.xml\n")
    fetcher = FakeFetcher(
        {
            origin + "/root.xml": page(
                origin + "/root.xml", status=302, location="/secret.xml"
            ),
            origin + "/secret.xml": page(
                origin + "/secret.xml",
                "<urlset><url><loc>/a.html</loc></url></urlset>",
                content_type="application/xml",
            ),
        }
    )
    scan = collect_sitemap_urls(
        [origin + "/root.xml"], fetcher, robots=robots, seed_url=origin + "/"
    )
    assert origin + "/secret.xml" not in fetcher.calls
    assert scan.disallowed == 1
    assert scan.urls == ()


def test_crawl_seed_does_not_refetch_redirect_target_already_fetched():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/",
                "<a href='/target.html'>target</a><a href='/start'>start</a>",
            ),
            origin + "/target.html": page(origin + "/target.html", "<p>target</p>"),
            origin + "/start": page(
                origin + "/start", status=302, location="/target.html"
            ),
        }
    )
    crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert fetcher.calls.count(origin + "/target.html") == 1


def test_crawl_seed_does_not_refetch_redirect_target_still_queued():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/",
                "<a href='/start'>start</a><a href='/target.html'>target</a>",
            ),
            origin + "/target.html": page(origin + "/target.html", "<p>target</p>"),
            origin + "/start": page(
                origin + "/start", status=302, location="/target.html"
            ),
        }
    )
    crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert fetcher.calls.count(origin + "/target.html") == 1


def test_crawl_seed_ignores_rendered_links_when_render_final_url_is_out_of_scope():
    origin = "http://example.invalid"
    static_fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/", "<div id='app'></div><script>render()</script>"
            ),
        }
    )
    render_fetcher = FakeFetcher(
        {
            origin + "/": page(
                "https://other.invalid/landing",
                "<a href='http://example.invalid/evil.html'>evil</a>",
            ),
        }
    )
    report = crawl_seed(
        "W99",
        origin + "/",
        static_fetcher,
        rate_s=0,
        render_fetcher=render_fetcher,
    )
    assert origin + "/evil.html" not in static_fetcher.calls
    assert report.counts["out_of_scope"] >= 1


def test_crawl_seed_ignores_rendered_links_when_render_final_url_is_login():
    origin = "http://example.invalid"
    static_fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow:\n",
                content_type="text/plain",
            ),
            origin + "/": page(
                origin + "/", "<div id='app'></div><script>render()</script>"
            ),
        }
    )
    render_fetcher = FakeFetcher(
        {
            origin + "/": page(
                origin + "/login",
                "<a href='http://example.invalid/evil.html'>evil</a>",
            ),
        }
    )
    report = crawl_seed(
        "W99",
        origin + "/",
        static_fetcher,
        rate_s=0,
        render_fetcher=render_fetcher,
    )
    assert origin + "/evil.html" not in static_fetcher.calls
    assert report.counts["login_only"] == 1


def test_crawl_seed_installs_request_policy_on_policy_aware_fetchers():
    origin = "http://example.invalid"

    class PolicyFetcher(FakeFetcher):
        def __init__(self, pages):
            super().__init__(pages)
            self.guard = None
            self.pace = None

        def set_request_policy(self, guard, pace=None):
            self.guard = guard
            self.pace = pace

    fetcher = PolicyFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt",
                "User-agent: *\nDisallow: /private/\n",
                content_type="text/plain",
            ),
            origin + "/": page(origin + "/", "<p>index</p>"),
        }
    )
    crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert fetcher.guard is not None
    assert fetcher.guard(origin + "/ok.html")
    assert not fetcher.guard(origin + "/private/x.html")
    assert not fetcher.guard("https://other.invalid/x.html")
    assert fetcher.pace is not None


def test_crawl_seed_fails_closed_on_robots_redirect_loop():
    origin = "http://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/robots.txt": page(
                origin + "/robots.txt", status=302, location="/robots-b.txt"
            ),
            origin + "/robots-b.txt": page(
                origin + "/robots-b.txt", status=302, location="/robots.txt"
            ),
            origin + "/": page(origin + "/", "<p>index</p>"),
        }
    )
    report = crawl_seed("W99", origin + "/", fetcher, rate_s=0)
    assert origin + "/" not in fetcher.calls
    assert report.counts["fetched"] == 0


def test_collect_sitemap_urls_stops_on_sitemap_redirect_loop():
    origin = "https://example.invalid"
    fetcher = FakeFetcher(
        {
            origin + "/root.xml": page(
                origin + "/root.xml", status=302, location="/mid.xml"
            ),
            origin + "/mid.xml": page(
                origin + "/mid.xml", status=302, location="/root.xml"
            ),
        }
    )
    scan = collect_sitemap_urls(
        [origin + "/root.xml"], fetcher, seed_url=origin + "/"
    )
    assert scan.errors == 1
    assert scan.urls == ()
