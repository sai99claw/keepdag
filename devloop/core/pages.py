"""The question a decision or env page may carry: one question, 2-4 options (one when it is ack),
the recommended option first, and the reason for the recommendation.

    row["question"]        one line, at most 200 characters
    row["options"]         [{"action", "note", "consequence"}, ...]
    row["recommendation"]  one line, at most 200 characters

An action is one of ACTIONS (the board's answer buttons, release, and approve, which only the main session answers); command() gives the shell
command an option runs. fit() makes what a producer passes into a valid set (long lines clipped,
structurally bad options replaced by the subject kind's defaults), so a page that asks always
carries a runnable command.

The rules about a page's subject live here too: subject_finished() (its ticket(s) or group are done),
subject_waits() (what its ticket or group waits on, stamped on a decision page as `subject_waits`
when it is written), answered() (an unread decision page whose subject moved on, which the
controller's sweep closes) and request_settled() (an opener page that needs no reminder).
A question the main session asked (`tickets ask`, row["asked_by"] == "main", #92) is never finished
and never answered this way: only an answer (core/pool.ack_in) closes it.
Stdlib only; must not import pool (pool imports this module).
"""

import calendar
import re
import shlex
import time

ACTIONS = ("revise", "retry", "cancel", "approve", "group-ready", "group-cancel", "rerun", "release", "ack")
TICKET_ACTIONS = ("revise", "retry", "cancel", "approve")
GROUP_ACTIONS = ("group-ready", "group-cancel", "rerun", "release")
KEYS = ("question", "options", "recommendation")
LINE_MAX = 200
NOTE_MAX = 8000


def one_line(text):
    """Newlines become spaces, the ends are stripped, the result is cut to LINE_MAX characters."""
    return str(text).replace("\r", " ").replace("\n", " ").strip()[:LINE_MAX]


def option(action, consequence, note=""):
    return {"action": action, "note": note, "consequence": one_line(consequence)}


def ask(question, options, recommendation):
    return {"question": one_line(question), "options": list(options), "recommendation": one_line(recommendation)}


def _line_problem(name, value):
    if not isinstance(value, str):
        return "%s is not a string" % name
    if not value.strip():
        return "%s is empty" % name
    if "\n" in value or "\r" in value:
        return "%s has a newline" % name
    if len(value) > LINE_MAX:
        return "%s is longer than %d characters" % (name, LINE_MAX)
    return None


def problems(ref, row):
    """What is wrong with the question keys of a page row: [] when it has none of them, or all
    three and they are valid."""
    present = [k for k in KEYS if k in row]
    if not present:
        return []
    if len(present) != len(KEYS):
        return ["%s without %s" % (", ".join(present), ", ".join(k for k in KEYS if k not in row))]
    out = []
    for key in ("question", "recommendation"):
        p = _line_problem(key, row[key])
        if p:
            out.append(p)
    opts = row["options"]
    if not isinstance(opts, list) or not all(isinstance(o, dict) for o in opts):
        out.append("options is not a list of objects")
        return out
    single_ack = len(opts) == 1 and opts[0].get("action") == "ack"
    if not (2 <= len(opts) <= 4 or single_ack):
        out.append("options has %d entries; 2-4, or one ack" % len(opts))
    ref = str(ref)
    for i, o in enumerate(opts, 1):
        action = o.get("action")
        if action not in ACTIONS:
            out.append("option %d: unknown action %r" % (i, action))
        elif action in TICKET_ACTIONS and not re.fullmatch(r"[0-9]+", ref):
            out.append("option %d: %s is for a ticket, not %r" % (i, action, ref))
        elif action in GROUP_ACTIONS and not re.fullmatch(r"g[0-9]+", ref):
            out.append("option %d: %s is for a group, not %r" % (i, action, ref))
        p = _line_problem("option %d consequence" % i, o.get("consequence"))
        if p:
            out.append(p)
        if "note" in o:
            note = o["note"]
            if not isinstance(note, str):
                out.append("option %d note is not a string" % i)
            elif len(note) > NOTE_MAX:
                out.append("option %d note is longer than %d characters" % (i, NOTE_MAX))
    return out


def command(action, ref, page, note):
    """The shell command that answers page `page` (about `ref`) with this option. Quoting follows
    the ticket (#78) literally: ref and page are pool names (digits, g<digits>, stamped page names).
    Every command ends with ` --by main`: an answer names who gave it (#92)."""
    return _command(action, ref, page, note) + " --by main"


