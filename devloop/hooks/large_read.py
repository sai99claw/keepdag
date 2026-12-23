#!/usr/bin/env python3
"""PreToolUse hook devloop installs in a claude agent run's --settings (#71): keep whole large
files out of the agent's context.

    large_read.py --limit BYTES [--log PATH] [--delegate TEXT]

Reads the hook input (JSON) from stdin. A call is denied when it would put all of a regular file
larger than BYTES into the context:

- a `Read` with neither `offset` nor `limit` (nor `pages`) of such a file, unless it is an image or
  a PDF (MEDIA: the CLI does not read those as text);
- a `Bash` whose whole command is a bare `cat [flags] FILE...` (no pipe, redirection, `;`, `&`,
  substitution or glob; only cat's display flags) naming such a file.

A `Bash` that searches the whole machine or home folder (`grep -r`, `rg` or a `find` without
-maxdepth on `/`, `/Users`, `~`, `/Volumes`) is denied too, inside a subagent as well: it runs for
hours, and on macOS each protected folder it meets asks the user for permission.

Everything else is allowed silently (exit 0, no output), so is any call made inside a subagent
(the input has an `agent_id`: a helper reading for a fact is what the denial asks for), a path
that cannot be stat'ed, and any input this script cannot read: the hook never stands between an
agent and its work by mistake. A denial prints the PreToolUse decision on stdout
(hookSpecificOutput.permissionDecision "deny"; its reason is what the agent reads) and, with
--log, appends one JSON line {"at", "tool", "path", "bytes", "limit"} to PATH (a failed append is
ignored). --delegate is the run's DELEGATE_LINE, appended to the reason.

Standard library only; Python 3.8.
"""

import json
import os
import re
import shlex
import stat
import sys
import time

MEDIA = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".pdf")
CATS = ("cat", "/bin/cat", "/usr/bin/cat")
# cat's flags that only change how the file is shown: the whole file is still printed
CAT_FLAGS = set("AbeEnstTuv")
CAT_LONG = ("--number", "--number-nonblank", "--show-all", "--show-ends", "--show-tabs",
            "--show-nonprinting", "--squeeze-blank")
# any of these makes the command more than a bare cat (pipe, list, redirection, substitution, glob)
SHELL_META = set("|;&<>`$(){}*?[]\n\\!#")


def file_size(path, cwd):
    """The size of the regular file `path` (relative = against `cwd`), or None when it is not one
    or cannot be stat'ed."""
    if not isinstance(path, str) or not path:
        return None
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(cwd or os.getcwd(), path)
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_size if stat.S_ISREG(st.st_mode) else None


def read_target(tool_input):
    """The file a whole-file Read would load, else None (a ranged or paged read, or a media file)."""
    if not isinstance(tool_input, dict):
        return None
    if any(tool_input.get(k) is not None for k in ("offset", "limit", "pages")):
        return None
    path = tool_input.get("file_path")
    if not isinstance(path, str) or path.lower().endswith(MEDIA):
        return None
    return path


def cat_targets(command):
    """The files a bare `cat [display flags] FILE...` command prints whole, else [] (anything that
    is not exactly that: a pipe, redirection, other program, unknown flag, ...)."""
    if not isinstance(command, str) or any(c in SHELL_META for c in command):
        return []
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    if len(words) < 2 or words[0] not in CATS:
        return []
    files, options = [], True
    for w in words[1:]:
        if options and w == "--":
            options = False
        elif options and w.startswith("--"):
            if w not in CAT_LONG:
                return []
        elif options and w.startswith("-") and w != "-":
            if not set(w[1:]) <= CAT_FLAGS:
                return []
        elif w == "-":
            return []
        else:
            files.append(w)
    return files


def machine_search(command):
    """The folder a recursive search in `command` starts from when that is the home folder, one above
    it or /Volumes; else None."""
    if not isinstance(command, str):
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace, lexer.commenters, lexer.whitespace_split = " \t\r", "", True
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    home, words = os.path.expanduser("~"), []
    for token in tokens + [";"]:
        if not set(token) <= set("();<>|&\n"):
            words.append(token)
            continue
        for place in _search_places(words):
            path = os.path.normpath(re.sub(r"^(~|\$HOME|\$\{HOME\})(?=/|$)", lambda m: home, place))
            if path == "/Volumes" or (path.startswith("/") and (home + "/").startswith(path.rstrip("/") + "/")):
                return path
        words = []
    return None


