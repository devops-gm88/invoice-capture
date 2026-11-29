"""The checks that can stop an invoice being filed, exercised without OCR."""
from __future__ import annotations

import unittest
from pathlib import Path

from invoicecapture.extract import ALL_FIELDS, REQUIRED_FIELDS, Extraction, Field
from invoicecapture.render import Rendered
from invoicecapture.validate import (
    TOLERANCE, hold_reason, record_key, run_checks, vendor_key,
)


def make_rendered(upscaled: bool = False) -> Rendered:
    return Rendered(Path("page.png"), 300, "pdf-magick", 2550, 3300, 2550, 300,
                    upscaled, ())


def make_extraction(**overrides: object) -> Extraction:
    values: dict = {
        "vendor": "HALTON PROPERTY SERVICES",
        "invoice_no": "HPS-2026-0473",
        "invoice_date": "2026-11-18",
        "due_date": "2026-12-18",
        "job_po": "2199-SIXTH-114",
        "subtotal": "357.40",
        "tax": "46.46",
        "tax_rate": "13",
        "total": "403.86",
    }
    sources: dict = {
        "invoice_date": "INVOICE DATE 2026-11-18",
        "subtotal": "Subtotal 357.40",
        "tax": "HST (13%) 46.46",
        "total": "Total due 403.86",
    }
    fields = {}
    for name in ALL_FIELDS:
        value = values.get(name)
        entry = overrides.get(name, value)
        fields[name] = Field(entry, 95.0, sources.get(name, name))
        values[name] = entry
    confidence = overrides.get("confidence")
    if isinstance(confidence, dict):
        for name, value in confidence.items():
            fields[name] = Field(values.get(name), float(value), sources.get(name, name))
    return Extraction(values=values, fields=fields)


class TotalsTests(unittest.TestCase):
    def test_a_printing_error_within_two_cents_is_tolerated(self) -> None:
        extraction = make_extraction(total="403.88")
        self.assertTrue(_check(extraction, "totals").ok)

    def test_a_larger_mismatch_fails_with_the_arithmetic_in_the_detail(self) -> None:
        extraction = make_extraction(total="403.89")
        check = _check(extraction, "totals")
        self.assertFalse(check.ok)
        self.assertIn("difference 0.03", check.detail)

    def test_a_mismatch_becomes_a_total_mismatch_hold_reason(self) -> None:
        extraction = make_extraction(total="366.99", subtotal="323.00", tax="41.99")
        checks = run_checks(extraction, make_rendered(), set())
        self.assertEqual(hold_reason(checks, extraction), "total_mismatch")

    def test_tolerance_is_printed_in_the_detail(self) -> None:
        check = _check(make_extraction(), "totals")
        self.assertIn(str(TOLERANCE), check.detail)


class RequiredFieldTests(unittest.TestCase):
    def test_a_missing_amount_is_a_missing_field_hold(self) -> None:
        extraction = make_extraction(subtotal=None)
        checks = run_checks(extraction, make_rendered(), set())
        self.assertEqual(hold_reason(checks, extraction), "missing_field")

    def test_a_date_that_does_not_parse_is_named_unreadable(self) -> None:
        extraction = make_extraction(invoice_date=None)
        extraction.fields["invoice_date"] = Field(None, 0.0, "INVOICE DATE see attached")
        checks = run_checks(extraction, make_rendered(), set())
        self.assertEqual(hold_reason(checks, extraction), "unreadable_date")

    def test_a_date_that_is_simply_absent_is_named_missing(self) -> None:
        extraction = make_extraction(invoice_date=None)
        extraction.fields["invoice_date"] = Field(None, 0.0, "")
        checks = run_checks(extraction, make_rendered(), set())
        self.assertEqual(hold_reason(checks, extraction), "missing_date")


class ConfidenceTests(unittest.TestCase):
    def test_a_field_below_the_threshold_is_held(self) -> None:
        extraction = make_extraction(confidence={"invoice_no": 74.0})
        checks = run_checks(extraction, make_rendered(), set())
        self.assertEqual(hold_reason(checks, extraction), "low_confidence")

    def test_a_field_at_the_threshold_passes(self) -> None:
        extraction = make_extraction(confidence={"invoice_no": 75.0})
        checks = run_checks(extraction, make_rendered(), set())
        self.assertIsNone(hold_reason(checks, extraction))

    def test_an_upscaled_page_needs_a_higher_confidence(self) -> None:
        extraction = make_extraction(confidence={"total": 85.0})
        self.assertIsNone(hold_reason(run_checks(extraction, make_rendered(), set()),
                                      extraction))
        held = run_checks(extraction, make_rendered(upscaled=True), set())
        self.assertEqual(hold_reason(held, extraction, make_rendered(upscaled=True)),
                         "low_confidence")


class DuplicateTests(unittest.TestCase):
    def test_the_same_vendor_and_number_is_a_duplicate(self) -> None:
        extraction = make_extraction()
        seen = {record_key(extraction.values["vendor"], extraction.values["invoice_no"])}
        checks = run_checks(extraction, make_rendered(), seen)
        self.assertEqual(hold_reason(checks, extraction), "duplicate")

    def test_vendor_keys_ignore_case_punctuation_and_extra_spaces(self) -> None:
        self.assertEqual(vendor_key("Halton  Property Services Inc."),
                         vendor_key("halton property services inc"))
        self.assertNotEqual(vendor_key("Halton Property Services"),
                            vendor_key("Halton Property Services Inc"))

    def test_every_rule_reports_a_result_even_when_it_passes(self) -> None:
        checks = run_checks(make_extraction(), make_rendered(), set())
        self.assertEqual({check.rule for check in checks},
                         {"required_fields", "date_parse", "totals",
                          "confidence", "duplicate"})
        self.assertEqual({check.rule for check in checks if check.ok},
                         {"required_fields", "date_parse", "totals",
                          "confidence", "duplicate"})
        self.assertEqual(len(REQUIRED_FIELDS), 6)


def _check(extraction: Extraction, rule: str):
    checks = run_checks(extraction, make_rendered(), set())
    return next(check for check in checks if check.rule == rule)


if __name__ == "__main__":
    unittest.main()
