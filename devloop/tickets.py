#!/usr/bin/env python3
"""tickets : what the main session does to the pool by hand.

    python3 devloop/tickets.py init                 # create the pool (a git repo) if missing
    python3 devloop/tickets.py list [--all]         # tickets and groups, open ones by default
    python3 devloop/tickets.py show 203
    Every command that answers a page (ready, cancel, rerun, release, approve, ack) needs --by NAME:
    who answered; the page records it as answer {action, why, by} (#92).

    python3 devloop/tickets.py ready 203 --by NAME  # after you decided on a stuck ticket: try again
    python3 devloop/tickets.py ready g7 --by NAME   # a stuck group: verify it again (merged tickets kept);
                                                    # one waiting for your manual check (verify: manual): land it;
                                                    # a fixing group whose branch moved past what its fix round
                                                    # measured (you committed the fix): end the round, verify again
    python3 devloop/tickets.py cancel 203 --why "no longer needed"   # not a merged or landed ticket: cancel its group
    python3 devloop/tickets.py cancel g7 --why "..."   # a stuck or open group: cancel its ready and merged tickets
    python3 devloop/tickets.py rerun g7 --why "disk freed"   # environment fixed: verify a paused group again
    python3 devloop/tickets.py inbox [--all]        # pages for the main session
    python3 devloop/tickets.py wait [--timeout S] [--kind K,...]   # block until a new page arrives
    python3 devloop/tickets.py ack <page>|--all --by NAME [--answer TEXT]   # a question of the main session:
                                                    # accept its default, or change it with --answer; --all skips those
    python3 devloop/tickets.py ask --question Q --default D [--ref N|gN|TEXT]   # the main session asks the user;
                                                    # never blocks: unanswered, the work goes on with D
    python3 devloop/tickets.py lessons --layer role --name worker --file OLD.md   # old notes -> lessons
    python3 devloop/tickets.py release g1 [--again] --by NAME [--page P]  # re-run a landed group's failed release
    python3 devloop/tickets.py login-ok agy.sh [--by NAME]   # after a new login or a fixed account: clear its needs_login / no_credit marks, ack its pages
                                                    # (an account that waits for nothing: ack its stale login-/credit- pages, #79)
    python3 devloop/tickets.py approve 203 --page P --reason "..." --by NAME   # let the change a hard_block page listed merge
    python3 devloop/tickets.py handoff 203 [--reason R] [--by NAME]   # a running ticket: its issuer stops at a check point, work kept, back to ready
    python3 devloop/tickets.py handoff 203 --fresh [--reason R] [--by NAME]   # the same, but t/203 and t/203-cases are dropped (kept under refs/devloop/dropped/) and it starts again from its target's head
    python3 devloop/tickets.py usage [--days N] [--top N] [--json]   # tokens per request, landed ticket and role; turns and peak context per run (#73)

Opening tickets is ticket_creator.py; moving them is ticket_controller.py.
"""

import argparse
import calendar
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import chain, dagedit, memory, merged  # noqa: E402
from core import dag as dagmod  # noqa: E402
from core import accounts, cooldown, inflight, lateanswer, osx, pages, release  # noqa: E402
from core import cases as casediff  # noqa: E402
from core.gitx import Git, GitError  # noqa: E402
from core.config import Config, pool_for  # noqa: E402
from core.pool import ack_in, answer_page_in, close_pages, event, set_group_state, shown_state  # noqa: E402


def regression_line(cfg, g):
    """New gap 2: "regression: <stage>, since HH:MM" for a group whose regression process runs, else "".
    `regression-int-gN.json` is absent while a run is in progress, so the group's job says that it
    runs and since when (local time) and the regression's live record says which stage it is in."""
    job = g.get("job")
    if not isinstance(job, dict) or job.get("kind") != "regression" or osx.stamp_dead(job.get("stamp")):
        return ""
    stage = "starting"
    if cfg is not None and g.get("branch"):
        try:
            live = dict(inflight.records(cfg)).get("regression-" + g["branch"].replace("/", "-")) or {}
        except OSError:
            live = {}
        if live.get("stage") and inflight.status(live) == "running":
            stage = live["stage"]
    began = (job.get("stamp") or {}).get("started")
    try:
        at = time.strftime("%H:%M", time.localtime(calendar.timegm(time.strptime(began, "%Y-%m-%dT%H:%M:%SZ"))))
    except (TypeError, ValueError):
        at = "?"
    return "regression: %s, since %s" % (stage, at)


def cmd_list(pool, args, cfg=None):
    snap = pool.snapshot()
    for ident in dagmod.topo(snap.dag) + sorted(set(snap.tickets) - set(snap.dag)):
        t = snap.tickets.get(ident)
        if not t or (not args.all and t.get("state") in ("landed", "cancelled")):
            continue
        extra = t.get("stuck", {}).get("reason") if t.get("state") == "stuck" else (t.get("target") or "")
        title = t.get("title", "")
        if dagedit.no_group(snap, ident):     # issue #55: nothing starts it, say so
            extra = "no group"
            title += "  (waits for: actl dag move %s --to gK|new)" % ident
        print("#%-5s %-9s r%-2s %-12s %s" % (ident, shown_state(t.get("state")), t.get("round", 0), extra or "",
                                             title))
    for g in [snap.groups[gid] for gid in chain.sequence(snap)]:
        if args.all or g.get("state") not in ("landed", "cancelled"):
            running = regression_line(cfg, g)
            print("%-6s %-9s %-10s fix %s  #%s%s" % (g["id"], g.get("state"), g.get("branch"),
                                                     g.get("fix_round", 0), " #".join(g.get("members") or []),
                                                     "  " + running if running else ""))
    return 0


def cmd_show(pool, args):
    snap = pool.snapshot()
    t = snap.ticket(args.id)
    print(json.dumps({"state_text": shown_state(t.get("state")), "ticket": t, "dag": snap.dag.get(args.id)}, indent=2, ensure_ascii=False))
    return 0


def _is_ticket_id(ident):
    """Ticket ids are whole numbers; any other id names a group."""
    return str(ident).isdigit()


