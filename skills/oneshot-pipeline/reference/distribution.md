# Distribution and dependency preflight

Read before Phase 0 on a new installation. Sharing only SKILL.md or the raw skill directory omits runtime dependencies. The portable bundle includes the phase references, Workflow script, pr-shepherd agent, seven CLI helpers, their shared library, and the optional scoped-verification hook.

## Build and install

Preferred: share access to the repository. Recipient clones it into a permanent
directory and runs `bash ./link.sh` from the repository root, then restarts Claude
Code. This links the skills, pr-shepherd, helpers and shared library into their own
~/.claude directories, plus the optional hook file. No bundle generation or manual
copies are needed. Keep the clone in place; pull updates and rerun link.sh for new
items. External capabilities below remain prerequisites.

`link.sh` and the hook registration are per Claude config root. `link.sh` installs into
`${CLAUDE_CONFIG_DIR:-~/.claude}` only, and each root has its own settings.json. For every
profile that runs the pipeline, run `CLAUDE_CONFIG_DIR=<root> bash link.sh` and register the
hooks (§ Hooks) in `<root>/settings.json`. A run under a profile without them runs unguarded:
one ran under a second profile with no `effort-guard`, `writer-guard` or `ledger-guard`, and
nothing caught its unprefixed dispatches. Phase 0 checks the active root before Phase 1.

For standalone sharing without repository access:

From the repository root:

```sh
python3 bin/package-oneshot.py /tmp/oneshot-pipeline.tar.gz
```

Share that archive. Recipient extracts it into a permanent location, then runs:

```sh
tar -xzf oneshot-pipeline.tar.gz
python3 oneshot-pipeline/scripts/install-support.py
```

The installer links the skill and support into ~/.claude, checks all conflicts before changing anything, and refuses to replace existing files or unrelated links. Keep the extracted folder: links point there. Restart Claude Code to discover pr-shepherd. If the skill is already installed elsewhere, use the same extracted bundle as the canonical installation and resolve the reported conflict explicitly.

The bundle carries `support/skills/shepherd-wave/`, and `install-support.py` links it to `~/.claude/skills/shepherd-wave`.

The archive is generated from canonical repo sources; do not maintain manual copies under support/. Rebuild after changing a helper or agent.

## Required external capabilities

The bundle does not include credentials or third-party skills. Before starting, resolve these through the repository/runtime adapter:

- Python 3 for installation; bash, git, gh (authenticated to the target repository), jq, and standard Unix utilities for helpers. verify-diff also needs the target repo's Node/npm toolchain and installed test/lint/type tools; wait-npm-release needs npm with read access to the package's registry.
- `superpowers:brainstorming`, `superpowers:writing-plans`, `superpowers:subagent-driven-development`, and `superpowers:test-driven-development` where the phase uses them.
- Optional: `frontend-design:frontend-design`. When it is installed, runs that touch UI offer it at Phase 0. Without it, UI work proceeds without the design pass. Per-repository answers are stored in `repo-prefs.local.json` in the skill directory (gitignored, per machine).
- Independent correctness/testing review and, for the full lane, security/architecture review. Use available review skills or brief fresh reviewers directly with the Finding contract. Do not report an unavailable required gate as passed.
- Native agent dispatch/status and user checkpoint tools. Phase 10b additionally requires the Claude Workflow integration; use Phase 10a if unavailable.

For Claude/GitHub runs, confirm pr-shepherd is discovered and the required helpers are executable in ~/.claude/bin. A missing helper is an installation problem: use this bundle or repository sources, never assume only the user can provide it. Other runtimes use the adapter's native equivalents and the bundled agent brief.

## Hooks

`link.sh` places these PreToolUse hooks in `<config root>/hooks` but does not change settings.json. Register them in the settings.json of every config root that runs the pipeline:

- `subagent-guard.sh` — subagents only: denies deletes outside scratch paths, heredocs/multi-line, inline `python -c`, git reverts, raw `git worktree add`. Each denial names the alternative. This is what stops an unattended run from hanging on a permission prompt.
- `sd-guard.sh` — all sessions: denies the `sd` forms that silently no-op (multi-line, `${…}`, `\z`); subagents get no sd.
- `block-full-suite.sh` — only in repositories with a `.scoped-verification` marker at the Git root; `ALLOW_FULL_SUITE=1` is the controller-only override. Opt in per repository by creating the marker file; no directory naming convention is required.

Register them by merging into the existing PreToolUse list in `<config root>/settings.json`, preserving all other settings. The commands below use `$HOME/.claude/hooks`; under another root, use that root's `hooks` path:

