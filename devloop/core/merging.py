"""Bringing main into an integration branch (issue #67): git's own merge, the merger agent's
resolution of what git could not merge, and the deterministic audit of that resolution.

start() runs `git merge --no-ff` of a fixed sha in a worktree (diff3 conflict style, no rerere, so
the result is git's own and the same every time). A clean merge is committed at once. A conflict is
left in progress and recorded as a Snapshot - the stage-0 index (every path git merged itself) and
each conflicted path's text with its conflict markers - before any agent touches the tree.

audit() checks a merge commit against that snapshot:
  * it is one commit whose parents are exactly (ours, theirs);
  * every path git merged itself is in the commit exactly as git merged it;
  * in a conflicted file, the text outside the conflict hunks is git's, line for line - except a
    line with numbers both sides changed the same way (git takes such a change once: a counter
    both sides bumped from 108 to 109 stays 109), which may become a numeric-only variant of
    itself (110, the sum) - and every line that replaces a hunk is a line of one side of that hunk
    (ours or theirs), a numeric-only variant of one (the same text with its whole numbers changed:
    a counter, prose renumbered next to it), or blank;
  * a conflicted path without markers (modify/delete, binary) is one side's version, or absent
    when one side deleted it.
Anything else is a problem line naming the file, the hunk and the line."""

import json
import os
import re

from .cases import _NUMBER, _shape

MERGE_OPTS = ("-c", "merge.conflictStyle=diff3", "-c", "rerere.enabled=false")
IDENTITY = ("-c", "user.name=devloop", "-c", "user.email=devloop@localhost")
SHOW = 60          # characters of a line a problem shows

_OURS, _BASE, _MID, _THEIRS = (re.compile(r"^%s(?: |$)" % re.escape(c * 7)) for c in "<|=>")


def _cut(text):
    text = str(text).rstrip("\r\n").strip()
    return text if len(text) <= SHOW else text[:SHOW - 3] + "..."


class Snapshot:
    """git's own result of merging `theirs` into `ours`: `index` {path: "mode blob"} of every path
    it merged itself (stage 0), `conflicts` {path: {"text": the worktree text with markers or None,
    "stages": {"1"|"2"|"3": "mode blob"}}}."""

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


def snapshot(git, ours, theirs):
    """The Snapshot of the merge in progress in `git`'s worktree (read before anyone edits it)."""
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
    top = git.toplevel()
    for path, row in conflicts.items():
        full = os.path.join(top, path)
        try:
            with open(full, encoding="utf-8") as fh:     # newlines as `git show` reads them
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        if any(_OURS.match(l) for l in text.splitlines()):
            row["text"] = text
    return Snapshot(ours, theirs, index, conflicts)


def unmerged(git):
    """The paths with unmerged index entries."""
    return sorted({p for p in git.run("diff", "--name-only", "--diff-filter=U", "-z").out.split("\0") if p})


