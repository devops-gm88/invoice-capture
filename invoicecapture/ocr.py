"""Tesseract wrapper: two page-segmentation modes, word boxes, confidence.

PSM 6 ("assume a single uniform block of text") reads a ruled invoice well but
can drop an isolated header block. PSM 4 ("assume a single column of text of
variable sizes") keeps the header. Both are run and the extraction step picks
the reading that yields more fields, so one layout quirk does not lose a page.

Tesseract is the only OCR dependency. No network calls, no model download.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

PSM_MODES = (4, 6)
DEFAULT_TIMEOUT = 120

TESSERACT_NAMES = (
    "tesseract",
    "tesseract.exe",
)
TESSERACT_WINDOWS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)


class OcrError(RuntimeError):
    """Tesseract is missing or failed."""


@dataclass(frozen=True)
class Word:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float
    line: int


@dataclass(frozen=True)
class OcrResult:
    psm: int
    text: str
    words: tuple[Word, ...]
    mean_conf: float
    dpi: int
    lines: tuple[tuple[Word, ...], ...] = field(default=())
    backend: str = "tesseract"

    @property
    def min_conf(self) -> float:
        return min((w.conf for w in self.words), default=0.0)


def find_tesseract() -> str:
    env = os.environ.get("TESSERACT")
    if env and Path(env).exists():
        return env
    for name in TESSERACT_NAMES:
        found = shutil.which(name)
        if found:
            return found
    for candidate in TESSERACT_WINDOWS:
        if Path(candidate).exists():
            return candidate
    raise OcrError(
        "Tesseract was not found. Install it (see README) or set TESSERACT=/path/to/tesseract"
    )


def run(image: Path, psm: int, dpi: int, timeout: int = DEFAULT_TIMEOUT,
        lang: str = "eng") -> OcrResult:
    """Run one PSM mode and parse the TSV word table."""
    binary = find_tesseract()
    env = dict(os.environ)
    env.setdefault("OMP_THREAD_LIMIT", "1")
    command = [
        binary, str(image), "stdout", "--psm", str(psm), "-l", lang,
        "--dpi", str(dpi), "tsv",
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, env=env
        )
    except subprocess.TimeoutExpired as exc:
        raise OcrError(f"Tesseract timed out after {timeout}s") from exc
    if completed.returncode != 0:
        raise OcrError(
            f"Tesseract failed ({completed.returncode}): {completed.stderr.strip()[-800:]}"
        )
    return parse_tsv(completed.stdout, psm, dpi)


def parse_tsv(tsv: str, psm: int, dpi: int) -> OcrResult:
    words: list[Word] = []
    lines: dict[tuple[int, int, int], list[Word]] = {}
    order: list[tuple[int, int, int]] = []
    confidences: list[float] = []
    for index, row in enumerate(tsv.splitlines()):
        if index == 0 or not row.strip():
            continue
        columns = row.split("\t")
        if len(columns) < 12:
            continue
        try:
            level = int(columns[0])
            block, paragraph, line = int(columns[2]), int(columns[3]), int(columns[4])
            left, top, width, height = (int(columns[6]), int(columns[7]),
                                        int(columns[8]), int(columns[9]))
            conf = float(columns[10])
        except ValueError:
            continue
        text = "\t".join(columns[11:]).strip()
        if level != 5 or not text:
            continue
        key = (block, paragraph, line)
        if key not in lines:
            lines[key] = []
            order.append(key)
        word = Word(text, left, top, width, height, conf, len(order) - 1)
        words.append(word)
        lines[key].append(word)
        if conf > 0:
            confidences.append(conf)
    grouped = tuple(
        tuple(sorted(lines[key], key=lambda w: w.left)) for key in order
    )
    text = "\n".join(" ".join(w.text for w in group) for group in grouped)
    mean = round(sum(confidences) / len(confidences), 2) if confidences else 0.0
    return OcrResult(psm=psm, text=text, words=tuple(words), mean_conf=mean,
                     dpi=dpi, lines=grouped)


def recognize(image: Path, dpi: int, timeout: int = DEFAULT_TIMEOUT,
               lang: str = "eng") -> tuple[OcrResult, ...]:
    """Run PSM 4 and PSM 6; the caller chooses by extracted-field coverage."""
    return tuple(run(image, psm, dpi, timeout, lang) for psm in PSM_MODES)
