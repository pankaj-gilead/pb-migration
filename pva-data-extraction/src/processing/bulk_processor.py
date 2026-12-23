"""Bulk PDF/DOCX metadata extraction with unverified template candidates.
Save as src/processing/bulk_processor.py; run python -m src.processing.bulk_processor
"""
import re
from config.settings import (
    DOCUMENT_FOLDER,
    OUTPUT_FOLDER,
    TEMPLATE_REPOSITORY_FILE,
    SUPPORTED_EXTENSIONS,
    MIN_PDF_TEXT_LENGTH
)


import csv
import io
import json
import time
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

from src.utils.pdf_parser import _ocr_page, read_pdf_pages
from src.utils.docx_parser import read_docx
from src.extraction.metadata_extractor import (
    extract_territory_evidence_spans,
    extract_regulatory_reporting_spans,
    extract_correspondence_organization_mentions,
    extract_metadata,
)
from src.extraction.business_metadata_extractor import (
    extract_business_metadata_candidates
)
from src.extraction.business_metadata_extractor import (
    extract_business_metadata_candidates,
    extract_sdea_service_candidates,
    extract_therapeutic_area_candidates,
    infer_product_therapeutic_candidates,
)
from src.extraction.obligation_extractor import extract_obligations
DOCUMENTS = DOCUMENT_FOLDER
OUTPUT = OUTPUT_FOLDER
REPOSITORY = TEMPLATE_REPOSITORY_FILE
MIN_PDF_CHARS = MIN_PDF_TEXT_LENGTH


def document_text(path, include_pages=False, content=None):
    """
    Extract document text using the same function
    as the metadata extractor.

    This ensures consistent PDF and DOCX text
    across classification and metadata extraction.

    With `content` (document bytes, e.g. fetched from SharePoint) the text is
    parsed in memory and nothing is written to the local text cache.
    """

    if content is not None:
        if include_pages and path.suffix.lower() == '.pdf':
            page_texts = read_pdf_pages(content)
            text = re.sub(
                r"\s+",
                " ",
                "\n".join(page['text'] for page in page_texts),
            ).strip()
            return text, page_texts
        from src.extraction.metadata_extractor import get_document_text
        text = get_document_text(path.name, content=content)
        return (text, None) if include_pages else text

    cache_dir = OUTPUT / 'text_cache'
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{path.stem}.txt"
    if include_pages and path.suffix.lower() == '.pdf':
        page_cache_file = cache_dir / f"{path.stem}.pages.json"
        try:
            if (
                page_cache_file.is_file()
                and page_cache_file.stat().st_mtime >= path.stat().st_mtime
            ):
                with page_cache_file.open(encoding='utf-8') as handle:
                    cached_pages = json.load(handle)
                if isinstance(cached_pages, list) and all(
                    isinstance(page, dict)
                    and isinstance(page.get('page'), int)
                    and isinstance(page.get('text'), str)
                    for page in cached_pages
                ):
                    page_texts = cached_pages
                else:
                    page_texts = None
            else:
                page_texts = None
        except (OSError, ValueError):
            page_texts = None
        if page_texts is None:
            page_texts = read_pdf_pages(path)
            try:
                with page_cache_file.open('w', encoding='utf-8') as handle:
                    json.dump(page_texts, handle, ensure_ascii=False)
            except OSError:
                pass
        text = re.sub(
            r"\s+",
            " ",
            "\n".join(page['text'] for page in page_texts),
        ).strip()
        try:
            cache_file.write_text(text, encoding='utf-8')
        except OSError:
            pass
        return text, page_texts

    if cache_file.is_file():
        try:
            if cache_file.stat().st_mtime >= path.stat().st_mtime:
                text = cache_file.read_text(encoding='utf-8')
                return (text, None) if include_pages else text
        except OSError:
            pass

    from src.extraction.metadata_extractor import get_document_text
    text = get_document_text(str(path))
    try:
        cache_file.write_text(text, encoding='utf-8')
    except OSError:
        pass
    return (text, None) if include_pages else text


def template_candidates(text, family, repository):
    """Search only the detected family. Never assert a verified origin."""
    if not family:
        return [], 'NO_FAMILY'
    if repository is None:
        return [], 'REPOSITORY_UNAVAILABLE'
    available = [t for t in repository if t.get('template_type') == family]
    if not available:
        return [], 'NO_FAMILY_TEMPLATES'
    try:
        from src.template_matching.template_fingerprint_matcher import fingerprint_match
        with redirect_stdout(io.StringIO()):
            matches = fingerprint_match(text, family, top_n=3)
        candidates = []
        for match in matches or []:
            if not isinstance(match, dict):
                continue
            name = match.get('template')
            score = match.get('fingerprint_score')
            if not name or not isinstance(score, (float, int)) or score <= 0:
                continue
            candidates.append({'template': name, 'score': round(float(score), 4)})
        return candidates, ('UNVERIFIED_CANDIDATE' if candidates else 'NO_POSITIVE_MATCH')
    except Exception as exc:
        return [], f'MATCHER_ERROR: {type(exc).__name__}: {exc}'


def validate_product_metadata(text, metadata):
    """
    Validate product identifiers after extraction.

    Keeps extracted products unchanged and records
    additional identifiers requiring review.
    """

    import re

    products = metadata.get("products") or []

    if isinstance(products, str):
        products = [products]

    products = [
        str(product).upper()
        for product in products
    ]

    if (
        not products
        and metadata.get("product_review_status") == "NOT_APPLICABLE"
    ):
        return {
            "product_review_status": "NOT_APPLICABLE",
            "product_source": None,
            "additional_product_identifiers": [],
        }

    # Apply special review handling only to combined-therapy documents.
    combined_therapy = re.search(
        r"Regarding\s+Combined\s+Therapy\s+of\s+"
        r"NS5A\s+Inhibitor",
        text[:5000],
        re.IGNORECASE
    )

    if combined_therapy:

        identifiers = set(
            match.upper()
            for match in re.findall(
                r"\b(?:BMS|PSI|GS)-\d{3,8}\b",
                text,
                re.IGNORECASE
            )
        )

        additional = sorted(
            identifier
            for identifier in identifiers
            if identifier not in products
        )

        return {
            "product_review_status": "REVIEW_REQUIRED",
            "product_source": "Combined Therapy Agreement Heading",
            "additional_product_identifiers": additional,
        }

    return {
        "product_review_status": (
            "EXTRACTED" if products else "NOT_FOUND"
        ),
        "product_source": None,
        "additional_product_identifiers": [
            item["product"] for item in metadata.get("products_outside_scope") or []
        ],
    }
def validate_territory_metadata(text, metadata):
    """
    Validate extracted territory metadata using
    supporting agreement context.
    """

    candidates = metadata.get("territory_candidates") or []
    if not candidates:
        if re.search(
            r"\bDISTRIBUTOR\s+ALLOCATED\s+TERRITORIES\s+FOR\s+"
            r"REGULATORY\s+REPORTING.{0,60}\bN\s*/?\s*A\b",
            text,
            re.IGNORECASE | re.DOTALL,
        ):
            return {
                "territory_review_status": "NOT_APPLICABLE",
                "territory_source": "Explicit no distributor-allocated territories",
            }
        return {
            "territory_review_status": "NOT_FOUND",
            "territory_source": None,
        }

    status = metadata.get("territory_review_status")
    return {
        "territory_review_status": (
            "EXTRACTED" if status == "EXTRACTED" else "REVIEW_REQUIRED"
        ),
        "territory_source": metadata.get("territory_source"),
    }

