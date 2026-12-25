"""Machine slots: at most devloop.machine_slots heavy runs (agents, devloop-started test runs) at once.

A slot is a BSD flock (LOCK_EX) on <machine folder>/slots/slot-<i> (core/machine: one folder for
every project on the machine), i = 0..N-1 for a project with machine_slots N, held by the devloop
process that started the run. The files are created when missing and never deleted or replaced
(a lock on a replaced file would stop counting). flock locks belong to the open file
description: a second open of the same file in the same process is blocked by the first, the
lock fd is not inherited by children (Python fds are close-on-exec), and the kernel frees the lock
when its holder dies.

A process whose environment has DEVLOOP_SLOT set already runs under a slot (an agent, or a script
an agent started): it takes none of its own.

devloop.regression_exclusive: a regression takes the whole machine, which keeps every other test run
(of every project) off it; agents still take their slot and run beside it. The mark is
<machine folder>/slots/exclusive and the test runs in flight are counted on <machine folder>/slots/tests (both created when missing, never
deleted or replaced). A test run (take_test_run) holds a LOCK_SH on the mark only while it takes its
slot (none when nested in an agent's slot) and a LOCK_SH on slots/tests for its whole run; the
regression holds a LOCK_EX on the mark from the moment it starts waiting, then a LOCK_EX on
slots/tests (every test run in flight has ended), so no new test run starts meanwhile. A separate
mark (instead of the one shared lock alone) because Linux flock gives a waiting LOCK_EX no priority
over new LOCK_SH requests (inferred from flock semantics). A process whose environment has
DEVLOOP_MACHINE set runs inside the holder of the machine: its test runs take nothing.

devloop.max_test_runs caps the test runs on the machine, those inside an agent's slot included: each
take_test_run also holds one of <machine folder>/slots/test-<i> (i = 0..max-1; null = one per
GIB_PER_TEST_RUN GiB of memory, at least 1). A process under a test command (DEVLOOP_TEST_RUN, set by
testrun.run and a release) takes none, and neither does a light run (light(): devloop.heavy_tests).

Who goes first: what holds up a whole group (the fixer, the merger, a merge gate, a regression or release
that is not exclusive: `first`) holds a LOCK_EX on slots/first while it waits for a slot, and on
slots/first-test while it waits for a test place too; every other taker leaves a free slot (place) to it. One
that finds the mark taken by another `first` waiter waits beside it. Runs already under way are not stopped.
The other takers get a test place in the order in which they began to wait (#112), a run whose work is
accepted and only has to merge, or a fixer's or merger's own (`accepted`), before the rest: each waiter holds a LOCK_EX on its own file
in slots/line, whose name sorts by that order, and leaves a free place to a live file before its own.

Holder stamps (#35): the holder of a slot or of the exclusive mark (LOCK_EX) writes <lock file>.holder
(JSON: pid, host, project, started, what) right after it takes the lock and removes it before it lets go,
so a waiter that gives up can name who holds the machine (holders()). A stamp whose lock is free (its
holder died before removing it) is not named. devloop.slot_wait_seconds (default 3600, null = no limit)
bounds the waits that had no limit of their own: agents, the issuer's test runs, the rehearsal.
"""

import fcntl
import fnmatch
import itertools
import json
import os
import threading
import time

from . import machine, osx

POLL = 0.5
GATE_POLL = 0.05     # the gate is held only for moments: try it often so the regression is not starved
ENV = "DEVLOOP_SLOT"
MACHINE_ENV = "DEVLOOP_MACHINE"
RUN_ENV = "DEVLOOP_TEST_RUN"
GIB_PER_TEST_RUN = 8
LIGHT_IDS = 20       # a run of more ids than this is heavy, whatever they are
GATE = "exclusive"
TESTS = "tests"
FIRST, FIRST_TEST = "first", "first-test"
LINE = "line"
NOT_RUN = "not-run.json"     # in an agent's run directory: see run_tests.py
TELL_AFTER = 30      # seconds of a wait before on_wait is called
FIRST_ROLES = ("fixer", "merger")
HOLDER = ".holder"


class Slot:
    """One held slot (path set) or a free pass (path None: no slot needed). release() is idempotent
    and safe from any thread."""

    def __init__(self, path=None, fd=None):
        self.path, self._fd = path, fd
        self.stamp = None        # this holder's stamp file (removed before the lock is let go)
        self._lock = threading.Lock()

    @property
    def held(self):
        return self._fd is not None

    def release(self):
        with self._lock:
            fd, self._fd = self._fd, None
            st, self.stamp = self.stamp, None
        if st is not None:
            try:
                os.unlink(st)       # while the lock is still held: no next holder has written its own yet
            except OSError:
                pass
        if fd is not None:
            try:
                os.close(fd)        # closing the only fd of the description drops the flock
            except OSError:
                pass

    def release_when_done(self, proc):
        """Free the slot as soon as `proc` exits, whether or not anyone collects it yet."""
        if not self.held:
            return

        def watch():
            try:
                proc.wait()
            except Exception:   # noqa: BLE001 - whatever happens, the slot must not leak
                pass
            self.release()
        threading.Thread(target=watch, name="slot-watch-%s" % proc.pid, daemon=True).start()


