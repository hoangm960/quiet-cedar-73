import logging
import math
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

STORE_DISPLAY_NAME = "optibot-support-docs"
ARTICLES_DIR = Path("articles")
MAX_TOKENS_PER_CHUNK = 300
MAX_OVERLAP_TOKENS = 50
DEFAULT_MODEL = "gemini-3.5-flash-lite"

OPTIBOT_SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


def get_api_key() -> str:
    """Read Gemini API key from env, accepting API_KEY as a Docker alias."""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY (or API_KEY) is not set. Copy .env.sample to .env."
        )
    return api_key


def get_client() -> genai.Client:
    return genai.Client(api_key=get_api_key())


def get_or_create_store(client: genai.Client) -> str:
    """Reuse an existing File Search store or create a new one."""
    env_store = os.getenv("GEMINI_STORE_NAME")
    if env_store:
        logger.info("Using store from GEMINI_STORE_NAME: %s", env_store)
        return env_store

    for store in client.file_search_stores.list():
        if store.display_name == STORE_DISPLAY_NAME:
            logger.info("Found existing store: %s", store.name)
            return store.name

    store = client.file_search_stores.create(
        config={"display_name": STORE_DISPLAY_NAME}
    )
    logger.info("Created new File Search store: %s", store.name)
    return store.name


def estimate_chunks(file_path: Path) -> int:
    """Estimate chunk count for Gemini's whitespace chunker.

    Gemini's API does not expose an exact chunk count per document. The
    whitespace chunker is token-based; we approximate 1 word ~= 1 token,
    which is slightly conservative for long Markdown docs.
    """
    words = len(file_path.read_text(encoding="utf-8").split())
    if words <= MAX_TOKENS_PER_CHUNK:
        return 1
    step = MAX_TOKENS_PER_CHUNK - MAX_OVERLAP_TOKENS
    return 1 + math.ceil((words - MAX_TOKENS_PER_CHUNK) / step)


def list_documents(client: genai.Client, store_name: str) -> list[types.Document]:
    """List all documents in a File Search store (SDK handles pagination)."""
    return list(client.file_search_stores.documents.list(parent=store_name))


def delete_documents(
    client: genai.Client, store_name: str, document_names: list[str]
) -> int:
    """Delete specific documents by resource name. Returns deleted count.

    Gemini requires force=True to delete a Document that still has Chunks.
    """
    deleted = 0
    for name in document_names:
        try:
            client.file_search_stores.documents.delete(
                name=name, config={"force": True}
            )
            deleted += 1
        except Exception as exc:  # noqa: BLE001 - log and continue cleanup
            logger.warning("Could not delete document %s: %s", name, exc)
    return deleted


def reconcile_documents(
    client: genai.Client, store_name: str, keep_display_names: set[str]
) -> dict[str, int]:
    """Remove stale documents and duplicate versions from the store.

    Keeps exactly one (newest) document per local Markdown file and deletes
    documents whose file no longer exists in articles/.
    """
    docs = list_documents(client, store_name)
    by_name: dict[str, list[types.Document]] = defaultdict(list)
    for doc in docs:
        if doc.name and doc.display_name:
            by_name[doc.display_name].append(doc)

    epoch = datetime.min.replace(tzinfo=timezone.utc)
    duplicate_names: list[str] = []
    stale_names: list[str] = []
    for display_name, group in by_name.items():
        if display_name not in keep_display_names:
            stale_names.extend(d.name for d in group if d.name)
            continue
        group_sorted = sorted(
            group,
            key=lambda d: d.create_time or epoch,
            reverse=True,
        )
        duplicate_names.extend(d.name for d in group_sorted[1:] if d.name)

    duplicates_removed = delete_documents(client, store_name, duplicate_names)
    stale_removed = delete_documents(client, store_name, stale_names)
    if duplicates_removed or stale_removed:
        logger.info(
            "Reconcile complete | duplicates_removed=%d stale_removed=%d",
            duplicates_removed,
            stale_removed,
        )
    return {
        "duplicates_removed": duplicates_removed,
        "stale_removed": stale_removed,
    }


