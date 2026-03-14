#!/usr/bin/env python3
"""
free_forum_digest.py

Weekly (or more frequent) digest generator for Free Free Forum.

Data sources:
- Website: https://www.freefreeforum.org
- YouTube: https://www.youtube.com/@FreeFreeForum (via RSS when channel_id is set)
- Mentions elsewhere: stubbed for future search API integration

State:
- Stored in data/free_forum_state.json
- Tracks last_run and lists of seen item IDs per source.

Output:
- Prints an email-friendly plain-text/Markdown-ish digest to stdout.
"""

import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any
import textwrap

import requests
from bs4 import BeautifulSoup
import xml.etree.ElementTree as ET
from send_email import send_email

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
STATE_PATH = DATA_DIR / "free_forum_state.json"

WEBSITE_URL = "https://www.freefreeforum.org"
EMAIL_RECIPIENT = "davidbaldwin1@verizon.net"

YOUTUBE_CHANNEL_HANDLE = "@FreeFreeForum"
# If you know the channel ID, set it here (e.g. "UC1234abcd...") to enable RSS.
YOUTUBE_CHANNEL_ID = "UCimEsFacMz1lz6m6_MFgnmg"  

# If you later add Instagram/TikTok/etc., just expand this list and add
# dedicated fetch_... functions.
MENTIONS_ENABLED = False  # toggle to True when you wire a search API

# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class DigestItem:
    id: str            # stable identifier (e.g., URL)
    title: str
    summary: str
    url: str
    source: str        # "website", "youtube", "mention"
    published_at: datetime | None = None


@dataclass
class Digest:
    website_items: List[DigestItem]
    youtube_items: List[DigestItem]
    mentions: List[DigestItem]


# ---------------------------------------------------------------------------
# State management
# ---------------------------------------------------------------------------

def load_state() -> Dict[str, Any]:
    if not STATE_PATH.exists():
        return {
            "last_run": None,
            "seen_ids": {
                "website": [],
                "youtube": [],
                "mention": [],
            },
        }
    with STATE_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state: Dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with STATE_PATH.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)


# ---------------------------------------------------------------------------
# Fetch helpers
# ---------------------------------------------------------------------------

def fetch_website_items() -> List[DigestItem]:
    """Fetch potential 'new posts' from the homepage.

    This is intentionally generic until we know the site structure.
    It:
    - fetches the homepage,
    - looks for <article> or prominent content links,
    - returns a list of DigestItem with URLs and titles.

    You can refine this later by targeting specific sections/classes.
    """
    try:
        resp = requests.get(WEBSITE_URL, timeout=15)
        resp.raise_for_status()
    except Exception as e:
        print(f"[WARN] Failed to fetch website: {e}", file=sys.stderr)
        return []

    soup = BeautifulSoup(resp.text, "html.parser")

    items: List[DigestItem] = []
    seen_urls: set[str] = set()

    # Strategy:
    # 1) Prefer <article> tags with <a> inside.
    # 2) Fallback to prominent <a> in main content.
    articles = soup.find_all("article")
    for art in articles:
        link = art.find("a", href=True)
        if not link:
            continue
        url = link["href"]
        if not url.startswith("http"):
            url = WEBSITE_URL.rstrip("/") + "/" + url.lstrip("/")
        if url in seen_urls:
            continue
        seen_urls.add(url)
        title = link.get_text(strip=True) or url
        summary = art.get_text(" ", strip=True)
        summary = " ".join(summary.split())
        if len(summary) > 220:
            summary = summary[:217] + "..."
        items.append(
            DigestItem(
                id=url,
                title=title,
                summary=summary,
                url=url,
                source="website",
                published_at=None,
            )
        )

    # Fallback if nothing found in <article>:
    if not items:
        main_links = soup.select("main a[href]") or soup.select("a[href]")
        for link in main_links[:20]:
            url = link["href"]
            if not url or url.startswith("#"):
                continue
            if not url.startswith("http"):
                url = WEBSITE_URL.rstrip("/") + "/" + url.lstrip("/")
            if url in seen_urls:
                continue
            seen_urls.add(url)
            title = link.get_text(strip=True) or url
            items.append(
                DigestItem(
                    id=url,
                    title=title,
                    summary="",
                    url=url,
                    source="website",
                    published_at=None,
                )
            )

    return items