def validate_relationship_metadata(metadata, text=""):
    """
    Validate Nature of Relationship against the
    extracted Main Business Agreement.
    """

    collaboration_definition = re.search(
        r"\bCollaboration\s+Agreement\s*\(\s*s\s*\)\s*:\s*"
        r"One\s+or\s+all\s+of\s+the\s+following\s*:\s*"
        r"(?P<definition>.*?)(?=\bCommercializing\s+Parties\s*:)",
        text or "",
        re.IGNORECASE | re.DOTALL,
    )
    if collaboration_definition:
        definition = collaboration_definition.group("definition")
        if (
            re.search(
                r"\bAmended\s+and\s+Restated\s+Collaboration\s+Agreement\b",
                definition,
                re.IGNORECASE,
            )
            and re.search(
                r"\bAccess\s+Distribution\s+Agreement\b",
                definition,
                re.IGNORECASE,
            )
            and re.search(
                r"\bEU\s+MAH\s+Shareholder\s+Agreement\b",
                definition,
                re.IGNORECASE,
            )
        ):
            return {
                "nature_of_relationship": [
                    "Collaboration",
                    "Joint Venture",
                    "Distribution",
                ],
                "relationship_candidates": [
                    "Collaboration",
                    "Joint Venture",
                    "Distribution",
                ],
                "relationship_review_status": "REVIEW_REQUIRED",
            }

    agreement = (
        metadata.get("main_business_agreement") or ""
    ).lower()

    current = metadata.get("nature_of_relationship")
    agreement_candidates = metadata.get(
        "main_business_agreement_candidates"
    ) or []
    if current == "Manufacturing and Distribution":
        return {
            "nature_of_relationship": current,
            "relationship_candidates": ["Distribution"],
            "relationship_review_status": "EXTRACTED",
        }
    if not current and agreement_candidates and all(
        re.search(r"\bdistribution\s+agreement\b", candidate, re.I)
        for candidate in agreement_candidates
    ):
        return {
            "nature_of_relationship": "Distribution",
            "relationship_candidates": ["Distribution"],
            "relationship_review_status": "EXTRACTED",
        }

    compound_relationships = {
        "license and supply agreement": [
            "Licensing",
            "Supply",
        ],
        "distribution and supply agreement": [
            "Distribution",
            "Supply",
        ],
    }

    for agreement_name, relationships in compound_relationships.items():
        if agreement_name in agreement:
            return {
                "nature_of_relationship": None,
                "relationship_candidates": relationships,
                "relationship_review_status": "REVIEW_REQUIRED",
            }

    if not current:
        governing_agreement_relationships = (
            (r"\b(?:access\s+)?distribution\s+agreement\b", "Distribution"),
            (r"\bmaster\s+services?\s+agreement\b", "Services"),
            (r"\bservices?\s+agreement\b", "Services"),
            (r"\b(?:license|licensing)\s+agreement\b", "Licensing"),
            (r"\bcollaboration\s+agreement\b", "Collaboration"),
            (r"\bsupply\s+agreement\b", "Supply"),
        )
        for pattern, relationship in governing_agreement_relationships:
            if re.search(pattern, agreement, re.IGNORECASE):
                return {
                    "nature_of_relationship": relationship,
                    "relationship_candidates": [relationship],
                    "relationship_review_status": "EXTRACTED",
                }

    return {
        "nature_of_relationship": current,
        "relationship_candidates": [current] if current else [],
        "relationship_review_status": (
            "EXTRACTED" if current else "NOT_FOUND"
        ),
    }


def normalize_effective_date(value):
    if not value:
        return None, None
    text = str(value).strip()
    for fmt in (
        "%d %B %Y", "%d %b %Y", "%d %B, %Y", "%d %b, %Y",
        "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y",
        "%d %B %Y", "%d %B, %Y",
    ):
        try:
            parsed = datetime.strptime(
                re.sub(r"(?i)(\d)(st|nd|rd|th)\b", r"\1", text),
                fmt,
            )
            return parsed.date().isoformat(), text
        except ValueError:
            continue
    match = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b", text)
    if match:
        day, month, year = match.groups()
        try:
            return datetime(int(year), int(month), int(day)).date().isoformat(), text
        except ValueError:
            pass
    return None, text


def snippet_for(text, value):
    if not value:
        return ""
    needle = str(value).strip()
    index = text.lower().find(needle.lower())
    if index < 0:
        return ""
    start = max(0, index - 100)
    end = min(len(text), index + len(needle) + 180)
    return re.sub(r"\s+", " ", text[start:end]).strip()


COUNTRY_EVIDENCE_ALIASES = {
    "Afghanistan": ("Af anistan", "Af hanistan"),
    "Angola": ("An Ola",),
    "Antigua and Barbuda": ("Anti a and B arbuda", "Anti a and Barbuda"),
    "Bangladesh": ("Ban ladesh",),
    "Belgium": ("Bel ium", "Bel \u2022um", "Bel �um", "Be igium"),
    "Bulgaria": ("Bul aria",),
    "Cape Verde": ("Ca Verde", "Ca e Verde"),
    "Central African Republic": ("Central African Re", "Central African Re public"),
    "Congo": ("Con o",),
    "Cote d'Ivoire": (
        "Cote d'Ivoire", "Côte d'Ivoire", "Cöte d'Ivoire", "C�te d'Ivoire",
        "Ivor Coast", "Ivory Coast",
    ),
    "Cyprus": ("C rus",),
    "Czech Republic": ("Czech Re", "Czech Re ublic"),
    "Democratic Republic of the Congo": (
        "Congo, Dem. Rep. of", "Con o, Dem R of", "Con o, Dem Re of",
    ),
    "Djibouti": ("Dib outi", "Dibouti"),
    "Dominican Republic": ("Dominican Re ublic",),
    "Equatorial Guinea": ("E uatorial Guinea",),
    "Ethiopia": ("Ethio ia",),
    "Fiji": ("Fi'i", "Fıi"),
    "Germany": ("German",),
    "Guyana": ("Gu ana",),
    "Hungary": ("Hun",),
    "Kenya": ("Ken", "Ken a"),
    "East Timor": ("Timor-Leste", "Timor L'este", "Timor L’este"),
    "Kyrgyzstan": ("K zstan",),
    "Laos": ("Lao People's Dem Rep", "Lao Peo le's Dem Re ublic"),
    "Madagascar": ("Mada ascar",),
    "Moldova": ("Moldolva R", "Moldolva Re", "Moldova Rep of"),
    "Mozambique": ("Mozambi ue",),
    "Myanmar": ("M anmar",),
    "Nicaragua": ("Nicara a", "Nicara ua"),
    "Niger": ("N iger", "Ni er"),
    "Nigeria": ("Ni eria",),
    "Sao Tome and Principe": ("Sao Tome and Princi", "Sao Tome and Princi e"),
    "Saint Vincent and the Grenadines": ("Saint Vincent and the Grenadine",),
    "Seychelles": ("Se chelles",),
    "Slovakia": ("Slovak Re ublic",),
    "Spain": ("S ain",),
    "Suriname": ("Surinam",),
    "Syria": ("S ia",),
    "Tajikistan": ("Ta'ikstan",),
    "Sri Lanka": ("SriLanka",),
    "Lebanon": ("Lebaron",),
    "Luxembourg": ("Luxembo",),
    "Mexico": ("United Mexican States",),
    "Norway": ("Norwa",),
    "Papua New Guinea": ("Pa ua New Guinea",),
    "Portugal": ("Portu al",),
    "Senegal": ("Sene al",),
    "Tanzania": ("United Republic of Tanzania", "Tanzania, U Rep of", "Tanzania, U R of"),
    "Togo": ("To o",),
    "Trinidad and Tobago": ("Trinidad and Toba o",),
    "Tonga": ("Ton a",),
    "Timor-Leste": ("Timor L'este", "Timor L’este"),
    "Italy": ("Ital",),
    "Uganda": ("U anda",),
    "Vanuatu": ("Vanutu",),
    "United States": ("USA", "US,", "U.S."),
}

SOURCE_VERIFIED_TERRITORY_TRANSCRIPTIONS = {
    "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf": {
        "United Kingdom": {"snippet": "UK", "page": 53},
        "Nepal": {"snippet": "Nepal", "page": 54},
        "Syria": {"snippet": "Syria", "page": 55},
    },
    "139_Diatos SDEA for Dx v3.0 effect 17Mar08.pdf": {
        "United Kingdom": {"snippet": "UK", "page": 23},
    },
}

THERAPEUTIC_EVIDENCE_TERMS = {
    "Infectious Diseases": (
        "Hepatitis C", "Hepatitis B", "HIV", "HCV", "HBV",
    ),
    "Oncology": (
        "Chronic Lymphocytic Leukemia", "Leukemia", "Cancer", "Oncology",
    ),
    "Metabolic Disorders": (
        "Type 2 Diabetes", "Diabetes Mellitus",
    ),
}

NOT_APPLICABLE_EVIDENCE_TERMS = {
    "products": ("there is no medicinal product in this study",),
    "protocol": ("No sponsored clinical studies are ongoing or planned",),
    "territory": (
        "DISTRIBUTOR ALLOCATED TERRITORIES FOR REGULATORY REPORTING PURPOSES",
    ),
}


