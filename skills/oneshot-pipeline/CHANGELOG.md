# oneshot-pipeline changelog

Contract changes to this skill, newest last, each with before, after and the evidence behind it.

## 2026-11-30 — multi-PR retro

Source: the retro of a multi-PR run and the "Problems and gaps" notes of its run summary.

### 1. Phase 7 and Phase 10 findings go to the ledger as they happen

- **Before:** the ledger held Phase 3 and 5 records only in practice. Phase 10 said to append thread records, but named no outcome values, and Phase 7 said nothing about the ledger.
- **After:** every BLOCKER/MAJOR/MINOR from a Phase 7 pass is a ledger record at triage (`id`, `phase: 7`, `pr`, `lens`, `severity`, `disposition`). Every Phase 10 thread gets a triage record (`id` `<pr>:<thread>`, `severity`, `triage`, no disposition) and an outcome record with `disposition` `fixed`, `closed_no_change` or `parked`. The controller writes the outcome records from the shepherd's report; the shepherd never writes the ledger (stated in `reference/phase-10-shepherd.md`, the pr-shepherd agent and the 10b script's report line). Record shapes live in `reference/review-policy.md` § Phase 7 and Phase 10 records, and Phase 11 names the records each metrics column counts.
- **Why:** In a multi-PR retro, `review_bmm`, `bot_threads`, `threads_fixed` and `threads_closed_no_change` were `NA` for every PR, and the code-review lenses could not be scored (retro, Sample and limits; proposal 1). No script computes these columns; Phase 11 counts them from the ledger, so no script change was needed.

### 2. Split large PRs at plan time; a wave budget per PR

- **Before:** Phase 4 opened a docs-only PR first when a code PR came within ~500 lines of the 2,700 cap, but did not split code PRs; splits happened mid-implementation at the 1,800-line checkpoint. Phase 10 had no wave limit in 10a, and 10b defaulted to 6 waves.
- **After:** Phase 1 sizes each code PR against a ~2,000-line planning threshold. Phase 4 states each PR's projection on a `Projected size:` line and splits any PR over ~2,000 lines in the plan, leaving ~700 lines under the cap for fix rounds and waves; the split is asked once, before Phase 5. Phase 10 gives each PR a budget of 4 waves (`wave_budget` and `wave` lines in `timeline.txt`); when it runs out the controller sends a PushNotification and asks the owner for a decision (known-gap ruling, more waves, or a follow-up PR) instead of a 5th wave. 10b's `maxWaves` default drops from 6 to 4 and is passed as the remaining budget.
- **Why:** In a multi-PR retro, one PR was split into three during implementation, several PRs sat just under the size cap with every wave fix paired with a trim, and the review waves cost a large share of agent output (retro, Notable event 5; proposal 8).

### 3. Usage-limit pauses are recorded, and a resume check is standard

- **Before:** a usage-limit or API stop left no trace. `run-metrics.py report` counted the stopped time as idle or as agent active time, and each resume was improvised.
- **After:** the controller appends `PAUSE reason=usage-limit|api-error at=<iso>` and `RESUME at=<iso>` to `timeline.txt`. `report` reads them: pause time inside a controller gap counts as `human_wait_s` (never `idle_s`), and it is taken out of agent and task `active_s`. A PAUSE with no RESUME runs to the end of the window, and every window is listed in a `note:`. No new column: pause time is reported under `human_wait_s`, which already means excluded wait. `reference/phase-10-shepherd.md` § Pauses and resume holds the four-step resume check (stop stale watchers, check each in-flight agent's worktree and SendMessage only an agent that died on an error, re-arm `review-wait` and `thread-watch` per open PR, check every open PR's mergeability and CI). Tests: `bin/tests/run-metrics-report.test.py` (pause windows, a PAUSE without RESUME, malformed lines).
- **Why:** In a multi-PR retro, the run stopped several times on usage limits; its Phase 10 rows read as many hours of wall time, and every restart needed a worktree check (retro, Notable event 3; proposal 7).
