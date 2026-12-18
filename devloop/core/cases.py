"""Acceptance cases and test files as git sees them: what a branch changed in them between two
revisions. Shared by ticket_issuer (a ticket branch changes the verifier's cases only where the
worker declared it, D-110) and auto_fixer (a fix round changes no case and no test, issue #36,
except an old test a member ticket redefines, issue #58: fixer_edits lists those for the pages)."""

import ast
import re

from .gitx import GitError

# the ticket id inside a case name that carries some ticket's case mark
CASE_RE = re.compile(r"T([0-9]+)Acceptance")
_PY_DOTTED_RE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


def case_mark(ident):
    """The name every acceptance case of ticket N carries, so the verifier's cases and the
    implementer's unit tests never collide (D-084 Q8) and the red check can find them."""
    return "T%sAcceptance" % ident


def case_definitions(git, rev, mark):
    """{(path, name): [ast.dump, ...]} of every class / function whose name contains mark, in the
    .py files at rev (a sha) that contain mark; a file that does not parse is (path, None):
    ["SyntaxError ..."]. Line numbers, comments and order of definitions do not count."""
    res = git.run("grep", "-l", "-F", mark, rev, "--", "*.py", check=False)
    if res.rc == 1:
        return {}
    if not res.ok:
        raise GitError("git grep failed at %s: %s" % (rev, (res.err or res.out).strip()))
    found = {}
    for line in res.out.splitlines():
        path = line[len(rev) + 1:] if line.startswith(rev + ":") else line
        if not path:
            continue
        source = git.run("show", "%s:%s" % (rev, path)).out
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            found[(path, None)] = ["SyntaxError: %s" % exc]
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and mark in node.name:
                found.setdefault((path, node.name), []).append(ast.dump(node))
    return found


def grant_ref(entry):
    """(path, name or None) of a test reference or grant: "path", "path::Name" or {"path", "case"};
    `/`-separated, no leading ./, a Python dotted path ("Plain.test_a") cut to its top-level name."""
    if isinstance(entry, dict):
        path, _, name = str(entry.get("path") or "").partition("::")
        name = entry.get("case") or name
    else:
        path, _, name = str(entry or "").partition("::")
    path = path.strip().replace("\\", "/")
    path = path[2:] if path.startswith("./") else path
    name = str(name or "").strip() or None
    if name and path.endswith(".py") and _PY_DOTTED_RE.fullmatch(name):
        name = name.split(".", 1)[0]
    return path, name


def grant_covers(grant, unit):
    """True when a person's grant (grant_ref form) covers the test unit (path, case) a round
    changed (RoundChange: a case-marked definition, or case None = the file outside its acceptance
    cases): a bare path covers every unit of the file, a case-mark name only that case, any other
    name (a plain test) the file outside its acceptance cases."""
    path, name = grant_ref(grant)
    if not path or path != unit[0]:
        return False
    if name is None:
        return True
    return unit[1] == name if CASE_RE.search(name) else unit[1] is None


def entry_covers(ref, path):
    """Issue #91: True when `ref`, the "path" of an `updates_tests` or `updates_tests_declined`
    entry or of a fixer's `test_updates` entry, covers file `path` (repo-relative, `/`-separated,
    as git lists it). A ref ending in `/` names a folder and covers every file under it at any
    depth, not a sibling that only shares the prefix ("demo/expected/" is not
    "demo/expected-old/"); any other ref names one file (a ::id is cut, grant_ref)."""
    ref = grant_ref(ref)[0]
    if ref.endswith("/"):
        folder = ref.rstrip("/")
        return bool(folder) and folder != "." and path.startswith(folder + "/")
    return bool(ref) and ref == path


def grant_text(grant):
    """The one sentence every page, prompt and event uses for what a grant lets the fixer rewrite."""
    path, name = grant_ref(grant)
    if name is None:
        return "%s (the whole file, its acceptance cases too)" % path
    if CASE_RE.search(name):
        return "%s::%s (that acceptance case only)" % (path, name)
    return ("%s::%s (the file outside its acceptance cases; every T<id>Acceptance class or function in it "
            "stays protected)" % (path, name))


