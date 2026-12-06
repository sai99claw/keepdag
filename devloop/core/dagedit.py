"""core.dagedit : the main session changes a ready ticket's depends_on or group (D-096). The DAG is
scheduling, not ticket content, so these changes never touch a ticket's text.

    apply(tx, ident, by, why, add=M | drop=M | to=G|"new")
    back_to_ready(tx, ticket, why)                  issue #55: a ticket put back to ready gets a group
    after_apply(tx, a, by, why, add=B | drop=B)    D-099: group a comes after group b, or no longer
    chain_apply(tx, [gA, gB, ...], by, why)        D-144: the whole chain of groups, first first

runs inside one pool write (Pool.update). Every check runs on the data `tx` read, on an in-memory
copy of the changed dag.json entry and group fields, before anything is written. Returns the
refusal as one line (nothing written), or None after writing the change and its events through
`tx`. `actl new --revise` reuses it through replace(): the opener's hand-in may set a ticket's whole
depends_on and its group, and the opener judges a mentioned dependency itself (mentions=False).
"""

import copy
import re

from . import chain
from . import dag as dagmod
from . import osx
from .pool import Snapshot, close_pages, event, frozen_reason, leave_group, new_group, set_group_state

DONE = ("landed", "cancelled")
TEXT_FIELDS = ("objective", "acceptance", "test_plan", "outline", "notes")


def _mentions(t, ident):
    pat = re.compile(r"#%s(?!\d)" % re.escape(str(ident)))
    for field in TEXT_FIELDS:
        value = t.get(field)
        for text in value if isinstance(value, list) else [value]:
            if isinstance(text, str) and pat.search(text):
                return True
    return False


def takes_fix_ticket(g):
    """#51: a stuck group whose fixer handed its red regression to the user (`fixer_decision`, set
    when auto_fixer ends a round with rc 3: a decision, blocked or rejected hand-in, or a round
    refused for changing a case or test) takes a ready ticket. The fixer changes no test (D-110;
    #58 only lets it update an old test a member's acceptance redefines), so a test a member
    added that is wrong is fixed by a ticket whose worker works on the group
    branch; the group opens again and goes back to the regression once that ticket merged."""
    return g.get("state") == "stuck" and g.get("fixer_decision") is not None and not g.get("job")


def reopen(g, n, by=None, why=None):
    """Open the takes_fix_ticket group `g` for #n (in place, one event): fix rounds back to 0 and
    the old round's report dropped, as `tickets ready gN` does."""
    set_group_state(g, "open")
    g["fix_round"], g["job"] = 0, None
    for key in ("fixer_decision", "fix_end_sha", "fix_retry", "fix_report", "paused"):
        g.pop(key, None)
    detail = {k: v for k, v in (("by", by), ("why", why)) if v}
    event(g, "open again for #%s: its fixer handed in a decision (#51)" % n, **detail)
    return g


def takes_tickets(g):
    """An open group, or a stuck one takes_fix_ticket lets a ticket into."""
    return g.get("state") == "open" or takes_fix_ticket(g)


class Refused(Exception):
    """A change refused by its check; nothing was written. str() is the refusal line."""


class Dry:
    """A Tx on an in-memory copy of `data`: a change runs here first, so a refusal halfway writes nothing."""

    def __init__(self, data):
        self.data = Snapshot(copy.deepcopy(data.raw))

    def ticket(self, ident):
        return self.data.ticket(ident)

    def put_ticket(self, ticket):
        self.data.tickets[ticket["id"]] = ticket

    def put_group(self, group):
        self.data.groups[group["id"]] = group

    def put_dag(self, dag):
        self.data.raw["dag"] = dag

    def write(self, rel, row):
        """Inbox rows close in place on the copy (pool.close_pages); nothing else to keep."""


def _ticket_refusal(data, n, why):
    """The refusal for any change to #n (a blank reason, an unknown or not ready ticket), or None."""
    if not str(why or "").strip():
        return "--reason is required and must not be blank"
    t = data.tickets.get(n)
    if t is None:
        return "#%s does not exist" % n
    state = t.get("state")
    if state != "ready":
        return frozen_reason(n, state) or "#%s is %s; only a ready ticket's dependencies and group change" % (n, state)
    return None


