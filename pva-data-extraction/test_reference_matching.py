"""Reference-list loading and matching (Protocol, Products, Country/Territory).

Run: python -m unittest test_reference_matching -v
"""
import json
import tempfile
import unittest
from pathlib import Path, PurePath
from unittest import mock

from src.reference import reference_data as rd
from src.reference import reference_matching as rm

ROOT = Path(__file__).resolve().parent


def write_lists(folder, protocol, products, countries, bom=False):
    prefix = "\ufeff" if bom else ""
    for name, lines in (("protocol.txt", protocol), ("products.txt", products), ("countries.txt", countries)):
        (Path(folder) / name).write_bytes((prefix + "\r\n".join(lines) + "\r\n").encode("utf-8"))


class FixtureReferences(unittest.TestCase):
    """Small reference lists in a temporary folder."""

    PROTOCOL = ["ProtocolNumber", "GS-US-334-0110", "GS-US-334-0110", "", "   ", "GX-US-174-0196",
                "IMMU-132-13", "KT-US-473-0133", "AI444040 (BMS)", "GS-US-236-0103 & GS-US-216-0114",
                "GS-US-193-0101 (GS-9219)", "C0-US-164-0209", "GS-US-334-04110", "Multiple", "N/A",
                "Enter a proGS-US-573-6619tocol n", "Cyclophosphamide", "ARTEN, NEwArT & 1100.1486"]
    PRODUCTS = ["Product Name", "Viread", "Viread (TDF)", "Trodelvy", "Trodelvy (SG)", "Truvada (FTC/TDF)",
                "Biktarvy (BIC/FTC/TAF)", "GS-7977", "GS-9883 Bictegravir", "GS-9883 Bictegravir/F/TAF",
                "Abacavir/Lamivudine", "AVZO-021, Trodelvy (SG)", "Protocol MYR-202 with Viread (TDF)",
                "Famotidine, Hydrocortisone,", "Lyvdelzi", "Livdelzi (SEL)", "Ribavirin",
                "Rituximab, Bendamustine", "Yescarta, rituximab"]
    COUNTRIES = ["Country", "United States", "India", "Korea (South)", "Korea (North)", "Viet Nam",
                 "Hong Kong, Macau", "Burma (Myanmar)", "Eswatini", "Multiple Countries", "NA", "NA",
                 "Antigua and Barbuda", "Guinea, Papua New Guinea", "France"]

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        write_lists(self.folder.name, self.PROTOCOL, self.PRODUCTS, self.COUNTRIES, bom=True)
        rd._load_cached.cache_clear()
        rm._index_for.cache_clear()
        patcher = mock.patch.object(rd, "REFERENCE_FOLDER", Path(self.folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(rd._load_cached.cache_clear)
        self.addCleanup(rm._index_for.cache_clear)
        self.lists, self.missing = rd.load_references()
        self.index = rm.ReferenceIndex(self.lists)


class LoaderTests(FixtureReferences):
    def test_bom_header_blank_lines_and_duplicates(self):
        protocol = self.lists["protocol"]
        self.assertEqual(self.missing, [])
        self.assertEqual((protocol.encoding, protocol.header, protocol.blank_lines), ("utf-8-sig", "ProtocolNumber", 2))
        self.assertEqual(protocol.duplicates_removed, 1)
        entry = next(e for e in protocol.entries if e.value == "GS-US-334-0110")
        self.assertEqual(entry.occurrences, 2)
        self.assertEqual(self.lists["territory"].duplicates_removed, 1)  # NA repeated
        self.assertNotIn("", [e.value for e in protocol.entries])

    def test_protocol_entry_classification_keeps_and_flags_problem_entries(self):
        status = {e.value: (e.kind, e.status) for e in self.lists["protocol"].entries}
        self.assertEqual(status["Multiple"], ("PLACEHOLDER", "PLACEHOLDER"))
        self.assertEqual(status["N/A"], ("PLACEHOLDER", "PLACEHOLDER"))
        self.assertEqual(status["Enter a proGS-US-573-6619tocol n"][1], "MALFORMED")
        self.assertEqual(status["C0-US-164-0209"][1], "MALFORMED")
        self.assertEqual(status["GS-US-334-04110"][1], "MALFORMED")
        self.assertEqual(status["Cyclophosphamide"], ("NOT_A_PROTOCOL", "NOT_APPLICABLE"))
        self.assertEqual(status["ARTEN, NEwArT & 1100.1486"][1], "AMBIGUOUS")
        self.assertEqual(status["GS-US-236-0103 & GS-US-216-0114"], ("MULTIPLE_PROTOCOLS", "VALID"))
        described = next(e for e in self.lists["protocol"].entries if e.value == "GS-US-193-0101 (GS-9219)")
        self.assertEqual(described.parts[0], {"id": "GS-US-193-0101", "description": "GS-9219", "standard": True})

    def test_product_and_country_classification(self):
        products = {e.value: e for e in self.lists["products"].entries}
        self.assertEqual(products["Abacavir/Lamivudine"].kind, "COMBINATION")
        self.assertEqual(len(products["Abacavir/Lamivudine"].parts), 1)  # combination not split
        self.assertEqual(products["AVZO-021, Trodelvy (SG)"].kind, "MULTI_PRODUCT")
        self.assertEqual(products["Protocol MYR-202 with Viread (TDF)"].kind, "DESCRIPTION")
        self.assertEqual(products["Famotidine, Hydrocortisone,"].status, "MALFORMED")
        self.assertTrue(any("spelling variant" in i for i in products["Lyvdelzi"].issues))
        countries = {e.value: e for e in self.lists["territory"].entries}
        self.assertEqual(countries["NA"].status, "MISSING_MARKER")
        self.assertEqual([p["country"] for p in countries["Hong Kong, Macau"].parts], ["Hong Kong", "Macau"])
        self.assertEqual(countries["Antigua and Barbuda"].kind, "COUNTRY")  # "and" inside a name is not split

    def test_reference_files_are_only_read(self):
        before = {p.name: p.read_bytes() for p in Path(self.folder.name).iterdir()}
        rd._load_cached.cache_clear()
        rd.load_references()
        self.assertEqual(before, {p.name: p.read_bytes() for p in Path(self.folder.name).iterdir()})

    def test_missing_reference_file_is_reported(self):
        (Path(self.folder.name) / "products.txt").unlink()
        rd._load_cached.cache_clear()
        lists, missing = rd.load_references()
        self.assertEqual(missing, ["products.txt"])
        self.assertNotIn("products", lists)


class MatcherTests(FixtureReferences):
    def check(self, result, status, reference=None, match_type=None):
        self.assertEqual(result["status"], status, result)
        if reference is not None:
            self.assertEqual(result["reference_value"], reference)
        if match_type is not None:
            self.assertEqual(result["match_type"], match_type)

    def test_protocol_exact_normalized_and_malformed(self):
        self.check(self.index.match_protocol("GS-US-334-0110"), rm.MATCHED, "GS-US-334-0110", "EXACT")
        self.check(self.index.match_protocol("gs-us-334-0110"), rm.ALIAS, "GS-US-334-0110", "NORMALIZED")
        self.check(self.index.match_protocol("GS\u2013US\u2013334\u20130110"), rm.ALIAS, "GS-US-334-0110")
        self.check(self.index.match_protocol("GS US 334 0110"), rm.ALIAS, "GS-US-334-0110")
        self.check(self.index.match_protocol("IMMU-132-13"), rm.MATCHED)
        self.check(self.index.match_protocol("C0-US-164-0209"), rm.REVIEW, "C0-US-164-0209")
        self.check(self.index.match_protocol("Multiple"), rm.REVIEW, match_type="PLACEHOLDER")
        self.check(self.index.match_protocol("GS-US-999-0001"), rm.NOT_FOUND, match_type="NONE")

    def test_ambiguous_ocr_characters_are_flagged_not_corrected(self):
        result = self.index.match_protocol("A1444040")
        self.check(result, rm.REVIEW, match_type="OCR_VARIANT_SUSPECTED")
        self.assertIsNone(result["reference_value"])
        self.assertEqual(result["possible_references"], ["AI444040"])
        self.check(self.index.match_protocol("CO-US-164-0209"), rm.REVIEW, match_type="OCR_VARIANT_SUSPECTED")

    def test_product_aliases_combinations_and_ambiguity(self):
        self.check(self.index.match_product("VIREAD"), rm.MATCHED, "Viread", "EXACT_CASE_INSENSITIVE")
        self.check(self.index.match_product("Truvada"), rm.ALIAS, "Truvada (FTC/TDF)")
        self.check(self.index.match_product("Biktarvy (BIC/FTC/TAF)"), rm.MATCHED, "Biktarvy (BIC/FTC/TAF)")
        self.check(self.index.match_product("GS7977"), rm.ALIAS, "GS-7977", "NORMALIZED_PUNCTUATION")
        ambiguous = self.index.match_product("GS-9883")
        self.check(ambiguous, rm.AMBIGUOUS)
        self.assertEqual(ambiguous["possible_references"], ["GS-9883 Bictegravir", "GS-9883 Bictegravir/F/TAF"])
        self.check(self.index.match_product("FTC/TDF"), rm.ALIAS, "Truvada (FTC/TDF)")  # not split into FTC + TDF
        self.check(self.index.match_product("Lamivudine"), rm.NOT_FOUND)  # component of a combination only
        self.check(self.index.match_product("GS-US-334-0110"), rm.REVIEW)  # protocol, not a product
        self.check(self.index.match_product("Lyvdelzi"), rm.REVIEW, "Lyvdelzi")

    def test_countries_variants_multi_country_and_missing_marker(self):
        self.check(self.index.match_country("United States"), rm.MATCHED, "United States")
        self.check(self.index.match_country("South Korea"), rm.ALIAS, "Korea (South)", "NAME_VARIANT")
        self.check(self.index.match_country("Vietnam"), rm.ALIAS, "Viet Nam")
        self.check(self.index.match_country("Myanmar"), rm.ALIAS, "Burma (Myanmar)")
        self.check(self.index.match_country("Swaziland"), rm.ALIAS, "Eswatini")
        self.check(self.index.match_country("Korea"), rm.AMBIGUOUS)
        self.check(self.index.match_country("NA"), rm.REVIEW, match_type="MISSING_MARKER")
        self.check(self.index.match_country("Multiple Countries"), rm.REVIEW, "Multiple Countries")
        self.check(self.index.match_country("Bhutan"), rm.NOT_FOUND)
        self.assertEqual(rm.split_countries("Hong Kong, Macau", self.index), ["Hong Kong", "Macau"])
        self.assertEqual(rm.split_countries("Antigua and Barbuda", self.index), ["Antigua and Barbuda"])
        self.assertEqual(rm.split_countries("India and France", self.index), ["India", "France"])


class ApplyTests(FixtureReferences):
    TEXT_PAGES = [
        {"page": 1, "text": "Safety Reporting Procedure for GS-US-334-0110 and GX-US-174-0196. "
                            "Medicinal products: Viread (tenofovir) and Trodelvy (SG)."},
        {"page": 2, "text": "Gilead Sciences, Inc., 333 Lakeside Drive, Foster City, CA 94404, United States. "
                            "Allocated Territories: the Distributor is responsible for India. "
                            "Business Day means a day other than a Saturday, Sunday or public holiday in France. "
                            "Territory includes Papua New Guinea and Equatorial Guinea."},
    ]

    def metadata(self):
        return {
            "protocol": ["GS-US-334-0110", "GS-US-236-0103", "GS-US-216-0114"],
            "products": ["VIREAD", "Ribavirin"],
            "territory": ["South Korea"], "territory_candidates": ["Hong Kong, Macau"],
            "territory_source": "Allocated Territories Appendix",
            "field_evidence": {
                "protocol": {"extraction_method": "rules", "item_evidence": {
                    "GS-US-334-0110": {"page": 1, "snippet": "for GS-US-334-0110"}}},
                "products": {"item_evidence": {"VIREAD": {"page": 1, "snippet": "Viread (tenofovir)"}}},
            },
            "field_review_statuses": {"Protocol": "EXTRACTED"},
        }

    def run_matching(self, metadata=None):
        metadata = metadata or self.metadata()
        text = "\n".join(p["text"] for p in self.TEXT_PAGES)
        return metadata, rm.apply_reference_matching(metadata, text, self.TEXT_PAGES)

    def test_existing_metadata_is_not_modified(self):
        metadata = self.metadata()
        snapshot = json.dumps(metadata, sort_keys=True)
        self.run_matching(metadata)
        self.assertEqual(json.dumps(metadata, sort_keys=True), snapshot)

    def test_multiple_protocols_kept_and_missing_evidence_flagged(self):
        _, result = self.run_matching()
        values = {v["original_value"]: v for v in result["fields"]["protocol"]["values"]}
        self.assertEqual(list(values), ["GS-US-334-0110", "GS-US-236-0103", "GS-US-216-0114"])
        self.assertEqual(values["GS-US-334-0110"]["status"], rm.MATCHED)
        self.assertEqual(values["GS-US-334-0110"]["evidence"]["page"], 1)
        missing = values["GS-US-236-0103"]
        self.assertEqual(missing["status"], rm.REVIEW)
        self.assertIsNone(missing["evidence"])
        self.assertIn("No source evidence found for this value", missing["review_reasons"])
        self.assertEqual(missing["reference_value"], "GS-US-236-0103")  # match kept, needs evidence

    def test_reference_candidates_are_review_only_and_source_grounded(self):
        metadata, result = self.run_matching()
        candidates = result["fields"]["protocol"]["reference_candidates"]
        self.assertEqual([c["reference_value"] for c in candidates], ["GX-US-174-0196"])
        self.assertEqual(candidates[0]["status"], rm.REVIEW)
        self.assertEqual(candidates[0]["evidence"]["page"], 1)
        products = {c["reference_value"] for c in result["fields"]["products"]["reference_candidates"]}
        self.assertEqual(products, {"Trodelvy (SG)"})  # Viread already extracted
        self.assertNotIn("GX-US-174-0196", metadata["protocol"])  # never promoted
        scanned = rm.scan_products(self.index, "Treated with rituximab.", None, set(), set())
        self.assertEqual([(c["reference_value"], c["status"]) for c in scanned], [("Rituximab", rm.REVIEW)])

    def test_territory_contexts_exclude_addresses_and_business_days(self):
        _, result = self.run_matching()
        territory = result["fields"]["territory"]
        values = {v["original_value"]: v for v in territory["values"]}
        self.assertEqual(values["South Korea"]["reference_value"], "Korea (South)")
        self.assertEqual(values["South Korea"]["context"], "CONTRACTUAL_TERRITORY")
        self.assertEqual({values["Hong Kong"]["origin"], values["Macau"]["origin"]}, {"extracted_candidate"})
        candidates = {c["reference_value"]: c for c in territory["reference_candidates"]}
        self.assertEqual(set(candidates), {"India", "Papua New Guinea"})
        self.assertEqual(candidates["India"]["context"], "CONTRACTUAL_TERRITORY")
        excluded = territory["excluded_mentions"]
        self.assertIn("United States", excluded["ORGANIZATION_NAME_OR_ADDRESS"])
        self.assertIn("France", excluded["BUSINESS_DAY_DEFINITION"])
        self.assertIn("Guinea", excluded["PART_OF_ANOTHER_PLACE_NAME"])

    def test_field_summary(self):
        _, result = self.run_matching()
        summary = result["fields"]["products"]["summary"]
        self.assertEqual((summary["extracted_values"], summary["matched"], summary["field_status"]),
                         (2, 1, rm.REVIEW))  # Ribavirin has no evidence in the text -> review
        empty = rm.apply_reference_matching({}, "", None)["fields"]["protocol"]["summary"]
        self.assertEqual(empty["field_status"], "NO_EXTRACTED_VALUE")


class PipelineIntegrationTests(unittest.TestCase):
    """Existing extraction preserved; reference matching only on the metadata path."""

    def test_existing_metadata_unchanged_and_reference_added(self):
        from src.processing import bulk_processor
        from src.processing.sharepoint_processor import load_repository
        pdf = ROOT / "documents" / "1252_Contact list 174-0196 25May2012.pdf"
        if not pdf.is_file():
            self.skipTest("local PDF fixture unavailable")
        baseline = {r["file_name"]: r for r in json.loads(
            (ROOT / "output" / "extraction_results.json").read_text(encoding="utf-8"))}[pdf.name]
        result = bulk_processor.process_document(PurePath(pdf.name), load_repository(), content=pdf.read_bytes())
        metadata = dict(result["metadata"])
        reference = metadata.pop("reference_matching")
        # Fields added by later extractor improvements are not part of the earlier baseline.
        for key in ("type_of_document", "type_of_document_source", "party_role_candidates"):
            metadata.pop(key, None)
        metadata["field_evidence"] = {k: v for k, v in metadata["field_evidence"].items() if k != "type_of_document"}
        self.assertEqual(json.dumps(metadata, sort_keys=True, default=str),
                         json.dumps(baseline["metadata"], sort_keys=True, default=str))
        protocol = reference["fields"]["protocol"]["values"][0]
        self.assertEqual((protocol["original_value"], protocol["status"]), ("GX-US-174-0196", rm.MATCHED))

    def test_template_matching_for_all_types_and_reference_only_for_agreements(self):
        from src.processing import bulk_processor, sharepoint_processor as spp
        record = {"document_id": 1, "contract_id": 1, "document_type_id": 2, "name": "x.pdf", "creation_date": None,
                  "active": 1, "classtype": "PVA", "flags": []}
        sp_file = {"name": "1_x.pdf", "unique_id": "u", "etag": "e", "size": 10}
        with mock.patch.object(rm, "apply_reference_matching") as reference, \
                mock.patch.object(bulk_processor, "document_text", return_value=("Text " * 50, [])), \
                mock.patch.object(bulk_processor, "template_candidates", return_value=([], "NO_FAMILY")) as match:
            for document_type in ("Summary", "Contact List", "Medicinal Product"):
                outcome = spp.process_content({**record, "document_type": document_type}, sp_file, b"%PDF", [])
                self.assertEqual(outcome["metadata_extraction_status"], spp.SKIPPED_BY_DOCUMENT_TYPE)
                self.assertNotIn("reference_matching", outcome["metadata"])
                self.assertIsNotNone(outcome["template_matching"])
            reference.assert_not_called()
            self.assertEqual(match.call_count, 3)


if __name__ == "__main__":
    unittest.main()