def _set(pool, ident, state, why, by=None, page=None):
    def change(tx):
        t = tx.ticket(ident)
        frozen = merged.refusal(pool.root, ident, t, state)
        if frozen:      # every target state: a merged ticket's commits stay on its group branch
            raise osx.OSFailure(frozen)
        if t.get("state") == "running":
            raise osx.OSFailure("#%s is %s; leave it alone" % (ident, t.get("state")))
        t["state"] = state
        if state == "ready":
            t["round"], t["stuck"], t["run"] = 0, None, None
            t.pop("parked", None)    # the user readied it: the controller does not hold it back
            if "approval_pending" in t:
                t["approval_pending"] = False   # 'set ready by NAME' ends a pending approval
            dagedit.back_to_ready(tx, t, why)
        event(t, "set %s by %s" % (state, by), why=why, by=by)
        tx.put_ticket(t)
        ack_in(tx, page, by, "ready" if state == "ready" else "cancel", why)
        close_pages(tx, ident, "tickets ready" if state == "ready" else "tickets cancel")
    pool.update(change, "#%s: %s (main)" % (ident, state))
    print("#%s is %s" % (ident, state))
    if state == "ready":
        dagedit.print_place_hint(pool.snapshot(), ident)
    return 0



def _add_note(g, note, by, via, detail):
    """Store a user note on the group (the later fixers' ruling) and name it in `detail`."""
    if note is None:
        return
    entry = {"text": note, "by": by or "user", "at": osx.now()}
    if via == "web":
        entry["via"] = "web"
    g.setdefault("notes", []).append(entry)
    detail["note"] = note


def fix_round_ends(g, repo):
    """#69: (measured, head) when `tickets ready` may end the fix round of group `g` (state fixing,
    or pr waiting to start one: fix_retry): its integration branch head has moved past the sha the
    round's report measured and no fixer agent of the round runs (it never started, or it waits for
    quota or a login). Raises OSFailure saying why not otherwise."""
    gid, branch, state = g["id"], g.get("branch"), g.get("state")
    head = repo.sha("refs/heads/" + branch) if branch else None
    if not head:
        raise osx.OSFailure("group %s: its integration branch %s no longer exists" % (gid, branch))
    try:
        measured = (osx.read_json(g.get("fix_report"), {}) or {}).get("sha") if g.get("fix_report") else None
    except osx.OSFailure:
        measured = None
    if not measured:
        raise osx.OSFailure("group %s is %s, but its fix round's report (%s) names no measured sha; only a stuck "
                            "group, or a fixing group whose branch moved past the sha its fix round was measured "
                            "on, goes back to the regression" % (gid, state, g.get("fix_report") or "none"))
    if head == measured:
        raise osx.OSFailure("group %s is %s and %s is still at %s, the sha its fix round was measured on: commit "
                            "the fix on %s first, or leave the round to its fixer" % (
                                gid, state, branch, measured[:12], branch))
    if not repo.is_ancestor(measured, head):
        raise osx.OSFailure("group %s is %s and %s (%s) does not contain %s, the sha its fix round was measured "
                            "on; only a branch that moved past it goes back to the regression" % (
                                gid, state, branch, head[:12], measured[:12]))
    if (state == "fixing" and g.get("job") and g.get("fix_agent_round") == g.get("fix_round")
            and not g.get("waiting")):
        raise osx.OSFailure("group %s: the fixer agent of fix round %s runs (it may be editing %s); wait for its "
                            "result" % (gid, g.get("fix_round"), branch))
    return measured, head


READY = "tickets ready"     # acked_by of the pages cmd_ready_group closes


def _grant_tests(tx, g, repo, page, allow_tests, by, why):
    """Q1: add to the group's `allow_tests` (the tests and cases its fixer may rewrite, auto_fixer's
    audit) each `--allow-test PATH[::Name]` and, when `page` is a page about this group that lists
    `allow_tests` (#85: a decision whose fix needs tests the fixer may not change), each of those;
    one event names what was added (core.cases.grant_text). A grant that does not resolve on the
    group's branch (core.cases.resolve), or a page the user's answer has already closed, refuses the
    whole answer. Returns the refs this answer grants, also those the group had."""
    refs = [(r, None) for r in allow_tests or []]
    row = tx.data.inbox.get(page) if page else None
    if row and str(row.get("ref")) == g["id"] and isinstance(row.get("allow_tests"), list):
        if row.get("acked_by") == READY or (row.get("answer") or {}).get("action") == "ready":
            raise osx.OSFailure("page %s was answered before: its test grants were for that fix round; name the "
                                "tests this one may change with --allow-test; nothing was written" % page)
        refs += [(r, page) for r in row["allow_tests"]]
    have = g.setdefault("allow_tests", [])
    added = []
    branch = g.get("branch") or "int/%s" % g["id"]
    for ref, from_page in refs:
        (path, name), bad = casediff.resolve(repo, branch, ref)
        if bad:
            raise osx.OSFailure("--allow-test %s: %s; nothing was written" % (ref, bad))
        if any(casediff.grant_ref(a) == (path, name) for a in have):
            continue
        have.append({"path": path, "case": name, "by": by or "user", "at": osx.now(),
                     **({"page": from_page} if from_page else {})})
        added.append(path + ("::" + name if name else ""))
    if not have:
        g.pop("allow_tests")
    if added:
        event(g, "tests granted to the fixer: %s" % "; ".join(casediff.grant_text(r) for r in added),
              by=by or "user", why=why, tests=added)
    return [ref for ref, _ in refs]


def ruled_report(g, head, ruling):
    """#117: the red report the next fix round starts from when `tickets ready` answers a fixer's decision
    (`ruling`: a note or a test grant) and the branch is still at the sha that report measured, so a
    regression could only be red again; None when the group is to be verified first."""
    path = g.get("fix_report")
    if not (ruling and path and g.get("fixer_decision") is not None):
        return None
    try:
        report = osx.read_json(path, {})
    except osx.OSFailure:
        return None
    return path if (isinstance(report, dict) and report.get("status") == "red"
                    and report.get("sha") == head) else None


