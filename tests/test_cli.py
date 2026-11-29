"""The command line: outputs, exit codes, the review queue, and flags."""
from __future__ import annotations

import csv
import io
import json
import shutil
import unittest
from pathlib import Path

from invoicecapture import render
from tests.support import FIXTURES, batch, capture, expected, fresh_dir, normalise

FIELDS = ("vendor", "invoice_no", "invoice_date", "due_date", "job_po",
          "subtotal", "tax", "total")


class BatchTests(unittest.TestCase):
    def test_six_inputs_become_three_filed_and_three_held(self) -> None:
        queue, _ = batch()
        self.assertEqual(queue["summary"]["inputs"], 6)
        self.assertEqual(queue["summary"]["filed"], 3)
        self.assertEqual(queue["summary"]["held"], 3)
        self.assertEqual(queue["summary"]["hold_reasons"],
                         {"duplicate": 1, "total_mismatch": 1, "unreadable_date": 1})

    def test_the_review_queue_names_the_rule_that_failed(self) -> None:
        queue, _ = batch()
        held = {record["file"]: record for record in queue["held"]}
        mismatch = held["04-oakville-lock-bad-total.pdf"]
        self.assertEqual(mismatch["hold_reason"], "total_mismatch")
        self.assertIn("366.99", mismatch["hold_detail"])
        self.assertEqual([check["rule"] for check in mismatch["failed_checks"]], ["totals"])
        duplicate = held["06-halton-property-rescan.pdf"]
        self.assertEqual(duplicate["hold_reason"], "duplicate")
        self.assertIn("HPS-2026-0473", duplicate["hold_detail"])
        no_date = held["05-trafalgar-glass-no-date.pdf"]
        self.assertEqual(no_date["hold_reason"], "unreadable_date")

    def test_every_filed_record_carries_the_checks_that_passed(self) -> None:
        queue, _ = batch()
        for record in queue["filed"]:
            self.assertEqual(len(record["checks"]), 5)
            self.assertTrue(all(check["ok"] for check in record["checks"]))
            self.assertEqual(record["failed_checks"], [])
            self.assertEqual(record["ocr"]["psm"], 4)

    def test_output_files_are_written_including_a_durable_seen_ledger(self) -> None:
        _, out = batch()
        self.assertTrue((out / "queue.json").exists())
        self.assertTrue((out / "filed" / "01-halton-property.json").exists())
        self.assertTrue((out / "held" / "04-oakville-lock-bad-total.json").exists())
        seen = json.loads((out / "seen.json").read_text())
        self.assertEqual(len(seen["invoices"]), 3)


class FlagTests(unittest.TestCase):
    def test_json_on_stdout_is_the_whole_queue_and_nothing_else(self) -> None:
        out = fresh_dir()
        code, stdout, stderr = capture([str(FIXTURES), "--out", str(out), "--json"])
        self.assertEqual(code, 2)
        queue = json.loads(stdout)
        self.assertEqual(queue["summary"]["held"], 3)
        self.assertIn("Held for review", stderr)

    def test_csv_lists_every_record_with_a_status_column(self) -> None:
        out = fresh_dir()
        code, _, _ = capture([str(FIXTURES), "--out", str(out), "--csv"])
        self.assertEqual(code, 2)
        rows = list(csv.DictReader(io.StringIO((out / "invoices.csv").read_text())))
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0]["file"], "01-halton-property.pdf")
        self.assertEqual({row["status"] for row in rows}, {"filed", "held"})
        self.assertTrue((out / "invoices.csv").exists())

    def test_a_clean_directory_exits_zero(self) -> None:
        clean = fresh_dir()
        shutil.copy(FIXTURES / "01-halton-property.pdf", clean / "one.pdf")
        code, _, _ = capture([str(clean), "--out", str(fresh_dir())])
        self.assertEqual(code, 0)

    def test_no_offline_is_refused_because_no_online_mode_exists(self) -> None:
        code, _, stderr = capture([str(FIXTURES), "--no-offline"])
        self.assertEqual(code, 1)
        self.assertIn("never opens a socket", stderr)

    def test_a_missing_input_is_usage_error_not_a_silent_skip(self) -> None:
        code, _, stderr = capture(["/definitely/not/here.pdf"])
        self.assertEqual(code, 1)
        self.assertIn("no such file", stderr)

    def test_the_confidence_threshold_is_live(self) -> None:
        clean = fresh_dir()
        shutil.copy(FIXTURES / "01-halton-property.pdf", clean / "one.pdf")
        out = fresh_dir()
        code, stdout, _ = capture([str(clean), "--out", str(out), "--min-confidence", "100",
                                   "--json"])
        self.assertEqual(code, 2)
        queue = json.loads(stdout)
        self.assertEqual(queue["held"][0]["hold_reason"], "low_confidence")


@unittest.skipUnless(render.which(render.MAGICK_NAMES), "ImageMagick required")
class LowQualityInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import subprocess
        cls.work = fresh_dir("invoice-quality-")
        cls.png = cls.work / "page-72.png"
        subprocess.run([
            render.which(render.MAGICK_NAMES), "-density", "72",
            f"{FIXTURES / '01-halton-property.pdf'}[0]",
            "-background", "white", "-alpha", "remove", "-alpha", "off", str(cls.png),
        ], check=True)
        from invoicecapture import cli
        cls.out = fresh_dir()
        cls.queue = cli.run([str(cls.png)], out=cls.out)

    def test_the_low_resolution_input_is_flagged_on_the_record(self) -> None:
        record = (self.queue["filed"] + self.queue["held"])[0]
        self.assertTrue(record["render"]["upscaled"])
        self.assertEqual(record["render"]["source_width"], 612)

    def test_it_is_held_for_confidence_or_filed_with_the_right_numbers(self) -> None:
        record = (self.queue["filed"] + self.queue["held"])[0]
        if record["status"] == "filed":
            for field in FIELDS:
                self.assertEqual(normalise(record[field]),
                                 normalise(expected()["01-halton-property.pdf"]["fields"][field]),
                                 field)
        else:
            self.assertEqual(record["hold_reason"], "low_confidence")


if __name__ == "__main__":
    unittest.main()
