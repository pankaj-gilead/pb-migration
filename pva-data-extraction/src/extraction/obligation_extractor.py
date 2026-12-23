"""Extract reviewable duties from operative agreement clauses."""

import difflib
import re


NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

TIMELINE = re.compile(
    r"\b(?:(?:within|no\s+later\s+than)\s+"
    r"(?P<number>\d+|(?:zero|one|two|three|four|five|six|seven|eight|nine|"
    r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?)"
    r"(?:\s*\(\s*(?P<parenthetical>\d+|[Ii])\s*\))?\s+"
    r"(?P<qualifier>business|calendar|working)?\s*"
    r"(?P<unit>hours?|days?|weeks?|months?)\b|"
    r"as\s+soon\s+as\s+possible\b|"
    r"promptly(?:\s+(?:upon|on)\s+request)?\b)",
    re.IGNORECASE,
)
TABLE_REFERENCE = re.compile(
    r"\bTables?\s+(?:\d+|[IVX]+|one|two|three|four|five)"
    r"(?:\s*(?:,|and|&)\s*(?:\d+|[IVX]+|one|two|three|four|five))*\b|"
    r"\b(?:timelines?|timeframes?|table)\s+(?:set\s+out\s+|specified\s+|"
    r"outlined\s+|described\s+)?(?:below|above)\b",
    re.IGNORECASE,
)
DEFINITIONS_HEADING = re.compile(
    r"^(?:\d+\.?\s+)?(?:GLOSSARY\s+OF\b.*|DEFINITIONS)\s*$", re.IGNORECASE
)
# Section headings that end a definitions section: numbered ("4 Global Safety
# Database", "2. Modifications"), lettered ("A. Background") or Roman ("II. ...").
SECTION_HEADING = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?|[A-H]\.|[IVX]{1,4}\.)\s+"
    r"(?!.*\b(?:means|shall)\b)[A-Z][\w ,/&()'-]{2,60}$"
)
# A definitions section that only points elsewhere ends with that sentence.
DEFINITIONS_ELSEWHERE = re.compile(
    r"\b(?:set\s+forth|defined|contained)\s+in\s+(?:Addendum|Appendix|Annex|"
    r"Schedule|Exhibit)|\bshall\s+have\s+the\s+meaning\s+(?:ascribed|given|set\s+forth)",
    re.IGNORECASE,
)
BULLET_LINE = re.compile(
    r"^(?:[z•▪◦\uf0b7\uf0a7]|\(?[a-z]\)|\(?[ivx]{1,4}\)|"
    r"\d+(?:\.\d+)+\.?(?=\s+[A-Z])|\d+\.(?=\s+[A-Z]))\s+"
)
INLINE_BULLET = re.compile(r"\s[•▪\uf0b7\uf0a7]\s+")
CLAUSE_BREAK = "\u2029"
NON_DUTY = re.compile(
    r"^(?:shall|will)\s+(?:mean|refer\s+to|be\s+defined|have\s+the\s+meaning|"
    r"have\s+the\s+right|be\s+entitled|be\s+deemed|be\s+construed|"
    r"be\s+interpreted|be\s+governed|survive|(?:become|be)\s+effective|"
    r"take\s+effect|remain\s+in\s+(?:full\s+)?(?:force|effect))\b",
    re.IGNORECASE,
)
HYPOTHETICAL = re.compile(r"\b(?:for\s+example|e\.g\.|example:|hypothetical(?:ly)?)\W*$", re.I)
ORGANIZATION_SUFFIX = (
    r"(?:Inc|Ltd|Limited|LLC|L\.L\.C|Co|Company|Corporation|S\.A|AG|GmbH|"
    r"B\.V|SARL|Pharma\w*)\.?,?"
)


def _number_value(value):
    if value.isdigit():
        return int(value)
    parts = re.split(r"[-\s]+", value.casefold())
    if len(parts) == 1:
        return NUMBER_WORDS.get(parts[0])
    if (
        len(parts) == 2
        and NUMBER_WORDS.get(parts[0], 0) in range(20, 100, 10)
        and 0 < NUMBER_WORDS.get(parts[1], 0) < 10
    ):
        return NUMBER_WORDS[parts[0]] + NUMBER_WORDS[parts[1]]
    return None