def _command(action, ref, page, note):
    q = shlex.quote
    if action == "revise":
        return "actl new --revise %s --from user --decision revise --reason %s --page %s" % (
            q(ref), q(note) if note else "'<your words>'", q(page))
    if action in ("retry", "cancel"):
        return "actl new --revise %s --from user --decision %s%s --page %s" % (
            ref, action, " --reason %s" % q(note) if note else "", page)
    if action == "approve":
        return "actl tickets approve %s --page %s --reason %s" % (q(ref), q(page), q(note) if note else "'<your words>'")
    if action == "group-ready":
        return "actl tickets ready %s%s --page %s" % (ref, " --note %s" % q(note) if note else "", page)
    if action == "group-cancel":
        return "actl tickets cancel %s --why %s --page %s" % (ref, q(note), page)
    if action == "rerun":
        return "actl tickets rerun %s --why %s --page %s" % (ref, q(note), page)
    if action == "release":
        return "actl tickets release %s --page %s" % (ref, page)
    if action == "ack":
        return "actl tickets ack %s" % page
    raise ValueError("unknown action %r" % (action,))


def lines(name, row):
    """The lines inbox prints after a page's text for its question; [] when the row has no valid
    question keys."""
    if not row.get("options") or problems(row.get("ref"), row):
        return []
    ref = str(row.get("ref"))
    out = ["    question: %s" % row["question"]]
    for i, o in enumerate(row["options"], 1):
        out.append("    %d. %s%s: %s" % (i, o["action"], " (recommended)" if i == 1 else "", o["consequence"]))
        out.append("       $ %s" % command(o["action"], ref, name, o.get("note") or ""))
    out.append("    recommendation: %s" % row["recommendation"])
    return out


MAIN = "main"     # a page's `audience` when it is the main session's to settle (core/pool.MAIN)


def default_options(kind, ref, subject=None):
    """The options a page about `ref` gets when its producer's set is structurally bad: a ticket's
    revise/retry/cancel, a group's group-ready/group-cancel (rerun/group-cancel on an env page,
    release/ack once it is landed), one ack for anything else. `subject` is the group row, if any."""
    ref = str(ref)
    if re.fullmatch(r"[0-9]+", ref):
        return [option("revise", "#%s is rewritten with your words and runs again" % ref),
                option("retry", "#%s runs again as it is" % ref),
                option("cancel", "#%s is cancelled; nothing of it lands" % ref)]
    if re.fullmatch(r"g[0-9]+", ref):
        if (subject or {}).get("state") == "landed":
            return [option("release", "the release of %s runs again" % ref),
                    option("ack", "nothing runs; %s stays landed as it is" % ref)]
        first = (option("rerun", "%s is verified again once the environment is fixed" % ref) if kind == "env"
                 else option("group-ready", "%s goes on with your note: to its fixer, or to the regression when its branch moved" % ref))
        return [first, option("group-cancel", "%s is cancelled with its unfinished tickets; its branch is kept" % ref)]
    return [option("ack", "nothing is run; the page is marked read")]


def _clipped(row):
    """`row`'s question keys with every line clipped to one line of LINE_MAX characters."""
    out = dict(row)
    for key in ("question", "recommendation"):
        if isinstance(out.get(key), str):
            out[key] = one_line(out[key])
    if isinstance(out.get("options"), list):
        out["options"] = [dict(o, consequence=one_line(o["consequence"]))
                          if isinstance(o, dict) and isinstance(o.get("consequence"), str) else o
                          for o in out["options"]]
    return out


def _option_ok(ref, o):
    return not problems(ref, {"question": "q", "recommendation": "r", "options": [o, option("ack", "x")]})


def fit(kind, ref, extra, subject=None):
    """(question keys, problem): what a page about `ref` stores of the question keys in `extra`.
    Long lines are clipped (no problem). A set still invalid after that keeps its valid options,
    gets default_options() added (up to 4, no action twice) and a default question or
    recommendation where it has no usable one; problem is then the first thing that was wrong,
    for the page's text. ({}, None) when `extra` has none of the keys."""
    if not any(k in extra for k in KEYS):
        return {}, None
    row = _clipped({k: extra[k] for k in KEYS if k in extra})
    first = problems(ref, row)
    if not first:
        return dict(row, options=[{"action": o["action"], "note": o.get("note", ""),
                                   "consequence": o["consequence"]} for o in row["options"]]), None
    kept = []
    for o in row.get("options") if isinstance(row.get("options"), list) else []:
        if not isinstance(o, dict):
            continue
        o = {"action": o.get("action"), "note": o.get("note", ""), "consequence": o.get("consequence")}
        if _option_ok(ref, o) and o["action"] not in [k["action"] for k in kept]:
            kept.append(o)
    if not (2 <= len(kept) <= 4 or (len(kept) == 1 and kept[0]["action"] == "ack")):
        defaults = default_options(kind, ref, subject)
        if len(defaults) == 1:
            kept = [o for o in kept if o["action"] == "ack"][:1] or defaults
        else:
            kept = (kept + [d for d in defaults if d["action"] not in [k["action"] for k in kept]])[:4]
    out = {"question": row.get("question"), "options": kept, "recommendation": row.get("recommendation")}
    if _line_problem("question", out["question"]):
        out["question"] = one_line("%s: what now?" % (("#" + str(ref)) if str(ref).isdigit() else ref))
    if _line_problem("recommendation", out["recommendation"]):
        out["recommendation"] = "the first option"
    if problems(ref, out):       # not reached with the defaults above; a bad set is never stored
        return {}, first[0]
    return out, first[0]


