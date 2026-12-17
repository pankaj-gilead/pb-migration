import pytest

from src.sharepoint.client import (ListViewThresholdError, SharePointAccessDenied, SharePointClient,
                                   SharePointError)
from src.sharepoint.sp_reader import iter_sharepoint_documents
from tests.conftest import FakeResponse, FakeSession, FakeTokenProvider

SITE = "https://contoso.sharepoint.com/sites/demo"
LIST_ID = "11111111-2222-3333-4444-555555555555"
ROOT = "/sites/demo/Shared Documents"
LIBRARY = {"Id": LIST_ID, "Title": "Documents", "RootFolder": {"ServerRelativeUrl": ROOT}}


def make_client(handler, **kwargs):
    sleeps = []
    session = FakeSession(handler)
    client = SharePointClient(SITE, FakeTokenProvider(), session=session, sleep=sleeps.append,
                              **kwargs)
    return client, session, sleeps


def file_item(item_id, path, unique=None, size=100):
    return {"Id": item_id, "FileSystemObjectType": 0, "FileRef": path,
            "FileLeafRef": path.rsplit("/", 1)[1], "UniqueId": unique or f"uid-{item_id}",
            "Created": "2024-01-01T00:00:00Z", "Modified": "2024-02-01T00:00:00Z",
            "File": {"Length": str(size), "UIVersionLabel": "1.0"},
            "Author": {"Title": "Author A"}, "Editor": {"Title": "Editor B"}}


def library_handler(items, max_id=None):
    """Simulates /lists and ID-range /items queries."""
    def handler(url, params):
        if url.endswith("/_api/web/lists"):
            return FakeResponse(payload={"value": [LIBRARY]})
        if url.endswith("/items") and params.get("$orderby") == "Id desc":
            top = max_id if max_id is not None else max((i["Id"] for i in items), default=0)
            return FakeResponse(payload={"value": [{"Id": top}] if top else []})
        if url.endswith("/items"):
            low, high = [int(p) for p in params["$filter"].replace("Id ge ", "").split(" and Id lt ")]
            return FakeResponse(payload={"value": [i for i in items if low <= i["Id"] < high]})
        raise AssertionError(f"Unexpected URL {url}")
    return handler


def test_unauthorized_site_raises_access_denied_without_retry():
    client, session, sleeps = make_client(lambda url, params: FakeResponse(403, {"error": {"message": "denied"}}))
    with pytest.raises(SharePointAccessDenied, match="Sites.Selected"):
        client.web_info()
    assert len(session.calls) == 1 and not sleeps


def test_401_refreshes_token_once_then_succeeds():
    responses = [FakeResponse(401, {}), FakeResponse(200, {"Title": "Demo"})]
    client, session, _ = make_client(lambda url, params: responses.pop(0))
    assert client.web_info()["Title"] == "Demo"
    assert client.token_provider.invalidated == 1


def test_throttling_respects_retry_after_header():
    responses = [FakeResponse(429, {}, headers={"Retry-After": "7"}), FakeResponse(200, {"Title": "ok"})]
    client, _, sleeps = make_client(lambda url, params: responses.pop(0))
    client.web_info()
    assert sleeps == [7]


def test_persistent_server_errors_give_up_after_max_retries():
    client, session, sleeps = make_client(lambda url, params: FakeResponse(503, {}), max_retries=3)
    with pytest.raises(SharePointError):
        client.web_info()
    assert len(session.calls) == 3 and len(sleeps) == 3


def test_list_view_threshold_is_not_retried():
    body = {"odata.error": {"code": "-2147024860, Microsoft.SharePoint.SPQueryThrottledException",
                            "message": {"value": "exceeds the list view threshold"}}}
    client, session, _ = make_client(lambda url, params: FakeResponse(500, body))
    with pytest.raises(ListViewThresholdError):
        client.web_info()
    assert len(session.calls) == 1


