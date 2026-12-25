#!/usr/bin/env python3
"""auto_fixer --group gK --report regression.json [--round N] : fix a red integration branch, on that branch.

Started only by ticket_controller, once per fix round (the controller counts rounds and re-runs
regression afterwards). Two kinds of red:

  * main moved: the branch cannot fast-forward main any more (the controller merged it itself only
    when it was clean and needed no test run, so this is a conflict, a review, or a clean merge
    whose tickets' tests must run first, #74). Issue #67 / #74: the merge step (merge_main) brings
    main in before anything else, in any round whose branch lacks main: git's own merge; the
    merger agent resolves a conflict (editing wherever the resolution needs, inside the hunks or
    not); every merge of a group with merged tickets (a clean one with devloop.merge_tests_clean)
    stands only once it is one merge commit of the branch head and main without conflict markers
    and each merged ticket's own tests pass on it (core.mergegate: its acceptance cases and the
    unit tests its pre-merge gate ran; a test red on the branch head before the merge does not
    count). A merge that fails is tried once more with the failing tickets' tests as feedback; a
    second failure, a merger that judges the conflict semantic, a merger whose own edits touch
    hard_block, tests that give no verdict, or a merge git refuses for another reason is a
    decision page for the main session (audience "main": no notify push) and exit 3. Issue #93:
    the merge is made and checked on a detached HEAD at the branch head and the branch is moved to
    it by compare-and-swap only once it passed, so the branch never holds an unproven merge and
    nothing is reset; a branch that moved meanwhile gets the merge made again on its new head (at
    most MERGE_RESTARTS times, then exit 6). A round from
    a main-moved report ends after the merge (no fixer agent; exit 7 when it was git's own clean
    merge: the round is not counted); a red round's fixer starts after it, so the fixer's audit
    never sees the merge.
  * tests red: a fixer agent gets the red list, the group's tickets and what each changed, and
    commits fixes on the integration branch. It fixes by the tickets' current content: a merged
    ticket is frozen and cannot be revised. It only makes tests that passed before and fail now
    pass again, in code: it changes no acceptance case (D-110) and no test, except an old test
    that asserts a behaviour a member ticket's acceptance item redefines (issue #58, audit_round):
    a test file listed in a member's `updates_tests` (a folder entry there, a path ending in `/`,
    grants every file under it, core.cases.entry_covers), or one the fixer's hand-in names in
    `test_updates` with that member and acceptance item - never a file carrying a case mark,
    never a deletion, a skip or a removed test; each such change is a group event and a line on
    the pages that follow (core.cases.fixer_edits_line). A fixer that thinks any other test is
    wrong hands in kind `decision`. Every round's real diff is checked, whatever the hand-in (issue #36): a `done`
    round that changed an acceptance case or a test file (any change, imports too; test files by
    convention, conftest.py and the configured test roots) the rule above does not allow is refused
    (refuse_test_changes) - HEAD kept under refs/devloop/refused/<gid>-r<round>, the branch reset
    to the round's start, a decision page, exit 3. Q1: a case of a ticket that is not a member of
    the group (already landed) may be rewritten when `test_updates` names that case
    (`path::Case`), a member and one of the member's acceptance items word for word (case_grant), and
    a person may grant a file, a case or a plain test's file outside its cases with `tickets ready gN
    --allow-test` (core.cases.grant_covers); a member's own case, a deletion, a skip or a removed
    test stay refused. A `decision` / `blocked` round with a clean
    tree keeps its clean commits (#86, keep_clean_commits: each commit audited on its own, the clean
    prefix kept, later clean ones cherry-picked, the rest dropped and kept under
    refs/devloop/dropped/<gid>-r<round>); a round with any other hand-in, or a dirty tree, keeps no
    commit (drop_round) - HEAD kept under refs/devloop/dropped/<gid>-r<round>, the branch reset to the
    round's start, its page (if any) says so. A reset back to the round's start refuses (BranchMoved,
    exit 6) when the branch moved to a commit neither after nor behind it (F-02, reset_to). A
    decision whose fix needs a test the fixer may not change (its `blocked_tests`, or a test a
    `group-ready` note names) gets options built here: answering it with group-ready grants those
    tests (#85, blocked_ask). When two tickets of
    the group contradict each other the fixer hands in kind `decision` (where they contradict,
    which new ticket it proposes); that becomes a decision page and the group stops (exit 3).
    Kind `blocked` is handled the same way.
    A fixer that ends off the branch (detached or on another branch) has its commits brought onto
    it by fast-forward or cherry-pick; when that fails or they include a merge commit, its HEAD is
    kept under refs/devloop/dropped/<gid>-r<round> and the round ends as a decision page (exit 3).
    Every round starts with the fix worktree put back on the integration branch at its current
    head (unfinished merges aborted, tracked edits dropped).

Right before the merger or the fixer agent is started the group's `fix_start_sha` is set to the
branch head the agent starts from (mark_round_start); once a command of its chain really started
(right after the start, or at the command start after a parked chain's wait; F-06, agent_started)
its `fix_agent_round` is set to the round (a main-moved round's merge, which may need no agent,
sets both at once before the merge); an exit without that mark means no agent ran, and the controller neither counts the round nor verifies again: it pauses
the group and the rerun starts the fixer again. A round after which the regression fails more cases
than before is dropped by the controller back to fix_start_sha.

One fixer per group (#70): auto_fixer holds <worktrees>/locks/fixer-<gid>.lock (core.ticketlock)
from its start until it exits; while another process holds it, it exits 5 at once and writes
nothing (not even runs/live/fixer-<gid>.json). A fixer the controller started gets its claim in
$DEVLOOP_FIXER_CLAIM (the same token is the group job's `claim`; it is taken out of the
environment, so no agent inherits it). Such a fixer is current while the group is `fixing` at its
round and its job carries that claim; at its start, right before the merger or the fixer agent
starts (inside the same pool write as the round's mark), on every poll of a quota or login wait
(the local pool checkout) and right before every command start of the chain (the first, each
fall-through, each restart after a wait), a fixer that is no longer current exits 5 and changes
nothing: no agent starts for a round that a decision page, a reset (`tickets ready gN`), a newer
round or a restart ended.

Issue #69: a round whose report measured a sha other than the branch head the round starts from
(the branch moved since the regression: the main session committed a fix, or main was merged in)
starts no agent and exits 6: the controller verifies again. The same holds when the branch moves
while the round waits for quota or a login with no commit of its own, checked right before the
chain starts again.

While the round waits for quota or a login, the group carries a `waiting` mark; a fixer stopped by SIGTERM/SIGINT during that wait leaves the mark, so the controller does not
count the round (it starts the same round again, #68).

Exit: 0 something was committed (verify again) · 1 nothing usable came back · 3 the fixer handed
in `decision` / `blocked`: only the user can decide (already reported as a decision page) · 2 refused ·
86 devloop.worktree_setup failed for the fixer's worktree (env page written) · 4 interrupted by SIGTERM/SIGINT (the
running fixer is stopped and its cost recorded with outcome "interrupted") · 5 stepped aside: another
fixer of the group holds the lock, or this round is no longer current; nothing was done · 6 the
branch moved past the sha the round's report measured before any agent of the round committed:
verify again · 7 (#74) a main-moved round whose merge was git's own, clean and with its tickets' tests
green: no agent ran, the round is not counted, verify again · 8 (D-147) the fixer's or the merger's
prompt is abnormally large (over devloop.prompt_max_bytes, or no command of its chain can take it):
no agent ran, the branch is back at its head from before the round, one decision page for the main
session (core/promptsize.py) was written; the controller neither counts the round nor verifies
again, it pauses the group until `actl tickets rerun gK` · 9 (F-16) the agent ran but the round
kept nothing and the branch is where the round started (its commits dropped, a dirty tree, no or an
unusable hand-in, a timeout): the round counts, and the next round starts from the same report
without a regression (a `done` hand-in that changed nothing exits 1: verify again).

auto_fixer --group gK --merge-main SHA (#75): not a fix round. Before the tickets of an open group
start (devloop.aggressive_parallel false, the group's turn has come), merge main SHA into its
integration branch by the same merge step (label "start": runs under runs/fix/<gid>/start, kept
refs refs/devloop/refused/<gid>-start-merge<n>); no round is marked or counted. Exit 0 main is in,
3 the main session's page was written, 5 another fixer of the group holds its lock, 86 the
worktree setup failed (env page), 2 an OS failure, 4 interrupted.
"""

import argparse
import ast
import json
import os
import re
import shlex
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import agents, cases as casediff, chain, inflight, memory, mergegate, merging, osx, pages, phase, promptsize, sandbox, ticketlock, worktrees  # noqa: E402
from core.pool import event  # noqa: E402
from core.config import Config, pool_for  # noqa: E402
from core.gitx import Git  # noqa: E402

LOOP = os.path.dirname(os.path.abspath(__file__))
CLAIM_ENV = "DEVLOOP_FIXER_CLAIM"   # #70: the controller's token for this fixer (the group job's `claim`)
STEPPED_ASIDE = 5                   # #70: another fixer holds the group's lock, or the round is not current
VERIFY_AGAIN = 6                    # #69: the branch moved past the measured sha: no agent, verify again
PROMPT_TOO_LARGE = 8                # D-147: the fixer's or merger's prompt is abnormally large: no agent, paged
NOTHING_KEPT = 9                    # F-16: the agent ran, the round kept nothing and the branch is unchanged
LOCK_TRIES = 30                     # tenths of a second a starting fixer waits for the group's lock
CLAIM_WAIT = 60                     # seconds a starting fixer waits for the controller's job write


class Superseded(Exception):
    """#70: this fixer's round is no longer the group's current one (exit STEPPED_ASIDE)."""


class BranchMoved(Exception):
    """#69: the branch moved past the sha the round was measured on (exit VERIFY_AGAIN)."""


