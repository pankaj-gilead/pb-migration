"""Reference-list matching for Protocol, Products and Country/Territory.

Runs after the existing extraction and never changes the extracted values or
their statuses. It adds metadata["reference_matching"] with, per field:
  - every extracted value with its reference match, normalized reference
    value, match type, validation status, source evidence and review reasons;
  - additional reference-list values found in the source text ("reference
    candidates"), always REVIEW_REQUIRED and never promoted to the extracted
    value;
  - for Country/Territory, country mentions found in non-territory contexts
    (addresses, organization names, clinical sites, governing agreements),
    which are reported but not proposed.

Statuses: REFERENCE_MATCHED, REFERENCE_ALIAS_MATCHED, REFERENCE_NOT_FOUND,
REFERENCE_AMBIGUOUS, REVIEW_REQUIRED. Reference matches are not human
verification. Ambiguous OCR characters (I/1, O/0) are never corrected.
"""

import re
from collections import Counter, defaultdict
from functools import lru_cache

from src.reference.reference_data import (
    DASHES, PROTOCOL_LIKE, clean, fold, load_references, product_aliases,
)

MATCHED = "REFERENCE_MATCHED"
ALIAS = "REFERENCE_ALIAS_MATCHED"
NOT_FOUND = "REFERENCE_NOT_FOUND"
AMBIGUOUS = "REFERENCE_AMBIGUOUS"
REVIEW = "REVIEW_REQUIRED"
PRECEDENCE = [REVIEW, AMBIGUOUS, NOT_FOUND, ALIAS, MATCHED]

# Deterministic variant -> reference spelling. Applied only when the target
# exists in countries.txt. Historical names and common formal/short forms.
COUNTRY_VARIANTS = {
    "south korea": "Korea (South)", "republic of korea": "Korea (South)", "korea, republic of": "Korea (South)",
    "korea (republic of)": "Korea (South)", "korea, south": "Korea (South)",
    "north korea": "Korea (North)", "democratic people's republic of korea": "Korea (North)",
    "vietnam": "Viet Nam", "myanmar": "Burma (Myanmar)", "burma": "Burma (Myanmar)",
    "swaziland": "Eswatini", "kingdom of eswatini": "Eswatini", "timor-leste": "East Timor",
    "north macedonia": "Macedonia", "republic of north macedonia": "Macedonia",
    "usa": "United States", "us": "United States", "united states of america": "United States",
    "u s a": "United States", "uk": "United Kingdom", "great britain": "United Kingdom",
    "united kingdom of great britain and northern ireland": "United Kingdom",
    "russian federation": "Russia", "czechia": "Czech Republic", "holy see": "Vatican City (The Holy See)",
    "vatican city": "Vatican City (The Holy See)", "maldives": "Maldives (Maldive Islands)",
    "brunei": "Brunei Darussalam", "lao pdr": "Laos", "lao people's democratic republic": "Laos",
    "republic of the congo": "Congo/Brazzaville", "congo-brazzaville": "Congo/Brazzaville",
    "democratic republic of the congo": "Congo/Kinshasa", "drc": "Congo/Kinshasa", "congo-kinshasa": "Congo/Kinshasa",
    "hong kong sar": "Hong Kong", "macao": "Macau", "macao sar": "Macau", "macau sar": "Macau",
    "turkiye": "Turkey", "t\u00fcrkiye": "Turkey", "uae": "United Arab Emirates",
    # countries.txt spells Curacao as "Cura\u00e7o" (missing an "a"); map to the reference spelling.
    "curacao": "Cura\u00e7o", "cura\u00e7ao": "Cura\u00e7o",
    "st kitts and nevis": "Saint Kitts and Nevis", "st lucia": "Saint Lucia",
    "st vincent and the grenadines": "Saint Vincent and The Grenadines",
    "republic of china": "Taiwan", "taiwan, province of china": "Taiwan",
    "people's republic of china": "China", "prc": "China", "kingdom of saudi arabia": "Saudi Arabia",
    "islamic republic of iran": "Iran", "republic of moldova": "Moldova", "the netherlands": "Netherlands",
    "holland": "Netherlands", "slovak republic": "Slovakia", "kyrgyz republic": "Kyrgyzstan",
}
AMBIGUOUS_COUNTRIES = {
    "korea": ["Korea (South)", "Korea (North)"],
    "congo": ["Congo/Brazzaville", "Congo/Kinshasa"],
    "guinea": ["Guinea", "Papua New Guinea"],
}
NOT_SCANNED_REGIONS = {"asia", "multiple countries"}
# A reference name preceded by these words is part of a different place
# (e.g. "Equatorial Guinea", "Papua New Guinea" after OCR damage, "American Samoa").
COMPOUND_PREFIXES = {
    "Guinea": ("equatorial", "new", "papua"), "Samoa": ("american",), "Ireland": ("northern",),
    "Sudan": ("south",), "Congo": ("democratic", "republic of the"),
}
OCR_MAP = str.maketrans({"O": "0", "I": "1"})