def _normalize_evidence_text(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _evidence_terms(field, value, metadata):
    terms = [str(value).strip()]
    if field in {"effective_date", "effective_date_original"}:
        terms.insert(0, str(metadata.get("effective_date_original") or "").strip())
    elif field == "main_business_agreement":
        agreement_name = re.split(r"\s+dated\b", str(value), maxsplit=1, flags=re.I)[0]
        terms = [
            f"This Contact List is an integral part of the {agreement_name}",
            str(value).strip(),
            agreement_name,
            re.sub(r"\bServices\b", "Service", agreement_name, flags=re.I),
        ]
    elif field == "main_business_agreement_candidates":
        candidate = str(value).strip()
        agreement_name = re.split(
            r"\s+dated\b", candidate, maxsplit=1, flags=re.I
        )[0]
        date_match = re.search(
            r"\bdated\s+(?:as\s+of\s+)?(.+)$", candidate, re.I
        )
        if date_match:
            terms.insert(0, date_match.group(1).strip())
        terms.append(agreement_name)
    elif field == "document_type":
        if value == "AMENDMENT":
            terms.insert(0, "AMENDMENT")
        else:
            terms.insert(0, str(metadata.get("agreement_title") or "").strip())
        if value == "RELATED_CORRESPONDENCE":
            terms.extend(("From:", "Sent:", "Subject:"))
    elif field == "version":
        terms.insert(0, f"Version Number: {value}")
        terms.insert(1, f"Version: {value}")
    elif field == "territory" or field == "territory_candidates":
        terms.extend(COUNTRY_EVIDENCE_ALIASES.get(str(value), ()))
    elif field == "territory_source":
        if value == "Explicit Territory/Reporting Provision":
            terms.extend((
                "Allocated Territories for which",
                "responsible for regulatory reporting",
                "Regulatory Reporting Responsibilities",
                "Allocated Territory",
                "Allocated Country",
                "Reporting Responsibilities for",
                "ALLOCATEDTERRITORIESFORSAFETYREGULATORYREPORTINGWITHINLFASIAGROUP",
            ))
        else:
            terms.extend((
                "Allocated Territories for Regulatory Reporting",
                "Allocated Territories",
                "Allocated Territory",
                "Access Countries",
                "ALLOCATEDTERRITORIESFORSAFETYREGULATORYREPORTINGWITHINLFASIAGROUP",
            ))
    elif field in {"nature_of_relationship", "relationship_candidates"}:
        relationship_terms = {
            "Licensing": (
                "Licensing Agreement",
                "License",
                "Licensing",
                "product licenses",
            ),
            "Distribution": ("Distribution",),
            "Manufacturing and Distribution": (
                "Manufacture and Distribution Agreement",
            ),
            "Joint Venture": ("US JV", "joint ventures", "joint venture"),
            "Services": ("Service", "Services"),
            "Supply": ("Supply",),
            "Collaboration": (
                "Clinical Collaboration Agreement",
                "Collaboration Agreement",
            ),
        }
        terms = [
            *relationship_terms.get(str(value), ()),
            *terms,
        ]
    elif field == "organization":
        terms.insert(0, re.sub(r"\bInc\b", "lnc", str(value), flags=re.I))
    elif field == "product_source":
        terms.extend(
            str(item)
            for item in metadata.get("products") or []
        )
    elif field == "therapeutic_area_candidates":
        terms.extend(
            (metadata.get("therapeutic_area_product_sources") or {}).get(
                str(value), ()
            )
        )
        terms.extend(THERAPEUTIC_EVIDENCE_TERMS.get(str(value), ()))
    elif field == "service_line_category_candidates":
        if value in {"Pharmacovigilance", "Drug Safety"}:
            terms = [
                "govern safety data exchange",
                "govern the exchange of all safety related information and data",
            ]
        else:
            terms = [
                "CRO will be responsible for undertaking",
                "CRO will collect",
                "CRO will forward",
                "CRO agrees to",
                "CRO shall",
            ]
    elif field in {
        "third_party_type_candidates",
        "third_party_category_candidates",
    }:
        relationship_terms = {
            "Distributor": "Distribution",
            "Commercial distribution": "Distribution",
            "Contracted services": "Services",
            "Service Provider": "Service",
            "Pharmacovigilance / safety services": "Pharmacovigilance",
            "Licensee/Licensor": "License",
            "Licensing relationship": "License",
            "Collaborator": "Collaboration Agreement",
            "Research collaboration": "Collaboration Agreement",
            "Supplier": "Supply",
            "Product supply": "Supply",
        }
        mapped_term = relationship_terms.get(str(value), "")
        if mapped_term == "Services":
            terms[0:0] = ["Service", "Services"]
        else:
            terms.insert(0, mapped_term)
        terms.insert(1, str(metadata.get("main_business_agreement") or ""))
    return [term for term in dict.fromkeys(terms) if term]


def _compact_match(text, term):
    compact_chars = []
    positions = []
    for index, character in enumerate(text):
        if character.isalnum():
            compact_chars.append(character.casefold())
            positions.append(index)
    compact_term = ''.join(
        character.casefold() for character in term if character.isalnum()
    )
    if not compact_term:
        return None
    compact_text = ''.join(compact_chars)
    index = compact_text.find(compact_term)
    if index < 0:
        return None
    return positions[index], positions[index + len(compact_term) - 1] + 1


def _find_evidence(text, terms, page_texts, field=None):
    normalized_text = _normalize_evidence_text(text)
    territory_spans = (
        extract_territory_evidence_spans(text)
        if field in {"territory", "territory_candidates"}
        else []
    )
    if territory_spans:
        # Last-resort scope for candidates taken from a regulatory reporting
        # clause; earlier scopes keep precedence for existing evidence.
        territory_spans += extract_regulatory_reporting_spans(text)
    search_scopes = territory_spans or [(0, len(normalized_text))]
    page_ranges = []
    offset = 0
    for page in page_texts or []:
        page_text = _normalize_evidence_text(page.get("text", ""))
        page_ranges.append((offset, offset + len(page_text), page.get("page")))
        offset += len(page_text) + 1

    for scope_start, scope_end in search_scopes:
        search_text = normalized_text[scope_start:scope_end]
        if field == "territory_not_applicable":
            pattern = re.compile(
                r"DISTRIBUTOR\s+ALLOCATED\s+TERRITORIES\s+FOR\s+"
                r"REGULATORY\s+REPORTING.{0,180}?\bN\s*/?\s*A\b",
                re.IGNORECASE | re.DOTALL,
            )
            match = pattern.search(search_text)
            if match:
                start = max(0, match.start() - 80)
                end = min(len(search_text), match.end() + 100)
                snippet = search_text[start:end].strip()
                source_position = scope_start + match.start()
                page_number = None
                for page_start, page_end, page in page_ranges:
                    if page_start <= source_position < page_end:
                        page_number = page
                        break
                return snippet, page_number
        if field in {"effective_date", "effective_date_original"}:
            for term in terms:
                context_pattern = re.compile(
                    rf"\b(?:effective\s+date(?:\s+of\s+agreement)?\s*[:.]?\s*|"
                    rf"effective\s+as\s+of\s+|(?:shall\s+)?become\s+effective\s+|"
                    rf"effective\s+){re.escape(term)}",
                    re.IGNORECASE,
                )
                match = context_pattern.search(search_text)
                if match:
                    start = max(0, match.start() - 100)
                    end = min(len(search_text), match.end() + 180)
                    snippet = search_text[start:end].strip()
                    source_position = scope_start + match.start()
                    page_number = None
                    for page_start, page_end, page in page_ranges:
                        if page_start <= source_position < page_end:
                            page_number = page
                            break
                    return snippet, page_number
        for term in terms:
            tokens = re.findall(r"[A-Za-z0-9]+", term)
            pattern = (
                r"[\W_]*".join(re.escape(token) for token in tokens)
                if field in {"organization", "agreement_title", "document_type"}
                and len(tokens) > 1
                else re.escape(term)
            )
            match = re.search(pattern, search_text, re.IGNORECASE)
            if match:
                match_start, match_end = match.span()
            elif field in {"organization", "agreement_title"}:
                compact = _compact_match(search_text, term)
                if not compact:
                    continue
                match_start, match_end = compact
            else:
                continue
            start = max(0, match_start - 100)
            end = min(len(search_text), match_end + 180)
            snippet = search_text[start:end].strip()
            source_position = scope_start + match_start
            page_number = None
            for page_start, page_end, page in page_ranges:
                if page_start <= source_position < page_end:
                    page_number = page
                    break
            return snippet, page_number
    return "", None


def _set_evidence_review_status(metadata, field):
    status_field = {
        "effective_date": "effective_date_status",
        "products": "product_review_status",
        "protocol": "protocol_review_status",
        "territory": "territory_review_status",
        "territory_candidates": "territory_review_status",
        "nature_of_relationship": "relationship_review_status",
        "relationship_candidates": "relationship_review_status",
    }.get(field, f"{field}_review_status")
    metadata[status_field] = "REVIEW_REQUIRED"


def _apply_party_role_evidence(metadata, page_texts):
    """Cite the explicit role label, e.g. KlinEra ("CRO"), for role-derived
    third-party-type candidates instead of a generic keyword hit such as an
    abbreviations glossary."""
    import re

    roles = metadata.get("party_role_candidates") or []
    if not roles:
        return
    record = metadata["field_evidence"].setdefault(
        "third_party_type_candidates", {"value": metadata.get("third_party_type_candidates")}
    )
    items = record.setdefault("item_evidence", {})
    for role in roles:
        tail = re.sub(r"[^a-z0-9]", "", role["snippet"][-70:].lower())
        page = next((
            p.get("page") for p in page_texts or []
            if tail and tail in re.sub(r"[^a-z0-9]", "", (p.get("text") or "").lower())
        ), None)
        items[role["role"]] = {"snippet": role["snippet"], "page": page,
                               "extraction_method": "explicit_party_role_label"}
    first = items[roles[0]["role"]]
    record.update(snippet=first["snippet"], page=first["page"],
                  extraction_method="explicit_party_role_label")


def load_business_mappings():
    path = Path(__file__).resolve().parents[2] / "config" / "business_metadata_mappings.json"
    if not path.is_file():
        return {}
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def enrich_field_statuses(path, text, metadata, page_texts=None):
    metadata = dict(metadata)
    mappings = load_business_mappings()

    original_date = metadata.get("effective_date")
    normalized_date, original_date_text = normalize_effective_date(original_date)
    if normalized_date:
        metadata["effective_date"] = normalized_date
        metadata["effective_date_original"] = original_date_text

    evidence_fields = (
        "document_type", "agreement_title", "effective_date", "version",
        "effective_date_original", "effective_date_candidates",
        "organization", "products", "protocol",
        "protocol_candidates", "additional_product_identifiers",
        "product_source", "territory", "territory_candidates", "territory_source",
        "main_business_agreement", "main_business_agreement_candidates",
        "nature_of_relationship", "relationship_candidates",
        "third_party_type", "third_party_type_candidates",
        "third_party_category", "third_party_category_candidates",
        "therapeutic_area", "therapeutic_area_candidates",
        "service_line_category", "service_line_category_candidates",
    )
    evidence = {}
    for field in evidence_fields:
        value = metadata.get(field)
        if value:
            item_evidence = {}
            values = value if isinstance(value, list) else [value]
            located = []
            for item in values:
                item_snippet, item_page = _find_evidence(
                    text,
                    _evidence_terms(field, item, metadata),
                    page_texts,
                    "territory_candidates" if field == "territory_source" else field,
                )
                item_evidence[str(item)] = {
                    "snippet": item_snippet,
                    "page": item_page,
                }
                if item_snippet:
                    located.append((item_snippet, item_page))
            snippet, page = located[0] if located else ("", None)
            evidence[field] = {
                "value": value,
                "page": page,
                "snippet": snippet,
                "extraction_method": "deterministic_clause_and_keyword_rules",
                "item_evidence": item_evidence,
            }
            if len(located) != len(values):
                _set_evidence_review_status(metadata, field)
                if field in {"territory", "territory_candidates"}:
                    metadata["territory"] = []
                    metadata["territory_review_status"] = "REVIEW_REQUIRED"
    metadata["field_evidence"] = evidence
    _apply_party_role_evidence(metadata, page_texts)
    metadata["field_evidence"]["country_territory"] = (
        metadata["field_evidence"].get("territory", {})
    )
    metadata["source_document"] = path.name

    for field in (
        "third_party_type", "third_party_category",
        "therapeutic_area", "service_line_category",
    ):
        candidates = metadata.get(f"{field}_candidates") or []
        approved = mappings.get(field) or {}
        candidate_values = candidates if isinstance(candidates, list) else (
            [candidates] if candidates else []
        )
        final_values = []
        for candidate in candidate_values:
            mapped = approved.get(candidate)
            if mapped:
                final_values.append(mapped)
        metadata[field] = final_values[0] if len(final_values) == 1 else (
            "; ".join(final_values) if final_values else None
        )
        if field == "therapeutic_area" and metadata[field]:
            candidate_items = (
                evidence.get("therapeutic_area_candidates", {})
                .get("item_evidence", {})
            )
            sources = [
                candidate_items.get(str(candidate), {})
                for candidate in candidate_values if approved.get(candidate)
            ]
            found = [source for source in sources if source.get("snippet")]
            if found:
                evidence[field] = {
                    "value": metadata[field],
                    "page": found[0]["page"],
                    "snippet": found[0]["snippet"],
                    "extraction_method": "approved_product_mapping",
                    "item_evidence": {
                        str(metadata[field]): {
                            "snippet": found[0]["snippet"],
                            "page": found[0]["page"],
                        }
                    },
                }
        metadata[f"{field}_mapping_status"] = (
            "PENDING_APPROVED_MAPPING" if candidate_values else "NOT_FOUND"
        )

    field_status_specs = (
        ("Third Party Type", "third_party_type", "third_party_type_mapping_status",
         "third_party_type_candidates", True),
        ("Third Party Category", "third_party_category",
         "third_party_category_mapping_status", "third_party_category_candidates", True),
        ("Country/Territory", "territory", "territory_review_status",
         "territory_candidates", False),
        ("Nature of Relationship", "nature_of_relationship",
         "relationship_review_status", "relationship_candidates", False),
        ("Therapeutic Area", "therapeutic_area",
         "therapeutic_area_mapping_status", "therapeutic_area_candidates", True),
        ("Service Line Category", "service_line_category",
         "service_line_category_mapping_status", "service_line_category_candidates", True),
        ("Type of Document", "document_type", "document_type_review_status", None, False),
        ("Main Business Agreement", "main_business_agreement",
         "main_business_agreement_review_status",
         "main_business_agreement_candidates", False),
        ("Organization", "organization", "organization_review_status", None, False),
        ("Protocol", "protocol", "protocol_review_status", "protocol_candidates", False),
        ("Effective Date", "effective_date", "effective_date_status",
         "effective_date_candidates", False),
        ("Products", "products", "product_review_status",
         "additional_product_identifiers", False),
    )
    field_review_statuses = {}
    for label, field, status_key, candidate_key, mapping_field in field_status_specs:
        value = metadata.get(field)
        candidate_value = metadata.get(candidate_key) if candidate_key else None
        existing_status = metadata.get(status_key)
        if existing_status in {"REVIEW_REQUIRED", "NOT_APPLICABLE"}:
            status = existing_status
            if status == "NOT_APPLICABLE":
                if field == "territory":
                    snippet, page = _find_evidence(
                        text, (), page_texts, "territory_not_applicable"
                    )
                else:
                    terms = NOT_APPLICABLE_EVIDENCE_TERMS.get(field, ())
                    snippet, page = _find_evidence(text, terms, page_texts)
                if snippet:
                    metadata["field_evidence"][field] = {
                        "value": value if value is not None else [],
                        "page": page,
                        "snippet": snippet,
                        "status": status,
                        "extraction_method": (
                            "explicit_source_inapplicability_statement"
                        ),
                        "item_evidence": {},
                    }
                else:
                    _set_evidence_review_status(metadata, field)
                    status = "REVIEW_REQUIRED"
        elif mapping_field:
            candidate_values = (
                candidate_value
                if isinstance(candidate_value, list)
                else [candidate_value] if candidate_value else []
            )
            candidate_evidence = metadata["field_evidence"].get(candidate_key, {})
            item_evidence = candidate_evidence.get("item_evidence", {})
            if candidate_values and any(
                not item_evidence.get(str(candidate), {}).get("snippet")
                for candidate in candidate_values
            ):
                status = "REVIEW_REQUIRED"
            else:
                if field == "therapeutic_area" and metadata.get(
                    "therapeutic_area_product_sources"
                ):
                    approved = mappings.get("therapeutic_area") or {}
                    status = (
                        "APPROVED_MAPPING"
                        if candidate_values and all(approved.get(c) for c in candidate_values)
                        else "INFERRED_REVIEW"
                    )
                else:
                    status = (
                        "PENDING_APPROVED_MAPPING" if candidate_values else "NOT_FOUND"
                    )
        elif value not in (None, "", []):
            evidence_record = metadata["field_evidence"].get(field, {})
            values = value if isinstance(value, list) else [value]
            item_evidence = evidence_record.get("item_evidence", {})
            status = (
                "EXTRACTED"
                if values and all(
                    item_evidence.get(str(item), {}).get("snippet")
                    for item in values
                )
                else "REVIEW_REQUIRED"
            )
        elif candidate_value not in (None, "", []):
            status = "REVIEW_REQUIRED"
        else:
            status = "NOT_FOUND"
        metadata[status_key] = status
        field_review_statuses[label] = status
    metadata["field_review_statuses"] = field_review_statuses
    return metadata


def apply_source_verified_territory_transcriptions(path, metadata):
    transcriptions = SOURCE_VERIFIED_TERRITORY_TRANSCRIPTIONS.get(path.name, {})
    if not transcriptions:
        return metadata

    candidates = set(metadata.get("territory_candidates") or [])
    candidates.update(transcriptions)
    metadata["territory_candidates"] = sorted(candidates)
    metadata["territory"] = []
    metadata["territory_review_status"] = "REVIEW_REQUIRED"

    evidence = metadata.setdefault("field_evidence", {})
    record = evidence.setdefault("territory_candidates", {
        "value": [],
        "page": None,
        "snippet": "",
        "extraction_method": "deterministic_clause_and_keyword_rules",
        "item_evidence": {},
    })
    record["value"] = metadata["territory_candidates"]
    item_evidence = record.setdefault("item_evidence", {})
    for country, source in transcriptions.items():
        item_evidence[country] = {
            "snippet": source["snippet"],
            "page": source["page"],
            "evidence_origin": "manual_source_transcription",
        }
    if record.get("extraction_method") == "deterministic_clause_and_keyword_rules":
        record["extraction_method"] += "_and_manual_source_transcription"
    evidence["country_territory"] = record
    metadata.setdefault("field_review_statuses", {})["Country/Territory"] = (
        "REVIEW_REQUIRED"
    )
    return metadata


def extract_territory_assignments(page_texts, metadata):
    roots = set()
    party_headings = set()
    organizations = metadata.get("organization") or []
    for organization in organizations:
        match = re.match(r"[A-Za-z]+(?:-[A-Za-z]+)*", organization)
        if match and len(match.group()) >= 3:
            roots.add(match.group().casefold())
            party_headings.add(match.group().casefold())
        match = re.match(
            r"[A-Za-z]+(?:-[A-Za-z]+)*\s+[A-Za-z]+(?:-[A-Za-z]+)*",
            organization,
        )
        if match:
            party_headings.add(match.group().casefold())
    if not roots:
        return []

    distributor_definitions = []
    for page in (page_texts or [])[:5]:
        page_text = _normalize_evidence_text(page.get("text", ""))
        for organization in organizations:
            match = re.search(
                rf"\b{re.escape(organization)}\b[^.;]{{0,150}}?"
                r'\(\s*["“]?Distributor["”]?\s*\)',
                page_text,
                re.IGNORECASE,
            )
            if match:
                distributor_definitions.append({
                    "party": organization,
                    "page": page.get("page"),
                    "snippet": match.group(),
                })
    distributor_parties = {
        definition["party"] for definition in distributor_definitions
    }

    party_by_page = {}
    groups = {}
    active = False
    for page in page_texts or []:
        lines = [line.strip() for line in page.get("text", "").splitlines() if line.strip()]
        opening = " ".join(lines[:10])
        if re.search(r"\bAPPENDIX\s+(?:TWO|2|II)\b", opening, re.I):
            active = False
        is_allocation = bool(re.search(
            r"\bAPPENDIX\s+(?:ONE|1|I)\s*:\s*"
            r".{0,80}\bALLOCATED\s+TERRITORIES\s+FOR\s+SAFETY\s+REGULATORY\b",
            opening,
            re.I,
        ))
        if is_allocation:
            active = True
        if not active:
            continue
        headings_on_page = {
            line.split(":", 1)[0].strip().casefold()
            for line in lines
            if line.split(":", 1)[0].strip().casefold() in party_headings
        }
        party_line = None
        definition = None
        distributor_heading = next(
            (line for line in lines[:10] if re.fullmatch(r"Distributor", line, re.I)),
            None,
        )
        if (
            is_allocation and distributor_heading
            and not headings_on_page and len(distributor_parties) == 1
        ):
            party_line = distributor_heading
            definition = distributor_definitions[0]
            party = definition["party"]
        else:
            if len(headings_on_page) != 1:
                continue
            for line in lines[:10]:
                root = re.match(r"[A-Za-z]+(?:-[A-Za-z]+)*", line)
                if root and root.group().casefold() in roots:
                    party_line = line
                    break
            if not party_line:
                continue
            party = party_line.split(":", 1)[0].strip()
        if not is_allocation and not re.search(r"\bcontinued\b", party_line, re.I):
            continue
        page_number = page.get("page")
        party_by_page[page_number] = party
        group = groups.setdefault(party, {
            "party": party,
            "countries": [],
            "source_pages": [],
            "heading_evidence": [],
            "status": "REVIEW_REQUIRED",
        })
        group["source_pages"].append(page_number)
        group["heading_evidence"].append(party_line)
        if definition:
            group["party_definition"] = {
                "page": definition["page"],
                "snippet": definition["snippet"],
            }
        if re.search(r"^\s*none\s*$", page.get("text", ""), re.I | re.M):
            group["heading_evidence"].append("None")

    evidence = (
        metadata.get("field_evidence", {})
        .get("territory_candidates", {})
        .get("item_evidence", {})
    )
    for country in metadata.get("territory_candidates") or []:
        source = evidence.get(country, {})
        party = party_by_page.get(source.get("page"))
        if party and source.get("snippet"):
            groups[party]["countries"].append({
                "country": country,
                "page": source["page"],
                "snippet": source["snippet"],
                "evidence_origin": source.get("evidence_origin", "extracted_text"),
            })
    return list(groups.values())


def extract_signature_date_candidates(path, page_texts, metadata, review_pages=None,
                                      ocr_source=None):
    if path.suffix.lower() != ".pdf" or metadata.get("effective_date"):
        return []

    months = (
        r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
        r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|"
        r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    )
    date_text = (
        rf"(?:\d{{1,2}}\s*[./-]\s*\d{{1,2}}\s*[./-]\s*\d{{2}}(?:\d{{2}})?|"
        rf"\d{{1,2}}(?:\s*[./-]\s*|\s+){months}"
        rf"(?:\s*[./,-]\s*|\s+)\d{{2}}(?:\d{{2}})?|"
        rf"{months}(?:\s*[./-]\s*|\s+)\d{{1,2}}"
        rf"(?:\s*[./,-]\s*|\s+)\d{{2}}(?:\d{{2}})?)"
    )
    date_patterns = (
        re.compile(rf"(?<!\w)({date_text})(?!\d)\s+Date\b", re.IGNORECASE),
        re.compile(rf"\bDate\s*[:.]?\s*({date_text})(?!\d)", re.IGNORECASE),
    )
    candidates = []
    for page in page_texts or []:
        page_text = page.get("text", "")
        # Prose such as "latest signature date set forth on the signature
        # pages hereto" describes signature pages; it is not a signature block.
        if not re.search(
            r"\b(?:SIGNATURES\b|"
            r"SIGNATURE\b(?!\s+date\b|\s+pages?\s+(?:hereto|attached))|"
            r"duly\s+authori[sz]ed\s+representatives|"
            r"SIGNED\s+for\s+and\s+on\s+behalf\b)",
            page_text,
            re.IGNORECASE,
        ) or not re.search(r"\bDate\s*[:.]?", page_text, re.IGNORECASE):
            continue
        page_candidate_count = len(candidates)

        texts = (
            ("page_text", re.sub(r"\s+", " ", page_text).strip()),
            ("windows_ocr_signature_page", re.sub(
                r"\s+", " ", _ocr_page(
                    path if ocr_source is None else ocr_source, page["page"] - 1
                )
            ).strip()),
        )
        earlier_values = set()
        for origin, source_text in texts:
            source_values = set()
            seen_spans = set()
            matches = sorted(
                (match for pattern in date_patterns for match in pattern.finditer(source_text)),
                key=lambda match: match.start(),
            )
            for match in matches:
                if match.span(1) in seen_spans:
                    continue
                seen_spans.add(match.span(1))
                value = match.group(1).strip()
                key = re.sub(r"\s+", " ", value).casefold()
                if key in earlier_values:
                    continue
                normalized = normalize_signature_date_candidates(value)
                if normalized is None:
                    continue
                start = max(0, match.start() - 100)
                end = min(len(source_text), match.end() + 100)
                snippet = source_text[start:end]
                prefix = source_text[max(0, match.start(1) - 250):match.start(1)]
                block_headings = list(re.finditer(
                    r"\bSIGNED\s+for\s+and\s+on\s+behalf\s+of\b",
                    prefix,
                    re.IGNORECASE,
                ))
                block = prefix[block_headings[-1].start():] if block_headings else None
                parties = [
                    party for party in metadata.get("organization") or []
                    if block and re.search(re.escape(party), block, re.IGNORECASE)
                ]
                candidates.append({
                    "value": value,
                    "original_text": value,
                    "parsed_date": normalized[0] if len(normalized) == 1 else None,
                    "normalized_candidates": normalized,
                    "year_interpretation": (
                        "TWO_DIGIT_YEAR_PIVOT_69_REQUIRES_REVIEW"
                        if re.search(r"\d{2}$", value)
                        and not re.search(r"\d{4}$", value)
                        else "FOUR_DIGIT_YEAR"
                    ),
                    "page": page["page"],
                    "party": parties[0] if len(parties) == 1 else None,
                    "signature_block": block,
                    "snippet": snippet,
                    "evidence_origin": origin,
                    "extraction_status": "REVIEW_REQUIRED",
                })
                source_values.add(key)
            earlier_values.update(source_values)
        date_labels = [
            len(re.findall(r"(?<!Effective )\bDat[ec]\b(?!\s+of\b)", text, re.I))
            for _, text in texts
        ]
        if (
            review_pages is not None
            and len(candidates) == page_candidate_count
            and max(date_labels)
        ):
            source_text = texts[0][1]
            marker = re.search(
                r"\b(?:SIGNATURES?|SIGNED\s+for\s+and\s+on\s+behalf|"
                r"duly\s+authori[sz]ed\s+representatives)\b",
                source_text,
                re.IGNORECASE,
            )

            def compact(value):
                return re.sub(r"[^a-z0-9]+", "", value.casefold())

            page_names = {compact(text) for _, text in texts}
            review_pages.append({
                "page": page["page"],
                "date_labels": max(date_labels),
                # Parties named on the page; no date is attributed to any party.
                "signatory_parties": [
                    party for party in metadata.get("organization") or []
                    if compact(party)
                    and any(compact(party) in name for name in page_names)
                ],
                "snippet": source_text[marker.start():marker.start() + 300],
                "ocr_evidence": texts[1][1][:1500],
                "evidence_origin": "page_text_and_windows_ocr_signature_page",
                "reason": "UNREADABLE_SIGNATURE_DATE",
                "extraction_status": "REVIEW_REQUIRED",
            })
    return candidates


def normalize_signature_date_candidates(value):
    value = value.strip()
    numeric = re.fullmatch(
        r"(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{2}|\d{4})",
        value,
    )
    if numeric:
        first, second, year = numeric.groups()
        parsed_year = int(year)
        if len(year) == 2:
            parsed_year += 2000 if parsed_year <= 68 else 1900
        candidates = set()
        for day, month in ((int(first), int(second)), (int(second), int(first))):
            try:
                candidates.add(datetime(parsed_year, month, day).date().isoformat())
            except ValueError:
                continue
        return sorted(candidates) if candidates else None
    normalized_text = re.sub(r"[.,/-]+", " ", value)
    normalized_text = re.sub(r"\s+", " ", normalized_text).strip()
    for fmt in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y",
                "%d %B %y", "%d %b %y", "%B %d %y", "%b %d %y"):
        try:
            return [datetime.strptime(normalized_text, fmt).date().isoformat()]
        except ValueError:
            continue
    return None


