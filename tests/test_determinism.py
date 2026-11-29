"""Same input, same bytes; and the duplicate ledger survives a second run."""
from __future__ import annotations

import json
import unittest

from invoicecapture import cli
from tests.support import FIXTURES, fresh_dir


class DeterminismTests(unittest.TestCase):
    def test_two_fresh_runs_write_byte_identical_output(self) -> None:
        first, second = fresh_dir(), fresh_dir()
        cli.run([str(FIXTURES)], out=first)
        cli.run([str(FIXTURES)], out=second)
        self.assertEqual((first / "queue.json").read_bytes(),
                         (second / "queue.json").read_bytes())
        for record in sorted((first / "filed").iterdir()):
            other = second / "filed" / record.name
            self.assertEqual(record.read_bytes(), other.read_bytes(), record.name)
        for record in sorted((first / "held").iterdir()):
            other = second / "held" / record.name
            self.assertEqual(record.read_bytes(), other.read_bytes(), record.name)

    def test_the_queue_has_no_timestamp_or_absolute_path(self) -> None:
        out = fresh_dir()
        cli.run([str(FIXTURES)], out=out)
        text = (out / "queue.json").read_text()
        self.assertNotIn(str(FIXTURES), text)
        self.assertNotIn("timestamp", text)
        json.loads(text)

    def test_a_second_run_of_the_same_batch_holds_the_duplicates(self) -> None:
        out = fresh_dir()
        first = cli.run([str(FIXTURES)], out=out)
        self.assertEqual(first["summary"]["filed"], 3)
        second = cli.run([str(FIXTURES)], out=out)
        self.assertEqual(second["summary"]["filed"], 0)
        self.assertEqual(second["summary"]["hold_reasons"]["duplicate"], 4)


if __name__ == "__main__":
    unittest.main()
