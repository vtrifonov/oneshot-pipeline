# oneshot-pipeline

**Take a feature or fix from idea to a green, merge-ready pull request in one Claude Code run.**

You approve the design once. After that, the pipeline writes the spec and plan, implements with TDD,
gets independent reviews, opens the PR, and fixes review feedback wave by wave. It stops when CI is
green and no review threads are left open. It never merges for you.

> **Requires [Superpowers](https://github.com/obra/superpowers).** See [Prerequisites](#1-prerequisites).

```text
> execute this as one shot: add rate limiting to the export endpoint
```

## Why use it

- **One check-in, or none.** It asks you about the design once, at the brainstorm step. Expert
  subagents answer the other questions, so the run doesn't wait on you. When the ticket already
  states the behaviour, the done-when list and the out-of-scope list, you can skip the brainstorm:
  the ticket becomes the design brief and the run has no check-in at all. The only other asks are
  run options you didn't name (asked together at setup) and a PR that would exceed the size budget.
- **Review effort follows risk.** Lane triage reads the diff. Auth, persistence, concurrency,
  infra and public-contract changes get the full review panel. Small changes get the lite lane.
- **Every finding needs a failure scenario.** A finding without a concrete scenario is MINOR,
  whatever label the reviewer gave it. You get fewer speculative fixes and fewer review rounds.
- **Different agents write and review.** Specs, plans, code and reviews come from separate
  subagents. The agent that wrote something never reviews it.
- **It costs fewer turns.** CLI helpers replace long polling and discovery loops: wait for CI,
  wait for the review, list threads, resolve them, rerun flaky jobs.
- **PRs stay reviewable.** Pre-approval covers the PR set you agree at the brainstorm: usually one
  PR, or one per repository, or a split when the change is large. Each PR stays within 4,000 changed
  lines, 75 files and 200 KB of diff. A dependent PR waits until its predecessor is merged,
  published or deployed.
- **Every step is measured.** Time and tokens per phase, agent and task are read from the Claude
  Code transcripts, not estimated, and roll up across runs for retros.
- **It works in any repository.** A repository adapter reads the base branch, CI gates and review
  policy from the target project. Nothing company-specific is built in.

## How it works

```mermaid
flowchart TD
    setup["<b>0 · Setup</b><br/>worktree · unnamed run options asked"] -- brainstorm --> brainstorm{{"<b>✨ 1 · Brainstorm</b><br/>👤 you approve the design"}}
    setup -- "skip: request is the spec" --> brief[["<b>1 · Request as brief</b><br/>ticket, doc or message · no check-in"]]

    brainstorm -- standard --> sspec["<b>2–3 · Spec + panel</b><br/>reviewers sized by risk"]
    brief --> sspec
    sspec --> splan["<b>✨ 4 · Plan</b><br/>task list · TDD matrix"]
    splan --> spanel["<b>5 · Plan panel</b><br/>full lane only"]
    spanel --> ssdd["<b>6 · Implement</b><br/>subagent-driven TDD"]

    brainstorm -- quick --> qspec["<b>2–3 · Spec + panel</b><br/>≤ 2 reviewers"]
    brief --> qspec
    qspec --> qplan["<b>✨ 4 · Plan</b><br/>no plan panel"]
    qplan --> qinline["<b>6 · Implement</b><br/>inline TDD"]

    ssdd --> review["<b>7 · Code review</b><br/>fresh opus subagent · scopes per lane"]
    qinline --> review
    review --> gates["<b>8–9 · Gates + PR</b><br/>full suite · size budget · never open red"]
    gates --> shepherd["<b>10 · Shepherd</b><br/>🔁 fix waves until clean"]
    shepherd --> done(["<b>✅ 11 · Done</b><br/>green, merge-ready PR · metrics logged"])

    classDef you fill:#0969da,stroke:#0550ae,color:#fff
    classDef quick fill:#8250df,stroke:#6639ba,color:#fff
    classDef finish fill:#1a7f37,stroke:#116329,color:#fff
    class brainstorm you
    class qspec,qplan,qinline quick
    class done finish
    style brainstorm stroke:#d4a72c,stroke-width:4px
    style splan stroke:#d4a72c,stroke-width:4px
    style qplan stroke:#d4a72c,stroke-width:4px
```

<sub>🟦 your design check-in (skipped when the request is already the spec) · 🟪 quick mode · 🟩 done · ✨ gold border = runs on <code>fable</code>, or on <code>opus</code> in no-fable mode</sub>

| Phase | What happens |
|---|---|
| 0 Setup | Reads the base branch, CI gates and risks for the repo, creates a fresh worktree and branch, and asks once for any run option you didn't name |
| 1 Brainstorm | A design agent drafts questions and options. You approve the design and the PR set. The lane (full or lite) and each PR's size are estimated. With `brainstorm: skip`, the controller builds the design brief from the request instead (a ticket, a doc or your message), records the approval as `request`, and the spec agent lists every decision it makes beyond it |
| 2–5 Spec & Plan | Spec and plan are written, then checked by independent reviewer panels. Accepted findings go back to the agent that wrote the document. On the lite lane, spec and plan share one document and one reviewer |
| 6 Implement | Subagent-driven development, RED test first, with scoped verification after each step |
| 7–8 Review & gates | Fresh code reviewers, the full local suite, a lane and size-budget check against the real diff, and last, the review skills the adapter names to run the repo's gating AI review bot locally before the push |
| 9 PR | Rebased once before the first push. It never opens with red checks |
| 10 Shepherd | A fresh `pr-shepherd` agent works through each review wave: verify the claim, fix the class of bug, reply, resolve |
| 11 Done | CI green, zero unresolved threads, review approved. Step metrics and a run row are written for retros |

Phases 6–11 repeat for each PR in the set, each in its own worktree.

The full contract lives in [`skills/oneshot-pipeline/SKILL.md`](skills/oneshot-pipeline/SKILL.md),
with one reference file per phase in [`reference/`](skills/oneshot-pipeline/reference/).

### Run options

| Option | Values | Effect |
|---|---|---|
| Mode | `standard` / `quick` | Quick caps the spec panel at two reviewers, skips the plan panel, and implements inline with TDD. Code review still runs in a fresh subagent |
| Model set | `fable` / `no-fable` | No-fable runs the design and plan roles on `opus`, and keeps an escalated wave fixer there too (the fixer is `opus` by default and moves to `fable` only for a reopened thread). Every other role keeps its model, and each role's reasoning effort is pinned, not inherited from the session |
| Brainstorm | `full` / `skip` | Skip drops the design agent and the only blocking check-in. Recommended when the request, whatever its source (a ticket, a linked doc or the message itself), states the behaviour concretely, has a done-when and an out-of-scope list, and leaves no open choice. Lane, reviewer panels and code review are unchanged: a complete request about a trust boundary is still full lane |
| Frontend design | `on` / `off` | Offered only when the request touches UI and [frontend-design](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/frontend-design) is installed. The design agent adds a UI design section (wireframes, states, copy, accessibility floor) that follows the repo's design system and carries through spec, plan and code review |

Name the options when you start a run ("quick one shot", "one shot without fable", "no brainstorm",
"with frontend design"). If you don't, the pipeline asks once and recommends a choice: risk sets the
mode, your remaining weekly usage sets the model set (`scripts/usage-budget.py`), the completeness
of the request sets the brainstorm, and the size of the UI change sets frontend design. Name all of
them and a complete request runs end to end with no question at all.

The frontend-design question also offers **Always for this repo** and **Never for this repo**. Those
answers are remembered per repository on your machine, so you aren't asked again there. To reset,
tell the pipeline to forget the frontend-design setting for the repo.

## What's inside

| Path | Contents |
|---|---|
| `skills/oneshot-pipeline/` | The pipeline skill, its phase references, and support scripts |
| `skills/shepherd-wave/` | Runs one review wave on one open PR and stops; the entry point an outside driver calls |
| `skills/split-large-pr/` | Splits an oversized PR into smaller stacked PRs that can each be tested on their own |
| `agents/pr-shepherd.md` | Fixes one prepared review wave, pushes once, then stops |
| `bin/` | CLI helpers (below), shared library, and tests |
| `link.sh` | Symlinks everything into your Claude Code config |

**CLI helpers:**

| Helper | Purpose |
|---|---|
| `ci-wait` | Blocks until checks settle, or until a configured review check passes |
| `review-wait` | Blocks until the AI reviewer posts any APPROVED or CHANGES_REQUESTED review on the current head |
| `thread-watch` | Blocks until any reviewer (not just the AI bot) leaves an unresolved thread on one or more PRs, or a PR becomes CONFLICTING |
| `audit-wait` | Waits for bot audits of threads closed by the author; `--trigger` posts the one `/ai-review` comment a no-push close needs |
| `pr-threads` | Lists every unresolved thread with the code excerpt and related tests, in one call; `--authors` keeps only listed bot authors |
| `pr-thread-close` | Replies, resolves, and confirms a thread is closed, in one call |
| `rerun-failed` | Reruns flaky jobs and waits until GitHub stops showing the stale failure |
| `verify-diff` | Scoped tsc, lint (oxlint or eslint, from the repo config) and tests for only the files that changed |
| `wt-create` | Creates a worktree in the sibling `<repo>-worktrees/` directory and runs the repo-owned setup |
| `stall-watch` | One watchdog per subagent dispatch, keyed on an unanswered tool call in its transcript |
| `papercut` | Logs a slowdown with class, minutes and status; `papercut report` groups them |
| `derived-check` | Flags lockfile, migration-timestamp and generated-file drift before a push |
| `text-guards` | Lists test suites that read the changed files as text (path literals, directory scans), which import-graph runs miss |
| `subagent-guard.sh` | Hook, subagents only: denies deletes outside scratch paths, heredocs, inline interpreters, git reverts and raw `git worktree add` |
| `sd-guard.sh` | Hook: denies the `sd` forms that silently no-op (multi-line, `${…}`, `\z`) |
| `writer-guard` | Hook on `Agent` and `SendMessage`: one live agent per file a brief claims with `Sole writer: <path>` |
| `effort-guard` | Hook on `Agent`: a pipeline dispatch (described `p<N> ...`) passes the model-matrix `model` and `effort`, and `opus` on a scoped code task names its risk |
| `block-full-suite.sh` | Optional hook that blocks full test-suite runs. Only the controller can override it |

**Metrics.** `scripts/run-metrics.py` stamps phase boundaries during a run and, at the end, reads
the transcripts into per-phase, per-agent and per-task rows (wall time, active time, tokens by
model, effort, thinking, latency). `run-metrics.py rollup` joins every run into cross-run tables, and
`run-metrics.py show` (`--lenses`, `--phases`, `--failures`, `--retro`, `--effort`) reads them. At
Done, every accepted spec and plan finding is tagged with whether a later gate (`tsc`, tests, the
review bot) would have caught it anyway, so retros score a reviewer panel by its escape-class
findings, not by how many findings it reported. See
[`reference/metrics-dashboard.md`](skills/oneshot-pipeline/reference/metrics-dashboard.md).

## Quick start

### 1. Prerequisites

> [!IMPORTANT]
> **The oneshot-pipeline skill requires [Superpowers](https://github.com/obra/superpowers).** The
> pipeline's phases call its `brainstorming`, `writing-plans`, `subagent-driven-development` and
> `test-driven-development` skills, and the run cannot finish without them. Install it from the
> official marketplace inside Claude Code:
>
> ```text
> /plugin install superpowers@claude-plugins-official
> ```
>
> If you have your own equivalent skills, you can map them in the repository adapter instead.

- [Claude Code](https://claude.com/claude-code), `git`, `bash`
- [Superpowers](https://github.com/obra/superpowers) (see above)
- [GitHub CLI](https://cli.github.com/) and `jq`, authenticated with `gh auth login` (check with `gh auth status`)
- The target project's dev dependencies and test tools

### 2. Install

```sh
git clone https://github.com/vtrifonov/oneshot-pipeline.git
cd oneshot-pipeline
bash ./link.sh
```

This creates one symlink per item in `~/.claude` (or `$CLAUDE_CONFIG_DIR`), so leave the clone where
it is. Real files are never overwritten: conflicts are reported as `SKIP`. An existing symlink at a
matching path is pointed at this clone, so check those first if you use another config repository.
The script never edits `settings.json`.

Restart Claude Code so it loads the skills and the `pr-shepherd` agent.

### 3. Run

In your target repository, ask Claude Code:

```text
> run the playbook: <describe the feature or fix>
```

Before the first run, decide the target repository's base branch, worktree location, CI gates and
review policy. The pipeline does not assume a checkout layout. Every run needs an independent
correctness/testing review. Full-lane runs also need a security/architecture review. Installed review
skills or freshly briefed reviewer agents can cover both.

### Update

```sh
git pull --ff-only
bash ./link.sh
```

Changes to files that are already linked take effect right away. Rerun `link.sh` to pick up new
items, and restart Claude Code if skills or agents were added.

## Configuration

<details>
<summary><strong>CI and review bot integration</strong></summary>

The PR helpers read `owner/name` from the current checkout or from `--repo`.

| Variable | Used by | Meaning |
|---|---|---|
| `CI_EXCLUDE_CHECKS` | `ci-wait` | Regex for checks that don't gate the PR (by default, every check gates) |
| `CI_REVIEW_CHECK` | `ci-wait` | Regex for a review check that lets `ci-wait` return early. Passing it doesn't mean the PR is approved |
| `AI_REVIEW_BOT` | `review-wait` | Optional: forces the reviewer login. Otherwise the login of the newest review carrying an `ai-review:` marker on the head is used |
| `AI_REVIEW_JOB` | `review-wait` | Regex for the bot's job name, if needed |

`review-wait` returns when the AI reviewer has posted any APPROVED or CHANGES_REQUESTED review on
the PR's current head, or exits 4 if unresolved threads from any reviewer appear before that
verdict. `audit-wait` waits for `ai-review:author-resolve-audit` replies after a
thread is closed; pass `--trigger` after a close that had no push so it posts the one `/ai-review`
comment the bot needs. No bot identity is built in. With other reviewers, the pipeline uses the
standard GitHub review and check APIs.

</details>

<details>
<summary><strong>Hooks</strong></summary>

`link.sh` places five PreToolUse hooks in `~/.claude/hooks`. `subagent-guard.sh` (subagents only)
and `sd-guard.sh` deny the command classes that have hung unattended runs on a permission prompt or
silently no-op'd. `block-full-suite.sh` only acts in repositories that have a `.scoped-verification`
file at the Git root. `writer-guard` keeps one live agent per file a brief claims with
`Sole writer: <path>`, and stops any message to an owner unless it carries a `writer-guard: question`
or `writer-guard: resume` line. `effort-guard` denies a pipeline dispatch whose `model` or `effort`
is missing or differs from the model matrix, and `opus` on a Phase 6 task or a Phase 7 fix round
without a `Complexity risk:` or `Escalated after:` line in the brief.

Installing the files doesn't turn them on: registration, the `rm` ask-rule narrowing and the
controller-only `ALLOW_FULL_SUITE=1` override are covered in
[`reference/distribution.md`](skills/oneshot-pipeline/reference/distribution.md).

</details>

<details>
<summary><strong>Local and private settings</strong></summary>

Logs, metrics, run data, credentials, backups, `repository-adapter.local.md` and `*.local.json`
(per-repo preferences, rollup sources) are gitignored. Project rules
come from the target repository. Keep private details in local configuration, not in the shared skills.
This repository contains no credentials and no private review skills.

</details>

<details>
<summary><strong>Standalone bundle (no repository access)</strong></summary>

To share the pipeline as an archive:

```sh
python3 bin/package-oneshot.py /tmp/oneshot-pipeline.tar.gz
```

The recipient extracts it somewhere permanent and installs:

```sh
tar -xzf oneshot-pipeline.tar.gz
python3 oneshot-pipeline/scripts/install-support.py
```

The installer checks every conflict before it creates any links, and it never replaces unrelated
files. The prerequisites above still apply.

</details>

## Driving waves from outside

The whole contract is sending the session the request to run `shepherd-wave <owner>/<repo> <number>`. The skill runs one review wave on that PR and stops.

- Set the adapter's Wave trigger to `external` for the owner (organisation) whose PRs the driver serves. The session then arms no `review-wait` or `thread-watch` for them.
- A 60-minute heartbeat in the session guards a dead driver: it runs `shepherd-wave` once, then checks Done.
- Draft PRs stay `in-session`.

## Testing

```sh
python3 bin/tests/oneshot-package.test.py
python3 bin/tests/public-portability.test.py
python3 bin/tests/repo-prefs.test.py
python3 bin/tests/writer-guard.test.py
bash bin/tests/text-guards.test.sh
bash bin/tests/public-names.test.sh
bash bin/tests/shepherd-wave.test.sh
bash bin/tests/run.sh
```

`run.sh` covers the PR helpers, `verify-diff`, and the hook, `wt-create`, `stall-watch`, `papercut`,
metrics and `derived-check` suites.

The tests use temporary configs and stubbed GitHub responses. They don't touch your real Claude
config or call GitHub.
