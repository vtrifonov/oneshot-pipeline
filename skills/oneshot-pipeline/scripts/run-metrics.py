#!/usr/bin/env python3
"""Per-phase and per-step time and token metrics for a one-shot run.

Six subcommands (rollup and show live in metrics_rollup.py):

  mark <slug> phase <N> [--pr K]
                               phase N starts now (0..11). Without --pr it is a run-level
                               phase and ends at the next mark. With --pr (multi-PR runs,
                               phases 6-11 of PR K) it ends at PR K's next mark or the next
                               run-level mark, so PR 1's Phase 10 keeps running while PR 2
                               goes through 6-8, and each (phase, PR) gets its own row
  mark <slug> start <step>     an inline controller step starts (e.g. p6-task-3, p8-gates)
  mark <slug> end <step>       that step ends
  mark <slug> done             legacy reporting cutoff; does not finalize a run
  mark <slug> merged --pr K    PR K merged: its phase track ends here, so later controller
                               time goes to the latest PR track still open (or to "?" when
                               none is), not to PR K. A later phase mark for PR K reopens it
  mark <slug> task <label> --agent "<dispatch description>"
                               a subagent starts plan task <label> (e.g. T7); run BY the
                               agent as the first command of each task it implements.
                               --agent must name one of the run's dispatch descriptions,
                               by full text (case and whitespace folded) or by its
                               'pN PRx Tn/m' prefix; the mark stores that exact
                               description, and fails when none matches. With no
                               readable transcripts it warns and writes the mark as given
  --pr K                       a PR index, digits with an optional letter: 2, 2a, 2b
  any mark takes --at <ISO>    to backfill a boundary (e.g. from a commit time)

  report <slug> [--run-id ID] [--mode M] [--lane L] [--csv PATH] [--no-csv]
                [--artifacts DIR] [--run-key KEY ...]
  ledger-append <ledger> ['<json>' ...] [--from FILE]
                               append review-ledger records (one JSON object per argument,
                               or JSONL from FILE); writes nothing and exits 1 when any
                               record changes a final disposition or its duplicate_of, or
                               has a disposition/status outside review-policy.md
  ledger-check <ledger>        the same rules over a whole ledger, line by line
  rollup [--home DIR] [--papercuts PATH]
                               cross-run tables in <skill-dir>/runs/_rollup/ (runs, steps,
                               reviews); copies newer artifacts from the run directories
                               listed in rollup-sources.local.json into runs/<run_id>/
  show [--run ID | --lenses | --phases | --failures | --retro | --json] [--all]
                               text views over the rollup; default: the last 15 runs

Marks go to /tmp/<slug>/marks.tsv (ISO time, kind, label[, agent]). report reads the
Claude Code transcripts, so nothing has to be logged by hand per agent:

- Controller sessions: every top-level <projects>/*/<session>.jsonl, modified
  since the first mark, whose text contains "run-metrics.py mark <slug> ".
  Several match after a resume or a /clear; all count.
- Agents: <session>/subagents/agent-*.jsonl (+ .meta.json for description,
  agent type, spawn depth). An agent belongs to the phase its dispatch
  description names (`p7 security review` -> phase 7; `phase_basis` = prefix),
  else to the phase active at its first message (`phase_basis` = mark). The
  prefix wins because a multi-PR run marks phases once and then loops 6-10
  per PR, and the controller does not re-mark every switch. Phase rows keep
  mark-based wall time; their tokens follow the attribution. A phase that
  only prefixes name gets a row without wall time and a note. A description
  with no pN prefix that names a PR ("PR 3 T14-T16", "PR4 review") takes
  that PR's latest phase mark at its first message (`phase_basis` = pr),
  when the PR has its own track; the row's `pr` is that PR.
- --run-key KEY (repeatable): with keys given, an agent whose description
  names none of them and that has no task marks is left out and listed in a
  note. Use it when several runs shared one controller session (Jira keys,
  PR numbers), or their agents land in each other's tables. Controller rows
  cannot be split that way; the note says so.

Pauses: `PAUSE reason=usage-limit|api-error at=<iso>` and `RESUME at=<iso>` lines in
/tmp/<slug>/timeline.txt mark a stop on a usage limit or an API outage. Like a human wait,
that time is excluded: inside a controller gap it counts as human_wait_s (never idle_s),
and it is taken out of agent and task active_s. A PAUSE with no RESUME runs to the end.

Only messages between the first mark and the done mark (or now) count. Usage
is deduplicated per API message id. Tokens are split into input (uncached),
cache_write, cache_read and output, per model. Each row also carries the
reasoning `effort` the entries ran at (dominant level first: `medium`,
`high+medium`), `thinking_tokens` (a part of output), `thinking_s` (summed
thinkingDurationMs) and `latency_s` (api-request entry to the last assistant
entry of that request: model time plus queueing, summed over messages).

- Tasks: an agent that implements several plan tasks is split at its task
  marks into one `task` row per task (its messages before the first mark go
  to the first task). The agent row still carries the whole agent.

Writes /tmp/<slug>/step-metrics.json and, unless --no-csv, replaces this
run's rows in <skill-dir>/step-metrics.csv (one row per agent, task, inline
step, controller-per-phase, phase and total). Prints a compact table.

Also writes /tmp/<slug>/review-runs.skeleton.jsonl: one review-policy record
per agent whose description names a review or recheck, with its PR index, time
and tokens filled and the finding fields null for the controller to fill from
the ledger. An agent whose description also names fixing, a flake, a probe, an
implementer, a shepherd or wave, a merge, rebase or trim is not a review pass
and stays out ("p7 PR2c recheck fixes", "p10 flaky review-page test"). With --artifacts DIR, a missing DIR/review-runs.jsonl is a note.

A file the controller itself edited during Phase 10 is a note too, unless it is
run bookkeeping (scratch paths, Claude config, the --artifacts directory):
Phase 10 fixes belong to a pr-shepherd.
"""
import re
import argparse
import collections
import csv
import datetime as dt
import fcntl
import io
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import metrics_rollup  # noqa: E402

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
CSV_FIELDS = [
    "run_id", "date", "mode", "lane", "phase", "kind", "step", "agent_type", "model", "depth",
    "started_at", "ended_at", "wall_s", "active_s", "human_wait_s", "idle_s", "messages",
    "input", "cache_write", "cache_read", "output", "total_tokens",
    "effort", "thinking_tokens", "thinking_s", "latency_s", "phase_basis", "pr",
]
TOKEN_KEYS = ["input", "cache_write", "cache_read", "output"]
# Per-message extras summed like tokens: thinking tokens (already inside output), thinking
# wall time, and API latency (api-request entry to the last assistant entry of that request).
EXTRA_KEYS = ["thinking_tokens", "thinking_s", "latency_s"]
HUMAN_GAP_S = 30
IDLE_GAP_S = 120
# A review pass: the words review or recheck ("ReviewPage" is not one). An agent whose description
# also names fixing, a flake, a probe or implementing is not a review pass, whatever else it says:
# "p7 PR2c recheck fixes" applies recheck findings, "p10 flaky review-page test" chases a flake.
REVIEW_STEP = re.compile(r"\b(review|recheck|re-review)\b", re.IGNORECASE)
NOT_REVIEWER = re.compile(r"\b(fix|fixes|fixer|fixing|flake|flaky|probe|implement|implementer|implementing|"
                          r"shepherd|wave|merge|rebase|trim)\b", re.IGNORECASE)
