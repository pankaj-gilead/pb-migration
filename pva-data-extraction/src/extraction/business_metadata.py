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

from src.extraction import metadata_extractor as legacy

EVIDENCE_WINDOW = 80
MAX_EVIDENCE_CHARS = 240

MONTHS = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = (
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s*(?:day\s+of\s+)?" + MONTHS + r"\.?,?\s*\d{4}"
    r"|" + MONTHS + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}"
    r"|\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})"
)

FAMILY_DOCUMENT_TYPES = {
    "PVA_AGREEMENT": "Pharmacovigilance Agreement",
    "PVA_CONTACT_LIST": "Contact List",
    "PVA_NOTIFICATION": "PVA Notification",
    "SDEA_CONTACT_LIST": "Contact List",
    "CTSRP_AGREEMENT": "Clinical Trial Safety Reporting Procedure",
    "CTSRP_CHECKLIST": "CTSRP Checklist",
    "CTSRP_CONTACT_LIST": "Contact List",
    "ACRD": "Allocated Country Responsibility Document",
    "MPTL": "Medicinal Products and Territories List",
    "WORK_ORDER": "Work Order",
}

SAFETY_FAMILIES = {"PVA_AGREEMENT", "PVA_CONTACT_LIST", "PVA_NOTIFICATION", "SDEA_CONTACT_LIST",
                   "CTSRP_AGREEMENT", "CTSRP_CHECKLIST", "CTSRP_CONTACT_LIST", "ACRD", "MPTL"}

# Reference mappings. Values derived from these are always marked "inferred".
PRODUCT_DISPLAY = {
    "AMBISOME": "AmBisome", "ATRIPLA": "Atripla", "TRUVADA": "Truvada", "VIREAD": "Viread",
    "BIKTARVY": "Biktarvy", "VEKLURY": "Veklury", "DESCOVY": "Descovy", "HARVONI": "Harvoni",
    "EPCLUSA": "Epclusa",
}
PRODUCT_INGREDIENTS = {
    "AMBISOME": "liposomal amphotericin B",
    "ATRIPLA": "efavirenz/emtricitabine/tenofovir disoproxil fumarate",
    "TRUVADA": "emtricitabine/tenofovir disoproxil fumarate",
    "VIREAD": "tenofovir disoproxil fumarate",
    "BIKTARVY": "bictegravir/emtricitabine/tenofovir alafenamide",
    "VEKLURY": "remdesivir",
    "DESCOVY": "emtricitabine/tenofovir alafenamide",
    "HARVONI": "ledipasvir/sofosbuvir",
    "EPCLUSA": "sofosbuvir/velpatasvir",
}
PRODUCT_THERAPEUTIC_AREA = {
    "AMBISOME": "Infectious Disease (Antifungal)",
    "ATRIPLA": "HIV", "TRUVADA": "HIV", "VIREAD": "HIV / Hepatitis B", "BIKTARVY": "HIV",
    "DESCOVY": "HIV", "VEKLURY": "COVID-19", "HARVONI": "Hepatitis C", "EPCLUSA": "Hepatitis C",
}
RELATIONSHIP_KEYWORDS = [
    ("LICENS", "Licensing"), ("DISTRIBUT", "Distribution"), ("CO-PROMOT", "Co-Promotion"),
    ("COLLABORAT", "Collaboration"), ("SUPPLY", "Supply"), ("MASTER SERVICES", "Services"),
]

