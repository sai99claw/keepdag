# Quick start for agents: bring this project onto KeepDAG

You are a Claude Code session in a project, and your user has asked you to bring it onto
KeepDAG. Follow these steps in order. They work for a project that is new and for one that
is already half developed (it has code, tests, maybe a deploy script and decisions the user made
in earlier chats).

When you finish, you are this project's **main session**: you talk with the user, turn requests
into tickets with `actl new`, let `actl run` carry them to main, and answer pages. You stop writing
the project's code yourself.

Words used below: **A** = the KeepDAG checkout; **the project** = the repository you are in;
**page** = a notice devloop writes for the user (created, landed, decision, env, idle); **pool** =
the ticket store, a local git repository.

## Ground rules while you do this

- Do not print, log or commit any key. Keys live in the accounts registry outside every repository.
- Do not run the project's deploy or release scripts, and do not touch production data or ports.
- Ask the user only for genuine trade-offs (D-106). Before asking, check that the question is not
  hiding a problem: if something is broken or you made a mistake, say what you measured and what
  you infer, fix what you can, and only then ask, naming the problem in the question.
- Keep what you measured apart from what you infer, here and in every doc you write.

## 1. Prerequisites

1. A is cloned next to the project, so `../keepdag/bin/actl` exists:
   `git clone <keepdag url> ../keepdag` (ask the user for the URL if it is not there).
2. Use `../keepdag/bin/actl` (or put `../keepdag/bin` on PATH). Never call it `ac`:
   macOS ships `/usr/sbin/ac`.
3. Check: `actl version` prints A's folder and sha. Python 3.8+, git, and at least one agent CLI
   (claude, codex or agy) must be on PATH.
4. The project is a git repository with a `main` branch (or set `main_branch` later). Commit or
   stash nothing of the user's on their behalf without asking; a dirty tree is fine for setup.

## 2. Accounts (once per machine)

The accounts registry (`~/.keepdag/accounts` by default) is shared by every project on the
machine. See what is there first:

```sh
actl accounts list
```

If it is empty, ask the user which CLI accounts to use, then for each one:

```sh
actl accounts add claude main --kind login          # then the login command it prints
actl accounts add codex c1 --kind api_key           # then the user writes the key into the file it names
```

The user logs in or writes the key file themselves (mode 0600). You never see the key. A lower
`--priority` runs first; accounts of the same priority take turns.

## 3. `actl init`

```sh
actl init --yes            # new board/config.json with a starter devloop.agents from the registry
actl init --print-agents   # board/config.json already exists: prints a block to paste, writes nothing
```

`actl init` asks questions only on a terminal (stdin and stdout); in your shell it is the
non-interactive init, and `--yes` makes that explicit. The questions (`actl init` in a terminal, or
`--interactive`) are for a person setting the project up alone: agent CLIs, test runner, release
command, protected paths, worktree setup and phase, each with a detected default. You fill those
keys yourself in step 5.

