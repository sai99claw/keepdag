#!/usr/bin/env python3
"""ticket_creator : turn a request into tickets + DAG entries, or revise one ticket.

    python3 devloop/ticket_creator.py --request "what the user wants"      # from the main session
    python3 devloop/ticket_creator.py --request-file need.md
    python3 devloop/ticket_creator.py --revise 203 --from worker --reason "why the ticket is wrong"
    python3 devloop/ticket_creator.py --revise 203 --from user --decision revise|retry|cancel \
        --reason-file answer.txt --page <inbox page> --by NAME             # the user's answer
    ... --from main ...                     # the main session answering for the user (D-094): same
                                            # --decision effects, by defaults to main-session
    --decision anywhere else (another --from, or without --revise) is refused (exit 2).
    ... --via web                           # input typed into the dashboard: injection check first
    ... --by controller --origin '{"kind": "release", ...}'   # the controller's fix ticket: the JSON
                                            # object is written unchanged as 'origin' on every
                                            # opened ticket (not opener-editable); not an object -> 2

Opening: the creator prompt devloop/prompts/creator.md (its role card first), the reference
ticket devloop/prompts/ticket.example.json and the live part of the DAG go to the opener agent. Its hand-in is
validated here (fields, DAG references, no cycles, the soft cap devloop.max_tickets_per_request:
more tickets need a "split_reason", shown on the created page, #73, and every test file holding an
old value the acceptance changes listed in updates_tests or updates_tests_declined, or under a folder entry
there, a path ending in "/") and written to the pool in one
push; one retry with the validation errors if it is wrong. Every ticket and opener page of one
request records the same request_id. Anything that touches direction, business logic or
user experience the request does not settle comes back as one round of questions for the main session;
the answer (--request A --page <that page> --by NAME) starts the opener again with the request, every
round it asked and every answer.

Revising (run by ticket_issuer in its own process when a worker or verifier hands in kind
"revise", or by the main session / the user answering a page; its prompt is creator.md's role card
followed by the prompts/reviser.md template): the opener reads the ticket and the reason and
either fixes the ticket, keeps it (and says why), or asks the main session. What it decided is printed for the caller; revise() also fills an `outcome` dict for the issuer.

Cost: every opener run leaves its cost row in the pool. An opening run's row is split over the tickets
it opened (integer token fields value // N, the lowest id also gets the remainder; usd and seconds
value / N; each share carries split_over, the opened ids); a request whose runs opened no ticket keeps
the rows unsplit on the decision page it writes; a revising run appends one row to the revised ticket,
whatever its outcome. A merged or landed ticket is frozen: every
--revise of it is refused before anything starts (D-089).

Exit: 0 done · 1 the opener's hand-in stayed unusable (reported) · 3 a question for the user
(reported; the issuer that ran a worker's or verifier's revision leaves the ticket stuck) · 2 refused.

An abnormally large opener prompt (D-147: over devloop.prompt_max_bytes, or no command of the creator
chain can take it) starts no opener and is not retried: one decision page for the main session
(audience "main", core/promptsize.py), one stderr line, exit 1; revise()'s outcome then carries
"too_large" and the issuer leaves the ticket stuck (prompt) without a second page.
"""

import argparse
import copy
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import agents, cooldown, inflight, memory, osx, pages, phase, ticketlock, worktrees  # noqa: E402
from core import cases as casesmod  # noqa: E402
from core.gitx import Git  # noqa: E402
from core import chain as chainmod  # noqa: E402
from core import dag as dagmod  # noqa: E402
from core import dagedit  # noqa: E402
from core import merged as mergedmod  # noqa: E402
from core import promptsize  # noqa: E402
from core.config import Config, pool_for  # noqa: E402
from core.pool import (Snapshot, ack_in, close_pages, event, frozen_reason, leave_group,  # noqa: E402
                       new_group, page_in, set_group_state)

PROMPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")
TEXT_FIELDS = ("title", "objective", "outline", "test_plan", "notes")
EDITABLE = TEXT_FIELDS + ("acceptance", "needs_verifier", "verify", "complexity", "effort", "token_estimate",
                          "token_basis", "hard_block_approval", "updates_tests", "updates_tests_declined")


def editable(cfg):
    """Fields the opener may set: the fixed ones plus the project's required ones."""
    return EDITABLE + tuple(k for k in (cfg.required_fields or {}) if k not in EDITABLE)
VERIFY_MODES = ("tests", "manual")   # #45: "manual" = no verifier or red check; the user looks before landing
REVISE_TIMEOUT = 540          # the longest one revising opener run may take


def guarded(text, via):
    """Input from the main session passes as is. Web input is cleaned (control characters,
    our own markers, length) and wrapped behind the injection check in prompts/web-guard.md."""
    if via != "web":
        return text
    return agents.web_guarded(text)


def _report_and_ack(pool, page, by, why, kind, ref, text, **extra):
    """One write: the page, and the opener page `page` (ref request) it answers acked as action
    `request` with `why` (the request, cut to 2000 characters) by `by`."""
    if not page:
        return pool.report(kind, ref, text, **extra)

    def change(tx):
        name = page_in(tx, kind, ref, text, **extra)
        ack_in(tx, page, by, "request", why)
        return name
    return pool.update(change, "inbox: %s %s" % (kind, ref))


def ack(pool, page, by, ident=None, names=None, action="ack", why=""):
    """One write: --page acked by `by` with its answer (`action`, `why`); with `ident`, the other
    pages of that ticket among `names` (the inbox when the command started) acked as 'new --revise'."""
    if not page and ident is None:
        return

    def change(tx):
        ack_in(tx, page, by, action, why)
        if ident is not None:
            close_pages(tx, ident, "new --revise", names)
    pool.update(change, "inbox: answered %s" % (page or "#%s" % ident))


def rejected(pool, ref, text, via, cost=None, ack_page=None, ack_by=None, ack_why="", **extra):
    _report_and_ack(
        pool, ack_page, ack_by, ack_why, "decision", ref,
        "input from the %s was NOT acted on - it looked like a prompt injection: %s" % (via, text),
        cause="rejected",
        **pages.ask(
            "input from the %s was not acted on (it looked like a prompt injection): drop it?" % via,
            [pages.option("ack", "nothing was done; send it again without the flagged part if it was yours")],
            "acting on input judged an injection is never automatic"),
        **dict(extra, **({"cost": cost} if cost else {})))
    print("REJECTED: %s" % text)
    return 3


def chain():
    path = os.path.join(PROMPTS, "creator.md")
    try:
        with open(path) as fh:
            return fh.read()     # plain text: the creator prompt has no placeholders
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot read prompt %s" % path))


def role_card():
    """The creator prompt's first section, its role card (D-109): the revising opener's prompt
    (reviser.md, a template rendered on its own) starts with it too."""
    text = chain()
    cut = text.find("\n# ", 1)
    return text if cut < 0 else text[:cut + 1]


def example():
    try:
        with open(os.path.join(PROMPTS, "ticket.example.json")) as fh:
            return fh.read()
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot read the reference ticket"))


# ---------------------------------------------------------------- opening

PHASE_LINES = {   # D-114: the one line per phase the opener's prompt gets
    "explore": "explore: tickets run without a verifier, reviewer or regression and land once their group "
               "is merged; set `needs_verifier` to false, keep `acceptance` to a few short lines the "
               "worker's own tests check, and still write down the user's words as the request gives them.",
    "iterate": "iterate: the full loop (verifier and red check, reviewer for complex tickets, regression, "
               "fixer); fill every field as the rules above say.",
    "stable": "stable: the full loop as in iterate (its extra gates are not in force yet); fill every "
              "field as the rules above say.",
}


def phase_section(cfg, snap):
    return "## Project phase\n\n" + PHASE_LINES[phase.current(cfg, snap)]


def required_section(cfg):
    fields = cfg.required_fields or {}
    if not fields:
        return "## Fields this project requires\n\nNone beyond the reference ticket."
    return "## Fields this project requires\n\nEvery ticket must also have:\n\n" + "\n".join(
        "- `%s`: %s" % (k, v) for k, v in sorted(fields.items()))


def hard_block_section(cfg):
    head = "## Merge stop (hard_block)\n\n"
    entries = list(cfg.hard_paths) + list(cfg.hard_patterns)
    if not entries:
        return head + "This project has no hard_block."
    return (head + "A ticket whose own change touches one of these stops before merging and waits for the "
            "user's ruling. It is checked on the files the ticket branch changes (paths: the file is an "
            "entry or lies under one) and on every line the branch adds, in code, tests, comments and docs "
            "alike (patterns: regular expressions). Write tickets whose change avoids them. When a ticket "
            "must match one, say why in its `hard_block_approval` field (one sentence); a ticket whose "
            "outline, test_plan or acceptance matches a pattern without that field is refused. Name the "
            "words the implementer must avoid in `notes`, not in outline, test_plan or acceptance.\n\n"
            + "\n".join("- `%s`" % e for e in entries))


