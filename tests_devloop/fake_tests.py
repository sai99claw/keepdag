#!/usr/bin/env python3
"""Stand-in project tests for the loop tests, behind the real test interface.
case_<n> passes when impl_<n>.txt says ok; `full` also fails while red.txt exists.
preflight reports an unusable environment while $KEEPDAG_ROOT/.env-bad exists.
#58: suite.label (in `full` while tests/expect_label.txt exists) passes when label.txt says what it expects.
#59: a unit module's `# sleeps N`, `# unmeasured`, `# did not run while [path, text]`, `# skips while [path, text]` and
`# raises timeout while [path, text]` lines (see rerun_row); $FAKE_CASE_SLEEP (seconds) slows the case
run outside the red check. $FAKE_RUN_TIMEOUTS: append "<red|cases|ids> <KEEPDAG_TEST_TIMEOUT>" per run.
$FAKE_INTERVALS: append "tests <command> <start> <end>" there on exit."""

import atexit
import glob
import json
import os
import sys
import time

cmd, ids = sys.argv[1], sys.argv[2:]
STARTED = time.time()
if os.environ.get("FAKE_INTERVALS"):
    atexit.register(lambda: open(os.environ["FAKE_INTERVALS"], "a").write(
        "tests %s %.3f %.3f\n" % (cmd, STARTED, time.time())))
if os.environ.get("FAKE_SLOT_SEEN"):  # issue #7: the slot this test run ran under
    with open(os.environ["FAKE_SLOT_SEEN"], "w") as fh:
        fh.write(os.environ.get("DEVLOOP_SLOT") or "")
out = os.environ.get("KEEPDAG_TEST_OUT", ".")
if os.environ.get("FAKE_NEED_SETUP") and not os.path.exists(".setup-done"):  # #36: needs worktree_setup
    print("no .setup-done in this folder")
    sys.exit(86)


def write(rows):
    json.dump({"schema": 1, "ids": rows, "environment_suspect": []}, open(os.path.join(out, "result.json"), "w"))
    sys.exit(1 if any(r["status"] == "fail" for r in rows) else 0)


def ok(n):
    path = "impl_%s.txt" % n
    return os.path.exists(path) and open(path).read() == "ok"


def label_row():   # #58: an old test asserting a label a ticket may redefine
    want = open("tests/expect_label.txt").read().strip()
    have = open("label.txt").read().strip() if os.path.exists("label.txt") else ""
    if want == have:
        return {"id": "suite.label", "status": "pass"}
    return {"id": "suite.label", "status": "fail", "message": "label %r != expected %r" % (have, want)}


def flaky_row(i):   # #109: fails on its first run in this folder, passes on every later run
    mark = ".ran-" + i
    if not os.path.exists(mark):
        open(mark, "w").close()
        return {"id": i, "status": "fail", "message": "first run of " + i}
    return {"id": i, "status": "pass"}


def flaky_rows(prefix):   # #109: one flaky_row per <prefix>_<name>.txt in the cwd, sorted by name
    names = sorted(os.path.basename(p)[len(prefix) + 1:-4] for p in glob.glob(prefix + "_*.txt"))
    return [flaky_row(prefix + "." + n) for n in names]


if cmd == "preflight":
    if os.path.exists(os.path.join(os.environ["KEEPDAG_ROOT"], ".env-bad")):
        print(json.dumps([{"engine": "screen", "why": "screen locked"}]))
        sys.exit(86)
    sys.exit(0)
if cmd == "quick":   # #108: the optional quick stage a regression runs after preflight
    if os.path.exists(os.path.join(os.environ["KEEPDAG_ROOT"], ".quick-broken")):
        sys.exit(2)
    if os.path.exists(os.path.join(os.environ["KEEPDAG_ROOT"], ".quick-env-bad")):
        json.dump({"schema": 1, "ids": [], "environment_suspect": [{"engine": "quick", "why": "quick env bad"}]},
                  open(os.path.join(out, "result.json"), "w"))
        sys.exit(86)
    rows = [{"id": "quick.base", "status": "pass"}]
    if os.path.exists("quick-red.txt"):
        rows.append({"id": "quick.red", "status": "fail", "message": "quick table conflict"})
    rows += flaky_rows("quickflaky")   # #109
    write(rows)