Every agent command must name its model (D-113): each accounts entry needs `"model"` (or the
account's registry file gives one), and a hand-written command needs `--model <name>`. `actl
doctor` refuses a chain without it. Do not copy agent wrapper scripts from another project; agents
run through A's `devloop/adapters/`.

The starter is one shared chain, `devloop.agents.default`, that every role runs, plus
`devloop.roles` (each role's effort, and the simple tickets' model). Give a role its own chain in
`devloop.agents.<role>` only when it needs other commands or another model (D-116; devloop/README.md,
Shared chain and role settings).

## 4. Read the project before you configure it

Spend real effort here; everything after depends on it. For a half-developed project read:

- README, design docs, architecture notes, TODO lists, issue lists;
- the test layout and how tests are run today (Makefile, package.json scripts, CI config, tox, …);
- deploy and release scripts, Dockerfiles, service definitions, anything that touches production;
- where production data, secrets and fixed ports are;
- the git log for the shape of recent work, and any existing CLAUDE.md / AGENTS.md;
- earlier decisions the user made (in docs, commit messages or the conversation).

Write down, for yourself, three lists: things that must never change without the user (hard
blocks), the test commands, and the design reasons and invariants every role should know.

## 5. Fill `board/config.json`

Template: A's `templates/project-config.example.json` (a complete example). Key reference, with
each key's type and default: A's `docs/CONFIG.md`; in depth: A's `devloop/README.md`, sections
"Project settings" and "Test interface".

**`hard_block`** — a ticket whose own change touches these stops before merging until the user
approves it.
- `paths`: exact files or folder prefixes: the decision docs (`docs/DECISIONS.md`, a vision doc),
  deploy and release scripts, secrets or credential files that are in the repo, service and
  infrastructure definitions.
- `patterns`: regular expressions matched against added lines: protected port numbers, production
  hostnames, paths to production data.
- Keep it short. Every entry costs the user an approval each time a ticket hits it.

**`tests`** — wire the commands the project already has; do not invent a new test system.
- `preflight`: a fast check that the machine can run tests at all (exit 86 = environment, not code).
- `run <ids…>`: runs the given test ids; `full`: the whole suite (the regression).
- optional `quick`: a fast subset the regression runs before `full`.
- Python unittest projects can use the built-in adapter (`"adapter": "unittest"` with
  `unittest.roots`); runners that write junit XML can use `"adapter": "junit"`. Anything else: copy
  `templates/project-tests.example.sh` into the project and map each command to the existing runner.
- Say where the tests live when they are not named `test_*.py`, `*_test.*`, `*.test.*`, `*.spec.*`
  or sit in a `tests/` / `test/` folder, as with a project's own runner (e.g. `e2e/*.e2e.mjs`): set
  `tests.roots` to their folders or globs, e.g. `["e2e/**/*.e2e.mjs"]`. devloop refuses a
  verifier's cases outside test files and lets the fixer change no test file (A's
  `devloop/README.md`, "Test files"); `actl doctor` warns when existing test files are not covered.
  A `unittest.roots` folder counts only for its `test_*.py` files (`unittest.pattern`), not for
  the code beside them.
- Rehearse each one: `actl test preflight`, `actl test run <one id>`, `actl test full`.
- A project with no tests yet: wire what exists (even one smoke test) and make "add tests for X"
  among the first requests.

