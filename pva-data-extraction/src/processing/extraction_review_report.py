import json
import os
import csv

from src.extraction.metadata_extractor import (
    extract_metadata
)

from src.utils.pdf_parser import (
    read_pdf
)

DOCUMENT_FOLDER = "documents"


# =====================================================
# Identify Typed PDFs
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
# Build Review Data
# =====================================================

def build_review_data():

    results = []

    files = get_typed_pdfs()

    print(
        f"\nTyped PDFs: {len(files)}"
    )

    for file_path in files:

        try:

            metadata = extract_metadata(
                file_path
            )

            results.append({

                "file":
                    os.path.basename(
                        file_path
                    ),

                "document_type":
                    metadata.get(
                        "document_type"
                    ),

                "agreement_title":
                    metadata.get(
                        "agreement_title"
                    ),

                "effective_date":
                    metadata.get(
                        "effective_date"
                    ),

                "organization":
                    "; ".join(
                        metadata.get(
                            "organization",
                            []
                        )
                    ),

                "products":
                    "; ".join(
                        metadata.get(
                            "products",
                            []
                        )
                    ),

                "territory":
                    "; ".join(
                        metadata.get(
                            "territory",
                            []
                        )
                    ),

                "protocol":
                    metadata.get(
                        "protocol"
                    )
            })

        except Exception as e:

            results.append({

                "file":
                    os.path.basename(
                        file_path
                    ),

                "error":
                    str(e)
            })

    return results


# =====================================================
# Save CSV
# =====================================================

def save_csv(results):

    os.makedirs(
        "output",
        exist_ok=True
    )

    output_file = (
        "output/extraction_review_report.csv"
    )

    fieldnames = [

        "file",

        "document_type",

        "agreement_title",

        "effective_date",

        "organization",

        "products",

        "territory",

        "protocol"
    ]

    with open(

        output_file,

        "w",

        newline="",

        encoding="utf-8"

    ) as f:

        writer = csv.DictWriter(

            f,

            fieldnames=fieldnames
        )

        writer.writeheader()

        for row in results:

            writer.writerow(
                row
            )

    print(
        f"\nSaved: "
        f"{output_file}"
    )


# =====================================================
# Save JSON
# =====================================================

def save_json(results):

    output_file = (
        "output/extraction_review_report.json"
    )

    with open(

        output_file,

        "w",

        encoding="utf-8"

    ) as f:

        json.dump(

            results,

            f,

            indent=2,

            ensure_ascii=False
        )

    print(
        f"Saved: "
        f"{output_file}"
    )


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    review_data = (
        build_review_data()
    )

    save_csv(
        review_data
    )

    save_json(
        review_data
    )

    print(
        "\nExtraction Review Report Generated"
    )
