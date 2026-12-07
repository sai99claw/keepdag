"""release : run the project's release for a group at a sha, the one way devloop does it.

The controller's release job (devloop/release_job.py) and `tickets.py release` both call run():
a throwaway detached worktree at the sha under the worktree root, the controller's environment plus the DEVLOOP_* variables,
and devloop.release_timeout_seconds as the limit. The worktree is removed afterwards, so
anything the release produces goes to DEVLOOP_RELEASE_DIR (<worktrees>/runs/release/<group>/,
created before the command, never emptied or deleted by devloop). The worktree is made like every
devloop worktree, so devloop.worktree_setup runs in it before the command (the project's dependency
install, #56); its output is appended to the release log, and a setup that fails is a failed release
in which the command never runs. With devloop.machine_slots set it
first takes what a regression takes (core/slots: one slot, or the whole machine with
devloop.regression_exclusive), waiting at most devloop.regression_timeout_seconds; the limit counts
from then and the hold is released when run() returns. The whole output (stdout and
stderr interleaved, also what was printed before a timeout) is kept in
<worktrees>/runs/release/<group>.log; each run replaces it. log_path(cfg, gid) names it.
After the command ended (exit or timeout stop) and before the checkout is removed, run() writes what
`git status --porcelain --untracked-files=no` reports there to <worktrees>/runs/release/<group>.checkout.json
(checkout_path); checkout_line() turns it into the line release pages carry.
One release runs per project at a time: run() first takes the flock <worktrees>/release.lock
(lock_path; osx.PidLock), waiting at most devloop.release_timeout_seconds, before it touches the log,
the checkout record or the worktree, and holds it until it returns.
"""

import os
import sys
import time

from . import inflight, logtail, machine, osx, slots, worktrees
from .gitx import Git


def log_path(cfg, gid):
    """Absolute path of the kept output of the group's last release run."""
    return os.path.join(os.path.abspath(cfg.runs_dir("release")), gid + ".log")


def checkout_path(cfg, gid):
    """Absolute path of the tracked files the group's last release run left modified in its checkout."""
    return os.path.join(os.path.abspath(cfg.runs_dir("release")), gid + ".checkout.json")


CHECKOUT_STATUS = ("status", "--porcelain", "--untracked-files=no")
CHECKOUT_NAMES = 10     # a display limit of the page; the file has all of them


def _check_checkout(tree, sha, path):
    """Write {sha, changed} (or {sha, error}) for the checkout `tree`; an OS failure is the error form."""
    try:
        res = Git(tree).run(*CHECKOUT_STATUS, check=False)
        if res.ok:
            data = {"sha": sha, "changed": [line[3:] for line in res.out.splitlines() if line]}
        else:
            lines = (res.err or res.out).strip().splitlines()
            data = {"sha": sha, "error": lines[-1] if lines else "git status rc %s" % res.rc}
    except osx.OSFailure as exc:
        data = {"sha": sha, "error": (str(exc).strip().splitlines() or [""])[-1]}
    try:
        osx.write_json(path, data)
    except osx.OSFailure:
        pass


def checkout_line(cfg, gid, sha):
    """The release page line naming the tracked files the release left modified at `sha`, or None."""
    path = checkout_path(cfg, gid)
    try:
        data = osx.read_json(path)
    except osx.OSFailure:
        return None
    if not isinstance(data, dict) or data.get("sha") != sha:
        return None
    if "error" in data:
        return "release checkout: not checked (%s)" % data["error"]
    changed = data.get("changed")
    if not isinstance(changed, list) or not changed:
        return None
    line = "release checkout: modified tracked files (%s): %s" % (
        "git " + " ".join(CHECKOUT_STATUS), ", ".join(str(c) for c in changed[:CHECKOUT_NAMES]))
    if len(changed) > CHECKOUT_NAMES:
        line += ", ... and %d more (all in %s)" % (len(changed) - CHECKOUT_NAMES, path)
    return line


