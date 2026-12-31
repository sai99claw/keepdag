"""Run the project's tests through the existing test interface (`scripts/testiface.py`).

The interface owns how a project runs tests (board/config.json `tests.*`); this module only
calls it on a given tree and reads its one result file. Exit codes of the interface:
0 green · 1 red · 86 environment not usable · 2 could not measure · 3 nothing selected.

`classify` is the one reading of an Outcome every pre-merge gate shares (cases, unit tests,
affected tests, their rerun on the base); `ids_overlap` (scripts/testids.py) and `is_case_id` are
the one "id covers id" rule and the one acceptance-case test.
"""

import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time

from . import osx, slots
from .cases import CASE_RE

GREEN, RED, ENV, UNMEASURED = "green", "red", "env", "unmeasured"
NOT_FINISHED = "not_finished"   # a classify kind: rows that did not run or finish, or a run its limit cut

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scripts")
_spec = importlib.util.spec_from_file_location("devloop_testids", os.path.join(SCRIPTS, "testids.py"))
_testids = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_testids)
ids_overlap, nested, id_parent = _testids.ids_overlap, _testids.nested, _testids.parent

# a failing row with no exception whose message only says the test did not run or finish (an adapter
# that does not mark such rows `finished: false`): not finished only in a run its limit cut, or in an
# advisory run (classify). NOT_FINISHED_RE: the message starts so; DEADLINE_RE: it says anywhere that
# a runner's deadline kept the work out ("phase 15 (x): not started", "layer x: ..., stopped at the
# deadline": a project runner that stops itself before its limit, #65)
NOT_FINISHED_RE = re.compile(r"\s*(did not (run|finish|complete|start)|not run|never ran|"
                             r"timed out|timeout|killed|stalled|stopped|interrupted)\b", re.I)
DEADLINE_RE = re.compile(r"\b(not started|never started|stopped at (the|its) deadline|"
                         r"(reached|hit|past) (the|its) deadline)\b", re.I)
CUT_SHARE, CUT_MAX = 10, 180   # cut_margin: a tenth of the limit, at most 3 minutes
# a row's exception that a run cut by its own limit raises in the test it stopped
TIMEOUT_EXC = re.compile(r"(^|\.)(Timeout|TimeoutError|TimeoutExpired|Killed|DidNotRun|NotRun)$")

CAFFEINATE = "/usr/bin/caffeinate"

# a line of an assertion's diff that holds no value: only brackets and markers, or Node's legend (#118);
# "- []" is a value: the whole of an empty one
DIFF_FRAME_RE = re.compile(r"(?![-+] ?(\[\]|\{\}),?$)[-+?^~\s\[\]{}(),;.]*|\+ actual - expected.*")


class Outcome:
    def __init__(self, status, failures=None, env_rows=None, detail="", log_dir=None, rows=None,
                 timed_out=False, elapsed=None, timeout=None, limit=None):
        self.status, self.failures, self.env_rows = status, failures or [], env_rows or []
        self.rows = rows or []
        self.detail, self.log_dir = detail, log_dir
        # `timeout`: the limit the test interface enforced on the run, `limit` what set it (run())
        self.timed_out, self.elapsed, self.timeout, self.limit = timed_out, elapsed, timeout, limit

    def summary(self, limit=30):
        if self.status == GREEN:
            return "green"
        if self.status == ENV:
            return "environment not usable: " + "; ".join(
                str(r.get("why") or r) for r in self.env_rows[:5]) if self.env_rows else self.detail
        if self.status == UNMEASURED:
            return "could not measure: " + self.detail
        lines = ["%d failing:" % len(self.failures)]
        for row in self.failures[:limit]:
            why = reason(row)
            lines.append("- %s%s" % (row.get("id"), ": " + why if why else ""))
        return "\n".join(lines)


