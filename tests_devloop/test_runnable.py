"""D-145, D-146: devloop.aggressive_parallel (old name groups_in_parallel, default false: sequential)
and the runnable-state check shared by actl doctor and the controller (core/runnable.py): R1 the
chain has no cycle or gap, R2 (sequential) the started groups are a prefix of the chain, R3 a group
with running or merged tickets has its branch. A violation blocks the controller (no ticket,
regression or fix round starts; one env page for the main session per distinct set; it resumes
by itself once repaired) and is an error row of actl doctor."""

import io
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import config, osx, runnable  # noqa: E402
from core.config import Config  # noqa: E402
from core.gitx import Git  # noqa: E402


class Fixture(LoopCase):
    auto_chain = False      # these cases build the chain's edges (or gaps) themselves

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key)

    def group(self, gid, members, state="open", created="2026-11-21T00:00:00Z", **fields):
        g = {"id": gid, "branch": "int/" + gid, "state": state, "members": list(members),
             "fix_round": 0, "job": None, "created": created, "history": []}
        g.update(fields)
        self.pool.update(lambda tx: tx.put_group(g), "test: group %s" % gid)

    def after(self, edges):
        self.pool.update(lambda tx: tx.put_dag(dict(tx.data.raw["dag"], group_after=edges)), "test: after")

    def two(self, t1="ready", g1="open", t2="ready", g2="open", edges=None):
        """g1 (#1) and g2 (#2), no ticket dependency; g2 after g1 unless `edges` says otherwise."""
        self.add(1, group="g1", state=t1)
        self.add(2, group="g2", state=t2)
        self.group("g1", ["1"], state=g1, created="2026-11-20T00:00:00Z")
        self.group("g2", ["2"], state=g2, created="2026-11-21T00:00:00Z")
        self.after({"g2": ["g1"]} if edges is None else edges)

    def branch(self, name):
        git(self.proj, "branch", name, "main")

    def found(self, aggressive=False):
        return runnable.violations(self.snap(), Git(self.proj), "main", aggressive)

    def ctl(self, forever=True):
        import ticket_controller
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = forever
        c.issued, c.jobs = [], []
        c._start_job = lambda gid, kind, argv, out, **kw: c.jobs.append((gid, kind))
        c.start_issuer = lambda ident, gid: c.issued.append((ident, gid))
        return c

    def pages(self):
        return sorted((name, row) for name, row in self.snap().inbox.items()
                      if row.get("kind") == "env" and row.get("ref") == "runnable")


class Rules(Fixture):

    def test_r1_a_chain_of_edges_passes(self):
        self.two()
        self.assertEqual(self.found(), [])

    def test_r1_a_gap_blocks(self):
        self.two(edges={})
        found = self.found()
        self.assertEqual([(f.code, f.key) for f in found], [("R1", "gap:g1>g2")])
        self.assertIn("actl dag chain --set g1,g2", found[0].fix)

    def test_r1_a_cycle_blocks(self):
        self.two(edges={"g2": ["g1"], "g1": ["g2"]})
        self.assertIn("R1", [f.code for f in self.found()])
        self.assertTrue(any(f.key.startswith("cycle:") for f in self.found()))

    def test_r2_the_started_head_passes(self):
        self.branch("int/g1")
        self.two(t1="running")
        self.assertEqual(self.found(), [])

    def test_r2_a_started_group_behind_an_unstarted_one_blocks(self):
        """What switching from aggressive parallel back to sequential leaves: g2 ran first."""
        self.branch("int/g2")
        self.two(t2="merged")
        found = self.found()
        self.assertEqual([(f.code, f.key) for f in found], [("R2", "started:g2<g1")])
        self.assertIn("actl dag chain --set g2,g1", found[0].fix)
        self.assertEqual(self.found(aggressive=True), [], "aggressive parallel lets later groups start early")

    def test_r2_a_group_not_open_counts_as_started(self):
        self.branch("int/g2")
        self.two(t2="merged", g2="pr")
        self.assertEqual([f.code for f in self.found()], ["R2"])

    def test_r3_a_group_with_merged_tickets_has_its_branch(self):
        self.branch("int/g1")
        self.two(t1="merged")
        self.assertEqual(self.found(), [])

    def test_r3_a_missing_branch_blocks(self):
        self.two(t1="merged")
        found = self.found()
        self.assertEqual([(f.code, f.key) for f in found], [("R3", "branch:g1")])
        self.assertIn("int/g1", found[0].text)

    def test_stuck_and_merge_wait_are_legal_waits(self):
        self.two(t1="stuck", g1="stuck")
        self.assertEqual(self.found(), [])
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], state="open", merge_wait="a" * 40)),
                         "test: merge_wait")
        self.assertEqual(self.found(), [])


