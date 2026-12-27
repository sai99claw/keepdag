"""Start one LLM agent (worker, verifier, reviewer, fixer, creator, consolidator) and collect it.

An agent gets a prompt on stdin, works in `cwd`, and must write its hand-in as JSON to the path
in $DEVLOOP_RESULT before it exits. Nothing else is read from it.

Each role has a chain of commands (D-049 ②, D-084): the first one that exists is started; when a
run ends without a hand-in and its log says the account is out of quota, the next command is
tried with the same prompt, except for its memory: a prompt that holds MEMORY_MARK gets, at each
command start, the role and model memory of the command being started (memory.for_prompt, #37), and
that attempt's prompt is saved as prompt-<n>.md beside agent-<n>.log (prompt.md is the latest). When the last command of the chain says quota and the caller
passed `on_quota` (the issuer does, the opener does not), the run waits for the reset its message
names (quota_reset) or devloop.quota_retry_seconds, then starts the chain again from its first
command (D-091); a command of the chain that was parked when the wait began and is free again
before the reset (a login-ok, a cleared record) ends the wait early (#69). A ticket may ask for a reasoning effort (D-047); it replaces the
command's own `--effort`.

A chain entry may be a tier {"rotate": [command, ...]} (#180): each chain start (agents.start with
first 0, and every start of the chain again after a wait) takes one step on every tier of two or
more members (core/rotation.py) and tries that tier's members from the stepped one on, wrapping
around; the fall-through rules above apply to that order. Pending.index stays the position in the
configured chain (Config.agent_chain); a start with first > 0 tries the configured order and takes
no step.

A quota message with a readable reset cools the command machine-wide (core/cooldown.py): every
chain start skips a cooling command (fell_back_from outcome "cooling"). When every command left
is cooling, a caller with `on_quota` waits for the earliest reset (hook "wait" with row None when
nothing ran) and one without gets a Hand with `cooling` set at once. With devloop.availability set
(#53, core/availability.py), every chain start and every poll of a parked wait first asks the
project's probe (cached machine-wide) and drops the records its usable rows clear, so a command
whose quota came back before its stored reset is tried again. A "usable": false command row naming a
command's cooldown key skips that command at that chain start (fell_back_from outcome
UNUSABLE_OUTCOME; nothing is stored) and counts as parked like a cooling one.

A run that ends with no hand-in, not timed out and a non-zero exit code, whose CLI error text holds
a LOGIN_SIGNS phrase, is a login failure (checked before quota): its program is parked machine-wide
as needs_login (fell_back_from / cost outcome "needs login") until `actl tickets login-ok`, and the
first such failure sends one env page "login-<program>". Issue #79: with devloop.login_reprobe_seconds
set (default 60; null = park at once), the run first waits that long (no slot held) and re-probes
once per run: with devloop.availability set the probe runs once, uncached, and a row saying the
account is usable with "state": "ok" makes the failure transient (outcome RELOGIN_OUTCOME); in every
other case (T-h: a quota row without "state" proves no login) one real minimal agent call of the same
command in the same environment decides (availability.login_probe, at most one per account per
LOGIN_PROBE_WINDOW): it works -> transient (RELOGIN_OUTCOME), it says login again -> parked and paged,
the page naming the call's command line and output tail. Nothing is parked or paged unless the minimal
call or the command run again also says its login failed. A run that writes a hand-in closes its command's open login and credit pages
(core/envpages.py). A chain whose every command is parked
(needs_login, no_credit or cooling) waits like a cooling one, re-reading the file every
devloop.poll_seconds.

Prompt size (#82), for every role: a command whose known limit (prompt_limit: devloop.prompt_limits,
else PROMPT_LIMITS, e.g. agy's 120 KiB) is below the prompt it would get (prompt_for, in UTF-8
bytes) is not started: its tried row has outcome TOO_LARGE_OUTCOME with the bytes and the limit, and
the chain falls through as for a missing command. A run that exits non-zero with no hand-in whose
log says its adapter refused the prompt for its size (prompt_refused; checked before login) is the
same: not the agent's failure, nothing parked, the command skipped for the rest of the run. When no
command of a chain start can take the prompt and none is parked, nothing more runs: the Hand has
`too_large` set and a why naming the size and each command's limit.

An abnormally large prompt (D-147): with devloop.prompt_max_bytes set, start() measures the prompt
the chain's first command would get once, before any command (or machine slot) is taken; over the
threshold nothing starts and finish() hands in at once with `too_large` set (max_bytes named).
Either way Hand.too_large is core/promptsize.py's record (size, threshold or each command's limit,
the largest `## ` sections, the prompt file): every caller stops without counting a round or
retrying and pages the main session (promptsize.page_text / ask).

A run that fails the same way with a CREDIT_SIGNS phrase instead (checked after login, before quota)
has no credit (#33). Each credit line a wrapper member reported ("<member>: ...", member_of) gives
that member a no_credit record that parks nothing, and the member's first such failure sends one env
page "credit-<member>". When the rest of the text says quota (another member's quota line), the run
counts as out of quota and its reset is the earliest one among the members (reset_of, #32).
Otherwise the command itself, exactly as configured (cooldown.credit_key), is no_credit (outcome
"no credit") until its re-check devloop.no_credit_recheck_hours later; its first failure sends the
one env page "credit-<member or name>". A login or credit page is not written again while an unread
one of that name is in the inbox (Pool.report once, #49). A parked chain whose commands are only no_credit or cooling
waits and is never handed off because of the no_credit ones.

An adapter command (accounts.account_of) is named and parked by its account id instead (#188):
rows, the live record, fell_back_from, Hand.cooling and the pages "login-<id>" / "credit-<id>".

A caller that passes `handoff_after` (seconds; the issuer passes devloop.handoff_wait_minutes) does
not wait on a parked chain whose earliest quota reset is further away than that or that has no
quota record (needs_login never resets; no_credit records do not count): finish() raises LongWait
instead. A caller that passes `quota_waits_only` (memory_keeper, #49) waits on a parked chain
only while one of its records is a quota record: a chain parked only by no_credit or needs_login
records is not waited (re-running nothing) and finish() raises LongWait with `until` None.

A run that fails the same way with a MODEL_SIGNS phrase instead (checked after login, credit and
quota) has an invalid or unavailable model: nothing is written to the cooldown file, the first
such failure sends one env page "model-<cooldown key>" (closed by a hand-in of the same command
via _close_pages), and the chain falls through with outcome MODEL_OUTCOME ("model not available")
and a fresh clock. When no command is left, the run waits for the chain's parked commands as a
parked chain does; with none parked it ends with a Hand (bad_model=True) whose why names every
refused model.

Cost (D-045, D-084): every run records role, model, effort, seconds, tokens (input, output, cache
read, cache write), dollars, session id, outcome and run dir (and for claude runs with modelUsage,
"models_used": sorted keys of modelUsage). A run that was stopped (timeout)
prints no usage; its tokens are then read from the CLI's transcript (D-076 #124). A codex log
(`exec --json` turn.completed events) is summed, and its dollars come from devloop.prices[model]
or stay unknown; a claude row keeps the CLI's own total_cost_usd. A run its
caller stopped before collecting it (Pending.stop) gets the same row with outcome "interrupted".

finish(watch, interval) waits for the running command in slices of `interval` seconds and calls
watch() between them; when it returns true the run is stopped (Pending.stop) and the Hand has
`stopped` set, the "interrupted" row as its cost and a problem() saying why.
"""

import calendar
import glob
import hashlib
import json
import math
import os
import re
import shlex
import string
import subprocess
import sys
import time

from . import accounts, availability, codemap, cooldown, failures, inflight, osx, promptsize, rotation, sandbox, slots

PROMPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
QUOTA_SIGNS = ("usage limit", "rate limit", "quota", "limit reached",
               "out of credits", "too many requests", "resource exhausted")
LOGIN_SIGNS = ("not logged in", "please run /login", "run /login", "claude auth login", "login expired",
               "oauth token has expired", "oauth token revoked", "oauth access token is invalid",
               "invalid api key", "invalid auth token", "failed to authenticate", "authentication required",
               "sign in again", "log in again", "reached its time limit", "refresh token has expired",
               "no codex credentials", "run codex login")
CREDIT_SIGNS = ("credit balance is too low", "credit balance too low")
MODEL_SIGNS = ("issue with the selected model", "invalid model selection", "is not recognized as a known model")
MODEL_OUTCOME = "model not available"
NO_CREDIT_RECHECK_HOURS = 6   # default of devloop.no_credit_recheck_hours
# issue #79: the fell_back_from outcome of a login failure the re-probe cleared (the command ran again)
RELOGIN_OUTCOME = "login failed, re-probed ok"
# issue #90: the fell_back_from outcome of a command a "usable": false probe row skipped at a chain start
UNUSABLE_OUTCOME = "not usable (probe)"


# Roles that start without a machine slot (issue #7): the opener (also when revising) and memory
# consolidation never wait for a regression or for other agents.
NO_SLOT_ROLES = ("creator", "consolidator", "consolidator_peer")

AGENT_LIMIT = "devloop.agent_timeout_seconds"   # the limit a run started with no limit name has


class Hand:
    """What came back from one agent run."""

    def __init__(self, role, result, rc, timed_out, log, cost, why=None, cooling=None, stopped=False,
                 argv=None, timing=None, too_large=None, running=None, bad_model=False):
        self.role, self.result, self.rc, self.timed_out = role, result, rc, timed_out
        self.bad_model = bad_model
        # a timed-out run: running_text() of the processes it had started that still ran when it
        # was stopped (None = not recorded)
        self.running = running
        # #82 / D-147: no command of the chain could take the prompt for its size, or it is over
        # devloop.prompt_max_bytes: core/promptsize.py's record (`why` says so); None otherwise
        self.too_large = too_large
        # a timed-out run's (limit, limit name, seconds since start, slot wait, quota/parked wait)
        self.timing = timing
        self.argv = argv         # the command that ran, as configured (None when nothing ran)
        self.log, self.cost, self.why = log, cost, why
        self.stopped = stopped   # finish()'s watch stopped the run
        # nothing ran, every command was parked: {"until": epoch, "text", "command": key,
        # "state": "quota" | "needs_login" | "no_credit"}; a login park has the program as
        # command, a no_credit park its credit_key (an adapter command: its account id), both
        # the record's text
        self.cooling = cooling

    @property
    def kind(self):
        return (self.result or {}).get("kind")

    def problem(self):
        """Why this hand-in cannot be used, or None."""
        if self.why:
            return self.why
        if self.timed_out:
            running = "" if self.running is None else "; " + self.running
            if self.timing is None:
                return "%s ran out of time and was stopped%s" % (self.role, running)
            limit, name, ran, slot, quota = self.timing
            return ("%s ran out of time and was stopped: its limit was %d s (%s); %d s passed since it "
                    "started, of which %d s waiting for a slot (devloop.machine_slots) and %d s waiting "
                    "for a quota reset or a parked command, which do not count%s"
                    % (self.role, limit, name or AGENT_LIMIT, ran, slot, quota, running))
        if self.result is None:
            return "%s exited (rc %s) without writing result.json; log: %s" % (
                self.role, self.rc, self.log)
        return None


RUNNING_MOST, RUNNING_WIDTH = 10, 200   # processes named in a timeout's text, characters of each


def running_text(procs, leader):
    """What a timed-out command was waiting on: the processes of its group (osx.group_processes,
    None = they could not be listed) other than `leader`, the command itself, oldest first."""
    if procs is None:
        return "processes still running when it was stopped: could not be listed"
    procs = [p for p in procs if p[0] != leader]
    if not procs:
        return "processes still running when it was stopped: none besides the command itself"
    lines = ["pid %d (%d s) %s" % (pid, secs, cmd[:RUNNING_WIDTH]) for pid, secs, cmd in procs[:RUNNING_MOST]]
    more = " and %d more" % (len(procs) - RUNNING_MOST) if len(procs) > RUNNING_MOST else ""
    return "processes still running when it was stopped: %s%s" % ("; ".join(lines), more)


# ---------------------------------------------------------------- prompts

def raw(name):
    """A prompt file with no placeholders, as written."""
    path = os.path.join(PROMPTS, name)
    try:
        with open(path) as fh:
            return fh.read()
    except OSError as exc:
        raise osx.OSFailure(osx.explain(exc, "cannot read prompt %s" % path))


WEB_LIMIT = 8000              # characters of web input passed on
MARK_OPEN, MARK_CLOSE = "<<<WEB INPUT", "WEB INPUT>>>"


def web_guarded(text):
    """Web text cleaned (control characters, our own markers, length) and wrapped behind the
    injection check in prompts/web-guard.md."""
    clean = "".join(c for c in text if c in "\n\t" or ord(c) >= 32)
    clean = clean.replace(MARK_OPEN, "").replace(MARK_CLOSE, "")[:WEB_LIMIT]
    return "%s\n\n%s\n%s\n%s" % (raw("web-guard.md"), MARK_OPEN, clean, MARK_CLOSE)


