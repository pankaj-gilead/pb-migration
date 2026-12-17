"""Local folder document source (Mode B)."""

from datetime import datetime, timezone
from pathlib import Path

from src.ingestion.models import SourceDocument


def _iso(timestamp):
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def iter_local_documents(root, recursive=True):
    """Return an iterator of SourceDocument objects for every file under `root`.

    The folder is validated immediately; files are discovered lazily.
    Unsupported files are still yielded so the pipeline can report them.
    Content is read only when the pipeline calls load_content().
    """
    root = Path(root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Document folder not found: {root}")
    return _walk(root, recursive)


def _walk(root, recursive):
    pattern = root.rglob("*") if recursive else root.glob("*")
    for path in sorted((p for p in pattern if p.is_file()), key=lambda p: str(p).lower()):
        stat = path.stat()
        relative = path.relative_to(root).as_posix()
        yield SourceDocument(
            source="local",
            document_id=relative,
            file_name=path.name,
            relative_path=relative,
            size_bytes=stat.st_size,
            created=_iso(stat.st_ctime),
            modified=_iso(stat.st_mtime),
            location={"root": str(root), "folder": path.parent.relative_to(root).as_posix()},
            content_loader=path.read_bytes,
        )
