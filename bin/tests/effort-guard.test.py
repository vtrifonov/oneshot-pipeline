"""effort-guard: pipeline dispatches carry the model-matrix model and effort."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

BIN = Path(__file__).resolve().parents[1]
os.environ["GUARD_FIRE_LOG"] = os.devnull  # denials in these tests never reach the real firing log


def run_hook(description, model=None, effort=None, prompt="brief", tool="Agent", extra=None, env=None):
    tool_input = {"description": description, "prompt": prompt}
    if model:
        tool_input["model"] = model
    if effort:
        tool_input["effort"] = effort
    payload = {"tool_name": tool, "tool_input": tool_input, **(extra or {})}
    return subprocess.run(["python3", str(BIN / "effort-guard")], input=json.dumps(payload),
                          text=True, capture_output=True, env=env)


def transcript(path, *entries):
    lines = [{"type": "user", "message": {"role": "user", "content": "go"}}]
    for model, effort, sidechain in entries:
        lines.append({"type": "assistant", "isSidechain": sidechain, "effort": effort,
                      "message": {"model": model, "role": "assistant", "content": []}})
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return str(path)


class ControllerCheckTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.env = {**os.environ, "ONESHOT_CONTROLLER_OK_DIR": str(self.root / "ok")}

    def tearDown(self):
        self.temporary.cleanup()

    def dispatch(self, *entries, description="p3 spec-security review"):
        path = transcript(self.root / "session.jsonl", *entries)
        return run_hook(description, model="opus", effort="medium", env=self.env,
                        extra={"transcript_path": path, "session_id": "s-1"})

    def test_opus_controller_at_medium_or_high_passes(self):
        for effort in ("medium", "high"):
            result = self.dispatch(("claude-opus-5-5", effort, False))
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_fable_controller_is_denied_with_the_fix(self):
        result = self.dispatch(("claude-fable-5-2", "medium", False))
        self.assertEqual(result.returncode, 2)
        self.assertIn("model `claude-fable-5-2`", result.stderr)
        self.assertIn("/model opus", result.stderr)
        self.assertIn(str(self.root / "ok" / "s-1"), result.stderr)

    def test_xhigh_controller_is_denied(self):
        result = self.dispatch(("claude-opus-5-5", "xhigh", False))
        self.assertEqual(result.returncode, 2)
        self.assertIn("effort `xhigh`", result.stderr)

    def test_the_latest_main_thread_entry_decides(self):
        # Switched from fable to opus; a later fable subagent entry is not the controller.
        result = self.dispatch(("claude-fable-5-2", "xhigh", False), ("claude-opus-5-5", "medium", False),
                               ("claude-fable-5-2", "high", True))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_user_acceptance_file_lets_the_session_through(self):
        (self.root / "ok").mkdir()
        (self.root / "ok" / "s-1").touch()
        result = self.dispatch(("claude-fable-5-2", "xhigh", False))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_non_pipeline_dispatch_is_not_checked(self):
        result = self.dispatch(("claude-fable-5-2", "xhigh", False), description="Recon the request forms")
        self.assertEqual(result.returncode, 0, result.stderr)


class PrPhaseMarkTest(unittest.TestCase):
    """In a multi-PR run, a `pN PRk` dispatch for phases 6-11 needs PR k's phase N mark first."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.env = {**os.environ, "ONESHOT_CONTROLLER_OK_DIR": str(self.root / "ok"),
                    "ONESHOT_RUN_ROOT": str(self.root / "runs")}
        self.run_dir = self.root / "runs" / "ab-1"
        self.run_dir.mkdir(parents=True)
        self.timeline(2)
        self.marks("2026-12-03T12:00:00Z\tphase\t0", "2026-12-03T14:00:00Z\tphase\t6\tpr=1",
                   "2026-12-03T15:00:00Z\tphase\t7\tpr=1", "2026-12-03T15:20:00Z\tphase\t7\tpr=2")
        self.transcript = self.root / "session.jsonl"
        self.transcript.write_text(json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [
            {"type": "tool_use", "name": "Bash",
             "input": {"command": "python3 ~/.claude/skills/oneshot-pipeline/scripts/run-metrics.py mark ab-1 phase 0"}}
        ]}, "effort": "medium"}) + "\n")

    def tearDown(self):
        self.temporary.cleanup()

    def timeline(self, prs):
        lines = ["approved=request"] + [f"pr-set: {i} org/repo-{i} base=master" for i in range(1, prs + 1)]
        (self.run_dir / "timeline.txt").write_text("\n".join(lines) + "\n")

    def marks(self, *lines):
        (self.run_dir / "marks.tsv").write_text("\n".join(lines) + "\n")

    def dispatch(self, description, model="sonnet", effort="medium", prompt="brief"):
        return run_hook(description, model=model, effort=effort, prompt=prompt, env=self.env,
                        extra={"transcript_path": str(self.transcript), "session_id": "s-1"})

    def test_a_dispatch_in_the_marked_phase_passes(self):
        for description in ("p7 PR2 correctness review", "p7 PR1 fix round", "p7 pr2 recheck P7C-1"):
            with self.subTest(description=description):
                effort = "high" if "review" in description or "recheck" in description else "medium"
                result = self.dispatch(description, model="opus" if effort == "high" else "sonnet", effort=effort)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_dispatch_without_its_phase_mark_is_denied_with_the_command(self):
        result = self.dispatch("p8 PR2 rebase")
        self.assertEqual(result.returncode, 2)
        self.assertIn("PR 2's latest phase mark is phase 7", result.stderr)
        self.assertIn("run-metrics.py mark ab-1 phase 8 --pr 2", result.stderr)

    def test_a_pr_with_no_phase_mark_is_denied(self):
        for description in ("p6 PR3 T1/4 implementer", "p6 PR 3 T1/4 implementer"):
            with self.subTest(description=description):
                result = self.dispatch(description)
                self.assertEqual(result.returncode, 2)
                self.assertIn("PR 3 has no phase mark", result.stderr)

    def test_the_latest_mark_by_time_decides(self):
        self.marks("2026-12-03T16:00:00Z\tphase\t8\tpr=2", "2026-12-03T15:20:00Z\tphase\t7\tpr=2")
        self.assertEqual(self.dispatch("p8 PR2 rebase").returncode, 0)

    def test_single_pr_runs_and_early_phases_are_not_checked(self):
        self.assertEqual(self.dispatch("p5 PR2 plan impl-test review", model="opus").returncode, 0)
        self.timeline(1)
        self.assertEqual(self.dispatch("p8 PR1 rebase").returncode, 0)

    def test_a_session_that_never_marked_a_run_passes(self):
        self.transcript.write_text(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
        self.assertEqual(self.dispatch("p8 PR2 rebase").returncode, 0)

    def test_mark_text_outside_a_bash_call_names_no_run(self):
        # A file the controller wrote quotes another run's mark command; the run is still ab-1.
        with self.transcript.open("a") as fh:
            fh.write(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Write",
                 "input": {"file_path": "/tmp/t.py", "content": "run-metrics.py mark other-run phase 0"}}]}}) + "\n")
            fh.write(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "content": "run-metrics.py mark other-run phase 0"}]}}) + "\n")
        result = self.dispatch("p8 PR2 rebase")
        self.assertEqual(result.returncode, 2)
        self.assertIn("mark ab-1 phase 8 --pr 2", result.stderr)

    def test_a_run_without_marks_passes(self):
        (self.run_dir / "marks.tsv").unlink()
        self.assertEqual(self.dispatch("p8 PR2 rebase").returncode, 0)

    def test_override_lets_a_cross_phase_dispatch_through(self):
        result = self.dispatch("p8 PR2 rebase", prompt="effort-guard: override PR 2 rebase before its Phase 8\n")
        self.assertEqual(result.returncode, 0, result.stderr)