class Guard:
    """#70 / #69: what one fix round checks before an agent starts and while it waits.

    `claim` is the controller's token for this fixer (None for a fixer started by hand: then only
    the lock and the branch checks apply). `start` is the branch head the agent starts from (set
    by fix() right before the agent starts); `wait_head` the branch head when the last quota or
    login wait began, until the next command start consumes it."""

    def __init__(self, pool, gid, rnd, claim=None, repo=None, branch=None):
        self.pool, self.gid, self.rnd, self.claim = pool, gid, rnd, claim
        self.repo, self.branch = repo, branch
        self.start = self.wait_head = None
        self.pending_mark = None     # F-06: the round's agent mark, written at the next command start

    def why_not_current(self, group):
        """None while `group` (the group's pool record) still names this fixer's round, else why
        not; always None without a claim."""
        if self.claim is None:
            return None
        if not group:
            return "group %s is gone" % self.gid
        job = group.get("job") or {}
        if job.get("kind") != "fixer" or job.get("claim") != self.claim:
            return "group %s's job is no longer this fixer of round %d" % (self.gid, self.rnd)
        if group.get("state") != "fixing":
            return "group %s is %s, not fixing" % (self.gid, group.get("state"))
        if int(group.get("fix_round") or 0) != self.rnd:
            return "group %s is at fix round %s, not %d" % (self.gid, group.get("fix_round"), self.rnd)
        return None

    def check(self, group):
        why = self.why_not_current(group)
        if why is not None:
            raise Superseded(why)

    def await_claim(self, timeout=CLAIM_WAIT, interval=0.5):
        """At the fixer's start: the controller spawns it first and writes the group's job after,
        so wait (at most `timeout` seconds) until the group's job is a fixer job with a claim, then
        check that it is this fixer's round. A job that never names a fixer's claim raises
        Superseded (the controller stops a fixer whose job write failed)."""
        if self.claim is None:
            return
        deadline = time.time() + timeout
        while True:
            group = self.pool.snapshot().groups.get(self.gid)
            job = (group or {}).get("job") or {}
            if group is None or (job.get("kind") == "fixer" and job.get("claim")):
                self.check(group)
                return
            if time.time() >= deadline:
                raise Superseded("group %s's job never named this fixer of round %d" % (self.gid, self.rnd))
            time.sleep(interval)

    def wait_check(self):
        """Every poll of a wait: the group file of the local pool checkout (no sync); an unreadable
        file counts as current."""
        if self.claim is None:
            return
        try:
            group = osx.read_json(os.path.join(self.pool.path, "groups", "%s.json" % self.gid), None)
        except osx.OSFailure:
            return
        if group is not None:
            self.check(group)

    def head(self):
        return self.repo.sha("refs/heads/" + self.branch) if self.repo is not None and self.branch else None

    def waiting(self):
        """A quota or login wait begins: remember the branch head."""
        self.wait_head = self.head()

    def before_spawn(self):
        """Right before every command start: the round must be current (a synced read), and after
        a wait that began with no commit of this round, the branch must not have moved."""
        if self.claim is not None:
            self.check(self.pool.snapshot().groups.get(self.gid))
        seen, self.wait_head = self.wait_head, None
        if seen is not None and self.start is not None and seen == self.start:
            now = self.head()
            if now and now != seen:
                raise BranchMoved("%s moved from %s to %s while fix round %d waited" % (
                    self.branch, seen[:12], now[:12], self.rnd))
        if self.pending_mark is not None:      # F-06: a run whose chain was parked marks here
            mark, self.pending_mark = self.pending_mark, None
            mark()


def round_start(cfg, pool, gid, repo, tree, branch):
    """Put `tree` on `branch` at its current head with no tracked changes, whatever an earlier
    round or a ref move left behind. A missing worktree is created; a leftover folder at `tree`
    that git does not know as a worktree is deleted first (core/gitx.py), and a regular file there
    stays untouched (GitError)."""
    if not worktrees._exists(tree):
        return worktrees.branch_tree(cfg, repo, tree, branch, clear_leftover=True)
    g = Git(tree)
    for op in ("merge", "rebase", "cherry-pick", "revert"):
        g.run(op, "--abort", check=False)
    if g.current_branch() != branch:
        old = g.sha("HEAD")
        was = g.current_branch()
        if g.run("checkout", "--force", branch, check=False).ok:
            text = "fix worktree moved back to %s from %s at %s" % (
                branch, ("branch " + was) if was else "a detached HEAD", (old or "?")[:12])

            def change(tx):
                group = tx.data.groups.get(gid)
                if group is not None:
                    event(group, text)
                    tx.put_group(group)
            pool.update(change, "group %s: fix worktree back on %s" % (gid, branch))
        else:
            repo.remove_worktree(tree)
            return worktrees.branch_tree(cfg, repo, tree, branch, clear_leftover=True)
    g.run("reset", "--hard")
    return tree


def mark_agent_round(pool, gid, rnd, start_sha=None, guard=None):
    """One pool write right before the fixer agent starts: the group's fix_agent_round is this
    round and its fix_start_sha the integration branch's head the agent starts from (after
    auto_fixer's own clean merge of main, if any). The controller counts a fix round (and verifies
    again) only when this mark equals the group's fix_round, and drops a round that left the
    branch redder back to fix_start_sha; a failed write is a failure before the agent
    (OSFailure, exit 2). With `guard`, a round that is no longer current raises Superseded from
    inside the same write (#70), so nothing is marked."""
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is None:
            raise osx.OSFailure("no group %s" % gid)
        if guard is not None:
            guard.check(group)
        group["fix_agent_round"] = rnd
        if start_sha:
            group["fix_start_sha"] = start_sha
        else:
            group.pop("fix_start_sha", None)
        group.pop("fix_end_sha", None)       # set again by the controller when this round ends
        event(group, "fixer agent started (round %d)" % rnd)
        tx.put_group(group)
    pool.update(change, "group %s: fixer agent started (round %d)" % (gid, rnd))


def mark_round_start(pool, gid, rnd, start_sha, guard=None):
    """F-06: one pool write before the round's agent is started: fix_start_sha is the branch head
    the agent starts from (fix_end_sha goes); fix_agent_round is left alone (agent_started marks
    it once a command really started). With `guard`, a round that is no longer current raises
    Superseded from inside the write (#70)."""
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is None:
            raise osx.OSFailure("no group %s" % gid)
        if guard is not None:
            guard.check(group)
        group["fix_start_sha"] = start_sha
        group.pop("fix_end_sha", None)
        tx.put_group(group)
    pool.update(change, "group %s: fix round %d starts at %s" % (gid, rnd, (start_sha or "?")[:12]))


def agent_started(pool, gid, rnd, start_sha, guard, pending):
    """F-06: right after agents.start. A command that really started marks the round now
    (mark_agent_round; before_spawn checked the round right before the start), and so does a run
    that waited for a machine slot in vain (counted, as before); a run whose chain is parked marks
    it at the command start after the wait (guard.before_spawn); a prompt too large for any command
    marks nothing. A failed mark stops the started agent."""
    guard.pending_mark = None
    if pending.too_large is not None:
        return
    if pending.proc is None and not getattr(pending, "slot_why", None):
        guard.pending_mark = lambda: mark_agent_round(pool, gid, rnd, start_sha, guard)
        return
    try:
        mark_agent_round(pool, gid, rnd, start_sha)
    except BaseException:
        pending.stop()
        raise


def report_source(report_path, report):
    """The prompt line naming the regression result a fix round was built from (#31)."""
    return "Built from the regression result %s, which measured %s." % (
        report_path or "(no path)", report.get("sha") or "no sha")


def group_members(snap, group):
    """The prompt rows of the group's merged (or landed) members."""
    members = []
    for ident in group.get("members") or []:
        t = snap.tickets.get(ident) or {}
        if t.get("state") in ("merged", "landed"):
            updates = list(t.get("updates_tests") or [])
            updates += list((t.get("cases") or {}).get("test_updates") or [])
            members.append({"id": ident, "title": t.get("title"), "objective": t.get("objective"),
                            "acceptance": t.get("acceptance"), "case_mark": case_mark(ident),
                            "updates_tests": updates})
    return members


def prompt_members(members):
    """`members` (group_members) as the fixer's prompt shows them: an `updates_tests` entry whose
    acceptance is one of the ticket's own items, word for word, names it by number (`acceptance_item`,
    from 1) instead of repeating it. A large group's prompt was mostly those copies (D-175)."""
    rows = []
    for m in members:
        items, updates = m.get("acceptance") or [], []
        for e in m.get("updates_tests") or []:
            if isinstance(e, dict) and e.get("acceptance") in items:
                e = dict(e, acceptance_item=items.index(e["acceptance"]) + 1)
                del e["acceptance"]
            updates.append(e)
        rows.append(dict(m, updates_tests=updates))
    return rows


def merge_before_start(cfg, pool, gid, main_sha, live=None):
    """#75: merge main_sha into the integration branch of open group `gid` before its tickets start
    (the merge step, merge_main, labelled "start": no round is marked or counted). Returns 0 when
    the branch contains main_sha, 3 after the main session's page, 86 when the worktree could not
    be set up (env page)."""
    live = [] if live is None else live
    snap = pool.snapshot()
    group = snap.groups.get(gid)
    if not group:
        raise osx.OSFailure("no group %s" % gid)
    branch = group["branch"]
    repo = Git(cfg.root)
    if not repo.sha("refs/heads/" + branch):
        raise osx.OSFailure("group %s: its integration branch %s does not exist" % (gid, branch))
    tree = os.path.join(cfg.worktree_root, "fix-" + gid)
    rules = phase.rules(cfg, snap)
    try:
        sandbox.resolve(cfg, rules=rules)
        round_start(cfg, pool, gid, repo, tree, branch)
    except (worktrees.SetupFailed, sandbox.Unavailable) as exc:
        pool.report("env", gid, str(exc))
        return 86
    g = Git(tree)
    if g.is_ancestor(main_sha, "HEAD"):
        return 0
    stop, _how = merge_main(cfg, pool, gid, group, g, branch, main_sha, None, group_members(snap, group), live,
                            label="start", counted=False, rules=rules)
    if stop == PROMPT_TOO_LARGE:
        return 3                       # D-147: its page is written; the group's tickets wait for the main session
    return 0 if stop is None else stop


