import os
import re
import json

from src.utils.docx_parser import read_docx

TEMPLATE_FOLDER = "templates/downloaded_templates"
OUTPUT_FILE = "repository/template_repository.json"


def extract_placeholders(paragraphs):
    placeholders = set()

    pattern = r"<<(.*?)>>"

    for text in paragraphs:
        matches = re.findall(pattern, text)

        for match in matches:
            placeholders.add(match.strip())

    return sorted(list(placeholders))

def determine_template_type(file_name, paragraphs):

    name = file_name.upper()

    # ACRD

    if (
        "ALLOCATED COUNTRY RESPONSIBILITY"
        in name
    ):
        return "ACRD"

    # CTSRP

    if (
        "CONTACT LIST" in name
        and "CTSRP" in name
    ):
        return "CTSRP_CONTACT_LIST"

    if (
        "CHECKLIST" in name
        and "CTSRP" in name
    ):
        return "CTSRP_CHECKLIST"

    if (
        "CTSRP MODEL DOC" in name
    ):
        return "CTSRP_AGREEMENT"

    # PVA

    if (
        "CONTACT LIST" in name
        and "PVA" in name
    ):
        return "PVA_CONTACT_LIST"

    if (
        "NOTIFICATION" in name
        and "PVA" in name
    ):
        return "PVA_NOTIFICATION"

    if (
        "PVA MODEL DOCUMENT" in name
    ):
        return "PVA_AGREEMENT"

    # MPTL

    if "MPTL" in name:
        return "MPTL"

    # WORK ORDER

    if "WORK ORDER" in name:
        return "WORK_ORDER"

    return "UNKNOWN"
    
def extract_keywords(paragraphs):

    keywords = []

    for text in paragraphs[:50]:

        text = text.strip()

        if len(text) > 10:
            keywords.append(text)

    return keywords[:25]


repository = []

for file in os.listdir(TEMPLATE_FOLDER):

    if not file.endswith(".docx"):
        continue

    print(f"Processing {file}")

    file_path = os.path.join(
        TEMPLATE_FOLDER,
        file
    )

    data = read_docx(file_path)
    template_type = determine_template_type(
        file,
        data["paragraphs"]
    )

    print(
        f"{file} -> {template_type}"
    )
    

    placeholders = extract_placeholders(
        data["paragraphs"]
    )

    keywords = extract_keywords(
        data["paragraphs"]
    )

    fingerprint_text = (
        (" ".join(data["headings"]) + " ") * 3 +
        (" ".join(placeholders) + " ") * 2 +
        (" ".join(keywords))
    )

    template_record = {

        "template_name":
        file.replace(".docx", ""),

        "template_type":
            template_type,

        "file_name":
            file,

        "template_type":
            determine_template_type(
                file,
                data["paragraphs"]
            ),

        "paragraph_count":
            len(data["paragraphs"]),

        "table_count":
            len(data["tables"]),

        "headings":
            data["headings"],

        "placeholders":
            placeholders,

        "keywords":
            keywords,

        "fingerprint_text":
            fingerprint_text
    }

    repository.append(
        template_record
    )

with open(
    OUTPUT_FILE,
    "w",
    encoding="utf-8"
) as f:

    json.dump(
        repository,
        f,
        indent=4,
        ensure_ascii=False
    )

print(
    f"\nCreated repository with "
    f"{len(repository)} templates"
)