def case_row(i):
    n = i.split("_", 1)[1]
    status = "pass" if ok(n) else "fail"
    if os.path.exists("cases/case_%s.weak" % n):
        status = "pass"
    if os.path.exists("cases/case_%s.error" % n):
        status = "error"
    if os.path.exists("cases/case_%s.skip" % n):   # #166: a case row reported as skip
        status = "skip"
    if os.path.exists("cases/case_%s.xfail" % n):   # #166: a case row reported as xfail
        status = "xfail"
    mark = "Unnamed" if os.path.exists("cases/case_%s.unnamed" % n) else "T%sAcceptance" % n
    row = {"id": "%s.%s.test_it" % (i, mark), "status": status}
    passmsg = "cases/case_%s.passmsg" % n
    if os.path.exists(passmsg):   # #202: a row that says what it checked, also printed into run.log
        row["message"] = open(passmsg).read().strip()
        print("%s: %s" % (row["id"], row["message"]))
    return row


if cmd == "run" and os.environ.get("FAKE_RUN_TIMEOUTS"):
    with open(os.environ["FAKE_RUN_TIMEOUTS"], "a") as fh:
        fh.write("%s %s\n" % ("red" if os.path.basename(os.getcwd()).startswith("red-t") else
                               "cases" if any(i.startswith("case_") for i in ids) else "ids",
                               os.environ.get("KEEPDAG_TEST_TIMEOUT")))
if cmd == "run" and (not ids or not all(i.startswith("case_") for i in ids)):   # #109: a regression's rerun of failed ids (#74: mixed with case ids in a merge gate)
    if os.environ.get("FAKE_RUN_IDS"):
        with open(os.environ["FAKE_RUN_IDS"], "a") as fh:
            fh.write(" ".join(ids) + "\n")
    if os.path.exists(os.path.join(os.environ["KEEPDAG_ROOT"], ".rerun-broken")):
        sys.exit(2)

    def rerun_row(i):
        if i == "suite.base" or i == "quick.base":
            return {"id": i, "status": "pass"}
        if i == "suite.red":
            return {"id": i, "status": "fail" if os.path.exists("red.txt") else "pass"}
        if i == "suite.label":
            return label_row()
        if i == "quick.red":
            return {"id": i, "status": "fail" if os.path.exists("quick-red.txt") else "pass"}
        if i.startswith("impl."):
            f = i[len("impl."):]
            return {"id": i, "status": "pass" if os.path.exists(f) and open(f).read() == "ok" else "fail"}
        if i.startswith("flaky.") or i.startswith("quickflaky."):
            return flaky_row(i)
        for folder in ("tests", "cases"):
            unit = os.path.join(folder, i.replace(".", "/") + ".py")
            if os.path.isfile(unit):   # D-118: a worker's unit test module, red while its file says FAIL
                text = open(unit).read()
                for line in text.splitlines():
                    if line.startswith("# sleeps "):   # #59: a slow test (the affected run's time limit stops it)
                        time.sleep(float(line[len("# sleeps "):]))
                    if line.startswith("# red in trees "):   # #74: `["<prefix>", ...]`: red in a folder named so
                        here = os.path.basename(os.getcwd())
                        if any(here.startswith(p) for p in json.loads(line[len("# red in trees "):])):
                            return {"id": i, "status": "fail", "message": "AssertionError: red in " + here}
                    if line.startswith("# unmeasured"):   # #59: the run cannot measure (rc 2)
                        sys.exit(2)
                    if line.startswith("# did not run while "):   # #59: `["<path>", "<text>"]`: no answer while <path> has <text>
                        path, want = json.loads(line[len("# did not run while "):])
                        if os.path.isfile(path) and want in open(path).read():
                            return {"id": i, "status": "error", "message": "did not run: no test answered this id"}
                    if line.startswith("# skips while "):   # #64: `["<path>", "<text>"]`: a skip while <path> has <text>
                        path, want = json.loads(line[len("# skips while "):])
                        if os.path.isfile(path) and want in open(path).read():
                            return {"id": i, "status": "skip", "message": "skipped here"}
                    if line.startswith("# raises timeout while "):   # a test that itself raises TimeoutError, in time
                        path, want = json.loads(line[len("# raises timeout while "):])
                        if os.path.isfile(path) and want in open(path).read():
                            return {"id": i, "status": "error", "exception": "TimeoutError",
                                    "message": "TimeoutError: the pad did not answer in 1s"}
                for line in text.splitlines():   # #58: `# expects ["<path>", "<text>"]`: red while <path> lacks <text>
                    if line.startswith("# expects "):
                        path, want = json.loads(line[len("# expects "):])
                        if not (os.path.isfile(path) and want in open(path).read()):
                            return {"id": i, "status": "fail",
                                    "message": "Traceback\nAssertionError: %r not in %s" % (want, path)}
                return {"id": i, "status": "fail" if "FAIL" in text else "pass"}
        return {"id": i, "status": "error", "message": "unknown id"}

    rows = [case_row(i) if i.startswith("case_") else rerun_row(i) for i in ids]
    json.dump({"schema": 1, "ids": rows, "environment_suspect": []}, open(os.path.join(out, "result.json"), "w"))
    sys.exit(1 if any(r["status"] in ("fail", "error") for r in rows) else 0)