def last_full_seconds(cfg):
    """Seconds of the newest regression full run that recorded a number, or None."""
    found = []
    for f in glob.glob(os.path.join(cfg.runs_dir("regression"), "*", "full", "result.json")):
        try:
            found.append((os.path.getmtime(f), f))
        except OSError:
            pass
    for _, f in sorted(found, reverse=True):
        try:
            with open(f, encoding="utf-8") as fh:
                sec = json.load(fh).get("seconds")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(sec, (int, float)) and not isinstance(sec, bool) and sec == sec \
                and abs(sec) != float("inf"):
            return sec
    return None


def limits_section(cfg):
    sec = last_full_seconds(cfg)
    last = ("The project's last full run took %d seconds." % round(sec) if sec is not None
            else "No full run of this project is recorded yet.")
    return ("## Time limits\n\nOne agent call is limited to %d seconds (devloop.agent_timeout_seconds).\n\n%s"
            % (cfg.agent_timeout_seconds, last))


def _hard_block_problems(t, where, cfg):
    appr = t.get("hard_block_approval")
    if "hard_block_approval" in t and (not isinstance(appr, str) or not appr.strip()):
        return ["%s: \"hard_block_approval\" must be a sentence saying why the ticket needs the user's "
                "approval at merge, or left out" % where]
    if appr:
        return []
    texts = [("outline", t.get("outline")), ("test_plan", t.get("test_plan"))]
    acc = t.get("acceptance")
    if isinstance(acc, list):
        texts += [("acceptance[%d]" % k, a) for k, a in enumerate(acc)]
    out = []
    for field, text in texts:
        if not isinstance(text, str):
            continue
        for pat in cfg.hard_patterns:
            try:
                hit = re.search(pat, text)
            except re.error:
                continue
            if hit:
                out.append("%s: \"%s\" matches hard_block pattern `%s`: a change that does this stops "
                           "before merge for the user; avoid it, or say in \"hard_block_approval\" why "
                           "this ticket needs the user's approval at merge" % (where, field, pat))
    return out


def updates_tests_problems(value, where):
    """Problems with a ticket's `updates_tests` (issue #58), as sentences: a list of objects, each
    with a non-empty "path" (a test file, path::test id, or a folder ending in "/" that covers every
    test file under it, issue #91) and "acceptance" (the item of this ticket that redefines the
    behaviour the test asserts); "old" (the old value) and "command" (the command that regenerates
    a folder's files) are optional."""
    shape = ("%s: \"updates_tests\" must be a list of {\"path\": test file, path::id, or a folder ending in "
             "\"/\", \"acceptance\": the acceptance item that redefines the behaviour, \"old\": the old value it "
             "asserts, \"command\": the command that regenerates the folder's files}" % where)
    if not isinstance(value, list):
        return [shape]
    out = []
    for k, item in enumerate(value):
        if not isinstance(item, dict):
            out.append("%s; item %d is not an object" % (shape, k))
            continue
        for f in ("path", "acceptance"):
            if not isinstance(item.get(f), str) or not item.get(f).strip():
                out.append("%s: \"updates_tests\"[%d] needs a non-empty \"%s\"" % (where, k, f))
        if "old" in item and not isinstance(item.get("old"), str):
            out.append("%s: \"updates_tests\"[%d]: \"old\" must be text" % (where, k))
        if "command" in item and (not isinstance(item.get("command"), str) or not item.get("command").strip()):
            out.append("%s: \"updates_tests\"[%d]: \"command\" must be the command that regenerates the "
                       "folder's files" % (where, k))
    return out


def declined_problems(value, where):
    """Problems with a ticket's `updates_tests_declined`: a list of objects, each with a non-empty
    "path" (a test file that contains an old value the acceptance changes, or a folder ending in "/"
    that covers every test file under it) and "why" (why that test keeps passing unchanged)."""
    shape = ("%s: \"updates_tests_declined\" must be a list of {\"path\": test file or a folder ending in "
             "\"/\", \"why\": why it keeps "
             "passing with the change}" % where)
    if not isinstance(value, list):
        return [shape]
    out = []
    for k, item in enumerate(value):
        if not isinstance(item, dict):
            out.append("%s; item %d is not an object" % (shape, k))
            continue
        for f in ("path", "why"):
            if not isinstance(item.get(f), str) or not item.get(f).strip():
                out.append("%s: \"updates_tests_declined\"[%d] needs a non-empty \"%s\"" % (where, k, f))
    return out


def revised_changes(cfg, res):
    """The fields a kind 'revised' hand-in changes: editable ones only, and an `updates_tests` or
    `updates_tests_declined` of the wrong shape left out, so the ticket keeps its old one."""
    changes = {k: v for k, v in (res.get("ticket") or {}).items() if k in editable(cfg)}
    if "updates_tests" in changes and updates_tests_problems(changes["updates_tests"], "ticket"):
        changes.pop("updates_tests")
    if "updates_tests_declined" in changes and declined_problems(changes["updates_tests_declined"], "ticket"):
        changes.pop("updates_tests_declined")
    return changes


def not_applied(cfg, res):
    """The fields of a 'revised' hand-in a revision does not set (revised_changes leaves them out)."""
    return sorted(set(res.get("ticket") or {}) - set(revised_changes(cfg, res)))


def changed_text(cfg, res):
    """What a 'revised' hand-in really changed, whatever its note says (#102)."""
    left = not_applied(cfg, res)
    return "Changed: %s%s%s" % (
        ", ".join(sorted(revised_changes(cfg, res))) or "nothing",
        "\nNOT changed, whatever the note says: %s (a revision cannot set it, or its value has the wrong shape)"
        % ", ".join(left) if left else "",
        "\nThe verifier's cases were judged wrong; they are written again next round."
        if res.get("cases_wrong") else "")


# A quoted literal in an acceptance item: `x`, "x", “x”, ‘x’, 「x」 or 『x』.
QUOTED = re.compile(r'`([^`\n]+)`|"([^"\n]+)"|“([^”\n]+)”|‘([^’\n]+)’|「([^」\n]+)」|『([^』\n]+)』')
# Words right before a quoted literal that make it the old value: "instead of `a`", "replaces `a`",
# "no longer shows `a`", "removes `a`", "(was `a`)", 取代「a」, 不再出現「a」, 原本的「a」, 舊字「a」, 拿掉「a」.
OLD_BEFORE = re.compile(
    r"(?:\binstead\s+of|\brather\s+than|\bin\s+place\s+of|\breplac(?:e|es|ing)(?:\s+\S+){0,2}"
    r"|\bno\s+longer(?:\s+\S+){0,2}|\bremov(?:e|es|ing)(?:\s+\S+){0,2}"
    r"|\((?:was|old|formerly|previously):?|取代(?:掉)?|不再\w{0,4}|原本\w{0,3}|原來\w{0,3}|原為"
    r"|(?<!依)舊\w{0,3}[:：]?|拿掉|刪掉|刪除|移除)\s*$", re.IGNORECASE)
# Words between two quoted literals that make the first the old value: "`a` to `b`", "`a` -> `b`",
# 「a」改成「b」, 「a」換成「b」.
OLD_TO_NEW = re.compile(r"^\s*(?:(?:is\s+|gets\s+)?(?:renamed\s+|changed\s+)?(?:to|into)|->|→|=>|⇒"
                        r"|改成|改為|換成|變成|改名為|改叫|替換為)\s*$", re.IGNORECASE)
# Words right after a quoted literal that make it the old value: "`a` is replaced", 「a」被移除.
OLD_AFTER = re.compile(r"^\s*(?:(?:is|are|gets)\s+)?(?:replaced|renamed|removed|dropped)\b"
                       r"|^\s*被?(?:取代|移除|拿掉|刪除)", re.IGNORECASE)
OLD_VALUE_FILES = 20     # test files named per old value; the rest are counted


def old_values(t):
    """The old values a ticket changes, in order, without repeats: quoted literals of its acceptance
    items that the words around them mark as old (OLD_BEFORE, OLD_TO_NEW, OLD_AFTER), and the "old"
    of each `updates_tests` entry. A value shorter than three characters or without a letter or
    digit (an operator such as `||`) is left out: it would match half the tests."""
    out = []
    for text in t.get("acceptance") if isinstance(t.get("acceptance"), list) else []:
        if not isinstance(text, str):
            continue
        spans = list(QUOTED.finditer(text))
        for k, m in enumerate(spans):
            value = next(g for g in m.groups() if g is not None)
            before = text[spans[k - 1].end() if k else 0:m.start()][-40:]
            after = text[m.end():spans[k + 1].start() if k + 1 < len(spans) else len(text)]
            if (OLD_BEFORE.search(before) or OLD_AFTER.match(after)
                    or (k + 1 < len(spans) and OLD_TO_NEW.match(after))):
                out.append(value)
    for entry in t.get("updates_tests") if isinstance(t.get("updates_tests"), list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("old"), str):
            out.append(entry["old"])
    seen = set()
    return [v for v in out if len(v.strip()) >= 3 and re.search(r"\w", v) and not (v in seen or seen.add(v))]


