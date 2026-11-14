from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from math import ceil
from time import sleep as default_sleep
from typing import Protocol
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree.ElementTree import ParseError, fromstring

DEFAULT_USER_AGENT = "compendium-recon/0.1"
DEFAULT_MAX_PAGES = 500
DEFAULT_SITEMAP_DEPTH = 3
MAX_REDIRECT_HOPS = 10
MIN_TEXT_CHARS = 40
MIN_RENDER_GAIN = 200
TRIAGE_PAGES_PER_UNIT = 25


@dataclass(frozen=True)
class FetchedPage:
    url: str
    status: int
    headers: Mapping[str, str]
    body: str
    chain: tuple[str, ...] = ()


class Fetcher(Protocol):
    def fetch(self, url: str) -> FetchedPage: ...


@dataclass(frozen=True)
class RobotsRules:
    rules: tuple[tuple[bool, str], ...] = ()
    sitemaps: tuple[str, ...] = ()
    deny_all: bool = False

    def allowed(self, path: str) -> bool:
        if self.deny_all:
            return False
        best_length = -1
        decision = True
        for allow, pattern in self.rules:
            if not pattern or not _robots_match(pattern, path):
                continue
            if len(pattern) > best_length or (len(pattern) == best_length and allow):
                best_length = len(pattern)
                decision = allow
        return decision


@dataclass(frozen=True)
class Sitemap:
    kind: str
    urls: tuple[str, ...] = ()
    children: tuple[str, ...] = ()


@dataclass(frozen=True)
class SitemapScan:
    urls: tuple[str, ...]
    visited: tuple[str, ...]
    errors: int
    out_of_scope: int = 0
    disallowed: int = 0


@dataclass(frozen=True)
class SeedReport:
    id: str
    url: str
    counts: dict
    redirects: tuple[dict, ...] = ()
    login_only_urls: tuple[str, ...] = ()
    js_only_urls: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "url": self.url,
            "counts": dict(self.counts),
            "redirects": [dict(item) for item in self.redirects],
            "login_only_urls": list(self.login_only_urls),
            "js_only_urls": list(self.js_only_urls),
        }


def _robots_match(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if char == "*" else re.escape(char) for char in body)
    regex = "^" + regex + ("$" if anchored else "")
    return re.match(regex, path) is not None


