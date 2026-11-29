"""Tesseract wrapper: two PSM modes, word boxes, confidence."""
from __future__ import annotations

import unittest

from invoicecapture import ocr
from tests.support import rendered_300

HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def row(line: int, word: int, text: str, left: int, conf: str) -> str:
    return (f"5\t1\t1\t1\t{line}\t{word}\t{left}\t20\t80\t14\t{conf}\t{text}")


CANNED_TSV = "\n".join([
    HEADER,
    row(1, 1, "INVOICE", 100, "96.5"),
    row(1, 2, "NO.", 190, "94.0"),
    row(1, 3, "HPS-2026-0473", 240, "91.5"),
    row(2, 1, "Total", 100, "93.0"),
    row(2, 2, "due", 160, "92.0"),
    row(2, 3, "403.86", 220, "90.0"),
])


class ParseTsvTests(unittest.TestCase):
    def test_words_line_groups_and_text(self) -> None:
        result = ocr.parse_tsv(CANNED_TSV, psm=4, dpi=300)
        self.assertEqual(len(result.words), 6)
        self.assertEqual(len(result.lines), 2)
        self.assertEqual(result.text.splitlines()[0], "INVOICE NO. HPS-2026-0473")
        self.assertEqual(result.text.splitlines()[1], "Total due 403.86")

    def test_confidence_is_the_mean_of_positive_word_confidences(self) -> None:
        result = ocr.parse_tsv(CANNED_TSV, psm=4, dpi=300)
        expected = round(sum([96.5, 94.0, 91.5, 93.0, 92.0, 90.0]) / 6, 2)
        self.assertEqual(result.mean_conf, expected)
        self.assertEqual(result.min_conf, 90.0)

    def test_a_garbage_row_is_skipped_rather_than_crashing(self) -> None:
        tsv = HEADER + "\nnot-a-row\n5\t1\t1\t1\t1\t1\tnope\t20\t80\t14\t90\tX"
        result = ocr.parse_tsv(tsv, psm=6, dpi=300)
        self.assertEqual(result.words, ())
        self.assertEqual(result.mean_conf, 0.0)

    def test_geometry_is_preserved_on_every_word(self) -> None:
        result = ocr.parse_tsv(CANNED_TSV, psm=4, dpi=300)
        self.assertEqual((result.words[0].left, result.words[0].top,
                          result.words[0].width, result.words[0].height),
                         (100, 20, 80, 14))


class TesseractTests(unittest.TestCase):
    def test_both_segmentation_modes_are_run_and_labelled(self) -> None:
        rendered = rendered_300()
        results = ocr.recognize(rendered.path, rendered.dpi)
        self.assertEqual([result.psm for result in results], [4, 6])
        for result in results:
            self.assertGreater(len(result.words), 20)
            self.assertGreater(result.mean_conf, 50)
            self.assertEqual(result.dpi, 300)

    def test_the_tesseract_binary_is_found(self) -> None:
        self.assertTrue(ocr.find_tesseract())


if __name__ == "__main__":
    unittest.main()
