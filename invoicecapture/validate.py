"""The checks that can stop an invoice being filed.

Every check returns a result, pass or fail. A record is filed only when all of
them pass; otherwise it goes to the review queue with the rule that failed and
a sentence a person can read. This is the part of the pipeline that is allowed
to say no.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from .extract import REQUIRED_FIELDS, Extraction
from .render import Rendered

TOLERANCE = Decimal("0.02")
DEFAULT_MIN_CONFIDENCE = 75.0
# An upscaled low-resolution input can only be trusted at a higher confidence:
# the pixels were invented by the interpolation, not captured by the scanner.
UPSCALED_MIN_CONFIDENCE = 90.0


@dataclass(frozen=True)
class Check:
    rule: str
    ok: bool
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {"rule": self.rule, "ok": self.ok, "detail": self.detail}


HOLD_REASONS = {
    "required_fields": "missing_field",
    "date_parse": "unreadable_date",
    "totals": "total_mismatch",
    "confidence": "low_confidence",
    "duplicate": "duplicate",
}


def vendor_key(vendor: str | None) -> str:
    if not vendor:
        return ""
    cleaned = re.sub(r"[^A-Z0-9 ]", " ", vendor.upper())
    return " ".join(cleaned.split())


def invoice_key(invoice_no: str | None) -> str:
    return (invoice_no or "").strip().upper()


def run_checks(
    extraction: Extraction,
    rendered: Rendered,
    seen: set[tuple[str, str]],
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> list[Check]:
    checks: list[Check] = []
    values = extraction.values

    missing = [name for name in REQUIRED_FIELDS if values.get(name) in (None, "")]
    checks.append(Check(
        "required_fields",
        not missing,
        "all required fields present" if not missing
        else "missing or unreadable: " + ", ".join(missing),
    ))

    date_ok = values.get("invoice_date") is not None
    date_detail = "invoice_date parses as YYYY-MM-DD"
    if not date_ok:
        source = extraction.fields.get("invoice_date")
        if source and source.source:
            date_detail = f"invoice_date could not be parsed from {source.source!r}"
        else:
            date_detail = "no invoice date found on the page"
    checks.append(Check("date_parse", date_ok, date_detail))

    subtotal = _decimal(values.get("subtotal"))
    tax = _decimal(values.get("tax"))
    total = _decimal(values.get("total"))
    if subtotal is None or tax is None or total is None:
        totals_ok = False
        totals_detail = "cannot check: an amount is missing"
    else:
        difference = (subtotal + tax - total).copy_abs()
        totals_ok = difference <= TOLERANCE
        totals_detail = (
            f"{subtotal} + {tax} = {subtotal + tax}, printed total {total}, "
            f"difference {difference} (tolerance {TOLERANCE})"
        )
    checks.append(Check("totals", totals_ok, totals_detail))

    threshold = UPSCALED_MIN_CONFIDENCE if rendered.upscaled else min_confidence
    weak = [
        f"{name} {extraction.confidence(name):.0f}"
        for name in REQUIRED_FIELDS
        if values.get(name) not in (None, "") and extraction.confidence(name) < threshold
    ]
    checks.append(Check(
        "confidence",
        not weak,
        f"every required field at or above {threshold:.0f}"
        if not weak else f"below {threshold:.0f}: " + ", ".join(weak)
        + (" (input was upscaled from low resolution)" if rendered.upscaled else ""),
    ))

    key = (vendor_key(values.get("vendor")), invoice_key(values.get("invoice_no")))
    duplicate = bool(key[0] and key[1] and key in seen)
    checks.append(Check(
        "duplicate",
        not duplicate,
        "no earlier invoice for this vendor and number"
        if not duplicate else f"already filed: {key[0]} / {key[1]}",
    ))
    return checks


def hold_reason(
    checks: list[Check],
    extraction: Extraction | None = None,
    rendered: Rendered | None = None,
) -> str | None:
    # A page that had to be invented by upscaling is held for confidence even
    # when the first symptom is a field that did not appear.
    if rendered is not None and rendered.upscaled:
        for check in checks:
            if check.rule == "confidence" and not check.ok:
                return "low_confidence"
    for check in checks:
        if check.ok:
            continue
        if check.rule == "required_fields" and extraction is not None:
            missing = [name for name in REQUIRED_FIELDS
                       if extraction.values.get(name) in (None, "")]
            if missing == ["invoice_date"]:
                entry = extraction.fields.get("invoice_date")
                return "unreadable_date" if entry and entry.source else "missing_date"
        return HOLD_REASONS[check.rule]
    return None


def failed_checks(checks: list[Check]) -> list[dict[str, object]]:
    return [check.as_dict() for check in checks if not check.ok]


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def record_key(vendor: str | None, invoice_no: str | None) -> tuple[str, str]:
    return (vendor_key(vendor), invoice_key(invoice_no))