def _robots_target(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path or "/"
    return f"{path}?{parts.query}" if parts.query else path


def _robots_allowed(robots: RobotsRules | None, url: str) -> bool:
    return robots is None or robots.allowed(_robots_target(url))


def parse_robots(text: str, user_agent: str = DEFAULT_USER_AGENT) -> RobotsRules:
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    sitemaps: list[str] = []
    in_rules = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(value.lower())
        elif key in ("allow", "disallow") and agents:
            rules.append((key == "allow", value))
            in_rules = True
        elif key == "sitemap":
            sitemaps.append(value)
    if agents:
        groups.append((agents, rules))
    return RobotsRules(
        tuple(_select_group(groups, user_agent.lower())), tuple(sitemaps)
    )


def _select_group(
    groups: Sequence[tuple[list[str], list[tuple[bool, str]]]], user_agent: str
) -> list[tuple[bool, str]]:
    best_length = -1
    specific: list[tuple[bool, str]] = []
    fallback: list[tuple[bool, str]] = []
    for agents, rules in groups:
        for agent in agents:
            if agent == "*":
                fallback.extend(rules)
            elif agent and agent in user_agent:
                if len(agent) > best_length:
                    best_length = len(agent)
                    specific = list(rules)
                elif len(agent) == best_length:
                    specific.extend(rules)
    if best_length >= 0:
        return specific
    return fallback


def parse_sitemap(text: str, base_url: str) -> Sitemap:
    try:
        root = fromstring(text)
    except ParseError:
        return Sitemap("unknown")
    kind = _local_name(root.tag)
    if kind not in ("urlset", "sitemapindex"):
        return Sitemap("unknown")
    locs = [
        urljoin(base_url, element.text.strip())
        for element in root.iter()
        if _local_name(element.tag) == "loc" and element.text and element.text.strip()
    ]
    if kind == "urlset":
        return Sitemap("urlset", tuple(locs))
    return Sitemap("sitemapindex", children=tuple(locs))


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def collect_sitemap_urls(
    sitemap_urls: Sequence[str],
    fetcher: Fetcher,
    *,
    depth_cap: int = DEFAULT_SITEMAP_DEPTH,
    robots: RobotsRules | None = None,
    seed_url: str | None = None,
) -> SitemapScan:
    pages: list[str] = []
    visited: list[str] = []
    errors = 0
    out_of_scope = 0
    disallowed = 0
    normalized = [normalize_url(url) for url in sitemap_urls]
    scope_seed = (
        normalize_url(seed_url) if seed_url else (normalized[0] if normalized else "")
    )
    queue = [(url, 0) for url in normalized]
    while queue:
        url, depth = queue.pop(0)
        if url in visited or depth > depth_cap:
            continue
        visited.append(url)
        if not in_scope(url, scope_seed):
            out_of_scope += 1
            continue
        if not _robots_allowed(robots, url):
            disallowed += 1
            continue
        fetched, reason = _fetch_sitemap_document(
            url, fetcher, scope_seed, robots, visited
        )
        if fetched is None:
            if reason == "out_of_scope":
                out_of_scope += 1
            elif reason == "disallowed":
                disallowed += 1
            else:
                errors += 1
            continue
        document = parse_sitemap(fetched.body, _final_url(fetched, url))
        if document.kind == "unknown":
            errors += 1
            continue
        for page_url in document.urls:
            pages.append(normalize_url(page_url))
        if depth < depth_cap:
            for child in document.children:
                queue.append((normalize_url(child), depth + 1))
    return SitemapScan(tuple(pages), tuple(visited), errors, out_of_scope, disallowed)


def _fetch_sitemap_document(
    url: str,
    fetcher: Fetcher,
    seed: str,
    robots: RobotsRules | None,
    visited: list[str],
) -> tuple[FetchedPage | None, str | None]:
    current = url
    seen = [normalize_url(current)]
    for _ in range(MAX_REDIRECT_HOPS + 1):
        if not in_scope(current, seed):
            return None, "out_of_scope"
        if not _robots_allowed(robots, current):
            return None, "disallowed"
        normalized = normalize_url(current)
        if normalized not in visited:
            visited.append(normalized)
        try:
            page = fetcher.fetch(current)
        except OSError:
            return None, "error"
        location = _redirect_location(page)
        if location is None:
            if page.status >= 400 or page.status == 0:
                return None, "error"
            return page, None
        target = normalize_url(urljoin(current, location))
        if target in seen:
            return None, "error"
        seen.append(target)
        current = target
    return None, "error"


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, "")
    )


def scope_prefix(seed_url: str) -> str:
    path = urlsplit(seed_url).path or "/"
    if path.endswith("/"):
        return path
    return path.rsplit("/", 1)[0] + "/"


def in_scope(url: str, seed_url: str) -> bool:
    candidate = urlsplit(normalize_url(url))
    seed = urlsplit(normalize_url(seed_url))
    if (candidate.scheme, candidate.netloc) != (seed.scheme, seed.netloc):
        return False
    return (candidate.path or "/").startswith(scope_prefix(seed_url))


def origin_of(url: str) -> str:
    parts = urlsplit(normalize_url(url))
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def triage_units(pages: int) -> int:
    return ceil(pages / TRIAGE_PAGES_PER_UNIT)