def fix(cfg, pool, gid, report, live=None, rnd=None, report_path=None, guard=None):
    live = [] if live is None else live
    snap = pool.snapshot()
    group = snap.groups.get(gid)
    if not group:
        raise osx.OSFailure("no group %s" % gid)
    branch = group["branch"]
    repo = Git(cfg.root)
    tree = os.path.join(cfg.worktree_root, "fix-" + gid)
    rules = phase.rules(cfg, snap)
    try:
        sandbox.resolve(cfg, rules=rules)   # the sandbox on but unusable (#44): an env page, no fixer
        round_start(cfg, pool, gid, repo, tree, branch)
    except (worktrees.SetupFailed, sandbox.Unavailable) as exc:
        pool.report("env", gid, str(exc))
        return 86
    g = Git(tree)
    before = g.sha("HEAD")
    main = cfg.main_branch
    if rnd is None:
        rnd = int(group.get("fix_round") or 0)
    if guard is None:
        guard = Guard(pool, gid, rnd)
    guard.repo, guard.branch = repo, branch
    measured = report.get("sha")
    if measured and before and before != measured:   # #69: the branch moved since the regression
        raise BranchMoved("%s is at %s, not at %s, the sha the regression of fix round %d measured" % (
            branch, before[:12], measured[:12], rnd))
    run_dir = cfg.runs_dir("fix", gid, "r%d" % rnd)
    members = group_members(snap, group)
    only_main = report.get("status") == "main_moved"
    if only_main:
        mark_agent_round(pool, gid, rnd, before, guard)   # the merge is this round's work, agent or not
    main_sha = g.sha(main)
    how = None
    if main_sha and not g.is_ancestor(main_sha, "HEAD"):
        stop, how = merge_main(cfg, pool, gid, group, g, branch, main_sha, rnd, members, live, guard, rules=rules)
        if stop is not None:
            return stop
    if only_main:
        if how == "gated":
            return CLEAN_MERGED          # #74: git's own merge, its tickets' tests green: no agent, not counted
        return 0 if g.sha(branch) != before else 1
    values = {
        "group": gid, "branch": branch, "worktree": tree, "main": main,
        "red": report.get("summary") or "(no red list)",
        "report_source": report_source(report_path, report),
        "ruling": ruling_section(group),
        "test_grants": grants_section(group),
        "tickets_json": json.dumps(prompt_members(members), indent=2, ensure_ascii=False),
        "diffstat": g.out("diff", "--stat", "%s...HEAD" % main) or "(none)",
        "result_path": os.path.join(run_dir, "result.json"),
        "test_cmd": "python3 %s <ids>" % os.path.join(LOOP, "run_tests.py"),
        "memory": agents.MEMORY_MARK,
        "project_memory": memory.project_path(cfg),
    }
    start, known = g.sha("HEAD"), g.all_ref_shas()
    mark_round_start(pool, gid, rnd, start, guard)
    guard.start = start
    pending = agents.start(cfg, "fixer", agents.render("fixer.md", values), tree, run_dir,
                           cfg.agent_timeout_seconds, extra_env={"KEEPDAG_CODE_ROOT": tree, "DEVLOOP_GROUP": gid},
                           on_quota=quota_hook(pool, gid, guard), before_spawn=guard.before_spawn,
                           wait_check=guard.wait_check, rules=rules)
    live.append(pending)
    agent_started(pool, gid, rnd, start, guard, pending)
    hand = pending.finish()
    live.clear()
    _record_cost(pool, gid, hand.cost)
    if hand.too_large is not None:
        # D-147: no fixer ran (its prompt is abnormally large, or no command can take it): no
        # commit to audit, the round is not counted (exit PROMPT_TOO_LARGE), the main session decides
        return prompt_page(pool, gid, hand, "fixer", "fix", rnd)
    memory.collect(pool, hand, "group %s fix r%d" % (gid, rnd))
    if g.current_branch() != branch and bring_back(pool, repo, g, gid, branch, rnd, start, known):
        return 3
    # Every round's real diff is audited, whatever the hand-in (D-110): a done round that changed a
    # case, or a test the rules (#58, Q1) do not allow, is refused; a decision or blocked round with a
    # clean tree keeps its clean commits (#86); any other hand-in keeps no commit at all.
    dropped = None
    declared = (hand.result or {}).get("test_updates")
    rules = {"members": members, "declared": declared, "member_ids": group.get("members") or [],
             "allowed_tests": group.get("allow_tests") or []}
    if g.sha("HEAD") != start:
        if hand.kind == "done":
            if refuse_test_changes(pool, g, gid, branch, rnd, start, main, cfg, **rules):
                return 3
        elif hand.kind in ("decision", "blocked") and not g.dirty():
            dropped = keep_clean_commits(pool, g, gid, branch, rnd, start, main, hand.kind, cfg, **rules)
        else:
            dropped = drop_round(pool, g, gid, branch, rnd, start, main, hand.kind, cfg)
    if hand.kind == "rejected":
        _mark_rejected_note(pool, gid, (hand.result or {}).get("text"))
        return injection_page(pool, gid, (hand.result or {}).get("text"), dropped)
    if hand.kind in ("decision", "blocked"):
        text = "group %s: the fixer needs your decision: %s%s" % (gid, (hand.result or {}).get("text"), dropped or "")
        keys = _page_keys(hand.result)
        blocked = blocked_tests(hand.result, g, members, cfg)
        if blocked:
            text += "\n" + blocked_text(gid, blocked)
            keys = dict(blocked_ask(gid, blocked, hand.result), allow_tests=blocked)
        pool.report("decision", gid, chain.with_behind(text, pool.snapshot(), gid), **keys)
        return 3
    if g.sha(branch) != before:
        return 1 if dropped or g.dirty() else 0
    # F-16: the agent ran and the round kept nothing; a `done` hand-in that changed nothing is verified again
    return 1 if hand.kind == "done" and not dropped and not g.dirty() else NOTHING_KEPT


MERGE_ATTEMPTS = 2       # #67 / #74: a merge that fails its checks or its tickets' tests is tried once more with that feedback
MERGE_RESTARTS = 3       # #93: a merge whose publish lost to a move of the branch is made again this often on the new head
CLEAN_MERGED = 7         # #74: a main-moved round whose merge was git's own, clean and green: not counted, verify again
_LOST = object()         # a pass whose compare-and-swap publish lost: the next pass starts from the new head


def merge_main(cfg, pool, gid, group, g, branch, main_sha, rnd, members, live, guard=None, label=None,
               counted=True, rules=None):
    """Issue #67 / #74: bring main_sha into `branch` before any fix.
    Returns (None, how) when main is in (the branch has the merge commit; `how` is "clean" for
    git's own merge published ungated, "gated" for git's own merge whose tickets' tests passed on
    it, "merger" when the merger made it), else (3, None) after the decision page for the main
    session.

    Issue #93: the merge is made and checked on a detached HEAD in g's worktree at the branch head
    (`pre`), never on the branch: the branch only ever holds a merge that passed, published by
    compare-and-swap (Git.move_ref(branch, merge, pre)). When the swap loses (the branch moved
    while the merge was checked: a ticket merged meanwhile), nothing is published, one group event
    names both heads and the unpublished merge, and the whole step runs again on the new head (a
    counted call first marks it as the round's start; runs and kept refs carry the label
    "<label>-again<k>"), at most MERGE_RESTARTS times, then BranchMoved (exit 6). Every return
    leaves the worktree on `branch` at its current head.

    git's merge comes first (core.merging.start). A clean merge is published as git made it when
    the group has no merged ticket with a test id (core.mergegate.plan) or devloop.merge_tests_clean
    is off; otherwise it is committed and the tickets' own tests run on it (core.mergegate.run):
    green, it is published; red, it is kept under refs/devloop/refused/<gid>-<label>-merge0 and the
    merger gets the same merge with the failing tickets' tests as feedback. A
    conflict, or a clean merge that took a test line both sides changed the same way (a review),
    goes to the merger. Each merger run (at most MERGE_ATTEMPTS, the next one told why the last
    failed) is checked: the merge commit's parents are the group head and main, no conflict
    markers are left (core.merging.check), the merger's own edits touch no hard_block path or
    pattern, and then the tickets' tests run on it; a test red on the group head before the merge
    does not count (core.mergegate). Where the merger edited - inside the hunks or not - is no
    refusal (#74): core.merging.audit's findings and the paths it changed are recorded on the
    merge's group event. A merge that fails is kept under refs/devloop/refused/<gid>-<label>-merge<n>
    and the next attempt starts again from `pre`; the branch is never moved. Pages (audience
    "main"): a merge git refuses for another reason, a `semantic` (or any other non-done) hand-in,
    a hard_block hit, a test run that gave no verdict, a merger prompt no command of the chain can
    take for its size (#82: nothing ran; no second attempt), every attempt failed (naming the
    failing tickets and tests and the kept refs). `label` names the runs and refs ("r<rnd>" by
    default); with `counted` a merger run marks the round (mark_agent_round), so the controller
    counts it. `guard` (#70): a fix round's checks, before and while the merger runs. `rules`: the
    phase's rules for the merger's sandbox (agents.start)."""
    label = label or "r%d" % rnd
    for again in range(MERGE_RESTARTS + 1):
        pre = g.sha("refs/heads/" + branch)
        if not pre:
            raise BranchMoved("%s no longer exists; main %s was not merged into it" % (branch, main_sha[:12]))
        if again and counted:
            guard = guard if guard is not None else Guard(pool, gid, rnd)
            mark_round_start(pool, gid, rnd, pre, guard)
        out = _merge_pass(cfg, pool, gid, group, g, branch, main_sha, rnd, members, live, guard,
                          label if not again else "%s-again%d" % (label, again), counted, pre, rules)
        if out is not _LOST:
            g.run("merge", "--abort", check=False)
            g.run("checkout", "-q", "--force", branch)
            return out
    raise BranchMoved("%s kept moving while the merge of main %s was checked (%d passes); nothing was published"
                      % (branch, main_sha[:12], MERGE_RESTARTS + 1))


def _publish(pool, gid, g, branch, main_sha, pre, merge, rnd):
    """#93: move `branch` from `pre` to the checked `merge` (compare-and-swap); False, with a group
    event, when the branch moved meanwhile."""
    if g.move_ref(branch, merge, pre):
        return True
    now = g.sha("refs/heads/" + branch)
    _merge_event(pool, gid, "%s moved from %s to %s while the merge of main %s was checked; merge %s is not "
                 "published and is made again on the new head" % (branch, pre[:12], (now or "?")[:12],
                                                                  main_sha[:12], merge[:12]), rnd)
    return False


