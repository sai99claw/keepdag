#!/usr/bin/env python3
"""The project test interface: seven commands, one result file (D-071 C6, `docs/design/
project-runnable-entries.md` §4 "How A invokes a command").

    python3 scripts/testiface.py [--suspect-file F] preflight
    python3 scripts/testiface.py quick
    printf '%s\\n' scripts/event.py | python3 scripts/testiface.py select --mode branch
    python3 scripts/testiface.py select --mode base
    printf '%s\\n' tests/test_event.py | python3 scripts/testiface.py loadable
    python3 scripts/testiface.py run test_event browser:safari:test_login
    python3 scripts/testiface.py select --changed demo/web/app.js verify/a/test_x.py   # or --since SHA
    python3 scripts/testiface.py run --since main        # select as above, then run those ids (not `quick`)
    python3 scripts/testiface.py full
    python3 scripts/testiface.py regression --tag example
    actl test <command> …                     # the same thing through the entry

**The only place A runs a project's tests.** `gate.sh` (and, after row 3c, verify-case) call this
and nothing else; A knows *when* to test and *what to do with the result*, the project knows
*which ids* and *how to run them*. The command for each name is `tests.<command>` in
`KEEPDAG_ROOT/board/config.json` — a shell string — or, when that key is null or absent, the built-in:

    preflight   rc 0 (nothing to check)
    quick       rc 0 (nothing to check; optional: a fast subset regression runs between
                preflight and full, so a red ends the regression before the full suite)
    select      python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" select
    loadable    optional: the test files on stdin -> one JSON object {path: [test ids that load]}
                on stdout (a path left out = no answer for it); built-in for the unittest
                adapter (`adapter-unittest.py loadable`), none for others (rc 3, not provided)
    run / full  follow `tests.adapter` (unittest or junit): absent, null or "unittest" gives
                python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" run / full; "junit" gives
                python3 "$KEEPDAG_HOME/scripts/adapter-junit.py" run / full (config `tests.junit`);
                any other value with that command undeclared is rc 2
    regression  python3 "$KEEPDAG_HOME/scripts/verify.py" --result "$KEEPDAG_TEST_OUT/result.json"

It runs as `sh -c "$cmd \\"\\$@\\"" keepdag-test <args…>` with cwd `KEEPDAG_CODE_ROOT`, a fresh empty
`KEEPDAG_TEST_OUT` (the caller's, which must be absent or empty, else `<reports_dir>/t<n>/<run_id>/
<command>/` or `<reports_dir>/gate/<run_id>/<command>/`) and env `KEEPDAG_HOME KEEPDAG_ROOT KEEPDAG_CODE_ROOT
KEEPDAG_TEST_OUT KEEPDAG_TEST_MODE KEEPDAG_TICKET KEEPDAG_RUN_ID KEEPDAG_TEST_TIMEOUT`. `KEEPDAG_HOME` is the A this file lives
in: the built-in adapter is always the one next to it (the gate's companion rule, D-071 C3).

Every `tests.*` setting comes from `KEEPDAG_ROOT/board/config.json` (the project's config, the main
checkout), never from the tree under test's own `board/config.json`, which on a ticket or
integration branch may be older than main (#76). A command takes its time limit from
`KEEPDAG_TEST_TIMEOUT` (the limit this file enforces) and any other setting from
`$KEEPDAG_ROOT/board/config.json`; reading them from `$KEEPDAG_CODE_ROOT/board/config.json` gets the
branch's stale values. When the tree's own file disagrees on an operational key (`OPERATIONAL`), the
command's log gets one line `testiface: the project's board/config.json ... is in force` ahead of
what the command printed.

Stdout + stderr go to `$KEEPDAG_TEST_OUT/<command>.log`; a command that writes that file itself (the
unittest adapter writes `run.log` / `full.log`) keeps it, and what it printed is appended after.
`select`'s stdout is also printed here (the ids); `select` / `preflight` stderr is echoed to this
stderr (the caller shows it). A reads decisions only from exit codes, `select`'s stdout and
`result.json` — never from the log.

## Exit codes (after validation; one meaning each)
0 green (result validated) · 1 red (result validated, ≥1 fail/error row) · 86 environment suspect
(rows copied to `--suspect-file` and `$KEEPDAG_TEST_OUT/environment_suspect.json`) · 2 unmeasured, the
reason on stderr · 3 `select` / `regression` had nothing to select (the command's own rc 3),
or `loadable` is not provided.

**Every "could not answer" is rc 2, never 0 and never 1** (§5.5): a timeout
(`tests.timeout_seconds.<command>`, defaults 60/600/60/1800/3600/2700; a caller's `KEEPDAG_TEST_TIMEOUT`
that is a smaller positive integer wins — verify-case passes `verify_case.timeout_seconds` that
way, #163) is `unmeasured: timeout`. On a timeout the test command's process group gets SIGTERM,
then up to `tests.timeout_grace_seconds` (default 10, at most 60) to end, then SIGKILL for what is
left; the log says which (devloop/regression.py's own deadline can be passed by up to that grace);
`select` rc 0 with empty stdout; `quick`/`run`/`full`/`regression` whose `result.json` is missing,
invalid (a row status other than `pass` / `fail` / `error` / `skip` / `xfail`), `schema != 1`, has zero ids, ids other than the ones passed (`run`; a row id covers a
passed id it equals or is nested under, as the adapter reports methods for a module id), a
fail/error row under rc 0, no fail/error row under rc 1, rows under rc 0/1, or rc 86 with
`environment_suspect: []`; `preflight` rc 86 without a JSON list of rows on stdout, or any other
non-zero `preflight` ("preflight itself failed").

## Machine pressure (#89)
A project whose `board/config.json` sets `devloop.max_load_per_cpu` (null by default = off) runs
`quick` / `run` / `full` / `regression` only once the machine is calm (core/host.pressure): a run not
nested in a registered one (#88) first waits, at most `devloop.slot_wait_seconds`; still under
pressure then is rc 2 (`unmeasured: machine still under pressure …`, naming the other runs here).

## A row's `finished`
Optional on any row; `false` says the test did not run or did not finish because the command's own
time limit kept it out. A command that stops itself at its own deadline, before
`KEEPDAG_TEST_TIMEOUT` (which this file sets to the limit it enforces), writes an `error` row with
`"finished": false` for every id or layer it did not start or finish (message `not started`,
`stopped at the deadline`, ...), and exits 1 as for any error row; devloop's pre-merge gates
(devloop/core/testrun.py `classify`) never count such a row red (#65). A row for a test that ran and
failed never carries it.
"""

import contextlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import status  # noqa: E402  reports_dir, the D-019 row shape, ENV_SUSPECT_RC
import testids  # noqa: E402  the one "id covers id" rule (dotted and pytest `::` ids)
sys.path.append(os.path.join(os.path.dirname(HERE), "devloop"))
from core import config, host, machine, userdir  # noqa: E402  userdir: the old names of D-128; machine: presence (#88); host: pressure (#89)

event = status.event

COMMANDS = ("preflight", "quick", "select", "run", "full", "regression", "loadable")
DEFAULT_TIMEOUTS = {"preflight": 60, "quick": 600, "select": 60, "run": 1800, "full": 3600, "regression": 2700,
                    "loadable": 60}
BUILTIN = {
    "preflight": None,
    "quick": None,
    "select": 'python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" select',
    "loadable": 'python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" loadable',
    "run": 'python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" run',
    "full": 'python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" full',
    "regression": 'python3 "$KEEPDAG_HOME/scripts/verify.py" --result "$KEEPDAG_TEST_OUT/result.json"',
}
# `tests.adapter` picks the built-in run / full; the other commands' built-ins ignore it.
ADAPTERS = {
    "unittest": {"run": BUILTIN["run"], "full": BUILTIN["full"]},
    "junit": {"run": 'python3 "$KEEPDAG_HOME/scripts/adapter-junit.py" run',
              "full": 'python3 "$KEEPDAG_HOME/scripts/adapter-junit.py" full'},
}
SCHEMA = 1
GREEN, RED, UNMEASURED, NOTHING = 0, 1, 2, 3
SUSPECT = status.ENV_SUSPECT_RC
USAGE = ("usage: testiface.py [--suspect-file <path>] <%s> [args…]" % "|".join(COMMANDS))


def say(text):
    sys.stderr.write("testiface: %s\n" % text)
    sys.stderr.flush()


# ------------------------------------------------------------ what to run, where


def tests_conf(root):
    return tests_conf_of(event.config(root))


def command_string(conf, command):
    """`(shell string or None, declared?)` — `None` only for the built-in preflight / quick."""
    value = conf.get(command)
    if isinstance(value, str) and value.strip():
        return value, True
    if command == "loadable" and adapter_of(conf) != "unittest":
        return None, False            # only the unittest adapter answers it built in
    table = ADAPTERS.get(adapter_of(conf)) if command in ("run", "full") else None
    return (table or BUILTIN)[command], False


