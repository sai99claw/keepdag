"""Quota cooldowns: one machine-wide file of commands that are out of quota until a known reset.

When an agent run ends out of quota and the CLI's message names a reset, the command's record
goes here; every agent start on the machine (any role, any project) skips that command until then.

The file is $KEEPDAG_COOLDOWN_FILE, else ~/.keepdag/cooldown.json (core/userdir: ~ is the user's home
from the user database, never $HOME, as for the accounts registry):
{"version": 1, "commands": {<key>: {"state": "quota", "until", "since", "text", "project", "role"}}};
a quota record of a wrapper whose message named its members ("<member>: ..." lines, agents.member_of)
also lists them in "members" (informational: since issue #90 no availability probe row clears a quota
record through it, core/availability.py).
A command's key is the program's basename plus its --model value ("claude opus"): one program and
model share one record across roles, efforts and projects.

A program whose login is missing or expired has the record {"state": "needs_login", "since",
"text", "project", "role"} (no until) under its basename alone (one login per program, D-102): it
parks every --model of that program until the record is removed (`actl tickets login-ok`). It
replaces a quota record of the same key; a quota hit never replaces it.

A command whose account has no credit left (a credit balance that is too low) has the record
{"state": "no_credit", "since", "until", "text", "project", "role", "command", "member", "page"}
under credit_key(argv): its account id, else the whole command as configured minus its --effort
pair, so a wrapper's other argument lists, other wrappers and other projects' commands are never
parked by it. `until` is the next re-check (devloop.no_credit_recheck_hours after the failure):
until then every chain start skips that exact command; after it the command is tried once more, and
a failure that says no credit again only moves `until` on. A run of that command that writes a
hand-in, or `actl tickets login-ok`, removes the record. A no_credit record replaces a quota record
of the same key and is replaced by one (the command ran and said quota); a needs_login record of
the same key stays as it is.

A member of a wrapper (a wrapper line "<member>: ..." such as "claude-api:opus: Credit balance is
too low", agents.member_of) that says no credit has the record {"state": "no_credit", "since",
"until": null, "text", "project", "role", "command", "member", "page"} under the member's name: it
parks nothing (the wrapper picks its members), it only keeps the one page per member and is listed
until `actl tickets login-ok <member>` (or the wrapper's command) removes it.

A "needs_human" record written by an older devloop (keyed by argv[0] alone) no longer parks
anything and is dropped at the next write.

An adapter command (`devloop/adapters/<cli> --account <cli>/<name> ...`, accounts.account_of) is
keyed by its account id instead (#188): quota under "<id>" plus " <model>" ("claude/a1 opus"),
needs_login and no_credit under "<id>" alone, so one account's quota, login or credit parks
only that account, never another account of the same CLI.

The lock is a separate file, <path>.lock (created when missing, never deleted or replaced): the
data file is rewritten whole by replacing it (osx.write_json), and a flock on a replaced file would
stop counting. LOCK_EX on it is held only while the data file is read and rewritten. A missing,
unreadable or broken data file counts as no record; a failed write prints one line on stderr.
"""

import calendar
import fcntl
import os
import sys
import time

from . import accounts, osx, userdir

ENV = "KEEPDAG_COOLDOWN_FILE"
FMT = "%Y-%m-%dT%H:%M:%SZ"


def path():
    p = os.environ.get(ENV)
    if p:
        return os.path.abspath(p)
    return os.path.join(userdir.folder(), "cooldown.json")


def key(argv):
    """The account id of an adapter command, else the basename of argv[0]; plus " <model>" when
    argv has a --model value."""
    out = accounts.account_of(argv) or os.path.basename(argv[0])
    if "--model" in argv:
        i = argv.index("--model")
        if i + 1 < len(argv):
            out += " " + argv[i + 1]
    return out


def login_key(argv):
    """The key of argv's needs_login record: its account id, else its program's basename."""
    return accounts.account_of(argv) or os.path.basename(argv[0])


def credit_key(argv):
    """The key of argv's no_credit record: its account id, else the command as configured without
    its --effort pair, joined by spaces."""
    aid = accounts.account_of(argv)
    if aid is not None:
        return aid
    out, skip = [], False
    for i, item in enumerate(argv):
        if skip:
            skip = False
            continue
        if item == "--effort" and i > 0 and i + 1 < len(argv):
            skip = True
            continue
        out.append(item)
    return " ".join(out)


