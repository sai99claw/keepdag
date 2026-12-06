"""accounts: the registry, actl accounts, the agy, claude and codex adapters, per-account parks and account chains"""

import importlib.util
import json
import os
import pwd
import re
import shlex
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import AGENT, HERE, HOME, LOOP, ROLES, TESTS, GitIsolatedCase, LoopCase, git, own_origin  # noqa: E402,F401
from core import osx  # noqa: E402


class T184Acceptance(LoopCase):
    """#184: one accounts registry outside every repository, `actl accounts add` and `actl accounts
    list`. Expected values come from the ticket's acceptance items 1-10, not from the code."""

    FMT = "%Y-%m-%dT%H:%M:%SZ"
    SECRET = "sk-fixture-SECRET-1"
    CFG_ERR = ("board/config.json devloop.accounts_dir must be null or a folder outside every repository, "
               "given as an absolute path or one starting with ~/, not %r")

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.cool = os.environ["KEEPDAG_COOLDOWN_FILE"]
        self.harness_reg = self.env.get("KEEPDAG_ACCOUNTS_DIR")
        self.reg = os.path.join(self.tmp, "reg")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg

    # ---------------------------------------------------------------- helpers

    def acc(self):
        self.assertIsNotNone(importlib.util.find_spec("core.accounts"), "devloop/core/accounts.py is missing")
        from core import accounts
        return accounts

    def pw_home(self):
        return pwd.getpwuid(os.getuid()).pw_dir

    def account(self, cli, name, data=None, files=None, reg=None):
        d = os.path.join(reg or self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        if data is not None:
            with open(os.path.join(d, "account.json"), "w") as fh:
                json.dump(data, fh)
        for rel, text in (files or {}).items():
            with open(os.path.join(d, rel), "w") as fh:
                fh.write(text)
        return d

    def key(self, d, text, mode):
        p = os.path.join(d, "key")
        with open(p, "w") as fh:
            fh.write(text)
        os.chmod(p, mode)
        return p

    def by_id(self, rows):
        return {r["id"]: r for r in rows}

    def cli(self, *args, env=None, cwd=None, argv=None):
        script = os.path.join(LOOP, "accounts.py")
        if argv is None:
            self.assertTrue(os.path.exists(script), "devloop/accounts.py is missing")
            argv = ["python3", script]
        try:
            return subprocess.run(argv + list(args), cwd=cwd or self.proj, env=env or self.env,
                                  capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            self.fail("%s %s timed out" % (argv, args))

    def tree(self, top):
        out = []
        for folder, dirs, files in os.walk(top):
            out.append((folder, sorted(dirs), sorted(files)))
        return sorted(out)

    # ---------------------------------------------------------------- item 1

    def test_1_real_home_and_registry(self):
        accounts = self.acc()
        self.assertEqual(accounts.CLIS, ("agy", "claude", "codex"))
        fake = os.path.join(self.tmp, "fakehome")
        os.makedirs(fake)
        os.environ["HOME"] = fake
        os.environ.pop("KEEPDAG_ACCOUNTS_DIR", None)
        self.assertEqual(accounts.real_home(), self.pw_home())
        default = os.path.join(self.pw_home(), ".keepdag", "accounts")
        self.assertEqual(accounts.registry_dir(), default)
        os.environ["KEEPDAG_ACCOUNTS_DIR"] = ""
        self.assertEqual(accounts.registry_dir(), default, "an empty KEEPDAG_ACCOUNTS_DIR counts as unset")
        os.environ.pop("KEEPDAG_ACCOUNTS_DIR")
        from core.config import Config
        self.config(accounts_dir="~/regs/a")
        self.assertEqual(accounts.registry_dir(Config(self.proj)), os.path.join(self.pw_home(), "regs", "a"))
        self.config(accounts_dir="/abs/r")
        self.assertEqual(accounts.registry_dir(Config(self.proj)), "/abs/r")
        self.config(accounts_dir=None)
        self.assertEqual(accounts.registry_dir(Config(self.proj)), default)
        # the environment wins over the project setting
        self.config(accounts_dir="/abs/r")
        os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        self.assertEqual(accounts.registry_dir(Config(self.proj)), self.reg)
        self.assertEqual(accounts.registry_dir(), self.reg)

    # ---------------------------------------------------------------- item 2

    def test_2_config(self):
        from core import config as cfgmod
        self.assertIn("accounts_dir", cfgmod.DEFAULTS)
        self.assertIsNone(cfgmod.DEFAULTS["accounts_dir"])
        for bad in ("accounts", "", 3, ["/x"], True, "regs/~/a"):
            self.config(accounts_dir=bad)
            with self.assertRaises(osx.OSFailure, msg="accepted %r" % (bad,)) as cm:
                cfgmod.Config(self.proj)
            self.assertEqual(str(cm.exception), self.CFG_ERR % (bad,))
        for good in ("~/x", "/abs/r", None):
            self.config(accounts_dir=good)
            cfgmod.Config(self.proj)
        self.config(accounts_dir="/abs/r")
        self.assertEqual(cfgmod.Config(self.proj).env().get("KEEPDAG_ACCOUNTS_DIR"), self.reg)
        os.environ.pop("KEEPDAG_ACCOUNTS_DIR")
        self.assertEqual(cfgmod.Config(self.proj).env().get("KEEPDAG_ACCOUNTS_DIR"), "/abs/r")
        self.config(accounts_dir=None)
        self.assertEqual(cfgmod.Config(self.proj).env().get("KEEPDAG_ACCOUNTS_DIR"),
                         os.path.join(self.pw_home(), ".keepdag", "accounts"))

    # ---------------------------------------------------------------- item 3

    def test_3_load_all(self):
        accounts = self.acc()
        self.assertEqual(accounts.load_all(os.path.join(self.tmp, "no-such-registry")), [])
        self.account("claude", "a1", {"cli": "claude", "kind": "login", "priority": 2})
        self.account("codex", "b1", {"cli": "codex", "kind": "api_key", "priority": 1, "enabled": False})
        bad = self.account("claude", "bad", {"cli": "codex", "kind": "login"})
        nofile = self.account("claude", "nofile")
        x1 = self.account("agy", "x1", {"cli": "agy", "kind": "oauth"})
        self.account("claude", "p0", {"cli": "claude", "kind": "login"})
        self.account("other", "z1", {"cli": "other", "kind": "login"})
        with open(os.path.join(self.reg, "README"), "w") as fh:
            fh.write("not an account\n")
        rows = accounts.load_all(self.reg)
        self.assertEqual([r["id"] for r in rows],
                         ["codex/b1", "claude/a1", "claude/p0", "agy/x1", "claude/bad", "claude/nofile"])
        keys = {"id", "cli", "name", "dir", "kind", "priority", "enabled", "model", "key_env", "problem"}
        for r in rows:
            self.assertEqual(set(r), keys, r["id"])
        got = self.by_id(rows)
        self.assertEqual(got["codex/b1"], {
            "id": "codex/b1", "cli": "codex", "name": "b1", "dir": os.path.join(self.reg, "codex", "b1"),
            "kind": "api_key", "priority": 1, "enabled": False, "model": None, "key_env": None, "problem": None})
        self.assertEqual(got["claude/p0"]["priority"], 10)
        self.assertIs(got["claude/p0"]["enabled"], True)
        self.assertIsNone(got["claude/a1"]["problem"])
        self.assertEqual(got["claude/bad"]["problem"],
                         '%s/account.json: "cli" must be the folder\'s CLI "claude", not "codex"' % bad)
        self.assertEqual(got["claude/nofile"]["problem"], "%s/account.json is missing" % nofile)
        self.assertEqual(got["agy/x1"]["problem"],
                         '%s/account.json: "kind" must be "login" or "api_key", not "oauth"' % x1)

    # ---------------------------------------------------------------- item 4

    def test_4_read_key(self):
        accounts = self.acc()
        self.assertTrue(issubclass(accounts.KeyProblem, Exception))
        dirs = {}
        for n in ("k1", "k2", "k3", "k4", "k5"):
            dirs[n] = self.account("claude", n, {"cli": "claude", "kind": "api_key"})
        self.key(dirs["k1"], self.SECRET + "\n", 0o600)
        self.key(dirs["k2"], self.SECRET + "\n", 0o644)
        self.key(dirs["k3"], "", 0o600)
        self.key(dirs["k4"], "sk-a sk-b", 0o600)
        got = self.by_id(accounts.load_all(self.reg))
        self.assertEqual(accounts.read_key(got["claude/k1"]), self.SECRET)
        p = {n: os.path.join(d, "key") for n, d in dirs.items()}
        want = {
            "k2": "%s can be read by other users (mode 0644): run chmod 600 %s" % (p["k2"], p["k2"]),
            "k3": "%s is empty: write the API key into it (the key alone on one line)" % p["k3"],
            "k4": "%s holds more than the key: leave the key alone on one line" % p["k4"],
            "k5": ("%s is missing: write the API key into it (the key alone on one line) and run chmod 600 %s"
                   % (p["k5"], p["k5"])),
        }
        for n, text in want.items():
            with self.assertRaises(accounts.KeyProblem, msg=n) as cm:
                accounts.read_key(got["claude/" + n])
            self.assertEqual(str(cm.exception), text)
            self.assertNotIn(self.SECRET, str(cm.exception))
            self.assertNotIn("sk-a", str(cm.exception))

    # ---------------------------------------------------------------- item 5

    def test_5_logged_in(self):
        accounts = self.acc()
        login = lambda cli: {"cli": cli, "kind": "login"}  # noqa: E731
        self.account("claude", "c1", login("claude"), {".credentials.json": "{}"})
        self.account("claude", "c2", login("claude"), {".claude.json": json.dumps({"oauthAccount": {}})})
        self.account("claude", "c3", login("claude"), {".claude.json": "{}"})
        self.account("claude", "c4", login("claude"))
        self.account("codex", "d1", login("codex"), {"auth.json": "{}"})
        self.account("codex", "d2", login("codex"))
        self.account("agy", "e1", login("agy"))
        e2 = self.account("agy", "e2", login("agy"))
        os.makedirs(os.path.join(e2, ".config"))
        got = self.by_id(accounts.load_all(self.reg))
        want = {"claude/c1": True, "claude/c2": True, "claude/c3": False, "claude/c4": False,
                "codex/d1": True, "codex/d2": False, "agy/e1": False, "agy/e2": True}
        for ident, yes in want.items():
            self.assertIs(bool(accounts.logged_in(got[ident])), yes, ident)

    # ---------------------------------------------------------------- item 6

    def test_6_add(self):
        res = self.cli("add", "codex", "b1", "--kind", "api_key", "--priority", "3")
        self.assertEqual(res.returncode, 0, res.stderr)
        d = os.path.join(self.reg, "codex", "b1")
        q = shlex.quote(d)
        self.assertEqual(res.stdout.splitlines(), [
            "added codex/b1 (api_key, priority 3) in %s" % q,
            "write the API key into %s/key (the key alone on one line; keep the file mode 0600)" % q,
            "check with: actl accounts list"])
        for folder in (self.reg, os.path.join(self.reg, "codex"), d):
            self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700, folder)
        k = os.path.join(d, "key")
        self.assertEqual(stat.S_IMODE(os.stat(k).st_mode), 0o600)
        self.assertEqual(os.path.getsize(k), 0)
        with open(os.path.join(d, "account.json"), "rb") as fh:
            self.assertEqual(fh.read(), (json.dumps({"cli": "codex", "kind": "api_key", "priority": 3,
                                                     "enabled": True}, indent=2) + "\n").encode())
        logins = {"claude": "log in with: CLAUDE_CONFIG_DIR=%s claude auth login",
                  "codex": "log in with: CODEX_HOME=%s codex login",
                  "agy": "log in with: HOME=%s agy (start agy under that HOME, sign in, then quit it)"}
        for cli, line in logins.items():
            res = self.cli("add", cli, "l1", "--kind", "login")
            self.assertEqual(res.returncode, 0, res.stderr)
            d = os.path.join(self.reg, cli, "l1")
            q = shlex.quote(d)
            self.assertEqual(res.stdout.splitlines(), [
                "added %s/l1 (login, priority 10) in %s" % (cli, q), line % q, "check with: actl accounts list"])
            self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.reg, cli)).st_mode), 0o700)
            self.assertFalse(os.path.exists(os.path.join(d, "key")))
            with open(os.path.join(d, "account.json"), "rb") as fh:
                self.assertEqual(fh.read(), (json.dumps({"cli": cli, "kind": "login", "priority": 10,
                                                         "enabled": True}, indent=2) + "\n").encode())

    def test_6_add_refusals(self):
        res = self.cli("add", "claude", "a1", "--kind", "login")
        self.assertEqual(res.returncode, 0, res.stderr)
        before = self.tree(self.reg)
        refused = [("claude", "a1", "--kind", "login"),
                   ("gemini", "a2", "--kind", "login"),
                   ("claude", "a/b", "--kind", "login"),
                   ("claude", "a2", "--kind", "oauth"),
                   ("claude", "a2", "--kind", "login", "--priority", "-1"),
                   ("claude", "a2", "--kind", "login", "--priority", "x")]
        for args in refused:
            res = self.cli("add", *args)
            self.assertEqual(res.returncode, 2, (args, res.stdout, res.stderr))
            self.assertTrue(res.stderr.startswith("accounts: "), (args, res.stderr))
            self.assertEqual(len(res.stderr.strip().splitlines()), 1, (args, res.stderr))
            self.assertEqual(self.tree(self.reg), before, args)
        # a missing registry stays missing when the request is refused
        fresh = os.path.join(self.tmp, "fresh")
        res = self.cli("add", "gemini", "a2", "--kind", "login", env=dict(self.env, KEEPDAG_ACCOUNTS_DIR=fresh))
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertFalse(os.path.exists(fresh))
        # the same registry takes a valid request after the refusals
        res = self.cli("add", "claude", "a2", "--kind", "login", "--priority", "0")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.reg, "claude", "a2")))

    def test_6_add_refuses_registry_in_git_tree(self):
        inside = os.path.join(self.proj, "accounts")
        res = self.cli("add", "claude", "a1", "--kind", "login", env=dict(self.env, KEEPDAG_ACCOUNTS_DIR=inside))
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertTrue(res.stderr.startswith("accounts: "), res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)
        self.assertIn(os.path.realpath(self.proj), res.stderr)
        self.assertIn("never be committed", res.stderr)
        self.assertFalse(os.path.exists(inside))

    # ---------------------------------------------------------------- item 7

    def test_7_list(self):
        self.account("claude", "a1", {"cli": "claude", "kind": "login", "priority": 2}, {".credentials.json": "{}"})
        b1 = self.account("codex", "b1", {"cli": "codex", "kind": "api_key", "priority": 1, "enabled": False})
        self.key(b1, self.SECRET + "\n", 0o600)
        self.account("agy", "c1", {"cli": "agy", "kind": "login", "priority": 2})
        k1 = self.account("claude", "k1", {"cli": "claude", "kind": "api_key", "priority": 3})
        kp = self.key(k1, self.SECRET + "\n", 0o644)
        zz = self.account("claude", "zz")
        now = time.time()
        until = time.strftime(self.FMT, time.gmtime(now + 600))
        past = time.strftime(self.FMT, time.gmtime(now - 600))
        since = time.strftime(self.FMT, time.gmtime(now - 1200))

        def rec(state, until=None):
            r = {"state": state, "since": since, "text": "t", "project": self.proj, "role": "worker"}
            if until:
                r["until"] = until
            return r
        osx.write_json(self.cool, {"version": 1, "commands": {
            "claude/a1": rec("needs_login"),
            "claude/k1": rec("no_credit", until),
            "codex/b1 gpt-x": rec("quota", until),
            "agy/c1": rec("quota", past),
            "claude/a10 gpt-x": rec("quota", until),
        }})
        res = self.cli("list")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "registry: %s" % self.reg,
            "codex/b1 | api_key | priority 1 | disabled | key: yes | quota until %s (gpt-x)" % until,
            "agy/c1 | login | priority 2 | enabled | logged in: no | ready",
            "claude/a1 | login | priority 2 | enabled | logged in: yes | needs login",
            "claude/k1 | api_key | priority 3 | enabled | key: no (%s can be read by other users (mode 0644): "
            "run chmod 600 %s) | no credit (re-checked after %s)" % (kp, kp, until),
            "claude/zz | broken: %s/account.json is missing" % zz])
        self.assertNotIn(self.SECRET, res.stdout)
        self.assertNotIn(self.SECRET, res.stderr)

    def test_7_list_empty(self):
        empty = os.path.join(self.tmp, "empty")
        res = self.cli("list", env=dict(self.env, KEEPDAG_ACCOUNTS_DIR=empty))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "registry: %s" % empty,
            "no accounts yet: add one with actl accounts add <cli> <name> --kind login|api_key"])

    # ---------------------------------------------------------------- item 8

    def test_8_actl(self):
        actl = [os.path.join(HOME, "bin", "actl")]
        env = dict(self.env)
        env.pop("KEEPDAG_ROOT", None)
        env.pop("CLAUDE_PROJECT_DIR", None)
        res = self.cli("accounts", "list", env=env, cwd=self.tmp, argv=actl)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertEqual(res.stdout.splitlines()[:1], ["registry: %s" % self.reg])
        reg2 = os.path.join(self.tmp, "reg2")
        self.config(accounts_dir=reg2)
        env.pop("KEEPDAG_ACCOUNTS_DIR", None)
        res = self.cli("accounts", "list", env=env, cwd=self.proj, argv=actl)
        self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))
        self.assertEqual(res.stdout.splitlines()[:1], ["registry: %s" % reg2])
        res = self.cli("--help", env=env, cwd=self.tmp, argv=actl)
        lines = [ln for ln in res.stdout.splitlines() if ln.startswith("  accounts list|add")]
        self.assertEqual(len(lines), 1, res.stdout)
        self.assertIn("devloop/accounts.py", lines[0])

    def test_8_bad_config(self):
        self.config(accounts_dir="accounts")
        env = dict(self.env)
        env.pop("KEEPDAG_ACCOUNTS_DIR", None)
        res = self.cli("list", env=env)
        self.assertEqual(res.returncode, 2, (res.stdout, res.stderr))
        self.assertEqual(res.stderr.strip(), "accounts: " + self.CFG_ERR % ("accounts",))

    # ---------------------------------------------------------------- item 9

    def test_9_harness(self):
        self.assertEqual(self.harness_reg, os.path.join(self.tmp, "accounts"))

# ---- claude adapter: acceptance ----