def old_value_problems(t, where, cfg):
    """Every test file (core.cases.is_test_path with the project's test roots) of the project's
    tracked tree that contains an old value the ticket changes (old_values; git grep -F) must be
    in its "updates_tests" or "updates_tests_declined", by name or under a folder entry (a path
    ending in "/", core.cases.entry_covers): one sentence per old value naming the files that are
    in neither (at most OLD_VALUE_FILES, the rest counted)."""
    root = getattr(cfg, "root", None)
    values = old_values(t)
    if not root or not values:
        return []
    named = [e.get("path") for f in ("updates_tests", "updates_tests_declined")
             for e in (t.get(f) if isinstance(t.get(f), list) else []) if isinstance(e, dict) and e.get("path")]
    roots = casesmod.test_roots(cfg)
    repo = Git(root)
    out = []
    for value in values:
        res = repo.run("grep", "-z", "-l", "-F", "-e", value, check=False)
        if not res.ok:
            continue
        missing = sorted(p for p in res.out.split("\0")
                         if p and casesmod.is_test_path(p, roots)
                         and not any(casesmod.entry_covers(ref, p) for ref in named))
        if not missing:
            continue
        more = len(missing) - OLD_VALUE_FILES
        out.append(
            "%s: its acceptance changes %s (the old value), and these test files still contain it but are in "
            "neither \"updates_tests\" nor \"updates_tests_declined\": %s%s. List each test that asserts the old "
            "value in \"updates_tests\" (the worker updates it with the change), or put the file in "
            "\"updates_tests_declined\" as {\"path\": ..., \"why\": why it keeps passing}" % (
                where, json.dumps(value, ensure_ascii=False), ", ".join(missing[:OLD_VALUE_FILES]),
                " (and %d more not listed: git grep -lF the value under the test folders)" % more if more > 0 else ""))
    return out


def ticket_problems(t, where, cfg=None):
    """Problems with one ticket's own fields (not its key or DAG entry), as sentences: what check_new
    asks of every new ticket and apply_revised of a revised one."""
    out = []
    for f in ("title", "objective"):
        if not isinstance(t.get(f), str) or not t.get(f).strip():
            out.append("%s: \"%s\" is required" % (where, f))
    acc = t.get("acceptance")
    if not isinstance(acc, list) or not acc or not all(isinstance(a, str) and a.strip() for a in acc):
        out.append(where + ": \"acceptance\" must be a non-empty list of checkable sentences")
    est = t.get("token_estimate")
    if not isinstance(est, int) or isinstance(est, bool) or est <= 0:
        out.append(where + ": \"token_estimate\" must be a positive whole number of tokens")
    if not isinstance(t.get("needs_verifier"), bool):
        out.append(where + ": \"needs_verifier\" must be true or false")
    if t.get("verify", "tests") not in VERIFY_MODES:
        out.append(where + ": \"verify\" must be \"tests\" or \"manual\", or left out")
    elif t.get("verify") == "manual" and t.get("needs_verifier") is not False:
        out.append(where + ": \"verify\": \"manual\" has no verifier: set \"needs_verifier\" to false")
    if t.get("complexity") not in ("simple", "complex"):
        out.append(where + ": \"complexity\" must be \"simple\" or \"complex\"")
    if t.get("effort") is not None and t.get("effort") not in agents.EFFORTS:
        out.append(where + ": \"effort\" must be one of %s, or left out" % ", ".join(agents.EFFORTS))
    for f in sorted((cfg.required_fields if cfg else None) or {}):
        if not isinstance(t.get(f), str) or not t.get(f).strip():
            out.append("%s: \"%s\" is required by this project" % (where, f))
    if "updates_tests" in t:
        out.extend(updates_tests_problems(t.get("updates_tests"), where))
    if "updates_tests_declined" in t:
        out.extend(declined_problems(t.get("updates_tests_declined"), where))
    if cfg is not None:
        out.extend(_hard_block_problems(t, where, cfg))
    return out


def check_new(result, snap, cfg=None):
    """Problems with an opener hand-in of kind "tickets", as sentences."""
    out = []
    tickets = result.get("tickets")
    dag = result.get("dag") or {}
    if not isinstance(tickets, list) or not tickets:
        return ["\"tickets\" must be a non-empty list"]
    keys = []
    for i, t in enumerate(tickets):
        where = "tickets[%d]" % i
        if not isinstance(t, dict):
            out.append(where + " must be an object")
            continue
        key = str(t.get("key") or "")
        if not key or key in snap.tickets:
            out.append(where + ": \"key\" must be a new placeholder like \"new-1\"")
        keys.append(key)
        out.extend(ticket_problems(t, where, cfg))
        if cfg is not None:
            out.extend(old_value_problems(t, where, cfg))
        if key and key not in dag:
            out.append("dag has no entry for %s" % key)
    out.extend(cap_problems(result, cfg))
    if out:
        return out
    merged = dict(snap.dag)
    for key in keys:
        merged[key] = dag[key]
    return dagmod.problems(merged, known_tickets=list(snap.tickets) + keys) or group_problems(result, snap)


def cap_problems(result, cfg):
    """The soft cap on tickets per request (#73, devloop.max_tickets_per_request), as refusal
    sentences: a "split_reason" given must be a sentence; a hand-in opening more tickets than the cap
    must give one (why these tickets cannot be merged). No cap (null, or no cfg): only the shape."""
    reason = result.get("split_reason")
    if "split_reason" in result and (not isinstance(reason, str) or not reason.strip()):
        return ['"split_reason" must be a sentence saying why these tickets cannot be merged, or left out']
    cap = getattr(cfg, "max_tickets_per_request", None) if cfg is not None else None
    count = len(result.get("tickets") or [])
    if cap is None or count <= cap or reason:
        return []
    return ["the hand-in opens %d tickets, more than this project's cap of %d per request "
            "(devloop.max_tickets_per_request): merge the tickets that touch the same screen and can be "
            "verified together, or say in \"split_reason\" why they cannot be merged" % (count, cap)]


def cap_section(cfg):
    """The opener's prompt section on the soft cap (#73)."""
    head = "## Tickets per request\n\n"
    cap = cfg.max_tickets_per_request
    if cap is None:
        return head + ("This project sets no cap (devloop.max_tickets_per_request is null); the rules for a "
                       "ticket above still decide how many tickets a request needs.")
    return head + ("This project's cap is %d tickets per request (devloop.max_tickets_per_request). A hand-in "
                   "that opens more must carry \"split_reason\": one or two sentences on why these tickets "
                   "cannot be merged (each part lands on its own and is large on its own, or the DAG needs the "
                   "split). Without it the hand-in is refused. The created page shows the reason to the user."
                   % cap)


NEW_GROUP = re.compile(r"^new-g\d+$")


def placeholders(result):
    """The hand-in's new-group placeholders in the order they first appear in 'tickets'."""
    out = []
    for t in result["tickets"]:
        g = (result["dag"].get(str(t["key"])) or {}).get("group")
        if isinstance(g, str) and NEW_GROUP.match(g) and g not in out:
            out.append(g)
    return out


def chain_order(result):
    """D-144: the hand-in's new-group placeholders in the order they join the end of the chain: by
    the dependencies among their own tickets (a new group whose ticket depends on another new
    group's ticket comes after it), else in placeholders() order (a cycle among them keeps that
    order where it breaks; group_problems refuses it)."""
    news = placeholders(result)
    groups = {g: {"id": g, "state": "open", "created": "~%06d" % k, "members": []} for k, g in enumerate(news)}
    tickets, dag = {}, {}
    for t in result["tickets"]:
        key = str(t["key"])
        node = result["dag"].get(key) or {}
        if isinstance(node.get("group"), str) and node["group"] in groups:
            tickets[key] = {"id": key, "state": "ready", "group": node["group"]}
            dag[key] = {"depends_on": [str(d) for d in node.get("depends_on") or []]}
    return chainmod.order(Snapshot({"dag": {"tickets": dag}, "tickets": tickets, "groups": groups}))


def group_problems(result, snap):
    """The 'group' of every new ticket, as refusal sentences: an open group's id or a 'new-g<n>'
    placeholder, and no placement that makes the group order (core/chain.py, ordered by the DAG)
    a cycle. The check runs on a copy of the snapshot holding the pool's tickets plus the new
    tickets in their groups, the new groups at the end of the chain in chain_order(), each after the
    one before it by a group_after edge (D-144, as core/pool.new_group writes them): a ticket of an
    existing group that depends on a new group's ticket is a cycle."""
    dag = result["dag"]
    news = placeholders(result)
    groups = snap.groups

    out, valid = [], {}
    for t in result["tickets"]:
        key = str(t["key"])
        g = (dag.get(key) or {}).get("group")
        if not isinstance(g, str) or not g:
            out.append('%s: "group" must be an open group\'s id or a new group like "new-g1"' % key)
        elif g in news:
            valid[key] = g
        elif g not in groups:
            out.append("%s: group %s does not exist" % (key, g))
        elif not dagedit.takes_tickets(groups[g] or {}):
            out.append("%s: group %s is %s and takes no new tickets" % (key, g, groups[g].get("state")))
        else:
            valid[key] = g
    trial = Snapshot(copy.deepcopy(snap.raw))
    last = chainmod.tail(trial)
    for g in chain_order(result):
        trial.groups[g] = {"id": g, "state": "open", "created": "~%06d" % news.index(g)}
        if last is not None:
            trial.raw["dag"].setdefault("group_after", {})[g] = [last]
        last = g
    for g in set(valid.values()) - set(news):
        if dagedit.takes_fix_ticket(trial.groups[g]):
            set_group_state(trial.groups[g], "open")
    for t in result["tickets"]:
        key = str(t["key"])
        trial.dag[key] = {"depends_on": [str(d) for d in (dag.get(key) or {}).get("depends_on") or []]}
    before = chainmod.cycle(trial)
    for t in result["tickets"]:
        key = str(t["key"])
        g = valid.get(key)
        if g is None:
            continue
        trial.tickets[key] = {"id": key, "state": "ready", "group": g}
        found = chainmod.cycle(trial)
        if found and found != before:
            out.append("%s: group %s makes the group order a cycle: %s" % (key, g, " -> ".join(found)))
            del trial.tickets[key]
    return out


