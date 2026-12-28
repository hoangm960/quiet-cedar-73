# Setup & local run

```bash
cp .env.sample .env   # set GEMINI_API_KEY; GEMINI_STORE_NAME optional (auto-created)
uv sync
uv run python main.py                        # one scrape + delta upload run (exits 0)
uv run python -m optisign.uploader           # upload all Markdown + sanity check
uv run python -m optisign.uploader --sanity-only
uv run pytest                                # 13 unit tests
```

# Docker

```bash
docker build -t optibot-sync .
docker run --rm -e API_KEY=$GEMINI_API_KEY -e GEMINI_STORE_NAME=$GEMINI_STORE_NAME optibot-sync
```

Runs once and exits 0; `API_KEY` is accepted as an alias for `GEMINI_API_KEY`.
Mount `articles/` and `manifest.json` to persist delta state across runs.

# Daily job & logs

- `.github/workflows/daily-sync.yml`: daily 06:00 UTC + manual dispatch; uses repo
  secrets `GEMINI_API_KEY`, `GEMINI_STORE_NAME`; commits updated `articles/`,
  `manifest.json`, and `logs/last_run.json` back to persist state.
- Job logs: https://github.com/hoangm960/quiet-cedar-73/actions/workflows/daily-sync.yml
  (first run: https://github.com/hoangm960/quiet-cedar-73/actions/runs/52264558682)
- Last-run artefact: [`logs/last_run.json`](logs/last_run.json)

# Vector store, chunking & counts

- Store: display name `optibot-support-docs`, resource
  `fileSearchStores/optibotsupportdocs-d819qk22wtdu`, embedding `models/gemini-embedding-001`.
- Chunking: Gemini File Search `white_space_config` with `max_tokens_per_chunk=300`,
  `max_overlap_tokens=50`. Gemini exposes no exact chunk count, so `estimate_chunks()`
  approximates 1 word ≈ 1 token; logs report files + estimated chunks + active docs.
- 2026-12-28: initial sync added=11, updated=40, skipped=0 → 51 files, ~299 estimated
  chunks; reconciliation removed 44 duplicate + 56 stale docs; TOC-fix delta updated=10,
  uploaded=10 (~85 chunks), deleted_old=10. Store now has 51 active docs.

# Assistant & screenshot

- Prompt verbatim in `OPTIBOT_SYSTEM_PROMPT`; model `gemini-3.5-flash-lite` with the
  Gemini File Search tool attached via API in `sanity_check()`. Google AI Studio's
  chat UI does not expose File Search store attachment (only Google Search/Maps
  grounding), so the assistant is configured through the API.
- Sample check: "How do I add a YouTube video?" → correct answer with `Article URL:`
  citation: [`docs/screenshot.png`](docs/screenshot.png) (real terminal screenshot of
  `uv run python -m optisign.uploader --sanity-only`), transcript in
  [`docs/sanity_check.md`](docs/sanity_check.md).
