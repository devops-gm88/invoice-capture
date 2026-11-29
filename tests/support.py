"""Shared fixtures for the test suite. One batch run is shared by the tests."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from invoicecapture import cli  # noqa: E402


@lru_cache(maxsize=None)
def batch() -> tuple[dict, Path]:
    """Run all six fixtures once into a fresh output directory."""
    out = Path(tempfile.mkdtemp(prefix="invoice-test-out-"))
    queue = cli.run([str(FIXTURES)], out=out)
    return queue, out


@lru_cache(maxsize=None)
def expected() -> dict:
    return json.loads((FIXTURES / "expected.json").read_text())["fixtures"]


def records_by_file() -> dict[str, dict]:
    queue, _ = batch()
    return {record["file"]: record for record in queue["filed"] + queue["held"]}


def capture(args: list[str]) -> tuple[int, str, str]:
    """Run the CLI in process and capture its streams."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = cli.main(args)
    return code, stdout.getvalue(), stderr.getvalue()


def fresh_dir(prefix: str = "invoice-test-") -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


def normalise(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).upper()


@lru_cache(maxsize=None)
def rendered_300():
    """One 300-dpi render of the first fixture, shared by the OCR and render tests."""
    from invoicecapture import render
    return render.render(FIXTURES / "01-halton-property.pdf", fresh_dir("invoice-render-"))
