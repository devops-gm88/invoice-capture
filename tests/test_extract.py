"""Field extraction on the six synthetic invoices."""
from __future__ import annotations

import unittest

from invoicecapture.extract import _money, _normalise_invoice_no, _parse_date
from tests.support import expected, normalise, records_by_file

FIELDS = ("vendor", "invoice_no", "invoice_date", "due_date", "job_po",
          "subtotal", "tax", "total")


class FixtureExtractionTests(unittest.TestCase):
    def test_the_three_valid_invoices_extract_every_field(self) -> None:
        records = records_by_file()
        for name in ("01-halton-property.pdf", "02-brant-legal.pdf",
                     "03-sixth-line-plumbing.pdf"):
            record = records[name]
            self.assertEqual(record["status"], "filed", name)
            for field in FIELDS:
                self.assertEqual(normalise(record[field]),
                                 normalise(expected()[name]["fields"][field]),
                                 f"{name} {field}")

    def test_an_invoice_with_a_bad_total_still_extracts_its_printed_values(self) -> None:
        name = "04-oakville-lock-bad-total.pdf"
        record = records_by_file()[name]
        self.assertEqual(record["status"], "held")
        for field in FIELDS:
            self.assertEqual(normalise(record[field]),
                             normalise(expected()[name]["fields"][field]), field)

    def test_a_missing_date_is_absent_not_invented(self) -> None:
        name = "05-trafalgar-glass-no-date.pdf"
        record = records_by_file()[name]
        self.assertIsNone(record["invoice_date"])
        self.assertEqual(record["due_date"], "2026-12-01")
        self.assertEqual(record["total"], "384.20")

    def test_a_rescan_extracts_identically_to_the_original(self) -> None:
        records = records_by_file()
        original = records["01-halton-property.pdf"]
        rescan = records["06-halton-property-rescan.pdf"]
        for field in FIELDS:
            self.assertEqual(rescan[field], original[field], field)

    def test_field_accuracy_on_the_six_fixtures_is_48_of_48(self) -> None:
        records = records_by_file()
        matched = total = 0
        for name, record in sorted(records.items()):
            for field, want in expected()[name]["fields"].items():
                total += 1
                if normalise(record[field]) == normalise(want):
                    matched += 1
        self.assertEqual((matched, total), (48, 48))


class ParsingTests(unittest.TestCase):
    def test_iso_dates(self) -> None:
        self.assertEqual(_parse_date("Invoice date 2026-11-18"), "2026-11-18")

    def test_spelled_month(self) -> None:
        self.assertEqual(_parse_date("18 November 2026"), "2026-11-18")

    def test_unambiguous_slash_date(self) -> None:
        self.assertEqual(_parse_date("18/11/2026"), "2026-11-18")

    def test_ambiguous_slash_date_is_not_guessed(self) -> None:
        self.assertIsNone(_parse_date("03/11/2026"))

    def test_invalid_calendar_date_is_rejected(self) -> None:
        self.assertIsNone(_parse_date("2026-02-31"))

    def test_a_price_without_cents_is_not_a_cent_amount(self) -> None:
        self.assertIsNone(_money("Total 403.8"))

    def test_the_last_two_decimal_amount_on_a_line_is_the_value(self) -> None:
        self.assertEqual(str(_money("Subtotal 357.40 extra 1.239")), "357.40")

    def test_invoice_number_separators_are_repaired(self) -> None:
        self.assertEqual(_normalise_invoice_no("HPS.2026.0473"), "HPS-2026-0473")
        self.assertEqual(_normalise_invoice_no("HPS-2026-0473"), "HPS-2026-0473")


if __name__ == "__main__":
    unittest.main()
