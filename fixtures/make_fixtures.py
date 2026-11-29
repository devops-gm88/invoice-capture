#!/usr/bin/env python3
"""Render the synthetic invoice fixtures and write expected.json.

This is a fixture-generation tool, not part of the runtime. It runs once on the
machine that authors the repo; the rendered HTML and PDF are committed, so the
test suite and CI never need a browser.

    python3 fixtures/make_fixtures.py            # HTML + PDF + expected.json
    python3 fixtures/make_fixtures.py --html     # HTML and expected.json only

The HTML is the source of the page; Chrome's print-to-pdf turns it into a
one-page Letter PDF. Every value comes from fixtures/invoices.json, and
expected.json is derived from the same file so the expectation cannot drift
from the page.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "invoices.json"
CHROME_CANDIDATES = (
    os.environ.get("CHROME"),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    shutil.which("google-chrome"),
    shutil.which("chromium"),
    shutil.which("chromium-browser"),
)

HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{invoice_no}</title>
<style>
  @page {{ size: 8.5in 11in; margin: 0; }}
  html, body {{ margin: 0; padding: 0; background: #fff; }}
  body {{ width: 8.5in; height: 11in; position: relative;
         font-family: Arial, Helvetica, sans-serif; font-size: 11pt; color: #111; }}
  .page {{ position: absolute; inset: 0; padding: 0.75in 0.8in; }}
  .head {{ display: flex; justify-content: space-between; align-items: flex-start; }}
  .vendor {{ font-size: 18pt; font-weight: 700; letter-spacing: 0.01em;
               white-space: nowrap; max-width: 4.5in; }}
  .addr {{ font-size: 9.5pt; color: #222; margin-top: 6pt; line-height: 1.4; }}
  .doc {{ text-align: right; }}
  .doc-word {{ font-size: 30pt; font-weight: 700; letter-spacing: 0.12em; }}
  .doc-no {{ font-size: 11pt; letter-spacing: 0.05em; margin-top: 4pt; }}
  .rule {{ border-top: 1.2pt solid #111; margin: 18pt 0 0; }}
  .cols {{ display: flex; justify-content: space-between; margin-top: 16pt; }}
  table.meta {{ border-collapse: collapse; font-size: 10.5pt; }}
  table.meta td {{ padding: 3.5pt 0; vertical-align: baseline; }}
  table.meta td.k {{ text-transform: uppercase; letter-spacing: 0.09em; font-size: 8.5pt;
                     color: #333; width: 150pt; }}
  table.meta td.v {{ font-weight: 700; width: 190pt; }}
  .bill {{ font-size: 9.5pt; color: #222; line-height: 1.45; text-align: right; }}
  .bill .cap {{ text-transform: uppercase; letter-spacing: 0.09em; font-size: 8.5pt; color: #333; }}
  table.items {{ width: 100%; border-collapse: collapse; font-size: 10.5pt; margin-top: 22pt; }}
  table.items th {{ text-align: left; font-size: 8.5pt; letter-spacing: 0.09em;
                    text-transform: uppercase; color: #333; padding: 0 0 4pt;
                    border-bottom: 1pt solid #111; }}
  table.items td {{ padding: 6pt 0; border-bottom: 0.6pt solid #bbb; }}
  .num {{ text-align: right; }}
  table.tot {{ border-collapse: collapse; margin: 14pt 0 0 auto; width: 46%; font-size: 10.5pt; }}
  table.tot td {{ padding: 3.5pt 0; }}
  table.tot td.v {{ text-align: right; }}
  table.tot tr.grand td {{ border-top: 1.2pt solid #111; font-weight: 700; font-size: 12pt;
                           padding-top: 6pt; }}
  .foot {{ position: absolute; left: 0.8in; right: 0.8in; bottom: 0.7in;
           font-size: 8.5pt; color: #333; border-top: 0.6pt solid #999; padding-top: 6pt; }}
</style>
</head>
<body>
<div class="page">
  <div class="head">
    <div>
      <div class="vendor">{vendor_name}</div>
      <div class="addr">{address}</div>
    </div>
    <div class="doc">
      <div class="doc-word">INVOICE</div>
      <div class="doc-no">{invoice_no}</div>
    </div>
  </div>
  <div class="rule"></div>
  <div class="cols">
    <table class="meta">
      <tr><td class="k">Invoice No.</td><td class="v">{invoice_no}</td></tr>
      <tr><td class="k">Invoice Date</td><td class="v">{invoice_date_text}</td></tr>
      <tr><td class="k">Due Date</td><td class="v">{due_date}</td></tr>
      <tr><td class="k">PO / Job</td><td class="v">{job_po}</td></tr>
    </table>
    <div class="bill">
      <div class="cap">Bill to</div>
      {bill_to}
    </div>
  </div>
  <table class="items">
    <thead><tr><th>Description</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">Amount</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
  <table class="tot">
    <tr><td>Subtotal</td><td class="v">{subtotal}</td></tr>
    <tr><td>{tax_label}</td><td class="v">{tax}</td></tr>
    <tr class="grand"><td>Total due</td><td class="v">{total}</td></tr>
  </table>
  <div class="foot">Payment due {due_date}. Please quote invoice number {invoice_no} with payment.</div>
</div>
</body>
</html>
"""


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise SystemExit(
        "No Chrome/Chromium found. Set CHROME=/path/to/chrome, or pass --html "
        "and render the PDFs on a machine that has one."
    )


