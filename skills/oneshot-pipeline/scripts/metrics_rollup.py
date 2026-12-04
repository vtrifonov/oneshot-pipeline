"""Cross-run rollup of oneshot-pipeline metrics, and a text viewer over it.

Used by run-metrics.py as the `rollup` and `show` subcommands.

rollup
  Finds every run: <home>/runs/<folder>/ plus every directory matched by the
  globs in <home>/rollup-sources.local.json ("run_dirs"). A run directory holds
  any of run-summary.json, review-runs.jsonl, review-ledger.jsonl,
  step-metrics.json, either directly or under reviews/. External runs are
  copied into <home>/runs/<run_id>/ (a copy only when the source is newer).
  Then writes three flat tables under <home>/runs/_rollup/:
    runs.json     one row per run, joined from metrics.csv, run-summary,
                  step totals, ledger counts, quality notes and papercuts
    steps.json    step-metrics rows (json per run, else step-metrics.csv)
    reviews.json  one row per review pass with lens, phase, tokens, B/M/m
  Idempotent: a second run rewrites nothing when nothing changed.

show
  Text views over the three tables; see cmd_show.
"""
import collections
import csv
import datetime as dt
import glob
import json
import os
import pathlib
import re
import shutil
import statistics

ARTIFACTS = ("run-summary.json", "review-runs.jsonl", "review-ledger.jsonl", "step-metrics.json")
SUMMARY_PART_RE = re.compile(r"^run-summary[-.][^/]+\.json$")
GENERIC_DIRS = {"reviews", "run", "superpowers", "docs", "runs", "artifacts"}
ROLLUP_DIR = "_rollup"
MAX_TABLE_BYTES = 8 * 1024 * 1024
DATE_RE = re.compile(r"(20\d\d-\d\d-\d\d)")
JIRA_RE = re.compile(r"\b([A-Za-z]{2,}-\d{3,})\b")
DIGITS_RE = re.compile(r"\d{2,}")
CSV_NUMERIC = ("waves", "bot_threads", "threads_fixed", "threads_closed_no_change", "commits", "loc",
               "parked", "defects_90d")
CSV_HOURS = ("h_approved_to_pr", "h_pr_to_ready")
STEP_INT = ("wall_s", "active_s", "human_wait_s", "idle_s", "messages", "input", "cache_write",
            "cache_read", "output", "total_tokens", "depth", "thinking_tokens", "thinking_s", "latency_s")
FAILURE_CLASSES = {
    "stopped_agents": re.compile(r"\bstopped\b", re.I),
    "duplicate_writers": re.compile(r"duplicate (writer|author|agent|spec|plan|implementer)|second writer", re.I),
    "stalls": re.compile(r"\bstall", re.I),
    "hook_denials": re.compile(r"hook (denied|denial|blocked)|denied by (the )?\w*-?guard|guard denied", re.I),
    "backfilled_metrics": re.compile(r"backfill", re.I),
}
LENS_STAGES = {"1": "design", "3": "spec", "4": "plan", "5": "plan", "6": "task", "7": "code", "8": "pre-pr",
               "9": "bot", "10": "bot", "11": "bot"}
LENS_SCOPES = (
    ("security", re.compile(r"secur|trust|auth|exposure|privacy|\bpii\b")),
    ("requirements-architecture", re.compile(r"requirement|architect|\barch\b|intent|scope|consisten")),
    ("data-persistence", re.compile(r"\bdata\b|persist|firestore|migrat|\bsql\b|\bdb\b|schema|backfill")),
    ("concurrency", re.compile(r"concurren|idempot|\brace\b|\bstate\b|retry")),
    ("api-compat", re.compile(r"compat|contract|\bapi\b|runtime")),
    ("devops-rollout", re.compile(r"devops|rollout|deploy|infra|\bops\b|recovery")),
    ("frontend-ux", re.compile(r"front|\bux\b|\bui\b|accessib|a11y")),
    ("implementation-testing", re.compile(r"implement|coverage|test|verif|execution|correct")),
)
RECHECK_RE = re.compile(r"re-?check|re-?review")
LENS_NOISE_RE = re.compile(r"\([^)]*\)|\bpr\s*\d+\w*|\b(spec|plan|code|task|review|pass|lens)\b")
# Dispositions a later record may still change: an open question, or a parked Phase 10 thread.
OPEN_DISPOSITIONS = ("unresolved", "parked")
# What `ledger-append` accepts (review-policy.md § Record value); how a finding was decided goes in `rationale`.
LEDGER_DISPOSITIONS = ("accepted", "rejected", "duplicate", "unresolved", "fixed", "closed_no_change", "parked")
LEDGER_STATUSES = ("open", "closed")
RETRO_PHASE_FACTOR = 2.0
RETRO_PHASE_FLOOR = {"wall_s": 120, "output": 5000}  # a 20s phase at 2x its 6s median is noise
RETRO_LENS_PASSES = 5
RETRO_TASK_ACTIVE_S = 600
RETRO_HUMAN_WAIT_SHARE = 0.25
SHOW_DEFAULT_RUNS = 15


# ----------------------------------------------------------------- helpers

def sources_path(home):
    override = os.environ.get("ONESHOT_ROLLUP_SOURCES")
    return pathlib.Path(override) if override else home / "rollup-sources.local.json"


