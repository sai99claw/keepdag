"""The machine folder: state shared by every project on this machine (core/slots keeps its slots
there). It is $KEEPDAG_MACHINE_DIR when set and not empty, else ~/.keepdag/machine (core/userdir: ~ is
the user's home from the user database (pwd), never $HOME: an agent or adapter under a swapped HOME
still counts in the same folder). devloop passes the resolved folder to every child as
KEEPDAG_MACHINE_DIR. Computing it creates nothing (userdir's one-time move of the old folder aside).

Presence (#88): a run declares itself with register(); others() / others_line() name the runs of every
project that are alive now. A registration is a file <folder>/runs/<id>.json that its owner keeps a
flock on until it ends (the kernel frees the lock when the owner dies, as with core/slots). It never
waits and never refuses: nothing is blocked because of it, it only lets one run see another."""

import fcntl
import json
import os
import socket
import time

from . import userdir

ENV = "KEEPDAG_MACHINE_DIR"
RUN_ENV = "KEEPDAG_MACHINE_RUN"     # the registration file of the run this process is nested in
RUNS = "runs"


def folder():
    env = os.environ.get(ENV)
    if env:
        return os.path.abspath(env)
    return os.path.join(userdir.folder(), "machine")


def runs_dir():
    return os.path.join(folder(), RUNS)


class Registration:
    """One held registration (path set), or a no-op (path None: nested in a registered run, or the
    machine folder could not be written). release() is idempotent."""

    def __init__(self, path=None, fd=None):
        self.path, self._fd = path, fd

    def release(self):
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            os.unlink(self.path)
        except OSError:
            pass
        os.close(fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


def register(project, what):
    """Declare that `project` runs `what` on this machine until release(). Never waits, never
    refuses: when the environment already names a registration (this run is nested in a registered
    one) or the file cannot be written, it returns a no-op."""
    if os.environ.get(RUN_ENV):
        return Registration()
    fd = None
    try:
        where = runs_dir()
        os.makedirs(where, exist_ok=True)
        name = "%d-%s" % (os.getpid(), os.urandom(4).hex())
        temp = os.path.join(where, "." + name)
        path = os.path.join(where, name + ".json")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        doc = {"pid": os.getpid(), "host": socket.gethostname(), "project": project, "what": what,
               "started": time.time(), "cwd": os.getcwd()}
        os.write(fd, (json.dumps(doc, sort_keys=True) + "\n").encode())
        os.rename(temp, path)       # visible only once locked and written; the lock stays with the inode
        return Registration(path, fd)
    except OSError:
        if fd is not None:
            os.close(fd)
        return Registration()


def others():
    """The registrations whose owner is alive, oldest first, not counting this process or the
    registration KEEPDAG_MACHINE_RUN names. A file nobody holds a lock on belongs to a dead owner:
    it is removed."""
    mine = os.environ.get(RUN_ENV)
    found = []
    try:
        names = sorted(os.listdir(runs_dir()))
    except OSError:
        return found
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(runs_dir(), name)
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                doc = json.loads(os.read(fd, 65536).decode())
            else:
                os.unlink(path)
                continue
        except (OSError, ValueError):
            continue
        finally:
            os.close(fd)
        if isinstance(doc, dict) and path != mine and doc.get("pid") != os.getpid():
            found.append(doc)
    found.sort(key=lambda d: d.get("started") or 0)
    return found


def others_line(now=None):
    """One sentence naming the other runs on this machine, "" when there are none."""
    now = time.time() if now is None else now
    parts = ["%s %s (pid %s, %dm)" % (doc.get("project"), doc.get("what"), doc.get("pid"),
                                      max(0, int(now - (doc.get("started") or now))) // 60)
             for doc in others()]
    return "also running on this machine: " + ", ".join(parts) if parts else ""
