"""Tick steps 3 and 4: starting ready tickets' issuers in their open groups (adopting tickets
written before groups existed), and one memory_keeper at a time."""

import os
import sys
import time

from core import availability, chain, cooldown, memory, osx, ticketlock
from core import dag as dagmod
from core.config import Config, aggressive_parallel_now
from core.pool import close_pages, event, leave_group, new_group, page_in

from .common import LOOP, Stop

STEPPED_ASIDE = 5                   # auto_fixer exit: another fixer of the group held its lock


class DispatchMixin:
    """Controller steps 3 (dispatch) and 4 (memory); mixed into ticket_controller.Controller."""

    def consolidate(self, snap):
        """At most one memory_keeper per project, for the memory file that waited longest (#49):
        a keeper recorded in memory/state.json 'job' whose stamp is alive, or that holds the keeper
        lock, is adopted; while any keeper holds the lock (one a cleared or replaced record no
        longer names exits at its next wait step) none is started beside it."""
        job = (snap.memory_state or {}).get("job")
        proc = self.children.get("keeper")
        if proc is not None and proc.poll() is None:
            return True
        if proc is None and job and (not osx.stamp_dead(job.get("stamp"), grace_seconds=6 * 3600)
                                     or ticketlock.keeper_held(self.cfg)):
            return True                         # adopted keeper, still alive
        if proc is not None or job:
            self.children.pop("keeper", None)
            self._keeper_job(None)
        if ticketlock.keeper_held(self.cfg):
            return True                         # an unrecorded keeper still runs: it exits on its own
        if not self.rules.consolidate:
            return False                        # D-114: explore collects lessons and leaves them waiting
        due = memory.due(snap, cfg=self.cfg)
        if (not due or self.memory_short() is not None or self.restart_to is not None or self.blocked_by
                or self.sandbox_why is not None):
            return False                        # D-146 / #48: no keeper starts while the project is not runnable
        layer, name = due[0]
        argv = ["python3", os.path.join(LOOP, "memory_keeper.py"), "--layer", layer, "--name", name]
        log = os.path.join(self.cfg.runs_dir("memory"), "keeper.log")
        proc = osx.spawn(argv, cwd=self.cfg.root, env=self.cfg.env(), log_path=log)
        self.children["keeper"] = proc
        self._keeper_job({"path": memory.rel(layer, name), "stamp": {
            "pid": proc.pid, "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()}})
        return True

    def _keeper_job(self, job):
        def change(tx):
            state = dict(tx.data.memory_state or {})
            state["job"] = job
            tx.write("memory/state.json", state)
        self.pool.update(change, "memory: keeper %s" % ("started" if job else "done"))

    def dispatch(self, snap):
        if self.blocked_now(snap):
            return 0                            # D-146: no ticket starts until the project is repaired
        if self.adopt(snap):
            snap = self.pool.snapshot()
        self.merge_late(snap)                   # before the restart check: an issuer may wait for it
        if self.restart_to is not None:
            return 0                            # #227: no new issuer while a restart on new code waits
        if self.sandbox_why is not None:
            return 0                            # #48: no agent can start (devloop.sandbox, its env page)
        running = sum(1 for t in snap.tickets.values() if t.get("state") == "running")
        room = self.cfg.max_parallel - running
        started = 0
        chain_order = chain.order(snap)
        rank = {gid: n for n, gid in enumerate(chain_order)}
        # #66: with devloop.aggressive_parallel false (read again at this pass) only the chain's first
        # group starts tickets; starting one does not change the chain's order. #75: and only once
        # its integration branch carries main (merge_first)
        head = None if self.parallel_now(fresh=True) else (chain_order[0] if chain_order else None)
        blocked = head is not None and self.merge_first(snap, head)
        order = sorted(dagmod.topo(snap.dag),
                       key=lambda i: rank.get((snap.tickets.get(i) or {}).get("group") or "", len(rank)))
        for ident in order:
            if room <= 0:
                break
            t = snap.tickets.get(ident)
            if not t or t.get("state") != "ready":
                continue
            g = snap.groups.get(t.get("group") or "")
            if not g or g.get("state") != "open" or not self.can_start_now(snap, ident, g):
                continue
            if head is not None and g["id"] != head:
                continue                       # #66: waits for every earlier group to land or be cancelled
            if blocked:
                continue                       # #75: main is merged into its branch first
            if self.held(t, self.chains_now(snap), time.time()) is not None:
                continue                       # its role's chain is wholly parked: no place taken
            if ticketlock.held(self.cfg, ident):
                continue                       # its last issuer has not exited yet: a later tick starts it
            if self.memory_short() is not None:
                break                          # #145: no new issuer while memory is short
            self.make_branch(g)
            self.start_issuer(ident, g["id"])
            snap = self.pool.snapshot()
            room -= 1
            started += 1
        return started

    def merge_first(self, snap, gid):
        """#75 (devloop.aggressive_parallel false): True when the tickets of open group `gid`, whose
        turn has come, must not start now because its integration branch exists and lacks main.
        Then main is merged into it first, by the merge step (auto_fixer --merge-main, a group job
        of kind "merge", the merger and its gate on a conflict, #74), started here once nothing of
        the group runs and a ready member could start; while that job runs, or while the main
        session settles the page of a merge of this same main sha (`merge_wait`), no ticket of the
        group starts. A branch that got main another way (by hand) drops `merge_wait`. Not in a
        phase without a fixer (D-114: no merge step; tickets start as before)."""
        g = snap.groups.get(gid)
        if not g or g.get("state") != "open" or not g.get("branch") or not self.rules.fixer:
            return False
        head, main_sha = self.repo.sha("refs/heads/" + g["branch"]), self.repo.sha(self.cfg.main_branch)
        if not head or not main_sha or self.repo.is_ancestor(main_sha, head):
            if g.get("merge_wait"):
                self.set_group(gid, None, "%s carries %s now: its tickets may start" % (
                    g["branch"], self.cfg.main_branch), drop=("merge_wait",))
            return False
        if g.get("job") or g.get("merge_wait") == main_sha:
            return True
        members = [snap.tickets.get(i) or {} for i in g.get("members") or []]
        if any(t.get("state") == "running" for t in members):
            return True                        # started before; the merge waits until it ends
        if not any(t.get("state") == "ready" and t.get("group") == gid
                   and self.can_start_now(snap, t.get("id"), g, need_main=False) for t in members):
            return True                        # nothing would start: nothing to merge for yet
        if (self.memory_short() is not None or self.restart_to is not None or self.sandbox_why is not None
                or ticketlock.fixer_held(self.cfg, gid)):
            return True
        self.start_merge(gid, main_sha)
        return True

    def merge_late(self, snap):
        """#109 (devloop.aggressive_parallel true): start the merge step for each open group whose branch
        lacks a main that follow_main could not merge (a conflict, or a merge the merger must review),
        while its tickets run: until main is in, none of them is merged (the issuer's wait_for_main).
        Not twice for one main sha the main session has the page of (`merge_wait`)."""
        if not self.parallel_now() or not self.rules.fixer or self.memory_short() is not None \
                or self.sandbox_why is not None:
            return
        main_sha = self.repo.sha(self.cfg.main_branch)
        for g in snap.groups.values():
            if (g.get("state") == "open" and not g.get("job") and main_sha and g.get("main_tried") == main_sha
                    and g.get("main_how") in ("conflict", "review") and g.get("merge_wait") != main_sha
                    and not self.has_main(g) and not ticketlock.fixer_held(self.cfg, g["id"])):
                self.start_merge(g["id"], main_sha)

    def start_merge(self, gid, main_sha):
        """#75: the merge step for open group gid: auto_fixer --merge-main main_sha, a group job of
        kind "merge" (after_merge reads what it left)."""
        argv = ["python3", os.path.join(LOOP, "auto_fixer.py"), "--group", gid, "--merge-main", main_sha]
        self._start_job(gid, "merge", argv, None, before="%s %s is merged into its branch before its tickets "
                        "start (#75)" % (self.cfg.main_branch, main_sha[:12]), drop=("merge_wait",),
                        merging_main=main_sha)

    def after_merge(self, gid, rc):
        """#75: what the merge job of open group gid left. The branch carries the main sha it was
        given: done. Exit 3 (the main session's page is written) and 86 (an env page is written):
        `merge_wait` holds that sha, so no ticket of the group starts until the main session
        answers (`actl tickets ready gN [--note ...]` drops it) or main moves on. Stepped aside
        (5), interrupted (4) or gone without a code: tried again at a later tick. Any other exit:
        `merge_wait` and an env page naming the log."""
        g = self.pool.snapshot().groups.get(gid) or {}
        main_sha = g.get("merging_main")
        head = self.repo.sha("refs/heads/" + g["branch"]) if g.get("branch") else None
        if main_sha and head and self.repo.is_ancestor(main_sha, head):
            self.set_group(gid, None, "%s %s merged into %s before its tickets start" % (
                self.cfg.main_branch, main_sha[:12], g.get("branch")), job=None, drop=("merging_main", "merge_wait"))
            return
        if rc in (STEPPED_ASIDE, 4, None):
            self.set_group(gid, None, "the merge of %s into %s ended (rc %s) before it merged; it is tried again"
                           % (self.cfg.main_branch, g.get("branch"), "unknown" if rc is None else rc),
                           job=None, drop=("merging_main",))
            return
        why = "the merge of %s %s into %s did not merge (rc %s)" % (
            self.cfg.main_branch, (main_sha or "?")[:12], g.get("branch"), rc)
        page = None
        if rc not in (3, 86):
            text = ("group %s: %s: %s. Its tickets do not start until its branch carries %s: fix the cause, "
                    "then `actl tickets ready %s` (the merge runs again), or merge %s into %s by hand."
                    % (gid, why, self._fixer_log_tail(gid, "merge"), self.cfg.main_branch, gid,
                       self.cfg.main_branch, g.get("branch")))
            page = lambda tx: page_in(tx, "env", gid, text)    # noqa: E731
        self.set_group(gid, None, why + "; its tickets wait for the main session", job=None,
                       drop=("merging_main",), merge_wait=main_sha, page=page)

    def parallel_now(self, fresh=False):
        """#66: devloop.aggressive_parallel as board/config.json has it now (core.config.
        aggressive_parallel_now), read at most once per tick (tick() clears it) unless `fresh`."""
        if fresh or getattr(self, "_parallel_now", None) is None:
            self._parallel_now = aggressive_parallel_now(self.cfg)
        return self._parallel_now

    def may_start_in(self, snap, gid):
        """#66: tickets of group gid may start now as far as devloop.aggressive_parallel goes: it is
        true, or no earlier group in the chain is left that is not landed or cancelled."""
        return self.parallel_now() or chain.start_wait(snap, gid) is None

    @staticmethod
    def adoptable(data, ident):
        """A ready ticket written without a 'group' field (before groups existed) whose every
        dependency is landed, running or merged, or ready and a member of an open group. A ticket
        that left a group, or whose group is not open, waits for the main session (D-097 3)."""
        t = data.tickets.get(ident) or {}
        if t.get("state") != "ready" or "group" in t:
            return False
        for d in dagmod.deps(data.dag, ident):
            dt = data.tickets.get(d)
            if dt is None:
                return False
            if dt.get("state") in ("landed", "running", "merged"):
                continue
            dg = data.groups.get(dt.get("group") or "")
            if (dt.get("state") == "ready" and dg and dg.get("state") == "open"
                    and d in (dg.get("members") or [])):
                continue
            return False
        return True

    def adopt(self, snap):
        """Each adoptable ticket, in ticket-id order, leaves its old group and becomes the only
        member of a new group at the end of the chain; one pool write. Returns the ids adopted."""
        if not any(self.adoptable(snap, i) for i in snap.tickets):
            return []

        def change(tx):
            done = []
            for ident in sorted(tx.data.tickets, key=dagmod._order_key):
                if not self.adoptable(tx.data, ident):
                    continue
                leave_group(tx, tx.ticket(ident))
                new_group(tx, [ident], "opened for #%s, which had no open group" % ident)
                done.append(ident)
            return done
        return self.pool.update(change, "groups: a group of its own for tickets with none")

    def main_ok(self, group):
        """The group's branch contains main or does not exist yet."""
        return not self.repo.sha("refs/heads/" + group["branch"]) or self.has_main(group)

    def can_start_now(self, data, ident, group, need_main=True):
        """Every dependency is landed or merged in this group, and, with a landed one, main_ok
        (not asked without `need_main`)."""
        landed = False
        for d in dagmod.deps(data.dag, ident):
            dt = data.tickets.get(d) or {}
            if dt.get("state") == "landed":
                landed = True
            elif not (dt.get("state") == "merged" and dt.get("group") == group["id"]):
                return False
        return not landed or not need_main or self.main_ok(group)

    def can_still_start(self, data, ident, group, seen=()):
        """Every dependency is landed, or ready, running or merged in this group or in a group
        earlier in chain.order, or stuck in such a group that is open (it waits for the decision,
        D-097), and, with a landed one, main_ok. A ready dependency counts only while it can
        itself still start: its own group is open and its own dependencies pass this same test
        (a dependency cycle never does)."""
        if ident in seen:
            return False
        seen = (*seen, ident)
        gid, landed, chain_order = group["id"], False, chain.order(data)
        for d in dagmod.deps(data.dag, ident):
            dt = data.tickets.get(d) or {}
            if dt.get("state") == "landed":
                landed = True
                continue
            dgid = dt.get("group") or ""
            dg = data.groups.get(dgid)
            if ((dt.get("state") in ("ready", "running", "merged")
                 or (dt.get("state") == "stuck" and (dg or {}).get("state") == "open")) and dg
                    and (dgid == gid or (dgid in chain_order and gid in chain_order
                                         and chain_order.index(dgid) < chain_order.index(gid)))):
                if dt.get("state") == "ready" and not (
                        dg.get("state") == "open" and self.can_still_start(data, d, dg, seen)):
                    return False
                continue
            return False
        return not landed or self.main_ok(group) or self.main_merged_first()

    def main_merged_first(self):
        """#75: devloop.aggressive_parallel is false in a phase with a fixer, so a group's branch
        that lacks main gets it by the merge step before its tickets start (merge_first)."""
        return self.rules.fixer and not self.parallel_now()

    def open_has_work(self, snap, g):
        """tick(): an open group is work while a member runs or a ready member can start now; a
        held member (held()) only while one of its records is a quota or no_credit record cooling
        into the future (its reset or re-check comes; a login park waits for a human). A ready member
        of a group that waits for its turn in the chain (may_start_in, #66) is no work."""
        turn = None
        waits = self.merge_waits(g)
        for i in g.get("members") or []:
            t = snap.tickets.get(i) or {}
            if t.get("state") == "running":
                return True
            if waits:
                continue                       # #75: no ticket starts until the main session answers
            if t.get("state") == "ready" and t.get("group") == g["id"] and self.can_start_now(snap, i, g):
                if turn is None:
                    turn = self.may_start_in(snap, g["id"])
                if not turn:
                    continue
                recs = self.held(t, self.chains_now(snap), time.time())
                if recs is None or any(rec.get("state") in ("quota", "no_credit") for _, rec in recs):
                    return True
        return False

    def merge_waits(self, g):
        """#75: True while open group g waits for the main session's answer to the page of the merge
        of main before its tickets (`merge_wait` is main's sha and its branch still lacks it)."""
        if not g.get("merge_wait") or not g.get("branch"):
            return False
        head, main_sha = self.repo.sha("refs/heads/" + g["branch"]), self.repo.sha(self.cfg.main_branch)
        return bool(head and main_sha and g["merge_wait"] == main_sha and not self.repo.is_ancestor(main_sha, head))

    @staticmethod
    def held(t, cfg_now, now):
        """A ready ticket whose 'parked' mark names a role every command of which `cfg_now` gives
        is blocked in the cooldown file at `now` (after devloop.availability dropped what its usable
        rows clear, core/availability.py) or by a "usable": false command row of the probe
        (availability.row_block): [(argv, record)] in chain order. None when it is not held (no
        mark, no config, or a role with no usable chain)."""
        mark = t.get("parked")
        role = mark.get("role") if isinstance(mark, dict) else None
        if t.get("state") != "ready" or not isinstance(role, str) or cfg_now is None:
            return None
        try:
            argvs = cfg_now.agent_chain(role)
        except osx.OSFailure:
            return None
        probed = availability.lookup(cfg_now)   # #53: a usable probe row frees a held ticket's chain (cached)
        availability.refresh(cfg_now, probed)
        rows = availability.rows_of(probed)
        retry = getattr(cfg_now, "quota_retry_seconds", None) or 1800
        recs = [(argv, cooldown.blocking(argv, now) or availability.row_block(rows, argv, now, retry))
                for argv in argvs]
        return None if any(rec is None for _, rec in recs) else recs

    def chains_now(self, snap):
        """board/config.json read again once per tick when a ready ticket has a 'parked' mark (its
        chains decide held()); self.cfg when none has one or the file cannot be read."""
        if not any(t.get("state") == "ready" and t.get("parked") for t in snap.tickets.values()):
            return self.cfg
        if self._chains_now is None:
            try:
                self._chains_now = Config(self.cfg.root)
            except osx.OSFailure:
                self._chains_now = self.cfg
        return self._chains_now

    def has_main(self, group):
        """Is main an ancestor of the group's branch?"""
        return self.repo.is_ancestor(self.cfg.main_branch, "refs/heads/" + group["branch"])

    def make_branch(self, g):
        """Right before the first start: the group's branch from main's current sha ('base')."""
        if self.repo.sha("refs/heads/" + g["branch"]):
            return
        main = self.cfg.main_branch
        base = self.repo.sha(main)
        if not base:
            raise Stop(2, "no %s branch in %s" % (main, self.cfg.root))
        self.repo.run("branch", g["branch"], base)
        self.set_group(g["id"], None, "branch %s made from %s %s" % (g["branch"], main, base[:12]), base=base)

    def start_issuer(self, ident, gid):
        branch = "int/" + gid

        def change(tx):
            t = tx.ticket(ident)
            if (t.get("state") != "ready" or t.get("group") != gid   # moved since the snapshot (audit F6)
                    or tx.data.groups[gid].get("state") != "open"):
                return False
            t["state"], t["group"], t["target"], t["run"] = "running", gid, branch, None
            t["claimed_at"] = osx.now()
            t.pop("parked", None)
            event(t, "dispatched", target=branch)
            tx.put_ticket(t)
            close_pages(tx, ident, "superseded")
            g = tx.data.groups[gid]
            if ident not in g["members"]:
                g["members"].append(ident)
                tx.put_group(g)
            return True
        if not self.pool.update(change, "#%s: dispatched to %s" % (ident, branch)):
            return
        log = os.path.join(self.cfg.runs_dir(ident), "issuer.log")
        argv = ["python3", os.path.join(LOOP, "ticket_issuer.py"), "--id", ident, "--target", branch]
        try:
            self.children["issuer:" + ident] = osx.spawn(argv, cwd=self.cfg.root, env=self.cfg.env(),
                                                         log_path=log)
        except osx.OSFailure as exc:
            self._release_orphan(ident)
            if not self.forever:
                raise Stop(2, "cannot start ticket_issuer: %s" % exc)
            # --forever: the ticket is ready again and the next tick tries again; one unread page
            # says so instead of an exit a service manager answers with a restart (audit F4)
            why = "cannot start ticket_issuer for #%s: %s" % (ident, exc)
            print("ticket_controller: %s; trying again at the next tick" % why, file=sys.stderr)
            self.pool.report("env", "controller", "%s\nthe --forever controller goes on and tries again at "
                             "every tick" % why, once=True)
