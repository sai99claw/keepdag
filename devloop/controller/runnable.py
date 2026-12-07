"""D-146: the controller does not run a project that is not in a runnable state (core/runnable.py).

tick() runs the check once, on its first snapshot, before ended jobs are read (F-09; advance_groups
and dispatch called alone run it themselves). While a violation holds: no ticket starts, no
regression, fix round, release or memory keeper starts, no group is closed or landed (a green
regression collected then stops at verified) and main is not merged into a branch (running work
finishes; ended jobs are still collected); one
env page with audience "main" (ref "runnable") lists each violation and its fix. The page is written
once per distinct set of violations: a page with the same set (read or not) is not written again;
a new set closes the unread page and writes a new one; once the check passes again the unread page
closes itself and the controller resumes at that tick. A run without --forever that ends blocked
exits 3 (ticket_controller.run).
"""

import sys

from core import pages, runnable
from core.pool import close_pages, page_in

REF = "runnable"
AGAIN = "devloop (runnable again)"
CHANGED = "devloop (violations changed)"


def page_text(found, aggressive):
    lines = ["the project is not in a state devloop can run (D-146): no ticket, regression or fix round "
             "starts until every line below is repaired (running work finishes). devloop.aggressive_parallel "
             "is %s." % ("true" if aggressive else "false")]
    for f in found:
        lines.append("- %s %s\n  fix: %s" % (f.code, f.text, f.fix))
    lines.append("Repair with git, actl dag and actl tickets until `actl doctor` shows no error "
                 "(devloop/README.md, \"Repairing a project\"); the controller resumes by itself.")
    return "\n".join(lines)


class RunnableMixin:
    """D-146's check in the controller; mixed into ticket_controller.Controller."""

    blocked_by = ()     # the violations of the last check (also for Controllers built without __init__)
    tick_checked = False   # F-09: tick() made this tick's check; advance_groups and dispatch reuse it

    def blocked_now(self, snap):
        """This tick's check (tick() runs it once, before ended jobs are read, F-09), or a check on
        `snap` when called outside tick()."""
        return bool(self.blocked_by) if self.tick_checked else self.runnable_blocked(snap)

    def runnable_blocked(self, snap):
        """True while the project is not runnable (core/runnable.violations on `snap`, with
        devloop.aggressive_parallel as read this tick); keeps the page in step (runnable_page)."""
        aggressive = self.parallel_now()
        found = runnable.violations(snap, self.repo, self.cfg.main_branch, aggressive)
        self.blocked_by = tuple(found)
        self.runnable_page(snap, found, aggressive)
        return bool(found)

    def runnable_page(self, snap, found, aggressive):
        inbox = getattr(snap, "inbox", None) or {}
        mine = sorted(((row.get("at") or "", name), row) for name, row in inbox.items()
                      if (row or {}).get("kind") == "env" and str((row or {}).get("ref")) == REF)
        unread = [key[1] for key, row in mine if not row.get("acked")]
        if not found:
            if unread:
                self.pool.update(lambda tx: close_pages(tx, REF, AGAIN, names=unread,
                                                        note="the project is runnable again"),
                                 "inbox: runnable again")
                print("ticket_controller: the project is runnable again; work resumes", file=sys.stderr)
            return
        keys = sorted(f.key for f in found)
        if mine and mine[-1][1].get("violations") == keys and mine[-1][1].get("acked_by") != AGAIN:
            return                             # this set was paged already (read or not)
        text = page_text(found, aggressive)

        def change(tx):
            close_pages(tx, REF, CHANGED, names=unread, note="the violations changed; a newer page lists them")
            page_in(tx, "env", REF, text, audience="main", violations=keys, **pages.ask(
                "devloop is blocked until the project is repaired: repair it as listed?",
                [pages.option("ack", "nothing starts until every listed violation is repaired; the controller "
                                     "resumes by itself once `actl doctor` shows no error")],
                "repair with the main session's own tools (git, actl dag, actl tickets), then check with actl doctor"))
        self.pool.update(change, "inbox: env runnable")
        print("ticket_controller: not runnable (D-146): %s" % "; ".join(f.text for f in found), file=sys.stderr)
