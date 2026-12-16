import json
from collections import defaultdict

INPUT_FILE = "repository/template_repository.json"
OUTPUT_FILE = "repository/family_repository.json"

def filter_headings(headings):

    filtered = []

    ignore_terms = [
        "date",
        "name",
        "page",
        "version",
        "table",
        "appendix"
    ]

    for heading in headings:

        heading = heading.strip()

        if len(heading) < 10:
            continue

        if any(
            word in heading.lower()
            for word in ignore_terms
        ):
            continue

        filtered.append(heading)

    return filtered



with open(INPUT_FILE, "r", encoding="utf-8") as f:
    templates = json.load(f)

family_data = defaultdict(
    lambda: {
        "headings": [],
        "placeholders": [],
        "keywords": []
    }
)

for template in templates:

    family = template["template_type"]

    family_data[family]["headings"].extend(
        template.get("headings", [])
    )

    family_data[family]["placeholders"].extend(
        template.get("placeholders", [])
    )

    family_data[family]["keywords"].extend(
        template.get("keywords", [])
    )

family_repository = []

for family, data in family_data.items():

    unique_headings = filter_headings(
        list(set(data["headings"]))
    )  

    unique_placeholders = sorted(
        list(set(data["placeholders"]))
    )

    unique_keywords = sorted(
        list(set(data["keywords"]))
    )

    fingerprint = (
        (" ".join(unique_headings) + " ") * 10 +
        (" ".join(unique_placeholders) + " ") * 8
    )

    family_repository.append(
        {
            "family": family,
            "headings": unique_headings,
            "placeholders": unique_placeholders,
            "keywords": unique_keywords,
            "fingerprint": fingerprint
        }
    )

with open(
    OUTPUT_FILE,
    "w",
    encoding="utf-8"
) as f:

    json.dump(
        family_repository,
        f,
        indent=4,
        ensure_ascii=False
    )

print(
    f"Created "
    f"{len(family_repository)} "
    f"family fingerprints"
)
