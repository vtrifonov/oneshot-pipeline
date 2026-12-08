---
name: oneshot-pipeline
description: Use when the user asks to "execute as one shot", "run the playbook", "quick one shot" / "one shot, quick mode" (the reduced-review quick mode), "one shot without fable" / "no fable" (opus replaces fable everywhere), "no brainstorm" / "request is the spec" / "ticket is the spec" (skip the design agent when the request, ticket or doc is already complete), "with frontend design" / "no frontend design" (the UI design pass), or wants a feature or fix taken from idea to a merge-ready PR without repeated check-ins. Run options the user leaves unnamed (quick vs standard, fable vs no fable, brainstorm vs skip) are asked once up front, with a recommendation based on the requirement.
---

# One-Shot Pipeline (idea → green merge-ready PR)

**New installation or sharing:** read `reference/distribution.md` before Phase 0. Share the repository and run `bash ./link.sh` from its root to install the skill, agent and CLI dependencies. For standalone distribution, export with `bin/package-oneshot.py`; bundled support installs with `scripts/install-support.py`. The raw skill folder alone omits dependencies. Check required external skills/tools before starting.

This file is the contract, the triage rules, and the phase map. The detailed procedure for each phase lives in `reference/` next to this file. **On entering a phase, Read its reference file first**; never run a phase from memory of this summary. Files:

| Phase | Reference |
|---|---|
| Repository/runtime binding | `reference/repository-adapter.md` |
| Risk-based reviewers, findings ledger, per-pass metrics | `reference/review-policy.md` |
| Lane triage — full trigger table with mechanical checks | `reference/lane-triage.md` |
| 0 Setup · 1 Brainstorm · 2 Spec · 3 Panel · 4 Plan · 5 Panel | `reference/phases-0-5-setup-to-plan.md` |
| 6 Implement (SDD, dispatch rules, watchdogs) | `reference/phase-6-implement.md` |
| 7 Code review · 8 Pre-push gates · 9 PR | `reference/phases-7-9-review-gates-pr.md` |
| 10 Shepherd + babysit (10a controller loop, 10b Workflow) | `reference/phase-10-shepherd.md` |
| 11 Done · Retro | `reference/phase-11-done-retro.md` |

## Contract

After the brainstorm approval checkpoint, run fully autonomously. Do not check in with the user except for **critical, non-resolvable** decisions. Every other question gets answered by consulting a relevant expert subagent, the spec, or repo docs. Merge-ready means every PR in the run's PR set green on its repository's base branch, zero unresolved review threads (an approval does not exempt one), ready for the user to merge (never merge it yourself). The run is finalized when Phase 11 verifies its durable metrics and writes the completion receipt.

**Invoking this playbook = pre-approval for pushing the branches and opening the PRs in the run's PR set**: the PRs agreed at the Phase 1 checkpoint (§ Multi-PR runs). No further approval asks for those PRs. A PR outside that set, such as a split found later or a follow-up in another repository, needs the user's explicit yes before its first push. Approval never carries over to another invocation. **One exception: the PR size budget.** The pre-approval covers each PR only inside the reviewer's normal tier: ≤ 2,700 changed lines as GitHub counts them (additions + deletions, base-relative, `.md` review reports, generated files and lockfiles included), ≤ 75 files and ≤ 200 KB of diff. Past 2,700 the reviewer withholds auto-approval and the owner has to approve by hand; past its own tier it gets only per-file summaries and goes shallow by design. A docs-only PR (spec, plan, ledger, archive row) is exempt from the line cap, which is why a run near the cap opens it first (§ Multi-PR runs). A PR projected or measured over budget needs the user's explicit yes. Send a PushNotification, then AskUserQuestion with the three numbers and a proposed split. Their yes covers that one PR. It is also the explicit opt-in the `Workflow` tool requires (Phase 10b).

**Controller discipline.** The controller does not Read source files or whole specs/plans: it delegates the reading, or uses targeted `rg` and line ranges (Phase 6 §6c inline TDD is the one exception). Run state lives in `/tmp/<slug>/timeline.txt`, so a compaction loses nothing — provided the file holds what a resume needs. **Resume card and compaction points.** At the end of Phase 5 (end of Phase 4 in quick mode, which skips 5) and again when the PR is opened, append a resume card to `timeline.txt`: worktree, slug, lane, mode, model set, `approved=`, the standing-decisions file, the ledger path, and the spec, plan and design-brief paths. Then say in the status message that context is large and suggest `/compact`, and carry on: the controller cannot run the command itself and never stops the pipeline to wait for it. Measured runs that skipped this hit the context ceiling (~365k) and compacted automatically mid-phase, after paying 200–300k of cache reads on every message for hours.

**Usage-limit or API stop, in any phase:** append `PAUSE reason=usage-limit|api-error at=<iso>` to `timeline.txt` when stopping and `RESUME at=<iso>` when resuming, then run the resume check in `reference/phase-10-shepherd.md` § Pauses and resume before any dispatch.

## Multi-PR runs — one run, an ordered PR set

A run opens as many PRs as the change needs: one per repository it touches, or more when the size budget forces a split. Most runs have one, and everything below then reduces to the single-PR flow.