class T185Acceptance(LoopCase):
    """#185: devloop/adapters/claude --account claude/<name> <claude arguments> runs the claude CLI
    found on PATH on that account, or refuses with a line devloop reads as a login failure, while
    devloop keeps treating it as claude. Expected values come from the ticket's acceptance items 1-9
    and the test_issuer / #182 fixtures they name, not from the code."""

    ADAPTER = os.path.join(LOOP, "adapters", "claude")
    SECRET = "sk-fixture-SECRET-1"
    CRED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
            "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
    RESULT = {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "session_id": "s1",
              "total_cost_usd": 0,
              "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 0}}
    # #182's fixtures (test_agents_quota.T182Acceptance): F1, and T1 = MAIN + S1, S1, S2
    F1 = {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "session_id": "sess-1",
          "total_cost_usd": 0.25,
          "usage": {"input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 3,
                    "cache_creation_input_tokens": 4},
          "modelUsage": {"claude-opus-5-5": {"inputTokens": 10, "outputTokens": 200, "cacheReadInputTokens": 3000,
                                             "cacheCreationInputTokens": 400, "costUSD": 0.2},
                         "claude-haiku-5-5": {"inputTokens": 5, "outputTokens": 60, "cacheReadInputTokens": 700,
                                              "cacheCreationInputTokens": 80, "costUSD": 0.05}}}
    MAIN = {"type": "assistant", "message": {"id": "m1", "usage": {
        "input_tokens": 10, "output_tokens": 200, "cache_read_input_tokens": 3000, "cache_creation_input_tokens": 400}}}
    S1 = {"isSidechain": True, "message": {"id": "s1", "usage": {
        "input_tokens": 2, "output_tokens": 30, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 40}}}
    S2 = {"isSidechain": True, "message": {"id": "s2", "usage": {
        "input_tokens": 3, "output_tokens": 30, "cache_read_input_tokens": 400, "cache_creation_input_tokens": 40}}}
    # test_issuer's test_2_stop_reads_a_claude_runs_tokens_from_its_transcript
    T22 = [{"type": "assistant", "message": {"id": "msg_a", "usage": {
               "input_tokens": 11, "output_tokens": 5, "cache_read_input_tokens": 100,
               "cache_creation_input_tokens": 7}}},
           {"type": "assistant", "message": {"id": "msg_b", "usage": {
               "input_tokens": 30, "output_tokens": 9, "cache_read_input_tokens": 200,
               "cache_creation_input_tokens": 0}}},
           {"type": "assistant", "message": {"id": "msg_a", "usage": {
               "input_tokens": 11, "output_tokens": 5, "cache_read_input_tokens": 100,
               "cache_creation_input_tokens": 7}}}]
    SUB = ("subagent_input_tokens", "subagent_output_tokens", "subagent_cache_read_tokens",
           "subagent_cache_write_tokens")

    FAKE = r'''
import json, os, sys, time
tmp = %r
with open(os.path.join(tmp, "claude-got.jsonl"), "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "pid": os.getpid()}) + "\n")
data = sys.stdin.read()
part = os.path.join(tmp, "claude-stdin.part")
with open(part, "w") as fh:
    fh.write(data)
os.replace(part, os.path.join(tmp, "claude-stdin.txt"))
mode = os.environ.get("FAKE_CLAUDE", "done")
if mode == "sleep":
    time.sleep(60)
    sys.exit(0)
if mode == "rc3":
    sys.stdout.write("fake-out-3\n")
    sys.stderr.write("fake-err-3\n")
    sys.exit(3)
res = os.environ.get("DEVLOOP_RESULT")
if res:
    with open(res, "w") as fh:
        json.dump({"kind": "done"}, fh)
print(json.dumps(%r if mode == "f1" else %r))
'''

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.env.pop("FAKE_CLAUDE", None)
        os.environ.pop("FAKE_CLAUDE", None)
        self.reg = os.path.join(self.tmp, "reg")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        self.a1 = self.account("claude", "a1", {"cli": "claude", "kind": "login", "priority": 1})
        self.k1 = self.account("claude", "k1", {"cli": "claude", "kind": "api_key", "priority": 2})
        self.key(self.k1, self.SECRET + "\n", 0o600)
        self.off = self.account("claude", "off", {"cli": "claude", "kind": "login", "priority": 3,
                                                  "enabled": False})
        self.k2 = self.account("claude", "k2", {"cli": "claude", "kind": "api_key", "priority": 4})
        self.key(self.k2, "", 0o600)
        self.fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.fakebin)
        fake = os.path.join(self.fakebin, "claude")
        with open(fake, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.FAKE % (self.tmp, self.F1, self.RESULT))
        os.chmod(fake, 0o755)
        self.got_path = os.path.join(self.tmp, "claude-got.jsonl")
        self.stdin_path = os.path.join(self.tmp, "claude-stdin.txt")
        self.fakehome = os.path.join(self.tmp, "fakehome")
        os.makedirs(self.fakehome)
        self.py = os.path.join(self.tmp, "py")
        os.makedirs(self.py)
        os.symlink(sys.executable, os.path.join(self.py, "python3"))

    # ---------------------------------------------------------------- helpers

    def account(self, cli, name, data):
        d = os.path.join(self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "account.json"), "w") as fh:
            json.dump(data, fh)
        return d

    def key(self, d, text, mode):
        p = os.path.join(d, "key")
        with open(p, "w") as fh:
            fh.write(text)
        os.chmod(p, mode)
        return p

    def acc(self):
        self.assertIsNotNone(importlib.util.find_spec("core.accounts"), "devloop/core/accounts.py is missing")
        from core import accounts
        return accounts

    def need_adapter(self):
        self.assertTrue(os.path.isfile(self.ADAPTER), "devloop/adapters/claude is missing")

    def pw_home(self):
        return pwd.getpwuid(os.getuid()).pw_dir

    def path(self, *first):
        return os.pathsep.join(list(first) + [self.fakebin, self.env["PATH"]])

    def adapter(self, *args, env=None, inp="hello"):
        self.need_adapter()
        try:
            return subprocess.run([self.ADAPTER] + list(args), input=inp,
                                  env=env if env is not None else dict(self.env, PATH=self.path()),
                                  capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("the adapter %s timed out" % (args,))

    def got(self):
        self.assertTrue(os.path.exists(self.got_path), "the fake claude did not run")
        with open(self.got_path) as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(rows), 1, "the fake claude ran %d times" % len(rows))
        return rows[0]

    def clear(self):
        for p in (self.got_path, self.stdin_path):
            if os.path.exists(p):
                os.unlink(p)

    def munged(self):
        return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(self.proj))

    def write_lines(self, path, rows):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in rows))

    def write_t1(self, base):
        p = os.path.join(base, "projects", self.munged())
        self.write_lines(os.path.join(p, "sess-1.jsonl"), [self.MAIN])
        self.write_lines(os.path.join(p, "sess-1", "subagents", "agent-a1.jsonl"), [self.S1, self.S1, self.S2])
        with open(os.path.join(p, "sess-1", "subagents", "agent-a1.meta.json"), "w") as fh:
            fh.write("{}")

    def in_process(self, path):
        """os.environ for in-process agents.start calls: PATH, an empty HOME."""
        os.environ["PATH"] = path
        os.environ["HOME"] = self.fakehome

    def start(self, chain, run, effort=None):
        from core import agents
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=chain, worker_simple=chain))
        try:
            return agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, run), 30,
                                effort=effort)
        except osx.OSFailure as exc:
            self.fail(str(exc))

    def finish(self, chain, run, effort=None):
        p = self.start(chain, run, effort)
        try:
            return p.finish()
        except osx.OSFailure as exc:
            self.fail(str(exc))

    def expected_env(self, parent, remove, add):
        want = {k: v for k, v in parent.items() if k not in remove}
        want["HOME"] = self.pw_home()
        if "GIT_CONFIG_GLOBAL" not in parent:
            gc = os.path.join(self.pw_home(), ".gitconfig")
            if os.path.exists(gc):
                want["GIT_CONFIG_GLOBAL"] = gc
        want.update(add)
        return want

    def same_env(self, got, want, what):
        got = {k: v for k, v in got.items() if k != "LC_CTYPE"}     # PEP 538 coercion of the interpreter
        want = {k: v for k, v in want.items() if k != "LC_CTYPE"}
        extra = sorted(set(got) - set(want))
        missing = sorted(set(want) - set(got))
        changed = sorted(k for k in set(got) & set(want) if got[k] != want[k])
        self.assertEqual((extra, missing, changed), ([], [], []),
                         "%s: claude's environment differs (extra, missing, changed names)" % what)

    def refusal_line(self, ident, problem):
        return "%s is not logged in: %s; then run `actl tickets login-ok %s`" % (ident, problem, ident)

    # ---------------------------------------------------------------- item 1

    def test_1_interface_file(self):
        self.need_adapter()
        with open(self.ADAPTER) as fh:
            self.assertEqual(fh.readline().rstrip("\n"), "#!/usr/bin/env python3")
        mode = git(HOME, "ls-files", "-s", "devloop/adapters/claude")
        self.assertTrue(mode.startswith("100755 "), "git mode of devloop/adapters/claude: %r" % mode)

    def test_1_arguments_pass_unchanged_and_claude_replaces_the_adapter(self):
        self.need_adapter()
        args = ["-p", "--model", "m1", "--allowedTools", "Agent", "Read", "--output-format", "json"]
        try:
            proc = subprocess.Popen([self.ADAPTER, "--account", "claude/a1"] + args, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env=dict(self.env, PATH=self.path()))
            out, err = proc.communicate("hello", timeout=30)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.communicate()
            self.fail("the adapter timed out")
        self.assertEqual(proc.returncode, 0, err)
        row = self.got()
        self.assertEqual(row["argv"], args)
        self.assertEqual(row["pid"], proc.pid, "claude is not the adapter's own process (os.execve)")
        with open(self.stdin_path) as fh:
            self.assertEqual(fh.read(), "hello")
        self.assertEqual(out, json.dumps(self.RESULT) + "\n", "stdout is not claude's own")
        # stdout, stderr and the exit code are claude's own
        self.clear()
        res = self.adapter("--account", "claude/a1", "-p", env=dict(self.env, PATH=self.path(), FAKE_CLAUDE="rc3"))
        self.assertEqual((res.returncode, res.stdout, res.stderr), (3, "fake-out-3\n", "fake-err-3\n"))

    def test_1_bad_arguments_exit_2(self):
        self.need_adapter()
        # positive control on the same setup
        res = self.adapter("--account", "claude/a1", "-p")
        self.assertEqual(res.returncode, 0, res.stderr)
        for args in ([], ["--account"], ["-p"], ["-p", "--account", "claude/a1"], ["--acount", "claude/a1", "-p"],
                     ["--account", "codex/a1", "-p"], ["--account", "agy/a1"], ["--account", "a1", "-p"]):
            self.clear()
            res = self.adapter(*args)
            self.assertEqual(res.returncode, 2, "%s: %s" % (args, res.stderr))
            lines = res.stderr.splitlines()
            self.assertEqual(len(lines), 1, "%s: %r" % (args, res.stderr))
            self.assertTrue(lines[0].startswith("claude adapter: "), "%s: %r" % (args, res.stderr))
            self.assertFalse(os.path.exists(self.got_path), "%s: claude ran" % (args,))

    # ---------------------------------------------------------------- item 2

    def test_2_program_is_the_first_claude_on_path_besides_the_adapter(self):
        self.need_adapter()
        adapters = os.path.dirname(self.ADAPTER)
        res = self.adapter("--account", "claude/a1", "-p", env=dict(self.env, PATH=self.path(adapters)))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.got()["argv"], ["-p"])
        # a link to the adapter elsewhere, a claude that is not executable, a folder named claude
        link, noexec, folder = (os.path.join(self.tmp, n) for n in ("linkbin", "noexec", "dirbin"))
        for d in (link, noexec, folder):
            os.makedirs(d)
        os.symlink(self.ADAPTER, os.path.join(link, "claude"))
        with open(os.path.join(noexec, "claude"), "w") as fh:
            fh.write("#!/bin/sh\nexit 96\n")
        os.chmod(os.path.join(noexec, "claude"), 0o644)
        os.makedirs(os.path.join(folder, "claude"))
        self.clear()
        res = self.adapter("--account", "claude/a1", "-q", env=dict(self.env, PATH=self.path(link, noexec, folder)))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.got()["argv"], ["-q"])

    def test_2_no_claude_on_path_exits_127(self):
        self.need_adapter()
        self.clear()
        res = self.adapter("--account", "claude/a1", "-p", env=dict(self.env, PATH=self.py))
        self.assertEqual(res.returncode, 127, res.stderr)
        self.assertEqual(res.stderr.splitlines(), ["claude adapter: no claude program on PATH (besides this adapter)"])
        self.assertFalse(os.path.exists(self.got_path))

    # ---------------------------------------------------------------- item 3

    def parent(self, **extra):
        env = dict(self.env, PATH=self.path(), HOME=self.fakehome, CLAUDE_CONFIG_DIR="/elsewhere",
                   DEVLOOP_RESULT=os.path.join(self.tmp, "res.json"), OTHER_VAR_T185="kept", **extra)
        env.update({n: "parent" for n in self.CRED})
        return env

    def test_3_credential_vars(self):
        accounts = self.acc()
        self.assertEqual(getattr(accounts, "CREDENTIAL_VARS", None), self.CRED)

    def test_3_login_account_environment(self):
        self.need_adapter()
        for drop_gc in (False, True):
            parent = self.parent()
            if drop_gc:
                parent.pop("GIT_CONFIG_GLOBAL", None)
            else:
                self.assertIn("GIT_CONFIG_GLOBAL", parent, "the harness sets GIT_CONFIG_GLOBAL")
            self.clear()
            res = self.adapter("--account", "claude/a1", "-p", env=parent)
            self.assertEqual(res.returncode, 0, res.stderr)
            env = self.got()["env"]
            self.assertEqual(env.get("CLAUDE_CONFIG_DIR"), os.path.join(self.reg, "claude", "a1"))
            self.assertEqual([n for n in self.CRED if n in env], [])
            self.assertEqual(env.get("HOME"), self.pw_home())
            for n in ("KEEPDAG_ROOT", "DEVLOOP_RESULT", "KEEPDAG_ACCOUNTS_DIR", "OTHER_VAR_T185"):
                self.assertEqual(env.get(n), parent[n], n)
            self.same_env(env, self.expected_env(parent, set(self.CRED) | {"CLAUDE_CONFIG_DIR"},
                                                 {"CLAUDE_CONFIG_DIR": os.path.join(self.reg, "claude", "a1")}),
                          "login, GIT_CONFIG_GLOBAL %s" % ("unset" if drop_gc else "set"))
            self.assertNotIn(self.SECRET, res.stdout + res.stderr)

    def test_3_api_key_account_environment(self):
        self.need_adapter()
        parent = self.parent()
        res = self.adapter("--account", "claude/k1", "-p", env=parent)
        self.assertEqual(res.returncode, 0, res.stderr)
        env = self.got()["env"]
        self.assertEqual(env.get("ANTHROPIC_API_KEY"), self.SECRET)
        self.assertNotIn("CLAUDE_CONFIG_DIR", env)
        self.assertEqual([n for n in self.CRED if n in env and n != "ANTHROPIC_API_KEY"], [])
        self.assertEqual(env.get("HOME"), self.pw_home())
        self.same_env(env, self.expected_env(parent, set(self.CRED) | {"CLAUDE_CONFIG_DIR"},
                                             {"ANTHROPIC_API_KEY": self.SECRET}), "api_key")
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)
        # key_env
        self.account("claude", "k1", {"cli": "claude", "kind": "api_key", "priority": 2, "key_env": "MY_KEY_VAR"})
        parent = self.parent(MY_KEY_VAR="parent")
        parent.pop("GIT_CONFIG_GLOBAL", None)
        self.clear()
        res = self.adapter("--account", "claude/k1", "-p", env=parent)
        self.assertEqual(res.returncode, 0, res.stderr)
        env = self.got()["env"]
        self.assertEqual(env.get("MY_KEY_VAR"), self.SECRET)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("CLAUDE_CONFIG_DIR", env)
        self.assertEqual([n for n in self.CRED if n in env], [])
        self.same_env(env, self.expected_env(parent, set(self.CRED) | {"CLAUDE_CONFIG_DIR", "MY_KEY_VAR"},
                                             {"MY_KEY_VAR": self.SECRET}), "api_key with key_env")
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)

    # ---------------------------------------------------------------- item 4

    def test_4_refusals(self):
        self.need_adapter()
        accounts = self.acc()
        from core import agents
        # positive control on the same registry: k1 runs
        res = self.adapter("--account", "claude/k1", "-p")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)
        self.clear()
        bad = self.account("claude", "bad", {"cli": "claude", "kind": "weird"})
        problems = {a["id"]: a["problem"] for a in accounts.load_all(self.reg)}
        self.assertTrue(problems.get("claude/bad"), "load_all finds no problem with claude/bad")
        self.assertIn(bad, problems["claude/bad"])

        def key_problem(d):
            with self.assertRaises(accounts.KeyProblem) as cm:
                accounts.read_key({"id": "x", "cli": "claude", "kind": "api_key", "dir": d, "key_env": None})
            return str(cm.exception)

        cases = [("claude/none", "no account folder %s; add it with actl accounts add claude none --kind login|api_key"
                  % os.path.join(self.reg, "claude", "none")),
                 ("claude/bad", problems["claude/bad"]),
                 ("claude/off", '%s has "enabled": false' % os.path.join(self.off, "account.json")),
                 ("claude/k2", key_problem(self.k2))]
        for ident, problem in cases + [("claude/k1", None)]:
            if ident == "claude/k1":
                os.chmod(os.path.join(self.k1, "key"), 0o644)
                problem = key_problem(self.k1)
            self.clear()
            res = self.adapter("--account", ident, "-p")
            line = self.refusal_line(ident, problem)
            self.assertEqual(res.returncode, 1, "%s: %s" % (ident, res.stderr))
            self.assertEqual(res.stdout, line + "\n", ident)
            self.assertFalse(os.path.exists(self.got_path), "%s: claude ran" % ident)
            self.assertNotIn(self.SECRET, res.stdout + res.stderr, ident)
            log = os.path.join(self.tmp, "refusal-%s.log" % ident.replace("/", "-"))
            with open(log, "w") as fh:
                fh.write(res.stdout)
            self.assertTrue(agents._says_login(log, 1), "%s: devloop does not read it as a login failure" % ident)

    # ---------------------------------------------------------------- item 5

    def test_5_devloop_treats_it_as_claude(self):
        self.need_adapter()
        self.in_process(self.path())
        hand = self.finish([[self.ADAPTER, "--account", "claude/a1", "-p", "--model", "m1"]], "run5", effort="high")
        row = self.got()
        self.assertEqual(row["argv"], ["-p", "--model", "m1", "--effort", "high"])
        with open(self.stdin_path) as fh:
            self.assertEqual(fh.read(), "go")
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertIsInstance(hand.cost, dict)
        self.assertEqual((hand.cost.get("model"), hand.cost.get("effort")), ("m1", "high"), hand.cost)

    # ---------------------------------------------------------------- item 6

    def test_6_cli_not_installed_falls_through(self):
        self.need_adapter()
        accounts = self.acc()
        self.assertTrue(hasattr(accounts, "find_cli"), "accounts.find_cli does not exist")
        self.assertTrue(hasattr(accounts, "account_of"), "accounts.account_of does not exist")
        self.in_process(self.py)
        hand_in = 'echo \'{"kind": "done", "by": "second"}\' > "$DEVLOOP_RESULT"'
        hand = self.finish([[self.ADAPTER, "--account", "claude/a1", "-p", "--model", "m1"], ["/bin/sh", "-c", hand_in, "sh", "--model", "m2"]], "run6")
        self.assertEqual(hand.result, {"kind": "done", "by": "second"})
        self.assertFalse(os.path.exists(self.got_path))
        tried = (hand.cost or {}).get("fell_back_from") or []
        self.assertTrue(tried, hand.cost)
        self.assertEqual((tried[0].get("outcome"), tried[0].get("model")), ("not found", "m1"), tried)
        # no next command: the start raises OSFailure as for a missing program
        with self.assertRaises(AssertionError) as cm:
            self.finish([[self.ADAPTER, "--account", "claude/a1", "-p", "--model", "m1"]], "run6b")
        self.assertIn("no command for worker could start", str(cm.exception))
        self.assertFalse(os.path.exists(self.got_path))

    def test_6b_boot_id_finds_sysctl_without_sbin_on_path(self):
        from core import osx
        self.in_process(self.py)
        bid = osx.boot_id()
        self.assertTrue(bid and bid != "unknown", bid)

    # ---------------------------------------------------------------- item 7

    def test_7_account_of(self):
        accounts = self.acc()
        self.assertTrue(hasattr(accounts, "account_of"), "accounts.account_of does not exist")
        self.assertTrue(hasattr(accounts, "adapters_dir"), "accounts.adapters_dir does not exist")
        d = accounts.adapters_dir()
        self.assertTrue(os.path.isabs(d), d)
        self.assertEqual(os.path.realpath(d), os.path.realpath(os.path.join(HOME, "devloop", "adapters")))
        ad = os.path.join(HOME, "devloop", "adapters", "claude")
        link = os.path.join(self.tmp, "linkbin", "claude")
        os.makedirs(os.path.dirname(link))
        os.symlink(ad, link)
        tmpbin = os.path.join(self.tmp, "bin", "claude")
        for argv, want in (([ad, "--account", "claude/a1", "-p"], "claude/a1"),
                           ([ad, "--account", "claude/a1"], "claude/a1"),
                           ([link, "--account", "claude/k1", "-p"], "claude/k1"),
                           ([tmpbin, "--account", "claude/a1"], None),
                           ([ad, "--account", "codex/a1"], None),
                           ([ad, "-p"], None),
                           ([ad, "--account"], None),
                           ([ad, "-p", "--account", "claude/a1"], None),
                           (["claude", "--account", "claude/a1"], None)):
            self.assertEqual(accounts.account_of(argv), want, argv)

    # ---------------------------------------------------------------- item 8

    def test_8a_stop_reads_the_transcript_in_the_account_folder(self):
        self.need_adapter()
        self.in_process(self.path())
        os.environ["FAKE_CLAUDE"] = "sleep"
        p = self.start([[self.ADAPTER, "--account", "claude/a1", "-p", "--model", "m1"]], "run8a")
        self.addCleanup(p.stop)
        deadline = time.time() + 20
        while not os.path.exists(self.stdin_path):
            if time.time() > deadline:
                self.fail("the fake claude did not start")
            time.sleep(0.05)
        self.write_lines(os.path.join(self.a1, "projects", self.munged(), "sess-t22.jsonl"), self.T22)
        row = p.stop()
        self.assertIsInstance(row, dict, "Pending.stop() returned %r, not a cost row" % (row,))
        self.assertEqual(row.get("input_tokens"), 41, row)
        self.assertIs(row.get("from_transcript"), True, row)
        self.assertEqual(row.get("session_id"), "sess-t22", row)

    def test_8b_subagent_usage_in_the_account_folder(self):
        self.need_adapter()
        self.in_process(self.path())
        os.environ["FAKE_CLAUDE"] = "f1"
        self.write_t1(self.a1)
        hand = self.finish([[self.ADAPTER, "--account", "claude/a1", "-p", "--model", "m1"]], "run8b")
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertEqual(tuple((hand.cost or {}).get(k) for k in self.SUB), (5, 60, 700, 80), hand.cost)

    def test_8c_api_key_account_keeps_home_transcripts(self):
        self.need_adapter()
        self.in_process(self.path())
        os.environ["FAKE_CLAUDE"] = "f1"
        self.write_t1(os.path.join(self.fakehome, ".claude"))
        hand = self.finish([[self.ADAPTER, "--account", "claude/k1", "-p", "--model", "m1"]], "run8c")
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertEqual(tuple((hand.cost or {}).get(k) for k in self.SUB), (5, 60, 700, 80), hand.cost)

# ---- claude adapter: unit tests ----

