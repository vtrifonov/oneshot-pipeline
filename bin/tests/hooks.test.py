"""PreToolUse guard hooks: run each with a synthetic payload, no real config touched."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1]
os.environ["GUARD_FIRE_LOG"] = os.devnull  # denials in these tests never reach the real firing log


def run_hook(script, command, agent=None, cwd="/Users/x/work/repo"):
    payload = {"cwd": cwd, "tool_input": {"command": command}}
    if agent:
        payload["agent_id"] = agent
    return subprocess.run(["bash", str(BIN / script)], input=json.dumps(payload),
                          text=True, capture_output=True)


class SubagentGuardTest(unittest.TestCase):
    S = "subagent-guard.sh"

    def test_main_session_untouched(self):
        self.assertEqual(run_hook(self.S, "rm -rf build").returncode, 0)
        self.assertEqual(run_hook(self.S, "cat <<EOF\nx\nEOF").returncode, 0)

    def test_background_and_monitor_denied(self):
        def run(payload):
            return subprocess.run(["bash", str(BIN / self.S)], input=json.dumps(payload), text=True, capture_output=True)
        bg = {"tool_name": "Bash", "agent_id": "a1", "tool_input": {"command": "npx vitest run", "run_in_background": True}}
        self.assertEqual(run(bg).returncode, 2)
        mon = {"tool_name": "Monitor", "agent_id": "a1", "tool_input": {"command": "tail -f x.log", "description": "d"}}
        self.assertEqual(run(mon).returncode, 2)
        ws = {"tool_name": "Monitor", "agent_id": "a1", "tool_input": {"ws": {"url": "wss://x"}, "description": "d"}}
        self.assertEqual(run(ws).returncode, 2)
        self.assertEqual(run({**ws, "agent_id": None}).returncode, 0)

    def test_background_ios_and_test_runners_denied(self):
        for c in ("xcodebuild test -scheme X", "npm run test:ios", "node scripts/ios.mjs test", "node --test", "npm test", "npx jest"):
            p = {"tool_name": "Bash", "agent_id": "a1", "tool_input": {"command": c, "run_in_background": True}}
            r = subprocess.run(["bash", str(BIN / self.S)], input=json.dumps(p), text=True, capture_output=True)
            self.assertEqual(r.returncode, 2, c)
            self.assertIn("FOREGROUND", r.stderr)

    def test_other_session_scratchpad_read_denied(self):
        def run(command, agent="a1"):
            p = {"tool_name": "Bash", "session_id": "sess-own", "tool_input": {"command": command}}
            if agent:
                p["agent_id"] = agent
            return subprocess.run(["bash", str(BIN / self.S)], input=json.dumps(p), text=True, capture_output=True)
        other = "/private/tmp/claude-502/-proj/sess-other/scratchpad/out.txt"
        own = "/private/tmp/claude-502/-proj/sess-own/scratchpad/out.txt"
        for c in (f"tail -n 50 {other}", f"cat {other}", f'rg "FAIL" {other}', f"head {other.replace('/private', '')}"):
            r = run(c)
            self.assertEqual(r.returncode, 2, c)
            self.assertIn("worktree", r.stderr)
        self.assertEqual(run(f"tail -n 50 {own}").returncode, 0)
        self.assertEqual(run("tail -n 50 /tmp/probe.txt").returncode, 0)
        self.assertEqual(run(f"tail {other}", agent=None).returncode, 0)

    def test_rm_outside_scratch_denied(self):
        r = run_hook(self.S, "rm -f src/x.ts", agent="a1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Report the path to the controller", r.stderr)

    def test_rm_in_scratch_allowed(self):
        self.assertEqual(run_hook(self.S, "rm /private/tmp/claude-1/s/scratchpad/p.txt", agent="a1").returncode, 0)
        self.assertEqual(run_hook(self.S, "rm -f /tmp/probe.txt", agent="a1").returncode, 0)

    def test_quoted_scratch_operand_allowed(self):
        self.assertEqual(run_hook(self.S, 'rm "/private/tmp/claude-1/s/scratchpad/p q.txt"', agent="a1").returncode, 0)
        self.assertEqual(run_hook(self.S, "rm '/tmp/probe.txt'", agent="a1").returncode, 0)

    def test_recursive_rm_denied_even_in_scratch(self):
        for c in ("rm -r /tmp/probe", "rm -rf /tmp/probe", "rm -fr /tmp/probe", "rm -Rf /tmp/probe", "rm --recursive /tmp/probe"):
            r = run_hook(self.S, c, agent="a1")
            self.assertEqual(r.returncode, 2, c)
            self.assertIn("prompt even in scratch", r.stderr)

    def test_find_delete_denied(self):
        self.assertEqual(run_hook(self.S, "find . -name '*.bak' -delete", agent="a1").returncode, 2)
        self.assertEqual(run_hook(self.S, "find -L . -type f -delete", agent="a1").returncode, 2)
        self.assertEqual(run_hook(self.S, "find . -name '*.bak' -exec rm {} \\;", agent="a1").returncode, 2)

    def test_mixed_quotes_do_not_hide_a_command(self):
        self.assertEqual(run_hook(self.S, "echo \"it's\" && rm -rf 'x'", agent="a1").returncode, 2)
        self.assertEqual(run_hook(self.S, "echo 'say \"hi\"' && rm -rf x", agent="a1").returncode, 2)
        self.assertEqual(run_hook(self.S, "echo \"it's\" && rg 'rm -rf' src", agent="a1").returncode, 0)

    def test_other_delete_spellings_denied(self):
        for c in ("ls | xargs rm -f", "echo $(rm -rf src)", "if true; then rm -rf src; fi", "command rm src/x",
                  "/bin/rm src/x", "\\rm src/x", "bash -c 'rm -rf src'", "timeout 300 rm -f src/x", "nohup rm src/x"):
            self.assertEqual(run_hook(self.S, c, agent="a1").returncode, 2, c)

    def test_git_global_options_normalized(self):
        for c in ("git -C /wt checkout -- src/x.ts", "git -C /wt stash", "git -C /wt reset --hard HEAD",
                  "git -C /wt worktree add ../x feat", "git -c core.pager=cat -C /wt restore f",
                  "git checkout HEAD -- f", "git checkout main -- .", "git reset HEAD~1 --hard",
                  "git switch --discard-changes", "timeout 300 git checkout -- ."):
            self.assertEqual(run_hook(self.S, c, agent="a1").returncode, 2, c)
        for c in ("git -C /wt stash list", "git stash show", "git -C /wt checkout -b feat", "git -C /wt status", "git -C /wt switch feat"):
            self.assertEqual(run_hook(self.S, c, agent="a1").returncode, 0, c)

    def test_rm_inside_quoted_string_passes(self):
        self.assertEqual(run_hook(self.S, 'rg "rm -rf" src', agent="a1").returncode, 0)

    def test_heredoc_and_newline_denied(self):
        self.assertEqual(run_hook(self.S, "cat <<EOF > f\nx\nEOF", agent="a1").returncode, 2)
        r = run_hook(self.S, "echo a\necho b", agent="a1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Write tool", r.stderr)

    def test_inline_interpreter_denied(self):
        r = run_hook(self.S, "python3 -c 'print(1)'", agent="a1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("python3 -I", r.stderr)
        self.assertEqual(run_hook(self.S, "python3 -I /tmp/s.py", agent="a1").returncode, 0)

    def test_git_revert_denied(self):
        for c in ("git checkout -- src/x.ts", "git restore src/x.ts", "git stash", "git clean -fd", "git reset --hard HEAD"):
            self.assertEqual(run_hook(self.S, c, agent="a1").returncode, 2, c)
        self.assertEqual(run_hook(self.S, "git checkout -b feat", agent="a1").returncode, 0)

    def test_worktree_add_denied(self):
        r = run_hook(self.S, "git worktree add ../x feat", agent="a1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("wt-create", r.stderr)

    def test_segments_and_wrappers(self):
        self.assertEqual(run_hook(self.S, "cd /tmp; CI=1 ctx-wire run rm -f src/x", agent="a1").returncode, 2)
        self.assertEqual(run_hook(self.S, "ls | rm -f src/x", agent="a1").returncode, 2)


class SdGuardTest(unittest.TestCase):
    S = "sd-guard.sh"

    def test_single_line_literal_main_allowed(self):
        self.assertEqual(run_hook(self.S, "sd -F -- 'old' 'new' src/x.ts").returncode, 0)

    def test_multiline_pattern_denied(self):
        r = run_hook(self.S, r"sd 'a,\nb' '' src/x.ts")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Edit tool", r.stderr)

    def test_template_literal_replacement_denied(self):
        self.assertEqual(run_hook(self.S, "sd 'x' '${id}' src/x.ts").returncode, 2)
        self.assertEqual(run_hook(self.S, r"sd '\z' 'tail' f").returncode, 2)
        self.assertEqual(run_hook(self.S, r"sd '[\s\S]*?x' 'y' f").returncode, 2)

    def test_regex_brace_without_fixed_denied(self):
        self.assertEqual(run_hook(self.S, r"sd 'a\{' 'b' f").returncode, 2)
        self.assertEqual(run_hook(self.S, r"sd -F 'a\{' 'b' f").returncode, 0)

    def test_bare_dollar_name_replacement_denied(self):
        r = run_hook(self.S, "sd 'oldName' '$newName' f")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Edit tool", r.stderr)
        self.assertEqual(run_hook(self.S, "sd -F 'oldName' '$newName' f").returncode, 0)

    def test_subagent_sd_always_denied(self):
        r = run_hook(self.S, "sd -F -- 'old' 'new' f", agent="a1")
        self.assertEqual(r.returncode, 2)

    def test_non_sd_passes(self):
        self.assertEqual(run_hook(self.S, "echo 'sd is \\n fine in text'").returncode, 0)

    def test_only_the_sd_segment_is_checked(self):
        self.assertEqual(run_hook(self.S, "sd -F 'a' 'b' f && echo \"${HOME}\"").returncode, 0)
        self.assertEqual(run_hook(self.S, "rg 'x|sd \\(' f").returncode, 0)
        self.assertEqual(run_hook(self.S, "printf '%s\\n' 'M5 sd-guard: rg x|sd \\(' >> log; echo \"${HOME}\"").returncode, 0)
        self.assertEqual(run_hook(self.S, r"sd 'a\{' 'b' f -F").returncode, 0)
        self.assertEqual(run_hook(self.S, r"grep -F x f | sd 'a\(' 'b' f").returncode, 2)
        self.assertEqual(run_hook(self.S, "FOO=1 sd -F 'a' 'b' f", agent="a1").returncode, 2)


class FiringLogTest(unittest.TestCase):
    """Each denial appends one record to GUARD_FIRE_LOG; an allowed call appends nothing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "firings.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def fire(self, script, command, agent=None, cwd="/Users/x/work/repo", log=None):
        payload = {"cwd": cwd, "tool_name": "Bash", "tool_input": {"command": command}}
        if agent:
            payload["agent_id"] = agent
        env = {**os.environ, "GUARD_FIRE_LOG": str(log or self.log)}
        return subprocess.run(["bash", str(BIN / script)], input=json.dumps(payload), text=True,
                              capture_output=True, env=env).returncode

    def rows(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_subagent_guard_denial_is_recorded(self):
        self.assertEqual(self.fire("subagent-guard.sh", "cat <<EOF\nx\nEOF", agent="a1"), 2)
        (row,) = self.rows()
        self.assertEqual(row["guard"], "subagent-guard")
        self.assertEqual(row["rule"], "No multi-line bash or heredocs in subagents")
        self.assertIs(row["subagent"], True)
        self.assertRegex(row["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_rule_leaves_out_the_offending_operand(self):
        self.assertEqual(self.fire("subagent-guard.sh", "rm -rf build", agent="a1"), 2)
        self.assertEqual(self.rows()[0]["rule"], "Recursive deletes prompt even in scratch")

    def test_allowed_call_records_nothing(self):
        self.assertEqual(self.fire("subagent-guard.sh", "ls", agent="a1"), 0)
        self.assertEqual(self.fire("sd-guard.sh", "sd -F -- 'old' 'new' f"), 0)
        self.assertEqual(self.rows(), [])

    def test_sd_guard_denial_in_the_main_session_is_recorded(self):
        self.assertEqual(self.fire("sd-guard.sh", "sd 'x' '${id}' f"), 2)
        (row,) = self.rows()
        self.assertEqual(row["guard"], "sd-guard")
        self.assertIs(row["subagent"], False)

    def test_block_full_suite_denial_is_recorded(self):
        repo = Path(self.tmp.name) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / ".scoped-verification").write_text("")
        self.assertEqual(self.fire("block-full-suite.sh", "npm test", cwd=str(repo)), 2)
        (row,) = self.rows()
        self.assertEqual((row["guard"], row["rule"]), ("block-full-suite", "full test suite"))

    def test_a_symlinked_or_unwritable_log_never_changes_the_denial(self):
        target = Path(self.tmp.name) / "target"
        target.write_text("")
        link = Path(self.tmp.name) / "link.jsonl"
        link.symlink_to(target)
        self.assertEqual(self.fire("subagent-guard.sh", "rm -rf build", agent="a1", log=link), 2)
        self.assertEqual(target.read_text(), "")
        self.assertEqual(self.fire("subagent-guard.sh", "rm -rf build", agent="a1", log="/nonexistent/dir/x.jsonl"), 2)


if __name__ == "__main__":
    unittest.main()
