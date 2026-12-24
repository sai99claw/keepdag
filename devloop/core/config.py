"""Where things are and how the project wants the loop run.

Project settings live in `<project>/board/config.json` under the key "devloop"; everything has a
default except `release` (D-080: a project must ship a release script; the controller only calls
it). `hard_block` is the project's existing top-level list.
"""

import json
import os
import sys

from . import accounts, agents as agents_mod, cooldown, machine, osx, phase as phase_mod
from .gitx import Git

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # .../loop
KEEPDAG_HOME = os.path.dirname(HERE)                                      # the KeepDAG clone
LOCAL_MEMORY = (".devloop", "memory")                                # D-109: default memory folder, under the root
READ_ONLY_ROLES = ("creator", "reviewer", "consolidator", "consolidator_peer")   # claude without Edit


def claude(model, effort, edit=True):
    """A headless Claude Code command. Read-only roles may still Write (their hand-in file)."""
    tools = ["Read", "Edit", "Write", "Glob", "Grep", "Bash"] if edit else ["Read", "Write", "Glob", "Grep", "Bash"]
    return ["claude", "-p", "--model", model, "--effort", effort, "--permission-mode", "acceptEdits",
            "--allowedTools"] + tools + ["--output-format", "json"]


ROLES = ("creator", "worker", "worker_simple", "verifier", "verifier_simple", "reviewer", "fixer", "merger",
         "consolidator", "consolidator_peer")

# The chain a simple ticket's role runs instead (D-075 complexity); configured as [] or null it
# falls back to the role's own chain.
SIMPLE_CHAINS = {"worker": "worker_simple", "verifier": "verifier_simple"}

# D-116: one shared chain, devloop.agents.default, runs every role that has no chain of its own in
# devloop.agents.<role> (a chain given there is that role's override and runs as written). The
# shared chain's entries have the shapes of a role chain: commands, {"rotate": [...]} tiers and
# accounts entries (D-049 ②, #180, #189). The built-in one is a single claude opus command.
DEFAULT_AGENTS = {"default": [claude("opus", "medium")]}

# D-116: what each role sets for itself on the shared chain, in devloop.roles.<role>: its effort
# (D-084: the opener extra-high, everyone else medium) and, for a simple ticket's roles only, the
# model the shared chain's claude commands run with (D-084: sonnet; null = the shared chain's own).
ROLE_SETTINGS = {role: {"effort": "xhigh" if role == "creator" else "medium"} for role in ROLES}
for _simple in SIMPLE_CHAINS.values():
    ROLE_SETTINGS[_simple]["model"] = "sonnet"


def starter_agents(registry, clis=None):
    """`actl init`'s starter devloop.agents (#219, D-116): the shared chain `default` as one accounts
    entry naming the registry's usable accounts in (priority, id) order, with the built-in shared
    command's claude model (efforts are role settings, devloop.roles); None when the registry has no
    usable account. An account of another CLI is named only when its registry file gives its model:
    every command names its model (D-113). `clis` (the interactive init's answer) keeps only the
    accounts of those CLIs; None keeps every CLI."""
    ids = [a["id"] for a in accounts.select(registry, ["*"]) if (a["cli"] == "claude" or a["model"])
           and (clis is None or a["cli"] in clis)]
    if not ids:
        return None
    return {"default": [{"accounts": list(ids), "model": {"claude": agents_mod.model_of(argv)}}
                        for argv in DEFAULT_AGENTS["default"]]}