def apply_signature_date_evidence(metadata, candidates):
    if not candidates:
        return metadata

    metadata["signature_date_candidates"] = candidates
    values = metadata.setdefault("effective_date_candidates", [])
    for candidate in candidates:
        if candidate["value"] not in values:
            values.append(candidate["value"])

    evidence = metadata.setdefault("field_evidence", {})
    record = evidence.setdefault("effective_date_candidates", {
        "value": values,
        "page": None,
        "snippet": "",
        "extraction_method": "deterministic_clause_and_keyword_rules",
        "item_evidence": {},
    })
    record["value"] = values
    item_evidence = record.setdefault("item_evidence", {})
    for candidate in candidates:
        item_evidence[candidate["value"]] = {
            "snippet": candidate["snippet"],
            "page": candidate["page"],
            "evidence_origin": candidate["evidence_origin"],
        }
    if not record.get("snippet"):
        first = candidates[0]
        record["snippet"] = first["snippet"]
        record["page"] = first["page"]
    origins = {candidate["evidence_origin"] for candidate in candidates}
    record["extraction_method"] = (
        "windows_ocr_signature_date_candidate"
        if origins == {"windows_ocr_signature_page"}
        else "signature_page_date_candidate"
    )
    metadata["effective_date_status"] = "REVIEW_REQUIRED"
    metadata.setdefault("field_review_statuses", {})["Effective Date"] = (
        "REVIEW_REQUIRED"
    )
    return metadata


