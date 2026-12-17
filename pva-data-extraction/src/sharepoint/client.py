"""Read-only SharePoint REST client.

Lessons applied from sharepoint-access-validator:
- SharePoint REST (not Microsoft Graph) works with the Sites.Selected grant.
- Library enumeration uses ID-range windows (ID is always indexed), because
  reducing $top alone does not avoid the 5,000 item list-view threshold.
- File_x0020_Size is not selected (it caused HTTP 400 in the paginated
  prototype); File/Length is expanded instead, with a minimal fallback.
- 403 is reported as an authorization failure and never retried or bypassed.

Only GET requests are issued.
"""

import email.utils
import random
import time
from urllib.parse import quote, urljoin, urlparse

import requests

RETRY_STATUS = {429, 500, 502, 503, 504}
THROTTLE_MARKER = "SPQueryThrottledException"

ITEM_SELECT_FULL = (
    "Id,FileSystemObjectType,FileLeafRef,FileRef,FileDirRef,Created,Modified,UniqueId,"
    "File/Length,File/UIVersionLabel,Author/Title,Editor/Title"
)
ITEM_EXPAND_FULL = "File,Author,Editor"
ITEM_SELECT_MINIMAL = "Id,FileSystemObjectType,FileLeafRef,FileRef,FileDirRef,Created,Modified,UniqueId"


class SharePointError(Exception):
    def __init__(self, message, status_code=None, url=None):
        super().__init__(message)
        self.status_code = status_code
        self.url = url


class SharePointAccessDenied(SharePointError):
    """HTTP 401/403 after token refresh: the app is not authorized."""


class SharePointNotFound(SharePointError):
    pass


class ListViewThresholdError(SharePointError):
    """SharePoint refused the query because it scans too many items."""


def _error_message(response):
    """Extract SharePoint's OData error text; never includes request headers."""
    try:
        body = response.json()
        error = body.get("odata.error") or body.get("error") or {}
        message = error.get("message")
        if isinstance(message, dict):
            message = message.get("value")
        code = error.get("code", "")
        text = f"{code}: {message}" if message else str(body)
    except ValueError:
        text = response.text or ""
    return " ".join(str(text).split())[:400]


def _retry_after_seconds(response, attempt, cap=60):
    header = response.headers.get("Retry-After") if response is not None else None
    if header:
        if header.strip().isdigit():
            return min(int(header), cap)
        try:
            when = email.utils.parsedate_to_datetime(header)
            return max(0, min(cap, when.timestamp() - time.time()))
        except (TypeError, ValueError):
            pass
    return min(2 ** attempt + random.random(), 30)


def server_relative_path_url(site_url, kind, server_relative_path, suffix=""):
    """Build GetFileByServerRelativePath / GetFolderByServerRelativePath URLs."""
    escaped = server_relative_path.replace("'", "''")
    return f"{site_url}/_api/web/{kind}(decodedurl='{quote(escaped, safe='/')}'){suffix}"


