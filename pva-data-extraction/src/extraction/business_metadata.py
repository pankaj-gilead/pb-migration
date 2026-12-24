"""Field-level business and SDEA metadata with evidence.

Builds on the existing rule-based extractors in metadata_extractor.py and adds,
for every field: value, value_type, source, evidence, method, confidence and
review_status.

value_type:
    explicit   - stated in the document (labelled field or clear phrase)
    normalized - an explicit value mapped to a standard vocabulary
    inferred   - derived indirectly (filename, family, product knowledge)
    missing    - not found; value is None

confidence is categorical and rule-based, NOT a calibrated probability:
    high   - labelled field or unambiguous title phrase
    medium - explicit phrase in body text, or normalized from explicit text
    low    - inferred from filename, family, or reference mappings

review_status:
    accepted         - explicit, single value, high/medium confidence
    review_required  - inferred, conflicting, or low confidence
    missing          - nothing found
"""

import re
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, cast

from src.extraction import metadata_extractor as legacy
from src.extraction import reference_data
from src.utils.text_normalize import normalize_text

EVIDENCE_WINDOW = 80
MAX_EVIDENCE_CHARS = 240

MONTHS = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
          r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
DATE = (
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s*(?:day\s+of\s+)?" + MONTHS + r"\.?,?\s*\d{4}"
    r"|" + MONTHS + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}"
    r"|\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})"
)

FAMILY_DOCUMENT_TYPES = {
    "PVA_AGREEMENT": "Pharmacovigilance Agreement",
    "SDEA_AGREEMENT": "Safety Data Exchange Agreement",
    "PVA_CONTACT_LIST": "Contact List",
    "PVA_NOTIFICATION": "PVA Notification",
    "SDEA_CONTACT_LIST": "Contact List",
    "CTSRP_AGREEMENT": "Clinical Trial Safety Reporting Procedure",
    "CTSRP_CHECKLIST": "CTSRP Checklist",
    "CTSRP_CONTACT_LIST": "Contact List",
    "AGREEMENT_SUMMARY": "Agreement Summary",
    "INTERNAL_MEMO": "Internal Memo",
    "LETTER_OF_INTENT": "Letter of Intent",
    "ACRD": "Allocated Country Responsibility Document",
    "MPTL": "Medicinal Products and Territories List",
    "WORK_ORDER": "Work Order",
}

SAFETY_FAMILIES = {"PVA_AGREEMENT", "SDEA_AGREEMENT", "PVA_CONTACT_LIST", "PVA_NOTIFICATION",
                   "SDEA_CONTACT_LIST", "CTSRP_AGREEMENT", "CTSRP_CHECKLIST", "CTSRP_CONTACT_LIST",
                   "AGREEMENT_SUMMARY", "ACRD", "MPTL"}
# Non-agreement families: when identified by title or file name, their type wins over agreement
# phrases quoted in their header.
SUPPORTING_FAMILIES = {"PVA_CONTACT_LIST", "SDEA_CONTACT_LIST", "CTSRP_CONTACT_LIST", "PVA_NOTIFICATION",
                       "CTSRP_CHECKLIST", "AGREEMENT_SUMMARY", "INTERNAL_MEMO", "LETTER_OF_INTENT", "MPTL", "ACRD",
                       "WORK_ORDER"}

# Display fallback for metadata_extractor.extract_product (catalog brand names, upper case); the
# product catalog in config/reference_data/products.json is used first.
PRODUCT_DISPLAY = {
    "AMBISOME": "AmBisome", "ATRIPLA": "Atripla", "TRUVADA": "Truvada", "VIREAD": "Viread",
    "BIKTARVY": "Biktarvy", "VEKLURY": "Veklury", "DESCOVY": "Descovy", "HARVONI": "Harvoni",
    "EPCLUSA": "Epclusa",
}
PRODUCT_THERAPEUTIC_AREA = {
    "AMBISOME": "Infectious Disease (Antifungal)",
    "ATRIPLA": "HIV", "TRUVADA": "HIV", "VIREAD": "HIV / Hepatitis B", "BIKTARVY": "HIV",
    "DESCOVY": "HIV", "VEKLURY": "COVID-19", "HARVONI": "Hepatitis C", "EPCLUSA": "Hepatitis C",
}
_DEVELOPMENT_CODE = re.compile(r"^(?:GS|KITE|KTE|TUB|VIR|INT|IDE|DF|AVZO|STAR)-?\d", re.IGNORECASE)


def _whole_text_product(entry):
    """Products searched anywhere in the text: catalog products, and product-master generics
    (comparators such as prednisone or paclitaxel) only when named by a development code.
    Generic comparators are still taken from 'Medicinal Product(s): ...' definitions and labels."""
    if entry.get("catalog_source") != "product_master":
        return True
    return bool(_DEVELOPMENT_CODE.match(entry["brand"]) or entry["kind"] == "alias")
# Nature of relationship implied by the third party type when nothing more specific is found.
TYPE_RELATIONSHIP = {
    "Distributor": "Distribution",
    "Licensee": "Licensing",
    "Contract Research Organization (CRO)": "Clinical Trial Services",
    "Co-Development / Collaboration Partner": "Collaboration / Co-Development",
    "Co-Promotion / Co-Marketing Partner": "Co-Promotion",
    "Supplier / Manufacturer": "Supply / Manufacturing",
    "Service Provider / Vendor": "Services",
}

FIELD_GROUPS = {
    "business": ["third_party_type", "third_party_category", "country_territory",
                 "nature_of_relationship", "therapeutic_area", "service_line_category",
                 "type_of_document"],
    "sdea": ["main_business_agreement", "organization", "protocol", "effective_date", "products"],
    "additional": ["third_party_name", "agreement_title", "agreement_type", "agreement_status",
                   "agreement_version", "execution_date", "expiration_date", "agreement_parties",
                   "related_agreement", "related_agreement_date", "product_names",
                   "active_ingredients", "regulatory_responsibilities",
                   "safety_reporting_timelines", "termination_conditions",
                   "contractual_obligations", "financial_terms"],
}


# ---------------------------------------------------------------- helpers

def _clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _evidence(text, start, end):
    snippet = _clean(text[max(0, start - EVIDENCE_WINDOW):end + EVIDENCE_WINDOW])
    return snippet[:MAX_EVIDENCE_CHARS]


def _evidence_for(text, value):
    if not value:
        return None
    match = re.search(re.escape(str(value)), text, re.IGNORECASE)
    return _evidence(text, match.start(), match.end()) if match else None