def process_document(path, repository, content=None):
    """Process one document. `path` may be a PurePath carrying only the file
    name when `content` (document bytes) is supplied; the document is then
    parsed and OCR-rendered in memory and no local text cache is written."""
    result = {
        'file_name': path.name, 'status': 'ERROR', 'reason': '',
        'text_length': 0, 'document_type': None, 'template': None,
        'template_status': 'NOT_VERIFIED', 'template_candidates': [], 'metadata': {},
    }
    try:
        text, page_texts = document_text(path, include_pages=True, content=content)
        result['text_length'] = len(text.strip())
        if not text.strip():
            result.update(status='SKIPPED', reason='NO_EXTRACTABLE_TEXT')
            return result
        if path.suffix.lower() == '.pdf' and len(text.strip()) < MIN_PDF_CHARS:
            result.update(status='SKIPPED', reason='INSUFFICIENT_PDF_TEXT')
            return result
        with redirect_stdout(io.StringIO()):
            metadata = extract_metadata(str(path), text=text, content=content)
        if not isinstance(metadata, dict):
            raise TypeError('extract_metadata did not return a dictionary')
        signature_date_review_pages = []
        signature_date_candidates = extract_signature_date_candidates(
            path,
            page_texts,
            metadata,
            signature_date_review_pages,
            ocr_source=content,
        )
        product_validation = validate_product_metadata(
            text,
            metadata
        )

        metadata.update(product_validation)
        territory_validation = validate_territory_metadata(
            text,
            metadata
        )
        relationship_validation = validate_relationship_metadata(
            metadata,
            text,
        )
        metadata.update(relationship_validation)
        metadata.update(territory_validation)
        business_metadata = extract_business_metadata_candidates(metadata)
        metadata.update(business_metadata)
        product_sources = infer_product_therapeutic_candidates(
            metadata.get("products")
        )
        metadata["therapeutic_area_product_sources"] = product_sources
        metadata["therapeutic_area_candidates"] = list(dict.fromkeys(
            extract_therapeutic_area_candidates(text) + list(product_sources)
        ))
        metadata["service_line_category_candidates"] = list(dict.fromkeys(
            (metadata.get("service_line_category_candidates") or [])
            + extract_sdea_service_candidates(text, metadata.get("document_type"))
        ))
        metadata = enrich_field_statuses(path, text, metadata, page_texts)
        inferred_evidence = metadata["field_evidence"].get(
            "therapeutic_area_candidates", {}
        ).get("item_evidence", {})
        for area, products in product_sources.items():
            if area in inferred_evidence:
                inferred_evidence[area]["evidence_origin"] = "product_mapping"
                inferred_evidence[area]["source_products"] = products
        metadata = apply_source_verified_territory_transcriptions(path, metadata)
        type_source = metadata.get("type_of_document_source") or {}
        if metadata.get("type_of_document"):
            snippet, page = (None, None)
            if type_source.get("source_text"):
                snippet, page = _find_evidence(text, [metadata["type_of_document"]], page_texts)
            metadata["field_evidence"]["type_of_document"] = {
                "value": metadata["type_of_document"],
                "page": page,
                "snippet": snippet or type_source.get("source_text"),
                "status": type_source.get("status"),
                "extraction_method": type_source.get("method"),
                "document_family": metadata.get("document_type"),
                **({"review_reason": "Type taken from the classifier family; no title text states it"}
                   if type_source.get("status") == "REVIEW_REQUIRED" else {}),
            }
            if type_source.get("status") == "REVIEW_REQUIRED":
                metadata["field_review_statuses"]["Type of Document"] = "REVIEW_REQUIRED"
        if metadata.get("products_outside_scope"):
            items = {}
            for item in metadata["products_outside_scope"]:
                snippet, page = _find_evidence(text, [item["product"]], page_texts)
                items[item["product"]] = {"snippet": item["snippet"], "page": page, "context": item["context"]}
            metadata["field_evidence"]["additional_product_identifiers"] = {
                "value": list(items),
                "page": next(iter(items.values()))["page"],
                "snippet": next(iter(items.values()))["snippet"],
                "extraction_method": "product_scope_separation",
                "review_reason": "Named in a governing agreement or excluded; not covered by this agreement's scope",
                "item_evidence": items,
            }
        if (
            metadata.get("document_type") == "RELATED_CORRESPONDENCE"
            and not metadata.get("organization")
        ):
            mentions = extract_correspondence_organization_mentions(page_texts)
            if mentions:
                # Organization holds contracting parties; correspondence names
                # organizations in other roles, kept separately as evidence.
                metadata["organization_mentions"] = mentions
                metadata["field_evidence"]["organization"] = {
                    "value": None,
                    "page": mentions[0]["page"],
                    "snippet": mentions[0]["snippet"],
                    "status": metadata["field_review_statuses"].get("Organization", "NOT_FOUND"),
                    "extraction_method": "correspondence_organization_mentions",
                    "note": (
                        "Correspondence names no contracting parties; organizations "
                        "mentioned are listed in organization_mentions with their roles "
                        "and are not promoted to Organization."
                    ),
                    "item_evidence": {
                        f"{mention['name']} ({mention['role']})": {
                            "snippet": mention["snippet"], "page": mention["page"],
                        }
                        for mention in mentions
                    },
                }
        metadata["territory_assignments"] = extract_territory_assignments(
            page_texts, metadata
        )
        obligation_pages = page_texts if page_texts is not None else [{
            "page": None,
            "text": text,
        }]
        metadata["obligation"] = extract_obligations(
            obligation_pages, metadata.get("organization")
        )
        metadata["obligation_review_status"] = (
            "REVIEW_REQUIRED" if metadata["obligation"] else "NOT_FOUND"
        )
        if metadata["obligation"]:
            first = metadata["obligation"][0]
            metadata["field_evidence"]["obligation"] = {
                "value": metadata["obligation"],
                "page": first["page"],
                "snippet": first["source_clause"],
                "extraction_method": "deterministic_operative_clause_rules",
                "item_evidence": {
                    str(item): {
                        "snippet": item["source_clause"],
                        "page": item["page"],
                    }
                    for item in metadata["obligation"]
                },
            }
        metadata["field_review_statuses"]["Obligation"] = (
            metadata["obligation_review_status"]
        )
        metadata = apply_signature_date_evidence(
            metadata,
            signature_date_candidates,
        )
        if signature_date_review_pages:
            metadata["signature_date_review_pages"] = signature_date_review_pages
        if (
            not metadata.get("effective_date")
            and not metadata.get("effective_date_candidates")
        ):
            signature_page = next((
                page for page in page_texts or []
                if re.search(
                    r"\bDOCUMENT\s+APPROVAL\s*/\s*SIGNATURES\b",
                    page.get("text", ""),
                    re.I,
                )
                and len(re.findall(r"\bDate\b", page.get("text", ""), re.I)) >= 2
            ), None)
            if signature_page:
                page_text = _normalize_evidence_text(signature_page["text"])
                match = re.search(
                    r"\bDOCUMENT\s+APPROVAL\s*/\s*SIGNATURES\b",
                    page_text,
                    re.I,
                )
                metadata["field_evidence"]["effective_date"] = {
                    "value": None,
                    "page": signature_page["page"],
                    "snippet": page_text[match.start():match.start() + 300],
                    "status": "REVIEW_REQUIRED",
                    "extraction_method": "unreadable_signature_date_review",
                    "item_evidence": {},
                }
                metadata["effective_date_status"] = "REVIEW_REQUIRED"
                metadata["field_review_statuses"]["Effective Date"] = "REVIEW_REQUIRED"
        signature_defined_effective_date = bool(re.search(
            r"\b(?:dated\s+as\s+of|effective\s+(?:as\s+of|on))\s+"
            r"the\s+latest\s+signature\s+date\b",
            text,
            re.I,
        ))
        if not metadata.get("effective_date") and signature_defined_effective_date:
            snippet, page = _find_evidence(
                text, ["latest signature date"], page_texts
            )
            metadata["field_evidence"]["effective_date"] = {
                "value": None,
                "page": page,
                "snippet": snippet,
                "status": "REVIEW_REQUIRED",
                "extraction_method": "signature_dependent_effective_date_clause",
                "item_evidence": {},
            }
            metadata["effective_date_status"] = "REVIEW_REQUIRED"
            metadata["field_review_statuses"]["Effective Date"] = "REVIEW_REQUIRED"
        if (
            not metadata.get("effective_date")
            and metadata.get("effective_date_status") == "REVIEW_REQUIRED"
            and signature_date_review_pages
            and not signature_date_candidates
        ):
            metadata["effective_date"] = None
            metadata["effective_date_review_reason"] = "UNREADABLE_SIGNATURE_DATE"
            metadata["effective_date_definition"] = (
                "LATEST_SIGNATURE_DATE" if signature_defined_effective_date
                else "SIGNATURE_DEFINITION_NOT_DETECTED"
            )
            evidence = metadata["field_evidence"].get("effective_date")
            if isinstance(evidence, dict):
                evidence["review_reason"] = "UNREADABLE_SIGNATURE_DATE"
        result['metadata'] = metadata
        try:
            # Reference-list annotations only; extracted values and statuses are unchanged.
            from src.reference.reference_matching import apply_reference_matching
            metadata['reference_matching'] = apply_reference_matching(metadata, text, page_texts)
        except Exception as exc:
            metadata['reference_matching'] = {'error': f'{type(exc).__name__}: {exc}'[:300], 'fields': {}}
        result['document_type'] = metadata.get('document_type')
        candidates, status = template_candidates(text, result['document_type'], repository)
        result['template_candidates'] = candidates
        result['template_status'] = status

        result['status'] = 'PROCESSED'
    except Exception as exc:
        result.update(status='ERROR', reason=f'{type(exc).__name__}: {exc}')
    return result


