"""The fix round contract (plan cluster A): which cases and tests a round may change (Q1: an older,
landed ticket's case rewritten under a member's acceptance item; `tickets ready gN --allow-test`),
what a decision hand-in keeps (#86), who builds the options of a page whose fix needs a test change
(#85), when a round counts (F-06, F-16), the merger's injection page (F-12), the reset guard (F-02),
and the main session's own change to int/gN being recorded when it answers."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, ROLES, GitIsolatedCase, LoopCase, git  # noqa: E402
from test_merger import MergerLoop  # noqa: E402
from core import osx  # noqa: E402

CASE_7 = ("import unittest\n\nGREETING = 'hello'\n\n\n"
          "class T7Acceptance(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(GREETING, %s)\n\n\n"
          "class T8Acceptance(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(1, %s)\n")
CASE_1 = ("import unittest\n\n\nclass T1Acceptance(unittest.TestCase):\n"
          "    def test_it(self):\n        self.assertEqual(2, %s)\n")
ITEM = "the greeting is 'hi'"


def case_7(t7="'hello'", t8="1"):
    return CASE_7 % (t7, t8)


class VerifierUpdateGrants(unittest.TestCase):
    """#96: a verifier's recorded test updates become member grants for a later fixer."""

    def test_group_members_combines_opener_and_verifier_updates(self):
        import auto_fixer
        ticket = {"id": "1", "state": "merged", "acceptance": [ITEM],
                  "updates_tests": [{"path": "tests/test_opened.py", "acceptance": ITEM, "old": "a"}],
                  "cases": {"test_updates": [
                      {"path": "tests/test_found.py::OldTest", "acceptance": ITEM, "old": "b"}]}}
        snap = mock.Mock(tickets={"1": ticket})
        members = auto_fixer.group_members(snap, {"members": ["1"]})
        self.assertEqual([e["path"] for e in members[0]["updates_tests"]],
                         ["tests/test_opened.py", "tests/test_found.py::OldTest"])

    def test_the_prompt_names_a_tickets_own_item_by_number(self):
        import auto_fixer
        own = {"path": "tests/a.py", "acceptance": ITEM, "old": "a"}
        other = {"path": "tests/b.py", "acceptance": ITEM + " and more", "old": "b"}
        members = [{"id": "1", "acceptance": ["first", ITEM], "updates_tests": [own, other]},
                   {"id": "2", "acceptance": None, "updates_tests": []}]
        before = json.dumps(members)
        rows = auto_fixer.prompt_members(members)
        self.assertEqual(rows[0]["updates_tests"], [{"path": "tests/a.py", "acceptance_item": 2, "old": "a"}, other])
        self.assertEqual(rows[1], members[1])
        self.assertEqual(json.dumps(members), before, "the audit of the round reads the full entries")


