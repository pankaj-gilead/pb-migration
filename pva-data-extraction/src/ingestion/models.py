"""Common document representation shared by the local and SharePoint sources.

Both sources yield SourceDocument objects so the parser, classifier, metadata
extractor, and template matcher never need to know where a file came from.
"""

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Callable, Optional


@dataclass
class SourceDocument:
    source: str                      # "local" or "sharepoint"
    document_id: str                 # Stable ID: SharePoint UniqueId or local relative path
    file_name: str
    relative_path: str               # Path relative to the scanned root, "/" separated
    size_bytes: Optional[int] = None
    created: Optional[str] = None
    modified: Optional[str] = None
    version: Optional[str] = None
    location: dict = field(default_factory=dict)       # site, library, folder, url, local path
    source_metadata: dict = field(default_factory=dict)  # Authors, custom columns, etc.
    permissions: dict = field(default_factory=dict)
    # Lazily fetches bytes so content is only held in memory while processed.
    content_loader: Optional[Callable[[], bytes]] = field(default=None, repr=False, compare=False)
    # Replay mode only: the previous run's processing record (status, content_sha256, reason).
    replay: Optional[dict] = field(default=None, repr=False, compare=False)

    @property
    def extension(self):
        return PurePosixPath(self.file_name).suffix.lower()

    @property
    def change_key(self):
        """Value used for incremental processing; changes when the file changes."""
        return f"{self.modified or ''}|{self.size_bytes or ''}|{self.version or ''}"

    def load_content(self):
        if self.content_loader is None:
            raise RuntimeError("No content loader available for this document")
        return self.content_loader()

    def describe(self):
        """Serializable file-level metadata (never includes content)."""
        return {
            "source": self.source,
            "document_id": self.document_id,
            "file_name": self.file_name,
            "file_extension": self.extension,
            "relative_path": self.relative_path,
            "size_bytes": self.size_bytes,
            "created": self.created,
            "modified": self.modified,
            "version": self.version,
            **{f"location_{k}": v for k, v in self.location.items()},
        }