def _merge_pass(cfg, pool, gid, group, g, branch, main_sha, rnd, members, live, guard, label, counted, pre,
                rules=None):
    """One pass of merge_main on a detached HEAD at `pre`: its result, or _LOST."""
    _merge_reset(g, pre)
    roots = casediff.test_roots(cfg)

    def is_test(path):
        return casediff.is_test_path(path, roots)
    plan = mergegate.plan(cfg, pool.snapshot(), gid)
    hold = bool(plan) and bool(cfg.merge_tests_clean)
    kind, got = merging.start(g, main_sha, review=is_test, hold=hold)
    if kind == "clean":
        if not _publish(pool, gid, g, branch, main_sha, pre, got, rnd):
            return _LOST
        _merge_event(pool, gid, "main %s merged into %s by git (clean)" % (main_sha[:12], branch), rnd)
        return None, "clean"
    feedback, kept = [], []
    if kind == "held":
        problems = merging.finish(g, got) or merging.check(g, g.sha("HEAD"), got)
        if problems:
            kept += _merge_keep(g, gid, label, 0, pre)
            _merge_reset(g, pre)
            return _merge_page(pool, gid, branch, main_sha, "git's clean merge could not be committed: %s"
                               % "; ".join(problems), kept), None
        gate = _run_gate(cfg, g, gid, pre, plan, cfg.runs_dir("fix", gid, label, "merge-0"))
        if gate.passed:
            if not _publish(pool, gid, g, branch, main_sha, pre, g.sha("HEAD"), rnd):
                return _LOST
            _merge_event(pool, gid, "main %s merged into %s by git (clean); %s" % (
                main_sha[:12], branch, gate.summary()), rnd, **_gate_detail(gate))
            return None, "gated"
        kept += _merge_keep(g, gid, label, 0, pre)
        _merge_reset(g, pre)
        _merge_event(pool, gid, "git's clean merge of main %s into %s: %s" % (main_sha[:12], branch, gate.summary()),
                     rnd, **_gate_detail(gate))
        if gate.kind != mergegate.RED:
            return _merge_page(pool, gid, branch, main_sha, "the tickets' tests could not be run on git's clean "
                               "merge: %s" % "\n".join(gate.lines()), kept, gate), None
        feedback = ["git merged %s cleanly, but the merge fails tickets' own tests; fix the merge so that "
                    "they pass (keep what each side meant):" % cfg.main_branch] + gate.lines()
        kind, got = merging.start(g, main_sha, review=is_test, hold=True)
    if counted:
        guard = guard if guard is not None else Guard(pool, gid, rnd)
        mark_round_start(pool, gid, rnd, pre, guard)
    marked = not counted
    gate = None
    for attempt in range(1, MERGE_ATTEMPTS + 1):
        if attempt > 1:
            kind, got = merging.start(g, main_sha, review=is_test, hold=True)
        if kind == "clean":             # cannot happen with the same two commits; it is git's own
            if not _publish(pool, gid, g, branch, main_sha, pre, got, rnd):
                return _LOST
            _merge_event(pool, gid, "main %s merged into %s by git (clean)" % (main_sha[:12], branch), rnd)
            return None, "clean"
        if kind == "failed":
            _merge_reset(g, pre)
            return _merge_page(pool, gid, branch, main_sha, "git refused the merge: %s" % got, kept), None
        snap = got
        run_dir = cfg.runs_dir("fix", gid, label, "merge-%d" % attempt)
        snap.save(os.path.join(run_dir, "git-merge.json"))
        pending = agents.start(cfg, "merger", agents.render("merger.md", merger_values(
            cfg, group, gid, g, branch, main_sha, snap, members, feedback, run_dir, plan)), g.cwd, run_dir,
            cfg.agent_timeout_seconds, extra_env={"KEEPDAG_CODE_ROOT": g.cwd, "DEVLOOP_GROUP": gid},
            on_quota=quota_hook(pool, gid, guard),
            before_spawn=guard.before_spawn if guard is not None else None,
            wait_check=guard.wait_check if guard is not None else None, rules=rules)
        live.append(pending)
        if not marked and pending.too_large is None:
            agent_started(pool, gid, rnd, pre, guard, pending)
            marked = True
        hand = pending.finish()
        live.clear()
        _record_cost(pool, gid, hand.cost)
        memory.collect(pool, hand, "group %s merge %s" % (gid, label))
        if hand.too_large is not None:
            # #82 / D-147: the merger prompt is abnormally large or no command of its chain can take
            # it: nothing ran, and another attempt (a longer prompt) would not either; the round is
            # not counted (a fix round exits PROMPT_TOO_LARGE)
            _merge_reset(g, pre)
            _merge_event(pool, gid, "merge of main %s not attempted (attempt %d): %s" % (
                main_sha[:12], attempt, hand.problem()), rnd)
            return prompt_page(pool, gid, hand, "merger", "fix" if counted else "merge", rnd,
                               "No merger ran, so no merge of main %s was made; %s is back on its head from "
                               "before the merge%s." % (main_sha[:12], branch,
                                                        "; merges kept under " + ", ".join(kept) if kept else "")), None
        on = g.current_branch()
        if on is not None:
            problems = ["the merger checked out %s; the merge is made on a detached HEAD" % on]
        elif hand.kind == "done":
            problems = merging.finish(g, snap) or merging.check(g, g.sha("HEAD"), snap)
        elif hand.kind in ("semantic", "blocked", "decision", "rejected"):
            _merge_reset(g, pre)
            if hand.kind == "rejected":      # F-12: the user's note, the user's page (the fixer's injection page)
                _mark_rejected_note(pool, gid, (hand.result or {}).get("text"))
                return injection_page(pool, gid, (hand.result or {}).get("text"),
                                      "\nno merge of main %s was made; %s is back on its head from before the "
                                      "merge%s" % (main_sha[:12], branch,
                                                   "; merges kept under " + ", ".join(kept) if kept else "")), None
            what = "a semantic conflict" if hand.kind == "semantic" else "a %s hand-in" % hand.kind
            return _merge_page(pool, gid, branch, main_sha, "the merger reports %s: %s" % (
                what, (hand.result or {}).get("text") or "(no text)"), kept), None
        else:
            problems = ["no usable hand-in: %s" % (hand.problem() or "kind %r" % hand.kind)]
        detail = {}
        if not problems:
            head = g.sha("HEAD")
            g.run("reset", "-q", "--hard")          # what the merger left uncommitted is not the merge
            edits = merging.own_edits(g, head, snap)
            detail = {"conflicts": snap.hunked()[:20], "reviewed": sorted(snap.reviewed())[:20],
                      "edited": sorted(edits)[:20], "findings": merging.audit(g, head, snap)[:20]}
            hits = mergegate.hard_hits(cfg, edits)
            if hits:
                kept += _merge_keep(g, gid, label, attempt, pre)
                _merge_reset(g, pre)
                _merge_event(pool, gid, "merge of main %s stopped: the merger's own edits touch hard_block "
                             "(attempt %d)" % (main_sha[:12], attempt), rnd, hard_block=hits[:20], **detail)
                return _merge_page(pool, gid, branch, main_sha, "the merger's own edits touch hard_block, which "
                                   "only the main session may let through: %s" % "; ".join(hits[:10]), kept), None
            gate = _run_gate(cfg, g, gid, pre, plan, run_dir)
            if gate.passed:
                if not _publish(pool, gid, g, branch, main_sha, pre, head, rnd):
                    return _LOST
                how = "merged into %s by the merger" % branch if snap.hunked() else (
                    "merged into %s by git and reviewed by the merger" % branch)
                _merge_event(pool, gid, "main %s %s (attempt %d); %s" % (main_sha[:12], how, attempt, gate.summary()),
                             rnd, **dict(detail, **_gate_detail(gate)))
                return None, "merger"
            detail.update(_gate_detail(gate))
            if gate.kind != mergegate.RED:
                kept += _merge_keep(g, gid, label, attempt, pre)
                _merge_reset(g, pre)
                _merge_event(pool, gid, "merge of main %s not checked (attempt %d): %s" % (
                    main_sha[:12], attempt, gate.summary()), rnd, **detail)
                return _merge_page(pool, gid, branch, main_sha, "the tickets' tests could not be run on the "
                                   "merger's merge: %s" % "\n".join(gate.lines()), kept, gate), None
            problems = ["the tickets' own tests fail on your merge; fix the merge (not the tests) so that they "
                        "pass, keeping what each side meant:"] + gate.lines()
        else:
            gate = None
        kept += _merge_keep(g, gid, label, attempt, pre)
        _merge_reset(g, pre)
        _merge_event(pool, gid, "merge of main %s failed its checks (attempt %d)" % (main_sha[:12], attempt), rnd,
                     problems=problems[:10], **detail)
        feedback = problems
    if gate is not None and gate.kind == mergegate.RED:
        why = "the tickets' own tests failed on the merger's merge %d times: %s" % (
            MERGE_ATTEMPTS, "; ".join("#%s (%s)" % (t, " ".join(str(r.get("id")) for r in gate.failing[t][:5]))
                                      for t in gate.tickets()))
        return _merge_page(pool, gid, branch, main_sha, why, kept, gate), None
    return _merge_page(pool, gid, branch, main_sha, "the merger's merge failed its checks %d times: %s" % (
        MERGE_ATTEMPTS, "; ".join(feedback[:10])), kept), None


def _run_gate(cfg, g, gid, pre, plan, run_dir):
    """core.mergegate.run of the tickets' tests on the merge checked out in g's worktree."""
    return mergegate.run(cfg, Git(cfg.root), g.cwd, pre, plan, run_dir,
                         "merge of main into %s: tickets' tests" % gid, name="mergebase-" + gid)


def _gate_detail(gate):
    """The group event fields of a gate run."""
    out = {"tests": gate.kind}
    if gate.failing:
        out["failing"] = {t: [str(r.get("id")) for r in rows[:10]] for t, rows in gate.failing.items()}
    if gate.base_red:
        out["red_before_merge"] = gate.base_red[:20]
    if gate.unfinished:
        out["unfinished"] = gate.unfinished[:20]
    return out


def _merge_keep(g, gid, label, attempt, pre):
    """Keep HEAD under refs/devloop/refused/<gid>-<label>-merge<attempt> when it moved past `pre`;
    [the "ref (sha)" text] or []."""
    head = g.sha("HEAD")
    if not head or head == pre:
        return []
    ref = "refs/devloop/refused/%s-%s-merge%d" % (gid, label, attempt)
    g.run("update-ref", ref, head)
    return ["%s (%s)" % (ref, head[:12])]


def merger_values(cfg, group, gid, g, branch, main_sha, snap, members, feedback, run_dir, plan=()):
    """The merger prompt's values (prompts/merger.md). `plan` (core.mergegate.plan): the tickets'
    tests that run on the merge before it is accepted (#74), named in short (core.mergegate.listing,
    #82: at most LISTING_LIMIT characters) with each ticket's full id list in <run_dir>/ticket-tests.json."""
    last = _latest_note(group)
    ruling = ""
    if last is not None:
        text = agents.web_guarded(last["text"]) if last.get("via") == "web" else last["text"]
        ruling = ("## The ruling for this group\n\n%s\n\nFollow it: it says how the two sides combine, and "
                  "every edit it names is yours to make, inside the conflict hunks or anywhere else (a "
                  "migration renumbered, a version constant or a count bumped). It never allows new "
                  "behaviour beyond what both sides meant.\n\n" % text)
    shown = ""
    if feedback:
        shown = ("## Your last attempt did not pass\n\nThe merge was reset and started again. What was "
                 "found:\n\n%s\n\n" % "\n".join("- " + p for p in feedback))
    conflicts = ""
    if snap.hunked():
        conflicts = ("## Conflicts\n\ngit stopped on conflicts in:\n\n%s\n\nEach conflict is marked in the file "
                     "in diff3 style: `<<<<<<<` this branch's lines, `|||||||` the lines of the merge base, "
                     "`=======` %s's lines, `>>>>>>>`.\n\n" % (
                         "\n".join("- %s" % p for p in snap.hunked()), cfg.main_branch))
    elif not snap.reviewed():
        conflicts = ("## git's merge\n\ngit merged %s into this branch without a conflict, but the result "
                     "fails tickets' own tests (below): the two sides do not fit together yet. Fix the merge "
                     "where they meet.\n\n" % cfg.main_branch)
    review = ""
    if snap.reviewed():
        review = ("## Lines to review\n\nBoth sides changed these lines of test files the same way, and git "
                  "took the change once:\n\n%s\n\n" % "\n".join(
                      "- %s: `%s` (merge base `%s`; the sum: `%s`)" % (path, row["line"], row["base"], row["sum"])
                      for path, rows in snap.reviewed().items() for row in rows))
    tests = mergegate.listing(list(plan or ()), run_dir)   # #82: short names; the full ids in a file
    return {"group": gid, "branch": branch, "worktree": g.cwd, "main": cfg.main_branch, "main_sha": main_sha,
            "conflicts": conflicts, "review": review,
            "tickets_json": json.dumps([{k: m.get(k) for k in ("id", "title", "objective")} for m in members],
                                       indent=2, ensure_ascii=False),
            "ruling": ruling, "feedback": shown, "ticket_tests": tests,
            "memory": agents.MEMORY_MARK, "project_memory": memory.project_path(cfg),
            "test_cmd": "python3 %s <ids>" % os.path.join(LOOP, "run_tests.py"),
            "result_path": os.path.join(run_dir, "result.json")}


