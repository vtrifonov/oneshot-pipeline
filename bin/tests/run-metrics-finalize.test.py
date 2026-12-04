"""Exercise Phase 11 completion and retries without touching real run data."""
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "skills/oneshot-pipeline/scripts/run-metrics.py"
SPEC = importlib.util.spec_from_file_location("run_metrics", SCRIPT)
metrics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(metrics)


class FinalizeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.marks = self.scratch / "marks.tsv"
        self.marks.write_text("2026-12-04T10:00:00Z\tphase\t11\n2026-12-04T10:01:00Z\tdone\n")
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.receipt = self.artifacts / "finalization.json"
        self.pr = "org/repo#2150"
        self.summary = self.artifacts / "run-summary-pr2150.json"
        self.summary.write_text(json.dumps({"run_id": "run-1", "pr": self.pr, "status": "ready"}))
        with (self.root / "metrics.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["pr"])
            writer.writeheader()
            writer.writerow({"pr": self.pr})
        for name in ("review-runs.jsonl", "review-ledger.jsonl"):
            (self.artifacts / name).touch()
        self.enterContext(patch.object(metrics, "SKILL_DIR", self.root))
        self.enterContext(patch.object(metrics, "run_dir", return_value=self.scratch))

    def finalize(self, *extra_prs):
        argv = ["run-metrics.py", "finalize", "slug", "--run-id", "run-1",
                "--mode", "quick", "--lane", "lite", "--artifacts", str(self.artifacts)]
        for pr in (self.pr, *extra_prs):
            argv += ["--pr", pr]
        with patch.object(metrics.sys, "argv", argv):
            return metrics.main()

    def report(self, args):
        totals = dict.fromkeys(("wall_s", "human_wait_s", "idle_s", "output", "total_tokens"), 1)
        data = {"run_id": args.run_id, "window": ["start", metrics.iso(args.cutoff)],
                "sessions": ["session.jsonl"], "agents": 1,
                "rows": [dict(totals, kind="total", messages=1)]}
        (self.scratch / "step-metrics.json").write_text(json.dumps(data))
        return 0

    def test_existing_done_without_summary_for_each_pr_is_incomplete(self):
        with patch.object(metrics, "cmd_report") as report:
            with self.assertRaisesRegex(SystemExit, "org/other#8"):
                self.finalize("org/other#8")
            report.assert_not_called()
        self.assertFalse(self.receipt.exists())

    def test_failed_report_then_retry_keeps_cutoff_and_records_done_once(self):
        with patch.object(metrics, "cmd_report", return_value=1):
            self.assertEqual(self.finalize(), 1)
        pending = json.loads(self.receipt.read_text())
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(self.marks.read_text().count("\tdone"), 1)
        with patch.object(metrics, "cmd_report", side_effect=self.report) as report:
            self.assertEqual(self.finalize(), 0)
            self.assertEqual(self.finalize(), 0)
            self.assertEqual(report.call_count, 1)
        complete = json.loads(self.receipt.read_text())
        self.assertEqual(complete["status"], "complete")
        self.assertEqual(complete["cutoff"], pending["cutoff"])
        self.assertEqual(self.marks.read_text().count("\tdone"), 2)
        self.assertTrue((self.artifacts / "step-metrics.json").exists())
        self.assertEqual(json.loads(self.summary.read_text())["step_metrics_totals"]["agents"], 1)

    def test_existing_receipt_repairs_a_missing_report(self):
        with patch.object(metrics, "cmd_report", side_effect=self.report) as report:
            self.assertEqual(self.finalize(), 0)
            (self.artifacts / "step-metrics.json").unlink()
            self.assertEqual(self.finalize(), 0)
            self.assertEqual(report.call_count, 2)
        self.assertEqual(self.marks.read_text().count("\tdone"), 2)

    def test_real_report_counts_work_after_a_legacy_done_mark(self):
        projects = self.root / "projects"
        session = projects / "repo" / "session.jsonl"
        session.parent.mkdir(parents=True)
        records = [
            {"type": "user", "timestamp": "2026-12-04T10:00:01Z",
             "message": {"content": "run-metrics.py mark slug phase 11"}},
            {"type": "assistant", "timestamp": "2026-12-04T10:01:04Z",
             "message": {"id": "p11", "model": "claude-sonnet-5-5", "usage": {"output_tokens": 15}}},
        ]
        session.write_text("".join(json.dumps(record) + "\n" for record in records))
        with patch.object(metrics, "projects_root", return_value=projects), \
                patch.object(metrics, "now_iso", return_value="2026-12-04T10:02:00Z"):
            self.assertEqual(self.finalize(), 0)
        summary = json.loads(self.summary.read_text())
        self.assertEqual(summary["step_metrics_totals"]["output"], 15)
        self.assertTrue((self.root / "step-metrics.csv").is_file())


if __name__ == "__main__":
    unittest.main()
