"""A late `change` answer to a question of the main session (#92, #242): the owner's rule is that a
question never blocks, the work goes on with its default, and an answer that comes after and
differs is a change. This module turns that answer into work through the two paths that already
change work: the user revise of a ticket that can still be revised (ready or stuck), or a new
request to the opener (a running, merged, landed or cancelled ticket, or a group). A subject that
names nothing in the pool opens nothing; the answer page says so.

It imports core.osx and the standard library only, so core.pool may import it."""

import json
import os
import re
import sys

from . import osx

LOOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # devloop/, beside ticket_creator.py
REVISABLE = ("ready", "stuck")
TEMPLATE = ("The owner answered a question after work went ahead on the suggested default. Question: %s. "
            "Default that was taken: %s. Owner's answer: %s. Subject: %s. "
            "Change the work so that it matches the owner's answer.")


def route(data, ref):
    """"revise" for a ticket in REVISABLE, "request" for any other ticket or a group of `data` (a
    Snapshot or a tx's data), "none" for anything else (free text, an id the pool does not hold)."""
    ref = str(ref or "")
    if ref.isdigit() and ref in data.tickets:
        return "revise" if data.tickets[ref].get("state") in REVISABLE else "request"
    if re.fullmatch(r"g[0-9]+", ref) and ref in data.groups:
        return "request"
    return "none"


def _ticket(data, ident):
    title = (data.tickets.get(str(ident)) or {}).get("title")
    return "#%s %s" % (ident, title) if title else "#%s" % ident


def subject(data, ref):
    """'#N <title>' for a ticket; 'gK (#a <title>; #b <title>)' for a group in its members order."""
    ref = str(ref)
    if ref in data.groups:
        members = data.groups[ref].get("members") or []
        return "%s (%s)" % (ref, "; ".join(_ticket(data, m) for m in members)) if members else ref
    return _ticket(data, ref)


def request_text(data, row):
    """The fixed text handed to the opener for the answered ask page `row`."""
    return TEMPLATE % (row.get("ask_question"), row.get("ask_default"), (row.get("answer") or {}).get("why"),
                       subject(data, row.get("ref")))


def _last_line(text):
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def follow_up(cfg, pool, page, row, how, by, via):
    """Run ticket_creator synchronously (as controller/landing.py open_fix does) on request_text for
    the answered page `page` (`row`): a user revise of its ticket (`how` "revise") or a request with
    origin {"kind": "answer", "page": page} ("request"). Returns {"route", "rc", "revised", "opened",
    "pages", "log"} and "problem" when nothing was revised or opened."""
    folder = os.path.abspath(cfg.runs_dir("answers"))
    md, log = os.path.join(folder, page + ".md"), os.path.join(folder, page + ".log")
    ref = str(row.get("ref"))
    osx.atomic_write(md, request_text(pool.snapshot(), row))
    before = set(pool.snapshot().inbox)
    origin = {"kind": "answer", "page": page}
    argv = [sys.executable, os.path.join(LOOP, "ticket_creator.py")]
    if how == "revise":
        argv += ["--revise", ref, "--from", "user", "--decision", "revise", "--reason-file", md,
                 "--page", page, "--by", by]
    else:
        argv += ["--request-file", md, "--origin", json.dumps(origin), "--by", by]
    if via == "web":
        argv += ["--via", "web"]
    fu = {"route": how, "rc": None, "revised": None, "opened": [], "pages": [], "log": log}
    try:
        res = osx.run(argv, cwd=cfg.root, env=cfg.env(), timeout=2 * cfg.agent_timeout_seconds + 300)
    except osx.OSFailure as exc:
        osx.atomic_write(log, str(exc) + "\n")
        fu["problem"] = "ticket_creator could not start: %s (log: %s)" % (exc, log)
        return fu
    osx.atomic_write(log, (res.out or "") + (res.err or ""))
    snap = pool.snapshot()
    fu["opened"] = sorted((i for i, t in snap.tickets.items() if t.get("origin") == origin),
                          key=lambda i: int(i) if i.isdigit() else 0)
    want = ref if how == "revise" else "request"
    fu["pages"] = sorted(n for n, r in snap.inbox.items() if n not in before and str(r.get("ref")) == want)
    if res.timed_out:
        fu["problem"] = "ticket_creator timed out (log: %s)" % log
        return fu
    fu["rc"] = res.rc
    if how == "revise" and res.rc == 0:
        fu["revised"] = ref
    if fu["revised"] is None and not fu["opened"]:
        why = "".join("; page %s: %s" % (n, (str(snap.inbox[n].get("text") or "").splitlines() or [""])[0])
                      for n in fu["pages"])
        if not why:
            why = ": %s" % (_last_line(res.err) or _last_line(res.out))
        fu["problem"] = "ticket_creator exit %s%s (log: %s)" % (res.rc, why, log)
    return fu


def none(row):
    """The follow-up of an answer whose subject names nothing in the pool: nothing is opened."""
    return {"route": "none", "rc": None, "revised": None, "opened": [], "pages": [],
            "problem": "%s names no ticket or group in the pool; turn this answer into a request yourself "
                       "with actl new --request" % (row.get("about") or row.get("ref"))}


def line(fu):
    """The answer page's last line: what devloop did with the answer."""
    if fu.get("revised"):
        return "devloop revised #%s with this answer" % fu["revised"]
    if fu.get("opened"):
        return "devloop opened %s from this answer" % ", ".join("#%s" % i for i in fu["opened"])
    return "devloop opened nothing from this answer: %s" % fu.get("problem")