```json
{
  "matcher": "Bash",
  "hooks": [
    {"type": "command", "command": "bash \"$HOME/.claude/hooks/subagent-guard.sh\""},
    {"type": "command", "command": "bash \"$HOME/.claude/hooks/sd-guard.sh\""},
    {"type": "command", "command": "bash \"$HOME/.claude/hooks/block-full-suite.sh\""}
  ]
}
```

Register `subagent-guard.sh` for the Monitor tool as well, in its own entry: the Bash matcher never sees a Monitor call, and a subagent that arms a Monitor stalls waiting on it.

```json
{"matcher": "Monitor", "hooks": [{"type": "command", "command": "bash \"$HOME/.claude/hooks/subagent-guard.sh\""}]}
```

`writer-guard` (python3) enforces SKILL.md § Sole writer. It denies an `Agent` dispatch whose brief claims a file (`Sole writer: <path>`) that a live subagent of the session already claims, and every `SendMessage` to an agent that owns a claimed file, running or finished (an owner can finish between the decision and the send, and the message then resumes it beside a fresh dispatch). Briefs without a claim, and messages to agents that own no file, pass untouched. Overrides: `writer-guard: takeover` in a brief (the owner was TaskStopped or is stuck), `writer-guard: question` in a message (a Phase 1 design-agent question round), `writer-guard: resume` in a message (the owner died on an API/auth error).

```json
{"matcher": "Agent|SendMessage", "hooks": [{"type": "command", "command": "\"$HOME/.claude/hooks/writer-guard\""}]}
```

`effort-guard` (python3) enforces SKILL.md § Model matrix on every `Agent` dispatch whose description starts with a phase (`p3 spec-security review`, `p6 T4-5/15 implementer`). It denies a dispatch with no `model`, with no `effort`, or with an effort other than the matrix value for that role: `high` for the Phase 1 design agent, the plan author and reviser, Phase 7 reviews and rechecks, and the Phase 10 wave fixer; `low` on `haiku`; `medium` for everything else. It also denies `opus` on a Phase 6 implementer or task reviewer, or on a Phase 7 fix round, unless the brief has a `Complexity risk: <named risk>` or `Escalated after: <failed attempt>` line. A Phase 10 wave fixer on `fable` needs `Escalated after: <wave and thread>`, since the fixer's default is `opus`. Other Agent calls pass untouched. Override: `effort-guard: override <reason>` in the brief allows a different effort or an unflagged `opus`; it never excuses a missing `model` or `effort`. It also reads the dispatching session's transcript and denies every pipeline dispatch while the controller runs on `fable` or at `xhigh`/`max`; once the user has explicitly kept that setting, the file `/tmp/oneshot-controller-ok/<session_id>` lets that session through (`ONESHOT_CONTROLLER_OK_DIR` moves the directory). In a multi-PR run (two or more `pr-set:` lines in `/tmp/<slug>/timeline.txt`) it denies a phase 6–11 dispatch that names a PR (`p8 PR2 rebase`) until that PR's latest phase mark is that phase; the slug comes from the session's latest Bash `run-metrics.py mark <slug>` call (`ONESHOT_RUN_ROOT` moves `/tmp`), and the same override lets a deliberate cross-phase dispatch through. While that run is in progress (its `marks.tsv` has no `done` mark), it denies every dispatch with no `p<N>` prefix ("pipeline run active: prefix the description with p<N> [PR<k>]"); the override lets a dispatch that is not run work through. With no run, or after `done`, unprefixed dispatches pass. Register it in the same entry as `writer-guard`, or in its own:

```json
{"matcher": "Agent", "hooks": [{"type": "command", "command": "\"$HOME/.claude/hooks/effort-guard\""}]}
```

`ledger-guard` (python3) keeps `review-ledger.jsonl` behind `run-metrics.py ledger-append`, which refuses a record that changes a final disposition (`reference/review-policy.md` § Record value). It denies Write/Edit/MultiEdit/NotebookEdit on any `review-ledger.jsonl`, and Bash commands that redirect into one (`>`, `>>`, `tee`), edit one in place (`sed -i`, `perl -i`, `sd`) or open one for writing from inline Python. Reads, copies and the helper pass. A script file that writes the ledger is not seen; Phase 11's `ledger-check` audits what landed. No override.

```json
{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash", "hooks": [{"type": "command", "command": "\"$HOME/.claude/hooks/ledger-guard\""}]}
```

Also narrow any `Bash(rm *)` entry in `permissions.ask` to recursive forms (`Bash(rm -r *)`, `Bash(rm -rf *)`): an ask rule prompts even when a hook allows, and a subagent cannot answer. The hooks require jq, perl and git. Installing the files alone does not register them.
