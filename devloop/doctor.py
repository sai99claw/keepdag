#!/usr/bin/env python3
"""actl doctor: what keeps this project from running, one row per finding (#214).

    python3 devloop/doctor.py        # root = $KEEPDAG_ROOT, else the main repository of the cwd
    python3 devloop/doctor.py --rehearse   # then the rehearsal (devloop/core/rehearse.py, #216)

Prints the rows of `scripts/project_config.py doctor`, then one row per devloop.agents command
that cannot start on this machine (checked against this shell's PATH), the devloop.sandbox
setting with whether its program is on PATH (an error when it is on and missing, #44), the project
phase in force (D-114), devloop.aggressive_parallel (#66, D-145; a warning while the old name
devloop.groups_in_parallel is used), the chain of groups (D-144), whether devloop can run the
project (D-146, core/runnable.py: an error row per violation with its repair - a cycle or gap in the
chain, a started group behind one not started when sequential, a group with running or merged
tickets and no branch - and a warning row per warning), devloop.large_read_bytes and
devloop.bash_max_output with what each agent CLI gets (#71), the devloop.availability probe run once (#53: its row count, or a warning
with why it failed), how a login failure is re-probed (#79: one info row, probe or minimal call per chain
command, or off), a warning per file that still reads a variable of the old project name (#80) and for the old
per-user folder (T-j), an info row per open group whose integration branch's board/config.json differs
from the project's in a setting that says how things run (#76: the project's is in force), a warning when the pool
lies inside KeepDAG's checkout with no remote (#226), and a warning when the project's test
files are not test files under its tests config (#50), the test tooling agents are given
(tests.helpers and tests.guide, #72: an entry outside the repository is an error, a helper entry
matching no tracked file, a missing, uncommitted or over-long guide a warning), in the same form; rc 1
when any row is an error. Rows are (severity, text, fix or None). With --rehearse the rehearsal
follows the rows: rc 2 when it cannot start, else 1 when it or a row failed, else 0.
"""

import glob
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "scripts")]

import project_config  # noqa: E402
import testiface  # noqa: E402  the operational tests keys (#76)
from core import accounts, agents, availability, cases, codemap, config, cooldown, home_version, merged, osx, phase, rehearse, runnable, sandbox, testrun, userdir  # noqa: E402
from core.gitx import Git  # noqa: E402
from core import chain  # noqa: E402
from core.pool import Pool  # noqa: E402

ROLES = config.ROLES
NOT_CHECKED = ("warning", "devloop.agents not checked: fix the errors above first", None)
EDIT = "edit board/config.json"


def program_problem(argv, root, path):
    """(key, text, fix) when the command `argv` cannot start under PATH string `path`, else None.
    key groups one problem across roles."""
    aid = accounts.account_of(argv)
    if aid is not None:
        cli = aid.split("/", 1)[0]
        if accounts.find_cli(cli, path) is None:
            return (("account", aid), "account %s needs a %s program on PATH besides the adapter"
                    % (aid, cli), "install %s on PATH, or disable %s (actl accounts list)" % (cli, aid))
        return None
    prog = argv[0]
    if "/" not in prog:
        if shutil.which(prog, path=path) is None:
            return (("path", prog), "agent command %s is not on PATH" % prog,
                    "install %s or add its folder to PATH, or %s (devloop.agents)" % (prog, EDIT))
        return None
    full = prog if os.path.isabs(prog) else os.path.join(root, prog)
    if not os.path.exists(full):
        return (("file", prog), "agent command %s does not exist" % prog,
                "create %s or %s (devloop.agents)" % (full, EDIT))
    if not (os.path.isfile(full) and os.access(full, os.X_OK)):
        return (("file", prog), "agent command %s is not executable" % prog, "chmod +x %s" % full)
    return None


def entry_rows(cfg, key):
    """A warning for each accounts entry of devloop.agents.<key> that selects no account."""
    value = cfg.values["agents"].get(key)
    entries = [value] if isinstance(value, dict) else value if isinstance(value, list) else []
    registry = accounts.registry_dir(cfg)
    return [("warning", "devloop.agents.%s: the accounts entry %s selects no account in %s"
             % (key, json.dumps(e["accounts"]), registry), "actl accounts list")
            for e in entries if isinstance(e, dict) and "accounts" in e
            and not accounts.select(registry, e["accounts"])]