def adapter_of(conf):
    """`tests.adapter`, absent or null = "unittest"; a name ADAPTERS does not have is kept."""
    value = conf.get("adapter")
    return "unittest" if value is None else value if isinstance(value, str) else json.dumps(value)


def timeout_of(conf, command):
    table = conf.get("timeout_seconds")
    value = table.get(command) if isinstance(table, dict) else None
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return DEFAULT_TIMEOUTS[command]


DEFAULT_TIMEOUT_GRACE = 10
MAX_TIMEOUT_GRACE = 60


def timeout_grace(conf):
    """Seconds between SIGTERM and SIGKILL on a timeout: `timeout_grace_seconds` when it is an
    int >= 0 (capped at MAX_TIMEOUT_GRACE, inside the 120 s testrun allows past the timeout)."""
    value = conf.get("timeout_grace_seconds")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return min(value, MAX_TIMEOUT_GRACE)
    return DEFAULT_TIMEOUT_GRACE


# #76: the settings that say how to run a command, not what the tree under test holds. The rule: a
# key is operational when the same tree gives the same rows under any value of it, only sooner,
# later or cut short (time limits, the stop grace, how many processes, when a stalled shard or a
# wave of one failure stops); it is descriptive when it names the tree's files, folders, test ids or
# commands (tests.<command>, adapter, roots, unittest.*, junit.*, helpers, guide). Both kinds are read
# from the project's config (KEEPDAG_ROOT/board/config.json, the main checkout), never from the
# tree under test, which only supplies its files (a test module a branch adds is found there);
# the limit reaches the command as KEEPDAG_TEST_TIMEOUT. docs/CONFIG.md "Where test settings are read from".
OPERATIONAL = ("timeout_seconds", "timeout_grace_seconds", "parallel", "shard_stall_seconds")
TOP_OPERATIONAL = ("environment_fail_fast_threshold",)


def operational(raw):
    """The operational settings of a whole board/config.json `raw`, {dotted key: value} as written:
    every `tests.timeout_seconds` entry, the other OPERATIONAL `tests` keys and TOP_OPERATIONAL. A
    key the file leaves out is absent."""
    raw = raw if isinstance(raw, dict) else {}
    tests = raw.get("tests") if isinstance(raw.get("tests"), dict) else {}
    out = {}
    for key in OPERATIONAL:
        if key not in tests:
            continue
        if key == "timeout_seconds" and isinstance(tests[key], dict):
            out.update(("tests.timeout_seconds.%s" % k, v) for k, v in tests[key].items())
        else:
            out["tests." + key] = tests[key]
    out.update((key, raw[key]) for key in TOP_OPERATIONAL if key in raw)
    return out


def tree_note(root, code, command, timeout):
    """One log line (#76) when the tree under test `code` is not the project root `root` and its own
    board/config.json disagrees with the project's on what limits `command`: its timeout (defaults
    applied on both sides), the stop grace, and the other operational keys as written. The
    project's values are the ones in force (`timeout`, the limit enforced, is named); a command that
    reads the tree's file sees the other. "" when they agree, the tree has no config or is the project root itself."""
    if os.path.realpath(code) == os.path.realpath(root):
        return ""
    tree = event.config(code)
    if not tree:
        return ""
    ours = event.config(root)
    mine, theirs = tests_conf_of(ours), tests_conf_of(tree)
    pairs = [("tests.timeout_seconds.%s" % command, timeout_of(mine, command), timeout_of(theirs, command)),
             ("tests.timeout_grace_seconds", timeout_grace(mine), timeout_grace(theirs))]
    now, there = operational(ours), operational(tree)
    for key in ["tests.%s" % k for k in OPERATIONAL[2:]] + list(TOP_OPERATIONAL):
        pairs.append((key, now.get(key, "unset"), there.get(key, "unset")))
    diffs = ["%s %s (the tree's: %s)" % (key, json.dumps(a), json.dumps(b)) for key, a, b in pairs if a != b]
    if not diffs:
        return ""
    return ("testiface: the project's board/config.json (KEEPDAG_ROOT %s) is in force, not the one in the "
            "tree under test (%s): %s; the limit is passed as KEEPDAG_TEST_TIMEOUT=%d. A command that "
            "reads these from the tree's board/config.json gets the tree's values (#76)\n"
            % (root, code, "; ".join(diffs), timeout))


