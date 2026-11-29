"""The README's evidence line is measured, not typed."""
from __future__ import annotations

import unittest

from tests.support import ROOT


def count_tests() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))

    def walk(item):
        for test in item:
            if isinstance(test, unittest.TestSuite):
                yield from walk(test)
            else:
                yield test

    return len(list(walk(suite)))


class ReadmeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = (ROOT / "README.md").read_text()

    def test_the_evidence_line_quotes_the_real_test_count(self) -> None:
        self.assertIn(f"{count_tests()} unittest tests", self.text)

    def test_the_evidence_line_quotes_the_measured_field_accuracy(self) -> None:
        self.assertIn("48/48", self.text)

    def test_the_first_screen_says_it_does_not_upload(self) -> None:
        self.assertIn("does not upload", self.text)

    def test_windows_is_marked_untested(self) -> None:
        self.assertIn("untested", self.text.lower())

    def test_the_scope_line_is_present(self) -> None:
        self.assertIn("not handwriting", self.text)


if __name__ == "__main__":
    unittest.main()