# Where a prompt's memory section goes: Pending replaces it, per command start, with the role and
# model memory of the command it starts (#37).
MEMORY_MARK = "<<devloop:memory>>"
# Where a prompt names its code map: start() builds the map of the agent's cwd into
# <run_dir>/code-map.md and puts that path (or why there is none) here (D-115).
CODE_MAP_MARK = "<<devloop:code-map>>"
# Where a prompt takes the project's test guide (tests.guide, #72): start() puts the guide's text
# read from the agent's cwd (codemap.guide_section) here, or nothing when there is none.
TEST_GUIDE_MARK = "<<devloop:test-guide>>"


# In every role's prompt (render; the opener's adds it itself): only claude has the hook that refuses such a search (hooks/large_read.py)
SEARCH_LINE = ("Search only inside this project and the folders this prompt names, never the whole disk or home folder "
               "(no `find /`, `grep -r ... /`, `~`); a file that is not there is reported as missing, not hunted for.")


def render(name, values):
    """Fill a prompt template and end it with SEARCH_LINE; unknown {names} are left as written."""
    class Keep(dict):
        def __missing__(self, key):
            return "{" + key + "}"
    return string.Formatter().vformat(raw(name), (), Keep(values)).rstrip("\n") + "\n\n" + SEARCH_LINE + "\n"


# ---------------------------------------------------------------- commands

def with_effort(argv, effort):
    """The command with its reasoning effort set to `effort` (when the command takes one)."""
    argv = list(argv)
    if not effort:
        return argv
    if effort not in EFFORTS:
        raise osx.OSFailure("effort %r is not one of %s" % (effort, ", ".join(EFFORTS)))
    if "--effort" in argv:
        i = argv.index("--effort")
        if i + 1 < len(argv):
            argv[i + 1] = effort
            return argv
    if os.path.basename(argv[0]) == "claude" or accounts.account_of(argv) is not None:
        return argv + ["--effort", effort]
    return argv


DELEGATE_LINE = ("You may run several helper agents (subagents) at once. Hand bulk simple work - searching, "
                 "sweeping files, reading for a fact - to helpers on {on} and keep only their conclusions; "
                 "do the judging and the edits yourself.")
DELEGATE_NAMED = "the model {model} (one tier below yours)"
DELEGATE_UNNAMED = "a cheaper model than yours"


def delegate_line(model):
    """DELEGATE_LINE naming the subagent model, or, for None (the command's model is off
    devloop.model_tiers and no delegate_model is set), a cheaper model without a name."""
    return DELEGATE_LINE.format(on=DELEGATE_UNNAMED if model is None else DELEGATE_NAMED.format(model=model))


def with_delegate(argv, model):
    """(argv, extra env) to start `argv` with in a run that delegates bulk work to subagents on
    `model` (#181; None = a model devloop does not name): a claude command gets the Agent tool in
    --allowedTools and, when `model` is named, CLAUDE_CODE_SUBAGENT_MODEL; any other command is
    started as configured."""
    argv = list(argv)
    if os.path.basename(argv[0]) != "claude":
        return argv, {}
    env = {} if model is None else {"CLAUDE_CODE_SUBAGENT_MODEL": model}
    for i, item in enumerate(argv):
        if item in ("--allowedTools", "--allowed-tools"):
            for value in argv[i + 1:]:
                if value.startswith("-"):
                    break
                if any(t == "Agent" or t.startswith("Agent(") for t in re.split(r"[,\s]+", value)):
                    return argv, env
            return argv[:i + 1] + ["Agent"] + argv[i + 1:], env
    return argv + ["--allowedTools", "Agent"], env


# ---------------------------------------------------------------- prompt size (#82)

# The largest prompt (bytes, UTF-8) a CLI can take at all, by CLI name: agy reads its prompt only as
# its -p argument, and Linux caps one argument at 128 KiB (MAX_ARG_STRLEN); the agy adapter refuses
# a larger one with this same limit. devloop.prompt_limits adds or overrides entries.
PROMPT_LIMITS = {"agy": 120 * 1024}
# the tried / cost outcome of a command that cannot take the run's prompt (it never ran, or its
# adapter refused the prompt before the agent started): not the agent's failure, the chain falls through
TOO_LARGE_OUTCOME = "prompt too large"
# how an adapter or wrapper says it refused the prompt for its size before starting the agent (the
# agy adapter: "agy adapter: the prompt is N bytes, over the M agy can take ..."); a CLI that takes
# the prompt as an argument and could not be started for it says E2BIG on its own "cannot start" line
REFUSAL_RE = re.compile(r"\bthe prompt is (\d+) bytes, over the (\d+)\b")
E2BIG_RE = re.compile(r"cannot start\b.*argument list too long", re.I)


def prompt_bytes(prompt):
    """The size of `prompt` as a command gets it on stdin (UTF-8 bytes)."""
    return len(prompt.encode("utf-8", "replace"))


def prompt_limit(cfg, argv):
    """The largest prompt (bytes) the command `argv` can take, or None when no limit is known.
    devloop.prompt_limits (a cfg without a values dict: none) is looked up by the command's account
    id ("agy/a1"), its argv[0] as configured, its program's basename and its account's CLI ("agy"),
    in that order; the first name it has wins (null = no limit). Else PROMPT_LIMITS by the account's
    CLI or the program's basename."""
    account = accounts.account_of(argv)
    cli = account.split("/", 1)[0] if account else None
    base = os.path.basename(str(argv[0])) if argv else ""
    names = [n for n in (account, str(argv[0]) if argv else None, base, cli) if n]
    values = getattr(cfg, "values", None)
    given = (values.get("prompt_limits") or {}) if isinstance(values, dict) else {}
    for name in names:
        if name in given:
            return given[name]
    for name in (cli, base):
        if name in PROMPT_LIMITS:
            return PROMPT_LIMITS[name]
    return None


def prompt_refused(log, rc):
    """(prompt bytes or None, the limit it named or None) when a run that exited non-zero says, in
    a plain line of its log's tail (never the model's output, _plain_lines), that its adapter
    refused the prompt for its size before the agent started (REFUSAL_RE), or that the CLI could
    not be started for the size of its arguments (E2BIG_RE, on a line of the adapter's own: not a
    wrapped CLI's `<cli>-err| ` line); else None."""
    if not rc:
        return None
    tail, _ = _log_tail(log)
    for line in reversed(_plain_lines(tail, False).splitlines()):
        found = REFUSAL_RE.search(line)
        if found:
            return int(found.group(1)), int(found.group(2))
        if E2BIG_RE.search(line) and not re.match(r"\S+-err\| ", line):
            return None, None
    return None


# ---------------------------------------------------------------- context limits (#71)

LARGE_READ_HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks",
                               "large_read.py")
BASH = "/bin/bash"           # with_bash
LARGE_READ_BYTES = 20000     # default of devloop.large_read_bytes
BASH_MAX_OUTPUT = 15000      # default of devloop.bash_max_output
CODEX_CHARS_PER_TOKEN = 4    # codex caps tool output in tokens: bash_max_output // this


def context_limits(cfg):
    """(devloop.large_read_bytes, devloop.bash_max_output) of `cfg`, each None when off (null or 0).
    A cfg without a values dict (a stand-in in tests) has both off."""
    values = getattr(cfg, "values", None)
    if not isinstance(values, dict):
        return None, None
    return values.get("large_read_bytes") or None, values.get("bash_max_output") or None


def large_read_hook(limit, log=None, delegate=None, python=None):
    """The settings `hooks` entry (one PreToolUse matcher group) that runs devloop/hooks/large_read.py
    on every Read and Bash call with `limit` bytes, its denials appended to `log` and `delegate` (the
    run's DELEGATE_LINE, or None) added to its reason."""
    words = [python or sys.executable or "python3", LARGE_READ_HOOK, "--limit", str(int(limit))]
    if log:
        words += ["--log", log]
    if delegate:
        words += ["--delegate", delegate]
    return {"matcher": "Read|Bash",
            "hooks": [{"type": "command", "command": " ".join(shlex.quote(w) for w in words), "timeout": 10}]}


def _settings_of(value, cwd):
    """The settings object a claude `--settings` value names (inline JSON, else a file path against
    `cwd`), or None when it cannot be read as one."""
    try:
        if value.lstrip().startswith("{"):
            data = json.loads(value)
        else:
            path = value if os.path.isabs(value) else os.path.join(cwd or os.getcwd(), value)
            with open(os.path.expanduser(path)) as fh:
                data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def with_settings_hook(argv, group, cwd=None):
    """`argv` (a claude command) with the PreToolUse matcher `group` in its `--settings`: the
    command's own settings (every `--settings X` / `--settings=X`, inline JSON or a file, merged in
    order) are kept, hooks included, and the group is added after their PreToolUse groups; the
    result is one inline `--settings` at the place of the first. None when one of the command's
    settings cannot be read (the command then runs as configured, without the hook)."""
    argv, merged, at, i = list(argv), {}, None, 1
    out = argv[:1]
    while i < len(argv):
        item = argv[i]
        if item == "--settings" and i + 1 < len(argv):
            value, step = argv[i + 1], 2
        elif item.startswith("--settings="):
            value, step = item[len("--settings="):], 1
        else:
            out.append(item)
            i += 1
            continue
        data = _settings_of(value, cwd)
        if data is None:
            return None
        hooks = merged.get("hooks") if isinstance(merged.get("hooks"), dict) else {}
        more = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
        merged.update(data)
        if hooks or more:
            both = dict(hooks)
            for event, groups in more.items():
                both[event] = list(both.get(event) or []) + list(groups or [])
            merged["hooks"] = both
        if at is None:
            at = len(out)
        i += step
    hooks = dict(merged.get("hooks") or {})
    hooks["PreToolUse"] = list(hooks.get("PreToolUse") or []) + [group]
    merged["hooks"] = hooks
    flag = ["--settings", json.dumps(merged)]
    return out + flag if at is None else out[:at] + flag + out[at:]


def with_codex_option(argv, key, value):
    """A codex command (plain or adapter) with `-c key=value` right after its `exec` (else after the
    program and its --account pair), unless the command already sets `key` with -c/--config."""
    argv = list(argv)
    for i, item in enumerate(argv[:-1]):
        if item in ("-c", "--config") and argv[i + 1].partition("=")[0].strip() == key:
            return argv
    at = argv.index("exec") + 1 if "exec" in argv else (3 if accounts.account_of(argv) else 1)
    return argv[:at] + ["-c", "%s=%s" % (key, value)] + argv[at:]