def _refusal(data, n, why, add, drop, to, mentions=True):
    """The first refusal for the change on `data` (a Snapshot, not modified), or None."""
    bad = _ticket_refusal(data, n, why)
    if bad:
        return bad
    t = data.tickets[n]
    if to is None:
        m = add if add is not None else drop
        if m not in data.tickets:
            return "#%s does not exist" % m
        if m == n:
            return "#%s cannot depend on itself" % n
        have = dagmod.deps(data.dag, n)
        if add is not None:
            if m in have:
                return "#%s already depends on #%s" % (n, m)
            if data.tickets[m].get("state") == "cancelled":
                return "#%s is cancelled: #%s would wait for it forever" % (m, n)
        else:
            if m not in have:
                return "#%s does not depend on #%s" % (n, m)
            if mentions and _mentions(t, m):
                return ("#%s's ticket text mentions #%s: drop the dependency with `actl new --revise %s`"
                        % (n, m, n))
    elif to != "new":
        g = data.groups.get(to)
        if g is None:
            return "group %s does not exist" % to
        if not takes_tickets(g):
            return "group %s is %s" % (to, g.get("state"))
        if t.get("group") == to:
            return "#%s is already in %s" % (n, to)
    return None


def _changed(data, n, add, drop, to):
    """A Snapshot of `data` with the change made in memory (dag, the ticket's group, members)."""
    raw = {"dag": copy.deepcopy(data.raw["dag"]), "tickets": copy.deepcopy(data.tickets),
           "groups": copy.deepcopy(data.groups)}
    snap = Snapshot(raw)
    if to is None:
        row = snap.dag.setdefault(n, {})
        have = dagmod.deps(snap.dag, n)
        row["depends_on"] = have + [add] if add is not None else [d for d in have if d != drop]
        return snap
    old = snap.tickets[n].get("group")
    gid = data.next_group_id() if to == "new" else to
    if to == "new":
        last = chain.tail(data)
        snap.groups[gid] = {"id": gid, "state": "open", "members": [], "created": osx.now()}
        if last is not None:      # pool.new_group's edge to the chain's tail (D-144)
            snap.raw["dag"].setdefault("group_after", {})[gid] = [last]
    elif takes_fix_ticket(snap.groups[gid]):
        set_group_state(snap.groups[gid], "open")
    if old in snap.groups:
        g = snap.groups[old]
        g["members"] = [x for x in g.get("members") or [] if x != n]
        if not g["members"]:
            set_group_state(g, "cancelled")
    snap.groups[gid]["members"] = list(snap.groups[gid].get("members") or []) + [n]
    snap.tickets[n]["group"] = gid
    snap.tickets[n]["target"] = None
    return snap


def check(data, n, why, add=None, drop=None, to=None, mentions=True):
    """The refusal line for the change, or None when it may be written."""
    n = str(n)
    add, drop = (None if add is None else str(add)), (None if drop is None else str(drop))
    bad = _refusal(data, n, why, add, drop, to, mentions)
    if bad:
        return bad
    after = _changed(data, n, add, drop, to)
    for p in dagmod.problems(after.dag, after.tickets):
        if p.startswith("cycle: "):
            return p
    loop = chain.cycle(after)
    if loop:
        tail = " (a new group goes at the end of the chain, D-144)" if to == "new" else ""
        return "the group order would be a cycle: " + " -> ".join(loop) + tail
    return None


