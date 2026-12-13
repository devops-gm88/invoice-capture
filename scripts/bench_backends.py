#!/usr/bin/env python3
"""Side by side benchmark: the default Tesseract backend against Docling.

    python3 scripts/bench_backends.py
    DOCLING=/path/to/docling python3 scripts/bench_backends.py
    python3 scripts/bench_backends.py --input-dir ~/private-invoices

The clean set is the six committed fixtures. The messy set is four
deterministic degradations of every fixture (slight skew, shadow and low
contrast, heavy JPEG, and a 150 dpi photo style render), generated into a
temporary directory that is never committed. Both backends read the same
rendered pixels and feed the same extraction and validation code.

Results for the clean and messy sets are written to
reports/backend-benchmark.json and reports/backend-benchmark.md. With
--input-dir the run is private: aggregate counts and timings only, printed to
stdout, nothing written and no file names shown.

The messy generation needs ImageMagick. The Docling backend needs the docling
binary and its layout model (downloaded once into HF_HOME on first use).
"""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from invoicecapture import cli, docling_backend, render  # noqa: E402

FIXTURES = ROOT / "fixtures"
REPORTS = ROOT / "reports"
FIELDS = ("vendor", "invoice_no", "invoice_date", "due_date", "job_po",
          "subtotal", "tax", "total")
VARIANTS = {
    "skew": "rotated 1.6 degrees, photo style corners",
    "shadow": "dimmed to 78 percent brightness and 55 percent saturation, low contrast",
    "jpeg": "JPEG quality 35 at 300 dpi",
    "photo150": "rendered at 150 dpi, 0.6 px blur, JPEG quality 70",
}


def normalise(value: object) -> str:
    return "" if value is None else " ".join(str(value).split()).upper()


def expected() -> dict:
    return json.loads((FIXTURES / "expected.json").read_text())["fixtures"]


def magick_binary() -> str:
    found = render.which(render.MAGICK_NAMES)
    if not found:
        raise SystemExit("ImageMagick is required to generate the messy set")
    return found


