"""Tick step 2, groups: closing open groups, merging main into waiting integration branches,
and the one write every group state change goes through (set_group)."""

import os
import sys

from core import cases, chain, merged, merging, mergegate, noreverify, osx, pages, ticketlock
from core.gitx import Git
from core.pool import GROUP_STATES, close_pages, event, page_in, set_group_state

from .common import LOST
from .idle import ready_waits
from .landing import merged_members, missing_event
from .regression import with_flaky


class GroupsMixin:
    """Controller step 2, groups; mixed into ticket_controller.Controller."""

    def advance_groups(self, snap):
        """D-146: while the project is not runnable (runnable_blocked; inside tick() its check made
        once per tick, F-09), only groups with nothing left (every ticket cancelled, or no member)
        are closed; nothing else moves."""
        blocked = self.blocked_now(snap)
        for g in [snap.groups[gid] for gid in chain.sequence(snap)]:
            state = g.get("state")
            if state not in ("landed", "cancelled") and not g.get("job") and self.all_cancelled(snap, g):
                self.set_group(g["id"], "cancelled", "all tickets cancelled: group closed")
                continue
            if state not in ("landed", "cancelled", "open") and not g.get("job") and not g.get("members"):
                self.set_group(g["id"], "cancelled", "no tickets left: group closed")
                continue
            if blocked:
                continue                       # D-146: repaired first, then run
            behind = self.follow_main(g)
            if state == "open":
                if self.open_stays(snap, g):
                    continue
                self.close_open(g["id"])
            elif state in ("pr", "fixing") and not g.get("job"):
                if chain.waits_for(self.pool.snapshot(), g["id"]) is not None:
                    continue                   # an earlier group still holds the chain
                if self.waits_for_rerun(g):
                    continue                   # waits for `tickets.py rerun gN`
                if not self.rules.regression:
                    self.verify_without_regression(g, behind)
                    continue
                if self.memory_short() is not None:
                    continue                   # #145: no regression or fix round while memory is short
                if self.restart_to is not None:
                    continue                   # #227: nor while a restart on new code waits
                if self.sandbox_why is not None:
                    continue                   # #48: nor while no agent can start (devloop.sandbox)
                if ticketlock.fixer_held(self.cfg, g["id"]):
                    continue                   # #70: a fixer of the group still runs; it steps aside at its next check
                if behind:
                    self.fix_main_moved(g)     # main conflicts (or needs a review): the merge step merges it
                    continue
                if g.get("fix_retry") and g.get("fix_report") and os.path.isfile(g["fix_report"]):
                    self.start_fixer(g["id"], g["fix_report"], int(g.get("fix_round") or 0) + 1)
                    continue                   # the last round never reached the fixer agent
                if not self.still_verified(g):
                    self.start_regression(g)
            elif state == "verified":
                self.land(g)

    def still_verified(self, g):
        """True when the group needs no new regression and was landed or left verified: its branch holds the
        sha a full regression was green on, and all that differs from it lies in devloop.no_reverify_paths
        (a merge of main that conflicted only there, resolved by the merge step or by hand). Not after a
        phase without a regression (`no_regression`), nor when a later regression was red (`red_sha`)."""
        green, head = g.get("verified_sha"), self.repo.sha("refs/heads/" + str(g.get("branch")))
        if not green or not head or g.get("no_regression") or g.get("red_sha"):
            return False
        if not self.repo.is_ancestor(green, head):
            return False
        diff = self.repo.run("diff", "--name-only", "--no-renames", green, head, check=False)
        files = diff.out.splitlines() if diff.ok else None
        if files is None or not noreverify.only_no_reverify(files, noreverify.entries(self.cfg)):
            return False
        self.set_group(g["id"], "verified", "no new regression: %s differs from the green %s only in "
                       "devloop.no_reverify_paths (%s)" % (head[:12], green[:12], ", ".join(files[:5]) or "nothing"),
                       verified_sha=head, drop=("fix_retry", "paused"))
        self.land(self.pool.snapshot().groups[g["id"]])
        return True

    def waits_for_rerun(self, g):
        """A paused group waits for `tickets.py rerun gN`: any pause under --forever, and a pause for
        a too large prompt (D-147) also without it (U6: the same prompt would only page again); a
        run without --forever restarts a group of any other pause."""
        mark = g.get("paused")
        return bool(mark) and (self.forever or (mark or {}).get("reason") == "prompt")

    def verify_without_regression(self, g, behind):
        """D-114: a phase without a regression (explore). A PR whose branch contains main becomes
        verified at its head (no_regression marks it) and lands; one that conflicts with main goes
        to fix_main_moved (a phase without a fixer stops it there). It does not land, but stops
        with a decision page, when the integration branch is gone, or when the group still waits
        for a fix round (fix_retry) or its last regression was red at the head it has now (red_sha):
        landing would drop what is known to be wrong. The user's group-ready lands it."""
        if self.restart_to is not None:
            return                             # #227: the restarted controller lands it
        if behind:
            self.fix_main_moved(g)
            return
        gid = g["id"]
        head = self.repo.sha("refs/heads/" + g["branch"]) if g.get("branch") else None
        if not head:
            self.branch_missing(g)
            return
        why = ("a fix round still waits to run" if g.get("fix_retry")
               else "its last regression was red at %s" % head[:12] if g.get("red_sha") == head else None)
        if why is not None:
            def page(tx):
                page_in(tx, "decision", gid, chain.with_behind(with_flaky(
                    "group %s is not landed without a regression in phase %s: %s (%s)\nlast regression: %s" % (
                        gid, self.rules.phase, why, head[:12], g.get("last_regression") or "-"), g),
                    tx.data, gid), **pages.ask(
                    "%s: %s, and phase %s runs no regression or fixer: land it as it is, or cancel it?" % (
                        gid, why, self.rules.phase),
                    [pages.option("group-ready", "%s lands at its head %s without a regression and without the fix "
                                                 "round" % (gid, head[:12])),
                     pages.option("group-cancel", self.cancel_consequence(gid), note="")],
                    "explore lands without a regression by design; cancel it, or switch to iterate so the fixer "
                    "works on it, when what is red must not reach main"))
            self.set_group(gid, "stuck", "phase %s: not landed without a regression: %s" % (self.rules.phase, why),
                           drop=("fix_retry", "red_sha"), page=page)
            return
        self.set_group(gid, "verified", "phase %s: no regression, verified at %s" % (self.rules.phase, head[:12]),
                       verified_sha=head, no_regression=True, drop=("fix_retry", "paused", "red_sha"))
        self.land(self.pool.snapshot().groups[gid])

    def branch_missing(self, g):
        """A pr or fixing group whose integration branch is gone: stuck, with one decision page
        naming the branch (nothing can be verified or landed without it)."""
        gid, branch = g["id"], g.get("branch") or "(none recorded)"
        self.set_group(gid, "stuck", "integration branch %s is missing" % branch, page=lambda tx: page_in(
            tx, "decision", gid, "group %s: its integration branch %s is missing; nothing can be verified "
            "or landed without it" % (gid, branch), **pages.ask(
                "%s's integration branch %s is missing: cancel the group?" % (gid, branch),
                [pages.option("group-cancel", self.cancel_consequence(gid), note=""),
                 pages.option("ack", "%s stays stuck until the branch %s is back or the group is "
                                     "cancelled" % (gid, branch))],
                "the merged tickets of %s are only on that branch; restore it if it was removed "
                "by mistake" % gid)))

    def follow_main(self, g):
        """Merge main into a waiting integration branch (any state but landed, cancelled or
        verified, no job, branch exists): a fast-forward when the branch has nothing of its own,
        else a merge commit; one event naming main's sha. A clean merge changes no state and no
        fix round - unless its tickets' tests must run first (gate_clean, #74): then nothing is
        merged here and the merge step merges it (kind "gate"). A main sha already tried on this
        group (`main_tried`, with `main_how` the kind) is not tried again. Returns True when the
        branch still lacks main because of a conflict, a review or such a gate."""
        if g.get("state") in ("landed", "cancelled", "verified") or g.get("job") or not g.get("branch"):
            return False
        head, main_sha = self.repo.sha("refs/heads/" + g["branch"]), self.repo.sha(self.cfg.main_branch)
        if not head or not main_sha or self.repo.is_ancestor(main_sha, head):
            return False
        if g.get("main_tried") == main_sha:
            return True                         # this main conflicted before
        kind, _ = self.merge_main(g, head, main_sha, hold=self.gate_clean(g, head, main_sha))
        if kind == LOST:
            return False                        # the branch moved: not tried; the next tick looks again
        self.set_group(g["id"], None, self.main_event(kind, main_sha, g["branch"]), main_tried=main_sha,
                       main_how=kind)
        return kind in ("conflict", "review", "gate")

    def gate_clean(self, g, head, main_sha):
        """#74: True when a clean merge of main into g's branch must not be committed by the
        controller's tick but by the merge step, which runs the merged tickets' own tests on it
        first: devloop.merge_tests_clean is on, the phase runs a fixer (the merge step), the group
        has a merged ticket with a test id to run (mergegate.plan), main brings more than
        no-reverify paths (#106), and it is not an open group while groups run in parallel (such a
        group keeps following main as before: no merge step runs for it before its regression)."""
        if not self.cfg.merge_tests_clean or not self.rules.fixer:
            return False
        if g.get("state") == "open" and self.parallel_now():
            return False
        if noreverify.brings_only(self.cfg, self.repo, head, main_sha):
            return False
        return bool(mergegate.plan(self.cfg, self.pool.snapshot(), g["id"]))

    def main_wait(self, g):
        """'<branch> to contain <main> <sha12> (<main> conflicts with it)' when the group's branch
        lacks main after a conflict recorded in `main_tried`, else None. Reads git only."""
        if not g.get("branch"):
            return None
        head, main_sha = self.repo.sha("refs/heads/" + g["branch"]), self.repo.sha(self.cfg.main_branch)
        if not head or not main_sha or g.get("main_tried") != main_sha or self.repo.is_ancestor(main_sha, head):
            return None
        if g.get("main_how") == "gate":
            return "%s to contain %s %s (the merge step merges it and runs the tickets' tests first)" % (
                g["branch"], self.cfg.main_branch, main_sha[:12])
        return "%s to contain %s %s (%s conflicts with it)" % (g["branch"], self.cfg.main_branch, main_sha[:12],
                                                               self.cfg.main_branch)

    @staticmethod
    def main_event(kind, main_sha, branch):
        what = {"ff": "fast-forwarded %s to it" % branch, "merged": "merged it into %s" % branch,
                "conflict": "it conflicts with %s; not merged" % branch,
                "review": "git merges it into %s but takes a test line both sides changed the same way once; "
                          "not merged, the merger reviews it" % branch,
                "gate": "git merges it into %s cleanly; not merged here, the merge step merges it and runs the "
                        "merged tickets' own tests on it first (#74)" % branch}[kind]
        return "main moved to %s: %s" % (main_sha[:12], what)

    def merge_main(self, g, head, main_sha, hold=False):
        """Bring main_sha into g's branch at `head`. Returns ("ff", main_sha) when head is an
        ancestor of main, ("merged", sha) for a clean merge commit (made as devloop in the
        throwaway detached worktree <worktrees>/main-<gid>, never set up, always removed),
        ("conflict", None), ("review", None) when git's clean merge takes a test line both sides
        changed the same way (core.merging.start; issue #67: the merge step's merger reviews it, so
        nothing is merged here), ("gate", None) for a clean merge when `hold` (#74: the merge step
        merges it and runs the tickets' tests first), or (LOST, None) when the branch moved under
        the compare-and-swap. Only the branch ref changes; the caller records the event."""
        if self.repo.is_ancestor(head, main_sha):
            return ("ff", main_sha) if self.repo.move_ref(g["branch"], main_sha, head) else (LOST, None)
        tree = os.path.join(self.cfg.worktree_root, "main-" + g["id"])
        try:
            self.repo.detached(tree, head, root=self.cfg.worktree_root)
            t = Git(tree)
            kind, _got = merging.start(t, main_sha, review=self.review_paths(), hold=hold)
            if kind != "clean":
                t.run("merge", "--abort", check=False)
                return {"review": "review", "held": "gate"}.get(kind, "conflict"), None
            new = t.sha("HEAD")
            if not new or new == head:
                return "conflict", None
            if not self.repo.move_ref(g["branch"], new, head):
                return LOST, None
            return "merged", new
        except osx.OSFailure as exc:
            print("ticket_controller: merging main into %s failed: %s" % (g.get("branch"), exc),
                  file=sys.stderr)
            return "conflict", None
        finally:
            try:
                self.repo.remove_worktree(tree)
            except osx.OSFailure:
                pass

    def review_paths(self):
        """The test-file predicate a clean merge of main is reviewed by (core.merging.start), or None
        in a phase without a fixer (D-114: nothing would review it, so git's merge stands)."""
        if not self.rules.fixer:
            return None
        roots = cases.test_roots(self.cfg)
        return lambda path: cases.is_test_path(path, roots)

    def fix_main_moved(self, g):
        """main conflicts with the branch: a fix round with a main-moved report, or at
        devloop.max_rounds a stuck group and a decision page."""
        gid, main = g["id"], self.cfg.main_branch
        report = os.path.join(self.cfg.runs_dir("regression", gid), "main-moved.json")
        osx.write_json(report, {"status": "main_moved", "summary": "%s moved; merge it in" % main})
        rnd = int(g.get("fix_round") or 0)
        if not self.rules.fixer:               # D-114: explore runs no fixer; the user decides
            name = self.rules.phase
            self.set_group(gid, "stuck", "%s conflicts with the branch; phase %s runs no fixer" % (main, name),
                           page=lambda tx: page_in(tx, "decision", gid, chain.with_behind(
                               "group %s conflicts with %s and phase %s runs no fixer" % (gid, main, name),
                               tx.data, gid), **pages.ask(
                               "%s conflicts with %s and phase %s runs no fixer: try again, or cancel it?" % (gid, main, name),
                               [pages.option("group-ready", "%s is tried again; it still stops here while %s conflicts with it" % (gid, main)),
                                pages.option("group-cancel", self.cancel_consequence(gid), note="")],
                               "cancel it and open the change again from the current %s, or switch to iterate so the fixer merges it" % main)))
            return
        if rnd >= self.cfg.max_rounds:
            self.set_group(gid, "stuck", "main kept moving", page=lambda tx: page_in(
                tx, "decision", gid, chain.with_behind("group %s cannot catch up with %s" % (gid, main), tx.data, gid),
                **pages.ask(
                    "%s could not catch up with %s: verify it again, or cancel it?" % (gid, main),
                    [pages.option("group-ready", "fix rounds go back to 0 and the fixer merges %s into %s again" % (main, gid)),
                     pages.option("group-cancel", self.cancel_consequence(gid), note="")],
                    "%s moving says nothing about %s's tickets" % (main, gid))))
            return
        self.start_fixer(gid, report, rnd + 1)

    def open_stays(self, data, g):
        """An open group stays open while a member runs, a ready member can still start, or a
        stuck member holds it (chain.stuck_holds, D-097), or (#75) while main is merged into its
        branch before its tickets start (its merge job). The page that merge left (`merge_wait`)
        holds it only through such a ready member (F-04): only then can the merge step act for it
        again; with none left close_open drops the mark and closes the page."""
        if g.get("job"):
            return True
        for i in g.get("members") or []:
            t = data.tickets.get(i) or {}
            if t.get("state") == "running":
                return True
            if t.get("state") == "stuck" and t.get("group") == g["id"] and chain.stuck_holds(data, i, g["id"]):
                return True
            if t.get("state") == "ready" and t.get("group") == g["id"] and self.can_still_start(data, i, g):
                return True
        return False

    def close_open(self, gid):
        """An open group with no running member and no ready member that can still start goes on,
        decided on the data this pool update reads: each stuck member leaves it (none holds it,
        D-097) and has no group, then each ready member leaves it, then it becomes
        pr (a merged member remains), stuck (other members remain) or cancelled (none remains).
        A `merge_wait` mark (#75) is dropped and its page closed in the same write (F-04).
        Each ready member that had this group leaves with no group and gets one decision page (ref its id)
        saying what it waits for; it waits for `actl dag move N --to gK|new` or a cancel (D-097 3)."""
        left = []

        def change(tx):
            del left[:]
            g = tx.data.groups.get(gid)
            if not g or g.get("state") != "open" or self.open_stays(tx.data, g):
                return None
            for i in list(g.get("members") or []):
                t = tx.data.tickets.get(i) or {}
                if t.get("state") != "stuck" or t.get("group") != gid:
                    continue
                t["group"] = t["target"] = None
                tx.put_ticket(t)
                g["members"] = [m for m in g["members"] if m != i]
                event(g, "member #%s left: stuck, nothing depends on it and no other member of %s is unfinished (D-097)"
                      % (i, gid))
            for i in list(g.get("members") or []):
                t = tx.data.tickets.get(i) or {}
                if t.get("state") != "ready":
                    continue
                if t.get("group") == gid:
                    t["group"] = t["target"] = None
                    tx.put_ticket(t)
                    left.append(i)
                g["members"] = [m for m in g["members"] if m != i]
                event(g, "member #%s left: it cannot start in %s" % (i, gid))
            states = [(tx.data.tickets.get(i) or {}).get("state") for i in g["members"]]
            head = self.repo.sha("refs/heads/" + g["branch"]) if "merged" in states and g.get("branch") else None
            lost = merged.missing(self.repo, merged_members(tx.data.tickets, g), head) if head else []
            if lost:                            # #93: a merged member's code is not on the branch
                set_group_state(g, "stuck")
                why = missing_event(g["branch"], head, lost)
            elif "merged" in states:
                set_group_state(g, "pr")
                why = "all tickets merged or stuck: PR ready"
            elif states:
                set_group_state(g, "stuck")
                why = "no ticket of the group got merged"
            else:
                set_group_state(g, "cancelled")
                why = "no tickets left: group closed"
                close_pages(tx, gid, "superseded")
            if g.pop("merge_wait", None):
                close_pages(tx, gid, "devloop (merge wait dropped)",
                            note="no ticket of %s is left to start, so main need not be merged first" % gid)
                event(g, "merge_wait dropped: no ticket of the group is left to start (F-04)")
            event(g, why)
            tx.put_group(g)
            if lost:                            # same commit as the stuck write (audit F3)
                self.missing_page(tx, gid, g["branch"], head, lost)
            for i in left:                      # their pages are in this same commit (audit F3)
                w = ", ".join(ready_waits(tx.data, i, g, self.main_wait)) or "nothing found"
                page_in(
                    tx, "decision", i,
                    "#%s left %s: it cannot start in %s; waits for: %s\n"
                    "It has no group now and the controller gives it none (D-097 3): place it with "
                    "actl dag move %s --to gK|new --reason <why>, or cancel it with actl tickets cancel %s --why <why>"
                    % (i, gid, gid, w, i, i),
                    **pages.ask(
                        "#%s cannot start in %s and left it: place it in a group or cancel it?" % (i, gid),
                        [pages.option("ack", "nothing runs for #%s until the main session moves it to a group "
                                             "(actl dag move %s --to gK|new) or cancels it" % (i, i))],
                        "move it to a group that can hold what it waits for; new makes one from main at the end of the chain"))
            return g["state"]
        return self.pool.update(change, "group %s: goes on" % gid)

    @staticmethod
    def all_cancelled(snap, g):
        members = g.get("members") or []
        return bool(members) and all((snap.tickets.get(i) or {}).get("state") == "cancelled" for i in members)

    def set_group(self, gid, state, why, drop=(), superseded=False, before=None, page=None, **fields):
        """`superseded` (or state cancelled) also acks every page of gid as 'superseded'.
        `before` is one more event written ahead of `why`. `page(tx)` writes the page that tells of
        this change in the same pool commit (core.pool.page_in; audit F3)."""
        if state is not None and state not in GROUP_STATES:
            raise ValueError("group %s: unknown state %r" % (gid, state))

        def change(tx):
            g = tx.data.groups[gid]
            if state is not None:
                set_group_state(g, state)
            g.update(fields)
            for key in drop:
                g.pop(key, None)
            if before:
                event(g, before)
            event(g, why)
            tx.put_group(g)
            if superseded or state == "cancelled":
                close_pages(tx, gid, "superseded")
            if page is not None:
                page(tx)
            return g
        return self.pool.update(change, "group %s: %s" % (gid, state or why))
