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

    extension = os.path.splitext(
        document_path
    )[1].lower()

    if extension == ".pdf":

        return read_pdf(
            document_path
        )

    elif extension == ".docx":

        data = read_docx(
            document_path
        )

        return " ".join(
            data.get(
                "paragraphs",
                []
            )
        )

    raise Exception(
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
def extract_organization(text):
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
        parties_text = re.sub(
            r"(?i)(Inc|Limited|Company|Group)\s+and\s+",
            r"\1|||",
            parties_text
        )

        parties_text = re.sub(
            r"(?i)(Inc|Limited|Company|Group)and(?=[A-Z])",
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

    return organizations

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

    return metadata

if __name__ == "__main__":

    document = (
        "documents/1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf"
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