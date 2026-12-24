"""Central configuration for the local PVA document-processing pipeline.

Save as config/settings.py. This module has no external dependencies.
Run the pipeline from the project root so existing relative paths still work.
No SharePoint credentials are stored here.
"""

from pathlib import Path
import os

# Absolute project root, derived from this file's location.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Override locations with environment variables when needed.
DOCUMENT_FOLDER = Path(os.getenv("PVA_DOCUMENT_FOLDER", str(PROJECT_ROOT / "documents")))
OUTPUT_FOLDER = Path(os.getenv("PVA_OUTPUT_FOLDER", str(PROJECT_ROOT / "output")))
TEMPLATE_REPOSITORY_FILE = Path(os.getenv(
    "PVA_TEMPLATE_REPOSITORY", str(PROJECT_ROOT / "repository" / "template_repository.json")
))
TEMPLATE_SIGNATURE_FILE = Path(os.getenv(
    "PVA_TEMPLATE_SIGNATURES", str(PROJECT_ROOT / "repository" / "template_signatures.json")
))

SUPPORTED_EXTENSIONS = (".pdf", ".docx")
MIN_PDF_TEXT_LENGTH = 1000  # Existing typed-PDF heuristic; not proof of scan status.

# Provenance is unverified until independently validated against known originals.
EXACT_TEMPLATE_IDENTIFICATION_VERIFIED = False


def _load_env_file():
    """Load a local .env file if python-dotenv is installed. Optional."""
    env_file = Path(os.getenv("PVA_ENV_FILE", str(PROJECT_ROOT / ".env")))
    if not env_file.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(env_file, override=False)


_load_env_file()


def _int_env(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


# SharePoint read-only ingestion. No secrets, tokens, or passwords here:
# authentication uses a certificate installed in the Windows Certificate Store.
SHAREPOINT_ENABLED = os.getenv("PVA_SHAREPOINT_ENABLED", "false").strip().lower() in ("1", "true", "yes")
SHAREPOINT_SITE_URL = os.getenv("PVA_SHAREPOINT_SITE_URL", "")
SHAREPOINT_LIBRARY = os.getenv("PVA_SHAREPOINT_LIBRARY", "")
SHAREPOINT_FOLDER = os.getenv("PVA_SHAREPOINT_FOLDER", "")
SHAREPOINT_TENANT_ID = os.getenv("PVA_TENANT_ID", "")
SHAREPOINT_CLIENT_ID = os.getenv("PVA_CLIENT_ID", "")
SHAREPOINT_CERT_THUMBPRINT = os.getenv("PVA_CERT_THUMBPRINT", "")
SHAREPOINT_CERT_STORE = os.getenv("PVA_CERT_STORE", r"Cert:\CurrentUser\My")
SHAREPOINT_PAGE_SIZE = _int_env("PVA_SHAREPOINT_PAGE_SIZE", 500)
SHAREPOINT_ID_WINDOW = _int_env("PVA_SHAREPOINT_ID_WINDOW", 4000)  # Below the 5,000 list-view threshold.
SHAREPOINT_MAX_RETRIES = _int_env("PVA_SHAREPOINT_MAX_RETRIES", 5)
SHAREPOINT_TIMEOUT_SECONDS = _int_env("PVA_SHAREPOINT_TIMEOUT", 60)

# Unified pipeline (src/processing/document_pipeline.py).
PIPELINE_SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".xlsx", ".txt", ".csv", ".eml", ".msg")
MAX_FILE_MB = _int_env("PVA_MAX_FILE_MB", 50)
MAX_TEXT_CHARS = _int_env("PVA_MAX_TEXT_CHARS", 300000)
# PDFs below MIN_PDF_TEXT_LENGTH trigger OCR of near-empty pages; afterwards a document with at
# least MIN_TEXT_CHARS characters is processed (flagged short_text) instead of being rejected.
MIN_TEXT_CHARS = _int_env("PVA_MIN_TEXT_CHARS", 200)
OCR_PAGE_MIN_CHARS = _int_env("PVA_OCR_PAGE_MIN_CHARS", 50)
PIPELINE_OUTPUT_FOLDER = Path(os.getenv("PVA_PIPELINE_OUTPUT_FOLDER", str(OUTPUT_FOLDER / "pipeline_runs")))
PIPELINE_STATE_FILE = Path(os.getenv("PVA_PIPELINE_STATE_FILE", str(PIPELINE_OUTPUT_FOLDER / "processing_state.json")))
# Opt-in cache of parsed text (never original files), keyed by content SHA-256, used by
# `--source replay` to reprocess a previous run reproducibly without downloading again.
# Contains confidential extracted text: keep it git-ignored and delete it when no longer needed.
TEXT_CACHE_FOLDER = Path(os.getenv("PVA_TEXT_CACHE_FOLDER", str(PIPELINE_OUTPUT_FOLDER / "text_cache")))