SPLIT_INTS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
              "subagent_input_tokens", "subagent_output_tokens", "subagent_cache_read_tokens",
              "subagent_cache_write_tokens")
SPLIT_FLOATS = ("usd", "seconds")


def split(row, ids):
    """One opener run's cost row as len(ids) shares, one per ticket it opened (in ascending id order):
    integer token fields give value // N each and the lowest id the remainder too, usd and seconds
    value / N, a null stays null, everything else is copied; every share carries split_over."""
    ids = sorted((str(i) for i in ids), key=dagmod._order_key)
    n = len(ids)
    shares = []
    for k in range(n):
        share = dict(row)
        for f in SPLIT_INTS:
            v = row.get(f)
            if isinstance(v, int) and not isinstance(v, bool):
                share[f] = v // n + (v % n if k == 0 else 0)
        for f in SPLIT_FLOATS:
            v = row.get(f)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                share[f] = v / n
        share["split_over"] = list(ids)
        shares.append(share)
    return shares


class Unseen(Exception):
    """write_new found tickets the hand-in's placement did not see (D-154); nothing was written.
    `ids` are those tickets."""

    def __init__(self, ids):
        super().__init__(", ".join("#" + i for i in ids))
        self.ids = ids


def unseen(snap, seen):
    """The tickets of `snap` not in `seen` and not landed or cancelled, in id order."""
    return sorted((k for k, t in snap.tickets.items()
                   if k not in seen and (t or {}).get("state") not in ("landed", "cancelled")),
                  key=dagmod._order_key)


def write_new(pool, result, request, fields=EDITABLE, by=None, cost=None, origin=None, request_id=None,
              seen=None):
    """Write the hand-in's tickets; returns (ids, refusals). The group check runs again on the
    data inside the write: a refusal (a named group stopped being open) writes nothing. With
    `request_id`, every ticket records it (#73: which tickets one request opened, for the usage
    numbers per request). With `seen` (the ticket ids the placement was decided on, D-154), a pool
    holding a live ticket outside it writes nothing and raises Unseen naming those tickets."""
    def change(tx):
        if seen is not None:
            fresh = unseen(tx.data, seen)
            if fresh:
                raise Unseen(fresh)
        refused = group_problems(result, tx.data)
        if refused:
            return [], refused
        ids, mapping = [], {}
        nxt = int(tx.data.next_ticket_id())
        for t in result["tickets"]:
            mapping[str(t["key"])] = str(nxt)
            nxt += 1
        dag = tx.data.dag
        for t in result["tickets"]:
            ident = mapping[str(t["key"])]
            row = {k: t[k] for k in fields if k in t}
            row.update({"id": ident, "state": "ready", "round": 0, "created": osx.now(),
                        "request": request[:4000], "feedback": [], "cases": None})
            if origin is not None:
                row["origin"] = origin
            if request_id is not None:
                row["request_id"] = request_id
            node = result["dag"][str(t["key"])]
            gid = node["group"]
            if not NEW_GROUP.match(gid):
                row["group"] = gid
                g = tx.data.groups[gid]
                if dagedit.takes_fix_ticket(g):
                    dagedit.reopen(g, ident, by="opener")
                    close_pages(tx, gid, "opener")
                g["members"] = list(g.get("members") or []) + [ident]
                event(g, "member #%s added by the opener" % ident)
                tx.put_group(g)
            event(row, "opened", **({"by": by} if by else {}))
            tx.put_ticket(row)
            dag[ident] = {"depends_on": [mapping.get(str(d), str(d)) for d in node.get("depends_on") or []]}
            ids.append(ident)
        if cost:
            shares = [split(r, ids) for r in cost]
            for k, ident in enumerate(sorted(ids, key=dagmod._order_key)):
                row = tx.data.tickets[ident]
                row["cost"] = list(row.get("cost") or []) + [s[k] for s in shares]
                tx.put_ticket(row)
        for node in dag.values():
            if isinstance(node, dict):
                node.pop("verify", None)
                node.pop("why_alone", None)
        tx.put_dag(dict(tx.data.raw["dag"], tickets=dag))
        for ph in chain_order(result):
            members = [mapping[str(t["key"])] for t in result["tickets"]
                       if result["dag"][str(t["key"])]["group"] == ph]
            new_group(tx, members, "opened by the opener for " + ", ".join("#" + i for i in members))
        return ids, []
    return pool.update(change, "tickets: open from a request")


def opener_live(cfg, title=None, revise=None, via="main"):
    """Put this process's opener record (core/inflight.py); returns its name for inflight.drop."""
    name = "opener-%d" % os.getpid()
    creator = cfg.agent("creator")
    if revise is not None:
        creator = agents.with_effort(creator, cfg.revise_effort)
    inflight.put(cfg, name, {
        "kind": "opener", "stamp": osx.stamp(), "title": title, "revise": revise, "via": via,
        "model": agents.model_of(creator), "effort": agents.effort_of(creator), "result": None})
    return name


def new_request_id():
    """The id of one request (#73): its tickets and the opener's pages for it record it, so its cost
    can be summed per request (board_data.usage_breakdown)."""
    return "r-%s-%d" % (osx.now().replace("-", "").replace(":", ""), os.getpid())


def earlier_rounds(row):
    """The rounds before an answer to the opener's question page `row`: [{"via", "text", "question"}], what the
    user wrote and what the opener asked back. A page written before D-165 kept only the request's start."""
    if row.get("cause") != "question":
        return []
    return row.get("rounds") or [{"via": "web", "text": row.get("request") or "", "question": row.get("text") or ""}]


def request_section(rounds, request, via):
    """The request as the user wrote it, then every question round with its answer; each text the user
    wrote passes the web check on its own."""
    said = [(r["text"], r["via"]) for r in rounds] + [(request, via)]
    out = ["## The request\n\n%s" % guarded(*said[0])]
    for n, r in enumerate(rounds, 1):
        out.append("## What you asked, round %d\n\n%s" % (n, r["question"]))
        out.append("## The user's answer to round %d\n\n%s" % (n, guarded(*said[n])))
    return "\n\n".join(out)


def request_record(rounds, request):
    """What the opened tickets record as their request: the user's texts, the first request first."""
    return "\n\n".join([r["text"] for r in rounds] + [request])


def open_tickets(cfg, pool, request, via="main", by=None, origin=None, page=None):
    rounds = []
    if page:
        row = pool.snapshot().inbox.get(page)
        if row is None or row.get("kind") != "decision" or str(row.get("ref")) != "request":
            print("ticket_creator: --page %s is not a decision page for request" % page, file=sys.stderr)
            return 2
        rounds = earlier_rounds(row)
    name = opener_live(cfg, title=inflight.title_of(request_record(rounds, request)), via=via)
    try:
        return _open_tickets(cfg, pool, request, via, by, origin, page=page, rounds=rounds)
    finally:
        inflight.drop(cfg, name)


def groups_section(snap):
    """The chain the opener chooses a group from: every group not landed or cancelled, in chain order."""
    lines = ["## Groups", "", "The chain of groups, in order: one straight chain that only dependencies decide "
             "(ticket dependencies and group_after edges); a new group goes at the end."]
    gids = chainmod.order(snap)
    for gid in gids:
        g = snap.groups[gid]
        state = g.get("state")
        head = ("- %s (open, takes new tickets): " % gid if state == "open"
                else "- %s (stuck: its fixer handed in a decision; takes a new ticket that fixes on its "
                     "branch what the fixer may not, such as a wrong test a member added): " % gid
                if dagedit.takes_fix_ticket(g)
                else "- %s (%s, takes no new tickets): " % (gid, state))
        members = []
        for m in g.get("members") or []:
            t = snap.tickets.get(str(m)) or {}
            members.append("#%s [%s] %s" % (m, t.get("state"), t.get("title")))
        lines.append(head + "; ".join(members))
    if not gids:
        lines.append("- none: every ticket goes into a new group")
    return "\n".join(lines)