def with_checkout(text, cfg, gid, sha):
    """`text` with checkout_line() as its second line, or unchanged when that is None."""
    line = checkout_line(cfg, gid, sha)
    if line is None:
        return text
    first, sep, rest = text.partition("\n")
    return first + "\n" + line + (sep + rest if sep else "")


def env(cfg, group, sha, out_dir=None):
    """The release command's environment."""
    return cfg.env(DEVLOOP_RELEASE_SHA=sha, DEVLOOP_GROUP=group["id"],
                   DEVLOOP_TICKETS=",".join(group.get("members") or []),
                   DEVLOOP_REMOTE=cfg.values.get("remote"),
                   DEVLOOP_RELEASE_DIR=out_dir)


def _write(path, text):
    try:
        with open(path, "w") as f:
            f.write(text)
    except OSError:
        pass


def _read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


FAILURE_TAIL_LINES = 15
DEPLOYED_STAGE = "deployed"     # the stage a release prints right after it changed prod


def deployed(log):
    """True when the release log has the deployed stage line: prod has this release."""
    return logtail.has_stage(log, DEPLOYED_STAGE)


def failure_text(log, first):
    """The block of a release-failed page: the first line of run()'s failure text, the last
    stage the release printed, a line saying prod has it when the log has the deployed stage line,
    and the last lines of its log."""
    stage = logtail.stage(log)
    head = [first.split("\n")[0], "last step: %s" % (stage if stage is not None else "(none printed)")]
    if deployed(log):
        head.append("deployed: yes (the release printed '%s %s' before it failed): prod has this release "
                    "and devloop does not run it again by itself" % (logtail.STAGE_MARK, DEPLOYED_STAGE))
    return "\n".join(head + ["last %d lines of the release log:" % FAILURE_TAIL_LINES,
                             logtail.tail(log, FAILURE_TAIL_LINES)])


def product_failed(text):
    """True when run()'s failure text says the release exited 1 (the product failed a check):
    its first line is exactly 'rc 1' - not a timeout, not an OSFailure, not another code."""
    return (text or "").split("\n")[0] == "rc 1"


def lock_path(cfg):
    """The project's release lock: held by the one release.run of the project that runs."""
    return os.path.join(cfg.worktree_root, "release.lock")


LOCK_POLL = 2.0


def _lock(cfg, gid, sha):
    """Take the project's release lock, waiting at most devloop.release_timeout_seconds.
    Returns (lock, None) or (None, the sentence saying who holds it)."""
    deadline, said = time.time() + cfg.release_timeout_seconds, False
    while True:
        try:
            return osx.PidLock(lock_path(cfg)).acquire(extra={"group": gid, "sha": sha}), None
        except osx.LockHeld as exc:
            if time.time() >= deadline:
                return None, "another release of this project still runs after %s s: %s" % (
                    cfg.release_timeout_seconds, exc)
            if not said:
                print("release %s: waiting for the project's release lock: %s" % (gid, exc), file=sys.stderr)
                said = True
            time.sleep(max(0.05, min(LOCK_POLL, deadline - time.time())))


def run(cfg, group, sha):
    """Run devloop.release for `group` at `sha` once. Returns (ok, text): the output tail, or on
    failure 'rc N[ (timeout)]' followed by it. Never retries, never rolls back."""
    cmd = cfg.require_release()
    gid = group["id"]
    lock, busy = _lock(cfg, gid, sha)
    if lock is None:
        return False, busy
    try:
        return _run(cfg, group, sha, cmd)
    finally:
        lock.release()


