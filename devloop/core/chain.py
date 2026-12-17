"""core.chain : groups form one chain (issue #6). A group starts a regression cycle only when no
earlier group still holds the chain, so a group that waited takes main once and runs its
regression once.

D-144, D-154: groups separate the work that can be done in parallel from the work that carries a
parallel risk (README "Groups form one chain"); the groups
form one straight chain whose order comes only from edges, so a group id is only a name. Group B
waits for group A when a ticket of B depends directly on a ticket of A (A != B), neither ticket
landed or cancelled, neither group landed or cancelled. Group B also waits for group A when
dag.json's `group_after` lists A under B (D-099: {"B": ["A"]}). A `group_after` edge passes through
a landed or cancelled group: B after cancelled C, C after A, so B waits for A (a group cancelled in
the middle of the chain does not break it). core/pool.new_group writes the edge that puts a new
group behind the chain's tail; `actl dag chain --set` rewrites the whole chain.

order(): each group is placed after every group it waits for that is not placed yet (pulled ahead
recursively). The creation key (the group's 'created', missing = '', then its id in natural order:
g2 < g10, g62 < g62a < g63) only breaks ties between groups that no edge orders (pools written
before D-144, whose groups carry no tail edge) and orders the finished groups in sequence(); it is
no principle of the chain. A cycle (only hand edits make one) never raises: a group already being
placed is skipped. linear() names the neighbours in order() that no edge links, so `actl doctor`
and `actl dag chain` can show where the chain is not decided by edges.

Pure functions of a core.pool Snapshot:

  after_edges(snap)    dag.json's well-formed group_after edges {A: [B, ...]}, live or not
  waits(snap)          {gid: groups it waits for directly}, over the groups not landed or cancelled
  order(snap)          ids of the groups not landed or cancelled, in that order
  tail(snap)           the last id of order(snap), or None: core/pool.new_group puts a new group
                       after it
  linear(snap)         [(a, b), ...]: neighbours a, b in order(snap) where b does not wait for a
                       directly; empty when one straight chain of edges links every group
  edge_reasons(snap, b, a)  why group b waits for group a: ['#N depends on #M', ...] and
                       'group_after' when a group_after edge (maybe through finished groups) does
  sequence(snap)       the landed and cancelled groups by creation key, then order(snap)
  cycle(snap)          None, or one cycle of the waits-for relation as group ids, each waiting
                       for the next, last == first, starting at the smallest creation key on one
  holds(snap, gid)     gid is in the chain and is not a stuck group without a merged member
                       (a stuck group with no merged ticket has nothing to verify or land)
  waits_for(snap, gid) the nearest earlier group that holds the chain, or None
  behind(snap, gid)    when gid holds the chain, the ids after it in order(snap), else []
  start_wait(snap, gid)  #66, devloop.aggressive_parallel false: the nearest earlier group in
                       order(snap) (any state but landed or cancelled, a stuck group with no merged
                       ticket included), or None when gid is first in it or not in it (its tickets
                       may start)
  behind_line(snap, gid)  the stuck-group page line naming behind(snap, gid), or "" when empty
  with_behind(text, snap, gid)  text with behind_line appended as its last line when not empty
  stuck_holds(snap, ident, gid)  D-097: stuck ticket `ident` holds its open group gid (the group
                       waits for the decision on it) while a ticket not cancelled depends on it
                       directly or another member of gid is neither merged nor cancelled
"""

import re

from . import dag as dagmod

DONE = ("landed", "cancelled")


def _natural(gid):
    return tuple((0, int(run), "") if run.isdigit() else (1, 0, run)
                 for run in re.findall(r"\d+|\D+", str(gid)))


def created_key(snap, gid):
    """The creation key: the group's 'created' (missing = ''), then its id in natural order. A
    tie-breaker only (see the module text)."""
    return (str((snap.groups.get(gid) or {}).get("created") or ""), _natural(gid))


def _live(snap):
    return {gid for gid, g in snap.groups.items() if (g or {}).get("state") not in DONE}


def _after_live(snap, live, gid):
    """The live groups `gid` comes after by group_after, passing through finished groups (D-144)."""
    edges = after_edges(snap)
    out, seen, stack = set(), {gid}, list(edges.get(gid) or ())
    while stack:
        b = stack.pop()
        if b in seen:
            continue
        seen.add(b)
        if b in live:
            out.add(b)
        elif b in snap.groups:
            stack.extend(edges.get(b) or ())
    return out