def live_dag(snap):
    """The part of the DAG the opener sees: tickets not landed or cancelled and their direct dependencies."""
    keep = {k for k in snap.dag
            if (snap.tickets.get(k) or {}).get("state") not in ("landed", "cancelled")}
    for k in list(keep):
        keep.update(d for d in dagmod.deps(snap.dag, k) if d in snap.dag)
    return {k: snap.dag[k] for k in snap.dag if k in keep}


def open_sections(cfg, snap, request, via, rounds=()):
    """The opener's prompt built from `snap`: the pool parts are read again for each attempt."""
    grouped = {str(m) for gid in chainmod.order(snap) for m in snap.groups[gid].get("members") or []}
    summary = [{"id": k, "title": v.get("title"), "state": v.get("state")}
               for k, v in sorted(snap.tickets.items(), key=lambda kv: dagmod._order_key(kv[0]))
               if v.get("state") not in ("landed", "cancelled") and k not in grouped]
    return "\n\n".join([
        chain(),
        "## What earlier openers learned\n\n%s\n\nProject memory (design reasons and invariants): %s" % (
            agents.MEMORY_MARK,
            memory.project_path(cfg)),
        agents.SEARCH_LINE,
        "## Reference ticket\n\n```json\n%s\n```" % example(),
        phase_section(cfg, snap),
        required_section(cfg),
        hard_block_section(cfg),
        limits_section(cfg),
        cap_section(cfg),
        "## Tickets still open\n\nThose in no group; a grouped ticket is listed under Groups.\n\n```json\n%s\n```"
        % json.dumps(summary, indent=2, ensure_ascii=False),
        "## Current DAG\n\n```json\n%s\n```" % json.dumps(live_dag(snap), indent=2, ensure_ascii=False),
        groups_section(snap),
        request_section(rounds, request, via),
    ])


PLACEMENT_RUNS = 3   # D-154: placement runs at most, after the opener's hand-in met tickets it did not see


def dag_rules():
    """The creator prompt's "# Rules for the DAG" section."""
    text = chain()
    start = text.index("# Rules for the DAG")
    cut = text.find("\n# ", start)
    return text[start:] if cut < 0 else text[start:cut + 1]


def placement_prompt(snap, result, fresh, result_path):
    """The prompt of one placement run (D-154): the hand-in, the groups and DAG as they are now, and
    the tickets written since the hand-in's placement was decided; only 'group' and 'depends_on' of
    the hand-in's own tickets are decided again."""
    appeared = [{"id": i, "title": t.get("title"), "objective": t.get("objective"), "outline": t.get("outline"),
                 "group": t.get("group")} for i in fresh for t in [snap.tickets.get(i) or {}]]
    return "\n\n".join([
        role_card().rstrip(),
        dag_rules().rstrip(),
        "# Placement\n\nYou already handed in the tickets below. Before they were written, other openers "
        "wrote the tickets under \"Tickets written since\". Decide again only each of your tickets' "
        "\"group\" and \"depends_on\" under the rules for the DAG above, seeing those tickets: whether one "
        "of yours carries a parallel risk with one of them, or depends on it, and which group fits now. "
        "The ticket content is fixed: do not change it, and do not add or drop tickets.",
        "## Your hand-in\n\n```json\n%s\n```" % json.dumps(
            {"tickets": result["tickets"], "dag": result["dag"]}, indent=2, ensure_ascii=False),
        "## Tickets written since\n\n```json\n%s\n```" % json.dumps(appeared, indent=2, ensure_ascii=False),
        "## Current DAG\n\n```json\n%s\n```" % json.dumps(live_dag(snap), indent=2, ensure_ascii=False),
        groups_section(snap),
        "## Your hand-in now\n\nWrite one JSON object, with an entry for every key of your hand-in:\n\n"
        "```json\n{\"kind\": \"placement\", \"dag\": {\"new-1\": {\"depends_on\": [], \"group\": \"g1\"}}}\n```\n\n"
        "Write it to: %s\n" % result_path,
    ])


def place(cfg, pool, result, seen, rows, run_dir):
    """One placement run (D-154) for `result`, whose placement was decided seeing the tickets
    `seen`. Returns (result, seen): the hand-in with the run's 'group' and 'depends_on', and the
    tickets the run saw; a run that hands in no usable placement leaves both as they were. The
    run's cost row goes on `rows`."""
    snap = pool.snapshot()
    fresh = unseen(snap, seen)
    prompt = placement_prompt(snap, result, fresh, os.path.join(run_dir, "result.json"))
    hand = agents.start(cfg, "creator", prompt, cfg.root, run_dir, cfg.agent_timeout_seconds,
                        rules=phase.rules(cfg, snap)).finish()
    if hand.cost:
        rows.append(hand.cost)
    dag = (hand.result or {}).get("dag")
    if hand.problem() or hand.kind != "placement" or not isinstance(dag, dict):
        return result, seen
    placed = dict(result, dag={})
    for t in result["tickets"]:
        key = str(t["key"])
        node = dag.get(key)
        placed["dag"][key] = ({"depends_on": node.get("depends_on") or [], "group": node.get("group")}
                              if isinstance(node, dict) else result["dag"][key])
    if check_new(placed, snap, cfg):
        return result, seen
    return placed, set(snap.tickets)


def write_placed(cfg, pool, result, seen, stamp, request, by, rows, origin, rid):
    """write_new for the opener's hand-in (D-154): when the pool holds tickets the placement did not
    see, a placement run decides the hand-in's groups and dependencies again and the write is tried
    again, at most PLACEMENT_RUNS times; after that the last placement is written as it is. Returns
    (ids, refusals, stale): stale names the tickets the written placement did not see."""
    for n in range(1, PLACEMENT_RUNS + 2):
        try:
            ids, errors = write_new(pool, result, request, editable(cfg), by=by, cost=rows, origin=origin,
                                    request_id=rid, seen=seen)
            return ids, errors, []
        except Unseen as exc:
            stale = exc.ids
            if n <= PLACEMENT_RUNS:
                result, seen = place(cfg, pool, result, seen, rows,
                                     cfg.runs_dir("creator", "%s-p%d" % (stamp, n)))
    ids, errors = write_new(pool, result, request, editable(cfg), by=by, cost=rows, origin=origin, request_id=rid)
    return ids, errors, stale


