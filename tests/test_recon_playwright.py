import pytest

from recon_site_server import FixtureServer


@pytest.mark.local
def test_playwright_fetcher_renders_js_only_fixture_page():
    pytest.importorskip("playwright.sync_api")
    from compendium.recon_fetchers import PlaywrightFetcher

    with FixtureServer() as server:
        fetched = PlaywrightFetcher().fetch(server.url("/js-only.html"))
    assert "synthetic rendered content" in fetched.body