def cmd_ready_group(pool, cfg, gid, why, note=None, by=None, page=None, via=None, allow_tests=None):
    """Send a stuck group (branch kept, at least one merged member) back to the regression, or, with the
    ruling its fixer asked for and an unchanged branch, straight to its fixer (ruled_report).
    Only the group is written; its tickets stay as they are. A fixing group (or a pr group
    waiting to start a fix round, fix_retry) goes back too when its branch moved past the sha its
    fix round was measured on and no fixer agent of the round runs (#69, fix_round_ends): the
    round ends uncounted, its fixer steps aside at its next check, fix rounds are kept.
    `allow_tests` (`--allow-test PATH[::Name]`) and the tests a #85 page lists are granted to the
    group's fixer (_grant_tests). A stuck group whose branch moved since its page (the head the
    fixer's round ended at, or the red regression measured) gets one event naming the main
    session's change, "main session changed int/gN: <old>..<new>"."""
    moved = []

    def change(tx):
        del moved[:]                    # a retried change starts over
        g = tx.data.groups.get(gid)
        if not g:
            raise osx.OSFailure("no group %s" % gid)
        granted = _grant_tests(tx, g, Git(cfg.root), page, allow_tests, by, why)
        if g.get("state") == "fixing" or (g.get("state") == "pr" and g.get("fix_retry")):
            measured, head = fix_round_ends(g, Git(cfg.root))
            rnd = int(g.get("fix_round") or 0)
            if g["state"] == "fixing":
                rnd = max(0, rnd - 1)        # the round being ended is not counted
            set_group_state(g, "pr")
            g["fix_round"], g["job"] = rnd, None
            for key in ("fix_retry", "fix_report", "fix_end_sha", "waiting", "paused", "fixer_decision"):
                g.pop(key, None)
            detail = {"why": why, "measured": measured, "head": head}
            _add_note(g, note, by, via, detail)
            event(g, "fix round ended by the user: %s moved past %s to %s; verify again" % (
                g.get("branch"), measured[:12], head[:12]), by=by or "user", **detail)
            tx.put_group(g)
            ack_in(tx, page, by, "ready", why)
            close_pages(tx, gid, READY)
            return "fix-ended"
        if g.get("state") == "open" and g.get("merge_wait"):   # #75: the merge before its tickets, again
            if g.get("job"):
                raise osx.OSFailure("group %s: its merge of main still runs; wait for its result" % gid)
            detail = {"why": why, "main": g.pop("merge_wait")}
            _add_note(g, note, by, via, detail)
            event(g, "the merge of main before its tickets is tried again by the user", by=by or "user", **detail)
            tx.put_group(g)
            ack_in(tx, page, by, "ready", why)
            close_pages(tx, gid, READY)
            return "merge-again"
        if g.get("state") != "stuck":
            raise osx.OSFailure("group %s is %s, not stuck; only a stuck group, a fixing group whose branch "
                                "moved past the sha its fix round was measured on, or an open group whose merge "
                                "of main before its tickets stopped, goes back" % (gid, g.get("state")))
        if g.get("manual_wait"):         # #45: the user looked at a manual group: it lands as verified
            set_group_state(g, "verified")
            g["manual_ok"] = g.pop("manual_wait")
            detail = {"why": why, "sha": g["manual_ok"]}
            if note is not None:
                detail["note"] = note
            event(g, "manual check approved by the user", by=by or "user", **detail)
            tx.put_group(g)
            ack_in(tx, page, by, "ready", why)
            close_pages(tx, gid, READY)
            return "manual"
        if not any(tx.data.tickets.get(m, {}).get("state") == "merged" for m in g.get("members") or []):
            raise osx.OSFailure("group %s has no merged ticket; ready its tickets one by one instead" % gid)
        head = Git(cfg.root).sha("refs/heads/" + g["branch"])
        if not head:
            raise osx.OSFailure("group %s: its integration branch %s no longer exists" % (gid, g["branch"]))
        seen = g.get("fix_end_sha") if g.get("fixer_decision") else (g.get("red_sha") or g.get("fix_end_sha"))
        if seen and seen != head:       # new gap 1: the main session's own change, auditable like a fix round
            text = "main session changed %s: %s..%s" % (g["branch"], seen[:12], head[:12])
            event(g, text, by=by or "user", old=seen, new=head)
            moved.append(text)
        report = ruled_report(g, head, (note or "").strip() or granted)
        set_group_state(g, "pr")
        g["fix_round"], g["job"] = 0, None
        g.pop("fix_end_sha", None)   # the user's re-verify is not the regression after a fix round
        for key in ("fix_retry", "fix_report", "paused", "fixer_decision", "fix_agent_round"):
            g.pop(key, None)         # no fixer with the old report: verify first
        detail = {"why": why}
        if report:
            g["fix_retry"], g["fix_report"] = True, report
            detail["to"] = "fixer"
        _add_note(g, note, by, via, detail)
        event(g, "ready again by the user", by=by or "user", **detail)
        tx.put_group(g)
        ack_in(tx, page, by, "ready", why)
        close_pages(tx, gid, READY)
        return "to-fixer" if report else None
    done = pool.update(change, "group %s: ready again (main)" % gid)
    if done == "manual":
        print("group %s: manual check approved; it lands at the controller's next tick (a controller "
              "without --forever: run it again)" % gid)
        return 0
    if done == "merge-again":
        print("group %s: main is merged into its branch again before its tickets start (the merger gets your "
              "note as its ruling, if you gave one)" % gid)
        return 0
    if done == "fix-ended":
        print("group %s: its fix round ended (the branch moved past the measured sha); it goes back to the "
              "regression, fix rounds kept; a fixer still waiting steps aside at its next check" % gid)
        return 0
    for text in moved:
        print("group %s: %s (recorded as a group event)" % (gid, text))
    if done == "to-fixer":
        print("group %s goes back to the fixer with your ruling (fix rounds reset to 0); no regression first: its "
              "branch is still at the sha the red one measured" % gid)
        return 0
    print("group %s goes back to the regression (fix rounds reset to 0)" % gid)
    return 0


