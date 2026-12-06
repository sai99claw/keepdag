"""`scripts/project_config.py` + `bin/actl`: a project's `board/config.json` has a version, a
schema and migrations (D-071 §2, row 2; #160).

The T lesson: a project whose config is older or newer than A's used to run anyway and fail
somewhere else, quietly. Now every `actl` command (but version / doctor / migrate / init) refuses
it with the one next step. Expected strings come from the ticket text (#160 objective (2)-(5)),
fixtures are written here, "untouched" is measured as sha256 of the files — never read back from
the script under test.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from control_harness import ROOT, TIMEOUT, Sandbox  # noqa: E402

SUBJECT = "only this sandbox has this ticket #160"

# T's shape (docs/HANDOFF.md '#147 的 T 端配套清單'): no config_version, rules with the retired
# roles_dir / models_dir, keys A does not know (land, the retired path list), the sync hard_block row.
# The retired key is spelled joined: test_ticket_135 A3 forbids its literal name in tests/.
RETIRED_KEY = "protected" + "_paths"
# The retired sync script and its directory, spelled in pieces (#166 retire grep).
RETIRED_SYNC = "sync-to-" "project.sh"
RETIRED_DIR = "scripts/" "control"
T_SHAPED = {
    "port": 18905,
    "tickets_dir": "tickets",
    "rules": {"roles_dir": "docs/roles", "models_dir": "docs/models",
              "sections": {"worker": ["§1", "§3"]}},
    "land": {"lock": "board/land.lock", "docs_prefixes": ["docs/"]},
    RETIRED_KEY: ["deploy/", "secrets/"],
    "hard_block": {"paths": ["docs/DECISIONS.md", "scripts/" + RETIRED_SYNC],
                   "dirs": [], "patterns": []},
}


def digest(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def tree(where):
    rows = []
    for base, dirs, files in os.walk(where):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(base, name)
            rows.append((os.path.relpath(path, where), digest(path)))
    return rows


class ConfigSandbox(Sandbox):

    def setUp(self):
        super().setUp()
        self.make_ticket(5, subject=SUBJECT)
        self.config = os.path.join(self.repo, "board", "config.json")

    def actl(self, *args, cwd=None, **extra):
        return subprocess.run(["sh", os.path.join(self.keepdag_home, "bin", "actl"), *args],
                              cwd=cwd or self.repo, env=self.env(**extra),
                              capture_output=True, text=True, timeout=TIMEOUT)

    def conf(self):
        with open(self.config, encoding="utf-8") as handle:
            return json.load(handle)

    def set_conf(self, conf):
        self.write("board/config.json", json.dumps(conf, ensure_ascii=False, indent=2) + "\n")

    def edit_conf(self, **changes):
        conf = self.conf()
        for key, value in changes.items():
            if value is None:
                conf.pop(key, None)
            else:
                conf[key] = value
        self.set_conf(conf)


class A1VersionRefusal(ConfigSandbox):
    """V4: a project at another config_version is refused by every command but four."""

    def snapshot(self):
        return (tree(os.path.join(self.repo, "tickets")), tree(os.path.join(self.repo, "board")))

    def test_a1_version_1_is_refused_and_names_migrate(self):
        """**m1-like**: drop the `check` call in bin/actl → rc 0, red."""
        self.edit_conf(config_version=None)
        before = self.snapshot()
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("config_version 1 < 2", done.stderr)
        self.assertIn("actl migrate", done.stderr)
        self.assertNotIn("ok ", done.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.actl("version").returncode, 0)
        doctor = self.actl("doctor")
        self.assertEqual(doctor.returncode, 1, doctor.stdout + doctor.stderr)
        self.assertIn("actl migrate", doctor.stdout)
        migrate = self.actl("migrate")
        self.assertEqual(migrate.returncode, 0, migrate.stdout + migrate.stderr)
        again = self.actl("check")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("ok ", again.stdout)

    def test_a1_version_3_is_refused_and_says_pull_a(self):
        """**m1**: check returns 0 for version 3 → this goes red."""
        self.edit_conf(config_version=3)
        before = self.snapshot()
        config_before = digest(self.config)
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        for part in ("config_version 3", "this A has 2", "git -C", "pull"):
            self.assertIn(part, done.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.actl("version").returncode, 0)
        doctor = self.actl("doctor")
        self.assertEqual(doctor.returncode, 1, doctor.stdout + doctor.stderr)
        self.assertIn("this A has 2", doctor.stdout)
        migrate = self.actl("migrate")
        self.assertEqual(migrate.returncode, 2, migrate.stdout + migrate.stderr)
        self.assertEqual(digest(self.config), config_before)

    def test_a1_invalid_version_is_named_right_after_the_key(self):
        """A bad value reads as 'config_version <value>', no other digit in between."""
        for value, shown in ((0, "0"), (-1, "-1"), ("two", '"two"'), (2.5, "2.5")):
            with self.subTest(value=value):
                self.edit_conf(config_version=value)
                done = self.actl("check")
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn("config_version %s " % shown, done.stderr)

    def test_a1_version_2_runs(self):
        self.assertEqual(self.conf()["config_version"], 2, "precondition: harness default")
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ok ", done.stdout)


class A2Migrate(ConfigSandbox):
    """V4: `actl migrate` on a T-shaped file."""

    def test_a2_t_shaped_file_migrates_and_keeps_what_it_does_not_know(self):
        """**m2**: migrate deletes `land` → red; **m5**: not idempotent → second run red."""
        self.set_conf(T_SHAPED)
        done = self.actl("migrate")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        conf = self.conf()
        self.assertEqual(conf["config_version"], 2)
        self.assertEqual(conf["tests"], {"adapter": "unittest"})
        self.assertEqual(conf["rules"], {"sections": {"worker": ["§1", "§3"]}})
        self.assertEqual(conf["land"], T_SHAPED["land"])
        self.assertEqual(conf[RETIRED_KEY], T_SHAPED[RETIRED_KEY])
        self.assertEqual(conf["hard_block"]["paths"], ["docs/DECISIONS.md"])
        for part in ("roles_dir", "memory/role", "land", RETIRED_KEY):
            self.assertIn(part, done.stdout)
        with open(self.config, encoding="utf-8") as handle:
            text = handle.read()
        self.assertTrue(text.endswith("}\n"))
        self.assertIn('\n  "port": 18905', text, "indent 2")
        order = [key for key in conf if key in T_SHAPED]
        self.assertEqual(order, list(T_SHAPED), "key order kept")

        once = digest(self.config)
        again = self.actl("migrate")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertEqual(digest(self.config), once)
        self.assertTrue("0 changes" in again.stdout or "nothing" in again.stdout, again.stdout)

    def test_a2_invalid_json_is_refused_and_untouched(self):
        self.write("board/config.json", "{")
        before = digest(self.config)
        done = self.actl("migrate")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(digest(self.config), before)


class A3Doctor(ConfigSandbox):
    """V5: `actl doctor` rows."""

    def test_a3_data_shape_rows(self):
        """**m3**: doctor rc 0 with error rows → red."""
        self.write("reports/inbox/acked.jsonl", '{"id": "5-x"}\n')
        os.makedirs(os.path.join(self.repo, "scripts", "control"))
        missing = os.path.join(self.repo, "scripts", "control", "guard-main.sh")
        self.write(".claude/settings.json", json.dumps({"hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": "sh %s" % missing}]}]}}))
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        for parts in (("acked.jsonl", "actl inbox migrate"),
                      (RETIRED_DIR, "retired"),
                      ("guard-main.sh", "remove this hook entry from .claude/settings.json by hand",
                       "SessionStart -> sh %s/scripts/session-hook.sh"
                       % os.path.realpath(self.keepdag_home))):
            hits = [line for line in lines if all(part in line for part in parts)]
            self.assertEqual(len(hits), 1, "%s in\n%s" % (parts, done.stdout))
        self.assertNotIn("actl hooks", done.stdout)

    def test_a3_clean_version_2_has_no_rows(self):
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for part in ("acked.jsonl", "actl inbox migrate", "retired", "guard-main.sh",
                     "actl hooks install", "actl migrate"):
            self.assertNotIn(part, done.stdout)

    def test_a3_version_1_row(self):
        self.edit_conf(config_version=None)
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("actl migrate", done.stdout)


class T101Acceptance(ConfigSandbox):
    """#101 acceptance 8: doctor names a devloop.notify that is neither null nor a non-empty string."""

    def test_notify_5_is_an_error_row(self):
        self.edit_conf(devloop={"release": "sh x", "notify": 5})
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        rows = [line for line in done.stdout.splitlines() if "devloop.notify" in line]
        self.assertEqual(len(rows), 1, done.stdout)
        self.assertTrue(rows[0].startswith("error:"), rows[0])
        # control on the same setup: a valid command gives no row about it
        self.edit_conf(devloop={"release": "sh x", "notify": "echo hi"})
        done = self.actl("doctor")
        self.assertNotIn("devloop.notify", done.stdout + done.stderr)


class T160Acceptance(ConfigSandbox):
    """#160 acceptance 1-3: doctor warns once when devloop.notify is absent or null, exit code
    unchanged; controls (a command, and 5) unchanged. Expected texts from the ticket, not the code."""

    FORBIDDEN = ("devloop.release", "repair", "retired", "actl migrate", "actl hooks", "hard_block",
                 "acked.jsonl", "guard-main.sh")

    def notify_lines(self, done):
        return [line for line in (done.stdout + "\n" + done.stderr).splitlines()
                if "devloop.notify" in line]

    def assert_warns(self, devloop, label):
        self.edit_conf(devloop=devloop)
        done = self.actl("doctor")
        rows = self.notify_lines(done)
        self.assertEqual(len(rows), 1, "%s: want one devloop.notify line\n%s%s" % (
            label, done.stdout, done.stderr))
        self.assertTrue(rows[0].startswith("warning: "), rows[0])
        self.assertIn("devloop.notify is not set", rows[0])
        for text in self.FORBIDDEN:
            self.assertNotIn(text, rows[0], "%s: new row names %r" % (label, text))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_doctor_warns_when_notify_is_absent(self):
        self.assert_warns({"release": "sh x"}, "absent")

    def test_doctor_warns_when_notify_is_null(self):
        self.assert_warns({"release": "sh x", "notify": None}, "null")

    def test_controls_command_and_5_unchanged(self):
        # the positive request on the same setup: a warning must appear for absent first
        self.assert_warns({"release": "sh x"}, "absent")
        self.edit_conf(devloop={"release": "sh x", "notify": "echo hi"})
        done = self.actl("doctor")
        self.assertEqual(self.notify_lines(done), [], done.stdout + done.stderr)
        self.edit_conf(devloop={"release": "sh x", "notify": 5})
        done = self.actl("doctor")
        rows = self.notify_lines(done)
        self.assertEqual(len(rows), 1, done.stdout + done.stderr)
        self.assertTrue(rows[0].startswith("error:"), rows[0])


