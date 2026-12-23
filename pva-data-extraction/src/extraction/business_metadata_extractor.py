import json
import re
from pathlib import Path


THERAPEUTIC_AREA_PATTERNS = {
    "Infectious Diseases": [
        r"\bHepatitis\s*C(?:\s*Virus)?\b",
        r"\bHepatitis\s*B(?:\s*Virus)?\b",
        r"\bHIV\b",
        r"\bHCV\b",
        r"\bHBV\b",
    ],
    "Oncology": [
        r"\bChronic\s+Lymphocytic\s+Leukemia\b",
        r"\bLeukemia\b",
        r"\bCancer\b",
        r"\bOncology\b",
    ],
    "Metabolic Disorders": [
        r"\bType\s+2\s+Diabetes\b",
        r"\bDiabetes\s+Mellitus\b",
    ],
}


def extract_therapeutic_area_candidates(text):
    """
    Extract provisional therapeutic-area candidates
    from explicit disease and indication references.
    """

    # Preserve the established introductory scope check.
    scope_text = re.sub(
        r"\s+",
        " ",
        text[:1500]
    )

    explicit_indication_clauses = re.findall(
        r"(?:\bfor\s*(?:the\s*)?treatment\s*of|\bto\s*treat|"
        r"involving\s*the\s*treatment\s*of|"
        r"\bfor\s*patients\s*with|\bin\s*subjects\s*with)"
        r".{0,180}",
        text,
        re.IGNORECASE,
    )
    scope_text += " " + " ".join(explicit_indication_clauses)

    candidates = []

    for area, patterns in THERAPEUTIC_AREA_PATTERNS.items():
        if any(
            re.search(pattern, scope_text, re.IGNORECASE)
            for pattern in patterns
        ):
            candidates.append(area)

    return candidates


def infer_product_therapeutic_candidates(products):
    path = Path(__file__).resolve().parents[2] / "config" / "product_therapeutic_candidates.json"
    with path.open(encoding="utf-8") as handle:
        mappings = json.load(handle)
    if not isinstance(mappings, dict):
        raise ValueError(f"Expected product mapping object in {path}")
    normalized = {str(product).casefold(): areas for product, areas in mappings.items()}
    sources = {}
    for product in products or []:
        areas = normalized.get(str(product).casefold(), [])
        if not isinstance(areas, list) or not all(isinstance(area, str) and area for area in areas):
            raise ValueError(f"Invalid therapeutic candidates for product {product}")
        for area in areas:
            sources.setdefault(area, []).append(product)
    return sources


def extract_sdea_service_candidates(text, document_type):
    if document_type != "SDEA_AGREEMENT":
        return []
    if not re.search(
        r"\bgovern\s+(?:the\s+)?(?:exchange\s+of\s+all\s+)?"
        r"safety(?:\s+related)?\s+(?:data\s+exchange|information\s+and\s+data)\b",
        text,
        re.IGNORECASE,
    ):
        return []
    return ["Pharmacovigilance", "Drug Safety"]


def extract_business_metadata_candidates(metadata):
    """
    Generate provisional business metadata candidates.

    Final values remain empty until approved mappings
    are available.
    """

    relationship = metadata.get("nature_of_relationship")

    relationship_candidates = (
        metadata.get("relationship_candidates") or []
    )

    if isinstance(relationship_candidates, str):
        relationship_candidates = [
            item.strip()
            for item in relationship_candidates.split(";")
            if item.strip()
        ]

    candidates = []

    if isinstance(relationship, list):
        candidates.extend(relationship)
    elif relationship:
        candidates.append(relationship)

    candidates.extend(relationship_candidates)

    candidates = list(dict.fromkeys(candidates))

    third_party_type_candidates = [
        # Roles the agreement explicitly assigns to the counterparty come first.
        item["role"] for item in metadata.get("party_role_candidates") or []
    ]

    relationship_mapping = {
        "Distribution": "Distributor",
        "Licensing": "Licensee/Licensor",
        "Collaboration": "Collaborator",
        "Services": "Service Provider",
        "Supply": "Supplier",
    }

    for candidate in candidates:
        mapped = relationship_mapping.get(candidate)

        if mapped:
            third_party_type_candidates.append(mapped)

    # These are evidence hints, not approved SharePoint dropdown values.
    category_candidates = []
    service_candidates = []
    for relationship in candidates:
        if relationship == "Services":
            category_candidates.append("Contracted services")
            service_candidates.append("Pharmacovigilance / safety services")
        elif relationship == "Distribution":
            category_candidates.append("Commercial distribution")
        elif relationship == "Licensing":
            category_candidates.append("Licensing relationship")
        elif relationship == "Collaboration":
            category_candidates.append("Research collaboration")
        elif relationship == "Supply":
            category_candidates.append("Product supply")
    return {
        "third_party_category_candidates": list(dict.fromkeys(category_candidates)),
        "service_line_category_candidates": list(dict.fromkeys(service_candidates)),
        "therapeutic_area_candidates": [],  # Requires explicit indication evidence and approved taxonomy.
        "third_party_type": metadata.get("third_party_type"),
        "third_party_category": metadata.get("third_party_category"),
        "therapeutic_area": metadata.get("therapeutic_area"),
        "service_line_category": metadata.get("service_line_category"),

        "third_party_type_candidates": list(
            dict.fromkeys(third_party_type_candidates)
        ),

        "business_mapping_status": (
            "PENDING_APPROVED_MAPPING"
        ),
    }