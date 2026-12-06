"""End-to-end tests of the loop: a throwaway project, a throwaway pool, fake agents and fake
tests behind the real test interface. Run: python3 -m unittest discover tests_devloop"""

import calendar
import glob
import html
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
LOOP = os.path.join(HOME, "devloop")
sys.path.insert(0, LOOP)

from core import chain  # noqa: E402
from core import dag as dagmod  # noqa: E402
from core import osx, pages, userdir  # noqa: E402
from core import pool as pool_mod  # noqa: E402
from core.pool import Pool, shown_state, TICKET_STATES  # noqa: E402

BARE_AGENT = ["python3", os.path.join(HERE, "fake_agent.py")]
AGENT = BARE_AGENT + ["--model", "fake"]   # D-113: every configured agent command names its model
ROLES = ("creator", "worker", "worker_simple", "verifier", "verifier_simple", "reviewer", "fixer", "merger",
         "consolidator", "consolidator_peer")
TESTS = "python3 %s" % os.path.join(HERE, "fake_tests.py")


def with_model(argv):
    """`argv` with `--model <its program's basename>` appended when it names no model: a fixture
    command keeps the model name the tests knew it by before D-113 made the flag required."""
    if not (isinstance(argv, list) and argv and all(isinstance(x, str) for x in argv)) or "--model" in argv:
        return argv
    return argv + ["--model", os.path.basename(argv[0])]


def fill_models(agents):
    """devloop.agents with with_model applied to every plain command and tier member (D-113);
    accounts entries and malformed values are left as given."""
    def entry(e):
        if isinstance(e, dict) and list(e) == ["rotate"] and isinstance(e["rotate"], list):
            return {"rotate": [with_model(m) for m in e["rotate"]]}
        return with_model(e)

    def role(v):
        if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
            return with_model(v)
        return [entry(e) for e in v] if isinstance(v, list) else v
    return {k: role(v) for k, v in agents.items()} if isinstance(agents, dict) else agents