def with_context_limits(cfg, argv, cwd=None, log=None, delegate=None):
    """(argv, extra env) that keep big files and outputs out of an agent's context (#71), from
    devloop.large_read_bytes and devloop.bash_max_output (context_limits). A claude command gets
    the large_read hook in its --settings (with_settings_hook; `log` and `delegate` as
    large_read_hook takes them) and BASH_MAX_OUTPUT_LENGTH in its environment; a codex command gets
    `-c tool_output_token_limit=<bash_max_output // CODEX_CHARS_PER_TOKEN>`; any other command
    (agy, a wrapper of another name) is started as configured."""
    limit, cap = context_limits(cfg)
    argv, env = list(argv), {}
    name = os.path.basename(str(argv[0])) if argv else ""
    if name == "claude":
        if limit:
            hooked = with_settings_hook(argv, large_read_hook(limit, log, delegate), cwd)
            argv = argv if hooked is None else hooked
        if cap:
            env["BASH_MAX_OUTPUT_LENGTH"] = str(cap)
    elif name == "codex" and cap:
        argv = with_codex_option(argv, "tool_output_token_limit", max(1, cap // CODEX_CHARS_PER_TOKEN))
    return argv, env


def with_bash(argv, env):
    """Extra env that makes a claude command run its Bash tool in BASH: {} for another command, without
    BASH, or when `env` names a shell. In zsh (the macOS default) an unquoted `grep --include=*.py` is an
    error and searches nothing."""
    if os.path.basename(str(argv[0]) if argv else "") != "claude" or env.get("CLAUDE_CODE_SHELL") \
            or not os.access(BASH, os.X_OK):
        return {}
    return {"CLAUDE_CODE_SHELL": BASH}


def model_of(argv):
    """The value of argv's `--model`, else None. Every configured command names one (D-113); a
    command without it has no model, never its program's name (no model memory is named after a
    program)."""
    argv = argv or []
    if "--model" in argv:
        i = argv.index("--model")
        if i + 1 < len(argv) and argv[i + 1] and not argv[i + 1].startswith("-"):
            return argv[i + 1]
    return None


def command_name(argv, configured=False):
    """How devloop names a command: an adapter command's account id ('claude/a1', #188), else its
    argv[0] as configured (`configured`) or that program's basename."""
    return accounts.account_of(argv) or (argv[0] if configured else os.path.basename(argv[0]))


def effort_of(argv):
    argv = argv or []
    if "--effort" in argv:
        i = argv.index("--effort")
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


_model = model_of   # older name, still imported in places


# ---------------------------------------------------------------- running

def chain_order(cfg, role, effort, first=0, rows=None):
    """One chain start's commands: [(index in cfg.agent_chain(role), argv with `effort`)] in the order
    to try them. With first 0 every tier of two or more members takes one step (core/rotation.py) and
    its members come from the stepped one on, wrapping around; then, when the availability probe's
    `rows` (availability.rows_of) score some of them (#60), the scored members go first, highest
    score first, and the rest follow, each part in that rotated order (availability.by_score; one
    stderr line when this changes the order). The entries keep their chain order. With first > 0 the
    configured commands from that index, no step and no scores."""
    out, base = [], 0
    for e, members in enumerate(cfg.agent_entries(role)):
        n = len(members)
        s = rotation.step(cfg, json.dumps([cooldown.key(m) for m in members]), n) if first == 0 and n >= 2 else 0
        turn = list(range(s, n)) + list(range(s))
        if first == 0 and n >= 2 and rows:
            picked, scores = availability.by_score([members[j] for j in turn], rows)
            if picked != list(range(n)):
                print("availability: scores order the %s chain's entry %d as %s (was %s)" % (
                    role, e + 1,
                    ", ".join("%s (%s)" % (cooldown.key(members[turn[i]]),
                                           "%g" % scores[i] if scores[i] is not None else "no score")
                              for i in picked),
                    ", ".join(cooldown.key(members[j]) for j in turn)), file=sys.stderr)
            turn = [turn[i] for i in picked]
        out.extend((base + j, with_effort(members[j], effort)) for j in turn)
        base += n
    return out[first:]


def start(cfg, role, prompt, cwd, run_dir, timeout, extra_env=None, effort=None, round_no=None,
          chain_role=None, on_quota=None, first=0, before_spawn=None, wait_check=None, handoff_after=None,
          limit_name=None, quota_waits_only=False, rules=None, outer=None):
    """Start an agent without waiting. Returns a Pending. `chain_role` picks the commands when
    they differ from the role's (a simple ticket's worker uses "worker_simple"). `first` starts
    the chain at that index; a quota wait then restarts from that command too.

    `on_quota(phase, row=None, until=None, text=None)`: when given, a run whose last command is
    out of quota waits for the reset instead of ending. Before the wait it is called with phase
    "wait", the run's cost row (outcome "quota"), the epoch the wait ends and an excerpt of the
    CLI's message; after the wait with phase "over". Without it the run ends as before. When
    every command is cooling (core/cooldown.py) nothing runs: row is None, until the earliest
    reset of the cooling commands and text that record's text.

    `before_spawn()`: when given, called right before every command start of the chain (the
    first, each fall-through, each restart after a quota wait); what it raises leaves launch().

    `wait_check()`: when given, called on every devloop.poll_seconds poll while the run waits for a
    quota reset or for a parked chain (a plain quota sleep is cut into slices of at most
    poll_seconds); what it raises leaves finish().

    `handoff_after`: when given (seconds), a parked wait (every command of the chain has a
    cooldown record) whose earliest quota reset is more than that away, or that has no quota
    record, is not waited: finish() raises LongWait (on_quota is not called; stop() then returns
    None). The sleep after a quota hit is checked the same way: a reset more than handoff_after
    away, or a login wait, raises LongWait.

    `quota_waits_only`: when true, a parked wait whose records are only no_credit or needs_login
    (none is a quota record) is not waited: finish() raises LongWait with `until` None (#49); nor is
    the sleep after a login or no-credit hit.

    `limit_name`: what set `timeout`, named in a timed-out run's problem text (None =
    devloop.agent_timeout_seconds).

    `outer()`: when given, the caller's own limit as (seconds it has left, limit name). A command
    gets at most that (#90): the clock restarts after a command that ended out of quota and after a
    quota wait, and the run never outlives the caller.

    A prompt holding CODE_MAP_MARK gets the code map of `cwd`, built now into
    <run_dir>/code-map.md (D-115); a failed build names why there is none and the run starts. A
    prompt holding TEST_GUIDE_MARK gets the project's test guide read from `cwd` (#72), or nothing.

    `rules`: the phase's rules in force (core/phase.rules); core/sandbox.py reads them for the
    mode of an unset devloop.sandbox (the stable phase runs it as "auto"). None = no phase default."""
    osx.makedirs(run_dir)
    # the sandbox on but unusable (#44): refuse before waiting for a slot or starting anything
    sandbox.resolve(cfg, path=os.environ.get("PATH"), rules=rules)
    if CODE_MAP_MARK in prompt:
        prompt = prompt.replace(CODE_MAP_MARK, codemap.for_run(cfg, cwd, run_dir))
    if TEST_GUIDE_MARK in prompt:
        prompt = prompt.replace(TEST_GUIDE_MARK, codemap.guide_section(cfg, cwd))
    result_path = os.path.join(run_dir, "result.json")
    delegate = None
    if role in getattr(cfg, "delegate_reading", []) or chain_role in getattr(cfg, "delegate_reading", []):
        delegate = cfg.subagent_model
    env = cfg.env(DEVLOOP_ROLE=role, DEVLOOP_RUN_DIR=run_dir, DEVLOOP_RESULT=result_path,
                  **(extra_env or {}))
    probed = availability.lookup(cfg)    # one probe (cached) serves the order and the launch
    order = chain_order(cfg, chain_role or role, effort, first, rows=availability.rows_of(probed))
    extra = extra_env or {}
    p = Pending(role, [argv for _, argv in order], prompt, cwd, env, run_dir, result_path, timeout, round_no, cfg,
                on_quota=on_quota, chain_role=chain_role, ticket=extra.get("DEVLOOP_TICKET"),
                group=extra.get("DEVLOOP_GROUP"), first=first, before_spawn=before_spawn, effort=effort,
                wait_check=wait_check, handoff_after=handoff_after, indexes=[i for i, _ in order],
                delegate=delegate, limit_name=limit_name, quota_waits_only=quota_waits_only, rules=rules, outer=outer)
    p.probed = probed
    first_prompt = p.prompt_for(order[0][1] if order else None)
    osx.atomic_write(os.path.join(run_dir, "prompt.md"), first_prompt)
    values = getattr(cfg, "values", None)
    most = values.get("prompt_max_bytes") if isinstance(values, dict) else None
    if most is not None and prompt_bytes(first_prompt) > most:
        p.abnormal(first_prompt, most)    # D-147: nothing starts; finish() hands in too_large
        return p
    p.launch()
    return p


def run(cfg, role, prompt, cwd, run_dir, timeout, extra_env=None, effort=None, round_no=None,
        on_quota=None):
    return start(cfg, role, prompt, cwd, run_dir, timeout, extra_env, effort, round_no,
                 on_quota=on_quota).finish()


def next_finished(pendings, watch, interval):
    """Issue #92: the first of `pendings` whose run has ended, as (pending, Hand) from its step();
    when several have ended, the one earlier in the list. Between passes watch() is called once:
    true returns (None, None) and stops nothing; else it waits at most `interval` seconds (on the
    first pending whose command runs) and looks again. Whatever step() or watch() raises
    propagates."""
    while True:
        for p in pendings:
            hand = p.step()
            if hand is not None:
                return p, hand
        if watch is not None and watch():
            return None, None
        proc = next((p.proc for p in pendings if p.proc is not None and p.wait is None), None)
        if proc is None:
            time.sleep(interval)
            continue
        try:
            proc.wait(timeout=interval)
        except subprocess.TimeoutExpired:
            pass


class Interrupted(Exception):
    """Raised by a script's SIGTERM/SIGINT handler."""


class LongWait(Exception):
    """A parked wait longer than the caller's handoff_after (or one that never ends): `row` (the
    cost row of the run that ended just before, or None when nothing ran), `until` (the earliest
    quota reset as an epoch, or None), `parked` ([{"command": record key, "state", "until": stamp
    or None}] in chain order) and `role` (the chain role)."""

    def __init__(self, row, until, parked, role):
        super().__init__("every %s command is parked" % role)
        self.row, self.until, self.parked, self.role = row, until, parked, role


class Pending:
    def __init__(self, role, chain, prompt, cwd, env, run_dir, result_path, timeout, round_no, cfg=None,
                 on_quota=None, chain_role=None, ticket=None, group=None, first=0, before_spawn=None,
                 effort=None, wait_check=None, handoff_after=None, indexes=None, delegate=None,
                 limit_name=None, quota_waits_only=False, rules=None, outer=None):
        self.role, self.chain, self.prompt, self.cwd, self.env = role, chain, prompt, cwd, env
        self.run_dir, self.result_path, self.timeout, self.round_no = run_dir, result_path, timeout, round_no
        self.cfg = cfg
        self.rules = rules       # the phase's rules: the sandbox mode of every command start
        self.on_quota = on_quota
        self.before_spawn = before_spawn
        self.wait_check = wait_check
        self.handoff_after = handoff_after
        self.quota_waits_only = quota_waits_only
        self.until = None        # the epoch the current quota / parked wait ends (set by the waits)
        self.full_chain = list(chain)
        self.effort = effort     # applied to the chain read again after a wait (_current_chain)
        # index, in the role's whole chain, of the command running now (its hand-in is the one
        # finish() collects); the chain given here starts at index `first`
        self.first = first
        # `indexes`: each chain command's index in the configured chain (a rotated tier, #180);
        # None = the chain is the configured one from `first` on
        self.indexes = indexes
        # model -> subagent model in a run that delegates bulk work (#181), applied per start; None = no
        self.delegate = delegate
        # the configured commands (configured order, from first) the run last started from
        self.configured = list(chain) if indexes is None else \
            [argv for _, argv in sorted(zip(indexes, chain), key=lambda c: c[0])]
        self.index = None
        self.popped = 0
        self.started = time.time()
        self.began = self.started   # when start() was called; self.started restarts after a quota wait
        # and after a command that ended out of quota (#90)
        self.ended = None           # when finish() collected the run or stop() stopped it (#78: where time went)
        self.limit_name = limit_name
        self.outer = outer
        self.running = None      # running_text() recorded when the running command reached its limit
        self.proc = self.argv = self.log = self.slot = None
        self.family = None       # osx.Family of the command that runs (or ran last)
        self.chain_argv = None   # the running command as the chain gave it (before with_delegate)
        self.cooling = self.cooling_argv = None   # set when the last start found only parked commands
        self.parked = []         # the commands that start found parked
        # seconds spent waiting for a machine slot (every launch adds) or for a quota reset
        self.waited = 0.0
        self.slot_waited = 0.0   # the machine-slot part of self.waited
        self.probed = None       # an availability.lookup() result the next launch() applies instead of probing
        self.rows = None         # the probe rows of the last chain start (availability.row_block)
        self.slot_why = None     # set when no slot came free within devloop.slot_wait_seconds (#35)
        # #82: set when no command of the chain could take the prompt for its size (and none is
        # parked to wait for): the Hand's why, and its too_large
        self.refused_why = self.too_large = None
        self.refused_rc = self.refused_cost = None   # the rc and cost row of a run whose adapter refused it
        # #82: command key -> the prompt size its adapter said it takes at most, learned in this run
        # (a refusal recognised after the start): the command is skipped at its next start in this run
        self.learned = {}
        self.waited_before = 0.0  # self.waited when this run's own clock (self.started) last started
        self.logs = 0            # agent-<n>.log files used so far (they keep counting across quota waits)
        self.tried = []
        self.sleeping = False    # waiting for a quota reset: the row is already with the caller
        # the quota or parked wait under way: (one_pass, began); one_pass() makes one pass of its
        # checks and returns True once the wait is over (_wait_step)
        self.wait = None
        self.hand = None         # set once finish() collected the run; its row is in the Hand
        # issue #79: a login failure was re-probed in this run (once per run); the re-probe's
        # answer when it did not clear the account (named on the login page)
        self.reprobed = False
        self.reprobe_why = None
        # the live record (core/inflight.py) readers see while this run is waiting or running
        self.chain_role, self.ticket, self.group = chain_role, ticket, group
        self.live_name = "agent-" + hashlib.sha1(
            os.path.abspath(run_dir).encode("utf-8", "surrogateescape")).hexdigest()[:16]
        self.parent = os.getpid()

    def subagent(self, argv):
        """The subagent model of the command `argv` in a delegating run (`delegate` maps the
        command's model to it, Config.subagent_model; None when it names none), else None."""
        return None if self.delegate is None else self.delegate(model_of(argv))

    def hook_log(self):
        """The file the large_read hook of the current attempt appends its denials to (#71): one JSON
        line per denied call, agent-<n>.hook.jsonl beside agent-<n>.log; absent when nothing was denied."""
        return os.path.join(self.run_dir, "agent-%d.hook.jsonl" % self.logs)

    def prompt_for(self, argv):
        """The prompt as sent to `argv`: MEMORY_MARK replaced by the role and model memory of that
        command's model (#37); a prompt without the mark is sent as given. In a run that delegates
        bulk work (#181), every command's prompt ends with DELEGATE_LINE naming that command's
        subagent model (whatever its CLI; only claude also gets the Agent tool and the subagent
        model in its environment, with_delegate)."""
        prompt = self.prompt
        if MEMORY_MARK in prompt and self.cfg is not None:
            from . import memory
            prompt = prompt.replace(MEMORY_MARK, memory.for_prompt(self.cfg, self.role, model_of(argv)))
        if self.delegate is not None and argv:
            prompt = prompt.rstrip("\n") + "\n\n" + delegate_line(self.subagent(argv)) + "\n"
        return prompt

    def launch(self):
        """Start the next command of the chain that exists, under a machine slot (not for the roles
        in NO_SLOT_ROLES: they start at once, waited stays 0). The wait lasts at most
        devloop.slot_wait_seconds (null = no limit) and does not count against this run's timeout
        (added to self.waited); when no slot came free in time nothing starts and self.slot_why
        names the holders (finish() hands it in as the run's problem). The slot is freed the moment
        the command's process exits. First, with devloop.availability set, the probe (cached) drops
        the cooldown records its usable rows clear (#53), before any slot is held."""
        self._release()
        probed, self.probed = getattr(self, "probed", None), None   # the probe the chain was just ordered by, if any
        if probed is None:
            probed = availability.lookup(self.cfg)
        availability.refresh(self.cfg, probed)
        self.rows = availability.rows_of(probed)
        self.slot_why = None
        if self.cfg is not None and self.role not in NO_SLOT_ROLES:
            if slots.needed(self.cfg):
                self._live("slot", osx.stamp(), self.chain[0] if self.chain else None)
            began = time.time()
            what = " ".join(str(x) for x in ("agent", self.chain_role or self.role,
                                             "ticket %s" % self.ticket if self.ticket else None) if x)
            self.slot = slots.take(self.cfg, slots.wait_deadline(self.cfg, began), what,
                                   first=(self.chain_role or self.role) in slots.FIRST_ROLES)
            took = time.time() - began
            self.waited += took
            self.slot_waited += took
            if self.slot is None:
                self.proc = None
                self.slot_why = "%s did not start: %s" % (self.chain_role or self.role, slots.wait_busy(
                    self.cfg, took))
                return
        try:
            self._spawn_next()
        except BaseException:
            self._release()
            raise
        if self.proc is None:        # every command left is cooling: nothing to hold a slot for
            self._release()
            return
        self._live("running", {"pid": self.proc.pid, "host": osx.host(), "boot": osx.boot_id(),
                               "started": osx.now()}, self.argv)
        if self.slot is not None:
            self.slot.release_when_done(self.proc)

    def _release(self):
        if self.slot is not None:
            self.slot.release()

    def _live(self, state, st, argv, until=None):
        """Write this run's live record (nothing without a cfg)."""
        if self.cfg is None:
            return
        inflight.put(self.cfg, self.live_name, {
            "kind": "agent", "state": state, "stamp": st, "parent": self.parent,
            "role": self.chain_role or self.role, "ticket": self.ticket, "group": self.group,
            "round": self.round_no, "run_dir": self.run_dir,
            "log": self.log if state == "running" else None,
            "command": command_name(argv) if argv else None,
            "model": model_of(argv) if argv else None,
            "effort": effort_of(argv) if argv else None,
            "result": self.result_path, "since": osx.now(),
            "until": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(until)) if until is not None else None,
        })

    def _unlive(self):
        if self.cfg is not None:
            inflight.drop(self.cfg, self.live_name)

    def _spawn_next(self):
        last = None
        env = self.env
        if self.slot is not None and self.slot.held:
            env = dict(self.env, **{slots.ENV: self.slot.path})
        if self.before_spawn is not None:
            self.before_spawn()
        parked, refused = [], False
        self.proc = self.cooling = self.cooling_argv = None
        self.refused_why = self.too_large = None
        while self.chain:
            argv = self.chain.pop(0)
            self.popped += 1
            rec = self._block(argv, time.time())
            if rec is not None:
                if rec.get("probe"):
                    self.tried.append({"command": command_name(argv, True), "model": model_of(argv),
                                       "outcome": UNUSABLE_OUTCOME, "until": rec["until"]})
                elif rec.get("state") == "needs_login":
                    self.tried.append({"command": command_name(argv, True), "model": model_of(argv),
                                       "outcome": rec["state"].replace("_", " ")})
                else:
                    self.tried.append({"command": command_name(argv, True), "model": model_of(argv),
                                       "outcome": "cooling" if rec.get("state") == "quota" else "no credit",
                                       "until": rec["until"]})
                parked.append((argv, rec))
                continue
            # #82: a command that cannot take this prompt for its size is not started (it would
            # refuse it, or fail, before its agent did anything): the chain falls through
            prompt = self.prompt_for(argv)
            size, limit = prompt_bytes(prompt), self._limit(argv)
            if limit is not None and size > limit:
                self.tried.append({"command": command_name(argv, True), "model": model_of(argv),
                                   "outcome": TOO_LARGE_OUTCOME, "bytes": size, "limit": limit})
                refused = True
                continue
            try:
                os.unlink(self.result_path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise osx.OSFailure(osx.explain(exc, "cannot clear %s" % self.result_path))
            self.logs += 1
            while os.path.exists(os.path.join(self.run_dir, "agent-%d.log" % self.logs)):
                self.logs += 1      # an earlier run in this folder wrote it: its errors are not this command's
            self.log = os.path.join(self.run_dir, "agent-%d.log" % self.logs)
            self.attempt_started = time.time()
            self.chain_argv = argv   # as the chain gives it (no_credit records are keyed by it)
            for name in ("prompt-%d.md" % self.logs, "prompt.md"):
                osx.atomic_write(os.path.join(self.run_dir, name), prompt)
            delegate = delegate_line(self.subagent(argv)) if self.delegate is not None else None
            argv, more = with_delegate(argv, self.subagent(argv)) if self.delegate is not None else (argv, {})
            # #71: a claude command's whole-file reads over devloop.large_read_bytes are denied by a
            # hook whose denials go to agent-<n>.hook.jsonl beside the log; outputs are capped
            argv, limits = with_context_limits(self.cfg, argv, self.cwd, self.hook_log(), delegate)
            more = dict(more, **limits, **with_bash(argv, os.environ if env is None else env))
            run_env = dict(env, **more) if more else env
            try:
                account = accounts.account_of(argv)
                if account is not None and accounts.find_cli(
                        account.split("/")[0], (os.environ if run_env is None else run_env).get("PATH", "")) is None:
                    raise osx.OSFailure("%s is not on PATH" % account.split("/")[0])
                boxed = sandbox.wrap_for(self.cfg, argv, self.cwd, self.run_dir, run_env, rules=self.rules)
                self.proc = osx.spawn(boxed, cwd=self.cwd, env=run_env,
                                      log_path=self.log, stdin_text=prompt)
                self._stop_family()
                self.family = osx.Family(self.proc.pid)
            except (osx.CwdMissing, sandbox.Unavailable):
                raise
            except osx.OSFailure as exc:
                self.tried.append({"command": command_name(argv, True), "model": model_of(argv), "outcome": "not found"})
                last = exc
                continue
            self.argv = argv
            self.index = self.first + self.popped - 1 if self.indexes is None else self.indexes[self.popped - 1]
            self.refused_rc = self.refused_cost = None
            return
        if parked:
            self.parked = [argv for argv, _ in parked]
            self.cooling, self.cooling_argv = self._park_of(parked, time.time())
            return
        if refused:
            self._refused()
            return
        raise osx.OSFailure("no command for %s could start (%s)" % (self.role, last))

    def _limit(self, argv):
        """The prompt limit of `argv` in this run (prompt_limit, or what its adapter said it takes
        when it refused a prompt earlier in this run, whichever is lower)."""
        limit = prompt_limit(self.cfg, argv)
        learned = self.learned.get(cooldown.key(argv))
        return learned if limit is None or (learned is not None and learned < limit) else limit

    def abnormal(self, prompt, most):
        """D-147: `prompt` (what the chain's first command would get) is over devloop.prompt_max_bytes
        `most`: no command starts; finish() hands in refused_why and too_large at once."""
        size = prompt_bytes(prompt)
        self.too_large = {"bytes": size, "max_bytes": most, "commands": [],
                          "sections": promptsize.sections(prompt),
                          "prompt": os.path.join(self.run_dir, "prompt.md")}
        self.refused_why = "%s did not run: its prompt is %d bytes, over devloop.prompt_max_bytes (%d)" % (
            self.chain_role or self.role, size, most)

    def _sized_prompt(self):
        """The prompt last written to the run dir (prompt.md: the start's, or the last attempt's)."""
        try:
            with open(os.path.join(self.run_dir, "prompt.md"), encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return self.prompt

    def _refused(self):
        """No command of this chain start could take the prompt and none is parked (#82): set
        refused_why (the Hand's problem) and too_large from this start's `tried` rows."""
        rows = [t for t in self.tried if t.get("outcome") == TOO_LARGE_OUTCOME]
        size = max([t["bytes"] for t in rows if t.get("bytes") is not None] or [0]) or None
        others = ["%s: %s" % (t["command"], t["outcome"]) for t in self.tried if t.get("outcome") != TOO_LARGE_OUTCOME]
        self.too_large = {"bytes": size, "max_bytes": None,
                          "commands": [{"command": t["command"], "limit": t.get("limit")} for t in rows],
                          "sections": promptsize.sections(self._sized_prompt()),
                          "prompt": os.path.join(self.run_dir, "prompt.md")}
        self.refused_why = (
            "%s did not run: its prompt is %s, larger than every command of its chain can take (%s)%s; "
            "a shorter prompt or a command that takes it is needed" % (
                self.chain_role or self.role, "%d bytes" % size if size else "too large",
                ", ".join("%s takes at most %s" % (t["command"], "%d bytes" % t["limit"] if t.get("limit")
                                                  else "less") for t in rows),
                "; the others: " + ", ".join(others) if others else ""))

    def stop(self):
        """Stop the run. Returns its cost row with outcome "interrupted", or None when finish()
        already collected it (that row is in its Hand), it is waiting for a quota reset (that
        row went to on_quota), nothing runs because every command is parked or none can take the
        prompt (#82), or no command ever started (launch got no machine slot)."""
        if self.proc is not None:
            osx.kill_tree(self.proc.pid)
            self._stop_leftovers()
        self.ended = self.ended or time.time()
        self._release()
        self._unlive()
        if self.hand is not None or self.sleeping or (self.proc is None and (
                self.cooling is not None or self.refused_why)):
            return None
        if self.argv is None:
            return None
        return self._cost(None, None, False, False, outcome="interrupted")

    def _stop_family(self):
        family, self.family = self.family, None
        return family.stop() if family is not None else []

    def _stop_leftovers(self):
        """Stop what this run left behind in other sessions (a test browser, an emulator, a search)."""
        left = self._stop_family() + osx.stop_marked("DEVLOOP_RUN_DIR", self.run_dir)
        if left:
            print("%s: stopped %d leftover process group(s) of %s" % (self.role, len(left), self.run_dir),
                  file=sys.stderr)

    def finish(self, watch=None, interval=None):
        """Collect the run. With `watch`, the wait is cut into `interval`-second slices and watch()
        is called between them; when it returns true the run is stopped and its Hand has
        `stopped` set (cost: stop()'s "interrupted" row)."""
        try:
            self.hand = self._finish(watch, interval)
        finally:
            self._stop_leftovers()
            self.ended = self.ended or time.time()
            self._unlive()
        return self.hand

    def step(self):
        """finish() that never waits on a running command (issue #92): None while the command runs
        and its time is not up, or while a quota or parked wait is not over (one pass of its checks
        per call); else the run's Hand, collected as finish() collects it (a command whose time is
        up is stopped as a timed-out run). The machine-slot wait of the next command's launch()
        and the login re-probe still block."""
        try:
            hand = self._finish(block=False)
        except BaseException:
            self.ended = self.ended or time.time()
            self._unlive()
            raise
        if hand is not None:
            self.hand = hand
            self.ended = self.ended or time.time()
            self._unlive()
        return hand

    def _wait_step(self, block):
        """Go on with the wait under way (self.wait): one pass of its checks, or (`block`) passes
        with sleeps of at most devloop.poll_seconds between them until it is over. Over: its length
        is added to self.waited, the whole chain starts again (_restart) and True is returned."""
        one_pass, began = self.wait
        poll = getattr(self.cfg, "poll_seconds", None) or 10
        while not one_pass():
            if not block:
                return False
            time.sleep(max(0.0, min(poll, self.until - time.time())))
        self.wait = None
        self.waited += time.time() - began
        self._restart()
        return True

    def _finish(self, watch=None, interval=None, block=True):
        while True:
            if self.wait is not None:
                if not self._wait_step(block):
                    return None
                continue
            if self.proc is None and self.slot_why:   # no machine slot came free in time (#35)
                return self._slot_hand()
            if self.proc is None and self.refused_why:   # #82: no command can take the prompt
                self._release()
                return Hand(self.role, None, self.refused_rc, False, self.log, self.refused_cost,
                            why=self.refused_why, argv=self.argv, too_large=self.too_large)
            if self.proc is None:        # nothing started: every command left is parked
                self._release()
                if self.on_quota is None:
                    if self.cooling["state"] == "needs_login":
                        why = "every command of %s is parked: %s needs a new login" % (
                            self.chain_role or self.role, self.cooling["command"])
                    elif self.cooling["state"] == "no_credit":
                        why = "every command of %s is parked: %s has no credit" % (
                            self.chain_role or self.role, self.cooling["command"])
                    else:
                        why = "every command of %s is cooling after a quota hit (%s until %s)" % (
                            self.chain_role or self.role, self.cooling["command"],
                            time.strftime(cooldown.FMT, time.gmtime(self.cooling["until"])))
                    return Hand(self.role, None, None, False, None, None, why=why, cooling=self.cooling)
                self._wait_parked(None, self.parked)
                continue
            # only the time under a slot counts
            rest = self.timeout - (time.time() - self.started - (self.waited - self.waited_before))
            limit, name = self.timeout, self.limit_name
            if self.outer is not None:
                outer_rest, outer_name = self.outer()
                if outer_rest < max(1.0, rest):
                    rest, name = outer_rest, outer_name
                    limit = max(1.0, rest)
            left = max(1.0, rest)
            if not block:
                rc, timed_out = self.proc.poll(), False
                if rc is None:
                    if rest > 0:
                        return None
                    rc, timed_out = osx.wait(self.proc, 0.01, self._note_running)
            elif watch is None:
                rc, timed_out = osx.wait(self.proc, left, self._note_running)
            else:
                rc, timed_out = self._wait_watched(left, watch, interval)
                if rc is None:
                    return Hand(self.role, None, None, False, self.log, self.stop(), stopped=True,
                                why="%s was stopped: the ticket was revised while it ran" % self.role)
            try:
                result = osx.read_json(self.result_path, None)
            except osx.OSFailure:
                result = None
            if result is not None and not isinstance(result, dict):
                result = None
            refusal = prompt_refused(self.log, rc) if result is None and not timed_out else None
            if refusal is not None:      # #82: its adapter refused the prompt for its size: not the agent's failure
                self._fall_through_refused(refusal, rc)
                continue
            login = result is None and not timed_out and _says_login(self.log, rc)
            credit = result is None and not timed_out and not login and _says_credit(self.log, rc)
            if credit:
                # a wrapper's other members said quota: wait for their earliest reset instead (#32)
                out_of_quota = _says_quota_text(*without_credit(cli_error(self.log)))
                self._park_credit(blocks=not out_of_quota)
            else:
                out_of_quota = result is None and not timed_out and not login and _says_quota(self.log, rc)
            # issue #79: a login failure the re-probe clears is run once more instead of parked
            again = self._login_cleared() if login else None
            login = login and not again
            parked = "needs login" if login else "no credit" if credit and not out_of_quota else None
            model_bad = (result is None and not timed_out and not login and not credit
                         and not out_of_quota and _says_model(self.log, rc))
            if login:
                self._park_login()
            if model_bad:
                self._page_model()
            if result is not None and self.chain_argv is not None:
                cooldown.credit_ok(self.chain_argv)
                self._close_pages()
            if out_of_quota:
                self._cool()
            if again:
                self.chain.insert(0, self.chain_argv)
                self.popped -= 1     # the same command, at the same index of the chain
            if (parked or out_of_quota or again or model_bad) and self.chain:
                ran = (self.argv, self.log, self.attempt_started, len(self.tried))
                outcome = parked or again or (MODEL_OUTCOME if model_bad else "out of quota")
                self.tried.append({"command": command_name(self.argv, True), "model": model_of(self.argv),
                                   "outcome": outcome})
                if out_of_quota or model_bad:     # #90: its time does not count against the next command
                    self.started = time.time()
                    self.waited_before = self.waited
                try:
                    self.launch()
                except (osx.CwdMissing, sandbox.Unavailable):
                    raise
                except osx.OSFailure:    # every command left is missing: as when every one is cooling
                    self.proc = None
                if self.proc is not None:
                    continue
                # every command left is parked: the run that said quota or login is the one that ends
                self.argv, self.log, self.attempt_started, n = ran
                del self.tried[n:]
                if self.slot_why:        # or no slot came free for the next one (#35)
                    return self._slot_hand(self._cost(result, rc, timed_out, out_of_quota,
                                                      outcome=parked or (MODEL_OUTCOME if model_bad else None)))
            if model_bad:
                self._release()
                cost = self._cost(result, rc, timed_out, out_of_quota, outcome=MODEL_OUTCOME)
                now = time.time()
                waiting = [argv for argv in self.full_chain if self._block(argv, now) is not None]
                if waiting and self.on_quota is not None:    # another command comes back: wait for it
                    self._wait_parked(cost, waiting)
                    continue
                return Hand(self.role, None, rc, False, self.log, cost, why=self._model_why(),
                            argv=self.argv, bad_model=True)
            if (parked or out_of_quota) and self.on_quota is not None:
                self._wait_for_quota(parked)
                continue
            self._release()
            cost = self._cost(result, rc, timed_out, out_of_quota, outcome=parked)
            timing = (limit, name, time.time() - self.began, self.slot_waited,
                      self.waited - self.slot_waited) if timed_out else None
            return Hand(self.role, result, rc, timed_out, self.log, cost, argv=self.argv, timing=timing,
                        running=self.running if timed_out else None)

    def _fall_through_refused(self, refusal, rc):
        """#82: the command that ran said its adapter refused the prompt for its size before the
        agent started (prompt_refused: (bytes or None, limit or None)). That is not the agent's
        failure and parks nothing: the command's tried row says TOO_LARGE_OUTCOME, the size it takes
        (the limit it named, else less than this prompt) is learned for the rest of this run, and the
        chain goes on as at a start (launch). When nothing else starts, the top of _finish ends the
        run with refused_why (its cost row: this run, outcome TOO_LARGE_OUTCOME), waits for the
        parked commands, or reports the slot wait."""
        size, limit = refusal
        if size is None:
            size = prompt_bytes(self.prompt_for(self.chain_argv))
        self.learned[cooldown.key(self.chain_argv)] = limit if limit is not None else max(0, size - 1)
        self.tried.append({"command": command_name(self.argv, True), "model": model_of(self.argv),
                           "outcome": TOO_LARGE_OUTCOME, "bytes": size, "limit": limit})
        self.refused_rc = rc
        self.refused_cost = self._cost(None, rc, False, False, outcome=TOO_LARGE_OUTCOME)
        self.proc = None
        if self.chain:
            try:
                self.launch()
            except (osx.CwdMissing, sandbox.Unavailable):
                raise
            except osx.OSFailure:    # every command left is missing
                self.proc = None
                self._release()
            if self.proc is not None or self.slot_why:
                return
        else:
            self._release()
        if self.cooling is None and not self.refused_why:
            self._refused()

    def _slot_hand(self, cost=None):
        self._release()
        return Hand(self.role, None, None, False, self.log, cost, why=self.slot_why)

    def _wait_watched(self, left, watch, interval):
        """osx.wait in slices with watch() between them: (rc, timed_out), or (None, False) when
        watch() returned true while the command still ran. The run's own timeout counts as in
        osx.wait (the last slice ends it)."""
        end = time.time() + left
        while True:
            rest = end - time.time()
            if rest <= interval:
                return osx.wait(self.proc, max(rest, 0.01), self._note_running)
            try:
                return self.proc.wait(timeout=interval), False
            except subprocess.TimeoutExpired:
                pass
            if watch():
                return None, False

    def _note_running(self):
        """osx.wait's on_timeout: record what the command was waiting on before its tree is stopped."""
        self.running = running_text(osx.group_processes(self.proc.pid), self.proc.pid)

    def _park_of(self, parked, now):
        """(the Hand's cooling dict, the argv it names) for [(argv, record)] that are all parked:
        the earliest cooling or no_credit record (its re-check), else the first needs_login program
        in chain order with the quota_retry_seconds horizon."""
        cool = [(cooldown.epoch(rec["until"]), rec, argv) for argv, rec in parked
                if rec.get("state") in ("quota", "no_credit")]
        if cool:
            until, rec, argv = min(cool, key=lambda c: c[0])
            return {"until": until, "text": rec.get("text") or "", "command": cooldown.record_key(argv, rec),
                    "state": rec["state"]}, argv
        argv, rec = parked[0]
        retry = getattr(self.cfg, "quota_retry_seconds", None) or 1800
        return {"until": now + retry, "text": rec.get("text") or "", "command": cooldown.login_key(argv),
                "state": "needs_login"}, argv

    def _block(self, argv, now):
        """The record that keeps `argv` from starting at `now`: its cooldown record, else the block
        of a "usable": false probe row of the last chain start (availability.row_block), else None."""
        return cooldown.blocking(argv, now) or availability.row_block(
            self.rows, argv, now, getattr(self.cfg, "quota_retry_seconds", None) or 1800)

    def _all_parked(self, argvs, now):
        """[(argv, record)] when every one of `argvs` is parked at `now` (a record or a probe row),
        else None."""
        recs = [(argv, self._block(argv, now)) for argv in argvs]
        if not recs or any(rec is None for _, rec in recs):
            return None
        return recs

    def _wait_parked(self, row, argvs):
        """Every command of `argvs` is parked: hand `row` (or None) to the caller and set up the
        wait (self.wait, run by _wait_step) with no slot held: each pass re-reads the file, and the
        wait is over when one of them is no longer parked, the horizon passes or board/config.json
        gives the role another chain; then the whole chain starts again."""
        self._release()
        self.proc = None
        now = time.time()
        recs = self._all_parked(argvs, now)
        if recs is None:         # one came free since the start looked: start again at once
            park, argv = self.cooling, self.cooling_argv
            until = now
        else:
            self._long_wait(row, recs, now)
            park, argv = self._park_of(recs, now)
            until = park["until"]
        text = park["text"] if park else ""
        if park and park["state"] == "needs_login":
            text = "%s needs a new login (actl tickets login-ok %s)" % (park["command"], park["command"])
        elif park and park["state"] == "no_credit":
            text = cooldown.part(park["command"], "no_credit", time.strftime(cooldown.FMT, time.gmtime(until)))
        self._live("quota", osx.stamp(), argv, until=until)
        self.on_quota("wait", row=row, until=until, text=text)
        self.sleeping = True     # from here on the row is the caller's: stop() returns None
        self.until = until

        def one_pass():
            probed = availability.lookup(self.cfg)   # #53: a probe may say a parked command is usable again
            availability.refresh(self.cfg, probed)
            self.rows = availability.rows_of(probed)
            now = time.time()
            if now >= until or self._all_parked(argvs, now) is None:
                return True
            if self._current_chain(say=False) != self.configured:   # board/config.json changed the chain
                return True
            if self.wait_check is not None:
                self.wait_check()
            return False
        self.wait = (one_pass, time.time())

    def _long_wait(self, row, recs, now):
        """Raise LongWait when handoff_after is set and the parked `recs` ([(argv, record)]) have no
        quota record or their earliest reset is more than handoff_after away. no_credit records do
        not count (#33): a chain parked only by them, or by them and near resets, waits. With
        quota_waits_only, recs with no quota record raise LongWait (until None) whatever handoff_after."""
        parked = [{"command": cooldown.record_key(argv, rec), "state": rec.get("state"),
                   "until": rec.get("until")} for argv, rec in recs]
        if self.quota_waits_only and not any(rec.get("state") == "quota" for _, rec in recs):
            self.sleeping = True     # the row goes with the LongWait: stop() returns None
            self.until = None
            raise LongWait(row, None, parked, self.chain_role or self.role)
        if self.handoff_after is None:
            return
        if all(rec.get("state") == "no_credit" for _, rec in recs):
            return
        resets = [cooldown.epoch(rec["until"]) for _, rec in recs if rec.get("state") == "quota"]
        until = min(resets) if resets else None
        if until is not None and until - now <= self.handoff_after:
            return
        self.sleeping = True     # the row goes with the LongWait: stop() returns None
        self.until = until
        raise LongWait(row, until, parked, self.chain_role or self.role)

    def _login_cleared(self):
        """Issue #79: before a login failure parks its program, wait devloop.login_reprobe_seconds
        (no slot held; the wait does not count against the run's timeout), then re-probe once per
        run. With devloop.availability set the probe runs once, uncached (availability.reprobe_login):
        a row saying the account is usable with "state": "ok" returns RELOGIN_OUTCOME. Otherwise
        (a row that does not say so, no row, no probe, a failed probe) one real minimal agent call
        decides (availability.login_probe: the failed command, same environment, the verdict shared
        per account for a window): it works -> RELOGIN_OUTCOME, else None (parked), the page naming
        the call's command line and output tail (reprobe_why). The caller runs the command again for
        RELOGIN_OUTCOME; a second login failure in the same run parks at once, its page naming the
        re-probe. None with no wait when devloop.login_reprobe_seconds is null (the failure parks
        at once, as before)."""
        if self.reprobed or self.cfg is None:
            return None
        values = getattr(self.cfg, "values", None)
        if not isinstance(values, dict) or values.get("login_reprobe_seconds") is None:
            return None
        self.reprobed = True
        delay = values["login_reprobe_seconds"]
        program = cooldown.login_key(self.argv)
        began = time.time()
        if delay > 0:
            time.sleep(delay)
        ok, what = availability.reprobe_login(self.cfg, program)
        if ok is True:
            self.waited += time.time() - began
            print("agents: %s said its login failed; re-probed after %gs: %s is usable, running it again"
                  % (program, delay, availability.describe(what)), file=sys.stderr)
            # named on the page if the run started again says its login failed too
            self.reprobe_why = ("re-probed after %gs: %s was usable, then the run started again said its "
                                "login failed too" % (delay, availability.describe(what)))
            return RELOGIN_OUTCOME
        # T-h: a row without "state": "ok" (a quota score) or no row proves no login: make one real call
        verdict = availability.login_probe(self.cfg, self.argv, self.env, self.cwd)
        self.waited += time.time() - began
        said = "%s; " % what if ok is False else ""
        call = "minimal call `%s` < %r%s" % (verdict["command"], availability.LOGIN_PROBE_PROMPT,
                                              " (the verdict of another run)" if verdict["reused"] else "")
        if verdict["ok"]:
            print("agents: %s said its login failed; re-probed after %gs: the %s worked, running the command again"
                  % (program, delay, call), file=sys.stderr)
            self.reprobe_why = ("re-probed after %gs: %sthe %s worked, then the run started again said its "
                                "login failed too" % (delay, said, call))
            return RELOGIN_OUTCOME
        self.reprobe_why = "re-probed after %gs: %sthe %s failed: %s" % (delay, said, call, verdict["tail"])
        print("agents: %s said its login failed; %s" % (program, self.reprobe_why), file=sys.stderr)
        return None

    def _close_pages(self):
        """Issue #79: this attempt wrote a hand-in, so its account works: its open login and credit
        pages, and its chain's parked page (#99), close by themselves (envpages.close: a look at the
        local inbox first, no pool write when none is open)."""
        if self.cfg is None:
            return
        from . import envpages
        what = " ".join(str(x) for x in (self.chain_role or self.role, "ticket %s" % self.ticket if self.ticket else None,
                                         "of %s" % getattr(self.cfg, "name", None) if getattr(self.cfg, "name", None)
                                         else None) if x)
        refs = (envpages.refs_of_argv(self.chain_argv)
                + [envpages.model_ref(self.chain_argv), envpages.parked_ref(self.chain_role or self.role)])
        envpages.close(self.cfg, refs,
                       "%s completed a run (%s) with a hand-in, so the account works again"
                       % (command_name(self.chain_argv), what))

    def _park_login(self):
        """A login failure parks its program machine-wide; the run that makes the transition sends
        the one env page (a page that cannot be written prints one line and the run goes on). A
        failure that was re-probed (issue #79) says so on the page."""
        program = cooldown.login_key(self.argv)
        text = login_line(cli_error(self.log)[0])
        if not cooldown.record_login(self.argv, text, getattr(self.cfg, "name", None),
                                     self.chain_role or self.role) or self.cfg is None:
            return
        from .config import pool_for
        try:
            pool_for(self.cfg).report("env", "login-" + program, (
                "%s needs a new login\n%s\n%sdevloop skips %s in every project on this machine until you "
                "log in again and run `actl tickets login-ok %s`") % (
                    program, text, self.reprobe_why + "\n" if self.reprobe_why else "", program, program), once=True)
        except Exception as exc:
            print("agents: cannot write the login page for %s (%s)" % (program, exc), file=sys.stderr)

    def _park_credit(self, blocks):
        """A no-credit failure (#33): every wrapper member that reported it gets its no_credit record
        (parks nothing); with `blocks` the command itself (credit_key of the chain's argv) is parked
        until devloop.no_credit_recheck_hours from now. The run that makes a record's transition sends
        its one env page "credit-<member or name>" (a page that cannot be written prints one line)."""
        reports = credit_reports(cli_error(self.log)[0])
        project, role = getattr(self.cfg, "name", None), self.chain_role or self.role
        hours = getattr(self.cfg, "no_credit_recheck_hours", None) or NO_CREDIT_RECHECK_HOURS
        until = time.time() + hours * 3600
        name = cooldown.credit_key(self.chain_argv)
        pages_ = []
        members = [(m, line) for m, line in reports if m is not None]
        for member, line in members:
            if cooldown.record_credit(self.chain_argv, line, project, role, member=member):
                pages_.append((member, line))
        if blocks:
            member, line = (members or reports or [(None, credit_line(cli_error(self.log)[0]))])[0]
            if cooldown.record_credit(self.chain_argv, line, project, role, until=until, member=member) \
                    and not members:
                pages_.append((None, line))
        if self.cfg is None:
            return
        from .config import pool_for
        for member, line in pages_:
            who = member or command_name(self.chain_argv)
            if member is not None:
                what = ("%s (a member of %s) has no credit\n%s\n%s skips it and tries its other members; add "
                        "credit, then run `actl tickets login-ok %s`" % (member, name, line, name, member))
            else:
                what = ("%s has no credit\n%s\ndevloop skips exactly this command (every chain start of every "
                        "project on this machine) and tries it again after %s hours; add credit, then run "
                        "`actl tickets login-ok %s` to try it at once" % (name, line, hours, cooldown.quoted(name)))
            try:
                pool_for(self.cfg).report("env", "credit-" + who, what, once=True)
            except Exception as exc:
                print("agents: cannot write the no-credit page for %s (%s)" % (who, exc), file=sys.stderr)

    def _page_model(self):
        """A refused-model failure sends one env page per command key (once=True); nothing is
        written to the cooldown file."""
        if self.cfg is None:
            return
        argv = self.chain_argv or self.argv
        key = cooldown.key(argv)
        model = model_of(argv) or "unknown"
        line = model_line(cli_error(self.log)[0])
        text = (
            "%s: model %s was refused\n%s\n"
            "fix the model name in board/config.json devloop.agents (or the account's registry file), "
            "then ack this page; until then every run skips this command; "
            "to list names: claude: use an alias such as opus; agy: run the CLI with a wrong --model: "
            "agy prints the list"
            % (key, model, line)
        )
        from . import envpages
        from .config import pool_for
        try:
            pool_for(self.cfg).report("env", envpages.model_ref(argv), text, once=True)
        except Exception as exc:
            print("agents: cannot write the model page for %s (%s)" % (key, exc), file=sys.stderr)

    def _model_why(self):
        models = []
        for t in self.tried:
            if t.get("outcome") == MODEL_OUTCOME and t.get("model") and t["model"] not in models:
                models.append(t["model"])
        cur = model_of(self.argv)
        if cur and cur not in models:
            models.append(cur)
        names = ", ".join(models) if models else "unknown"
        return "%s did not run: model not available (%s)" % (self.chain_role or self.role, names)

    def _cool(self):
        """An out-of-quota run cools its command machine-wide: until a minute after the reset its
        message names (a wrapper's: the earliest among its members' lines, reset_of), or for
        devloop.quota_retry_seconds when it names none (quota_wait). The record lists the members
        the message named (#53)."""
        said = cli_error(self.log)
        text, at = without_credit(said)
        now = time.time()
        retry = getattr(self.cfg, "quota_retry_seconds", None) or 1800
        members = set(filter(None, (member_of(line) for line in said[0].splitlines())))
        cooldown.record_quota(self.argv, math.ceil(now + quota_wait(text, at, now, retry)), _excerpt(text),
                              getattr(self.cfg, "name", None), self.chain_role or self.role, members=members)

    def _wait_for_quota(self, parked=None):
        """The last command said quota or login (or every one after it is parked): hand the row to
        the caller; when every command of the chain is parked, wait as _wait_parked; else set up the
        sleep until the reset (or the earliest end of a cooling command of the chain) with no slot
        held, after which the whole chain starts again with a fresh clock (D-091)."""
        self._release()
        row = self._cost(None, None, False, True, outcome=parked or "quota")
        now = time.time()
        if self._all_parked(self.full_chain, now) is not None:
            self._wait_parked(row, self.full_chain)
            return
        text, at = without_credit(cli_error(self.log))
        retry = getattr(self.cfg, "quota_retry_seconds", None) or 1800
        until = math.ceil(now + quota_wait(text, at, now, retry))   # as _cool records it
        own = cooldown.key(self.argv)
        for argv in self.full_chain:
            rec = cooldown.blocking(argv, now) if cooldown.key(argv) != own else None
            if rec is not None and rec.get("state") == "quota":
                until = min(until, cooldown.epoch(rec["until"]))
        self.proc = None
        self._long_sleep(row, until, now, parked)
        self._live("quota", osx.stamp(), self.argv, until=until)
        self.on_quota("wait", row=row, until=until, text=_excerpt(text))
        self._sleep_until(until)

    def _long_sleep(self, row, until, now, parked):
        """The checks of _long_wait for the sleep of _wait_for_quota (`parked`: the outcome that
        made it, None for a quota). A quota sleep raises LongWait (until) when handoff_after is set
        and it ends more than handoff_after from `now`. Any other raises LongWait (until None)
        with quota_waits_only, or with handoff_after unless it is a no-credit wait (#33)."""
        if parked is None:
            if self.handoff_after is None or until - now <= self.handoff_after:
                return
        elif not self.quota_waits_only and (self.handoff_after is None or parked == "no credit"):
            return
        listed = []
        for argv in self.full_chain:
            rec = cooldown.blocking(argv, now)
            if rec is not None:
                listed.append({"command": cooldown.record_key(argv, rec), "state": rec.get("state"),
                               "until": rec.get("until")})
        self.sleeping = True     # the row goes with the LongWait: stop() returns None
        self.until = until if parked is None else None
        raise LongWait(row, self.until, listed, self.chain_role or self.role)

    def _sleep_until(self, until):
        """Set up the sleep until `until` with no slot held (self.wait, run by _wait_step: slices of
        at most devloop.poll_seconds with wait_check() before each); at its end the whole chain
        starts again with a fresh clock and the sleep is added to self.waited. Issue #69: each pass
        also looks at the chain again (the availability probe, then the cooldown file): when a
        command that was parked as the sleep began is no longer parked (`actl tickets login-ok`, a
        probe that clears its record, a no-credit re-check that came due), the sleep ends early and
        the chain starts again from its first command, as at the end of the sleep."""
        self.sleeping = True     # from here on the row is the caller's: stop() returns None
        self.until = until
        began = time.time()
        parked = [argv for argv in self.full_chain if cooldown.blocking(argv, began) is not None]

        def one_pass():
            if until - time.time() <= 0:
                return True
            if parked:
                availability.refresh(self.cfg)
                now = time.time()
                if any(cooldown.blocking(argv, now) is None for argv in parked):
                    return True
            if self.wait_check is not None:
                self.wait_check()
            return False
        self.wait = (one_pass, began)

    def _restart(self):
        """After a wait: hook "over", then the whole chain (as board/config.json gives it now)
        again with a fresh clock."""
        self.on_quota("over")
        order = self._current_order()
        if order is not None:
            self.indexes = [i for i, _ in order]
            self.full_chain = [argv for _, argv in order]
            self.configured = [argv for _, argv in sorted(order, key=lambda c: c[0])]
        self.chain = list(self.full_chain)
        self.popped = 0
        self.tried = []
        self.started = time.time()
        self.waited_before = self.waited
        self.launch()
        self.sleeping = False

    def _current_chain(self, say=True):
        """The role's configured commands as board/config.json gives them now, with this run's effort,
        from index self.first (the last command when the chain is now shorter); self.configured when
        there is no cfg or the config cannot be read (then one line on stderr when `say`)."""
        order = self._current_order(say, step=False)
        return list(self.configured) if order is None else [argv for _, argv in order]

    def _current_order(self, say=True, step=True):
        """chain_order of the role as board/config.json gives it now (this run's effort, from
        self.first clipped to the last command; `step` False = configured order, no step); None
        when there is no cfg or the config cannot be read (then one line on stderr when `say`)."""
        root = getattr(self.cfg, "root", None)
        if root is None:
            return None
        from .config import Config
        role = self.chain_role or self.role
        try:
            cfg = Config(root)
            first = min(self.first, len(cfg.agent_chain(role)) - 1)
            if not step:
                chain = [with_effort(argv, self.effort) for argv in cfg.agent_chain(role)]
                return list(enumerate(chain))[first:]
            probed = availability.lookup(cfg)
            order = chain_order(cfg, role, self.effort, first, rows=availability.rows_of(probed))
            self.probed = probed     # the launch() that follows a restart applies this probe
            return order
        except osx.OSFailure as exc:
            if say:
                print("agents: cannot re-read the %s chain, keeping the one this run has (%s)" % (role, exc),
                      file=sys.stderr)
            return None

    def _seconds(self):
        """Wall time since start less its quota and parked waits; a run stopped within a tenth of a
        second keeps more digits rather than reading 0."""
        spent = time.time() - self.began - (self.waited - self.slot_waited)
        return round(spent, 1) or round(spent, 4)

    def _cost(self, result, rc, timed_out, out_of_quota, outcome=None):
        if outcome is None:
            if timed_out:
                outcome = "timeout"
            elif out_of_quota:
                outcome = "out of quota"
            elif result is None:
                outcome = "no hand-in"
            else:
                outcome = result.get("kind") or "hand-in"
        cost = {"role": self.role, "model": model_of(self.argv), "effort": effort_of(self.argv),
                "command": command_name(self.argv), "round": self.round_no,
                "seconds": self._seconds(), "at": osx.now(),
                "outcome": outcome, "run_dir": self.run_dir}
        if self.tried:
            cost["fell_back_from"] = self.tried
        prices = getattr(self.cfg, "prices", None) if self.cfg is not None else None
        usage = usage_from_log(self.log, (prices or {}).get(cost["model"]))
        if os.path.basename(self.argv[0]) == "claude":
            registry = self.env.get(accounts.ENV) or accounts.registry_dir(self.cfg)
            config_dir = accounts.claude_config_dir(self.argv, os.path.abspath(registry))
            if usage.get("input_tokens") is None:
                usage = usage_from_transcript(self.cwd, self.attempt_started, config_dir) or usage
            if not usage.get("from_transcript"):
                usage.update(subagent_usage(self.cwd, usage.get("session_id"), config_dir))
            usage.update(claude_metrics(self.log, self.cwd, usage.get("session_id"), config_dir))
        else:
            usage.update(log_metrics(self.log))
        cost.update(usage)
        return cost


def _log_tail(log):
    """(the log's last 8000 characters, the log's mtime); ("", now) when it cannot be read."""
    try:
        with open(log, errors="replace") as fh:
            text = fh.read()[-8000:]
        return text, os.path.getmtime(log)
    except OSError:
        return "", time.time()


_CODEX_EVENTS = ("thread.started", "turn.started", "turn.completed", "turn.failed")


def cli_error(log, rc=None):
    """(what the CLI itself said went wrong, the log's mtime as _log_tail gives it).

    A claude `--output-format json` log (its last JSON-object line with "type": "result" and an
    "is_error" key) gives that object's "result" when is_error is true and "" when it is false. A
    codex `exec --json` log (a JSON-object line of type thread.started, turn.started,
    turn.completed or turn.failed) gives, in log order joined by newlines, the message of every
    error event, the error.message of every turn.failed event and the item.message of every
    item.completed event whose item is an error; agent messages never count. When none of those
    says login, credit or quota (_says_trouble), the plain lines of the log's tail (the window
    _log_tail reads; _plain_lines: never the model's own output) are given instead if they do: a
    wrapper that restates its cost as codex events may print its quota as a plain line (#46). Those
    plain lines are read only for a run that failed: `rc` 0 leaves them out (rc None, not known,
    reads them). Any other log gives its tail, as _log_tail; a missing log ("", now)."""
    tail, at = _log_tail(log)
    try:
        with open(log, errors="replace") as fh:
            whole = fh.read()
    except OSError:
        return tail, at
    lines = whole.splitlines()
    events = []
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            events.append(data)
    results = [e for e in events if e.get("type") == "result" and "is_error" in e]
    if results:
        last = results[-1]
        text = last.get("result") if last.get("is_error") is True else ""
        return (text if isinstance(text, str) else ""), at
    if not any(e.get("type") in _CODEX_EVENTS for e in events):
        return tail, at
    said = []
    for e in events:
        if e.get("type") == "error":
            said.append(e.get("message"))
        elif e.get("type") == "turn.failed" and isinstance(e.get("error"), dict):
            said.append(e["error"].get("message"))
        elif (e.get("type") == "item.completed" and isinstance(e.get("item"), dict)
              and e["item"].get("type") == "error"):
            said.append(e["item"].get("message"))
    said = "\n".join(m for m in said if isinstance(m, str))
    if rc != 0 and not _says_trouble(said, at):
        plain = _plain_lines(tail, len(whole) > len(tail))
        if _says_trouble(plain, at):
            return plain, at
    return said, at


# A wrapper's lines that restate the model's own output (the agy adapter's stdout): never read for
# trouble, since the model may well write "rate limit" or "quota" in its work.
_OUTPUT_PREFIXES = ("agy-out| ", "agy| ")


def _plain_lines(tail, cut):
    """The lines of `tail` that are neither JSON objects nor the model's output (_OUTPUT_PREFIXES):
    a wrapper's stderr (agy-err| ...) and other wrappers' unprefixed lines; with `cut`, the first
    (partial) line left out."""
    lines = tail.splitlines()[1 if cut else 0:]
    return "\n".join(l for l in lines if l.strip() and not l.lstrip().startswith("{")
                     and not l.startswith(_OUTPUT_PREFIXES))


def _says_trouble(text, at):
    """`text` holds a LOGIN_SIGNS, CREDIT_SIGNS or MODEL_SIGNS phrase, or says quota (_says_quota_text)."""
    low = text.lower()
    return any(sign in low for sign in LOGIN_SIGNS + CREDIT_SIGNS + MODEL_SIGNS) or _says_quota_text(text, at)


def _says_quota(log, rc=None):
    return _says_quota_text(*cli_error(log, rc))


def _says_quota_text(text, at):
    low = text.lower().replace("_", " ")
    return any(sign in low for sign in QUOTA_SIGNS) or reset_of(text, at) is not None


def _says_login(log, rc):
    """A run with a non-zero exit code whose CLI error text holds a LOGIN_SIGNS phrase."""
    if not rc:
        return False
    low = cli_error(log, rc)[0].lower()
    return any(sign in low for sign in LOGIN_SIGNS)


def _says_credit(log, rc):
    """A run with a non-zero exit code whose CLI error text holds a CREDIT_SIGNS phrase."""
    if not rc:
        return False
    low = cli_error(log, rc)[0].lower()
    return any(sign in low for sign in CREDIT_SIGNS)


def _says_model(log, rc):
    """A run with a non-zero exit code whose CLI error text holds a MODEL_SIGNS phrase."""
    if not rc:
        return False
    low = cli_error(log, rc)[0].lower()
    return any(sign in low for sign in MODEL_SIGNS)


def model_line(text, limit=200):
    """The first line of `text` that holds a MODEL_SIGNS phrase, at most `limit` characters."""
    for line in text.splitlines():
        if any(sign in line.lower() for sign in MODEL_SIGNS):
            return line.strip()[:limit]
    return text.strip()[:limit]


def credit_line(text, limit=200):
    """The first line of `text` that holds a CREDIT_SIGNS phrase, at most `limit` characters."""
    for line in text.splitlines():
        if any(sign in line.lower() for sign in CREDIT_SIGNS):
            return line.strip()[:limit]
    return text.strip()[:limit]


# A wrapper that tries several members (accounts, CLIs) prints each member's own line behind the
# member's name: "<member>: text", "<member> | text" or "[<member>] text", where <member> is
# "<word>:<word>" or more words joined by ":" (e.g. "claude-api:opus", "agy:acct1",
# "agy:acct1:model"; a word is letters, digits, ".", "_", "-", "/" or "@", the first starting with a
# letter, the others not with "/").
_MEMBER = re.compile(r"^\s*\[?([A-Za-z][\w.\-/@]*(?::[\w.\-@][\w.\-/@]*)+)\]?\s*(?::|\|)?\s+\S")


def member_of(line):
    """The member name a wrapper line starts with, or None."""
    m = _MEMBER.match(line)
    return m.group(1) if m else None


def credit_reports(text, limit=200):
    """[(member or None, line)] for every line of `text` that holds a CREDIT_SIGNS phrase, each
    member once (its first line), lines at most `limit` characters."""
    out, seen = [], set()
    for line in text.splitlines():
        if not any(sign in line.lower() for sign in CREDIT_SIGNS):
            continue
        member = member_of(line)
        if member in seen:
            continue
        seen.add(member)
        out.append((member, line.strip()[:limit]))
    return out


def without_credit(said):
    """(text, at) with the lines that hold a CREDIT_SIGNS phrase left out."""
    text, at = said
    return "\n".join(l for l in text.splitlines()
                     if not any(sign in l.lower() for sign in CREDIT_SIGNS)), at


def reset_of(text, at):
    """The reset devloop waits for (#32): the lines of each wrapper member (member_of) read on their
    own and the lines of no member together, each by quota_reset; the earliest of them, or None.
    A text with no member lines gives quota_reset(text, at)."""
    groups = {}
    for line in (text or "").splitlines():
        groups.setdefault(member_of(line), []).append(line)
    found = [quota_reset("\n".join(lines), at) for lines in groups.values()]
    found = [f for f in found if f is not None]
    return min(found) if found else None


def login_line(text, limit=200):
    """The first line of `text` that holds a LOGIN_SIGNS phrase, at most `limit` characters."""
    for line in text.splitlines():
        if any(sign in line.lower() for sign in LOGIN_SIGNS):
            return line.strip()[:limit]
    return text.strip()[:limit]


def _excerpt(text, limit=200):
    """The part of the CLI's message that says quota, at most `limit` characters (lines that say
    no credit left out)."""
    text = without_credit((text, None))[0] or text
    low = text.lower().replace("_", " ")
    hits = [low.rfind(sign) for sign in QUOTA_SIGNS + ("reset",)]
    hits = [h for h in hits if h >= 0]
    if not hits:
        return text.strip()[-limit:]
    i = max(hits)
    begin = text.rfind("\n", 0, i) + 1
    end = text.find("\n", i)
    line = text[begin:end if end >= 0 else len(text)].strip()
    return line[:limit]


# ---------------------------------------------------------------- quota reset

_UNITS = {"d": 86400, "day": 86400, "days": 86400, "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
          "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60}
_CLOCK = re.compile(r"\breset(?:s)?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?(?:\s*(am|pm)\b)?", re.I)
_SPAN = re.compile(r"\breset(?:s)?\s+in\s+((?:\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m)(?![a-z])[\s,]*(?:and\s+)?)+)",
                   re.I)
_SPAN_PART = re.compile(r"(\d+)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m)(?![a-z])", re.I)
_TRY_SPAN = re.compile(r"\btry again in\s+((?:\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m)\b[\s,]*(?:and\s+)?)+)",
                       re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_TRY_DATE = re.compile(
    r"\btry again at\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
    r"(?:\s*,?\s*(\d{4}))?\s*,?\s+(\d{1,2}):(\d{2})\s*(am|pm)\b", re.I)
_TRY_CLOCK = re.compile(r"\btry again at\s+(\d{1,2}):(\d{2})\s*(am|pm)\b", re.I)
_EPOCH = re.compile(r"limit reached\s*\|\s*(\d{9,11})\b", re.I)
GRACE = 600   # a time of day at most this many seconds before `at` is today's (the CLI's clock may run ahead)


def _twelve(hour, half):
    """A 12-hour clock hour as 0-23, or None when it is not 1-12."""
    if not 1 <= hour <= 12:
        return None
    return hour % 12 + (12 if half.lower() == "pm" else 0)


def quota_reset(text, at):
    """The epoch a CLI's usage-limit message says the limit resets, or None (D-091 item 5).

    Read: a time of day ("resets 3pm", "resets 3:30pm", "resets at 15:00", "will reset at 5pm"),
    local time, the next one after `at` (one at most GRACE s before `at` is today's); a duration
    ("resets in 2h 30m", "resets in 1 hour", "Resets in 2h14m", "resets in 1d2h3m"; a trailing
    seconds part is ignored); codex's "try again at Nov 11th, 2026 2:23 AM" (the
    year is optional: without it the next such moment, by the same GRACE rule), "try again at
    2:23 AM" (a time of day) and "try again in 2 days 3 hours 5 minutes"; or an epoch ("... limit reached|1762473600"). The
    last match in the text wins."""
    found = []
    for m in _CLOCK.finditer(text or ""):
        hour, minute, half = int(m.group(1)), m.group(2), (m.group(3) or "").lower()
        minute = int(minute) if minute is not None else None
        if half:
            if not 1 <= hour <= 12:
                continue
            hour = hour % 12 + (12 if half == "pm" else 0)
        elif minute is None or hour > 23:
            continue
        if minute is not None and minute > 59:
            continue
        day = time.localtime(at)
        when = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, hour, minute or 0, 0, 0, 0, -1))
        if when < at - GRACE:
            when = time.mktime((day.tm_year, day.tm_mon, day.tm_mday + 1, hour, minute or 0, 0, 0, 0, -1))
        found.append((m.start(), when))
    for m in _TRY_CLOCK.finditer(text or ""):
        hour, minute = _twelve(int(m.group(1)), m.group(3)), int(m.group(2))
        if hour is None or minute > 59:
            continue
        day = time.localtime(at)
        when = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, hour, minute, 0, 0, 0, -1))
        if when < at - GRACE:
            when = time.mktime((day.tm_year, day.tm_mon, day.tm_mday + 1, hour, minute, 0, 0, 0, -1))
        found.append((m.start(), when))
    for m in _TRY_DATE.finditer(text or ""):
        month = _MONTHS.index(m.group(1)[:3].lower()) + 1
        dom, hour, minute = int(m.group(2)), _twelve(int(m.group(4)), m.group(6)), int(m.group(5))
        if hour is None or minute > 59:
            continue
        if m.group(3):
            years = [int(m.group(3))]
        else:
            years = range(time.localtime(at).tm_year, time.localtime(at).tm_year + 9)
        for year in years:
            if not 1 <= dom <= calendar.monthrange(year, month)[1]:
                continue
            when = time.mktime((year, month, dom, hour, minute, 0, 0, 0, -1))
            if m.group(3) or when >= at - GRACE:
                found.append((m.start(), when))
                break
    for m in list(_SPAN.finditer(text or "")) + list(_TRY_SPAN.finditer(text or "")):
        seconds = sum(int(n) * _UNITS[u.lower()] for n, u in _SPAN_PART.findall(m.group(1)))
        found.append((m.start(), at + seconds))
    for m in _EPOCH.finditer(text or ""):
        found.append((m.start(), float(m.group(1))))
    if not found:
        return None
    return max(found, key=lambda f: f[0])[1]


def quota_wait(text, at, now, retry_seconds):
    """Seconds to wait before running again: until a minute after the reset the text names (at
    least 60), else retry_seconds."""
    reset = reset_of(text, at)
    if reset is None:
        return retry_seconds
    return max(60, reset + 60 - now)


def earliest_reset(chain, argv, reset, now):
    """The smallest of `reset` (an epoch or None) and the until epoch of the quota record that
    blocks each command of `chain` whose cooldown key differs from argv's; None when there is none."""
    found = [] if reset is None else [reset]
    own = cooldown.key(argv)
    for c in chain:
        rec = cooldown.blocking(c, now) if cooldown.key(c) != own else None
        if rec is not None and rec.get("state") == "quota" and cooldown.epoch(rec["until"]) is not None:
            found.append(cooldown.epoch(rec["until"]))
    return min(found) if found else None


# ---------------------------------------------------------------- usage

EMPTY = {"input_tokens": None, "output_tokens": None, "cache_read_tokens": None,
         "cache_write_tokens": None, "usd": None, "session_id": None,
         "subagent_input_tokens": None, "subagent_output_tokens": None,
         "subagent_cache_read_tokens": None, "subagent_cache_write_tokens": None}

TOKENS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
SUBAGENT = tuple("subagent_" + k for k in TOKENS)
_MODEL_USAGE = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")


def _codex_usage(text, price):
    """Usage summed from codex `exec --json` turn.completed events, or None when the log has none.

    codex counts cached input inside input_tokens, so input is the sum of input_tokens minus the
    sum of cached_input_tokens. A field missing from a turn counts 0. Dollars come from `price`
    ({"input", "cached_input", "output"}, US dollars per million tokens) or stay None."""
    sums = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    found = False
    session = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("type") == "thread.started" and session is None:
            session = data.get("thread_id")
        elif data.get("type") == "turn.completed" and isinstance(data.get("usage"), dict):
            found = True
            for key in sums:
                value = data["usage"].get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    sums[key] += value
    if not found:
        return None
    fresh = sums["input_tokens"] - sums["cached_input_tokens"]
    out = dict(EMPTY)
    out.update(input_tokens=fresh, cache_read_tokens=sums["cached_input_tokens"],
               output_tokens=sums["output_tokens"], session_id=session)
    if price:
        out["usd"] = (fresh * price["input"] + sums["cached_input_tokens"] * price["cached_input"]
                      + sums["output_tokens"] * price["output"]) / 1e6
    return out


def usage_from_log(log, price=None):
    """Token counts from an agent log; unknown stays None, never 0.

    A log with a codex `turn.completed` event (with a dict `usage`) is read as codex: the events
    are summed, and dollars are computed from `price` ({"input", "cached_input", "output"} per
    million tokens) or None. Any other log is read as a `claude -p --output-format json` log: its
    last line with a dict usage gives total_cost_usd and session_id as they are (`price` does not
    apply), and its tokens are the sums of its modelUsage entries (every model the run used, its
    subagents included) when every entry holds the four integer counts, else its usage."""
    out = dict(EMPTY)
    try:
        with open(log, errors="replace") as fh:
            text = fh.read()
    except OSError:
        return out
    codex = _codex_usage(text, price)
    if codex is not None:
        return codex
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        usage = data.get("usage") if isinstance(data, dict) else None
        if isinstance(usage, dict):
            out.update(input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                       cache_read_tokens=usage.get("cache_read_input_tokens"),
                       cache_write_tokens=usage.get("cache_creation_input_tokens"),
                       usd=data.get("total_cost_usd"), session_id=data.get("session_id"))
            models = data.get("modelUsage")
            if isinstance(models, dict) and models:
                out["models_used"] = sorted(str(k) for k in models)
            if (isinstance(models, dict) and models
                    and all(isinstance(e, dict) and all(isinstance(e.get(k), int) and not isinstance(e.get(k), bool)
                                                        for k in _MODEL_USAGE) for e in models.values())):
                out.update({t: sum(e[k] for e in models.values()) for t, k in zip(TOKENS, _MODEL_USAGE)})
            break
    return out


def model_version(model, models_used):
    """The version of the run's own `model` from `models_used`: the entry containing `model` as a
    dash-separated word ("opus" -> "claude-opus-5-6"), else the only entry, else None. Returns None
    if several match or `models_used` is empty/missing."""
    if not models_used:
        return None
    if model:
        word = str(model).lower()
        hits = [m for m in models_used if word in str(m).lower().split("-")]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return None
    return models_used[0] if len(models_used) == 1 else None


def model_text(row):
    """`row["model"]` with its resolved version from `models_used` when known and different, e.g.
    "opus (claude-opus-5-6)"."""
    model = row.get("model")
    if not model:
        return None
    ver = model_version(model, row.get("models_used"))
    if ver and ver != model:
        return "%s (%s)" % (model, ver)
    return str(model)


def _transcript_folder(cwd, config_dir=None):
    """The CLI's transcript folder for `cwd`: <config_dir, else ~/.claude>/projects/<abspath with
    every non-alphanumeric character turned into "-">."""
    return os.path.join(config_dir or os.path.join(os.path.expanduser("~"), ".claude"), "projects",
                        re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd)))


