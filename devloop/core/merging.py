"""Bringing main into an integration branch (issue #67, #74): git's own merge, the merger agent's
resolution of what git could not merge (or its review of what git merged too simply), the checks a
merge commit must pass, and the record of what the merger changed beyond git's merge.

start() runs `git merge --no-ff --no-commit` of a fixed sha in a worktree (diff3 conflict style, no
rerere, so the result is git's own and the same every time). A clean merge is committed at once -
unless it took a line both sides changed the same way in a test file (a counter both sides bumped
from 108 to 109 is merged as 109, once), which is left uncommitted for the merger to review, or the
caller holds it (`hold`, #74: the caller commits it with finish() and runs the tickets' tests on it
first). A conflict, or such a review, is recorded as a Snapshot - the stage-0 index (every path git
merged itself) and each conflicted or reviewed path's text (with its conflict markers) - before any
agent touches the tree.

check() is the gate's deterministic part (#74, "the right place"): the merge is one commit whose
parents are exactly (ours, theirs), and no file the merge resolved or the merger changed holds
conflict markers. Whether the merge is right is decided by the tickets' own tests
(core.mergegate), not by where the merger's edits lie: a migration renumbered or a version constant
bumped outside the hunks is part of a correct resolution.

audit() (D-132's line audit) is information since #74, never a refusal: the lines the merge
changed beyond git's own result, recorded on the merge's event so the main session sees what the
merger touched:
  * every path git merged itself (and nobody reviews) is in the commit exactly as git merged it;
  * in a conflicted or reviewed file, the text outside the conflict hunks is git's, line for line -
    except a line both sides changed the same way, which may instead be the sum of both changes
    (base + 2 x (side - base) per number: base 108, each side 109 gives 110), when its shape
    (numbers blanked) is on one base line only;
  * every line that replaces a hunk is blank, a line of ours or theirs of that hunk, or one of
    those with only its numbers changed: to the sum (ours + theirs - base) when the shape is on one
    line each of the hunk's base, ours and theirs, or, on a line only one side has (prose it
    added), shifted by a step the other side moved a counter of the file by (108 -> 109: +1);
  * a conflicted path without markers (modify/delete, binary) is one side's version, or absent
    when one side deleted it.
Each finding is a line naming the file, the hunk, the line and its numbers. own_edits() lists the
lines the merger wrote that neither side nor git's merge has (the hard_block check reads them)."""

import json
import os
import re

from .cases import _NUMBER, _by_shape, _shape

MERGE_OPTS = ("-c", "merge.conflictStyle=diff3", "-c", "rerere.enabled=false")
IDENTITY = ("-c", "user.name=devloop", "-c", "user.email=devloop@localhost")
SHOW = 60          # characters of a line a problem shows

_OURS, _BASE, _MID, _THEIRS = (re.compile(r"^%s(?: |$)" % re.escape(c * 7)) for c in "<|=>")


def _cut(text):
    text = str(text).rstrip("\r\n").strip()
    return text if len(text) <= SHOW else text[:SHOW - 3] + "..."


class Snapshot:
    """git's own result of merging `theirs` into `ours`: `index` {path: "mode blob"} of every path
    it merged itself (stage 0) and nobody reviews, `conflicts` {path: {"text": the worktree text
    with markers (None for a conflict without hunks), "stages": {"1"|"2"|"3": "mode blob"}, and for
    a path git merged itself that the merger reviews, "review": [bumped_lines rows]}}."""

    def __init__(self, ours, theirs, index, conflicts):
        self.ours, self.theirs, self.index, self.conflicts = ours, theirs, index, conflicts

    def to_json(self):
        return {"ours": self.ours, "theirs": self.theirs, "index": self.index, "conflicts": self.conflicts}

    @classmethod
    def from_json(cls, data):
        return cls(data["ours"], data["theirs"], data["index"], data["conflicts"])

    def save(self, path):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_json(), fh, indent=1, ensure_ascii=False)

    def hunked(self):
        """The paths with conflicts (not only a review)."""
        return sorted(p for p, row in self.conflicts.items() if not row.get("review"))

    def reviewed(self):
        """{path: its review rows} of the paths git merged itself that the merger reviews."""
        return {p: row["review"] for p, row in sorted(self.conflicts.items()) if row.get("review")}


