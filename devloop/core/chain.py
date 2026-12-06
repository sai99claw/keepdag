"""core.chain : groups form one chain (issue #6). A group starts a regression cycle only when no
earlier group still holds the chain, so a group that waited takes main once and runs its
regression once.

The chain is ordered by the DAG (issue #13), so a group id is only a name. Group B waits for
group A when a ticket of B depends directly on a ticket of A (A != B), neither ticket landed or
cancelled, neither group landed or cancelled. Group B also waits for group A when dag.json's
`group_after` lists A under B (D-099: {"B": ["A"]}), while neither group is landed or cancelled;
such an edge to a landed or cancelled group stays in dag.json but orders nothing. Taking the groups
by their place key (below), each group is placed after every group it waits for that is not placed
yet (pulled ahead recursively, by the same key). A cycle (only hand edits make one) never raises: a
group already being placed is skipped.

The place key is the creation key (the group's 'created', missing = '', then its id in natural
order: g2 < g10, g62 < g62a < g63), so with groups in parallel a group that finished first still
waits for an earlier one that is being built (#117). With devloop.groups_in_parallel false
(`snap.sequential`, #81) only the chain's first group starts tickets, so an open group behind a
finished one is not being built: there a group is past work when it has merged tickets to verify
or land (pr, fixing, verified, stuck with a merged member) or is open again with a `queued` mark
(#51 reopened it for a fix ticket), else unstarted work (open, or stuck with nothing merged, which
keeps its place among the open groups, D-131). A group goes first when it is past work and every
group it waits for, transitively, is past work too; those come by `queued` (when the group first left open, core/pool.set_group_state;
missing = '', so groups that left open before the mark existed come first), then by creation key.
Every other group (unstarted work, or past work that waits for an open group without the mark,
which holds the chain until it is built and lands) comes after them by creation key. So a finished group takes its regression before an open group it does not wait for
starts, two finished groups keep the order in which they finished (one already running its
regression is never passed by one that finishes later), and a group_after edge or a ticket
dependency still orders whatever it links (a finished group behind such an edge waits; actl doctor
says which edge).

Pure functions of a core.pool Snapshot:

  after_edges(snap)    dag.json's well-formed group_after edges {A: [B, ...]}, live or not
  order(snap)          ids of the groups not landed or cancelled, in that order
  unbuilt(snap, gid)   #81: gid is open without a `queued` mark (work not built yet)
  unstarted(snap, gid) #81: unbuilt, or stuck without a merged member
  open_path(snap, gid) #81: the shortest waits-for path [gid, ..., A] from gid to an unbuilt
                       group A it waits for, directly or transitively, or None
  edge_reasons(snap, b, a)  why group b waits for group a: ['#N depends on #M', ...] and
                       'group_after' when dag.json puts b after a
  sequence(snap)       the landed and cancelled groups by creation key, then order(snap)
  cycle(snap)          None, or one cycle of the waits-for relation as group ids, each waiting
                       for the next, last == first, starting at the smallest creation key on one
  holds(snap, gid)     gid is in the chain and is not a stuck group without a merged member
                       (a stuck group with no merged ticket has nothing to verify or land)
  waits_for(snap, gid) the nearest earlier group that holds the chain, or None
  behind(snap, gid)    when gid holds the chain, the ids after it in order(snap), else []
  start_wait(snap, gid)  #66, devloop.groups_in_parallel false: the nearest earlier group in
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
    """The creation key: the group's 'created' (missing = ''), then its id in natural order."""
    return (str((snap.groups.get(gid) or {}).get("created") or ""), _natural(gid))


def waits(snap):
    """{gid: set of group ids it waits for}, over the groups not landed or cancelled."""
    live = {gid for gid, g in snap.groups.items() if (g or {}).get("state") not in DONE}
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
    for a, bs in after_edges(snap).items():
        for b in bs:
            if a in live and b in live and a != b:
                out[a].add(b)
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


def unbuilt(snap, gid):
    """#81: gid is open and has no `queued` mark: its work is not built yet and it holds the chain."""
    g = snap.groups.get(gid) or {}
    return g.get("state") == "open" and not g.get("queued")


def unstarted(snap, gid):
    """#81: gid is not past work for the place key: open without a `queued` mark, or stuck
    without a merged member (it has nothing to verify or land)."""
    g = snap.groups.get(gid) or {}
    if g.get("state") == "open":
        return not g.get("queued")
    return g.get("state") == "stuck" and not _has_merged_member(snap, gid)


def _reach(rel, gid):
    """Every group gid waits for, directly or transitively (gid itself only through a cycle)."""
    seen, stack = set(), list(rel.get(gid) or ())
    while stack:
        a = stack.pop()
        if a not in seen:
            seen.add(a)
            stack.extend(rel.get(a) or ())
    return seen


def place_key(snap, rel=None):
    """#81: {gid: the key order() places the groups of `rel` (default waits(snap)) by}: the
    creation key, and with `snap.sequential` past work first (see the module text)."""
    rel = waits(snap) if rel is None else rel
    if not getattr(snap, "sequential", False):
        return {gid: created_key(snap, gid) for gid in rel}
    keys = {}
    for gid in rel:
        if unstarted(snap, gid) or any(unbuilt(snap, a) for a in _reach(rel, gid)):
            keys[gid] = (1, "", created_key(snap, gid))
        else:
            keys[gid] = (0, str(snap.groups[gid].get("queued") or ""), created_key(snap, gid))
    return keys


def order(snap):
    rel = waits(snap)
    keys = place_key(snap, rel)
    placed, busy, out = set(), set(), []

    def place(gid):
        if gid in placed or gid in busy:
            return
        busy.add(gid)
        for a in sorted(rel[gid], key=keys.get):
            place(a)
        busy.discard(gid)
        placed.add(gid)
        out.append(gid)

    for gid in sorted(rel, key=keys.get):
        place(gid)
    return out


def open_path(snap, gid):
    rel = waits(snap)
    if gid not in rel:
        return None
    key = lambda x: created_key(snap, x)
    seen, level = {gid}, [[gid]]
    while level:
        nxt = []
        for path in level:
            for a in sorted(rel[path[-1]], key=key):
                if a in seen:
                    continue
                if unbuilt(snap, a):
                    return path + [a]
                seen.add(a)
                nxt.append(path + [a])
        level = nxt
    return None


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
    if a in after_edges(snap).get(b, []):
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
