"""Which KeepDAG commit runs, and whether that checkout is behind its upstream (#215)."""

import os
import time

from .gitx import Git
from .osx import OSFailure

STAMP = "keepdag-fetched"
FETCH_EVERY = 600       # seconds between fetches
FETCH_TIMEOUT = 20
# Parts of KeepDAG that no running process loads: a move inside them is no new code (#39).
NOT_LOADED = ("memory/", "docs/", "tests/", "tests_devloop/", "README.md", "README.zh-TW.md", "CHANGELOG.md",
              "CLAUDE.md")
HEAD_RECHECK = 60       # seconds: head_changed asks git at least this often even when no file moved


def _git_dirs(home):
    """(the git dir, the common git dir) of the checkout `home`, read from its .git without git (a
    worktree's .git is a file naming its git dir); None when it cannot be read."""
    dot = os.path.join(home, ".git")
    if os.path.isdir(dot):
        return dot, dot
    try:
        with open(dot) as fh:
            line = fh.readline().strip()
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = os.path.normpath(os.path.join(home, line[len("gitdir:"):].strip()))
    try:
        with open(os.path.join(gitdir, "commondir")) as fh:
            common = os.path.normpath(os.path.join(gitdir, fh.read().strip()))
    except OSError:
        common = gitdir
    return gitdir, common


def head_stamp(home):
    """A cheap fingerprint of where HEAD in `home` points, from file stats alone (no git process):
    the stat (mtime, size, inode) of HEAD, of the branch's ref file and of packed-refs. git rewrites
    those files whenever HEAD or the branch moves. None when the git dir cannot be read."""
    dirs = _git_dirs(os.path.realpath(home))
    if dirs is None:
        return None
    gitdir, common = dirs
    head_file = os.path.join(gitdir, "HEAD")
    try:
        with open(head_file) as fh:
            text = fh.read().strip()
    except OSError:
        return None
    files = [head_file, os.path.join(common, "packed-refs")]
    if text.startswith("ref:"):
        files.append(os.path.join(common, text[len("ref:"):].strip()))

    def stat(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    return (text,) + tuple(stat(f) for f in files)


class HeadWatch:
    """Whether HEAD in `home` may have moved since the last look (#227, cheaply): `changed()` is True
    when head_stamp differs from the last look's, when it cannot be read, or when HEAD_RECHECK
    seconds passed since the last True, so the caller runs git only then."""

    def __init__(self, home, clock=time.monotonic):
        self.home, self.clock = home, clock
        self.stamp, self.asked = None, None

    def changed(self):
        stamp, now = head_stamp(self.home), self.clock()
        if stamp is not None and stamp == self.stamp and now - self.asked < HEAD_RECHECK:
            return False
        self.stamp, self.asked = stamp, now
        return True


def head(home):
    """The full sha of `git rev-parse HEAD` in `home` when `home` is the top folder of a git work
    tree, else None (not a checkout, a git error)."""
    home = os.path.realpath(home)
    git = Git(home)
    try:
        top = git.run("rev-parse", "--show-toplevel", check=False)
        res = git.run("rev-parse", "HEAD", check=False)
    except OSFailure:
        return None
    if not top.ok or os.path.realpath(top.out.strip()) != home or not res.ok:
        return None
    sha = res.out.strip()
    return sha if len(sha) == 40 else None


def only_under(home, old, new, paths):
    """True when git in `home` can diff `old` against `new` and every changed file lies under one
    of `paths` (folder entries ending in /); False when it cannot tell or another file changed."""
    try:
        res = Git(os.path.realpath(home)).run("diff", "--name-only", "--no-renames", old, new, check=False)
    except OSFailure:
        return False
    if not res.ok:
        return False
    changed = [line for line in res.out.splitlines() if line]
    return bool(changed) and all(any(f.startswith(p) for p in paths) for f in changed)


def check(home):
    """(first line, [(warning text, fix or None)]) for the KeepDAG folder `home`."""
    home = os.path.realpath(home)
    git = Git(home)
    sha = head(home)
    if sha is None:
        return ("KeepDAG unknown at %s" % home,
                [("KeepDAG at %s is not a git checkout: its commit and whether it is behind "
                  "are unknown" % home, None)])
    line = "KeepDAG %s at %s" % (sha[:12], home)
    branch = git.run("symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    name = branch.out.strip() if branch.ok else "detached HEAD"
    up = git.run("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", check=False)
    if not branch.ok or not up.ok:
        return line, [("KeepDAG: %s has no upstream, so whether it is behind is unknown"
                       % name, None)]
    upstream = up.out.strip()
    warnings = []
    common = git.run("rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    stamp = os.path.join(common.out.strip() or os.path.join(home, ".git"), STAMP)
    try:
        due = time.time() - os.path.getmtime(stamp) > FETCH_EVERY
    except OSError:
        due = True
    if due:
        try:
            with open(stamp, "a"):
                pass
            os.utime(stamp, None)
        except OSError:
            pass
        res = git.run("fetch", "--quiet", check=False, timeout=FETCH_TIMEOUT)
        if not res.ok:
            lines = (res.err or res.out).strip().splitlines()
            why = "timeout" if res.timed_out else (lines[-1] if lines else "rc %s" % res.rc)
            warnings.append(("KeepDAG: git fetch failed (%s); compared with %s as last fetched"
                             % (why, upstream), None))
    count = git.run("rev-list", "--count", "HEAD..@{upstream}", check=False)
    if count.ok and count.out.strip().isdigit() and int(count.out.strip()) >= 1:
        n = int(count.out.strip())
        sha = git.run("rev-parse", "@{upstream}", check=False).out.strip()[:12]
        warnings.append(("KeepDAG is %d commit%s behind %s (%s)" % (
            n, "" if n == 1 else "s", upstream, sha), "git -C %s pull, then restart actl run" % home))
    return line, warnings