class DoctorHardBlockDirsSilence(ConfigSandbox):
    """hard_block.dirs empty or absent: doctor and check stay silent about it."""

    def test_empty_or_absent_dirs_no_row(self):
        for hard_block in ({"paths": [], "dirs": [], "patterns": []}, {"paths": []}):
            self.edit_conf(hard_block=hard_block)
            done = self.actl("doctor")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn("hard_block.dirs", done.stdout + done.stderr)

    def test_check_silent_with_dirs(self):
        self.edit_conf(hard_block={"paths": [], "dirs": ["fixtures/prod"], "patterns": []})
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("hard_block.dirs", done.stdout + done.stderr)


class A4Keys(ConfigSandbox):
    """Known keys are typed; unknown keys show only in doctor / migrate (#185); missing keys are silent."""

    def test_a4_wrong_type_is_rc_2_naming_key_type_value(self):
        """**m4**: check skips the type table → rc 0, red."""
        self.edit_conf(port="abc")
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        for part in ("port", "int", "abc"):
            self.assertIn(part, done.stderr)

    def test_185_a3_unknown_key_is_silent_outside_doctor_never_rc(self):
        """#185 A3 (was: one warning per call — T keeps 4 legacy keys through §7, so every
        command was noisy). `check` says nothing about unknown keys; `actl doctor` still names
        them; a newer config_version is still refused.
        **m**: put the unknown-key write back in cmd_check → the 'unknown top-level key' line
        shows up in `ticket list`, red."""
        self.edit_conf(zzz_unknown=1)
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ok ", done.stdout, "check runs normally")
        self.assertEqual([line for line in (done.stdout + done.stderr).splitlines()
                          if "unknown top-level key" in line or "zzz_unknown" in line], [],
                         done.stderr)
        self.edit_conf(config_version=3)
        newer = self.actl("check")
        self.assertEqual(newer.returncode, 2, newer.stdout + newer.stderr)
        self.edit_conf(config_version=2)
        doctor = self.actl("doctor")
        self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)
        self.assertTrue([line for line in doctor.stdout.splitlines()
                         if "zzz_unknown" in line and "possibly retired" in line], doctor.stdout)

    def test_a4_clean_sandbox_says_nothing(self):
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("config_version", done.stderr)
        self.assertNotIn("unknown", done.stderr)

    def test_a4_missing_optional_keys_are_silent(self):
        self.set_conf({"config_version": 2, "port": 0})
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("warning", done.stderr)
        self.assertNotIn("config_version", done.stderr)


