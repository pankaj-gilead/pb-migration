import re
METADATA_SCHEMA = {

    "document_type": None,

    "template": None,

    "effective_date": None,

    "organization": None,

    "product": None,

    "territory": None,

    "protocol": None,

    "agreement_title": None,

    "version": None
}

KNOWN_COMPANY_SUFFIXES = [

    "INC",
    "INC.",
    "LIMITED",
    "LTD",
    "LTD.",
    "LLC",
    "COMPANY",
    "CORPORATION",
    "& CO."
]
KNOWN_PRODUCTS = [

    "AMBISOME",

    "ATRIPLA",
    "EMTRIVA",

    "TRUVADA",
    "DAUNOXOME",

    "VIREAD",

    "BIKTARVY",

    "VEKLURY",

    "DESCOVY",

    "HARVONI",

    "EPCLUSA"
]

import re
import json
import os

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx

from src.template_matching.rule_based_family_matcher import (
    classify_document
)


# =====================================================
# Load Document
# =====================================================

def get_document_text(document_path, content=None):
    """Return document text. With `content` (bytes), parse in memory;
    `document_path` is then used only for its file extension."""

    import io
    import os

    extension = os.path.splitext(
        document_path
    )[1].lower()

    # ==========================================
    # PDF - Keep existing behavior unchanged
    # ==========================================

    if extension == ".pdf":

        return read_pdf(document_path if content is None else content)

    # ==========================================
    # DOCX - Extract paragraphs and tables
    # ==========================================

    elif extension == ".docx":

        from docx import Document

        doc = Document(document_path if content is None else io.BytesIO(content))

        text_parts = []

        # Extract paragraphs
        for paragraph in doc.paragraphs:

            text = paragraph.text.strip()

            if text:
                text_parts.append(text)

        # Extract tables
        for table in doc.tables:

            for row in table.rows:

                cells = []

                for cell in row.cells:

                    cell_text = cell.text.strip()

                    if cell_text:
                        cells.append(cell_text)

                if cells:
                    text_parts.append(
                        " : ".join(cells)
                    )

        return "\n".join(text_parts)

    else:

        raise ValueError(
            f"Unsupported file type: {extension}"
        )


def extract_effective_date(text):
    import re

    day_first = (
        r"\d{1,2}(?:st|nd|rd|th)?\s+"
        r"[A-Za-z]+\s*,?\s*\d{4}"
    )

    month_first = (
        r"[A-Za-z]+\s+\d{1,2},?\s+\d{4}"
    )

    date_pattern = rf"(?:{day_first}|{month_first})"

    patterns = [
        # Explicit labeled effective date
        rf"Effective\s+Date\s+of\s+Agreement\s*:\s*"
        rf"(?:Final\s+)?({date_pattern})",

        rf"Effective\s+Date\s*:\s*"
        rf"(?:Final\s+)?({date_pattern})",

        # Agreement is effective as of ...
        rf"\bAgreement\s+is\s+effective\s+as\s+of\s+"
        rf"({date_pattern})",

        # Parties ... effective as of ...
        rf"\beffective\s+as\s+of\s+"
        rf"({date_pattern})",

        # Explicit effective date in correspondence, without "as of".
        rf"\beffective\s+({date_pattern})",
    ]

    for pattern in patterns:
        match = re.search(
            pattern,
            text,
            re.IGNORECASE
        )

        if match:
            return match.group(1).strip()

    return None


MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
)


PARTY_ROLE_LABELS = {
    "distributor": "Distributor", "cro": "Clinical Research Organization",
    "contract research organisation": "Clinical Research Organization",
    "contract research organization": "Clinical Research Organization",
    "licensee": "Licensee", "licensor": "Licensor", "supplier": "Supplier", "manufacturer": "Manufacturer",
    "service provider": "Service Provider", "vendor": "Service Provider", "contractor": "Service Provider",
}


def extract_party_role_candidates(text):
    """Roles the agreement itself assigns to the counterparty in its opening,
    e.g. KlinEra ("CRO") or Delta Medical Promotions AG (the "Distributor").

    Returns [{"role", "label", "snippet"}]; Gilead's own label is ignored.
    """
    import re
    opening = re.sub(r"\s+", " ", text[:8000])
    names = "|".join(re.escape(k) for k in sorted(PARTY_ROLE_LABELS, key=len, reverse=True))
    pattern = re.compile(
        rf"\(\s*(?:the\s+)?[\"'\u201c\u2018\u00ab]?\s*(?P<label>{names})\s*[\"'\u201d\u2019\u00bb]?\s*\)",
        re.IGNORECASE,
    )
    found = {}
    for match in pattern.finditer(opening):
        role = PARTY_ROLE_LABELS[match.group("label").casefold()]
        if role not in found:
            found[role] = {"role": role, "label": match.group("label"),
                           "snippet": opening[max(0, match.start() - 160):match.end() + 40].strip()}
    return list(found.values())


def extract_effective_date_candidates(text):
    import re

    match = re.search(
        r"\bEffective\s+Date(?:\s+of\s+Agreement)?\s*:\s*"
        r"(\d{1,2}\s+[A-Za-z]+)\b(?!\s*,?\s*\d{4})",
        text,
        re.IGNORECASE,
    )
    # Only a real month name; OCR fragments such as "01 Novemb:r" are not dates.
    if not match or match.group(1).split()[-1].casefold() not in MONTH_NAMES:
        return []
    return [match.group(1).strip()]


def extract_version(text):

    patterns = [

        r"Version Number[:\s]+([0-9]+(?:\.[0-9]+)*)(?![0-9./-])",

        r"VersionNumber[:\s]+([0-9]+(?:\.[0-9]+)*)(?![0-9./-])",

        r"Version[:\s]+([0-9]+(?:\.[0-9]+)*)(?![0-9./-])"
    ]

    for pattern in patterns:

        match = re.search(
            pattern,
            text,
            re.IGNORECASE
        )

        if match:

            return match.group(1)

    return None
def extract_explicit_parties(text):
    import re

    # Locate a clearly labeled PARTIES section.
    match = re.search(
        r"\bPARTIES\s*[•:\s]+(.*?)\s*\bSUMMARY\b",
        text[:5000],
        re.IGNORECASE | re.DOTALL
    )

    if not match:
        return []

    section = match.group(1)

    # Use bullet points as organization boundaries.
    entries = re.split(r"\s*•\s*", section)

    organizations = []

    for entry in entries:
        entry = entry.strip(" ,.; ")

        if not entry:
            continue

        # Remove explanatory role labels.
        entry = re.sub(
            r"\s*\((?:US JV|EU MAH|Distributor)\)\s*$",
            "",
            entry,
            flags=re.IGNORECASE
        ).strip()

        if entry and entry not in organizations:
            organizations.append(entry)

    return organizations
def validate_organizations(organizations):
    import re

    cleaned = []
    seen = set()

    for organization in organizations:

        organization = str(organization).strip()
        # Remove explanatory role labels,
    # but preserve the legal organization name.
        # Correct OCR confusion between lowercase l and I
        # in the legal suffix Inc.
        organization = re.sub(
            r"\blnc\.?\b",
            "Inc",
            organization,
            flags=re.IGNORECASE
        )

        organization = re.sub(
            r"\s*\((?:Gilead|Distributor|"
            r"Droguerie;\s*Distributor|"
            r"US JV|EU MAH)\)\s*$",
            "",
            organization,
            flags=re.IGNORECASE
        )

        if not organization:
            continue

        # Reject excessively long extracted values.
        if len(organization) > 150:
            continue

        # Reject text containing obvious agreement clauses.
        invalid_phrases = [
            "THIS AGREEMENT",
            "WILL GOVERN",
            "SHALL BE",
            "ADVERSE EVENT",
            "DEFINITIONS",
            "APPLICABLE LAW",
            "FOR THE PURPOSES",
            "IN CONNECTION WITH",
            "HEREINAFTER",
            "PRINCIPAL OFFICE"
        ]

        upper = organization.upper()

        if any(
            phrase in upper
            for phrase in invalid_phrases
        ):
            continue

        # Normalize whitespace.
        organization = re.sub(
            r"\s+",
            " ",
            organization
        ).strip(" ,.;")

        if not organization:
            continue

        key = organization.casefold()

        if key not in seen:
            seen.add(key)
            cleaned.append(organization)

    return cleaned

def extract_ctsrp_organizations(text):
    import re

    header = re.sub(r"\s+", " ", text[:15000]).strip()
    # OCR often reads "Inc" as "lnc"; restore it before matching party names.
    header = re.sub(r"\b(Sciences\s*,?\s*)lnc\b", r"\1Inc", header)
    text = re.sub(r"\b(Sciences\s*,?\s*)lnc\b", r"\1Inc", text)
    if not re.search(
        r"CLINICAL TRIAL SAFETY REPORTING PROCEDURE|"
        r"SAFETY REPORTING PROCEDURE|"
        r"CTSRP",
        header,
        re.IGNORECASE
    ):
        return []

    organizations = []

    # Pattern 1:
    # Introductory agreement clause ending before
    # the first party's address or description.
    pattern = (
        r"(?:made\s+)?by\s+and\s+between\s+"
        r"(.{3,120}?)"
        r"\s+and\s+"
        r"(.{3,120}?)"
        r"(?=\s+(?:a\s+company|whose\s+principal|"
        r"having\s+its\s+principal|"
        r"\(\s*[\"“]?CRO|"
        r"\(\s*[\"“]?Gilead))"
    )

    match = re.search(
        pattern,
        header,
        re.IGNORECASE
    )

    if match:
        organizations.extend([
            match.group(1),
            match.group(2)
        ])

    # Pattern 2:
    # Contact list heading, for example:
    # Contact List for Klinera Global Services and Gilead
    if not organizations:

        match = re.search(
            r"Contact\s+List\s+for\s+"
            r"(.{3,100}?)"
            r"\s+and\s+"
            r"(.{3,100}?)"
            r"\s+CTSRP\b",
            header,
            re.IGNORECASE
        )

        if match:
            organizations.extend([
                match.group(1),
                match.group(2)
            ])

    # Resolve abbreviated organization names using
    # the full legal name found in the document.

    resolved = []

    for organization in organizations:

        if organization.strip().casefold() == "gilead":

            match = re.search(
                r"\bGilead\s+Sciences\s*,?\s*Inc\.?\b",
                text,
                re.IGNORECASE
            )

            if match:
                organization = match.group().strip()

        resolved.append(organization)

    # Check whether the agreement explicitly names
    # Gilead Sciences Inc as a party.

    party_match = re.search(
        r"by\s+and\s+between\s+"
        r"Gilead\s+Sciences\s*,?\s*Inc\.?",
        text[:5000],
        re.IGNORECASE
    )

    if party_match:

        full_name_match = re.search(
            r"Gilead\s+Sciences\s*,?\s*Inc\.?",
            party_match.group(),
            re.IGNORECASE
        )

        if full_name_match:

            full_name = full_name_match.group().strip()

            existing_names = [
                name.casefold()
                for name in resolved
            ]

            if full_name.casefold() not in existing_names:
                resolved.insert(0, full_name)

    return validate_organizations(resolved)

