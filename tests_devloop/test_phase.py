"""Project phase (D-114): devloop.phase, `actl phase set` and what explore leaves out."""

import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402
from core import osx, phase, release_pause  # noqa: E402
from core.config import Config  # noqa: E402


class PhaseRules(unittest.TestCase):
    def cfg(self, value):
        return types.SimpleNamespace(values={"phase": value})

    def test_rules_per_phase(self):
        it, ex, st = (phase.rules(self.cfg(p)) for p in ("iterate", "explore", "stable"))
        self.assertTrue(it.verifier and it.reviewer and it.regression and it.fixer and it.consolidate
                        and it.release_auto)
        self.assertFalse(ex.verifier or ex.reviewer or ex.regression or ex.fixer or ex.consolidate
                         or ex.release_auto)
        self.assertEqual(st._replace(phase="iterate", reviewer_all=False, sandbox_default=False,
                                     release_stages=False), it,
                         "stable is iterate plus reviewer_all, sandbox_default and release_stages so far")
        self.assertTrue(st.release_stages)
        self.assertFalse(it.release_stages or ex.release_stages)
        self.assertEqual(st.phase, "stable")
        self.assertTrue(st.reviewer_all)
        self.assertFalse(it.reviewer_all or ex.reviewer_all)
        self.assertTrue(st.sandbox_default and phase.STABLE.sandbox_default)
        self.assertFalse(phase.ITERATE.sandbox_default or phase.EXPLORE.sandbox_default)

    DROPPED = ("user_gate", "flaky_gate", "daily_cap")

    def test_dropped_switches_are_gone(self):
        """#48: the stable gates decided against are no Rules field and no word under devloop/."""
        self.assertEqual([n for n in self.DROPPED if n in phase.Rules._fields], [])
        loop = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devloop")
        hits = []
        for root, dirs, files in os.walk(loop):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                with open(os.path.join(root, name), errors="replace") as fh:
                    text = fh.read()
                hits += ["%s: %s" % (os.path.relpath(os.path.join(root, name), loop), n)
                         for n in self.DROPPED if n in text]
        self.assertEqual(hits, [])

    def test_remaining_switches_keep_their_values(self):
        """#48: dropping the gates changes no other switch in any phase."""
        want = {
            "iterate": dict(verifier=True, reviewer=True, reviewer_all=False, regression=True, fixer=True,
                            consolidate=True, release_auto=True, sandbox_default=False,
                            release_stages=False),
            "explore": dict(verifier=False, reviewer=False, reviewer_all=False, regression=False,
                            fixer=False, consolidate=False, release_auto=False, sandbox_default=False,
                            release_stages=False),
            "stable": dict(verifier=True, reviewer=True, reviewer_all=True, regression=True, fixer=True,
                           consolidate=True, release_auto=True, sandbox_default=True,
                           release_stages=True),
        }
        for name, fields in want.items():
            got = phase.rules(self.cfg(name))._asdict()
            self.assertEqual(got, dict(fields, phase=name), name)

    def test_readme_stable_names_the_covering_mechanisms(self):
        """#48: the README's stable section says what covers each dropped gate."""
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devloop",
                              "README.md")
        with open(readme) as fh:
            text = fh.read()
        start = text.index("In stable: ")
        section = text[start:text.index("\n## ", start)]
        for words in ("actl release pause", "actl release resume", 'verify: "manual"',
                      "fix\n  ticket for flaky cases", "round limits", "time limits", "quota cooldowns",
                      "dollars\n  per day"):
            self.assertIn(words, section)

    def test_pool_record_wins_over_the_config_default(self):
        snap = types.SimpleNamespace(raw={"phase": {"phase": "explore"}})
        self.assertEqual(phase.current(self.cfg("iterate"), snap), "explore")
        self.assertEqual(phase.current(self.cfg("stable"), types.SimpleNamespace(raw={"phase": {}})), "stable")
        self.assertEqual(phase.current(self.cfg("stable"), types.SimpleNamespace(raw={})), "stable")


