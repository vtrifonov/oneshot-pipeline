#!/usr/bin/env bash
# Guards tracked files against private product names. Patterns are built by
# concatenation so this file holds no literal match.
set -u

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
CI_PATTERN='ses''sion[- ]hu''b|clau''de[- ]hu''b'
CS_PATTERN='(^|[^A-Za-z0-9_])Hu''b([^A-Za-z0-9_]|$)'
# Its existing state path names a private product; out of scope here.
ALLOW='skills/oneshot-pipeline/scripts/usage-budget.py'

# scan <private-names-file>: reads relative file paths on stdin, cwd is the tree root.
scan() {
  local private=$1 file hits=0 out
  while IFS= read -r file; do
    [ -f "$file" ] || continue
    [ "$file" = "$ALLOW" ] && continue
    out=$(grep -nEi -e "$CI_PATTERN" -- "$file"; grep -nE -e "$CS_PATTERN" -- "$file")
    if [ -n "$private" ] && [ -f "$private" ]; then
      while IFS= read -r word; do
        case $word in ''|'#'*) continue ;; esac
        out="$out"$'\n'$(grep -niF -e "$word" -- "$file")
      done < "$private"
    fi
    out=$(printf '%s\n' "$out" | sed '/^$/d')
    if [ -n "$out" ]; then
      printf '%s\n' "$out" | cut -d: -f1 | sort -un | while IFS= read -r n; do
        echo "public-names: $file:$n"
      done
      hits=1
    fi
  done
  return $hits
}

FAILED=0
case_check() { # label expected(0|1) file-content file-name [private-words]
  local label=$1 expect=$2 content=$3 name=$4 words=${5:-} dir rc
  dir=$(mktemp -d)
  mkdir -p "$dir/$(dirname "$name")"
  printf '%s\n' "$content" > "$dir/$name"
  [ -n "$words" ] && printf '%s\n' "$words" > "$dir/private-names.local"
  (cd "$dir" && printf '%s\n' "$name" | scan "$dir/private-names.local" >/dev/null)
  rc=$?
  if [ "$rc" = "$expect" ]; then echo "ok $label"; else echo "FAIL $label"; FAILED=1; fi
}

self_test() {
  case_check "lowercase hyphenated name fails" 1 "ses""sion-hub" a.txt
  case_check "spaced capitalised name fails" 1 "Claude"" Hu""b" b.txt
  case_check "capital word fails" 1 "the ""Hu""b" c.txt
  case_check "lowercase word passes" 0 "hub"" file" d.txt
  case_check "private list word fails" 1 "uses acme""-internal here" e.txt "acme""-internal"
  case_check "allowlisted path passes" 0 "ses""sion-hub" skills/oneshot-pipeline/scripts/usage-budget.py
}

self_test
cd "$ROOT" || exit 1
git ls-files | scan "$ROOT/bin/tests/private-names.local" || FAILED=1
[ "$FAILED" = 0 ] && echo "public-names: clean"
exit "$FAILED"
