#!/usr/bin/env python3
"""ticket_controller : the loop's only driver. No LLM; it never decides anything a script can't.

Each tick, in this order:

  1. finish jobs  - an issuer, regression or fixer that ended; read what it left in the pool (a
                    fixer that holds its group's lock has not ended, whatever its stamp says, #70)
  2. groups       - main is merged into every waiting integration branch first (#72: clean ->
                    no state change; a conflict -> the fixer once the group is due for its
                    regression); an open group whose tickets are all merged or stuck becomes a
                    PR; a stuck member that a ticket depends on directly, or that has a member
                    beside it neither merged nor cancelled, holds its open group until it is
                    decided, any other stuck member leaves with no group first (D-097); groups
                    form one chain (core/chain.py, ordered by the DAG): a PR
                    gets a regression (or a fix round) only when
                    every earlier group is landed or cancelled - a stuck group with no merged ticket holds no one; red -> auto_fixer (at most devloop.max_rounds);
                    green -> main fast-forwards to the integration branch (a main that moved
                    meanwhile is merged in and verified again), the group and its tickets are
                    written landed with release "pending", and the project's release runs as a
                    background job (release_job.py) collected in step 1 of a later tick (while
                    the pool's release.json is paused it is recorded held instead and not run,
                    one landed page per pause, core/release_pause.py); a
                    release that exits 1 (the product failed a check) has the opener open a
                    fix ticket (none while one opened this way is still open) and runs once
                    more on the same sha, and that run decides the page; a release job gone
                    without a result is failed with a page and not run again (D-080)
  3. dispatch     - a ticket's group is written when it is opened; the controller only follows
                    it. A ready ticket written before groups existed (no 'group' field) gets a
                    group of its own at the end of the chain once its dependencies can still
                    come (adoption); one that left a group or whose group is not open waits
                    for the main session (actl dag move); a ready ticket
                    is started only in its own open group, once its dependencies are in its
                    starting point (landed, or merged into the same integration branch) and,
                    with a landed one, the branch has main or does not exist yet (it is then
                    made from main); up to devloop.max_parallel at a time. A ready ticket
                    with a 'parked' mark is skipped (takes no place) while every command of
                    its role's chain in board/config.json is parked in the cooldown file
                    (core/cooldown.blocking); the start that follows drops the mark.
                    Ready tickets are taken by their group's place in the chain (core/chain.order;
                    tickets of groups outside the chain last), then in DAG order inside a group.
                    With devloop.aggressive_parallel false (#66, board/config.json read again
                    each pass) only the first group of core/chain.order starts tickets: a group
                    starts once every group before it is landed or cancelled, so its branch is
                    made from a main that holds them; tickets already running elsewhere go on
                    (the chain's order comes from its edges only, D-144)
  4. memory       - one memory_keeper at a time for a memory file whose lessons are due

The project phase (D-114, core/phase.rules, read from the pool every tick, so `actl phase set`
takes effect at the next tick) can switch parts off: in explore a PR gets no regression (it becomes
verified at its branch head and lands, hard_block having already stopped its tickets before
merge), no fixer starts (a conflict with main or a red regression started earlier stops the
group with a decision page), no memory_keeper starts, and a landed group's release is held
(release_held {phase}) with one landed page each, released only by `actl tickets release gN`.

While available memory (core/host.memory_available) is below devloop.min_free_memory_gib (#145),
no new issuer, regression, fixer or memory_keeper starts: a fix round that comes due waits with
fix_retry, running jobs go on, landing and releases are not held. The live record
runs/live/hold-memory.json says so while it lasts, and a run without --forever whose work only
waits for memory ends with the idle page's first line saying why.

In a phase whose rules sandbox agents by default (stable, #48), an unset devloop.sandbox runs as
"auto". While that sandbox cannot be used here (its program is missing; checked each tick with
board/config.json read again), no new issuer, fixer, merge step or memory_keeper starts: a fix
round that comes due waits with fix_retry, running jobs go on, a verified group still lands. One
env page (ref sandbox) names what to install, or devloop.sandbox "off"; it closes itself once the
check passes (controller/sandbox_hold.py). A run without --forever that ends held exits 3.

When KeepDAG's HEAD (the checkout its own code runs from) moves under a running controller
(#227), no new issuer, regression, fixer, memory_keeper or release starts and no verified group
lands; collecting ended jobs, groups, merges of main and pages go on. Once every job this
controller started has ended, it releases controller.lock and replaces its process image with the
new code (same pid and arguments); the sha it runs is in controller.lock's "keepdag_sha".

Everything it knows is in the pool and in git, so a restart picks up where it was; issuers,
regressions, fixers and release jobs run detached and are adopted by the next controller.

    python3 devloop/ticket_controller.py            # run until nothing is left to do
    python3 devloop/ticket_controller.py --forever  # keep watching the pool for new tickets

D-146: at the start of steps 2 and 3 the project must be runnable (core/runnable.py: the chain has
no cycle or gap; with devloop.aggressive_parallel false the started groups come first in it; a group
with running or merged tickets has its branch). While it is not, nothing new starts (running work
finishes), one env page for the main session lists each violation with its fix, and the controller
resumes by itself once the check passes (controller/runnable.py).

Exit: 0 idle (when tickets or groups are left undone, one idle page and the same lines on stderr
say what each waits for) · 3 stopped for the user (environment / could not measure / the project
is not runnable; a page was written) ·
2 could not start (another controller, config, pool).
"""

