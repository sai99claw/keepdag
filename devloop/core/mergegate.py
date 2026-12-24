"""The tickets' own tests on a merge of main into an integration branch (issue #74).

A merge of main reaches the regression only after every merged ticket of the group has had its own
tests run on the merged result (the user's rule, #74): its acceptance cases (the ticket's
`cases.run`) and the unit test ids its issuer's last pre-merge gate ran (the ticket's `unit_ids`,
written when it merged, ticket_issuer; a ticket merged before that record existed falls back to the
ids of the unit run its issuer kept under runs/<id>/unit). This module reuses the issuer's
machinery: one `run <ids>` of the test interface (core.testrun.run, read by testrun.classify) in a
test slot (core.slots.take_test_run), and the #64 reading of a red that was there before: a failing
id is run once more on the group head before the merge (`pre`, a throwaway worktree set up like any
other), and a row that fails there the same way (testrun.red_before with `same`) was red before
the merge - reported, not held against it. When that base run gives no answer, every red counts.

  plan(cfg, snap, gid)        [{"ticket", "ids", "from"}] of the group's merged tickets with ids
  run(cfg, repo, tree, pre, plan, keep_dir, what)   the Gate of one run on `tree`
  hard_hits(cfg, edits)       the hard_block hits of what the merger wrote itself (merging.own_edits)
  listing(plan, run_dir)      the merger prompt's short naming of those ids (compact, #82); the full
                              lists go to <run_dir>/ticket-tests.json

Gate.kind: GREEN (every id passed, or failed only as before the merge), NONE (no ticket has an id:
nothing to run), RED (a counted failure: `failing` {ticket: [rows]}), or ENV / UNMEASURED /
NOT_FINISHED (the run gave no verdict; `detail` says why) - those are no pass either."""

import json
import os
import re
import time

from . import osx, slots, testrun, worktrees

GREEN, RED, ENV, UNMEASURED, NOT_FINISHED = (testrun.GREEN, testrun.RED, testrun.ENV, testrun.UNMEASURED,
                                             testrun.NOT_FINISHED)
NONE = "none"
SHOWN = 20          # failing rows a feedback text lists


def _unit_fallback(cfg, ident):
    """The ids of the unit run the issuer of ticket `ident` kept (runs/<id>/unit/result.json), in
    order, without the case ids; [] when there is none."""
    path = os.path.join(cfg.worktree_root, "runs", str(ident), "unit", "result.json")
    try:
        data = osx.read_json(path, None) if os.path.isfile(path) else None
    except osx.OSFailure:
        data = None
    rows = (data or {}).get("ids") if isinstance(data, dict) else None
    out = []
    for row in rows if isinstance(rows, list) else []:
        ident_ = row.get("id") if isinstance(row, dict) else None
        if isinstance(ident_, str) and ident_ and ident_ not in out and not testrun.is_case_id(ident_):
            out.append(ident_)
    return out


def plan(cfg, snap, gid):
    """[{"ticket": id, "ids": [...], "from": {"cases": n, "unit": n, "unit_from": "ticket" |
    "kept run" | None}}] for each merged member of group `gid` (state merged, its group gid) that
    has a test id, in member order; ids are its cases.run, then its unit_ids (or the kept unit run's
    ids), each once."""
    g = snap.groups.get(gid) or {}
    out = []
    for ident in g.get("members") or []:
        t = snap.tickets.get(ident) or {}
        if t.get("state") != "merged" or t.get("group") != gid:
            continue
        cases = [str(i) for i in ((t.get("cases") or {}).get("run") or []) if str(i).strip()]
        if isinstance(t.get("unit_ids"), list):
            units, where = [str(i) for i in t["unit_ids"] if str(i).strip()], "ticket"
        else:
            units = _unit_fallback(cfg, ident)
            where = "kept run" if units else None
        ids = []
        for i in cases + units:
            if i not in ids:
                ids.append(i)
        if ids:
            out.append({"ticket": str(ident), "ids": ids,
                        "from": {"cases": len(cases), "unit": len(units), "unit_from": where}})
    return out


LISTED = 12            # names one ticket's line of the merger prompt gives at most (#82)
LINE_LIMIT = 1200      # characters of one ticket's line of that listing (#82)
LISTING_LIMIT = 6000   # characters of the whole listing in the merger prompt (#82)
IDS_FILE = "ticket-tests.json"   # the full id list of every ticket, in the merge's run dir (#82)


def _depth(ident):
    n = 0
    while True:
        ident = testrun.id_parent(ident)
        if ident is None:
            return n
        n += 1


def compact(ids, most=LISTED):
    """[(name, how many of `ids` it covers)] naming `ids` in at most `most` names where the ids allow
    it (#82): the deepest names collapse, one level per pass, to the id they are nested under
    (testrun.id_parent: `mod.Class.test` -> `mod.Class` -> `mod`, `path::Class::test[p]` ->
    `path::Class::test` -> `path::Class` -> `path`), until the names fit `most` or none collapses
    further. Ids are project-defined strings: an id with no parent stays as it is. First-seen order;
    an id given twice counts once."""
    names = []
    count = {}
    for i in ids:
        i = str(i)
        if i not in count:
            names.append(i)
            count[i] = 1
    while len(names) > most:
        depth = {n: _depth(n) for n in names}
        deepest = max(depth.values())
        if deepest == 0:
            break
        out, got = [], {}
        for n in names:
            key = testrun.id_parent(n) if depth[n] == deepest else n
            if key not in got:
                out.append(key)
                got[key] = 0
            got[key] += count[n]
        names, count = out, got
    return [(n, count[n]) for n in names]