def git(cwd, *args):
    return subprocess.run(["git"] + list(args), cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class GitIsolatedCase(unittest.TestCase):
    """Runs every git command of the test against an empty global config, no system config and a fixed identity."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.mkdtemp(prefix="git-config-")
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg = os.path.join(tmp, "gitconfig")
        open(cfg, "w").close()
        patch = mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": cfg, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        patch.start()
        self.addCleanup(patch.stop)
        # D-128: a test that resolves the default per-user folder (no KEEPDAG_* override) must not
        # move the real home's old-named folder on the machine it runs on (core/userdir.migrate).
        stay = mock.patch.object(userdir, "migrate", lambda home: None)
        stay.start()
        self.addCleanup(stay.stop)


def link_chain(tx):
    """D-144/D-146 for groups a test writes by hand: each gap of the chain (core/chain.linear, two
    neighbours of chain.order that no edge links) gets the group_after edge that keeps the order as
    it is, so the chain is decided by edges as core/pool.new_group leaves it (the controller refuses
    a chain with gaps). Nothing is written when there is no gap."""
    gaps = chain.linear(tx.data)
    if not gaps:
        return
    dag = tx.data.raw.setdefault("dag", {})
    edges = dag.setdefault("group_after", {})
    for a, b in gaps:
        edges[b] = list(edges.get(b) or []) + [a]
    tx.put_dag(dag)


def chained_put_group(tx, group, _put=pool_mod.Tx.put_group):
    """Tx.put_group in a LoopCase with auto_chain: the write, then link_chain."""
    _put(tx, group)
    link_chain(tx)


class LoopCase(GitIsolatedCase):
    release = None
    loop_extra = {}
    fill_models = True      # config(agents=...) gives model-less fixture commands a --model (D-113)
    # D-146: groups the test writes with tx.put_group are linked into one chain of edges in the order
    # they take (link_chain); a case about gaps sets it False
    auto_chain = True

    def config(self, **devloop):
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            cfg = json.load(fh)
        if self.fill_models and "agents" in devloop:
            devloop["agents"] = fill_models(devloop["agents"])
        cfg["devloop"].update(devloop)
        with open(path, "w") as fh:
            json.dump(cfg, fh)

    def setUp(self):
        super().setUp()
        if self.auto_chain:
            linked = mock.patch.object(pool_mod.Tx, "put_group", chained_put_group)
            linked.start()
            self.addCleanup(linked.stop)
        self.tmp = tempfile.mkdtemp(prefix="loop-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(self.proj, "board"))
        self.pool_path = os.path.join(self.tmp, "pool")
        self.released = os.path.join(self.tmp, "released.txt")
        loop = {"pool": self.pool_path, "worktrees": os.path.join(self.tmp, "wt"), "remote": None,
                "max_parallel": 2, "poll_seconds": 0.2, "issuer_timeout_seconds": 120,
                "agent_timeout_seconds": 60, "pool_remote": None, "min_free_memory_gib": None,
                "release": self.release or "echo $DEVLOOP_GROUP $DEVLOOP_TICKETS >> %s" % self.released,
                "agents": {r: AGENT for r in ROLES},
                # #181: the fixture prompts stay as written; the delegation tests turn it on themselves
                "delegate_reading": [],
                # #71: the fixture commands run as written; the context-limit tests turn these on themselves
                "large_read_bytes": None, "bash_max_output": None,
                # #79: a login failure parks at once; the re-probe tests turn the 60 s wait on themselves
                "login_reprobe_seconds": None}
        loop.update(self.loop_extra)
        if self.fill_models and "agents" in self.loop_extra:
            loop["agents"] = fill_models(loop["agents"])
        config = {"config_version": 2,
                  "tests": {"preflight": TESTS + " preflight", "run": TESTS + " run", "full": TESTS + " full",
                            "roots": ["cases"]},   # the fake verifier's cases folder (#50)
                  "hard_block": {"paths": ["docs/DECISIONS.md"], "dirs": [], "patterns": []},
                  "devloop": loop}
        with open(os.path.join(self.proj, "board", "config.json"), "w") as fh:
            json.dump(config, fh)
        with open(os.path.join(self.proj, "README.md"), "w") as fh:
            fh.write("demo\n")
        git(self.proj, "init", "-q", "-b", "main")
        git(self.proj, "config", "user.name", "t")
        git(self.proj, "config", "user.email", "t@t")
        git(self.proj, "add", "-A")
        git(self.proj, "commit", "-q", "-m", "init")
        self.pool = Pool(self.pool_path, remote=None).init()
        self.plan_path = os.path.join(self.tmp, "plan", "plan.json")
        os.makedirs(os.path.dirname(self.plan_path))
        # a test must never reach a real model: a `claude` that fails loudly comes first on PATH
        guard = os.path.join(self.tmp, "guard-bin")
        os.makedirs(guard)
        with open(os.path.join(guard, "claude"), "w") as fh:
            fh.write("#!/bin/sh\necho 'real claude called from a test' >&2\nexit 97\n")
        os.chmod(os.path.join(guard, "claude"), 0o755)
        self.env = dict(os.environ, KEEPDAG_ROOT=self.proj, FAKE_PLAN=self.plan_path,
                        PATH=guard + os.pathsep + os.environ.get("PATH", ""),
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t", KEEPDAG_COOLDOWN_FILE=os.path.join(self.tmp, "cooldown.json"))
        os.environ["KEEPDAG_COOLDOWN_FILE"] = self.env["KEEPDAG_COOLDOWN_FILE"]   # restored by GitIsolatedCase's patch
        self.env["KEEPDAG_MACHINE_DIR"] = os.environ["KEEPDAG_MACHINE_DIR"] = os.path.join(self.tmp, "machine")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = os.path.join(self.tmp, "accounts")
        # a test's loop has its own slots: when the suite itself runs under a machine slot (an
        # agent's run_tests.py), the inherited DEVLOOP_SLOT must not switch the test loop's slots off
        self.env.pop("DEVLOOP_SLOT", None)
        self.env.pop("DEVLOOP_MACHINE", None)    # nor one inherited from an exclusive regression (#143)
        # bin/actl takes a main session's CLAUDE_PROJECT_DIR before KEEPDAG_ROOT: the test's project is KEEPDAG_ROOT
        self.env.pop("CLAUDE_PROJECT_DIR", None)

    # ------------------------------------------------------------ helpers

    def plan(self, **roles):
        with open(self.plan_path, "w") as fh:
            json.dump(roles, fh)

    def add(self, ident, deps=(), needs_verifier=True, complexity="simple", **extra):
        def change(tx):
            t = {"id": str(ident), "title": "ticket %s" % ident, "objective": "o", "acceptance": ["a"],
                 "needs_verifier": needs_verifier, "complexity": complexity, "state": "ready",
                 "round": 0, "feedback": [], "cases": None}
            t.update(extra)
            tx.put_ticket(t)
            dag = tx.data.dag
            dag[str(ident)] = {"depends_on": [str(d) for d in deps]}
            tx.put_dag(dict(tx.data.raw["dag"], tickets=dag))
        self.pool.update(change, "test: add #%s" % ident)

    def run_py(self, script, *args, timeout=240):
        return subprocess.run(["python3", os.path.join(LOOP, script)] + list(args), cwd=self.proj,
                              env=self.env, capture_output=True, text=True, timeout=timeout)

    def controller(self, timeout=240):
        res = self.run_py("ticket_controller.py", timeout=timeout)
        return res

    def snap(self):
        return self.pool.snapshot()

    def memory_texts(self, rel=None):
        """Memory texts in the project's default memory folder (<proj>/.devloop/memory, D-109) on
        disk: {rel: text}, or one text (None if missing). rel is the key form, "memory/role/worker.md"."""
        out = {}
        base = os.path.join(self.proj, ".devloop", "memory")
        for folder, _, names in os.walk(base):
            for n in names:
                if n.endswith(".md"):
                    full = os.path.join(folder, n)
                    with open(full) as fh:
                        out["memory/" + os.path.relpath(full, base).replace(os.sep, "/")] = fh.read()
        return out if rel is None else out.get(rel)

    def state(self, ident):
        return self.snap().ticket(str(ident)).get("state")

    def inbox_kinds(self):
        return sorted(row["kind"] for row in self.snap().inbox.values())

    def main_has(self, name):
        return git(self.proj, "ls-tree", "--name-only", "main", name) == name


def own_origin(port, headers):
    """A served board's POST headers as a browser on the board sends them: its own Origin (#76),
    unless the case passes its own Origin or Referer."""
    h = dict(headers or {})
    if not any(k.lower() in ("origin", "referer") for k in h):
        h["Origin"] = "http://127.0.0.1:%d" % port
    return h


def proc_started(pid):
    """Epoch seconds when `pid` started, or None if unreadable."""
    pid = int(pid)
    if os.path.isdir("/proc"):
        try:
            with open("/proc/%d/stat" % pid) as fh:
                data = fh.read()
            ticks = int(data[data.rindex(")") + 2:].split()[19])
            with open("/proc/stat") as fh:
                btime = int([ln.split()[1] for ln in fh if ln.startswith("btime ")][0])
            return btime + ticks / os.sysconf("SC_CLK_TCK")
        except (OSError, ValueError, IndexError):
            return None
    try:
        res = subprocess.run([osx._bin("ps", "/bin/ps"), "-o", "lstart=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=2,
                             env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError):
        return None
    text = res.stdout.strip()
    if res.returncode != 0 or not text:
        return None
    try:
        return time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


def proc_argv(pid):
    """Command argv list for `pid` (from /proc/<pid>/cmdline or `ps -ww -o command=`)."""
    pid = int(pid)
    if os.path.isdir("/proc"):
        with open("/proc/%d/cmdline" % pid) as fh:
            return fh.read().rstrip("\0").split("\0")
    res = subprocess.run([osx._bin("ps", "/bin/ps"), "-ww", "-o", "command=", "-p", str(pid)],
                         capture_output=True, text=True, timeout=2,
                         env=dict(os.environ, LC_ALL="C"))
    if res.returncode != 0:
        raise OSError(res.stderr.strip() or "ps failed for pid %d" % pid)
    return res.stdout.strip().split()