# ------------------------------------------------------------------ helpers
def protocol_norm(value):
    value = clean(value).upper().translate({ord(c): "-" for c in DASHES})
    value = re.sub(r"\s*-\s*", "-", value)
    return value.strip(" .,;:")


def compact(value):
    return re.sub(r"[\s\-.]", "", protocol_norm(value))


def country_key(value):
    value = fold(value).replace("&", "and").replace(".", " ")
    value = re.sub(r"^the\s+", "", value)
    return re.sub(r"\s+", " ", value).strip(" ,;")


def worst(statuses):
    for status in PRECEDENCE:
        if status in statuses:
            return status
    return None


def _snippet(text, start, end, width=110):
    return clean(text[max(0, start - width):min(len(text), end + width)])


def _pages(text, page_texts):
    if page_texts:
        return [(p.get("page"), p.get("text") or "") for p in page_texts]
    return [(None, text or "")]


def locate(value, text, page_texts):
    """Evidence for a value found verbatim (case/whitespace-insensitive) in the source."""
    if not value:
        return None
    pattern = re.compile(r"\s*".join(re.escape(ch) for ch in value.replace(" ", "")), re.I)
    for page, page_text in _pages(text, page_texts):
        match = pattern.search(page_text)
        if match:
            return {"page": page, "snippet": _snippet(page_text, match.start(), match.end()),
                    "method": "located_in_source_text"}
    return None


def field_evidence(metadata, keys, value):
    evidence = metadata.get("field_evidence") or {}
    for key in keys:
        record = evidence.get(key) or {}
        item = (record.get("item_evidence") or {}).get(value)
        if item and item.get("snippet"):
            return {"page": item.get("page"), "snippet": item["snippet"],
                    "method": record.get("extraction_method") or "existing_extraction"}
    return None


