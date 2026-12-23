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

def get_document_text(document_path):

    import os

    extension = os.path.splitext(
        document_path
    )[1].lower()

    # ==========================================
    # PDF - Keep existing behavior unchanged
    # ==========================================

    if extension == ".pdf":

        return read_pdf(document_path)

    # ==========================================
    # DOCX - Extract paragraphs and tables
    # ==========================================

    elif extension == ".docx":

        from docx import Document

        doc = Document(document_path)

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


def extract_version(text):

    patterns = [

        r"Version Number[:\s]+([0-9.]+)",

        r"VersionNumber[:\s]+([0-9.]+)",

        r"Version[:\s]+([0-9.]+)"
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

    # Only apply these rules to CTSRP documents.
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
        # CTSRP: explicit medicinal product list
        r"for\s+(Ranolazine\s+and\s+Metformin)"
        r"\s*\(\"Medicinal\s+Product",

        r"for\s+(GS-7977,\s*Peginterferon\s+Alfa\s+2a"
        r"\s+and\s+Ribavirin)"
        r"\s*\(\"Medicinal\s+Product",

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

def extract_territory(text):
    import re

    COUNTRIES = [
        "United States",
        "United Kingdom",
        "Canada",
        "Thailand",
        "India",
        "China",
        "Hong Kong",
        "Japan",
        "Australia",
        "New Zealand",
        "Singapore",
        "Malaysia",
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
        "France",
        "Belgium",
        "Hungary",
        "South Africa",
    ]

    normalized = re.sub(r"\s+", " ", text).strip()

    country_pattern = re.compile(
        r"(?<![A-Za-z])(?:"
        + "|".join(
            re.escape(country)
            for country in sorted(
                COUNTRIES,
                key=len,
                reverse=True
            )
        )
        + r")(?![A-Za-z])",
        re.IGNORECASE
    )

    # Look for explicit territorial information.
    context_patterns = [
        r"\bALLOCATED\s+COUNTRIES\b",
        r"\bALLOCATED\s+TERRITOR(?:Y|IES)\b",
        r"\bTERRITOR(?:Y|IES)\s*:",
        r"\bDISTRIBUTION\s+TERRITOR(?:Y|IES)\b",
        r"\bCOUNTRIES\s+OF\s+DISTRIBUTION\b",
        r"\bPRODUCT\s*/\s*TERRITORY\s+SUMMARY\b",
    ]

    found = {}

    for pattern in context_patterns:
        for match in re.finditer(
            pattern,
            normalized,
            re.IGNORECASE
        ):

            # Candidate section following a territory heading.
            section = normalized[
                match.end():match.end() + 1500
            ]

            # Avoid treating unrelated later sections as
            # part of the territory list.
            section = re.split(
                r"\b(?:SIGNATURES|CONTACT DETAILS|"
                r"SAFETY CONTACTS|REFERENCES)\b",
                section,
                maxsplit=1,
                flags=re.IGNORECASE
            )[0]

            for country_match in country_pattern.finditer(section):
                matched = country_match.group()

                for country in COUNTRIES:
                    if matched.casefold() == country.casefold():
                        found[country.casefold()] = country
                        break

    return sorted(
        found.values(),
        key=str.casefold
    )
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

    # Prioritize complete agreement titles.
    agreement_types = [
        "Amended and Restated Agreement",
        "Clinical Collaboration Agreement",
        "Distribution and Supply Agreement",
        "License and Supply Agreement",
        "Master Services Agreement",
        "Product Agreement",
        "Distribution Agreement",
        "License Agreement",
        "Licensing Agreement",
        "Collaboration Agreement",
        "Supply Agreement",
        "Commercial Agreement",
        "Development Agreement",
    ]

    # Correct the specific OCR issue observed in Fujisawa.
    normalized_text = re.sub(
        r"(Amended\s+and\s+Restated\s+Agreement)"
        r"(.{0,100}?)"
        r"dated\s+June\s+IO,\s*2004",
        r"\1\2dated June 10, 2004",
        text,
        flags=re.IGNORECASE | re.DOTALL
    )

    day_first = (
        r"\d{1,2}(?:st|nd|rd|th)?\s+"
        r"[A-Za-z]+\s*,?\s*\d{4}"
    )

    month_first = (
        r"[A-Za-z]+\s+\d{1,2},?\s+\d{4}"
    )

    date_pattern = rf"(?:{day_first}|{month_first})"

    for agreement in agreement_types:
        escaped = re.escape(agreement)

        patterns = [
            # Agreement dated 7 August 1996
            rf"\b({escaped})\s+dated\s+({date_pattern})",

            # Agreement between parties dated ...
            rf"\b({escaped})"
            rf".{{0,160}}?\bdated\s+({date_pattern})",

            # Agreement as of January 7, 2011
            rf"\b({escaped})"
            rf".{{0,100}}?\bas\s+of\s+({date_pattern})",

            # Agreement without explicit date
            rf"\b({escaped})\b",
        ]

        for pattern in patterns:
            match = re.search(
                pattern,
                normalized_text,
                re.IGNORECASE | re.DOTALL
            )

            if match:
                if match.lastindex and match.lastindex >= 2:
                    return (
                        f"{agreement} dated "
                        f"{match.group(2).strip()}"
                    )

                return agreement

    return None

# ============================================================
# NATURE OF RELATIONSHIP EXTRACTION
# ============================================================

def extract_nature_of_relationship(text):
    import re
    # Prioritize explicit licensing language in the
    # introductory clauses of SDEA agreements.

    introduction = text[:3500]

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
                r"\bmaster services agreement\b",
                r"\bservices agreement\b",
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

def extract_appendix_territories(text):
    import re

    heading = re.search(
        r"RESPONSIBILITIES\s+OF\s+EACH\s+PARTY"
        r".{0,150}?"
        r"APPENDIX\s+ONE\s*:",
        text,
        re.IGNORECASE | re.DOTALL
    )

    if not heading:
        return {
            "territories": [],
            "status": "NOT_FOUND",
            "source": None
        }

    section = text[heading.end():]

    # Stop before the next appendix.
    section = re.split(
        r"\bAPPENDIX\s+TWO\b",
        section,
        maxsplit=1,
        flags=re.IGNORECASE
    )[0]

    # Restrict the search to the territory table.
    # This avoids collecting countries from later contact details.
    section = section[:1200]

    ocr_corrections = {
        "German": "Germany",
        "Ital": "Italy",
        "Portu al": "Portugal",
        "Norwa": "Norway",
        "USA": "United States",
    }

    for incorrect, correct in ocr_corrections.items():
        section = re.sub(
            rf"\b{re.escape(incorrect)}\b",
            correct,
            section,
            flags=re.IGNORECASE
        )

    countries = [
        "France",
        "Austria",
        "Denmark",
        "Germany",
        "Greece",
        "Ireland",
        "Italy",
        "Netherlands",
        "Portugal",
        "Sweden",
        "Finland",
        "Norway",
        "United States",
        "Brazil",
    ]

    found = []

    for country in countries:
        if re.search(
            rf"\b{re.escape(country)}\b",
            section,
            re.IGNORECASE
        ):
            found.append(country)

    return {
        "territories": found,
        "status": "REVIEW_REQUIRED" if found else "NOT_FOUND",
        "source": "Appendix One"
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

def extract_metadata(document_path, text=None):
    import re
    

    if text is None:
        text = get_document_text(document_path)
    print("\nFIRST 3000 CHARACTERS\n")
    print(text[:3000])

    classification = (
        classify_document(document_path, text=text)
    )

    metadata = {

        "document_type":
            classification["family"],

        "agreement_title":
            extract_agreement_title(text),

        "effective_date":
            extract_effective_date(text),

        "version":
            extract_version(text),

        "organization":
            clean_organization_names(
                extract_organization(text)
            ),

        "products": (
            extract_product(text)
            or extract_bms_compounds(text)
            or extract_contextual_products(text)
        ),

        "protocol":
            extract_protocol(text) or extract_bms_protocol(text),

        "territory":
            extract_territory(text),
        "main_business_agreement":
            extract_main_business_agreement(text),

        "nature_of_relationship":
            extract_nature_of_relationship(text),
    }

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

    metadata["nature_of_relationship"] = (
        extract_nature_of_relationship(text)
    )

    appendix_result = extract_appendix_territories(text)

    metadata["territory_candidates"] = appendix_result["territories"]
    metadata["territory_review_status"] = appendix_result["status"]
    metadata["territory_source"] = appendix_result["source"]

    if appendix_result["status"] == "REVIEW_REQUIRED":
        metadata["territory"] = []

    effective_date = metadata.get("effective_date")

    if effective_date:
        metadata["effective_date_status"] = "EXTRACTED"

    elif re.search(
        r"effective\s+(?:upon|as\s+of)\s+"
        r"(?:the\s+)?(?:last\s+)?"
        r"(?:date\s+of\s+signature|"
        r"signature|date\s+signed)",
        text,
        re.IGNORECASE
    ):
        metadata["effective_date_status"] = "REVIEW_REQUIRED"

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

    else:
        metadata["product_review_status"] = (
            "EXTRACTED" if metadata.get("products")
            else "NOT_FOUND"
        )

        metadata["product_source"] = None
        metadata["additional_product_identifiers"] = []

    print(metadata["products"])
    print(metadata["product_review_status"])
    print(metadata["product_source"])
    print(metadata["additional_product_identifiers"])

    return metadata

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