"""Read-only loaders for the Protocol, Product and Country/Territory reference lists.

Files (config.settings.REFERENCE_FOLDER / REFERENCE_FILES) are plain text, one
value per line, optionally with a header row. Loading:
  - decodes UTF-8 or UTF-8-BOM (anything else is reported, decoded as cp1252);
  - normalizes whitespace, drops blank lines and the header row;
  - de-duplicates while keeping the original value and its occurrence count;
  - classifies every entry; malformed, ambiguous and placeholder entries are
    kept and reported, never silently discarded.
Files are opened for reading only.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from config.settings import REFERENCE_FILES, REFERENCE_FOLDER

HEADERS = {
    "protocol": {"protocolnumber", "protocol number", "protocol"},
    "products": {"product name", "productname", "product", "products"},
    "territory": {"country", "countries", "territory", "country/territory"},
}
DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"


def clean(value):
    """Whitespace-normalized original value (NFC, single spaces, no padding)."""
    value = unicodedata.normalize("NFC", value).replace("\u00a0", " ")
    value = re.sub(r"\s+", " ", value).strip()
    return re.sub(r"\s+([,;])", r"\1", value)


def fold(value):
    """Case-insensitive comparison key (formatting-only normalization)."""
    value = clean(value).casefold()
    return value.translate({ord(c): "-" for c in DASHES})


@dataclass
class Entry:
    value: str                      # whitespace-normalized original text
    occurrences: int
    kind: str                       # field-specific classification
    status: str = "VALID"           # VALID | MALFORMED | AMBIGUOUS | PLACEHOLDER | MISSING_MARKER | NOT_APPLICABLE
    issues: list = field(default_factory=list)
    parts: list = field(default_factory=list)   # identifiers / products / countries inside the entry


@dataclass
class ReferenceList:
    field: str
    source: str                     # file name only (no absolute path)
    encoding: str
    header: str | None
    lines_read: int
    blank_lines: int
    duplicates_removed: int
    entries: list
    file_issues: list = field(default_factory=list)

    def by_status(self, status):
        return [e for e in self.entries if e.status == status]


def read_lines(path):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
        encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
        issues = []
    except UnicodeDecodeError:
        text, encoding = raw.decode("cp1252", errors="replace"), "cp1252"
        issues = ["File is not valid UTF-8; decoded as cp1252 (check special characters)"]
    return text.splitlines(), encoding, issues


def load_list(field_name, path):
    lines, encoding, issues = read_lines(path)
    raw_by_value = {}
    values = []
    for line in lines:
        value = clean(line)
        values.append(value)
        raw_by_value.setdefault(value, line)
    blank = sum(1 for v in values if not v)
    values = [v for v in values if v]
    header = None
    if values and values[0].casefold() in HEADERS[field_name]:
        header = values.pop(0)
    counts = Counter(values)
    unique = list(dict.fromkeys(values))
    classify = {"protocol": classify_protocol, "products": classify_product, "territory": classify_territory}[field_name]
    entries = [classify(Entry(value=v, occurrences=counts[v], kind="")) for v in unique]
    for entry in entries:
        if "\ufffd" in entry.value:
            entry.status = "MALFORMED"
            entry.issues.append("Contains an undecodable character")
        if field_name == "products" and re.search(r"\)\s{2,}[A-Za-z]", raw_by_value[entry.value]):
            # e.g. "Descovy (FTC/TAF)  ATV + Tybost (COBI) ...": two records run together.
            entry.status = "MALFORMED"
            entry.issues.append("Two products joined without a separator")
    folded = Counter(fold(e.value) for e in entries)
    for entry in entries:
        if folded[fold(entry.value)] > 1:
            entry.issues.append("Differs from another entry only by letter case or dash style")
    if field_name == "products":
        _flag_spelling_variants(entries)
    return ReferenceList(
        field=field_name, source=Path(path).name, encoding=encoding, header=header,
        lines_read=len(lines), blank_lines=blank, duplicates_removed=len(values) - len(unique),
        entries=entries, file_issues=issues,
    )


def _one_edit_apart(a, b):
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _flag_spelling_variants(entries):
    """Names one character apart (e.g. Lyvdelzi / Livdelzi) are reported, not merged."""
    names = {}
    for entry in entries:
        for part in entry.parts:
            for alias, kind in part["aliases"]:
                if (kind in ("FULL", "NAME") and len(alias) >= 6 and not re.search(r"[\d/]", alias)
                        and not alias.isupper()):
                    names.setdefault(alias.casefold(), set()).add(entry.value)
    keys = sorted(names)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if _one_edit_apart(a, b):
                for entry in entries:
                    if entry.value in names[a] | names[b]:
                        note = f"Possible spelling variant: '{a}' / '{b}' (not merged)"
                        if note not in entry.issues:
                            entry.issues.append(note)


# ---------------------------------------------------------------- protocol
STANDARD_PROTOCOL = re.compile(r"^[A-Z]{2}-[A-Z]{2}-\d{3}-\d{4}(?:-\d{2})?$")
PROTOCOL_TOKEN = re.compile(r"^(?=[A-Za-z0-9.\-]*\d)[A-Za-z0-9][A-Za-z0-9.\-]*[A-Za-z0-9]$")
PLACEHOLDER_PROTOCOL = re.compile(
    r"^(?:multiple\b.*|n/?a|tbd|none|enter a pro.*|.*\bprotocol n(?:umber)?\b.*)$", re.I)


def _protocol_part(part):
    """(identifier, description) for one '&'/','-separated part, or (None, part)."""
    part = part.strip()
    first, _, rest = part.partition(" ")
    first = first.strip("()")
    if PROTOCOL_TOKEN.match(first):
        return first.upper(), rest.strip(" ()") or None
    # Identifier written with an internal space, e.g. "NAPISTAR 1-03".
    match = re.match(r"^([A-Za-z]{2,10}) (\d[\d\-]*)$", part)
    if match:
        return f"{match.group(1)} {match.group(2)}".upper(), None
    return None, part


def classify_protocol(entry):
    value = entry.value
    entry.kind = "PROTOCOL"
    if PLACEHOLDER_PROTOCOL.match(value):
        entry.kind, entry.status = "PLACEHOLDER", "PLACEHOLDER"
        embedded = re.findall(r"[A-Z]{2}-[A-Z]{2}-\d{3}-\d{4}", value)
        if embedded:
            entry.status = "MALFORMED"
            entry.issues.append(f"Placeholder text with an embedded identifier {embedded}; not used for matching")
        else:
            entry.issues.append("Placeholder, not a protocol identifier")
        return entry
    parts = [p for p in re.split(r"\s*&\s*|\s*,\s*", value) if p.strip()]
    parsed = [_protocol_part(p) for p in parts]
    identifiers = [(i, d) for i, d in parsed if i]
    unparsed = [d for i, d in parsed if not i]
    if not identifiers:
        entry.kind, entry.status = "NOT_A_PROTOCOL", "NOT_APPLICABLE"
        entry.issues.append("No protocol identifier (drug or study name); kept for review, not used for matching")
        return entry
    if unparsed:
        entry.status = "AMBIGUOUS"
        entry.issues.append(f"Mixes identifiers with names: {unparsed}")
    for identifier, description in identifiers:
        entry.parts.append({"id": identifier, "description": description,
                            "standard": bool(STANDARD_PROTOCOL.match(identifier))})
        if re.match(r"^[A-Z]{2}-[A-Z]{2}-\d+-\d+", identifier) and not STANDARD_PROTOCOL.match(identifier):
            entry.status = "MALFORMED"
            entry.issues.append(f"{identifier}: segment lengths differ from the XX-XX-NNN-NNNN pattern")
        if re.match(r"^[A-Z]\d-[A-Z]{2}-", identifier):
            entry.status = "MALFORMED"
            entry.issues.append(f"{identifier}: digit in the letter prefix (possible O/0 or I/1 confusion); not corrected")
    if len(identifiers) > 1:
        entry.kind = "MULTIPLE_PROTOCOLS"
    return entry


# ---------------------------------------------------------------- products
PRODUCT_CODE = re.compile(r"^(?:[A-Z]{2,6}-?\d[\w\-]*|[A-Z]{2,6}\d{2,}[\w\-]*)$")
DESCRIPTION_WORDS = re.compile(
    r"\b(?:protocol|study|studies|to be used|combination product|regimen|prodrug|constituents|naive|switch|"
    r"pediatric|rBA)\b", re.I)
ASSAY_WORDS = re.compile(r"\b(?:assay|CDx|IHC|western blot|genotyping)\b", re.I)
PRODUCT_PARENS = re.compile(r"^(?P<name>[^()]+?)\s*\((?P<paren>[^()]+)\)$")
PROTOCOL_LIKE = re.compile(r"\b[A-Z]{2}-[A-Z]{2}-\d{3}-\d{4}\b")


def split_outside_parens(value, separators=(",", ";")):
    parts, depth, current = [], 0, ""
    for char in value:
        depth += char == "("
        depth -= char == ")"
        if char in separators and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    return [p.strip() for p in parts]


def product_aliases(value):
    """[(alias, alias_kind)] for one single or combination product string."""
    aliases = [(value, "FULL")]
    match = PRODUCT_PARENS.match(value)
    name = value
    if match:
        name, paren = match.group("name").strip(), match.group("paren").strip()
        aliases.append((name, "NAME"))
        if PRODUCT_CODE.match(paren):
            aliases.append((paren, "CODE"))
        elif re.fullmatch(r"[A-Z0-9/\- ]{2,}", paren):
            aliases.append((paren, "ABBREVIATION"))
        else:
            aliases.append((paren, "GENERIC"))
    code = re.match(r"^(?P<code>[A-Z]{2,6}-\d{3,5}[A-Z0-9]*)\s+(?P<rest>[A-Za-z].*)$", name)
    if code:
        aliases.append((code.group("code"), "CODE"))
        aliases.append((code.group("rest"), "NAME"))
    return aliases


def classify_product(entry):
    value = entry.value
    if value.count("(") != value.count(")"):
        entry.status = "MALFORMED"
        entry.issues.append("Unbalanced parentheses")
    if value.endswith((",", ";", "/")):
        entry.status = "MALFORMED"
        entry.issues.append("Ends with a separator (truncated list)")
    if ASSAY_WORDS.search(value):
        entry.kind = "ASSAY"
        entry.issues.append("Assay or diagnostic, not a medicinal product; exact match only")
        return entry
    if DESCRIPTION_WORDS.search(value) or PROTOCOL_LIKE.search(value):
        entry.kind = "DESCRIPTION"
        entry.issues.append("Descriptive record (protocol, study or usage); exact match only")
        return entry
    parts = [p for p in split_outside_parens(value) if p]
    if len(parts) > 1 or " + " in value:
        entry.kind = "MULTI_PRODUCT"
        parts = [q.strip() for p in parts for q in p.split(" + ") if q.strip()]
    else:
        entry.kind = "COMBINATION" if "/" in PRODUCT_PARENS.sub(r"\g<name>", value) else "SINGLE"
    for part in parts:
        entry.parts.append({"product": part, "aliases": product_aliases(part)})
    return entry


# --------------------------------------------------------------- territory
REGIONS = {"multiple countries", "asia", "european union"}
MISSING_MARKERS = {"na", "n/a"}


def classify_territory(entry):
    value = entry.value
    parts = [p.strip() for p in re.split(r"[,;]", value)]
    if any(not p for p in parts):
        entry.status = "MALFORMED"
        entry.issues.append("Empty item in country list")
    parts = [p for p in parts if p]
    if value.casefold() in MISSING_MARKERS:
        entry.kind, entry.status = "MISSING_MARKER", "MISSING_MARKER"
        entry.issues.append("NA marks a missing value; not a country")
        return entry
    duplicates = [p for p, n in Counter(parts).items() if n > 1]
    if duplicates:
        entry.issues.append(f"Repeated countries in one entry: {duplicates}")
    entry.kind = "MULTI_COUNTRY" if len(parts) > 1 else (
        "REGION" if value.casefold() in REGIONS else "COUNTRY")
    for part in parts:
        kind = "REGION" if part.casefold() in REGIONS else (
            "MISSING_MARKER" if part.casefold() in MISSING_MARKERS else "COUNTRY")
        entry.parts.append({"country": part, "kind": kind})
    return entry


# ----------------------------------------------------------------- loading
@lru_cache(maxsize=8)
def _load_cached(folder, signature):
    lists, missing = {}, []
    for field_name, file_name in REFERENCE_FILES.items():
        path = Path(folder) / file_name
        if path.is_file():
            lists[field_name] = load_list(field_name, path)
        else:
            missing.append(file_name)
    return lists, missing


def load_references(folder=None):
    """({field: ReferenceList}, [missing file names]); cached until files change."""
    folder = Path(folder or REFERENCE_FOLDER)
    signature = tuple(
        (name, (folder / name).stat().st_mtime if (folder / name).is_file() else None)
        for name in REFERENCE_FILES.values()
    )
    return _load_cached(str(folder), signature)
