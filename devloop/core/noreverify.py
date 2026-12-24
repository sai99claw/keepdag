"""devloop.no_reverify_paths (D-090): a move of a branch that changes only these paths asks for no test run."""

import os


def under_paths(path, entries):
    """True when `path` equals an entry or lies under it (the hard_block.paths rule)."""
    return any(path == e or path.startswith(e.rstrip("/") + "/") for e in entries)


def only_no_reverify(files, entries):
    """D-090: True when every changed file is under devloop.no_reverify_paths. An empty file
    list counts as such; an empty `entries` ([]) turns the shortcut off."""
    if not entries:
        return False
    return all(under_paths(f, entries) for f in files)


def memory_folder_in(top, folder):
    """'<folder relative to top>/' when the memory folder lies inside the folder `top` (not
    `top` itself), else None."""
    top, folder = os.path.realpath(top), os.path.realpath(folder)
    rel = os.path.relpath(folder, top)
    if rel == os.curdir or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return None
    return rel.replace(os.sep, "/") + "/"


def entries(cfg):
    """devloop.no_reverify_paths plus (#39) the memory folder when it lies in the project's
    repository: a consolidation commit there never asks for a second regression."""
    out = list(cfg.no_reverify_paths)
    folder = memory_folder_in(cfg.root, cfg.memory_dir)
    if folder and folder not in out:
        out.append(folder)
    return out


def moved_files(repo, sha, other):
    """Files `other` changed since it parted from `sha`, or None if git cannot say."""
    base = repo.run("merge-base", sha, other, check=False)
    if not base.ok or not base.out.strip():
        return None
    res = repo.run("diff", "--name-only", "--no-renames", base.out.strip(), other, check=False)
    if not res.ok:
        return None
    return [line for line in res.out.splitlines() if line]


def brings_only(cfg, repo, sha, other):
    """True when merging `other` into `sha` brings nothing but no-reverify paths."""
    files = moved_files(repo, sha, other)
    return files is not None and only_no_reverify(files, entries(cfg))
