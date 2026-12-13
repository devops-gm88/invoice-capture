"""Command line: files in, structured records and a review queue out.

    python3 -m invoicecapture invoices/ --out out/

The process is offline by construction: this module and everything it imports
use only the standard library and local binaries (Tesseract, a PDF renderer for
PDF input, and optionally the Docling CLI behind the opt-in backend). There is
no online mode to switch on.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from . import docling_backend, extract, ocr, render, review, validate

VERSION = "0.1.0"
BACKENDS = ("tesseract", "docling")
INPUT_SUFFIXES = {".pdf"} | render.IMAGE_SUFFIXES
EXIT_OK = 0
EXIT_HELD = 2
EXIT_ERROR = 1


class CliError(RuntimeError):
    """Bad invocation, reported without a traceback."""


def _expand_inputs(inputs: list[str]) -> list[Path]:
    files: list[Path] = []
    for item in inputs:
        path = Path(item)
        if path.is_dir():
            files.extend(sorted(p for p in path.iterdir()
                                if p.suffix.lower() in INPUT_SUFFIXES))
        elif path.is_file():
            files.append(path)
        else:
            raise CliError(f"no such file or directory: {item}")
    if not files:
        raise CliError("no invoice files given")
    return sorted(files, key=lambda p: (p.name, str(p)))


def _failed_record(file_name: str, reason: str, detail: str, page: int = 0,
                   pages: int = 1) -> dict:
    return {
        "file": file_name,
        "page": page,
        "pages": pages,
        "status": "held",
        "hold_reason": reason,
        "hold_detail": detail,
        "vendor": None, "invoice_no": None, "invoice_date": None, "due_date": None,
        "job_po": None, "subtotal": None, "tax": None, "tax_rate": None, "total": None,
        "confidence": {name: 0.0 for name in extract.ALL_FIELDS},
        "checks": [], "failed_checks": [{"rule": reason, "ok": False, "detail": detail}],
        "render": None, "ocr": None,
    }


def process_file(
    path: Path,
    workdir: Path,
    seen: set[tuple[str, str]],
    min_confidence: float = validate.DEFAULT_MIN_CONFIDENCE,
    dpi: int = render.TARGET_DPI,
    page: int = 0,
    lang: str = "eng",
    pages: int = 1,
    backend: str = "tesseract",
) -> dict:
    """One invoice page: render, read, extract, check, file or hold."""
    try:
        rendered = render.render(path, workdir, dpi=dpi, page=page)
    except render.RenderError as exc:
        return _failed_record(path.name, "render_failed", str(exc), page, pages)
    try:
        readings = _read(rendered, backend, lang)
    except (ocr.OcrError, docling_backend.DoclingError) as exc:
        return _failed_record(path.name, "ocr_failed", str(exc), page, pages)

    best: tuple[tuple[int, float, int], object, extract.Extraction] | None = None
    for reading in readings:
        extraction = extract.extract(reading, rendered.width, rendered.height)
        score = (extraction.present_count(), reading.mean_conf, -reading.psm)
        if best is None or score > best[0]:
            best = (score, reading, extraction)
    assert best is not None
    _, reading, extraction = best

    checks = validate.run_checks(extraction, rendered, seen, min_confidence)
    record = review.make_record(path.name, extraction, rendered, reading, checks)
    record["page"] = page
    record["pages"] = pages
    if record["status"] == "filed":
        seen.add(validate.record_key(extraction.values.get("vendor"),
                                     extraction.values.get("invoice_no")))
    return record


def _read(rendered: render.Rendered, backend: str, lang: str) -> tuple[ocr.OcrResult, ...]:
    if backend == "docling":
        return docling_backend.recognize(rendered.path, rendered.width,
                                         rendered.height, rendered.dpi)
    if backend != "tesseract":
        raise ocr.OcrError(f"unknown backend: {backend}")
    return ocr.recognize(rendered.path, rendered.dpi, lang=lang)


def process_path(
    path: Path,
    workdir: Path,
    seen: set[tuple[str, str]],
    min_confidence: float = validate.DEFAULT_MIN_CONFIDENCE,
    dpi: int = render.TARGET_DPI,
    page: int | None = None,
    pages: str = "all",
    lang: str = "eng",
    backend: str = "tesseract",
) -> list[dict]:
    """Every requested page of one input file becomes one record."""
    total = render.page_count(path)
    if page is not None:
        wanted = [page]
    elif pages == "first":
        wanted = [0]
    else:
        wanted = list(range(total))
    records = []
    for index in wanted:
        records.append(process_file(path, workdir, seen, min_confidence, dpi,
                                    index, lang, total, backend))
    return records


def _load_seen(out: Path) -> set[tuple[str, str]]:
    path = out / "seen.json"
    if not path.exists():
        return set()
    data = json.loads(path.read_text())
    return {(entry["vendor_key"], entry["invoice_no"]) for entry in data.get("invoices", [])}


def _save_seen(out: Path, records: list[dict]) -> None:
    invoices = [
        {
            "vendor_key": validate.vendor_key(record["vendor"]),
            "invoice_no": validate.invoice_key(record["invoice_no"]),
            "file": record["file"],
        }
        for record in records
        if record["status"] == "filed"
    ]
    existing = []
    path = out / "seen.json"
    if path.exists():
        existing = json.loads(path.read_text()).get("invoices", [])
    merged = {(_pair(entry)): entry for entry in existing + invoices}
    payload = {"version": 1, "invoices": [merged[key] for key in sorted(merged)]}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def _pair(entry: dict) -> tuple[str, str]:
    return (entry["vendor_key"], entry["invoice_no"])


def run(
    inputs: list[str],
    out: Path | None = None,
    min_confidence: float = validate.DEFAULT_MIN_CONFIDENCE,
    dpi: int = render.TARGET_DPI,
    page: int | None = None,
    workdir: Path | None = None,
    pages: str = "all",
    lang: str = "eng",
    backend: str = "tesseract",
) -> dict:
    if backend not in BACKENDS:
        raise CliError(f"unknown backend: {backend}")
    if backend == "docling":
        try:
            docling_backend.find_docling()
        except docling_backend.DoclingError as exc:
            raise CliError(str(exc)) from exc
    files = _expand_inputs(inputs)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    seen = _load_seen(out) if out is not None else set()

    records: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="invoice-capture-") as tmp:
        work = workdir or Path(tmp)
        for path in files:
            records.extend(process_path(path, work, seen, min_confidence, dpi,
                                        page, pages, lang, backend))

    queue = review.build_queue(records)
    if out is not None:
        _write_outputs(out, queue, records)
    return queue


def _write_outputs(out: Path, queue: dict, records: list[dict]) -> None:
    for record in records:
        folder = out / record["status"]
        folder.mkdir(exist_ok=True)
        stem = Path(record["file"]).stem
        if record.get("pages", 1) > 1:
            stem = f"{stem}-p{record.get('page', 0) + 1}"
        (folder / f"{stem}.json").write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n"
        )
    (out / "queue.json").write_text(json.dumps(queue, indent=2, sort_keys=True) + "\n")
    _save_seen(out, records)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="invoice-capture",
        description="Turn photographed or scanned supplier invoices into structured "
                    "records on this computer. Nothing is uploaded.",
    )
    parser.add_argument("inputs", nargs="+", help="invoice files or directories")
    parser.add_argument("--out", type=Path, help="write records and the review queue here")
    parser.add_argument("--json", action="store_true", help="print the queue as JSON")
    parser.add_argument("--csv", action="store_true", help="print the queue as CSV")
    parser.add_argument("--offline", dest="offline", action="store_true", default=True,
                        help="accepted for clarity; offline is the only mode (default)")
    parser.add_argument("--no-offline", dest="offline", action="store_false",
                        help="refused: there is no online mode")
    parser.add_argument("--min-confidence", type=float,
                        default=validate.DEFAULT_MIN_CONFIDENCE,
                        help="hold a record when a required field's OCR confidence is below this")
    parser.add_argument("--dpi", type=int, default=render.TARGET_DPI,
                        help="raster resolution for PDF input (default 300)")
    parser.add_argument("--pages", choices=("all", "first"), default="all",
                        help="process every page of a PDF, or only the first (default: every page)")
    parser.add_argument("--page", type=int, default=None,
                        help="process one 0-based page of a PDF instead of all of them")
    parser.add_argument("--backend", choices=BACKENDS, default="tesseract",
                        help="reading backend: tesseract (default) or an opt-in "
                             "docling subprocess (see README)")
    parser.add_argument("--lang", default="eng",
                        help="Tesseract language code for OCR (default: eng; needs the "
                             "language data installed)")
    parser.add_argument("--version", action="version", version=f"invoice-capture {VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.offline:
        print("invoice-capture has no online mode: it never opens a socket.",
              file=sys.stderr)
        return EXIT_ERROR
    try:
        queue = run(args.inputs, args.out, args.min_confidence, args.dpi, args.page,
                    pages=args.pages, lang=args.lang, backend=args.backend)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    if args.json:
        print(json.dumps(queue, indent=2, sort_keys=True))
    if args.csv:
        csv_text = review.format_csv(queue)
        if args.out is not None:
            (args.out / "invoices.csv").write_text(csv_text + "\n")
        else:
            print(csv_text)
    print(review.format_review(queue), file=sys.stderr)
    return EXIT_HELD if queue["summary"]["held"] else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