def apply(tx, n, by, why, add=None, drop=None, to=None, mentions=True):
    """Check, then write the change through `tx`. Returns the refusal line, or None when written."""
    bad = check(tx.data, n, why, add=add, drop=drop, to=to, mentions=mentions)
    if bad:
        return bad
    n = str(n)
    t = tx.ticket(n)
    if to is None:
        m = str(add if add is not None else drop)
        dag = tx.data.dag
        row = dag.setdefault(n, {})
        have = dagmod.deps(dag, n)
        row["depends_on"] = have + [m] if add is not None else [d for d in have if d != m]
        tx.put_dag(tx.data.raw["dag"])
        word = "depends on" if add is not None else "no longer depends on"
        event(t, "dag: %s #%s" % (word, m), by=by, why=why)
        tx.put_ticket(t)
        for gid in dict.fromkeys([t.get("group"), (tx.data.tickets.get(m) or {}).get("group")]):
            g = tx.data.groups.get(gid) if gid else None
            if g and g.get("state") not in DONE:
                event(g, "dag: #%s %s #%s" % (n, word, m), by=by, why=why)
                tx.put_group(g)
        return None
    old = t.get("group")
    old_name = old or "no group"
    if to == "new":
        gid = new_group(tx, [n], "dag: member #%s moved in from %s" % (n, old_name))
        g = tx.data.groups[gid]
        g["history"][-1].update(by=by, why=why)
        tx.put_group(g)
    else:
        gid = to
        g = tx.data.groups[gid]
        if takes_fix_ticket(g):
            reopen(g, n, by=by, why=why)
            close_pages(tx, gid, "dag move")      # its fixer's decision page: this ticket answers it
        g["members"] = list(g.get("members") or []) + [n]
        event(g, "dag: member #%s moved in from %s" % (n, old_name), by=by, why=why)
        tx.put_group(g)
    og = tx.data.groups.get(old) if old else None
    if og:
        og["members"] = [x for x in og.get("members") or [] if x != n]
        event(og, "dag: member #%s moved to %s" % (n, gid), by=by, why=why)
        if not og["members"]:
            set_group_state(og, "cancelled")
            event(og, "cancelled: its last member #%s moved to %s" % (n, gid), by=by, why=why)
            close_pages(tx, old, "superseded")
        tx.put_group(og)
    elif not old:
        close_pages(tx, n, "dag move")     # the 'place it in a group or cancel it' page (D-097 3)
    t["group"], t["target"] = gid, None
    event(t, "dag: moved from %s to %s" % (old_name, gid), by=by, why=why)
    tx.put_ticket(t)
    return None


def back_to_ready(tx, t, why):
    """`t` (tx.ticket's row, already set to ready) is put back to ready by a user or main decision
    (retry, tickets ready, approve): it leaves a group that is not open (pool.leave_group) and, with
    no group then, becomes the only member of a new group at the end of the chain - the group the
    opener makes for a new ticket with no open group (pool.new_group) - after the check `actl dag
    move N --to new` makes (issue #55; the decision to put it back is the main session's, D-097 3).
    Returns None, or the refusal line when that check refuses; the ticket then stays without a
    group, waiting for `actl dag move`, and gets one event saying so."""
    leave_group(tx, t)
    if t.get("group"):
        return None
    n = str(t["id"])
    bad = check(tx.data, n, why or "back to ready", to="new")
    if bad:
        event(t, "no group: %s; place it with actl dag move %s --to gK|new" % (bad, n))
        return bad
    gid = new_group(tx, [n], "opened for #%s, back to ready with no open group" % n)
    t["group"], t["target"] = gid, None
    event(t, "group: %s, back to ready with no open group" % gid)
    return None


def no_group(snap, ident):
    """True when #ident is ready and in no open group: nothing starts it until `actl dag move`
    (a ticket written before groups, with no "group" field, is adopted by the controller instead)."""
    t = snap.tickets.get(str(ident)) or {}
    return (t.get("state") == "ready" and "group" in t
            and (snap.groups.get(t.get("group") or "") or {}).get("state") != "open")


def print_place_hint(snap, ident):
    """After a CLI put #ident back to ready: the 'place it' line when it is left with no open group."""
    if no_group(snap, ident):
        print("#%s has no open group: place it with actl dag move %s --to gK|new" % (ident, ident))