# Dispatch descriptions start with the phase they belong to: "p7 security review", "p6 PR2 T3/8 implementer".
PHASE_PREFIX = re.compile(r"^p(\d{1,2})\b")
# The PR index in a description ("p6 PR2 T3/8 implementer", "p7 PR2a review"); "PR 23712" is a PR number.
PR_INDEX = re.compile(r"\bPR ?(\d{1,2}[a-z]?)\b", re.IGNORECASE)
PR_INDEX_VALUE = re.compile(r"^\d{1,2}[a-z]?$")
# The task prefix of a description, normalised: "p6 pr2a t4-t6/9", "p6 t10/15", "p6 t4-5/15".
TASK_PREFIX = re.compile(r"^p\d{1,2}(?: pr ?\d{1,2}[a-z]?)? t\d+(?:-t?\d+)?(?:/\d+)?(?=\s|$)")
EDIT_TOOLS = ("Edit", "MultiEdit", "Write", "NotebookEdit")
BOOKKEEPING_PATHS = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/")
PAUSE_LINE = re.compile(r"^\s*(PAUSE|RESUME)\b(.*)$")


def now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(raw):
    return dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))


def run_dir(slug):
    return pathlib.Path("/tmp") / slug


def projects_root():
    config = os.environ.get("CLAUDE_CONFIG_DIR") or str(pathlib.Path.home() / ".claude")
    return pathlib.Path(config) / "projects"


def norm_desc(text):
    """Case and whitespace folded: '  P6   t1 IMPLEMENTER ' -> 'p6 t1 implementer'."""
    return " ".join((text or "").lower().split())


def task_prefix(text):
    """The 'pN PRx Tn/m' prefix of a description, normalised ('p6 pr2a t4-t6/9'), or None."""
    match = TASK_PREFIX.match(norm_desc(text))
    return match.group(0).replace(" pr ", " pr") if match else None


def match_description(label, candidates, at=None):
    """The dispatch description a task mark's --agent text names, or None.

    candidates: (description, started) pairs. An exact match after folding case and whitespace
    wins; otherwise the 'pN PRx Tn/m' prefixes must be equal. Among several matches (a fix agent
    shares its task's prefix, a retry shares its description) the latest one started by `at`.
    """
    key = norm_desc(label)
    pool = [c for c in candidates if norm_desc(c[0]) == key]
    if not pool:
        prefix = task_prefix(label)
        pool = [c for c in candidates if prefix and task_prefix(c[0]) == prefix]
    if not pool:
        return None
    if at is not None:
        pool = [c for c in pool if c[1] <= at] or pool
    return max(pool, key=lambda c: c[1])[0]


def dispatch_descriptions(slug, start):
    """(description, started) for every agent of the run's controller sessions, from .meta.json."""
    out = []
    for session in find_sessions(slug, start):
        for meta_path in sorted((session.parent / session.stem / "subagents").glob("agent-*.meta.json")):
            try:
                meta = json.loads(meta_path.read_text())
                started = dt.datetime.fromtimestamp(meta_path.stat().st_mtime, dt.timezone.utc)
            except (OSError, ValueError):
                continue
            description = meta.get("description") or meta.get("name")
            if description:
                out.append((description, started))
    return out


def resolve_task_agent(slug, agent, when):
    """The exact dispatch description a task mark names; exits when it names none."""
    path = run_dir(slug) / "marks.tsv"
    start = when - dt.timedelta(days=2)
    if path.exists():
        first = next((line.split("\t")[0] for line in path.read_text().splitlines() if line.strip()), None)
        if first:
            start = min(start, parse_ts(first))
    candidates = dispatch_descriptions(slug, start)
    if not candidates:
        print(f"warning: no dispatch descriptions found for {slug} (no controller transcript names "
              f"'run-metrics.py mark {slug} '); the task mark is written unchecked", file=sys.stderr)
        return agent
    found = match_description(agent, candidates, when)
    if found:
        return found
    named = sorted({d for d, _ in candidates if PHASE_PREFIX.match(norm_desc(d))})
    shown = "\n  ".join(named[-15:]) or "(none with a pN prefix)"
    sys.exit(f"mark task: --agent {agent!r} matches no dispatch description of this run, by full text or by "
             f"its 'pN PRx Tn/m' prefix. Pass your exact dispatch description. Recent descriptions:\n  {shown}")


def cmd_mark(args):
    if args.kind in ("start", "end") and not args.label:
        sys.exit(f"mark {args.kind} needs a step label")
    if args.kind == "phase" and not args.label:
        sys.exit("mark phase needs a phase number")
    if args.kind == "task" and not (args.label and args.agent):
        sys.exit('mark task needs a task label and --agent "<dispatch description>"')
    if args.kind == "merged" and (args.label or not args.pr):
        sys.exit("mark merged takes --pr <index> and no label: `mark <slug> merged --pr 2`")
    if args.pr and args.kind not in ("phase", "merged"):
        sys.exit("--pr goes on a phase or merged mark only")
    if args.pr:
        index = args.pr.strip().lower()
        if not PR_INDEX_VALUE.match(index):
            sys.exit(f"--pr takes a PR index such as 2 or 2a, not {args.pr!r}")
        args.agent = f"pr={index.lstrip('0') or '0'}"
    when = now_iso()
    if args.at:
        when = parse_ts(args.at).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if args.kind == "task":
        args.agent = resolve_task_agent(args.slug, args.agent, parse_ts(when))
    agent = (args.agent or "").replace("\t", " ")
    path = run_dir(args.slug) / "marks.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(f"{when}\t{args.kind}\t{args.label or ''}" + (f"\t{agent}" if agent else "") + "\n")
    return 0