# Business metadata is extracted only for agreements ("agreements") or for every document ("all").
# Template mapping always covers every document. Agreements are identified by the register's
# DocumentType (REGISTER_AGREEMENT_TYPES) or, without a register entry, by the classifier.
EXTRACTION_SCOPE = os.getenv("PVA_EXTRACTION_SCOPE", "agreements").strip().lower()
REGISTER_AGREEMENT_TYPES = tuple(
    t.strip().casefold() for t in os.getenv("PVA_REGISTER_AGREEMENT_TYPES", "Agreement").split(",") if t.strip())

# Reference data (product catalog, controlled vocabularies). Replace with the SDEA system values.
REFERENCE_DATA_FOLDER = Path(os.getenv("PVA_REFERENCE_DATA_FOLDER", str(PROJECT_ROOT / "config" / "reference_data")))

# Local OCR for scanned PDFs (Windows built-in OCR engine; nothing leaves this computer).
OCR_ENABLED = os.getenv("PVA_OCR_ENABLED", "true").strip().lower() in ("1", "true", "yes")
OCR_MAX_PAGES = _int_env("PVA_OCR_MAX_PAGES", 100)
OCR_DPI = _int_env("PVA_OCR_DPI", 300)

# Optional document register (e.g. document_register.xlsx). Business data: keep outside the repo.
_register = os.getenv("PVA_DOCUMENT_REGISTER", "").strip()
DOCUMENT_REGISTER_FILE = Path(_register) if _register else None
REGISTER_LIBRARY = os.getenv("PVA_REGISTER_LIBRARY", "")
# SharePoint column holding the register DocumentID. When set (and --include-fields is used), it is
# the primary register key; the numeric file-name prefix "<DocumentID>_" is the fallback.
REGISTER_ID_FIELD = os.getenv("PVA_REGISTER_ID_FIELD", "").strip()


def show_configuration():
    """Print non-sensitive settings for local troubleshooting."""
    print(f"Project root: {PROJECT_ROOT}")
    print(f"Documents: {DOCUMENT_FOLDER}")
    print(f"Output: {OUTPUT_FOLDER}")
    print(f"Template repository: {TEMPLATE_REPOSITORY_FILE}")
    print(f"Template signatures: {TEMPLATE_SIGNATURE_FILE}")
    print(f"Supported extensions: {', '.join(SUPPORTED_EXTENSIONS)}")
    print(f"Minimum PDF text length: {MIN_PDF_TEXT_LENGTH}")
    print(f"SharePoint enabled: {SHAREPOINT_ENABLED}")
    print(f"SharePoint site: {SHAREPOINT_SITE_URL or '(not set)'}")
    print(f"SharePoint library: {SHAREPOINT_LIBRARY or '(not set)'}")
    print(f"SharePoint tenant/client configured: {bool(SHAREPOINT_TENANT_ID and SHAREPOINT_CLIENT_ID)}")
    print(f"Certificate thumbprint configured: {bool(SHAREPOINT_CERT_THUMBPRINT)}")
    print(f"Pipeline output: {PIPELINE_OUTPUT_FOLDER}")
    print(f"Max file size (MB): {MAX_FILE_MB}")
    print(f"OCR enabled: {OCR_ENABLED} (max {OCR_MAX_PAGES} pages per document, {OCR_DPI} dpi)")
    print(f"Minimum text characters: {MIN_TEXT_CHARS}")
    print(f"Extraction scope: {EXTRACTION_SCOPE} (agreement register types: {', '.join(REGISTER_AGREEMENT_TYPES)})")
    print(f"Reference data: {REFERENCE_DATA_FOLDER}")
    print(f"Document register configured: {bool(DOCUMENT_REGISTER_FILE)}")
    print(f"Register ID column: {REGISTER_ID_FIELD or '(file-name prefix only)'}")
    print(f"Exact template provenance verified: {EXACT_TEMPLATE_IDENTIFICATION_VERIFIED}")


if __name__ == "__main__":
    show_configuration()
