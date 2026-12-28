import logging
import math
import os
import time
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
MAX_WORDS_PER_CHUNK = 300
OVERLAP_WORDS = 50

OPTIBOT_SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


def get_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise OSError("GEMINI_API_KEY is not set.")
    return genai.Client(api_key=api_key)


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
    """Estimate chunk count matching Gemini's whitespace-word chunker."""
    words = len(file_path.read_text(encoding="utf-8").split())
    if words <= MAX_WORDS_PER_CHUNK:
        return 1
    step = MAX_WORDS_PER_CHUNK - OVERLAP_WORDS
    return 1 + math.ceil((words - MAX_WORDS_PER_CHUNK) / step)


def upload_files(
    file_paths: list[Path] | None = None,
) -> dict[str, object]:
    """Upload Markdown files to Gemini File Search and log file/chunk counts."""
    client = get_client()
    store_name = get_or_create_store(client)

    targets = (
        file_paths
        if file_paths is not None
        else sorted(ARTICLES_DIR.glob("*.md"))
    )

    if not targets:
        logger.info("No Markdown files to upload.")
        return {"store_name": store_name, "files": 0, "chunks": 0}

    uploaded_files = 0
    total_chunks = 0

    for path in targets:
        chunks = estimate_chunks(path)
        logger.info("Uploading %s (~%d chunks)...", path.name, chunks)

        operation = client.file_search_stores.upload_to_file_search_store(
            file=str(path),
            file_search_store_name=store_name,
            config={
                "display_name": path.name,
                "mime_type": "text/markdown",
                "chunking_config": {
                    "white_space_config": {
                        "max_tokens_per_chunk": MAX_WORDS_PER_CHUNK,
                        "max_overlap_tokens": OVERLAP_WORDS,
                    }
                },
            },
        )

        while not operation.done:
            time.sleep(2)
            operation = client.operations.get(operation)

        if operation.error:
            logger.error("Failed to index %s: %s", path.name, operation.error)
            continue

        uploaded_files += 1
        total_chunks += chunks

    logger.info(
        "Upload complete | store=%s | files_embedded=%d | est_chunks_embedded=%d",
        store_name,
        uploaded_files,
        total_chunks,
    )
    return {
        "store_name": store_name,
        "files": uploaded_files,
        "chunks": total_chunks,
    }


def sanity_check(store_name: str, question: str = "How do I add a YouTube video?") -> None:
    """Query the vector store with the verbatim OptiBot prompt to verify RAG."""
    client = get_client()
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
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
    print("\n--- OptiBot Sanity Check ---")
    print(f"Q: {question}\n")
    print(response.text)


if __name__ == "__main__":
    result = upload_files()
    if result["files"]:
        sanity_check(str(result["store_name"]))