def _sum_transcript(path, totals, seen):
    """Add one transcript file's message usages to `totals`, each message id in `seen` once.
    Raises OSError when the file cannot be read."""
    with open(path, errors="replace") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            msg = row.get("message") if isinstance(row, dict) else None
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if not isinstance(usage, dict) or msg.get("id") in seen:
                continue
            seen.add(msg.get("id"))
            totals["input_tokens"] += usage.get("input_tokens") or 0
            totals["output_tokens"] += usage.get("output_tokens") or 0
            totals["cache_read_tokens"] += usage.get("cache_read_input_tokens") or 0
            totals["cache_write_tokens"] += usage.get("cache_creation_input_tokens") or 0


def subagent_usage(cwd, session_id, config_dir=None):
    """The tokens a claude session's subagents spent: the sums of every transcript file under
    <transcript folder>/<session_id>/subagents/ (any depth), each message id once; 0 when there is
    none. All None when session_id is not a non-empty string or the session's own transcript
    <session_id>.jsonl is not there."""
    out = dict.fromkeys(SUBAGENT)
    if not isinstance(session_id, str) or not session_id:
        return out
    folder = _transcript_folder(cwd, config_dir)
    if not os.path.isfile(os.path.join(folder, session_id + ".jsonl")):
        return out
    totals = dict.fromkeys(TOKENS, 0)
    seen = set()
    for path in sorted(glob.glob(os.path.join(glob.escape(folder), glob.escape(session_id), "subagents", "**", "*.jsonl"),
                                 recursive=True)):
        if os.path.isfile(path):
            try:
                _sum_transcript(path, totals, seen)
            except OSError:
                return out
    return {"subagent_" + k: v for k, v in totals.items()}


