"""OS layer: run commands, kill process trees, tell whether a pid is still ours, write files safely.

Every other module goes through here, so OS failures surface in one shape:
`OSFailure` (with a one-line reason a person can act on) instead of a raw traceback.
Works on Linux and macOS with the Python 3.8+ standard library.
"""

import errno
import fcntl
import json
import locale
import os
import re
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

# Python 3.8 block-buffers stderr when it is not a terminal (3.9+ line-buffers it), so the stderr
# log of a controller or issuer started with stderr to a file lagged behind what it did. Every
# devloop script imports this module: line-buffer stderr here, as 3.9+ does by itself.
if sys.version_info < (3, 9):
    try:
        sys.stderr.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass


class OSFailure(Exception):
    """An operating-system level failure, already explained in `str(self)`."""


class LockHeld(OSFailure):
    """PidLock.acquire: another holder has the flock."""


class CwdMissing(OSFailure):
    """The command could not start because its working directory does not exist."""


def _cwd_gone(cwd):
    if cwd is not None and not os.path.isdir(cwd):
        return CwdMissing("working directory does not exist: %s" % cwd)
    return None


def explain(exc, what):
    """Turn an OSError into a sentence that says what to do."""
    code = getattr(exc, "errno", None)
    if code == errno.ENOSPC:
        return "%s: disk full - free space and run again" % what
    if code in (errno.EACCES, errno.EPERM):
        return "%s: permission denied (%s)" % (what, exc)
    if code == errno.ENOENT:
        return "%s: not found (%s)" % (what, exc)
    if code == errno.EMFILE:
        return "%s: too many open files" % what
    return "%s: %s" % (what, exc)


# ---------------------------------------------------------------- commands

class Result:
    def __init__(self, rc, out, err, timed_out=False):
        self.rc, self.out, self.err, self.timed_out = rc, out, err, timed_out

    @property
    def ok(self):
        return self.rc == 0 and not self.timed_out


