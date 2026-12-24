"""Git, through one wrapper: every failure becomes GitError with git's own last line."""

import contextlib
import fcntl
import os
import shlex
import shutil
import sys
import tempfile

from .osx import OSFailure, processes_named, run


class GitError(OSFailure):
    pass


class TreeInUse(GitError):
    """A leftover folder at a throwaway path that is still there after deleting it."""

    def __init__(self, path, pids):
        self.path, self.pids = path, pids
        if pids is None:
            who = "the processes holding it could not be listed"
        elif pids:
            who = "held by pids " + ", ".join(str(p) for p in sorted(pids))
        else:
            who = "no process holding it was found"
        super().__init__("cannot clear %s: it is not a git worktree and is still there after deleting it; %s"
                         % (path, who))


HOLDERS_TIMEOUT = 30


def holders(path):
    """Ascending pids whose cwd or an open file is `path` or lies under it; None when unknown."""
    top = os.path.realpath(path)
    if os.path.isdir("/proc"):
        found = set()
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            base = os.path.join("/proc", name)
            try:
                links = [os.path.join(base, "cwd")] + [
                    os.path.join(base, "fd", fd) for fd in os.listdir(os.path.join(base, "fd"))]
            except OSError:
                continue
            for link in links:
                try:
                    target = os.readlink(link)
                except OSError:
                    continue
                if not target.startswith(os.sep):   # socket:[..], pipe:[..], anon_inode:..
                    continue
                real = os.path.realpath(target)
                if real == top or real.startswith(top.rstrip(os.sep) + os.sep):
                    found.add(int(name))
                    break
        return sorted(found)
    try:
        res = run(["lsof", "-t", "+D", path], timeout=HOLDERS_TIMEOUT)
    except OSFailure:
        return None
    if res.timed_out:
        return None
    return sorted({int(line) for line in res.out.split() if line.isdigit()})


def _header_path(rest, prefix):
    """The path of a '--- '/'+++ ' diff header, None for /dev/null (git ends a path with a space by a tab)."""
    if rest.endswith("\t"):
        rest = rest[:-1]
    if rest == "/dev/null":
        return None
    return rest[len(prefix):] if rest.startswith(prefix) else rest


def delete_leftover(path):
    """Delete a leftover folder (Git._clear_leftover looks this up at call time)."""
    shutil.rmtree(path, ignore_errors=True)


def _under(path, tops):
    real = os.path.realpath(path)
    return any(real == top or real.startswith(top.rstrip(os.sep) + os.sep) for top in tops)


def lock_collision(line, cwd):
    """#47: git's "Unable to create '<lock>': File exists." line (it names the lock, so the
    repository), with the git processes running right now in `cwd` or in the lock's repository
    (pid, command line, folder), so a lock collision names both sides."""
    text = line.split(": ", 1)[1] if line.startswith(("fatal: ", "error: ")) else line
    lock = text.split("Unable to create '", 1)[1].split("'", 1)[0]
    parts = os.path.realpath(lock).split(os.sep)
    tops = [os.path.realpath(cwd)]
    if ".git" in parts:
        tops.append(os.sep.join(parts[:parts.index(".git")]) or os.sep)
    procs = processes_named("git")
    if procs is None:
        who = "the running git processes could not be listed"
    else:
        here = [(pid, cmd, where) for pid, cmd, where in procs if where and _under(where, tops)]
        where = " or ".join(dict.fromkeys(tops))
        who = ("no other git process runs in %s now" % where if not here else
               "git processes running in %s now: " % where + ", ".join(
                   "pid %d (%s in %s)" % (pid, cmd, w) for pid, cmd, w in here))
    return "%s; %s" % (text.rstrip("."), who)


def failure_text(args, cwd, res):
    """The text of a failed git command: the command, its folder and git's last line, or its lock
    line when another git holds a lock (lock_collision)."""
    lines = (res.err or res.out).strip().splitlines()
    locked = [ln for ln in ("%s\n%s" % (res.err, res.out)).splitlines()
              if "Unable to create '" in ln and "': File exists" in ln]
    return "git %s failed in %s: %s" % (
        " ".join(args[:3]), cwd,
        lock_collision(locked[0], cwd) if locked else lines[-1] if lines else "rc %s" % res.rc)


