from __future__ import annotations

import urllib.error
import urllib.request
from urllib.parse import urljoin

from .recon import (
    DEFAULT_USER_AGENT,
    MAX_REDIRECT_HOPS,
    FetchedPage,
)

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


class StaticFetcher:
    """Plain HTTP fetcher; follows redirects manually to keep the chain."""

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        user_agent: str = DEFAULT_USER_AGENT,
        max_hops: int = MAX_REDIRECT_HOPS,
    ) -> None:
        self._timeout = timeout
        self._user_agent = user_agent
        self._max_hops = max_hops
        self._opener = urllib.request.build_opener(_NoRedirect)

    def fetch(self, url: str) -> FetchedPage:
        chain = [url]
        current = url
        for _ in range(self._max_hops + 1):
            request = urllib.request.Request(
                current,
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
                        chain=tuple(chain),
                    )
            except urllib.error.HTTPError as exc:
                location = exc.headers.get("Location") if exc.headers else None
                if 300 <= exc.code < 400 and location:
                    exc.close()
                    current = urljoin(current, location)
                    chain.append(current)
                    continue
                with exc:
                    return FetchedPage(
                        url=current,
                        status=exc.code,
                        headers=_headers(exc.headers),
                        body=_decode(exc.read(), exc.headers),
                        chain=tuple(chain),
                    )
            except (urllib.error.URLError, OSError) as exc:
                raise OSError(str(exc)) from exc
        raise OSError(f"too many redirects for {url}")


class PlaywrightFetcher:
    """Rendered fetch adapter. Local only: never used in CI."""

    def __init__(
        self,
        *,
        timeout_ms: int = 20_000,
        wait_until: str = "networkidle",
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._timeout_ms = timeout_ms
        self._wait_until = wait_until
        self._user_agent = user_agent

    def fetch(self, url: str) -> FetchedPage:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise OSError("playwright is not installed") from exc
        with sync_playwright() as driver:
            browser = driver.chromium.launch()
            try:
                page = browser.new_page(user_agent=self._user_agent)
                response = page.goto(
                    url,
                    wait_until=self._wait_until,
                    timeout=self._timeout_ms,
                )
                final = page.url
                chain = (url,) if final == url else (url, final)
                return FetchedPage(
                    url=final,
                    status=response.status if response else 0,
                    headers=_headers(response.headers) if response else {},
                    body=page.content(),
                    chain=chain,
                )
            finally:
                browser.close()
