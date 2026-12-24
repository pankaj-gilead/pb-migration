"""Opt-in cache of parsed document text, keyed by the content SHA-256.

Only parser output is stored (text, headings, tables, parse details), never the
original file. `--source replay` uses it to reprocess a previous run with the
current classification/extraction code, so accuracy changes can be measured on
exactly the same inputs without downloading from SharePoint again.

The cache holds confidential extracted text: it lives under the git-ignored
output folder and should be deleted when no longer needed.
"""

import gzip
import json
from dataclasses import asdict
from pathlib import Path

from src.utils.content_parser import ParsedContent

CACHE_VERSION = 1


class TextCache:
    def __init__(self, folder):
        self.folder = Path(folder)

    def _path(self, sha256):
        return self.folder / sha256[:2] / f"{sha256}.json.gz"

    def has(self, sha256):
        return bool(sha256) and self._path(sha256).is_file()

    def save(self, sha256, parsed):
        path = self._path(sha256)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"cache_version": CACHE_VERSION, "sha256": sha256, "parsed": asdict(parsed)}
        temp = path.with_suffix(".tmp")
        with gzip.open(temp, "wt", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, default=str)
        temp.replace(path)

    def load(self, sha256):
        if not self.has(sha256):
            return None
        with gzip.open(self._path(sha256), "rt", encoding="utf-8") as handle:
            payload = json.load(handle)
        return ParsedContent(**payload["parsed"])