class CaseGrantUnits(GitIsolatedCase):
    """Q1 (A.0): auto_fixer.audit_round grants a rewrite of a case of a ticket that is not a member
    of the group, per case mark, when test_updates names that case, a member and that member's
    acceptance item word for word; a member's own case, a non-verbatim quote, an undeclared case,
    a deletion, a skip and an edit outside the cases stay refused. `tickets ready --allow-test`
    grants (allowed_tests) cover the case or the file named."""

    MEMBERS = [{"id": "1", "acceptance": [ITEM, "two"], "updates_tests": []}]
    DECL = {"path": "cases/test_case_7.py", "case": "T7Acceptance", "ticket": "1", "acceptance": ITEM}
    GRANT = {"path": "cases/test_case_7.py", "case": "T7Acceptance", "case_of": "7", "ticket": "1",
             "acceptance": ITEM, "by": "case"}

    def setUp(self):
        super().setUp()
        import auto_fixer
        from core.gitx import Git
        self.fixer = auto_fixer
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        git(self.tmp, "init", "-q", "-b", "main")
        self.write("cases/test_case_7.py", case_7())
        self.write("cases/test_case_1.py", CASE_1 % "2")
        self.g = Git(self.tmp)
        self.start = self.commit()
        git(self.tmp, "checkout", "-q", "-b", "int/g1")

    def write(self, path, text):
        full = os.path.join(self.tmp, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)

    def commit(self):
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "c")
        return git(self.tmp, "rev-parse", "HEAD")

    def audit(self, declared=None, allowed_tests=None):
        return self.fixer.audit_round(self.g, self.start, "main", None, self.MEMBERS, declared,
                                      member_ids=["1"], allowed_tests=allowed_tests)

    def test_a_landed_tickets_case_declared_with_a_verbatim_item_is_granted(self):
        self.write("cases/test_case_7.py", case_7(t7="'hi'"))
        self.commit()
        self.assertEqual(self.audit([self.DECL]), ([], [self.GRANT]))
        decl = dict(self.DECL, path="cases/test_case_7.py::T7Acceptance")
        decl.pop("case")
        self.assertEqual(self.audit([decl]), ([], [self.GRANT]))

    def test_refused_without_a_declaration_or_with_a_quote_that_is_not_verbatim(self):
        self.write("cases/test_case_7.py", case_7(t7="'hi'"))
        self.commit()
        for declared in (None, [dict(self.DECL, acceptance="the greeting is hi")],
                         [dict(self.DECL, acceptance=1)], [dict(self.DECL, ticket="7")]):
            with self.subTest(declared=declared):
                refused, allowed = self.audit(declared)
                self.assertEqual(allowed, [])
                self.assertEqual(len(refused), 1, refused)
                self.assertTrue(refused[0].startswith("cases/test_case_7.py T7Acceptance: an acceptance case of #7"),
                                refused)

    def test_the_grant_covers_only_the_case_it_names(self):
        self.write("cases/test_case_7.py", case_7(t7="'hi'", t8="2"))
        self.commit()
        refused, allowed = self.audit([self.DECL])
        self.assertEqual(allowed, [self.GRANT])
        self.assertEqual(len(refused), 1, refused)
        self.assertTrue(refused[0].startswith("cases/test_case_7.py T8Acceptance"), refused)

    def test_a_members_own_case_is_never_granted_by_a_declaration(self):
        self.write("cases/test_case_1.py", CASE_1 % "3")
        self.commit()
        refused, allowed = self.audit([{"path": "cases/test_case_1.py", "case": "T1Acceptance", "ticket": "1",
                                        "acceptance": ITEM}])
        self.assertEqual(allowed, [])
        self.assertEqual(len(refused), 1, refused)
        self.assertIn("member", refused[0])

    def test_a_deleted_case_a_skip_and_an_edit_outside_the_cases_are_refused(self):
        rows = (
            ("deleted", case_7(t7="'hi'").split("\n\n\nclass T7Acceptance")[0] + "\n\n\nclass T8Acceptance"
             + case_7().split("class T8Acceptance")[1]),
            ("skip", case_7(t7="'hi'").replace("class T7Acceptance", "@unittest.skip('later')\nclass T7Acceptance")),
            ("outside", case_7(t7="'hi'").replace("GREETING = 'hello'", "GREETING = 'hi'")),
        )
        for name, text in rows:
            with self.subTest(name):
                git(self.tmp, "reset", "-q", "--hard", self.start)
                self.write("cases/test_case_7.py", text)
                self.commit()
                refused, allowed = self.audit([self.DECL])
                self.assertTrue(refused, (name, allowed))

    def test_allow_test_grants_the_case_or_the_file_it_names(self):
        self.write("cases/test_case_1.py", CASE_1 % "3")
        self.commit()
        self.assertEqual(self.audit(allowed_tests=[{"path": "cases/test_case_1.py", "case": "T1Acceptance"}]),
                         ([], [{"path": "cases/test_case_1.py", "case": "T1Acceptance", "case_of": "1",
                                "by": "allow-test"}]))
        git(self.tmp, "reset", "-q", "--hard", self.start)
        self.write("cases/test_case_7.py", case_7(t7="'hi'", t8="2").replace("GREETING = 'hello'", "GREETING = 'x'"))
        self.commit()
        refused, allowed = self.audit(allowed_tests=[{"path": "cases/test_case_7.py", "case": None}])
        self.assertEqual(refused, [])
        self.assertTrue(allowed)
        self.assertTrue(all(a["by"] == "allow-test" for a in allowed), allowed)

    def test_the_page_line_names_cases_rewritten_under_a_members_item(self):
        from core import cases
        g = {"history": [{"event": cases.TEST_EDIT_EVENT, "round": 2, "tests": [self.GRANT]}]}
        line = cases.fixer_edits_line(g)
        self.assertIn("cases rewritten under member #1's acceptance item", line)
        self.assertIn("cases/test_case_7.py::T7Acceptance", line)
        self.assertIn(ITEM, line)


PLAIN = ("import unittest\n\nROUTES = {'a': 1}\n\n\nclass PlainClass(unittest.TestCase):\n"
         "    def test_a(self):\n        self.assertEqual(ROUTES['a'], %s)\n")
MARKED = "\n\nclass T9Acceptance(unittest.TestCase):\n    def test_b(self):\n        self.assertTrue(%s)\n"