class PhaseSandbox(unittest.TestCase):
    """#48: every agent start hands the phase's rules to core/sandbox.py."""

    def test_every_agents_start_passes_rules(self):
        import ast
        loop = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devloop")
        calls = []
        for name in sorted(os.listdir(loop)):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(loop, name)) as fh:
                tree = ast.parse(fh.read(), name)
            for node in ast.walk(tree):
                f = getattr(node, "func", None)
                if (isinstance(node, ast.Call) and isinstance(f, ast.Attribute) and f.attr == "start"
                        and isinstance(f.value, ast.Name) and f.value.id == "agents"):
                    calls.append((name, node.lineno, any(k.arg == "rules" for k in node.keywords)))
        self.assertGreaterEqual(len(calls), 6, calls)
        self.assertEqual([c for c in calls if not c[2]], [], "agents.start without rules=")

    def test_issuer_sandbox_check_uses_the_rules(self):
        import ticket_issuer
        cfg = types.SimpleNamespace(values={})
        with mock.patch("core.sandbox.find_tool", return_value=None):
            ticket_issuer.sandbox_check(cfg)
            ticket_issuer.sandbox_check(cfg, phase.ITERATE)
            with self.assertRaises(ticket_issuer.Stuck) as ctx:
                ticket_issuer.sandbox_check(cfg, phase.STABLE)
        self.assertEqual(ctx.exception.reason, "env")
        self.assertIn('set devloop.sandbox to "off" in board/config.json', ctx.exception.text)