# -------------------------------------------------------------------- index
class ReferenceIndex:
    def __init__(self, lists):
        self.lists = lists
        self._build_protocols(lists.get("protocol"))
        self._build_products(lists.get("products"))
        self._build_countries(lists.get("territory"))

    # protocol
    def _build_protocols(self, ref):
        self.protocol_ids = {}
        self.protocol_compact = defaultdict(set)
        self.protocol_ocr = defaultdict(set)
        scan = []
        for entry in (ref.entries if ref else []):
            for part in entry.parts:
                key = protocol_norm(part["id"])
                self.protocol_ids.setdefault(key, []).append(entry)
                self.protocol_compact[compact(key)].add(key)
                self.protocol_ocr[compact(key).translate(OCR_MAP)].add(key)
                if entry.status == "VALID" and len(compact(key)) >= 5:
                    scan.append(key)
        self.protocol_scan = _alternation(
            [r"\s*-\s*".join(re.escape(s) for s in key.split("-")) for key in sorted(set(scan), key=len, reverse=True)],
            r"(?<![A-Za-z0-9\-])(?:{})(?![A-Za-z0-9]|-\d)", re.I)
        self._protocol_lookup = {compact(k): k for k in set(scan)}

    # products
    def _build_products(self, ref):
        self.product_exact = {}
        self.product_compact = {}
        self.product_alias = defaultdict(list)
        scan_terms = defaultdict(set)
        for entry in (ref.entries if ref else []):
            self.product_exact.setdefault(fold(entry.value), entry)
            if re.search(r"\d", entry.value) and " " not in entry.value:
                self.product_compact.setdefault(compact(entry.value).casefold(), entry)
            for part in entry.parts:
                target = part["product"]
                for alias, kind in part["aliases"]:
                    self.product_alias[fold(alias)].append((entry, target, kind))
                    if re.search(r"\d", alias) and " " not in alias:
                        self.product_alias[compact(alias).casefold()].append((entry, target, kind))
                    if entry.status != "VALID" or entry.kind not in ("SINGLE", "COMBINATION", "MULTI_PRODUCT"):
                        continue
                    if kind == "ABBREVIATION" and not ("/" in alias and len(alias) >= 5):
                        continue
                    if kind != "CODE" and (len(alias) < 5 or PROTOCOL_LIKE.search(alias)):
                        continue
                    scan_terms[(alias, kind)].add(target)
        self.product_terms = {}
        patterns = []
        for (alias, kind), targets in sorted(scan_terms.items(), key=lambda item: len(item[0][0]), reverse=True):
            if kind == "CODE":
                head, _, tail = alias.partition("-")
                body = re.escape(head) + r"[\s\-]?" + re.escape(tail) if tail else re.escape(alias)
            else:
                body = r"\s+".join(re.escape(w) for w in alias.split())
            patterns.append(body)
            self.product_terms.setdefault(compact(alias).casefold(), (alias, kind, set()))[2].update(targets)
        self.product_scan = _alternation(patterns, r"(?<![\w/\-])(?:{})(?![\w/])", re.I)

    # countries
    def _build_countries(self, ref):
        self.countries = {}
        for entry in (ref.entries if ref else []):
            for part in entry.parts:
                if part["kind"] != "MISSING_MARKER":
                    self.countries.setdefault(country_key(part["country"]), (part["country"], part["kind"]))
        self.country_variants = {k: v for k, v in COUNTRY_VARIANTS.items() if country_key(v) in self.countries}
        names = {}
        for key, (name, kind) in self.countries.items():
            if key not in NOT_SCANNED_REGIONS:
                names[name] = name
        for variant, target in self.country_variants.items():
            if len(variant) > 3:  # short forms such as "US"/"UK" are too ambiguous to scan
                names[variant.title()] = target
        self.country_scan_targets = {}
        patterns = []
        for name in sorted(names, key=len, reverse=True):
            target = names[name]
            for form in {name, name.upper()}:
                self.country_scan_targets[form] = target
                patterns.append(r"\s+".join(re.escape(w) for w in form.split()))
        # Case-sensitive: capitalized names only, to avoid common words.
        self.country_scan = _alternation(patterns, r"(?<![\w\-])(?:{})(?![\w\-])", 0)

    # matching
    def match_protocol(self, value):
        raw = clean(value)
        head = re.split(r"\s+|\(", raw, maxsplit=1)[0] if raw else raw
        if re.match(r"^(multiple|n/?a|tbd|none)$", raw, re.I):
            return _result(REVIEW, "PLACEHOLDER", None, reasons=["Placeholder value, not a protocol identifier"])
        key = protocol_norm(head)
        if key in self.protocol_ids:
            entries = self.protocol_ids[key]
            match_type = "EXACT" if head == key else "NORMALIZED"
            status = MATCHED if match_type == "EXACT" else ALIAS
            reasons = [f"Reference entry '{e.value}' is {e.status}: {'; '.join(e.issues)}"
                       for e in entries if e.status not in ("VALID",)]
            return _result(REVIEW if reasons else status, match_type, key,
                           entry=entries[0].value, reasons=reasons)
        candidates = self.protocol_compact.get(compact(key), set())
        if not candidates:
            # Identifier written with spaces instead of dashes ("GS US 334 0110").
            candidates = self.protocol_compact.get(compact(raw.split("(", 1)[0]), set())
        if len(candidates) == 1:
            ref = next(iter(candidates))
            return _result(ALIAS, "NORMALIZED_PUNCTUATION", ref, entry=self.protocol_ids[ref][0].value)
        if len(candidates) > 1:
            return _result(AMBIGUOUS, "NORMALIZED_PUNCTUATION", None, options=sorted(candidates),
                           reasons=["Matches several reference identifiers after punctuation normalization"])
        ocr = self.protocol_ocr.get(compact(key).translate(OCR_MAP), set())
        if ocr:
            return _result(REVIEW, "OCR_VARIANT_SUSPECTED", None, options=sorted(ocr), reasons=[
                f"Differs from reference {sorted(ocr)} only by I/1 or O/0; not corrected automatically"])
        return _result(NOT_FOUND, "NONE", None)

    def match_product(self, value):
        raw = clean(value)
        if PROTOCOL_LIKE.fullmatch(raw.upper()):
            return _result(REVIEW, "NONE", None, reasons=["Value is a protocol identifier, not a product"])
        entry = self.product_exact.get(fold(raw))
        compact_hit = False
        if entry is None and re.search(r"\d", raw) and " " not in raw:
            entry = self.product_compact.get(compact(raw).casefold())
            compact_hit = entry is not None
        if entry:
            reasons = []
            if entry.kind in ("DESCRIPTION", "ASSAY") or entry.status != "VALID":
                reasons.append(f"Reference entry is {entry.kind}/{entry.status}: {'; '.join(entry.issues)}")
            reasons += [issue for issue in entry.issues if "spelling variant" in issue]
            if compact_hit:
                return _result(REVIEW if reasons else ALIAS, "NORMALIZED_PUNCTUATION", entry.value,
                               entry=entry.value, reasons=reasons)
            match_type = "EXACT" if entry.value == raw else "EXACT_CASE_INSENSITIVE"
            return _result(REVIEW if reasons else MATCHED, match_type, entry.value, entry=entry.value, reasons=reasons)
        hits = []
        for alias, kind in product_aliases(raw):
            keys = {fold(alias)} | ({compact(alias).casefold()} if kind == "CODE" or re.search(r"\d", alias) else set())
            for key in keys:
                exact = self.product_exact.get(key) or self.product_compact.get(key)
                if exact and exact.kind in ("SINGLE", "COMBINATION") and exact.status == "VALID":
                    hits.append((exact.value, "ALIAS_TO_ENTRY"))
                for alias_entry, target, alias_kind in self.product_alias.get(key, []):
                    if alias_entry.kind in ("DESCRIPTION", "ASSAY"):
                        continue
                    hits.append((target, alias_kind))
        targets = {}
        for target, kind in hits:
            targets.setdefault(fold(target), (target, kind))
        if len(targets) == 1:
            target, kind = next(iter(targets.values()))
            return _result(ALIAS, f"ALIAS_{kind}", target, entry=target)
        if len(targets) > 1:
            return _result(AMBIGUOUS, "ALIAS", None, options=sorted(t for t, _ in targets.values()),
                           reasons=["Matches several different reference products; not assumed interchangeable"])
        return _result(NOT_FOUND, "NONE", None)

    def match_country(self, value):
        key = country_key(value)
        if key in ("na", "n/a", ""):
            return _result(REVIEW, "MISSING_MARKER", None, reasons=["NA is a missing-value marker, not a country"])
        if key in self.countries:
            name, kind = self.countries[key]
            reasons = ["Non-specific territory ('Multiple Countries')"] if key == "multiple countries" else []
            match_type = "EXACT" if name == clean(value) else "EXACT_CASE_INSENSITIVE"
            if kind == "REGION":
                match_type = "REGION"
            return _result(REVIEW if reasons else MATCHED, match_type, name, entry=name, reasons=reasons)
        if key in AMBIGUOUS_COUNTRIES:
            options = [o for o in AMBIGUOUS_COUNTRIES[key] if country_key(o) in self.countries]
            return _result(AMBIGUOUS, "AMBIGUOUS_NAME", None, options=options,
                           reasons=[f"'{value}' can refer to {options}"])
        if key in self.country_variants:
            target = self.country_variants[key]
            return _result(ALIAS, "NAME_VARIANT", target, entry=target)
        return _result(NOT_FOUND, "NONE", None)


