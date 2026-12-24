#!/usr/bin/env python3
"""regression --branch int/gK --out result.json : the one big verification of an integration branch.

Started only by ticket_controller. Runs the project's `preflight`, then `quick` (optional
`tests.quick`; undeclared it is a built-in no-op), then `full`, on a throwaway worktree at the
branch head. A red, env or unmeasured quick ends the regression there (summary "quick: …") and
full does not run. An unusable environment is not red: it is reported as "env" and nobody is sent
to fix code for it.

Holds one machine slot (devloop.machine_slots) from before preflight until full has ended, or with
devloop.regression_exclusive the whole machine (the mark slots/exclusive, then slots/tests once every
other test run has ended; agents keep running beside it); its test commands run with
DEVLOOP_MACHINE=<the mark's path> and take nothing. The wait for it is
limited by regression_timeout_seconds, and the run gets its own regression_timeout_seconds from
when the slot (or the machine) is taken: preflight, quick, full and the rerun share it.

A red quick or full with 1 to RERUN_AT_MOST (5) failing rows gets one second look: exactly those
ids run once more with the project's `run <ids>` (one call, same worktree, same slot, within the
time left; logs in <logs>/<stage>-rerun). A failing id whose rerun answered (rc 0 or 1) with every
row of it or nested under it ("<id>." prefix) passing, at least one, is flaky: it no longer counts
as red. All flaky: the stage is green (a flaky quick goes on to full). Some still red: red with only
those. 6 or more failing rows, or a rerun that cannot answer (rc 86, 2): no change. The rerun is the
gate's one second look, not a fix: no agent hides a flaky test with sleeps or retries in the test.

Machine pressure (#89), only when the project sets devloop.max_load_per_cpu (unset, all of this is
skipped and the regression is what it was): it waits for core/host.wait_calm before taking its slot
(stage "calm"; not calm within regression_timeout_seconds: unmeasured, naming the pressure and the
other runs on this machine). Each quick and full that ran is sampled when it ends, into the report's
"host" {stage: {"at", "load1", "cpus", "mem_available", "pressure", "others"}}. A red stage that
ended under pressure waits for calm (within the time left) before its second look, and that look
reruns every failing id however many (RERUN_AT_MOST is for a calm machine); its flaky entries carry
"pressure", the sentence measured. Still not calm at the deadline: the stage is env (summary: the
pressure and the other runs), not red, so no fixer is sent for it. Red after a calm rerun is red.

Exit: 0 green · 1 red · 86 environment not usable · 2 could not measure. The same outcome is
written to --out as {"status", "sha", "summary", "failures", "flaky"} (and "host", above): failures
are the first run's rows of the still-red cases (the summary names only those), flaky is
[{"id", "message"}, ...] of the cases that passed on a rerun (quick's first, then full's; message from the first run, null when it
had none, "pressure" as above), [] when none did.

SIGTERM, SIGINT or SIGHUP stops it: the worktree is removed, the slot (or machine) released, the
live record dropped, and --out says {"status": "unmeasured", "signal": "<SIGNAME>", "summary":
"stopped by <SIGNAME> during <stage>; ...", ...} (exit 2).
A stop signal also stops the test command it started: osx.run stops testiface.py's process group,
and testiface.py stops the test command's.
"""

import argparse
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import agents, host, inflight, machine, osx, slots, testrun, worktrees  # noqa: E402
from core.config import Config  # noqa: E402
from core.gitx import Git  # noqa: E402

RERUN_AT_MOST = 5
CODES = {testrun.GREEN: 0, testrun.RED: 1, testrun.ENV: 86, testrun.UNMEASURED: 2}
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
NOW = {}   # the stage and sha of the live record last written: what a stop signal interrupted


def live_name(branch):
    return "regression-" + branch.replace("/", "-")


def put_live(cfg, branch, sha, out_path, stage, stamp=None):
    """Write (or rewrite) this regression's live record; `since` is when `stage` began."""
    NOW.update(stage=stage, sha=sha)
    inflight.put(cfg, live_name(branch), {
        "kind": "regression", "stamp": stamp or osx.stamp(),
        "group": branch[len("int/"):] if branch.startswith("int/") else branch,
        "branch": branch, "sha": sha, "exclusive": bool(cfg.regression_exclusive),
        "result": out_path, "stage": stage, "since": osx.now()})