def _open_tickets(cfg, pool, request, via, by, origin=None, page=None, rounds=()):
    errors, rows = [], []
    rid = new_request_id()
    for attempt in (1, 2):
        stamp = "%s-%d" % (osx.now().replace(":", ""), os.getpid())   # two openers may start in one second
        run_dir = cfg.runs_dir("creator", "%s-a%d" % (stamp, attempt))
        snap = pool.snapshot()
        base = open_sections(cfg, snap, request, via, rounds)
        prompt = base + ("\n\n## Your previous hand-in was rejected\n\n- " + "\n- ".join(errors)
                         if errors else "")
        prompt += "\n\nWrite your hand-in as JSON to: %s\n" % os.path.join(run_dir, "result.json")
        pend = agents.start(cfg, "creator", prompt, cfg.root, run_dir, cfg.agent_timeout_seconds,
                            rules=phase.rules(cfg, snap))
        hand = pend.finish()
        if hand.cost:
            rows.append(hand.cost)
        if hand.too_large is not None:      # D-147: no opener ran; no second attempt
            return opener_too_large(pool, "request", hand.too_large, "the request", rows,
                                    ack_page=page, ack_by=by, ack_why=request[:2000], request=request[:2000],
                                    request_id=rid)
        login = None
        if (hand.cost or {}).get("outcome") == "needs login":
            program = hand.cost["command"]
            login = (program, (cooldown.records().get(program) or {}).get("text")
                     or agents.login_line(agents.cli_error(hand.log)[0]))
        elif hand.cooling and hand.cooling.get("state") == "needs_login":
            login = (hand.cooling["command"], hand.cooling["text"])
        if login:
            program, said = login
            text = ("the opener could not run: %s needs a new login; nothing was opened:\n%s\nlog in again, "
                    "run `actl tickets login-ok %s`, then send the request again with `actl new --request`"
                    % (program, said, program))
            _report_and_ack(pool, page, by, request[:2000], "decision", "request", text, cause="login",
                            request=request[:2000], request_id=rid,
                            cost=[hand.cost] if hand.cost else [], **pages.ask(
                                "the opener needs a new login: send the request again after logging in?",
                                [pages.option("ack", "nothing was opened; log in again, run `actl tickets login-ok %s`, "
                                                     "then send the request again with `actl new --request`" % program)],
                                "the opener could not run because %s needs a new login" % program))
            print(text)
            return 1
        credit = None
        if (hand.cost or {}).get("outcome") == "no credit":
            name = cooldown.credit_key(pend.chain_argv or hand.argv)
            credit = (name, (cooldown.records().get(name) or {}).get("text")
                      or agents.credit_line(agents.cli_error(hand.log)[0]))
        elif hand.cooling and hand.cooling.get("state") == "no_credit":
            credit = (hand.cooling["command"], hand.cooling["text"])
        if credit:
            name, said = credit
            word = cooldown.quoted(name)
            text = ("the opener could not run: %s has no credit; nothing was opened:\n%s\nadd credit, run "
                    "`actl tickets login-ok %s`, then send the request again with `actl new --request`"
                    % (name, said, word))
            _report_and_ack(pool, page, by, request[:2000], "decision", "request", text, cause="credit",
                            request=request[:2000], request_id=rid,
                            cost=[hand.cost] if hand.cost else [], **pages.ask(
                                "the opener has no credit: send the request again after adding credit?",
                                [pages.option("ack", "nothing was opened; add credit for %s, run `actl tickets "
                                                     "login-ok %s`, then send the request again with `actl new "
                                                     "--request`" % (name, word))],
                                "the opener could not run because %s has no credit" % name))
            print(text)
            return 1
        if hand.cooling or(hand.cost or {}).get("outcome") == "out of quota":
            if hand.cooling:      # nothing ran: the opener's commands are cooling machine-wide
                excerpt, reset = hand.cooling["text"], hand.cooling["until"]
            else:
                seen, at = agents.cli_error(hand.log)
                excerpt = agents._excerpt(seen)
                reset = agents.earliest_reset(pend.full_chain, hand.argv,
                                              agents.reset_of(*agents.without_credit((seen, at))),
                                              time.time())
            if reset is not None:
                when = ("the limit resets at %s: send the request again after that time with "
                        "`actl new --request`" % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(reset)))
            else:
                when = ("the reset time could not be read from the message: send the request again "
                        "once the limit has reset, with `actl new --request`")
            text = "the opener is out of quota; nothing was opened:\n%s\n%s" % (excerpt, when)
            _report_and_ack(pool, page, by, request[:2000], "decision", "request", text, cause="quota",
                            request=request[:2000], request_id=rid, cost=rows, **pages.ask(
                                "the opener is out of quota: send the request again after the limit resets?",
                                [pages.option("ack", "nothing was opened; send the request again with `actl new --request` after the limit resets")],
                                "the opener ran once and was out of quota; the text above says when it resets"))
            print(text)
            return 1
        memory.collect(pool, hand, "request (opener)")
        if hand.problem():
            errors = [hand.problem()]
            continue
        if hand.kind == "rejected":
            return rejected(pool, "request", hand.result.get("text"), via, cost=rows,
                            ack_page=page, ack_by=by, ack_why=request[:2000], request_id=rid)
        if hand.kind == "question":
            name = _report_and_ack(pool, page, by, request[:2000], "decision", "request", "the opener needs your decision before opening "
                            "tickets:\n%s" % hand.result.get("text"), cause="question",
                            request=request[:2000], request_id=rid, cost=rows,
                            rounds=list(rounds) + [{"via": via, "text": request,
                                                    "question": hand.result.get("text") or ""}])
            print(hand.result.get("text"))
            print("\nanswer: actl new --request \"<the answer>\" --page %s --by NAME" % name)
            return 3
        if hand.kind != "tickets":
            errors = ["\"kind\" must be \"tickets\", \"question\" or \"rejected\""]
            continue
        errors = check_new(hand.result, pool.snapshot(), cfg)
        if errors:
            continue
        ids, errors, stale = write_placed(cfg, pool, hand.result, set(snap.tickets), "%s-a%d" % (stamp, attempt),
                                          request_record(rounds, request), by, rows, origin, rid)
        if errors:
            continue
        now = pool.snapshot().tickets
        split_reason = hand.result.get("split_reason")
        _report_and_ack(pool, page, by, request[:2000], "created", ",".join(ids), "opened " + "; ".join(
            "#%s %s" % (i, now[i].get("title")) for i in ids) + "".join(
                "\n#%s stops before merge for your approval (hard_block): %s" % (i, appr)
                for i in ids if (appr := now[i].get("hard_block_approval"))) + (
                "\nwhy %d tickets and not fewer (split_reason): %s" % (len(ids), split_reason)
                if split_reason else "") + (
                "\nthe placement may be stale: %s appeared after the last of %d placement runs; check the "
                "groups and dependencies with `actl dag`" % (", ".join("#" + i for i in stale), PLACEMENT_RUNS)
                if stale else ""),
                        request_id=rid, **({"split_reason": split_reason} if split_reason else {}))
        print("opened: " + " ".join("#" + i for i in ids))
        return 0
    _report_and_ack(pool, page, by, request[:2000], "decision", "request", "the opener could not produce valid tickets:\n- %s" % (
        "\n- ".join(errors)), cause="invalid", request=request[:2000], request_id=rid, cost=rows, **pages.ask(
            "the opener could not produce valid tickets: send the request again?",
            [pages.option("ack", "nothing was opened; send the request again with `actl new --request` after reading the errors")],
            "nothing was written to the pool, and the errors above say what was missing"))
    return 1


def opener_too_large(pool, ref, too_large, where, cost, kind="other", ack_page=None, ack_by=None, ack_why="",
                     **extra):
    """D-147: the opener's prompt (opening or revising) is abnormally large or no command of its chain
    can take it: no opener ran and nothing is retried; one decision page for the main session
    (audience "main", core/promptsize.py's text, the run's cost row if any) and one stderr line.
    Returns 1."""
    role = "the opener" if ref == "request" else "the revising opener"
    _report_and_ack(pool, ack_page, ack_by, ack_why, "decision", ref, promptsize.page_text(
        too_large, role, where, "No opener ran and nothing was %s; it is not retried by itself." % (
            "opened" if ref == "request" else "changed")), audience="main", cause="prompt", cost=cost,
        **dict(extra, **promptsize.ask(ref, too_large, role, kind, where)))
    print("ticket_creator: %s" % promptsize.headline(too_large, role, where), file=sys.stderr)
    return 1


# ---------------------------------------------------------------- revising

def with_dag(body, ident, part, why):
    """A pool change running `body(tx)` and then the opener's 'dag' part on the ticket as body left it.
    With a part, the whole change runs on a dagedit.Dry first: a refusal raises dagedit.Refused and
    nothing is written."""
    def run(tx):
        body(tx)
        if part is not None:
            dagedit.replace(tx, ident, "opener", why or "revised by the opener", part)

    def change(tx):
        if part is not None:
            run(dagedit.Dry(tx.data))
        run(tx)
    return change


def revision_problems(cfg, row, changes):
    """The ticket_problems that `changes` would add to ticket `row` (U9): a revision may not break
    a check a new ticket passes; what an older ticket already lacked is not held against it."""
    before = set(ticket_problems(row, "ticket", cfg))
    return [p for p in ticket_problems(dict(row, **changes), "ticket", cfg) if p not in before]


def user_reset(pool, ident, state, note, changes=None, cases_wrong=False, by=None, dag=None, cfg=None):
    """The user decided: the ticket goes back to ready (round 0) or is cancelled. `dag` is the
    opener's 'dag' part (with_dag); a refusal raises dagedit.Refused, nothing written. Opener
    `changes` that would break a new ticket's check (revision_problems, with `cfg`) are refused too."""
    def body(tx):
        row = tx.ticket(ident)
        frozen = mergedmod.refusal(pool.root, ident, row, state)
        if frozen:
            raise osx.OSFailure(frozen)
        if row.get("state") == "running":
            raise osx.OSFailure("#%s is %s; it cannot be changed now" % (ident, row.get("state")))
        broken = revision_problems(cfg, row, changes) if changes else []
        if broken:
            raise dagedit.Refused("the revision would leave #%s invalid: %s" % (ident, "; ".join(broken)))
        row.update(changes or {})
        if cases_wrong:
            row["cases"] = None
        row["state"] = state
        if state == "ready":
            row["round"], row["stuck"], row["run"] = 0, None, None
            row.pop("parked", None)    # the user's decision: the controller does not hold it back
            if isinstance(dag, dict) and dag.get("group"):
                leave_group(tx, row)             # the opener's 'dag' part places it below
            else:
                dagedit.back_to_ready(tx, row, note)   # issue #55: a group, or the 'place it' event
        if "approval_pending" in row:
            row["approval_pending"] = False   # a user decision ends a pending approval
        event(row, "user decision: %s" % state, note=note[:500], fields=sorted(changes or {}),
              **({"by": by} if by else {}))
        tx.put_ticket(row)
    pool.update(with_dag(body, ident, dag, note), "#%s: %s (user decision)" % (ident, state))


def decide(cfg, pool, ident, decision, text, via, page, by=None):
    """A user's answer to a page about one ticket: revise | retry | cancel."""
    before = set(pool.snapshot().inbox)
    def record(tx):
        row = tx.ticket(ident)
        if row.get("state") == "running":
            raise osx.OSFailure("#%s is running; it cannot be changed now" % ident)
        detail = {"decision": decision, "text": (text or "")[:2000], "by": by or "user"}
        if page:
            detail["page"] = page
        event(row, "user answer", **detail)
        tx.put_ticket(row)
    pool.update(record, "#%s: user answer (%s)" % (ident, decision))
    if decision == "cancel":
        user_reset(pool, ident, "cancelled", text or "cancelled by the user", by=by)
        ack(pool, page, by, ident, before, decision, (text or "")[:2000])
        print("CANCELLED #%s" % ident)
        return 0
    if decision == "retry":
        user_reset(pool, ident, "ready", text or "try again unchanged", by=by)
        ack(pool, page, by, ident, before, decision, (text or "")[:2000])
        print("READY AGAIN #%s" % ident)
        dagedit.print_place_hint(pool.snapshot(), ident)
        return 0
    rc = revise(cfg, pool, ident, "user", text, via=via, by=by)
    if rc in (0, 3):
        ack(pool, page, by, ident, before, decision, (text or "")[:2000])
    return rc