class PhaseLoop(LoopCase):
    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]

    def group_of(self, ident):
        return self.snap().groups[self.snap().tickets[str(ident)]["group"]]

    def released_words(self):
        try:
            with open(self.released) as fh:
                return fh.read().split()
        except FileNotFoundError:
            return []

    def phase_set(self, *args):
        return self.run_py("phase_switch.py", "set", *args, timeout=60)

    def ctl(self):
        import ticket_controller
        return ticket_controller.Controller(Config(self.proj), self.pool)

    # ------------------------------------------------------------ config

    def test_config_key_default_and_validation(self):
        self.assertEqual(Config(self.proj).phase, "iterate")
        self.config(phase="explore")
        self.assertEqual(Config(self.proj).phase, "explore")
        for bad in ("Explore", "", None, 1):
            self.config(phase=bad)
            with self.assertRaises(osx.OSFailure):
                Config(self.proj)

    # ------------------------------------------------------------ explore

    def test_explore_lands_without_regression_verifier_or_reviewer_and_holds_the_release(self):
        self.config(phase="explore")
        self.add(1, needs_verifier=True, complexity="complex")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.state(1), "landed")
        g = self.group_of(1)
        self.assertEqual(g["state"], "landed")
        self.assertEqual(g["release"], "held")
        self.assertEqual(g["release_held"]["phase"], "explore")
        self.assertTrue(g.get("no_regression"))
        events = [e.get("event") for e in g.get("history") or []]
        self.assertFalse([e for e in events if "regression started" in e or e.startswith("fix round")], events)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "wt", "runs", "regression")))
        self.assertEqual(self.released_words(), [], "explore does not run the release")
        plan_dir = os.path.dirname(self.plan_path)
        self.assertTrue(os.path.exists(os.path.join(plan_dir, "count-worker-1")))
        for role in ("verifier", "reviewer", "fixer"):
            self.assertFalse(os.path.exists(os.path.join(plan_dir, "count-%s-1" % role)), role)
        pages = [p for p in self.snap().inbox.values() if p["kind"] == "landed" and p["ref"] == g["id"]]
        self.assertEqual(len(pages), 1, pages)
        self.assertIn("without a regression (phase explore)", pages[0]["text"])
        self.assertIn("`actl tickets release %s`" % g["id"], pages[0]["text"])

    def test_explore_starts_no_memory_keeper(self):
        c = self.ctl()
        c.rules = phase.EXPLORE
        spawned = []
        with mock.patch("ticket_controller.memory.due", return_value=[("role", "worker")]), \
                mock.patch("ticket_controller.osx.spawn", side_effect=lambda argv, **kw: spawned.append(argv)):
            self.assertFalse(c.consolidate(self.snap()))
        self.assertEqual(spawned, [])

    def test_explore_conflict_with_main_stops_without_a_fixer(self):
        c = self.ctl()
        c.rules = phase.EXPLORE

        def change(tx):
            tx.put_group({"id": "g1", "branch": "int/g1", "state": "pr", "members": [], "fix_round": 0})
        self.pool.update(change, "test: a group")
        with mock.patch.object(c, "start_fixer") as fixer:
            c.fix_main_moved(self.snap().groups["g1"])
        fixer.assert_not_called()
        self.assertEqual(self.snap().groups["g1"]["state"], "stuck")
        self.assertIn("decision", self.inbox_kinds())

    def test_held_explore_release_is_not_started_by_the_controller(self):
        self.config(phase="explore")
        self.add(1)
        self.assertEqual(self.controller().returncode, 0)
        gid = self.group_of(1)["id"]
        c = self.ctl()
        with mock.patch.object(c, "start_release") as start:
            c.finish_jobs(self.snap())
        start.assert_not_called()
        self.assertEqual(self.snap().groups[gid]["release"], "held")

    def pr_group(self, **fields):
        """g1 in pr on int/g1 (main's head) with ticket 1 merged; returns the branch head."""
        sha = git(self.proj, "rev-parse", "main").strip()
        git(self.proj, "branch", "-f", "int/g1", sha)
        self.add(1, state="merged", group="g1")
        g = dict({"id": "g1", "branch": "int/g1", "state": "pr", "members": ["1"], "fix_round": 0}, **fields)
        self.pool.update(lambda tx: tx.put_group(g), "test: g1 in pr")
        return sha

    def explore_ctl(self):
        c = self.ctl()
        c.rules = phase.EXPLORE
        c.forever = False
        return c

    def g1_decisions(self):
        return [p for p in self.snap().inbox.values() if p["kind"] == "decision" and p["ref"] == "g1"]

    def test_explore_does_not_land_a_group_whose_fix_round_waits(self):
        self.pr_group(fix_retry=True, fix_report="/nowhere.json", fix_round=1)
        c = self.explore_ctl()
        with mock.patch.object(c, "land") as land:
            c.verify_without_regression(self.snap().groups["g1"], False)
        land.assert_not_called()
        g = self.snap().groups["g1"]
        self.assertEqual(g["state"], "stuck")
        self.assertNotIn("verified_sha", g)
        pages = self.g1_decisions()
        self.assertEqual(len(pages), 1, pages)
        self.assertIn("a fix round still waits to run", pages[0]["text"])
        self.assertEqual([o["action"] for o in pages[0]["options"]], ["group-ready", "group-cancel"])
        # the user's group-ready (tickets.py ready g1): it lands at the next look
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        with mock.patch.object(c, "land") as land:
            c.verify_without_regression(self.snap().groups["g1"], False)
        land.assert_called_once()
        self.assertEqual(self.snap().groups["g1"]["state"], "verified")

    def test_explore_does_not_land_a_head_its_last_regression_found_red(self):
        sha = self.pr_group()
        c = self.explore_ctl()
        out = os.path.join(self.tmp, "red.json")
        osx.write_json(out, {"status": "red", "sha": sha, "summary": "quick: 1 failing", "failures": [{"id": "a"}]})
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], job={"kind": "regression", "out": out})),
                         "test: regression job")
        c.after_regression("g1", {"kind": "regression", "out": out}, 1)   # started before the switch to explore
        g = self.snap().groups["g1"]
        self.assertEqual(g["red_sha"], sha)
        self.pool.update(lambda tx: tx.put_group(dict(tx.data.groups["g1"], state="pr")), "test: back to pr")
        before = len(self.g1_decisions())
        with mock.patch.object(c, "land") as land:
            c.verify_without_regression(self.snap().groups["g1"], False)
        land.assert_not_called()
        self.assertEqual(self.snap().groups["g1"]["state"], "stuck")
        pages = self.g1_decisions()
        self.assertEqual(len(pages), before + 1)
        self.assertTrue(any("its last regression was red at %s" % sha[:12] in p["text"] for p in pages), pages)

    def test_explore_lands_a_branch_that_moved_since_its_red_regression(self):
        self.pr_group(red_sha="0" * 40)
        c = self.explore_ctl()
        with mock.patch.object(c, "land") as land:
            c.verify_without_regression(self.snap().groups["g1"], False)
        land.assert_called_once()
        g = self.snap().groups["g1"]
        self.assertEqual(g["state"], "verified")
        self.assertNotIn("red_sha", g)

    def test_explore_with_the_branch_gone_is_stuck_with_a_page_naming_it(self):
        self.pr_group()
        git(self.proj, "branch", "-D", "int/g1")
        c = self.explore_ctl()
        with mock.patch.object(c, "land") as land:
            c.verify_without_regression(self.snap().groups["g1"], False)
            c.advance_groups(self.snap())       # stuck: not looked at again every tick
        land.assert_not_called()
        self.assertEqual(self.snap().groups["g1"]["state"], "stuck")
        pages = self.g1_decisions()
        self.assertEqual(len(pages), 1, pages)
        self.assertIn("int/g1 is missing", pages[0]["text"])
        self.assertEqual([o["action"] for o in pages[0]["options"]], ["group-cancel", "ack"])

    def test_a_pause_held_release_stays_held_by_the_phase_when_the_pause_ends_in_explore(self):
        self.add(1, state="landed", group="g1")
        sha = git(self.proj, "rev-parse", "main").strip()
        self.pool.update(lambda tx: tx.put_group({
            "id": "g1", "state": "landed", "landed_sha": sha, "branch": "int/g1", "members": ["1"],
            "release": "held", "release_held": {"pause": "p1", "at": osx.now()}}), "test: held by a pause")
        c = self.explore_ctl()                   # no pause in force now
        with mock.patch.object(c, "start_release") as start:
            c.finish_jobs(self.snap())
            c.finish_jobs(self.snap())
        start.assert_not_called()
        g = self.snap().groups["g1"]
        self.assertEqual(g["release"], "held")
        self.assertEqual(g["release_held"]["phase"], "explore")
        self.assertTrue(release_pause.phase_held(g))
        c.rules = phase.ITERATE                  # a phase-held release is released by hand only
        with mock.patch.object(c, "start_release") as start:
            c.finish_jobs(self.snap())
        start.assert_not_called()

    # ------------------------------------------------------------ iterate, switching

    def test_iterate_still_runs_regression_and_release(self):
        self.add(1)
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g = self.group_of(1)
        self.assertEqual(g["release"], "ok")
        self.assertIn("regression started", [e.get("event") for e in g["history"]])
        self.assertFalse(g.get("no_regression"))
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(self.plan_path), "count-verifier-1")))

    def test_switch_takes_effect_at_the_next_tick(self):
        c = self.ctl()
        c.follow_phase(self.snap())
        self.assertEqual(c.rules.phase, "iterate")
        cfg = Config(self.proj)
        self.pool.update(lambda tx: phase.set_phase(tx, cfg, "explore", "try ideas"), "phase: explore")
        c.follow_phase(self.snap())
        self.assertEqual(c.rules, phase.EXPLORE)
        self.pool.update(lambda tx: phase.set_phase(tx, cfg, "iterate", "harden"), "phase: iterate")
        c.follow_phase(self.snap())
        self.assertEqual(c.rules, phase.ITERATE)

    def test_explore_then_iterate_releases_the_new_landing_and_leaves_the_old_one(self):
        self.config(phase="explore")
        self.add(1)
        self.assertEqual(self.controller().returncode, 0)
        g1 = self.group_of(1)["id"]
        res = self.phase_set("iterate", "--reason", "ready to harden")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.add(2, deps=["1"])
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g2 = self.group_of(2)
        self.assertEqual(g2["release"], "ok")
        self.assertFalse(g2.get("no_regression"))
        self.assertEqual(self.snap().groups[g1]["release"], "superseded")
        self.assertEqual(self.released_words()[0], g2["id"])

    # ------------------------------------------------------------ stable

    def reviewer_calls(self, ident=1):
        path = os.path.join(os.path.dirname(self.plan_path), "count-reviewer-%s" % ident)
        return os.path.exists(path)

    def test_stable_reviews_a_simple_ticket(self):
        self.config(phase="stable", sandbox="off")   # a machine without bwrap starts no agent by default
        self.add(1, complexity="simple")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assertTrue(self.reviewer_calls(1), "stable reviews every ticket")

    def test_iterate_does_not_review_a_simple_ticket(self):
        self.add(1, complexity="simple")
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.state(1), "landed")
        self.assertFalse(self.reviewer_calls(1), "iterate reviews only complex tickets")

    def test_stable_switch_reaches_the_issuer_rules(self):
        import ticket_issuer
        iss = ticket_issuer.Issuer.__new__(ticket_issuer.Issuer)
        iss.round_rules = phase.rules(types.SimpleNamespace(values={"phase": "stable"}))
        self.assertTrue(iss.reviews({"complexity": "simple"}))
        iss.round_rules = phase.ITERATE
        self.assertFalse(iss.reviews({"complexity": "simple"}))
        self.assertTrue(iss.reviews({"complexity": "complex"}))

    # ------------------------------------------------------------ actl phase

    def test_phase_set_validation_page_and_record(self):
        rec = os.path.join(self.pool_path, "phase.json")
        for args in (["explore"], ["explore", "--reason", "  "], ["bogus", "--reason", "x"],
                     ["iterate", "--reason", "already"]):
            res = self.phase_set(*args)
            self.assertEqual(res.returncode, 2, args)
            self.assertTrue(res.stderr.startswith("phase_switch: "), res.stderr)
            self.assertFalse(os.path.exists(rec), args)
        res = self.phase_set("explore", "--reason", "find what users want", "--by", "tester")
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        self.assertEqual(lines[0], "phase changed from iterate to explore; the controller follows it at its next tick")
        self.assertRegex(lines[-1], r"^record in docs/DECISIONS\.md: \d{4}-\d\d-\d\d phase iterate -> explore "
                                    r"\(actl phase set\): find what users want$")
        with open(rec) as fh:
            data = json.load(fh)
        self.assertEqual((data["phase"], data["by"], data["reason"]), ("explore", "tester", "find what users want"))
        self.assertEqual([(h["from"], h["to"]) for h in data["history"]], [("iterate", "explore")])
        pages = [p for p in self.snap().inbox.values() if p["kind"] == "phase"]
        self.assertEqual([p["text"] for p in pages], ["phase changed from iterate to explore: find what users want"])
        show = self.run_py("phase_switch.py", timeout=60)
        self.assertEqual(show.returncode, 0, show.stderr)
        self.assertTrue(show.stdout.startswith("phase: explore (需求探索期; set "), show.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.proj, "docs", "DECISIONS.md")))

    def test_opener_prompt_names_the_phase(self):
        import ticket_creator
        cfg = Config(self.proj)
        self.assertIn("iterate:", ticket_creator.phase_section(cfg, self.snap()))
        self.pool.update(lambda tx: phase.set_phase(tx, cfg, "explore", "x"), "phase: explore")
        text = ticket_creator.phase_section(cfg, self.snap())
        self.assertTrue(text.startswith("## Project phase\n\nexplore:"), text)
        self.assertIn("`needs_verifier` to false", text)

    def test_board_status_and_doctor_show_the_phase(self):
        import board_data
        import board_render
        import doctor
        cfg = Config(self.proj)
        self.assertEqual(board_data.status_summary(cfg, self.snap(), 0)["phase"], "iterate")
        self.pool.update(lambda tx: phase.set_phase(tx, cfg, "explore", "x"), "phase: explore")
        self.assertEqual(board_data.status_summary(cfg, self.snap(), 0)["phase"], "explore")
        self.assertIn('id="phase"', board_render.render_phase(cfg, self.snap()))
        self.assertIn("需求探索期", board_render.render_phase(cfg, self.snap()))
        rows = doctor.phase_rows(self.proj)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "info")
        self.assertTrue(rows[0][1].startswith("devloop.phase: explore"), rows)


if __name__ == "__main__":
    unittest.main()