def cmd_cancel_group(pool, gid, why, by=None, page=None, cfg=None):
    """Close a stuck or open group, or a pr group that is paused and has no job (F-05: a paused group's
    page offers group-cancel), that has no running member. Its ready and merged members become
    cancelled; other members and the integration branch are left as they are. One page lists them.
    With `cfg`, the group's preview worktree (#45, kept until the group lands) is removed too."""
    def change(tx):
        g = tx.data.groups.get(gid)
        if not g:
            raise osx.OSFailure("no group %s" % gid)
        paused_pr = g.get("state") == "pr" and g.get("paused") and not g.get("job")
        if g.get("state") not in ("stuck", "open") and not paused_pr:
            raise osx.OSFailure("group %s is %s; only a stuck or open group, or a paused pr group with no job, "
                                "is cancelled" % (gid, g.get("state")))
        members = [tx.data.tickets.get(m) for m in g.get("members") or []]
        members = [m for m in members if m and m.get("group") == gid]
        for m in members:
            if m and m.get("state") == "running":
                raise osx.OSFailure("#%s is running; leave it alone" % m["id"])
        done = []
        for t in members:
            if t and t.get("state") in ("ready", "merged"):
                t["state"] = "cancelled"
                event(t, "cancelled with group %s" % gid, by=by or "user", why=why)
                tx.put_ticket(t)
                done.append("#%s" % t["id"])
        set_group_state(g, "cancelled")
        event(g, "cancelled by the user", by=by or "user", why=why)
        tx.put_group(g)
        ack_in(tx, page, by, "cancel", why)
        for ref in [gid] + [d[1:] for d in done]:
            close_pages(tx, ref, "tickets cancel")
        return done
    done = pool.update(change, "group %s: cancelled (main)" % gid)
    if cfg is not None:
        tree = os.path.join(cfg.worktree_root, "preview-" + gid)
        if os.path.exists(tree):
            try:
                Git(cfg.root).remove_worktree(tree)
            except (GitError, osx.OSFailure) as exc:
                print("tickets: could not remove %s: %s" % (tree, exc), file=sys.stderr)
    text = "group %s cancelled by %s (%s); cancelled tickets: %s" % (
        gid, by or "the user", why, ", ".join(done) or "none")
    pool.report("cancelled", gid, text)
    print(text)
    return 0


def cmd_rerun_group(pool, gid, why, by=None, page=None):
    """The environment is fixed: drop a group's paused mark so the controller verifies it again.
    Accepts a group in state pr or fixing without a job; one pool write (mark, event, page ack)."""
    def change(tx):
        g = tx.data.groups.get(gid)
        if not g:
            raise osx.OSFailure("no group %s" % gid)
        if g.get("state") not in ("pr", "fixing"):
            raise osx.OSFailure("group %s is %s; rerun is for a group waiting on its environment (pr or fixing)"
                                % (gid, g.get("state")))
        if g.get("job"):
            raise osx.OSFailure("group %s has a %s job running; leave it alone" % (gid, g["job"].get("kind")))
        g.pop("paused", None)
        event(g, "environment fixed: verify again", by=by, why=why)
        tx.put_group(g)
        ack_in(tx, page, by, "rerun", why)
        close_pages(tx, gid, "tickets rerun")
    pool.update(change, "group %s: environment fixed (main)" % gid)
    print("group %s: environment fixed; the controller verifies it again (a --forever controller at its next "
          "tick, otherwise run the controller)" % gid)
    return 0


PAGE_KINDS = ("created", "landed", "decision", "env", "cancelled", "idle", "phase")


def page_lines(name, row):
    """The lines inbox prints for one page: a header, up to 8 text lines and, when the page carries
    a valid question (core/pages.py), the question, each option with its command and the recommendation."""
    out = ["%s %-8s %-10s %s%s" % ("." if row.get("acked") else "*", row.get("kind"), row.get("ref"), name,
                                   "  (for the main session)" if row.get("audience") == "main" else "")]
    for line in str(row.get("text") or "").splitlines()[:8]:
        out.append("    " + line)
    if row.get("acked") and row.get("closed_note"):    # issue #79: a page that closed by itself says why
        out.append("    (%s)" % row["closed_note"])
    return out + pages.lines(name, row)


def cmd_inbox(pool, args):
    snap = pool.snapshot()
    rows = [(k, v) for k, v in sorted(snap.inbox.items()) if args.all or not v.get("acked")]
    if not rows:
        print("inbox: nothing waiting for you")
    for name, row in rows:
        print("\n".join(page_lines(name, row)))
    return 0


WAIT_UNREADABLE = 900    # #116: `wait` ends once the pool could not be read for this many seconds in a row


def cmd_wait(pool, args, poll):
    """Print the first new page (of --kind) and return 0, or 1 after --timeout. A read of the pool
    that fails inside the loop (one slow `git fetch`) is no news: one stderr line, read again at the
    next poll; it ends the wait only WAIT_UNREADABLE seconds after the first of the failed reads in a
    row (#116)."""
    kinds = None
    if args.kind is not None:
        kinds = {k.strip() for k in args.kind.split(",") if k.strip()}
        if not kinds:
            raise osx.OSFailure("--kind lists no page kind")
        bad = sorted(kinds - set(PAGE_KINDS))
        if bad:
            raise osx.OSFailure("unknown page kind %s; kinds are %s" % (", ".join(bad), ", ".join(PAGE_KINDS)))
    if args.timeout is not None and not args.timeout > 0:
        raise osx.OSFailure("--timeout must be greater than 0")
    seen = set(pool.snapshot().inbox)
    end = None if args.timeout is None else time.monotonic() + args.timeout
    failed = None        # when the first of the failed reads in a row was
    while True:
        left = None if end is None else end - time.monotonic()
        if left is not None and left <= 0:
            print("wait: no new page after %gs" % args.timeout)
            return 1
        time.sleep(poll if left is None else max(0.0, min(poll, left)))
        try:
            inbox = pool.snapshot().inbox
        except osx.OSFailure as exc:
            if failed is None:
                failed = time.monotonic()
                print("wait: the pool could not be read, trying again: %s" % exc, file=sys.stderr, flush=True)
            since = time.monotonic() - failed
            if since >= WAIT_UNREADABLE:
                raise osx.OSFailure("wait: the pool could not be read for %d s: %s" % (since, exc))
            continue
        failed = None
        rows = [(k, v) for k, v in sorted(inbox.items())   # its own questions (asked_by main) do not wake the main session
                if k not in seen and not v.get("acked") and v.get("asked_by") != pages.MAIN
                and (kinds is None or v.get("kind") in kinds)]
        if rows:
            for name, row in rows:
                print("\n".join(page_lines(name, row)))
            return 0