**`devloop.release`** — a shell command the controller runs once per landing (contract: A's
`devloop/README.md`, "Release contract"). It is required. Point it at the project's existing
release script if there is one; for a project with nothing to ship, use a no-op such as `"true"`.
Never run the release command yourself to test it. The release runs in a fresh checkout of the
landed commit, prepared by `devloop.worktree_setup` like every devloop worktree: when the build
needs installed packages, install them there (keyed on the checkout's own lockfile), not in the
release script and not from the main checkout.

**`devloop.phase`** (D-114)
- `explore`: the project is still finding its requirements (prototype, early design). Workers merge
  straight to main, no verifier or regression; releases paused.
- `iterate`: the usual case, a project under active development with tests. The full loop.
- `stable`: a production system people depend on. It is `iterate` plus a reviewer on every
  ticket, agents in a sandbox when `devloop.sandbox` is unset, and `devloop.release_stages` when it is
  set. It does not ask the user before each landing, and there is no daily spend cap.
Pick from what you read; ask the user only if it is truly unclear (e.g. it is in production but
changes fast).

**Other keys** worth a look: `devloop.remote` (null when main must not be pushed),
`devloop.worktree_setup` (dependencies or untracked files each worktree needs),
`devloop.max_parallel`, `devloop.notify` (a command that tells the user a decision, env or idle
page arrived).

## 6. Docs the main session keeps

1. **`docs/DECISIONS.md`** (in the user's language). Start it with the decisions the user already
   made, each with the user's own words quoted and where they came from. Mark which parts are the
   user's words, which you measured and which you infer. New rulings are appended as numbered
   sections. It is in `hard_block.paths`, so agents cannot change it; you, the main session, may
   commit it directly.
2. **`docs/HANDOFF.md`**: one section per session, written for the next session: state, what was
   done, what waits, what is unverified.
3. **`CLAUDE.md`** from `../keepdag/templates/project-CLAUDE.md`:
   - "Rules for every agent": production data, protected ports, scripts never to run. Agents load
     it because they run as `claude -p` in a worktree of the project, so it must be committed.
     Mirror it in `AGENTS.md` for codex.
   - "For the main session": the pointer to `../keepdag/CLAUDE.md`, the main-session contract.
   - Merge with an existing CLAUDE.md; keep the user's content.
4. Optional: `.claude/settings.json` with a SessionStart hook that runs
   `sh "$CLAUDE_PROJECT_DIR/../keepdag/scripts/session-hook.sh"`, so each session starts with the unread pages and
   the open tickets.

A rule that must never be broken goes in CLAUDE.md / AGENTS.md; a file that must never change goes
in `hard_block.paths`. Neither goes in memory.

## 7. Pool and memory

```sh
actl tickets init
```

This creates the pool and the project's local memory repository `.devloop/memory/` (gitignored,
its own git repository), seeded from A's `memory/`.

Seed `project.md` there from what you read in step 4:
- **Belongs**: design reasons and invariants every role needs: why things are the way they are and
  what must stay true (D-112). Example kinds: "amounts are integers in the smallest currency unit
  because …", "module X never imports Y because …".
- **Does not belong**: commands, paths, line numbers, flags (they go stale; the code is where to
  look them up), the history of incidents, concrete cases, hard rules (CLAUDE.md), anything only
  one role needs (that role's `role/<role>.md`), routing or model choices (configuration).

Two ways in:
- Before the first ticket runs, edit `.devloop/memory/project.md` and commit it in that
  repository (`git -C .devloop/memory commit -am "seed project memory"`).
- Or put the notes as bullet lines in a scratch file and queue them as lessons for the
  consolidator: `actl tickets lessons --layer project --file notes.md` (also
  `--layer role --name worker`, etc.). Use this for old notes you have not sorted yourself.

## 8. Check

```sh
actl doctor              # every row fixed until it prints no errors
actl doctor --rehearse   # the tests in a fresh worktree under each agent environment
```

Fix what they name. A rehearsal that fails under two worktrees at once usually means fixed ports
or a shared file outside the worktree: fix the tests (or set `devloop.machine_slots` to 1) before
the first ticket. Commit `board/config.json`, `CLAUDE.md`, `AGENTS.md`, the docs and any test
adapter script on the project's main branch.

## 9. First request

Pick something small and real with the user, e.g. a missing test or a small bug.

```sh
actl new --request "…the user's words…"
```

The opener reads the code and writes tickets and the DAG; a `created` page lists them. Then:

```sh
actl run --forever        # in the background; or plain `actl run` to stop when idle
actl tickets wait --kind decision,env,idle,landed --timeout 3600   # in the background
actl tickets inbox        # read every unread page
actl tickets list         # tickets and groups
```

Do not write a polling loop: wait for a page. Answer a decision page with
`actl new --revise N --from user --decision revise|retry|cancel --reason "…"`, or
`actl tickets ready N` / `actl tickets cancel N --why "…"`; a hard_block stop with
`actl tickets approve N --page P --reason "…"` after the user agrees. An `env` page means the
environment is broken: fix it, then run again. The board: `actl board serve --key-file F`.

When the first group lands (and releases, unless the phase pauses releases), tell the user in one
sentence and add a section to `docs/HANDOFF.md`.

## Checklist

- [ ] `../keepdag/bin/actl version` works; agent CLIs on PATH
- [ ] `actl accounts list` shows the accounts to use; no key printed anywhere
- [ ] `board/config.json` exists; every agent command names its model
- [ ] `hard_block` covers decision docs, deploy and release scripts, secrets, protected ports and data
- [ ] `tests.preflight` / `run` / `full` wired to the project's existing tests and rehearsed with `actl test`
- [ ] `devloop.release` set (a no-op when there is nothing to ship)
- [ ] `devloop.phase` chosen, with the reason told to the user
- [ ] `docs/DECISIONS.md` with the user's existing decisions quoted; `docs/HANDOFF.md` started
- [ ] `CLAUDE.md` (rules for every agent + main-session pointer) and `AGENTS.md` committed
- [ ] `actl tickets init` done; `.devloop/memory/project.md` seeded with reasons and invariants only
- [ ] `actl doctor` has no errors; `actl doctor --rehearse` passes
- [ ] first request opened with `actl new --request`, `actl run` started, pages read with `actl tickets inbox`