class ClaudeAdapterUnits(unittest.TestCase):
    """accounts' adapter helpers: find_cli, refusal problems, account_of, CREDENTIAL_VARS."""

    def setUp(self):
        import tempfile
        from core import accounts
        self.acc = accounts
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)

    def _exe(self, folder, name="claude", mode=0o755):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(path, mode)
        return path

    def test_credential_vars(self):
        self.assertEqual(self.acc.CREDENTIAL_VARS, (
            "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
            "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"))

    def test_find_cli_skips_a_non_executable_file(self):
        a = os.path.join(self.tmp, "a")
        self._exe(a, mode=0o644)
        good = self._exe(os.path.join(self.tmp, "b"))
        self.assertEqual(self.acc.find_cli("claude", a + os.pathsep + os.path.dirname(good)), good)
        self.assertIsNone(self.acc.find_cli("claude", a))

    def test_find_cli_skips_the_adapters_folder_and_links_to_it(self):
        good = self._exe(os.path.join(self.tmp, "b"))
        link = os.path.join(self.tmp, "l")
        os.makedirs(link)
        os.symlink(os.path.join(self.acc.adapters_dir(), "claude"), os.path.join(link, "claude"))
        path = os.pathsep.join([self.acc.adapters_dir(), link, os.path.dirname(good)])
        self.assertEqual(self.acc.find_cli("claude", path), good)

    def test_account_of_follows_a_link_to_the_adapter(self):
        link = os.path.join(self.tmp, "claude")
        os.symlink(os.path.join(self.acc.adapters_dir(), "claude"), link)
        self.assertEqual(self.acc.account_of([link, "--account", "claude/a1", "-p"]), "claude/a1")
        self.assertIsNone(self.acc.account_of([link, "--account", "claude/"]))
        self.assertIsNone(self.acc.account_of([self._exe(os.path.join(self.tmp, "x")), "--account", "claude/a1"]))

    def _account(self, name, data, key=None):
        d = os.path.join(self.tmp, "reg", "claude", name)
        os.makedirs(d)
        with open(os.path.join(d, "account.json"), "w") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))
        if key is not None:
            with open(os.path.join(d, "key"), "w") as fh:
                fh.write(key)
            os.chmod(os.path.join(d, "key"), 0o600)
        return self.acc.load(os.path.join(self.tmp, "reg"), "claude", name)

    def test_refusal_problem_for_each_account_json_problem(self):
        for name, data in (("j1", "not json"), ("j2", {"cli": "codex", "kind": "login"}),
                           ("j3", {"cli": "claude", "kind": "x"}),
                           ("j4", {"cli": "claude", "kind": "login", "priority": -1}),
                           ("j5", {"cli": "claude", "kind": "login", "enabled": "no"}),
                           ("j6", {"cli": "claude", "kind": "login", "key_env": "1X"})):
            account = self._account(name, data)
            self.assertIsNotNone(account["problem"], name)
            self.assertEqual(self.acc.account_problem(account), account["problem"])
            line = self.acc.refusal("claude/" + name, account["problem"])
            self.assertEqual(line, "claude/%s is not logged in: %s; then run `actl tickets login-ok claude/%s`"
                             % (name, account["problem"], name))
        missing = self.acc.load(os.path.join(self.tmp, "reg"), "claude", "none")
        self.assertTrue(self.acc.account_problem(missing).startswith("no account folder "))
        off = self._account("off", {"cli": "claude", "kind": "login", "enabled": False})
        self.assertEqual(self.acc.account_problem(off), '%s/account.json has "enabled": false' % off["dir"])
        ok = self._account("k1", {"cli": "claude", "kind": "api_key"}, key="sk-fixture-SECRET-1")
        self.assertIsNone(self.acc.account_problem(ok))
        empty = self._account("k2", {"cli": "claude", "kind": "api_key"}, key="")
        self.assertIn("is empty", self.acc.account_problem(empty))

    def test_adapter_env_keeps_a_set_git_config_global(self):
        account = self._account("a1", {"cli": "claude", "kind": "login"})
        env = self.acc.adapter_env(account, {"GIT_CONFIG_GLOBAL": "/x", "ANTHROPIC_API_KEY": "p",
                                             "CLAUDE_CONFIG_DIR": "/e", "OTHER": "o"})
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/x")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], account["dir"])
        self.assertEqual(env["OTHER"], "o")
        self.assertNotIn("ANTHROPIC_API_KEY", env)

    def test_cost_reads_the_transcript_from_the_configured_registry(self):
        # no KEEPDAG_ACCOUNTS_DIR anywhere: the registry is the one cfg.accounts_dir names
        from types import SimpleNamespace
        from core import agents
        account = self._account("a1", {"cli": "claude", "kind": "login"})
        cwd = os.path.join(self.tmp, "proj")
        os.makedirs(cwd)
        folder = os.path.join(account["dir"], "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd))
        os.makedirs(folder)
        with open(os.path.join(folder, "sess-u1.jsonl"), "w") as fh:
            fh.write(json.dumps({"type": "assistant", "message": {"id": "m1", "usage": {
                "input_tokens": 41, "output_tokens": 5, "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0}}}) + "\n")
        cfg = SimpleNamespace(accounts_dir=os.path.join(self.tmp, "reg"), prices=None)
        with mock.patch.dict(os.environ):
            os.environ.pop(self.acc.ENV, None)
            p = agents.Pending("worker", [], "go", cwd, {}, self.tmp, "r", 30, None, cfg)
            p.argv = [os.path.join(self.acc.adapters_dir(), "claude"), "--account", "claude/a1", "-p"]
            p.log = os.path.join(self.tmp, "agent-1.log")
            open(p.log, "w").close()
            p.attempt_started = time.time() - 10
            row = p._cost(None, 1, False, False, outcome="interrupted")
        self.assertEqual(row.get("input_tokens"), 41, row)
        self.assertEqual(row.get("session_id"), "sess-u1", row)


# ---- codex adapter: acceptance ----

class T186Acceptance(LoopCase):
    """#186: devloop/adapters/codex --account codex/<name> <codex arguments> runs the codex CLI found on
    PATH on that account's own CODEX_HOME (an api_key account's key in CODEX_API_KEY), with a ticket's
    --effort turned into model_reasoning_effort. Expected values come from acceptance items 1-7."""

    ADAPTER = os.path.join(LOOP, "adapters", "codex")
    SECRET = "sk-fixture-SECRET-1"
    CRED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
            "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
    EV1 = {"type": "thread.started", "thread_id": "t-1"}
    EV2 = {"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 600, "output_tokens": 50}}

    FAKE = r'''
import json, os, sys
tmp = %r
with open(os.path.join(tmp, "codex-got.jsonl"), "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "pid": os.getpid()}) + "\n")
data = sys.stdin.read()
part = os.path.join(tmp, "codex-stdin.part")
with open(part, "w") as fh:
    fh.write(data)
os.replace(part, os.path.join(tmp, "codex-stdin.txt"))
print(json.dumps(%r))
print(json.dumps(%r))
sys.stdout.flush()
res = os.environ.get("DEVLOOP_RESULT")
if res:
    with open(res, "w") as fh:
        json.dump({"kind": "done"}, fh)
'''

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.reg = os.path.join(self.tmp, "reg")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        self.a1 = self.account("codex", "a1", {"cli": "codex", "kind": "login", "priority": 1})
        self.k1 = self.account("codex", "k1", {"cli": "codex", "kind": "api_key", "priority": 2})
        self.key(self.k1, self.SECRET + "\n", 0o600)
        self.fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.fakebin)
        fake = os.path.join(self.fakebin, "codex")
        with open(fake, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.FAKE % (self.tmp, self.EV1, self.EV2))
        os.chmod(fake, 0o755)
        self.got_path = os.path.join(self.tmp, "codex-got.jsonl")
        self.stdin_path = os.path.join(self.tmp, "codex-stdin.txt")
        self.fakehome = os.path.join(self.tmp, "fakehome")
        os.makedirs(self.fakehome)
        self.py = os.path.join(self.tmp, "py")
        os.makedirs(self.py)
        os.symlink(sys.executable, os.path.join(self.py, "python3"))

    # ---------------------------------------------------------------- helpers

    def account(self, cli, name, data):
        d = os.path.join(self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "account.json"), "w") as fh:
            json.dump(data, fh)
        return d

    def key(self, d, text, mode):
        p = os.path.join(d, "key")
        with open(p, "w") as fh:
            fh.write(text)
        os.chmod(p, mode)
        return p

    def acc(self):
        self.assertIsNotNone(importlib.util.find_spec("core.accounts"), "devloop/core/accounts.py is missing")
        from core import accounts
        return accounts

    def need_adapter(self):
        self.assertTrue(os.path.isfile(self.ADAPTER), "devloop/adapters/codex is missing")

    def pw_home(self):
        return pwd.getpwuid(os.getuid()).pw_dir

    def path(self, *first):
        return os.pathsep.join(list(first) + [self.fakebin, self.env["PATH"]])

    def adapter(self, *args, env=None, inp="hello"):
        self.need_adapter()
        try:
            return subprocess.run([self.ADAPTER] + list(args), input=inp,
                                  env=env if env is not None else dict(self.env, PATH=self.path()),
                                  capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("the adapter %s timed out" % (args,))

    def got(self):
        self.assertTrue(os.path.exists(self.got_path), "the fake codex did not run")
        with open(self.got_path) as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(rows), 1, "the fake codex ran %d times" % len(rows))
        return rows[0]

    def clear(self):
        for p in (self.got_path, self.stdin_path):
            if os.path.exists(p):
                os.unlink(p)

    def effort_arg(self, r):
        return ["-c", 'model_reasoning_effort="%s"' % r]

    # ---------------------------------------------------------------- item 1

    def test_1_interface_file(self):
        self.need_adapter()
        with open(self.ADAPTER) as fh:
            self.assertEqual(fh.readline().rstrip("\n"), "#!/usr/bin/env python3")
        mode = git(HOME, "ls-files", "-s", "devloop/adapters/codex")
        self.assertTrue(mode.startswith("100755 "), "git mode of devloop/adapters/codex: %r" % mode)

    def test_1_example_and_codex_replaces_the_adapter(self):
        self.need_adapter()
        args = ["exec", "--json", "--model", "gpt-x", "-", "--effort", "max"]
        try:
            proc = subprocess.Popen([self.ADAPTER, "--account", "codex/a1"] + args, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env=dict(self.env, PATH=self.path()))
            out, err = proc.communicate("hello", timeout=30)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.communicate()
            self.fail("the adapter timed out")
        self.assertEqual(proc.returncode, 0, err)
        row = self.got()
        self.assertEqual(row["argv"], ["exec", "-c", 'model_reasoning_effort="xhigh"', "--json", "--model", "gpt-x",
                                       "-"])
        self.assertEqual(row["pid"], proc.pid, "codex is not the adapter's own process (os.execve)")
        with open(self.stdin_path) as fh:
            self.assertEqual(fh.read(), "hello")
        self.assertEqual(out, json.dumps(self.EV1) + "\n" + json.dumps(self.EV2) + "\n", "stdout is not codex's own")

    def test_1_effort_rewrite(self):
        self.need_adapter()
        cases = [
            # without --effort the rest goes unchanged
            (["exec", "--json", "--model", "gpt-x", "-"], ["exec", "--json", "--model", "gpt-x", "-"]),
            (["--json", "-"], ["--json", "-"]),
            # no 'exec': at the front
            (["--effort", "low", "--json", "-"], self.effort_arg("low") + ["--json", "-"]),
            # several pairs: removed, the last one counts
            (["--effort", "low", "exec", "--effort", "medium", "-", "--effort", "high"],
             ["exec"] + self.effort_arg("high") + ["-"]),
            # inserted right after 'exec', later arguments keep their order
            (["exec", "resume", "--last", "--effort", "xhigh"], ["exec"] + self.effort_arg("xhigh") + ["resume", "--last"]),
        ]
        for e in ("low", "medium", "high", "xhigh", "max"):
            cases.append((["exec", "-", "--effort", e], ["exec"] + self.effort_arg("xhigh" if e == "max" else e) + ["-"]))
        for args, want in cases:
            self.clear()
            res = self.adapter("--account", "codex/a1", *args)
            self.assertEqual(res.returncode, 0, "%s: %s" % (args, res.stderr))
            self.assertEqual(self.got()["argv"], want, args)

    def test_1_bad_arguments_exit_2(self):
        self.need_adapter()
        # positive control on the same setup
        res = self.adapter("--account", "codex/a1", "exec", "-")
        self.assertEqual(res.returncode, 0, res.stderr)
        for args in ([], ["--account"], ["exec"], ["exec", "--account", "codex/a1"], ["--acount", "codex/a1", "exec"],
                     ["--account", "claude/a1", "exec"], ["--account", "agy/a1", "exec"], ["--account", "a1", "exec"],
                     ["--account", "codex/", "exec"]):
            self.clear()
            res = self.adapter(*args)
            self.assertEqual(res.returncode, 2, "%s: %s" % (args, res.stderr))
            lines = res.stderr.splitlines()
            self.assertEqual(len(lines), 1, "%s: %r" % (args, res.stderr))
            self.assertTrue(lines[0].startswith("codex adapter: "), "%s: %r" % (args, res.stderr))
            self.assertFalse(os.path.exists(self.got_path), "%s: codex ran" % (args,))

    # ---------------------------------------------------------------- item 2

    def test_2_program_is_the_first_codex_on_path_besides_the_adapter(self):
        self.need_adapter()
        adapters = os.path.dirname(self.ADAPTER)
        link, noexec, folder = (os.path.join(self.tmp, n) for n in ("linkbin", "noexec", "dirbin"))
        for d in (link, noexec, folder):
            os.makedirs(d)
        os.symlink(self.ADAPTER, os.path.join(link, "codex"))
        with open(os.path.join(noexec, "codex"), "w") as fh:
            fh.write("#!/bin/sh\nexit 96\n")
        os.chmod(os.path.join(noexec, "codex"), 0o644)
        os.makedirs(os.path.join(folder, "codex"))
        res = self.adapter("--account", "codex/a1", "exec", "-q",
                           env=dict(self.env, PATH=self.path(adapters, link, noexec, folder)))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.got()["argv"], ["exec", "-q"])

    def test_2_no_codex_on_path_exits_127(self):
        self.need_adapter()
        res = self.adapter("--account", "codex/a1", "exec", "-", env=dict(self.env, PATH=self.py))
        self.assertEqual(res.returncode, 127, res.stderr)
        self.assertEqual(res.stderr.splitlines(), ["codex adapter: no codex program on PATH (besides this adapter)"])
        self.assertFalse(os.path.exists(self.got_path))

    # ---------------------------------------------------------------- item 3

    def parent(self, **extra):
        env = dict(self.env, PATH=self.path(), HOME=self.fakehome, CODEX_HOME="/elsewhere",
                   CLAUDE_CONFIG_DIR="/elsewhere-claude",
                   DEVLOOP_RESULT=os.path.join(self.tmp, "res.json"), OTHER_VAR_T186="kept", **extra)
        env.update({n: "parent" for n in self.CRED})
        return env

    def expected_env(self, parent, remove, add):
        want = {k: v for k, v in parent.items() if k not in remove}
        want["HOME"] = self.pw_home()
        if "GIT_CONFIG_GLOBAL" not in parent:
            gc = os.path.join(self.pw_home(), ".gitconfig")
            if os.path.exists(gc):
                want["GIT_CONFIG_GLOBAL"] = gc
        want.update(add)
        return want

    def same_env(self, got, want, what):
        got = {k: v for k, v in got.items() if k != "LC_CTYPE"}     # PEP 538 coercion of the interpreter
        want = {k: v for k, v in want.items() if k != "LC_CTYPE"}
        extra = sorted(set(got) - set(want))
        missing = sorted(set(want) - set(got))
        changed = sorted(k for k in set(got) & set(want) if got[k] != want[k])
        self.assertEqual((extra, missing, changed), ([], [], []),
                         "%s: codex's environment differs (extra, missing, changed names)" % what)

    def test_3_login_account_environment(self):
        self.need_adapter()
        home = os.path.join(self.reg, "codex", "a1")
        for drop_gc in (False, True):
            parent = self.parent()
            if drop_gc:
                parent.pop("GIT_CONFIG_GLOBAL", None)
            else:
                self.assertIn("GIT_CONFIG_GLOBAL", parent, "the harness sets GIT_CONFIG_GLOBAL")
            self.clear()
            res = self.adapter("--account", "codex/a1", "exec", "-", env=parent)
            self.assertEqual(res.returncode, 0, res.stderr)
            env = self.got()["env"]
            self.assertEqual(env.get("CODEX_HOME"), home)
            self.assertEqual([n for n in self.CRED if n in env], [])
            self.assertEqual(env.get("HOME"), self.pw_home())
            self.same_env(env, self.expected_env(parent, set(self.CRED) | {"CODEX_HOME"}, {"CODEX_HOME": home}),
                          "login, GIT_CONFIG_GLOBAL %s" % ("unset" if drop_gc else "set"))

    def test_3_api_key_account_environment(self):
        self.need_adapter()
        home = os.path.join(self.reg, "codex", "k1")
        parent = self.parent()
        res = self.adapter("--account", "codex/k1", "exec", "-", env=parent)
        self.assertEqual(res.returncode, 0, res.stderr)
        env = self.got()["env"]
        self.assertEqual(env.get("CODEX_API_KEY"), self.SECRET)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertEqual(env.get("CODEX_HOME"), home)
        self.assertEqual([n for n in self.CRED if n in env and n != "CODEX_API_KEY"], [])
        self.same_env(env, self.expected_env(parent, set(self.CRED) | {"CODEX_HOME"},
                                             {"CODEX_HOME": home, "CODEX_API_KEY": self.SECRET}), "api_key")
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)
        # key_env
        self.account("codex", "k1", {"cli": "codex", "kind": "api_key", "priority": 2, "key_env": "OPENAI_API_KEY"})
        parent = self.parent()
        parent.pop("GIT_CONFIG_GLOBAL", None)
        self.clear()
        res = self.adapter("--account", "codex/k1", "exec", "-", env=parent)
        self.assertEqual(res.returncode, 0, res.stderr)
        env = self.got()["env"]
        self.assertEqual(env.get("OPENAI_API_KEY"), self.SECRET)
        self.assertNotIn("CODEX_API_KEY", env)
        self.assertEqual(env.get("CODEX_HOME"), home)
        self.same_env(env, self.expected_env(parent, set(self.CRED) | {"CODEX_HOME"},
                                             {"CODEX_HOME": home, "OPENAI_API_KEY": self.SECRET}),
                      "api_key with key_env")
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)

    # ---------------------------------------------------------------- item 4

    def test_4_refusals(self):
        self.need_adapter()
        accounts = self.acc()
        from core import agents
        # positive control on the same registry: k1 runs
        res = self.adapter("--account", "codex/k1", "exec", "-")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.clear()
        os.chmod(os.path.join(self.k1, "key"), 0o644)
        with self.assertRaises(accounts.KeyProblem) as cm:
            accounts.read_key({"id": "codex/k1", "cli": "codex", "kind": "api_key", "dir": self.k1, "key_env": None})
        cases = [("codex/none", "no account folder %s; add it with actl accounts add codex none --kind login|api_key"
                  % os.path.join(self.reg, "codex", "none")),
                 ("codex/k1", str(cm.exception))]
        for ident, problem in cases:
            self.clear()
            res = self.adapter("--account", ident, "exec", "-")
            line = "%s is not logged in: %s; then run `actl tickets login-ok %s`" % (ident, problem, ident)
            self.assertEqual(res.returncode, 1, "%s: %s" % (ident, res.stderr))
            self.assertEqual(res.stdout, line + "\n", ident)
            self.assertFalse(os.path.exists(self.got_path), "%s: codex ran" % ident)
            self.assertNotIn(self.SECRET, res.stdout + res.stderr, ident)
            log = os.path.join(self.tmp, "refusal-%s.log" % ident.replace("/", "-"))
            with open(log, "w") as fh:
                fh.write(res.stdout)
            self.assertTrue(agents._says_login(log, 1), "%s: devloop does not read it as a login failure" % ident)

    # ---------------------------------------------------------------- item 5

    def test_5_with_effort_on_adapter_commands(self):
        accounts = self.acc()
        self.assertTrue(hasattr(accounts, "adapters_dir"), "accounts.adapters_dir does not exist")
        from core import agents
        ad = os.path.join(accounts.adapters_dir(), "codex")
        cl = os.path.join(accounts.adapters_dir(), "claude")
        other = os.path.join(self.tmp, "bin", "codex")
        for argv, want in (
                ([ad, "--account", "codex/a1", "exec", "-"], [ad, "--account", "codex/a1", "exec", "-", "--effort", "low"]),
                ([ad, "--account", "codex/a1", "exec", "-", "--effort", "high"],
                 [ad, "--account", "codex/a1", "exec", "-", "--effort", "low"]),
                ([cl, "--account", "claude/a1", "-p"], [cl, "--account", "claude/a1", "-p", "--effort", "low"]),
                (["claude", "-p"], ["claude", "-p", "--effort", "low"]),
                (["codex", "exec", "-"], ["codex", "exec", "-"]),
                ([other, "--account", "codex/a1", "exec", "-"], [other, "--account", "codex/a1", "exec", "-"]),
                ([ad, "exec", "-"], [ad, "exec", "-"]),
                (["/bin/sh", "-c", "true"], ["/bin/sh", "-c", "true"])):
            self.assertEqual(agents.with_effort(argv, "low"), want, argv)

    # ---------------------------------------------------------------- item 6

    def test_6_through_devloop(self):
        self.need_adapter()
        from core import agents
        from core.config import Config
        os.environ["PATH"] = self.path()
        os.environ["HOME"] = self.fakehome
        chain = [[self.ADAPTER, "--account", "codex/a1", "exec", "--json", "--model", "gpt-x", "-"]]
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=chain, worker_simple=chain))
        try:
            hand = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run6"), 30,
                                effort="high").finish()
        except osx.OSFailure as exc:
            self.fail(str(exc))
        row = self.got()
        self.assertEqual(row["argv"], ["exec", "-c", 'model_reasoning_effort="high"', "--json", "--model", "gpt-x", "-"])
        with open(self.stdin_path) as fh:
            self.assertEqual(fh.read(), "go")
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertIsInstance(hand.cost, dict)
        got = {k: hand.cost.get(k) for k in ("model", "effort", "input_tokens", "cache_read_tokens", "output_tokens",
                                             "session_id")}
        self.assertEqual(got, {"model": "gpt-x", "effort": "high", "input_tokens": 400, "cache_read_tokens": 600,
                               "output_tokens": 50, "session_id": "t-1"}, hand.cost)