def _run(cfg, group, sha, cmd):
    repo = Git(cfg.root)
    gid = group["id"]
    tree = os.path.join(cfg.worktree_root, "release-" + gid)
    log = log_path(cfg, gid)
    live_name = "release-" + gid
    checked = checkout_path(cfg, gid)
    _write(log, "")
    try:
        os.remove(checked)
    except OSError:
        pass
    hold, presence = None, machine.Registration()
    try:
        out_dir = os.path.abspath(cfg.runs_dir("release", gid))
        run_env = env(cfg, group, sha, out_dir)
        if cfg.machine_slots is not None:     # take_* decide whether this process needs anything
            hold, busy = _take(cfg, gid, sha, log, live_name)
            if hold is None:
                with open(log, "a") as f:
                    f.write(busy + "\n")
                return False, "%s\n%s" % (busy, _read(log).strip()[-2000:])
            if hold.path:
                run_env[slots.MACHINE_ENV if cfg.regression_exclusive else slots.ENV] = hold.path
        try:
            worktrees.detached_tree(cfg, repo, tree, sha)
        except worktrees.SetupFailed:
            _copy_setup_log(cfg, tree, log, ok=False)
            raise
        _copy_setup_log(cfg, tree, log, ok=True)
        presence = machine.register(cfg.name, "release")
        run_env.update({machine.RUN_ENV: presence.path} if presence.path else {})
        proc = osx.spawn(["sh", "-c", cmd], cwd=tree, env=run_env, log_path=log)
        try:
            inflight.put(cfg, live_name, {
                "kind": "release", "group": gid, "sha": sha, "log": log, "result": None,
                "stamp": {"pid": proc.pid, "host": osx.host(), "boot": osx.boot_id(),
                          "started": osx.now()}})
            rc, timed_out = osx.wait(proc, cfg.release_timeout_seconds)
        except BaseException:               # a signal or a failed live-record write stops the command too
            osx.kill_tree(proc.pid)
            raise
        _check_checkout(tree, sha, checked)
        text = _read(log).strip()[-2000:]
        if rc == 0 and not timed_out:
            return True, text
        return False, "rc %s%s\n%s" % (rc, " (timeout)" if timed_out else "", text)
    except osx.OSFailure as exc:
        with open(log, "a") as f:
            f.write(str(exc) + "\n")
        return False, str(exc)
    finally:
        inflight.drop(cfg, live_name)
        try:
            repo.remove_worktree(tree)
        except osx.OSFailure:
            pass
        presence.release()
        if hold is not None:
            hold.release()


SETUP_HEADER = "devloop: devloop.worktree_setup ran in the release checkout (its own log: %s):"
SETUP_FOOTER = "devloop: devloop.worktree_setup ok; devloop.release starts"


def _copy_setup_log(cfg, tree, log, ok):
    """Append what devloop.worktree_setup printed in the release checkout to the release log (#56):
    the release-failed page's tail then shows a failed dependency install, and an ok one is on
    record before the command's own output. Nothing when worktree_setup is null."""
    if cfg.values.get("worktree_setup") is None:
        return
    setup_log = worktrees.log_path(cfg, tree)
    text = _read(setup_log)
    try:
        with open(log, "a") as f:
            f.write(SETUP_HEADER % setup_log + "\n")
            if text:
                f.write(text if text.endswith("\n") else text + "\n")
            if ok:
                f.write(SETUP_FOOTER + "\n")
    except OSError:
        pass


def _take(cfg, gid, sha, log, live_name):
    """What a regression takes (the whole machine with devloop.regression_exclusive, else one slot),
    waiting at most devloop.regression_timeout_seconds; the live record says the release waits.
    Returns (hold, None) or (None, the busy sentence)."""
    stage = "machine" if cfg.regression_exclusive else "slot"
    inflight.put(cfg, live_name, {"kind": "release", "group": gid, "sha": sha, "log": log, "result": None,
                                  "stage": stage, "stamp": osx.stamp(), "since": osx.now()})
    take, busy = ((slots.take_machine, slots.machine_busy) if cfg.regression_exclusive
                  else (slots.take_test_run, slots.busy))
    began = time.time()
    hold = take(cfg, began + cfg.regression_timeout_seconds)
    return hold, (None if hold is not None else busy(cfg, time.time() - began))