# The one list of devloop.* keys (#42): (key, type, default). scripts/project_config.py derives its
# devloop.* schema rows from it (check and doctor type every key here); DEFAULTS is its defaults.
# Types: int (not bool), number (int or float, not bool), bool, string, list, object; a trailing ?
# also allows null. A REQUIRED key's None default means "missing" (the project must set it).
KEYS = [
    ("pool", "string?", None),                  # default <KEEPDAG_HOME>/pools/<project name>
    ("pool_branch", "string", "main"),
    ("pool_remote", "string?", "origin"),
    ("main_branch", "string", "main"),
    ("remote", "string?", "origin"),            # code remote to push main to; null = local only
    ("worktrees", "string?", None),             # default <project>/../<project name>-devloop
    ("max_parallel", "int", 2),
    ("aggressive_parallel", "bool", False),     # #66, D-145: false = a group's tickets start only once every group before
                                                # it in the chain is landed or cancelled (read again every scheduling
                                                # pass, aggressive_parallel_now); true = later groups start early (every
                                                # open group at once); regression and landing follow the chain either
                                                # way. Old name: groups_in_parallel (KEY_ALIASES)
    ("merge_tests_clean", "bool", True),        # #74: a clean merge of main into a branch with merged tickets also runs
                                                # their own tests first (made by the merge step, not the controller's
                                                # tick); false = git's clean merge is committed as it is (the merger's
                                                # merges are always gated by the tickets' tests)
    ("max_rounds", "int", 3),
    ("issuer_timeout_seconds", "number", 3 * 3600),
    ("agent_timeout_seconds", "number", 3600),
    ("quota_retry_seconds", "int", 1800),       # wait after an agent hit its usage limit when its message names no reset
    ("no_credit_recheck_hours", "number", 6),   # #33: a command whose credit is too low is tried again this many hours on
    ("availability", "string?", None),          # #53 / D-119: shell command (cwd = the project root) printing which
                                                # accounts, members or commands are usable as JSON (core/availability.py);
                                                # run before a role's chain is picked; null = trust the cooldown records
    ("availability_ttl_seconds", "number", 300), # #53: how long one probe result serves every dispatch on the machine
    ("login_reprobe_seconds", "number?", 60),   # issue #79: a run that says its login failed waits this long, then
                                                # re-probes once: devloop.availability (uncached) when a row names the
                                                # account, else the same command runs once more; usable = not parked,
                                                # no page. null = park it and page at once (as before)
    ("handoff_wait_minutes", "number?", 30),    # an issuer hands its ticket off instead of a parked wait longer than this;
                                                # null = issuers wait as before
    ("max_unmeasured_red_checks", "int", 2),    # a ticket whose red check ended unmeasured in this many rounds in a row
                                                # stops as env (one env page naming the red-check log)
    ("max_same_red_checks", "int", 2),          # the red check rejecting the same case for the same reason in this many
                                                # rounds in a row sends the ticket to the opener (source "red check")
    ("max_unfinished_rounds", "int?", 2),       # #77: a case or unit run cut by the same test limit in this many rounds in
                                                # a row stops the ticket (timeout) with one page suggesting a larger
                                                # tests.timeout_seconds.run; null = the free rounds go on to the round cap
    ("affected_tests", "int", 10),              # #58: before merging, the issuer also runs at most this many existing test
                                                # files that name a function or an old string the ticket changed; 0 = off
    ("affected_tests_seconds", "int", 300),     # #59: the time limit of that run (and of its rerun on the base); a run
                                                # that does not finish in it does not count against the worker
    ("regression_timeout_seconds", "number", 3 * 3600),
    ("poll_seconds", "number", 10),
    ("release", "string", None),                # required: shell command run at the landed sha
    ("release_timeout_seconds", "number", 3600), # time limit of the release command at landing
    ("release_stages", "list?", None),          # #48: stable only: [{"name", "command", "check", "rollback"?}] run in
                                                # order instead of devloop.release (core/release.py); null = release
    ("notify", "string?", None),                # shell command run (detached) for every new decision, env or idle page
    ("notify_remind_hours", "number?", 2),      # an unread decision or env page is pushed again this many hours after
                                                # its last push (by a running controller); null = no reminders
    ("notify_remind_max", "int", 3),            # at most this many reminders per page
    ("worktree_setup", "string?", None),        # D-091 item 10: shell command run in every new worktree devloop
                                                # makes (cwd = the worktree, KEEPDAG_ROOT = the project); null = nothing
    ("preview_command", "string?", None),       # #45: shell command run (60 s limit) in a worktree at the verified sha of a
                                                # group with a verify "manual" ticket; what it prints (a URL or a file
                                                # path) is shown on the group's manual-check page; null = no preview
    ("base_tests", "list?", None),              # D-073 ①: ids of the ~1 minute base set; default tests.unittest.base
    ("rehearse_ids", "object?", None),          # #216: actl doctor --rehearse's layers, {layer name: one test id};
                                                # null = one layer `base` (the base ids)
    ("rehearse_ignored_files", "list", [".env*"]), # #217: fnmatch patterns of gitignored files the rehearsal names
                                                # when the main checkout has them and a worktree lacks them; [] = off
    ("code_map", "bool", True),                 # D-038 / D-115: every agent start gets a code map built from its tree
                                                # in <run_dir>/code-map.md; false = off
    ("required_fields", "object", {}),          # extra ticket fields the opener must fill: {"name": "what to write"}
    ("max_tickets_per_request", "int?", 10),    # #73: an opener hand-in opening more tickets than this must say in
                                                # "split_reason" why they cannot be merged (refused once without it;
                                                # the created page shows it); null = no cap
    ("unlimited_tokens", "bool", False),        # D-084 Q1: when true, memory consolidation is a two-model discussion
    ("machine_slots", "int?", None),            # at most N agent / test runs at once on the machine; null = no limit
    ("max_test_runs", "int?", None),            # at most N test runs at once on the machine, agents' included (needs
                                                # machine_slots); null = one per 8 GiB of memory, at least 1
    ("heavy_tests", "list?", None),             # #108: fnmatch patterns of the test ids that start a browser or an
                                                # emulator: only a run with one of them, or of more than 20 ids, counts
                                                # for max_test_runs; null = every run counts; [] = only the long ones
    ("regression_exclusive", "bool", False),    # true: a regression runs alone on the machine (needs machine_slots)
    ("slot_wait_seconds", "int?", 3600),        # #35: longest wait for a machine slot by an agent, the issuer's test runs
                                                # and the rehearsal (then it reports the holders); null = no limit
    ("accounts_dir", "string?", None),          # #184: the accounts registry; null = ~/.keepdag/accounts (pwd home)
    ("memory", "string?", None),                # D-088 / D-109: folder of the role/model/project memory files; null =
                                                # <root>/.devloop/memory (a local git repository of its own), relative =
                                                # against the project root; a folder in the root must have its own .git
    ("memory_reweigh_days", "number?", 14),     # #39 / D-108: a memory file not consolidated for this many days is
                                                # re-weighed even with no lesson waiting; null = off
    ("no_reverify_paths", "list", ["memory/", "docs/DECISIONS.md", "docs/HANDOFF.md"]),
                                                # D-090: when main moved after verification only in these paths,
                                                # the controller merges main in and lands without a second regression
    ("host_sample_seconds", "int?", 60),        # #44: the controller samples the machine into <worktrees>/runs/host/
                                                # <hostname>.jsonl every N seconds; null = off
    ("min_free_memory_gib", "number?", 1),      # #145: below this much available memory (GiB) the controller starts
                                                # no new agent or regression; null = off
    ("max_load_per_cpu", "number?", None),      # #89: host.pressure() reports load1 / cpus above this (and memory
                                                # below min_free_memory_gib); null = no load check
    ("prices", "object?", None),                # model name -> {"input", "cached_input", "output"} US dollars per
                                                # million tokens, for codex cost rows; null/{} = dollars unknown
    ("delegate_reading", "list", list(ROLES)),  # #181: roles whose runs hand bulk work to subagents; default every
                                                # role, [] = off
    ("delegate_model", "string?", None),        # #181: the subagents' model (claude: CLAUDE_CODE_SUBAGENT_MODEL);
                                                # null = one tier below the run's model on model_tiers
    ("large_read_bytes", "int?", 20000),       # #71: a claude agent's Read without offset/limit, or bare `cat`, of a
                                                # file over this many bytes is denied by a hook in the run's --settings
                                                # (devloop/hooks/large_read.py); null or 0 = off
    ("bash_max_output", "int?", 15000),        # #71: claude agents' BASH_MAX_OUTPUT_LENGTH (characters); codex agents'
                                                # -c tool_output_token_limit=<this // 4>; agy: none; null = CLI default
    ("prompt_limits", "object", {}),           # #82: command name -> the largest prompt (bytes) it takes; a command
                                                # whose prompt is larger is not started (the chain falls through).
                                                # Names: an account id, argv[0], a program or a CLI; null = no limit.
                                                # Built in (core/agents.py PROMPT_LIMITS): agy 122880
    ("prompt_max_bytes", "int?", 307200),      # D-147: a prompt (any role) over this many bytes is abnormal: no agent
                                                # starts, the round is not counted, one decision page for the main
                                                # session (core/promptsize.py); null = off
    ("model_tiers", "list",["fable", "opus", "sonnet", "haiku"]),
                                                # the model ladder, highest first: a run's subagents get the model one
                                                # below its own (the lowest stays itself; off the ladder: unnamed)
    ("revise_effort", "string?", "medium"),     # the revising opener's (actl new --revise) effort on the creator
                                                # chain; null = the chain's own effort (creator: xhigh)
    ("agy_efforts", "object", {}),              # #189: agy model -> the highest effort it offers (adapter --max-effort)
    ("agy_chrome_shim", "string?", None),       # #189: absolute path of the Chrome program agy accounts wrap; null = none
    ("sandbox", "string?", None),               # #44: null/"off" | "auto" | "bwrap" | "sandbox-exec": agents write only
                                                # their cwd, run dir, temp dir and account folder (core/sandbox.py)
    ("sandbox_writable", "list", []),           # #44: more paths sandboxed agents may write (absolute or ~/...)
    ("phase", "string", "iterate"),             # D-114: "explore" | "iterate" | "stable", the starting phase;
                                                # `actl phase set` (the pool's phase.json) wins once used
    ("agents", "object", DEFAULT_AGENTS),     # D-116: "default" = the shared chain; "<role>" = that role's own
    ("roles", "object", ROLE_SETTINGS),       # D-116: role -> {"effort", and for worker_simple/verifier_simple "model"}
]
DEFAULTS = {key: default for key, _, default in KEYS}
# D-145: old devloop.* key names still read: {old: new}. The old key is taken when the new one is
# absent; both set with different values is a config error; actl doctor warns to rename it.
KEY_ALIASES = {"groups_in_parallel": "aggressive_parallel"}
REQUIRED = ("release",)
KIND_WORDS = {"int": "a whole number", "number": "a number", "bool": "true or false",
              "string": "a string", "list": "a list", "object": "an object"}


