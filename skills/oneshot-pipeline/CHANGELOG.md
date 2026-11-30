# oneshot-pipeline changelog

Contract changes to this skill, newest last, each with before, after and the evidence behind it.

## 2026-11-30 — multi-PR retro

Source: the retro of a multi-PR run and the "Problems and gaps" notes of its run summary.

### 1. Phase 7 and Phase 10 findings go to the ledger as they happen

- **Before:** the ledger held Phase 3 and 5 records only in practice. Phase 10 said to append thread records, but named no outcome values, and Phase 7 said nothing about the ledger.
- **After:** every BLOCKER/MAJOR/MINOR from a Phase 7 pass is a ledger record at triage (`id`, `phase: 7`, `pr`, `lens`, `severity`, `disposition`). Every Phase 10 thread gets a triage record (`id` `<pr>:<thread>`, `severity`, `triage`, no disposition) and an outcome record with `disposition` `fixed`, `closed_no_change` or `parked`. The controller writes the outcome records from the shepherd's report; the shepherd never writes the ledger (stated in `reference/phase-10-shepherd.md`, the pr-shepherd agent and the 10b script's report line). Record shapes live in `reference/review-policy.md` § Phase 7 and Phase 10 records, and Phase 11 names the records each metrics column counts.
- **Why:** In a multi-PR retro, `review_bmm`, `bot_threads`, `threads_fixed` and `threads_closed_no_change` were `NA` for every PR, and the code-review lenses could not be scored (retro, Sample and limits; proposal 1). No script computes these columns; Phase 11 counts them from the ledger, so no script change was needed.