def _merge_reset(g, pre):
    """#93: a detached HEAD at `pre` with no merge in progress and no tracked change; no branch moves."""
    g.run("merge", "--abort", check=False)
    g.run("checkout", "-q", "--force", "--detach", pre)


def reset_to(g, branch, start):
    """F-02: `git reset --hard start` in g's worktree (on `branch`), unless HEAD has moved to a
    commit that neither descends from `start` nor lies behind it (someone else moved the branch
    while the round ran): then BranchMoved, nothing reset."""
    if not (g.is_ancestor(start, "HEAD") or g.is_ancestor("HEAD", start)):
        raise BranchMoved("%s moved to %s, which does not descend from %s, the head this round started from; "
                          "nothing was reset" % (branch, (g.sha("HEAD") or "?")[:12], start[:12]))
    g.run("reset", "-q", "--hard", start)


def injection_page(pool, gid, text, then=None):
    """The user's page for an agent that judged the group's note a prompt injection (#52; the fixer's
    and, F-12, the merger's); returns 3."""
    pool.report("decision", gid, chain.with_behind("group %s: input from the web was NOT acted on - it looked like "
                "a prompt injection: %s%s" % (gid, text, then or ""), pool.snapshot(), gid),
                **pages.ask("%s: the fixer did not act on the web note (it looked like a prompt injection): "
                            "drop it?" % gid,
                            [pages.option("ack", "nothing was done; send the note again without the flagged "
                                                 "part if it was yours")],
                            "acting on input judged an injection is never automatic"))
    return 3


def _merge_event(pool, gid, text, rnd, **detail):
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            if rnd is not None:
                detail["round"] = rnd
            event(group, text, **detail)
            tx.put_group(group)
    try:
        pool.update(change, "group %s: %s" % (gid, text))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the merge step: %s" % exc, file=sys.stderr)


def _merge_page(pool, gid, branch, main_sha, why, kept, gate=None):
    """The merge step's decision page, for the main session (audience "main"); returns 3. `gate`
    (core.mergegate.Gate): the tickets' tests of the last merge, listed on the page (#74)."""
    lines = gate.lines() if gate is not None else []
    use = ("; or check a kept merge (`git show %s`), move %s to it (`git update-ref refs/heads/%s <kept sha> "
           "<head>`) and run `actl tickets ready %s`" % (kept[-1].split(" ")[0], branch, branch, gid)) if kept else ""
    pool.report("decision", gid, chain.with_behind(
        "group %s: merging main %s into %s needs the main session: %s%s\n%s%s is back on its head from before "
        "the merge. Write how the two sides combine as the note of `actl tickets ready %s --note ...` (the "
        "merger's ruling: it may name edits anywhere, and the tickets' own tests decide), or merge main into %s "
        "yourself and run `actl tickets ready %s`%s." % (
            gid, main_sha[:12], branch, why, "; merges kept under " + ", ".join(kept) if kept else "",
            "".join(l + "\n" for l in lines), branch, gid, branch, gid, use), pool.snapshot(), gid),
        audience="main", **pages.ask(
            "%s: main %s does not merge into %s by combining both sides: merge it again with a ruling?"
            % (gid, main_sha[:12], branch),
            [pages.option("group-ready", "the merger merges main again with your note as its ruling; the "
                                         "tickets' own tests decide whether its merge stands",
                          "Combine both sides: <how>"),
             pages.option("group-cancel", "the group's tickets are cancelled")],
            "a merge conflict is an engineering problem: the main session settles it, not the user"))
    return 3


def prompt_page(pool, gid, hand, role, kind, rnd, then=None):
    """D-147: `role`'s prompt is abnormally large (hand.too_large): one decision page for the main
    session (audience "main", core/promptsize.py's text; `kind` "fix" for a fix round, "merge" for a
    merge before the group's tickets) and a group event; returns PROMPT_TOO_LARGE."""
    where = "group %s" % gid + (" fix round %d" % rnd if kind == "fix" and rnd is not None else "")
    then = (then + " " if then else "") + (
        "The fix round was not counted and no regression was started; the group waits for "
        "`actl tickets rerun %s`." % gid if kind == "fix" else
        "The group's tickets do not start until the merge is made; `actl tickets ready %s` runs it again." % gid)
    text = promptsize.page_text(hand.too_large, role, where, then)

    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, "%s prompt too large: %s" % (role, promptsize.headline(hand.too_large, role, where)),
                  **({"round": rnd} if rnd is not None else {}))
            tx.put_group(group)
    pool.update(change, "group %s: %s prompt too large" % (gid, role))
    pool.report("decision", gid, chain.with_behind(text, pool.snapshot(), gid), audience="main",
                **promptsize.ask(gid, hand.too_large, role, kind, where))
    print("auto_fixer: %s" % promptsize.headline(hand.too_large, role, where), file=sys.stderr)
    return PROMPT_TOO_LARGE


def _page_keys(result):
    """question / options / recommendation of an agent's hand-in, only the keys present."""
    return {k: (result or {})[k] for k in pages.KEYS if k in (result or {})}


PATH_RE = re.compile(r"[\w./-]+\.\w+(?:::[\w.]+)?")


def blocked_tests(result, g, members, cfg=None):
    """#85: the tests a decision or blocked hand-in needs changed but the fixer may not change, as
    "path" or "path::Name": its `blocked_tests`, and every file a `group-ready` option's note names
    that is a test or case file no member lists in `updates_tests` (a note grants no test or case
    edit); only those that resolve at HEAD (core.cases.resolve: the file is there, a case named is
    defined in it). [] when none."""
    result = result if isinstance(result, dict) else {}
    refs = list(result.get("blocked_tests") or []) if isinstance(result.get("blocked_tests"), list) else []
    roots = casediff.test_roots(cfg) if cfg is not None else ()
    for o in result.get("options") if isinstance(result.get("options"), list) else []:
        if not isinstance(o, dict) or o.get("action") != "group-ready":
            continue
        for token in PATH_RE.findall(str(o.get("note") or "")):
            path = casediff.grant_ref(token)[0]
            shown = g.run("show", "HEAD:%s" % path, check=False)
            if not shown.ok:
                continue
            marked = bool(casediff.CASE_RE.search(shown.out))
            if marked or (casediff.is_test_path(path, roots) and edit_grant(path, members, None) is None):
                refs.append(token)
    out = []
    for entry in refs:
        (path, name), why = casediff.resolve(g, "HEAD", entry)
        ref = path + ("::" + name if name else "")
        if why is None and ref not in out:
            out.append(ref)
    return out


def blocked_text(gid, blocked):
    """The page lines of a decision whose fix needs tests the fixer may not change (#85)."""
    return ("Tests the fix needs changed, which the fixer may not change: %s. Answering this page with "
            "group-ready grants them to the next fixer (it may rewrite them; never delete, skip or remove a "
            "test), as `actl tickets ready %s --allow-test PATH[::Name]` would; or commit the change on int/%s "
            "yourself and run `actl tickets ready %s`." % (
                "; ".join(casediff.grant_text(b) for b in blocked), gid, gid, gid))


def blocked_ask(gid, blocked, result):
    """#85: the options of that page, built here (the fixer's own options cannot grant a test):
    group-ready (the grant; the fixer's group-ready note, if any, goes with it as the ruling),
    group-cancel, ack."""
    opts = (result or {}).get("options") if isinstance((result or {}).get("options"), list) else []
    note = next((str(o.get("note") or "") for o in opts if isinstance(o, dict) and o.get("action") == "group-ready"), "")
    return pages.ask(
        "%s: the fix needs %d test(s) changed that the fixer may not change: grant them to the next fixer?"
        % (gid, len(blocked)),
        [pages.option("group-ready", "grants the next fixer the test(s) listed on this page (rewrite only, no "
                                     "deletion or skip); fix rounds go back to 0", note[:pages.NOTE_MAX]),
         pages.option("group-cancel", "the group's ready and merged tickets are cancelled; the branch is kept",
                      "the fixer could not change the tests the fix needs"),
         pages.option("ack", "nothing is granted; commit the test change on int/%s yourself, then "
                             "`actl tickets ready %s`" % (gid, gid))],
        "the fixer reports these tests assert what a member ticket redefined; a grant lets it finish without a "
        "person editing tests, and every rewrite is listed on the landed page")


def bring_back(pool, repo, g, gid, branch, rnd, start, known):
    """The fixer's worktree is off `branch` (detached or on another branch): put the commits it
    made onto `branch` - fast-forward when `branch` still points at `start` and HEAD descends from
    it, else cherry-pick the commits no ref known before the run (`known`) reaches - and check
    `branch` out again. Returns True when they could not be brought back: HEAD is kept under
    refs/devloop/dropped/<gid>-r<rnd>, a decision page names it, the worktree is back on `branch`."""
    head = g.sha("HEAD")
    if head is not None and head != start and g.is_ancestor(start, head) and repo.sha(branch) == start:
        count = len(g.commits_not_in(head, [start]))
        if repo.move_ref(branch, head, start):
            _switch(g, branch)
            _brought_back(pool, gid, rnd, "fast-forward", count)
            return False
    new = g.commits_not_in(head, known) if head is not None else []
    if not new:
        _switch(g, branch)
        return False
    merges = [c for c in new if g.is_merge_commit(c)]
    g.run("checkout", "-q", "--force", branch)
    if merges:
        why = "its new commits include merge commit %s" % merges[0][:12]
    else:
        res = g.run("cherry-pick", *new, check=False)
        if res.ok:
            _brought_back(pool, gid, rnd, "cherry-pick", len(new))
            return False
        g.run("cherry-pick", "--abort", check=False)
        g.run("checkout", "-q", "--force", branch)
        lines = [l.strip() for l in (res.out + "\n" + res.err).splitlines() if l.strip()]
        why = "cherry-picking its %d new commit(s) onto %s failed: %s" % (
            len(new), branch, "; ".join([l for l in lines if "CONFLICT" in l or "error:" in l][:4])
            or (lines[-1] if lines else "rc %s" % res.rc))
    ref = "refs/devloop/dropped/%s-r%d" % (gid, rnd)
    g.run("update-ref", ref, head)
    pool.report("decision", gid, chain.with_behind("group %s: the fixer left %s and its commits could not be brought back "
                "onto it (%s); its HEAD %s is kept under %s" % (gid, branch, why, head[:12], ref), pool.snapshot(), gid))
    return True


def _switch(g, branch):
    """Check `branch` out again, keeping uncommitted changes when git can (the dirty check after
    sees them), dropping them when it cannot."""
    if not g.run("checkout", "-q", branch, check=False).ok:
        g.run("checkout", "-q", "--force", branch)


def _brought_back(pool, gid, rnd, how, count):
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, "fixer commits brought back onto the branch", how=how, commits=count, round=rnd)
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fixer's %d commit(s) brought back by %s" % (gid, count, how))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the brought-back commits: %s" % exc, file=sys.stderr)


