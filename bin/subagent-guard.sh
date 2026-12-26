#!/bin/bash
# PreToolUse hook (Bash), subagents only: deny the command classes that have
# stalled unattended runs on a permission prompt nobody answers, or that have
# destroyed work. Each denial names the allowed alternative. The main session
# is untouched: it can answer its own prompts.
#
# Classes (see docs/superpowers/plans/2026-10-09-papercuts-enforcement.md):
#   delete outside scratch, any recursive delete (the ask rule prompts even in
#   scratch), multi-line/heredoc, inline interpreter code (python -c, bash -c),
#   git revert/stash/clean/reset --hard, raw git worktree add, any background
#   run, Bash readers (tail/cat/head/rg/...) on another session's scratchpad.
# git global options (-C, -c, --git-dir, ...) and wrappers (ctx-wire run,
# timeout, env, command, nohup, xargs, ...) are stripped before matching.
# Fails open: no command, no agent_id, or unparsable input → exit 0.

# This runs before every Bash call in every session, so the main session leaves without
# starting a program, and a subagent call starts two (jq, perl) however long the command is.
IFS= read -r -d '' INPUT
case "$INPUT" in *agent_id*) ;; *) exit 0 ;; esac
SEP=$'\x1f'
FIELDS=$(jq -r '[(.agent_id? // ""), (.tool_input.run_in_background? // false), (.session_id? // ""),
    (.tool_name? // ""), (.tool_input.timeout? // 0)] as $head
    | ($head | map(tostring | gsub("\u001f"; ""))) + [(.tool_input.command? // "") | tostring] | join("\u001f")' \
    <<< "$INPUT" 2>/dev/null)
[ -z "$FIELDS" ] && exit 0
IFS=$SEP read -r -d '' AGENT_ID BACKGROUND SESSION_ID TOOL TIMEOUT CMD <<< "$FIELDS"
CMD=${CMD%$'\n'}
[ -z "$AGENT_ID" ] && exit 0

set -f  # never glob-expand operands in the hook's own cwd

# Firing log: one JSONL record per denial, so a guard that has stopped firing can be found
# and retired on evidence. Never changes or delays the denial; GUARD_FIRE_LOG overrides the path.
# The rule is the message up to its first ( or :, which leaves out the offending operand.
fired() { # fired <rule text> <subagent: true|false>
    local log=${GUARD_FIRE_LOG:-$HOME/.claude/guard-firings.jsonl} rule=${1%%[(:]*}
    rule=${rule%"${rule##*[![:space:]]}"}
    [ -L "$log" ] && return 0
    ( umask 077; jq -nc --arg at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --arg guard subagent-guard --arg rule "${rule:0:60}" \
        --argjson subagent "$2" '{at: $at, guard: $guard, rule: $rule, subagent: $subagent}' >>"$log" ) 2>/dev/null
    return 0
}

deny() { fired "$1" true; printf '%s\n' "$1" >&2; exit 2; }

# A background command never wakes a subagent when it finishes: the agent idles
# "waiting for the notification" until the controller nudges it (three stalls
# on make compile / make update-contract in one run). Same for a pgrep wait-loop.
# Checked before the command: a Monitor can carry a ws source and no command.
# Register this hook for the Monitor tool too, or Monitor calls never reach it.
if [ "$BACKGROUND" = "true" ] || [ "$TOOL" = "Monitor" ]; then
    deny "Run commands in the FOREGROUND in subagents (set the Bash timeout up to 600000): a background run never wakes you when it ends, so you stall until the controller notices. If it needs longer than 10 minutes, narrow it or report to the controller."
fi
[ -z "$CMD" ] && exit 0
# The harness also auto-backgrounds a call that outlives the default 120 s timeout,
# with the same stall. Slow make targets must carry an explicit long timeout.
case "$CMD" in
    *"make "*compile*|*"make "*lint*|*"make "*unit-tests*|*"make "*install*|*"make "*update-contract*)
        if [ "${TIMEOUT%%.*}" -lt 300000 ] 2>/dev/null; then
            deny "Slow make targets need an explicit Bash timeout of 600000 in subagents: without it the harness backgrounds the call at 120 s and you never get its result. Re-run with timeout: 600000."
        fi ;;
esac
case "$CMD" in
    *until*pgrep*|*while*pgrep*)
        deny "No pgrep wait-loops in subagents: run the test in the foreground instead of waiting on another run." ;;
esac

case "$CMD" in
    *$'\n'*|*'<<'*)
        deny "No multi-line bash or heredocs in subagents: it prompts and nobody answers. Write file content with the Write tool; run one command per Bash call." ;;
esac

# Inside quoted strings, replace separators and shell metacharacters with '_'
# so `rg "rm -rf"` is text, not a command, while quoted operands keep their path.
# One left-to-right pass over both quote styles, so an apostrophe inside "…" (or a
# double quote inside '…') cannot unpair the other style and hide a later command.
# shellcheck disable=SC2016  # perl code, not shell expansions
QUOTED_TEXT='s/"([^"]*)"|\x27([^\x27]*)\x27/ defined $1 ? "\"" . ($1 =~ s{[;|&\s\$()`{}\x27]}{_}gr) . "\"" : "\x27" . ($2 =~ s{[;|&\s\$()`{}"]}{_}gr) . "\x27" /ge'

scratch_path() { # 0 when the operand is under a scratch root
    case "$1" in
        /tmp/*|/private/tmp/*|*/scratchpad/*|"\$TMPDIR"*|"\${TMPDIR}"*) return 0 ;;
    esac
    if [ -n "$TMPDIR" ]; then
        case "$1" in "$TMPDIR"*) return 0 ;; esac
    fi
    return 1
}

unquote() { tok=${tok//\'/}; tok=${tok//\"/}; } # strips both quote characters from $tok

# Prefix patterns, tried in this order until the segment stops changing.
RE_SPACE='^[[:space:]]+'
RE_BRACE='^[{!][[:space:]]+'
RE_ASSIGN='^[A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+'
RE_CTXWIRE='^ctx-wire[[:space:]]+run[[:space:]]+'
RE_WRAPPER='^(time|nice|sudo|command|exec|nohup|env)[[:space:]]+'
RE_TIMEOUT='^timeout([[:space:]]+-[^[:space:]]+)*[[:space:]]+[0-9]+[smhd]?[[:space:]]+'
RE_XARGS='^xargs([[:space:]]+-[^[:space:]]+)*[[:space:]]+'
RE_PATHED='^(\\|/[^[:space:]]*/)(rm|rmdir|unlink|find|git|python[0-9.]*|node|perl|bash|sh|zsh)([[:space:]]|$)'
RE_GIT_PAIR='^git[[:space:]]+(-C|-c)[[:space:]]+[^[:space:]]+[[:space:]]+'
RE_GIT_FLAG='^git[[:space:]]+(--git-dir=[^[:space:]]+|--work-tree=[^[:space:]]+|--no-pager|-P)[[:space:]]+'
RE_INLINE_CODE='^(python[0-9.]*([[:space:]]+-[A-Za-z]+)*[[:space:]]+-c|node[[:space:]]+-[ep]|perl[[:space:]]+-[a-zA-Z]*e|(bash|sh|zsh)([[:space:]]+-[A-Za-z]+)*[[:space:]]+-c)([[:space:]]|$)'

drop_prefix() { [[ $seg =~ $1 ]] && seg=${seg:${#BASH_REMATCH[0]}}; } # edits $seg in place

strip_wrappers() { # edits $seg: env assignments, ctx-wire run, timeout N, command, exec, env, nohup, time, nice, sudo, xargs, leading { or !
    local prev=""
    while [ "$seg" != "$prev" ]; do
        prev="$seg"
        drop_prefix "$RE_SPACE"
        drop_prefix "$RE_BRACE"
        drop_prefix "$RE_ASSIGN"
        drop_prefix "$RE_CTXWIRE"
        drop_prefix "$RE_WRAPPER"
        drop_prefix "$RE_TIMEOUT"
        [[ $seg =~ $RE_XARGS ]] && seg="xargs ${seg:${#BASH_REMATCH[0]}}"
        [[ $seg =~ $RE_PATHED ]] && seg="${BASH_REMATCH[2]}${BASH_REMATCH[3]}${seg:${#BASH_REMATCH[0]}}"
    done
}

strip_git_globals() { # edits $seg: drop -C <p>, -c <k=v>, --git-dir=…, --work-tree=…, --no-pager, -P after "git"
    local prev=""
    while [ "$seg" != "$prev" ]; do
        prev="$seg"
        [[ $seg =~ $RE_GIT_PAIR ]] && seg="git ${seg:${#BASH_REMATCH[0]}}"
        [[ $seg =~ $RE_GIT_FLAG ]] && seg="git ${seg:${#BASH_REMATCH[0]}}"
    done
}

check_segment() {
    local seg="$1" tok rest
    strip_wrappers
    case "$seg" in
        tail|tail\ *|cat|cat\ *|head|head\ *|less|less\ *|more|more\ *|rg|rg\ *|grep|grep\ *|egrep\ *|fgrep\ *|wc\ *|sed\ *|awk\ *)
            if [ -n "$SESSION_ID" ]; then
                for tok in $seg; do
                    unquote
                    case "$tok" in
                        /private/tmp/claude-*/*|/tmp/claude-*/*)
                            case "$tok" in */"$SESSION_ID"/*) ;; *)
                                deny "Do not read another session's scratchpad ($tok): the permission prompt it triggers is never answered and you stall. Print the output directly in the command that produced it, or write it inside your worktree and read it from there. (Only Bash readers are checked; own-vs-other is decided by session id.)" ;;
                            esac ;;
                    esac
                done
            fi ;;
    esac
    case "$seg" in
        xargs\ rm|xargs\ rm\ *|xargs\ rmdir\ *|xargs\ unlink\ *)
            deny "Subagents cannot pipe into rm (operands unknown). Report the paths to the controller; it deletes." ;;
        rm|rm\ *|rmdir|rmdir\ *|unlink\ *)
            for tok in $seg; do
                case "$tok" in
                    rm|rmdir|unlink|--) continue ;;
                    --recursive|-r*|-R*|-[!-]*r*|-[!-]*R*)
                        deny "Recursive deletes prompt even in scratch (the rm -r ask rule), and nobody answers a subagent's prompt. Leave the directory (scratch is disposable) or report it to the controller. Offending: $tok" ;;
                    -*) continue ;;
                esac
                unquote
                scratch_path "$tok" || deny "Subagents cannot delete outside scratch paths (/tmp, /private/tmp, scratchpad). Report the path to the controller; it deletes. Single-file scratch deletes are allowed. Offending: $tok"
            done ;;
        find\ *)
            case "$seg" in
                *" -delete"*|*" -exec rm"*|*" -execdir rm"*|*" -ok rm"*)
                    deny "Subagents cannot delete (find -delete / -exec rm). Report the paths to the controller; it deletes." ;;
            esac ;;
        git\ *)
            strip_git_globals
            rest=${seg#git }
            case "$rest" in
                checkout\ *)
                    case " $rest " in
                        *" -- "*|*" . "*) deny "Subagents never revert with git (checkout --, restore, stash, clean, reset --hard). Undo with the Edit tool, or report to the controller." ;;
                    esac ;;
                restore|restore\ *|clean|clean\ *)
                    deny "Subagents never revert with git (checkout --, restore, stash, clean, reset --hard). Undo with the Edit tool, or report to the controller." ;;
                stash|stash\ *)
                    case "$rest" in stash\ list*|stash\ show*) ;; *)
                        deny "Subagents never revert with git (checkout --, restore, stash, clean, reset --hard). Undo with the Edit tool, or report to the controller." ;;
                    esac ;;
                reset\ *)
                    case " $rest " in *" --hard "*)
                        deny "Subagents never revert with git (checkout --, restore, stash, clean, reset --hard). Undo with the Edit tool, or report to the controller." ;;
                    esac ;;
                switch\ *)
                    case " $rest " in *" --discard-changes "*|*" -f "*|*" --force "*)
                        deny "Subagents never revert with git (checkout --, restore, stash, clean, reset --hard). Undo with the Edit tool, or report to the controller." ;;
                    esac ;;
                worktree\ add*)
                    deny "Create worktrees with ~/.claude/bin/wt-create <branch> [--base <ref>] so the location and setup are right (never under /tmp)." ;;
            esac ;;
    esac
    if [[ $seg =~ $RE_INLINE_CODE ]]; then
        deny "No inline interpreter code (python -c, node -e, perl -e, bash -c): shell quoting corrupts it. Write a script into the scratchpad with Write and run \`python3 -I <path>\` (or node <path>, bash <path>)."
    fi
}

# Split on command separators, substitutions and compound keywords, then check each piece.
while IFS= read -r segment; do
    [ -z "$segment" ] && continue
    check_segment "$segment"
done < <(perl -pe "$QUOTED_TEXT;"' s/&&|\|\||;|\||\$\(|`|\(|\)|(^|\s)(then|do|else|elif|fi|done)(\s|$)/\n/g' <<< "$CMD")
exit 0