def usage_from_transcript(cwd, since, config_dir=None):
    """Sum the usage of a stopped run from the CLI transcript written under ~/.claude/projects
    (<config_dir>/projects when given: a claude login account's folder).

    The transcript folder is the run's cwd with every non-alphanumeric character turned into "-";
    the run's file is the newest one there that was written after it started. The totals include
    its subagents' transcripts, whose part is also in the subagent_* fields (subagent_usage)."""
    folder = _transcript_folder(cwd, config_dir)
    try:
        files = [f for f in glob.glob(os.path.join(folder, "*.jsonl")) if os.path.getmtime(f) >= since - 5]
    except OSError:
        return None
    if not files:
        return None
    path = max(files, key=os.path.getmtime)
    totals = dict.fromkeys(TOKENS, 0)
    seen = set()
    try:
        _sum_transcript(path, totals, seen)
    except OSError:
        return None
    if not seen:
        return None
    out = dict(EMPTY)
    out["session_id"] = os.path.basename(path)[:-6]
    sub = subagent_usage(cwd, out["session_id"], config_dir)
    out.update(sub)
    out.update({k: totals[k] + (sub["subagent_" + k] or 0) for k in TOKENS})
    out["from_transcript"] = True
    return out


# ---------------------------------------------------------------- run metrics (#73, #71 item 4)