def tests_conf_of(raw):
    tests = raw.get("tests") if isinstance(raw, dict) else None
    return tests if isinstance(tests, dict) else {}


def caller_timeout():
    """The caller's `KEEPDAG_TEST_TIMEOUT` when it is a positive integer, else None. It can only
    shorten the configured limit: an inherited value never stretches a command's own timeout."""
    value = (os.environ.get("KEEPDAG_TEST_TIMEOUT") or "").strip()
    return int(value) if value.isdigit() and int(value) > 0 else None


def code_root():
    override = os.environ.get("KEEPDAG_CODE_ROOT")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                          capture_output=True, text=True)
    top = done.stdout.strip()
    return top if done.returncode == 0 and top else None


def fresh_out(root, command):
    """`(dir, why)`: the caller's `KEEPDAG_TEST_OUT` when it is absent or empty, else the default
    under reports (a suffix keeps it fresh). A non-empty caller dir is refused, never cleaned."""
    given = os.environ.get("KEEPDAG_TEST_OUT")
    if given:
        path = os.path.abspath(os.path.expanduser(given))
        if os.path.isdir(path) and os.listdir(path):
            return None, "KEEPDAG_TEST_OUT %s is not empty (one fresh directory per command)" % path
        os.makedirs(path, exist_ok=True)
        return path, ""
    ticket = os.environ.get("KEEPDAG_TICKET") or ""
    run_id = os.environ.get("KEEPDAG_RUN_ID") or "%s-%d" % (
        datetime.now().strftime("%Y%m%d-%H%M%S"), os.getpid())
    base = os.path.join(status.reports_dir(root), "t%s" % ticket if ticket else "gate", run_id)
    path, n = os.path.join(base, command), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(base, "%s-%d" % (command, n))
    os.makedirs(path)
    return path, ""


def mode_of(command, args):
    if os.environ.get("KEEPDAG_TEST_MODE"):
        return os.environ["KEEPDAG_TEST_MODE"]
    if command == "select" and "--mode" in args[:-1]:
        return args[args.index("--mode") + 1]
    return command if command in ("full", "quick") else "branch"


# ------------------------------------------------------------ running it


STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
STOP_GRACE = 2.0   # seconds between TERM and KILL for the test command's process group


class Stopped(Exception):
    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


def on_stop(signum, frame):
    for sig in STOP_SIGNALS:   # a second signal must not interrupt the stop itself
        signal.signal(sig, signal.SIG_IGN)
    raise Stopped(signum)


def stopped_line(signum):
    return ("stopped by %s; the test command's process group was stopped"
            % signal.Signals(signum).name)


def signal_group(pgid, sig):
    """Send `sig` to process group `pgid`; False when no process of it is left."""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return False
    except PermissionError:
        # macOS returns EPERM from killpg when every member of the group is a zombie.
        if sys.platform == "darwin":
            return False
        raise
    return True


