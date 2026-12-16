import os
import re

from src.extraction.metadata_extractor import (
    extract_metadata,
    get_document_text
)


DOCUMENT_FOLDER = "documents"

TARGET_FIELDS = [

    "protocol",

    "territory",

    "effective_date"
]


# =====================================================
# Get Files
# =====================================================

def get_typed_pdfs():

    files = []

    for file in os.listdir(
        DOCUMENT_FOLDER
    ):

        if not file.lower().endswith(
            ".pdf"
        ):
            continue

        files.append(

            os.path.join(
                DOCUMENT_FOLDER,
                file
            )
        )

    return sorted(files)


# =====================================================
# Find Candidate Protocols
# =====================================================

def find_protocol_candidates(text):

    patterns = [

        r"\b[0-9]{3}-[0-9]{4}\b",

        r"\bGS-[A-Z0-9-]+\b",

        r"\b[A-Z]{2,5}-[A-Z]{2,5}-[0-9-]+\b",

        r"\b[A-Z]{2,5}-[0-9]{3,6}\b"
    ]

    candidates = set()

    for pattern in patterns:

        matches = re.findall(
            pattern,
            text,
            re.IGNORECASE
        )

        for match in matches:

            candidates.add(
                match
            )

    return sorted(
        candidates
    )


# =====================================================
# Find Candidate Dates
# =====================================================

def find_date_candidates(text):

    patterns = [

        r"\d{1,2}\s+[A-Za-z]+\s+\d{4}",

        r"\d{1,2}(?:st|nd|rd|th)[A-Za-z]+\d{4}",

        r"\d{1,2}/\d{1,2}/\d{4}"
    ]

    candidates = set()

    for pattern in patterns:

        matches = re.findall(
            pattern,
            text,
            re.IGNORECASE
        )

        for match in matches:

            candidates.add(
                match
            )

    return sorted(
        candidates
    )


# =====================================================
# Territory Candidates
# =====================================================

KNOWN_TERRITORIES = [

    "THAILAND",
    "AUSTRALIA",
    "CANADA",
    "JAPAN",
    "CHINA",
    "HONG KONG",
    "SINGAPORE",
    "MALAYSIA",
    "TAIWAN",
    "KOREA",
    "INDIA",
    "EU",
    "UNITED STATES",
    "US"
]


def find_territory_candidates(text):

    text = text.upper()

    matches = []

    for territory in KNOWN_TERRITORIES:

        if territory in text:

            matches.append(
                territory
            )

    return sorted(
        set(matches)
    )


# =====================================================
# Analyze One File
# =====================================================

def analyze_document(file_path):

    metadata = extract_metadata(
        file_path
    )

    text = get_document_text(
        file_path
    )

    missing_fields = []

    for field in TARGET_FIELDS:

        value = metadata.get(
            field
        )

        if (
            value is None
            or value == []
            or value == ""
        ):

            missing_fields.append(
                field
            )

    if not missing_fields:

        return

    print("\n")
    print("=" * 100)

    print(
        os.path.basename(
            file_path
        )
    )

    print(
        "=" * 100
    )

    print(
        "\nMissing:"
    )

    print(
        ", ".join(
            missing_fields
        )
    )

    if "protocol" in missing_fields:

        print(
            "\nProtocol Candidates:"
        )

        for item in find_protocol_candidates(
                text):

            print(
                f"  - {item}"
            )

    if "effective_date" in missing_fields:

        print(
            "\nDate Candidates:"
        )

        for item in find_date_candidates(
                text):

            print(
                f"  - {item}"
            )

    if "territory" in missing_fields:

        print(
            "\nTerritory Candidates:"
        )

        for item in find_territory_candidates(
                text):

            print(
                f"  - {item}"
            )

    print(
        "\nFirst 1000 Characters"
    )

    print("-" * 100)

    print(text[:1000])


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    files = get_typed_pdfs()

    print(
        f"\nTyped PDFs: {len(files)}"
    )

    for file_path in files:

        try:

            analyze_document(
                file_path
            )

        except Exception as e:

            print(
                f"\nFAILED: "
                f"{os.path.basename(file_path)}"
            )

            print(e)