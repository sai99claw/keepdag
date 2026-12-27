"""#71: claude agents may not pull whole large files into their context (a PreToolUse hook in the
run's --settings, devloop/hooks/large_read.py), and agent output is capped (BASH_MAX_OUTPUT_LENGTH
for claude, tool_output_token_limit for codex). Run: cd tests_devloop && python3 -m unittest
test_context_limits"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from loop_harness import LOOP, LoopCase

sys.path.insert(0, os.path.join(LOOP, "hooks"))
sys.path.insert(0, os.path.join(os.path.dirname(LOOP), "scripts"))
import large_read  # noqa: E402

HOOK = os.path.join(LOOP, "hooks", "large_read.py")


class Files(unittest.TestCase):
    """A temp folder with big.txt (30000 bytes) and small.txt (100 bytes)."""

    def setUp(self):
        super().setUp()
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="large-read-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.big = self.write("big.txt", 30000)
        self.small = self.write("small.txt", 100)

    def write(self, name, size):
        path = os.path.join(self.dir, name)
        with open(path, "w") as fh:
            fh.write("x" * size)
        return path

    def hook(self, tool, tool_input, limit=20000, log=None, delegate=None, **extra):
        """(rc, the decision printed or None) of large_read.main on one hook input."""
        data = dict({"session_id": "s", "cwd": self.dir, "hook_event_name": "PreToolUse",
                     "tool_name": tool, "tool_input": tool_input}, **extra)
        argv = ["--limit", str(limit)] + (["--log", log] if log else []) + (["--delegate", delegate] if delegate else [])
        out = io.StringIO()
        rc = large_read.main(argv, io.StringIO(json.dumps(data)), out)
        return rc, (json.loads(out.getvalue()) if out.getvalue().strip() else None)


class HookScript(Files):
    def assertDenied(self, decision, path):
        self.assertIsNotNone(decision)
        out = decision["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn(path, out["permissionDecisionReason"])
        self.assertIn("grep -n", out["permissionDecisionReason"])
        return out["permissionDecisionReason"]

    def test_whole_read_of_a_large_file_is_denied(self):
        log = os.path.join(self.dir, "agent-1.hook.jsonl")
        rc, decision = self.hook("Read", {"file_path": self.big}, log=log)
        self.assertEqual(rc, 0)
        why = self.assertDenied(decision, self.big)
        self.assertIn("30000 bytes", why)
        with open(log) as fh:
            rows = [json.loads(line) for line in fh]
        self.assertEqual([(r["tool"], r["path"], r["bytes"], r["limit"]) for r in rows],
                         [("Read", self.big, 30000, 20000)])
        # null offset/limit are the same as none
        self.assertDenied(self.hook("Read", {"file_path": self.big, "offset": None, "limit": None})[1], self.big)

    def test_the_reason_carries_the_delegate_line(self):
        line = "You may run several helper agents (subagents) at once."
        why = self.assertDenied(self.hook("Read", {"file_path": self.big}, delegate=line)[1], self.big)
        self.assertIn("helper subagent", why)
        self.assertTrue(why.endswith(line), why)
        why = self.assertDenied(self.hook("Read", {"file_path": self.big})[1], self.big)
        self.assertNotIn("subagent", why)

    def test_allowed_reads(self):
        log = os.path.join(self.dir, "log.jsonl")
        cases = [
            ("ranged", {"file_path": self.big, "offset": 10, "limit": 50}, {}),
            ("limit only", {"file_path": self.big, "limit": 50}, {}),
            ("offset only", {"file_path": self.big, "offset": 1}, {}),
            ("pages", {"file_path": self.big, "pages": "1-2"}, {}),
            ("small file", {"file_path": self.small}, {}),
            ("missing file", {"file_path": os.path.join(self.dir, "nope.txt")}, {}),
            ("a folder", {"file_path": self.dir}, {}),
            ("an image", {"file_path": self.write("shot.PNG", 50000)}, {}),
            ("a pdf", {"file_path": self.write("doc.pdf", 50000)}, {}),
            ("inside a subagent", {"file_path": self.big}, {"agent_id": "a1", "agent_type": "general-purpose"}),
        ]
        for name, tool_input, extra in cases:
            with self.subTest(name):
                self.assertEqual(self.hook("Read", tool_input, log=log, **extra), (0, None))
        self.assertEqual(self.hook("Read", {"file_path": self.big}, limit=0), (0, None))
        self.assertEqual(self.hook("Read", {"file_path": self.big}, limit=40000), (0, None))
        self.assertEqual(self.hook("Edit", {"file_path": self.big, "old_string": "x", "new_string": "y"}), (0, None))
        self.assertFalse(os.path.exists(log))

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "root reads every file")
    def test_unreadable_path_is_allowed(self):
        locked = os.path.join(self.dir, "locked")
        os.makedirs(locked)
        path = os.path.join(locked, "big.txt")
        with open(path, "w") as fh:
            fh.write("x" * 30000)
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o755)
        self.assertEqual(self.hook("Read", {"file_path": path}), (0, None))

    def test_unstatable_and_malformed_inputs_are_allowed(self):
        self.assertEqual(self.hook("Read", {"file_path": "\0bad"}), (0, None))
        self.assertEqual(self.hook("Read", {"file_path": os.path.join(self.big, "under-a-file")}), (0, None))
        self.assertEqual(self.hook("Read", {}), (0, None))
        self.assertEqual(self.hook("Read", "not a dict"), (0, None))
        for stdin in ("", "not json", "[]", "null"):
            with self.subTest(stdin=stdin):
                out = io.StringIO()
                self.assertEqual(large_read.main(["--limit", "10"], io.StringIO(stdin), out), 0)
                self.assertEqual(out.getvalue(), "")
        out = io.StringIO()
        self.assertEqual(large_read.main(["--bogus"], io.StringIO("{}"), out), 0)
        self.assertEqual(out.getvalue(), "")

    def test_bash_cat_matcher(self):
        positives = ["cat big.txt", "cat " + self.big, "  cat big.txt  ", "cat -n big.txt", "cat -An big.txt",
                     "cat --number big.txt", "cat small.txt big.txt", "/bin/cat big.txt", "cat -- big.txt",
                     "cat 'big.txt'", 'cat "big.txt"']
        for command in positives:
            with self.subTest(command=command):
                rc, decision = self.hook("Bash", {"command": command, "description": "show"})
                self.assertEqual(rc, 0)
                self.assertEqual(decision["hookSpecificOutput"]["permissionDecision"], "deny", command)
                self.assertIn("cat", decision["hookSpecificOutput"]["permissionDecisionReason"])
        negatives = ["cat small.txt", "cat nope.txt", "cat big.txt | grep x", "cat big.txt | head -50",
                     "cat big.txt > copy.txt", "cat big.txt 2>/dev/null", "cat big.txt; echo", "cat big.txt && ls",
                     "cat $(echo big.txt)", "cat *.txt", "cat", "cat -", "grep -n x big.txt",
                     "sed -n '1,40p' big.txt", "head -50 big.txt", "tail -n 20 big.txt", "wc -c big.txt",
                     "cat -z big.txt", "cat --help", "echo cat big.txt", "cat 'big.txt", "python3 -c 'cat big.txt'",
                     "cat < big.txt", "cd sub && cat big.txt"]
        for command in negatives:
            with self.subTest(command=command):
                self.assertEqual(self.hook("Bash", {"command": command}), (0, None))
        self.assertEqual(self.hook("Bash", {"command": "cat big.txt"}, agent_id="a1"), (0, None))
        self.assertEqual(self.hook("Bash", {}), (0, None))

    def test_cat_targets(self):
        self.assertEqual(large_read.cat_targets("cat -n a b"), ["a", "b"])
        self.assertEqual(large_read.cat_targets("cat -- -n"), ["-n"])
        self.assertEqual(large_read.cat_targets("cat a | grep b"), [])
        self.assertEqual(large_read.cat_targets(None), [])

    def test_as_claude_code_runs_it(self):
        """The script as a command: hook JSON on stdin, the decision on stdout, exit 0."""
        data = {"session_id": "s", "cwd": self.dir, "hook_event_name": "PreToolUse", "tool_name": "Read",
                "tool_input": {"file_path": self.big}}
        r = subprocess.run([sys.executable, HOOK, "--limit", "20000"], input=json.dumps(data),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        data["tool_input"] = {"file_path": self.small}
        r = subprocess.run([sys.executable, HOOK, "--limit", "20000"], input=json.dumps(data),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class Builders(Files):
    """with_settings_hook / with_codex_option / with_context_limits on argv alone."""

    class Cfg:
        def __init__(self, limit, cap):
            self.values = {"large_read_bytes": limit, "bash_max_output": cap}

    def group(self):
        from core import agents
        return agents.large_read_hook(20000, "/r/agent-1.hook.jsonl", "Use helpers.")

    def test_hook_group(self):
        g = self.group()
        self.assertEqual(g["matcher"], "Read|Bash")
        (h,) = g["hooks"]
        self.assertEqual(h["type"], "command")
        self.assertIn(HOOK, h["command"])
        self.assertIn("--limit 20000 --log /r/agent-1.hook.jsonl --delegate 'Use helpers.'", h["command"])

    def test_settings_are_added(self):
        from core import agents
        got = agents.with_settings_hook(["/x/claude", "-p", "--model", "m"], self.group())
        self.assertEqual(got[:4], ["/x/claude", "-p", "--model", "m"])
        self.assertEqual(got[4], "--settings")
        self.assertEqual(json.loads(got[5]), {"hooks": {"PreToolUse": [self.group()]}})

    def test_existing_settings_and_hooks_are_kept(self):
        from core import agents
        own = {"matcher": "Bash", "hooks": [{"type": "command", "command": "guard.sh"}]}
        inline = json.dumps({"enableTerminalSandbox": False, "hooks": {"PreToolUse": [own], "Stop": [own]}})
        got = agents.with_settings_hook(["/x/claude", "-p", "--settings", inline, "--model", "m"], self.group())
        self.assertEqual(got[:3] + got[4:], ["/x/claude", "-p", "--settings", "--model", "m"])
        self.assertEqual(json.loads(got[3]), {"enableTerminalSandbox": False,
                                              "hooks": {"PreToolUse": [own, self.group()], "Stop": [own]}})
        # a settings file (relative to the cwd) and the --settings=X form, merged in order
        with open(os.path.join(self.dir, "s.json"), "w") as fh:
            json.dump({"model": "a", "hooks": {"PreToolUse": [own]}}, fh)
        got = agents.with_settings_hook(["/x/claude", "--settings", "s.json", "-p",
                                         "--settings=" + json.dumps({"model": "b"})], self.group(), self.dir)
        self.assertEqual(got[:2] + got[3:], ["/x/claude", "--settings", "-p"])
        self.assertEqual(json.loads(got[2]), {"model": "b", "hooks": {"PreToolUse": [own, self.group()]}})

    def test_unreadable_settings_leave_the_command_alone(self):
        from core import agents
        for value in ("missing.json", "{not json", "[1]"):
            with self.subTest(value=value):
                self.assertIsNone(agents.with_settings_hook(["/x/claude", "--settings", value], self.group(), self.dir))
                argv = ["/x/claude", "--settings", value]
                self.assertEqual(agents.with_context_limits(self.Cfg(20000, None), argv, self.dir), (argv, {}))

    def test_a_claude_agent_gets_bash(self):
        from core import agents
        want = {"CLAUDE_CODE_SHELL": "/bin/bash"} if os.access("/bin/bash", os.X_OK) else {}
        self.assertEqual(agents.with_bash(["/x/claude", "-p"], {}), want)
        self.assertEqual(agents.with_bash(["/x/claude", "-p"], {"CLAUDE_CODE_SHELL": "/bin/zsh"}), {})
        self.assertEqual(agents.with_bash(["codex", "exec"], {}), {})
        self.assertEqual(agents.with_bash([], {}), {})
        with mock.patch.object(agents, "BASH", "/nowhere/bash"):
            self.assertEqual(agents.with_bash(["claude"], {}), {})

    def test_with_context_limits(self):
        from core import agents
        argv, env = agents.with_context_limits(self.Cfg(20000, 15000), ["/x/claude", "-p"], self.dir,
                                               "/r/l.jsonl", "D.")
        self.assertEqual(env, {"BASH_MAX_OUTPUT_LENGTH": "15000"})
        self.assertEqual(argv[:3], ["/x/claude", "-p", "--settings"])
        self.assertEqual(json.loads(argv[3])["hooks"]["PreToolUse"][0]["matcher"], "Read|Bash")
        self.assertEqual(agents.with_context_limits(self.Cfg(None, 15000), ["/x/claude", "-p"]),
                         (["/x/claude", "-p"], {"BASH_MAX_OUTPUT_LENGTH": "15000"}))
        argv, env = agents.with_context_limits(self.Cfg(20000, 0), ["/x/claude", "-p"])
        self.assertEqual((argv[2], env), ("--settings", {}))
        for off in (self.Cfg(None, None), self.Cfg(0, 0), object(), None):
            with self.subTest(cfg=off):
                self.assertEqual(agents.with_context_limits(off, ["/x/claude", "-p"]), (["/x/claude", "-p"], {}))
        # codex: the token limit after exec (once); agy and other programs as configured
        self.assertEqual(agents.with_context_limits(self.Cfg(20000, 15000), ["codex", "exec", "--json", "-"]),
                         (["codex", "exec", "-c", "tool_output_token_limit=3750", "--json", "-"], {}))
        given = ["codex", "exec", "-c", "tool_output_token_limit=99", "-"]
        self.assertEqual(agents.with_context_limits(self.Cfg(20000, 15000), given), (given, {}))
        self.assertEqual(agents.with_context_limits(self.Cfg(20000, None), ["codex", "exec", "-"]),
                         (["codex", "exec", "-"], {}))
        for other in (["/x/agy", "--model", "g"], ["/x/agent.sh", "--model", "m"]):
            self.assertEqual(agents.with_context_limits(self.Cfg(20000, 15000), other), (other, {}))


class ThroughDevloop(LoopCase):
    """What agents.start gives a claude / codex / agy command, from board/config.json."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("DEVLOOP_SLOT", None)
        os.environ.pop("BASH_MAX_OUTPUT_LENGTH", None)
        os.environ["KEEPDAG_ROOT"] = self.proj
        self.env.pop("DEVLOOP_TICKET", None)
        self.env.pop("DEVLOOP_GROUP", None)

    def recorder(self, sub, name):
        """An executable <tmp>/<sub>/<name> that records {argv, env} to calls beside it and hands in."""
        path = os.path.join(self.tmp, sub, name)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            fh.write("#!/usr/bin/env python3\nimport json, os, sys\nsys.stdin.read()\n"
                     "open(os.path.join(os.path.dirname(__file__), 'calls'), 'a').write(json.dumps("
                     "dict({'argv': sys.argv[1:], 'env': os.environ.get('BASH_MAX_OUTPUT_LENGTH')}, **{'shell': v for k, v in "
                     "os.environ.items() if k == 'CLAUDE_CODE_SHELL'})) + '\\n')\n"
                     "open(os.environ['DEVLOOP_RESULT'], 'w').write('{\"kind\": \"done\"}')\n")
        os.chmod(path, 0o755)
        return path

    def last_call(self, exe):
        with open(os.path.join(os.path.dirname(exe), "calls")) as fh:
            return [json.loads(line) for line in fh][-1]

    def run_with(self, exe, args, **devloop):
        from core import agents
        from core.config import Config
        with open(os.path.join(self.proj, "board", "config.json")) as fh:
            agents_cfg = json.load(fh)["devloop"]["agents"]
        chain = [[exe] + args]
        self.config(agents=dict(agents_cfg, worker=chain, worker_simple=chain), **devloop)
        run_dir = os.path.join(self.tmp, "run-%s" % os.path.basename(os.path.dirname(exe)))
        hand = agents.start(Config(self.proj), "worker", "go\n", self.proj, run_dir, 30).finish()
        self.assertEqual(hand.result, {"kind": "done"})
        return self.last_call(exe), run_dir

    def settings_of(self, argv):
        self.assertEqual(argv.count("--settings"), 1, argv)
        return json.loads(argv[argv.index("--settings") + 1])

    def test_defaults(self):
        from core import config as config_mod
        self.assertEqual(config_mod.DEFAULTS["large_read_bytes"], 20000)
        self.assertEqual(config_mod.DEFAULTS["bash_max_output"], 15000)

    def test_claude_gets_the_hook_and_the_cap(self):
        exe = self.recorder("c1", "claude")
        args = ["-p", "--model", "m", "--settings", '{"enableTerminalSandbox": false}']
        call, run_dir = self.run_with(exe, args, large_read_bytes=20000, bash_max_output=15000)
        self.assertEqual(call["env"], "15000")
        self.assertEqual(call["shell"], "/bin/bash")
        settings = self.settings_of(call["argv"])
        self.assertIs(settings["enableTerminalSandbox"], False)
        (group,) = settings["hooks"]["PreToolUse"]
        self.assertEqual(group["matcher"], "Read|Bash")
        command = group["hooks"][0]["command"]
        self.assertIn(HOOK, command)
        log = os.path.join(run_dir, "agent-1.hook.jsonl")
        self.assertIn(log, command)
        self.assertNotIn("--delegate", command)       # the harness pins delegate_reading to []
        # the hook command as the CLI would run it (through a shell) denies a big whole read and logs it
        big = os.path.join(self.tmp, "big.txt")
        with open(big, "w") as fh:
            fh.write("x" * 30000)
        r = subprocess.run(command, shell=True, input=json.dumps({
            "cwd": self.proj, "hook_event_name": "PreToolUse", "tool_name": "Read",
            "tool_input": {"file_path": big}}), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        with open(log) as fh:
            self.assertEqual(json.loads(fh.readline())["path"], big)

    def test_a_delegating_run_puts_the_delegate_line_in_the_hook(self):
        from core import agents
        exe = self.recorder("c2", "claude")
        call, run_dir = self.run_with(exe, ["-p", "--model", "opus"], delegate_reading=["worker"],
                                      large_read_bytes=20000)
        command = self.settings_of(call["argv"])["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertIn("--delegate", command)
        self.assertIn(agents.delegate_line("sonnet").split(" - ")[0], command)
        with open(os.path.join(run_dir, "prompt.md")) as fh:       # the prompt keeps the line too
            self.assertIn(agents.delegate_line("sonnet"), fh.read())
        self.assertIn("Agent", call["argv"])

    def test_off(self):
        for n, (limit, cap) in enumerate(((None, None), (0, 0))):
            with self.subTest(limit=limit, cap=cap):
                exe = self.recorder("off%d" % n, "claude")
                args = ["-p", "--model", "m", "--settings", '{"enableTerminalSandbox": false}']
                call, _ = self.run_with(exe, args, large_read_bytes=limit, bash_max_output=cap)
                self.assertEqual(call, {"argv": args, "env": None, "shell": "/bin/bash"})

    def test_other_clis(self):
        codex = self.recorder("x1", "codex")
        call, _ = self.run_with(codex, ["exec", "--json", "--model", "g", "-"], large_read_bytes=20000,
                                bash_max_output=15000)
        self.assertEqual(call, {"argv": ["exec", "-c", "tool_output_token_limit=3750", "--json", "--model", "g", "-"],
                                "env": None})
        agy = self.recorder("x2", "agy")
        call, _ = self.run_with(agy, ["--model", "g"], large_read_bytes=20000, bash_max_output=15000)
        self.assertEqual(call, {"argv": ["--model", "g"], "env": None})

    def test_validation(self):
        from core.config import Config
        from core import osx
        for key in ("large_read_bytes", "bash_max_output"):
            for bad in (-1, True, "20000", 1.5):
                with self.subTest(key=key, bad=bad):
                    self.config(**{key: bad})
                    with self.assertRaises(osx.OSFailure) as ctx:
                        Config(self.proj)
                    self.assertIn("devloop." + key, str(ctx.exception))
            self.config(**{key: None})
            Config(self.proj)

    def test_doctor_rows(self):
        import doctor
        self.config(large_read_bytes=20000, bash_max_output=15000)
        read, out = doctor.context_rows(self.proj)[:2]
        self.assertEqual(read[0], "info")
        self.assertIn("devloop.large_read_bytes: 20000", read[1])
        self.assertIn("BASH_MAX_OUTPUT_LENGTH=15000", out[1])
        self.assertIn("tool_output_token_limit=3750", out[1])
        self.assertIn("agy agents: not capped", out[1])
        self.config(large_read_bytes=None, bash_max_output=0)
        read, out = doctor.context_rows(self.proj)[:2]
        self.assertIn("off", read[1])
        self.assertIn("off", out[1])


if __name__ == "__main__":
    unittest.main()