def cmd_ack(pool, args, cfg):
    """Mark a page (or --all) read, recording the answer on it (core.pool.ack_in). A question of the
    main session (asked_by main, #92) is answered accept, or change with `--answer TEXT`; `--all`
    leaves those unread. From the board (--via web) a page for the main session (audience main,
    F-15) is refused: the main session alone acks it. A change answer reaches the work by itself
    (#242, core.lateanswer): after the ack's write ticket_creator revises the asked ticket or opens
    a request, and one later write puts the answer page, naming what was opened; a subject that
    names nothing gets its answer page in the ack's write."""
    by = args.by
    web = getattr(args, "via", None) == "web"
    answer = getattr(args, "answer", None)
    if answer is not None and args.all:
        raise osx.OSFailure("--answer answers one page; it does not go with --all")
    if answer is not None and not answer.strip():
        raise osx.OSFailure("--answer is blank; give the changed answer, or leave --answer out to accept")

    late = {}

    def change(tx):
        n = 0
        late.clear()
        row = tx.data.inbox.get(args.page) if args.page else None
        if answer is not None and row is not None and row.get("asked_by") != pages.MAIN:
            raise osx.OSFailure("page %s is not a question of the main session; --answer only answers one "
                                "(actl tickets ask)" % args.page)
        for name, row in list(tx.data.inbox.items()):
            if (args.all or name == args.page) and not row.get("acked"):
                asked = row.get("asked_by") == pages.MAIN
                if args.all and asked:
                    continue
                if web and row.get("audience") == "main":
                    if args.all:
                        continue
                    raise osx.OSFailure("page %s is for the main session: it acks it there (actl tickets ack %s), "
                                        "not the board" % (name, name))
                if asked and answer is not None:
                    how = lateanswer.route(tx.data, str(row.get("ref")))
                    acked = ack_in(tx, name, by, "change", answer, answer_page=False)
                    if how == "none":
                        fu = lateanswer.none(acked)
                        late["line"] = lateanswer.line(fu)
                        late["page"] = answer_page_in(tx, name, fu, late["line"])
                    else:
                        late.update(route=how, row=dict(acked))
                else:
                    ack_in(tx, name, by, ("change" if answer is not None else "accept") if asked else "ack",
                           answer or "")
                n += 1
                ref = str(row.get("ref") or "")
                if not args.all:
                    subject = tx.data.tickets.get(ref) or tx.data.groups.get(ref)
                    if subject is not None:
                        event(subject, "page acknowledged", page=name, by=by)
                        (tx.put_ticket if ref in tx.data.tickets else tx.put_group)(subject)
        return n
    print("acked %d" % pool.update(change, "inbox: ack"))
    if "route" in late:
        fu = lateanswer.follow_up(cfg, pool, args.page, late["row"], late["route"], by, getattr(args, "via", None))
        late["line"] = lateanswer.line(fu)
        late["page"] = pool.update(lambda tx: answer_page_in(tx, args.page, fu, late["line"]),
                                   "inbox: answer to %s" % args.page)
    if "line" in late:
        print(late["line"])
        print(late["page"])
    return 0


def cmd_ask(pool, args):
    """The main session asks the user (#92): one unread decision page with asked_by main, the
    question and the default the work goes on with. Nothing waits for it; only an answer closes it
    (`ack P --by NAME [--answer TEXT]`). --ref is the page's ref when it is a ticket or group id;
    other text goes in `about` with ref `ask`. Prints the page's name last."""
    question, default = args.question.strip(), args.default.strip()
    if not question:
        raise osx.OSFailure("--question is blank")
    if not default:
        raise osx.OSFailure("--default is blank; say what the work goes on with when nobody answers")
    about = (args.ref or "").strip()
    extra = {}
    if re.fullmatch(r"[0-9]+|g[0-9]+", about):
        ref = about
    else:
        ref = "ask"
        if about:
            extra["about"] = about
    text = "main session asks: %s\nunanswered, the work goes on with: %s%s\naccept: actl tickets ack <this page> " \
           "--by NAME; change: add --answer TEXT" % (question, default, "\nabout: %s" % about if extra else "")
    name = pool.report("decision", ref, text, asked_by=pages.MAIN, ask_question=question, ask_default=default,
                       **extra)
    print(name)
    return 0


def cmd_lessons(pool, args):
    name = args.name
    if args.layer == "project":
        if name not in (None, "project"):
            raise osx.OSFailure("--layer project takes no --name other than 'project'")
        name = "project"
    elif args.layer == "role" and name not in memory.ROLES:
        raise osx.OSFailure("--name for role must be one of: %s" % ", ".join(memory.ROLES))
    elif not name:
        raise osx.OSFailure("--name is required for --layer %s" % args.layer)
    try:
        texts = memory.bullets(args.file)
    except (OSError, UnicodeDecodeError) as exc:
        raise osx.OSFailure("cannot read %s: %s" % (args.file, exc))
    if not texts:
        raise osx.OSFailure("%s has no bullet line" % args.file)
    n = pool.update(lambda tx: memory.import_lessons(tx, texts, args.layer, name, args.file),
                    "memory: %d lesson(s) imported from %s" % (len(texts), args.file))
    print("queued %d lessons for %s" % (n, memory.rel(args.layer, name)))
    return 0


