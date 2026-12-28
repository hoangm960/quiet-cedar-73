# OptiBot Mini-Clone

Scrapes OptiSigns Help Center articles into clean Markdown, uploads the delta to
Gemini File Search via API, and answers support questions with cited article URLs.

## How it works

- **`src/optisign/scraper.py`** — pulls the 40 most recently updated articles from the
  Zendesk Help Center API plus top search hits for "How do I add a YouTube video",
  "YouTube", and "getting started" (so evergreen articles are included). Converts HTML
  to Markdown, keeping headings, code blocks, links, and images; removes nav/footer
  boilerplate (Related Articles, "That's all!", tracking `?ref=related` params), repairs
  table-of-contents anchors, and writes each file as `articles/<slug>.md` with an
  `Article URL:` line for citations.
- **`src/optisign/uploader.py`** — uploads Markdown to Gemini File Search via API
  (no UI drag-and-drop), using the whitespace chunker (300 tokens/chunk, 50 overlap).
  System prompt is stored verbatim in `OPTIBOT_SYSTEM_PROMPT`; `sanity_check()` runs
  the assistant against the File Search store with that prompt.
- **`src/optisign/main.py`** (CLI shim: `main.py`) — one daily sync: scrape → SHA-256
  hash delta vs `manifest.json` → upload added/updated files first → delete replaced
  documents → prune stale documents → write `logs/last_run.json` and print
  `added/updated/skipped/uploaded/failed/deleted_old/duplicates_removed/stale_removed` counts.

## Setup

```bash
cp .env.sample .env   # set GEMINI_API_KEY; GEMINI_STORE_NAME optional (auto-created)
uv sync
```

## Run locally

```bash
uv run python main.py                        # one scrape + delta upload run (exits 0)
uv run python -m optisign.uploader           # upload all Markdown + sanity check
uv run python -m optisign.uploader --sanity-only
uv run pytest                                # unit tests
```

## Docker

```bash
docker build -t optibot-sync .
docker run --rm -e API_KEY=$GEMINI_API_KEY -e GEMINI_STORE_NAME=$GEMINI_STORE_NAME optibot-sync
```

Runs once and exits 0. `API_KEY` is accepted as an alias for `GEMINI_API_KEY`.
Mount `articles/` and `manifest.json` as volumes to persist delta state across runs.

## Daily job & logs

- Workflow: `.github/workflows/daily-sync.yml` — runs daily at 06:00 UTC and on manual
  dispatch; uses repo secrets `GEMINI_API_KEY` and `GEMINI_STORE_NAME`, commits updated
  `articles/`, `manifest.json`, and `logs/last_run.json` back to persist state.
- Job logs: https://github.com/hoangm960/quiet-cedar-73/actions/workflows/daily-sync.yml
  (first successful run: https://github.com/hoangm960/quiet-cedar-73/actions/runs/52264558682)
- Last-run artefact: [`logs/last_run.json`](logs/last_run.json)

## Vector store & chunking

- Store: display name `optibot-support-docs`, resource
  `fileSearchStores/optibotsupportdocs-d819qk22wtdu`
  (`GEMINI_STORE_NAME`), embedding model `models/gemini-embedding-001`.
- Chunking strategy: Gemini File Search `white_space_config` with
  `max_tokens_per_chunk=300` and `max_overlap_tokens=50`. Gemini exposes no exact
  chunk count per document, so `estimate_chunks()` approximates 1 word ≈ 1 token;
  the uploader logs both file count and estimated chunks (plus store active docs).
- Initial full sync (2026-12-28): scrape `added=11 updated=40 skipped=0`;
  embedded 51 files, `~299` estimated chunks. Reconciliation removed 44 duplicate
  and 56 stale docs. Latest sync (`logs/last_run.json`): `updated=10 skipped=41`,
  uploaded 10 files (`~85` estimated chunks), deleted 10 old versions; store has
  51 active docs.

## Assistant

- Prompt: verbatim in `src/optisign/uploader.py` (`OPTIBOT_SYSTEM_PROMPT`); File Search
  tool attached in `sanity_check()` with model `gemini-3.5-flash-lite`.
- Sample check: "How do I add a YouTube video?" — answer and citations are in
  [`docs/sanity_check.md`](docs/sanity_check.md) and [`docs/screenshot.png`](docs/screenshot.png).

## Cut / limitations

- Updated documents are re-uploaded whole (delete old + upload new) rather than
  chunk-level patching; pruning keeps the store aligned with local `articles/`.
- Gemini File Search only (OpenAI vector store variant not implemented).
- Daily scheduling uses GitHub Actions cron instead of a separate cloud VM.
- Images stay as Zendesk attachment URLs rather than being downloaded locally.
