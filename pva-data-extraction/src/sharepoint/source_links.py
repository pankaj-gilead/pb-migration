"""SharePoint source-document links (read-only).

Builds output/sharepoint/sharepoint_source_links.json:
    {"<listItemUniqueId>": {"drive_id", "item_id", "web_url", "name"}}
from SharePoint driveItems. Inventory documents are joined by the UniqueId
already resolved for them, so links point to the exact file, never a folder,
and are never built from file names or DocumentIDs.

Run: python -m src.sharepoint.source_links
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from config.settings import OUTPUT_FOLDER

LINKS_FILE = OUTPUT_FOLDER / "sharepoint" / "sharepoint_source_links.json"
SOURCE_LINK_AVAILABLE = "AVAILABLE"
SOURCE_LINK_UNAVAILABLE = "SOURCE_LINK_UNAVAILABLE"


def refresh_source_links(reader, path=LINKS_FILE):
    items = reader.list_drive_items()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump({"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "site_host": urlparse(reader.config.site_url).netloc.lower(),
                   "items": items}, handle, indent=1)
    os.replace(temporary, path)
    return items


def load_source_links(path=LINKS_FILE):
    try:
        with Path(path).open(encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {"items": {}}


def source_link(unique_id, links):
    """Link details for one file, or SOURCE_LINK_UNAVAILABLE.

    Only https URLs on the configured SharePoint host are accepted.
    """
    item = (links.get("items") or {}).get((unique_id or "").lower())
    host = (links.get("site_host") or "").lower()
    url = (item or {}).get("web_url") or ""
    parsed = urlparse(url)
    if not item or parsed.scheme != "https" or not host or parsed.netloc.lower() != host:
        return {"status": SOURCE_LINK_UNAVAILABLE, "web_url": None, "drive_id": None, "item_id": None}
    return {"status": SOURCE_LINK_AVAILABLE, "web_url": url,
            "drive_id": item.get("drive_id"), "item_id": item.get("item_id")}


def main():
    from src.sharepoint.sp_auth import CertificateTokenProvider
    from src.sharepoint.sp_config import SharePointConfigError, load_sharepoint_config, require_complete
    from src.sharepoint.sp_reader import SharePointError, SharePointReader

    try:
        config = require_complete(load_sharepoint_config())
    except SharePointConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2
    try:
        items = refresh_source_links(SharePointReader(config, CertificateTokenProvider(config)))
    except SharePointError as exc:
        print(f"Unable to read SharePoint driveItems: {exc.code}: {exc}")
        return 3
    print(f"Source links written for {len(items)} SharePoint files: {LINKS_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