def extract_timeline(clause):
    match = TIMELINE.search(clause)
    if not match:
        return {
            "reporting_timeline": None, "timeline_value": None,
            "timeline_unit": None, "trigger_event": None,
        }
    number = match.group("number")
    value = _number_value(number) if number else None
    parenthetical = match.group("parenthetical")
    if parenthetical:
        printed_value = (
            1 if parenthetical.casefold() == "i" and value == 1
            else int(parenthetical) if parenthetical.isdigit() else None
        )
        if printed_value is None or value is None or printed_value != value:
            value = None
    unit = match.group("unit")
    qualifier = match.group("qualifier")
    normalized_unit = (
        f"{qualifier.lower()} {unit.lower()}" if qualifier and unit
        else unit.lower() if unit else None
    )
    trigger = None
    embedded_trigger = re.search(r"\b(?:upon|on)\s+request\b", match.group(), re.I)
    if embedded_trigger:
        trigger = embedded_trigger.group()
    else:
        following = clause[match.end():]
        trigger_match = re.match(
            r"\s+((?:of|after|from|upon|on|if|when|following)\b"
            r"(?:(?!,\s*(?:to|provided|but)\b)[^;.])*)",
            following,
            re.IGNORECASE,
        )
        if trigger_match:
            trigger = trigger_match.group(1).strip()
    return {
        "reporting_timeline": match.group(),
        "timeline_value": value,
        "timeline_unit": normalized_unit,
        "trigger_event": trigger,
    }


def _repeated_page_lines(page_texts):
    """Lines repeated on many pages (headers/footers) and page-number lines."""
    counts = {}
    for page in page_texts or []:
        for line in {re.sub(r"\s+", " ", l).strip() for l in page.get("text", "").splitlines()}:
            if 6 <= len(line) <= 120 and not re.fullmatch(r"[\d.\s]+", line):
                key = re.sub(r"\d+", "#", line)
                counts[key] = counts.get(key, 0) + 1
    pages = len(page_texts or [])
    return {key for key, count in counts.items() if pages >= 3 and count >= max(3, pages * 0.3)}


def _is_page_artifact(line, repeated):
    # Number-only lines are never treated as page artifacts: in OCR text they
    # are as likely to be section numbers or values as page numbers.
    if re.fullmatch(r"[\d.\s]+", line):
        return False
    return bool(
        re.fullmatch(r"(?:Page\s*\d+\s*(?:of\s*\d+)?|-\s*\d+\s*-)", line, re.I)
        or re.sub(r"\d+", "#", line) in repeated
    )


CROSS_REFERENCE_WORD = re.compile(
    r"(?:Sections?|Clauses?|Tables?|Appendix|Appendices|Annex(?:es)?|Schedules?|Articles?|Paragraphs?)$",
    re.IGNORECASE,
)


def _only_deletes_safely(source, normalized):
    """True when normalized text only removes whole tokens and keeps every
    cross-reference number, so no word or number is altered."""
    source_tokens = re.sub(r"\s+([,;:.])", r"\1", source).split()
    target_tokens = normalized.split()
    matcher = difflib.SequenceMatcher(None, source_tokens, target_tokens, autojunk=False)
    for op, i1, i2, _, _ in matcher.get_opcodes():
        if op in {"replace", "insert"}:
            return False
        if op == "delete" and i1 > 0 and CROSS_REFERENCE_WORD.search(source_tokens[i1 - 1]):
            return False
    return True


