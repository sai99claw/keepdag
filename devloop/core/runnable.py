"""core.runnable : whether the project is in a state devloop can run (D-146), one check shared by
`actl doctor` and the controller.

The rules (violations block: the controller starts no ticket, no regression and no fix round while
one holds - running work finishes - and pages the main session once per distinct set; doctor shows
each as an error row):

  R1  the group chain is decided by edges: no cycle (core/chain.cycle) and no gap (core/chain.linear:
      two neighbours of core/chain.order that no edge links).
  R2  with devloop.aggressive_parallel false (sequential, D-145), the started groups are a prefix of
      the chain: no started group behind one that has not started. A group has started when it is
      not open (pr, fixing, verified, stuck) or a member of it is running or merged in it. This is
      what switching from aggressive parallel back to sequential leaves behind; it blocks too
      (D-146: 「2 擋 先整理好再開工」).
  R3  a group with a running or merged member has its integration branch (refs/heads/int/gN).

Warnings do not block (doctor rows only):

  - an open group that has not started and is not the chain's head already has its integration
    branch, and the branch lacks main: dispatch makes the branch from main only when it is absent
    (controller/dispatch.make_branch), so its tickets would start from the old main;
  - an unread decision or env page whose ticket or group is landed or cancelled (core/pages.
    subject_finished: a landed group whose release failed still waits for its release decision);
  - a ready ticket with a group field that names no open group (D-097 3: it waits for the main
    session);
  - a running ticket or a group job whose recorded process is gone (the controller's next tick
    takes it back: core/osx.stamp_dead, as ticket_controller.finish_jobs does).

A stuck group and a group waiting on `merge_wait` are legal waits, not violations.

Pure functions of a core.pool Snapshot, plus light git reads through `git` (core.gitx.Git: sha,
is_ancestor); `git` None skips the rules and warnings that need it.

  Finding(code, key, text, fix)   one finding; `key` is stable across ticks (the page's fingerprint)
  started(snap, gid)              the group has started (R2's sense)
  suggest(snap, sequential)       a chain order for `actl dag chain --set`: ticket dependencies
                                  respected, the started groups first when sequential, else the
                                  current order
  violations(snap, git, main_branch, aggressive)   [Finding] of R1-R3
  warnings(snap, git, main_branch)                 [Finding] of the warnings
"""

import collections
import types

from . import chain, osx, pages
from . import dag as dagmod

Finding = collections.namedtuple("Finding", "code key text fix")

STOP = "stop the controller first (only its process), then "
TICKET_GRACE = 4 * 3600     # ticket_controller.finish_jobs: an issuer on another host
JOB_GRACE = 6 * 3600        # ticket_controller.finish_jobs: a group job on another host


def _members_in(snap, gid, states):
    return [i for i in (snap.groups.get(gid) or {}).get("members") or []
            if (snap.tickets.get(i) or {}).get("group") == gid
            and (snap.tickets.get(i) or {}).get("state") in states]


def started(snap, gid):
    g = snap.groups.get(gid) or {}
    return g.get("state") != "open" or bool(_members_in(snap, gid, ("running", "merged")))


def suggest(snap, sequential):
    order = chain.order(snap)
    at = {gid: k for k, gid in enumerate(order)}
    # ticket dependencies only: the group_after edges are what `chain --set` rewrites
    rel = chain.waits(types.SimpleNamespace(dag=snap.dag, tickets=snap.tickets, groups=snap.groups, raw={}))
    key = (lambda g: (not started(snap, g), at[g])) if sequential else (lambda g: at[g])
    left, out = set(order), []
    while left:
        free = [g for g in left if not (rel.get(g, set()) & left)]
        if not free:
            return order                     # a dependency cycle: no order respects it
        pick = min(free, key=key)
        out.append(pick)
        left.discard(pick)
    return out


def _set_line(order):
    return "actl dag chain --set %s --reason \"...\"" % ",".join(order)