class _HtmlProbe(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.has_script = False
        self.has_password = False
        self._text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "script":
            self.has_script = True
        if tag == "a" and attributes.get("href"):
            self.links.append(attributes["href"])
        if tag == "input" and (attributes.get("type") or "").lower() == "password":
            self.has_password = True

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self._text.append(data.strip())

    @property
    def text(self) -> str:
        return " ".join(self._text)


def probe_html(body: str) -> _HtmlProbe:
    probe = _HtmlProbe()
    probe.feed(body)
    probe.close()
    return probe


def needs_render(
    static_body: str,
    rendered_body: str | None = None,
    *,
    min_text: int = MIN_TEXT_CHARS,
    min_gain: int = MIN_RENDER_GAIN,
) -> bool:
    static = probe_html(static_body)
    if rendered_body is None:
        return static.has_script and len(static.text) < min_text
    rendered = probe_html(rendered_body)
    return (
        len(rendered.text) >= min_text
        and len(rendered.text) - len(static.text) >= min_gain
    )


class _RateLimiter:
    def __init__(self, rate_s: float, sleep: Callable[[float], None]) -> None:
        self._rate_s = rate_s
        self._sleep = sleep
        self._started = False

    def pause(self) -> None:
        if self._started and self._rate_s > 0:
            self._sleep(self._rate_s)
        self._started = True


class _RateLimitedFetcher:
    def __init__(self, fetcher: Fetcher, limiter: _RateLimiter) -> None:
        self._fetcher = fetcher
        self._limiter = limiter

    def fetch(self, url: str) -> FetchedPage:
        self._limiter.pause()
        return self._fetcher.fetch(url)


def is_login_only(fetched: FetchedPage, final_url: str | None = None) -> bool:
    if fetched.status in (401, 403):
        return True
    segments = [
        part
        for part in urlsplit(final_url or fetched.url).path.lower().split("/")
        if part
    ]
    if any(segment in ("login", "signin", "sign-in") for segment in segments):
        return True
    return probe_html(fetched.body).has_password


def _redirect_location(page: FetchedPage) -> str | None:
    if not 300 <= page.status < 400:
        return None
    for key in ("location", "Location"):
        location = page.headers.get(key)
        if location:
            return location
    return None


def fetch_robots(
    robots_url: str,
    fetcher: Fetcher,
    user_agent: str = DEFAULT_USER_AGENT,
) -> RobotsRules:
    current = robots_url
    seen: set[str] = set()
    for _ in range(MAX_REDIRECT_HOPS + 1):
        normalized = normalize_url(current)
        if normalized in seen:
            return RobotsRules(deny_all=True)
        seen.add(normalized)
        try:
            page = fetcher.fetch(current)
        except OSError:
            return RobotsRules(deny_all=True)
        if 300 <= page.status < 400:
            location = _redirect_location(page)
            if not location:
                return RobotsRules(deny_all=True)
            current = normalize_url(urljoin(current, location))
            continue
        if page.status >= 500 or page.status == 0:
            return RobotsRules(deny_all=True)
        if page.status >= 400:
            return parse_robots("", user_agent)
        return parse_robots(page.body, user_agent)
    return RobotsRules(deny_all=True)


def _final_url(page: FetchedPage, fallback: str) -> str:
    if page.chain:
        return normalize_url(page.chain[-1])
    return normalize_url(page.url or fallback)


def _resolve_page(
    url: str,
    fetcher: Fetcher,
    robots: RobotsRules,
    seed: str,
    counters: dict,
    fetched_urls: set[str],
) -> FetchedPage | None:
    chain = [normalize_url(url)]
    current = url
    for _ in range(MAX_REDIRECT_HOPS + 1):
        normalized_current = normalize_url(current)
        if normalized_current in fetched_urls:
            counters["duplicates"] += 1
            return None
        fetched_urls.add(normalized_current)
        try:
            page = fetcher.fetch(current)
        except OSError:
            return None
        if page.chain:
            for hop in page.chain:
                normalized = normalize_url(hop)
                if normalized not in chain:
                    chain.append(normalized)
                if in_scope(normalized, seed) and _robots_allowed(robots, normalized):
                    fetched_urls.add(normalized)
        elif normalize_url(page.url or current) != chain[-1]:
            chain[-1] = normalize_url(page.url or current)
        location = _redirect_location(page)
        if location is None:
            for hop in chain[1:]:
                if not in_scope(hop, seed):
                    counters["out_of_scope"] += 1
                    return None
                if not _robots_allowed(robots, hop):
                    counters["disallowed"] += 1
                    return None
            return replace(page, url=chain[-1], chain=tuple(chain))
        target = normalize_url(urljoin(current, location))
        if not in_scope(target, seed):
            counters["out_of_scope"] += 1
            return None
        if not _robots_allowed(robots, target):
            counters["disallowed"] += 1
            return None
        if target in chain:
            break
        chain.append(target)
        current = target
    return None


def crawl_seed(
    seed_id: str,
    seed_url: str,
    fetcher: Fetcher,
    *,
    rate_s: float = 0.0,
    max_pages: int = DEFAULT_MAX_PAGES,
    sitemap_depth: int = DEFAULT_SITEMAP_DEPTH,
    user_agent: str = DEFAULT_USER_AGENT,
    sleep: Callable[[float], None] = default_sleep,
    render_fetcher: Fetcher | None = None,
) -> SeedReport:
    seed = normalize_url(seed_url)
    limiter = _RateLimiter(rate_s, sleep)
    limited = _RateLimitedFetcher(fetcher, limiter)
    render_limited = (
        _RateLimitedFetcher(render_fetcher, limiter) if render_fetcher else None
    )
    origin = origin_of(seed)
    robots_url = origin + "/robots.txt"

    def pace(_url: str) -> None:
        limiter.pause()

    for candidate_fetcher in (fetcher, render_fetcher):
        reset = getattr(candidate_fetcher, "reset_request_policy", None)
        if reset is not None:
            reset()

    robots = fetch_robots(robots_url, limited, user_agent)

    def guard(url: str) -> bool:
        return in_scope(url, seed) and _robots_allowed(robots, url)

    for candidate_fetcher in (fetcher, render_fetcher):
        install = getattr(candidate_fetcher, "set_request_policy", None)
        if install is not None:
            install(guard, pace)

    sitemaps = [urljoin(robots_url, entry) for entry in robots.sitemaps]
    if not sitemaps:
        sitemaps = [origin + "/sitemap.xml"]
    scan = collect_sitemap_urls(
        sitemaps,
        limited,
        depth_cap=sitemap_depth,
        robots=robots,
        seed_url=seed,
    )

    candidates: list[str] = []
    seen: set[str] = set()
    fetched_urls: set[str] = set()
    counters = {
        "duplicates": 0,
        "out_of_scope": scan.out_of_scope,
        "disallowed": scan.disallowed,
    }

    def offer(url: str) -> None:
        normalized = normalize_url(url)
        if not in_scope(normalized, seed):
            counters["out_of_scope"] += 1
            return
        if normalized in seen:
            counters["duplicates"] += 1
            return
        seen.add(normalized)
        candidates.append(normalized)

    offer(seed)
    for url in scan.urls:
        offer(url)

    fetched = 0
    login_only = 0
    js_only = 0
    redirects: list[dict] = []
    redirect_hops = 0
    login_urls: list[str] = []
    js_urls: list[str] = []

    index = 0
    while index < len(candidates):
        url = candidates[index]
        index += 1
        if url in fetched_urls:
            counters["duplicates"] += 1
            continue
        if not _robots_allowed(robots, url):
            counters["disallowed"] += 1
            continue
        if fetched >= max_pages:
            break
        page = _resolve_page(url, limited, robots, seed, counters, fetched_urls)
        if page is None:
            continue
        fetched += 1
        chain = page.chain or (url,)
        for hop in chain[1:]:
            normalized = normalize_url(hop)
            if in_scope(normalized, seed) and _robots_allowed(robots, normalized):
                seen.add(normalized)
        if len(chain) > 1:
            redirects.append(
                {"from": chain[0], "to": chain[-1], "hops": len(chain) - 1}
            )
            redirect_hops += len(chain) - 1
        final_url = chain[-1]
        if is_login_only(page, final_url):
            login_only += 1
            login_urls.append(final_url)
            continue
        body = page.body
        link_base = final_url
        rendered_applied = False
        if render_limited is not None:
            try:
                rendered = render_limited.fetch(final_url)
            except OSError:
                rendered = None
            if rendered is not None:
                rendered_final = _final_url(rendered, final_url)
                if not in_scope(rendered_final, seed):
                    counters["out_of_scope"] += 1
                elif is_login_only(rendered, rendered_final):
                    login_only += 1
                    login_urls.append(rendered_final)
                    continue
                else:
                    body = rendered.body
                    link_base = rendered_final
                    rendered_applied = True
        wants_render = (
            needs_render(page.body, body)
            if rendered_applied
            else needs_render(page.body)
        )
        if wants_render:
            js_only += 1
            js_urls.append(final_url)
        for href in probe_html(body).links:
            linked = urljoin(link_base, href)
            if urlsplit(linked).scheme in ("http", "https"):
                offer(linked)

    counts = {
        "in_scope": len(seen),
        "fetched": fetched,
        "disallowed": counters["disallowed"],
        "login_only": login_only,
        "js_only": js_only,
        "duplicates": counters["duplicates"],
        "out_of_scope": counters["out_of_scope"],
        "redirect_chains": len(redirects),
        "redirect_hops": redirect_hops,
        "sitemap_errors": scan.errors,
        "triage_units": triage_units(len(seen)),
    }
    return SeedReport(
        id=seed_id,
        url=seed,
        counts=counts,
        redirects=tuple(redirects),
        login_only_urls=tuple(login_urls),
        js_only_urls=tuple(js_urls),
    )