NO_HOOKS = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")


class Git:
    def __init__(self, cwd, timeout=600):
        self.cwd = cwd
        self.timeout = timeout

    def run(self, *args, check=True, timeout=None, stdin_text=None, env=None):
        full = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_EDITOR="true", LC_ALL="C")
        full.update(env or {})
        # A repository's hooks and fsmonitor never run inside devloop's own git calls.
        res = run(["git"] + list(NO_HOOKS) + list(args), cwd=self.cwd, env=full, stdin_text=stdin_text,
                  timeout=timeout or self.timeout, what="git " + args[0])
        if check and not res.ok:
            raise GitError(failure_text(args, self.cwd, res))
        return res

    def out(self, *args):
        return self.run(*args).out.strip()

    # ------------------------------------------------------------ questions

    def sha(self, ref):
        res = self.run("rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False)
        return res.out.strip() if res.ok else None

    def content_tree(self):
        """The git tree id of the working tree as it is, uncommitted and new files included (ignored ones
        not): the id a commit of all of it would have. Nothing is written to the repository, not even its
        index or objects. None when git cannot say."""
        try:
            index, objects = (os.path.join(self.cwd, self.out("rev-parse", "--git-path", x)) for x in ("index", "objects"))
            with tempfile.TemporaryDirectory(prefix="devloop-tree-") as tmp:
                env = {"GIT_INDEX_FILE": os.path.join(tmp, "index"), "GIT_OBJECT_DIRECTORY": tmp,
                       "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}
                shutil.copyfile(index, env["GIT_INDEX_FILE"])
                self.run("add", "-A", timeout=60, env=env)
                return self.run("write-tree", timeout=60, env=env).out.strip() or None
        except (OSFailure, OSError):
            return None

    def is_ancestor(self, older, newer):
        return self.run("merge-base", "--is-ancestor", older, newer, check=False).rc == 0

    def has_remote(self, name):
        return name in self.out("remote").split()

    def changed_files(self, base, head="HEAD"):
        text = self.out("diff", "--name-only", "%s...%s" % (base, head))
        return [line for line in text.splitlines() if line]

    def diff_lines(self, base, head="HEAD"):
        """Every added and removed line of `base`...`head` as (sign, path, text), sign '+' or '-',
        in diff order. The path is the file's new path, or its old path when it was deleted."""
        text = self.run("-c", "core.quotePath=false", "diff", "--unified=0", "--no-color", "--no-ext-diff",
                        "--src-prefix=a/", "--dst-prefix=b/", "%s...%s" % (base, head)).out
        out, old, path, in_hunk = [], None, None, False
        for line in text.split("\n"):
            if line.startswith("diff --git "):
                old, path, in_hunk = None, None, False
            elif not in_hunk and line.startswith("--- "):
                old = _header_path(line[4:], "a/")
            elif not in_hunk and line.startswith("+++ "):
                path = _header_path(line[4:], "b/") or old
            elif line.startswith("@@"):
                in_hunk = True
            elif in_hunk and line[:1] in ("+", "-"):
                out.append((line[0], path, line[1:]))
        return out

    def toplevel(self):
        return self.out("rev-parse", "--show-toplevel")

    def toplevel_or_none(self):
        """The worktree root that holds `cwd`, or None when `cwd` is not in a git checkout."""
        res = self.run("rev-parse", "--show-toplevel", check=False)
        return res.out.strip() if res.ok and res.out.strip() else None

    def prefix(self):
        """`cwd`'s path inside its worktree, '' or ending in '/'."""
        return self.out("rev-parse", "--show-prefix")

    def current_branch(self):
        """The branch checked out at `cwd`, or None for a detached HEAD."""
        res = self.run("symbolic-ref", "--short", "-q", "HEAD", check=False)
        return res.out.strip() if res.ok and res.out.strip() else None

    def common_dir(self):
        """The main repository's git dir (absolute), also when `cwd` is a linked worktree."""
        return self.out("rev-parse", "--path-format=absolute", "--git-common-dir").rstrip(os.sep)

    def common_root(self):
        """The main repository's root, also when `cwd` is a linked worktree."""
        return os.path.dirname(self.common_dir())

    def checked_out_at(self, branch):
        """Path of the worktree that has `branch` checked out, or None."""
        path = None
        for line in self.out("worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                path = line[len("worktree "):]
            elif line == "branch refs/heads/%s" % branch:
                return path
        return None

    def dirty(self):
        return bool(self.out("status", "--porcelain", "--untracked-files=no"))

    # ------------------------------------------------------------ changes

    def merge(self, ref):
        """Merge `ref` into the checked-out branch. Returns (True, "") or (False, why).

        Any failure - a conflict, untracked files in the way, anything git refuses - is the
        caller's to hand to someone who can resolve it; the merge is aborted so the tree is
        as it was."""
        res = self.run("merge", "--no-edit", "--no-ff", ref, check=False)
        if res.ok:
            return True, ""
        self.run("merge", "--abort", check=False)
        lines = [l for l in (res.out + "\n" + res.err).splitlines() if l.strip()]
        keep = [l.strip() for l in lines if "CONFLICT" in l or "error:" in l or "overwritten" in l
                or l.startswith("\t")]
        return False, "; ".join(keep[:8]) or (lines[-1] if lines else "rc %s" % res.rc)

    def own_commits(self, tip, exclude):
        """The commits `tip` made itself, oldest first: its first-parent line minus merge commits
        (and so minus all a merge brought in), not reachable from any of `exclude` (D-098)."""
        return self.out("rev-list", "--reverse", "--first-parent", "--no-merges", tip,
                        "--not", *exclude).split()

    def replay(self, start, commits):
        """Put the checked-out branch on `start` followed by `commits` re-applied in order (a
        commit that became empty is dropped; authors kept, committer devloop). Returns (True, "")
        or (False, why) with the replay aborted, the branch back on its old head; `self.conflict`
        then tells whether it stopped on a conflict (unmerged paths, or untracked files that
        would be overwritten) rather than on any other failure."""
        who = {"GIT_COMMITTER_NAME": "devloop", "GIT_COMMITTER_EMAIL": "devloop@localhost"}
        self.conflict = False
        if not commits:
            res = self.run("reset", "--hard", start, check=False, env=who)
            return res.ok, "" if res.ok else failure_text(("reset", "--hard", start), self.cwd, res)
        fd, todo = tempfile.mkstemp(prefix="devloop-todo-")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write("".join("pick %s\n" % c for c in commits))
            env = dict(who, GIT_SEQUENCE_EDITOR="cp %s" % shlex.quote(todo))
            res = self.run("rebase", "-i", "--empty=drop", "--onto", start, start, check=False, env=env)
        finally:
            os.unlink(todo)
        if res.ok:
            return True, ""
        lines = [l for l in (res.out + "\n" + res.err).splitlines() if l.strip()]
        keep = [l.strip() for l in lines if "CONFLICT" in l or "would be overwritten" in l]
        unmerged = self.run("diff", "--name-only", "--diff-filter=U", check=False).out.split()
        self.conflict = bool(keep or unmerged)
        keep = keep or unmerged
        self.run("rebase", "--abort", check=False)
        return False, "; ".join(keep[:8]) or failure_text(("rebase", "-i", "--empty=drop"), self.cwd, res)

    def move_ref(self, branch, new, old):
        """Compare-and-swap a branch: succeeds only if it still points at `old`."""
        return self.run("update-ref", "refs/heads/" + branch, new, old, check=False).ok

    def all_ref_shas(self):
        """The sha of every ref (branches, tags, remotes, devloop refs), deduplicated."""
        return sorted(set(self.out("for-each-ref", "--format=%(objectname)").split()))

    def commits_not_in(self, head, shas):
        """Commits reachable from `head` but from none of `shas`, oldest first."""
        return self.out("rev-list", "--reverse", head, "--not", *shas).split()

    def is_merge_commit(self, sha):
        """True when commit `sha` has more than one parent."""
        return len(self.out("rev-list", "--parents", "-n", "1", sha).split()) > 2

    def commit_files(self, parent, files, message, index_file, identity=("devloop", "devloop@localhost")):
        """A commit on top of `parent` whose tree is parent's tree with `files` ({repo path: text})
        replaced, built in the temporary index `index_file` without touching any checkout.
        Returns its sha, or None when the tree would not change."""
        env = {"GIT_INDEX_FILE": index_file}
        try:
            self.run("read-tree", parent, env=env)
            for path, text in sorted(files.items()):
                blob = self.run("hash-object", "-w", "--stdin", stdin_text=text).out.strip()
                self.run("update-index", "--add", "--cacheinfo", "100644,%s,%s" % (blob, path), env=env)
            tree = self.run("write-tree", env=env).out.strip()
        finally:
            try:
                os.unlink(index_file)
            except FileNotFoundError:
                pass
        if tree == self.out("rev-parse", parent + "^{tree}"):
            return None
        name, email = identity
        who = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
               "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
        return self.run("commit-tree", tree, "-p", parent, "-m", message, env=who).out.strip()

    def worktree(self, path, branch, start=None, root=None):
        """Make sure `path` is a worktree on `branch` (created from `start` if new)."""
        if os.path.isdir(os.path.join(path, ".git")) or os.path.isfile(os.path.join(path, ".git")):
            here = Git(path).out("rev-parse", "--abbrev-ref", "HEAD")
            if here != branch:
                raise GitError("%s is on %s, expected %s" % (path, here, branch))
            return path
        with self.repo_lock():
            self.run("worktree", "prune", check=False)
            stuck = root is not None and self._clear_leftover(path, root)
            if not stuck:
                if self.sha("refs/heads/" + branch):
                    self.run("worktree", "add", path, branch)
                else:
                    self.run("worktree", "add", "-b", branch, path, start or "HEAD")
        if stuck:
            raise TreeInUse(path, holders(path))
        return path

    def detached(self, path, ref, root=None):
        """A throwaway worktree at `ref` (replaced if it exists)."""
        with self.repo_lock():
            self._remove_worktree(path)
            stuck = root is not None and self._clear_leftover(path, root)
            if not stuck:
                self.run("worktree", "add", "--detach", path, ref)
        if stuck:
            raise TreeInUse(path, holders(path))
        return path

    def _clear_leftover(self, path, root):
        """Delete a folder at `path` that git does not list as a worktree, when its parent is
        `root` or lies under it; a file, a symlink or a registered worktree stays untouched.
        True when the folder is still there after deleting it."""
        if not os.path.isdir(path) or os.path.islink(path):
            return
        parent = os.path.realpath(os.path.dirname(os.path.abspath(path)))
        top = os.path.realpath(root)
        if parent != top and not parent.startswith(top.rstrip(os.sep) + os.sep):
            return
        real = os.path.realpath(path)
        for line in self.out("worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree ") and os.path.realpath(line[len("worktree "):]) == real:
                return
        delete_leftover(path)
        if os.path.exists(path):
            return True
        print("gitx: removed leftover folder %s (not a git worktree)" % path, file=sys.stderr)

    def clear_leftover(self, path, root):
        """_clear_leftover under the repo lock."""
        with self.repo_lock():
            return self._clear_leftover(path, root)

    def remove_worktree(self, path):
        with self.repo_lock():
            self._remove_worktree(path)

    def _remove_worktree(self, path):
        if os.path.exists(path):
            self.run("worktree", "remove", "--force", path, check=False)
        self.run("worktree", "prune", check=False)

    @contextlib.contextmanager
    def repo_lock(self):
        """One lock per repository, across processes, for what changes the worktree registry
        (add / remove / prune) and for what reads every worktree's HEAD (the connectivity check
        of fetch). git does not exclude them: a prune can delete another process's half-made
        .git/worktrees/<name>, an add can be read ("failed to read .../commondir"), and a fetch
        that reads the placeholder HEAD of an add or remove in flight fails ("bad object
        worktrees/<name>/HEAD"). Wrap single git commands only, never a merge or a test run."""
        common = self.out("rev-parse", "--path-format=absolute", "--git-common-dir")
        try:
            fh = open(os.path.join(common, "devloop-repo.lock"), "a")
            fcntl.flock(fh, fcntl.LOCK_EX)
        except OSError as exc:
            raise GitError("cannot lock worktrees of %s: %s" % (common, exc))
        try:
            yield
        finally:
            fh.close()
