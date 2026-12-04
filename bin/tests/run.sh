#!/bin/bash
# Tests for ~/.claude/bin/{pr-threads,pr-thread-close,ci-wait,verify-diff}.
# Run: bash ~/.claude/bin/tests/run.sh
#
# GitHub-touching scripts run against a stub `gh` placed first on PATH that
# serves canned responses and records every call, so nothing reaches GitHub.
# verify-diff is exercised in --dry-run mode against a throwaway git repo.

BIN="$(cd "$(dirname "$0")/.." && pwd)"
TMP=$(mktemp -d /tmp/binstub-XXXXXX); trap 'rm -rf "$TMP"' EXIT
pass=0; fail=0
ok()   { pass=$((pass+1)); }
bad()  { fail=$((fail+1)); echo "FAIL [$1]"; shift; printf '  %s\n' "$@"; }
check() { # check <label> <expected-exit> <actual-exit> <output> [grep-must-match ...]
    local label="$1" exp="$2" act="$3" out="$4"; shift 4
    if [ "$exp" != "$act" ]; then bad "$label" "expected exit $exp, got $act" "$out"; return; fi
    for pat in "$@"; do
        if ! printf '%s' "$out" | grep -qE -- "$pat"; then bad "$label" "output lacks /$pat/" "$out"; return; fi
    done
    ok
}

