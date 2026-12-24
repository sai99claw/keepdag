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
Every _run appends one row to the group's ledger <worktrees>/runs/release/<group>.attempts.jsonl
(attempts_path; beside the log, outside DEVLOOP_RELEASE_DIR, which belongs to the project; never
rewritten): {sha, started, ended, ran, rc, timed_out, ok, stages, deployed, by}, stages being the
stage lines (core/logtail) of that run's log in order and ran whether the command was started. When the
ledger's last row with ran is the same sha, failed,
printed a stage and has no deployed stage, env() adds DEVLOOP_RELEASE_RESUME (its last stage) and
DEVLOOP_RELEASE_DONE (the stages before it, comma separated); the project's command decides what it
skips. failure_text() and deployed() read the ledger's last row, so they still answer after the next
run replaced the log.
One release runs per project at a time: run() first takes the flock <worktrees>/release.lock
(lock_path; osx.PidLock), waiting at most devloop.release_timeout_seconds, before it touches the log,
the checkout record or the worktree, and holds it until it returns.
In the stable phase (core/phase.Rules.release_stages, read from the pool's phase record) with
devloop.release_stages set, run() runs the stages instead of devloop.release, in order, in the same
checkout, lock and release_timeout_seconds deadline: each stage's command, then its check, and the
stage line (logtail.STAGE_MARK) 'stage <name>' in the log once both exited 0. A failed check runs that stage's
rollback (when it has one) and stops; a failed command stops without a rollback; a stage still
running at the deadline is stopped and stops the release, without a rollback. Nothing is retried;
the failure text's first line names the stage (staged_failure()).
"""

import json
import os
import sys
import time

from . import host, inflight, logtail, machine, osx, phase, slots, worktrees
from .gitx import Git
from .pool import Pool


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


ATTEMPTS = ".attempts.jsonl"
RESUME_ENV, DONE_ENV = "DEVLOOP_RELEASE_RESUME", "DEVLOOP_RELEASE_DONE"


def attempts_path(cfg, gid):
    """Absolute path of the group's release ledger: one row per run, appended, never rewritten."""
    return os.path.abspath(os.path.join(cfg.worktree_root, "runs", "release", gid + ATTEMPTS))


def _attempts_of(log):
    """The ledger beside a release log: <runs>/release/<gid>.log -> <runs>/release/<gid>.attempts.jsonl."""
    return os.path.splitext(log)[0] + ATTEMPTS if isinstance(log, str) and log else None


def last_attempt(path, ran=False):
    """The ledger's last row as a dict (with `ran`, the last whose command was started); None when
    there is none or the ledger cannot be read."""
    try:
        with open(path, "rb") as fh:
            rows = fh.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return None
    for line in reversed(rows):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and (row.get("ran") or not ran):
            return row
    return None


def _append_attempt(path, row):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        print("release: cannot write %s: %s" % (path, exc), file=sys.stderr)


def resume_from(row, sha):
    """(resume, done) for a run at `sha` after the ledger row `row`: the stage the failed run of the
    same sha printed last and the ones it printed before it (comma separated, each once); (None, None)
    when `row` is another sha, ok, deployed, or printed no stage."""
    if not isinstance(row, dict) or row.get("sha") != sha or row.get("ok") is not False or row.get("deployed"):
        return None, None
    stages = [s for s in row.get("stages") or [] if isinstance(s, str) and s]
    if not stages:
        return None, None
    resume, done = stages[-1], []
    for s in stages[:-1]:
        if s != resume and s not in done:
            done.append(s)
    return resume, ",".join(done)


def env(cfg, group, sha, out_dir=None):
    """The release command's environment; DEVLOOP_RELEASE_RESUME and DEVLOOP_RELEASE_DONE only as
    resume_from() gives them for the group's last ledger row whose command was started (a run that
    waited out its slot or failed its setup changed nothing), never inherited."""
    resume, done = resume_from(last_attempt(attempts_path(cfg, group["id"]), ran=True), sha)
    out = cfg.env(DEVLOOP_RELEASE_SHA=sha, DEVLOOP_GROUP=group["id"],
                  DEVLOOP_TICKETS=",".join(group.get("members") or []),
                  DEVLOOP_REMOTE=cfg.values.get("remote"),
                  DEVLOOP_RELEASE_DIR=out_dir)
    out.pop(RESUME_ENV, None)
    out.pop(DONE_ENV, None)
    if resume is not None:
        out.update({RESUME_ENV: resume, DONE_ENV: done})
    return out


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


def _stages(log):
    """The stages of the last run: its ledger row's when the ledger beside `log` has one, else the log's."""
    row = last_attempt(_attempts_of(log))
    if row is not None and isinstance(row.get("stages"), list):
        return row["stages"]
    return logtail.stages(log) or []


def deployed(log):
    """True when the last run printed the deployed stage line: prod has this release."""
    return DEPLOYED_STAGE in _stages(log)


def failure_text(log, first):
    """The block of a release-failed page: the first line of run()'s failure text, the last
    stage the release printed, a line saying prod has it when the log has the deployed stage line,
    and the last lines of its log."""
    stages = _stages(log)
    head = [first.split("\n")[0], "last step: %s" % (stages[-1] if stages else "(none printed)")]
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


STAGE_HEAD = "release stage "


def stages_in_force(cfg):
    """devloop.release_stages when it is set and the phase in force (the pool's phase record, else
    devloop.phase) has release_stages; else None (devloop.release runs)."""
    stages = cfg.values.get("release_stages")
    if not stages:
        return None
    snap = None
    if os.path.isdir(os.path.join(cfg.pool_path, ".git")):
        try:
            snap = Pool(cfg.pool_path, branch=cfg.pool_branch, remote=cfg.pool_remote).snapshot()
        except osx.OSFailure:
            snap = None
    return stages if phase.rules(cfg, snap).release_stages else None


def staged_failure(text):
    """The stage named by the first line of run()'s failure text of a staged release, else None."""
    first = (text or "").split("\n")[0]
    return first[len(STAGE_HEAD):].partition(":")[0] if first.startswith(STAGE_HEAD) else None


def run(cfg, group, sha):
    """Run devloop.release (or the stages in force, stages_in_force()) for `group` at `sha` once.
    Returns (ok, text): the output tail, or on failure 'rc N[ (timeout)]' (a staged release:
    'release stage <name>: ...') followed by it. Never retries; only a stage's rollback rolls back."""
    cmd = cfg.require_release()
    stages = stages_in_force(cfg)
    gid = group["id"]
    lock, busy = _lock(cfg, gid, sha)
    if lock is None:
        return False, busy
    try:
        return _run(cfg, group, sha, cmd, stages)
    finally:
        lock.release()


def _step(cfg, cmd, tree, run_env, log, live_name, gid, sha, limit, attempt):
    """Run one shell command of the release in its checkout for at most `limit` seconds; its output
    goes to the log. Returns (rc, timed_out)."""
    proc = osx.spawn(["sh", "-c", cmd], cwd=tree, env=run_env, log_path=log)
    attempt["ran"] = True
    try:
        inflight.put(cfg, live_name, {
            "kind": "release", "group": gid, "sha": sha, "log": log, "result": None,
            "stamp": {"pid": proc.pid, "host": osx.host(), "boot": osx.boot_id(),
                      "started": osx.now()}})
        return osx.wait(proc, limit)
    except BaseException:               # a signal or a failed live-record write stops the command too
        osx.kill_tree(proc.pid)
        raise


def _run_stages(cfg, stages, step, log):
    """Run the stages in order within release_timeout_seconds. Returns (rc, timed_out, None) when
    all passed, else (rc, timed_out, the failure's first line naming the stage)."""
    deadline = time.time() + cfg.release_timeout_seconds
    for st in stages:
        name = st["name"]
        for part in ("command", "check"):
            left = deadline - time.time()
            rc, timed_out = step(st[part], left) if left > 0 else (None, True)
            if timed_out:
                return rc, True, "%s%s: %s timeout (devloop.release_timeout_seconds %s) - stopped, no rollback run" % (
                    STAGE_HEAD, name, part, cfg.release_timeout_seconds)
            if rc == 0:
                continue
            if part == "command":
                return rc, False, "%s%s: command rc %s - stopped, no rollback run" % (STAGE_HEAD, name, rc)
            if not st.get("rollback"):
                return rc, False, "%s%s: check rc %s - stopped, the stage has no rollback" % (STAGE_HEAD, name, rc)
            with open(log, "a") as f:
                f.write("devloop: stage %s check rc %s; its rollback runs\n" % (name, rc))
            rb_rc, rb_out = step(st["rollback"], max(deadline - time.time(), 0.1))
            return rc, False, "%s%s: check rc %s - its rollback ran: rc %s%s" % (
                STAGE_HEAD, name, rc, rb_rc, " (timeout)" if rb_out else "")
        with open(log, "a") as f:
            f.write("%s stage %s\n" % (logtail.STAGE_MARK, name))
    return 0, False, None


def _run(cfg, group, sha, cmd, stages=None):
    repo = Git(cfg.root)
    gid = group["id"]
    tree = os.path.join(cfg.worktree_root, "release-" + gid)
    log = log_path(cfg, gid)
    live_name = "release-" + gid
    checked = checkout_path(cfg, gid)
    attempt = {"sha": sha, "started": osx.now(), "ran": False, "rc": None, "timed_out": False}
    _write(log, "")
    try:
        os.remove(checked)
    except OSError:
        pass
    hold, presence = None, machine.Registration()
    try:
        out_dir = os.path.abspath(cfg.runs_dir("release", gid))
        run_env = env(cfg, group, sha, out_dir)
        why = wait_calm(cfg)
        if why is not None:
            with open(log, "a") as f:
                f.write(why + "\n")
            return False, why
        if cfg.machine_slots is not None:     # take_* decide whether this process needs anything
            hold, busy = _take(cfg, gid, sha, log, live_name)
            if hold is None:
                with open(log, "a") as f:
                    f.write(busy + "\n")
                return False, "%s\n%s" % (busy, _read(log).strip()[-2000:])
            if hold.path:
                run_env[slots.MACHINE_ENV if cfg.regression_exclusive else slots.ENV] = hold.path
                run_env[slots.RUN_ENV] = "1"
        try:
            worktrees.detached_tree(cfg, repo, tree, sha)
        except worktrees.SetupFailed:
            _copy_setup_log(cfg, tree, log, ok=False)
            raise
        _copy_setup_log(cfg, tree, log, ok=True)
        presence = machine.register(cfg.name, "release")
        run_env.update({machine.RUN_ENV: presence.path} if presence.path else {})
        def step(command, limit):
            return _step(cfg, command, tree, run_env, log, live_name, gid, sha, limit, attempt)
        if stages:
            rc, timed_out, failed = _run_stages(cfg, stages, step, log)
        else:
            rc, timed_out = step(cmd, cfg.release_timeout_seconds)
            failed = "rc %s%s" % (rc, " (timeout)" if timed_out else "")
        attempt.update(rc=rc, timed_out=timed_out)
        _check_checkout(tree, sha, checked)
        text = _read(log).strip()[-2000:]
        if rc == 0 and not timed_out:
            return True, text
        return False, "%s\n%s" % (failed, text)
    except osx.OSFailure as exc:
        with open(log, "a") as f:
            f.write(str(exc) + "\n")
        return False, str(exc)
    finally:
        _record(cfg, gid, log, attempt)
        inflight.drop(cfg, live_name)
        try:
            repo.remove_worktree(tree)
        except osx.OSFailure:
            pass
        presence.release()
        if hold is not None:
            hold.release()


def wait_calm(cfg):
    """None when the release may start: devloop.max_load_per_cpu is null, or host.wait_calm saw the
    machine calm within devloop.regression_timeout_seconds. Else the sentence saying it never got calm
    (the pressure and who else runs); the release does not start."""
    if cfg.values.get("max_load_per_cpu") is None:
        return None
    why = host.wait_calm(cfg, time.time() + cfg.regression_timeout_seconds)
    if why is None:
        return None
    others = machine.others_line()
    return "release not started: the machine stayed under pressure for %s s: %s%s" % (
        cfg.regression_timeout_seconds, why, "\n" + others if others else "")


def _record(cfg, gid, log, attempt):
    """Append this run's ledger row; rc None when the command never ran or was stopped."""
    stages = logtail.stages(log) or []
    sample = host.sample(cfg)
    _append_attempt(attempts_path(cfg, gid), dict(
        attempt, ended=osx.now(), ok=attempt["rc"] == 0 and not attempt["timed_out"], stages=stages,
        deployed=DEPLOYED_STAGE in stages, host=sample, pressure=host.pressure(cfg, sample),
        others=machine.others_line() or None,
        by={"prog": os.path.basename(sys.argv[0] or ""), "pid": os.getpid(), "host": osx.host()}))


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
                  else (slots.take_regression, slots.busy))
    began = time.time()
    hold = take(cfg, began + cfg.regression_timeout_seconds)
    return hold, (None if hold is not None else busy(cfg, time.time() - began))