def fetch_youtube_items() -> List[DigestItem]:
    """Fetch recent videos via YouTube RSS if channel ID is configured."""
    if not YOUTUBE_CHANNEL_ID:
        # No channel ID yet; skip YouTube without failing the whole digest.
        return []

    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={YOUTUBE_CHANNEL_ID}"
    try:
        resp = requests.get(feed_url, timeout=15)
        resp.raise_for_status()
    except Exception as e:
        print(f"[WARN] Failed to fetch YouTube RSS: {e}", file=sys.stderr)
        return []

    items: List[DigestItem] = []
    try:
        root = ET.fromstring(resp.text)
    except Exception as e:
        print(f"[WARN] Failed to parse YouTube RSS XML: {e}", file=sys.stderr)
        return []

    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015",
        "media": "http://search.yahoo.com/mrss/",
    }

    for entry in root.findall("atom:entry", ns):
        video_id_el = entry.find("yt:videoId", ns)
        title_el = entry.find("atom:title", ns)
        link_el = entry.find("atom:link", ns)
        published_el = entry.find("atom:published", ns)

        if video_id_el is None or title_el is None:
            continue

        video_id = video_id_el.text.strip()
        title = title_el.text.strip()
        url = f"https://www.youtube.com/watch?v={video_id}"
        published_at = None
        if published_el is not None and published_el.text:
            try:
                published_at = datetime.fromisoformat(
                    published_el.text.replace("Z", "+00:00")
                )
            except ValueError:
                published_at = None

        summary = ""
        media_group = entry.find("media:group", ns)
        if media_group is not None:
            desc_el = media_group.find("media:description", ns)
            if desc_el is not None and desc_el.text:
                summary = " ".join(desc_el.text.split())
                if len(summary) > 220:
                    summary = summary[:217] + "..."

        items.append(
            DigestItem(
                id=video_id,
                title=title,
                summary=summary,
                url=url,
                source="youtube",
                published_at=published_at,
            )
        )

    return items


def fetch_mentions_elsewhere() -> List[DigestItem]:
    """Stub for 'mentions elsewhere' (blogs, other YouTube channels, etc.).

    For now this returns an empty list until a search API is configured.
    Later you could:
    - wire in a Google CSE / Bing / other search API,
    - search for \"Free Free Forum\" and related queries,
    - filter out your own domains,
    - and construct DigestItem entries for each result.
    """
    if not MENTIONS_ENABLED:
        return []
    # Placeholder for future implementation.
    return []


# ---------------------------------------------------------------------------
# Digest computation
# ---------------------------------------------------------------------------

def compute_new_items(
    all_items: List[DigestItem], seen_ids: List[str], source: str
) -> List[DigestItem]:
    """Return only items whose id is not in seen_ids."""
    seen_set = set(seen_ids)
    new_items = [item for item in all_items if item.id not in seen_set]
    return new_items


def update_seen_ids(seen_ids: List[str], all_items: List[DigestItem]) -> List[str]:
    """Return updated list of seen IDs based on all_items."""
    known = set(seen_ids)
    for item in all_items:
        if item.id not in known:
            known.add(item.id)
    return sorted(known)


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

def format_item_line(item: DigestItem) -> str:
    """Format a single item as: - Title – summary (URL)"""
    title = item.title.strip()
    summary = item.summary.strip()
    url = item.url.strip()

    if summary:
        text = f"- {title} – {summary} ({url})"
    else:
        text = f"- {title} ({url})"

    # Wrap nicely to ~78 columns with indentation after bullet.
    return textwrap.fill(text, width=78, subsequent_indent="  ")


