import logging
import os

from dotenv import load_dotenv

# Import our working modules
from scraper import scrape_and_save
from uploader import get_client, upload_files

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

def delete_existing_docs_from_store(client, store_name: str, filenames: list):
    """
    To avoid duplicate RAG search results on updates, we delete files 
    with the same name from the vector store before re-uploading.
    """
    try:
        # List existing files in the file search store
        files_in_store = client.file_search_stores.files.list(file_search_store_name=store_name)
        for doc in files_in_store:
            # Match by display name / filename
            if doc.display_name in filenames:
                logger.info(f"Removing old version of {doc.display_name} from store...")
                client.file_search_stores.files.delete(
                    file_search_store_name=store_name,
                    file_search_file_name=doc.name
                )
    except Exception as e:
        logger.warning(f"Could not perform delta-cleanup: {e}")

def main():
    logger.info("Starting Daily Scraper & Delta Upload Job...")
    
    # 1. Run the scraper to fetch latest articles & compute delta
    # Fetch all articles to ensure we keep up to date (e.g. limit=100)
    changed_files, stats = scrape_and_save(limit=100)
    
    if not changed_files:
        logger.info("Sync complete. No new or updated articles found today.")
        print(f"STATUS: added=0, updated=0, skipped={stats['skipped']}")
        return

    # 2. Initialize Gemini Client
    api_key = os.getenv("GEMINI_API_KEY")
    store_name = os.getenv("GEMINI_STORE_NAME")
    if not api_key:
        logger.error("GEMINI_API_KEY env var is missing.")
        return
        
    client = get_client()
    if not store_name:
        # Retrieve store name if not in env
        from uploader import get_or_create_store
        store_name = get_or_create_store(client)
    
    # 3. Perform cleanup for updated files to prevent duplication
    changed_filenames = [p.name for p in changed_files]
    delete_existing_docs_from_store(client, store_name, changed_filenames)
    
    # 4. Upload only the changed files (delta)
    logger.info(f"Uploading {len(changed_files)} changed files...")
    upload_results = upload_files(file_paths=changed_files)
    
    logger.info("Daily Sync Job Completed Successfully!")
    print(f"STATUS: added={stats['added']}, updated={stats['updated']}, skipped={stats['skipped']}")

if __name__ == "__main__":
    main()
