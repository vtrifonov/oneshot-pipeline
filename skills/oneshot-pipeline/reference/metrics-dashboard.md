# Cross-run metrics: rollup tables and the dashboard

Read at Phase 11 after `report` and the `metrics.csv` row, or when the user asks how runs compare.
The retro section of `phase-11-done-retro.md` says how to judge the numbers;
this file says how they are produced and shown.

## Tables

`python3 <skill-dir>/scripts/run-metrics.py rollup` writes three flat JSON arrays under
`<skill-dir>/runs/_rollup/` (gitignored, rebuilt from scratch each time, unchanged files keep their
mtime):

| File | One row per | Joined from |
|---|---|---|
| `runs.json` | run | `runs/<folder>/run-summary.json` (or a multi-PR run's per-PR `run-summary-pr<n>.json` files, merged: run-level fields from the first, every PR in `prs`, every quality note), the `metrics.csv` row (by PR number, else by Jira key in the run id; a multi-PR run's other PRs' rows go to `csv_more`), step totals, the ledger's accepted B/M/m, `metrics_quality_notes` failure classes, papercuts on the same date and project |
| `steps.json` | step-metrics row (phase, controller, inline, agent, task, total) | `runs/<folder>/step-metrics.json`, else that run's rows in `step-metrics.csv`; plus `run_id`, `lane`, `mode`, `date`. Rows reported since 2026-10-28 also carry `effort`, `thinking_tokens`, `thinking_s` and `latency_s`; since 2026-11-03 `phase_basis` (`prefix`: the dispatch description's `pN` set the phase; `mark`: the phase mark active at the time did; since 2026-12-04 `pr`: an unprefixed description named a PR, and that PR's latest phase mark did); since 2026-11-26 `pr`, the PR index of a multi-PR run's phase track (`mark … phase N --pr K`, or `PRk` in a dispatch description), empty for run-level rows |
| `reviews.json` | reviewer pass | `review-runs.jsonl`, with `reported`/`accepted` parsed to `[B, M, m]` and `accepted_bm`; `lens` normalised to `<stage>:<scope>` (`code:correctness-testing`, `spec:security`, `code:recheck`, …) and the ledger's spelling kept in `lens_raw`; `effort` and `thinking_tokens` when the skeleton carried them |

A run with artifacts in a target repository is copied into `runs/<run_id>/` first (the four
artifact files and any per-PR run summaries only, and only when the source is newer; `.source` records where it came from). The
places to look are globs in `<skill-dir>/rollup-sources.local.json`, per machine and gitignored:

```json
{"run_dirs": ["~/projects/<repo>/docs/superpowers/reviews/*", "~/work/superpowers-docs/*"]}
```

Each glob names run directories; artifacts may sit in the directory itself or under its `reviews/`
or `run/` child. A directory nested under another matched one is skipped. Rows of `metrics.csv`
that match no run become `csv-<date>-<pr|jira>` rows, so the per-run trend still covers them.

`run-metrics.py show` prints the last 15 runs (`--all` for every one); `--run <id>` one run's phases,
agents, tasks and passes; `--lenses` reviewer value; `--phases` per-lane medians; `--failures`
failure classes and papercuts; `--retro` the retro candidates below; `--effort` output, thinking share
and API latency per role, model and reasoning effort; `--json` the retro list and lens stats for a
script.

## Effort, thinking and latency

Every assistant entry in a transcript records the reasoning effort it ran at (`effort`,
`perTurnEffort`), its thinking time (`thinkingDurationMs`) and, in `usage.output_tokens_details`,
the thinking tokens inside `output_tokens`; the matching `api-request` entry gives the send time.
`report` folds these into each row: `effort` is the dominant level with any others joined by `+`
(`medium`, `high+medium`); `thinking_tokens` is deduplicated per API message like the other usage
fields; `thinking_s` adds up per content block; `latency_s` is the api-request time to the last
assistant entry of that request, summed over the row's messages (model time plus queueing, so it
is a floor on agent wall time, not a measure of model speed).

Reading them: output per message is not an effort signal (authors write long artifacts, tool-only
turns are tiny); the thinking share of output and latency per message are. Baseline measured on the
runs to 2026-10-26: `opus` and `sonnet` agents at `medium`, `fable` at `high`, thinking share
roughly 30–45% for reviewers on opus; the 2026-10-27 run ran at `high` throughout, so
`show --effort` already holds both arms for quick-mode runs. A change to the model matrix is evaluated one role at a
time, against escaped defects (Phase 10 accepted findings on the same PR) and reviewer yield, not
against dry rate alone: with four to eight passes per arm a dry-rate difference is noise. The
decisive design when a change matters is a paired replay: the same frozen artifact or diff reviewed
by the same prompt and model at both efforts, scored against the ledger's confirmed findings.

## Retro candidates

Computed identically by `show --retro` and the dashboard's `dash.calc`:

- a phase row over 2x the median for the same lane and phase (wall or output tokens), ignoring
  phases under 2 minutes or 5k output tokens;
