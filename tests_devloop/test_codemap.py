"""codemap.build: one line per file (path, module doc, top-level classes); test files by path only;
test roots folded (D-115); test helpers with signatures and the test guide (#72)"""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LOOP, GitIsolatedCase  # noqa: E402

from core import codemap  # noqa: E402


class CodeMapBuild(GitIsolatedCase):
    def setUp(self):
        super().setUp()
        self.tree = tempfile.mkdtemp(prefix="codemap-")
        self.addCleanup(shutil.rmtree, self.tree, True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.tree, check=True)
        files = {
            "tests/test_a.py": '"""Alpha tests."""\n\nclass Alpha:\n    """A class."""\n\n    def check(self):\n        """Checks."""\n\ndef run_it(x):\n    """Runs."""\n',
            "pkg/test_b.py": '"""Beta."""\n\ndef b():\n    pass\n',
            "tests/helper.py": '"""Helps."""\n\nclass Help:\n    """Helper class."""\n\n    def go(self, n):\n        """Goes."""\n\ndef util(y):\n    """Utility."""\n',
            "pkg/mod.py": '"""Mod."""\n\ndef _private(x):\n    """Hidden."""\n\ndef public(a, *r):\n    """Shown."""\n',
            "pkg/run.sh": "#!/bin/sh\n# Runs it.\necho hi\n",
        }
        for rel, text in files.items():
            path = os.path.join(self.tree, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        subprocess.run(["git", "add", "-A"], cwd=self.tree, check=True)
        self.text = codemap.build(self.tree)

    def test_test_files_are_listed_by_path_only(self):
        self.assertTrue(self.text.endswith("\ntests/test_a.py\n"))
        self.assertIn("\npkg/test_b.py\n", self.text)
        for gone in ("Alpha", "check", "run_it", "Beta", "tests/test_a.py -"):
            self.assertNotIn(gone, self.text)

    def test_one_line_per_file_with_module_doc_and_class_names_only(self):
        self.assertIn("\ntests/helper.py - Helps. [classes: Help]\n", self.text)
        self.assertIn("\npkg/mod.py - Mod.\n", self.text)
        for gone in ("Helper class", "go(", "Goes", "util", "Utility", "public", "Shown", "_private", "##"):
            self.assertNotIn(gone, self.text)
        body = self.text[len(codemap.HEADER):].strip().splitlines()
        self.assertEqual(body, ["pkg/mod.py - Mod.", "pkg/run.sh - Runs it.", "pkg/test_b.py",
                                "tests/helper.py - Helps. [classes: Help]", "tests/test_a.py"])

    def test_long_docstrings_are_cut_short(self):
        path = os.path.join(self.tree, "pkg/long.py")
        with open(path, "w") as fh:
            fh.write('"""%s"""\n' % ("word " * 60))
        subprocess.run(["git", "add", "-A"], cwd=self.tree, check=True)
        line = next(x for x in codemap.build(self.tree).splitlines() if x.startswith("pkg/long.py"))
        self.assertLessEqual(len(line), len("pkg/long.py - ") + 100)
        self.assertTrue(line.endswith("..."), line)

    def test_header_names_how_to_use_the_map(self):
        self.assertTrue(self.text.startswith(codemap.HEADER))
        self.assertIn("pick which files to open, then Grep/Read", codemap.HEADER)

    def test_keepdags_own_map_stays_small(self):
        """The map of this repository, with its configured test roots, stays well under 15 KB (it was
        89 KB with every function's parameters)."""
        home = os.path.dirname(LOOP)
        cfg = mock.Mock(raw={"tests": {"unittest": {"roots": ["tests", "tests_devloop"]}}})
        text = codemap.build(home, roots=codemap.test_roots(cfg))
        self.assertLess(len(text.encode()), 15 * 1024, "%d bytes" % len(text.encode()))
        self.assertIn("\ndevloop/core/codemap.py - ", text)


class CodeMapFolding(GitIsolatedCase):
    """D-115: each configured test root is one summary line; harnesses and *_test.* / *.test.*
    files are listed by path only."""

    FILES = {
        "tests/test_a.py": '"""A."""\n\ndef a():\n    """Hidden."""\n',
        "tests/helper.py": '"""Helps."""\n\ndef util(y):\n    """Utility."""\n',
        "tests/sub/data.json": "{}\n",
        "cases/test_c.py": '"""C."""\n',
        "pkg/loop_harness.py": '"""Harness."""\n\ndef make():\n    """Makes."""\n',
        "pkg/thing_test.go": "// Thing tests.\npackage pkg\n",
        "web/app.test.js": "// App tests.\n",
        "pkg/mod.py": '"""Mod."""\n\ndef public(a):\n    """Shown."""\n',
    }

    def setUp(self):
        super().setUp()
        self.tree = tempfile.mkdtemp(prefix="codemap-")
        self.addCleanup(shutil.rmtree, self.tree, True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.tree, check=True)
        for rel, text in self.FILES.items():
            path = os.path.join(self.tree, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        subprocess.run(["git", "add", "-A"], cwd=self.tree, check=True)

    def test_each_test_root_is_one_line(self):
        text = codemap.build(self.tree, roots=("tests", "cases"))
        self.assertIn("\ncases/ - test root: 1 file, not listed\n", text)
        self.assertIn("\ntests/ - test root: 3 files, not listed\n", text)
        for gone in ("tests/test_a.py", "tests/helper.py", "Utility", "cases/test_c.py", "data.json"):
            self.assertNotIn(gone, text)
        self.assertIn("\npkg/mod.py - Mod.\n", text)

    def test_harness_and_test_named_files_are_listed_by_path_only(self):
        text = codemap.build(self.tree, roots=("tests", "cases"))
        self.assertIn("\npkg/loop_harness.py\n", text)
        self.assertIn("\npkg/thing_test.go\n", text)
        self.assertIn("\nweb/app.test.js\n", text)
        for gone in ("Harness", "make()", "Thing tests", "App tests"):
            self.assertNotIn(gone, text)

    def test_roots_come_from_tests_unittest_roots_folders_only(self):
        cfg = mock.Mock(raw={"tests": {"unittest": {"roots": ["tests/", "./", "src/**/test_*.py", "cases"]}}})
        self.assertEqual(codemap.test_roots(cfg), ("tests", "cases"))
        self.assertEqual(codemap.test_roots(mock.Mock(raw={})), ())

    def test_for_run_writes_the_map_into_the_run_dir_and_names_it(self):
        run_dir = tempfile.mkdtemp(prefix="codemap-run-")
        self.addCleanup(shutil.rmtree, run_dir, True)
        cfg = mock.Mock(raw={"tests": {"unittest": {"roots": ["tests"]}}}, code_map=True)
        line = codemap.for_run(cfg, self.tree, run_dir)
        self.assertEqual(line, os.path.join(run_dir, "code-map.md"))
        with open(line) as fh:
            self.assertIn("\ntests/ - test root: 3 files, not listed\n", fh.read())

    def test_for_run_on_a_tree_that_is_not_a_checkout_names_why(self):
        run_dir = tempfile.mkdtemp(prefix="codemap-run-")
        self.addCleanup(shutil.rmtree, run_dir, True)
        line = codemap.for_run(mock.Mock(raw={}, code_map=True), os.path.join(run_dir, "gone"), run_dir)
        self.assertTrue(line.startswith("unavailable (it could not be built: "), line)
        self.assertFalse(os.path.exists(os.path.join(run_dir, "code-map.md")))
        self.assertIn("devloop.code_map is false", codemap.for_run(mock.Mock(code_map=False), self.tree, run_dir))


HARNESS = '''"""Drive a page in every engine."""
import os


def run(case, url="http://x", *, engines=None, timeout=30.5, retries=-1, opts={}, sep=os.sep, **kw):
    """Run one case in every engine.

    Not this line.
    """


async def fetch(path, /, data=(), *rest):
    """Fetch it."""


def _private(x):
    """Hidden."""


class Page(Base, mixin.Mix):
    """A loaded page."""

    def __init__(self, url, engine="chromium"):
        pass

    def click(self, selector, wait=True):
        """Click it."""

    def _hidden(self):
        """Hidden too."""

    @property
    def title(self):
        """The title."""

    @staticmethod
    def make(a, b=None):
        pass

    @classmethod
    def load(cls, path):
        pass
'''


class CodeMapHelpers(GitIsolatedCase):
    """#72: the files tests.helpers names are listed at the end of the map with their public
    functions and classes, signatures and first docstring lines, even inside a test root; the test
    files around them stay unlisted."""

    FILES = {
        "demo/browser_harness.py": HARNESS,
        "demo/test_web_states.py": '"""Web states."""\n\n\ndef run(name, engines=("a", "b")):\n    """Run the states."""\n',
        "demo/web_probe.py": "def broken(:\n",
        "demo/probe.js": "// Probe.\nexport function probe() {}\n",
        "demo/test_other.py": '"""Other."""\n\n\ndef test_x():\n    """Not listed."""\n',
        "pkg/mod.py": '"""Mod."""\n\n\ndef public(a):\n    """Shown."""\n',
    }

    def setUp(self):
        super().setUp()
        self.tree = tempfile.mkdtemp(prefix="codemap-")
        self.addCleanup(shutil.rmtree, self.tree, True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.tree, check=True)
        for rel, text in self.FILES.items():
            self.write(rel, text)

    def write(self, rel, text):
        path = os.path.join(self.tree, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)
        subprocess.run(["git", "add", "-A"], cwd=self.tree, check=True)

    def build(self, helpers):
        return codemap.build(self.tree, roots=("demo",), helpers=helpers)

    def section(self, text):
        self.assertIn("\n## Test helpers (tests.helpers)\n", text)
        return text[text.index("## Test helpers"):]

    def test_functions_and_classes_with_signatures_and_first_docstring_lines(self):
        part = self.section(self.build(("demo/browser_harness.py",)))
        lines = part.splitlines()
        start = lines.index("demo/browser_harness.py - Drive a page in every engine.")
        self.assertEqual(lines[start + 1:], [
            "  def run(case, url='http://x', *, engines=None, timeout=30.5, retries=-1, opts={}, sep=os.sep, **kw)"
            " - Run one case in every engine.",
            "  async def fetch(path, /, data=(), *rest) - Fetch it.",
            "  class Page(Base, mixin.Mix) - A loaded page.",
            "    __init__(url, engine='chromium')",
            "    click(selector, wait=True) - Click it.",
            "    title (property) - The title.",
            "    make(a, b=None)",
            "    load(path)",
        ])
        for gone in ("_private", "Hidden", "Not this line", "_hidden"):
            self.assertNotIn(gone, part)

    def test_a_helper_inside_a_test_root_is_listed_and_its_test_files_are_not(self):
        text = self.build(("demo/browser_harness.py", "demo/test_web_states.py"))
        self.assertIn("\ndemo/ - test root: 3 files, not listed (its test helpers are listed at the end)\n", text)
        part = self.section(text)
        self.assertIn("\ndemo/test_web_states.py - Web states.\n  def run(name, engines=(...)) - Run the states.\n",
                      part)
        for gone in ("test_other", "test_x", "Not listed", "web_probe", "probe.js"):
            self.assertNotIn(gone, text)
        self.assertIn("\npkg/mod.py - Mod.\n", text)
        self.assertNotIn("public(a)", text)

    def test_a_helper_that_cannot_be_parsed_or_is_not_python_is_one_path_line(self):
        part = self.section(self.build(("demo/web_*.py", "demo/*.js")))
        self.assertIn("\ndemo/web_probe.py - %d bytes (could not be parsed: SyntaxError)\n"
                      % len(self.FILES["demo/web_probe.py"]), part)
        self.assertIn("\ndemo/probe.js - %d bytes (not parsed: only Python helpers are listed with signatures)\n"
                      % len(self.FILES["demo/probe.js"]), part)
        self.assertNotIn("broken", part)
        self.assertNotIn("browser_harness", part)

    def test_a_folder_entry_takes_every_file_under_it(self):
        self.write("demo/helpers/a.py", '"""A."""\n\n\ndef one():\n    """One."""\n')
        self.write("demo/helpers/sub/b.py", '"""B."""\n\n\nclass Two:\n    """Two."""\n')
        part = self.section(self.build(("demo/helpers",)))
        self.assertIn("\ndemo/helpers/a.py - A.\n  def one() - One.\n", part)
        self.assertIn("\ndemo/helpers/sub/b.py - B.\n  class Two - Two.\n", part)

    def test_one_file_lists_at_most_helper_file_lines_entries(self):
        many = "".join('def f%02d(x=1):\n    """F."""\n\n\n' % i for i in range(codemap.HELPER_FILE_LINES + 7))
        self.write("demo/many.py", many)
        part = self.section(self.build(("demo/many.py",)))
        self.assertEqual(part.count("  def f"), codemap.HELPER_FILE_LINES)
        self.assertIn("\n  ... 7 more not listed; read demo/many.py\n", part)

    def test_the_whole_section_is_capped_and_names_the_files_left_out(self):
        block = "".join('def g%02d(alpha, beta=None, *, gamma="a long default value here"):\n    """%s"""\n\n\n'
                        % (i, "word " * 15) for i in range(30))
        for n in range(12):
            self.write("demo/big%02d.py" % n, block)
        part = self.section(self.build(("demo/big*.py",)))
        self.assertLess(len(part), codemap.HELPER_CHARS + 700)
        last = part.rstrip("\n").splitlines()[-1]
        self.assertRegex(last, r"^\.\.\. \d+ more helper files not listed \(this section is capped at %d "
                               r"characters\): demo/big\d\d\.py" % codemap.HELPER_CHARS)
        self.assertIn("demo/big11.py", last)
        self.assertIn("\ndemo/big00.py\n", part)

    def test_entries_outside_the_repository_are_left_out(self):
        cfg = mock.Mock(raw={"tests": {"helpers": ["demo/x.py", "../other/h.py", "/etc/h.py", "~/h.py",
                                                   "demo/../../h.py", "", 5, "./demo/y.py"]}})
        self.assertEqual(codemap.helper_rules(cfg), ("demo/x.py", "demo/y.py"))
        self.assertEqual(codemap.helper_rules(mock.Mock(raw={})), ())

    def test_for_run_lists_the_configured_helpers(self):
        run_dir = tempfile.mkdtemp(prefix="codemap-run-")
        self.addCleanup(shutil.rmtree, run_dir, True)
        cfg = mock.Mock(raw={"tests": {"roots": ["demo"], "helpers": ["demo/browser_harness.py"]}}, code_map=True)
        with open(codemap.for_run(cfg, self.tree, run_dir)) as fh:
            text = fh.read()
        self.assertIn("\n  class Page(Base, mixin.Mix) - A loaded page.\n", text)
        self.assertIn("\ndemo/ - test root: 4 files, not listed (its test helpers are listed at the end)\n", text)


class TestGuide(unittest.TestCase):
    """#72: tests.guide's text, capped, is the prompt section "How tests are written in this
    project"; a missing file or a path outside the repository gives no section."""

    def setUp(self):
        self.tree = tempfile.mkdtemp(prefix="guide-")
        self.addCleanup(shutil.rmtree, self.tree, True)
        os.makedirs(os.path.join(self.tree, "docs"))

    def guide(self, value, text=None):
        if text is not None:
            with open(os.path.join(self.tree, "docs", "TESTS.md"), "w") as fh:
                fh.write(text)
        return codemap.guide_section(mock.Mock(raw={"tests": {"guide": value}}), self.tree)

    def test_the_guide_text_under_its_heading(self):
        out = self.guide("docs/TESTS.md", "# Tests\n\nUse the harness: run(case).\n")
        self.assertTrue(out.startswith("## How tests are written in this project\n\n"), out)
        self.assertIn("(docs/TESTS.md)", out)
        self.assertIn("What to test still comes from the ticket.", out)
        self.assertTrue(out.endswith("\n# Tests\n\nUse the harness: run(case).\n"), out)

    def test_a_long_guide_is_cut_with_a_line_naming_the_file(self):
        text = "".join("line %04d of the guide\n" % i for i in range(1000))
        out = self.guide("docs/TESTS.md", text)
        self.assertIn("line 0000 of the guide", out)
        self.assertNotIn("line 0999", out)
        self.assertTrue(out.endswith("\n\n(The guide is truncated here at %d characters; read docs/TESTS.md for "
                                     "the rest.)\n" % codemap.GUIDE_LIMIT), out[-200:])
        body = out[out.index("line 0000"):out.index("\n\n(The guide is truncated")]
        self.assertLessEqual(len(body), codemap.GUIDE_LIMIT)
        self.assertTrue(body.endswith(" of the guide"), body[-40:])      # cut at a line end

    def test_no_section_when_unset_missing_empty_or_outside_the_repository(self):
        outside = tempfile.mkdtemp(prefix="guide-out-")
        self.addCleanup(shutil.rmtree, outside, True)
        with open(os.path.join(outside, "secret.md"), "w") as fh:
            fh.write("secret\n")
        os.symlink(os.path.join(outside, "secret.md"), os.path.join(self.tree, "docs", "link.md"))
        self.assertTrue(self.guide("docs/TESTS.md", "Real guide.\n").startswith("##"))   # precondition
        for value in (None, "", "docs/missing.md", os.path.join(outside, "secret.md"),
                      "../" + os.path.basename(outside) + "/secret.md", "docs/../../secret.md",
                      "docs/link.md", "~/secret.md", 7):
            self.assertEqual(self.guide(value), "", value)
        self.assertEqual(self.guide("docs/TESTS.md", "\n  \n"), "")
        self.assertEqual(codemap.guide_section(mock.Mock(raw={}), self.tree), "")

    def test_the_prompts_marks_in_the_guide_are_defused(self):
        out = self.guide("docs/TESTS.md", "See <<devloop:memory>> and <<devloop:code-map>>.\n")
        self.assertIn("See <<devloop-memory>>", out)
        self.assertNotIn("<<devloop:", out)