def after_check(data, a, b, why, add):
    """D-099: the refusal line for putting group a after group b (add) or dropping that edge, or None.
    A group with its regression running or verified takes only an edge that leaves the chain's
    order as it is (D-144: the chain is made of edges, so an edge that only states it is welcome)."""
    if not str(why or "").strip():
        return "--reason is required and must not be blank"
    for gid in (a, b):
        if gid not in data.groups:
            return "group %s does not exist" % gid
    if a == b:
        return "%s cannot be after itself" % a
    ga, gb = data.groups[a], data.groups[b]
    if ga.get("state") in DONE:
        return "group %s is %s: its order no longer changes" % (a, ga.get("state"))
    have = chain.after_edges(data).get(a, [])
    if not add:
        if b not in have:
            return "%s is not set after %s" % (a, b)
    else:
        if b in have:
            return "%s is already set after %s" % (a, b)
        if gb.get("state") in DONE:
            return "group %s is %s: %s cannot wait for it" % (b, gb.get("state"), a)
    snap = Snapshot(copy.deepcopy(data.raw))
    edges = snap.raw["dag"].setdefault("group_after", {})
    if add:
        edges.setdefault(a, []).append(b)
    else:
        edges[a] = [x for x in edges[a] if x != b]
    loop = chain.cycle(snap)
    if loop:
        return "the group order would be a cycle: " + " -> ".join(loop)
    fixed = "has a regression running" if (ga.get("job") or {}).get("kind") == "regression" else (
        "is verified" if ga.get("state") == "verified" else None)
    if fixed and chain.order(snap) != chain.order(data):
        return ("group %s %s: its order no longer changes (the chain would be %s instead of %s)"
                % (a, fixed, ", ".join(chain.order(snap)), ", ".join(chain.order(data))))
    return None


def after_apply(tx, a, by, why, add=None, drop=None):
    """Check, then write group a after group add (or drop that edge) with an event on both groups.
    Returns the refusal line, or None when written."""
    b = add if add is not None else drop
    bad = after_check(tx.data, a, b, why, add is not None)
    if bad:
        return bad
    dag = tx.data.raw["dag"]
    edges = dag.setdefault("group_after", {})
    if add is not None:
        edges.setdefault(a, []).append(b)
    else:
        edges[a] = [x for x in edges[a] if x != b]
        if not edges[a]:
            del edges[a]
    tx.put_dag(dag)
    what = "dag: %s %s %s" % (a, "after" if add is not None else "no longer after", b)
    for gid in (a, b):
        g = tx.data.groups[gid]
        event(g, what, by=by, why=why)
        tx.put_group(g)
    return None


def chain_check(data, gids, why, ended=()):
    """D-144: the refusal line for writing the chain as `gids` (a list of group ids, first first), or
    None. It must name every group not landed or cancelled exactly once, no group may have a job
    (its order is being acted on), and it must not put a group before one its tickets depend on
    (the refusal names those dependencies; group_after edges do not count, they are rewritten).
    #83: a group in `ended` (its job's process is provably gone and the controller has not collected
    the job yet; the caller decides, dag_edit.ended_jobs) does not block a chain that keeps the same
    groups before it: the job stays on the group, and the controller collects it later in the same
    place of the chain. A chain that changes the groups before it is refused with the way out."""
    if not str(why or "").strip():
        return "--reason is required and must not be blank"
    live = chain.order(data)
    for gid in gids:
        if gid not in data.groups:
            return "group %s does not exist" % gid
        if gid not in live:
            return "group %s is %s: the chain lists only groups not landed or cancelled" % (
                gid, data.groups[gid].get("state"))
    twice = sorted({g for g in gids if gids.count(g) > 1}, key=chain._natural)
    if twice:
        return "listed more than once: " + ", ".join(twice)
    missing = [g for g in live if g not in gids]
    if missing:
        return "--set must list every group not landed or cancelled; missing: " + ", ".join(missing)
    kind = lambda g: (data.groups[g].get("job") or {}).get("kind") or "job"
    jobs = [g for g in live if data.groups[g].get("job")]
    busy = ["%s (%s)" % (g, kind(g)) for g in jobs if g not in ended]
    if busy:
        return ("a group has a job running: %s; the chain changes only while no group's job runs: wait "
                "until its process ends, then run --set again" % ", ".join(busy))
    moved = [g for g in jobs if set(live[:live.index(g)]) != set(gids[:gids.index(g)])]
    if moved:
        g = moved[0]
        return ("%s's %s job ended but the controller has not collected it yet, and this chain changes the "
                "groups before %s (now: %s; asked: %s): keep those groups before it, or start the controller "
                "so it collects the job (with doctor errors it starts nothing new), wait until %s has no job, "
                "stop the controller and run --set again" % (
                    g, kind(g), g, ", ".join(live[:live.index(g)]) or "none",
                    ", ".join(gids[:gids.index(g)]) or "none", g))
    bare = Snapshot({"dag": dict(copy.deepcopy(data.raw["dag"]), group_after={}), "tickets": data.tickets,
                     "groups": data.groups})
    rel, at = chain.waits(bare), {g: k for k, g in enumerate(gids)}
    against = []
    for b in gids:
        for a in sorted(rel[b], key=chain._natural):
            if at[a] > at[b]:
                against.append("%s before %s, but %s" % (b, a, "; ".join(chain.edge_reasons(bare, b, a))))
    if against:
        return "the order contradicts ticket dependencies: " + " | ".join(against)
    return None


