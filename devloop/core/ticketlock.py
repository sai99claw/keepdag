"""One issuer per ticket: a BSD flock (LOCK_EX) on <worktrees>/locks/issuer-<N>.lock.

ticket_issuer holds it from before its claim until it exits; the controller treats a held lock as
a live issuer whatever the ticket's stamp says. The file is created when missing and never deleted
or replaced (a lock on a replaced file would stop counting). The kernel frees the lock only when
its holder dies; the fd is close-on-exec, so agents the issuer starts do not inherit it. The
pattern is slots._try.

One memory_keeper per project (#49) uses the same kind of lock on <worktrees>/memory-keeper.lock:
the keeper holds it from its start until it exits and refuses to run while another holds it; the
controller starts no keeper while it is held.

One auto_fixer per group (#70) uses the same kind of lock on <worktrees>/locks/fixer-<gid>.lock:
the fixer holds it from its start until it exits and refuses to run while another holds it; the
controller treats a held lock as a live fixer of that group whatever the group's job stamp says,
and starts no fixer for the group while it is held.

The merge turn of an integration branch (#115) uses the same kind of lock on
<worktrees>/locks/merge-<branch>.lock: only the issuer that holds it moves the branch to its ticket.

take and take_keeper try for about a second (TRIES tenths) before they give up: the controller's
held() probe holds the lock for a moment, and a process starting right then must not take that for
a live holder (U2). held() and the other probes try once.
"""

import fcntl
import os
import time

from . import osx


def path(cfg, ident):
    return os.path.join(cfg.worktree_root, "locks", "issuer-%s.lock" % ident)


def keeper_path(cfg):
    return os.path.join(cfg.worktree_root, "memory-keeper.lock")


def fixer_path(cfg, gid):
    return os.path.join(cfg.worktree_root, "locks", "fixer-%s.lock" % gid)


TRIES = 10


def _take(p, what):
    osx.makedirs(os.path.dirname(p))
    try:
        fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot open %s lock %s" % (what, p)))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError as exc:
        os.close(fd)
        raise osx.OSFailure(osx.explain(exc, "cannot lock %s lock %s" % (what, p)))
    return fd


def _take_waiting(p, what):
    for k in range(TRIES):
        fd = _take(p, what)
        if fd is not None or k == TRIES - 1:
            return fd
        time.sleep(0.1)
    return None


def _held(fd):
    if fd is None:
        return True
    os.close(fd)
    return False


def take(cfg, ident):
    """The held lock's fd (keep it open for as long as the lock must hold), or None when another
    open file description still holds it after TRIES tenths of a second."""
    return _take_waiting(path(cfg, ident), "issuer")


def held(cfg, ident):
    """True when someone else holds the lock (one try). Takes it for a moment when free (and drops
    it at once), so never call it for a ticket whose issuer is being started right now."""
    return _held(_take(path(cfg, ident), "issuer"))


def take_keeper(cfg):
    """The project's memory_keeper lock: its fd, or None when another keeper still holds it after
    TRIES tenths of a second."""
    return _take_waiting(keeper_path(cfg), "memory_keeper")


def keeper_held(cfg):
    """True when a memory_keeper holds the project's keeper lock (one try; taken for a moment when free)."""
    return _held(_take(keeper_path(cfg), "memory_keeper"))


def take_fixer(cfg, gid):
    """Group gid's fixer lock: its fd, or None when another fixer of the group holds it."""
    return _take(fixer_path(cfg, gid), "fixer")


def fixer_held(cfg, gid):
    """True when a fixer of group gid holds its lock (taken for a moment when free, so never call
    it while this process is about to start that group's fixer and the fixer may already run)."""
    return _held(take_fixer(cfg, gid))


def take_merge_turn(cfg, branch):
    """The merge turn of integration branch `branch` (one try): its fd, or None when another ticket has it."""
    return _take(os.path.join(cfg.worktree_root, "locks", "merge-%s.lock" % branch.replace("/", "-")), "merge turn")
