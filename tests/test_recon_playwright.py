import pytest

from recon_site_server import FixtureServer


@pytest.mark.local
def test_playwright_fetcher_renders_js_only_fixture_page():
    playwright_api = pytest.importorskip("playwright.sync_api")
    from compendium.recon_fetchers import PlaywrightFetcher

    with FixtureServer() as server:
        try:
            fetched = PlaywrightFetcher().fetch(server.url("/js-only.html"))
        except playwright_api.Error as exc:
            pytest.skip(f"chromium not installed: {exc}")
    assert "synthetic rendered content" in fetched.body