class UnprefixedDispatchTest(unittest.TestCase):
    """While the session's run has no `done` mark, a dispatch without a `pN` prefix is denied."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.env = {**os.environ, "ONESHOT_CONTROLLER_OK_DIR": str(self.root / "ok"),
                    "ONESHOT_RUN_ROOT": str(self.root / "runs")}
        self.run_dir = self.root / "runs" / "ab-2"
        self.run_dir.mkdir(parents=True)
        (self.run_dir / "marks.tsv").write_text("2026-12-03T12:00:00Z\tphase\t0\n2026-12-03T14:00:00Z\tphase\t8\tpr=3\n")
        self.transcript = self.root / "session.jsonl"
        self.transcript.write_text(json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [
            {"type": "tool_use", "name": "Bash",
             "input": {"command": "python3 ~/.claude/skills/oneshot-pipeline/scripts/run-metrics.py mark ab-2 phase 0"}}
        ]}, "effort": "medium"}) + "\n")

    def tearDown(self):
        self.temporary.cleanup()

    def dispatch(self, description, prompt="brief"):
        return run_hook(description, model="sonnet", effort="medium", prompt=prompt, env=self.env,
                        extra={"transcript_path": str(self.transcript), "session_id": "s-1"})

    def test_an_unprefixed_dispatch_during_a_run_is_denied(self):
        for description in ("PR 3 T14-T16 public-api", "PR4 review: correctness", "Recon the request forms"):
            with self.subTest(description=description):
                result = self.dispatch(description)
                self.assertEqual(result.returncode, 2)
                self.assertIn("pipeline run active (ab-2", result.stderr)
                self.assertIn("p<N> [PR<k>]", result.stderr)

    def test_a_prefixed_dispatch_during_a_run_passes(self):
        self.assertEqual(self.dispatch("p8 PR3 rebase").returncode, 0)

    def test_an_unprefixed_dispatch_with_no_run_passes(self):
        self.transcript.write_text(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
        self.assertEqual(self.dispatch("PR 3 T14-T16 public-api").returncode, 0)
        self.assertEqual(run_hook("PR 3 T14-T16 public-api", env=self.env).returncode, 0)

    def test_an_unprefixed_dispatch_without_run_files_passes(self):
        (self.run_dir / "marks.tsv").unlink()
        self.assertEqual(self.dispatch("PR 3 T14-T16 public-api").returncode, 0)

    def test_an_unprefixed_dispatch_after_the_done_mark_passes(self):
        with (self.run_dir / "marks.tsv").open("a") as fh:
            fh.write("2026-12-04T09:00:00Z\tdone\t\n")
        self.assertEqual(self.dispatch("Recon for the next ticket").returncode, 0)

    def test_override_lets_an_unprefixed_dispatch_through(self):
        result = self.dispatch("Recon for the next ticket", prompt="effort-guard: override not run work\nbrief")
        self.assertEqual(result.returncode, 0, result.stderr)


class EffortGuardTest(unittest.TestCase):
    def allowed(self, *args, **kwargs):
        result = run_hook(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)

    def denied(self, pattern, *args, **kwargs):
        result = run_hook(*args, **kwargs)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertRegex(result.stderr, pattern)

    def test_non_pipeline_dispatch_passes_untouched(self):
        self.allowed("Recon supplier request forms")
        self.allowed("pr triage")
        self.allowed("p6 T1/3 implementer", tool="SendMessage")

    def test_missing_model_is_denied(self):
        self.denied(r"passes no `model`", "p9 PR1 body writer", effort="medium")

    def test_denials_are_recorded_in_the_firing_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "firings.jsonl"
            with mock.patch.dict(os.environ, {"GUARD_FIRE_LOG": str(log)}):
                self.denied(r"passes no `model`", "p9 PR1 body writer", effort="medium")
                self.denied(r"model matrix says", "p3 spec-security review", model="opus", effort="low")
                self.allowed("Recon supplier request forms")
            rows = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([(r["guard"], r["rule"]) for r in rows],
                         [("effort-guard", "missing model"), ("effort-guard", "effort differs from the matrix")])

    def test_missing_effort_is_denied_and_names_the_value(self):
        self.denied(r"Pass `effort: medium`", "p3 spec-security review", model="opus")
        self.denied(r"Pass `effort: high`", "p7 PR1 correctness review", model="opus")

    def test_matrix_values_pass(self):
        for description, model, effort in [
            ("p1 design agent", "fable", "high"),
            ("p1 brainstorm design agent", "opus", "high"),
            ("p1 code-state research", "sonnet", "medium"),
            ("p2 spec author", "opus", "medium"),
            ("p3 spec-security review", "opus", "medium"),
            ("p3 recheck security", "opus", "medium"),
            ("p3 spec reviser round-1", "opus", "medium"),
            ("p4 plan author", "fable", "high"),
            ("p4 plan author (opus fallback)", "opus", "high"),
            ("p5 plan impl-test review", "opus", "medium"),
            ("p5 plan reviser round-1", "fable", "high"),
            ("p5 spec amend PSTATE", "opus", "medium"),
            ("p6 T4-5/15 implementer", "sonnet", "medium"),
            ("p6 PR1-1 T4-5/52 task review", "sonnet", "medium"),
            ("p7 PR1 correctness review", "opus", "high"),
            ("p7 recheck P7C-1/2", "opus", "high"),
            ("p7 PR1-1 review fixer", "sonnet", "medium"),
            ("p7 PR3 fix verification review", "sonnet", "medium"),
            ("p8 PR1 rebase", "sonnet", "medium"),
            ("p8 PR1 pre-pr-bot review", "opus", "high"),
            ("p8 recheck P8A-1", "opus", "high"),
            ("p8 PR1 fix P8A-1/2", "sonnet", "medium"),
            ("p9 PR1 body writer", "sonnet", "medium"),
            ("p10 wave-2 fixer", "opus", "high"),
            ("p10 PR3a-1 wave 1 shepherd", "opus", "high"),
            ("p10 triage wave 2", "sonnet", "medium"),
            ("p10 review-wait helper", "haiku", "low"),
            ("p11 bookkeeping", "sonnet", "medium"),
        ]:
            with self.subTest(description=description):
                self.allowed(description, model=model, effort=effort)

    def test_wrong_effort_is_denied(self):
        self.denied(r"model matrix says `medium`", "p3 spec-security review", model="opus", effort="high")
        self.denied(r"model matrix says `high`", "p4 plan author", model="fable", effort="xhigh")
        self.denied(r"model matrix says `high`", "p7 PR1 correctness review", model="opus", effort="medium")
        self.denied(r"model matrix says `low`", "p10 review-wait helper", model="haiku", effort="medium")

    def test_override_allows_a_different_effort_but_not_a_missing_one(self):
        brief = "You are the reviewer.\neffort-guard: override trial of high on the security lens\n"
        self.allowed("p3 spec-security review", model="opus", effort="high", prompt=brief)
        self.denied(r"passes no `effort`", "p3 spec-security review", model="opus", prompt=brief)
        self.denied(r"model matrix says", "p3 spec-security review", model="opus", effort="high",
                    prompt="effort-guard: override")

    def test_opus_implementer_needs_a_named_risk(self):
        self.denied(r"no named risk", "p6 T7/52 implementer", model="opus", effort="medium")
        self.denied(r"no named risk", "p6 T7-9 task review", model="opus", effort="medium")
        self.allowed("p6 T7/52 implementer", model="opus", effort="medium",
                     prompt="(Task 7 of 52)\nComplexity risk: cross-package contract consumed by public-api\n")
        self.allowed("p6 T8-9 implementer (retry)", model="opus", effort="medium",
                     prompt="Escalated after: sonnet attempt left verify-diff red on the reducer test\n")
        self.denied(r"no named risk", "p6 T7/52 implementer", model="opus", effort="medium",
                    prompt="Complexity risk:\n")

    def test_opus_phase_7_fix_round_needs_a_named_risk(self):
        self.denied(r"no named risk", "p7 PR4 fix round", model="opus", effort="medium")
        self.allowed("p7 PR4 fix round", model="sonnet", effort="medium")
        self.allowed("p7 PR4 fix round", model="opus", effort="medium",
                     prompt="Complexity risk: the fix changes the idempotency key shape\n")
        self.allowed("p7 PR1 correctness review", model="opus", effort="high")

    def test_phase_8_pre_pr_review_runs_high_and_its_fix_round_needs_a_named_risk(self):
        self.denied(r"model matrix says `high`", "p8 PR1 pre-pr-bot review", model="opus", effort="medium")
        self.denied(r"no named risk", "p8 PR1 fix P8A-1", model="opus", effort="medium")
        self.allowed("p8 PR1 fix P8A-1", model="opus", effort="medium",
                     prompt="Escalated after: sonnet attempt left the reducer test red\n")

    def test_fable_wave_fixer_needs_an_escalation(self):
        self.denied(r"no escalation", "p10 wave-2 fixer", model="fable", effort="high")
        self.denied(r"no escalation", "p10 wave-2 fixer", model="fable", effort="high",
                    prompt="Complexity risk: contract surface\n")
        self.allowed("p10 wave-3 fixer", model="fable", effort="high",
                     prompt="Escalated after: wave 2, thread 101 reopened by the audit\n")
        self.allowed("p10 wave-2 fixer", model="fable", effort="high",
                     prompt="effort-guard: override measuring fable on first waves\n")
        self.allowed("p10 triage wave 2", model="sonnet", effort="medium")

    def test_sonnet_implementer_needs_no_risk_line(self):
        self.allowed("p6 T4-5/15 implementer", model="sonnet", effort="medium")

    def test_garbage_input_passes(self):
        result = subprocess.run(["python3", str(BIN / "effort-guard")], input="not json", text=True,
                                capture_output=True)
        self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
