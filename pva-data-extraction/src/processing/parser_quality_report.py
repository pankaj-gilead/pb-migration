import os
import json

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx


DOCUMENT_FOLDER = "documents"


# =====================================================
# Read Document
# =====================================================

def get_document_text(file_path):

    extension = os.path.splitext(
        file_path
    )[1].lower()

    try:

        if extension == ".pdf":

            return read_pdf(
                file_path
            )

        elif extension in [
            ".docx",
            ".doc"
        ]:

            data = read_docx(
                file_path
            )

            return " ".join(

                data.get(
                    "paragraphs",
                    []
                )

            )

    except Exception as e:

        print(
            f"\nERROR READING "
            f"{os.path.basename(file_path)}"
        )

        print(str(e))

        return ""

    return ""


# =====================================================
# Text Quality Score
# =====================================================

def calculate_quality(text):

    if not text:

        return {
            "quality": "NO_TEXT",
            "score": 0
        }

    length = len(text)

    if length < 100:

        return {
            "quality": "VERY_POOR",
            "score": 1
        }

    elif length < 500:

        return {
            "quality": "POOR",
            "score": 2
        }

    elif length < 2000:

        return {
            "quality": "FAIR",
            "score": 3
        }

    elif length < 5000:

        return {
            "quality": "GOOD",
            "score": 4
        }

    else:

        return {
            "quality": "EXCELLENT",
            "score": 5
        }


# =====================================================
# Evaluate File
# =====================================================

def evaluate_file(file_path):

    text = get_document_text(
        file_path
    )

    quality = calculate_quality(
        text
    )

    return {

        "file":
            os.path.basename(
                file_path
            ),

        "text_length":
            len(text),

        "word_count":
            len(text.split()),

        "quality":
            quality["quality"],

        "quality_score":
            quality["score"],

        "sample_text":
            text[:500]
    }


# =====================================================
# Get Files
# =====================================================

def get_documents():

    files = []

    if not os.path.exists(
            DOCUMENT_FOLDER):

        print(
            f"\nFolder not found: "
            f"{DOCUMENT_FOLDER}"
        )

        return []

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
# Build Report
# =====================================================

def build_report():

    files = get_documents()

    print(
        f"\nFiles Found: "
        f"{len(files)}"
    )

    results = []

    for file_path in files:

        try:

            print(
                f"\nProcessing: "
                f"{os.path.basename(file_path)}"
            )

            result = evaluate_file(
                file_path
            )

            print(
                f"Length: "
                f"{result['text_length']}"
            )

            print(
                f"Quality: "
                f"{result['quality']}"
            )

            results.append(
                result
            )

        except Exception as e:

            print(
                f"\nFAILED: "
                f"{os.path.basename(file_path)}"
            )

            print(str(e))

    return results


# =====================================================
# Print Summary
# =====================================================

def print_summary(results):

    print("\n")
    print("=" * 80)
    print("PARSER QUALITY REPORT")
    print("=" * 80)

    total = len(results)

    quality_counts = {}

    for result in results:

        quality = result[
            "quality"
        ]

        quality_counts[
            quality
        ] = (

            quality_counts.get(
                quality,
                0
            )
            + 1
        )

    print(
        f"\nDocuments: {total}"
    )

    print(
        "\nQuality Distribution:"
    )

    for quality in [

        "EXCELLENT",
        "GOOD",
        "FAIR",
        "POOR",
        "VERY_POOR",
        "NO_TEXT"

    ]:

        count = quality_counts.get(
            quality,
            0
        )

        print(
            f"  {quality}: {count}"
        )

    print(
        "\nLowest Quality Files:"
    )

    lowest = sorted(

        results,

        key=lambda x:
        x["quality_score"]

    )[:10]

    for item in lowest:

        print(
            f"\n{item['file']}"
        )

        print(
            f"   Quality : "
            f"{item['quality']}"
        )

        print(
            f"   Length  : "
            f"{item['text_length']}"
        )


# =====================================================
# Save Report
# =====================================================

def save_report(results):

    os.makedirs(
        "output",
        exist_ok=True
    )

    report_file = (
        "output/"
        "parser_quality_report.json"
    )

    with open(

        report_file,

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
        f"\nSaved: "
        f"{report_file}"
    )


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    print(
        "STARTING PARSER QUALITY REPORT"
    )

    results = build_report()

    print(
        f"\nResults Generated: "
        f"{len(results)}"
    )

    print_summary(
        results
    )

    save_report(
        results
    )

    print(
        "\nCOMPLETE"
    )