def role_row(cfg, role, chain):
    """One info row: which chain `role` runs (the shared devloop.agents.default or its own
    override, D-116) and the models and efforts it runs with."""
    key, _ = cfg.chain_source(role)
    source = ("the shared chain (devloop.agents.default)" if key == "default" else "its own chain"
              if key == role else "%s's own chain (it is set to [] or null)" % key)

    def distinct(values):
        out = []
        for v in values:
            if v not in out:
                out.append(v)
        return ", ".join(v or "-" for v in out)
    return ("info", "devloop.agents: %s runs %s (model %s, effort %s)" % (
        role, source, distinct(agents.model_of(a) for a in chain), distinct(agents.effort_of(a) for a in chain)),
        None)


def agent_rows(root, rows, path):
    """Rows for the devloop.agents commands, given the rows printed before them."""
    if any(r[0] == "error" for r in rows):
        return [NOT_CHECKED]
    try:
        cfg = config.Config(root)
    except osx.OSFailure as exc:
        return [("error", str(exc), EDIT)]
    out, problems, keys = [], {}, []   # problems: key -> [text, fix, roles], first-seen order
    for role in ROLES:
        try:
            chain = cfg.agent_chain(role)
        except osx.OSFailure as exc:
            row = ("error", str(exc), EDIT)
            if row not in out:          # a broken shared chain is one row, not one per role
                out.append(row)
            continue
        out.append(role_row(cfg, role, chain))
        key = cfg.chain_source(role)[0]
        if key not in keys:
            keys.append(key)
            out.extend(entry_rows(cfg, key))
        for argv in chain:
            found = program_problem(argv, root, path)
            if found is None:
                continue
            roles = problems.setdefault(found[0], [found[1], found[2], []])[2]
            if role not in roles:
                roles.append(role)
    return out + [("error", "%s (devloop.agents: %s)" % (text, ", ".join(roles)), fix)
                  for text, fix, roles in problems.values()]


