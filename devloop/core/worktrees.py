"""Worktrees devloop creates, set up by the project's devloop.worktree_setup (D-091 item 10).

A worktree that did not exist before is set up right after it is created: the setup command
runs with cwd = the worktree and KEEPDAG_ROOT = the project root, its output kept in
<worktrees>/runs/setup/<folder name>.log. A setup that fails (or runs past SETUP_TIMEOUT) raises
SetupFailed and the worktree is removed again (a branch it was on stays). A reused worktree is
not set up again.

The verifier's t<N>-cases is not a worktree of the project repository but a clone of its own
(cases_clone, #43): it holds only its cases branch at depth 1 - the base commit plus the
verifier's own commits - and no remote, so no ref or object of the worker's t/<N> is in it. The
project repository keeps refs/heads/t/<N>-cases as the branch every check reads: fetch_back
copies the clone's commits into it, refresh moves the clone onto it after devloop moved it. A
full clone would copy every object of the project's history (alternates would share them, but
would expose the worker's objects too), so the clone is shallow: one checkout plus the pack of
one commit.
"""

import os
import shutil

from . import osx
from .gitx import Git, TreeInUse, holders

SETUP_TIMEOUT = 600   # seconds; tests lower it


class SetupFailed(osx.OSFailure):
    """devloop.worktree_setup failed in a worktree; an environment problem, not a red."""


def log_path(cfg, path):
    return os.path.join(cfg.runs_dir("setup"), os.path.basename(path.rstrip(os.sep)) + ".log")


def _tail(log, n=5):
    try:
        with open(log, errors="replace") as fh:
            lines = [ln.rstrip("\n") for ln in fh.read().splitlines() if ln.strip()]
    except OSError:
        return ""
    return " | ".join(lines[-n:])


def setup(cfg, path, timeout=None):
    """Run devloop.worktree_setup in `path` (nothing when it is null), stopped after `timeout`
    seconds (default SETUP_TIMEOUT). Raises SetupFailed."""
    timeout = timeout or SETUP_TIMEOUT
    cmd = cfg.values.get("worktree_setup")
    if cmd is None:
        return
    log = log_path(cfg, path)
    try:
        os.unlink(log)
    except OSError:
        pass
    proc = osx.spawn(["sh", "-c", cmd], cwd=path, env=cfg.env(), log_path=log)
    rc, timed_out = osx.wait(proc, timeout)
    if rc == 0 and not timed_out:
        return
    raise SetupFailed("devloop.worktree_setup failed in %s (rc %s%s): %s" % (
        path, rc, ", timeout after %d s" % timeout if timed_out else "",
        _tail(log) or "no output; log %s" % log))


def _exists(path):
    return os.path.exists(os.path.join(path, ".git"))


def _set_up_or_remove(cfg, repo, path, timeout=None):
    try:
        setup(cfg, path, timeout)
    except BaseException:           # a failed setup, or a signal / OS failure that ended it
        try:
            repo.remove_worktree(path)
        except osx.OSFailure:
            pass
        raise


def branch_tree(cfg, repo, path, branch, start=None, clear_leftover=False):
    """Git.worktree, then the setup when the worktree is new (removed again if it fails). With
    clear_leftover, a folder git does not know at `path` is deleted first (Git.worktree's root)."""
    existed = _exists(path)
    if clear_leftover:
        repo.worktree(path, branch, start=start, root=cfg.worktree_root)
    else:
        repo.worktree(path, branch, start=start)
    if not existed:
        _set_up_or_remove(cfg, repo, path)
    return path


def detached_tree(cfg, repo, path, ref, setup_timeout=None):
    """Git.detached (always a fresh worktree), then the setup within `setup_timeout` seconds
    (default SETUP_TIMEOUT; removed again if it fails)."""
    repo.detached(path, ref, root=cfg.worktree_root)
    _set_up_or_remove(cfg, repo, path, setup_timeout)
    return path


def is_clone(path):
    """True when `path` is a repository of its own (a .git folder), not a linked worktree."""
    return os.path.isdir(os.path.join(path, ".git"))


def cases_clone(cfg, repo, path, branch, start=None):
    """Make sure `path` is a clone holding only `branch` (created in `repo` from `start` when it
    does not exist), then the setup when the clone is new (removed again if it fails). A linked
    worktree or a folder git does not know at `path` (a leftover, Git.clear_leftover) is removed
    first."""
    if is_clone(path):
        here = Git(path).out("rev-parse", "--abbrev-ref", "HEAD")
        if here != branch:
            raise osx.OSFailure("%s is on %s, expected %s" % (path, here, branch))
        return path
    if not repo.sha("refs/heads/" + branch):
        repo.run("branch", branch, start or "HEAD")
    remove_tree(repo, path)
    if repo.clear_leftover(path, cfg.worktree_root):
        raise TreeInUse(path, holders(path))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    repo.run("clone", "-q", "--no-local", "--depth", "1", "--single-branch", "--no-tags",
             "--branch", branch, "file://" + os.path.abspath(repo.common_root()), os.path.abspath(path))
    Git(path).run("remote", "remove", "origin")
    try:
        setup(cfg, path)
    except SetupFailed:
        shutil.rmtree(path, ignore_errors=True)
        raise
    return path


def fetch_back(repo, path, branch):
    """Copy the clone's `branch` into `repo` (forced: the branch is the verifier's)."""
    if not is_clone(path):
        return
    with repo.repo_lock():
        repo.run("fetch", "-q", "--no-tags", path, "+refs/heads/%s:refs/heads/%s" % (branch, branch))


def refresh(repo, path, branch):
    """Put the clone at `path` on `repo`'s `branch` when devloop moved it (untracked files stay)."""
    sha = repo.sha("refs/heads/" + branch)
    if not is_clone(path) or not sha:
        return
    g = Git(path)
    if g.sha("HEAD") == sha:
        return
    g.run("fetch", "-q", "--no-tags", "--depth", "1", "file://" + os.path.abspath(repo.common_root()),
          "refs/heads/" + branch)
    g.run("reset", "-q", "--hard", "FETCH_HEAD")


def remove_tree(repo, path):
    """Remove a linked worktree or a cases clone at `path` (other folders are clear_leftover's)."""
    if is_clone(path) and os.path.realpath(path) != os.path.realpath(repo.common_root()):
        shutil.rmtree(path, ignore_errors=True)
    else:
        repo.remove_worktree(path)