def _epoch(stamp):
    """Seconds since the epoch of a pool time stamp (YYYY-MM-DDTHH:MM:SSZ), or None."""
    try:
        return calendar.timegm(time.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def subject_finished(snap, p):
    """True when the ticket(s) or group named by `p['ref']` are all landed or cancelled
    (except a landed group whose release failed, which still needs a release decision). A question
    of the main session (asked_by main) is never finished: it waits for its answer."""
    ref = "" if p.get("ref") is None else str(p.get("ref"))
    if not ref or p.get("asked_by") == MAIN:
        return False
    row = snap.tickets.get(ref)
    if row is not None:
        return row.get("state") in ("landed", "cancelled")
    row = snap.groups.get(ref)
    if row is not None:
        return (row.get("state") in ("landed", "cancelled")
                and not (row.get("state") == "landed" and row.get("release") == "failed"))
    if "," in ref:
        ids = [s.strip() for s in ref.split(",") if s.strip()]
        return bool(ids) and all((snap.tickets.get(i) or {}).get("state") in ("landed", "cancelled") for i in ids)
    return False


def subject_waits(snap, ref):
    """What the ticket or group `ref` waits on a person for, as a list (empty when nothing), or
    None when `ref` names neither. A ticket: stuck, parked, approval (approval_pending), no group
    (ready with no open group). A group: stuck, paused, merge_wait, manual_wait, release failed."""
    ref = str(ref)
    t = snap.tickets.get(ref)
    if t is not None:
        out = ["stuck"] if t.get("state") == "stuck" else []
        if t.get("parked"):
            out.append("parked")
        if t.get("approval_pending"):
            out.append("approval")
        if (t.get("state") == "ready" and "group" in t
                and (snap.groups.get(t.get("group") or "") or {}).get("state") != "open"):
            out.append("no group")
        return out
    g = snap.groups.get(ref)
    if g is not None:
        out = ["stuck"] if g.get("state") == "stuck" else []
        out += [key for key in ("paused", "merge_wait", "manual_wait") if g.get(key)]
        if g.get("release") == "failed":
            out.append("release failed")
        return out
    return None


def _opened_after(snap, row):
    """The ids of the tickets opened from the request of opener page `row` (same request_id)
    after the page was written."""
    rid, at = row.get("request_id"), _epoch(row.get("at"))
    if not rid or at is None:
        return []
    return sorted((i for i, t in snap.tickets.items()
                   if t.get("request_id") == rid and (_epoch(t.get("created")) or 0) >= at),
                  key=lambda i: (len(i), i))


def answered(snap, name, row):
    """Why the unread decision page `name` (row `row`) is answered though nobody acked it, or None.
    An opener page (ref request): a ticket was opened from its request after it. A page about a
    ticket or group: it was written while its subject waited on a person (`subject_waits`, stamped
    when it was written) and the subject now waits on nothing; the note names the subject's last
    event since the page. A page for the main session, one without the stamp, or one whose subject
    still waits (a failed release, a manual check, a hard_block stop) is never answered this way, nor
    is a question of the main session (asked_by main)."""
    if (row.get("kind") != "decision" or row.get("acked") or row.get("audience") == MAIN
            or row.get("asked_by") == MAIN):
        return None
    ref = str(row.get("ref"))
    if ref == "request":
        opened = _opened_after(snap, row)
        return ("answered: %s opened from its request" % ", ".join("#" + i for i in opened)
                if opened else None)
    was, at = row.get("subject_waits"), _epoch(row.get("at"))
    if not was or not isinstance(was, list) or at is None or subject_waits(snap, ref) != []:
        return None
    subject = snap.tickets.get(ref) or snap.groups.get(ref) or {}
    since = [h for h in subject.get("history") or [] if (_epoch(h.get("at")) or 0) >= at]
    if not since:
        return None
    return "answered: %s moved on (was %s, now %s): %s" % (
        ("#" + ref) if ref in snap.tickets else ref, ", ".join(str(w) for w in was), subject.get("state"),
        since[-1].get("event"))


def answered_pages(snap):
    """[(name, note)] of every page answered() closes, by name."""
    out = []
    for name in sorted(snap.inbox):
        note = answered(snap, name, snap.inbox[name] or {})
        if note:
            out.append((name, note))
    return out


def request_settled(snap, name, row):
    """True when opener page `name` (ref request) needs no reminder (#84): a ticket or a created
    page records its request_id, or a newer page of the same request exists."""
    rid = row.get("request_id")
    if not rid:
        return False
    if any(t.get("request_id") == rid for t in snap.tickets.values()):
        return True
    latest = None
    for p_name, p_row in snap.inbox.items():
        if p_row.get("request_id") != rid:
            continue
        if p_row.get("kind") == "created":
            return True
        order = (_epoch(p_row.get("at")) or 0, p_name)
        if latest is None or order > latest:
            latest = order
    return latest is not None and latest[1] != name