case_mark = casediff.case_mark


def round_change(g, start, main, cfg=None, head=None):
    """The fix round's commits (start..HEAD, or start..`head`) as one core.cases.RoundChange, or
    None when there are none. When the round merged main, what came from main is left out
    (RoundChange). Test files are the project's (core.cases.is_test_path with the configured test
    roots of `cfg`)."""
    head = g.sha(head or "HEAD")
    if not head or head == start:
        return None
    merged = main if main and g.sha(main) and not g.is_ancestor(main, start) else None
    return casediff.RoundChange(g, start, head, also=merged,
                                roots=casediff.test_roots(cfg) if cfg is not None else ())


def test_changes(g, start, main, cfg=None):
    """What the fix round changed in acceptance cases and test files, as lines; [] when it changed
    none (round_change). The fixer may change neither (D-110), declared or not."""
    rc = round_change(g, start, main, cfg)
    return rc.findings() if rc is not None else []


# issue #58: what an allowed test change may never add (a skip or a disabled test, any test stack)
SKIP_RE = re.compile(r"@(unittest\.)?skip|\.skipTest\(|unittest\.skip|pytest\.(mark\.)?(skip|xfail)|expectedFailure"
                     r"|\b(it|test|describe|context)\.(skip|todo)\(|\bx(it|test|describe|context)\(|@Disabled|@Ignore"
                     r"|\bt\.Skip(Now|f)?\(")
TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+test", re.M)


def acceptance_item(ticket, ref):
    """The item of the ticket's acceptance list that `ref` names - its text as written (whitespace
    aside) or its 1-based number - or None."""
    items = [a for a in (ticket.get("acceptance") or []) if isinstance(a, str)]
    if isinstance(ref, int) and not isinstance(ref, bool) or (isinstance(ref, str) and ref.strip().isdigit()):
        k = int(ref)
        return items[k - 1] if 1 <= k <= len(items) else None
    want = " ".join(str(ref or "").split())
    return next((a for a in items if want and " ".join(a.split()) == want), None)


def edit_grant(path, members, declared):
    """Issue #58: why the fixer may change test file `path`, as {"path", "ticket", "acceptance",
    "by"}, or None. A member (a ticket merged into this group) that lists the file, or a folder
    holding it (a path ending in `/`, core.cases.entry_covers), in its `updates_tests` grants it
    ("updates_tests"); else a `test_updates` entry of the hand-in naming the file (or a folder
    holding it), a member and an item of that member's acceptance list ("declared"). The grant
    names the file itself."""
    for m in members or []:
        for entry in m.get("updates_tests") or []:
            if isinstance(entry, dict) and casediff.entry_covers(entry.get("path"), path):
                return {"path": path, "ticket": str(m.get("id")), "acceptance": str(entry.get("acceptance") or ""),
                        "by": "updates_tests"}
    by_id = {str(m.get("id")): m for m in members or []}
    for entry in declared if isinstance(declared, list) else []:
        if not isinstance(entry, dict) or not casediff.entry_covers(entry.get("path"), path):
            continue
        m = by_id.get(str(entry.get("ticket") or "").lstrip("#").strip())
        item = acceptance_item(m, entry.get("acceptance")) if m else None
        if item is not None:
            return {"path": path, "ticket": str(m.get("id")), "acceptance": item, "by": "declared"}
    return None


def _skips_or_removes(rc, path, text=None):
    """Why the round's own lines in `path` add a skip or a disabled test, or remove a test function
    (never the fixer's, whatever grants the file or case), or None."""
    if text is None:
        res = rc.git.run("show", "%s:%s" % (rc.new, path), check=False)
        if not res.ok:
            return "test file deleted, which the fixer may never do"
        text = res.out
    there = set(text.splitlines())
    hit = next((l.strip() for l in rc.lines(path, "+") if l in there and SKIP_RE.search(l)), None)
    if hit:
        return "skips or disables a test (%s), which the fixer may never do" % hit[:80]
    defs = {sign: sum(1 for l in rc.lines(path, sign) if TEST_DEF_RE.match(l)) for sign in "+-"}
    if defs["-"] > defs["+"]:
        mains = any(TEST_DEF_RE.match(l) for l in rc.dropped_main.get(path, []))
        return "removes a test%s, which the fixer may never do" % (" main added" if mains else "")
    return None


def case_grant(rc, path, name, ident, members, member_ids, declared, after):
    """Q1 (D-148 draft, A.0): (grant, why) for the round's change to acceptance case `name` (of
    ticket `ident`) in `path` that no person granted (audit_round). A `test_updates` entry naming the
    case, a member and one of that member's acceptance items word for word grants it ("case"), when
    the case belongs to a ticket that is not a member of the group (already landed). Never: a case
    that no longer exists, an added skip or a removed test in the file; a member's own case. grant
    None means refused, `why` (or None) says why."""
    if name is None:
        return None, None
    bad = _never(rc, path, name, after)
    if bad:
        return None, bad
    if ident in {str(m) for m in member_ids or []}:
        return None, "#%s is a member of this group: its own cases are never the fixer's" % ident
    by_id = {str(m.get("id")): m for m in members or []}
    tried = False
    for entry in declared if isinstance(declared, list) else []:
        if not isinstance(entry, dict) or casediff.grant_ref(entry) != (path, name):
            continue
        tried = True
        m = by_id.get(str(entry.get("ticket") or "").lstrip("#").strip())
        quote = entry.get("acceptance")
        items = [a.strip() for a in (m or {}).get("acceptance") or [] if isinstance(a, str)]
        if m is not None and isinstance(quote, str) and quote.strip() in items:
            return {"path": path, "case": name, "case_of": ident, "ticket": str(m.get("id")),
                    "acceptance": quote.strip(), "by": "case"}, None
    if tried:
        return None, ("its test_updates entry does not name a member ticket with one of that member's acceptance "
                      "items copied word for word")
    return None, None


def _never(rc, path, name, after):
    """Why the round's change to the test unit (path, name) is never the fixer's, whatever grants
    it, or None: a case that is gone, a deleted file, an added skip or a removed test."""
    if name is not None and (path, name) not in after:
        return "the case is gone, which the fixer may never do"
    return _skips_or_removes(rc, path)


def _marked(rc, path):
    """True when test file `path` carries a case mark at the round's start or end."""
    g = rc.git
    return any(casediff.CASE_RE.search(res.out) for res in (g.run("show", "%s:%s" % (rev, path), check=False)
                                                            for rev in (rc.old, rc.new)) if res.ok)


def _audit_units(g, start, main, cfg=None, members=(), declared=None, member_ids=None, allowed_tests=None,
                 head=None):
    """Audit a round and return (refused_lines, allowed, refused_units, rc)."""
    rc = round_change(g, start, main, cfg, head)
    if rc is None:
        return [], [], [], None
    if member_ids is None:
        member_ids = [m.get("id") for m in members or []]
    granted = allowed_tests or []
    refused, allowed, units = [], [], []
    after = casediff.case_definitions(rc.git, rc.new, rc.MARK) if rc.cases else {}
    for (path, name, ident), line in zip(rc.cases, rc.case_lines()):
        if name is not None and any(casediff.grant_covers(a, (path, name)) for a in granted):
            why = _never(rc, path, name, after)
            grant = None if why else {"path": path, "case": name, "case_of": ident, "by": "allow-test"}
        else:
            grant, why = case_grant(rc, path, name, ident, members, member_ids, declared, after)
        if grant is not None:
            allowed.append(grant)
        else:
            refused.append(line + (" (%s)" % why if why else ""))
            units.append((path, name, ident, why))
    for path in rc.tests:
        why = _never(rc, path, None, after)
        if any(casediff.grant_covers(a, (path, None)) for a in granted):
            grant = None if why else {"path": path, "case": None, "by": "allow-test"}
        else:
            if not why and _marked(rc, path):
                why = ("a verifier's acceptance case file (it carries a case mark) changed outside its acceptance "
                       "cases, which needs a person's grant (`tickets ready gN --allow-test %s` or `%s::<test name>`)" % (path, path))
            grant = None if why else edit_grant(path, members, declared)
        if why:
            refused.append(rc.test_line(path, why, counted=True))
            units.append((path, None, None, why))
        elif grant is None:
            msg = ("test file changed, and no member ticket lists it in updates_tests "
                   "or is named for it in test_updates with one of its acceptance items")
            refused.append(rc.test_line(path, msg, counted=True))
            units.append((path, None, None, msg))
        else:
            allowed.append(grant)
    return refused, allowed, units, rc


def audit_round(g, start, main, cfg=None, members=(), declared=None, member_ids=None, allowed_tests=None,
                head=None):
    """A round's commits (start..HEAD, or start..`head`) checked against D-110, issue #58 and Q1:
    (refused, allowed). Each test unit the round changed (core.cases.RoundChange: a case-marked
    definition, or a test file outside its acceptance cases) takes one road. A person's grant
    (`allowed_tests`, `tickets ready --allow-test` or a page's, core.cases.grant_covers) that covers
    the unit allows it ("allow-test") unless _never refuses it. Otherwise the agent's road: a case
    by case_grant; the rest of a file by a member's `updates_tests` or the declaration (edit_grant),
    never in a file that carries a case mark, and never what _never refuses. refused: lines naming
    each unit refused; allowed: the grant of each unit allowed. `member_ids` (default: the members'
    ids) are the group's tickets, whose own cases are never the agent's. Only the round's own changes
    count (round_change): what a merge took unchanged from main is main's, a conflict resolved with
    lines of its own and main's lines a merge dropped are the fixer's."""
    refused, allowed, _, _ = _audit_units(g, start, main, cfg, members, declared, member_ids, allowed_tests, head)
    return refused, allowed


TEST_EDIT_EVENT = casediff.TEST_EDIT_EVENT


def record_test_edits(pool, gid, rnd, allowed):
    """One group event naming every test file a fix round changed under issue #58."""
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, TEST_EDIT_EVENT, round=rnd, tests=allowed)
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fix round %d changed %d test file(s) under #58" % (gid, rnd, len(allowed)))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the fixer's test changes: %s" % exc, file=sys.stderr)


def drop_round(pool, g, gid, branch, rnd, start, main, kind, cfg=None):
    """A round whose hand-in is not `done` (decision, blocked, rejected, none) but whose branch moved
    past `start`: none of its commits stay. HEAD is kept under refs/devloop/dropped/<gid>-r<rnd>,
    `branch` goes back to `start` (uncommitted changes dropped too), one group event records it.
    Returns the sentence the round's page carries (it names what the commits changed in cases
    or tests, test_changes)."""
    head = g.sha("HEAD")
    found = test_changes(g, start, main, cfg)
    ref = "refs/devloop/dropped/%s-r%d" % (gid, rnd)
    reset_to(g, branch, start)
    g.run("update-ref", ref, head)
    count = len(g.commits_not_in(head, [start]))

    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, "fixer commits dropped", round=rnd, kind=kind, commits=count, ref=ref,
                  **({"tests": found[:10]} if found else {}))
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fixer's %d commit(s) dropped (hand-in %s)" % (gid, count, kind))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the dropped commits: %s" % exc, file=sys.stderr)
    return ("\nthe fixer's %d commit(s) of round %d were not kept (a %s hand-in keeps none): %s is back "
            "on %s, their HEAD %s is kept under %s%s" % (
                count, rnd, kind or "missing", branch, start[:12], head[:12], ref,
                ("; they also changed cases or tests: " + "; ".join(found[:10])) if found else ""))


