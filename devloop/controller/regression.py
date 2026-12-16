"""Tick step 2, a group's regression and fix rounds: starting regression.py / auto_fixer.py as
detached jobs, reading what they left, and the flaky lines of the pages that follow."""

import binascii
import os
import signal
import time

from core import cases, chain, osx, pages, ticketlock
from core.pool import event, page_in

from .common import GIB, LOOP, Stop, _first_line

CLAIM_ENV = "DEVLOOP_FIXER_CLAIM"   # auto_fixer.CLAIM_ENV: the fixer's claim, also its job's `claim` (#70)
STEPPED_ASIDE = 5                   # auto_fixer exit: another fixer held the lock, or the round was not current
VERIFY_AGAIN = 6                    # auto_fixer exit: the branch moved past the measured sha, no agent ran (#69)
CLEAN_MERGED = 7                    # auto_fixer exit: a main-moved round's merge was git's own and green (#74)
PROMPT_TOO_LARGE = 8                # auto_fixer exit: the fixer's or merger's prompt is abnormally large (D-147)
NOTHING_KEPT = 9                    # auto_fixer exit: the agent ran, the round kept nothing, branch unchanged (F-16)


def flaky_entries(g):
    """{id: message} of every id of the group's flaky events, first appearance first."""
    seen = {}
    for row in g.get("history") or []:
        if str(row.get("event") or "").startswith("flaky:"):
            for item in row.get("flaky") or []:
                if isinstance(item, dict) and item.get("id") not in seen:
                    seen[item.get("id")] = item.get("message")
    return seen


def red_stage(report):
    """0 when a red regression report stopped at quick (summary "quick: ..."), else 1 (full).
    Failure counts compare only within one stage: a round that turns quick green lets full run,
    which may fail more cases without the round having made anything worse (#31)."""
    return 0 if str(report.get("summary") or "").startswith("quick: ") else 1


def flaky_line(g, fix=None):
    """The page line naming every id of the group's flaky events once (first appearance first),
    or "" when its history holds none; the machine pressure its events recorded (#89) follows as
    ' - measured under pressure: <sentence>', and `fix` (issue #2) as ' - fix ticket: <fix>'."""
    seen = flaky_entries(g)
    if not seen:
        return ""
    pressure = []
    for row in g.get("history") or []:
        if str(row.get("event") or "").startswith("flaky:") and row.get("pressure") and row["pressure"] not in pressure:
            pressure.append(row["pressure"])
    return "flaky (passed when run again): " + "; ".join(
        str(ident) + ("" if msg is None else " (%s)" % _first_line(str(msg)))
        for ident, msg in seen.items()) + ("" if not pressure else " - measured under pressure: " + "; ".join(pressure)) \
        + ("" if fix is None else " - fix ticket: " + fix)


def with_flaky(text, g, fix=None):
    """`text` plus the group's flaky line and (issue #58) the line of the test files its fixer
    changed because a member ticket redefines what they asserted, each only when it has one."""
    lines = [text] + [x for x in (flaky_line(g, fix), cases.fixer_edits_line(g)) if x]
    return "\n".join(lines)


