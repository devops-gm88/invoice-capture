"""Page handling: multi-page PDFs, page selection, and the OCR language flag."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from invoicecapture import cli, ocr, render
from tests.support import FIXTURES

PDF = FIXTURES / "01-halton-property.pdf"


@unittest.skipUnless(shutil.which("gs"), "Ghostscript is needed to build a two-page PDF")
def two_page_pdf(folder: Path) -> Path:
    out = folder / "two-invoices.pdf"
    subprocess.run(
        ["gs", "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite",
         f"-sOutputFile={out}", str(PDF), str(FIXTURES / "02-brant-legal.pdf")],
        check=True, capture_output=True,
    )
    return out


class PageCountTests(unittest.TestCase):
    def test_a_photo_is_one_page(self) -> None:
        self.assertEqual(render.page_count(FIXTURES / "invoices.json"), 1)

    def test_a_single_page_pdf_is_one_page(self) -> None:
        self.assertEqual(render.page_count(PDF), 1)

    def test_a_two_page_pdf_is_two_pages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(render.page_count(two_page_pdf(Path(tmp))), 2)


class MultiPageRunTests(unittest.TestCase):
    def test_every_page_becomes_a_record_with_its_own_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            queue = cli.run([str(two_page_pdf(folder))], out=folder / "out")
            records = queue["filed"] + queue["held"]
            self.assertEqual(len(records), 2)
            self.assertEqual(sorted(r["page"] for r in records), [0, 1])
            self.assertTrue(all(r["pages"] == 2 for r in records))

    def test_pages_first_limits_the_run_to_one_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            queue = cli.run([str(two_page_pdf(folder))], out=folder / "out", pages="first")
            self.assertEqual(len(queue["filed"] + queue["held"]), 1)

    def test_page_selects_one_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            queue = cli.run([str(two_page_pdf(folder))], out=folder / "out", page=1)
            records = queue["filed"] + queue["held"]
            self.assertEqual([r["page"] for r in records], [1])


class LanguageFlagTests(unittest.TestCase):
    def test_the_language_reaches_the_tesseract_command(self) -> None:
        captured: dict = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            raise ocr.OcrError("stop after capturing the command")

        with mock.patch.object(ocr, "find_tesseract", return_value="tesseract"), \
                mock.patch.object(ocr.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(ocr.OcrError):
                ocr.run(Path("page.png"), 4, 300, lang="ben")
        command = captured["command"]
        self.assertIn("-l", command)
        self.assertEqual(command[command.index("-l") + 1], "ben")


if __name__ == "__main__":
    unittest.main()
