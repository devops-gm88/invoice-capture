"""Build the output: a filed record, or a held record with the rule that failed.

The review queue is a first-class part of the output. A run writes every held
record with its reason, and the CLI prints the queue, so a bad invoice cannot
disappear into a log nobody opens.
"""
from __future__ import annotations

from .extract import ALL_FIELDS, Extraction
from .ocr import OcrResult
from .render import Rendered
from .validate import Check, failed_checks, hold_reason

MONEY_FIELDS = ("subtotal", "tax", "total")


def _plain(value: object) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def make_record(
    file_name: str,
    extraction: Extraction,
    rendered: Rendered,
    reading: OcrResult,
    checks: list[Check],
) -> dict:
    reason = hold_reason(checks, extraction, rendered)
    record: dict = {
        "file": file_name,
        "status": "held" if reason else "filed",
        "hold_reason": reason,
        "hold_detail": next((c.detail for c in checks if not c.ok), None),
    }
    for name in ALL_FIELDS:
        record[name] = _plain(extraction.values.get(name))
    record["tax_rate"] = _plain(extraction.values.get("tax_rate"))
    record["confidence"] = {
        name: round(extraction.confidence(name), 1) for name in ALL_FIELDS
    }
    record["checks"] = [check.as_dict() for check in checks]
    record["failed_checks"] = failed_checks(checks)
    record["render"] = {
        "renderer": rendered.renderer,
        "dpi": rendered.dpi,
        "source_width": rendered.source_width,
        "source_dpi": rendered.source_dpi,
        "upscaled": rendered.upscaled,
        "warnings": list(rendered.warnings),
    }
    record["ocr"] = {
        "backend": reading.backend,
        "psm": reading.psm,
        "mean_confidence": reading.mean_conf,
        "words": len(reading.words),
    }
    return record


def build_queue(records: list[dict]) -> dict:
    filed = [record for record in records if record["status"] == "filed"]
    held = [record for record in records if record["status"] == "held"]
    reasons: dict[str, int] = {}
    for record in held:
        reasons[record["hold_reason"]] = reasons.get(record["hold_reason"], 0) + 1
    return {
        "summary": {
            "inputs": len(records),
            "filed": len(filed),
            "held": len(held),
            "hold_reasons": dict(sorted(reasons.items())),
        },
        "filed": filed,
        "held": held,
    }


def format_review(queue: dict) -> str:
    summary = queue["summary"]
    lines = [
        f"invoice-capture: {summary['inputs']} input(s), "
        f"{summary['filed']} filed, {summary['held']} held for review"
    ]
    if queue["filed"]:
        lines.append("")
        lines.append("Filed")
        for record in queue["filed"]:
            lines.append(
                f"  {record['file']:<34} {record['vendor']} / {record['invoice_no']} "
                f"/ {record['total']}"
            )
    if queue["held"]:
        lines.append("")
        lines.append("Held for review (not filed)")
        for record in queue["held"]:
            lines.append(f"  {record['file']}  [{record['hold_reason']}]")
            lines.append(f"    {record['hold_detail']}")
            for check in record["failed_checks"]:
                lines.append(f"    failed check: {check['rule']}")
    return "\n".join(lines)


CSV_COLUMNS = (
    "file", "status", "hold_reason", "vendor", "invoice_no", "invoice_date",
    "due_date", "job_po", "subtotal", "tax", "total",
)


def format_csv(queue: dict) -> str:
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for record in queue["filed"] + queue["held"]:
        writer.writerow(["" if record.get(column) is None else record.get(column)
                         for column in CSV_COLUMNS])
    return buffer.getvalue().rstrip("\n")