def _alternation(patterns, template, flags):
    if not patterns:
        return None
    return re.compile(template.format("|".join(patterns)), flags)


def _result(status, match_type, reference_value, entry=None, options=None, reasons=None):
    return {"status": status, "match_type": match_type, "reference_value": reference_value,
            "reference_entry": entry, "possible_references": options or [], "review_reasons": list(reasons or [])}


@lru_cache(maxsize=4)
def _index_for(signature):
    lists, _ = load_references()
    return ReferenceIndex(lists)


def get_index():
    lists, missing = load_references()
    signature = tuple((f, r.source, len(r.entries), r.lines_read) for f, r in sorted(lists.items()))
    return _index_for(signature), lists, missing


# ------------------------------------------------------- territory contexts
ORG_SUFFIX = re.compile(r"^\s*,?\s*(?:uc|ltd|limited|gmbh|inc|s\.?\s?a\.?|sas|b\.?\s?v\.?|pty|pvt|private|plc|llc|ag|kk|"
                        r"k\.k\.|s\.?r\.?l|s\.?p\.?a|co\.?|pharma\w*|laborator\w*|holdings?)\b")
ORG_PREFIX = re.compile(r"(?:gilead sciences|pharma\w*|laborator\w*|company|corporation|group)\s*\(?\s*$")
ADDRESS = re.compile(r"\b(?:street|road|avenue|drive|boulevard|lane|suite|floor|building|p\.?\s?o\.?\s?box|postal|"
                     r"zip|tel|telephone|fax|phone|e-?mail|address|located at|registered office|principal (?:place|office)|"
                     r"incorporated|organi[sz]ed(?: and existing)? under the laws of|having (?:its|a) (?:principal|registered))\b")