def _normalize_clause(clause, removed_lines):
    """Return (normalized clause, flags, status) without changing source evidence.

    Only whole page-artifact lines at the end of the clause, runs of inserted
    outline numbers, and spaces before punctuation are removed. Nothing inside
    a word or number is ever changed.
    """
    flags = []
    normalized = re.sub(r"\s+", " ", clause).strip()
    artifacts = sorted(
        {re.sub(r"\s+", " ", line).strip() for line in removed_lines if line.strip()},
        key=len, reverse=True,
    )
    trimmed = True
    while trimmed:
        trimmed = False
        for line in artifacts:
            if normalized != line and normalized.endswith(" " + line):
                normalized = normalized[:-len(line)].rstrip()
                flags.append("PAGE_HEADER_OR_NUMBER_REMOVED")
                trimmed = True
    inside = [
        line for line in artifacts
        if re.search(rf"(?<!\S){re.escape(line)}(?!\S)", normalized)
    ]

    def outline_run(match):
        before = normalized[:match.start()].split()
        if before and CROSS_REFERENCE_WORD.search(before[-1]):
            return match.group()
        return " "

    stripped = re.sub(r"\s+(?:\d+(?:\.\d+){1,5}\.?\s+){2,}", outline_run, normalized)
    if stripped != normalized:
        flags.append("SECTION_NUMBERS_REMOVED")
        normalized = stripped
    spaced = re.sub(r"\s+([,;:.])", r"\1", normalized)
    if spaced != normalized:
        flags.append("PUNCTUATION_SPACING_NORMALIZED")
        normalized = spaced
    normalized = re.sub(r"\s+", " ", normalized).strip()
    unsafe = []
    if inside:
        unsafe.append("PAGE_ARTIFACT_INSIDE_CLAUSE")
    if not _only_deletes_safely(clause, normalized):
        normalized = re.sub(r"\s+", " ", clause).strip()
        flags = [flag for flag in flags if flag not in {
            "PAGE_HEADER_OR_NUMBER_REMOVED", "SECTION_NUMBERS_REMOVED",
            "PUNCTUATION_SPACING_NORMALIZED",
        }]
        unsafe.append("NORMALIZATION_REVERTED")
    if "\ufffd" in clause:
        unsafe.append("UNREADABLE_CHARACTER")
    if re.search(r"\b[a-z]{2,}-\s+[a-z]{2,}\b", clause):
        unsafe.append("POSSIBLE_BROKEN_WORD")
    if re.search(r"\b[A-Za-z]{2,}[0-9][A-Za-z]{2,}\b|\b[a-z]+[0-9][a-z]+\b", clause):
        unsafe.append("DIGIT_INSIDE_WORD")
    if re.search(r"\b(\w{3,})\s+\1\b", clause, re.I):
        unsafe.append("REPEATED_WORD")
    if re.search(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)[,;:.]{2,}|[|\u00a6]", clause):
        unsafe.append("IRREGULAR_PUNCTUATION")
    flags = list(dict.fromkeys(flags + unsafe))
    status = "REVIEW_REQUIRED" if unsafe else "NORMALIZED" if flags else "CLEAN"
    return normalized, flags, status


def _party_terms(page_texts, organizations):
    party_terms = {
        "each party", "each company", "the parties", "both parties",
        "either party", "distributor", "the distributor", "cro",
        "gsi", "the marketing authorization/license holder",
    }
    for organization in organizations or []:
        match = re.match(r"[A-Za-z]+(?:-[A-Za-z]+)*", organization)
        if match and len(match.group()) >= 3:
            party_terms.add(match.group())
        match = re.match(
            r"[A-Za-z]+(?:-[A-Za-z]+)*\s+[A-Za-z]+(?:-[A-Za-z]+)*",
            organization,
        )
        if match:
            party_terms.add(match.group())
    opening = " ".join(page.get("text", "") for page in (page_texts or [])[:3])
    aliases = re.findall(
        r'(?:\bor\s*["\u201c]([A-Z]{2,6})["\u201d\'\u2019]|'
        r'["\u201c]([A-Z]{2,6})["\u201d\'\u2019]\s+shall\s+refer\s+to\b|'
        rf'\b{ORGANIZATION_SUFFIX}\s*\(\s*(?:hereinafter\s+(?:referred\s+to\s+as\s+)?)?'
        r'["\u201c]([A-Z]{2,6})["\u201d\'\u2019]\s*\))',
        opening,
    )
    for alternatives in aliases:
        party_terms.update(alias for alias in alternatives if alias)
    return party_terms


def _split_parties(party):
    parts = re.split(r"\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+", party)
    return [re.sub(r"^each\s+of\s+", "", part, flags=re.I).strip()
            for part in parts if part.strip()]


def _timeline_details(clause, preceding):
    details = extract_timeline(clause)
    additional = []
    first = details["reporting_timeline"]
    if first and details["timeline_value"] is None and re.match(r"(?:as\s+soon|promptly)", first, re.I):
        # "as soon as possible but no later than two (2) weeks": keep the explicit deadline.
        later = extract_timeline(clause[clause.find(first) + len(first):])
        if later["timeline_value"] is not None:
            additional.append(first)
            details = later
    if not details["reporting_timeline"]:
        leading = re.search(
            r"\b(?:within|no\s+later\s+than)\s+[^,.;\u2029]{1,40},\s*$",
            preceding,
            re.IGNORECASE,
        )
        if leading:
            details = extract_timeline(leading.group().rstrip(", "))
            details["trigger_event"] = None
    table = TABLE_REFERENCE.search(clause)
    timeline = details["reporting_timeline"]
    if timeline and details["timeline_value"] is not None:
        resolution = "EXPLICIT"
    elif timeline and re.match(r"(?:as\s+soon|promptly)", timeline, re.I):
        resolution = "NON_NUMERIC"
    elif timeline:
        resolution = "REVIEW_REQUIRED"
    elif table:
        resolution = "TABLE_REFERENCE_REVIEW_REQUIRED"
    else:
        resolution = "NONE"
    details["reporting_table_reference"] = table.group() if table else None
    details["additional_timeline_expressions"] = additional
    details["timeline_resolution"] = resolution
    return details