def resolve(git, rev, entry):
    """(grant_ref(entry), why): why is None when the grant names something at rev (a sha or
    branch): the file exists there, and a case-mark name is defined in it (a Python file: the
    audit splits only those by case, #98); else why it does not."""
    path, name = ref = grant_ref(entry)
    if not path:
        return ref, "a grant needs a path (PATH or PATH::Name), not %r" % (entry,)
    shown = git.run("show", "%s:%s" % (rev, path), check=False)
    if not shown.ok:
        return ref, "%s is not on %s" % (path, rev)
    if name is None or not CASE_RE.search(name):
        return ref, None
    if not path.endswith(".py"):
        return ref, ("%s is not a Python file: devloop checks a fixer's changes there file by file, so a "
                     "grant names the whole file (--allow-test %s), not a case in it" % (path, path))
    try:
        tree = ast.parse(shown.out)
    except SyntaxError:
        return ref, "%s does not parse at %s, so its case %s cannot be found" % (path, rev, name)
    if any(isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
           for n in ast.walk(tree)):
        return ref, None
    return ref, "%s defines no %s at %s" % (path, name, rev)


def changed_definitions(mine, theirs):
    """The (path, name) keys whose definitions differ between two case_definitions results,
    sorted by path and name."""
    return sorted((k for k in set(mine) | set(theirs) if mine.get(k) != theirs.get(k)),
                  key=lambda k: (k[0], k[1] or ""))


def _as_list(value):
    return [str(v).replace("\\", "/").strip() for v in (value if isinstance(value, list) else [value]) if v]


def _is_glob(rule):
    return any(ch in rule for ch in "*?[")


def test_roots(cfg):
    """The project's test locations (board/config.json `tests`) as is_test_path rules, a tuple of
    strings: every `tests.roots` entry as written (a folder or a glob, #50); every
    `tests.junit.files` entry as written (a glob or a file); and for every `tests.unittest.roots`
    folder only its discovery pattern, `<root>/**/<tests.unittest.pattern>` (default test_*.py):
    a discovery start folder also holds the code its tests sit next to (#51)."""
    raw = getattr(cfg, "raw", None) or {}
    tests = raw.get("tests") or {}
    tests = tests if isinstance(tests, dict) else {}
    unit = tests.get("unittest") if isinstance(tests.get("unittest"), dict) else {}
    junit = tests.get("junit") if isinstance(tests.get("junit"), dict) else {}
    pattern = str(unit.get("pattern") or "test_*.py")
    out = _as_list(tests.get("roots"))
    for root in _as_list(unit.get("roots")):
        root = root.strip("/")
        out.append("**/" + pattern if root in ("", ".") else "%s/**/%s" % (root, pattern))
    out += _as_list(junit.get("files"))
    return tuple(out)


def glob_match(path, pattern):
    """`path` (relative, `/`-separated) matches the glob `pattern` as Python's recursive glob reads
    it: `*`, `?` and `[...]` stay inside one folder level, `**` spans any number of levels."""
    rx, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx, i = rx + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            rx, i = rx + ".*", i + 2
        elif pattern[i] == "*":
            rx, i = rx + "[^/]*", i + 1
        elif pattern[i] == "?":
            rx, i = rx + "[^/]", i + 1
        elif pattern[i] == "[" and "]" in pattern[i + 2:]:
            j = pattern.index("]", i + 2)
            inner = pattern[i + 1:j]
            inner = "^" + inner[1:] if inner.startswith("!") else inner
            rx, i = rx + "[" + inner.replace("\\", "\\\\") + "]", j + 1
        else:
            rx, i = rx + re.escape(pattern[i]), i + 1
    return re.fullmatch(rx, path) is not None


def _matches(path, rule):
    rule = rule.replace("\\", "/").strip()
    if rule.startswith("./"):
        rule = rule[2:]
    if _is_glob(rule):
        return glob_match(path, rule)
    rule = rule.strip("/")
    return bool(rule) and rule != "." and (path == rule or path.startswith(rule + "/"))


def is_test_path(path, roots=()):
    """A path the project's tests live in: one a rule of `roots` (test_roots(cfg)) takes, any
    conftest.py, and by the usual conventions a tests/ or test/ folder, test_*.py, *_test.*,
    *.test.*, *.spec.*. A rule is a glob (the files it matches) or a folder or file (the file and
    everything under the folder)."""
    path = path.replace("\\", "/")
    parts = path.split("/")
    base = parts[-1]
    if "__pycache__" in parts or base.endswith((".pyc", ".pyo")):
        return False                                    # generated, not a test
    if base == "conftest.py" or any(_matches(path, r) for r in roots or ()):
        return True
    if any(p in ("test", "tests", "__tests__") for p in parts[:-1]):
        return True
    return bool(re.match(r"test_.+\.py$", base) or re.search(r"_test\.[^.]+$", base)
                or re.search(r"\.(test|spec)\.[^.]+$", base))


