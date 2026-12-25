"""The ticket pool: a git repository that holds the only state of the loop.

    tickets/<id>.json   one ticket
    dag.json            {"tickets": {"<id>": {"depends_on": [...]}}}
    release.json        the release pause switch (core/release_pause.py; release_switch.py writes it)
    phase.json          the project phase in force, once `actl phase set` ran (core/phase.py)
    groups/<gid>.json   one integration branch (= one PR); a ticket's group is written when it is
                        opened (new_group) and the controller only follows it
    inbox/<name>.json   reports for the main session
    memory/inbox/<name>.json   lessons waiting to be consolidated; memory/state.json
    memory/discussions/<name>.md   records of two-model consolidations
The memory files themselves (role/model/project) are not pool data: they live in the folder
devloop.memory names (D-109: by default <root>/.devloop/memory, a local repository of its own) and
core/memory.py reads and writes them.

Rules (D-079): read = sync first; write = change, commit, push; a write counts only once the push
succeeded. A rejected push throws the local commit away, re-reads, and applies the change again,
so a change is a function ("how to change"), never a saved diff. Processes on one machine share
the working copy under an flock; processes on different machines meet at the remote.

Reads are cached per process, keyed by the pool's HEAD sha (#40): while HEAD has not moved, a
read returns a copy of the last parse. A loop that calls begin_tick() at the start of each pass
(the controller) syncs with the remote on the first read of the pass only; writes always sync.
"""

import fcntl
import json
import os
import random
import re
import time

from . import chain, osx, pages
from .gitx import Git, GitError

BUSY = object()   # Pool.peek(): a write holds the pool lock

TICKET_STATES = ("ready", "running", "merged", "landed", "stuck", "cancelled")
STATE_SHOWN = {"merged": "功能完成", "landed": "驗證完成"}
GROUP_STATES = ("open", "pr", "fixing", "verified", "landed", "stuck", "cancelled")


def shown_state(state):
    """The label people see for a stored ticket state; the state itself when it has none."""
    return STATE_SHOWN.get(state, state)



def _backoff(seconds):
    """The wait between push retries; its own name so a test can count only these waits."""
    time.sleep(seconds)

class PoolError(osx.OSFailure):
    pass


GC_EVERY = 200          # the pool runs `git gc --auto` after about this many of its own commits