def extract_sdea_multiparties(text):
    """
    Extract contracting organizations from the multi-party
    Atripla SDEA introductory clause.

    This is a targeted fallback, not a general company-name
    extractor for all agreement types.
    """
    import re

    header = re.sub(r"\s+", " ", text[:15000]).strip()

    if not re.search(
        r"\bby\s+and\s+among\b",
        header,
        re.IGNORECASE
    ):
        return []

    # Capture only the contracting-party clause.
    match = re.search(
        r"\bby\s+and\s+among\s+(.+?)"
        r"(?=\s+for\s+the\s+Safety\s+Management\s+of\b)",
        header,
        re.IGNORECASE
    )

    if not match:
        return []

    parties_text = match.group(1)

    # Match the five legal entities appearing in this
    # multi-party SDEA structure.
    patterns = [
        r"Gilead\s+Sciences\s*,?\s*Inc\.?",
        r"Bristol-Myers\s+Squibb\s+Company",
        r"Merck\s*&\s*Co\.?\s*,?\s*Inc\.?",
        r"Bristol-Myers\s+Squibb\s*&\s*"
        r"Gilead\s+Sciences\s*,?\s*LLC",
        r"Bristol-Myers\s+Squibb\s+and\s+"
        r"Gilead\s+Sciences\s+Limited",
    ]

    organizations = []

    for pattern in patterns:
        found = re.search(
            pattern,
            parties_text,
            re.IGNORECASE
        )

        if found:
            organization = re.sub(
                r"\s+", " ", found.group()
            ).strip()

            organizations.append(organization)

    return validate_organizations(organizations)

def extract_agreed_by_organizations(text):
    """
    Extract contracting organizations from agreements
    using the phrase 'Agreement is agreed by'.
    """

    import re

    header = re.sub(
        r"\s+",
        " ",
        text[:15000]
    ).strip()

    pattern = (
        r"\bAgreement"
        r"(?:\s*\([^)]*\))?"
        r"\s+is\s+agreed\s+by\s+"
        r"(.{3,150}?)"
        r"(?:\s*\([^)]*\))?"
        r"\s+and\s+"
        r"(.{3,150}?)"
        r"(?=\s+(?:in\s+connection\s+with|"
        r"as\s+an\s+addendum\s+to)\b)"
    )

    match = re.search(
        pattern,
        header,
        re.IGNORECASE
    )

    if not match:
        return []

    organizations = [
        match.group(1).strip(" ,.;"),
        match.group(2).strip(" ,.;")
    ]

    return validate_organizations(organizations)
def extract_additional_organizations(text):
    """
    Targeted organization extraction fallback for:
    - Agreements entered into by two parties
    - Numbered contracting parties
    - OCR-corrupted 'by and between'
    - Agreements containing party aliases
    - Amendments with legal descriptions
    """

    import re

    header = re.sub(r"\s+", " ", text[:15000]).strip()

    # Match common legal company endings.
    suffix = (
        r"(?:Inc\.?|lnc\.?|Limited|Ltd\.?|"
        r"LLC|Corporation|Company|AG)"
    )

    # Legal company names may contain punctuation and spaces.
    company = rf"([A-Z][A-Za-z0-9&.,'() /\-]{{2,120}}?{suffix})"

    patterns = [
        # IDS: entered into by X and Y
        rf"\bentered\s+into\s+by\s+{company}"
        rf"(?:\s*\([^)]*\))?\s+and\s+{company}",

        # CTSRP: made by and between / OCR 'bewveen'
        rf"\bmade\s+by\s+and\s+(?:between|bewveen)\s+"
        rf"{company}(?:\s*\([^)]*\))?"
        rf".{{0,160}}?\s+and\s+{company}",

        # PVA: made by and between X (alias) and Y (alias)
        rf"\bmade\s+by\s+and\s+between\s+"
        rf"{company}(?:\s*\([^)]*\))?"
        rf"\s+and\s+{company}",

        # Numbered agreement parties
        rf"\bBetween\s*:\s*\(1\)\s*"
        rf"(.{{5,150}}?{suffix}"
        rf"(?:\s+d['’]?\s*b['’]?\s*/?\s*a\s+"
        rf"[A-Za-z][A-Za-z\s&.-]{{2,80}})?)"
        rf".{{0,250}}?\(2\)\s*"
        rf"(.{{5,150}}?{suffix})",

        # Amendment parties with legal descriptions
        rf"\bbetween\s+{company}"
        rf".{{0,250}}?\s+and\s+{company}",
    ]

    for pattern in patterns:

        match = re.search(
            pattern,
            header,
            re.IGNORECASE
        )

        if not match:
            continue

        organizations = [
            match.group(1).strip(" ,.;"),
            match.group(2).strip(" ,.;")
        ]

        organizations = validate_organizations(
            organizations
        )

        if len(organizations) == 2:
            return organizations

    return []

def extract_mta_organizations(text):
    """
    Extract organizations from a Pharmacovigilance
    Agreement incorporated into a Materials Transfer
    Agreement (MTA).
    """
    import re

    header = re.sub(r"\s+", " ", text[:2500]).strip()

    # Require both the PVA context and the MTA reference.
    if not re.search(
        r"PHARMACOVIGILANCE AGREEMENT",
        header,
        re.IGNORECASE
    ):
        return []

    pattern = (
        r"\bBackground\s+A\.\s*"
        r"(Roche)\s+and\s+"
        r"(Gilead\s+Sciences,\s*Inc\.?)"
        r"\s*,?\s*\(hereinafter\s+referred\s+to\s+as"
        r".{0,100}?"
        r"entered\s+into\s+a\s+Materials\s+Transfer\s+Agreement"
    )

    match = re.search(
        pattern,
        header,
        re.IGNORECASE
    )

    if not match:
        return []

    return [
        match.group(1).strip(),
        match.group(2).strip()
    ]

def extract_targeted_organizations(text):
    """
    Targeted fallback for:
    - CTSRP contact lists
    - CTSRP agreements with OCR-corrupted Inc
    - Pfizer/Gilead pharmacovigilance agreement

    Uses explicit party clauses, not general company mentions.
    """
    import re

    header = re.sub(r"\s+", " ", text[:2500]).strip()

    # Use the amendment heading to avoid treating parties to the incorporated
    # original agreement as parties to this amendment.
    amendment_parties = re.search(
        r"\bAMENDMENT\s*#\s*\d+\s+to\s+THE\s+"
        r"PHARMACOVIGILANCE\s+AGREEMENT\s+between\s+"
        r"(Bristol-Myers\s+Squibb\s+Company)\s+and\s+"
        r"(Gilead\s+Sciences,\s*Inc\.?)\s+Regarding\b",
        header,
        re.IGNORECASE,
    )
    if amendment_parties:
        return validate_organizations(amendment_parties.groups())

    # --------------------------------------------------------
    # CASE 1: CTSRP CONTACT LISTS
    # --------------------------------------------------------

    if re.search(
        r"Contact\s+List\s+for\s+"
        r"Clinical\s+Trial\s+Safety\s+Reporting\s+Procedure",
        header,
        re.IGNORECASE
    ) or re.search(
        r"Contact\s+List\s+for\s+(?:PRA|PPD)\s+and\s+Gilead",
        header,
        re.IGNORECASE
    ):

        match = re.search(
            r"Contact\s+List\s+for\s+"
            r"(PRA|PPD)\s+and\s+Gilead",
            header,
            re.IGNORECASE
        )

        if match:
            cro = match.group(1).upper()

            return [
                "Gilead Sciences, Inc",
                cro
            ]

    # --------------------------------------------------------
    # CASE 2: CTSRP AGREEMENTS
    # --------------------------------------------------------

    match = re.search(
        r"made\s+by\s+and\s+between\s+"
        r"(Gilead\s+Sciences,\s*[Il]nc\.?)"
        r".{0,180}?"
        r"\s+and\s+"
        r"(PPD|PRA\s+International)"
        r"\s*\(\"CRO\"\)",
        header,
        re.IGNORECASE
    )

    if match:
        return [
            "Gilead Sciences, Inc",
            match.group(2).strip()
        ]

    # --------------------------------------------------------
    # CASE 3: PFIZER/GILEAD PVA
    # --------------------------------------------------------

    match = re.search(
        r"\b(Pfizer\s+[Il]nc\.?)\s*"
        r"\(\"Pfizer\"\)\s+and\s+"
        r"(Gilead\s+Sciences,\s*Inc\.?)",
        header,
        re.IGNORECASE
    )

    if match:
        return [
            "Pfizer Inc",
            "Gilead Sciences, Inc"
        ]

    return []