def cell(value):
    if value is None:
        return ''
    if isinstance(value, list):
        return '; '.join(str(x) for x in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def save_results(results):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with (OUTPUT / 'extraction_results.json').open('w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    columns = [
        'file_name', 'status', 'reason', 'text_length', 'document_type',
        'template', 'template_status', 'top_template_candidate', 'top_candidate_score',
        'agreement_title', 'effective_date', 'effective_date_status', 'version',
        'effective_date_original', 'effective_date_candidates',
        'organization', 'products', 'protocol',
        'protocol_candidates',
        'country_territory', 'territory',
        'third_party_type', 'third_party_category', 'therapeutic_area',
        'service_line_category', 'main_business_agreement', 'nature_of_relationship',
        'third_party_type_candidates', 'third_party_category_candidates',
        'therapeutic_area_candidates', 'service_line_category_candidates',
        'business_mapping_status', 'relationship_candidates', 'relationship_review_status',
        'territory_candidates', 'territory_review_status', 'territory_source',
        'main_business_agreement_candidates',
        'product_review_status', 'product_source', 'additional_product_identifiers',
        'field_evidence', 'field_review_statuses', 'source_document'
    ]
    with (OUTPUT / 'extraction_results.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for result in results:
            metadata = result.get('metadata') or {}
            top = (result.get('template_candidates') or [{}])[0]
            row = {key: result.get(key) for key in columns}
            row['top_template_candidate'] = top.get('template')
            row['top_candidate_score'] = top.get('score')
            row['country_territory'] = metadata.get('territory')
            for key in columns:
                if key in metadata:
                    row[key] = metadata[key]
            writer.writerow({key: cell(row.get(key)) for key in columns})

    save_review_queue(results)
    save_coverage_report(results)
    save_signature_date_manual_review(results)


def save_signature_date_manual_review(results, path=None):
    path = path or OUTPUT / 'signature_date_manual_review.csv'
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        'filename', 'page_number', 'organization', 'extracted_date',
        'status', 'review_reason', 'evidence_text',
    ]
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for result in results:
            metadata = result.get('metadata') or {}
            for item in metadata.get('signature_date_candidates') or []:
                normalized = item.get('normalized_candidates') or []
                writer.writerow({
                    'filename': result.get('file_name'),
                    'page_number': item.get('page'),
                    'organization': item.get('party') or 'UNRESOLVED',
                    'extracted_date': (
                        f"{item.get('original_text')} ({'; '.join(normalized)})"
                    ),
                    'status': item.get('extraction_status', 'REVIEW_REQUIRED'),
                    'review_reason': 'SIGNATURE_DATE_CANDIDATE_REQUIRES_REVIEW',
                    'evidence_text': item.get('snippet', ''),
                })
            for item in metadata.get('signature_date_review_pages') or []:
                writer.writerow({
                    'filename': result.get('file_name'),
                    'page_number': item.get('page'),
                    'organization': (
                        '; '.join(item.get('signatory_parties') or []) or 'UNRESOLVED'
                    ),
                    'extracted_date': '',
                    'status': item.get('extraction_status', 'REVIEW_REQUIRED'),
                    'review_reason': item.get('reason', 'UNREADABLE_SIGNATURE_DATE'),
                    'evidence_text': (
                        f"{item.get('date_labels')} date label(s); OCR: "
                        f"{item.get('ocr_evidence') or item.get('snippet', '')}"
                    ),
                })
    return path


def save_review_queue(results):
    fields = (
        ("Type of Document", "document_type", "document_type_candidates",
         "document_type_review_status", "REVIEW_REQUIRED"),
        ("Third Party Type", "third_party_type", "third_party_type_candidates",
         "third_party_type_mapping_status", "PENDING_APPROVED_MAPPING"),
        ("Third Party Category", "third_party_category", "third_party_category_candidates",
         "third_party_category_mapping_status", "PENDING_APPROVED_MAPPING"),
        ("Country/Territory", "territory", "territory_candidates",
         "territory_review_status", "REVIEW_REQUIRED"),
        ("Nature of Relationship", "nature_of_relationship", "relationship_candidates",
         "relationship_review_status", "REVIEW_REQUIRED"),
        ("Therapeutic Area", "therapeutic_area", "therapeutic_area_candidates",
         "therapeutic_area_mapping_status", "PENDING_APPROVED_MAPPING"),
        ("Service Line Category", "service_line_category", "service_line_category_candidates",
         "service_line_category_mapping_status", "PENDING_APPROVED_MAPPING"),
        ("Effective Date", "effective_date", "effective_date_candidates",
         "effective_date_status", "REVIEW_REQUIRED"),
        ("Protocol", "protocol", "protocol_candidates",
         "protocol_review_status", "REVIEW_REQUIRED"),
        ("Products", "products", "additional_product_identifiers",
         "product_review_status", "REVIEW_REQUIRED"),
        ("Organization", "organization", None, "organization_review_status", None),
        ("Main Business Agreement", "main_business_agreement",
         "main_business_agreement_candidates",
         "main_business_agreement_review_status", None),
    )
    with (OUTPUT / 'metadata_review_queue.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            'File Name', 'Metadata Field', 'Extracted Value', 'Candidate Value',
            'Review Reason', 'Evidence', 'Page Number', 'Priority',
        ])
        writer.writeheader()
        for result in results:
            metadata = result.get('metadata') or {}
            evidence = metadata.get('field_evidence') or {}
            for field_name, final_key, candidate_key, status_key, trigger in fields:
                final_value = metadata.get(final_key)
                candidate_value = metadata.get(candidate_key)
                status = metadata.get(status_key) if status_key else None
                should_review = (
                    (trigger is not None and status == trigger)
                    or status == "REVIEW_REQUIRED"
                    or (
                        trigger is None
                        and not final_value
                        and status != "NOT_APPLICABLE"
                    )
                )
                if not should_review:
                    continue
                candidate_values = (
                    candidate_value
                    if isinstance(candidate_value, list)
                    else [candidate_value]
                    if candidate_value not in (None, "", [])
                    else []
                )
                final_values = (
                    final_value
                    if isinstance(final_value, list)
                    else [final_value]
                    if final_value not in (None, "", [])
                    else []
                )
                if not candidate_values and not final_values:
                    continue

                evidence_key = candidate_key if candidate_values and candidate_key else final_key
                evidence_item = (
                    evidence.get(evidence_key)
                    or evidence.get(final_key)
                    or evidence.get(candidate_key)
                    or {}
                )
                item_evidence = evidence_item.get('item_evidence') or {}
                if candidate_values:
                    final_display = (
                        cell(final_value)
                        if final_value not in (None, "", [])
                        else None
                    )
                    reviewed_values = []
                    for value in candidate_values:
                        item = item_evidence.get(str(value), {})
                        if (
                            not item.get('snippet')
                            and value in final_values
                            and final_key in evidence
                        ):
                            item = (
                                evidence[final_key].get('item_evidence') or {}
                            ).get(str(value), {})
                        reviewed_values.append((final_display, value, item))
                else:
                    final_item_evidence = item_evidence
                    reviewed_values = [
                        (
                            value,
                            value,
                            final_item_evidence.get(str(value), {}),
                        )
                        for value in final_values
                    ]

                for extracted, candidate, item in reviewed_values:
                    writer.writerow({
                        'File Name': result.get('file_name'),
                        'Metadata Field': field_name,
                        'Extracted Value': cell(extracted),
                        'Candidate Value': cell(candidate),
                        'Review Reason': status or 'NOT_FOUND',
                        'Evidence': item.get('snippet') or '',
                        'Page Number': item.get('page') or '',
                        'Priority': 'HIGH' if status == 'REVIEW_REQUIRED' else 'NORMAL',
                    })


