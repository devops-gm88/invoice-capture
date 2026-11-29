"""Deterministic field extraction from an OCR reading.

No model, no guessing: every value comes from a labelled line in the OCR text,
or it is absent. The spatial rules (header zone, label-then-value on one line)
are what make the extraction stable across Tesseract's two segmentation modes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .ocr import OcrResult, Word

MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}

MONEY = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})*|\d{1,7})\.(\d{2})(?![\d])")
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
SLASH_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
ISO_SLASH_DATE = re.compile(r"\b(\d{4})/(\d{2})/(\d{2})\b")
TEXT_DATE = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")

LABEL_INVOICE_NO = re.compile(r"INVOICE\s*(?:NO\.?|NUMBER|NUM(?:BER)?|#)", re.I)
LABEL_INVOICE_DATE = re.compile(r"(?:INVOICE|BILL)\s*DATE|DATE\s+OF\s+INVOICE", re.I)
LABEL_DUE_DATE = re.compile(r"DUE\s*DATE|PAYMENT\s*DUE", re.I)
LABEL_JOB_PO = re.compile(
    r"(?:PO\s*/\s*JOB|P\.?\s*O\.?|JOB\s*(?:NO\.?|NUMBER|#)?|PURCHASE\s+ORDER)", re.I
)
LABEL_SUBTOTAL = re.compile(r"SUB[\s\-]*TOTAL", re.I)
LABEL_TAX = re.compile(r"\b(?:HST|GST|PST|QST|VAT|TAX)\b", re.I)
LABEL_TOTAL = re.compile(r"\bTOTAL\b", re.I)
RATE = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*%")

INVOICE_NO_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9.\-/]{2,}")
INVOICE_NO_PATTERN = re.compile(r"^([A-Z]{2,5})[.\-]?(\d{4})[.\-]?(\d{3,4})$")
JOB_PO_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9./\-]{2,}")
VENDOR_NOISE = re.compile(
    r"\b(?:INVOICE|TAX INVOICE|BILL TO|BILL|FROM|TO|REMIT|GST/HST|RECEIPT)\b", re.I
)

REQUIRED_FIELDS = ("vendor", "invoice_no", "invoice_date", "subtotal", "tax", "total")
OPTIONAL_FIELDS = ("due_date", "job_po", "tax_rate")
ALL_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS


@dataclass(frozen=True)
class Field:
    value: Any
    confidence: float
    source: str = ""


@dataclass
class Extraction:
    values: dict[str, Any] = field(default_factory=dict)
    fields: dict[str, Field] = field(default_factory=dict)

    def get(self, name: str) -> Any:
        return self.values.get(name)

    def confidence(self, name: str) -> float:
        entry = self.fields.get(name)
        return entry.confidence if entry else 0.0

    def present_count(self) -> int:
        return sum(1 for name in REQUIRED_FIELDS if self.values.get(name) is not None)

    def as_dict(self) -> dict[str, Any]:
        return {
            name: {
                "value": self.values.get(name),
                "confidence": self.fields[name].confidence if name in self.fields else 0.0,
            }
            for name in ALL_FIELDS
        }


class Page:
    """OCR words grouped into lines, with page geometry for zone rules."""

    def __init__(self, result: OcrResult, width: int, height: int):
        self.result = result
        self.width = width
        self.height = height
        self.lines: list[list[Word]] = [list(line) for line in result.lines]
        self.texts = [" ".join(word.text for word in line) for line in self.lines]

    def centre(self, line: list[Word]) -> tuple[float, float]:
        left = min(w.left for w in line)
        top = min(w.top for w in line)
        right = max(w.left + w.width for w in line)
        bottom = max(w.top + w.height for w in line)
        return (left + right) / 2.0, (top + bottom) / 2.0

    def find(self, pattern: re.Pattern[str], max_y: float = 1.0) -> int | None:
        for index, text in enumerate(self.texts):
            if pattern.search(text) and self.centre(self.lines[index])[1] <= max_y * self.height:
                return index
        return None

    def find_all(self, pattern: re.Pattern[str], max_y: float = 1.0) -> list[int]:
        found = []
        for index, text in enumerate(self.texts):
            if pattern.search(text) and self.centre(self.lines[index])[1] <= max_y * self.height:
                found.append(index)
        return found

    def line_confidence(self, index: int, token: str | None = None) -> float:
        line = self.lines[index]
        if token:
            needle = token.upper()
            matches = [w.conf for w in line
                       if w.text.upper() in needle or needle in w.text.upper()]
            if matches:
                return min(matches)
        return min((w.conf for w in line), default=0.0)

    def line_text(self, index: int) -> str:
        return self.texts[index]


def _money(text: str) -> Decimal | None:
    matches = MONEY.findall(text)
    if not matches:
        return None
    whole, cents = matches[-1]
    try:
        return Decimal(whole.replace(",", "") + "." + cents)
    except InvalidOperation:
        return None


def _money_string(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value.quantize(Decimal('0.01'))}"


def _parse_date(text: str) -> str | None:
    iso = ISO_DATE.search(text)
    if iso:
        return _iso(iso.group(1), iso.group(2), iso.group(3))
    iso_slash = ISO_SLASH_DATE.search(text)
    if iso_slash:
        return _iso(iso_slash.group(1), iso_slash.group(2), iso_slash.group(3))
    slash = SLASH_DATE.search(text)
    if slash:
        first, second = int(slash.group(1)), int(slash.group(2))
        if first > 12:
            return _iso(slash.group(3), str(second), str(first))
        return None  # ambiguous day/month: held rather than guessed
    spelled = TEXT_DATE.search(text)
    if spelled:
        month = MONTHS.get(spelled.group(2)[:3].upper())
        if month:
            return _iso(spelled.group(3), str(month), spelled.group(1))
    return None


def _iso(year: str, month: str, day: str) -> str | None:
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None


def _after_label(text: str, pattern: re.Pattern[str]) -> str | None:
    match = pattern.search(text)
    if not match:
        return None
    return text[match.end():]


def _first_token(text: str, pattern: re.Pattern[str]) -> str | None:
    for token in pattern.findall(text):
        cleaned = token.strip(".,;:")
        if cleaned:
            return cleaned
    return None


def _normalise_invoice_no(token: str) -> str:
    token = token.strip(".,;:").upper()
    match = INVOICE_NO_PATTERN.match(token)
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    return token


def _vendor(page: Page) -> Field:
    header_limit = 0.22 * page.height
    best: tuple[int, str] | None = None
    for index, line in enumerate(page.lines):
        _, top = page.centre(line)
        if top > header_limit:
            continue
        # The word INVOICE and the document number sit right-aligned in the same
        # band; the vendor block is the left column.
        words = [w.text for w in line if w.left < 0.62 * page.width]
        text = " ".join(words).strip()
        if VENDOR_NOISE.search(text):
            continue
        alpha = [w for w in words if sum(c.isalpha() for c in w) >= 2]
        if len(alpha) < 2 or any(any(c.isdigit() for c in w) for w in words):
            continue
        best = (index, text)
        break
    if best is None:
        return Field(None, 0.0, "")
    index, text = best
    return Field(text, page.line_confidence(index), text)


def _labeled_date(page: Page, pattern: re.Pattern[str], zone: float) -> Field:
    index = page.find(pattern, max_y=zone)
    if index is None:
        return Field(None, 0.0, "")
    text = page.line_text(index)
    parsed = _parse_date(text)
    if parsed is None:
        return Field(None, 0.0, text)
    return Field(parsed, page.line_confidence(index, parsed), text)


def _money_on_label(
    page: Page, pattern: re.Pattern[str], exclude: re.Pattern[str] | None = None
) -> Field:
    for index, text in enumerate(page.texts):
        if not pattern.search(text):
            continue
        if exclude and exclude.search(text):
            continue
        value = _money(text)
        if value is None:
            continue
        return Field(_money_string(value), page.line_confidence(index), text)
    return Field(None, 0.0, "")


def extract(result: OcrResult, width: int, height: int) -> Extraction:
    page = Page(result, width, height)
    values: dict[str, Any] = {}
    fields: dict[str, Field] = {}

    def add(name: str, entry: Field) -> None:
        fields[name] = entry
        values[name] = entry.value

    add("vendor", _vendor(page))

    index = page.find(LABEL_INVOICE_NO, max_y=0.45)
    invoice_no = Field(None, 0.0, "")
    if index is not None:
        remainder = _after_label(page.line_text(index), LABEL_INVOICE_NO) or ""
        token = _first_token(remainder, INVOICE_NO_TOKEN)
        if token:
            clean = _normalise_invoice_no(token)
            invoice_no = Field(clean, page.line_confidence(index, token), page.line_text(index))
    if invoice_no.value is None:
        for index, text in enumerate(page.texts):
            if page.centre(page.lines[index])[1] > 0.45 * page.height:
                break
            token = _first_token(text, INVOICE_NO_TOKEN)
            if token and INVOICE_NO_PATTERN.match(token.strip(".,;:").upper()):
                invoice_no = Field(_normalise_invoice_no(token),
                                   page.line_confidence(index, token), text)
                break
    add("invoice_no", invoice_no)

    add("invoice_date", _labeled_date(page, LABEL_INVOICE_DATE, 0.5))
    add("due_date", _labeled_date(page, LABEL_DUE_DATE, 0.5))

    job_po = Field(None, 0.0, "")
    index = page.find(LABEL_JOB_PO, max_y=0.45)
    if index is not None:
        text = page.line_text(index)
        remainder = _after_label(text, LABEL_JOB_PO) or ""
        token = _first_token(remainder, JOB_PO_TOKEN)
        if token and token.upper() not in {"PO", "JOB", "NO", "NUMBER"}:
            job_po = Field(token, page.line_confidence(index, token), text)
    add("job_po", job_po)

    add("subtotal", _money_on_label(page, LABEL_SUBTOTAL))
    add("tax", _money_on_label(page, LABEL_TAX, exclude=LABEL_SUBTOTAL))

    tax_index = page.find(LABEL_TAX, max_y=0.85)
    tax_rate = Field(None, 0.0, "")
    if tax_index is not None and not LABEL_SUBTOTAL.search(page.line_text(tax_index)):
        match = RATE.search(page.line_text(tax_index))
        if match:
            tax_rate = Field(Decimal(match.group(1)), page.line_confidence(tax_index, match.group(1)),
                             page.line_text(tax_index))
    add("tax_rate", tax_rate)

    total = Field(None, 0.0, "")
    preferred = page.find(re.compile(r"\bTOTAL\s*(?:DUE|AMOUNT|PAYABLE)\b", re.I), max_y=0.92)
    candidates = [preferred] if preferred is not None else page.find_all(LABEL_TOTAL, max_y=0.92)
    for index in candidates:
        if index is None:
            continue
        text = page.line_text(index)
        if LABEL_SUBTOTAL.search(text):
            continue
        value = _money(text)
        if value is None:
            continue
        total = Field(_money_string(value), page.line_confidence(index), text)
        break
    add("total", total)

    return Extraction(values=values, fields=fields)