def cmd_release(pool, cfg, args):
    """Re-run the release of a landed group the way the controller does at landing; once, no
    retry, no rollback. The outcome goes on the group and in a page. The group's job is claimed
    first, in one pool write that refuses while a release job of the group lives (this process's
    stamp is the job until the run ends), so the controller or a second CLI run cannot start the
    same release meanwhile; core.release.run's project lock keeps any other release out."""
    gid = args.group
    cfg.require_release()
    before = set(pool.snapshot().inbox)
    mine = {"kind": "release", "stamp": osx.stamp(), "out": None, "by": "tickets release"}   # controller/release.CLI_CLAIM

    def claim(tx):
        g = tx.data.groups.get(gid)
        if not g:
            raise osx.OSFailure("no group %s" % gid)
        job = g.get("job") or {}
        if job.get("kind") == "release" and not osx.stamp_dead(job.get("stamp"), grace_seconds=6 * 3600):
            return dict(job.get("stamp") or {}, busy=True)
        if g.get("state") != "landed" or not g.get("landed_sha"):
            raise osx.OSFailure("group %s is %s, not landed; only a landed group is released" % (gid, g.get("state")))
        if g.get("release") == "ok" and not args.again:
            raise osx.OSFailure("group %s is already released; --again runs the release once more" % gid)
        g["job"] = mine
        tx.put_group(g)
        return dict(g)
    g = pool.update(claim, "group %s: release re-run claimed" % gid)
    if g.get("busy"):
        print("group %s: its release is still running (pid %s, started %s); wait for its page" % (
            gid, g.get("pid"), g.get("started")), file=sys.stderr)
        return 2
    sha = g["landed_sha"]

    def unclaim(tx):
        grp = tx.data.groups[gid]
        if (grp.get("job") or {}).get("stamp") == mine["stamp"]:
            grp.pop("job", None)
            event(grp, "release re-run stopped before its outcome")
            tx.put_group(grp)
    try:
        ok, text = release.run(cfg, g, sha)
    except BaseException:
        try:
            pool.update(unclaim, "group %s: release re-run stopped" % gid)
        except Exception:   # noqa: BLE001 - the stamp dies with this process; the controller reads it then
            pass
        raise
    rel_log = release.log_path(cfg, gid)

    def change(tx):
        grp = tx.data.groups[gid]
        grp["release"] = "ok" if ok else "failed"
        grp["release_log"] = rel_log
        grp.pop("job", None)
        event(grp, "release re-run: %s" % ("ok" if ok else "failed"), **({"by": args.by} if args.by else {}))
        tx.put_group(grp)
        ack_in(tx, args.page, args.by, "release", "")
        close_pages(tx, gid, "tickets release", before)
    pool.update(change, "group %s: release re-run (%s)" % (gid, "ok" if ok else "failed"))
    if ok:
        pool.report("landed", gid, release.with_checkout("group %s released (re-run): #%s (%s); release log: %s" % (
            gid, ", #".join(g.get("members") or []), sha[:12], rel_log), cfg, gid, sha))
        print("group %s released" % gid)
        return 0
    stage = release.staged_failure(text)
    pool.report("decision", gid, release.with_checkout("group %s (%s): the re-run release %s (release log: %s):\n%s" % (
                gid, sha[:12], "failed - not retried, not rolled back" if stage is None
                else "stopped at stage %s - not retried" % stage, rel_log, release.failure_text(rel_log, text)),
                cfg, gid, sha),
                **pages.ask(
                    "%s is in %s (%s) but its release failed: leave it for now, or run the release again?" % (
                        gid, cfg.main_branch, sha[:12]),
                    [pages.option("ack", "nothing is run now; %s stays landed with its release failed until `actl tickets release %s`" % (gid, gid)),
                     pages.option("release", "runs the release once more on %s; its outcome is a new page" % sha[:12])],
                    "the release log says why it failed, and a re-run before that cause is fixed fails the same way"))
    print("group %s: release failed\n%s" % (gid, text), file=sys.stderr)
    return 1


def cmd_login_ok(pool, args):
    """Clear the needs_login record of a program and its no_credit records (the machine-wide file
    decides whether runs start), then ack this project's env pages about them. An account id
    '<cli>/<name>' is the record key itself: only the records under exactly that key (#188). A
    no_credit record also matches its wrapper member's name or its whole command (#33)."""
    cli, _, rest = args.command.partition("/")
    account = cli in accounts.CLIS and bool(rest)
    name = args.command if account else os.path.basename(args.command)
    by = args.by or "tickets login-ok"
    login = cooldown.clear_login(name)
    credit = cooldown.clear_credit(args.command, exact=account)
    if not (login or credit):
        # issue #79: nothing waits, but its login / credit pages may still be open (the record went
        # by a probe, another project's login-ok, or an older devloop): close them, saying so
        stale = pool.update(lambda tx: _close_env_pages(tx, name, [], {name}, by),
                            "%s: stale login / credit pages closed" % name)
        if stale:
            print("%s is not waiting for a login or credit; closed its stale page(s): %s" % (name, ", ".join(stale)))
            return 0
        waiting = ", ".join(cooldown.login_names()) or "none"
        broke = cooldown.credit_names()
        if broke:
            print("tickets: %s is not waiting for a login or credit (waiting for a login: %s; no credit: %s)"
                  % (name, waiting, ", ".join(broke)), file=sys.stderr)
        else:
            print("tickets: %s is not waiting for a login (waiting for a login: %s)" % (name, waiting),
                  file=sys.stderr)
        return 2
    keys = ({name} if login else set()) | set(credit)
    pool.update(lambda tx: _close_env_pages(tx, name, credit, keys, by), "%s: login marked ok" % name)
    print("%s: login marked ok" % name)
    return 0


def _close_env_pages(tx, name, credit, keys, by):
    """Inside login-ok's write: ack the env pages login-<name>, human-<name> and credit-<name> (also
    the legacy pages of a program's basename, such as credit-claude, issue #79), credit-<page> of
    each cleared no_credit record's page in `credit`, and the parked tickets' pages
    (_close_parked_env_pages). Returns the names of the pages it closed."""
    done = []
    for ref in ["login-" + name, "human-" + name, "credit-" + name] + ["credit-" + p for p in credit if p != name]:
        done += close_pages(tx, ref, by)
    return done + _close_parked_env_pages(tx, keys, name, by)


def _waits_on(mark, keys, name):
    """True when a ticket's 'parked' mark names one of the cleared cooldown record `keys` (or a
    command whose basename is `name`); a mark written before it carried 'commands' is matched by
    the login-ok line its text names."""
    if not isinstance(mark, dict):
        return False
    commands = mark.get("commands")
    if isinstance(commands, list):
        return any(str(c) in keys or os.path.basename(str(c)) == name for c in commands)
    text = str(mark.get("text") or "")
    return any("login-ok %s" % k in text for k in keys | {name})


def _close_parked_env_pages(tx, keys, name, by):
    """Inside login-ok's write: ack the unread env pages of the tickets whose 'parked' mark waits on
    a command login-ok just cleared (the issuer's 'handed off ... parked' page: one per parked chain,
    "parked-<role>" (#99), or, from an older devloop, one per ticket). Returns their names."""
    done = []
    for ident, t in sorted(tx.data.tickets.items()):
        if not _waits_on(t.get("parked"), keys, name):
            continue
        refs = {str(ident), "parked-%s" % (t.get("parked") or {}).get("role")}
        env = [n for n, row in tx.data.inbox.items()
               if row.get("kind") == "env" and str(row.get("ref")) in refs and not row.get("acked")]
        for ref in sorted(refs):
            if env:
                done += close_pages(tx, ref, by, names=env)
    return done