def _read(git, path):
    try:
        with open(os.path.join(git.toplevel(), path), encoding="utf-8") as fh:   # newlines as `git show` reads them
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _entry(git, rev, path):
    """The "mode blob" of `path` at `rev`, or None."""
    out = git.run("ls-tree", "-z", rev, "--", path, check=False).out.split("\0")[0]
    if "\t" not in out:
        return None
    mode, _kind, blob = out.split("\t", 1)[0].split()
    return "%s %s" % (mode, blob)


def _reviews(git, ours, theirs, index, is_test):
    """{path: Snapshot row with "review"} for each test file (is_test) of `index` that both sides
    changed and whose merged text holds a line both sides changed the same way with a sum
    (bumped_lines)."""
    base = git.run("merge-base", ours, theirs, check=False).out.strip()
    if not base:
        return {}

    def changed(rev):
        return {p for p in git.run("diff", "--name-only", "-z", base, rev, check=False).out.split("\0") if p}
    rows = {}
    for path in sorted((changed(ours) & changed(theirs)) & set(index)):
        if not is_test(path):
            continue
        stages = {s: _entry(git, rev, path) for s, rev in (("1", base), ("2", ours), ("3", theirs))}
        text = _read(git, path)
        if text is None or not all(stages.values()):
            continue
        merged = set(text.splitlines())
        rows_of = [row for line, row in sorted(bumped_lines(
            *(_blob_text(git, stages[s]) for s in ("1", "2", "3"))).items()) if line in merged]
        if rows_of:
            rows[path] = {"text": text, "stages": stages, "review": rows_of}
    return rows


def snapshot(git, ours, theirs, review=None):
    """The Snapshot of the merge in progress in `git`'s worktree (read before anyone edits it).
    `review` (a path -> bool test-file predicate): the test files git merged itself that took a
    line both sides changed the same way are reviewed (moved from index to conflicts)."""
    index, conflicts = {}, {}
    for entry in git.run("ls-files", "-s", "-z").out.split("\0"):
        if not entry.strip():
            continue
        meta, path = entry.split("\t", 1)
        mode, blob, stage = meta.split()
        if stage == "0":
            index[path] = "%s %s" % (mode, blob)
        else:
            conflicts.setdefault(path, {"text": None, "stages": {}})["stages"][stage] = "%s %s" % (mode, blob)
    for path, row in conflicts.items():
        text = _read(git, path)
        if text is not None and any(_OURS.match(l) for l in text.splitlines()):
            row["text"] = text
    if review is not None:
        for path, row in _reviews(git, ours, theirs, index, review).items():
            del index[path]
            conflicts[path] = row
    return Snapshot(ours, theirs, index, conflicts)


def unmerged(git):
    """The paths with unmerged index entries."""
    return sorted({p for p in git.run("diff", "--name-only", "--diff-filter=U", "-z").out.split("\0") if p})