def start(git, theirs):
    """Merge `theirs` (a sha) into the checked-out branch: ("clean", merge sha) committed as
    devloop; ("conflict", Snapshot) with the merge left in progress; ("failed", why) with the merge
    aborted (git refused for another reason: untracked files in the way, ...)."""
    ours = git.sha("HEAD")
    res = git.run(*(MERGE_OPTS + IDENTITY + ("merge", "--no-ff", "--no-edit", theirs)), check=False)
    if res.ok:
        return "clean", git.sha("HEAD")
    if git.run("rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).ok and unmerged(git):
        return "conflict", snapshot(git, ours, theirs)
    git.run("merge", "--abort", check=False)
    lines = [l.strip() for l in (res.out + "\n" + res.err).splitlines() if l.strip()]
    return "failed", "; ".join([l for l in lines if "error:" in l or "overwritten" in l][:4]) or (
        lines[-1] if lines else "rc %s" % res.rc)


def has_markers(text):
    lines = text.splitlines()
    return any(_OURS.match(l) for l in lines) and any(_THEIRS.match(l) for l in lines)


def finish(git, snap):
    """Commit the merge the merger left in progress (it may also have committed it itself):
    the conflicted paths it resolved are staged as they are on disk (a deleted file as deleted).
    Returns [] or the reasons it could not be committed."""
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
    res = git.run(*(IDENTITY + ("commit", "--no-edit", "-q")), check=False)
    if not res.ok:
        lines = (res.err or res.out).strip().splitlines()
        return ["git commit of the merge failed: %s" % _cut(lines[-1] if lines else "rc %s" % res.rc)]
    return []


# ---------------------------------------------------------------- the audit

class Hunk:
    def __init__(self, ours, base, theirs):
        self.ours, self.base, self.theirs = ours, base, theirs
        sides = [l.rstrip("\r\n") for l in ours + theirs]
        self.lines = set(sides)
        self.shapes = {_shape(l) for l in sides if _NUMBER.search(l)}

    def takes(self, line):
        """True when `line` may stand in this hunk's resolution."""
        text = line.rstrip("\r\n")
        return (not text.strip() or text in self.lines
                or (bool(_NUMBER.search(text)) and _shape(text) in self.shapes))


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
    line, or, for a line both sides changed the same way (in `bumped`), its numeric-only variant -
    a counter both sides moved by the same step that git merged as one change."""
    if line == git_line:
        return True
    text, want = line.rstrip("\r\n"), git_line.rstrip("\r\n")
    return (want in bumped and bool(_NUMBER.search(text)) and _shape(text) == _shape(want)
            and line[len(text):] == git_line[len(want):])


def _fit(parts, lines, strict, bumped=frozenset()):
    """[(start, end)] of `lines` standing for each hunk of `parts` when the stable lists match
    `lines` in order around them (_same); each hunk's lines all taken by it when `strict`; None
    when no such split exists (shortest resolutions are tried first)."""
    stables, hunks = parts[0::2], parts[1::2]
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
    """The lines with numbers both sides have and the merge base has not (texts without line ends):
    a change both sides made the same way, which git merges as one."""
    def lines(text):
        return {l for l in (text or "").splitlines() if _NUMBER.search(l)}
    return frozenset((lines(ours) & lines(theirs)) - lines(base))


def resolution_problems(path, conflicted, result, bumped=frozenset()):
    """Problem lines for `result` (the merge commit's text of `path`) against git's conflicted
    text: [] when it passes (see the module doc). `bumped`: bumped_lines of the file."""
    parts = parse(conflicted)
    if parts is None:
        return ["%s: git's conflict markers could not be read, so the resolution cannot be checked" % path]
    lines = result.splitlines(True)
    if _fit(parts, lines, True, bumped) is not None:
        return []
    spans = _fit(parts, lines, False, bumped)
    if spans is None:
        stable = [l for p in parts[0::2] for l in p]
        hunked = {l for h in parts[1::2] for l in h.ours + h.theirs}
        first = next((l for l in lines if l not in hunked and not any(_same(l, g, bumped) for g in stable)),
                     lines[-1] if lines else "")
        return ["%s: the text outside the conflict hunks is not git's own merge result (e.g. %r)"
                % (path, _cut(first))]
    out = []
    for n, ((a, b), hunk) in enumerate(zip(spans, parts[1::2]), 1):
        bad = [l for l in lines[a:b] if not hunk.takes(l)]
        if bad:
            out.append("%s: conflict hunk %d has %d line(s) from neither side (new behaviour?), e.g. %r"
                       % (path, n, len(bad), _cut(bad[0])))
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
            problems += resolution_problems(path, row["text"], res.out, bumped_lines(
                *(_blob_text(git, row["stages"].get(s)) for s in ("1", "2", "3"))))
            continue
        sides = [row["stages"].get(s) for s in ("2", "3")]
        if tree.get(path) not in [s for s in sides if s] and not (path not in tree and None in sides):
            problems.append("%s: a conflict without hunks (modify/delete, binary) must keep one side's "
                            "version as it is" % path)
    return problems
