"""The availability probe (#53, D-119): ask the project which accounts are usable right now before
a role's chain is picked, instead of trusting a stored quota `until`.

devloop.availability (null = off, the default) is a shell command the project provides. devloop runs
it with `sh -c` in the project root (cfg.env(): KEEPDAG_ROOT, KEEPDAG_COOLDOWN_FILE, KEEPDAG_MACHINE_DIR, ...),
at most PROBE_TIMEOUT seconds, and reads one JSON object from its stdout:

    {"rows": [{"account": "<adapter account id>", "usable": true, "resets_at": "<iso>" | null},
              {"member": "<wrapper member name>", "usable": true},
              {"command": "<cooldown record key>", "usable": false, "resets_at": "...",
               "measured_at": "<iso with offset>"},
              ...]}

Each row names one thing by exactly one of "account" (an adapter account id such as "claude/a1",
accounts.account_of), "member" (a wrapper member as its "<member>: ..." lines name it,
agents.member_of) or "command" (a cooldown record key as `actl tickets` lists it); "usable" is true
or false; "resets_at" and every other field are informational. devloop knows no service: where the
numbers come from (and any secret needed to read them) stays in the project's command.

A command row also carries "measured_at": "<ISO 8601 with a UTC offset, to the second>", the time
the project's service started asking that account's source (issue #90).

A row with "usable": true drops the matching records (cooldown.drop), so the next start tries them.
A quota record is dropped only by a usable "command" row whose value is the record's key exactly and
whose "measured_at" is later than the record's "since": the probe measured that model after the hit.
Account and member rows, rows without a readable "measured_at" and rows for another model clear no
quota record. A no_credit or needs_login record needs a human (a probe that sees quota proves neither
credit nor a login), so it is dropped only when the row also says "state": "ok":
- account: that account's records (its key "<id>" or "<id> <model>");
- member: the records under the member's name, records whose "member" is it, and records whose
  "members" (or, for older records, whose text's member lines) name it;
- command: the record under that key.
For those two states a record written after the probe ran (its "since" later than the probe's time)
is newer evidence and stays. A "usable": false command row whose value is a chain member's cooldown
key skips that member for that chain start (row_block; nothing is stored, the next probe decides
again); when every member is blocked by a row or a record the run waits as for cooling commands
(until the row's "resets_at", else devloop.quota_retry_seconds). Other "usable": false rows change
nothing.

The result is cached machine-wide in <machine folder>/availability.json under the project root and
the command string, for devloop.availability_ttl_seconds (default 300): a burst of dispatches runs
the probe once (a lock file, availability.json.lock, is held while the cache is read and the probe
runs, so concurrent starts wait for one run rather than each running it). A failing, slow or
malformed probe is cached too (so it costs one PROBE_TIMEOUT per TTL), prints one line on stderr
when it runs and changes nothing: dispatch goes on with the stored records.
"""

import datetime
import fcntl
import hashlib
import json
import math
import os
import sys
import time

from . import cooldown, machine, osx

PROBE_TIMEOUT = 30
LOGIN_PROBE_PROMPT = "reply with just: ok"
LOGIN_PROBE_TIMEOUT = 120
LOGIN_PROBE_WINDOW = 300        # one minimal call per account in this many seconds; its verdict is reused
KINDS = ("account", "member", "command")


def cache_path():
    return os.path.join(machine.folder(), "availability.json")


def _cache_key(root, command):
    return hashlib.sha1(("%s\0%s" % (root, command)).encode("utf-8", "surrogateescape")).hexdigest()[:16]


def parse(text):
    """The rows of a probe's stdout: [row] of the valid ones (a dict naming exactly one KINDS string
    and a bool "usable"). Raises ValueError when the output is not {"rows": [...]}."""
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("its output is not JSON: %r" % (text.strip()[:80],))
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise ValueError('its output is not an object with a "rows" list: %r' % (text.strip()[:80],))
    out = []
    for row in data["rows"]:
        if not isinstance(row, dict) or not isinstance(row.get("usable"), bool):
            continue
        named = [k for k in KINDS if isinstance(row.get(k), str) and row[k]]
        if len(named) == 1:
            out.append(row)
    return out


def run(cfg):
    """Run the probe once (no cache): (rows, None), or (None, why it failed)."""
    command = cfg.values.get("availability")
    try:
        res = osx.run(["/bin/sh", "-c", command], cwd=cfg.root, env=cfg.env(), timeout=PROBE_TIMEOUT,
                      what="devloop.availability")
    except osx.OSFailure as exc:
        return None, str(exc)
    if res.timed_out:
        return None, "it did not finish within %d s" % PROBE_TIMEOUT
    if res.rc != 0:
        tail = (res.err or res.out).strip().splitlines()[-1:] or [""]
        return None, "it exited %s: %s" % (res.rc, tail[0][:200])
    try:
        return parse(res.out), None
    except ValueError as exc:
        return None, str(exc)