RECITAL = re.compile(
    r"^agrees?\s+to\s+enter\s+into\s+(?:this|the)\b|^agrees?\s+as\s+follows\b",
    re.IGNORECASE,
)
NON_PARTY_ABBREVIATIONS = {
    "AE", "AES", "SAE", "SAES", "ADR", "SADR", "ICSR", "ICSRS", "SDEA", "PVA", "PSUR",
    "DSUR", "CCSI", "RMP", "EU", "EEA", "US", "USA", "UK", "PV", "SOP", "SOPS", "CIOMS",
    "MAH", "QPPV", "FDA", "EMA", "EMEA", "ICH", "GCP", "GVP", "IB", "PI", "SPC", "SMPC",
    "IND", "NDA", "CRF", "SUSAR", "DSPH", "PQC", "AND", "OR", "THE",
}
DESCRIPTIVE_VERB = r"(?:do|does|performs?|submits?|handles?|conducts?|manages?|owns?|holds?)"


def _split_segment_statements(content, party_terms):
    """Statements that begin right after a bullet or ', whereas' split and whose
    subject is an explicit party not in the recognized party list.

    Without this, splitting a merged clause would silently drop them. They are
    returned only as review candidates; nothing is inferred when no explicit
    subject is present.
    """
    known = {term.casefold() for term in party_terms}
    statements = []
    starts = [match.end() for match in re.finditer(CLAUSE_BREAK + r"|,\s*(?=whereas\b)", content)]
    for start in starts:
        segment = re.split(r"(?<!\bi\.e)(?<!\be\.g)[.;:](?:\s|$)|" + CLAUSE_BREAK, content[start:], maxsplit=1)[0]
        match = re.match(
            r"\s*(?:whereas\s+)?(?:(?P<intro>[^,.;\u2029]{3,60}),\s*)?"
            r"(?P<party>[A-Z]{2,6}|[A-Z][\w&.-]+(?:\s+[A-Z][\w&.-]+){0,3},?\s+"
            r"(?:Inc|Ltd|Limited|LLC|Company|Corporation)\.?)\s+"
            r"(?P<action>(?P<verb>shall|must|agrees?\s+to|(?:is|are)\s+required\s+to|"
            r"(?:is|are|will\s+be)\s+responsible\s+for|will\s+\w+|" + DESCRIPTIVE_VERB + r")\b"
            r".{3,600})$",
            segment.strip(),
        )
        if not match:
            continue
        party = match.group("party").strip().rstrip(",")
        if party.casefold() in known or party.upper() in NON_PARTY_ABBREVIATIONS:
            continue
        if NON_DUTY.match(match.group("action")) or RECITAL.match(match.group("action")):
            continue
        clause = segment.strip()[match.start("party"):].strip()
        reasons = ["PRESERVED_FROM_CLAUSE_SPLIT"]
        if not any(party.casefold().startswith(term + " ") for term in known if len(term) >= 3):
            reasons.insert(0, "PARTY_NOT_IN_RECOGNIZED_PARTIES")
        if re.fullmatch(DESCRIPTIVE_VERB, match.group("verb"), re.IGNORECASE):
            reasons.append("DESCRIPTIVE_WORDING_NOT_OPERATIVE")
        preceding = (match.group("intro") or "").strip()
        statements.append((party, clause, preceding, reasons))
    return statements


