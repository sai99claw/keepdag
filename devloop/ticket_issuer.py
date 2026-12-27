#!/usr/bin/env python3
"""ticket_issuer --id N --target int/gK : take one ticket from "running" to "merged".

Started only by ticket_controller. Per round (at most devloop.max_rounds rounds that were not
free - a round that ended on a merge conflict with the group (at step 6, or replaying the
ticket's own commits at round start in step 0), on a revision that changed the round's work (the
ticket's brief or its cases, made while the round ran), or on a blocked worker whose failing ids
passed when devloop ran them, or on a red check that ended unmeasured (the test interface could
not run the cases), or on a case or unit run whose failing rows only did not run or finish (or
that its time limit cut: 'unfinished'), or whose only problem was the red check rejecting the verifier's cases is free - and at most 2 x max_rounds rounds in all; whole run at most
devloop.issuer_timeout_seconds (time waiting for a machine slot or for a usage limit to reset,
and the test runs of a free 'unfinished' round that a test limit cut, not counted, #78)):

  0. t/<N>-cases and t/<N> are put on the target's current head with only the ticket's own
     commits (everything uncommitted - tracked changes and untracked files git does not
     ignore - committed first with wip_commit; branch_base and 'rebased', D-098);
     a replay that conflicts ends the round before any agent: the branch restarts at its start
     point, its old head kept under refs/devloop/before-rebase/ ('rebase conflict')
  1. worker (+ verifier while the ticket has no cases yet) work in their own worktrees; while
     the issuer waits for them (and for the reviewer in step 5) it reads the ticket every
     devloop.poll_seconds, and a revision that changes the round's work stops the round's agents
     and ends the round, free; the same check runs after the hand-ins and right before step 6.
     A verifier whose branch changes a path that is not a test (core.cases.is_test_path with
     the project's test roots) is refused: the round ends with that feedback, no red check.
     A revision that throws the cases out (cases_wrong) also drops t/<N>-cases (kept under
     refs/devloop/dropped/t<N>-cases-thrown-<n>) and its clone, once the verifier stopped
  2. the verifier's branch is merged into the ticket branch; from round 2 on (cases recorded
     when the round started, not thrown out since) the ticket branch must define the verifier's
     acceptance cases exactly as the cases branch does (case_definitions), except the cases the
     worker declared in its hand-in's cases_changed (D-110: sure the case itself is wrong; kept
     in the ticket's cases["changed"]; an entry names a case by its exact name, alone or as a
     part of Class.method / a dotted or path::Class id), else the round ends
  3. hard_block check on what the ticket changes
  4. the verifier's cases run on the ticket branch, then the worker's unit tests, then the existing
     tests that name what the ticket changed (run_cases; each within budget(), keeping time for 6);
     a red unit or affected test is run again on the ticket's base, and one red there before the
     ticket is not held against it (base_failures; a unit test red on the base pages its group
     once, note_base_red, #64). After a free 'unfinished' round the cases and unit tests resume:
     the ids that passed in it are carried over unless the files changed since cover them, and
     only the rest run (gate_run, carried_over, #77); the same test limit cutting a gate in
     devloop.max_unfinished_rounds rounds in a row stops the ticket (timeout) with one page that
     suggests a larger tests.timeout_seconds.run (stop_unfinished). A red run ends the round
     here: the worker gets it next round and no reviewer runs (D-148 item 5)
  5. reviewer, only after a green step 4 and when the ticket asks for one; it only reads: a
     reviewer that left the worktree on another commit or dirty has that discarded (HEAD kept
     under refs/devloop/dropped/t<N>-review-r<R>) and the round ends with that feedback; a
     rejection sends the worker back, and its change runs steps 4 and 5 again next round
     (the project phase, core/phase.rules read at each round start, can turn the verifier and
     its red check (step 1, 4) and the reviewer off: explore runs neither, D-114)
  6. the ticket branch takes in the latest target and moves the target forward (compare-and-swap;
     if another ticket moved it first, take it in again); what it took in is tested with the
     cases and the unit tests only, the advisory runs of step 4 are left to the group regression

A step that fails becomes feedback for the next round. A worker or verifier that thinks the
ticket is wrong hands in {"kind": "revise", "reason": R}; the issuer runs the opener's revision
itself (ticket_creator.revise, source worker | verifier, in the issuer's own environment, charged
to its deadline, no machine slot) - the worker's before the verifier is waited for, the
verifier's only when the worker's did not revise or ended UNCHANGED. REVISED ends the round as a
work-changing revision (free); UNCHANGED ends it unmerged and free with the opener's note as
feedback; ESCALATED leaves the ticket stuck (decision; the opener's page is the page); a failed
revision or a hand-in without "reason" is counted feedback. A revision the opener handed in but
nobody wrote into the pool (its ticket_creator.py was stopped meanwhile) is written in by the
issuer before the next round starts. When the red check rejects the same case for the same
reason in devloop.max_same_red_checks rounds in a row, the issuer runs the opener's revision the
same way (source "red check") instead of sending the cases back again; REVISED and ESCALATED end
the round as above, UNCHANGED or a failed revision add a line to the red check's feedback.
Out of rounds, out of
time, hard_block, environment, or a question only the user can answer -> the ticket is "stuck"
and the main session gets one page. A worker's blocked hand-in gets one decision page, unless
a revise escalated in that round (its page is the page); a verifier that finished that round
has its cases saved first when they pass the red check and no revision since the round start
changed the brief or threw the cases out (F-18b), so a retry starts no verifier. Every stuck write
keeps the cost rows of the round under way (U5). A worker's done hand-in that declares
tests_changed records it as one 'worker changed existing tests' event (F-14b). When the blocked hand-in
names "failing" test ids, devloop runs them on the ticket branch first: when they pass, the block
was the agent's own environment, the round is free (agent_env) and the worker runs again next
round on the next command of its chain.

An abnormally large prompt (D-147): a worker, verifier or reviewer whose prompt is over
devloop.prompt_max_bytes, or that no command of its chain can take (agents Hand.too_large, known at
its start or from its adapter's refusal), stops the round at once: the round's other agents are
stopped, the round is not counted (round back by one), nothing is retried, and the ticket is stuck
(reason "prompt") with one decision page for the main session (audience "main", core/promptsize.py).
When it was the reviewer, the worker's work is kept ('kept_work': the branch head and the brief):
a retry of the unchanged ticket on that same head starts with the worker's part done, so only the
verifier (when the ticket has no cases) and the reviewer run.

An agent whose last command hits the account's usage limit does not lose the round: the issuer
waits for the reset (agents.quota_wait), its ticket stays "running" with a "waiting" mark and the
run's cost row (outcome "quota"), and the agent runs again (D-091).

Exit: 0 merged · 1 stuck (reported) · 2 refused (wrong state / usage / another issuer of the
ticket holds its lock <worktrees>/locks/issuer-<N>.lock), or the ticket is no longer this issuer's
(not running under the stamp written at the claim: nothing more is written, no branch moves) ·
4 interrupted or handed off (left "ready" so the controller dispatches it again).

A handoff request (`tickets.py handoff N`, the ticket's 'handoff' mark) is read from the local
pool checkout right after a round starts, right before every agent command starts, and every
devloop.poll_seconds while an agent runs or waits for a quota reset or a parked chain: the
issuer stops the round's agents, commits what is uncommitted in t<N> and t<N>-cases as a WIP
commit, appends a handoff note to the ticket's feedback and leaves it "ready" with the round not
counted (exit 4).

A fresh request (`tickets.py handoff N --fresh`, "fresh": true in the mark) is met at the same
check points and stops the round's agents the same way; the issuer then commits what is
uncommitted in t<N> and t<N>-cases, keeps each of those branches under
refs/devloop/dropped/t<N>[-cases]-r<R>, removes their worktrees and the throwaway folders
red-t<N> and rebase-t<N>-cases, deletes both branches and leaves the ticket "ready" at round 0
with no cases, so the next dispatch starts it from its target's head (exit 4). A step of that
cleanup that cannot be done leaves the ticket stuck (env) with one env page; the refs stay.

When every command of an agent's chain is parked and the earliest reset is more than
devloop.handoff_wait_minutes away or never comes (agents.LongWait), the issuer hands the ticket off
the same way by itself (event 'handed off' with auto true) and marks it 'parked' {role, since,
until, text, commands}, so the controller holds it until a command of that chain is free; a park
that needs a login also writes one env page, unless the local pool already holds an unread
"login-<key>" page for each such command (F-13; agents._park_login writes it only in the project
whose run parked the account, and it closes by itself), which `tickets login-ok` of one of those
commands acks (a no_credit park never hands a ticket off). `tickets ready N`, `tickets approve` and a user
decision drop the mark.

The round counters (free rounds, the unmeasured and same-red streaks) read the ticket's round_log,
one entry per fed-back round of the current run, written with each 'feedback' event; a ticket
written before round_log existed is read from its history (kept to 50 events).
"""

import argparse
import ast
import hashlib
import json
import os
import re
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import affected as affected_mod  # noqa: E402
from core import agents, chain, cooldown, envpages, inflight, logtail, memory, merged, noreverify, osx, pages, phase, promptsize, sandbox, slots, testrun, ticketlock, worktrees  # noqa: E402
from core.cases import CASE_RE, blob, case_definitions, case_mark, changed_beyond_cases, changed_definitions, entry_covers, grant_ref, is_test_path, test_roots  # noqa: E402,F401
from core.config import SIMPLE_CHAINS, Config, aggressive_parallel_now, pool_for  # noqa: E402
from core.gitx import Git, GitError, TreeInUse  # noqa: E402
from core.pool import event, page_in  # noqa: E402
import ticket_creator  # noqa: E402

LOOP = os.path.dirname(os.path.abspath(__file__))


class Interrupted(Exception):
    pass


class HandoffRequested(Exception):
    """The ticket carries a 'handoff' request (tickets.py handoff N): raised at a check point.
    Not an OSFailure, so no handler on the way swallows it."""

    def __init__(self, request):
        super().__init__("handoff requested")
        self.request = request


DEVLOOP_WHO = {"GIT_AUTHOR_NAME": "devloop", "GIT_AUTHOR_EMAIL": "devloop@localhost",
               "GIT_COMMITTER_NAME": "devloop", "GIT_COMMITTER_EMAIL": "devloop@localhost"}


def abort_in_progress(g):
    """Abort a merge, rebase, cherry-pick or revert in progress in Git `g`'s worktree. Its callers
    run once the ticket's agents in that worktree have ended (kill_tree waits for their process
    groups), so an index.lock left there is stale: a git stopped by SIGTERM can leave it (measured,
    git 2.43, `git commit` of a stopped worker), and every later git command there would fail.
    The same holds for the worktree's HEAD.lock and the lock of the branch it is on (#47: measured,
    git 2.39, refs/heads/t/<N>.lock left by a stopped `git commit` in 1 of 300 stops)."""
    names = ["index.lock", "HEAD.lock"]
    ref = g.run("symbolic-ref", "-q", "HEAD", check=False)
    if ref.ok and ref.out.strip().startswith("refs/heads/"):
        names.append(ref.out.strip() + ".lock")
    for name in names:
        res = g.run("rev-parse", "--path-format=absolute", "--git-path", name, check=False)
        lock = res.out.strip() if res.ok else ""
        if lock and os.path.isfile(lock):
            try:
                os.remove(lock)
            except OSError:
                pass
    for op in ("merge", "rebase", "cherry-pick", "revert"):
        g.run(op, "--abort", check=False)


def wip_commit(path, message):
    """Abort an operation in progress in the worktree at `path`, then commit everything left
    uncommitted (tracked changes and untracked files git does not ignore) as devloop. Returns the
    new commit's sha, or None when nothing was uncommitted."""
    g = Git(path)
    abort_in_progress(g)
    if not g.out("status", "--porcelain"):
        return None
    g.run("add", "-A")
    g.run("commit", "-q", "-m", message, env=DEVLOOP_WHO)
    return g.sha("HEAD")


def handoff_note(reason, r, runs, trees):
    """The handoff note: `runs` is [(role, argv, model, state, log)] for every agent run of the
    round (state 'running', 'waiting (for quota until <stamp>)' or 'finished'), `trees` is [(branch, sha or None)]."""
    out = ["reason: %s" % (reason or "(none given)")]
    if not runs:
        out.append("no agent ran in round %d" % r)
    for role, argv, model, state, log in runs:
        tail = logtail.tail(log, 20) if log else ""
        out.append("%s: %s, model %s, %s; last 20 lines of its log:" % (
            role, agents.command_name(argv) if argv else "(no command)", model or "(none)", state))
        out.append(tail if tail else "(no log)")
    for branch, sha in trees:
        out.append("%s: %s" % (branch, "WIP commit %s" % sha[:12] if sha else "nothing uncommitted"))
    return "\n".join(out)


class NotOwned(Exception):
    """The ticket is no longer running under this issuer's claim stamp."""
    def __init__(self, ident, state):
        super().__init__("#%s is no longer this issuer's ticket (state %s)" % (ident, state))
        self.state = state


PASSING_CASES_SHOWN = 3       # cases quoted when cases already pass before the change
PASSING_LOG_LINES = 5         # log lines quoted per such case
PASSING_SOURCE_LINES = 30     # lines of the case's definition quoted
RED_CHECK_TAIL_LINES = 15     # as on the release-failed page (core/release.py FAILURE_TAIL_LINES)


# the pre-merge runs whose answer is advisory (#59): only a test that ran and failed counts there
# (the base reruns too: only a test that ran and failed on the base was red there, #64)
ADVISORY_RUNS = ("affected", "affected-base", "selected", "selected-base", "unit-base")
# the pre-merge runs that must run (their gate decides the merge): no time for one is Stuck timeout
MUST_RUN = ("cases", "unit")


def group_wait_line(snap, ident, t, text):
    """The stuck page's `text` plus, when ticket `ident` holds its open group in the chain
    (D-097), the line saying what waits for the decision."""
    gid = t.get("group")
    if gid in snap.groups and snap.groups[gid].get("state") == "open" and chain.stuck_holds(snap, ident, gid):
        text += "\n%s waits for this decision; groups after it in the chain: %s" % (
            gid, ", ".join(chain.behind(snap, gid)) or "none")
    return text


class Stuck(Exception):
    def __init__(self, reason, text, page=True, detail=None, too_large=None):
        super().__init__(text)
        self.reason, self.text, self.page, self.detail = reason, text, page, detail
        # D-147, reason "prompt": {"role", "record": Hand.too_large, "keep_worker": bool}
        self.too_large = too_large


