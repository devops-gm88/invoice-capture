# invoice-capture

A photographed or scanned supplier invoice becomes a checked structured record on your own
computer. The tool does not upload anything, and it does not file a record it cannot verify.

[![CI](https://github.com/devops-gm88/invoice-capture/actions/workflows/ci.yml/badge.svg)](https://github.com/devops-gm88/invoice-capture/actions/workflows/ci.yml)
**91 unittest tests**, Python 3.11 / 3.12 / 3.13, standard library plus Tesseract; the
opt-in Docling tests skip cleanly when its binary is absent, so the default run stays green
([CI run 46288186791](https://github.com/devops-gm88/invoice-capture/actions/runs/46288186791)
was green on the 72 tests that existed before the Docling backend).
Six synthetic supplier invoices: **48/48** expected field values extracted exactly,
**3 held** by validation (a wrong total, an unreadable date, a duplicate), and **0 silently
filed with wrong numbers**.

```bash
python3 -m invoicecapture fixtures/ --out out/     # Tesseract must be on PATH
```

Scope: printed invoices, any number of pages per PDF (every page is processed by default), one
invoice per page; not handwriting, and not receipts without a total.

## What it does

For each file it renders every page at 300 dpi (PDF through ImageMagick or Ghostscript; a photo
is passed through), reads each page with Tesseract twice, extracts the fields deterministically,
runs five checks, and either files the record or puts it in a review queue with the rule that
failed. `--pages first` limits a PDF to its first page and `--page N` selects one page.

```text
$ python3 -m invoicecapture fixtures/ --out out/
invoice-capture: 6 input(s), 3 filed, 3 held for review

Filed
  01-halton-property.pdf             HALTON PROPERTY SERVICES / HPS-2026-0473 / 403.86
  02-brant-legal.pdf                 BRANT AND CO LEGAL SERVICES / BC-2026-1102 / 579.13
  03-sixth-line-plumbing.pdf         SIXTH LINE PLUMBING / SLP-2026-0891 / 257.64

Held for review (not filed)
  04-oakville-lock-bad-total.pdf  [total_mismatch]
    323.00 + 41.99 = 364.99, printed total 366.99, difference 2.00 (tolerance 0.02)
  05-trafalgar-glass-no-date.pdf  [unreadable_date]
    missing or unreadable: invoice_date
  06-halton-property-rescan.pdf  [duplicate]
    already filed: HALTON PROPERTY SERVICES / HPS-2026-0473
```

The queue is written to `out/queue.json`, one record per input under `out/filed/` and
`out/held/`, and a durable `out/seen.json` ledger is what makes a duplicate a duplicate on the
next run. `--json` prints the queue to stdout; `--csv` prints it as CSV. Exit code is `0` when
every record was filed and `2` when anything was held, so a scheduled run can tell the
difference.

## What it extracts, and how

| Field | Where it comes from |
|---|---|
| `vendor` | the left column of the header band, first line with two or more words and no digits |
| `invoice_no` | the value after `INVOICE NO.` / `INVOICE NUMBER` / `INVOICE #` |
| `invoice_date`, `due_date` | ISO, unambiguous `DD/MM/YYYY`, or `18 November 2026`, after the label |
| `job_po` | the value after `PO / JOB`, `PO NO.`, `JOB NO.` or `PURCHASE ORDER` |
| `subtotal`, `tax`, `total` | the last two-decimal amount on the labelled line |
| `tax_rate` | the percentage on the tax line (informational) |

Everything is labelled-line matching over the OCR word boxes, not a model guess: a field that
does not appear on a labelled line is `null`, never inferred. Two Tesseract segmentation modes
are always run (PSM 4 and PSM 6) because PSM 6 can drop an isolated header line; the reading
that yields more fields wins, and the record says which PSM was used.

## The five checks, and what a failure looks like

| Rule | Fails when | `hold_reason` |
|---|---|---|
| required fields | vendor, number, date, subtotal, tax or total is missing | `missing_field` |
| date | the invoice date is absent or does not parse | `missing_date` / `unreadable_date` |
| totals | `subtotal + tax` differs from `total` by more than 0.02 | `total_mismatch` |
| confidence | a required field's OCR confidence is below 75 (below 90 if the page was upscaled) | `low_confidence` |
| duplicate | the same normalised vendor and invoice number was already filed | `duplicate` |

Each record carries all five results, pass or fail, with a sentence a person can read. The
tests prove the failing branch, not just the passing one: the bad-total fixture is held with
the arithmetic in the detail, the no-date fixture is held as `unreadable_date`, the rescan is
held as `duplicate`, and `--min-confidence 100` turns a clean invoice into a
`low_confidence` hold.

## Languages

English is the default. Tesseract ships its language data separately; install the packs for the
languages you need and pass the code with `--lang`:

```bash
brew install tesseract-lang                     # macOS: every language, then e.g. --lang ben
sudo apt install tesseract-ocr-ben              # Debian/Ubuntu: one pack per language
python3 -m invoicecapture invoices/ --out out/ --lang ben
tesseract --list-langs                           # what is installed here
```

The OCR layer is multilingual; the **field vocabulary is not**. Vendor, dates, `INVOICE`,
`SUBTOTAL`, `HST` and `TOTAL` are recognised from English and Canadian invoice labels
(`invoicecapture/extract.py`). A page in another language will be read, and its fields may be
held for review until the label rules for that language are added. That is a scoped change, not
a switch: it needs real sample invoices and the labels they actually print.

## Optional Docling Backend

[Docling](https://github.com/docling-project/docling) can read the page instead of Tesseract. It
is opt in, and it is not a dependency: `pyproject.toml` is unchanged, no Docling module is
imported, and the default run never reaches it.

```bash
DOCLING=/path/to/docling python3 -m invoicecapture invoices/ --out out/ --backend docling
python3 -m invoicecapture invoices/ --out out/ --backend docling    # when docling is on PATH
```

`DOCLING` is resolved the same way as `TESSERACT`: the variable wins when it names an existing
file, otherwise the binary comes from `PATH`. Docling runs as one subprocess per page
(`docling convert` to DoclingDocument JSON, table structure off), and the adapter rebuilds word
boxes and lines from that JSON, including the header band and label-then-value geometry the
extractor relies on. Extraction and all five checks are the same code for both backends, so a
page is filed or held by identical rules.

One caveat is visible on the record: Docling reports no per word confidence, so the adapter
assigns a fixed 90.0. The confidence rule cannot hold Docling output unless `--min-confidence`
is set above 90; the other four rules still apply in full.

Measured with `scripts/bench_backends.py` on this machine (Tesseract 5.5.4, Docling 2.158.0,
Python 3.14.7, macOS arm64). The committed detail is in
[reports/backend-benchmark.md](reports/backend-benchmark.md) and
[reports/backend-benchmark.json](reports/backend-benchmark.json).

| Set | Backend | Exact fields | Unsafe filings | Median s/page |
|---|---|---|---|---|
| 6 clean fixtures | Tesseract | 48/48 | 0 | 2.40 |
| 6 clean fixtures | Docling | 48/48 | 0 | 20.34 |
| 24 degraded pages | Tesseract | 174/192 | 3 | 1.18 |
| 24 degraded pages | Docling | 178/192 | 1 | 19.72 |

The degraded set is four deterministic variants of every fixture, generated into a temporary
directory: 1.6 degree skew, dimmed low contrast, JPEG quality 35, and a 150 dpi photo style
render. By variant Docling is stronger on low contrast (48/48 against 43/48) and on the 150 dpi
render (46/48 against 40/48), equal on JPEG compression (48/48 both), and weaker on skew
(36/48 against 43/48), where it held all six pages rather than filing three of them with wrong
values. It is also 8 to 17 times slower per page, because every page is a fresh subprocess and
model load, which is why Tesseract stays the default.

`--input-dir <path>` runs both backends on private PDFs and photos and prints aggregate counts
and timings only: no file name is printed, and nothing is written.

## Why 300 dpi is not a preference

The same fixture rendered at 72 dpi is 612 px wide. Upscaled back to 300 dpi it loses the
subtotal line, the fields that remain carry confidences in the low 50s-80s, and the run is held
as `low_confidence`; rendered at 300 dpi the same page extracts **48/48** expected values. The
pixels were not recovered by upscaling (interpolation invents them), so the code records
`"upscaled": true`, needs a higher confidence, and refuses to file on the strength of a guess.
`tests/test_cli.py::LowQualityInputTests` asserts that the 72-dpi page is either held for
confidence or filed with the exactly correct numbers, and never filed with wrong ones.

## Install

Python 3.11 or newer, plus Tesseract. ImageMagick (with Ghostscript on Linux) is needed to read
PDF input and to upscale a small photo; PNG photos that are already high-resolution need neither.

**macOS**

```bash
brew install tesseract imagemagick
```

**Windows**: the code path is the same but this has not been tested by the author (see below).
Install [Tesseract for Windows](https://github.com/UB-Mannheim/tesseract/wiki) and
[ImageMagick](https://imagemagick.org/script/download.php#windows), then set
`TESSERACT=C:\Program Files\Tesseract-OCR\tesseract.exe` if it is not on `PATH`. The auto-detect
path already looks in `C:\Program Files\Tesseract-OCR`.

**Linux**

```bash
sudo apt-get install tesseract-ocr imagemagick ghostscript
```

No `pip install`, no virtualenv, no API key, no model download for the default backend:

```bash
python3 -m invoicecapture invoice.pdf --out out/
python3 -m invoicecapture scan1.jpg scan2.png --out out/ --csv
python3 -m invoicecapture invoices/ --out out/ --json
```

The optional Docling backend (see above) is the one exception: it needs its own binary and
downloads its layout model on first use.

`--offline` exists to be explicit and is the default; `--no-offline` is refused because there is
no online mode. The optional macOS Quartz PDF fallback (pyobjc) is a convenience when
ImageMagick is absent; it is not in the tested path and macOS is not required.

## It is offline by construction, and a test says so

`tests/test_offline.py` parses every module with `ast` and fails on any import of `socket`,
`ssl`, `http`, `urllib`, `requests`, `httpx`, `aiohttp` or a cloud SDK, then runs a real invoice
with `socket.socket`, `socket.create_connection` and `socket.getaddrinfo` replaced by functions
that raise. The invoice still files. `README` says "does not upload anything" because the
built bytes contain nothing that could.

## Determinism

The same inputs and the same starting state produce byte-identical `queue.json` and per-record
JSON: no timestamp, no absolute path, records sorted by file name, keys sorted.
`tests/test_determinism.py` runs the batch twice and compares the bytes; a second run of the
same batch into the same directory holds all three as duplicates, which is the ledger working.

## What is not proven

- Handwriting: not attempted. A handwritten date is `unreadable_date` and is held.
- Multi-page documents: every page of a PDF is processed by default and each page becomes its own
  record (`--pages first` and `--page N` narrow it). This has not been exercised against a real
  multi-page statement; the combined-page fixtures are synthetic.
- Skewed or low-light phone photos: the confidence gate will hold them, but the pass rate is
  unmeasured; the six fixtures are clean, straight, synthetic pages.
- Languages: the field labels are English and Canadian invoice labels. Other languages can be
  read once their Tesseract pack is installed and passed with `--lang`, but the label rules for
  those fields have to be mapped before a record will file.
- Tax shapes other than a single `HST/GST/PST` line at a percentage.
- Windows: supported in code, **untested** by the author. macOS and Linux are what the
  measurements above come from.
- Field accuracy on real supplier invoices: the six fixtures are synthetic and exact by
  construction. **48/48** is a statement about those six pages, not a general OCR accuracy claim.

## Test suite

```bash
python3 -m unittest discover -v
DOCLING=/path/to/docling python3 -m unittest discover -v    # the Docling tests run too
```

Without the `DOCLING` variable (or `docling` on `PATH`) the eight end-to-end Docling tests skip
cleanly, which is how CI stays green on a machine without Docling.

`python3 scripts/report_accuracy.py` prints the per-field table and the held records.

Files: `tests/test_extract.py` (field values and the 48/48 count), `test_validate.py` (each rule
and its failing branch), `test_ocr.py` (TSV parsing, both PSM modes), `test_render.py` (300 dpi,
72-dpi control, passthrough), `test_cli.py` (outputs, exit codes, thresholds, the 72-dpi
quality gate), `test_determinism.py`, `test_offline.py`, `test_fixtures.py` (fixtures and
expectations cannot drift), `test_readme.py` (this file's numbers are measured),
`test_pages.py` (multi-page PDFs, page selection), `test_docling.py` (the opt-in Docling
reading and, when the binary is present, the six fixtures end to end).

Fixtures: `fixtures/invoices.json` is the single source of truth; `fixtures/make_fixtures.py`
renders one HTML page and one PDF per record and derives `fixtures/expected.json`. The rendered
HTML and PDFs are committed, so the tests and CI need no browser.

## Licence

MIT. See `LICENSE`.