def probe(cfg, now=None):
    """(rows or None, error or None, the epoch the probe ran, whether it ran now) from the cache
    when it holds a result of this root and command younger than availability_ttl_seconds, else
    from a run (cached). (None, None, None, False) when devloop.availability is not set."""
    command = cfg.values.get("availability")
    if not command:
        return None, None, None, False
    ttl = cfg.values.get("availability_ttl_seconds")
    target = cache_path()
    name = _cache_key(cfg.root, command)
    try:
        osx.makedirs(os.path.dirname(target))
        fd = os.open(target + ".lock", os.O_RDWR | os.O_CREAT, 0o644)
    except (OSError, osx.OSFailure):
        fd = None                # no lock and no cache: run it uncached
    try:
        if fd is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        now = time.time() if now is None else now
        try:
            data = osx.read_json(target, None) if fd is not None else None
        except osx.OSFailure:
            data = None
        entries = data.get("entries") if isinstance(data, dict) and isinstance(data.get("entries"), dict) else {}
        hit = entries.get(name)
        if isinstance(hit, dict) and isinstance(hit.get("at"), (int, float)) and 0 <= now - hit["at"] < ttl:
            return hit.get("rows"), hit.get("error"), hit["at"], False
        rows, error = run(cfg)
        at = time.time()
        if fd is not None:
            entries = {k: v for k, v in entries.items()
                       if isinstance(v, dict) and isinstance(v.get("at"), (int, float)) and at - v["at"] < 86400}
            entries[name] = {"root": cfg.root, "command": command, "at": at, "rows": rows, "error": error}
            try:
                osx.write_json(target, {"version": 1, "entries": entries})
            except osx.OSFailure as exc:
                print("availability: cannot write %s (%s)" % (target, exc), file=sys.stderr)
        return rows, error, at, True
    finally:
        if fd is not None:
            os.close(fd)


def _members(rec):
    """The wrapper members a record names: its "members", else its text's member lines."""
    names = rec.get("members")
    if isinstance(names, list):
        return set(n for n in names if isinstance(n, str))
    from .agents import member_of
    return set(filter(None, (member_of(line) for line in str(rec.get("text") or "").splitlines())))


def iso_epoch(value):
    """The epoch of an ISO 8601 string with a UTC offset ("+HH:MM", "-HH:MM" or a trailing "Z"),
    else None (no offset, unparsable, not a string)."""
    if not isinstance(value, str):
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        when = datetime.datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    if when.utcoffset() is None:
        return None
    return when.timestamp()


def matches(row, key, rec, at):
    """Whether usable `row` (probe run at epoch `at`) drops record `rec` stored under `key`. A quota
    record only by a command row of exactly `key` whose measured_at is later than the record's since."""
    state = rec.get("state")
    if state not in ("quota", "no_credit", "needs_login") or row.get("usable") is not True:
        return False
    if state == "quota":
        measured, since = iso_epoch(row.get("measured_at")), cooldown.epoch(rec.get("since"))
        return (isinstance(row.get("command"), str) and row["command"] == key
                and measured is not None and since is not None and measured > since)
    if row.get("state") != "ok":
        return False
    since = cooldown.epoch(rec.get("since"))
    if since is not None and at is not None and since > at:
        return False
    if isinstance(row.get("account"), str):
        aid = row["account"]
        return key == aid or key.startswith(aid + " ")
    if isinstance(row.get("command"), str):
        return key == row["command"]
    member = row.get("member")
    return key == member or rec.get("member") == member or member in _members(rec)


def names(row, key):
    """Whether `row` names the thing whose cooldown key (login_key: an account id or a program's
    basename) is `key`, whatever it says about it."""
    if isinstance(row.get("account"), str) and row["account"]:
        return key == row["account"]
    if isinstance(row.get("command"), str) and row["command"]:
        return key == row["command"]
    return row.get("member") == key