import argparse
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import doctor  # noqa: E402
from core import chain, home_version, host, inflight, merged, osx, pages, phase, release_pause, ticketlock  # noqa: E402
from core.noreverify import memory_folder_in, only_no_reverify, under_paths  # noqa: E402,F401
# memory: only the moved code uses it; tests patch ticket_controller.memory.due
from core import memory  # noqa: E402,F401
from core.config import Config, pool_for  # noqa: E402
from core.gitx import Git  # noqa: E402
from core.pool import event  # noqa: E402

# The controller's parts (#42), mixed into Controller below; the names re-exported here are the
# ones this module has always had (tests and callers reach them as ticket_controller.<name>).
from controller.common import FIX_GROUP_LINE, GIB, LOOP, LOST, Stop, _first_line  # noqa: E402,F401
from controller.dispatch import DispatchMixin  # noqa: E402
from controller.groups import GroupsMixin  # noqa: E402
from controller.idle import _config_or_none, held_part, idle_lines, ready_waits  # noqa: E402,F401
from controller.landing import (LandingMixin, MANUAL_STAT_LINES, PREVIEW_MAX, PREVIEW_TIMEOUT)  # noqa: E402,F401
from controller.regression import RegressionMixin, flaky_entries, flaky_line, red_stage, with_flaky  # noqa: E402,F401
from controller.release import ReleaseMixin, release_ask  # noqa: E402,F401
from controller.runnable import RunnableMixin  # noqa: E402
from controller.sandbox_hold import SandboxHoldMixin  # noqa: E402

HOLD = "hold-memory"   # #145: the live record kept while memory is short
RESTART = "restart"    # #227: run()'s result when KeepDAG moved and this controller's jobs ended