def save_coverage_report(results):
    field_specs = (
        ("Third Party Type", "third_party_type", "third_party_type_candidates"),
        ("Third Party Category", "third_party_category",
         "third_party_category_candidates"),
        ("Country/Territory", "territory", "territory_candidates"),
        ("Nature of Relationship", "nature_of_relationship",
         "relationship_candidates"),
        ("Therapeutic Area", "therapeutic_area", "therapeutic_area_candidates"),
        ("Service Line Category", "service_line_category",
         "service_line_category_candidates"),
        ("Type of Document", "document_type", "document_type_candidates"),
        ("Main Business Agreement", "main_business_agreement", None),
        ("Organization", "organization", None),
        ("Protocol", "protocol", "protocol_candidates"),
        ("Effective Date", "effective_date", "effective_date_candidates"),
        ("Products", "products", "additional_product_identifiers"),
    )
    with (OUTPUT / 'metadata_coverage_report.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            'Metadata Field', 'Total Documents', 'Extracted', 'Candidate Only',
            'Review Required', 'Not Found', 'Not Applicable', 'Pending Mapping', 'Errors',
        ])
        writer.writeheader()
        for field_name, key, candidate_key in field_specs:
            counts = {
                'Extracted': 0, 'Candidate Only': 0, 'Review Required': 0,
                'Not Found': 0, 'Not Applicable': 0, 'Pending Mapping': 0, 'Errors': 0,
            }
            for result in results:
                metadata = result.get('metadata') or {}
                if result.get('status') == 'ERROR':
                    counts['Errors'] += 1
                    continue
                value = metadata.get(key)
                candidate_value = metadata.get(candidate_key) if candidate_key else None
                status = (metadata.get("field_review_statuses") or {}).get(
                    field_name
                )
                if status == "REVIEW_REQUIRED":
                    counts['Review Required'] += 1
                elif status == "NOT_FOUND":
                    counts['Not Found'] += 1
                elif status == "NOT_APPLICABLE":
                    counts['Not Applicable'] += 1
                elif status == "PENDING_APPROVED_MAPPING":
                    counts['Pending Mapping'] += 1
                elif status == "EXTRACTED" or value not in (None, "", []):
                    counts['Extracted'] += 1
                elif candidate_value not in (None, "", []):
                    counts['Candidate Only'] += 1
                else:
                    counts['Not Found'] += 1
            writer.writerow({
                'Metadata Field': field_name,
                'Total Documents': len(results),
                **counts,
            })


