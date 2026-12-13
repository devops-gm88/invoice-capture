"""Opt-in Docling backend: the Docling CLI, run as a subprocess.

Docling is not a dependency of this package and never becomes one. When the
``docling`` binary is installed and selected with ``--backend docling``, this
module converts one rendered page to a DoclingDocument JSON file and rebuilds
the same word/line reading the Tesseract backend produces. ``extract.py``,
``validate.py`` and ``review.py`` then run unchanged, so a page is filed or held
by exactly the same rules whichever backend read it.

Two things to know before trusting a Docling record:

- Docling reports no per word confidence. Every synthetic word carries
  ``SYNTHETIC_CONFIDENCE`` (90.0), which is the stricter of the two confidence
  gates in ``validate.py``. The confidence rule therefore cannot hold a Docling
  record on its own; the other four rules still apply in full.
- Docling's bboxes are in PDF points with a bottom-left origin. They are scaled
  to the rendered pixel page size, so the zone rules in ``extract.py`` (header
  band, label then value on one line) see the same geometry Tesseract sees.

Lookup mirrors ``TESSERACT``: ``DOCLING=/path/to/docling`` wins, otherwise the
binary is taken from ``PATH``. Nothing here imports a network library.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .ocr import OcrResult, Word

DEFAULT_TIMEOUT = 900
SYNTHETIC_CONFIDENCE = 90.0
# Two text items belong to the same line when their vertical spans overlap by
# at least this fraction of the shorter item.
LINE_OVERLAP = 0.4
DOCLING_NAMES = (
    "docling",
    "docling.exe",
)


class DoclingError(RuntimeError):
    """The Docling binary is missing, failed, or emitted nothing usable."""


def find_docling() -> str:
    """Return the Docling executable, or raise DoclingError."""
    env = os.environ.get("DOCLING")
    if env:
        candidate = Path(env).expanduser()
        if candidate.exists():
            return str(candidate)
        raise DoclingError(
            f"DOCLING points at {env}, which does not exist"
        )
    for name in DOCLING_NAMES:
        found = shutil.which(name)
        if found:
            return found
    raise DoclingError(
        "Docling was not found. Install it (see README) or set "
        "DOCLING=/path/to/docling"
    )


def available() -> bool:
    """True when a Docling binary can be located. Used to skip tests."""
    try:
        find_docling()
    except DoclingError:
        return False
    return True


def recognize(
    image: Path,
    width: int,
    height: int,
    dpi: int,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[OcrResult, ...]:
    """Convert one page image and return its reading."""
    binary = find_docling()
    workdir = Path(tempfile.mkdtemp(prefix="docling-"))
    try:
        document = convert(image, workdir, binary, timeout)
        return (parse_document(document, width, height, dpi),)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def convert(
    image: Path,
    workdir: Path,
    binary: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Run the Docling CLI once and load the DoclingDocument JSON it writes."""
    executable = binary or find_docling()
    out = workdir / "out"
    out.mkdir(parents=True, exist_ok=True)
    command = [
        executable, "convert", str(image),
        "--from", "image",
        "--to", "json",
        "--no-tables",
        "--image-export-mode", "placeholder",
        "--quiet",
        "--abort-on-error",
        "--output", str(out),
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired as exc:
        raise DoclingError(f"Docling timed out after {timeout}s") from exc
    except OSError as exc:
        raise DoclingError(f"Docling could not be started: {exc}") from exc
    if completed.returncode != 0:
        raise DoclingError(
            f"Docling failed ({completed.returncode}): "
            f"{completed.stderr.strip()[-800:]}"
        )
    written = sorted(out.rglob("*.json"))
    if not written:
        raise DoclingError(
            "Docling wrote no JSON document: "
            f"{completed.stderr.strip()[-400:] or 'no output'}"
        )
    try:
        return json.loads(written[0].read_text())
    except (OSError, ValueError) as exc:
        raise DoclingError(f"Docling JSON could not be read: {exc}") from exc


def parse_document(document: dict, width: int, height: int, dpi: int) -> OcrResult:
    """Rebuild word boxes and lines from a DoclingDocument JSON export."""
    page = _first_page(document)
    page_width, page_height = _page_size(page)
    items = _text_items(document, page_height)
    if not items:
        raise DoclingError("Docling returned no text for this page")
    sx = width / page_width if page_width else 1.0
    sy = height / page_height if page_height else 1.0

    grouped: list[list[Word]] = []
    words: list[Word] = []
    for index, line in enumerate(_group_lines(items)):
        line_words: list[Word] = []
        for text, left, top, right, bottom in sorted(line, key=lambda i: i[1]):
            line_words.extend(
                _words(text, left * sx, top * sy, right * sx, bottom * sy,
                       index)
            )
        if line_words:
            words.extend(line_words)
            grouped.append(line_words)

    text = "\n".join(" ".join(word.text for word in line) for line in grouped)
    return OcrResult(
        psm=0,
        text=text,
        words=tuple(words),
        mean_conf=SYNTHETIC_CONFIDENCE,
        dpi=dpi,
        lines=tuple(tuple(line) for line in grouped),
        backend="docling",
    )


def _first_page(document: dict) -> dict:
    pages = document.get("pages") or {}
    for key in sorted(pages, key=str):
        return pages[key]
    return {}


def _page_size(page: dict) -> tuple[float, float]:
    size = (page or {}).get("size") or {}
    try:
        return float(size.get("width") or 0.0), float(size.get("height") or 0.0)
    except (TypeError, ValueError):
        return 0.0, 0.0


def _text_items(document: dict, page_height: float) -> list[tuple[str, float, float, float, float]]:
    items: list[tuple[str, float, float, float, float]] = []
    for entry in document.get("texts") or []:
        text = " ".join((entry.get("text") or "").split())
        if not text:
            continue
        provenance = entry.get("prov") or []
        if not provenance:
            continue
        box = provenance[0].get("bbox") or {}
        try:
            left = float(box["l"])
            right = float(box["r"])
            top = float(box["t"])
            bottom = float(box["b"])
        except (KeyError, TypeError, ValueError):
            continue
        if box.get("coord_origin") == "BOTTOMLEFT":
            top, bottom = page_height - top, page_height - bottom
        items.append((text, left, top, right, bottom))
    return items


def _group_lines(
    items: list[tuple[str, float, float, float, float]],
) -> list[list[tuple[str, float, float, float, float]]]:
    lines: list[dict] = []
    for item in sorted(items, key=lambda entry: (entry[2], entry[1])):
        best = None
        best_ratio = 0.0
        for line in lines:
            ratio = _overlap_ratio(item, line["bounds"])
            if ratio > best_ratio:
                best, best_ratio = line, ratio
        if best is not None and best_ratio >= LINE_OVERLAP:
            best["items"].append(item)
            left, top, right, bottom = best["bounds"]
            best["bounds"] = (
                min(left, item[1]), min(top, item[2]),
                max(right, item[3]), max(bottom, item[4]),
            )
        else:
            lines.append({"items": [item],
                          "bounds": (item[1], item[2], item[3], item[4])})
    lines.sort(key=lambda line: (line["bounds"][1], line["bounds"][0]))
    return [line["items"] for line in lines]


def _overlap_ratio(
    item: tuple[str, float, float, float, float],
    bounds: tuple[float, float, float, float],
) -> float:
    overlap = min(item[4], bounds[3]) - max(item[2], bounds[1])
    if overlap <= 0:
        return 0.0
    shorter = min(item[4] - item[2], bounds[3] - bounds[1])
    if shorter <= 0:
        return 0.0
    return overlap / shorter


def _words(
    text: str,
    left: float,
    top: float,
    right: float,
    bottom: float,
    line: int,
) -> list[Word]:
    """Split one text item into words whose x positions follow the item box.

    Docling gives a box per line fragment, not per word. Distributing the words
    across that box keeps every relative position the extractor reads (a left
    column versus a right column, a label versus its value) in the same order
    and proportion as the printed page.
    """
    span = max(right - left, 1.0)
    total = max(len(text), 1)
    height = max(round(bottom - top), 1)
    words: list[Word] = []
    offset = 0
    for token in text.split():
        position = text.find(token, offset)
        if position < 0:
            position = offset
        offset = position + len(token)
        start = left + (position / total) * span
        end = left + ((position + len(token)) / total) * span
        words.append(Word(
            text=token,
            left=int(round(start)),
            top=int(round(top)),
            width=max(1, int(round(end - start))),
            height=height,
            conf=SYNTHETIC_CONFIDENCE,
            line=line,
        ))
    return words
