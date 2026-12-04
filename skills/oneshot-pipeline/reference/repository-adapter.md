# Repository and runtime adapter

Read at Phase 0. Resolve settings from explicit user instructions, repository AGENTS.md/CLAUDE.md, and actual repository configuration. Record them in a run-context file before dispatch. Never assume another repository's layout or policies. When `repository-adapter.local.md` exists beside this file (gitignored, per machine), read it too: its bindings for this machine's organisations and tools fill in the settings below.

| Setting | Resolution |
|---|---|
| Repository, base branch, worktree root | Inspect target repository and remote HEAD. Create the worktree with ~/.claude/bin/wt-create <branch> --base <ref>: it uses the sibling <repo>-worktrees/ directory, links ../solution and node_modules when the Makefile needs them, copies gitignored env files runs the repo's own .claude/worktree-setup.sh and git config wt.setup when present, and links the main checkout's node_modules when the lockfile matches. |
| Source/package roots and exclusions | Inspect tracked paths and workspace configuration, including generated/vendor exclusions. |
| UI roots and design system | Tracked paths holding screens, components, styles and templates, plus the design system or component library they use. Used by the frontend-design pre-triage and named as the brief when it is on. |
| Domain risks | Read applicable security, persistence, compatibility and deployment rules. |
| Verification gates | Derive exact commands from CI. Include independent packages, type checks, browser tests and build gates where applicable. |
| Review completion | Required checks, reviewers and approvals for the current head. Never silently exclude a required gate. |
| Review scopes | Lite: one independent correctness/testing review. Full: that review plus an independent security/architecture review focused on named risks. Use available review skills or brief fresh agents directly with the Finding contract. |
| Runtime tools/models | Use available tools and model mappings; otherwise inherit. Use native agent status/results rather than assuming transcript locations. |
| Durable artifacts | Default: docs/superpowers/reviews/<slug>/ in the worktree; ledger and per-pass metrics contain summaries and source references, never private transcripts or customer data. |
| Scoped verification | verify-diff supports TypeScript/JavaScript projects using tsc, oxlint or eslint (picked from the repo config) and vitest; it prints what the push gate still owns. Other toolchains use equivalent scoped commands from CI. |
| GitHub integration | Resolve owner/name from the current checkout or --repo. ci-wait, pr-threads and pr-thread-close work through authenticated gh. |
| Optional bot protocol | review-wait returns on any APPROVED/CHANGES_REQUESTED review by the AI reviewer on the current head; it finds the reviewer from an ai-review: marker, or AI_REVIEW_BOT forces a login. review-wait exits 4 when threads from any reviewer appear before the bot decides; thread-watch waits for threads from any reviewer on one or more PRs. audit-wait --trigger posts one /ai-review comment when a close had no push. Use native review APIs when these protocols are absent. |
| Wave trigger | A value per GitHub owner (organisation): `in-session` (default; today's watchers and 30-minute heartbeat) or `external` (something outside the session sends "run `shepherd-wave` for <pr>"; no watchers; 60-minute heartbeat running `shepherd-wave` once). Draft PRs are always `in-session`. Set per-machine values in `repository-adapter.local.md`. |
| Optional pre-PR review | Zero or more review skills that run the repository's gating AI review bot locally and post nothing, invoked by name. Each entry names the skill, the repositories it covers, when it resolves (the plugin or CLI it needs), the arguments to pass (worktree, base ref, intent, output path), how its severities map to the Finding contract, and any of its steps a run skips. Phase 8 runs every one that resolves as its last step before the push (`phases-7-9-review-gates-pr.md` §8b); otherwise it is skipped and recorded. Keep organisation-specific skills in `repository-adapter.local.md`. |
| Review-rules locations | Where the gating review bot's ruleset lives, per repository: e.g. the review bot's plugin `rules/` directory or a rules repository, resolved to a readable path on this machine. Searched with the repository's agent docs before any "no rule says this" rejection (`review-policy.md` § Record value) and by the spec security lens for outbound data exposure (`phases-0-5-setup-to-plan.md` §3). None resolves: record `review_rules=none` and search the agent docs only. Keep organisation-specific paths in `repository-adapter.local.md`. |
| Contract re-pin recipe | For a repository that consumes a package another PR in the set publishes (a `published` gate, SKILL.md § Multi-PR runs): the steps that move it to the released version, run once, after the release. 1. Merge the base branch first. 2. Restore the base branch's lockfile. 3. Set the exact pin to the released version. 4. Regenerate the lockfile without running scripts (for npm, `npm install --package-lock-only --ignore-scripts`). 5. Run the repository's generated-client step, if it has one. 6. Compile. Wait for the release with `wait-npm-release`, never the `latest` dist-tag. Record a repository's own commands in `repository-adapter.local.md`. |
| Optional hook | block-full-suite.sh applies only to repositories opting in with a .scoped-verification marker at their root. Registration is per user. |

Standing questions, where applicable:
1. Does every access-granting write revalidate its gating conditions in the appropriate transaction?
2. Which callers, public interfaces, documentation, infrastructure and workflows are coupled to the change?
3. Do meaningful tests cover stateful/concurrent invariants and adversarial inputs?
4. Are scope boundaries and follow-up work explicit?

Phase 10b's Workflow script needs a compatible runtime and the optional bot protocol. Otherwise use controller-driven Phase 10 with native CI/review APIs. Tool availability never grants authority to send messages or merge.

## Shared contract

Invocation authorizes the one branch push/PR described by this pipeline. Never merge without separate authorization. Setup does not imply deploy authority. Keep blocking command/wait calls at most 300 seconds; use bounded asynchronous continuation for longer work. Record unavailable required gates as blocked, never as passed.