def epoch(ts):
    """The epoch of a FMT stamp, or None."""
    try:
        return calendar.timegm(time.strptime(ts, FMT))
    except (TypeError, ValueError):
        return None


def record_key(argv, rec):
    """The key `rec` (a record blocking argv) is stored under: login_key for needs_login, key(argv)
    for quota, else credit_key."""
    if rec.get("state") == "needs_login":
        return login_key(argv)
    if rec.get("state") == "quota":
        return key(argv)
    return credit_key(argv)


def part(command, state, until):
    """What one parked command waits for, from its record's key, state and until stamp."""
    if state == "quota":
        return "%s until %s" % (command, until)
    if state == "needs_login":
        return "%s needs a login (actl tickets login-ok %s)" % (command, command)
    if state == "no_credit":
        return "%s has no credit, re-checked after %s (actl tickets login-ok %s)" % (command, until, quoted(command))
    return "%s is parked (%s)" % (command, state)


def quoted(name):
    """`name` as one shell word."""
    import shlex
    return shlex.quote(name)


def held_part(argv, rec):
    """One command of a held ticket's line: what its cooldown record waits for."""
    return part(record_key(argv, rec), rec.get("state"), rec.get("until"))


def records():
    """{key: record} from the file; {} when it is missing, unreadable or broken."""
    try:
        data = osx.read_json(path(), None)
    except osx.OSFailure:
        return {}
    commands = data.get("commands") if isinstance(data, dict) else None
    if not isinstance(commands, dict):
        return {}
    return {k: v for k, v in commands.items() if isinstance(v, dict)}


def _cooling(rec, now):
    when = epoch(rec.get("until"))
    return rec.get("state") == "quota" and when is not None and when > now


def _kept(rec, now):
    return _cooling(rec, now) or rec.get("state") in ("needs_login", "no_credit")


def _no_credit_until(rec, now):
    """Whether no_credit record `rec` parks its command at `now` (its re-check is still ahead)."""
    when = epoch(rec.get("until"))
    return rec.get("state") == "no_credit" and when is not None and when > now


def blocking(argv, now):
    """The record that keeps `argv` from starting at `now` (its needs_login record under login_key,
    else its no_credit record under credit_key while its re-check is ahead, else its own cooling
    record), or None."""
    recs = records()
    login = recs.get(login_key(argv))
    if login is not None and login.get("state") == "needs_login":
        return login
    credit = recs.get(credit_key(argv))
    if credit is not None and _no_credit_until(credit, now):
        return credit
    rec = recs.get(key(argv))
    return rec if rec is not None and _cooling(rec, now) else None