def apply_revised(cfg, pool, ident, source, res, run_name, applied_by=None):
    """Write the opener's kind 'revised' hand-in `res` into the pool; returns the fields it changed.
    `run_name` is the revise-* directory the hand-in came from (it is the event's run field).
    A 'dag' part is applied in the same write (with_dag); its refusal raises dagedit.Refused, and so
    does a ticket whose code already sits in its target (core.merged.refusal) or a revision that
    breaks a new ticket's check (revision_problems): nothing is written."""
    changes = revised_changes(cfg, res)

    def body(tx):
        row = tx.ticket(ident)
        frozen = frozen_reason(ident, row.get("state"))
        if frozen:
            raise osx.OSFailure(frozen)
        merged = mergedmod.refusal(cfg.root, ident, row, "ready")   # U9: its code is in its target already
        if merged:
            raise dagedit.Refused(merged)
        broken = revision_problems(cfg, row, changes)
        if broken:
            raise dagedit.Refused("the revision would leave #%s invalid: %s" % (ident, "; ".join(broken)))
        row.update(changes)
        if res.get("cases_wrong"):
            row["cases"] = None
        if "approval_pending" in row:
            row["approval_pending"] = False   # a revision ends a pending approval
        extra = {"applied_by": applied_by} if applied_by else {}
        event(row, "revised", source=source, fields=sorted(changes),
              cases_wrong=bool(res.get("cases_wrong")), run=run_name, **extra)
        tx.put_ticket(row)
    pool.update(with_dag(body, ident, res.get("dag"), res.get("note")), "#%s: revised (%s)" % (ident, source))
    return changes


DROPPED_CASES = "refs/devloop/dropped/t%s-cases-thrown"   # % ticket id; '-<n>' added per drop


def drop_cases(cfg, ident):
    """The ticket's cases were thrown out (cases_wrong): its verifier clone <worktrees>/t<N>-cases
    and its branch t/<N>-cases go, so the next verifier writes the cases again from the target.
    The branch's head (with what the clone had committed) is kept first under
    refs/devloop/dropped/t<N>-cases-thrown-<n>. Returns the ref, or None when there was no branch.
    Call it only while no verifier of the ticket runs: the issuer does for a running ticket."""
    repo = Git(cfg.root)
    branch = "t/%s-cases" % ident
    path = os.path.join(cfg.worktree_root, "t%s-cases" % ident)
    try:
        worktrees.fetch_back(repo, path, branch)
    except Exception as exc:   # the clone's commits are lost, the branch head is still kept
        print("ticket_creator: could not fetch %s back from %s: %s" % (branch, path, exc), file=sys.stderr)
    sha = repo.sha("refs/heads/" + branch)
    ref = None
    if sha:
        for n in range(1, 1000):
            name = "%s-%d" % (DROPPED_CASES % ident, n)
            if repo.run("update-ref", name, sha, "", check=False).ok:
                ref = name
                break
    worktrees.remove_tree(repo, path)
    if sha and ref:
        repo.run("branch", "-D", branch, check=False)
    return ref


def drop_unless_issued(cfg, pool, ident):
    """drop_cases after a 'revised' event with cases_wrong, unless an issuer owns the ticket: a
    running ticket's issuer (this process, when it ran the revision) drops them once its agents
    stopped, and a live issuer of a ticket that is not running (its lock held: one exiting, or one
    just started) drops them at its next round start (cases_thrown_out). F-03: the state is read
    and the cases dropped while this process holds the ticket's lock, so no issuer starts between."""
    if (pool.snapshot().tickets.get(str(ident)) or {}).get("state") == "running":
        return None
    lock = ticketlock.take(cfg, ident)
    if lock is None:
        return None
    try:
        if (pool.snapshot().tickets.get(str(ident)) or {}).get("state") == "running":
            return None
        return drop_cases(cfg, ident)
    finally:
        os.close(lock)


# A file's mtime comes from a coarser clock than time.time() (a kernel tick; whole seconds on some
# file systems), so a hand-in written just after `since` can carry an earlier mtime.
MTIME_SLACK = 2


def apply_unapplied(cfg, pool, ident, since):
    """Write into the pool every kind 'revised' hand-in under runs/<ident>/revise-* that the opener
    wrote at or after `since` and that no 'revised' event names yet. This recovers a revision whose
    ticket_creator.py was stopped (with the worker that ran it) after the opener handed in.
    A user revision, an older, unreadable or other-kind hand-in is skipped. Returns the names applied."""
    base = os.path.join(cfg.worktree_root, "runs", str(ident))
    try:
        names = sorted(n for n in os.listdir(base) if n.startswith("revise-"))
    except OSError:
        return []
    applied = []
    for name in names:
        d = os.path.join(base, name)
        try:
            meta = osx.read_json(os.path.join(d, "revise.json"))
            res = osx.read_json(os.path.join(d, "result.json"))
            mtime = os.path.getmtime(os.path.join(d, "result.json"))
        except (OSError, ValueError, osx.OSFailure):
            continue
        if not isinstance(meta, dict) or not isinstance(res, dict):
            continue
        source = meta.get("source")
        if not source or source == "user" or mtime < since - MTIME_SLACK or res.get("kind") != "revised":
            continue
        history = pool.snapshot().ticket(ident).get("history") or []
        if any(e.get("event") == "revised" and e.get("run") == name for e in history):
            continue
        try:
            apply_revised(cfg, pool, ident, source, res, name, applied_by="issuer")
        except dagedit.Refused:
            continue
        applied.append(name)
    return applied


def dag_part(snap, ident):
    """The reviser.md paragraph for a user or main revision: the ticket's state, group and depends_on,
    and the hand-in's optional 'dag' key."""
    t = snap.ticket(ident)
    return (
        "State: %s; group: %s; depends_on: %s.\n\n"
        "A \"revised\" hand-in may also carry \"dag\": {\"depends_on\": [\"<id>\", ...], \"group\": "
        "\"<an open group id>\" or \"new\"}, each key optional: depends_on replaces the whole list, an absent "
        "key leaves that part as it is. It is applied after the ticket goes back to ready, with the checks "
        "of `actl dag` (ready ticket, known ids, no cycle in the ticket DAG or the group order, an open "
        "group); a dependency the ticket text mentions (#M) may be dropped here: you judge it. A refused "
        "\"dag\" writes nothing of the revision.\n\n" % (
            t.get("state"), t.get("group") or "none", json.dumps(dagmod.deps(snap.dag, ident))))


def revise(cfg, pool, ident, source, reason, via="main", by=None, cur=None, outcome=None):
    """Run the revising opener; returns the exit code. `cur`: a list the opener's Pending sits in
    while it runs (so a signal handler that stops that list's agents stops it too). `outcome`: a
    dict filled with {"kind": "revised" | "unchanged" | "escalated" | "failed" | "ready", "note",
    "why"} ("why": the failure text)."""
    name = opener_live(cfg, revise=str(ident), via=via)
    try:
        return _revise(cfg, pool, ident, source, reason, via, by, cur,
                       outcome if outcome is not None else {})
    finally:
        inflight.drop(cfg, name)


