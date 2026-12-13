"""The opt-in Docling backend: reconstruction, and the six fixtures end to end.

The reconstruction tests run everywhere and need no binary: they feed a canned
DoclingDocument JSON through the same code path the CLI uses. The end-to-end
tests skip unless a Docling executable can be found, so the default CI matrix
stays green and the numbers below are only claimed when they were measured.

    DOCLING=/path/to/docling python3 -m unittest tests.test_docling -v
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from invoicecapture import cli, docling_backend
from invoicecapture.extract import extract
from tests.support import FIXTURES, batch, expected, fresh_dir, normalise

FIELDS = ("vendor", "invoice_no", "invoice_date", "due_date", "job_po",
          "subtotal", "tax", "total")
PAGE_WIDTH, PAGE_HEIGHT = 612.0, 792.0
RASTER_WIDTH, RASTER_HEIGHT = 2550, 3300


def _text(text: str, left: float, top: float, right: float, bottom: float) -> dict:
    """One Docling text item, in Docling's bottom-left points."""
    return {
        "self_ref": "#/texts/_",
        "label": "text",
        "text": text,
        "prov": [{
            "page_no": 1,
            "bbox": {
                "l": left, "t": top, "r": right, "b": bottom,
                "coord_origin": "BOTTOMLEFT",
            },
            "charspan": [0, len(text)],
        }],
    }


CANNED = {
    "schema_name": "DoclingDocument",
    "version": "1.10.0",
    "name": "canned-invoice",
    "pages": {"1": {"size": {"width": PAGE_WIDTH, "height": PAGE_HEIGHT},
                    "page_no": 1}},
    "texts": [
        _text("HALTON PROPERTY SERVICES", 57.6, 737.8, 334.5, 717.7),
        _text("2199 Sixth Line, Unit 4 Oakville, ON L6H 3P8",
              57.6, 710.6, 300.0, 686.5),
        _text("INVOICE", 405.8, 738.2, 550.8, 704.6),
        _text("HPS-2026-0473", 468.4, 700.7, 553.8, 688.4),
        _text("INVOICE NO.", 57.6, 646.7, 117.7, 637.2),
        _text("HPS-2026-0473", 207.6, 646.3, 282.9, 634.5),
        _text("INVOICE DATE", 57.6, 627.2, 125.3, 617.7),
        _text("2026-11-18", 207.6, 626.8, 260.7, 615.0),
        _text("DUE DATE", 57.6, 608.4, 105.3, 598.9),
        _text("2026-12-18", 207.6, 608.0, 261.3, 596.3),
        _text("PO / JOB", 57.6, 589.7, 98.8, 580.2),
        _text("2199-SIXTH-114", 207.6, 589.3, 285.8, 577.5),
        _text("Subtotal", 325.9, 470.8, 364.4, 459.0),
        _text("357.40", 522.3, 470.8, 554.4, 459.0),
        _text("HST (13%)", 325.9, 452.0, 377.6, 440.3),
        _text("46.46", 528.1, 452.0, 554.4, 440.3),
        _text("Total due", 325.9, 430.1, 378.3, 416.7),
        _text("403.86", 517.7, 430.1, 554.4, 416.7),
    ],
}


