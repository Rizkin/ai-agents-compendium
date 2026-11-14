from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable

from .recon import DEFAULT_USER_AGENT, FetchedPage

ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "text/plain;q=0.8,*/*;q=0.5"
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _decode(raw: bytes, headers) -> str:
    charset = "utf-8"
    content_type = headers.get("Content-Type", "") if headers else ""
    for part in content_type.split(";"):
        key, _, value = part.strip().partition("=")
        if key.lower() == "charset" and value:
            charset = value.strip()
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _headers(headers) -> dict[str, str]:
    return {key.lower(): value for key, value in (headers or {}).items()}


def _is_html(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in ("text/html", "application/xhtml+xml")


def _request_chain(response, start: str, final: str) -> tuple[str, ...]:
    chain: list[str] = []
    request = response.request if response is not None else None
    while request is not None:
        url = getattr(request, "url", None)
        if url:
            chain.append(url)
        request = getattr(request, "redirected_from", None)
    chain.reverse()
    if not chain or chain[0] != start:
        chain.insert(0, start)
    if final and chain[-1] != final:
        chain.append(final)
    return tuple(chain)


class StaticFetcher:
    """Plain HTTP fetcher; returns one response so the crawler owns redirects."""

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._timeout = timeout
        self._user_agent = user_agent
        self._opener = urllib.request.build_opener(_NoRedirect)

    def fetch(self, url: str) -> FetchedPage:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": self._user_agent,
                "Accept": ACCEPT,
                "Connection": "close",
            },
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                return FetchedPage(
                    url=response.geturl(),
                    status=response.status,
                    headers=_headers(response.headers),
                    body=_decode(response.read(), response.headers),
                    chain=(url,),
                )
        except urllib.error.HTTPError as exc:
            with exc:
                return FetchedPage(
                    url=url,
                    status=exc.code,
                    headers=_headers(exc.headers),
                    body=_decode(exc.read(), exc.headers),
                    chain=(url,),
                )
        except (urllib.error.URLError, OSError) as exc:
            raise OSError(str(exc)) from exc


class PlaywrightFetcher:
    """Rendered fetch adapter. Local only: never used in CI."""

    def __init__(
        self,
        *,
        timeout_ms: int = 20_000,
        wait_until: str = "networkidle",
        user_agent: str = DEFAULT_USER_AGENT,
        guard: Callable[[str], bool] | None = None,
        pace: Callable[[str], None] | None = None,
    ) -> None:
        self._timeout_ms = timeout_ms
        self._wait_until = wait_until
        self._user_agent = user_agent
        self._guard = guard
        self._pace = pace

    def set_request_policy(
        self,
        guard: Callable[[str], bool],
        pace: Callable[[str], None] | None = None,
    ) -> None:
        self._guard = guard
        self._pace = pace

    def reset_request_policy(self) -> None:
        self._guard = None
        self._pace = None

    def _route_request(self, route) -> None:
        url = route.request.url
        if self._guard is not None and not self._guard(url):
            route.abort()
            return
        if self._pace is not None:
            self._pace(url)
        route.continue_()

    def fetch(self, url: str) -> FetchedPage:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise OSError("playwright is not installed") from exc
        try:
            with sync_playwright() as driver:
                browser = driver.chromium.launch()
                try:
                    context = browser.new_context(user_agent=self._user_agent)
                    try:
                        if self._guard is not None or self._pace is not None:
                            context.route("**/*", self._route_request)
                        page = context.new_page()
                        response = page.goto(
                            url,
                            wait_until=self._wait_until,
                            timeout=self._timeout_ms,
                        )
                        final = page.url
                        headers = _headers(response.headers) if response else {}
                        if response is not None and not _is_html(
                            headers.get("content-type", "")
                        ):
                            body = _decode(response.body(), response.headers)
                        else:
                            body = page.content()
                        return FetchedPage(
                            url=final,
                            status=response.status if response else 0,
                            headers=headers,
                            body=body,
                            chain=_request_chain(response, url, final),
                        )
                    finally:
                        context.close()
                finally:
                    browser.close()
        except OSError:
            raise
        except Exception as exc:
            raise OSError(str(exc)) from exc