def blob(git, rev, path):
    """The blob sha of path at rev, or None when it is not there."""
    res = git.run("rev-parse", "--verify", "--quiet", "%s:%s" % (rev, path), check=False)
    return res.out.strip() if res.ok else None


def _names(text):
    """The paths of a `-z --name-only` listing."""
    return [p for p in text.split("\0") if p.strip()]


def _hunk_lines(patch, parents=1):
    """(marks, text) of every line inside the hunks of a patch: one mark column per parent (a
    plain diff has one, git's combined diff of a merge one per parent)."""
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith("@" * (parents + 1) + " "):
            in_hunk = True
        elif line.startswith("diff "):
            in_hunk = False
        elif in_hunk and len(line) >= parents and line[0] in "+- ":
            yield line[:parents], line[parents:]


_NUMBER = re.compile(r"(?<![\w.])\d+(?![\w.])")       # a whole number standing alone (not g153, not 1.5)


def _shape(line):
    """The line with its whole numbers blanked."""
    return _NUMBER.sub("#", line)


def _by_shape(lines):
    """shape -> the lines with numbers that have it."""
    out = {}
    for line in lines:
        if _NUMBER.search(line):
            out.setdefault(_shape(line), []).append(line)
    return out


def _text(git, rev, path):
    """The lines of path at rev ([] when it is not there)."""
    res = git.run("show", "%s:%s" % (rev, path), check=False)
    return res.out.splitlines() if res.ok else []