def type_ok(value, kind):
    """Whether value has the KEYS type `kind` (also scripts/project_config.py's schema types)."""
    if kind.endswith("?"):
        return value is None or type_ok(value, kind[:-1])
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, {"bool": bool, "string": str, "list": list, "object": dict}[kind])


STAGE_KEYS = ("name", "command", "check", "rollback")


def _check_release_stages(stages):
    """Refuse a devloop.release_stages that is not a non-empty list of {"name", "command", "check",
    "rollback"?} objects (non-empty strings; rollback may be null) with unique names."""
    key = "board/config.json devloop.release_stages"
    if not isinstance(stages, list) or not stages:
        raise osx.OSFailure("%s must be null or a non-empty list of stages, not %r" % (key, stages))
    names = set()
    for i, st in enumerate(stages):
        if not isinstance(st, dict) or set(st) - set(STAGE_KEYS):
            raise osx.OSFailure("%s[%d] must be an object with only the keys %s, not %r" % (
                key, i, ", ".join(STAGE_KEYS), st))
        for field in STAGE_KEYS:
            value = st.get(field)
            if (field != "rollback" or value is not None) and not (isinstance(value, str) and value.strip()):
                raise osx.OSFailure("%s[%d].%s must be a non-empty string%s, not %r" % (
                    key, i, field, " or null" if field == "rollback" else "", value))
        if st["name"] in names:
            raise osx.OSFailure("%s[%d].name %r is used by an earlier stage; stage names are unique" % (
                key, i, st["name"]))
        names.add(st["name"])


