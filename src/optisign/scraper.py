import hashlib
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup, Tag
from markdownify import markdownify as md

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

BASE_API_URL = (
    "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"
)
SEARCH_API_URL = (
    "https://support.optisigns.com/api/v2/help_center/articles/search.json"
)
DEFAULT_SEARCH_QUERIES = (
    "How do I add a YouTube video",
    "YouTube",
    "getting started",
)
DEFAULT_SEARCH_RESULTS_PER_QUERY = 5
OUTPUT_DIR = Path("articles")
MANIFEST_PATH = Path("manifest.json")

# Zendesk footers appended to many articles (ads / nav noise).
NOISE_HEADING_PATTERN = re.compile(
    r"^(related articles?|need help\??|that['’]s all!?|was this article helpful\??)$",
    re.IGNORECASE,
)
TRACKING_QUERY_PARAMS = {"ref", "utm_source", "utm_medium", "utm_campaign"}


def _request_json(url: str) -> dict:
    """GET a JSON endpoint with basic rate-limit / transient-error retries."""
    for attempt in range(5):
        response = requests.get(url, timeout=20)

        if response.status_code == 429:
            retry_after = int(response.headers.get("Retry-After", 5))
            logger.warning("Rate limited. Sleeping %s seconds...", retry_after)
            time.sleep(retry_after)
            continue

        if response.status_code >= 500 and attempt < 4:
            logger.warning("Server error %s. Retrying...", response.status_code)
            time.sleep(2 * (attempt + 1))
            continue

        response.raise_for_status()
        return response.json()

    raise RuntimeError(f"Failed to fetch {url} after retries")


def _add_article(
    item: dict, articles: list[dict], seen_ids: set[int]
) -> None:
    if not item.get("body") or item.get("draft") or item.get("promoted"):
        return
    article_id = item.get("id")
    if article_id in seen_ids:
        return
    seen_ids.add(article_id)
    articles.append(item)


def fetch_articles(
    limit: int = 40,
    queries: tuple[str, ...] | list[str] | None = DEFAULT_SEARCH_QUERIES,
    results_per_query: int = DEFAULT_SEARCH_RESULTS_PER_QUERY,
) -> list[dict]:
    """Fetch published articles from the Zendesk Help Center.

    Pulls the most recently updated articles from the list endpoint and tops
    them up with search hits for a few support queries so important evergreen
    articles (e.g. "How to Use YouTube with OptiSigns") are included.
    """
    articles: list[dict] = []
    seen_ids: set[int] = set()

    url = f"{BASE_API_URL}?per_page=100"
    while url and len(articles) < limit:
        data = _request_json(url)
        for item in data.get("articles", []):
            _add_article(item, articles, seen_ids)
            if len(articles) >= limit:
                break
        url = data.get("next_page")

    for query in queries or ():
        params = urlencode({"query": query, "per_page": results_per_query})
        data = _request_json(f"{SEARCH_API_URL}?{params}")
        for item in data.get("results", []):
            _add_article(item, articles, seen_ids)

    logger.info("Fetched %d published articles.", len(articles))
    return articles


def extract_slug(html_url: str, fallback_title: str) -> str:
    """Extract a clean filesystem-safe slug from the Zendesk article URL."""
    raw_slug = html_url.rstrip("/").split("/")[-1] if html_url else fallback_title
    clean_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_slug).strip("-").lower()
    return clean_slug or "untitled-article"


def github_slug(text: str) -> str:
    """Approximate GitHub-flavored Markdown heading slug for anchor links."""
    slug = text.strip().lower()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"\s+", "-", slug)
    return slug.strip("-")