# ---- codex adapter: unit tests ----

class CodexAdapterUnits(unittest.TestCase):
    def load(self):
        import importlib.machinery
        path = os.path.join(LOOP, "adapters", "codex")
        loader = importlib.machinery.SourceFileLoader("codex_adapter_unit", path)
        spec = importlib.util.spec_from_loader("codex_adapter_unit", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_effort_after_exec(self):
        mod = self.load()
        got = mod.with_reasoning(["exec", "--json", "-", "--effort", "max"])
        self.assertEqual(got, ["exec", "-c", 'model_reasoning_effort="xhigh"', "--json", "-"])

    def test_last_effort_wins_and_no_exec(self):
        mod = self.load()
        got = mod.with_reasoning(["--effort", "low", "x", "--effort", "high"])
        self.assertEqual(got, ["-c", 'model_reasoning_effort="high"', "x"])

    def test_no_effort_unchanged(self):
        self.assertEqual(self.load().with_reasoning(["exec", "-"]), ["exec", "-"])

    def test_effort_without_value_passed_on(self):
        self.assertEqual(self.load().with_reasoning(["exec", "--effort"]), ["exec", "--effort"])

    def test_key_env(self):
        from core import accounts
        self.assertEqual(accounts.KEY_ENV["codex"], "CODEX_API_KEY")


# ---- agy adapter: acceptance ----

class T187Acceptance(LoopCase):
    """#187: devloop/adapters/agy --account agy/<name> [own options] <agy arguments> runs the agy CLI
    found on PATH with the account's folder as HOME and the prompt as its -p argument, and restates
    agy's usage and errors as codex events. Expected values come from acceptance items 1-7."""

    ADAPTER = os.path.join(LOOP, "adapters", "agy")
    SECRET = "sk-fixture-SECRET-1"
    CRED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
            "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
    SETTINGS = '{"enableTerminalSandbox": false}'
    OK = {"status": "SUCCESS", "conversation_id": "c-1",
          "usage": {"input_tokens": 100, "cache_read_tokens": 900, "output_tokens": 50}}
    QUOTA = "RESOURCE_EXHAUSTED: You have exhausted your capacity on this model. Resets in 2h14m."
    LOGIN = "Authentication required · Sign in again to continue"
    CREDIT = "Credit balance is too low"

    FAKE = r'''
import json, os, sys
tmp = %r
data = sys.stdin.read()
with open(os.path.join(tmp, "agy-got.jsonl"), "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "stdin": data, "cwd": os.getcwd()}) + "\n")
mode = os.environ.get("FAKE_AGY", "ok")
lines = {"quota": %r, "login": %r, "credit": %r}
if mode == "ok":
    res = os.environ.get("DEVLOOP_RESULT")
    if res:
        with open(res, "w") as fh:
            json.dump({"kind": "done"}, fh)
    print(json.dumps(%r))
    sys.exit(0)
if mode in lines:
    sys.stderr.write(lines[mode] + "\n")
    sys.exit(1)
if mode == "error":
    print(json.dumps({"status": "ERROR"}))
    sys.exit(0)
if mode == "custom":
    with open(os.environ["FAKE_AGY_OUT"]) as fh:
        sys.stdout.write(fh.read())
    with open(os.environ["FAKE_AGY_ERR"]) as fh:
        sys.stderr.write(fh.read())
    sys.exit(int(os.environ["FAKE_AGY_RC"]))
sys.exit(97)
'''

    CHROME = r'''
import json, os, sys
with open(os.path.join(%r, "chrome-got.json"), "w") as fh:
    json.dump(sys.argv[1:], fh)
'''

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        for n in ("FAKE_AGY", "CHROME_BIN"):
            self.env.pop(n, None)
            os.environ.pop(n, None)
        self.reg = os.path.join(self.tmp, "reg")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        self.a1 = self.account("agy", "a1", {"cli": "agy", "kind": "login", "priority": 1})
        self.k1 = self.account("agy", "k1", {"cli": "agy", "kind": "api_key", "priority": 2})
        self.key(self.k1, self.SECRET + "\n", 0o600)
        self.fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.fakebin)
        fake = os.path.join(self.fakebin, "agy")
        with open(fake, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.FAKE % (self.tmp, self.QUOTA, self.LOGIN, self.CREDIT, self.OK))
        os.chmod(fake, 0o755)
        chrome_dir = os.path.join(self.tmp, "chrome dir")     # a space: the shim must quote the path
        os.makedirs(chrome_dir)
        self.chrome = os.path.join(chrome_dir, "fakechrome")
        with open(self.chrome, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.CHROME % self.tmp)
        os.chmod(self.chrome, 0o755)
        self.got_path = os.path.join(self.tmp, "agy-got.jsonl")
        self.fakehome = os.path.join(self.tmp, "fakehome")
        os.makedirs(self.fakehome)
        self.run_dir = os.path.join(self.tmp, "runs", "r1")
        os.makedirs(self.run_dir)
        self.cwd = os.path.join(self.tmp, "cwd")
        os.makedirs(self.cwd)
        self.py = os.path.join(self.tmp, "py")
        os.makedirs(self.py)
        os.symlink(sys.executable, os.path.join(self.py, "python3"))

    # ---------------------------------------------------------------- helpers

    def account(self, cli, name, data):
        d = os.path.join(self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "account.json"), "w") as fh:
            json.dump(data, fh)
        return d

    def key(self, d, text, mode):
        p = os.path.join(d, "key")
        with open(p, "w") as fh:
            fh.write(text)
        os.chmod(p, mode)
        return p

    def acc(self):
        self.assertIsNotNone(importlib.util.find_spec("core.accounts"), "devloop/core/accounts.py is missing")
        from core import accounts
        return accounts

    def need_adapter(self):
        self.assertTrue(os.path.isfile(self.ADAPTER), "devloop/adapters/agy is missing")

    def pw_home(self):
        return pwd.getpwuid(os.getuid()).pw_dir

    def path(self, *first):
        return os.pathsep.join(list(first) + [self.fakebin, self.env["PATH"]])

    def base_env(self, **extra):
        return dict(self.env, PATH=self.path(), DEVLOOP_RUN_DIR=self.run_dir, **extra)

    def adapter(self, *args, env=None, inp="the prompt"):
        self.need_adapter()
        try:
            return subprocess.run([self.ADAPTER] + list(args), input=inp, cwd=self.cwd,
                                  env=env if env is not None else self.base_env(),
                                  capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("the adapter %s timed out" % (args,))

    def got(self):
        self.assertTrue(os.path.exists(self.got_path), "the fake agy did not run")
        with open(self.got_path) as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(rows), 1, "the fake agy ran %d times" % len(rows))
        return rows[0]

    def clear(self):
        if os.path.exists(self.got_path):
            os.unlink(self.got_path)

    def agy_argv(self, model, others, add_dir=True, prompt="the prompt"):
        return ((["--model", model] if model is not None else [])
                + ["--dangerously-skip-permissions", "--settings", self.SETTINGS]
                + (["--add-dir", self.run_dir] if add_dir else [])
                + list(others) + ["--output-format", "json", "-p", prompt])

    def custom(self, out, err, rc):
        o, e = os.path.join(self.tmp, "fake-out.txt"), os.path.join(self.tmp, "fake-err.txt")
        with open(o, "w") as fh:
            fh.write(out)
        with open(e, "w") as fh:
            fh.write(err)
        return self.base_env(FAKE_AGY="custom", FAKE_AGY_OUT=o, FAKE_AGY_ERR=e, FAKE_AGY_RC=str(rc))

    def expect_out(self, res, out_lines, err_lines, thread, usage, error, rc):
        """Item 3: agy's stdout lines prefixed 'agy-out| ' and its stderr lines 'agy-err| ' (each
        stream in order; the two may interleave), then thread.started, turn.completed (usage not
        None) and error (error not None); the exit code rc."""
        self.assertEqual(res.returncode, rc, res.stdout + res.stderr)
        lines = res.stdout.split("\n")
        self.assertEqual(lines[-1], "", "stdout does not end with a newline: %r" % res.stdout)
        lines = lines[:-1]
        n = len(out_lines) + len(err_lines)
        self.assertEqual([l for l in lines[:n] if l.startswith("agy-out| ")],
                         ["agy-out| " + s for s in out_lines], res.stdout)
        self.assertEqual([l for l in lines[:n] if l.startswith("agy-err| ")],
                         ["agy-err| " + s for s in err_lines], res.stdout)
        events = []
        for line in lines[n:]:
            try:
                events.append(json.loads(line))
            except ValueError:
                self.fail("not a JSON event line: %r (stdout %r)" % (line, res.stdout))
        want = [{"type": "thread.started", "thread_id": thread}]
        if usage is not None:
            want.append({"type": "turn.completed", "usage": {"input_tokens": usage[0] + usage[1],
                                                             "cached_input_tokens": usage[1],
                                                             "output_tokens": usage[2]}})
        if error is not None:
            want.append({"type": "error", "message": error})
        self.assertEqual(events, want, res.stdout)

    # ---------------------------------------------------------------- item 1

    def test_1_interface_file(self):
        self.need_adapter()
        with open(self.ADAPTER) as fh:
            self.assertEqual(fh.readline().rstrip("\n"), "#!/usr/bin/env python3")
        mode = git(HOME, "ls-files", "-s", "devloop/adapters/agy")
        self.assertTrue(mode.startswith("100755 "), "git mode of devloop/adapters/agy: %r" % mode)

    def test_1_agy_argv_stdin_and_cwd(self):
        self.need_adapter()
        cases = [
            # the item's examples
            (["--model", "claude-x", "--effort", "max", "--max-effort", "high"], "claude-x-high", []),
            (["--model", "gem-x", "--effort", "medium", "--max-effort", "xhigh"], "gem-x-medium", []),
            (["--model", "gem-x", "--effort", "high"], "gem-x", []),
            ([], None, []),
            # own options anywhere, the other arguments in order
            (["--x1", "--max-effort", "low", "a b", "--model", "m", "--y", "--effort", "xhigh", "z"],
             "m-low", ["--x1", "a b", "--y", "z"]),
            (["p", "--max-effort", "high", "q", "--model", "m"], "m", ["p", "q"]),
            (["--effort", "low", "--model", "m", "-v"], "m", ["-v"]),
            (["--chrome-shim", self.chrome, "--foo", "bar"], None, ["--foo", "bar"]),
        ]
        for e in ("low", "medium", "high", "xhigh", "max"):
            for t in ("low", "medium", "high", "xhigh", "max"):
                first = min(e, t, key=("low", "medium", "high", "xhigh", "max").index)
                cases.append((["--effort", e, "--model", "g", "--max-effort", t], "g-" + first, []))
        for args, model, others in cases:
            self.clear()
            res = self.adapter("--account", "agy/a1", *args)
            self.assertEqual(res.returncode, 0, "%s: %s %s" % (args, res.stdout, res.stderr))
            row = self.got()
            self.assertEqual(row["argv"], self.agy_argv(model, others), args)
            self.assertEqual(row["stdin"], "", "%s: agy's stdin is not empty" % (args,))
            self.assertEqual(os.path.realpath(row["cwd"]), os.path.realpath(self.cwd), args)

    def test_1_no_add_dir_without_run_dir(self):
        self.need_adapter()
        for value in (None, ""):
            env = self.base_env()
            if value is None:
                env.pop("DEVLOOP_RUN_DIR")
            else:
                env["DEVLOOP_RUN_DIR"] = value
            self.clear()
            res = self.adapter("--account", "agy/a1", "--model", "m", "-q", env=env, inp="multi\nline prompt\n")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(self.got()["argv"], self.agy_argv("m", ["-q"], add_dir=False,
                                                               prompt="multi\nline prompt\n"), repr(value))

    def test_1_bad_arguments_exit_2(self):
        self.need_adapter()
        # positive control on the same setup
        res = self.adapter("--account", "agy/a1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for args in ([], ["--account"], ["-q"], ["-q", "--account", "agy/a1"], ["--acount", "agy/a1"],
                     ["--account", "claude/a1"], ["--account", "codex/a1", "-q"], ["--account", "a1"],
                     ["--account", "agy/"]):
            self.clear()
            res = self.adapter(*args)
            self.assertEqual(res.returncode, 2, "%s: %s" % (args, res.stderr))
            lines = res.stderr.splitlines()
            self.assertEqual(len(lines), 1, "%s: %r" % (args, res.stderr))
            self.assertTrue(lines[0].startswith("agy adapter: "), "%s: %r" % (args, res.stderr))
            self.assertFalse(os.path.exists(self.got_path), "%s: agy ran" % (args,))

    def test_1_program_is_the_first_agy_on_path_besides_the_adapter(self):
        self.need_adapter()
        adapters = os.path.dirname(self.ADAPTER)
        link, noexec, folder = (os.path.join(self.tmp, n) for n in ("linkbin", "noexec", "dirbin"))
        for d in (link, noexec, folder):
            os.makedirs(d)
        os.symlink(self.ADAPTER, os.path.join(link, "agy"))
        with open(os.path.join(noexec, "agy"), "w") as fh:
            fh.write("#!/bin/sh\nexit 96\n")
        os.chmod(os.path.join(noexec, "agy"), 0o644)
        os.makedirs(os.path.join(folder, "agy"))
        res = self.adapter("--account", "agy/a1", "-q",
                           env=dict(self.base_env(), PATH=self.path(adapters, link, noexec, folder)))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.got()["argv"], self.agy_argv(None, ["-q"]))

    def test_1_no_agy_on_path_exits_127(self):
        self.need_adapter()
        res = self.adapter("--account", "agy/a1", "-q", env=dict(self.base_env(), PATH=self.py))
        self.assertEqual(res.returncode, 127, res.stdout + res.stderr)
        self.assertEqual(res.stderr.splitlines(), ["agy adapter: no agy program on PATH (besides this adapter)"])
        self.assertFalse(os.path.exists(self.got_path))

    def test_1_start_failure_exits_1(self):
        self.need_adapter()
        bad = os.path.join(self.tmp, "badbin")
        os.makedirs(bad)
        prog = os.path.join(bad, "agy")
        with open(prog, "w") as fh:
            fh.write("#!%s\n" % os.path.join(self.tmp, "no-such-interpreter"))
        os.chmod(prog, 0o755)
        res = self.adapter("--account", "agy/a1", "-q", env=dict(self.base_env(), PATH=self.path(bad)))
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        lines = res.stderr.splitlines()
        self.assertEqual(len(lines), 1, res.stderr)
        self.assertTrue(lines[0].startswith("agy adapter: cannot start %s: " % prog), res.stderr)
        self.assertGreater(len(lines[0]), len("agy adapter: cannot start %s: " % prog), "no error text")

    # ---------------------------------------------------------------- item 2

    def parent(self, **extra):
        env = self.base_env(HOME=self.fakehome, CHROME_BIN="/parent/chrome",
                            DEVLOOP_RESULT=os.path.join(self.tmp, "res.json"), OTHER_VAR_T187="kept", **extra)
        env.update({n: "parent" for n in self.CRED})
        return env

    def expected_env(self, parent, remove, add):
        want = {k: v for k, v in parent.items() if k not in remove}
        if "GIT_CONFIG_GLOBAL" not in parent:
            gc = os.path.join(self.pw_home(), ".gitconfig")
            if os.path.exists(gc):
                want["GIT_CONFIG_GLOBAL"] = gc
        want.update(add)
        return want

    def same_env(self, got, want, what):
        got = {k: v for k, v in got.items() if k != "LC_CTYPE"}     # PEP 538 coercion of the interpreter
        want = {k: v for k, v in want.items() if k != "LC_CTYPE"}
        extra = sorted(set(got) - set(want))
        missing = sorted(set(want) - set(got))
        changed = sorted(k for k in set(got) & set(want) if got[k] != want[k])
        self.assertEqual((extra, missing, changed), ([], [], []),
                         "%s: agy's environment differs (extra, missing, changed names)" % what)

    def test_2_login_account_environment(self):
        self.need_adapter()
        for drop_gc in (False, True):
            parent = self.parent()
            if drop_gc:
                parent.pop("GIT_CONFIG_GLOBAL", None)
            else:
                self.assertIn("GIT_CONFIG_GLOBAL", parent, "the harness sets GIT_CONFIG_GLOBAL")
            self.clear()
            res = self.adapter("--account", "agy/a1", "-q", env=parent)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            env = self.got()["env"]
            self.assertEqual(env.get("HOME"), self.a1)
            self.assertEqual(env.get("CHROME_BIN"), "/parent/chrome")
            self.assertEqual([n for n in self.CRED if n in env], [])
            self.same_env(env, self.expected_env(parent, set(self.CRED), {"HOME": self.a1}),
                          "login, GIT_CONFIG_GLOBAL %s" % ("unset" if drop_gc else "set"))

    def test_2_api_key_account_environment(self):
        self.need_adapter()
        parent = self.parent()
        res = self.adapter("--account", "agy/k1", "-q", env=parent)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        env = self.got()["env"]
        self.assertEqual(env.get("GEMINI_API_KEY"), self.SECRET)
        self.assertEqual(env.get("HOME"), self.k1)
        self.same_env(env, self.expected_env(parent, set(self.CRED),
                                             {"HOME": self.k1, "GEMINI_API_KEY": self.SECRET}), "api_key")
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)
        # key_env
        self.account("agy", "k1", {"cli": "agy", "kind": "api_key", "priority": 2, "key_env": "MY_KEY_VAR"})
        parent = self.parent(MY_KEY_VAR="parent")
        parent.pop("GIT_CONFIG_GLOBAL", None)
        self.clear()
        res = self.adapter("--account", "agy/k1", "-q", env=parent)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        env = self.got()["env"]
        self.assertEqual(env.get("MY_KEY_VAR"), self.SECRET)
        self.assertEqual([n for n in self.CRED if n in env], [])
        self.same_env(env, self.expected_env(parent, set(self.CRED) | {"MY_KEY_VAR"},
                                             {"HOME": self.k1, "MY_KEY_VAR": self.SECRET}), "api_key with key_env")
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)

    def test_2_chrome_shim(self):
        self.need_adapter()
        shim = os.path.join(self.a1, ".keepdag-chrome-shim")
        # a stale shim is replaced
        with open(shim, "w") as fh:
            fh.write("#!/bin/sh\nexit 95\n")
        os.chmod(shim, 0o644)
        old_ino = os.stat(shim).st_ino
        parent = self.parent()
        res = self.adapter("--account", "agy/a1", "--chrome-shim", self.chrome, "-q", env=parent)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        env = self.got()["env"]
        self.assertEqual(env.get("CHROME_BIN"), shim)
        self.same_env(env, self.expected_env(parent, set(self.CRED), {"HOME": self.a1, "CHROME_BIN": shim}),
                      "with --chrome-shim")
        with open(shim) as fh:
            self.assertEqual(fh.read(), "#!/bin/sh\nexec " + shlex.quote(self.chrome) + ' --use-mock-keychain "$@"\n')
        st = os.stat(shim)
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o700)
        self.assertNotEqual(st.st_ino, old_ino, "the shim was rewritten in place, not replaced")
        try:
            run = subprocess.run([shim, "x"], capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            self.fail("the shim timed out")
        self.assertEqual(run.returncode, 0, run.stderr)
        with open(os.path.join(self.tmp, "chrome-got.json")) as fh:
            self.assertEqual(json.load(fh), ["--use-mock-keychain", "x"])
        # every run writes it again
        other = os.path.join(self.tmp, "other-chrome")
        self.clear()
        res = self.adapter("--account", "agy/a1", "-q", "--chrome-shim", other, env=parent)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.got()["argv"], self.agy_argv(None, ["-q"]))
        with open(shim) as fh:
            self.assertEqual(fh.read(), "#!/bin/sh\nexec " + shlex.quote(other) + ' --use-mock-keychain "$@"\n')

    # ---------------------------------------------------------------- item 3

    def test_3_success_output(self):
        res = self.adapter("--account", "agy/a1", "--model", "m")
        self.expect_out(res, [json.dumps(self.OK)], [], "c-1", (100, 900, 50), None, 0)

    def test_3_output_cases(self):
        self.need_adapter()
        first = {"status": "SUCCESS", "conversation_id": "c-a",
                 "usage": {"input_tokens": 1, "cache_read_tokens": 2, "output_tokens": 3}}
        last = {"conversation_id": "c-b", "usage": {"input_tokens": 10, "cache_read_tokens": "x", "output_tokens": 7}}
        pretty = json.dumps({"status": "SUCCESS", "conversation_id": "c-p",
                             "usage": {"input_tokens": 5, "cache_read_tokens": 6, "output_tokens": 7}}, indent=2)
        ok_line = json.dumps(self.OK)
        long_err = "E" * 3000 + "Z" * 2000
        cases = [
            # several objects: the last with a usage gives usage and conversation_id; SUCCESS in any object;
            # a non-integer count is 0; stdout and stderr lines each behind their own prefix
            ("plain\n[1]\n" + json.dumps(first) + "\n" + json.dumps(last) + "\n", "warn\n", 0,
             ["plain", "[1]", json.dumps(first), json.dumps(last)], ["warn"], "c-b", (10, 0, 7), None, 0),
            # the whole stdout as one object
            (pretty + "\n", "", 0, pretty.split("\n"), [], "c-p", (5, 6, 7), None, 0),
            # no usage: no turn.completed, thread_id null
            ('{"status": "SUCCESS"}\n', "", 0, ['{"status": "SUCCESS"}'], [], None, None, None, 0),
            # missing counts are 0
            (json.dumps({"status": "SUCCESS", "usage": {"output_tokens": 4}}) + "\n", "", 0,
             [json.dumps({"status": "SUCCESS", "usage": {"output_tokens": 4}})], [], None, (0, 0, 4), None, 0),
            # a non-zero exit with SUCCESS: failed, agy's exit code
            (ok_line + "\n", "boom\n", 3, [ok_line], ["boom"], "c-1", (100, 900, 50),
             "boom\n" + ok_line, 3),
            # exit 0 without SUCCESS: failed, exit 1
            (json.dumps({"status": "DONE", "usage": {"input_tokens": 1}}) + "\n", "", 0,
             [json.dumps({"status": "DONE", "usage": {"input_tokens": 1}})], [], None, (1, 0, 0),
             json.dumps({"status": "DONE", "usage": {"input_tokens": 1}}), 1),
            # the error message keeps the last 2000 characters of stderr
            ("", long_err + "\n", 1, [], [long_err], None, None, long_err[-2000:], 1),
        ]
        for out, err, rc, out_lines, err_lines, thread, usage, error, want_rc in cases:
            self.clear()
            res = self.adapter("--account", "agy/a1", env=self.custom(out, err, rc))
            with self.subTest(out=out[:60], err=err[:20], rc=rc):
                self.expect_out(res, out_lines, err_lines, thread, usage, error, want_rc)

    def test_3_a_prompt_over_the_argument_cap_is_refused_before_agy_starts(self):
        res = self.adapter("--account", "agy/a1", inp="x" * (120 * 1024 + 1))
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("over the 122880 agy can take", res.stderr)
        self.assertFalse(os.path.exists(self.got_path), "agy started")
        res = self.adapter("--account", "agy/a1", "--model", "m", inp="x" * (120 * 1024))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.got()["argv"][-1], "x" * (120 * 1024))

    # ---------------------------------------------------------------- item 4

    def test_4_cost_row_through_devloop(self):
        self.need_adapter()
        from core import agents
        from core.config import Config
        os.environ["PATH"] = self.path()
        os.environ["HOME"] = self.fakehome
        chain = [[self.ADAPTER, "--account", "agy/a1", "--model", "m-x"]]
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=chain, worker_simple=chain),
                    prices={"m-x": {"input": 1, "cached_input": 0.1, "output": 10}})
        try:
            hand = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, "run4"),
                                30).finish()
        except osx.OSFailure as exc:
            self.fail(str(exc))
        argv = self.got()["argv"]
        self.assertIn("-p", argv, argv)
        self.assertEqual(argv[argv.index("-p") + 1:], ["go"], argv)
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertIsInstance(hand.cost, dict)
        got = {k: hand.cost.get(k) for k in ("model", "input_tokens", "cache_read_tokens", "output_tokens",
                                             "session_id")}
        self.assertEqual(got, {"model": "m-x", "input_tokens": 100, "cache_read_tokens": 900, "output_tokens": 50,
                               "session_id": "c-1"}, hand.cost)
        usd = hand.cost.get("usd")
        self.assertIsNotNone(usd, hand.cost)
        self.assertAlmostEqual(usd, (100 * 1 + 900 * 0.1 + 50 * 10) / 1e6, delta=1e-9)

    # ---------------------------------------------------------------- item 5

    def log_of(self, mode, name):
        res = self.adapter("--account", "agy/a1", "--model", "m", env=self.base_env(FAKE_AGY=mode))
        log = os.path.join(self.tmp, name)
        with open(log, "w") as fh:
            fh.write(res.stdout)
        return res, log

    def test_5_quota(self):
        self.need_adapter()
        from core import agents
        res, log = self.log_of("quota", "agy-quota.log")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        text = agents.cli_error(log)[0]
        self.assertIn(self.QUOTA, text)
        self.assertTrue(agents._says_quota(log), text)
        at = 1800000000
        self.assertEqual(agents.quota_reset(text, at), at + 2 * 3600 + 14 * 60)

    def test_5_login(self):
        self.need_adapter()
        from core import agents
        res, log = self.log_of("login", "agy-login.log")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn(self.LOGIN, agents.cli_error(log)[0])
        self.assertTrue(agents._says_login(log, 1))

    def test_5_credit(self):
        self.need_adapter()
        from core import agents
        res, log = self.log_of("credit", "agy-credit.log")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        low = agents.cli_error(log)[0].lower()
        self.assertTrue(any(s in low for s in agents.CREDIT_SIGNS), low)

    def test_5_status_error(self):
        self.need_adapter()
        res, log = self.log_of("error", "agy-error.log")
        self.expect_out(res, ['{"status": "ERROR"}'], [], None, None, '{"status": "ERROR"}', 1)

    # ---------------------------------------------------------------- item 6

    def test_6_refusals(self):
        self.need_adapter()
        accounts = self.acc()
        from core import agents
        # positive control on the same registry: k1 runs
        res = self.adapter("--account", "agy/k1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn(self.SECRET, res.stdout + res.stderr)
        self.clear()
        off = self.account("agy", "off", {"cli": "agy", "kind": "login", "priority": 3, "enabled": False})
        k2 = self.account("agy", "k2", {"cli": "agy", "kind": "api_key", "priority": 4})
        self.key(k2, "", 0o600)
        bad = self.account("agy", "bad", {"cli": "agy", "kind": "weird"})
        problems = {a["id"]: a["problem"] for a in accounts.load_all(self.reg)}
        self.assertTrue(problems.get("agy/bad"), "load_all finds no problem with agy/bad")
        self.assertIn(bad, problems["agy/bad"])

        def key_problem(d):
            with self.assertRaises(accounts.KeyProblem) as cm:
                accounts.read_key({"id": "x", "cli": "agy", "kind": "api_key", "dir": d, "key_env": None})
            return str(cm.exception)

        cases = [("agy/none", "no account folder %s; add it with actl accounts add agy none --kind login|api_key"
                  % os.path.join(self.reg, "agy", "none")),
                 ("agy/bad", problems["agy/bad"]),
                 ("agy/off", '%s has "enabled": false' % os.path.join(off, "account.json")),
                 ("agy/k2", key_problem(k2))]
        for ident, problem in cases + [("agy/k1", None)]:
            if ident == "agy/k1":
                os.chmod(os.path.join(self.k1, "key"), 0o644)
                problem = key_problem(self.k1)
            self.clear()
            res = self.adapter("--account", ident, "--model", "m")
            line = "%s is not logged in: %s; then run `actl tickets login-ok %s`" % (ident, problem, ident)
            self.assertEqual(res.returncode, 1, "%s: %s" % (ident, res.stderr))
            self.assertEqual(res.stdout, line + "\n", ident)
            self.assertFalse(os.path.exists(self.got_path), "%s: agy ran" % ident)
            self.assertNotIn(self.SECRET, res.stdout + res.stderr, ident)
            log = os.path.join(self.tmp, "refusal-%s.log" % ident.replace("/", "-"))
            with open(log, "w") as fh:
                fh.write(res.stdout)
            self.assertTrue(agents._says_login(log, 1), "%s: devloop does not read it as a login failure" % ident)

# ---- agy adapter: unit tests ----

class AgyAdapterUnits(unittest.TestCase):
    """devloop/adapters/agy: option parsing, the model id, the restated events, one real run."""

    def load(self):
        import importlib.machinery
        path = os.path.join(LOOP, "adapters", "agy")
        loader = importlib.machinery.SourceFileLoader("agy_adapter_unit", path)
        spec = importlib.util.spec_from_loader("agy_adapter_unit", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_own_options_anywhere(self):
        mod = self.load()
        own, other = mod.split_options(["x", "--max-effort", "high", "y", "--model", "m", "--chrome-shim", "/c",
                                        "--effort", "low", "z"])
        self.assertEqual(own, {"--max-effort": "high", "--model": "m", "--chrome-shim": "/c", "--effort": "low"})
        self.assertEqual(other, ["x", "y", "z"])

    def test_bad_options(self):
        mod = self.load()
        for rest in (["--model"], ["--effort", "huge"], ["--max-effort", "x"]):
            with self.assertRaises(mod.Usage, msg=rest):
                mod.split_options(rest)

    def test_model_id(self):
        mod = self.load()
        self.assertEqual(mod.model_id({"--model": "m", "--effort": "max", "--max-effort": "high"}), "m-high")
        self.assertEqual(mod.model_id({"--model": "m", "--effort": "low", "--max-effort": "xhigh"}), "m-low")
        self.assertEqual(mod.model_id({"--model": "m", "--max-effort": "xhigh"}), "m")
        self.assertIsNone(mod.model_id({"--effort": "low", "--max-effort": "xhigh"}))

    def test_args_without_run_dir_or_model(self):
        mod = self.load()
        self.assertEqual(mod.agy_args({}, ["a"], "p", ""), [
            "--dangerously-skip-permissions", "--settings", '{"enableTerminalSandbox": false}', "a",
            "--output-format", "json", "-p", "p"])

    def test_pretty_printed_stdout(self):
        mod = self.load()
        out = json.dumps({"status": "SUCCESS", "conversation_id": "c", "usage": {
            "input_tokens": 3, "cache_read_tokens": 4, "output_tokens": 5}}, indent=2)
        lines, code = mod.events(0, out, "")
        self.assertEqual(code, 0)
        self.assertEqual([json.loads(x) for x in lines], [
            {"type": "thread.started", "thread_id": "c"},
            {"type": "turn.completed", "usage": {"input_tokens": 7, "cached_input_tokens": 4, "output_tokens": 5}}])

    def test_no_usage_and_last_usage_wins(self):
        mod = self.load()
        lines, code = mod.events(0, '{"status": "SUCCESS"}\nnot json\n', "")
        self.assertEqual([json.loads(x) for x in lines], [{"type": "thread.started", "thread_id": None}])
        self.assertEqual(code, 0)
        out = '{"usage": {"input_tokens": 1}, "conversation_id": "a"}\n' \
              '{"status": "SUCCESS", "usage": {"output_tokens": 2}, "conversation_id": "b"}\n'
        lines, _ = mod.events(0, out, "")
        self.assertEqual(json.loads(lines[0])["thread_id"], "b")
        self.assertEqual(json.loads(lines[1])["usage"], {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 2})

    def test_counts_that_are_not_integers(self):
        mod = self.load()
        out = json.dumps({"status": "SUCCESS", "usage": {"input_tokens": "10", "cache_read_tokens": True,
                                                         "output_tokens": 2.5}})
        lines, _ = mod.events(0, out, "")
        self.assertEqual(json.loads(lines[1])["usage"], {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0})

    def test_non_zero_exit_with_success(self):
        mod = self.load()
        lines, code = mod.events(3, '{"status": "SUCCESS"}', "boom\n")
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(lines[-1]), {"type": "error", "message": 'boom\n{"status": "SUCCESS"}'})
        _, code = mod.events(0, '{"status": "ERROR"}', "")
        self.assertEqual(code, 1)

    def test_error_message_keeps_the_end_of_stderr_and_of_stdout(self):
        mod = self.load()
        lines, _ = mod.events(2, "", "x" * 5000 + "END\n")
        self.assertEqual(json.loads(lines[-1])["message"], ("x" * 5000 + "END")[-2000:])
        lines, _ = mod.events(2, "o" * 9000 + "OUT\n", "quota exceeded\n")
        self.assertEqual(json.loads(lines[-1])["message"], "quota exceeded\n" + ("o" * 9000 + "OUT")[-2000:])

    def test_key_env(self):
        from core import accounts
        self.assertEqual(accounts.KEY_ENV["agy"], "GEMINI_API_KEY")

    def test_run_with_api_key_and_shim(self):
        import tempfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        acct = os.path.join(tmp, "reg", "agy", "k1")
        os.makedirs(acct)
        with open(os.path.join(acct, "account.json"), "w") as fh:
            json.dump({"cli": "agy", "kind": "api_key", "key_env": "MY_KEY"}, fh)
        with open(os.path.join(acct, "key"), "w") as fh:
            fh.write("sk-fixture-SECRET-1\n")
        os.chmod(os.path.join(acct, "key"), 0o600)
        fakebin = os.path.join(tmp, "fakebin")
        os.makedirs(fakebin)
        got = os.path.join(tmp, "got.json")
        with open(os.path.join(fakebin, "agy"), "w") as fh:
            fh.write("#!%s\nimport json, os, sys\n"
                     "json.dump({'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'env': {k: os.environ.get(k) for k in "
                     "('HOME', 'CHROME_BIN', 'MY_KEY', 'GEMINI_API_KEY')}}, open(%r, 'w'))\n"
                     "print('{\"status\": \"SUCCESS\"}')\n" % (sys.executable, got))
        os.chmod(os.path.join(fakebin, "agy"), 0o755)
        env = {"PATH": fakebin + os.pathsep + os.environ.get("PATH", ""), "KEEPDAG_ACCOUNTS_DIR": os.path.join(tmp, "reg"),
               "GEMINI_API_KEY": "leak", "GIT_CONFIG_GLOBAL": os.devnull}
        res = subprocess.run([os.path.join(LOOP, "adapters", "agy"), "--account", "agy/k1", "--chrome-shim",
                              "/opt/c d/chrome", "--extra"], input="hi", capture_output=True, text=True, env=env,
                             timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.splitlines()[0], 'agy-out| {"status": "SUCCESS"}')
        with open(got) as fh:
            rec = json.load(fh)
        shim = os.path.join(acct, ".keepdag-chrome-shim")
        self.assertEqual(rec["env"], {"HOME": acct, "CHROME_BIN": shim, "MY_KEY": "sk-fixture-SECRET-1",
                                      "GEMINI_API_KEY": None})
        self.assertEqual(rec["argv"], ["--dangerously-skip-permissions", "--settings", '{"enableTerminalSandbox": false}',
                                       "--extra", "--output-format", "json", "-p", "hi"])
        self.assertEqual(rec["stdin"], "")
        self.assertEqual(stat.S_IMODE(os.stat(shim).st_mode), 0o700)
        with open(shim) as fh:
            self.assertEqual(fh.read(), "#!/bin/sh\nexec '/opt/c d/chrome' --use-mock-keychain \"$@\"\n")

    def test_unlocks_the_account_keychain_on_darwin(self):
        """#54: on darwin, before agy starts, `security unlock-keychain -p "" <account>/Library/Keychains/
        login.keychain-db` runs with HOME=<account>; not when that file is missing, not off darwin, and a
        failing or missing `security` does not stop agy."""
        import contextlib
        import io
        import shutil
        import tempfile
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        acct = os.path.join(tmp, "reg", "agy", "a1")
        os.makedirs(acct)
        with open(os.path.join(acct, "account.json"), "w") as fh:
            json.dump({"cli": "agy", "kind": "login"}, fh)
        with open(os.path.join(acct, "oauth.json"), "w") as fh:
            fh.write("{}")
        keychain = os.path.join(acct, "Library", "Keychains", "login.keychain-db")
        fakebin = os.path.join(tmp, "fakebin")
        os.makedirs(fakebin)
        sec_log, agy_log = os.path.join(tmp, "security.jsonl"), os.path.join(tmp, "agy.jsonl")
        record = ("#!%s\nimport json, os, sys\n"
                  "open(%r, 'a').write(json.dumps({'argv': sys.argv[1:], 'home': os.environ.get('HOME')}) + '\\n')\n")
        with open(os.path.join(fakebin, "agy"), "w") as fh:
            fh.write(record % (sys.executable, agy_log) + "print('{\"status\": \"SUCCESS\"}')\n")
        os.chmod(os.path.join(fakebin, "agy"), 0o755)

        def fake_security(rc):
            with open(os.path.join(fakebin, "security"), "w") as fh:
                fh.write(record % (sys.executable, sec_log) + "sys.stderr.write('security: boom\\n')\nsys.exit(%d)\n" % rc)
            os.chmod(os.path.join(fakebin, "security"), 0o755)

        def lines(path):
            if not os.path.exists(path):
                return []
            with open(path) as fh:
                out = [json.loads(x) for x in fh]
            os.unlink(path)
            return out

        mod = self.load()
        env = {"PATH": fakebin + os.pathsep + os.environ.get("PATH", ""), "KEEPDAG_ACCOUNTS_DIR": os.path.join(tmp, "reg"),
               "GIT_CONFIG_GLOBAL": os.devnull, "HOME": os.path.join(tmp, "parent-home")}

        def run(platform, path=None):
            out, err = io.StringIO(), io.StringIO()
            use = dict(env, PATH=path) if path else env
            with mock.patch.dict(os.environ, use, clear=True), mock.patch.object(mod.sys, "platform", platform), \
                    mock.patch.object(mod.sys, "stdin", io.StringIO("hi")), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = mod.main(["agy", "--account", "agy/a1"])
            ran = lines(agy_log)
            self.assertEqual(code, 0, out.getvalue() + err.getvalue())
            self.assertEqual(len(ran), 1, "agy ran once")
            self.assertEqual(ran[0]["home"], acct)
            self.assertNotIn("boom", out.getvalue() + err.getvalue(), "security's stderr is silenced")
            return lines(sec_log)

        fake_security(0)
        # no keychain file: security is not called
        self.assertEqual(run("darwin"), [])
        os.makedirs(os.path.dirname(keychain))
        with open(keychain, "w") as fh:
            fh.write("")
        want = [{"argv": ["unlock-keychain", "-p", "", keychain], "home": acct}]
        self.assertEqual(run("darwin"), want)
        # not on Linux
        self.assertEqual(run("linux"), [])
        # a failing security does not stop agy
        fake_security(51)
        self.assertEqual(run("darwin"), want)
        # no security program on PATH does not stop agy either
        os.unlink(os.path.join(fakebin, "security"))
        self.assertEqual(run("darwin", path=fakebin), [])


# ---- per-account parks: acceptance ----

class T188Acceptance(LoopCase):
    """#188: an adapter command's quota, needs_login and no_credit records, rows and pages use its
    account id. Expected values come from the ticket's acceptance items 1-6 and 8, not from the code."""

    ADAPTERS = os.path.join(LOOP, "adapters")
    FMT = "%Y-%m-%dT%H:%M:%SZ"
    SAYS = {"quota": "Claude AI usage limit reached, resets in 2h",
            "login": "Not logged in · Please run /login",
            "credit": "Credit balance is too low"}
    FAKE = r'''
import json, os, sys
tmp, says = %r, %r
conf = os.environ.get("CLAUDE_CONFIG_DIR", "")
with open(os.path.join(tmp, "ran.txt"), "a") as fh:
    fh.write(os.path.basename(conf) + "\n")
sys.stdin.read()
try:
    with open(os.path.join(conf, "behave")) as fh:
        mode = (fh.read().split() or ["done"])[0]
except OSError:
    mode = "done"
usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
if mode in says:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": says[mode],
                      "session_id": "s1", "total_cost_usd": 0, "usage": usage}))
    sys.exit(1)
with open(os.environ["DEVLOOP_RESULT"], "w") as fh:
    json.dump({"kind": "done"}, fh)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                  "session_id": "s1", "total_cost_usd": 0, "usage": usage}))
'''

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.cool = os.environ["KEEPDAG_COOLDOWN_FILE"]
        self.reg = os.path.join(self.tmp, "reg")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        for name in ("a1", "a2"):
            d = os.path.join(self.reg, "claude", name)
            os.makedirs(d)
            with open(os.path.join(d, "account.json"), "w") as fh:
                json.dump({"cli": "claude", "kind": "login", "priority": 1}, fh)
            with open(os.path.join(d, ".credentials.json"), "w") as fh:
                fh.write("{}")
        fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(fakebin)
        fake = os.path.join(fakebin, "claude")
        with open(fake, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.FAKE % (self.tmp, self.SAYS))
        os.chmod(fake, 0o755)
        self.env["PATH"] = fakebin + os.pathsep + self.env["PATH"]
        os.environ["PATH"] = self.env["PATH"]
        self.ran_path = os.path.join(self.tmp, "ran.txt")
        self.A1 = self.cmd("claude", "claude/a1", "-p", "--model", "m")
        self.A2 = self.cmd("claude", "claude/a2", "-p", "--model", "m")

    # ---------------------------------------------------------------- helpers

    def cmd(self, cli, ident, *rest):
        return [os.path.join(self.ADAPTERS, cli), "--account", ident] + list(rest)

    def behave(self, name, mode):
        with open(os.path.join(self.reg, "claude", name, "behave"), "w") as fh:
            fh.write(mode + "\n")

    def ran(self):
        try:
            with open(self.ran_path) as fh:
                return [line.strip() for line in fh if line.strip()]
        except FileNotFoundError:
            return []

    def cooldown(self):
        from core import cooldown
        return cooldown

    def write_records(self, commands):
        osx.write_json(self.cool, {"version": 1, "commands": commands})

    def rec(self, state, **extra):
        r = {"state": state, "since": time.strftime(self.FMT, time.gmtime()), "text": "x",
             "project": "other", "role": "worker"}
        r.update(extra)
        return r

    def later(self):
        return time.strftime(self.FMT, time.gmtime(time.time() + 3600))

    def chain(self, chain, **more):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=chain, worker_simple=chain), **more)

    def finish(self, run, on_quota=None):
        from core import agents
        from core.config import Config
        try:
            p = agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, run), 30,
                             on_quota=on_quota)
            self.addCleanup(p.stop)
            return p.finish()
        except osx.OSFailure as exc:
            self.fail(str(exc))

    def pages(self, kind, ref):
        return [r for r in self.snap().inbox.values() if r.get("kind") == kind and r.get("ref") == ref]

    def refs(self):
        return sorted((r.get("kind"), r.get("ref")) for r in self.snap().inbox.values())

    # ---------------------------------------------------------------- item 1

    def test_1_keys(self):
        cooldown = self.cooldown()
        self.assertEqual(cooldown.key(self.cmd("claude", "claude/a1", "-p", "--model", "opus")), "claude/a1 opus")
        self.assertEqual(cooldown.key(self.cmd("agy", "agy/b2")), "agy/b2")
        self.assertEqual(cooldown.key(self.cmd("claude", "claude/a1", "-p")), "claude/a1")
        other = os.path.join(self.tmp, "bin", "claude")
        self.assertEqual(cooldown.key([other, "-p", "--model", "opus"]), "claude opus")
        a1 = self.cmd("claude", "claude/a1", "-p")
        a1m = self.cmd("claude", "claude/a1", "-p", "--model", "opus")
        a2 = self.cmd("claude", "claude/a2", "-p")
        now = time.time()
        later = time.strftime(self.FMT, time.gmtime(now + 3600))
        # records under the CLI's old keys do not block an adapter command
        self.write_records({"claude": self.rec("needs_login"), "claude opus": self.rec("quota", until=later),
                            os.path.join(self.ADAPTERS, "claude") + " --account claude/a1 -p":
                                self.rec("no_credit", until=later)})
        self.assertIsNone(cooldown.blocking(a1, now), "a needs_login record under 'claude' blocks claude/a1")
        self.assertIsNone(cooldown.blocking(a1m, now), "old keys block claude/a1 --model opus")
        # but they still block other commands as today
        self.assertEqual((cooldown.blocking([other, "-p"], now) or {}).get("state"), "needs_login")
        self.write_records({"claude opus": self.rec("quota", until=later),
                            other + " -p": self.rec("no_credit", until=later)})
        self.assertEqual((cooldown.blocking([other, "-p"], now) or {}).get("state"), "no_credit")
        self.write_records({"claude opus": self.rec("quota", until=later)})
        self.assertEqual((cooldown.blocking([other, "--model", "opus"], now) or {}).get("state"), "quota")
        # records under the account id block that account only
        for k, state, extra in (("claude/a1", "needs_login", {}), ("claude/a1", "no_credit", {"until": later}),
                                ("claude/a1 opus", "quota", {"until": later})):
            self.write_records({k: self.rec(state, **extra)})
            argv = a1m if state == "quota" else a1
            self.assertEqual((cooldown.blocking(argv, now) or {}).get("state"), state, (k, state))
            self.assertIsNone(cooldown.blocking(a2, now), "%s under %s blocks claude/a2" % (state, k))
        # record_login / record_credit store under the id
        self.write_records({})
        cooldown.record_login(a1m, "t", "proj", "worker")
        self.assertEqual(sorted(cooldown.records()), ["claude/a1"])
        self.assertEqual(cooldown.records()["claude/a1"].get("state"), "needs_login")
        self.write_records({})
        cooldown.record_credit(a1m, "t", "proj", "worker", until=now + 60)
        self.assertEqual(sorted(cooldown.records()), ["claude/a1"])
        self.assertEqual(cooldown.records()["claude/a1"].get("state"), "no_credit")

    # ---------------------------------------------------------------- items 2, 3a

    def test_3a_quota_parks_only_its_account(self):
        self.chain([self.A1, self.A2])
        self.behave("a1", "quota")
        hand = self.finish("run-a")
        self.assertEqual(self.ran(), ["a1", "a2"], "the second account did not run after the first's quota")
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        recs = self.cooldown().records()
        self.assertIn("claude/a1 m", recs, "no quota record under 'claude/a1 m': %s" % sorted(recs))
        self.assertEqual(recs["claude/a1 m"].get("state"), "quota")
        self.assertNotIn("claude m", recs)
        self.assertEqual(hand.cost.get("command"), "claude/a2", hand.cost)
        self.assertEqual(hand.cost.get("fell_back_from"),
                         [{"command": "claude/a1", "model": "m", "outcome": "out of quota"}])
        until = recs["claude/a1 m"]["until"]
        os.unlink(self.ran_path)
        hand = self.finish("run-b")
        self.assertEqual(self.ran(), ["a2"], "the cooling account ran again")
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        self.assertEqual(hand.cost.get("command"), "claude/a2", hand.cost)
        self.assertEqual(hand.cost.get("fell_back_from"),
                         [{"command": "claude/a1", "model": "m", "outcome": "cooling", "until": until}])

    # ---------------------------------------------------------------- items 2, 3b

    def test_3b_login_parks_only_its_account(self):
        self.chain([self.A1, self.A2])
        self.behave("a1", "login")
        hand = self.finish("run-a")
        self.assertEqual(self.ran(), ["a1", "a2"], "the second account did not run after the first's login")
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        recs = self.cooldown().records()
        self.assertEqual((recs.get("claude/a1") or {}).get("state"), "needs_login", sorted(recs))
        self.assertNotIn("claude", recs)
        self.assertEqual(hand.cost.get("command"), "claude/a2", hand.cost)
        self.assertEqual(hand.cost.get("fell_back_from"),
                         [{"command": "claude/a1", "model": "m", "outcome": "needs login"}])
        got = self.pages("env", "login-claude/a1")
        self.assertEqual(len(got), 1, self.refs())
        self.assertEqual(got[0].get("text"),
                         "claude/a1 needs a new login\nNot logged in · Please run /login\ndevloop skips claude/a1 "
                         "in every project on this machine until you log in again and run "
                         "`actl tickets login-ok claude/a1`")
        self.chain([self.A1])
        hand = self.finish("run-b")
        self.assertEqual(self.ran(), ["a1", "a2"], "the parked account ran again")
        self.assertIsNone(hand.result)
        self.assertEqual((hand.cooling or {}).get("command"), "claude/a1", hand.cooling)
        self.assertEqual(hand.why, "every command of worker is parked: claude/a1 needs a new login")

    # ---------------------------------------------------------------- items 2, 3c

    def test_3c_credit_parks_only_its_account(self):
        self.chain([self.A1, self.A2])
        self.behave("a1", "credit")
        hand = self.finish("run-a")
        self.assertEqual(self.ran(), ["a1", "a2"], "the second account did not run after the first's credit")
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        recs = self.cooldown().records()
        self.assertEqual((recs.get("claude/a1") or {}).get("state"), "no_credit", sorted(recs))
        self.assertEqual(hand.cost.get("command"), "claude/a2", hand.cost)
        self.assertEqual(hand.cost.get("fell_back_from"),
                         [{"command": "claude/a1", "model": "m", "outcome": "no credit"}])
        got = self.pages("env", "credit-claude/a1")
        self.assertEqual(len(got), 1, self.refs())
        self.assertEqual(got[0].get("text"),
                         "claude/a1 has no credit\nCredit balance is too low\ndevloop skips exactly this command "
                         "(every chain start of every project on this machine) and tries it again after 6 hours; "
                         "add credit, then run `actl tickets login-ok claude/a1` to try it at once")

    # ---------------------------------------------------------------- item 2: wait text, live record

    def test_2_parked_wait_and_live_record_name_the_account(self):
        from core import inflight
        from core.config import Config
        self.chain([self.A1], quota_retry_seconds=600)
        self.write_records({"claude/a1": self.rec("needs_login")})
        seen = []

        def hook(phase, row=None, until=None, text=None):
            if phase == "wait":
                live = [r for _, r in inflight.records(Config(self.proj)) if r.get("role") == "worker"]
                seen.append({"text": text, "live": [r.get("command") for r in live], "ran": self.ran()})
                self.write_records({})      # the login is back: the wait ends
        hand = self.finish("run", on_quota=hook)
        self.assertEqual(len(seen), 1, "the parked account did not wait (ran: %s)" % self.ran())
        self.assertEqual(seen[0]["ran"], [], "the parked account ran before the wait")
        self.assertEqual(seen[0]["text"], "claude/a1 needs a new login (actl tickets login-ok claude/a1)")
        self.assertEqual(seen[0]["live"], ["claude/a1"])
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertEqual(hand.cost.get("command"), "claude/a1", hand.cost)

    # ---------------------------------------------------------------- item 4

    def test_4_page_file_of_a_ref_with_a_slash(self):
        from core.pool import Pool
        p = Pool(os.path.join(self.tmp, "pool4"), remote=None).init()
        name = p.report("env", "login-claude/a1", "x")
        self.assertTrue(name.endswith("-env-login-claude_a1"), name)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "pool4", "inbox", name + ".json")), name)
        inbox = p.snapshot().inbox
        self.assertIn(name, inbox)
        self.assertEqual(inbox[name].get("ref"), "login-claude/a1")

    # ---------------------------------------------------------------- item 5

    def login_ok(self, *args):
        try:
            return self.run_py("tickets.py", "login-ok", *args, timeout=60)
        except subprocess.TimeoutExpired:
            self.fail("tickets.py login-ok %s timed out" % (args,))

    def test_5_login_ok_takes_the_id_whole(self):
        self.write_records({"claude/a1": self.rec("needs_login"), "a1": self.rec("needs_login"),
                            "claude/a2": self.rec("no_credit", until=self.later(), page="claude/a2")})
        p1 = self.pool.report("env", "login-claude/a1", "x")
        p2 = self.pool.report("env", "credit-claude/a2", "y")
        res = self.login_ok("claude/a1")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "claude/a1: login marked ok")
        self.assertEqual(sorted(self.cooldown().records()), ["a1", "claude/a2"])
        inbox = self.snap().inbox
        self.assertIn(p1, inbox, sorted(inbox))
        self.assertEqual((inbox[p1].get("acked"), inbox[p1].get("acked_by")), (True, "tickets login-ok"))
        self.assertIn(p2, inbox, sorted(inbox))
        self.assertFalse(inbox[p2].get("acked"), "a page of another account was acked")
        res = self.login_ok("claude/a2", "--by", "me")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "claude/a2: login marked ok")
        self.assertEqual(sorted(self.cooldown().records()), ["a1"])
        inbox = self.snap().inbox
        self.assertEqual((inbox[p2].get("acked"), inbox[p2].get("acked_by")), (True, "me"))

    def test_5_login_ok_without_a_record(self):
        self.write_records({"claude/a1": self.rec("needs_login"),
                            "claude/a2": self.rec("no_credit", until=self.later())})
        with open(self.cool, "rb") as fh:
            before = fh.read()
        head = git(self.pool_path, "rev-parse", "HEAD")
        res = self.login_ok("claude/a3")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("tickets: claude/a3 is not waiting for a login or credit (waiting for a login: claude/a1; "
                      "no credit: claude/a2)", res.stderr.splitlines())
        with open(self.cool, "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(git(self.pool_path, "rev-parse", "HEAD"), head)

    # ---------------------------------------------------------------- item 6

    def test_6_the_opener_names_the_account(self):
        for k in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[k]
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, creator=[self.cmd("claude", "claude/a1", "-p", "--model", "m")]))
        self.behave("a1", "login")
        try:
            res = self.run_py("ticket_creator.py", "--request", "x", timeout=120)
        except subprocess.TimeoutExpired:
            self.fail("ticket_creator.py timed out")
        self.assertEqual(res.returncode, 1, res.stdout[-2000:] + res.stderr[-2000:])
        rows = sorted((name, r) for name, r in self.snap().inbox.items()
                      if r.get("kind") == "decision" and r.get("ref") == "request")
        self.assertEqual(len(rows), 1, self.refs())
        self.assertEqual(rows[-1][1].get("text"),
                         "the opener could not run: claude/a1 needs a new login; nothing was opened:\n"
                         "Not logged in · Please run /login\nlog in again, run `actl tickets login-ok claude/a1`, "
                         "then send the request again with `actl new --request`")

