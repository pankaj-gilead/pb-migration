import json
import re
from collections import Counter

REPOSITORY_FILE = "repository/template_repository.json"

OUTPUT_FILE = "repository/template_signatures.json"


# =====================================================
# Load Repository
# =====================================================

def load_repository():

    with open(
        REPOSITORY_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        return json.load(f)


# =====================================================
# Normalize
# =====================================================

def normalize(text):

    text = text.upper()

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text.strip()


# =====================================================
# Build phrase frequency
# =====================================================

def build_frequency_index(repository):

    frequency = Counter()

    for template in repository:

        phrases = set()

        for heading in template.get(
            "headings",
            []
        ):

            heading = normalize(
                heading
            )

            if len(heading) >= 15:

                phrases.add(
                    heading
                )

        for keyword in template.get(
            "keywords",
            []
        ):

            keyword = normalize(
                keyword
            )

            if len(keyword) >= 15:

                phrases.add(
                    keyword
                )

        frequency.update(
            phrases
        )

    return frequency


# =====================================================
# Extract unique phrases
# =====================================================

def extract_signature_terms(
        template,
        frequency
):

    signature_terms = []

    headings = template.get(
        "headings",
        []
    )

    keywords = template.get(
        "keywords",
        []
    )

    candidates = []

    candidates.extend(
        headings
    )

    candidates.extend(
        keywords
    )

    for item in candidates:

        item = normalize(
            item
        )

        if len(item) < 15:
            continue

        if "<<" in item:
            continue

        if ">>" in item:
            continue

        if frequency[item] == 1:

            signature_terms.append(
                item
            )

    return sorted(
        set(signature_terms)
    )


# =====================================================
# Signature Sections
# =====================================================

def extract_signature_sections(
        template,
        frequency
):

    sections = []

    for heading in template.get(
        "headings",
        []
    ):

        heading = normalize(
            heading
        )

        if len(heading) < 15:
            continue

        if frequency[
            heading
        ] <= 2:

            sections.append(
                heading
            )

    return sorted(
        set(sections)
    )


# =====================================================
# Mandatory Sections
# =====================================================

def extract_mandatory_sections(
        template
):

    sections = []

    for heading in template.get(
        "headings",
        []
    ):

        heading = normalize(
            heading
        )

        if len(
            heading
        ) >= 20:

            sections.append(
                heading
            )

    return sections[:10]


# =====================================================
# Build Signatures
# =====================================================

def build_signatures():

    repository = (
        load_repository()
    )

    frequency = (
        build_frequency_index(
            repository
        )
    )

    signatures = []

    for template in repository:

        signature = {

            "template_name":

                template[
                    "template_name"
                ],

            "template_type":

                template[
                    "template_type"
                ],

            "signature_sections":

                extract_signature_sections(
                    template,
                    frequency
                ),

            "mandatory_sections":

                extract_mandatory_sections(
                    template
                ),

            "signature_terms":

                extract_signature_terms(
                    template,
                    frequency
                ),

            "negative_terms":

                [],

            "table_count":

                template.get(
                    "table_count",
                    0
                ),

            "paragraph_count":

                template.get(
                    "paragraph_count",
                    0
                )
        }

        signatures.append(
            signature
        )

    return signatures


# =====================================================
# Save
# =====================================================

def save_signatures(
        signatures
):

    with open(
        OUTPUT_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            signatures,
            f,
            indent=2,
            ensure_ascii=False
        )


# =====================================================
# Report
# =====================================================

def print_report(
        signatures
):

    print(
        "\nTEMPLATE SIGNATURE REPORT"
    )

    print("=" * 80)

    for signature in signatures:

        print(
            f"\nTemplate: "
            f"{signature['template_name']}"
        )

        print(
            f"Type: "
            f"{signature['template_type']}"
        )

        print(
            f"Signature Terms: "
            f"{len(signature['signature_terms'])}"
        )

        print(
            f"Signature Sections: "
            f"{len(signature['signature_sections'])}"
        )

        print(
            f"Mandatory Sections: "
            f"{len(signature['mandatory_sections'])}"
        )

        print("\nTop Terms:")

        for term in signature[
            "signature_terms"
        ][:5]:

            print(
                f"  - {term}"
            )


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    signatures = (
        build_signatures()
    )

    save_signatures(
        signatures
    )

    print_report(
        signatures
    )

    print(
        "\nSaved:"
    )

    print(
        OUTPUT_FILE
    )