class Machine:
    """A held pair of locks, released in order (`parts[-1]` first) and idempotently: the whole machine
    held by an exclusive regression (the mark, then slots/tests; path = the mark), or a test run
    under devloop.regression_exclusive (its slot when it took one, then its slots/tests share;
    path = the slot or None)."""

    def __init__(self, path, parts):
        self.path, self.parts = path, parts

    @property
    def held(self):
        return any(p.held for p in self.parts)

    def release(self):
        for part in reversed(self.parts):
            part.release()


def needed(cfg):
    """True when a run in this process must take a slot: not when it already runs under one
    (DEVLOOP_SLOT) or inside the holder of the whole machine (DEVLOOP_MACHINE)."""
    return cfg.machine_slots is not None and not os.environ.get(ENV) and not os.environ.get(MACHINE_ENV)


def slot_dir(cfg):
    """The machine's slot folder, the same for every project (cfg is kept for the callers)."""
    return os.path.join(machine.folder(), "slots")


def wait_deadline(cfg, began=None):
    """The deadline of a wait bounded by devloop.slot_wait_seconds (None = no limit)."""
    limit = getattr(cfg, "slot_wait_seconds", None)
    if isinstance(limit, bool) or not isinstance(limit, (int, float)):
        return None
    return (time.time() if began is None else began) + limit


def wait_busy(cfg, waited):
    """busy() for a wait bounded by devloop.slot_wait_seconds."""
    return busy(cfg, waited, "devloop.slot_wait_seconds %s" % getattr(cfg, "slot_wait_seconds", None))


class _Turn:
    """Whose turn a free slot or place of `mark` is, for one waiting taker (see "Who goes first")."""

    def __init__(self, folder, mark, first):
        self.path, self.first, self.held, self.tried = os.path.join(folder, mark), first, None, False

    def mine(self):
        """True when this taker may try now. A `first` one always may; from its second try on it marks
        that it waits."""
        if self.first:
            if self.tried and self.held is None:
                self.held = _try(self.path)
            self.tried = True
            return True
        try:
            fd = os.open(self.path, os.O_RDONLY)
        except OSError:
            return True                 # no mark yet: nobody has waited first
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def end(self):
        if self.held is not None:
            self.held.release()


class _Line:
    """One taker's position in the line for a test place (see "Who goes first"). It stands in line only
    while the place is all it lacks: a taker without a machine slot holds nobody up."""

    _count = itertools.count()

    def __init__(self, folder, since, accepted, stamp):
        self.folder, self.stamp, self.held = os.path.join(folder, LINE), stamp, None
        self.name = "%d-%017.6f-%d-%d" % (0 if accepted else 1, since, os.getpid(), next(self._count))

    def mine(self):
        """True when nobody who waits is before this taker."""
        return not any(name < self.name for name, _ in _in_line(self.folder))

    def join(self):
        if self.held is not None:
            return
        path = os.path.join(osx.makedirs(self.folder), self.name)
        held = _try(path)
        if held is None:
            return                      # someone probes it just now: the next try joins
        try:
            same = os.stat(path).st_ino == os.fstat(held._fd).st_ino
        except OSError:
            same = False
        if not same:                    # taken for a dead one and removed before it was locked
            held.release()
            return
        os.write(held._fd, json.dumps(self.stamp, sort_keys=True).encode())
        self.held, held.stamp = held, path      # release() removes the file, then lets go

    def leave(self):
        if self.held is not None:
            self.held.release()
            self.held = None