def extract_organization(text):
    targeted = extract_targeted_organizations(text)

    if targeted:
        return targeted
    multiparties = extract_sdea_multiparties(text)

    if multiparties:
        return multiparties

    # Fujisawa-style agreement structure
    agreed_by_parties = extract_agreed_by_organizations(text)

    if agreed_by_parties:
        return agreed_by_parties
    
    additional_parties = extract_additional_organizations(text)
    mta_organizations = extract_mta_organizations(text)

    if mta_organizations:
        return mta_organizations
    if additional_parties:
        return additional_parties

    # Continue with existing extraction rules
    explicit_parties = extract_explicit_parties(text)

    if explicit_parties:
        return validate_organizations(explicit_parties)

    ctsrp_parties = extract_ctsrp_organizations(text)

    if ctsrp_parties:
        return ctsrp_parties
    import re

    header = re.sub(r"\s+", " ", text[:15000]).strip()

    # Extract the parties section using either document layout.
    patterns = [
        # Layout 1: Parties followed by safety management
        r"by\s*and\s*between\s*(.*?)\s*for\s*the\s*safety\s*management\s*of",

        # Layout 2: Parties followed by effective date
        r"by\s*and\s*between\s*(.*?)\s*effective\s*date\s*:",

        # Layout 3: Explicit parties section
        r"\bPARTIES\s*[•:\s]+(.*?)\s*SUMMARY\b"
    ]

    parties_text = None

    for pattern in patterns:
        match = re.search(
            pattern,
            header,
            re.IGNORECASE | re.DOTALL
        )

        if match:
            parties_text = match.group(1).strip()
            break

    if not parties_text:
        return []

    # Handle slash-separated organizations.
    if "/" in parties_text:
        parts = re.split(r"\s*/\s*", parties_text)
    else:
        # Recognize conjunctions after legal company suffixes.
        suffixes = (
            r"Inc\.?|Limited|Ltd\.?|Company|Group|"
            r"LLC|GmbH|AG|Kft|S\.A\.L\.?|S\.A\.?"
        )

        # Split only when "and" follows a legal suffix.
        # This helps preserve names containing "and".
        parties_text = re.sub(
            rf"(?i)({suffixes})\s+and\s+",
            r"\1|||",
            parties_text
        )

        # Handle compressed PDF text.
        parties_text = re.sub(
            rf"(?i)({suffixes})and(?=[A-Z])",
            r"\1|||",
            parties_text
        )

        parts = parties_text.split("|||")
        
    organizations = []

    for part in parts:
        part = part.strip(" ,.;")

        if not part:
            continue

        # Restore spaces in compressed PDF text.
        part = re.sub(
            r"(?<=[a-z])(?=[A-Z])",
            " ",
            part
        )

        part = re.sub(
            r"(?i)(Inc|Limited|Ltd|LLC)$",
            r" \1",
            part
        )

        part = re.sub(
            r"\s+",
            " ",
            part
        ).strip()

        if part and part not in organizations:
            organizations.append(part)

    return  validate_organizations(organizations)

def extract_agreement_title(text):
    import re

    # First handle compressed PDF text.
    compact = re.sub(r"\s+", "", text).upper()

    if "PHARMACOVIGILANCEAGREEMENT" in compact:
        return "PHARMACOVIGILANCE AGREEMENT"

    # Preserve other agreement types.
    patterns = [
        r"FIRST AMENDED\s*&\s*RESTATED SAFETY DATA EXCHANGE AGREEMENT",
        r"SAFETY DATA EXCHANGE AGREEMENT",
        r"CLINICAL TRIAL SAFETY REPORTING PROCEDURE"
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)

        if match:
            return match.group().strip()

    return None

def extract_bms_compounds(text):
    """
    Extract compound identifiers from the explicit
    combined-therapy scope statement.

    Avoid collecting every identifier mentioned
    throughout the document.
    """

    import re

    normalized = re.sub(
        r"\s+",
        " ",
        text[:5000]
    ).strip()

    # Match the explicit combined-therapy heading.
    pattern = (
        r"Regarding\s+Combined\s+Therapy\s+of\s+"
        r"NS5A\s+Inhibitor\s*\("
        r"(BMS-\d{4,8})"
        r"\)\s+and\s+NS5B\s+Inhibitor\s*\("
        r"(PSI-\d{3,5})"
        r"\)"
    )

    match = re.search(
        pattern,
        normalized,
        re.IGNORECASE
    )

    if not match:
        return []

    return [
        match.group(1).upper(),
        match.group(2).upper()
    ]

def extract_contextual_products(text):
    """
    Extract product names from specific agreement contexts.

    These rules are limited to patterns verified in the
    current sample documents.
    """
    import re

    header = re.sub(r"\s+", " ", text[:15000]).strip()

    products = []

    patterns = [
        r"For\s+the\s+Safety\s+Management\s+of\s+.{0,180}?"
        r"\b(Hepsera)\b",

        # Explicit Hepsera ingredient definitions identify the medicinal product.
        r"\b(Hepsera)(?:[@®™])?\s*\(\s*Adefovir\s+dipivoxil\b",

        # CTSRP: explicit medicinal product list
        r"for\s+(Ranolazine\s+and\s+Metformin)"
        r"\s*\(\"Medicinal\s+Product",

        r"for\s+(GS-7977,\s*Peginterferon\s+Alfa\s+2a"
        r"\s+and\s+Ribavirin)"
        r"\s*\(\"Medicinal\s+Product",

        # CTSRP study title with an explicit investigational-product list.
        r"study\s+to\s+investigate\s+the\s+efficacy\s+and\s+safety\s+of\s+"
        r"(GS-7977)\s+with\s+(Peginterferon\s+Alfa\s+2a)\s+and\s+(Ribavirin)",

        # Amendment notice explicitly identifies the product handled by Gilead.
        r"Gilead\s+only\s+to\s+receive\s+(GS-7977)\s+SAE",

        # CTSRP study title
        r"Single-Agent\s+(GS-1101\s*\(CAL-101\))",

        # PVA agreement title
        r"Between\s+Pfizer\s+and\s+Gilead\s+for\s+(cidofovir)",

        # SDEA product definition
        r"Medicinal\s+Product\s+is\s+known\s+as\s+(Flolan)(?:[@®™])?",

        # Clinical trial background
        r"Roche\s+is\s+willing\s+to\s+supply\s+"
        r"(Pegasys)(?:[@®™])?\s+and\s+"
        r"(Copegus)(?:[@®™])?",
    ]

    for pattern in patterns:
        match = re.search(
            pattern,
            header,
            re.IGNORECASE
        )

        if not match:
            continue

        for value in match.groups():

            if not value:
                continue

            # Split explicit product lists.
            values = re.split(
                r"\s*,\s*|\s+and\s+",
                value
            )

            for product in values:
                product = product.strip()

                if product:
                    products.append(product)

    # Deduplicate while preserving order.
    unique = []
    seen = set()

    for product in products:
        key = product.casefold()

        if key not in seen:
            seen.add(key)
            unique.append(product)

    return unique



def extract_product(text):

    text = text.upper()

    products = []

    for product in KNOWN_PRODUCTS:

        if product in text:

            products.append(
                product
            )

    return sorted(
        set(products)
    )
def extract_bms_protocol(text):
    """
    Extract BMS protocol identifiers from explicit
    Protocol references.

    Avoid ordinary words and unrelated product identifiers.
    """

    import re

    pattern = (
        r"\bProtocol\s+"
        r"([A-Z]{1,3}\d{5,8})\b"
    )

    matches = re.findall(
        pattern,
        text,
        re.IGNORECASE
    )

    results = []
    seen = set()

    for value in matches:

        value = value.upper()

        if value not in seen:
            seen.add(value)
            results.append(value)

    return results

def extract_protocol(text):

    import re

    patterns = [
        r"\b(?:GS|GX)-[A-Z]{2}-\d{3}-\d{4}\b",
        r"\b(?:GS|GX)-\d{3}-\d{4}\b",
        r"\bAI\d{6}\b"
    ]

    results = []

    for pattern in patterns:

        matches = re.findall(
            pattern,
            text,
            re.IGNORECASE
        )

        results.extend(matches)

    results = list(dict.fromkeys(results))

    return results if results else None

KNOWN_COUNTRIES = [

    "THAILAND",

    "INDIA",

    "JAPAN",

    "AUSTRALIA",

    "UNITED STATES",

    "CANADA",

    "GERMANY",

    "FRANCE"
]