class Controller(GroupsMixin, RegressionMixin, LandingMixin, ReleaseMixin, DispatchMixin, RunnableMixin,
                 SandboxHoldMixin):
    """The loop's driver: run() ticks until nothing is left (or forever). Tick steps 1 (jobs) and
    the loop live here; steps 2-4 come from the mixins in devloop/controller/."""

    restart_to = None               # #227 default, also for Controllers built without __init__ in tests
    rules = phase.ITERATE           # D-114: what this tick's phase runs; tick() reads it from the pool

    def __init__(self, cfg, pool, keepdag_sha=None):
        self.cfg, self.pool = cfg, pool
        self.keepdag_sha = keepdag_sha        # #227: KeepDAG's HEAD at start (None: unknown)
        self.restart_to = None      # #227: KeepDAG's new HEAD once a restart began
        self.home_watch = home_version.HeadWatch(cfg.home)   # runs git only when HEAD's files moved
        self.repo = Git(cfg.root)
        self.children = {}          # key -> Popen, for jobs this process started
        self.release_cmd = cfg.require_release()
        self.stopping = False
        self.forever = False        # run(forever) sets it: an env result pauses the group instead of Stop(3)
        self.hold_since = None      # #145: when the current memory hold began
        self._chains_now = None     # chains_now(): board/config.json read this tick
        self._parallel_now = None   # parallel_now(): devloop.aggressive_parallel read this tick

    def memory_short(self):
        """#145: the available bytes when they are below devloop.min_free_memory_gib, else None.
        An unknown reading or a null setting is never short. Reads the machine each call."""
        return host.short_memory(self.cfg)

    def check_home(self):
        """#227: begin the restart (once) when KeepDAG's HEAD moved from the sha recorded at
        start; an unreadable HEAD or an unknown recorded sha never begins one. A move whose diff
        touches only files no process loads (home_version.NOT_LOADED, and the devloop.memory folder
        when it is inside KeepDAG, #39) is taken as the new recorded sha instead. git runs only when
        HEAD's files changed since the last tick, or at least once a minute (HeadWatch)."""
        if self.restart_to is not None or self.keepdag_sha is None:
            return
        watch = getattr(self, "home_watch", None)
        if watch is None or watch.home != self.cfg.home:
            watch = self.home_watch = home_version.HeadWatch(self.cfg.home)
        if not watch.changed():
            return
        new = home_version.head(self.cfg.home)
        if new is None or new == self.keepdag_sha:
            return
        paths = list(home_version.NOT_LOADED)
        folder = memory_folder_in(self.cfg.home, self.cfg.memory_dir)
        if folder and folder not in paths:
            paths.append(folder)
        if home_version.only_under(self.cfg.home, self.keepdag_sha, new, paths):
            self.keepdag_sha = new               # #39: not new code
            return
        self.restart_to = new
        running = sum(1 for proc in self.children.values() if proc.poll() is None)
        print("ticket_controller: KeepDAG moved from %s to %s: no new issuer or job starts; "
              "restarting on the new code once the jobs this controller started have ended (%d running)"
              % (self.keepdag_sha[:12], new[:12], running), file=sys.stderr)

    def memory_line(self, avail):
        return ("memory short: %.1f GiB available, below devloop.min_free_memory_gib %g: no new agent "
                "or regression is started until more is free"
                % (avail / GIB, self.cfg.values.get("min_free_memory_gib")))

    def keep_hold_record(self):
        """Write runs/live/hold-memory.json while memory is short (its 'since' kept for the whole
        hold); remove it once it is not. Returns the available bytes when short, else None."""
        avail = self.memory_short()
        if avail is None:
            self.hold_since = None
            inflight.drop(self.cfg, HOLD)
            return None
        if self.hold_since is None:
            self.hold_since = osx.now()
        gib = self.cfg.values.get("min_free_memory_gib")
        inflight.put(self.cfg, HOLD, {"kind": "hold", "reason": "memory", "stamp": osx.stamp(),
                                      "available": avail, "threshold": int(gib * GIB), "setting": gib,
                                      "since": self.hold_since, "result": None})
        return avail

    # ------------------------------------------------------------ loop

    def run(self, forever=False):
        self.forever = bool(forever)
        while not self.stopping:
            busy = self.tick()
            self.remind()
            if self.restart_to is not None:
                # an opener goes on by itself: the restarted controller reads what it left (collect_openers)
                if not [k for k in self.children if not k.startswith("opener:")] and not self.stopping:
                    return RESTART             # #227: main() releases the lock and runs the new code
            elif not busy and not forever:
                if self.blocked_by:
                    print("ticket_controller: stopped: the project is not runnable (D-146); repair it as its "
                          "env page (ref runnable) says, until actl doctor shows no error, then run again",
                          file=sys.stderr)
                    return 3
                if self.sandbox_why is not None:
                    print("ticket_controller: stopped: no agent can start (devloop.sandbox): install the "
                          "sandbox program or set devloop.sandbox to \"off\" as its env page (ref sandbox) "
                          "says, then run again", file=sys.stderr)
                    return 3
                self.report_idle()
                return 0
            time.sleep(self.cfg.poll_seconds)
        return 0

    def report_idle(self):
        """A run without --forever that ends with work left: one idle page (and the same text on
        stderr) saying what each ticket or group waits for. Nothing when nothing is left or when
        the controller is stopping."""
        if self.stopping:
            return None
        snap = self.pool.snapshot()
        lines = idle_lines(snap, self.chains_now(snap), main_wait=self.main_wait,
                           parallel=self.parallel_now(fresh=True))
        if not lines:
            return None
        avail = self.memory_short()
        if avail is not None:
            lines = [self.memory_line(avail)] + lines
        text = "\n".join(["nothing more can move; left undone:"] + lines)
        print(text, file=sys.stderr)
        return self.pool.report("idle", "controller", text, **pages.ask(
            "the controller ended with work left: answer what waits for you, then run it again?",
            [pages.option("ack", "nothing runs until the next `actl run`; each line above says what it waits for")],
            "items that wait for you have pages of their own"))

    def remind(self):
        """Push unread decision and env pages again when they have waited (Pool.remind); a failed
        pool write is reported on stderr and the loop goes on."""
        try:
            self.pool.remind(self.cfg.notify_remind_hours, self.cfg.notify_remind_max)
        except osx.OSFailure as exc:
            print("ticket_controller: reminder failed: %s" % exc, file=sys.stderr)

    def tick(self):
        self._chains_now = None
        self._parallel_now = None   # #66: devloop.aggressive_parallel is read again in this tick
        self.pool.begin_tick()   # #40: one remote sync for this pass's reads
        self.check_home()
        self.keep_hold_record()
        snap = self.pool.snapshot()
        self.follow_phase(snap)
        self.sandbox_check(snap)      # #48: the stable phase's default sandbox can be used here
        self.runnable_blocked(snap)   # D-146, F-09: once, before ended jobs are read
        self.tick_checked = True
        try:
            self.finish_jobs(snap)
            self.pool.close_answered()   # T-e: decision pages whose subject moved on (core/pages.answered)
            snap = self.pool.snapshot()
            self.advance_groups(snap)
            snap = self.pool.snapshot()
            started = self.dispatch(snap)
        finally:
            self.tick_checked = False
        snap = self.pool.snapshot()
        keeping = self.consolidate(snap)
        running = [t for t in snap.tickets.values() if t.get("state") == "running"]
        if self.blocked_by:                    # D-146: only what already runs is work
            return bool(keeping or running or self.children or any(g.get("job") for g in snap.groups.values()))
        # work that only waits for memory, or for the sandbox (#48), is not busy
        short = self.memory_short() is not None or self.sandbox_why is not None
        active = [g for g in snap.groups.values()
                  if g.get("state") == "verified" or g.get("job") or g.get("openers")
                  or (g.get("state") == "open" and not self.open_stays(snap, g))
                  or (not short and g.get("state") == "open" and self.open_has_work(snap, g))
                  or (not short and g.get("state") in ("pr", "fixing") and chain.waits_for(snap, g["id"]) is None
                      and not self.waits_for_rerun(g))]
        return bool(started or keeping or running or active or self.children)

    def follow_phase(self, snap):
        """D-114: take the phase in force (core/phase.rules) for this tick; a change since the last
        tick is one stderr line."""
        new = phase.rules(self.cfg, snap)
        if new.phase != self.rules.phase and getattr(self, "_phase_seen", False):
            print("ticket_controller: project phase is now %s" % new.phase, file=sys.stderr)
        self.rules, self._phase_seen = new, True

    # ------------------------------------------------------------ 1. jobs

    def finish_jobs(self, snap):
        for t in snap.tickets.values():
            if t.get("state") != "running":
                continue
            key = "issuer:" + t["id"]
            proc = self.children.get(key)
            if proc is not None and proc.poll() is None:
                continue
            if proc is None and t.get("run") and not osx.stamp_dead(t["run"], grace_seconds=4 * 3600):
                continue                       # an adopted issuer, still alive
            if proc is None and not t.get("run") and osx.age(t.get("claimed_at")) < 120:
                continue                       # just claimed; the issuer has not stamped yet
            self.children.pop(key, None)
            if ticketlock.held(self.cfg, t["id"]):
                continue                       # an issuer holds the ticket's lock: it lives, whatever the stamp says
            self._release_orphan(t["id"])
        for key, proc in list(self.children.items()):
            if key.startswith("issuer:") and proc.poll() is not None:
                self.children.pop(key)          # it recorded its outcome in the pool itself
        for g in snap.groups.values():
            job = g.get("job")
            if not job:
                if g.get("release_queued") is not None:
                    pass                        # start_queued_release below
                elif g.get("state") == "landed" and g.get("release") == "pending":
                    self.release_lost(g["id"])  # stopped between landing and the job's start
                elif (g.get("state") == "landed" and g.get("release") == "held" and release_pause.paused(snap) is None
                      and not release_pause.phase_held(g)   # D-114: held by explore, released by hand only
                      and self.restart_to is None   # #227: the restarted controller resumes it
                      and not self.blocked_by):     # D-146: resumed once the project is runnable
                    if not self.rules.release_auto:
                        self.hold_for_phase(g["id"])   # D-114: the pause ended in a phase that holds releases
                        continue
                    ids = [i for i in g.get("members") or []
                           if (snap.tickets.get(i) or {}).get("state") == "landed"
                           and (snap.tickets.get(i) or {}).get("group") == g["id"]]
                    self.start_release(g["id"], g["landed_sha"], ids, rerun=g.get("release_rerun"),
                                       release="pending")   # resumed (#191); a held rc-1 rerun stays one
                continue
            key = "%s:%s" % (job["kind"], g["id"])
            proc = self.children.get(key)
            if proc is not None:
                if proc.poll() is None:
                    continue
                rc = proc.returncode
            elif not osx.stamp_dead(job.get("stamp"), grace_seconds=6 * 3600):
                continue
            elif job["kind"] in ("fixer", "merge") and ticketlock.fixer_held(self.cfg, g["id"]):
                continue                       # #70: a fixer holds the group's lock: it lives, whatever the stamp says
            else:
                rc = None                      # adopted job that ended; read what it left
            self.children.pop(key, None)
            if job["kind"] == "regression":
                self.after_regression(g["id"], job, rc)
            elif job["kind"] == "release":
                self.after_release(g["id"], job, rc)
            elif job["kind"] == "merge":
                self.after_merge(g["id"], rc)
            else:
                self.after_fixer(g["id"], rc)
        self.collect_openers(self.pool.snapshot())
        if not self.blocked_by:
            self.start_queued_release()         # D-146: no release starts while the project is not runnable
        self.reap_unreferenced()

    def reap_unreferenced(self):
        """Forget the exited group-job children no group's job refers to any more (the job was
        cleared elsewhere, or the group write after the spawn never happened): without this they
        stay in self.children, keep the controller busy and hold a restart (#227) forever."""
        jobs = {"%s:%s" % ((g.get("job") or {}).get("kind"), gid)
                for gid, g in self.pool.snapshot().groups.items() if g.get("job")}
        for key, proc in list(self.children.items()):
            if (key.split(":")[0] in ("regression", "fixer", "merge", "release") and key not in jobs
                    and proc.poll() is not None):
                self.children.pop(key, None)

    def _release_orphan(self, ident):
        """An issuer gone without an outcome: back to ready, unless it had already moved its target
        to t/<N> (gone between integrate() and the merged write): then merged (audit F2)."""
        def change(tx):
            t = tx.ticket(ident)
            if t.get("state") == "running" and merged.in_target(self.repo, t):
                t.pop("waiting", None)
                merged.record(t, t.get("target"), sha=self.repo.sha("refs/heads/t/%s" % ident),
                              found="t/%s already in %s; the issuer ended without "
                              "its merged write" % (ident, t.get("target")))
                tx.put_ticket(t)
                return
            if t.get("state") == "running":
                t["state"], t["run"] = "ready", None
                t.pop("waiting", None)
                t.pop("handoff", None)
                event(t, "issuer ended without an outcome; dispatch again")
                tx.put_ticket(t)
        self.pool.update(change, "#%s: issuer gone without an outcome" % ident)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--forever", action="store_true", help="keep watching the pool")
    argv = sys.argv[1:] if argv is None else list(argv)
    args = ap.parse_args(argv)
    # The handlers go in before the lock is taken: whoever sees the lock's stamp may stop this
    # process at once, and a signal before the handlers exist would kill it with no cleanup.
    stop_asked = []

    def on_signal(signum, frame):
        stop_asked.append(signum)
        if ctl is not None:
            ctl.stopping = True
    ctl = None
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        cfg = Config()
        pool = pool_for(cfg)
        keepdag_sha = home_version.head(cfg.home)    # #227: the KeepDAG commit this process runs
        lock = osx.PidLock(os.path.join(cfg.worktree_root, "controller.lock")).acquire(
            extra={"keepdag_sha": keepdag_sha})
    except osx.OSFailure as exc:
        print("ticket_controller: %s" % exc, file=sys.stderr)
        return 2
    ctl = Controller(cfg, pool, keepdag_sha=keepdag_sha)
    if stop_asked:
        ctl.stopping = True
    line, warnings = home_version.check(cfg.home)
    print("ticket_controller: %s" % line, file=sys.stderr)
    for text, _fix in warnings:
        print("ticket_controller: warning: %s" % text, file=sys.stderr)
    for _sev, text, _fix in doctor.select_rows(cfg.root):
        print("ticket_controller: warning: %s" % text, file=sys.stderr)
    if not cfg.values.get("notify"):
        print("ticket_controller: devloop.notify is not set: decision and env pages reach you "
              "only through actl tickets inbox or the board (devloop/README.md, devloop.notify)",
              file=sys.stderr)
    sampler = host.Sampler(cfg).start()      # #44: one line per devloop.host_sample_seconds

    try:
        rc = ctl.run(forever=args.forever)
    except Stop as exc:
        print("ticket_controller: stopped: %s" % exc, file=sys.stderr)
        if exc.code == 2:                       # exit 3 wrote its own page before it stopped
            stopped_page(pool, exc)
        return exc.code
    except osx.OSFailure as exc:
        print("ticket_controller: %s" % exc, file=sys.stderr)
        stopped_page(pool, exc)
        return 2
    finally:
        inflight.drop(cfg, HOLD)
        sampler.stop()
        lock.release()
    if rc != RESTART:
        return rc
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execv(sys.executable, [sys.executable, os.path.join(cfg.home, "devloop", "ticket_controller.py")] + argv)
    except OSError as exc:
        why = "cannot restart on KeepDAG %s: %s" % (ctl.restart_to[:12], exc)
        print("ticket_controller: %s" % why, file=sys.stderr)
        stopped_page(pool, why)
    return 2


def stopped_page(pool, why):
    """The controller-stopped decision page (ref `controller`), written only while no such page is
    unread (a service manager restarts a stopped controller every few minutes); a failed pool
    write is ignored."""
    try:
        pool.report("decision", "controller", "the controller stopped: %s" % why, once=True, **pages.ask(
            "the controller stopped on an error: start it again once the cause is fixed?",
            [pages.option("ack", "nothing runs until `actl run` is started again")],
            "the error is outside every ticket and group"))
    except osx.OSFailure:
        pass


if __name__ == "__main__":
    sys.exit(main())
