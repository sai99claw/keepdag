# devloop/ — the dev loop (v2)

Five scripts, one git-backed ticket pool, one DAG file: KeepDAG's loop (D-085). Design:
`docs/design/dev-loop-v2.md`; rules in force: `docs/DECISIONS.md`. The entry is `bin/actl`
(`actl new`, `actl run`, `actl tickets …`, `actl board …`). Python 3.8+ standard library only; Linux and macOS.

```
you -> main session -> ticket_creator.py -> opener (LLM) -> pool: tickets + dag.json + their group
ticket_controller.py (no LLM, the only driver; its steps live in devloop/controller/: groups,
  regression, landing, release, dispatch, idle)
  reads the DAG, follows each ticket's group, makes branch int/<group> from main at its first start,
  starts ticket_issuer.py --id N --target int/<group> (parallelism decided here)
ticket_issuer.py
  worker + verifier -> verifier's cases -> (reviewer, only on green) -> worker's branch merged into int/<group>
  (D-148 item 5: red cases go back to the worker next round with no reviewer run; only a reviewer
  rejection and the worker's change after it run cases and review again; a ticket's red cases are
  always its worker's, never the fixer's)
  a blocked worker stops the ticket (decision); a verifier that finished that round keeps its cases
  when they pass the red check and no revision changed the round (F-18b), so a retry starts no verifier;
  the stuck write keeps the round's cost rows (U5); a worker's `tests_changed` is one event
  `worker changed existing tests` {round, tests} (F-14b)
  each round starts on int/<group>'s current head with only the ticket's own commits (D-098)
  failing step = feedback for the next round (max 3 rounds, 3 hours; a round that ended on a
  merge conflict with the group (also a conflict replaying the ticket's own commits at round
  start), on a revision that changed the round's work (the brief or the cases, made while the
  round ran: the round's agents are stopped and the round ends), or on a blocked worker
  whose failing ids passed when devloop ran them (agent environment), or on a red check that ended unmeasured (the test interface could not run
  the cases), or whose only problem was the red check rejecting the verifier's cases, or on a
  case or unit run whose failing rows only did not run or finish (or that its time limit cut)
  does not count, at most
  2 x max_rounds rounds in all)
  worker or verifier thinks the ticket is wrong -> it hands in kind revise with its reason; the
    issuer runs the opener's revision itself (ticket_creator.revise, the issuer's environment)
    and the next round starts with the outcome
group complete (= one PR, a local mark) -> regression.py (preflight + quick, if declared + full suite)
  groups form one chain (core/chain.py, ordered by the DAG): the regression (or a fix round)
    starts only when every earlier group is landed or cancelled; a stuck group with no merged
    ticket holds no one
  quick or full red with 1-5 failing cases -> those ids run once more (`run <ids>`); the ones that
    pass are flaky: not red, named in the report's `flaky` and on the group's pages
  red -> auto_fixer.py on the integration branch (max 3 rounds) -> regression again
  green -> main fast-forwards to the branch, the project's release script runs (a background job)
```

## What the main session runs