def suite(plain="1", case="True", routes="{'a': 1}", marked=True):
    return (PLAIN % plain).replace("{'a': 1}", routes) + (MARKED % case if marked else "")


class TestUnitGrantUnits(GitIsolatedCase):
    """#87: one test-unit model (core.cases grant_ref / grant_covers / grant_text / resolve) for
    the CLI, the page, the prompt and the audit. `path::PlainTestName` grants the file outside its
    acceptance cases, with or without a case mark in the file; its T<id>Acceptance cases stay
    protected; a deletion, a skip or a removed test stays refused whatever grants it."""

    PLAIN_GRANT = [{"path": "tests/test_suite.py", "case": "PlainClass"}]
    ALLOWED = [{"path": "tests/test_suite.py", "case": None, "by": "allow-test"}]

    def setUp(self):
        super().setUp()
        import auto_fixer
        from core.gitx import Git
        self.fixer = auto_fixer
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.g = Git(self.tmp)

    def repo(self, before):
        shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        git(self.tmp, "init", "-q", "-b", "main")
        self.write("tests/test_suite.py", before)
        self.start = self.commit()
        git(self.tmp, "checkout", "-q", "-b", "int/g1")

    def write(self, path, text):
        full = os.path.join(self.tmp, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)

    def commit(self):
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "c")
        return git(self.tmp, "rev-parse", "HEAD")

    def audit(self, after, grants):
        if after is None:
            os.unlink(os.path.join(self.tmp, "tests/test_suite.py"))
        else:
            self.write("tests/test_suite.py", after)
        self.commit()
        return self.fixer.audit_round(self.g, self.start, "main", None, [{"id": "1", "acceptance": ["x"]}], None,
                                      member_ids=["1"], allowed_tests=grants)

    def test_a_plain_test_grant_covers_the_file_outside_its_cases(self):
        rows = (
            ("#87: marked file, module-level change", suite(), suite(routes="{'a': 1, 'b': 2}"), self.PLAIN_GRANT),
            ("unmarked file, change inside the class", suite(marked=False), suite(plain="2", marked=False),
             self.PLAIN_GRANT),
            ("marked file, change inside the class", suite(), suite(plain="2"), self.PLAIN_GRANT),
            ("marked file, a method named", suite(), suite(plain="2"),
             [{"path": "tests/test_suite.py", "case": "PlainClass.test_a"}]),
            ("the same as a string", suite(), suite(plain="2"), ["./tests/test_suite.py::PlainClass"]),
        )
        for name, before, after, grants in rows:
            with self.subTest(name):
                self.repo(before)
                self.assertEqual(self.audit(after, grants), ([], self.ALLOWED))

    def test_the_acceptance_cases_in_the_file_stay_protected(self):
        self.repo(suite())
        refused, allowed = self.audit(suite(case="1"), self.PLAIN_GRANT)
        self.assertEqual(allowed, [])
        self.assertEqual(len(refused), 1, refused)
        self.assertTrue(refused[0].startswith("tests/test_suite.py T9Acceptance: an acceptance case of #9"), refused)

    def test_a_case_grant_does_not_cover_the_rest_of_the_file_and_says_which_grant_is_missing(self):
        self.repo(suite())
        refused, allowed = self.audit(suite(case="1", routes="{'a': 2}"),
                                      [{"path": "tests/test_suite.py", "case": "T9Acceptance"}])
        self.assertEqual(allowed, [{"path": "tests/test_suite.py", "case": "T9Acceptance", "case_of": "9",
                                    "by": "allow-test"}])
        self.assertEqual(len(refused), 1, refused)
        self.assertIn("outside its acceptance cases", refused[0])
        self.assertIn("--allow-test tests/test_suite.py", refused[0])
        self.assertNotIn("never", refused[0])

    def test_a_whole_file_grant_still_covers_everything(self):
        self.repo(suite())
        refused, allowed = self.audit(suite(plain="2", case="1"), [{"path": "tests/test_suite.py", "case": None}])
        self.assertEqual(refused, [])
        self.assertEqual(sorted(a.get("case") or "" for a in allowed), ["", "T9Acceptance"])

    def test_a_skip_a_removed_test_or_a_deleted_file_is_refused_whatever_grants_it(self):
        rows = (
            ("skip", suite(plain="2").replace("class PlainClass", "@unittest.skip('later')\nclass PlainClass"),
             "skips or disables a test"),
            ("removed", suite().replace("    def test_a(self):\n        self.assertEqual(ROUTES['a'], 1)\n",
                                        "    pass\n"), "removes a test"),
            ("deleted", None, "test file deleted"),
        )
        for grants in (self.PLAIN_GRANT, [{"path": "tests/test_suite.py", "case": None}]):
            for name, after, why in rows:
                with self.subTest(name, grants=grants):
                    self.repo(suite())
                    refused, allowed = self.audit(after, grants)
                    self.assertEqual([a for a in allowed if a.get("case") is None], [], (refused, allowed))
                    self.assertTrue(any(why in r for r in refused), refused)

    def test_resolve_refuses_a_missing_file_or_case_and_grant_text_states_the_scope(self):
        from core import cases
        self.repo(suite())
        self.assertEqual(cases.resolve(self.g, "int/g1", "tests/test_suite.py::PlainClass"),
                         (("tests/test_suite.py", "PlainClass"), None))
        self.assertIsNone(cases.resolve(self.g, "int/g1", "tests/test_suite.py::T9Acceptance")[1])
        self.assertIsNotNone(cases.resolve(self.g, "int/g1", "nosuch.py")[1])
        self.assertIsNotNone(cases.resolve(self.g, "int/g1", "tests/test_suite.py::T99Acceptance")[1])
        text = cases.grant_text("tests/test_suite.py::PlainClass")
        self.assertIn("outside its acceptance cases", text)
        self.assertIn("stays protected", text)
        self.assertIn("that acceptance case only", cases.grant_text({"path": "tests/test_suite.py",
                                                                      "case": "T9Acceptance"}))
        self.assertIn("the whole file", cases.grant_text("tests/test_suite.py"))

    def test_dot_names_and_non_python_resolve(self):
        from core import cases
        self.repo(suite())
        self.write("e2e/app.spec.ts", "test('T12Acceptance x-3.8-y', () => { expect(1).toBe(1); });\n")
        self.commit()
        self.assertEqual(cases.grant_ref("e2e/app.spec.ts::x-3.8-y"), ("e2e/app.spec.ts", "x-3.8-y"))
        self.assertEqual(cases.grant_ref("e2e/app.spec.ts::T12Acceptance x-3.8-y"),
                         ("e2e/app.spec.ts", "T12Acceptance x-3.8-y"))
        self.assertEqual(cases.grant_ref("tests/test_suite.py::x-3.8-y"), ("tests/test_suite.py", "x-3.8-y"))
        self.assertEqual(cases.grant_ref("tests/test_suite.py::PlainClass.test_a"),
                         ("tests/test_suite.py", "PlainClass"))
        why = cases.resolve(self.g, "int/g1", "e2e/app.spec.ts::T12Acceptance x-3.8-y")[1]
        self.assertIn("grant names the whole file (--allow-test e2e/app.spec.ts)", why)
        self.assertNotIn("does not parse", why)
        self.assertEqual(cases.resolve(self.g, "int/g1", "e2e/app.spec.ts"), (("e2e/app.spec.ts", None), None))


