"""SSRF-guarded Web Fetch & Search Tools for Autonomous Documentation Lookup."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from html.parser import HTMLParser
from typing import Any, Dict, List
from urllib.parse import parse_qs, unquote, urlparse

import httpx


class _ReadableHTMLParser(HTMLParser):
    """Converts HTML into compact, LLM-friendly Markdown/text while stripping scripts & styles."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._chunks: List[str] = []
        self._in_link_href: str = ""

    def handle_starttag(self, tag: str, attrs: List[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t in {"h1", "h2", "h3", "h4"}:
            self._chunks.append(f"\n{'#' * int(t[1])} ")
        elif t in {"p", "div", "li", "tr", "br", "section"}:
            self._chunks.append("\n" + ("- " if t == "li" else ""))
        elif t == "a":
            attr_map = dict(attrs)
            self._in_link_href = attr_map.get("href") or ""

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if t == "a" and self._in_link_href:
            if self._in_link_href.startswith(("http://", "https://")):
                self._chunks.append(f" ({self._in_link_href})")
            self._in_link_href = ""
        elif t in {"h1", "h2", "h3", "h4", "p"}:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        text = " ".join(data.split())
        if text:
            self._chunks.append(text + " ")

    def get_text(self) -> str:
        raw = "".join(self._chunks)
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _assert_safe_public_url(url: str, allow_localhost: bool = False) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise PermissionError(f"Unsupported URL scheme '{parsed.scheme}' (only http/https allowed)")
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("URL is missing a hostname")

    if not allow_localhost:
        if host.lower() in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
            raise PermissionError(f"Blocked fetch to loopback host '{host}'")
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    raise PermissionError(f"Blocked fetch to private/internal IP {ip}")
        except socket.gaierror:
            pass
    return url.strip()


async def fetch_url_readable(url: str, max_chars: int = 12000, allow_localhost: bool = False) -> str:
    """Fetch a web page or JSON endpoint and convert HTML to clean readable text."""
    safe_url = _assert_safe_public_url(url, allow_localhost=allow_localhost)
    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers={"User-Agent": "TOWIU-Harness/1.2 (+https://pacylabs.xyz)"},
    ) as client:
        resp = await client.get(safe_url)
        resp.raise_for_status()
        ctype = (resp.headers.get("content-type") or "").lower()
        body = resp.text

    if "html" in ctype or body.lstrip().startswith("<!") or "<html" in body[:500].lower():
        parser = _ReadableHTMLParser()
        parser.feed(body)
        text = parser.get_text()
    else:
        text = body

    if len(text) > max_chars:
        return text[:max_chars] + f"\n\n[... truncated at {max_chars} chars]"
    return text or "(Empty response body)"


async def web_search_query(query: str, max_results: int = 5) -> str:
    """Search the web using Tavily (if TAVILY_API_KEY is set) or DuckDuckGo HTML."""
    q = (query or "").strip()
    if not q:
        return "Error: Search query cannot be empty."

    max_results = max(1, min(max_results, 10))
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    if tavily_key:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={"api_key": tavily_key, "query": q, "max_results": max_results},
                )
                if resp.status_code == 200:
                    results = resp.json().get("results", [])
                    if results:
                        lines = [
                            f"{i+1}. {r.get('title', 'Untitled')}\n   URL: {r.get('url', '')}\n   {str(r.get('content', ''))[:300]}"
                            for i, r in enumerate(results[:max_results])
                        ]
                        return "\n\n".join(lines)
        except Exception:
            pass

    # DuckDuckGo HTML endpoint fallback (zero API key required)
    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (compatible; TOWIU-Harness/1.2)"},
    ) as client:
        resp = await client.post("https://html.duckduckgo.com/html/", data={"q": q})
        resp.raise_for_status()
        html = resp.text

    results: List[Dict[str, str]] = []
    for m in re.finditer(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        html,
        re.DOTALL | re.IGNORECASE,
    ):
        raw_href = m.group(1)
        title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if "uddg=" in raw_href:
            qs = parse_qs(urlparse(raw_href).query)
            href = unquote(qs.get("uddg", [raw_href])[0])
        else:
            href = raw_href
        if title and href.startswith(("http://", "https://")):
            results.append({"title": title, "url": href})
        if len(results) >= max_results:
            break

    if not results:
        return f"No web search results found for: {q}"

    return "\n\n".join(f"{i+1}. {r['title']}\n   URL: {r['url']}" for i, r in enumerate(results))
