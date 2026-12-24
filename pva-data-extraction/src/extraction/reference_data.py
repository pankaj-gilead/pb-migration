"""Reference data used by business metadata extraction (config/reference_data/*.json).

- products.json     product catalog: brand, active ingredient, aliases, abbreviations, therapeutic area
- territories.json  SDEA country master (CountryID, flag, map code), searched countries, aliases and regions
- contract_locations.json  countries registered for each ContractID in the SDEA system
- contract_products.json   products registered for each ContractID in the SDEA system
- contract_classes.json    class (PVA / CTSRP) of each ContractID
- contract_master.json     contract master: organization, type, version, protocol, study, summary
- vocabularies.json provisional Third Party Type / Category / Nature of Relationship rules

Matching is longest-first with span consumption, so "emtricitabine/tenofovir disoproxil
fumarate" (Truvada) is not also reported as "tenofovir disoproxil fumarate" (Viread).
"""

import json
import re
from functools import lru_cache

from config import settings


def _load(name):
    path = settings.REFERENCE_DATA_FOLDER / name
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


_ACCENT_CLASSES = {
    "a": "aàáâãäåā", "c": "cçć", "e": "eèéêëē", "i": "iìíîïī", "n": "nñ", "o": "oòóôõöøō", "u": "uùúûüū",
    "y": "yýÿ", "s": "sš", "z": "zž",
}
_ACCENT_OF = {ch: base for base, chars in _ACCENT_CLASSES.items() for ch in chars}


def _letter_pattern(char):
    """'o' or 'ô' -> [oòóôõöøō...]: names match with or without accents (Côte/Cote, São/Sao, Curaço/Curacao).
    The class keeps the letter's case, so case-sensitive patterns ("AMB", "Chad") stay case-sensitive."""
    base = _ACCENT_OF.get(char.lower())
    if base is None:
        return re.escape(char)
    chars = _ACCENT_CLASSES[base]
    return "[" + (chars.upper() if char.isupper() else chars) + "]"


def phrase_pattern(phrase):
    """Whole-phrase pattern tolerant of spacing around '/', of optional hyphens ("GS-7977", "GS 7977",
    "GS7977", "Guinea Bissau"), of line breaks and of accents. Text is expected to be normalized by
    src.utils.text_normalize (no ®/™, superscripts or typographic dashes)."""
    parts = re.split(r"(\s+|/|-)", phrase.strip())
    pattern = ""
    for part in parts:
        if not part:
            continue
        if part.isspace():
            pattern += r"[\s\-]+"
        elif part == "/":
            pattern += r"\s*/\s*"
        elif part == "-":
            pattern += r"[\s\-]*"
        else:
            pattern += "".join(_letter_pattern(c) for c in part)
    return r"(?<![A-Za-z0-9])" + pattern + r"(?![A-Za-z0-9])"


@lru_cache(maxsize=1)
def product_matchers():
    """[(compiled pattern, product entry, kind, length)] longest phrase first."""
    matchers = []
    for product in _load("products.json")["products"]:
        names = [] if product["brand"].casefold() == product["ingredient"].casefold() else [("brand", product["brand"])]
        names += [("alias", a) for a in product.get("aliases", [])]
        names.append(("ingredient", product["ingredient"]))
        for kind, name in names:
            matchers.append((re.compile(phrase_pattern(name), re.IGNORECASE), product, kind, len(name)))
        for abbreviation in product.get("abbreviations", []):
            # Single abbreviations are case-sensitive ("TDF", not "tdf"); combination codes ("FTC/TDF")
            # and longer codes ("axi-cel") are distinctive enough to match in any case.
            flags = re.IGNORECASE if "/" in abbreviation or len(abbreviation) >= 6 else 0
            matchers.append((re.compile(phrase_pattern(abbreviation), flags), product, "abbreviation",
                             len(abbreviation)))
    matchers.sort(key=lambda m: -m[3])
    return matchers


@lru_cache(maxsize=1)
def therapeutic_area_keywords():
    """[(therapeutic area, compiled keyword pattern)] from products.json."""
    data = _load("products.json").get("therapeutic_area_keywords", {})
    return [(area, re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(words) + r")(?![A-Za-z0-9])",
                              re.IGNORECASE if area != "HIV" else 0)) for area, words in data.items()]