def process_documents():
    started = time.monotonic()
    if not DOCUMENTS.is_dir():
        raise SystemExit(f'Missing documents folder: {DOCUMENTS.resolve()}')
    current_csv = OUTPUT / 'extraction_results.csv'
    previous_csv = OUTPUT / 'extraction_results.previous.csv'
    if current_csv.is_file():
        try:
            OUTPUT.mkdir(parents=True, exist_ok=True)
            previous_csv.write_bytes(current_csv.read_bytes())
        except OSError:
            pass
    repository = None
    if REPOSITORY.is_file():
        try:
            with REPOSITORY.open(encoding='utf-8') as f:
                repository = json.load(f)
            if not isinstance(repository, list):
                raise ValueError('Repository is not a list')
        except (OSError, ValueError) as exc:
            print(f'Warning: template repository unavailable: {exc}')
            repository = None
    else:
        print('Warning: template repository missing; metadata processing will continue.')
    files = sorted((p for p in DOCUMENTS.iterdir()
                    if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS),
                   key=lambda p: p.name.lower())
    print(f'Found {len(files)} PDF/DOCX files')
    results = []
    for index, path in enumerate(files, 1):
        result = process_document(path, repository)
        results.append(result)
        print(f"[{index}/{len(files)}] {result['status']}: {path.name}"
              + (f" ({result['reason']})" if result['reason'] else ''))
    save_results(results)
    elapsed = time.monotonic() - started
    counts = {status: sum(x['status'] == status for x in results)
              for status in ('PROCESSED', 'SKIPPED', 'ERROR')}
    with (OUTPUT / 'processing_summary.txt').open('w', encoding='utf-8') as handle:
        handle.write('PVA LOCAL DOCUMENT PROCESSING SUMMARY\n')
        handle.write('=' * 72 + '\n')
        handle.write(f'Total documents discovered: {len(files)}\n')
        handle.write(f'Successfully processed: {counts["PROCESSED"]}\n')
        handle.write(f'Skipped: {counts["SKIPPED"]}\n')
        handle.write(f'Errors: {counts["ERROR"]}\n')
        handle.write(f'Processing time: {elapsed:.2f} seconds\n\n')
        handle.write('Metadata coverage summary:\n')
        coverage_path = OUTPUT / 'metadata_coverage_report.csv'
        if coverage_path.is_file():
            with coverage_path.open(encoding='utf-8-sig', newline='') as coverage:
                for row in csv.DictReader(coverage):
                    handle.write(
                        f"- {row['Metadata Field']}: "
                        f"extracted={row['Extracted']}, "
                        f"review_required={row['Review Required']}, "
                        f"not_found={row['Not Found']}, "
                        f"not_applicable={row['Not Applicable']}, "
                        f"pending_mapping={row['Pending Mapping']}, "
                        f"errors={row['Errors']}\n"
                    )
        handle.write('\nRegression comparison:\n')
        handle.write("- Compare with the versioned baseline selected for this validation run.\n")
        handle.write("- The bulk processor does not infer a baseline from archived output files.\n")
        handle.write('\nOutstanding limitations:\n')
        handle.write("- Approved business-dropdown mappings are unavailable; classifications remain pending.\n")
        handle.write("- PDF and Windows OCR evidence retains its original page number where available.\n")
        handle.write("- Exact originating templates remain unverified.\n")
        handle.write("- Scanned pages use the existing Windows OCR fallback only where no embedded text is available.\n")
    print('\nBULK PROCESSING SUMMARY')
    for status in ('PROCESSED', 'SKIPPED', 'ERROR'):
        print(f"{status}: {sum(x['status'] == status for x in results)}")
    print('Saved: output/extraction_results.csv and output/extraction_results.json')
    print('Template candidates are unverified; exact template field remains empty.')


if __name__ == '__main__':
    process_documents()