class T219Acceptance(ConfigSandbox):
    """#219: `actl init` writes a starter devloop.agents built from the accounts registry;
    `actl init --print-agents` prints it and writes nothing. Expected strings and STARTER are the
    ticket's; registries are written raw here."""

    def _starter(self):
        """D-116: one shared chain, one accounts entry, no effort (efforts are devloop.roles)."""
        return {"default": [{"accounts": ["agy/g1", "claude/a1", "codex/c1"], "model": {"claude": "opus"}}]}

    ROLES_BLOCK = {"creator": {"effort": "xhigh"}, "worker": {"effort": "medium"},
                   "worker_simple": {"effort": "medium", "model": "sonnet"}, "verifier": {"effort": "medium"},
                   "verifier_simple": {"effort": "medium", "model": "sonnet"}, "reviewer": {"effort": "medium"},
                   "fixer": {"effort": "medium"}, "merger": {"effort": "medium"}, "consolidator": {"effort": "medium"},
                   "consolidator_peer": {"effort": "medium"}}

    def _account(self, reg, ident, body):
        folder = os.path.join(reg, *ident.split("/"))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "account.json"), "w", encoding="utf-8") as handle:
            handle.write(body if isinstance(body, str) else json.dumps(body))

    def _registry_r(self):
        reg = os.path.join(self.home, "registry-r")
        self._account(reg, "claude/a1", {"cli": "claude", "kind": "login", "priority": 10})
        # D-113: a non-claude account enters the starter only with its registry model
        self._account(reg, "agy/g1", {"cli": "agy", "kind": "login", "priority": 10, "model": "g-pro"})
        self._account(reg, "codex/c1", {"cli": "codex", "kind": "api_key", "priority": 20,
                                        "model": "gpt-x"})
        self._account(reg, "codex/nomodel", {"cli": "codex", "kind": "api_key", "priority": 30})
        self._account(reg, "agy/off", {"cli": "agy", "kind": "login", "priority": 5,
                                       "enabled": False})
        self._account(reg, "claude/bad", "not json")
        return reg

    def _fresh(self, name):
        fresh = os.path.join(self.home, name)
        os.makedirs(fresh)
        self.git("init", "-q", cwd=fresh)
        return fresh

    def _init(self, fresh, reg, *flags):
        return self.actl("-C", fresh, "init", *flags, cwd=self.home, KEEPDAG_ROOT="",
                         KEEPDAG_ACCOUNTS_DIR=reg)

    def _load(self, path):
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def _today_defaults(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "t219_project_config", os.path.join(ROOT, "scripts", "project_config.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.defaults()

    def test_items_2_3_init_writes_the_starter_block(self):
        reg = self._registry_r()
        fresh = self._fresh("fresh")
        done = self._init(fresh, reg)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        path = os.path.join(fresh, "board", "config.json")
        conf = self._load(path)
        # item 2: today's keys plus devloop.agents = STARTER, nothing else under devloop
        self.assertIn("devloop", conf, "init wrote no devloop key")
        self.assertEqual(conf["devloop"], {"agents": self._starter(), "roles": self.ROLES_BLOCK})
        self.assertEqual(conf["config_version"], 2)
        self.assertEqual(conf["tests"], {"adapter": "unittest"})
        self.assertEqual(conf["hard_block"], {"paths": [], "dirs": [], "patterns": []})
        rest = {k: v for k, v in conf.items() if k != "devloop"}
        self.assertEqual(rest, self._today_defaults())
        check = subprocess.run([sys.executable, self.script("scripts/project_config.py"),
                                "check", fresh], env=self.env(), capture_output=True,
                               text=True, timeout=TIMEOUT)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertEqual(check.stderr, "")
        # item 3: exactly two stdout lines
        keepdag_home = os.path.realpath(self.keepdag_home)
        line = ("devloop.agents: written as the shared chain devloop.agents.default, which every role "
                "runs (efforts and the simple tickets' model in devloop.roles), from the accounts in %s: "
                "agy/g1, claude/a1, codex/c1 (they run through KeepDAG's adapters in "
                "%s/devloop/adapters; do not copy another project's agent wrappers)"
                % (os.path.abspath(reg), keepdag_home))
        self.assertEqual(done.stdout, os.path.realpath(path) + "\n" + line + "\n")
        # item 2: the chain devloop reads from it
        loop = os.path.join(ROOT, "devloop")
        if loop not in sys.path:
            sys.path.insert(0, loop)
        from unittest import mock
        with mock.patch.dict(os.environ, {"KEEPDAG_ACCOUNTS_DIR": reg}):
            from core import config as core_config
            fresh_cfg = core_config.Config(fresh)
            chain = fresh_cfg.agent_chain("worker")
            simple = fresh_cfg.agent_chain("worker_simple")
            creator = fresh_cfg.agent_chain("creator")
        self.assertEqual(len(chain), 3, chain)
        # D-116: the simple role runs the same accounts with claude on sonnet; the opener at xhigh
        # and without Edit
        self.assertIn(("--model", "sonnet"), list(zip(simple[1], simple[1][1:])), simple)
        self.assertEqual([c[1:3] for c in simple], [c[1:3] for c in chain])
        self.assertIn(("--effort", "xhigh"), list(zip(creator[1], creator[1][1:])), creator)
        self.assertNotIn("Edit", creator[1])
        self.assertIn("Edit", chain[1])
        expect = [["--account", "agy/g1"], ["--account", "claude/a1"], ["--account", "codex/c1"]]
        self.assertEqual([list(c[1:3]) for c in chain], expect)
        for argv, (_, ident) in zip(chain, expect):
            self.assertEqual(os.path.basename(os.path.dirname(argv[0])), "adapters", argv[0])
            pairs = list(zip(argv, argv[1:]))
            self.assertEqual(("--model", "opus") in pairs, ident == "claude/a1", argv)

    def test_item_4_init_without_any_account_writes_today_config(self):
        reg = os.path.join(self.home, "no-such-registry")
        fresh = self._fresh("fresh")
        done = self._init(fresh, reg)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        path = os.path.join(fresh, "board", "config.json")
        conf = self._load(path)
        self.assertNotIn("devloop", conf)
        self.assertEqual(conf, self._today_defaults())
        line = ("devloop.agents: not written: no account in %s; add accounts with actl accounts "
                "add <cli> <name> --kind login|api_key, then run actl init --print-agents for a "
                "block to paste (agents run through KeepDAG's adapters; do not copy another "
                "project's agent wrappers)" % os.path.abspath(reg))
        self.assertEqual(done.stdout, os.path.realpath(path) + "\n" + line + "\n")

    def test_item_5_print_agents_writes_nothing(self):
        reg = self._registry_r()
        out = json.dumps(self._starter(), indent=2) + "\n"
        # (a) fresh repository without board/config.json
        fresh = self._fresh("fresh")
        done = self._init(fresh, reg, "--print-agents")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout, out)
        self.assertEqual(done.stderr, "paste this block into board/config.json as devloop.agents "
                                      "(nothing was written)\n")
        self.assertFalse(os.path.exists(os.path.join(fresh, "board", "config.json")))
        self.assertFalse(os.path.exists(os.path.join(fresh, "board")))
        # a project whose board/config.json has no devloop.agents
        self.assertNotIn("agents", self.conf().get("devloop", {}))
        before = digest(self.config)
        plain = self.actl("init", "--print-agents", KEEPDAG_ACCOUNTS_DIR=reg)
        self.assertEqual(plain.returncode, 0, plain.stdout + plain.stderr)
        self.assertEqual(plain.stdout, out)
        self.assertEqual(plain.stderr, "paste this block into board/config.json as devloop.agents "
                                       "(nothing was written)\n")
        self.assertEqual(digest(self.config), before)
        # (b) a project that already has devloop.agents
        self.edit_conf(devloop={"agents": {"worker": [["x"]]}})
        before = digest(self.config)
        has = self.actl("init", "--print-agents", KEEPDAG_ACCOUNTS_DIR=reg)
        self.assertEqual(has.returncode, 0, has.stdout + has.stderr)
        self.assertEqual(has.stdout, out)
        self.assertEqual(has.stderr, "board/config.json already has devloop.agents: paste the "
                                     "parts you want (nothing was written)\n")
        self.assertEqual(digest(self.config), before)

    def test_item_6_print_agents_reads_the_project_registry(self):
        reg2 = os.path.join(self.home, "registry-r2")
        self._account(reg2, "claude/z9", {"cli": "claude", "kind": "login"})
        self.edit_conf(devloop={"accounts_dir": reg2})
        before = digest(self.config)
        env = self.env(KEEPDAG_ACCOUNTS_DIR=None)
        self.assertNotIn("KEEPDAG_ACCOUNTS_DIR", env)
        done = self.actl("init", "--print-agents", KEEPDAG_ACCOUNTS_DIR=None)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        block = json.loads(done.stdout)
        self.assertEqual(list(block), list(self._starter()))
        entries = [entry for chain in block.values() for entry in chain]
        self.assertEqual(len(entries), 1)
        for entry in entries:
            self.assertEqual(entry["accounts"], ["claude/z9"], entry)
        self.assertEqual(digest(self.config), before)

    def test_item_7_print_agents_without_a_usable_account(self):
        reg = os.path.join(self.home, "registry-dead")
        self._account(reg, "agy/off", {"cli": "agy", "kind": "login", "priority": 5,
                                       "enabled": False})
        self._account(reg, "claude/bad", "not json")
        fresh = self._fresh("fresh")
        done = self._init(fresh, reg, "--print-agents")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertEqual(done.stderr, "project_config: no account in %s to build devloop.agents "
                                      "from: add one with actl accounts add <cli> <name> --kind "
                                      "login|api_key\n" % os.path.abspath(reg))
        self.assertFalse(os.path.exists(os.path.join(fresh, "board")))

    def test_item_8_init_refuses_an_existing_config(self):
        reg = self._registry_r()
        for agents in (None, {"worker": [["x"]]}):
            with self.subTest(agents=agents):
                self.edit_conf(devloop=None if agents is None else {"agents": agents})
                before = digest(self.config)
                done = self.actl("init", KEEPDAG_ACCOUNTS_DIR=reg)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertEqual(digest(self.config), before)
                self.assertEqual(done.stderr, "project_config: %s exists - actl init writes a new "
                                              "project only; see actl doctor, or actl init "
                                              "--print-agents for a starter devloop.agents block "
                                              "to paste\n" % os.path.realpath(self.config))


class A5DogfoodAndInit(ConfigSandbox):

    def test_a5_a_own_config_is_version_2_and_runs(self):
        """Static: the committed board/config.json of this tree. `KEEPDAG_ROOT` pins the root to this
        tree — the cwd rule from a ticket worktree yields the main repo, a different file."""
        with open(os.path.join(ROOT, "board", "config.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["config_version"], 2)
        env = self.env(KEEPDAG_ROOT=ROOT)
        check = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "project_config.py"),
                                "check", "."], cwd=ROOT, env=env, capture_output=True,
                               text=True, timeout=TIMEOUT)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        listed = subprocess.run(["sh", "bin/actl", "check"], cwd=ROOT,
                                env=env, capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(listed.returncode, 0, listed.stdout + listed.stderr)

    def test_a5_init_in_a_fresh_git_dir(self):
        fresh = os.path.join(self.home, "fresh")
        os.makedirs(fresh)
        self.git("init", "-q", cwd=fresh)
        env = {"KEEPDAG_ROOT": "", "KEEPDAG_ACCOUNTS_DIR": os.path.join(self.home, "no-registry")}
        done = self.actl("-C", fresh, "init", cwd=self.home, **env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        path = os.path.join(fresh, "board", "config.json")
        with open(path, encoding="utf-8") as handle:
            conf = json.load(handle)
        self.assertEqual(conf["config_version"], 2)
        self.assertEqual(conf["tests"]["adapter"], "unittest")
        self.assertEqual(conf["hard_block"], {"paths": [], "dirs": [], "patterns": []})
        check = subprocess.run([sys.executable, self.script("scripts/project_config.py"),
                                "check", fresh], env=self.env(), capture_output=True,
                               text=True, timeout=TIMEOUT)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertEqual(check.stderr, "")
        before = digest(path)
        again = self.actl("-C", fresh, "init", cwd=self.home, **env)
        self.assertEqual(again.returncode, 2, again.stdout + again.stderr)
        self.assertEqual(digest(path), before)


class DoctorAgentRowsUnit(unittest.TestCase):
    """devloop/doctor.py's agent_rows / program_problem on a temp project, PATH passed in."""

    def setUp(self):
        import tempfile
        sys.path.insert(0, os.path.join(ROOT, "devloop"))
        import doctor
        self.doctor = doctor
        self.root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.root)
        # agent_rows reads the accounts registry: never the real home's (D-128, core/userdir.py)
        env = mock.patch.dict(os.environ, {"KEEPDAG_ACCOUNTS_DIR": os.path.join(self.root, "registry")})
        env.start()
        self.addCleanup(env.stop)
        self.bin = os.path.join(self.root, "bin")
        os.makedirs(os.path.join(self.root, "board"))
        os.makedirs(self.bin)
        with open(os.path.join(self.bin, "claude"), "w") as handle:
            handle.write("#!/bin/sh\n")
        os.chmod(os.path.join(self.bin, "claude"), 0o755)

    def all_rows(self, agents, before=(), roles=None):
        with open(os.path.join(self.root, "board", "config.json"), "w") as handle:
            json.dump({"devloop": dict({"agents": agents}, **({"roles": roles} if roles else {}))}, handle)
        return self.doctor.agent_rows(self.root, list(before), self.bin)

    def rows(self, agents, before=()):
        """The rows but the per-role info rows (test_role_rows reads those)."""
        return [r for r in self.all_rows(agents, before) if r[0] != "info"]

    def test_role_rows_name_the_chain_and_its_model_and_effort(self):
        """D-116: one info row per role: the shared chain or its own, with model and effort."""
        rows = self.all_rows({"consolidator": [["claude", "-p", "--model", "fable"], ["claude", "-p", "--model", "opus"]],
                              "worker_simple": []}, roles={"worker": {"effort": "high"}})
        self.assertEqual([r[1] for r in rows if r[0] == "info"], [
            "devloop.agents: creator runs the shared chain (devloop.agents.default) (model opus, effort xhigh)",
            "devloop.agents: worker runs the shared chain (devloop.agents.default) (model opus, effort high)",
            "devloop.agents: worker_simple runs the shared chain (devloop.agents.default) (model opus, effort high)",
            "devloop.agents: verifier runs the shared chain (devloop.agents.default) (model opus, effort medium)",
            "devloop.agents: verifier_simple runs the shared chain (devloop.agents.default) (model sonnet, "
            "effort medium)",
            "devloop.agents: reviewer runs the shared chain (devloop.agents.default) (model opus, effort medium)",
            "devloop.agents: fixer runs the shared chain (devloop.agents.default) (model opus, effort medium)",
            "devloop.agents: merger runs the shared chain (devloop.agents.default) (model opus, effort medium)",
            "devloop.agents: consolidator runs its own chain (model fable, opus, effort -)",
            "devloop.agents: consolidator_peer runs the shared chain (devloop.agents.default) (model opus, "
            "effort medium)"])
        rows = self.all_rows({"worker": [["claude", "-p", "--model", "w"]], "worker_simple": None})
        self.assertIn(("info", "devloop.agents: worker_simple runs worker's own chain (it is set to [] or null) "
                               "(model w, effort -)", None), rows)

    def test_a_broken_shared_chain_is_one_error_row(self):
        rows = self.all_rows({"default": [["claude", "-p"]]})
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("devloop.agents.default[0]", rows[0][1])

    def test_defaults_with_claude_on_path_give_no_row(self):
        self.assertEqual(self.rows({}), [])

    def test_one_row_per_program_naming_roles_in_role_order(self):
        m = ["--model", "m"]
        rows = self.rows({"fixer": [["nope-cli"] + m], "worker": [["nope-cli", "-p"] + m],
                          "verifier": [["nope-cli"] + m, ["other-cli"] + m]})
        self.assertEqual([(r[0], r[1]) for r in rows], [
            ("error", "agent command nope-cli is not on PATH (devloop.agents: worker, verifier, fixer)"),
            ("error", "agent command other-cli is not on PATH (devloop.agents: verifier)")])
        self.assertTrue(all(r[2] for r in rows))

    def test_files_relative_to_root_absolute_and_directories(self):
        os.makedirs(os.path.join(self.root, "board", "dir.sh"))
        good = os.path.join(self.root, "good.sh")
        with open(good, "w") as handle:
            handle.write("#!/bin/sh\n")
        os.chmod(good, 0o755)
        check = self.doctor.program_problem
        self.assertIsNone(check(["./good.sh"], self.root, self.bin))
        self.assertIsNone(check([good], "/", self.bin))
        self.assertEqual(check(["board/dir.sh"], self.root, self.bin)[1],
                         "agent command board/dir.sh is not executable")
        self.assertEqual(check(["board/none.sh"], self.root, self.bin)[1],
                         "agent command board/none.sh does not exist")

    def test_an_error_row_before_stops_the_check(self):
        rows = self.rows({"worker": [["nope-cli"]]}, before=[("error", "x", None)])
        self.assertEqual(rows, [self.doctor.NOT_CHECKED])

    def test_a_command_without_model_is_one_error_row(self):
        """D-113: every agent command names its model; doctor says which command and the fix."""
        rows = self.rows({"worker": [["claude", "-p"]]})
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0][0], "error")
        self.assertIn("devloop.agents.worker[0]", rows[0][1])
        self.assertIn('["claude", "-p"] names no model', rows[0][1])
        self.assertIn('add "--model", "<name>"', rows[0][1])
        self.assertEqual(self.rows({"worker": [["claude", "-p", "--model", "opus"]]}), [])
        self.assertEqual(len([r for r in self.all_rows({"worker": [["claude", "-p", "--model", "opus"]]})
                              if r[0] == "info"]), 10)


