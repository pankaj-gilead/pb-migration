"""Read-only SharePoint Online REST client (sp_reader.py).

Lists library file metadata and fetches individual files into memory.
It issues GET requests only: nothing is uploaded, modified or deleted, and
document content is never written to disk. Responses, tokens and document
content are not logged.
"""

import io
import random
import time
from urllib.parse import quote

import requests

from src.sharepoint.sp_auth import SharePointAuthError

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
LIST_PAGE_SIZE = 2000
DOWNLOAD_CHUNK_BYTES = 1024 * 1024


class SharePointError(RuntimeError):
    """A SharePoint request failed. `code` is a stable processing status."""

    def __init__(self, code, message, http_status=None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def _error_message(response):
    try:
        body = response.json()
        error = body.get("odata.error") or body.get("error") or {}
        message = error.get("message") if isinstance(error, dict) else error
        if isinstance(message, dict):
            message = message.get("value")
        return str(message or "")[:200]
    except ValueError:
        return ""


class SharePointReader:
    def __init__(self, config, token_provider, session=None, max_retries=5,
                 backoff_seconds=2.0, max_backoff_seconds=60.0, sleep=time.sleep):
        self.config = config
        self.tokens = token_provider
        self.session = session or requests.Session()
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds
        self.sleep = sleep

    # ------------------------------------------------------------------ http
    def _delay(self, attempt, response=None):
        retry_after = response.headers.get("Retry-After") if response is not None else None
        if retry_after:
            try:
                return min(float(retry_after), self.max_backoff_seconds)
            except ValueError:
                pass
        base = min(self.backoff_seconds * (2 ** attempt), self.max_backoff_seconds)
        return base + random.uniform(0, base / 4)

    def _get(self, url, stream=False, accept="application/json;odata=nometadata"):
        refreshed = False
        attempt = 0
        while True:
            try:
                token = self.tokens.get_token()
            except SharePointAuthError as exc:
                raise SharePointError("AUTHENTICATION_FAILED", str(exc)) from None
            try:
                response = self.session.get(
                    url,
                    headers={"Authorization": "Bearer " + token, "Accept": accept},
                    stream=stream,
                    timeout=(15, 120),
                )
            except requests.RequestException as exc:
                if attempt >= self.max_retries:
                    raise SharePointError(
                        "NETWORK_ERROR", f"Network error after retries: {type(exc).__name__}"
                    ) from None
                self.sleep(self._delay(attempt))
                attempt += 1
                continue
            status = response.status_code
            if status == 200:
                return response
            message = _error_message(response)
            response.close()
            if status == 401 and not refreshed:
                # Token expired or revoked: refresh once, then retry.
                self.tokens.invalidate()
                refreshed = True
                continue
            if status in RETRYABLE_STATUS and attempt < self.max_retries:
                self.sleep(self._delay(attempt, response))
                attempt += 1
                continue
            if status == 401:
                raise SharePointError("AUTHENTICATION_FAILED", f"HTTP 401 {message}".strip(), status)
            if status == 403:
                raise SharePointError("PERMISSION_DENIED", f"HTTP 403 {message}".strip(), status)
            if status == 404:
                raise SharePointError("DOCUMENT_NOT_FOUND", f"HTTP 404 {message}".strip(), status)
            if status == 429:
                raise SharePointError("THROTTLED", "HTTP 429 after retries", status)
            raise SharePointError("SHAREPOINT_ERROR", f"HTTP {status} {message}".strip(), status)

    # ------------------------------------------------------------- endpoints
    def _library_url(self):
        title = self.config.library.replace("'", "''")
        return f"{self.config.site_url}/_api/web/lists/getbytitle('{quote(title)}')"

    def verify_access(self):
        """Read-only check of site and library access. Returns non-sensitive facts."""
        web = self._get(f"{self.config.site_url}/_api/web?$select=Title,ServerRelativeUrl").json()
        library = self._get(
            self._library_url()
            + "?$select=Title,ItemCount,RootFolder/ServerRelativeUrl&$expand=RootFolder"
        ).json()
        return {
            "site_title": web.get("Title"),
            "site_path": web.get("ServerRelativeUrl"),
            "library_title": library.get("Title"),
            "library_item_count": library.get("ItemCount"),
            "library_root": (library.get("RootFolder") or {}).get("ServerRelativeUrl"),
        }

    def list_library_files(self):
        """Metadata for every file in the library (no content is downloaded).

        Filtering by FSObjType server-side exceeds the list view threshold on
        large libraries, so folders are filtered out client-side.
        """
        url = (
            self._library_url()
            + f"/items?$top={LIST_PAGE_SIZE}"
            + "&$select=Id,FileLeafRef,FileRef,FSObjType,UniqueId,"
            + "File/ETag,File/Length,File/TimeLastModified&$expand=File"
        )
        files = []
        while url:
            body = self._get(url).json()
            for item in body.get("value", []):
                if item.get("FSObjType") != 0:
                    continue
                details = item.get("File") or {}
                file_ref = item.get("FileRef") or ""
                files.append({
                    "name": item.get("FileLeafRef") or "",
                    "folder": file_ref.rsplit("/", 1)[0],
                    "unique_id": item.get("UniqueId"),
                    "list_item_id": item.get("Id"),
                    "etag": details.get("ETag"),
                    "size": int(details["Length"]) if details.get("Length") not in (None, "") else None,
                    "modified": details.get("TimeLastModified"),
                })
            url = body.get("odata.nextLink")
        return files

    def list_drive_items(self):
        """driveItems (Graph schema, SharePoint /_api/v2.0) for every file in
        the configured library: {listItemUniqueId: {drive_id, item_id, web_url, name}}.

        `web_url` is SharePoint's own URL for the file itself (never built from
        a file name). Folders are walked recursively; only GET requests.
        """
        from urllib.parse import unquote, urlparse

        root = self._get(
            self._library_url() + "?$select=RootFolder/ServerRelativeUrl&$expand=RootFolder"
        ).json()["RootFolder"]["ServerRelativeUrl"].rstrip("/").lower()
        drives = self._get(f"{self.config.site_url}/_api/v2.0/drives?$select=id,name,webUrl",
                           accept="application/json").json().get("value", [])
        drive = next((d for d in drives
                      if unquote(urlparse(d.get("webUrl", "")).path).rstrip("/").lower() == root), None)
        if drive is None:
            raise SharePointError("DRIVE_NOT_FOUND", "Configured library not found among site drives")
        items = {}
        folders = [f"{self.config.site_url}/_api/v2.0/drives/{drive['id']}/root/children"]
        while folders:
            url = folders.pop() + "?$top=999&$select=id,name,webUrl,folder,file,sharepointIds"
            while url:
                body = self._get(url, accept="application/json").json()
                for item in body.get("value", []):
                    if item.get("folder") is not None:
                        folders.append(f"{self.config.site_url}/_api/v2.0/drives/{drive['id']}/items/{item['id']}/children")
                        continue
                    unique_id = ((item.get("sharepointIds") or {}).get("listItemUniqueId") or "").lower()
                    if unique_id:
                        items[unique_id] = {
                            "drive_id": drive["id"],
                            "item_id": item.get("id"),
                            "web_url": item.get("webUrl"),
                            "name": item.get("name"),
                        }
                url = body.get("@odata.nextLink")
        return items

    def download_file(self, unique_id, max_bytes):
        """Return file bytes held in memory, addressed by its stable UniqueId."""
        response = self._get(
            f"{self.config.site_url}/_api/web/GetFileById('{unique_id}')/$value",
            stream=True,
            accept="application/octet-stream",
        )
        buffer = io.BytesIO()
        try:
            declared = response.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise SharePointError("DOCUMENT_TOO_LARGE", f"File exceeds {max_bytes} bytes")
            for chunk in response.iter_content(DOWNLOAD_CHUNK_BYTES):
                buffer.write(chunk)
                if buffer.tell() > max_bytes:
                    raise SharePointError("DOCUMENT_TOO_LARGE", f"File exceeds {max_bytes} bytes")
        except requests.RequestException as exc:
            raise SharePointError(
                "NETWORK_ERROR", f"Download interrupted: {type(exc).__name__}"
            ) from None
        finally:
            response.close()
        return buffer.getvalue()