class SharePointClient:
    def __init__(self, site_url, token_provider, session=None, max_retries=5,
                 timeout=60, page_size=500, id_window=4000, sleep=time.sleep, log=None):
        self.site_url = site_url.rstrip("/")
        parsed = urlparse(self.site_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("SharePoint site URL must be an https:// URL")
        self.host = parsed.hostname
        self.scope = f"https://{self.host}/.default"
        self.token_provider = token_provider
        self.session = session or requests.Session()
        self.max_retries = max(1, max_retries)
        self.timeout = timeout
        self.page_size = page_size
        self.id_window = id_window
        self.sleep = sleep
        self.log = log or (lambda message: None)
        self.request_count = 0

    # ------------------------------------------------------------------ HTTP

    def _get(self, url, params=None, stream=False):
        refreshed = False
        last_error = None
        attempt = 0
        while attempt < self.max_retries:
            headers = {
                "Authorization": "Bearer " + self.token_provider.get_token(self.scope),
                "Accept": "application/json;odata=nometadata",
            }
            try:
                self.request_count += 1
                response = self.session.get(url, params=params, headers=headers,
                                            stream=stream, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = SharePointError(f"Network error: {type(exc).__name__}", url=url)
                self.sleep(_retry_after_seconds(None, attempt))
                attempt += 1
                continue

            status = response.status_code
            if status < 400:
                return response

            message = _error_message(response)
            response.close()

            if status == 401 and not refreshed:
                # Token may have expired mid-run; refresh once.
                self.token_provider.invalidate(self.scope)
                refreshed = True
                continue
            if status in (401, 403):
                raise SharePointAccessDenied(
                    f"HTTP {status} authorization failure. The application may need a "
                    f"site-level Sites.Selected grant for this site. {message}",
                    status_code=status, url=url)
            if status == 404:
                raise SharePointNotFound(f"HTTP 404: {message}", status_code=404, url=url)
            if THROTTLE_MARKER in message:
                raise ListViewThresholdError(f"List view threshold exceeded: {message}",
                                             status_code=status, url=url)
            if status in RETRY_STATUS:
                delay = _retry_after_seconds(response, attempt)
                self.log(f"HTTP {status}; retrying in {delay:.1f}s")
                last_error = SharePointError(f"HTTP {status}: {message}", status_code=status, url=url)
                self.sleep(delay)
                attempt += 1
                continue
            raise SharePointError(f"HTTP {status}: {message}", status_code=status, url=url)

        raise last_error or SharePointError("Request failed", url=url)

    def get_json(self, url, params=None):
        response = self._get(url, params=params)
        try:
            return response.json()
        finally:
            response.close()

    def paginate(self, url, params=None, max_pages=100000):
        seen = set()
        pages = 0
        while url:
            pages += 1
            if pages > max_pages:
                raise SharePointError("Maximum page limit reached", url=url)
            key = requests.Request("GET", url, params=params).prepare().url
            if key in seen:
                raise SharePointError("Repeated pagination URL", url=url)
            seen.add(key)

            data = self.get_json(url, params)
            if "d" in data:
                container = data["d"]
                items = container.get("results", [])
                next_url = container.get("__next")
            else:
                items = data.get("value", [])
                next_url = data.get("odata.nextLink") or data.get("@odata.nextLink")
            yield from items
            url = urljoin(url, next_url) if next_url else None
            params = None

    # ------------------------------------------------------------ Discovery

    def web_info(self):
        return self.get_json(f"{self.site_url}/_api/web", {"$select": "Title,Url,Id"})

    def list_libraries(self):
        return list(self.paginate(f"{self.site_url}/_api/web/lists", {
            "$select": "Id,Title,BaseTemplate,Hidden,ItemCount,RootFolder/ServerRelativeUrl",
            "$expand": "RootFolder",
            "$filter": "BaseTemplate eq 101",
        }))

    def get_library(self, title):
        for library in self.list_libraries():
            if library.get("Title", "").casefold() == title.casefold():
                return library
        raise SharePointNotFound(f"Library not found: {title}")

    def _max_item_id(self, list_id):
        data = self.get_json(f"{self.site_url}/_api/web/lists(guid'{list_id}')/items",
                             {"$select": "Id", "$orderby": "Id desc", "$top": 1})
        items = data.get("value", data.get("d", {}).get("results", []))
        return int(items[0]["Id"]) if items else 0

    def iter_library_items(self, list_id):
        """Yield every list item using ID-range windows below the view threshold."""
        url = f"{self.site_url}/_api/web/lists(guid'{list_id}')/items"
        max_id = self._max_item_id(list_id)
        select, expand = ITEM_SELECT_FULL, ITEM_EXPAND_FULL
        start = 1
        while start <= max_id:
            end = start + self.id_window
            params = {"$select": select, "$filter": f"Id ge {start} and Id lt {end}",
                      "$top": self.page_size}
            if expand:
                params["$expand"] = expand
            try:
                yield from self.paginate(url, params)
            except SharePointError as exc:
                if exc.status_code == 400 and expand:
                    self.log("Full field selection rejected (HTTP 400); using minimal fields")
                    select, expand = ITEM_SELECT_MINIMAL, None
                    continue
                raise
            start = end

    def iter_folder_files(self, server_relative_folder, max_depth=50, _depth=0):
        """Recursive folder walk using Folders/Files endpoints."""
        if _depth > max_depth:
            raise SharePointError(f"Maximum folder depth exceeded at {server_relative_folder}")
        base = server_relative_path_url(self.site_url, "GetFolderByServerRelativePath",
                                        server_relative_folder)
        yield from self.paginate(base + "/Files", {
            "$select": "Name,ServerRelativeUrl,Length,TimeCreated,TimeLastModified,UniqueId,UIVersionLabel"})
        for folder in self.paginate(base + "/Folders", {"$select": "Name,ServerRelativeUrl"}):
            if folder.get("Name") == "Forms" and _depth == 0:
                continue
            yield from self.iter_folder_files(folder["ServerRelativeUrl"], max_depth, _depth + 1)

    # --------------------------------------------------------------- Content

    def download(self, server_relative_url, max_bytes):
        """Stream a file into memory, aborting if it exceeds max_bytes."""
        url = server_relative_path_url(self.site_url, "GetFileByServerRelativePath",
                                       server_relative_url, "/$value")
        response = self._get(url, stream=True)
        chunks, total = [], 0
        try:
            for chunk in response.iter_content(65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise SharePointError(f"File exceeds size limit of {max_bytes} bytes")
                chunks.append(chunk)
        finally:
            response.close()
        return b"".join(chunks)

    def item_field_values(self, list_id, item_id):
        return self.get_json(
            f"{self.site_url}/_api/web/lists(guid'{list_id}')/items({item_id})/FieldValuesAsText")

    def item_permissions(self, list_id, item_id):
        """Best-effort permission metadata. Unavailable is NOT proof of no access."""
        item_url = f"{self.site_url}/_api/web/lists(guid'{list_id}')/items({item_id})"
        try:
            unique = self.get_json(item_url, {"$select": "HasUniqueRoleAssignments"}).get(
                "HasUniqueRoleAssignments")
            assignments = []
            for assignment in self.paginate(item_url + "/RoleAssignments", {
                    "$expand": "Member,RoleDefinitionBindings",
                    "$select": "Member/Title,Member/PrincipalType,RoleDefinitionBindings/Name"}):
                member = assignment.get("Member") or {}
                assignments.append({
                    "principal": member.get("Title"),
                    "principal_type": member.get("PrincipalType"),
                    "roles": [r.get("Name") for r in assignment.get("RoleDefinitionBindings") or []],
                })
            return {
                "status": "available",
                "inherited": None if unique is None else not unique,
                "assignments": assignments,
                "note": "Group membership and sharing links are not expanded.",
            }
        except SharePointError as exc:
            return {
                "status": "unavailable",
                "inherited": None,
                "assignments": [],
                "error": str(exc)[:300],
                "note": "Permission data could not be read with the current grant; "
                        "this does not mean nobody has access.",
            }
