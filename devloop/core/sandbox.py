"""The write sandbox around every agent process devloop starts (#44).

board/config.json devloop.sandbox picks it: "off" leaves every command as it is; null (the
default) is off too, except in the stable phase (core/phase.Rules.sandbox_default, D-114), where
it runs as "auto"; "bwrap" (Linux, bubblewrap), "sandbox-exec" (macOS) or "auto" (bwrap on Linux,
sandbox-exec on macOS) wrap each agent command so that the process and everything it starts can
read the whole file system but write only to:

- its working directory (the worktree or clone it runs in) and, when that is a git worktree, the
  worktree's git folder and the repository's common git folder (a commit writes objects and refs
  there);
- its run dir (prompt, log, result.json);
- the system temp dir (tempfile.gettempdir(), as the agent's environment names it);
- the account folder the command uses: an adapter command's <registry>/<cli>/<name>; a plain
  claude command's $CLAUDE_CONFIG_DIR (else ~/.claude and ~/.claude.json); a plain codex
  command's $CODEX_HOME (else ~/.codex);
- every path in devloop.sandbox_writable (absolute or ~/...).

Agents never write the pool clone: the scripts around them do (the consolidator runs with the
pool as its working directory, so it is writable for that role only). The network is kept.

When the configured tool is not on PATH, bwrap cannot make the namespaces it needs here (probed
once per process), or "auto" has no backend for the platform, Unavailable is raised before anything starts: devloop never falls back to running unsandboxed. Its text names the
way out: the platform's fix, or devloop.sandbox "off". The mode is resolved only here (mode_of):
callers pass the phase's rules and never compare phase names.
Paths that do not exist are left out (bwrap cannot bind them; nothing can be written there anyway
without creating a parent, which stays read-only).
"""

import os
import shutil
import subprocess
import sys
import tempfile

from . import accounts, osx

MODES = (None, "off", "auto", "bwrap", "sandbox-exec")
OFF = (None, "off")
BACKENDS = ("bwrap", "sandbox-exec")


OFF_LINE = 'set devloop.sandbox to "off" in board/config.json'
HOW = {"bwrap": "install bubblewrap (e.g. apt-get install bubblewrap)",
       "sandbox-exec": "sandbox-exec ships with macOS at /usr/bin/sandbox-exec; put /usr/bin on PATH"}


class Unavailable(osx.OSFailure):
    """The configured sandbox cannot be used here: no agent may start. `fix` names the ways out."""

    def __init__(self, text, fix=None):
        super().__init__(text)
        self.fix = fix or OFF_LINE


def _setting(cfg):
    """devloop.sandbox as written (None for null, absent or a stand-in cfg without it)."""
    if cfg is None:
        return None
    values = getattr(cfg, "values", None)
    mode = values.get("sandbox") if isinstance(values, dict) else getattr(cfg, "sandbox", None)
    # Config validates the type; anything that is not a string (a stand-in cfg in tests) is unset.
    return mode if isinstance(mode, str) else None


def from_default(cfg, rules):
    """True when the mode comes from the phase's default: the key is unset and rules say sandbox."""
    return _setting(cfg) is None and rules is not None and bool(getattr(rules, "sandbox_default", False))


def mode_of(cfg, rules=None):
    """The sandbox mode in force (None = off): "off" -> None; another string -> itself; unset ->
    "auto" when `rules` (core/phase.Rules) has sandbox_default, else None."""
    mode = _setting(cfg)
    if mode is None:
        return "auto" if from_default(cfg, rules) else None
    return None if mode in OFF else mode


def _said(cfg, mode, rules):
    """How the mode reads in a refusal: the setting, or that it is unset and the phase runs it."""
    if from_default(cfg, rules):
        return 'devloop.sandbox is unset and the stable phase runs it as "auto" (D-114)'
    return "devloop.sandbox is %r" % (mode,)


