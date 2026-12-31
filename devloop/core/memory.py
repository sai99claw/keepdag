"""Layered memory (D-013, D-053 ⑥, D-055 ①, D-088).

Layers (what belongs where is in prompts/consolidator.md, the one text of the contract):
    role     memory/role/<role>.md     how this role works on this project: its principles and
                                       practices here (memory is local to the project, D-109/D-112)
    model    memory/model/<model>.md   how this model tends to go wrong, any project
    project  memory/project.md         design reasons and invariants every role needs

The names above (rel()) are the keys of memory files everywhere (memory/state.json, the board,
the keeper job). The files themselves live in the folder devloop.memory names (Config.memory_dir,
D-109: default <project root>/.devloop/memory, a git repository of its own with no remote, made by
ensure() on first use and gitignored by `tickets.py init`): key "memory/role/worker.md" is
<memory_dir>/role/worker.md. write_files() is the only place that writes them; in the local
repository every write is one commit there, never one on the project's branch. KeepDAG's own
memory/ is only the seed: seed_text() copies from it, nothing writes back to it. Lessons
(memory/inbox/), memory/state.json and memory/discussions/ are records and always stay in the pool.

Agents never edit memory. A hand-in may carry lessons:
    "lessons": [{"layer": "role" | "model" | "project", "text": "one principle"}]
The scripts that read hand-ins put them in memory/inbox/. ticket_controller starts
memory_keeper.py for one memory file at a time once it has 5 lessons waiting, or its oldest has
waited 3 days, or it was not consolidated for devloop.memory_reweigh_days (then even with no
lesson: the file is re-weighed as it stands), and that file was not consolidated in the last 24
hours. A consolidator (LLM) rewrites the file; nobody deletes memory alone. There is no size cap
(D-108): the consolidator weighs each line's value against what it costs the file's readers.
"""

import calendar
import hashlib
import os
import shutil
import sys
import tempfile
import time

from . import failures, gitx, osx, pages

LAYERS = ("role", "model", "project")
DUE_COUNT = 5
DUE_AGE = 3 * 24 * 3600
MIN_GAP = 24 * 3600
MAX_TEXT = 1200
MAX_MOVED = 50
MAX_CHECKS = 3          # checks proposed by one consolidation
CHECKS_KEPT = 100       # proposals memory/state.json 'checks' keeps, newest last
DAY = 24 * 3600
USE_DAYS = 14          # readers_section counts the readers' runs of the last 14 days
ROLES = ("creator", "worker", "verifier", "reviewer", "fixer", "merger", "consolidator")

SEED = {
    "role": "# Role memory: {name}\n\nPrinciples learned while doing this role. Rules for the job are "
            "in the prompt; this holds what experience added.\n",
    "model": "# Model memory: {name}\n\nHow this model tends to go wrong, and what helps.\n",
    "project": "# Project memory\n\nThis project's design reasons and invariants: why things are the "
               "way they are, and what must stay true.\n",
}


def rel(layer, name):
    if layer == "project":
        return "memory/project.md"
    return "memory/%s/%s.md" % (layer, _safe(name))


def target_of(layer, role, model):
    return {"role": role, "model": model, "project": "project"}[layer]


def _safe(name):
    return "".join(c if c.isalnum() or c in "-._" else "-" for c in str(name)) or "unknown"


def file_path(cfg, key):
    """Where the memory file with key `key` ("memory/role/worker.md") is on disk."""
    if not key.startswith("memory/"):
        raise ValueError("not a memory file key: %r" % (key,))
    return os.path.join(cfg.memory_dir, *key[len("memory/"):].split("/"))


def project_path(cfg):
    ensure(cfg, quiet=True)   # an agent is given this path: the local repository exists first
    return file_path(cfg, rel("project", "project"))


def read(cfg, key):
    """The text of one memory file, or None when there is none (the local repository is made
    first, so a reader sees migrated files)."""
    ensure(cfg, quiet=True)
    try:
        with open(file_path(cfg, key), errors="replace") as fh:
            return fh.read()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot read %s" % file_path(cfg, key)))