class Config:
    def __init__(self, root=None):
        self.home = KEEPDAG_HOME
        self.root = root or project_root()
        self.name = os.path.basename(self.root.rstrip(os.sep))
        raw = osx.read_json(os.path.join(self.root, "board", "config.json"), {}) or {}
        loop = raw.get("devloop") or {}
        if not isinstance(loop, dict):
            raise osx.OSFailure("board/config.json: \"devloop\" must be an object")
        self.raw = raw
        self.values = dict(DEFAULTS)
        self.values.update({k: v for k, v in loop.items() if k not in ("agents", "roles")})
        for old_key, new_key in sorted(KEY_ALIASES.items()):
            self.values.pop(old_key, None)
            value = alias_value(loop, old_key, new_key)
            if value is not None:
                self.values[new_key] = value
        agents = dict(DEFAULTS["agents"])
        agents.update(loop.get("agents") or {})
        self.values["agents"] = agents
        self.values["roles"] = self._role_settings(loop.get("roles"))
        slots = self.values.get("machine_slots")
        if slots is not None and (isinstance(slots, bool) or not isinstance(slots, int) or slots < 1):
            raise osx.OSFailure("board/config.json devloop.machine_slots must be null or a whole number "
                                ">= 1, not %r" % (slots,))
        runs = self.values.get("max_test_runs")
        if runs is not None and (isinstance(runs, bool) or not isinstance(runs, int) or runs < 1):
            raise osx.OSFailure("board/config.json devloop.max_test_runs must be null or a whole number "
                                ">= 1, not %r" % (runs,))
        heavy = self.values.get("heavy_tests")
        if heavy is not None and not (isinstance(heavy, list) and all(isinstance(p, str) and p for p in heavy)):
            raise osx.OSFailure("board/config.json devloop.heavy_tests must be null or a list of test id "
                                "patterns (non-empty strings), not %r" % (heavy,))
        cap = self.values.get("max_tickets_per_request")
        if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap < 1):
            raise osx.OSFailure("board/config.json devloop.max_tickets_per_request must be null or a whole "
                                "number >= 1, not %r" % (cap,))
        mem = self.values.get("memory")
        if mem is not None and not (isinstance(mem, str) and mem):
            raise osx.OSFailure("board/config.json devloop.memory must be null or a folder path (a "
                                "non-empty string), not %r" % (mem,))
        if mem is not None:
            self._check_memory_folder(mem)
        days = self.values.get("memory_reweigh_days")
        if days is not None and (isinstance(days, bool) or not isinstance(days, (int, float)) or not days > 0):
            raise osx.OSFailure("board/config.json devloop.memory_reweigh_days must be null or a number of "
                                "days > 0, not %r" % (days,))
        acc = self.values.get("accounts_dir")
        if acc is not None and not (isinstance(acc, str) and (os.path.isabs(acc) or acc.startswith("~/"))):
            raise osx.OSFailure("board/config.json devloop.accounts_dir must be null or a folder outside "
                                "every repository, given as an absolute path or one starting with ~/, "
                                "not %r" % (acc,))
        setup = self.values.get("worktree_setup")
        if setup is not None and not (isinstance(setup, str) and setup):
            raise osx.OSFailure("board/config.json devloop.worktree_setup must be null or a shell "
                                "command (a non-empty string), not %r" % (setup,))
        preview = self.values.get("preview_command")
        if preview is not None and not (isinstance(preview, str) and preview):
            raise osx.OSFailure("board/config.json devloop.preview_command must be null or a shell "
                                "command (a non-empty string), not %r" % (preview,))
        rehearse = self.values.get("rehearse_ids")
        if rehearse is not None and not (isinstance(rehearse, dict) and rehearse and all(
                isinstance(k, str) and k and isinstance(v, str) and v for k, v in rehearse.items())):
            raise osx.OSFailure("board/config.json devloop.rehearse_ids must be null or a non-empty object "
                                "of layer name -> one test id (both non-empty strings), not %r" % (rehearse,))
        ignored = self.values.get("rehearse_ignored_files")
        if not (isinstance(ignored, list) and all(isinstance(p, str) and p for p in ignored)):
            raise osx.OSFailure("board/config.json devloop.rehearse_ignored_files must be a list of "
                                "non-empty fnmatch patterns ([] = off), not %r" % (ignored,))
        stages = self.values.get("release_stages")
        if stages is not None:
            _check_release_stages(stages)
        notify = self.values.get("notify")
        if notify is not None and not (isinstance(notify, str) and notify):
            raise osx.OSFailure("board/config.json devloop.notify must be null or a shell "
                                "command (a non-empty string), not %r" % (notify,))
        hours = self.values.get("notify_remind_hours")
        if hours is not None and not (isinstance(hours, (int, float)) and not isinstance(hours, bool)
                                      and hours > 0):
            raise osx.OSFailure("board/config.json devloop.notify_remind_hours must be null or a "
                                "number of hours > 0, not %r" % (hours,))
        recheck = self.values.get("no_credit_recheck_hours")
        if not (isinstance(recheck, (int, float)) and not isinstance(recheck, bool) and recheck > 0):
            raise osx.OSFailure("board/config.json devloop.no_credit_recheck_hours must be a number of "
                                "hours > 0, not %r" % (recheck,))
        probe = self.values.get("availability")
        if probe is not None and not (isinstance(probe, str) and probe.strip()):
            raise osx.OSFailure("board/config.json devloop.availability must be null or a shell "
                                "command (a non-empty string), not %r" % (probe,))
        ttl = self.values.get("availability_ttl_seconds")
        if not (isinstance(ttl, (int, float)) and not isinstance(ttl, bool) and ttl >= 0):
            raise osx.OSFailure("board/config.json devloop.availability_ttl_seconds must be a number of "
                                "seconds >= 0, not %r" % (ttl,))
        reprobe = self.values.get("login_reprobe_seconds")
        if reprobe is not None and not (isinstance(reprobe, (int, float)) and not isinstance(reprobe, bool)
                                        and reprobe >= 0):
            raise osx.OSFailure("board/config.json devloop.login_reprobe_seconds must be null or a number of "
                                "seconds >= 0, not %r" % (reprobe,))
        wait = self.values.get("handoff_wait_minutes")
        if wait is not None and not (isinstance(wait, (int, float)) and not isinstance(wait, bool) and wait > 0):
            raise osx.OSFailure("board/config.json devloop.handoff_wait_minutes must be null or a "
                                "number of minutes > 0, not %r" % (wait,))
        unmeasured = self.values.get("max_unmeasured_red_checks")
        if isinstance(unmeasured, bool) or not isinstance(unmeasured, int) or unmeasured < 1:
            raise osx.OSFailure("board/config.json devloop.max_unmeasured_red_checks must be a whole "
                                "number >= 1, not %r" % (unmeasured,))
        same = self.values.get("max_same_red_checks")
        if isinstance(same, bool) or not isinstance(same, int) or same < 1:
            raise osx.OSFailure("board/config.json devloop.max_same_red_checks must be a whole "
                                "number >= 1, not %r" % (same,))
        unfinished = self.values.get("max_unfinished_rounds")
        if unfinished is not None and (isinstance(unfinished, bool) or not isinstance(unfinished, int)
                                       or unfinished < 1):
            raise osx.OSFailure("board/config.json devloop.max_unfinished_rounds must be null or a "
                                "whole number >= 1, not %r" % (unfinished,))
        affected = self.values.get("affected_tests")
        if isinstance(affected, bool) or not isinstance(affected, int) or affected < 0:
            raise osx.OSFailure("board/config.json devloop.affected_tests must be a whole number "
                                ">= 0, not %r" % (affected,))
        affected_s = self.values.get("affected_tests_seconds")
        if isinstance(affected_s, bool) or not isinstance(affected_s, int) or affected_s < 1:
            raise osx.OSFailure("board/config.json devloop.affected_tests_seconds must be a whole number "
                                "of seconds >= 1, not %r" % (affected_s,))
        poll = self.values.get("poll_seconds")
        if type_ok(poll, "number") and not poll > 0:      # a wrong type is the generic check's
            raise osx.OSFailure("board/config.json devloop.poll_seconds must be a number of seconds "
                                "> 0, not %r" % (poll,))
        parallel = self.values.get("max_parallel")
        if type_ok(parallel, "int") and parallel < 1:
            raise osx.OSFailure("board/config.json devloop.max_parallel must be a whole number >= 1, "
                                "not %r" % (parallel,))
        most = self.values.get("notify_remind_max")
        if not (isinstance(most, int) and not isinstance(most, bool) and most >= 1):
            raise osx.OSFailure("board/config.json devloop.notify_remind_max must be a whole number "
                                ">= 1, not %r" % (most,))
        prices = self.values.get("prices")
        if prices is not None:
            if not isinstance(prices, dict):
                raise osx.OSFailure("board/config.json devloop.prices must be null or an object of "
                                    "model name -> prices, not %r" % (prices,))
            for model, entry in prices.items():
                if not isinstance(entry, dict):
                    raise osx.OSFailure("board/config.json devloop.prices[%r] must be an object with "
                                        "input, cached_input and output, not %r" % (model, entry))
                for key in ("input", "cached_input", "output"):
                    price = entry.get(key)
                    if key not in entry or isinstance(price, bool) or not isinstance(price, (int, float)) \
                            or not price >= 0:
                        raise osx.OSFailure("board/config.json devloop.prices[%r].%s must be a number "
                                            ">= 0 (US dollars per million tokens), not %r"
                                            % (model, key, entry.get(key)))
        nrv = self.values.get("no_reverify_paths")
        if not (isinstance(nrv, list) and all(isinstance(p, str) and p for p in nrv)):
            raise osx.OSFailure("board/config.json devloop.no_reverify_paths must be a list of "
                                "non-empty path strings ([] turns it off), not %r" % (nrv,))
        self.values["no_reverify_paths"] = list(nrv)
        every = self.values.get("host_sample_seconds")
        if every is not None and (isinstance(every, bool) or not isinstance(every, int) or every < 1):
            raise osx.OSFailure("board/config.json devloop.host_sample_seconds must be null or a whole "
                                "number >= 1, not %r" % (every,))
        gib = self.values.get("min_free_memory_gib")
        if gib is not None and (isinstance(gib, bool) or not isinstance(gib, (int, float)) or not gib > 0):
            raise osx.OSFailure("board/config.json devloop.min_free_memory_gib must be null or a number "
                                "> 0 (GiB), not %r" % (gib,))
        load = self.values.get("max_load_per_cpu")
        if load is not None and (isinstance(load, bool) or not isinstance(load, (int, float)) or not load > 0):
            raise osx.OSFailure("board/config.json devloop.max_load_per_cpu must be null or a number "
                                "> 0 (load1 per cpu), not %r" % (load,))
        slot_wait = self.values.get("slot_wait_seconds")
        if slot_wait is not None and (isinstance(slot_wait, bool) or not isinstance(slot_wait, int)
                                      or slot_wait < 1):
            raise osx.OSFailure("board/config.json devloop.slot_wait_seconds must be null or a whole "
                                "number of seconds >= 1, not %r" % (slot_wait,))
        exclusive = self.values.get("regression_exclusive")
        if not isinstance(exclusive, bool):
            raise osx.OSFailure("board/config.json devloop.regression_exclusive must be true or false, "
                                "not %r" % (exclusive,))
        if exclusive and slots is None:
            raise osx.OSFailure("board/config.json devloop.regression_exclusive is true but "
                                "devloop.machine_slots is not set: exclusivity is counted in slots, "
                                "so it needs a slot count")
        retry = self.values.get("quota_retry_seconds")
        if isinstance(retry, bool) or not isinstance(retry, int) or retry < 1:
            raise osx.OSFailure("board/config.json devloop.quota_retry_seconds must be a whole number "
                                ">= 1, not %r" % (retry,))
        names = sorted(ROLES)
        roles = self.values.get("delegate_reading")
        if not (isinstance(roles, list) and all(isinstance(r, str) and r in names for r in roles)):
            raise osx.OSFailure("board/config.json devloop.delegate_reading must be a list of role names "
                                "(%s), not %r" % (", ".join(names), roles))
        model = self.values.get("delegate_model")
        if not (model is None or (isinstance(model, str) and model)):
            raise osx.OSFailure("board/config.json devloop.delegate_model must be null or a model name (a "
                                "non-empty string), not %r" % (model,))
        for key in ("large_read_bytes", "bash_max_output"):
            value = self.values.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise osx.OSFailure("board/config.json devloop.%s must be null or a whole number >= 0 "
                                    "(0 = off), not %r" % (key, value))
        limits = self.values.get("prompt_limits")
        if not (isinstance(limits, dict) and all(
                isinstance(k, str) and k and (v is None or (isinstance(v, int) and not isinstance(v, bool) and v >= 1))
                for k, v in limits.items())):
            raise osx.OSFailure("board/config.json devloop.prompt_limits must be an object of command name (an "
                                "account id, a program or a CLI) -> the largest prompt it takes in bytes (a whole "
                                "number >= 1) or null (no limit), not %r" % (limits,))
        most = self.values.get("prompt_max_bytes")
        if most is not None and (isinstance(most, bool) or not isinstance(most, int) or most < 1):
            raise osx.OSFailure("board/config.json devloop.prompt_max_bytes must be null (off) or a whole number "
                                ">= 1 (bytes), not %r" % (most,))
        tiers = self.values.get("model_tiers")
        if not (isinstance(tiers, list) and tiers and all(isinstance(m, str) and m for m in tiers)
                and len(set(tiers)) == len(tiers)):
            raise osx.OSFailure("board/config.json devloop.model_tiers must be a non-empty list of distinct "
                                "model names, highest first, not %r" % (tiers,))
        revise_effort = self.values.get("revise_effort")
        if revise_effort is not None and revise_effort not in agents_mod.EFFORTS:
            raise osx.OSFailure("board/config.json devloop.revise_effort must be null or one of %s, not %r"
                                % (", ".join(agents_mod.EFFORTS), revise_effort))
        efforts = self.values.get("agy_efforts")
        if not (isinstance(efforts, dict) and all(isinstance(k, str) and k and v in agents_mod.EFFORTS
                                                  for k, v in efforts.items())):
            raise osx.OSFailure("board/config.json devloop.agy_efforts must be an object of agy model -> "
                                "the highest effort it offers (low, medium, high, xhigh, max), not %r"
                                % (efforts,))
        shim = self.values.get("agy_chrome_shim")
        if shim is not None and not (isinstance(shim, str) and os.path.isabs(shim)):
            raise osx.OSFailure("board/config.json devloop.agy_chrome_shim must be null or the absolute "
                                "path of the Chrome program to wrap, not %r" % (shim,))
        phase = self.values.get("phase")
        if phase not in phase_mod.PHASES:
            raise osx.OSFailure('board/config.json devloop.phase must be "explore", "iterate" or "stable", '
                                'not %r' % (phase,))
        box = self.values.get("sandbox")
        if box not in ("off", "auto", "bwrap", "sandbox-exec") and box is not None:
            raise osx.OSFailure('board/config.json devloop.sandbox must be null, "off", "auto", "bwrap" '
                                'or "sandbox-exec", not %r' % (box,))
        writable = self.values.get("sandbox_writable")
        if not (isinstance(writable, list) and all(
                isinstance(p, str) and (os.path.isabs(p) or p.startswith("~/")) for p in writable)):
            raise osx.OSFailure("board/config.json devloop.sandbox_writable must be a list of absolute "
                                "paths or paths starting with ~/, not %r" % (writable,))
        # Every key the checks above do not word more precisely: its KEYS type (#42).
        for key, kind, _ in KEYS:
            value = self.values.get(key)
            if key in REQUIRED and value is None:
                continue
            if not type_ok(value, kind):
                raise osx.OSFailure("board/config.json devloop.%s must be %s%s, not %r" % (
                    key, "null or " if kind.endswith("?") else "", KIND_WORDS[kind.rstrip("?")], value))
        hb = raw.get("hard_block") or {}
        self.hard_paths = list(hb.get("paths") or [])
        self.hard_patterns = list(hb.get("patterns") or [])

    def __getattr__(self, key):
        values = self.__dict__.get("values", {})
        if key in values:
            return values[key]
        raise AttributeError(key)

    @property
    def pool_path(self):
        path = self.values.get("pool") or os.path.join(self.home, "pools", self.name)
        return path if os.path.isabs(path) else os.path.join(self.home, path)

    @property
    def memory_dir(self):
        """The folder holding memory/role, memory/model and project.md, as an absolute path."""
        path = self.values.get("memory")
        if path is None or getattr(self, "_memory_legacy", False):
            return os.path.join(self.root, *LOCAL_MEMORY)
        return self._memory_setting()

    def _memory_setting(self):
        path = self.values.get("memory")
        return os.path.normpath(path if os.path.isabs(path) else os.path.join(self.root, path))

    @property
    def legacy_memory_dir(self):
        """The legacy devloop.memory folder inside the checkout (_check_memory_folder), else None:
        the migration into the local repository takes its files first (memory.old_places). The
        checkout's root itself is never one (its project.md is not memory)."""
        if not getattr(self, "_memory_legacy", False):
            return None
        folder = self._memory_setting()
        return None if os.path.realpath(folder) == os.path.realpath(self.root) else folder

    def _check_memory_folder(self, value):
        """D-109: live memory is never committed into the project's own branch, so a devloop.memory
        folder inside the project root must be a git repository of its own (or the default)."""
        folder, root = os.path.realpath(self.memory_dir), os.path.realpath(self.root)
        inside = folder == root or folder.startswith(root.rstrip(os.sep) + os.sep)
        if (not inside or folder == os.path.realpath(os.path.join(self.root, *LOCAL_MEMORY))
                or (folder != root and os.path.exists(os.path.join(folder, ".git")))):
            return
        # A legacy setting (memory committed in the project's own checkout, e.g. "memory") is not
        # refused, so a project keeps running after updating KeepDAG: its memory moves to the
        # default local repository (which takes <root>/memory/'s files once) and one warning says so.
        self._memory_legacy = True
        sys.stderr.write(
            "devloop: board/config.json devloop.memory %r is a folder inside the project checkout that is "
            "not a git repository of its own; live memory now lives in the local repository %s/ (D-109), "
            "which took that folder's files once and leaves them in place. Remove devloop.memory to "
            "silence this.\n" % (value, "/".join(LOCAL_MEMORY)))

    @property
    def worktree_root(self):
        path = self.values.get("worktrees") or os.path.join(
            os.path.dirname(self.root.rstrip(os.sep)), self.name + "-devloop")
        return path if os.path.isabs(path) else os.path.join(self.root, path)

    def runs_dir(self, *parts):
        return osx.makedirs(os.path.join(self.worktree_root, "runs", *parts))

    def subagent_model(self, model):
        """The model a run on `model` hands its bulk work to (#181): devloop.delegate_model when set,
        else the one below `model` on devloop.model_tiers (the lowest stays itself); None for a model
        off the ladder (a wrapper's tier name such as "large"): devloop names no model then."""
        if self.values["delegate_model"] is not None:
            return self.values["delegate_model"]
        tiers = self.values["model_tiers"]
        if model not in tiers:
            return None
        return tiers[min(tiers.index(model) + 1, len(tiers) - 1)]

    def _role_settings(self, given):
        """devloop.roles over ROLE_SETTINGS (D-116), refused when malformed: an object of role ->
        {"effort": low ... max, "model": a model name or null (worker_simple / verifier_simple only)}."""
        out = {role: dict(v) for role, v in ROLE_SETTINGS.items()}
        if given is None:
            return out
        where = "board/config.json devloop.roles"
        if not isinstance(given, dict):
            raise osx.OSFailure("%s must be an object of role -> {\"effort\": ...}, not %s"
                                % (where, json.dumps(given)))
        for role, settings in given.items():
            if role not in ROLES:
                raise osx.OSFailure("%s has the unknown role %s; roles are %s"
                                    % (where, json.dumps(role), ", ".join(ROLES)))
            keys = ("effort", "model") if role in SIMPLE_CHAINS.values() else ("effort",)
            if not isinstance(settings, dict):
                raise osx.OSFailure("%s.%s must be an object with %s, not %s"
                                    % (where, role, " and ".join('"%s"' % k for k in keys), json.dumps(settings)))
            for key, value in settings.items():
                if key not in keys:
                    raise osx.OSFailure(
                        "%s.%s has the unknown key %s; it takes %s (a role that needs another model or "
                        "commands gets its own chain in devloop.agents.%s)"
                        % (where, role, json.dumps(key), " and ".join('"%s"' % k for k in keys), role))
                if key == "effort" and value not in agents_mod.EFFORTS:
                    raise osx.OSFailure("%s.%s.effort must be one of %s, not %s"
                                        % (where, role, ", ".join(agents_mod.EFFORTS), json.dumps(value)))
                if key == "model" and not (value is None or (isinstance(value, str) and value)):
                    raise osx.OSFailure("%s.%s.model must be null or a model name (a non-empty string), "
                                        "not %s" % (where, role, json.dumps(value)))
            out[role].update(settings)
        return out

    def chain_source(self, role):
        """(key, settings role): the devloop.agents key whose chain `role` runs - the role itself when
        given there (its override, D-116), the full role for a simple role given as [] or null when
        that role is given, else "default" (the shared chain) - and the role whose devloop.roles
        settings shape the shared chain (None for an own chain)."""
        agents = self.values["agents"]
        name = role
        if role in SIMPLE_CHAINS.values() and role in agents and not agents[role]:
            name = next(full for full, simple in SIMPLE_CHAINS.items() if simple == role)
        if (name in agents and name != "default") or name not in ROLES:
            return name, None           # (a name that is no role keeps its own key, refused there)
        return "default", name

    def agent_entries(self, role):
        """A role's chain as a list of entries, each a list of commands: a command entry is a
        one-command list, a tier {"rotate": [command, ...]} is its members in configured order, and
        an accounts entry {"accounts": [pattern, ...], "model": ..., "effort": ...} becomes one entry
        per priority level of the registry's matching accounts (#189), read at every call. A role
        without a chain of its own runs the shared chain devloop.agents.default with its
        devloop.roles settings (shared_entry, D-116)."""
        name, settings_role = self.chain_source(role)
        value = self.values["agents"].get(name)
        where = "board/config.json devloop.agents.%s" % name
        shared = None
        if settings_role is not None:
            settings = self.values["roles"][settings_role]
            shared = (settings["effort"], settings.get("model"))

        def command(c):
            return isinstance(c, list) and bool(c) and all(isinstance(x, str) for x in c)

        if isinstance(value, dict) and "accounts" in value:
            self._check_accounts_entry(where, value)
            return self._expand(name, role, [value], where, single=True, shared=shared)
        if not (isinstance(value, list) and value):
            raise osx.OSFailure("%s must be a command (a list of strings) or a chain (a list of commands "
                                "and {\"rotate\": [command, ...]} tiers), not %s" % (where, json.dumps(value)))
        if command(value):
            _check_model(where, value)
            return [[shared_command(value, role, shared)]]
        for i, entry in enumerate(value):
            if isinstance(entry, dict) and "accounts" in entry:
                self._check_accounts_entry("%s[%d]" % (where, i), entry)
                continue
            if not (command(entry) or (isinstance(entry, dict) and list(entry) == ["rotate"])):
                raise osx.OSFailure("%s[%d] must be a command (a list of strings) or a tier {\"rotate\": "
                                    "[command, ...]}, not %s" % (where, i, json.dumps(entry)))
            if command(entry):
                continue
            members = entry["rotate"]
            if not (isinstance(members, list) and members):
                raise osx.OSFailure("%s[%d].rotate must be a non-empty list of commands, not %s"
                                    % (where, i, json.dumps(members)))
            for j, m in enumerate(members):
                if not command(m):
                    raise osx.OSFailure("%s[%d].rotate[%d] must be a command (a list of strings), not %s"
                                        % (where, i, j, json.dumps(m)))
            keys = [cooldown.key(m) for m in members]
            for k in range(len(keys)):
                for j in range(k):
                    if keys[j] == keys[k]:
                        raise osx.OSFailure("%s[%d].rotate[%d] and rotate[%d] share the cooldown key %s "
                                            "(one quota record skips both); give each member its own "
                                            "program name or --model" % (where, i, j, k, json.dumps(keys[k])))
        for i, entry in enumerate(value):     # D-113, after every shape check
            if command(entry):
                _check_model("%s[%d]" % (where, i), entry)
            elif "rotate" in entry and "accounts" not in entry:
                for j, m in enumerate(entry["rotate"]):
                    _check_model("%s[%d].rotate[%d]" % (where, i, j), m)
        return self._expand(name, role, value, where, shared=shared)

    def _check_accounts_entry(self, where, entry):
        """Refuse a malformed accounts entry (keys, accounts, model, effort, in that order)."""
        for key in entry:
            if key not in ("accounts", "model", "effort"):
                raise osx.OSFailure("%s has the unknown key %s; an accounts entry takes \"accounts\", "
                                    "\"model\" and \"effort\"" % (where, json.dumps(key)))
        pats = entry["accounts"]
        if not (isinstance(pats, list) and pats and all(isinstance(p, str) and p for p in pats)):
            raise osx.OSFailure("%s.accounts must be a non-empty list of account patterns such as "
                                "\"claude/*\", not %s" % (where, json.dumps(pats)))
        model = entry.get("model")
        if not (model is None or (isinstance(model, str) and model) or (
                isinstance(model, dict) and all(_model_key(k) and isinstance(v, str) and v
                                                for k, v in model.items()))):
            raise osx.OSFailure("%s.model must be null, a model name or an object of account id or CLI "
                                "name -> model name, not %s" % (where, json.dumps(model)))
        effort = entry.get("effort")
        if not (effort is None or effort in agents_mod.EFFORTS):
            raise osx.OSFailure("%s.effort must be null or one of low, medium, high, xhigh, max, not %s"
                                % (where, json.dumps(effort)))

    def _expand(self, name, role, value, where, single=False, shared=None):
        """The checked chain `value` as entries, each accounts entry replaced in place by one entry
        per priority level of the accounts it selects; refuses a chain left with no command, and an
        account the entry gives no model (D-113). `shared` (effort, claude model or None) shapes
        the shared chain for `role` (D-116): every command and accounts entry runs at that effort,
        and the claude ones on that model when one is given."""
        out, patterns, registry = [], [], None
        for i, e in enumerate(value):
            if isinstance(e, dict) and "rotate" in e and "accounts" not in e:
                out.append([shared_command(m, role, shared) for m in e["rotate"]])
                continue
            if not isinstance(e, dict):
                out.append([shared_command(e, role, shared)])
                continue
            patterns.extend(e["accounts"])
            if registry is None:
                registry = accounts.registry_dir(self)
            model, effort = e.get("model"), e.get("effort")
            if shared is not None:
                effort = shared[0]
            levels = {}
            for a in accounts.select(registry, e["accounts"]):
                if shared is not None and shared[1] and a["cli"] == "claude":
                    m = shared[1]
                elif isinstance(model, dict):
                    m = model.get(a["id"]) or model.get(a["cli"]) or a["model"]
                else:
                    m = model or a["model"]
                if not m:
                    at = where if single else "%s[%d]" % (where, i)
                    raise osx.OSFailure(
                        "%s: the accounts entry gives the account %s no model; every agent command must "
                        "name its model (D-113): give the entry \"model\": \"<name>\" or {\"%s\": "
                        "\"<name>\"}, or set \"model\" in that account's registry file"
                        % (at, a["id"], a["cli"]))
                levels.setdefault(a["priority"], []).append(accounts.account_command(
                    self.home, a, role in READ_ONLY_ROLES, m, effort,
                    self.values["agy_efforts"], self.values["agy_chrome_shim"]))
            out.extend(levels[p] for p in sorted(levels))
        if not out:
            raise osx.OSFailure("board/config.json devloop.agents.%s selects no command: no enabled account "
                                "in %s matches %s" % (name, registry, json.dumps(patterns)))
        return out

    def agent_chain(self, role):
        """Every command of a role's chain (agent_entries flattened), in configured order. A role
        may be configured as one command (a list of strings) or a chain of commands and
        {"rotate": [command, ...]} tiers."""
        return [c for entry in self.agent_entries(role) for c in entry]

    def agent(self, role):
        """The first command of a role (its model names the role's model memory)."""
        return self.agent_chain(role)[0]

    @property
    def base_test_ids(self):
        ids = self.values.get("base_tests")
        if ids is None:
            ids = ((self.raw.get("tests") or {}).get("unittest") or {}).get("base") or []
        return [str(i) for i in ids]

    def require_release(self):
        cmd = self.values.get("release")
        if not cmd or not isinstance(cmd, str):
            raise osx.OSFailure(
                "board/config.json devloop.release is missing: every project must have a release "
                "script; the controller only calls it (e.g. \"sh scripts/release.sh\")")
        return cmd

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k not in PARENT_SESSION}
        env.update(KEEPDAG_HOME=self.home, KEEPDAG_ROOT=self.root, PYTHONDONTWRITEBYTECODE="1",
                   KEEPDAG_REPORTS_DIR=os.path.join(self.worktree_root, "reports"),
                   KEEPDAG_COOLDOWN_FILE=cooldown.path(), KEEPDAG_MACHINE_DIR=machine.folder(),
                   KEEPDAG_ACCOUNTS_DIR=accounts.registry_dir(self))
        env.update({k: str(v) for k, v in extra.items() if v is not None})
        return env


