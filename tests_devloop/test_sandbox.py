"""#44: devloop.sandbox wraps every agent command so it writes only where it should.
Run: cd tests_devloop && python3 -m unittest test_sandbox"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from loop_harness import LOOP, ROLES, LoopCase
from core import accounts, agents, osx, phase, sandbox, userdir
from core.config import Config

sys.path.insert(0, os.path.join(os.path.dirname(LOOP), "scripts"))
import doctor  # noqa: E402


class Cfg:
    """A stand-in config: only what core/sandbox.py reads."""

    def __init__(self, **values):
        self.values = values


def tmpdir(case):
    path = os.path.realpath(tempfile.mkdtemp(prefix="sandbox-"))
    case.addCleanup(shutil.rmtree, path, True)
    return path


class WrapTest(unittest.TestCase):
    def setUp(self):
        # wrap_for resolves the default accounts registry: never move the real home's old-named
        # folder (D-128, core/userdir.py)
        stay = mock.patch.object(userdir, "migrate", lambda home: None)
        stay.start()
        self.addCleanup(stay.stop)

    def test_off_leaves_argv_unchanged(self):
        argv = ["claude", "-p", "--output-format", "json"]
        for cfg in (None, Cfg(), Cfg(sandbox=None), Cfg(sandbox="off")):
            self.assertIs(sandbox.wrap_for(cfg, argv, "/", "/", {"PATH": ""}), argv)
            self.assertEqual(sandbox.resolve(cfg, path=""), (None, None))
        self.assertEqual(sandbox.wrap(None, None, argv, ["/x"]), argv)

    def test_bwrap_argv(self):
        out = sandbox.bwrap_argv("/usr/bin/bwrap", ["codex", "exec", "-"], ["/w", "/run dir"])
        self.assertEqual(out, ["/usr/bin/bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                               "--unshare-pid", "--die-with-parent", "--bind", "/w", "/w", "--bind", "/run dir", "/run dir",
                               "--", "codex", "exec", "-"])
        self.assertNotIn("--unshare-net", out)
        self.assertNotIn("--unshare-all", out)

    def test_sandbox_exec_argv(self):
        d = tmpdir(self)
        f = os.path.join(d, "state.json")
        open(f, "w").close()
        out = sandbox.wrap("sandbox-exec", "/usr/bin/sandbox-exec", ["claude", "-p"], [d, f, '/odd "q"'])
        self.assertEqual(out[0:2], ["/usr/bin/sandbox-exec", "-p"])
        self.assertEqual(out[3:], ["claude", "-p"])
        profile = out[2]
        self.assertTrue(profile.startswith("(version 1)\n(allow default)\n(deny file-write*)\n"))
        self.assertIn('(subpath "%s")' % d, profile)
        self.assertIn('(literal "%s")' % f, profile)
        self.assertIn('(subpath "/dev")', profile)
        self.assertIn('"/odd \\"q\\""', profile)

    def test_auto_picks_by_platform(self):
        self.assertEqual(sandbox.backend_for("auto", "linux"), "bwrap")
        self.assertEqual(sandbox.backend_for("auto", "darwin"), "sandbox-exec")
        self.assertEqual(sandbox.backend_for("bwrap", "darwin"), "bwrap")
        self.assertIsNone(sandbox.backend_for("off", "linux"))
        with self.assertRaises(sandbox.Unavailable):
            sandbox.backend_for("auto", "win32")

    def test_missing_tool_refuses(self):
        empty = tmpdir(self)
        for mode in ("bwrap", "sandbox-exec", "auto"):
            with self.assertRaises(sandbox.Unavailable) as ctx:
                sandbox.resolve(Cfg(sandbox=mode), path=empty, platform="linux")
            self.assertIn("not on PATH", str(ctx.exception))
            with self.assertRaises(sandbox.Unavailable):
                sandbox.wrap_for(Cfg(sandbox=mode), ["claude"], empty, empty, {"PATH": empty})
        self.assertTrue(issubclass(sandbox.Unavailable, osx.OSFailure))

    def test_bwrap_that_cannot_make_a_namespace_refuses_with_its_error(self):
        bindir = tmpdir(self)
        tool = os.path.join(bindir, "bwrap")
        count = os.path.join(bindir, "probes")
        with open(tool, "w") as fh:
            fh.write("#!/bin/sh\necho x >> %s\necho 'bwrap: No permissions to creating new namespace' >&2\n"
                     "exit 1\n" % count)
        os.chmod(tool, 0o755)
        for _ in range(2):
            with self.assertRaises(sandbox.Unavailable) as ctx:
                sandbox.resolve(Cfg(sandbox="bwrap"), path=bindir, platform="linux")
            self.assertIn("No permissions to creating new namespace", str(ctx.exception))
        with open(count) as fh:
            self.assertEqual(len(fh.read().split()), 1, "probed once per process")

    def test_wrap_for_with_tool_on_path(self):
        d = tmpdir(self)
        bindir, wt, run = (os.path.join(d, n) for n in ("bin", "wt", "run"))
        for p in (bindir, wt, run):
            os.makedirs(p)
        tool = os.path.join(bindir, "bwrap")
        with open(tool, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(tool, 0o755)
        out = sandbox.wrap_for(Cfg(sandbox="bwrap"), ["claude", "-p"], wt, run, {"PATH": bindir, "TMPDIR": d})
        self.assertEqual(out[0], tool)
        self.assertEqual(out[-3:], ["--", "claude", "-p"])
        binds = [out[i + 1] for i, a in enumerate(out) if a == "--bind"]
        self.assertEqual(binds[:3], [wt, run, d])


class PathsTest(unittest.TestCase):
    def test_paths(self):
        d = tmpdir(self)
        home, reg, wt, run, tmp, extra = (os.path.join(d, n) for n in ("home", "reg", "wt", "run", "tmp", "x"))
        for p in (home, reg, wt, run, tmp, extra, os.path.join(home, ".claude"), os.path.join(home, "more")):
            os.makedirs(p)
        open(os.path.join(home, ".claude.json"), "w").close()
        got = sandbox.writable_paths(["claude", "-p"], wt, run, {}, reg,
                                     extra=[extra, "~/more", os.path.join(d, "missing")], home=home, tmp=tmp)
        self.assertEqual(got, [wt, run, tmp, os.path.join(home, ".claude"), os.path.join(home, ".claude.json"),
                               extra, os.path.join(home, "more")])
        # a claude config dir from the environment, and codex's
        conf = os.path.join(d, "conf")
        os.makedirs(conf)
        got = sandbox.writable_paths(["/opt/bin/claude"], wt, run, {"CLAUDE_CONFIG_DIR": conf}, reg, home=home, tmp=tmp)
        self.assertEqual(got, [wt, run, tmp, conf])
        got = sandbox.writable_paths(["codex", "exec"], wt, run, {"CODEX_HOME": conf}, reg, home=home, tmp=tmp)
        self.assertEqual(got[-1], conf)
        # an unknown program gets no account folder; repeats are dropped
        self.assertEqual(sandbox.writable_paths(["other"], wt, wt, {}, reg, home=home, tmp=tmp), [wt, tmp])

    def test_adapter_account_folder(self):
        d = tmpdir(self)
        reg = os.path.join(d, "reg")
        acc = os.path.join(reg, "codex", "a1")
        os.makedirs(acc)
        argv = [os.path.join(accounts.adapters_dir(), "codex"), "--account", "codex/a1", "exec"]
        self.assertEqual(sandbox.account_paths(argv, {}, reg, d), [acc])

    def test_git_worktree_dirs(self):
        d = tmpdir(self)
        repo, wt = os.path.join(d, "repo"), os.path.join(d, "wt")
        subprocess.run(["git", "init", "-q", repo], check=True)
        subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        subprocess.run(["git", "-C", repo, "worktree", "add", "-q", wt], check=True)
        dirs = [os.path.realpath(p) for p in sandbox.git_dirs(wt)]
        self.assertEqual(dirs[-1], os.path.join(repo, ".git"))
        self.assertTrue(dirs[0].startswith(os.path.join(repo, ".git", "worktrees")))
        self.assertEqual(sandbox.git_dirs(repo), [])   # a plain checkout's .git is inside it


class ConfigAndDoctorTest(LoopCase):
    def test_config_validates(self):
        self.assertIsNone(Config(self.proj).sandbox)
        self.assertEqual(Config(self.proj).sandbox_writable, [])
        self.config(sandbox="bwrap", sandbox_writable=["/opt/cache", "~/.cache"])
        self.assertEqual(Config(self.proj).sandbox, "bwrap")
        for bad in ({"sandbox": "yes"}, {"sandbox": True}, {"sandbox_writable": "/x"},
                    {"sandbox_writable": ["relative/path"]}):
            self.config(**dict({"sandbox": None, "sandbox_writable": []}, **bad))
            with self.assertRaises(osx.OSFailure):
                Config(self.proj)

    def test_doctor_row(self):
        empty = os.path.join(self.tmp, "empty-bin")
        os.makedirs(empty)
        self.assertEqual(doctor.sandbox_rows(self.proj, empty)[0][0], "info")
        self.assertIn("off", doctor.sandbox_rows(self.proj, empty)[0][1])
        self.config(sandbox="auto")
        sev, text, fix = doctor.sandbox_rows(self.proj, empty, "linux")[0]
        self.assertEqual(sev, "error")
        self.assertIn("bwrap is not on PATH", text)
        tool = os.path.join(empty, "bwrap")
        with open(tool, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(tool, 0o755)
        sev, text, fix = doctor.sandbox_rows(self.proj, empty, "linux")[0]
        self.assertEqual(sev, "info")
        self.assertIn("auto -> bwrap (%s)" % tool, text)
        broken = os.path.join(self.tmp, "broken-bin")
        os.makedirs(broken)
        with open(os.path.join(broken, "bwrap"), "w") as fh:
            fh.write("#!/bin/sh\necho 'bwrap: setting up uid map: Permission denied' >&2\nexit 1\n")
        os.chmod(os.path.join(broken, "bwrap"), 0o755)
        sev, text, fix = doctor.sandbox_rows(self.proj, broken, "linux")[0]
        self.assertEqual(sev, "error")
        self.assertIn("setting up uid map: Permission denied", text)


class SpawnTest(LoopCase):
    """agents.start under the sandbox: refused without the tool; wrapped with it."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        self.bin = os.path.join(self.tmp, "box-bin")
        os.makedirs(self.bin)
        self.record = os.path.join(self.tmp, "box-argv.json")
        self.command = [sys.executable, "-c", "print('agent ran')", "--model", "m"]   # python -c: the rest is sys.argv
        self.config(agents=dict({r: self.command for r in ROLES}))

    def fake_bwrap(self):
        """A bwrap that records its argv and runs the command after "--"."""
        tool = os.path.join(self.bin, "bwrap")
        with open(tool, "w") as fh:
            fh.write("#!%s\nimport json, os, sys\njson.dump(sys.argv, open(%r, 'w'))\n"
                     "rest = sys.argv[sys.argv.index('--') + 1:]\nos.execvp(rest[0], rest)\n"
                     % (sys.executable, self.record))
        os.chmod(tool, 0o755)
        return tool

    def start(self):
        cfg = Config(self.proj)
        return agents.start(cfg, "worker", "prompt", self.proj, os.path.join(self.tmp, "run"), 30)

    def test_missing_tool_refuses_before_anything_runs(self):
        self.config(sandbox="bwrap")
        with mock.patch.dict(os.environ, {"PATH": self.bin}):
            with self.assertRaises(sandbox.Unavailable):
                self.start()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "run", "agent-1.log")))

    def test_wrapped_under_tool(self):
        tool = self.fake_bwrap()
        self.config(sandbox="bwrap")
        with mock.patch.dict(os.environ, {"PATH": self.bin + os.pathsep + os.environ["PATH"]}):
            p = self.start()
            p.proc.wait(30)
        with open(self.record) as fh:
            argv = json.load(fh)
        self.assertEqual(argv[0], tool)
        self.assertEqual(argv[argv.index("--") + 1:], self.command)
        binds = [argv[i + 1] for i, a in enumerate(argv) if a == "--bind"]
        self.assertIn(os.path.realpath(self.proj), binds)
        self.assertIn(os.path.realpath(os.path.join(self.tmp, "run")), binds)
        self.assertEqual(p.argv, self.command)   # the cost rows name the agent, not bwrap
        with open(p.log) as fh:
            self.assertIn("agent ran", fh.read())

    def test_off_spawns_unchanged(self):
        self.fake_bwrap()
        with mock.patch.dict(os.environ, {"PATH": self.bin + os.pathsep + os.environ["PATH"]}):
            p = self.start()
            p.proc.wait(30)
        self.assertFalse(os.path.exists(self.record))
        self.assertEqual(p.proc.args, self.command)

    def test_issuer_turns_refusal_into_env(self):
        import ticket_issuer
        self.config(sandbox="bwrap")
        with mock.patch.dict(os.environ, {"PATH": self.bin}):
            with self.assertRaises(ticket_issuer.Stuck) as ctx:
                ticket_issuer.sandbox_check(Config(self.proj))
        self.assertEqual(ctx.exception.reason, "env")
        self.assertIn("bwrap is not on PATH", ctx.exception.text)