def normalize_date(raw):
    """Return ISO date or None. Ambiguous numeric dates are not normalized."""
    if not raw:
        return None
    value = re.sub(r"(\d)(st|nd|rd|th)", r"\1", raw.strip(), flags=re.IGNORECASE)
    value = re.sub(r"\bday\s+of\s+", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\bSept\b", "Sep", value, flags=re.IGNORECASE)
    value = re.sub(r"(?<=\d)(?=[A-Za-z])|(?<=[A-Za-z])(?=\d)", " ", value)
    value = _clean(value.replace(",", " ").replace(".", " "))
    for fmt in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%Y-%m-%d", "%d %b %y", "%d %B %y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    # Numeric dates only when unambiguous: 7/27/2026 (US) or 27/7/2026 (day first); 5/6/2026 stays as is.
    numeric = re.fullmatch(r"(\d{1,2})[/ -](\d{1,2})[/ -](\d{4})", raw.strip())
    if numeric:
        first, second, year = map(int, numeric.groups())
        month, day = (first, second) if second > 12 >= first else (second, first) if first > 12 >= second else (0, 0)
        try:
            return datetime(year, month, day).date().isoformat() if month else None
        except ValueError:
            return None
    return None


def field(value=None, value_type="missing", source=None, evidence=None, method=None,
          confidence=None, review_status=None, alternatives=None, note=None):
    """One extracted field: value, how it was found (type, source, evidence, method, confidence) and
    its review status. Explicit/normalized values with high or medium confidence are accepted."""
    if value in (None, "", []):
        value, value_type, confidence = None, "missing", None
        review_status = review_status or "missing"
    elif review_status is None:
        accepted = value_type in ("explicit", "normalized") and confidence in ("high", "medium")
        review_status = "accepted" if accepted else "review_required"
    result = {"value": value, "value_type": value_type, "source": source, "evidence": evidence,
              "method": method, "confidence": confidence, "review_status": review_status}
    if alternatives:
        result["alternatives"] = alternatives
        result["review_status"] = "review_required"
    if note:
        result["note"] = note
    return result


def _labelled(text, labels):
    for label in labels:
        match = re.search(r"(?im)^\s*" + re.escape(label) + r"\s*[:\-]\s*([^\r\n]{1,200})", text)
        if match and match.group(1).strip():
            return match.group(1).strip(), _evidence(text, match.start(), match.end())
    return None, None


def _find_dates(text, phrase_pattern):
    """Return (raw_date, evidence, start) for dates following a phrase."""
    results = []
    for match in re.finditer(phrase_pattern + r"\s*[:\-]?\s*(?:on\s+|as\s+of\s+)?(" + DATE + r")",
                             text, re.IGNORECASE):
        results.append((match.group(1), _evidence(text, match.start(), match.end()), match.start()))
    return results


def _dedupe_dates(candidates):
    seen, output = {}, []
    for raw, evidence, *_ in candidates:
        key = normalize_date(raw) or _clean(raw).casefold()
        if key not in seen:
            seen[key] = True
            output.append((raw, evidence))
    return output


_OCR_DIGITS = str.maketrans({"I": "1", "l": "1", "|": "1", "O": "0", "o": "0"})


def fix_ocr_digits(text):
    """Correct letters OCR commonly reads instead of digits, only inside dates.

    e.g. "June IO, 2004" -> "June 10, 2004", "1O March 2008" -> "10 March 2008".
    Tokens must contain at least one real digit or match a month/year pattern,
    so ordinary words are not changed.
    """
    def repair(match):
        return match.group(1) + match.group(2).translate(_OCR_DIGITS) + match.group(3)

    text = re.sub(r"(\b" + MONTHS + r"\.?\s+)([0-9IlO|]{1,2})(,?\s+\d{4}\b)", repair, text)
    text = re.sub(r"(\b)([0-9IlO|]{1,2})((?:st|nd|rd|th)?\s+" + MONTHS + r"\.?,?\s+\d{4}\b)",
                  lambda m: repair(m) if any(c.isdigit() for c in m.group(2)) or len(m.group(2)) == 2
                  else m.group(0), text)
    return text


def _drop_department_prefixes(organizations):
    """Remove entries like 'Global Drug Safety, Gilead Sciences, Inc' when the
    company itself ('Gilead Sciences, Inc') is also in the list."""
    keys = [o.casefold() for o in organizations]
    return [org for org, key in zip(organizations, keys)
            if not any(other != key and key.endswith(", " + other) for other in keys)]


def _apply_ocr_review(fields):
    """Values read from OCR text can contain recognition errors: lower confidence one
    level and require review for every non-missing field."""
    lower = {"high": "medium", "medium": "low", "low": "low"}
    for data in fields.values():
        if data.get("value") is None:
            continue
        data["confidence"] = lower.get(data.get("confidence"), data.get("confidence"))
        data["review_status"] = "review_required"
        data["source"] = f"{data.get('source')} (OCR)" if data.get("source") == "document_text" else data.get("source")
    return fields


# --------------------------------------------------------- field rules

def _related_agreement(text):
    title_part = (r"((?:First\s+)?(?:Amended\s+and\s+Restated|Amended\s*&\s*Restated|License|Licen[cs]ing|"
                  r"Distribution|Supply|Collaboration|Co-Promotion|Master\s+Services|Development)"
                  r"(?:\s+[A-Za-z&]+){0,4}?\s+Agreement)"
                  r"(?:\s*\([^)]{0,80}\))?(?:\s+(?:between|by and between)[^.;]{0,120}?)?")
    date_part = r"\s*,?\s*(?:dated|effective|entered\s+into\s+on|executed\s+on)\s+(?:as\s+of\s+)?(" + DATE + r")"
    alias_part = r"(?:\s*\(\s*[\"“”']?([A-Za-z][A-Za-z &\-]{2,60}?)[\"“”']?\s*\))?"
    # Prefer a reference that carries a date; an optional date group would let the
    # regex stop early and miss "... between them dated <date>".
    for pattern in (title_part + date_part + alias_part, title_part + r"()" + alias_part):
        for match in re.finditer(pattern, text, re.IGNORECASE):
            title = _clean(match.group(1))
            if re.search(r"SAFETY\s+DATA\s+EXCHANGE|PHARMACOVIGILANCE", title, re.IGNORECASE):
                continue
            return title, match.group(2) or None, _evidence(text, match.start(), match.end()), match.group(3)
    return None, None, None, None


def _organizations(text):
    found = legacy.extract_organization(text)
    if found:
        return found, "legacy_extract_organization", "explicit", "medium"
    labelled = legacy.extract_docx_metadata(text).get("organization") or []
    if labelled:
        return labelled, "labelled_fields", "explicit", "high"
    suffix = (r"(?:Inc\.?|Ltd\.?|Limited|LLC|GmbH|AG|plc|S\.A\.|Corporation|Company|Co\.,?\s*Ltd\.?)"
              r"(?![A-Za-z])")
    header = _clean(text[:4000])
    names = []
    for match in re.finditer(r"\b((?:(?:[A-Z][A-Za-z\-]+|&|Co\.),?\s+){1,6}?)(" + suffix + r")", header):
        name = _clean(f"{match.group(1).strip(' ,')}, {match.group(2)}")
        if match.group(2) == "Company":
            name = name.replace(", Company", " Company")
        name = re.sub(r"^(?:And|Between|By|The|This|Agreement)\s+", "", name)
        if name.casefold() not in [n.casefold() for n in names]:
            names.append(name)
    return legacy.validate_organizations(names), "legal_suffix_pattern", "inferred", "low"


def _filename_date(file_stem, keywords):
    """Date after a keyword in the file name: 'effective 17 Sept 07', 'eff 10Dec2025', 'Eff 30May23'."""
    name = _file_name_text(file_stem or "")
    compact_date = r"\d{1,2}\s?" + MONTHS + r"[a-z]*\.?\s?(?:\d{4}|\d{2})(?!\d)"
    match = re.search(r"\b(?:" + keywords + r")\w*\.?\s+(?:date\s+)?(" + DATE + r"|" + compact_date + r")", name,
                      re.IGNORECASE)
    return match.group(1) if match else None


def _snippets(text, pattern, limit):
    output = []
    for match in re.finditer(pattern, text, re.IGNORECASE):
        snippet = _evidence(text, match.start(), match.end())
        if snippet not in output:
            output.append(snippet)
        if len(output) >= limit:
            break
    return output


def _file_name_text(stem):
    """'1258_15July12_LF Asia Group-Thailand PVA v2.0' -> '15July12 LF Asia Group-Thailand PVA v2.0'."""
    return _clean(re.sub(r"^\d+_", "", stem).replace("_", " "))


# ------------------------------------------------- numbered sections and clauses

# Clause numbers as printed or as OCR reads them: "17.1.", "5.2.1", "5 2 1", "8 114" is not handled.
_CLAUSE_START = re.compile(r"(?<![\d.\w/])(\d{1,2}(?:[.\s]\d{1,2}){1,3})\.?\s+(?=[A-Z\"“(])")
_TOP_HEADING = re.compile(r"(?<![\d.\w/])(\d{1,2})\.?\s+([A-Z][A-Z,/&\-]+(?:\s+[A-Z][A-Z,/&\-]*){0,9})(?=\s+\S)")
_PARTY = (r"(?:Gilead|Dist[a-z]{5,9}|Each\s+Party|Both\s+Parties|The\s+Parties|Either\s+Party|CRO|Licensee|"
          r"Licensor|Partner|Company|Sponsor|Vendor|Supplier|MAH)")
_OBLIGATION_VERB = re.compile(r"\b(?:will|shall|must|agrees?|is\s+responsible|are\s+responsible|undertakes?)\b",
                              re.IGNORECASE)


def _numbered_clauses(text):
    """[(number '17.1', top section 17, clause text)] in document order (table of contents excluded)."""
    starts = [(m.start(), m.end(), re.sub(r"\s+", ".", m.group(1))) for m in _CLAUSE_START.finditer(text)]
    clauses = []
    for i, (_, end, number) in enumerate(starts):
        stop = starts[i + 1][0] if i + 1 < len(starts) else min(len(text), end + 1500)
        body = _clean(text[end:stop])
        body = re.sub(r"\s*Page\s+\d+\s+of\s*\d+.*$", "", body)  # running page footer
        if len(body) < 25 or re.search(r"\.{5,}", body):  # TOC lines ("5.2 Exchange ...... 9")
            continue
        clauses.append((number, int(number.split(".")[0]), body[:700]))
    return clauses


def _section_heading(text, keyword_pattern):
    """(number, heading) of the numbered top-level section whose heading matches keyword_pattern."""
    best = None
    for match in _TOP_HEADING.finditer(text):
        heading = _clean(match.group(2))
        if re.search(keyword_pattern, heading) and len(heading) >= 6:
            # The body heading (not the TOC entry) is followed by its first clause "N.1".
            following = text[match.end():match.end() + 1500]
            if re.search(r"(?<![\d.])" + match.group(1) + r"[.\s]1\b", following):
                best = (int(match.group(1)), heading)
    return best


def _section_clauses(text, clauses, keyword_pattern, limit=8):
    found = _section_heading(text, keyword_pattern)
    if not found:
        return [], None
    number, heading = found
    items = [f"{n} {body}" for n, top, body in clauses if top == number]
    return items[:limit], f"{number}. {heading}"


_REGULATORY_HEADINGS = (r"SPONTANEOUS|INDIVIDUAL\s+CASE|ICSR|PERIODIC|PSUR|PBRER|SIGNAL|EMERGING|RISK\s+MANAGEMENT|"
                        r"REGULATORY|LABEL|CLINICAL\s+STUD|LITERATURE")


def _regulatory_sections(text, clauses, per_section=2):
    """'5. SPONTANEOUS SAFETY DATA ...: [5.2 Exchange of ICSRs; 5.4 PSURs] 5.3.2 Distributor will ...'."""
    seen, items = set(), []
    for match in _TOP_HEADING.finditer(text):
        heading, number = _clean(match.group(2)), int(match.group(1))
        if number in seen or not re.search(_REGULATORY_HEADINGS, heading):
            continue
        if not re.search(r"(?<![\d.])" + match.group(1) + r"[.\s]1\b", text[match.end():match.end() + 1500]):
            continue  # table of contents entry
        seen.add(number)
        section = [(n, body) for n, top, body in clauses if top == number]
        titles = [f"{n} {body}" for n, body in section if n.count(".") == 1 and len(body) <= 90]
        bodies = [f"{n} {body[:300]}" for n, body in section
                  if re.match(_PARTY, body) and _OBLIGATION_VERB.search(body)][:per_section]
        if titles or bodies:
            items.append(f"{number}. {heading}: " + (f"[{'; '.join(titles[:8])}] " if titles else "")
                         + " | ".join(bodies))
    return items


def _party_clauses(clauses, organizations=(), limit=40):
    """Numbered clauses that start with a responsible party and state an obligation, with the clause number."""
    names = {re.split(r"[\s,]+", o.strip())[0] for o in organizations if o and len(o.strip()) >= 3}
    names = [re.escape(n) for n in names if len(n) >= 3 and n.casefold() != "gilead"]
    party = re.compile(r"(" + _PARTY + ("|" + "|".join(names) if names else "") + r")\b")
    items = []
    for number, _, body in clauses:
        match = party.match(body)
        if match and _OBLIGATION_VERB.search(body[:200]):
            items.append(f"{number} [{_clean(match.group(1))}] {body[:400]}")
        if len(items) >= limit:
            break
    return items


_EXCHANGE_TABLE = re.compile(
    r"Table\s+\d+\s*:?\s*Timelines?\s+for\s+(?:Exchange|Reporting)\s*:?\s*From\s+(\w+)\s+to\s+(\w+)(.{0,2500}?)"
    r"(?=Table\s+\d+|Page\s+\d+\s+of|\s\d{1,2}(?:\.\d{1,2}){1,2}\.?\s+[A-Z][a-z]|$)",
    re.IGNORECASE | re.DOTALL)
_ROW = re.compile(
    r"(.{8,300}?)\s+(?:No\s+lat\w*\s+than\s+|Within\s+)?(\d{1,3})\s+"
    r"(?=Sou\w*|CIOMS|E-?mail|Line|Med\w*|Fax|Secu\w*|Elec\w*|PDF|Expedit\w*|Copy|As\s+per)", re.IGNORECASE)
_FORMAT_PREFIX = re.compile(
    r"^(?:(?:Sou\w*\s+Documentation|CIOMS-?I|Line\s+Listing|MedWatch|PDF|Copy)\s*)?"
    r"(?:(?:E-?mail|Fax|Secu\w*\s+E-?mail|Electronic\w*)\s*(?:o\w\s+(?:Fax|E-?mail))?\s*)?", re.IGNORECASE)


def _exchange_tables(text):
    """'Distributor -> Gilead: All Fatal/Life-threatening AEs ...: 3 calendar days' from exchange tables."""
    items = []
    for table in _EXCHANGE_TABLE.finditer(text):
        source, target, body = table.group(1), table.group(2), table.group(3)
        unit = "business days" if re.search(r"Business\s+Days", body[:250], re.IGNORECASE) else "calendar days"
        body = re.split(r"Means\s+of\s+Exchange|Format\s+Means", body, maxsplit=1, flags=re.IGNORECASE)[-1]
        for row in _ROW.finditer(body):
            category = _clean(_FORMAT_PREFIX.sub("", _clean(row.group(1)))).strip(" *")
            category = re.sub(r"^(?:of\s+)?Exchange\s+", "", category, flags=re.IGNORECASE)
            if len(category) < 6 or re.match(r"(?i)for\s+the\s+avoidance|\* ?reports\s+with", category):
                continue
            items.append(f"{source} → {target}: {category}: {row.group(2)} {unit}")
    return items[:20]


def _mptl_countries(text):
    """Countries listed in an MPTL, excluding Gilead's own addresses (letterhead, signature block)."""
    found = reference_data.find_territories(text, include_regions=False)
    gilead_starts = set()
    for mention in re.finditer(r"Gilead\s+Sciences", text, re.IGNORECASE):
        following = [start for _, _, start, _ in found if 0 <= start - mention.end() <= 200]
        if following:
            gilead_starts.add(following[0])
    return [name for name, _, start, _ in found if start not in gilead_starts]


def _partner_address_countries(text):
    """Countries in a contact list that are not part of a Gilead address (within 250 characters
    after a 'Gilead' mention), most frequent first."""
    gilead = [m.end() for m in re.finditer(r"Gilead", text, re.IGNORECASE)]
    counts = {}
    for name, _, start, _ in reference_data.find_territory_occurrences(text, include_regions=False):
        if any(0 <= start - g <= 250 for g in gilead):
            continue
        counts[name] = counts.get(name, 0) + 1
    return sorted(counts, key=lambda n: -counts[n])


_PRODUCT_ALIAS_DEFINITION = re.compile(
    r"\b(?:for|regarding|concerning)\s+((?:[A-Z][A-Za-z0-9\-]{1,20}(?:\s+|\s*,\s*|\s+and\s+)){1,6}?)"
    r"\(\s*[\"“”']?(?:[A-Z][a-z]+\s+)?Medicinal\s+Products?[\"“”']?\s*\)")
_PRODUCT_DEFINITION = re.compile(
    r"\b(?:Investigational\s+)?Medicinal\s+Products?(?:\s*\(s\))?\s*:\s*"
    r"(.{2,200}?)(?=\s+[A-Z][A-Za-z\-]*(?:\s+[A-Za-z\-]+){0,4}\s*:|\.\s|;|$)", re.DOTALL)


def _defined_products(text):
    """Products named by a 'Medicinal Product(s): X, Y' definition, or by '... for X and Y ("Kite Medicinal
    Products")'; catalog products shown by brand."""
    matches = list(_PRODUCT_DEFINITION.finditer(text)) + list(_PRODUCT_ALIAS_DEFINITION.finditer(text[:20000]))
    for match in matches:
        raw = _clean(match.group(1))
        if re.search(r"\b(?:means|defined|herein|refer|listed|set forth|appendix|any|the)\b", raw, re.IGNORECASE):
            continue
        values = []
        for part in re.split(r"\s*(?:,|;|\band\b|\s/\s)\s*", raw):
            part = part.strip(" ()")
            if len(part) < 2 or not re.search(r"[A-Za-z]", part):
                continue
            found = reference_data.find_products(part)
            # A product is a name or code ("GS-5885", "Trodelvy"), not a sentence: definitions such as
            # "Counterfeit Medicinal Product: One that is deliberately mislabeled" are skipped.
            if not found and (len(part.split()) > 4 or re.search(r"\b(?:that|is|are|which|with|of|by|to)\b", part)):
                values = []
                break
            value = found[0]["value"] if len(found) == 1 else part
            if value not in values:
                values.append(value)
        if values and len(values) <= 10:
            return values, _evidence(text, match.start(), match.end())
    return [], None


_TERRITORY_DEFINITION = re.compile(
    r"[\"“”']?\bTerritor(?:y|ies)\b[\"“”']?\s*(?:shall\s+)?(?:means?|refers?\s+to|includes?|comprises?)\s*:?\s*"
    r"(.{3,500}?)(?:\.\s|;|$)", re.IGNORECASE | re.DOTALL)
_TERRITORY_CONTEXT = re.compile(
    r"\b(?:in|for|within|throughout)\s+the\s+(?:territory|territories|countries|country)\s+of\s+(.{3,200}?)(?:[.;:]|$)"
    r"|\bTerritor(?:y|ies)\s*:\s*(.{3,200}?)(?:\.\s|;|$)", re.IGNORECASE | re.DOTALL)
_ALLOCATED_COUNTRY = re.compile(
    r"\bAllocated\s+(?:Countr(?:y|ies)|Territor(?:y|ies))\s+for\s+which\b.{0,250}?\b(?:is|are|in)\s+"
    r"(.{3,300}?)(?:\.\s|;|$)"
    r"|\bresponsibilities\s+for\s+the\s+following\s+countr(?:y|ies)\s*:?\s*"
    r"(.{3,400}?)(?=\s\d+(?:\.\d+)*\.?\s+[A-Z]{3,}|\.\s|;|$)",
    re.IGNORECASE | re.DOTALL)
_ALLOCATED_APPENDIX = re.compile(
    r"\b(?:CRO\s+)?ALLOCATED\s+(?:COUNTR(?:Y|IES)|TERRITOR(?:Y|IES))\s+FOR\s+"
    r"(?:SAFETY\s+|REGULATORY\s+)*(?:SAFETY\s+)?REPORTING\b"
    r"|\b(?:APPENDIX|ANNEX)\s+\w+\s*[.:]\s*(?:[A-Z,]+\s+){0,3}ALLOCATED\s+(?:COUNTR(?:Y|IES)|TERRITOR(?:Y|IES))\b",
    re.IGNORECASE)
_INCORPORATION = re.compile(
    r"(?:organi[sz]ed|incorporated|existing|registered)\s+under\s+the\s+laws\s+of\s+(?:the\s+)?"
    r"(.{3,60}?)(?:[,;(]|\bwith\b|\bhaving\b|$)"
    r"|having\s+(?:its|a)\s+(?:principal|registered)\s+(?:place\s+of\s+business|office)\s+(?:at|in)\s+"
    r"(.{5,200}?)(?:\(|\"|“|\bhereinafter\b|;|$)",
    re.IGNORECASE | re.DOTALL)


def _gilead_address_mention(text, start):
    """True when a country mention is part of a Gilead address (within 250 characters after 'Gilead')."""
    window = text[max(0, start - 250):start]
    return bool(re.search(r"Gilead", window, re.IGNORECASE))


def _apply_contract_countries(current, text, stem, contract_id):
    """Search the contract's registered countries (SDEA ContractLocation) in the document.

    - Adds `register_check` to the field: registered countries, which of them the document names
      (with evidence), which it does not, and extracted countries that are not registered.
    - When the document defines no territory (missing, or only inferred from an address/file name),
      the registered countries it names outside Gilead's own addresses become the value.
    """
    expected, regions = reference_data.contract_countries(contract_id)
    if not expected and not regions:
        return current
    found = reference_data.search_countries(text, expected)
    in_text, evidence = [], []
    for name, spans in sorted(found.items(), key=lambda item: item[1][0][0]):
        spans = [s for s in spans if not _gilead_address_mention(text, s[0])] or spans
        in_text.append(name)
        evidence.append(_evidence(text, spans[0][0], spans[0][1]))
    title_names = [t[0] for t in reference_data.find_territories(_file_name_text(stem), include_regions=False)]
    in_title = [n for n in expected if n in title_names]
    extracted = [reference_data.canonical_country(v) for v in (current.get("value") or [])]
    check = {
        "contract_id": str(contract_id),
        "registered": expected + regions,
        "found_in_document": in_text,
        "found_in_file_name": in_title,
        "not_found": [n for n in expected if n not in in_text and n not in in_title],
        "extracted_not_registered": [n for n in extracted if n not in expected and n not in regions],
        "evidence": evidence[:5],
    }
    named = [n for n in in_text if any(not _gilead_address_mention(text, s[0]) for s in found[n])]
    weak = current.get("value") in (None, [], "") or current.get("value_type") == "inferred"
    # None of the extracted countries is registered (e.g. a Gilead/partner address country was taken)
    # while registered countries are named outside Gilead addresses.
    no_overlap = bool(extracted) and set(extracted).isdisjoint(set(expected) | set(regions))
    if (weak and (named or in_title)) or (no_overlap and named):
        values = list(dict.fromkeys(named + in_title))
        previous = current.get("value") if no_overlap and not weak else None
        current = field(values, "explicit", "document_text" if named else "filename",
                        "; ".join(evidence[:3]) or stem, "contract_location_search", "medium",
                        alternatives=[{"value": previous, "method": current.get("method")}] if previous else None,
                        note=("Registered countries of the contract named in the document"
                              + (f"; not named: {', '.join(check['not_found'])}" if check["not_found"] else "")
                              + (f"; replaces extracted {', '.join(map(str, previous))} (not registered)"
                                 if previous else "")))
    elif current.get("value") and check["extracted_not_registered"]:
        current = dict(current, review_status="review_required",
                       note="; ".join(filter(None, [current.get("note"),
                                                    "Not registered for the contract: "
                                                    + ", ".join(check["extracted_not_registered"])])))
    return {**current, "register_check": check}


def _apply_contract_products(current, text, stem, contract_id):
    """Search the contract's registered products (SDEA ContractProduct) in the document.

    - Adds `register_check`: registered products (master names), which the document names (brand,
      INN, development code or SDEA code, any case/typography), which it does not, and extracted
      products that are not registered for the contract.
    - When the document names no product (or only by an abbreviation / its file name), the registered
      products it names become the value.
    """
    registered = reference_data.contract_products(contract_id)
    if not registered:
        return current
    registered_molecules = {reference_data.product_molecule(b) for row in registered for b in row.get("products", [])}
    # The same molecule under another name counts: Veklury / remdesivir / GS-5734, Sunlenca / GS-6207.
    brands = reference_data.brands_with_molecules(registered_molecules)
    in_text = reference_data.search_products(text, brands)
    in_title = reference_data.search_products(_file_name_text(stem), brands)

    def names(found):
        molecules = {reference_data.product_molecule(b) for b in found}
        return [row["name"] for row in registered
                if any(reference_data.product_molecule(b) in molecules for b in row.get("products", []))]

    extracted_molecules = {m for value in (current.get("value") or []) for m in reference_data.molecule_keys(value)}
    unregistered = [str(v) for v in (current.get("value") or [])
                    if reference_data.molecule_keys(v).isdisjoint(registered_molecules)]
    found_names, title_names = names(in_text), names(in_title)
    check = {
        "contract_id": str(contract_id),
        "registered": [row["name"] for row in registered],
        "found_in_document": found_names,
        "found_in_file_name": title_names,
        "not_found": [row["name"] for row in registered
                      if row["name"] not in found_names and row["name"] not in title_names],
        "extracted_not_registered": unregistered,
        "evidence": [_evidence(text, e["start"], e["end"]) for e in sorted(in_text.values(),
                                                                           key=lambda e: e["start"])][:5],
    }
    weak = current.get("value") in (None, [], "") or current.get("value_type") == "inferred"
    # Nothing extracted is registered for the contract, but registered products are named in the text:
    # the extraction picked up the wrong mentions (e.g. a comparator or another program's product).
    no_overlap = bool(current.get("value")) and extracted_molecules.isdisjoint(registered_molecules)
    found = in_text or in_title
    if (weak or (no_overlap and in_text)) and found:
        entries = sorted(found.values(), key=lambda e: e["start"])
        values = list(dict.fromkeys(e["value"] for e in entries))
        previous = current.get("value") if no_overlap and not weak else None
        current = field(values, "explicit", "document_text" if in_text else "filename",
                        "; ".join(check["evidence"][:3]) or stem, "contract_product_search", "medium",
                        review_status="review_required" if previous else None,
                        alternatives=[{"value": previous, "method": current.get("method")}] if previous else None,
                        note="Registered products of the contract named in the "
                             + ("document" if in_text else "file name")
                             + (f"; replaces extracted {', '.join(map(str, previous))} (not registered)"
                                if previous else ""))
    elif current.get("value") and unregistered and extracted_molecules:
        current = dict(current, review_status="review_required",
                       note="; ".join(filter(None, [current.get("note"),
                                                    "Not registered for the contract: " + ", ".join(unregistered)])))
    return {**current, "register_check": check}


def _territory_field(text, stem):
    """Country/Territory, strongest evidence first:
    labelled field > 'Territory means ...' definition > territory context phrases (legacy) >
    country of the third party's incorporation/address (inferred) > file name (inferred)."""
    labelled = legacy.extract_docx_metadata(text).get("territory") or []
    if labelled:
        names = [t[0] for value in labelled for t in reference_data.find_territories(value)]
        values = list(dict.fromkeys(names)) or labelled
        return field(values, "explicit", "document_text", _evidence_for(text, labelled[0]), "labelled_fields", "high")

    for match in _TERRITORY_DEFINITION.finditer(text):
        found = reference_data.find_territories(match.group(1))
        if found:
            return field([t[0] for t in found], "explicit", "document_text",
                         _evidence(text, match.start(), match.end()), "territory_definition", "high")

    # CTSRP: "The Allocated Country for which CRO has ... as of the Effective Date is Japan", or
    # "... are detailed in Appendix 2" with the countries listed under "CRO ALLOCATED COUNTRIES".
    for match in _ALLOCATED_COUNTRY.finditer(text):
        found = reference_data.find_territories(match.group(1) or match.group(2) or "", include_regions=False)
        if found:
            return field([t[0] for t in found], "explicit", "document_text",
                         _evidence(text, match.start(), match.end()), "allocated_country_statement", "high")
    appendix = None
    for candidate in _ALLOCATED_APPENDIX.finditer(text):
        # The appendix itself, not its table-of-contents entry ("... REPORTING ........ 27").
        if not re.match(r"\s*\.{4,}", text[candidate.end():candidate.end() + 12]):
            appendix = candidate
    if appendix is not None:
        block = text[appendix.end():appendix.end() + 3000]
        block = re.split(r"\b(?:APPENDIX|ANNEX)\s+(?:\d|[A-Z]{3,}\b)", block, maxsplit=1)[0]
        found = reference_data.find_territories(block, include_regions=False)
        if found:
            return field([t[0] for t in found], "explicit", "document_text",
                         _evidence(text, appendix.start(), appendix.end() + 120), "allocated_countries_appendix",
                         "medium")

    found, evidence = [], []
    for match in _TERRITORY_CONTEXT.finditer(text):
        for name, *_ in reference_data.find_territories(match.group(1) or match.group(2) or ""):
            if name not in found:
                found.append(name)
                evidence.append(_evidence(text, match.start(), match.end()))
    legacy_found = [t for t in legacy.extract_territory(text) if t not in found]
    if found or legacy_found:
        values = found + legacy_found
        return field(values, "explicit", "document_text",
                     "; ".join(evidence[:3]) or "; ".join(filter(None, (_evidence_for(text, t) for t in values[:3]))),
                     "territory_context_patterns", "medium")

    countries, evidence = [], []
    for match in _INCORPORATION.finditer(text[:20000]):
        before = text[max(0, match.start() - 200):match.start()]
        if re.search(r"Gilead", before[-120:], re.IGNORECASE):
            continue  # The Gilead entity's own country is not the relationship's territory.
        for name, kind, *_ in reference_data.find_territories(match.group(1) or match.group(2) or "",
                                                               include_regions=False)[-1:]:
            if name not in countries:
                countries.append(name)
                evidence.append(_evidence(text, match.start(), match.end()))
    if countries:
        return field(countries, "inferred", "document_text", "; ".join(evidence[:3]),
                     "third_party_country_of_incorporation", "low",
                     note="Country of the third party; the agreement does not define a territory explicitly")

    # Letters (terminations, amendments) open with the addressee's address. Gilead's own address
    # (letterhead) is the first country after a "Gilead Sciences" mention and is skipped.
    head = text[:800]
    head_countries = reference_data.find_territories(head, include_regions=False)
    gilead_country_starts = set()
    for mention in re.finditer(r"Gilead\s+Sciences", head, re.IGNORECASE):
        following = [start for _, _, start, _ in head_countries if 0 <= start - mention.end() <= 200]
        if following:
            gilead_country_starts.add(following[0])
    address = [(name, start) for name, kind, start, _ in head_countries if start not in gilead_country_starts]
    if address:
        name, start = address[0]
        return field([name], "inferred", "document_text", _evidence(head, start, start + len(name)),
                     "third_party_address_country", "low",
                     note="Country in the addressee's address; the document does not define a territory")

    file_countries = [t[0] for t in reference_data.find_territories(_file_name_text(stem), include_regions=False)]
    if file_countries:
        return field(file_countries, "inferred", "filename", stem, "filename_territory", "low")
    # Last resort: a country in the parties/notice addresses that is not a Gilead address.
    partner = _partner_address_countries(text[:6000])[:1]
    if partner:
        return field(partner, "inferred", "document_text", _evidence_for(text, partner[0]),
                     "partner_address_country", "low",
                     note="Country in a non-Gilead address; the agreement does not define a territory")
    return field()


_CURRENCY = r"(?:USD|US\s?\$|U\.S\.\s?\$|EUR|GBP|JPY|CHF|CAD|AUD|INR|€|£|¥|\$)"
_AMOUNT = r"\d{1,3}(?:[,.]\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
_SCALE = r"(?:\s?(?:million|thousand|billion|mn|bn|[mMkK])\b)?"
_MONEY = re.compile(
    r"(" + _CURRENCY + r")\s?(?<![\d.,])(" + _AMOUNT + r")(" + _SCALE + r")"
    r"|(?<![\d.,])(" + _AMOUNT + r")(" + _SCALE + r")\s?(USD|EUR|GBP|CHF|JPY|dollars|euros|pounds)\b", re.IGNORECASE)
_FINANCIAL_CONTEXT = re.compile(r"\b(?:fees?|payments?|pay(?:able)?|costs?|price|value|compensation|invoice|budget|"
                                r"royalt|reimburs|consideration|amount|charges?|rate)", re.IGNORECASE)
_PERIODS = [("annual", r"per\s+(?:annum|year)|annual(?:ly)?|yearly|each\s+year|p\.a\."),
            ("monthly", r"per\s+month|monthly|each\s+month"), ("quarterly", r"quarterly|per\s+quarter"),
            ("per case", r"per\s+(?:case|report|ICSR)"), ("per hour", r"per\s+hour|hourly")]


def _financial_terms(text, limit=10):
    """Monetary amounts with a financial context word nearby: contract values, fees, annual amounts."""
    values, evidence = [], []
    for match in _MONEY.finditer(text):
        window = text[max(0, match.start() - 150):match.end() + 150]
        if not _FINANCIAL_CONTEXT.search(window):
            continue
        currency = (match.group(1) or match.group(6) or "").upper().replace(" ", "")
        currency = {"$": "USD", "US$": "USD", "U.S.$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY",
                    "DOLLARS": "USD", "EUROS": "EUR", "POUNDS": "GBP"}.get(currency, currency)
        number = match.group(2) or match.group(4) or ""
        scale = (match.group(3) or match.group(5) or "").strip()
        if not re.search(r"[1-9]", number):
            continue  # "USD 0.00" is not a contract value.
        if not scale and float(re.sub(r"[,.](?=\d{3}\b)", "", number).replace(",", "") or 0) < 100:
            continue  # "$5" next to the word "fee" is a section or clause number, not an amount.
        amount = number + (match.group(3) or match.group(5) or "")
        period = next((name for name, pattern in _PERIODS if re.search(pattern, window, re.IGNORECASE)), None)
        value = f"{currency} {amount.strip()}" + (f" ({period})" if period else "")
        if value not in values:
            values.append(value)
            evidence.append(_evidence(text, match.start(), match.end()))
        if len(values) >= limit:
            break
    return values, evidence


_OBLIGATION_HEADING = re.compile(r"\b(?:obligations|responsibilities|duties)\s+of\s+(?:the\s+)?(?:parties|[A-Z]\w+)"
                                 r"|\b(?:contractual\s+)?obligations\b", re.IGNORECASE)
_ROLE_PARTIES = (r"Gilead|[Tt]he\s+(?:Distributor|Licensee|Licensor|Partner|CRO|Company|Vendor|Supplier|"
                 r"Marketing\s+Authori[sz]ation\s+Holder|MAH|Part(?:y|ies))|[Ee]ach\s+[Pp]arty|[Bb]oth\s+[Pp]arties")


def _contractual_obligations(text, organizations=(), limit=15):
    """'<Party>: <obligation>' sentences, preferring the obligations/responsibilities section.

    Parties are Gilead, role words (the Distributor, each Party, ...) and the first word of each
    extracted organization name (e.g. "Aspen" for "Aspen Pharmacare Holdings Ltd").
    """
    names = {re.split(r"[\s,]+", o.strip())[0] for o in organizations if o and len(o.strip()) >= 3}
    names = sorted((n for n in names if len(n) >= 3 and n.casefold() != "gilead"), key=len, reverse=True)
    parties = _ROLE_PARTIES + "".join("|" + re.escape(n) + r"(?:\s+[A-Z][\w&\-]+){0,3}" for n in names)
    pattern = re.compile(r"\b(" + parties + r")\s+(?:shall|will|must|agrees?\s+to|(?:is|are)\s+responsible\s+for)"
                         r"\s+([^.;]{15,300})[.;]")
    heading = _OBLIGATION_HEADING.search(text)
    scope = text[heading.start():heading.start() + 60000] if heading else text
    values, evidence = [], []
    for match in pattern.finditer(scope):
        value = f"{_clean(match.group(1))}: {_clean(match.group(2))}"
        if value not in values:
            values.append(value)
            evidence.append(_evidence(scope, match.start(), match.end()))
        if len(values) >= limit:
            break
    return values, evidence, (_clean(heading.group(0)) if heading else None)


_FULL_TITLE = re.compile(
    r"(?:(?:First|Second|Third)\s+)?(?:Amended\s+(?:and|&)\s+Restated\s+)?"
    r"(?:Pharmacovigilance\s+Agreement|Safety\s+Data\s+Exchange\s+Agreement|Clinical\s+Trial\s+Safety\s+Reporting\s+"
    r"Procedure|Safety\s+Reporting\s+Procedure|Memorandum\s+of\s+Understanding)", re.IGNORECASE)
_SIGNATURE_BLOCK = re.compile(r"IN\s+WITNESS\s+WHEREOF|SIGNED\s+for\s+and\s+on\s+behalf|Signature\s*:", re.IGNORECASE)


def _latest_signature_date(text):
    """(iso date, evidence) of the latest date in the signature block, when the agreement defines its
    Effective Date as the latest signature date. None otherwise."""
    if not re.search(r"latest\s+(?:signature|date\s+of\s+signature)|last\s+signature"
                     r"|date\s+of\s+the\s+last\s+signature", text, re.IGNORECASE):
        return None
    block = None
    for block in _SIGNATURE_BLOCK.finditer(text):
        pass
    if block is None:
        return None
    window = text[block.start():block.start() + 2500]
    window = re.split(r"APPENDIX\s+(?:ONE|1|A)\b|ANNEX\s+(?:ONE|1|A)\b", window, maxsplit=1, flags=re.IGNORECASE)[0]
    dates = [(normalize_date(m.group(1)), m) for m in re.finditer(r"(" + DATE + r")", window, re.IGNORECASE)]
    dates = [(d, m) for d, m in dates if d]
    if not dates:
        return None
    latest, match = max(dates, key=lambda item: item[0])
    return latest, _evidence(window, match.start(), match.end())


_TITLE_PARTNER = re.compile(
    r"\bGilead(?:\s+Sciences)?(?:,?\s+Inc\.?)?\s*(?:&|and)\s+"
    r"((?!the\b|its\b)[A-Z][A-Za-z0-9.&\-]*(?:\s+[A-Z][A-Za-z0-9.&\-]*){0,4}?)"
    r"\s+(?:for\b|Effective\b|Safety\b|Clinical\b|Version\b)")
_FILE_NAME_STOP = re.compile(
    r"\b(?:SDEA?|SDE|PVA|CTSRP|SRP|MPTL|ACRD|Contacts?|Agreement|Amendment|Summary|Notification|Email|E-mail|"
    r"Memo|MOU|FINAL|DRAFT|Abbr?\w*|Distributor|for|updated?|v\d[\w.]*|eff\w*|executed|signed|sigs|"
    r"fully|execution|termination|letter|contract|signatures?|amended|restated|safety|sections?|english|trans\w*|"
    r"HK|JP|US|UK|EU|\d{1,2}\s?[A-Za-z]{3,9}\s?\d{2,4})\b",
    re.IGNORECASE)
# CROs commonly named in CTSRP file names ("CTSRP GS-US-544-5905-02 w PPD").
KNOWN_CROS = ("PPD", "PRA", "ICON", "IQVIA", "Parexel", "Syneos", "Covance", "Labcorp", "Medpace", "MPI",
              "PSI", "Fortrea", "Novotech", "Quintiles", "INC Research", "Klinera", "Axonal", "ClinStar", "PRAKK")
# Gilead group companies are never the third party.
GILEAD_GROUP = re.compile(r"\bGILEAD\b|\bKITE\s+PHARMA\b|\bKITE,?\s+A\s+GILEAD\b|\bGSJ\b", re.IGNORECASE)


def _file_name_partner(stem):
    """Company named in the file name: 'Aspen SDEA for TDF ...' -> 'Aspen', '... w PPD_v1.0' -> 'PPD'."""
    name = _file_name_text(stem)
    # Leading study/protocol codes and dates: "GS-US-196-0116 Roche SDEA", "15July12 LF Asia ...".
    name = re.sub(r"^(?:(?:G[SX]|CO|KT|IMMU)[- ]?[A-Z]{0,2}[- ]?\d{2,3}[- ]?\d{3,4}(?:-\d+)?"
                  r"|\d{1,2}\s?[A-Za-z]{3,9}\s?\d{2,4})\s+", "", name, flags=re.IGNORECASE)
    name = re.sub(r"\([^)]*\)", " ", name)  # "DAIDS(A5257) ISR" -> "DAIDS ISR"
    with_match = re.search(r"\b(?:w|with)\s+([A-Z][A-Za-z&]+(?:\s+[A-Z][A-Za-z&]+)?)", name)
    if with_match and not _FILE_NAME_STOP.fullmatch(with_match.group(1).split()[0]):
        return with_match.group(1)
    cro = next((c for c in KNOWN_CROS if re.search(r"\b" + re.escape(c) + r"\b", name)), None)
    if cro:
        return cro
    stop = _FILE_NAME_STOP.search(name)
    if stop and stop.start() == 0:
        # "PVA BMS-Gilead ATV-COBI Final": the company follows the leading keyword.
        rest = name[stop.end():]
        following = _FILE_NAME_STOP.search(rest)
        name = rest[:following.start()] if following else rest
        stop = None
    candidate = _clean(name[:stop.start()] if stop else name).strip(" -,&")
    candidate = re.sub(r"(?i)[\s-]*\bGilead\b[\s-]*", " ", candidate).strip(" -,&")
    products = reference_data.find_products(candidate)
    if products and products[0]["start"] > 0:  # "BMS ATV-COBI" -> "BMS"
        candidate = candidate[:products[0]["start"]].strip(" -,&")
    acronym = re.fullmatch(r"[A-Z]{2}", candidate or "")
    if ((len(candidate) < 3 and not acronym) or re.search(r"\d", candidate) or re.match(r"(?i)G[SX]-", candidate)
            or reference_data.find_territories(candidate) and len(candidate.split()) == 1):
        return None
    return candidate


def extract_business_metadata(text, file_name, classification, legacy_metadata=None,
                              source_metadata=None, ocr=False, contract_id=None):
    """Return {field_name: field_dict} for all FIELD_GROUPS fields.

    ocr=True: text came from OCR; date look-alike characters are corrected and
    every extracted value is downgraded one confidence level and sent to review.
    contract_id: the register ContractID; the countries registered for the contract
    (contract_locations.json) are searched in the text and compared with the extracted territory.
    """
    text = normalize_text(text or "")
    if ocr:
        text = fix_ocr_digits(text)
    legacy_metadata = legacy_metadata or {}
    source_metadata = source_metadata or {}
    family = (classification or {}).get("family")
    stem = normalize_text(PurePosixPath(file_name).stem)
    header = _clean(text[:1500]).upper()
    fields = {}

    # Document type ------------------------------------------------------
    supporting_family = family in SUPPORTING_FAMILIES and \
        (classification or {}).get("classification_method") in ("TITLE", "FILE_NAME")
    if supporting_family:
        # e.g. "Japan Tobacco SDEA ... Notification email": an e-mail about an SDEA, not an SDEA.
        fields["type_of_document"] = field(FAMILY_DOCUMENT_TYPES[cast(str, family)], "normalized", "classification",
                                           ", ".join(classification.get("matched_terms", [])[:5]),
                                           f"family_mapping:{classification.get('classification_method')}",
                                           "high" if classification.get("classification_method") == "TITLE"
                                           else "medium")
    elif re.search(r"SAFETY DATA EXCHANGE AGREEMENT|SDE AGREEMENT", header) and "CONTACT" not in header[:200]:
        if re.search(r"\bSUMMARY\b", header[:300]):
            fields["type_of_document"] = field("Agreement Summary", "explicit", "document_text",
                                               header[:200], "title_phrase", "high")
        else:
            fields["type_of_document"] = field("Safety Data Exchange Agreement", "explicit", "document_text",
                                               _evidence_for(text, "SAFETY DATA EXCHANGE") or header[:200],
                                               "title_phrase", "high")
    elif re.search(r"AGREEMENT SUMMARY|SDEA SUMMARY", header):
        fields["type_of_document"] = field("Agreement Summary", "explicit", "document_text",
                                           header[:200], "title_phrase", "high")
    elif re.search(r"\bTERMINATION\b", header[:400]):
        fields["type_of_document"] = field("Termination Document", "explicit", "document_text",
                                           header[:200], "title_phrase", "medium")
    elif family in FAMILY_DOCUMENT_TYPES:
        fields["type_of_document"] = field(FAMILY_DOCUMENT_TYPES[family], "normalized", "classification",
                                           ", ".join(classification.get("matched_terms", [])[:5]),
                                           f"family_mapping:{classification.get('classification_method')}",
                                           "high" if classification.get("classification_method") == "TITLE"
                                           else "medium")
    elif re.search(r"\bSDEA?\b|SDE Agreement", stem, re.IGNORECASE):
        fields["type_of_document"] = field("Safety Data Exchange Agreement", "inferred", "filename", stem,
                                           "filename_pattern", "low")
    else:
        fields["type_of_document"] = field()
    doc_type = fields["type_of_document"]["value"]

    # Title / version ------------------------------------------------------
    title = legacy.extract_agreement_title(text)
    full_title = _FULL_TITLE.search(text[:1500])
    if full_title and (not title or len(_clean(full_title.group(0))) > len(title)):
        # "Amended and Restated Pharmacovigilance Agreement" rather than "PHARMACOVIGILANCE AGREEMENT".
        title = _clean(full_title.group(0))
    fields["agreement_title"] = field(title, "explicit", "document_text", _evidence_for(text, title),
                                      "title_phrase", "high")
    version = legacy.extract_version(text)
    if version:
        fields["agreement_version"] = field(version, "explicit", "document_text",
                                            _evidence_for(text, version), "legacy_extract_version", "medium")
    else:
        # Underscores are word characters, so "_v5.0_" only matches once they become spaces.
        match = re.search(r"\b(?:v|ver|version)\.?\s*(\d+(?:[. ]\d+)?)\b", _file_name_text(stem), re.IGNORECASE)
        fields["agreement_version"] = field(match.group(1).replace(" ", ".") if match else None, "inferred",
                                            "filename", stem, "filename_pattern", "low")

    # Related / main business agreement ------------------------------------
    rel_title, rel_date_raw, rel_evidence, rel_alias = _related_agreement(text)
    fields["related_agreement"] = field(rel_title, "explicit", "document_text", rel_evidence,
                                        "related_agreement_pattern", "medium",
                                        note=f'Referred to as "{rel_alias}"' if rel_alias else None)
    rel_date_iso = normalize_date(rel_date_raw)
    fields["related_agreement_date"] = field(rel_date_iso or rel_date_raw, "explicit", "document_text",
                                             rel_evidence, "related_agreement_pattern", "medium")
    fields["main_business_agreement"] = field(rel_title, "explicit", "document_text", rel_evidence,
                                              "related_agreement_pattern", "medium",
                                              note=f"Dated {rel_date_iso or rel_date_raw}" if rel_date_raw else None)

    # Dates -----------------------------------------------------------------
    effective = _find_dates(text, r"(?:effective\s+date(?:\s+of\s+(?:this\s+)?agreement)?|"
                                  r"effective\s+as\s+of|shall\s+(?:become|be)\s+effective(?:\s+on)?)")
    labelled_eff, labelled_eff_evidence = _labelled(text, ["Effective Date of Agreement", "Effective Date"])
    candidates = []
    # The date must start the labelled value: in flattened PDF/OCR text the "line" can run on into
    # e.g. "Supersedes: ... Agreement 17 December 2007", which is not the effective date.
    labelled_date = re.match(r"\s*(" + DATE + r")", labelled_eff or "", re.IGNORECASE)
    if labelled_date:
        candidates.append((labelled_date.group(1), labelled_eff_evidence))
    candidates.extend(effective)
    rejected_note = None
    legacy_eff = legacy_metadata.get("effective_date") or legacy.extract_effective_date(text)
    if legacy_eff:
        if rel_date_iso and normalize_date(legacy_eff) == rel_date_iso:
            rejected_note = (f"Legacy extractor value '{legacy_eff}' rejected: it is the related "
                             "agreement date, not the effective date.")
        else:
            candidates.append((legacy_eff, _evidence_for(text, legacy_eff)))
    unique = [c for c in _dedupe_dates(candidates)
              if not (rel_date_iso and normalize_date(c[0]) == rel_date_iso)]
    # The register's file names state the effective date of the final document ("..._v8.0 eff_date 03Feb2026",
    # "Effective 28 January 2020"): that is the primary source; the agreement text confirms or contradicts it.
    file_eff_raw = _filename_date(stem, r"eff")
    file_eff = normalize_date(file_eff_raw) if file_eff_raw else None
    text_dates = [normalize_date(r) or r for r, _ in unique]
    if file_eff:
        if file_eff in text_dates:
            evidence = unique[text_dates.index(file_eff)][1]
            fields["effective_date"] = field(file_eff, "explicit", "filename", f"{stem} | {evidence}",
                                             "filename_effective_date", "high",
                                             note="File name and agreement text state the same effective date")
        else:
            fields["effective_date"] = field(
                file_eff, "explicit", "filename", stem, "filename_effective_date", "medium",
                alternatives=text_dates or None,
                note="; ".join(filter(None, [rejected_note, "Effective date from the file name" + (
                    f"; the text states {', '.join(text_dates[:3])}" if text_dates else "")])))
    elif unique:
        raw, evidence = unique[0]
        effective_iso = normalize_date(raw) or raw
        fields["effective_date"] = field(effective_iso, "explicit", "document_text", evidence,
                                         "effective_date_phrase", "high" if labelled_eff else "medium",
                                         alternatives=text_dates[1:],
                                         note=rejected_note)
    else:
        signature = _latest_signature_date(text)
        if signature:
            fields["effective_date"] = field(
                signature[0], "explicit", "document_text", signature[1], "latest_signature_date", "medium",
                note="The agreement defines the Effective Date as the latest signature date")
        else:
            fields["effective_date"] = field(note=rejected_note or "Not explicitly established in the text.")

    executed = _find_dates(text, r"(?:executed|signed)(?:\s+(?:on|as\s+of))?")
    executed = _dedupe_dates(executed)
    if executed:
        raw, evidence = executed[0]
        fields["execution_date"] = field(normalize_date(raw) or raw, "explicit", "document_text", evidence,
                                         "execution_phrase", "medium",
                                         alternatives=[normalize_date(r) or r for r, _ in executed[1:]])
    else:
        file_exec = _filename_date(stem, r"executed|signed")
        fields["execution_date"] = field(normalize_date(file_exec) or file_exec, "inferred", "filename", stem,
                                         "filename_pattern", "low")

    expiry = _dedupe_dates(_find_dates(
        text, r"(?:expiration\s+date|expiry\s+date|shall\s+expire(?:\s+on)?|expires(?:\s+on)?)"))
    fields["expiration_date"] = field(normalize_date(expiry[0][0]) or expiry[0][0] if expiry else None,
                                      "explicit", "document_text", expiry[0][1] if expiry else None,
                                      "expiration_phrase", "medium")

    # Parties ---------------------------------------------------------------
    orgs, org_method, org_type, org_conf = _organizations(text)
    orgs = _drop_department_prefixes(orgs)
    org_evidence = "; ".join(filter(None, (_evidence_for(text, o) for o in orgs[:3]))) or None
    fields["organization"] = field(orgs, org_type, "document_text", org_evidence, org_method, org_conf)
    fields["agreement_parties"] = field(orgs, org_type, "document_text", org_evidence, org_method, org_conf)
    third_parties = [o for o in orgs if not GILEAD_GROUP.search(o)]
    partner = _file_name_partner(stem)
    confirmed = None
    if partner:
        key = re.sub(r"[^a-z0-9]", "", partner.split()[0].casefold())
        confirmed = next((o for o in third_parties
                          if key and len(key) >= 3 and key in re.sub(r"[^a-z0-9]", "", o.casefold())), None)
    if confirmed:
        # The organization named in the text is also the company named in the file name.
        fields["third_party_name"] = field(
            confirmed, "explicit", "document_text", _evidence_for(text, confirmed),
            f"{org_method}+file_name_confirmation", "high" if org_conf == "high" else "medium",
            alternatives=[o for o in third_parties if o != confirmed])
    elif third_parties:
        fields["third_party_name"] = field(
            third_parties[0], org_type, "document_text", _evidence_for(text, third_parties[0]),
            f"{org_method}+exclude_gilead", org_conf, alternatives=third_parties[1:],
            note=f"File name names '{partner}'" if partner else None)
    elif match := _TITLE_PARTNER.search(text[:3000]):
        # CTSRP title: "Safety Reporting Procedure Gilead & PRA for GS-US-259-0116".
        fields["third_party_name"] = field(_clean(match.group(1)), "explicit", "document_text",
                                           _evidence(text, match.start(), match.end()), "title_gilead_and_partner",
                                           "medium")
    else:
        fields["third_party_name"] = field(partner, "inferred", "filename", stem, "filename_partner", "low")

    # Products ---------------------------------------------------------------
    labelled_products = legacy.extract_docx_metadata(text).get("products") or []
    defined_products, defined_evidence = _defined_products(text)
    catalog = [p for p in reference_data.find_products(text) if _whole_text_product(p)]
    explicit_catalog = [p for p in catalog if p["kind"] != "abbreviation"]
    product_keys = legacy.extract_product(text)
    file_products = [] if catalog else reference_data.find_products(_file_name_text(stem))
    if labelled_products:
        products = labelled_products
        fields["products"] = field(products, "explicit", "document_text",
                                   _evidence_for(text, products[0]), "labelled_fields", "high")
    elif defined_products:
        # CTSRP definitions: "Medicinal Product: GS-5885" names the study drug(s) of the agreement.
        products = defined_products
        fields["products"] = field(products, "explicit", "document_text", defined_evidence,
                                   "medicinal_product_definition", "high")
    elif explicit_catalog:
        products = [p["value"] for p in explicit_catalog]
        fields["products"] = field(products, "explicit", "document_text",
                                   "; ".join(_evidence(text, p["start"], p["end"]) for p in explicit_catalog[:3]),
                                   "product_catalog", "medium",
                                   note=f"{len(products)} products mentioned" if len(products) > 1 else None)
    elif catalog:
        products = [p["value"] for p in catalog]
        fields["products"] = field(products, "inferred", "document_text",
                                   "; ".join(_evidence(text, p["start"], p["end"]) for p in catalog[:3]),
                                   "product_catalog_abbreviation", "low")
    elif file_products:
        products = [p["value"] for p in file_products]
        fields["products"] = field(products, "inferred", "filename", stem, "product_catalog_filename", "low")
    else:
        products = [PRODUCT_DISPLAY.get(p, p.title()) for p in product_keys]
        fields["products"] = field(products, "normalized", "document_text",
                                   "; ".join(filter(None, (_evidence_for(text, p) for p in products[:3]))) or None,
                                   "known_product_list", "medium")
    if contract_id:
        fields["products"] = _apply_contract_products(fields["products"], text, stem, contract_id)
    fields["product_names"] = dict(fields["products"])
    matched_products = explicit_catalog or catalog or file_products

    labelled_ai, labelled_ai_evidence = _labelled(text, ["Active Ingredient", "Active Ingredients",
                                                         "Active Substance", "Active Substances"])
    if labelled_ai:
        fields["active_ingredients"] = field([labelled_ai], "explicit", "document_text", labelled_ai_evidence,
                                             "labelled_fields", "high")
    elif matched_products:
        ingredients = list(dict.fromkeys(p["ingredient"] for p in matched_products))
        all_explicit = all(re.search(reference_data.phrase_pattern(i), text, re.IGNORECASE) for i in ingredients)
        fields["active_ingredients"] = field(
            ingredients, "explicit" if all_explicit else "inferred",
            "document_text" if all_explicit else "reference_mapping",
            "; ".join(filter(None, (_evidence_for(text, i) for i in ingredients[:3]))) or None,
            "product_catalog_ingredient", "medium" if all_explicit else "low")
    else:
        fields["active_ingredients"] = field()

    # Protocol / territory ---------------------------------------------------
    protocols = legacy.extract_protocol(text) or []
    labelled_protocol, protocol_evidence = _labelled(text, ["Protocol Number", "Protocol No", "Protocol"])
    if labelled_protocol and labelled_protocol not in protocols:
        protocols = [labelled_protocol] + protocols
    fields["protocol"] = field(protocols, "explicit", "document_text",
                               protocol_evidence or _evidence_for(text, protocols[0] if protocols else None),
                               "protocol_patterns", "high" if labelled_protocol else "medium")

    fields["country_territory"] = _territory_field(text, stem)
    file_countries = [t[0] for t in reference_data.find_territories(_file_name_text(stem), include_regions=False)]
    if family in SUPPORTING_FAMILIES - {"MPTL", "ACRD"} and file_countries:
        # "Updated PVA with Menarini APAC - Vietnam and Philippines": the title names the territories;
        # the e-mail body mostly contains Gilead's own address.
        fields["country_territory"] = field(file_countries, "explicit", "filename", stem, "filename_title_countries",
                                            "medium")
    if family in ("MPTL", "ACRD"):
        # MPTL: products x territories table; ACRD: the countries allocated to each party.
        countries = _mptl_countries(text)
        if countries:
            evidence = "; ".join(filter(None, (_evidence_for(text, c) for c in countries[:3])))
            fields["country_territory"] = field(countries, "explicit", "document_text", evidence,
                                                f"{family.lower()}_country_list", "medium")
    elif family and family.endswith("_CONTACT_LIST") and fields["country_territory"]["value"] is None:
        countries = _partner_address_countries(text)[:3]
        if countries:
            fields["country_territory"] = field(countries, "inferred", "document_text",
                                                "; ".join(filter(None, (_evidence_for(text, c) for c in countries))),
                                                "contact_list_partner_addresses", "low",
                                                note="Countries in the partner's contact addresses")
    if contract_id:
        fields["country_territory"] = _apply_contract_countries(fields["country_territory"], text, stem, contract_id)

    # Business classification fields ----------------------------------------
    # Provisional vocabularies (config/reference_data/vocabularies.json) until the SDA system lists
    # are supplied; every value they produce is inferred and requires review.
    vocab = reference_data.vocabularies()
    vocab_note = "Provisional vocabulary; map to SDA system values" if vocab["status"] != "approved" else None
    file_text = _file_name_text(stem)
    rel_basis = f"{rel_title or ''} {rel_alias or ''}".strip()
    sources = [("document_header", text[:3000]), ("main_business_agreement", rel_basis), ("filename", file_text)]

    value, evidence = _labelled(text, ["Third Party Type", "Third-Party Type", "Partner Type"])
    cro_match = re.search(r"\bCRO\b|contract research organi[sz]ation", text) \
        if family and family.startswith("CTSRP") else None
    if value:
        fields["third_party_type"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")
    elif cro_match:
        # CTSRPs are signed with CROs; the body says "CRO" throughout.
        fields["third_party_type"] = field("Contract Research Organization (CRO)", "inferred", "document_text",
                                           _evidence(text, cro_match.start(), cro_match.end()),
                                           "vocabulary_rules", "low", note=vocab_note)
    else:
        role, role_source, role_match = reference_data.first_rule_match(vocab["third_party_type"], sources)
        role_evidence = None
        if role_match is not None:
            source_text = dict(sources).get(role_source, text)
            role_evidence = _evidence(source_text, role_match.start(), role_match.end())
        fields["third_party_type"] = field(role, "inferred", role_source or "document_text", role_evidence,
                                           "vocabulary_rules", "low", note=vocab_note if role else None)

    value, evidence = _labelled(text, ["Third Party Category", "Third-Party Category", "Partner Category"])
    if value:
        fields["third_party_category"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")
    else:
        role = fields["third_party_type"]["value"]
        category = vocab["third_party_category"].get(role) if role else None
        fields["third_party_category"] = field(category, "inferred", "reference_mapping",
                                               f"Third party type: {role}" if category else None,
                                               "third_party_type_mapping", "low",
                                               note=vocab_note if category else None)

    value, evidence = _labelled(text, ["Nature of Relationship", "Relationship Type", "Nature of the Relationship"])
    if value:
        fields["nature_of_relationship"] = field(value, "explicit", "document_text", evidence,
                                                 "labelled_fields", "high")
    else:
        # Substring rules ("distribut", "licen") are too common in body text: use the main business
        # agreement and the file name, then the third party type.
        ordered = [sources[1], sources[2]]
        nature, nature_source, nature_match = reference_data.first_rule_match(vocab["nature_of_relationship"], ordered)
        nature_evidence = rel_evidence if nature_source == "main_business_agreement" else (
            _evidence(dict(ordered)[nature_source], nature_match.start(), nature_match.end()) if nature_match else None)
        if not nature and family and family.startswith("CTSRP"):
            nature, nature_source = "Clinical Trial Services", "classification"
        if not nature and fields["third_party_type"]["value"] in TYPE_RELATIONSHIP:
            nature, nature_source = TYPE_RELATIONSHIP[fields["third_party_type"]["value"]], "reference_mapping"
            nature_evidence = f"Third party type: {fields['third_party_type']['value']}"
        fields["nature_of_relationship"] = field(nature, "inferred", nature_source or "document_text",
                                                 nature_evidence, "vocabulary_rules", "low",
                                                 note=vocab_note if nature else None)

    value, evidence = _labelled(text, ["Therapeutic Area", "Therapeutic Areas"])
    if value:
        fields["therapeutic_area"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")
    elif matched_products:
        areas = list(dict.fromkeys(p["therapeutic_area"] for p in matched_products if p.get("therapeutic_area")))
        fields["therapeutic_area"] = field(areas, "inferred", "reference_mapping",
                                           "Products: " + ", ".join(p["value"] for p in matched_products[:5]),
                                           "product_therapeutic_area_mapping", "medium")
    elif product_keys:
        areas = list(dict.fromkeys(PRODUCT_THERAPEUTIC_AREA[k] for k in product_keys
                                   if k in PRODUCT_THERAPEUTIC_AREA))
        fields["therapeutic_area"] = field(areas, "inferred", "reference_mapping", ", ".join(product_keys),
                                           "product_therapeutic_area_mapping", "low")
    else:
        areas, area_evidence = [], []
        for area, pattern in reference_data.therapeutic_area_keywords():
            match = pattern.search(text)
            if match:
                areas.append(area)
                area_evidence.append(_evidence(text, match.start(), match.end()))
        fields["therapeutic_area"] = field(areas[:3], "inferred", "document_text",
                                           "; ".join(area_evidence[:3]) or None, "disease_keywords", "low")

    value, evidence = _labelled(text, ["Service Line", "Service Line Category"])
    if value:
        fields["service_line_category"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")
    elif family in SAFETY_FAMILIES or (doc_type and re.search(r"Safety|Pharmacovigilance", doc_type)):
        fields["service_line_category"] = field("Pharmacovigilance / Drug Safety", "normalized", "classification",
                                                doc_type, "safety_document_family", "medium")
    else:
        fields["service_line_category"] = field()

    # Agreement type / status ----------------------------------------------
    agreement_type = None
    if doc_type:
        agreement_type = doc_type
        if re.search(r"AMENDED\s*(?:AND|&)\s*RESTATED", header[:600]):
            agreement_type = "Amended and Restated " + doc_type
        elif re.search(r"\bAMENDMENT\b", header[:200]):
            agreement_type += " (Amendment)"
    fields["agreement_type"] = field(agreement_type, fields["type_of_document"]["value_type"],
                                     fields["type_of_document"]["source"], fields["type_of_document"]["evidence"],
                                     "derived_from_type_of_document", fields["type_of_document"]["confidence"])

    status = None
    status_source = "filename"
    if re.search(r"\bDRAFT\b", stem, re.IGNORECASE) or re.search(r"\bDRAFT\b", header[:300]):
        status = "Draft"
    elif re.search(r"\bexecuted\b|\bsigned\b|\bsigs\b", stem, re.IGNORECASE):
        status = "Executed"
    elif re.search(r"IN WITNESS WHEREOF", text, re.IGNORECASE):
        status, status_source = "Executed (signature block present)", "document_text"
    elif re.search(r"\bFINAL\b", stem, re.IGNORECASE):
        status = "Final"
    fields["agreement_status"] = field(status, "inferred", status_source, stem if status_source == "filename"
                                       else _evidence_for(text, "IN WITNESS WHEREOF"), "status_keywords", "low")

    # Narrative fields ------------------------------------------------------
    # Section/table based first (numbered agreement sections, exchange tables); the older
    # sentence patterns are only a fallback for documents without that structure.
    clauses = _numbered_clauses(text)
    term_clauses, term_heading = _section_clauses(text, clauses, r"TERMINATION")
    if term_clauses:
        fields["termination_conditions"] = field(
            term_clauses, "explicit", "document_text", f"Section {term_heading}", "termination_section", "high",
            note=f"Section {term_heading}")
    else:
        fields["termination_conditions"] = field(
            _snippets(text, r"(?:may|shall)\s+terminat\w*|terminat\w*\s+(?:of\s+)?this\s+agreement", 3),
            "explicit", "document_text", None, "termination_sentences", "low", review_status="review_required")

    timelines = _exchange_tables(text)
    if timelines:
        fields["safety_reporting_timelines"] = field(
            timelines, "explicit", "document_text", "Timelines for Exchange tables", "exchange_tables", "high")
    else:
        fields["safety_reporting_timelines"] = field(
            _snippets(text, r"within\s+(?:\w+\s+)?\(?\d{1,3}\)?\s*(?:calendar\s+|business\s+|working\s+)?days", 10),
            "explicit", "document_text", None, "timeline_patterns", "low", review_status="review_required")

    regulatory = _regulatory_sections(text, clauses)
    if regulatory:
        fields["regulatory_responsibilities"] = field(
            regulatory, "explicit", "document_text", None, "regulatory_sections", "medium")
    else:
        fields["regulatory_responsibilities"] = field(
            _snippets(text, r"(?:shall\s+be\s+|is\s+|will\s+be\s+)?responsible\s+for\s+[^.]{0,60}"
                            r"(?:regulatory|report|submission|authorit)", 5),
            "explicit", "document_text", None, "responsibility_sentences", "low",
            review_status="review_required")

    for name in ("regulatory_responsibilities", "safety_reporting_timelines", "termination_conditions"):
        if fields[name]["value"] is None:
            fields[name]["review_status"] = "missing"

    party_clauses = _party_clauses(clauses, orgs)
    if party_clauses:
        fields["contractual_obligations"] = field(
            party_clauses, "explicit", "document_text", None, "numbered_party_clauses", "medium",
            review_status="review_required", note=f"{len(party_clauses)} numbered clauses with a responsible party")
    else:
        obligations, obligation_evidence, obligation_section = _contractual_obligations(text, orgs)
        fields["contractual_obligations"] = field(
            obligations, "explicit", "document_text", "; ".join(obligation_evidence[:2]) or None,
            "party_obligation_sentences", "low", review_status="review_required" if obligations else None,
            note=f"Section: {obligation_section}" if obligations and obligation_section else None)
    amounts, amount_evidence = _financial_terms(text)
    fields["financial_terms"] = field(
        amounts, "explicit", "document_text", "; ".join(amount_evidence[:3]) or None,
        "currency_amounts_in_financial_context", "low", review_status="review_required" if amounts else None,
        note=None if amounts else "No contract value, fee or payment amount stated")

    if contract_id:
        _apply_contract_master(fields, text, stem, contract_id)

    ordered = {}
    for group in FIELD_GROUPS.values():
        for name in group:
            ordered[name] = fields.get(name, field())
    return _apply_ocr_review(ordered) if ocr else ordered


_ORG_STOPWORDS = {"the", "and", "of", "inc", "ltd", "limited", "llc", "co", "company", "corporation", "corp",
                  "gmbh", "sa", "ag", "bv", "plc", "pty", "kk", "group", "holdings", "pte", "pt", "lp", "sal",
                  "et", "fils"}
_ORG_GENERIC = {"pharma", "pharmaceutical", "pharmaceuticals", "global", "health", "healthcare", "international",
                "medical", "sciences", "science", "trading", "therapeutics", "biotechnology", "bio", "research",
                "laboratories", "laboratory", "services", "development", "industri", "industries"}


def _org_words(name):
    words = re.findall(r"[A-Za-z0-9]+", str(name or ""))
    return [w for w in words if w.lower() not in _ORG_STOPWORDS and len(w) > 1]


def _initials(name):
    return "".join(w[0] for w in _org_words(name) if w.isalpha()).upper()


def same_organization(value, registered):
    """True when an extracted organization is the registered one written differently:
    'ClinStar' / 'Clin Star', 'Bristol Myers Squibb Company' / 'BMS', 'Integrated Market Services
    Philippines Inc' / 'IMSPI', 'PRA International' / 'PRA Health Sciences', 'LFAsia(Hong Kong)' /
    'LF Asia Hong Kong', OCR 'MPl' / 'MPI'. Company renames (Quintiles -> IQVIA) are not detected."""
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    if not value or not registered or len(value.split()) > 8:  # A sentence is not an organization name.
        return False
    for variant in reference_data.organization_variants(registered):
        pattern = reference_data.flexible_name(variant)
        if pattern and pattern.search(value):
            return True
        reverse = reference_data.flexible_name(value)
        if reverse and reverse.search(variant):
            return True
        compact_variant = re.sub(r"[^a-z0-9]", "", variant.lower())
        compact_value = re.sub(r"[^a-z0-9]", "", value.lower())
        if len(compact_variant) >= 3 and len(compact_value) >= 3 and (
                compact_value.startswith(compact_variant) or compact_variant.startswith(compact_value)):
            return True  # 'NewBridge' / 'New Bridge Pharmaceuticals FZ- LLC'
        # OCR reads I as l in short names ('MPl').
        if len(compact_variant) <= 6 and compact_value.replace("l", "i") == compact_variant.replace("l", "i"):
            return True
        acronym = variant.replace(" ", "")
        initials = _initials(value)
        if 2 <= len(acronym) <= 6 and acronym.isupper() and initials and \
                (initials == acronym or (len(initials) >= 3 and acronym.startswith(initials))):
            return True
        registered_words, value_words = _org_words(variant), _org_words(value)
        if registered_words and value_words:
            first = registered_words[0].lower()
            if len(first) >= 3 and first not in _ORG_GENERIC and first == value_words[0].lower():
                return True  # 'PRA International' / 'PRA Health Sciences', 'Xilio Development' / 'Xilio ...'
    return False


def _apply_contract_master(fields, text, stem, contract_id):
    """Search the contract's SDEA system values (contract_master.json) in the document and compare.

    Organization and protocol numbers are searched with tolerant patterns (spacing, punctuation,
    case, accents, leading zeros: 'GS-US-334-04110' == 'GS-US-334-4110'). A registered value found in
    the document fills a missing or file-name-only value, or replaces an extracted value that is not
    the registered one (kept as an alternative, sent to review). Every field gets a `register_check`.
    """
    info = reference_data.contract_info(contract_id)
    if not info:
        return
    file_text = _file_name_text(stem)

    registered_org = info.get("organization")
    if registered_org:
        current = fields.get("third_party_name") or field()
        span = reference_data.find_organization(text, registered_org)
        in_title = reference_data.find_organization(file_text, registered_org)
        matches = same_organization(current.get("value"), registered_org)
        check = {"registered": registered_org, "found_in_document": bool(span), "found_in_file_name": bool(in_title),
                 "extracted_matches": matches}
        weak = current.get("value") in (None, "") or current.get("value_type") == "inferred"
        if (weak or not matches) and (span or in_title):
            previous = current.get("value") if current.get("value") and not matches else None
            evidence = _evidence(text, *span) if span else stem
            current = field(registered_org, "explicit" if span else "inferred", "document_text" if span else "filename",
                            evidence, "contract_organization_search", "medium" if span else "low",
                            alternatives=[{"value": previous, "method": current.get("method")}] if previous else None,
                            note="Registered organization of the contract, named in the "
                                 + ("document" if span else "file name")
                                 + (f"; replaces extracted '{previous}'" if previous else ""))
        fields["third_party_name"] = dict(current, register_check=check)

    protocols = reference_data.registered_protocols(info.get("protocol_number"))
    if protocols:
        current = fields.get("protocol") or field()
        found, evidence = [], []
        for protocol in protocols:
            span = reference_data.find_protocol(text, protocol)
            if span or reference_data.find_protocol(file_text, protocol):
                found.append(protocol)
                if span:
                    evidence.append(_evidence(text, *span))
        extracted = [str(p) for p in (current.get("value") or [])]
        matches = [p for p in protocols if any(reference_data.find_protocol(e, p) for e in extracted)]
        check = {"registered": protocols, "found_in_document": found, "extracted_matches": matches,
                 "study_title": info.get("study_title"), "study_name": info.get("study_name")}
        if found and not matches:
            previous = extracted or None
            current = field(found, "explicit", "document_text" if evidence else "filename",
                            "; ".join(evidence[:3]) or stem, "contract_protocol_search", "medium",
                            alternatives=[{"value": previous, "method": current.get("method")}] if previous else None,
                            note="Registered protocol of the contract, named in the "
                                 + ("document" if evidence else "file name")
                                 + (f"; replaces extracted {', '.join(previous)}" if previous else ""))
        fields["protocol"] = dict(current, register_check=check)

    if info.get("type_name") and "third_party_type" in fields:
        fields["third_party_type"] = dict(fields["third_party_type"],
                                          register_check={"registered_type_name": info["type_name"]})
    if info.get("version") and "agreement_version" in fields:
        fields["agreement_version"] = dict(fields["agreement_version"],
                                           register_check={"current_version": info["version"],
                                                           "note": "Version of the contract's latest agreement"})


def flatten_values(fields):
    """Field name -> plain value, for CSV output."""
    return {name: data.get("value") for name, data in fields.items()}


def review_summary(fields) -> dict[str, Any]:
    """Names of the fields that need review and of the fields that were not found."""
    needs_review = [n for n, d in fields.items() if d.get("review_status") == "review_required"]
    missing = [n for n, d in fields.items() if d.get("review_status") == "missing"]
    return {"fields_requiring_review": needs_review, "missing_fields": missing}