def chain_apply(tx, gids, by, why, ended=()):
    """Check, then write dag.json's group_after so the chain is `gids`: each group after the one
    before it, and no other edge on those groups (an edge the new chain implies is redundant, one
    it contradicts is replaced); edges of landed or cancelled groups stay. One event per listed
    group. Group jobs are left as they are (`ended`: chain_check). Returns the refusal line, or None
    when written."""
    bad = chain_check(tx.data, gids, why, ended)
    if bad:
        return bad
    dag = tx.data.raw["dag"]
    edges = dag.setdefault("group_after", {})
    for k, gid in enumerate(gids):
        if k:
            edges[gid] = [gids[k - 1]]
        else:
            edges.pop(gid, None)
    tx.put_dag(dag)
    what = "dag: chain set: %s" % ", ".join(gids)
    for gid in gids:
        g = tx.data.groups[gid]
        event(g, what, by=by, why=why)
        tx.put_group(g)
    return None


def replace(tx, n, by, why, part):
    """Apply an opener's 'dag' part {'depends_on': [ids], 'group': gid | 'new'} (each key optional;
    depends_on replaces the whole list) to #n through `tx`, as single apply() steps without the
    'mentions #M' refusal: drops, then the move, then adds, so no step sees an edge or group the
    result lacks. Raises Refused with the first refusal line; run it on a Dry first so a refusal
    writes nothing."""
    n = str(n)
    if not isinstance(part, dict) or set(part) - {"depends_on", "group"}:
        raise Refused("'dag' must be an object with only 'depends_on' and 'group'")
    want, group = part.get("depends_on"), part.get("group")
    if want is not None and (not isinstance(want, list)
                             or not all(isinstance(d, (str, int)) and not isinstance(d, bool) for d in want)):
        raise Refused("'dag'.'depends_on' must be a list of ticket ids")
    if group is not None and not isinstance(group, str):
        raise Refused("'dag'.'group' must be an open group id or 'new'")
    bad = _ticket_refusal(tx.data, n, why)
    if bad:
        raise Refused(bad)
    steps = []
    if want is not None:
        want = list(dict.fromkeys(str(d) for d in want))
        have = dagmod.deps(tx.data.dag, n)
        steps += [{"drop": d} for d in have if d not in want]
    if group is not None and group != (tx.data.tickets.get(n) or {}).get("group"):
        steps.append({"to": group})
    if want is not None:
        steps += [{"add": d} for d in want if d not in have]
    for step in steps:
        bad = apply(tx, n, by, why, mentions=False, **step)
        if bad:
            raise Refused(bad)