class T184CoexistenceAndRelease(ConfigSandbox):
    """#184: the retired control dir (RETIRED_DIR) is a warning during the coexistence window.
    devloop: a project without `devloop.release` is an error row (`actl run` refuses to start)."""

    def rows(self, done, *parts):
        return [line for line in done.stdout.splitlines() if all(part in line for part in parts)]

    def test_a1_retired_dir_alone_is_a_warning_naming_step_5(self):
        """**m**: severity back to error → rc 1 and no 'warning:' row, red."""
        os.makedirs(os.path.join(self.repo, "scripts", "control"))
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        hits = self.rows(done, RETIRED_DIR + "/", "§7 step 5")
        self.assertEqual(len(hits), 1, done.stdout)
        self.assertTrue(hits[0].startswith("warning: "), hits[0])

    def test_a2_a_project_without_a_release_command_is_an_error(self):
        conf = self.conf()
        conf.pop("devloop", None)
        self.write("board/config.json", json.dumps(conf))
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        hits = self.rows(done, "devloop.release")
        self.assertEqual(len(hits), 1, done.stdout)
        self.assertTrue(hits[0].startswith("error: "), hits[0])


class T5Acceptance(ConfigSandbox):
    """#5 items 1-3: a non-empty hard_block.dirs gives one doctor warning row, rc stays 0."""

    def test_non_empty_dirs_is_one_warning_row_and_rc_0(self):
        conf = self.conf()
        hard_block = conf.setdefault("hard_block", {})
        hard_block["dirs"] = ["fixtures/prod", "/srv/shared"]
        self.set_conf(conf)
        done = self.actl("doctor")
        hits = [line for line in done.stdout.splitlines()
                if all(part in line for part in ("hard_block.dirs", "hard_block.paths",
                                                 "CLAUDE.md"))]
        self.assertEqual(len(hits), 1, done.stdout + done.stderr)
        self.assertTrue(hits[0].startswith("warning: "), hits[0])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class T214Acceptance(ConfigSandbox):
    """#214 items 2-6 and 8: `actl doctor` names each devloop.agents program that cannot start.
    Expected strings come from the ticket text, never from the implementation."""

    def _devloop(self, **values):
        conf = self.conf()
        loop = dict(conf.get("devloop") or {})
        loop.update(values)
        conf["devloop"] = loop
        self.set_conf(conf)

    def _doctor(self, **extra):
        done = self.actl("doctor", **extra)
        return done, done.stdout.splitlines()

    @staticmethod
    def _starting(lines, prefix):
        return [i for i, line in enumerate(lines) if line.startswith(prefix)]

    FIX = "  -> fix: "

    @classmethod
    def _text(cls, line):
        """A row is one line; the part before '  -> fix: ' is its text."""
        return line.split(cls.FIX, 1)[0]

    @classmethod
    def _fix(cls, line):
        return line.split(cls.FIX, 1)[1] if cls.FIX in line else ""

    def _assert_one_row_with_fix(self, done, lines, prefix):
        hits = self._starting(lines, prefix)
        self.assertEqual(len(hits), 1, "want one row %r in\n%s%s" % (prefix, done.stdout, done.stderr))
        row = lines[hits[0]]
        self.assertTrue(self._fix(row).strip(), "row %r has no fix on its line:\n%s" % (prefix, done.stdout))
        return row

    def test_item2_missing_absent_and_non_executable_programs(self):
        os.makedirs(os.path.join(self.repo, "board", "agents"), exist_ok=True)
        plain = os.path.join(self.repo, "board", "agents", "plain.sh")
        with open(plain, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nexit 0\n")
        os.chmod(plain, 0o644)
        self._devloop(agents={"worker": [["keepdag-no-such-cli", "-p", "--model", "m"]],
                              "verifier": [["board/agents/missing.sh", "--model", "m"]],
                              "reviewer": [["board/agents/plain.sh", "--model", "m"]]})
        done, lines = self._doctor()
        for prefix in (
                "error: agent command keepdag-no-such-cli is not on PATH (devloop.agents: worker)",
                "error: agent command board/agents/missing.sh does not exist (devloop.agents: verifier)",
                "error: agent command board/agents/plain.sh is not executable (devloop.agents: reviewer)"):
            self._assert_one_row_with_fix(done, lines, prefix)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        # control on the same sandbox: the file made executable gives no row naming it
        os.chmod(plain, 0o755)
        done, lines = self._doctor()
        self._assert_one_row_with_fix(
            done, lines,
            "error: agent command board/agents/missing.sh does not exist (devloop.agents: verifier)")
        self.assertEqual([line for line in lines if "plain.sh" in line], [], done.stdout)

    def test_item2_one_row_per_program_naming_roles_in_order(self):
        self._devloop(agents={"fixer": [["keepdag-no-such-cli", "--model", "m"]],
                              "creator": [["keepdag-no-such-cli", "-x", "--model", "m"]],
                              "verifier": [["keepdag-no-such-cli", "--model", "m"]]})
        done, lines = self._doctor()
        hits = [line for line in lines if "keepdag-no-such-cli" in line]
        self.assertEqual([self._text(line) for line in hits],
                         ["error: agent command keepdag-no-such-cli is not on PATH "
                          "(devloop.agents: creator, verifier, fixer)"], done.stdout)
        self.assertTrue(self._fix(hits[0]).strip(), "no fix on the row's line:\n%s" % done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item3_adapter_account_without_its_cli(self):
        registry = os.path.join(self.home, "registry")
        os.makedirs(os.path.join(registry, "codex", "c1"))
        with open(os.path.join(registry, "codex", "c1", "account.json"), "w", encoding="utf-8") as handle:
            json.dump({"cli": "codex", "kind": "login"}, handle)
        self._devloop(accounts_dir=registry, agents={"fixer": {"accounts": ["codex/*"], "model": "gpt-x"}})
        only_bin = os.path.join(self.home, "only-bin")
        os.makedirs(only_bin)
        for program in ("python3", "git", "sh"):
            found = shutil.which(program)
            self.assertIsNotNone(found, "precondition: %s on PATH" % program)
            os.symlink(found, os.path.join(only_bin, program))
        for util in ("dirname", "readlink", "head", "tr", "basename", "env", "uname",
                     "mkdir", "rm", "cp", "mv", "ls", "cat", "grep", "sed", "wc"):
            found = shutil.which(util)
            if found:
                os.symlink(found, os.path.join(only_bin, util))
        path = os.pathsep.join([self.stub_bin, only_bin])
        self.assertIsNone(shutil.which("codex", path=path), "precondition: no codex on the test PATH")
        done, lines = self._doctor(PATH=path, KEEPDAG_ACCOUNTS_DIR=registry)
        self._assert_one_row_with_fix(
            done, lines,
            "error: account codex/c1 needs a codex program on PATH besides the adapter "
            "(devloop.agents: fixer)")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item4_accounts_entry_selecting_nothing_warns(self):
        registry = os.path.join(self.home, "empty-registry")
        os.makedirs(registry)
        self._devloop(accounts_dir=registry,
                      agents={"worker": [{"accounts": ["agy/*"]}, ["claude", "-p", "--model", "m"]]})
        done, lines = self._doctor(KEEPDAG_ACCOUNTS_DIR=registry)
        hits = [i for i, line in enumerate(lines) if "devloop.agents.worker" in line]
        self.assertEqual(len(hits), 1, done.stdout + done.stderr)
        row = lines[hits[0]]
        self.assertTrue(row.startswith("warning: devloop.agents.worker: the accounts entry "
                                       '["agy/*"] selects no account in '), row)
        self.assertIn(os.path.basename(registry), self._text(row))
        self.assertIn("actl accounts list", self._fix(row), "fix on the row's line: %r" % row)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_item4_chain_left_empty_is_one_error_and_no_warning(self):
        registry = os.path.join(self.home, "empty-registry")
        os.makedirs(registry)
        self._devloop(accounts_dir=registry, agents={"worker": {"accounts": ["agy/*"]}})
        done, lines = self._doctor(KEEPDAG_ACCOUNTS_DIR=registry)
        errors = [line for line in lines if line.startswith("error: ") and "selects no command" in line]
        self.assertEqual(len(errors), 1, done.stdout + done.stderr)
        warnings = [line for line in lines
                    if line.startswith("warning: ") and "devloop.agents.worker" in line]
        self.assertEqual(warnings, [], done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item5_error_above_means_agents_not_checked(self):
        self._devloop(notify=5, agents={"worker": [["keepdag-no-such-cli", "-p"]]})
        done, lines = self._doctor()
        self.assertEqual(
            [self._text(line) for line in lines if "devloop.agents not checked" in line],
            ["warning: devloop.agents not checked: fix the errors above first"], done.stdout)
        self.assertEqual([line for line in lines if "keepdag-no-such-cli" in line], [], done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item6_devloop_settings_that_do_not_load(self):
        self._devloop(machine_slots=0, agents={"worker": [["keepdag-no-such-cli", "-p"]]})
        done, lines = self._doctor()
        rows = [line for line in lines if "devloop.machine_slots" in line]
        self.assertEqual(len(rows), 1, done.stdout + done.stderr)
        self.assertTrue(rows[0].startswith("error: "), rows[0])
        self.assertEqual([line for line in lines if "keepdag-no-such-cli" in line], [], done.stdout)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_item8_help_line(self):
        with open(os.path.join(ROOT, "bin", "actl"), encoding="utf-8") as handle:
            actl = handle.read().splitlines()
        help_rows = [line for line in actl
                     if line.strip().split(" ")[:1] == ["doctor"] and "devloop/doctor.py" in line]
        self.assertEqual(len(help_rows), 1, "bin/actl help line for doctor naming devloop/doctor.py")


class T170Acceptance(ConfigSandbox):
    """#170 B4-B6: A no longer knows flaky_threshold, flaky_auto_ticket, routing, unit_cmd,
    regression, regression_auto_ticket; doctor calls them possibly retired, check is silent."""

    GONE = ("flaky_threshold", "flaky_auto_ticket", "routing", "unit_cmd", "regression",
            "regression_auto_ticket")

    def test_b4_schema_has_no_row_for_the_six_keys(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import project_config
        keys = [key for key, _, _ in project_config.SCHEMA]
        self.assertTrue(keys, "precondition: SCHEMA has rows")
        hits = sorted(key for key in keys for gone in self.GONE
                      if key == gone or key.startswith(gone + "."))
        self.assertEqual(hits, [])
        self.assertEqual(project_config.CURRENT_VERSION, 2)

    def test_b5_doctor_calls_each_key_possibly_retired_once(self):
        self.edit_conf(flaky_threshold=3, flaky_auto_ticket=False, routing={"implement": "opus"},
                       unit_cmd="make test", regression={"rerun_cmd": "make test"},
                       regression_auto_ticket=False)
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        counts = {key: len([line for line in lines
                            if "key '%s'" % key in line and "possibly retired" in line])
                  for key in self.GONE}
        self.assertEqual(counts, {key: 1 for key in self.GONE}, done.stdout)

    def test_b6_check_ignores_wrongly_typed_values_of_the_six_keys(self):
        self.edit_conf(routing="opus", unit_cmd=5, flaky_threshold="three", flaky_auto_ticket="no",
                       regression=[], regression_auto_ticket=1)
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for key in self.GONE:
            self.assertNotIn("'%s'" % key, done.stderr)


class T215Acceptance(ConfigSandbox):
    """#215: `actl doctor` names the KeepDAG commit it runs from and warns when that
    checkout is behind its upstream. Drives `sh <clone>/bin/actl doctor` on a clone of the tree
    under test; expected texts come from the ticket, never from the code."""

    STAMP = "keepdag-fetched"

    def _git(self, cwd, *args):
        done = subprocess.run(["git", *args], cwd=cwd, env=self.env(), capture_output=True,
                              text=True, timeout=TIMEOUT)
        self.assertEqual(done.returncode, 0, "git %s: %s" % (" ".join(args), done.stderr[-500:]))
        return done.stdout.strip()

    def _fixture(self):
        """origin.git (bare, branch main at the tree's HEAD) and clone `a` tracking origin/main."""
        base = os.path.join(self.home, "t215")
        os.makedirs(base)
        self.bare = os.path.join(base, "origin.git")
        self._git(base, "clone", "-q", "--bare", ROOT, self.bare)
        head = self._git(ROOT, "rev-parse", "HEAD")
        self._git(self.bare, "update-ref", "refs/heads/main", head)
        self._git(self.bare, "symbolic-ref", "HEAD", "refs/heads/main")
        self.clone = os.path.join(base, "a")
        self._git(base, "clone", "-q", self.bare, self.clone)
        self.real = os.path.realpath(self.clone)
        self.stamp = os.path.join(self.clone, ".git", self.STAMP)

    def _push_one(self):
        """One more commit on origin.git's main, made without touching `a`."""
        tip = self._git(self.bare, "rev-parse", "refs/heads/main")
        tree_sha = self._git(self.bare, "rev-parse", tip + "^{tree}")
        new = self._git(self.bare, "commit-tree", tree_sha, "-p", tip, "-m", "upstream moves")
        self._git(self.bare, "update-ref", "refs/heads/main", new)
        return new

    def _doctor(self, home=None):
        return subprocess.run(["sh", os.path.join(home or self.clone, "bin", "actl"), "doctor"],
                              cwd=self.repo, env=self.env(), capture_output=True, text=True,
                              timeout=TIMEOUT)

    def _rows(self, done, part):
        return [line for line in done.stdout.splitlines() if part in line]

    def _age_stamp(self, seconds=700):
        self.assertTrue(os.path.exists(self.stamp), "stamp %s missing" % self.STAMP)
        old = os.path.getmtime(self.stamp) - seconds
        os.utime(self.stamp, (old, old))
        return old

    def test_first_line_names_the_commit_and_no_behind_row_when_up_to_date(self):
        self._fixture()
        sha12 = self._git(self.clone, "rev-parse", "HEAD")[:12]
        done = self._doctor()
        lines = done.stdout.splitlines()
        self.assertTrue(lines, done.stderr[-2000:])
        self.assertEqual(lines[0], "KeepDAG %s at %s" % (sha12, self.real), done.stdout[-2000:])
        self.assertEqual(self._rows(done, "commit behind") + self._rows(done, "commits behind"), [],
                         done.stdout[-2000:])

    def test_behind_row_counts_and_fetch_is_stamped_every_600_seconds(self):
        self._fixture()
        before = time.time() - 2
        up1 = self._push_one()
        first = self._doctor()
        row1 = ("warning: KeepDAG is 1 commit behind origin/main (%s)  -> fix: git -C %s pull, "
                "then restart actl run" % (up1[:12], self.real))
        self.assertEqual(len(self._rows(first, row1)), 1, first.stdout[-3000:])
        self.assertTrue(os.path.exists(self.stamp), "the fetch attempt sets the stamp")
        self.assertGreaterEqual(os.path.getmtime(self.stamp), before)
        # a second upstream commit within 600 s: no fetch, still 1 behind
        up2 = self._push_one()
        second = self._doctor()
        self.assertEqual(len(self._rows(second, "KeepDAG is 1 commit behind origin/main (")), 1,
                         second.stdout[-3000:])
        self.assertEqual(self._rows(second, "commits behind"), [], second.stdout[-3000:])
        # stamp 700 s old: fetch again, now 2 behind
        self._age_stamp()
        third = self._doctor()
        row2 = ("warning: KeepDAG is 2 commits behind origin/main (%s)  -> fix: git -C %s pull, "
                "then restart actl run" % (up2[:12], self.real))
        self.assertEqual(len(self._rows(third, row2)), 1, third.stdout[-3000:])
        # an unreachable origin with an old stamp: the fetch fails, the comparison still runs
        self._git(self.clone, "remote", "set-url", "origin", os.path.join(self.home, "missing.git"))
        old = self._age_stamp()
        failed = self._doctor()
        fail_rows = self._rows(failed, "warning: KeepDAG: git fetch failed (")
        self.assertEqual(len(fail_rows), 1, failed.stdout[-3000:])
        self.assertTrue(fail_rows[0].endswith("); compared with origin/main as last fetched"), fail_rows[0])
        self.assertEqual(len(self._rows(failed, "KeepDAG is 2 commits behind origin/main (")), 1,
                         failed.stdout[-3000:])
        self.assertGreater(os.path.getmtime(self.stamp), old + 600, "the failed attempt is stamped too")
        self.assertEqual(failed.returncode, third.returncode, failed.stdout[-3000:])
        self.assertEqual([line for line in failed.stdout.splitlines()
                          if line.startswith("error:") and "KeepDAG" in line], [])

    def test_detached_head_and_branch_without_upstream_have_no_upstream_row_and_no_fetch(self):
        self._fixture()
        self._push_one()
        for name, setup in (("detached HEAD", ("checkout", "-q", "--detach")),
                            ("loose", ("checkout", "-q", "-b", "loose"))):
            with self.subTest(name):
                self._git(self.clone, *setup)
                with open(self.stamp, "w", encoding="utf-8"):
                    pass
                old = self._age_stamp()
                done = self._doctor()
                row = ("warning: KeepDAG: %s has no upstream, so whether it is behind is unknown"
                       % name)
                self.assertEqual(len(self._rows(done, row)), 1, done.stdout[-3000:])
                self.assertAlmostEqual(os.path.getmtime(self.stamp), old, delta=1,
                                       msg="no fetch without an upstream")
                self.assertEqual(self._rows(done, "commit behind") + self._rows(done, "commits behind"),
                                 [], done.stdout[-3000:])

    def test_copy_without_git_says_unknown(self):
        self._fixture()
        copy = os.path.join(self.home, "t215", "plain")
        shutil.copytree(self.clone, copy, ignore=shutil.ignore_patterns(".git"))
        real = os.path.realpath(copy)
        done = self._doctor(copy)
        lines = done.stdout.splitlines()
        self.assertTrue(lines, done.stderr[-2000:])
        self.assertEqual(lines[0], "KeepDAG unknown at %s" % real, done.stdout[-2000:])
        row = ("warning: KeepDAG at %s is not a git checkout: its commit and whether it is "
               "behind are unknown" % real)
        self.assertEqual(len(self._rows(done, row)), 1, done.stdout[-3000:])


class T125RepairKeys(ConfigSandbox):
    """#125 A1: `repair: {max_rounds: 3, env_rerun: 1}` is a known, typed key with those defaults;
    a config without it is fine (doctor reports nothing about it)."""

    def test_a1_repair_keys_are_known_and_quiet(self):
        self.edit_conf(repair={"max_rounds": 3, "env_rerun": 1})
        done = self.actl("check")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("repair", done.stderr)

    def test_a1_repair_max_rounds_is_typed_int(self):
        self.edit_conf(repair={"max_rounds": "three"})
        done = self.actl("check")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        for part in ("max_rounds", "int", "three"):
            self.assertIn(part, done.stderr)

    def test_a1_doctor_on_a_config_without_repair_reports_nothing(self):
        self.edit_conf(repair=None)
        done = self.actl("doctor")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("repair", done.stdout)

    def test_a1_the_schema_defaults_are_3_and_1(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import project_config
        rows = {key: default for key, _, default in project_config.SCHEMA}
        parent = rows.get("repair")
        parent = parent if isinstance(parent, dict) else {}
        for key, want in (("max_rounds", 3), ("env_rerun", 1)):
            own = rows.get("repair." + key, project_config.NO_DEFAULT)
            got = own if own is not project_config.NO_DEFAULT else parent.get(key)
            self.assertEqual(got, want, "repair.%s default" % key)


class T219StarterUnits(ConfigSandbox):
    """#219: core.config.starter_agents builds init's devloop.agents from the registry; init's
    argument parsing takes only [<root>] and one of --print-agents, --interactive, --yes."""

    def registry(self, rows):
        reg = os.path.join(self.home, "reg")
        for ident, text in rows.items():
            os.makedirs(os.path.join(reg, ident))
            with open(os.path.join(reg, ident, "account.json"), "w", encoding="utf-8") as handle:
                handle.write(text)
        return reg

    def starter(self, reg):
        sys.path.insert(0, os.path.join(ROOT, "devloop"))
        from core import config
        return config.starter_agents(reg)

    def test_missing_or_empty_registry_gives_no_block(self):
        self.assertIsNone(self.starter(os.path.join(self.home, "absent")))
        os.makedirs(os.path.join(self.home, "empty", "claude"))
        self.assertIsNone(self.starter(os.path.join(self.home, "empty")))

    def test_ids_in_priority_then_id_order_across_clis(self):
        reg = self.registry({
            "codex/b": json.dumps({"cli": "codex", "kind": "login", "priority": 1, "model": "gpt-x"}),
            "claude/z": json.dumps({"cli": "claude", "kind": "login", "priority": 1}),
            "agy/a": json.dumps({"cli": "agy", "kind": "login", "priority": 30, "model": "g-pro"}),
            "agy/nomodel": json.dumps({"cli": "agy", "kind": "login", "priority": 2}),   # D-113: left out
            "claude/m": json.dumps({"cli": "claude", "kind": "login"}),
            "agy/off": json.dumps({"cli": "agy", "kind": "login", "enabled": False}),
            "claude/bad": "not json",
        })
        block = self.starter(reg)
        for entries in block.values():
            for entry in entries:
                self.assertEqual(entry["accounts"], ["claude/z", "codex/b", "claude/m", "agy/a"])

    def test_one_shared_entry(self):
        """D-116: the starter is the shared chain only: one accounts entry, claude on opus, no
        per-role chains (no fable consolidator) and no effort (that is devloop.roles)."""
        reg = self.registry({"claude/a": json.dumps({"cli": "claude", "kind": "login"})})
        block = self.starter(reg)
        self.assertEqual(block, {"default": [{"accounts": ["claude/a"], "model": {"claude": "opus"}}]})

    def run_config(self, *args):
        return subprocess.run([sys.executable, self.script("scripts/project_config.py"), *args],
                              env=self.env(KEEPDAG_ACCOUNTS_DIR=os.path.join(self.home, "none")),
                              capture_output=True, text=True, timeout=TIMEOUT)

    def test_init_refuses_other_arguments(self):
        usage = ("usage: project_config.py {check|doctor|migrate} [<root>] | init [<root>] "
                 "[--print-agents|--interactive|--yes]\n")
        fresh = os.path.join(self.home, "fresh")
        os.makedirs(fresh)
        for args in (("init", fresh, "--bogus"), ("init", fresh, "--print-agents", "x"),
                     ("check", fresh, "--print-agents"), ("doctor", self.repo, "x"),
                     ("migrate", self.repo, "--print-agents"), ("init", fresh, "--yes", "--interactive")):
            done = self.run_config(*args)
            self.assertEqual((done.returncode, done.stderr), (2, usage), args)
        self.assertFalse(os.path.exists(os.path.join(fresh, "board")))
        done = self.actl("-C", fresh, "init", "--bogus", cwd=self.home, KEEPDAG_ROOT="",
                         KEEPDAG_ACCOUNTS_DIR=os.path.join(self.home, "none"))
        self.assertEqual((done.returncode, done.stderr), (2, usage))
        self.assertFalse(os.path.exists(os.path.join(fresh, "board")))


class InitWizard(ConfigSandbox):
    """The interactive `actl init` (scripts/init_wizard.py): `--interactive` with answers piped in,
    one per line ("" = Enter takes the default). Projects are built here; the written config is
    checked with `project_config.py check` and, where the runner is on this machine, rehearsed
    with `actl test`."""

    def _fresh(self, name, files=None):
        fresh = os.path.join(self.home, name)
        os.makedirs(fresh)
        self.git("init", "-q", cwd=fresh)
        for rel, text in (files or {}).items():
            path = os.path.join(fresh, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        return fresh

    def _registry(self):
        reg = os.path.join(self.home, "registry")
        os.makedirs(os.path.join(reg, "claude", "a1"))
        with open(os.path.join(reg, "claude", "a1", "account.json"), "w", encoding="utf-8") as handle:
            json.dump({"cli": "claude", "kind": "login"}, handle)
        return reg

    def _wizard(self, fresh, answers, *flags, reg=None):
        flags = flags or ("--interactive",)
        return subprocess.run(["sh", os.path.join(self.keepdag_home, "bin", "actl"), "-C", fresh, "init", *flags],
                              cwd=self.home, input="".join(a + "\n" for a in answers),
                              env=self.env(KEEPDAG_ROOT="", KEEPDAG_ACCOUNTS_DIR=reg or os.path.join(self.home, "none")),
                              capture_output=True, text=True, timeout=TIMEOUT)

    def _conf(self, fresh):
        with open(os.path.join(fresh, "board", "config.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def _check(self, fresh):
        done = subprocess.run([sys.executable, self.script("scripts/project_config.py"), "check", fresh],
                              env=self.env(), capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)

    def _actl_test(self, fresh, *args):
        return subprocess.run(["sh", os.path.join(self.keepdag_home, "bin", "actl"), "-C", fresh, "test", *args],
                              cwd=fresh, env=self.env(KEEPDAG_ROOT=""), capture_output=True, text=True,
                              timeout=TIMEOUT)

    def test_pytest_repo_defaults_detected_and_config_runs(self):
        fresh = self._fresh("py", {
            "pyproject.toml": "[tool.pytest.ini_options]\n",
            "tests/test_calc.py": "def test_adds():\n    assert 1 + 1 == 2\n",
            "scripts/deploy.sh": "echo deploy\n",
            ".env": "TOKEN=wizard-must-not-read-this\n",
            "package-lock.json": "{}\n",
            "docs/DECISIONS.md": "# decisions\n",
        })
        reg = self._registry()
        # agents, runner, pytest command, files, release, paths, ports, setup, phase, write, doctor
        done = self._wizard(fresh, ["", "", "", "", "", "", "18903, prod.example.com", "", "", "", "n"], reg=reg)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        out = done.stdout
        for prompt in ("Agent CLIs to use (comma-separated: agy, claude, codex) [claude]: ",
                       "Test runner [pytest]: ", "Command that starts pytest [python3 -m pytest]: ",
                       "Test files (globs, comma-separated) [tests/**/test_*.py]: ",
                       "Release command [true]: ",
                       "Protected paths (comma-separated, - for none) [docs/DECISIONS.md, "
                       "scripts/deploy.sh, .env]: ",
                       "Worktree setup command (- for none) [npm ci]: ", "Phase [iterate]: ",
                       "Write it? [Y/n]: "):
            self.assertIn(prompt, out)
        self.assertNotIn("wizard-must-not-read-this", out + done.stderr)
        self.assertIn("claude/a1 is not logged in: log in with: CLAUDE_CONFIG_DIR=", out)
        for step in ("actl tickets init", "actl new --request", "actl run", "actl doctor --rehearse"):
            self.assertIn(step, out)
        home_free = out.replace(os.path.realpath(self.keepdag_home), "").replace(self.keepdag_home, "")
        self.assertNotIn("keepdag/", home_free.lower())   # no path into a KeepDAG clone but its own
        conf = self._conf(fresh)
        self.assertEqual(conf["tests"]["adapter"], "junit")
        self.assertEqual(conf["tests"]["junit"]["files"], ["tests/**/test_*.py"])
        self.assertTrue(conf["tests"]["junit"]["command"].startswith("python3 -m pytest "))
        self.assertEqual(conf["hard_block"], {"paths": ["docs/DECISIONS.md", "scripts/deploy.sh", ".env"],
                                              "dirs": [],
                                              "patterns": ["\\b18903\\b", "prod\\.example\\.com"]})
        loop = conf["devloop"]
        self.assertEqual((loop["release"], loop["worktree_setup"], loop["phase"]), ("true", "npm ci", "iterate"))
        self.assertEqual(loop["agents"], {"default": [{"accounts": ["claude/a1"], "model": {"claude": "opus"}}]})
        self.assertEqual(loop["roles"]["creator"], {"effort": "xhigh"})
        rest = {k: v for k, v in conf.items() if k not in ("tests", "hard_block", "devloop")}
        self.assertEqual(rest, {k: v for k, v in T219Acceptance._today_defaults(self).items()
                                if k not in ("tests", "hard_block")})
        self._check(fresh)
        import importlib.util
        if importlib.util.find_spec("pytest") is None:
            self.skipTest("pytest is not installed: the written config is not rehearsed")
        full = self._actl_test(fresh, "full")
        self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
        one = self._actl_test(fresh, "run", "tests/test_calc.py.test_adds")
        self.assertEqual(one.returncode, 0, one.stdout + one.stderr)

    def test_npm_repo_node_test_then_rerun_keeps_other_keys(self):
        fresh = self._fresh("npm", {
            "package.json": json.dumps({"name": "x", "scripts": {"test": "node --test"}}),
            "test/tree.test.mjs": "import test from 'node:test';\ntest('adds', () => {});\n",
        })
        # agents, runner, files, release, paths, ports, phase, write, doctor
        done = self._wizard(fresh, ["", "", "", "", "", "", "", "", "n"])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("Test runner [node]: ", done.stdout)
        self.assertIn("Test files (globs, comma-separated) [test/**/*.test.mjs]: ", done.stdout)
        self.assertIn("actl accounts add claude main --kind login", done.stdout)
        self.assertNotIn("Worktree setup", done.stdout)
        conf = self._conf(fresh)
        self.assertEqual(conf["tests"]["junit"]["files"], ["test/**/*.test.mjs"])
        self.assertIn("node --test --test-reporter=junit", conf["tests"]["junit"]["command"])
        self.assertNotIn("agents", conf["devloop"])
        self._check(fresh)
        if shutil.which("node"):
            full = self._actl_test(fresh, "full")
            self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
        # a hand edit the wizard does not ask about survives a re-run
        conf["port"] = 18961
        conf["devloop"]["notify"] = "echo page"
        conf["hard_block"]["patterns"] = ["killpg"]
        conf["tests"]["timeout_seconds"] = {"full": 99}
        with open(os.path.join(fresh, "board", "config.json"), "w", encoding="utf-8") as handle:
            json.dump(conf, handle)
        # go through, agents, runner, command, release, paths, ports, phase, write, doctor
        again = self._wizard(fresh, ["", "", "npm", "", "", "", "", "", "", "n"])
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("Test runner [keep]: ", again.stdout)
        self.assertIn("top-level keys that change: tests", again.stdout)
        new = self._conf(fresh)
        self.assertEqual((new["port"], new["devloop"]["notify"], new["hard_block"]["patterns"]),
                         (18961, "echo page", ["killpg"]))
        self.assertEqual(new["tests"]["timeout_seconds"], {"full": 99})
        self.assertNotIn("junit", new["tests"])
        self.assertIn("adapter-command.py", new["tests"]["full"])
        self._check(fresh)
        if shutil.which("node"):
            full = self._actl_test(fresh, "full")
            self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
            one = self._actl_test(fresh, "run", "all")
            self.assertEqual(one.returncode, 0, one.stdout + one.stderr)

    def test_empty_repo_explore_and_doctor(self):
        fresh = self._fresh("empty")
        # agents, runner, release, paths, ports, phase, write, doctor
        done = self._wizard(fresh, ["", "", "", "", "", "", "", "y"])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        for prompt in ("Test runner [none]: ", "Release command [true]: ",
                       "Protected paths (comma-separated, - for none) []: ", "Phase [explore]: "):
            self.assertIn(prompt, done.stdout)
        self.assertIn("(no test runner found from the file names)", done.stdout)
        self.assertIn("info: devloop.phase: explore", done.stdout)
        conf = self._conf(fresh)
        self.assertEqual(conf["tests"], {"adapter": "unittest"})
        self.assertEqual(conf["hard_block"], {"paths": [], "dirs": [], "patterns": []})
        self.assertEqual(conf["devloop"], {"release": "true", "phase": "explore"})
        self._check(fresh)

    def test_chosen_clis_pick_the_accounts_and_a_rerun_keeps_them(self):
        reg = self._registry()
        os.makedirs(os.path.join(reg, "codex", "c1"))
        with open(os.path.join(reg, "codex", "c1", "account.json"), "w", encoding="utf-8") as handle:
            json.dump({"cli": "codex", "kind": "api_key", "model": "gpt-x"}, handle)
        with open(os.path.join(reg, "codex", "c1", "key"), "w", encoding="utf-8") as handle:
            handle.write("sk-wizard-must-not-print\n")
        fresh = self._fresh("clis")
        # agents, runner, release, paths, ports, phase, write, doctor
        done = self._wizard(fresh, ["codex", "", "", "", "", "", "", "n"], reg=reg)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("Agent CLIs to use (comma-separated: agy, claude, codex) [claude, codex]: ", done.stdout)
        self.assertIn("codex/c1  api_key  priority 10  enabled  model gpt-x  key file: present", done.stdout)
        self.assertNotIn("sk-wizard-must-not-print", done.stdout + done.stderr)
        self.assertEqual(self._conf(fresh)["devloop"]["agents"]["default"][0]["accounts"], ["codex/c1"])
        path = os.path.join(fresh, "board", "config.json")
        before = digest(path)
        # go through, keep agents, runner (keep), release, paths, ports, phase, write, doctor
        again = self._wizard(fresh, ["", "", "", "", "", "", "", "", "n"], reg=reg)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("Keep the current devloop.agents? [Y/n]: ", again.stdout)
        self.assertIn("top-level keys that change: none", again.stdout)
        self.assertEqual(digest(path), before)

    def test_abort_writes_nothing(self):
        fresh = self._fresh("abort", {"tests/test_a.py": "import unittest\n"})
        for answers, rc, said in ((["", ""], 1, "end of input"),
                                  (["", "", "", "", "", "", "", "n"], 1, "stopped")):
            with self.subTest(answers=answers):
                done = self._wizard(fresh, answers)
                self.assertEqual(done.returncode, rc, done.stdout + done.stderr)
                self.assertIn("actl init: %s; nothing was written" % said, done.stderr)
                self.assertFalse(os.path.exists(os.path.join(fresh, "board")))
        # an existing config: a no at the start, or end of input later, leaves it byte for byte
        self.assertEqual(self._wizard(fresh, [""] * 7 + ["", "n"]).returncode, 0)
        path = os.path.join(fresh, "board", "config.json")
        before = digest(path)
        for answers in (["n"], ["", "", "other"], [""] * 7 + ["n"]):
            with self.subTest(answers=answers):
                done = self._wizard(fresh, answers)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(digest(path), before)
        self.assertEqual(sorted(os.listdir(os.path.join(fresh, "board"))), ["config.json"])

    def _in_process(self, fresh, inp):
        import io
        from unittest import mock
        for where in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "devloop")):
            if where not in sys.path:
                sys.path.insert(0, where)
        import init_wizard
        import project_config
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"KEEPDAG_ACCOUNTS_DIR": os.path.join(self.home, "none")}), \
                mock.patch("sys.stderr", err):
            rc = init_wizard.run(fresh, project_config, out=out, inp=inp)
        self.last_stderr = err.getvalue()
        return rc, out.getvalue()

    def test_ctrl_c_writes_nothing(self):
        fresh = self._fresh("ctrlc")

        class Keys:
            def __init__(self, lines):
                self.lines = list(lines)

            def isatty(self):
                return False

            def readline(self):
                if not self.lines:
                    raise KeyboardInterrupt
                return self.lines.pop(0) + "\n"

        for lines in ([], ["", "", "", "", "", ""]):    # at the first question, at "Write it?"
            with self.subTest(lines=lines):
                rc, out = self._in_process(fresh, Keys(lines))
                self.assertEqual(rc, 130, out)
                self.assertEqual(self.last_stderr, "actl init: interrupted; nothing was written\n")
                self.assertFalse(os.path.exists(os.path.join(fresh, "board")))
        self.assertIn("Write it? [Y/n]: ", out)

    def test_secret_files_are_never_opened(self):
        import io
        from unittest import mock
        fresh = self._fresh("secrets", {".env": "A=1\n", "certs/server.key": "k\n", ".env.example": "A=\n",
                                        "Dockerfile": "FROM x\n"})
        real_open, opened = open, []

        def spy(file, *args, **kwargs):
            opened.append(os.path.basename(str(file)))
            return real_open(file, *args, **kwargs)

        with mock.patch("builtins.open", spy):
            rc, out = self._in_process(fresh, io.StringIO("\n" * 7 + "n\n"))
        self.assertEqual(rc, 0, out)
        self.assertNotIn(".env", opened)
        self.assertNotIn("server.key", opened)
        self.assertIn("[Dockerfile, .env, certs/server.key]: ", out)
        self.assertNotIn(".env.example", out)

    def test_non_tty_path_unchanged(self):
        """No terminal, or --yes: the non-interactive init, byte for byte (T219 pins its text)."""
        import pty
        reg = self._registry()
        runs = {}
        for name, flags, stdin in (("plain", (), None), ("yes", ("--yes",), None), ("tty-in", (), "pty")):
            fresh = self._fresh(name)
            master = slave = None
            if stdin == "pty":
                master, slave = pty.openpty()
            done = subprocess.run(["sh", os.path.join(self.keepdag_home, "bin", "actl"), "-C", fresh, "init", *flags],
                                  cwd=self.home, stdin=slave if slave is not None else subprocess.DEVNULL,
                                  env=self.env(KEEPDAG_ROOT="", KEEPDAG_ACCOUNTS_DIR=reg), capture_output=True,
                                  text=True, timeout=TIMEOUT)
            for fd in (master, slave):
                if fd is not None:
                    os.close(fd)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            runs[name] = (done.stdout.replace(os.path.realpath(fresh), "<root>").replace(fresh, "<root>"),
                          done.stderr, digest(os.path.join(fresh, "board", "config.json")))
        self.assertEqual(runs["plain"], runs["yes"])
        self.assertEqual(runs["plain"], runs["tty-in"])
        self.assertEqual(runs["plain"][0].splitlines()[0], "<root>/board/config.json")
        existing = self._wizard(os.path.join(self.home, "yes"), [], "--yes", reg=reg)
        self.assertEqual(existing.returncode, 2)
        self.assertIn("exists - actl init writes a new project only", existing.stderr)

    def test_terminal_starts_the_wizard(self):
        """stdin and stdout a terminal: the wizard; Ctrl-D at its first question writes nothing."""
        import pty
        import select
        fresh = self._fresh("tty")
        master, slave = pty.openpty()
        proc = subprocess.Popen(["sh", os.path.join(self.keepdag_home, "bin", "actl"), "-C", fresh, "init"],
                                cwd=self.home, stdin=slave, stdout=slave, stderr=subprocess.PIPE,
                                env=self.env(KEEPDAG_ROOT="", KEEPDAG_ACCOUNTS_DIR=os.path.join(self.home, "none")))
        os.close(slave)
        seen, sent, deadline = b"", False, time.time() + TIMEOUT
        try:
            while time.time() < deadline:
                ready, _, _ = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    seen += chunk
                if not sent and b"Agent CLIs to use" in seen:
                    os.write(master, b"\x04")
                    sent = True
                if not ready and proc.poll() is not None:
                    break
            _, err = proc.communicate(timeout=TIMEOUT)
        finally:
            if proc.poll() is None:
                proc.kill()
            os.close(master)
        self.assertTrue(sent, seen)
        self.assertIn(b"KeepDAG init", seen)
        self.assertEqual(proc.returncode, 1, err)
        self.assertIn(b"nothing was written", err)
        self.assertFalse(os.path.exists(os.path.join(fresh, "board")))


class AdapterCommand(unittest.TestCase):
    """scripts/adapter-command.py: one shell command as the whole suite, one id `all`."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def call(self, *argv, out=True):
        env = {k: v for k, v in os.environ.items() if not k.startswith("KEEPDAG_")}
        if out:
            env["KEEPDAG_TEST_OUT"] = os.path.join(self.tmp, "out")
        done = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "adapter-command.py"), *argv],
                              cwd=self.tmp, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        result = os.path.join(self.tmp, "out", "result.json")
        rows = None
        if os.path.exists(result):
            with open(result, encoding="utf-8") as handle:
                doc = json.load(handle)
            self.assertEqual(doc["schema"], 1)
            rows = [(r["id"], r["status"]) for r in doc["ids"]]
            os.remove(result)
        return done.returncode, rows, done

    def test_full_and_run(self):
        self.assertEqual(self.call("--command", "true", "full")[:2], (0, [("all", "pass")]))
        rc, rows, _ = self.call("--command", "echo boom; exit 3", "full")
        self.assertEqual((rc, rows), (1, [("all", "fail")]))
        with open(os.path.join(self.tmp, "out", "full.log"), encoding="utf-8") as handle:
            self.assertIn("boom", handle.read())
        self.assertEqual(self.call("--command", "true", "run", "all", "x", "all")[:2],
                         (1, [("all", "pass"), ("x", "error")]))
        self.assertEqual(self.call("--command", "false", "run", "x")[:2], (1, [("x", "error")]))

    def test_refusals(self):
        for argv, out in ((("--command", "true", "run"), True), (("--command", "true", "full", "all"), True),
                          (("true", "full"), True), (("--command", "", "full"), True),
                          (("--command", "true", "full"), False)):
            with self.subTest(argv=argv, out=out):
                rc, rows, done = self.call(*argv, out=out)
                self.assertEqual((rc, rows), (2, None), done.stderr)
                self.assertTrue(done.stderr.startswith("adapter-command: "), done.stderr)


class T42OneKeyList(unittest.TestCase):
    """#42: devloop/core/config.py KEYS is the one list of devloop keys, types and defaults;
    project_config's devloop.* rows and core.config.DEFAULTS are derived from it."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        sys.path.insert(0, os.path.join(ROOT, "devloop"))
        import project_config
        from core import config
        cls.pc, cls.config = project_config, config

    def test_devloop_rows_are_exactly_the_keys(self):
        rows = [(k[len("devloop."):], kind) for k, kind, _ in self.pc.SCHEMA if k.startswith("devloop.")]
        kinds = {k: kind for k, kind, _ in self.config.KEYS}
        # D-145: then each old key name, typed like the key it names
        self.assertEqual(rows, [(k, kind) for k, kind, _ in self.config.KEYS]
                         + [(old, kinds[new]) for old, new in sorted(self.config.KEY_ALIASES.items())])
        self.assertEqual(self.config.DEFAULTS, {k: d for k, _, d in self.config.KEYS})

    def test_every_default_has_its_type(self):
        for key, kind, default in self.config.KEYS:
            if key in self.config.REQUIRED:
                self.assertIsNone(default, key)
                continue
            self.assertTrue(self.pc.type_ok(default, kind), "%s: %r is not %s" % (key, default, kind))

    def test_recent_keys(self):
        want = {"slot_wait_seconds": ("int?", 3600), "no_credit_recheck_hours": ("number", 6),
                "sandbox": ("string?", None), "sandbox_writable": ("list", []),
                "preview_command": ("string?", None), "memory_reweigh_days": ("number?", 14)}
        got = {k: (kind, d) for k, kind, d in self.config.KEYS if k in want}
        self.assertEqual(got, want)
        rows = {k: d for k, _, d in self.pc.SCHEMA}
        self.assertEqual(rows["devloop.memory_reweigh_days"], 14)
        self.assertIs(rows["devloop.release"], self.pc.NO_DEFAULT)

    def test_check_and_config_refuse_the_same_wrong_type(self):
        conf = {"devloop": {"release": "true", "max_parallel": "2"}}
        self.assertEqual(self.pc.type_errors(conf),
                         ["board/config.json key 'devloop.max_parallel': expected int, got \"2\""])
        root = os.path.join(self._tmp(), "proj")
        os.makedirs(os.path.join(root, "board"))
        with open(os.path.join(root, "board", "config.json"), "w", encoding="utf-8") as handle:
            json.dump(conf, handle)
        from core import osx
        with self.assertRaises(osx.OSFailure) as caught:
            self.config.Config(root)
        self.assertEqual(str(caught.exception),
                         "board/config.json devloop.max_parallel must be a whole number, not '2'")

    def test_tests_adapter_and_parallel_may_be_null(self):
        conf = {"devloop": {"release": "true"}, "tests": {"adapter": None, "parallel": None}}
        self.assertEqual(self.pc.type_errors(conf), [])
        conf["tests"] = {"adapter": 1, "parallel": "2"}
        self.assertEqual(self.pc.type_errors(conf),
                         ["board/config.json key 'tests.adapter': expected string?, got 1",
                          "board/config.json key 'tests.parallel': expected int?, got \"2\""])

    def test_config_refuses_a_poll_or_parallel_out_of_range(self):
        from core import osx
        root = os.path.join(self._tmp(), "proj")
        os.makedirs(os.path.join(root, "board"))
        cases = [({"poll_seconds": 0}, "devloop.poll_seconds must be a number of seconds > 0, not 0"),
                 ({"poll_seconds": -1.5}, "devloop.poll_seconds must be a number of seconds > 0, not -1.5"),
                 ({"max_parallel": 0}, "devloop.max_parallel must be a whole number >= 1, not 0")]
        for extra, want in cases:
            with self.subTest(extra=extra):
                with open(os.path.join(root, "board", "config.json"), "w", encoding="utf-8") as handle:
                    json.dump({"devloop": dict({"release": "true"}, **extra)}, handle)
                with self.assertRaises(osx.OSFailure) as caught:
                    self.config.Config(root)
                self.assertEqual(str(caught.exception), "board/config.json " + want)
        with open(os.path.join(root, "board", "config.json"), "w", encoding="utf-8") as handle:
            json.dump({"devloop": {"release": "true", "poll_seconds": 0.2, "max_parallel": 1}}, handle)
        self.assertEqual(self.config.Config(root).values["max_parallel"], 1)

    def _tmp(self):
        import tempfile
        where = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, where)
        return where


class ConfigDocCoversSchema(unittest.TestCase):
    """docs/CONFIG.md names every key the schema types and every tests.<command>, so the reference
    cannot drift from the code; templates/project-config.example.json passes the project's own
    checks (actl check, the doctor's config rows, devloop's settings load and every role's chain)."""

    DOC = os.path.join(ROOT, "docs", "CONFIG.md")
    EXAMPLE = os.path.join(ROOT, "templates", "project-config.example.json")

    @classmethod
    def setUpClass(cls):
        for where in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "devloop")):
            if where not in sys.path:
                sys.path.insert(0, where)
        import project_config
        import testiface
        cls.pc, cls.testiface = project_config, testiface
        with open(cls.DOC, encoding="utf-8") as handle:
            cls.doc = handle.read()

    def _project(self):
        import tempfile
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        os.makedirs(os.path.join(root, "board"))
        shutil.copyfile(self.EXAMPLE, os.path.join(root, "board", "config.json"))
        return root

    def _registry(self, root):
        reg = os.path.join(root, "registry")
        accounts = {"claude/main": {"cli": "claude", "kind": "login", "priority": 10},
                    "claude/backup": {"cli": "claude", "kind": "login", "priority": 10},
                    "codex/c1": {"cli": "codex", "kind": "api_key", "priority": 20, "model": "gpt-x"}}
        for ident, body in accounts.items():
            folder = os.path.join(reg, *ident.split("/"))
            os.makedirs(folder)
            with open(os.path.join(folder, "account.json"), "w", encoding="utf-8") as handle:
                json.dump(body, handle)
        return reg

    def test_every_schema_key_is_in_the_doc(self):
        keys = [key for key, _, _ in self.pc.SCHEMA]
        self.assertTrue(keys, "precondition: SCHEMA has rows")
        missing = [key for key in keys if "`%s`" % key not in self.doc]
        self.assertEqual(missing, [], "docs/CONFIG.md does not name these schema keys")

    def test_every_test_command_is_in_the_doc(self):
        missing = [c for c in self.testiface.COMMANDS if "`tests.%s`" % c not in self.doc]
        self.assertEqual(missing, [], "docs/CONFIG.md does not name these tests.* commands")

    def test_example_passes_check_and_the_doctor_config_rows(self):
        root = self._project()
        check = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "project_config.py"),
                                "check", root], capture_output=True, text=True, timeout=TIMEOUT)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertEqual(check.stderr, "")
        self.assertEqual(self.pc.doctor_rows(root), [])

    def test_example_loads_and_every_role_has_a_chain_naming_its_model(self):
        root = self._project()
        reg = self._registry(root)
        from unittest import mock
        from core import agents, config as core_config
        with mock.patch.dict(os.environ, {"KEEPDAG_ACCOUNTS_DIR": reg}):
            cfg = core_config.Config(root)
            chains = {role: cfg.agent_chain(role) for role in core_config.ROLES}
        self.assertEqual(cfg.values["release"], "sh scripts/release.sh")
        self.assertEqual(cfg.values["phase"], "iterate")
        for role, chain in chains.items():
            self.assertEqual([c[1:3] for c in chain],
                             [["--account", "claude/backup"], ["--account", "claude/main"],
                              ["--account", "codex/c1"]], role)
            for argv in chain:
                self.assertIsNotNone(agents.model_of(argv), (role, argv))
        simple = chains["worker_simple"]
        self.assertIn(("--model", "sonnet"), list(zip(simple[0], simple[0][1:])), simple)


if __name__ == "__main__":
    unittest.main()
