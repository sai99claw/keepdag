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
"""

import fcntl
import os

from . import osx


def path(cfg, ident):
    return os.path.join(cfg.worktree_root, "locks", "issuer-%s.lock" % ident)


def keeper_path(cfg):
    return os.path.join(cfg.worktree_root, "memory-keeper.lock")


def fixer_path(cfg, gid):
    return os.path.join(cfg.worktree_root, "locks", "fixer-%s.lock" % gid)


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


def _held(fd):
    if fd is None:
        return True
    os.close(fd)
    return False


def take(cfg, ident):
    """The held lock's fd (keep it open for as long as the lock must hold), or None when another
    open file description holds it."""
    return _take(path(cfg, ident), "issuer")


def held(cfg, ident):
    """True when someone else holds the lock. Takes it for a moment when free (and drops it at
    once), so never call it for a ticket whose issuer is being started right now."""
    return _held(take(cfg, ident))


def take_keeper(cfg):
    """The project's memory_keeper lock: its fd, or None when another keeper holds it."""
    return _take(keeper_path(cfg), "memory_keeper")


def keeper_held(cfg):
    """True when a memory_keeper holds the project's keeper lock (taken for a moment when free)."""
    return _held(take_keeper(cfg))


def take_fixer(cfg, gid):
    """Group gid's fixer lock: its fd, or None when another fixer of the group holds it."""
    return _take(fixer_path(cfg, gid), "fixer")


def fixer_held(cfg, gid):
    """True when a fixer of group gid holds its lock (taken for a moment when free, so never call
    it while this process is about to start that group's fixer and the fixer may already run)."""
    return _held(take_fixer(cfg, gid))