def backend_for(mode, platform=None):
    """The backend name for `mode` on `platform` (sys.platform), None for off. Raises Unavailable
    when "auto" has none for the platform, or the backend does not run there."""
    if mode in OFF:
        return None
    platform = sys.platform if platform is None else platform
    if mode == "auto":
        if platform.startswith("linux"):
            return "bwrap"
        if platform == "darwin":
            return "sandbox-exec"
        raise Unavailable('devloop.sandbox is "auto" but there is no sandbox for platform %s: '
                          '%s to run agents unsandboxed' % (platform, OFF_LINE))
    if mode not in BACKENDS:
        raise Unavailable("devloop.sandbox %r is not one of %s" % (mode, ", ".join(
            "null" if m is None else m for m in MODES)))
    return mode


def find_tool(backend, path=None):
    """The absolute path of the backend's program on PATH string `path` (None = os.environ's), or None."""
    return shutil.which(backend, path=path)


def resolve(cfg, path=None, platform=None, rules=None):
    """(backend, tool path) for mode_of(cfg, rules), or (None, None) when off. Raises Unavailable
    when the backend's program is missing."""
    mode = mode_of(cfg, rules)
    backend = backend_for(mode, platform)
    if backend is None:
        return None, None
    tool = find_tool(backend, path)
    if tool is None:
        fix = "%s, or %s" % (HOW[backend], OFF_LINE)
        raise Unavailable("%s but %s is not on PATH, so no agent starts (devloop does not run agents "
                          "unsandboxed when a sandbox is configured): %s"
                          % (_said(cfg, mode, rules), backend, fix), fix)
    if backend == "bwrap":
        why = bwrap_probe(tool)
        if why is not None:
            fix = "allow unprivileged user namespaces, or %s" % OFF_LINE
            raise Unavailable("%s but %s cannot make a sandbox here, so no agent starts (devloop does "
                              "not run agents unsandboxed when a sandbox is configured): %s; %s"
                              % (_said(cfg, mode, rules), tool, why, fix), fix)
    return backend, tool


def default_refusal(cfg, rules, path=None, platform=None):
    """The refusal text when the phase's default sandbox (key unset, rules.sandbox_default) cannot
    be used here; None otherwise (an explicit mode, off, or usable)."""
    if not from_default(cfg, rules):
        return None
    try:
        resolve(cfg, path, platform, rules)
    except Unavailable as exc:
        return str(exc)
    return None


PROBE_TIMEOUT = 30
_probed = {}


def bwrap_probe(tool):
    """None when `tool` can make a user namespace (it runs `true` under `--ro-bind / /`), else why
    not. Asked once per tool path per process."""
    if tool not in _probed:
        try:
            r = subprocess.run([tool, "--ro-bind", "/", "/", "--", "true"], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=PROBE_TIMEOUT)
            why = None if r.returncode == 0 else (
                (r.stderr or r.stdout).strip().splitlines() or ["rc %s" % r.returncode])[-1]
        except (OSError, subprocess.SubprocessError) as exc:
            why = str(exc) or type(exc).__name__
        _probed[tool] = why
    return _probed[tool]


def _expand(p, home):
    return os.path.join(home, p[2:]) if p.startswith("~/") else p


def git_dirs(cwd):
    """The git folders a commit in `cwd` writes outside it: for a worktree (cwd/.git is a file
    `gitdir: X`) X and X's common dir; [] otherwise."""
    dot = os.path.join(cwd, ".git")
    if not os.path.isfile(dot):
        return []
    try:
        with open(dot) as fh:
            line = fh.read().strip()
    except OSError:
        return []
    if not line.startswith("gitdir:"):
        return []
    gitdir = line[len("gitdir:"):].strip()
    gitdir = gitdir if os.path.isabs(gitdir) else os.path.normpath(os.path.join(cwd, gitdir))
    out = [gitdir]
    try:
        with open(os.path.join(gitdir, "commondir")) as fh:
            common = fh.read().strip()
        out.append(common if os.path.isabs(common) else os.path.normpath(os.path.join(gitdir, common)))
    except OSError:
        pass
    return out