def brief_hash(t):
    """sha256 of the ticket's brief (what its agents work from): a kept work (D-147) holds only
    while it is the same."""
    return hashlib.sha256(json.dumps(_brief(t), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def change_fingerprint(paths, triples):
    """sha256 of a change's inspected paths and its added and removed lines (sign, path, text):
    the same commits replayed onto a newer target give the same value."""
    body = {"paths": list(paths),
            "added": [[path, text] for sign, path, text in triples if sign == "+"],
            "removed": [[path, text] for sign, path, text in triples if sign == "-"]}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


THROWN_OUT = ("the ticket was revised during this round and the revision threw out the "
              "verifier's cases (cases_wrong); the verifier writes them again next round and "
              "the worker works on the revised ticket")


REVISED_MID_ROUND = ("the ticket was revised during this round; the round was stopped and does "
                     "not count, and the next round works on the revised ticket")


def brief_revised(t):
    """True when a 'revised' event after the last 'round start' changed the round's work: its
    'fields' name a brief field (what _brief gives agents, id aside) or it has cases_wrong."""
    brief = set(BRIEF_KEYS) - {"id"}
    changed = False
    for h in t.get("history") or []:
        if h.get("event") == "round start":
            changed = False
        elif h.get("event") == "revised" and (h.get("cases_wrong") or brief & set(h.get("fields") or [])):
            changed = True
    return changed


def untracked(g):
    """The untracked, not ignored files of Git `g`'s worktree."""
    return [p for p in g.out("ls-files", "--others", "--exclude-standard").splitlines() if p]


def case_named(name, case):
    """True when a declared case id names the definition `name` exactly: the id is the name itself
    or has it as one part, as Class.method, a dotted module id or a path::Class form writes it."""
    if not name or not case:
        return False
    return name in [p for p in re.split(r"::|[./\\\s:()\[\]]+", str(case).strip()) if p]


def has_verifier(t):
    """True when the ticket gets a verifier and a red check: needs_verifier (default true) and not
    verify "manual" (#45: the user looks at the change on a decision page before its group lands)."""
    return bool(t.get("needs_verifier", True)) and t.get("verify", "tests") != "manual"


APPROVAL_ENDS = ("hard_block approved", "round start", "revised")


def approval_pending(t):
    """True when `t` carries an approval whose approved change has not merged or been left yet. The
    ticket's 'approval_pending' flag says so (set by `tickets approve`; cleared when the change
    merges, a round's feedback reruns the worker, the ticket goes stuck or restarts fresh, and by a
    revision, a user decision and `tickets ready`); a round interrupted before it merges (signal,
    handoff, LongWait) keeps it. An approval written before the flag existed is read from
    the history: among the events that start or end it ('hard_block approved', 'round start',
    'revised', 'set ready by NAME', 'user decision...'), the newest is 'hard_block approved'."""
    ok = t.get("approval")
    if not isinstance(ok, dict):
        return False
    if "approval_pending" in t:
        return bool(t["approval_pending"])
    last = None
    for h in t.get("history") or []:
        what = h.get("event") or ""
        if what in APPROVAL_ENDS or what.startswith(("user decision", "set ready by ")):
            last = what
    return last == "hard_block approved"


def end_approval(t):
    """An event that ends a pending approval happened to `t`: its 'approval_pending' flag goes false."""
    if "approval_pending" in t:
        t["approval_pending"] = False


def cases_thrown_out(t):
    """True when a 'revised' event with cases_wrong comes after the last 'round start'."""
    thrown = False
    for h in t.get("history") or []:
        if h.get("event") == "round start":
            thrown = False
        elif h.get("event") == "revised" and h.get("cases_wrong"):
            thrown = True
    return thrown


def revised_since_round_start(t):
    """True when any 'revised' event comes after the last 'round start'."""
    revised = False
    for h in t.get("history") or []:
        if h.get("event") == "round start":
            revised = False
        elif h.get("event") == "revised":
            revised = True
    return revised


ROUND_LOG_MAX = 200   # entries of a ticket's round_log kept (a run has at most 2 x max_rounds)


def history_round_log(t):
    """The round_log entries ({"round", "free", "red_check"}) of the 'feedback' events in the
    ticket's history after the last 'round start' with round 1: how a ticket written before
    round_log existed is read (the history keeps only its last 50 events)."""
    hist = t.get("history") or []
    starts = [i for i, h in enumerate(hist) if h.get("event") == "round start" and h.get("round") == 1]
    hist = hist[starts[-1]:] if starts else hist
    return [{"round": int(h.get("round") or 0), "free": h.get("free"), "red_check": h.get("red_check")}
            for h in hist if h.get("event") == "feedback"]


def round_log(t):
    """One entry per fed-back round of the ticket's current run (after its round 1 started), oldest
    first: {"round": R, "free": kind or None, "red_check": record or None}, plus "unfinished" (a
    free 'unfinished' round: the cut gate's record, note_gate; the newest one also keeps "passed",
    {gate: {id: [round, sha]}}, what the next round carries over, #77) and "carried" (what this
    round carried over, {gate: [{"round", "sha", "count", "ids"}]}) when they apply. The ticket's own
    'round_log' (written with each 'feedback' event, not capped like the history); a ticket
    without one falls back to history_round_log."""
    log = t.get("round_log")
    return log if isinstance(log, list) else history_round_log(t)


def _newest_per_round(t, key):
    top = int(t.get("round") or 0)
    newest = {}
    for e in round_log(t):
        n = int(e.get("round") or 0)
        if n <= top:
            newest[n] = e.get(key)
    return newest


# every kind of free round; free_rounds' default leaves out the newest, 'unfinished' (a case or unit
# run whose failing rows only did not run or finish), which the round count and rounds_text ask for
FREE_KINDS = ("merge", "revision", "agent_env", "unmeasured", "red_check", "unfinished")


def free_rounds(t, kinds=FREE_KINDS[:-1]):
    """{"merge": M, "revision": V, "agent_env": A, "unmeasured": U, "red_check": R}: the free fed-back
    rounds of the ticket's current run (round_log) whose round is <= t['round'], per kind in `kinds`."""
    r = int(t.get("round") or 0)
    out = dict.fromkeys(kinds, 0)
    for e in round_log(t):
        if e.get("free") in out and int(e.get("round") or 0) <= r:
            out[e["free"]] += 1
    return out


def unmeasured_streak(t, r):
    """How many rounds r-1, r-2, ... in a row (stopping at the first that fails) have a newest
    round_log entry that carries free 'unmeasured'."""
    newest = _newest_per_round(t, "free")
    k = 0
    while newest.get(r - 1 - k) == "unmeasured":
        k += 1
    return k


def same_red_streak(t, r, red):
    """How many rounds r-1, r-2, ... in a row (stopping at the first that fails) have a newest
    round_log entry whose "red_check" record has the kind of `red` ({"kind", "ids"}), at least one
    id in common with it, and no "opener" key."""
    newest = _newest_per_round(t, "red_check")
    ids = set(red["ids"])
    k = 0
    while True:
        rec = newest.get(r - 1 - k)
        if not (isinstance(rec, dict) and rec.get("kind") == red["kind"] and "opener" not in rec
                and ids & set(rec.get("ids") or [])):
            return k
        k += 1


def unfinished_streak(t, r, rec, most):
    """[(round, record)] of the rounds r-1, r-2, ... in a row (at most most - 1 of them, oldest
    first) whose newest round_log entry is free 'unfinished' with the same gate cut by the same
    limit (name and seconds) as `rec` (a note_gate record of round r, #77)."""
    frees, recs = _newest_per_round(t, "free"), _newest_per_round(t, "unfinished")
    want = (rec.get("gate"), rec.get("limit"), rec.get("seconds"))
    out = []
    k = r - 1
    while len(out) < most - 1:
        old = recs.get(k)
        if frees.get(k) != "unfinished" or not isinstance(old, dict) or \
                (old.get("gate"), old.get("limit"), old.get("seconds")) != want:
            break
        out.insert(0, (k, old))
        k -= 1
    return out


# #77: the head of the stuck text when the same test limit cut a gate's runs devloop.max_unfinished_rounds
# rounds in a row (stuck_ask reads it); SUGGEST_MARGIN and SUGGEST_STEP shape the suggested limit
TEST_LIMIT_HEAD = "the test time limit is too small for this selection"
SUGGEST_MARGIN, SUGGEST_STEP = 1.25, 300


def suggested_limit(seconds, elapsed, done, selected):
    """(estimate or None, suggested limit): the seconds the whole selection of `selected` ids needs in
    one run at the pace of runs that took `elapsed` seconds for `done` passed ids, and a limit for it:
    that estimate plus a quarter, rounded up to whole 5 minutes, at least 5 minutes over the limit
    `seconds` that cut them. With no passed id there is no pace: twice the limit (rounded up)."""
    def up(x):
        return int(-(-x // SUGGEST_STEP) * SUGGEST_STEP)
    if done <= 0 or selected <= 0:
        return None, up(2 * seconds)
    need = float(elapsed) * selected / done
    return int(need), max(up(need * SUGGEST_MARGIN), up(seconds + SUGGEST_STEP))


def carried_rows(carried):
    """The `pass` rows a gate's verdict gets for the ids carried over from an earlier round (#77):
    {id: [round, sha]} -> one row per id, marked `carried`."""
    return [{"id": i, "status": "pass", "carried": {"round": o[0], "sha": o[1]}}
            for i, o in carried.items()]


FINISH_ROOM = 24 * 3600   # s a finishing round (#115) has left: each run is held by its own limit instead
ISSUER_LEFT = "the issuer's time left under devloop.issuer_timeout_seconds"   # a limit name
AFFECTED_LIMIT = "devloop.affected_tests_seconds"                               # a limit name
MAIN_POLL = 3          # seconds between looks at whether the target holds main (#109)
MERGE_MARGIN = 180     # #59: seconds every pre-merge test run leaves the issuer for the merge (at most a quarter of its time)
RUN_MIN = 5            # #59: a budget shorter than this runs nothing


def test_classes(tree):
    """The fallback guess (#57) when the test interface does not answer `loadable` for a file:
    the top-level classes of a parsed test module that can be loaded as test ids: not
    private (`_Name`), and deriving from something other than `object`, where a base defined in the
    same module counts only when it can itself be a test class (a plain mixin or namespace cannot).
    A base imported from elsewhere is taken to be a TestCase; that cannot be told without importing."""
    defs = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    local = {n.name: n for n in defs}
    memo = {}

    def able(node, seen=()):
        if node.name in memo:
            return memo[node.name]
        ok = False
        for base in node.bases:
            name = base.id if isinstance(base, ast.Name) else None
            if name == "object":
                continue
            if name in local and name not in seen and local[name] is not node:
                if able(local[name], seen + (node.name,)):
                    ok = True
            elif name not in local:
                ok = True     # unittest.TestCase, an imported base class, ...
        memo[node.name] = ok
        return ok

    return [n.name for n in defs if not n.name.startswith("_") and able(n)]


class Issuer:
    # Every Pending this issuer started (never cleared, unlike self.pending) and the seconds its
    # own test runs waited for a machine slot: neither counts against issuer_timeout_seconds.
    started_agents = ()
    test_waited = 0.0
    # The issuer's own test runs (gate runs, red check, blocked check): seconds and count, in all
    # and in the round under way; free_tested / free_runs: those of rounds that ended free
    # 'unfinished' under a test limit, which do not count against issuer_timeout_seconds (#78)
    tested = 0.0
    test_runs = 0
    free_tested = 0.0
    free_runs = 0
    _round_tested = 0.0
    _round_runs = 0
    # The round under way (go) and, per pre-merge gate that ran in it, what note_gate recorded
    _round_no = None
    _gates = None
    # Chain index the next worker starts at (set by a blocked hand-in whose ids passed; used once)
    next_worker = 0
    # The run stamp claim() wrote; from then on every write checks the ticket still carries it
    run_stamp = None

    def __init__(self, cfg, pool, ident, target):
        self.cfg, self.pool, self.id, self.target = cfg, pool, str(ident), target
        self.repo = Git(cfg.root)
        self.branch = "t/%s" % self.id
        self.cases_branch = "t/%s-cases" % self.id
        self.wt = os.path.join(cfg.worktree_root, "t%s" % self.id)
        self.cwt = os.path.join(cfg.worktree_root, "t%s-cases" % self.id)
        self.started = time.time()
        self.deadline = self.started + cfg.issuer_timeout_seconds   # before any slot wait
        self.pending = []
        self.started_agents = []
        # Cost rows of the agent runs this round collected so far; written with the round's
        # outcome (_merged/_fed_back) or, when the issuer is interrupted, by interrupted().
        self.round_costs = []
        # The worker's hand-in of an earlier round still stands when only the verifier's cases
        # were sent back: the next round starts the verifier alone.
        self.worker_ok = False

    # ------------------------------------------------------------ pool

    def ticket(self):
        return self.pool.snapshot().ticket(self.id)

    def owned(self, t):
        """Raise NotOwned unless `t` is running under this issuer's claim (no-op before it)."""
        if self.run_stamp is not None and (
                t.get("state") != "running" or t.get("run") != self.run_stamp):
            raise NotOwned(self.id, t.get("state"))

    def save(self, mutate, message):
        def change(tx):
            t = tx.ticket(self.id)
            self.owned(t)
            mutate(t)
            tx.put_ticket(t)
            return t
        return self.pool.update(change, "#%s: %s" % (self.id, message))

    def claim(self):
        stamp = osx.stamp()

        def mutate(t):
            if t.get("state") != "running" or t.get("target") != self.target:
                raise osx.OSFailure("#%s is %s for %s, not running for %s" % (
                    self.id, t.get("state"), t.get("target"), self.target))
            t["run"] = stamp
            event(t, "issuer started", target=self.target)
        t = self.save(mutate, "issuer started")
        self.run_stamp = stamp
        return t

    # ------------------------------------------------------------ main

    def kept_work(self, t):
        """D-147: the ticket carries the worker's kept work ('kept_work', written when the reviewer's
        prompt was too large) and it still holds: the ticket branch is at the kept head and the
        brief is unchanged (a revision means the worker works again)."""
        kept = t.get("kept_work")
        if not isinstance(kept, dict) or not kept.get("sha"):
            return False
        return self.repo.sha("refs/heads/" + self.branch) == kept["sha"] and kept.get("brief") == brief_hash(t)

    def live(self, t):
        """Write this issuer's record (core/inflight.py) for the ticket's current round."""
        self.live_stamp = getattr(self, "live_stamp", None) or osx.stamp()
        inflight.put(self.cfg, "issuer-%s" % self.id, {
            "kind": "issuer", "stamp": self.live_stamp, "ticket": self.id, "target": self.target,
            "round": t.get("round")})

    def go(self):
        t = self.claim()
        self.worker_ok = approval_pending(t)   # the approved change merges as it is: no worker this round
        if not self.worker_ok and self.kept_work(t):
            self.worker_ok = True              # D-147: the reviewer's prompt stopped the last run, not the worker's
            self.save(lambda x: event(x, "worker's work kept", sha=t["kept_work"]["sha"]), "worker's work kept")
        self.live(t)
        if not self.repo.sha(self.target):
            raise Stuck("target", "integration branch %s does not exist" % self.target)
        try:
            worktrees.branch_tree(self.cfg, self.repo, self.wt, self.branch, start=self.target)
        except worktrees.SetupFailed as exc:
            raise Stuck("env", str(exc))
        rounds = self.cfg.max_rounds
        while True:
            free = free_rounds(t, FREE_KINDS)
            used = int(t.get("round") or 0)
            if not (used - sum(free.values()) < rounds and used < 2 * rounds):
                break
            # A revision the opener handed in while its ticket_creator.py was stopped (with the
            # worker that ran it) is written into the pool before the round reads the ticket.
            self.owned(self.ticket())
            ticket_creator.apply_unapplied(self.cfg, self.pool, self.id, self.started)
            if cases_thrown_out(self.ticket()) and self.repo.sha("refs/heads/" + self.cases_branch):
                ticket_creator.drop_cases(self.cfg, self.id)   # thrown out between rounds
            def start_round(x):
                x.pop("kept_work", None)       # D-147: read once, at the claim above
                x["round"] = int(x.get("round") or 0) + 1
                # round_log: a new run starts empty; an older ticket's log is seeded from its history
                x["round_log"] = [] if x["round"] == 1 else list(round_log(x))
                event(x, "round start", round=x["round"])   # a pending approval lasts until it merges
            t = self.save(start_round, "round start")
            self.check_handoff()
            r = t["round"]
            self._free = None
            self._red = None
            self._integrated = None
            self._round_no, self._gates, self._unfinished, self._carried = r, {}, None, {}
            self._round_tested, self._round_runs = 0.0, 0
            self._gate_units = None
            self._finishing = False
            self.live(t)
            feedback, costs = self.one_round(t, r)
            if feedback is None:
                carried = getattr(self, "_carried", None)
                units = getattr(self, "_gate_units", None)
                integrated = getattr(self, "_integrated", None)
                self.save(lambda x: self._merged(x, costs, units=units, sha=integrated,
                                                 **({"carried": carried} if carried else {})),
                          "merged into %s" % self.target)
                self.round_costs = []
                self.cleanup()
                return 0
            self.save(lambda x: self._fed_back(x, r, feedback, costs), "round %d feedback" % r)
            self.round_costs = []
            t = self.ticket()
        raise Stuck("rounds", rounds_text(t))

    def _merged(self, t, costs, units=None, sha=None, **detail):
        """The merged write. `units` (#74): the unit test ids this round's pre-merge gate selected
        (run_cases), kept as the ticket's `unit_ids` so a later merge of main into its group runs
        them again (core.mergegate); None (a recovered merge) leaves the field as it is. `sha`
        (#93): the head integrate() moved the target to; a recovered merge records the t/<N> head
        in_target found in the target."""
        merged.record(t, self.target, costs, sha=sha or self.repo.sha("refs/heads/" + self.branch), **detail)
        if units is not None:
            t["unit_ids"] = list(units)

    def _fed_back(self, t, r, feedback, costs):
        if not self.worker_ok:
            end_approval(t)   # the worker runs next round: the approved change does not merge as it is
        t.setdefault("feedback", []).append("round %d: %s" % (r, feedback))
        del t["feedback"][:-5]
        t.setdefault("cost", []).extend(costs)
        free = getattr(self, "_free", None)
        red = getattr(self, "_red", None)
        unfinished = getattr(self, "_unfinished", None) if free == "unfinished" else None
        carried = getattr(self, "_carried", None)
        log = []
        for e in round_log(t):     # only the newest unfinished round's passes are carried over (#77)
            if isinstance(e.get("unfinished"), dict) and "passed" in e["unfinished"]:
                e = dict(e, unfinished={k: v for k, v in e["unfinished"].items() if k != "passed"})
            log.append(e)
        event(t, "feedback", round=r, **({"free": free} if free else {}),
              **({"red_check": red} if red else {}))
        entry = {"round": r, "free": free or None, "red_check": red or None}
        if unfinished:
            entry["unfinished"] = unfinished
        if carried:
            entry["carried"] = carried
        log.append(entry)
        t["round_log"] = log[-ROUND_LOG_MAX:]

    # ------------------------------------------------------------ one round

    def one_round(self, t, r):
        """Returns (None, costs) when merged into the target, else (feedback text, costs)."""
        feedback, costs = self._round(t, r)
        if feedback is not None and not getattr(self, "_verifier_only", False):
            self.worker_ok = False
        self._verifier_only = False
        return feedback, costs

    # D-114: the phase's rules for the round under way (_round reads them from the pool at its start)
    round_rules = None

    def rules(self):
        """The round's rules; outside a round the phase in force (iterate's rules without a pool)."""
        if self.round_rules is not None:
            return self.round_rules
        pool = getattr(self, "pool", None)
        return phase.rules(getattr(self, "cfg", None), pool.snapshot() if pool is not None else None)

    def verifies(self, t):
        """has_verifier(t), in a phase that runs verifiers (explore runs none, D-114)."""
        return has_verifier(t) and self.rules().verifier

    def reviews(self, t):
        """The reviewer runs: a complex ticket (every ticket when the phase says reviewer_all), in a
        phase that runs reviewers."""
        rules = self.rules()
        return rules.reviewer and (rules.reviewer_all or complexity(t) == "complex")

    def _round(self, t, r):
        costs = self.round_costs = []
        self.round_rules = phase.rules(self.cfg, self.pool.snapshot())
        need_cases = self.verifies(t) and not (t.get("cases") or {}).get("run")
        had_cases = self.verifies(t) and bool((t.get("cases") or {}).get("run"))
        if need_cases:
            try:
                worktrees.cases_clone(self.cfg, self.repo, self.cwt, self.cases_branch,
                                      start=self.repo.sha(self.target))
            except worktrees.SetupFailed as exc:
                raise Stuck("env", str(exc))
        t, conflicts = self.rebase_round(t, r)
        if conflicts:
            self._free = "merge"
            return "\n".join(conflicts), costs
        work = None if self.worker_ok else self.start("worker", "worker.md", t, r, self.wt)
        ver = self.start("verifier", "verifier.md", t, r, self.cwt) if need_cases else None
        whand = vh = None
        problems = []
        wkept = False     # the worker's revise hand-in ended UNCHANGED
        # Issue #92: the two hand-ins are taken in the order the runs end, so an agent that ends
        # first moves on (its next command, its cost row, its live record) while the other runs.
        running = [p for p in (work, ver) if p]
        while running:
            p, h = agents.next_finished(running, self.watch, self.cfg.poll_seconds)
            if p is None:
                return self.revised_mid_round([work, ver], costs), costs
            running.remove(p)
            if h.too_large is not None:      # D-147: its adapter refused the prompt; nothing else takes it
                self.prompt_stuck(h.role, h.too_large)
            costs.append(h.cost)
            if h.bad_model:
                raise Stuck("env", h.why)
            if h.stopped:
                return self.revised_mid_round([work, ver], costs), costs
            memory.collect(self.pool, h, "#%s r%d %s" % (self.id, r, h.role))
            if p is ver:
                vh = h
                continue
            whand = h
            # A worker's revise hand-in is handled when it is taken, so a revision or an
            # escalation stops a verifier that still runs.
            if h.kind == "revise" and not h.problem():
                end, text = self.revise_hand(h, "worker")
                if end == "revised":
                    return self.revised_mid_round([work, ver], costs), costs
                wkept = end == "unchanged"
                problems.append(text)
        self.pending = []
        if ver:
            worktrees.fetch_back(self.repo, self.cwt, self.cases_branch)
        if whand and whand.kind == "blocked":
            escalated = False   # an 'escalated' event after the last 'round start': its page is the page
            for h in self.ticket().get("history") or []:
                if h.get("event") == "round start":
                    escalated = False
                elif h.get("event") == "escalated":
                    escalated = True
            text = whand.result.get("text") or "worker says the ticket needs your decision"
            if escalated:
                self.keep_blocked_cases(vh)
                raise Stuck("decision", text, page=False)
            try:
                blocked = self.blocked_check(work, text, whand.result.get("failing"))
            except Stuck:
                self.keep_blocked_cases(vh)
                raise
        else:
            blocked = None
        if brief_revised(self.ticket()):
            # This round's agents worked on the old ticket: do not red-check or save the
            # verifier's cases; the next round restarts the worker (and the verifier when the
            # ticket has no cases).
            return self.revised_mid_round([], costs), costs

        if blocked:
            problems.append(blocked)
        elif whand and whand.problem():
            problems.append(whand.problem())
        elif whand and whand.kind != "revise":
            self.worker_ok = True
            declared = whand.result.get("tests_changed") if whand.kind == "done" else None
            if isinstance(declared, list) and declared:
                self.save(lambda x: event(x, "worker changed existing tests", round=r, tests=declared[:20]),
                          "worker declared %d changed test(s)" % len(declared))
        if ver:
            refused = None if vh.problem() or vh.kind == "revise" else self.cases_problem(vh)
            if vh.problem():
                problems.append(vh.problem())
            elif vh.kind == "revise" and whand is not None and whand.kind == "revise" and not wkept:
                problems.append("the verifier's revise hand-in was not acted on: the worker's "
                                "revise of this round came first and did not end unchanged")
            elif vh.kind == "revise":
                end, text = self.revise_hand(vh, "verifier")
                if end == "revised":
                    return self.revised_mid_round([], costs), costs
                problems.append(text)
            elif refused:
                if getattr(self, "_ownership_refused", False) and not problems and not getattr(self, "_free", None):
                    self._free = "red_check"
                problems.append(refused)
            else:
                updates, update_ids, problem = self.verifier_test_updates(vh)
                if problem:
                    problems.append(problem)
                else:
                    ids = list(dict.fromkeys([str(x) for x in vh.result["run"]] + update_ids))
                    wrong = self.red_check(ids, update_ids) if update_ids else self.red_check(ids)
                    kept = None
                    if wrong and getattr(self, "_red", None):
                        end, kept = self.same_red(wrong)
                        if end == "revised":
                            return self.revised_mid_round([], costs), costs
                    if wrong:
                        if not problems and not getattr(self, "_free", None):
                            self._free = "red_check"
                        problems.append("verifier: " + wrong + ("\n" + kept if kept else ""))
                    else:
                        self.save_cases(ids, updates)
                        t = self.ticket()
        if problems:
            self._verifier_only = self.worker_ok
            return "\n".join(problems), costs

        t = self.ticket()          # the worker may have had the ticket revised
        g = Git(self.wt)
        if g.dirty():
            return "the worktree has uncommitted changes; commit everything before handing in", costs
        cases = t.get("cases") or {}
        if cases.get("branch") and not g.is_ancestor(cases["branch"], "HEAD"):
            ok, why = g.merge(cases["branch"])
            if not ok:
                self._free = "merge"
                return ("merging the verifier's branch %s into %s failed (%s); merge it "
                        "yourself and resolve" % (cases["branch"], self.branch, why)), costs
        if r >= 2 and had_cases and cases.get("branch") and not cases_thrown_out(self.ticket()):
            declared = (whand.result or {}).get("cases_changed") if whand and whand.kind == "done" else None
            changed = self.cases_changed(g, cases["branch"], declared, r)
            if changed:
                return changed, costs

        self.hard_block(g, t)

        self._finishing = True     # #115: finished work is tested and merged, also past the issuer's time
        # D-148 item 5: the cases run first; a red run goes back to the worker with no reviewer run
        failed = self.run_cases(t)
        if failed:
            return failed, costs
        if self.reviews(t):
            reviewed, loose = g.sha("HEAD"), untracked(g)
            rh = self.start("reviewer", "reviewer.md", t, r, self.wt).finish(
                self.watch, self.cfg.poll_seconds)
            if rh.too_large is not None:         # D-147
                self.prompt_stuck("reviewer", rh.too_large)
            costs.append(rh.cost)
            if rh.bad_model:
                raise Stuck("env", rh.why)
            self.pending = []
            touched = self.reviewer_changes(g, reviewed, r, loose)
            if rh.stopped:
                return self.revised_mid_round([], costs), costs
            memory.collect(self.pool, rh, "#%s r%d reviewer" % (self.id, r))
            if touched:
                return touched, costs
            if rh.problem():
                return rh.problem(), costs
            if rh.result.get("verdict") != "pass":
                return "review: " + str(rh.result.get("feedback") or "failed without a reason"), costs
        return self.merge_unless_revised(g, t, costs), costs

    def cases_problem(self, vh):
        """What is wrong with the verifier's cases hand-in `vh` before its red check, or None. A
        branch that changes non-test files, worker-owned `updates_tests` paths, or another ticket's
        acceptance cases is refused with one event."""
        self._ownership_refused = False
        if vh.kind != "cases" or not vh.result.get("run"):
            return "verifier hand-in has no \"run\" list of case ids"
        if self.repo.out("rev-list", "--count", "%s..%s" % (self.target, self.cases_branch)) == "0":
            return "verifier committed nothing on %s" % self.cases_branch
        bad = self.verifier_non_tests()
        if bad:
            self.save(lambda x: event(x, "verifier changes refused", paths=bad[:20]),
                      "verifier changed non-test files")
            return ("verifier: %s changes files that are not tests: %s; the verifier writes only test files "
                    "(acceptance cases and what they need under the test folders): put these back as they "
                    "are on %s" % (self.cases_branch, ", ".join(bad[:10]), self.target))
        owned = self.verifier_owned_tests()
        other = self.verifier_other_cases()
        if not owned and not other:
            return None
        self._ownership_refused = True
        refused = owned + other
        self.save(lambda x: event(x, "verifier changes refused", paths=refused[:20]),
                  "verifier changed worker-owned tests or other tickets' cases")
        if owned and other:
            return ("verifier: %s changes worker-owned updates_tests (%s) and another ticket's "
                    "acceptance cases (%s); leave updates_tests to the worker and never change another "
                    "ticket's T<n>Acceptance cases: put these back as they are on %s"
                    % (self.cases_branch, ", ".join(owned[:10]), ", ".join(other[:10]), self.target))
        if owned:
            return ("verifier: %s changes worker-owned updates_tests (%s); leave updates_tests to "
                    "the worker: put these back as they are on %s"
                    % (self.cases_branch, ", ".join(owned[:10]), self.target))
        return ("verifier: %s changes another ticket's acceptance cases (%s); never change another "
                "ticket's T<n>Acceptance cases: put these back as they are on %s"
                % (self.cases_branch, ", ".join(other[:10]), self.target))

    def verifier_test_updates(self, vh):
        """Validate the verifier hand-in's `test_updates` and map their paths to test ids via
        select. Returns (updates, ids, problem); refuses non-list/non-object entries, missing
        path/old/acceptance, paths not changed on cases_branch, paths already owned by the
        worker's `updates_tests`, or paths that select cannot map. A path select does not map is run by
        the hand-in's own `run` ids of that file; without one, a select that is missing or fails is the
        project's to repair: Stuck env (#107)."""
        updates = vh.result.get("test_updates")
        if updates is None:
            updates = []
        if not isinstance(updates, list):
            return [], [], 'verifier hand-in "test_updates" is not a list'
        if not updates:
            return [], [], None
        changed = set(self.repo.out("diff", "--name-only", "%s...%s" % (
            self.target, self.cases_branch)).splitlines())
        acceptance = self.ticket().get("acceptance") or []
        owned = self.ticket().get("updates_tests") or []
        paths = []
        for entry in updates:
            if not isinstance(entry, dict):
                return [], [], 'verifier hand-in "test_updates" has a non-object entry'
            path = grant_ref(entry.get("path"))[0]
            item = entry.get("acceptance")
            old = entry.get("old")
            if not path or item not in acceptance or not isinstance(old, str) or not old:
                return [], [], ("verifier hand-in test_updates entries need path, old, and an acceptance "
                                "item copied as written")
            if path not in changed:
                return [], [], "verifier test_updates path was not changed on the cases branch: %s" % path
            if any(isinstance(e, dict) and entry_covers(e.get("path"), path) for e in owned):
                return [], [], ("verifier test_updates path is already in the ticket's updates_tests and belongs "
                                "to the worker: %s" % path)
            paths.append(path)
        if not paths:
            return [], [], None
        paths = list(dict.fromkeys(paths))
        ids, unmapped, why = self.select(paths)
        run = [str(x) for x in vh.result.get("run") or []]
        left = []
        for path in paths if why else unmapped:
            own = [i for i in run if testrun.ids_overlap(i, path)]
            ids += [i for i in own if i not in ids]
            if not own:
                left.append(path)
        if left:
            tests = self.cfg.raw.get("tests") if isinstance(self.cfg.raw.get("tests"), dict) else {}
            names = ", ".join(left[:10])
            if why or not (tests.get("select") or tests.get("adapter") == "unittest"):
                raise Stuck("env", "the verifier updated old tests this ticket redefines (test_updates), and "
                            "devloop cannot tell which test ids run them: %s. %s. Set tests.select in "
                            "board/config.json so that it maps a changed test file to its test ids "
                            "(devloop/README.md, Test interface), or have the ticket revised so that these "
                            "files are in updates_tests (the worker's)." % (
                                names, "tests.select failed: " + why if why else "tests.select is not set"))
            return [], [], ("verifier test_updates did not map to test ids: %s; when they are tests, put their "
                            "test ids in `run` too" % names)
        if not ids:
            return [], [], "verifier test_updates selected no test ids"
        return updates, ids, None

    def save_cases(self, ids, updates=None):
        cases = {"branch": self.cases_branch, "run": ids}
        if updates:
            cases["test_updates"] = updates
        self.save(lambda x: (x.__setitem__("cases", cases), event(x, "cases ready")), "cases ready")

    def keep_blocked_cases(self, vh):
        """F-18b: the worker's blocked hand-in is about to stop the ticket; a verifier that finished
        this round with cases that pass the red check has them saved first, so the next run starts
        no verifier - unless a revision since the round start changed the brief or threw the cases
        out (cases_wrong). A red check that cannot run, or rejects them, keeps nothing and does not
        replace the blocked worker's Stuck."""
        if vh is None or vh.problem() or vh.kind != "cases" or brief_revised(self.ticket()):
            return
        if self.cases_problem(vh):
            return
        try:
            updates, update_ids, problem = self.verifier_test_updates(vh)
            if problem:
                return
            ids = list(dict.fromkeys([str(x) for x in vh.result["run"]] + update_ids))
            wrong = self.red_check(ids, update_ids) if update_ids else self.red_check(ids)
            if wrong:
                return
        except Stuck:
            return
        self.save_cases(ids, updates)

    def revise_hand(self, hand, role):
        """A kind "revise" hand-in of `role` (worker | verifier): the issuer runs the opener's
        revision itself (ticket_creator.revise, in this process and environment, its Pending in
        self.pending so a signal stops it). Returns ("revised", None) or ("unchanged" | "failed",
        feedback text); an UNCHANGED round is free ('revision'). An escalation -> Stuck decision
        (ticket_creator wrote its page)."""
        reason = hand.result.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return "failed", "the %s's revise hand-in has no \"reason\"" % role
        self.check_time()
        out = {}
        ticket_creator.revise(self.cfg, self.pool, self.id, role, reason, cur=self.pending, outcome=out)
        kind = out.get("kind")
        self.reviser_too_large(out, role)
        if kind == "revised":
            return "revised", None
        if kind == "unchanged":
            self._free = "revision"
            return "unchanged", "the %s asked to revise the ticket; the opener kept it as written: %s" % (
                role, out.get("note") or "(no note)")
        if kind == "escalated":
            raise Stuck("decision", "the %s asked to revise the ticket and the opener asked the main "
                        "session: %s" % (role, out.get("note")), page=False)
        return "failed", ("the %s asked to revise the ticket; the revision failed: %s; the ticket "
                          "stands as written" % (role, out.get("why") or "the opener gave no outcome"))

    def reviser_too_large(self, out, source):
        """D-147: the revising opener's prompt was too large (ticket_creator.revise's outcome holds
        "too_large"; it wrote the page): the ticket is stuck (prompt), the round not counted, no
        second page."""
        if out.get("too_large") is not None:
            raise Stuck("prompt", "the %s asked to revise the ticket and the revising opener's prompt is too "
                        "large: %s" % (source, out.get("why")), page=False,
                        too_large={"role": "creator", "record": out["too_large"], "keep_worker": False})

    def same_red(self, wrong):
        """This round's red check rejected the cases (self._red): when it rejected the same case
        for the same reason in devloop.max_same_red_checks rounds in a row, the issuer runs the
        opener's revision (source "red check") as revise_hand does. Returns (None, None) when the
        streak is short, ("revised", None), or ("unchanged" | "failed", the text that follows the
        red check's text in the round's problem). An escalation -> Stuck decision."""
        most = self.cfg.max_same_red_checks
        t = self.ticket()
        if same_red_streak(t, int(t.get("round") or 0), self._red) + 1 < most:
            return None, None
        head = ("the red check rejected the same case(s) for the same reason in the last %d "
                "round(s) (devloop.max_same_red_checks)" % most)
        self.check_time()
        out = {}
        ticket_creator.revise(self.cfg, self.pool, self.id, "red check",
                              head + "; this round's red check:\n" + wrong, cur=self.pending, outcome=out)
        self.pending = []
        kind = out.get("kind")
        self.reviser_too_large(out, "red check")
        if kind == "escalated":
            raise Stuck("decision", head + " and the opener asked the main session: %s" % out.get("note"),
                        page=False)
        if kind == "revised":
            self._red["opener"] = "revised"
            return "revised", None
        if kind == "unchanged":
            self._red["opener"] = "unchanged"
            return "unchanged", head + "; the opener kept the ticket as written: %s" % (
                out.get("note") or "(no note)")
        self._red["opener"] = "failed"
        return "failed", head + ("; asking the opener to revise the test plan failed: %s; the ticket "
                                 "stands as written" % (out.get("why") or "the opener gave no outcome"))

    def merge_unless_revised(self, g, t, costs):
        """Right before the merge into the target: a work-changing revision ends the round
        (its feedback), else integrate(). The wait for main comes first: a revision may come in it."""
        self.wait_for_main()
        if brief_revised(self.ticket()):
            return self.revised_mid_round([], costs)
        return self.integrate(g, t)

    def revision_seen(self):
        """The watch finish() calls between slices: the ticket file in the local pool checkout
        has a work-changing revision this round (a snapshot syncs, too heavy every poll). An
        unreadable file, or one a write is still committing (the pool lock is held), counts as no
        revision yet: stopping the agent whose ticket_creator.py is mid-write would lose it."""
        try:
            t = self.pool.peek(os.path.join("tickets", "%s.json" % self.id))
        except osx.OSFailure:
            return False
        return isinstance(t, dict) and brief_revised(t)

    def handoff_wanted(self):
        """The 'handoff' request of the ticket file in the local pool checkout (as revision_seen
        reads it, through pool.peek), or None; an unreadable file, or one a write is still
        committing, counts as none yet."""
        try:
            t = self.pool.peek(os.path.join("tickets", "%s.json" % self.id))
        except osx.OSFailure:
            return None
        req = t.get("handoff") if isinstance(t, dict) else None
        return req if isinstance(req, dict) else None

    def check_handoff(self):
        """A check point: raise HandoffRequested when the ticket carries a handoff request."""
        req = self.handoff_wanted()
        if req is not None:
            raise HandoffRequested(req)

    def watch(self):
        """The watch every finish() of the issuer's agents gets: a handoff request raises, a
        work-changing revision returns True."""
        self.check_handoff()
        return self.revision_seen()

    def revised_mid_round(self, pendings, costs):
        """End the round on a work-changing revision: every agent of `pendings` not collected yet
        is collected when it already exited (its hand-in unused) and stopped when it still runs;
        their rows go into costs. The round is free ('revision'); returns its feedback text."""
        for p in pendings:
            if p is None or p.hand is not None:
                continue
            if p.proc is not None and p.proc.poll() is not None:
                costs.append(p.finish().cost)
            else:
                row = p.stop()
                if row is not None:
                    costs.append(row)
        self.pending = []
        self._free = "revision"
        # A revision whose ticket_creator.py was stopped with its agent after the opener handed in.
        ticket_creator.apply_unapplied(self.cfg, self.pool, self.id, self.started)
        if cases_thrown_out(self.ticket()):
            self.save(lambda x: x.__setitem__("cases", None), "cases thrown out")
            ticket_creator.drop_cases(self.cfg, self.id)   # the verifier stopped: its branch and clone go
            return THROWN_OUT
        return REVISED_MID_ROUND

    def rebase_round(self, t, r):
        """Before a round's agents (D-098): t/<N>-cases and t/<N> are put on the target's current
        head with only the ticket's own commits replayed. Everything uncommitted in their worktrees
        (tracked changes and untracked files git does not ignore, `wip_commit`) becomes a devloop
        commit first. Records branch_base and a 'rebased' event per
        branch that moved. Returns (ticket, conflicts): a branch whose replay stopped on a conflict
        is kept under refs/devloop/before-rebase/ and set to its start point, with one 'rebase
        conflict' event (a cases conflict also throws the cases out); conflicts is the feedback
        text per such branch. Any other replay failure puts the branches back -> Stuck env."""
        self.owned(self.ticket())
        self.remake_tree(self.wt, self.branch)
        target = self.repo.sha(self.target)
        base = t.get("branch_base") or {}
        olds = [h["target"] for h in t.get("history") or []
                if h.get("event") == "issuer started" and h.get("target")]
        olds = [b for b in dict.fromkeys(olds) if self.repo.sha("refs/heads/" + b)]

        def exclude(branch, *more):
            recorded = [base[branch]] if base.get(branch) and self.repo.sha(base[branch]) else []
            return recorded + olds + [target] + list(more)

        has_cases = self.repo.sha("refs/heads/" + self.cases_branch) is not None
        throwaway = os.path.join(self.cfg.worktree_root, "rebase-t%s-cases" % self.id)
        cwt = None
        if has_cases:
            # The verifier's clone (#43): its uncommitted changes become a commit there and its
            # commits come into the repository; the replay runs in a throwaway worktree.
            if worktrees.is_clone(self.cwt):
                wip_commit(self.cwt, "devloop: uncommitted changes in %s at the start of round %d"
                           % (self.cases_branch, r))
                worktrees.fetch_back(self.repo, self.cwt, self.cases_branch)
            cwt = throwaway
            self.repo.remove_worktree(throwaway)
            self.repo.worktree(throwaway, self.cases_branch, root=self.cfg.worktree_root)
        trees = [(self.cases_branch, cwt)] if has_cases else []
        trees.append((self.branch, self.wt))
        heads, own, after, starts, conflicts = {}, {}, {}, {}, {}
        try:
            for branch, path in trees:
                wip_commit(path, "devloop: uncommitted changes in %s at the start of round %d"
                           % (branch, r))
                heads[branch] = Git(path).sha("HEAD")
            failed, start = None, target
            starts[self.branch] = (self.target, target)
            if has_cases:
                g = Git(cwt)
                own[self.cases_branch] = g.own_commits(heads[self.cases_branch],
                                                       exclude(self.cases_branch))
                ok, why = g.replay(target, own[self.cases_branch])
                after[self.cases_branch] = g.sha("HEAD")
                starts[self.cases_branch] = (self.target, target)
                if not ok and g.conflict:
                    conflicts[self.cases_branch] = why
                elif not ok:
                    failed = why
                elif self.repo.is_ancestor(heads[self.cases_branch], heads[self.branch]):
                    start = after[self.cases_branch]
                    starts[self.branch] = (self.cases_branch, start)
            if failed is None:
                more = [heads[self.cases_branch]] if has_cases else []
                g = Git(self.wt)
                own[self.branch] = g.own_commits(heads[self.branch], exclude(self.branch, *more))
                ok, why = g.replay(start, own[self.branch])
                after[self.branch] = g.sha("HEAD")
                if not ok and g.conflict:
                    conflicts[self.branch] = why
                elif not ok:
                    failed = why
            if failed is not None:
                if has_cases and after.get(self.cases_branch) != heads[self.cases_branch]:
                    self.repo.move_ref(self.cases_branch, heads[self.cases_branch],
                                       after[self.cases_branch])
                raise Stuck("env", failed)
            kept = {}
            for branch, path in trees:
                if branch in conflicts:
                    kept[branch] = self.keep_head(branch, heads[branch], r)
                    Git(path).run("reset", "--hard", starts[branch][1])
                    after[branch] = starts[branch][1]
        finally:
            if cwt == throwaway:
                self.repo.remove_worktree(throwaway)
        if has_cases:
            worktrees.refresh(self.repo, self.cwt, self.cases_branch)

        def mutate(x):
            x["branch_base"] = dict(x.get("branch_base") or {}, **{b: target for b in heads})
            for b in heads:
                if b in conflicts:
                    event(x, "rebase conflict", branch=b, onto=self.target, kept=kept[b])
                elif after[b] != heads[b]:
                    event(x, "rebased", branch=b, onto=self.target, base=target,
                          replayed=len(own[b]))
            if self.cases_branch in conflicts:
                x["cases"] = None
        t = self.save(mutate, "rebased on %s" % self.target)
        texts = []
        if self.cases_branch in conflicts:
            texts.append("merging the latest %s into %s failed (%s) at the start of round %d: the "
                         "verifier's cases are kept at %s and the verifier writes them again "
                         "from %s" % (self.target, self.cases_branch, conflicts[self.cases_branch],
                                      r, kept[self.cases_branch], self.target))
        if self.branch in conflicts:
            name, sha = starts[self.branch]
            texts.append("merging the latest %s into %s failed (%s) at the start of round %d: %s "
                         "now starts at %s (%s) and its earlier commits are kept at %s; replay "
                         "them with `git cherry-pick %s` (oldest first) and resolve the conflicts"
                         % (self.target, self.branch, conflicts[self.branch], r, self.branch, name,
                            sha[:12], kept[self.branch], " ".join(c[:12] for c in own[self.branch])))
        return t, texts

    def keep_head(self, branch, sha, r, space="before-rebase"):
        """Create refs/devloop/<space>/t<N>[-cases]-r<r> (first free '-2', '-3', ...) at
        `sha`; returns the ref."""
        name = "refs/devloop/%s/t%s%s-r%d" % (
            space, self.id, "-cases" if branch == self.cases_branch else "", r)
        for n in range(1, 100):
            ref = name if n == 1 else "%s-%d" % (name, n)
            if self.repo.run("update-ref", ref, sha, "", check=False).ok:
                return ref
        raise Stuck("env", "could not create a ref under %s" % name)

    def blocked_check(self, work, text, ids):
        """A blocked worker named failing test ids: run them on the ticket branch. Green -> the
        round is free (agent_env), the next worker starts on the next command of the chain, and
        the feedback text is returned. Otherwise (no valid ids, or not green) -> Stuck."""
        if not (isinstance(ids, list) and ids and all(isinstance(x, str) for x in ids)):
            raise Stuck("decision", text)
        self.check_time()
        slot = self.test_slot(ids)
        try:
            out = testrun.run(self.cfg, self.wt, "run", ids, timeout=self.left(), limit=ISSUER_LEFT,
                              keep_dir=os.path.join(self.cfg.runs_dir(self.id), "blocked-check"))
            self.ran(out)
        finally:
            slot.release()
        if out.status != testrun.GREEN:
            raise Stuck("decision", text + "\ndevloop ran the ids the worker named: " + out.summary())
        self._free = "agent_env"
        size = len(self.cfg.agent_chain(work.chain_role or work.role))
        self.next_worker = min(work.index + 1, size - 1)
        return ("the worker handed in blocked (%s), but the ids it named (%s) passed when devloop "
                "ran them on %s: the block was the agent's own environment, not the ticket; "
                "continue the work" % (text, " ".join(ids), self.branch))

    def integrate(self, g, t):
        """Take in the latest target, re-test if it changed more than no-reverify paths, move the target.
        With devloop.aggressive_parallel the target must hold main first, also a main that moved while
        the tests ran (wait_for_main, #109). The target moves only under its merge turn (#115), which a
        ticket keeps while it tests a second time: else quicker tickets of the group could make one with
        long tests repeat them every time it is done."""
        turn, tested = None, False
        try:
            for _ in range(8):
                if tested and turn is None:
                    turn = self.merge_turn()
                self.wait_for_main()
                old = self.repo.sha(self.target)
                if not g.is_ancestor(old, "HEAD"):
                    self.owned(self.ticket())
                    quiet = noreverify.brings_only(self.cfg, self.repo, g.sha("HEAD"), old)
                    ok, why = g.merge(old)
                    if not ok:
                        self._free = "merge"
                        return ("merging the latest %s into %s failed (%s) - another ticket of "
                                "this group changed the same files; the next round starts on the "
                                "latest %s and replays this ticket's own commits on it" % (
                                    self.target, self.branch, why, self.target))
                    if quiet:                   # #106: nothing the tests could see
                        self.save(lambda x: event(x, "tests not run again", why="%s moved only in "
                                                  "devloop.no_reverify_paths" % self.target), "tests not run again")
                    failed = None if quiet else self.run_cases(t, advisory=False)
                    if failed:
                        return "after taking in %s: %s" % (self.target, failed)
                    tested = tested or not quiet
                if turn is None:
                    turn = self.merge_turn()
                now = self.ticket()
                self.owned(now)
                if brief_revised(now):              # it came while this waited or tested
                    return self.revised_mid_round([], [])
                if self.lacks_main():
                    continue
                head = g.sha("HEAD")
                if self.repo.move_ref(self.target, head, old):
                    self._integrated = head
                    return None
                time.sleep(1)
            return "%s kept moving while merging; try again" % self.target
        finally:
            if turn is not None:
                os.close(turn)

    def merge_turn(self):
        """The target's merge turn (ticketlock.take_merge_turn's fd). The wait does not use up the
        issuer's time. A holder that ends gives its turn back, so the limit is only for one that hangs:
        the longer of devloop.slot_wait_seconds (null = no limit) and devloop.issuer_timeout_seconds,
        then Stuck env."""
        began, told = time.time(), False
        until = slots.wait_deadline(self.cfg, began)
        if until is not None:
            until = max(until, began + self.cfg.issuer_timeout_seconds)
        try:
            while True:
                fd = ticketlock.take_merge_turn(self.cfg, self.target)
                if fd is not None:
                    return fd
                if until is not None and time.time() >= until:
                    raise Stuck("env", "%s passed and is not merged: another ticket has held the merge turn of %s "
                                "for %d s. See which issuer of the group no longer moves, end it, then "
                                "`actl tickets ready %s`." % (self.branch, self.target, until - began, self.id))
                if not told:
                    told = True
                    self.save(lambda x: event(x, "waits for its merge turn", why="another ticket is merging into "
                                              "%s and tests what it took in" % self.target), "waits for its merge turn")
                time.sleep(MAIN_POLL)
        finally:
            self.test_waited += time.time() - began

    def lacks_main(self):
        """main's sha when groups run in parallel and the target does not hold it (an earlier group
        landed), else None. None too in a phase without a fixer: nothing would merge a main that conflicts."""
        if not aggressive_parallel_now(self.cfg) or not self.rules().fixer:
            return None
        main, target = self.repo.sha(self.cfg.main_branch), self.repo.sha(self.target)
        return main if main and target and not self.repo.is_ancestor(main, target) else None

    def wait_for_main(self):
        """#109: wait until the controller (follow_main, or its merge step on a conflict) has merged main
        into the target, at most devloop.slot_wait_seconds; like a slot wait it does not use up the
        issuer's time. Stuck env when it did not happen."""
        main = self.lacks_main()
        if not main:
            return
        self.save(lambda x: event(x, "waits for %s to contain %s %s" % (
            self.target, self.cfg.main_branch, main[:12])), "waits for main")
        began = time.time()
        until = slots.wait_deadline(self.cfg, began)
        try:
            while self.lacks_main():
                if until is not None and time.time() >= until:
                    raise Stuck("env", "%s passed and is not merged: %s still lacks %s %s after %d s "
                                "(devloop.slot_wait_seconds). See the group's history or its page for why that "
                                "merge did not happen, merge %s into %s, then `actl tickets ready %s`." % (
                                    self.branch, self.target, self.cfg.main_branch, main[:12],
                                    time.time() - began, self.cfg.main_branch, self.target, self.id))
                time.sleep(MAIN_POLL)
        finally:
            self.test_waited += time.time() - began

    def verifier_non_tests(self):
        """The paths the verifier's branch changed since it left the target that are not test
        paths (core.cases.is_test_path with the project's test roots), sorted."""
        out = self.repo.out("diff", "--name-only", "%s...%s" % (self.target, self.cases_branch))
        roots = test_roots(self.cfg)
        return sorted(p for p in out.splitlines() if p and not is_test_path(p, roots))

    def verifier_owned_tests(self):
        """The paths the verifier's branch changed since it left the target that are covered by an
        `updates_tests` entry of this ticket (`core.cases.entry_covers`), sorted."""
        owned = self.ticket().get("updates_tests") or []
        if not owned:
            return []
        out = self.repo.out("diff", "--name-only", "%s...%s" % (self.target, self.cases_branch))
        return sorted(p for p in out.splitlines() if p and any(entry_covers(e, p) for e in owned))

    def verifier_other_cases(self):
        """`path::name` for every other ticket's `T<n>Acceptance` definition in `.py` files whose
        AST changed between the merge base and `cases_branch`, sorted."""
        res = self.repo.run("merge-base", self.target, self.cases_branch, check=False)
        if not res.ok or not res.out.strip():
            return []
        base, head = res.out.strip(), self.repo.sha(self.cases_branch)
        if not head:
            return []
        own = case_mark(self.id)
        before = case_definitions(self.repo, base, "Acceptance")
        after = case_definitions(self.repo, head, "Acceptance")
        return ["%s::%s" % (path, name) for path, name in changed_definitions(before, after)
                if name is not None and CASE_RE.search(name) and own not in name]

    def reviewer_changes(self, g, reviewed, r, loose=()):
        """The reviewer only reads: when its run left the ticket worktree on another commit, with
        uncommitted changes or with new untracked files (not in `loose`, those there before it),
        they are discarded (HEAD kept under refs/devloop/dropped/t<N>-review-r<r> when it moved),
        the branch goes back to `reviewed`, one event records it and the round's feedback text is
        returned; None when it changed nothing."""
        head = g.sha("HEAD")
        here = g.current_branch()
        moved = head != reviewed or here != self.branch
        new_files = sorted(set(untracked(g)) - set(loose))
        if not moved and not g.dirty() and not new_files:
            return None
        abort_in_progress(g)
        for path in new_files:
            try:
                os.remove(os.path.join(self.wt, path))
            except OSError:
                pass
        kept = None
        if moved and head:
            kept = "refs/devloop/dropped/t%s-review-r%d" % (self.id, r)
            self.repo.run("update-ref", kept, head, check=False)
        if here != self.branch:
            g.run("checkout", "-q", "--force", self.branch, check=False)
        g.run("reset", "-q", "--hard", reviewed)
        self.save(lambda x: event(x, "reviewer changes discarded", round=r,
                                  **({"kept": kept} if kept else {})), "reviewer changes discarded")
        return ("review refused: the reviewer changed the worktree (%s), which it may not do; its "
                "changes were discarded and %s is back at %s%s" % (
                    "new commits" if moved else "uncommitted changes", self.branch, reviewed[:12],
                    (", its HEAD kept under %s" % kept) if kept else ""))

    def cases_changed(self, g, cases_branch, declared=None, r=None):
        """What the ticket branch changed in the verifier's acceptance cases without declaring it,
        or None (D-110). A case the worker is sure is wrong may be changed when its hand-in lists it
        in `cases_changed` (an entry whose "case" names the class or function); the accepted
        entries are kept, with their round, in the ticket's cases["changed"], so a later round
        need not declare them again (a rewrite of the cases drops them with the cases)."""
        mark = case_mark(self.id)
        keys = changed_definitions(case_definitions(g, g.sha("HEAD"), mark),
                                   case_definitions(self.repo, self.repo.sha(cases_branch), mark))
        if not keys:
            return None
        kept = [c for c in ((self.ticket().get("cases") or {}).get("changed") or []) if isinstance(c, dict)]
        fresh = [dict(c, round=r) for c in (declared if isinstance(declared, list) else [])
                 if isinstance(c, dict) and str(c.get("case") or "").strip()]

        def named(name, entries):
            return name is not None and any(case_named(name, c.get("case")) for c in entries)
        undeclared = [(p, n) for p, n in keys if not named(n, kept + fresh)]
        if undeclared:
            return ("this branch changes the verifier's acceptance cases (%s) without declaring them: %s; "
                    "put them back as they are on %s, or, only when you are sure a case is itself wrong, "
                    "keep the fix and list the case in cases_changed (or hand in revise if the ticket is wrong)"
                    % (mark, ", ".join("%s %s" % (p, n or "(does not parse)") for p, n in undeclared[:10]),
                       cases_branch))
        used = [c for c in fresh if any(n is not None and case_named(n, c.get("case")) for _, n in keys)]
        if used:
            def keep(x):
                if x.get("cases"):
                    x["cases"]["changed"] = list(x["cases"].get("changed") or []) + used
                event(x, "worker changed %d acceptance case(s)" % len(used),
                      cases=[str(c.get("case")) for c in used])
            self.save(keep, "worker declared %d changed case(s)" % len(used))
        return None

    def run_cases(self, t, advisory=True):
        """The tests that must pass before the merge, in one test slot taken when the first of them
        runs, each gate only after the one before it passed: the verifier's acceptance cases
        (cases.run), then the worker's own unit tests (unit_ids, D-118), then the existing tests that
        name what the ticket changed (affected_ids, #58; worked out only once the others passed),
        then the tests the project's map selects for the changed non-test files (#95). `advisory`
        False (integrate: they ran this round, before the target was taken in) leaves out the last
        two (D-164). Each run gets
        budget(): its own cap, keeping MERGE_MARGIN for the merge. Returns the round's feedback when
        one is not green (Stuck env when the environment is not usable), else None."""
        ids = (t.get("cases") or {}).get("run") or []
        if not ids and has_verifier(t) and self.verifies(t):
            return ("the ticket needs a verifier and has no acceptance cases; it is not "
                    "merged untested")
        self._memo = {}           # changed files, select answers, file texts: once per run_cases
        self._gate_units = []     # #74: the unit ids this gate ran, the ticket's unit_ids when it merges
        self._gate_affected = []
        held = []

        weight = []

        def take(run=()):
            """Hold a test run fit for the ids `run`: a light one is let go before a heavy one starts."""
            is_light = slots.light(self.cfg, run)
            if held and (is_light or not weight[-1]):
                return
            self.check_time()
            if held:
                held.pop().release()
            held.append(self.test_slot(run, accepted=not advisory))
            weight.append(is_light)
        self._take = take         # loadable (unit_ids) imports the worker's modules: in the slot too
        try:
            if ids:
                take(ids)
                failed = self.case_run(ids)
                if failed:
                    return failed
            units = self.unit_ids(ids)
            self._gate_units = list(units)
            if units:
                take(units)
                failed = self.unit_run(units)
                if failed:
                    return failed
            over = time.time() >= self.own_deadline
            if not advisory or over:
                self.save(lambda x: event(x, "affected and selected tests not run%s" % (" again" if not advisory else ""),
                                          why="%s; left to the group regression" % (
                                              "another ticket moved the target" if not advisory else
                                              "the issuer's time (devloop.issuer_timeout_seconds) is over")),
                          "affected and selected tests not run")
                return None
            touched = self.affected_ids(ids, units)
            if touched:
                take(touched)
                failed = self.affected_run(touched)
                if failed:
                    return failed
            selected = self.selected_ids(ids, units, self._gate_affected)
            if selected:
                take(selected)
                return self.advisory_run("selected", selected)
            return None
        finally:
            self._take = None
            for slot in held:
                slot.release()

    def memo(self, key, make):
        """make() once per key within one run_cases (the ticket branch does not move meanwhile)."""
        cache = self.__dict__.setdefault("_memo", {})
        if key not in cache:
            cache[key] = make()
        return cache[key]

    def changed_files(self):
        return self.memo("changed", lambda: Git(self.wt).changed_files(self.target))

    def select(self, paths):
        """testrun.select of `paths` on the ticket branch, (ids, unmapped, why), asked once."""
        def ask():
            self.check_time()
            return testrun.select(self.cfg, self.wt, paths, timeout=self.left())
        ids, unmapped, why = self.memo(("select", tuple(paths)), ask)
        return list(ids), list(unmapped), why

    def text(self, path):
        """The text of `path` in the ticket's worktree, None when it cannot be read; read once."""
        def read():
            try:
                with open(os.path.join(self.wt, path), encoding="utf-8", errors="replace") as fh:
                    return fh.read()
            except OSError:
                return None
        return self.memo(("text", path), read)

    def budget(self, cap=None, limit=None, least=RUN_MIN, advisory=False):
        """(seconds, limit name) a pre-merge test run may take (#59): `cap` (named `limit`; none =
        no cap of its own), or less when the issuer has less time left than that plus MERGE_MARGIN
        (at most a quarter of devloop.issuer_timeout_seconds) for the merge; seconds None when that
        is under `least` (RUN_MIN; the cases and unit tests, which must run, take 1). A finishing
        round (#115) holds only an `advisory` run to the issuer's time left."""
        margin = min(MERGE_MARGIN, self.cfg.issuer_timeout_seconds / 4.0)
        room = (self.own_deadline if advisory else self.deadline) - time.time() - margin
        if cap is not None and cap <= room:
            return int(cap), limit
        return (int(room) if room >= least else None), ISSUER_LEFT

    def gate_run(self, kind, ids, cap=None, limit=None, tree=None, least=RUN_MIN):
        """Run `ids` in `tree` (the ticket's worktree) within budget(cap, limit, least), the run kept
        under runs/<id>/<kind>; its testrun.classify Verdict, with `.budget` = (seconds, limit name).
        No time for it: a NOT_FINISHED verdict and no run - except for a gate that must run (the
        cases and the unit tests, MUST_RUN): Stuck timeout, since a free round would only time out
        too (D-126 re-review item 4).

        A gate that must run, on the ticket's worktree, resumes a round that ended free
        'unfinished' (#77): the ids that passed in the round before are carried over (carried_over)
        and only the others run; the verdict covers the whole selection (the carried ids as `pass`
        rows, carried_rows). With every id carried over nothing runs. `.gate` names the gate; what
        the run gave is kept per gate for the round (note_gate)."""
        own = kind in MUST_RUN and tree is None
        carried = self.carried_over(kind, ids) if own else {}
        todo = [i for i in ids if i not in carried]
        if not todo:
            verdict = testrun.classify(testrun.Outcome(testrun.GREEN, rows=carried_rows(carried), elapsed=0.0))
            verdict.budget, verdict.gate = (None, limit), kind
            self.note_gate(kind, ids, todo, carried, verdict, [])
            return verdict
        seconds, limit = self.budget(cap, limit, least, advisory=kind in ADVISORY_RUNS and tree is None)
        if kind in MUST_RUN and seconds is None:      # budget() gives None under `least`
            raise Stuck("timeout", "no time left for the %s run before merging: under %d s of "
                        "devloop.issuer_timeout_seconds (%d s) is left after the %d s kept for the merge"
                        % (kind, least + 1, self.cfg.issuer_timeout_seconds,
                           min(MERGE_MARGIN, self.cfg.issuer_timeout_seconds / 4.0)))
        if seconds is None:
            out = testrun.Outcome(testrun.UNMEASURED, timed_out=True,
                                  detail="no time left for the run (%s)" % limit)
        else:
            out = testrun.run(self.cfg, tree or self.wt, "run", todo, timeout=seconds, limit=limit,
                              keep_dir=os.path.join(self.cfg.runs_dir(self.id), kind))
            self.ran(out)
        rows = list(out.rows)
        if carried:
            out.rows = rows + carried_rows(carried)
        verdict = testrun.classify(out, advisory=kind in ADVISORY_RUNS)
        verdict.budget, verdict.gate = (seconds, limit), kind
        if seconds is not None and out.timeout and out.timeout < seconds:
            verdict.budget = (out.timeout, out.limit or limit)   # tests.timeout_seconds.<command> was less (#65)
        if own:
            self.note_gate(kind, ids, todo, carried, verdict, rows)
        return verdict

    def ran(self, out):
        """Count one of the issuer's own test runs (its Outcome `out`) in self.tested and in the
        round's share (#78)."""
        took = out.elapsed if isinstance(out.elapsed, (int, float)) else 0.0
        self.tested, self.test_runs = self.tested + took, self.test_runs + 1
        self._round_tested, self._round_runs = self._round_tested + took, self._round_runs + 1

    def note_gate(self, kind, ids, todo, carried, verdict, rows):
        """Keep for the round what gate `kind` gave (#77): {"gate", "selected" (ids), "ran" (todo),
        "carried", "done" (todo ids that passed: all on green, testrun.passed_ids of the run's
        `rows` when it did not finish, none on red), "elapsed", "seconds" and "limit" (the limit
        that applied), "sha" (the ticket worktree's HEAD), "passed" ({id: [round, sha]}: the
        carried ids with their origin and the ids passed now)}."""
        if self._gates is None:
            self._gates = {}
        head = Git(self.wt).sha("HEAD") or ""
        if verdict.kind == testrun.GREEN:
            new = list(todo)
        elif verdict.kind == testrun.NOT_FINISHED:
            new = testrun.passed_ids(todo, rows)
        else:
            new = []
        passed = dict(carried)
        passed.update((i, [self._round_no, head]) for i in new)
        seconds, limit = verdict.budget
        elapsed = verdict.out.elapsed if isinstance(verdict.out.elapsed, (int, float)) else 0.0
        self._gates[kind] = {"gate": kind, "selected": len(ids), "ran": len(todo), "carried": len(carried),
                             "done": len(new), "elapsed": int(elapsed), "seconds": seconds, "limit": limit,
                             "sha": head, "passed": passed}

    def carried_over(self, kind, ids):
        """{id: [round, sha]} of `ids` the gate `kind` need not run again this round (#77): the ids
        that passed in that gate in the round before, when that round ended free 'unfinished' (its
        round_log "unfinished" record keeps them with the round and the commit they passed at),
        less every id the files changed since that commit cover (covered_since): those run again,
        and all of a commit's ids when that cannot be told. One `tests carried over` event names
        what is kept (and from which round and commit) and what runs again and why; the round's
        `carried` record keeps the same."""
        r = self._round_no
        if not r or r < 2:
            return {}
        t = self.ticket()
        rec = _newest_per_round(t, "unfinished").get(r - 1)
        if _newest_per_round(t, "free").get(r - 1) != "unfinished" or not isinstance(rec, dict):
            return {}
        wanted = set(ids)
        cand = {i: o for i, o in ((rec.get("passed") or {}).get(kind) or {}).items()
                if i in wanted and isinstance(o, list) and len(o) == 2 and o[1]}
        if not cand:
            return {}
        head = Git(self.wt).sha("HEAD") or ""
        kept, rerun, whys = {}, [], []
        for sha in sorted(set(o[1] for o in cand.values())):
            group = [i for i in ids if i in cand and cand[i][1] == sha]
            covered, why = self.covered_since(sha, head)
            if why:
                rerun += group
                whys.append("since %s: %s" % (sha[:12], why))
                continue
            for i in group:
                if any(testrun.ids_overlap(i, c) for c in covered):
                    rerun.append(i)
                else:
                    kept[i] = cand[i]
            changed = [i for i in group if i in rerun]
            if changed:
                whys.append("since %s the code they cover changed: %s" % (sha[:12], " ".join(changed[:10])))
        origins = []
        for i, (n, sha) in kept.items():
            found = [o for o in origins if o["round"] == n and o["sha"] == sha]
            if found:
                found[0]["count"] += 1
                if len(found[0]["ids"]) < 20:
                    found[0]["ids"].append(i)
            else:
                origins.append({"round": n, "sha": sha, "count": 1, "ids": [i]})
        if origins:
            self._carried = dict(getattr(self, "_carried", None) or {}, **{kind: origins})
        self.save(lambda x: event(x, "tests carried over", gate=kind, count=len(kept), ids=list(kept)[:20],
                                  **({"from": [{"round": o["round"], "sha": o["sha"][:12], "count": o["count"]}
                                               for o in origins]} if origins else {}),
                                  **({"rerun": rerun[:20], "rerun_count": len(rerun),
                                      "why": "; ".join(whys)[:500]} if rerun else {})),
                  "tests carried over")
        return kept

    def covered_since(self, sha, head):
        """(test ids, None) the files changed between commit `sha` and `head` (git diff) cover, or
        (None, why) when that cannot be told (#77): the ids the project's `select` maps the changed
        files to, and those of the test files that name a function, class or old string the change
        touched in any file (core.affected over the diff, as the affected tests are found, with no
        token dropped as too generic). A changed file that select leaves unmapped and that names
        no such token (a binary, a style sheet, a data file) could touch any test: (None, why)."""
        if not sha or not head:
            return None, "no commit to compare with"
        if sha == head:
            return [], None
        g = Git(self.wt)
        if not g.sha(sha):
            return None, "commit %s is gone" % sha[:12]
        res = g.run("-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", sha, head, check=False)
        diff = self.affected_diff(g, "%s..%s" % (sha, head)) if res.ok else None
        if diff is None:
            return None, "git cannot diff %s against %s" % (sha[:12], head[:12])
        paths = [p for p in res.out.splitlines() if p.strip()]
        if not paths:
            return [], None
        ids, unmapped, why = self.select(paths)
        if why:
            return None, "select could not map the changed files: %s" % why
        silent = [p for p in unmapped
                  if affected_mod.tokens(diff, keep=lambda q, p=p: q == p) == ([], [])]
        if silent:
            return None, ("changed files that select does not map and that name no function or "
                          "string: %s" % " ".join(silent[:5]))
        names, texts = affected_mod.tokens(diff)
        if names or texts:
            hits, _ = self.affected_paths(g, test_roots(self.cfg), names, texts, skip=(), generic=None)
            if hits:
                more, _, why = self.select(sorted(hits))
                if why:
                    return None, "select could not map the test files that name the change: %s" % why
                ids = ids + [i for i in more if i not in ids]
        return ids, None

    def strict(self, label, v):
        """The feedback of a case or unit run that is not green. Environment not usable: Stuck env.
        A counted red: its failing rows (rows that only did not run or finish named apart, not as
        failing). Only rows that did not run or finish, or a run its own limit cut: the round goes
        back free ('unfinished': nothing was judged red; the cases are still unverified, so nothing
        merges); its feedback says it was a timeout (#65). Could not measure: the round goes back,
        as ever."""
        if v.kind == testrun.ENV:
            raise Stuck("env", v.out.summary())
        later = ("did not run or did not finish (not counted as red): %s"
                 % " ".join(v.ids(v.unfinished)[:10])) if v.unfinished else ""
        if v.kind == testrun.RED:
            text = "%s: %s" % (label, testrun.Outcome(testrun.RED, failures=v.red).summary())
            log = getattr(v.out, "log_dir", None)
            return text + ("\n" + later if later else "") + (
                "\nfull output: " + os.path.join(log, "run.log") if log else "")
        if v.kind == testrun.NOT_FINISHED:
            self._free = "unfinished"
            seconds, limit = v.budget
            rec = (self._gates or {}).get(getattr(v, "gate", None))
            resume = ""
            if rec is not None:
                self._unfinished = dict({k: x for k, x in rec.items() if k != "passed"},
                                        passed={k: g["passed"] for k, g in self._gates.items()})
                self.stop_unfinished(label, rec)
                if limit != ISSUER_LEFT:      # #78: a test limit cut it, not the issuer's own time
                    self.free_tested += self._round_tested
                    self.free_runs += self._round_runs
                    self._round_tested, self._round_runs = 0.0, 0
                kept = len(rec["passed"])
                if kept:
                    resume = ("; the next round runs only the %d id(s) that did not pass: the %d that "
                              "passed are kept unless the code they cover changes"
                              % (rec["selected"] - kept, kept))
            name = self.issuer_left_name() if limit == ISSUER_LEFT else limit
            within = "%s, %s" % ("%d s" % seconds if seconds else "the time left", name)
            if later:
                return ("%s: timeout: the run stopped at its time limit (%s), not on a red test; "
                        "%s; the round is free%s" % (label, within, later, resume))
            return ("%s: timeout: did not finish within its time limit (%s): %s; not counted as red, "
                    "the round is free%s" % (label, within, v.out.detail, resume))
        return "%s: %s" % (label, v.out.summary())

    def stop_unfinished(self, label, rec):
        """#77: when the gate of `rec` (this round's note_gate record) was cut by the same test
        limit in devloop.max_unfinished_rounds rounds in a row (this one included; null = never),
        the ticket stops: Stuck timeout whose text (TEST_LIMIT_HEAD) gives each run's time and how
        far it got, their sum, and a tests.timeout_seconds value to set (suggested_limit). A run the
        issuer's own time left cut does not count (its stop is the issuer's timeout)."""
        most = self.cfg.max_unfinished_rounds
        if not most or rec.get("limit") == ISSUER_LEFT or not rec.get("seconds"):
            return
        r = self._round_no or 0
        streak = unfinished_streak(self.ticket(), r, rec, most) + [(r, rec)]
        if len(streak) < most:
            return
        seconds, limit = int(rec["seconds"]), rec["limit"]
        key = limit if str(limit).startswith("tests.timeout_seconds.") else "tests.timeout_seconds.run"
        lines = ["%s: the %s stopped at its time limit of %d s (%s) in %d round(s) in a row "
                 "(devloop.max_unfinished_rounds), each time before all %d selected id(s) had run:"
                 % (TEST_LIMIT_HEAD, label, seconds, limit, len(streak), rec["selected"])]
        for n, x in streak:
            lines.append("- round %d: ran %d id(s)%s for %d s; %d of them passed, the rest did not run "
                         "or did not finish" % (n, x.get("ran", 0), " (%d more carried over as passed)"
                                                % x["carried"] if x.get("carried") else "",
                                                x.get("elapsed", 0), x.get("done", 0)))
        elapsed = sum(int(x.get("elapsed") or 0) for _, x in streak)
        done = sum(int(x.get("done") or 0) for _, x in streak)
        need, suggest = suggested_limit(seconds, elapsed, done, rec["selected"])
        lines.append("these runs took %d s (%d min) in all" % (elapsed, elapsed // 60))
        if need is None:
            lines.append("no id passed in them, so one id alone may need more than %d s: set %s to at "
                         "least %d in board/config.json, or narrow the selection, then retry"
                         % (seconds, key, suggest))
        else:
            lines.append("at their pace (%d s for %d passed id(s)) the whole selection of %d id(s) needs "
                         "about %d s in one run: set %s to %d (that, plus a quarter, rounded up to whole "
                         "5 minutes) in board/config.json, or narrow the selection, then retry"
                         % (elapsed, done, rec["selected"], need, key, suggest))
        lines.append("the ticket stopped here instead of running the same selection into the same "
                     "limit until devloop.max_rounds; its rounds were free and the worker was not "
                     "held to them")
        raise Stuck("timeout", "\n".join(lines))

    def case_run(self, ids):
        v = self.gate_run("cases", ids, least=1)
        if v.kind != testrun.GREEN:
            return self.strict("verifier cases", v)
        mine = [r for r in v.out.rows if testrun.is_case_id(r.get("id"), self.id)]
        if not mine:
            return "verifier cases: no acceptance case named %s ran" % case_mark(self.id)
        bad = ["%s (%s)" % (r.get("id"), r.get("status")) for r in mine if r.get("status") != "pass"]
        if bad:
            return "verifier cases: these cases did not pass: %s" % ", ".join(bad[:10])
        return None

    def unit_paths(self):
        """The worker's unit test files (D-118): the test paths (is_test_path with the project's
        rules) the ticket branch added or changed since it left the target and still has, without
        the verifier's: a file exactly as the cases branch has it, or one that carries the case mark
        and differs from the cases branch's only in its case classes (or that branch lacks it). A
        file both changed is the worker's too when it changed more than the case classes."""
        g = Git(self.wt)
        mark = case_mark(self.id)
        roots = test_roots(self.cfg)
        theirs = self.cases_branch if self.repo.sha(self.cases_branch) else None
        out = []
        if not self.repo.sha(self.target):
            return out                      # no target to compare with: no unit run (the cases still gate)
        for path in self.changed_files():
            if not is_test_path(path, roots) or not os.path.isfile(os.path.join(self.wt, path)):
                continue
            if theirs and blob(g, theirs, path) == blob(g, "HEAD", path):
                continue
            text = self.text(path)
            if text is None:
                continue
            if mark in text and not (theirs and blob(g, theirs, path)
                                     and changed_beyond_cases(g, theirs, "HEAD", path)):
                continue
            out.append(path)
        return out

    def _unit_classes(self, path):
        """The AST guess (test_classes) of the classes of the worker's test file `path` that are no
        case, or None when it does not parse: used only when `loadable` gives no answer for it."""
        text = self.text(path)
        if text is None:
            return None
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return None
        return [name for name in test_classes(tree) if not testrun.is_case_id(name)]

    def unit_ids(self, case_ids=()):
        """The ids of the worker's unit tests as the project's `select` maps unit_paths; [] when
        there are none or select cannot map them (one history event says which files were not run)."""
        paths = self.unit_paths()
        if not paths:
            return []
        ids, unmapped, why = self.select(paths)
        ids = [i for i in ids if i not in case_ids]
        if not why:
            ids = self._split_shared(paths, ids, case_ids)
        skipped = paths if why else unmapped
        if skipped:
            why = why or "the test interface's select maps them to no id"
            self.save(lambda x: event(x, "unit tests not run before merging", paths=skipped[:10], why=why),
                      "unit tests not run")
        return ids

    def loadable(self, paths, instead="the AST guess is used"):
        """testrun.loadable of `paths`, asked in the test slot (it imports the worker's modules) and
        within the unit gate's budget; {} when no time is left. An answer that is no list of ids is
        no answer for its file (`instead` says what is done then); an answer refused (testrun.loadable's
        problems) leaves one `loadable answer ignored` event."""
        take = getattr(self, "_take", None)
        if take is not None:
            take()
        self.check_time()
        seconds, _ = self.budget(least=1)
        if seconds is None:
            return {}
        problems = []
        loads = testrun.loadable(self.cfg, self.wt, paths, timeout=seconds, problems=problems)
        if problems:
            self.save(lambda x: event(x, "loadable answer ignored", paths=list(paths)[:10],
                                      why="; ".join(problems)[:500] + "; " + instead),
                      "loadable answer ignored")
        return loads

    def _split_shared(self, paths, ids, case_ids):
        """A file the worker and the verifier both changed selects one id that would run the
        verifier's cases again: an id some case id is nested under becomes the ids of that file
        that load and are no case, as the test interface's `loadable` answers (#57), or, when it
        gives no answer for the file, one id per class the AST guess finds (_unit_classes). The id
        stays whole when neither answers."""
        shared = [p for p in paths if case_mark(self.id) in (self.text(p) or "")]
        if not shared:
            return ids
        loads = self.loadable(shared)
        for path in shared:
            mine, _, why = self.select([path])
            if why:
                continue
            for ident in [i for i in mine if i in ids
                          and any(c != i and testrun.nested(c, i) for c in case_ids)]:
                if path in loads:
                    split = [x for x in loads[path] if not testrun.is_case_id(x)]
                else:
                    classes = self._unit_classes(path)
                    if classes is None:
                        continue
                    split = ["%s.%s" % (ident, c) for c in classes]
                at = ids.index(ident)
                ids[at:at + 1] = [x for x in split if x not in ids]
        return ids

    def not_run_by_worker(self, ids):
        """True when this round's worker asked for a run of every one of `ids` and got none (#111:
        run_tests.py found no test place, slots.NOT_RUN in its run directory)."""
        r = int(self.ticket().get("round") or 0)
        for p in self.started_agents:
            if p.role != "worker" or p.round_no != r:
                continue
            try:
                with open(os.path.join(p.run_dir, slots.NOT_RUN)) as fh:
                    asked = json.load(fh).get("ids") or []
            except (OSError, ValueError, AttributeError):
                continue
            if ids and all(any(testrun.ids_overlap(str(a), i) for a in asked) for i in ids):
                return True
        return False

    def unit_red(self, label, v):
        """strict() of a red unit run; the round is free when the worker could not run what is red (#111)."""
        text = self.strict(label, v)
        if v.kind == testrun.RED and self.not_run_by_worker(v.ids(v.red)):
            self._free = "agent_env"
            text += ("\nthe worker asked to run these and the machine had no free test place; the round is free")
        return text

    def unit_run(self, ids):
        """The worker's unit tests (D-118). A counted red is run once more on the ticket's base
        (base_failures, #64): a failing test that fails there the same way (testrun.red_before with
        `same`: a test the base lacks fails there only to load) was red before the ticket - an
        earlier member left the target red - and is not held against it: one event on the ticket
        and one page per group (note_base_red). When the base run gives no answer, every red counts."""
        v = self.gate_run("unit", ids, least=1)
        if v.kind == testrun.GREEN:
            return None
        label = "unit tests (%s)" % " ".join(ids[:10])
        if v.kind != testrun.RED:
            return self.strict(label, v)
        old, why = self.base_failures(v.ids(v.red), None, None, kind="unit-base")
        if old is None:
            self.save(lambda x: event(x, "unit tests not compared with the base", ids=v.ids(v.red)[:20],
                                      why=why), "unit tests not compared with the base")
            return self.unit_red(label, v)
        before = [r for r in v.red if testrun.red_before(r, old.red, same=True)]
        if not before:
            return self.unit_red(label, v)
        self.note_base_red(v.ids(before), old.base)
        kind = (testrun.RED if len(before) < len(v.red) else
                testrun.NOT_FINISHED if v.unfinished else testrun.GREEN)
        if kind == testrun.GREEN:
            return None
        rest = testrun.Verdict(kind, v.out, [r for r in v.red if r not in before], v.unfinished)
        rest.budget, rest.gate = v.budget, getattr(v, "gate", None)
        return self.unit_red(label, rest) + "\nred on %s before this ticket, not counted: %s" % (
            self.target, " ".join(v.ids(before)[:10]))

    def note_base_red(self, ids, base):
        """Ids red on the target before this ticket (#64): one event on the ticket, and one decision
        page for the group (ref its id, the ids in `base_red`) naming only the ids no earlier page
        of the group named, so the members that meet the same red tests page once."""
        ids = [str(i) for i in ids]
        base = str(base or "?")

        def change(tx):
            t = tx.ticket(self.id)
            self.owned(t)
            event(t, "unit tests red on the base too", ids=ids[:20], base=base[:12])
            tx.put_ticket(t)
            group = t.get("group") or (self.target[len("int/"):] if self.target.startswith("int/") else None)
            if not group:
                return
            known = set()
            for row in tx.data.inbox.values():
                if str(row.get("ref")) == group and isinstance(row.get("base_red"), list):
                    known.update(str(x) for x in row["base_red"])
            new = sorted(set(ids) - known)
            if not new:
                return
            text = "\n".join([
                "red on %s before #%s (at %s): %s" % (self.target, self.id, base[:12], " ".join(new[:20])),
                "#%s's unit tests failed on these, and they fail the same way on %s where #%s's round "
                "started, so they are not held against #%s: a member merged into %s earlier left them "
                "red (its own pre-merge runs did not select them). The group's regression meets them "
                "and its fixer works on them; to have them fixed sooner, revise the member that broke "
                "them or open a ticket for them." % (self.id, self.target, self.id, self.id, self.target)])
            page_in(tx, "decision", group, text, base_red=new, **pages.ask(
                "%s is red on %d test(s) before #%s: leave them to the group's regression and fixer?"
                % (self.target, len(new), self.id),
                [pages.option("ack", "nothing changes: the members go on; the regression of %s meets "
                                     "these tests and its fixer works on them" % group)],
                "ack: the regression of %s meets them anyway" % group))
        self.pool.update(change, "#%s: unit tests red on the base too" % self.id)

    def affected_diff(self, g, revs):
        """The `git diff -U0` text of `revs` ("A...HEAD", "A..B") with git's diff drivers set
        through a temporary attributes file and the rules of those git does not build in through
        `-c` (they name the enclosing function in the hunk headers); None when git cannot give it."""
        attrs = os.path.join(self.cfg.runs_dir(self.id), "affected.gitattributes")
        osx.makedirs(os.path.dirname(attrs))
        with open(attrs, "w") as fh:
            fh.write(affected_mod.attributes())
        rules = [a for c in affected_mod.config() for a in ("-c", c)]
        res = g.run("-c", "core.attributesFile=" + attrs, *rules, "-c", "core.quotePath=false", "diff",
                    "--unified=0", "--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/",
                    revs, check=False)
        return res.out if res.ok else None

    def affected_tokens(self, g, roots):
        """(names, texts) the ticket branch changed since it left the target, in files that are
        not test paths (core.affected.tokens over affected_diff); the texts also hold the basenames
        of those changed files (a test asserting a file's structure names the file, L6b)."""
        diff = self.affected_diff(g, "%s...HEAD" % self.target)
        if diff is None:
            return [], []
        keep = lambda path: not is_test_path(path, roots)  # noqa: E731
        names, texts = affected_mod.tokens(diff, keep=keep)
        files = {os.path.basename(p) for p in self.changed_files() if keep(p)}
        return names, sorted(set(texts) | {f for f in files if len(f) >= affected_mod.MIN_LEN})

    def affected_paths(self, g, roots, names, texts, skip=None, generic=affected_mod.GENERIC_FILES):
        """({test path: hits}, generic tokens): the test files of the worktree (is_test_path) that
        name a token, hits = how often (a name as a whole word, a text anywhere), without the files
        in `skip` (default: the files the ticket branch changed - the worker's unit tests and the
        verifier's cases run anyway); a token more than `generic` of those files name is dropped
        (core.affected.GENERIC_FILES, #59; None = none is dropped)."""
        changed = set(self.changed_files() if skip is None else skip)
        per_token = {}
        for words, toks in ((True, names), (False, texts)):
            if not toks:
                continue
            pats = os.path.join(self.cfg.runs_dir(self.id),
                                "affected-%s.txt" % ("names" if words else "texts"))
            with open(pats, "w", encoding="utf-8") as fh:
                fh.write("".join(x + "\n" for x in toks))
            res = g.run("-c", "core.quotePath=false", "grep", "-o", "-z", "-I", "-F",
                        *(["-w"] if words else []), "-f", pats, check=False)
            for tok, per in affected_mod.matches(res.out if res.rc == 0 else "").items():
                mine = per_token.setdefault(tok, {})
                for path, n in per.items():
                    mine[path] = mine.get(path, 0) + n
        return affected_mod.narrow(per_token, keep=lambda p: is_test_path(p, roots) and p not in changed,
                                   generic=float("inf") if generic is None else generic)

    def affected_ids(self, case_ids=(), unit_ids=()):
        """The ids of the existing test files that name a function or an old string the ticket
        changed (#58), as the project's `select` maps them plus the recorded case ids of the other
        tickets whose acceptance cases they hold (landed_case_ids, T-c), without the case and unit ids (nor an id
        either is nested in or under); the files holding those cases first, outside the cap (L6b), then
        at most devloop.affected_tests other files, most hits first, and of all these only as many
        (in that order) as keep the ids within core.affected.MAX_IDS (#59; one
        history event counts the rest); [] when off (0), nothing matches or select cannot map them
        (one history event)."""
        most = self.cfg.affected_tests
        if not most or not self.repo.sha(self.target):
            return []
        self.check_time()
        g = Git(self.wt)
        roots = test_roots(self.cfg)
        names, texts = self.affected_tokens(g, roots)
        if not names and not texts:
            return []
        hits, generic = self.affected_paths(g, roots, names, texts)
        if generic:
            self.save(lambda x: event(x, "affected tokens too generic", count=len(generic),
                                      tokens=generic[:10], files=affected_mod.GENERIC_FILES),
                      "affected tokens too generic")
        paths = sorted(hits, key=lambda p: (-hits[p], p))
        _, cases = self.landed_case_ids(paths)
        paths = [p for p in paths if p not in cases]
        if len(paths) > most:
            rest, paths = paths[most:], paths[:most]
            self.save(lambda x: event(x, "affected tests skipped", count=len(rest), paths=rest[:10],
                                      limit=most), "affected tests skipped")
        paths = cases + paths
        if not paths:
            return []
        drop = list(case_ids) + list(unit_ids)

        def mapped(ps):
            ids, unmapped, why = self.select(ps)
            cases, covered = self.landed_case_ids(ps)
            ids += [i for i in cases if not any(testrun.ids_overlap(i, x) for x in ids)]
            ids = [i for i in ids if not any(testrun.ids_overlap(i, c) for c in drop)]
            return ids, [p for p in (ps if why else unmapped) if p not in covered], why
        ids, skipped, why = mapped(paths)
        if not why and len(ids) > affected_mod.MAX_IDS:
            per_file, skipped = [], []
            for path in paths:
                mine, lost, why = mapped([path])
                skipped += lost
                per_file.append((path, mine))
            ids, paths, rest = affected_mod.cap_ids(per_file)
            if rest:
                self.save(lambda x: event(x, "affected tests skipped", count=len(rest), paths=rest[:10],
                                          ids=affected_mod.MAX_IDS), "affected tests skipped")
        if skipped:
            why = why or "the test interface's select maps them to no id"
            self.save(lambda x: event(x, "affected tests not run before merging", paths=skipped[:10],
                                      why=why), "affected tests not run")
        if ids:
            self.save(lambda x: event(x, "affected tests", ids=ids[:20], paths=paths[:10],
                                      tokens=[t for t in names + texts if t not in generic][:20]),
                      "affected tests")
        return ids

    def landed_case_ids(self, paths):
        """(ids, paths): the recorded case ids (`cases.run`) of the other tickets whose acceptance
        cases (T<n>Acceptance) are in `paths`, and the paths that gave some. The project's `select`
        maps a changed test file to the tests guarding it, which need not be the file's own cases
        (a downstream pool maps verify/*.py to its guard modules), so an old case naming what this ticket
        changed would not run before the merge (T-c). A recorded id of another file is not used: the
        cases were moved since and it may not load (#114); the ids the file's cases have now, as the test
        interface's `loadable` answers, take its place, or the file is left to `select`."""
        snap = self.pool.snapshot()
        ids, covered = [], []
        for path in paths:
            for n in sorted(set(CASE_RE.findall(self.text(path) or "")), key=int):
                t = snap.ticket(n) if n != self.id else None
                run = ((t or {}).get("cases") or {}).get("run") or []
                mine = [i for i in run if not testrun.of_other_file(i, path)]
                if run and not mine:
                    loads = self.memo(("loadable", path), lambda p=path: self.loadable(
                        [p], instead="the file is left to select"))
                    mine = [i for i in loads.get(path) or [] if testrun.is_case_id(i, n)]
                mine = [i for i in mine if i not in ids]
                ids += mine
                if mine and path not in covered:
                    covered.append(path)
        return ids, covered

    def selected_ids(self, case_ids=(), unit_ids=(), affected_ids=()):
        """The ids the project's `select` gives for the files the ticket branch changed that are no
        test files (#95), without an id the cases, the unit tests or the finished affected ids of this
        round already ran (nor one they are nested in or under). It is the project's own answer:
        no GENERIC_FILES, devloop.affected_tests or MAX_IDS; `unmapped` lines are ignored. [] when
        none is left or select cannot answer (one `selected tests not run before merging` event)."""
        roots = test_roots(self.cfg)
        paths = [p for p in self.changed_files() if not is_test_path(p, roots)]
        if not paths:
            return []
        ids, _, why = self.select(paths)
        if why:
            self.save(lambda x: event(x, "selected tests not run before merging", paths=paths[:10], why=why),
                      "selected tests not run")
            return []
        drop = list(case_ids) + list(unit_ids) + list(affected_ids)
        ids = [i for i in ids if not any(testrun.ids_overlap(i, old) for old in drop)]
        if ids:
            self.save(lambda x: event(x, "selected tests", ids=ids[:20], paths=paths[:10]),
                      "selected tests")
        return ids

    def advisory_not_counted(self, kind, ids, why):
        """One history event: these advisory ids gave no answer the worker can be held to."""
        name = "%s tests not counted" % kind
        self.save(lambda x: event(x, name, count=len(ids), ids=list(ids)[:20],
                                  why=why + "; left to the group regression"), name)

    def affected_run(self, ids):
        """advisory_run of the affected ids (#59)."""
        return self.advisory_run("affected", ids)

    def advisory_run(self, kind, ids):
        """Run advisory ids on the ticket branch (inside run_cases' test slot) within
        budget(devloop.affected_tests_seconds). It is advisory (#59): only a counted red of
        testrun.classify that does not fail on the base too (base_failures, in what is left of the
        same limit) is the round's feedback. Ids that did not run or finish, a run that its limit
        cut, could not measure or found the environment unusable, and failures the base run gives
        no answer for are not counted (one `<kind> tests not counted` event); the result is then
        None."""
        began = time.time()
        v = self.gate_run(kind, ids, self.cfg.affected_tests_seconds, AFFECTED_LIMIT)
        if kind == "affected" and v.kind in (testrun.GREEN, testrun.RED, testrun.NOT_FINISHED):
            unfinished = v.ids(v.unfinished)
            self._gate_affected = [i for i in ids
                                   if not any(testrun.ids_overlap(i, old) for old in unfinished)]
        if v.kind == testrun.GREEN:
            return None
        budget, limit = v.budget
        if budget is None:
            self.advisory_not_counted(kind, ids, "no time left for the %s run (%s)" % (kind, limit))
            return None
        if v.unfinished:
            self.advisory_not_counted(kind, v.ids(v.unfinished), "they did not run or did not finish "
                                      "(limit %d s, %s)" % (budget, limit))
        if v.kind != testrun.RED:
            if not v.unfinished:
                self.advisory_not_counted(kind, ids, "the %s run (limit %d s, %s): %s"
                                          % (kind, budget, limit, v.out.summary()))
            return None
        red = v.ids(v.red)
        old, why = self.base_failures(red, budget - (time.time() - began), limit,
                                      kind="%s-base" % kind)
        if old is None:
            self.advisory_not_counted(kind, red, why)
            return None
        before = [str(r["id"]) for r in v.red if testrun.red_before(r, old.red)]
        unknown = [str(r["id"]) for r in v.red if str(r["id"]) not in before
                   and any(testrun.ids_overlap(str(r["id"]), u) for u in old.ids(old.unfinished))]
        counted = [r for r in v.red if str(r["id"]) not in before + unknown]
        if unknown:
            self.advisory_not_counted(kind, unknown, "they did not run or did not finish on the base %s"
                                      % str(old.base)[:12])
        if before:
            name = "%s tests red on the base too" % kind
            self.save(lambda x: event(x, name, ids=before[:20]), "%s tests red on the base" % kind)
        if not counted:
            return None
        lines = ["existing tests (%s) fail on %s:" % (" ".join(ids[:10]), self.branch)]
        for r in counted[:20]:
            lines.append("- %s: %s" % (r.get("id"), _last_line(
                r.get("message") or r.get("excerpt") or r.get("exception"))))
        if kind == "affected":
            lines.append("these existing tests reference what this ticket changed; if the ticket "
                         "deliberately changes that behaviour, update the test and declare it in "
                         "tests_changed; otherwise fix the code")
        else:
            lines.append("the project's test map (select) picks these tests for the files this ticket "
                         "changed; if the ticket deliberately changes that behaviour, update the test "
                         "and declare it in tests_changed; otherwise fix the code")
        return "\n".join(lines)

    def base_failures(self, ids, cap, limit, kind="affected-base"):
        """(Verdict of the base run, None) or (None, why): `ids` run on the commit the ticket branch
        left the target at (their merge base: the target's head when the round started, step 0), in
        a throwaway worktree base-t<N>, the run kept under runs/<id>/<kind>. Making it
        (devloop.worktree_setup) and the run share budget(cap, limit), `cap` being what is left of
        the advisory run's limit (the unit gate's base run, #64, has no cap of its own). The run is
        read as an advisory run (ADVISORY_RUNS): the Verdict's `red` rows ran and failed on the
        base, its `unfinished` ids got no answer there; `.base` is the merge base. Every way of
        getting no answer at all - no merge base, no time, a base worktree that cannot be made, a
        run that timed out, could not measure or found the environment unusable - is (None, why):
        then nothing counts as red on the base (#59)."""
        res = self.repo.run("merge-base", self.target, Git(self.wt).sha("HEAD") or "HEAD", check=False)
        base = res.out.strip() if res.ok else ""
        if not base:
            return None, "no merge base with %s to run them on" % self.target
        seconds, limit = self.budget(cap, limit)
        if seconds is None or seconds < 1:
            return None, "no time left to run them on the base (%s)" % limit
        began = time.time()
        tree = os.path.join(self.cfg.worktree_root, "base-t%s" % self.id)
        self.check_time()
        try:
            worktrees.detached_tree(self.cfg, self.repo, tree, base, setup_timeout=seconds)
        except worktrees.SetupFailed as exc:
            return None, "the base worktree could not be made: %s" % exc
        try:
            v = self.gate_run(kind, ids, seconds - (time.time() - began), limit, tree=tree)
        finally:
            self.repo.remove_worktree(tree)
        if v.kind in (testrun.GREEN, testrun.RED) or (v.kind == testrun.NOT_FINISHED and v.unfinished):
            v.base = base
            return v, None
        seconds, limit = v.budget
        return None, "the run on the base %s (limit %s s, %s): %s" % (
            base[:12], seconds, limit, v.out.detail or v.out.summary())

    def red_check(self, ids, update_ids=()):
        """The verifier's cases must fail on the code before the ticket - by their assertions,
        not by an error (D-020; checked by running them, D-084 Q10). The verifier's branch is
        exactly that: the old code plus the cases. `update_ids` (the old tests the verifier updated,
        #96) must fail there by an assertion too, their rows other than this ticket's cases.
        Returns what is wrong, or None."""
        mark = case_mark(self.id)
        tree = os.path.join(self.cfg.worktree_root, "red-t%s" % self.id)
        self.check_time()
        try:
            worktrees.detached_tree(self.cfg, self.repo, tree, self.repo.sha(self.cases_branch))
        except worktrees.SetupFailed as exc:
            raise Stuck("env", str(exc))
        try:
            slot = self.test_slot(ids)
            try:
                out = testrun.run(self.cfg, tree, "run", ids, timeout=self.left(), limit=ISSUER_LEFT,
                                  keep_dir=os.path.join(self.cfg.runs_dir(self.id), "red-check"))
                self.ran(out)
            finally:
                slot.release()
        finally:
            self.repo.remove_worktree(tree)
        if out.status == testrun.ENV:
            raise Stuck("env", out.summary())
        if out.status == testrun.UNMEASURED:
            t = self.ticket()
            most = self.cfg.max_unmeasured_red_checks
            if unmeasured_streak(t, int(t.get("round") or 0)) + 1 >= most:
                log = os.path.join(out.log_dir, "run.log")
                raise Stuck("env", "\n".join([
                    "the red check ended unmeasured in each of the last %d round(s) "
                    "(devloop.max_unmeasured_red_checks): the test interface could not run the "
                    "verifier's cases on the code before the change (%s)" % (most, out.detail),
                    "red-check log: %s" % log,
                    "last %d lines of the red-check log:" % RED_CHECK_TAIL_LINES,
                    logtail.tail(log, RED_CHECK_TAIL_LINES) or "(the log is missing or empty)"]))
            self._free = "unmeasured"
            return "the cases could not be run on the code before the change (%s)" % out.detail
        mine = [r for r in out.rows if testrun.is_case_id(r.get("id"), self.id)]
        if not mine:
            broken = [r for r in out.rows if r.get("status") == "error"]
            if broken:
                self._red = {"kind": "no_load", "ids": [r.get("id") for r in broken]}
                return ("the case modules did not load on the code before the change, so no %s case "
                        "ran: %s" % (mark, "; ".join("%s: %s" % (r.get("id"), _last_line(
                            r.get("message") or r.get("exception"))) for r in broken[:5])))
            self._red = {"kind": "unnamed", "ids": list(ids)}
            return ("no acceptance case named %s ran (ids %s); name every acceptance case with %s "
                    "(the mark must appear in each case's id as the test interface reports it in result.json)"
                    % (mark, " ".join(ids), mark))
        passing_rows = [r for r in mine if r.get("status") == "pass"]
        passing = [r["id"] for r in passing_rows]
        errors = [r["id"] for r in mine if r.get("status") == "error"]
        if passing:
            self._red = {"kind": "passes", "ids": passing}
            first = ("these cases already pass before the change, so they do not test the ticket: %s"
                     % ", ".join(passing[:10]))
            return "\n".join([first] + passing_detail(
                self.repo, self.repo.sha(self.cases_branch), self.cases_branch, mark,
                passing_rows[:PASSING_CASES_SHOWN], os.path.join(out.log_dir, "run.log")))
        if errors:
            self._red = {"kind": "errors", "ids": errors}
            return ("these cases fail with an error instead of their assertion (import error or "
                    "missing name - assert the symbol exists first): %s" % ", ".join(errors[:10]))
        other = ["%s (%s)" % (r.get("id"), r.get("status")) for r in mine if r.get("status") != "fail"]
        if other:
            self._red = {"kind": "not_failed",
                         "ids": [r.get("id") for r in mine if r.get("status") != "fail"]}
            return ("these cases did not fail on the code before the change (each must fail by its "
                    "assertion, not skip or be an expected failure): %s" % ", ".join(other[:10]))
        passing_updates = []
        broken_updates = []
        for ident in update_ids:
            rows = [r for r in out.rows if r.get("id") and testrun.ids_overlap(str(r["id"]), ident)
                    and not testrun.is_case_id(r.get("id"), self.id)]
            if not rows or any(r.get("status") == "error" for r in rows):
                broken_updates.append(ident)
            elif not any(r.get("status") == "fail" for r in rows):
                passing_updates.append(ident)
        if broken_updates:
            self._red = {"kind": "update_errors", "ids": broken_updates}
            return ("updated tests did not fail by an assertion on the code before the change: %s"
                    % ", ".join(broken_updates[:10]))
        if passing_updates:
            self._red = {"kind": "update_passes", "ids": passing_updates}
            return ("updated tests already pass before the change, so their updates do not prove the ticket: %s"
                    % ", ".join(passing_updates[:10]))
        return None

    def hard_block(self, g, t=None):
        main = self.cfg.main_branch
        own = g.sha(main) is not None
        files = g.changed_files(self.target)
        if own:
            from_main = set(g.changed_files(main))
            files = [f for f in files if f in from_main]
        paths = [f for f in files if any(f == p or f.startswith(p.rstrip("/") + "/")
                                         for p in self.cfg.hard_paths)]
        rxs = []
        for pat in self.cfg.hard_patterns:
            try:
                rxs.append((pat, re.compile(pat)))
            except re.error:
                continue
        if not paths and not rxs:
            return
        triples = g.diff_lines(self.target)
        if own:
            from_main = set(g.diff_lines(main))
            triples = [x for x in triples if x in from_main]
        lines = []
        for sign, path, text in triples:
            matched = [pat for pat, rx in rxs if rx.search(text)] if sign == "+" else []
            if matched:
                lines.append({"file": path, "text": text, "patterns": matched})
        if not paths and not lines:
            return
        detail = {"paths": paths, "lines": lines, "fingerprint": change_fingerprint(files, triples)}
        ok = (t or {}).get("approval")
        ok = ok if isinstance(ok, dict) else None
        if ok and all(ok.get(k) == detail[k] for k in ("paths", "lines", "fingerprint")):
            self.save(lambda x: event(x, "hard_block approval applied", by=ok.get("by"), approved_at=ok.get("at"),
                                      fingerprint=detail["fingerprint"]), "hard_block approval applied")
            return
        hit_pats = [pat for pat, _ in rxs if any(pat in x["patterns"] for x in lines)]
        out = ["the change touches hard_block: %s" % ", ".join(paths + ["pattern %r" % p for p in hit_pats])]
        if ok:
            out.append("  the approval by %s at %s no longer matches this change (approved fingerprint %s)"
                       % (ok.get("by"), ok.get("at"), str(ok.get("fingerprint"))[:12]))
        out += ["  path %s" % p for p in paths]
        out += ["  line %s: %s  (pattern %s)" % (x["file"], x["text"], ", ".join(x["patterns"])) for x in lines]
        out.append("  fingerprint %s" % detail["fingerprint"])
        raise Stuck("hard_block", "\n".join(out), detail=detail)

    # ------------------------------------------------------------ agents

    def start(self, role, template, t, r, cwd):
        self.check_time()
        run_dir = self.cfg.runs_dir(self.id, "r%d-%s" % (r, role))
        simple = role in SIMPLE_CHAINS and complexity(t) == "simple"
        chain = SIMPLE_CHAINS[role] if simple else role
        values = {
            "ticket_id": self.id, "ticket_json": json.dumps(_brief(t), indent=2, ensure_ascii=False),
            "round": r, "max_rounds": self.cfg.max_rounds, "branch": self.branch,
            "cases_branch": self.cases_branch, "target": self.target, "worktree": cwd,
            "cases_run": " ".join((t.get("cases") or {}).get("run") or []) or "(not written yet)",
            "feedback": "\n".join(t.get("feedback") or []) or "(first round)",
            "result_path": os.path.join(run_dir, "result.json"),
            "test_cmd": "python3 %s <ids>" % os.path.join(LOOP, "run_tests.py"),
            "case_mark": case_mark(self.id),
            "base_cmd": ("python3 %s %s" % (os.path.join(LOOP, "run_tests.py"), " ".join(self.cfg.base_test_ids))
                         if self.cfg.base_test_ids else "(this project has no base set)"),
            "tests_rule": (
                "Write unit tests for the code you write (its helpers and internal pieces). The "
                "acceptance cases - one per acceptance item - belong to the verifier: do not write those, "
                "change one only when you are sure it is itself wrong (see below), and never name a "
                "test of yours with %s, the verifier's mark."
                % case_mark(self.id)
                if self.verifies(t) else
                "This ticket has no verifier: write unit tests for your code and the acceptance cases "
                "yourself, in the project's existing test modules."
                + (" The user checks the result by eye before it lands (verify: manual): test what a "
                   "test can check, and leave the look and feel to the user." if t.get("verify") == "manual" else "")),
            "memory": agents.MEMORY_MARK,
            "project_memory": memory.project_path(self.cfg),
            "updates_tests": _updates_tests_text(t),
        }
        left = self.left()
        timeout = min(self.cfg.agent_timeout_seconds, left)
        first = 0
        if role == "worker":
            first, self.next_worker = self.next_worker, 0
        # the sandbox on but unusable (#44): an env page, never an unsandboxed agent
        rules = self.rules()
        sandbox_check(self.cfg, rules)
        p = agents.start(self.cfg, role, agents.render(template, values), cwd, run_dir, timeout, rules=rules,
                         extra_env={"DEVLOOP_TICKET": self.id, "KEEPDAG_CODE_ROOT": cwd},
                         effort=t.get("effort") if role == "worker" else None, round_no=r,
                         chain_role=chain, on_quota=self.on_quota, first=first,
                         before_spawn=lambda: (self.check_handoff(), self.remake_tree(
                             cwd, self.cases_branch if cwd == self.cwt else self.branch)),
                         wait_check=self.check_handoff,
                         handoff_after=(self.cfg.handoff_wait_minutes * 60
                                        if self.cfg.handoff_wait_minutes is not None else None),
                         limit_name=self.issuer_left_name() if left < self.cfg.agent_timeout_seconds else None,
                         outer=lambda: (self.left(), self.issuer_left_name()))
        self.pending.append(p)
        self.started_agents.append(p)
        if isinstance(getattr(p, "too_large", None), dict):     # D-147: known before any command started
            self.prompt_stuck(role, p.too_large)
        return p

    def prompt_stuck(self, role, record):
        """D-147: `role`'s prompt is abnormally large (Hand.too_large `record`): raise Stuck
        "prompt" (main stops the round's other agents; stuck() writes the page). A reviewer's keeps
        the worker's work for the retry."""
        raise Stuck("prompt", promptsize.headline(record, role, "#%s" % self.id), too_large={
            "role": role, "record": record, "keep_worker": role == "reviewer"})

    def remake_tree(self, path, branch):
        """Right before an agent command starts: a worktree that vanished is made again from its
        branch (uncommitted work in it is lost); when it cannot be, the ticket is stuck (env)."""
        if worktrees._exists(path):
            return
        if self.repo.sha("refs/heads/" + branch) is None:
            raise Stuck("env", "worktree missing: %s (branch %s does not exist)" % (path, branch))
        try:
            if path == self.cwt:
                worktrees.cases_clone(self.cfg, self.repo, path, branch)
            else:
                worktrees.branch_tree(self.cfg, self.repo, path, branch)
        except osx.OSFailure as exc:
            raise Stuck("env", "worktree missing: %s (making it again from %s failed: %s)"
                        % (path, branch, exc))
        self.save(lambda t: event(t, "worktree made again", path=path, branch=branch),
                  "worktree made again")

    def on_quota(self, phase, row=None, until=None, text=None):
        """An agent's last command hit the usage limit (phase "wait") or its wait is over
        ("over"). The run's row goes straight into the ticket's cost - not into round_costs, so
        a merge or an interrupt does not count it again."""
        if phase == "wait":
            mark = {"reason": "quota", "since": osx.now(),
                    "until": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(until)),
                    "text": (text or "")[:200]}

            def mutate(t):
                if row is not None:       # None: every command was cooling, nothing ran
                    t.setdefault("cost", []).append(row)
                t["waiting"] = mark
                event(t, "waiting for quota", until=mark["until"], **({"role": row.get("role")} if row else {}))
            self.save(mutate, "waiting for quota")
        else:
            self.save(lambda t: (t.pop("waiting", None), event(t, "quota wait over")),
                      "quota wait over")

    _finishing = False     # this round's agents handed in and its gates began (_round)

    @property
    def deadline(self):
        """own_deadline; in a finishing round (#115: the agents handed in, only the gates, the
        reviewer and the merge are left) at least FINISH_ROOM away, so each of those runs has its own
        limit (tests.timeout_seconds, devloop.agent_timeout_seconds) and nothing stops work that is
        done. A round that ends red stops at the next round's first check_time."""
        own = self.own_deadline
        return max(own, time.time() + FINISH_ROOM) if self._finishing else own

    @property
    def own_deadline(self):
        """The deadline set (started + issuer_timeout_seconds) plus every second this issuer's
        agents and test runs spent waiting for a machine slot, its agents waiting for a quota reset
        or a parked command, and its test runs in rounds that ended free 'unfinished' under a test
        limit (free_tested, #78: a limit too small for the selection is no reason to starve the
        next worker; those rounds are bounded by the round cap and devloop.max_unfinished_rounds)."""
        return self._deadline + self.test_waited + self.free_tested + sum(p.waited for p in self.started_agents)

    @deadline.setter
    def deadline(self, value):
        self._deadline = value

    def left(self):
        return max(1.0, self.deadline - time.time())

    def test_slot(self, ids=None, accepted=False):
        """A test run of `ids` (core/slots.take_test_run: a machine slot, and with devloop.regression_exclusive
        no regression holding the machine), waiting at most devloop.slot_wait_seconds (null = as long
        as it takes); the wait is added to the issuer's deadline. Stuck env naming the holders when
        nothing came free in time (#35). `accepted`: only the merge is left, so it goes before other
        waiting runs. A long wait is in the ticket's history from when it is known to be one (#112)."""
        began, told = time.time(), []

        def tell(why):
            told.append(why)
            self.save(lambda t: event(t, "waiting to run tests", why=why), "waiting to run tests")
        slot = slots.take_test_run(self.cfg, slots.wait_deadline(self.cfg, began),
                                   "issuer test run ticket %s" % self.id, ids=ids, accepted=accepted,
                                   on_wait=tell)
        took = time.time() - began
        self.test_waited += took
        if slot is None:
            raise Stuck("env", "the issuer's test run did not start: " + (
                slots.wait_busy(self.cfg, took)))
        if told:
            try:
                self.save(lambda t: event(t, "test run started", waited=round(took)), "test run started")
            except BaseException:
                slot.release()
                raise
        return slot

    def check_time(self):
        if time.time() >= self.deadline:
            use = self.time_use()
            free = ["%d s waiting for a slot (devloop.machine_slots)" % use["slot"],
                    "%d s waiting for a quota reset or a parked command" % use["quota"]]
            if self.free_runs:
                free.append("%d s in %d test run(s) of free unfinished rounds" % (self.free_tested, self.free_runs))
            raise Stuck("timeout", "issuer ran longer than %d s (devloop.issuer_timeout_seconds): %d s passed "
                        "since it started, of which %s and %s, which do not count; the time that counts "
                        "went to %s" % (self.cfg.issuer_timeout_seconds, use["passed"], ", ".join(free[:-1]),
                                        free[-1], self.used_text(use)))

    def time_use(self):
        """Where this issuer's time went (#78), in seconds: "passed" since it started; not counted
        against devloop.issuer_timeout_seconds: "slot" (its agents' and test runs' slot waits),
        "quota" (its agents' quota and parked waits) and self.free_tested; counted: "agents" (each
        agent run from its start to its end, less its waits; "roles": {role: [runs, seconds]}),
        "tests" (its own test runs) and "other" (the rest: the opener's revisions, git, worktrees,
        select)."""
        now = time.time()
        num = (int, float)
        agents, roles = 0.0, {}
        for p in self.started_agents:
            began, ended, waited = getattr(p, "began", None), getattr(p, "ended", None), getattr(p, "waited", 0)
            if not isinstance(began, num) or isinstance(began, bool):
                continue
            took = max(0.0, (ended if isinstance(ended, num) else now) - began
                       - (waited if isinstance(waited, num) else 0))
            role = getattr(p, "role", None)
            row = roles.setdefault(role if isinstance(role, str) else "agent", [0, 0.0])
            row[0] += 1
            row[1] += took
            agents += took
        slot = self.test_waited + sum(p.slot_waited for p in self.started_agents)
        quota = sum(p.waited - p.slot_waited for p in self.started_agents)
        tests = max(0.0, self.tested - self.free_tested)
        passed = now - self.started
        other = max(0.0, passed - slot - quota - self.free_tested - agents - tests)
        return {"passed": passed, "slot": slot, "quota": quota, "agents": agents, "roles": roles,
                "tests": tests, "other": other}

    def used_text(self, use=None):
        """The counted part of time_use as text: agent runs per role, the issuer's own test runs,
        other work."""
        use = use or self.time_use()
        roles = "; ".join("%s: %d run(s), %d s" % (role, n, s) for role, (n, s) in sorted(use["roles"].items()))
        return ("agent runs %d s%s, the issuer's own test runs %d s (%d run(s)) and other work %d s "
                "(the opener's revisions, git, worktrees)"
                % (use["agents"], " (%s)" % roles if roles else "", use["tests"],
                   self.test_runs - self.free_runs, use["other"]))

    def issuer_left_name(self):
        """The limit name of a run the issuer's time left cut (#78): ISSUER_LEFT, its value and
        where the counted part of it went, so that the run reads as stopped by the issuer's limit
        and not as slow."""
        use = self.time_use()
        counted = use["passed"] - use["slot"] - use["quota"] - self.free_tested
        text = "%s (%d s): %d s of it went to %s" % (ISSUER_LEFT, self.cfg.issuer_timeout_seconds, counted,
                                                     self.used_text(use))
        if self.free_runs:
            text += "; %d s in %d test run(s) of free unfinished rounds did not count" % (
                self.free_tested, self.free_runs)
        return text + "; this run got only what was left"

    def stop_agents(self):
        for p in self.pending:
            p.stop()
        self.pending = []

    def cleanup(self):
        for path in (self.wt, self.cwt):
            try:
                worktrees.remove_tree(self.repo, path)
            except osx.OSFailure:
                pass

    # ------------------------------------------------------------ endings

    def stuck(self, reason, text, page=True, detail=None, page_text=None, costs=None, too_large=None):
        """The stuck write and its page, one pool commit (audit F3) - unless the round already
        moved the target to t/<N> (the merged write failed after integrate(), D-126 re-review
        item 2): then the merged write instead, no page, since the code is in the target.
        `too_large` (reason "prompt", D-147: Stuck.too_large): the round is not counted, the stuck
        record keeps it, a reviewer's leaves 'kept_work', and the page is promptsize's, for the
        main session (audience "main")."""
        found = []
        if too_large is not None:
            page_text = page_text or promptsize.page_text(
                too_large["record"], too_large["role"], "#%s" % self.id,
                "No agent of its round started with that prompt; the round was not counted and the ticket "
                "is stuck (prompt), not retried." + (" The worker's work is kept: a retry of the unchanged "
                                                      "ticket runs the reviewer without the worker again."
                                                      if too_large.get("keep_worker") else ""))
        kept = None
        if too_large is not None and too_large.get("keep_worker"):
            sha = self.repo.sha("refs/heads/" + self.branch)
            kept = {"sha": sha, "at": osx.now()} if sha else None

        def mutate(t):
            if t.get("state") == "running" and merged.in_target(self.repo, t):
                self._merged(t, costs or [], found="t/%s already in %s when it went stuck (%s: %s)"
                             % (self.id, self.target, reason, str(text)[:300]))
                found.append(True)
                return
            t["state"], t["run"] = "stuck", None
            if costs:
                t.setdefault("cost", []).extend(costs)
            t.pop("waiting", None)
            t.pop("handoff", None)
            t["stuck"] = {"reason": reason, "text": text, "at": osx.now()}
            if detail is not None:
                t["stuck"]["hard_block"] = detail
            if too_large is not None:      # D-147: the round is not counted
                t["stuck"]["too_large"] = dict(too_large["record"], role=too_large["role"])
                t["round"] = max(0, int(t.get("round") or 0) - 1)
                if kept is not None:
                    t["kept_work"] = dict(kept, brief=brief_hash(t))
            end_approval(t)
            event(t, "stuck", reason=reason)

        def change(tx):            # the stuck write and its page are one commit (audit F3)
            t = tx.ticket(self.id)
            self.owned(t)
            mutate(t)
            tx.put_ticket(t)
            if found or not page:   # merged after all; or the worker's revise escalated: that page is the page
                return
            plain = page_text or "#%s is stuck (%s): %s" % (self.id, reason, text)
            try:
                text_, extra = group_wait_line(tx.data, self.id, t, plain), self.stuck_ask(reason, t)
            except Exception as exc:   # the decoration never costs the stuck write (D-126 re-review item 3)
                print("ticket_issuer: #%s: the stuck page's options could not be made (%s); "
                      "a plain page instead" % (self.id, exc), file=sys.stderr)
                text_, extra = plain, {}
            if detail is not None:
                extra["hard_block"] = detail
            if too_large is not None:
                extra["audience"] = "main"    # D-147: the main session thinks about what to do
            page_in(tx, "env" if reason == "env" else "decision", self.id, text_, **extra)
        self.pool.update(change, "#%s: stuck (%s)" % (self.id, reason))
        if found:
            self.cleanup()

    def stuck_ask(self, reason, t=None):
        i = self.id
        cancel = pages.option("cancel", "#%s is cancelled; tickets that depend on it keep waiting" % i)
        record = ((t or {}).get("stuck") or {}).get("too_large")
        if reason == "prompt" and isinstance(record, dict):
            return promptsize.ask(i, record, record.get("role") or "an agent", "ticket", "#%s" % i)
        if reason == "hard_block":
            revise = pages.option("revise", "the opener changes #%s per your words so its change avoids hard_block; it goes back to ready at round 0" % i)
            approve = pages.option("approve", "#%s goes back to ready and merges only while its change is exactly the one listed; any other change stops again for your approval" % i)
            retry = pages.option("retry", "#%s runs again as written and stops at the same place unless hard_block changed" % i)
            why = ((t or {}).get("hard_block_approval") or "")
            why = why.strip() if isinstance(why, str) else ""
            if why:
                return pages.ask(
                    "#%s's change touches hard_block: approve this exact change, change the ticket, or cancel it?" % i,
                    [approve, revise, cancel, retry],
                    "the opener opened #%s knowing it needs your approval at merge: %s" % (i, why))
            return pages.ask(
                "#%s's change touches hard_block: approve this exact change, change the ticket, or cancel it?" % i,
                [revise, approve, cancel, retry],
                "approve only when every listed path and line is what the ticket must do; otherwise revise it so its change avoids hard_block")
        if reason == "timeout" and str(((t or {}).get("stuck") or {}).get("text") or "").startswith(TEST_LIMIT_HEAD):
            return pages.ask(
                "#%s's tests stop at their time limit every round: raise the limit and retry, change the ticket, or cancel it?" % i,
                [pages.option("retry", "#%s goes back to ready at round 0 as written; raise the test limit named above "
                                       "in board/config.json first, or it stops the same way" % i),
                 pages.option("revise", "the opener changes #%s per your words (for example so that its tests select "
                                        "less); it goes back to ready at round 0" % i),
                 cancel],
                "the selection needs more time than its limit gives: raise the limit to the suggested value, then retry")
        why = {"rounds": "a retry keeps the ticket as written; change it only when the last feedback shows the ticket itself is wrong",
               "timeout": "running out of time says nothing about the ticket's text",
               "target": "a retry puts #%s into a new integration branch" % i,
               "env": "an environment failure says nothing about the ticket; fix the environment first"}.get(
                   reason, "an unexpected failure says nothing about the ticket's text")
        return pages.ask(
            "#%s is stuck (%s): try again, change the ticket, or cancel it?" % (i, reason),
            [pages.option("retry", "#%s goes back to ready at round 0 as written" % i),
             pages.option("revise", "the opener changes #%s per your words; it goes back to ready at round 0" % i),
             cancel],
            why)

    def release(self, why, costs=None):
        """Interrupted: back to ready with the round not counted, unless the round already moved
        the target to t/<N> (stopped between integrate() and the merged write): then the merged
        write itself (audit F2), since the code is in the target."""
        done = []

        def mutate(t):
            t.pop("waiting", None)
            if t.get("state") == "running" and merged.in_target(self.repo, t):
                self._merged(t, costs or [], found="t/%s already in %s when interrupted (%s)"
                             % (self.id, self.target, why))
                done.append(True)
                return
            if costs:
                t.setdefault("cost", []).extend(costs)
            t.pop("handoff", None)
            if t.get("state") == "running":
                t["state"], t["run"] = "ready", None
                t["round"] = max(0, int(t.get("round") or 0) - 1)
                event(t, "interrupted", why=why)
        self.save(mutate, "interrupted")
        if done:
            self.cleanup()

    def hand_off(self, request, rows, parked=None):
        """After interrupted_costs() stopped the round's agents (their rows in `rows`): WIP commits
        in t<N> and t<N>-cases, then one write: ready, round not counted, the handoff note in
        feedback and one 'handed off' event. `parked` (an automatic handoff on agents.LongWait): the
        event gets auto true and the same write sets the ticket's 'parked' mark to it."""
        r = int(self.ticket().get("round") or 0)
        runs = []
        for p in self.started_agents:
            if p.round_no != r:
                continue
            log = p.log
            if p.hand is not None:
                state, log = "finished", p.hand.log or p.log
            elif p.sleeping:
                state = "waiting (for quota until %s)" % (
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(p.until)) if p.until else "?")
            else:
                state = "running"
            argv = (p.hand.argv if p.hand is not None else None) or p.argv or p.cooling_argv
            runs.append((p.role, argv, agents.model_of(argv) if argv else None, state, log))
        wip, trees = {}, []
        for branch, path in ((self.branch, self.wt), (self.cases_branch, self.cwt)):
            if not worktrees._exists(path):
                continue
            sha = wip_commit(path, "devloop: handoff of #%s in round %d (work in progress)" % (self.id, r))
            if path == self.cwt:
                worktrees.fetch_back(self.repo, path, branch)
            trees.append((branch, sha))
            if sha:
                wip[branch] = sha
        reason, by = request.get("reason") or "", request.get("by")
        note = handoff_note(reason, r, runs, trees)

        def mutate(t):
            t["state"], t["run"] = "ready", None
            t["round"] = max(0, int(t.get("round") or 0) - 1)
            t.pop("waiting", None)
            t.pop("handoff", None)
            t.setdefault("cost", []).extend(rows)
            if parked is not None:
                t["parked"] = parked
            event(t, "handed off", round=r, reason=reason, wip=wip, **({"by": by} if by else {}),
                  **({"auto": True} if parked is not None else {}))
            t.setdefault("feedback", []).append("round %d: handed off: %s" % (r, note))
            del t["feedback"][:-5]
        self.save(mutate, "handed off")

    def fresh_restart(self, request, rows):
        """After interrupted_costs() stopped the round's agents (their rows in `rows`): WIP commits
        in t<N> and t<N>-cases, each existing branch kept under refs/devloop/dropped/, their
        worktrees and the throwaway folders red-t<N> and rebase-t<N>-cases gone, both branches
        deleted, then one write: ready at round 0 with no cases, one feedback entry and one
        'restarted fresh' event. True when done; a step that cannot be done -> stuck (env) with
        one env page naming what is left and the refs made (they stay), False."""
        r = int(self.ticket().get("round") or 0)
        reason, by = request.get("reason") or "", request.get("by")
        branches = (self.branch, self.cases_branch)
        root = self.cfg.worktree_root
        paths = (self.wt, self.cwt, os.path.join(root, "red-t%s" % self.id),
                 os.path.join(root, "rebase-t%s-cases" % self.id), os.path.join(root, "base-t%s" % self.id))
        kept, left = {}, []
        try:
            for path in (self.wt, self.cwt):
                if worktrees._exists(path):
                    wip_commit(path, "devloop: fresh restart of #%s in round %d (work in progress)"
                               % (self.id, r))
                    if path == self.cwt:
                        worktrees.fetch_back(self.repo, path, self.cases_branch)
            for branch in branches:
                sha = self.repo.sha("refs/heads/" + branch)
                if sha:
                    kept[branch] = self.keep_head(branch, sha, r, space="dropped")
            for path in paths:
                worktrees.remove_tree(self.repo, path)
                self.repo.clear_leftover(path, root)
                if os.path.lexists(path):
                    left.append(path)
            for branch in branches:
                self.repo.run("branch", "-D", branch, check=False)
                if self.repo.sha("refs/heads/" + branch):
                    left.append("branch " + branch)
        except (osx.OSFailure, Stuck) as exc:
            left.append("the rest (%s)" % exc)
        refs = ", ".join(kept.values()) or "none"
        if left:
            text = "fresh restart stopped: %s still there; refs made: %s" % (", ".join(left), refs)
            self.stuck("env", text, page_text="#%s: %s" % (self.id, text), costs=rows)
            return False

        def mutate(t):
            old = list(t.get("feedback") or [])
            t["state"], t["run"], t["round"], t["cases"] = "ready", None, 0, None
            for key in ("branch_base", "handoff", "waiting"):
                t.pop(key, None)
            end_approval(t)   # the approved change's branch is dropped
            t.setdefault("cost", []).extend(rows)
            t["feedback"] = ["restarted fresh from %s: %s dropped in round %d and kept at %s; "
                             "reason: %s" % (self.target, " and ".join(kept), r, refs,
                                             reason or "(none given)")]
            event(t, "restarted fresh", round=r, reason=reason, **({"by": by} if by else {}),
                  kept=kept, feedback=old)
        self.save(mutate, "restarted fresh")
        return True

    def long_wait_off(self, exc, rows):
        """agents.LongWait: hand the ticket off by itself with the LongWait row, the 'parked' mark
        and, when a parked command needs a login and this project's pool holds no unread
        "login-<key>" page for it (agents._park_login writes that page only in the project whose
        run parked the account, and it closes by itself, F-13), one env page per parked chain
        ("parked-<role>", once: every later handoff while it is unread writes nothing, #99), which a
        hand-in of that chain closes (envpages.parked_ref)."""
        reason = "every %s command is parked: %s" % (
            exc.role, "; ".join(cooldown.part(p["command"], p["state"], p["until"]) for p in exc.parked))
        until = time.strftime(cooldown.FMT, time.gmtime(exc.until)) if exc.until is not None else None
        self.hand_off({"reason": reason}, rows + ([exc.row] if exc.row is not None else []),
                      parked={"role": exc.role, "since": osx.now(), "until": until, "text": reason,
                              "commands": [p["command"] for p in exc.parked]})
        logins = ["login-" + p["command"] for p in exc.parked if p["state"] == "needs_login"]
        if logins and envpages.unread(self.pool.path, logins) != set(logins):
            self.pool.report("env", envpages.parked_ref(exc.role),
                             "#%s was handed off: %s\nit starts again by itself when one of them is free"
                             % (self.id, reason), once=True)

    def interrupted_costs(self):
        """Stop the running agents and return every cost row of the interrupted round: the rows
        already collected plus one per run (stopped -> outcome "interrupted"). A run whose
        finish() returned just before the signal, before its row reached round_costs, still
        counts once."""
        rows = list(self.round_costs)
        for p in self.pending:
            row = p.stop()
            if row is None and p.hand is not None:
                row = p.hand.cost
                if any(c is row for c in rows):
                    continue
            if row is not None:
                rows.append(row)
        self.pending = []
        self.round_costs = []
        return rows


def rounds_text(t):
    """The 'rounds' stuck text: rounds used, split into real reds and free rounds, last feedback."""
    r = int(t.get("round") or 0)
    free = free_rounds(t, FREE_KINDS)
    m, v, a, u, c, f = (free["merge"], free["revision"], free["agent_env"], free["unmeasured"],
                        free["red_check"], free["unfinished"])
    return ("%d rounds used and still not passing (%d real red, %d free: %d merge conflict, "
            "%d revision%s%s%s%s); last feedback:\n%s" % (
                r, r - m - v - a - u - c - f, m + v + a + u + c + f, m, v,
                ", %d agent environment" % a if a else "",
                ", %d unmeasured red check" % u if u else "",
                ", %d red check rejection" % c if c else "",
                ", %d unfinished test run" % f if f else "",
                "\n".join((t.get("feedback") or [])[-1:])))


def _updates_tests_text(t):
    """Comma-separated off-limits updates_tests paths (entry_covers form), or 'none'."""
    paths = list(dict.fromkeys(p for p in (grant_ref(e)[0] for e in (t.get("updates_tests") or [])) if p))
    return ", ".join(paths) if paths else "none"


def complexity(t):
    """simple | complex (D-075; the opener sets it). Older tickets: needs_review = complex."""
    value = t.get("complexity")
    if value in ("simple", "complex"):
        return value
    return "complex" if t.get("needs_review") else "simple"


def _last_line(text):
    lines = str(text or "error").strip().splitlines()
    return lines[-1] if lines else "error"


def passing_detail(git, rev, branch, mark, rows, log_path):
    """Lines that show, for each passing case row, what result.json and the run log said about
    it and the case's Python definition on the verifier's branch (ticket 202)."""
    try:
        with open(log_path, errors="replace") as fh:
            log = fh.read().splitlines()
    except OSError:
        log = []
    out = []
    for r in rows:
        ident = str(r.get("id"))
        block = []
        msg = r.get("message")
        if isinstance(msg, str) and msg.strip():
            block.append("  message (result.json): %s" % msg.strip().splitlines()[0].strip())
        f = r.get("file")
        if isinstance(f, str) and f:
            line = r.get("line")
            if isinstance(line, int) and not isinstance(line, bool):
                f = "%s:%d" % (f, line)
            block.append("  at (result.json): %s" % f)
        block += ["  log: %s" % x.rstrip() for x in [x for x in log if ident in x][:PASSING_LOG_LINES]]
        block += _case_source(git, rev, branch, mark, ident)
        out.append("- %s" % ident)
        out += block or ["  no message, log line or source was found for this case"]
    return out


def _case_source(git, rev, branch, mark, ident):
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", ident)
    marked = [i for i, tok in enumerate(tokens) if mark in tok]
    if not marked or not rev:
        return []
    name = tokens[marked[0]]
    method = tokens[marked[0] + 1] if marked[0] + 1 < len(tokens) else None
    res = git.run("grep", "-l", "-F", mark, rev, "--", "*.py", check=False)
    if not res.ok:
        return []
    paths = sorted(l[len(rev) + 1:] if l.startswith(rev + ":") else l for l in res.out.splitlines() if l)
    for path in paths:
        source = git.run("show", "%s:%s" % (rev, path)).out
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        found = None
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == name and method:
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name == method:
                        found = (sub, "%s.%s" % (name, method))
                        break
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                found = (node, name)
            if found:
                break
        if not found:
            continue
        node, label = found
        lines = source.splitlines()[node.lineno - 1:node.end_lineno]
        shown = ["    " + l.rstrip() for l in lines[:PASSING_SOURCE_LINES]]
        if len(lines) > PASSING_SOURCE_LINES:
            shown.append("    ... (%d more lines)" % (len(lines) - PASSING_SOURCE_LINES))
        return ["  source %s:%d-%d (%s on %s):" % (path, node.lineno, node.end_lineno, label, branch)] + shown
    return []


BRIEF_KEYS = ("id", "title", "objective", "acceptance", "outline", "test_plan", "needs_verifier",
              "verify", "complexity", "effort", "notes", "updates_tests")


def _brief(t):
    return {k: t[k] for k in BRIEF_KEYS if k in t}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--id", required=True)
    ap.add_argument("--target", required=True)
    args = ap.parse_args(argv)

    def on_signal(signum, frame):
        raise Interrupted("signal %d" % signum)
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    try:
        cfg = Config()
        lock = ticketlock.take(cfg, args.id)    # held until main returns; the kernel frees it on exit
        if lock is None:
            print("ticket_issuer: #%s already has a live issuer: lock %s is held; nothing done"
                  % (args.id, ticketlock.path(cfg, args.id)), file=sys.stderr)
            return 2
        issuer = Issuer(cfg, pool_for(cfg), args.id, args.target)
    except osx.OSFailure as exc:
        print("ticket_issuer: %s" % exc, file=sys.stderr)
        return 2
    try:
        return _go(issuer)
    finally:
        inflight.drop(cfg, "issuer-%s" % issuer.id)


def _go(issuer):
    try:
        return _outcome(issuer)
    except NotOwned as exc:
        _safe(issuer.stop_agents)
        print("ticket_issuer: %s; stopped without writing" % exc, file=sys.stderr)
        return 2


def _outcome(issuer):
    try:
        return issuer.go()
    except Stuck as exc:
        issuer.stop_agents()
        _safe(lambda: issuer.stuck(exc.reason, exc.text, exc.page, exc.detail, too_large=exc.too_large,
                                   costs=[c for c in issuer.round_costs or [] if c]))   # U5: every Stuck
        print("ticket_issuer: #%s stuck (%s): %s" % (issuer.id, exc.reason, exc.text), file=sys.stderr)
        return 1
    except Interrupted as exc:
        # A second signal must not break the stop and the pool write that records the costs.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        rows = []
        try:
            rows = issuer.interrupted_costs()
        except Exception as err:  # still stop the rest and release the ticket
            print("ticket_issuer: could not record every agent's cost: %s" % err, file=sys.stderr)
            _safe(issuer.stop_agents)
        _safe(lambda: issuer.release(str(exc), rows))
        return 4
    except HandoffRequested as exc:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        rows = []
        try:
            rows = issuer.interrupted_costs()
        except Exception as err:  # still stop the rest and hand the ticket off
            print("ticket_issuer: could not record every agent's cost: %s" % err, file=sys.stderr)
            _safe(issuer.stop_agents)
        if exc.request.get("fresh"):
            done = []
            _safe(lambda: done.append(issuer.fresh_restart(exc.request, rows)))
            return 4 if done == [True] else 1
        _safe(lambda: issuer.hand_off(exc.request, rows))
        return 4
    except agents.LongWait as exc:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        rows = []
        try:
            rows = issuer.interrupted_costs()
        except Exception as err:  # still stop the rest and hand the ticket off
            print("ticket_issuer: could not record every agent's cost: %s" % err, file=sys.stderr)
            _safe(issuer.stop_agents)
        _safe(lambda: issuer.long_wait_off(exc, rows))
        return 4
    except TreeInUse as exc:
        issuer.stop_agents()
        _safe(lambda: issuer.stuck("env", str(exc)))
        print("ticket_issuer: #%s stuck (env): %s" % (issuer.id, exc), file=sys.stderr)
        return 1
    except osx.OSFailure as exc:
        issuer.stop_agents()
        if "not running for" in str(exc):
            print("ticket_issuer: %s" % exc, file=sys.stderr)
            return 2
        _safe(lambda: issuer.stuck("error", str(exc)))
        print("ticket_issuer: #%s stuck (error): %s" % (issuer.id, exc), file=sys.stderr)
        return 1


def sandbox_check(cfg, rules=None):
    """Raise Stuck("env") when the sandbox (devloop.sandbox, or the phase's default under `rules`)
    is on but cannot be used (#44)."""
    try:
        sandbox.resolve(cfg, rules=rules)
    except sandbox.Unavailable as exc:
        raise Stuck("env", str(exc))


def _safe(fn):
    try:
        fn()
    except NotOwned:
        raise
    except Exception as exc:  # the pool itself may be what failed; say so and go on exiting
        print("ticket_issuer: could not record the outcome: %s" % exc, file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
