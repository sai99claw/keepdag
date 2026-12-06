#!/usr/bin/env python3
"""A project's `board/config.json`: version, schema, migrations (D-071 §2, row 2; #160).

    project_config.py check   [<root>]   # rc 0 / 2 — bin/actl runs it before every command
    project_config.py doctor  [<root>]   # one row per finding; rc 1 when any row is an error
    project_config.py migrate [<root>]   # MIGRATIONS up to CURRENT_VERSION; rc 0 / 2; idempotent
    project_config.py init    [<root>] [--print-agents]   # write a version-2 file of defaults; rc 2 when one exists
    project_config.py init    [<root>] --interactive|--yes   # the wizard (scripts/init_wizard.py) / never it

<root> defaults to `$KEEPDAG_ROOT` (bin/actl exports it); with neither, rc 2.

## Compatibility (the T lesson, in one place)
A file without `config_version` is version 1. Lower than A's → rc 2 and `actl migrate`; higher
than A's → rc 2 and "pull A" (main's ruling: A behind ⇒ refuse). A known key with the wrong type
→ rc 2 naming key, expected type, got value. An unknown top-level key → silent in `check` (it runs
before every command; T keeps legacy keys through §7, #185), a warning row in `actl doctor` and
`actl migrate`, never rc. A missing key → the reader's default, silent.

`actl version / doctor / migrate / init` skip `check` (bin/actl) — otherwise a stale project could
never be migrated.

## Schema
`SCHEMA` types the keys that exist at base (design §2 rows marked *existing*) plus the keys the
scripts read today but the design table does not list (`verifier`, `gate`, `guard_main_paths`) —
calling a key A reads "possibly retired" would be a wrong next step. `tests` and `board.key_file` are typed now so rows 3a / 3b / 5 add data, not
schema. A nested key is typed only when its row is here; nested unknown keys are not warned.
The `devloop.*` rows are not written here: they come from devloop/core/config.py `KEYS`, the one
list of devloop keys, types and defaults (#42).
"""

import json
import os
import shlex
import sys
import types

CURRENT_VERSION = 2
CONFIG_REL = os.path.join("board", "config.json")
KEEPDAG_HOME = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
NO_DEFAULT = object()

# devloop.* keys, types and defaults have one source: devloop/core/config.py KEYS (#42). A required
# key (devloop.release) has no default here.
if os.path.join(KEEPDAG_HOME, "devloop") not in sys.path:
    sys.path.insert(0, os.path.join(KEEPDAG_HOME, "devloop"))
from core import config as devloop_config  # noqa: E402

DEVLOOP_ROWS = [("devloop." + key, kind, NO_DEFAULT if key in devloop_config.REQUIRED else default)
                for key, kind, default in devloop_config.KEYS]
# D-145: an old key name is typed like the key it names (devloop/core/config.py KEY_ALIASES).
DEVLOOP_ROWS += [("devloop." + old, dict((k, t) for k, t, _ in devloop_config.KEYS)[new], NO_DEFAULT)
                 for old, new in sorted(devloop_config.KEY_ALIASES.items())]
type_ok = devloop_config.type_ok

