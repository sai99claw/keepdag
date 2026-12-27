# Changelog

All notable changes to KeepDAG are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). How a release is cut:
[docs/RELEASING.md](docs/RELEASING.md).

## [Unreleased]

### Added

- The feedback of a red test run says why each test failed (the first lines of its message and its last) and
  where the full output is; before, a row without an excerpt gave only its id (#113).
- The tests run before a merge no longer include an older ticket's recorded case id that names a file its cases have
  left; the cases run under the id they have now (#114).
- Reading a pool that has no remote no longer adds a line to its git reflog; on a busy pool that file grew to 180 MB.
- `devloop.issuer_timeout_seconds` no longer stops a round whose agents are done: its tests and its merge run to
  their end, each under its own limit; only a red result stops the ticket (#115).
- A ticket whose tests had to run again because others merged first keeps the merge turn from the second time on, so
  it cannot be overtaken again and again (#115).
- `actl tickets wait` goes on after a failed read of the pool, and ends only when 15 minutes pass without a good
  one (#116).
- The fixer's prompt names an updated test's acceptance item by its number instead of repeating its text: with 28
  tickets the list was 353 KB, which took the prompt over `devloop.prompt_max_bytes`; it is now 195 KB with the same content.
- `actl tickets ready gN --note` on a fixer's decision starts the next fix round at once while the branch is still at
  the sha the red regression measured; before, the full regression ran again first, sure to be red (#117).
- The reason in a red run's feedback is the whole message when it fits; a longer one drops lines of brackets first, so
  the values that differ in a Node assertion diff stay (#118).
- On macOS the display is woken and kept on during a regression and any other heavy test run of a project that names
  `devloop.heavy_tests`: with the display off, headless Chromium draws at 10-20 frames a second and browser tests go red (#119).
- Memory learns from what agents do not report: every run's cost row counts its failed commands, and the
  consolidator sees those that many runs share.
- Claude agents run their shell commands in `/bin/bash`: in zsh, the macOS default, an unquoted
  `grep --include=*.py` is an error, and the search silently found nothing.
- `run_tests.py` given heavy and light tests together runs the light ones at once when no test place is free; before,
  all of them waited for a place and often none ran.
- A ticket that waits for its merge turn never merges without it, and a ticket revised during that wait goes into
  a new round instead of being merged as it was.
- `actl tickets ready gN --page P` refuses the test grants of a page that was answered before, a grant given again counts
  as a ruling, and a damaged report no longer stops the command.
- The reason of a red test keeps an empty expected value (`- []`), and `actl tickets wait` counts failed reads
  from the first one.
- `devloop.max_test_runs` caps the test runs on the machine across projects, those inside an agent's
  slot included (null = one per 8 GiB of memory; applies when `machine_slots` is set). `run_tests.py`
  waits up to 300 s for a place before it says machine busy.
- `devloop.heavy_tests` names the tests that start a browser or an emulator: with it set, only a run with one of
  them, or of more than 20 ids, counts for `max_test_runs`, and short runs no longer wait behind long ones (#108).
- Runs that wait for a `max_test_runs` place get it in the order in which they began to wait, a ticket that only has
  to merge first; the wait is in the ticket's history and on the board (#112). An agent's `run_tests.py` keeps its
  position over calls, and a round is free when the worker could not run the unit tests that are red (#111).
- What a finished test run or agent run left behind (a browser, a driver, an emulator, in any session)
  is stopped, a search left in the background included. Gradle, Kotlin and adb daemons are shared by later runs and stay.
- macOS: a regression or release that outlived a controller restart is no longer declared dead when the system
  clock was adjusted meanwhile; the boot is told by `kern.bootsessionuuid`, not `kern.boottime` (#104).
- A ticket that takes in another ticket's merge right before its own runs its cases and unit tests again,
  no longer the affected and selected runs too: the group regression covers those (D-164).
- A `main` that moved only in `devloop.no_reverify_paths` is merged into an open group at once, with no merge job
  and no tests, and a ticket that takes in such a move does not run its tests again (#106).
- Dashboard: the ticket graph fits the page (at most four tickets in a row; a line to another group's ticket shows
  while the pointer is on either ticket, a stuck one always). 要你判 holds only what needs the user: the main
  session's questions, sign-ins and payments, `hard_block` stops, groups waiting for a look and the user's own
  requests; the rest is folded under 主線在處理的 and not counted. The host tab has scales, units, a readout under
  the pointer and CPU usage (new sample field `cpu_percent`). `actl board serve` restarts itself on new KeepDAG code.
- Answering a stuck ticket with a revision says which fields really changed and which the opener could not set
  (`cases`, for one); a revision that could change nothing at all is refused instead of running the ticket again (#102).
- Each test run of an agent keeps the git tree id of the content it ran on (`tree.json` next to its result), so that
  repeated runs of the same content can be counted (#105).
- The opener of a flaky case's fix ticket runs beside the controller. Until now a landing with a flaky case stopped
  landing, merging and dispatching until that ticket was written, for minutes; the page now says `being opened now`
  and is filled in when the opener ends.
- A group whose branch differs from the commit its regression was green on only in `devloop.no_reverify_paths` lands
  without another regression, also when main conflicted there and the merge was resolved by the fixer or by hand.
- The dashboard names the test runs a regression or release waits for when it waits for the whole machine (#110).
- The fixer, the merger, merge gates and a regression that is not exclusive get the next free machine slot and test
  place before other agents and tests. A fixer that held up a whole chain waited over 20 minutes while later tickets took
  every slot that came free.
- With `devloop.aggressive_parallel`, a ticket of a later group is merged only once its integration branch holds the
  main an earlier group landed: it waits for that merge, takes it in and runs its tests again. When main conflicts, the
  merge step starts at once instead of after the whole group. `actl doctor` lists what does not hold main yet (#109).
- In a project without `tests.select`, an old test the verifier updated is run by the ids its hand-in names; with none
  the ticket stops with an `env` page naming the setting, instead of using up its rounds (#107).
- Controllers and the dashboard no longer restart for a KeepDAG commit that changed only documents or tests: a
  controller dispatches nothing until its running jobs have ended, and 6 of 38 such waits on one project were for nothing.
- The dashboard starts no second read of a view while the first has not returned. An open page reloads every 30 s;
  with a macOS permission window left unanswered each reload added a hung read, until the system's sandbox service
  was full and the desktop session ended.
- An agent run in a folder an earlier run used writes a log of its own: the earlier run's "no credit" was read as
  this command's error, which parked the wrong account and paged about it.
- The opener settles the design before it writes tickets: it walks every open decision, looks facts up itself and
  asks the user in rounds, all questions that can be answered now at once, each with its recommended answer
  (adapted from the `grilling` skill in [mattpocock/skills](https://github.com/mattpocock/skills), MIT). An answer
  now reaches the opener with the original request and every earlier question; it used to see the answer alone (D-165).
- Claude agents may not search the whole machine or home folder (`grep -r ... /`, `find ~`): such a search
  runs for hours, and on macOS each protected folder it meets opens a permission request. Every agent's
  prompt says so too (Codex and agy have no such hook), and the memory consolidator is told the full
  path of its file, which it had been searching the disk for.
- Issuer affected run (L6b): files holding a recorded acceptance case of another ticket are taken
  before the `devloop.affected_tests` cap and do not count against it; the basenames of the non-test
  files the branch changed are grep tokens too (still dropped when more than 20 test files name them).
- Fix round contract (cluster A): the fixer may rewrite a landed (non-member) ticket's acceptance case
  under a member's acceptance item quoted word for word in `test_updates`, per case mark (Q1); `tickets
  ready gN --allow-test PATH[::Case]` grants more; a decision/blocked hand-in keeps the round's clean
  commits and drops only refused ones (#86, Q4); a decision naming `blocked_tests` (or a group-ready note
  naming a test) gets code-built options whose first grants those tests (#85); a round is marked only once
  its agent's command started (F-06); a round that kept nothing starts the next from the same report
  without a regression (exit 9, F-16); a merger's `rejected` gets the user's injection page (F-12); resets
  to a round's start refuse when the branch moved elsewhere (F-02); `tickets ready gN` records a main
  session's change of int/gN since the page.

- `actl test select --changed FILE...|--since SHA` and `actl test run --changed ...|--since SHA`: the
  ids the gates select for the changed files (also uncommitted ones, from a fix-gN worktree), run
  through `tests.run` with `KEEPDAG_TEST_OUT` set by the command (R6).
- `actl tickets list` shows a running regression per group ("regression: full, since HH:MM").
- `actl doctor` warns about files that still read an `AC_*` variable and about the old
  `~/.agent-control` folder; a missing `result.json` names `AC_TEST_OUT` when the adapter reads it (#80).
- `tests.helpers` (paths or globs) lists the project's test helper files at the end of every agent's
  code map with their public functions, classes and methods, signatures and first docstring lines,
  also inside a test root; capped at 40 entries per file and 12000 characters in all (#72).
- `tests.guide` (a file in the repository) is given to the verifier and the worker as the prompt
  section "How tests are written in this project", cut at 8000 characters; `actl doctor` checks
  both keys (#72).
- The opener's rule is now one ticket = one thing the user can see: changes of one request that touch
  the same screen and can be verified together go in one ticket (#73).
- `devloop.max_tickets_per_request` (default 10, null = off): a hand-in that opens more tickets must
  carry `split_reason`; without it the hand-in is refused once with that feedback, and the created page
  shows the reason (#73).
- Every ticket the opener writes records `request_id`, also set on that request's opener pages (#73).
- Every agent run's cost row records `turns`, `peak_context_tokens` and `top_tool_results` (claude:
  from its result line and session transcript; codex: tool results only; null when not recorded)
  (#73, #71 item 4).
- `actl tickets usage [--days N] [--top N] [--json]`, `api/usage`'s `breakdown` and the Token tab's
  依需求 / 每次執行的輪數與 context tables: tokens per request, per landed ticket and per role, turns
  and peak context per run, the largest tool results (#73).
- Claude agents can no longer pull a whole large file into their context (#71): devloop puts a
  PreToolUse hook (`devloop/hooks/large_read.py`) in each claude run's `--settings` that denies a
  `Read` without offset/limit, or a bare `cat`, of a file over `devloop.large_read_bytes` (default
  20000; null or 0 = off), telling the agent to read a `grep -n` range or ask a helper subagent (the
  run's delegate line). The command's own settings and hooks are kept. Denials are logged to
  `agent-<n>.hook.jsonl` in the run dir; calls inside subagents are not checked.
- Agent output cap `devloop.bash_max_output` (default 15000; null or 0 = off, #71): claude agents
  start with `BASH_MAX_OUTPUT_LENGTH`, codex agents with `-c tool_output_token_limit=<value // 4>`;
  agy has no equivalent. `actl doctor` prints what each CLI gets.
- `actl tickets ready gN` takes a `fixing` group (or a `pr` group waiting to start a fix round) whose
  integration branch moved past the sha its fix round was measured on while no fixer agent runs:
  the round ends uncounted and the group goes back to the regression (#69).
- Where test settings are read from (#76): `docs/CONFIG.md` classifies the `tests.*` keys as operational
  (time limits, stop grace, parallelism, stall and fail-fast limits, `devloop.*`) or descriptive, and
  states that all of them come from the main checkout's `board/config.json`, not the branch under
  test. A test command's log gets one `testiface: the project's board/config.json ... is in force` line
  when the tree under test carries other operational values; `actl doctor` prints one info row per
  open group whose integration branch's `board/config.json` differs from main's in such a key.
- After a free `unfinished` round the issuer's case and unit runs resume: the ids that passed in it
  are carried over (with the round and sha they passed at) unless a file changed since then covers
  them (the project's `select`, or the affected tests' token match), and only the rest run; the
  verdict still covers the whole selection, and a `tests carried over` event and the round_log /
  `merged` record say what came from where. The group regression is never resumed (#77).
- `devloop.max_unfinished_rounds` (default 2, null = off): the same test limit cutting a case or unit
  run that many rounds in a row stops the ticket (timeout) with one decision page giving each run's
  time and progress, their total and a suggested `tests.timeout_seconds.run`, instead of looping to
  the round cap (#77).
- `devloop.login_reprobe_seconds` (default 60; null = off, #79): a run whose CLI says its login
  failed waits that long and re-probes once: `devloop.availability`, run uncached, when a row names
  the account (`"usable": true, "state": "ok"` makes the failure transient), else the same command
  runs once more. A transient failure is not parked or paged and the command runs again; a second
  login failure parks and pages, the page saying so. `actl doctor` prints one row naming the
  method (probe or retry) per chain command, or that it is off.
- Merge gate by the tickets' own tests (#74): a merge of main into an integration branch reaches the
  regression only after every merged ticket of the group has its acceptance cases (`cases.run`) and
  the unit ids its issuer's last gate ran (new ticket field `unit_ids`) pass on the merged result.
  A red that was already red on the group head before the merge is reported and not counted (#64's
  reading). A failing merge goes back to the merger once with the failing tickets and tests as
  feedback; a second failure pages the main session with the tickets, the tests and the kept ref.
  The merger's own edits that hit `hard_block` page the main session.
- `devloop.merge_tests_clean` (default true): a merge git makes cleanly is gated by the same tests;
  one that fails them goes to the merger. Such a merge in a fix round is not counted (auto_fixer
  exit 7).
- With `devloop.groups_in_parallel` false, main is merged into a group's integration branch before
  its first ticket starts (#75), as a group job of kind `merge` (`auto_fixer --merge-main SHA`); a
  merge that paged holds the group's tickets until `actl tickets ready gN [--note ...]`.
- `devloop.prompt_limits` (default `{}`; built in: agy 122880 bytes): the largest prompt a command
  takes, by account id, program or CLI (#82). For every role, a command whose prompt is larger is
  not started and the chain falls through (`fell_back_from` outcome `prompt too large`, with the
  bytes and the limit); when no command can take it, the run ends with a problem naming the size and
  each limit.
- `actl doctor` prints the chain of groups in the order the controller uses, and, with
  `devloop.groups_in_parallel` false, why a finished group (pr or fixing) waits for an open one:
  a warning naming the `group_after` edge when one is on the way (with the `actl dag after ...
  --drop` that lets it go first), an info row naming the ticket dependencies otherwise (#81).
- `actl dag chain` prints the chain of groups and its gaps (neighbours no edge links); `actl dag
  chain --set gA,gB,... --reason R` rewrites the whole chain as `group_after` edges, refused unless it
  lists every group not landed or cancelled, while the controller runs or a group has a job, and
  when it contradicts a ticket dependency (named) (D-144). `actl doctor`'s chain row is now
  `chain: ...` with a warning for gaps (and the `--set` that fixes them) and for a cycle; the #81
  rows about why a finished group waits are gone.
- `devloop.prompt_max_bytes` (default 307200, null = off; D-147): a prompt of any role over this
  many bytes is abnormal. It is measured once, before the run's first command starts; no agent
  starts, the round is not counted, nothing is retried, and the main session gets one decision page
  (audience `main`) naming the role, the ticket or group, the size, the threshold, the five largest
  `## ` sections of the prompt with their sizes, the prompt file and what to do. `actl doctor`
  prints the value.
- The runnable-state check (D-146, `devloop/core/runnable.py`), one check shared by `actl doctor` and
  the controller: R1 the group chain has no cycle and no gap; R2 with `devloop.aggressive_parallel`
  false the started groups come first in the chain (this also catches switching back from aggressive
  parallel); R3 a group with running or merged tickets has its `int/gN` branch. While a violation
  holds the controller starts no ticket, regression or fix round (running work finishes), writes one
  `env` page for the main session (ref `runnable`) per distinct set of violations with each fix,
  closes it and resumes by itself once repaired; a run without `--forever` ends with exit 3.
  `actl doctor` shows each violation as an error row with its repair (exit 1) and warns about an
  unstarted group's stale branch, pages about finished tickets or groups, ready tickets with no open
  group and running work whose process is gone. devloop/README.md has a new section "Repairing a
  project" with the main session's checklist.

### Fixed
- Release ownership (cluster B): a collected release job whose stamp is no longer the group's job (a
  `tickets release` run claimed the group, e.g. while the rc-1 fix ticket was opened) writes only a
  `release outcome not recorded: the job was re-claimed` event: no outcome, no page, no rerun (F-01). A
  release about to start when releases were paused after the caller's look is held under that pause
  instead (its job is stopped), and a queued release is held at once while paused, keeping its rerun, so
  `actl release resume` supersedes it like any other held group (F-07).
- Issuer hand-in and accounting (cluster F, L6): the ticket's cases run before the reviewer, and the
  reviewer runs only on green (D-148 item 5); a blocked worker's stop keeps a finished verifier's cases
  that pass the red check, so a retry starts no verifier (F-18b); every stuck write keeps the round's
  cost rows (U5); a login hand-off writes no `#N was handed off` env page when this project already has
  the unread `login-<key>` page (F-13); the handoff check reads the ticket through `pool.peek` (U1); a
  worker's `tests_changed` is recorded as one `worker changed existing tests` event (F-14b).
- Group transitions (cluster C): an open group's `merge_wait` no longer holds it once no ready member can
  start; closing it drops the mark and closes its page (F-04). The runnable check (D-146) runs once per
  tick before ended jobs are read: a green regression collected while blocked stops at verified, a red
  one leaves `fix_retry`, and no queued or held release and no memory keeper starts (F-09). `tickets
  cancel gN` takes a paused pr group with no job, as its page offers (F-05). A group paused for a too
  large prompt waits for `tickets rerun gN` also without `--forever` (U6).
- Ticket worktrees (cluster E): the opener drops a thrown-out t/<N>-cases only while it holds the
  ticket's issuer lock, so an issuer started in between keeps its verifier's cases (F-03);
  `ticketlock.take` / `take_keeper` try for about a second before giving up, `held()` still tries
  once (U2); a revision is refused when the ticket's code is already in its target or when it would
  break a new ticket's check (U9); the reviser prompt says the three page keys go together, 200
  characters a line (F-14a). The opener's check refuses a ticket whose acceptance changes a quoted
  value while a test file that contains the old value is in neither `updates_tests` nor the new
  `updates_tests_declined` (one retry with the file list).
- Memory keeper (cluster G): a too-large or cost-less `consolidator_peer` / second-pass run no longer crashes `discuss()` (exit 6, one decision page, `memory.due` backs off, F-08); the merger is a memory reader with its own prompt and `consolidator_peer.md` is no longer a reader prompt (F-11); the discussion file shows an unchanged draft once (F-19c).
- Test determinism (#47): a ticket's round-start commit no longer goes stuck on a ref lock a stopped
  worker's `git commit` left (`refs/heads/t/<N>.lock`, measured 1 in 300 stops): `abort_in_progress`
  also clears the worktree's `HEAD.lock` and its branch's lock. A git failure on an existing lock file
  now names the lock and the git processes running in that folder or repository, also for a failed
  round-start replay, which gave only git's last line.
- Page lifecycle (cluster D): a page's question, recommendation and consequences longer than 200
  characters are clipped instead of dropping every option, and a structurally bad option set keeps
  its valid options plus the subject kind's default commands (`(options repaired: …)`, T-d); each
  controller tick closes, as `moved on`, a decision page whose ticket or group no longer waits on a
  person or an opener page once a ticket was opened from its request (T-e); a landed group whose
  release failed keeps its reminders and is no doctor warning (F-10); the dashboard shows
  main-session pages without an ack form and refuses a web ack of one (F-15); one board job runs
  per page (U4).
- The affected-tests run before a merge (#58) now runs the recorded case ids of another ticket
  whose acceptance-case file names what the ticket changed; before, a project `select` that maps a
  case file only to its guard modules let such a stale case through to the group regression (T-c).
- A login failure is only paged after one real minimal agent call (`reply with just: ok`, same
  command and environment, one per account per 5 minutes) also fails; an availability row with
  `"usable": true` and no `"state": "ok"` used to park the account at once (T-h). The page names
  the call's command line and output tail.
- The "`~/.agent-control` is not read any more" warning is printed once, not by every `actl` call (T-j).
- macOS test and platform fixes: `devloop/core/osx.py` (`boot_id`, `group_members`) and
  `devloop/core/host.py` fall back to `/usr/sbin/sysctl` and `/bin/ps` when not on `PATH` (e.g.
  under launchd or narrowed test `PATH`s), `osx.proc_started` / `osx.proc_argv` replace Linux-only
  `/proc` reads in `test_live`, `test_release`, and `test_machine`, and `test_project_config`
  compares `os.path.realpath` paths and builds an isolated `PATH` without Homebrew `codex`.
- Process-group stopping and shard deadline timing on macOS: `scripts/testiface.py:signal_group`
  treats `EPERM` from `os.killpg` on Darwin as a dead/zombie group (matching `ESRCH`);
  `scripts/adapter-unittest.py:wait_child` clamps its poll sleep to the remaining deadline so it
  does not overshoot by 0.5 s; `tests_devloop/test_regression_fixer.py` `T147Acceptance` falls
  back to `ps` when `/proc` is absent.
- `scripts/testiface.py`: treat `PermissionError` (`EPERM`) from `os.killpg` on a dying/empty process group as `ESRCH` in `signal_group`, matching macOS XNU behavior so timed-out runs exit `2` (`UNMEASURED`) with timeout details instead of crashing `1`; stabilized `test_agents_quota` / `test_machine` timeout-margin tests for macOS parallel runs.
- Answering opener `request` pages (#84 items 1, 2, 3, 4, 12): `actl new --request --page P`
  validates and acks `P` on outcome; opener `decision` pages record `cause` so the board shows
  specific text and renders an inline answer form only for genuine questions; `POST /request`
  accepts `page` and redirects to `tab=decide` when answering a page or `tab=tickets` otherwise;
  `_due_reminders()` stops reminding `request` pages once tickets open or a newer page for the
  same `request_id` exists.
- Board waiting counts, inbox unread list, and card forms (#84 items 5–10): `act_problem("ack", ...)`
  accepts `/` in subject and page while rejecting `..` and leading `/` paths; `metrics()["waiting"]`
  counts only unread user-addressed `decision`/`env` pages with unfinished subjects; the 票 tab's
  收件匣未讀 hides finished `created`/`landed` pages, prints each page name, and adds per-page
  知道了 buttons; ack-only cards omit the words textarea; `waiting_cards()` skips pages whose
  ticket or group is `landed`/`cancelled`; and `audience == "main"` pages are read-only, excluded
  from the user's waiting count, and do not make 要你判 the default tab.
- Board and fixer fixes (#84 items 11, 13, 14):
  - Sequential-group ready tickets in the DAG and 進行中 tabs now check `chain.start_wait` when
    `devloop.aggressive_parallel` is false and show the earlier group they wait for (`等 gK 落地`)
    instead of 待派 / 下一輪派出 (item 11).
  - Web `--note` entries rejected by the web guard in `auto_fixer` (`fix` and `merge_main`) are
    marked `rejected` on the group so later fixer/merger runs skip them; `devloop/prompts/fixer.md`
    and `merger.md` now list `rejected` in their hand-in formats (item 13).
  - Board `票` table shows `group` in the 整合分支 column, `last_acts` is keyed by `(subject, page)`
    so old actions do not show under new pages of the same subject, and `render_decide_tab` shows
    an "already sent, applying" notice on the card matching `?sent=` after `POST /act` redirects
    (item 14).
- One fixer per group (#70): auto_fixer holds `locks/fixer-<gid>.lock`; the controller adopts a fixer
  that holds it whatever its job stamp says and starts no regression or fixer beside it; each fixer
  carries the claim of its group job and steps aside (exit 5, no agent) once its round is no longer
  current, checked before the agent starts, while it waits for quota and after the wait.
- A fix round whose fixer ended during its quota or login wait (a restart, SIGTERM) with the branch
  unchanged is not counted against `devloop.max_rounds`; the same round starts again (#68).
- A fixer whose branch moved past the sha its regression measured (the main session committed a fix)
  starts no agent and the group is verified again, also when the branch moves during a quota wait
  (#69).
- A quota sleep ends early when a command of the chain that was parked as it began becomes usable
  (e.g. after `actl tickets login-ok`), instead of waiting for the reset of the one it picked (#69).
- The issuer names the time limit testiface enforced on a test run as the main checkout's
  `tests.timeout_seconds.<command>` reads now, not the value it read at its own start: a limit raised
  on main while an issuer runs is the one its unfinished-run check and feedback use (#76).
- The test runs of a free `unfinished` round that a test limit cut no longer use up
  `devloop.issuer_timeout_seconds`, as slot and quota waits do not; an agent the issuer's time left
  cut, and the issuer's own timeout, now say where the issuer's time went (agent runs per role, the
  issuer's test runs, other work, the free test runs not counted) instead of reading as a slow
  worker (#78).
- Login and credit env pages close by themselves once the account works again (#79): a run that
  writes a hand-in acks its command's open `login-`, `credit-` and `human-` pages (also those of its
  program's basename, such as `credit-claude` from before account ids) with a `closed_note` saying
  why, unless a cooldown record still parks that name; the availability probe does the same for the
  records it drops. A run with no such page open writes nothing to the pool.
- `actl tickets login-ok <name>` on a name that waits for no login or credit closes its stale
  `login-`, `credit-` and `human-` pages and says so, instead of only answering "not waiting" (#79).
- A correct merge that followed the main session's ruling was refused when the ruling's edit lay
  outside the conflict hunks (a renumbered migration, a bumped version), so `actl tickets ready gN
  --note` could not succeed (#74). D-132's line audit is now recorded on the merge's event as
  findings only; the merge stands on a real two-parent merge commit with no conflict markers and on
  the tickets' own tests.
- The merger prompt listed every test id of every ticket's gate (2,666 ids, 945 KB in one project),
  so agy refused it and both merge attempts were used up in seconds (#82). The prompt now names each
  ticket's tests in short (ids collapsed to their module, file or class, with counts; the section is
  capped at 6000 characters) and points to `ticket-tests.json` in the merge's run dir, which holds
  the full lists the gate runs. An adapter that refuses a prompt for its size before its agent starts
  is no longer the agent's failure: the chain falls through, nothing is parked; a merger chain none of
  whose commands can take the prompt pages the main session at once, without a second attempt.
- With `devloop.groups_in_parallel` false, a group whose tickets are all merged no longer waits
  behind open groups created before it that have not been built (#81): the chain places a group
  with merged work to verify or land (pr, fixing, verified, stuck with a merged ticket), when every
  group it waits for has too, before the open groups, in the order the groups left open (a new group
  field `queued`, set when a group first goes to pr, fixing or verified), so it takes
  its regression and lands before the next open group starts. Ticket dependencies and
  `actl dag after` edges still order whatever they link. With groups in parallel the order is
  unchanged (creation order).
- The chain of groups is decided by edges only (D-144, D-146): every new group gets a `group_after`
  edge to the chain's tail when it is made (the opener's new groups in the order of their tickets'
  dependencies, `actl dag move N --to new`, a ticket back to ready, adoption), and a `group_after`
  edge passes through a landed or cancelled group, so cancelling a group in the middle no longer
  breaks the chain. The creation time only breaks ties no edge decides. #81's finished-groups-first
  order (D-143) and the group field `queued` are removed (an existing `queued` is ignored). `actl dag
  after` on a group with its regression running or verified now takes an edge that leaves the
  chain's order as it is.
- A prompt no command of a role's chain can take (`too_large`, #82) is no longer a counted round or
  a failure for any role but the merger (D-147, replacing D-142 item 4). It is handled like a prompt
  over `devloop.prompt_max_bytes`: worker, verifier, reviewer: the ticket is stuck (reason `prompt`)
  with its round not counted and a page for the main session; a reviewer's keeps the worker's work,
  so a retry of the unchanged ticket runs only the reviewer. Fixer and merger in a fix round:
  auto_fixer exits 8, the round is not counted, no regression starts, the group is paused until
  `actl tickets rerun gN`. Opener and revising opener: exit 1, one stderr line, no second attempt;
  an issuer whose revision hit it leaves the ticket stuck without a second page. Consolidator:
  memory_keeper exits 6, the lessons stay, the attempt is not recorded as a failure.
- `devloop.groups_in_parallel` is renamed `devloop.aggressive_parallel` and its default is now
  `false` (D-145): a group's tickets start only after the group before it in the chain finished, its
  regression passed and it landed; `true` lets later groups start early (regression and landing
  still follow the chain). The old name is still read when the new key is absent, `actl doctor`
  warns to rename it, and both set with different values is a config error. `api/status` reports
  `aggressive_parallel` instead of `groups_in_parallel`. A project that set neither key now runs
  its groups one after another.
- `actl dag chain --set` no longer refuses because of a group job whose process ended while the
  controller was stopped (#83): a job whose stamp is provably dead (this host, another boot or a
  pid that no longer lives), whose group's fixer lock is free (fixer and merge jobs) and that left
  no live record in `runs/live` does not block a chain that keeps the same groups before its group.
  The job stays on the group for the controller to collect. A chain that changes the groups before
  it is refused with the way out (keep them, or let a controller collect the job first); a running
  job's refusal now says to wait until its process ends.

## [0.1.0] - 2026-12-05

First versioned release. KeepDAG turns requests into a persistent, git-backed DAG of tickets and
drives them to `main` with independent agents (Claude Code, Codex CLI, agy) behind one CLI,
`bin/actl`. Python 3.8 or newer (standard library only) and git; Linux and macOS.

### Renamed

The project's old name, agent-control, is gone everywhere (D-128). Its environment variables are
renamed with **no fallback**: a variable under its old name is no longer read. The per-user folder
is moved once, automatically, by the first command that needs it (one line on stderr); when both
folders exist the new one is used and a warning names the old one.

| Old | New |
| --- | --- |
| `~/.agent-control/` | `~/.keepdag/` |
| `AC_HOME` | `KEEPDAG_HOME` |
| `AC_ROOT` | `KEEPDAG_ROOT` |
| `AC_CONTROL_DIR` | `KEEPDAG_CONTROL_DIR` |
| `AC_CODE_ROOT` | `KEEPDAG_CODE_ROOT` |
| `AC_TEST_OUT` | `KEEPDAG_TEST_OUT` |
| `AC_TEST_MODE` | `KEEPDAG_TEST_MODE` |
| `AC_TEST_TIMEOUT` | `KEEPDAG_TEST_TIMEOUT` |
| `AC_TEST_SHARD` | `KEEPDAG_TEST_SHARD` |
| `AC_TICKET` | `KEEPDAG_TICKET` |
| `AC_RUN_ID` | `KEEPDAG_RUN_ID` |
| `AC_JUNIT_FILE` | `KEEPDAG_JUNIT_FILE` |
| `AC_JUNIT_XML` | `KEEPDAG_JUNIT_XML` |
| `AC_ACCOUNTS_DIR` | `KEEPDAG_ACCOUNTS_DIR` |
| `AC_COOLDOWN_FILE` | `KEEPDAG_COOLDOWN_FILE` |
| `AC_MACHINE_DIR` | `KEEPDAG_MACHINE_DIR` |
| `AC_REPORTS_DIR` | `KEEPDAG_REPORTS_DIR` |
| `AC_TICKETS_DIR` | `KEEPDAG_TICKETS_DIR` |
| `AC_WORKTREE_DIR` | `KEEPDAG_WORKTREE_DIR` |
| `AC_SESSION_HOOK` | `KEEPDAG_SESSION_HOOK` |
| `AC_REHEARSE_PLAN` | `KEEPDAG_REHEARSE_PLAN` |
| `AC_CGROUP_ROOT` | `KEEPDAG_CGROUP_ROOT` |
| `AC_MEMINFO` | `KEEPDAG_MEMINFO` |
| `AC_PROC_ROOT` | `KEEPDAG_PROC_ROOT` |
| `AC_PS` | `KEEPDAG_PS` |
| `AC_SYSCTL` | `KEEPDAG_SYSCTL` |
| `AC_VM_STAT` | `KEEPDAG_VM_STAT` |
| `AC_NOT_IN_PROJECT` (shell variable) | `KEEPDAG_NOT_IN_PROJECT` |
| `AC_GATE_LOG`, `AC_GATE_RUN_ID`, `AC_GATE_TICKET`, `AC_NO_INBOX`, `AC_ROUND` (own tests) | `KEEPDAG_GATE_LOG`, `KEEPDAG_GATE_RUN_ID`, `KEEPDAG_GATE_TICKET`, `KEEPDAG_NO_INBOX`, `KEEPDAG_ROUND` |
| `AC_TEST_BOARD`, `AC_TEST_CALLS`, `AC_TEST_FIXTURE`, `AC_TEST_LOG`, `AC_TEST_SCRIPTS`, `AC_TEST_TRIPWIRE` (own tests) | `KEEPDAG_TEST_BOARD`, `KEEPDAG_TEST_CALLS`, `KEEPDAG_TEST_FIXTURE`, `KEEPDAG_TEST_LOG`, `KEEPDAG_TEST_SCRIPTS`, `KEEPDAG_TEST_TRIPWIRE` |
| `AC_TEST_FAKE_PREFLIGHT`, `AC_TEST_FAKE_REGRESSION`, `AC_TEST_FAKE_RUN`, `AC_TEST_FAKE_SELECT` (own fixture) | `KEEPDAG_TEST_FAKE_PREFLIGHT`, `KEEPDAG_TEST_FAKE_REGRESSION`, `KEEPDAG_TEST_FAKE_RUN`, `KEEPDAG_TEST_FAKE_SELECT` |
| `actl version` line `ac_sha=`, `controller.lock` key `ac_sha` | `keepdag_sha` |
| `result.json` key `ac_test_mode` | `keepdag_test_mode` |
| launchd `com.agent-control.<name>.*`, systemd `agent-control-<name>-*.service` | `com.keepdag.<name>.*`, `keepdag-<name>-*.service` |

**Existing projects must change** every place that names `AC_*`, `ac_test_mode` or
`../agent-control`: their test adapters, the command strings in `board/config.json`, their
launchd/systemd units, and the paths in `CLAUDE.md` (and `AGENTS.md`, `.claude/settings.json`
hooks); then rename the clone to `../keepdag`. Step by step:
[docs/MIGRATING-TO-KEEPDAG.md](docs/MIGRATING-TO-KEEPDAG.md).

### Added

- **One CLI, `actl`**: `init`, `new`, `run`, `tickets`, `dag`, `phase`, `release`, `board`,
  `accounts`, `doctor` (with `--rehearse`), `migrate`, `check`, `test` and `version`. `actl
  version` prints `version=<VERSION>` first, then the clone, its commit and the project it resolves.
- **Opener** (`actl new --request "…"`): an agent reads the repository and writes tickets (objective,
  acceptance) and their dependency DAG into a git-backed ticket pool; revisions and the user's
  answers (`--revise N --decision revise|retry|cancel`) go through the same path.
- **Controller** (`actl run`, `--forever` to keep watching): no LLM; schedules ready tickets into
  groups, one integration branch `int/gK` each, under a parallelism limit; groups form one chain
  ordered by the DAG.
- **Per ticket, in isolated worktrees**: a worker implements the change and its unit tests (up to
  3 rounds); a blind verifier writes acceptance cases from the ticket alone in its own clone and
  must show them red on the code before the change; a read-only reviewer for complex tickets; a
  merge gate runs the cases and the worker's tests before merging into the group branch. Workers
  and verifiers can hand a ticket back for revision; a running ticket can be handed off to another
  agent chain (`actl tickets handoff N [--fresh]`).
- **Group regression**: preflight, quick and the full suite; 1–5 failing ids are re-run once and
  the ones that pass are reported as flaky. Red → `auto_fixer` fixes code on the integration branch
  (up to 3 rounds) and is refused if it changes tests. Green → `main` fast-forwards (only the
  controller moves `main`) and the project's `devloop.release` command runs, with a documented
  exit-code and stage-line contract; `actl release pause|resume` and `actl tickets release gN`.
- **Pages instead of polling**: `created`, `landed`, `decision`, `env`, `idle`, `cancelled`,
  `phase`; `actl tickets inbox`, `ack` and `wait` (blocks until a new page arrives).
- **Protected paths (`hard_block`)**: a change that touches them stops before merge; `actl tickets
  approve N --page P` approves exactly that diff (fingerprint-bound).
- **DAG editing by the main session**: `actl dag dep`, `actl dag move`, `actl dag after`.
- **Project phases** (`actl phase set explore|iterate|stable`): `explore` skips verifier,
  regression, fixer, memory consolidation and automatic releases; `iterate` is the full loop;
  `stable` adds a reviewer on every ticket.
- **Accounts**: a machine-wide registry (`actl accounts list|add`, login or API key per account)
  shared by all projects, with priority rotation, cooldowns, fallback across CLIs and models, an
  optional availability probe before dispatch, and `actl tickets login-ok` after a re-login.
- **Machine slots** (`machine_slots`) cap heavy runs across projects on one machine.
- **Optional write sandbox** (`devloop.sandbox`): agents may write only to their worktree, run
  directory, temp dir, account folder and listed paths.
- **Memory**: lessons consolidated by a background memory keeper into a per-project three-layer
  memory repository (role / model / project), kept out of the project's own branch.
- **Code map**: each agent run gets a fresh one-line-per-file map of its tree.
- **Dashboard** (`actl board serve`, bound to 127.0.0.1, optional key file): live DAG and group
  status, running agents and log tails, the decision inbox, cost and quota per account, role and
  model, and a read-only JSON API (`api/status`, `api/inbox`, `api/accounts`, `api/usage`). Text
  sent from the board passes a prompt-injection check before an agent sees it.
- **Test interface** (`tests.*` in `board/config.json`): built-in `unittest` and `junit` adapters
  with one `result.json` row per test id, parallel `full` runs sharded per module, stall and time
  limits with stack dumps, and environment-suspect detection.
- **Doctor**: `actl doctor` checks the project config and every configured agent command;
  `--rehearse` also runs preflight and one test run per layer under each agent environment.
- **Versioning**: a `VERSION` file, this changelog, GitHub Actions CI (the full suite on
  Python 3.8, the oldest supported, and on 3.13) and a tag-driven release workflow.
- A `merger` role and a merge step (#67, resolves #63): a fix round whose integration branch lacks
  main first merges main itself; a conflict goes to the merger, whose merge commit is checked line
  by line against git's own merge (only both sides' lines, or their numeric-only variants, inside
  the conflict hunks). A merge it cannot combine pages the main session (`audience: "main"`: no
  notify push), not the user. The fixer no longer merges main, so its test audit never sees a merge.
  The merger runs the shared chain unless `devloop.agents.merger` is set.
- A refused fix round's line for a test file names the lines counted against it and the commit or
  merge each came from (#63).
- The merge audit takes numbers only as sums or shifts (#67 review): inside a conflict hunk a line
  may change only its numbers, to `ours + theirs - base` (its shape on one line each of base, ours
  and theirs) or, on a line one side added, by a step the other side moved a counter of the file by;
  a line both sides changed the same way may become only the sum of both changes. Any other number
  is refused, naming the line and its numbers.
- A clean merge of main that takes a test line both sides changed the same way (a counter both
  bumped from 108 to 109, which git merges as 109) is no longer committed at once: the controller
  sends the group to a fix round, where the merger reviews each such line (two increments: the sum;
  the same value twice: leave it). Phase `explore` still commits git's merge.
- The merger gets role memory (`memory/role/merger.md`) and may hand in lessons, like the fixer.
- The board labels a page for the main session 「給主線」, on its card and in the inbox list.
- `devloop.groups_in_parallel` (default true): when false, a group starts its tickets only after
  every earlier group in the chain has landed or been cancelled (#66).

### Fixed

- Python 3.8 support, which the README claimed but nothing checked: replaced
  `os.waitstatus_to_exitcode` (3.9+), `glob.glob(root_dir=)` (3.10+) and
  `sys.stdlib_module_names` (3.10+, in a test); devloop scripts line-buffer stderr on 3.8 as 3.9+
  does, so stderr logs no longer lag; the statistical fail-fast now stops a wave of failing
  subTests inside one test method on Python before 3.11 too.
- A worker's unit test that was already red on the integration branch before the ticket (an
  earlier member broke it) no longer sends the ticket back round after round: the failing ids
  are run once on the ticket's base, those that fail there the same way are not counted, and the
  group gets one page naming them (#64).
- A unit or case run whose runner stopped itself at its deadline just before the limit, writing
  "not started" / "stopped at the deadline" rows, is now a free `unfinished` round reported as a
  timeout, not a real red (#65). The run's limit is the one the test interface enforced. Project
  runners should mark such rows `"finished": false` (`scripts/testiface.py`, "A row's finished").
- The base rerun of the affected tests no longer takes a skip, or a test that did not finish on
  the base, as red there.
- A revision the worker asked for no longer loses its "cases thrown out" feedback when the issuer
  noticed it before the pool commit: the issuer's poll reads the ticket only while no write holds
  the pool lock, and a revision whose `ticket_creator.py` was stopped with the worker is applied
  before the round's feedback is chosen (a flake of `T20Acceptance` under load, #47).
- A worker stopped while its `git commit` ran no longer sticks the next round with "git commit -a
  failed": git stopped by SIGTERM can leave `index.lock` in the ticket's worktree, and the issuer
  now removes it once the agents there have ended (a flake of `FreeRounds` and `T20Acceptance`, #47).

### Known limitations

- No type annotations anywhere in the code base.
- One maintainer.
- The `stable` phase only adds the reviewer on every ticket. Its other gates — a manual landing
  gate, a staged release with health check and rollback, flaky tests blocking landing, a daily
  spend cap and the sandbox on by default — are planned
  ([#48](https://github.com/sai99claw/keepdag/issues/48)), not implemented.
- The write sandbox is off by default, and the agent adapters turn the CLIs' own sandboxes off.
- No Windows support. CI runs on Linux only; macOS is supported but not tested in CI.
- Not packaged: install by cloning the repository and putting `bin/` on `PATH`.
- The full test suite takes about 15 minutes on a 4-core machine.
- Many code comments, design documents and the decision log (`docs/DECISIONS.md`,
  `docs/HANDOFF.md`) are written in Traditional Chinese.

[Unreleased]: https://github.com/sai99claw/keepdag/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/sai99claw/keepdag/releases/tag/v0.1.0