class EntryCoversUnits(unittest.TestCase):
    """Issue #91: core.cases.entry_covers is the one rule for what an updates_tests,
    updates_tests_declined or test_updates entry covers; a path ending in `/` names a folder."""

    ROWS = [(("demo/expected/", "demo/expected/case_00.txt"), True),
            (("demo/expected/", "demo/expected/sub/a.json"), True),
            (("./demo/expected/", "demo/expected/case_00.txt"), True),
            (("tests/test_x.py", "tests/test_x.py"), True),
            (("./tests/test_x.py::TestY::test_z", "tests/test_x.py"), True),
            (("demo/expected/", "demo/expected-old/case_00.txt"), False),
            (("demo/expected/", "demo/other/a.txt"), False),
            (("demo/expected/", "demo/expected"), False),
            (("demo/expected", "demo/expected/case_00.txt"), False),
            (("/", "demo/expected/case_00.txt"), False),
            (("./", "tests/test_x.py"), False),
            (("", "tests/test_x.py"), False),
            ((None, "tests/test_x.py"), False)]

    def test_2_the_table(self):
        from core import cases
        for (ref, path), want in self.ROWS:
            with self.subTest(ref=ref, path=path):
                self.assertIs(cases.entry_covers(ref, path), want)

    def test_6_one_rule_one_place(self):
        import auto_fixer
        import ticket_creator
        self.assertFalse(hasattr(ticket_creator, "_test_file"))
        self.assertFalse(hasattr(auto_fixer, "_file_path"))