def violations(snap, git=None, main_branch="main", aggressive=False):
    out = []
    order = chain.order(snap)
    proposal = suggest(snap, not aggressive)
    loop = chain.cycle(snap)
    if loop:
        out.append(Finding("R1", "cycle:" + ">".join(loop),
                           "the group chain is a cycle: %s" % " -> ".join(loop),
                           STOP + "actl dag after <a> --drop <b> --reason \"...\" on one edge of it, or "
                           + _set_line(proposal)))
    for a, b in chain.linear(snap):
        out.append(Finding("R1", "gap:%s>%s" % (a, b),
                           "chain gap: no edge decides that %s comes after %s (D-144: the chain's order comes "
                           "from edges only)" % (b, a),
                           STOP + _set_line(proposal) + " (the groups in the order they should take)"))
    if not aggressive:
        first_unstarted = None
        for gid in order:
            if not started(snap, gid):
                if first_unstarted is None:
                    first_unstarted = gid
                continue
            if first_unstarted is None:
                continue
            g = snap.groups[gid]
            what = ", ".join("#%s %s" % (i, snap.tickets[i].get("state"))
                             for i in _members_in(snap, gid, ("running", "merged")))
            flags = [started(snap, x) for x in proposal]
            fix = STOP + _set_line(proposal) + " (started groups first)"
            if flags != sorted(flags, reverse=True):
                fix = ("ticket dependencies keep %s behind %s: move or cancel tickets (actl dag move N --to "
                       "gK|new --reason \"...\", actl tickets cancel N --why \"...\"), then " % (gid, first_unstarted)
                       + _set_line(proposal))
            out.append(Finding("R2", "started:%s<%s" % (gid, first_unstarted),
                               "%s has started (%s%s) but %s before it in the chain has not; with "
                               "devloop.aggressive_parallel false the started groups must come first in the chain"
                               % (gid, g.get("state"), "; " + what if what else "", first_unstarted), fix))
    if git is not None:
        for gid in order:
            busy = _members_in(snap, gid, ("running", "merged"))
            if not busy:
                continue
            branch = snap.groups[gid].get("branch") or "int/" + gid
            if git.sha("refs/heads/" + branch):
                continue
            out.append(Finding("R3", "branch:" + gid,
                               "%s has %s but its integration branch %s is missing"
                               % (gid, ", ".join("#%s %s" % (i, snap.tickets[i].get("state")) for i in busy), branch),
                               "restore it (git branch %s <sha>, the sha from git reflog or a worktree), or cancel "
                               "the group: actl tickets cancel %s --why \"...\"" % (branch, gid)))
    return out


def warnings(snap, git=None, main_branch="main"):
    out = []
    order = chain.order(snap)
    main_sha = git.sha(main_branch) if git is not None else None
    for gid in order[1:]:
        g = snap.groups[gid]
        if g.get("state") != "open" or started(snap, gid) or not main_sha:
            continue
        branch = g.get("branch") or "int/" + gid
        head = git.sha("refs/heads/" + branch)
        if not head or git.is_ancestor(main_sha, head):
            continue
        out.append(Finding("branch", "stale:" + gid,
                           "%s has not started but its branch %s exists and lacks %s %s: its tickets would start "
                           "from an old %s" % (gid, branch, main_branch, main_sha[:12], main_branch),
                           "git branch -D %s (it is made again from %s right before %s's first ticket starts)"
                           % (branch, main_branch, gid)))
    inbox = getattr(snap, "inbox", None) or {}
    for name in sorted(inbox):
        row = inbox[name] or {}
        if row.get("kind") not in ("decision", "env") or row.get("acked"):
            continue
        ref = str(row.get("ref"))
        subject = snap.tickets.get(ref) or snap.groups.get(ref)
        if subject is not None and pages.subject_finished(snap, row):
            out.append(Finding("page", "page:" + name,
                               "page %s (%s) is about %s, which is %s" % (name, row.get("kind"),
                                                                          ("#" + ref) if ref in snap.tickets else ref,
                                                                          subject.get("state")),
                               "actl tickets ack %s" % name))
    for ident in sorted(snap.tickets, key=dagmod._order_key):
        t = snap.tickets[ident] or {}
        if t.get("state") == "ready" and "group" in t \
                and (snap.groups.get(t.get("group") or "") or {}).get("state") != "open":
            out.append(Finding("ready", "ready:" + ident,
                               "#%s is ready but has no open group (%s)" % (ident, t.get("group") or "none"),
                               "actl dag move %s --to gK|new --reason \"...\", or actl tickets cancel %s --why \"...\""
                               % (ident, ident)))
        elif t.get("state") == "running":
            run = t.get("run")
            gone = (osx.stamp_dead(run, grace_seconds=TICKET_GRACE) if run
                    else osx.age(t.get("claimed_at")) >= 120)
            if gone:
                out.append(Finding("process", "issuer:" + ident,
                                   "#%s is running but its issuer's process is gone" % ident,
                                   "nothing to do by hand: the controller's next tick sets it back to ready (or "
                                   "merged when its branch is already in its group's)"))
    for gid in sorted(snap.groups, key=chain._natural):
        job = (snap.groups[gid] or {}).get("job")
        if job and osx.stamp_dead(job.get("stamp"), grace_seconds=JOB_GRACE):
            out.append(Finding("process", "job:" + gid,
                               "%s's %s job is recorded but its process is gone" % (gid, job.get("kind")),
                               "nothing to do by hand: the controller's next tick reads what it left (a fixer "
                               "that still holds its group's lock is waited for)"))
    return out