- **Agree the set at the Phase 1 checkpoint.** The design agent proposes it, and the controller puts it to the user together with the design. Each entry has an index, repository, base branch, a one-line scope, and `depends-on`: the predecessor and the gate it needs (`merged`, `published <package>@<version>`, `deployed <service>`). Record the set in `design-brief.md` and as `pr-set:` lines in `timeline.txt`. That list is what the invocation pre-approves. When a code PR is projected near the 2,700-line cap, the set starts with a docs-only PR (spec, plan, ledger, archive row; exempt from the cap) so the `.md` lines never push a code PR over it; Phase 4 settles the split.
- **One spec and one plan per run.** The spec covers the whole change, including the rollout order. The plan groups tasks by PR (`## PR 1 — <repository>`), so each implementer and reviewer gets one PR's tasks. Both live in the first PR's worktree, and every PR body links them.
- **Each PR gets its own worktree, branch and loop.** Run `wt-create` in its repository. Phases 6–11 run per PR, lane triage runs per PR at Phase 8 against that PR's diff, and the size budget is per PR. Agent descriptions and inline step ids carry the PR index (`p6 PR2 T3/8 implementer`, `p8-pr2-gates`). Phases 6–11 are marked per PR with `--pr <index>` (`mark <slug> phase 7 --pr 2`), every time a PR enters a phase: each PR then has its own phase track, so PR 1's Phase 10 keeps its own wall time while PR 2 is in Phase 6, and `report` gives each (phase, PR) its own row. Without it one mark swallows the other PRs' time (one run billed 17h and 411M tokens to a single Phase 7). When a PR merges, run `mark <slug> merged --pr <index>`: it ends that PR's phase window, so later controller time is not billed to it.
- **Review each slice before its first push.** Finish Phase 7 and applicable Phase 8 and 8b checks against the actual base and committed head for that PR. Record the evidence before pushing, including for drafts. See the Phase 9 publication check in `reference/phases-7-9-review-gates-pr.md`.
- **Independent PRs** (no `depends-on`) may run concurrently, with one implementation writer per worktree.
- **Every open PR is shepherded while the next one is built.** Opening PR N starts its Phase 10 loop at once (CI and review wait in the background, waves dispatched as findings land), concurrently with Phase 6 of PR N+1 in its own worktree. Never leave an open PR's bot reviews or red checks unattended because the controller moved on to the next PR in the set. Arm `thread-watch` in the background on every open PR in the set, unless Wave trigger is `external` for this PR, at PR open and again after each wave push: it catches threads from any reviewer (e.g. a Codex connector), not just AI_REVIEW_BOT. On every wake, check each open PR in the set (`pr-threads <n>`, checks), not just the one being implemented. A stacked successor picks up the predecessor's wave commits by merging the predecessor branch before its own next push.
- **A dependent PR's gate governs its merge readiness, not its opening.** The pipeline never merges. With a `merged` or `deployed` gate, open the PR after the Phase 9 publication check passes and its gate allows opening: as a **draft** while the gate does not hold, based on the predecessor's branch for `merged`, so CI and the review bot start now (a measured run held two ready PRs overnight and got its only BLOCKER 10h late). A stacked PR still gets the bot review, but full CI only once retargeted to the base (workflows filtered on the base branch skip it), so its checks are partial until then. When the gate holds: retarget to the base (or confirm GitHub did), merge the base in, complete the Phase 9 final-base check and any affected reviews and gates, mark it ready for review and finish Phase 10 on the full checks. A `published <package>@<version>` gate keeps the strict rule, **no push before it holds**, because CI cannot resolve an unpublished version: while parked the PR may be implemented, reviewed and gated against a locally packed predecessor (`npm pack` or the adapter's equivalent), and before its push it switches to the published version and reruns its Phase 8 gates. A prerelease pin is a local stand-in like the packed predecessor, never the gate: the gate is a release. Re-pin once, after merging the base branch, with the adapter's contract re-pin recipe (`reference/repository-adapter.md`); re-pinning before that merge, or to each prerelease, cost one run three re-pins and two lockfile conflicts. Either way, when the predecessor reaches Done, send a PushNotification ("PR #N ready to merge; PR M waits on <gate>"), arm a background check for the gate (`gh pr view <n> --json mergedAt`, `~/.claude/bin/wait-npm-release <package> --version <exact>` or `--after <predecessor merge time>`, or the adapter's deploy signal) and keep the ~30-minute heartbeat; never poll in the foreground. Never gate on `npm view <package> version`: it reads the `latest` dist-tag, which lags or points elsewhere, and a hand-rolled watcher that treats a failing check as "not yet" spins silently (one did for 29 minutes on ENOBUFS).
- **The resume card lists every PR** with its index, repository, worktree, branch, PR number once open, and gate state. At each PR open, write it and suggest `/compact` (Contract): a multi-PR controller otherwise carries every earlier PR's context, and its cache reads grow with every turn. At Phase 10 entry the suggestion is a PushNotification sent once the first review wait runs in the background (`reference/phase-10-shepherd.md`): the controller entered Phase 10 at a median 245k context.
- **The last ready PR starts finalization.** Enter Phase 11 in the same controller turn. Phase 11 writes one metrics row and one summary per PR, then the controller runs `run-metrics.py finalize` after the bookkeeping agent returns. A merge-ready PR may be reported while this runs. Report the run as complete only after the finalizer verifies its durable artifacts.

## Lane triage — decide at the end of Phase 1, record in the PR body

The lane is a **predicate over the diff**, not a feeling about the task. Evaluate every trigger row; one match = **full lane**, none = **lite lane**. Evaluate three times: **provisional** at the end of Phase 1 (design + expected files), **confirmed** at the end of Phase 2 (written spec), **mechanical** at Phase 8 (base-relative name/status, source-filtered numstat, and changed-content inspection in `reference/lane-triage.md`, the only evaluation that sees the real diff).

Trigger categories: authorization/trust boundaries; persistence shape/queries/transactions; concurrency/state; deployment/infra; public or cross-package contracts; repository deploy-safety rules; more than one package/app or >300 changed source lines. Read `reference/lane-triage.md` and resolve repository-specific evidence through `reference/repository-adapter.md`. Lane is separate from panel size; use `reference/review-policy.md` for reviewer selection.

| Phase | Full | Lite |
|---|---|---|
| 2–5 | Separate spec (`opus`) and plan (`fable`); default **two spec reviewers + one fresh plan reviewer**; expand for named risks per review policy | ONE spec + task document; ONE combined reviewer; no second panel; accepted B/M/m goes in `spec_bmm`. `opus` writes the spec sections, then the `fable` plan agent appends the task list to the SAME file — sequential, never both at once |
| 6 | SDD | Same |
| 7 | `correctness/testing review` AND security/architecture review; ONE combined reviewer when the PR's source diff is ≤ 800 lines and no high-risk condition holds (`reference/phases-7-9-review-gates-pr.md` §7) | `correctness/testing review` only |
| 8–11 | Identical | Identical |

## Run options — named, or asked once with a recommendation

Three run options are the user's to set: **mode** (`standard` / `quick`), **model set** (`fable` / `no-fable`) and **brainstorm** (`full` / `skip`). Any can be named at invocation ("quick one shot", "one shot, quick mode", "run the playbook quick"; "without fable", "no fable", "opus only"; "no brainstorm", "request is the spec", "ticket is the spec", "skip the brainstorm"). Whatever the invocation leaves unnamed is **asked once, at the end of Phase 0, before the brainstorm agent is dispatched** (the model set decides that agent's model; the brainstorm option decides whether it is dispatched at all). Never assume a default silently, and never re-ask an option the user named.

The options are independent — every combination is valid (`quick+fable`, `quick+no-fable`, `standard+fable`, `standard+no-fable`, each with or without the brainstorm). Each is recommended from its own input:

1. **Risk → mode.** Pre-triage the raw request against the lane trigger categories above (a read *before* the provisional one: the request text, the files it names, a quick look at the touched area; no design work).
   - **quick** when the request reads as lite lane: one package, no trigger category in sight, ≲300 source lines, concrete requirements (a bug with a repro, a feature mirroring an existing pattern, a config/copy change).
   - **standard** when any trigger category is plausible (auth/trust, persistence/migration, concurrency, deploy/infra, public contract, deploy-safety rule), more than one package, >300 lines, or a requirement vague enough that the spec panel will earn its keep.
2. **Weekly budget → model set.** Run `python3 <skill-dir>/scripts/usage-budget.py`. It reads the seven-day usage window and spreads what is left over the working days (Mon–Fri) until the reset. The target is **≤ 20% of the weekly limit per working day**, so `per_day_pct` is how much this day can spend while still staying on pace.
   - `pace=ample` (≥ 20%/day) → **fable**.
   - `pace=tight` (10–20%/day) → **fable** only if the design space is open (several viable approaches, cross-cutting task ordering, a contract/security surface); otherwise **no-fable**.
   - `pace=low` (< 10%/day) → **no-fable**. On a full-lane-looking request, also say in the option description that waiting until the reset (`resets_at`) is an option.
   - `source=unavailable` → fall back to the design-space rule alone, and say "budget unknown" in the description. The user can state the usage; rerun with `--used PCT --resets ISO8601`.

Budget never moves the mode recommendation. Risk decides reviewer coverage, and cost is cut on the model tier first. So high risk with low budget is `standard+no-fable`, not quick.

3. **Request completeness → brainstorm.** The request is whatever the user handed over: a ticket, a linked doc, or the message itself. Read all of it (fetch a ticket or doc; never judge from a summary line). The source never decides this option; the content does.
   - **skip** when ALL hold: the request states the behaviour concretely (status codes, error codes, field or event names, or the equivalent for the domain), has a done-when or acceptance list, has an out-of-scope list, and leaves no open choice in the text (no "TBD", "?", "option A or B", "to be decided"). The author being the user is a plus, never a requirement.
   - **full** otherwise. A long request with one open choice still gets the brainstorm; the design agent exists to close exactly that.
   - The option changes Phase 1 only. Lane triage, reviewer selection and code review follow the lane, never this option: a complete request about a trust boundary is still full lane.

A fourth, conditional option — **frontend design** (`on` / `off`) — joins the same ask only when the request touches UI. See § Frontend design below.

**How to ask:** ONE `AskUserQuestion` call with one question per unnamed option, in this order:
1. **Mode** — "Quick mode?": `Standard` / `Quick`, recommendation first with "(Recommended)". Each description is one clause tied to *this* request (e.g. "no trust/persistence trigger, one package").
2. **Model set** — "Use fable?": `Fable` / `No fable (opus)`, recommendation first. Put the budget line (`used_pct`, `working_days_left`, `per_day_pct`, `resets_at`) in the question text, so the user sees the numbers behind the recommendation.
3. **Brainstorm** — "Run the brainstorm?": `Brainstorm` / `Skip (request is the spec)`, recommendation first. The description names what the request has or lacks (e.g. "behaviour with status codes, done-when and out-of-scope present, no open choice" or "no acceptance list; two options left open in §3").
4. **Frontend design** (only when § Frontend design says to ask) — "Use frontend-design for the UI?": `Use it` / `Skip this run` / `Always for this repo` / `Never for this repo`, recommendation first.

- **An option the invocation named** is left out of the call; never re-ask it.
- **`fable` unavailable in the runtime:** never ask the model question; record `no-fable (unavailable)`.

If the user replies "you pick" / "go with your recommendation", or the run is dispatched unattended with no options named, take the recommendations and say which you took in the Phase 1 approval line. Record each option's source (`named` / `asked` / `recommended` / `repo-pref`) in `/tmp/<slug>/timeline.txt` alongside `approved=`. Once set, an option is never silently changed; the only re-discussion is the Phase 1 checkpoint rule below.

## Frontend design — asked when the request touches UI, remembered per repo

`frontend-design:frontend-design` gives the design agent an aesthetic direction, a layout plan and a UI quality floor. It is optional: never a prerequisite, never a lane trigger.

**When to ask.** Ask the fourth question at the Phase 0 ask only when ALL of these hold:
1. The skill is listed among the runtime's available skills. Otherwise record `frontend_design=unavailable` and never mention it.
2. The Phase 0 pre-triage sees a UI change: the request names or implies a screen, page, component, form, dialog, layout, styling or user-facing copy, or the touched area sits under the adapter's UI roots.
3. The invocation did not name it ("with frontend design" / "no frontend design").
4. `python3 <skill-dir>/scripts/repo-prefs.py get <owner/name> frontend_design` prints `unset`. `always` → on, `never` → off, both with source `repo-pref` and no question. Mention a stored preference in the Phase 1 approval line, so the user can lift it.

**Recommendation.** `Use it` for a new screen or component, or a reshaped layout. `Skip this run` for a touch-up inside an existing screen (a label, spacing, one more field in an existing form). Each description is one clause tied to *this* request.

**Remembering.** `Always for this repo` runs `repo-prefs.py set <owner/name> frontend_design always`, and `Never for this repo` runs it with `never`. Both also apply to this run. `Use it` and `Skip this run` store nothing. Only an explicit user answer writes a preference: never a recommendation, a "you pick", or an unattended run. "Forget the frontend-design setting for this repo" runs `repo-prefs.py clear <owner/name> frontend_design`.

**Late discovery.** If Phase 0 saw no UI change but the agreed design does touch UI, the same conditions apply at the Phase 1 checkpoint: ask in that round, and if it turns on, the design agent applies the skill before the user approves.

**When on.** Phase 1: the design agent applies the skill to the UI parts and writes a `## UI design` section into `design-brief.md` (layout as ASCII wireframes, empty/error/loading states, copy, and new tokens only where the repository has none). **The repository's design system, component library and existing screens are the brief.** The skill's push for distinctive aesthetics only operates where the repository leaves room. Phases 2 and 4 carry that section through as described in `reference/phases-0-5-setup-to-plan.md`. Phase 7 checks the UI tasks against it. Record `frontend_design=on|off|unavailable` with its source in `timeline.txt` and the run summary. The metrics schema does not change.

## Routine-fix pilot

Screen for a routine fix during setup and again when brainstorming settles the design. When the evidence supports it, recommend `routine-fix pilot` with quick inline implementation in the existing options or design approval. The owner can also name it at invocation. Use it after the owner selects or approves it, including after a brainstorm has already run. See [setup through plan](reference/phases-0-5-setup-to-plan.md). An eligible run uses a single brief with a task checklist in place of Phases 2–5. It then uses quick-mode implementation, an independent Phase 7 correctness review, the normal repository gates, Phase 10 and Phase 11. The pilot takes precedence over the ordinary quick-mode spec and plan rules only for eligible runs.

## Quick mode — the user decides, the controller recommends

Quick mode is on when the invocation names it or the user picks it at the Phase 0 ask. It is a cost/latency choice, never a risk call: the controller may *recommend* it but never *selects* it on its own (except via the explicit "you pick" path above), and never silently drops it once set. It is **orthogonal to the lane** — a run is `lane=full, mode=quick` or `lane=lite, mode=quick` just as readily.

It overrides exactly three things and nothing else:

| Phase | Standard | **Quick** |
|---|---|---|
| 3 Panel on spec | Reviewer count per `review-policy.md` (1 lite · 2 ordinary full · 3–4 high risk) | **At most TWO reviewers**, whatever lane and risk say. Two scopes: requirements/architecture + the single highest-risk domain. One is fine on lite. Never a third, never a "fifth for a named risk". |
| 5 Panel on plan | Full lane runs it | **Skipped entirely.** Phase 4 is NOT skipped — the `fable` plan agent still writes the plan; it is the task list and the invariant/TDD matrix. It just gets no reviewers. |
| 6 Implement | SDD unless lite AND ≤2 files under ~100 lines | **Inline TDD in the controller session**, regardless of lane and size — `reference/phase-6-implement.md` §6c. |

Everything else is identical: lane triage still runs all three evaluations, Phase 7 still follows the lane (lite = `correctness/testing review`; full = both review scopes), Phases 8–11 unchanged. **Phase 7 still runs in a fresh `opus` subagent** — in quick mode the controller wrote the code, so self-review is worth nothing.

**The one re-discussion lands at the Phase 1 checkpoint, where the user is already present:** if provisional triage (now against the agreed design) matches a trust-boundary, persistence, concurrency, or deploy-safety trigger, name the trigger in that same round and ask whether to keep quick mode. They may keep it — record it and go. Likewise, if the agreed design flips the Phase 0 recommendation for a `recommended`-source option, say so in that round and let them switch; a `named` or `asked` option is only re-raised for the quick-mode triggers above. After the checkpoint it never blocks again. A full-lane upgrade confirmed at Phase 2, or mechanically at Phase 8, does **not** retro-add the plan panel (the plan is already implemented by then); it records `mode=quick` + `lane=lite→full` and adds one line to the PR body: "Plan was not panel-reviewed (quick mode)."

Record `mode` (`standard` / `quick`) in the metrics row.

**Upgrade, never downgrade within a run.** A later match runs the missing coverage on affected surfaces, updates the lane and reviewer-risk assessment, and at Phase 8 adds any missing code-review skill. A lite→full upgrade separates spec and plan and completes their distinct review contracts, reusing verified findings rather than repeating unaffected reviews. Record `lane=lite→full` in metrics. A new risk in an already-full run can add a specialist without restarting the panel.

## Finding contract — paste into EVERY reviewer brief (panels, task reviewers, code reviews, shepherd)

The contract lives in `reference/finding-contract.md`; read it there.

Paste that file's text into EVERY reviewer brief (panels, task reviewers, code reviews, shepherd).

## Brief discipline — paste into EVERY subagent brief

- **Read ranges, not files.** Files over ~400 lines: `sed -n 'a,bp'` or Read with `offset`/`limit`. Cap searches (`rg -m 50`, `--max-count`).
- **Write findings to the deliverable file as you go**, not at the end.
- **Past ~150 tool calls, an author or implementer writes a progress note and stops**; a fresh agent continues from it. Context above ~150k is where long agents burn money.
- **The final report is your last message and/or the deliverable file.** Do not also SendMessage the controller at the end: it double-notifies.

## Sole writer — one live agent per deliverable file

Every author, reviser, implementer and fixer brief names each file it owns on its own line: `Sole writer: <absolute path>`. The `writer-guard` hook (`reference/distribution.md` § Hooks) reads those lines and denies a dispatch that claims a file a live agent of the session already claims, and every `SendMessage` to an owner, running or finished: an owner can finish between the decision and the send, and the message then resumes it beside a newer owner.

- **A scope change while the owner runs: hold it.** Append it to `/tmp/<slug>/timeline.txt` as `pending-change: <file> <one line>` and dispatch it as a fresh revision after the owner reports. Do not message the owner and then dispatch a reviser: a message can land minutes later, and the owner then writes beside the reviser (a stopped duplicate cost 2.4M tokens on 2026-10-26).
- **Message the running owner only when its answer is needed now** (a design-agent question round, Phase 1), with the line `writer-guard: question` in the message. Then wait for its report; never dispatch a second agent on that file in the meantime.
- **After the owner reports, never message it new work.** Dispatch a fresh agent with the full brief.
- Overrides are for the stated cases only: `writer-guard: takeover` in a brief when the owner was TaskStopped or is stuck on an unanswerable prompt; `writer-guard: question` in a message for the Phase 1 question round above; `writer-guard: resume` in a message when the owner died on an API/auth error with uncommitted state.

## Step metrics — time and tokens for every phase, agent and inline step

Measured, never estimated: `scripts/run-metrics.py` reads the Claude Code transcripts (controller session + `subagents/agent-*.jsonl`) and attributes every API message's usage and timestamps. The controller only stamps boundaries; `<skill-dir>` is this file's directory, `<slug>` the run's `/tmp/<slug>`.

- **Phase boundary — the first command on entering every phase, 0 through 11:** `python3 <skill-dir>/scripts/run-metrics.py mark <slug> phase <N>`. Phase 0 marks before anything else (it creates `/tmp/<slug>/marks.tsv`). Re-entering a phase (a lite→full upgrade back to 4, a reopened design) marks it again; time accumulates per phase. In a multi-PR run, phases 6–11 carry `--pr <index>` (§ Multi-PR runs), and `effort-guard` denies a `pN PRk` dispatch until PR k's latest phase mark is N.
- **Inline controller step** (each §6c inline-TDD task, Phase 8 gates, an inline fix): `mark <slug> start <step>` / `mark <slug> end <step>`, step ids like `p6-task-3`, `p8-gates`. Send the end mark in a **later** turn than the work, not batched with the start mark in one response, or the window catches nothing.
- **Agents need no marks.** Each lands in the phase active at its first message, under its dispatch `description`. So every description names phase and role: `p3 spec-security review`, `p6 T4-5/15 implementer`, `p10 wave-2 fixer`. Until the `done` mark, `effort-guard` denies a dispatch without the `pN` prefix: `PR 3 T14-T16` and `PR4 review` once slipped past every check. A task-scoped description carries the plan's total after a slash (`T4-5/15`, `T10/15 fix P6C-1`), so the agent panel shows progress through the plan.
- **Per task, even inside a batch.** An implementer given several plan tasks runs `python3 <skill-dir>/scripts/run-metrics.py mark <slug> task T<N> --agent "<its exact dispatch description>"` as the first command of each task; the brief carries the exact command. `report` splits that agent into one `task` row per task. Without the marks a batch reports only as a whole, and per-task cost is lost (codex-usage, 2026-10-26: backfilled from commit times with `--at`).
- **Per reviewer pass.** `report` also writes `/tmp/<slug>/review-runs.skeleton.jsonl`, one record per review/recheck agent with time and tokens filled. The controller fills lens and finding counts from the ledger and saves it as `review-runs.jsonl` (Phase 11). Pass `--artifacts <dir>` and `report` notes when it is missing.
- **Done:** after Phase 11 bookkeeping returns, run `run-metrics.py finalize` using the expected PR set and stable artifact directory. Keep finalization pending until the command reports a complete receipt. See the Phase 11 reference for arguments and retries.
- Rerunning `report` is safe (it replaces the run's rows). It works mid-run too, for a status check.
- **Across runs:** `run-metrics.py rollup` joins every run (`runs/`, `metrics.csv`, `step-metrics.csv` and the target-repo review directories listed in `rollup-sources.local.json`) into `runs/_rollup/{runs,steps,reviews}.json`; `run-metrics.py show [--run ID | --lenses | --phases | --failures | --retro | --effort]` reads them. Phase 11 runs `rollup` and refreshes the cross-run dashboard (`reference/metrics-dashboard.md`).

## Model matrix

Claude defaults below: pass `model` when that alias is available. Other runtimes use the adapter's available model mapping or inherit; never pass unavailable aliases. **On Claude every dispatch passes `model`.** An agent with no `model` runs on the session tier, which is how roles missing from this table (Phase 7 fix rounds, PR body writers, bookkeeping) ran on `opus` at `high`. A role with no row gets a row before its first dispatch. **No-fable mode (the user's choice — named at invocation or picked at the Phase 0 ask, see § Run options):** when it is on, every `fable` row below runs on `opus` instead — brainstorm, plan author/reviser and the escalated wave fixer (10a dispatch `model: opus`; 10b never pass `fixModel: 'fable'`). Nothing else changes: same agents, same sole-writer ownership, same phases. Like quick mode it is orthogonal to lane and mode, recommended but never self-selected, never dropped mid-run; record it by suffixing the metrics row's `mode` value with `+nofable` (`standard+nofable`, `quick+nofable`) — the 19-column schema stays fixed. `brainstorm=skip` is recorded the same way, as a `+nobrainstorm` suffix (`quick+nofable+nobrainstorm`); Phase 1 still gets its `mark`, so the saving is measured rather than assumed. Wherever a phase reference says `fable`, read "the plan/design/fixer model". **If `fable` is not available in the runtime, the brainstorm and plan agents fall back to `opus`, and an escalated wave fixer stays on `opus`** — they stay subagents either way, because the phase structure (design brief file, one sole writer per artifact) is what makes revisions cheap, not the model alias. `fable` goes where judgment beats prose: design exploration, task decomposition, and a review wave the `opus` fixer did not close; it is never used on parallel panels, where tier cost multiplies.

**Effort is explicit on every dispatch** (`effort:` in the Agent call; `fixEffort` / `classifyEffort` in the 10b Workflow args), never inherited from the session: a session-level effort change must not silently change what the agents run at. The values below pin the measured baseline (runs to 2026-10-26: `opus`/`sonnet` agents ran at `medium`, `fable` at `high`, haiku helpers at `low`; the 2026-10-27 run ran everything at `high` after a session-settings change, which is exactly the drift this column prevents); Phase 7 code review and the Phase 8 pre-PR reviewer are the one deliberate step up. Every step-metrics row records the effort it actually ran at (`run-metrics.py show --effort`), so a change here is evaluated against escaped defects (Phase 10 accepted findings) and reviewer yield, one role at a time.

**The `effort-guard` hook enforces both columns at dispatch** (`reference/distribution.md` § Hooks). It denies a `p<N>` dispatch with no `model`, with no `effort`, or with an effort other than this table's. It also denies an `opus` Phase 6 implementer or task reviewer, or an `opus` Phase 7 or Phase 8 fix round, whose brief lacks a `Complexity risk: <named risk>` or `Escalated after: <failed attempt>` line. Prose alone did not hold: in 30 runs to 2026-11-10, every opus agent ran at the session's `high` in 20 of them, and `opus` took 38% of implementer dispatches against the 20% flag cap. The hook reads the role from the description, so use this table's role words: `design`, `plan author` / `plan reviser`, `review` / `recheck`, `fix`, `wave` / `shepherd` / `fixer`, `triage`. A deliberate deviation carries `effort-guard: override <reason>` in the brief and is then measured like any other change. **The hook also checks the controller:** it denies every `p<N>` dispatch while the session runs on `fable` or at `xhigh`/`max`, until the user switches (`/model opus`, `/effort medium`) or explicitly keeps it (`reference/phases-0-5-setup-to-plan.md` §0).

| Work | Model | Effort | Why |
|---|---|---|---|
| Brainstorm design agent (question set, options, trade-offs, agreed design + standing decisions); not dispatched when `brainstorm=skip` | `fable` | `high` | Design exploration is the highest-judgment step and the only one the user sees; the controller still owns the checkpoint conversation and relays both directions |
| Spec author and reviser (first draft AND post-panel rewrites) | `opus` | `medium` | Spec prose does not need the top tier; one alias writes and revises so voice and structure stay consistent across revisions |
| Plan author and reviser (first draft AND post-panel rewrites) | `fable` | `high` | Task decomposition, ordering and the invariant matrix are the highest-leverage reasoning in the run |
| Controller work (orchestration, findings triage, lane calls, dispositions, gates) | session model, which must be `opus`: never `fable`, in any model set | session setting; `medium` recommended, never `xhigh`/`max` (recorded per phase) | Judgment on other agents' output stays on the session model. The pipeline cannot set either, so `effort-guard` denies pipeline dispatches from a `fable` or `xhigh`/`max` session until the user switches or keeps it (Phase 0). Controller turns are a median 28% of a run's tokens; fable controllers ran 7–10 s per message against 5.2 s for `opus` at `medium`, and the heavy reasoning belongs to the agents |
| Expert panel — spec & plan reviews, and their rechecks | `opus` | `medium` | Independent reasoning per selected scope; record cost per pass (parallelism reduces latency, not total cost) |
| SDD implementer subagents | `sonnet` | `medium` | Fast, strong coder for well-scoped plan tasks |
| SDD implementer — task flagged complex in the plan, with a one-line named risk (`reference/phases-0-5-setup-to-plan.md` §4) | `opus` | `medium` | Escalate when the plan names a concrete risk; an unjustified flag stays `sonnet`. The brief copies the risk as `Complexity risk: <one line>` |
| SDD implementer — retry of a task whose `sonnet` attempt left `verify-diff` red or reported BLOCKED | `opus` | `medium` | Escalate on an observed failure, never on a hunch; the brief says `Escalated after: <what failed>` |
| SDD task reviewer | `sonnet`; `opus` only for a batch of at most two tasks that contains the flagged task — cut batch boundaries at the flagged task so the other tasks stay `sonnet` | `medium` | Bounded diff against a verbatim task text; the out-reason-the-author rule belongs to Phase 7 |
| Phase 7 code review (correctness/testing; plus security/architecture on the full lane, or one combined reviewer for a small full-lane PR) | `opus` | `high` | Reviewer must out-reason the whole change's author; run each review in an opus subagent |
| Phase 8 pre-PR review agent (`p8 <PR> pre-pr-<name> review`: the reviewer an adapter-named review skill dispatches, its prompt verbatim; a skill that runs a background CLI spends no agent tokens and has no row) | `opus` | `high` | Previews the gating bot's verdict on the exact tree that gets pushed; the effort-guard reads any `p7`/`p8 … review` as `high` |
| Phase 7 and Phase 8 fix round (`p7 <PR> fix <ids>` / `p8 <PR> fix <ids>`: accepted BLOCKER/MAJOR from the code review or a pre-PR review) | `sonnet`; `opus` under the implementer rule (named risk, or escalated after a failed `sonnet` attempt) | `medium` | The finding carries claim, scenario and fix sketch, so the fix is a scoped task. With no row these ran on the session tier, up to 44M tokens each |
| Phase 10 wave fixer (`pr-shepherd`, both 10a and 10b) | `opus` | `high` | Verifies bot claims against code, fixes the class, disputes findings. `opus` is what ran in about 40 of 62 measured Phase 10 dispatches; the `fable` default this row used to name was dispatched 10 times and never measured against it |
| Phase 10 wave fixer — escalated: the wave holds a thread reopened after an earlier fix, or a finding the previous fixer disputed and the reviewer upheld | `fable` (`opus` in no-fable mode) | `high` | Move up a tier on an observed miss, never by default; the brief says `Escalated after: <wave and thread>`. Every burned wave costs 25–100 min, so the second attempt gets the stronger model |
| Phase 10 triage (classify a wave under the Finding contract) | `sonnet` | `medium` | Read-only, bounded, schema-typed |
| Mechanical helpers (transcript digging, `review-wait`, gh queries) | `haiku` | `low` | Cheap, no judgment needed |
| Expert consults answering fixer/mid-run questions | `opus` | `medium` | Decision quality matters, single-shot |
| Read-only recon, research and premise checks (code-state reads for a design or plan, triage premise checks) | `sonnet`; `haiku` for file finding and log reading | `medium` (`low` on `haiku`) | A wrong answer is cheap to spot, and the controller or the author makes the call on it |
| Bookkeeping agents (Phase 8 rebase, Phase 9 PR body, Phase 11 metrics and run summary) | `sonnet` | `medium` | Scoped, checkable output with no design judgment |

## Phase map — the one rule per phase you must not forget

Every phase opens with `run-metrics.py mark <slug> phase <N>` (§ Step metrics).

0. **Setup** — confirm `effort-guard`, `writer-guard` and `ledger-guard` are registered in the active config root's settings.json, and tell the user before Phase 1 if one is missing; session on `opus`, not `fable` or `xhigh`/`max`, before the first dispatch (`effort-guard` enforces it); read repository adapter; resolve base branch, worktree root, domain risks, tools, and CI gates; new worktree via `~/.claude/bin/wt-create <branch> --base <ref>`; one implementation writer per worktree; reviewers own separate findings files. Last step: **ask any unnamed run option** (mode, model set, and frontend design when the request touches UI and no repo preference is stored) in one round, recommended choice first (§ Run options, § Frontend design) — before the brainstorm dispatch.
1. **Brainstorm** — the ONLY planned design check-in (the Phase 0 run-options ask, when needed, is the other planned touchpoint). A **`fable` design agent** drafts questions and options; the controller relays them to the user and their answers back. Collect standing decisions, state the provisional lane, agree the PR set (§ Multi-PR runs), estimate each PR's size against the size budget (Contract), and if one is over, propose the split or get the override in this same round. Then write `approved=` to `/tmp/<slug>/timeline.txt`. **`brainstorm=skip`:** no design agent and no question round. The controller writes `design-brief.md` from the request itself (ticket, doc or message text verbatim, default standing decisions, provisional lane with its trigger rows, proposed PR set and size estimate), writes `approved=request`, posts one status line, and goes autonomous. A PR projected over the size budget is the one thing that still asks (Contract). Details in `reference/phases-0-5-setup-to-plan.md` §1.
2. **Spec** — an **`opus` spec agent** writes the file under `docs/superpowers/specs/`; controller confirms the lane against it.
3. **Panel on spec** — use review policy (**quick: two reviewers max**): intent, boundaries, invariants, failure behavior. Independent findings to files; source-backed disposition in shared ledger; targeted rechecks; scoped reference reads. Controller triages; the **`opus` spec agent applies accepted BLOCKER/MAJOR rewrites**.
4. **Plan** — a **`fable` plan agent** applies `superpowers:writing-plans`; coupled surfaces become explicit tasks, invariant matrix becomes the TDD list; under 2,000 lines or split into parts.
5. **Panel on plan** — **skipped in quick mode**; full lane otherwise: fresh implementation/test reviewer, plus highest-risk execution specialist for high risk; requirement → task → verification coverage. The **`fable` plan agent applies accepted rewrites**. Reopen design only on new failure evidence, and amend the spec before the plan.
6. **Implement** — SDD by default; **quick mode is always inline TDD** (RED test first, per task, §6c); otherwise inline only when the lane is lite AND the diff is one or two files under ~100 lines (then compact after Phase 7). The brief carries the task text, prefixed `(Task N of M)`, and the dispatch `description` carries the range and plan total (`p6 T4-5/15 implementer`, `p6 T10/15 fix P6C-1`) so the agent panel shows progress; implementers never Read the plan or spec. The subagent-guard hook enforces the no-heredoc/no-rm/no-revert rules; the brief still says no `&&` chains and no `mv -f`, and carries the absolute worktree path and report path; `verify-diff` once per step; batch task reviews 3–5 at a seam, split past ~400 lines or ~8–10 files; `stall-watch` on every dispatch, armed in the same turn; never end a turn on "next up".
7. **Code review** — per lane; a full-lane PR with ≤ 800 source lines and no high-risk condition gets one combined reviewer; fix the class, not the instance.
8. **Pre-push gates** — controller runs adapter CI gates as parallel background jobs and waits without taking turns: full local suite/build here, scoped tests during implementation; optional hook override and independently checked packages in Phase 8 reference. Mechanical lane evaluation on committed branch diff. Measure the size budget on the same diff; over budget without an override → ask before push. Last, with the gates green: **pre-PR review** (§8b) — invoke every review skill the adapter names for this repository, concurrently, one pass each, every lane and mode; disposition into the ledger, commit the fixes, re-run the gates they touched, then go to Phase 9. Per PR, before that PR's first push.
9. **PR** — rebase before first push, then merge-in only; every push is a wave; batch the PUSH, never the WORK; never open red; flaky check → `rerun-failed`, never a commit. Phases 6–11 repeat per PR in the set; a dependent PR opens as a draft after the Phase 9 publication check passes, and its gate governs retarget and merge readiness (a `published` gate still blocks the push; § Multi-PR runs).
10. **Shepherd** — fresh `pr-shepherd` per wave, dispatched at wave 1 never at `gh pr create`; `review-wait` (unless Wave trigger is `external` for this PR) → `pr-threads --reviews` → triage → dispatch → `audit-wait` after any thread close (`--trigger` on a close with no push: it posts the one `/ai-review` comment the bot needs); heartbeat every ~30 min (60 min under `external`) (10a) with `delaySeconds` + `prompt` + `reason`. Once a PR waits on reviews, CI, merges or releases, the controller never polls in its own context: background waits and fresh shepherd waves only, resuming on a notification.
11. **Done** — checks green, zero unresolved threads, `reviewDecision` APPROVED, `audit-wait` none pending, `ready=` in timeline, **`mark done` + `run-metrics.py report` after the bookkeeping agent returns** (step-metrics.csv), **metrics row appended** (with `mode`) to `metrics.csv`, review ledger/per-pass metrics and run summary persisted. Retro after ten comparable completed runs.

## Red flags — stop and self-check

| Thought | Reality |
|---|---|
| "Thread replied and closed, the bot will audit it" | Only if a review run starts, and runs start on a push or an `/ai-review` comment. `audit-wait --trigger` posts it once. |
| "The PR body diagram is fine as ASCII" | GitHub clips wide plain fences. Diagrams are Mermaid, always. |
| "I'll just ask the user quickly" | Blocked AskUserQuestion froze a pipeline overnight. Expert agent first; PushNotification before any ask. |
| "The fable design agent can ask the user itself" | Subagents cannot reach them. The controller relays both directions and sends answers back to the SAME agent. |
| "Faster if I just fix the spec/plan myself" | The spec goes back to its `opus` author, the plan to its `fable` author. Controller triages and verifies; it does not author. |
| "The design agent died, I remember the design" | Reconstructing from memory loses the standing decisions. Seed a fresh agent from `/tmp/<slug>/design-brief.md`. |
| "Shepherd's been quiet, probably fine" | Silent ≠ fine. Read its transcript JSONL now. |
| "My watcher would tell me if it broke" | Only if you gave it a stall arm. Success-only watchers are mute on a dead agent. |
| "Feels simple, go lite" / "Feels risky, add five reviewers" | Evaluate lane triggers, then name the distinct risks and reviewer coverage. Size alone does not require a high-risk panel. |
| "Full lane means the same four agents twice" | Full defaults to two spec reviewers and one fresh plan reviewer. Add only named risk coverage; each phase has a different job. |
| "It's only MINOR but I'll fix it anyway" | Every unforced change is a new surface for the next round. Park it with a rationale line. |
| "Reviewer marked it MAJOR" | Severity comes from the failure scenario. No scenario → MINOR, whatever the label. |
| "The nit has a concrete scenario, so it is real" | The reviewer writes a scenario for every nit. Name the reach path (`file:line` a normal request enters today) or reply and close. |
| "It's a doc nit, the edit is free" | Each edit is a new diff for the next round to review. Reviewer nit with no reach path → reply and close, in docs too. |
| "Lite lane, so one review pass" | Lite drops security/architecture review, never `correctness/testing review`. Full runs both. |
| "I'll add the metrics row later" | Done includes the row. Later is never; the retro then has nothing to read. |
| "I'll mark the phase once I've got going" | The mark is the phase's first command. A late mark bills this phase's work to the previous one, and the retro compares the wrong numbers. |
| "One implementer per batch, so per-task numbers don't matter" | They do for the retro. Put the `mark <slug> task` command in the batch brief, one per task. |
| "That rejection was wrong, I'll reopen the finding as accepted" | A final disposition never changes, and `ledger-append` refuses the flip. Append a new id with `supersedes: <old id>` and its own disposition. |
| "review-runs.jsonl can wait, the step metrics have the tokens" | Tokens without finding counts can't say which reviewer earned its cost. Fill the skeleton from the ledger at Done. |
| "I'll estimate the tokens for the summary" | `run-metrics.py report` reads them from the transcripts. A missing number is a `note:`, never a guess. |
| "Full local suite before every push" | Scoped tests locally; CI is the gate. |
| "Pre-approval covers this extra PR too" | It covers the PR set agreed at Phase 1. A PR added later needs an explicit yes. |
| "The contract PR is green, mark the consumer PR ready now" | Its gate is merged, published or deployed, not green. A `merged`/`deployed` consumer opens as a draft now and goes ready only after the gate holds; a `published` one does not push until then. |
| "It's 2,900 lines, but the playbook pre-approved the push" | Pre-approval stops at 2,700 lines (GitHub's count, `.md` included) / 75 files / 200 KB. Past that, PushNotification + ask with the numbers and a split. |
| "I'll batch this fix with whatever the review finds next" | Batch the PUSH, never the WORK. Implement, test and commit a triaged fix immediately; hold only `git push`. |
| "Nothing to do but wait for the review" | Ask what the worktree is owed first: a triaged FIX, a parked doc correction, a queued cleanup. Idle-waiting is right only when the answer is genuinely nothing. |
| "This one feels small, I'll run it quick" | Recommend it, don't pick it. Unnamed options get one Phase 0 ask with the recommendation first; only "you pick" or an unattended dispatch lets the recommendation stand. |
| "They didn't say, so standard + fable is the default" | Unnamed is not a default. Ask once at Phase 0, with a request-specific recommendation. |
| "Budget is tight, so recommend quick" | Budget picks the model tier, risk picks the mode. Tight budget + risky request = `standard+no-fable`. |
| "I'll ask about quick mode after the brainstorm" | The model set picks the brainstorm agent's model, so both options are asked before it is dispatched. |
| "The request is complete, so the panel and code review can go too" | `brainstorm=skip` removes the design agent and the question round, nothing else. Lane, reviewer selection and Phase 7 follow the lane. |
| "The ticket is long, so recommend skip" | Length is not completeness. One open choice in the text recommends the brainstorm; the design agent exists to close it. |
| "No ticket was named, so the brainstorm has to run" | Completeness is judged on the content, not the source. A message or doc with concrete behaviour, a done-when list, an out-of-scope list and no open choice recommends skip exactly as a ticket does. |
| "No brainstorm, so I'll decide the PR set myself at Phase 4" | The PR set is part of the pre-approval. With `skip` the controller proposes it from the request in the Phase 1 status line; a later addition still needs an explicit yes. |
| "Quick mode, so skip the spec panel too" | Quick caps the spec panel at two reviewers; it never takes it to zero. The spec is the only artifact still challenged. |
| "Quick mode, so no plan needed" | Phase 5 is skipped, Phase 4 is not. The plan is the task list and the TDD matrix the inline implementation runs off. |
| "Inline TDD — I'll write the code and add the test after" | The failing test first IS the trade for the skipped plan panel. Code-first forfeits it. |
| "I implemented it inline, I can review it myself" | Never self-review. Phase 7 goes to a fresh `opus` subagent in quick mode exactly as in SDD. |
| "Quick mode, so push past the bail-out" | ~400 source lines or ~8–10 files ends inline. Hand the rest to SDD, record `inline-tdd→sdd`, don't ask. |
| "They picked Skip, so store never for this repo" | Only `Never for this repo` writes the preference. Skip covers this run alone. |
| "No UI at Phase 0, so frontend design is settled" | If the agreed design touches UI, ask at the Phase 1 checkpoint. |
| "frontend-design says be bold, so restyle the screen" | The repository's design system is the brief. Boldness only goes where the repo leaves room. |
| "The session is on fable, but every agent pins its own model, so fine" | The controller is a median 28% of a run's tokens and ran 7–10 s per message on fable. Get `/model opus` before the first dispatch; `effort-guard` denies until then. |
| "Multi-PR run, Phase 7 is already marked" | Each PR marks its own phases with `--pr <index>`. One shared mark billed four PRs' work to one phase. |
| "Gates take a while, I'll check on them" | Start them as background jobs and end the turn. Each check-in is a full-context turn. |
| "It's a one-line review fix, quicker to do it myself" | Phase 10 fixes go to a pr-shepherd. Inline fixing put 317–595 controller tool calls at ~220k context into each of the four heaviest runs' Phase 10. |
| "PR is open, start waiting on review" | Write the resume card, start the waits in the background, then push-notify for `/compact`. The controller entered Phase 10 at a median 245k context. |
| "The session is at high, so the agents are too; fine" | The matrix pins each role. Pass `model` and `effort` on every dispatch; `effort-guard` denies the ones that do not match. |
| "No matrix row for this agent, let it inherit" | Inheriting put fix rounds and bookkeeping on the session tier. Add the row, then dispatch. |
| "This task looks hard, give it opus" | `opus` needs the plan's named risk (`Complexity risk:`) or a failed `sonnet` attempt (`Escalated after:`). |
| "Gates are green, push" | Run the adapter's pre-PR review skills first (§8b). Each bot finding caught before the push saves a 25–100 min Phase 10 wave. |
| "I remember what Phase N says" | You remember this summary. Read `reference/` for the phase before acting. |