def test_pagination_follows_next_links_and_detects_loops():
    pages = {
        f"{SITE}/_api/web/lists": {"value": [{"Id": 1}], "odata.nextLink": f"{SITE}/_api/web/lists?p=2"},
        f"{SITE}/_api/web/lists?p=2": {"value": [{"Id": 2}]},
    }
    client, _, _ = make_client(lambda url, params: FakeResponse(payload=pages[url]))
    assert [i["Id"] for i in client.paginate(f"{SITE}/_api/web/lists")] == [1, 2]

    looping = {"value": [], "odata.nextLink": f"{SITE}/_api/web/lists"}
    client, _, _ = make_client(lambda url, params: FakeResponse(payload=looping))
    with pytest.raises(SharePointError, match="Repeated"):
        list(client.paginate(f"{SITE}/_api/web/lists"))


def test_large_library_is_read_in_id_windows_below_threshold():
    items = [file_item(i, f"{ROOT}/f{i}.pdf") for i in range(1, 12001, 50)]
    client, session, _ = make_client(library_handler(items), id_window=4000)
    found = list(client.iter_library_items(LIST_ID))
    assert len(found) == len(items)
    windows = [p["$filter"] for _, p in session.calls if "$filter" in p and "Id ge" in p["$filter"]]
    assert windows == ["Id ge 1 and Id lt 4001", "Id ge 4001 and Id lt 8001", "Id ge 8001 and Id lt 12001"]


def test_full_select_falls_back_to_minimal_fields_on_http_400():
    items = [file_item(1, f"{ROOT}/a.pdf")]
    base = library_handler(items)

    def handler(url, params):
        if url.endswith("/items") and "$expand" in params:
            return FakeResponse(400, {"error": {"message": "field not supported"}})
        return base(url, params)

    client, _, _ = make_client(handler)
    assert len(list(client.iter_library_items(LIST_ID))) == 1


def test_empty_library_yields_nothing():
    client, _, _ = make_client(library_handler([]))
    assert list(iter_sharepoint_documents(client, "Documents")) == []


def test_reader_handles_nested_folders_system_files_duplicates_and_folder_scope():
    items = [
        file_item(1, f"{ROOT}/top.pdf"),
        file_item(2, f"{ROOT}/Templates Folder/a.docx"),
        file_item(3, f"{ROOT}/Templates Folder/Sub/b.docx"),
        file_item(4, f"{ROOT}/Forms/AllItems.aspx"),
        file_item(5, f"{ROOT}/Templates Folder/Sub/b-copy.docx", unique="uid-3"),  # duplicate ID
        {"Id": 6, "FileSystemObjectType": 1, "FileRef": f"{ROOT}/Templates Folder"},
    ]
    client, _, _ = make_client(library_handler(items))

    everything = list(iter_sharepoint_documents(client, "Documents"))
    assert [d.relative_path for d in everything] == [
        "top.pdf", "Templates Folder/a.docx", "Templates Folder/Sub/b.docx"]

    scoped = list(iter_sharepoint_documents(client, "Documents", folder="Templates Folder"))
    assert [d.relative_path for d in scoped] == ["a.docx", "Sub/b.docx"]
    doc = scoped[1]
    assert doc.source == "sharepoint" and doc.document_id == "uid-3"
    assert doc.size_bytes == 100 and doc.version == "1.0"
    assert doc.source_metadata["created_by"] == "Author A"
    assert doc.location["url"].startswith("https://contoso.sharepoint.com/sites/demo/Shared%20Documents/")


def test_download_enforces_size_limit():
    client, _, _ = make_client(lambda url, params: FakeResponse(content=b"x" * 5000))
    assert len(client.download(f"{ROOT}/a.pdf", max_bytes=10000)) == 5000
    with pytest.raises(SharePointError, match="size limit"):
        client.download(f"{ROOT}/a.pdf", max_bytes=1000)


def test_permission_failure_is_reported_as_unavailable_not_empty_access():
    client, _, _ = make_client(lambda url, params: FakeResponse(403, {}))
    result = client.item_permissions(LIST_ID, 1)
    assert result["status"] == "unavailable"
    assert "does not mean nobody has access" in result["note"]