def run(argv, cwd=None, env=None, timeout=None, stdin_text=None, check=False, what=None):
    """Run a command to completion, capture text output, never hang past `timeout`.

    A missing program or a bad cwd raises OSFailure. A timeout kills the whole process
    group and returns `timed_out=True` with rc -9. Any other exception while waiting (one a
    signal handler raised, KeyboardInterrupt) stops the group too, then propagates. `check=True` raises OSFailure on rc != 0.
    """
    what = what or os.path.basename(str(argv[0]))
    try:
        proc = subprocess.Popen(
            argv, cwd=cwd, env=env, text=True,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        raise _cwd_gone(cwd) or OSFailure(explain(exc, "cannot start %s" % what))
    try:
        out, err = proc.communicate(stdin_text, timeout=timeout)
        res = Result(proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        kill_tree(proc.pid)
        try:
            out, err = proc.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            out, err = "", ""
        res = Result(-9, out or "", err or "", timed_out=True)
    except BaseException:
        kill_tree(proc.pid)   # a signal handler's exception or ^C: the child must not outlive us
        raise
    if check and not res.ok:
        tail = (res.err or res.out).strip().splitlines()[-1:] or [""]
        raise OSFailure("%s failed (rc %s%s): %s" % (
            what, res.rc, ", timeout" if res.timed_out else "", tail[0]))
    return res


def spawn(argv, cwd=None, env=None, log_path=None, stdin_text=None):
    """Start a detached child (own session) whose output goes to `log_path`. Returns Popen.

    `stdin_text` is written to an anonymous file (next to the log when there is one, else in
    the temp dir) that becomes the child's stdin, so a child that never reads cannot block the
    parent the way a full pipe would (issue #34). The file is unlinked before the child starts
    and the parent's fd is closed after Popen: it is gone once the child closes its stdin.
    """
    stdin = subprocess.DEVNULL if stdin_text is None else _stdin_file(stdin_text, log_path)
    try:
        log = open(log_path, "a") if log_path else subprocess.DEVNULL
    except OSError as exc:
        _close(stdin)
        raise OSFailure(explain(exc, "cannot open log %s" % log_path))
    try:
        proc = subprocess.Popen(
            argv, cwd=cwd, env=env, text=True, stdin=stdin,
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        raise _cwd_gone(cwd) or OSFailure(
            explain(exc, "cannot start %s" % os.path.basename(str(argv[0]))))
    finally:
        if log_path and log is not subprocess.DEVNULL:
            log.close()
        _close(stdin)
    return proc


def _stdin_file(text, log_path):
    """An unlinked file holding `text` (locale encoding, as a text-mode pipe would use),
    positioned at its start."""
    folder = os.path.dirname(os.path.abspath(log_path)) if log_path else None
    try:
        fh = tempfile.TemporaryFile(dir=folder, prefix=".stdin-")
    except OSError as exc:
        raise OSFailure(explain(exc, "cannot create stdin file in %s" % (folder or "temp dir")))
    try:
        fh.write(text.encode(locale.getpreferredencoding(False)))
        fh.seek(0)
    except OSError as exc:
        fh.close()
        raise OSFailure(explain(exc, "cannot write stdin file"))
    return fh


def _close(stdin):
    if stdin is not subprocess.DEVNULL:
        stdin.close()


def wait(proc, timeout, on_timeout=None):
    """Wait for a spawned child; on timeout kill its tree (on_timeout() is called first, while the
    tree still runs). Returns (rc, timed_out). Anything else that ends the wait (a signal's
    exception, KeyboardInterrupt) kills the tree too and is raised."""
    try:
        return proc.wait(timeout=timeout), False
    except subprocess.TimeoutExpired:
        if on_timeout is not None:
            on_timeout()
        kill_tree(proc.pid)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return -9, True
    except BaseException:
        kill_tree(proc.pid)
        raise


def kill_tree(pid, grace=5.0):
    """Stop a process group started with start_new_session: TERM, wait, then KILL.

    Each wait lasts until every process of the group has ended (a zombie counts as ended),
    not only its leader, or until `grace` seconds pass. When the group's processes cannot
    be listed, it waits for the leader only.
    """
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            try:
                os.kill(pid, sig)
            except OSError:
                return
        deadline = time.time() + grace
        while time.time() < deadline:
            if not alive(pid) and not group_members(pid):
                return
            time.sleep(0.1)


# ---------------------------------------------------------------- liveness

def _bin(name, fallback):
    return shutil.which(name) or (fallback if os.path.exists(fallback) else name)


def boot_id():
    """An id that changes on every reboot (or container restart)."""
    try:
        with open("/proc/sys/kernel/random/boot_id") as fh:
            return fh.read().strip()
    except OSError:
        pass
    if platform.system() == "Darwin":
        # not kern.boottime: it moves whenever the system clock is adjusted (#104)
        res = run([_bin("sysctl", "/usr/sbin/sysctl"), "-n", "kern.bootsessionuuid"], timeout=10)
        if res.ok:
            return res.out.strip()
    return "unknown"


def host():
    return socket.gethostname()


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    try:  # a zombie child we have not reaped is not "running"
        if hasattr(os, "waitid"):
            # WNOWAIT leaves the zombie to its own Popen: reaping it here makes that Popen's
            # wait() read exit code 0 (ECHILD), whatever the child exited with
            info = os.waitid(os.P_PID, int(pid), os.WEXITED | os.WNOHANG | os.WNOWAIT)
            if info is not None and info.si_pid == int(pid):
                return False
            return True
        wpid, _ = os.waitpid(int(pid), os.WNOHANG)
        if wpid == int(pid):
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass
    return True


def _ps_members(text, pgid):
    """Pids of group `pgid` in `ps -A -o pid= -o pgid= -o stat=` output, zombies left out."""
    out = []
    for line in text.splitlines():
        cols = line.split()
        if len(cols) >= 3 and cols[1] == str(pgid) and not cols[2].startswith("Z"):
            out.append(int(cols[0]))
    return out


def group_members(pgid):
    """Pids of the processes of group `pgid` that are not zombies; None when they cannot be listed."""
    if os.path.isdir("/proc"):
        out = []
        try:
            names = os.listdir("/proc")
        except OSError:
            names = None
        if names is not None:
            for name in names:
                if not name.isdigit():
                    continue
                try:
                    with open("/proc/%s/stat" % name) as fh:
                        text = fh.read()
                except OSError:
                    continue  # ended while we listed
                fields = text[text.rfind(")") + 1:].split()
                if len(fields) >= 3 and fields[2] == str(pgid) and fields[0] != "Z":
                    out.append(int(name))
            return out
    try:
        # subprocess directly, not run(): run's own timeout path calls kill_tree
        res = subprocess.run([_bin("ps", "/bin/ps"), "-A", "-o", "pid=", "-o", "pgid=", "-o", "stat="],
                             capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return _ps_members(res.stdout, pgid)


# build daemons that later runs share: the run that started one does not own it
SHARED_DAEMONS = ("GradleDaemon", "KotlinCompileDaemon", " fork-server server")


def stop_marked(name, value):
    """Stop the process groups that still hold a process with `name`=`value` in its environment (a
    browser, driver or emulator a finished run left behind, whatever session it is in). This process's
    own group and SHARED_DAEMONS are left alone. Returns the groups stopped."""
    groups, keep = set(), {os.getpgrp()}
    for pgid, command, env in _environments():
        if any(d in command for d in SHARED_DAEMONS):
            keep.add(pgid)
        elif env("%s=%s" % (name, value)):
            groups.add(pgid)
    for pgid in groups - keep:
        kill_tree(pgid)
    return sorted(groups - keep)


class Family:
    """The processes started under `root`, recorded every `every` seconds while it runs, so that one
    that outlives its parents is still known: macOS hides the environment of its own programs
    (zsh, grep) from stop_marked."""

    def __init__(self, root, every=5.0):
        self.root, self.known = root, {}        # pid -> start time (a pid used again has another)
        self._over, self._lock = threading.Event(), threading.Lock()
        self.scan()
        threading.Thread(target=self._watch, args=(every,), name="family-%s" % root, daemon=True).start()

    def _watch(self, every):
        while not self._over.wait(every):
            self.scan()

    def scan(self):
        """Record the living descendants; returns {pid: (pgid, command)} of the recorded ones alive."""
        rows = {}
        try:
            res = subprocess.run([_bin("ps", "/bin/ps"), "-A", "-ww", "-o", "pid=", "-o", "ppid=", "-o", "pgid=",
                                  "-o", "stat=", "-o", "lstart=", "-o", "command="], capture_output=True, text=True,
                                 errors="replace", timeout=10, env=dict(os.environ, LC_ALL="C"))
        except (OSError, subprocess.SubprocessError):
            return {}
        for line in res.stdout.splitlines():
            cols = line.split(None, 9)
            if len(cols) == 10 and not cols[3].startswith("Z"):
                rows[int(cols[0])] = (int(cols[1]), int(cols[2]), " ".join(cols[4:9]), cols[9])
        with self._lock:
            if not self.known and self.root in rows:
                self.known[self.root] = rows[self.root][2]
            family = {pid for pid, start in self.known.items() if pid in rows and rows[pid][2] == start}
            more = family
            while more:
                more = {pid for pid, row in rows.items() if row[0] in more and pid not in family}
                family |= more
            self.known.update((pid, rows[pid][2]) for pid in family)
            return {pid: (rows[pid][1], rows[pid][3]) for pid in family}

    def stop(self):
        """Stop the process groups of what is left; SHARED_DAEMONS and this process's own group are
        left alone. Returns the groups stopped."""
        self._over.set()
        left = self.scan()
        keep = {os.getpgrp()} | {g for g, command in left.values() if any(d in command for d in SHARED_DAEMONS)}
        groups = sorted({g for g, _ in left.values()} - keep)
        for pgid in groups:
            kill_tree(pgid)
        return groups


def _environments():
    """(pgid, command line, has(NAME=value)) of every live process whose environment can be read."""
    if os.path.isdir("/proc"):
        for name in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open("/proc/%s/environ" % name, "rb") as fh:
                    env = os.fsdecode(fh.read()).split("\0")
                with open("/proc/%s/cmdline" % name, "rb") as fh:
                    command = os.fsdecode(fh.read()).replace("\0", " ")
                yield os.getpgid(int(name)), command, env.__contains__
            except OSError:
                continue
        return
    try:
        # macOS prints the environment after the command
        res = subprocess.run([_bin("ps", "/bin/ps"), "-A", "-E", "-ww", "-o", "pgid=", "-o", "stat=", "-o", "command="],
                             capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return
    for line in res.stdout.splitlines():
        cols = line.split(None, 2)
        if len(cols) == 3 and cols[0].isdigit() and not cols[1].startswith("Z"):
            yield int(cols[0]), cols[2], lambda pair, text=cols[2] + " ": " %s " % pair in text


def _etime_seconds(text):
    """Seconds of a ps etime field ([[dd-]hh:]mm:ss); None when it does not read as one."""
    days, _, rest = text.rpartition("-")
    parts = rest.split(":")
    if not (days == "" or days.isdigit()) or not 2 <= len(parts) <= 3 or not all(p.isdigit() for p in parts):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds + int(days or 0) * 86400


def group_processes(pgid):
    """(pid, seconds running, command line) of the processes of group `pgid` that are not zombies,
    oldest first; None when they cannot be listed."""
    try:
        # subprocess directly, not run(): run's own timeout path calls kill_tree
        res = subprocess.run([_bin("ps", "/bin/ps"), "-ww", "-A", "-o", "pid=", "-o", "pgid=", "-o", "stat=",
                              "-o", "etime=", "-o", "command="], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    found = []
    for line in res.stdout.splitlines():
        cols = line.split(None, 4)
        if len(cols) == 5 and cols[1] == str(pgid) and not cols[2].startswith("Z") and cols[0].isdigit():
            found.append((int(cols[0]), _etime_seconds(cols[3]) or 0, cols[4].strip()))
    return sorted(found, key=lambda f: (-f[1], f[0]))


def processes_named(name):
    """(pid, command line, cwd or None) of the running processes whose program is `name`,
    ascending by pid; None when the processes cannot be listed."""
    try:
        res = subprocess.run([_bin("ps", "/bin/ps"), "-A", "-o", "pid=", "-o", "command="],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    found = []
    for line in res.stdout.splitlines():
        cols = line.split(None, 1)
        if len(cols) == 2 and cols[0].isdigit() and os.path.basename(cols[1].split()[0]) == name:
            found.append((int(cols[0]), cols[1].strip()))
    cwds = {}
    if found and os.path.isdir("/proc"):
        for pid, _ in found:
            try:
                cwds[pid] = os.readlink("/proc/%d/cwd" % pid)
            except OSError:
                pass
    elif found:
        try:
            res = subprocess.run([_bin("lsof", "/usr/sbin/lsof"), "-a", "-d", "cwd", "-Fpn", "-p",
                                  ",".join(str(pid) for pid, _ in found)],
                                 capture_output=True, text=True, timeout=5)
            pid = None
            for field, value in re.findall(r"^([pn])(.*)$", res.stdout, re.M):
                if field == "p" and value.isdigit():
                    pid = int(value)
                elif field == "n" and pid is not None:
                    cwds[pid] = value
        except (OSError, subprocess.SubprocessError):
            pass
    return sorted((pid, cmd, cwds.get(pid)) for pid, cmd in found)


def stamp():
    """Who is running: recorded on a ticket so a later reader can tell a dead run."""
    return {"pid": os.getpid(), "host": host(), "boot": boot_id(), "started": now()}


def _older_than_stamp(st):
    """True when the process with the stamp's pid already ran when the stamp was written, so there was
    no reboot in between: a pid given out again after one starts later."""
    try:
        res = run([_bin("ps", "/bin/ps"), "-o", "lstart=", "-p", str(int(st.get("pid")))], timeout=10,
                  env=dict(os.environ, LC_ALL="C"))
        return time.mktime(time.strptime(res.out.strip())) <= _epoch(st.get("started")) + 5
    except (OSFailure, TypeError, ValueError):
        return False


def stamp_dead(st, grace_seconds=0):
    """True when the process a stamp describes is certainly gone.

    Same host and boot: ask the kernel. Another boot on this host: gone (a stamp from before #104
    holds macOS's kern.boottime, which proves nothing: the process's own start time decides). Another
    host: we cannot ask, so it counts as gone only after `grace_seconds` past its start.
    """
    if not st:
        return True
    if st.get("host") == host():
        if st.get("boot") != boot_id():
            return not (str(st.get("boot")).startswith("{ sec =") and _older_than_stamp(st))
        return not alive(st.get("pid"))
    return grace_seconds > 0 and age(st.get("started")) > grace_seconds


# ---------------------------------------------------------------- time

def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def age(ts):
    """Seconds since an `now()` timestamp; a bad timestamp is infinitely old."""
    try:
        return time.time() - _epoch(ts)
    except (TypeError, ValueError):
        return float("inf")


def _epoch(ts):
    import calendar
    return calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ"))


# ---------------------------------------------------------------- files

def atomic_write(path, text):
    """Write a file so a reader never sees half of it, even if we die mid-way."""
    folder = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise OSFailure(explain(exc, "cannot write %s" % path))


def write_json(path, data):
    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n")


def read_json(path, default=None):
    """Read JSON; a missing file gives `default`, a broken one raises OSFailure."""
    try:
        with open(path) as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except ValueError as exc:
        raise OSFailure("%s is not valid JSON (%s)" % (path, exc))
    except OSError as exc:
        raise OSFailure(explain(exc, "cannot read %s" % path))


def makedirs(path):
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        raise OSFailure(explain(exc, "cannot create %s" % path))
    return path


class PidLock:
    """One instance per lock file. Holding the lock means holding an exclusive flock on the file
    (kept open while held, not inherited by child processes); the stamp is written into the same
    file in place, never through a replace, since a lock on a replaced file stops counting. The
    file stays after release, emptied. The flock is the only liveness test: once it is taken, a
    stamp left in the file (a dead holder, another host's, a reused pid) is overwritten. A refusal
    raises LockHeld."""

    def __init__(self, path):
        self.path = path
        self.held = False
        self.fd = None

    def _stamp(self):
        try:
            return read_json(self.path, {})
        except OSFailure:
            return {}

    def acquire(self, extra=None):
        """Take the lock and write the stamp; `extra` (a dict) adds fields beside the stamp's."""
        makedirs(os.path.dirname(os.path.abspath(self.path)))
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as exc:
            raise OSFailure(explain(exc, "cannot open lock %s" % self.path))
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                holder = self._stamp()
                if isinstance(holder, dict) and holder:
                    raise LockHeld("already running (pid %s on %s since %s); lock %s" % (
                        holder.get("pid"), holder.get("host"), holder.get("started"), self.path))
                raise LockHeld("already running (the holder has not written its stamp yet); "
                               "lock %s" % self.path)
            os.ftruncate(fd, 0)
            os.pwrite(fd, json.dumps(dict(stamp(), **(extra or {}))).encode(), 0)
            os.fsync(fd)
        except OSFailure:
            os.close(fd)
            raise
        except OSError as exc:
            os.close(fd)
            raise OSFailure(explain(exc, "cannot take lock %s" % self.path))
        self.fd = fd
        self.held = True
        return self

    def release(self):
        if self.held:
            try:
                os.ftruncate(self.fd, 0)
            except OSError:
                pass
            os.close(self.fd)
            self.fd = None
            self.held = False

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