def parse_ledger_records(texts):
    """(records, problems) from JSON texts; a problem names the record's 1-based position."""
    records, problems = [], []
    for position, text in enumerate(texts, 1):
        try:
            rec = json.loads(text)
        except ValueError:
            rec = None
        if not isinstance(rec, dict):
            problems.append(f"record {position}: not a JSON object")
        elif not isinstance(rec.get("id"), str) or not rec["id"].strip():
            problems.append(f"record {position}: needs a string `id`")
        else:
            records.append(rec)
    return records, problems


def cmd_ledger_append(args):
    texts = list(args.records)
    if args.source:
        texts += [line for line in pathlib.Path(args.source).read_text().splitlines() if line.strip()]
    if not texts:
        sys.exit("ledger-append needs at least one JSON record, as an argument or with --from FILE")
    records, problems = parse_ledger_records(texts)
    path = pathlib.Path(args.ledger)
    existing = metrics_rollup.read_jsonl(path)
    if not problems:
        problems = metrics_rollup.ledger_append_problems(existing, records)
    if problems:
        print(f"ledger-append: nothing written to {path}:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    needs_newline = path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n")
    with path.open("a") as fh:
        if needs_newline:
            fh.write("\n")
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"appended {len(records)} record{'s' if len(records) != 1 else ''} to {path}")
    return 0


def cmd_ledger_check(args):
    path = pathlib.Path(args.ledger)
    try:
        lines = path.read_text().splitlines()
    except OSError as err:
        sys.exit(f"ledger-check: cannot read {path}: {err}")
    seen, problems, count = [], [], 0
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        count += 1
        parsed, bad = parse_ledger_records([line])
        problems += [f"line {number}: {p.split(': ', 1)[1]}" for p in bad]
        for rec in parsed:
            problems += [f"line {number}: {p}" for p in metrics_rollup.ledger_append_problems(seen, [rec])]
            seen.append(rec)
    if problems:
        print(f"{path}: {count} records, {len(problems)} problem{'s' if len(problems) != 1 else ''}")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"{path}: {count} records, no problems")
    return 0


def read_marks(slug):
    path = run_dir(slug) / "marks.tsv"
    if not path.exists():
        sys.exit(f"no marks at {path}; run `mark {slug} phase 0` at the start of a run")
    marks = []
    for line in path.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            marks.append((parse_ts(parts[0]), parts[1], parts[2] if len(parts) > 2 else "",
                          parts[3] if len(parts) > 3 else ""))
    return sorted(marks, key=lambda m: m[0])


def pr_of(extra):
    """'pr=2' (a phase mark's fourth column) -> '2'; anything else -> ''."""
    return extra[3:] if extra.startswith("pr=") else ""


def pr_named(step):
    """The PR index a description names ('PR3', 'PR 3', 'pr2a'), normalized like `mark --pr`; '' for none."""
    match = PR_INDEX.search(step or "")
    return (match.group(1).lower().lstrip("0") or "0") if match else ""


def pr_phase_at(phase_marks, ts, pr):
    """The label of PR `pr`'s latest phase mark at ts, or None."""
    current = None
    for mark_ts, (phase, mark_pr) in phase_marks:
        if mark_ts > ts:
            break
        if mark_pr == pr:
            current = phase
    return current


def agent_phase(step, phase_marks, first, merged=()):
    """((phase, pr), basis): the description's pN prefix and PRk index (`prefix`); else, for a description
    that names a PR with its own phase track, that PR's phase at its first message (`pr`); else the mark
    active at its first message (`mark`)."""
    active = phase_at(phase_marks, first, merged)
    named = pr_named(step)
    match = PHASE_PREFIX.match(step or "")
    if match:
        phase = str(int(match.group(1)))
        return (phase, named or (active[1] if active[0] == phase else "")), "prefix"
    track = pr_phase_at(phase_marks, first, named) if named else None
    if track:
        return (track, named), "pr"
    return active, "mark"


def agent_matches(step, keys):
    return any(key.lower() in (step or "").lower() for key in keys)


def active_seconds(first, last, pauses=()):
    """first -> last, less the time inside PAUSE -> RESUME windows."""
    return round((last - first).total_seconds() - paused_seconds(first, last, pauses))


def task_rows(base, phase, step, agent_marks, messages, phase_basis="mark", pauses=()):
    """Split one agent's messages at its task marks; earlier messages go to the first task."""
    out = []
    for i, (mark_ts, label) in enumerate(agent_marks):
        nxt = agent_marks[i + 1][0] if i + 1 < len(agent_marks) else None
        inside = [m for m in messages
                  if (i == 0 or m["ts"] >= mark_ts) and (nxt is None or m["ts"] < nxt)]
        if not inside:
            continue
        tokens, models = summarize(inside)
        first, last = inside[0]["ts"], inside[-1]["ts"]
        out.append(row(base, phase=phase, phase_basis=phase_basis, kind="task", step=f"{label} ({step})",
                       agent_type="", model=fmt_model(models), depth="", started_at=iso(first),
                       ended_at=iso(last), wall_s="", active_s=active_seconds(first, last, pauses),
                       human_wait_s="", idle_s="", messages=len(inside), tokens=tokens))
    return out


def is_review_pass(step):
    """A reviewer or recheck pass, not a fixer, flake chaser, CI probe or implementer that names one."""
    return bool(REVIEW_STEP.search(step or "")) and not NOT_REVIEWER.search(step or "")


def review_skeleton(run_id, phase, step, agent_id, first, last, tokens, pr=""):
    return {
        "schema_version": 1, "policy_version": "2026-09-risk-panels", "run_id": run_id,
        "phase": phase, "pr": pr or None, "reviewer_id": step, "agent_id": agent_id,
        "lens": metrics_rollup.canonical_lens(step, phase, "recheck" if "recheck" in step.lower() else "initial"),
        "artifact_revision": None, "pass_kind": "recheck" if "recheck" in step.lower() else "initial",
        "started_at": iso(first), "finished_at": iso(last),
        "elapsed_seconds": round((last - first).total_seconds()),
        "tokens": sum(tokens[k] for k in TOKEN_KEYS), "output_tokens": tokens["output"],
        "effort": fmt_effort(tokens["effort"]), "thinking_tokens": tokens["thinking_tokens"],
        "cost": None, "currency": None, "reported_bmm": None, "unique_accepted_bmm": None,
        "duplicate_count": None, "rejected_count": None, "unresolved_count": None, "finding_ids": None,
    }