def listing(plan_rows, run_dir):
    """The merger prompt's text naming the tickets' tests (#82): per ticket of `plan_rows` (plan())
    one line "- #<id> (<n> ids): name, name (k ids), ..." of at most LISTED names (compact) and
    LINE_LIMIT characters, the whole at most LISTING_LIMIT characters (the tickets that do not fit
    are counted). The full id list of each ticket, which the gate runs, is written to
    <run_dir>/IDS_FILE ([{"ticket", "ids"}]) and the text points to it. With no row: a line saying
    only the merge checks apply, and no file."""
    if not plan_rows:
        return "- (no merged ticket of the group has a test id: only the checks above apply)"
    path = os.path.join(run_dir, IDS_FILE)
    osx.makedirs(run_dir)
    osx.atomic_write(path, json.dumps([{"ticket": p["ticket"], "ids": list(p["ids"])} for p in plan_rows],
                                      indent=1, ensure_ascii=False) + "\n")
    pointer = ("\n\nThe full list of each ticket's test ids, which is what runs on your merge, is in %s. A "
               "name above that covers several ids (\"name (n ids)\") is the module, file or class they are in: "
               "running it runs them all (and any other test under it)." % path)
    room = LISTING_LIMIT - len(pointer) - 80      # 80: the line counting the tickets left out
    lines, size, left = [], 0, 0
    for p in plan_rows:
        names = compact(p["ids"])
        head = "- #%s (%d id%s): " % (p["ticket"], len(p["ids"]), "" if len(p["ids"]) == 1 else "s")
        shown = []
        for k, (name, n) in enumerate(names):
            word = name if n == 1 else "%s (%d ids)" % (name, n)
            if shown and len(head) + len(", ".join(shown + [word])) > LINE_LIMIT - 30:
                shown.append("... %d more name(s)" % (len(names) - k))
                break
            shown.append(word[:LINE_LIMIT - 30 - len(head)])
        line = head + ", ".join(shown)
        if left or size + len(line) + 1 > room:
            left += 1
            continue
        lines.append(line)
        size += len(line) + 1
    if left:
        lines.append("- ... and %d more ticket(s): their tests are listed only in the file below" % left)
    return "\n".join(lines) + pointer


class Gate:
    """One run's verdict (see the module doc). `failing` {ticket: [failing rows]} of the counted
    reds, `base_red` the ids red on the group head before the merge too, `unfinished` ids that did
    not run or finish, `ids` what ran, `log` the run's folder."""

    def __init__(self, kind, ids=(), failing=None, base_red=(), unfinished=(), detail="", log=None,
                 base_note=""):
        self.kind, self.ids, self.failing = kind, list(ids), dict(failing or {})
        self.base_red, self.unfinished = list(base_red), list(unfinished)
        self.detail, self.log, self.base_note = detail, log, base_note

    @property
    def passed(self):
        return self.kind in (GREEN, NONE)

    def tickets(self):
        return sorted(self.failing, key=lambda x: (len(x), x))

    def summary(self):
        """One line for a group event."""
        if self.kind == NONE:
            return "no merged ticket of the group has a test id to run"
        if self.kind == GREEN:
            return "the tickets' tests passed (%d id(s))%s" % (
                len(self.ids), "; red before the merge too, not counted: %s" % " ".join(self.base_red[:10])
                if self.base_red else "")
        if self.kind == RED:
            return "the tickets' tests fail on the merge: %s" % "; ".join(
                "#%s: %s" % (t, " ".join(str(r.get("id")) for r in self.failing[t][:5])) for t in self.tickets())
        return "the tickets' tests gave no verdict (%s): %s" % (self.kind, self.detail)

    def lines(self):
        """The text a merger's feedback and a page show: each failing ticket with its failing tests
        and the last line of each message, then the reds that were there before the merge."""
        out = []
        if self.kind == RED:
            for t in self.tickets():
                out.append("#%s fails on the merge:" % t)
                for r in self.failing[t][:SHOWN]:
                    msg = str(r.get("message") or r.get("excerpt") or r.get("exception") or "").strip()
                    msg = msg.splitlines()[-1] if msg else ""
                    out.append("  - %s (%s)%s" % (r.get("id"), r.get("status"), ": " + msg[:200] if msg else ""))
        elif self.kind not in (GREEN, NONE):
            out.append("the tickets' tests gave no verdict (%s): %s" % (self.kind, self.detail))
        if self.unfinished:
            out.append("did not run or finish (not counted as red): %s" % " ".join(self.unfinished[:SHOWN]))
        if self.base_red:
            out.append("red on the group head before the merge too, not held against the merge: %s"
                       % " ".join(self.base_red[:SHOWN]))
        if self.base_note:
            out.append(self.base_note)
        if self.log:
            out.append("test output: %s" % os.path.join(self.log, "run.log"))
        return out