def reprobe_login(cfg, key):
    """Issue #79: one fresh (uncached) probe run for a login failure of `key` (cooldown.login_key of
    the command that failed). (True, row) when a row would drop that program's needs_login record
    (matches: "usable": true and "state": "ok"); (False, why) when a row names it and does not say
    so; (None, why) when the probe cannot tell: devloop.availability or devloop.login_reprobe_seconds
    is not set, the probe failed, or no row names `key` (agents then runs the command again as the
    re-probe)."""
    values = getattr(cfg, "values", None)
    if not isinstance(values, dict) or not values.get("availability"):
        return None, "devloop.availability is not set"
    if values.get("login_reprobe_seconds") is None:
        return None, "devloop.login_reprobe_seconds is null"
    try:
        rows, error = run(cfg)
    except Exception as exc:     # noqa: BLE001 - a broken probe must not stop the run's ending
        rows, error = None, str(exc)
    if error is not None:
        return None, "devloop.availability failed: %s" % error
    at = time.time()
    rec = {"state": "needs_login", "since": None}
    for row in rows or []:
        if matches(row, key, rec, at):
            return True, row
    named = [r for r in rows or [] if names(r, key)]
    if not named:
        return None, "devloop.availability names no row for %s" % key
    return False, "devloop.availability says %s" % json.dumps(named[0], sort_keys=True)


def _login_probe_path():
    return os.path.join(machine.folder(), "login-probes.json")


def _tail(text, limit=300):
    lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
    return " | ".join(lines[-3:])[-limit:]


def login_probe(cfg, argv, env, cwd, now=None):
    """T-h / R5: one real, minimal agent call: `argv` (the command that said its login failed, so the
    same HOME, account and program) with LOGIN_PROBE_PROMPT on stdin, in `env` (without the failed
    run's DEVLOOP_RESULT, so the probe cannot leave a hand-in) and `cwd`. {"ok", "command", "tail",
    "at", "reused"}: ok when it exits 0 without a login phrase. At most one call per account
    (cooldown.login_key) in LOGIN_PROBE_WINDOW seconds machine-wide, a lock held while it runs so a
    concurrent run waits for the verdict and reuses it; a failed verdict is reused only while the
    account's needs_login record still stands (after `login-ok` the next failure probes again)."""
    from .agents import LOGIN_SIGNS
    key = cooldown.login_key(argv)
    target = _login_probe_path()
    command = " ".join(str(a) for a in argv)[:300]
    try:
        osx.makedirs(os.path.dirname(target))
        fd = os.open(target + ".lock", os.O_RDWR | os.O_CREAT, 0o644)
    except (OSError, osx.OSFailure):
        fd = None
    try:
        if fd is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        now = time.time() if now is None else now
        try:
            data = osx.read_json(target, None) if fd is not None else None
        except osx.OSFailure:
            data = None
        entries = data.get("entries") if isinstance(data, dict) and isinstance(data.get("entries"), dict) else {}
        hit = entries.get(key)
        if (isinstance(hit, dict) and isinstance(hit.get("at"), (int, float))
                and 0 <= now - hit["at"] < LOGIN_PROBE_WINDOW and (hit.get("ok") or key in cooldown.records())):
            return dict(hit, reused=True)
        run_env = dict(env) if env is not None else dict(os.environ)
        run_env.pop("DEVLOOP_RESULT", None)
        try:
            res = osx.run(list(argv), cwd=cwd, env=run_env, timeout=LOGIN_PROBE_TIMEOUT,
                          stdin_text=LOGIN_PROBE_PROMPT, what="login probe")
            text = (res.out or "") + "\n" + (res.err or "")
            ok = res.rc == 0 and not res.timed_out and not any(sign in text.lower() for sign in LOGIN_SIGNS)
            tail = _tail(text) or "exit %s, no output" % res.rc
            if res.timed_out:
                tail = "it did not finish within %d s" % LOGIN_PROBE_TIMEOUT
        except osx.OSFailure as exc:
            ok, tail = False, str(exc)
        at = time.time()
        verdict = {"ok": ok, "command": command, "tail": tail, "at": at}
        if fd is not None:
            entries = {k: v for k, v in entries.items()
                       if isinstance(v, dict) and isinstance(v.get("at"), (int, float)) and at - v["at"] < 86400}
            entries[key] = verdict
            try:
                osx.write_json(target, {"version": 1, "entries": entries})
            except osx.OSFailure as exc:
                print("availability: cannot write %s (%s)" % (target, exc), file=sys.stderr)
        return dict(verdict, reused=False)
    finally:
        if fd is not None:
            os.close(fd)


def describe(row):
    kind = next(k for k in KINDS if isinstance(row.get(k), str) and row[k])
    return "%s %s" % (kind, row[kind])


# (project root, probe run time, usable rows) last applied by this process, with the cooldown
# file's state then: a refresh on the same cached result skips the cooldown lock until the file changes
_applied = None


def _cooldown_state():
    """(inode, mtime_ns, size) of the cooldown file, ("missing",) when there is none, None when
    it cannot be read (then nothing is skipped)."""
    try:
        st = os.stat(cooldown.path())
    except FileNotFoundError:
        return ("missing",)
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def lookup(cfg):
    """probe(cfg) (cached), or None when devloop.availability is not set; a broken cache or lock
    is a failed probe (rows None, its error, at None, ran True). Never raises."""
    values = getattr(cfg, "values", None)
    if not isinstance(values, dict) or not values.get("availability"):
        return None
    try:
        return probe(cfg)
    except Exception as exc:     # a broken cache or lock must not block a dispatch
        return None, str(exc), None, True


