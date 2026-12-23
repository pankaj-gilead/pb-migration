"""Catalog of local sample templates, derived from the same inventory the
template matcher uses (repository/template_repository.json, whose entries name
files in TEMPLATE_FOLDER). Templates are addressed by opaque IDs; file paths
never leave the backend.
"""

import hashlib
import json
import re
from pathlib import Path

from config.settings import (
    EXACT_TEMPLATE_IDENTIFICATION_VERIFIED, TEMPLATE_FOLDER, TEMPLATE_REPOSITORY_FILE,
)

VERIFIED_MATCH = "VERIFIED_MATCH"
UNVERIFIED_CANDIDATE = "UNVERIFIED_CANDIDATE"
NO_TEMPLATE_MATCH = "NO_TEMPLATE_MATCH"
PREVIEW_FORMATS = {".docx": "docx", ".pdf": "pdf"}
TEMPLATE_ID = re.compile(r"^tpl_[0-9a-f]{12}$")


def template_id(file_name):
    return "tpl_" + hashlib.sha256(file_name.encode("utf-8")).hexdigest()[:12]


def load_catalog(repository_file=TEMPLATE_REPOSITORY_FILE, template_folder=TEMPLATE_FOLDER):
    """{template_id: entry} for every template the matcher can propose."""
    try:
        with Path(repository_file).open(encoding="utf-8") as handle:
            repository = json.load(handle)
    except (OSError, ValueError):
        return {}
    catalog = {}
    for entry in repository if isinstance(repository, list) else []:
        file_name = entry.get("file_name")
        if not file_name:
            continue
        identifier = template_id(file_name)
        catalog[identifier] = {
            "template_id": identifier,
            "template_name": entry.get("template_name") or Path(file_name).stem,
            "file_name": file_name,
            "template_type": entry.get("template_type"),
            "format": Path(file_name).suffix.lower().lstrip("."),
            "preview_supported": Path(file_name).suffix.lower() in PREVIEW_FORMATS,
            "available": resolve_template_file(file_name, template_folder) is not None,
        }
    return catalog


def resolve_template_file(file_name, template_folder=TEMPLATE_FOLDER):
    """Path of a catalogued template inside TEMPLATE_FOLDER, or None.

    Only plain file names are accepted and the resolved path must stay inside
    the template folder (no traversal, no symlink escape).
    """
    if not file_name or Path(file_name).name != file_name or file_name in (".", ".."):
        return None
    base = Path(template_folder).resolve()
    candidate = (base / file_name).resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def verification_status(candidates):
    if not candidates:
        return NO_TEMPLATE_MATCH
    return VERIFIED_MATCH if EXACT_TEMPLATE_IDENTIFICATION_VERIFIED else UNVERIFIED_CANDIDATE


def describe_candidates(candidates, catalog, match_method):
    """Ranked candidates with catalog IDs; rank order is preserved."""
    status = verification_status(candidates)
    described = []
    for rank, candidate in enumerate(candidates or [], start=1):
        identifier = template_id(candidate.get("template") or "")
        entry = catalog.get(identifier)
        described.append({
            "rank": rank,
            "template_id": identifier if entry else None,
            "template_name": entry["template_name"] if entry else candidate.get("template"),
            "file_name": candidate.get("template"),
            "template_type": entry["template_type"] if entry else None,
            "format": entry["format"] if entry else Path(candidate.get("template") or "").suffix.lower().lstrip("."),
            "score": candidate.get("score"),
            "match_method": match_method,
            "verification_status": status,
            "preview_available": bool(entry and entry["available"] and entry["preview_supported"]),
        })
    return described
