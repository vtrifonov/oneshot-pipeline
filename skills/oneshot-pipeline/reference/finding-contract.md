# Finding contract

The one exception is the reviewer a pre-PR review skill dispatches (Phase 8 §8b). It gets the skill's own prompt verbatim, and the controller maps its severities into this contract at disposition (`reference/phases-7-9-review-gates-pr.md` §8b).

A finding has four parts, in this order: **severity**, **claim** (one sentence), **failure scenario** (concrete input or state → wrong output, crash, or violated invariant), **fix sketch**. Severity is derived from the scenario, not asserted:

- **BLOCKER** — security, data loss, deploy-safety rule, or a spec requirement not met.
- **MAJOR** — correctness bug, missing test for a stated invariant, coupled surface left out.
- **MINOR** — anything without a concrete failure scenario: style, naming, hypothetical future need, "consider", "could be cleaner". Also a real scenario that is a corner case: it needs an unusual setup, is already recoverable or caught elsewhere, or the fix costs more than the risk.

**A finding the reviewer itself labelled a nit** (`ai-review:sev=nit`, or "Nit" in its heading) is MINOR. It is MAJOR only with a **reach path**: a request or input that normal use sends through the code as it ships on this head, named with the `file:line` where it enters. A scenario that depends on a change nobody has made (a future route or file, a later reassignment, configuration that is not in the repository) has no reach path. This holds for a nit on a spec or plan file too: a cheap edit is still an edit the next review round reads.

Controller disposition: validate premises and deduplicate first; mark accepted/rejected/duplicate/unresolved with evidence. A plausible scenario is not proof. Fix every accepted BLOCKER and MAJOR (fix the class, not the instance). MINOR is **optional by default** — apply only when it is a one-line change in a file already being edited; otherwise list it under "Parked (MINOR)" in the PR body with one line of rationale. On a bot thread, MINOR means a rationale reply and a close with no edit (Phase 10). A finding that arrives without a failure scenario is MINOR regardless of the label the reviewer put on it. A clean review is valid; no finding quota. Check premises before adding guards or tests for impossible states.
