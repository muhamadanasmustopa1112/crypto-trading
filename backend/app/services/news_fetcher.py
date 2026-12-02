from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List

import httpx

CRYPTO_RSS_FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
]

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(raw: str | None, max_len: int = 220) -> str:
    if not raw:
        return ""
    cleaned = _HTML_TAG_RE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def fetch_latest_crypto_news(max_items: int = 12) -> List[Dict[str, Any]]:
    """Fetch latest live crypto market headlines from public RSS feeds (no API key required)."""
    items: List[Dict[str, Any]] = []
    seen_titles: set[str] = set()

    with httpx.Client(timeout=8.0, follow_redirects=True, headers={"User-Agent": "CryptoSpotDesk/1.0"}) as client:
        for source, url in CRYPTO_RSS_FEEDS:
            try:
                resp = client.get(url)
                resp.raise_for_status()
                root = ET.fromstring(resp.text)
            except Exception:
                continue

            for entry in root.findall(".//item")[:8]:
                title = _clean_text(entry.findtext("title"), max_len=160)
                if not title:
                    continue
                norm = title.lower()
                if norm in seen_titles:
                    continue
                seen_titles.add(norm)
                items.append(
                    {
                        "source": source,
                        "title": title,
                        "link": (entry.findtext("link") or "").strip(),
                        "published": (entry.findtext("pubDate") or "").strip(),
                        "summary": _clean_text(entry.findtext("description"), max_len=200),
                    }
                )
                if len(items) >= max_items:
                    return items

    return items
