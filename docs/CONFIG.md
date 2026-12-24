# Configuration reference (`board/config.json`)

Every project KeepDAG drives has one settings file, `board/config.json`, committed in the
project. This page lists every key the code reads, with its type and its default **as the code
has it**, and says what it does. Where [devloop/README.md](../devloop/README.md) explains a key in
depth, the row links there instead of repeating it.

A complete, realistic example: [templates/project-config.example.json](../templates/project-config.example.json).
`actl init` writes a minimal starting file; copy what you need from the example on top of it.

`tests/test_project_config.py` (`ConfigDocCoversSchema`) fails when a key the schema knows is
missing from this page, and checks that the example passes the checks below.

## How the file is checked

| Command | What it checks |
| --- | --- |
| `actl check` (also run before every other `actl` command except `version`, `accounts`, `doctor`, `migrate`, `init`) | `config_version` equals this checkout's (2) and every key below that has a type has that type (`scripts/project_config.py check`). Exit 2 names the key, the expected type and the value. |
| `actl doctor` | The same rows plus: `devloop.release` set, `devloop.notify` set (warning), unknown top-level keys (warning, "possibly retired"), every `devloop.*` value range (it loads the settings the way the loop does), every `devloop.agents` command can start on this machine, the sandbox program, the context limits each agent CLI gets, the availability probe, the pool's remote, and test files outside the configured test roots. |
| `actl doctor --rehearse` | Runs `tests.preflight` and one test per layer in a fresh worktree. See [Rehearsal](../devloop/README.md#rehearsal-actl-doctor---rehearse). |
| `actl migrate` | Rewrites a version-1 file (no `config_version`) to version 2. |

Rules that hold for every key:

- A missing key takes the default below, silently.
- A wrong type is refused (`actl check`, exit 2), and every `devloop.*` command refuses to start.
- An unknown **top-level** key is accepted by `actl check` and reported once by `actl doctor`;
  unknown nested keys are not reported.
- Types: *int* is a whole number (not `true`/`false`); *number* is an int or a decimal; a type
  ending in `?` also allows `null`.

## Top level

| Key | Type | Default | Required | What it does |
| --- | --- | --- | --- | --- |
| `config_version` | int | none | yes | The file's format version. `actl init` writes `2`; a missing value means 1, which every command except `migrate` refuses. |
| `hard_block` | object | `{"paths": [], "dirs": [], "patterns": []}` | no | Changes that stop before merging until the user approves them. See [hard_block](#hard_block). |
| `tests` | object | `{"adapter": "unittest"}` | no | How the project's tests run. See [tests](#tests). |
| `devloop` | object | see [devloop](#devloop) | yes (for `devloop.release`) | How the loop runs this project. |
| `board` | object | none | no | Dashboard settings for a reverse proxy. See [board](#board). |
| `reports_dir` | string | `"reports"` | no | Folder (relative to the project root) under which `actl test` keeps a test command's output when the caller gives no `KEEPDAG_TEST_OUT`. |
| `environment_fail_fast_threshold` | int | `8` | no | Built-in unittest adapter, single-process `full`: this many failures in a row with the same message shape end the run early as "environment suspect" (exit 86). |

Example:

```json
{"config_version": 2, "reports_dir": "reports"}
```

## hard_block

A ticket whose own change (not what it merged in from main) touches these stops before merging,
with a decision page listing every hit; the main session approves that exact change with
`actl tickets approve N --page P --reason "…"`. The opener also sees the list. Keep it short:
every hit costs the user an approval. Details:
[Project settings](../devloop/README.md#project-settings-boardconfigjson-key-devloop).

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `hard_block.paths` | list of strings | `[]` | A changed file matches when it equals an entry or lies under it (`"deploy"` and `"deploy/"` both cover `deploy/x.sh`). |
| `hard_block.patterns` | list of strings | `[]` | Python regular expressions searched in every **added** line of the change. An entry that is not a valid regular expression is skipped without a message. |
| `hard_block.dirs` | list | `[]` | **Not read by the loop.** Kept for old files; `actl doctor` warns when it is not empty. Put folders inside the repository in `paths`. |

Example:

```json
"hard_block": {"paths": ["docs/DECISIONS.md", "scripts/release.sh", "deploy/"],
               "patterns": ["prod\\.example\\.com", "\\b5432\\b"]}
```

## tests

devloop runs tests only through the test interface (`scripts/testiface.py`, `actl test
<command>`). Each command is a shell string in `tests.<command>`; when it is absent or null the
built-in one runs. The command contract (exit codes, `result.json`) is in the docstring of
`scripts/testiface.py`; the guide is [Test interface](../devloop/README.md#test-interface-tests).

### Commands

| Key | Type | Default (built-in) | Who runs it | What it does |
| --- | --- | --- | --- | --- |
| `tests.preflight` | string? | exit 0 (nothing checked) | the regression, the rehearsal | Can this machine run tests at all? Exit 86 = environment problem, not a red. |
| `tests.quick` | string? | exit 0 (nothing checked) | the regression, between preflight and full | Optional fast subset; a red quick ends the regression before `full`. |
| `tests.run` | string? | the adapter's `run` (see `tests.adapter`) | issuer, regression reruns, rehearsal | Runs the test ids given as arguments. |
| `tests.full` | string? | the adapter's `full` | the regression | The whole suite. |
| `tests.select` | string? | `adapter-unittest.py select` | the issuer | Maps changed files (stdin) to test ids (stdout, or `unmapped <path>`; exit 3 when none). Required for pre-merge unit tests, affected tests, and selected run when the built-in adapter does not cover the project's tests. |
| `tests.loadable` | string? | `adapter-unittest.py loadable` for the unittest adapter, none for others | the issuer | Optional: which test ids each test file (stdin) loads. |
| `tests.regression` | string? | `scripts/verify.py` (not present in this checkout) | nothing in the loop; only `actl test regression` | Left from an older design; do not set it. |

Example:

```json
"tests": {"preflight": "sh scripts/keepdag-tests.sh preflight", "run": "sh scripts/keepdag-tests.sh run",
          "full": "sh scripts/keepdag-tests.sh full"}
```

A starting point for such a script: [templates/project-tests.example.sh](../templates/project-tests.example.sh).

### Adapter and test files

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `tests.adapter` | string? | `"unittest"` (absent or null) | Picks the built-in `run` / `full`: `"unittest"` or `"junit"`. Any other value with `run` or `full` not declared: exit 2. For any other runner, declare `tests.run` / `tests.full` with `scripts/adapter-command.py` (the whole suite as one id, `all`). See [Built-in adapters](../devloop/README.md#built-in-adapters-testsadapter). |
| `tests.roots` | list | `[]` | Where tests live when they do not follow the usual names: folders or globs (`"e2e/**/*.e2e.mjs"`). Decides which files a verifier may write and the fixer may not change. See [Test files](../devloop/README.md#test-files). |
| `tests.parallel` | int? | null = no cap | Built-in unittest adapter: at most this many processes for `full`. Must be >= 1. |
| `tests.shard_stall_seconds` | int? | `600` (null = off) | Built-in unittest adapter: a `full` shard whose log has not grown for this long is stopped with its stacks and counts as one error row. |
| `tests.timeout_seconds` | object | `{}` | Per command: `{"preflight": 60, "quick": 600, "select": 60, "run": 1800, "full": 3600, "regression": 2700}` are the defaults used for a missing entry. A caller's smaller `KEEPDAG_TEST_TIMEOUT` wins. See [Timeouts and stopping](../devloop/README.md#timeouts-and-stopping). |
| `tests.timeout_grace_seconds` | int | `10` (0-60; larger counts as 60) | Seconds between SIGTERM and SIGKILL when a command runs out of time. |

### Where test settings are read from (#76)

Every `tests.*` key is read from the project's config: `board/config.json` in the main checkout
(`KEEPDAG_ROOT`), the file the controller and the issuers load. A ticket worktree or an integration
branch `int/gN` carries its own copy of the file, as old as the branch; that copy is never read for a
test run. So a limit raised on main reaches the tickets of a group that is already running, at its
next test run, without merging main into `int/gN`.

The keys come in two kinds. The rule: a key is **operational** when the same tree gives the same
rows under any value of it, only sooner, later or cut short; it is **descriptive** when it names the
tree's files, folders, test ids or commands.

| Key | Kind | What the run gets |
| --- | --- | --- |
| `tests.timeout_seconds.<command>`, `tests.timeout_grace_seconds` | operational | The main checkout's value. The limit testiface enforces reaches the command as `KEEPDAG_TEST_TIMEOUT`. |
| `tests.parallel`, `tests.shard_stall_seconds`, `environment_fail_fast_threshold` | operational | The main checkout's value (the built-in unittest adapter reads it from `$KEEPDAG_ROOT/board/config.json`). |
| `devloop.*` | operational | The main checkout's value, read by the controller and the issuers. |
| `tests.<command>`, `tests.adapter`, `tests.roots`, `tests.unittest.*`, `tests.junit.*`, `tests.helpers`, `tests.guide` | descriptive | The main checkout's value. The files they name (test modules, the scripts a command calls, the guide's text) come from the tree under test, so a test module a branch adds under an existing root is selected and run on that branch. |

A project's own test command (`tests.run`, `tests.full`, ...) runs with cwd = the tree under test.
It takes its time limit from `KEEPDAG_TEST_TIMEOUT` and any other setting from
`$KEEPDAG_ROOT/board/config.json`. A command that reads `board/config.json` next to itself or in
`$KEEPDAG_CODE_ROOT` reads the branch's copy, which may be older than main. When that copy
disagrees with the main checkout on an operational key, the command's log gets one line
`testiface: the project's board/config.json (KEEPDAG_ROOT ...) is in force, not the one in the tree
under test (...): <key> <value> (the tree's: <value>); ...`.

`actl doctor` prints one info row per open group whose integration branch's `board/config.json`
differs from the main checkout's in an operational key (the first four keys, then how many more),
saying that the main checkout's value is the one in force.

### Test tooling for agents (#72)

What the case writer (verifier) and the worker are told about the project's own test tooling, so
they do not re-learn it by reading whole files on every ticket. Both are optional; KeepDAG only
reads the files, their content is the project's. The verifier still takes what to test from the
ticket alone.

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `tests.helpers` | list | `[]` | Test helper files, as paths relative to the repository root (a folder takes every file under it) or globs (`*` stays in one folder, `**` spans folders, as in `tests.roots`). The code map (`devloop.code_map`) lists them in a section at its end, also inside a test root and when they are named like test files: for a Python file its public top-level functions and classes, and each class's public methods, with their signatures (defaults shown compactly, no annotations) and the first line of their docstrings. A file that is not Python, larger than 1 MB, or that does not parse is one line with its path and size. Caps: 40 entries per file (then a "... N more" line), 12000 characters for the whole section (the files that do not fit are named on its last line). Every other test file stays unlisted. `actl doctor`: an entry outside the repository is an error, one matching no tracked file a warning. |
| `tests.guide` | string? | null = none | A file, relative to the repository root, on how tests are written in this project (which helpers to use, how a case is laid out, how to run one). Its text becomes the section "How tests are written in this project" of the verifier's and the worker's prompts, read from the agent's own worktree (so it must be committed); a guide over 8000 characters is cut there with a line naming the file for the rest. A missing or empty file gives no section; a path outside the repository (absolute, `~/`, `../`, or a symlink leading out) is refused and gives no section. `actl doctor`: outside the repository is an error; missing, not committed, empty or over 8000 characters a warning. |

Example:

```json
"tests": {"roots": ["tests"],
          "helpers": ["tests/harness.py", "tests/support/*.py"],
          "guide": "docs/TESTING.md"}
```

### `tests.unittest` (built-in unittest adapter)

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `tests.unittest` | object | `{}` | The adapter's settings. |
| `tests.unittest.roots` | list | `["tests"]` | Discovery start folders. Only files matching the pattern count as test files. |
| `tests.unittest.pattern` | string | `"test_*.py"` | Discovery file pattern. |
| `tests.unittest.base` | list | `[]` | Ids of a quick base set: `select --mode base`, the rehearsal's default layer, and `devloop.base_tests` when that is null. |
| `tests.unittest.map` | list | `[]` | `select` rules, first match wins: `[{"match": "<fnmatch of a changed path>", "ids": [...]}]`. A changed file no rule and no test file covers is "unmapped". |
| `tests.unittest.serial` | list | `[]` | Test modules that run one at a time after the parallel part of `full`. |

Example:

```json
"tests": {"adapter": "unittest",
          "unittest": {"roots": ["tests"], "base": ["test_smoke"],
                       "map": [{"match": "src/billing/*", "ids": ["test_billing"]}]}}
```

### `tests.junit` (built-in junit adapter)

| Key | Type | Default | Required with `"adapter": "junit"` | What it does |
| --- | --- | --- | --- | --- |
| `tests.junit.files` | list | none | yes | Globs of the test files, relative to the code root. |
| `tests.junit.command` | string | none | yes | Run once per file with `KEEPDAG_JUNIT_FILE` and `KEEPDAG_JUNIT_XML` set. |
| `tests.junit.report` | string? | null | no | Fixed report path when the runner always writes there. |

Example (node:test):

```json
"tests": {"adapter": "junit", "junit": {"files": ["test/**/*.test.mjs"],
  "command": "node --test --test-reporter=junit --test-reporter-destination=\"$KEEPDAG_JUNIT_XML\" \"$KEEPDAG_JUNIT_FILE\""}}
```

## devloop

The one list of these keys, their types and defaults is `KEYS` in `devloop/core/config.py`; the
schema check reads it from there, so this section and the code are checked against each other by
the test named at the top. Only `devloop.release` is required.

### Release and branches

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `devloop.release` | string | none | **Required.** Shell command run once per landing in a throwaway checkout of the landed commit. Use `"true"` when there is nothing to ship. A run of the same sha after a failed one gets `DEVLOOP_RELEASE_RESUME` (the stage it failed at) and `DEVLOOP_RELEASE_DONE` (the stages before it); the command decides what to skip, see [Resuming](../devloop/README.md#resuming-89). Contract: [Release contract](../devloop/README.md#release-contract). |
| `devloop.release_timeout_seconds` | number | `3600` | Time limit of the release command. |
| `devloop.release_stages` | list? | null | Stable phase only: `[{"name", "command", "check", "rollback"?}]` (unique non-empty names) run in order instead of `devloop.release`, within `release_timeout_seconds`; a failed check runs that stage's rollback and stops, a failed command stops without one; never retried. See [Staged release](../devloop/README.md#staged-release-devlooprelease_stages-48). |
| `devloop.main_branch` | string | `"main"` | The branch the controller fast-forwards. (The top-level `main_branch` is not read; see [Keys typed but not read](#keys-typed-but-not-read).) |
| `devloop.remote` | string? | `"origin"` | Remote main is pushed to after a landing, when the repository has it; null = never push. |
| `devloop.worktree_setup` | string? | null | Shell command run in every new worktree devloop makes (tickets, cases, red check, regression, fixer, release), cwd = the worktree, `KEEPDAG_ROOT` = the project. Install dependencies here, keyed on the worktree's own lockfile. A failure is an environment problem (an `env` page), never a red. Stopped after 600 s. |
| `devloop.preview_command` | string? | null | For a group with a `verify: "manual"` ticket: run (60 s limit) at the verified sha; what it prints (URL or path) goes on the manual-check page. |
| `devloop.no_reverify_paths` | list | `["memory/", "docs/DECISIONS.md", "docs/HANDOFF.md"]` | When main moved after verification only in these paths, the group lands without a second regression, also when that merge conflicted there and was resolved by the merge step or by hand. `[]` = off. |

Example:

```json
"devloop": {"release": "sh scripts/release.sh", "remote": "origin",
            "worktree_setup": "[ ! -f requirements.txt ] || python3 -m pip install -q -r requirements.txt"}
```

### Phase

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `devloop.phase` | string | `"iterate"` | Starting phase: `"explore"`, `"iterate"` or `"stable"`. Once `actl phase set` has been used, the pool's record wins over this key. |

What each phase runs today (from `devloop/core/phase.py`):

- `explore`: no verifier, no reviewer, no regression, no fixer, no memory consolidation; a group
  lands without a regression and its release is held.
- `iterate`: the full loop.
- `stable`: `iterate` plus the reviewer on every ticket, agents sandboxed (`"auto"`) when
  `devloop.sandbox` is unset, and `devloop.release_stages` run when it is set. No landing gate,
  flaky gate or daily spend cap ([#48](https://github.com/sai99claw/keepdag/issues/48)): see
  Project phase in the README for what covers each.

See [Project phase](../devloop/README.md#project-phase).

### Agents and roles

Roles: `creator` (the opener), `worker`, `worker_simple`, `verifier`, `verifier_simple`,
`reviewer`, `fixer`, `merger` (resolves a conflict merging main into an integration branch, or reviews a test line both sides changed alike, #67),
`consolidator`, `consolidator_peer`. Like every role, `merger` runs the shared chain unless
`devloop.agents.merger` gives it its own.

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `devloop.agents` | object | `{"default": [<one claude command on opus>]}` | Agent chains. `default` is the shared chain every role runs; `devloop.agents.<role>` gives one role its own chain, run exactly as written. |
| `devloop.agents.default` | chain | one claude command, `--model opus` | A command (list of strings), or a list of commands, `{"rotate": [...]}` tiers and accounts entries `{"accounts": ["claude/*", ...], "model": ..., "effort": ...}`. Every command must name its model. See [When a new model comes out](../devloop/README.md#when-a-new-model-comes-out). |
| `devloop.roles` | object | creator `xhigh`, every other role `medium`; `worker_simple` and `verifier_simple` `"model": "sonnet"` | Per role: `{"effort": "low"\|"medium"\|"high"\|"xhigh"\|"max"}`, plus `"model"` (or null) for the two simple roles. Shapes the shared chain only. |
| `devloop.revise_effort` | string? | `"medium"` | Effort of the opener when it revises a ticket (`actl new --revise`); null = the chain's own. |
| `devloop.model_tiers` | list | `["fable", "opus", "sonnet", "haiku"]` | Model ladder, highest first: a run's subagents get the model one below its own. |
| `devloop.delegate_reading` | list | every role | Roles whose runs may hand bulk reading to subagents. `[]` = off. |
| `devloop.delegate_model` | string? | null | Subagents' model for every run; null = one tier down on `model_tiers`. |
| `devloop.large_read_bytes` | int? | `20000` | A claude agent's `Read` without offset/limit, or bare `cat`, of a larger file is denied by a hook in the run's `--settings`, with a reason pointing to `grep -n` and a helper subagent; denials go to `agent-<n>.hook.jsonl` in the run dir. null or `0` = off. See [Context limits](../devloop/README.md#context-limits-devlooplarge_read_bytes-devloopbash_max_output-71). |
| `devloop.bash_max_output` | int? | `15000` | Characters of command output an agent keeps: claude `BASH_MAX_OUTPUT_LENGTH`, codex `-c tool_output_token_limit=<value // 4>`; agy has no such setting. null or `0` = each CLI's own limit. |
| `devloop.prompt_limits` | object | `{}` (built in: `agy` 122880) | Command name -> the largest prompt, in bytes, it can take. A command whose prompt (any role) is larger is not started: the chain falls through to the next command (outcome `prompt too large`, not the agent's failure); when no command can take it the run ends with a problem naming the size and each limit. A name is an account id (`agy/a1`), a command's `argv[0]`, a program or an account's CLI (`agy`); null = no limit. Adds to or overrides the built-in limits. When no command can take it (any role), the run is handled like a prompt over `devloop.prompt_max_bytes` (D-147). |
| `devloop.prompt_max_bytes` | int? | `307200` | D-147: the size, in bytes, above which a prompt of any role is abnormal. Measured once before the run's first command starts: no agent starts, the round is not counted, nothing is retried, and one decision page for the main session (audience `main`) names the role, the ticket or group, the size, this threshold, the five largest `## ` sections and the prompt file. The default is about twice the largest prompt realistic inputs give (a 12-member group's fixer, ~150 KB) and a third of #82's 954 KB merger prompt. null = off (only `devloop.prompt_limits` applies). |
| `devloop.agy_efforts` | object | `{}` | agy model -> the highest effort it offers. |
| `devloop.agy_chrome_shim` | string? | null | Absolute path of the Chrome program agy accounts wrap. |
| `devloop.accounts_dir` | string? | null = the machine-wide registry (`actl accounts list` prints where) | The accounts registry folder: an absolute path or `~/...`, outside every repository. `KEEPDAG_ACCOUNTS_DIR` overrides it. |
| `devloop.availability` | string? | null | Shell command that prints, as JSON, which accounts or commands are usable; asked before a chain is picked. |
| `devloop.availability_ttl_seconds` | number | `300` | How long one availability answer is reused. |
| `devloop.login_reprobe_seconds` | number? | `60` | A run whose CLI says its login failed waits this long, then re-probes once: `devloop.availability`, run uncached, when a row names the account (`"usable": true, "state": "ok"` = transient), else the same command runs once more. A transient failure is not parked or paged; a second login failure is. null = parked and paged at once. |
| `devloop.quota_retry_seconds` | int | `1800` | Wait after a usage-limit hit whose message names no reset time. |
| `devloop.no_credit_recheck_hours` | number | `6` | A command whose credit ran out is skipped this long, then tried again. |
| `devloop.handoff_wait_minutes` | number? | `30` | When every command of a chain is parked longer than this, the issuer hands its ticket off instead of waiting; null = wait. |
| `devloop.prices` | object? | null | Model -> `{"input", "cached_input", "output"}` US dollars per million tokens, for codex cost rows. |
| `devloop.unlimited_tokens` | bool | `false` | Memory consolidation as a two-model discussion (adds `consolidator_peer`). |

Example (a small account chain: two claude accounts that take turns, then a codex account whose
registry file gives its model):

```json
"devloop": {
  "agents": {"default": [{"accounts": ["claude/main", "claude/backup", "codex/c1"],
                          "model": {"claude": "opus"}}]},
  "roles": {"creator": {"effort": "xhigh"}, "worker": {"effort": "high"},
            "worker_simple": {"model": "sonnet"}}
}
```

Accounts of the same priority take turns; a higher priority number runs only when every account
before it is out of quota or parked. In depth:
[Shared chain and role settings](../devloop/README.md#shared-chain-and-role-settings-d-116) and
[Accounts and keys](../devloop/README.md#accounts-and-keys).

### Scheduling and limits

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `devloop.max_parallel` | int | `2` | Tickets running at once in this project (>= 1). |
| `devloop.aggressive_parallel` | bool | `false` | D-145 (#66's key, renamed). `false` (sequential): a group's tickets start only once every group before it in the chain is landed or cancelled (finished, its regression green, landed), so its integration branch starts from a main that holds them; parallelism below `max_parallel` is accepted for stability. `true` (aggressive parallel): later groups start their tickets early, every open group at once sharing `max_parallel`; regression and landing still follow the chain. The chain's order comes from its edges only, whichever the setting (D-144). Read again every controller tick. Switching from `true` back to `false` while a later group has started blocks the controller until the chain is repaired (D-146, see "Repairing a project" in devloop/README.md). No phase changes it. |
| `devloop.groups_in_parallel` | bool | - | The old name of `devloop.aggressive_parallel` (D-145), still read when the new key is absent; `actl doctor` warns to rename it; both set with different values is a config error. A file that sets neither is sequential. |
| `devloop.merge_tests_clean` | bool | `true` | #74: every merge of main into an integration branch is handed to the regression only after each merged ticket of the group passed its own tests on the merged result (its acceptance cases and the unit tests its pre-merge gate ran; a test red on the group head before the merge does not count). A merge the merger made is always gated so. `true`: a clean merge too - the controller then leaves main to the merge step (a fix round that is not counted when the merge is clean and green, or, for the open group whose tickets start next with `aggressive_parallel` false, the merge before them) instead of committing it in its tick. `false`: a clean merge is committed as git made it (the behaviour before #74). Not applied to an open group while groups run in parallel (it keeps following main as before), to a group with no merged ticket, or in a phase without a fixer. |
| `devloop.max_rounds` | int | `3` | Worker rounds per ticket, and fix rounds per group. |
| `devloop.agent_timeout_seconds` | number | `3600` | One agent run. |
| `devloop.issuer_timeout_seconds` | number | `10800` | One ticket, from claim to merge or stuck (slot and quota waits, and the test runs of free `unfinished` rounds a test limit cut, do not count). |
| `devloop.regression_timeout_seconds` | number | `10800` | One regression, and its wait for a slot. |
| `devloop.poll_seconds` | number | `10` | Controller tick (> 0). |
| `devloop.machine_slots` | int? | null = no limit | At most this many agent and test runs at once on the machine (shared by every project). |
| `devloop.max_test_runs` | int? | null = one per 8 GiB of memory, at least 1 | At most this many test runs at once on the machine (shared by every project), those agents start included. Needs `machine_slots`. |
| `devloop.heavy_tests` | list? | null = every run counts | Patterns (`fnmatch`) of the test ids that start a browser or an emulator. Set, only a run with one of them or of more than 20 ids counts for `max_test_runs`; short runs start at once. |
| `devloop.regression_exclusive` | bool | `false` | A regression takes the whole machine. Needs `machine_slots`. |
| `devloop.slot_wait_seconds` | int? | `3600` | Longest wait for a machine slot; null = no limit. |
| `devloop.min_free_memory_gib` | number? | `1` | Below this much free memory no new agent or regression starts; null = off. |
| `devloop.max_load_per_cpu` | number? | null = off | `core/host.pressure()` reports pressure when load1 / cpus is above this; null = no load check. Memory pressure uses `min_free_memory_gib`. Set, a regression and a non-nested test run wait for calm first, and a red regression stage that ended under pressure waits for calm before its second look (devloop/README.md "Host pressure", #89). |
| `devloop.host_sample_seconds` | int? | `60` | Machine samples for the dashboard every N seconds; null = off. |
| `devloop.max_unmeasured_red_checks` | int | `2` | Red checks in a row that could not run before the ticket stops as `env`. |
| `devloop.max_same_red_checks` | int | `2` | Same red-check rejection this many rounds in a row sends the ticket to the opener. |
| `devloop.max_unfinished_rounds` | int? | `2` | A case or unit run cut by the same test limit this many rounds in a row stops the ticket with one page suggesting a larger `tests.timeout_seconds.run`; null = free rounds go on to the round cap. |
| `devloop.affected_tests` | int | `10` | Existing test files that name changed code, run before merging; `0` = off. |
| `devloop.affected_tests_seconds` | int | `300` | Time limit of that run (and the selected run). A browser e2e layer typically needs more than `300` s. |

See [Machine slots](../devloop/README.md#machine-slots), [Time limits](../devloop/README.md#time-limits) and "Groups in parallel" in [devloop/README.md](../devloop/README.md).

Example:

```json
"devloop": {"max_parallel": 2, "machine_slots": 3, "agent_timeout_seconds": 7200}
```

### Pages and notifications

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `devloop.notify` | string? | null | Shell command started (detached) for every new `decision`, `env` or `idle` page, with `DEVLOOP_PAGE_KIND`, `DEVLOOP_PAGE_SUBJECT`, `DEVLOOP_PAGE_TEXT`, `DEVLOOP_PAGE` set. `actl doctor` warns when it is null. |
| `devloop.notify_remind_hours` | number? | `2` | A running controller pushes an unread decision or env page again after this many hours; null = no reminders. |
| `devloop.notify_remind_max` | int | `3` | At most this many reminders per page. |

Example (Linux desktop):

```json
"devloop": {"notify": "notify-send \"devloop: $DEVLOOP_PAGE_KIND $DEVLOOP_PAGE_SUBJECT\" \"$DEVLOOP_PAGE_TEXT\""}
```

### Tickets, tests and the rehearsal

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `devloop.required_fields` | object | `{}` | Extra ticket fields the opener must fill: `{"name": "what to write"}`. |
| `devloop.max_tickets_per_request` | int? | `10` | Soft cap on the tickets one request opens: a hand-in with more must say in `split_reason` why they cannot be merged (refused once without it; the created page shows the reason). null = no cap. |
| `devloop.base_tests` | list? | null = `tests.unittest.base` | Ids of the quick base set agents are told about. |
| `devloop.rehearse_ids` | object? | null = one layer `base` | `actl doctor --rehearse` layers: `{"layer name": "one test id"}`. |
| `devloop.rehearse_ignored_files` | list | `[".env*"]` | Gitignored files the rehearsal names when a fresh worktree lacks them; `[]` = off. |
| `devloop.code_map` | bool | `true` | Every agent run gets a one-line-per-file map of its tree. |

### Pool, worktrees, memory and sandbox

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `devloop.pool` | string? | null = `pools/<project folder name>` inside the KeepDAG checkout | The ticket pool (a git repository). Relative = against the KeepDAG checkout. |
| `devloop.pool_branch` | string | `"main"` | The pool's branch. |
| `devloop.pool_remote` | string? | `"origin"` | The pool's remote, used when the pool has it; null = none. |
| `devloop.worktrees` | string? | null = `../<project folder name>-devloop` | Where devloop makes worktrees and keeps run logs. Relative = against the project root. |
| `devloop.memory` | string? | null = `<project>/.devloop/memory` | Folder of the role, model and project memory. A folder inside the project that is not a git repository of its own is not used: devloop warns and uses the default. See [Memory](../devloop/README.md#memory). |
| `devloop.memory_reweigh_days` | number? | `14` | A memory file not consolidated for this many days is re-weighed; null = off. |
| `devloop.sandbox` | string? | null (off; `"auto"` in the stable phase) | `"off"`, `"auto"`, `"bwrap"` or `"sandbox-exec"`: agents may write only their worktree, run dir, temp dir and account folder. In stable a missing program holds every agent start with one env page (ref `sandbox`); set `"off"` to run unsandboxed. See [Write sandbox](../devloop/README.md#write-sandbox-devloopsandbox-44). |
| `devloop.sandbox_writable` | list | `[]` | More writable paths for sandboxed agents (absolute or `~/...`). |

## board

Settings for `actl board serve` behind a local reverse proxy. The key itself is given on the
command line (`--key-file`). See [Dashboard](../devloop/README.md#dashboard).

| Key | Type | Default | What it does |
| --- | --- | --- | --- |
| `board.trusted_user_header` | string | none | Header a local proxy sets with the signed-in user. Needs `allowed_users`. |
| `board.allowed_users` | list | none | Users that header may name. |
| `board.public_url` | string | none | The URL the proxy serves the board at; its host is accepted in `Host`. |
| `board.allowed_hosts` | list | none | More `Host` values to accept. |
| `board.key_file` | string | none | **Not read**: typed by the schema only. Pass `--key-file` instead. |

Example:

```json
"board": {"trusted_user_header": "X-Forwarded-User", "allowed_users": ["alice"],
          "public_url": "https://board.example.com/"}
```

## Keys typed but not read

The schema still types these keys so that an old file keeps passing `actl check`, but no code in
this checkout acts on them (searched in `devloop/`, `scripts/` and `bin/`). Setting them changes
nothing; leave them out of new files.

| Key | Type the schema checks | Note |
| --- | --- | --- |
| `main_branch` | string | Use `devloop.main_branch`. |
| `tickets_dir` | string | Tickets live in the pool (`devloop.pool`). |
| `events_file` | string | Read only by the standalone `scripts/event.py` tool, which the loop does not call. |
| `answers_file` | string | Not read. |
| `worktree_dir` | string | Use `devloop.worktrees`. |
| `port` | int | `actl board serve --port` sets the board's port. |
| `health_urls` | object | Not read. |
| `model_tiers` | list | Use `devloop.model_tiers`. |
| `effort` | object | Use `devloop.roles`. |
| `worker`, `worker.command`, `worker.timeout_seconds` | object, string, int | Use `devloop.agents`. |
| `opener`, `opener.command`, `opener.timeout_seconds` | object, string, int | Use `devloop.agents`. |
| `reviewer`, `reviewer.command`, `reviewer.timeout_seconds` | object, string, int | Use `devloop.agents`. |
| `verifier`, `verifier.command` | object, string | Use `devloop.agents`. |
| `lease_seconds`, `lease_seconds.opener`, `lease_seconds.verifier`, `lease_seconds.land`, `lease_seconds.worker` | object, int | Not read. |
| `flake_auto_single_runs`, `flake_auto_group_runs` | int | Not read. |
| `verify_case`, `verify_case.timeout_seconds` | object, int | Not read. |
| `batch_fix`, `batch_fix.rounds` | object, int | Use `devloop.max_rounds`. |
| `repair`, `repair.max_rounds`, `repair.env_rerun` | object, int | Typed with defaults 3 and 1, but nothing reads them. Use `devloop.max_rounds`. |
| `schedule`, `schedule.max_workers`, `schedule.reland_max` | object, int | Use `devloop.max_parallel`. |
| `apply`, `apply.regen_cmd` | object, string | Not read. |
| `memory`, `memory.applies_to`, `memory.inbox_suffix` | object, list, string | Use `devloop.memory`. |
| `rules`, `rules.sections` | object | Not read. |
| `gate` | object | Not read. |
| `guard_main_paths` | list | Not read. |