def account_paths(argv, env, registry, home):
    """The folders (and files) the command's CLI keeps its login and state in."""
    aid = accounts.account_of(argv)
    if aid is not None:
        cli, name = aid.split("/", 1)
        return [os.path.join(registry, cli, name)]
    name = os.path.basename(str(argv[0])) if argv else ""
    if name == "claude":
        given = env.get("CLAUDE_CONFIG_DIR")
        return [given] if given else [os.path.join(home, ".claude"), os.path.join(home, ".claude.json")]
    if name == "codex":
        return [env.get("CODEX_HOME") or os.path.join(home, ".codex")]
    return []


def writable_paths(argv, cwd, run_dir, env, registry, extra=(), home=None, tmp=None):
    """The real paths the sandboxed `argv` may write, existing ones only, without repeats, in order."""
    home = accounts.real_home() if home is None else home
    if tmp is None:
        tmp = env.get("TMPDIR") or tempfile.gettempdir()
    cands = [cwd] + git_dirs(cwd) + [run_dir, tmp] + account_paths(argv, env, registry, home) \
        + [_expand(p, home) for p in extra]
    out = []
    for p in cands:
        if not p:
            continue
        real = os.path.realpath(p)
        if os.path.exists(real) and real not in out:
            out.append(real)
    return out


def bwrap_argv(tool, argv, paths):
    """`argv` under bubblewrap: the whole file system read-only, `paths` bound read-write over it,
    a fresh /dev and /proc (own pid namespace, which --proc needs), the network shared; the
    sandbox dies with devloop's process."""
    out = [tool, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid",
           "--die-with-parent"]
    for p in paths:
        out += ["--bind", p, p]
    return out + ["--"] + list(argv)


def _quote(p):
    return '"%s"' % p.replace("\\", "\\\\").replace('"', '\\"')


def sandbox_profile(paths):
    """A sandbox-exec (SBPL) profile: everything allowed except file writes, which are allowed
    under each folder of `paths` (subpath), at each file of `paths` (literal) and under /dev."""
    allow = ['(subpath "/dev")']
    for p in paths:
        allow.append("(%s %s)" % ("subpath" if os.path.isdir(p) else "literal", _quote(p)))
    return "\n".join(["(version 1)", "(allow default)", "(deny file-write*)",
                      "(allow file-write*", *("    " + a for a in allow), ")", ""])


def sandbox_exec_argv(tool, argv, paths):
    return [tool, "-p", sandbox_profile(paths)] + list(argv)


def wrap(backend, tool, argv, paths):
    """`argv` wrapped for `backend` (None = unchanged)."""
    if backend is None:
        return list(argv)
    if backend == "bwrap":
        return bwrap_argv(tool, argv, paths)
    if backend == "sandbox-exec":
        return sandbox_exec_argv(tool, argv, paths)
    raise Unavailable("unknown sandbox backend %r" % (backend,))


def wrap_for(cfg, argv, cwd, run_dir, env, rules=None):
    """The command devloop spawns for `argv` under mode_of(cfg, rules): `argv` itself when the
    sandbox is off. Raises Unavailable when it is on and cannot be used."""
    backend, tool = resolve(cfg, path=(env or os.environ).get("PATH"), rules=rules)
    if backend is None:
        return argv
    env = os.environ if env is None else env
    extra = (getattr(cfg, "values", {}) or {}).get("sandbox_writable") or []
    paths = writable_paths(argv, os.path.abspath(cwd or os.getcwd()), run_dir, env,
                           accounts.registry_dir(cfg), extra)
    return wrap(backend, tool, argv, paths)


def describe(cfg, path=None, platform=None, rules=None):
    """(severity, text, fix) for actl doctor: the mode in force and whether its tool is there."""
    mode = mode_of(cfg, rules)
    if mode is None:
        return ("info", "devloop.sandbox: off (agents may write anywhere the user can)",
                None)
    try:
        backend, tool = resolve(cfg, path, platform, rules)
    except Unavailable as exc:
        return ("error", str(exc), exc.fix)
    shown = mode if mode == backend else "%s -> %s" % (mode, backend)
    if from_default(cfg, rules):
        shown = "unset -> %s (stable phase) -> %s" % (mode, backend)
    return ("info", "devloop.sandbox: %s (%s)" % (shown, tool), None)