FIELD_GROUPS = {
    "business": ["third_party_type", "third_party_category", "country_territory",
                 "nature_of_relationship", "therapeutic_area", "service_line_category",
                 "type_of_document"],
    "sdea": ["main_business_agreement", "organization", "protocol", "effective_date", "products"],
    "additional": ["third_party_name", "agreement_title", "agreement_type", "agreement_status",
                   "agreement_version", "execution_date", "expiration_date", "agreement_parties",
                   "related_agreement", "related_agreement_date", "product_names",
                   "active_ingredients", "regulatory_responsibilities",
                   "safety_reporting_timelines", "termination_conditions"],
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
    return None


def field(value=None, value_type="missing", source=None, evidence=None, method=None,
          confidence=None, review_status=None, alternatives=None, note=None):
    if value in (None, "", []):
        value, value_type, confidence = None, "missing", None
        review_status = review_status or "missing"
    elif review_status is None:
        review_status = ("accepted" if value_type in ("explicit", "normalized")
                         and confidence in ("high", "medium") else "review_required")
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
    date_part = (r"\s*,?\s*(?:dated|effective|entered\s+into\s+on|executed\s+on)\s+(?:as\s+of\s+)?(" + DATE + r")")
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
    match = re.search(r"(?:" + keywords + r")\w*\s+(" + DATE + r"|\d{1,2}[A-Za-z]{3}\d{2,4})", file_stem,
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


def extract_business_metadata(text, file_name, classification, legacy_metadata=None,
                              source_metadata=None, ocr=False):
    """Return {field_name: field_dict} for all FIELD_GROUPS fields.

    ocr=True: text came from OCR; date look-alike characters are corrected and
    every extracted value is downgraded one confidence level and sent to review.
    """
    text = text or ""
    if ocr:
        text = fix_ocr_digits(text)
    legacy_metadata = legacy_metadata or {}
    source_metadata = source_metadata or {}
    family = (classification or {}).get("family")
    stem = PurePosixPath(file_name).stem
    header = _clean(text[:1500]).upper()
    fields = {}

    # Document type ------------------------------------------------------
    if re.search(r"SAFETY DATA EXCHANGE AGREEMENT|SDE AGREEMENT", header) and "CONTACT" not in header[:200]:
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
    fields["agreement_title"] = field(title, "explicit", "document_text", _evidence_for(text, title),
                                      "legacy_extract_agreement_title", "high")
    version = legacy.extract_version(text)
    if version:
        fields["agreement_version"] = field(version, "explicit", "document_text",
                                            _evidence_for(text, version), "legacy_extract_version", "medium")
    else:
        match = re.search(r"\bv(?:ersion)?\s*(\d+(?:[. ]\d+)?)\b", stem, re.IGNORECASE)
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
    if unique:
        raw, evidence = unique[0]
        fields["effective_date"] = field(normalize_date(raw) or raw, "explicit", "document_text", evidence,
                                         "effective_date_phrase", "high" if labelled_eff else "medium",
                                         alternatives=[normalize_date(r) or r for r, _ in unique[1:]],
                                         note=rejected_note)
    else:
        file_eff = _filename_date(stem, r"effect")
        if file_eff:
            fields["effective_date"] = field(normalize_date(file_eff) or file_eff, "inferred", "filename", stem,
                                             "filename_pattern", "low", note=rejected_note)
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

    expiry = _dedupe_dates(_find_dates(text, r"(?:expiration\s+date|expiry\s+date|shall\s+expire(?:\s+on)?|expires(?:\s+on)?)"))
    fields["expiration_date"] = field(normalize_date(expiry[0][0]) or expiry[0][0] if expiry else None,
                                      "explicit", "document_text", expiry[0][1] if expiry else None,
                                      "expiration_phrase", "medium")

    # Parties ---------------------------------------------------------------
    orgs, org_method, org_type, org_conf = _organizations(text)
    orgs = _drop_department_prefixes(orgs)
    org_evidence = "; ".join(filter(None, (_evidence_for(text, o) for o in orgs[:3]))) or None
    fields["organization"] = field(orgs, org_type, "document_text", org_evidence, org_method, org_conf)
    fields["agreement_parties"] = field(orgs, org_type, "document_text", org_evidence, org_method, org_conf)
    third_parties = [o for o in orgs if "GILEAD" not in o.upper()]
    fields["third_party_name"] = field(
        third_parties[0] if third_parties else None, org_type, "document_text",
        _evidence_for(text, third_parties[0]) if third_parties else None,
        f"{org_method}+exclude_gilead", org_conf,
        alternatives=third_parties[1:])

    # Products ---------------------------------------------------------------
    labelled_products = legacy.extract_docx_metadata(text).get("products") or []
    product_keys = legacy.extract_product(text)
    if labelled_products:
        products = labelled_products
        fields["products"] = field(products, "explicit", "document_text",
                                   _evidence_for(text, products[0]), "labelled_fields", "high")
    else:
        products = [PRODUCT_DISPLAY.get(p, p.title()) for p in product_keys]
        fields["products"] = field(products, "normalized", "document_text",
                                   "; ".join(filter(None, (_evidence_for(text, p) for p in products[:3]))) or None,
                                   "known_product_list", "medium")
    fields["product_names"] = dict(fields["products"])

    ingredients, ingredient_types = [], set()
    labelled_ai, labelled_ai_evidence = _labelled(text, ["Active Ingredient", "Active Ingredients",
                                                         "Active Substance", "Active Substances"])
    if labelled_ai:
        fields["active_ingredients"] = field([labelled_ai], "explicit", "document_text", labelled_ai_evidence,
                                             "labelled_fields", "high")
    else:
        for key in product_keys:
            ingredient = PRODUCT_INGREDIENTS.get(key)
            if not ingredient:
                continue
            ingredients.append(ingredient)
            ingredient_types.add("explicit" if re.search(re.escape(ingredient), text, re.IGNORECASE)
                                 else "inferred")
        all_explicit = ingredient_types == {"explicit"}
        fields["active_ingredients"] = field(
            ingredients, "explicit" if all_explicit else "inferred",
            "document_text" if all_explicit else "reference_mapping",
            "; ".join(filter(None, (_evidence_for(text, i) for i in ingredients))) or None,
            "product_ingredient_mapping", "medium" if all_explicit else "low")

    # Protocol / territory ---------------------------------------------------
    protocols = legacy.extract_protocol(text) or []
    labelled_protocol, protocol_evidence = _labelled(text, ["Protocol Number", "Protocol No", "Protocol"])
    if labelled_protocol and labelled_protocol not in protocols:
        protocols = [labelled_protocol] + protocols
    fields["protocol"] = field(protocols, "explicit", "document_text",
                               protocol_evidence or _evidence_for(text, protocols[0] if protocols else None),
                               "protocol_patterns", "high" if labelled_protocol else "medium")

    territories = legacy.extract_territory(text)
    labelled_territory = legacy.extract_docx_metadata(text).get("territory") or []
    if labelled_territory:
        fields["country_territory"] = field(labelled_territory, "explicit", "document_text",
                                            _evidence_for(text, labelled_territory[0]), "labelled_fields", "high")
    else:
        fields["country_territory"] = field(territories, "explicit", "document_text",
                                            "; ".join(filter(None, (_evidence_for(text, t) for t in territories[:3]))) or None,
                                            "territory_context_patterns", "medium")

    # Business classification fields ----------------------------------------
    value, evidence = _labelled(text, ["Third Party Type", "Third-Party Type", "Partner Type"])
    if value:
        fields["third_party_type"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")
    else:
        role = None
        if re.search(r"\bDistributor\b", header) or "DISTRIBUTOR" in stem.upper():
            role = "Distributor"
        elif family and family.startswith("CTSRP") and re.search(r"\bCRO\b", text):
            role = "Contract Research Organization (CRO)"
        elif re.search(r"LICEN", f"{rel_title or ''} {rel_alias or ''}", re.IGNORECASE):
            role = "Licensing Partner"
        fields["third_party_type"] = field(role, "inferred", "document_text", _evidence_for(text, role),
                                           "role_keywords", "low")

    value, evidence = _labelled(text, ["Third Party Category", "Third-Party Category", "Partner Category"])
    fields["third_party_category"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")

    value, evidence = _labelled(text, ["Nature of Relationship", "Relationship Type", "Nature of the Relationship"])
    if value:
        fields["nature_of_relationship"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")
    else:
        nature = None
        basis = f"{rel_title or ''} {rel_alias or ''}".upper()
        for keyword, label in RELATIONSHIP_KEYWORDS:
            if keyword in basis:
                nature = label
                break
        if not nature and family and family.startswith("CTSRP"):
            nature = "Clinical Trial Services"
        if not nature and fields["third_party_type"]["value"] == "Distributor":
            nature = "Distribution"
        fields["nature_of_relationship"] = field(nature, "inferred", "document_text", rel_evidence,
                                                 "related_agreement_keywords", "low")

    value, evidence = _labelled(text, ["Therapeutic Area", "Therapeutic Areas"])
    if value:
        fields["therapeutic_area"] = field(value, "explicit", "document_text", evidence, "labelled_fields", "high")
    else:
        areas = list(dict.fromkeys(PRODUCT_THERAPEUTIC_AREA[k] for k in product_keys
                                   if k in PRODUCT_THERAPEUTIC_AREA))
        fields["therapeutic_area"] = field(areas, "inferred", "reference_mapping", ", ".join(product_keys) or None,
                                           "product_therapeutic_area_mapping", "low")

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
        if re.search(r"AMENDED\s*(?:AND|&)\s*RESTATED|\bAMENDMENT\b", header[:200]):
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
    fields["regulatory_responsibilities"] = field(
        _snippets(text, r"(?:shall\s+be\s+|is\s+|will\s+be\s+)?responsible\s+for\s+[^.]{0,60}"
                        r"(?:regulatory|report|submission|authorit)", 5),
        "explicit", "document_text", None, "responsibility_sentences", "low",
        review_status="review_required")
    fields["safety_reporting_timelines"] = field(
        _snippets(text, r"within\s+(?:\w+\s+)?\(?\d{1,3}\)?\s*(?:calendar\s+|business\s+|working\s+)?days", 10),
        "explicit", "document_text", None, "timeline_patterns", "low", review_status="review_required")
    fields["termination_conditions"] = field(
        _snippets(text, r"(?:may|shall)\s+terminat\w*|terminat\w*\s+(?:of\s+)?this\s+agreement", 3),
        "explicit", "document_text", None, "termination_sentences", "low", review_status="review_required")

    for name in ("regulatory_responsibilities", "safety_reporting_timelines", "termination_conditions"):
        if fields[name]["value"] is None:
            fields[name]["review_status"] = "missing"

    ordered = {}
    for group in FIELD_GROUPS.values():
        for name in group:
            ordered[name] = fields.get(name, field())
    return _apply_ocr_review(ordered) if ocr else ordered


def flatten_values(fields):
    """Field name -> plain value, for CSV output."""
    return {name: data.get("value") for name, data in fields.items()}


def review_summary(fields):
    needs_review = [n for n, d in fields.items() if d.get("review_status") == "review_required"]
    missing = [n for n, d in fields.items() if d.get("review_status") == "missing"]
    return {"fields_requiring_review": needs_review, "missing_fields": missing}
