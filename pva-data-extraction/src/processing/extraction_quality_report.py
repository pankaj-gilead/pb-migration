import json
import os
from collections import Counter

from src.extraction.metadata_extractor import (
    extract_metadata
)


DOCUMENT_FOLDER = "documents"


# =====================================================
# Get Files
# =====================================================

def get_documents():

    files = []

    for file in os.listdir(
        DOCUMENT_FOLDER
    ):

        if file.lower().endswith(
            (
                ".pdf",
                ".docx",
                ".doc"
            )
        ):

            files.append(

                os.path.join(
                    DOCUMENT_FOLDER,
                    file
                )
            )

    return sorted(files)


# =====================================================
# Evaluate Metadata
# =====================================================

def evaluate_file(file_path):

    try:

        metadata = extract_metadata(
            file_path
        )

        score = 0

        checks = {

            "document_type":
                bool(
                    metadata.get(
                        "document_type"
                    )
                ),

            "agreement_title":
                bool(
                    metadata.get(
                        "agreement_title"
                    )
                ),

            "effective_date":
                bool(
                    metadata.get(
                        "effective_date"
                    )
                ),

            "organization":
                bool(
                    metadata.get(
                        "organization"
                    )
                ),

            "products":
                bool(
                    metadata.get(
                        "products"
                    )
                ),

            "territory":
                bool(
                    metadata.get(
                        "territory"
                    )
                ),

            "protocol":
                bool(
                    metadata.get(
                        "protocol"
                    )
                )
        }

        score = sum(
            checks.values()
        )

        return {

            "file":
                os.path.basename(
                    file_path
                ),

            "success":
                True,

            "score":
                score,

            "checks":
                checks,

            "metadata":
                metadata
        }

    except Exception as e:

        return {

            "file":
                os.path.basename(
                    file_path
                ),

            "success":
                False,

            "error":
                str(e)
        }


# =====================================================
# Build Report
# =====================================================

def build_quality_report():

    files = get_documents()

    print(
        f"\nFound {len(files)} documents"
    )

    results = []

    for file_path in files:

        print(
            f"Processing: "
            f"{os.path.basename(file_path)}"
        )

        result = evaluate_file(
            file_path
        )

        results.append(
            result
        )

    return results


# =====================================================
# Summary
# =====================================================

def summarize(results):

    total = len(results)

    successful = [
        r
        for r in results
        if r["success"]
    ]

    failed = [
        r
        for r in results
        if not r["success"]
    ]

    counters = Counter()

    family_counter = Counter()

    for result in successful:

        metadata = result[
            "metadata"
        ]

        if metadata.get(
            "document_type"
        ):

            family_counter[
                metadata[
                    "document_type"
                ]
            ] += 1

        for field in [

            "agreement_title",

            "effective_date",

            "organization",

            "products",

            "territory",

            "protocol"
        ]:

            if metadata.get(
                field
            ):

                counters[
                    field
                ] += 1

    print("\n")

    print("=" * 80)
    print("EXTRACTION QUALITY REPORT")
    print("=" * 80)

    print(
        f"\nDocuments Processed: "
        f"{total}"
    )

    print(
        f"Successful: "
        f"{len(successful)}"
    )

    print(
        f"Failed: "
        f"{len(failed)}"
    )

    print("\nDOCUMENT TYPES")

    for family, count in sorted(

        family_counter.items(),

        key=lambda x: x[1],

        reverse=True
    ):

        print(
            f"  {family}: {count}"
        )

    print(
        "\nFIELD COMPLETENESS"
    )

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
            f"  {field}: "
            f"{found}/{total} "
            f"({pct}%)"
        )

    if failed:

        print(
            "\nFAILED FILES"
        )

        for result in failed:

            print(
                f"  {result['file']}"
            )

            print(
                f"     {result['error']}"
            )


# =====================================================
# Save JSON Report
# =====================================================

def save_report(results):

    output_file = (

        "output/"
        "quality_report.json"
    )

    os.makedirs(
        "output",
        exist_ok=True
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
        f"\nSaved Report: "
        f"{output_file}"
    )


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    results = (
        build_quality_report()
    )

    summarize(
        results
    )

    save_report(
        results
    )