def reason(row, limit=300):
    """Why a failing row failed, on one line (#113): its whole message when that fits in `limit` (#118),
    else the message without DIFF_FRAME_RE lines, its first lines and its last (where unittest puts the
    test's own words); or the last of its excerpt, with the exception's name when they do not say it; a
    long one loses its middle. "" when the row has none of them."""
    def lines(key):
        text = re.sub(r"\x1b\[[0-9;]*m", "", str(row.get(key) or ""))
        return [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    said = lines("message")
    if len(" | ".join(said)) > limit:
        said = [line for line in said if not DIFF_FRAME_RE.fullmatch(line)] or said
    if len(" | ".join(said)) > limit:
        said = said[:3] + said[3:][-1:]
    text = " | ".join(said or lines("excerpt")[-1:])
    exc = str(row.get("exception") or "")
    if exc and exc.split(".")[-1] not in text:
        text = exc + ": " + text if text else exc
    if len(text) <= limit:
        return text
    tail = limit // 2
    return text[:limit - tail - 5] + " ... " + text[-tail:]


class Verdict:
    """classify's answer: `kind` GREEN | RED | NOT_FINISHED | ENV | UNMEASURED, `red` the failing
    rows that count, `unfinished` the failing rows that only did not run or finish."""

    def __init__(self, kind, out, red=(), unfinished=()):
        self.kind, self.out, self.red, self.unfinished = kind, out, list(red), list(unfinished)

    def ids(self, rows):
        return [str(r.get("id")) for r in rows]


def is_case_id(ident, ticket=None):
    """True when the test id names an acceptance case (`T<n>Acceptance`, core.cases.CASE_RE), of
    ticket `ticket` when given."""
    found = CASE_RE.findall(str(ident))
    return bool(found) if ticket is None else str(ticket) in found


def of_other_file(ident, path):
    """True when the test id says it is in another file than `path` (#114): a dotted name whose module,
    or a `file::name` id whose file, is not that one. An id that names no file says nothing."""
    ident = str(ident)
    if "::" in ident:
        return not ("/" + path).endswith("/" + ident.split("::")[0].lstrip("./"))
    if not re.fullmatch(r"[\w.]+", ident):
        return False
    module = CASE_RE.split(ident)[0].rstrip(".")
    return bool(module) and os.path.splitext(os.path.basename(path))[0] not in module.split(".")


def row_unfinished(row, cut=False, advisory=False):
    """True when a failing row only says its test did not run or did not finish because of the
    run's limit: marked `finished: false` by the adapter (its proof that the time limit kept the
    test out), or, with `cut` (the run reached its own limit), a timeout exception or (no
    exception) a message saying so. A run that finished in time proves nothing of the kind: a name
    that loads no tests or a run stopped for another reason is red, as is a test that raised
    TimeoutError itself. `advisory` (the affected run and its base rerun, #59: only a test that ran
    and failed counts there) also takes such a message from a run that finished in time."""
    if row.get("finished") is False:
        return True
    exc = str(row.get("exception") or "")
    text = str(row.get("message") or row.get("excerpt") or "")
    if not exc and (cut or advisory) and (NOT_FINISHED_RE.match(text) or DEADLINE_RE.search(text)):
        return True
    return bool(cut and TIMEOUT_EXC.search(exc))


def cut_margin(limit):
    """Seconds before its limit at which a run that ended counts as cut by it (#65): a tenth of the
    limit, at most CUT_MAX. Runners stop on purpose before the limit so that they can still write
    their result: the built-in unittest adapter stops min(30 s, a tenth) before it and then merges
    its shards, and a project runner derived from it stops a whole layer (a browser engine) that
    would not end in time; a tenth, capped at 3 minutes, takes both in. Under 10 s it is 0."""
    return min(CUT_MAX, int(limit) // CUT_SHARE)


def classify(out, advisory=False):
    """The Verdict of a run: GREEN; ENV; NOT_FINISHED when the run's own limit cut it (or only
    unfinished rows failed, row_unfinished); RED when a failing row counts (unfinished rows listed
    apart); UNMEASURED when the interface could not measure, or red came with no failing row. A
    run that ended within cut_margin of its limit counts as cut by it."""
    if out.status in (GREEN, ENV):
        return Verdict(out.status, out)
    if out.status == UNMEASURED:
        return Verdict(NOT_FINISHED if out.timed_out else UNMEASURED, out)
    cut = bool(out.timeout and out.elapsed is not None
               and out.elapsed >= out.timeout - cut_margin(out.timeout))
    failing = [r for r in out.failures if r.get("id")]
    unfinished = [r for r in failing if row_unfinished(r, cut, advisory)]
    red = [r for r in failing if not row_unfinished(r, cut, advisory)]
    kind = RED if red else NOT_FINISHED if unfinished else UNMEASURED
    return Verdict(kind, out, red, unfinished)


PASSING = ("pass", "skip", "xfail")   # a row status that is no red in a green run (testiface rc 0)


def passed_ids(ids, rows):
    """The ids of `ids` (in that order) a run's rows show passed (#77): at least one row that
    covers the id or that it covers (ids_overlap), and every such row `pass`, `skip` or `xfail`
    and not marked `finished: false`. An id with no row, with a failing row, or under a row the
    run's limit kept out (a layer row marked so covers every id under it) did not pass: a run its
    limit cut is resumed with exactly those."""
    out = []
    for ident in ids:
        mine = [r for r in rows if isinstance(r, dict) and r.get("id")
                and ids_overlap(str(r["id"]), str(ident))]
        if mine and all(r.get("status") in PASSING and r.get("finished") is not False for r in mine):
            out.append(ident)
    return out


def _first_line(text):
    """The first line of a message with its numbers (addresses, counts, ports, times) masked."""
    lines = str(text or "").strip().splitlines()
    return re.sub(r"0x[0-9a-fA-F]+|\d+", "#", lines[0]) if lines else ""


def red_before(row, base_rows, same=False):
    """True when the failing `row` of a run on the ticket branch was red before the ticket: a counted
    red row of the same tests' run on the base (`base_rows`, Verdict.red of that run) covers its id
    (ids_overlap). With `same` (the unit gate, #64: its ids are the worker's test files, so a test
    the base lacks fails there to load), it must also fail the same way: the same status and
    exception, and for an `error` the same first message line, numbers aside."""
    for b in base_rows:
        if not ids_overlap(str(row.get("id")), str(b.get("id"))):
            continue
        if not same:
            return True
        if b.get("status") != row.get("status") or (b.get("exception") or None) != (row.get("exception") or None):
            continue
        if row.get("status") == "error" and _first_line(b.get("message")) != _first_line(row.get("message")):
            continue
        return True
    return False


_IFACE = []


def _testiface():
    """scripts/testiface.py, loaded once (its own imports find scripts/; sys.path is put back)."""
    if not _IFACE:
        spec = importlib.util.spec_from_file_location("devloop_testiface", os.path.join(SCRIPTS, "testiface.py"))
        mod = importlib.util.module_from_spec(spec)
        saved = list(sys.path)
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.path[:] = saved
        _IFACE.append(mod)
    return _IFACE[0]


def project_tests(cfg):
    """`tests` of the project's board/config.json as it is now (#76): the file testiface reads at the
    start of every run (`<cfg.root>/board/config.json`), so a limit raised on main while this process
    runs is the one named here too. `cfg.raw` (read when the process started) when cfg has no root
    or the file cannot be read."""
    root = getattr(cfg, "root", None)
    raw = None
    if isinstance(root, str) and root:
        try:
            raw = osx.read_json(os.path.join(root, "board", "config.json"), None)
        except osx.OSFailure:
            raw = None
    if not isinstance(raw, dict):
        raw = getattr(cfg, "raw", None) or {}
    tests = raw.get("tests") if isinstance(raw, dict) else None
    return tests if isinstance(tests, dict) else {}


def enforced(cfg, command, timeout=None, limit=None):
    """(seconds, what set them): the limit the test interface puts on `command` - the project's
    tests.timeout_seconds.<command> (or the interface's default), or the caller's `timeout` (named
    `limit`) when that is smaller, as testiface does with KEEPDAG_TEST_TIMEOUT. The project's value
    is read as testiface reads it, now (project_tests)."""
    iface = _testiface()
    if command not in iface.DEFAULT_TIMEOUTS:
        return (int(timeout) if timeout else None), limit
    own = iface.timeout_of(project_tests(cfg), command)
    if timeout and int(timeout) <= own:
        return int(timeout), limit
    return own, "tests.timeout_seconds.%s" % command


def display_kept_on(cfg, command, ids):
    """#119: macOS draws at 10-20 frames a second while the display is off, headless browsers too, and tests
    that count frames or wait short times go red. The caffeinate that wakes the display and keeps it on
    until this process ends or it is terminated; None off macOS, for a project without devloop.heavy_tests
    (it has no browser tests) and for a light run."""
    heavy = getattr(cfg, "heavy_tests", None)
    if sys.platform != "darwin" or not isinstance(heavy, list) or not heavy or not os.access(CAFFEINATE, os.X_OK) \
            or (command == "run" and slots.light(cfg, list(ids))):
        return None
    fd, log = tempfile.mkstemp(prefix="devloop-display-")
    os.close(fd)
    try:         # -d alone does not wake a display that is off
        awake = osx.spawn(["sh", "-c", '{ "$0" -u -t 5 || echo "waking the display failed (rc $?)"; } & '
                                       'exec "$0" -d -w "$1"', CAFFEINATE, str(os.getpid())], log_path=log)
    except osx.OSFailure as exc:
        os.unlink(log)
        print("display: %s; tests that count frames may go red" % exc, file=sys.stderr)
        return None
    awake.log = log
    return awake


def display_let_go(awake):
    """End what display_kept_on() started; one stderr line when it had failed."""
    early = awake.poll()
    awake.terminate()
    awake.wait()
    with open(awake.log, errors="replace") as fh:
        said = " ".join(fh.read().split())
    os.unlink(awake.log)
    if early is not None:
        said = ("%s; " % said if said else "") + "keeping it on ended early (rc %s)" % early
    if said:
        print("display: %s; tests that count frames may go red" % said[:400], file=sys.stderr)


def run(cfg, code_root, command, ids=(), timeout=None, keep_dir=None, limit=None):
    """Run `preflight`, `quick`, `run <ids>` or `full` on `code_root` (quick maps rc 0/1/86/2 as full does).
    `limit`: what set `timeout`; an unmeasured run whose testiface line blames the caller's
    KEEPDAG_TEST_TIMEOUT gets its value and this name appended to the detail. The Outcome's
    `timeout` / `limit` are the limit testiface enforced and what set it (enforced())."""
    out = keep_dir or tempfile.mkdtemp(prefix="devloop-test-")
    if keep_dir:
        shutil.rmtree(out, ignore_errors=True)
    osx.makedirs(os.path.dirname(out) if keep_dir else out)
    iface = os.path.join(cfg.home, "scripts", "testiface.py")
    env = cfg.env(KEEPDAG_CODE_ROOT=code_root, KEEPDAG_TEST_OUT=out, DEVLOOP_TEST_RUN="1",
                  KEEPDAG_TEST_TIMEOUT=int(timeout) if timeout else None)
    seconds, why = enforced(cfg, command, timeout, limit)   # read as testiface reads it, at the start
    began = time.time()
    awake = display_kept_on(cfg, command, ids)
    try:
        res = osx.run(["python3", iface, command] + list(ids), cwd=code_root, env=env,
                      timeout=(timeout + 120) if timeout else None, what="tests " + command)
    finally:
        osx.stop_marked("KEEPDAG_TEST_OUT", out)
        if awake is not None:
            display_let_go(awake)
    took = dict(elapsed=time.time() - began, timeout=seconds, limit=why)
    if res.timed_out:
        return Outcome(UNMEASURED, detail="%s timed out" % command, log_dir=out, timed_out=True, **took)
    result = None
    try:
        result = osx.read_json(os.path.join(out, "result.json"), None)
    except osx.OSFailure:
        result = None
    rows = (result or {}).get("ids") or []
    failures = [r for r in rows if isinstance(r, dict) and r.get("status") in ("fail", "error")]
    if res.rc == 0:
        return Outcome(GREEN, log_dir=out, rows=rows, **took)
    if res.rc == 1:
        return Outcome(RED, failures=failures, log_dir=out, rows=rows, **took)
    if res.rc == 86:
        env_rows = (result or {}).get("environment_suspect") or []
        if not env_rows:
            try:
                env_rows = osx.read_json(os.path.join(out, "environment_suspect.json"), []) or []
            except osx.OSFailure:
                env_rows = []
        return Outcome(ENV, env_rows=env_rows, detail=_tail(res), log_dir=out, **took)
    detail = _tail(res) or "rc %s" % res.rc
    if limit and timeout and "the caller's KEEPDAG_TEST_TIMEOUT" in detail:
        detail += "; the caller's KEEPDAG_TEST_TIMEOUT was %d s: %s" % (int(timeout), limit)
    return Outcome(UNMEASURED, detail=detail, log_dir=out,
                   timed_out="unmeasured: timeout" in detail, **took)


def select(cfg, code_root, paths, timeout=None):
    """The ids the project's `select --mode branch` gives for the changed files `paths` on
    `code_root`: (ids, unmapped paths, why). `why` is None when select answered (rc 0, or rc 3
    nothing to select: no ids), else the reason it could not map the files (no ids)."""
    out = tempfile.mkdtemp(prefix="devloop-select-")
    try:
        iface = os.path.join(cfg.home, "scripts", "testiface.py")
        env = cfg.env(KEEPDAG_CODE_ROOT=code_root, KEEPDAG_TEST_OUT=out,
                      KEEPDAG_TEST_TIMEOUT=int(timeout) if timeout else None)
        res = osx.run(["python3", iface, "select", "--mode", "branch"], cwd=code_root, env=env,
                      stdin_text="".join(p + "\n" for p in paths),
                      timeout=(timeout + 120) if timeout else None, what="tests select")
    finally:
        shutil.rmtree(out, ignore_errors=True)
    if res.timed_out:
        return [], [], "select timed out"
    if res.rc == 3:
        return [], [], None
    if res.rc != 0:
        return [], [], _tail(res) or "select rc %s" % res.rc
    ids, unmapped = [], []
    for line in res.out.splitlines():
        line = line.strip()
        if line.startswith("unmapped "):
            unmapped.append(line[len("unmapped "):])
        elif line and line not in ids:
            ids.append(line)
    return ids, unmapped, None


def loadable(cfg, code_root, paths, timeout=None, problems=None):
    """{path: [test ids that load]} the project's `loadable` gives for the test files `paths` on
    `code_root` (#57); {} when it is not provided or gives no answer (a path left out: no answer).
    A path whose answer is not a list of non-empty strings is no answer either. `problems` (a
    list, when given) gets one line per answer that was refused: the interface could not answer
    (other than rc 3, not provided), or a path's answer is no list of ids."""
    out = tempfile.mkdtemp(prefix="devloop-loadable-")
    try:
        iface = os.path.join(cfg.home, "scripts", "testiface.py")
        env = cfg.env(KEEPDAG_CODE_ROOT=code_root, KEEPDAG_TEST_OUT=out,
                      KEEPDAG_TEST_TIMEOUT=int(timeout) if timeout else None)
        res = osx.run(["python3", iface, "loadable"], cwd=code_root, env=env,
                      stdin_text="".join(p + "\n" for p in paths),
                      timeout=(timeout + 120) if timeout else None, what="tests loadable")
    finally:
        shutil.rmtree(out, ignore_errors=True)
    problems = [] if problems is None else problems
    if res.timed_out or res.rc not in (0, 3):
        problems.append("loadable %s" % ("timed out" if res.timed_out else
                                         "rc %s: %s" % (res.rc, _tail(res) or "no output")))
        return {}
    try:
        answer = json.loads(res.out) if res.rc == 0 else {}
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        problems.append("loadable gave no JSON object")
        return {}
    found = {}
    for p, v in answer.items():
        if p not in paths:
            continue
        if isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v):
            found[p] = list(v)
        else:
            problems.append("%s: the answer is no list of test ids" % p)
    return found


def _tail(res):
    lines = (res.err or res.out or "").strip().splitlines()
    return lines[-1] if lines else ""