def magick(binary: str, arguments: list[str], output: Path) -> None:
    result = subprocess.run([binary, *arguments, str(output)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(
            f"ImageMagick failed for {output.name}: {result.stderr.strip()[-400:]}"
        )


def build_messy(work: Path) -> list[dict]:
    """Generate the messy variants in a temporary directory."""
    binary = magick_binary()
    pages = work / "pages"
    messy = work / "messy"
    messy.mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []
    for pdf in sorted(FIXTURES.glob("*.pdf")):
        stem = pdf.stem
        base = render.render(pdf, pages / "300", dpi=300, page=0).path
        half = render.render(pdf, pages / "150", dpi=150, page=0).path
        recipes = (
            ("skew", messy / f"{stem}__skew.png", [
                str(base), "-background", "white", "-alpha", "remove",
                "-alpha", "off", "-rotate", "1.6",
            ]),
            ("shadow", messy / f"{stem}__shadow.png", [
                str(base), "-modulate", "78,55,100",
                "-brightness-contrast", "-12x-18",
            ]),
            ("jpeg", messy / f"{stem}__jpeg.jpg", [
                str(base), "-units", "PixelsPerInch", "-density", "300",
                "-quality", "35",
            ]),
            ("photo150", messy / f"{stem}__photo150.jpg", [
                str(half), "-blur", "0x0.6", "-units", "PixelsPerInch",
                "-density", "150", "-quality", "70",
            ]),
        )
        for variant, output, arguments in recipes:
            magick(binary, arguments, output)
            entries.append({"path": output, "fixture": pdf.name,
                            "variant": variant})
    return entries


def measure(paths: list[Path], backend: str, work: Path) -> tuple[list[dict], list[float]]:
    """Run one backend over every page, timing each page."""
    seen: set[tuple[str, str]] = set()
    records: list[dict] = []
    times: list[float] = []
    for path in paths:
        start = time.perf_counter()
        records.extend(cli.process_path(path, work, seen, backend=backend))
        times.append(time.perf_counter() - start)
    return records, times


def summarise(
    records: list[dict],
    times: list[float],
    fields: dict[str, dict],
    expected_filed: dict[str, bool],
    baseline_reason: dict[str, str | None],
    fixture_of: dict[str, str],
) -> dict:
    exact = total = 0
    filed = held = unsafe = outcome = reason_ok = 0
    expected_holds = 0
    for record in records:
        name = record["file"]
        want = fields[fixture_of[name]]
        wrong = False
        for field in FIELDS:
            total += 1
            if normalise(record[field]) == normalise(want[field]):
                exact += 1
            else:
                wrong = True
        if record["status"] == "filed":
            filed += 1
        else:
            held += 1
        expected_hold = not expected_filed[fixture_of[name]]
        if expected_hold:
            expected_holds += 1
            if record["status"] == "held" and \
                    record["hold_reason"] == baseline_reason[fixture_of[name]]:
                reason_ok += 1
        if (record["status"] == "filed") == (not expected_hold):
            outcome += 1
        if record["status"] == "filed" and (wrong or expected_hold):
            unsafe += 1
    return {
        "pages": len(records),
        "fields_exact": exact,
        "fields_total": total,
        "field_match_percent": round(exact / total * 100, 1) if total else 0.0,
        "filed": filed,
        "held": held,
        "outcome_matches": outcome,
        "expected_holds": expected_holds,
        "reason_matches": reason_ok,
        "unsafe_filings": unsafe,
        "median_seconds_per_page": round(statistics.median(times), 2) if times else 0.0,
        "total_seconds": round(sum(times), 2),
    }


def versions() -> dict:
    data = {"python": platform.python_version(), "platform": platform.platform()}
    tesseract = render.which(("tesseract",))
    if tesseract:
        try:
            out = subprocess.run([tesseract, "--version"], capture_output=True,
                                 text=True, timeout=30).stdout.splitlines()
            data["tesseract"] = (out[0].replace("tesseract", "", 1).strip()
                                 if out else "unknown")
        except (OSError, subprocess.SubprocessError):
            data["tesseract"] = "unknown"
    try:
        binary = docling_backend.find_docling()
        out = subprocess.run([binary, "convert", "--version"], capture_output=True,
                             text=True, timeout=60).stdout.splitlines()
        for line in out:
            if line.startswith("Docling version:"):
                data["docling"] = line.split(":", 1)[1].strip()
            elif line.startswith("Docling Parse version:"):
                data["docling_parse"] = line.split(":", 1)[1].strip()
    except (docling_backend.DoclingError, OSError, subprocess.SubprocessError):
        data["docling"] = "unavailable"
    return data


def fixture_map(entries: list[dict]) -> dict[str, str]:
    return {entry["path"].name: entry["fixture"] for entry in entries}


def fmt_row(cells: list[str], widths: list[int]) -> str:
    return "  ".join(cell.ljust(width) for cell, width in zip(cells, widths))


def table(rows: list[list[str]]) -> list[str]:
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    lines = [fmt_row(rows[0], widths)]
    lines.append(fmt_row(["-" * width for width in widths], widths))
    lines.extend(fmt_row(row, widths) for row in rows[1:])
    return lines


def write_reports(payload: dict) -> tuple[Path, Path]:
    REPORTS.mkdir(exist_ok=True)
    json_path = REPORTS / "backend-benchmark.json"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    md_path = REPORTS / "backend-benchmark.md"
    md_path.write_text(render_markdown(payload))
    return json_path, md_path


def render_markdown(payload: dict) -> str:
    clean = payload["clean"]
    messy = payload["messy"]
    env = payload["environment"]
    lines = [
        "# Backend benchmark: Tesseract and Docling",
        "",
        "Two backends read the same rendered page pixels and feed the same",
        "extraction and validation code. Tesseract is the default and ships with",
        "the tool. Docling is opt in and runs as a subprocess; it is not a project",
        "dependency.",
        "",
        "```bash",
        "DOCLING=/path/to/docling python3 scripts/bench_backends.py",
        "```",
        "",
        f"Tesseract {env.get('tesseract', 'unknown')}, Docling {env.get('docling', 'unknown')},",
        f"Docling Parse {env.get('docling_parse', 'unknown')}, Python {env['python']},",
        f"{env['platform']}.",
        "",
        "Every field is compared exactly against the committed expectation",
        "(8 fields on 6 pages = 48 values). Outcome match counts pages whose",
        "filed or held result is right. Unsafe filings counts pages filed while a",
        "value was wrong or a hold was expected. The Docling median includes one",
        "fresh subprocess and model load per page; Tesseract runs two segmentation",
        "modes in process. Docling reads with table structure off, because the",
        "extractor reads labelled lines rather than tables.",
        "",
        "## Clean fixtures",
        "",
        "```text",
    ]
    rows = [["backend", "exact fields", "filed/held", "outcome", "reason",
             "unsafe", "median s/page"]]
    for backend in ("tesseract", "docling"):
        item = clean[backend]
        rows.append([
            backend,
            f"{item['fields_exact']}/{item['fields_total']}",
            f"{item['filed']}/{item['held']}",
            f"{item['outcome_matches']}/{item['pages']}",
            f"{item['reason_matches']}/{item['expected_holds']}",
            str(item["unsafe_filings"]),
            f"{item['median_seconds_per_page']:.2f}",
        ])
    lines.extend(table(rows))
    lines.append("```")
    lines.append("")
    if "total" in messy:
        lines.append("## Messy fixtures, by degradation")
        lines.append("")
        lines.append("```text")
        rows = [["variant", "tesseract exact", "docling exact", "tesseract held",
                 "docling held", "tesseract unsafe", "docling unsafe"]]
        for variant in VARIANTS:
            left = messy["by_variant"]["tesseract"][variant]
            right = messy["by_variant"]["docling"][variant]
            rows.append([
                variant,
                f"{left['fields_exact']}/{left['fields_total']}",
                f"{right['fields_exact']}/{right['fields_total']}",
                str(left["held"]), str(right["held"]),
                str(left["unsafe_filings"]), str(right["unsafe_filings"]),
            ])
        lines.extend(table(rows))
        lines.append("```")
        lines.append("")
        lines.append("```text")
        rows = [["backend", "exact fields", "filed/held", "outcome", "reason",
                 "unsafe", "median s/page"]]
        for backend in ("tesseract", "docling"):
            item = messy["total"][backend]
            rows.append([
                backend,
                f"{item['fields_exact']}/{item['fields_total']}",
                f"{item['filed']}/{item['held']}",
                f"{item['outcome_matches']}/{item['pages']}",
                f"{item['reason_matches']}/{item['expected_holds']}",
                str(item["unsafe_filings"]),
                f"{item['median_seconds_per_page']:.2f}",
            ])
        lines.extend(table(rows))
        lines.append("```")
        lines.append("")
    lines.extend(render_findings(payload))
    lines.append("")
    lines.append("## Notes")
    lines.append("")
    lines.append("- Docling reports no per word confidence, so the adapter assigns a")
    lines.append("  fixed 90.0. The confidence rule therefore cannot hold Docling output")
    lines.append("  unless the threshold is set above 90; the other four rules apply")
    lines.append("  unchanged.")
    lines.append("- The messy set is generated by the script into a temporary directory,")
    lines.append("  is deterministic, and is not committed.")
    lines.append("- Docling's layout model downloads once on first use. Keep HF_HOME on a")
    lines.append("  writable path when the default cache is not writable.")
    lines.append("")
    return "\n".join(lines)


def render_findings(payload: dict) -> list[str]:
    messy = payload["messy"]
    clean = payload["clean"]
    lines = ["## What the numbers say", ""]
    lines.append(
        f"- Clean pages: Tesseract matched {clean['tesseract']['fields_exact']} of "
        f"{clean['tesseract']['fields_total']} values, Docling matched "
        f"{clean['docling']['fields_exact']} of {clean['docling']['fields_total']}."
    )
    if "total" not in messy:
        lines.append("- The degraded set was skipped (--clean-only).")
        return lines
    lines.append(
        f"- Degraded pages: Tesseract matched {messy['total']['tesseract']['fields_exact']} of "
        f"{messy['total']['tesseract']['fields_total']} values, Docling matched "
        f"{messy['total']['docling']['fields_exact']} of "
        f"{messy['total']['docling']['fields_total']}."
    )
    lines.append(
        f"- Unsafe filings: Tesseract {messy['total']['tesseract']['unsafe_filings']}, "
        f"Docling {messy['total']['docling']['unsafe_filings']} (clean set: "
        f"Tesseract {clean['tesseract']['unsafe_filings']}, "
        f"Docling {clean['docling']['unsafe_filings']})."
    )
    lines.append(
        f"- Median time per page: Tesseract "
        f"{clean['tesseract']['median_seconds_per_page']:.2f} s clean, "
        f"{messy['total']['tesseract']['median_seconds_per_page']:.2f} s degraded; "
        f"Docling {clean['docling']['median_seconds_per_page']:.2f} s clean, "
        f"{messy['total']['docling']['median_seconds_per_page']:.2f} s degraded."
    )
    best_variant = max(
        VARIANTS,
        key=lambda variant: (
            messy["by_variant"]["docling"][variant]["fields_exact"]
            - messy["by_variant"]["tesseract"][variant]["fields_exact"]
        ),
    )
    lines.append(
        f"- The largest Docling advantage on a degraded variant is {best_variant} "
        f"({messy['by_variant']['docling'][best_variant]['fields_exact']} values "
        f"against {messy['by_variant']['tesseract'][best_variant]['fields_exact']} "
        f"of {messy['by_variant']['tesseract'][best_variant]['fields_total']})."
    )
    return lines


def private_run(directory: Path) -> dict:
    files = cli._expand_inputs([str(directory)])
    payload: dict = {"inputs": len(files), "environment": versions(), "backends": {}}
    with tempfile.TemporaryDirectory(prefix="invoice-bench-private-") as tmp:
        work = Path(tmp)
        for backend in ("tesseract", "docling"):
            records, times = measure(files, backend, work)
            reasons: dict[str, int] = {}
            for record in records:
                if record["status"] == "held":
                    reasons[record["hold_reason"]] = reasons.get(record["hold_reason"], 0) + 1
            payload["backends"][backend] = {
                "pages": len(records),
                "filed": sum(1 for record in records if record["status"] == "filed"),
                "held": sum(1 for record in records if record["status"] == "held"),
                "hold_reasons": dict(sorted(reasons.items())),
                "median_seconds_per_page": round(statistics.median(times), 2) if times else 0.0,
            }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input-dir", type=Path,
                        help="private PDFs and photos: aggregate numbers only, "
                             "nothing written and nothing committed")
    parser.add_argument("--clean-only", action="store_true",
                        help="skip the generated messy set")
    args = parser.parse_args(argv)

    if not docling_backend.available():
        print("docling was not found; set DOCLING=/path/to/docling or install it",
              file=sys.stderr)
        return 1

    if args.input_dir is not None:
        try:
            payload = private_run(args.input_dir)
        except cli.CliError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0

    expected_data = expected()
    clean_entries = [{"path": path, "fixture": path.name}
                     for path in sorted(FIXTURES.glob("*.pdf"))]
    if not clean_entries:
        print("no fixtures found", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="invoice-bench-") as tmp:
        work = Path(tmp)
        messy_entries: list[dict] = [] if args.clean_only else build_messy(work)

        clean_fields = {name: expected_data[name]["fields"] for name in
                        [entry["fixture"] for entry in clean_entries]}
        expected_filed = {name: expected_data[name]["expect_hold"] is None
                          for name in clean_fields}
        clean_of = fixture_map(clean_entries)

        clean_records, clean_times = measure([entry["path"] for entry in clean_entries],
                                             "tesseract", work)
        baseline_reason = {record["file"]: record["hold_reason"]
                           for record in clean_records}

        payload: dict = {
            "environment": versions(),
            "clean": {},
            "messy": {"variants": dict(VARIANTS)},
            "notes": [
                "Docling has no per word confidence; the adapter assigns 90.0.",
                "Docling runs with table structure disabled and one subprocess per page.",
                "The messy set is generated into a temporary directory and never committed.",
            ],
        }
        for backend in ("tesseract", "docling"):
            if backend == "tesseract":
                records, times = clean_records, clean_times
            else:
                records, times = measure(
                    [entry["path"] for entry in clean_entries], backend, work)
            payload["clean"][backend] = summarise(
                records, times, clean_fields, expected_filed, baseline_reason, clean_of)

        if messy_entries:
            messy_of = fixture_map(messy_entries)
            messy_fields = {name: clean_fields[name] for name in messy_of.values()}
            for backend in ("tesseract", "docling"):
                records, times = measure([entry["path"] for entry in messy_entries],
                                         backend, work)
                payload["messy"].setdefault("total", {})[backend] = summarise(
                    records, times, messy_fields, expected_filed, baseline_reason,
                    messy_of)
                by_variant = payload["messy"].setdefault("by_variant", {}).setdefault(
                    backend, {})
                for variant in VARIANTS:
                    selected = [entry for entry in messy_entries
                                if entry["variant"] == variant]
                    selected_records = [record for record in records
                                        if record["file"] in {entry["path"].name
                                                              for entry in selected}]
                    index = [i for i, entry in enumerate(messy_entries)
                             if entry["variant"] == variant]
                    selected_times = [times[i] for i in index]
                    by_variant[variant] = summarise(
                        selected_records, selected_times, messy_fields, expected_filed,
                        baseline_reason, messy_of)

    json_path, md_path = write_reports(payload)
    print(f"wrote {json_path.relative_to(ROOT)} and {md_path.relative_to(ROOT)}")
    print(json.dumps(payload["clean"], indent=2, sort_keys=True))
    if "total" in payload["messy"]:
        print(json.dumps(payload["messy"]["total"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
