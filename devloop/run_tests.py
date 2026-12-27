#!/usr/bin/env python3
"""run_tests <ids...> : run test ids on the current tree, for agents (worker, verifier, fixer).

Goes through the project's test interface like everything else, but keeps its output in the
agent's own run directory ($DEVLOOP_RUN_DIR), never in the project checkout. Prints a short
summary. Exit: 0 green · 1 red · 86 environment not usable · 2 could not measure.

It takes a test run (core/slots.take_test_run: outside an agent's slot a machine slot; inside an
agent too, one of the devloop.max_test_runs places for a heavy run (devloop.heavy_tests) and no regression holding the machine). It waits
at most WAIT seconds for a place, and not at all for the rest; when it gets none it runs nothing,
says "machine busy" on stderr and exits 2. When no place is free and `ids` mixes heavy and light tests,
the light ones run at once and only the heavy ones wait (two summaries; the exit is that of the worse). Until a run of the same ids starts, <run dir>/not-run.json (NOT_RUN)
names them and when the wait began: the next call keeps that position in the line, and the issuer sees
what the agent could not measure (#111).
SIGTERM, SIGINT or SIGHUP stops the tests with it.
The test run gets DEVLOOP_SLOT when it took a slot, so anything devloop-started inside it takes no
slot of its own.
"""

import json
import os
import signal
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import osx, slots, testrun  # noqa: E402
from core.config import Config  # noqa: E402
from core.gitx import Git  # noqa: E402

WAIT = 300      # seconds; it uses the agent's own time
CODES = {testrun.GREEN: 0, testrun.RED: 1, testrun.ENV: 86, testrun.UNMEASURED: 2}


def not_run(base):
    """{"since", "ids"} of <base>/not-run.json, {} when there is none."""
    try:
        with open(os.path.join(base, slots.NOT_RUN)) as fh:
            rec = json.load(fh)
    except (OSError, ValueError):
        return {}
    return rec if isinstance(rec, dict) and isinstance(rec.get("since"), (int, float)) else {}


def keep_not_run(base, since, ids):
    path = os.path.join(osx.makedirs(base), slots.NOT_RUN)
    if ids:
        osx.atomic_write(path, json.dumps({"since": since, "ids": ids}) + "\n")
    elif os.path.exists(path):
        os.unlink(path)


def on_stop(signum, frame):
    sys.exit(2)      # unwinds osx.run, which stops the test command


def split(cfg, ids):
    """(light, heavy) when `ids` mixes light runs (slots.light) with heavy ones, else None."""
    light = [i for i in ids if slots.light(cfg, [i])]
    heavy = [i for i in ids if i not in light]
    return (light, heavy) if heavy and slots.light(cfg, light) and light else None


def run_part(cfg, slot, ids, base):
    """Run `ids` in the taken `slot`, print the summary and return the exit code."""
    if slot.path:
        os.environ[slots.ENV] = slot.path
    try:
        out = tempfile.mkdtemp(prefix="tests-", dir=osx.makedirs(base or tempfile.gettempdir()))
        before = Git(os.getcwd()).content_tree()
        result = testrun.run(cfg, os.getcwd(), "run", ids, keep_dir=out)
        # #105: which content these results are for; None when it changed while the tests ran
        osx.atomic_write(os.path.join(out, "tree.json"), json.dumps(
            {"tree": before if before == Git(os.getcwd()).content_tree() else None, "ids": ids}) + "\n")
    finally:
        if slot.path:
            os.environ.pop(slots.ENV)
        slot.release()
    print(result.summary())
    print("(log: %s)" % out, flush=True)
    return CODES[result.status]


def main(argv=None):
    ids = list(sys.argv[1:] if argv is None else argv)
    if not ids:
        print("usage: run_tests.py <test id>...", file=sys.stderr)
        return 2
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, on_stop)
    slot, codes = None, []
    try:
        cfg = Config()
        base = os.environ.get("DEVLOOP_RUN_DIR")
        left = not_run(base) if base else {}
        since = left.get("since") or time.time()
        waits = list(dict.fromkeys([*(left.get("ids") or []), *ids]))
        if base:          # before the wait: the agent's tool may stop this process in it
            keep_not_run(base, since, waits)

        def take(part, wait):
            return slots.take_test_run(cfg, time.time(), " ".join(
                x for x in (os.environ.get("DEVLOOP_ROLE"), "run_tests") if x), time.time() + wait, part, since=since,
                accepted=os.environ.get("DEVLOOP_ROLE") in slots.FIRST_ROLES)
        parts = [ids]
        mixed = split(cfg, ids)
        if mixed:         # in one run when a place is free now; else the light ones do not wait for one
            slot = take(ids, 0)
            parts = [ids] if slot else mixed
        for part in parts:
            slot = slot or take(part, WAIT)
            if slot is None:
                print("run_tests: machine busy (a full test run holds the machine or every machine slot is taken); %s"
                      % ("nothing was run" if len(parts) == 1 else "not run, give only these again: " + " ".join(part)),
                      file=sys.stderr, flush=True)
                codes.append(2)
                continue
            waits = [i for i in waits if i not in part]
            if base:
                keep_not_run(base, since, waits)
            taken, slot = slot, None
            codes.append(run_part(cfg, taken, part, base))
    except osx.OSFailure as exc:
        print("run_tests: %s" % exc, file=sys.stderr)
        return 2
    finally:
        if slot is not None:
            slot.release()
    return next(c for c in (1, 86, 2, 0) if c in codes)


if __name__ == "__main__":
    sys.exit(main())