def _compact_anchor(text: str) -> str:
    """Normalize heading/anchor text for fuzzy anchor matching."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _strip_tracking_params(href: str) -> str:
    """Drop tracking query params (e.g. ?ref=related) while keeping the URL."""
    if href.startswith("#"):
        return href
    parsed = urlparse(href)
    if not parsed.query:
        return href
    filtered = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    return urlunparse(parsed._replace(query=urlencode(filtered)))


def _clean_soup(soup: BeautifulSoup) -> None:
    """Remove non-content elements, repair TOC anchors, strip tracking links."""
    for tag in soup(["script", "style", "noscript", "iframe", "form"]):
        tag.decompose()

    # Remove empty named anchors used only as legacy jump targets.
    for anchor in soup.find_all("a"):
        if not anchor.get_text(strip=True) and not anchor.find("img"):
            anchor.decompose()
            continue
        href = anchor.get("href")
        if href:
            anchor["href"] = _strip_tracking_params(href)

    # Build heading slug map and rewrite broken Zendesk TOC anchors
    # (e.g. href="#WhatYouNeed" -> "#what-youll-need").
    headings = soup.find_all(re.compile(r"^h[1-6]$"))
    slug_by_id: dict[str, str] = {}
    slug_by_text: dict[str, str] = {}
    slug_by_compact: dict[str, str] = {}
    used_slugs: dict[str, int] = {}
    for heading in headings:
        text = heading.get_text(" ", strip=True)
        if not text:
            continue
        base_slug = github_slug(text)
        count = used_slugs.get(base_slug, 0)
        used_slugs[base_slug] = count + 1
        slug = base_slug if count == 0 else f"{base_slug}-{count}"
        slug_by_text[text.lower()] = slug
        slug_by_compact[_compact_anchor(text)] = slug
        if heading.get("id"):
            slug_by_id[str(heading["id"])] = slug

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"]
        link_text = anchor.get_text(" ", strip=True).lower()
        if href.startswith("#"):
            target = href[1:]
            if target in slug_by_id:
                anchor["href"] = f"#{slug_by_id[target]}"
            elif link_text in slug_by_text:
                anchor["href"] = f"#{slug_by_text[link_text]}"
            elif _compact_anchor(target) in slug_by_compact:
                anchor["href"] = f"#{slug_by_compact[_compact_anchor(target)]}"

    # Drop boilerplate footer sections (Related Articles, Need help?,
    # That's all!, etc.) up to the next heading.
    for heading in list(soup.find_all(re.compile(r"^h[1-6]$"))):
        if heading.parent is None:
            continue
        if not NOISE_HEADING_PATTERN.match(heading.get_text(" ", strip=True)):
            continue
        node = heading
        while node is not None:
            next_node = node.find_next_sibling()
            if isinstance(node, Tag) and node.name in {"h1", "h2", "h3", "h4", "h5", "h6"} and node is not heading:
                break
            if isinstance(node, Tag):
                node.decompose()
            node = next_node


def html_to_clean_markdown(title: str, html_url: str, body_html: str) -> str:
    """Clean article HTML and convert it to Markdown with citation metadata."""
    soup = BeautifulSoup(body_html, "html.parser")
    _clean_soup(soup)

    markdown_body = md(
        str(soup),
        heading_style="ATX",
        bullets="-",
        escape_asterisks=False,
        escape_underscores=False,
    )

    # Collapse excessive blank lines and trailing whitespace.
    markdown_body = re.sub(r"[ \t]+\n", "\n", markdown_body)
    markdown_body = re.sub(r"\n{3,}", "\n\n", markdown_body).strip()

    # Include Article URL at the top so the AI assistant can cite it easily.
    header = f"# {title.strip()}\n\nArticle URL: {html_url}\n\n---\n\n"
    return header + markdown_body + "\n"


def load_manifest() -> dict[str, dict]:
    if MANIFEST_PATH.exists():
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {}


def save_manifest(manifest: dict[str, dict]) -> None:
    tmp_path = MANIFEST_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(MANIFEST_PATH)


def scrape_and_save(
    limit: int = 40,
    queries: tuple[str, ...] | list[str] | None = DEFAULT_SEARCH_QUERIES,
) -> tuple[list[Path], dict[str, int]]:
    """Scrape articles, write only new/changed Markdown files, return delta."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest()
    stats = {"added": 0, "updated": 0, "skipped": 0}
    changed_files: list[Path] = []

    articles = fetch_articles(limit=limit, queries=queries)

    for article in articles:
        title = article.get("title", "Untitled")
        html_url = article.get("html_url", "")
        body_html = article.get("body", "")
        slug = extract_slug(html_url, title)

        markdown_content = html_to_clean_markdown(title, html_url, body_html)
        content_hash = hashlib.sha256(markdown_content.encode("utf-8")).hexdigest()

        file_path = OUTPUT_DIR / f"{slug}.md"
        previous = manifest.get(slug)

        if previous and previous.get("hash") == content_hash and file_path.exists():
            stats["skipped"] += 1
            continue

        file_path.write_text(markdown_content, encoding="utf-8")
        changed_files.append(file_path)

        if previous:
            stats["updated"] += 1
        else:
            stats["added"] += 1

        manifest[slug] = {
            "id": article.get("id"),
            "title": title,
            "url": html_url,
            "updated_at": article.get("updated_at"),
            "hash": content_hash,
            "file": str(file_path),
        }

    save_manifest(manifest)
    logger.info(
        "Scrape complete | added=%d updated=%d skipped=%d",
        stats["added"],
        stats["updated"],
        stats["skipped"],
    )
    return changed_files, stats


if __name__ == "__main__":
    scrape_and_save(limit=40)
