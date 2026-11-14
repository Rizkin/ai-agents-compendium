import sys
import types

import pytest

from recon_site_server import FixtureServer


class _Request:
    def __init__(self, url, redirected_from=None):
        self.url = url
        self.redirected_from = redirected_from


class _Response:
    def __init__(self, url, *, status=200, headers=None, body=b"", request=None):
        self.url = url
        self.status = status
        self.headers = headers or {"content-type": "text/html"}
        self._body = body
        self.request = request or _Request(url)

    def body(self):
        return self._body


class _Page:
    def __init__(self, url, response, html="<html></html>", *, fail=None):
        self.url = url
        self._response = response
        self._html = html
        self._fail = fail

    def goto(self, *_args, **_kwargs):
        if self._fail:
            raise self._fail
        return self._response

    def content(self):
        return self._html


class _Browser:
    def __init__(self, page):
        self._page = page
        self.closed = False

    def new_page(self, **_kwargs):
        return self._page

    def close(self):
        self.closed = True


class _Chromium:
    def __init__(self, browser):
        self._browser = browser
        self._launch_error = getattr(browser, "launch_error", None)

    def launch(self):
        if self._launch_error:
            raise self._launch_error
        return self._browser


class _Driver:
    def __init__(self, browser):
        self.chromium = _Chromium(browser)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def install_fake_playwright(monkeypatch, browser):
    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.sync_playwright = lambda: _Driver(browser)
    package = types.ModuleType("playwright")
    package.sync_api = sync_api
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)


@pytest.mark.local
def test_playwright_fetcher_renders_js_only_fixture_page():
    pytest.importorskip("playwright.sync_api")
    from compendium.recon_fetchers import PlaywrightFetcher

    with FixtureServer() as server:
        try:
            fetched = PlaywrightFetcher().fetch(server.url("/js-only.html"))
        except OSError as exc:
            pytest.skip(f"chromium not installed: {exc}")
    assert "synthetic rendered content" in fetched.body


def test_playwright_fetch_converts_launch_failure_to_oserror(monkeypatch):
    from compendium.recon_fetchers import PlaywrightFetcher

    page = _Page("http://example.invalid/", _Response("http://example.invalid/"))
    browser = _Browser(page)
    browser.launch_error = RuntimeError("no chromium")
    install_fake_playwright(monkeypatch, browser)
    with pytest.raises(OSError):
        PlaywrightFetcher().fetch("http://example.invalid/")


def test_playwright_fetch_converts_navigation_failure_to_oserror(monkeypatch):
    from compendium.recon_fetchers import PlaywrightFetcher

    page = _Page(
        "http://example.invalid/",
        _Response("http://example.invalid/"),
        fail=RuntimeError("navigation failed"),
    )
    install_fake_playwright(monkeypatch, _Browser(page))
    with pytest.raises(OSError):
        PlaywrightFetcher().fetch("http://example.invalid/")


def test_playwright_fetch_keeps_non_html_response_body(monkeypatch):
    from compendium.recon_fetchers import PlaywrightFetcher

    url = "http://example.invalid/robots.txt"
    response = _Response(
        url,
        headers={"content-type": "text/plain; charset=utf-8"},
        body=b"User-agent: *\nDisallow:\n",
    )
    page = _Page(url, response, html="<html>rendered shell</html>")
    install_fake_playwright(monkeypatch, _Browser(page))
    fetched = PlaywrightFetcher().fetch(url)
    assert fetched.body == "User-agent: *\nDisallow:\n"


def test_playwright_fetch_records_every_redirect_hop(monkeypatch):
    from compendium.recon_fetchers import PlaywrightFetcher

    start = "http://example.invalid/start"
    mid = "http://example.invalid/mid"
    final = "http://example.invalid/final"
    request = _Request(start)
    request = _Request(mid, request)
    request = _Request(final, request)
    response = _Response(final, request=request)
    page = _Page(final, response)
    install_fake_playwright(monkeypatch, _Browser(page))
    fetched = PlaywrightFetcher().fetch(start)
    assert fetched.chain == (start, mid, final)