def _claim(spans, start, end):
    if any(start < e and s < end for s, e in spans):
        return False
    spans.append((start, end))
    return True


def find_products(text, kinds=("brand", "alias", "ingredient", "abbreviation")):
    """Products mentioned in text, in order of first mention.

    Returns [{"value", "brand", "ingredient", "therapeutic_area", "kind", "start", "end"}].
    value is the brand when a brand/alias is mentioned, otherwise the active ingredient
    (e.g. a generic licensee's tenofovir disoproxil fumarate).
    """
    spans, found = [], {}
    for pattern, product, kind, _ in product_matchers():
        if kind not in kinds:
            continue
        for match in pattern.finditer(text or ""):
            if not _claim(spans, match.start(), match.end()):
                continue
            key = product["brand"]
            entry = found.get(key)
            value = product["brand"] if kind in ("brand", "alias") else product["ingredient"]
            if entry is None:
                found[key] = {"value": value, "brand": product["brand"], "ingredient": product["ingredient"],
                              "therapeutic_area": product.get("therapeutic_area"), "code": product.get("code"),
                              "master_name": product.get("master_name"), "product_id": product.get("product_id"),
                              "catalog_source": product.get("source"),
                              "kind": kind, "start": match.start(), "end": match.end()}
            else:
                if kind in ("brand", "alias") and entry["kind"] not in ("brand", "alias"):
                    entry.update(value=value, kind=kind)
                if match.start() < entry["start"]:
                    entry.update(start=match.start(), end=match.end())
    # A single ingredient listed as a component of a found combination ("bictegravir, emtricitabine,
    # tenofovir alafenamide" next to Biktarvy) is part of that product, not a separate product.
    entries = list(found.values())
    combos = [e["ingredient"].casefold().split("/") for e in entries if "/" in e["ingredient"]]
    entries = [e for e in entries if e["kind"] in ("brand", "alias") or "/" in e["ingredient"]
               or not any(e["ingredient"].casefold() in parts for parts in combos)]
    # A bare ingredient ("lenacapavir", "amphotericin B") next to a brand whose active ingredient
    # contains it (Yeytuo, AmBisome) describes that brand.
    branded = [e["ingredient"].casefold() for e in entries if e["kind"] in ("brand", "alias")]
    entries = [e for e in entries if e["kind"] in ("brand", "alias")
               or not any(e["ingredient"].casefold() in ingredient for ingredient in branded)]
    return sorted(entries, key=lambda e: e["start"])


def product_display(value):
    """SDEA product-master name of an extracted product: 'Biktarvy' -> 'Biktarvy (BIC/FTC/TAF)',
    'Viread' -> 'Viread'. A generic name (no brand mentioned) keeps the catalog form 'ingredient (code)'.
    Values not in the catalog are returned unchanged."""
    found = find_products(str(value or ""))
    if len(found) != 1:
        return str(value or "")
    entry = found[0]
    if entry["kind"] in ("brand", "alias") and entry.get("master_name"):
        return entry["master_name"]
    name = entry["brand"] if entry["kind"] in ("brand", "alias") else entry["value"]
    return f"{name} ({entry['code']})" if entry.get("code") and entry["code"] != name else name


def product_keys(text):
    """Catalog products named in a product list ('Ambisome (AMB), Viread, Biktarvy (BIC/FTC/TAF)'),
    as brand names; used to compare extracted products with the SDEA system / register."""
    return [entry["brand"] for entry in find_products(str(text or ""))]


def _cased_pattern(phrase):
    """Title Case or UPPER CASE only: 'Chad'/'CHAD' is the country, 'chad' is not."""
    return re.compile(r"(?:" + phrase_pattern(phrase) + r"|" + phrase_pattern(phrase.upper()) + r")")