METRICS = ("turns", "peak_context_tokens", "top_tool_results", "failures")
TOP_TOOL_RESULTS = 3


def _read(log):
    try:
        with open(log, errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _result_turns(text):
    """num_turns of the last `claude -p --output-format json` result line in `text`, or None."""
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("type") == "result":
            turns = data.get("num_turns")
            return turns if isinstance(turns, int) and not isinstance(turns, bool) else None
    return None


def _text_bytes(content):
    """UTF-8 bytes of a tool result's text: a string, or the text parts of a list of blocks."""
    if isinstance(content, str):
        return len(content.encode("utf-8"))
    if isinstance(content, list):
        return sum(_text_bytes(b.get("text")) for b in content if isinstance(b, dict) and b.get("type") == "text")
    return 0


def _text(content):
    """A tool result's text: a string, or the text parts of a list of blocks."""
    if isinstance(content, list):
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return content if isinstance(content, str) else ""


def _top(results):
    """The TOP_TOOL_RESULTS largest of [(bytes, tool)], largest first, as [{"tool", "bytes"}]."""
    ranked = sorted(results, key=lambda r: -r[0])[:TOP_TOOL_RESULTS]
    return [{"tool": tool, "bytes": size} for size, tool in ranked]


def transcript_metrics(path):
    """What a claude session transcript (<session_id>.jsonl) says about the run's own conversation,
    its subagents' (isSidechain) rows left out: messages (distinct assistant message ids),
    peak_context_tokens (the largest input + cache read + cache write of one assistant message: the
    context that call read; None when no message has a usage), top_tool_results (the largest
    tool results, each tool named by its tool_use id) and failures (core/failures.of_run of the tool
    results). None when the file cannot be read."""
    names, peak, results, texts, seen = {}, None, [], [], set()
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or row.get("isSidechain") is True:
                    continue
                msg = row.get("message")
                if not isinstance(msg, dict):
                    continue
                content = msg.get("content") if isinstance(msg.get("content"), list) else []
                if row.get("type") == "assistant" or msg.get("role") == "assistant":
                    if msg.get("id") is not None:
                        seen.add(msg.get("id"))
                    usage = msg.get("usage")
                    if isinstance(usage, dict):
                        ctx = sum(v for v in (usage.get(k) for k in ("input_tokens", "cache_read_input_tokens",
                                                                    "cache_creation_input_tokens"))
                                  if isinstance(v, int) and not isinstance(v, bool))
                        peak = ctx if peak is None else max(peak, ctx)
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("id"):
                            names[block["id"]] = block.get("name")
                    continue
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        results.append((_text_bytes(block.get("content")), names.get(block.get("tool_use_id"))))
                        texts.append(_text(block.get("content")))
    except OSError:
        return None
    return {"messages": len(seen), "peak_context_tokens": peak, "top_tool_results": _top(results),
            "failures": failures.of_run(texts)}


def claude_metrics(log, cwd, session_id, config_dir=None):
    """A claude run's METRICS: turns is num_turns of the log's result line (a run stopped before it
    printed one: the transcript's assistant message count); peak_context_tokens, top_tool_results and
    failures come from the session's transcript (transcript_metrics). A value the run left no record of is
    None, never a guess."""
    out = dict.fromkeys(METRICS)
    out["turns"] = _result_turns(_read(log))
    if isinstance(session_id, str) and session_id:
        got = transcript_metrics(os.path.join(_transcript_folder(cwd, config_dir), session_id + ".jsonl"))
        if got is not None:
            out["peak_context_tokens"] = got["peak_context_tokens"]
            out["top_tool_results"] = got["top_tool_results"]
            out["failures"] = got["failures"]
            if out["turns"] is None and got["messages"]:
                out["turns"] = got["messages"]
    return out


def log_metrics(log):
    """METRICS of a run that is not claude: a codex `exec --json` log gives top_tool_results and failures from its
    command_execution items' aggregated_output; turns and peak context are not in such a log (codex
    reports usage per turn of the whole exec, not per model call) and stay None, as does everything
    for any other program."""
    out = dict.fromkeys(METRICS)
    results, texts, found = [], [], False
    for line in (_read(log) or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("type") in ("thread.started", "turn.completed"):
            found = True
        item = data.get("item")
        if (data.get("type") == "item.completed" and isinstance(item, dict)
                and item.get("type") == "command_execution" and isinstance(item.get("aggregated_output"), str)):
            found = True
            results.append((len(item["aggregated_output"].encode("utf-8")), "command_execution"))
            texts.append(item["aggregated_output"])
    if found:
        out["top_tool_results"], out["failures"] = _top(results), failures.of_run(texts)
    return out


def total(rows):
    """Sum of cost rows (D-045: the ticket's total when it lands). A field nobody recorded stays
    None - unknown is not zero."""
    keys = TOKENS + SUBAGENT + ("usd", "seconds")
    out = {k: None for k in keys}
    for row in rows or []:
        for k in keys:
            v = row.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = (out[k] or 0) + v
    out["runs"] = len(rows or [])
    out["unknown_runs"] = sum(1 for r in rows or [] if r.get("input_tokens") is None)
    return out