def _listed(base):
    """Keys of the memory files in folder `base`: role/*.md, model/*.md and project.md."""
    out = []
    if os.path.isfile(os.path.join(base, "project.md")):
        out.append(rel("project", "project"))
    for layer in ("role", "model"):
        try:
            names = sorted(os.listdir(os.path.join(base, layer)))
        except (FileNotFoundError, NotADirectoryError):
            continue
        out += ["memory/%s/%s" % (layer, n) for n in names
                if n.endswith(".md") and os.path.isfile(os.path.join(base, layer, n))]
    return out


def files(cfg):
    """Keys of the memory files in the folder: role/*.md, model/*.md and project.md."""
    return _listed(ensure(cfg, quiet=True))


def _under(path, top):
    path, top = os.path.realpath(path), os.path.realpath(top)
    return path == top or path.startswith(top.rstrip(os.sep) + os.sep)


def local_repo(cfg):
    """True when the memory folder lies in the project root (D-109): it is then a git repository of
    its own, the default <root>/.devloop/memory that ensure() creates, or a folder config accepted
    because it has its own .git."""
    root = getattr(cfg, "root", None)
    return bool(root) and _under(cfg.memory_dir, root)


def old_places(cfg):
    """Where a project's memory lived before D-109, in the order a migration takes files from: a
    legacy devloop.memory folder in the checkout (config's legacy_memory_dir), <root>/memory/ (the
    folder in the checkout D-088 projects named; never KeepDAG's own seed) and the pool's
    memory/ (the old default)."""
    places = [getattr(cfg, "legacy_memory_dir", None), os.path.join(cfg.root, "memory"),
              os.path.join(cfg.pool_path, "memory")]
    skip = {os.path.realpath(os.path.join(cfg.home, "memory")), os.path.realpath(cfg.memory_dir)}
    out = []
    for p in places:
        if p and os.path.realpath(p) not in skip:
            skip.add(os.path.realpath(p))
            out.append(p)
    return out


def chain_models(cfg):
    """The models of every role's command chain (their model files are seeded)."""
    from . import agents, config
    return sorted({agents.model_of(c) for r in config.ROLES for c in cfg.agent_chain(r)})


BRANCH = "main"
IDENTITY = ("-c", "user.name=devloop", "-c", "user.email=devloop@localhost")


def ensure(cfg, quiet=False):
    """D-109: make the project's local memory repository when the memory folder lies in the project
    root and has no .git yet. Once: memory files of old_places() are copied in (the first place
    holding a key wins; the old files are left where they are), the files still missing are seeded
    (seed_text, never overwriting), and all of it is the repository's first commit; one line on
    stderr says so. A no-op for any other folder or an existing repository. Returns the folder.
    Raises OSFailure; with `quiet` it prints the failure on stderr instead (readers go on)."""
    folder = cfg.memory_dir
    if not local_repo(cfg) or os.path.exists(os.path.join(folder, ".git")):
        return folder
    try:
        return _create(cfg, folder)
    except osx.OSFailure as exc:
        if not quiet:
            raise
        print("memory: cannot create the local memory repository %s: %s" % (folder, exc), file=sys.stderr)
        return folder