def _owners(row, plan_rows):
    """The tickets whose ids cover the failing row's id (testrun.ids_overlap); every ticket of the
    plan when none does (a row the interface named differently still fails the merge)."""
    rid = str(row.get("id"))
    found = [p["ticket"] for p in plan_rows if any(testrun.ids_overlap(rid, i) for i in p["ids"])]
    return found or [p["ticket"] for p in plan_rows]


def _base_run(cfg, repo, pre, ids, keep_dir, name):
    """(Verdict, None) of `ids` run on `pre` in a throwaway worktree <worktrees>/<name>, or
    (None, why) when it gave no answer (no worktree, could not measure, environment)."""
    tree = os.path.join(cfg.worktree_root, name)
    try:
        worktrees.detached_tree(cfg, repo, tree, pre)
    except (worktrees.SetupFailed, osx.OSFailure) as exc:
        return None, "the worktree of the group head before the merge could not be made: %s" % exc
    try:
        out = testrun.run(cfg, tree, "run", ids, keep_dir=os.path.join(keep_dir, "tickets-before"))
    finally:
        try:
            repo.remove_worktree(tree)
        except osx.OSFailure:
            pass
    v = testrun.classify(out, advisory=True)
    if v.kind in (GREEN, RED) or (v.kind == NOT_FINISHED and v.unfinished):
        return v, None
    return None, "the run on the group head before the merge %s: %s" % (pre[:12], out.detail or out.summary())


def run(cfg, repo, tree, pre, plan_rows, keep_dir, what, name=None):
    """The Gate of the plan's ids run on `tree` (the merge checked out), the run kept under
    <keep_dir>/tickets; a red id is run again on `pre` (the group head before the merge) to tell a
    red that was there before (see the module doc). Waits for a test slot like the issuer's gates
    (devloop.slot_wait_seconds); none in time is an ENV verdict."""
    ids = []
    for p in plan_rows:
        for i in p["ids"]:
            if i not in ids:
                ids.append(i)
    if not ids:
        return Gate(NONE)
    began = time.time()
    slot = slots.take_test_run(cfg, slots.wait_deadline(cfg, began), what, ids=ids, first=True)
    if slot is None:
        return Gate(ENV, ids, detail="no test slot came free: %s" % slots.wait_busy(cfg, time.time() - began))
    try:
        out = testrun.run(cfg, tree, "run", ids, keep_dir=os.path.join(keep_dir, "tickets"))
        v = testrun.classify(out)
        log = out.log_dir
        unfinished = v.ids(v.unfinished)
        if v.kind == GREEN:
            return Gate(GREEN, ids, log=log)
        if v.kind != RED:
            return Gate(v.kind, ids, unfinished=unfinished, log=log,
                        detail=out.detail or out.summary() if v.kind != NOT_FINISHED or not unfinished
                        else "only rows that did not run or finish failed")
        # the ids asked that cover a red row (the row ids themselves when none does) run on `pre`
        again = [i for i in ids if any(testrun.ids_overlap(str(r.get("id")), i) for r in v.red)] or v.ids(v.red)
        old, why = _base_run(cfg, repo, pre, again, keep_dir, name or "mergebase-" + os.path.basename(tree))
        before = [r for r in v.red if old is not None and testrun.red_before(r, old.red, same=True)]
        counted = [r for r in v.red if r not in before]
        note = "" if old is not None else "not compared with the group head before the merge (%s): every red counts" % why
        base_red = [str(r.get("id")) for r in before]
        if not counted:
            kind = NOT_FINISHED if unfinished else GREEN
            return Gate(kind, ids, base_red=base_red, unfinished=unfinished, log=log, base_note=note,
                        detail="only rows that did not run or finish failed" if unfinished else "")
        failing = {}
        for r in counted:
            for t in _owners(r, plan_rows):
                failing.setdefault(t, []).append(r)
        return Gate(RED, ids, failing=failing, base_red=base_red, unfinished=unfinished, log=log,
                    base_note=note)
    finally:
        slot.release()


def hard_hits(cfg, edits):
    """Lines naming each hard_block hit (board/config.json hard_block, as the issuer checks a ticket)
    of the merger's own edits `edits` ({path: [lines it wrote]}, core.merging.own_edits): a path
    under hard_block.paths, or a line it wrote that a hard_block pattern matches. A merge whose
    merger itself changed a hard_block path stops for the main session, as a ticket does (#74:
    the merger may now edit outside the hunks, so this is checked)."""
    out = []
    for path in sorted(edits):
        if any(path == p or path.startswith(p.rstrip("/") + "/") for p in cfg.hard_paths):
            out.append("path %s" % path)
    for pat in cfg.hard_patterns:
        try:
            rx = re.compile(pat)
        except re.error:
            continue
        for path in sorted(edits):
            for line in edits[path]:
                if rx.search(line):
                    out.append("line %s: %s (pattern %s)" % (path, line.strip()[:120], pat))
    return out
