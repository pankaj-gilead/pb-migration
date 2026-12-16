import json
import os
from collections import Counter

from src.extraction.metadata_extractor import (
    extract_metadata
)

from src.utils.pdf_parser import (
    read_pdf
)

DOCUMENT_FOLDER = "documents"


# =====================================================
# Get Text
# =====================================================

def get_text_length(file_path):

    try:

        text = read_pdf(
            file_path
        )

        return len(text)

    except Exception:

        return 0


# =====================================================
# Typed PDF Check
# =====================================================

def is_typed_pdf(file_path):

    length = get_text_length(
        file_path
    )

    return length >= 1000


# =====================================================
# Get Files
# =====================================================

def get_typed_documents():

    files = []

    for file in os.listdir(
        DOCUMENT_FOLDER
    ):

        if not file.lower().endswith(
            ".pdf"
        ):
            continue

        full_path = os.path.join(
            DOCUMENT_FOLDER,
            file
        )

        if is_typed_pdf(
            full_path
        ):

            files.append(
                full_path
            )

    return sorted(files)


# =====================================================
# Main
# =====================================================

def build_report():

    files = get_typed_documents()

    print(
        f"\nTyped PDFs: {len(files)}"
    )

    metadata_results = []

    counters = Counter()

    for file_path in files:

        try:

            metadata = extract_metadata(
                file_path
            )

            metadata_results.append(
                metadata
            )

            for field in [

                "agreement_title",

                "effective_date",

                "organization",

                "products",

                "territory",

                "protocol"
            ]:

                if metadata.get(field):

                    counters[field] += 1

        except Exception as e:

            print(
                f"FAILED: "
                f"{os.path.basename(file_path)}"
            )

            print(e)

    total = len(files)

    print("\n")
    print("=" * 80)
    print(
        "TYPED PDF METADATA REPORT"
    )
    print("=" * 80)

    for field in [

        "agreement_title",

        "effective_date",

        "organization",

        "products",

        "territory",

        "protocol"
    ]:

        found = counters.get(
            field,
            0
        )

        pct = round(

            found
            /
            max(total, 1)
            * 100,

            1
        )

        print(
            f"{field}: "
            f"{found}/{total} "
            f"({pct}%)"
        )

    os.makedirs(
        "output",
        exist_ok=True
    )

    with open(

        "output/typed_pdf_metadata_report.json",

        "w",

        encoding="utf-8"

    ) as f:

        json.dump(

            metadata_results,

            f,

            indent=2,

            ensure_ascii=False
        )

    print(
        "\nSaved: "
        "output/typed_pdf_metadata_report.json"
    )


if __name__ == "__main__":

    build_report()