class Warnings(Fixture):

    def test_stale_branch_of_an_unstarted_later_group(self):
        self.branch("int/g2")
        self.two()
        self.assertEqual(runnable.warnings(self.snap(), Git(self.proj), "main"), [], "the branch carries main")
        with open(os.path.join(self.proj, "x.txt"), "w") as fh:
            fh.write("x\n")
        git(self.proj, "add", "x.txt")
        git(self.proj, "commit", "-q", "-m", "x")
        warned = runnable.warnings(self.snap(), Git(self.proj), "main")
        self.assertEqual([w.key for w in warned], ["stale:g2"])
        self.assertIn("git branch -D int/g2", warned[0].fix)

    def test_page_ready_without_group_and_a_gone_issuer(self):
        self.two(t2="cancelled", g2="cancelled")
        self.add(3, group=None)
        self.add(4, group="g1", state="running", run={"pid": 999999999, "host": osx.host(),
                                                      "boot": osx.boot_id(), "started": osx.now()})
        self.pool.report("decision", "g2", "old question")
        keys = [w.key for w in runnable.warnings(self.snap(), Git(self.proj), "main")]
        self.assertEqual([k.split(":")[0] for k in keys], ["page", "ready", "issuer"])
        self.assertIn("ready:3", keys)
        self.assertIn("issuer:4", keys)


class Controller(Fixture):

    def test_blocked_starts_nothing_and_pages_once(self):
        self.two(edges={})
        c = self.ctl()
        self.assertEqual(c.dispatch(self.snap()), 0)
        self.assertEqual(c.issued, [])
        c.dispatch(self.snap())
        c.advance_groups(self.snap())
        pages = self.pages()
        self.assertEqual(len(pages), 1, "one page per distinct set of violations")
        row = pages[0][1]
        self.assertEqual((row["audience"], row["violations"]), ("main", ["gap:g1>g2"]))
        self.assertIn("actl dag chain --set g1,g2", row["text"])
        self.pool.update(lambda tx: tx.write("inbox/%s.json" % pages[0][0], dict(row, acked=True)), "test: ack")
        c.dispatch(self.snap())
        self.assertEqual(len(self.pages()), 1, "an acked page of the same set is not written again")

    def test_a_new_set_closes_the_old_page(self):
        self.two(edges={})
        c = self.ctl()
        c.dispatch(self.snap())
        self.add(3, group="g3")
        self.group("g3", ["3"], created="2026-11-22T00:00:00Z")
        c.dispatch(self.snap())
        pages = self.pages()
        self.assertEqual(len(pages), 2)
        self.assertTrue(pages[0][1]["acked"])
        self.assertFalse(pages[1][1]["acked"])
        self.assertEqual(pages[1][1]["violations"], ["gap:g1>g2", "gap:g2>g3"])

    def test_resumes_after_repair(self):
        self.two(edges={})
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [])
        self.after({"g2": ["g1"]})
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("1", "g1")], "sequential: only the head group's ticket starts")
        page = self.pages()[0][1]
        self.assertTrue(page["acked"])
        self.assertEqual(page["acked_by"], "devloop (runnable again)")
        self.assertEqual(c.blocked_by, ())

    def test_blocked_starts_no_regression(self):
        self.branch("int/g1")
        self.two(t1="merged", g1="pr", edges={})
        c = self.ctl()
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [])
        self.after({"g2": ["g1"]})
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [("g1", "regression")])

    def test_switching_back_to_sequential_blocks(self):
        self.branch("int/g2")
        self.config(aggressive_parallel=True)
        self.two(t2="running")
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [("1", "g1")])
        self.config(aggressive_parallel=False)
        c = self.ctl()
        c.dispatch(self.snap())
        self.assertEqual(c.issued, [])
        self.assertEqual(self.pages()[-1][1]["violations"], ["started:g2<g1"])

    def test_a_run_without_forever_exits_3(self):
        self.two(edges={})
        res = self.controller(timeout=120)
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertIn("not runnable", res.stderr)
        self.assertEqual(self.state(1), "ready")
        self.assertEqual(len(self.pages()), 1)