def cmd_approve(pool, args):
    """Record the user's approval of #N's hard_block stop as listed on page P and re-queue #N (the
    transition `tickets ready N` makes); every check runs inside the one pool write."""
    ident, page, by, reason = args.id, args.page, args.by, args.reason

    def change(tx):
        if not _is_ticket_id(ident):
            raise osx.OSFailure("approve is for a ticket N, not for %s" % ident)
        if not reason.strip():
            raise osx.OSFailure("--reason is blank; say why the user approves")
        t = tx.data.tickets.get(str(ident))
        if t is None:
            raise osx.OSFailure("no ticket %s in the pool" % ident)
        stop = t.get("stuck") or {}
        hb = stop.get("hard_block")
        if t.get("state") != "stuck" or stop.get("reason") != "hard_block" or not isinstance(hb, dict):
            raise osx.OSFailure("#%s is %s, not stuck on hard_block; approve is only for a hard_block stop"
                                % (ident, shown_state(t.get("state"))))
        row = tx.data.inbox.get(page)
        if row is None:
            raise osx.OSFailure("no page %s in the inbox" % page)
        if str(row.get("ref")) != str(ident):
            raise osx.OSFailure("page %s is about %s, not #%s" % (page, row.get("ref"), ident))
        listed = row.get("hard_block")
        if not isinstance(listed, dict):
            raise osx.OSFailure("page %s lists no hard_block hits; ready #%s once so it stops again with a "
                                "hit list" % (page, ident))
        if listed.get("fingerprint") != hb.get("fingerprint"):
            raise osx.OSFailure("page %s does not show #%s's current hard_block stop (fingerprints differ)"
                                % (page, ident))
        at = osx.now()
        t["approval"] = {"by": by, "at": at, "reason": reason, "page": page, "fingerprint": hb.get("fingerprint"),
                         "paths": hb.get("paths"), "lines": hb.get("lines")}
        t["approval_pending"] = True   # ends when the approved change merges or is left (ticket_issuer.approval_pending)
        t["state"] = "ready"
        t["round"], t["stuck"], t["run"] = 0, None, None
        t.pop("parked", None)
        dagedit.back_to_ready(tx, t, reason)
        event(t, "hard_block approved", by=by, reason=reason, page=page, fingerprint=hb.get("fingerprint"))
        tx.put_ticket(t)
        ack_in(tx, page, by, "approve", reason)
        close_pages(tx, ident, "tickets approve")
        return t
    t = pool.update(change, "#%s: hard_block approved (main)" % ident)
    print("#%s approved: its change as page %s listed it may merge; it is ready" % (ident, page))
    dagedit.print_place_hint(pool.snapshot(), ident)
    return 0


def cmd_handoff(pool, args):
    """Ask the issuer of running ticket N to hand it off (ticket_issuer.Issuer.hand_off): one
    'handoff' request mark and one event, every check inside the one pool write. `--fresh` puts
    "fresh": true into both: the issuer restarts the ticket from its target's head instead
    (ticket_issuer.Issuer.fresh_restart)."""
    ident, reason, by = args.id, args.reason or "", args.by
    fresh = {"fresh": True} if args.fresh else {}

    def change(tx):
        if not _is_ticket_id(ident):
            raise osx.OSFailure("handoff is for a ticket N, not for %s" % ident)
        t = tx.data.tickets.get(str(ident))
        if t is None:
            raise osx.OSFailure("no ticket %s in the pool" % ident)
        if t.get("state") != "running":
            raise osx.OSFailure("#%s is %s, not running; only a running ticket is handed off"
                                % (ident, shown_state(t.get("state"))))
        if t.get("handoff"):
            raise osx.OSFailure("#%s already has a handoff request (at %s)" % (ident, t["handoff"].get("at")))
        t["handoff"] = dict({"at": osx.now(), "reason": reason}, **({"by": by} if by else {}), **fresh)
        event(t, "handoff requested", reason=reason, **({"by": by} if by else {}), **fresh)
        tx.put_ticket(t)
        return t
    t = pool.update(change, "#%s: %s requested (main)" % (ident, "fresh restart" if fresh else "handoff"))
    if fresh:
        print("#%s: fresh restart requested; its issuer (run %s) drops t/%s and t/%s-cases at its next "
              "check point (kept under refs/devloop/dropped/) and exits 4" % (ident, t.get("run"), ident, ident))
        return 0
    print("#%s: handoff requested; its issuer (run %s) hands it off at its next check point and exits 4"
          % (ident, t.get("run")))
    return 0


def _n(value):
    return "unknown" if value is None else format(value, ",")


def _usd(value):
    return "unknown" if value is None else "$%.2f" % value


