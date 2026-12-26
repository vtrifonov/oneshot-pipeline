"""ledger-guard: review ledgers are written through run-metrics.py ledger-append only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

BIN = Path(__file__).resolve().parents[1]
LEDGER = "/Users/me/work/superpowers-docs/AB-1/reviews/review-ledger.jsonl"
os.environ["GUARD_FIRE_LOG"] = os.devnull  # denials in these tests never reach the real firing log


def run_hook(tool, **tool_input):
    payload = {"tool_name": tool, "tool_input": tool_input}
    return subprocess.run(["python3", str(BIN / "ledger-guard")], input=json.dumps(payload),
                          text=True, capture_output=True)


def run_hook_directly(tool, **tool_input):
    payload = {"tool_name": tool, "tool_input": tool_input}
    return subprocess.run([str(BIN / "ledger-guard")], input=json.dumps(payload),
                          text=True, capture_output=True)


class LedgerGuardTest(unittest.TestCase):
    def assertDenied(self, result):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("run-metrics.py ledger-append", result.stderr)

    def assertAllowed(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_file_tools_on_a_ledger_are_denied(self):
        self.assertDenied(run_hook("Write", file_path=LEDGER, content="{}\n"))
        self.assertDenied(run_hook("Edit", file_path=LEDGER, old_string="a", new_string="b"))
        self.assertDenied(run_hook("MultiEdit", file_path=LEDGER, edits=[]))

    def test_running_the_file_directly_decides_the_same(self):
        self.assertDenied(run_hook_directly("Write", file_path=LEDGER, content="{}\n"))
        self.assertDenied(run_hook_directly("Bash", command=f"echo x >> {LEDGER}"))
        self.assertAllowed(run_hook_directly("Bash", command=f"cat {LEDGER}"))
        self.assertAllowed(run_hook_directly("Bash", command="ls"))

    def test_file_tools_on_other_files_pass(self):
        self.assertAllowed(run_hook("Write", file_path="/tmp/ab-1/review-runs.jsonl", content="{}\n"))
        self.assertAllowed(run_hook("Edit", file_path="/tmp/ab-1/ledger-notes.md", old_string="a", new_string="b"))

    def test_shell_writes_to_a_ledger_are_denied(self):
        for command in [
            f"echo '{{\"id\": \"C2\"}}' >> {LEDGER}",
            f"printf '%s\\n' x > \"{LEDGER}\"",
            f"jq -c . rec.json | tee -a {LEDGER}",
            f"sed -i '' 's/rejected/accepted/' {LEDGER}",
            f"perl -pi -e 's/a/b/' {LEDGER}",
            f"sd -F rejected accepted {LEDGER}",
            f"python3 -c \"open('{LEDGER}', 'a').write('x')\"",
            "cat batch.jsonl >>review-ledger.jsonl",
        ]:
            with self.subTest(command=command):
                self.assertDenied(run_hook("Bash", command=command))

    def test_reads_copies_and_the_helper_pass(self):
        for command in [
            f"rg -n P8PR2-CX-2 {LEDGER}",
            f"jq -c 'select(.id == \"C2\")' {LEDGER} > /tmp/c2.json",
            f"wc -l {LEDGER}",
            f"cp {LEDGER} /tmp/ab-1/",
            f"python3 ~/.claude/skills/oneshot-pipeline/scripts/run-metrics.py ledger-append {LEDGER} '{{\"id\": \"C3\"}}'",
            f"python3 ~/.claude/skills/oneshot-pipeline/scripts/run-metrics.py ledger-check {LEDGER}",
            "echo done > /tmp/ab-1/notes.txt",
        ]:
            with self.subTest(command=command):
                self.assertAllowed(run_hook("Bash", command=command))

    def test_other_tools_and_bad_input_pass(self):
        self.assertAllowed(run_hook("Agent", description="p7 review", prompt=LEDGER))
        result = subprocess.run(["python3", str(BIN / "ledger-guard")], input="not json", text=True,
                                capture_output=True)
        self.assertAllowed(result)

    def test_a_denial_is_recorded_in_the_firing_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "firings.jsonl"
            with mock.patch.dict(os.environ, {"GUARD_FIRE_LOG": str(log)}):
                self.assertDenied(run_hook("Write", file_path=LEDGER, content="{}\n"))
                self.assertAllowed(run_hook("Write", file_path="/tmp/ab-1/notes.md", content="x"))
            (row,) = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual((row["guard"], row["rule"]), ("ledger-guard", "direct ledger write"))
        self.assertRegex(row["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


if __name__ == "__main__":
    unittest.main()