class Key(Fixture):

    def test_default_false_and_type(self):
        self.assertIn(("aggressive_parallel", "bool", False), config.KEYS)
        self.assertNotIn("groups_in_parallel", [k for k, _, _ in config.KEYS])
        self.assertIs(Config(self.proj).aggressive_parallel, False)
        self.config(aggressive_parallel=True)
        self.assertIs(Config(self.proj).aggressive_parallel, True)
        self.config(aggressive_parallel="yes")
        with self.assertRaises(osx.OSFailure) as cm:
            Config(self.proj)
        self.assertIn("devloop.aggressive_parallel", str(cm.exception))

    def test_old_name_is_an_alias(self):
        for value in (True, False):
            self.config(groups_in_parallel=value)
            cfg = Config(self.proj)
            self.assertIs(cfg.aggressive_parallel, value)
            self.assertNotIn("groups_in_parallel", cfg.values)
            self.assertIs(config.aggressive_parallel_now(cfg), value)
        self.config(groups_in_parallel="no")
        with self.assertRaises(osx.OSFailure) as cm:
            Config(self.proj)
        self.assertIn("devloop.groups_in_parallel (the old name of devloop.aggressive_parallel)", str(cm.exception))

    def test_both_names(self):
        self.config(groups_in_parallel=True, aggressive_parallel=True)
        self.assertIs(Config(self.proj).aggressive_parallel, True)
        self.config(groups_in_parallel=False, aggressive_parallel=True)
        with self.assertRaises(osx.OSFailure) as cm:
            Config(self.proj)
        self.assertIn("keep only devloop.aggressive_parallel", str(cm.exception))
        stub = types.SimpleNamespace(values={"aggressive_parallel": False}, root=self.proj)
        self.assertIs(config.aggressive_parallel_now(stub), False, "a conflict keeps the start value")

    def test_check_types_the_old_name(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
        import project_config
        self.assertEqual(project_config.type_errors({"devloop": {"groups_in_parallel": "no"}}),
                         ["board/config.json key 'devloop.groups_in_parallel': expected bool, got \"no\""])


class Doctor(Fixture):

    def test_violations_are_error_rows_and_rc_1(self):
        import doctor
        import project_config
        self.two(edges={})
        rows = doctor.runnable_rows(self.proj)
        self.assertEqual([r[0] for r in rows], ["error"])
        self.assertIn("not runnable (R1): chain gap", rows[0][1])
        self.assertIn("actl dag chain --set g1,g2", rows[0][2])
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(project_config.print_rows(rows), 1)
        self.after({"g2": ["g1"]})
        rows = doctor.runnable_rows(self.proj)
        self.assertEqual([r[0] for r in rows], ["info"])
        self.assertTrue(rows[0][1].startswith("runnable: "), rows)

    def test_warnings_are_warning_rows(self):
        import doctor
        self.two()
        self.add(3, group=None)
        rows = doctor.runnable_rows(self.proj)
        self.assertEqual([r[0] for r in rows], ["info", "warning"])
        self.assertIn("#3 is ready but has no open group", rows[1][1])

    def test_old_key_name_is_a_warning(self):
        import doctor
        self.assertEqual([r[0] for r in doctor.groups_rows(self.proj)], ["info"])
        self.assertTrue(doctor.groups_rows(self.proj)[0][1].startswith("devloop.aggressive_parallel: false"))
        self.config(groups_in_parallel=True)
        rows = doctor.groups_rows(self.proj)
        self.assertEqual([r[0] for r in rows], ["warning", "info"])
        self.assertIn("old name of devloop.aggressive_parallel", rows[0][1])
        self.assertTrue(rows[1][1].startswith("devloop.aggressive_parallel: true"))


class BlockedTick(Fixture):
    """F-09 (D-146 #2): tick() checks runnable once, before ended jobs are read. While blocked an
    ended regression is still collected, but a green one stops at verified (it lands on the tick
    after the repair, main unchanged until then) and a red one leaves pr with fix_retry (the fixer
    starts after the repair); no queued or held release and no memory keeper starts."""

    def ended_regression(self, status):
        """g1 (pr, #1 merged, int/g1 one commit ahead of main) whose regression ended with `status`;
        g2 (#2 ready) not linked to g1 by an edge: chain gap R1."""
        self.branch("int/g1")
        tree = os.path.join(self.tmp, "side")
        git(self.proj, "worktree", "add", "-q", tree, "int/g1")
        with open(os.path.join(tree, "g1.txt"), "w") as fh:
            fh.write("g1\n")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "g1")
        git(self.proj, "worktree", "remove", "--force", tree)
        head = git(self.proj, "rev-parse", "int/g1")
        out = os.path.join(self.tmp, "result-%s.json" % status)
        report = {"status": status, "sha": head, "summary": "%s: 1 case" % status}
        if status == "red":
            report["failures"] = [{"id": "t.c.x", "message": "boom"}]
        osx.write_json(out, report)
        dead = {"pid": 999999999, "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()}
        self.two(t1="merged", g1="pr", edges={})
        self.pool.update(lambda tx: tx.put_ticket(dict(tx.data.tickets["1"], merged_sha=head)), "test: #1 merged_sha")
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], job={
            "kind": "regression", "stamp": dead, "out": out})), "test: regression job")
        return head

    def test_green_stops_at_verified_and_lands_after_repair(self):
        head = self.ended_regression("green")
        main = git(self.proj, "rev-parse", "main")
        c = self.ctl()
        c.tick()
        g = self.snap().groups["g1"]
        self.assertEqual((g["state"], g.get("job"), g.get("verified_sha")), ("verified", None, head), g.get("history"))
        self.assertEqual(git(self.proj, "rev-parse", "main"), main, "main does not move while blocked")
        self.after({"g2": ["g1"]})
        c.tick()
        self.assertEqual(self.snap().groups["g1"]["state"], "landed", self.snap().groups["g1"].get("history"))
        self.assertEqual(git(self.proj, "merge-base", "main", head), head, "main carries g1")

    def test_red_leaves_fix_retry_and_the_fixer_starts_after_repair(self):
        self.ended_regression("red")
        c = self.ctl()
        c.tick()
        g = self.snap().groups["g1"]
        self.assertEqual(c.jobs, [], "no fix round starts while blocked")
        self.assertEqual((g["state"], g.get("fix_retry"), int(g.get("fix_round") or 0)), ("pr", True, 0),
                         g.get("history"))
        self.assertTrue(g.get("fix_report") and os.path.isfile(g["fix_report"]), g)
        self.after({"g2": ["g1"]})
        c.tick()
        self.assertEqual(c.jobs, [("g1", "fixer")])

    def test_no_keeper_while_blocked(self):
        self.two(edges={})
        c = self.ctl()
        spawned = []
        c.runnable_blocked(self.snap())
        with mock.patch("ticket_controller.memory.due", return_value=[("role", "worker")]), \
                mock.patch("core.osx.spawn", side_effect=lambda *a, **kw: spawned.append(a) or mock.Mock(pid=1)):
            self.assertFalse(c.consolidate(self.snap()))
        self.assertEqual(spawned, [])

    def test_no_queued_or_held_release_while_blocked(self):
        self.two(edges={})
        main = git(self.proj, "rev-parse", "main")
        self.group("g8", [], state="landed", landed_sha=main, release_queued={"release": "pending"})
        self.group("g9", [], state="landed", landed_sha=main, release="held")
        c = self.ctl()
        started = []
        c.start_release = lambda gid, *a, **kw: started.append(gid)
        c.runnable_blocked(self.snap())
        c.finish_jobs(self.snap())
        self.assertEqual(started, [])


