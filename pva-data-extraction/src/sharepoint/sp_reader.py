"""SharePoint document source (Mode A).

Produces SourceDocument objects whose content is downloaded into memory only
when the pipeline processes them. Original documents are never written to disk.
"""

from urllib.parse import quote

from src.ingestion.models import SourceDocument
from src.sharepoint.client import SharePointClient


def is_system_path(server_relative_path, library_root):
    relative = server_relative_path[len(library_root):].strip("/").split("/")
    return bool(relative) and relative[0].casefold() == "forms"


def _lookup_title(value):
    return value.get("Title") if isinstance(value, dict) else None


def iter_sharepoint_documents(client: SharePointClient, library_title, folder="",
                              strategy="id-range", include_fields=False,
                              include_permissions=False, max_bytes=50 * 1024 * 1024,
                              include_system_files=False):
    library = client.get_library(library_title)
    list_id = library["Id"]
    root = library["RootFolder"]["ServerRelativeUrl"].rstrip("/")
    scope_root = f"{root}/{folder.strip('/')}" if folder.strip("/") else root
    seen = set()

    if strategy == "folders":
        raw_items = (_from_folder_file(item) for item in client.iter_folder_files(scope_root))
    else:
        raw_items = (_from_list_item(item) for item in client.iter_library_items(list_id)
                     if item.get("FileSystemObjectType") == 0)

    for item in raw_items:
        path = item["path"]
        if not path.casefold().startswith(scope_root.casefold() + "/"):
            continue
        if not include_system_files and is_system_path(path, root):
            continue
        key = (item["unique_id"] or path).casefold()
        if key in seen:
            continue
        seen.add(key)

        relative = path[len(scope_root):].lstrip("/")
        folder_path = path.rsplit("/", 1)[0]
        doc = SourceDocument(
            source="sharepoint",
            document_id=item["unique_id"] or path,
            file_name=item["name"],
            relative_path=relative,
            size_bytes=item["size"],
            created=item["created"],
            modified=item["modified"],
            version=item["version"],
            location={
                "site": client.site_url,
                "library": library.get("Title"),
                "folder": folder_path,
                "server_relative_url": path,
                "url": f"https://{client.host}{quote(path, safe='/')}",
            },
            source_metadata={
                "created_by": item["created_by"],
                "modified_by": item["modified_by"],
                "list_item_id": item["item_id"],
            },
            content_loader=(lambda p=path: client.download(p, max_bytes)),
        )
        if item["item_id"] is not None:
            if include_fields:
                try:
                    doc.source_metadata["custom_columns"] = client.item_field_values(list_id, item["item_id"])
                except Exception as exc:
                    doc.source_metadata["custom_columns_error"] = str(exc)[:300]
            if include_permissions:
                doc.permissions = client.item_permissions(list_id, item["item_id"])
        elif include_permissions:
            doc.permissions = {"status": "unavailable",
                               "note": "Folder strategy does not expose list item IDs."}
        yield doc


def _from_list_item(item):
    file_info = item.get("File") or {}
    size = file_info.get("Length")
    return {
        "path": item.get("FileRef") or "",
        "name": item.get("FileLeafRef") or "",
        "unique_id": item.get("UniqueId"),
        "item_id": item.get("Id"),
        "size": int(size) if size not in (None, "") else None,
        "created": item.get("Created"),
        "modified": item.get("Modified"),
        "version": file_info.get("UIVersionLabel"),
        "created_by": _lookup_title(item.get("Author")),
        "modified_by": _lookup_title(item.get("Editor")),
    }


def _from_folder_file(item):
    size = item.get("Length")
    return {
        "path": item.get("ServerRelativeUrl") or "",
        "name": item.get("Name") or "",
        "unique_id": item.get("UniqueId"),
        "item_id": None,
        "size": int(size) if size not in (None, "") else None,
        "created": item.get("TimeCreated"),
        "modified": item.get("TimeLastModified"),
        "version": item.get("UIVersionLabel"),
        "created_by": None,
        "modified_by": None,
    }
