"""run-metrics.py report against a synthetic controller transcript and one subagent transcript.

Checks the effort, thinking and latency columns: thinking tokens are deduplicated per API
message (every content block of one message repeats the same usage), thinking time adds up per
block, latency is the api-request entry to the last assistant entry of that request, and the
effort column names the level the entries ran at.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

SCRIPT = Path(__file__).resolve().parents[2] / "skills/oneshot-pipeline/scripts/run-metrics.py"
T0 = "2026-10-20T10:00:"


def assistant(ts, msg_id, model, output, thinking, effort, request, block, think_ms=0, sidechain=False):
    return {
        "type": "assistant", "timestamp": ts, "isSidechain": sidechain, "requestRef": request,
        "apiBlockIndex": block, "effort": effort, "perTurnEffort": effort,
        "thinkingDurationMs": think_ms,
        "message": {"id": msg_id, "model": model, "role": "assistant",
                    "content": [{"type": "text", "text": "x"}],
                    "usage": {"input_tokens": 2, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000,
                              "output_tokens": output, "output_tokens_details": {"thinking_tokens": thinking}}},
    }


def user(ts, text):
    return {"type": "user", "timestamp": ts, "isSidechain": False, "message": {"role": "user", "content": text}}


def request(ts, rid):
    return {"type": "api-request", "id": rid, "timestamp": ts, "params": {"output_config": {"effort": "medium"}}}


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.config = root / "config"
        self.slug = f"rm-test-{uuid.uuid4().hex[:8]}"
        self.marks = Path("/tmp") / self.slug
        self.marks.mkdir()
        (self.marks / "marks.tsv").write_text(
            f"{T0}00Z\tphase\t0\n{T0}20Z\tphase\t6\n2026-10-20T10:01:50Z\tdone\n")
        session = self.config / "projects" / "-proj" / "session-1.jsonl"
        write_jsonl(session, [
            user(f"{T0}01Z", f"python3 run-metrics.py mark {self.slug} phase 0"),
            request(f"{T0}02Z", "req-1"),
            # One API message logged as two blocks with identical usage: 500 output / 200 thinking once.
            assistant(f"{T0}05Z", "msg-1", "claude-opus-5-5", 500, 200, "medium", "req-1", 0, think_ms=1500),
            assistant(f"{T0}08Z", "msg-1", "claude-opus-5-5", 500, 200, "medium", "req-1", 1, think_ms=500),
            user(f"{T0}09Z", [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]),
            request(f"{T0}10Z", "req-2"),
            assistant(f"{T0}14Z", "msg-2", "claude-opus-5-5", 300, 0, "high", "req-2", 0),
            user(f"{T0}25Z", f"python3 run-metrics.py mark {self.slug} phase 6"),
            request(f"{T0}25Z", "req-orphan"),  # retried request with no assistant entry: ignored
            request(f"{T0}26Z", "req-3"),
            assistant(f"{T0}28Z", "msg-3", "claude-opus-5-5", 100, 10, "high", "req-3", 0, think_ms=100),
            # 40s gap ended by an agent notification: idle (agent work), not human wait.
            user("2026-10-20T10:01:08Z", "Another Claude session sent a message:\n<teammate-message>done</teammate-message>"),
            # 35s gap ended by a typed message: human wait.
            user("2026-10-20T10:01:43Z", "continue"),
        ])
        agent_dir = session.parent / "session-1" / "subagents"
        write_jsonl(agent_dir / "agent-a1.jsonl", [
            user(f"{T0}30Z", "(Task 1 of 1) You are the implementer"),
            request(f"{T0}31Z", "req-a1"),
            assistant(f"{T0}33Z", "msg-a1", "claude-sonnet-5-5", 400, 40, "medium", "req-a1", 0, think_ms=700,
                      sidechain=True),
            request(f"{T0}34Z", "req-a2"),
            assistant(f"{T0}40Z", "msg-a2", "claude-sonnet-5-5", 600, 60, "medium", "req-a2", 0, think_ms=1300,
                      sidechain=True),
        ])
        (agent_dir / "agent-a1.meta.json").write_text(json.dumps(
            {"description": "p6 T1 implementer", "name": "general-purpose", "spawnDepth": 1}))
        write_jsonl(agent_dir / "agent-r1.jsonl", [
            user(f"{T0}41Z", "You are the correctness/testing review"),
            request(f"{T0}42Z", "req-r1"),
            assistant(f"{T0}45Z", "msg-r1", "claude-opus-5-5", 800, 300, "high", "req-r1", 0, think_ms=2000,
                      sidechain=True),
        ])
        (agent_dir / "agent-r1.meta.json").write_text(json.dumps(
            {"description": "p7 correctness/testing review", "name": "general-purpose", "spawnDepth": 1}))
        # No pN prefix: falls back to the phase active at its first message (6).
        write_jsonl(agent_dir / "agent-m1.jsonl", [
            user(f"{T0}50Z", "You migrate the fixtures"),
            request(f"{T0}51Z", "req-m1"),
            assistant(f"{T0}53Z", "msg-m1", "claude-sonnet-5-5", 50, 0, "medium", "req-m1", 0, sidechain=True),
        ])
        (agent_dir / "agent-m1.meta.json").write_text(json.dumps(
            {"description": "(Task 2 of 2) fixture migration", "name": "general-purpose", "spawnDepth": 1}))
        self.env = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.config)}

    def tearDown(self):
        shutil.rmtree(self.marks, ignore_errors=True)
        self.temporary.cleanup()

    def report(self, *extra):
        result = subprocess.run(["python3", str(SCRIPT), "report", self.slug, "--no-csv", "--run-id", "rm-test",
                                 *extra], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout, json.loads((self.marks / "step-metrics.json").read_text())["rows"]

    def test_agents_take_their_phase_from_the_dispatch_prefix(self):
        out, all_rows = self.report()
        agents = {r["step"]: r for r in all_rows if r["kind"] == "agent"}
        self.assertEqual((agents["p6 T1 implementer"]["phase"], agents["p6 T1 implementer"]["phase_basis"]),
                         ("6", "prefix"))
        # Dispatched while phase 6 was marked, but the prefix says 7.
        self.assertEqual((agents["p7 correctness/testing review"]["phase"],
                          agents["p7 correctness/testing review"]["phase_basis"]), ("7", "prefix"))
        self.assertEqual((agents["(Task 2 of 2) fixture migration"]["phase"],
                          agents["(Task 2 of 2) fixture migration"]["phase_basis"]), ("6", "mark"))
        phases = {r["phase"]: r for r in all_rows if r["kind"] == "phase"}
        self.assertEqual(phases["6"]["phase_basis"], "mark")
        self.assertEqual(phases["6"]["wall_s"], 90)            # :20 -> done at 1:50, mark-based
        self.assertEqual(phases["6"]["output"], 100 + 1000 + 50)  # controller + implementer + migration, not the reviewer
        self.assertEqual((phases["7"]["phase_basis"], phases["7"]["wall_s"], phases["7"]["output"]), ("prefix", "", 800))
        self.assertTrue(all(r["phase_basis"] == "mark" for r in all_rows if r["kind"] in ("controller", "total")))
        skeleton = [json.loads(line) for line in (self.marks / "review-runs.skeleton.jsonl").read_text().splitlines()]
        self.assertEqual(skeleton[0]["phase"], "7")
        self.assertIn("note: phases named only by dispatch prefixes, never marked (no wall time): ['7']", out)

    def test_run_key_filter_drops_other_runs_agents(self):
        out, all_rows = self.report("--run-key", "T1", "--run-key", "fixture")
        agents = sorted(r["step"] for r in all_rows if r["kind"] == "agent")
        self.assertEqual(agents, ["(Task 2 of 2) fixture migration", "p6 T1 implementer"])
        self.assertNotIn("7", {r["phase"] for r in all_rows})
        self.assertIn("1 agents named no run key and were left out: p7 correctness/testing review", out)
        self.assertIn("controller rows are the whole session", out)

    def test_effort_thinking_and_latency_columns(self):
        out, all_rows = self.report()
        rows = {(r["kind"], r["step"]): r for r in all_rows if r["kind"] != "controller"}
        by_phase = {(r["kind"], r["phase"]): r for r in all_rows if r["kind"] == "controller"}
        p0 = by_phase[("controller", "0")]
        self.assertEqual(p0["messages"], 2)
        self.assertEqual(p0["output"], 800)             # 500 once (two blocks deduplicated) + 300
        self.assertEqual(p0["thinking_tokens"], 200)    # not 400: the second block repeats the usage
        self.assertEqual(p0["thinking_s"], 2)           # 1500 + 500 ms, per block
        self.assertEqual(p0["latency_s"], 10)           # req-1: 02 -> 08 (last block) = 6; req-2: 10 -> 14 = 4
        self.assertEqual(p0["effort"], "medium+high")   # one message each, first seen first
        p6 = by_phase[("controller", "6")]
        self.assertEqual(p6["effort"], "high")
        self.assertEqual(p6["latency_s"], 2)
        self.assertEqual(p6["human_wait_s"], 35)   # only the gap before the typed "continue"
        self.assertEqual(p6["idle_s"], 0)          # the 40s gap before the agent message is under IDLE_GAP_S
        agent = rows[("agent", "p6 T1 implementer")]
        self.assertEqual(agent["effort"], "medium")
        self.assertEqual(agent["thinking_tokens"], 100)
        self.assertEqual(agent["thinking_s"], 2)
        self.assertEqual(agent["latency_s"], 8)         # 31 -> 33 and 34 -> 40
        self.assertEqual(agent["model"], "sonnet-5-5")
        total = next(r for r in rows.values() if r["kind"] == "total")
        self.assertEqual(total["thinking_tokens"], 200 + 10 + 100 + 300)
        self.assertEqual(total["effort"], "medium+high")  # 3 messages each: ties keep first-seen order
        self.assertIn("think", out)
        self.assertIn("[sonnet-5-5 medium]", out)
        skeleton = [json.loads(line) for line in (self.marks / "review-runs.skeleton.jsonl").read_text().splitlines()]
        self.assertEqual(len(skeleton), 1)
        self.assertEqual(skeleton[0]["effort"], "high")
        self.assertEqual(skeleton[0]["thinking_tokens"], 300)

    def test_pr_marks_give_each_pr_its_own_phase_track(self):
        # Run-level 0 and 6, then PR 1 enters 7 at :30 and 10 at :50 while PR 2 enters 6 at 1:00.
        (self.marks / "marks.tsv").write_text(
            f"{T0}00Z\tphase\t0\n{T0}20Z\tphase\t6\n{T0}30Z\tphase\t7\tpr=1\n{T0}50Z\tphase\t10\tpr=1\n"
            "2026-10-20T10:01:00Z\tphase\t6\tpr=2\n2026-10-20T10:01:50Z\tdone\n")
        agent_dir = self.config / "projects" / "-proj" / "session-1" / "subagents"
        (agent_dir / "agent-r1.meta.json").write_text(json.dumps(
            {"description": "p7 PR1 correctness/testing review", "name": "general-purpose", "spawnDepth": 1}))
        (agent_dir / "agent-a1.meta.json").write_text(json.dumps(
            {"description": "p6 PR3 T1 implementer", "name": "general-purpose", "spawnDepth": 1}))
        out, all_rows = self.report()
        phases = {(r["phase"], r["pr"]): r for r in all_rows if r["kind"] == "phase"}
        self.assertEqual(phases[("6", "")]["wall_s"], 10)     # run-level: ends at the next mark of any PR
        self.assertEqual(phases[("7", "1")]["wall_s"], 20)    # :30 -> PR 1's next mark at :50
        self.assertEqual(phases[("10", "1")]["wall_s"], 60)   # :50 -> done; PR 2's mark does not end it
        self.assertEqual(phases[("6", "2")]["wall_s"], 50)    # 1:00 -> done
        self.assertEqual(phases[("7", "1")]["step"], "phase 7 PR1")
        self.assertEqual(phases[("7", "1")]["output"], 800)   # the PR1 reviewer
        self.assertEqual((phases[("6", "3")]["wall_s"], phases[("6", "3")]["output"]), ("", 1000))
        self.assertIn("['6 PR3']", out)
        self.assertIn("phase <N> --pr <K>", out)
        skeleton = [json.loads(line) for line in (self.marks / "review-runs.skeleton.jsonl").read_text().splitlines()]
        self.assertEqual(skeleton[0]["lens"], "code:correctness-testing")

    def test_controller_edits_in_phase_10_are_a_note(self):
        (self.marks / "marks.tsv").write_text(
            f"{T0}00Z\tphase\t0\n{T0}20Z\tphase\t6\n{T0}55Z\tphase\t10\n2026-10-20T10:01:50Z\tdone\n")
        artifacts = Path(self.temporary.name) / "durable"

        def edit(ts, msg_id, name, target):
            entry = assistant(ts, msg_id, "claude-opus-5-5", 10, 0, "medium", f"req-{msg_id}", 0)
            entry["message"]["content"] = [{"type": "tool_use", "id": f"tu-{msg_id}", "name": name,
                                            "input": {"file_path": target}}]
            return entry

        session = self.config / "projects" / "-proj" / "session-1.jsonl"
        with session.open("a") as fh:
            for entry in [
                edit(f"{T0}30Z", "e1", "Edit", "/work/repo/src/Early.ts"),             # Phase 6: not counted
                edit("2026-10-20T10:01:00Z", "e2", "Edit", "/work/repo/src/Fix.ts"),
                edit("2026-10-20T10:01:01Z", "e3", "Edit", "/work/repo/src/Fix.ts"),
                edit("2026-10-20T10:01:02Z", "e4", "Write", "/work/repo/src/Fix.spec.ts"),
                edit("2026-10-20T10:01:03Z", "e5", "Write", f"/tmp/{self.slug}/wave-1.md"),
                edit("2026-10-20T10:01:04Z", "e6", "Edit", str(artifacts / "review-ledger.jsonl")),
            ]:
                fh.write(json.dumps(entry) + "\n")
        out, _ = self.report("--artifacts", str(artifacts))
        self.assertIn("controller edited 2 files inline in Phase 10 (3 edits: Fix.spec.ts, Fix.ts)", out)
        self.assertNotIn("Early.ts", out)
        self.assertNotIn("wave-1.md", out)
        self.assertNotIn("review-ledger", out)

    def test_pr_flag_writes_the_mark(self):
        result = subprocess.run(["python3", str(SCRIPT), "mark", self.slug, "phase", "7", "--pr", "2"],
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.marks / "marks.tsv").read_text().rstrip().endswith("\tphase\t7\tpr=2"))
        bad = subprocess.run(["python3", str(SCRIPT), "mark", self.slug, "start", "p8-gates", "--pr", "2"],
                             env=self.env, text=True, capture_output=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_pause_to_resume_is_excluded_wait(self):
        # Usage-limit stop 10:00:36 -> 10:01:00 inside the 28s -> 1:08 controller gap (an agent
        # notification ends it, so without the pause it is neither human wait nor idle).
        (self.marks / "timeline.txt").write_text(
            "approved=2026-10-20T09:00:00Z\n"
            "PAUSE reason=usage-limit at=2026-10-20T10:00:36Z\n"
            "RESUME at=2026-10-20T10:01:00Z\n")
        out, all_rows = self.report()
        p6 = next(r for r in all_rows if r["kind"] == "controller" and r["phase"] == "6")
        self.assertEqual(p6["human_wait_s"], 24 + 35)   # the pause, plus the typed "continue" gap
        self.assertEqual(p6["idle_s"], 0)
        agents = {r["step"]: r for r in all_rows if r["kind"] == "agent"}
        self.assertEqual(agents["p6 T1 implementer"]["active_s"], 3)   # messages 33 -> 40, less 36 -> 40
        total = next(r for r in all_rows if r["kind"] == "total")
        self.assertEqual(total["human_wait_s"], 59)
        self.assertIn("note: 1 PAUSE/RESUME window in timeline.txt (usage-limit 24s) counted as human_wait_s", out)

    def test_pause_without_resume_runs_to_the_end_of_the_window(self):
        (self.marks / "timeline.txt").write_text(
            "PAUSE reason=api-error at=2026-10-20T10:01:30Z\n"
            "RESUME\n")
        out, all_rows = self.report()
        p6 = next(r for r in all_rows if r["kind"] == "controller" and r["phase"] == "6")
        # 1:08 -> 1:43 ends on a typed message, so the whole gap stays human wait; the pause inside it
        # (1:30 -> the done mark) is not counted twice.
        self.assertEqual(p6["human_wait_s"], 35)
        self.assertIn("(api-error 20s)", out)   # 1:30 -> the done mark at 1:50
        self.assertIn("PAUSE at 2026-10-20T10:01:30Z has no RESUME", out)
        self.assertIn("RESUME line without at=", out)

    def add_agent(self, name, description, ts, output=100):
        agent_dir = self.config / "projects" / "-proj" / "session-1" / "subagents"
        write_jsonl(agent_dir / f"agent-{name}.jsonl", [
            user(ts, "brief"),
            assistant(ts, f"msg-{name}", "claude-sonnet-5-5", output, 0, "medium", f"req-{name}", 0, sidechain=True),
        ])
        (agent_dir / f"agent-{name}.meta.json").write_text(json.dumps(
            {"description": description, "name": "general-purpose", "spawnDepth": 1}))

    def mark(self, *args, env=None):
        return subprocess.run(["python3", str(SCRIPT), "mark", self.slug, *args],
                              env=env or self.env, text=True, capture_output=True)

    def last_mark(self):
        return (self.marks / "marks.tsv").read_text().splitlines()[-1].split("\t")

    def test_task_mark_stores_the_matching_dispatch_description(self):
        result = self.mark("task", "T1", "--agent", "  P6   t1 IMPLEMENTER ")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.last_mark()[1:], ["task", "T1", "p6 T1 implementer"])
        # The pN PRx Tn/m prefix alone is enough; the rest of the text may differ.
        self.add_agent("b1", "p6 PR2a T4-T6/9 implementer", f"{T0}35Z")
        result = self.mark("task", "T5", "--agent", "p6 pr2a t4-t6/9 (tasks 4 to 6)")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.last_mark()[3], "p6 PR2a T4-T6/9 implementer")
        out, all_rows = self.report()
        tasks = sorted(r["step"] for r in all_rows if r["kind"] == "task")
        self.assertEqual(tasks, ["T1 (p6 T1 implementer)", "T5 (p6 PR2a T4-T6/9 implementer)"])
        self.assertNotIn("match no dispatch description", out)

    def test_task_mark_that_matches_no_dispatch_fails_at_mark_time(self):
        before = (self.marks / "marks.tsv").read_text()
        result = self.mark("task", "T1", "--agent", "You are the implementer of task 1 of the plan")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("matches no dispatch description", result.stderr)
        self.assertIn("p6 T1 implementer", result.stderr)   # the candidates are listed
        self.assertEqual((self.marks / "marks.tsv").read_text(), before)

    def test_task_mark_without_transcripts_is_written_with_a_warning(self):
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(Path(self.temporary.name) / "empty")}
        result = self.mark("task", "T1", "--agent", "p6 T1 implementer", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no dispatch descriptions found", result.stderr)
        self.assertEqual(self.last_mark()[3], "p6 T1 implementer")

    def test_report_matches_old_task_marks_by_prefix(self):
        with (self.marks / "marks.tsv").open("a") as fh:
            fh.write(f"{T0}31Z\ttask\tT1\tP6 T1 implementer (backfilled)\n")
        out, all_rows = self.report()
        self.assertEqual([r["step"] for r in all_rows if r["kind"] == "task"], ["T1 (p6 T1 implementer)"])
        self.assertNotIn("match no dispatch description", out)

    def test_pr_index_takes_a_letter_suffix(self):
        (self.marks / "marks.tsv").write_text(
            f"{T0}00Z\tphase\t0\n{T0}20Z\tphase\t6\n{T0}40Z\tphase\t7\tpr=2a\n2026-10-20T10:01:50Z\tdone\n")
        agent_dir = self.config / "projects" / "-proj" / "session-1" / "subagents"
        (agent_dir / "agent-r1.meta.json").write_text(json.dumps(
            {"description": "p7 PR2a correctness/testing review", "name": "general-purpose", "spawnDepth": 1}))
        (agent_dir / "agent-a1.meta.json").write_text(json.dumps(
            {"description": "p6 PR2c T1 implementer", "name": "general-purpose", "spawnDepth": 1}))
        out, all_rows = self.report()
        phases = {(r["phase"], r["pr"]): r for r in all_rows if r["kind"] == "phase"}
        self.assertEqual(phases[("7", "2a")]["step"], "phase 7 PR2a")
        self.assertEqual(phases[("7", "2a")]["output"], 800 + 50)   # the reviewer, and m1 under the mark
        self.assertEqual(phases[("6", "2c")]["output"], 1000)
        agents = {r["step"]: r for r in all_rows if r["kind"] == "agent"}
        self.assertEqual(agents["p6 PR2c T1 implementer"]["pr"], "2c")
        skeleton = [json.loads(line) for line in (self.marks / "review-runs.skeleton.jsonl").read_text().splitlines()]
        self.assertEqual((skeleton[0]["pr"], skeleton[0]["lens"]), ("2a", "code:correctness-testing"))
        self.assertEqual(self.mark("phase", "10", "--pr", "2B").returncode, 0)
        self.assertEqual(self.last_mark()[1:], ["phase", "10", "pr=2b"])
        self.assertNotEqual(self.mark("phase", "10", "--pr", "two").returncode, 0)

    def test_review_skeleton_leaves_out_fixers_probes_and_implementers(self):
        self.add_agent("f1", "p7 PR2c recheck fixes", f"{T0}46Z")
        self.add_agent("f2", "p10 PR2c flaky review-page test", f"{T0}47Z")
        self.add_agent("f3", "p7 PR1 fix C-1 C-2", f"{T0}48Z")
        self.add_agent("f4", "p10 PR1 CI probe for the review job", f"{T0}49Z")
        self.add_agent("r2", "p7 PR1 recheck C-1", f"{T0}52Z")
        self.add_agent("r3", "p8 PR1 pre-pr-aie review", f"{T0}54Z")
        self.report()
        skeleton = [json.loads(line) for line in (self.marks / "review-runs.skeleton.jsonl").read_text().splitlines()]
        self.assertEqual([s["reviewer_id"] for s in skeleton],
                         ["p7 correctness/testing review", "p7 PR1 recheck C-1", "p8 PR1 pre-pr-aie review"])

    def test_agent_started_after_the_done_mark_is_named_in_a_note(self):
        agent_dir = self.config / "projects" / "-proj" / "session-1" / "subagents"
        write_jsonl(agent_dir / "agent-p11.jsonl", [
            user("2026-10-20T10:02:30Z", "brief"),
            assistant("2026-10-20T10:02:30Z", "msg-p11", "claude-sonnet-5-5", 100, 0, "medium", "req-p11", 0,
                      sidechain=True),
        ])
        (agent_dir / "agent-p11.meta.json").write_text(json.dumps(
            {"description": "p11 metrics and run summary", "name": "general-purpose", "spawnDepth": 1}))
        out, all_rows = self.report()
        self.assertNotIn("p11 metrics and run summary", [r["step"] for r in all_rows if r["kind"] == "agent"])
        self.assertIn("1 agent ran after the done mark", out)
        self.assertIn("p11 metrics and run summary", out)

    def test_no_late_agent_note_when_every_agent_ran_before_the_done_mark(self):
        out, _ = self.report()
        self.assertNotIn("after the done mark", out)

    def test_a_description_naming_a_pr_takes_that_prs_phase_track_not_the_latest_mark(self):
        (self.marks / "marks.tsv").write_text(
            f"{T0}00Z\tphase\t0\n{T0}20Z\tphase\t6\n{T0}25Z\tphase\t8\tpr=3\n{T0}28Z\tphase\t10\tpr=4\n"
            "2026-10-20T10:01:50Z\tdone\n")
        agent_dir = self.config / "projects" / "-proj" / "session-1" / "subagents"
        (agent_dir / "agent-m1.meta.json").write_text(json.dumps(
            {"description": "PR 3 T14-T16 public-api", "name": "general-purpose", "spawnDepth": 1}))
        self.add_agent("r4", "PR4 review: correctness", f"{T0}55Z", output=70)
        self.add_agent("n9", "PR 9 notes", f"{T0}56Z", output=30)
        self.add_agent("p3", "p8 PR 3 rebase", f"{T0}57Z", output=20)
        _, all_rows = self.report()
        agents = {r["step"]: r for r in all_rows if r["kind"] == "agent"}
        self.assertEqual({k: agents["PR 3 T14-T16 public-api"][k] for k in ("phase", "pr", "phase_basis")},
                         {"phase": "8", "pr": "3", "phase_basis": "pr"})
        self.assertEqual({k: agents["PR4 review: correctness"][k] for k in ("phase", "pr", "phase_basis")},
                         {"phase": "10", "pr": "4", "phase_basis": "pr"})
        self.assertEqual((agents["PR 9 notes"]["phase"], agents["PR 9 notes"]["pr"],
                          agents["PR 9 notes"]["phase_basis"]), ("10", "4", "mark"))
        self.assertEqual((agents["p8 PR 3 rebase"]["pr"], agents["p8 PR 3 rebase"]["phase_basis"]), ("3", "prefix"))
        phases = {(r["phase"], r["pr"]): r for r in all_rows if r["kind"] == "phase"}
        self.assertEqual(phases[("8", "3")]["output"], 50 + 20)
        skeleton = [json.loads(line) for line in (self.marks / "review-runs.skeleton.jsonl").read_text().splitlines()]
        self.assertIn(("PR4 review: correctness", "4"), [(s["reviewer_id"], s["pr"]) for s in skeleton])

    def test_merged_mark_ends_the_prs_phase_track_and_later_time_goes_to_the_open_one(self):
        (self.marks / "marks.tsv").write_text(
            f"{T0}00Z\tphase\t0\n{T0}20Z\tphase\t6\n{T0}30Z\tphase\t10\tpr=1\n{T0}40Z\tphase\t7\tpr=2\n")
        self.assertEqual(self.mark("merged", "--pr", "2", "--at", "2026-10-20T10:01:00Z").returncode, 0)
        self.assertEqual(self.last_mark(), ["2026-10-20T10:01:00Z", "merged", "", "pr=2"])
        with (self.marks / "marks.tsv").open("a") as fh:
            fh.write("2026-10-20T10:01:50Z\tdone\n")
        _, all_rows = self.report()
        phases = {(r["phase"], r["pr"]): r for r in all_rows if r["kind"] == "phase"}
        self.assertEqual(phases[("7", "2")]["wall_s"], 20)
        self.assertEqual(phases[("10", "1")]["wall_s"], 80)
        self.assertEqual(phases[("7", "2")]["human_wait_s"], 0)
        self.assertEqual(phases[("10", "1")]["human_wait_s"], 35)

    def test_merged_mark_needs_a_pr_and_no_label(self):
        self.assertNotEqual(self.mark("merged").returncode, 0)
        self.assertNotEqual(self.mark("merged", "7", "--pr", "2").returncode, 0)
        self.assertIn("phase or merged", self.mark("start", "p8-gates", "--pr", "2").stderr)

    def test_csv_carries_the_new_columns(self):
        csv_path = Path(self.temporary.name) / "step-metrics.csv"
        result = subprocess.run(["python3", str(SCRIPT), "report", self.slug, "--csv", str(csv_path),
                                 "--run-id", "rm-test"], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        header = csv_path.read_text().splitlines()[0].split(",")
        for column in ("effort", "thinking_tokens", "thinking_s", "latency_s", "phase_basis", "pr"):
            self.assertIn(column, header)


if __name__ == "__main__":
    unittest.main()
