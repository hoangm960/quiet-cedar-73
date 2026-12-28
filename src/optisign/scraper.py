import hashlib
import json
import logging
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify as md

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

BASE_API_URL = (
    "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"
)
OUTPUT_DIR = Path("articles")
MANIFEST_PATH = Path("manifest.json")


def fetch_articles(limit: int = 40) -> list[dict]:
    """Fetch published articles from the OptiSigns Zendesk Help Center API."""
    articles: list[dict] = []
    url = f"{BASE_API_URL}?per_page=100"

    while url and len(articles) < limit:
        response = requests.get(url, timeout=15)

        # Handle Zendesk rate limiting gracefully
        if response.status_code == 429:
            retry_after = int(response.headers.get("Retry-After", 5))
            logger.warning("Rate limited. Sleeping %s seconds...", retry_after)
            time.sleep(retry_after)
            continue

        response.raise_for_status()
        data = response.json()

        for item in data.get("articles", []):
            if item.get("draft") or not item.get("body"):
                continue
            articles.append(item)
            if len(articles) >= limit:
                break

        url = data.get("next_page")

    logger.info("Fetched %d published articles.", len(articles))
    return articles


def extract_slug(html_url: str, fallback_title: str) -> str:
    """Extract a clean filesystem-safe slug from the Zendesk article URL."""
    raw_slug = html_url.rstrip("/").split("/")[-1] if html_url else fallback_title
    clean_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw_slug).strip("-").lower()
    return clean_slug or "untitled-article"


def html_to_clean_markdown(title: str, html_url: str, body_html: str) -> str:
    """Clean article HTML and convert it to Markdown with citation metadata."""
    soup = BeautifulSoup(body_html, "html.parser")

    # Remove non-content elements if any exist inside the article body
    for tag in soup(["script", "style", "noscript", "iframe"]):
        tag.decompose()

    # Convert to Markdown while preserving headings, code blocks, and links
    markdown_body = md(
        str(soup),
        heading_style="ATX",
        code_language="",
        strip=["img"],  # Optional: drop images if you only want text/links
    )

    # Collapse excessive blank lines
    markdown_body = re.sub(r"\n{3,}", "\n\n", markdown_body).strip()

    # Include Article URL at the top so the AI assistant can cite it easily
    header = f"# {title.strip()}\n\nArticle URL: {html_url}\n\n---\n\n"
    return header + markdown_body + "\n"


def load_manifest() -> dict[str, dict]:
    if MANIFEST_PATH.exists():
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {}


def save_manifest(manifest: dict[str, dict]) -> None:
    MANIFEST_PATH.write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def scrape_and_save(limit: int = 40) -> tuple[list[Path], dict[str, int]]:
    """Scrape articles, write only new/changed Markdown files, and return delta."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest()
    stats = {"added": 0, "updated": 0, "skipped": 0}
    changed_files: list[Path] = []

    articles = fetch_articles(limit=limit)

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