def read_sources(home):
    path = sources_path(home)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("run_dirs"), list):
        raise SystemExit(f"{path}: expected {{\"run_dirs\": [glob, ...]}}")
    return [str(g) for g in data["run_dirs"]]


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def read_jsonl(path):
    out = []
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def to_int(value):
    if value in ("", None, "-", "NA", "n/a"):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def to_float(value):
    if value in ("", None, "-", "NA", "n/a"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_bmm(value):
    """'0/4/6' -> (0, 4, 6); None or malformed -> None."""
    if not isinstance(value, str):
        return None
    parts = value.strip().split("/")
    if len(parts) != 3:
        return None
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        return None


def date_of(*texts):
    for text in texts:
        if not text:
            continue
        match = DATE_RE.search(str(text))
        if match:
            return match.group(1)
    return None


def jira_of(*texts):
    for text in texts:
        if not text:
            continue
        match = JIRA_RE.search(str(text))
        if match:
            return match.group(1).upper()
    return None


def digit_groups(value):
    return set(DIGITS_RE.findall(str(value))) if value not in (None, "") else set()


def lens_slug(text):
    slug = re.sub(r"[^a-z0-9]+", "-", LENS_NOISE_RE.sub(" ", text)).strip("-")
    return slug or "unknown"


def canonical_lens(raw, phase=None, pass_kind=None):
    """One spelling per review scope: '<stage>:<scope>', e.g. 'code:correctness-testing'.

    The ledger's lens names are free text ('correctness/testing', 'code review: pr2
    correctness/testing', 'p7 PR1 correctness-testing review'), so the dry-streak and
    yield views split one scope across many rows. Rechecks get their own scope, so a
    recheck that confirms a fix does not count against the lens that found it.
    """
    text = (raw or "").strip().lower()
    digits = re.match(r"\D*(\d{1,2})", str(phase or ""))
    stage = LENS_STAGES.get(digits.group(1) if digits else "", "other")
    if pass_kind == "recheck" or RECHECK_RE.search(text):
        return f"{stage}:recheck"
    if stage == "task":
        return "task:review"
    if stage == "pre-pr":
        for name in ("aie", "codex"):
            if name in text:
                return f"pre-pr:{name}"
        return f"pre-pr:{lens_slug(text.replace('pre-pr', ''))}"
    if stage == "bot":
        return "bot:ai-review" if re.search(r"\bbot\b|ai-?(pr-?)?review", text) else f"bot:{lens_slug(text)}"
    if stage == "code":
        security = re.search(r"secur|architect|\barch\b", text)
        correctness = re.search(r"correct|test", text)
        if "combined" in text or (security and correctness):
            return "code:combined"
        if security:
            return "code:security-architecture"
        if correctness:
            return "code:correctness-testing"
        return f"code:{lens_slug(text)}"
    hits = [(m.start(), name) for name, pattern in LENS_SCOPES for m in [pattern.search(text)] if m]
    return f"{stage}:{min(hits)[1] if hits else lens_slug(text)}"


def write_if_changed(path, payload):
    """Write JSON only when the serialized content differs, so reruns leave mtimes alone."""
    text = json.dumps(payload, indent=1, sort_keys=True) + "\n"
    if len(text.encode()) > MAX_TABLE_BYTES:
        raise SystemExit(f"{path.name} would exceed {MAX_TABLE_BYTES} bytes")
    if path.exists() and path.read_text() == text:
        return False
    path.write_text(text)
    return True


# ------------------------------------------------------------- discovery

def artifact_files(run_dir):
    """Map artifact name -> path, looking in the dir and its reviews/ and run/ children.

    A multi-PR run writes one summary per PR (run-summary-pr3977.json, run-summary.pr1.json,
    run-summary-<repo>-<pr>.json); each is kept under its own name.
    """
    found = {}
    homes = (run_dir, run_dir / "reviews", run_dir / "run")
    for name in ARTIFACTS:
        for candidate in (home / name for home in homes):
            if candidate.is_file():
                found[name] = candidate
                break
    for home in homes:
        for candidate in sorted(home.glob("run-summary?*.json")) if home.is_dir() else []:
            if SUMMARY_PART_RE.match(candidate.name) and candidate.name not in found:
                found[candidate.name] = candidate
    return found


def summary_parts(files):
    """The run's summaries, run-summary.json first, then the per-PR ones in PR order."""
    parts = []
    for name in sorted(files):
        if name == "run-summary.json" or SUMMARY_PART_RE.match(name):
            data = read_json(files[name])
            if isinstance(data, dict):
                parts.append((name != "run-summary.json", pr_index_key(data.get("pr_index")), name, data))
    return [data for *_, data in sorted(parts, key=lambda p: p[:3])]


def merged_summary(files):
    """(summary, prs): run-level fields from the first summary; every PR and quality note."""
    parts = summary_parts(files)
    if not parts:
        return {}, []
    merged = dict(parts[0])
    prs, notes = [], []
    for part in parts:
        if part.get("pr") not in (None, "") and part["pr"] not in prs:
            prs.append(part["pr"])
        for note in part.get("metrics_quality_notes") or []:
            if note not in notes:
                notes.append(note)
    wave_metrics = {}
    for part in parts:
        if isinstance(part.get("wave_metrics"), dict) and part.get("repository") and part.get("pr"):
            key = (part["repository"], str(part["pr"]))
            wave_metrics[key] = {"repository": key[0], "pr": key[1], "metrics": part["wave_metrics"]}
    if wave_metrics:
        merged["wave_metrics_by_pr"] = list(wave_metrics.values())

    merged["metrics_quality_notes"] = notes
    return merged, prs


def external_run_dirs(home):
    matched = []
    for pattern in read_sources(home):
        for match in sorted(glob.glob(os.path.expanduser(pattern))):
            path = pathlib.Path(match).resolve()
            if path.is_dir() and artifact_files(path) and path not in matched:
                matched.append(path)
    # A dir nested under another matched dir is that run's reviews/ or run/ child, already read.
    return [p for p in matched if not any(other != p and other in p.parents for other in matched)]


def fallback_run_id(run_dir):
    """Folder name, skipping generic layout folders such as reviews/ or superpowers/."""
    for part in reversed(run_dir.parts):
        if part.lower() not in GENERIC_DIRS:
            return part
    return run_dir.name


def run_id_for(run_dir, files):
    summary, _ = merged_summary(files)
    if summary.get("run_id"):
        return str(summary["run_id"])
    return fallback_run_id(run_dir)


def sync_external(home, notes):
    """Copy newer external artifacts into runs/<run_id>/. Returns the copied count."""
    runs_root = home / "runs"
    copied = 0
    for src_dir in external_run_dirs(home):
        files = artifact_files(src_dir)
        run_id = run_id_for(src_dir, files)
        if run_id == ROLLUP_DIR or "/" in run_id:
            notes.append(f"skipped {src_dir}: unusable run id {run_id!r}")
            continue
        dest_dir = runs_root / run_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        for name, src in files.items():
            dest = dest_dir / name
            if dest.exists() and dest.stat().st_mtime >= src.stat().st_mtime:
                continue
            shutil.copy2(src, dest)
            copied += 1
        marker = dest_dir / ".source"
        if not marker.exists() or marker.read_text().strip() != str(src_dir):
            marker.write_text(str(src_dir) + "\n")
    return copied


def local_run_dirs(home):
    runs_root = home / "runs"
    if not runs_root.is_dir():
        return []
    return [p for p in sorted(runs_root.iterdir()) if p.is_dir() and p.name != ROLLUP_DIR]


# --------------------------------------------------------------- loading

def load_metrics_csv(home):
    path = home / "metrics.csv"
    if not path.exists():
        return []
    with path.open(newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def load_step_csv(home):
    path = home / "step-metrics.csv"
    if not path.exists():
        return {}
    by_run = collections.defaultdict(list)
    with path.open(newline="") as fh:
        for raw in csv.DictReader(fh):
            by_run[raw["run_id"]].append(coerce_step(raw))
    return by_run


def coerce_step(raw):
    row = dict(raw)
    for key in STEP_INT:
        if key in row:
            row[key] = to_int(row[key])
    return row


def load_papercuts(path):
    """Parse ~/code/papercuts.md new-format lines into (date, class, minutes, project)."""
    out = []
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        parts = [p.strip() for p in line.split(" · ")]
        if len(parts) < 7 or not DATE_RE.fullmatch(parts[0]):
            continue
        minutes = to_int(parts[2].rstrip("m"))
        out.append({"date": parts[0], "class": parts[1], "minutes": minutes, "project": parts[6]})
    return out


def failure_counts(notes):
    counts = {name: 0 for name in FAILURE_CLASSES}
    for note in notes:
        for name, pattern in FAILURE_CLASSES.items():
            if pattern.search(str(note)):
                counts[name] += 1
    return counts


def ledger_latest(records, conflicts=None, keep_superseded=False):
    """Latest state per finding id, MERGED across its records.

    A ledger appends partial updates (`{"id": "P5-1", "status": "closed"}`), so the
    last record alone has no severity or disposition. Each later record overrides
    only the fields it carries, except the disposition: once a record sets a final
    one (anything but `unresolved` or `parked`), a later record never changes it or
    its `duplicate_of`. A closure record that carries a stale disposition (one that
    flipped a duplicate back to accepted in a past run) is ignored for those two fields,
    and its id is appended to `conflicts` when a list is passed.

    A finding that another one names in `supersedes` was decided wrongly and corrected
    under the new id, so it leaves the result unless `keep_superseded` is set.
    """
    latest = _merge_ledger(records, conflicts)
    if keep_superseded:
        return latest
    superseded = {rec.get("supersedes") for fid, rec in latest.items() if rec.get("supersedes") not in (None, fid)}
    return {fid: rec for fid, rec in latest.items() if fid not in superseded}


def final_disposition(state):
    held = (state or {}).get("disposition")
    return held if held and held not in OPEN_DISPOSITIONS else None


def ledger_append_problems(existing, new_records):
    """Why the new records may not be appended to a ledger holding `existing`; [] when all may.

    Checked in order, so a record sees the new records before it. Each problem starts
    with the finding id it is about.
    """
    problems = []
    records = [r for r in existing if isinstance(r, dict)]
    for rec in new_records:
        fid = rec["id"]
        state = ledger_latest(records, keep_superseded=True).get(fid)
        disposition = rec.get("disposition")
        if disposition is not None and disposition not in LEDGER_DISPOSITIONS:
            problems.append(f"{fid}: `disposition` is `{disposition}`; use one of {', '.join(LEDGER_DISPOSITIONS)} "
                            "and say how it was decided in `rationale`")
        if "status" in rec and rec["status"] not in LEDGER_STATUSES:
            problems.append(f"{fid}: `status` is `{rec['status']}`; use one of {', '.join(LEDGER_STATUSES)}")
        if str(rec.get("severity") or "").strip().lower() == "question":
            problems.append(f"{fid}: `question` is not a severity; give the open question the BLOCKER, MAJOR or "
                            "MINOR its scenario earns, with `disposition: unresolved` until the owner rules")
        held = final_disposition(state)
        if held and (disposition not in (None, held)
                     or ("duplicate_of" in rec and rec["duplicate_of"] != state.get("duplicate_of"))):
            problems.append(
                f"{fid} already has the final disposition `{held}`, which no later record changes. If it was "
                f"wrong, append a new finding id with \"supersedes\": \"{fid}\" and the corrected disposition. "
                f"A record on {fid} carries only status, resolution_ref, verification_ref, caught_later_by, "
                "rediscovered_by or a corrected severity")
        merged_disposition = disposition if disposition is not None else (state or {}).get("disposition")
        target = rec["duplicate_of"] if "duplicate_of" in rec else (state or {}).get("duplicate_of")
        if merged_disposition == "duplicate" and not target:
            problems.append(f"{fid}: a duplicate needs `duplicate_of`, the canonical finding id")
        if target == fid:
            problems.append(f"{fid}: `duplicate_of` names the finding itself")
        if "supersedes" in rec:
            old = rec["supersedes"]
            known = {r.get("id") for r in records}
            if old == fid:
                problems.append(f"{fid}: `supersedes` names the finding itself")
            elif old not in known:
                problems.append(f"{fid}: `supersedes` names {old}, which is not in the ledger")
            if merged_disposition is None:
                problems.append(f"{fid}: a correction carries its own `disposition`")
        records.append(rec)
    return problems


def _merge_ledger(records, conflicts):
    latest = {}
    for rec in records:
        if not isinstance(rec, dict) or not rec.get("id"):
            continue
        current = latest.setdefault(rec["id"], {})
        held = final_disposition(current)
        if held:
            changed = rec.get("disposition") not in (None, held) or (
                "duplicate_of" in rec and rec["duplicate_of"] != current.get("duplicate_of"))
            if changed and conflicts is not None and rec["id"] not in conflicts:
                conflicts.append(rec["id"])
            rec = {k: v for k, v in rec.items() if k not in ("disposition", "duplicate_of")}
        current.update(rec)
    return latest


def ledger_escapes(records):
    """Accepted spec/plan BLOCKER/MAJOR by what would have caught them later, or None.

    escape: `caught_later_by` none and no later lens or phase found it again (`rediscovered_by`
    empty) -- nothing before merge would have caught it. rediscovered: `none`, but a later
    reviewer found it again, so it was not a true escape. caught: a later gate (tsc, lint,
    test, bot) would have found it.
    """
    counts = {"escape": 0, "rediscovered": 0, "caught": 0}
    assessed = False
    for rec in ledger_latest(records).values():
        if not str(rec.get("disposition") or "").startswith("accepted"):
            continue
        if str(rec.get("severity") or "").upper() not in ("BLOCKER", "MAJOR"):
            continue
        later = str(rec.get("caught_later_by") or "").lower()
        if not later or later == "unknown":
            continue
        assessed = True
        if later != "none":
            counts["caught"] += 1
        elif rec.get("rediscovered_by"):
            counts["rediscovered"] += 1
        else:
            counts["escape"] += 1
    return counts if assessed else None


def pr_index_key(value):
    """Sort key for a PR index: 1 < 2 < 2a < 2b < 3; unknown sorts first."""
    match = re.match(r"^\s*(\d+)\s*([a-z]?)\s*$", str(value or "").lower())
    return (int(match.group(1)), match.group(2)) if match else (0, "")


def ledger_accepted(records):
    """Canonical accepted findings by severity: latest merged record per id wins.

    Every `accepted-*` variant counts (`accepted-cheap`, `accepted-spec-amend`,
    `accepted-departure`, ...): the suffix records how a finding was accepted, not whether.
    """
    latest = ledger_latest(records)
    counts = {"BLOCKER": 0, "MAJOR": 0, "MINOR": 0}
    for rec in latest.values():
        if str(rec.get("disposition") or "").startswith("accepted"):
            sev = str(rec.get("severity") or "").upper()
            if sev in counts:
                counts[sev] += 1
    return counts


def backfill_accepted(reviews, ledger):
    """Fill `unique_accepted_bmm` on a review pass that lacks it, from the ledger.

    Only a pass that lists `finding_ids` is backfilled: its accepted count is the
    accepted-* findings among those ids (latest record per id). A pass without ids
    stays unknown rather than becoming a zero. Backfilled passes carry
    `accepted_source: "ledger"` so the lens view can say how many it filled.
    """
    if not ledger or not reviews:
        return
    latest = ledger_latest(ledger)
    for rec in reviews:
        if not isinstance(rec, dict) or rec.get("unique_accepted_bmm") not in (None, "", "null"):
            continue
        ids = rec.get("finding_ids") or []
        if not ids:
            continue
        counts = {"BLOCKER": 0, "MAJOR": 0, "MINOR": 0}
        known = 0
        for fid in ids:
            led = latest.get(fid)
            if not led:
                continue
            known += 1
            if str(led.get("disposition") or "").startswith("accepted"):
                sev = str(led.get("severity") or "").upper()
                if sev in counts:
                    counts[sev] += 1
        if not known:
            continue
        rec["unique_accepted_bmm"] = f"{counts['BLOCKER']}/{counts['MAJOR']}/{counts['MINOR']}"
        rec["accepted_source"] = "ledger"


def step_totals(rows):
    total = next((r for r in rows if r.get("kind") == "total"), None)
    agents = sum(1 for r in rows if r.get("kind") == "agent")
    if not total:
        return None
    return {
        "wall_s": total.get("wall_s"), "human_wait_s": total.get("human_wait_s"),
        "idle_s": total.get("idle_s"), "output": total.get("output"),
        "cache_write": total.get("cache_write"), "total_tokens": total.get("total_tokens"),
        "thinking_tokens": total.get("thinking_tokens"), "latency_s": total.get("latency_s"),
        "effort": total.get("effort") or None, "agents": agents,
    }


# ----------------------------------------------------------------- build

def build_run(run_dir, files, step_csv):
    summary, prs = merged_summary(files)
    run_id = str(summary.get("run_id") or fallback_run_id(run_dir))
    steps = None
    if "step-metrics.json" in files:
        data = read_json(files["step-metrics.json"])
        if isinstance(data, dict) and isinstance(data.get("rows"), list):
            steps = {"rows": [coerce_step(r) for r in data["rows"]], "notes": data.get("notes") or [],
                     "source": "step-metrics.json"}
    if steps is None:
        for key in {run_id, run_dir.name}:
            if key in step_csv:
                steps = {"rows": step_csv[key], "notes": [], "source": "step-metrics.csv"}
                break
    reviews = read_jsonl(files["review-runs.jsonl"]) if "review-runs.jsonl" in files else []
    ledger = read_jsonl(files["review-ledger.jsonl"]) if "review-ledger.jsonl" in files else []
    backfill_accepted(reviews, ledger)
    conflicts = []
    ledger_latest(ledger, conflicts)
    rows = steps["rows"] if steps else []
    quality_notes = list(summary.get("metrics_quality_notes") or [])
    source_marker = run_dir / ".source"
    pass_dates = sorted(d for d in (date_of(r.get("started_at")) for r in reviews if isinstance(r, dict)) if d)
    file_dates = sorted(dt.datetime.fromtimestamp(p.stat().st_mtime).date().isoformat() for p in files.values())
    source = source_marker.read_text().strip() if source_marker.exists() else "runs/"
    row = {
        "run_id": run_id,
        "folder": run_dir.name,
        "source": source,
        "repository": summary.get("repository") or repository_from_source(source),
        "date": date_of(summary.get("approved_at"), run_id, run_dir.name,
                        rows[0].get("date") if rows else None,
                        pass_dates[0] if pass_dates else None, file_dates[0] if file_dates else None),
        "lane": summary.get("lane") or (rows[0].get("lane") if rows else None),
        "mode": summary.get("mode") or (rows[0].get("mode") if rows else None),
        "impl_mode": summary.get("impl_mode"),
        "status": summary.get("status"),
        "pr": summary.get("pr"),
        "prs": prs,
        "jira": jira_of(run_id, run_dir.name),
        "policy_version": summary.get("policy_version"),
        "has_summary": bool(summary),
        "has_steps": bool(rows),
        "steps_source": steps["source"] if steps else None,
        "review_passes": len(reviews),
        "ledger_accepted": ledger_accepted(ledger) if ledger else None,
        "ledger_escapes": ledger_escapes(ledger) if ledger else None,
        "ledger_conflicts": conflicts,
        "step_totals": step_totals(rows) if rows else (summary.get("step_metrics_totals") or None),
        "metrics_quality_notes": quality_notes,
        "failures": failure_counts(quality_notes + (steps["notes"] if steps else [])),
        "papercuts": {},
        "csv": None,
    }
    if "wave_metrics_by_pr" in summary:
        row["wave_metrics_by_pr"] = summary["wave_metrics_by_pr"]

    return row, rows, reviews


def repository_from_source(source):
    """'<...>/<repo>/docs/superpowers/reviews/<slug>' -> '<repo>' (checkout folder name)."""
    parts = pathlib.Path(source).parts
    for i, part in enumerate(parts):
        if part == "superpowers" and i >= 1:
            root = i - 2 if parts[i - 1] == "docs" and i >= 2 else i - 1
            if root >= 0 and parts[root].lower() not in GENERIC_DIRS:
                return parts[root]
    return None


def csv_run_row(csv_row):
    key = csv_row.get("jira") if csv_row.get("jira") not in (None, "", "-", "NA") else csv_row.get("pr")
    run_id = f"csv-{csv_row.get('date')}-{re.sub(r'[^A-Za-z0-9#+.-]+', '_', str(key))}"
    return {
        "run_id": run_id, "folder": None, "source": "metrics.csv", "repository": None,
        "date": csv_row.get("date"), "lane": csv_row.get("lane"), "mode": csv_row.get("mode"),
        "impl_mode": csv_row.get("impl_mode"), "status": None, "pr": csv_row.get("pr"),
        "jira": jira_of(csv_row.get("jira")), "policy_version": None, "has_summary": False,
        "has_steps": False, "steps_source": None, "review_passes": 0, "ledger_accepted": None,
        "ledger_escapes": None, "ledger_conflicts": [],
        "step_totals": None, "metrics_quality_notes": [], "failures": failure_counts([]),
        "papercuts": {}, "csv": normalise_csv(csv_row),
    }


def normalise_csv(csv_row):
    out = dict(csv_row)
    for key in CSV_NUMERIC:
        out[key] = to_int(csv_row.get(key))
    for key in CSV_HOURS:
        out[key] = to_float(csv_row.get(key))
    for key in ("spec_bmm", "plan_bmm", "review_bmm"):
        out[key + "_parsed"] = parse_bmm(csv_row.get(key))
    return out


def extra_pr_matches(run, csv_rows, used):
    """The metrics.csv rows of a multi-PR run's other PRs (matched by PR number only)."""
    run_prs = set().union(*(digit_groups(pr) for pr in run.get("prs") or []))
    if len(run.get("prs") or []) < 2:
        return []
    return [i for i, csv_row in enumerate(csv_rows)
            if i not in used and run_prs & digit_groups(csv_row.get("pr"))]


def match_csv(run, csv_rows, used):
    """Join a run to one metrics.csv row by PR number, else by Jira key."""
    run_prs = digit_groups(run.get("pr")).union(*(digit_groups(pr) for pr in run.get("prs") or []))
    for i, csv_row in enumerate(csv_rows):
        if i in used:
            continue
        if run_prs and run_prs & digit_groups(csv_row.get("pr")):
            return i
    jira = run.get("jira")
    if jira:
        for i, csv_row in enumerate(csv_rows):
            if i in used:
                continue
            if jira_of(csv_row.get("jira")) == jira:
                return i
    return None


def attach_papercuts(runs, papercuts):
    for run in runs:
        repo_tail = (run.get("repository") or "").split("/")[-1].lower()
        if not repo_tail or not run.get("date"):
            continue
        counts = collections.Counter()
        for cut in papercuts:
            if cut["date"] == run["date"] and cut["project"].lower() == repo_tail:
                counts[cut["class"]] += 1
        run["papercuts"] = dict(counts)


def review_row(rec, run):
    reported = parse_bmm(rec.get("reported_bmm"))
    accepted = parse_bmm(rec.get("unique_accepted_bmm"))
    raw = (rec.get("lens") or rec.get("reviewer_id") or "unknown").strip().lower()
    phase = str(rec.get("phase")) if rec.get("phase") is not None else None
    return {
        "run_id": run["run_id"], "date": run["date"], "lane": run["lane"], "mode": run["mode"],
        "phase": phase, "pr": str(rec["pr"]).lower() if rec.get("pr") not in (None, "") else None,
        "reviewer_id": rec.get("reviewer_id"),
        "lens": canonical_lens(raw, phase, rec.get("pass_kind")), "lens_raw": raw,
        "pass_kind": rec.get("pass_kind"),
        "started_at": rec.get("started_at"), "elapsed_seconds": to_int(rec.get("elapsed_seconds")),
        "tokens": to_int(rec.get("tokens")), "output_tokens": to_int(rec.get("output_tokens")),
        "effort": rec.get("effort") or None, "thinking_tokens": to_int(rec.get("thinking_tokens")),
        "reported": list(reported) if reported else None,
        "accepted": list(accepted) if accepted else None,
        "accepted_bm": (accepted[0] + accepted[1]) if accepted else None,
        "accepted_source": rec.get("accepted_source") or ("pass" if accepted else None),
        "duplicate_count": to_int(rec.get("duplicate_count")),
        "rejected_count": to_int(rec.get("rejected_count")),
        "finding_ids": rec.get("finding_ids") or [],
    }


def cmd_rollup(args):
    home = pathlib.Path(args.home).expanduser() if args.home else SKILL_HOME
    notes = []
    copied = sync_external(home, notes)
    step_csv = load_step_csv(home)
    csv_rows = load_metrics_csv(home)
    runs, steps, reviews = [], [], []
    pending = []  # (run, step rows, review passes): emitted after the metrics.csv join fills lane/mode
    seen_ids = set()
    for run_dir in local_run_dirs(home):
        files = artifact_files(run_dir)
        if not files:
            continue
        run, rows, passes = build_run(run_dir, files, step_csv)
        if run["run_id"] in seen_ids:
            notes.append(f"duplicate run id {run['run_id']!r} at {run_dir}; later folder skipped")
            continue
        seen_ids.add(run["run_id"])
        runs.append(run)
        pending.append((run, rows, passes))
        if run["ledger_conflicts"]:
            count = len(run["ledger_conflicts"])
            notes.append(f"{run['run_id']}: {count} ledger record{'s' if count > 1 else ''} tried to change a final "
                         f"disposition ({', '.join(run['ledger_conflicts'])}); the first final one is kept")
    for run_id, rows in step_csv.items():
        if run_id in seen_ids or not rows:
            continue
        first = rows[0]
        run = {
            "run_id": run_id, "folder": None, "source": "step-metrics.csv", "repository": None,
            "date": first.get("date"), "lane": first.get("lane"), "mode": first.get("mode"),
            "impl_mode": None, "status": None, "pr": None, "jira": jira_of(run_id), "policy_version": None,
            "has_summary": False, "has_steps": True, "steps_source": "step-metrics.csv",
            "review_passes": 0, "ledger_accepted": None, "ledger_escapes": None, "ledger_conflicts": [],
            "step_totals": step_totals(rows),
            "metrics_quality_notes": [], "failures": failure_counts([]), "papercuts": {}, "csv": None,
        }
        seen_ids.add(run_id)
        runs.append(run)
        pending.append((run, rows, []))
    used = set()
    for run in runs:
        index = match_csv(run, csv_rows, used)
        if index is not None:
            used.add(index)
            run["csv"] = normalise_csv(csv_rows[index])
            run["date"] = run["date"] or csv_rows[index].get("date")
            run["lane"] = run["lane"] or csv_rows[index].get("lane")
            run["mode"] = run["mode"] or csv_rows[index].get("mode")
            run["impl_mode"] = run["impl_mode"] or csv_rows[index].get("impl_mode")
            more = extra_pr_matches(run, csv_rows, used)
            used.update(more)
            run["csv_more"] = [normalise_csv(csv_rows[i]) for i in more]
    for run, rows, passes in pending:
        for row in rows:
            steps.append({**row, "run_id": run["run_id"], "lane": run["lane"], "mode": run["mode"],
                          "date": run["date"]})
        for rec in passes:
            if isinstance(rec, dict):
                reviews.append(review_row(rec, run))
    for i, csv_row in enumerate(csv_rows):
        if i not in used:
            runs.append(csv_run_row(csv_row))
    papercuts_path = pathlib.Path(args.papercuts).expanduser() if args.papercuts else DEFAULT_PAPERCUTS
    attach_papercuts(runs, load_papercuts(papercuts_path))
    runs.sort(key=lambda r: (r.get("date") or "", r["run_id"]))
    out_dir = home / "runs" / ROLLUP_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    changed = [
        write_if_changed(out_dir / "runs.json", runs),
        write_if_changed(out_dir / "steps.json", steps),
        write_if_changed(out_dir / "reviews.json", reviews),
    ]
    with_steps = sum(1 for r in runs if r["has_steps"])
    print(f"rollup: {len(runs)} runs ({with_steps} with step metrics, {len(reviews)} review passes, "
          f"{len(steps)} step rows); copied {copied} external files; "
          f"{'wrote' if any(changed) else 'unchanged'} {out_dir}")
    for note in notes:
        print(f"note: {note}")
    return 0


# ------------------------------------------------------------------ show

def load_tables(home):
    out_dir = home / "runs" / ROLLUP_DIR
    tables = {}
    for name in ("runs", "steps", "reviews"):
        data = read_json(out_dir / f"{name}.json")
        if data is None:
            raise SystemExit(f"{out_dir / (name + '.json')} missing; run `rollup` first")
        tables[name] = data
    return tables


def fmt_s(value):
    if value in ("", None):
        return "-"
    value = int(value)
    return f"{value // 3600}h{value % 3600 // 60:02d}" if value >= 3600 else f"{value // 60}m{value % 60:02d}"


def fmt_k(value):
    if value in ("", None):
        return "-"
    value = int(value)
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    return f"{value / 1000:.0f}k" if value >= 1000 else str(value)


def fmt_bmm(parsed):
    return "/".join(str(x) for x in parsed) if parsed else "-"


def accepted_bm_of(run):
    ledger = run.get("ledger_accepted")
    if ledger:
        return ledger["BLOCKER"] + ledger["MAJOR"]
    csv_row = run.get("csv")
    if csv_row:
        total = 0
        found = False
        for key in ("spec_bmm_parsed", "plan_bmm_parsed", "review_bmm_parsed"):
            parsed = csv_row.get(key)
            if parsed:
                found = True
                total += parsed[0] + parsed[1]
        return total if found else None
    return None


def print_table(header, rows):
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(header)]
    line = "  ".join(str(h).ljust(w) for h, w in zip(header, widths))
    print(line.rstrip())
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print("  ".join(str(c).ljust(w) for c, w in zip(row, widths)).rstrip())


def show_runs(tables, limit):
    runs = tables["runs"]
    shown = runs if limit is None else runs[-limit:]
    rows = []
    for run in shown:
        totals = run.get("step_totals") or {}
        rows.append([
            run.get("date") or "-", run["run_id"][:40], run.get("lane") or "-", run.get("mode") or "-",
            fmt_s(totals.get("wall_s")), fmt_s(totals.get("human_wait_s")), fmt_k(totals.get("output")),
            fmt_k(totals.get("cache_write")),
            "-" if accepted_bm_of(run) is None else accepted_bm_of(run),
            run.get("review_passes") or "-",
            sum(run["failures"].values()) + sum(run["papercuts"].values()) or "-",
            run.get("steps_source") or ("csv" if run.get("csv") and not run.get("has_summary") else "-"),
        ])
    print_table(["date", "run", "lane", "mode", "wall", "wait", "out", "cache_w", "acc B+M", "passes",
                 "fail", "steps"], rows)
    print(f"\n{len(shown)} of {len(runs)} runs" + ("" if limit is None else " (--all for every run)"))


def show_run(tables, run_id):
    runs = [r for r in tables["runs"] if r["run_id"] == run_id or r.get("folder") == run_id]
    if not runs:
        raise SystemExit(f"no run {run_id!r} in runs.json")
    run = runs[0]
    for key in ("run_id", "folder", "source", "repository", "date", "lane", "mode", "impl_mode", "status",
                "pr", "jira", "policy_version", "steps_source"):
        print(f"{key:<15} {run.get(key)}")
    print(f"{'accepted B/M/m':<15} {run.get('ledger_accepted')}")
    print(f"{'failures':<15} {run.get('failures')}")
    print(f"{'papercuts':<15} {run.get('papercuts')}")
    if run.get("csv"):
        c = run["csv"]
        print(f"{'metrics.csv':<15} spec {c.get('spec_bmm')} plan {c.get('plan_bmm')} review {c.get('review_bmm')}"
              f" waves {c.get('waves')} commits {c.get('commits')} loc {c.get('loc')} parked {c.get('parked')}")
    for note in run.get("metrics_quality_notes") or []:
        print(f"note: {note}")
    steps = [s for s in tables["steps"] if s["run_id"] == run["run_id"]]
    if steps:
        print("\nsteps")
        rows = [[s.get("phase"), s.get("kind"), fmt_s(s.get("wall_s")), fmt_s(s.get("active_s")),
                 fmt_s(s.get("human_wait_s")), fmt_k(s.get("output")), fmt_k(s.get("thinking_tokens")),
                 fmt_s(s.get("latency_s")), fmt_k(s.get("cache_write")), fmt_k(s.get("total_tokens")),
                 (s.get("step") or "")[:50], s.get("model") or "", s.get("effort") or "-"]
                for s in steps]
        print_table(["phase", "kind", "wall", "active", "wait", "out", "think", "latency", "cache_w", "total",
                     "step", "model", "effort"], rows)
    reviews = [r for r in tables["reviews"] if r["run_id"] == run["run_id"]]
    if reviews:
        print("\nreview passes")
        rows = [[r.get("phase"), r.get("pass_kind"), r.get("lens"), r.get("effort") or "-",
                 fmt_s(r.get("elapsed_seconds")), fmt_k(r.get("output_tokens")), fmt_k(r.get("thinking_tokens")),
                 fmt_k(r.get("tokens")), fmt_bmm(r.get("reported")), fmt_bmm(r.get("accepted"))] for r in reviews]
        print_table(["phase", "kind", "lens", "effort", "elapsed", "out", "think", "tokens", "reported", "accepted"],
                    rows)


def lens_stats(reviews):
    by_lens = collections.defaultdict(list)
    for rev in reviews:
        by_lens[rev["lens"]].append(rev)
    out = []
    for lens, passes in by_lens.items():
        passes.sort(key=lambda r: (r.get("date") or "", r.get("started_at") or ""))
        tokens = sum(r["tokens"] or 0 for r in passes)
        accepted = sum(r["accepted_bm"] or 0 for r in passes)
        measured = [r for r in passes if r["accepted_bm"] is not None]
        # Numerator and denominator over the same passes: an unmeasured pass has
        # unknown findings, so its tokens must not dilute the yield either.
        measured_tokens = sum(r["tokens"] or 0 for r in measured)
        since_last = 0
        for rev in reversed(measured):
            if rev["accepted_bm"]:
                break
            since_last += 1
        out.append({
            "lens": lens, "passes": len(passes), "measured": len(measured),
            "unmeasured": len(passes) - len(measured),
            "backfilled": sum(1 for r in measured if r.get("accepted_source") == "ledger"),
            "tokens": tokens, "measured_tokens": measured_tokens,
            "output_tokens": sum(r["output_tokens"] or 0 for r in passes), "accepted_bm": accepted,
            "bm_per_mtok": (accepted / measured_tokens * 1_000_000) if measured_tokens else None,
            "passes_since_accepted": since_last,
            "runs": len({r["run_id"] for r in passes}),
        })
    out.sort(key=lambda s: (-(s["accepted_bm"]), s["lens"]))
    return out


def show_lenses(tables):
    rows = [[s["lens"][:40], s["passes"], s["measured"], s["unmeasured"], s["backfilled"], s["runs"],
             fmt_k(s["tokens"]), fmt_k(s["measured_tokens"]), fmt_k(s["output_tokens"]),
             s["accepted_bm"], "-" if s["bm_per_mtok"] is None else f"{s['bm_per_mtok']:.2f}",
             s["passes_since_accepted"]] for s in lens_stats(tables["reviews"])]
    print_table(["lens", "passes", "measured", "unknown", "from ledger", "runs", "tokens", "meas tok", "out",
                 "acc B+M", "B+M/Mtok", "dry streak"], rows)
    print("\nmeasured = passes with an accepted B/M/m count (from the pass record, or from the ledger via its "
          "finding_ids); unknown = passes with neither, whose findings are NOT zero.\n"
          "B+M/Mtok divides accepted B+M by the tokens of the MEASURED passes only; a lens with many unknown "
          "passes has an unknown yield, not a low one. dry streak = measured passes since the last accepted B/M")


def phase_rows(steps):
    return [s for s in steps if s.get("kind") == "phase"]


def phase_medians(steps, key):
    """median of <key> per (lane, phase) over phase rows with a value."""
    groups = collections.defaultdict(list)
    for row in phase_rows(steps):
        value = row.get(key)
        if value not in (None, "") and row.get("lane"):
            groups[(row["lane"], str(row["phase"]))].append(value)
    return {k: statistics.median(v) for k, v in groups.items() if v}


def show_phases(tables):
    steps = tables["steps"]
    for key in ("wall_s", "output", "cache_write", "thinking_tokens", "latency_s"):
        medians = phase_medians(steps, key)
        rows = []
        for (lane, phase), median in sorted(medians.items(), key=lambda kv: (kv[0][0], phase_sort(kv[0][1]))):
            values = [r[key] for r in phase_rows(steps) if r.get("lane") == lane and str(r["phase"]) == phase
                      and r.get(key) not in (None, "")]
            fmt = fmt_s if key.endswith("_s") else fmt_k
            rows.append([lane, phase, len(values), fmt(median), fmt(max(values)), fmt(min(values))])
        print(f"\n{key} per phase (phase rows)")
        print_table(["lane", "phase", "n", "median", "max", "min"], rows)


def role_of(step):
    """Coarse role from a dispatch description, for the effort view."""
    text = (step.get("step") or "").lower()
    kind = step.get("kind")
    if kind == "task":
        return "task"
    if kind in ("controller", "inline"):
        return kind
    if re.search(r"recheck|revis|\br\d\b", text):
        return "recheck/revision"
    if re.search(r"review|\brev\b|panel", text):
        return "reviewer"
    if re.search(r"implement|\bimpl\b|\bt\d+\b|fix", text):
        return "implementer"
    if re.search(r"spec|plan|design|brainstorm", text):
        return "author"
    if re.search(r"wave|shepherd|merge|classify|triage", text):
        return "shepherd"
    return "other"


def effort_stats(steps):
    """Per (role, model, effort): agents, medians of output, thinking share, latency per message."""
    groups = collections.defaultdict(list)
    for row in steps:
        if row.get("kind") not in ("agent", "task", "controller", "inline") or not row.get("messages"):
            continue
        groups[(role_of(row), row.get("model") or "?", row.get("effort") or "?")].append(row)
    out = []
    for (role, model, effort), rows in groups.items():
        output = [r.get("output") or 0 for r in rows]
        thinking = [r.get("thinking_tokens") or 0 for r in rows]
        share = [t / o for t, o in zip(thinking, output) if o]
        latency = [(r.get("latency_s") or 0) / r["messages"] for r in rows if r.get("latency_s") not in (None, "")]
        active = [r.get("active_s") or 0 for r in rows if r.get("kind") in ("agent", "task")]
        out.append({
            "role": role, "model": model, "effort": effort, "n": len(rows),
            "runs": len({r["run_id"] for r in rows}),
            "output_median": statistics.median(output),
            "output_per_msg": statistics.median((r.get("output") or 0) / r["messages"] for r in rows),
            "thinking_share": statistics.median(share) if share else None,
            "latency_per_msg": statistics.median(latency) if latency else None,
            "active_median": statistics.median(active) if active else None,
        })
    out.sort(key=lambda s: (s["role"], s["model"], s["effort"]))
    return out


def show_effort(tables):
    rows = [[s["role"], s["model"], s["effort"], s["n"], s["runs"], fmt_k(s["output_median"]),
             f"{s['output_per_msg']:.0f}",
             "-" if s["thinking_share"] is None else f"{s['thinking_share']:.0%}",
             "-" if s["latency_per_msg"] is None else f"{s['latency_per_msg']:.1f}s",
             fmt_s(s["active_median"])] for s in effort_stats(tables["steps"])]
    print_table(["role", "model", "effort", "n", "runs", "out med", "out/msg", "think%", "lat/msg", "active med"],
                rows)
    print("\nthink% = thinking tokens as a share of output (median per agent); lat/msg = API latency per message;"
          "\neffort '?' = run reported before effort was recorded")


def phase_sort(phase):
    try:
        return (0, int(phase))
    except (TypeError, ValueError):
        return (1, str(phase))


def retro_candidates(tables):
    """The same rules the dashboard computes: evidence for skill changes."""
    out = []
    steps = tables["steps"]
    for key in ("wall_s", "output"):
        medians = phase_medians(steps, key)
        for row in phase_rows(steps):
            value = row.get(key)
            if value in (None, "") or not row.get("lane"):
                continue
            median = medians.get((row["lane"], str(row["phase"])))
            if median and value > RETRO_PHASE_FACTOR * median and value >= RETRO_PHASE_FLOOR[key]:
                fmt = fmt_s if key.endswith("_s") else fmt_k
                out.append({"rule": f"phase over 2x lane median ({key})", "run_id": row["run_id"],
                            "detail": f"phase {row['phase']}{' PR' + str(row['pr']) if row.get('pr') else ''} "
                                      f"{key} {fmt(value)} vs median {fmt(median)} "
                                      f"for lane {row['lane']}"})
    for stat in lens_stats(tables["reviews"]):
        if stat["measured"] >= RETRO_LENS_PASSES and stat["passes_since_accepted"] >= RETRO_LENS_PASSES:
            out.append({"rule": f"lens dry for {RETRO_LENS_PASSES}+ passes", "run_id": None,
                        "detail": f"{stat['lens']}: {stat['passes_since_accepted']} measured passes without an "
                                  f"accepted B/M ({fmt_k(stat['tokens'])} tokens over {stat['passes']} passes)"})
    for row in steps:
        if row.get("kind") == "task" and (row.get("active_s") or 0) > RETRO_TASK_ACTIVE_S:
            out.append({"rule": "task over 10 min active", "run_id": row["run_id"],
                        "detail": f"{row.get('step')} active {fmt_s(row['active_s'])}, out {fmt_k(row.get('output'))}"
                                  f" [{row.get('model')}]"})
    for run in tables["runs"]:
        totals = run.get("step_totals") or {}
        wall, wait = totals.get("wall_s"), totals.get("human_wait_s")
        if wall and wait and wait > RETRO_HUMAN_WAIT_SHARE * wall:
            out.append({"rule": "human wait over 25% of wall", "run_id": run["run_id"],
                        "detail": f"wait {fmt_s(wait)} of wall {fmt_s(wall)} ({wait / wall:.0%})"})
    return out


def show_retro(tables):
    candidates = retro_candidates(tables)
    if not candidates:
        with_steps = sum(1 for r in tables["runs"] if r["has_steps"])
        measured = sum(1 for r in tables["reviews"] if r["accepted_bm"] is not None)
        print(f"no retro candidates: {with_steps} runs with step metrics, {measured} review passes with accepted "
              f"counts; rules need a lane median (2+ runs per lane), {RETRO_LENS_PASSES}+ measured passes per lens, "
              f"task rows, or run totals")
        return
    rows = [[c["rule"], c["run_id"] or "-", c["detail"]] for c in candidates]
    print_table(["rule", "run", "detail"], rows)


def show_failures(tables):
    rows = []
    for run in tables["runs"]:
        failures = run["failures"]
        if not any(failures.values()) and not run["papercuts"]:
            continue
        rows.append([run.get("date") or "-", run["run_id"][:40], *(failures[k] or "" for k in FAILURE_CLASSES),
                     ", ".join(f"{k}x{v}" for k, v in sorted(run["papercuts"].items()))])
    print_table(["date", "run", *(k.replace("_", " ") for k in FAILURE_CLASSES), "papercuts"], rows)
    if not rows:
        print("no failures or papercuts recorded on any run")


def cmd_show(args):
    home = pathlib.Path(args.home).expanduser() if args.home else SKILL_HOME
    tables = load_tables(home)
    if args.json:
        payload = {"retro": retro_candidates(tables), "lenses": lens_stats(tables["reviews"]),
                   "runs": len(tables["runs"])}
        print(json.dumps(payload, indent=1))
        return 0
    if args.run:
        show_run(tables, args.run)
        return 0
    any_view = False
    if args.lenses:
        show_lenses(tables)
        any_view = True
    if args.phases:
        show_phases(tables)
        any_view = True
    if args.failures:
        show_failures(tables)
        any_view = True
    if args.retro:
        show_retro(tables)
        any_view = True
    if args.effort:
        show_effort(tables)
        any_view = True
    if not any_view:
        show_runs(tables, None if args.all else SHOW_DEFAULT_RUNS)
    return 0


def add_subcommands(sub):
    rollup = sub.add_parser("rollup", help="build runs/_rollup/{runs,steps,reviews}.json across runs")
    rollup.add_argument("--home", help="skill directory holding runs/, metrics.csv, step-metrics.csv")
    rollup.add_argument("--papercuts", help="papercuts.md path (default ~/code/papercuts.md)")
    rollup.set_defaults(func=cmd_rollup)
    show = sub.add_parser("show", help="text views over the rollup tables")
    show.add_argument("--home")
    show.add_argument("--run", help="one run id or folder: phases, agents, tasks, review passes")
    show.add_argument("--all", action="store_true", help=f"every run (default: last {SHOW_DEFAULT_RUNS})")
    show.add_argument("--lenses", action="store_true", help="reviewer value per lens")
    show.add_argument("--phases", action="store_true", help="per-phase medians and extremes per lane")
    show.add_argument("--failures", action="store_true", help="failure classes and papercuts per run")
    show.add_argument("--retro", action="store_true", help="retro candidates (same rules as the dashboard)")
    show.add_argument("--effort", action="store_true",
                      help="output, thinking share and latency per role, model and reasoning effort")
    show.add_argument("--json", action="store_true", help="retro candidates and lens stats as JSON")
    show.set_defaults(func=cmd_show)


SKILL_HOME = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PAPERCUTS = pathlib.Path.home() / "code" / "papercuts.md"