@lru_cache(maxsize=1)
def territory_matchers():
    """[(compiled pattern, canonical name, 'country' | 'region' | 'ignore', length)] longest phrase first."""
    data = _load("territories.json")
    case_sensitive = {name.casefold() for name in data.get("case_sensitive", [])}
    matchers = [(name, name) for name in data["countries"]]
    matchers += [(alias, canonical) for alias, canonical in data.get("aliases", {}).items()]
    region_matchers = [(phrase, region) for region, phrases in data.get("regions", {}).items() for phrase in phrases]
    compiled = []
    for phrase, canonical in matchers:
        if phrase.casefold() in case_sensitive:
            pattern = _cased_pattern(phrase)
        else:
            # Short upper-case aliases (UK, USA, UAE) are matched case-sensitively.
            flags = 0 if phrase.replace(".", "").isupper() and len(phrase) <= 6 else re.IGNORECASE
            pattern = re.compile(phrase_pattern(phrase), flags)
        compiled.append((pattern, canonical, "country", len(phrase)))
    for phrase, region in region_matchers:
        if phrase.casefold() in case_sensitive:
            pattern = _cased_pattern(phrase)
        else:
            pattern = re.compile(phrase_pattern(phrase), 0 if phrase.isupper() else re.IGNORECASE)
        compiled.append((pattern, region, "region", len(phrase)))
    # Phrases such as "New Jersey" claim their span first so "Jersey" is not reported.
    for phrase in data.get("not_territories", []):
        compiled.append((re.compile(phrase_pattern(phrase), re.IGNORECASE), None, "ignore", len(phrase)))
    compiled.sort(key=lambda m: -m[3])
    return compiled


@lru_cache(maxsize=1)
def _country_index():
    data = _load("territories.json")
    index = {}
    for entry in data.get("country_master", []):
        index.setdefault(entry["name"].casefold(), entry["canonical"])
    for alias, canonical in data.get("aliases", {}).items():
        index.setdefault(alias.casefold(), canonical)
    for name in data["countries"]:
        index.setdefault(name.casefold(), name)
    for region in data.get("regions", {}):
        index.setdefault(region.casefold(), region)
    return index


@lru_cache(maxsize=1)
def _contract_classes():
    path = settings.REFERENCE_DATA_FOLDER / "contract_classes.json"
    if not path.exists():
        return {}
    return _load("contract_classes.json").get("contracts", {})


def contract_class(contract_id, register_classtype=None):
    """'PVA' or 'CTSRP': the register's Classtype when present, else the SDEA system ContractID -> ClassID."""
    value = str(register_classtype or "").strip().upper()
    if value in ("PVA", "CTSRP"):
        return value
    key = re.sub(r"\.0$", "", str(contract_id or "").strip())
    return _contract_classes().get(key)


@lru_cache(maxsize=1)
def _catalog():
    return _load("products.json")["products"]


@lru_cache(maxsize=None)
def _molecule_of_brand(brand):
    product = next((p for p in _catalog() if p["brand"] == brand), None)
    if product is None:
        return brand.casefold()
    ingredient = re.sub(r"\([^)]*\)", "", product["ingredient"].casefold())
    ingredient = re.sub(r"\b(?:liposomal|liposome|for injection|sodium|fumarate|phosphate|dipivoxil)\b", "", ingredient)
    parts = sorted({re.sub(r"\s+", " ", p).strip() for p in ingredient.split("/") if p.strip()})
    return "/".join(parts) or brand.casefold()


def product_molecule(brand):
    """Molecule key of a catalog product: brands, development codes and generic names of the same
    active ingredient(s) share it (Veklury = Remdesivir (GS-5734) = 'remdesivir';
    Sunlenca = Yeztugo = Lenacapavir (GS-6207) = 'lenacapavir')."""
    return _molecule_of_brand(brand)


def molecule_keys(text):
    """Molecule keys of the products named in a product list or text."""
    return {product_molecule(entry["brand"]) for entry in find_products(str(text or ""))}


def brands_with_molecules(molecules):
    """Every catalog brand whose molecule key is in `molecules`."""
    return {p["brand"] for p in _catalog() if product_molecule(p["brand"]) in molecules}


@lru_cache(maxsize=1)
def _contract_master():
    path = settings.REFERENCE_DATA_FOLDER / "contract_master.json"
    if not path.exists():
        return {}
    return _load("contract_master.json").get("contracts", {})