def _rewrite(name, change):
    """Under the lock: change(commands, now) on the kept records (expired ones dropped); a True
    return writes them back. Returns what change returned, or None when the file cannot be written."""
    target = path()
    try:
        osx.makedirs(os.path.dirname(target))
        fd = os.open(target + ".lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            now = time.time()
            commands = {k: v for k, v in records().items() if _kept(v, now)}
            out = change(commands, now)
            if out:
                osx.write_json(target, {"version": 1, "commands": commands})
            return out
        finally:
            os.close(fd)            # closing the only fd of the description drops the flock
    except (OSError, osx.OSFailure) as exc:
        print("cooldown: cannot record %s in %s (%s)" % (name, target, exc), file=sys.stderr)
        return None


def record_quota(argv, until, text, project, role, members=None):
    """Set the record of argv's key (quota until epoch `until`; `members`, when given and not
    empty, the wrapper members its message named), dropping expired records; a needs_login record
    of that key stays as it is, and argv's own no_credit record is dropped (the command ran and
    said quota, not credit)."""
    def change(commands, now):
        old = commands.get(key(argv))
        if old is not None and old.get("state") == "needs_login":
            return False
        own = commands.get(credit_key(argv))
        if own is not None and own.get("state") == "no_credit" and own.get("until") is not None:
            del commands[credit_key(argv)]
        commands[key(argv)] = {"state": "quota", "until": time.strftime(FMT, time.gmtime(until)),
                               "since": time.strftime(FMT, time.gmtime(now)), "text": text[:200],
                               "project": project, "role": role}
        if members:
            commands[key(argv)]["members"] = sorted(members)
        return True
    _rewrite(key(argv), change)


def drop(match, what="records"):
    """Remove, under the lock, every kept record for which match(key, record) is true. Returns
    [(key, record)] of the removed ones ([] when none was, or the file cannot be written)."""
    gone = []

    def change(commands, now):
        for k in [k for k, v in commands.items() if match(k, v)]:
            gone.append((k, commands.pop(k)))
        return bool(gone)
    return gone if _rewrite(what, change) else []


def record_login(argv, text, project, role):
    """Park argv's program (login_key: its account id, else its basename) as needs_login. True when
    this call made the transition (the program had no needs_login record before, read under the lock)."""
    program = login_key(argv)

    def change(commands, now):
        old = commands.get(program)
        if old is not None and old.get("state") == "needs_login":
            return False
        commands[program] = {"state": "needs_login", "since": time.strftime(FMT, time.gmtime(now)),
                             "text": text[:200], "project": project, "role": role}
        return True
    return bool(_rewrite(program, change))


def record_credit(argv, text, project, role, until=None, member=None):
    """Write a no_credit record: with `until` (an epoch) argv's own record under credit_key(argv),
    which parks argv until then; with `until` None the record of wrapper member `member` under its
    name, which parks nothing. `member` is the wrapper member that reported it (None = argv itself).
    A needs_login record of that key stays as it is. True when this call made the transition (no
    no_credit record under that key before, read under the lock): that run sends the one page."""
    name = credit_key(argv) if until is not None else member
    page = member or (accounts.account_of(argv) or os.path.basename(argv[0]))

    def change(commands, now):
        old = commands.get(name)
        if old is not None and old.get("state") == "needs_login":
            return False
        fresh = old is None or old.get("state") != "no_credit"
        commands[name] = {"state": "no_credit", "since": (old or {}).get("since") if not fresh
                          else time.strftime(FMT, time.gmtime(now)),
                          "until": time.strftime(FMT, time.gmtime(until)) if until is not None else None,
                          "text": text[:200], "project": project, "role": role,
                          "command": accounts.account_of(argv) or argv[0], "member": member, "page": page}
        return "new" if fresh else "again"
    return _rewrite(name, change) == "new"


def credit_names():
    """The sorted keys with a no_credit record."""
    return sorted(k for k, v in records().items() if v.get("state") == "no_credit")


def clear_credit(name, exact=False):
    """Remove, under the lock, every no_credit record whose key, member or command is `name` or
    (unless `exact`) whose command has its basename. Returns the page names of the removed records
    (their "page" field), [] when none was removed."""
    base = os.path.basename(name)
    gone = []

    def matches(k, v):
        if k == name or v.get("member") == name or v.get("command") == name:
            return True
        return not exact and isinstance(v.get("command"), str) and os.path.basename(v["command"]) == base

    def change(commands, now):
        for k in [k for k, v in commands.items() if v.get("state") == "no_credit" and matches(k, v)]:
            gone.append(commands[k].get("page") or k)
            del commands[k]
        return bool(gone)
    _rewrite(name, change)
    return sorted(set(gone))


def credit_ok(argv):
    """argv wrote a hand-in: remove its own no_credit record, if it has one (read without the lock
    first, so a run with no record writes nothing)."""
    name = credit_key(argv)
    rec = records().get(name)
    if rec is None or rec.get("state") != "no_credit" or rec.get("until") is None:
        return

    def change(commands, now):
        old = commands.get(name)
        if old is None or old.get("state") != "no_credit" or old.get("until") is None:
            return False
        del commands[name]
        return True
    _rewrite(name, change)


def login_names():
    """The sorted names with a needs_login record."""
    return sorted(k for k, v in records().items() if v.get("state") == "needs_login")


def clear_login(name):
    """Remove the needs_login record of `name` under the lock. True when it removed one."""
    def change(commands, now):
        rec = commands.get(name)
        if rec is None or rec.get("state") != "needs_login":
            return False
        del commands[name]
        return True
    return bool(_rewrite(name, change))