def render_html(record: dict) -> str:
    rows = "\n".join(
        "      <tr><td>{}</td><td class=\"num\">{}</td><td class=\"num\">{}</td>"
        "<td class=\"num\">{}</td></tr>".format(*line)
        for line in record["lines"]
    )
    return HTML.format(
        vendor_name=record["vendor_name"],
        address="<br>".join(record["vendor_address"]),
        invoice_no=record["invoice_no"],
        invoice_date_text=record["invoice_date_text"],
        due_date=record["due_date"],
        job_po=record["job_po"],
        bill_to="<br>".join(record["bill_to"]),
        rows=rows,
        subtotal=record["subtotal"],
        tax_label=record["tax_label"],
        tax=record["tax"],
        total=record["total"],
    )


def print_pdf(chrome: str, html_path: Path, pdf_path: Path) -> None:
    profile = tempfile.mkdtemp(prefix="invoice-fixture-chrome-")
    try:
        flags = ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
                 "--disable-crash-reporter", "--no-first-run", "--no-pdf-header-footer",
                 f"--user-data-dir={profile}", f"--print-to-pdf={pdf_path}"]
        for headless in ("--headless=new", "--headless"):
            result = subprocess.run([chrome, headless, *flags, html_path.as_uri()],
                                    capture_output=True, text=True)
            if result.returncode == 0 and pdf_path.exists():
                return
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    raise SystemExit(f"Chrome failed for {html_path.name}: {result.stderr.strip()[-2000:]}")


def expected_for(record: dict) -> dict:
    return {
        "vendor": record["vendor_name"],
        "invoice_no": record["invoice_no"],
        "invoice_date": record["invoice_date"],
        "due_date": record["due_date"],
        "job_po": record["job_po"],
        "subtotal": record["subtotal"],
        "tax": record["tax"],
        "total": record["total"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", action="store_true", help="write HTML and expected.json only")
    args = parser.parse_args(argv)

    data = json.loads(DATA.read_text())
    records = data["invoices"]
    chrome = None if args.html else find_chrome()

    expected = {}
    for record in records:
        stem = record["file"]
        html_path = HERE / f"{stem}.html"
        html_path.write_text(render_html(record))
        if chrome:
            print_pdf(chrome, html_path, HERE / f"{stem}.pdf")
        expected[f"{stem}.pdf"] = {
            "fields": expected_for(record),
            "expect_hold": record["expect_hold"],
            "duplicate_of": record["duplicate_of"],
        }

    payload = {
        "_note": "Derived from invoices.json by make_fixtures.py. Do not edit by hand.",
        "fixtures": expected,
    }
    (HERE / "expected.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(f"wrote {len(records)} fixtures"
          + ("" if args.html else " (HTML + PDF)") + f" and expected.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