GOVERNING = re.compile(r"\b(?:governed by|governing law|laws of|jurisdiction|courts? of|arbitration|"
                       r"(?:distribution|licen[cs]e|supply|master|services|co-?promotion) agreement)\b")
CLINICAL = re.compile(r"\b(?:sites?|investigators?|enrol+(?:ed|ing|ment)?|subjects?|patients (?:in|from)|"
                      r"trials? (?:in|conducted)|study cent(?:er|re)s?|clinical sites?)\b")
REGULATORY = re.compile(r"\b(?:regulatory authorit\w*|competent authorit\w*|health authorit\w*|reporting|report(?:s|ed)?|"
                        r"submi(?:t|ssion|tted)|expedited|icsrs?|psurs?|pbrers?|dsurs?|ministry of health)\b")
CONTRACTUAL = re.compile(r"\b(?:territor(?:y|ies)|allocated|countr(?:y|ies) (?:listed|covered|of responsibility)|"
                         r"appendix|schedule|responsib(?:le|ility) for|co-?ordinate)\b")
CANDIDATE_CONTEXTS = {"CONTRACTUAL_TERRITORY", "REGULATORY_REPORTING", "AMBIGUOUS"}
BUSINESS_DAY = re.compile(r"\b(?:business days?|working days?|public holidays?|bank holidays?|saturday|sunday)\b")


def classify_country_context(text, start, end):
    left = text[max(0, start - 200):start].lower()
    right = text[end:end + 120].lower()
    # Address, organization, governing-agreement and trial-site wording must be
    # in the same sentence; territory headings may precede a long country list.
    sentence = re.split(r"[.;:]\s", left)[-1]
    right_sentence = re.split(r"[.;:]\s", right)[0]
    near = sentence[-120:] + " " + right_sentence[:80]
    if BUSINESS_DAY.search(sentence):
        return "BUSINESS_DAY_DEFINITION"
    if ORG_SUFFIX.match(right) or ORG_PREFIX.search(left[-40:]):
        return "ORGANIZATION_NAME_OR_ADDRESS"
    if ADDRESS.search(near) or re.search(r"\b\d{4,6}\b", sentence[-40:] + right_sentence[:25]):
        return "ORGANIZATION_NAME_OR_ADDRESS"
    negative = ("GOVERNING_AGREEMENT_REFERENCE" if GOVERNING.search(near) else
                "CLINICAL_TRIAL_LOCATION" if CLINICAL.search(near) else None)
    positive = ("CONTRACTUAL_TERRITORY" if CONTRACTUAL.search(left + " " + right) else
                "REGULATORY_REPORTING" if REGULATORY.search(near) else None)
    if positive and negative:
        return "AMBIGUOUS"
    return positive or negative or "OTHER_MENTION"


def territory_context(metadata):
    source = (metadata.get("territory_source") or "").lower()
    if "allocat" in source or "territor" in source or "appendix" in source:
        return "CONTRACTUAL_TERRITORY"
    if "regulatory" in source or "reporting" in source:
        return "REGULATORY_REPORTING"
    return "UNSPECIFIED"