def cmd_usage(pool, args):
    """The #73 usage numbers (board_data.usage_breakdown, the same as api/usage's "breakdown"): per
    request, per landed ticket, per role, turns and peak context per run, the largest tool results.
    --days N keeps the cost rows of the last N days; --json prints the numbers as JSON."""
    import board_data
    since = time.time() - args.days * 86400 if args.days is not None else None
    data = board_data.usage_breakdown(pool.snapshot(), since=since, top=args.top)
    if args.json:
        print(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
        return 0
    print("tokens = %s%s" % (data["tokens_measure"], "; rows since %s" % data["since"] if data["since"] else ""))
    print("\nper request (most tokens first):")
    print("  %-26s %7s %6s %5s %15s %9s  %s" % ("request", "tickets", "landed", "runs", "tokens", "usd", "text"))
    for e in data["requests"][:args.top]:
        print("  %-26s %7d %6d %5d %15s %9s  %s" % (e["request"], e["tickets"], e["landed"], e["runs"],
                                                   _n(e["tokens"]), _usd(e["usd"]), e["text"][:60]))
    if len(data["requests"]) > args.top:
        print("  … %d more (--top N, or --json)" % (len(data["requests"]) - args.top))
    landed = data["landed"]
    print("\nlanded tickets: %d, tokens %s (%s per ticket), %s (%s per ticket)%s" % (
        landed["tickets"], _n(landed["tokens"]), _n(landed["tokens_per_ticket"]), _usd(landed["usd"]),
        _usd(landed["usd_per_ticket"]),
        ", %d without tokens" % landed["unknown_tickets"] if landed["unknown_tickets"] else ""))
    for x in landed["top"]:
        print("  #%-6s %15s %9s  %s" % (x["id"], _n(x["tokens"]), _usd(x["usd"]), x["title"]))
    print("\nper role:")
    print("  %-18s %5s %15s %9s %11s %9s %13s %13s" % ("role", "runs", "tokens", "usd", "turns mean", "turns max",
                                                       "peak ctx mean", "peak ctx max"))
    for name, r in list(data["roles"].items()) + [("(all runs)", data["runs"])]:
        print("  %-18s %5d %15s %9s %11s %9s %13s %13s" % (
            name, r["runs"], _n(r["tokens"]), _usd(r["usd"]),
            "unknown" if r["turns_mean"] is None else r["turns_mean"], _n(r["turns_max"]),
            _n(r["peak_context_mean"]), _n(r["peak_context_max"])))
    print("\nlargest tool results:")
    if not data["largest_tool_results"]:
        print("  none recorded")
    for x in data["largest_tool_results"]:
        print("  %12s B  %-18s %-16s %s %s" % (_n(x["bytes"]), x["tool"] or "unknown", x["role"] or "unknown",
                                               x["owner"], x["at"] or ""))
    print("\noutside any request (groups, memory runs, other pages): %d runs, tokens %s, %s" % (
        data["outside_requests"]["runs"], _n(data["outside_requests"]["tokens"]),
        _usd(data["outside_requests"]["usd"])))
    return 0


ANSWERS = ("ack", "ready", "cancel", "rerun", "release", "approve")   # commands that need --by (#92)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("show")
    p.add_argument("id")
    p = sub.add_parser("ready")
    p.add_argument("id")
    p.add_argument("--why", default="")
    p.add_argument("--note", default=None)
    p.add_argument("--by", default=None)
    p.add_argument("--page", default=None)
    p.add_argument("--via", choices=("main", "web"), default="main")
    p.add_argument("--allow-test", action="append", default=None, metavar="PATH[::Name]",
                   help="a group only: the group's fixer may rewrite this test file (PATH), this case (PATH::T<id>Acceptance) "
                        "or this plain test's file outside its acceptance cases (PATH::TestName); it must be on the "
                        "group's branch (Q1, #87)")
    p = sub.add_parser("cancel")
    p.add_argument("id")
    p.add_argument("--why", default="")
    p.add_argument("--by", default=None)
    p.add_argument("--page", default=None)
    p = sub.add_parser("rerun")
    p.add_argument("id")
    p.add_argument("--why", default="")
    p.add_argument("--by", default=None)
    p.add_argument("--page", default=None)
    p = sub.add_parser("inbox")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("wait")
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--kind", default=None)
    p = sub.add_parser("ack")
    p.add_argument("page", nargs="?")
    p.add_argument("--all", action="store_true")
    p.add_argument("--by", default=None)
    p.add_argument("--answer", default=None, help="a question of the main session: the changed answer")
    p.add_argument("--via", default=None, help="web when the board runs it: a main-session page is refused")
    p = sub.add_parser("lessons")
    p.add_argument("--layer", required=True, choices=memory.LAYERS)
    p.add_argument("--name")
    p.add_argument("--file", required=True)
    p = sub.add_parser("release")
    p.add_argument("group")
    p.add_argument("--again", action="store_true")
    p.add_argument("--by", default=None)
    p.add_argument("--page", default=None)
    p = sub.add_parser("login-ok")
    p.add_argument("command")
    p.add_argument("--by", default=None)
    p = sub.add_parser("approve")
    p.add_argument("id")
    p.add_argument("--page", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--by", default=None)
    p = sub.add_parser("handoff")
    p.add_argument("id")
    p.add_argument("--reason", default="")
    p.add_argument("--by", default=None)
    p.add_argument("--fresh", action="store_true")
    p = sub.add_parser("ask")
    p.add_argument("--question", required=True)
    p.add_argument("--default", required=True)
    p.add_argument("--ref", default=None)
    p = sub.add_parser("usage")
    p.add_argument("--days", type=float, default=None)
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd in ANSWERS and not (args.by or "").strip():
        print("tickets: %s needs --by NAME: who gave this answer (the page records it)" % args.cmd, file=sys.stderr)
        return 2
    try:
        cfg = Config()
        pool = pool_for(cfg)
        if args.cmd == "init":
            pool.init()
            memory.seed(cfg, pool, memory.chain_models(cfg))
            ignored = memory.ignore(cfg)
            if ignored:
                print("added %s to %s" % (ignored, os.path.join(cfg.root, ".gitignore")))
            print("pool ready at %s" % pool.path)
            return 0
        if args.cmd == "ready" and (args.note is not None or args.allow_test) and _is_ticket_id(args.id):
            print("tickets: --note and --allow-test are for a group (ready g<N> ...), not for ticket %s" % args.id,
                  file=sys.stderr)
            return 2
        if args.cmd == "ready" and not _is_ticket_id(args.id):
            return cmd_ready_group(pool, cfg, args.id, args.why, args.note, args.by, args.page, args.via,
                                   allow_tests=args.allow_test)
        if args.cmd == "cancel" and not _is_ticket_id(args.id):
            return cmd_cancel_group(pool, args.id, args.why, args.by, args.page, cfg=cfg)
        if args.cmd == "rerun":
            if _is_ticket_id(args.id):
                print("tickets: rerun is for a group g<N>, not for ticket %s" % args.id, file=sys.stderr)
                return 2
            return cmd_rerun_group(pool, args.id, args.why, args.by, args.page)
        if args.cmd == "release":
            return cmd_release(pool, cfg, args)
        if args.cmd == "login-ok":
            return cmd_login_ok(pool, args)
        if args.cmd == "approve":
            return cmd_approve(pool, args)
        if args.cmd == "handoff":
            return cmd_handoff(pool, args)
        if args.cmd == "wait":
            return cmd_wait(pool, args, cfg.poll_seconds)
        return {"list": lambda p, a: cmd_list(p, a, cfg), "show": cmd_show, "inbox": cmd_inbox,
                "ack": lambda p, a: cmd_ack(p, a, cfg), "ask": cmd_ask, "lessons": cmd_lessons,
                "usage": cmd_usage,
                "ready": lambda p, a: _set(p, a.id, "ready", a.why, a.by, a.page),
                "cancel": lambda p, a: _set(p, a.id, "cancelled", a.why, a.by, a.page)}[args.cmd](pool, args)
    except osx.OSFailure as exc:
        print("tickets: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