class ReconstructionTests(unittest.TestCase):
    """No binary needed: the DoclingDocument JSON becomes a reading."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.result = docling_backend.parse_document(
            json.loads(json.dumps(CANNED)), RASTER_WIDTH, RASTER_HEIGHT, 300
        )
        cls.extraction = extract(cls.result, RASTER_WIDTH, RASTER_HEIGHT)

    def test_a_label_and_its_value_land_on_one_line(self) -> None:
        self.assertIn("INVOICE NO. HPS-2026-0473", self.result.text)
        self.assertIn("Total due 403.86", self.result.text)

    def test_every_expected_field_is_extracted(self) -> None:
        want = {
            "vendor": "HALTON PROPERTY SERVICES",
            "invoice_no": "HPS-2026-0473",
            "invoice_date": "2026-11-18",
            "due_date": "2026-12-18",
            "job_po": "2199-SIXTH-114",
            "subtotal": "357.40",
            "tax": "46.46",
            "total": "403.86",
        }
        for field, value in want.items():
            self.assertEqual(normalise(self.extraction.values.get(field)),
                             normalise(value), field)
        self.assertEqual(str(self.extraction.values.get("tax_rate")), "13")

    def test_bottom_left_boxes_are_flipped_into_top_down_order(self) -> None:
        tops = [min(word.top for word in line) for line in self.result.lines]
        self.assertEqual(tops, sorted(tops))
        self.assertLess(tops[0], 0.22 * RASTER_HEIGHT)

    def test_the_reading_is_marked_as_docling_with_a_synthetic_confidence(self) -> None:
        self.assertEqual(self.result.backend, "docling")
        self.assertEqual(self.result.psm, 0)
        self.assertEqual(self.result.mean_conf, docling_backend.SYNTHETIC_CONFIDENCE)
        self.assertEqual({word.conf for word in self.result.words},
                         {docling_backend.SYNTHETIC_CONFIDENCE})

    def test_boxes_are_scaled_to_the_rendered_page(self) -> None:
        values = [word.left for word in self.result.words]
        self.assertGreater(max(values), 0.75 * RASTER_WIDTH)
        self.assertLess(min(values), 0.15 * RASTER_WIDTH)

    def test_items_without_provenance_are_ignored_rather_than_crashing(self) -> None:
        document = json.loads(json.dumps(CANNED))
        document["texts"].append({"self_ref": "#/texts/x", "label": "text",
                                  "text": "no box here", "prov": []})
        result = docling_backend.parse_document(document, RASTER_WIDTH,
                                                RASTER_HEIGHT, 300)
        self.assertNotIn("no box here", result.text)

    def test_an_empty_document_is_an_error_not_a_silent_blank_read(self) -> None:
        with self.assertRaises(docling_backend.DoclingError):
            docling_backend.parse_document({"pages": {}}, RASTER_WIDTH,
                                           RASTER_HEIGHT, 300)

    def test_a_missing_page_size_falls_back_to_unscaled_boxes(self) -> None:
        document = json.loads(json.dumps(CANNED))
        document.pop("pages")
        result = docling_backend.parse_document(document, RASTER_WIDTH,
                                                RASTER_HEIGHT, 300)
        self.assertTrue(result.words)


class LookupTests(unittest.TestCase):
    def test_a_nonexistent_docling_override_is_reported(self) -> None:
        with mock.patch.dict(os.environ, {"DOCLING": "/definitely/not/docling"}):
            with self.assertRaises(docling_backend.DoclingError) as caught:
                docling_backend.find_docling()
            self.assertIn("does not exist", str(caught.exception))

    def test_an_existing_docling_override_wins_over_path(self) -> None:
        with mock.patch.dict(os.environ, {"DOCLING": str(Path("/bin/sh"))}):
            self.assertEqual(docling_backend.find_docling(), "/bin/sh")

    def test_the_cli_offers_both_backends_and_defaults_to_tesseract(self) -> None:
        parser = cli.build_parser()
        action = next(item for item in parser._actions if item.dest == "backend")
        self.assertEqual(action.default, "tesseract")
        self.assertEqual(tuple(action.choices), ("tesseract", "docling"))


@unittest.skipUnless(docling_backend.available(), "docling binary not found")
class DoclingFixtureTests(unittest.TestCase):
    """The six committed fixtures through the real pipeline, Docling reading."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.out = fresh_dir("invoice-docling-")
        cls.queue = cli.run([str(FIXTURES)], out=cls.out, backend="docling")
        cls.records = {record["file"]: record
                       for record in cls.queue["filed"] + cls.queue["held"]}

    def test_the_same_three_filed_and_three_held_as_the_default_backend(self) -> None:
        default, _ = batch()
        self.assertEqual(self.queue["summary"]["filed"], default["summary"]["filed"])
        self.assertEqual(self.queue["summary"]["held"], default["summary"]["held"])
        self.assertEqual(self.queue["summary"]["hold_reasons"],
                         default["summary"]["hold_reasons"])

    def test_every_fixture_keeps_its_filing_and_hold_outcome(self) -> None:
        default, _ = batch()
        baseline = {record["file"]: record
                    for record in default["filed"] + default["held"]}
        for name in sorted(baseline):
            self.assertEqual(self.records[name]["status"],
                             baseline[name]["status"], name)
            self.assertEqual(self.records[name]["hold_reason"],
                             baseline[name]["hold_reason"], name)

    def test_every_field_matches_the_default_backend_on_all_six(self) -> None:
        default, _ = batch()
        baseline = {record["file"]: record
                    for record in default["filed"] + default["held"]}
        for name in sorted(baseline):
            for field in FIELDS:
                self.assertEqual(normalise(self.records[name][field]),
                                 normalise(baseline[name][field]),
                                 f"{name} {field}")

    def test_field_accuracy_on_the_six_fixtures_is_48_of_48(self) -> None:
        matched = total = 0
        for name, record in sorted(self.records.items()):
            for field, want in expected()[name]["fields"].items():
                total += 1
                if normalise(record[field]) == normalise(want):
                    matched += 1
        self.assertEqual((matched, total), (48, 48))

    def test_the_records_say_which_backend_read_them(self) -> None:
        for record in self.records.values():
            self.assertEqual(record["ocr"]["backend"], "docling")
            self.assertEqual(record["ocr"]["psm"], 0)
            self.assertGreater(record["ocr"]["words"], 20)

    def test_the_validation_rules_are_identical_between_backends(self) -> None:
        default, _ = batch()
        baseline = {record["file"]: record
                    for record in default["filed"] + default["held"]}
        for name, record in self.records.items():
            self.assertEqual([check["rule"] for check in record["checks"]],
                             [check["rule"] for check in baseline[name]["checks"]])

    def test_the_cli_accepts_the_docling_backend(self) -> None:
        out = fresh_dir("invoice-docling-cli-")
        from tests.support import capture
        code, stdout, _ = capture([str(FIXTURES / "01-halton-property.pdf"),
                                   "--out", str(out), "--backend", "docling",
                                   "--json"])
        self.assertEqual(code, 0)
        queue = json.loads(stdout)
        self.assertEqual(queue["summary"]["filed"], 1)
        self.assertEqual(queue["filed"][0]["ocr"]["backend"], "docling")


@unittest.skipUnless(docling_backend.available(), "docling binary not found")
class DoclingRecordTests(unittest.TestCase):
    def test_a_docling_record_cannot_slip_past_a_min_confidence_above_the_synthetic_score(self) -> None:
        from tests.support import capture
        clean = fresh_dir("invoice-docling-conf-")
        import shutil
        shutil.copy(FIXTURES / "01-halton-property.pdf", clean / "one.pdf")
        code, stdout, _ = capture([str(clean), "--out", str(fresh_dir()),
                                   "--backend", "docling",
                                   "--min-confidence", "95", "--json"])
        self.assertEqual(code, 2)
        queue = json.loads(stdout)
        self.assertEqual(queue["held"][0]["hold_reason"], "low_confidence")


if __name__ == "__main__":
    unittest.main()