class PromptPauseWithoutForever(Fixture):
    """U6: a group paused because its agent's prompt is too large (D-147) waits for
    `actl tickets rerun gN` also under a run without --forever (other pauses restart on `actl run`)."""

    def paused(self, reason):
        self.branch("int/g1")
        report = os.path.join(self.tmp, "base.json")
        osx.write_json(report, {"status": "red", "summary": "red"})
        self.add(1, group="g1", state="merged")
        self.group("g1", ["1"], state="pr", fix_retry=True, fix_report=report,
                   paused={"reason": reason, "at": osx.now(), "text": "x"})

    def test_prompt_pause_starts_no_fixer(self):
        self.paused("prompt")
        c = self.ctl(forever=False)
        self.assertFalse(c.tick(), "only a paused group is left: the run ends")
        self.assertEqual(c.jobs, [])

    def test_other_pause_restarts(self):
        self.paused("fixer")
        c = self.ctl(forever=False)
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [("g1", "fixer")])


OFF_LINE = 'set devloop.sandbox to "off" in board/config.json'


class StableSandboxHold(Fixture):
    """#48: in the stable phase an unset devloop.sandbox whose program is missing holds every agent
    start with one env page (ref sandbox); work resumes at the tick after it is fixed."""

    def setUp(self):
        super().setUp()
        self.tool = [None]
        for target, fn in (("core.sandbox.find_tool", lambda backend, path=None: self.tool[0]),
                           ("core.sandbox.bwrap_probe", lambda tool: None)):
            patch = mock.patch(target, fn)
            patch.start()
            self.addCleanup(patch.stop)
        self.config(phase="stable")

    def one_ready(self):
        self.add(1, group="g1")
        self.group("g1", ["1"])

    def sandbox_pages(self):
        return sorted((name, row) for name, row in self.snap().inbox.items()
                      if row.get("kind") == "env" and row.get("ref") == "sandbox")

    def held(self):
        self.one_ready()
        c = self.ctl()
        for _ in range(3):
            c.tick()
        return c

    def test_one_page_and_nothing_starts(self):
        c = self.held()
        self.assertEqual(c.issued, [])
        self.assertTrue(isinstance(c.sandbox_why, str) and c.sandbox_why)
        pages = self.sandbox_pages()
        self.assertEqual(len(pages), 1)
        name, row = pages[0]
        self.assertFalse(row.get("acked"))
        self.assertIn(OFF_LINE, row["text"])
        self.assertIn("bubblewrap" if sys.platform.startswith("linux") else "sandbox-exec", row["text"])
        self.pool.update(lambda tx: tx.write("inbox/%s.json" % name, dict(row, acked=True)), "test: ack")
        for _ in range(3):
            c.tick()
        self.assertEqual(len(self.sandbox_pages()), 1, "no second page while the hold lasts")
        self.assertEqual(c.issued, [])

    def test_resumes_when_the_program_is_there(self):
        c = self.held()
        self.tool[0] = sys.executable
        c.tick()
        self.assertEqual(c.issued, [("1", "g1")])
        self.assertIsNone(c.sandbox_why)
        row = self.sandbox_pages()[0][1]
        self.assertTrue(row["acked"])
        self.assertEqual(row["acked_by"], "devloop (sandbox usable)")

    def test_resumes_when_set_off_without_a_restart(self):
        c = self.held()
        self.config(phase="stable", sandbox="off")
        c.tick()
        self.assertEqual(c.issued, [("1", "g1")])
        self.assertIsNone(c.sandbox_why)

    def test_run_without_forever_exits_3_without_an_idle_page(self):
        self.one_ready()
        c = self.ctl(forever=False)
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.assertEqual(c.run(forever=False), 3)
        self.assertIn("devloop.sandbox", err.getvalue())
        self.assertEqual([r for r in self.snap().inbox.values() if r.get("kind") == "idle"], [])
        self.assertEqual(c.issued, [])

    def test_explicit_modes_and_other_phases_do_not_hold(self):
        for values in ({"sandbox": "auto"}, {"sandbox": "bwrap"}, {"phase": "iterate"}, {"phase": "explore"}):
            with self.subTest(values=values):
                self.config(**dict({"phase": "stable", "sandbox": None}, **values))
                self.pool.update(lambda tx: [tx.put_ticket(dict(t, state="ready")) for t in tx.data.tickets.values()],
                                 "test: ready again")
                if "1" not in self.snap().tickets:
                    self.one_ready()
                c = self.ctl()
                c.tick()
                self.assertIsNone(c.sandbox_why)
                self.assertEqual(self.sandbox_pages(), [])
                self.assertEqual(c.issued, [("1", "g1")])

    # -- the gates while the hold lasts

    def holding(self):
        c = self.ctl()
        c.follow_phase(self.snap())
        c.sandbox_check(self.snap())
        self.assertIsNotNone(c.sandbox_why)
        return c

    def ended_regression(self, status):
        """g1 (pr, #1 merged, int/g1 one commit ahead of main) whose regression job ended with `status`."""
        self.branch("int/g1")
        tree = os.path.join(self.tmp, "side")
        git(self.proj, "worktree", "add", "-q", tree, "int/g1")
        with open(os.path.join(tree, "g1.txt"), "w") as fh:
            fh.write("g1\n")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "g1")
        git(self.proj, "worktree", "remove", "--force", tree)
        head = git(self.proj, "rev-parse", "int/g1")
        out = os.path.join(self.tmp, "result-%s.json" % status)
        report = {"status": status, "sha": head, "summary": "%s: 1 case" % status}
        if status == "red":
            report["failures"] = [{"id": "t.c.x", "message": "boom"}]
        osx.write_json(out, report)
        dead = {"pid": 999999999, "host": osx.host(), "boot": osx.boot_id(), "started": osx.now()}
        self.add(1, group="g1", state="merged", merged_sha=head)
        self.group("g1", ["1"], state="pr", job={"kind": "regression", "stamp": dead, "out": out})
        return head

    def test_red_regression_waits_with_fix_retry(self):
        self.ended_regression("red")
        c = self.ctl()
        c.tick()
        g = self.snap().groups["g1"]
        self.assertEqual((g["state"], g.get("fix_retry")), ("pr", True), g.get("history"))
        self.assertNotIn("fixer", [kind for _, kind in c.jobs])
        c.tick()
        self.assertEqual(c.jobs, [])
        self.tool[0] = sys.executable
        c.tick()
        self.assertEqual(c.jobs, [("g1", "fixer")])

    def test_verified_group_still_lands(self):
        head = self.ended_regression("green")
        c = self.ctl()
        c.tick()
        c.tick()
        self.assertIsNotNone(c.sandbox_why)
        self.assertEqual(self.snap().groups["g1"]["state"], "landed", self.snap().groups["g1"].get("history"))
        self.assertEqual(git(self.proj, "merge-base", "main", head), head)

    def test_pr_group_starts_no_regression(self):
        self.branch("int/g1")
        self.add(1, group="g1", state="merged")
        self.group("g1", ["1"], state="pr")
        c = self.holding()
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [])
        c.sandbox_why = None
        c.advance_groups(self.snap())
        self.assertEqual(c.jobs, [("g1", "regression")])

    def test_no_merge_step(self):
        self.branch("int/g1")
        with open(os.path.join(self.proj, "later.txt"), "w") as fh:
            fh.write("main moved\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "main moves")
        self.one_ready()
        c = self.holding()
        self.assertTrue(c.merge_first(self.snap(), "g1"))
        self.assertEqual(c.jobs, [])
        c.sandbox_why = None
        c.merge_first(self.snap(), "g1")
        self.assertEqual(c.jobs, [("g1", "merge")])

    def test_no_keeper(self):
        self.one_ready()
        c = self.holding()
        spawned = []
        with mock.patch("ticket_controller.memory.due", return_value=[("role", "worker")]), \
                mock.patch("core.osx.spawn", side_effect=lambda *a, **kw: spawned.append(a) or mock.Mock(pid=1)):
            self.assertFalse(c.consolidate(self.snap()))
        self.assertEqual(spawned, [])


if __name__ == "__main__":
    unittest.main()