def empty_tokens():
    out = {key: 0 for key in TOKEN_KEYS + EXTRA_KEYS}
    out["effort"] = collections.Counter()
    return out


def usage_tokens(usage):
    details = usage.get("output_tokens_details") or {}
    return {
        "input": usage.get("input_tokens") or 0,
        "cache_write": usage.get("cache_creation_input_tokens") or 0,
        "cache_read": usage.get("cache_read_input_tokens") or 0,
        "output": usage.get("output_tokens") or 0,
        "thinking_tokens": details.get("thinking_tokens") or 0,
    }


def fmt_effort(counter):
    """Dominant effort first, others joined with '+': 'medium', 'high+medium'."""
    return "+".join(level for level, _ in counter.most_common()) if counter else ""


# User entries the harness writes on the user's behalf: a gap before one of these is the
# controller waiting on an agent, a compaction or a timer, not on the human.
NOT_TYPED_PREFIXES = (
    "<",
    "Another Claude session sent a message",
    "This session is being continued from a previous conversation",
    "Heartbeat for ",
    "[SYSTEM NOTIFICATION",
)


def typed_by_human(text):
    return not text.lstrip().startswith(NOT_TYPED_PREFIXES)


def read_transcript(path, start, end, skip_sidechain, edits=None):
    """Return (messages, events). messages: one per API message id, in time order.
    events: (ts, role, is_human) for every entry, used for wait/idle gaps.
    edits, when given, collects (ts, file path) for every file-editing tool call."""
    by_id = {}
    events = []
    ask_ids = set()
    requests = {}      # api-request id -> sent timestamp
    request_last = {}  # api-request id -> (last assistant entry ts, message id)
    with path.open(errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            raw_ts = entry.get("timestamp")
            if raw_ts and entry.get("type") == "api-request" and entry.get("id"):
                requests[entry["id"]] = parse_ts(raw_ts)
                continue
            if not raw_ts or entry.get("type") not in ("assistant", "user"):
                continue
            if skip_sidechain and entry.get("isSidechain"):
                continue
            ts = parse_ts(raw_ts)
            if ts < start or ts > end:
                continue
            message = entry.get("message") or {}
            content = message.get("content")
            if entry["type"] == "assistant":
                for block in content if isinstance(content, list) else []:
                    if block.get("type") != "tool_use":
                        continue
                    if block.get("name") == "AskUserQuestion":
                        ask_ids.add(block.get("id"))
                    elif edits is not None and block.get("name") in EDIT_TOOLS:
                        tool_input = block.get("input") or {}
                        target = tool_input.get("file_path") or tool_input.get("notebook_path")
                        if target:
                            edits.append((ts, target))
                events.append((ts, "assistant", False))
                msg_id = message.get("id")
                model = message.get("model") or "unknown"
                usage = message.get("usage")
                if not msg_id or not usage or model == "<synthetic>":
                    continue
                tokens = usage_tokens(usage)
                tokens["thinking_s"] = (entry.get("thinkingDurationMs") or 0) / 1000
                tokens["latency_s"] = 0
                tokens["effort"] = collections.Counter()
                seen = by_id.get(msg_id)
                if seen:
                    # One API message is logged once per content block with the same usage: keep
                    # the max per token key, but thinking time is per block and adds up.
                    for key in TOKEN_KEYS + ["thinking_tokens"]:
                        seen["tokens"][key] = max(seen["tokens"][key], tokens[key])
                    seen["tokens"]["thinking_s"] += tokens["thinking_s"]
                else:
                    seen = by_id[msg_id] = {"ts": ts, "model": model, "tokens": tokens}
                    level = entry.get("effort") or entry.get("perTurnEffort")
                    if level:
                        seen["tokens"]["effort"][level] += 1
                ref = entry.get("requestRef")
                if ref:
                    request_last[ref] = (max(ts, request_last.get(ref, (ts, None))[0]), msg_id)
            else:
                is_human = False
                if isinstance(content, str):
                    is_human = not entry.get("isMeta") and typed_by_human(content)
                elif isinstance(content, list):
                    for block in content:
                        if block.get("type") == "text" and not entry.get("isMeta"):
                            is_human = typed_by_human(block.get("text", ""))
                        elif block.get("type") == "tool_result" and block.get("tool_use_id") in ask_ids:
                            is_human = True
                events.append((ts, "user", is_human))
    for ref, (last_ts, msg_id) in request_last.items():
        sent = requests.get(ref)
        if sent is not None and msg_id in by_id:
            by_id[msg_id]["tokens"]["latency_s"] = max(0.0, (last_ts - sent).total_seconds())
    messages = sorted(by_id.values(), key=lambda m: m["ts"])
    return messages, sorted(events, key=lambda e: e[0])


def find_sessions(slug, start):
    needle = f"run-metrics.py mark {slug} "
    floor = start.timestamp() - 60
    sessions = []
    root = projects_root()
    for path in root.glob("*/*.jsonl"):
        try:
            if path.stat().st_mtime < floor:
                continue
            with path.open(errors="replace") as fh:
                if any(needle in line for line in fh):
                    sessions.append(path)
        except OSError:
            continue
    return sessions


def is_bookkeeping(target, artifacts):
    """A run file the controller may edit in any phase: scratch, Claude config, durable artifacts."""
    resolved = os.path.realpath(os.path.expanduser(target))
    if target.startswith(BOOKKEEPING_PATHS) or resolved.startswith(BOOKKEEPING_PATHS):
        return True
    if "/.claude" in resolved:
        return True
    return bool(artifacts) and resolved.startswith(os.path.realpath(os.path.expanduser(artifacts)) + os.sep)


def mark_stop(phase_marks, i, end, merged=()):
    """When phase mark i ends. A run-level mark ends at the next mark of any kind; a PR's mark ends at
    that PR's next mark, the next run-level mark or that PR's `merged` mark, so PR tracks overlap."""
    ts, (_, pr) = phase_marks[i]
    stop = end
    for later_ts, (_, later_pr) in phase_marks[i + 1:]:
        if not pr or not later_pr or later_pr == pr:
            stop = later_ts
            break
    merges = [merged_ts for merged_ts, merged_pr in merged if pr and merged_pr == pr and merged_ts > ts]
    return min([stop] + merges)


def phase_at(phase_marks, ts, merged=()):
    """The (phase, pr) of the latest phase mark at ts, whatever its PR. A PR's mark stops counting at
    that PR's `merged` mark: the latest mark still open takes the time, and ("?", "") when none is."""
    current = phase_marks[0][1] if phase_marks else ("?", "")
    latest = -1
    for i, (mark_ts, phase) in enumerate(phase_marks):
        if mark_ts <= ts:
            current, latest = phase, i
        else:
            break
    if not merged or latest < 0:
        return current
    for i in range(latest, -1, -1):
        if mark_stop(phase_marks, i, ts + dt.timedelta(seconds=1), merged) > ts:
            return phase_marks[i][1]
    return ("?", "")


def phase_walls(phase_marks, end, merged=()):
    """Wall seconds per (phase, pr), each mark from its time to `mark_stop`."""
    walls = collections.Counter()
    for i, (ts, key) in enumerate(phase_marks):
        walls[key] += (mark_stop(phase_marks, i, end, merged) - ts).total_seconds()
    return walls


def add_tokens(target, tokens):
    for key in TOKEN_KEYS + EXTRA_KEYS:
        target[key] += tokens.get(key) or 0
    target["effort"].update(tokens.get("effort") or {})


def summarize(messages):
    tokens = empty_tokens()
    models = collections.Counter()
    for message in messages:
        add_tokens(tokens, message["tokens"])
        models[message["model"]] += 1
    return tokens, models


def read_pauses(slug, start, end):
    """(windows, notes): PAUSE -> RESUME windows from timeline.txt, clipped to [start, end].

    The controller appends `PAUSE reason=usage-limit|api-error at=<iso>` when it stops on a
    usage limit or an API outage, and `RESUME at=<iso>` when it carries on. A PAUSE with no
    RESUME runs to the end of the report window.
    """
    path = run_dir(slug) / "timeline.txt"
    if not path.exists():
        return [], []
    notes = []
    events = []
    for line in path.read_text(errors="replace").splitlines():
        match = PAUSE_LINE.match(line)
        if not match:
            continue
        fields = dict(re.findall(r"(\w+)=(\S+)", match.group(2)))
        if "at" not in fields:
            notes.append(f"{match.group(1)} line without at=<iso> in timeline.txt: {line.strip()!r}")
            continue
        try:
            when = parse_ts(fields["at"]).astimezone(dt.timezone.utc)
        except ValueError:
            notes.append(f"{match.group(1)} line with an unreadable at= in timeline.txt: {line.strip()!r}")
            continue
        events.append((when, match.group(1), fields.get("reason") or "unknown"))
    windows = []
    open_pause = None
    for when, kind, reason in sorted(events, key=lambda e: e[0]):
        if kind == "PAUSE" and open_pause is None:
            open_pause = (when, reason)
        elif kind == "RESUME" and open_pause is not None:
            windows.append((open_pause[0], when, open_pause[1]))
            open_pause = None
        elif kind == "RESUME":
            notes.append(f"RESUME at {iso(when)} has no open PAUSE in timeline.txt")
    if open_pause is not None:
        notes.append(f"PAUSE at {iso(open_pause[0])} has no RESUME: counted to the end of the report window")
        windows.append((open_pause[0], end, open_pause[1]))
    clipped = [(max(a, start), min(b, end), reason) for a, b, reason in windows if min(b, end) > max(a, start)]
    return clipped, notes


def paused_seconds(first, last, pauses):
    """Seconds of [first, last] inside PAUSE -> RESUME windows."""
    return sum(max(0.0, (min(last, b) - max(first, a)).total_seconds()) for a, b, _ in pauses)


def gaps(events, phase_marks, pauses=(), merged=()):
    """Per-phase human-wait and idle seconds from gaps between controller entries.

    A usage-limit or API-outage pause is excluded wait, like a human one: the part of a gap
    inside a PAUSE -> RESUME window counts as human wait, never as idle.
    """
    human = collections.Counter()
    idle = collections.Counter()
    for prev, cur in zip(events, events[1:]):
        gap = (cur[0] - prev[0]).total_seconds()
        phase = phase_at(phase_marks, prev[0], merged)
        paused = paused_seconds(prev[0], cur[0], pauses)
        if cur[2] and gap >= HUMAN_GAP_S:
            human[phase] += gap
        elif paused:
            human[phase] += paused
            if gap - paused >= IDLE_GAP_S:
                idle[phase] += gap - paused
        elif gap >= IDLE_GAP_S:
            idle[phase] += gap
    return human, idle


def row(base, **fields):
    out = dict(base)
    out.update(fields)
    out.setdefault("phase_basis", "mark")
    out.setdefault("pr", "")
    tokens = fields.get("tokens") or empty_tokens()
    out.pop("tokens", None)
    for key in TOKEN_KEYS:
        out[key] = tokens[key]
    out["total_tokens"] = sum(tokens[k] for k in TOKEN_KEYS)
    out["effort"] = fmt_effort(tokens["effort"])
    out["thinking_tokens"] = tokens["thinking_tokens"]
    out["thinking_s"] = round(tokens["thinking_s"])
    out["latency_s"] = round(tokens["latency_s"])
    return out


def fmt_model(models):
    return "+".join(name.removeprefix("claude-") for name, _ in models.most_common())


def iso(ts):
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ") if ts else ""


def cmd_report(args):
    marks = read_marks(args.slug)
    start = marks[0][0]
    done = [m[0] for m in marks if m[1] == "done"]
    end = getattr(args, "cutoff", None) or (done[-1] if done else dt.datetime.now(dt.timezone.utc))
    phase_marks = [(ts, (label, pr_of(extra))) for ts, kind, label, extra in marks if kind == "phase"]
    merged = [(ts, pr_of(extra)) for ts, kind, _, extra in marks if kind == "merged" and pr_of(extra)]
    pr_marked = any(key[1] for _, key in phase_marks)
    task_marks = collections.defaultdict(list)
    for ts, kind, label, agent in marks:
        if kind == "task":
            task_marks[agent].append((ts, label))
    step_windows = []
    open_steps = {}
    for ts, kind, label, _ in marks:
        if kind == "start":
            open_steps[label] = ts
        elif kind == "end" and label in open_steps:
            step_windows.append((label, open_steps.pop(label), ts))
    for label, ts in open_steps.items():
        step_windows.append((label, ts, end))

    sessions = find_sessions(args.slug, start)
    base = {
        "run_id": args.run_id or args.slug,
        "date": start.date().isoformat(),
        "mode": args.mode or "",
        "lane": args.lane or "",
    }
    rows = []
    notes = []
    pauses, pause_notes = read_pauses(args.slug, start, end)
    notes.extend(pause_notes)
    if pauses:
        by_reason = collections.Counter()
        for a, b, reason in pauses:
            by_reason[reason] += (b - a).total_seconds()
        notes.append(f"{len(pauses)} PAUSE/RESUME window{'s' if len(pauses) > 1 else ''} in timeline.txt ("
                     + ", ".join(f"{reason} {round(s)}s" for reason, s in sorted(by_reason.items()))
                     + ") counted as human_wait_s and taken out of agent and task active_s")
    if not sessions:
        notes.append(f"no controller transcript under {projects_root()} contains 'run-metrics.py mark {args.slug} '")

    controller_msgs = []
    controller_events = []
    controller_edits = []
    agents = []
    late_agents = []
    reviews = []
    now = dt.datetime.now(dt.timezone.utc)
    for session in sessions:
        messages, events = read_transcript(session, start, end, skip_sidechain=True, edits=controller_edits)
        controller_msgs.extend(messages)
        controller_events.extend(events)
        for agent_path in sorted((session.parent / session.stem / "subagents").glob("agent-*.jsonl")):
            agent_msgs, _ = read_transcript(agent_path, start, end, skip_sidechain=False)
            late_msgs = read_transcript(agent_path, end, now, skip_sidechain=False)[0] if done else []
            started_late = not agent_msgs and any(m["ts"] > end for m in late_msgs)
            if not agent_msgs and not started_late:
                continue
            meta_path = agent_path.with_name(agent_path.stem + ".meta.json")
            try:
                meta = json.loads(meta_path.read_text())
            except (OSError, ValueError):
                meta = {}
            if started_late:
                late_agents.append(meta.get("description") or meta.get("name") or agent_path.stem)
                continue
            agents.append((agent_path.stem, meta, agent_msgs))
    if late_agents:
        notes.append(f"{len(late_agents)} agent{'s' if len(late_agents) > 1 else ''} ran after the done mark "
                     f"at {iso(end)} and {'are' if len(late_agents) > 1 else 'is'} not counted: "
                     + ", ".join(late_agents)
                     + f"; if they belong to this run, run `mark {args.slug} done` again and rerun report")
    controller_msgs.sort(key=lambda m: m["ts"])
    controller_events.sort(key=lambda e: e[0])
    # Task marks join their agent by description: exact after folding case and whitespace, else by the
    # 'pN PRx Tn/m' prefix, so a backfilled or slightly misspelled --agent still finds its agent.
    candidates = [(meta.get("description") or meta.get("name") or agent_id, msgs[0]["ts"])
                  for agent_id, meta, msgs in agents]
    resolved = collections.defaultdict(list)
    for agent, agent_marks in task_marks.items():
        step = match_description(agent, candidates, min(ts for ts, _ in agent_marks))
        resolved[step or agent].extend(agent_marks)
    task_marks = {step: sorted(agent_marks) for step, agent_marks in resolved.items()}

    phase_tokens = collections.defaultdict(empty_tokens)
    phase_msgs = collections.Counter()

    # Inline steps take the controller messages inside their window.
    claimed = set()
    for label, step_start, step_end in step_windows:
        inside = [m for m in controller_msgs if step_start <= m["ts"] <= step_end]
        claimed.update(id(m) for m in inside)
        tokens, models = summarize(inside)
        phase, pr = phase_at(phase_marks, step_start, merged)
        rows.append(row(base, phase=phase, pr=pr, kind="inline", step=label, agent_type="controller",
                        model=fmt_model(models), depth=0, started_at=iso(step_start),
                        ended_at=iso(step_end), wall_s=round((step_end - step_start).total_seconds()),
                        active_s="", human_wait_s="", idle_s="", messages=len(inside), tokens=tokens))

    controller_by_phase = collections.defaultdict(list)
    for message in controller_msgs:
        if id(message) not in claimed:
            controller_by_phase[phase_at(phase_marks, message["ts"], merged)].append(message)
    for message in controller_msgs:
        phase = phase_at(phase_marks, message["ts"], merged)
        add_tokens(phase_tokens[phase], message["tokens"])
        phase_msgs[phase] += 1

    human, idle = gaps(controller_events, phase_marks, pauses, merged)
    for key, messages in controller_by_phase.items():
        tokens, models = summarize(messages)
        phase, pr = key
        rows.append(row(base, phase=phase, pr=pr, kind="controller", step="controller", agent_type="controller",
                        model=fmt_model(models), depth=0, started_at=iso(messages[0]["ts"]),
                        ended_at=iso(messages[-1]["ts"]), wall_s="", active_s="",
                        human_wait_s=round(human[key]), idle_s=round(idle[key]),
                        messages=len(messages), tokens=tokens))

    run_keys = args.run_key or []
    skipped_agents = []
    prefix_first = {}
    for agent_id, meta, messages in agents:
        step = meta.get("description") or meta.get("name") or agent_id
        if run_keys and not agent_matches(step, run_keys) and not task_marks.get(step):
            skipped_agents.append(step)
            continue
        tokens, models = summarize(messages)
        first, last = messages[0]["ts"], messages[-1]["ts"]
        key, basis = agent_phase(step, phase_marks, first, merged)
        phase = key[0]
        if basis == "prefix":
            prefix_first[key] = min(prefix_first.get(key, first), first)
        add_tokens(phase_tokens[key], tokens)
        phase_msgs[key] += len(messages)
        agent_base = {**base, "pr": key[1]}
        rows.append(row(agent_base, phase=phase, phase_basis=basis, kind="agent", step=step,
                        agent_type=meta.get("name") or meta.get("agentType") or "",
                        model=fmt_model(models), depth=meta.get("spawnDepth", 1),
                        started_at=iso(first), ended_at=iso(last), wall_s="",
                        active_s=active_seconds(first, last, pauses), human_wait_s="", idle_s="",
                        messages=len(messages), tokens=tokens))
        if task_marks.get(step):
            rows.extend(task_rows(agent_base, phase, step, task_marks.pop(step), messages, phase_basis=basis,
                                  pauses=pauses))
        if is_review_pass(step):
            reviews.append(review_skeleton(base["run_id"], phase, step, agent_id, first, last, tokens, pr=key[1]))
    for agent in task_marks:
        notes.append(f"task marks for agent {agent!r} match no dispatch description")
    if run_keys:
        notes.append(f"run keys {run_keys}: controller rows are the whole session and cannot be split by key")
        if skipped_agents:
            notes.append(f"{len(skipped_agents)} agents named no run key and were left out: "
                         + "; ".join(sorted(skipped_agents)))

    walls = phase_walls(phase_marks, end, merged)
    seen_phases = []
    for _, key in phase_marks:
        if key not in seen_phases:
            seen_phases.append(key)
    # A phase only dispatch prefixes name (no mark) still gets a row: tokens, no wall.
    prefix_only = sorted((k for k in prefix_first if k not in seen_phases), key=lambda k: (int(k[0]), k[1]))
    seen_phases.extend(prefix_only)
    for key in seen_phases:
        phase, pr = key
        starts = [ts for ts, k in phase_marks if k == key]
        marked = bool(starts)
        rows.append(row(base, phase=phase, pr=pr, phase_basis="mark" if marked else "prefix", kind="phase",
                        step=f"phase {phase}" + (f" PR{pr}" if pr else ""), agent_type="", model="", depth="",
                        started_at=iso(starts[0] if marked else prefix_first[key]), ended_at="",
                        wall_s=round(walls[key]) if marked else "", active_s="",
                        human_wait_s=round(human[key]), idle_s=round(idle[key]),
                        messages=phase_msgs[key], tokens=phase_tokens[key]))
    if prefix_only:
        named = [f"{p} PR{r}" if r else p for p, r in prefix_only]
        notes.append(f"phases named only by dispatch prefixes, never marked (no wall time): {named}")
        if pr_marked and any(r for _, r in prefix_only):
            notes.append("a multi-PR run marks each PR's phases with `mark <slug> phase <N> --pr <K>`; "
                         "the unmarked ones above have tokens but no wall time")
    unphased = [p for p in phase_tokens if p not in seen_phases]
    if unphased:
        notes.append(f"tokens outside any phase mark: {unphased}")
    inline_fixes = [target for ts, target in controller_edits
                    if phase_at(phase_marks, ts, merged)[0] == "10" and not is_bookkeeping(target, args.artifacts)]
    if inline_fixes:
        files = sorted({pathlib.Path(target).name for target in inline_fixes})
        shown = ", ".join(files[:5]) + (", ..." if len(files) > 5 else "")
        notes.append(f"controller edited {len(files)} files inline in Phase 10 ({len(inline_fixes)} edits: {shown}); "
                     "Phase 10 fixes go to a pr-shepherd (reference/phase-10-shepherd.md)")
    grand = empty_tokens()
    for tokens in phase_tokens.values():
        add_tokens(grand, tokens)
    rows.append(row(base, phase="all", kind="total", step="run", agent_type="", model="", depth="",
                    started_at=iso(start), ended_at=iso(end), wall_s=round((end - start).total_seconds()),
                    active_s="", human_wait_s=round(sum(human.values())), idle_s=round(sum(idle.values())),
                    messages=sum(phase_msgs.values()), tokens=grand))

    reviews.sort(key=lambda r: r["started_at"])
    (run_dir(args.slug) / "review-runs.skeleton.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in reviews))
    if args.artifacts and not (pathlib.Path(args.artifacts) / "review-runs.jsonl").exists():
        notes.append(f"{args.artifacts}/review-runs.jsonl missing: fill /tmp/{args.slug}/"
                     f"review-runs.skeleton.jsonl ({len(reviews)} passes) from the ledger and save it there")

    order = {"phase": 0, "controller": 1, "inline": 2, "agent": 3, "task": 4, "total": 9}
    phase_key = {k: i for i, k in enumerate(seen_phases)}
    rows.sort(key=lambda r: (r["kind"] == "total", phase_key.get((r["phase"], r["pr"]), 99), order[r["kind"]],
                             r["started_at"]))

    out = {
        "schema_version": 1,
        "run_id": base["run_id"],
        "sessions": [str(s) for s in sessions],
        "window": [iso(start), iso(end)],
        "agents": len(agents),
        "notes": notes,
        "rows": rows,
    }
    (run_dir(args.slug) / "step-metrics.json").write_text(json.dumps(out, indent=2) + "\n")

    if not args.no_csv:
        csv_path = pathlib.Path(args.csv) if args.csv else SKILL_DIR / "step-metrics.csv"
        with csv_path.with_name(f".{csv_path.name}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            kept = []
            if csv_path.exists():
                with csv_path.open(newline="") as fh:
                    kept = [r for r in csv.DictReader(fh) if r.get("run_id") != base["run_id"]]
            output = io.StringIO(newline="")
            writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(kept)
            writer.writerows(rows)
            atomic_write_text(csv_path, output.getvalue())

    print(f"{'phase':<6}{'kind':<11}{'wall':>7}{'active':>7}{'wait':>6}{'idle':>6}{'tokens':>11}{'out':>9}"
          f"{'think':>7}{'lat':>7}  step")
    for r in rows:
        tag = " ".join(x for x in (r["model"], r["effort"]) if x)
        print(f"{r['phase']:<6}{r['kind']:<11}{fmt_s(r['wall_s']):>7}{fmt_s(r['active_s']):>7}"
              f"{fmt_s(r['human_wait_s']):>6}{fmt_s(r['idle_s']):>6}{fmt_k(r['total_tokens']):>11}"
              f"{fmt_k(r['output']):>9}{fmt_k(r['thinking_tokens']):>7}{fmt_s(r['latency_s']):>7}"
              f"  {r['step'][:48]} {('[' + tag + ']') if tag else ''}")
    for note in notes:
        print(f"note: {note}")
    return 0


def atomic_write_text(path, content):
    stream = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False)
    temporary = pathlib.Path(stream.name)
    try:
        with stream:
            stream.write(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def cmd_finalize(args):
    directory = pathlib.Path(args.artifacts).expanduser().resolve()
    scratch = run_dir(args.slug)
    receipt = directory / "finalization.json"
    expected = sorted(set(args.pr))
    if len(expected) != len(args.pr):
        sys.exit("finalize: specify each expected PR once")
    identity = {"schema_version": 1, "run_id": args.run_id, "prs": expected,
                "mode": args.mode, "lane": args.lane}
    try:
        # The durable lock also protects retries after the original worktree is gone.
        with (directory / ".finalization.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return finalize_locked(args, directory, scratch, receipt, identity)
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"finalize: {error}")


def finalize_locked(args, directory, scratch, receipt, identity):
    expected = identity["prs"]
    summaries = collections.defaultdict(list)
    for path in directory.glob("run-summary*.json"):
        summary = json.loads(path.read_text())
        if summary.get("run_id") == args.run_id:
            summaries[summary.get("pr")].append((path, summary))
    with (SKILL_DIR / "metrics.csv").open(newline="") as stream:
        counts = collections.Counter(row["pr"] for row in csv.DictReader(stream))
    for pr in expected:
        if len(summaries[pr]) != 1 or summaries[pr][0][1].get("status") not in {"ready", "merged"}:
            sys.exit(f"finalize: {pr} needs exactly one ready or merged summary for this run")
        if counts[pr] != 1:
            sys.exit(f"finalize: {pr} needs exactly one metrics.csv row")
    for name in ("review-runs.jsonl", "review-ledger.jsonl"):
        if not (directory / name).is_file():
            sys.exit(f"finalize: missing {directory / name}")

    record = json.loads(receipt.read_text()) if receipt.exists() else None
    if record is not None and (any(record.get(key) != value for key, value in identity.items())
                               or record.get("status") not in {"pending", "complete"}):
        sys.exit(f"finalize: {receipt} belongs to a different run or has an invalid status")
    report_path = directory / "step-metrics.json"
    if record is not None and record["status"] == "complete" and report_path.is_file():
        report = json.loads(report_path.read_text())
        totals = finalization_totals(report, args.run_id, record["cutoff"])
        if totals is not None and all(summaries[pr][0][1].get("step_metrics_totals") == totals
                                      for pr in expected) and (directory / "marks.tsv").is_file():
            print(f"Phase 11 complete: {receipt}")
            return 0

    cutoff = record["cutoff"] if record is not None else now_iso()
    record = dict(identity, cutoff=cutoff, status="pending")
    atomic_write_text(receipt, json.dumps(record, indent=2) + "\n")
    args.cutoff = parse_ts(cutoff)
    args.csv = None
    args.no_csv = False
    args.run_key = []
    status = cmd_report(args)
    if status != 0:
        return status
    report_text = (scratch / "step-metrics.json").read_text()
    totals = finalization_totals(json.loads(report_text), args.run_id, cutoff)
    if totals is None:
        sys.exit("finalize: report did not produce totals for this run and cutoff")
    atomic_write_text(report_path, report_text)
    for pr in expected:
        path, summary = summaries[pr][0]
        summary["step_metrics_totals"] = totals
        atomic_write_text(path, json.dumps(summary, indent=2) + "\n")

    marks_path = scratch / "marks.tsv"
    marks_text = marks_path.read_text()
    mark = f"{cutoff}\tdone\t"
    if not any(line.rstrip("\t") == mark.rstrip("\t") for line in marks_text.splitlines()):
        with marks_path.open("a") as stream:
            stream.write(mark + "\n")
        marks_text = marks_path.read_text()
    atomic_write_text(directory / "marks.tsv", marks_text)
    if (scratch / "timeline.txt").is_file():
        atomic_write_text(directory / "timeline.txt", (scratch / "timeline.txt").read_text())
    atomic_write_text(receipt, json.dumps(dict(record, status="complete"), indent=2) + "\n")
    print(f"Phase 11 complete: {receipt}")
    return 0


def finalization_totals(report, run_id, cutoff):
    if (report.get("run_id") != run_id or not report.get("sessions")
            or report["window"][-1] != iso(parse_ts(cutoff))):
        return None
    totals = [row for row in report["rows"] if row["kind"] == "total"]
    if len(totals) != 1 or not totals[0].get("messages"):
        return None
    return {key: totals[0][key] for key in ("wall_s", "human_wait_s", "idle_s", "output", "total_tokens")} | {
        "agents": report["agents"]}


def fmt_s(value):
    if value in ("", None):
        return ""
    value = int(value)
    return f"{value // 3600}h{value % 3600 // 60:02d}" if value >= 3600 else f"{value // 60}m{value % 60:02d}"


def fmt_k(value):
    return f"{value / 1_000_000:.2f}M" if value >= 1_000_000 else f"{value / 1000:.1f}k"


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    mark = sub.add_parser("mark")
    mark.add_argument("slug")
    mark.add_argument("kind", choices=["phase", "start", "end", "done", "task", "merged"])
    mark.add_argument("label", nargs="?")
    mark.add_argument("--agent")
    mark.add_argument("--at")
    mark.add_argument("--pr", help="PR index for a phase mark in a multi-PR run (phases 6-11 per PR), "
                                   "or for a merged mark")
    report = sub.add_parser("report")
    report.add_argument("slug")
    report.add_argument("--run-id")
    report.add_argument("--mode")
    report.add_argument("--lane")
    report.add_argument("--csv")
    report.add_argument("--no-csv", action="store_true")
    report.add_argument("--artifacts")
    report.add_argument("--run-key", action="append", default=[],
                        help="keep only agents whose description names one of these (repeatable)")
    finalize = sub.add_parser("finalize", help="verify Phase 11 artifacts and record completion")
    finalize.add_argument("slug")
    for name in ("run-id", "mode", "lane", "artifacts"):
        finalize.add_argument(f"--{name}", required=True)
    finalize.add_argument("--pr", action="append", required=True, help="expected org/repo#number (repeatable)")
    finalize.set_defaults(func=cmd_finalize)
    ledger_append = sub.add_parser("ledger-append")
    ledger_append.add_argument("ledger")
    ledger_append.add_argument("records", nargs="*", help="one JSON object per argument")
    ledger_append.add_argument("--from", dest="source", help="a JSONL file of records to append")
    ledger_check = sub.add_parser("ledger-check")
    ledger_check.add_argument("ledger")
    metrics_rollup.add_subcommands(sub)
    args = parser.parse_args()
    if args.cmd == "ledger-append":
        return cmd_ledger_append(args)
    if args.cmd == "ledger-check":
        return cmd_ledger_check(args)
    if args.cmd == "mark":
        return cmd_mark(args)
    if args.cmd == "report":
        return cmd_report(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