def _create(cfg, folder):
    """ensure()'s work: built in a temporary sibling folder and renamed into place, so a reader
    never sees half a repository and two racing callers make one (an existing folder without .git
    is filled in place)."""
    parent = osx.makedirs(os.path.dirname(folder))
    in_place = os.path.isdir(folder)
    try:
        build = folder if in_place else tempfile.mkdtemp(prefix=".memory-new-", dir=parent)
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot create a folder in %s" % parent))
    try:
        have = set(_listed(build))
        texts, taken = {}, []
        for src in old_places(cfg):
            got = [k for k in _listed(src) if k not in have and k not in texts]
            for key in got:
                with open(os.path.join(src, *key[len("memory/"):].split("/")), errors="replace") as fh:
                    texts[key] = fh.read()
            if got:
                taken.append("%d from %s" % (len(got), src))
        try:
            models = chain_models(cfg)
        except osx.OSFailure:
            models = []
        wanted = [("role", r) for r in ROLES] + [("model", m) for m in models] + [("project", "project")]
        seeded = {rel(l, n): seed_text(cfg, l, n) for l, n in wanted
                  if rel(l, n) not in have and rel(l, n) not in texts}
        for key, text in list(texts.items()) + list(seeded.items()):
            osx.atomic_write(os.path.join(build, *key[len("memory/"):].split("/")), text)
        git = gitx.Git(build)
        git.run("init", "-q", "-b", BRANCH)
        git.run("add", "-A")
        what = "copied %s (left in place)" % ", ".join(taken) if taken else "nothing to migrate"
        git.run(*IDENTITY, "commit", "-q", "--allow-empty", "-m",
                "memory: local memory repository (%s; %d seeded)" % (what, len(seeded)))
        if not in_place:
            try:
                os.rename(build, folder)
            except OSError as exc:
                if not os.path.exists(os.path.join(folder, ".git")):   # not a racing ensure() that won
                    raise osx.OSFailure(osx.explain(exc, "cannot move %s to %s" % (build, folder)))
                return folder
            build = None
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot fill %s" % folder))
    finally:
        if not in_place and build:
            shutil.rmtree(build, True)
    if taken:   # only a migration is worth a line; a plain seed of a new project is silent
        print("memory: created the local memory repository %s (D-109): %s, %d seeded from %s" % (
            folder, what, len(seeded), os.path.join(cfg.home, "memory")), file=sys.stderr)
    return folder


def ignore(cfg):
    """`tickets.py init`: add the local memory folder to the project's .gitignore when git does not
    ignore it yet. Returns the line added, or None."""
    if not local_repo(cfg) or not gitx.Git(cfg.root).toplevel_or_none():
        return None
    where = os.path.relpath(os.path.realpath(cfg.memory_dir), os.path.realpath(cfg.root)).replace(os.sep, "/")
    if gitx.Git(cfg.root).run("check-ignore", "-q", where + "/", check=False).ok:
        return None
    path, line = os.path.join(cfg.root, ".gitignore"), "/%s/" % where
    try:
        with open(path) as fh:
            old = fh.read()
    except FileNotFoundError:
        old = ""
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot read %s" % path))
    sep = "\n" if old and not old.endswith("\n") else ""
    osx.atomic_write(path, old + sep + "# devloop: this project's local memory repository (D-109)\n" + line + "\n")
    return line


def in_pool(cfg, pool):
    """True when the memory folder is the pool's own memory/ (devloop.memory naming it; pre-D-109 default)."""
    return os.path.realpath(cfg.memory_dir) == os.path.realpath(os.path.join(pool.path, "memory"))


def write_files(cfg, pool, texts, message):
    """Write memory files ({key: text}). The only writer of memory files: in the project's local
    memory repository (ensure() makes it) and in any other folder inside a git checkout it is one
    fast-forward commit on the branch checked out there (commit_into), never one on the project's
    own branch (config refuses such a folder); in the pool's own memory/ (devloop.memory naming
    it) one pool.update; elsewhere atomic writes under the folder. Raises OSFailure."""
    if not texts:
        return
    for key in texts:
        file_path(cfg, key)   # refuse a key that is not a memory file
    if in_pool(cfg, pool):
        def change(tx):
            for key, text in texts.items():
                tx.write_text(key, text)
        pool.update(change, message)
        return
    folder = ensure(cfg) if local_repo(cfg) else osx.makedirs(cfg.memory_dir)
    if local_repo(cfg) or gitx.Git(folder).toplevel_or_none():
        commit_into(cfg, pool, folder, texts, message)
        return
    for key, text in texts.items():
        osx.atomic_write(file_path(cfg, key), text)


TRIES = 8