# #199: $KEEPDAG_ROOT/.red-unmeasured holds one letter per red check; 'u' makes that red check unmeasured (exit 2)
_red_marker = os.path.join(os.environ.get("KEEPDAG_ROOT") or ".", ".red-unmeasured")
if cmd == "run" and os.path.basename(os.getcwd()).startswith("red-t") and os.path.exists(_red_marker):
    _letters = open(_red_marker).read().strip()
    if _letters[1:]:
        with open(_red_marker, "w") as fh:
            fh.write(_letters[1:])
    else:
        os.remove(_red_marker)
    if _letters[:1] == "u":
        print("fake: the red check cannot run here")
        sys.exit(2)
if cmd == "run":
    if os.environ.get("FAKE_CASE_SLEEP") and not os.path.basename(os.getcwd()).startswith("red-t"):
        time.sleep(float(os.environ["FAKE_CASE_SLEEP"]))   # a slow case run (not the red check)
    rows = [case_row(i) for i in ids]
    json.dump({"schema": 1, "ids": rows, "environment_suspect": []}, open(os.path.join(out, "result.json"), "w"))
    sys.exit(1 if any(r["status"] in ("fail", "error") for r in rows) else 0)
if cmd == "full":
    moves = os.environ.get("FAKE_MAIN_DURING_FULL")   # #71: main moves while the full run is in progress
    marker = os.path.join(os.path.dirname(os.environ.get("FAKE_PLAN") or "."), "main-moved-during-full")
    if moves and not os.path.exists(marker):
        import subprocess
        root = os.environ["KEEPDAG_ROOT"]
        paths = []
        for rel, text in json.loads(moves).items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
            open(os.path.join(root, rel), "w").write(text)
            paths.append(rel)
        subprocess.run(["git", "-C", root, "add", "--"] + paths, check=True)
        subprocess.run(["git", "-C", root, "commit", "-q", "-m", "main moves during full", "--"] + paths, check=True)
        open(marker, "w").write("x")
    rows = [{"id": "suite.base", "status": "pass"}]
    rows += [{"id": "impl." + os.path.basename(p), "status": "pass" if open(p).read() == "ok" else "fail"}
             for p in sorted(glob.glob("impl_*.txt"))]
    if os.path.exists("red.txt"):
        rows.append({"id": "suite.red", "status": "fail"})
    if os.path.exists("tests/expect_label.txt"):
        rows.append(label_row())
    rows += flaky_rows("flaky")   # #109
    write(rows)
sys.exit(2)
