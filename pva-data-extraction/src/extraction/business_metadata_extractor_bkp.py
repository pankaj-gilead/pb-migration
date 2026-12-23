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

    if relationship:
        candidates.append(relationship)

    candidates.extend(relationship_candidates)

    candidates = list(dict.fromkeys(candidates))

    third_party_type_candidates = []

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

    return {
        "third_party_type": None,
        "third_party_category": None,
        "therapeutic_area": None,
        "service_line_category": None,

        "third_party_type_candidates": list(
            dict.fromkeys(third_party_type_candidates)
        ),

        "business_mapping_status": (
            "PENDING_APPROVED_MAPPING"
        ),
    }