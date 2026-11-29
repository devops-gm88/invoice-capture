"""The fixtures and their expectations cannot drift from each other."""
from __future__ import annotations

import json
import unittest

from tests.support import FIXTURES

EXPECTED_FIELDS = ("vendor", "invoice_no", "invoice_date", "due_date", "job_po",
                   "subtotal", "tax", "total")


class FixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = json.loads((FIXTURES / "invoices.json").read_text())["invoices"]
        self.expected = json.loads((FIXTURES / "expected.json").read_text())["fixtures"]

    def test_six_invoices_each_have_an_html_source_and_a_rendered_pdf(self) -> None:
        self.assertEqual(len(self.data), 6)
        for record in self.data:
            self.assertTrue((FIXTURES / f"{record['file']}.html").exists(), record["file"])
            self.assertTrue((FIXTURES / f"{record['file']}.pdf").exists(), record["file"])

    def test_expected_json_is_derived_from_invoices_json(self) -> None:
        for record in self.data:
            entry = self.expected[f"{record['file']}.pdf"]
            source = dict(record)
            source["vendor"] = record["vendor_name"]
            self.assertEqual(entry["fields"], {field: source[field] for field in EXPECTED_FIELDS})
            self.assertEqual(entry["expect_hold"], record["expect_hold"])
            self.assertEqual(entry["duplicate_of"], record["duplicate_of"])

    def test_every_pdf_starts_with_a_pdf_header(self) -> None:
        for record in self.data:
            head = (FIXTURES / f"{record['file']}.pdf").read_bytes()[:5]
            self.assertEqual(head, b"%PDF-", record["file"])

    def test_the_duplicate_fixture_reuses_the_first_invoice_number(self) -> None:
        first = next(r for r in self.data if r["file"] == "01-halton-property")
        rescan = next(r for r in self.data if r["file"] == "06-halton-property-rescan")
        self.assertEqual((first["vendor_name"], first["invoice_no"]),
                         (rescan["vendor_name"], rescan["invoice_no"]))


if __name__ == "__main__":
    unittest.main()