- a lens with five or more measured passes whose last five accepted no BLOCKER/MAJOR;
- a `task` row over 10 minutes active;
- a run whose human wait exceeds 25% of wall time.

An empty list prints why (how many runs have step metrics, how many passes carry accepted counts).

## Dashboard refresh (Phase 11)

The dashboard is a Claude Dashboard artifact fed by the three files as attached files. Its URL and
the three dataset ids live in `rollup-sources.local.json`:

```json
{"run_dirs": ["..."], "dashboard": {"url": "https://claude.ai/artifact/<id>",
  "datasets": {"runs": "runs", "steps": "steps", "reviews": "reviews"}}}
```

After `rollup`, for each of the three files:

1. Upload it as an asset of that artifact (Artifact tool: `publish` with `url`, `asset: true`,
   `file_path` = the rollup file; one call per file, JSON is text). The result gives the new
   `/_blob/<id>` url.
2. `ArtifactData update` (`url`, `collection: "datasets"`, `doc_id` = the dataset id, `if_version`
   from a prior `get`) with `source: {kind: "file", url: "<blob url>", name: "<file>.json"}` and
   `updated: {at: "<ISO now>", by: "oneshot-pipeline Phase 11 (<run_id>)"}`.

Nothing else changes. The page re-reads the files on its next load. Skip the refresh when
`rollup-sources.local.json` has no `dashboard` entry or the artifact tools are unavailable in the
session; a tool that the session's or the repository's settings deny counts as unavailable (a
repository whose settings deny `ArtifactData`, for example). The tables are still rebuilt locally.
The final report always has one line on the refresh: `dashboard: refreshed` or `dashboard: skipped
(<reason>)`, so a skipped refresh can be run later from a session that has the tools.

## Reading the numbers

- `total_tokens` is dominated by cache reads; compare `output` and `cache_write` first.
- `effort` is `?`/empty on rows reported before 2026-10-28; `show --effort` groups them separately.
- `human_wait_s` on rows reported before 2026-10-28 and not re-reported since (codex-usage-2026-10-26 and
  earlier) counts agent notifications ("Another Claude session sent a message") as typed input, so it
  overstates waiting by up to 10x; after the fix, real human wait is minutes per run unless the user
  was away.
- Step rows before 2026-10-26 have no `task` rows; batched implementers before then are one row each.
- Agent and task rows reported before 2026-11-03 took their phase from the mark active at dispatch, so a
  multi-PR run that looped phases 6–10 without re-marking piled later PRs' implementers and reviews into
  one phase (sandbox-loop-speed's "Phase 8: 5h21, 1.9M output" is PR4–PR7's Phase 6–7 work). Rows since
  then follow the `pN` dispatch prefix (`phase_basis` = `prefix`); phase rows keep mark-based wall time.
  Runs that shared a controller session with another run carry the other run's agents unless `report`
  ran with `--run-key`; controller rows are never split.
- Some per-task splits were backfilled from commit times (`metrics_quality_notes` says so).
- `metrics.csv` B/M/m before policy `2026-09-risk-panels` are not comparable to later rows.
- The ledger's accepted B/M/m counts every `accepted-*` disposition (`accepted-cheap`, `accepted-spec-amend`,
  `accepted-departure`, ...); before 2026-11-03 only the bare `accepted` counted, so older rollups
  under-reported runs that used the variants.
- Lens names are normalised at rollup to `<stage>:<scope>`, with rechecks as `<stage>:recheck`, so a
  dry streak counts one scope across every spelling. Rows whose phase was missing land under
  `other:`. The ledger's own spelling stays in `lens_raw`.
- Multi-PR runs marked per PR (since 2026-11-26) have one phase row per (phase, PR), so the lane medians
  compare one PR's Phase 7 with another's; older multi-PR runs have one row for all PRs and inflate
  the medians they join.
- Rows reported before 2026-12-04 credit an unprefixed agent that names a PR (`PR 3 T14-T16`) to the
  latest phase mark of any PR, and run every PR's last phase to the end of the run even after it
  merged. Since then such an agent follows its PR's track, and a `merged` mark
  (`mark <slug> merged --pr <K>`) ends that PR's phase window. One run's 13h "phase 8 PR3" held 7h42
  idle and 3h57 wait under the old rules.
- Before 2026-11-26, a multi-PR run's per-PR summaries were not read: its other PRs showed as separate
  `csv-…` rows, and the run count was about 80 higher.

## Review-wave retro

For a two-week window, report the share of PRs with at least four fixer dispatches among PRs with a known wave count. For recurrence, sum `fix_pushes_with_repeat` and divide by the sum of `fix_pushes_reviewed` across PRs with both counts known. Report the denominator and how many PRs supplied it. Zero denominator means unavailable. Read new observations from `runs.json` → `wave_metrics_by_pr`; use the existing PR CSV wave counts for historical comparisons and flag differences in how waves were counted. A missing recurrence measure stays unknown.