OFF_LINE = 'set devloop.sandbox to "off" in board/config.json'


class StableDefaultTest(LoopCase):
    """#48 (D-114 point 3): in the stable phase an unset devloop.sandbox runs agents as "auto"; an
    explicit "off" stays off; iterate and explore keep null as off. Every refusal names "off"."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"KEEPDAG_ROOT": self.proj})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        stay = mock.patch.object(userdir, "migrate", lambda home: None)
        stay.start()
        self.addCleanup(stay.stop)
        self.bin = os.path.join(self.tmp, "box-bin")
        os.makedirs(self.bin)
        self.record = os.path.join(self.tmp, "box-argv.json")
        self.command = [sys.executable, "-c", "print('agent ran')", "--model", "m"]
        self.config(agents=dict({r: self.command for r in ROLES}))
        self.run_dir = os.path.join(self.tmp, "run")

    def stand_in(self, name, after):
        """A `name` that records its argv (not the bwrap probe's) and execs the command `after` picks."""
        tool = os.path.join(self.bin, name)
        with open(tool, "w") as fh:
            fh.write("#!%s\nimport json, os, sys\nrest = %s\n"
                     "if rest != ['true']:\n    json.dump(sys.argv, open(%r, 'w'))\n"
                     "os.execvp(rest[0], rest)\n" % (sys.executable, after, self.record))
        os.chmod(tool, 0o755)
        return tool

    def stand_ins(self):
        """Both backends' stand-ins; returns the one this platform's "auto" picks (or skips)."""
        bwrap = self.stand_in("bwrap", "sys.argv[sys.argv.index('--') + 1:]")
        sbx = self.stand_in("sandbox-exec", "sys.argv[3:]")
        if sys.platform.startswith("linux"):
            return bwrap
        if sys.platform == "darwin":
            return sbx
        self.skipTest("no sandbox backend for platform %s" % sys.platform)

    def start(self, rules):
        return agents.start(Config(self.proj), "worker", "prompt", self.proj, self.run_dir, 30, rules=rules)

    def spawned(self, rules):
        with mock.patch.dict(os.environ, {"PATH": self.bin + os.pathsep + os.environ["PATH"]}):
            p = self.start(rules)
            p.proc.wait(30)
        return p

    def test_stable_unset_wraps_under_this_platforms_backend(self):
        tool = self.stand_ins()
        p = self.spawned(phase.STABLE)
        with open(self.record) as fh:
            argv = json.load(fh)
        self.assertEqual(argv[0], tool)
        self.assertEqual(argv[-len(self.command):], self.command)
        self.assertEqual(p.argv, self.command)
        with open(p.log) as fh:
            self.assertIn("agent ran", fh.read())

    def test_stable_explicit_off_is_not_wrapped(self):
        self.stand_ins()
        self.config(sandbox="off")
        p = self.spawned(phase.STABLE)
        self.assertFalse(os.path.exists(self.record))
        self.assertEqual(p.proc.args, self.command)

    def test_iterate_and_explore_unset_are_not_wrapped(self):
        self.stand_ins()
        for rules in (phase.ITERATE, phase.EXPLORE, None):
            p = self.spawned(rules)
            self.assertFalse(os.path.exists(self.record), rules)
            self.assertEqual(p.proc.args, self.command)

    def test_stable_unset_program_missing_refuses_before_anything_runs(self):
        with mock.patch.dict(os.environ, {"PATH": self.bin}):
            with self.assertRaises(sandbox.Unavailable):
                self.start(phase.STABLE)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "agent-1.log")))

    def test_mode_of_is_the_one_place(self):
        for cfg in (Cfg(), Cfg(sandbox=None)):
            self.assertEqual(sandbox.mode_of(cfg, rules=phase.STABLE), "auto")
            for rules in (None, phase.ITERATE, phase.EXPLORE):
                self.assertIsNone(sandbox.mode_of(cfg, rules=rules))
        self.assertIsNone(sandbox.mode_of(Cfg(sandbox="off"), rules=phase.STABLE))
        for mode in ("auto", "bwrap", "sandbox-exec"):
            for rules in (None, phase.ITERATE, phase.STABLE):
                self.assertEqual(sandbox.mode_of(Cfg(sandbox=mode), rules=rules), mode)

    def test_stable_default_resolves_as_auto(self):
        tool = self.stand_in("bwrap", "sys.argv[sys.argv.index('--') + 1:]")
        got = sandbox.resolve(Cfg(), path=self.bin, platform="linux", rules=phase.STABLE)
        self.assertEqual(got, ("bwrap", tool))
        self.assertEqual(got, sandbox.resolve(Cfg(sandbox="auto"), path=self.bin, platform="linux"))

    def refusal(self, cfg, path, platform, rules=None):
        with self.assertRaises(sandbox.Unavailable) as ctx:
            sandbox.resolve(cfg, path=path, platform=platform, rules=rules)
        return str(ctx.exception)

    def test_refusal_text_names_both_ways_out(self):
        empty = tmpdir(self)
        text = self.refusal(Cfg(), empty, "linux", phase.STABLE)
        for part in ("bwrap is not on PATH", "install bubblewrap", OFF_LINE, "unset", "stable"):
            self.assertIn(part, text)
        text = self.refusal(Cfg(), empty, "darwin", phase.STABLE)
        for part in ("sandbox-exec is not on PATH", "/usr/bin/sandbox-exec", OFF_LINE):
            self.assertIn(part, text)
        for mode in ("auto", "bwrap", "sandbox-exec"):
            for platform in ("linux", "darwin"):
                self.assertIn(OFF_LINE, self.refusal(Cfg(sandbox=mode), empty, platform))
        self.assertIn(OFF_LINE, self.refusal(Cfg(sandbox="auto"), empty, "win32"))
        broken = os.path.join(self.tmp, "broken-bin")
        os.makedirs(broken)
        with open(os.path.join(broken, "bwrap"), "w") as fh:
            fh.write("#!/bin/sh\necho 'bwrap: no namespace' >&2\nexit 1\n")
        os.chmod(os.path.join(broken, "bwrap"), 0o755)
        text = self.refusal(Cfg(sandbox="bwrap"), broken, "linux")
        self.assertIn("bwrap: no namespace", text)
        self.assertIn(OFF_LINE, text)

    def test_default_refusal_only_for_the_phase_default(self):
        empty = tmpdir(self)
        self.assertIn(OFF_LINE, sandbox.default_refusal(Cfg(), phase.STABLE, path=empty, platform="linux"))
        self.assertIsNone(sandbox.default_refusal(Cfg(sandbox="auto"), phase.STABLE, path=empty, platform="linux"))
        self.assertIsNone(sandbox.default_refusal(Cfg(), phase.ITERATE, path=empty, platform="linux"))
        self.stand_in("bwrap", "sys.argv[sys.argv.index('--') + 1:]")
        self.assertIsNone(sandbox.default_refusal(Cfg(), phase.STABLE, path=self.bin, platform="linux"))

    def test_doctor_row_in_stable(self):
        self.config(phase="stable")
        empty = tmpdir(self)
        rows = doctor.sandbox_rows(self.proj, empty, "linux")
        self.assertEqual(len(rows), 1)
        sev, text, fix = rows[0]
        self.assertEqual(sev, "error")
        self.assertIn("bubblewrap", text)
        self.assertIn(OFF_LINE, text)
        self.assertIn("install bubblewrap", fix)
        self.assertIn(OFF_LINE, fix)
        sev, text, fix = doctor.sandbox_rows(self.proj, empty, "darwin")[0]
        self.assertEqual(sev, "error")
        for part in ("sandbox-exec", OFF_LINE):
            self.assertIn(part, text)
            self.assertIn(part, fix)
        tool = self.stand_in("bwrap", "sys.argv[sys.argv.index('--') + 1:]")
        sev, text, fix = doctor.sandbox_rows(self.proj, self.bin, "linux")[0]
        self.assertEqual(sev, "info")
        for part in ("auto", "stable", tool):
            self.assertIn(part, text)
        self.config(phase="iterate")
        self.assertIn("off", doctor.sandbox_rows(self.proj, empty, "linux")[0][1])


def bwrap_works():
    tool = shutil.which("bwrap")
    if tool is None:
        return None, "bwrap is not installed"
    try:
        r = subprocess.run(sandbox.bwrap_argv(tool, ["true"], []), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "bwrap cannot run: %s" % exc
    if r.returncode != 0:
        return None, "bwrap cannot make namespaces here: %s" % r.stderr.strip()
    return tool, None


class RealBwrapTest(unittest.TestCase):
    def test_write_outside_fails_inside_succeeds(self):
        tool, why = bwrap_works()
        if tool is None:
            self.skipTest(why)
        d = tmpdir(self)
        inside, outside = os.path.join(d, "inside"), os.path.join(d, "outside")
        os.makedirs(inside)
        os.makedirs(outside)
        script = "echo in > %s/f; echo out > %s/f 2>/dev/null; exit 0" % (inside, outside)
        r = subprocess.run(sandbox.bwrap_argv(tool, ["sh", "-c", script], [inside]),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(os.path.join(inside, "f")))
        self.assertFalse(os.path.exists(os.path.join(outside, "f")))


if __name__ == "__main__":
    unittest.main()
