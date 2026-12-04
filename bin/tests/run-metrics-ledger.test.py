"""run-metrics.py ledger-append and ledger-check: a final disposition never changes."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "skills/oneshot-pipeline/scripts/run-metrics.py"


def run_metrics(*args):
    return subprocess.run(["python3", str(SCRIPT), *args], text=True, capture_output=True)


class LedgerAppendTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.ledger = self.root / "reviews" / "review-ledger.jsonl"

    def tearDown(self):
        self.temporary.cleanup()

    def append(self, *records):
        return run_metrics("ledger-append", str(self.ledger), *(json.dumps(r) for r in records))

    def lines(self):
        return [json.loads(line) for line in self.ledger.read_text().splitlines() if line.strip()]

    def seed(self, *records):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text("".join(json.dumps(r) + "\n" for r in records))

    def test_creates_the_ledger_and_appends_a_finding(self):
        result = self.append({"id": "P3S-1", "severity": "MAJOR", "disposition": "accepted", "status": "open"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.lines(), [{"id": "P3S-1", "severity": "MAJOR", "disposition": "accepted",
                                         "status": "open"}])
        self.assertIn("appended 1 record", result.stdout)

    def test_a_closure_record_on_a_final_finding_appends(self):
        self.seed({"id": "C1", "severity": "MAJOR", "disposition": "accepted", "status": "open"})
        result = self.append({"id": "C1", "status": "closed", "resolution_ref": "abc123"},
                             {"id": "C1", "disposition": "accepted", "verification_ref": "unit"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.lines()), 3)

    def test_changing_a_final_disposition_is_refused_and_nothing_is_written(self):
        self.seed({"id": "P8PR2-CX-2", "severity": "MAJOR", "disposition": "rejected", "status": "closed"})
        before = self.ledger.read_text()
        result = self.append({"id": "OK-1", "severity": "MINOR", "disposition": "accepted"},
                             {"id": "P8PR2-CX-2", "disposition": "accepted", "status": "open"})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.ledger.read_text(), before)
        self.assertIn("P8PR2-CX-2 already has the final disposition `rejected`", result.stderr)
        self.assertIn('"supersedes": "P8PR2-CX-2"', result.stderr)

    def test_question_is_not_a_severity(self):
        result = self.append({"id": "P3D-9", "severity": "question", "disposition": "unresolved", "status": "open"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("P3D-9: `question` is not a severity", result.stderr)
        result = self.append({"id": "P3D-9", "severity": "BLOCKER", "disposition": "unresolved", "status": "open"})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_changing_duplicate_of_on_a_final_finding_is_refused(self):
        self.seed({"id": "A1", "severity": "MAJOR", "disposition": "accepted"},
                  {"id": "S1", "severity": "MAJOR", "disposition": "duplicate", "duplicate_of": "A1"})
        result = self.append({"id": "S1", "duplicate_of": "A2"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("S1 already has the final disposition `duplicate`", result.stderr)

    def test_open_dispositions_may_still_be_decided(self):
        self.seed({"id": "U1", "severity": "MAJOR", "disposition": "unresolved", "status": "open"},
                  {"id": "62:901", "pr": 62, "thread": "901", "severity": "MAJOR", "triage": "FIX", "status": "open"},
                  {"id": "62:901", "disposition": "parked", "status": "open"})
        result = self.append({"id": "U1", "disposition": "accepted", "status": "closed"},
                             {"id": "62:901", "disposition": "fixed", "status": "closed", "resolution_ref": "def456"})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dispositions_and_statuses_come_from_the_policy(self):
        result = self.append({"id": "M1", "severity": "MINOR", "disposition": "accepted-cheap"},
                             {"id": "M2", "severity": "MINOR", "disposition": "accepted", "status": "reopened"})
        self.assertEqual(result.returncode, 1)
        self.assertIn("M1: `disposition` is `accepted-cheap`", result.stderr)
        self.assertIn("M2: `status` is `reopened`", result.stderr)
        self.assertFalse(self.ledger.exists())

    def test_a_duplicate_names_its_canonical_finding(self):
        self.seed({"id": "A1", "severity": "MAJOR", "disposition": "accepted"})
        missing = self.append({"id": "S2", "severity": "MAJOR", "disposition": "duplicate"})
        self.assertEqual(missing.returncode, 1)
        self.assertIn("S2: a duplicate needs `duplicate_of`", missing.stderr)
        self_ref = self.append({"id": "S3", "severity": "MAJOR", "disposition": "duplicate", "duplicate_of": "S3"})
        self.assertEqual(self_ref.returncode, 1)
        self.assertIn("S3: `duplicate_of` names the finding itself", self_ref.stderr)

    def test_a_correction_supersedes_an_earlier_finding(self):
        self.seed({"id": "P8PR2-CX-2", "severity": "MAJOR", "disposition": "rejected", "status": "closed"})
        result = self.append({"id": "P10PR2-W1-1", "severity": "MAJOR", "disposition": "accepted",
                              "supersedes": "P8PR2-CX-2", "status": "open"})
        self.assertEqual(result.returncode, 0, result.stderr)
        unknown = self.append({"id": "X9", "severity": "MAJOR", "disposition": "accepted", "supersedes": "NOPE"})
        self.assertEqual(unknown.returncode, 1)
        self.assertIn("X9: `supersedes` names NOPE, which is not in the ledger", unknown.stderr)
        no_disposition = self.append({"id": "X10", "severity": "MAJOR", "supersedes": "P8PR2-CX-2"})
        self.assertEqual(no_disposition.returncode, 1)
        self.assertIn("X10: a correction carries its own `disposition`", no_disposition.stderr)

    def test_records_from_a_file(self):
        batch = self.root / "batch.jsonl"
        batch.write_text(json.dumps({"id": "B1", "severity": "MINOR", "disposition": "accepted"}) + "\n\n"
                         + json.dumps({"id": "B2", "severity": "MINOR", "disposition": "rejected"}) + "\n")
        result = run_metrics("ledger-append", str(self.ledger), "--from", str(batch))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["id"] for r in self.lines()], ["B1", "B2"])

    def test_a_record_must_be_an_object_with_an_id(self):
        result = run_metrics("ledger-append", str(self.ledger), '{"severity": "MINOR"}', "not json")
        self.assertEqual(result.returncode, 1)
        self.assertIn("record 1: needs a string `id`", result.stderr)
        self.assertIn("record 2: not a JSON object", result.stderr)

    def test_appends_after_a_ledger_without_a_trailing_newline(self):
        self.ledger.parent.mkdir(parents=True)
        self.ledger.write_text(json.dumps({"id": "A1", "severity": "MAJOR", "disposition": "accepted"}))
        result = self.append({"id": "A1", "status": "closed"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.lines()), 2)


class LedgerCheckTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.ledger = Path(self.temporary.name) / "review-ledger.jsonl"

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, *records):
        self.ledger.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records))

    def test_a_clean_ledger_passes(self):
        self.write({"id": "A1", "severity": "MAJOR", "disposition": "accepted", "status": "open"},
                   {"id": "A1", "status": "closed", "resolution_ref": "abc"})
        result = run_metrics("ledger-check", str(self.ledger))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 records, no problems", result.stdout)

    def test_reports_each_problem_with_its_line(self):
        self.write({"id": "C2", "severity": "MAJOR", "disposition": "rejected", "status": "closed"},
                   "{broken",
                   {"id": "C2", "disposition": "accepted", "status": "reopened"})
        result = run_metrics("ledger-check", str(self.ledger))
        self.assertEqual(result.returncode, 1)
        self.assertIn("line 2: not a JSON object", result.stdout)
        self.assertIn("line 3: C2: `status` is `reopened`", result.stdout)
        self.assertIn("line 3: C2 already has the final disposition `rejected`", result.stdout)


if __name__ == "__main__":
    unittest.main()
