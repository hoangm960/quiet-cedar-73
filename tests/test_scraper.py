import json

from optisign import scraper


SAMPLE_HTML = """
<h3>In this article</h3>
<ul><li><a href="#WhatYouNeed">What You'll Need</a></li></ul>
<h2 id="h_abc">What You'll Need</h2>
<p>Example request:</p>
<pre><code>curl -X POST "https://example.com"
  -d '{"a": 1}'</code></pre>
<figure><img src="https://support.optisigns.com/hc/article_attachments/1" alt="screenshot"></figure>
<p><a href="/hc/en-us/articles/123-Help">Relative guide</a></p>
<p><a href="https://support.optisigns.com/hc/en-us/articles/999?ref=related">Linked</a></p>
<hr>
<p><a name="RelatedArticles"></a></p>
<h2>Related Articles</h2>
<ul><li><a href="https://x.test/?ref=related">Spam</a></li></ul>
<h3>That's all!</h3>
<p>Marketing footer</p>
"""


def test_clean_markdown_removes_nav_noise_keeps_content():
    md = scraper.html_to_clean_markdown(
        "Test Article", "https://support.optisigns.com/hc/en-us/articles/1", SAMPLE_HTML
    )

    assert "# Test Article" in md
    assert "Article URL: https://support.optisigns.com/hc/en-us/articles/1" in md
    assert "## What You'll Need" in md
    assert "(#what-youll-need)" in md
    assert "[Relative guide](/hc/en-us/articles/123-Help)" in md
    assert "https://support.optisigns.com/hc/en-us/articles/999" in md
    assert "?ref=related" not in md
    assert "```" in md and "curl -X POST" in md
    assert "![screenshot](https://support.optisigns.com/hc/article_attachments/1)" in md
    assert "Related Articles" not in md
    assert "That's all" not in md
    assert "Marketing footer" not in md


def test_toc_anchor_matches_compact_zendesk_id():
    html = """
    <ul><li><a href="#WhatYoullNeed">What You'll Need and How It Works</a></li></ul>
    <h2>What You'll Need</h2><p>Body</p>
    """
    md = scraper.html_to_clean_markdown("Title", "https://x.test/1", html)
    assert "(#what-youll-need)" in md
    assert "#WhatYoullNeed" not in md


def test_github_slug():
    assert scraper.github_slug("What You'll Need") == "what-youll-need"
    assert scraper.github_slug("Display Options") == "display-options"


def test_extract_slug():
    url = "https://support.optisigns.com/hc/en-us/articles/123-How-to-Use-YouTube-with-OptiSigns"
    assert scraper.extract_slug(url, "fallback") == "123-how-to-use-youtube-with-optisigns"
    assert scraper.extract_slug("", "My Article!") == "my-article"


def test_fetch_articles_merges_search_hits_and_dedupes(monkeypatch):
    list_page = {
        "articles": [
            {"id": 1, "title": "Recent", "body": "<p>x</p>", "html_url": "u1"},
            {"id": 2, "title": "Draft", "body": "<p>x</p>", "draft": True},
        ],
        "next_page": None,
    }
    search_page = {
        "results": [
            {"id": 1, "title": "Recent", "body": "<p>x</p>", "html_url": "u1"},
            {
                "id": 3,
                "title": "How to Use YouTube with OptiSigns",
                "body": "<p>yt</p>",
                "html_url": "u3",
            },
        ]
    }
    calls = []

    def fake_request(url):
        calls.append(url)
        return search_page if "/search.json" in url else list_page

    monkeypatch.setattr(scraper, "_request_json", fake_request)
    articles = scraper.fetch_articles(limit=1, queries=["YouTube"], results_per_query=5)
    ids = [a["id"] for a in articles]

    assert ids == [1, 3]
    assert any("/search.json" in c for c in calls)


def test_scrape_and_save_delta(tmp_path, monkeypatch):
    articles_dir = tmp_path / "articles"
    manifest_path = tmp_path / "manifest.json"
    monkeypatch.setattr(scraper, "OUTPUT_DIR", articles_dir)
    monkeypatch.setattr(scraper, "MANIFEST_PATH", manifest_path)

    body = {"version": 1}

    def fake_fetch(limit=40, queries=None):
        return [
            {
                "id": 42,
                "title": "Hello World",
                "html_url": "https://support.optisigns.com/hc/en-us/articles/42-Hello-World",
                "body": f"<p>Body {body['version']}</p>",
                "updated_at": "2026-01-01T00:00:00Z",
            }
        ]

    monkeypatch.setattr(scraper, "fetch_articles", fake_fetch)

    changed, stats = scraper.scrape_and_save(limit=40)
    assert stats == {"added": 1, "updated": 0, "skipped": 0}
    assert len(changed) == 1

    changed, stats = scraper.scrape_and_save(limit=40)
    assert stats == {"added": 0, "updated": 0, "skipped": 1}
    assert changed == []

    body["version"] = 2
    changed, stats = scraper.scrape_and_save(limit=40)
    assert stats == {"added": 0, "updated": 1, "skipped": 0}
    assert len(changed) == 1
    assert "Body 2" in changed[0].read_text(encoding="utf-8")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "42-hello-world" in manifest