def waits(snap):
    """{gid: set of group ids it waits for}, over the groups not landed or cancelled."""
    live = _live(snap)
    out = {gid: set() for gid in live}
    for ident, t in snap.tickets.items():
        b = (t or {}).get("group")
        if b not in live or t.get("state") in DONE:
            continue
        for d in (snap.dag.get(str(ident)) or {}).get("depends_on") or []:
            dt = snap.tickets.get(str(d)) or {}
            a = dt.get("group")
            if a in live and a != b and dt.get("state") not in DONE:
                out[b].add(a)
    for a in live:
        out[a] |= _after_live(snap, live, a)
    return out


def after_edges(snap):
    """D-099: dag.json's well-formed `group_after` edges {A: [B, ...]} (A comes after each B),
    all of them, landed or not; anything that is not a str key with a list of str is skipped.
    A snapshot without `raw` (a stand-in built by hand) has no edges."""
    raw = ((getattr(snap, "raw", None) or {}).get("dag") or {}).get("group_after")
    if not isinstance(raw, dict):
        return {}
    return {a: [b for b in bs if isinstance(b, str)] for a, bs in raw.items()
            if isinstance(a, str) and isinstance(bs, list)}


def order(snap):
    rel = waits(snap)
    key = lambda x: created_key(snap, x)
    placed, busy, out = set(), set(), []

    def place(gid):
        if gid in placed or gid in busy:
            return
        busy.add(gid)
        for a in sorted(rel[gid], key=key):
            place(a)
        busy.discard(gid)
        placed.add(gid)
        out.append(gid)

    for gid in sorted(rel, key=key):
        place(gid)
    return out


def tail(snap):
    """The last group of order(snap), or None when no group is live: where a new group goes (D-144)."""
    chain = order(snap)
    return chain[-1] if chain else None


def linear(snap):
    rel = waits(snap)
    chain = order(snap)
    return [(a, b) for a, b in zip(chain, chain[1:]) if a not in rel[b]]


def edge_reasons(snap, b, a):
    out = []
    for ident in sorted(snap.tickets, key=dagmod._order_key):
        t = snap.tickets[ident] or {}
        if t.get("group") != b or t.get("state") in DONE:
            continue
        for d in (snap.dag.get(str(ident)) or {}).get("depends_on") or []:
            dt = snap.tickets.get(str(d)) or {}
            if dt.get("group") == a and dt.get("state") not in DONE:
                out.append("#%s depends on #%s" % (ident, d))
    if a in _after_live(snap, _live(snap), b):
        out.append("group_after")
    return out


def sequence(snap):
    done = sorted((gid for gid, g in snap.groups.items() if (g or {}).get("state") in DONE),
                  key=lambda x: created_key(snap, x))
    return done + order(snap)


def cycle(snap):
    rel = waits(snap)
    key = lambda x: created_key(snap, x)

    def path_back(start):
        seen, stack = set(), [(start, [start])]
        while stack:
            gid, path = stack.pop()
            for a in sorted(rel[gid], key=key, reverse=True):
                if a == start:
                    return path + [a]
                if a not in seen:
                    seen.add(a)
                    stack.append((a, path + [a]))
        return None

    for gid in sorted(rel, key=key):
        found = path_back(gid)
        if found:
            return found
    return None


def _has_merged_member(snap, gid):
    for ident in snap.groups[gid].get("members") or []:
        t = snap.tickets.get(ident) or {}
        if t.get("state") == "merged" and t.get("group") == gid:
            return True
    return False


def holds(snap, gid):
    if gid not in order(snap):
        return False
    return snap.groups[gid].get("state") != "stuck" or _has_merged_member(snap, gid)


def waits_for(snap, gid):
    chain = order(snap)
    if gid not in chain:
        return None
    for earlier in reversed(chain[:chain.index(gid)]):
        if holds(snap, earlier):
            return earlier
    return None


def behind(snap, gid):
    if not holds(snap, gid):
        return []
    chain = order(snap)
    return chain[chain.index(gid) + 1:]


def start_wait(snap, gid):
    chain = order(snap)
    if gid not in chain:
        return None
    at = chain.index(gid)
    return chain[at - 1] if at else None


def behind_line(snap, gid):
    later = behind(snap, gid)
    if not later:
        return ""
    return "later groups waiting for %s to land: %d (%s)" % (gid, len(later), ", ".join(later))


def with_behind(text, snap, gid):
    line = behind_line(snap, gid)
    return text + "\n" + line if line else text


def stuck_holds(snap, ident, gid):
    for n, t in snap.tickets.items():
        if t.get("state") != "cancelled" and str(ident) in dagmod.deps(snap.dag, n):
            return True
    return any((snap.tickets.get(m) or {}).get("state") not in ("merged", "cancelled")
               for m in snap.groups[gid].get("members") or [] if m != str(ident))
