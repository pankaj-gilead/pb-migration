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

    "TRUVADA",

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

    patterns = [

        r"Effective Date[:\s]+([0-9]{1,2}\s+[A-Za-z]+\s+[0-9]{4})",

        r"Effective Date[:\s]+([0-9]{1,2}(?:st|nd|rd|th)\s+[A-Za-z]+,\s+[0-9]{4})",

        r"Effective Date[:\s]+([0-9]{1,2}(?:st|nd|rd|th)\s+[A-Za-z]+\s+[0-9]{4})",

        r"EffectivedateofAgreement:([0-9]{1,2}(?:st|nd|rd|th)[A-Za-z]+[0-9]{4})",

        r"dated\s+([0-9]{1,2}(?:st|nd|rd|th)\s+[A-Za-z]+,\s+[0-9]{4})"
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

    header = re.sub(r"\s+", " ", text[:5000]).strip()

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

def extract_organization(text):
    explicit_parties = extract_explicit_parties(text)

    if explicit_parties:
        return validate_organizations(explicit_parties)

    ctsrp_parties = extract_ctsrp_organizations(text)

    if ctsrp_parties:
        return ctsrp_parties
    import re

    header = re.sub(r"\s+", " ", text[:5000]).strip()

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
        "South Africa"
    ]

    text = re.sub(r"\s+", " ", text).strip()

    # Match countries in normal text.
    country_pattern = re.compile(
        r"(?<![A-Za-z])(?:"
        + "|".join(
            re.escape(c)
            for c in sorted(COUNTRIES, key=len, reverse=True)
        )
        + r")(?![A-Za-z])",
        re.IGNORECASE
    )

    # Territory-related statements.
    context_patterns = [
        r"\bTERRITORY\s*:\s*(.{0,150})",
        r"\bTERRITORIES\s*:\s*(.{0,200})",
        r"\bALLOCATED TERRITOR(?:Y|IES)\s+OF\s+(.{0,150})",
        r"\bRESPONSIBLE FOR REGULATORY REPORTING IN\s+(.{0,250})",
        r"\bDISTRIBUTED\s+IN\s+(.{0,150})",
        r"\bDISTRIBUTES?\s+.{0,100}?\s+ACROSS\s+(.{0,200})",
        r"\bDISTRIBUTES?\s+.{0,100}?\s+IN\s+(.{0,150})",
        r"\bPRODUCT\s*/\s*TERRITORY SUMMARY\s+(.{0,250})"
    ]

    territories = set()

    # Normal text matching.
    for pattern in context_patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            context = match.group(1)

            for country_match in country_pattern.finditer(context):
                country = country_match.group()

                for known in COUNTRIES:
                    if country.casefold() == known.casefold():
                        territories.add(known)
                        break

    # Handle PDFs where spaces have been lost.
    # Restrict this to explicit distribution-related statements.
    compact_text = re.sub(r"\s+", "", text).upper()

    for country in COUNTRIES:
        compact_country = re.sub(
            r"\s+", "", country
        ).upper()

        compact_patterns = [
            "DISTRIBUTEDIN" + compact_country,
            "DISTRIBUTIONIN" + compact_country,
            "ALLOCATEDTERRITORYOF" + compact_country,
            "REGULATORYREPORTINGIN" + compact_country
        ]

        if any(p in compact_text for p in compact_patterns):
            territories.add(country)

    return sorted(territories)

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

def extract_metadata(document_path):
    

    text = get_document_text(
        document_path
    )
    print("\nFIRST 3000 CHARACTERS\n")
    print(text[:3000])

    classification = (
        classify_document(
            document_path
        )
    )

    return extract_metadata_from_text(
        text,
        classification,
        is_docx=document_path.lower().endswith(".docx")
    )


def extract_metadata_from_text(text, classification, is_docx=False):
    """Extract metadata from already-extracted text without reading a file.

    `text` must be built the same way as get_document_text(); `classification`
    is the result of classify_document() or classify_text().
    """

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
            extract_organization(text),

        "products":
            extract_product(text),

        "protocol":
            extract_protocol(text),

        "territory":
            extract_territory(text)
    }

        # Supplement metadata from DOCX labeled fields.
    # Preserve values already extracted successfully.

    if is_docx:

        docx_metadata = extract_docx_metadata(text)

        for field, value in docx_metadata.items():

            if not metadata.get(field) and value:
                metadata[field] = value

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