def extract_territory(text, appendix_window=900):
    import re
    COUNTRIES = [
        "United States",
        "United Kingdom",
        "Canada",
        "Thailand",
        "India",
        "Afghanistan",
        "Antigua and Barbuda",
        "Bahamas",
        "Bangladesh",
        "Barbados",
        "Belize",
        "Bhutan",
        "Bolivia",
        "Cambodia",
        "China",
        "Cyprus",
        "Dominica",
        "Dominican Republic",
        "Estonia",
        "Grenada",
        "Guatemala",
        "Guyana",
        "Haiti",
        "Honduras",
        "Hong Kong",
        "Indonesia",
        "Jamaica",
        "Japan",
        "Laos",
        "Latvia",
        "Lithuania",
        "Maldives",
        "Malta",
        "Australia",
        "Mongolia",
        "Myanmar",
        "Nepal",
        "Nicaragua",
        "New Zealand",
        "Pakistan",
        "Panama",
        "Philippines",
        "Saint Kitts and Nevis",
        "Saint Lucia",
        "Saint Vincent and the Grenadines",
        "Singapore",
        "Malaysia",
        "Slovenia",
        "Sri Lanka",
        "Suriname",
        "Syria",
        "Trinidad and Tobago",
        "Vietnam",
        "Yemen",
        "Taiwan",
        "South Korea",
        "Lebanon",
        "Bulgaria",
        "Czech Republic",
        "Poland",
        "Romania",
        "Slovakia",
        "Ukraine",
        "Moldova",
        "Mexico",
        "Argentina",
        "Israel",
        "Tajikistan",
        "Uzbekistan",
        "Kyrgyzstan",
        "Belarus",
        "Georgia",
        "Armenia",
        "Azerbaijan",
        "Kazakhstan",
        "Turkmenistan",
        "Switzerland",
        "Germany",
        "Algeria",
        "Angola",
        "Benin",
        "Botswana",
        "Burkina Faso",
        "Burundi",
        "Cameroon",
        "Cape Verde",
        "Central African Republic",
        "Chad",
        "Comoros",
        "Congo",
        "Cote d'Ivoire",
        "Democratic Republic of the Congo",
        "Djibouti",
        "Egypt",
        "Equatorial Guinea",
        "Eritrea",
        "Ethiopia",
        "Gabon",
        "Gambia",
        "Ghana",
        "Guinea",
        "Guinea-Bissau",
        "Kenya",
        "Lesotho",
        "Liberia",
        "Libya",
        "Madagascar",
        "Malawi",
        "Mali",
        "Mauritania",
        "Mauritius",
        "Morocco",
        "Mozambique",
        "Namibia",
        "Niger",
        "Nigeria",
        "Rwanda",
        "Sao Tome and Principe",
        "Senegal",
        "Seychelles",
        "Sierra Leone",
        "Somalia",
        "Sudan",
        "Swaziland",
        "Tanzania",
        "Togo",
        "Tunisia",
        "Uganda",
        "Zambia",
        "Zimbabwe",
        "East Timor",
        "Timor-Leste",
        "Kiribati",
        "Tuvalu",
        "Nauru",
        "Palau",
        "Papua New Guinea",
        "Samoa",
        "Solomon Islands",
        "Vanuatu",
        "Fiji",
        "United Mexican States",
        "France",
        "Belgium",
        "Hungary",
        "South Africa",
        "Belgium",
        "Luxembourg",
        "Netherlands",
        "Ireland",
        "Norway",
        "Iceland",
        "Liechtenstein",
        "Brazil",
        "Finland",
        "Portugal",
        "Italy",
        "Denmark",
        "Greece",
        "Austria",
        "Sweden",
        "Germany",
        "Spain",
        "Tonga",
    ]
    normalized = re.sub(r"\s+", " ", text).strip()
    normalized = re.sub(
        r"(?<![A-Za-z0-9-])U\.?S\.?(?![A-Za-z0-9-])",
        "United States",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(
        r"\bAPPENDIX\s*(ONE|TWO)\b",
        r"APPENDIX \1",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(
        r"\bALLOCATED\s*TERRITORIES\b",
        "ALLOCATED TERRITORIES",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(r"\bSriLanka\b", "Sri Lanka", normalized, flags=re.IGNORECASE)
    ocr_country_forms = (
        (r"\bAf\s*anistan\b", "Afghanistan"),
        (r"\bAn\s*Ola\b", "Angola"),
        (r"\bAnti\s*a\s+and\s+B\s*arbuda\b", "Antigua and Barbuda"),
        (r"\bBan\s*l'?\s*adesh\b", "Bangladesh"),
        (r"\bBel\s+ium\b", "Belgium"),
        (r"\bBul\s*aria\b", "Bulgaria"),
        (r"\bCa\s+Verde\b", "Cape Verde"),
        (r"\bCentral\s+African\s+Re\s+public\b", "Central African Republic"),
        (r"\bCentral\s+African\s+Re\b", "Central African Republic"),
        (r"\bCon\s*o,\s*Dem\s+R(?:ep)?\.?\s+of\b", "Democratic Republic of the Congo"),
        (r"\bCon\s*o\b", "Congo"),
        (r"\bC\s+rus\b", "Cyprus"),
        (r"\bCzech\s+Re\b", "Czech Republic"),
        (r"\bDib\s+outi\b", "Djibouti"),
        (r"\bDominican\s+Re\s+ublic\b", "Dominican Republic"),
        (r"\bE\s+uatorial\s+Guinea\b", "Equatorial Guinea"),
        (r"\bEthio\s+ia\b", "Ethiopia"),
        (r"\bGu\s+ana\b", "Guyana"),
        (r"\bHun\b", "Hungary"),
        (r"\bIvor\s+Coast\b", "Cote d'Ivoire"),
        (r"\bK\s*zstan\b", "Kyrgyzstan"),
        (r"\bKen\b", "Kenya"),
        (r"\bLao\s+Peo\s*le['’]s\s+Dem\s+Re\s*ublic\b", "Laos"),
        (r"\bMada\s+ascar\b", "Madagascar"),
        (r"\bMoldolva\s+R(?:ep(?:\s+of)?)?\b", "Moldova"),
        (r"\bMozambi\s+ue\b", "Mozambique"),
        (r"\bM\s+anmar\b", "Myanmar"),
        (r"\bNicara\s+a\b", "Nicaragua"),
        (r"\bNi\s+er\b", "Niger"),
        (r"\bNi\s+eria\b", "Nigeria"),
        (r"\bS\s+ia\b", "Syria"),
        (r"\bS\s+ain\b", "Spain"),
        (r"\bSlovak\s+Re\s*ublic\b", "Slovakia"),
        (r"\bSao\s+Tome\s+and\s+Princi\b", "Sao Tome and Principe"),
        (r"\bSe\s+chelles\b", "Seychelles"),
        (r"\bSaint\s+Vincent\s+and\s+the\s+Grenadine\b", "Saint Vincent and the Grenadines"),
        (r"\bSurinam\b", "Suriname"),
        (r"\bTa['’]ikstan\b", "Tajikistan"),
        (r"\bTanzania,\s*U\s+Rep\s+of\b", "Tanzania"),
        (r"\bTo\s+o\b", "Togo"),
        (r"\bTrinidad\s+and\s+Toba\s+o\b", "Trinidad and Tobago"),
        (r"\bU\s+anda\b", "Uganda"),
        (r"\bUK\b", "United Kingdom"),
        (r"\bVanutu\b", "Vanuatu"),
    )
    for pattern, country in ocr_country_forms:
        normalized = re.sub(pattern, country, normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"Bel\s*[^A-Za-z]?\s*um", "Belgium", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"Be\s*igium", "Belgium", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"Luxembo(?:ur)?g?", "Luxembourg", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"Lebaron", "Lebanon", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"Pa\s*ua\s+New\s+Guinea", "Papua New Guinea", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"F[iı]\s*i", "Fiji", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"Fi['’]i", "Fiji", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"Timor\s+L['’]este", "East Timor", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bGerman\b", "Germany", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bItal\b", "Italy", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bNorwa\b", "Norway", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bPortu\s+al\b", "Portugal", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bN\s+iger\b", "Niger", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bSene\s+al\b", "Senegal", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bTon\s+a\b", "Tonga", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bUSA\b", "United States", normalized, flags=re.IGNORECASE)
    normalized = re.sub(
        r"\bCongo,\s*Dem\.\s*Rep\.\s*of\b",
        "Democratic Republic of the Congo",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(
        r"\bUnited\s+Republic\s+of\s+Tanzania\b",
        "Tanzania",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(
        r"\bC.te\s+d['’]Ivoire\b",
        "Cote d'Ivoire",
        normalized,
        flags=re.IGNORECASE,
    )
    found = {}
    country_pattern = re.compile(
        r"(?<![A-Za-z])(?:"
        + "|".join(re.escape(country) for country in sorted(COUNTRIES, key=len, reverse=True))
        + r")(?![A-Za-z])",
        re.IGNORECASE,
    )

    # Contractual allocation is only accepted in an Appendix One territory
    # table or by an explicit direct allocated-territory statement.
    appendix_matches = list(re.finditer(
        r"(?:APPENDIX\s*(?:ONE|1)|Attachment\s*(?:1|I|One))\s*:",
        normalized,
        re.IGNORECASE,
    ))
    for match in appendix_matches:
        section = normalized[
            match.end():match.end() + max(900, appendix_window)
        ]
        section = re.split(
            r"\bAPPENDIX\s*(?:ONE|TWO|T1WO|2)\b",
            section,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        contact_heading = re.search(
            r"\b(?:CONTACT\s+DETAILS|QPPV|SAFETY\s+CONTACTS)\b",
            section,
            re.IGNORECASE,
        )
        allocation_heading = re.search(
            r"\ballocated\s*(?:by\s*)?territor(?:y|ies)\b|"
            r"\baccess\s+countries\b|\breporting\s+responsibilit",
            section,
            re.IGNORECASE,
        )
        if contact_heading and (
            not allocation_heading
            or allocation_heading.start() > contact_heading.start()
        ):
            continue
        if contact_heading:
            section = section[:contact_heading.start()]
        for country_match in country_pattern.finditer(section):
            matched = country_match.group()
            for country in COUNTRIES:
                if matched.casefold() == country.casefold():
                    found[country.casefold()] = country
                    break

    # Also accept a direct "Allocated Territory is <country>" statement.
    direct = re.search(
        r"allocated\s+territor(?:y|ies)\s+(?:is|are)\s+"
        r"([A-Za-z][A-Za-z ,&.-]{2,80}?)(?:[.;]|\s+Such)",
        normalized,
        re.IGNORECASE,
    )
    if direct:
        for country_match in country_pattern.finditer(direct.group(1)):
            matched = country_match.group()
            for country in COUNTRIES:
                if matched.casefold() == country.casefold():
                    found[country.casefold()] = country
                    break

    direct_scope = re.search(
        r"allocated\s+territories?.{0,180}?effective\s+date\s+is\s+"
        r"([A-Za-z][A-Za-z ,&.-]{2,80}?)(?:[.;]|\s+Such)",
        normalized,
        re.IGNORECASE,
    )
    if direct_scope:
        for country_match in country_pattern.finditer(direct_scope.group(1)):
            matched = country_match.group()
            for country in COUNTRIES:
                if matched.casefold() == country.casefold():
                    found[country.casefold()] = country
                    break

    direct_allocated = re.search(
        r"allocated\s+territor(?:y|ies)\s+(?:of|is|are)\s+"
        r"([A-Za-z][A-Za-z ,&.-]{2,80}?)(?:[.;]|\s+in\s+connection)",
        normalized,
        re.IGNORECASE,
    )
    if direct_allocated:
        for country_match in country_pattern.finditer(direct_allocated.group(1)):
            matched = country_match.group()
            for country in COUNTRIES:
                if matched.casefold() == country.casefold():
                    found[country.casefold()] = country
                    break

    # Normalize alternate document spellings used by the allocated-territory
    # tables without silently treating addresses or business-day jurisdictions
    # as contractual territories.
    normalized_names = {
        "United Mexican States": "Mexico",
        "Timor-Leste": "East Timor",
    }
    normalized_values = [
        normalized_names.get(value, value)
        for value in found.values()
    ]
    found = {
        value.casefold(): value
        for value in normalized_values
    }

    return sorted(found.values(), key=str.casefold)
def extract_labeled_value(text, labels):
    import re

    for label in labels:

        pattern = (
            r"(?im)^\s*"
            + re.escape(label)
            + r"\s*:\s*([^\r\n]+)"
        )

        match = re.search(pattern, text)

        if match:
            value = match.group(1).strip()

            if value:
                return value

    return None

def extract_docx_metadata(text):

    effective_date = extract_labeled_value(
        text,
        [
            "Effective Date of Agreement",
            "Effective Date"
        ]
    )

    organization_labels = [
        "Gilead entity",
        "Gilead party",
        "CRO",
        "Distributor",
        "Other party"
    ]

    organizations = []

    for label in organization_labels:

        value = extract_labeled_value(
            text,
            [label]
        )

        if value and value not in organizations:
            organizations.append(value)

    products_text = extract_labeled_value(
        text,
        [
            "Medicinal Products",
            "Medicinal Product"
        ]
    )

    products = []

    if products_text:

        products = [
            item.strip()
            for item in products_text.split(";")
            if item.strip()
        ]

    territory = extract_labeled_value(
        text,
        [
            "Allocated Territory",
            "Allocated country",
            "Territory"
        ]
    )

    return {
        "effective_date": effective_date,
        "organization": organizations,
        "products": products,
        "territory": [territory] if territory else []
    }

# ============================================================
# MAIN BUSINESS AGREEMENT EXTRACTION
# ============================================================

def extract_main_business_agreement(text):
    import re
    text = re.sub(
        r"\bI\s+(January|February|March|April|May|June|July|August|"
        r"September|October|November|December)\b",
        r"1 \1",
        text,
        flags=re.IGNORECASE,
    )

    # Correct the specific OCR issue observed in Fujisawa.
    normalized_text = re.sub(
        r"(Amended\s+and\s+Restated\s+Agreement)"
        r"(.{0,100}?)"
        r"dated\s+June\s+IO,\s*2004",
        r"\1\2dated June 10, 2004",
        text,
        flags=re.IGNORECASE | re.DOTALL
    )
    normalized_text = re.sub(
        r"\bAugust\s+I\s+I,\s*2006\b",
        "August 11, 2006",
        normalized_text,
        flags=re.IGNORECASE,
    )

    day_first = (
        r"\d{1,2}(?:st|nd|rd|th)?\s+"
        r"[A-Za-z]+\s*,?\s*\d{4}"
    )

    month_first = (
        r"[A-Za-z]+\s+\d{1,2},?\s+\d{4}"
    )

    date_pattern = rf"(?:{day_first}|{month_first})"
    opening = normalized_text[:12000]

    contact_list_match = re.search(
        rf"\bThis\s+Contact\s+List\s+is\s+an\s+integral\s+part\s+of\s+"
        rf"the\s+(?P<name>(?:Clinical\s+Trial\s+)?Safety\s+Reporting\s+Procedure)"
        rf"\s+dated\s+(?P<date>{date_pattern})",
        opening,
        re.IGNORECASE,
    )
    if contact_list_match:
        name = re.sub(r"\s+", " ", contact_list_match.group("name")).strip()
        return f"{name} dated {contact_list_match.group('date').strip()}"

    contact_list_sdea = re.search(
        rf"\bThis\s+Contact\s+List\s+is\s+an\s+integral\s+part\s+of\s+"
        rf"the\s+(?P<name>(?:(?:first|second|third|fourth|fifth|sixth|"
        rf"seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th))\s+)?"
        rf"(?:Amended\s+and\s+Restated\s+)?Safety\s+Data\s+Exchange\s+Agreement)"
        rf"(?:\s+dated\s+(?P<date>{date_pattern}))?",
        opening,
        re.IGNORECASE,
    )
    if contact_list_sdea:
        name = re.sub(
            r"\s+", " ", contact_list_sdea.group("name")
        ).strip()
        date = contact_list_sdea.group("date")
        return f"{name} dated {date.strip()}" if date else name

    contact_list_pva = re.search(
        r"\bThis\s+Contact\s+List\s+is\s+an\s+integral\s+part\s+of\s+"
        r"the\s+Pharmacovigilance\s+Agreement\b",
        opening,
        re.IGNORECASE,
    )
    if contact_list_pva:
        return "Pharmacovigilance Agreement"

    agreement_candidates = extract_main_business_agreement_candidates(
        normalized_text
    )
    if len(agreement_candidates) > 1:
        # Several agreements are referenced; the operative scope clause
        # ("... in connection with the X Agreement dated D") identifies the
        # governing one. Without such a clause the choice stays for review.
        operative = re.search(
            rf"\bin\s+connection\s+with\s+(?:the\s+)?"
            rf"(?P<name>[A-Z][A-Za-z]*(?:\s+(?:and\s+)?[A-Z][A-Za-z]*){{0,5}}\s+Agreement)"
            rf"\s+dated(?:\s+as\s+of)?\s+(?P<date>{date_pattern})",
            opening,
        )
        if operative:
            proposal = re.sub(
                r"\s+", " ",
                f"{operative.group('name')} dated {operative.group('date')}",
            ).strip()
            matching = [
                c for c in agreement_candidates
                if re.sub(r"\W+", "", c).casefold() == re.sub(r"\W+", "", proposal).casefold()
            ]
            # The same agreement cited with a different date elsewhere is a
            # conflict in the source, not a choice: leave it for review.
            same_name_other_date = [
                c for c in agreement_candidates
                if c not in matching
                and c.split(" dated ")[0].casefold() == operative.group("name").casefold()
            ]
            if len(matching) == 1 and not same_name_other_date:
                return matching[0]
        return None

    referenced_sdea = None
    if not re.search(
        r"\bClinical\s+Collaboration\s+Agreement\b",
        normalized_text,
        re.I,
    ):
        referenced_sdea = re.search(
            rf"\bthat\s+certain\s+Safety\s+Data\s+Exchange\s+Agreement\b"
            rf".{{0,180}}?\bmade\s+as\s+of\s+({date_pattern})"
            rf".{{0,80}}?\band\s+amended\s+as\s+of\s+{date_pattern}",
            opening,
            re.IGNORECASE | re.DOTALL,
        )
    if referenced_sdea:
        return (
            "Safety Data Exchange Agreement dated "
            f"{referenced_sdea.group(1).strip()}"
        )

    product_match = re.search(
        rf"\bProduct\s+Agreement\b"
        rf".{{0,160}}?\b(?:dated(?:\s+as\s+of)?|as\s+of)\s+({date_pattern})",
        normalized_text,
        re.IGNORECASE | re.DOTALL,
    )
    if product_match:
        return f"Product Agreement dated {product_match.group(1).strip()}"

    # Prefer an explicitly named governing agreement in the operative
    # introductory clause. Generic glossary definitions are not evidence.
    named_agreements = [
        ("Access Distribution Agreement", r"access\s+distribution\s+agreement"),
        ("Distribution and Supply Agreement", r"distribution\s+and\s+supply\s+agreement"),
        ("License and Supply Agreement", r"license\s+and\s+supply\s+agreement"),
        ("Master Services Agreement", r"master\s+service(?:s)?\s+agreement"),
        ("Clinical Collaboration Agreement", r"clinical\s+collaboration\s+agreement"),
        ("Materials Transfer Agreement", r"materials\s+transfer\s+agreement"),
        ("Amended and Restated Agreement", r"amended\s+and\s+restated\s+agreement"),
        ("Manufacture and Distribution Agreement", r"manufacture\s+and\s+distribution\s+agreement"),
        ("Distribution Agreement", r"distribution\s+agreement"),
        ("License Agreement", r"licen(?:se|sing)\s+agreement"),
        ("Licensing Agreement", r"licensing\s+agreement"),
        ("Collaboration Agreement", r"collaboration\s+agreement"),
        ("Supply Agreement", r"supply\s+agreement"),
        ("Commercial Agreement", r"commercial\s+agreement"),
        ("Development Agreement", r"development\s+agreement"),
    ]

    for display_name, pattern in named_agreements:
        escaped = re.compile(
            rf"\b{pattern}\b"
            rf"(?:.{{0,160}}?\b(?:dated(?:\s+as\s+of)?|as\s+of)\s+({date_pattern}))?",
            re.IGNORECASE | re.DOTALL,
        )
        match = escaped.search(opening)
        if match:
            date_text = match.group(1)
            if date_text:
                return f"{display_name} dated {date_text.strip()}"
            return display_name

    clinical_match = re.search(
        rf"\bClinical\s+Collaboration\s+Agreement\b"
        rf".{{0,160}}?\b(?:dated|as\s+of)\s+({date_pattern})",
        normalized_text,
        re.IGNORECASE | re.DOTALL,
    )
    if clinical_match:
        return f"Clinical Collaboration Agreement dated {clinical_match.group(1).strip()}"

    # Product Agreement is only a fallback when it is explicitly operative,
    # not merely a glossary or definition.
    match = re.search(
        rf"in\s+connection\s+with\s+(?:the\s+)?(?:([A-Za-z ]*?)\s*)?"
        rf"product\s+agreement\s+dated\s+({date_pattern})",
        opening,
        re.IGNORECASE | re.DOTALL,
    )
    if match:
        return f"Product Agreement dated {match.group(2).strip()}"

    return None


def extract_main_business_agreement_candidates(text):
    import re

    collaboration_definition = re.search(
        r"\bCollaboration\s+Agreement\s*\(\s*s\s*\)\s*:\s*"
        r"One\s+or\s+all\s+of\s+the\s+following\s*:\s*"
        r"(?P<definition>.*?)(?=\bCommercializing\s+Parties\s*:)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if collaboration_definition:
        definition = collaboration_definition.group("definition")
        candidates = []
        agreement_dates = (
            (
                "Amended and Restated Collaboration Agreement",
                re.search(
                    r"\bAmended\s+and\s+Restated\s+Collaboration\s+Agreement\b"
                    r".{0,80}?\bdated\s+as\s+of\s+"
                    r"([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
                    definition,
                    re.IGNORECASE | re.DOTALL,
                ),
            ),
            (
                "Access Distribution Agreement",
                re.search(
                    r"\bAccess\s+Distribution\s+Agreement\b"
                    r".{0,180}?\bdated\s+as\s+of\s+"
                    r"(August\s+(?:11|I\s*I),?\s*2006)",
                    text,
                    re.IGNORECASE | re.DOTALL,
                ),
            ),
            (
                "EU MAH Shareholder Agreement",
                re.search(
                    r"\bEU\s+MAH\s+Shareholder\s+Agreement\b"
                    r".{0,80}?\bdated\s+as\s+of\s+"
                    r"([A-Za-z]+\s+\d{1,2},?\s+\d{4})",
                    definition,
                    re.IGNORECASE | re.DOTALL,
                ),
            ),
        )
        for name, match in agreement_dates:
            if not match:
                continue
            date = re.sub(r"I\s*I", "11", match.group(1), flags=re.IGNORECASE)
            candidates.append(f"{name} dated as of {date.strip()}")
        if (
            len(candidates) > 1
            and re.search(r"\bAmended\s+and\s+Restated\s+Collaboration\s+Agreement\b", definition, re.I)
            and re.search(r"\bAccess\s+Distribution\s+Agreement\b", definition, re.I)
            and re.search(r"\bEU\s+MAH\s+Shareholder\s+Agreement\b", definition, re.I)
        ):
            return candidates

    email_reference = re.search(
        r"\bexisting\s+SDEA\s+between\s+BMS\s+and\s+Pharmasset\b",
        text,
        re.IGNORECASE,
    )
    if email_reference and re.search(
        r"\b(?:From|Sent|Subject)\s*:",
        text[:3000],
        re.IGNORECASE,
    ):
        return ["Existing SDEA between BMS and Pharmasset"]

    date_pattern = (
        r"(?:\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+\s*,?\s*\d{4}|"
        r"[A-Za-z]+\s+\d{1,2},?\s+\d{4})"
    )
    manufacture_distribution_mentions = list(re.finditer(
        rf"\bManufacture\s+and\s+Distribution\s+Agreement\b"
        rf".{{0,180}}?\bdated\s+(?P<date>{date_pattern})",
        text,
        re.IGNORECASE | re.DOTALL,
    ))
    dated_references = []
    seen_dates = set()
    for mention in manufacture_distribution_mentions:
        date = re.sub(r"\s+", " ", mention.group("date")).strip()
        if date.casefold() in seen_dates:
            continue
        seen_dates.add(date.casefold())
        dated_references.append(
            f"Manufacture and Distribution Agreement dated {date}"
        )
    if len(dated_references) > 1:
        return dated_references

    marker = re.search(
        r"connection\s*with\s*the\s*following\s*agreements\s*"
        r"\(\s*together\s*,\s*the\s*[^A-Za-z0-9]{0,4}Distribution\s*Agreements",
        text,
        re.IGNORECASE,
    )
    if not marker:
        return []

    clauses = re.split(
        r"(?=\b[abc]\s*\))",
        text[marker.start():marker.start() + 5000],
        flags=re.IGNORECASE,
    )
    candidates = []
    for clause in clauses:
        agreement = re.search(
            r"Distribution\s*Agreement\s*between\s*Gilead\s*and\s*"
            r"([A-Za-z ]+?)\s*dated\s*"
            r"(\d{1,2}[A-Za-z~]*\s*[A-Za-z~]+\s*\d{4})",
            clause,
            re.IGNORECASE,
        )
        if not agreement:
            continue

        products = list(dict.fromkeys(
            match.group(1)
            for match in re.finditer(
                r"\b(?:for|and)\s*(AmBisome|Viread|Truvada|Atripla)",
                clause[:agreement.start()],
                re.IGNORECASE,
            )
        ))
        if not products:
            continue

        product_label = "/".join(products)
        candidates.append(
            f"Distribution Agreement for {product_label} "
            f"dated {agreement.group(2).strip()}"
        )
    return candidates

# ============================================================
# NATURE OF RELATIONSHIP EXTRACTION
# ============================================================

def extract_nature_of_relationship(text):
    import re
    # Prioritize explicit licensing language in the
    # introductory clauses of SDEA agreements.

    introduction = text[:3500]
    if re.search(
        r"\bManufacture\s+and\s+Distribution\s+Agreement\b",
        introduction,
        re.IGNORECASE,
    ):
        return "Manufacturing and Distribution"

    licensing_patterns = [
        r"\bexclusive.{0,40}\blicen[cs]e\b",
        r"\blicen[cs]e\s+to\s+develop\b",
        r"\bgrant\s+such\s+a\s+licen[cs]e\b",
    ]

    for pattern in licensing_patterns:
        if re.search(
            pattern,
            introduction,
            re.IGNORECASE | re.DOTALL
        ):
            return "Licensing"

    # Only classify relationships when agreement-related
    # language supports the classification.

    relationship_patterns = [
        (
            "Distribution",
            [
                r"\bdistribution agreement\b",
                r"\bappointed as (?:an? )?(?:exclusive )?distributor\b",
            ]
        ),
        (
            "Licensing",
            [
                r"\blicens(?:e|ing) agreement\b",
                r"\blicensor\b.{0,120}\blicensee\b",
                r"\bexclusive.{0,40}\blicen[cs]e\b",
                r"\blicen[cs]e\s+to\s+develop\b",
                r"\bexclusive.{0,40}\blicen[cs]e\b",
                r"\blicen[cs]e\s+to\s+develop\b",
            ]
        ),
        (
            "Collaboration",
            [
                r"\bcollaboration agreement\b",
            ]
        ),
        (
            "Supply",
            [
                r"\bsupply agreement\b",
            ]
        ),
        (
            "Services",
            [
                r"\bmaster services? agreement\b",
                r"\bservices? agreement\b",
            ]
        ),
    ]

    matches = []

    for relationship, patterns in relationship_patterns:

        for pattern in patterns:

            if re.search(
                pattern,
                text,
                re.IGNORECASE | re.DOTALL
            ):
                matches.append(relationship)
                break

    # Multiple relationship types may be mentioned.
    # Avoid selecting one arbitrarily.
    if len(matches) == 1:
        return matches[0]

    return None

def extract_allocated_territory_section_spans(text):
    normalized_text = re.sub(r"\s+", " ", text or "").strip()
    heading_pattern = re.compile(
        r"\b(?:APPENDIX\s*(?:ONE|1|I)|ATTACHMENT\s*(?:ONE|1|I))\s*:",
        re.IGNORECASE,
    )
    boundary_pattern = re.compile(
        r"\b(?:APPENDIX\s*(?:ONE|1|I|TWO|2|II)|"
        r"ATTACHMENT\s*(?:ONE|1|I|TWO|2|II))\s*:",
        re.IGNORECASE,
    )
    headings = list(heading_pattern.finditer(normalized_text))
    spans = []

    for heading in headings:
        following = boundary_pattern.search(normalized_text, heading.end())
        end = following.start() if following else len(normalized_text)
        section = normalized_text[heading.end():end]
        header_context = normalized_text[max(0, heading.start() - 220):heading.end()]
        allocation_marker = re.search(
            r"\ballocated\s*(?:by\s*)?territor(?:y|ies)\b|"
            r"\baccess\s+countries\b",
            section,
            re.IGNORECASE,
        )
        reporting_table = (
            re.search(
                r"\b(?:regulatory\s+reporting|reporting\s+responsibilit)",
                header_context,
                re.IGNORECASE,
            )
            and re.search(
                r"\b(?:countries|gilead|distributor|diatos|cro|merck|bms)\b",
                section[:350],
                re.IGNORECASE,
            )
        )
        if allocation_marker or reporting_table:
            spans.append((heading.end(), end))

    return spans


def extract_territory_provision_spans(text):
    normalized_text = re.sub(r"\s+", " ", text or "").strip()
    patterns = (
        r"\ballocated\s+territor(?:y|ies)\b.{0,240}?(?:[.;]|$)",
        r"\ballocated\s+country\b.{0,120}?(?:[.;]|$)",
        r"\b(?:responsible|responsibility)\s+for\s+regulatory\s+reporting\b"
        r".{0,180}?(?:[.;]|$)",
        r"\bregulatory\s+reporting\s+responsibilities\b"
        r".{0,240}?(?:[.;]|$)",
        r"\breporting\s+responsibilit(?:y|ies)\s+for\s+"
        r"[A-Za-z][A-Za-z ,&.-]{1,80}(?:[.;]|$)",
        r"\bThis\s+Safety\s+Reporting\s+Procedure\s+defines\s+the\s+"
        r"safety\s+reporting\s+responsibilities\s+for\s+the\s+following\s+"
        r"countries\s*:\s*[A-Za-z][A-Za-z ,&.-]{1,100}?"
        r"(?=\s+\d+\.\s+[A-Z]|[;]|$)",
        r"\bTerritory\s+The\s+fifty\s+\(\s*50\s*\)\s+states\s+of\s+the\s+"
        r"United\s+States\s+of\s+America\s+and\s+the\s+"
        r"District\s+of\s+Columbia\b",
    )
    spans = []
    for pattern in patterns:
        spans.extend(
            (match.start(), match.end())
            for match in re.finditer(pattern, normalized_text, re.IGNORECASE)
        )
    return sorted(set(spans))


def extract_territory_evidence_spans(text):
    return sorted(set(
        extract_allocated_territory_section_spans(text)
        + extract_territory_provision_spans(text)
        + extract_product_territory_summary_spans(text)
    ))


def extract_product_territory_summary_spans(text):
    normalized_text = re.sub(r"\s+", " ", text or "").strip()
    heading_pattern = re.compile(
        r"\bPRODUCT\s*/\s*TERRITORY\s+SUMMARY\b",
        re.IGNORECASE,
    )
    spans = []
    for heading in heading_pattern.finditer(normalized_text):
        boundary = re.search(
            r"\b(?:COMPLETED\s+BY|CONFIDENTIAL|PAGE\s+\d+\s+OF\s+\d+)\b",
            normalized_text[heading.end():],
            re.IGNORECASE,
        )
        end = (
            heading.end() + boundary.start()
            if boundary
            else min(len(normalized_text), heading.end() + 1200)
        )
        spans.append((heading.start(), end))
    return spans


def extract_allocated_territory_sections(text):
    normalized_text = re.sub(r"\s+", " ", text or "").strip()
    return [
        normalized_text[start:end]
        for start, end in extract_allocated_territory_section_spans(text)
    ]


# A party's duty to report to the regulatory authority of a named country,
# e.g. "CRO will be responsible for preparing and sending such ICSRs to the
# Regulatory Authority in India". Used only when no allocation schedule or
# explicit territory provision exists.
REGULATORY_AUTHORITY_REPORTING = re.compile(
    r"\b(?:responsible\s+for|will|shall)\b[^.;]{0,120}?"
    r"\b(?:send|sending|submit|submitting|report|reporting|forward|forwarding)\b"
    r"[^.;]{0,120}?\bRegulatory\s+Authorit(?:y|ies)\s+(?:in|of)\s+"
    r"(?P<countries>(?-i:[A-Z][A-Za-z'-]+(?:\s+[A-Z][A-Za-z'-]+)*"
    r"(?:\s*(?:,|\band\b|&)\s*[A-Z][A-Za-z'-]+(?:\s+[A-Z][A-Za-z'-]+)*)*))",
    re.IGNORECASE,
)


def extract_regulatory_reporting_spans(text):
    normalized_text = re.sub(r"\s+", " ", text or "").strip()
    return [
        (match.start(), match.end())
        for match in REGULATORY_AUTHORITY_REPORTING.finditer(normalized_text)
    ]


_ORG_NAME = r"[A-Z][A-Za-z&'-]*(?:\s+[A-Z][A-Za-z&'-]*){0,4}"
CORRESPONDENCE_ORGANIZATION_ROLES = (
    ("SENDER_ORGANIZATION",
     rf"\b(?:Kind\s+regards|Best\s+regards|Regards|Sincerely)\b[^\n]{{0,5}}(?:\n[^\n]*){{0,4}}?\n\s*"
     rf"(?P<org>{_ORG_NAME}\s+(?:Inc|Limited|Ltd|LLC|Company|Corporation|GmbH|S\.A)\.?)\s*$"),
    ("REFERENCED_AGREEMENT_PARTY",
     rf"\b(?:agreed\s+)?between\s+(?P<org>{_ORG_NAME})\s+and\s+(?P<org2>{_ORG_NAME})\b"),
    ("ASSIGNEE", rf"\bAssigned\s+to\s+(?P<org>{_ORG_NAME})\s+from\s+(?P<org2>{_ORG_NAME})\b"),
    ("STUDY_SPONSOR", rf"\bsponsored\s+by\s+(?P<org>{_ORG_NAME})\b|\b(?P<org2>{_ORG_NAME})\s+(?:is|are)\s+the\s+sponsors?\b"),
)
_ORG_STOPWORDS = {"the", "this", "that", "these", "all", "each", "dear", "please", "protocol", "therefore"}


def extract_correspondence_organization_mentions(page_texts):
    """Organizations named in correspondence, with the role the text gives them.

    These are mentions, not contracting parties: the Organization field is left
    unchanged. Names are kept exactly as written (e.g. "BMS"); no legal entity
    name is inferred.
    """
    mentions = []
    seen = set()
    for page in page_texts or []:
        page_text = page.get("text", "")
        flat = re.sub(r"[ \t]+", " ", page_text)
        for role, pattern in CORRESPONDENCE_ORGANIZATION_ROLES:
            flags = re.MULTILINE if role == "SENDER_ORGANIZATION" else 0
            source = flat if role == "SENDER_ORGANIZATION" else re.sub(r"\s+", " ", page_text)
            for match in re.finditer(pattern, source, flags):
                for group, group_role in (("org", role), ("org2", {
                    "ASSIGNEE": "ASSIGNOR_PREVIOUS_PARTY",
                    "REFERENCED_AGREEMENT_PARTY": "REFERENCED_AGREEMENT_PARTY",
                    "STUDY_SPONSOR": "STUDY_SPONSOR",
                }.get(role))):
                    if group_role is None or not match.group(group):
                        continue
                    name = re.sub(r"\s+", " ", match.group(group)).strip(" .,")
                    words = name.split()
                    while words and words[0].casefold() in _ORG_STOPWORDS:
                        words = words[1:]
                    name = " ".join(words)
                    if len(name) < 2 or (name.casefold(), group_role) in seen:
                        continue
                    seen.add((name.casefold(), group_role))
                    start = max(0, match.start() - 60)
                    mentions.append({
                        "name": name,
                        "role": group_role,
                        "contracting_party": False,
                        "page": page.get("page"),
                        "snippet": re.sub(r"\s+", " ", source[start:match.end() + 60]).strip(),
                    })
    return mentions


def extract_appendix_territories(text):
    import re

    allocation_sections = []
    schedule_sections = extract_allocated_territory_sections(text)
    summary_sections = []
    for section in schedule_sections:
        # Reuse the existing country normalization and recognition rules, but
        # only within this explicitly allocated schedule.
        scoped_section = "APPENDIX ONE: " + section
        countries = extract_territory(
            scoped_section,
            appendix_window=len(section) + 1,
        )
        if countries:
            allocation_sections.append(countries)

    normalized_text = re.sub(r"\s+", " ", text or "").strip()
    for start, end in extract_product_territory_summary_spans(text):
        section = normalized_text[start:end]
        countries = extract_territory(
            "APPENDIX ONE: Allocated Territories " + section,
            appendix_window=len(section) + 1,
        )
        if countries:
            allocation_sections.append(countries)
            summary_sections.append(section)

    source = "Allocated Territories Appendix"
    if not allocation_sections:
        for start, end in extract_territory_provision_spans(text):
            provision = re.sub(r"\s+", " ", text or "").strip()[start:end]
            provision = re.sub(
                r"\(\s*Appendix\s+One\s*\)",
                "",
                provision,
                flags=re.IGNORECASE,
            )
            countries = extract_territory(
                "APPENDIX ONE: " + provision,
                appendix_window=len(provision) + 1,
            )
            if countries:
                allocation_sections.append(countries)
        if allocation_sections:
            source = "Explicit Territory/Reporting Provision"
    reporting_provision_only = False
    if not allocation_sections:
        for match in REGULATORY_AUTHORITY_REPORTING.finditer(normalized_text):
            named = match.group("countries")
            countries = extract_territory(
                "APPENDIX ONE: " + named,
                appendix_window=len(named) + 1,
            )
            if countries:
                allocation_sections.append(countries)
        if allocation_sections:
            source = "Regulatory Reporting Provision (no allocation schedule)"
            reporting_provision_only = True
    if summary_sections:
        source = "Product/Territory Summary"

    territories = sorted(
        {country for section in allocation_sections for country in section},
        key=str.casefold,
    )
    if not territories:
        return {
            "territories": [],
            "status": "NOT_FOUND",
            "source": None,
        }

    ambiguous_schedule = (
        reporting_provision_only
        or bool(summary_sections)
        or
        len({
            tuple(sorted(section, key=str.casefold))
            for section in allocation_sections
        }) > 1
        or any(
            re.search(
                r"\bmutual\s+recognition\s+countries\b|"
                r"\bnational\s+licen[cs]es\b|"
                r"\bsub[- ]contracted\s*territories",
                section,
                re.IGNORECASE,
            )
            for section in schedule_sections
        )
    )
    if source == "Explicit Territory/Reporting Provision":
        for start, end in extract_territory_provision_spans(text):
            provision = normalized_text[start:end]
            if re.search(
                r"\ball\s+the\s+countries\s+of\s+(?:the\s+)?"
                r"(?:EU|European\s+Union)\b|"
                r"\ball\s+the\s+Access\s+Countries\b",
                provision,
                re.IGNORECASE,
            ):
                ambiguous_schedule = True
                break
    return {
        "territories": territories,
        "status": (
            "REVIEW_REQUIRED" if ambiguous_schedule else "EXTRACTED"
        ),
        "source": source,
    }
def clean_organization_names(organizations):
    """
    Clean extracted organization names conservatively.

    Removes known extraction artifacts without changing
    the original organization-extraction rules.
    """
    import re

    if not organizations:
        return []

    cleaned = []
    seen = set()

    for organization in organizations:
        name = re.sub(r"\s+", " ", str(organization)).strip()
        name = re.sub(
            r"\s*,?\s+a\s+(?:[A-Za-z]+\s+)*(?:corporation|merchantile corporation)\b",
            "",
            name,
            flags=re.IGNORECASE,
        )
        name = re.sub(
            r"\b(?:a\s+)?(?:corporation|company)\s+organised\s+under\s+the\s+laws\s+of\s+[A-Za-z\s]+",
            "",
            name,
            flags=re.IGNORECASE,
        )

        # Remove text accidentally captured from agreement headings.
        name = re.split(
            r"\s+for\s+the\s+Safety\s+Manag(?:ement)?\b",
            name,
            maxsplit=1,
            flags=re.IGNORECASE
        )[0].strip()

        # Reject obvious non-organization clause fragments.
        invalid_patterns = [
            r"\bNOW,\s*THEREFORE\b",
            r"\bthe\s+Parties\s+and\s+to\s+be\s+reported\b",
            r"\bcapitalized\s+terms\s+not\s+otherwise\s+defined\b",
            r"\bGILEAD\s+CONTACTS\b",
        ]

        if any(
            re.search(pattern, name, re.IGNORECASE)
            for pattern in invalid_patterns
        ):
            continue

        name = name.strip(" ,.;")

        if not name:
            continue

        key = name.casefold()

        if key not in seen:
            seen.add(key)
            cleaned.append(name)

    return cleaned

def extract_metadata(document_path, text=None, content=None):
    import re
    

    if text is None:
        text = get_document_text(document_path, content=content)

    classification = (
        classify_document(document_path, text=text, content=content)
    )

    protocol_values = extract_protocol(text) or extract_bms_protocol(text) or []
    protocol_candidates = []
    if (
        "GS-US-196-0103" in protocol_values
        and "GS-196-0103" in protocol_values
        and re.search(
            r"\bTrial\b.{0,800}\bGS-US-196-0103\b",
            text[:5000],
            re.IGNORECASE | re.DOTALL,
        )
    ):
        protocol_values = ["GS-US-196-0103"]
        protocol_candidates = ["GS-196-0103"]

    metadata = {

        "document_type":
            classification["family"],

        "agreement_title":
            extract_agreement_title(text),

        "effective_date":
            extract_effective_date(text),

        "effective_date_candidates":
            extract_effective_date_candidates(text),

        "version":
            extract_version(text),

        "organization":
            clean_organization_names(
                extract_organization(text)
            ),

        "products": (
            list(dict.fromkeys(
                (extract_product(text) or [])
                + (extract_bms_compounds(text) or [])
                + (extract_contextual_products(text) or [])
            ))
        ),

        "protocol": protocol_values,

        "protocol_candidates": protocol_candidates,

        "territory":
            extract_territory(text),
        "main_business_agreement":
            extract_main_business_agreement(text),

        "nature_of_relationship":
            extract_nature_of_relationship(text),
    }

    if (
        metadata["document_type"] == "AMENDMENT"
        and "Gilead Sciences, Inc" in (metadata.get("organization") or [])
        and re.search(
            r"\bBMS\s+and\s+Pharmasset\s+are\s+individually\s+referred\s+"
            r"to\s+as\s+[\"“]?Party",
            text[:5000],
            re.IGNORECASE,
        )
    ):
        metadata["organization_review_status"] = "REVIEW_REQUIRED"

        # Supplement metadata from DOCX labeled fields.
    # Preserve values already extracted successfully.

    if document_path.lower().endswith(".docx"):
        docx_metadata = extract_docx_metadata(text)

        for field, value in docx_metadata.items():
            if not metadata.get(field) and value:
                metadata[field] = value

    metadata.setdefault("third_party_type", None)
    metadata.setdefault("third_party_category", None)
    metadata.setdefault("therapeutic_area", None)
    metadata.setdefault("service_line_category", None)

    metadata["main_business_agreement"] = (
        extract_main_business_agreement(text)
    )
    metadata["main_business_agreement_candidates"] = (
        extract_main_business_agreement_candidates(text)
    )

    metadata["nature_of_relationship"] = (
        extract_nature_of_relationship(text)
    )

    appendix_result = extract_appendix_territories(text)

    metadata["territory_candidates"] = appendix_result["territories"]
    metadata["territory_review_status"] = appendix_result["status"]
    metadata["territory_source"] = appendix_result["source"]
    metadata["territory"] = (
        appendix_result["territories"]
        if appendix_result["status"] == "EXTRACTED"
        else []
    )

    effective_date = metadata.get("effective_date")

    if effective_date:
        metadata["effective_date_status"] = "EXTRACTED"
    else:
        metadata["effective_date_status"] = "NOT_FOUND"

    ##++++++++++++++++++++++++++++++++++++++++++
    # Product extraction review status
    bms_compounds = extract_bms_compounds(text)

    if bms_compounds:
        metadata["product_review_status"] = "REVIEW_REQUIRED"

        metadata["product_source"] = (
            "Combined Therapy Agreement Heading"
        )

        # Preserve additional identifiers for review.
        import re

        identifiers = re.findall(
            r"\b(?:BMS|PSI|GS)-\d{3,8}\b",
            text,
            re.IGNORECASE
        )

        metadata["additional_product_identifiers"] = sorted({
            identifier.upper()
            for identifier in identifiers
            if identifier.upper() not in bms_compounds
        })

    elif re.search(
        r"\bthere\s+is\s+no\s+medicinal\s+product\s+in\s+this\s+study\b",
        text,
        re.IGNORECASE,
    ):
        metadata["product_review_status"] = "NOT_APPLICABLE"
        metadata["product_source"] = None
        metadata["additional_product_identifiers"] = []

    else:
        in_scope, outside_scope, scope_method = split_products_by_scope(
            text, metadata.get("products") or []
        )
        if outside_scope:
            # Products of a governing agreement or explicitly excluded are
            # kept as candidates, not as products covered by this agreement.
            metadata["products"] = in_scope
            metadata["products_outside_scope"] = outside_scope
            metadata["product_scope_method"] = scope_method
        metadata["product_review_status"] = (
            "EXTRACTED" if metadata.get("products")
            else "NOT_FOUND"
        )

        metadata["product_source"] = None
        metadata["additional_product_identifiers"] = [
            item["product"] for item in metadata.get("products_outside_scope", [])
        ]

    type_of_document = extract_type_of_document(text, metadata.get("document_type"))
    metadata["type_of_document"] = type_of_document["value"]
    metadata["type_of_document_source"] = type_of_document
    metadata["party_role_candidates"] = extract_party_role_candidates(text)

    protocols = metadata.get("protocol") or []
    if isinstance(protocols, str):
        protocols = [protocols]
    if re.search(
        r"\bNo\s+sponsored\s+clinical\s+studies\s+are\s+ongoing\s+or\s+planned\b",
        text,
        re.IGNORECASE,
    ):
        metadata["protocol_review_status"] = "NOT_APPLICABLE"
    elif metadata.get("protocol_candidates"):
        metadata["protocol_review_status"] = "REVIEW_REQUIRED"
    elif len(protocols) > 1:
        compact_forms = {
            re.sub(r"[^A-Z0-9]", "", str(protocol).upper())
            for protocol in protocols
        }
        if len(compact_forms) > 1:
            metadata["protocol_review_status"] = "REVIEW_REQUIRED"
        else:
            metadata["protocol_review_status"] = "EXTRACTED"
    return metadata


SCOPE_CLAUSE = (
    r"\b(?:govern|cover)s?\s+(?:the\s+)?(?:global\s+)?"
    r"(?:safety\s+data\s+exchange|exchange\s+of\s+(?:safety\s+)?(?:information|data)|safety\s+reporting)"
)
SCOPE_END = r"\bby\s+them\b|\bin\s+connection\s+with\b|\bpursuant\s+to\b|\.\s"
GOVERNING_PRODUCT_CONTEXT = (
    r"\b(?:Distribution|Licen[cs]e|Supply|Collaboration|Master|Commercial)\s+Agreement\s+"
    r"(?:encomp\w*|cover\w*|includ\w*|appl\w*)"  # "encomp" also matches OCR "encompses"
)
EXCLUDED_PRODUCT_CONTEXT = (
    r"\b(?:exclud\w*|does\s+not\s+(?:apply|cover|include)|not\s+covered|except|"
    r"subject\s+of\s+a\s+separate\s+(?:[a-z]+\s+){0,4}agreement)\b"
)


def _compact_name(value):
    import re
    import unicodedata
    value = unicodedata.normalize("NFKD", str(value))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def product_scope_text(text):
    """(scope text, method) for the current agreement's own product scope."""
    import re
    opening = re.sub(r"\s+", " ", text[:25000])
    clause = re.search(SCOPE_CLAUSE, opening, re.IGNORECASE)
    if clause:
        tail = opening[clause.end():clause.end() + 700]
        end = re.search(SCOPE_END, tail, re.IGNORECASE)
        return tail[:end.start()] if end else tail, "agreement_scope_clause"
    title = re.search(
        r"for\s+the\s+Safety\s+Management\s+of\s+(.{3,250}?)"
        r"(?=Agreement\s+Last|Effective\s+Date|Version|Page\s|\b\d\.\s)",
        opening, re.IGNORECASE)
    if title:
        return title.group(1), "agreement_title"
    return None, None


def split_products_by_scope(text, products):
    """Separate products outside the current agreement's scope.

    A product leaves the final value only when (1) the agreement's own scope
    clause or title names other products but not this one, and (2) its
    mentions are explained by a governing-agreement or exclusion context.
    Otherwise the existing value is kept unchanged.
    """
    import re
    scope, method = product_scope_text(text)
    if not scope or not products:
        return list(products or []), [], method
    compact_scope = _compact_name(scope)
    in_scope = [p for p in products if _compact_name(p) and _compact_name(p) in compact_scope]
    if not in_scope:
        return list(products), [], method
    normalized = re.sub(r"\s+", " ", text)
    sentences = re.split(r"(?<=[.;])\s+", normalized)
    kept, outside = [], []
    for product in products:
        if product in in_scope:
            kept.append(product)
            continue
        key = _compact_name(product)
        mentions = [s for s in sentences if key and key in _compact_name(s)]
        if mentions and any(re.search(EXCLUDED_PRODUCT_CONTEXT, s, re.I) for s in mentions):
            context = "EXCLUDED_FROM_AGREEMENT"
        elif mentions and all(re.search(GOVERNING_PRODUCT_CONTEXT, s, re.I) for s in mentions[:1]):
            context = "GOVERNING_AGREEMENT_REFERENCE"
        else:
            kept.append(product)
            continue
        outside.append({"product": product, "context": context, "snippet": mentions[0][:400]})
    return kept, outside, method


DOCUMENT_TYPES = (
    # (display value, pattern on whitespace-normalized title area, pattern on compact title area)
    ("Amendment", r"\bAmendment\s*(?:#|No\.?|Number)?\s*\d*\s+to\b", r"AMENDMENT(?:#|NO\.?)?\d*TO"),
    ("Contact List", r"\bContact\s+List\b", r"CONTACTLIST"),
    ("Medicinal Products and Territories List", r"\bMedicinal\s+Products?\s+and\s+Territor(?:y|ies)\s+List\b",
     r"MEDICINALPRODUCTSANDTERRITOR"),
    ("Safety Data Exchange Agreement", r"\bSafety\s+Data\s+Exchange\s+(?:\(SDE\)\s+)?Agreement\b",
     r"SAFETYDATAEXCHANGE(?:\(SDE\))?AGREEMENT"),
    ("Pharmacovigilance Agreement", r"\bPharmacovigilance\s+Agreement\b", r"PHARMACOVIGILANCEAGREEMENT"),
    ("Clinical Trial Safety Reporting Procedure", r"\b(?:Clinical\s+Trial\s+)?Safety\s+Reporting\s+Procedure\b",
     r"SAFETYREPORTINGPROCEDURE"),
    ("Implementation Notification", r"\bImplementation\s+Notification\b", r"IMPLEMENTATIONNOTIFICATION"),
    ("Termination Letter", r"\bTermination\s+(?:Letter|Notification)\b", r"TERMINATION(?:LETTER|NOTIFICATION)"),
    ("Distribution Agreement", r"\bDistribution\s+Agreement\b", r"^.{0,80}DISTRIBUTIONAGREEMENT"),
    ("License Agreement", r"\bLicen[cs]e\s+Agreement\b", r"^.{0,80}LICEN[CS]EAGREEMENT"),
    ("Supply Agreement", r"\bSupply\s+Agreement\b", r"^.{0,80}SUPPLYAGREEMENT"),
)
FAMILY_DOCUMENT_TYPES = {
    "SDEA_AGREEMENT": "Safety Data Exchange Agreement", "PVA_AGREEMENT": "Pharmacovigilance Agreement",
    "CTSRP_AGREEMENT": "Clinical Trial Safety Reporting Procedure", "AMENDMENT": "Amendment",
    "SDEA_CONTACT_LIST": "Contact List", "PVA_CONTACT_LIST": "Contact List", "CTSRP_CONTACT_LIST": "Contact List",
    "MPTL": "Medicinal Products and Territories List", "PVA_NOTIFICATION": "Implementation Notification",
}


def extract_type_of_document(text, family=None):
    """Document type stated by the document's own title area.

    Returns {"value", "source_text", "method", "status"}. The inventory
    DocumentType and the classifier family are kept separately.
    """
    import re
    title_area = re.sub(r"\s+", " ", text[:1500])
    compact = re.sub(r"\s+", "", text[:1500]).upper()
    email = re.search(r"\bFrom:\s.{0,200}?\b(?:Sent|Date):\s.{0,250}?\bSubject:\s*(.{0,120})", title_area, re.I)
    if email:
        return {"value": "Correspondence (Email)", "source_text": email.group(0)[:300],
                "method": "email_header", "status": "EXTRACTED"}
    best = None
    for value, pattern, compact_pattern in DOCUMENT_TYPES:
        match = re.search(pattern, title_area, re.IGNORECASE)
        position = match.start() if match else None
        if match is None:
            compact_match = re.search(compact_pattern, compact)
            if not compact_match:
                continue
            position = compact_match.start() + 10_000  # compact hits rank after spaced hits
        if value == "Amendment" or best is None or position < best[1]:
            snippet = title_area[max(0, (match.start() if match else 0) - 60):(match.end() if match else 0) + 140]
            best = (value, position, snippet.strip() if match else compact[:200], "document_title")
            if value == "Amendment":
                break
    if best:
        value = best[0]
        # Summary documents repeat the agreement title, then PARTIES and SUMMARY sections.
        if value.endswith("Agreement") and re.search(r"\bPARTIES\b.{0,500}?\bSUMMARY\b", title_area):
            value += " Summary"
        return {"value": value, "source_text": best[2], "method": best[3], "status": "EXTRACTED"}
    if family in FAMILY_DOCUMENT_TYPES:
        return {"value": FAMILY_DOCUMENT_TYPES[family], "source_text": None,
                "method": "classifier_family_only", "status": "REVIEW_REQUIRED"}
    return {"value": None, "source_text": None, "method": None, "status": "NOT_FOUND"}

if __name__ == "__main__":

    document = (
        "documents/sample_agreement15.pdf"
    )

    metadata = (
        extract_metadata(
            document
        )
    )

    print(
        json.dumps(
            metadata,
            indent=4
        )
    )