def contract_info(contract_id):
    """SDEA system values of a contract (organization, type name, current version, protocol, study title,
    summary, active flag) from contract_master.json, or {}."""
    key = re.sub(r"\.0$", "", str(contract_id or "").strip())
    return _contract_master().get(key, {})


def flexible_name(name):
    """'Clin Star' -> matches 'ClinStar', 'CLIN-STAR', 'Clin. Star'."""
    tokens = re.findall(r"[A-Za-z0-9]+", name)
    if not tokens:
        return None
    body = r"[\s\.\-,&'()]*".join("".join(_letter_pattern(c) for c in t) for t in tokens)
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.IGNORECASE)


def organization_variants(name):
    """Searchable forms of a registered organization name: the full name, each '/'-separated name
    ('Astellas Pharma/Fujisawa'), the name without a parenthesis and the parenthesised former name
    ('DCH Auriga (Thailand) (F.K.A. LF Asia Thailand)')."""
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    variants = [name]
    variants += [p for p in re.split(r"\s*/\s*", name) if p]
    variants.append(re.sub(r"\([^)]*\)", "", name))
    variants += [re.sub(r"(?i)^(?:f\.?k\.?a\.?|formerly|prev\.?)\s*", "", p) for p in re.findall(r"\(([^)]*)\)", name)]
    out = []
    for v in variants:
        v = v.strip(" .,-")
        if len(re.sub(r"[^A-Za-z0-9]", "", v)) >= 3 and v not in out and v.lower() not in ("thailand", "uk", "usa"):
            out.append(v)
    return out


def find_organization(text, name):
    """First mention of a registered organization (any variant) in text: (start, end) or None."""
    best = None
    for variant in organization_variants(name):
        pattern = flexible_name(variant)
        match = pattern.search(text or "") if pattern else None
        if match is not None and (best is None or match.start() < best.start()):
            best = match
    return (best.start(), best.end()) if best is not None else None


def _protocol_pattern(protocol):
    """'GS-US-334-04110' -> matches 'GS-US-334-4110', 'GS US 334 04110', 'gs-us-334-04110'."""
    groups = re.findall(r"[A-Za-z]+|\d+", protocol)
    if len(groups) < 2 and not (groups and len(groups[0]) >= 5):
        return None
    parts = [("0*" + (g.lstrip("0") or "0")) if g.isdigit() else re.escape(g) for g in groups]
    return re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-_./]*".join(parts) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def registered_protocols(value):
    """Protocol numbers of a register value ('EA-US-205-0111 & EA-US-205-0122')."""
    parts = re.split(r"\s*(?:&|,|;|\band\b|\s/\s)\s*", str(value or ""))
    return [p.strip() for p in parts if re.search(r"\d", p or "")]


def find_protocol(text, protocol):
    """First mention of a registered protocol number in text (tolerant pattern): (start, end) or None."""
    pattern = _protocol_pattern(protocol)
    match = pattern.search(text or "") if pattern else None
    return (match.start(), match.end()) if match else None


@lru_cache(maxsize=1)
def _contract_products():
    path = settings.REFERENCE_DATA_FOLDER / "contract_products.json"
    if not path.exists():
        return {}
    return _load("contract_products.json").get("contracts", {})


def contract_products(contract_id):
    """Products registered for a contract in the SDEA system (ContractProduct):
    [{"product_id", "name" (master name), "products" (catalog brands the master row names)}]."""
    key = re.sub(r"\.0$", "", str(contract_id or "").strip())
    return _contract_products().get(key, [])


def search_products(text, brands):
    """Catalog products of `brands` named in text (brand, alias, ingredient or code), first mention:
    {brand: find_products entry}. Overlapping mentions are resolved as in find_products
    (Truvada's "emtricitabine/tenofovir disoproxil fumarate" is not also Viread)."""
    wanted = set(brands)
    return {entry["brand"]: entry for entry in find_products(text or "") if entry["brand"] in wanted}


@lru_cache(maxsize=1)
def _contract_locations():
    path = settings.REFERENCE_DATA_FOLDER / "contract_locations.json"
    if not path.exists():
        return {}
    return _load("contract_locations.json").get("contracts", {})