| Command | When |
| --- | --- |
| `python3 devloop/tickets.py init` | once per project: create the pool |
| `python3 devloop/tickets.py lessons --layer L --name N --file F` | queue every bullet line of F as a lesson for that memory file (a project's own older memory) |
| `python3 devloop/ticket_creator.py --request "..."` | the user wants something; `--revise N --from user --decision D [--page P] [--by NAME]` is the user's answer (`--from main` is the main session answering for the user, D-094: same `--decision` effects, `by` defaults to `main-session` when no `--page` is given; `--decision` anywhere else is refused with exit 2), recorded first as a 'user answer' event (decision, text, by, page) and refused for a running ticket. `--page P` needs `--by NAME` (exit 2 naming `--by` before anything runs, #92); P records `answer` {action: the decision, why: the reason, by}; `--request R --page P` (an opener page, ref `request`) records action `request` with why = R cut to 2000 characters, and an answer R to the opener's questions (`cause` `question`) starts the opener with the first request, every round it asked (the page's `rounds`) and every answer (D-165); `--origin` (a JSON object) is stored on every opened ticket: `{"kind": "answer", "page": P}` marks a ticket opened from a late answer to the main session's question P (#242) |
| `python3 devloop/ticket_controller.py` | run until nothing is left (`--forever` keeps watching); a run that ends idle with tickets or groups left undone writes one idle page (ref `controller`, the same lines on stderr) saying what each waits for; an open group held by stuck members gets `<gid> waits for the decision on #<N>[, #<M>]` (D-097); after a group's own line, each group that waits on an earlier one gets `<gid> waits for <gM> to land (place <k> in the chain)`; a ready ticket whose `parked` mark (`{"role", "since", "until", "text"}`) names a role every command of which is parked in the cooldown file is not started and takes no `max_parallel` place until one command of that chain (board/config.json, read again each tick) is free, the start dropping the mark; its line is `#<N> ready, held until a <role> command is free: <part>; <part>` (one part per command: `<cooldown key> until <stamp>`, `<basename> needs a login (actl tickets login-ok <basename>)`, or `<command> has no credit, re-checked after <stamp> (actl tickets login-ok <command>)`), and it keeps a run without `--forever` going only while one of its quota or no_credit records cools to a reset or re-check; a ready ticket with a landed dependency whose open group's branch lacks main after a conflict gets `#<N> ready, waits for: ..., <branch> to contain <main> <sha12> (<main> conflicts with it)`; with `devloop.aggressive_parallel` false (#66), a ready ticket of an open group that is not first in the chain gets `#<N> ready, waits for <gM> to land before <gK> starts its tickets (devloop.aggressive_parallel is false)`, then `; also waits for: ...` when it waits for more (gM is the nearest earlier group not landed or cancelled), and such a group keeps no run without `--forever` going; a controller started without devloop.notify prints one stderr line at start (`devloop.notify is not set`) |
| `python3 devloop/tickets.py inbox` / `ack P --by NAME [--answer TEXT]` | pages: created, landed, decision, env, cancelled, idle, phase; `--by` is required (exit 2 naming `--by`, nothing written, #92); the page gets acked_by and `answer` {action, why, by}: action `ack` for an ordinary page, and for a page whose ref is a ticket or group a 'page acknowledged' event on it. A question of the main session (`asked_by: main`, see `ask`) is answered `accept` (the default stands, why "") or, with `--answer TEXT`, `change` (why = TEXT); `--answer` on any other page, with `--all`, or blank is refused (exit 2, nothing written). `ack --all --by NAME` acks every other unread page and leaves the questions unread (only an answer that names one closes it); a page with options also prints its question, each option with the command it runs (each ending `--by main`), and the recommendation. A `--answer TEXT` on a question reaches the work by itself (#242, `core/lateanswer.py`), routed by the asked subject's state at the answer: a `ready` or `stuck` ticket N runs `ticket_creator.py --revise N --from user --decision revise --reason-file <worktrees>/runs/answers/P.md --page P --by NAME`; any other ticket (running, merged, landed, cancelled) or a group runs `ticket_creator.py --request-file <worktrees>/runs/answers/P.md --origin '{"kind": "answer", "page": P}' --by NAME` (both with `--via web` when the ack has it); free text or an id the pool does not hold opens nothing. The file holds the fixed text `The owner answered a question after work went ahead on the suggested default. Question: Q. Default that was taken: D. Owner's answer: TEXT. Subject: S. Change the work so that it matches the owner's answer.` (S `#N <title>`, or `gK (#a <title>; #b <title>)`). The command waits for that run as `actl new` does (output in `<worktrees>/runs/answers/P.log`), then writes the answer page with `follow_up` {`route` revise|request|none, `rc`, `revised` (N or null), `opened` (ids with that origin), `pages` (pages the run wrote about N, or with ref `request`), `log`, and `problem` when nothing was revised or opened} and a last line `devloop revised #N with this answer`, `devloop opened #M from this answer` or `devloop opened nothing from this answer: <problem>`; it prints that line, then the answer page's name last, and exits 0 whatever the run did |
| `python3 devloop/tickets.py ask --question Q --default D [--ref N\|gN\|TEXT]` | the main session asks the user (#92): one unread `decision` page, `asked_by: main`, `ask_question` Q, `ask_default` D, text `main session asks: Q` then the default; its name is the last stdout line. `--ref` is the page's ref when it is a ticket or group id; other text goes in `about` with ref `ask` (no `--ref`: ref `ask`). Blank Q or D, or no `--default`, exit 2 and nothing is written. It blocks nothing: no ticket, group or controller step waits for it, and nothing applies or expires it; the work goes on with D. See **Questions from the main session** |
| `python3 devloop/tickets.py wait [--timeout S] [--kind K,...]` | block until a page arrives that was not in the inbox at its start (new = not there then, not acked, kind listed in `--kind`), print it as inbox does, exit 0; exit 1 after `--timeout S` with no new page; exit 2 for a bad kind, a timeout <= 0 or no pool |
| `python3 devloop/tickets.py login-ok <command> [--by NAME]` | after logging in again: remove the machine-wide needs_login record of `<command>` (matched by basename; every other record stays) and ack this project's unread env pages with ref `login-<command>` (acked_by `--by`, default `tickets login-ok`); prints `<command>: login marked ok`. Runs waiting on that record start again within `poll_seconds` + 5 s. It also removes every no_credit record whose key, wrapper member (e.g. `claude-api:opus`) or command is `<command>` or whose command has its basename, and acks the pages with ref `credit-<name>` of each record it removed (and old `human-<command>` pages). Exit 2 with nothing written when `<command>` has neither record. An account id `<cli>/<name>` (`<cli>` one of agy, claude, codex) is taken whole: it removes only the needs_login and no_credit records under exactly that id and acks `login-<cli>/<name>` and `credit-<cli>/<name>` |
| `python3 devloop/tickets.py list` / `show N` | state of tickets and groups; a merged ticket shows as 功能完成 and a landed one as 驗證完成, while the pool keeps merged / landed |
| `python3 devloop/tickets.py ready N --by NAME [--page P] [--why W]` | (`--by` required for `ready`, `cancel`, `rerun`, `release`, `approve` and `ack`: exit 2 naming `--by`, nothing written, #92; the history event is `set ready by NAME`, and P records `answer` {action `ready`, why W, by}) after deciding on a stuck ticket (one left with no open group gets a new group of its own at the chain's end, D-122 #2; only when that is refused because the group order would be a cycle does it wait for `actl dag move`) |
| `python3 devloop/tickets.py approve N --page P --reason "..." --by NAME` | (P records `answer` {action `approve`, why: the reason, by}) only for a ticket stopped on hard_block, and only with N's current hard_block page (the page's fingerprint equals `stuck.hard_block`'s; else exit 2 and nothing is written): records the user's approval on the ticket (`approval`: by, at, reason, page, and the page's paths, lines and fingerprint) with one `hard_block approved` event, acks the pages, and makes the ready transition `ready N` makes (a ticket with no open group gets a new group of its own at the chain's end, D-122 #2; `actl dag move N --to gK|new` is needed only when that is refused because the group order would be a cycle); the first round after it starts no worker and merges the change as it is, while the hard_block check lets it through only when its hits and fingerprint are equal to the approved ones, else it stops again with a fresh page saying the approval no longer matches (D-103). Main session only: the board has no approve button. A ticket stopped before hit lists existed has none on its page: ready it once so it stops again with one, then approve that page |
| `python3 devloop/tickets.py handoff N [--reason R] [--by NAME]` | only for a running ticket without a pending request (else exit 2 and nothing is written): writes the request `handoff` (at, reason, by) with one `handoff requested` event; N's issuer hands the ticket off at its next check point (its work kept as a WIP commit, a handoff note in its feedback, back to ready with the round not counted, exit 4) and the next dispatch starts it on the chain board/config.json has then. The printed line names the issuer's run stamp |
| `python3 devloop/tickets.py handoff N --fresh [--reason R] [--by NAME]` | the same checks and refusals as `handoff N` (exit 2, nothing written): writes the request with `fresh` true and one `handoff requested` event carrying `fresh` true; at its next check point N's issuer stops the round's agents, commits what is uncommitted in t<N> and t<N>-cases, keeps each of those branches under `refs/devloop/dropped/t<N>[-cases]-r<R>`, removes their worktrees and the throwaway folders `red-t<N>` and `rebase-t<N>-cases`, deletes both branches and leaves the ticket ready at round 0 with no cases (exit 4): the next dispatch starts it from its target's head and the verifier writes its cases again |
| `python3 devloop/tickets.py ready gN` `--by NAME [--note "..."] [--page P] [--via main|web] [--allow-test PATH[::Name] ...]` | a stuck group whose branch and merged tickets are still there: verify it again (fix rounds back to 0; a branch moved since the page is recorded as `main session changed int/gN: <old>..<new>`); when the group is stuck on its fixer's decision (`fixer_decision`), the answer carries a ruling (a `--note` or a test grant) and the branch is still at the sha the red report measured, the next fix round starts from that report at once, without a regression that could only be red again (#117; no `--note` = verify first, such as after a repair of the environment); the printed line says which of the two happens; `--allow-test` (and a `--page` whose page lists `allow_tests`, #85) lets the group's fixer rewrite that test file, case, or plain test's file outside its acceptance cases (see **Cases of landed tickets** under the fixer's audit; a grant that is not on the group's branch refuses the answer, nothing written); the `--note` is stored on the group and every later fixer of it gets it as the user's ruling (`--via web` marks a note sent from the board: the fixer gets it cleaned and wrapped behind the injection check, like web text for the opener); `--by` names who gave the answer on the events and `--page` acks that page in the same write (its `answer`: action `ready`, why `--why`). A group stuck on its manual check (`manual_wait`, see **Manual check**) is not verified again: it becomes verified with `manual_ok` = the sha the page showed (one `manual check approved by the user` event) and lands at the controller's next tick. A `fixing` group, or a `pr` group waiting to start a fix round (`fix_retry`), goes back to the regression too when its integration branch has moved past the sha its fix round's report measured (the main session committed the fix) and no fixer agent of the round runs (not started yet, or waiting for quota or a login): the round ends uncounted (fix rounds are kept, not reset), its `fix_report`, `fix_retry`, `waiting` and `paused` go, one `fix round ended by the user` event names both shas, and a fixer still waiting steps aside at its next check (#69); otherwise it is refused with one line saying why (the branch is still at that sha, does not contain it, the round's report names no sha, or the fixer agent runs) |
| `python3 devloop/tickets.py cancel N --why ... --by NAME [--page P]` | (history `set cancelled by NAME`; P records `answer` {action `cancel`, why, by}) drop a ticket that is not running, merged or landed. A merged (feature complete) ticket's commits are on its group's branch and would land under a cancelled ticket, so it is refused (exit 2, nothing written) with a line naming `actl tickets cancel gN`: cancel the group instead (once it is stuck or open) |
| `python3 devloop/tickets.py usage [--days N] [--top N] [--json]` | read only (#73): tokens (input + output + cache read) and dollars per request, per landed ticket and per role, turns and peak context per run, the largest tool results; `--days` keeps the cost rows of the last N days, `--json` prints `api/usage`'s `breakdown` (see "Run metrics" under cost rows) |
| `python3 devloop/tickets.py release gN [--again] --by NAME [--page P]` | re-run a landed group's failed release once (`--again` also when it was ok); the outcome is a page; refused (exit 2, one line naming the pid) while the group's release job still runs, and its write removes the group's job; `--by` is stored on the 'release re-run' event and `--page` acks that page in the same write (`answer` action `release`, why "") (a refused re-run writes nothing) |
| `python3 devloop/tickets.py cancel gN --why ... --by NAME [--page P]` | close a stuck or open group, or a pr group that is paused and has no job (F-05: its page offers group-cancel), with no running member: its ready and merged tickets are cancelled, the branch is kept; one `cancelled` page lists them (it names `--by`); `--page` acks that page in the same write (`answer` action `cancel`) |
| `actl release pause [--reason R] [--by NAME]` | pause the project's releases (`devloop/release_switch.py`): one pool write to `release.json` with a `paused` event; landings go on and each landed group's release is recorded `held` instead of run (also the run once more after a release rc 1); the first held group of a pause gets one `landed` page, later ones none; a release already running is not stopped; `actl tickets release gN` still releases one group now; no config edit and no controller restart (a `--forever` controller applies it from its next landing). Already paused: exit 2, one stderr line, nothing written |
| `actl release resume [--by NAME]` | end the release pause (`devloop/release_switch.py`): one pool write to `release.json` with a `resumed` event; of the groups held, plus those of this pause whose release was run on purpose, the newest (by git ancestry of `landed_sha`) is released once by the controller at its next tick (start one with `actl run` when none runs); older held groups become `superseded` and are never released; nothing to release when the newest was released on purpose (`actl tickets release gN`). Not paused: exit 2, one stderr line, nothing written |
| `actl phase` / `actl phase set explore\|iterate\|stable --reason R [--by NAME]` | show or switch the project phase (`devloop/phase_switch.py`, see **Project phase**): one pool write to `phase.json`, one `phase` page "phase changed from X to Y: R", and a last stdout line to record in docs/DECISIONS.md; the controller follows it at its next tick. Unknown phase, no reason or the phase already in force: exit 2, one stderr line, nothing written |
| `python3 devloop/tickets.py rerun gN [--why …] --by NAME [--page P]` | the environment of a paused group (regression env or unmeasured, or its fixer's worktree setup failed) is fixed: the paused mark is removed, an 'environment fixed: verify again' event is written and `--page` is acked (`answer` action `rerun`), in one write; a `--forever` controller picks the group up at its next tick; without `--forever`, run the controller again. Refused (exit 2, nothing written) unless the group is pr or fixing without a job |
| `actl dag dep N --add M` / `--drop M` / `actl dag move N --to gK|new` (`--reason R` required, `[--by NAME]`, default main-session) | the main session reorders a ready ticket (`devloop/dag_edit.py`, checks in `devloop/core/dagedit.py`): `dep` adds or drops one entry of N's `depends_on`, `move` puts N in another open group or a new one (an old group left empty is cancelled); one pool write with `dag:` events on the ticket and the groups involved; `actl dag after gA --add gB` / `--drop gB` puts group gA after group gB (or drops that edge) in dag.json's `group_after`, also when gA's tickets are merged, with a `dag:` event on both groups; `actl dag chain` prints the chain and its gaps, `actl dag chain --set gA,gB,... --reason R` rewrites the whole chain (D-144); the last stdout line is `chain: ` and the group order after the change. Refused (exit 2, one stderr line, nothing written) as the paragraph after 'Groups form one chain' lists |
| `python3 devloop/board.py serve [--port 8765] [--key-file F]` | the dashboard (or `board.py html --out F [--query Q]`); read-only JSON at `api/status`, `api/inbox`, `api/accounts`, `api/usage` (see Dashboard) |
| `actl accounts list` / `actl accounts add <cli> <name> --kind login|api_key [--priority P]` | the accounts registry (`devloop/accounts.py`, see Accounts and keys): `list` prints `registry: <folder>` and one line per account (kind, priority, enabled, logged in or key usable, cooldown state), never a key; `add` creates the account folder and says which key file to write or which login command to run. Works outside a project. Refused (exit 2, one `accounts: ` line, nothing created) for a bad CLI, name, kind or priority, an existing account, or a registry inside a git work tree |

Agents run their tests with `python3 devloop/run_tests.py <ids>` (output stays in their run directory).

Run them from the project (or set `KEEPDAG_ROOT` to it).

## Project phase

`devloop.phase` (D-114) says what the loop runs: `"explore"` (finding out what the user wants),
`"iterate"` (the default: the full loop as described here) or `"stable"` (iterate plus the extra
gates listed below). The key is the starting phase; `actl phase set <phase> --reason R`
writes the pool record `phase.json` (phase, at, by, reason and a history of switches), which wins
once it exists, so a switch needs no edit of the committed config and no controller restart: the
controller, the issuer (at each round start) and the opener read it from the pool. One helper,
`devloop/core/phase.py` `rules(cfg, snap)`, turns the phase into switches (verifier, reviewer,
reviewer_all, regression, fixer, consolidate, release_auto, sandbox_default, release_stages); code
asks it instead of comparing phase names.

In explore:
- no verifier and no red check (every ticket runs as `needs_verifier` false), no reviewer; the
  worker writes its own tests and the ticket merges into its group as today; hard_block still stops
  a ticket before merge;
- a group whose tickets are all merged gets no regression: it becomes verified at its branch head
  (`no_regression` on the group) and lands through the controller as a green group does (main
  merged in first; a conflict with main stops the group with a decision page, since no fixer runs);
- no memory_keeper starts; lessons are still collected into `memory/inbox` and wait;
- landing does not run `devloop.release`: the group's release is `held` (`release_held: {phase,
  at}`), each such landing has its own `landed` page naming `actl tickets release gN`, the
  controller never starts it and `actl release resume` leaves it alone;
- the opener's prompt has a "Project phase" section asking for `needs_verifier` false and short
  acceptance.

Switching back to iterate leaves earlier explore landings unreleased: the next landing releases
its own (newer) sha as usual and marks the held ones `superseded`. Tickets merged before a switch
are not given cases afterwards. `actl doctor` prints the phase as an info row, `api/status` has
`phase`, and the board shows it under the four numbers. `devloop.aggressive_parallel` (#66) is not a
phase switch: no phase changes it. Not relaxed in any phase: hard_block,
main only moving through the controller, web text being data.

In stable: every ticket gets the reviewer, not only `complexity: "complex"` ones
(`reviewer_all`; the issuer reads it at each round start), and agents run sandboxed when
`devloop.sandbox` is unset (`sandbox_default`: null runs as `"auto"`; a missing sandbox program
holds every agent start with one env page, see **Write sandbox**), and the release runs
`devloop.release_stages` when it is set (`release_stages`, see **Staged release**). Stable runs as
iterate in every other respect. Three stable gates were decided against (#48), each need being
covered by an existing mechanism:
- the user's yes before a green group lands: `actl release pause` / `actl release resume` ship
  nothing without the owner's yes, and a ticket with `verify: "manual"` holds its group for the
  owner's look (see **Manual check**);
- a flaky case's fix before its group lands: the controller already opens a fix
  ticket for flaky cases (see the regression's `flaky` report);
- a daily spending cap: the round limits (`devloop.max_rounds`), the time limits (see
  **Time limits**) and the quota cooldowns bound what agents spend, and the board shows the dollars
  per day.

## Doctor (`actl doctor`)

Which KeepDAG runs: the first stdout line of `actl doctor` is `KeepDAG <sha12> at <KEEPDAG_HOME>`
(the first 12 characters of `git rev-parse HEAD` in the KeepDAG folder actl runs from), or
`KeepDAG unknown at <KEEPDAG_HOME>` plus a warning row when that folder is not the top folder of a git
work tree. When its branch has an upstream, doctor runs `git fetch --quiet` there (at most 20 s) only
when the file `keepdag-fetched` in the git common dir is missing or older than 600 s, and sets that
file's modification time before each attempt; then it warns `KeepDAG is <n> commit[s] behind
<upstream> (<sha12>)` with the fix `git -C <KEEPDAG_HOME> pull, then restart actl run`. A failed or timed-out
fetch, a detached HEAD and a branch without an upstream are warning rows too, never errors. Every
controller start (`actl run`, with or without --forever) prints the same line and each warning on
stderr once, as `ticket_controller: KeepDAG <sha12> at <KEEPDAG_HOME>` and
`ticket_controller: warning: <text>`; they change nothing else.

`actl doctor` runs `devloop/doctor.py` (`python3 devloop/doctor.py` with `KEEPDAG_ROOT` set does the
same). It prints one row per finding, `<severity>: <text>` plus `  -> fix: <fix>` when there is
one, `actl doctor: no findings` when there is none, and exits 1 when any row is an error, else 0.

- First the rows of `scripts/project_config.py doctor`, in its order: board/config.json version,
  key types, unknown keys, legacy inbox files, devloop.release, devloop.notify, hard_block.dirs,
  and the hook files of .claude/settings.json.
- When one of those rows is an error, the agent commands are not checked and one row says so:
  `warning: devloop.agents not checked: fix the errors above first`.
- When devloop's own settings do not load (e.g. devloop.machine_slots 0), one error row carries
  devloop's text, which names the key, and no agent command is checked.
- Else, for each role (creator, worker, worker_simple, verifier, verifier_simple, reviewer, fixer,
  merger, consolidator, consolidator_peer), one info row says which chain it runs and with what (D-116):
  `info: devloop.agents: <role> runs the shared chain (devloop.agents.default) (model <models>, effort <efforts>)`,
  `... runs its own chain (...)` for a role given in devloop.agents, or `... runs <full role>'s own chain
  (it is set to [] or null) (...)` for a simple role set empty (models and efforts are the chain's
  distinct `--model` / `--effort` values in order, `-` for none). Every command of its chain as devloop
  starts it (the shared chain shaped for the role, accounts entries expanded) is checked by its program, the
  command's first word. A program with `/` (absolute, or relative to the project root) must be an
  existing file this user may execute; a program without `/` must be on PATH. Each failing program
  is one error row naming it as configured and the roles whose chains hold it:
  `error: agent command <program> is not on PATH (devloop.agents: <role>, <role>)`,
  `error: agent command <program> does not exist (devloop.agents: ...)` or
  `error: agent command <program> is not executable (devloop.agents: ...)`.
- An adapter command (`devloop/adapters/<cli> --account <cli>/<name> ...`) whose CLI has no
  program on PATH besides the adapter gives
  `error: account <cli>/<name> needs a <cli> program on PATH besides the adapter (devloop.agents: <roles>)`.
- An accounts entry that selects no enabled account without a problem gives
  `warning: devloop.agents.<role>: the accounts entry <its patterns as JSON> selects no account in <registry folder>`
  (fix: `actl accounts list`); a role whose chain is left with no command gives instead one error
  row with devloop's text (`... selects no command ...`) and no warning for that role's entries.
- Every agent command names its model (D-113): a configured command (a wrapper script too) without
  `--model <name>`, or an accounts entry that gives an account no model (neither the entry's
  `"model"` nor the account's registry `"model"`), is one error row with devloop's text, naming the
  role's chain place, the command or account and the fix; the same text refuses that chain at start.
- The project phase (`info: devloop.phase: ...`, see Project phase), then
  `info: devloop.aggressive_parallel: true (...)` or `... false (...)` (#66, D-145, see "Groups in
  parallel" below), as board/config.json has it now; before it a warning
  `devloop.groups_in_parallel is the old name of devloop.aggressive_parallel (D-145); it is still read`
  while the file uses the old name (fix: rename it).
- When the pool has groups not landed or cancelled (D-144): `info: chain: g156 (open), g158 (pr), ...`,
  the order `core/chain.order` gives (the one the controller, the board and the idle page use; the
  first 12, then `and N more`).
- Whether devloop can run the project (D-146, `core/runnable.py`, the same check the controller
  makes; see "Repairing a project"): one `error: not runnable (<rule>): <text>  -> fix: <repair>` row
  per violation, which makes doctor exit 1 - R1 `the group chain is a cycle: ...` or `chain gap: no
  edge decides that gB comes after gA` (fix: `actl dag chain --set <an order that respects the ticket
  dependencies> --reason "..."`), R2 with `aggressive_parallel` false `gK has started (...) but gJ
  before it in the chain has not` (fix: the `chain --set` that puts the started groups first, or
  moving or cancelling tickets when dependencies forbid it), R3 `gN has #M merged but its integration
  branch int/gN is missing` (fix: restore the branch, or cancel the group); then one warning row per
  warning (an unstarted later group whose existing branch lacks main: `git branch -D int/gN`; an
  unread page about a landed or cancelled ticket or group: `actl tickets ack <page>`; a ready ticket
  with no open group: `actl dag move` or `actl tickets cancel`; a running ticket or group job whose
  process is gone: the controller's next tick takes it back). With no violation one
  `info: runnable: ...` row.
- Whether the landed tickets' code is in main (#93, `core/merged.py` `landed_losses`, main's history
  read once): each landed ticket's `merged_sha`, else its `refs/heads/t/<N>` head, must be reachable
  from main. Any miss is one `warning: landed tickets whose code is not in <main>: #Y (merged_sha
  <sha12>), #V (t/V <sha12>)` row (never shortened) with the fix `each listed sha holds code that never
  reached <main>: bring it back with a new ticket (actl new --request "...")`; none is
  `info: landed tickets in <main>: <n> checked`. Either ends with `; not checkable (no merged_sha, no
  t/<N>): #W, ...` (the first 12, then `and N more`) when a landed ticket has neither. It is a warning,
  not an error: an error means the project cannot run (D-146), and lost code is not repaired in place
  but by a new ticket. No row when the pool cannot be read or no ticket is landed.
- When `devloop.availability` is set (#53), doctor runs the probe once, uncached:
  `info: devloop.availability (<command>): <n> row(s), <k> usable`, or
  `warning: devloop.availability (<command>) failed: <why>; dispatch goes on with the stored cooldown records`.
- Last, when devloop's settings load and the pool folder (devloop.pool) is a git repository
  (has `.git`) whose real path is KeepDAG's folder or lies under it, and the pool has no
  remote named devloop.pool_remote (null counts as none), one warning row:
  `warning: the pool <pool> is inside KeepDAG's checkout <KEEPDAG_HOME> and has no remote: a git clean -x in <KEEPDAG_HOME> deletes it with its tickets and memory`
  with the fix `give it a remote (git -C <pool> remote add <pool_remote or origin> <url>, then push), or set devloop.pool to a folder outside <KEEPDAG_HOME>`.
  The check writes nothing (no pool record).
- Then, when devloop's settings load, one warning row when the project's test files are no test
  files to devloop (core/cases.py `is_test_path` with the project's rules, "Test files" under
  "Test interface"): the tracked files the ids of the newest full regression result
  (`<worktrees>/runs/regression/*/full/result.json`) start with, or when that names none, the
  tracked code files shaped like tests (`*.e2e.*`, `*.spec.*`, `*-spec.*`, `*_spec.*`, `*-test.*`,
  ... or under a `test`, `tests`, `__tests__`, `e2e`, `spec` or `specs` folder):
  `warning: <n> test file(s) are no test files to devloop (<up to 3 of them>): a verifier's cases there are refused and the fixer may change them`
  with the fix `set tests.roots in board/config.json to their folders or globs, e.g. ["<the first one's folder>"] (devloop/README.md, Test files)`.

Doctor checks the PATH of the shell it runs in. A controller run by launchd or systemd has the PATH
its unit gives it, so run doctor with that PATH to check what the controller will find. A missing
command never stops a run by itself (devloop skips it as 'not found' and tries the next command of
the chain), which is why it is found here, before a ticket burns rounds on it.

## Rehearsal (`actl doctor --rehearse`)

`actl doctor --rehearse` shows, before the first ticket, whether the project's tests pass in a fresh
devloop worktree under each environment devloop's agents run in. It prints doctor's usual output
first, then:

- It takes one test run of the machine (`core/slots.take_test_run`, waiting) and holds it until it
  ends; its test runs and adapter commands get `DEVLOOP_SLOT` when a slot was taken. It writes nothing
  into the pool (no ticket, page or event); its logs go under `<worktrees>/runs/rehearse/`.
- It makes the throwaway worktree `<worktrees>/rehearse` detached at the head of devloop.main_branch,
  runs devloop.worktree_setup in it as for any new devloop worktree and prints
  `rehearse: worktree <path> at <main branch> <sha12>`; the worktree is removed before it exits,
  whatever the outcome. A setup that fails prints `rehearse: devloop.worktree_setup failed: <devloop's text>`
  and no environment is rehearsed.
- After the setup and before the first environment it names the gitignored files the worktrees lack.
  `devloop.rehearse_ignored_files` is a list of non-empty fnmatch patterns, default `[".env*"]`, `[]`
  turns the check off; a pattern containing `/` is matched against the file's path relative to the
  project root, one without `/` against its name. Every file that
  `git ls-files --others --ignored --exclude-standard --directory` lists in the main checkout (ignored
  folders such as node_modules/ are not looked into), matches a pattern and does not exist at the same
  path in the rehearsal worktree gives one row, in git's order: `warning: <path> is gitignored and in the main checkout but not in devloop's worktrees after devloop.worktree_setup: builds and tests in agent worktrees run without it  -> fix: copy it in devloop.worktree_setup, or commit a default the tests can use`.
  These rows never change the exit code.
- The steps of every environment: `preflight`, then one `run` per layer. `devloop.rehearse_ids` is
  null (default) or a non-empty object of layer name -> one test id, both non-empty strings, e.g.
  `{"unit": "test_event", "browser": "browser:chromium:test_login"}`; the layers are its entries in
  order. With null there is one layer `base` whose run is all ids of devloop.base_tests (else
  tests.unittest.base); when those are empty too, each environment prints
  `  run: nothing to run (set devloop.rehearse_ids)` instead of a run. Each step runs whatever the
  earlier steps gave.
- The environments: `plain`, first, when any role's chain (the eight roles, chains as devloop starts
  them, a role whose chain does not load left out) holds a command that is not an adapter command;
  then one per account id among the adapter commands, in order of first appearance.
- `plain` runs the steps through devloop's test interface (`core/testrun`) in the rehearsal worktree
  with the environment devloop gives an agent (KEEPDAG_CODE_ROOT set to the worktree); no agent command is
  started.
- An account: its adapter command, as the chain holds it, is started in the rehearsal worktree with an
  empty stdin and devloop.agent_timeout_seconds as its limit, with a folder first on PATH that holds
  stand-in programs named agy, claude and codex (`<worktrees>/runs/rehearse/bin`, each runs
  `devloop/rehearse_cli.py`). The adapter starts the stand-in instead of the real CLI, so the
  stand-in runs with exactly the environment the adapter gives that CLI (for agy, HOME is the account
  folder); it takes its own folder off PATH, runs the same steps and records the results and the HOME
  its tests saw. No real agy, claude or codex program is started. An account the adapter refuses, or a
  run that records no result, prints `environment <id>: cannot run: <the adapter's first output line, or no result>`.
- Output per environment: `environment <name> (HOME=<the HOME its tests saw>): ok` or `... : failed`,
  then one line per step, `  preflight: ok` and `  run <layer> (<ids separated by spaces>): ok`; a step
  that is not green prints the first line of devloop's test summary for it and its log folder instead
  of ok, e.g. `  run unit (test_event): 1 failing: (log <dir>)`. The last line is
  `actl doctor --rehearse: <k> of <n> environments failed` or `actl doctor --rehearse: <n> environments passed`.
- Two worktrees at once: devloop runs two test runs at the same time unless devloop.machine_slots is
  1, so after the environments a layer that passes alone is run in two worktrees together. The step
  runs when devloop.machine_slots is null or a number >= 2, there is at least one layer, and every
  layer passed in the first environment rehearsed; otherwise it prints
  `two worktrees at once: not rehearsed (<reason>)`, the reason being
  `devloop.machine_slots is 1, so devloop never runs two test runs at once`, `no layer to run` or
  `a layer failed alone`. It makes a second throwaway worktree `<worktrees>/rehearse-2` at the same sha
  (devloop.worktree_setup run in it as in the first; removed before the rehearsal exits, whatever the
  outcome) and, for each layer in order, starts that layer's `run` in both worktrees before waiting for
  either, with the environment of `plain` (logs under `<worktrees>/runs/rehearse/pair/`). It prints
  `two worktrees at once: ok`, or
  `two worktrees at once: failed: a layer that passes alone failed while another worktree ran it (fixed ports, or a file outside the worktree that both use)`
  and one line per run that was not green,
  `  run <layer> (<ids>) in <worktree path>: <first line of devloop's test summary> (log <dir>)`.
  A failure means the layer's runs cannot share the machine as they are: two runs bound the same fixed
  port, or wrote the same file outside their worktrees (a lock, a database, a cache). A setup that
  fails in the second worktree prints `two worktrees at once: cannot run: devloop.worktree_setup failed in <path>: <devloop's text>`
  and counts as failed. A failed step makes the exit code 1 and the last line then ends with
  `; two worktrees at once failed`.
- Exit codes: 1 when an environment failed or cannot run, the setup failed, the two-worktree step
  failed, or doctor printed an error row; 0 otherwise; 2 with one line (`actl doctor --rehearse: cannot start: <why>`) when the rehearsal
  cannot start (devloop's settings do not load, no main branch).

## Running the controller and the board as a service

The controller should not be the child of an interactive session that may be ended (Claude Code ended one once when memory ran short). Run `actl run --forever` and the board as a user service: it starts at login, and `AbandonProcessGroup` (launchd) or `KillMode=process` (systemd) keep the issuers, regressions and fixers it started running when the controller stops or restarts; the next controller adopts them. The templates follow the plists of a project that runs KeepDAG under launchd; they are not that project's own files.

Placeholders: `{{KEEPDAG_HOME}}` is the KeepDAG clone, `{{PROJECT_DIR}}` the project, `{{HOME}}` the home folder, `{{NAME}}` the project's name. Fill them into a copy, from the project folder:

    sed -e "s|{{KEEPDAG_HOME}}|$KEEPDAG_HOME|g" -e "s|{{PROJECT_DIR}}|$PWD|g" -e "s|{{HOME}}|$HOME|g" -e "s|{{NAME}}|$(basename "$PWD")|g" template > file

```xml devloop-launchd-controller
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.keepdag.{{NAME}}.controller</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>{{KEEPDAG_HOME}}/bin/actl</string>
    <string>-C</string>
    <string>{{PROJECT_DIR}}</string>
    <string>run</string>
    <string>--forever</string>
  </array>
  <key>WorkingDirectory</key>
  <string>{{PROJECT_DIR}}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>{{HOME}}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>LANG</key>
    <string>en_US.UTF-8</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>
  <key>AbandonProcessGroup</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>300</integer>
  <key>ExitTimeOut</key>
  <integer>600</integer>
  <key>StandardOutPath</key>
  <string>{{HOME}}/Library/Logs/keepdag/{{NAME}}-controller.log</string>
  <key>StandardErrorPath</key>
  <string>{{HOME}}/Library/Logs/keepdag/{{NAME}}-controller.log</string>
</dict>
</plist>
```

```xml devloop-launchd-board
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.keepdag.{{NAME}}.board</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>{{KEEPDAG_HOME}}/bin/actl</string>
    <string>-C</string>
    <string>{{PROJECT_DIR}}</string>
    <string>board</string>
    <string>serve</string>
    <string>--port</string>
    <string>8765</string>
  </array>
  <key>WorkingDirectory</key>
  <string>{{PROJECT_DIR}}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>{{HOME}}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>LANG</key>
    <string>en_US.UTF-8</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>
  <key>AbandonProcessGroup</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>300</integer>
  <key>ExitTimeOut</key>
  <integer>600</integer>
  <key>StandardOutPath</key>
  <string>{{HOME}}/Library/Logs/keepdag/{{NAME}}-board.log</string>
  <key>StandardErrorPath</key>
  <string>{{HOME}}/Library/Logs/keepdag/{{NAME}}-board.log</string>
</dict>
</plist>
```

```ini devloop-systemd-controller
[Unit]
Description=KeepDAG controller for {{NAME}}

[Service]
ExecStart=/bin/sh {{KEEPDAG_HOME}}/bin/actl -C {{PROJECT_DIR}} run --forever
WorkingDirectory={{PROJECT_DIR}}
Environment="PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin" "LANG=C.UTF-8"
Restart=on-failure
RestartSec=300
KillMode=process
TimeoutStopSec=600

[Install]
WantedBy=default.target
```

```ini devloop-systemd-board
[Unit]
Description=KeepDAG board for {{NAME}}

[Service]
ExecStart=/bin/sh {{KEEPDAG_HOME}}/bin/actl -C {{PROJECT_DIR}} board serve --port 8765
WorkingDirectory={{PROJECT_DIR}}
Environment="PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin" "LANG=C.UTF-8"
Restart=on-failure
RestartSec=300
KillMode=process
TimeoutStopSec=600

[Install]
WantedBy=default.target
```

PATH: put first the folder of every agent command the project uses (`dirname "$(command -v claude)"`, the same for codex and agy); launchd's own PATH is only /usr/bin:/bin:/usr/sbin:/sbin. In the units, every variable goes in ONE `Environment=` line (a repeated key fails a strict parser); systemd output goes to the journal.

**macOS (launchd).** `mkdir -p ~/Library/Logs/keepdag`. Save the files as `~/Library/LaunchAgents/com.keepdag.<name>.controller.plist` and `com.keepdag.<name>.board.plist`, then `plutil -lint <file>`.

- Load: `launchctl bootstrap gui/$(id -u) <file>`
- Status: `launchctl print gui/$(id -u)/<label>`
- Stop and unload: `launchctl bootout gui/$(id -u)/<label>`
- Restart only the controller: `launchctl kill TERM gui/$(id -u)/<label>`, then, once `launchctl print` says it is not running, `launchctl kickstart gui/$(id -u)/<label>`.

**Linux (systemd user units).** Save the files as `~/.config/systemd/user/keepdag-<name>-controller.service` and `keepdag-<name>-board.service`. Then:

- `systemctl --user daemon-reload`
- `systemctl --user enable --now <unit>`
- `systemctl --user restart <unit>` (KillMode=process: only the main process gets SIGTERM)
- `systemctl --user stop <unit>`
- `journalctl --user -u <unit> -f`
- `loginctl enable-linger "$USER"` so it runs without a login session.

**Exits.** A stop by SIGTERM ends the controller with `exit 0` and neither manager starts it again. Any other exit is restarted after 300 s. A controller that stopped itself on an error (exit 2 or 3) wrote a page first; that page is written only while no unread one of the same kind and subject is in the inbox, so a cause that persists across restarts leaves one page (a new one only after it was acked). Under `--forever` a verified group blocked by local changes in the main checkout and an issuer that cannot be spawned no longer stop the controller (see **Contracts**, exit codes). `ExitTimeOut` / `TimeoutStopSec` 600 give the current tick time to finish before the manager forces it. A manually started controller is stopped by sending SIGTERM to the pid in `<worktrees>/controller.lock`. The lock is an exclusive flock on that file, held for as long as the controller runs; the file stays after the controller stops, emptied (0 bytes), so an empty file means no controller.

**Pulling KeepDAG.** The controller records the KeepDAG commit it runs from (`git rev-parse HEAD` in the KeepDAG folder its code runs from, or null when that folder is not the top of a git checkout) as `keepdag_sha` in the stamp of `<worktrees>/controller.lock`, beside `pid`, `host`, `boot` and `started`. At the start of every tick it reads that HEAD again; when both readings are shas and differ (a `git pull`, a landing in KeepDAG itself), stderr gets one line, `ticket_controller: KeepDAG moved from <old sha12> to <new sha12>: no new issuer or job starts; restarting on the new code once the jobs this controller started have ended (<n> running)`, and no page is written. A HEAD that cannot be read never begins a restart, nor does a move that changed only files no process loads (`home_version.NOT_LOADED`: `docs/`, `memory/`, the tests, the READMEs, `CHANGELOG.md`, `CLAUDE.md`): dispatch goes on. From then on no ticket is dispatched, no regression, fixer or memory keeper starts (a fix round that comes due is recorded with `fix_retry`, as while memory is short), a verified group is not landed (it stays verified) and a held release is not resumed; collecting ended jobs, the one run more of a release that exited 1, placing ready tickets into groups, closing open groups, merging main into waiting branches, pages and reminders go on. Jobs started by an earlier controller neither hold the restart nor are stopped. Once none of the jobs this controller started is running, it releases the lock (emptied) and replaces its process image with `<python> <keepdag>/devloop/ticket_controller.py` and the arguments it was started with: the same pid, cwd and environment, so a service manager sees no exit. The new code takes the lock again (with the new `keepdag_sha`), prints its start lines and lands what waited. A run without `--forever` restarts the same way instead of ending idle; a SIGTERM before the restart ends it as usual (exit 0). When the replace fails, the controller prints `ticket_controller: cannot restart on KeepDAG <new sha12>: <error>`, writes one decision page (ref `controller`, `the controller stopped: ...`) and exits 2. In KeepDAG's own project every landing and every commit to its main that changes code also moves the HEAD, so each one starts such a wait, during which nothing new is dispatched until this controller's issuers have ended.

## Project settings (`board/config.json`, key `devloop`)

Every key of `board/config.json`, with its type and default as the code has them: `docs/CONFIG.md`;
a complete example: `templates/project-config.example.json`.

`release` is required (every project ships a release script; the controller only calls it, with
`DEVLOOP_RELEASE_SHA`, `DEVLOOP_GROUP`, `DEVLOOP_TICKETS`, `DEVLOOP_RELEASE_DIR` set; it runs in a throwaway checkout that is removed afterwards, so anything it produces goes to `$DEVLOOP_RELEASE_DIR` = `<worktrees>/runs/release/<group>/`, which devloop never empties; its whole output is kept in `<worktrees>/runs/release/<group>.log`, named on the group as `release_log` and in the page) and is stopped after `release_timeout_seconds` (default 3600). The release runs as a background job (`devloop/release_job.py`, its result and log under `<worktrees>/runs/release-job/<group>/`) started once the group and its tickets are written landed with `release` "pending"; the controller goes on dispatching and verifying meanwhile and collects the job on a later tick, which writes the group's `release` and the page; a release job that ended without a result (or a landed group with `release` "pending" and no job) becomes `release` "failed" with one decision page and is not run again (D-080). A release that exits 1 at landing (the product failed a check; this does not apply after it printed `devloop-stage: deployed`, see **Deployed**) has the opener open a fix ticket for it (`ticket_creator.py --by controller --origin '{"kind": "release", "group": ..., "sha": ...}'`; none while a ticket opened this way is still open, its number goes on the page instead) and then runs once more on the same sha (one more release job); the controller waits for that opener run (minutes) when it collects the first job, and the rerun decides the group's `release` and page; it changes nothing on main or in the release. Every other outcome runs once (see **Release exit codes**). Everything else has a default:
`pool` (default `<keepdag>/pools/<project>`), `max_parallel` 2, `max_rounds` 3,
`issuer_timeout_seconds` 10800, `agent_timeout_seconds` 3600, `main_branch` "main",
`remote` "origin" (null = do not push), `worktrees` (default `../<project>-devloop`),
`agents.default` (the shared chain every role runs, D-116; see Shared chain and role settings),
`agents.<role>` (a role's own chain, its override; prompt on stdin), `roles.<role>` (that role's effort,
and the simple roles' model),
`memory` (D-088 / D-109: the folder of the memory files; default `<root>/.devloop/memory`, a local git repository of its own; a relative path is against the project root, and a folder inside the project root that has no `.git` of its own is not used: devloop warns and uses the default; see Memory).
The default `pool` is named after the project folder, so two projects whose folders share a name would share it; the first devloop command records the project root in `<pool>/.git/devloop-root` and a command from another root refuses the pool, naming both roots; give one project its own `pool` (`devloop.pool`). The default pool lies inside KeepDAG's checkout and is gitignored there, so `git clean -x` in KeepDAG deletes a pool that has no remote, with its tickets and memory; give the pool a remote or a folder outside KeepDAG (`actl doctor` warns).
`accounts_dir` (#184: the accounts registry; null = `~/.keepdag/accounts`; an absolute path or one starting with `~/`, outside every repository; see Accounts and keys).
`sandbox` (#44: `"off"`, null (default: off, but `"auto"` in the stable phase, #48), `"auto"`, `"bwrap"` or `"sandbox-exec"`: agents write only their working directory, run dir, temp dir and account folder) and `sandbox_writable` (more writable paths, absolute or `~/...`; default `[]`); see Write sandbox.
Tests run through the project's existing test interface (`tests.preflight`, optional `tests.quick`, `tests.run`, `tests.full`; `scripts/testiface.py`).
`hard_block.paths` / `patterns`: a ticket whose own change touches them stops before merging (what it merged in from main does not count). The opener's prompt lists them; a ticket whose outline, test_plan or acceptance matches a pattern is opened only with `hard_block_approval` (why it needs the user's approval at merge), which the created page shows; the main session records that approval with `tickets.py approve N --page P`, which lets exactly the listed change merge. The stop's page and the ticket's `stuck.hard_block` list each hit path and each matching added line (file, text, patterns) and the fingerprint of the ticket's own change (sha256 over its inspected paths, added and removed lines), which a replay onto a newer target (D-098) does not change.

**Manual check** (#45). A ticket field `verify` is `"tests"` (the default when it is left out) or
`"manual"`; the opener sets `"manual"` only when the request asks for it or the result has no check
a program can make (layout, visuals, feel, exploration), and then `needs_verifier` must be false
(the hand-in is refused otherwise). A manual ticket gets no verifier, no acceptance cases and no
red check; the worker writes its own unit tests where a test can check something, and the ticket
merges into its group as one without a verifier does. hard_block still applies first: a manual
ticket whose change touches it stops at merge as any other. The group's regression runs as usual
(the project's tests still run). Once it is green and the branch contains main, a group with a merged
manual member does not land: it becomes stuck with `manual_wait` = the verified sha and one decision
page (ref the group) listing the manual tickets, `git diff --stat <main>..<sha>` (at most 40 lines)
and the preview line; its options are `group-ready` (land it: `actl tickets ready gN`) and
`group-cancel`. A merged ticket is frozen, so a change after the look is a new ticket
(`actl new --request "..."`) after cancelling the group, or after landing. The approval
(`manual_ok`) holds while every commit since that sha which main lacks is a merge commit (main merged
in); any other new commit on the branch asks again. Optional `devloop.preview_command` (default null;
otherwise a non-empty shell command): run with `sh -c` in the worktree `<worktrees>/preview-<gid>`
at the verified sha (not set up by `worktree_setup`; kept until the group lands, so a file path it
prints stays valid), cwd = that worktree, stopped after 60 s; what it prints (a URL or a file path,
at most 2000 characters, kept in `<worktrees>/runs/preview/<gid>/preview.log`) is the page's
`Preview: ...` line. A command that fails or runs out of time is named on that line with its rc and
log, and the page comes all the same. A command that starts a server must detach it with its output
redirected, or it counts as running until the time limit.

`devloop.no_reverify_paths` (D-090; default `["memory/", "docs/DECISIONS.md", "docs/HANDOFF.md"]`,
a project's list replaces it, `[]` turns it off; the `devloop.memory` folder inside the project always counts, #39; since D-109 that is a gitignored repository of its own, so it never shows in main's diff): when main moved after a group was verified and
every file main changed since (`git diff --name-only --no-renames <merge-base> <main>`) is one of
these paths or under one of these folders, the controller merges main into the integration branch
itself (a `--no-ff` merge commit in a throwaway worktree) and lands that merge without a second
regression and without a fix round. A move that touches anything else is merged the same way
(#72, below) and the merged branch is verified again without a fix round; only a conflict, a clean
merge that takes a test line both sides changed the same way, or any other merge failure costs a fix
round: auto_fixer's merge step merges main (the merger resolves a conflict or reviews those lines,
see **Merge step**), then the regression runs again - unless the branch then holds the sha the last full
regression was green on and differs from it only in these paths (main conflicted only there): that result
still holds, and the group lands without another one (`still_verified`; the same after a merge by hand and
`actl tickets ready gN`). When `devloop.merge_tests_clean` is true (the
default) and the group has a merged ticket with a test id, the controller does not commit a clean
merge of a code change itself either: the merge step commits it after the merged tickets' own tests
pass on it (#74), in a round that is not counted when they do (auto_fixer exit 7). The docs-only
merge above is not gated. The same holds before landing (#106, `core/noreverify.py`): when main brings an
open or red group's branch nothing but these paths, the tick merges it without the merge step, so the
group's tickets start at once; and a ticket whose target moved only in these paths while it was checked
takes it in and merges without running its tests again (event `tests not run again`).

`devloop.notify` (default `null`): a shell command started once, detached, for every new `decision`,
`env` or `idle` page (not `created`, `landed` or `cancelled`), right after the page file is written.
It runs in the project root with the variables `DEVLOOP_PAGE_KIND`, `DEVLOOP_PAGE_SUBJECT` (the
ticket or other ref), `DEVLOOP_PAGE_TEXT` (the page's first line) and `DEVLOOP_PAGE` (absolute path
of the page file) added to the environment. Nothing waits for it: its output is appended to
`<worktrees>/runs/notify.log` and a failure is ignored. macOS notification:
`"notify": "osascript -e 'display notification (system attribute \"DEVLOOP_PAGE_TEXT\") with title (system attribute \"DEVLOOP_PAGE_KIND\")'"`;
phone push with ntfy.sh: `"notify": "curl -s -H \"Title: $DEVLOOP_PAGE_KIND $DEVLOOP_PAGE_SUBJECT\" -d \"$DEVLOOP_PAGE_TEXT\" ntfy.sh/my-topic"`.
In the shell command itself (before JSON escaping) read the variables quoted, as in `curl -s -d "$DEVLOOP_PAGE_TEXT" ntfy.sh/my-topic`.

`devloop.handoff_wait_minutes` (default `30`, a number of minutes > 0; `null` = off: issuers wait
as before): when every command of an agent's chain is parked and the earliest reset is more than
that many minutes away, or never comes (only `needs_login` records), the issuer does
not wait: it hands its ticket off by itself as `actl tickets handoff` does (work kept as a WIP
commit, the round not counted, event `handed off` with `auto` true) and marks it `parked`, so the
controller holds it `ready` until a command of that chain is free. `no_credit` records do not count:
a chain parked only by them waits for the earliest re-check and is never handed off. A park that
needs a login also writes one `env` page, unless this project's inbox already holds an unread
`login-<key>` page for each command that needs one (F-13: that page closes by itself; it is written
only in the project whose run parked the account). That page is one per parked chain
(`parked-<role>`), not one per ticket or handoff: while it is unread, later handoffs of the same
chain write nothing, and the chain's next hand-in closes it by itself (#99). Only issuers hand off; auto_fixer and memory_keeper keep
waiting.

`devloop.no_credit_recheck_hours` (default `6`, a number of hours > 0; #33): a command whose run
says its credit balance is too low is skipped by every chain start on the machine for this long
and then tried once more (see "No credit" under Agents, models and tests); a failure that says so
again skips it this long again, with no second page.

`devloop.availability` (default `null`, a shell command; #53, D-119) and
`devloop.availability_ttl_seconds` (default `300`, a number of seconds >= 0): an availability probe
the project provides, asked before a role's chain is picked; see "Availability probe" under Agents,
models and tests.

`devloop.max_unmeasured_red_checks` (default `2`, a whole number >= 1): a red check that ends
unmeasured (the test interface could not run the verifier's cases on the code before the change) is
a free round; when it has ended unmeasured in that many rounds in a row, the ticket is stuck with
reason `env` and one `env` page that names the red-check log `<worktrees>/runs/<id>/red-check/run.log`
and its last 15 lines.

`devloop.max_same_red_checks` (default `2`, a whole number >= 1): when the red check rejects the
verifier's cases for the same reason, with a case id in common, in that many rounds in a row, the
issuer runs the opener's revision of the ticket itself (source `red check`) instead of sending the
cases back again, with the outcomes of a revise hand-in: the ticket revised; the ticket kept, with
the opener's note as the verifier's next feedback; or a question to the user. Rounds whose only
problem was the red check do not count toward `devloop.max_rounds`.

`devloop.max_unfinished_rounds` (default `2`, a whole number >= 1, or `null`; #77): when the same
test limit (its name and seconds) cuts the case run or the unit run before merging in that many
rounds in a row (free `unfinished` rounds), the ticket is stuck with reason `timeout` and one
decision page, instead of running the same selection into the same limit until the round cap. The
page gives each of those runs (round, ids run, ids carried over, seconds, ids passed), their total
time, the time the whole selection needs at their pace and a value to set for the limit
(`tests.timeout_seconds.run`): that estimate plus a quarter, rounded up to whole 5 minutes, at
least 5 minutes over the limit (twice the limit when no id passed). Its options: retry (after
raising the limit), revise, cancel. A run the issuer's own time left cut does not count (that ends
as the issuer's timeout). `null`: the free rounds go on to the round cap, as before.

`devloop.affected_tests` (default `10`, a whole number >= 0; `0` = off; #58, #59): before merging,
the issuer also runs at most this many existing test files that name a function or an old string
the ticket changed (see "Before merging" under Agents, models and tests); when more match, the files
with the most matches run and one `affected tests skipped` event counts the rest. A file holding
another ticket's recorded acceptance cases (`T<n>Acceptance`) is taken first and does not count
against this cap (L6b). Of those files,
only as many (most matches first, whole files) run as keep the ids `select` maps them to at 200 or
fewer (`core/affected.py` `MAX_IDS`; the rest counted by another `affected tests skipped` event).
This setting does not limit the selected run (#95).

`devloop.affected_tests_seconds` (default `300`, a whole number of seconds >= 1; #59): the time
limit of the affected run and also of the selected run (#95), each with its own full limit. Each
gets less when the issuer has less time left than that plus a margin for the merge (180 s, at most
a quarter of `devloop.issuer_timeout_seconds`); making the base worktree (its `worktree_setup`) and
the rerun of a run's failing ids on the base get what is left of that run's limit. A run that does
not finish in it is not counted against the worker (one `affected tests not counted` or `selected
tests not counted` event). The same margin is kept by the case and unit runs before merging, whose
own limit is the issuer's time left. A project with a browser e2e layer typically needs more than
the `300` s default (for example `900` or `1200`) so selected and affected browser runs finish
instead of being cut short.

`devloop.notify_remind_hours` (default `2`, a number of hours > 0; `null` = no reminders) and
`devloop.notify_remind_max` (default `3`): while a controller runs, every unread `decision` or `env`
page is pushed again through `devloop.notify` once that many hours have passed since its last push
(or since its `at` before the first reminder), at most `devloop.notify_remind_max` times. Each reminder
appends its time to the page key `reminded` (a list of times) and sets `DEVLOOP_PAGE_TEXT` to
`waiting <h>h <m>m (reminder <k> of <n>): ` followed by the first line of the page's text, where the
wait counts from `at`. Reminders come only from a running controller: `actl run --forever` sends them
all the time, a run without `--forever` only while it runs, and with no controller running nothing
reminds. A reminder never answers or acks a page; the page stays unread and none of its options runs.

The controller follows main itself (#72): before a group's next regression, every integration
branch whose group is not landed, cancelled or verified, has no job running and exists gets main
merged in - moved straight to main when it has no commits of its own, otherwise a `--no-ff` merge
commit made in the throwaway tree `main-<group>` and compare-and-swapped onto the branch. One group
event names main's sha; a clean merge changes neither state nor fix round. A conflict leaves the
branch as it was, is not retried for the same main sha (`main_tried` on the group), and starts
nothing until the group is due for its regression (pr or fixing, no job, not paused under
`--forever`): then auto_fixer runs with a main-moved report instead of the regression, counted as a
fix round (at `devloop.max_rounds`: stuck "main kept moving" and a decision page).

**Merge step** (#67, gated by the tickets' own tests since #74). Every fix round whose branch lacks
main starts with auto_fixer's merge step (`merge_main`), before any fixer: `git merge --no-ff
--no-commit` of main's sha in the fix worktree (diff3 conflict style, rerere off;
`core.merging.start`). It took a line both sides changed the same way in a test file
(`core.cases.is_test_path` with the project's test roots) that has a sum (below)? git takes such a
change once, so a counter both sides bumped from 108 to 109 stays 109, which is right when both
sides set the same value and wrong when each side added its own item; such a merge is left
uncommitted for the merger to **review**. On a conflict or a review git's own result is recorded
first (`core.merging.Snapshot`: the stage-0 index and each conflicted or reviewed file's text, the
conflicted ones with their markers, saved as `runs/fix/<gid>/r<round>/merge-<n>/git-merge.json`).
The `merger` agent (`prompts/merger.md`, with its role memory like every role) combines both sides'
intent: each conflict hunk as both sides' changes together, each listed line decided (two
independent increments: their sum; the same value set twice: leave it), and any edit outside the
hunks the combination needs (renumbering a migration both sides numbered the same, a version
constant, a count); a ruling of the main session (below) is its to follow wherever it points. It
runs the tests of the files it touched and commits one merge commit (a merge left staged, or
untouched in a review, is committed for it, with every tracked file it changed).

The merge then has to pass, in order (the user's rule, #74: "the merging agent must put the branch
at the right position and run each ticket's own tests before it goes to the regression"):
- `core.merging.check`: it is one commit whose parents are the branch head and main's sha, and no
  file it touched holds conflict markers;
- `core.mergegate.hard_hits`: no line the merger wrote itself (`core.merging.own_edits`, what
  neither side nor git's merge has) is under a `hard_block` path or matches a `hard_block` pattern -
  a hit is a decision page, as a ticket's would be;
- `core.mergegate.run`, the gate: every merged ticket of the group (state `merged`, its group this
  one) has its own tests run on the merged result in one `run <ids>` in a test slot - its
  acceptance cases (`cases.run`) and the unit ids its issuer's last gate before the merge ran
  (`unit_ids`, written when it merged; a ticket merged before that field existed uses the ids of
  the unit run its issuer kept under `runs/<id>/unit`). A red row is run again on the group head
  before the merge in a throwaway worktree, and a row that fails there the same way was red before
  the merge (#64's reading, `testrun.red_before` with `same`): it is listed on the event and the
  page, not held against the merge. A run that gives no verdict (environment, unmeasured, nothing
  finished) is no pass.

`core.merging.audit` (D-132's line audit) still runs, but only as information: its findings - text
outside the hunks that differs from git's, a hunk line from neither side, a number other than the
sum - are recorded on the merge's group event (`findings`, with `edited`: the merger's own lines,
`tests`, `failing`, `red_before_merge`), and refuse nothing.

Where the merge is made (#93): every step above runs in the fix worktree on a detached HEAD at the
branch head (`pre`), never on the branch. A merge that passed is published with
`Git.move_ref(branch, merge, pre)`, the compare-and-swap the issuer and landing use, and only then
is its group event written. So the branch never holds an unproven merge, nothing is ever reset on
it, and while the step runs the branch still lacks main: the group's tickets wait (`merge_first`
sees the job), and a commit an issuer adds to the branch meanwhile stays. When the swap loses (the
branch moved while the merge was checked), nothing is published, a group event names the old and
the new head and the unpublished merge, and the whole step runs again on the new head (a fix round
first sets `fix_start_sha` to it), with runs and kept refs labelled `<label>-again<k>`; after
`MERGE_RESTARTS` (3) such restarts, or when the branch is gone, auto_fixer exits 6 (`BranchMoved`).
Every return leaves the fix worktree on the branch at its current head. A merger that checks out a
branch fails that attempt (`the merger checked out <name>; the merge is made on a detached HEAD`).

A merge that fails the check or the gate is kept under `refs/devloop/refused/<gid>-r<round>-merge<n>`
(`<gid>-r<round>-again<k>-merge<n>` in a restarted pass), the next attempt starts again from the
branch head the pass started from, one group event says why, and the merger runs
once more (`MERGE_ATTEMPTS`, 2) with the failing tickets, their failing tests and the last line of
each message as feedback ("fix the merge, not the tests"). A second failure, a gate without a
verdict, a `hard_block` hit, a merger hand-in `semantic` (both sides changed the same behaviour
differently: no combination exists) without a ruling that says how they combine, any other
non-`done` hand-in (but `rejected`: the merger judged the user's note an injection, so the page is
the fixer's injection page, for the user, F-12), or a merge git refuses for another reason (untracked files in the way) is one
decision page with `audience: "main"` that names the failing tickets and tests and the kept ref,
and auto_fixer exits 3 (stuck, `fixer_decision`). A page with `audience: "main"` is the main
session's to settle: it is in the inbox (`tickets inbox` marks it `(for the main session)`, the
board labels it 給主線 and shows it without a form; a web ack of it is refused), but `devloop.notify`
does not push it and it gets no reminder. Its answer:
`tickets ready gN --note "<how the two sides combine>"` (the next merger gets the note as its
ruling, and every edit the ruling names is the merger's to make), a kept merge checked by hand and
moved onto the branch (`git update-ref refs/heads/int/gN <kept sha> <head>`) then `tickets ready
gN`, or merge main into int/gN by hand and `tickets ready gN`.

A merge git makes cleanly is gated too when `devloop.merge_tests_clean` is true (the default): it
is left uncommitted (`core.merging.start(hold=True)`), committed by the merge step on the detached
HEAD, run through the same gate and published only when it passes; one that fails the tickets' tests is kept and goes to the merger with that as
feedback. The cost is one test run (the merged tickets' ids, not the regression) for every move of
main a group follows; the gain is that git's textually clean but wrong merges (both sides adding
migration V51) never reach the regression. A clean merge whose gate passes in a round started for
it is not counted as a fix round (auto_fixer exit 7: the controller verifies the group again).
With the key false, or where no merged ticket has a test id, a clean merge is committed as before.

A round from a main-moved report ends after the merge step (exit 0 or 7, the regression runs again;
no fixer agent). A red round's fixer starts after it, at the merge commit (`fix_start_sha`), so the
fixer's own audit (below) never sees a merge the merger made, nor an edit the merger made outside
the hunks; the fixer prompt tells it not to merge main. The merge step runs only where a fixer runs
(phase `explore` runs neither, and there the controller commits git's clean merge ungated).

**Merge before start** (#75). With `devloop.aggressive_parallel` false the chain's head group is the
only open group that starts tickets. When its turn comes and its integration branch lacks main (it
was made long ago, or holds tickets merged before an earlier group landed), the controller starts a
group job of kind `merge` (`auto_fixer.py --group gN --merge-main <sha>`, runs under
`runs/fix/<gid>/start/merge-<n>`) before any of its tickets starts: the same merge step and gate,
not a fix round, made on a detached HEAD and published by compare-and-swap as in **Merge step** (refs
`refs/devloop/refused/<gid>-start[-again<k>]-merge<n>`); the branch lacks main until the merge passed,
so no ticket of the group starts while the job runs. It starts only while no member runs and a ready
member could start. When the branch carries main afterwards the tickets start on it (event `main <sha> merged into int/gN before
its tickets start`); a merge that paged sets the group's `merge_wait`, its tickets wait (the idle
page says so) and `tickets ready gN [--note ...]` drops it and merges again. `merge_wait` holds the
group open only while a ready member can still start (F-04): once none is left (every member merged,
stuck or gone) the group goes on as any open group does, and that same write drops `merge_wait` and
closes its page (acked by `devloop (merge wait dropped)`). With groups in
parallel a group's branch is made from current main at its first start, and an open group follows
main as before (its clean merges are not gated: an open question of throughput, see #74).

A ticket's group is written when it is opened, and the controller only follows it (issue #6
part 2). The opener chooses it (issue #6 part 3): every DAG entry of its hand-in is
`{"depends_on": [...], "group": G}`, G being an open group's id (the ticket is appended to its
members, event `member #N added by the opener`) or a new-group placeholder `new-g<n>` (tickets naming
the same placeholder share one new group; new groups are made at the end of the chain in the order
their placeholder first appears in `tickets`, first event `opened by the opener for #N, #M`), all in
the same pool write as the tickets; the opening makes no git branch, and `dag.json` keeps only
`depends_on` per ticket and keeps the file's other top-level keys (`first_ticket_id`, `group_after`). The opener's prompt has a `## Groups` section after `## Current DAG`, which holds the tickets not landed or cancelled and their direct dependencies (the hand-in is checked against the whole DAG): the chain, one
line per group not landed or cancelled with its state, whether it takes new tickets and its members.
A hand-in is refused, with nothing written, when an entry has no group, names a group that does not
exist or is not open, or places a ticket so that the group order becomes a cycle (the pool's tickets plus the
new tickets in their groups, new groups made last; the sentence is `<key>: group <g> makes the group
order a cycle: g1 -> g2 -> g1`; a landed or cancelled dependency or one without a group imposes
nothing); the check runs on the snapshot and again inside the pool write (a group that went
to pr meanwhile). The sentences go to the opener's one retry; a second refusal is the decision page
`the opener could not produce valid tickets:`. Openers run at the same time (D-154): several
`actl new` may open tickets in one project at once. Their pool writes take the pool lock one at a
time (ticket and group ids are allocated inside it), and the write also checks that the placement
saw the pool: the opener remembers the ticket ids of the snapshot its prompt was built from, and when
the pool at write time holds a ticket outside them that is not landed or cancelled, nothing is
written. A placement run then decides the hand-in's `group` and `depends_on` again: the creator role
and agent config with a short prompt (the role card and the rules for the DAG, the hand-in, the
tickets written since with their title, objective, outline and group, the current DAG part and
`## Groups`), handing in `{"kind": "placement", "dag": {...}}`; the ticket content is fixed and its
cost row joins the opener's. A placement run that hands in nothing usable, or a placement the
hand-in checks refuse, keeps the placement before it. The write is then tried again; after 3
placement runs (`ticket_creator.PLACEMENT_RUNS`) the last placement is written if the structural
checks pass, and the created page adds `the placement may be stale: #N appeared after the last of 3
placement runs`. A structural refusal at the write goes to the retry as before. An opener's runs
are `<worktrees>/runs/creator/<time>-<pid>-a<attempt>` (its placement runs `...-a<attempt>-p<n>`),
so two openers started in one second never share a run folder (prompt, code map, result). The reviser may change a ticket's depends_on and
group through the hand-in's `dag` (`{"depends_on": [ids], "group": "gK"|"new"}`, each key optional),
in the same pool write and under the refusals of `actl dag` except 'mentions #M'. A ready ticket starts only in its own group
while that group is open, once each dependency is landed or merged in the same group and, with a
landed one, the group's branch contains main or does not exist yet; the controller makes the branch
from main's current sha right before the first start and records that sha as the group's `base`. When more tickets can start than there are free slots, they are taken by their group's place in the chain (`core/chain.order`; tickets of groups outside the chain last) and then in DAG order inside a group. With `devloop.aggressive_parallel` false only the first group in the chain starts tickets (see "Groups in parallel" below).
A stuck member holds its open group (D-097): while a ticket not cancelled depends on it directly,
or another member is neither merged nor cancelled, the group waits for the decision on it - it is
not closed, no member is moved out, and a ready ticket that depends on it can still start once it
is decided (it counts like a ready dependency in its own or an earlier group in the chain; a ready dependency
counts only while it can itself still start: its own group is open and its own dependencies pass the
same test, and a dependency cycle never does). An open
group with no running member, no ready member that can still start and no stuck member that holds
it goes on: its stuck members leave it with no group (event `member #N left: stuck, nothing depends
on it and no other member of gK is unfinished (D-097)`), its ready members leave it (each gets one decision page, ref its id, saying what it waits for;
it waits for `actl dag move N --to gK|new` or a cancel), then it
becomes pr (a merged member remains), stuck (other members remain) or cancelled (none remains); a
group with no members left is cancelled. Existing pools: a ready
ticket written before this change has no group and gets a group of its own at the end of the chain,
one group each, in ticket order, once its dependencies allow (each is landed, running, merged, or
ready in an open group; first event `opened for #N, which had no open group`), so nothing is lost;
only those are adopted: a ticket that left its group, or whose group is not open, waits for
`actl dag move N --to gK|new` (D-097 3; the idle page says so). Putting a ticket back to ready is
the main session's decision on it (`--decision retry`, a user revise ending ready, `tickets ready N`,
`tickets approve`, issue #55): a ticket whose group is not open leaves it and, with no group then,
becomes the only member of a new group at the end of the chain (event `opened for #N, back to ready
with no open group`), under the check `actl dag move N --to new` makes; when that check refuses (the
group order would be a cycle) it stays without a group, the command prints `#N has no open group:
place it with actl dag move N --to gK|new`, and `tickets list` shows it as `no group` with that hint. The group-size setting and the DAG's `verify` are
gone; a config or `dag.json` that still has them is accepted.

Groups form one chain (issue #6, D-144): groups exist to separate the work that can be done in
parallel from the work that carries a parallel risk (D-154). A group's tickets are built at the same
time and checked by one regression; tickets with no parallel risk between them (changes that would
not conflict or break each other built from the same base; a dependency alone is none) share a group
however unrelated, and a second group only keeps apart tickets that carry one (the opener decides,
by the rule in its prompt), and the groups form one straight chain whose order
comes only from edges, so a group id is only a name and its creation time is no rule. Group B
waits for group A when a ticket of B depends directly on a ticket of A, neither ticket nor group
landed or cancelled. Group B also waits for group A when dag.json's `group_after` lists A under B
(D-099: `{"B": ["A"]}`). A `group_after` edge passes through a landed or cancelled group (B after
cancelled C, C after A: B waits for A), so cancelling a group in the middle does not break the
chain. Every new group gets such an edge to the chain's tail when it is made (`core/pool.new_group`:
the opener's new groups, `actl dag move N --to new`, a ticket put back to ready with no open group,
adoption), the last group of the chain among the groups not landed or cancelled; the opener's new
groups of one hand-in join in the order of the dependencies among their tickets. Each group comes
after every group it waits for that is not placed yet (pulled ahead, recursively), so a dependency
moves its group ahead (g75 before g63); the creation key (`created`, then the id in natural order:
g2 < g10, g62 < g62a < g63) only breaks ties no edge decides (a pool written before D-144) and
orders the finished groups for `core/chain.sequence`; a cycle (only hand edits make one) is broken
without an error. `actl dag chain` prints the chain and the neighbours in it no edge links;
`actl dag chain --set` rewrites the whole chain (below); `actl doctor` prints both. A group's `queued`
field (written by #81, D-143, which D-146 removed) is ignored. A group in pr or fixing
starts its regression, a main-moved fix round or a retried fix round only when
every earlier group is landed or cancelled, so a group that waited merges main once and runs its regression once;
following main goes on while it waits, and landing a verified group is not gated. A stuck group
with no merged ticket holds no one (it has nothing to verify or land); a stuck group with a merged
ticket, or a paused one, holds every later group until it lands or is cancelled. A group that
only waits does not keep a controller without `--forever` running: it ends with the idle page.

**Groups in parallel** (`devloop.aggressive_parallel`, #66, D-145, default `false`; the old name
`devloop.groups_in_parallel` is still read when the new key is absent, both set with different values
is a config error, and `actl doctor` warns to rename it). The chain above orders regressions and
landings; ticket starts are a separate choice:

- `false` (the default since D-145; a file that sets neither name is sequential): a group's tickets
  start only once every group before it in the chain (`core/chain.sequence`, so the DAG and
  dag.json's `group_after` order it) is landed or cancelled, that is finished, its regression green
  and landed; only the first group of `core/chain.order` starts tickets (`core/chain.start_wait`),
  and every `max_parallel` place goes to it. Its `int/gN` is then made from a main that already holds
  the earlier groups, so groups never conflict with each other. It is slower: nothing starts while
  the first group runs its regression, its fix rounds or its landing (D-145: less parallelism is
  accepted for stability). Here a stuck group counts even without a merged ticket (its tickets may
  still merge after the decision): decide or cancel it to let the next group start.
- `true` (aggressive parallel, the behaviour before D-145): a ready ticket of any open group may
  start early, and the `devloop.max_parallel` places are shared by every open group (taken in chain
  order). Each `int/gN` is made from main at its group's first start, so two groups that change the
  same lines both start from the same main and the later one must merge main after the earlier
  lands. That happens in the tick of the landing (`follow_main`); when main conflicts, or its merge needs a
  review, the merge step starts at once beside the running tickets (`merge_late`, #109). A ticket is merged into
  its `int/gN` only once that branch holds main: until then it waits (`wait_for_main`, at most
  `slot_wait_seconds`, not counted as its time; then stuck `env`), takes main in and runs its cases and unit
  tests again. `actl doctor` lists the branches without main. Regression and landing still follow the chain.

Grouping is unchanged either way: the opener still places tickets in open groups, adoption and
`actl dag move N --to new` still make groups at the end of the chain, and a group that waits for
its turn stays open with its members (it is not closed, and no member is moved out). The
controller reads the key from board/config.json again at every scheduling pass, so a change takes
effect at the next tick without a restart (a value that is not true or false is ignored until the
next start, which refuses it). Switching from `true` back to `false` while a later group has
already started (it is not open, or has a running or merged ticket, behind a group that has not)
blocks the controller (D-146, rule R2 of "Repairing a project" below; the user's words: 「2 擋 先整理好
再開工」): nothing new starts, running work finishes, and the env page and `actl doctor` say how to
put the started groups first in the chain; once repaired the controller goes on by itself. The
idle page names what a waiting ticket waits for (`#<N> ready, waits for <gM> to land before <gK>
starts its tickets (devloop.aggressive_parallel is false)`), and a group that only waits for its
turn does not keep a controller without `--forever` running. `actl doctor` prints the setting as an
info row, `api/status` has `aggressive_parallel`, and the board shows it beside the phase. No phase
changes it.

**Repairing a project** (D-146). devloop runs a project only in a runnable state, and `actl doctor`
and the controller decide it with the same check (`core/runnable.py`):

- R1: the group chain has no cycle and no gap: every two neighbours of `core/chain.order` are linked
  by an edge (a ticket dependency or a `group_after` edge), so no order is left to creation time.
- R2 (only with `devloop.aggressive_parallel` false): the started groups (not open, or with a
  running or merged ticket) come first in the chain: no started group behind one that has not.
- R3: a group with a running or merged ticket has its integration branch `int/gN`.

Stuck groups and a group waiting on `merge_wait` are legal waits, not violations. While a violation
holds, the controller starts no ticket, no regression and no fix round, closes or lands no group,
merges main into no branch, starts no queued or resumed release and no memory keeper (ended jobs are
still collected; running work finishes). The check runs once per tick, before ended jobs are read
(F-09): a regression that ends green while blocked leaves its group verified (it lands at the first
tick after the repair), one that ends red leaves it pr with `fix_retry` (its fix round starts after
the repair). It writes one
`env` page with audience `main` (ref `runnable`), listing each violation and its fix, once per
distinct set of violations (a set already paged, read or not, is not paged again; a new set closes
the unread page and writes a new one), and the page closes itself once the check passes, at which
tick work resumes. A run without `--forever` that has nothing left running ends with exit 3. The
warnings of the check (doctor rows only) do not block.

The main session repairs the project with Claude Code's own tools (git, `actl dag`, `actl tickets`),
not by asking devloop to work around it, until `actl doctor` shows no error, then runs it (D-146:
the time this takes is not counted). The checklist:

1. Stop only the controller, not its regression or fixer jobs ("Running the controller and the board as
   a service": `launchctl kill TERM gui/$(id -u)/<label>`, `systemctl --user stop <unit>` with
   `KillMode=process`, or SIGTERM to the pid in `<worktrees>/controller.lock`).
2. Look: `actl tickets list` (a group whose regression runs also says `regression: full, since HH:MM`), `actl doctor`, `actl dag chain`.
3. Set the chain with `actl dag chain --set gA,gB,... --reason "..."` (refused while the controller
   runs or a group's job runs): the groups already finished or started first, ordered by their
   dependencies and then by how far along they are; the doctor row's fix proposes such an order.
   A job still running: wait until its process ends. A job that ended after step 1 does not block
   as long as the order keeps the same groups before its group (#83); to move groups before it,
   start the controller until that group's job is gone (it collects the result), then stop it again.
4. Delete the integration branches of groups that have not started and have no merged ticket
   (`git branch -D int/gN`): dispatch makes the branch again from main right before the group's first
   ticket starts, and only when it is absent.
5. Resolve stuck groups: answer their pages (`actl tickets ready|cancel ...`, `actl dag move N --to
   gK|new --reason "..."` for a ready ticket with no open group).
6. Ack stale pages (`actl tickets ack <page>`) and clear logins that work again
   (`actl tickets login-ok <command>`).
7. `actl doctor` shows no error.
8. `actl run --forever`.

Only the main session changes the DAG by hand, from the CLI, never on the board (D-096: the DAG is
scheduling, not ticket content): `actl dag dep N --add M|--drop M --reason R` and `actl dag move N
--to gK|new --reason R` (`devloop/dag_edit.py`, its checks in `devloop/core/dagedit.py`, run inside
the one pool write on the data it reads). Each refuses with one line, exit 2 and nothing written:
a blank `--reason`; N unknown or not ready (running, stuck, merged or landed tickets are frozen; a
stuck one is readied first); M unknown, M == N, a dependency N already has, a cancelled M (N would
wait forever), dropping one N does not have or one N's text mentions (`#M`: that is ticket content,
so the route for a mentioned dependency is `actl new --revise N`, whose opener judges it and may change
depends_on and group through its hand-in's `dag`); a group that does not exist, is not open (a stuck group whose fixer handed in a decision takes N and opens again, #51) or already holds N; and a change
that makes the ticket DAG or the group order a cycle (`move N --to new` puts the new group at the
end of the chain, so a ticket of an earlier group that depends on N makes one). `actl dag after gA --add|--drop gB --reason R`
(D-099) refuses the same way: a blank `--reason`; gA or gB not a group; gA == gB; gA landed or
cancelled; for `--add`, an edge already set or a landed or cancelled gB; for `--drop`, an edge that
is not set; a group order that would be a cycle; and, for gA with a regression running or
verified, an edge that changes the chain's order (`... its order no longer changes (the chain would
be ... instead of ...)`; one that only states the order as it is goes on, D-144).
`actl dag chain --set gA,gB,... --reason R` (D-144) writes the chain as listed: each listed group
gets one `group_after` edge to the one before it and no other (an edge the chain implies is
redundant, one it contradicts is replaced; edges of landed or cancelled groups stay), with a
`dag: chain set: ...` event on each. It refuses: a blank `--reason`; a group that does not exist,
or is landed or cancelled; a group listed twice; a list that leaves out a group not landed or
cancelled; any group whose job runs (`a group has a job running: gN (kind) ...`); an order that
puts a group before one its tickets depend on (naming `#N depends on #M`); and a controller that
runs (its `controller.lock` is held): stop it first. A job whose process ended while the controller
was stopped stays on its group until a controller collects it; it does not block (#83) when its
process is provably gone (the job's stamp names this host and either another boot or a pid that no
longer lives; a fixer or merge job also needs its group's fixer lock free) and no live record of
it is left in `<worktrees>/runs/live`, as long as the new chain keeps the same groups before its
group. The job is not touched: the controller collects its result later, in the same place of the
chain. A chain that changes the groups before such a group is refused with the way out (`gN's
fixer job ended but the controller has not collected it yet, and this chain changes the groups
before gN (now: ...; asked: ...): ...`): keep those groups before it, or start the controller so
it collects the job (with doctor errors it starts nothing new), wait until gN has no job, stop it
and run `--set` again. `actl dag chain` alone writes nothing: `chain: gA (state), ...` and `gaps: gA -> gB, ...`
(or `gaps: none`).

Every round starts from the latest verified point (D-098; the target takes in main whenever main moves). Before each round's agents, ticket_issuer.py (`rebase_round`) puts both t/<N>-cases (when it exists) and t/<N> on the target's current head T and replays only the ticket's own commits on top: the commits on the branch's first-parent line that are not merge commits (so nothing a merge of the target or of the cases branch brought in) and are not reachable from T, from the target sha the branch was last put on, or from any existing branch the ticket's history names as an issuer's target (for t/<N> also not from the old t/<N>-cases head). t/<N>-cases goes first, onto T; t/<N> goes onto the replayed cases head when it held the old one, else onto T. Authors are kept, the committer is devloop; a commit whose change is already in T is dropped; a branch that already is its start plus its own commits stays as it is. Everything left uncommitted in either worktree - tracked changes and untracked files git does not ignore, with `git add -A` like the handoff's WIP commit (`wip_commit`) - is first committed as devloop (`devloop: uncommitted changes in <branch> at the start of round <r>`), so nothing a run wrote is lost, even when it ended in an error (#90); files the worktree's `.gitignore` matches are not committed and stay in the worktree; before that, lock files a stopped agent's git left in the worktree (its `index.lock`, `HEAD.lock` and the lock of the branch it is on, e.g. `refs/heads/t/<N>.lock`) are removed, since the ticket's agents there have ended (#47). The ticket records `branch_base` ({branch: T's sha}, written by the issuer only) and one `rebased` event (branch, onto, base, replayed) per branch whose head changed. So a ticket moved to another group, or readied after stuck, carries no commit of an earlier group: commits of its own that already reached an earlier target are that group's unverified work and are not replayed. A replay that stops on a conflict (unmerged paths; an untracked file was committed first, so a file the target also adds stops the replay as an add/add conflict and is kept in the before-rebase ref) ends the round before any agent starts, as a free `merge` round like a step-6 conflict: the conflicting branch's head before the replay is kept under `refs/devloop/before-rebase/t<N>-r<r>` (or `t<N>-cases-r<r>`; `-2`, `-3`, ... when the name is taken; never pushed) and the branch restarts at its start point (T, or for t/<N> the replayed cases head when it held the cases), with `branch_base` set to T and one `rebase conflict` event (branch, onto, kept) per such branch. A conflict on t/<N>-cases throws the cases out (cases null): only the verifier writes them, so it writes them again from the target. The feedback for t/<N> names the start point, the kept ref and `git cherry-pick <own commits>`: the next round's worker replays its kept commits and resolves the conflicts. Any other replay failure (a signer that fails, an environment failure) puts the branches back on their old heads and the ticket goes stuck with reason `env` and `git <command> failed in <folder>: <git's last line>`. When git could not create a lock file because it exists, the text gives git's `Unable to create '<lock>': File exists` line instead, followed by the git processes running at that moment in that folder or in the lock's repository (pid, command line, folder), or `no other git process runs in <folders> now` (#47). Every devloop git failure (GitError) uses the same text. A fix round already starts from the latest main: auto_fixer's merge step merges main into the group branch before the fixer agent starts.

A fix round that leaves the branch redder is dropped (#74). auto_fixer records `fix_start_sha` (the
branch head the fixer agent starts from, after the merge step) right before the agent is started,
and `fix_agent_round` once a command of its chain really started (F-06: right after the start, or at
the command start after a parked chain's wait; a fixer command that cannot start leaves the round
unmarked); the controller records `fix_end_sha` (the branch head) when it reads the
fixer's outcome. When the next regression is red, tested exactly `fix_end_sha` and is redder than
the red report the round started from (red at quick after a red full, or red at the same stage with
more failing cases; a red full after a red quick is progress, not redder, #31), the round's head is kept under
`refs/devloop/dropped/<gid>-r<round>`, the branch is compare-and-swapped back to `fix_start_sha`
(a lost swap resets nothing) and one group event names the round, both failure counts, the ref and
the dropped commits. The round still counts: the next round starts right away from the old report,
without another regression; at `devloop.max_rounds` the group is stuck and the decision page names
the ref. A main-moved report, the same or fewer failing cases, or a group sent back by
`tickets.py ready gN` (which drops `fix_end_sha`) never resets. Neither `int/<gid>` nor
`refs/devloop/*` is pushed.

Every fix round's prompt is built from the report the controller started that round with: the
newest regression result of the group (or the old report of a dropped round, or a main-moved
report), and its "What is red" section opens with `Built from the regression result <path>, which
measured <sha>.` (`no sha` for a report without one), so a round built from a stale result shows it (#31); a main-moved report starts no fixer (the merge step alone, #67).

A `done` fix round is checked against its real diff (#36), not only its hand-in. auto_fixer reads
what the round's commits (`fix_start_sha`..HEAD) changed, with the issuer's own case reader
(`core/cases.py`, the one ticket_issuer uses to keep a ticket branch off the verifier's cases):
every class / function carrying a case mark `T<id>Acceptance` whose definition differs, and every
changed test file ("Test files" under "Test interface": the project's `tests.roots`, `tests.junit.files`
and unittest discovery pattern, `conftest.py`, a `tests/` or `test/` folder, `test_*.py`, `*_test.*`,
`*.test.*`, `*.spec.*`) that differs in more than its acceptance cases and imports. What a round changed is
decided once, in `core.cases.RoundChange` (auto_fixer's audit and its dropped-round page both read
it). When the round merged main, what is at HEAD exactly as on main is left out, and only the round's own changes
count (#61, D-125): every path and line a non-merge commit changed (renames are not followed: a test file moved
out of the test paths is a deleted test file), and in a merge commit only a line added or removed against every
parent (git's combined diff, `--cc`); what the merge took from one side, such as main's test updates and new case
files, or both sides' lines kept unchanged, is not the fixer's, but a line it invented inside a test file is. A
merge that drops lines main added since the merge base (a conflict settled by keeping the other side whole, or
the file deleted) changed that file too: main's lines it dropped are the round's removals, so dropping main's
new test is a removed test. Since #67 the fixer's rounds start after the merge step, so these merge rules
apply only to a merge the fixer makes itself (it is told not to: a newer main is the next merge step's);
a merge the merger made (its edits outside the hunks included) is checked by `core.merging` and
the tickets' tests (#74), and is never the fixer's. The fixer changes no acceptance case (D-110): it only makes
tests that passed before pass again, in code, and hands in `decision` when it thinks a test is
wrong. One kind of test change is allowed (#58): an old test asserting a behaviour that an
acceptance item of a ticket of the group (merged into int/gK) explicitly redefines, when that
ticket lists the file, or a folder holding it, in `updates_tests`, or when the `done` hand-in declares it in
`test_updates` (`[{"path", "ticket", "acceptance", "old"}]`: the ticket must be a member, the
acceptance item one of its own, as written or by its 1-based number). Never allowed this way, declared or
not: a change outside the acceptance cases of a file carrying any ticket's case mark (only a person's grant, below, covers it). Never allowed whatever grants it: a deleted test file, an added skip or disabled test
(`unittest.skip`, `skipTest`, `pytest.mark.skip`/`xfail`, `expectedFailure`, `it.skip`, `xit`,
`@Disabled`, ...), fewer `def test` functions; only the round's own lines count, so a skip or removal
that came from main through a merge is main's. Each allowed change is one group event (`fixer
changed tests a member ticket redefines`: file, ticket, acceptance item, how it was allowed) and a
line on the group's later pages (landed, stuck: `core.cases.fixer_edits_line`; a round dropped
later is left out). Any other changed case or test file refuses the round, whatever the hand-in
says (a user ruling, `tickets.py ready gN --note`, lets the fixer go beyond a ticket's text in
code only): its
HEAD is kept under `refs/devloop/refused/<gid>-r<round>`, the branch is reset to `fix_start_sha`,
one decision page lists what was found (`group-ready` fixes again from the old head,
`group-cancel`), and auto_fixer exits 3: the group stops. Each refused test file's line names the
lines counted against it (#63, `RoundChange.counted`): how many, and up to 3 of them (each cut to 60
characters) with where each came from - `commit <sha12>`, `merge <sha12>` (for a number line, why it
is not a sum of both sides' changes: the shape counts at base / ours / theirs, or the numbers), or
`merge <sha12>: dropped a line main added`. The page is a review checklist for the main session
(#98): the round's `hard_block` hits, then per refused test unit the member ticket and acceptance
item its declaration claims (quoted, or `none claimed`), whether the edit deletes, skips or loosens
an assertion as far as a plain look at the diff tells (fewer asserts, a skip marker, a weaker
matcher, a wider tolerance; else `not detected`), the `actl tickets ready gN --allow-test PATH::Name`
that grants it, and its diff (capped). Its third option, `ack`, grants nothing: the grant is that
command. A grant names a case only in a Python file; the audit takes any other test file as a whole,
so a grant there names the file (`--allow-test PATH`, refused with that hint otherwise).

Cases of landed tickets (Q1, D-148 draft). A case of a ticket that is not a member of the group
(it already landed) may be rewritten when an acceptance item of a member redefines what it asserts:
the hand-in's `test_updates` names that case (`{"path": "<file>::<case name>", "ticket": "<member>",
"acceptance": "<the member's item, word for word>", "old": ...}`, or `"case"` beside a plain path), and
the quote must be one of the member's acceptance items character for character (stripped; no item
number). The grant covers that case mark only (its `T<id>Acceptance` class or function): any other
changed line of the file is judged by the rules above (a case-marked file: refused without a person's grant). A member's own
case, a case that is gone, an added skip and a removed test are never granted. Each rewrite is one
`fixer changed tests a member ticket redefines` event (`by: "case"`, `case`, `case_of`) and a line
`cases rewritten under member #X's acceptance item "...": <file>::<case> (#Y's case, fix round N)`
on the group's later pages, the landed page included. A person can grant more with
`tickets.py ready gN --allow-test PATH[::Name]` (repeatable; stored in the group's `allow_tests`,
one `tests granted to the fixer` event). One test-unit model in `core/cases.py` (#87) parses, checks, matches
and words every grant: a round changes units, each a case-marked class or function, or the file outside
its acceptance cases. `PATH` covers every unit of the file, cases included; `PATH::T<id>Acceptance` that case
only; `PATH::TestName` (a plain test; `Class.method` counts as `Class`) the file outside its acceptance
cases, module-level data included, while every case in it stays protected. A grant must resolve on the
group's branch (the file is there, a case named is defined in it) or `ready` refuses it and writes
nothing. Still never a deletion, a skip or a removed test. The page, the event and the fixer's prompt
state each grant in the same words (`grant_text`).

A `decision` or `blocked` hand-in keeps the round's clean commits (#86, Q4, narrowing D-115 item 1;
D-148 draft): with a clean tree, each commit of the round is audited on its own (the rules above);
the clean prefix stays, a later clean commit stays when it cherry-picks cleanly onto the kept ones,
a merge commit or a refused one is dropped (the round's HEAD kept under
`refs/devloop/dropped/<gid>-r<round>`). One `fixer commits kept from a <kind> hand-in` event lists
kept and dropped commits, and the decision page says `K of the fixer's N commit(s) of round R are
kept on int/gN ...` with each commit and why each dropped one was. A dirty tree, a `rejected` or
missing hand-in keeps none, as before (`fixer commits dropped`, "were not kept"). The controller
records the new head as `fix_end_sha`; `tickets ready gN` verifies it.

A decision whose fix needs a test the fixer may not change (#85): the fixer lists such tests in
`blocked_tests` (`"path"` or `"path::Name"`, only those that resolve at HEAD are listed); a test file or case file that exists at HEAD, named in a
`group-ready` option's note and granted by no member's `updates_tests`, counts too (a note never
grants a test edit). Then auto_fixer builds the page's options itself instead of copying the
fixer's: `group-ready` first (answering the page with it, `--page P`, grants the listed tests to the
next fixer, as `--allow-test` would; the fixer's own group-ready note goes with it as the ruling),
`group-cancel`, `ack` (commit the test change yourself, then `tickets ready gN`). The page row
carries `allow_tests`, and its text names each grant with its scope and the `--allow-test` form.

`tickets.py ready gN` on a stuck group whose branch moved since its page (the head the fixer's
decision round ended at, `fix_end_sha`, or the red regression's `red_sha`) records one event
`main session changed int/gN: <old12>..<new12>` (with both shas) and prints it, so a main-session
edit of the branch is auditable like a fix round.

Every reset of the branch back to a round's start (a dropped, refused or partly kept round, a
failed merge) checks first that the branch did not move elsewhere while the round ran (F-02): when
HEAD neither descends from that start nor lies behind it, nothing is reset and auto_fixer exits 6
(verify again).

A group stopped by its fixer (auto_fixer exit 3: a `decision`, `blocked` or `rejected` hand-in, or
a round refused for changing a case or test) is stuck with `fixer_decision` (the round) and takes
a ready ticket (#51): `actl dag move N --to gK`, or the opener placing a new ticket in gK. That is
the way to fix what the fixer may not, such as a wrong test one of the group's own tickets added
that exists only on int/gK: the ticket's worker works on the group branch (D-110 lets a worker
change a test it is sure is wrong, declared). The move opens the group again (fix rounds back to 0,
`fixer_decision`, `fix_end_sha`, `fix_report`, `fix_retry` and `paused` dropped, one `open again
for #N` event, its pages closed), and once the ticket merged the group goes on as any open group:
to the regression, and with a red one to the fixer. A group stuck for any other reason takes no
ticket (`group gK is stuck`); `tickets ready gN` drops `fixer_decision`.

A controller stopped with SIGTERM or SIGINT leaves its issuers, regressions, fixers and release jobs
running, and the next controller adopts them (#124). An issuer holds a BSD flock on
`<worktrees>/locks/issuer-<N>.lock` (never deleted or replaced) from before its claim until it
exits; a second `ticket_issuer.py --id N` that still finds it held after about a second (ten
tries a tenth of a second apart, `core/ticketlock.py` `take`: the controller's probe holds it only
for a moment, U2) exits 2 with one line naming the lock and changes nothing. The controller treats a held lock as a live issuer whatever the stamp says:
it neither releases a running ticket nor dispatches a ready one while another process holds its
lock (#130). One fixer per group (#70): auto_fixer.py holds `<worktrees>/locks/fixer-<gid>.lock` the
same way from its start until it exits; a second fixer of the group exits 5 at once and writes
nothing. The controller treats a held lock as the group's live fixer whatever its job stamp says
(it neither reads the job as ended nor starts a regression or a fixer for the group while the lock
is held; a fix round that comes due waits with `fix_retry`). Every fixer the controller starts gets
a fresh claim, in `$DEVLOOP_FIXER_CLAIM` and as the group job's `claim`; the fixer is current while
the group is `fixing` at its round and its job carries that claim. It checks this at its start
(waiting up to 60 s for the controller's job write), inside the pool write that marks its agent
round, on every poll of a quota or login wait and right before every command start of its chain
(also after a wait); a fixer that is no longer current (a decision page, `tickets ready gN`, a newer
round or a restart ended its round) exits 5 without starting an agent and without writing the
pool. A fixer started by hand (no claim) only takes the lock. Stopping every process the controller started also stops
its regressions: regression.py (on SIGTERM, SIGINT or SIGHUP) removes its worktree, releases its
slot or machine and records `stopped by <signal> during <stage>` as an unmeasured result; a
regression that could not record it is named on the unmeasured page by pid, exit code or signal,
with the last line of its log (`runs/regression/<gid>/regression.log`).

An issuer moves its target (int/gK) to t/<N>'s head before it writes `merged`. When it is stopped
between the two (SIGTERM: its own release; gone without an outcome: the controller's release of
the orphaned ticket), the ticket is not put back to ready while its code sits in the target: if
t/<N>'s head moved past the target sha its round started on (`branch_base`) and is contained in
the target, the same write records `merged` instead (one `merged` event with `found` saying so).
Every merged write records `merged_sha` (#93): the head the target was moved to (in the recovered
write, the t/<N> head found in the target). The PR-ready and landing checks below read it.

A running ticket is handed off with `tickets.py handoff N`: the command writes a `handoff` request
into the ticket and its issuer acts on it at a check point - right after a round starts (its
`round start` event written), right before every agent command starts, and every
devloop.poll_seconds while an agent runs or waits for a quota reset or a parked chain; during a
test run, the opener's revision run or a git step it acts at the next check point. It stops only
its own agent runs of the round (a running one gets an `interrupted` cost row, one waiting for a
reset no second row), aborts a merge, rebase, cherry-pick or revert in progress in t<N> and
t<N>-cases and commits whatever is left uncommitted there (`git add -A`, as devloop:
`devloop: handoff of #N in round R (work in progress)`). Then one pool write leaves the ticket
ready with the round not counted, a `handed off` event (round, reason, by, wip: branch -> sha)
and a note in its feedback (`round R: handed off: ...`: the reason, each agent run's role,
command, model, running or waiting, the last 20 lines of its log, and each worktree's WIP commit
or `nothing uncommitted`), which the next worker's prompt shows; the issuer exits 4. A request
never outlives its run: merged, stuck, interrupted and the controller's release of an orphaned
ticket drop it. Known limit: an issuer started before this feature landed never reads the
request; compare the run stamp the command prints with the issuer's start.

A running ticket is restarted fresh with `tickets.py handoff N --fresh`: the request carries
`fresh` true and the issuer meets it at the same check points, stops the round's agents with their
cost rows the same way and commits what is uncommitted in t<N> and t<N>-cases as devloop
(`devloop: fresh restart of #N in round R (work in progress)`). It then keeps each existing branch
of t/<N> and t/<N>-cases at `refs/devloop/dropped/t<N>-r<R>` and `refs/devloop/dropped/t<N>-cases-r<R>`
(R the round it was in; the first free `-2`, `-3`, ... appended when that ref exists), removes the
worktrees t<N> and t<N>-cases, removes or deletes whatever is at `red-t<N>` and
`rebase-t<N>-cases` and deletes both branches. One pool write leaves the ticket ready with `run`
null, round 0, `cases` null and no `branch_base`, `handoff` or `waiting`, the round's cost rows
appended, its feedback replaced by one entry (`restarted fresh from <target>: ...`, naming every
ref made) and one `restarted fresh` event (round, reason, by, kept: branch -> ref, feedback: the
entries it replaced); the issuer exits 4. The next dispatch makes t/<N> from the target's head of
that moment and the verifier runs again in round 1. A plain handoff keeps t/<N> and replays its
commits onto the target (D-098); `--fresh` drops them. When a step of the cleanup cannot be done
(a folder or a branch that stays), the ticket is stuck (env) with one env page
`#N: fresh restart stopped: ...` naming what is left and the refs already made, which stay. Only a
running ticket has an issuer that owns its branches: a ready or stuck one is retried or revised
as before.

`devloop.worktree_setup` (D-091 item 10; default null = nothing runs; otherwise a non-empty shell
command): run with `sh -c` right after devloop creates a worktree for a ticket (`t<id>`), its cases
(`t<id>-cases`), a red check (`red-t<id>`), a regression (`regression-<branch>`), a fixer
(`fix-<group>`) or a release (`release-<group>`), with cwd = that worktree and `KEEPDAG_ROOT` = the
project root. A worktree devloop reuses (it already existed) is not set up again; the controller's
own throwaway trees (`nrv-<group>`, `main-<group>`) are never set up. The output is kept in
`<worktrees>/runs/setup/<folder name>.log`; a setup still running after 600 s is stopped with its
process group and counts as failed. A failed setup is an environment problem, never a red: the
worktree is removed again (a branch it was on stays, so the next run creates and sets it up again),
and then for an issuer the ticket is stuck with reason `env` (an "env" page); for a regression the
result is status `env`, exit 86 (an "env" page, the group is paused and the controller stops with
exit 3, or under `--forever` keeps running); for a fixer an "env" page for the group, the group goes
back to "pr" with its fix round not counted, is paused, and the controller stops with exit 3 (under
`--forever` it keeps running), and the rerun (or the next controller run) starts the fixer again
instead of a regression; for a release the release failed (a decision page; not retried, not
rolled back). Every such text contains `devloop.worktree_setup`.
The same holds for any fix round in which auto_fixer ended before starting the fixer agent (the
group's `fix_agent_round`, set once a command of the agent's chain really started, is not its
`fix_round`; a fixer command that cannot start at all is such a round, F-06): no round is
counted, no regression starts, the group is paused with one "env" page saying why, and the rerun
starts the fixer again. A run that waited for a machine slot in vain is still counted, as before.
A round whose agent ran but kept nothing, the branch still where the round started (its commits
dropped, a dirty tree, no or an unusable hand-in, a timeout), exits 9 (F-16): the round counts, and
the next round starts at once from the same report (`fix_retry`), without a regression; at
`devloop.max_rounds` the group is stuck with the red page. A `done` hand-in that changed nothing
still exits 1: verify again (a flaky red clears that way).
A fix round is not counted either, without a pause or a page, when its fixer ended (any exit, or
gone: a restart, a reboot, SIGTERM) while the round waited for quota or a login (the group still
carries the fixer's `waiting` mark, which every fix round's start and end drops; a fixer stopped by
SIGTERM during the wait leaves it) and the branch is still at the round's `fix_start_sha` (#68), and when the fixer stepped aside
(exit 5): the group goes back to "pr" with `fix_retry`, and the next tick starts the same round
number again once no fixer holds the group's lock. A fixer that finds the integration branch moved
past the sha its round's report measured (exit 6, #69: checked before the merge step, and right
before its chain starts again after a wait that began with no commit of the round) starts no agent;
the round is not counted and the group is verified again.
A quota sleep (some command of the chain is not parked) ends early, as a parked wait does, when a
command that was parked as it began is free again (`tickets login-ok`, a probe, a no-credit
re-check that came due): the chain starts again from its first command (#69).

Right before each command of an issuer agent's chain starts (the first, each fall-through, each
restart after a quota wait), a missing worktree `t<id>` (branch `t/<id>`) or `t<id>-cases` (branch
`t/<id>-cases`) is made again from its branch head and set up like any new worktree, with the
ticket event "worktree made again" (path, branch; uncommitted work in it is lost); when the branch
is gone or making it fails, the ticket is stuck with reason `env` and a text that starts
`worktree missing: <path>`.

A leftover folder at one of devloop's throwaway paths under `<worktrees>` (`red-t<id>`,
`rebase-t<id>-cases`, `regression-<branch>`, `fix-<group>`, `release-<group>`, `main-<group>`,
`nrv-<group>`) is deleted right before devloop adds the worktree there, and the
log of the process that adds it gets one line
`gitx: removed leftover folder <path> (not a git worktree)`; so a folder an earlier run could not
remove no longer stops a ticket, a regression, a fix round, a merge or a release. Only a folder
inside `<worktrees>` that git does not list as a worktree is deleted; a file or a symlink at the
path is left alone (the add fails as before), and the ticket trees `t<id>` and `t<id>-cases` are
never deleted this way. When the folder is still there after deleting it (something keeps writing
into it), no worktree is added: for an issuer the ticket is stuck with reason `env` (an env page)
whose text starts `cannot clear <path>` and names the pids holding it when they can be listed (from
/proc on Linux, from lsof elsewhere); the other runs (regression, release, fixer, the controller's
merges) report it as they report any git failure. No `devloop.*` key.

`devloop.prices` (default null; `{}` is the same): maps a model name (the row's `model`: the value
after `--model`; every configured command has one, D-113) to `{"input": n, "cached_input": n, "output": n}`,
US dollars per million tokens, each a number >= 0. A codex agent run's cost row sums the
`turn.completed` usage of its `exec --json` events: `input_tokens` is the sum of input minus the sum
of cached input (codex counts cached input inside input), `cache_read_tokens` the cached sum,
`output_tokens` the output sum, and `usd` is computed from the model's prices, or stays unknown
(null) when there is no table or no entry for the model. A claude row keeps the CLI's own
`total_cost_usd`. A malformed table makes the config fail with a text containing `devloop.prices`.

`devloop.delegate_reading` (default every role: consolidator, consolidator_peer, creator,
fixer, merger, reviewer, verifier, verifier_simple, worker, worker_simple; `[]` turns delegation off): the roles
whose agent runs hand bulk simple work to subagents; a run delegates when its role or its chain role
is listed, so `worker` covers simple tickets' `worker_simple` runs too (and `verifier` their
`verifier_simple` runs). The subagents' model is resolved per started command from that command's
`--model`: one tier below it on `devloop.model_tiers` (default `["fable", "opus", "sonnet", "haiku"]`,
highest first; the lowest stays itself), so a chain that falls
back to another model gives that command its own lower tier (opus -> sonnet, sonnet -> haiku,
haiku -> haiku, fable -> opus). `devloop.delegate_model` (default null) set to a model name replaces
the ladder for every command. A command whose model is not on the ladder (a wrapper's own tier name
such as `large`, a codex or agy model) with no delegate_model set gets no model named. A delegating
run's prompt to every command, whatever its CLI (codex and agy run helpers under their own names), ends
with a blank line and the line `You may run several helper agents (subagents) at once. Hand bulk simple
work - searching, sweeping files, reading for a fact - to helpers on the model <model> (one tier below
yours) and keep only their conclusions; do the judging and the edits yourself.`, where for a model
devloop does not name `the model <model> (one tier below yours)` reads `a cheaper model than yours`.
Each claude command of such a run also gets `Agent` in its `--allowedTools` (inserted after the flag,
or `--allowedTools Agent` appended when the command has none) and, when the model is named,
`CLAUDE_CODE_SUBAGENT_MODEL=<model>` in its environment; other CLIs get no flag and no variable (their
flags for it are not verified), only the line. A command's own `--tools` or `--disallowedTools` are left
as written. Anything else (not a list of those names, an empty or non-string model, a model_tiers that
is not a non-empty list of distinct model names) makes the config fail with a text containing the key.

## Test interface (`tests.*`)

devloop runs a project's tests only through `scripts/testiface.py`. Each command (`preflight`, an
optional `quick`, `run <id>...`, `full`) is the shell string in `tests.<command>` (`tests.run`,
`tests.full`, ...) or, when that key is null or absent, the built-in adapter's. Exit codes and the
fields of `result.json` (schema 1) are those in the docstring of `scripts/testiface.py`.

The `tests.*` settings always come from the main checkout's `board/config.json` (`KEEPDAG_ROOT`),
never from the copy in the ticket or integration branch under test, which can be older than main
(#76): a limit raised on main reaches the running groups at their next test run. A project's own
command takes its limit from `KEEPDAG_TEST_TIMEOUT` and other settings from
`$KEEPDAG_ROOT/board/config.json`; see [Where test settings are read from](../docs/CONFIG.md#where-test-settings-are-read-from-76).

A runner that stops itself at its own deadline, before `KEEPDAG_TEST_TIMEOUT` (for example one
that does not start a browser layer it cannot finish in time), writes for every id or layer it did
not start or did not finish an `error` row with `"finished": false` (message such as `not started`
or `stopped at the deadline`). devloop never counts such a row red: a case or unit run whose only
failing rows are these is a free `unfinished` round, reported as a timeout (#65). Without the mark
devloop has to guess from the message and from how close to its limit the run ended; a row it
cannot tell from a failure is red. A row for a test that ran and failed never carries the mark.

Running part of the tests by hand (R6): `actl test select --changed FILE...` (or `--since SHA`)
prints the ids `select --mode branch` gives for those files: the selection the pre-merge gates
make (`core/testrun.select`), through the project's `tests.select`, which maps a changed file to
every module that covers it, including `tests.roots` folders such as `verify/` and the serial
browser modules. `--since SHA` takes what differs from SHA in the working tree (commits, staged and
unstaged edits, untracked files), so it works in a fix-gN worktree before anything is committed.
`actl test run --changed FILE...|--since SHA` runs those ids through `tests.run` (never the `quick`
subset, which is how g156 missed `test_web_states`), sets `KEEPDAG_TEST_OUT` itself (a fresh folder
under `reports_dir`, or the caller's when it is empty), lists the files nothing maps on stderr and
exits 3 when no test maps at all. The group regression itself runs `tests.full`, which has no
selection: this is the narrowest run that still covers the files.

What `tests.select` must provide (#97): `scripts/testiface.py select --mode branch` passes changed
repository-relative paths on stdin (one per line) and reads test ids on stdout (one per line, or
`unmapped <path>` when a path maps to no test; exit 0 when it answered, or exit 3 when nothing
maps). Map each changed file—both source files and test files—to the ids of the tests that exercise
it, so pre-merge unit tests, affected tests, and the selected run can run narrow checks instead of
skipping. For a project with a browser e2e layer (for example `e2e/*.e2e.mjs` or `browser:<engine>:<module>`
ids), map changed UI/server files and changed e2e test files to their corresponding e2e test ids
(e.g. `src/login.mjs` -> `browser:chromium:e2e/login.e2e.mjs` and `e2e/login.e2e.mjs` ->
`browser:chromium:e2e/login.e2e.mjs`). `actl doctor` and controller startup sample tracked test files
and warn when `tests.select` is missing, errors, or maps none of them to an id, naming the three
gates that skip (`pre-merge unit tests`, `affected tests`, `selected run`).

If a test command's `result.json` is missing and a script it names reads the old `TEST_OUT` variable, the
unmeasured line says so (D-128 renamed it `KEEPDAG_TEST_OUT` and keeps no fallback, #80);
`actl doctor` warns for every file (board/config.json, the scripts `tests.*` names) that still reads
a variable of the old project name, and for the old per-user folder while it sits beside `~/.keepdag` (the old names are in docs/MIGRATING-TO-KEEPDAG.md; the
stderr warning of the first command is given once, marker `~/.keepdag/.old-folder-warned`).

### Test files

devloop tells test files from code (core/cases.py `is_test_path`, #50, #51): a verifier's branch may
change only test files (ticket_issuer), and a fix round may change none (D-110) but an old test a
group ticket redefines (#58, the fix round check above). A path is a test
file when

- one of the project's rules takes it: every `tests.roots` entry (a folder: every file under it; a
  glob: the files it matches, `*` and `?` inside one folder level, `**` any number of levels);
  every `tests.junit.files` entry (a glob, or one file); and for every `tests.unittest.roots`
  folder only the files its discovery pattern matches, `<root>/**/<tests.unittest.pattern>`
  (default `test_*.py`): a discovery start folder may also hold the code its tests sit next to, so
  the rest of it is code;
- or it is any `conftest.py`, or by the usual conventions in a `tests/`, `test/` or `__tests__/`
  folder, or named `test_*.py`, `*_test.*`, `*.test.*` or `*.spec.*`.

Generated files (`__pycache__/`, `*.pyc`) never are. A project whose tests run through its own
`tests.run` / `tests.full` and are named otherwise (e.g. `e2e/*.e2e.mjs`) sets `tests.roots`, e.g.
`["e2e/**/*.e2e.mjs"]`, or `["e2e"]` when that folder holds nothing but tests and their helpers;
`actl doctor` warns when its test files are not test files under these rules.

### Timeouts and stopping

Each command has a timeout, `tests.timeout_seconds.<command>`, by default 60, 600, 60, 1800, 3600
and 2700 seconds for preflight, quick, select, run, full and regression; a caller's smaller
`KEEPDAG_TEST_TIMEOUT` wins. On a timeout testiface sends SIGTERM to the test command's process group,
gives it up to `tests.timeout_grace_seconds` (default 10, a whole number from 0 to 60; larger
values count as 60) to end, then sends SIGKILL to what is left. The run is unmeasured (rc 2) either
way. After `testiface: unmeasured: timeout after <T>s` the command's log gets one more line,
`testiface: timeout: SIGTERM sent to the test command's process group; it ended within the grace of <G>s`
when the group ended within the grace, else
`testiface: timeout: SIGTERM sent to the test command's process group; SIGKILL after the grace of <G>s`.
The issuer's red check, case runs and blocked-worker check pass the issuer's time left as KEEPDAG_TEST_TIMEOUT, so `tests.timeout_seconds.run` is their limit while the issuer has more time left than that.
A stop of testiface itself by SIGTERM, SIGINT or SIGHUP gives the group 2 s.
A test command that starts servers keeps them in its own process group (no new session) and stops
them when it gets SIGTERM.

The built-in unittest adapter leaves the Python stacks of a run it stops for time: with L the
run's limit and M = min(L // 10, 30 s) (at least 1 s), a shard of a parallel `full` still running
M seconds before L gets SIGUSR1, on which its `faulthandler` writes every thread's stack into
`<out>/shard-<k>/console.txt`, and is stopped 1 s later; stdout and `full.log` then name it as
`adapter-unittest: shard <module> (shard-<k>): stopped <M>s before the run's limit of <L>s
(KEEPDAG_TEST_TIMEOUT / tests.timeout_seconds); last test started: <id>; stacks in <path of that console.txt>`
(`none` when it started no test). An in-process run (`run`, or `full` as one process) writes its
stacks to its stderr, which reaches its log, M seconds before L.

`tests.shard_stall_seconds` (default 600, null turns it off) stops a shard of the built-in
adapter's parallel `full` whose `<out>/shard-<k>/run.log` has not grown for that many seconds (from
the shard's start or its last growth), with its stacks the same way. The run goes on: the other
shards finish and merge, and the stalled module becomes one error row under its module id,
`stalled: run.log did not grow for <S>s (tests.shard_stall_seconds); last test started: <id>; stacks in <path of its console.txt>`,
with its console.txt as the traceback, so the run is red (rc 1), or rc 86 when its log declares an
environment suspect, instead of unmeasured. The regression's second look reruns that module with
`run <module>`: a rerun that passes makes it flaky, one that hangs again leaves the stage red. Any
other value than null or an integer >= 1 makes `full` exit 2 before it runs a test. An in-process
run, `tests.adapter` junit and a declared `tests.full` ignore the key.

### Ids

- An id is an opaque string. `run <id>` must accept any one id alone.
- Ids nest with `.`: `a.b` is nested under `a`, and `a` is the parent of `a.b`.
- On `run`, testiface needs for every passed id a row whose id equals it, starts with it followed by
  `.` (nested under it), or is a part of it that ends before one of its `.` (a parent). Every row
  must be one of these for some passed id; otherwise the run is unmeasured (rc 2).
- A passing parent row counts as the passed id's result, so a test that never ran looks green
  (measured on main bb06b61: `testiface.py run 'test/tree.test.ts.Tree.adds a node'` whose
  result.json has the single row `test/tree.test.ts` with status pass exits 0). Therefore an adapter
  reports for each passed id rows equal to it or nested under it, and an `error` row with exactly
  that id when its test did not run (as the unittest adapter does), never a passing row for the
  file or suite above it.
- When file names contain `.` (example `src/tree.test.ts`), an id such as
  `src/tree.test.ts.Tree.adds a node` must not be split at its first `.`: it is split at the
  longest known test file path that the id equals or continues with `.`.
- `run <ids>` reports only the passed ids and ids nested under them: rows of other tests the runner
  ran anyway (the rest of a file) are left out. A runner that reports the file itself as one passing
  test when a name filter matches nothing (node:test with `--test-name-pattern`, measured on node
  22.23.5) must not have that row passed back for an id under the file.

### Built-in adapters (`tests.adapter`)

`tests.adapter` picks the built-in `run` and `full` (a declared `tests.run` / `tests.full` wins
over it; the other commands' built-ins do not depend on it). Any other value with `run` or `full`
undeclared is refused (rc 2).

- `unittest` is the default (absent or null too): its keys are `tests.unittest.roots`, `base`,
  `map` and `serial`.
- `junit` runs a test runner that writes junit XML. Its keys: `tests.junit.files` (required; glob
  patterns relative to the code root, `**` recursive), `tests.junit.command` (required; a shell
  string run once per test file with `KEEPDAG_JUNIT_FILE`, the file relative to the code root, and
  `KEEPDAG_JUNIT_XML`, the absolute path of the report to write) and `tests.junit.report` (default
  null; a path relative to the code root when the runner always writes its report there).
- A runner with neither (go test, cargo test, make test, an npm script without a junit reporter):
  declare `tests.run` and `tests.full` as `scripts/adapter-command.py --command '<cmd>' run|full`,
  which `actl init` writes for you. The whole suite is one id, `all`: coarse on purpose, so
  verifiers and the fixer only see the whole suite pass or fail.
- A junit row id is `<file>.<suite>...<name>`: the test file, the names of the enclosing suites
  from the outermost in, and the test's name, e.g. `test/tree.test.mjs.Tree.adds a node`.
- It follows the id rules above: an id belongs to the longest file it starts with; `run` reports
  only the asked ids and ids nested under them; an asked id that did not run gets an `error` row
  with that id; the file row (the runner's row for the file itself) is dropped unless the file was
  asked.
- The command runs once per file because node:test's junit report does not say which file a test
  came from (measured on node 22.23.5), so a runner that starts a server per run pays that start
  per file.
- No name filter is passed: `run` runs whole files and keeps the asked rows. A project wanting a
  filter, or a faster `full`, declares its own `tests.run` / `tests.full`.
- `devloop.base_tests` takes ids of this form; a file id such as `test/smoke.test.mjs` runs the
  whole file.

node:test example (board/config.json):

```json
{"tests": {"adapter": "junit", "junit": {"files": ["test/**/*.test.mjs"], "command": "node --test --test-reporter=junit --test-reporter-destination=\"$KEEPDAG_JUNIT_XML\" \"$KEEPDAG_JUNIT_FILE\""}}}
```

## Machine slots

`machine_slots` (default null = no limit) caps the heavy runs on the machine. The slots live in the
machine folder, `$KEEPDAG_MACHINE_DIR`, default `~/.keepdag/machine` (~ is the home from the user
database, as for the accounts registry and the cooldown file), shared by every project on the
machine; devloop passes it to every agent as `KEEPDAG_MACHINE_DIR`. A project's `machine_slots` N lets
its runs take slot-0 .. slot-(N-1) of it, so the machine runs at most the largest N of the projects
at once: give every project the machine's whole capacity, not a share. `max_parallel` stays per
project. What takes a slot: every agent run
except the opener (role creator, also when revising) and memory consolidation (consolidator,
consolidator_peer), which take no slot and start at once even while a regression holds the machine
(every other role, every command of its chain, from just before it starts until its process exits), the
issuer's red check and each case run, and a regression (from before preflight until `full` ends).
A slot is a `flock` on `<machine folder>/slots/slot-<i>` (i = 0..N-1); the files are created when
missing and never deleted. The devloop process that started the run holds the lock, so a
background process an agent leaves behind keeps no slot, and a process that dies frees its slot.
An agent, an issuer's test run and `actl doctor --rehearse` wait for a slot at most
`slot_wait_seconds` (default 3600, null = no limit): the wait does not count against their
own limit (the agent's timeout, `issuer_timeout_seconds`), whose time counts from when the slot
is taken. When nothing comes free in time the waiter stops waiting and reports who holds the
slots: an agent's run ends with the problem `<role> did not start: no machine slot came free
within <W> s (devloop.slot_wait_seconds <L>; devloop.machine_slots <N>, all busy); held by
slot-0: pid <P> on <host> (project <name>, <what>, since <time>); ...` (round feedback, like any
problem of a hand-in), an issuer's test run stops the ticket as `env` with the same sentence, and
the rehearsal prints it and exits 1. The holder of a slot (and of the exclusive mark) writes
`<lock file>.holder` (pid, host, project, started, what) when it takes the lock and removes it
before it lets go; a stamp whose lock is free is not named, a held lock without one is named as
`holder unknown`. The regression's and release's busy sentences name the holders the same way. A regression waits for its slot at most `regression_timeout_seconds`
("unmeasured" when no slot comes free in time) and its run gets `regression_timeout_seconds` from when the slot is taken;
the wait reuses that setting because another group's regression runs at most `regression_timeout_seconds` once it has the machine, so the wait is long enough for it to finish.
Nested runs use their parent's slot: agents get `DEVLOOP_SLOT` (their slot file) in the
environment, and a process with it set takes no slot (an agent's `run_tests.py`); the opener the issuer
runs for a worker's or verifier's `revise` hand-in is a `creator` and takes none either. `run_tests.py` outside a slot (the opener's way to run tests) takes
one without waiting, or runs nothing and exits 2 with machine busy on stderr.
A release (`core/release.py`, at landing and through `tickets.py release`) takes what a regression
takes: one slot, or with `regression_exclusive` the whole machine. It waits at most
`regression_timeout_seconds` (a failed release with the busy sentence when nothing comes free in
time), and its run gets `release_timeout_seconds` from when the slot or machine is taken; its throwaway
worktree and `worktree_setup` are made inside the hold, and its command gets `DEVLOOP_SLOT` or
`DEVLOOP_MACHINE` so a devloop-started run inside it takes nothing.

What holds up a whole group goes first: while a fixer, a merger, a merge gate, or a regression or release
without `regression_exclusive` waits, every other agent and test run of every project leaves the next free
slot (and, for a test run, the next free place) to it (`slots/first`, `slots/first-test`). Nothing that runs is
stopped.

`max_test_runs` (default null = one per 8 GiB of memory, at least 1; counted only when `machine_slots`
is set) caps the test runs on the machine: the slots bound agents, but an agent's own `run_tests.py`
runs inside its slot, so without this cap every agent could start browsers or emulators at once.
Each test run (the issuer's, `run_tests.py` inside or outside an agent, a merge gate, the rehearsal,
a regression or release without `regression_exclusive`) also holds a `flock` on one of
`<machine folder>/slots/test-<i>` (i = 0..N-1) for its whole run; as with slots, the largest N of the
projects governs. A test command gets `DEVLOOP_TEST_RUN`, so a run nested in it takes no place.

The cap protects memory, so a project can say which tests need it: `heavy_tests` (default null = every
run counts) lists `fnmatch` patterns of the ids that start a browser or an emulator, such as
`["test_browsers*", "e2e/*"]`. With it set, only a run that has such an id (or an id that holds one), or
more than 20 ids, takes a place; every other run of the issuer, a merge gate or `run_tests.py` starts at
once, still under its agent's or its own machine slot and never beside an exclusive regression. A
regression, a release and the rehearsal always count. `[]` = only the runs of more than 20 ids.

On macOS a run that is not light, of a project that names `heavy_tests`, wakes the display and keeps it on until it
ends (`caffeinate`, #119): with the display off, headless Chromium draws at 10-20 frames a second, and tests that
count frames or wait short times go red. A project without `heavy_tests` is left alone.

Runs get a `max_test_runs` place in the order in which they began to wait (#112), across projects. Before them go
what holds up a whole group (a merge gate, a non-exclusive regression or release), then the tests of a
ticket that only has to merge and those a fixer or merger asks for. The line is `<machine folder>/slots/line`, one locked file per waiting run. A
ticket whose tests wait longer than 30 s gets the history events `waiting to run tests` (with the reason) and
`test run started`; the board shows its position. When the worker asked to run its tests and got no
place, and just those tests are then red in the issuer's run, the round is free (`agent_env`, #111).

When a test run or an agent run ends in any way, devloop stops every process group that still holds
a process with that run's `KEEPDAG_TEST_OUT` or `DEVLOOP_RUN_DIR` in its environment
(`core/osx.stop_marked`): a browser driver or emulator in a session of its own is not reached by
stopping the run's own group. macOS hides the environment of its own programs (`zsh`, `grep`), so an
agent run's descendants are also recorded every 5 s while it runs (`core/osx.Family`) and stopped
with it, even when their parents are gone. `SHARED_DAEMONS` (Gradle, Kotlin, adb) stay: later runs share them.

`regression_exclusive` (default false) makes a regression take the whole machine, which keeps every
other test run off it. Agents are never kept off by the exclusive mark: an agent takes its slot as
above and keeps running beside it. It
needs `machine_slots` (exclusivity is counted in slots; true without a slot count stops every devloop
script). The mark is a `flock` LOCK_EX on `<machine folder>/slots/exclusive`, held by the regression
from the moment it starts waiting until it ends, so no new test run starts meanwhile; with it held,
the regression waits for the test runs in flight (a LOCK_EX on `<machine folder>/slots/tests`), not for
agents, then runs preflight and `full`. A test run is the issuer's red check and each case run, and
`run_tests.py` inside or outside an agent: it needs a LOCK_SH on the mark only while it takes its
slot (`slots/slot-<i>`, none when `DEVLOOP_SLOT` is set: it uses its parent's slot), then holds a
LOCK_SH on `slots/tests` for its whole run. The issuer's wait for it is a slot wait (at most `slot_wait_seconds`, its
time limit counts from when the slot is taken). `run_tests.py` does not wait, inside an agent
neither (the wait would use up the agent's own timeout): while the mark is held it runs nothing and
exits 2 with machine busy on stderr. Only for a `max_test_runs` place it waits, at most 300 s, and the next call of the same agent keeps
its position in the line. A call that mixes heavy and light tests runs the light ones at once when no place is free, and only
the heavy ones wait. The regression's test commands get `DEVLOOP_MACHINE` (the
mark's path) in the environment, and a test run with it set takes nothing (no slot, no lock, never
busy). A regression waits for the whole machine at most `regression_timeout_seconds` ("unmeasured" when the
machine is not free in time) and its run gets `regression_timeout_seconds` from when the machine is taken, and a regression that dies leaves nothing locked. With
`machine_slots` set every test run, regression and release of every project honours the mark and
holds a share of `slots/tests`; `regression_exclusive` decides only whether this project's
regressions and releases take the whole machine.

## Machine presence

Every project on the machine can see which runs are going, whether or not it holds a slot (#88). A run
declares itself with `core/machine.register(project, what)`: a file `<machine folder>/runs/<id>.json`
(`pid`, `host`, `project`, `what`, `started`, `cwd`) that its owner keeps a `flock` on until it ends; a
file nobody locks belongs to a dead owner and is removed the next time anyone lists. Registering
never waits and never refuses (a machine folder that cannot be written only loses the record), and
it blocks nothing: `machine_slots` null still passes freely, and no run waits because of another
project's registration. The places that register: `scripts/testiface.py` for `quick`, `run`, `full`
and `regression` (`what` = `tests <command>`), `scripts/adapter-unittest.py full` / `run` when run
directly (not its `--shard` children), `regression.py` (`regression`) and a release command
(`release`). A run nested in a registered one (the environment names it in `KEEPDAG_MACHINE_RUN`)
adds nothing. `core/machine.others()` lists the live registrations of other runs and
`others_line()` says them in one sentence ("" when none); the host sample's `runs` field carries
them to the board's host tab.

## Time limits

Each limit, its key and its default:

- `devloop.agent_timeout_seconds` (default 3600): one agent run (worker, verifier, reviewer,
  fixer, memory agents, the opener).
- `devloop.issuer_timeout_seconds` (default 10800): one issuer, from claim to merge or stuck. The
  issuer gives an agent the smaller of `devloop.agent_timeout_seconds` and its own time left, and
  gives each of its test runs (the red check, each case run, a blocked worker's ids) its time left
  as the caller's `KEEPDAG_TEST_TIMEOUT`. The test runs of a round that ended free `unfinished`
  because a test limit (not the issuer's own time left) cut its case or unit run do not count
  against it either (#78): a limit too small for the selection does not starve the next worker;
  such rounds are bounded by the round cap and `devloop.max_unfinished_rounds`.
  Once a round's agents have handed in and its gates began, the limit no longer cuts anything
  (#115): the cases, the unit tests, the reviewer and the merge run to their end, each under its own
  limit, and the ticket merges. With the time over, the affected and selected runs are left out (one
  `affected and selected tests not run` event) and the group regression covers them. A round that ends
  red stops the ticket (`timeout`) at the start of the next one.
- `tests.timeout_seconds.<command>` (testiface's defaults: preflight 60, quick 600, select 60,
  run 1800, full 3600, regression 2700): one test command; a caller's smaller `KEEPDAG_TEST_TIMEOUT`
  wins.
- `devloop.regression_timeout_seconds` (default 10800): a regression's run, and its wait for a
  slot or the machine.
- `devloop.release_timeout_seconds` (default 3600): the release command at landing.

A wait for a slot (`devloop.machine_slots`) and a wait for a quota reset or a parked command do not
count against the agent and issuer limits: their clocks stop while they wait. A wait inside the
project's own test command (its own lock, an emulator start) counts as running, because devloop
cannot see it.

A command of an agent's chain that ended out of quota does not count either (#90): the next command
starts with the whole agent limit, as after a quota wait. The cost row's `seconds` and the timeout
text still count from the run's start (the cost row less its quota and parked waits). The issuer
passes its own time left (`outer` of `agents.start`), and no command of its agents runs past it.
There is no rule on a silent log: claude writes its log once, at the end, and an agent waiting on a
background test run is silent for as long as the test runs.

When a limit stops a run, the text says which limit fired, its value and where the time went
(whole seconds, rounded down).

An agent (the round's feedback, `Hand.problem`):

`<role> ran out of time and was stopped: its limit was <L> s (<source>); <W> s passed since it started, of which <S> s waiting for a slot (devloop.machine_slots) and <Q> s waiting for a quota reset or a parked command, which do not count`

`<source>` is `devloop.agent_timeout_seconds` for a run started with no limit name, `the revising opener's limit` when the revising opener's own cap was the smaller one, and, when the issuer's time left was smaller than devloop.agent_timeout_seconds, where the issuer's time went (#78), so that the run does not read as a slow agent:

`the issuer's time left under devloop.issuer_timeout_seconds (<I> s): <U> s of it went to agent runs <A> s (<role>: <n> run(s), <s> s; ...), the issuer's own test runs <T> s (<k> run(s)) and other work <O> s (the opener's revisions, git, worktrees)[; <F> s in <m> test run(s) of free unfinished rounds did not count]; this run got only what was left`

The agent text then ends with what the command was waiting on, listed (`ps`) just before its
process group is stopped: `; processes still running when it was stopped: pid <p> (<s> s) <command line>; ...`
(the command itself left out, oldest first, at most 10, each command line cut to 200 characters),
`none besides the command itself`, or `could not be listed`.

An agent run counts from its start to its end, less its own slot and quota waits; other work is the rest of the counted time. A case or unit run the issuer's time left cut names the same text as its limit in its `timeout:` feedback.

The issuer (the stuck text and the decision page that carries it); S counts its agents' and its
own test runs' slot waits, Q its agents' quota and parked waits:

`issuer ran longer than <L> s (devloop.issuer_timeout_seconds): <W> s passed since it started, of which <S> s waiting for a slot (devloop.machine_slots)[,] <Q> s waiting for a quota reset or a parked command[ and <F> s in <m> test run(s) of free unfinished rounds], which do not count; the time that counts went to agent runs <A> s (...), the issuer's own test runs <T> s (<k> run(s)) and other work <O> s (the opener's revisions, git, worktrees)`

An issuer's test run (the red check, a case run, a blocked worker's ids) that testiface stopped on
a line naming `the caller's KEEPDAG_TEST_TIMEOUT`: every text that carries that line (round feedback,
the red-check feedback, an env page) also carries

`; the caller's KEEPDAG_TEST_TIMEOUT was <n> s: the issuer's time left under devloop.issuer_timeout_seconds`

A line that names `tests.timeout_seconds.<command>` gets nothing added.

A project with a browser layer may need more than the defaults: suggested are devloop.agent_timeout_seconds 7200 and devloop.issuer_timeout_seconds 14400 (what one project needed for a verifier that ran its browser cases about a dozen times with a fresh emulator each), tests.timeout_seconds.run at least its slowest case run, and tests.timeout_seconds.full and devloop.regression_timeout_seconds at least twice its measured full run.

## Roles

Every role is an agent started by a script with a prompt on stdin; it hands in one JSON file.
Every role runs the shared chain `devloop.agents.default` (built-in: `DEFAULT_AGENTS` in
`devloop/core/config.py`, one claude opus command) with its own effort and, for the simple roles, its
own model (`devloop.roles`, built-in `ROLE_SETTINGS`); a role given in `devloop.agents.<role>` runs that
chain instead (D-116, see Shared chain and role settings). The column below is the built-in result.

### Shared chain and role settings (D-116)

- `devloop.agents.default` is one chain, of the same shapes as a role chain (a command, a list of
  commands, `{"rotate": [...]}` tiers, accounts entries), and it runs every role that has no chain of
  its own. Built-in: `[["claude", "-p", "--model", "opus", "--effort", "medium", ...]]`. Every
  command in it names its model (D-113), as in a role chain.
- `devloop.roles.<role>` holds the role's small settings: `"effort"` (low, medium, high, xhigh, max;
  built-in: creator xhigh, every other role medium) and, for `worker_simple` and `verifier_simple`
  only, `"model"` (built-in `"sonnet"`; null = the shared chain's own model). A role given only some
  keys keeps the built-in value of the others; an unknown role or key, an effort outside the set or
  an empty model makes the config fail with a text naming `devloop.roles`.
- How a role shapes the shared chain: every accounts entry runs at the role's effort (the entry's
  own `"effort"` is replaced), its claude accounts on the simple model for a simple role, and claude
  without Edit for the read-only roles (creator, reviewer, consolidator, consolidator_peer). A command
  of exactly the built-in claude shape is built again with the role's tools, effort and model. Any
  other command keeps its argv as written except: its `--effort` value is replaced by the role's (a
  `claude` command without one gets `--effort` appended, another program without one gets nothing),
  and a `claude` command's `--model` is replaced by the simple model for a simple role (a wrapper's
  `--model` is left alone). Tier members are shaped one by one.
- `devloop.agents.<role>` given (not the empty value of a simple role) is that role's override: it
  runs exactly as written, as before D-116, and its `devloop.roles` settings do not apply. The
  consolidator no longer defaults to fable; a project that wants it writes
  `"consolidator": [["claude", ..., "--model", "fable", ...], ["claude", ..., "--model", "opus", ...]]`.
  A simple role given `[]` or null runs its full role's chain: that role's own when it has one, else
  the shared chain with the full role's settings (no simple model).
- Example:

  ```json
  "devloop": {
    "agents": {"default": [{"accounts": ["claude/*", "codex/c1"], "model": {"claude": "opus"}}]},
    "roles": {"creator": {"effort": "xhigh"}, "worker": {"effort": "high"},
              "worker_simple": {"model": "sonnet"}}
  }
  ```

  Here every role runs the claude accounts on opus (simple tickets on sonnet) then codex/c1 on its
  registry model, at its own effort.
- Porting a project with one chain per role: nothing has to change (each listed role is its own
  override). To share, move the common chain to `devloop.agents.default`, delete the roles whose
  chain differed only by model or effort, and put those differences in `devloop.roles` (efforts;
  sonnet for the simple roles is built in). Keep a role in `devloop.agents` only when it needs other
  commands or another model than the shared chain (e.g. a fable consolidator). `actl doctor` shows per
  role which chain it runs, with its models and efforts.

| Role | Script | When | Default models | Writes |
|---|---|---|---|---|
| `creator` | `ticket_creator.py` | for the main session's request, or run by the issuer for a worker's or verifier's `revise` hand-in | opus xhigh | hand-in `tickets` (tickets and DAG entries, each entry naming the ticket's `group`: an open group from the prompt's `## Groups` or a new `new-g<n>`; a group that cannot work is refused before anything is written), `placement` (a placement run's new `group` and `depends_on` for the hand-in's tickets, D-154), `revised` / `unchanged` (a ticket revision), `question` or `rejected` |
| `worker` | `ticket_issuer.py` | for each ticket round (complex tickets) | opus medium | code and unit tests committed on the ticket branch; hand-in `done`, `revise` (with its `reason`: the issuer runs the opener's revision and the next round starts with its outcome) or `blocked` (with optional `failing` test ids: devloop runs them on the ticket branch, and when they pass the worker runs again on the next command of its chain in a round that does not count; otherwise a `blocked` hand-in gets one decision page, unless a revise escalated in that round: its page is the page) |
| `worker_simple` | `ticket_issuer.py` | instead of `worker` when the ticket has `complexity: simple` | sonnet medium | the same as `worker` |
| `verifier` | `ticket_issuer.py` | at the same time as the worker, for tickets that need one; the issuer takes the two hand-ins in the order the runs end, within devloop.poll_seconds, while the other still runs (#92: a verifier that dies at once moves on to its next command beside the worker) | opus medium | the acceptance cases (marked as described below) on the branch `t/<id>-cases`, in `<worktrees>/t<id>-cases`: a clone of its own, not a worktree of the project repository (#43), made with `git clone --no-local --depth 1 --single-branch` of that branch and its remote removed, so neither a ref nor an object of the worker's `t/<id>` is in it (alternates would share objects and expose them; depth 1 keeps the copy to one commit); devloop.worktree_setup runs there as in a worktree, the issuer fetches the clone's branch back into the project repository (where the red check, the case comparison and hard_block read it) when the verifier finishes, at a handoff and before each rebase, and moves the clone onto the rebased branch after it; hand-in `cases`, or `revise` (with its `reason`, as the worker's) |
| `verifier_simple` | `ticket_issuer.py` | instead of `verifier` when the ticket has `complexity: simple` (configured `[]` or null: the `verifier` chain) | sonnet medium | the same as `verifier` |
| `reviewer` | `ticket_issuer.py` | after the worker's change passed the ticket's cases (D-148 item 5), for complex tickets | opus medium | hand-in `review` (verdict pass or fail, feedback); edits nothing |
| `fixer` | `auto_fixer.py` | when the regression on an integration branch is red | opus medium | the fix committed on the integration branch, by the tickets' current content (plus the group's latest user note as the user's ruling, the only thing that lets it go beyond D-089); hand-in `done` (it changes no acceptance case and no test but an old one a group ticket's acceptance redefines, listed in `updates_tests` or declared in `test_updates`, #58 / D-110: a round that changed another refuses: a decision page, the branch back on `fix_start_sha`, the group stops) or `decision` (two tickets contradict: a decision page, the group stops; `blocked` is the same) or `rejected` (it judged a board note an injection and acted on none of it: a decision page, the group stops; a merger's `rejected` gets the same page, F-12); a fixer that ends off the integration branch has its commits fast-forwarded or cherry-picked onto it, or else they are kept under `refs/devloop/dropped/<gid>-r<round>` and a decision page stops the group |
| `merger` | `auto_fixer.py` (its merge step) | when a fix round's branch lacks main and git's merge of main conflicts, takes a test line both sides changed the same way (a review, #67), or fails the merged tickets' own tests (#74); before a group's first ticket when groups do not run in parallel (#75) | opus medium | the merge commit of main into the integration branch (parents: the branch head and main), combining both sides' intent, with any edit outside the hunks that needs (or that the main session's ruling names); hand-in `done` (core.merging.check, hard_block on its own edits, then every merged ticket's cases and unit ids run on the merge; a red that was there before is not counted; D-132's line audit is recorded as findings only; failed: one more run with the failing tickets and tests, then a decision page for the main session) or `semantic` (both sides changed the same behaviour differently: a decision page for the main session); see **Merge step** |
| `consolidator` | `memory_keeper.py`, started by `ticket_controller.py` in `consolidate()` | when a memory file has 5 lessons waiting, or its oldest lesson is 3 days old, at most once per 24 h per file | opus medium (no fable by default, D-116) | hand-in `memory`: the new text of one memory file and the lessons it dropped; `memory_keeper.py` writes the file |
| `consolidator_peer` | `memory_keeper.py` | only when `unlimited_tokens` is on, to review the consolidator's draft | opus medium | hand-in `review` (agree or change, notes) kept in `memory/discussions/` |

The `worker` (and `worker_simple`) and `fixer` prompts carry the least-code ladder and the never-cut list, adapted from [ponytail](https://github.com/DietrichGebert/ponytail) (MIT).

## Accounts and keys

Every agy, claude and codex account devloop may run on has one folder in the accounts registry,
which lies outside every repository so that no key or login file is ever committed.

- Where: `~/.keepdag/accounts` by default, where `~` is the home from the user database
  (pwd), not $HOME, so an agent started under a swapped HOME finds the same registry;
  `devloop.accounts_dir` in board/config.json (an absolute path or one starting with `~/`) moves
  it, and `KEEPDAG_ACCOUNTS_DIR` overrides both. devloop passes the resolved folder to every agent,
  adapter and nested run as `KEEPDAG_ACCOUNTS_DIR`. `~/.keepdag` (the registry, `cooldown.json`
  and `machine/` by default) is named in one place, `devloop/core/userdir.py`; its first use in a
  process moves the folder of the project's old name there once (D-128,
  [docs/MIGRATING-TO-KEEPDAG.md](../docs/MIGRATING-TO-KEEPDAG.md)).
- Layout: `<registry>/<cli>/<name>/` is one account (id `<cli>/<name>`; `<cli>` is agy, claude or
  codex; `<name>` is 1-64 letters, digits, `.`, `_` or `-`, starting with a letter or digit). Its
  `account.json` is an object: `"cli"` (the folder's CLI), `"kind"` (`"login"` or `"api_key"`),
  `"priority"`, `"enabled"` (default true), `"model"` (null or a model name, default null) and
  `"key_env"` (null or the environment variable the key is passed in, default null). Other keys
  are ignored; edit the file by hand to disable or re-prioritise an account.
- API keys: an api_key account keeps its key alone on one line in `<dir>/key`, mode 0600
  (`actl accounts add` creates it empty at 0600; a key file other users can read is refused with
  the `chmod 600` fix).
  A key is never printed, logged, put in a prompt, committed or written into a run folder.
- Logins: a login account's folder is the CLI's own config folder; log in once with
  `CLAUDE_CONFIG_DIR=<dir> claude auth login`, `CODEX_HOME=<dir> codex login`, or for agy
  `HOME=<dir> agy` (sign in, then quit it). Whether it is logged in is read from files only:
  claude's `.credentials.json` or the `oauthAccount` of its `.claude.json`, codex's `auth.json`,
  any agy file besides `account.json`.
- Priority: a whole number >= 0, default 10; lower runs first.
- In a chain: `devloop.agents.default` or `devloop.agents.<role>` may be an accounts entry
  `{"accounts": ["claude/*", "codex/c1"], "model": ..., "effort": "medium"}`, and a chain may hold
  accounts entries among its commands and `{"rotate": ...}` tiers. The patterns (fnmatch, against
  `<cli>/<name>`) select the enabled accounts without a problem; each priority level becomes one
  entry in its place, in ascending priority: a level of one account is a command, the accounts of
  one level take turns as a `{"rotate": [...]}` tier (in id order), and the next level is used when
  every account of a level is out of quota or parked (login, no credit). `"model"` is null, one model
  name, or an object of account id or CLI name -> model (an account's own `"model"` otherwise),
  and every selected account must get one this way (D-113);
  `"effort"` is null or low … max. Each account runs through its adapter (claude with the role's
  usual tools, codex `exec --json`, agy with `--max-effort` from `devloop.agy_efforts`, an object
  of agy model -> its top effort, and `--chrome-shim` from `devloop.agy_chrome_shim`, null or the
  Chrome program's absolute path). An entry that selects nothing adds nothing; a chain left with
  no command is an error. The registry is read at every chain start, so an account added, disabled
  or given another priority counts from the next chain start.
- Starting a project (`actl init`): a new project's board/config.json gets a starter devloop.agents
  holding only the shared chain (D-116): `{"default": [{"accounts": [...], "model": {"claude": "opus"}}]}`,
  one accounts entry with `"accounts"` = the ids of the registry's enabled accounts without a problem in
  (priority, id) order and the built-in shared command's claude model (no effort: that is a role
  setting), plus `devloop.roles` with the built-in role settings (creator xhigh, others medium, the
  simple roles sonnet); an account of another CLI is listed only when its registry file gives its
  `"model"` (D-113). With no such account nothing is written and init says how to add one. `actl init
  --print-agents` prints the devloop.agents block for the project's registry and writes nothing; an existing board/config.json is never changed
  (`actl init` refuses it). The block names explicit ids because the registry is shared by every project
  on the machine; patterns such as `"claude/*"` in place of the ids pick up accounts added later.
- The init wizard (`scripts/init_wizard.py`): `actl init` asks questions only when stdin and stdout
  are both terminals, or with `--interactive` (answers may then be piped, one per line); `--yes`, or
  no terminal (an agent's shell, a test), is the non-interactive init above, unchanged. It asks, each
  with a default detected from file names (Enter takes it, `-` clears it): the agent CLIs to use (it
  lists those on PATH and the registry's accounts, reading no key, and prints the `actl accounts add`
  command for a CLI with no account; the starter chain keeps only the chosen CLIs' accounts), the test
  runner (pytest and node:test through the junit adapter, Python unittest through the built-in one,
  go / cargo / make / npm test or any other command through `scripts/adapter-command.py`, which runs
  the command as the whole suite under one test id, `all`), `devloop.release` (default `"true"`,
  nothing to release; never run by the wizard), `hard_block.paths` (suggested from decision docs,
  deploy and release scripts, service and CI files and secret-looking names, which it never opens)
  and ports or hostnames for `hard_block.patterns`, `devloop.worktree_setup` when a lockfile is there,
  and `devloop.phase`. It shows a summary and writes only after a yes, through the same writer as the
  non-interactive init, then runs `actl check`'s validation, offers `actl doctor` and prints the next
  steps. Ctrl-C, end of input or a no writes nothing. On an existing board/config.json it asks first,
  takes the current values as the defaults, keeps every key it does not ask about and replaces the
  file only after the summary is confirmed.
- `actl accounts list` prints `registry: <folder>` and one line per account,
  `<id> | <kind> | priority <P> | enabled|disabled | <readiness> | <state>`: readiness is
  `logged in: yes|no` or `key: yes` / `key: no (<what to fix>)`; state is `needs login`,
  `no credit (re-checked after <time>)` and `quota until <time> (<model>)` from the cooldown file,
  or `ready`. A broken
  account prints `<id> | broken: <problem>`. `actl accounts add <cli> <name> --kind
  login|api_key [--priority P]` creates an account and prints what to do next.
- claude: `devloop/adapters/claude --account claude/<name> <claude arguments>` runs the claude CLI
  on that account with every argument after the id unchanged: a login account's folder as
  `CLAUDE_CONFIG_DIR`, an api_key account's key in its `key_env` (else `ANTHROPIC_API_KEY`), no
  other credential variable, HOME the real home. The claude CLI it runs is the first one on PATH
  (besides the adapter). The adapter is named claude so devloop treats it as the claude CLI: the
  ticket's `--effort` is appended, and transcripts are read from the account's folder. An account
  that cannot run (no folder, broken, disabled, unusable key) is refused with one line
  `<id> is not logged in: <problem>; then run ...`, so devloop parks it as a login failure.
- codex: `devloop/adapters/codex --account codex/<name> <codex arguments>` runs the codex CLI on
  that account: every codex account gets its own `CODEX_HOME` (the account's folder; an api_key
  account too, so a key codex does not take never falls back to a login in ~/.codex), an api_key
  account's key in its `key_env` (else `CODEX_API_KEY`), no other credential variable. A
  `config.toml` a project needs goes into the account's folder. The ticket's `--effort E` becomes
  `-c model_reasoning_effort="<E>"` right after `exec` (`max` becomes `xhigh`). Refusals are as
  the claude adapter's, with the add hint `actl accounts add codex <name> --kind login|api_key`.
- agy: `devloop/adapters/agy --account agy/<name> [--model M] [--effort E] [--max-effort T]
  [--chrome-shim PATH] <agy arguments>` reads the prompt from stdin and runs the agy CLI:
  the prompt goes to agy as its -p argument (agy takes it no other way; a prompt over 120 KiB is
  refused with exit 2 before agy starts, since Linux caps one argument at 128 KiB), with `--output-format json`, `--dangerously-skip-permissions` and
  `--settings '{"enableTerminalSandbox": false}'` (the sandbox blocks loopback HTTP), plus
  `--add-dir $DEVLOOP_RUN_DIR`. HOME is the account's folder (one agy login per HOME; git still
  reads the real ~/.gitconfig), an api_key account's key goes into its `key_env` (else
  `GEMINI_API_KEY`, inferred), no other credential variable. agy encodes the effort in the model
  id: the effort is folded into the model id only with --max-effort (`--model M --effort E
  --max-effort T` runs model `M-<lower of E and T>`; without `--max-effort` the model is passed as
  written). `--chrome-shim P` writes `<account folder>/.keepdag-chrome-shim`, which runs P
  with `--use-mock-keychain`, and sets `CHROME_BIN` to it (the swapped HOME has no login keychain,
  so headless Chrome would hang). On macOS, when `<account folder>/Library/Keychains/login.keychain-db`
  exists, the adapter first runs `security unlock-keychain -p "" <that file>` with HOME set to the
  account folder (agy keeps its OAuth token there, and the keychain starts locked after a reboot);
  only the empty password is tried, and any failure is silent and does not stop the run. agy's output is printed as it comes, its stdout lines behind
  `agy-out| ` and its stderr lines behind `agy-err| `, and agy's usage and
  errors are restated as codex events: `thread.started`, `turn.completed` with cache reads
  counted in the input tokens, and an `error` event with agy's own text (the last 2000
  characters of its stderr, then of its stdout) when the run did not
  succeed (exit 0 and `"status": "SUCCESS"`). Refusals are as the claude adapter's, with the add
  hint `actl accounts add agy <name> --kind login|api_key`.

## Context limits (`devloop.large_read_bytes`, `devloop.bash_max_output`, #71)

An agent's token cost is roughly turns times context, and a file or command output that enters the
context stays there for every later turn. A line in the prompt asking agents to read ranges and to
delegate did not change what they do, so devloop enforces two limits mechanically.

`devloop.large_read_bytes` (default 20000; null or 0 = off): every claude command devloop starts
(plain `claude` or the claude account adapter) gets a PreToolUse hook in its `--settings`:
`devloop/hooks/large_read.py --limit <bytes> --log <run_dir>/agent-<n>.hook.jsonl`. It denies a
`Read` with neither `offset` nor `limit` (nor `pages`) of a regular file larger than the limit
(images and PDFs excepted), and a `Bash` call whose whole command is a bare `cat [display flags]
FILE...` naming such a file (anything with a pipe, redirection, `;`, `&`, substitution or glob, and
every other program, is left alone). The denial reason tells the agent to find the lines with
`grep -n` and read that range; in a run that delegates (`devloop.delegate_reading`) it also says to
ask a helper subagent for the fact, followed by the run's delegate line (which the prompt keeps too).
The same hook denies a `Bash` that searches the whole machine or home folder (`grep -r`, `rg`, or
`find` without `-maxdepth`, on `/`, `/Users`, `~` or `/Volumes`), inside a subagent too: such a search
runs for hours, and on macOS every protected folder it meets opens a permission request. Codex and agy
have no hook: for them the rule is the line `agents.SEARCH_LINE` in every role's prompt.
Other calls made inside a subagent (the hook input has an `agent_id`) are allowed: a helper reading for a
fact is what the denial asks for. A path that cannot be stat'ed and any input the script cannot read
are allowed. Each denial appends one JSON line `{"at", "tool", "path", "bytes", "limit"}` to
`agent-<n>.hook.jsonl` beside that attempt's `agent-<n>.log` (no file = nothing denied). The hook lives
only in that run's command line: the main session and the user's own Claude Code never load it. The
command's own `--settings` (inline JSON or a file, every occurrence, merged in order) are kept,
their hooks included, and passed as one inline `--settings`; when one of them cannot be read the
command runs as configured, without the hook. A settings value `disableAllHooks: true` turns it off.

A claude command gets `CLAUDE_CODE_SHELL=/bin/bash` unless the environment names a shell: in zsh, the macOS
default, an unquoted `grep --include=*.py` is an error and searches nothing.

`devloop.bash_max_output` (default 15000; null or 0 = each CLI's own limit): a claude command gets
`BASH_MAX_OUTPUT_LENGTH=<value>` in its environment, the number of characters of a command's output
Claude Code keeps (its default 30000, its maximum 150000; a `bashOutputMaxChars` setting wins over the
variable). A codex command gets `-c tool_output_token_limit=<value // 4>` right after `exec` (codex
counts that budget in tokens, for every tool output), unless the command already sets that key. The
agy CLI has no setting devloop can pass, so agy agents are not capped; `actl doctor` prints one row for
each key saying what each CLI gets.

## Prompt size (`devloop.prompt_limits`, #82)

Some commands cannot take a large prompt at all: the agy CLI reads it only as one `-p` argument, and
Linux caps one argument at 128 KiB, so the agy adapter refuses a prompt over 122880 bytes before agy
starts. Before every command start of every role (worker, verifier, reviewer, fixer, opener, merger,
memory consolidation), devloop measures the prompt that command would get (UTF-8 bytes, its memory
and delegate line included) against the command's known limit: `devloop.prompt_limits` looked up by
account id (`agy/a1`), `argv[0]` as configured, program basename, then account CLI (`agy`); else the
built-in limits (`agy`: 122880). A null value means no limit. A command over its limit is not started:
the chain falls through as for a missing command, with a `fell_back_from` row `{"outcome": "prompt
too large", "bytes", "limit"}`. Nothing is parked and no page is sent: it is not the account's or the
agent's failure. A run whose log says its adapter refused the prompt for its size ("the prompt is N
bytes, over the M ...", or a "cannot start ...: Argument list too long" line of the adapter's own)
is the same fall-through; that command is skipped for the rest of the run. When no command of the
chain can take the prompt and none is parked to wait for, nothing more runs: the Hand's problem says
"<role> did not run: its prompt is N bytes, larger than every command of its chain can take (...)".
That case is handled exactly like an abnormally large prompt, below.

### Abnormally large prompts (`devloop.prompt_max_bytes`, D-147)

A prompt far larger than any role normally gets means something upstream went wrong (#82: a merger
prompt of 954 KB, 945 KB of it one test list). `devloop.prompt_max_bytes` (default 307200; null =
off) is that line: `agents.start` measures the prompt the chain's first command would get once,
before any command or machine slot is taken, and over the line nothing starts. The default is about
twice the largest prompt realistic inputs give (a fixer of a 12-member group with a 20 KB red list:
~150 KB; a merger ~135 KB; the consolidator ~135 KB; the opener with 150 open tickets ~110 KB; worker
and verifier with 5 long feedback entries and the 8000-character test guide ~85 KB; reviewer ~40 KB)
and a third of #82's prompt.

Over the line, or when no command of the chain can take the prompt (above), no agent runs, the
round is not counted, nothing is retried, and the main session gets one decision page (audience
`main`: no notify push), written by `core/promptsize.py` for every role: the role, the ticket or
group, the size, the threshold or each command's limit, the five largest sections of the prompt
(split at `## ` headings, heading and bytes), the prompt file in the run dir, and the options
(shorten the source or revise the ticket; raise `devloop.prompt_max_bytes` or add a command that
takes it, then retry; cancel). Per role:

| Role | What happens |
|---|---|
| worker, verifier, reviewer | The round's other agents are stopped; the ticket is stuck (reason `prompt`, `stuck.too_large` holds the record) with its round back by one. Page options: revise, retry, cancel. A reviewer's case keeps the worker's work (`kept_work`: the branch head and the brief): a retry of the unchanged ticket on that head runs the reviewer (and the verifier when the ticket has no cases) without the worker. |
| fixer, merger in a fix round | auto_fixer exits 8 with the branch back at its head; the controller does not count the round, starts no regression and pauses the group (`paused.reason` `prompt`, `fix_retry`) until `actl tickets rerun gN`. Page options: rerun, group-cancel. |
| merger before a group's tickets (#75) | auto_fixer exits 3; the group's tickets wait (`merge_wait`) until `actl tickets ready gN`. |
| opener, revising opener | `ticket_creator` exits 1 with one stderr line; no second attempt. An issuer whose worker's or verifier's revision hit it leaves the ticket stuck (`prompt`), the reviser's page being the page. |
| consolidator, consolidator_peer | `memory_keeper` exits 6 (also when the `unlimited_tokens` peer or the second consolidator pass is the one over the limit: the draft is dropped, nothing is written); the lessons stay queued; the attempt is recorded with `too_large` and `ok` null (not a failure) and `last` set, so the file is tried again only after the usual gap; the page (ref: the memory file) is not written again while unread. |

The merger prompt names the tickets' tests in short (`core.mergegate.listing`): per ticket at most 12
names, each id collapsed to the id it is nested under (`mod.Class.test` -> `mod.Class` -> `mod`,
`path::Class::test[p]` -> ... -> `path`, the rule of `scripts/testids.py`) with how many ids it covers,
the section capped at 6000 characters. The full id list of each ticket, which the gate runs, is in
`ticket-tests.json` in the merge's run dir, and the prompt points to it.

## Write sandbox (`devloop.sandbox`, #44)

Off by default, except in the stable phase (below). Without it nothing limits what a running agent writes outside its worktree:
`hard_block` only checks the diff before the merge, and the adapters turn the CLIs' own sandboxes
off (codex `--sandbox danger-full-access`, agy `enableTerminalSandbox: false`). With
`devloop.sandbox` on, every agent process devloop starts (worker, verifier, reviewer, fixer,
opener, consolidator: everything core/agents.py spawns) runs under an OS sandbox that lets it
read the whole file system but write only to:

- its working directory (the ticket's worktree, the fixer's tree, the opener's project root, the
  consolidator's pool clone) and, when that is a git worktree, its git folder and the
  repository's common git folder (a commit writes objects and refs there);
- its run dir (prompt, agent log, result.json);
- the system temp dir (`$TMPDIR` of the agent's environment, else `tempfile.gettempdir()`);
- the account folder the command uses: an adapter command's `<registry>/<cli>/<name>` (the
  CLAUDE_CONFIG_DIR, CODEX_HOME or agy HOME); a plain `claude` command's `$CLAUDE_CONFIG_DIR`,
  else `~/.claude` and `~/.claude.json`; a plain `codex` command's `$CODEX_HOME`, else `~/.codex`;
- every path in `devloop.sandbox_writable` (a list of absolute paths or `~/...`, default `[]`).

The pool is not on the list: agents hand their results in through result.json and the scripts
write the pool. Paths that do not exist when the agent starts are left out. The network is kept.

Values: `"off"` (the command is spawned exactly as before), `null` (the default: off in explore
and iterate; in the stable phase it runs as `"auto"`, D-114), `"bwrap"`, `"sandbox-exec"`, or
`"auto"` (bwrap on Linux, sandbox-exec on macOS, refused elsewhere). The mode is resolved only in
`devloop/core/sandbox.py` (`mode_of(cfg, rules)`); every agent start passes the phase's rules.
When the sandbox is on and its program is not on PATH, no agent starts. devloop never falls back
to running unsandboxed. Every refusal names two ways out: the platform's fix (Linux: install
bubblewrap; macOS: sandbox-exec ships at /usr/bin/sandbox-exec, put /usr/bin on PATH; bwrap that
cannot make namespaces: allow unprivileged user namespaces) or `set devloop.sandbox to "off" in
board/config.json`.

- An explicit mode (`"auto"`, `"bwrap"`, `"sandbox-exec"`): the issuer stops the ticket with an
  `env` page, the auto_fixer reports an `env` page for the group, the opener and the memory
  keeper exit with the error.
- The stable default (`null` in stable): the controller checks once per tick (board/config.json
  read again, so a switch to `"off"` counts at the next tick) and, while the program is missing,
  starts no issuer, fixer, merge step or memory keeper (running work finishes; a fix round that
  comes due waits with `fix_retry`; a verified group still lands). It writes one `env` page with
  ref `sandbox` when the hold begins (none while an unread one is in the inbox, none more while
  the hold lasts, read or not); once the program is there or the key is `"off"` the unread page
  closes itself and work starts at that tick. A run without `--forever` that ends held exits 3.
  `actl new` and the release-red opener refuse through agents.start with the same text.

`actl doctor` prints one row with the mode in force and the program it found (`info:
devloop.sandbox: auto -> bwrap (/usr/bin/bwrap)`; in stable with the key unset `unset -> auto
(stable phase) -> bwrap (...)`), an error row naming both ways out when the program is missing
(the phase is read as the phase row reads it).

Platform notes:
- Linux: `bwrap --ro-bind / / --dev /dev --proc /proc --unshare-pid --bind <p> <p> ... -- <command>`
  (install bubblewrap; it needs unprivileged user namespaces, so a container or a distribution
  that turns them off makes every agent fail at start: check with `bwrap --ro-bind / / true`).
  The agent has its own pid namespace (needed for the fresh /proc); devloop still stops it by its
  process group.
- macOS: `sandbox-exec -p <profile> <command>` with a generated profile: `(allow default)`,
  `(deny file-write*)`, then `file-write*` allowed under each writable folder (`subpath`), at each
  writable file (`literal`) and under /dev. sandbox-exec is deprecated by Apple but still ships in
  /usr/bin; paths are resolved with realpath (/var -> /private/var).
- Cache folders a CLI writes besides its account folder (for example `~/.cache`, `~/.npm`, a
  plain `agy` command's folders, a project's build cache) fail under the sandbox; add them to
  `devloop.sandbox_writable`. A plain `claude` without CLAUDE_CONFIG_DIR saves `~/.claude.json`
  by renaming a temp file next to it in `~`, which the sandbox refuses: use an account (its folder
  holds `.claude.json`) or set CLAUDE_CONFIG_DIR.

## Agents, models and tests (D-084)

- `agents.<role>` is one command or a chain of commands; the next one is tried when a command is
  not installed or its run ends saying the account is out of quota (a quota phrase or a readable
  reset in what the CLI itself said, without a hand-in: for a claude `--output-format json` log
  its result object's `result` when `is_error` is true, never when it is false; for a codex
  `exec --json` log its error and turn.failed events (and error items), and when none of those
  says login, credit or quota and the run exited non-zero, the non-JSON lines of its tail that are
  not the model's own output (never `agy-out| ` lines; a first line the 8000-character window
  cuts is left out) (a wrapper that restates its cost as codex events but prints "agy.sh: usage
  limit reached ... Resets in 88h" as a plain line, #46);
  for any other log its tail; `agents.cli_error`). When the last command of the chain says quota, the issuer
  waits for the reset read from the CLI's message ("resets 3pm", "resets 3:30pm", "resets at
  15:00", "will reset at 5pm" as local time; "resets in 2h 30m" / "in 45m" / "in 1 hour" / "in 1d2h3m", also joined without spaces: "RESOURCE_EXHAUSTED: ... Resets in 2h14m."
  (a trailing seconds part is ignored; the sign `resource exhausted` counts as out of quota);
  codex's "try again at Nov 11th, 2026 2:23 AM" (year optional), "try again at 2:23 AM" and
  "try again in 2 days 3 hours 5 minutes"; "... limit reached|<epoch>"; the last one in the message wins; a minute is added) or, when none
  is readable, `devloop.quota_retry_seconds` (default 1800), then runs the chain again from its
  first command. The chain started again after a wait is the chain as board/config.json gives it
  at that moment (read again, with the run's effort, from the run's first index), and a parked wait
  ends as soon as that chain changes. The wait costs no round, no feedback entry and no issuer time
  (`issuer_timeout_seconds` moves by it) and holds no machine slot; the ticket stays running with
  a `waiting` mark and the board shows 額度用完. A round agent's quota or parked wait no longer
  holds back taking the other agent's hand-in (#92): the issuer steps both runs
  (`agents.next_finished`, `Pending.step()`), each step making one pass of the wait's checks. auto_fixer and memory_keeper wait the same way:
  auto_fixer's fixer keeps the group `fixing` in the same fix round (cost row `quota` and a
  `waiting` mark on the group, events "waiting for quota" / "quota wait over"; the board's
  integration-branch row shows 額度用完), and every agent of memory_keeper (consolidator and
  consolidator_peer) puts `waiting` (with `path`) in memory/state.json and its `quota` row in the
  run's cost; a SIGTERM during the wait keeps that row once and drops `waiting`. The opener
  (ticket_creator) does not wait: its run ends as before. Defaults (the shared chain, D-116): every
  role opus medium, `worker_simple` and `verifier_simple` (tickets with `complexity: simple`) sonnet
  medium, creator opus xhigh. To try `agy` for workers, put it first in the worker chain, e.g.
  `"worker": [["agy", "...", "high"], ["claude", "-p", "--model", "opus", "--effort", "medium", ...]]`.
  A chain entry may also be a tier `{"rotate": [command, ...]}` (#180), e.g. `"worker": [{"rotate":
  [["acct1.sh"], ["acct2.sh"]]}, ["claude", ...]]`: its members take turns per chain start. A counter
  keyed by the tier's members (their cooldown keys in configured order, #225), not by chain role
  and entry, in `<machine folder>/rotation.json` (under a flock on `rotation.json.lock`, shared by
  every devloop process of every project on the machine), so that a tier with the same members
  continues one turn across roles and projects (worker_simple running worker's chain shares
  worker's counter), makes each chain start (and each start of the chain again after a wait)
  begin the tier at the member after the one the previous start began it with, then try the rest
  of the tier in configured order, wrapping around. A member out of quota or parked (needing a
  login, out of credit, or cooling in the cooldown file, where it is skipped without being started), or
  not installed, passes the same prompt to the next member; a tier that is fully out moves to the next entry, and the entries keep the
  chain's order (only members of one tier take turns). The cost row and live record name the
  member that ran. Members must differ in program name or `--model`: two members with one cooldown
  key (program basename plus `--model`) are refused, since one quota record would skip both. A
  restart from a later index (`first` > 0, e.g. the issuer's next command after a block) tries the
  configured order and does not turn the counter.
- Quota cooldown (machine-wide): a run out of quota whose CLI message has a readable reset writes
  its command into `~/.keepdag/cooldown.json` (~ is the user's home from the user database, never `$HOME`) (or `$KEEPDAG_COOLDOWN_FILE`; devloop passes the
  resolved path to every agent and test run; a flock on the `.lock` file beside it guards each
  rewrite) until that reset. The key is the program and its `--model` (e.g. `claude opus`; effort
  and other arguments are left out), so every role and every project on the machine shares it.
  Every chain start skips a cooling command; the row of the command that runs lists it in
  `fell_back_from` with outcome `cooling` and its `until`. When every command left is cooling, the
  issuer, auto_fixer and memory_keeper wait for the earliest `until` (the `waiting` mark and
  events as above, but no cost row: nothing ran) and then start the chain again; the opener ends at
  once with its out-of-quota page, the record's text and `until` standing for the message and the
  reset. When a command of the opener's chain ran and the run ended out of quota, the page
  names the earliest reset among the opener's commands: the smaller of the reset the last
  command's message names and the `until` of the quota records of the chain's other commands; the
  reset time could not be read only when none of them has one.
- Expired login (machine-wide, D-102): a run that ends with no hand-in, not timed out and a
  non-zero exit code, whose CLI error text (claude's result text, codex's error events; any other
  CLI's log tail) holds one of `agents.LOGIN_SIGNS` ("not logged in", "please run /login",
  "invalid api key", "oauth access token is invalid", "refresh token has expired", "no codex
  credentials", …), is a login failure, checked before quota: never counted as out of quota. Its
  program is written into the cooldown file as `{"state": "needs_login", "since", "text",
  "project", "role"}` under the program's name alone (no `--model`, no `until`): every `--model`
  of it is skipped by every chain start of every role and project on the machine (cost row and
  `fell_back_from` outcome `needs login`), until `actl tickets login-ok <program>` removes it. The
  failure that parks the program sends one env page `login-<program>` (through devloop.notify);
  later failures and skips send none. A chain whose every command is parked waits like a cooling
  one (re-reading the file every `poll_seconds`; with only login records, until
  `quota_retry_seconds` at most, then it looks again) and starts again as soon as one command is
  free; the opener does not wait: it ends with a decision page `request` telling you to log in and
  run `actl tickets login-ok <program>`.
- Login re-probe and pages that close by themselves (issue #79, T-h): a login failure can be transient
  (a CLI that says "Authentication required" once and works a minute later). The run first waits
  `devloop.login_reprobe_seconds` (default 60; no machine slot held, not counted against its
  timeout), then re-probes once per run. With `devloop.availability` set it runs the probe once,
  uncached (`availability.reprobe_login`): a row naming the account (account id, command key or
  member) with `"usable": true, "state": "ok"` means the failure was transient (`fell_back_from`
  outcome `login failed, re-probed ok`). A row without `"state": "ok"` (a quota score such as
  `"usable": true, "score": 0.08`), no row, no probe, or a failed probe proves nothing about the login:
  then one real minimal agent call decides (`availability.login_probe`): the command that failed,
  with the prompt `reply with just: ok` on stdin, in the same environment and working folder (its
  own account, so the same HOME and keychain; DEVLOOP_RESULT is removed so it cannot leave a
  hand-in). It exits 0 without a login phrase: transient, nothing is parked or paged, the command
  runs again (same outcome). It says login again: the program is parked and the page names the
  call's command line and the tail of its output. At most one call per account per five minutes
  machine-wide (`<machine folder>/login-probes.json`, a lock held while it runs: concurrent runs
  share the one verdict; a failed verdict is shared only while the account's needs_login record
  stands, so `login-ok` and the next failure probe again). If the command run again also says its
  login failed, it is parked and paged, the page saying so. `devloop.login_reprobe_seconds: null`
  parks at once, as before. `actl doctor` prints one row naming the method (a `"state": "ok"` row or
  the minimal call) of each chain command, or that it is off.
  A run that writes a hand-in closes its command's open `login-<id>`, `credit-<id>` and
  `human-<id>` pages, and those of its program's basename (`login-claude`, `credit-claude` from
  before account ids), unless a cooldown record still parks that name; so does the probe when it
  drops a needs_login or no_credit record (core/envpages.py). Such a page is acked by `devloop
  (account works again)` and its `closed_note` (printed by `actl tickets inbox --all`) says when and
  why. Before any write the run looks at the local inbox once (a listdir), so a run with no such
  page open writes nothing to the pool. `actl tickets login-ok <name>` on a name that waits for
  nothing closes its stale `login-`, `credit-` and `human-` pages and says so (rc 0); with no such
  page it answers "not waiting" as before (rc 2). Any other page: `actl tickets ack <page>`.
- No credit (machine-wide, #32, #33): a run that fails the same way (no hand-in, not timed out,
  non-zero exit) with one of `agents.CREDIT_SIGNS` ("credit balance is too low", "credit balance
  too low") in its CLI error text is a no-credit failure, checked after login and before quota.
  `no_credit` is its own state, apart from `needs_login`:
  - A wrapper that tries several members prints each member's line behind the member's name,
    `<member>: text` (also `<member> | text` or `[<member>] text`; `<member>` is two or more words joined by `:`
    such as `claude-api:opus` or `agy:acct1:pro`, `agents.member_of`). Each member whose line says no credit gets the
    record `{"state": "no_credit", "until": null, "member", "command", "text", ...}` under its
    name: it parks nothing (the wrapper picks its members) and its first failure sends one env
    page `credit-<member>` naming the member and the wrapper.
  - When the rest of the text says quota (another member's quota line), the run counts as out of
    quota, not as no credit: its reset is the earliest among the members (`agents.reset_of`: each
    member's lines read on their own, the lines of no member together), so the wrapper waits for
    the first member that comes free.
  - Otherwise the command itself is parked: the record `{"state": "no_credit", "until", "member",
    "command", "text", "project", "role"}` under its whole command as configured without its
    `--effort` pair (`cooldown.credit_key`; an adapter command: its account id), so other argument
    lists of the same wrapper, other wrappers and other accounts still run. Every chain start of
    every role and project skips that command (cost row and `fell_back_from` outcome `no credit`
    with its `until`) until `until`, `devloop.no_credit_recheck_hours` (default 6) after the
    failure; then it is tried again, and a failure that says no credit again only moves `until` on.
    Its first failure sends one env page `credit-<member>`, or `credit-<name>` (an account id or
    the program's basename) when no member said it; no second page of that name is written while
    one is unread (also for `login-<program>`, #49), so a record that is dropped and made again
    (an older devloop rewriting the file) does not page per attempt.
  - Nothing else is parked and no ticket is handed off because of it: chains go on to the next
    member or entry, and a chain whose every command is no_credit or cooling waits for the earliest
    `until` (the opener ends with a decision page `request` naming the command). A run of the
    command that writes a hand-in removes its record; `actl tickets login-ok <member | command |
    basename | account id>` removes it at once after you add credit.
  - A `needs_human` record written by an older devloop no longer parks anything and is dropped at
    the next write of the cooldown file.
- Refused / invalid model: a run that ends with no hand-in, not timed out and a non-zero exit
  code, whose CLI error text (never the agent's own output) holds one of `agents.MODEL_SIGNS`
  ("issue with the selected model" for claude, "invalid model selection" / "is not recognized as a
  known model" for agy and its adapter; codex's wording was not measured), falls through to the next
  command of the chain with `fell_back_from` outcome `model not available` and a fresh clock, after
  login, credit and quota. Nothing is written to the cooldown file; the first such failure sends one
  env page `model-<cooldown key>` (closed by a hand-in of that command; after renaming the model,
  ack it). When no command is left, the run waits for the chain's parked commands (quota, login,
  credit) as a parked chain does; with none parked it ends with a `Hand` (`bad_model=True`) whose `why` names every refused model (a ticket
  round stops as `stuck (env)` with a page, without burning `max_rounds`).
- Availability probe (#53, D-119, `devloop.availability`, core/availability.py): a stored quota
  `until` can be stale (a weekly window refilled early, a wrapper parked for a member that is not
  the first to come back). With `devloop.availability` set to a shell command, devloop runs it
  (`sh -c`, cwd = the project root, devloop's environment with `KEEPDAG_ROOT`, at most 30 s) before every
  chain start (`agents.start`, each fall-through and restart), on every poll of a parked wait and
  before the controller decides a `parked` ticket is still held. It prints one JSON object on stdout:

  ```json
  {"rows": [
    {"account": "claude/a1", "usable": true,  "resets_at": null},
    {"member": "agy:acct1:pro", "usable": true},
    {"command": "rotate.sh large", "usable": false, "resets_at": "2026-12-04T08:36:00Z",
     "measured_at": "2026-12-04T07:10:12+08:00"}
  ]}
  ```

  Each row names exactly one of `account` (an adapter account id), `member` (a wrapper member as its
  `<member>: ...` lines name it) or `command` (a cooldown record key, as `actl tickets` lists it),
  and `usable` (true or false); `score` orders an entry's members (below); a `usable` false
  `command` row's `resets_at` bounds its skip (below); `measured_at` (ISO 8601 with a UTC offset,
  `+HH:MM` or `Z`, to the second) is the time the project's service started asking that account's
  source, and without it a row clears no quota record (#90); any other field is informational.
  Rows that do not fit are skipped. devloop knows no service: the
  command turns whatever the project reads (a local quota endpoint, a CLI's status) into these rows.
  - A quota record is dropped only by a `command` row with `usable` true whose value is the
    record's key exactly and whose `measured_at` is later than the record's `since` (the probe
    measured that model after the hit; #90, owner ruling on D-119). One stderr line each
    (`availability: command <key> is usable: dropped the quota record of <key> (until ...)`, in the
    run's log), and the command is tried again. `account` and `member` rows, a row for another model
    of the same account, and a row whose `measured_at` is missing, `null`, without an offset or not
    later than `since` clear no quota record: it stands until its `until`. A wrapper's quota record
    still lists the members its lines named in `members`, for reading only.
  - Conservative rule for `no_credit` and `needs_login` records: they need a human (seeing quota
    proves neither credit nor a login), so a `usable` true row drops one only when it also says
    `"state": "ok"`: `account` → that account's records (`<id>` and `<id> <model>`); `member` →
    records under the member's name, records whose `member` is it and records whose `members` name
    it; `command` → the record under that key. Such a record written after the probe ran is newer
    evidence and stays.
  - A `command` row with `usable` false whose value is a chain member's cooldown key exactly skips
    that member for that chain start (fell_back_from outcome `not usable (probe)`); nothing is
    stored, so the next probe decides again. `account` and `member` rows with `usable` false skip
    nothing. When every member is blocked by a row or a record the run waits as for cooling
    commands, until the row's `resets_at` (when it is later than now), else
    `devloop.quota_retry_seconds`, and a long wait hands off the same way; the controller holds a
    handed-off ticket while a row still blocks its chain.
  - Order within an entry (#60): a row may carry `"score"`, a number (higher = more headroom; a
    bool, string or anything else is ignored, never a failure), e.g. `{"account": "agy/a",
    "usable": true, "score": 0.8}`. The chain still decides which entry is tried first; within one
    entry of two or more members (a `rotate` tier, or one priority level of an `accounts` entry such
    as `["codex/plus", "agy/a", "agy/b"]`) the members some row scores are tried first, highest score
    first, then the unscored ones, both parts in the order the start would use without scores (after
    the rotation step, so ties and unscored members still take turns). Scored first because a score
    is evidence of headroom and no score is none. A member takes the highest score among the rows
    naming it (`account` its account id, `command` its cooldown key, `member` its cooldown or login
    key); `usable` plays no part in the order; the cooldown records and `usable` false `command`
    rows decide what is skipped. When the
    order changes, one stderr line: `availability: scores order the <role> chain's entry <n> as
    <key> (<score>), ... (was <key>, ...)`. Only a chain start that steps the tiers (first command
    0, and each restart after a wait) uses scores; one probe result (the cached one) orders the chain
    and drops the records of that start. No probe, a failed probe or no scores: today's order. One
    per-row field is enough: the provider's recommended order is the score order, so there is no
    top-level list to read.
  - Cache: the result is kept machine-wide in `<machine folder>/availability.json` under the project
    root and the command string for `devloop.availability_ttl_seconds` (default 300; 0 = every
    start); a lock held while the cache is read and the probe runs makes a burst of dispatches run it
    once.
  - A probe that fails, times out or prints something that is not `{"rows": [...]}` never blocks a
    dispatch: devloop prints one line (`availability: devloop.availability failed, going on with the
    stored cooldown records (<why>)`), caches the failure for the same TTL and goes on as without
    the setting. `actl doctor` runs the probe once (uncached) and shows its row count or the error.
  - Without the setting the stored records decide, as before; a multi-member wrapper's quota record
    waits for the earliest reset among its members' lines (`agents.reset_of`; member names may have
    more than two `:`-joined words, `agy:acct1:pro`).
- Handoff instead of a long wait: when every command of an issuer's agent chain is parked and the
  earliest quota reset is more than `devloop.handoff_wait_minutes` away (or there is no quota
  record: a login park never resets; `no_credit` records do not count), `finish()` raises `agents.LongWait` instead of
  waiting and the issuer hands the ticket off by itself: reason `every <role> command is parked:
  <parts>` (the parts as the controller's held line writes them), the mark `parked` = `{"role",
  "since", "until", "text"}` in the same write, and, when a part needs a login and this project has
  no unread `login-<key>` page for it (F-13), one env page `#N was handed off: ...` (acked
  `superseded` when N is dispatched again). A wait within the
  threshold, a plain quota sleep (no readable reset), the fixer and the memory keeper wait as before.
- Per account: an adapter command (`devloop/adapters/<cli> --account <cli>/<name> ...`) is keyed,
  named and paged by its account id, not by the adapter's path or the CLI's name: its quota record
  is `<cli>/<name>` plus its `--model` (`claude/a1 opus`), its needs_login and no_credit records
  are `<cli>/<name>` alone, and its cost row's and live record's `command`, its `fell_back_from`
  entries, `Hand.cooling` and its pages (`login-claude/a1`, `credit-claude/a1`) use the account id,
  so one account's quota, login or credit never parks another account of the same CLI. Clear one
  account with `actl tickets login-ok claude/a1`. A page file has `_` for each `/` of its ref (the
  page's `ref` keeps the `/`).
- A ticket may carry `effort` (low … max); it replaces the worker command's `--effort`.
- The verifier names every acceptance case `T<id>Acceptance`: the mark must appear in each case's id as the test interface reports it in
  result.json (Python unittest: a class of that name; other runners: the test or file name); the
  worker writes unit tests for its own code and never uses that name. Before the cases are used,
  the issuer runs them on the verifier's branch (old code + cases): every one must have status exactly
  `fail` (a `pass`, `error`, `skip` or `xfail` row sends them back to the verifier). After the change
  they count only when the run is green and every row carrying the mark has status exactly `pass`
  (none ran, or a skip / xfail, ends the round). From round 2 on (cases recorded when the round
  started, no revision since), the classes and functions whose name holds the mark in the `.py`
  files must be defined on the ticket branch exactly as on the cases branch (`case_definitions`,
  compared by `ast.dump`), except the cases the worker declared (D-110): a worker sure that a case
  is itself wrong may fix it and lists it in its `done` hand-in's `cases_changed` (case, the
  acceptance item it now matches, why; other existing tests it fixed go in `tests_changed`). The
  accepted entries are kept, with their round, in the ticket's `cases.changed` (gone when the cases
  are written again) plus one `worker changed N acceptance case(s)` event; a change it did not
  declare gets the round back. The worker never changes the ticket: a wrong ticket is a `revise`.
- The verifier also searches for existing tests that assert behaviour the ticket changes. It either
  keeps each one with a reason, or updates it on the cases branch and declares its path, old value
  and the acceptance item that redefines it in `test_updates`; tests already named by the opener's
  `updates_tests` are listed in the verifier's prompt as off-limits (using `entry_covers` semantics
  for files and `/` folders) and stay with the worker. The verifier also never edits another
  ticket's `T<n>Acceptance` cases or puts its cases into another ticket's own case file (adding a
  new class to a shared module is fine). Before the red check and before any merge, `cases_problem`
  refuses a cases branch that changes an `updates_tests` path or another ticket's `T<n>Acceptance`
  definition (`case_definitions`) with one `verifier changes refused` event, one feedback line to
  the verifier only, and a free `red_check` round (keeping the worker's work); a failed merge of
  `t/<N>-cases` into `t/<N>` is a free `merge` round (#101). The issuer maps updated paths through `tests.select` (a
  path it does not map is run by the hand-in's own `run` ids of that file; with none, a `tests.select` that is not set
  or fails stops the ticket with an `env` page naming it, not a round for the verifier, #107), adds
  those ids to the red check and the ticket's case gate, and records the declarations under
  `cases.test_updates`. Each selected updated test must fail on old code and pass on the ticket
  branch. Because the update came from the cases branch it is not an undeclared worker test edit;
  later fixer audits treat `cases.test_updates` like the opener's `updates_tests`.
- A ticket may carry `updates_tests` (#58), written by the opener only: `[{"path": test file or
  path::id, "acceptance": the item of this ticket that redefines the behaviour, "old": the old
  value}]` (path and acceptance non-empty; a hand-in of another shape is refused, a revision of
  another shape leaves the old list). The opener fills it when a ticket redefines an order, a
  format, a name or a count, after grepping the tests for the old value. The worker sees it in
  its ticket and updates those tests with its change without listing them in `tests_changed`; a
  fixer of the group may update them too (#58, the fix round check above). `actl tickets show N`
  prints it with the rest of the ticket. An entry whose path ends in `/` names a folder and covers
  every file under it at any depth, not a sibling sharing the prefix (#91): files one command
  regenerates (golden snapshots) are one such entry, which may carry `"command"`, the command that
  regenerates them (non-empty text when present, shape-checked; devloop never runs it: the worker sees
  it in its ticket and runs it instead of editing the files by hand). `core.cases.entry_covers` is the
  one rule for what an entry covers, in the opener's old-value check and in the fixer's grant.
- Old values: when a new ticket's acceptance changes a quoted literal (`x`, "x", “x”, 「x」,
  『x』) from an old value (the words around it say so: "instead of", "rather than", "replaces",
  "no longer", "removes", "(was …)", "`a` to `b`", "`a` -> `b`", "`a` is replaced/removed",
  取代, 不再, 原本, 原來, 舊, 拿掉, 刪除, 移除, 「a」改成/換成/變成「b」; a value under three characters
  or without a letter or digit is skipped), and for every `updates_tests` "old",
  `ticket_creator.check_new` runs `git grep -lF` for the value in the project's tracked tree and
  keeps the test files (`is_test_path` with the project's test roots). Each must be in the ticket's
  `updates_tests` or in `updates_tests_declined` (`[{"path": test file, "why": why it keeps
  passing}]`, both non-empty; it grants nothing), by name or under a folder entry there (a path
  ending in `/`, in either list); otherwise the hand-in is refused like any invalid
  one, one sentence per old value naming at most 20 files (the rest counted), and the opener's one
  retry gets them. A revision is not checked this way. No size check of the ticket exists at
  creation: the prompt size check at agent start (`devloop.prompt_max_bytes`) stays the only one.
- The worker runs the verifier's cases, its own unit tests and the base set (`devloop.base_tests`,
  default `tests.unittest.base`) before handing in; the full suite is the regression's.
- Before merging, the issuer runs, in one test slot, the verifier's cases and then the worker's unit
  tests (D-118): the test files (`is_test_path`) the ticket branch added or changed since it left
  the target, except a file carrying the case mark or one exactly as the cases branch has it, mapped
  to ids by `tests.select --mode branch` and run with `tests.run`. A red unit run sends the round
  back to the worker naming the failing ids; env / unmeasured are handled as for the cases.
  Before that, the failing ids are run once on the ticket's base (#64): the merge base with the
  target, i.e. the target's head when the round started, in the throwaway worktree `base-t<N>`
  (`runs/<N>/unit-base`, in the issuer's time left). A failing id that fails there the same way
  (the same status and exception, and for an `error` the same first message line with numbers
  masked; a test the base does not have fails there only to load, so it still counts) was red
  before the ticket - an earlier member left the target red - and is not held against it: one
  `unit tests red on the base too` event on the ticket, and one decision page for the group (ref
  `gN`, text `red on int/gN before #N (at <sha>): <ids>`, its ids in the page's `base_red`) that
  names only ids no earlier page of that group named, so every member that meets the same red
  tests pages once. When only such ids failed, the unit gate passes; otherwise the round goes back
  naming the other ids, with one line listing those not counted. A base run that gives no answer
  (no merge base, no time, setup failed, unmeasured, env) leaves one `unit tests not compared with
  the base` event and every red counts. The verifier's cases are not compared with the base: the
  red check requires every case to fail there, so the comparison would excuse every case.
  A file the worker and the verifier both changed selects one id that would run the cases again:
  it is split into the ids of that file that load and are no case, as the optional `tests.loadable`
  answers (built in for the unittest adapter: the TestCase classes with a test method; #57), or,
  for a file it gives no answer for, the top-level classes an AST guess finds. `loadable` imports
  the worker's modules, so it is asked in the test slot and within the unit gate's budget; an
  answer the interface could not give (other than not provided) or one that is no list of ids
  is no answer for its file, with one `loadable answer ignored` event (D-126 re-review item 5).
  Every run before merging (cases, unit tests, affected tests, their rerun on the base) is read
  the same way (`core/testrun.py` `classify`) and leaves the merge margin above: a failing row
  counts as red unless it only says the test did not run or finish because of the run's limit
  (marked `finished: false` by the adapter, or - in a run that reached its own limit - a timeout
  exception or a message saying so with no exception); a test that raised a TimeoutError itself,
  an id that loads no tests (`loads no tests`) and a row a run that finished in time only says
  did not run are red (D-126 re-review item 1). The advisory affected run and its base rerun also
  take such a message as not finished. A case or unit run whose failing rows all did not run or finish, or that its limit cut,
  sends the round back free (`unfinished`, counted apart in the `rounds` text): nothing was
  judged red, but the cases are unverified, so the ticket does not merge; a counted red names the
  unfinished rows apart, not as failing. The next round resumes (#77): the round_log entry of an
  unfinished round keeps, per gate (cases, unit), the ids that passed in it with the round and the
  ticket head they passed at (`core/testrun.py` `passed_ids`: every row covering the id passed,
  skipped or xfailed and none is marked `finished: false`; on a green run every id), and in the
  round right after it the gate runs only the other ids and carries those over as `pass` rows, so
  its verdict still covers the whole selection. A carried id runs again when a file changed between
  the commit it passed at and the head now covers it: the project's `select` maps a changed file
  to it, or its test file names a function, class or old string the change touched (the affected
  tests' token match over that diff, every file, no token dropped as generic); when a changed file
  is neither mapped nor names such a token (a binary, a style sheet), or select cannot answer, all
  of that commit's ids run again. One `tests carried over` event (gate, ids kept, `from` round and
  sha, ids run again and why) and the round's `carried` record (round_log entry, or the `merged`
  event) say what was carried from where. The token match cannot see every indirect use, so a
  carried pass is the gate's, not a guarantee: the group regression's full run is never resumed or
  carried over, and it runs everything before main moves. The test time of an unfinished round
  that a test limit cut does not count against `devloop.issuer_timeout_seconds` (#78), and the same
  limit cutting a gate in `devloop.max_unfinished_rounds` rounds in a row stops the ticket with one
  page (see that key). A case or unit run that gets no time at all (at most 1 s
  left after the merge margin) is Stuck timeout at once, not a free round that would only time
  out too (D-126 re-review item 4). The feedback of a case or unit run that did not finish starts
  `timeout:` and names its limit (seconds and what set it) and the rows that did not run or finish;
  the limit is the one the test interface enforced: `tests.timeout_seconds.run` when that is less
  than the issuer's time left (#65). A run that ended within a tenth of its limit (at most 180 s,
  `core/testrun.py` `cut_margin`) counts as cut by it, since runners stop on purpose before the
  limit to write their result; in such a run a failing row with no exception whose message says
  the test did not run or finish - starting `did not run`, `not started`, `timed out`, `stopped`,
  ... or saying anywhere `not started` or `stopped at the deadline` - is not finished (#65). A
  project runner that stops at its own deadline marks the rows of what it did not start or finish
  `finished: false` (Test interface below), which needs neither the message nor the margin. Could not measure (other than a timeout) costs a round as
  before; env is Stuck env as before. The affected ids are worked out only after the cases and
  unit tests passed; changed files, select answers and file texts are read once per check. Files
  select cannot map (`unmapped`, or select itself fails) are not run and leave one `unit tests not
  run before merging` event (paths, why). The worker keeps its unit tests in files apart from the verifier's.
- Before merging, after the unit tests and in the same slot, the issuer also runs the existing tests
  that reference what the ticket changed (#58): from the ticket branch's `git diff -U0` against the
  target over files that are not test paths it takes the functions, classes and methods defined on
  changed lines or named in the hunk headers (git's diff drivers per extension, and for `.js` /
  `.mjs` a funcname rule passed with `-c`; best effort beyond Python) - in `.js` / `.mjs` files also
  `const` / `let` / `var` bindings (`const drawPie = () => …`, `export const`) and method heads
  `name(…) {` that are not control keywords, in `.css` files the class and id names of selectors
  (`.pie-tab`, `#homeValve` as `pie-tab`, `homeValve`) and custom properties declared or used in
  `var()` (`--fs-2`), at least 4 characters (#94) -, the string literals of removed lines (at least 4 characters, not only punctuation,
  not also on an added line of that file) and the basenames of the changed files (at least 4
  characters, e.g. `me-pool.js`: a test asserting a file's structure names the file, L6b); `git grep -F` finds the test files (`is_test_path`) that
  name one (a name as a whole word), without the files the branch changed. A token that more than
  20 of those test files name (`core/affected.py` `GENERIC_FILES`) is too generic to point at a
  test and is dropped (one `affected tokens too generic` event: count, tokens, #59). Of the files
  left, those holding another ticket's recorded acceptance cases first (outside the cap, L6b), then
  most matches first at most `devloop.affected_tests` others, and of all these only as many as keep
  the selected ids at 200 or fewer, are mapped and run as the unit tests are (one `affected tests`
  event); a file that holds another ticket's acceptance cases (`T<n>Acceptance`) also runs that
  ticket's recorded case ids (`cases.run`), since `select` may map a case file only to the tests
  guarding it (T-c); a recorded id of another file (the cases were moved since) gives way to the ids
  `loadable` finds for them in this file, else the file is left to `select` (#114). All this is within
  `devloop.affected_tests_seconds`. The run is advisory (#59): only an id that ran
  and failed can count. Ids whose failing row only says the test did not run or did not finish
  (as `classify` above: `finished: false`, or with no exception a message starting `did not run`,
  `did not finish`, `timed out`, `timeout`, `killed`, `stalled`, `stopped`, ...), and every id of a
  run that timed out, could not measure
  or found the environment unusable, are not counted: one `affected tests not counted` event
  (count, ids, why) leaves them to the group regression, and the ticket goes on to merge when
  nothing else is red - no worker round, no Stuck env. An id that failed is run once on the base
  (the merge base with the target, in a throwaway worktree `base-t<N>`, in what is left of the same
  time limit); one that fails there too does not count (`affected tests red on the base too`), and
  one that did not run or finish there gets no answer (`affected tests not counted`); a skip on the
  base is no red there.
  When no time is left for that, or the base run gives no answer (no merge base, the base
  worktree cannot be made, timed out, unmeasured, env), none counts (`affected tests not counted`). A counted red sends the
  round back to the worker as a red unit run does, naming the ids and their last error lines: if
  the ticket deliberately changes that behaviour the worker updates the test and declares it in
  `tests_changed`, otherwise it fixes the code. Like the unit run, it runs in every phase.
- After the affected run returns no feedback, the issuer feeds every changed non-test path to the
  project's `select --mode branch` and runs its answer as the selected run (#95). `unmapped` lines
  are normal for source and data files and are ignored. This answer is not narrowed by generic
  tokens, `devloop.affected_tests` or `core.affected.MAX_IDS`; ids already covered by the cases,
  unit run or affected run in this round are dropped. If `select` cannot answer, one `selected tests
  not run before merging` event records up to 10 paths and why. Otherwise one `selected tests`
  event records up to 20 ids and 10 paths when any ids remain. The selected run has its own
  `devloop.affected_tests_seconds` cap, separate from the affected run, and is advisory in exactly
  the same way: cut, unmeasured, environment and no-time results leave one `selected tests not
  counted` event; reds are checked on the base under `selected-base`; reds there too leave one
  `selected tests red on the base too` event; only a counted red sends the round back.
- When another ticket moved the target while these ran, the ticket takes the new target in and runs the
  cases and the unit tests again. The affected and selected runs are not repeated in that round: one
  `affected and selected tests not run again` event leaves them to the group regression (D-164).
- A ticket moves the group's branch only while it holds that branch's merge turn
  (`<worktrees>/locks/merge-<branch>.lock`, #115). It takes the turn right before the merge, and keeps it
  while it tests again a second time, so quicker tickets cannot make one with long tests start over each
  time it is done. The others wait (one `waits for its merge turn` event, not counted against the issuer's
  time) for at most the longer of `devloop.slot_wait_seconds` and `devloop.issuer_timeout_seconds`, then stop as
  `stuck` (env): the holder hangs. A work-changing revision that comes in this wait ends the round without a merge.
- devloop calls only `tests.preflight`, the optional `tests.quick`, `tests.run`, `tests.full` and,
  for the worker's unit tests before merging, `tests.select` and the optional `tests.loadable` (it does not use `regression`). `full` is the regression and must run every layer the
  project has (unit tests, a separate verification layer, every browser engine). `tests.quick`, when
  declared, is a fast subset the regression runs between preflight and full: a red (or env /
  unmeasured) quick ends the regression with a summary starting `quick: ` and full does not run;
  undeclared it is a built-in no-op. `run <id>...` must accept every id that `full` or `quick`
  reports in result.json, because the issuer re-runs the verifier's cases by id (red check, case
  runs) and the regression reruns a red stage's failing ids. When the red check finds acceptance cases that already pass before the change, the
  verifier's feedback quotes for each of the first three the row's `message` and `file`/`line` from
  result.json when the test interface fills them for a passing row, the lines of the red check's run log
  that contain the case id, and the case's Python definition on the verifier's branch; a test interface
  that knows what a passing subtest checked can say it in that row's `message`, with no new field.
- Flaky cases (#109): when quick or full ends red with 1 to 5 failing rows, the regression runs exactly
  those ids once more (one `run <ids>`, same worktree and slot, within the time left; logs in
  `runs/regression/<branch>/<stage>-rerun`). An id is flaky when that rerun answered (rc 0 or 1) and
  every row of it or nested under it passed. All flaky: the stage is green (a flaky quick goes on to
  full); some still red: red with only those in failures and summary, so the fixer sees only them.
  6 or more failing rows, or a rerun that cannot answer (rc 86 / 2): no rerun effect. Every report
  has `flaky` ([{"id", "message"}], [] when none); the controller writes a `flaky:` group event for
  a non-empty one, and the landed page, the release-failed page and both "still red after N fix
  rounds" pages end with `flaky (passed when run again): <id> (<message>); ...`. With such a page
  (once per landing or stuck ending) the controller has the opener open one fix ticket (origin
  `{"kind": "flaky", "group", "ids"}`) for the flaky ids no open fix ticket carries (open: any state
  but landed or cancelled), writes one `flaky fix` group event, and the flaky line names the ticket:
  `... - fix ticket: #12, #9 (already open)` (or `none opened (<problem>)`). The opener takes minutes and
  runs beside the controller, which goes on landing, merging and dispatching: until it ends the page says
  `being opened now`, then the page and the event name what came of it. The rerun is the
  gate's one second look, not a fix: agents still must not hide a flaky test with sleeps or
  retries in the test. With `devloop.max_load_per_cpu` set (#89; see Host pressure), a red stage
  that ended under pressure first waits for calm (within the time left) and then reruns every
  failing id, however many; its flaky entries carry `pressure` (the sentence measured), so does the
  `flaky:` event, and the flaky line adds ` - measured under pressure: <sentence>`. Still not calm
  at the deadline: the regression is `env`, not red (no fixer). The verifier writes its cases into existing test modules of the layer that covers the
  change, never one new file per ticket.
- `code_map` (default true; D-115): right before every agent start (worker, verifier, reviewer, fixer,
  opener and revising opener) devloop builds a code map from the agent's own tree (its worktree, the
  fixer's tree, the project checkout for the opener) into `<run_dir>/code-map.md`, and the prompt names
  that path; agents use it to pick which files to open, then Grep/Read those files. A build that fails leaves the line "unavailable (...)"
  in the prompt and the agent still starts. The map is never committed (the retired `index_path`
  wrote `CODE-MAP.md` onto the landing commit; an old `CODE-MAP.md` in a project is left alone and is
  stale). One line per file: a Python file shows its module docstring's first line (cut at 100
  characters) and its top-level class names (no functions or parameters), another source file its
  first comment line; each `tests.unittest.roots` folder is one summary line, and test
  files elsewhere (`test_*.py`, `*_test.*`, `*.test.*`) and harnesses (`*harness*`) are listed by
  path only, except the files `tests.helpers` names (#72): those are listed in a capped section at the
  end with their public functions, classes and methods, signatures and first docstring lines. The
  verifier's and the worker's prompts also get the project's `tests.guide` text as "How tests are
  written in this project" (see docs/CONFIG.md, Test tooling for agents). A project guide should
  give its e2e timing rules: no fixed sleeps; wait for the final state, not a loading placeholder;
  poll with a deadline through one shared helper. `false` = no map (and no helper section; the guide
  is still given).
- `revise_effort` (default `"medium"`): the effort the revising opener (`actl new --revise`, and the
  issuer's revise of a worker's or verifier's `revise` hand-in) runs the creator chain with; its
  commands that take an effort get this one instead of their own (the opener of new requests keeps
  the creator chain's, xhigh by default). `null` = the chain's own effort.
- `required_fields`: extra ticket fields the opener must fill (KeepDAG requires `vision` and
  `removes`).
- `max_tickets_per_request` (default 10, #73): the opener's rule is one ticket = one thing the user
  can see, and changes of one request that touch the same screen and can be verified together go in
  one ticket. A hand-in that opens more tickets than this cap must carry `"split_reason"` (why they
  cannot be merged); without it the hand-in is refused like any invalid one (one retry with the
  reason in its prompt), and the created page shows the reason (`split_reason` on the page too).
  `null` = no cap. Every ticket the opener writes records `request_id` (one per `actl new --request`,
  also on that request's opener pages), so its cost can be summed per request.
- Cost rows: role, model, effort, round, seconds, tokens (input, output, cache read and write),
  dollars, session id, outcome; a claude row also records `models_used` (the sorted keys of its
  result's `modelUsage`, omitted when unknown; `agents.model_version` resolves the run's own model
  from it, shown as `opus (claude-opus-5-6)` on the board); a claude row's token counts are the sums of its result's
  `modelUsage` (every model the run used, its subagents included) when every entry has the four
  counts, else its `usage`; `subagent_input_tokens`, `subagent_output_tokens`,
  `subagent_cache_read_tokens` and `subagent_cache_write_tokens` are the part its subagents spent,
  read from the session's transcript files under `~/.claude/projects/<cwd>/<session>/subagents/`
  (0 when the session's transcript has none), null for every other CLI and when the session's
  transcript is not there; they are part of the row's tokens, never added to them (a stopped run's
  totals include them too); a stopped run's tokens are read from the CLI transcript; when an
  issuer is interrupted (SIGTERM/SIGINT) every run of the interrupted round is recorded too, the
  ones it stopped with outcome `interrupted`; a run whose last command hit the usage limit gets
  its row with outcome `quota` when the wait starts (the commands before it in its chain are in
  `fell_back_from` with outcome `out of quota`); a landed ticket gets `cost_total`. Unknown stays unknown.
  The opener's runs (role `creator`) are recorded too: an opening run's row is split over the tickets
  it opened (`split_over` lists their ids; token counts `// N`, the lowest id gets the remainder; usd and
  seconds `/ N`), a revising run's row goes on the revised ticket whatever its outcome, and a request
  whose runs opened no ticket keeps its rows unsplit on the decision page it wrote. The Token tab counts
  the shares of one split run as one run.
- Run metrics on every cost row (#73, #71 item 4): `turns`, `peak_context_tokens` and
  `top_tool_results` (the three largest tool results, `[{"tool", "bytes"}]`, largest first). A claude
  run's turns are its result line's `num_turns` (a stopped run without one: the transcript's assistant
  messages); its peak context is the largest input + cache read + cache write of one call and its tool
  results are read from the session's own transcript (subagent rows left out). A codex run has only
  `top_tool_results` (its `command_execution` outputs); turns and peak context are not in its log.
  `failures` are the run's most frequent failed commands (`[{"what", "times"}]`, at most five, core/failures.py: the
  error line without names, paths and numbers), from the same tool results; a red test is not one. Anything not
  recorded is null. `actl tickets usage [--days N] [--top N] [--json]` sums the cost rows
  per request (`request_id`, else the request text for tickets opened before #73), per landed ticket
  (its own rows: opener share, worker, verifier, reviewer, revisions; a group's merger, fixer and
  regression runs stay outside the requests) and per role, with turns and peak context per run and the
  largest tool results; `api/usage` carries the same numbers under `breakdown`, and the Token tab shows
  依需求 and 每次執行的輪數與 context.
- `unlimited_tokens: true`: memory consolidation becomes a two-model discussion (draft, review by
  `consolidator_peer`, one more draft if asked), kept in the pool under `memory/discussions/` (not in the memory folder; a draft the review left unchanged is shown once there). The merger's role memory file is read by the merger (`memory.READERS`/`PROMPTS`).

### When a new model comes out

Claude aliases (`opus`, `sonnet`) are resolved by the installed CLI, so run `claude update`, check
with `claude -p --model opus --output-format json "hi"` and read `modelUsage`; new agent runs use it
with no controller restart. Do not configure a full version name, because model memory
(`memory/model/opus.md`) and `devloop.model_tiers` go by the alias; to pin a version, set
`ANTHROPIC_DEFAULT_OPUS_MODEL` in the environment the controller starts with (agent runs inherit
it). `agy` and `codex` have no alias: change the name in `devloop.agents` or the account's registry
file.

## Porting from project wrappers

A project that does any of this in its own agent wrappers today (e.g. board/agents/rotate.sh,
agy.sh or claude-api/claude) drops that part and uses devloop's. Each bullet says what devloop
does, which board/config.json devloop.* key holds the project's values, if any, and what to
change in the wrapper.

- Quota and reset texts: devloop reads them itself (no devloop.* key). In the wrapper, let the CLI's
  own error through (print it, exit non-zero, write no hand-in) instead of judging quota in the
  wrapper; devloop reads the texts the agents bullet lists ("RESOURCE_EXHAUSTED", "Resets in
  2h14m", ...); a wrapper that rewrites its output as codex-style JSON events puts the CLI's error
  into an `error` event (agents.cli_error reads the error events of such a log first; only when
  none says login, credit or quota does it read the log's non-JSON lines, so a plain quota line
  next to codex cost events still counts, #46).
- Test adapters (junit): a project that turns its runner's junit XML into result.json in its own
  script (e.g. a scripts/keepdag-tests.py with a junit reporter) drops that script, sets
  `tests.adapter` to "junit" and `tests.junit` (`files`, `command`, and `report` if its runner
  writes to a fixed path), and removes its `tests.run` / `tests.full`. Its ids change to the
  adapter's form (`<file>.<suite>...<name>`), so stored ids such as `devloop.base_tests` are
  rewritten.
- Accounts with no credit: a wrapper that tries several members (e.g. board/agents/rotate.sh)
  prints each member's own last line behind the member's name (`claude-api:opus: Credit balance is
  too low`, `codex:c1: ... try again at 3:21 PM`) and exits non-zero with no hand-in; devloop then
  pages the member that has no credit, parks only that member's record (never the wrapper's path,
  its other argument lists or other projects) and waits for the earliest reset the other members
  name. Drop any credit or reset judging from the wrapper. A plain CLI or wrapper with one account
  is parked by its whole command for `devloop.no_credit_recheck_hours` (default 6) and re-checked
  then; after adding credit run `actl tickets login-ok <member or command>` to try it at once.
  Records `needs_human` from an older devloop (the wrapper's path parked until login-ok) stop
  parking with this version; nothing needs to be cleared by hand.
- Availability (#53): a project that can read its accounts' live quota (a local quota service,
  a CLI's status command) sets `devloop.availability` to a script that prints the rows of
  "Availability probe" (account ids, wrapper members or cooldown keys with `usable`). When that
  source needs a secret (an API key), the script reads it from wherever the project keeps it and
  devloop never sees it: devloop only runs the command and reads its stdout. Whether the controller
  may run a script that uses that secret is the project user's call (D-119).
- Copied agent wrappers (new projects): a new project copies no agent wrapper scripts (rotate.sh,
  agy.sh, claude-api/claude) and no config paths from another project. Add its accounts with
  `actl accounts add`, then `actl init` writes devloop.agents from them (or, for an existing
  board/config.json, `actl init --print-agents` prints a block to paste); every account runs through
  `devloop/adapters/<cli>` of this clone.
- Time limits: a wrapper that runs the CLI under its own time limit (for example `timeout 7200 claude ...`) drops it and sets devloop.agent_timeout_seconds (and devloop.issuer_timeout_seconds) instead; the timeout texts then name the limit that fired (see Time limits).
- Rehearsing agent environments: a project that checks by hand that its tests pass under each
  account's HOME, or that a wrapper swapping HOME breaks locks and browser caches under ~, runs
  `actl doctor --rehearse` (see '## Rehearsal'). Wrappers that are not adapter commands (a project's
  own agy.sh) are rehearsed only in the plain environment, never started (one that calls the real CLI
  by its absolute path would start a paid run with an empty prompt): port them to accounts entries
  (see '- agy (agy.sh):') so the rehearsal runs their tests under the account's environment.
- Changing a chain: edit board/config.json devloop.agents; every waiting run (issuer, fixer,
  memory keeper) picks the new chain up at its next restart or poll, with no controller restart
  and no stopping issuers by hand.
- Knowing which KeepDAG runs: a project that compares its KeepDAG copy with origin by hand,
  or keeps a copy that is not a git checkout, uses a clone and these lines (`actl doctor`'s first line
  and the controller's stderr lines) instead. A project that restarts its controllers by hand or from a
  script after pulling KeepDAG drops that, since a controller restarts itself once its jobs have ended.
- Stopping test servers: a project whose test adapter starts servers (emulators, a dev server) in
  a session of their own, or cleans up leftover servers after a timeout in its own scripts, keeps
  them in the test command's process group and stops them on SIGTERM instead; the time it gets is
  `tests.timeout_grace_seconds`. A project whose test wrapper dumps the stacks of a stuck run itself
  (a `faulthandler` timer or signal of its own) drops that: the built-in unittest adapter does it.
  A project that stops hung test files or shards in its own scripts drops that and puts its limit
  in `tests.shard_stall_seconds`.
- Restarting a ticket from its target's head: `actl tickets handoff N --fresh [--reason R]`
  replaces the manual steps (stopping the issuer, moving branches,
  deleting t/<N> and t/<N>-cases after backing them up): the old branches are kept under
  refs/devloop/dropped/ and the next run starts from the target's current head.
- Handing a ticket over: `actl tickets handoff N [--reason R]` replaces stopping an issuer by hand
  to move a ticket to another agent: change the chain in board/config.json, then hand the ticket
  off; its work is kept as a WIP commit and the next run starts on the new chain with the note.
- Release outcomes: a project whose release script guards against a second deploy itself (a marker of
  the deployed sha, or exiting 0 after deploying so devloop does not run it once more) prints
  `devloop-stage: deployed` right after deploying and lets a failed post-deploy check exit non-zero;
  devloop then opens no fix ticket and does not run it again. There is no `devloop.*` key for it.
- Release checkout: a release script that edits tracked files in its checkout to carry a version
  writes the value to `$DEVLOOP_RELEASE_DIR` or passes it to the build instead, and a script that
  runs `git status` itself to warn about a dirty tree drops that check: devloop runs
  `git status --porcelain --untracked-files=no` in the checkout after the release and names the
  modified tracked files on the release page. There is no `devloop.*` key for it.
- Release dependencies: a project whose release script installs packages itself (or reads them from
  the main checkout through `$KEEPDAG_ROOT`) moves the install into `devloop.worktree_setup`, keyed on the
  checkout's own lockfile; devloop runs it in the release checkout before the release, keeps its output
  at the top of the release log and fails the release without running the command when it fails (#56).
- Vacuous negative checks: a project that keeps such a rule in its own verifier memory or prompt rules
  (for example an entry in its memory/role/verifier.md that a negative check must be anchored on a
  positive one, or that every engine variant needs an assertion that fails before the change) can drop
  it, because devloop/prompts/verifier.md now gives it to every verifier, with no devloop.* key.
- Long waits: `devloop.handoff_wait_minutes` replaces a wrapper's own "stop and switch when the
  reset is far" logic: drop it from the wrapper and put the project's threshold (in minutes) in that
  key; an issuer whose chain is parked longer than that hands its ticket off and the controller
  starts it again once a command is free.
- Gitignored env files: a project that copies such files (an .env* file a build needs) into worktrees
  in its own wrapper moves the copy into `devloop.worktree_setup` and lists its other local files in
  `devloop.rehearse_ignored_files`; the rehearsal names every one that is missing in a worktree.
- Leftover worktree folders: a project that deletes devloop's leftover folders in its own scripts
  (a wrapper, or `devloop.worktree_setup`) drops that, because devloop deletes them itself with no
  `devloop.*` key; a test runner that starts servers in process groups of their own should still
  end them when it ends.
- Rotating accounts: a wrapper that picks the account itself (e.g. board/agents/rotate.sh) is
  replaced by one command per account, each with its own program name (e.g. acct1.sh and acct2.sh
  that exec the CLI with that account's login or key, carrying the CLI's own --model and --effort
  flags), listed as one tier `{"rotate": [["acct1.sh"], ["acct2.sh"]]}` in devloop.agents.<role>.
  Accounts of one priority form a tier, and tiers and plain commands in priority order form the
  chain; cost rows then name each account's command. A page that names a reset takes the earliest
  reset among the members, so a rotating wrapper that repeats each member's quota line so a reset
  can be read is not needed with a tier or an accounts level.
  A wrapper that keeps its own turn counter
  shared between projects (a counter file under the home) drops it, since devloop's counter is
  machine-wide.
- Accounts and priorities (rotate.sh): a project whose wrappers pick accounts and fall back
  between them (e.g. board/agents/rotate.sh) registers each account with `actl accounts add`,
  gives the accounts of one tier one priority and the fallback tier a higher number, and replaces
  the role's wrapper commands and rotate.sh tiers by one accounts entry per role,
  e.g. `{"accounts": ["claude/*", "agy/*"], "model": {"agy": "<model>"}}`.
- Agent commands: a project that checks its agent wrappers and CLIs with `command -v` in its own
  scripts drops that: `actl doctor` names every devloop.agents command (adapter CLIs and accounts
  entries included) that is missing or not executable on the PATH it runs with.
- Holding releases: a project that stops releases by replacing devloop.release with a command that
  runs exit 86 (a board/config.json commit that sends every waiting group through another regression,
  a controller restart, and restoring the saved command by hand later) runs
  `actl release pause --reason ...` instead, and `actl release resume` when the owner agrees;
  `actl tickets release gN` still releases one group now. No config key, no restart.
- Fixed ports: a project that serializes its own test runs because they use fixed ports (an emulator,
  a dev server), or gives each worktree its own ports in its scripts, runs `actl doctor --rehearse` to
  see which it needs: `two worktrees at once: ok` means its runs can share the machine as they are, a
  failure names the layer that cannot. It sets devloop.machine_slots 1 when its runs cannot share the
  machine.
- Unmeasured red checks: a project whose own test wrapper turns a run that could not measure (rc 2, a
  timeout, no valid result.json) into a red or a green, or whose main session retries tickets that ran
  out of rounds that way, lets rc 2 through instead: devloop does not count such a red check as a
  round and keeps its text in the feedback. A project that stopped after its own count of such runs
  puts that count in `devloop.max_unmeasured_red_checks`.
- Repeated red-check rejections: a main session that revises a ticket's test plan by hand after the
  red check sent the same case back for several rounds, or retries tickets that ran out of rounds that
  way, leaves it to devloop. A project wanting another count puts it in `devloop.max_same_red_checks`.
- agy (agy.sh): a wrapper such as board/agents/agy.sh that swaps HOME to ~/.agy-accounts/<account>
  is replaced by `actl accounts add agy <name> --kind login|api_key` and
  [<keepdag>/devloop/adapters/agy, --account, agy/<name>, --model, <model>, --max-effort,
  <top effort>] (`devloop/adapters/agy --account agy/<name> ...`):
  move each login folder from ~/.agy-accounts/<account> to the account's folder (or log in again there),
  and replace the wrapper's model table by --model with --max-effort
  (the ticket's effort is folded into the model id up to that top); a Chrome mock-keychain shim
  becomes `--chrome-shim <chrome>`.
- API-key Claude (claude-api/claude): a wrapper that runs claude with a key drops the wrapper:
  `actl accounts add claude <name> --kind api_key`, put the key into the account's key file and use
  [<keepdag>/devloop/adapters/claude, --account, claude/<name>, <the usual claude arguments>]
  (`devloop/adapters/claude --account claude/<name> ...`) where the wrapper was (or an accounts entry, see '## Accounts and keys').
- Delegating bulk reading: a project that does this in its own wrapper or prompt rules (adds the
  Agent tool to a claude command, sets CLAUDE_CODE_SUBAGENT_MODEL in a wrapper such as
  claude-api/claude, writes a "use a cheap subagent for reading" rule into its agent rules) lists
  those roles in devloop.delegate_reading, puts the model in devloop.delegate_model and drops its
  own copy; a chain that mixes CLIs (codex first, claude as fallback) needs nothing more: the line
  reaches every command and only the claude one gets the flag and the variable.
- Write sandbox: a wrapper that runs its agent under bwrap, firejail or sandbox-exec drops that
  part and sets `devloop.sandbox` (`"auto"`) instead; the paths its wrapper bound besides the
  worktree, run dir, temp dir and account folder go into `devloop.sandbox_writable` (see
  '## Write sandbox').
- Memory (D-109): a project that set `devloop.memory` to a folder in its own checkout (such as
  `"memory"`) removes the key; config and `actl doctor` refuse that folder unless it is a git
  repository of its own. On first use the default `.devloop/memory/` repository takes that
  checkout's `memory/` files and the pool's once; the old files stay for the project's own git
  to handle.

## Memory

Layered as before (D-013): `memory/role/<role>.md`, `memory/model/<model>.md`, `memory/project.md`.
Every project keeps its own (D-109). Where they live is the project setting `devloop.memory`: null
(default) is `<root>/.devloop/memory/`, a git repository of its own with no remote. `tickets.py init`
or the first use (an agent starting, a consolidation) creates it with `git init`, and `tickets.py init`
adds it to the project's `.gitignore` when git does not ignore it yet. `memory_keeper.py` writes a
consolidated file as one commit there; the project's own branch never gets a memory commit. A
folder (relative = against the project root) overrides it; one inside the project root must be a
git repository of its own (it has its own `.git`): otherwise it is not used, devloop prints a
warning naming the fix (remove `devloop.memory`) and keeps the memory in the default local
repository, which takes that folder's files once and leaves them in place. A folder in another git checkout gets one commit on the branch checked out there,
fast-forwarded and pushed to `devloop.remote` when that repository has it (a failed push is a
decision page); a folder outside any checkout is written in place. Migration, once: when the local
repository is created, it takes the memory files of `<root>/memory/` (the folder projects named
under D-088; not KeepDAG's own) and of the pool's `memory/` (the old default), the first place
holding a file winning, and prints one line naming them; the old files are left in place for the
project's own git to handle. The working state stays in the pool: `memory/inbox/` (waiting
lessons), `memory/state.json` (last consolidation, runs and tokens) and `memory/discussions/`.
Agents start with their role and model memory in the prompt (project memory by path); the model memory is that of the command actually started, so a chain fall-through to another model sends that model's file (#37), and each attempt's prompt is kept as `prompt-<n>.md` beside `agent-<n>.log`. They never
edit memory; a hand-in may carry `"lessons": [{"layer", "text"}]`, which the scripts put in
`memory/inbox/`. The controller starts `memory_keeper.py` for one file at a time once 5 lessons wait
(or the oldest waited 3 days, at most once per 24 h per file); the consolidator agent rewrites the file. The consolidator is told the file's readers (the models of the role's command chains in the config, the model itself for a model file, the reading roles' models for `project.md`) and how often they read it: their runs in the last 14 days and the average prompt tokens per run (input + cache read + cache write), from the pool's cost rows, and the file's size; a number that cannot be computed is written `unknown` (D-101, D-108).
For a role or model file it is also given the failures that at least 3 runs and 3 % of its readers' runs of the last 14 days share (`failures` of the cost rows): what no agent noticed or reported. There is no size cap (D-108): the contract tells the consolidator to keep a line only when its value to those readers is worth what it costs them, to keep a rare line whose mistake is expensive, to order by importance and to merge and sharpen. It is also given the prompt files of the file's readers (`prompts/<role>.md`; the creator's are `creator.md` and `reviser.md`), so it sees what the prompt already says.
What belongs in which layer, and the scope of each memory file (a role file by that role's card, the first section of its prompt; the model and project files), is written once, in `prompts/consolidator.md` (D-112: role = how this role works on this project, project = design reasons and invariants every role needs). A line outside the file's scope is moved, not kept or dropped: the hand-in's `"moved": [{"layer", "name", "text"}]` entries (checked like lessons: a known layer, a role of the known roles, a non-empty text, not the file itself, at most 50) are queued in `memory/inbox/` as lessons for that file, their source naming the consolidation.
Lessons a program could enforce (D-178): the hand-in's `"checks": [{"text", "check"}]` (at most 3 a run, both non-empty) go on one `decision` page for the main session (`audience` main, ref the memory file) and in `memory/state.json` `checks` (the last 100), which the next consolidation of that file is shown; the same check, or the same lesson of the same file, is not proposed twice. Nothing is opened by itself and the line stays in memory: the main session opens a ticket (`actl new --request`) for the ones worth it, and once a lesson says the check exists the consolidator drops the line.
`devloop.memory_reweigh_days` (default 14; null = off): a file not consolidated for that many days (a file never consolidated: since its modification time) is due even with no lesson waiting, and the keeper re-weighs it as it stands. The keeper may start while a group's regression runs; only one keeper at a time, a memory shortage (`min_free_memory_gib`) or a pending #227 restart hold it back.
One keeper per project (#49): the keeper holds the flock `<worktrees>/memory-keeper.lock` from its start until it exits and refuses to run (exit 2) while another keeper still holds it after about a second of tries. The controller records the keeper it starts in `memory/state.json` `job` (with its stamp); a restarted controller adopts the recorded keeper while its stamp is alive or the lock is held (a stamp can read dead while the process lives, e.g. a changed hostname or boot id), clears the record only when both say it is gone, and starts no keeper while any keeper holds the lock. A keeper whose record was cleared or now names another keeper notices at its next wait step (each `devloop.poll_seconds` of a quota wait) and exits 5, stopping its agent and writing nothing. A consolidator chain parked only by `no_credit` or `needs_login` records is not waited for: the keeper records the attempt as failed (`parked` lists the records) and exits 3, the lessons stay and the controller tries again after the usual 24 hours. Keepers started by an older devloop hold no lock and do not check the record: stop them by hand once (`ps` shows `memory_keeper.py` with ppid 1).
A consolidation commit is no code change: when main moved only in the memory folder (a path inside the project root), landing merges main in without a second regression, whatever `no_reverify_paths` says; and when KeepDAG's HEAD moved only in `memory/` (or the memory folder inside it), the controller takes the new sha as its own instead of beginning the #227 restart. Since D-109 the local repository is gitignored and main never carries a memory commit, so these two rules no longer fire for it (they stay, harmless); a seed edit in KeepDAG's `memory/` still counts for the #227 rule.
`tickets.py init` (and the first use) seeds the
folder with the files it lacks, never overwriting: a role or model file starts as KeepDAG's
`memory/` file of that name when it has one, else with a heading only; `project.md` starts with its
heading. KeepDAG's `memory/` is the seed only, maintained by KeepDAG's developers: it
holds principles any project's roles can use, and devloop never writes to it (KeepDAG's own
live memory is its `.devloop/memory/` like any project's). An agent whose role or model file the
folder lacks (a model added to a chain after init) reads the seed file until one is written. A
project's own older notes are imported with `tickets.py lessons --layer L --name N --file F`
(every bullet line of F becomes a waiting lesson).

## Live records

While an opener, an issuer, an agent, a regression, a fixer or a release runs, one JSON file under `<worktrees>/runs/live/` describes
it (`core/inflight.py`). Every record has `kind` and `stamp` (devloop's liveness stamp: `pid`, `host`,
`boot`, `started`).

- `opener-<pid>.json` (`ticket_creator.py`, kind `opener`): `title` (the request's first heading or
  first line, at most 120 characters; null for a revision), `revise` (the ticket id, or null), `via`
  (`main` or `web`), `model`, `effort` (the creator command's), `result` (null). Removed when
  ticket_creator returns, whatever its exit code.
- `issuer-<id>.json` (`ticket_issuer.py`, kind `issuer`): `ticket`, `target`, `round` (rewritten at every
  round start). Written right after the claim; removed when the issuer exits (merged, stuck or
  stopped by SIGTERM).
- `hold-memory.json` (`ticket_controller.py`, kind `hold`, #145): `reason` (`memory`), `available` and
  `threshold` (bytes), `setting` (`devloop.min_free_memory_gib` as configured), `since` (when this hold
  began, kept while it lasts), `result` (null). The stamp is the controller process. Written every tick
  while memory is short; removed on the first tick it is not, and when the controller exits.
- `agent-<16 hex digits of sha1 of the run dir>.json` (every `agents.start`, kind `agent`): `state`
  (`slot` while waiting for a machine slot and `quota` while waiting for a quota reset, both with the
  starter's pid in the stamp; `running` with the command's pid), `parent` (the starter's pid), `role`
  (the chain role, e.g. `worker_simple`), `ticket`, `group`, `round`, `run_dir`, `log`, `command`,
  `model`, `effort`, `result` (the run's result.json), `since` (when this state began), `until` (the
  end of a quota wait, else null). A second command in the same run dir replaces it. Removed when
  `Pending.finish()` or the non-blocking `Pending.step()` returns its Hand (or raises), or when
  `Pending.stop()` runs.
- `regression-<branch with / as ->.json` (`regression.py`, kind `regression`): `group` (the branch
  without its leading `int/`), `branch`, `sha` (of the branch when it started), `exclusive`
  (`devloop.regression_exclusive`), `stage` (`slot` waiting for a machine slot, `machine` an exclusive
  regression waiting for the whole machine, `preflight`, `quick`, `full`; without `machine_slots` it starts at
  `preflight`), `since` (when the stage began), `result` (the `--out` file). The stamp is the regression
  process. Removed when regression.py exits, whatever the code.
- `fixer-<group>.json` (`auto_fixer.py`, kind `fixer`): `group`, `round` (the group's `fix_round` when it
  started, 0 when missing), `max_rounds` (`devloop.max_rounds`), `result` (null). The stamp is the
  auto_fixer process; its agent has its own agent record. Removed when auto_fixer exits.
- `release-<group>.json` (`core/release.py`, kind `release`): `group`, `sha`, `log` (the release output
  file), `result` (null). The stamp is the release command itself (the `sh -c` process). Written right
  after the spawn, removed when `release.run` returns; the controller's release job (`release_job.py`) and
  `tickets.py release` both go through it. While the release waits for the machine or its slot (with
  `machine_slots` set) the record is already there with `stage` `machine` (`regression_exclusive`) or
  `slot`, `since`, and the stamp of the waiting process (`release_job.py` or `tickets.py`); the board's row
  shows the regression's words for that stage. Once the command is spawned it is rewritten as above.

A process stopped hard leaves its record behind. `inflight.status(record)` answers `running` (the
stamp's process lives), `handed_in` (it is gone and its `result` file exists) or `ended`. Writing a
record deletes any other that is not running and started more than a day ago. These records are for
readers only; the pool's ticket `run` and group `job` stamps are what the controller acts on.

## Host samples

While `ticket_controller.py` runs, a background thread appends one JSON line to
`<worktrees>/runs/host/<hostname>.jsonl` (the hostname with path separators as `_`) when it starts and
then every `devloop.host_sample_seconds` (default 60; null = off; anything else must be a whole number
>= 1). Each line has exactly: `at` (UTC, the pool's time format), `host`, `cpu_percent` (how busy all
CPUs were since the last sample, 0-100, from `/proc/stat` or macOS `host_statistics`; null in a process's first
sample and when unknown), `load1` / `load5` (load average, null when unavailable), `cpus`, `mem_available` (bytes: cgroup limit minus use, else
`MemAvailable`, else macOS `vm_stat` - the unittest adapter's function in `scripts/hostinfo.py`, with
its `KEEPDAG_CGROUP_ROOT` / `KEEPDAG_MEMINFO` / `KEEPDAG_VM_STAT` / `KEEPDAG_SYSCTL` overrides; null when unknown),
`disk_free` (bytes free on the worktree root's filesystem), `agents`, `slots_used` and `slots`
(`devloop.machine_slots`; both null when that is null) and `runs` (the other registered runs on the machine, `[{project, what}]`; see Machine presence). `agents` is the number of distinct
`DEVLOOP_RUN_DIR` values among processes whose environment has `DEVLOOP_ROLE` (from
`/proc/<pid>/environ`, or `ps -A -E -ww -o command=` where there is no `/proc`; null when `ps` fails).
`slots_used` probes each slot file with a non-blocking `LOCK_EX` on a fresh fd closed at once: a slot
whose lock is refused is in use. Pruning keeps 7 days: when the file's first line is more than 8 days
old (or unreadable) the file is rewritten with only the lines from the last 7 days before the new
line goes in, so it is rewritten at most about once a day. A failed sample prints one line to the
controller's stderr and sampling carries on; the thread stops with the controller.

Memory hold (#145): `devloop.min_free_memory_gib` (default 1; null = off; anything else must be a
number > 0, int or float, not a bool) sets how much available memory the controller wants before it
starts anything new. The reading is `core/host.memory_available()`, the same number the samples record
as `mem_available`; memory is short when that reading is below the setting x 2^30 bytes, and an
unknown reading is never short. While memory is short the controller starts no issuer (a ready
ticket stays ready), no regression, no fix round and no memory_keeper; a fix round that comes due
waits as `fix_retry` with event `fix round <n> waits: memory short (<x.x> GiB available)` and starts at
the first tick memory is free. Running issuers (and their agents), regressions, fixers, keepers and
release jobs go on; landing, the release and the controller's own fix-ticket openers are not held.
The live record `hold-memory.json` (see Live records) says so while it lasts. A run without
`--forever` whose remaining work only waits for memory ends (exit 0) with the idle page's first line
after the heading, also on stderr: `memory short: <x.x> GiB available, below
devloop.min_free_memory_gib <setting>: no new agent or regression is started until more is free`.

Host pressure (#89): `devloop.max_load_per_cpu` (default null = off; otherwise a number > 0, int or
float, not a bool) is the load1-per-cpu limit. `core/host.pressure(cfg, sample=None)` is the one place
that says whether the machine is under pressure: None when calm, else one sentence (load1 / cpus
above `max_load_per_cpu`, and/or available memory below `min_free_memory_gib`; an unknown reading or a
null setting is never pressure). `core/host.wait_calm(cfg, deadline)` polls it every 15 seconds and
returns None once calm, or the last sentence when `time.time()` reaches `deadline`. The controller's
memory hold uses the same memory comparison (`host.short_memory`). With the load limit set (unset,
none of this happens): `regression.py` waits for calm before taking its slot (stage `calm`; not calm
within `regression_timeout_seconds` = unmeasured naming the pressure and the other runs), samples
the machine as quick and full end into the report's `host` ({stage: {at, load1, cpus, mem_available,
pressure, others}}), and gives a red stage that ended under pressure the second look described under
Flaky cases; `scripts/testiface.py` waits for calm before a `quick` / `run` / `full` / `regression`
not nested in a registered run, at most `slot_wait_seconds` (then rc 2).
A release waits
for calm too, only when `max_load_per_cpu` is set: before its command starts (up to
`regression_timeout_seconds`; then it is not started, the failure text says why and who else runs, and
it is not an `rc 1`), and, after an rc 1, between opening the fix ticket (D-122 #3 order is kept) and
the run once more when the failed run's ledger row recorded pressure: the controller does not block; the
group is queued (`release_queued.calm_until`, in the pool, so it survives a restart) and a later tick
starts the run once `host.pressure` is None or `calm_until` (now + `regression_timeout_seconds`) has
passed; idle lines say it waits for calm. Each ledger row of
`runs/release/<gid>.attempts.jsonl` also carries `host` (a host sample at its end), `pressure` and
`others` (`machine.others_line()`); the fix ticket's request names the pressure and who else ran.

## Dashboard

`board.py` reads the pool only: the four VISION numbers (tokens and time per landed ticket,
first-pass share, user interventions per ticket, what waits for the user: the number of 要你判 cards,
`N 件`, the same value as the tab title and the badge, #92), every ticket, every
integration branch, unread pages, memory files. Unknown numbers show as 「未知」, never 0.
The cost table of a ticket's or group's detail and the Token tab's 近 30 天, 每天, 依角色 and 依模型 tables have a 子代理 column: input + output + cache read its subagents spent, from the row's `subagent_*` fields, 未知 when the CLI did not report them, never 0.
The page has six tabs, chosen by `?tab=`: 要你判 (`?tab=decide`), 進行中 (`?tab=live`), 票
(`?tab=tickets`; everything above but the four numbers, which every tab shows), DAG (`?tab=dag`),
Token (`?tab=tokens`) and 主機 (`?tab=host`); `board.py html --query tab=dag` writes one tab. A page
with no known tab opens 票 when the query has one of 票's filters (`ticket`, `group`, `state`, `cat`,
`q`, `done`), else 要你判 whenever something waits for the user, else 進行中; the number of the user's cards is on the 要你判 tab ("要你判 (3)")
and in front of the browser's title ("(3) devloop · …"), never in the page heading.

進行中 reads the live records (`<worktrees>/runs/live/`, read only; it creates nothing) and shows
one row per running opener, agent, agent-less issuer, regression, fixer and release, oldest start
first, plus a 結束了,沒有交件 row (after all others) for a record whose process ended without handing
in; a handed-in record has no row. Each row shows what runs (開題 and its title or 改票 #N; an
agent's role, ticket and title or group, and round; an issuer's ticket and round; a regression's
group and whether it is the first run or the one after fix round N; a fixer's group and round of
max; a release's group and short sha), its state (執行中, 等機器名額, 等整台機器, 額度用完 until when,
the regression's stage, 沒有 agent 在跑), the command, model and effort, the local start time
(`MM-DD HH:MM:SS`), how long it has run (`<m> 分`, `<h> 小時 <m> 分`), the run dir and the last 20
log lines, and with `machine_slots` set the slots in use (`名額 1/2`). An opener's or fixer's own
agent is shown on that row, not as a row of its own; an issuer whose agent runs has no row (the
agent's row stands for it). A release command may print lines `devloop-stage: <text>`; the row
shows the text of the last such line as its step. The tab has a 重新整理 link; the page reloads
every 30 s anyway when nobody types. When no record is running the tab says in one sentence
(`p.why`, `data-why`) why, the first that holds of: `none` (no work left, nothing waits for the user),
`decision` (only cards for the user are left), `main` (only cards the main session settles are left), `controller` (no live `controller.lock`), `deps` (every
ready ticket waits for an unfinished dependency), `dispatch` (the controller picks it up next round). While the controller holds new work back because available memory is below `devloop.min_free_memory_gib`, a live `hold-memory` record gives one row first in the table (`data-kind="hold"`, `data-state="memory"`, what `controller`) that states the available GiB and the setting, with its start and elapsed taken from the record's `since` (no pid, run dir or log); a dead one gives no row, and a live one also suppresses `p.why`.

While releases are paused (`actl release pause`) every tab shows one line under the four numbers with the pause number, since when, by whom and why, and that `actl release resume` releases only the newest landing; a group's release shows 暫緩 when held and 被取代 when superseded, in the 票 tab's integration-branch table and the group detail.

DAG flows top to bottom from new to old: the 待開 lane, then 未分組, then ids the pool has no group for,
then the groups in reverse `core/chain.sequence()` order (the group that lands last on top, landed and
cancelled groups at the bottom). Inside a lane each row is one dependency layer, the highest on top, so a
ticket sits above what it depends on; a ticket edge runs from the dependency up to the ticket that waits
for it (arrow at the waiting end), and a ticket keeps its dependency's column when no node is in the way,
so lines do not cross nodes. A layer with more than four tickets wraps into several rows, so the graph fits the
page's width; a node's text is cut to the node and shown in full in its tooltip. A line to a ticket of another lane
(`path.far`) shows while the pointer or the focus is on either ticket, and always when it is part of a stuck chain. Group edges (`board_data.dag_group_edges`, `path.gedge`, `data-kinds`) run
on rails left of the lanes, from the group waited for up to the group that waits: `deps` (a ticket of
one group depends on a ticket of the other, neither cancelled), `after` (dag.json's `group_after`,
`actl dag after`) and, only when neither links the pair, `hold` (the earlier group that holds the chain,
`chain.waits_for()`). The legend names every state (colour, glyph and text) and every kind of line.
The page's colours are semantic tokens on `:root` (light and dark), icons are inline SVG and nothing
is loaded from outside.

主機 shows, per machine, the newest sample and one chart per measure (CPU, load, free memory, free disk, agents and
test places) for the last 24 hours and 7 days, each with its unit, a scale from 0, local times, the limit where
there is one (CPU count, `machine_slots`) and the values under the pointer.

`board.py serve` looks at KeepDAG's own HEAD every 10 s and, when it moved, starts again on the new code: same
process, same port. It reads for one request per tab and API view at a time: while an earlier read has not
returned (a disk that does not answer, a macOS permission window nobody answered), a request for the same view waits
20 s and gets a 503 page that tries again, instead of one more read that hangs.

DAG draws one lane per group; the lane's title is the group id, its state, what runs for it, the
last regression and the member count (`<n> 張`, `data-members`), and for a group in the chain
(`core/chain.order()`: not landed or cancelled) its place in it, `鏈上第 <k> 個` (`data-place`), then,
when an earlier group still holds the chain (`core/chain.waits_for()`), `等 <gM> 落地` (`data-waits`).

Token ends with 依帳號: one row per account or command as the cost rows record it (`command`: an
adapter's account id such as `claude/a1`, else the program's basename; rows without one as 未知), with
its runs and tokens (input + output + cache read, 未知 when no row recorded them) over the last 5 hours,
24 hours and 7 days, and what its records in the cooldown file (`core/cooldown.py`) wait for:
額度用完(<model>),到 <reset>, 沒有額度,到 <re-check> 再試, or 要重新登入(actl tickets login-ok <name>).
A reset still ahead is shown as its local time and the time left, `14:20(尚餘 1h 23m)` (`MM-DD HH:MM`
when it is on another day); the same countdown follows 等到 in a group's state (票, the group
detail, the DAG lane) and a ticket's quota note, and a 進行中 row in 額度用完,到 … shows it in its
state text (額度用完,到 14:20(尚餘 1h 23m), the same on the DAG line, #38) and its detail cell
(`span.left`, `data-left`, also on the DAG line). A reset that has passed shows its stamp as before.

The code is three modules: `board_data.py` (reads the pool, runs/, the cooldown file and the accounts
registry into plain values), `board_render.py` (HTML and SVG from those values) and `board.py` (web
inputs, Host/Origin and key checks, routes, the command line; it re-exports the other two). Behind the
same key or cookie and the same Host rule as the page, `GET …/api/<name>` answers JSON (read only;
routed by the last two path segments, so it works under a prefix as well):

| endpoint | holds |
|---|---|
| `api/status` | project, `phase`, `aggressive_parallel` (#66, D-145, board/config.json now), the four numbers, tickets (`total`, `by_state`, one row each: id, title, state, round, group, deps, stuck category, quota `waiting` with `left_seconds`), groups (id, state, branch, members, fix round, release, paused, last regression, category, `waiting`), how many cards wait |
| `api/inbox` | the unread pages, newest name first: name, kind, ref, at, text, and question / options / recommendation when valid |
| `api/accounts` | every registry account (id, cli, name, kind, priority, enabled, model, key_env, problem, `files_present`, `state` one of broken / disabled / needs_login / no_credit / quota / ok, its cooldown records) and every cooldown record that still holds (command, model, state, since, until, `left_seconds`, project, role) |
| `api/usage` | the windows (`5h`, `24h`, `7d`), cost rows summed per window in `total`, per account (with its cooldown records), per role and per model: runs, tokens, each token kind, subagent, usd (`null` when unknown), unknown_rows; and `breakdown` (#73, every row, what `actl tickets usage --json` prints): `requests` (per request: tickets, landed, the sums), `landed` (count, tokens and usd in total and per ticket, the most expensive), `roles` and `runs` (the sums plus runs, measured_runs, turns_total / turns_mean / turns_max, peak_context_mean / peak_context_max), `largest_tool_results`, `outside_requests` |

No endpoint carries a key, a key file's or sign-in file's content, the board key, or a cooldown record's
key or text (a no_credit key can be a whole configured command line).

Every row that waits for a machine slot (state `slot`; a regression waiting for the whole machine
is not one) shows its place in the queue, `等機器名額:第 k 個(共 n 個在等)` (`data-queue="k/n"`, ordered by
the `since` of the record that waits, oldest first, ties by record name). After the process rows come the ticket rows, one per ready ticket (`data-kind="ticket"`):
`待派`, or `等 #<id>(<state>)、… 落地` naming every dependency that is neither landed nor merged into an
open group; then the decision rows, one per 要你判 card (`data-kind="decision"`), showing what the card
asks and a link to that tab; the 結束了 rows stay last. Ticket and decision rows have no pid and no start.

要你判 shows first what only the user can settle, and counts only that (label, title, badge, metric and
`api/status`): a question of the main session, a sign-in or payment (`login-` / `credit-` / `human-` pages), a
ticket stopped by `hard_block`, a group held until the user looked at it (`manual_wait`), and an opener's question
about, or refusal of, a request typed on the board (`board_data.for_user`). Every other card is the main
session's and sits folded under 主線在處理的, with the same buttons.

There is one card per thing that waits: each unread `decision` or `env` page (one card per page,
even when its ticket is also stuck); each stuck ticket and each stuck or paused group (the
env-pause mark `paused`) that no such page is about; and each running ticket or fixing group whose
quota wait (`waiting.reason` `quota`) is more than 300 s past its `waiting.until`. A page is about
the ticket or group its `ref` names; created, landed, cancelled and idle pages, acked pages and younger
quota waits make no card. Cards run newest first by when the wait began (the page's `at`,
`stuck.at`, `paused.at`, a stuck group's last history event, the quota `until`; no time sorts last)
and carry one line saying what is asked, the stuck category, the last feedback or regression
text, the page's text and a link to the ticket's or group's timeline. A question of the main session
(`tickets.py ask`, `asked_by` `main`) is an ask card (`data-ask="1"`): `主線問你:` and its question,
`建議:` and its default, and the line `不等你回:工作照建議先做下去。` (once its ticket or group has
landed: `已照建議做完(已落地);改成會當作新的改動。`); it stays until it is answered, also after its
subject lands, and it does not hide the card of its stuck ticket or group. Under the cards, 代你答的
lists up to 20 answered `decision` pages, newest `acked_at` first: those whose `answer.by` is not the
user (`user` or a `board.allowed_users` entry, case ignored) and that are not for the main session
(`audience` `main`), each with its question (`ask_question`, else `question`, else its text cut to 300
characters), the action, the why, who answered and when; the section is left out when empty. Every link and form action is
relative and the server routes by the last path segment only, so the board works under a path
prefix (for example behind a reverse proxy at `/board/`).
`--key-file` accepts the key once as `?key=` and trades it for an HttpOnly, SameSite=Strict cookie
with a redirect to the page without it; scripts send header `X-Board-Key`; the key never appears
in a URL (or a page). It also adds inputs,
which are the main session's own entry behind another screen (D-083): a new request on 票 runs
`ticket_creator.py --request-file … --via web`, and every 要你判 card except quota cards gets a text
box and buttons (POST `act` with the card's subject and page) that run what the main session would:

| card | button | runs |
|---|---|---|
| stuck ticket N | 照我的話改 / 再試一次 / 取消 | `ticket_creator.py --revise N --from user --decision revise\|retry\|cancel --via web --reason-file <text>` |
| stuck group gN | 帶著我的話重驗 | `tickets.py ready gN` (with `--note <text> --via web` when there is text) |
| stuck group gN | 取消這組 | `tickets.py cancel gN --why <text>` |
| paused group gN (not stuck) | 環境修好了,重跑 | `tickets.py rerun gN --why <text>` |
| any card with a page, not for the main session | 知道了 (last) | `tickets.py ack --via web <page>` |
| ask card (only these two) | 照建議 | `tickets.py ack --by <name> --via web -- <page>` |
| ask card (only these two) | 改成 (text required) | `tickets.py ack --by <name> --answer=<text> --via web -- <page>` |
| a page option on landed group gN | 重跑發版 | `tickets.py release gN` |

A decision or env page that carries a question (`question`, `options`, `recommendation`, valid by
`core/pages.problems()`) shows them on its card after the page text: the question, then one button
per option in the page's order, the recommended one first and marked 建議, each with its prepared
note in an editable box (kept as a draft like the free-text box; no box for 重跑發版 and 知道了) and its
consequence under it, then the recommendation. An option posts `act` with its action and
`option=<1-4>` and is redirected to `…&sent=act-<subject>-<page>-o<option>`; a box still holding its
prepared note does not hold the 30 s reload. Read-only viewers see the same text without buttons. An approve option is shown with its label, consequence and command and without a form or button for every viewer (only the main session approves, D-103; like `actl dag`, D-096).
The free-text box and its buttons stay below.

A ticket or group card that is neither stuck nor paused, and a card about anything else, have only
知道了; an ask card has only 照建議 and 改成 (POST `act` with `accept` or `change`: 400 without a page,
for 照建議 with text, for 改成 without text, and on a page that is not a question of the main session). Every command runs with `--by <name>` (the trusted user's `board.allowed_users` entry; `user`
for the key or its cookie), so it lands in the subject's history as one user intervention, and with
`--page <page>` when the card has one, so handling it acknowledges the card's page. The server
checks only the form's shape (400 otherwise) and replies 303 to
`./?tab=decide&sent=act-<subject>[-<page>]`, which drops that card's draft; the scripts judge the
subject's state. Each job sits under `<worktrees>/runs/web/` (`job.json` with `subject`, `page`,
`action`, `by`), and the card shows how its newest one ended on its 「上次的動作」 line: 處理中, 完成,
要你決定(看收件匣), or 沒有執行(rc N) with the script's last line (a refusal, such as a frozen
ticket, leaves the card and its page as they were). The 票 tab's unread pages only point to 要你判.
The board never writes the pool; only the opener's path writes tickets. Web text is cleaned and
wrapped behind the injection check in `prompts/web-guard.md`: a request and the revise text by the
opener, a group note (`via` `web`) by the fixer. An opener that finds an injection hands in
`rejected`, nothing is done, and a page says so. Unsent text stays in the viewer's browser.

Behind a local reverse proxy that vouches for its users (D-091 item 4), two settings in `board/config.json`
let a listed user in without the key: `board.trusted_user_header` (string: the header the proxy
sends, e.g. `X-Auth-Request-Email`) and `board.allowed_users` (list of strings: who may come in,
compared ignoring case and surrounding spaces). Trust needs both a loopback listen address
(`--host` 127.0.0.1, ::1 or localhost) and a loopback peer (the proxy on the same machine); on
`--host 0.0.0.0` the header is ignored. The proxy must set (overwrite) the header itself on every
request, never pass on one the browser sent, or anyone could name a listed user. A listed user gets
in without the key: the page with its inputs, and its POSTs are accepted, with or without
`--key-file`. Another header value gets what a request without it gets (403 under `--key-file`).
`board.py serve` exits 2 before listening when either setting has the wrong type.

The board answers only requests addressed to it, so a web page cannot act through it by DNS
rebinding or a cross-site form. Every request's `Host` header must be one the board serves: the
listen address and port, `localhost` / `127.0.0.1` / `[::1]` with that port, the host of
`board.public_url` (string: the http/https URL people open through a proxy, e.g.
`https://portal.example/board/`) and the entries of `board.allowed_hosts` (list of `host[:port]`
strings); any other `Host` gets 403 `unknown host` before the key is looked at. Every POST also needs
an `Origin` (or, without one, a `Referer`) whose host[:port] is one of those, else 403
`cross-site request`; a POST with `X-Board-Key` and neither header is accepted (scripts). GET never
writes. On `--host 0.0.0.0` the names people open (a LAN name or address with its port) must be
listed in `board.allowed_hosts`, or the board answers them 403. `board.py serve` exits 2 before
listening when `board.public_url` is not an http/https URL with a host or `board.allowed_hosts` is not a
list of non-empty strings.

## Project rules for agents

Rules every agent must follow live in the project's CLAUDE.md, section "Rules for every agent"
(loaded because agents run as `claude -p` in a worktree of the project), and in AGENTS.md for codex.
The consolidator runs in the pool, not in the project, so it does not load them. Project memory
(`project.md` in the memory folder) is for design reasons and invariants, not hard rules: agents get
it only as a path and read it when their work touches it. So a rule that must never be broken goes
in CLAUDE.md / AGENTS.md, and a file that must never change goes in `hard_block.paths`.

## Release contract

Every project sets `devloop.release` (`actl run` refuses to start without it; `actl doctor` reports it missing). devloop runs it with `sh -c` once per landed group, after main moved to the group's landing commit, with the working directory a throwaway detached checkout of that commit, which devloop removes afterwards. The landing commit carries the `Release:` and `Tickets:` trailers.

### Dependencies (#56)

The release checkout is new for every run, so nothing a build needs that git does not track (installed packages, generated files) is in it, and nothing is taken from the main checkout. devloop prepares it the way it prepares every worktree it makes: `devloop.worktree_setup` runs in it (cwd = the checkout, `KEEPDAG_ROOT` = the project root) after it is created and before the release command; there is no separate release key. A setup that installs dependencies therefore decides from the checkout's own lockfile (for example: copy the main checkout's installed folder only when its lockfile is the same, else run the package manager's clean install), so a landing that changed a lockfile gets the new packages in its regression worktree and in its release checkout alike. The release log `<worktrees>/runs/release/<group>.log` starts with a line `devloop: devloop.worktree_setup ran in the release checkout (its own log: <path>):`, the setup's output and, when it succeeded, `devloop: devloop.worktree_setup ok; devloop.release starts`. A setup that fails (or runs past 600 s) means the release command does not run: the release failed with one decision page whose first line is devloop's `devloop.worktree_setup failed in ...` text and whose log tail ends with the setup's output and that text; it is not run again and opens no fix ticket (only an exit 1 of the release command does that, see **Release exit codes**). With `worktree_setup` null the log has none of these lines.

### Environment

- `DEVLOOP_RELEASE_SHA`: the landing commit; `DEVLOOP_GROUP`: the group id; `DEVLOOP_TICKETS`: the tickets the group landed; `DEVLOOP_REMOTE`: the project's `devloop.remote`.
- `DEVLOOP_RELEASE_DIR` = `<worktrees>/runs/release/<group>/`: created before the command and never emptied by devloop; the place for anything the release must keep, because the checkout is removed.
- `DEVLOOP_SLOT` / `DEVLOOP_MACHINE`: set with `devloop.machine_slots`.
- `DEVLOOP_RELEASE_RESUME` / `DEVLOOP_RELEASE_DONE`: see **Resuming**; unset otherwise (never inherited).
- Limit: `devloop.release_timeout_seconds` (default 3600).
- Kept output: `<worktrees>/runs/release/<group>.log` (stdout and stderr), replaced by each run.
- Ledger: `<worktrees>/runs/release/<group>.attempts.jsonl` (beside the log, not in `$DEVLOOP_RELEASE_DIR`), one JSON row appended per run and never rewritten: `{sha, started, ended, ran, rc, timed_out, ok, stages, deployed, by}`. `stages` are the run's stage lines in the order printed, `ran` says whether the command started (false when the slot wait ran out or `worktree_setup` failed), `rc` is null when the command did not end by itself, `by` names the process (`prog`, `pid`, `host`). Leave the file where it is.

### Stage lines

Print a line `devloop-stage: <text>` (at the start of the line) before each step. The board's live release row shows the last one as its step. A failed release's page says `last step: <text>` of the last such line, or `last step: (none printed)` when there is none, followed by the last 15 lines of the log. The page reads the stages from the ledger's last row, so it is right even after the next run replaced the log.

### Resuming (#89)

When the ledger's last row whose command started is the same sha, failed, printed at least one stage and did not print `deployed`, the next run of that sha gets `DEVLOOP_RELEASE_RESUME` = the last stage it printed (where it failed) and `DEVLOOP_RELEASE_DONE` = the stages it printed before that one, each once, comma separated (stage texts should not contain commas). Every rerun gets them alike: the rc 1 run once more at landing, `actl tickets release gN`, and the board's release option, since all go through the same `core/release.run`. devloop does not know what a stage means and skips nothing: the command decides, and only it can check that what an earlier stage left is still good (the build for `$DEVLOOP_RELEASE_SHA` is in `$DEVLOOP_RELEASE_DIR`, staging still runs that sha). A command that ignores the two variables runs every stage as before. The gate stays the command's: a step that must pass before prod (such as the release test) is the one a failed run stopped at, so it runs again.

```sh
done_stage() { case ",$DEVLOOP_RELEASE_DONE," in *",$1,"*) return 0;; esac; return 1; }
build="$DEVLOOP_RELEASE_DIR/build-$DEVLOOP_RELEASE_SHA.tar"
echo "devloop-stage: build"
if done_stage build && [ -f "$build" ]; then
  echo "build kept from the failed run"
else
  make build && cp out.tar "$build" || exit 1
fi
echo "devloop-stage: staging"
if done_stage staging && [ "$(curl -s https://staging.example/version)" = "$DEVLOOP_RELEASE_SHA" ]; then
  echo "staging already runs this sha"
else
  ./deploy staging "$build" || exit 86
fi
echo "devloop-stage: release-test"; ./release-test || exit 1
echo "devloop-stage: prod"; ./deploy prod "$build" || exit 86
echo "devloop-stage: deployed"
```

Print a stage's line also when you skip its work, as above: the ledger row of this run then still lists it, so a run after this one, should it fail too, can skip it again. Check what the stage left (as above), not only the variables.

### Exit codes

- `0 released`: the landed page is written.
- `1 a product check failed`: it failed before anything reached prod, so prod is untouched. At landing devloop has the opener open one fix ticket (none while such a ticket is still open) and then runs the release once more on the same sha.
- `86 the environment` is broken: one decision page, no fix ticket and no run more.
- Any other code and a timeout count as 86.

### Deployed

A release that changes prod prints `devloop-stage: deployed` (exactly that text after the mark) right after the step that changed prod succeeded and before any post-deploy verification. From then on any non-zero exit or a timeout means "deployed, post-deploy verification failed": no fix ticket, the release is not run again by devloop, and one decision page says prod has it. rc 1 therefore means prod untouched only when that line was not printed. A release that never prints it behaves as before.

### Running it again

devloop never rolls back. It runs a release again by itself only in the rc 1 case above. `actl tickets release gN` runs it once more by hand (`--again` after a success). `actl release pause` and `actl release resume` hold and resume releases.

### The checkout

The release runs in a checkout of the landing commit and should leave its tracked files as they are: a release that edits a tracked file, e.g. to carry a version number, builds from a tree that is not that commit, so a build stamped `<sha>-dirty` and a post-deploy "live commit equals HEAD" check can fail after deploying. Write such values to `$DEVLOOP_RELEASE_DIR` or pass them to the build instead. After the command devloop runs `git status --porcelain --untracked-files=no` in the checkout and names the files on the release page (at most 10, the full list in `<worktrees>/runs/release/<group>.checkout.json`); untracked files are not named. `actl doctor` does not check this ahead of time, because only running the release shows it.


### Staged release (`devloop.release_stages`, #48)

In the stable phase (the pool's phase record, else `devloop.phase`), `devloop.release_stages` set
replaces the one release command: a list of `{"name", "command", "check", "rollback"?}` (non-empty
strings, unique names; `rollback` may be left out or null), for example staging, then prod. The
stages run in order in the same throwaway checkout, with the same environment, release lock, ledger
and `devloop.release_timeout_seconds` deadline (for all stages together). For each stage devloop runs
its `command`, then its `check`, and writes `devloop-stage: stage <name>` to the release log once
both exited 0, so the ledger's `stages` and the resume variables name the stages that passed.

- A `check` that does not exit 0 runs that stage's `rollback` once (when it has one; it gets what is
  left of the deadline), and the release stops. Earlier stages are not rolled back.
- A `command` that does not exit 0 stops the release; no rollback runs.
- A stage still running at the deadline is stopped (its process group) and the release stops; no
  rollback runs.

Each of these is a failed release whose failure text starts with `release stage <name>: ...` (what
failed, its rc, and whether a rollback ran): one decision page says the release stopped at that
stage. It is never retried: no fix ticket and no run once more (that is only for an exit 1 of
`devloop.release`). `devloop.release` stays required: in explore and iterate, and with
`release_stages` null, it runs as before.

## Contracts

- **Pool**: every write is pull → change → commit → push; a rejected push re-reads and applies the
  change again. The pool is the only state; logs under `<worktrees>/runs/` are only logs.
- **A state change and its page are one commit** (`core.pool.page_in`): a ticket or group that
  becomes stuck (issuer stuck, branch missing, main kept moving or conflicting without a fixer, red
  after the last fix round or without a fixer, not landed without a regression, the manual check, a
  merged member's code missing from the branch), a
  group paused for its environment, a ready ticket leaving a closed open group, a landing held by the
  phase, and a release's outcome (ok, failed, lost) write their page in the same pool write, so no
  crash leaves the state without the page that tells of it. `devloop.notify` runs after that commit.
- **Pool reads are cached per HEAD** (#40): `Pool.snapshot()` takes the pool lock, syncs (with a remote: `git fetch` and `git reset --hard`) and returns a copy of the last parse while the pool repo's local HEAD sha has not moved; any commit (this process, another process on the same clone, or a fetched remote one) moves HEAD and the next read parses again. The controller calls `Pool.begin_tick()` at the start of each tick, so its read-only snapshots sync with the remote once per tick; writes (`Pool.update`) sync every time, and readers that never call `begin_tick()` (board, CLI) sync on every read as before. Measured 2026-11-29 on 4 cores with a synthetic pool of 550 tickets, 160 groups and 300 pages (10.5 MB of JSON): 0.059 s per cached call against 0.120 s uncached, 0.060 s of it reading the files. Rerun: `python3 -m unittest tests_devloop.test_pool_git.SnapshotCost` from the repo root (the numbers are printed on stderr).
- **Agents** get a prompt on stdin and write their hand-in to `$DEVLOOP_RESULT`; nothing else is read.
- **Exit codes**: 0 done · 1 stuck/red (recorded) · 2 refused or could not start · 3 needs the user
  (a page was written; under `--forever` an env or unmeasured result pauses the group instead of
  exit 3 and the controller keeps running other groups until `tickets.py rerun gN`; a group paused because its
  agent's prompt is too large (`paused.reason` `prompt`, D-147) waits for it also without `--forever`
  (U6), any other pause is restarted by the next run without `--forever`; a verified group
  whose main checkout will not fast-forward (local changes) stays verified with one decision page and is
  tried again every tick, and an issuer that cannot be spawned leaves its ticket ready with one env page
  (ref `controller`), instead of exit 3 / exit 2; a controller without `--forever` blocked by a project that
  is not runnable, D-146, ends with exit 3 once nothing it started runs) · 4 interrupted (left to be picked up again) · 86 environment (regression).
- **OS failures** (missing program, permission, disk full, broken JSON, git errors, timeouts) are
  caught in one place (`core/osx.py`, `core/gitx.py`) and end as a page or an exit code with one
  sentence, never a silent hang. Timed-out commands are stopped with their whole process group.
- **Release exit codes**: 0 released · 1 the product failed a check (at landing: one fix ticket from
  the opener, then one rerun on the same sha, issue #1) · 86 the environment (one decision page). Any
  other code and a timeout count as 86: one decision page, no ticket, no rerun. After the release printed
  `devloop-stage: deployed`, any failure (rc 1 included) is "deployed": no ticket, no rerun, one decision
  page saying prod has it. `tickets.py release gN`
  always runs once. Whole contract: the Release contract section.
- **Release record**: devloop writes it for every project on the commit main lands on: an empty
  commit with the same tree as the verified sha, made without a worktree
  (subject `devloop: release record for group <gid>`). Its message ends with two trailer lines, `Release: <UTC YYYYMMDD>-<gid>`
  (the release name) and `Tickets: <ids>` (the tickets this landing writes landed, comma-separated,
  `none` when empty). A verified sha that already carries a `Release:` trailer for this group (an
  interrupted landing) is landed as it is, so the record is not written twice. List releases with
  `git log --grep '^Release:'` or `git log --format='%(trailers:key=Release)'`. The project's
  `devloop.release` still runs after landing as before, with `DEVLOOP_RELEASE_SHA` naming that commit.
- **Release pause**: the pool file `release.json` (written only by `devloop/release_switch.py`, read by
  the controller inside a landing's own pool write) holds `paused` (`{id, at, by, reason}`, absent or
  null when not paused), `pauses` (the last pause id) and `history` (one row per `paused` or `resumed` event). A group
  that lands while paused gets `release` `held` instead of `pending`, `release_held: {pause, at}` and a
  `release held` event; its release is not run (nor the run once more after rc 1). One page per pause: only
  the first group held under a pause id gets a `landed` page. `tickets.py release gN` releases a held
  group once and keeps its `release_held`. `actl release resume` (`release_switch.py resume`) ends the
  pause: the newest candidate by git ancestry of `landed_sha` (every held group and every group of
  this pause released on purpose) stays `held` and the controller starts its release at its next tick
  (`release` `pending` with the job; its flaky fix is not run again); every other held group's release
  becomes `superseded` (`release_superseded: {by, at}`, a `release superseded` event) and never runs.
  A group that lands while not paused supersedes every held group the same way, so a held group is
  never released after a newer landing. The pause is read again in the write that records a release
  job: paused since the controller looked, the job is stopped and the release held the same way (a
  resumed one keeps its earlier flaky fix). A release queued behind another group's (`release_queued`)
  is held as soon as releases are paused, whether or not a release job still runs, its rc-1 run once
  more kept (`release_rerun`), so resume supersedes it like any other held group.
- **Release outcome owner**: only the collector of the job whose stamp is the group's `job` writes that
  release's outcome. When the group's job changed while the controller collected it (a `tickets
  release gN` run claimed it, for instance during the rc-1 fix ticket), the controller writes only the
  event `release outcome not recorded: the job was re-claimed`: no outcome, no page, no run once more;
  the claiming run writes its own.
- **A merged or landed ticket is frozen**: nobody revises or reopens it (`ticket_creator.py
  --revise` from any caller and `tickets.py ready` refuse with one line, D-089); overturning one takes a
  new ticket through `actl new --request "..."`, which may revert it. Cancelling a merged ticket
  alone is refused too (its commits are on its group's branch: cancel the group). A ticket whose
  code already reached its target while its 'merged' write was lost (`core/merged.py` `in_target`)
  is refused cancel and ready with the same sentences (`core/pool.py` `frozen_refusal`, one
  function for `tickets.py ready|cancel N` and every user answer); the issuer's stuck write on
  such a ticket writes 'merged' instead (D-126 re-review item 2). A worker's, verifier's or red
  check's revision (`apply_revised`) is refused the same way, and any revision (that one or a
  user's) is refused when it would make the ticket fail a check a new ticket passes (U9; a check
  the ticket already failed before the revision is not held against it): `REVISE FAILED`, nothing
  written.
- **A group lands only with its members' code** (#93): when an open group goes to pr (`close_open`)
  and again in `land()` before main moves, every merged member's `merged_sha` must be an ancestor of
  (or equal to) the branch head, there the sha being landed (`core/merged.py` `missing`; an unknown
  sha counts as missing). A ticket merged before `merged_sha` existed is checked by `in_target`
  (t/<N>'s head moved past its round's `branch_base` and is in the group's branch); one without that
  evidence blocks the group too. A miss makes the group stuck, with the event `merged code missing
  from <branch> at <sha12>: #B, ...` and one decision page with a line per ticket (`#<N> merged_sha
  <sha12>`, or `#<N> merged_sha none (...)`): main does not move and no ticket is written landed.
  Bring the commits back into the branch and `actl tickets ready gK` checks it again, or cancel the
  group. The check runs before any merge with main and the release record, so every merged_sha of a
  landed ticket is an ancestor of its landed_sha; explore's landing without a regression goes
  through the same `land()`.
- **Thrown-out cases** (`cases_wrong`): the opener drops t/<N>-cases (kept under
  `refs/devloop/dropped/t<N>-cases-thrown-<n>`) only while it holds the ticket's issuer lock, so no
  issuer starts between the revision and the drop (F-03). A user answer takes the lock before its
  ready write and fails (`REVISE FAILED`, exit 1, nothing written) when an issuer still holds it;
  another revision leaves the drop to the issuer when the ticket is running or its lock is held
  (the issuer drops them once its agents stopped or at its next round start).
- **Pages**: a decision or env page may carry `question` (one line, at most 200 characters),
  `options` and `recommendation` (one line, the reason for the recommendation), all three or none
  (`core/pages.py`). Each option is `{action, note, consequence}`; there are 2-4 of them, or exactly
  one when it is `ack`, and the recommended one is first. Actions: revise, retry, cancel (a ticket), approve (a ticket; a hard_block stop only, answered in the main session),
  group-ready, group-cancel, rerun, release (a group), ack (any page); each maps to one answer
  command that inbox prints. `Pool.report` fits the set when the page is written (`pages.fit`):
  `question`, `recommendation` and each `consequence` are clipped to one line of 200 characters;
  a set still bad (an unknown action, an action for the other kind of subject, a wrong count, a
  missing key) keeps its valid options and gets the subject kind's defaults added, up to 4 - a
  ticket's revise, retry, cancel; a group's group-ready, group-cancel (rerun, group-cancel on an env
  page; release, ack once it is landed); one ack for anything else - with `<ref>: what now?` and
  `the first option` where the question or recommendation is unusable, and the text gets a last
  line `(options repaired: <the first problem>)`. A decision page about a ticket or group also
  records `subject_waits`, what its subject waited on a person for when the page was written
  (`pages.subject_waits`: a ticket's stuck, parked, approval, no group; a group's stuck, paused,
  merge_wait, manual_wait, release failed).
- **Pages close with their subject**: an unread decision or env page whose `ref` is a ticket or group
  is acked (`acked_at`, `acked_by`, no event) in the same pool write that handles that subject; the
  `--page` page is acked by `--by` (required) and records `answer` {action, why, by} (`core.pool.ack_in`,
  the one ack function). A question of the main session (`asked_by: main`) is never closed this way. `tickets.py ready N|gN` acks as `tickets ready`,
  `approve N` as `tickets approve` (the `--page` page as `--by`),
  `cancel N|gN` as `tickets cancel` (with each member ticket it cancels), `rerun gN` as `tickets rerun`,
  `release gN` as `tickets release` (pages that existed when it started); `ticket_creator.py --revise N
  --from user|main --decision retry|cancel`, and `revise` ending ready or escalated, as `new --revise`
  (pages that existed when it started; its own question stays unread). The controller acks as
  `superseded` when it dispatches a ready ticket (the ticket's pages), starts a regression or fixer
  job for a group (the group's pages), lands a group (the group's and each landed ticket's pages that
  existed when the landing began; its push-failed and release pages stay unread), and sets a group
  cancelled (the group's pages). Created, landed, cancelled and idle pages are never acked this way.
- **Pages close when their subject moved on** (T-e): every controller tick sweeps the inbox
  (`Pool.close_answered`, rule `pages.answered`) and acks, as `moved on` with the reason in its
  `closed_note`, each unread decision page that was answered some other way: a page whose
  `subject_waits` was not empty and whose ticket or group now waits on nothing, with an event since
  the page (the note names the last one); and an opener page (ref `request`) once a ticket with its
  `request_id` was opened after it. A page for the main session (`audience: main`), a question of the
  main session (`asked_by: main`), a page without
  `subject_waits` (written before this rule, or while its subject waited on nobody, such as a
  push-failed page on a landed group) and a page whose subject still waits (a failed release, a
  manual check, a hard_block stop, stuck again) are never closed by the sweep.
- **Finished subjects** (`pages.subject_finished`, F-10): a page's ticket(s) or group are finished
  when all are landed or cancelled, except a landed group whose release failed. Reminders skip a
  finished subject's pages, `actl doctor` warns about them, and the dashboard leaves them out; a
  failed release keeps being reminded and is not a doctor warning. A question of the main session
  (`asked_by: main`) never has a finished subject: it stays reminded, counted and shown until answered.
- **Questions from the main session** (#92): `tickets.py ask` writes a `decision` page with
  `asked_by: "main"`, `ask_question`, `ask_default` (the suggestion the work goes on with when nobody
  answers) and, for a free-text `--ref`, `about` (ref `ask`). It never blocks: no step waits for it.
  It shows on 要你判 as an ask card with 照建議 (`accept`) and 改成 (`change`) (see Dashboard; elsewhere
  the board's 知道了 is `accept`), is pushed and reminded, and
  closes only by an answer: `ack P --by NAME` (accept) or `--answer TEXT` (change); no
  `close_pages`, moved-on sweep, `ack --all` or finished subject closes it. `tickets.py wait` does not
  return for it. In the same write as the answer, `ack_in` writes one page for the main session: kind
  `decision`, ref `answer`, `audience: main`, `answers` (the question's page), `asked_ref` (its ref),
  `ask_question`, `ask_default`, `answer` (as on the question) and `subject_finished` (whether the
  asked ticket or group was already landed or cancelled when it was answered, so a late answer that
  differs can be routed as a change), plus `about` when the question had one; `wait` returns for it.
  A `change` answer is a change to the work (the owner's rule, D-152: 「不擋只顯示 如果我沒有回 就照建議跑下去
  我完成以後才回的話 就當作改動改掉」, #242): routed by the asked subject's state at the answer, a `ready` or
  `stuck` ticket gets a user revise, any other ticket (a running one included, so no run stops) or a
  group gets a new request with origin `{"kind": "answer", "page": P}`, and free text or an id the
  pool does not hold opens nothing (the answer page tells the main session to turn it into a request
  with `actl new --request`). The text is built by code in a fixed form (question, default, answer,
  subject). An answer from the board (`--via web`) goes through ticket_creator's own web guard; a
  rejected text opens nothing and the answer page names the rejected page. For a revise or request
  the ack's write writes no answer page: ticket_creator runs after that write, and the answer page,
  with `follow_up` and the outcome as its last line, is written by one later write once it exits, so
  `wait` wakes on a page that already names the outcome; route none keeps the single write.
- **Page answers** (#92): every page acked by a person carries `acked_by` and `answer`
  {`action`, `why`, `by`}: `ack` (ordinary page), `accept`/`change` (a question), `ready`, `cancel`,
  `rerun`, `release`, `approve`, the opener decisions `retry`/`cancel`/`revise`, and `request` (an
  opener page answered with a new request). Closures by the loop (`close_pages`, the moved-on sweep,
  env pages, login-ok) record no `answer`.
- **Main-session pages on the dashboard** (F-15): a page with `audience: main` is shown (要你判 and
  the inbox list) without any answer or 知道了 form, `POST act` with `ack` on it is refused (400),
  and `tickets.py ack --via web` (what the board runs) refuses it; `actl tickets ack P` in the main
  session acks it. One web job per page (U4): while the board's job answering page P has not
  ended, another `POST request` or `POST act` for P starts nothing and shows the first job's card.

## Tests

All loop tests run with `python3 -m unittest discover -s tests_devloop -t tests_devloop`; one area
runs with `python3 -m unittest tests_devloop.test_<area>` from the repo root — a throwaway project,
pool, fake agents and fake tests behind the real test interface; about 730 seconds in one process
(measured 2026-11-21); `full` runs one process per file. Shared fixtures live in
`tests_devloop/loop_harness.py`. A ticket's cases go in its area's file or a new
`tests_devloop/test_<area>.py`; a test file never imports another test file and never subclasses a test
class from another file (inheriting a test class re-runs its cases).