# ---- per-account parks: unit tests ----

class PerAccountParkUnits(LoopCase):
    """#188's own pieces: account keys of every CLI's adapter, the naming helper, exact login-ok
    clearing, page file names with '/', a quota park's Hand.cooling and a login park end to end."""

    FAKE = r'''
import json, os, sys
tmp = %r
conf = os.environ.get("CLAUDE_CONFIG_DIR", "")
with open(os.path.join(tmp, "ran.txt"), "a") as fh:
    fh.write(os.path.basename(conf) + "\n")
sys.stdin.read()
try:
    with open(os.path.join(conf, "behave")) as fh:
        mode = fh.read().split()[0]
except (OSError, IndexError):
    mode = "done"
usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
if mode == "login":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Not logged in · Please run /login", "session_id": "s1",
                      "total_cost_usd": 0, "usage": usage}))
    sys.exit(1)
with open(os.environ["DEVLOOP_RESULT"], "w") as fh:
    json.dump({"kind": "done"}, fh)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                  "session_id": "s1", "total_cost_usd": 0, "usage": usage}))
'''

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.reg = os.path.join(self.tmp, "reg")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        self.cool = os.path.join(self.tmp, "cooldown.json")
        self.env["KEEPDAG_COOLDOWN_FILE"] = os.environ["KEEPDAG_COOLDOWN_FILE"] = self.cool
        for name in ("a1", "a2"):
            os.makedirs(os.path.join(self.reg, "claude", name))
            with open(os.path.join(self.reg, "claude", name, "account.json"), "w") as fh:
                json.dump({"cli": "claude", "kind": "login"}, fh)
        self.fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.fakebin)
        fake = os.path.join(self.fakebin, "claude")
        with open(fake, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.FAKE % self.tmp)
        os.chmod(fake, 0o755)
        os.environ["PATH"] = self.env["PATH"] = os.pathsep.join([self.fakebin, self.env["PATH"]])

    def cmd(self, cli, name, *rest):
        return [os.path.join(LOOP, "adapters", cli), "--account", "%s/%s" % (cli, name)] + list(rest)

    def write(self, recs):
        osx.write_json(self.cool, {"version": 1, "commands": recs})

    def test_keys_of_every_cli_and_of_other_commands(self):
        from core import agents, cooldown
        cases = [
            (self.cmd("agy", "b2", "--model", "gem-x"), "agy/b2 gem-x", "agy/b2", "agy/b2", "agy/b2"),
            (self.cmd("codex", "c1", "exec", "--model", "gpt-x"), "codex/c1 gpt-x", "codex/c1", "codex/c1",
             "codex/c1"),
            (self.cmd("claude", "a1", "-p"), "claude/a1", "claude/a1", "claude/a1", "claude/a1"),
            # not adapter commands: today's keys
            (["/opt/x/claude", "-p", "--model", "m"], "claude m", "claude", "/opt/x/claude -p --model m", "claude"),
            (["/opt/x/claude", "--account", "claude/a1", "-p"], "claude", "claude",
             "/opt/x/claude --account claude/a1 -p", "claude"),
            ([self.cmd("claude", "a1")[0], "--account", "zz/a1"], "claude", "claude",
             self.cmd("claude", "a1")[0] + " --account zz/a1", "claude"),
        ]
        for argv, key, login, credit, name in cases:
            self.assertEqual((cooldown.key(argv), cooldown.login_key(argv), cooldown.credit_key(argv),
                              agents.command_name(argv)), (key, login, credit, name), argv)
        self.assertEqual(agents.command_name(["/opt/x/claude", "-p"], True), "/opt/x/claude")
        self.assertEqual(agents.command_name(self.cmd("claude", "a1"), True), "claude/a1")

    def test_blocking_looks_under_the_account_only(self):
        from core import cooldown
        a1, a2 = self.cmd("claude", "a1", "-p", "--model", "m"), self.cmd("claude", "a2", "-p", "--model", "m")
        later = time.strftime(cooldown.FMT, time.gmtime(time.time() + 3600))
        self.write({"claude": {"state": "needs_login"}, a1[0]: {"state": "no_credit", "until": later},
                    "claude m": {"state": "quota", "until": later}})
        self.assertIsNone(cooldown.blocking(a1, time.time()))
        self.write({"claude/a1": {"state": "no_credit", "until": later},
                    "claude/a2 m": {"state": "quota", "until": later}})
        self.assertEqual(cooldown.blocking(a1, time.time())["state"], "no_credit")
        self.assertEqual(cooldown.blocking(a2, time.time())["state"], "quota")
        self.assertEqual(cooldown.record_key(a2, {"state": "quota"}), "claude/a2 m")
        self.assertEqual(cooldown.held_part(a1, {"state": "no_credit", "until": later}),
                         "claude/a1 has no credit, re-checked after %s (actl tickets login-ok claude/a1)" % later)

    def test_clear_credit_exact_keeps_other_basenames(self):
        from core import cooldown
        recs = {"claude/a1": {"state": "no_credit", "command": "claude/a1", "page": "claude/a1"},
                "/x/a1": {"state": "no_credit", "command": "/x/a1", "page": "a1"}}
        self.write(recs)
        self.assertEqual(cooldown.clear_credit("claude/a1", exact=True), ["claude/a1"])
        self.assertEqual(sorted(cooldown.records()), ["/x/a1"])
        self.write(recs)
        self.assertEqual(cooldown.clear_credit("a1"), ["a1", "claude/a1"])
        self.assertEqual(cooldown.records(), {})

    def test_page_file_name_has_no_slash(self):
        from core.pool import Pool
        pool = Pool(os.path.join(self.tmp, "pool188"))
        pool.init()
        name = pool.report("env", "a/b/c", "x")
        self.assertTrue(name.endswith("-env-a_b_c"), name)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "pool188", "inbox", name + ".json")))
        self.assertEqual(pool.snapshot().inbox[name]["ref"], "a/b/c")

    def start(self, chain, run):
        from core import agents
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=chain, worker_simple=chain))
        try:
            return agents.start(Config(self.proj), "worker", "go", self.proj, os.path.join(self.tmp, run),
                                30).finish()
        except osx.OSFailure as exc:
            self.fail(str(exc))

    def test_quota_park_names_the_account_and_model(self):
        from core import cooldown
        until = time.time() + 3600
        self.write({"claude/a1 m": {"state": "quota", "until": time.strftime(cooldown.FMT, time.gmtime(until)),
                                    "text": "limit"}})
        hand = self.start([self.cmd("claude", "a1", "-p", "--model", "m")], "q1")
        self.assertEqual(hand.cooling["command"], "claude/a1 m")
        self.assertEqual(hand.cooling["state"], "quota")
        self.assertIn("(claude/a1 m until ", hand.why)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "ran.txt")))

    def test_login_park_end_to_end(self):
        from core import cooldown
        with open(os.path.join(self.reg, "claude", "a1", "behave"), "w") as fh:
            fh.write("login\n")
        chain = [self.cmd("claude", "a1", "-p", "--model", "m"), self.cmd("claude", "a2", "-p", "--model", "m")]
        hand = self.start(chain, "l1")
        self.assertEqual(hand.result, {"kind": "done"})
        self.assertEqual(hand.cost["command"], "claude/a2")
        self.assertEqual(hand.cost["fell_back_from"],
                         [{"command": "claude/a1", "model": "m", "outcome": "needs login"}])
        self.assertEqual({k: v["state"] for k, v in cooldown.records().items()}, {"claude/a1": "needs_login"})
        pages = [r for r in self.snap().inbox.values() if r["ref"] == "login-claude/a1"]
        self.assertEqual(len(pages), 1)
        hand = self.start(chain, "l2")
        self.assertEqual(hand.cost["fell_back_from"],
                         [{"command": "claude/a1", "model": "m", "outcome": "needs login"}])
        with open(os.path.join(self.tmp, "ran.txt")) as fh:
            self.assertEqual(fh.read().split(), ["a1", "a2", "a2"])
        # login-ok of the account id: only its own records go, its page is acked
        self.write({"claude/a1": {"state": "needs_login"}, "a1": {"state": "needs_login"},
                    "claude/a2": {"state": "no_credit", "until": None}})
        res = self.run_py("tickets.py", "login-ok", "claude/a1")
        self.assertEqual((res.returncode, res.stdout), (0, "claude/a1: login marked ok\n"), res.stderr)
        self.assertEqual(sorted(cooldown.records()), ["a1", "claude/a2"])
        page = [r for r in self.snap().inbox.values() if r["ref"] == "login-claude/a1"][0]
        self.assertEqual((page["acked"], page.get("acked_by")), (True, "tickets login-ok"))
        res = self.run_py("tickets.py", "login-ok", "claude/a1")
        self.assertEqual(res.returncode, 2)
        self.assertIn("claude/a2", res.stderr)
        self.assertEqual(sorted(cooldown.records()), ["a1", "claude/a2"])