# When devloop is started from inside a Claude Code session, these name that session. An agent
# that inherits them reports under the parent's session id and may post into its transcript;
# each agent must be its own session.
PARENT_SESSION = ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_REMOTE_SESSION_ID", "CLAUDE_CODE_REMOTE_SDK_URL",
                  "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_SYNC_SESSION_REFS",
                  "CLAUDE_CODE_POST_FOR_SESSION_INGRESS_V2", "CLAUDE_CODE_MESSAGING_SOCKET",
                  "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_PID")


def shared_command(argv, role, shared):
    """`argv` of a chain as `role` runs it: as written for a role's own chain (`shared` None); on the
    shared chain (D-116), with `shared` = (effort, claude model or None), a command of the built-in
    claude shape (claude()) is built again with the role's tools, effort and model, and any other
    command gets the effort (agents.with_effort) and, when it is a claude command, the model."""
    argv = list(argv)
    if shared is None:
        return argv
    effort, model = shared
    own = agents_mod.model_of(argv)
    was = agents_mod.effort_of(argv)
    if own is not None and was is not None and argv in (claude(own, was), claude(own, was, edit=False)):
        return claude(model or own, effort, edit=role not in READ_ONLY_ROLES)
    argv = agents_mod.with_effort(argv, effort)
    if model and os.path.basename(argv[0]) == "claude":
        argv[argv.index("--model") + 1] = model
    return argv