class CaseGrantLoop(LoopCase):
    """Q1 (A.0) end to end: the fixer rewrites landed #7's case under member #1's acceptance item;
    the round is kept, the event names it and the landed page lists it."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        os.makedirs(os.path.join(self.proj, "cases"))
        with open(os.path.join(self.proj, "cases", "test_case_7.py"), "w") as fh:
            fh.write(case_7())
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "landed #7's case")

    def test_the_rewrite_is_kept_recorded_and_on_the_landed_page(self):
        self.add(1, acceptance=[ITEM])
        self.plan(worker={"1": ["red"]}, fixer={"g1": ["update_tests"]})
        self.env["FAKE_FIXER_FILES"] = json.dumps({"cases/test_case_7.py": case_7(t7="'hi'"), "red.txt": None})
        self.env["FAKE_FIXER_DECLARE"] = json.dumps([CaseGrantUnits.DECL])
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "landed")
        g = self.snap().groups["g1"]
        from core import cases
        ev = [h for h in g["history"] if h["event"] == cases.TEST_EDIT_EVENT]
        self.assertEqual(len(ev), 1, g["history"])
        self.assertEqual(ev[0]["tests"], [CaseGrantUnits.GRANT])
        self.assertIn("'hi'", git(self.proj, "show", "main:cases/test_case_7.py"))
        landed = [r for r in self.snap().inbox.values() if r["kind"] == "landed"]
        self.assertEqual(len(landed), 1)
        self.assertIn("cases/test_case_7.py::T7Acceptance", landed[0]["text"])


class DecisionKeepsCleanCommits(LoopCase):
    """#86 / Q4 (A.1): a decision hand-in keeps the round's clean commits (the clean prefix, and a
    later clean commit that cherry-picks cleanly) and drops only those the audit refuses; the page
    lists both. A dirty tree still drops every commit."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)

    def run_fixer(self, action):
        self.add(1)
        self.plan(worker={"1": ["red"]}, fixer={"g1": [action]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual(g["state"], "stuck", g)
        self.tree = os.path.join(self.tmp, "wt", "fix-g1")
        rows = [row for row in self.snap().inbox.values() if row["kind"] == "decision"]
        self.assertEqual(len(rows), 1, rows)
        return g, rows[0]

    def files(self, rev):
        return git(self.tree, "ls-tree", "-r", "--name-only", rev).split()

    def test_the_clean_prefix_is_kept_and_the_test_change_dropped(self):
        g, page = self.run_fixer("decision_split")
        head = git(self.tree, "rev-parse", "int/g1")
        self.assertNotEqual(head, g["fix_start_sha"])
        self.assertEqual(git(self.tree, "rev-parse", "int/g1^"), g["fix_start_sha"])
        self.assertNotIn("red.txt", self.files("int/g1"))
        self.assertNotIn("tests/test_suite.py", self.files("int/g1"))
        dropped = git(self.tree, "rev-parse", "refs/devloop/dropped/g1-r1")
        self.assertIn("tests/test_suite.py", self.files(dropped))
        self.assertIn("1 of the fixer's 2 commit(s) of round 1 are kept", page["text"])
        self.assertIn(head[:12], page["text"])
        self.assertIn(dropped[:12], page["text"])
        self.assertEqual(g.get("fix_end_sha"), head)

    def test_a_later_clean_commit_is_cherry_picked(self):
        g, page = self.run_fixer("decision_split3")
        files = self.files("int/g1")
        self.assertIn("fixer_note.txt", files)
        self.assertNotIn("red.txt", files)
        self.assertNotIn("tests/test_suite.py", files)
        self.assertEqual(len(git(self.tree, "rev-list", "%s..int/g1" % g["fix_start_sha"]).split()), 2)
        self.assertIn("2 of the fixer's 3 commit(s) of round 1 are kept", page["text"])

    def test_a_dirty_tree_drops_every_commit(self):
        g, page = self.run_fixer("decision_dirty")
        self.assertEqual(git(self.tree, "rev-parse", "int/g1"), g["fix_start_sha"])
        self.assertIn("were not kept", page["text"])


class BlockedTestsPage(LoopCase):
    """#85 (A.2): when the fixer names tests it may not change (blocked_tests), or its group-ready
    note names one, the code builds the page's options: the first is the grant (answering the page
    grants the listed tests, as --allow-test would), never the fixer's note alone."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_suite.py"), "w") as fh:
            fh.write("def test_red():\n    assert False\n")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "an old test")

    def page(self, action):
        self.add(1)
        self.plan(worker={"1": ["red"]}, fixer={"g1": [action]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        rows = [(name, row) for name, row in self.snap().inbox.items() if row["kind"] == "decision"]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def check(self, row):
        self.assertEqual(row.get("allow_tests"), ["tests/test_suite.py"], row)
        first = row["options"][0]
        self.assertEqual(first["action"], "group-ready", row["options"])
        self.assertIn("grant", first["consequence"])
        self.assertNotIn("cancel", row["recommendation"])
        self.assertIn("tests/test_suite.py", row["text"])
        self.assertIn("--allow-test", row["text"])

    def test_blocked_tests_get_options_built_by_the_code(self):
        _name, row = self.page("decision_blocked_tests")
        self.check(row)

    def test_a_note_naming_a_test_gets_them_too(self):
        _name, row = self.page("decision_note_names_test")
        self.check(row)

    def test_answering_the_page_grants_its_tests(self):
        name, _row = self.page("decision_blocked_tests")
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--page", name, "--why", "go")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual([(a["path"], a.get("case")) for a in g.get("allow_tests") or []],
                         [("tests/test_suite.py", None)], g)


class Issue87Loop(LoopCase):
    """#87 end to end: the fixer names `path::PlainClass` (a plain test in a file that also holds
    T9Acceptance) in blocked_tests; the page lists it with its scope, `tickets ready g1 --page P`
    grants it, and the next fixer's change to a module-level line of that file is kept. Page, event
    and the next fixer's prompt state the grant in the same words (core.cases.grant_text)."""

    REF = "tests/test_suite.py::PlainClass"

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        os.makedirs(os.path.join(self.proj, "tests"))
        with open(os.path.join(self.proj, "tests", "test_suite.py"), "w") as fh:
            fh.write(suite())
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "an old test beside a landed case")

    def test_the_granted_module_level_change_is_kept(self):
        from core import cases
        import auto_fixer
        self.add(1)
        self.plan(worker={"1": ["red"]}, fixer={"g1": ["decision_blocked_tests", "update_tests"]})
        self.env["FAKE_FIXER_BLOCKED"] = json.dumps([self.REF])
        self.env["FAKE_FIXER_NOTE"] = "Add the new route to the table the test reads."
        self.env["FAKE_FIXER_FILES"] = json.dumps({"tests/test_suite.py": suite(routes="{'a': 1, 'b': 2}"),
                                                   "red.txt": None})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        rows = [(name, row) for name, row in self.snap().inbox.items() if row["kind"] == "decision"]
        self.assertEqual(len(rows), 1, rows)
        name, row = rows[0]
        self.assertEqual(row.get("allow_tests"), [self.REF], row)
        text = cases.grant_text(self.REF)
        self.assertIn(text, row["text"])
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--page", name, "--why", "grant the page's test")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g = self.snap().groups["g1"]
        self.assertTrue([h for h in g["history"] if text in h["event"]], g["history"])
        self.assertIn("- " + text, auto_fixer.grants_section(g))
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(git(self.proj, "for-each-ref", "refs/devloop/refused"), "")
        self.assertEqual(self.state(1), "landed")
        self.assertIn("'b': 2", git(self.proj, "show", "main:tests/test_suite.py"))
        ev = [h for h in self.snap().groups["g1"]["history"] if h["event"] == cases.TEST_EDIT_EVENT]
        self.assertEqual([t for h in ev for t in h["tests"]], TestUnitGrantUnits.ALLOWED)