# ---- account chains: acceptance ----

class T189Acceptance(LoopCase):
    """#189: a role's chain entry {"accounts": [...]} runs the registry's matching accounts, one
    priority level after another, one level a rotation tier. Expected values come from the ticket's
    acceptance items 1-7 and 9, not from the code."""

    fill_models = False     # these tests pin D-113's refusals

    H = os.path.join(HOME, "devloop", "adapters")
    TOOLS = ["Read", "Edit", "Write", "Glob", "Grep", "Bash"]
    RO_TOOLS = ["Read", "Write", "Glob", "Grep", "Bash"]
    FAKE = r'''
import json, os, sys
tmp, agent = %r, %r
conf = os.environ.get("CLAUDE_CONFIG_DIR", "")
with open(os.path.join(tmp, "ran.txt"), "a") as fh:
    fh.write(os.path.basename(conf) + "\n")
try:
    with open(os.path.join(conf, "behave")) as fh:
        mode = (fh.read().split() or ["done"])[0]
except OSError:
    mode = "done"
if mode == "agent":
    os.execv(sys.executable, [sys.executable, agent])
sys.stdin.read()
usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
if mode == "quota":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Claude AI usage limit reached", "session_id": "s1",
                      "total_cost_usd": 0, "usage": usage}))
    sys.exit(1)
with open(os.environ["DEVLOOP_RESULT"], "w") as fh:
    json.dump({"kind": "done"}, fh)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                  "session_id": "s1", "total_cost_usd": 0, "usage": usage}))
'''

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.reg = os.path.join(self.tmp, "reg")
        os.makedirs(self.reg)
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(fakebin)
        fake = os.path.join(fakebin, "claude")
        with open(fake, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.FAKE % (self.tmp, os.path.join(HERE, "fake_agent.py")))
        os.chmod(fake, 0o755)
        self.env["PATH"] = fakebin + os.pathsep + self.env["PATH"]
        os.environ["PATH"] = self.env["PATH"]
        self.ran_path = os.path.join(self.tmp, "ran.txt")
        self.seen = 0

    # ---------------------------------------------------------------- helpers

    def red(self):
        import core.config
        self.assertTrue(hasattr(core.config, "READ_ONLY_ROLES"), "core.config.READ_ONLY_ROLES does not exist")

    def account(self, cli, name, behave=None, key=None, raw=None, **fields):
        d = os.path.join(self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "account.json"), "w") as fh:
            if raw is not None:
                fh.write(raw)
            else:
                # D-113: every account names its model unless the test says model=None
                json.dump(dict({"cli": cli, "kind": "login", "model": self.ACCT_MODEL}, **fields), fh)
        if fields.get("kind", "login") == "login" and cli == "claude":
            with open(os.path.join(d, ".credentials.json"), "w") as fh:
                fh.write("{}")
        if key is not None:
            path = os.path.join(d, "key")
            with open(path, "w") as fh:
                fh.write(key + "\n")
            os.chmod(path, 0o600)
        if behave is not None:
            with open(os.path.join(d, "behave"), "w") as fh:
                fh.write(behave + "\n")
        return d

    def set_fields(self, cli, name, **fields):
        path = os.path.join(self.reg, cli, name, "account.json")
        with open(path) as fh:
            data = json.load(fh)
        data.update(fields)
        with open(path, "w") as fh:
            json.dump(data, fh)

    def chain(self, **roles):
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, **roles))

    def cfg(self):
        from core.config import Config
        try:
            return Config(self.proj)
        except osx.OSFailure as exc:
            self.fail(str(exc))

    def entries(self, role, cfg=None):
        try:
            return (cfg or self.cfg()).agent_entries(role)
        except osx.OSFailure as exc:
            self.fail(str(exc))

    def error(self, role, method="agent_entries"):
        cfg = self.cfg()
        with self.assertRaises(osx.OSFailure, msg="%s(%r) did not raise" % (method, role)) as cm:
            getattr(cfg, method)(role)
        return str(cm.exception)

    ACCT_MODEL = "am"     # the model account() writes into account.json

    def claude_cmd(self, ident, model=ACCT_MODEL, effort=None, ro=False):
        return ([os.path.join(self.H, "claude"), "--account", ident, "-p"]
                + (["--model", model] if model else []) + (["--effort", effort] if effort else [])
                + ["--permission-mode", "acceptEdits", "--allowedTools"]
                + (self.RO_TOOLS if ro else self.TOOLS) + ["--output-format", "json"])

    def new_ran(self):
        try:
            with open(self.ran_path) as fh:
                lines = [line.strip() for line in fh if line.strip()]
        except FileNotFoundError:
            lines = []
        out, self.seen = lines[self.seen:], len(lines)
        return out

    def start(self, n):
        from core import agents
        from core.config import Config
        try:
            p = agents.start(Config(self.proj), "worker", "go-%d" % n, self.proj,
                             os.path.join(self.tmp, "run-%d" % n), 30)
            self.addCleanup(p.stop)
            return p.finish()
        except osx.OSFailure as exc:
            self.fail(str(exc))

    def tier(self, key):
        try:
            with open(os.path.join(self.tmp, "machine", "rotation.json")) as fh:
                return (json.load(fh).get("tiers") or {}).get(key)
        except (OSError, ValueError):
            return None

    # ---------------------------------------------------------------- item 1

    def test_1_shape_role_value_and_chain_entry(self):
        self.red()
        self.account("claude", "a1", priority=1)
        a1 = self.claude_cmd("claude/a1", "m", "high")
        # the role value itself, with model and effort
        self.chain(worker={"accounts": ["claude/*"], "model": "m", "effort": "high"})
        self.assertEqual(self.entries("worker"), [[a1]])
        # model and effort null are as missing: the account's registry model applies
        self.chain(worker={"accounts": ["claude/a?"], "model": None, "effort": None})
        self.assertEqual(self.entries("worker"), [[self.claude_cmd("claude/a1")]])
        # D-113: an account the entry and the registry give no model is refused, naming the fix
        self.set_fields("claude", "a1", model=None)
        for value, where in (({"accounts": ["claude/a1"]}, "worker"),
                             ([["x.sh", "--model", "m"], {"accounts": ["claude/a1"], "model": {"codex": "g"}}],
                              "worker[1]")):
            self.chain(worker=value)
            self.assertEqual(self.error("worker"),
                             'board/config.json devloop.agents.%s: the accounts entry gives the account claude/a1 '
                             'no model; every agent command must name its model (D-113): give the entry "model": '
                             '"<name>" or {"claude": "<name>"}, or set "model" in that account\'s registry file'
                             % where)
        self.chain(worker=[["x.sh"]])
        self.assertEqual(self.error("worker"),
                         'board/config.json devloop.agents.worker[0]: the command ["x.sh"] names no model; every '
                         'agent command must name its model (D-113): add "--model", "<name>" to it (a wrapper '
                         'script passes it on)')
        self.chain(worker=[{"rotate": [["m1.sh", "--model", "a"], ["m2.sh", "--model"]]}])
        self.assertIn("devloop.agents.worker[0].rotate[1]: the command", self.error("worker"))
        self.set_fields("claude", "a1", model=self.ACCT_MODEL)
        # an object model keyed by CLI name, and every effort of agents.EFFORTS
        for effort in ("low", "medium", "high", "xhigh", "max"):
            self.chain(worker={"accounts": ["claude/a1"], "model": {"claude": "m"}, "effort": effort})
            self.assertEqual(self.entries("worker"), [[self.claude_cmd("claude/a1", "m", effort)]], effort)
        # a chain holding commands, a tier and an accounts entry
        self.chain(worker=[["x.sh", "--model", "m"], {"rotate": [["m1.sh", "--model", "m"], ["m2.sh", "--model", "m"]]},
                           {"accounts": ["claude/*"], "model": "m", "effort": "high"}, ["y.sh", "--model", "m"]])
        self.assertEqual(self.entries("worker"), [[["x.sh", "--model", "m"]], [["m1.sh", "--model", "m"], ["m2.sh", "--model", "m"]], [a1], [["y.sh", "--model", "m"]]])
        # patterns are fnmatchcase on '<cli>/<name>': case matters, no partial match
        self.chain(worker=[["x.sh", "--model", "m"], {"accounts": ["Claude/*", "claude/a", "*/A1"]}])
        self.assertEqual(self.entries("worker"), [[["x.sh", "--model", "m"]]])
        self.chain(worker=[["x.sh", "--model", "m"], {"accounts": ["*/a[0-9]"]}])
        self.assertEqual(self.entries("worker"), [[["x.sh", "--model", "m"]], [self.claude_cmd("claude/a1")]])
        # an object without "accounts" is read as #180 reads it
        self.chain(worker=[["x.sh", "--model", "m"], {"model": "m"}])
        self.assertEqual(self.error("worker"),
                         'board/config.json devloop.agents.worker[1] must be a command (a list of strings) or a '
                         'tier {"rotate": [command, ...]}, not {"model": "m"}')

    # ---------------------------------------------------------------- item 2

    def test_2_expansion_levels_models_and_reread(self):
        self.red()
        self.account("claude", "x1", priority=5, model="acct-x1")
        self.account("claude", "x2", priority=0)
        self.account("codex", "y1", priority=5)
        self.account("codex", "y2", priority=5, model="acct-y2")
        self.account("agy", "z1", priority=0)                       # not matched
        self.account("claude", "x9", raw="[1]")                     # a problem
        self.account("claude", "x8", priority=0, enabled=False)      # disabled
        H = self.H

        def codex(ident, model=None):
            return ([os.path.join(H, "codex"), "--account", ident, "exec", "--json"]
                    + (["--model", model] if model else [])
                    + ["--sandbox", "danger-full-access", "--skip-git-repo-check", "-"])
        X1, X2 = self.claude_cmd("claude/x1", "acct-x1"), self.claude_cmd("claude/x2")
        Y1, Y2 = codex("codex/y1", "gpt-x"), codex("codex/y2", "gpt-x")
        # claude/x2 matches twice and is one account
        self.chain(worker=[["pre.sh", "--model", "m"], {"accounts": ["codex/*", "claude/x*", "claude/x2"],
                                        "model": {"codex": "gpt-x"}}, ["post.sh", "--model", "m"]])
        cfg = self.cfg()
        self.assertEqual(self.entries("worker", cfg), [[["pre.sh", "--model", "m"]], [X2], [X1, Y1, Y2], [["post.sh", "--model", "m"]]])
        try:
            self.assertEqual(cfg.agent_chain("worker"), [["pre.sh", "--model", "m"], X2, X1, Y1, Y2, ["post.sh", "--model", "m"]])
            self.assertEqual(cfg.agent("worker"), ["pre.sh", "--model", "m"])
        except osx.OSFailure as exc:
            self.fail(str(exc))
        # the registry is read at every call, on the same Config
        self.set_fields("claude", "x2", enabled=False)
        self.assertEqual(self.entries("worker", cfg), [[["pre.sh", "--model", "m"]], [X1, Y1, Y2], [["post.sh", "--model", "m"]]])
        self.set_fields("codex", "y2", priority=7)
        self.assertEqual(self.entries("worker", cfg), [[["pre.sh", "--model", "m"]], [X1, Y1], [Y2], [["post.sh", "--model", "m"]]])
        self.account("claude", "x3", priority=6)
        self.assertEqual(self.entries("worker", cfg),
                         [[["pre.sh", "--model", "m"]], [X1, Y1], [self.claude_cmd("claude/x3")], [Y2], [["post.sh", "--model", "m"]]])
        # model lookup: model[id] before model[cli], the string before account.json's model
        self.chain(worker={"accounts": ["codex/y2", "claude/x1"], "model": {"codex/y2": "q", "codex": "r"}})
        self.assertEqual(self.entries("worker"), [[X1], [codex("codex/y2", "q")]])
        self.chain(worker={"accounts": ["claude/x1", "codex/y1"], "model": "s"})
        self.assertEqual(self.entries("worker"), [[self.claude_cmd("claude/x1", "s"), codex("codex/y1", "s")]])
        # an accounts entry that selects nothing adds nothing
        self.chain(worker=[{"accounts": ["claude/none*"]}, ["pre.sh", "--model", "m"], {"accounts": ["claude/x8", "claude/x9"]}])
        self.assertEqual(self.entries("worker"), [[["pre.sh", "--model", "m"]]])

    # ---------------------------------------------------------------- item 3

    def test_3_commands_of_the_example(self):
        self.red()
        H = self.H
        self.account("claude", "a1", priority=1)
        self.account("claude", "a2", kind="api_key", priority=1, model="acct-m", key="sk-fixture-SECRET-1")
        self.account("codex", "c1", priority=2)
        self.account("agy", "g1", priority=3)
        self.account("claude", "off", priority=1, enabled=False)
        self.account("claude", "bad", raw="not json")
        self.config(agy_efforts={"gem-x": "high"}, agy_chrome_shim="/opt/chrome/chrome")
        self.chain(worker={"accounts": ["claude/*", "codex/*", "agy/*"],
                           "model": {"claude/a1": "m-a1", "codex": "gpt-x", "agy": "gem-x"}, "effort": "medium"},
                   creator={"accounts": ["claude/a1"]})
        A1 = [os.path.join(H, "claude"), "--account", "claude/a1", "-p", "--model", "m-a1", "--effort", "medium",
              "--permission-mode", "acceptEdits", "--allowedTools", "Read", "Edit", "Write", "Glob", "Grep", "Bash",
              "--output-format", "json"]
        A2 = [os.path.join(H, "claude"), "--account", "claude/a2", "-p", "--model", "acct-m", "--effort", "medium",
              "--permission-mode", "acceptEdits", "--allowedTools", "Read", "Edit", "Write", "Glob", "Grep", "Bash",
              "--output-format", "json"]
        C1 = [os.path.join(H, "codex"), "--account", "codex/c1", "exec", "--json", "--model", "gpt-x", "--effort",
              "medium", "--sandbox", "danger-full-access", "--skip-git-repo-check", "-"]
        G1 = [os.path.join(H, "agy"), "--account", "agy/g1", "--model", "gem-x", "--effort", "medium",
              "--max-effort", "high", "--chrome-shim", "/opt/chrome/chrome"]
        self.assertEqual(self.entries("worker"), [[A1, A2], [C1], [G1]])
        self.assertEqual(self.entries("creator"),
                         [[[os.path.join(H, "claude"), "--account", "claude/a1", "-p", "--model", "am", "--permission-mode",
                            "acceptEdits", "--allowedTools", "Read", "Write", "Glob", "Grep", "Bash",
                            "--output-format", "json"]]])
        self.chain(worker=[["x.sh", "--model", "m"], {"accounts": ["agy/none*"]}, {"rotate": [["m1.sh", "--model", "m"], ["m2.sh", "--model", "m"]]}])
        self.assertEqual(self.entries("worker"), [[["x.sh", "--model", "m"]], [["m1.sh", "--model", "m"], ["m2.sh", "--model", "m"]]])
        # every read-only role loses Edit, the others keep it
        import core.config
        self.assertEqual(core.config.READ_ONLY_ROLES, ("creator", "reviewer", "consolidator", "consolidator_peer"))
        roles = ("creator", "worker", "worker_simple", "verifier", "reviewer", "fixer", "consolidator",
                 "consolidator_peer")
        self.chain(**{r: {"accounts": ["claude/a1"]} for r in roles})
        for r in roles:
            ro = r in ("creator", "reviewer", "consolidator", "consolidator_peer")
            self.assertEqual(self.entries(r), [[self.claude_cmd("claude/a1", ro=ro)]], r)

    # ---------------------------------------------------------------- item 4

    def test_4_settings(self):
        self.red()
        import core.config
        self.assertEqual(core.config.DEFAULTS.get("agy_efforts", "missing"), {})
        self.assertIsNone(core.config.DEFAULTS.get("agy_chrome_shim", "missing"))
        cfg = self.cfg()
        self.assertEqual((cfg.agy_efforts, cfg.agy_chrome_shim), ({}, None))
        self.config(agy_efforts={"gem-x": "max", "gem-y": "low"}, agy_chrome_shim="/opt/chrome/chrome")
        cfg = self.cfg()
        self.assertEqual((cfg.agy_efforts, cfg.agy_chrome_shim), ({"gem-x": "max", "gem-y": "low"},
                                                                  "/opt/chrome/chrome"))
        from core.config import Config
        for bad in ([], "high", {"gem-x": "huge"}, {"": "high"}, {"gem-x": 3}, {"gem-x": None}, 3):
            self.config(agy_efforts=bad, agy_chrome_shim=None)
            with self.assertRaises(osx.OSFailure, msg=repr(bad)) as cm:
                Config(self.proj)
            self.assertEqual(str(cm.exception),
                             "board/config.json devloop.agy_efforts must be an object of agy model -> the highest "
                             "effort it offers (low, medium, high, xhigh, max), not %r" % (bad,))
        for bad in ("chrome", "bin/chrome", "", 3, ["/opt/chrome"], "~/chrome"):
            self.config(agy_efforts={}, agy_chrome_shim=bad)
            with self.assertRaises(osx.OSFailure, msg=repr(bad)) as cm:
                Config(self.proj)
            self.assertEqual(str(cm.exception),
                             "board/config.json devloop.agy_chrome_shim must be null or the absolute path of the "
                             "Chrome program to wrap, not %r" % (bad,))

    # ---------------------------------------------------------------- item 5

    def test_5_errors(self):
        self.red()
        self.account("claude", "a1", priority=1)
        P = "board/config.json devloop.agents."
        KEY = P + '%s has the unknown key %s; an accounts entry takes "accounts", "model" and "effort"'
        ACC = P + '%s.accounts must be a non-empty list of account patterns such as "claude/*", not %s'
        MOD = P + '%s.model must be null, a model name or an object of account id or CLI name -> model name, not %s'
        EFF = P + '%s.effort must be null or one of low, medium, high, xhigh, max, not %s'
        cases = [
            ({"accounts": ["claude/*"], "rotate": []}, KEY, '"rotate"'),
            ({"accounts": ["claude/*"], "model": "m", "Effort": "low"}, KEY, '"Effort"'),
            ({"accounts": []}, ACC, json.dumps([])),
            ({"accounts": "claude/*"}, ACC, json.dumps("claude/*")),
            ({"accounts": [""]}, ACC, json.dumps([""])),
            ({"accounts": ["claude/*", 3]}, ACC, json.dumps(["claude/*", 3])),
            ({"accounts": None}, ACC, json.dumps(None)),
            ({"accounts": ["claude/*"], "model": 3}, MOD, json.dumps(3)),
            ({"accounts": ["claude/*"], "model": {"claude": 3}}, MOD, json.dumps({"claude": 3})),
            ({"accounts": ["claude/*"], "model": ""}, MOD, json.dumps("")),
            ({"accounts": ["claude/*"], "model": {"claude": ""}}, MOD, json.dumps({"claude": ""})),
            ({"accounts": ["claude/*"], "effort": "huge"}, EFF, json.dumps("huge")),
            ({"accounts": ["claude/*"], "effort": 2}, EFF, json.dumps(2)),
            # checks run in order: keys, accounts, model, effort
            ({"accounts": [], "model": 3, "effort": "huge", "x": 1}, KEY, '"x"'),
            ({"accounts": [], "model": 3, "effort": "huge"}, ACC, json.dumps([])),
            ({"accounts": ["claude/*"], "model": 3, "effort": "huge"}, MOD, json.dumps(3)),
        ]
        for entry, text, shown in cases:
            self.chain(worker=entry)
            self.assertEqual(self.error("worker"), text % ("worker", shown), entry)
            self.chain(worker=[["x.sh", "--model", "m"], entry])
            self.assertEqual(self.error("worker"), text % ("worker[1]", shown), entry)
            self.assertEqual(self.error("worker", "agent_chain"), text % ("worker[1]", shown), entry)
        # worker_simple falling back to worker names worker
        self.chain(worker=[["x.sh", "--model", "m"], {"accounts": []}], worker_simple=None)
        self.assertEqual(self.error("worker_simple"), ACC % ("worker[1]", "[]"))
        self.chain(worker_simple={"accounts": []})
        self.assertEqual(self.error("worker_simple"), ACC % ("worker_simple", "[]"))
        # no command left: every pattern of the role's accounts entries, in order
        NONE = P + "%s selects no command: no enabled account in %s matches %s"
        self.chain(worker={"accounts": ["agy/none*"]})
        self.assertEqual(self.error("worker"), NONE % ("worker", self.reg, json.dumps(["agy/none*"])))
        self.set_fields("claude", "a1", enabled=False)
        self.chain(worker=[{"accounts": ["codex/*", "claude/a1"]}, {"accounts": ["agy/*"], "model": "m"}])
        self.assertEqual(self.error("worker"),
                         NONE % ("worker", self.reg, json.dumps(["codex/*", "claude/a1", "agy/*"])))
        self.assertEqual(self.error("worker", "agent_chain"),
                         NONE % ("worker", self.reg, json.dumps(["codex/*", "claude/a1", "agy/*"])))
        self.chain(worker=[{"accounts": ["claude/*"]}], worker_simple=None)
        self.assertEqual(self.error("worker_simple"), NONE % ("worker", self.reg, json.dumps(["claude/*"])))
        # the same chain with a1 enabled again selects it (the refusal above is not one of everything)
        self.set_fields("claude", "a1", enabled=True)
        self.chain(worker=[{"accounts": ["claude/*"]}], worker_simple=None)
        self.assertEqual(self.entries("worker_simple"), [[self.claude_cmd("claude/a1")]])

    # ---------------------------------------------------------------- item 6

    def test_6_runs_rotate_fall_through_and_registry_changes(self):
        self.red()
        self.account("claude", "a1", priority=1)
        self.account("claude", "a2", priority=1)
        self.account("claude", "b1", priority=2)
        self.chain(worker={"accounts": ["claude/*"], "model": "m"})
        hand = self.start(1)
        self.assertEqual(self.new_ran(), ["a1"])
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        self.assertEqual(self.tier('["claude/a1 m", "claude/a2 m"]'), {"last": 0})
        hand = self.start(2)
        self.assertEqual(self.new_ran(), ["a2"])
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        self.assertEqual(self.tier('["claude/a1 m", "claude/a2 m"]'), {"last": 1})
        for name in ("a1", "a2"):
            with open(os.path.join(self.reg, "claude", name, "behave"), "w") as fh:
                fh.write("quota\n")
        hand = self.start(3)
        self.assertEqual(self.new_ran(), ["a1", "a2", "b1"])
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        self.assertEqual(hand.cost.get("command"), "claude/b1", hand.cost)
        self.assertEqual(hand.cost.get("fell_back_from"),
                         [{"command": "claude/a1", "model": "m", "outcome": "out of quota"},
                          {"command": "claude/a2", "model": "m", "outcome": "out of quota"}])
        # a2 disabled: level 1 is the plain command a1 (no rotation step); the quota records of
        # the third start are cleared so that a1 runs rather than cools
        self.set_fields("claude", "a2", enabled=False)
        osx.write_json(os.environ["KEEPDAG_COOLDOWN_FILE"], {"version": 1, "commands": {}})
        hand = self.start(4)
        self.assertEqual(self.new_ran(), ["a1", "b1"])
        self.assertEqual(hand.cost.get("command"), "claude/b1", hand.cost)
        self.assertEqual(self.tier('["claude/a1 m", "claude/a2 m"]'), {"last": 0}, "a one-account level took a rotation step")
        # a3 added: [a1, a3] is a new tier and begins with a1 (a1's quota record of the fourth
        # start, a short one since its text names no reset, is cleared too)
        self.account("claude", "a3", priority=1)
        osx.write_json(os.environ["KEEPDAG_COOLDOWN_FILE"], {"version": 1, "commands": {}})
        hand = self.start(5)
        self.assertEqual(self.new_ran(), ["a1", "a3"])
        self.assertEqual(hand.result, {"kind": "done"}, (hand.why, hand.cooling))
        self.assertEqual(hand.cost.get("command"), "claude/a3", hand.cost)

    # ---------------------------------------------------------------- item 7

    def test_7_through_the_loop(self):
        self.red()
        for name in ("a1", "a2"):
            self.account("claude", name, behave="agent", priority=1)
        entry = {"accounts": ["claude/*"]}
        self.chain(worker=entry, worker_simple=entry)
        try:
            self.cfg().agent_entries("worker_simple")
        except osx.OSFailure as exc:
            self.fail(str(exc))
        self.add(1, needs_verifier=False)
        self.add(2, needs_verifier=False)
        try:
            res = self.controller()
        except subprocess.TimeoutExpired:
            self.fail("the controller timed out")
        self.assertEqual(res.returncode, 0, res.stdout[-2000:] + res.stderr[-2000:])
        self.assertEqual([self.state(1), self.state(2)], ["landed", "landed"])
        rows = {i: [c for c in self.snap().ticket(str(i)).get("cost") or [] if c.get("role") == "worker"]
                for i in (1, 2)}
        self.assertEqual([len(rows[1]), len(rows[2])], [1, 1], rows)
        self.assertEqual({rows[1][0].get("command"), rows[2][0].get("command")}, {"claude/a1", "claude/a2"}, rows)