def keep_clean_commits(pool, g, gid, branch, rnd, start, main, kind, cfg=None, members=(), declared=None,
                       member_ids=None, allowed_tests=None):
    """#86 / Q4 (D-148 draft; narrows D-115 item 1): a `decision` or `blocked` round with a clean
    tree whose branch moved past `start` keeps its clean commits. Each commit of start..HEAD is
    audited on its own (audit_round over its parent..itself); a merge commit or one the audit
    refuses is dropped. The clean prefix stays as it is; a later clean commit stays when it
    cherry-picks cleanly onto the kept ones. With nothing to keep this is drop_round. Otherwise,
    when something is dropped, HEAD is kept under refs/devloop/dropped/<gid>-r<rnd>; one group
    event lists kept and dropped commits, allowed test changes of kept commits are recorded
    (record_test_edits). Returns the sentence the round's page carries."""
    head = g.sha("HEAD")
    commits = g.out("rev-list", "--reverse", "--topo-order", "%s..%s" % (start, head)).split()
    verdicts = []
    for c in commits:
        if g.is_merge_commit(c):
            verdicts.append((c, ["a merge commit"], []))
            continue
        refused, allowed = audit_round(g, c + "^", main, cfg, members, declared, member_ids, allowed_tests, head=c)
        verdicts.append((c, refused, allowed))
    if not g.is_ancestor(start, head) or not any(not refused for _, refused, _ in verdicts):
        return drop_round(pool, g, gid, branch, rnd, start, main, kind, cfg)
    kept, dropped, edits, prefix = [], [], [], True
    ref = "refs/devloop/dropped/%s-r%d" % (gid, rnd)
    for c, refused, allowed in verdicts:
        if refused:
            if prefix:
                reset_to(g, branch, g.sha(c + "^"))
                g.run("update-ref", ref, head)
                prefix = False
            dropped.append({"sha": c, "why": refused[0]})
        elif prefix:
            kept.append({"sha": c})
            edits += allowed
        elif g.run("cherry-pick", c, check=False).ok:
            kept.append({"sha": c, "as": g.sha("HEAD")})
            edits += allowed
        else:
            g.run("cherry-pick", "--abort", check=False)
            dropped.append({"sha": c, "why": "does not cherry-pick cleanly onto the kept commits"})
    if edits:
        record_test_edits(pool, gid, rnd, edits)

    def subject(c):
        return "%s %s" % (c[:12], (g.out("log", "-1", "--format=%s", c) or "").strip()[:60])

    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            event(group, "fixer commits kept from a %s hand-in" % kind, round=rnd, kept=kept, dropped=dropped,
                  **({"ref": ref} if dropped else {}))
            tx.put_group(group)
    try:
        pool.update(change, "group %s: %d fixer commit(s) kept, %d dropped (hand-in %s)" % (
            gid, len(kept), len(dropped), kind))
    except osx.OSFailure as exc:
        print("auto_fixer: could not record the kept commits: %s" % exc, file=sys.stderr)
    text = "\n%d of the fixer's %d commit(s) of round %d are kept on %s (the audit refuses nothing in them): %s" % (
        len(kept), len(commits), rnd, branch, "; ".join(
            subject(k["sha"]) + (" (cherry-picked as %s)" % k["as"][:12] if k.get("as") else "") for k in kept))
    if dropped:
        text += "; %d dropped: %s; the round's HEAD %s is kept under %s" % (
            len(dropped), "; ".join("%s: %s" % (subject(d["sha"]), d["why"]) for d in dropped[:10]), head[:12], ref)
    return text + ". The decision below is about what is still red at %s's new head." % branch


REFUSAL_DIFF_LINES = 15
REFUSAL_DIFF_CHARS = 800
_HUNK_HDR_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_ASSERT_RE = re.compile(r"\b(?:assert\w*|expect)\s*\(|\bassert\b")
_SKIP_ANY_RE = re.compile(SKIP_RE.pattern + r"|\b(?:test|it|describe)\.skip\s*\(|\bx(?:it|test|describe)\s*\(")
_STRONG_MATCHER_RE = re.compile(r"\b(?:assertEqual|assert_equal|assertDictEqual|assertListEqual|toBe|toEqual|toStrictEqual)\b")
_WEAK_MATCHER_RE = re.compile(r"\b(?:assertIn|assertTrue|assertIsNotNone|assertIsInstance|toContain|toBeTruthy|toBeDefined)\b")
_TOL_RE = re.compile(r"\b(abs_tol|rel_tol|delta|atol|rtol|places)\s*=\s*([0-9]+(?:\.[0-9]+)?)")


def _unit_claim(path, name, members, declared):
    """Member ticket and acceptance item claimed for (path, name), quoted word for word, or 'none claimed'."""
    by_id = {str(m.get("id")): m for m in members or []}
    for entry in declared if isinstance(declared, list) else []:
        if not isinstance(entry, dict):
            continue
        match = casediff.grant_ref(entry) == (path, name) if name else casediff.entry_covers(entry.get("path"), path)
        if not match:
            continue
        tid = str(entry.get("ticket") or "").lstrip("#").strip()
        raw_acc = entry.get("acceptance")
        m = by_id.get(tid)
        acc = acceptance_item(m, raw_acc) if m else None
        if acc is not None:
            return '#%s "%s"' % (tid, acc)
        if isinstance(raw_acc, str) and raw_acc.strip():
            return '#%s "%s"' % (tid or "?", raw_acc.strip())
    for m in members or []:
        for entry in m.get("updates_tests") or []:
            if isinstance(entry, dict) and casediff.entry_covers(entry.get("path"), path):
                acc = str(entry.get("acceptance") or "").strip()
                return '#%s "%s"' % (m.get("id"), acc) if acc else '#%s (updates_tests)' % m.get("id")
    return "none claimed"


def _def_span(git, rev, path, name):
    """(start_line, end_line) of Python def/class `name` in rev:path, or None."""
    res = git.run("show", "%s:%s" % (rev, path), check=False)
    if not res.ok:
        return None
    try:
        tree = ast.parse(res.out)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node.lineno, getattr(node, "end_lineno", node.lineno)
    return None


def _unit_hunks(git, start, head, path, name):
    """Unified diff hunks of (path, name) between start and head, as a list of lines."""
    patch = git.out("diff", "--no-renames", "-U2", start, head, "--", path)
    lines = patch.splitlines()
    idx = next((i for i, l in enumerate(lines) if l.startswith("@@ ")), None)
    if idx is None:
        return []
    hunks, cur = [], []
    for l in lines[idx:]:
        if l.startswith("@@ ") and cur:
            hunks.append(cur)
            cur = [l]
        else:
            cur.append(l)
    if cur:
        hunks.append(cur)
    if name is None or not path.endswith(".py"):
        return [l for h in hunks for l in h]
    new_span = _def_span(git, head, path, name)
    old_span = _def_span(git, start, path, name)
    if not new_span and not old_span:
        return [l for h in hunks for l in h]
    kept = []
    for h in hunks:
        m = _HUNK_HDR_RE.match(h[0])
        if not m:
            continue
        o1, oc = int(m.group(1)), int(m.group(2) or 1)
        n1, nc = int(m.group(3)), int(m.group(4) or 1)
        o_hit = old_span and not (o1 + max(oc, 1) - 1 < old_span[0] or o1 > old_span[1])
        n_hit = new_span and not (n1 + max(nc, 1) - 1 < new_span[0] or n1 > new_span[1])
        if o_hit or n_hit:
            kept.extend(h)
    return kept or [l for h in hunks for l in h]


def _cap_hunk(hunk_lines):
    """The hunk lines indented for a page, cut at REFUSAL_DIFF_LINES lines / REFUSAL_DIFF_CHARS."""
    if not hunk_lines:
        return "(no diff)"
    cut = hunk_lines[:REFUSAL_DIFF_LINES]
    text = "\n".join("    " + l for l in cut)
    truncated = len(hunk_lines) > REFUSAL_DIFF_LINES
    if len(text) > REFUSAL_DIFF_CHARS:
        text = text[:REFUSAL_DIFF_CHARS - 16].rstrip()
        truncated = True
    return text + ("\n    ... (truncated)" if truncated else "")


def _edit_flags(rc, hunk_lines, path, why):
    """Mechanical deletes/skips/loosens summary, or 'not detected'."""
    if hunk_lines:
        plus = [l[1:] for l in hunk_lines if l.startswith("+") and not l.startswith("+++")]
        minus = [l[1:] for l in hunk_lines if l.startswith("-") and not l.startswith("---")]
    else:
        plus, minus = rc.lines(path, "+"), rc.lines(path, "-")
    flags = []
    if why and any(k in why for k in ("gone", "deleted", "removes a test")):
        flags.append("deletes test/case")
    rem_a = sum(1 for l in minus if _ASSERT_RE.search(l))
    add_a = sum(1 for l in plus if _ASSERT_RE.search(l))
    if rem_a > add_a:
        flags.append("deletes assertion (%d removed vs %d added)" % (rem_a, add_a))
    if any(_SKIP_ANY_RE.search(l) for l in plus):
        flags.append("skips test")
    if any(_STRONG_MATCHER_RE.search(l) for l in minus) and any(_WEAK_MATCHER_RE.search(l) for l in plus):
        flags.append("loosens matcher")
    old_tol, new_tol = {}, {}
    for l in minus:
        for k, v in _TOL_RE.findall(l):
            old_tol.setdefault(k, []).append(float(v))
    for l in plus:
        for k, v in _TOL_RE.findall(l):
            new_tol.setdefault(k, []).append(float(v))
    for k in set(old_tol) & set(new_tol):
        if (k == "places" and min(new_tol[k]) < max(old_tol[k])) or (
                k != "places" and max(new_tol[k]) > min(old_tol[k])):
            flags.append("loosens tolerance (%s)" % k)
            break
    return ", ".join(flags) if flags else "not detected"


def _round_hard_hits(cfg, rc, git, start, head):
    """board/config.json hard_block hits (mergegate.hard_hits) of the round's own added lines."""
    if cfg is None or (not cfg.hard_paths and not cfg.hard_patterns):
        return []
    paths = sorted(rc.own) if rc.own is not None else casediff._names(
        git.out("diff", "--name-only", "--no-renames", "-z", start, head))
    edits = {p: rc.lines(p, "+") for p in paths}
    return mergegate.hard_hits(cfg, edits)