class RoundChange:
    """What the commits from old to new (a fix round: fix_start_sha..HEAD) changed themselves,
    computed once and read by every check of the round (auto_fixer's audit, its dropped-round
    page, round_changes). `also` is main when the round merged it; `roots` the project's test roots.

    The round's own changes (issue #61, #62, D-125): every path a non-merge commit changed, all its
    lines; in a merge commit, a line added against every parent (text in none of them) or removed
    against every parent (text all of them had) - a conflict resolved by keeping each side's lines
    unchanged (their union, or one side) is none of the merge's own, nor is a number both sides
    changed from one base value settled as base + both changes (issue #63, `_summed`). One more: a merge that dropped
    lines main had added since the merge base (a conflict settled by keeping the other side whole,
    or the file deleted) - `dropped_main`, those lines count as the round's own removals. The
    commits walked are old..new less what `also` holds: main's own commits are not the round's.
    Renames are not followed: a renamed file is a deletion and an addition. When old is not an
    ancestor of new, every path and line of the net diff counts.

    cases: [(path, case name, ticket id)] of changed definitions carrying a case mark ((path, None,
    None) for a case file that does not parse); tests: changed test files (is_test_path), whatever
    changed in them (imports too, D-110) beyond the cases listed. Both leave out what came from
    main: at new exactly as at `also`, and changed on `also` since the merge base; a path a commit
    of the round put back to how it was at old, though a merge brought in another version, counts."""

    MARK = "Acceptance"

    def __init__(self, git, old, new, also=None, roots=()):
        self.git, self.old, self.new, self.also, self.roots = git, old, new, also, tuple(roots)
        self.merged_in, self.dropped_main = [], {}
        self._commits, self._merge_lines = {}, {}      # path -> [non-merge sha]; path -> [(sign, text, merge sha)]
        self._dropped_by = {}                           # path -> the merge sha that dropped main's lines there
        self._summed_memo, self._not_summed = {}, {}    # (merge, path) -> {line: why it is not a sum}
        self.own = self._walk() if git.is_ancestor(old, new) else None
        self.base = None
        if also:
            res = git.run("merge-base", old, also, check=False)
            self.base = res.out.strip() if res.ok and res.out.strip() else None
        self.cases, self.tests = self._changes()

    def _walk(self):
        git, own = self.git, set()
        walk = ["rev-list", "--parents", "%s..%s" % (self.old, self.new)] + (["--not", self.also] if self.also else [])
        for line in git.out(*walk).splitlines():
            sha, parents = line.split()[0], line.split()[1:]
            if len(parents) <= 1:
                for path in _names(git.out("diff-tree", "--no-commit-id", "--name-only", "--no-renames",
                                           "-r", "-z", "--root", sha)):
                    own.add(path)
                    self._commits.setdefault(path, []).append(sha)
                continue
            self.merged_in += parents[1:]
            n = len(parents)
            for path in _names(git.out("diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "-c", sha)):
                rows = [("+" if marks == "+" * n else "-", text)
                        for marks, text in _hunk_lines(git.out("diff-tree", "--no-commit-id", "--cc", "-r", sha,
                                                               "--", path), n)
                        if marks in ("+" * n, "-" * n)]
                summed = self._summed(sha, parents, path)
                rows = [(s, t, sha) for s, t in rows if t not in summed[s]]
                if rows:
                    own.add(path)
                    self._merge_lines.setdefault(path, []).extend(rows)
            for theirs in parents[1:]:
                own.update(self._dropped(sha, parents[0], theirs))
        return own

    def _dropped(self, merge, ours, theirs):
        """The paths where `merge` lost lines `theirs` (main) added since its merge base with
        `ours` (recorded in dropped_main): lines of theirs' version the merge removed, which theirs
        added, and which the merge result holds fewer times than theirs does."""
        git = self.git
        res = git.run("merge-base", ours, theirs, check=False)
        if not (res.ok and res.out.strip()):
            return []
        base = res.out.strip()
        differ = set(_names(git.out("diff", "--name-only", "--no-renames", "-z", theirs, merge)))
        found = []
        for path in _names(git.out("diff", "--name-only", "--no-renames", "-z", base, theirs)):
            if path not in differ:
                continue
            added = {t for m, t in _hunk_lines(git.out("diff", "--no-renames", "-U0", base, theirs, "--", path))
                     if m == "+"}
            summed = self._summed(merge, [ours, theirs], path)["-"]
            lost = [t for m, t in _hunk_lines(git.out("diff", "--no-renames", "-U0", theirs, merge, "--", path))
                    if m == "-" and t in added and t not in summed]
            if lost:
                kept, main = _text(git, merge, path), _text(git, theirs, path)
                lost = [t for t in lost if kept.count(t) < main.count(t)]
            if lost:
                self.dropped_main.setdefault(path, []).extend(lost)
                self._dropped_by.setdefault(path, merge)
                found.append(path)
        return found

    def _summed(self, merge, parents, path):
        """Issue #63: the lines of a two-parent merge that settle a number both sides changed from
        the same base value, as base + each side's change ({"+": result lines, "-": the parents'
        lines it replaces}). Each such result line has, with its whole numbers blanked, exactly one
        line of the same shape at the merge base and in each parent; every number in it is
        ours + theirs - base, and at least one number was changed by both sides."""
        key = (merge, path)
        if key in self._summed_memo:
            return self._summed_memo[key]
        found = {"+": set(), "-": set()}
        self._summed_memo[key] = found
        why = self._not_summed[key] = {}
        if len(parents) != 2:
            return found
        git = self.git
        res = git.run("merge-base", parents[0], parents[1], check=False)
        if not (res.ok and res.out.strip()):
            return found
        versions = [_text(git, rev, path) for rev in (res.out.strip(), parents[0], parents[1], merge)]
        shaped = [_by_shape(v) for v in versions]
        for line, shape in ((t, _shape(t)) for t in set(versions[3]) if _NUMBER.search(t)):
            rows = [by.get(shape, []) for by in shaped[:3]]
            if any(len(r) != 1 for r in rows):
                why[line] = ("not a sum: lines of its shape (numbers blanked): %d at the merge base, %d in "
                             "ours, %d in theirs; each must be exactly 1" % tuple(len(r) for r in rows))
                continue
            if line in (rows[1][0], rows[2][0]):
                continue
            base, ours, theirs = ([int(x) for x in _NUMBER.findall(r[0])] for r in rows)
            got = [int(x) for x in _NUMBER.findall(line)]
            both = any(o != b and t != b for b, o, t in zip(base, ours, theirs))
            if both and all(r == o + t - b for b, o, t, r in zip(base, ours, theirs, got)):
                found["+"].add(line)
                found["-"].update((rows[1][0], rows[2][0]))
            else:
                why[line] = ("not a sum: base %s, ours %s, theirs %s, result %s" % (base, ours, theirs, got)
                             + ("" if both else "; no number was changed by both sides"))
        return found

    def lines(self, path, sign):
        """The lines the round itself added ("+") or removed ("-") in path."""
        if self.own is None:
            patch = self.git.out("diff", "--no-renames", "-U0", self.old, self.new, "--", path)
            return [t for m, t in _hunk_lines(patch) if m == sign]
        out = []
        for sha in self._commits.get(path, []):
            patch = self.git.out("diff-tree", "--no-commit-id", "-p", "--no-renames", "-U0", "-r", "--root", sha,
                                 "--", path)
            out += [t for m, t in _hunk_lines(patch) if m == sign]
        out += [t for s, t, _ in self._merge_lines.get(path, []) if s == sign]
        return out + (self.dropped_main.get(path, []) if sign == "-" else [])

    def counted(self, path):
        """Issue #63: [(sign, line, where)] of every line the round's own changes in path are made
        of (what lines() counts), where = "commit <sha12>", "merge <sha12>" (with why a number
        line is not a sum, _summed), "merge <sha12>: dropped a line main added" or "net diff <old12>..<new12>"."""
        if self.own is None:
            patch = self.git.out("diff", "--no-renames", "-U0", self.old, self.new, "--", path)
            where = "net diff %s..%s" % (self.old[:12], self.new[:12])
            return [(m, t, where) for m, t in _hunk_lines(patch) if m in "+-"]
        out = []
        for sha in self._commits.get(path, []):
            patch = self.git.out("diff-tree", "--no-commit-id", "-p", "--no-renames", "-U0", "-r", "--root", sha,
                                 "--", path)
            out += [(m, t, "commit %s" % sha[:12]) for m, t in _hunk_lines(patch) if m in "+-"]
        for sign, text, sha in self._merge_lines.get(path, []):
            why = self._not_summed.get((sha, path), {}).get(text) if sign == "+" else None
            out.append((sign, text, "merge %s%s" % (sha[:12], ", " + why if why else "")))
        by = self._dropped_by.get(path)
        out += [("-", t, "merge %s: dropped a line main added" % (by or "?")[:12])
                for t in self.dropped_main.get(path, [])]
        return out

    def _changes(self):
        git, old, new, also, mark = self.git, self.old, self.new, self.also, self.MARK
        net = _names(git.out("diff", "--name-only", "--no-renames", "-z", old, new))
        if self.own is not None:
            net = [p for p in net if p in self.own]
            net += sorted(p for p in self.own - set(net) if blob(git, new, p) == blob(git, old, p)
                          and any(blob(git, m, p) != blob(git, new, p) for m in self.merged_in))
        paths = set(net)
        after, before = case_definitions(git, new, mark), case_definitions(git, old, mark)
        there = case_definitions(git, also, mark) if also else {}
        at_base = case_definitions(git, self.base, mark) if self.base else {}
        changed = set(changed_definitions(after, before))
        for m in self.merged_in:        # put back to old against what a merge brought in
            changed.update(k for k in changed_definitions(after, case_definitions(git, m, mark))
                           if after.get(k) == before.get(k))
        cases = []
        for path, name in sorted(changed, key=lambda k: (k[0], k[1] or "")):
            if path not in paths or (name is not None and not CASE_RE.search(name)):
                continue
            key = (path, name)
            if (also and key in after and after.get(key) == there.get(key)
                    and there.get(key) != at_base.get(key)):
                continue
            cases.append((path, name, CASE_RE.search(name).group(1) if name else None))
        tests = []
        for path in net:
            if not is_test_path(path, self.roots):
                continue
            if also:
                mine, theirs = blob(git, new, path), blob(git, also, path)
                if mine == theirs and theirs != (blob(git, self.base, path) if self.base else None):
                    continue
            if path in {c[0] for c in cases if c[1] is not None} and not changed_beyond_cases(git, old, new, path):
                continue                    # listed above as its changed cases, nothing else changed
            tests.append(path)
        return cases, tests

    def case_lines(self):
        """One line per changed acceptance case."""
        return ["%s: a case file that does not parse" % path if name is None
                else "%s %s: an acceptance case of #%s changed" % (path, name, ident)
                for path, name, ident in self.cases]

    def findings(self):
        """One line per changed acceptance case and per changed test file ([] when none)."""
        return self.case_lines() + [self.test_line(path) for path in self.tests]

    def test_line(self, path, why="test file changed", counted=False):
        """`path: why`, naming main's lines a merge dropped there; with `counted` (a refusal,
        issue #63) also how many lines the round's own changes there are made of and up to
        COUNTED_SHOWN of them (counted()), each cut to COUNTED_CHARS, with the commit or merge
        each came from."""
        lost = self.dropped_main.get(path) or []
        shown = next((t.strip() for t in lost if t.strip()), "")
        line = "%s: %s%s" % (path, why, " (a merge dropped %d line(s) main added%s)"
                             % (len(lost), ", e.g. " + shown[:60] if shown else "") if lost else "")
        if not counted:
            return line
        rows = self.counted(path)
        if not rows:
            return line + " - no counted line (the file differs as a whole)"
        some = [r for r in rows if r[1].strip()] or rows
        return "%s - counted %d line(s): %s%s" % (
            line, len(rows), "; ".join("%s%r (%s)" % (sign, _cut(text), where)
                                      for sign, text, where in some[:COUNTED_SHOWN]),
            "; ..." if len(some) > COUNTED_SHOWN else "")


COUNTED_SHOWN = 3       # issue #63: counted lines a refusal line names
COUNTED_CHARS = 60


def _cut(text):
    text = text.strip()
    return text if len(text) <= COUNTED_CHARS else text[:COUNTED_CHARS - 3] + "..."


def round_changes(git, old, new, also=None, roots=()):
    """RoundChange(...)'s (cases, tests)."""
    rc = RoundChange(git, old, new, also, roots)
    return rc.cases, rc.tests


def _without_cases(source):
    """ast.dump of a Python source with every class / function that carries a case mark removed
    (imports and everything else kept); None when it does not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    class Drop(ast.NodeTransformer):
        def generic_visit(self, node):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and CASE_RE.search(node.name):
                return None
            return super().generic_visit(node)
    return ast.dump(Drop().visit(tree))


def changed_beyond_cases(git, old, new, path):
    """True when the Python file `path` differs between old and new in more than its acceptance
    case definitions (an import counts; a side that is missing or does not parse counts too)."""
    a = git.run("show", "%s:%s" % (old, path), check=False)
    b = git.run("show", "%s:%s" % (new, path), check=False)
    if not (a.ok and b.ok and path.endswith(".py")):
        return True
    x, y = _without_cases(a.out), _without_cases(b.out)
    return x is None or y is None or x != y


# issue #58: the group event of a fix round's allowed test changes (auto_fixer.record_test_edits)
TEST_EDIT_EVENT = "fixer changed tests a member ticket redefines"


def fixer_edits(g):
    """The test changes of the group's kept fix rounds (TEST_EDIT_EVENT, a round dropped later
    left out), in order: [{"path", "ticket", "acceptance", "by", "round"}]."""
    rows = []
    for h in g.get("history") or []:
        text = str(h.get("event") or "")
        m = re.match(r"fix round (\d+) dropped", text)
        if m:
            rows = [r for r in rows if r.get("round") != int(m.group(1))]
        elif text == TEST_EDIT_EVENT:
            rows += [dict(t, round=h.get("round")) for t in h.get("tests") or [] if isinstance(t, dict)]
    return rows


def fixer_edits_line(g):
    """The page line listing fixer_edits, or "" without any."""
    rows = fixer_edits(g)
    if not rows:
        return ""
    tests = [r for r in rows if r.get("by") not in ("case", "allow-test")]
    parts = []
    if tests:
        parts.append("tests the fixer changed because a ticket of this group redefines what they asserted: " + "; ".join(
            '%s (#%s: "%s", %s, fix round %s)' % (r.get("path"), r.get("ticket"), r.get("acceptance"),
                                                  "listed in its updates_tests" if r.get("by") == "updates_tests"
                                                  else "declared by the fixer", r.get("round"))
            for r in tests))
    # Q1: cases of landed tickets the fixer rewrote under a member's acceptance item, and what a
    # person granted with `tickets ready gN --allow-test`
    for r in (r for r in rows if r.get("by") == "case"):
        parts.append('cases rewritten under member #%s\'s acceptance item "%s": %s::%s (#%s\'s case, fix round %s)' % (
            r.get("ticket"), r.get("acceptance"), r.get("path"), r.get("case"), r.get("case_of"), r.get("round")))
    granted = [r for r in rows if r.get("by") == "allow-test"]
    if granted:
        parts.append("changed under `tickets ready --allow-test`: " + "; ".join(
            "%s%s (fix round %s)" % (r.get("path"), "::" + r["case"] if r.get("case") else "", r.get("round"))
            for r in granted))
    return "\n".join(parts)