# ---- account chains: unit tests ----

class AccountChainUnits(LoopCase):
    """#189's own pieces: select() on broken and disabled accounts, the model lookup order,
    a model-less codex account, agy without agy_efforts, what stays as before (#180's shapes, no
    registry read without an accounts entry) and the rotation of a priority level in agents.start."""

    fill_models = False     # these tests pin D-113's refusals

    FAKE = r'''
import json, os, sys
tmp = %r
conf = os.environ.get("CLAUDE_CONFIG_DIR", "")
with open(os.path.join(tmp, "ran.txt"), "a") as fh:
    fh.write(os.path.basename(conf) + "\n")
sys.stdin.read()
try:
    with open(os.path.join(conf, "behave")) as fh:
        mode = fh.read().split()[0]
except (OSError, IndexError):
    mode = "done"
if mode == "quota":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "result": "Claude AI usage limit reached", "session_id": "s1"}))
    sys.exit(1)
with open(os.environ["DEVLOOP_RESULT"], "w") as fh:
    json.dump({"kind": "done"}, fh)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                  "session_id": "s1", "total_cost_usd": 0, "usage": {"input_tokens": 0, "output_tokens": 0}}))
'''

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)
        self.reg = os.path.join(self.tmp, "reg")
        self.env["KEEPDAG_ACCOUNTS_DIR"] = os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        self.cool = os.path.join(self.tmp, "cooldown.json")
        self.env["KEEPDAG_COOLDOWN_FILE"] = os.environ["KEEPDAG_COOLDOWN_FILE"] = self.cool
        self.adapters = os.path.join(HOME, "devloop", "adapters")

    def account(self, cli, name, **data):
        d = os.path.join(self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "account.json"), "w") as fh:
            json.dump(dict({"cli": cli, "kind": "login"}, **data), fh)
        return d

    def entries(self, value, role="worker", **settings):
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker=value), **settings)
        return Config(self.proj).agent_entries(role)

    def test_select_skips_broken_disabled_and_unmatched(self):
        from core import accounts
        self.account("claude", "b", priority=2)
        self.account("claude", "a", priority=2)
        self.account("claude", "z", priority=1)
        self.account("claude", "off", enabled=False)
        self.account("claude", "bad", priority="x")
        os.makedirs(os.path.join(self.reg, "claude", "nojson"))
        self.account("codex", "c")
        got = [a["id"] for a in accounts.select(self.reg, ["claude/*"])]
        self.assertEqual(got, ["claude/z", "claude/a", "claude/b"])
        self.assertEqual([a["id"] for a in accounts.select(self.reg, ["codex/c", "claude/a"])],
                         ["claude/a", "codex/c"])

    def test_model_lookup_order(self):
        self.account("claude", "a1", model="own-1")
        self.account("claude", "a2", model="own-2")
        self.account("claude", "a3")
        self.account("codex", "c1", priority=11, model="own-c")
        model = {"claude/a1": "by-id", "claude": "by-cli"}
        got = [e[0][e[0].index("--model") + 1] if "--model" in e[0] else None
               for e in [[c] for c in sum(self.entries({"accounts": ["*"], "model": model}), [])]]
        self.assertEqual(got, ["by-id", "by-cli", "by-cli", "own-c"])
        got = [c[c.index("--model") + 1] for c in sum(self.entries({"accounts": ["*"], "model": "s"}), [])]
        self.assertEqual(got, ["s", "s", "s", "s"])
        got = [c[c.index("--model") + 1] for c in sum(self.entries({"accounts": ["*"], "model": {"claude/a3": "x"}}), [])]
        self.assertEqual(got, ["own-1", "own-2", "x", "own-c"])
        # D-113: claude/a3 has no model from the entry nor the registry
        with self.assertRaises(osx.OSFailure) as cm:
            self.entries({"accounts": ["*"]})
        self.assertIn("gives the account claude/a3 no model", str(cm.exception))

    def test_codex_without_model_and_agy_without_efforts(self):
        self.account("codex", "c1", priority=1)
        self.account("agy", "g1", priority=2)
        # D-113: a model-less codex account is refused, naming the entry, the account and the fix
        with self.assertRaises(osx.OSFailure) as cm:
            self.entries({"accounts": ["codex/*", "agy/*"], "model": {"agy": "gem-y"}})
        self.assertEqual(str(cm.exception),
                         'board/config.json devloop.agents.worker: the accounts entry gives the account codex/c1 '
                         'no model; every agent command must name its model (D-113): give the entry "model": '
                         '"<name>" or {"codex": "<name>"}, or set "model" in that account\'s registry file')
        got = self.entries({"accounts": ["codex/*", "agy/*"], "model": {"agy": "gem-y", "codex": "gpt-x"}})
        self.assertEqual(got, [
            [[os.path.join(self.adapters, "codex"), "--account", "codex/c1", "exec", "--json", "--model", "gpt-x",
              "--sandbox", "danger-full-access", "--skip-git-repo-check", "-"]],
            [[os.path.join(self.adapters, "agy"), "--account", "agy/g1", "--model", "gem-y"]]])
        got = self.entries({"accounts": ["agy/*"], "model": "gem-y"}, agy_efforts={"gem-x": "high"})
        self.assertEqual(got, [[[os.path.join(self.adapters, "agy"), "--account", "agy/g1", "--model", "gem-y"]]])

    def test_reviewer_loses_edit_and_worker_simple_falls_back(self):
        from core.config import Config
        self.account("claude", "a1", model="m")
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        ag.pop("worker_simple", None)
        self.config(agents=dict(ag, worker={"accounts": ["claude/a1"]}, reviewer={"accounts": ["claude/a1"]},
                                worker_simple=None))
        cfg = Config(self.proj)
        self.assertNotIn("Edit", cfg.agent("reviewer"))
        self.assertIn("Edit", cfg.agent("worker_simple"))
        self.config(agents=dict(ag, worker={"accounts": ["claude/zz"]}, worker_simple=None))
        with self.assertRaises(osx.OSFailure) as cm:
            Config(self.proj).agent_chain("worker_simple")
        self.assertTrue(str(cm.exception).startswith("board/config.json devloop.agents.worker selects no command"),
                        str(cm.exception))

    def test_plain_shapes_unchanged_and_registry_unread(self):
        from core import accounts
        m = ["--model", "m"]
        cases = [
            (["a", "-p"] + m, [[["a", "-p"] + m]]),
            ([["a"] + m, ["b"] + m], [[["a"] + m], [["b"] + m]]),
            ([["a"] + m, {"rotate": [["m1"] + m, ["m2"] + m]}], [[["a"] + m], [["m1"] + m, ["m2"] + m]]),
        ]
        with mock.patch.object(accounts, "load_all", side_effect=AssertionError("registry read")), \
                mock.patch.object(accounts, "registry_dir", side_effect=AssertionError("registry read")):
            for value, want in cases:
                self.assertEqual(self.entries(value), want, value)
            with self.assertRaises(osx.OSFailure) as cm:
                self.entries([["a"], {"rotate": [["m"], ["m"]]}])
            self.assertIn("share the cooldown key", str(cm.exception))
            with self.assertRaises(osx.OSFailure) as cm:
                self.entries({"rotate": [["a"]]})
            self.assertIn("must be a command (a list of strings) or a chain", str(cm.exception))

    def test_checks_come_before_the_registry(self):
        from core import accounts
        with mock.patch.object(accounts, "load_all", side_effect=AssertionError("registry read")):
            with self.assertRaises(osx.OSFailure) as cm:
                self.entries([{"accounts": ["claude/*"]}, ["x"], {"accounts": ["y"], "effort": "huge"}])
        self.assertEqual(str(cm.exception), 'board/config.json devloop.agents.worker[2].effort must be null or '
                         'one of low, medium, high, xhigh, max, not "huge"')

    def test_settings_checks(self):
        from core.config import Config
        for key, value in (("agy_efforts", {"m": "huge"}), ("agy_efforts", {"": "high"}), ("agy_efforts", []),
                           ("agy_chrome_shim", "rel/chrome"), ("agy_chrome_shim", 3)):
            self.config(**dict({"agy_efforts": {}, "agy_chrome_shim": None}, **{key: value}))
            with self.assertRaises(osx.OSFailure, msg=(key, value)) as cm:
                Config(self.proj)
            self.assertIn("devloop.%s must be" % key, str(cm.exception))
        self.config(agy_efforts={"m": "max"}, agy_chrome_shim="/opt/c")
        Config(self.proj)

    def test_level_rotates_and_falls_to_next_priority(self):
        from core import agents
        from core.config import Config
        fakebin = os.path.join(self.tmp, "fakebin")
        os.makedirs(fakebin)
        with open(os.path.join(fakebin, "claude"), "w") as fh:
            fh.write("#!" + sys.executable + "\n" + self.FAKE % self.tmp)
        os.chmod(os.path.join(fakebin, "claude"), 0o755)
        os.environ["PATH"] = self.env["PATH"] = os.pathsep.join([fakebin, self.env["PATH"]])
        for name, prio in (("a1", 1), ("a2", 1), ("b1", 2)):
            self.account("claude", name, priority=prio)
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            ag = json.load(fh)["devloop"]["agents"]
        self.config(agents=dict(ag, worker={"accounts": ["claude/*"], "model": "m"}))
        seen = []

        def start(n):
            try:
                hand = agents.start(Config(self.proj), "worker", "go-%d" % n, self.proj,
                                    os.path.join(self.tmp, "run%d" % n), 30).finish()
            except osx.OSFailure as exc:
                self.fail(str(exc))
            with open(os.path.join(self.tmp, "ran.txt")) as fh:
                lines = fh.read().split()
            seen.append(lines[sum(len(s) for s in seen):])
            return hand

        start(1)
        start(2)
        for name in ("a1", "a2"):
            with open(os.path.join(self.reg, "claude", name, "behave"), "w") as fh:
                fh.write("quota\n")
        hand = start(3)
        self.assertEqual(seen, [["a1"], ["a2"], ["a1", "a2", "b1"]])
        self.assertEqual(hand.cost["command"], "claude/b1")
        self.assertEqual(hand.cost["fell_back_from"],
                         [{"command": "claude/a1", "model": "m", "outcome": "out of quota"},
                          {"command": "claude/a2", "model": "m", "outcome": "out of quota"}])