# (dotted key, type, default). Types: int (not bool), number (int or float, not bool), bool, string,
# list, object; a trailing ? also allows null.
SCHEMA = [
    ("config_version", "int", NO_DEFAULT),
    ("main_branch", "string", "main"),
    ("tickets_dir", "string", "tickets"),
    ("events_file", "string", "board/events.jsonl"),
    ("answers_file", "string", "board/answers.jsonl"),
    ("reports_dir", "string", "reports"),
    ("worktree_dir", "string", NO_DEFAULT),        # ../<repo>-wt, computed by the readers
    ("port", "int", 18905),
    ("health_urls", "object", NO_DEFAULT),
    ("model_tiers", "list", NO_DEFAULT),
    ("effort", "object", NO_DEFAULT),
    ("worker", "object", NO_DEFAULT),
    ("worker.command", "string", NO_DEFAULT),
    ("worker.timeout_seconds", "int", NO_DEFAULT),
    ("opener", "object", NO_DEFAULT),
    ("opener.command", "string", NO_DEFAULT),
    ("opener.timeout_seconds", "int", NO_DEFAULT),
    ("reviewer", "object", NO_DEFAULT),
    ("reviewer.command", "string", NO_DEFAULT),
    ("reviewer.timeout_seconds", "int", NO_DEFAULT),
    ("verifier", "object", NO_DEFAULT),
    ("verifier.command", "string", NO_DEFAULT),
    ("lease_seconds", "object", NO_DEFAULT),
    ("lease_seconds.opener", "int", NO_DEFAULT),
    ("lease_seconds.verifier", "int", NO_DEFAULT),
    ("lease_seconds.land", "int", NO_DEFAULT),
    ("lease_seconds.worker", "int", NO_DEFAULT),
    ("flake_auto_single_runs", "int", NO_DEFAULT),
    ("flake_auto_group_runs", "int", NO_DEFAULT),
    ("environment_fail_fast_threshold", "int", NO_DEFAULT),
    ("verify_case", "object", NO_DEFAULT),
    ("verify_case.timeout_seconds", "int", NO_DEFAULT),
    ("batch_fix", "object", NO_DEFAULT),
    ("batch_fix.rounds", "int", NO_DEFAULT),        # optional batch override; absent = repair.max_rounds
    # The repair budget (#125, D-050 ②): repair rounds after the first red, and free mechanical
    # gate re-runs on rc 86. Absent = these defaults; readers go through `repair_setting`.
    ("repair", "object", NO_DEFAULT),
    ("repair.max_rounds", "int", 3),
    ("repair.env_rerun", "int", 1),
    ("devloop", "object", NO_DEFAULT),                 # dev loop v2 (devloop/, D-079 / D-080)
] + DEVLOOP_ROWS + [
    ("schedule", "object", NO_DEFAULT),            # scripts/schedule.py (#119); readers default 2 / 2
    ("schedule.max_workers", "int", NO_DEFAULT),
    ("schedule.reland_max", "int", NO_DEFAULT),
    ("apply", "object", NO_DEFAULT),
    ("apply.regen_cmd", "string", NO_DEFAULT),
    ("memory", "object", NO_DEFAULT),
    ("memory.applies_to", "list", NO_DEFAULT),
    ("memory.inbox_suffix", "string", NO_DEFAULT),
    ("rules", "object", NO_DEFAULT),
    ("rules.sections", "object", NO_DEFAULT),
    ("hard_block", "object", {"paths": [], "dirs": [], "patterns": []}),
    ("hard_block.paths", "list", NO_DEFAULT),
    ("hard_block.dirs", "list", NO_DEFAULT),
    ("hard_block.patterns", "list", NO_DEFAULT),
    ("board", "object", NO_DEFAULT),
    ("board.key_file", "string", NO_DEFAULT),
    ("board.trusted_user_header", "string", NO_DEFAULT),   # D-091 item 4 (#46)
    ("board.allowed_users", "list", NO_DEFAULT),
    ("board.public_url", "string", NO_DEFAULT),
    ("board.allowed_hosts", "list", NO_DEFAULT),
    ("tests", "object", {"adapter": "unittest"}),
    ("tests.adapter", "string?", NO_DEFAULT),
    ("tests.roots", "list", NO_DEFAULT),             # where the tests live, folders or globs (#50)
    ("tests.parallel", "int?", NO_DEFAULT),           # cap on the run-time process count (#169)
    ("tests.unittest", "object", NO_DEFAULT),
    ("tests.unittest.serial", "list", NO_DEFAULT),    # modules run one at a time after (#169)
    ("tests.helpers", "list", NO_DEFAULT),            # test helper paths or globs: signatures in the code map (#72)
    ("tests.guide", "string?", NO_DEFAULT),           # the project's test guide, in the verifier/worker prompts (#72)
    # read at base, not in the design table
    ("gate", "object", NO_DEFAULT),
    ("guard_main_paths", "list", NO_DEFAULT),
]
TOP_KEYS = {key for key, _, _ in SCHEMA if "." not in key}
# Keys doctor words itself (a row with the fix): no second, generic type row for them.
DOCTOR_WORDED = ("devloop.notify",)
ROLE_CARD_NOTE = ("project role cards now overlay $KEEPDAG_HOME/memory/role; "
                  "move docs/roles/<role>.md additions into memory/role/<role>.md")