def _move(repo, branch, new, old):
    """Move `branch` from `old` to `new` the way landing moves main: a fast-forward merge in the
    checkout that has it, else a compare-and-swap. Returns "moved", "lost" (the branch is no longer
    at `old`) or "refused" (still at `old`: the checkout's local changes would be overwritten)."""
    where = repo.checked_out_at(branch)
    if where:
        res = gitx.Git(where).run("merge", "--ff-only", "-q", new, check=False)
        ok, why = res.ok, (res.err or res.out).strip()
    else:
        ok, why = repo.move_ref(branch, new, old), "update-ref refused"
    if ok:
        return "moved", ""
    return ("lost" if repo.sha("refs/heads/" + branch) != old else "refused"), why


def commit_into(cfg, pool, folder, texts, message):
    """One commit holding only `texts` on the branch checked out at `folder`, fast-forwarded like
    landing moves main and pushed to devloop.remote when the repository has it. A behind branch is
    first fast-forwarded to the remote; a lost move is re-read and written again, at most TRIES
    times. A failed push is a decision page, not a failure (the commit is on the branch). Anything
    else (detached HEAD, diverged, refused, tries used up) writes nothing and raises GitError."""
    git = gitx.Git(folder)
    prefix = git.prefix()
    branch = git.current_branch()
    if not branch:
        raise gitx.GitError("memory folder %s is on a detached HEAD: no branch to commit to" % folder)
    repo = gitx.Git(git.toplevel())
    paths = {prefix + key[len("memory/"):]: text for key, text in texts.items()}
    remote = cfg.remote if cfg.remote and repo.has_remote(cfg.remote) else None
    tracking = "refs/remotes/%s/%s" % (remote, branch)
    for _ in range(TRIES):
        old = repo.sha("refs/heads/" + branch)
        if not old:
            raise gitx.GitError("branch %s of %s has no commit" % (branch, repo.cwd))
        if remote:
            got = repo.run("fetch", "-q", remote, "+refs/heads/%s:%s" % (branch, tracking), check=False)
            tip = repo.sha(tracking) if got.ok else None
            if tip and tip != old and not repo.is_ancestor(tip, old):
                if not repo.is_ancestor(old, tip):
                    raise gitx.GitError("%s and %s/%s have diverged in %s" % (branch, remote, branch, repo.cwd))
                state, why = _move(repo, branch, tip, old)
                if state == "refused":
                    raise gitx.GitError("cannot fast-forward %s to %s/%s in %s: %s" % (
                        branch, remote, branch, repo.cwd, why))
                continue
        index = os.path.join(osx.makedirs(cfg.worktree_root), ".memory-index-%d-%d" % (os.getpid(), time.time_ns()))
        new = repo.commit_files(old, paths, message, index)
        if new is None:
            return None
        state, why = _move(repo, branch, new, old)
        if state == "lost":
            continue
        if state == "refused":
            raise gitx.GitError("%s at %s will not fast-forward to the memory commit (local changes?): %s" % (
                branch, repo.checked_out_at(branch) or repo.cwd, why))
        if remote:
            res = repo.run("push", "-q", remote, "%s:refs/heads/%s" % (branch, branch), check=False)
            if not res.ok:
                lines = (res.err or res.out).strip().splitlines()
                text = "memory %s committed to local %s in %s (%s) but the push to %s failed: %s" % (
                    ", ".join(sorted(texts)), branch, repo.cwd, new[:12], remote,
                    lines[-1] if lines else "rc %s" % res.rc)
                try:
                    pool.report("decision", "memory", text, **pages.ask(
                        "a memory commit is on local %s but its push to %s failed: push it by hand?" % (branch, remote),
                        [pages.option("ack", "nothing is run: push %s to %s by hand" % (branch, remote))],
                        "the memory commit itself is kept"))
                except osx.OSFailure as exc:   # the write itself stands; say so where it can be seen
                    print("memory: %s (and no page: %s)" % (text, exc), file=sys.stderr)
        return new
    raise gitx.GitError("memory commit on %s in %s: branch kept moving (%d tries)" % (branch, repo.cwd, TRIES))