class ReadyGroupMainSessionChange(LoopCase):
    """New gap 1 and the --allow-test escape: `tickets ready gN` records a change the main session
    made on int/gN since the page as an event, and stores --allow-test grants on the group."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        for rel, text in (("cases/test_case_7.py", case_7()), ("tests/test_suite.py", suite(marked=False))):
            os.makedirs(os.path.dirname(os.path.join(self.proj, rel)), exist_ok=True)
            with open(os.path.join(self.proj, rel), "w") as fh:
                fh.write(text)
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "a landed case and an old test")
        self.add(1)
        self.plan(worker={"1": ["red"]}, fixer={"g1": ["decision"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.snap().groups["g1"]["state"], "stuck")

    def test_a_commit_on_the_branch_since_the_page_is_an_event(self):
        g = self.snap().groups["g1"]
        old = g["fix_end_sha"]
        tree = os.path.join(self.tmp, "wt", "fix-g1")
        with open(os.path.join(tree, "main_fix.txt"), "w") as fh:
            fh.write("x\n")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "main session fix")
        new = git(tree, "rev-parse", "HEAD")
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--why", "fixed by hand")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        text = "main session changed int/g1: %s..%s" % (old[:12], new[:12])
        self.assertIn(text, res.stdout)
        ev = [h for h in self.snap().groups["g1"]["history"] if h["event"] == text]
        self.assertEqual(len(ev), 1)

    def test_no_change_no_event(self):
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--why", "again")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse([h for h in self.snap().groups["g1"]["history"]
                          if h["event"].startswith("main session changed")])

    def test_allow_test_is_stored_on_the_group(self):
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--allow-test", "cases/test_case_7.py::T7Acceptance",
                          "--allow-test", "tests/test_suite.py", "--why", "they assert what #1 redefined")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        g = self.snap().groups["g1"]
        self.assertEqual([(a["path"], a.get("case")) for a in g["allow_tests"]],
                         [("cases/test_case_7.py", "T7Acceptance"), ("tests/test_suite.py", None)])
        self.assertTrue([h for h in g["history"] if h["event"].startswith("tests granted to the fixer")])

    def test_a_grant_that_names_nothing_on_the_branch_is_refused(self):
        for ref in ("nosuch.py", "tests/test_suite.py::T99Acceptance"):
            with self.subTest(ref):
                res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--allow-test", ref, "--why", "x")
                self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
                g = self.snap().groups["g1"]
                self.assertFalse(g.get("allow_tests"), g)
                self.assertEqual(g["state"], "stuck")

    def test_allow_test_on_a_non_python_case_says_to_grant_the_file(self):
        tree = os.path.join(self.tmp, "wt", "fix-g1")
        spec = os.path.join(tree, "e2e", "app.spec.ts")
        os.makedirs(os.path.dirname(spec), exist_ok=True)
        with open(spec, "w") as fh:
            fh.write("test('T7Acceptance x-3.8-y', () => { expect(1).toBe(1); });\n")
        git(tree, "add", "-A")
        git(tree, "commit", "-q", "-m", "e2e spec")
        ref = "e2e/app.spec.ts::T7Acceptance x-3.8-y"
        res = self.run_py("tickets.py", "ready", "--by", "user", "g1", "--allow-test", ref, "--why", "redefined")
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("--allow-test e2e/app.spec.ts", res.stdout + res.stderr)
        self.assertFalse(self.snap().groups["g1"].get("allow_tests"))


class RoundMarkUnits(LoopCase):
    """F-06 (A.3) and F-16 (A.4) in after_fixer: a fixer that ended while parked before its first
    spawn restarts the same round silently; rc 9 (the agent ran, the round kept nothing) counts the
    round and starts the next one from the same report without a regression, or at max_rounds
    pages."""

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            self.env.pop(key, None)
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in [k for k in os.environ if k.startswith("DEVLOOP_")]:
            os.environ.pop(key, None)
        git(self.proj, "branch", "int/g1", "main")
        self.head = git(self.proj, "rev-parse", "int/g1")

    def ctl(self, forever=True):
        import ticket_controller
        from core.config import Config
        c = ticket_controller.Controller(Config(self.proj), self.pool)
        c.forever = forever
        return c

    def put(self, **fields):
        g = {"id": "g1", "branch": "int/g1", "state": "fixing", "members": [], "fix_round": 2,
             "fix_agent_round": 2, "job": {"kind": "fixer"}, "fix_report": "/r.json"}
        g.update(fields)
        self.pool.update(lambda tx: tx.put_group(g), "test: group g1")

    def test_ended_while_parked_before_the_first_spawn_restarts_silently(self):
        self.put(fix_agent_round=1, fix_start_sha=self.head,
                 waiting={"reason": "quota", "since": "t", "until": "u", "text": ""})
        self.ctl(forever=False).after_fixer("g1", 4)
        g = self.snap().groups["g1"]
        self.assertEqual((g["state"], g["fix_round"], g.get("fix_retry")), ("pr", 1, True), g)
        self.assertNotIn("paused", g)
        self.assertFalse([r for r in self.snap().inbox.values() if r.get("ref") == "g1"])

    def test_rc_9_counts_and_retries_from_the_same_report(self):
        self.put()
        self.ctl(forever=False).after_fixer("g1", 9)
        g = self.snap().groups["g1"]
        self.assertEqual((g["state"], g["fix_round"], g.get("fix_retry"), g.get("fix_report")),
                         ("pr", 2, True, "/r.json"), g)
        self.assertIsNone(g["job"])

    def test_rc_9_at_max_rounds_is_stuck_with_a_page(self):
        report = os.path.join(self.tmp, "red.json")
        with open(report, "w") as fh:
            json.dump({"status": "red", "summary": "full: 1 failing"}, fh)
        self.config(max_rounds=2)
        self.put(fix_report=report)
        self.ctl(forever=False).after_fixer("g1", 9)
        g = self.snap().groups["g1"]
        self.assertEqual(g["state"], "stuck", g)
        rows = [r for r in self.snap().inbox.values() if r.get("ref") == "g1" and r["kind"] == "decision"]
        self.assertEqual(len(rows), 1)
        self.assertIn("full: 1 failing", rows[0]["text"])


class RoundCountsLoop(LoopCase):
    """F-06 / F-16 end to end: a fixer command that cannot start leaves the round unmarked, so it is
    not counted, the group pauses and no regression reruns; a round that kept nothing starts the
    next fixer from the same report, without a regression in between."""

    def setUp(self):
        super().setUp()
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)

    @staticmethod
    def regressions(g):
        return len([h for h in g["history"] if h["event"] == "regression started"])

    def test_an_unstartable_fixer_command_is_not_a_counted_round(self):
        agents = {r: AGENT for r in ROLES}
        agents["fixer"] = [os.path.join(self.tmp, "no-such-fixer"), "--model", "fake"]
        self.config(agents=agents)
        self.add(1)
        self.plan(worker={"1": ["red"]})
        res = self.controller()
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        g = self.snap().groups["g1"]
        self.assertIsNone(g.get("fix_agent_round"), g)   # the round's agent never started: no mark
        self.assertEqual(g["fix_round"], 0)
        self.assertEqual(g["paused"]["reason"], "fixer")
        self.assertEqual(self.regressions(g), 1, g["history"])

    def test_a_round_that_kept_nothing_starts_the_next_without_a_regression(self):
        self.add(1)
        self.plan(worker={"1": ["red"]}, fixer={"g1": ["nohand_commit", "fix"]})
        res = self.controller()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.state(1), "landed")
        g = self.snap().groups["g1"]
        self.assertEqual(g["fix_round"], 2)
        self.assertEqual(self.regressions(g), 2, [h["event"] for h in g["history"]])


class MergerRejectedPage(MergerLoop):
    """F-12 (A.5): a merger that judges the group's note an injection gets the fixer's injection
    page (for the user), not the main session's merge page."""

    def test_a_rejected_merger_hand_in_is_the_injection_page(self):
        g = self.run_group(["rejected"])
        self.assertEqual(g["state"], "stuck")
        row = self.page()
        self.assertNotEqual(row.get("audience"), "main", row)
        self.assertIn("prompt injection", row["text"])