def generate_email(
    digest: Digest, last_run: datetime | None, now: datetime
) -> tuple[str, str, str]:
    """Generate the email subject, text body, and HTML body."""
    date_str = now.astimezone(timezone.utc).strftime("%Y-%m-%d")
    subject = f"Free Free Forum – Digest ({date_str})"

    if last_run is None:
        intro_text = (
            "Hi,\n\n"
            "This is your Free Free Forum digest. This edition treats all "
            "currently visible items as 'new' because there is no prior state.\n"
        )
    else:
        since_str = last_run.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        intro_text = (
            "Hi,\n\n"
            f"Here’s what’s new from Free Free Forum since the last update "
            f"({since_str}):\n"
        )

    text_sections: list[str] = []
    html_sections: list[str] = []

    # Website section
    if digest.website_items:
        text_lines = ["New posts / announcements / events / publications:"]
        text_lines.extend(format_item_line(item) for item in digest.website_items)
        text_sections.append("\n".join(text_lines))

        html_lines = [
            "<h2>New posts / announcements / events / publications</h2>",
            "<ul>",
        ]
        for item in digest.website_items:
            title = item.title.strip()
            summary = item.summary.strip()
            url = item.url.strip()
            if summary:
                html_lines.append(
                    f"<li><a href=\"{url}\">{title}</a> – {summary}</li>"
                )
            else:
                html_lines.append(f"<li><a href=\"{url}\">{title}</a></li>")
        html_lines.append("</ul>")
        html_sections.append("\n".join(html_lines))

    # YouTube section
    if digest.youtube_items:
        text_lines = ["New videos / talks / interviews:"]
        text_lines.extend(format_item_line(item) for item in digest.youtube_items)
        text_sections.append("\n".join(text_lines))

        html_lines = [
            "<h2>New videos / talks / interviews</h2>",
            "<ul>",
        ]
        for item in digest.youtube_items:
            title = item.title.strip()
            summary = item.summary.strip()
            url = item.url.strip()
            if summary:
                html_lines.append(
                    f"<li><a href=\"{url}\">{title}</a> – {summary}</li>"
                )
            else:
                html_lines.append(f"<li><a href=\"{url}\">{title}</a></li>")
        html_lines.append("</ul>")
        html_sections.append("\n".join(html_lines))

    # Mentions elsewhere
    if digest.mentions:
        text_lines = ["Mentions elsewhere:"]
        text_lines.extend(format_item_line(item) for item in digest.mentions)
        text_sections.append("\n".join(text_lines))

        html_lines = [
            "<h2>Mentions elsewhere</h2>",
            "<ul>",
        ]
        for item in digest.mentions:
            title = item.title.strip()
            summary = item.summary.strip()
            url = item.url.strip()
            if summary:
                html_lines.append(
                    f"<li><a href=\"{url}\">{title}</a> – {summary}</li>"
                )
            else:
                html_lines.append(f"<li><a href=\"{url}\">{title}</a></li>")
        html_lines.append("</ul>")
        html_sections.append("\n".join(html_lines))

    if not text_sections:
        text_sections.append("No new items found since the last update.")
        html_sections.append("<p>No new items found since the last update.</p>")

    text_body = (
        intro_text
        + "\n\n"
        + "\n\n\n".join(text_sections)
        + "\n\nBest,\nFree Free Forum Digest\n"
    )

    html_body = (
        "<html><body>"
        f"<p>{intro_text.replace(chr(10), '<br>')}</p>"
        + "".join(html_sections)
        + "<p>Best,<br>Free Free Forum Digest</p>"
        "</body></html>"
    )

    return subject, text_body, html_body


# ---------------------------------------------------------------------------
# Main entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    now = datetime.now(timezone.utc)
    state = load_state()
    last_run = None
    if state.get("last_run"):
        try:
            last_run = datetime.fromisoformat(state["last_run"])
        except ValueError:
            last_run = None

    # Fetch all sources
    website_all = fetch_website_items()
    youtube_all = fetch_youtube_items()
    mentions_all = fetch_mentions_elsewhere()

    seen_ids = state.get("seen_ids", {"website": [], "youtube": [], "mention": []})

    website_new = compute_new_items(website_all, seen_ids.get("website", []), "website")
    youtube_new = compute_new_items(youtube_all, seen_ids.get("youtube", []), "youtube")
    mentions_new = compute_new_items(mentions_all, seen_ids.get("mention", []), "mention")

    digest = Digest(
        website_items=website_new,
        youtube_items=youtube_new,
        mentions=mentions_new,
    )

    # Update state
    state["last_run"] = now.isoformat()
    state["seen_ids"] = {
        "website": update_seen_ids(seen_ids.get("website", []), website_all),
        "youtube": update_seen_ids(seen_ids.get("youtube", []), youtube_all),
        "mention": update_seen_ids(seen_ids.get("mention", []), mentions_all),
    }
    save_state(state)

    # Generate email and send it
    subject, text_body, html_body = generate_email(digest, last_run, now)

    to_address = EMAIL_RECIPIENT
    

    send_email(
        to_address=to_address,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())