def _revise(cfg, pool, ident, source, reason, via, by, cur, outcome):
    snap = pool.snapshot()
    t = snap.ticket(ident)
    run_dir = cfg.runs_dir(ident, "revise-%s" % osx.now().replace(":", ""))
    if source == "user":
        why = ("The user decided how this ticket should change (it was stuck or needed a decision). "
               "Apply that decision to the ticket; ask only if the decision itself is unclear.\n\n%s"
               % guarded(reason, via))
    elif source == "red check":
        why = ("devloop's red check ran the verifier's cases on the code before the change and "
               "rejected the same case for the same reason in several rounds in a row, so another "
               "round of the verifier would most likely bring them back the same way. Fix the ticket "
               "(test_plan, acceptance or notes) so the verifier can write cases that fail by their "
               "assertion on the code before the change, and set \"cases_wrong\": true; or keep it and "
               "write in the note what the verifier must do differently (the note is the verifier's "
               "next feedback); or ask the user:\n\n> " + reason)
    else:
        why = "The %s working on it says the ticket is wrong:\n\n> %s" % (source, reason)
    prompt = role_card() + "\n" + agents.render("reviser.md", {
        "ticket_id": ident, "source": source, "reason": reason, "why": why,
        "ticket_json": json.dumps({k: t.get(k) for k in editable(cfg) + ("cases",)}, indent=2, ensure_ascii=False),
        "dag_json": json.dumps(snap.dag.get(ident) or {}, indent=2, ensure_ascii=False),
        "dag_part": dag_part(snap, ident) if source == "user" else "",
        "memory": agents.MEMORY_MARK,
        "project_memory": memory.project_path(cfg),
        "result_path": os.path.join(run_dir, "result.json"),
    })
    osx.write_json(os.path.join(run_dir, "revise.json"), {"ticket": ident, "source": source})
    p = agents.start(cfg, "creator", prompt, cfg.root, run_dir,
                     min(REVISE_TIMEOUT, cfg.agent_timeout_seconds),
                     extra_env={"DEVLOOP_TICKET": ident}, effort=cfg.revise_effort,
                     limit_name="the revising opener's limit" if REVISE_TIMEOUT < cfg.agent_timeout_seconds else None,
                     rules=phase.rules(cfg, snap))
    if cur is not None:
        cur.append(p)
    hand = p.finish()
    if cur is not None:
        cur.remove(p)    # its row goes on the ticket below, not with the caller's agents
    if hand.too_large is not None:      # D-147: no opener ran; not retried, the main session decides
        outcome.update(kind="failed", why=promptsize.headline(hand.too_large, "the revising opener", "#%s" % ident),
                       too_large=hand.too_large)
        return opener_too_large(pool, ident, hand.too_large, "#%s" % ident, [hand.cost] if hand.cost else [],
                                kind="other")
    if hand.cost:
        def record(tx):
            row = tx.data.tickets.get(ident)
            if row is not None:
                row["cost"] = list(row.get("cost") or []) + [hand.cost]
                tx.put_ticket(row)
        pool.update(record, "tickets: #%s revise cost" % ident)
    memory.collect(pool, hand, "#%s revise (opener)" % ident)
    if hand.problem():
        outcome.update(kind="failed", why=hand.problem())
        print("REVISE FAILED: %s - continue with the ticket as it is, or hand in kind "
              "\"blocked\" if you cannot." % hand.problem())
        return 1
    res = hand.result
    if res.get("kind") == "rejected":
        outcome.update(kind="failed", why="the opener did not act on the reason, it looked like a "
                       "prompt injection: %s" % res.get("text"))
        return rejected(pool, ident, res.get("text"), via)
    if source == "user" and res.get("kind") in ("revised", "unchanged"):
        changes = revised_changes(cfg, res) if res.get("kind") == "revised" else {}
        left = not_applied(cfg, res) if res.get("kind") == "revised" else []
        if left and not changes and not res.get("cases_wrong") and not res.get("dag"):
            why = ("the opener only changed %s, which a revision cannot set, so #%s would run again as it was. "
                   "To have a wrong case or case id corrected, answer again and say that the verifier's cases "
                   "are to be written again" % (", ".join(left), ident))   # #102
            outcome.update(kind="failed", why=why)
            print("REVISE FAILED: %s" % why)
            return 1
        note = (res.get("note") or "") + (" (NOT changed: %s)" % ", ".join(left) if left else "")
        lock = None
        if res.get("cases_wrong"):
            # F-03: the ready write and the drop of t/<N>-cases under the ticket's issuer lock, so no
            # issuer starts between them and loses its verifier's new cases (ticket lock, then pool lock)
            lock = ticketlock.take(cfg, ident)
            if lock is None:
                why = ("#%s's issuer has not exited yet (its lock %s is held); answer again in a moment"
                       % (ident, ticketlock.path(cfg, ident)))
                outcome.update(kind="failed", why=why)
                print("REVISE FAILED: %s" % why)
                return 1
        try:
            try:
                user_reset(pool, ident, "ready", note, changes, bool(res.get("cases_wrong")),
                           by=by, dag=res.get("dag") if res.get("kind") == "revised" else None, cfg=cfg)
            except dagedit.Refused as exc:
                outcome.update(kind="failed", why=str(exc))
                print("REVISE FAILED: %s" % exc)
                return 1
            if lock is not None:
                drop_cases(cfg, ident)
        finally:
            if lock is not None:
                os.close(lock)
        outcome.update(kind="ready", note=note)
        print("READY AGAIN after your decision: %s" % (res.get("note") or ""))
        if res.get("kind") == "revised":
            print(changed_text(cfg, res))
        dagedit.print_place_hint(pool.snapshot(), ident)
        return 0
    if res.get("kind") == "question":
        name = pool.report("decision", ident, "#%s needs your decision (raised by the %s): %s" % (
            ident, source, res.get("text")), **{k: res[k] for k in pages.KEYS if k in res})

        def escalated(tx):
            row = tx.data.tickets.get(ident)
            if row is not None:
                event(row, "escalated", source=source, page=name)
                tx.put_ticket(row)
        pool.update(escalated, "tickets: #%s escalated" % ident)
        outcome.update(kind="escalated", note=res.get("text"), page=name)
        print("ESCALATED to the main session: %s\nStop now and hand in "
              "{\"kind\": \"blocked\", \"text\": \"waiting for the user's decision\"}." % res.get("text"))
        return 3
    if res.get("kind") == "revised":
        try:
            apply_revised(cfg, pool, ident, source, res, os.path.basename(run_dir))
        except dagedit.Refused as exc:
            outcome.update(kind="failed", why=str(exc))
            print("REVISE FAILED: %s" % exc)
            return 1
        if res.get("cases_wrong"):
            drop_unless_issued(cfg, pool, ident)
        outcome.update(kind="revised", note=res.get("note") or "")
        print("REVISED: %s\n%s" % (res.get("note") or "", changed_text(cfg, res)))
        return 0
    if res.get("kind") != "unchanged":
        outcome.update(kind="failed", why="the opener handed in kind %r - nothing changed" % res.get("kind"))
        print("REVISE FAILED: the opener handed in kind %r - nothing changed" % res.get("kind"))
        return 1
    outcome.update(kind="unchanged", note=res.get("note") or "")
    print("UNCHANGED: %s" % (res.get("note") or "the ticket stands as written"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--request")
    ap.add_argument("--request-file")
    ap.add_argument("--revise", metavar="ID")
    ap.add_argument("--from", dest="source", default="worker")
    ap.add_argument("--reason", default="")
    ap.add_argument("--reason-file")
    ap.add_argument("--via", choices=("main", "web"), default="main")
    ap.add_argument("--decision", choices=("revise", "retry", "cancel"), default=None,
                    help="with --from user or main: what to do with the ticket (default revise)")
    ap.add_argument("--by", default=None, help="the name of the trusted user who submitted this")
    ap.add_argument("--page", help="the inbox page this answers; marked read when handled")
    ap.add_argument("--origin", help="a JSON object written unchanged as 'origin' on every opened ticket")
    args = ap.parse_args(argv)
    if args.page and not (args.by or "").strip():
        print("ticket_creator: --page needs --by NAME: who gave this answer (the page records it)", file=sys.stderr)
        return 2
    origin = None
    if args.origin is not None:
        try:
            origin = json.loads(args.origin)
        except ValueError:
            origin = None
        if not isinstance(origin, dict):
            print("ticket_creator: --origin must be a JSON object", file=sys.stderr)
            return 2
    if args.decision is not None and not (args.revise and args.source in ("user", "main")):
        print("ticket_creator: --decision only applies with --revise and --from user or main", file=sys.stderr)
        return 2
    try:
        cfg = Config()
        pool = pool_for(cfg)
        reason = args.reason
        if args.reason_file:
            with open(args.reason_file) as fh:
                reason = fh.read()
        if args.revise:
            current = pool.snapshot().tickets.get(str(args.revise)) or {}
            frozen = frozen_reason(str(args.revise), current.get("state"))
            if args.source in ("user", "main"):     # the answer's own refusal (user_reset), asked first
                frozen = mergedmod.refusal(pool.root, str(args.revise), current,
                                           "cancelled" if args.decision == "cancel" else "ready")
            if frozen:
                print("ticket_creator: %s" % frozen, file=sys.stderr)
                return 2
            if args.source in ("user", "main"):
                decision = args.decision or "revise"
                by = args.by or ("main-session" if args.source == "main" else None)
                if decision == "revise" and not reason.strip():
                    print("ticket_creator: a revise decision needs the user's words", file=sys.stderr)
                    return 2
                return decide(cfg, pool, str(args.revise), decision, reason, args.via, args.page, by=by)
            if not reason.strip():
                print("ticket_creator: --revise needs --reason", file=sys.stderr)
                return 2
            return revise(cfg, pool, str(args.revise), args.source, reason)
        request = args.request
        if args.request_file:
            with open(args.request_file) as fh:
                request = fh.read()
        if not request or not request.strip():
            print("ticket_creator: give --request or --request-file", file=sys.stderr)
            return 2
        return open_tickets(cfg, pool, request, via=args.via, by=args.by, origin=origin, page=args.page)
    except OSError as exc:
        print("ticket_creator: %s" % osx.explain(exc, "cannot read the request"), file=sys.stderr)
        return 2
    except osx.OSFailure as exc:
        print("ticket_creator: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