# --------------------------------------------------------------- matching
FIELDS = {
    "protocol": {"values": ("protocol",), "candidates": ("protocol_candidates",),
                 "evidence": ("protocol", "protocol_candidates")},
    "products": {"values": ("products",), "candidates": ("additional_product_identifiers",),
                 "evidence": ("products", "additional_product_identifiers", "product_source")},
    "territory": {"values": ("territory",), "candidates": ("territory_candidates",),
                  "evidence": ("country_territory", "territory", "territory_candidates", "territory_source")},
}


def _as_list(value):
    if value in (None, "", [], {}):
        return []
    return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str) and v.strip()]


def split_countries(value, index):
    parts = [p.strip() for p in re.split(r"[,;]", value) if p.strip()]
    result = []
    for part in parts:
        key = country_key(part)
        if " and " in key and key not in index.countries and key not in index.country_variants:
            pieces = [p.strip() for p in re.split(r"\s+and\s+", part, flags=re.I)]
            if all(country_key(p) in index.countries or country_key(p) in index.country_variants for p in pieces):
                result.extend(pieces)
                continue
        result.append(part)
    return result


def _extracted_values(metadata, field_name, index):
    spec = FIELDS[field_name]
    seen, values = set(), []
    for origin, keys in (("extracted", spec["values"]), ("extracted_candidate", spec["candidates"])):
        for key in keys:
            for value in _as_list(metadata.get(key)):
                parts = split_countries(value, index) if field_name == "territory" else [value]
                for part in parts:
                    if fold(part) not in seen:
                        seen.add(fold(part))
                        values.append((part, origin, value))
    return values


def _annotate_value(index, field_name, value, origin, source_value, metadata, text, page_texts):
    matcher = {"protocol": index.match_protocol, "products": index.match_product, "territory": index.match_country}
    record = {"original_value": value, "origin": origin, **matcher[field_name](value)}
    if field_name == "territory":
        record["context"] = territory_context(metadata)
    evidence = (field_evidence(metadata, FIELDS[field_name]["evidence"], source_value)
                or field_evidence(metadata, FIELDS[field_name]["evidence"], value)
                or locate(value, text, page_texts))
    record["evidence"] = evidence
    if evidence is None:
        record["review_reasons"].append("No source evidence found for this value")
        record["status"] = REVIEW
    if origin == "extracted_candidate":
        record["review_reasons"].append("Existing extraction kept this value as a candidate, not a final value")
    return record


def _scan(pattern, text, page_texts):
    if pattern is None:
        return
    for page, page_text in _pages(text, page_texts):
        for match in pattern.finditer(page_text):
            yield page, page_text, match


def scan_protocols(index, text, page_texts, known):
    found = {}
    for page, page_text, match in _scan(index.protocol_scan, text, page_texts):
        key = index._protocol_lookup.get(compact(match.group(0)))
        if key and key not in known and key not in found:
            exact = protocol_norm(match.group(0)) == key
            found[key] = {"original_value": clean(match.group(0)), "origin": "reference_scan",
                          **_result(REVIEW, "EXACT" if exact else "NORMALIZED", key,
                                    entry=index.protocol_ids[key][0].value, reasons=[
                                        "Reference protocol found in the source text; not part of the extracted value"]),
                          "evidence": {"page": page, "snippet": _snippet(page_text, match.start(), match.end()),
                                       "method": "reference_list_scan"}}
    return list(found.values())


def scan_products(index, text, page_texts, known_targets, known_values):
    found = {}
    for page, page_text, match in _scan(index.product_scan, text, page_texts):
        term = index.product_terms.get(compact(match.group(0)).casefold())
        if not term:
            continue
        alias, kind, targets = term
        exact_target = [t for t in targets if fold(t) == fold(alias)]
        if exact_target:
            targets = set(exact_target)  # the term is itself a reference entry
        by_key = {}
        for target in sorted(targets):  # entries differing only by case are one product
            by_key.setdefault(fold(target), target)
        targets = set(by_key.values())
        target_keys = set(by_key)
        if target_keys & known_targets or fold(match.group(0)) in known_values:
            continue
        key = tuple(sorted(target_keys))
        if key in found:
            continue
        status, reasons = REVIEW, ["Reference product found in the source text; not part of the extracted value"]
        reference = sorted(targets)[0] if len(targets) == 1 else None
        if len(targets) > 1:
            status = AMBIGUOUS
            reasons.append(f"'{alias}' appears in several reference products; not assumed interchangeable")
        found[key] = {"original_value": clean(match.group(0)), "origin": "reference_scan",
                      **_result(status, f"ALIAS_{kind}" if fold(alias) != fold(reference or "") else "EXACT",
                                reference, entry=reference, options=sorted(targets) if len(targets) > 1 else None,
                                reasons=reasons),
                      "evidence": {"page": page, "snippet": _snippet(page_text, match.start(), match.end()),
                                   "method": "reference_list_scan"}}
    return list(found.values())