def contract_countries(contract_id):
    """Countries registered for a contract in the SDEA system (ContractLocation), master spelling.
    Regions/groupings ("Multiple Countries", "Asia", "European Union") are returned separately."""
    key = re.sub(r"\.0$", "", str(contract_id or "").strip())
    items = _contract_locations().get(key, [])
    countries = [i["name"] for i in items if i.get("kind") != "region"]
    regions = [i["name"] for i in items if i.get("kind") == "region"]
    return countries, regions


def search_countries(text, names):
    """Where each of `names` (master spelling) is mentioned in text, via its name or any alias.

    Returns {name: [(start, end), ...]} for the names found; company-name mentions are skipped.
    """
    wanted = {canonical_country(n) for n in names}
    found = {}
    for canonical, _, start, end in find_territory_occurrences(text, include_regions=True):
        if canonical in wanted:
            found.setdefault(canonical, []).append((start, end))
    return found


def country_phrases():
    """[(phrase, canonical)] for every searched country name and alias, longest first."""
    data = _load("territories.json")
    phrases = [(name, name) for name in data["countries"]] + list(data.get("aliases", {}).items())
    return sorted(phrases, key=lambda p: -len(p[0]))


def canonical_country(name):
    """Master-list spelling of a country/region name ('Vietnam' -> 'Viet Nam'); unknown names unchanged."""
    text = re.sub(r"\s+", " ", str(name or "")).strip()
    return _country_index().get(text.casefold(), text)


@lru_cache(maxsize=1)
def country_master():
    """{canonical name: master entry (country_id, flag_image, map_code, ...)} from the SDEA country list."""
    entries = {}
    for entry in _load("territories.json").get("country_master", []):
        if entry["name"] == entry["canonical"]:
            entries.setdefault(entry["canonical"], entry)
    return entries


def find_territories(text, include_regions=True):
    """Countries/regions in text, in order of first mention: [(canonical, kind, start, end)]."""
    occurrences = find_territory_occurrences(text, include_regions)
    found = {}
    for canonical, kind, start, end in occurrences:
        found.setdefault(canonical, (canonical, kind, start, end))
    return sorted(found.values(), key=lambda t: t[2])


_COMPANY_SUFFIX = re.compile(
    r"^[\s\-,.]*(?:[A-Z][\w&\-]*\s+){0,2}?(?:Holdings?|Pte|Ltd|Limited|Inc|GmbH|Pharma\w*|Healthcare|Group|"
    r"Corporation|Company|LLC|plc|S\.?A\.?|AG|B\.?V\.?|JSC|Pty|K\.?K\.?|Co\.)\b")


def find_territory_occurrences(text, include_regions=True):
    """Every country/region mention: [(canonical, kind, start, end)] in text order.

    Mentions that are part of a company name ("A. Menarini Asia-Pacific Holdings Pte. Ltd.",
    "Delta Pharma Botswana Pty") are not territories and are skipped.
    """
    spans, found = [], []
    text = text or ""
    for pattern, canonical, kind, _ in territory_matchers():
        if kind == "region" and not include_regions:
            continue
        for match in pattern.finditer(text):
            if not _claim(spans, match.start(), match.end()) or kind == "ignore":
                continue
            if _COMPANY_SUFFIX.match(text[match.end():match.end() + 40]):
                continue
            found.append((canonical, kind, match.start(), match.end()))
    return sorted(found, key=lambda t: t[2])


@lru_cache(maxsize=1)
def vocabularies():
    """Third Party Type / Category / Nature of Relationship rules from vocabularies.json."""
    data = _load("vocabularies.json")
    compiled = {"status": data.get("status", "provisional"),
                "third_party_category": data.get("third_party_category", {})}
    for name in ("third_party_type", "nature_of_relationship"):
        compiled[name] = [(rule["value"], [re.compile(p, re.IGNORECASE) for p in rule["patterns"]])
                          for rule in data.get(name, [])]
    return compiled


def first_rule_match(rules, sources):
    """First (value, source_name, match) where a rule pattern matches one of the (name, text) sources."""
    for value, patterns in rules:
        for source_name, text in sources:
            if not text:
                continue
            for pattern in patterns:
                match = pattern.search(text)
                if match:
                    return value, source_name, match
    return None, None, None