def _home_text(cfg, layer, name):
    """The seed: KeepDAG's memory/ file for (layer, name), or None (never for project).
    KeepDAG's developers maintain it; devloop only reads it (D-109)."""
    if layer == "project":
        return None
    try:
        with open(os.path.join(cfg.home, "memory", layer, _safe(name) + ".md"), errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def seed_text(cfg, layer, name):
    """What a memory file the folder lacks starts as: KeepDAG's file when it has one,
    else the heading only. project.md always starts as the heading."""
    text = _home_text(cfg, layer, name)
    return text if text is not None else SEED[layer].format(name=name)


def seed(cfg, pool, models=()):
    """Create the memory files that are missing in the folder (never overwrites); the local
    repository is made first (ensure)."""
    ensure(cfg)
    have = set(files(cfg))
    wanted = [("role", r) for r in ROLES] + [("model", m) for m in models] + [("project", "project")]
    missing = [(layer, name) for layer, name in wanted if rel(layer, name) not in have]
    write_files(cfg, pool, {rel(layer, name): seed_text(cfg, layer, name) for layer, name in missing},
                "memory: seed")
    return len(missing)


def bullets(path):
    """The lesson texts of a notes file: every line whose first non-space character is '-' or '*',
    without the marker, trimmed, empty ones skipped. Raises OSError when it cannot be read."""
    with open(path) as fh:
        lines = fh.read().splitlines()
    texts = [l.lstrip("-* ").strip() for l in lines if l.lstrip().startswith(("-", "*"))]
    return [t[:MAX_TEXT] for t in texts if t]


def queue(tx, texts, layer, name, source, prefix):
    """Put texts into memory/inbox as lessons for one memory file; keys are prefix-NN."""
    for i, text in enumerate(texts):
        tx.write("memory/inbox/%s-%02d.json" % (prefix, i), {
            "layer": layer, "name": name, "text": text, "source": source, "at": osx.now()})
    return len(texts)


def import_lessons(tx, texts, layer, name, path):
    """Queue a project's own old notes (texts from bullets(path)); every import gets its own keys."""
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    uniq = hashlib.sha1(("%s|%s" % (path, time.time_ns())).encode()).hexdigest()[:8]
    prefix = "lessons-%s-%s-%s-%s-%s" % (stamp, uniq, layer, _safe(name), _safe(os.path.basename(path)))
    return queue(tx, texts, layer, name, "lessons import from %s" % path, prefix)


READERS = {"creator": ("creator",), "worker": ("worker", "worker_simple"), "verifier": ("verifier", "verifier_simple"),
           "reviewer": ("reviewer",), "fixer": ("fixer",), "merger": ("merger",), "consolidator": ("consolidator",)}
NOT_PROJECT = ("consolidator",)    # gets its role and model memory, not the project file's path


def reading_roles(layer, name):
    """The READERS keys whose agents read the file of this layer and name."""
    if layer == "role":
        return [name] if name in READERS else []
    return [r for r in READERS if not (layer == "project" and r in NOT_PROJECT)]


def readers(cfg, layer, name):
    """The distinct models (chain order) whose agents read the file of this layer and name."""
    from . import agents
    if layer == "model":
        return [name]
    roles = [r for key in reading_roles(layer, name) for r in READERS[key]]
    found = []
    for role in roles:
        for argv in cfg.agent_chain(role):
            m = agents.model_of(argv)
            if m not in found:
                found.append(m)
    return found


PROMPTS = {"creator": ("creator.md", "reviser.md"),
           "worker": ("worker.md",), "verifier": ("verifier.md",), "reviewer": ("reviewer.md",),
           "fixer": ("fixer.md",), "merger": ("merger.md",), "consolidator": ("consolidator.md",)}


def prompt_paths(cfg, layer, name):
    """The prompt files of the agents that read this file: for a role file that role's prompts,
    for a model or project file every reading role's."""
    roles = [name] if layer == "role" else reading_roles(layer, name)
    return [os.path.join(cfg.home, "devloop", "prompts", f) for r in roles for f in PROMPTS.get(r, ())]


def cost_rows(snap):
    """Every cost row the pool holds: tickets', integration branches', memory runs' and inbox pages'
    (an opener run that opened no ticket keeps its row on the decision page it wrote)."""
    rows = []
    for t in snap.tickets.values():
        rows += [r for r in t.get("cost") or [] if isinstance(r, dict)]
    for g in snap.groups.values():
        rows += [r for r in g.get("cost") or [] if isinstance(r, dict)]
    state = snap.memory_state if isinstance(snap.memory_state, dict) else {}
    for run in state.get("runs") or []:
        if isinstance(run, dict):
            rows += [r for r in run.get("cost") or [] if isinstance(r, dict)]
    for page in (snap.inbox or {}).values():
        if isinstance(page, dict):
            rows += [r for r in page.get("cost") or [] if isinstance(r, dict)]
    return rows


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def reader_rows(snap, layer, name, now=None, days=USE_DAYS):
    """The cost rows of the last `days` days whose agent read this file: a reading role's (for a model
    file also on that model)."""
    now = now or time.time()
    roles, rows = set(reading_roles(layer, name)), []
    for row in cost_rows(snap):
        if row.get("role") not in roles or (layer == "model" and row.get("model") != name):
            continue
        try:
            if now - calendar.timegm(time.strptime(row.get("at"), "%Y-%m-%dT%H:%M:%SZ")) <= days * DAY:
                rows.append(row)
        except (TypeError, ValueError, OverflowError):
            continue
    return rows


def use(snap, layer, name, now=None, days=USE_DAYS):
    """(runs, average prompt tokens per run) of the agents that read this file in the last `days`
    days, from the pool's cost rows: rows of a reading role (for a model file also on that model);
    the shares of one split opener run count once. Prompt tokens are input + cache read + cache
    write. A value is None when it cannot be computed: no snapshot, or no run in the window
    reported its tokens."""
    if snap is None:
        return None, None
    plain, split = [], {}
    for row in reader_rows(snap, layer, name, now, days):
        parts = [_count(row.get(k)) for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens")]
        tokens = None if parts[0] is None else sum(p or 0 for p in parts)
        if row.get("split_over"):
            share = split.setdefault(row.get("run_dir"), [])
            if tokens is not None:
                share.append(tokens)
            continue
        plain.append([] if tokens is None else [tokens])
    measured = [sum(t) for t in plain + list(split.values()) if t]
    runs = len(plain) + len(split)
    return runs, (sum(measured) // len(measured) if measured else None)


def readers_section(cfg, layer, name, snap=None, now=None):
    """The '## Who reads this file' section the consolidator prompts carry (D-101, D-108): the
    reading models, how they read the file and how often (the last USE_DAYS days of cost rows in
    `snap`; "unknown" what cannot be computed). There is no size cap."""
    models = readers(cfg, layer, name)
    if layer == "project":
        how = "These readers read it when their work touches it (their prompts give its path)."
    else:
        how = "These readers get the whole file in every prompt."
    bullets = "\n".join("- " + m for m in models) or "- no agent's prompt includes this file"
    runs, tokens = use(snap, layer, name, now) if models else (0, None)
    text = read(cfg, rel(layer, name))
    often = ("In the last %d days %s runs read it, averaging %s prompt tokens per run (input + cache "
             "read + cache write); the file is %s." % (
                 USE_DAYS, "unknown" if runs is None else runs,
                 "unknown" if tokens is None else format(tokens, ","),
                 "not written yet" if text is None else "now %d bytes" % len(text.encode())))
    return ("## Who reads this file\n\n%s\n\n%s %s\n\nThere is no size cap: keep a line only when its "
            "value to these readers is worth what it costs them in those runs (How to work says how)."
            % (bullets, how if models else "Nothing reads it.", often)) + failures_section(snap, layer, name, now)


def failures_section(snap, layer, name, now=None):
    """The counted failures many runs of a role or model file's readers share (core/failures.shared), as a
    section after the readers'; "" for project.md and when there is none."""
    if snap is None or layer == "project":
        return ""
    runs, found = failures.shared(reader_rows(snap, layer, name, now))
    if not found:
        return ""
    return ("\n\n## What went wrong in many of these runs\n\nCounted by devloop from the tool results of %d runs in the last "
            "%d days (names, paths and numbers left out); no agent reported it. Each is a waiting lesson too: write the "
            "line that prevents it when a reader can prevent it, sharpen a line that is there and did not help, and leave "
            "out what is this loop's own way (a refused read of a big file, machine busy).\n\n%s" % (
                runs, USE_DAYS, "\n".join("- %d runs, %d times: `%s`" % (n, times, what.replace("`", "'"))
                                          for n, times, what in found)))


def for_prompt(cfg, role, model):
    """What a starting agent reads: its role memory and its model memory (from the folder; a file
    the folder lacks, say the model of a chain changed after init, reads as its seed)."""
    parts = []
    for layer, name in (("role", role), ("model", model)):
        if name is None:            # a command without --model has no model memory (D-113)
            continue
        text = read(cfg, rel(layer, name))
        if text is None:
            text = _home_text(cfg, layer, name)
        text = (text or "").strip()
        if text:
            parts.append(text)
    return "\n\n".join(parts) or "(nothing recorded yet)"


def collect(pool, hand, source):
    """Put the lessons of one hand-in into memory/inbox. Bad rows are dropped, not fatal."""
    rows = (hand.result or {}).get("lessons") if hand and hand.result else None
    if not isinstance(rows, list) or not rows:
        return 0
    model = (hand.cost or {}).get("model") or "unknown"
    keep = []
    for row in rows[:10]:
        if not isinstance(row, dict):
            continue
        layer, text = row.get("layer"), row.get("text")
        if layer not in LAYERS or not isinstance(text, str) or not text.strip():
            continue
        keep.append({"layer": layer, "name": target_of(layer, hand.role, model),
                     "text": text.strip()[:MAX_TEXT], "source": source, "at": osx.now()})
    if not keep:
        return 0

    def change(tx):
        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        for i, row in enumerate(keep):
            tx.write("memory/inbox/%s-%d-%s.json" % (stamp, os.getpid(), i), row)
    try:
        pool.update(change, "memory: %d lesson(s) from %s" % (len(keep), source))
    except osx.OSFailure:
        return 0
    return len(keep)


def pending(snap, layer, name):
    return {k: v for k, v in snap.lessons.items()
            if v.get("layer") == layer and v.get("name") == name}


def unweighed_for(cfg, snap, key):
    """Seconds since memory file `key` was last consolidated (memory/state.json 'last'); a file
    never consolidated counts from its modification time. None when neither can be read."""
    last = ((snap.memory_state or {}).get("last") or {}).get(key)
    if last:
        return osx.age(last)
    try:
        return time.time() - os.path.getmtime(file_path(cfg, key))
    except (OSError, ValueError):
        return None


def reweigh_due(cfg, snap, key):
    """True when devloop.memory_reweigh_days is set (cfg not None), memory file `key` was not
    consolidated for that many days, and something reads it: an agent reads the file and its
    readers ran in the last USE_DAYS days (re-weighing a file nobody reads only costs a run)."""
    days = cfg.values.get("memory_reweigh_days") if cfg is not None else None
    if days is None:
        return False
    layer, name = _layer_name(key)
    if layer is None or not readers(cfg, layer, name) or use(snap, layer, name)[0] == 0:
        return False
    since = unweighed_for(cfg, snap, key)
    return since is not None and since >= days * DAY


def _layer_name(key):
    if key == rel("project", "project"):
        return "project", "project"
    parts = key[len("memory/"):].split("/")
    if len(parts) == 2 and parts[0] in ("role", "model") and parts[1].endswith(".md"):
        return parts[0], parts[1][:-len(".md")]
    return None, None


def due(snap, now=None, cfg=None):
    """Memory files to consolidate now: files whose lessons are due (oldest wait first), then, with
    `cfg` and devloop.memory_reweigh_days set, files not consolidated for that long, even with no
    lesson (longest unweighed first). No file consolidated in the last MIN_GAP seconds."""
    groups = {}
    for key, row in snap.lessons.items():
        groups.setdefault((row.get("layer"), row.get("name")), []).append(row)
    out = []
    last = (snap.memory_state or {}).get("last") or {}
    for (layer, name), rows in groups.items():
        if layer not in LAYERS:
            continue
        oldest = max(osx.age(r.get("at")) for r in rows)
        if len(rows) < DUE_COUNT and oldest < DUE_AGE and not reweigh_due(cfg, snap, rel(layer, name)):
            continue
        if osx.age(last.get(rel(layer, name))) < MIN_GAP:
            continue
        out.append((oldest, layer, name))
    found = [(layer, name) for _, layer, name in sorted(out, reverse=True)]
    if cfg is None or cfg.values.get("memory_reweigh_days") is None:
        return found
    stale = []
    for key in files(cfg):
        layer, name = _layer_name(key)
        if layer is None or (layer, name) in groups or not reweigh_due(cfg, snap, key):
            continue
        if osx.age(last.get(key)) < MIN_GAP:
            continue
        stale.append((unweighed_for(cfg, snap, key), layer, name))
    return found + [(layer, name) for _, layer, name in sorted(stale, reverse=True)]


def moved_rows(rows, layer, name, source):
    """A consolidator's "moved" list as inbox lessons for the files the lines belong to. An entry
    is kept when it names a layer of LAYERS, a target (a role of ROLES for role, any model name for
    model; project is always "project") other than the file being consolidated, and a non-empty
    text (cut to MAX_TEXT); at most MAX_MOVED. Bad entries are dropped, not fatal."""
    if not isinstance(rows, list):
        return []
    keep = []
    for row in rows[:MAX_MOVED]:
        if not isinstance(row, dict):
            continue
        to, target, text = row.get("layer"), row.get("name"), row.get("text")
        if to not in LAYERS or not isinstance(text, str) or not text.strip():
            continue
        if to == "project":
            target = "project"
        elif not isinstance(target, str) or not target.strip() or (to == "role" and target.strip() not in ROLES):
            continue
        target = target.strip()
        if (to, target) == (layer, name):
            continue
        keep.append({"layer": to, "name": target, "text": text.strip()[:MAX_TEXT], "source": source,
                     "at": osx.now()})
    return keep


def _flat(text):
    return " ".join(str(text).split()).casefold()


def proposed_checks(snap):
    rows = (snap.memory_state or {}).get("checks")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def check_rows(rows, snap, path):
    """A consolidator's "checks" list (D-178): lessons of memory file `path` a program could enforce,
    each {"text": the lesson, "check": what to check}. At most MAX_CHECKS; bad entries and ones
    proposed before (the same check, or the same lesson of the same file) are dropped, not fatal."""
    if not isinstance(rows, list):
        return []
    seen = {_flat(r.get("check")) for r in proposed_checks(snap)}
    seen |= {(r.get("path"), _flat(r.get("text"))) for r in proposed_checks(snap)}
    keep = []
    for row in rows:
        if len(keep) == MAX_CHECKS:
            break
        if not isinstance(row, dict):
            continue
        text, check = row.get("text"), row.get("check")
        if not all(isinstance(v, str) and v.strip() for v in (text, check)):
            continue
        marks = {_flat(check), (path, _flat(text))}
        if marks & seen:
            continue
        seen |= marks
        keep.append({"path": path, "text": text.strip()[:MAX_TEXT], "check": check.strip()[:MAX_TEXT],
                     "at": osx.now()})
    return keep


def checks_section(snap, path):
    """The checks already proposed for memory file `path`, for the consolidator's prompt."""
    rows = [r for r in proposed_checks(snap) if r.get("path") == path]
    return "\n".join("- %s" % " ".join(str(r.get("check")).split()) for r in rows) or "(none)"


def checks_page(path, rows):
    """The text of the page that hands proposed checks to the main session. Nothing is opened by it."""
    out = ["%d lesson(s) of %s could be enforced by a program instead of remembered." % (len(rows), path),
           "Nothing was opened, and the lines stay in memory. For each one worth it, open a ticket: "
           "actl new --request \"...\", asking its worker to hand in a lesson that the check now exists, so the "
           "next consolidation can drop the line."]
    for i, row in enumerate(rows, 1):
        out += ["", "%d. check: %s" % (i, row["check"]), "   lesson: %s" % row["text"]]
    return "\n".join(out)