def _check_model(where, argv):
    """Refuse a configured command that names no model: every agent command, a project wrapper
    script too, must carry `--model <name>` (D-113)."""
    if agents_mod.model_of(argv) is None:
        raise osx.OSFailure(
            "%s: the command %s names no model; every agent command must name its model (D-113): "
            "add \"--model\", \"<name>\" to it (a wrapper script passes it on)" % (where, json.dumps(argv)))


def _model_key(k):
    """Whether k names a CLI or an account id '<cli>/<name>' (a model object's key)."""
    cli, _, rest = k.partition("/")
    return cli in accounts.CLIS and (not _ or bool(rest))


def alias_value(loop, old_key, new_key):
    """D-145: the value devloop.<new_key> takes from its old name devloop.<old_key> in the devloop
    object `loop`: None when the old key is absent, or the new one is set too, to the same value;
    the old key's value when the new one is absent. Raises OSFailure when the old key has the wrong
    type, or both are set with different values."""
    if old_key not in loop:
        return None
    kind = dict((k, t) for k, t, _ in KEYS)[new_key]
    old = loop[old_key]
    if not type_ok(old, kind):
        raise osx.OSFailure("board/config.json devloop.%s (the old name of devloop.%s) must be %s, not %r"
                            % (old_key, new_key, KIND_WORDS[kind.rstrip("?")], old))
    if new_key in loop:
        if loop[new_key] != old:
            raise osx.OSFailure("board/config.json sets devloop.%s to %s and its old name devloop.%s to %s: "
                                "keep only devloop.%s" % (new_key, json.dumps(loop[new_key]), old_key,
                                                         json.dumps(old), new_key))
        return None
    return old