def stop_group(child, grace=STOP_GRACE):
    """TERM the child's process group, KILL it if any of it is left after `grace` seconds;
    True when it had to send KILL."""
    signal_group(child.pid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    killed = False
    while time.monotonic() < deadline:
        child.poll()   # reap the shell so its zombie does not keep the group alive
        if not signal_group(child.pid, 0):
            break
        time.sleep(0.05)
    else:
        killed = signal_group(child.pid, signal.SIGKILL)
    child.wait()
    return killed


def timeout_line(grace, killed):
    return ("timeout: SIGTERM sent to the test command's process group; "
            + ("SIGKILL after the grace of %ds" if killed else "it ended within the grace of %ds")
            % grace)


REGISTERED = ("quick", "run", "full", "regression")      # the commands that declare themselves (#88)


def wait_calm(root, command, env):
    """#89: before a REGISTERED command that is not nested in a registered run, a project whose
    board/config.json sets devloop.max_load_per_cpu waits for core/host.wait_calm, at most
    devloop.slot_wait_seconds (null = no limit). None when it may start, else the sentence of a wait
    that ran out (the pressure and the other runs on this machine)."""
    if command not in REGISTERED or env.get(machine.RUN_ENV):
        return None
    loop = event.config(root).get("devloop")
    values = dict(config.DEFAULTS, **(loop if isinstance(loop, dict) else {}))
    if values.get("max_load_per_cpu") is None:
        return None
    cfg = types.SimpleNamespace(values=values)
    why = host.pressure(cfg)
    if why is None:
        return None
    limit = values.get("slot_wait_seconds")
    say("%s waits for the machine to calm down: %s" % (command, why))
    why = host.wait_calm(cfg, float("inf") if limit is None else time.time() + limit)
    if why is None:
        return None
    return "; ".join(x for x in ("machine still under pressure after devloop.slot_wait_seconds %s: %s"
                                 % (limit, why), machine.others_line()) if x)


def launch(cmd, args, env, cwd, out, command, timeout, stdin_text, split, grace, note=""):
    """`_launch`, declared first in the machine folder (core/machine.register: it never waits or
    refuses; a run nested in a registered one adds nothing) for the commands in REGISTERED."""
    if command not in REGISTERED:
        return _launch(cmd, args, env, cwd, out, command, timeout, stdin_text, split, grace, note)
    with machine.register(os.path.basename((env.get("KEEPDAG_ROOT") or "").rstrip(os.sep)),
                          "tests " + command) as registered:
        if registered.path:
            env[machine.RUN_ENV] = registered.path
        return _launch(cmd, args, env, cwd, out, command, timeout, stdin_text, split, grace, note)


def _launch(cmd, args, env, cwd, out, command, timeout, stdin_text, split, grace, note=""):
    """Run `cmd` once; return `(rc or None on timeout, stdout text, stderr text)`.

    Output goes to files, not pipes: a grandchild that outlives the timeout cannot hold a pipe
    open. The child gets its own session, so a timeout stops the whole group this call started:
    TERM, then KILL for what is left after `grace` seconds.
    SIGTERM, SIGINT or SIGHUP while it runs, or during that grace, stops that group too (TERM,
    then KILL after STOP_GRACE), logs `testiface: stopped by <SIGNAME>; …` and exits 2 (unmeasured).
    `split` keeps stdout and stderr apart (select / preflight read stdout); otherwise they share
    one file in the order they were written. `note` (tree_note) is appended to the log first."""
    scratch = tempfile.mkdtemp(prefix="testiface-")   # outside KEEPDAG_TEST_OUT: it stays empty
    capture_out = os.path.join(scratch, "stdout")
    capture_err = os.path.join(scratch, "stderr") if split else capture_out
    stdin_path = os.path.join(scratch, "stdin")
    with open(stdin_path, "w", encoding="utf-8") as handle:
        handle.write(stdin_text)
    rc, stopped, killed = None, None, False
    with open(capture_out, "wb") as so, open(stdin_path, "rb") as si:
        se = open(capture_err, "wb") if split else so
        try:
            child = subprocess.Popen(["sh", "-c", '%s "$@"' % cmd, "keepdag-test", *args],
                                     cwd=cwd, env=env, stdin=si, stdout=so, stderr=se,
                                     start_new_session=True)
            previous = {sig: signal.signal(sig, on_stop) for sig in STOP_SIGNALS}
            try:
                rc = child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    killed = stop_group(child, grace)
                except Stopped as exc:   # stopped during the grace: stop as on any stop
                    stopped = exc.signum
                    stop_group(child)
            except Stopped as exc:
                stopped = exc.signum
                stop_group(child)
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
        finally:
            if split:
                se.close()
    texts = []
    for path in (capture_out, capture_err) if split else (capture_out,):
        with open(path, encoding="utf-8", errors="replace") as handle:
            texts.append(handle.read())
    log = os.path.join(out, "%s.log" % command)
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(note)
        handle.write("".join(texts))
        if stopped is not None:
            handle.write("\ntestiface: %s\n" % stopped_line(stopped))
        elif rc is None:
            handle.write("\ntestiface: unmeasured: timeout after %ds\n" % timeout)
            handle.write("testiface: %s\n" % timeout_line(grace, killed))
    shutil.rmtree(scratch, ignore_errors=True)
    if stopped is not None:
        say(stopped_line(stopped))
        sys.exit(UNMEASURED)
    stdout = texts[0]
    stderr = texts[1] if split else ""
    return rc, stdout, stderr


# ------------------------------------------------------------ checking what came back


def covers(passed, got):
    return testids.ids_overlap(passed, got)


LEGACY_RE = userdir.OLD_VAR_RE      # D-128: the names before KEEPDAG_*, no fallback (#80)
SCRIPT_RE = re.compile(r"[\w./-]+\.(?:sh|py|js|mjs|rb|ts)\b")
SCAN_LIMIT = 1 << 20


def legacy_names(root, conf):
    """#80: [(path relative to root, [old-name variables it mentions])] for board/config.json and the script
    files the tests.* command strings name (and the scripts those name, two levels), as `actl
    doctor` and the "result.json missing" hint read them. Unreadable files are skipped."""
    seen, found, queue = set(), [], [("board/config.json", 0)]
    for value in conf.values():
        for text in ([value] if isinstance(value, str) else []):
            queue += [(tok, 0) for tok in SCRIPT_RE.findall(text)]
    while queue:
        rel, depth = queue.pop(0)
        path = os.path.normpath(os.path.join(root, rel))
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        try:
            if os.path.getsize(path) > SCAN_LIMIT:
                continue
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        names = sorted(set(LEGACY_RE.findall(text)))
        if names:
            found.append((os.path.relpath(path, root), names))
        if depth < 2 and path != os.path.join(root, "board", "config.json"):
            here = os.path.dirname(path)
            for tok in SCRIPT_RE.findall(text):
                queue.append((os.path.relpath(os.path.join(here, tok), root) if os.path.isfile(os.path.join(here, tok))
                              else tok, depth + 1))
    return found


def legacy_hint(root, conf):
    """The sentence added to "result.json missing" when an adapter script reads the old TEST_OUT variable, else ""."""
    old = userdir.OLD_VAR_PREFIX + "TEST_OUT"
    for rel, names in legacy_names(root, conf):
        if old in names:
            return ("; %s reads %s, which D-128 renamed %s with no fallback "
                    "(docs/MIGRATING-TO-KEEPDAG.md)" % (rel, old, userdir.renamed_var(old)))
    return ""


def check_result(command, out, rc, passed):
    """`(rows of environment_suspect, why)`; `why` non-empty = unmeasured."""
    path = os.path.join(out, "result.json")
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError:
        return None, "result.json missing (%s rc %d)" % (command, rc)
    except ValueError:
        return None, "result.json is not valid JSON"
    if not isinstance(data, dict):
        return None, "result.json is not a JSON object"
    if data.get("schema") != SCHEMA:
        return None, "result.json schema is %r, expected %d" % (data.get("schema"), SCHEMA)
    ids = data.get("ids")
    if not isinstance(ids, list) or not all(
            isinstance(row, dict) and isinstance(row.get("id"), str)
            and row.get("status") in ("pass", "fail", "error", "skip", "xfail") for row in ids):
        return None, "result.json ids are not a list of {id, status}"
    suspects = data.get("environment_suspect")
    if not isinstance(suspects, list) or not all(isinstance(row, dict) for row in suspects):
        return None, "result.json environment_suspect is not a list of rows"
    if rc == SUSPECT:
        if not suspects:
            return None, "rc 86 but environment_suspect is [] in result.json"
        return suspects, ""
    if suspects:
        return None, "rc %d but result.json has %d environment_suspect row(s)" % (rc, len(suspects))
    if not ids:
        return None, "zero ids in result.json (%s rc %d)" % (command, rc)
    got = [row["id"] for row in ids]
    if command == "run":
        missing = [name for name in passed if not any(covers(name, one) for one in got)]
        extra = [one for one in got if not any(covers(name, one) for name in passed)]
        if missing or extra:
            return None, ("result.json ids do not match the ids passed (missing %s, not asked %s)"
                          % (missing, extra))
    reds = [row["id"] for row in ids if row["status"] in ("fail", "error")]
    if rc == GREEN and reds:
        return None, "rc 0 but result.json has fail/error rows: %s" % ", ".join(reds[:5])
    if rc == RED and not reds:
        return None, "rc 1 but result.json has no fail/error row"
    return [], ""


def write_rows(rows, out, suspect_file):
    rows = [status.suspect_row(**{key: row.get(key) for key in status.SUSPECT_KEYS})
            for row in rows]
    text = json.dumps(rows, ensure_ascii=False) + "\n"
    targets = [os.path.join(out, "environment_suspect.json")]
    if suspect_file:
        targets.append(os.path.abspath(suspect_file))
    for target in targets:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(text)
    return targets[-1]


def preflight_rows(stdout):
    try:
        rows = json.loads(stdout)
    except ValueError:
        return None
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        return None
    return rows


# ------------------------------------------------------------ main


def parse(argv):
    suspect_file = ""
    rest = list(argv)
    while rest and rest[0] == "--suspect-file":
        if len(rest) < 2:
            return None
        suspect_file, rest = rest[1], rest[2:]
    if not rest or rest[0] not in COMMANDS:
        return None
    command, args = rest[0], rest[1:]
    while args[:1] == ["--suspect-file"] and len(args) >= 2:
        suspect_file, args = args[1], args[2:]
    return command, args, suspect_file


CHANGED_FLAGS = ("--changed", "--since")
_stdin_override = None      # select's stdin when `--changed` / `--since` named the files


def changed_files(args, code):
    """`(files, why)` for `--changed FILE…` or `--since SHA` in `args`: the paths relative to the code
    root. `--since SHA`: what differs from SHA in the working tree (committed, staged and unstaged
    changes of tracked files, and the untracked ones), so it works in a fix worktree before a commit."""
    if args[:1] == ["--changed"]:
        files = []
        for path in args[1:]:
            if path.startswith("--"):
                return None, "unexpected %s after --changed" % path
            path = os.path.relpath(os.path.abspath(os.path.join(code, path)), code)
            if path not in files:
                files.append(path)
        return files, "" if files else "--changed names no file"
    if args[:1] == ["--since"] and len(args) == 2:
        out = []
        for cmd in (["git", "diff", "--name-only", "--no-renames", args[1], "--"],
                    ["git", "ls-files", "--others", "--exclude-standard"]):
            done = subprocess.run(cmd, cwd=code, capture_output=True, text=True)
            if done.returncode != 0:
                return None, "%s: %s" % (" ".join(cmd[:2]), done.stderr.strip() or "rc %d" % done.returncode)
            out += [line for line in done.stdout.splitlines() if line and line not in out]
        return out, "" if out else "nothing differs from %s" % args[1]
    return None, "usage: %s <select|run> --changed FILE… | --since SHA" % os.path.basename(sys.argv[0])


def run_changed(command, args):
    """`select --changed FILE…|--since SHA` prints the ids `select --mode branch` gives for those
    files (the selection the gates make, core/testrun.select); `run --changed …` runs the ids it
    names through `tests.run`, not the `quick` subset, and sets KEEPDAG_TEST_OUT itself."""
    global _stdin_override
    code = code_root()
    if not code:
        say("no code root: set KEEPDAG_CODE_ROOT or run inside the tree under test")
        return UNMEASURED
    files, why = changed_files(args, code)
    if files is None or why:
        say("%s: %s" % (command, why))
        return NOTHING if files is not None else UNMEASURED
    _stdin_override = "".join(f + "\n" for f in files)
    try:
        if command == "select":
            return main(["select", "--mode", "branch"])
        mine = os.environ.pop("KEEPDAG_TEST_OUT", None)     # the select's out dir is its own
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = main(["select", "--mode", "branch"])
        finally:
            if mine is not None:
                os.environ["KEEPDAG_TEST_OUT"] = mine
    finally:
        _stdin_override = None
    lines = [line.strip() for line in buf.getvalue().splitlines() if line.strip()]
    unmapped = [line[len("unmapped "):] for line in lines if line.startswith("unmapped ")]
    ids = [line for line in lines if not line.startswith("unmapped ")]
    if rc not in (GREEN, NOTHING):
        return rc
    if unmapped:
        say("run --changed: no test selected for %s" % ", ".join(unmapped))
    if not ids:
        say("run --changed: no test maps to the changed file(s), nothing run")
        return NOTHING
    return main(["run"] + ids)


def main(argv):
    parsed = parse(argv)
    if parsed is None:
        sys.stderr.write(USAGE + "\n")
        return UNMEASURED
    command, args, suspect_file = parsed
    if command in ("select", "run") and args[:1] and args[0] in CHANGED_FLAGS:
        return run_changed(command, args)
    if command == "run":
        seen = []
        for one in args:
            if one not in seen:
                seen.append(one)
        args = seen
        if not args:
            say("run: no ids given (run must never exit 0 with zero ids)")
            return UNMEASURED
    root = event.repo_root()
    conf = tests_conf(root)
    cmd, declared = command_string(conf, command)
    if command in ("run", "full") and not declared and adapter_of(conf) not in ADAPTERS:
        say("tests.adapter %s has no built-in %s (built-ins: %s); declare tests.%s"
            % (json.dumps(conf.get("adapter")), command, ", ".join(ADAPTERS), command))
        return UNMEASURED
    code = code_root()
    if not code:
        say("no code root: set KEEPDAG_CODE_ROOT or run inside the tree under test")
        return UNMEASURED
    out, why = fresh_out(root, command)
    if out is None:
        say(why)
        return UNMEASURED
    timeout, limit = timeout_of(conf, command), "tests.timeout_seconds.%s" % command
    asked = caller_timeout()
    if asked is not None and asked < timeout:
        timeout, limit = asked, "the caller's KEEPDAG_TEST_TIMEOUT"
    env = dict(os.environ)
    env.update({
        "KEEPDAG_HOME": os.path.dirname(HERE), "KEEPDAG_ROOT": root, "KEEPDAG_CODE_ROOT": code,
        "KEEPDAG_TEST_OUT": out, "KEEPDAG_TEST_MODE": mode_of(command, args),
        "KEEPDAG_TICKET": os.environ.get("KEEPDAG_TICKET") or "",
        "KEEPDAG_RUN_ID": os.environ.get("KEEPDAG_RUN_ID") or "",
        "KEEPDAG_TEST_TIMEOUT": str(timeout),
    })
    if cmd is None and command == "loadable":
        say("loadable: not provided by this project's tests (declare tests.loadable)")
        return NOTHING
    if cmd is None:
        with open(os.path.join(out, "%s.log" % command), "w", encoding="utf-8") as handle:
            handle.write("built-in %s: nothing to check\n" % command)
        return GREEN
    stdin_text = (_stdin_override if _stdin_override is not None else sys.stdin.read()) \
        if command in ("select", "loadable") else ""
    busy = wait_calm(root, command, env)
    if busy:
        say("unmeasured: %s" % busy)
        return UNMEASURED
    started = time.monotonic()
    rc, stdout, stderr = launch(cmd, args, env, code, out, command, timeout, stdin_text,
                                split=command in ("select", "preflight", "loadable"), grace=timeout_grace(conf),
                                note=tree_note(root, code, command, timeout))
    if stderr:
        sys.stderr.write(stderr)
        sys.stderr.flush()
    source = "tests.%s" % command if declared else "built-in %s" % command
    if rc is None:
        say("unmeasured: timeout — %s ran longer than %ds (%s); "
            "log %s" % (source, timeout, limit, os.path.join(out, "%s.log" % command)))
        return UNMEASURED
    if command == "preflight":
        if rc == GREEN:
            return GREEN
        if rc == SUSPECT:
            rows = preflight_rows(stdout)
            if rows is None:
                say("preflight rc 86 but stdout is not a non-empty JSON list of "
                    "environment_suspect rows")
                return UNMEASURED
            where = write_rows(rows, out, suspect_file)
            say("preflight: environment suspect, %d row(s) → %s" % (len(rows), where))
            return SUSPECT
        say("preflight itself failed (%s rc %d); log %s"
            % (source, rc, os.path.join(out, "preflight.log")))
        return UNMEASURED
    if command == "select":
        if rc == GREEN and not stdout.strip():
            say("select rc 0 with empty stdout — nothing named, not even unmapped (§5.5)")
            return UNMEASURED
        if rc in (GREEN, NOTHING):
            sys.stdout.write(stdout)
            return rc
        say("select failed (%s rc %d)" % (source, rc))
        return UNMEASURED
    if command == "loadable":
        try:
            answer = json.loads(stdout) if rc == GREEN else None
        except ValueError:
            answer = None
        if rc == NOTHING:
            return NOTHING
        if not (isinstance(answer, dict) and all(
                isinstance(v, list) and all(isinstance(i, str) for i in v) for v in answer.values())):
            say("loadable: %s rc %d without one JSON object {path: [ids]} on stdout" % (source, rc))
            return UNMEASURED
        sys.stdout.write(json.dumps(answer) + "\n")
        return GREEN
    if command == "regression" and rc == NOTHING:
        return NOTHING
    if command == "regression" and "--list" in args:
        # `--list` prints what would run and runs nothing: no result.json to check (§4 table).
        if rc == GREEN:
            sys.stdout.write(stdout)
            return GREEN
        say("%s --list exited %d; log %s" % (source, rc, os.path.join(out, "%s.log" % command)))
        return UNMEASURED
    if rc not in (GREEN, RED, SUSPECT):
        say("%s exited %d — could not run (%.1fs); log %s"
            % (source, rc, time.monotonic() - started, os.path.join(out, "%s.log" % command)))
        return UNMEASURED
    rows, why = check_result(command, out, rc, args)
    if why and why.startswith("result.json missing"):
        why += legacy_hint(root, conf)
    if why:
        say("unmeasured: %s; out %s" % (why, out))
        return UNMEASURED
    if rc == SUSPECT:
        where = write_rows(rows, out, suspect_file)
        say("%s: environment suspect, %d row(s) → %s" % (command, len(rows), where))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
