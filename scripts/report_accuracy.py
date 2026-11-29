#!/usr/bin/env python3
"""Print the measured extraction accuracy and the held-record cases.

    python3 scripts/report_accuracy.py

Runs the six committed fixtures through the real pipeline, compares every field
to fixtures/expected.json, and prints one row per held record with the rule that
stopped it. This is the artwork behind the README's 48/48.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from invoicecapture import cli  # noqa: E402

FIELDS = ("vendor", "invoice_no", "invoice_date", "due_date", "job_po",
          "subtotal", "tax", "total")


def normalise(value: object) -> str:
    return "" if value is None else " ".join(str(value).split()).upper()


def main() -> int:
    out = Path(tempfile.mkdtemp(prefix="invoice-accuracy-"))
    queue = cli.run([str(ROOT / "fixtures")], out=out)
    expected = json.loads((ROOT / "fixtures" / "expected.json").read_text())["fixtures"]

    rows = {field: [0, 0] for field in FIELDS}
    for record in queue["filed"] + queue["held"]:
        for field, want in expected[record["file"]]["fields"].items():
            rows[field][1] += 1
            if normalise(record[field]) == normalise(want):
                rows[field][0] += 1

    print(f"{'field':<14}{'exact':>7}{'of':>5}  result")
    for field, (got, total) in rows.items():
        print(f"{field:<14}{got:>7}{total:>5}  {'exact' if got == total else 'MISMATCH'}")
    got = sum(pair[0] for pair in rows.values())
    total = sum(pair[1] for pair in rows.values())
    print(f"{'total':<14}{got:>7}{total:>5}  {got / total * 100:.1f}%")
    print("\nnote: the no-date fixture expects invoice_date = null, so one of the six")
    print("'exact' values is the absence of a read, not a correct read.")

    print("\nheld records")
    for record in queue["held"]:
        print(f"  {record['file']}  [{record['hold_reason']}]  {record['hold_detail']}")
    print(f"\n{queue['summary']['filed']} filed, {queue['summary']['held']} held "
          f"of {queue['summary']['inputs']} inputs")
    return 0 if got == total else 1


if __name__ == "__main__":
    sys.exit(main())