def _refusal_checklist(gid, rc, g, start, head, cfg, members, declared, units):
    """#98: (text, refs) for the refusal page: the round's hard_block hits, then per refused unit
    its claim (_unit_claim), deletes/skips/loosens flags (_edit_flags), grant command and diff."""
    hits = _round_hard_hits(cfg, rc, g, start, head)
    hb_line = ("hard_block: " + "; ".join(hits[:10]) + (" (+%d more)" % (len(hits) - 10) if len(hits) > 10 else "")
               if hits else "hard_block: none")
    lines = [hb_line, "Review checklist (%d refused unit(s)):" % len(units)]
    refs = []
    for path, name, _, why in units:
        ref = path + ("::" + name if name else "")
        refs.append(ref)
        hunk = _unit_hunks(g, start, head, path, name)
        lines.extend([
            "- %s%s" % (ref, " (%s)" % why if why else ""),
            "  claim: %s" % _unit_claim(path, name, members, declared),
            "  flags: %s" % _edit_flags(rc, hunk, path, why),
            "  grant: actl tickets ready %s --allow-test %s" % (gid, shlex.quote(ref)),
            "  diff:\n%s" % _cap_hunk(hunk),
        ])
    return "\n".join(lines), refs


def refuse_test_changes(pool, g, gid, branch, rnd, start, main, cfg=None, members=(), declared=None,
                        member_ids=None, allowed_tests=None):
    """Issue #36 / D-110 / #58 / Q1 / #98: check a `done` round against its real diff (audit_round).
    When it changed a case, or a test the rules do not allow, keep the round's HEAD under
    refs/devloop/refused/<gid>-r<rnd>, put `branch` back on `start`, write one decision page with
    the review checklist and return True (the group stops). Case and test changes the rules allow
    are recorded (record_test_edits)."""
    found, allowed, units, rc = _audit_units(g, start, main, cfg, members, declared, member_ids, allowed_tests)
    if not found:
        if allowed:
            record_test_edits(pool, gid, rnd, allowed)
        return False
    head = g.sha("HEAD")
    ref = "refs/devloop/refused/%s-r%d" % (gid, rnd)
    checklist, refs = _refusal_checklist(gid, rc, g, start, head, cfg, members, declared, units)
    reset_to(g, branch, start)
    g.run("update-ref", ref, head)
    grant_cmd = "actl tickets ready %s %s" % (gid, " ".join("--allow-test %s" % shlex.quote(r) for r in refs))
    pool.report("decision", gid, chain.with_behind(
        "group %s: fix round %d refused: its commits change acceptance cases or tests, which the fixer may "
        "not change (only an old test a member ticket's acceptance item redefines, listed in that ticket's "
        "updates_tests or declared in test_updates; what a merge took unchanged from main is main's, but a "
        "conflict resolved in a test file counts): %s; %s is back on %s, the round's HEAD %s is kept under %s\n%s"
        % (gid, rnd, "; ".join(found[:10]), branch, start[:12], head[:12], ref, checklist), pool.snapshot(), gid),
        **pages.ask("%s: fix round %d changed %d protected test unit(s): grant, fix in code, or cancel?"
                    % (gid, rnd, len(units)),
                    [pages.option("group-ready", "fix in code: the next fixer starts from the branch before this round",
                                  "Fix again in code. Change no acceptance case, and a test only where a "
                                  "member ticket's acceptance item redefines what it asserts (listed in "
                                  "updates_tests or declared in test_updates); if another test is wrong, hand "
                                  "in a decision."),
                     pages.option("group-cancel", "cancel: the group's tickets are cancelled"),
                     pages.option("ack", "nothing is granted by this answer; to let the next fixer rewrite "
                                         "the tests, run: %s" % grant_cmd)],
                    "fix in code unless the checklist shows a member ticket legitimately redefines that test"))
    return True


def _latest_note(group):
    """Latest non-rejected note entry on `group`, or None."""
    for entry in reversed((group or {}).get("notes") or []):
        if not entry.get("rejected"):
            return entry
    return None


def _mark_rejected_note(pool, gid, reason):
    """Mark the latest non-rejected note on `gid` as rejected if it came via web."""
    def change(tx):
        group = tx.data.groups.get(gid)
        notes = (group or {}).get("notes") or []
        for entry in reversed(notes):
            if not entry.get("rejected"):
                if entry.get("via") == "web":
                    entry["rejected"] = True
                    if reason:
                        entry["rejected_reason"] = str(reason)
                    tx.put_group(group)
                return
    pool.update(change, "group %s: mark rejected web note" % gid)


def ruling_section(group):
    """The prompt section for the group's latest non-rejected user note ("" without one)."""
    last = _latest_note(group)
    if last is None:
        return ""
    text = agents.web_guarded(last["text"]) if last.get("via") == "web" else last["text"]
    return ("## The user's ruling for this group\n\n%s\n\n"
            "This ruling is the only thing that allows you to go beyond the tickets' text: where it says so, "
            "you may change code in a way a frozen ticket does not say. It never allows changing a test or "
            "an acceptance case.\n" % text)


def grants_section(group):
    """The prompt section for the tests a person granted this group's fixer (`tickets ready gN
    --allow-test`, or a page answered with its grant), each as core.cases.grant_text, "" without any."""
    refs = []
    for a in group.get("allow_tests") or []:
        text = casediff.grant_text(a)
        if casediff.grant_ref(a)[0] and text not in refs:
            refs.append(text)
    if not refs:
        return ""
    return ("## Tests the main session lets you change\n\n%s\n\nYou may rewrite these, each only as far as its "
            "line says, to what the tickets say now, without declaring them; never delete, skip or disable one or "
            "remove a test. Each change is recorded and shown to the user.\n" % "\n".join("- " + r for r in refs))


def _record_cost(pool, gid, cost):
    if cost is None:         # nothing ran (no slot, or no command could take the prompt, #82): no row
        return

    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None:
            group.setdefault("cost", []).append(cost)
            tx.put_group(group)
    try:
        pool.update(change, "group %s: fixer cost" % gid)
    except osx.OSFailure:
        pass


def quota_mark(until, text):
    """The group's "waiting" mark while its fixer waits for a quota reset (the issuer's shape)."""
    return {"reason": "quota", "since": osx.now(),
            "until": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(until)), "text": (text or "")[:200]}


def quota_hook(pool, gid, guard=None):
    """agents.start's on_quota for the fixer: before the wait the run's row goes into the group's
    cost with the "waiting" mark and an event; after it the mark goes and an event says so.
    `guard` notes the branch head as the wait begins (#69)."""
    def on_quota(phase, row=None, until=None, text=None):
        if phase == "wait":
            if guard is not None:
                guard.waiting()
            mark = quota_mark(until, text)

            def change(tx):
                group = tx.data.groups.get(gid)
                if group is not None:
                    if row is not None:   # None: every command was cooling, nothing ran
                        group.setdefault("cost", []).append(row)
                    group["waiting"] = mark
                    event(group, "waiting for quota", until=mark["until"],
                          **({"role": row.get("role")} if row else {}))
                    tx.put_group(group)
            pool.update(change, "group %s: fixer waiting for quota" % gid)
        else:
            _drop_waiting(pool, gid, "quota wait over")
    return on_quota


def _drop_waiting(pool, gid, what=None):
    """Remove the group's "waiting" mark (with event `what` when given); no-op without one."""
    def change(tx):
        group = tx.data.groups.get(gid)
        if group is not None and ("waiting" in group or what):
            group.pop("waiting", None)
            if what:
                event(group, what)
            tx.put_group(group)
    pool.update(change, "group %s: %s" % (gid, what or "quota wait dropped"))


def take_lock(cfg, gid):
    """The group's fixer lock (core.ticketlock): its fd, kept open until this process exits, or
    None when another process still holds it after LOCK_TRIES tenths of a second (the controller
    takes it for a moment when it looks at it)."""
    for _ in range(LOCK_TRIES):
        fd = ticketlock.take_fixer(cfg, gid)
        if fd is not None:
            return fd
        time.sleep(0.1)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--group", required=True)
    ap.add_argument("--report", help="regression.py --out file (a fix round)")
    ap.add_argument("--round", type=int, help="the fix round (default: the group's fix_round)")
    ap.add_argument("--merge-main", metavar="SHA",
                    help="#75: merge this main sha into the open group's branch before its tickets start")
    args = ap.parse_args(argv)
    if bool(args.report) == bool(args.merge_main):
        ap.error("give --report (a fix round) or --merge-main SHA, not both")
    def on_signal(signum, frame):
        raise agents.Interrupted("signal %d" % signum)
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    live = []
    pool = None
    cfg = fixer_name = None
    claim = os.environ.pop(CLAIM_ENV, None) or None    # no agent inherits it
    try:
        cfg = Config()
        if take_lock(cfg, args.group) is None:
            print("auto_fixer: another fixer of %s holds %s; this one does nothing" % (
                args.group, ticketlock.fixer_path(cfg, args.group)), file=sys.stderr)
            return STEPPED_ASIDE
        pool = pool_for(cfg)
        if args.merge_main:
            fixer_name = "fixer-" + args.group
            inflight.put(cfg, fixer_name, {"kind": "merge", "stamp": osx.stamp(), "group": args.group,
                                           "main": args.merge_main, "result": None})
            return merge_before_start(cfg, pool, args.group, args.merge_main, live)
        report = osx.read_json(args.report, {}) or {}
        grp = pool.snapshot().groups.get(args.group) or {}
        rnd = args.round if args.round is not None else int(grp.get("fix_round") or 0)
        guard = Guard(pool, args.group, rnd, claim)
        guard.await_claim()
        fixer_name = "fixer-" + args.group
        inflight.put(cfg, fixer_name, {
            "kind": "fixer", "stamp": osx.stamp(), "group": args.group,
            "round": rnd, "max_rounds": cfg.max_rounds, "result": None})
        return fix(cfg, pool, args.group, report, live, args.round, report_path=args.report, guard=guard)
    except Superseded as exc:
        print("auto_fixer: %s; this fixer starts no agent and changes nothing" % exc, file=sys.stderr)
        return STEPPED_ASIDE
    except BranchMoved as exc:
        print("auto_fixer: %s; no fixer agent: verify again" % exc, file=sys.stderr)
        return VERIFY_AGAIN
    except agents.Interrupted:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        waited = any(getattr(p, "sleeping", False) for p in live)
        for p in list(live):
            try:
                row = p.stop()
                if row is not None and pool is not None:
                    _record_cost(pool, args.group, row)
            except Exception as exc:
                print("auto_fixer: could not record the fixer's cost: %s" % exc, file=sys.stderr)
        if pool is not None and not waited:   # #68: a mark left by a wait tells the controller no agent ran
            try:
                _drop_waiting(pool, args.group)
            except Exception as exc:
                print("auto_fixer: could not clear the group's quota wait: %s" % exc, file=sys.stderr)
        return 4
    except osx.OSFailure as exc:
        print("auto_fixer: %s" % exc, file=sys.stderr)
        return 2
    finally:
        if fixer_name is not None:
            inflight.drop(cfg, fixer_name)


if __name__ == "__main__":
    sys.exit(main())
