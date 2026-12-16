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

# Future integration settings only. No secrets, tokens, or passwords here.
SHAREPOINT_ENABLED = False
SHAREPOINT_SITE_URL = os.getenv("PVA_SHAREPOINT_SITE_URL", "")
SHAREPOINT_LIBRARY = os.getenv("PVA_SHAREPOINT_LIBRARY", "")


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
    print(f"Exact template provenance verified: {EXACT_TEMPLATE_IDENTIFICATION_VERIFIED}")


if __name__ == "__main__":
    show_configuration()