# ---------------------------------------------------------------- gh stub
mkdir -p "$TMP/stubbin"; : > "$TMP/gh.log"
cat > "$TMP/stubbin/gh" <<'STUB'
#!/bin/bash
printf '%s\n' "$*" >> "$GH_LOG"
case "$*" in
    "repo view --json nameWithOwner --jq .nameWithOwner") echo "acme/widgets" ;;
    "pr view 7 --repo acme/widgets --json id --jq .id") echo "PR_node7" ;;
    "pr view 8 --repo acme/widgets --json id --jq .id") echo "GraphQL: Could not resolve to a PullRequest with the number of 8." >&2; exit 1 ;;
    "pr view 8 --repo acme/widgets --json number --jq .number") echo "8" ;;
    "pr view 9 --repo acme/widgets --json id --jq .id") echo "PR_node9" ;;
    "pr view 9 --repo acme/widgets --json headRefOid --jq .headRefOid") echo "feedfacefeedfacefeedfacefeedfacefeedface" ;;
    "api repos/acme/widgets/pulls/9/reviews --paginate") cat "$GH_FIXTURES/reviews-9.json" ;;
    api\ graphql*)
        q="$*"
        if printf '%s' "$q" | grep -q 'number: 9)'; then
            cat "$GH_FIXTURES/threads-9.json"
        elif printf '%s' "$q" | grep -q 'resolveReviewThread'; then
            echo '{"data":{"resolveReviewThread":{"thread":{"isResolved":true}}}}'; touch "$GH_STATE/resolved"
        elif printf '%s' "$q" | grep -q 'after: "CUR1"'; then
            cat "$GH_FIXTURES/threads-page2.json"
        else
            if [ -f "$GH_STATE/triggered" ]; then cat "$GH_FIXTURES/threads-page1-audited.json"
            elif [ -f "$GH_STATE/resolved" ]; then cat "$GH_FIXTURES/threads-page1-resolved.json"
            else cat "$GH_FIXTURES/threads-page1.json"; fi
        fi ;;
    "pr comment 7 --repo acme/widgets --body /ai-review") touch "$GH_STATE/triggered"; echo "https://github.com/acme/widgets/pull/7#issuecomment-1" ;;
    api\ repos/*/pulls/*/comments/*/replies*) echo "999" ;;
    "pr checks 7 --json name,bucket"|"pr checks 7 --repo acme/widgets --json name,bucket")
        n=$(cat "$GH_STATE/tick" 2>/dev/null || echo 0); echo $((n+1)) > "$GH_STATE/tick"
        f="$GH_FIXTURES/checks-$n.json"; [ -f "$f" ] || f="$GH_FIXTURES/checks-last.json"; cat "$f" ;;
    "pr view 7 --repo acme/widgets --json headRefOid --jq .headRefOid") echo "feedfacefeedfacefeedfacefeedfacefeedface" ;;
    "pr view 7 --repo acme/widgets --json mergeable --jq .mergeable") cat "$GH_STATE/mergeable" 2>/dev/null || echo "MERGEABLE" ;;
    "pr view 7 --repo acme/widgets --json baseRefName --jq .baseRefName") echo "develop" ;;
    "pr view 7 --repo acme/widgets --json reviewDecision --jq .reviewDecision") cat "$GH_STATE/reviewDecision" 2>/dev/null || echo "REVIEW_REQUIRED" ;;
    "api repos/acme/widgets/pulls/7/reviews --paginate") cat "$GH_FIXTURES/reviews.json" ;;
    "run view "*) echo "[]" ;;
    *) echo "stub gh: unhandled: $*" >&2; exit 99 ;;
esac
STUB
chmod +x "$TMP/stubbin/gh"
export GH_LOG="$TMP/gh.log" GH_FIXTURES="$TMP/fx" GH_STATE="$TMP/state"; mkdir -p "$GH_FIXTURES" "$GH_STATE"
export CI_EXCLUDE_CHECKS='CODEOWNERS|Required reviewers|Required-reviewers'
export CI_REVIEW_CHECK='automated-review'
export AI_REVIEW_BOT='example-reviewer[bot]'
export PATH="$TMP/stubbin:$PATH"

# Fixture repo with one file the anchored excerpt can read.
REPO="$TMP/repo"; mkdir -p "$REPO/lib/__tests__" "$REPO/apps/web/src" "$REPO/packages/core/src"
git -C "$REPO" init -q;
for i in $(seq 1 60); do echo "line $i of util" >> "$REPO/lib/util.ts"; done
printf "import { x } from '../util';\ntest('x', () => {});\n" > "$REPO/lib/__tests__/util.test.ts"
printf "export const y = 1;\n" > "$REPO/apps/web/src/page.tsx"
printf "export const z = 1;\n" > "$REPO/packages/core/src/index.ts"
printf "test('p', () => {});\n" > "$REPO/apps/web/src/page.test.tsx"
echo '{}' > "$REPO/tsconfig.json"; echo '{}' > "$REPO/apps/web/tsconfig.json"; echo '{}' > "$REPO/packages/core/tsconfig.json"
echo 'export default {}' > "$REPO/vitest.config.browser.ts"
git -C "$REPO" add -A >/dev/null; git -C "$REPO" -c commit.gpgsign=false -c user.email=test@example.invalid -c user.name=Test commit -qm init

# Two pages of threads: page 1 has hasNextPage=true → the 100-cap trap.
cat > "$GH_FIXTURES/threads-page1.json" <<'J'
{"data":{"repository":{"pullRequest":{"reviewThreads":{"pageInfo":{"hasNextPage":true,"endCursor":"CUR1"},"nodes":[
 {"id":"T1","isResolved":false,"isOutdated":false,"path":"lib/util.ts","line":30,"originalLine":30,"comments":{"totalCount":1,"nodes":[{"databaseId":101,"author":{"login":"codex"},"createdAt":"2026-09-07T10:00:00Z","body":"**P1** Fence the claim on attemptId."}]}},
 {"id":"T2","isResolved":true,"isOutdated":true,"path":"lib/old.ts","line":5,"originalLine":5,"comments":{"totalCount":2,"nodes":[{"databaseId":102,"author":{"login":"codex"},"createdAt":"2026-09-07T10:00:00Z","body":"already done"}]}}
]}}}}}
J
cat > "$GH_FIXTURES/threads-page2.json" <<'J'
{"data":{"repository":{"pullRequest":{"reviewThreads":{"pageInfo":{"hasNextPage":false,"endCursor":null},"nodes":[
 {"id":"T3","isResolved":false,"isOutdated":false,"path":"lib/missing.ts","line":9,"originalLine":9,"comments":{"totalCount":1,"nodes":[{"databaseId":103,"author":{"login":"example-reviewer"},"createdAt":"2026-09-07T10:01:00Z","body":"Second-page finding — a 100-cap reader never sees this."}]}}
]}}}}}
J
sed 's/"id":"T1","isResolved":false/"id":"T1","isResolved":true/' "$GH_FIXTURES/threads-page1.json" > "$GH_FIXTURES/threads-page1-resolved.json"
sed 's/"body":"\*\*P1\*\* Fence the claim on attemptId."}/"body":"**P1** Fence the claim on attemptId."},{"databaseId":104,"author":{"login":"example-reviewer[bot]"},"createdAt":"2026-09-07T10:05:00Z","body":"ai-review:author-resolve-audit ok"}/' "$GH_FIXTURES/threads-page1-resolved.json" > "$GH_FIXTURES/threads-page1-audited.json"

# ---------------------------------------------------------------- pr-threads
out=$(cd "$REPO" && "$BIN/pr-threads" 7 --context 2 2>&1); rc=$?
check "pr-threads: unresolved only, paginated" 0 "$rc" "$out" \
    '2 unresolved of 3 review threads' 'lib/util.ts:30' 'comment 101' 'thread T1' 'Fence the claim' \
    'lines 28-32' '>   30  line 30 of util' 'covering tests' 'lib/__tests__/util.test.ts' \
    'Second-page finding' 'lib/missing.ts: not present' 'pr-thread-close 7 101 <sha>'
if printf '%s' "$out" | grep -q 'already done'; then bad "pr-threads hides resolved by default" "$out"; else ok; fi
out=$(cd "$REPO" && "$BIN/pr-threads" 7 --all --no-tests 2>&1); rc=$?
check "pr-threads --all includes resolved, flags it" 0 "$rc" "$out" 'all 3 review threads' 'already done' 'RESOLVED OUTDATED'
if printf '%s' "$out" | grep -q 'covering tests'; then bad "pr-threads --no-tests" "$out"; else ok; fi
out=$("$BIN/pr-threads" 2>&1); rc=$?
check "pr-threads usage" 64 "$rc" "$out" 'usage:'
(cd "$REPO" && "$BIN/pr-threads" 7 --context 2 --reviews > "$TMP/noflag.out" 2>&1)
if cmp -s "$TMP/noflag.out" "$BIN/tests/fixtures/pr-threads-7.golden"; then ok; else bad "pr-threads: no-flag output byte-identical to the golden" "$(diff "$TMP/noflag.out" "$BIN/tests/fixtures/pr-threads-7.golden" 2>&1 | head -20)"; fi

# --authors: PR 9 holds four unresolved threads, two by the Bot, two by Users, plus one resolved User thread.
cat > "$GH_FIXTURES/threads-9.json" <<'J'
{"data":{"repository":{"pullRequest":{"reviewThreads":{"pageInfo":{"hasNextPage":false,"endCursor":null},"nodes":[
 {"id":"A1","isResolved":false,"isOutdated":false,"path":"lib/util.ts","line":10,"originalLine":10,"comments":{"totalCount":1,"nodes":[{"databaseId":201,"author":{"__typename":"Bot","login":"example-reviewer"},"createdAt":"2026-09-07T10:00:00Z","body":"BOTONE-body"}]}},
 {"id":"A2","isResolved":false,"isOutdated":false,"path":"lib/util.ts","line":11,"originalLine":11,"comments":{"totalCount":1,"nodes":[{"databaseId":202,"author":{"__typename":"Bot","login":"example-reviewer-2"},"createdAt":"2026-09-07T10:00:00Z","body":"BOTTWO-body"}]}},
 {"id":"A3","isResolved":false,"isOutdated":false,"path":"lib/util.ts","line":12,"originalLine":12,"comments":{"totalCount":1,"nodes":[{"databaseId":203,"author":{"__typename":"User","login":"example-reviewer"},"createdAt":"2026-09-07T10:00:00Z","body":"USERSAME-body"}]}},
 {"id":"A4","isResolved":false,"isOutdated":false,"path":"lib/util.ts","line":13,"originalLine":13,"comments":{"totalCount":1,"nodes":[{"databaseId":204,"author":{"__typename":"User","login":"codex"},"createdAt":"2026-09-07T10:00:00Z","body":"USERCODEX-body"}]}},
 {"id":"A5","isResolved":true,"isOutdated":false,"path":"lib/util.ts","line":14,"originalLine":14,"comments":{"totalCount":1,"nodes":[{"databaseId":205,"author":{"__typename":"User","login":"codex"},"createdAt":"2026-09-07T10:00:00Z","body":"RESOLVEDUSER-body"}]}}
]}}}}}
J
printf '[{"user":{"login":"example-reviewer[bot]","type":"Bot"},"state":"COMMENTED","commit_id":"feedfacefeedfacefeedfacefeedfacefeedface","submitted_at":"2026-10-09T10:00:00Z","body":"BOTREVIEW-body"},{"user":{"login":"example-reviewer","type":"User"},"state":"COMMENTED","commit_id":"feedfacefeedfacefeedfacefeedfacefeedface","submitted_at":"2026-10-09T10:01:00Z","body":"USERREVIEW-body"}]' > "$GH_FIXTURES/reviews-9.json"
out=$(cd "$REPO" && "$BIN/pr-threads" 9 --repo acme/widgets --no-tests --authors example-reviewer 2>&1); rc=$?
check "pr-threads --authors keeps only the Bot threads" 0 "$rc" "$out" \
    '# PR #9 \(acme/widgets\): 2 unresolved of 5 review threads \(authors: example-reviewer; 2 unresolved from other authors not listed\)' 'BOTONE-body' 'BOTTWO-body'
if printf '%s' "$out" | grep -qE 'USERSAME-body|USERCODEX-body'; then bad "pr-threads --authors drops User threads" "$out"; else ok; fi
out=$(cd "$REPO" && env -u AI_REVIEW_BOT "$BIN/pr-threads" 9 --repo acme/widgets --no-tests --reviews --authors 'Example-Reviewer[bot]' 2>&1); rc=$?
check "pr-threads --reviews --authors keeps the Bot review body" 0 "$rc" "$out" 'BOTREVIEW-body' 'BOTONE-body'
if printf '%s' "$out" | grep -q 'USERREVIEW-body'; then bad "pr-threads --reviews --authors drops the User review body" "$out"; else ok; fi
out=$("$BIN/pr-threads" 9 --repo acme/widgets --authors '' 2>&1); rc=$?
check "pr-threads --authors empty value" 64 "$rc" "$out" 'usage:'
out=$("$BIN/pr-threads" 9 --repo acme/widgets --authors 2>&1); rc=$?
check "pr-threads --authors missing value" 64 "$rc" "$out" 'usage:'
out=$("$BIN/pr-threads" 9 --repo acme/widgets --authors --all 2>&1); rc=$?
check "pr-threads --authors rejects a flag as its value" 64 "$rc" "$out" 'usage:'
out=$("$BIN/pr-threads" 9 --repo acme/widgets --authors ' , ' 2>&1); rc=$?
check "pr-threads --authors rejects a list of only commas" 64 "$rc" "$out" 'usage:'
out=$(cd "$REPO" && "$BIN/pr-threads" 9 --repo acme/widgets --no-tests --authors example-reviewer --all 2>&1); rc=$?
check "pr-threads --authors combines with --all" 0 "$rc" "$out" \
    '# PR #9 \(acme/widgets\): all 5 review threads \(authors: example-reviewer; 2 unresolved from other authors not listed\)' 'BOTONE-body' 'BOTTWO-body'
if printf '%s' "$out" | grep -qE 'USERSAME-body|USERCODEX-body'; then bad "pr-threads --authors --all drops User threads" "$out"; else ok; fi

# ---------------------------------------------------------------- pr-thread-close
: > "$GH_LOG"; rm -f "$GH_STATE/resolved"
out=$("$BIN/pr-thread-close" 7 101 abc1234 "Fenced the claim on attemptId." 2>&1); rc=$?
check "pr-thread-close: reply + resolve + confirm" 0 "$rc" "$out" 'replied to 101' 'thread T1 isResolved=true'
if grep -q 'pulls/7/comments/101/replies' "$GH_LOG" && grep -q 'body=Fenced the claim on attemptId.' "$GH_LOG" && grep -q 'Fixed in abc1234' "$GH_LOG"; then ok; else bad "pr-thread-close posts reply with sha" "$(cat "$GH_LOG")"; fi
if grep -q 'resolveReviewThread(input:{threadId:"T1"})' "$GH_LOG"; then ok; else bad "pr-thread-close resolves T1" "$(cat "$GH_LOG")"; fi
: > "$GH_LOG"; rm -f "$GH_STATE/resolved"
out=$("$BIN/pr-thread-close" 7 103 abc1234 "second page" 2>&1); rc=$?
# T3 lives on page 2 and never gets marked resolved by the stub → confirm fails honestly.
check "pr-thread-close: finds a page-2 thread, reports unresolved honestly" 1 "$rc" "$out" 'thread T3 isResolved=false'
out=$("$BIN/pr-thread-close" 7 555 abc1234 "nope" 2>&1); rc=$?
check "pr-thread-close: unknown comment id" 3 "$rc" "$out" 'no thread starts with comment 555'
out=$("$BIN/pr-thread-close" 7 101 2>&1); rc=$?
check "pr-thread-close: usage without sha/message" 64 "$rc" "$out" 'usage:'
: > "$GH_LOG"; rm -f "$GH_STATE/resolved"
out=$("$BIN/pr-thread-close" 7 101 --no-reply 2>&1); rc=$?
check "pr-thread-close --no-reply resolves only" 0 "$rc" "$out" 'isResolved=true'
if grep -q 'replies' "$GH_LOG"; then bad "pr-thread-close --no-reply must not reply" "$(cat "$GH_LOG")"; else ok; fi

# ---------------------------------------------------------------- ci-wait
mkchecks() { # mkchecks <file> "bucket name" ...
    local f="$1"; shift; { echo '['; local first=1; for e in "$@"; do [ $first = 1 ] || echo ','; first=0; printf '{"name":"%s","bucket":"%s"}' "${e#* }" "${e%% *}"; done; echo ']'; } > "$f"
}
# Scenario A: pending → review passes while integration still pending → exit 0 immediately.
rm -f "$GH_STATE/tick" "$GH_FIXTURES"/checks-*.json
mkchecks "$GH_FIXTURES/checks-0.json" "pending build" "pending review / automated-review" "pending integration-tests" "pending CODEOWNERS / Required reviewers"
mkchecks "$GH_FIXTURES/checks-1.json" "pass build" "pass review / automated-review" "pending integration-tests" "pending CODEOWNERS / Required reviewers"
cp "$GH_FIXTURES/checks-1.json" "$GH_FIXTURES/checks-last.json"
out=$("$BIN/ci-wait" 7 --interval 0 --max 30 2>&1); rc=$?
check "ci-wait: returns when review check passes" 0 "$rc" "$out" 'REVIEW CHECK PASSED: review / automated-review' 'pr-threads 7'
if printf '%s' "$out" | grep -q 'CODEOWNERS'; then bad "ci-wait excludes CODEOWNERS from output" "$out"; else ok; fi
# Scenario B: a failure → exit 1 naming it.
rm -f "$GH_STATE/tick" "$GH_FIXTURES"/checks-*.json
mkchecks "$GH_FIXTURES/checks-0.json" "pending build" "fail unit-tests" "pending review / automated-review"
cp "$GH_FIXTURES/checks-0.json" "$GH_FIXTURES/checks-last.json"
out=$("$BIN/ci-wait" 7 --interval 0 --max 30 2>&1); rc=$?
check "ci-wait: failed check exits 1" 1 "$rc" "$out" 'FAILED:' 'unit-tests'
# Scenario C: everything settled except CODEOWNERS → exit 0.
rm -f "$GH_STATE/tick" "$GH_FIXTURES"/checks-*.json
mkchecks "$GH_FIXTURES/checks-0.json" "pass build" "skipping review / automated-review" "pass unit-tests" "pending CODEOWNERS / Required reviewers"
cp "$GH_FIXTURES/checks-0.json" "$GH_FIXTURES/checks-last.json"
out=$("$BIN/ci-wait" 7 --interval 0 --max 30 2>&1); rc=$?
check "ci-wait: all settled ignoring CODEOWNERS" 0 "$rc" "$out" 'ALL CHECKS SETTLED'
# Scenario D: stays pending → timeout exit 2, transitions printed once.
rm -f "$GH_STATE/tick" "$GH_FIXTURES"/checks-*.json
mkchecks "$GH_FIXTURES/checks-0.json" "pending build"
cp "$GH_FIXTURES/checks-0.json" "$GH_FIXTURES/checks-last.json"
out=$("$BIN/ci-wait" 7 --interval 1 --max 2 2>&1); rc=$?
check "ci-wait: timeout exits 2" 2 "$rc" "$out" 'TIMEOUT after 2s'
n=$(printf '%s\n' "$out" | grep -c 'pending build')
if [ "$n" = 1 ]; then ok; else bad "ci-wait prints transitions once (got $n)" "$out"; fi

# ---------------------------------------------------------------- review-wait
HEAD=feedfacefeedfacefeedfacefeedfacefeedface
rm -f "$GH_STATE/tick" "$GH_FIXTURES"/checks-*.json; mkchecks "$GH_FIXTURES/checks-last.json" "pass build"
# A: bot CHANGES_REQUESTED with an engine marker → done, withheld, exit 0 (used to spin to timeout)
printf '[{"user":{"login":"example-reviewer[bot]"},"state":"CHANGES_REQUESTED","commit_id":"%s","submitted_at":"2026-10-09T10:00:00Z","body":"<!-- ai-review:engine=codex reviewed=%s verdict=withheld -->\\n**P1** fix it"}]' "$HEAD" "$HEAD" > "$GH_FIXTURES/reviews.json"
out=$("$BIN/review-wait" 7 --max 5 --interval 0 2>&1); rc=$?
check "review-wait: CHANGES_REQUESTED is terminal" 0 "$rc" "$out" 'REVIEW DONE' 'decision=CHANGES_REQUESTED' 'approval=withheld' 'bot=example-reviewer\[bot\]'
# B: APPROVED with approval marker, AI_REVIEW_BOT unset → bot auto-detected from the marker
printf '[{"user":{"login":"some-other[bot]"},"state":"APPROVED","commit_id":"%s","submitted_at":"2026-10-09T10:01:00Z","body":"<!-- ai-review:approval reviewed=%s -->"}]' "$HEAD" "$HEAD" > "$GH_FIXTURES/reviews.json"
echo APPROVED > "$GH_STATE/reviewDecision"
out=$(env -u AI_REVIEW_BOT "$BIN/review-wait" 7 --timeout 5 --interval 0 2>&1); rc=$?
check "review-wait: auto-detects bot, --timeout alias" 0 "$rc" "$out" 'approval=approved' 'bot=some-other\[bot\]' 'reviewDecision=APPROVED'
# C: a human APPROVED and no bot review on head → keep waiting, timeout 2 with a hint
printf '[{"user":{"login":"alice"},"state":"APPROVED","commit_id":"%s","submitted_at":"2026-10-09T10:02:00Z","body":"lgtm"}]' "$HEAD" > "$GH_FIXTURES/reviews.json"
out=$(env -u AI_REVIEW_BOT "$BIN/review-wait" 7 --max 1 --interval 1 2>&1); rc=$?
check "review-wait: no bot verdict yet → timeout with hint" 2 "$rc" "$out" 'TIMEOUT' 'AI_REVIEW_BOT'
# D: old review on a previous head is ignored
printf '[{"user":{"login":"example-reviewer[bot]"},"state":"APPROVED","commit_id":"0000000","submitted_at":"2026-10-09T09:00:00Z","body":"<!-- ai-review:approval reviewed=0000000 -->"}]' > "$GH_FIXTURES/reviews.json"
out=$("$BIN/review-wait" 7 --max 1 --interval 1 2>&1); rc=$?
check "review-wait: stale-head review ignored" 2 "$rc" "$out" 'TIMEOUT'
# E: conflicting branch whose head still reports a status (CODEOWNERS from another repo) → exit 3 at once
rm -f "$GH_STATE/tick" "$GH_FIXTURES"/checks-*.json; mkchecks "$GH_FIXTURES/checks-last.json" "pending CODEOWNERS / Required reviewers"
echo CONFLICTING > "$GH_STATE/mergeable"
out=$(env -u CI_EXCLUDE_CHECKS "$BIN/review-wait" 7 --max 5 --interval 0 2>&1); rc=$?
check "review-wait: conflicting with a leftover status still exits 3" 3 "$rc" "$out" 'CONFLICTING' 'git merge origin/develop'
rm -f "$GH_STATE/mergeable"; rm -f "$GH_STATE/tick" "$GH_FIXTURES"/checks-*.json; mkchecks "$GH_FIXTURES/checks-last.json" "pass build"

# ---------------------------------------------------------------- audit-wait
rm -f "$GH_STATE/triggered" "$GH_STATE/resolved"; touch "$GH_STATE/resolved"
out=$("$BIN/audit-wait" 7 101 --max 1 --interval 1 2>&1); rc=$?
check "audit-wait: pending without trigger → exit 2 with hint" 2 "$rc" "$out" 'pending=101' '--trigger'
if printf '%s\n' "$out" | tail -1 | grep -q '^AUDIT DONE'; then ok; else bad "audit-wait: AUDIT DONE stays the last line on timeout" "$out"; fi
if [ -f "$GH_STATE/triggered" ]; then bad "audit-wait must not comment without --trigger" "$out"; else ok; fi
out=$("$BIN/audit-wait" 7 101 --trigger --timeout 5 --interval 0 2>&1); rc=$?
check "audit-wait --trigger: posts /ai-review once, then audited" 0 "$rc" "$out" 'posted /ai-review' 'AUDIT DONE audited=101'
n=$(grep -c 'pr comment 7' "$GH_LOG"); if [ "$n" = 1 ]; then ok; else bad "audit-wait --trigger comments exactly once (got $n)" "$(cat "$GH_LOG")"; fi
rm -f "$GH_STATE/triggered" "$GH_STATE/resolved"

# ---------------------------------------------------------------- repo resolution
# PR 8 does not exist in acme/widgets, the repo the current directory resolves to:
# every script must refuse instead of watching or editing the wrong repository.
out=$("$BIN/review-wait" 8 --max 1 --interval 0 2>&1); rc=$?
check "review-wait: PR missing in cwd repo" 64 "$rc" "$out" 'PR #8 not found in acme/widgets \(resolved from the current directory\)' 'pass --repo'
out=$("$BIN/review-wait" 8 --repo acme/widgets --max 1 --interval 0 2>&1); rc=$?
check "review-wait: PR missing in --repo" 64 "$rc" "$out" 'PR #8 not found in acme/widgets \(from --repo\)'
out=$("$BIN/ci-wait" 8 --max 1 --interval 0 2>&1); rc=$?
check "ci-wait: PR missing in cwd repo" 64 "$rc" "$out" 'PR #8 not found in acme/widgets'
out=$("$BIN/audit-wait" 8 101 --max 1 --interval 0 2>&1); rc=$?
check "audit-wait: PR missing in cwd repo" 64 "$rc" "$out" 'PR #8 not found in acme/widgets'
out=$("$BIN/rerun-failed" 8 abc1234 --max 1 --interval 0 2>&1); rc=$?
check "rerun-failed: PR missing in cwd repo" 64 "$rc" "$out" 'PR #8 not found in acme/widgets'
out=$(cd "$REPO" && "$BIN/pr-threads" 8 --no-tests 2>&1); rc=$?
check "pr-threads: PR missing in cwd repo" 64 "$rc" "$out" 'PR #8 not found in acme/widgets'
: > "$GH_LOG"
out=$("$BIN/pr-thread-close" 8 101 abc1234 "msg" 2>&1); rc=$?
check "pr-thread-close: PR missing in cwd repo" 64 "$rc" "$out" 'PR #8 not found in acme/widgets'
if grep -qE 'replies|resolveReviewThread' "$GH_LOG"; then bad "pr-thread-close must not write when the PR is missing" "$(cat "$GH_LOG")"; else ok; fi

# ---------------------------------------------------------------- verify-diff (dry-run)
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files lib/util.ts lib/__tests__/util.test.ts apps/web/src/page.tsx packages/core/src/index.ts 2>&1); rc=$?
check "verify-diff: one tsc per owning tsconfig" 0 "$rc" "$out" \
    'tsc: npx tsc --noEmit -p \./tsconfig\.json' 'tsc: npx tsc --noEmit -p apps/web/tsconfig\.json' 'tsc: npx tsc --noEmit -p packages/core/tsconfig\.json' \
    'lint: skipped' \
    'vitest\(unit\): env CI=true npx vitest run lib/__tests__/util\.test\.ts --passWithNoTests' \
    'vitest\(browser\): env CI=true npx vitest run apps/web/src/page\.test\.tsx --passWithNoTests --reporter=dot --config vitest\.config\.browser\.ts'
n=$(printf '%s\n' "$out" | grep -c 'tsc: npx tsc'); if [ "$n" = 3 ]; then ok; else bad "verify-diff dedupes tsconfigs (got $n)" "$out"; fi
n=$(printf '%s\n' "$out" | grep -o 'util\.test\.ts' | wc -l | tr -d ' '); if [ "$n" = 1 ]; then ok; else bad "verify-diff lists a test once even when changed AND co-located (vitest only, lint skipped = 1 mention, got $n)" "$out"; fi
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files lib/util.ts 2>&1); rc=$?
check "verify-diff: source change selects co-located/importing test, no browser run" 0 "$rc" "$out" 'vitest\(unit\): .* lib/__tests__/util\.test\.ts'
if printf '%s' "$out" | grep -q 'vitest(browser)'; then bad "verify-diff: no browser run for .ts-only" "$out"; else ok; fi
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files apps/web/src/page.test.tsx 2>&1); rc=$?
check "verify-diff: .test.tsx runs under browser config" 0 "$rc" "$out" 'vitest\(browser\): .*apps/web/src/page\.test\.tsx'
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files packages/core/src/index.ts 2>&1); rc=$?
check "verify-diff: source with no test says so" 0 "$rc" "$out" 'no test selected for the changed files'
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --related --files lib/util.ts apps/web/src/page.tsx 2>&1); rc=$?
check "verify-diff --related uses vitest related" 0 "$rc" "$out" 'vitest\(unit\): env CI=true npx vitest related lib/util\.ts apps/web/src/page\.tsx --run' 'vitest\(browser\): env CI=true npx vitest related lib/util\.ts apps/web/src/page\.tsx --run .*--config vitest\.config\.browser\.ts'
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files README.md docs/x.md 2>&1); rc=$?
check "verify-diff: no source change is a clean no-op" 0 "$rc" "$out" 'no changed source or test files'
echo "// changed" >> "$REPO/lib/util.ts"; echo "export const n = 2;" > "$REPO/lib/new.ts"; echo '{}' > "$REPO/.oxlintrc.json"
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run 2>&1); rc=$?
check "verify-diff: default set = working tree incl. untracked" 0 "$rc" "$out" '2 source, 0 test' 'oxlint: .*lib/new\.ts' 'oxlint: .*lib/util\.ts'
rm "$REPO/.oxlintrc.json"
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --no-tests --no-lint --files lib/util.ts 2>&1); rc=$?
check "verify-diff: --no-tests --no-lint leaves tsc only" 0 "$rc" "$out" 'tsc:'
if printf '%s' "$out" | grep -qE 'eslint|vitest'; then bad "verify-diff --no-tests --no-lint" "$out"; else ok; fi
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files lib/util.ts 2>&1); rc=$?
check "verify-diff: no lint config → skipped" 0 "$rc" "$out" 'lint: skipped' 'push gate is the repo'
# Repo-declared extra gates: .claude/verify-diff-extra lines are "<path-prefix> <command>".
mkdir -p "$REPO/.claude"; printf '# comment\npackages/core/ echo core-gate\nlib/ false\n' > "$REPO/.claude/verify-diff-extra"
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --no-tests --no-lint --no-tsc --files packages/core/src/index.ts 2>&1); rc=$?
check "verify-diff: extra gate runs for a matching prefix" 0 "$rc" "$out" 'extra\(packages/core/\): echo core-gate'
if printf '%s' "$out" | grep -q 'extra(lib/)'; then bad "verify-diff: extra gate skipped for a non-matching prefix" "$out"; else ok; fi
out=$(cd "$REPO" && "$BIN/verify-diff" --no-tests --no-lint --no-tsc --files lib/util.ts 2>&1); rc=$?
check "verify-diff: a failing extra gate fails the run" 1 "$rc" "$out" 'extra lib/: FAILED'
rm -r "$REPO/.claude"
echo '{}' > "$REPO/.oxlintrc.json"
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files lib/util.ts 2>&1); rc=$?
check "verify-diff: oxlint when .oxlintrc.json exists" 0 "$rc" "$out" 'oxlint: npx oxlint --deny-warnings --type-aware lib/util\.ts'
rm "$REPO/.oxlintrc.json"; echo 'module.exports = {}' > "$REPO/.eslintrc.js"
out=$(cd "$REPO" && "$BIN/verify-diff" --dry-run --files lib/util.ts 2>&1); rc=$?
check "verify-diff: eslint when an eslint config exists" 0 "$rc" "$out" 'eslint: npx eslint --quiet lib/util\.ts'
rm "$REPO/.eslintrc.js"

# ---------------------------------------------------------------- hooks
if python3 "$BIN/tests/hooks.test.py" >"$TMP/hooks.out" 2>&1; then ok; else bad "hooks.test.py" "$(cat "$TMP/hooks.out")"; fi
if python3 "$BIN/tests/effort-guard.test.py" >"$TMP/eg.out" 2>&1; then ok; else bad "effort-guard.test.py" "$(cat "$TMP/eg.out")"; fi
if bash "$BIN/tests/wt-create.test.sh" >"$TMP/wt.out" 2>&1; then ok; else bad "wt-create.test.sh" "$(cat "$TMP/wt.out")"; fi
if python3 "$BIN/tests/stall-watch.test.py" >"$TMP/sw.out" 2>&1; then ok; else bad "stall-watch.test.py" "$(cat "$TMP/sw.out")"; fi
if python3 "$BIN/tests/papercut.test.py" >"$TMP/pc.out" 2>&1; then ok; else bad "papercut.test.py" "$(cat "$TMP/pc.out")"; fi
if python3 "$BIN/tests/metrics-rollup.test.py" >"$TMP/mr.out" 2>&1; then ok; else bad "metrics-rollup.test.py" "$(cat "$TMP/mr.out")"; fi
if python3 "$BIN/tests/run-metrics-report.test.py" >"$TMP/rr.out" 2>&1; then ok; else bad "run-metrics-report.test.py" "$(cat "$TMP/rr.out")"; fi
if python3 "$BIN/tests/run-metrics-ledger.test.py" >"$TMP/rl.out" 2>&1; then ok; else bad "run-metrics-ledger.test.py" "$(cat "$TMP/rl.out")"; fi
if python3 "$BIN/tests/ledger-guard.test.py" >"$TMP/lg.out" 2>&1; then ok; else bad "ledger-guard.test.py" "$(cat "$TMP/lg.out")"; fi
if python3 "$BIN/tests/wait-npm-release.test.py" >"$TMP/wnr.out" 2>&1; then ok; else bad "wait-npm-release.test.py" "$(cat "$TMP/wnr.out")"; fi
if bash "$BIN/tests/derived-check.test.sh" >"$TMP/dc.out" 2>&1; then ok; else bad "derived-check.test.sh" "$(cat "$TMP/dc.out")"; fi
if bash "$BIN/tests/resolve-pr-repo.test.sh" >"$TMP/rpr.out" 2>&1; then ok; else bad "resolve-pr-repo.test.sh" "$(cat "$TMP/rpr.out")"; fi
if bash "$BIN/tests/thread-watch.test.sh" >"$TMP/tw.out" 2>&1; then ok; else bad "thread-watch.test.sh" "$(cat "$TMP/tw.out")"; fi

if bash "$BIN/tests/shepherd-wave.test.sh" >"$TMP/sv.out" 2>&1; then ok; else bad "shepherd-wave.test.sh" "$(cat "$TMP/sv.out")"; fi

echo "passed=$pass failed=$fail"
[ "$fail" = 0 ]