def _in_line(folder):
    """(name, path) of the live waiters in line order; the files of dead ones are removed."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        if _locked(path):
            yield name, path
        else:
            try:
                os.unlink(path)
            except OSError:
                pass


def line(cfg):
    """The stamps ({"pid", "host", "project", "started", "what"}) of the runs that wait for a test place, next one first."""
    out = []
    if cfg.machine_slots is None:
        return out
    for _, path in _in_line(os.path.join(slot_dir(cfg), LINE)):
        try:
            with open(path) as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            st = {}
        out.append(st if isinstance(st, dict) else {})
    return out


def take(cfg, deadline, what=None, first=False):
    """An agent's slot: a held Slot, a free pass when none is needed, or None when no slot came free
    before `deadline` (a time.time() value; None = wait until one is free, never None). Polls about
    every POLL seconds. The exclusive mark does not keep it off. `what` goes into the holder stamp.
    `first`: every other taker leaves the next free slot to it."""
    if not needed(cfg):
        return Slot()
    folder = osx.makedirs(slot_dir(cfg))
    paths, turn = _paths(cfg, folder), _Turn(folder, FIRST, first)
    try:
        while True:
            slot = _first(paths) if turn.mine() else None
            if slot:
                return _stamped(cfg, slot, what)
            if not _pause(deadline, POLL):
                return None
    finally:
        turn.end()


def light(cfg, ids):
    """True when a run of the test `ids` takes no devloop.max_test_runs place (#108): the project says
    which tests are heavy (devloop.heavy_tests, fnmatch patterns of ids), none of `ids` is one or
    holds one, and they are at most LIGHT_IDS. ids None (not known) or no such setting: False."""
    heavy = getattr(cfg, "heavy_tests", None)
    if heavy is None or ids is None or len(ids) > LIGHT_IDS:
        return False
    return not any(fnmatch.fnmatchcase(i, p) or p.startswith((i + ".", i + "/", i + ":"))
                   for i in ids for p in heavy)


def take_test_run(cfg, deadline, what=None, place_deadline=None, ids=None, first=False, accepted=False,
                  since=None, on_wait=None):
    """A test run (run_tests.py, the issuer's red check and case runs, and the regression and release
    of a project without devloop.regression_exclusive): a free pass when devloop.machine_slots is
    null or DEVLOOP_MACHINE is set. Otherwise, whatever this project's regression_exclusive, waits
    until no regression holds the mark, then takes a slot (only when DEVLOOP_SLOT is unset), one of
    the devloop.max_test_runs places (unless DEVLOOP_TEST_RUN is set or the run of `ids` is light()) and a share of slots/tests,
    held until release(). `place_deadline`: a later deadline that counts while only the place is missing. `first`: other takers leave the next free slot and place to it. `accepted` and `since` (when the wait began, a
    time.time() value; None = now) are its position in the line for a place. `on_wait(why)` is called once
    when the wait has lasted TELL_AFTER seconds. None when that did not happen before `deadline`
    (None = no limit)."""
    if cfg.machine_slots is None or os.environ.get(MACHINE_ENV):
        return Slot()
    folder = osx.makedirs(slot_dir(cfg))
    paths = [] if os.environ.get(ENV) else _paths(cfg, folder)
    places = [] if os.environ.get(RUN_ENV) or light(cfg, ids) else _places(cfg, folder)
    turn, place_turn = _Turn(folder, FIRST, first), _Turn(folder, FIRST_TEST, first)
    began = time.time()
    queue = _Line(folder, began if since is None else since, accepted,
                  dict(osx.stamp(), project=getattr(cfg, "name", None), what=what or "test run"))
    try:
        while True:
            until, why = deadline, "a regression holds the machine"
            gate = _try(os.path.join(folder, GATE), fcntl.LOCK_SH)
            if gate is not None:
                try:
                    slot = (_first(paths) if turn.mine() else None) if paths else Slot()
                    place = None
                    if slot is None:
                        why = "no machine slot is free"
                        queue.leave()
                    else:
                        place = (_first(places) if place_turn.mine() and (first or queue.mine()) else None) if places else Slot()
                    if place is not None:
                        tests = _try(os.path.join(folder, TESTS), fcntl.LOCK_SH)
                        if tests is not None:
                            for part in (slot, place):
                                if part.path:
                                    _stamped(cfg, part, what or "test run")
                            return Machine(slot.path, [slot, place, tests])
                        place.release()
                    elif slot is not None:
                        why = "every test place is taken"
                        if not first:
                            queue.join()
                        if place_deadline is not None:
                            until = place_deadline
                    if slot is not None:
                        slot.release()
                finally:
                    gate.release()
            if on_wait is not None and time.time() - began >= TELL_AFTER:
                tell, on_wait = on_wait, None
                tell(why)
            if not _pause(until, POLL if gate is not None else GATE_POLL):
                return None
    finally:
        queue.leave()
        turn.end()
        place_turn.end()


def take_regression(cfg, deadline):
    """What a regression or release without devloop.regression_exclusive takes: a test run, first in line."""
    return take_test_run(cfg, deadline, first=True)


def take_machine(cfg, deadline, what=None):
    """For an exclusive regression: the mark (LOCK_EX), then slots/tests (LOCK_EX: every test run in
    flight has ended); a free pass when no slot is needed; None when the machine was not free before
    `deadline` (whatever was taken is released). Agents' slots are not taken."""
    if not needed(cfg):
        return Slot()
    folder = osx.makedirs(slot_dir(cfg))
    gate = _wait(os.path.join(folder, GATE), deadline, fcntl.LOCK_EX, GATE_POLL)
    if gate is None:
        return None
    try:
        tests = _wait(os.path.join(folder, TESTS), deadline, fcntl.LOCK_EX, POLL)
    except BaseException:
        gate.release()
        raise
    if tests is None:
        gate.release()
        return None
    _stamped(cfg, gate, what or "regression (the whole machine)")
    return Machine(gate.path, [gate, tests])


def _stamped(cfg, slot, what):
    """Write the holder stamp of a just-taken lock; a failed write only loses the name."""
    path = slot.path + HOLDER
    st = dict(osx.stamp(), project=getattr(cfg, "name", None), what=what)
    try:
        osx.atomic_write(path, json.dumps(st, sort_keys=True) + "\n")
        slot.stamp = path
    except (OSError, osx.OSFailure):
        pass
    return slot


def holders(cfg):
    """The stamps of the slots, the test places and the exclusive mark that are held now (slot-<i>
    in order, then test-<i>, then the mark), each with "lock" (the file's name). A lock that is free, or whose holder left no stamp,
    is left out; a held lock with no stamp is named as {"lock": name} only."""
    if cfg.machine_slots is None:
        return []
    folder = slot_dir(cfg)
    out = []
    for path in _paths(cfg, folder) + _places(cfg, folder) + [os.path.join(folder, GATE)]:
        if not _locked(path):
            continue
        try:
            with open(path + HOLDER) as fh:
                st = json.load(fh)
            if not isinstance(st, dict):
                st = {}
        except (OSError, ValueError):
            st = {}
        out.append(dict(st, lock=os.path.basename(path)))
    return out


def held_by(cfg):
    """`holders` as one clause for a busy sentence: "held by slot-0: pid 12 on h (project p, agent
    worker, since T); ..." or "" when none is known."""
    parts = []
    for st in holders(cfg):
        if "pid" not in st:
            parts.append("%s: holder unknown (no stamp)" % st["lock"])
            continue
        extra = ", ".join(x for x in ("project %s" % st["project"] if st.get("project") else None,
                                      st.get("what"),
                                      "since %s" % st["started"] if st.get("started") else None) if x)
        parts.append("%s: pid %s on %s%s" % (st["lock"], st.get("pid"), st.get("host"),
                                             " (%s)" % extra if extra else ""))
    return "held by " + "; ".join(parts) if parts else ""


def _locked(path):
    """True when someone holds a lock on `path` (a probe on a fresh fd, closed at once)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def _paths(cfg, folder):
    return [os.path.join(folder, "slot-%d" % i) for i in range(cfg.machine_slots)]


def max_test_runs(cfg):
    """devloop.max_test_runs, or by this machine's memory when it is null."""
    limit = getattr(cfg, "max_test_runs", None)
    if limit is not None:
        return limit
    try:
        total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return 1
    return max(1, round(total / 2 ** 30 / GIB_PER_TEST_RUN))


def _places(cfg, folder):
    return [os.path.join(folder, "test-%d" % i) for i in range(max_test_runs(cfg))]


def _first(paths):
    for path in paths:
        slot = _try(path)
        if slot:
            return slot
    return None


def _pause(deadline, poll):
    """Sleep before the next try; False when `deadline` (None = never) has passed."""
    if deadline is None:
        time.sleep(poll)
        return True
    left = deadline - time.time()
    if left <= 0:
        return False
    time.sleep(min(poll, left))
    return True


def _wait(path, deadline, mode, poll):
    while True:
        got = _try(path, mode)
        if got:
            return got
        left = deadline - time.time()
        if left <= 0:
            return None
        time.sleep(min(poll, left))


def _try(path, mode=fcntl.LOCK_EX):
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot open machine slot %s" % path))
    try:
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError as exc:
        os.close(fd)
        raise osx.OSFailure(osx.explain(exc, "cannot lock machine slot %s" % path))
    return Slot(path, fd)


def busy(cfg, waited, limit=None):
    """The sentence for a run that got no slot, naming the holders it can find. `limit`: the
    setting that bounded the wait, named when given."""
    who = held_by(cfg)
    return "no machine slot came free within %d s (%sdevloop.machine_slots %s, all busy)%s" % (
        round(waited), limit + "; " if limit else "", cfg.machine_slots, "; " + who if who else "")


def machine_busy(cfg, waited):
    """The sentence for an exclusive regression that did not get the whole machine."""
    who = held_by(cfg)
    return ("the whole machine (devloop.regression_exclusive: no other test run) "
            "did not come free within %d s%s" % (round(waited), "; " + who if who else ""))
