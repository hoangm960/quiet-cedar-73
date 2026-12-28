import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from .scraper import scrape_and_save
from .uploader import (
    ARTICLES_DIR,
    delete_documents,
    get_api_key,
    get_client,
    get_or_create_store,
    list_documents,
    reconcile_documents,
    upload_files,
)

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

LOG_DIR = Path("logs")
LAST_RUN_PATH = LOG_DIR / "last_run.json"


def _write_run_log(run_log: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LAST_RUN_PATH.write_text(
        json.dumps(run_log, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main() -> int:
    """Run one daily sync: scrape -> delta upload -> reconcile -> run artefact."""
    started = time.time()
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    logger.info("Starting Daily Scraper & Delta Upload Job...")

    # 1. Scrape latest articles and compute the delta vs manifest.json.
    changed_files, scraped = scrape_and_save(limit=40)

    run_log: dict = {
        "started_at": started_at,
        "scrape": scraped,
        "changed_files": [p.name for p in changed_files],
    }

    # 2. Fail loudly if the API key is missing instead of silently doing nothing.
    try:
        get_api_key()
    except RuntimeError as exc:
        logger.error("%s", exc)
        run_log["status"] = "error"
        run_log["error"] = str(exc)
        run_log["duration_seconds"] = round(time.time() - started, 2)
        _write_run_log(run_log)
        return 1

    client = get_client()
    store_name = os.getenv("GEMINI_STORE_NAME") or get_or_create_store(client)
    run_log["store_name"] = store_name

    upload_summary = {
        "files": 0,
        "chunks": 0,
        "failed": 0,
        "deleted_old_versions": 0,
    }

    if changed_files:
        # 3. Remember old document resource names before uploading replacements.
        changed_names = {p.name for p in changed_files}
        old_docs = [
            doc
            for doc in list_documents(client, store_name)
            if doc.display_name in changed_names and doc.name
        ]

        # 4. Upload changed files FIRST so a failed upload never deletes good docs.
        logger.info("Uploading %d changed files...", len(changed_files))
        results = upload_files(file_paths=changed_files, store_name=store_name)
        uploaded_names = set(results.get("uploaded_names", []))

        # 5. Delete only the previous version of files whose replacement succeeded.
        old_doc_names = [
            doc.name
            for doc in old_docs
            if doc.name and doc.display_name in uploaded_names
        ]
        deleted_old = delete_documents(client, store_name, old_doc_names)

        upload_summary = {
            "files": results.get("files", 0),
            "chunks": results.get("chunks", 0),
            "failed": results.get("failed", 0),
            "deleted_old_versions": deleted_old,
            "active_documents": results.get("active_documents"),
        }
    else:
        logger.info("Sync scan: no new or updated articles found today.")

    # 6. Always reconcile: remove older duplicate versions and stale documents
    # whose Markdown file no longer exists locally.
    local_names = (
        {p.name for p in ARTICLES_DIR.glob("*.md")}
        if ARTICLES_DIR.exists()
        else set()
    )
    reconciled = reconcile_documents(client, store_name, local_names)
    upload_summary.update(reconciled)
    store = client.file_search_stores.get(name=store_name)
    upload_summary["active_documents"] = getattr(store, "active_documents_count", None)

    run_log["upload"] = upload_summary
    failed = upload_summary.get("failed", 0)
    run_log["status"] = "ok" if failed == 0 else "partial_failure"
    run_log["duration_seconds"] = round(time.time() - started, 2)
    _write_run_log(run_log)

    logger.info("Daily Sync Job Completed!")
    print(
        "STATUS: "
        f"added={scraped['added']}, updated={scraped['updated']}, "
        f"skipped={scraped['skipped']}, uploaded={upload_summary['files']}, "
        f"failed={failed}, deleted_old={upload_summary['deleted_old_versions']}, "
        f"duplicates_removed={reconciled['duplicates_removed']}, "
        f"stale_removed={reconciled['stale_removed']}"
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