class SharedChainUnits(LoopCase):
    """D-116: devloop.agents.default is the chain every role runs unless devloop.agents.<role> gives
    the role its own; devloop.roles sets each role's effort and the simple roles' model."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        self.reg = os.path.join(self.tmp, "reg")
        os.environ["KEEPDAG_ACCOUNTS_DIR"] = self.reg
        self.adapters = os.path.join(HOME, "devloop", "adapters")

    def account(self, cli, name, **data):
        d = os.path.join(self.reg, cli, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "account.json"), "w") as fh:
            json.dump(dict({"cli": cli, "kind": "login"}, **data), fh)

    def cfg(self, agents, **devloop):
        """The config with devloop.agents exactly `agents` (the harness's per-role chains dropped)."""
        from core.config import Config
        path = os.path.join(self.proj, "board", "config.json")
        with open(path) as fh:
            conf = json.load(fh)
        conf["devloop"]["agents"] = agents
        conf["devloop"].update(devloop)
        with open(path, "w") as fh:
            json.dump(conf, fh)
        return Config(self.proj)

    @staticmethod
    def flag(argv, name):
        return argv[argv.index(name) + 1] if name in argv else None

    def test_built_in_shared_chain_per_role(self):
        from core.config import READ_ONLY_ROLES, ROLES, claude
        cfg = self.cfg({})
        want = {"creator": ("opus", "xhigh"), "worker_simple": ("sonnet", "medium"),
                "verifier_simple": ("sonnet", "medium")}
        for role in ROLES:
            with self.subTest(role=role):
                model, effort = want.get(role, ("opus", "medium"))
                self.assertEqual(cfg.agent_chain(role), [claude(model, effort, edit=role not in READ_ONLY_ROLES)])
        # the consolidator no longer defaults to fable (D-116 point 3)
        self.assertEqual(len(cfg.agent_chain("consolidator")), 1)
        self.assertNotIn("Edit", cfg.agent_chain("consolidator")[0])

    def test_user_shared_chain_plain_commands_and_tiers(self):
        """A plain claude command keeps its tools as written, gets the role's effort and, for a simple
        role, the simple model; another program gets only the effort when it has --effort; a command
        of the built-in claude shape gets the role's tools; tiers are shaped member by member."""
        from core.config import claude
        shared = [["claude", "-p", "--model", "opus", "--allowedTools", "Read", "Edit"],
                  {"rotate": [["wrap.sh", "--model", "gpt-x", "--effort", "low"], ["other.sh", "--model", "o"]]},
                  claude("fable", "low")]
        cfg = self.cfg({"default": shared}, roles={"reviewer": {"effort": "high"}})
        self.assertEqual(cfg.agent_entries("reviewer"), [
            [["claude", "-p", "--model", "opus", "--allowedTools", "Read", "Edit", "--effort", "high"]],
            [["wrap.sh", "--model", "gpt-x", "--effort", "high"], ["other.sh", "--model", "o"]],
            [claude("fable", "high", edit=False)]])
        self.assertEqual(cfg.agent_entries("worker_simple"), [
            [["claude", "-p", "--model", "sonnet", "--allowedTools", "Read", "Edit", "--effort", "medium"]],
            [["wrap.sh", "--model", "gpt-x", "--effort", "medium"], ["other.sh", "--model", "o"]],
            [claude("sonnet", "medium")]])
        self.assertEqual(cfg.agent_chain("worker")[0][-2:], ["--effort", "medium"])
        # null: the simple role keeps the shared chain's own model
        cfg = self.cfg({"default": shared}, roles={"worker_simple": {"model": None, "effort": "low"}})
        self.assertEqual(cfg.agent_chain("worker_simple")[0],
                         ["claude", "-p", "--model", "opus", "--allowedTools", "Read", "Edit", "--effort", "low"])

    def test_shared_accounts_entry_gets_role_effort_tools_and_simple_model(self):
        self.account("claude", "a1", priority=1)
        self.account("codex", "c1", priority=2, model="gpt-x")
        cfg = self.cfg({"default": [{"accounts": ["*"], "model": {"claude": "opus"}, "effort": "low"}]})
        creator = cfg.agent_chain("creator")
        self.assertEqual([c[:3] for c in creator], [[os.path.join(self.adapters, "claude"), "--account", "claude/a1"],
                                                    [os.path.join(self.adapters, "codex"), "--account", "codex/c1"]])
        self.assertEqual([(self.flag(c, "--model"), self.flag(c, "--effort")) for c in creator],
                         [("opus", "xhigh"), ("gpt-x", "xhigh")])
        self.assertNotIn("Edit", creator[0])
        worker = cfg.agent_chain("worker")
        self.assertIn("Edit", worker[0])
        self.assertEqual([(self.flag(c, "--model"), self.flag(c, "--effort")) for c in worker],
                         [("opus", "medium"), ("gpt-x", "medium")])
        simple = cfg.agent_chain("verifier_simple")
        self.assertEqual([(self.flag(c, "--model"), self.flag(c, "--effort")) for c in simple],
                         [("sonnet", "medium"), ("gpt-x", "medium")])   # the simple model is claude's
        # the starter block from init runs the same way
        from core.config import starter_agents
        cfg = self.cfg(starter_agents(self.reg))
        self.assertEqual([self.flag(c, "--model") for c in cfg.agent_chain("worker_simple")], ["sonnet", "gpt-x"])

    def test_own_chain_overrides_and_runs_as_written(self):
        mine = [["claude", "-p", "--model", "fable", "--effort", "low"], ["claude", "-p", "--model", "opus"]]
        cfg = self.cfg({"consolidator": mine, "worker": ["w.sh", "--model", "w"]},
                       roles={"consolidator": {"effort": "max"}})
        self.assertEqual(cfg.agent_chain("consolidator"), mine)
        self.assertEqual(cfg.chain_source("consolidator"), ("consolidator", None))
        self.assertEqual(cfg.agent_chain("worker"), [["w.sh", "--model", "w"]])
        # worker_simple has no chain of its own: the shared chain with the simple model
        self.assertEqual(cfg.chain_source("worker_simple"), ("default", "worker_simple"))
        self.assertEqual(self.flag(cfg.agent_chain("worker_simple")[0], "--model"), "sonnet")
        # a simple role set to [] or null runs its full role's chain, as before
        for empty in ([], None):
            cfg = self.cfg({"worker": [["w.sh", "--model", "w"]], "worker_simple": empty,
                            "verifier_simple": empty})
            self.assertEqual(cfg.agent_chain("worker_simple"), [["w.sh", "--model", "w"]])
            self.assertEqual(cfg.chain_source("verifier_simple"), ("default", "verifier"))
            self.assertEqual(self.flag(cfg.agent_chain("verifier_simple")[0], "--model"), "opus")

    def test_old_per_role_configs_are_unchanged(self):
        from core.config import ROLES
        old = {role: [["claude", "-p", "--model", "m-" + role, "--effort", "low"]] for role in ROLES}
        cfg = self.cfg(old, roles={"worker": {"effort": "max"}})
        for role in ROLES:
            self.assertEqual(cfg.agent_chain(role), old[role])

    def test_shared_chain_and_role_settings_are_checked(self):
        from core.config import Config
        cases = [({"default": [["claude", "-p"]]}, {}, "devloop.agents.default[0]: the command"),
                 ({"default": []}, {}, "devloop.agents.default must be a command"),
                 ({}, {"roles": []}, "devloop.roles must be an object"),
                 ({}, {"roles": {"writer": {}}}, 'devloop.roles has the unknown role "writer"'),
                 ({}, {"roles": {"worker": {"model": "sonnet"}}}, 'devloop.roles.worker has the unknown key "model"'),
                 ({}, {"roles": {"worker": {"effort": "huge"}}}, "devloop.roles.worker.effort must be one of"),
                 ({}, {"roles": {"worker_simple": {"model": ""}}}, "devloop.roles.worker_simple.model must be null"),
                 ({}, {"roles": {"fixer": "high"}}, "devloop.roles.fixer must be an object")]
        for agents, devloop, text in cases:
            with self.subTest(text=text):
                with self.assertRaises(osx.OSFailure) as cm:
                    self.cfg(agents, **devloop).agent_chain("worker")
                self.assertIn(text, str(cm.exception))
        self.cfg({}, roles={"worker_simple": {"model": "haiku"}})
        self.assertEqual(self.flag(Config(self.proj).agent_chain("worker_simple")[0], "--model"), "haiku")