# What the retired copy-into-the-project mechanism left behind (D-071 row 6, #166): migrate drops the
# hard_block row naming its script, doctor refuses its directory. Spelled in pieces so the retire
# grep (tests/test_retire_sync.py) keeps meaning "no code path assumes them".
RETIRED_DIR = os.path.join("scripts", "con" "trol")
RETIRED_SYNC = "sync-to-" "project.sh"


def repair_setting(conf, key):
    """`repair.<key>` of a loaded config (#125): an int >= 0, else the SCHEMA default.

    The one place the defaults live — `ticket.py repair_limit`, `auto-fix.sh` and `land.sh`
    read through here, so "absent" means the same number everywhere."""
    name = "repair." + key
    default = next(value for dotted, _, value in SCHEMA if dotted == name)
    node = conf.get("repair") if isinstance(conf, dict) else None
    value = node.get(key) if isinstance(node, dict) else None
    if type_ok(value, "int") and value >= 0:
        return value
    return default


class Refused(Exception):
    """rc 2 with one stderr line."""


def config_path(root):
    return os.path.join(root, CONFIG_REL)


def load(root):
    """(conf, raw text). Missing / not JSON / not an object → Refused."""
    path = config_path(root)
    try:
        with open(path, encoding="utf-8") as handle:
            raw = handle.read()
    except FileNotFoundError:
        raise Refused("%s: missing - run: actl init" % path)
    except OSError as err:
        raise Refused("%s: unreadable: %s" % (path, err))
    try:
        conf = json.loads(raw)
    except ValueError as err:
        raise Refused("%s: not valid JSON (%s)" % (path, err))
    if not isinstance(conf, dict):
        raise Refused("%s: top level is %s, expected an object" % (path, type(conf).__name__))
    return conf, raw


def version_of(conf):
    """The file's version; absent = 1. A value that is not an int >= 1 → Refused naming it."""
    if "config_version" not in conf:
        return 1
    value = conf["config_version"]
    if not type_ok(value, "int") or value < 1:
        # The value comes right after the key so "config_version <value>" reads as one phrase.
        raise Refused("config_version %s is not a valid version (expected an int >= 1)"
                      % json.dumps(value))
    return value


def version_problem(version):
    if version < CURRENT_VERSION:
        return ("config_version %d < %d - run: actl migrate" % (version, CURRENT_VERSION),
                "actl migrate")
    if version > CURRENT_VERSION:
        pull = "git -C %s pull" % KEEPDAG_HOME
        return ("project needs config_version %d, this A has %d - %s"
                % (version, CURRENT_VERSION, pull), pull)
    return None


def type_errors(conf, skip=()):
    out = []
    for key, kind, _ in SCHEMA:
        if key in skip:
            continue
        node, present = conf, True
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                present = False
                break
            node = node[part]
        if present and not type_ok(node, kind):
            out.append("board/config.json key '%s': expected %s, got %s"
                       % (key, kind, json.dumps(node, ensure_ascii=False)))
    return out


def unknown_keys(conf):
    return [key for key in conf if key not in TOP_KEYS]


# ---------------------------------------------------------------- check

def cmd_check(root):
    conf, _ = load(root)
    problem = version_problem(version_of(conf))
    if problem:
        raise Refused(problem[0])
    errors = type_errors(conf)
    for line in errors:
        sys.stderr.write("project_config: %s\n" % line)
    return 2 if errors else 0


# ---------------------------------------------------------------- doctor

def hook_commands(settings):
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    for groups in (hooks or {}).values() if isinstance(hooks, dict) else ():
        for group in groups if isinstance(groups, list) else ():
            inner = group.get("hooks") if isinstance(group, dict) else None
            for hook in inner if isinstance(inner, list) else ():
                if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                    yield hook["command"]