def rows_of(probed):
    """The rows of a lookup() result; None when there is none or the probe failed."""
    if probed is None or probed[1] is not None or not isinstance(probed[0], list):
        return None
    return probed[0]


def row_block(rows, argv, now, retry_seconds):
    """The quota-shaped record a "usable": false command row of exactly argv's cooldown key makes
    for this chain start (until its readable resets_at when later than `now`, else now +
    retry_seconds; "probe" True; nothing is stored), else None."""
    name = cooldown.key(argv)
    for row in rows or []:
        if row.get("usable") is False and isinstance(row.get("command"), str) and row["command"] == name:
            reset = iso_epoch(row.get("resets_at"))
            until = reset if reset is not None and reset > now else now + retry_seconds
            return {"state": "quota", "until": time.strftime(cooldown.FMT, time.gmtime(math.ceil(until))),
                    "since": None, "text": "devloop.availability: command %s is not usable" % name, "probe": True}
    return None


def score_of(row):
    """A row's "score" as a float, or None when it has none or it is not a finite number."""
    value = row.get("score") if isinstance(row, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def score(rows, argv):
    """The highest score among `rows` naming command `argv` (see the module text), else None."""
    from .accounts import account_of
    best = None
    for row in rows or []:
        s = score_of(row)
        if s is None:
            continue
        if isinstance(row.get("account"), str) and row["account"]:
            hit = account_of(argv) == row["account"]
        elif isinstance(row.get("command"), str) and row["command"]:
            hit = cooldown.key(argv) == row["command"]
        else:
            hit = row.get("member") in (cooldown.key(argv), cooldown.login_key(argv))
        if hit and (best is None or s > best):
            best = s
    return best


def by_score(members, rows):
    """Positions 0..len(members)-1 in the order to try them: the scored members by score, highest
    first, then the unscored, each part keeping the given order (a stable sort)."""
    scores = [score(rows, argv) for argv in members]
    scored = sorted((i for i, s in enumerate(scores) if s is not None), key=lambda i: -scores[i])
    return scored + [i for i, s in enumerate(scores) if s is None], scores


def refresh(cfg, probed=None):
    """Before a chain is picked: probe (cached) and drop the records its usable rows clear. One
    line per dropped record, and one line for a probe that failed when it ran, go to stderr (the
    run's log). `probed`: a lookup() result the caller already has for this start (so a TTL of 0
    still runs the probe once per start). Returns the dropped [(key, record)]; [] when
    devloop.availability is not set, the probe failed or nothing matched. Never raises for the
    probe's sake."""
    global _applied
    if probed is None:
        probed = lookup(cfg)
    if probed is None:
        return []
    rows, error, at, ran = probed
    if error is not None:
        if ran:
            print("availability: devloop.availability failed, going on with the stored cooldown records (%s)"
                  % error, file=sys.stderr)
        return []
    usable = [r for r in rows or [] if r.get("usable") is True]
    if not usable:
        return []
    seen = (cfg.root, at, tuple(sorted(describe(r) for r in usable)))
    state = _cooldown_state()
    if not ran and state is not None and _applied == (seen, state):
        return []        # this cached result was already applied and no record was written since
    why = {}

    def match(key, rec):
        for row in usable:
            if matches(row, key, rec, at):
                why[key] = row
                return True
        return False
    gone = cooldown.drop(match, "availability")
    # the state from before the drop: a drop that removed records rewrote the file, so the next
    # refresh looks once more (and finds nothing); a record written meanwhile is never skipped
    _applied = (seen, state) if state is not None else None
    for key, rec in gone:
        print("availability: %s is usable: dropped the %s record of %s%s" % (
            describe(why[key]), rec.get("state"), key, " (until %s)" % rec["until"] if rec.get("until") else ""),
            file=sys.stderr)
    _close_pages(cfg, gone, why)
    return gone


def _close_pages(cfg, gone, why):
    """Issue #79: the login and credit pages of the needs_login and no_credit records the probe just
    dropped close by themselves (envpages.close; a quota record has no page)."""
    from . import envpages
    refs = []
    for key, rec in gone:
        refs.extend(envpages.refs_of_record(key, rec))
    if refs:
        envpages.close(cfg, refs, "the availability probe reported %s usable with \"state\": \"ok\"" % ", ".join(
            sorted(set(describe(why[k]) for k, rec in gone if envpages.refs_of_record(k, rec)))))