class Pool:
    def __init__(self, path, branch="main", remote="origin", tries=8, notify=None, root=None):
        self.path = os.path.abspath(path)
        self.branch = branch
        self.remote_name = remote
        self.tries = tries
        self.git = Git(self.path, timeout=120)
        self._remote = None
        self.notify = notify  # (shell command, cwd, log path) or None
        self.root = root  # realpath of the project root that uses this pool, or None (no record)
        self._cache = None  # (HEAD sha, parsed data) of the last read; callers only get copies
        self._tick_synced = None  # None: every read syncs; False/True: a tick began / has synced
        if root is not None and os.path.isdir(os.path.join(self.path, ".git")):
            self._check_root()

    # ------------------------------------------------------------ owner record

    def _root_record(self):
        # Local to this clone (inside .git, never committed): a pool with a remote is shared by
        # machines whose project roots differ.
        return os.path.join(self.path, ".git", "devloop-root")

    def _check_root(self):
        """Adopt the pool for self.root when it has no record; refuse it when another root has it."""
        record = self._root_record()
        try:
            with open(record) as fh:
                recorded = fh.read().strip()
        except (OSError, UnicodeDecodeError):
            recorded = ""
        if not recorded:
            osx.atomic_write(record, self.root + "\n")
        elif recorded != self.root:
            raise PoolError(
                "the pool %s is recorded for the project at %s (%s), not for %s: two projects must not "
                "share a pool; set devloop.pool in %s/board/config.json to a pool of its own, or remove "
                "%s if %s is that project moved"
                % (self.path, recorded, record, self.root, self.root, record, self.root))

    # ------------------------------------------------------------ setup

    def init(self):
        """Create an empty pool repository if there is none."""
        osx.makedirs(self.path)
        if not os.path.exists(os.path.join(self.path, ".git")):
            self.git.run("init", "-q", "-b", self.branch)
            self.git.run("config", "user.name", "KeepDAG")
            self.git.run("config", "user.email", "keepdag@localhost")
            if self.root is not None:
                osx.atomic_write(self._root_record(), self.root + "\n")
        for sub in ("tickets", "groups", "inbox", "memory/inbox"):
            osx.makedirs(os.path.join(self.path, sub))
            keep = os.path.join(self.path, sub, ".keep")
            if not os.path.exists(keep):
                osx.atomic_write(keep, "")
        if not os.path.exists(os.path.join(self.path, "dag.json")):
            osx.write_json(os.path.join(self.path, "dag.json"), {"tickets": {}})
        self.git.run("add", "-A")
        if self.git.run("diff", "--cached", "--quiet", check=False).rc != 0:
            self.git.run("commit", "-q", "-m", "pool: init")
        return self

    def exists(self):
        return os.path.isfile(os.path.join(self.path, "dag.json"))

    @property
    def remote(self):
        if self._remote is None:
            self._remote = bool(self.remote_name) and self.git.has_remote(self.remote_name)
        return self._remote

    # ------------------------------------------------------------ locking

    def _lock(self):
        lock_path = os.path.join(self.path, ".git", "devloop-pool.lock")
        try:
            fh = open(lock_path, "a")
            fcntl.flock(fh, fcntl.LOCK_EX)
        except OSError as exc:
            raise PoolError(osx.explain(exc, "cannot lock pool %s" % self.path))
        return fh

    def _sync_locked(self):
        if not self.remote:
            # what `reset --hard HEAD` does to the files, without its line in the reflog at every read
            self.git.run("read-tree", "--reset", "-u", "HEAD")
            return
        self.git.run("fetch", "-q", self.remote_name, self.branch)
        upstream = "%s/%s" % (self.remote_name, self.branch)
        if self.git.sha(upstream):
            self.git.run("reset", "-q", "--hard", upstream)

    # ------------------------------------------------------------ reading

    def begin_tick(self):
        """Start a loop pass: the next snapshot() syncs, later ones in the pass read the local copy
        (which still shows every write made through this clone). Writes always sync."""
        self._tick_synced = False

    def snapshot(self):
        """Sync (once per tick after begin_tick()), then read everything. Returns a Snapshot (plain data)."""
        if not self.exists():
            raise PoolError("no ticket pool at %s - run `python3 devloop/tickets.py init`" % self.path)
        fh = self._lock()
        try:
            if self._tick_synced is not True:
                self._sync_locked()
                if self._tick_synced is False:
                    self._tick_synced = True
            return Snapshot(self._read_cached())
        finally:
            fh.close()

    def _read_cached(self):
        """_read_all() for the current HEAD, parsed once per HEAD; the caller gets its own copy."""
        head = self.git.sha("HEAD")
        if head is None or self._cache is None or self._cache[0] != head:
            self._cache = None
            data = self._read_all()
            if head is None:
                return data
            self._cache = (head, data)
        return _copy(self._cache[1])

    def _read_all(self):
        data = {"dag": self._read("dag.json", {"tickets": {}}), "tickets": {}, "groups": {}, "inbox": {},
                "lessons": {}, "memory_state": self._read("memory/state.json", {}),
                "release": self._read("release.json", {}), "phase": self._read("phase.json", {})}
        folders = {"tickets": "tickets", "groups": "groups", "inbox": "inbox", "lessons": "memory/inbox"}
        for kind, folder_rel in folders.items():
            folder = os.path.join(self.path, folder_rel)
            try:
                names = sorted(os.listdir(folder))
            except FileNotFoundError:
                names = []
            for name in names:
                if name.endswith(".json"):
                    data[kind][name[:-5]] = self._read(os.path.join(folder_rel, name), {})
        return data

    def _read(self, rel, default):
        return osx.read_json(os.path.join(self.path, rel), default)

    def peek(self, rel, default=None):
        """One pool file of the local checkout as it stands, without a sync, or BUSY while a write
        holds the pool lock: a write puts its files in place before it commits, and a writer
        stopped in between leaves files the next sync throws away (`reset --hard`)."""
        try:
            fh = open(os.path.join(self.path, ".git", "devloop-pool.lock"), "a")
        except OSError as exc:
            raise osx.OSFailure(osx.explain(exc, "cannot open the pool lock %s" % self.path))
        try:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return BUSY
            return self._read(rel, default)
        finally:
            fh.close()

    # ------------------------------------------------------------ writing

    def update(self, change, message):
        """Apply `change(tx)` and make it durable. `tx` reads and writes pool files.

        Returns whatever `change` returned. `change` may run more than once (after a rejected
        push it runs again on fresh data), so it must only touch the pool through `tx`.
        """
        fh = self._lock()
        try:
            last = None
            for attempt in range(self.tries):
                if attempt:     # another clone won the race: back off a little before the next try
                    _backoff(min(0.1 * 2 ** attempt, 2.0) * (0.5 + random.random()))
                self._sync_locked()
                tx = Tx(self)
                result = change(tx)
                _stamp_subjects(tx)
                if not tx.touched:
                    return result
                self.git.run("add", "-A")
                if self.git.run("diff", "--cached", "--quiet", check=False).rc == 0:
                    return result
                self.git.run("commit", "-q", "-m", message)
                self._count_commit()
                if not self.remote:
                    self._notify_paged(tx)
                    return result
                res = self.git.run("push", "-q", self.remote_name,
                                   "HEAD:refs/heads/" + self.branch, check=False)
                if res.ok:
                    self._notify_paged(tx)
                    return result
                last = (res.err or res.out).strip()
                if "rejected" not in last and "fetch first" not in last and "non-fast-forward" not in last:
                    self.git.run("reset", "-q", "--hard", "HEAD~1", check=False)
                    raise PoolError("pool push failed (not a race): %s" % last.splitlines()[-1:])
            raise PoolError("pool push kept being rejected after %d tries: %s" % (self.tries, last))
        except GitError as exc:
            self._cache = None
            raise PoolError(str(exc))
        except BaseException:
            self._cache = None  # a failed change may leave files that HEAD does not name
            raise
        finally:
            fh.close()

    def _count_commit(self):
        """Count this clone's commits in .git/devloop-commits; every GC_EVERY of them run
        `git gc --auto` (a pool commits on every change, and loose objects pile up). Best effort."""
        path = os.path.join(self.path, ".git", "devloop-commits")
        try:
            with open(path) as fh:
                n = int(fh.read().strip() or 0)
        except (OSError, ValueError):
            n = 0
        n += 1
        if n >= GC_EVERY:
            self.git.run("gc", "--auto", "--quiet", check=False)
            n = 0
        try:
            osx.atomic_write(path, "%d\n" % n)
        except (OSError, osx.OSFailure):
            pass

    # ------------------------------------------------------------ helpers

    def report(self, kind, ref, text, once=False, **extra):
        """Leave a page for the main session (kinds: created, landed, decision, env, cancelled,
        idle - a run without --forever ended with work left). A decision or env page may pass
        question, options and recommendation (core/pages.py, built with pages.ask); pages.fit()
        clips long lines, and a set still bad keeps its valid options plus the subject kind's
        default ones, the text getting '(options repaired: <problem>)'.
        With `once`, nothing is written (and nothing pushed) while an unread page of the same kind
        and ref is in the inbox; its name is returned instead (#49). A page that belongs to a state
        change is written with page_in() inside that change instead (one commit for both)."""
        return self.update(lambda tx: page_in(tx, kind, ref, text, once=once, **extra),
                           "inbox: %s %s" % (kind, ref))

    def _notify_paged(self, tx):
        """After the commit (and push) of `tx`: notify for each decision, env or idle page it wrote."""
        if not self.notify:
            return
        for kind, ref, text, name in tx.paged:
            if kind in ("decision", "env", "idle") and (tx.data.inbox.get(name) or {}).get("audience") != MAIN:
                self._notify(kind, ref, text, name)

    def _notify(self, kind, ref, text, name):
        command, cwd, log_path = self.notify
        try:
            osx.makedirs(os.path.dirname(log_path))
            env = dict(os.environ, DEVLOOP_PAGE_KIND=str(kind), DEVLOOP_PAGE_SUBJECT=str(ref),
                       DEVLOOP_PAGE_TEXT=str(text).split("\n", 1)[0],
                       DEVLOOP_PAGE=os.path.join(self.path, "inbox", name + ".json"))
            osx.spawn(["sh", "-c", command], cwd=cwd, env=env, log_path=log_path)
        except (osx.OSFailure, OSError):
            pass

    def remind(self, hours, most):
        """Push every unread decision or env page again (through notify) when `hours` have passed
        since its last push, at most `most` times; the push times go in the row's `reminded`.
        A page whose subject is finished (pages.subject_finished: landed or cancelled, but not a
        landed group whose release failed) is not pushed again. Nothing else on the page changes.
        Returns the reminded page names."""
        if self.notify is None or hours is None:
            return []
        if not _due_reminders(self.snapshot(), hours, most, osx._epoch(osx.now())):
            return []       # nothing due: no update() (no sync under the lock, no commit)
        sent = []

        def change(tx):
            del sent[:]
            stamp = osx.now()
            clock = osx._epoch(stamp)
            for name, born, reminded in _due_reminders(tx.data, hours, most, clock):
                row = tx.data.inbox[name]
                row = dict(row, reminded=list(reminded) + [stamp])
                tx.write("inbox/%s.json" % name, row)
                minutes = int((clock - born) // 60)
                sent.append((name, row, "waiting %dh %dm (reminder %d of %d): %s" % (
                    minutes // 60, minutes % 60, len(row["reminded"]), most,
                    str(row.get("text", "")).split("\n", 1)[0])))
        self.update(change, "inbox: reminders")
        for name, row, text in sent:
            self._notify(row.get("kind"), row.get("ref"), text, name)
        return [name for name, _, _ in sent]

    def close_answered(self):
        """The controller's sweep (T-e): ack every page pages.answered() says is answered (its subject
        moved on, or a ticket was opened from its request), acked_by 'moved on' with the reason in its
        closed_note. No write when there is none. Returns the closed page names."""
        if not pages.answered_pages(self.snapshot()):
            return []

        def change(tx):
            done = []
            for name, note in pages.answered_pages(tx.data):
                row = tx.data.inbox[name]
                row.update(acked=True, acked_at=osx.now(), acked_by="moved on", closed_note=note)
                tx.write("inbox/%s.json" % name, row)
                done.append(name)
            return done
        return self.update(change, "inbox: answered pages closed")


def _stamp_subjects(tx):
    """Before the commit of `tx`: each decision page it wrote about a ticket or group records what
    that subject waits on (pages.subject_waits, after the whole change), so the sweep can tell
    later that the subject moved on (pages.answered)."""
    for kind, ref, _, name in tx.paged:
        row = tx.data.inbox.get(name)
        waits = pages.subject_waits(tx.data, ref) if kind == "decision" else None
        if row is not None and waits is not None and row.get("subject_waits") != waits:
            tx.write("inbox/%s.json" % name, dict(row, subject_waits=waits))


def _due_reminders(data, hours, most, clock):
    """[(name, born epoch, reminded stamps)] of the unread decision and env pages of `data` (a
    Snapshot) whose next reminder is due at `clock` and whose subject is not done (remind())."""
    due = []
    inbox = data.inbox
    for name in sorted(inbox):
        row = inbox[name]
        if row.get("kind") not in ("decision", "env") or row.get("acked") is True or row.get("audience") == MAIN:
            continue
        if str(row.get("ref")) == "request" and pages.request_settled(data, name, row):
            continue
        if pages.subject_finished(data, row):
            continue
        reminded = row.get("reminded") or []
        if len(reminded) >= most:
            continue
        try:
            born = osx._epoch(row.get("at"))
            last = osx._epoch(reminded[-1]) if reminded else born
        except (TypeError, ValueError):
            continue
        if clock - last < hours * 3600:
            continue
        due.append((name, born, reminded))
    return due


# Issue #67: a page with audience MAIN is the main session's to settle (an engineering problem such
# as a merge the merger could not combine): it is in the inbox like any page, but the notify
# command (a push to the user) and its reminders skip it.
MAIN = "main"


def page_in(tx, kind, ref, text, once=False, **extra):
    """Write one page (Pool.report's rules: options fitted, `once`) inside the caller's change(tx),
    so a state change and the page that tells of it are one commit: no crash can leave the one
    without the other (audit F3). The notify command runs after that commit. Returns the page's
    name (with `once` and an unread page of the same kind and ref: that page's name, nothing written)."""
    extra = dict(extra)
    if any(k in extra for k in pages.KEYS):
        keys, bad = pages.fit(kind, ref, extra, tx.data.groups.get(str(ref)))
        for k in pages.KEYS:
            extra.pop(k, None)
        extra.update(keys)
        if bad:
            text = "%s%s(options %s: %s)" % (text, "" if str(text).endswith("\n") else "\n",
                                             "repaired" if keys else "dropped", bad)
    if once:
        for name, row in sorted(tx.data.inbox.items()):
            if row.get("kind") == kind and str(row.get("ref")) == str(ref) and not row.get("acked"):
                return name
    # the file name has '_' for every '/' of the ref (an account id, #188); the row keeps the ref
    base = "%s-%s-%s" % (osx.now().replace(":", "").replace("-", ""), kind, str(ref).replace("/", "_"))
    # two pages of one kind and ref in the same second must not overwrite each other
    name, n = base, 1
    while name in tx.data.inbox:
        n += 1
        name = "%s-%d" % (base, n)
    row = {"kind": kind, "ref": ref, "text": text, "at": osx.now(), "acked": False}
    row.update(extra)
    tx.write("inbox/%s.json" % name, row)
    tx.paged.append((kind, ref, text, name))
    return name


class Tx:
    """What a change function may do: read and write pool files, nothing else. `touched` says
    whether it wrote or deleted anything (a change that touched nothing commits nothing).
    `paged` lists the pages page_in() wrote in it, for the notify after the commit."""

    def __init__(self, pool):
        self.pool = pool
        self.data = Snapshot(pool._read_cached())
        self.touched = False
        self.paged = []

    def write(self, rel, obj):
        self.touched = True
        osx.write_json(os.path.join(self.pool.path, rel), obj)
        self._refresh(rel, obj)

    def write_text(self, rel, text):
        self.touched = True
        osx.atomic_write(os.path.join(self.pool.path, rel), text)

    def delete(self, rel):
        self.touched = True
        try:
            os.unlink(os.path.join(self.pool.path, rel))
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise PoolError(osx.explain(exc, "cannot delete %s" % rel))

    def ticket(self, ident):
        return self.data.ticket(ident)

    def put_ticket(self, ticket):
        self.write("tickets/%s.json" % ticket["id"], ticket)

    def put_group(self, group):
        self.write("groups/%s.json" % group["id"], group)

    def put_dag(self, dag):
        self.write("dag.json", dag)

    def _refresh(self, rel, obj):
        if rel == "dag.json":
            self.data.raw["dag"] = obj
            return
        if rel == "memory/state.json":
            self.data.raw["memory_state"] = obj
            return
        if rel in ("release.json", "phase.json"):
            self.data.raw[rel[:-5]] = obj
            return
        folder, name = rel.rsplit("/", 1)
        kind = {"memory/inbox": "lessons"}.get(folder, folder)
        self.data.raw.setdefault(kind, {})[name[:-5]] = obj


def _copy(obj):
    """A deep copy of parsed JSON (dicts, lists, scalars), faster than copy.deepcopy."""
    if isinstance(obj, dict):
        return {k: _copy(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_copy(v) for v in obj]
    return obj


class Snapshot:
    """Plain pool data."""

    def __init__(self, raw):
        self.raw = raw

    @property
    def dag(self):
        return self.raw["dag"].setdefault("tickets", {})

    @property
    def tickets(self):
        return self.raw["tickets"]

    @property
    def groups(self):
        return self.raw["groups"]

    @property
    def inbox(self):
        return self.raw["inbox"]

    @property
    def lessons(self):
        return self.raw["lessons"]

    @property
    def memory_state(self):
        return self.raw["memory_state"]

    def ticket(self, ident):
        found = self.tickets.get(str(ident))
        if found is None:
            raise PoolError("no ticket %s in the pool" % ident)
        return found

    def next_ticket_id(self):
        nums = [int(k) for k in self.tickets if re.fullmatch(r"\d+", k)]
        nums += [int(k) for k in self.dag if re.fullmatch(r"\d+", k)]
        floor = self.raw["dag"].get("first_ticket_id")   # a pool restarted after a loss skips the old numbers
        floor = floor if isinstance(floor, int) and not isinstance(floor, bool) and floor > 0 else 1
        return str(max(max(nums) + 1 if nums else 1, floor))

    def next_group_id(self):
        nums = [int(k[1:]) for k in self.groups if re.fullmatch(r"g\d+", k)]
        return "g%d" % (max(nums) + 1 if nums else 1)


FROZEN_STATES = ("merged", "landed")


def set_group_state(g, state):
    """The one write of group `g`'s state (F8): refuses (ValueError) a state GROUP_STATES does not
    name, so a typo never puts a group in a state nothing handles. Returns g. (A `queued` field that
    #81 wrote on groups is no longer written or read, D-146.)"""
    if state not in GROUP_STATES:
        raise ValueError("group %s: unknown state %r" % (g.get("id"), state))
    g["state"] = state
    return g


def frozen_reason(ident, state):
    """The one sentence that refuses to revise or reopen a merged or landed ticket (D-089), or None."""
    if state not in FROZEN_STATES:
        return None
    return ("#%s is feature complete (%s) and frozen: it cannot be revised or reopened. To overturn it, "
            "open a new ticket: actl new --request \"...\" (the new ticket may revert #%s)." % (ident, state, ident))


def frozen_cancel_reason(ident, state, gid=None):
    """The sentence that refuses to cancel a merged or landed ticket alone, or None. A merged
    ticket's commits are on its group's branch: cancelling only the ticket would leave them to land
    under a cancelled ticket, so the way out is cancelling its group (a stuck or open one)."""
    frozen = frozen_reason(ident, state)
    if frozen is None or state != "merged":
        return frozen
    group = gid or "gN"
    return ("#%s is feature complete (merged) and frozen: its commits are on %s's branch, so cancelling the "
            "ticket alone would not take them out. To drop them, cancel the group: actl tickets cancel %s "
            "--why \"...\" (a stuck or open group); to overturn it later, open a new ticket: "
            "actl new --request \"...\"." % (ident, group, group))


def frozen_refusal(ident, state, to_state, gid=None, in_target=False):
    """The one refusal of putting ticket `ident` (in `state`, of group `gid`) to `to_state`
    ('cancelled' or 'ready'), or None: frozen_cancel_reason for a cancel, frozen_reason otherwise.
    `in_target` (core.merged.in_target: its code already reached its target, the merged write
    lost) refuses a ticket in any other state the way a merged one is refused."""
    if in_target and state not in FROZEN_STATES:
        state = "merged"
    if to_state == "cancelled":
        return frozen_cancel_reason(ident, state, gid)
    return frozen_reason(ident, state)


def event(obj, what, **detail):
    """Append one line to an object's short history (kept on the object itself)."""
    row = {"at": osx.now(), "event": what}
    row.update(detail)
    obj.setdefault("history", []).append(row)
    del obj["history"][:-50]
    return obj


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def leave_group(tx, t):
    """A ticket going back to ready whose group is not open leaves that group: its group and target are
    cleared and it is removed from the group's members (one group event)."""
    gid = t.get("group")
    if not gid:
        return
    g = tx.data.groups.get(gid)
    if g and g.get("state") == "open":
        return
    t["group"] = t["target"] = None
    if g:
        g["members"] = [m for m in g.get("members") or [] if m != t["id"]]
        event(g, "member #%s left: back to ready" % t["id"])
        tx.put_group(g)


def ack_in(tx, page, by, action="ack", why="", answer_page=True):
    """Mark one inbox page answered inside the caller's change(tx): acked, acked_at, acked_by `by`
    and answer {"action", "why", "by"}. Returns the row; None when `page` is None or missing; an
    already acked row unchanged. `by` is required (osx.OSFailure naming --by when blank). A page the
    main session asked (asked_by main, `tickets ask`, #92) gets its answer page (answer_page_in) in
    the same write, unless `answer_page` is False: a late change answer (#242) writes it after the
    opener ran."""
    row = tx.data.inbox.get(page) if page else None
    if row is None or row.get("acked"):
        return row
    if not str(by or "").strip():
        raise osx.OSFailure("page %s: say who answered it with --by NAME" % page)
    answer = {"action": action, "why": why or "", "by": by}
    row.update(acked=True, acked_at=osx.now(), acked_by=by, answer=answer)
    tx.write("inbox/%s.json" % page, row)
    if row.get("asked_by") == MAIN and answer_page:
        answer_page_in(tx, page)
    return row


def answer_page_in(tx, page, follow_up=None, line=None):
    """Write, inside the caller's change(tx), the decision page for the main session (ref `answer`,
    audience main) about the answered question `page`: the question, the default, the answer and
    whether the asked subject is finished at this write, so its `tickets wait` returns. With
    `follow_up` (#242: what a late change answer opened) the row carries it and the text ends with
    `line`. Returns the page's name."""
    row = tx.data.inbox[page]
    answer, ref = row["answer"], row.get("ref")
    finished = pages.subject_finished(tx.data, {"ref": ref})
    text = "%s answered the question (%s): %s\nquestion: %s\ndefault: %s%s" % (
        answer["by"], answer["action"], "the default stands" if answer["action"] == "accept" else answer["why"],
        row.get("ask_question"), row.get("ask_default"),
        "\nits subject %s was already finished when it was answered" % ref if finished else "")
    extra = {"about": row["about"]} if "about" in row else {}
    if follow_up is not None:
        text += "\n" + line
        extra["follow_up"] = follow_up
    return page_in(tx, "decision", "answer", text, audience=MAIN, answers=page, asked_ref=ref,
                   ask_question=row.get("ask_question"), ask_default=row.get("ask_default"), answer=answer,
                   subject_finished=finished, **extra)


def close_pages(tx, ref, by, names=None, note=None):
    """Ack, inside the caller's change(tx), every unread decision or env page whose str(ref) is
    `ref` (only those named in `names` when given) as acked_by `by`, with `note` (when given) in
    its "closed_note" (why it closed, issue #79); no event. A question of the main session
    (asked_by main, #92) closes only when it is answered (ack_in). Returns their names."""
    done = []
    for name, row in sorted(tx.data.inbox.items()):
        if (row.get("kind") in ("decision", "env") and not row.get("acked") and str(row.get("ref")) == str(ref)
                and row.get("asked_by") != MAIN and (names is None or name in names)):
            row["acked"], row["acked_at"], row["acked_by"] = True, osx.now(), by
            if note:
                row["closed_note"] = note
            tx.write("inbox/%s.json" % name, row)
            done.append(name)
    return done


def new_group(tx, ids, why):
    """Write the next group with `ids` as its members and set each of those tickets' 'group' to it;
    one group event `why`. D-144: the group goes at the end of the chain by an edge, not by its
    creation time: dag.json's group_after gets {gid: [tail]}, tail being the last group of
    core/chain.order among the groups not landed or cancelled (no edge when there is none). No git:
    the controller makes the branch from main right before the first start. Returns the group id."""
    last = chain.tail(tx.data)
    gid = tx.data.next_group_id()
    if last is not None:
        dag = tx.data.raw.setdefault("dag", {})
        dag.setdefault("group_after", {})[gid] = [last]
        tx.put_dag(dag)
    g = {"id": gid, "branch": "int/" + gid, "state": "open", "members": list(ids), "fix_round": 0,
         "job": None, "created": osx.now()}
    event(g, why)
    tx.put_group(g)
    for ident in ids:
        t = tx.ticket(ident)
        t["group"] = gid
        tx.put_ticket(t)
    return gid