def first_path(command, root):
    """The first path-looking token of a hook command (has a '/'), `$CLAUDE_PROJECT_DIR`
    expanded to the project root; relative paths resolve against it. None when there is none."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    for token in tokens:
        token = token.replace("${CLAUDE_PROJECT_DIR}", root).replace("$CLAUDE_PROJECT_DIR", root)
        if "/" in token and not token.startswith("-"):
            token = os.path.expanduser(token)
            return token if os.path.isabs(token) else os.path.join(root, token)
    return None


def doctor_rows(root):
    """[(severity, text, fix or None)]."""
    rows = []
    try:
        conf, _ = load(root)
    except Refused as err:
        fix = "actl init" if not os.path.exists(config_path(root)) else None
        return [("error", str(err), fix)]
    try:
        problem = version_problem(version_of(conf))
    except Refused as err:
        problem = (str(err), None)
    if problem:
        rows.append(("error", problem[0], problem[1]))
    for line in type_errors(conf, skip=DOCTOR_WORDED):
        rows.append(("error", line, "edit board/config.json"))
    for key in unknown_keys(conf):
        rows.append(("warning", "board/config.json key '%s' unknown to this A - possibly retired"
                     % key, None))
    reports = conf.get("reports_dir") if isinstance(conf.get("reports_dir"), str) else "reports"
    inbox = os.path.join(root, reports, "inbox")
    if os.path.exists(os.path.join(inbox, "acked.jsonl")):
        rows.append(("error", "%s/inbox/acked.jsonl exists (pre-#143 acks, not read by A)"
                     % reports, "actl inbox migrate"))
    if os.path.exists(os.path.join(inbox, "index.jsonl")):
        rows.append(("warning", "%s/inbox/index.jsonl exists - legacy ledger, not read by A"
                     % reports, None))
    if os.path.isdir(os.path.join(root, RETIRED_DIR)):
        rows.append(("warning", "%s/ exists - retired, coexists with A until §7 step 5 "
                     "(D-071), delete it then" % RETIRED_DIR, None))
    loop = conf.get("devloop") if isinstance(conf.get("devloop"), dict) else {}
    if not loop.get("release"):
        rows.append(("error", "devloop.release missing - actl run refuses to start without the "
                     "project's release command", "edit board/config.json"))
    notify = loop.get("notify", None)
    if notify is not None and not (isinstance(notify, str) and notify):
        rows.append(("error", "devloop.notify must be null or a shell command (a non-empty "
                     "string), not %r" % (notify,), "edit board/config.json"))
    elif notify is None:
        rows.append(("warning", "devloop.notify is not set - decision and env pages reach you only "
                     "when someone reads actl tickets inbox or the board",
                     "set devloop.notify in board/config.json to a shell command (examples in "
                     "devloop/README.md)"))
    hard_block = conf.get("hard_block") if isinstance(conf.get("hard_block"), dict) else {}
    if hard_block.get("dirs"):
        rows.append(("warning", "hard_block.dirs is not read by devloop - a directory inside the "
                     "repository belongs in hard_block.paths (paths already match directory "
                     "prefixes); a directory outside the repository is not guarded by devloop: "
                     "keep agents away from it with the project's CLAUDE.md rules for agents "
                     "(section \"Rules for every agent\")", None))
    settings_path = os.path.join(root, ".claude", "settings.json")
    if os.path.exists(settings_path):
        try:
            with open(settings_path, encoding="utf-8") as handle:
                settings = json.load(handle)
        except (OSError, ValueError) as err:
            rows.append(("error", ".claude/settings.json unreadable (%s)" % err, None))
            settings = {}
        for command in hook_commands(settings):
            path = first_path(command, root)
            if path is not None and not os.path.exists(path):
                rows.append(("error", ".claude/settings.json hook names a missing file: %s"
                             % path,
                             "remove this hook entry from .claude/settings.json by hand "
                             "(actl has no hooks command; the only hook KeepDAG ships "
                             "is SessionStart -> sh %s/scripts/session-hook.sh)" % KEEPDAG_HOME))
    return rows


def cmd_doctor(root):
    return print_rows(doctor_rows(root))


def print_rows(rows):
    """Print doctor rows (`<severity>: <text>` plus `  -> fix: <fix>`); rc 1 when any is an error.
    devloop/doctor.py prints with this too, so the two forms cannot drift."""
    for severity, text, fix in rows:
        print("%s: %s%s" % (severity, text, "  -> fix: %s" % fix if fix else ""))
    if not rows:
        print("actl doctor: no findings")
    return 1 if any(row[0] == "error" for row in rows) else 0


# ---------------------------------------------------------------- migrate

def migrate_1_to_2(conf):
    """Version 1 (no `config_version`) → 2. Returns (new conf, change lines, warnings)."""
    changes, warnings = [], []
    out = {"config_version": 2}
    for key, value in conf.items():
        if key != "config_version":
            out[key] = value
    changes.append("set config_version 2")
    if "tests" not in out:
        out["tests"] = {"adapter": "unittest"}
        changes.append('add tests {"adapter": "unittest"}')
    rules = out.get("rules")
    if isinstance(rules, dict):
        gone = [key for key in ("roles_dir", "models_dir") if key in rules]
        if gone:
            out["rules"] = {key: value for key, value in rules.items() if key not in gone}
            for key in gone:
                changes.append("delete rules.%s - %s" % (key, ROLE_CARD_NOTE))
    block = out.get("hard_block")
    if isinstance(block, dict) and isinstance(block.get("paths"), list):
        keep = [path for path in block["paths"]
                if not (isinstance(path, str) and path.endswith(RETIRED_SYNC))]
        if keep != block["paths"]:
            for path in block["paths"]:
                if path not in keep:
                    changes.append("delete hard_block.paths entry %s" % path)
            out["hard_block"] = dict(block, paths=keep)
    for key in unknown_keys(out):
        warnings.append("warning: unknown top-level key '%s' kept (possibly retired)" % key)
    return out, changes, warnings


MIGRATIONS = {1: migrate_1_to_2}


def cmd_migrate(root):
    conf, raw = load(root)
    version = version_of(conf)
    if version > CURRENT_VERSION:
        raise Refused(version_problem(version)[0])
    seeded = None
    if version == CURRENT_VERSION:
        if seeded:
            print("migrate: %s" % seeded)
            print("actl migrate: config_version %d is current (1 change)" % version)
        else:
            print("actl migrate: nothing to do - config_version %d is current (0 changes)"
                  % version)
        return 0
    changes, warnings = ([seeded] if seeded else []), []
    while version < CURRENT_VERSION:
        conf, step, warn = MIGRATIONS[version](conf)
        changes.extend(step)
        warnings.extend(warn)
        version = conf["config_version"]
    text = json.dumps(conf, ensure_ascii=False, indent=2) + "\n"
    path = config_path(root)
    tmp = path + ".migrate.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)
    for line in changes:
        print("migrate: %s" % line)
    for line in warnings:
        print("migrate: %s" % line)
    print("actl migrate: %s -> config_version %d (%d changes)" % (path, version, len(changes)))
    return 0


# ---------------------------------------------------------------- init

def defaults():
    out = {"config_version": CURRENT_VERSION}
    for key, _, default in SCHEMA:
        if "." not in key and default is not NO_DEFAULT:
            out[key] = json.loads(json.dumps(default))
    return out


def starter_block(root, path):
    """(registry folder, devloop's starter devloop.agents or None) for the project at `root` (#219)."""
    accounts = devloop_config.accounts
    given = None
    if os.path.exists(path):
        loop = load(root)[0].get("devloop")
        given = loop.get("accounts_dir") if isinstance(loop, dict) else None
    registry = accounts.registry_dir(types.SimpleNamespace(accounts_dir=given))
    return registry, devloop_config.starter_agents(registry)


def init_conf(root, path):
    """(conf, registry, starter block or None): the config `actl init` writes for a new project,
    the defaults plus the starter devloop.agents and devloop.roles when the registry has an account.
    The interactive init starts from this same dict."""
    registry, block = starter_block(root, path)
    conf = defaults()
    if block is not None:
        conf["devloop"] = {"agents": block, "roles": json.loads(json.dumps(devloop_config.ROLE_SETTINGS))}
    return conf, registry, block


def write_config(path, conf, replace=False):
    """The one writer of a new or rewritten board/config.json (both inits): indented JSON and a
    newline. replace=False creates the file and refuses an existing one (open mode "x");
    replace=True swaps it in atomically (the interactive init after the user said yes)."""
    text = json.dumps(conf, ensure_ascii=False, indent=2) + "\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not replace:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(text)
        return
    tmp = path + ".init.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)


def cmd_init(root, print_agents=False, interactive=False):
    path = config_path(root)
    if print_agents:
        registry, block = starter_block(root, path)
        if block is None:
            raise Refused("no account in %s to build devloop.agents from: add one with actl accounts "
                          "add <cli> <name> --kind login|api_key" % registry)
        loop = load(root)[0].get("devloop") if os.path.exists(path) else None
        sys.stdout.write(json.dumps(block, indent=2) + "\n")
        if isinstance(loop, dict) and "agents" in loop:
            sys.stderr.write("board/config.json already has devloop.agents: paste the parts you want "
                             "(nothing was written)\n")
        else:
            sys.stderr.write("paste this block into board/config.json as devloop.agents (nothing was "
                             "written)\n")
        return 0
    if interactive:
        import init_wizard
        return init_wizard.run(root, sys.modules[__name__])
    if os.path.exists(path):
        raise Refused("%s exists - actl init writes a new project only; see actl doctor, or actl init "
                      "--print-agents for a starter devloop.agents block to paste" % path)
    conf, registry, block = init_conf(root, path)
    write_config(path, conf)
    print(path)
    if block is not None:
        print("devloop.agents: written as the shared chain devloop.agents.default, which every role runs "
              "(efforts and the simple tickets' model in devloop.roles), from the accounts in %s: %s (they "
              "run through KeepDAG's adapters in %s; do not copy another project's agent wrappers)"
              % (registry, ", ".join(block["default"][0]["accounts"]),
                 os.path.join(KEEPDAG_HOME, "devloop", "adapters")))
    else:
        print("devloop.agents: not written: no account in %s; add accounts with actl accounts add "
              "<cli> <name> --kind login|api_key, then run actl init --print-agents for a block to "
              "paste (agents run through KeepDAG's adapters; do not copy another project's "
              "agent wrappers)" % registry)
    return 0


def interactive_wanted(flag):
    """Whether `actl init` runs the wizard: --interactive yes, --yes no, else only when both stdin
    and stdout are terminals (an agent's or a test's piped or captured run keeps the old,
    non-interactive init)."""
    if flag == "--interactive":
        return True
    if flag == "--yes":
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


COMMANDS = {"check": cmd_check, "doctor": cmd_doctor, "migrate": cmd_migrate, "init": cmd_init}


USAGE = ("usage: project_config.py {check|doctor|migrate} [<root>] | init [<root>] "
         "[--print-agents|--interactive|--yes]\n")
INIT_FLAGS = ("--print-agents", "--interactive", "--yes")


def main(argv):
    rest = argv[1:]
    flags = [one for one in rest if one in INIT_FLAGS] if argv and argv[0] == "init" else []
    rest = [one for one in rest if one not in flags]
    if not argv or argv[0] not in COMMANDS or len(rest) > 1 or len(flags) > 1:
        sys.stderr.write(USAGE)
        return 2
    root = rest[0] if rest else os.environ.get("KEEPDAG_ROOT")
    if not root:
        sys.stderr.write("project_config: no project root - pass <root> or set KEEPDAG_ROOT\n")
        return 2
    try:
        if argv[0] == "init":
            flag = flags[0] if flags else None
            return cmd_init(os.path.abspath(root), flag == "--print-agents",
                            flag != "--print-agents" and interactive_wanted(flag))
        return COMMANDS[argv[0]](os.path.abspath(root))
    except Refused as err:
        sys.stderr.write("project_config: %s\n" % err)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