def extract_obligations(page_texts, organizations):
    party_terms = _party_terms(page_texts, organizations)
    parties = "|".join(
        re.escape(term) for term in sorted(party_terms, key=len, reverse=True)
    )
    boundary = (
        r"(?<!\bi\.e)(?<!\be\.g)[.;:](?:\s|$)|" + CLAUSE_BREAK + r"|,\s*(?=whereas\b)"
    )
    duty = re.compile(
        rf"\b(?P<party>(?:each\s+of\s+)?(?:{parties})"
        rf"(?:(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)"
        rf"(?:{parties}))*)\s+"
        r"(?P<action>(?:shall|must|agrees?\s+to|"
        r"(?:is|are)\s+required\s+to|"
        r"(?:is|are|will\s+be)\s+responsible\s+for|"
        r"will\s+(?:provide|notify|report|forward|exchange|send|confirm|submit|inform))"
        rf"\b(?:(?!{boundary}).){{8,700}})(?={boundary}|$)",
        re.IGNORECASE,
    )
    repeated = _repeated_page_lines(page_texts)
    results = []
    seen = {}
    in_definitions = False
    close_after_sentence = False
    for page in page_texts or []:
        lines = []
        removed = set()
        for line in page.get("text", "").splitlines():
            stripped = re.sub(r"\s+", " ", line).strip()
            if not stripped:
                # A blank line is a paragraph boundary.
                if lines and lines[-1] != CLAUSE_BREAK:
                    lines.append(CLAUSE_BREAK)
                continue
            if DEFINITIONS_HEADING.match(stripped):
                in_definitions = True
                close_after_sentence = False
                continue
            if in_definitions and (
                re.fullmatch(r"SAFETY\s+DATA\s+EXCHANGE", stripped, re.IGNORECASE)
                or re.match(r"^\d+\s+[A-Z][A-Z /&-]{6,}$", stripped)
                or SECTION_HEADING.match(stripped)
            ):
                in_definitions = False
            if in_definitions:
                if DEFINITIONS_ELSEWHERE.search(stripped):
                    close_after_sentence = True
                if close_after_sentence and re.search(r"[.;]\s*$", stripped):
                    in_definitions = close_after_sentence = False
                continue
            if _is_page_artifact(stripped, repeated):
                removed.add(stripped)
            if BULLET_LINE.match(stripped):
                lines.append(CLAUSE_BREAK)
            lines.append(INLINE_BULLET.sub(f" {CLAUSE_BREAK} ", stripped))
        # strip(" "), not strip(): CLAUSE_BREAK (U+2029) counts as whitespace.
        content = re.sub(r"[^\S\u2029]+", " ", " ".join(lines)).strip(" ")
        found = []
        for match in duty.finditer(content):
            clause = match.group().strip()
            preceding = content[max(0, match.start() - 120):match.start()]
            sentence_start = max(
                preceding.rfind(". "), preceding.rfind("; "), preceding.rfind(CLAUSE_BREAK)
            )
            preceding = preceding[sentence_start + 1:] if sentence_start >= 0 else preceding
            if re.search(r"\b(?:until|unless|whether)\s*$", preceding, re.IGNORECASE):
                continue
            if NON_DUTY.match(match.group("action")) or RECITAL.match(match.group("action")):
                continue
            found.append((match.group("party"), clause, preceding, []))
        found += _split_segment_statements(content, party_terms)
        for party, clause, preceding, extra_reasons in found:
            normalized, flags, normalization_status = _normalize_clause(clause, removed)
            key = re.sub(r"[^a-z0-9]+", "", normalized.casefold())
            if key in seen:
                original = seen[key]
                if page.get("page") not in original["additional_source_pages"] + [original["page"]]:
                    original["additional_source_pages"].append(page.get("page"))
                continue
            action = normalized[len(party):].strip() if normalized.startswith(party) else (
                normalized.split(party, 1)[1].strip() if party in normalized else normalized
            )
            review_reasons = list(extra_reasons)
            if HYPOTHETICAL.search(preceding):
                review_reasons.append("HYPOTHETICAL_OR_EXAMPLE_CONTEXT")
            if normalization_status == "REVIEW_REQUIRED":
                review_reasons.append("OCR_ARTIFACTS")
            timeline = _timeline_details(clause, preceding)
            timeline_reason = {
                "REVIEW_REQUIRED": "TIMELINE_VALUE_UNRESOLVED",
                "TABLE_REFERENCE_REVIEW_REQUIRED": "TIMELINE_IN_REFERENCED_TABLE",
            }.get(timeline["timeline_resolution"])
            if timeline_reason:
                review_reasons.append(timeline_reason)
            record = {
                "responsible_party": party,
                "responsible_parties": _split_parties(party),
                "action": action,
                **timeline,
                "source_clause": clause,
                "normalized_clause": normalized,
                "ocr_flags": flags,
                "normalization_status": normalization_status,
                "page": page.get("page"),
                "additional_source_pages": [],
                "review_reasons": review_reasons,
                "extraction_status": "REVIEW_REQUIRED",
            }
            seen[key] = record
            results.append(record)
    return results