def _search_places(words):
    """The folders the recursive search `words` (one simple command) names, [] when it is none."""
    while words and (words[0] in ("time", "nice", "sudo", "timeout", "command") or "=" in words[0]
                     or words[0].isdigit()):
        words = words[1:]
    program, args = os.path.basename(words[0]) if words else "", words[1:]
    if program == "find":
        first = next((i for i, w in enumerate(args) if w.startswith("-") and w not in ("-L", "-H", "-P", "-x")), len(args))
        return [] if "-maxdepth" in args else args[:first]
    flags = [w for w in args if w.startswith("-")]
    if program in ("grep", "egrep", "fgrep", "ggrep"):
        if not any(w in ("--recursive", "--dereference-recursive") or re.match(r"-[A-Za-z]*[rR]", w) for w in flags):
            return []
    elif program != "rg":
        return []
    named = [w for w in args if not w.startswith("-")]
    return named if any(re.match(r"-[A-Za-z]*[ef]$|--(regexp|file)", w) for w in flags) else named[1:]


SEARCH_REASON = ("Blocked: this searches everything under %s, which takes hours and keeps running after you. "
                 "Search the project folder, or name the folder you mean.")


def reason(tool, path, size, limit, delegate):
    """The denial text the agent reads."""
    what = "this cat would print" if tool == "Bash" else "this Read would load"
    text = ("Blocked: %s all of %s (%d bytes), and this run keeps files over %d bytes out of your "
            "context, where every later turn would carry them. Find the lines you need with "
            "`grep -n PATTERN %s` and Read only that range (offset and limit) or print it with "
            "`sed -n 'A,Bp'`." % (what, path, size, limit, path))
    if delegate:
        text += " Or ask a helper subagent for the fact. " + delegate.strip()
    return text


def decide(data, limit):
    """(tool, path, size) of the first file the call would load whole and that is over `limit`
    bytes, or None when the call may go on."""
    if not isinstance(data, dict) or not limit or data.get("agent_id"):
        return None
    tool, tool_input, cwd = data.get("tool_name"), data.get("tool_input"), data.get("cwd")
    if tool == "Read":
        paths = [read_target(tool_input)]
    elif tool == "Bash" and isinstance(tool_input, dict):
        paths = cat_targets(tool_input.get("command"))
    else:
        return None
    for path in paths:
        size = file_size(path, cwd)
        if size is not None and size > limit:
            return tool, path, size
    return None


def log_denial(log, tool, path, size, limit):
    try:
        with open(log, "a") as fh:
            fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "tool": tool, "path": path,
                                 "bytes": size, "limit": limit}) + "\n")
    except OSError:
        pass


def parse_args(argv):
    """{"limit": int, "log": str or None, "delegate": str or None}; ValueError when malformed."""
    out = {"limit": None, "log": None, "delegate": None}
    i = 0
    while i < len(argv):
        key = argv[i][2:] if argv[i].startswith("--") else None
        if key not in out or i + 1 >= len(argv):
            raise ValueError("usage: large_read.py --limit BYTES [--log PATH] [--delegate TEXT]")
        out[key] = argv[i + 1]
        i += 2
    out["limit"] = int(out["limit"])
    return out


def main(argv, stdin=None, stdout=None):
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    try:
        args = parse_args(argv)
        data = json.loads(stdin.read())
    except (ValueError, TypeError):
        return 0
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    root = (machine_search(tool_input.get("command"))
            if isinstance(tool_input, dict) and data.get("tool_name") == "Bash" else None)
    found = decide(data, args["limit"]) if root is None else ("Bash", root, None)
    if found is None:
        return 0
    tool, path, size = found
    why = SEARCH_REASON % root if root else reason(tool, path, size, args["limit"], args["delegate"])
    if args["log"]:
        log_denial(args["log"], tool, path, size, args["limit"])
    stdout.write(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": why}}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