def watching(cfg):
    """True when the project set devloop.max_load_per_cpu: only then does pressure weigh in (#89)."""
    return getattr(cfg, "values", {}).get("max_load_per_cpu") is not None


def not_calm(why):
    """The sentence of a wait for calm that ran out: the pressure, and who else runs here."""
    return "; ".join(x for x in ("the machine was still under pressure at the deadline: " + why,
                                 machine.others_line()) if x)


def measure(cfg, readings, stage):
    """When watching: sample the machine as `stage` ends into `readings` and return its pressure
    sentence (None = calm). Not watching: None, nothing recorded."""
    if not watching(cfg):
        return None
    try:
        load1 = os.getloadavg()[0]
    except (OSError, AttributeError):
        load1 = None
    reading = {"at": osx.now(), "load1": load1, "cpus": os.cpu_count(), "mem_available": host.memory_available()}
    reading["pressure"] = host.pressure(cfg, reading)
    reading["others"] = machine.others_line()
    readings[stage] = reading
    return reading["pressure"]


def verify(cfg, branch, out_path):
    repo = Git(cfg.root)
    sha = repo.sha(branch)
    if not sha:
        raise osx.OSFailure("branch %s does not exist" % branch)
    began = time.time()
    if watching(cfg) and host.pressure(cfg) is not None:
        put_live(cfg, branch, sha, out_path, "calm")
        why = host.wait_calm(cfg, began + cfg.regression_timeout_seconds)
        if why is not None:
            osx.write_json(out_path, {"status": testrun.UNMEASURED, "sha": sha,
                                      "summary": "could not measure: " + not_calm(why),
                                      "failures": [], "flaky": [], "at": osx.now()})
            return CODES[testrun.UNMEASURED]
    if slots.needed(cfg):
        stage = "machine" if cfg.regression_exclusive else "slot"
    else:
        stage = "preflight"
    put_live(cfg, branch, sha, out_path, stage)
    take, busy = ((slots.take_machine, slots.machine_busy) if cfg.regression_exclusive
                  else (slots.take_regression, slots.busy))
    slot = take(cfg, began + cfg.regression_timeout_seconds)
    if slot is None:
        osx.write_json(out_path, {"status": testrun.UNMEASURED, "sha": sha,
                                  "summary": "could not measure: " + busy(cfg, time.time() - began),
                                  "failures": [], "flaky": [], "at": osx.now()})
        return CODES[testrun.UNMEASURED]
    if slot.path:                   # testrun.run passes cfg.env(), a copy of os.environ: nested runs take nothing
        os.environ[slots.MACHINE_ENV if cfg.regression_exclusive else slots.ENV] = slot.path
    presence = machine.register(cfg.name, "regression")
    if presence.path:
        os.environ[machine.RUN_ENV] = presence.path
    try:
        return _verify(cfg, repo, branch, sha, out_path, time.time() + cfg.regression_timeout_seconds)
    finally:
        if presence.path:
            os.environ.pop(machine.RUN_ENV, None)
        presence.release()
        slot.release()


def passed_again(ident, rows):
    """True when the rerun `rows` hold at least one row for `ident` or nested under it, all "pass"."""
    mine = [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)
            and (r["id"] == ident or r["id"].startswith(ident + "."))]
    return bool(mine) and all(r.get("status") == "pass" for r in mine)


def second_look(cfg, tree, logs, stage, outcome, deadline, pressure=None):
    """Rerun a red `stage`'s 1..RERUN_AT_MOST failing ids once; returns (outcome, flaky) where
    outcome keeps only the still-red first-run rows (GREEN when none) and flaky lists the rest.
    `pressure` (the sentence measured as the stage ended): wait for calm first and rerun every
    failing id; not calm by `deadline` = ENV."""
    ids = [r.get("id") for r in outcome.failures]
    if (outcome.status != testrun.RED or not ids or (pressure is None and len(ids) > RERUN_AT_MOST)
            or not all(isinstance(i, str) and i for i in ids)):
        return outcome, []
    if pressure is not None:
        still = host.wait_calm(cfg, deadline)
        if still is not None:
            return testrun.Outcome(testrun.ENV, detail=not_calm(still), log_dir=outcome.log_dir), []
    again = testrun.run(cfg, tree, "run", ids, timeout=max(1, deadline - time.time()),
                        keep_dir=os.path.join(logs, stage + "-rerun"))
    if again.status not in (testrun.GREEN, testrun.RED):   # rc 86 / 2 / timeout: no answer
        return outcome, []
    red = [r for r in outcome.failures if not passed_again(r["id"], again.rows)]
    flaky = [dict({"id": r["id"], "message": r.get("message")}, **({} if pressure is None else {"pressure": pressure}))
             for r in outcome.failures if r not in red]
    if not flaky:
        return outcome, []
    status = testrun.RED if red else testrun.GREEN
    return testrun.Outcome(status, failures=red, log_dir=outcome.log_dir, rows=outcome.rows), flaky