class RegressionMixin:
    """Controller step 2, regressions and fix rounds; mixed into ticket_controller.Controller."""

    def start_regression(self, g):
        out = self._regression_out(g["id"])
        argv = ["python3", os.path.join(LOOP, "regression.py"), "--branch", g["branch"], "--out", out]
        self._start_job(g["id"], "regression", argv, out)

    def _regression_out(self, gid, kind="regression"):
        """A fresh report path result-<seconds>[-<n>].json: a fix round's base report (fix_report)
        must survive the next regression even when both start within the same second (#74)."""
        folder, stamp = self.cfg.runs_dir(kind, gid), int(time.time())
        out, n = os.path.join(folder, "result-%d.json" % stamp), 1
        while os.path.exists(out):
            out, n = os.path.join(folder, "result-%d-%d.json" % (stamp, n)), n + 1
        return out

    def start_fixer(self, gid, report_path, rnd):
        """Start auto_fixer for fix round `rnd` from `report_path`, with a fresh claim (#70) in its
        environment and on its job. It waits (fix_retry, the round not counted yet) while memory is
        short, while a restart on new code waits, and while an earlier fixer of the group still
        holds the group's fixer lock (#70: one fixer per group), while the stable default sandbox
        cannot be used (#48), and while the project is not
        runnable (D-146, F-09: a red regression collected then starts its round after the repair)."""
        if self.blocked_by:
            self.set_group(gid, "pr", "fix round %d waits: the project is not runnable (D-146)" % rnd,
                           fix_retry=True, fix_report=report_path, fix_round=rnd - 1)
            return
        avail = self.memory_short()
        if avail is not None:                   # #145: the fix_retry path of advance_groups starts it later
            self.set_group(gid, "pr", "fix round %d waits: memory short (%.1f GiB available)" % (rnd, avail / GIB),
                           fix_retry=True, fix_report=report_path, fix_round=rnd - 1)
            return
        if self.sandbox_why is not None:        # #48: started once the sandbox can be used (fix_retry)
            self.set_group(gid, "pr", "fix round %d waits: no agent can start (devloop.sandbox, see the env "
                           "page sandbox)" % rnd, fix_retry=True, fix_report=report_path, fix_round=rnd - 1)
            return
        if self.restart_to is not None:         # #227: the restarted controller starts it (fix_retry)
            self.set_group(gid, "pr", "fix round %d waits: restart on KeepDAG %s"
                           % (rnd, self.restart_to[:12]),
                           fix_retry=True, fix_report=report_path, fix_round=rnd - 1)
            return
        if ticketlock.fixer_held(self.cfg, gid):  # #70: the earlier fixer steps aside at its next check
            self.set_group(gid, "pr", "fix round %d waits: an earlier fixer of %s still holds %s"
                           % (rnd, gid, ticketlock.fixer_path(self.cfg, gid)),
                           fix_retry=True, fix_report=report_path, fix_round=rnd - 1)
            return
        argv = ["python3", os.path.join(LOOP, "auto_fixer.py"), "--group", gid, "--report", report_path,
                "--round", str(rnd)]
        claim = "%s-r%d-%s" % (gid, rnd, binascii.hexlify(os.urandom(6)).decode())
        self._start_job(gid, "fixer", argv, report_path, state="fixing", before="fix round %d" % rnd,
                        drop=("fix_retry", "paused", "waiting"), claim=claim, fix_round=rnd,
                        fix_report=report_path)

    def _start_job(self, gid, kind, argv, out, state=None, before=None, drop=None, claim=None, **fields):
        """Spawn first, then one group write; a failed spawn writes nothing, a failed write stops
        the spawned job. `claim` (a fixer's, #70) goes into the job's environment and onto its job."""
        log = os.path.join(self.cfg.runs_dir(kind, gid), "%s.log" % kind)
        env = self.cfg.env(**({CLAIM_ENV: claim} if claim else {}))
        proc = osx.spawn(argv, cwd=self.cfg.root, env=env, log_path=log)
        key = "%s:%s" % (kind, gid)
        self.children[key] = proc
        stamp = {"pid": proc.pid, "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()}
        if drop is None:
            drop = ("paused",) if kind == "regression" else ()
        job = {"kind": kind, "stamp": stamp, "out": out}
        if claim:
            job["claim"] = claim
        try:
            self.set_group(gid, state, "%s started" % kind, job=job,
                           drop=drop, superseded=True, before=before, **fields)
        except BaseException:                   # no job names it: stop it rather than lose track of it
            self.drop_child(key)
            raise

    def pause(self, gid, reason, text, page=None):
        """Mark a group whose environment broke; a --forever controller leaves it alone until
        `tickets.py rerun gN` removes the mark. `page(tx)`: its page, in the same commit (audit F3)."""
        mark = {"reason": reason, "at": osx.now(), "text": str(text or "")[:2000]}
        return self.set_group(gid, None, "paused: %s" % reason, paused=mark, page=page)

    def _env_page_text(self, gid):
        rows = [(name, row) for name, row in self.pool.snapshot().inbox.items()
                if row.get("kind") == "env" and row.get("ref") == gid]
        return sorted(rows)[-1][1].get("text") if rows else ""

    def job_fate(self, gid, job, rc):
        """What happened to a regression that wrote no result: rc None (adopted and gone), the
        signal that killed it, or its exit code; then its log's last non-empty line."""
        stamp = job.get("stamp") or {}
        if rc is None:
            text = ("regression.py (pid %s, started %s) is no longer running and wrote no result; "
                    "it was not this controller's child, so its exit status is unknown"
                    % (stamp.get("pid"), stamp.get("started")))
        elif rc < 0:
            try:
                name = signal.Signals(-rc).name
            except ValueError:
                name = "signal"
            text = ("regression.py (pid %s) was killed by signal %s (%d) before it wrote a result"
                    % (stamp.get("pid"), name, -rc))
        else:
            text = "regression.py (pid %s) exited with rc %s without writing a result" % (stamp.get("pid"), rc)
        log = os.path.abspath(os.path.join(self.cfg.runs_dir("regression", gid), "regression.log"))
        try:
            with open(log, errors="replace") as fh:
                lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            lines = []
        return "%s; log %s: %s" % (text, log, lines[-1] if lines else "(empty)")

    def after_regression(self, gid, job, rc):
        report = {}
        try:
            report = osx.read_json(job.get("out"), {}) or {}
        except osx.OSFailure:
            report = {}
        if not isinstance(report.get("summary"), str):
            report = dict(report, summary=self.job_fate(gid, job, rc))
        status = report.get("status") or "unmeasured"
        flaky = report.get("flaky") if isinstance(report.get("flaky"), list) else []
        if flaky:
            pressure = []
            for f in flaky:
                if isinstance(f, dict) and f.get("pressure") and f["pressure"] not in pressure:
                    pressure.append(f["pressure"])

            def note(tx):
                grp = tx.data.groups[gid]
                event(grp, "flaky: %s passed when run again" % ", ".join(
                    str(f.get("id") if isinstance(f, dict) else f) for f in flaky), flaky=flaky,
                    **({"pressure": "; ".join(pressure)} if pressure else {}))
                tx.put_group(grp)
            self.pool.update(note, "group %s: flaky" % gid)
        red = {} if status in ("green", "env", "unmeasured") else {"red_sha": report.get("sha") or self.repo.sha(
            "refs/heads/" + str(self.pool.snapshot().groups[gid].get("branch")))}
        g = self.set_group(gid, None, "regression %s" % status, job=None, drop=("red_sha",) if not red else (),
                           last_regression=report.get("summary"), **red)
        if status == "green":
            if self.repo.sha(g["branch"]) != report.get("sha"):
                return                          # branch moved while testing: test again
            self.set_group(gid, "verified", "regression green", verified_sha=report["sha"], drop=("no_regression",))
            if self.blocked_by:
                return                          # D-146, F-09: advance_groups lands it once the project is runnable
            self.land(self.pool.snapshot().groups[gid])
            return
        if status in ("env", "unmeasured"):
            kind = "env" if status == "env" else "decision"
            self.pause(gid, status, report.get("summary"), page=lambda tx: page_in(
                tx, kind, gid, "group %s: regression %s - %s. Fix the environment, then run "
                "`actl tickets rerun %s` (on the board: 環境修好了,重跑); a controller "
                "without --forever: run it again." % (gid, status, report.get("summary"), gid),
                **pages.ask(
                    "%s: the regression did not run (%s): verify it again once the environment is fixed?" % (gid, status),
                    [pages.option("rerun", "the controller verifies %s again (a --forever controller at its next tick); fix the environment first" % gid),
                     pages.option("ack", "the page goes away; %s stays paused until `actl tickets rerun %s`" % (gid, gid))],
                    "the regression measured nothing, so nothing is known to be wrong with %s's tickets" % gid)))
            if not self.forever:
                raise Stop(3, "regression %s" % status)
            return
        rnd = int(g.get("fix_round") or 0)
        if not self.rules.fixer:                # D-114: a regression started before the switch to explore
            name = self.rules.phase
            self.set_group(gid, "stuck", "red; no fixer in phase %s" % name, page=lambda tx: page_in(
                tx, "decision", gid, chain.with_behind(with_flaky(
                    "group %s is red and phase %s runs no fixer:\n%s" % (gid, name, report.get("summary")),
                    g, None), tx.data, gid), **self.red_ask(gid, rnd)))
            return
        if self.drop_redder_round(g, report):
            return
        if rnd >= self.cfg.max_rounds:
            fix = self.flaky_fix(g, self.repo.sha(g["branch"]))   # before: the stuck write carries its page (F3)
            self.set_group(gid, "stuck", "red after %d fix rounds" % rnd, page=lambda tx: page_in(
                tx, "decision", gid, chain.with_behind(with_flaky("group %s is still red after %d fix rounds:\n%s" % (
                    gid, rnd, report.get("summary")), g, fix), tx.data, gid), **self.red_ask(gid, rnd)))
            return
        self.start_fixer(gid, job["out"], rnd + 1)

    @staticmethod
    def cancel_consequence(gid):
        return ("%s's ready and merged tickets are cancelled (bringing them back takes new tickets); "
                "the branch is kept" % gid)

    def red_ask(self, gid, rnd):
        return pages.ask(
            "%s is still red after %d fix rounds: verify it again with your note, or cancel it?" % (gid, rnd),
            [pages.option("group-ready", "fix rounds go back to 0 and every later fixer of %s gets your note as the user's ruling" % gid),
             pages.option("group-cancel", self.cancel_consequence(gid))],
            "the merged tickets and the branch are kept, and your note is the one thing the next rounds have that the last %d did not" % rnd)

    def drop_redder_round(self, g, report):
        """The red regression `report` measured the branch right after a fix round (its sha is the
        round's fix_end_sha) and is redder than the red report the round started from (red at quick
        after a red full, or red at the same stage with more failing cases; red_stage): keep
        the round's head under refs/devloop/dropped/<gid>-r<N>, compare-and-swap the branch back to
        fix_start_sha, and start the next round from the old report (no regression: the branch is
        back at the head that report measured), or at devloop.max_rounds a stuck group and a
        decision page. Returns True when the round was dropped; a lost swap resets nothing."""
        gid, rnd = g["id"], int(g.get("fix_round") or 0)
        start, end, base_path = g.get("fix_start_sha"), g.get("fix_end_sha"), g.get("fix_report")
        if not (start and end and base_path) or report.get("status") != "red" or report.get("sha") != end:
            return False
        try:
            base = osx.read_json(base_path, {}) or {}
        except osx.OSFailure:
            return False
        if base.get("status") != "red":
            return False
        before, after = len(base.get("failures") or []), len(report.get("failures") or [])
        if red_stage(report) > red_stage(base):
            return False                        # #31: quick went green and full ran: progress
        if red_stage(report) == red_stage(base) and after <= before:
            return False
        head = report["sha"]
        ref = "refs/devloop/dropped/%s-r%d" % (gid, rnd)
        if not self.repo.run("update-ref", ref, head, check=False).ok:
            return False
        dropped = self.repo.out("rev-list", "--reverse", "%s..%s" % (start, head)).split()
        if not self.repo.move_ref(g["branch"], start, head):
            self.repo.run("update-ref", "-d", ref, head, check=False)
            return False                        # the branch moved: the next round starts from this report

        def change(tx):
            group = tx.data.groups[gid]
            event(group, "fix round %d dropped: %d failing after it, %d before" % (rnd, after, before),
                  dropped=dropped, ref=ref, failing_before=before, failing_after=after)
            tx.put_group(group)
        self.pool.update(change, "group %s: fix round %d dropped" % (gid, rnd))
        if rnd < self.cfg.max_rounds:
            self.start_fixer(gid, base_path, rnd + 1)
            return True
        fix = self.flaky_fix(g, self.repo.sha(g["branch"]))   # before: the stuck write carries its page (F3)
        self.set_group(gid, "stuck", "red after %d fix rounds" % rnd, page=lambda tx: page_in(
            tx, "decision", gid, chain.with_behind(with_flaky("group %s is still red after %d fix rounds; the last round made it "
                                                              "redder (%d -> %d failing) and was dropped (%s):\n%s" % (
                                                                  gid, rnd, before, after, ref, base.get("summary")), g, fix),
                                                   tx.data, gid), **self.red_ask(gid, rnd)))
        return True

    def after_fixer(self, gid, rc):
        """What a fix round's auto_fixer left. Not counted (fix_round back by one, #68 / #69): a
        fixer that stepped aside (rc 5: the next tick starts the same round again once the group's
        fixer lock is free), one that found the branch moved past the measured sha (rc 6: the group
        is verified again), one that ended (any rc, or gone) while its round waited for quota or a
        login with the branch still at the round's fix_start_sha (the same round starts again), and
        one that never marked its agent (fixer_did_not_run; checked after the wait, F-06: the mark
        is written once a command really started), and one whose fixer's or merger's prompt was
        abnormally large (rc 8, prompt_too_large, D-147). Otherwise the round counts: rc 3 stops
        the group, rc 9 (the round kept nothing, F-16) starts the next round from the same report
        without a regression (kept_nothing), any other rc verifies again."""
        g = self.pool.snapshot().groups.get(gid) or {}
        rnd = int(g.get("fix_round") or 0)
        if rc == STEPPED_ASIDE:
            self.set_group(gid, "pr", "fix round %d not counted: its fixer stepped aside (rc %d); the round "
                           "starts again" % (rnd, rc), job=None, fix_round=max(0, rnd - 1), fix_retry=True,
                           drop=("waiting",))
            return
        if rc == CLEAN_MERGED:
            self.set_group(gid, "pr", "fix round %d not counted: main was merged into %s by git, cleanly, and the "
                           "merged tickets' own tests passed on it (#74); verify again" % (rnd, g.get("branch")),
                           job=None, fix_round=max(0, rnd - 1), drop=("fix_retry", "waiting"))
            return
        if rc == VERIFY_AGAIN:
            self.set_group(gid, "pr", "fix round %d not counted: %s moved past the sha its regression measured "
                           "before the fixer committed anything; verify again" % (rnd, g.get("branch")),
                           job=None, fix_round=max(0, rnd - 1), drop=("fix_retry", "waiting"))
            return
        if rc == PROMPT_TOO_LARGE:
            self.prompt_too_large(gid, rnd)
            return
        # F-06: before the mark check, since the mark is written only once a command started (a
        # fixer that ended while its chain was parked before the first start has none)
        if self.ended_waiting(g):
            self.set_group(gid, "pr", "fix round %d not counted: its fixer ended (rc %s) while the round waited "
                           "for quota or a login, before its agent changed the branch; the round starts again"
                           % (rnd, "unknown" if rc is None else rc), job=None, fix_round=max(0, rnd - 1),
                           fix_retry=True, drop=("waiting",))
            return
        if g.get("fix_agent_round") != g.get("fix_round"):
            self.fixer_did_not_run(gid, rc, rnd)
            return
        end = {"fix_end_sha": self.repo.sha(g["branch"])} if g.get("branch") else {}
        if rc == 3:
            self.set_group(gid, "stuck", "fixer needs a decision", job=None, fixer_decision=rnd,
                           drop=("waiting",), **end)
            return
        if rc == NOTHING_KEPT:
            self.kept_nothing(g, rnd, end)
            return
        self.set_group(gid, "pr", "fixer done (rc %s): verify again" % rc, job=None, drop=("waiting",), **end)

    def kept_nothing(self, g, rnd, end):
        """F-16: the fixer agent ran and its round kept nothing; the branch is where the round
        started, so a regression would measure what the round's report measured. The round counts;
        the next one starts from the same report (fix_retry), or at devloop.max_rounds the group is
        stuck with the red page."""
        gid = g["id"]
        if rnd < self.cfg.max_rounds:
            self.set_group(gid, "pr", "fix round %d kept nothing (rc %d): the next round starts from the same "
                           "report, without a regression" % (rnd, NOTHING_KEPT), job=None, fix_retry=True,
                           drop=("waiting",), **end)
            return
        report = {}
        if g.get("fix_report"):
            try:
                report = osx.read_json(g["fix_report"], {}) or {}
            except osx.OSFailure:
                pass
        fix = self.flaky_fix(g, self.repo.sha(g["branch"]))   # before: the stuck write carries its page (F3)
        self.set_group(gid, "stuck", "red after %d fix rounds" % rnd, job=None, drop=("waiting", "fix_retry"),
                       page=lambda tx: page_in(tx, "decision", gid, chain.with_behind(with_flaky(
                           "group %s is still red after %d fix rounds; the last one kept nothing:\n%s" % (
                               gid, rnd, report.get("summary") or "(no report)"), g, fix), tx.data, gid),
                           **self.red_ask(gid, rnd)), **end)

    def ended_waiting(self, g):
        """#68: the group still carries its fixer's quota/login `waiting` mark (every fix round's
        start and end drops it, so it is this round's) and its branch is at the round's
        fix_start_sha: the fixer ended during the wait and its agent changed nothing."""
        mark = g.get("waiting")
        if not isinstance(mark, dict) or mark.get("reason") != "quota":
            return False
        start = g.get("fix_start_sha")
        return bool(start and g.get("branch")) and self.repo.sha("refs/heads/" + g["branch"]) == start

    def prompt_too_large(self, gid, rnd):
        """D-147: the fixer's or the merger's prompt was abnormally large (auto_fixer exit
        PROMPT_TOO_LARGE; its decision page for the main session is written): no agent ran, the
        round is not counted, no regression starts, and the group is paused with `fix_retry` (no
        second page) until `actl tickets rerun gN`."""
        why = "fix round %d not counted: its agent's prompt is too large (see the main session's page)" % rnd
        self.set_group(gid, "pr", why, job=None, fix_round=max(0, rnd - 1), fix_retry=True, drop=("waiting",),
                       paused={"reason": "prompt", "at": osx.now(), "text": why})
        if not self.forever:
            raise Stop(3, "fix round %d of %s: the prompt is too large" % (rnd, gid))

    def fixer_did_not_run(self, gid, rc, rnd):
        """auto_fixer ended (any rc, None for an adopted job) without starting the fixer agent:
        the round is not counted, no regression starts, the group is paused with one page and
        `fix_retry` makes the next start a fixer again. For rc 86 auto_fixer's env page is the page."""
        self.set_group(gid, "pr", "fix round %d did not run (rc %s)" % (rnd, rc), job=None,
                       fix_round=max(0, rnd - 1), fix_retry=True, drop=("waiting",))
        if rc == 86:
            why = "devloop.worktree_setup failed for the fixer of %s" % gid
            self.pause(gid, "env", self._env_page_text(gid) or why)
        else:
            why = ("group %s: fix round %d did not run: auto_fixer ended (rc %s) before starting the fixer "
                   "agent: %s. The round was not counted and no regression was started. Fix the cause, "
                   "then `actl tickets rerun %s` (on the board: 環境修好了,重跑); a controller without "
                   "--forever: run it again." % (gid, rnd, "unknown" if rc is None else rc,
                                                 self._fixer_log_tail(gid), gid))
            self.pause(gid, "fixer", why, page=lambda tx: page_in(tx, "env", gid, why))
        if not self.forever:
            raise Stop(3, "fix round %d of %s did not run" % (rnd, gid))

    def _fixer_log_tail(self, gid, kind="fixer"):
        """The last non-empty line of runs/<kind>/<gid>/<kind>.log, or 'no <kind> log'."""
        path = os.path.join(self.cfg.worktree_root, "runs", kind, gid, "%s.log" % kind)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            lines = []
        return lines[-1] if lines else "no %s log" % kind