class ResetGuardUnits(GitIsolatedCase):
    """F-02 (A.6): a reset back to the round's start refuses (BranchMoved, nothing reset) when the
    branch moved somewhere that neither descends from the start nor lies behind it."""

    def setUp(self):
        super().setUp()
        import auto_fixer
        from core.gitx import Git
        self.fixer = auto_fixer
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        git(self.tmp, "init", "-q", "-b", "main")
        self.write("a.txt", "a\n")
        self.commit()
        git(self.tmp, "checkout", "-q", "-b", "int/g1")
        self.write("b.txt", "b\n")
        self.start = self.commit()
        git(self.tmp, "checkout", "-q", "-B", "int/g1", "main")
        self.write("c.txt", "c\n")
        self.moved = self.commit()
        self.g = Git(self.tmp)
        self.pool = mock.Mock()

    def write(self, path, text):
        with open(os.path.join(self.tmp, path), "w") as fh:
            fh.write(text)

    def commit(self):
        git(self.tmp, "add", "-A")
        git(self.tmp, "commit", "-q", "-m", "c")
        return git(self.tmp, "rev-parse", "HEAD")

    def test_drop_round_refuses(self):
        with self.assertRaises(self.fixer.BranchMoved):
            self.fixer.drop_round(self.pool, self.g, "g1", "int/g1", 1, self.start, "main", "decision")
        self.assertEqual(git(self.tmp, "rev-parse", "int/g1"), self.moved)

    def test_merge_reset_refuses(self):
        """#93: the merge step's reset detaches at the pass's head and moves no branch, so a branch
        that moved elsewhere keeps its sha and nothing is raised."""
        self.fixer._merge_reset(self.g, self.start)
        self.assertEqual(git(self.tmp, "rev-parse", "HEAD"), self.start)
        self.assertNotEqual(subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=self.tmp).returncode, 0)
        self.assertEqual(git(self.tmp, "rev-parse", "int/g1"), self.moved)

    def test_a_branch_behind_the_start_is_put_back(self):
        git(self.tmp, "reset", "-q", "--hard", "main")
        self.fixer.drop_round(self.pool, self.g, "g1", "int/g1", 1, self.start, "main", "decision")
        self.assertEqual(git(self.tmp, "rev-parse", "int/g1"), self.start)


if __name__ == "__main__":
    unittest.main()