def _verify(cfg, repo, branch, sha, out_path, deadline):
    tree = os.path.join(cfg.worktree_root, "regression-" + branch.replace("/", "-"))
    try:
        worktrees.detached_tree(cfg, repo, tree, sha)
    except worktrees.SetupFailed as exc:
        osx.write_json(out_path, {"status": testrun.ENV, "sha": sha, "summary": str(exc),
                                  "failures": [], "flaky": [], "at": osx.now()})
        return CODES[testrun.ENV]
    logs = cfg.runs_dir("regression", branch.replace("/", "-"))
    summary, flaky, readings = None, [], {}
    try:
        put_live(cfg, branch, sha, out_path, "preflight")
        result = testrun.run(cfg, tree, "preflight",
                             timeout=max(1, min(600, deadline - time.time())),
                             keep_dir=os.path.join(logs, "preflight"))
        if result.status == testrun.RED:   # preflight has no "red": treat as environment
            result = testrun.Outcome(testrun.ENV, detail="preflight failed", log_dir=result.log_dir)
        if result.status == testrun.GREEN:
            put_live(cfg, branch, sha, out_path, "quick")
            result = testrun.run(cfg, tree, "quick", timeout=max(1, deadline - time.time()),
                                 keep_dir=os.path.join(logs, "quick"))
            result, flaky = second_look(cfg, tree, logs, "quick", result, deadline,
                                        measure(cfg, readings, "quick"))
            if result.status != testrun.GREEN:   # a red quick ends it before the full suite
                summary = "quick: " + result.summary()
            else:
                put_live(cfg, branch, sha, out_path, "full")
                result = testrun.run(cfg, tree, "full", timeout=max(1, deadline - time.time()),
                                     keep_dir=os.path.join(logs, "full"))
                result, more = second_look(cfg, tree, logs, "full", result, deadline,
                                           measure(cfg, readings, "full"))
                flaky += more
    finally:
        repo.remove_worktree(tree)
    report = {"status": result.status, "sha": sha,
              "summary": result.summary() if summary is None else summary,
              "failures": result.failures, "flaky": flaky, "logs": result.log_dir, "at": osx.now()}
    if readings:
        report["host"] = readings
    osx.write_json(out_path, report)
    return CODES[result.status]


def stopped_report(signum, stage, sha):
    """The --out of a regression stopped by `signum` during `stage` (sha None when not known)."""
    name = signal.Signals(signum).name
    report = {"status": testrun.UNMEASURED, "signal": name,
              "summary": "stopped by %s during %s; nothing was measured (a controller restart "
                         "leaves a running regression alone, so whatever sent it stopped the "
                         "controller's processes too)" % (name, stage),
              "failures": [], "flaky": [], "at": osx.now()}
    if sha:
        report["sha"] = sha
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--branch", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    cfg = None
    got = []
    def on_signal(signum, frame):
        for sig in STOP_SIGNALS:            # the cleanup in the finally blocks runs undisturbed
            signal.signal(sig, signal.SIG_IGN)
        got.append(signum)
        raise agents.Interrupted("signal %d" % signum)
    for sig in STOP_SIGNALS:
        signal.signal(sig, on_signal)
    try:
        cfg = Config()
        return verify(cfg, args.branch, args.out)
    except agents.Interrupted:
        try:
            osx.write_json(args.out, stopped_report(got[0], NOW.get("stage", "start"), NOW.get("sha")))
        except osx.OSFailure as exc:
            print("regression: %s" % exc, file=sys.stderr)
        return 2
    except osx.OSFailure as exc:
        print("regression: %s" % exc, file=sys.stderr)
        try:
            osx.write_json(args.out, {"status": testrun.UNMEASURED, "summary": str(exc), "at": osx.now()})
        except osx.OSFailure:
            pass
        return 2
    finally:
        if cfg is not None:
            inflight.drop(cfg, live_name(args.branch))


if __name__ == "__main__":
    sys.exit(main())