def upload_files(
    file_paths: list[Path] | None = None,
    store_name: str | None = None,
) -> dict[str, object]:
    """Upload Markdown files to Gemini File Search and log file/chunk counts."""
    client = get_client()
    if not store_name:
        store_name = get_or_create_store(client)

    targets = (
        file_paths if file_paths is not None else sorted(ARTICLES_DIR.glob("*.md"))
    )

    if not targets:
        logger.info("No Markdown files to upload.")
        return {
            "store_name": store_name,
            "files": 0,
            "chunks": 0,
            "failed": 0,
            "uploaded_names": [],
        }

    uploaded_names: list[str] = []
    failed = 0
    total_chunks = 0

    for path in targets:
        chunks = estimate_chunks(path)
        logger.info("Uploading %s (~%d chunks)...", path.name, chunks)

        try:
            operation = client.file_search_stores.upload_to_file_search_store(
                file=str(path),
                file_search_store_name=store_name,
                config={
                    "display_name": path.name,
                    "mime_type": "text/markdown",
                    "chunking_config": {
                        "white_space_config": {
                            "max_tokens_per_chunk": MAX_TOKENS_PER_CHUNK,
                            "max_overlap_tokens": MAX_OVERLAP_TOKENS,
                        }
                    },
                },
            )

            while not operation.done:
                time.sleep(2)
                operation = client.operations.get(operation)

            if operation.error:
                logger.error("Failed to index %s: %s", path.name, operation.error)
                failed += 1
                continue
        except Exception as exc:  # noqa: BLE001 - one bad file should not stop sync
            logger.error("Upload failed for %s: %s", path.name, exc)
            failed += 1
            continue

        uploaded_names.append(path.name)
        total_chunks += chunks

    store = client.file_search_stores.get(name=store_name)
    logger.info(
        "Upload complete | store=%s | files_embedded=%d | est_chunks_embedded=%d "
        "| failed=%d | active_docs_in_store=%s",
        store_name,
        len(uploaded_names),
        total_chunks,
        failed,
        getattr(store, "active_documents_count", "unknown"),
    )
    return {
        "store_name": store_name,
        "files": len(uploaded_names),
        "chunks": total_chunks,
        "failed": failed,
        "uploaded_names": uploaded_names,
        "active_documents": getattr(store, "active_documents_count", None),
    }


def extract_citations(response: object) -> list[str]:
    """Pull up to 3 unique 'Article URL:' lines from grounding metadata."""
    citations: list[str] = []
    try:
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            return citations
        metadata = getattr(candidates[0], "grounding_metadata", None)
        chunks = getattr(metadata, "grounding_chunks", None) or []
        for chunk in chunks:
            context = getattr(chunk, "retrieved_context", None)
            text = getattr(context, "text", "") or ""
            for url in re.findall(r"Article URL:\s*(\S+)", text):
                if url not in citations:
                    citations.append(url)
    except Exception:  # noqa: BLE001 - citations are best-effort metadata
        return citations[:3]
    return citations[:3]


def sanity_check(
    store_name: str,
    question: str = "How do I add a YouTube video?",
) -> str:
    """Query the vector store with the verbatim OptiBot prompt to verify RAG."""
    client = get_client()
    response = client.models.generate_content(
        model=DEFAULT_MODEL,
        contents=question,
        config=types.GenerateContentConfig(
            system_instruction=OPTIBOT_SYSTEM_PROMPT,
            tools=[
                types.Tool(
                    file_search=types.FileSearch(
                        file_search_store_names=[store_name]
                    )
                )
            ],
        ),
    )
    answer = response.text or ""
    if "Article URL:" not in answer:
        citations = extract_citations(response)
        if citations:
            answer += "\n\n" + "\n".join(
                f"Article URL: {url}" for url in citations
            )
    print("\n--- OptiBot Sanity Check ---")
    print(f"Q: {question}\n")
    print(answer)
    return answer


if __name__ == "__main__":
    if "--sanity-only" in sys.argv:
        client = get_client()
        store = os.getenv("GEMINI_STORE_NAME") or get_or_create_store(client)
        sanity_check(store)
    else:
        result = upload_files()
        if result["files"]:
            sanity_check(str(result["store_name"]))