def aggressive_parallel_now(cfg):
    """#66, D-145: devloop.aggressive_parallel as <cfg.root>/board/config.json has it now (its old
    name devloop.groups_in_parallel when only that is set), so a switch takes effect at the
    controller's next scheduling pass without a restart (the board and actl doctor show the same):
    the value when it is true or false, the default (false: sequential) when the file sets neither,
    and the value `cfg` was built with when the file cannot be read, a value is anything else or the
    two names disagree (Config refuses that at the next start)."""
    values = getattr(cfg, "values", None) or {}
    fallback = values.get("aggressive_parallel", DEFAULTS["aggressive_parallel"])
    root = getattr(cfg, "root", None)
    if not root:
        return fallback
    try:
        raw = osx.read_json(os.path.join(root, "board", "config.json"), None)
    except osx.OSFailure:
        return fallback
    loop = raw.get("devloop") if isinstance(raw, dict) else None
    if not isinstance(loop, dict):
        return fallback
    try:
        old = alias_value(loop, "groups_in_parallel", "aggressive_parallel")
    except osx.OSFailure:
        return fallback
    value = old if old is not None else loop.get("aggressive_parallel", DEFAULTS["aggressive_parallel"])
    return value if isinstance(value, bool) else fallback


def project_root():
    """KEEPDAG_ROOT, else the main repository of the current directory."""
    env = os.environ.get("KEEPDAG_ROOT")
    if env:
        return os.path.abspath(env)
    try:
        return Git(os.getcwd()).common_root()
    except osx.OSFailure:
        raise osx.OSFailure("not inside a git repository and KEEPDAG_ROOT is not set")


def pool_for(cfg):
    from .pool import Pool
    notify = cfg.values.get("notify")
    return Pool(cfg.pool_path, branch=cfg.pool_branch, remote=cfg.pool_remote, root=os.path.realpath(cfg.root),
                notify=(notify, cfg.root, os.path.join(cfg.worktree_root, "runs", "notify.log"))
                if notify else None)
