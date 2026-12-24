"""Host samples (#44): while the controller runs, one JSON line every devloop.host_sample_seconds
in <worktrees>/runs/host/<hostname>.jsonl with the machine's load, memory, disk, running devloop
agents and machine slots in use. Lines older than 7 days are pruned (at most once a day).

Memory comes from scripts/hostinfo.py (shared with the unittest adapter), loaded by file path:
scripts/ is not put on sys.path because it holds modules named status and event.
"""

import calendar
import ctypes
import errno
import fcntl
import importlib.util
import json
import os
import re
import shutil
import socket
import sys
import threading
import time

from . import config, machine, osx, slots

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"      # the pool's format (osx.now)
KEEP_SECONDS = 7 * 86400                 # lines kept
PRUNE_AFTER_SECONDS = 8 * 86400          # the first line this old (or unreadable) triggers a rewrite
KEYS = ("at", "host", "cpu_percent", "load1", "load5", "cpus", "mem_available", "disk_free", "agents",
        "slots_used", "slots", "runs")

_hostinfo = None


def hostinfo():
    """scripts/hostinfo.py of this KeepDAG clone, loaded once by path."""
    global _hostinfo
    if _hostinfo is None:
        path = os.path.join(config.KEEPDAG_HOME, "scripts", "hostinfo.py")
        spec = importlib.util.spec_from_file_location("keepdag_hostinfo", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _hostinfo = module
    return _hostinfo


def _epoch(when):
    """`when` (None = now, an epoch number, or a pool-format string) as epoch seconds."""
    if when is None:
        return time.time()
    if isinstance(when, str):
        return float(calendar.timegm(time.strptime(when, TIME_FORMAT)))
    return float(when)


def stamp(when=None):
    return time.strftime(TIME_FORMAT, time.gmtime(_epoch(when)))


def host_dir(cfg):
    return os.path.join(cfg.worktree_root, "runs", "host")


def host_file(cfg):
    return os.path.join(host_dir(cfg), socket.gethostname().replace(os.sep, "_") + ".jsonl")


def memory_available():
    """Available memory in bytes (None = unknown), with the adapter's environment overrides."""
    return hostinfo().available_bytes(
        os.environ.get("KEEPDAG_CGROUP_ROOT") or "/sys/fs/cgroup",
        os.environ.get("KEEPDAG_MEMINFO") or "/proc/meminfo",
        os.environ.get("KEEPDAG_VM_STAT") or "vm_stat",
        os.environ.get("KEEPDAG_SYSCTL") or osx._bin("sysctl", "/usr/sbin/sysctl"))


GIB = 2 ** 30
CALM_POLL_SECONDS = 15


def short_memory(cfg, avail=None):
    """The available bytes when they are below devloop.min_free_memory_gib, else None. An unknown
    reading or a null setting is never short. `avail` None = read the machine now."""
    gib = cfg.values.get("min_free_memory_gib")
    if gib is None:
        return None
    if avail is None:
        avail = memory_available()
    if avail is None or avail >= gib * GIB:
        return None
    return avail


def pressure(cfg, sample=None):
    """None when the machine is calm, else one sentence saying why: load1 per cpu above
    devloop.max_load_per_cpu (null = no load check), or available memory below
    devloop.min_free_memory_gib. `sample` is a dict with load1, cpus and mem_available (None = read
    them now); an unknown value is never pressure."""
    if sample is None:
        try:
            load1 = os.getloadavg()[0]
        except (OSError, AttributeError):
            load1 = None
        sample = {"load1": load1, "cpus": os.cpu_count(), "mem_available": memory_available()}
    reasons = []
    limit = cfg.values.get("max_load_per_cpu")
    load1, cpus = sample.get("load1"), sample.get("cpus")
    if limit is not None and load1 is not None and cpus and load1 / cpus > limit:
        reasons.append("load1 %.1f / %d cpus (limit %g per cpu)" % (load1, cpus, limit))
    low = short_memory(cfg, sample.get("mem_available"))
    if low is not None:
        reasons.append("available memory %.1f GiB < %g GiB" % (low / GIB, cfg.values.get("min_free_memory_gib")))
    return "; ".join(reasons) or None


def wait_calm(cfg, deadline, poll=CALM_POLL_SECONDS):
    """Wait until pressure(cfg) is None, sampling every `poll` seconds. Returns None when calm, or the
    last pressure sentence once time.time() reaches `deadline` (epoch seconds). Calm at once = no wait."""
    while True:
        why = pressure(cfg)
        if why is None:
            return None
        left = deadline - time.time()
        if left <= 0:
            return why
        time.sleep(min(poll, left))


def agents_running(proc_root=None, ps=None):
    """How many distinct DEVLOOP_RUN_DIR values the processes with DEVLOOP_ROLE in their environment
    have (one agent run may be several processes). From <proc_root>/<pid>/environ when proc_root is
    a folder, else from `ps -A -E -ww -o command=` (macOS prints the environment after the command).
    None = unknown."""
    proc_root = proc_root or os.environ.get("KEEPDAG_PROC_ROOT") or "/proc"
    ps = ps or os.environ.get("KEEPDAG_PS") or "ps"
    runs = set()
    if os.path.isdir(proc_root):
        try:
            names = os.listdir(proc_root)
        except OSError:
            return None
        for name in names:
            if not name.isdigit():
                continue
            try:
                with open(os.path.join(proc_root, name, "environ"), "rb") as handle:
                    raw = handle.read()
            except OSError:
                continue
            env = {}
            for item in raw.split(b"\0"):
                key, sep, value = item.partition(b"=")
                if sep:
                    env[key] = value
            if b"DEVLOOP_ROLE" in env and b"DEVLOOP_RUN_DIR" in env:
                runs.add(env[b"DEVLOOP_RUN_DIR"])
        return len(runs)
    out = hostinfo().run_tool([ps, "-A", "-E", "-ww", "-o", "command="])
    if out is None:
        return None
    for line in out.splitlines():
        if "DEVLOOP_ROLE=" not in line:
            continue
        found = re.search(r"(?:^|\s)DEVLOOP_RUN_DIR=(\S*)", line)
        if found:
            runs.add(found.group(1))
    return len(runs)


def slots_in_use(cfg):
    """How many of the devloop.machine_slots slot files are locked now (None = no slots set). Each is
    probed with a non-blocking LOCK_EX on a fresh fd that is closed at once: the probe may hold a
    free slot for a moment, and a taker that hits that moment tries the next slot or polls again."""
    count = cfg.machine_slots
    if count is None:
        return None
    used = 0
    for i in range(count):
        try:
            fd = os.open(os.path.join(slots.slot_dir(cfg), "slot-%d" % i), os.O_RDONLY)
        except OSError:
            continue                    # never created: nobody holds it
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                used += 1
        finally:
            os.close(fd)                # closing the only fd of the description drops our lock
    return used


def disk_free(path):
    """Bytes free on the filesystem that holds `path`. A path not created yet (a fresh worktree root)
    is measured at its nearest existing ancestor: the filesystem it will be created on."""
    path = os.path.abspath(path)
    while not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return shutil.disk_usage(path).free


_mach_host = None                        # the kernel's host port, asked for once
_cpu_last = None                         # (busy, total) ticks at this process's last cpu_percent()


def cpu_ticks(proc_root=None):
    """(busy, total) CPU ticks of the whole machine since boot: the "cpu" line of <proc_root>/stat when
    proc_root is a folder, else macOS host_statistics. None = unknown."""
    proc_root = proc_root or os.environ.get("KEEPDAG_PROC_ROOT") or "/proc"
    if os.path.isdir(proc_root):
        try:
            with open(os.path.join(proc_root, "stat")) as handle:
                name, *rest = handle.readline().split()
            ticks = [int(v) for v in rest[:8]]      # user nice system idle iowait irq softirq steal
        except (OSError, ValueError):
            return None
        return (sum(ticks) - ticks[3] - ticks[4], sum(ticks)) if name == "cpu" and len(ticks) == 8 else None
    if sys.platform != "darwin":
        return None
    global _mach_host
    lib = ctypes.CDLL(None)
    if _mach_host is None:
        lib.mach_host_self.restype = ctypes.c_uint
        _mach_host = ctypes.c_uint(lib.mach_host_self())
    ticks, count = (ctypes.c_uint * 4)(), ctypes.c_uint(4)      # user, system, idle, nice
    if lib.host_statistics(_mach_host, 3, ticks, ctypes.byref(count)) != 0:
        return None                                             # 3 = HOST_CPU_LOAD_INFO
    return sum(ticks) - ticks[2], sum(ticks)


def cpu_percent():
    """How busy all CPUs were, 0-100, on average since this process last asked; None the first time,
    when it cannot be read, or when a counter wrapped."""
    global _cpu_last
    last, _cpu_last = _cpu_last, cpu_ticks()
    if last is None or _cpu_last is None:
        return None
    busy, total = _cpu_last[0] - last[0], _cpu_last[1] - last[1]
    return round(100.0 * busy / total, 1) if total > 0 and 0 <= busy <= total else None


def sample(cfg, now=None):
    """One host sample: the object with exactly KEYS."""
    try:
        load1, load5 = os.getloadavg()[:2]
    except (OSError, AttributeError):
        load1 = load5 = None
    slot_count = cfg.machine_slots
    return {
        "at": stamp(now),
        "host": socket.gethostname(),
        "cpu_percent": cpu_percent(),
        "load1": load1,
        "load5": load5,
        "cpus": os.cpu_count(),
        "mem_available": memory_available(),
        "disk_free": disk_free(cfg.worktree_root),
        "agents": agents_running(),
        "slots_used": slots_in_use(cfg) if slot_count is not None else None,
        "slots": slot_count,
        "runs": [{"project": d.get("project"), "what": d.get("what")} for d in machine.others()],
    }


def _line_epoch(line):
    """Epoch of a line's 'at'; None when the line or its 'at' cannot be read."""
    try:
        return _epoch(json.loads(line)["at"])
    except (ValueError, TypeError, KeyError):
        return None


def append(cfg, row, now=None):
    """Append `row` as one line. When the file's first line is more than 8 days old (or unreadable),
    first rewrite the file keeping only lines within 7 days of `now`: so a rewrite happens at most
    about once a day."""
    path = host_file(cfg)
    osx.makedirs(host_dir(cfg))
    current = int(_epoch(now))           # the lines' 'at' has whole seconds
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except FileNotFoundError:
        lines = []
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot read %s" % path))
    if lines:
        first = _line_epoch(lines[0])
        if first is None or current - first > PRUNE_AFTER_SECONDS:
            kept = []
            for line in lines:
                at = _line_epoch(line)
                if at is not None and current - at <= KEEP_SECONDS:
                    kept.append(line)
            osx.atomic_write(path, "".join(line + "\n" for line in kept))
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot write %s" % path))


class Sampler:
    """A daemon thread that samples at start, then every devloop.host_sample_seconds, until stop().
    A failed sample prints one line to stderr and the next one is tried as usual."""

    def __init__(self, cfg, out=None):
        self.cfg = cfg
        self.every = cfg.host_sample_seconds
        self.out = out
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self.every is None or self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._loop, name="host-sampler", daemon=True)
        self._thread.start()
        return self

    def once(self):
        try:
            osx.makedirs(host_dir(self.cfg))     # also the worktree root disk_free measures
            append(self.cfg, sample(self.cfg))
        except Exception as exc:        # noqa: BLE001 - a sample never stops the controller
            text = " ".join(str(exc).split()) or exc.__class__.__name__
            print("ticket_controller: host sample failed: %s" % text, file=sys.stderr if self.out is None else self.out,
                  flush=True)

    def _loop(self):
        while True:
            self.once()
            if self._stop.wait(self.every):
                return

    def stop(self, timeout=5.0):
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)
