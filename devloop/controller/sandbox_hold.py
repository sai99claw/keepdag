"""#48 (D-114 point 3): the stable phase's default sandbox in the controller.

In a phase whose rules have sandbox_default, an unset devloop.sandbox runs agents as "auto"
(core/sandbox.py). tick() checks once, after follow_phase, whether that default can be used here,
with board/config.json read again so a switch to "off" takes effect at the next tick. While it
cannot (sandbox_why is the refusal text): no issuer, fixer, merge step or memory keeper starts
(running work finishes, a verified group still lands), and one env page with audience "main"
(ref "sandbox") says what to install, or how to set devloop.sandbox to "off". The page is written
when the hold begins, unless an unread one is already in the inbox; nothing more while it lasts,
read or not; once the check passes the unread page closes itself and work resumes at that tick.
An explicit mode keeps agents.start's per-start refusal (an env page per ticket or group).
"""

import os
import sys

from core import osx, pages, sandbox
from core.config import Config
from core.pool import close_pages, page_in

REF = "sandbox"
AGAIN = "devloop (sandbox usable)"


def page_text(why):
    return ("%s\n\nNo issuer, fixer, merge step or memory keeper starts until this is fixed (running work "
            "finishes); the controller resumes by itself at the next tick after it is." % why)


class SandboxHoldMixin:
    """The stable default sandbox's hold; mixed into ticket_controller.Controller."""

    sandbox_why = None   # the refusal text while the phase's default sandbox cannot be used, else None

    def sandbox_check(self, snap):
        """This tick's check: sets sandbox_why and keeps the page in step with `snap`'s inbox."""
        why = None
        if self.rules.sandbox_default:
            try:
                cfg = Config(self.cfg.root)
            except osx.OSFailure:
                cfg = self.cfg
            why = sandbox.default_refusal(cfg, self.rules, path=os.environ.get("PATH"))
        before, self.sandbox_why = self.sandbox_why, why
        self.sandbox_page(snap, before, why)
        return why

    def sandbox_page(self, snap, before, why):
        inbox = getattr(snap, "inbox", None) or {}
        unread = sorted(name for name, row in inbox.items()
                        if (row or {}).get("kind") == "env" and str((row or {}).get("ref")) == REF
                        and not (row or {}).get("acked"))
        if why is None:
            if unread:
                self.pool.update(lambda tx: close_pages(tx, REF, AGAIN, names=unread,
                                                        note="the sandbox can be used, or devloop.sandbox is set"),
                                 "inbox: sandbox usable")
                print("ticket_controller: the sandbox can be used (devloop.sandbox); agents start again",
                      file=sys.stderr)
            return
        if before is not None or unread:
            return                             # paged once for this hold (read or not)
        text = page_text(why)

        def change(tx):
            page_in(tx, "env", REF, text, audience="main", **pages.ask(
                "no agent starts until the sandbox can be used: install it, or set devloop.sandbox to \"off\"?",
                [pages.option("ack", "nothing starts until the sandbox program is installed or devloop.sandbox "
                                     "is \"off\" in board/config.json; the controller resumes by itself")],
                "install the program the page names, or set devloop.sandbox to \"off\" in board/config.json"))
        self.pool.update(change, "inbox: env sandbox")
        print("ticket_controller: no agent starts (devloop.sandbox): %s" % why, file=sys.stderr)
