import os
import json

from src.extraction.metadata_extractor import (
    extract_metadata
)

from src.utils.pdf_parser import (
    read_pdf
)


DOCUMENT_FOLDER = "documents"

FIELDS = [

    "agreement_title",

    "effective_date",

    "organization",

    "products",

    "territory",

    "protocol"
]


# =====================================================
# Typed PDF Check
# =====================================================

def is_typed_pdf(file_path):

    try:

        text = read_pdf(
            file_path
        )

        return len(text) >= 1000

    except Exception:

        return False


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
# Build Report
# =====================================================

def build_gap_report():

    report = []

    files = get_typed_pdfs()

    print(
        f"\nTyped PDFs: {len(files)}"
    )

    for file_path in files:

        try:

            metadata = extract_metadata(
                file_path
            )

            missing = []

            for field in FIELDS:

                value = metadata.get(
                    field
                )

                if (
                    value is None
                    or value == []
                    or value == ""
                ):

                    missing.append(
                        field
                    )

            report.append({

                "file":
                    os.path.basename(
                        file_path
                    ),

                "document_type":
                    metadata.get(
                        "document_type"
                    ),

                "missing_fields":
                    missing,

                "metadata":
                    metadata
            })

        except Exception as e:

            report.append({

                "file":
                    os.path.basename(
                        file_path
                    ),

                "error":
                    str(e)
            })

    return report


# =====================================================
# Summary
# =====================================================

def print_summary(report):

    print("\n")
    print("=" * 80)
    print("METADATA GAP REPORT")
    print("=" * 80)

    field_gaps = {}

    for field in FIELDS:

        field_gaps[field] = []

    for item in report:

        if "missing_fields" not in item:
            continue

        for field in item[
            "missing_fields"
        ]:

            field_gaps[field].append(
                item["file"]
            )

    for field in FIELDS:

        files = field_gaps[
            field
        ]

        print(
            f"\n{field}"
        )

        print(
            f"Missing in "
            f"{len(files)} document(s)"
        )

        for file in files[:10]:

            print(
                f"  - {file}"
            )


# =====================================================
# Save
# =====================================================

def save_report(report):

    os.makedirs(
        "output",
        exist_ok=True
    )

    output_file = (
        "output/"
        "metadata_gap_report.json"
    )

    with open(

        output_file,

        "w",

        encoding="utf-8"

    ) as f:

        json.dump(

            report,

            f,

            indent=2,

            ensure_ascii=False
        )

    print(
        f"\nSaved: "
        f"{output_file}"
    )


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    report = (
        build_gap_report()
    )

    print_summary(
        report
    )

    save_report(
        report
    )