def start(git, theirs, review=None, hold=False):
    """Merge `theirs` (a sha) into the checked-out branch: ("clean", merge sha) committed as
    devloop; ("conflict", Snapshot) or, for a clean merge with a test file to review (`review`, a
    test-file predicate; see snapshot), ("review", Snapshot) with the merge left in progress;
    with `hold`, any other clean merge is ("held", Snapshot with no conflicts), left in progress for
    the caller to commit (finish) once it decided to; ("failed", why) with the merge aborted (git
    refused for another reason: untracked files in the way, ...). A branch that already contains
    `theirs` is ("clean", its head) whatever `hold` says."""
    ours = git.sha("HEAD")
    res = git.run(*(MERGE_OPTS + IDENTITY + ("merge", "--no-ff", "--no-commit", "--no-edit", theirs)), check=False)
    in_progress = git.run("rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).ok
    if res.ok:
        if not in_progress:                     # already up to date
            return "clean", git.sha("HEAD")
        snap = snapshot(git, ours, theirs, review) if review is not None else None
        if snap is not None and snap.conflicts:
            return "review", snap
        if hold:
            return "held", snap if snap is not None else snapshot(git, ours, theirs)
        done = git.run(*(IDENTITY + ("commit", "--no-edit", "-q")), check=False)
        if done.ok:
            return "clean", git.sha("HEAD")
        res = done
    elif in_progress and unmerged(git):
        return "conflict", snapshot(git, ours, theirs, review)
    git.run("merge", "--abort", check=False)
    lines = [l.strip() for l in (res.out + "\n" + res.err).splitlines() if l.strip()]
    return "failed", "; ".join([l for l in lines if "error:" in l or "overwritten" in l][:4]) or (
        lines[-1] if lines else "rc %s" % res.rc)


def has_markers(text):
    lines = text.splitlines()
    return any(_OURS.match(l) for l in lines) and any(_THEIRS.match(l) for l in lines)


def finish(git, snap):
    """Commit the merge the merger left in progress (it may also have committed it itself):
    the conflicted paths it resolved are staged as they are on disk (a deleted file as deleted),
    and so is every change it made to a tracked file (#74: a resolution may edit outside the
    hunks; a new file it did not stage is left out). Returns [] or the reasons it could not be
    committed."""
    if git.sha("HEAD") != snap.ours:
        return []
    if not git.run("rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).ok:
        return ["the merge is no longer in progress and nothing was committed (was it aborted?)"]
    top = git.toplevel()
    left = []
    for path in sorted(snap.conflicts):
        full = os.path.join(top, path)
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                if has_markers(fh.read()):
                    left.append(path)
                    continue
        except OSError:
            pass
        git.run("add", "-A", "--", path, check=False)
    left += [p for p in unmerged(git) if p not in left]
    if left:
        return ["conflict markers or unmerged entries are left in %s" % ", ".join(left[:5])]
    git.run("add", "-u", check=False)
    res = git.run(*(IDENTITY + ("commit", "--no-edit", "-q")), check=False)
    if not res.ok:
        lines = (res.err or res.out).strip().splitlines()
        return ["git commit of the merge failed: %s" % _cut(lines[-1] if lines else "rc %s" % res.rc)]
    return []


# ---------------------------------------------------------------- the audit

NEITHER = "neither"


def _bare(line):
    return line.rstrip("\r\n")


def _numbers(line):
    return [int(n) for n in _NUMBER.findall(line)]


def _with_numbers(line, numbers):
    it = iter(numbers)
    return _NUMBER.sub(lambda m: str(next(it)), line)


def _steps(base, side):
    """The steps `side` moved counters by, against `base` (two texts): for every shape (numbers
    blanked) on exactly one line of each, the nonzero differences of its numbers (108 -> 109: +1)."""
    old, new = _by_shape((base or "").splitlines()), _by_shape((side or "").splitlines())
    out = set()
    for shape, lines in old.items():
        if len(lines) == 1 and len(new.get(shape) or ()) == 1:
            out |= {b - a for a, b in zip(_numbers(lines[0]), _numbers(new[shape][0])) if b != a}
    return frozenset(out)


def _signed(steps):
    return ", ".join("%+d" % s for s in sorted(steps))


def _join(numbers):
    return "/".join(str(n) for n in numbers)


class Hunk:
    """One conflict hunk: its ours, base and theirs lines. `steps` {"ours"|"theirs": the steps that
    side moved counters by in the whole file} is set by resolution_problems."""

    def __init__(self, ours, base, theirs):
        self.ours, self.base, self.theirs = ours, base, theirs
        self.lines = {_bare(l) for l in ours + theirs}
        self.steps = {"ours": frozenset(), "theirs": frozenset()}

    @staticmethod
    def _shaped(part, shape):
        return [_bare(l) for l in part if _NUMBER.search(l) and _shape(_bare(l)) == shape]

    def check(self, line):
        """None when `line` may stand in this hunk's resolution, NEITHER for a line of neither side,
        else why its numbers are refused. A line may be blank, a line of ours or theirs, or one of
        those with only its numbers changed, and then only
          (a) to the sum, when its shape is on one line each of the hunk's base, ours and theirs:
              every number ours + theirs - base;
          (b) by a step, when its shape is on one side only (that side added the line): every number
              that differs from that side's line differs by a step the other side moved a counter of
              this file by (prose renumbered next to the counter)."""
        text = _bare(line)
        if not text.strip() or text in self.lines:
            return None
        if not _NUMBER.search(text):
            return NEITHER
        shape, got = _shape(text), _numbers(text)
        ours, base, theirs = (self._shaped(p, shape) for p in (self.ours, self.base, self.theirs))
        if not ours and not theirs:
            return NEITHER
        if len(ours) == len(base) == len(theirs) == 1:
            o, b, t = _numbers(ours[0]), _numbers(base[0]), _numbers(theirs[0])
            want = [x + y - z for x, y, z in zip(o, t, b)]
            if got == want:
                return None
            return ("%r: its numbers must be the sum of both sides' changes, %r (ours %s + theirs %s - base %s = %s)"
                    % (_cut(text), _cut(_with_numbers(text, want)), _join(o), _join(t), _join(b), _join(want)))
        if not base and bool(ours) != bool(theirs):
            side, other = ("ours", "theirs") if ours else ("theirs", "ours")
            steps, shifts = self.steps[other], []
            for counterpart in ours or theirs:
                off = {g - n for g, n in zip(got, _numbers(counterpart)) if g != n}
                if off <= steps:
                    return None
                shifts.append((len(off - steps), counterpart, sorted(off - steps)))
            _n, counterpart, off = sorted(shifts)[0]
            moved = ("%s moved counters in this file only by %s" % (other, _signed(steps)) if steps
                     else "%s changed no counter in this file" % other)
            return ("%r: shifts %s' %r by %s; %s, and only a shift by those steps is a renumbering"
                    % (_cut(text), side, _cut(counterpart), _signed(off), moved))
        return ("%r: lines of its shape (numbers blanked) in this hunk: %d at the base, %d in ours, %d in theirs; "
                "numbers may change only on one line on each (the sum) or on lines of one side only (a step)"
                % (_cut(text), len(base), len(ours), len(theirs)))

    def takes(self, line):
        """True when `line` may stand in this hunk's resolution (check)."""
        return self.check(line) is None


def parse(text):
    """git's conflicted text (diff3 markers) as [stable lines, Hunk, stable lines, ..., stable
    lines] (always starting and ending with a list, lines with their line ends), or None when the
    markers do not nest as git writes them."""
    out, cur, part = [[]], None, None
    for line in text.splitlines(True):
        bare = line.rstrip("\r\n")
        if part is None and _OURS.match(bare):
            cur, part = {"ours": [], "base": [], "theirs": []}, "ours"
        elif part == "ours" and _BASE.match(bare):
            part = "base"
        elif part in ("ours", "base") and bare == "=" * 7:
            part = "theirs"
        elif part == "theirs" and _THEIRS.match(bare):
            out += [Hunk(cur["ours"], cur["base"], cur["theirs"]), []]
            cur = part = None
        elif part is not None:
            cur[part].append(line)
        else:
            out[-1].append(line)
    return None if part is not None else out


def _same(line, git_line, bumped):
    """True when `line` may stand where git's merge has `git_line` outside the hunks: the same
    line, or, for a line both sides changed the same way (a key of `bumped`), the sum of both
    changes (bumped_lines) - git took the change once."""
    if line == git_line:
        return True
    text, want = _bare(line), _bare(git_line)
    row = bumped.get(want)
    return bool(row) and text == row["sum"] and line[len(text):] == git_line[len(want):]


def _fit(parts, lines, strict, bumped=None):
    """[(start, end)] of `lines` standing for each hunk of `parts` when the stable lists match
    `lines` in order around them (_same); each hunk's lines all taken by it when `strict`; None
    when no such split exists (shortest resolutions are tried first)."""
    stables, hunks = parts[0::2], parts[1::2]
    bumped = bumped or {}
    failed = set()

    def stable_at(s, pos):
        return pos + len(s) <= len(lines) and all(_same(lines[pos + k], g, bumped) for k, g in enumerate(s))

    def go(i, pos):
        if (i, pos) in failed:
            return None
        s = stables[i]
        if stable_at(s, pos):
            at = pos + len(s)
            if i == len(hunks):
                if at == len(lines):
                    return []
            else:
                end = at
                while True:
                    rest = go(i + 1, end)
                    if rest is not None:
                        return [(at, end)] + rest
                    if end >= len(lines) or (strict and not hunks[i].takes(lines[end])):
                        break
                    end += 1
        failed.add((i, pos))
        return None
    return go(0, 0)


def bumped_lines(base, ours, theirs):
    """{line: {"line", "base", "sum"}} for each line with numbers that ours and theirs both have
    and the merge base has not (texts; lines without line ends): a change both sides made the same
    way, which git takes once. "sum" is the line with both changes applied, base + 2 x (side - base)
    per number; only a line whose shape (numbers blanked) is on exactly one base line has one."""
    def numbered(text):
        return {l for l in (text or "").splitlines() if _NUMBER.search(l)}
    old = _by_shape((base or "").splitlines())
    out = {}
    for line in sorted((numbered(ours) & numbered(theirs)) - numbered(base)):
        was = old.get(_shape(line)) or []
        if len(was) != 1:
            continue
        twice = _with_numbers(line, [2 * n - b for n, b in zip(_numbers(line), _numbers(was[0]))])
        if twice != line:
            out[line] = {"line": line, "base": was[0], "sum": twice}
    return out


def resolution_problems(path, conflicted, result, base="", ours="", theirs=""):
    """Problem lines for `result` (the merge commit's text of `path`) against git's text of it
    (with conflict markers, or none for a reviewed path): [] when it passes (see the module doc).
    base / ours / theirs: the file's three versions, for the lines both sides changed the same way
    (bumped_lines) and the steps each side moved counters by (_steps)."""
    parts = parse(conflicted)
    if parts is None:
        return ["%s: git's conflict markers could not be read, so the resolution cannot be checked" % path]
    bumped = bumped_lines(base, ours, theirs)
    steps = {"ours": _steps(base, ours), "theirs": _steps(base, theirs)}
    for hunk in parts[1::2]:
        hunk.steps = steps
    lines = result.splitlines(True)
    if _fit(parts, lines, True, bumped) is not None:
        return []
    spans = _fit(parts, lines, False, bumped)
    if spans is None:
        stable = [l for p in parts[0::2] for l in p]
        hunked = {l for h in parts[1::2] for l in h.ours + h.theirs}
        first = next((l for l in lines if l not in hunked and not any(_same(l, g, bumped) for g in stable)),
                     lines[-1] if lines else "")
        row = next((r for r in bumped.values()
                    if _NUMBER.search(first) and _shape(_bare(first)) == _shape(r["line"])), None)
        if row:
            return ["%s: %r: both sides changed %r the same way (merge base %r) and git took it once; it may "
                    "stay or become the sum of both changes, %r, nothing else"
                    % (path, _cut(first), _cut(row["line"]), _cut(row["base"]), _cut(row["sum"]))]
        return ["%s: the text outside the conflict hunks is not git's own merge result (e.g. %r)"
                % (path, _cut(first))]
    out = []
    for n, ((a, b), hunk) in enumerate(zip(spans, parts[1::2]), 1):
        whys = [(l, hunk.check(l)) for l in lines[a:b]]
        bad = [l for l, why in whys if why == NEITHER]
        if bad:
            out.append("%s: conflict hunk %d has %d line(s) from neither side (new behaviour?), e.g. %r"
                       % (path, n, len(bad), _cut(bad[0])))
        out += ["%s: conflict hunk %d: %s" % (path, n, why) for _l, why in whys if why not in (None, NEITHER)][:5]
    return out or ["%s: the resolution does not fit git's conflict hunks" % path]


def _tree(git, rev):
    """{path: "mode blob"} of every file at rev."""
    out = {}
    for entry in git.run("ls-tree", "-r", "-z", "--full-tree", rev).out.split("\0"):
        if entry.strip():
            meta, path = entry.split("\t", 1)
            mode, _kind, blob = meta.split()
            out[path] = "%s %s" % (mode, blob)
    return out


def _blob_text(git, entry):
    """The text of a "mode blob" index entry ("" for None or an unreadable blob)."""
    if not entry:
        return ""
    try:
        res = git.run("cat-file", "-p", entry.split()[1], check=False)
    except UnicodeDecodeError:
        return ""
    return res.out if res.ok else ""


def audit(git, merge, snap):
    """Problem lines of merge commit `merge` against git's own merge `snap`; [] when it passes."""
    parents = git.out("rev-list", "--parents", "-n", "1", merge).split()[1:]
    if parents != [snap.ours, snap.theirs]:
        return ["%s is not one merge commit of %s and %s (its parents: %s); commit nothing but the merge"
                % (merge[:12], snap.ours[:12], snap.theirs[:12], " ".join(p[:12] for p in parents) or "none")]
    tree, problems = _tree(git, merge), []
    for path in sorted(set(tree) | set(snap.index) | set(snap.conflicts)):
        row = snap.conflicts.get(path)
        if row is None:
            if tree.get(path) != snap.index.get(path):
                what = ("added" if path not in snap.index else "deleted" if path not in tree else "changed")
                problems.append("%s: %s outside the conflicts (git merged this path itself)" % (path, what))
            continue
        if row.get("text") is not None:
            if path not in tree:
                problems.append("%s: deleted, but it had conflict hunks to combine" % path)
                continue
            try:
                res = git.run("show", "%s:%s" % (merge, path), check=False)
            except UnicodeDecodeError:
                problems.append("%s: not text any more, but it had conflict hunks to combine" % path)
                continue
            problems += resolution_problems(path, row["text"], res.out,
                                            *(_blob_text(git, row["stages"].get(s)) for s in ("1", "2", "3")))
            continue
        sides = [row["stages"].get(s) for s in ("2", "3")]
        if tree.get(path) not in [s for s in sides if s] and not (path not in tree and None in sides):
            problems.append("%s: a conflict without hunks (modify/delete, binary) must keep one side's "
                            "version as it is" % path)
    return problems


# ---------------------------------------------------------------- the gate's own checks (#74)

def _parents(git, merge):
    return git.out("rev-list", "--parents", "-n", "1", merge).split()[1:]


def _lines(text):
    return [_bare(l) for l in (text or "").splitlines()]


def _show(git, rev, path):
    """The text of `path` at `rev`, None when it is not there or not text."""
    try:
        res = git.run("show", "%s:%s" % (rev, path), check=False)
    except UnicodeDecodeError:
        return None
    return res.out if res.ok else None


def touched(git, merge, snap):
    """The paths the merge commit resolved or the merger changed: the conflicted and reviewed
    paths, and every path whose entry differs from git's own merge (snap.index)."""
    tree = _tree(git, merge)
    out = set(snap.conflicts)
    for path in set(tree) | set(snap.index):
        if path not in snap.conflicts and tree.get(path) != snap.index.get(path):
            out.add(path)
    return sorted(out)


def check(git, merge, snap):
    """The hard requirements of a merge of main (#74, the branch in the right place): `merge` is one
    commit whose parents are exactly (snap.ours, snap.theirs), and no path it resolved or the merger
    changed (touched) holds conflict markers. Returns the problems, [] when it passes."""
    parents = _parents(git, merge)
    if parents != [snap.ours, snap.theirs]:
        return ["%s is not one merge commit of the group head %s and main %s (its parents: %s); commit "
                "nothing but the merge" % (merge[:12], snap.ours[:12], snap.theirs[:12],
                                           " ".join(p[:12] for p in parents) or "none")]
    marked = [p for p in touched(git, merge, snap) if has_markers(_show(git, merge, p) or "")]
    if marked:
        return ["conflict markers are left in %s" % ", ".join(marked[:5])]
    return []


def own_edits(git, merge, snap):
    """{path: [lines]} the merger wrote itself: in a path git merged itself, the lines of the
    merge's text that git's text lacks (a path changed only by deletions, or a binary one, maps to
    []); in a conflicted or reviewed path, the lines that neither side nor git's merge (outside its
    hunks) has. Paths with nothing of the merger's own are left out."""
    tree, out = _tree(git, merge), {}
    for path in sorted(set(tree) | set(snap.index) | set(snap.conflicts)):
        row = snap.conflicts.get(path)
        if row is None:
            if tree.get(path) == snap.index.get(path):
                continue
            old = set(_lines(_blob_text(git, snap.index.get(path))))
            out[path] = [l for l in _lines(_show(git, merge, path)) if l not in old]
            continue
        if path not in tree:
            continue
        known = set()
        for s in ("1", "2", "3"):
            known |= set(_lines(_blob_text(git, row["stages"].get(s))))
        known |= set(_lines(row.get("text") or ""))
        new = [l for l in _lines(_show(git, merge, path)) if l.strip() and l not in known]
        if new:
            out[path] = new
    return out