def scan_countries(index, text, page_texts, known):
    candidates, excluded = {}, defaultdict(set)
    for page, page_text, match in _scan(index.country_scan, text, page_texts):
        form = re.sub(r"\s+", " ", match.group(0))
        target = index.country_scan_targets.get(form)
        if not target:
            continue
        before = page_text[max(0, match.start() - 25):match.start()].lower().rstrip()
        if any(before.endswith(prefix) for prefix in COMPOUND_PREFIXES.get(target, ())):
            excluded["PART_OF_ANOTHER_PLACE_NAME"].add(target)
            continue
        context = classify_country_context(page_text, match.start(), match.end())
        if context not in CANDIDATE_CONTEXTS:
            excluded[context].add(target)
            continue
        if fold(target) in known or target in candidates:
            continue
        reasons = ["Reference country found in a territory/reporting context; not part of the extracted value"]
        if context == "AMBIGUOUS":
            reasons.append("Context mixes territory/reporting wording with address, trial-site or governing-agreement wording")
        candidates[target] = {"original_value": form, "origin": "reference_scan", "context": context,
                              **_result(REVIEW, "EXACT" if form == target else "NAME_VARIANT", target,
                                        entry=target, reasons=reasons),
                              "evidence": {"page": page, "snippet": _snippet(page_text, match.start(), match.end()),
                                           "method": "reference_list_scan"}}
    excluded = {k: sorted(v - set(candidates) - {t for t in v if fold(t) in known}) for k, v in excluded.items()}
    return list(candidates.values()), {k: v for k, v in excluded.items() if v}


def _summary(values, candidates):
    statuses = [v["status"] for v in values]
    counts = Counter(statuses)
    field_status = worst(statuses) if values else (REVIEW if candidates else "NO_EXTRACTED_VALUE")
    return {
        "field_status": field_status,
        "extracted_values": len(values),
        "matched": counts[MATCHED], "alias_matched": counts[ALIAS], "not_found": counts[NOT_FOUND],
        "ambiguous": counts[AMBIGUOUS], "review_required": counts[REVIEW],
        "reference_candidates": len(candidates),
    }


def apply_reference_matching(metadata, text, page_texts=None):
    """Reference-matching record for one document; does not modify `metadata`."""
    index, lists, missing = get_index()
    result = {"reference_files": {f: {"source": r.source, "entries": len(r.entries)} for f, r in lists.items()},
              "missing_reference_files": missing, "fields": {}}
    for field_name in FIELDS:
        if field_name not in lists:
            result["fields"][field_name] = {"summary": {"field_status": "REFERENCE_LIST_MISSING"},
                                            "values": [], "reference_candidates": []}
            continue
        values = [_annotate_value(index, field_name, value, origin, source, metadata, text, page_texts)
                  for value, origin, source in _extracted_values(metadata, field_name, index)]
        excluded = {}
        if field_name == "protocol":
            known = {protocol_norm(v["reference_value"] or v["original_value"]) for v in values}
            candidates = scan_protocols(index, text, page_texts, known)
        elif field_name == "products":
            targets = {fold(v["reference_value"]) for v in values if v["reference_value"]}
            targets |= {fold(o) for v in values for o in v["possible_references"]}
            candidates = scan_products(index, text, page_texts, targets, {fold(v["original_value"]) for v in values})
        else:
            known = {fold(v["reference_value"] or v["original_value"]) for v in values}
            candidates, excluded = scan_countries(index, text, page_texts, known)
        record = {"summary": _summary(values, candidates), "values": values, "reference_candidates": candidates}
        if field_name == "territory":
            record["excluded_mentions"] = excluded
        result["fields"][field_name] = record
    return result
