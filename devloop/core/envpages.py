"""Login and credit env pages that close by themselves once their account works again (issue #79),
and the parked-chain page (parked_ref, #99) once that chain writes a hand-in again.

A login failure pages "login-<key>" (cooldown.login_key: an account id or a program's basename), a
no-credit failure "credit-<who>" (a wrapper member, an account id or the program's basename), in the
pool of the project whose run failed (agents._park_login, agents._park_credit). An older devloop also
wrote "human-<program>", and before account ids (#188) an account's pages carried its program's
basename ("login-claude", "credit-claude").

Such a page closes by itself (acked, acked_by BY, a "closed_note" saying when and why) when:
- a run of a command writes a hand-in: the pages refs_of_argv(argv) names (its account id and its
  program's basename, each with every PREFIXES);
- the availability probe drops a needs_login or no_credit record (availability.refresh): that
  record's page (refs_of_record).
A page whose name a cooldown record still parks (backed) stays: a needs_login record under the same
key, or a no_credit record whose key or "page" is the same name.

close() first looks at the local pool checkout as it stands (one listdir of inbox/, then only the
files named like one of the pages, no sync and no lock): a run with none of those pages open writes
nothing to the pool. A page found there is closed in one pool write (pool.close_pages), which reads
the pool afresh. Nothing here raises: a failure prints one line on stderr.
"""

import json
import os
import re
import sys

from . import accounts, cooldown, osx

BY = "devloop (account works again)"
PREFIXES = ("login-", "credit-", "human-")


def parked_ref(role):
    """The ref of the one env page a parked chain of `role` gets (ticket_issuer.long_wait_off, #99)."""
    return "parked-" + str(role)


def model_ref(argv):
    """The ref of the one env page a command whose model was refused gets."""
    return "model-" + cooldown.key(argv)


def refs_of_argv(argv):
    """The page refs a hand-in of `argv` answers: PREFIXES with its account id (an adapter
    command) and with its program's basename."""
    names = []
    for name in (accounts.account_of(argv), os.path.basename(argv[0]) if argv else None):
        if name and name not in names:
            names.append(name)
    return [prefix + name for name in names for prefix in PREFIXES]


def refs_of_record(key, rec):
    """The page ref of cooldown record `rec` stored under `key`: "login-<key>" for needs_login,
    "credit-<its page or key>" for no_credit; none for any other state."""
    if rec.get("state") == "needs_login":
        return ["login-" + key]
    if rec.get("state") == "no_credit":
        return ["credit-" + (rec.get("page") or key)]
    return []


def backed(ref, recs):
    """Whether a cooldown record of `recs` ({key: record}) still parks what page `ref` is about."""
    if ref.startswith("login-"):
        rec = recs.get(ref[len("login-"):])
        return rec is not None and rec.get("state") == "needs_login"
    if ref.startswith("credit-"):
        name = ref[len("credit-"):]
        return any(v.get("state") == "no_credit" and (k == name or v.get("page") == name) for k, v in recs.items())
    return False


def unread(pool_path, refs):
    """The refs of `refs` with an unread env page in the inbox of the pool checkout at `pool_path`
    as it stands (no sync, no lock: a hint the pool write checks again). Only files whose name ends
    like a page of one of the refs are read."""
    folder = os.path.join(pool_path, "inbox")
    try:
        files = os.listdir(folder)
    except OSError:
        return set()
    tails = {}
    for ref in refs:
        tails["-env-" + str(ref).replace("/", "_")] = ref
    found = set()
    for fn in files:
        if not fn.endswith(".json"):
            continue
        stem = fn[:-5]
        bare = re.sub(r"-[0-9]+$", "", stem)   # page_in's "-<n>" for a second page in one second
        hits = [ref for tail, ref in tails.items() if stem.endswith(tail) or bare.endswith(tail)]
        if not hits:
            continue
        try:
            with open(os.path.join(folder, fn), encoding="utf-8") as fh:
                row = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and row.get("kind") == "env" and not row.get("acked") and str(row.get("ref")) in hits:
            found.add(str(row.get("ref")))
    return found


def close(cfg, refs, why, by=BY):
    """Close the unread env pages of `refs` that no cooldown record backs, in the pool of `cfg`,
    with the note "closed by itself at <time>: <why>". Returns the closed page names ([] when none
    was open: then nothing is written)."""
    try:
        pool_path = getattr(cfg, "pool_path", None) if cfg is not None else None
        if not pool_path:
            return []
        open_refs = unread(pool_path, refs)
        if not open_refs:
            return []
        recs = cooldown.records()
        left = sorted(ref for ref in open_refs if not backed(ref, recs))
        if not left:
            return []
        from .config import pool_for
        from .pool import close_pages
        note = "closed by itself at %s: %s" % (osx.now(), why)
        done = pool_for(cfg).update(lambda tx: sum((close_pages(tx, ref, by, note=note) for ref in left), []),
                                    "inbox: %s closed by itself" % ", ".join(left))
    except Exception as exc:     # noqa: BLE001 - a page that cannot be closed must not end a run
        print("pages: cannot close the pages of %s (%s)" % (", ".join(refs), exc), file=sys.stderr)
        return []
    if done:
        print("pages: closed %s by itself: %s" % (", ".join(done), why), file=sys.stderr)
    return done