def sandbox_rows(root, path=None, platform=None):
    """One row: the sandbox mode in force (devloop.sandbox, or the phase's default) and whether its
    program is on PATH string `path` (#44); none when the config cannot be read (agent_rows
    reports that). The phase is read as phase_rows reads it."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    return [sandbox.describe(cfg, path, platform, rules=phase.rules(cfg, pool_snapshot(cfg)))]


def context_rows(root):
    """Three info rows: devloop.large_read_bytes (#71: the claude agents' large-read hook; codex and
    agy have none), devloop.bash_max_output (what each CLI gets: claude BASH_MAX_OUTPUT_LENGTH,
    codex tool_output_token_limit; agy has no setting devloop can pass, so its output is not
    capped) and devloop.prompt_max_bytes (D-147: the size above which a prompt stops and pages the
    main session); none when the config cannot be read."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    limit, cap = agents.context_limits(cfg)
    read = ("devloop.large_read_bytes: %d (a claude agent's Read without offset/limit, or bare cat, of a "
            "larger file is denied by a hook; codex and agy agents have no such hook)" % limit if limit
            else "devloop.large_read_bytes: off (claude agents may read whole files of any size)")
    out = ("devloop.bash_max_output: %d (claude agents: BASH_MAX_OUTPUT_LENGTH=%d; codex agents: "
           "tool_output_token_limit=%d tokens; agy agents: not capped, the agy CLI has no setting devloop "
           "can pass)" % (cap, cap, max(1, cap // agents.CODEX_CHARS_PER_TOKEN)) if cap
           else "devloop.bash_max_output: off (every agent CLI keeps its own output limit)")
    most = cfg.values.get("prompt_max_bytes")
    size = ("devloop.prompt_max_bytes: %d (a prompt of any role over this many bytes starts no agent and pages "
            "the main session)" % most if most is not None
            else "devloop.prompt_max_bytes: off (only each command's own limit, devloop.prompt_limits, applies)")
    return [("info", read, None), ("info", out, None), ("info", size, None)]


def probe_once(root):
    """(cfg, rows, error) of the devloop.availability probe run once, uncached; (cfg, None, None)
    when it is not set; None when the config cannot be read."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return None
    if not cfg.values.get("availability"):
        return cfg, None, None
    rows, error = availability.run(cfg)
    return cfg, rows, error


def availability_rows(root, probed=None):
    """One row when devloop.availability is set (#53): the probe run once, uncached (an info row
    with how many rows it gave and how many say usable, or a warning naming why it failed: dispatch
    then goes on with the stored cooldown records); none when unset or the config cannot be read.
    `probed`: probe_once(root) when the caller already ran it."""
    probed = probe_once(root) if probed is None else probed
    if probed is None:
        return []
    cfg, rows, error = probed
    command = cfg.values.get("availability")
    if not command:
        return []
    if error is not None:
        return [("warning", "devloop.availability (%s) failed: %s; dispatch goes on with the stored "
                 "cooldown records" % (command, error),
                 "make it print {\"rows\": [...]} on stdout within %d s (devloop/README.md, Availability "
                 "probe), or set devloop.availability to null" % availability.PROBE_TIMEOUT)]
    return [("info", "devloop.availability (%s): %d row(s), %d usable" % (
        command, len(rows), sum(1 for r in rows if r.get("usable") is True)), None)]


def login_probe_rows(root, probed=None):
    """One info row (issue #79): how a login failure is re-probed before its account is parked as
    needing a new login and paged. Off (parked at once, as before) when devloop.login_reprobe_seconds
    is null; else the delay and, per chain command (login keys: account ids or program basenames),
    the method: "probe" (a devloop.availability row with "state": "ok" clears it, else one minimal call) or "minimal call"
    (only the minimal call decides). None when the config cannot be read. `probed`:
    probe_once(root) when the caller already ran it."""
    probed = probe_once(root) if probed is None else probed
    if probed is None:
        return []
    cfg, rows, error = probed
    delay = cfg.values.get("login_reprobe_seconds")
    if delay is None:
        return [("info", "login re-probe: off, devloop.login_reprobe_seconds is null: a login failure parks "
                 "its account and pages login-<account> at once", None)]
    keys = []
    for role in ROLES:
        try:
            chain = cfg.agent_chain(role)
        except osx.OSFailure:
            continue
        for argv in chain:
            key = cooldown.login_key(argv)
            if key not in keys:
                keys.append(key)
    head = "login re-probe: after %gs" % delay
    retry_all = ("%s: minimal call (the failed command with a one-line prompt, once per account per 5 "
                 "minutes) for every chain command" % head)
    if not cfg.values.get("availability"):
        return [("info", "%s, devloop.availability is not set" % retry_all, None)]
    if error is not None:
        return [("info", "%s while devloop.availability fails (it failed now)" % retry_all, None)]
    probe = [k for k in keys if any(availability.names(r, k) for r in rows or [])]
    retry = [k for k in keys if k not in probe]
    if not probe:
        return [("info", "%s, no devloop.availability row names one" % retry_all, None)]
    if not retry:
        return [("info", "%s: probe (devloop.availability) for every chain command" % head, None)]
    return [("info", "%s: probe (devloop.availability) for %s; minimal call (no row names it) for %s"
             % (head, ", ".join(probe), ", ".join(retry)), None)]


def legacy_name_rows(root):
    """#80, T-j: a warning per file (board/config.json, the scripts tests.* names) that mentions a variable
    of the old project name, which D-128 renamed KEEPDAG_* with no fallback; one for the old per-user folder
    that still sits beside ~/.keepdag (the stderr warning is given once, this row every time)."""
    rows = []
    try:
        conf = testiface.tests_conf(root)
    except Exception:       # noqa: BLE001 - an unreadable config is the schema rows' business
        conf = {}
    for rel, names in testiface.legacy_names(root, conf):
        rows.append(("warning", "%s reads %s, which D-128 renamed %s: no fallback, so the value is unset" % (
            rel, ", ".join(names), ", ".join(userdir.renamed_var(n) for n in names)),
            "rename them (docs/MIGRATING-TO-KEEPDAG.md lists every name)"))
    old = userdir.stale_old_folder()
    if old:
        rows.append(("warning", "%s still exists beside ~/.keepdag and nothing reads it (D-128)" % old,
                     "copy what you need into ~/.keepdag, then remove %s" % old))
    return rows


def phase_rows(root):
    """One info row: the project phase in force (D-114) and where it comes from; none when the
    config cannot be read. Reads the pool (built directly, as pool_rows does) when it exists."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    return [("info", "devloop.phase: " + phase.describe(cfg, pool_snapshot(cfg)), None)]


def pool_snapshot(cfg):
    """The pool's snapshot (built directly, as pool_rows does) when the pool exists, else None."""
    if not os.path.isdir(os.path.join(cfg.pool_path, ".git")):
        return None
    try:
        return Pool(cfg.pool_path, branch=cfg.pool_branch, remote=cfg.pool_remote).snapshot()
    except osx.OSFailure:
        return None


def groups_rows(root):
    """A warning per old key name board/config.json still uses (D-145: devloop.groups_in_parallel,
    read as devloop.aggressive_parallel), then one info row: devloop.aggressive_parallel (#66, D-145)
    and what it does; no info row when the config cannot be read."""
    rows = []
    try:
        raw = osx.read_json(os.path.join(root, "board", "config.json"), {}) or {}
    except osx.OSFailure:
        raw = {}
    loop = raw.get("devloop") if isinstance(raw, dict) else None
    for old, new in sorted(config.KEY_ALIASES.items()):
        if isinstance(loop, dict) and old in loop:
            rows.append(("warning", "devloop.%s is the old name of devloop.%s (D-145); it is still read" % (old, new),
                         "rename it to devloop.%s in board/config.json (keep only one of the two)" % new))
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return rows
    if config.aggressive_parallel_now(cfg):
        return rows + [("info", "devloop.aggressive_parallel: true (later groups start their tickets early: every "
                        "open group at once, sharing devloop.max_parallel; regression and landing follow the chain)",
                        None)]
    return rows + [("info", "devloop.aggressive_parallel: false (sequential: a group's tickets start only once every "
                    "group before it in the chain is landed or cancelled; every devloop.max_parallel place goes to "
                    "the first group)", None)]


SHOWN_GROUPS = 12   # groups named in the chain row before "and N more"


def _pool_snap(cfg):
    """The pool's snapshot, or None when it has no checkout or cannot be read."""
    if not os.path.isdir(os.path.join(cfg.pool_path, ".git")):
        return None
    try:
        return Pool(cfg.pool_path, branch=cfg.pool_branch, remote=cfg.pool_remote).snapshot()
    except osx.OSFailure:
        return None


def chain_rows(root):
    """D-144: one info row with the chain of groups (core/chain.order on the pool: the order the
    controller, the board and the idle page use); its cycle and gaps are runnable_rows' errors.
    None when the config or the pool cannot be read, or no group is in the chain."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    snap = _pool_snap(cfg)
    order = chain.order(snap) if snap is not None else []
    if not order:
        return []
    named = ", ".join("%s (%s)" % (gid, snap.groups[gid].get("state")) for gid in order[:SHOWN_GROUPS])
    more = " and %d more" % (len(order) - SHOWN_GROUPS) if len(order) > SHOWN_GROUPS else ""
    return [("info", "chain: %s%s" % (named, more), None)]


def runnable_rows(root):
    """D-146: whether devloop can run the project (core/runnable.py, the check the controller makes
    before it starts anything): an error row per violation (the chain's cycle and gaps; with
    devloop.aggressive_parallel false, a started group behind one not started; a group with running
    or merged tickets and no integration branch) and a warning row per warning, each with its
    repair; one info row when none. None when the config or the pool cannot be read."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    snap = _pool_snap(cfg)
    if snap is None:
        return []
    repo = Git(root)
    found = runnable.violations(snap, repo, cfg.main_branch, config.aggressive_parallel_now(cfg))
    warned = runnable.warnings(snap, repo, cfg.main_branch)
    rows = [("error", "not runnable (%s): %s" % (f.code, f.text), f.fix) for f in found]
    rows += [("warning", f.text, f.fix) for f in warned]
    if config.aggressive_parallel_now(cfg):
        rows += lacks_main_rows(snap, repo, cfg.main_branch)
    if not found:
        rows.insert(0, ("info", "runnable: the chain has no cycle or gap, %severy group with running or merged "
                        "tickets has its branch (D-146)" % (
                            "" if config.aggressive_parallel_now(cfg) else "the started groups come first in it, "),
                        None))
    return rows


def lacks_main_rows(snap, repo, main):
    """#109: with groups in parallel, an info row per open group with what does not hold main (the last
    landed point) yet: its integration branch, and the branches of its running tickets."""
    sha = repo.sha(main)
    rows = []
    for gid, g in sorted(snap.groups.items()):
        if g.get("state") != "open" or not sha:
            continue
        running = ["t/%s" % i for i in g.get("members") or [] if (snap.tickets.get(i) or {}).get("state") == "running"]
        behind = [b for b in [g.get("branch")] + running
                  if b and repo.sha("refs/heads/" + b) and not repo.is_ancestor(sha, "refs/heads/" + b)]
        if behind:
            rows.append(("info", "%s: without %s %s yet: %s; a ticket takes it in before it is merged (#109)" % (
                gid, main, sha[:12], ", ".join(behind)), None))
    return rows


def in_force(raw):
    """#76: the settings of a whole board/config.json `raw` that say how things run, {dotted key: value}
    as written: testiface's operational tests keys (testiface.operational) and every devloop.* key."""
    out = testiface.operational(raw)
    loop = raw.get("devloop") if isinstance(raw, dict) else None
    out.update(("devloop.%s" % k, v) for k, v in (loop.items() if isinstance(loop, dict) else ()))
    return out


MISSING = object()
SHOWN_KEYS = 4   # keys named per group before "and N more"


def shown(value, width=40):
    text = "unset" if value is MISSING else json.dumps(value, sort_keys=True)
    return text if len(text) <= width else text[:width - 3] + "..."


def branch_config_rows(root):
    """#76: one info row per open group (not landed or cancelled) whose integration branch carries a
    board/config.json that differs from the project's in a setting that says how things run
    (in_force): the project's values (the main checkout's file) are the ones in force for the
    group's test runs and its issuers, so the branch's older value misleads only a reader of the
    branch. None when the config, the pool or a branch cannot be read."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    if not os.path.isdir(os.path.join(cfg.pool_path, ".git")):
        return []
    try:
        snap = Pool(cfg.pool_path, branch=cfg.pool_branch, remote=cfg.pool_remote).snapshot()
    except osx.OSFailure:
        return []
    now, repo, rows = in_force(cfg.raw), Git(root), []
    for gid, g in sorted(snap.groups.items(), key=lambda kv: (len(kv[0]), kv[0])):
        branch = (g or {}).get("branch")
        if not branch or (g or {}).get("state") in ("landed", "cancelled"):
            continue
        res = repo.run("show", "refs/heads/%s:board/config.json" % branch, check=False)
        try:
            there = json.loads(res.out) if res.ok else None
        except ValueError:
            there = None
        if not isinstance(there, dict):
            continue
        old = in_force(there)
        keys = [k for k in sorted(set(now) | set(old)) if now.get(k, MISSING) != old.get(k, MISSING)]
        if not keys:
            continue
        named = ["%s %s (%s: %s)" % (k, shown(now.get(k, MISSING)), branch, shown(old.get(k, MISSING)))
                 for k in keys[:SHOWN_KEYS]]
        more = " and %d more" % (len(keys) - SHOWN_KEYS) if len(keys) > SHOWN_KEYS else ""
        rows.append(("info", "%s: %s's board/config.json differs from the project's in %s%s; the project's "
                     "values are the ones in force for %s (testiface reads %s/board/config.json for every "
                     "test run and passes the limit as KEEPDAG_TEST_TIMEOUT; the controller and issuers read "
                     "devloop.* there), and the branch's copy is not read for them; a project "
                     "test command that reads board/config.json from the tree under test gets the branch's "
                     "values (#76)" % (gid, branch, "; ".join(named), more, gid, root), None))
    return rows


def pool_rows(root, home=None):
    """A warning when the pool is a git repository inside KeepDAG's checkout `home` and has
    no remote: a git clean -x there deletes it (#226). Builds the Pool directly, not with
    config.pool_for, so that checking writes no pool record."""
    home = config.KEEPDAG_HOME if home is None else home
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    path = cfg.pool_path
    if not os.path.isdir(os.path.join(path, ".git")):
        return []
    real, real_home = os.path.realpath(path), os.path.realpath(home)
    if real != real_home and not real.startswith(real_home.rstrip(os.sep) + os.sep):
        return []
    if Pool(path, branch=cfg.pool_branch, remote=cfg.pool_remote).remote:
        return []
    return [("warning", "the pool %s is inside KeepDAG's checkout %s and has no remote: a git "
             "clean -x in %s deletes it with its tickets and memory" % (path, home, home),
             "give it a remote (git -C %s remote add %s <url>, then push), or set devloop.pool to a "
             "folder outside %s" % (path, cfg.pool_remote or "origin", home))]


CODE_EXT = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts", ".rb", ".go", ".rs",
            ".java", ".kt", ".swift", ".sh", ".php", ".cs")
TEST_FOLDERS = ("test", "tests", "__tests__", "e2e", "spec", "specs")
TEST_SHAPE = re.compile(r"(\.(e2e|spec|specs|test|tests)|[-_](e2e|spec)|-test)\.[^.]+$")


def reported_files(cfg, files):
    """The tracked files the ids of the newest full regression result (runs/regression/*/full/
    result.json) start with: the longest file an id equals or continues with `.`, `:`, ` `, `/`
    or `>`; [] when there is no such result."""
    found = sorted(glob.glob(os.path.join(cfg.worktree_root, "runs", "regression", "*", "full", "result.json")),
                   key=lambda p: os.path.getmtime(p))
    try:
        rows = (osx.read_json(found[-1], {}) or {}).get("ids") or [] if found else []
    except (osx.OSFailure, AttributeError):
        rows = []
    rows = rows if isinstance(rows, list) else []
    have, out = set(files), set()
    for row in rows:
        ident = str((row or {}).get("id") or "") if isinstance(row, dict) else ""
        for k in sorted({len(ident)} | {i for i, ch in enumerate(ident) if ch in ".: />"}, reverse=True):
            if ident[:k] in have:
                out.add(ident[:k])
                break
    return sorted(out)


def _tracked_files(root):
    res = Git(root).run("ls-files", check=False)
    return [f for f in res.out.splitlines() if f] if res.ok else []


def test_file_rows(root):
    """#50: one warning when the project's test files are not test files under the current rules
    (core.cases.is_test_path with test_roots): the files the newest full run reported ids in, else
    tracked code files shaped like tests (*.e2e.*, *-spec.*, ... or under a test/tests/e2e/spec
    folder). A verifier's cases in such a file are refused and the fixer may change it."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    files = _tracked_files(root)
    roots = cases.test_roots(cfg)
    seen = reported_files(cfg, files)
    if not seen:
        seen = [f for f in files if f.endswith(CODE_EXT) and (
            TEST_SHAPE.search(os.path.basename(f)) or any(p in TEST_FOLDERS for p in f.split("/")[:-1]))]
    missing = [f for f in seen if not cases.is_test_path(f, roots)]
    if not missing:
        return []
    return [("warning", "%d test file(s) are no test files to devloop (%s%s): a verifier's cases there are "
             "refused and the fixer may change them" % (len(missing), ", ".join(missing[:3]),
                                                         ", ..." if len(missing) > 3 else ""),
             "set tests.roots in board/config.json to their folders or globs, e.g. [\"%s\"] "
             "(devloop/README.md, Test files)" % (os.path.dirname(missing[0]) or missing[0]))]


def test_tooling_rows(root):
    """#72: rows for tests.helpers and tests.guide. A helpers entry that leaves the repository is an
    error, one that matches no tracked file a warning; the guide outside the repository is an error;
    a guide that does not exist, is not committed (agents work in worktrees of committed code), is
    empty or is longer than the prompts take (codemap.GUIDE_LIMIT) a warning; otherwise one info row
    each. A key of the wrong type is the schema's row; none when the config cannot be read."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    tests = cfg.raw.get("tests")
    if not isinstance(tests, dict):
        return []
    helpers, guide = tests.get("helpers"), tests.get("guide")
    if not isinstance(helpers, list) and not isinstance(guide, str):
        return []
    files = _tracked_files(root)
    rows, listed = [], set()
    for entry in helpers if isinstance(helpers, list) else []:
        rel = codemap.repo_rel(entry)
        if rel is None:
            rows.append(("error", "tests.helpers entry %s is %s: it is never listed" % (
                json.dumps(entry), "outside the repository" if isinstance(entry, str) and entry.strip()
                else "not a path or glob"),
                "give a path or glob relative to the repository root"))
            continue
        hits = [f for f in files if codemap.is_helper(f, (rel,))]
        if not hits:
            rows.append(("warning", "tests.helpers entry %s matches no tracked file: the code map lists nothing "
                         "for it" % json.dumps(entry),
                         "fix the path or glob (relative to the repository root, globs as in tests.roots) or "
                         "commit the file"))
        listed.update(hits)
    if listed:
        where = ("at the end of every agent's code map" if cfg.code_map
                 else "nowhere: devloop.code_map is false")
        rows.append(("info" if cfg.code_map else "warning",
                     "tests.helpers: %d file(s) listed with their signatures %s" % (len(listed), where), None))
    if isinstance(guide, str):
        rows += guide_rows(root, guide, files)
    return rows


def guide_rows(root, guide, files):
    """test_tooling_rows' rows for tests.guide = `guide`, with `files` the tracked files."""
    if not guide.strip():
        return [("warning", "tests.guide is an empty string: no prompt gets a test guide",
                 "set it to a file path or null")]
    rel = codemap.repo_rel(guide)
    path = os.path.join(root, rel) if rel else None
    if rel is None or not os.path.realpath(path).startswith(os.path.realpath(root).rstrip(os.sep) + os.sep):
        return [("error", "tests.guide %s is outside the repository: no prompt gets it" % json.dumps(guide),
                 "give a file path relative to the repository root")]
    if not os.path.isfile(path):
        return [("warning", "tests.guide %s does not exist: the verifier's and the worker's prompts get no "
                 "test guide" % rel, "write the file or remove tests.guide")]
    try:
        with open(path, errors="replace") as fh:
            size = len(fh.read().strip())
    except OSError as exc:
        return [("warning", "tests.guide %s cannot be read (%s): no prompt gets it" % (rel, exc), None)]
    rows = []
    if rel not in files:
        rows.append(("warning", "tests.guide %s is not committed: agents work in worktrees of committed code, "
                     "so their prompts get no test guide" % rel, "commit it"))
    if not size:
        rows.append(("warning", "tests.guide %s is empty: no prompt gets a test guide" % rel, None))
    elif size > codemap.GUIDE_LIMIT:
        rows.append(("warning", "tests.guide %s has %d characters: the prompts get the first %d and a line "
                     "naming the file for the rest" % (rel, size, codemap.GUIDE_LIMIT),
                     "keep the guide to what a case writer needs at most %d characters" % codemap.GUIDE_LIMIT))
    if not rows:
        rows.append(("info", "tests.guide: %s (%d characters, in the verifier's and the worker's prompts)"
                     % (rel, size), None))
    return rows


SELECT_SAMPLE = 20
SELECT_TIMEOUT = 15
SELECT_GATES = "pre-merge unit tests, affected tests, selected run"
SELECT_UPDATES = ("; a ticket whose verifier updates an old test stops with an env page unless its hand-in "
                  "names that file's test ids")
BROWSER_HINT = re.compile(r"\b(playwright|selenium|puppeteer|cypress)\b", re.I)
BROWSER_PATH_HINT = re.compile(r"(^|[/_.-])(e2e|browser|playwright|selenium|puppeteer|cypress)([/_.-]|$)", re.I)


def select_rows(root, timeout=SELECT_TIMEOUT):
    """#97: warn when tests.select is missing, errors, or maps none of a sample of the project's
    tracked test files (at most SELECT_SAMPLE, spread over the sorted list) to a test id, naming
    the pre-merge gates that then skip."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    roots = cases.test_roots(cfg)
    found = [f for f in _tracked_files(root) if cases.is_test_path(f, roots)]
    sample = found[::max(1, -(-len(found) // SELECT_SAMPLE))][:SELECT_SAMPLE]
    if not sample:
        return []
    ids, _unmapped, why = testrun.select(cfg, root, sample, timeout=timeout)
    if ids and why is None:
        return []
    tests = cfg.raw.get("tests") if isinstance(cfg.raw.get("tests"), dict) else {}
    declared = isinstance(tests.get("select"), str) and bool(tests["select"].strip())
    if why:
        problem = "tests.select failed on %d sampled test file(s) (%s)" % (len(sample), why)
    elif not declared:
        problem = ("tests.select is not set and the built-in select mapped none of %d sampled "
                   "test file(s) to a test id" % len(sample))
    else:
        problem = "tests.select mapped none of %d sampled test file(s) to a test id" % len(sample)
    return [("warning", "%s: %s will skip%s" % (problem, SELECT_GATES, SELECT_UPDATES),
             "set tests.select in board/config.json to map each changed file on stdin to test ids "
             "on stdout (devloop/README.md, Test interface)")]


def _has_browser_e2e(cfg, root, files):
    """True when config or tracked test files indicate a browser e2e layer."""
    loop = cfg.raw.get("devloop") if isinstance(cfg.raw.get("devloop"), dict) else {}
    rehearse_ids = loop.get("rehearse_ids")
    if isinstance(rehearse_ids, dict):
        for k, v in rehearse_ids.items():
            if BROWSER_PATH_HINT.search(str(k)) or BROWSER_PATH_HINT.search(str(v)):
                return True
    tests = cfg.raw.get("tests") if isinstance(cfg.raw.get("tests"), dict) else {}
    if BROWSER_PATH_HINT.search(json.dumps(tests)):
        return True
    roots = cases.test_roots(cfg)
    test_files = [f for f in files if cases.is_test_path(f, roots)]
    if any(BROWSER_PATH_HINT.search(f) for f in test_files):
        return True
    for rel in test_files[:SELECT_SAMPLE]:
        try:
            with open(os.path.join(root, rel), errors="replace") as fh:
                if BROWSER_HINT.search(fh.read(4096)):
                    return True
        except OSError:
            continue
    return False


def max_load_rows(root):
    """#100.2: suggest devloop.max_load_per_cpu when unset on a project with a browser e2e layer."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    if cfg.values.get("max_load_per_cpu") is not None:
        return []
    if not _has_browser_e2e(cfg, root, _tracked_files(root)):
        return []
    return [("warning",
             "devloop.max_load_per_cpu is not set while the project has a browser e2e layer: "
             "parallel runs can slow the browser enough to trip timing",
             "set devloop.max_load_per_cpu (e.g. 1.5 or 2) in board/config.json "
             "(devloop/README.md, Host pressure)")]


def landed_rows(root):
    """#93: one row on whether every landed ticket's code is in main (core/merged.landed_losses:
    its merged_sha, else its t/<N> head, reachable from main): a warning naming each one that is
    not (it takes a new ticket, not a repair, so it is not an error), else an info row with how
    many were checked; either names the landed tickets with neither sha. None when the config or
    the pool cannot be read or no ticket is landed."""
    try:
        cfg = config.Config(root)
    except osx.OSFailure:
        return []
    snap = _pool_snap(cfg)
    if snap is None:
        return []
    repo = Git(root)
    main_sha = repo.sha(cfg.main_branch)
    tickets = list(snap.tickets.values())
    if not main_sha or not any(t.get("state") == "landed" for t in tickets):
        return []
    lost, unknown, checked = merged.landed_losses(repo, tickets, main_sha)
    main = cfg.main_branch
    rest = ""
    if unknown:
        more = " and %d more" % (len(unknown) - SHOWN_GROUPS) if len(unknown) > SHOWN_GROUPS else ""
        rest = "; not checkable (no merged_sha, no t/<N>): %s%s" % (
            ", ".join("#%s" % i for i in unknown[:SHOWN_GROUPS]), more)
    if lost:
        named = ", ".join("#%s (%s %s)" % (i, where, sha)
                          for i, sha, where in lost)
        return [("warning", "landed tickets whose code is not in %s: %s%s" % (main, named, rest),
                 "each listed sha holds code that never reached %s: bring it back with a new ticket "
                 "(actl new --request \"...\")" % main)]
    return [("info", "landed tickets in %s: %d checked%s" % (main, checked, rest), None)]


def main(argv):
    if argv not in ([], ["--rehearse"]):
        sys.stderr.write("usage: actl doctor [--rehearse]\n")
        return 2
    try:
        root = os.path.abspath(os.environ.get("KEEPDAG_ROOT") or config.project_root())
    except osx.OSFailure as exc:
        sys.stderr.write("doctor: %s\n" % exc)
        return 2
    line, warnings = home_version.check(config.KEEPDAG_HOME)
    print(line)
    rows = project_config.doctor_rows(root)
    rows = [("warning", text, fix) for text, fix in warnings] + rows
    probed = probe_once(root)
    code = project_config.print_rows(rows + agent_rows(root, rows, os.environ.get("PATH", ""))
                                     + sandbox_rows(root, os.environ.get("PATH", "")) + phase_rows(root)
                                     + legacy_name_rows(root) + groups_rows(root) + chain_rows(root) + runnable_rows(root)
                                     + landed_rows(root)
                                     + context_rows(root)
                                     + (availability_rows(root, probed) if probed else [])
                                     + (login_probe_rows(root, probed) if probed else [])
                                     + branch_config_rows(root)
                                     + pool_rows(root) + test_file_rows(root) + test_tooling_rows(root)
                                     + select_rows(root) + max_load_rows(root))
    if not argv:
        return code
    sys.stdout.flush()
    rehearsed = rehearse.main(root)
    return rehearsed if rehearsed == 2 else max(code, rehearsed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
