"""What a ticket or group left undone waits for: the lines of the idle page (and of stderr)."""

import time

from core import chain, cooldown, osx
from core import dag as dagmod
from core.config import Config, aggressive_parallel_now

from .common import _first_line
from .dispatch import DispatchMixin


def _config_or_none():
    """Config() of the project this process runs in, or None when it cannot be read."""
    try:
        return Config()
    except osx.OSFailure:
        return None


held_part = cooldown.held_part


def ready_waits(snap, ident, group=None, main_wait=None):
    """The texts a ready ticket's idle line lists after 'waits for: ': one per dependency that is not
    landed, then (only with `group`, `main_wait` and a landed dependency) main_wait(group) when not None."""
    waits = []
    for d in dagmod.deps(snap.dag, ident):
        dt = snap.tickets.get(d)
        if dt is None:
            waits.append("#%s missing" % d)
        elif dt.get("state") == "landed":
            continue
        elif dt.get("state") == "merged":
            g = snap.groups.get(dt.get("group") or "") or {}
            waits.append("#%s merged in %s (%s)" % (d, dt.get("group") or "?", g.get("state") or "missing"))
        else:
            waits.append("#%s %s" % (d, dt.get("state")))
    if group and main_wait and any((snap.tickets.get(d) or {}).get("state") == "landed"
                                   for d in dagmod.deps(snap.dag, ident)):
        extra = main_wait(group)
        if extra is not None:
            waits.append(extra)
    return waits


def idle_lines(snap, cfg=None, now=None, main_wait=None, parallel=None):
    """What each ticket or group left undone waits for, one line each (empty = nothing left).
    Tickets in numeric id order, then groups in chain.sequence order; landed, cancelled and merged
    tickets and landed or cancelled groups get no line. A held ticket (Controller.held, with `cfg`'s
    chains, else Config() read here, and the cooldown file at `now`) gets its held line. A ready
    ticket of an open group that waits for its turn in the chain (#66: `parallel` false, or None and
    devloop.aggressive_parallel false in `cfg`'s board/config.json, else in Config()'s) gets
    '#N ready, waits for gM to land before gK starts its tickets (...)', gM being
    chain.start_wait, then '; also waits for: ...' with what else it waits for."""
    out = []
    now = time.time() if now is None else now
    found = {}

    def cfg_once():
        if "cfg" not in found:
            found["cfg"] = cfg if cfg is not None else _config_or_none()
        return found["cfg"]

    def held_recs(ident):
        if ident not in found:
            found[ident] = DispatchMixin.held(snap.tickets[ident], cfg_once(), now)
        return found[ident]

    def turn_wait(t):
        """#66: the group a ready ticket's open group waits for before it starts tickets, or None."""
        gid = t.get("group") or ""
        if (t.get("state") != "ready" or (snap.groups.get(gid) or {}).get("state") != "open"
                or parallel is True or found.get("parallel") is True):
            return None
        wait = chain.start_wait(snap, gid)
        if wait is not None and "parallel" not in found:
            loaded = cfg_once() if parallel is None else None
            found["parallel"] = (parallel if parallel is not None
                                 else True if loaded is None else aggressive_parallel_now(loaded))
        return None if wait is None or found["parallel"] else wait
    for ident in sorted(snap.tickets, key=dagmod._order_key):
        t = snap.tickets[ident]
        state, turn = t.get("state"), turn_wait(t)
        if state == "stuck":
            stuck = t.get("stuck") or {}
            out.append("#%s stuck (%s): %s" % (ident, stuck.get("reason") or "?", _first_line(stuck.get("text"))))
        elif state == "ready" and "group" in t and (snap.groups.get(t.get("group") or "") or {}).get("state") != "open":
            out.append("#%s ready, has no open group: waits for the main session to place it (actl dag move %s --to gK|new)"
                       % (ident, ident))
        elif turn is not None:
            waits = ready_waits(snap, ident, snap.groups.get(t.get("group") or ""), main_wait)
            out.append("#%s ready, waits for %s to land before %s starts its tickets (devloop.aggressive_parallel "
                       "is false)%s" % (ident, turn, t.get("group"),
                                        "; also waits for: " + ", ".join(waits) if waits else ""))
        elif state == "ready" and t.get("parked") and held_recs(ident):
            out.append("#%s ready, held until a %s command is free: %s"
                       % (ident, t["parked"]["role"], "; ".join(held_part(a, r) for a, r in held_recs(ident))))
        elif state == "ready":
            waits = ready_waits(snap, ident, snap.groups.get(t.get("group") or ""), main_wait)
            out.append("#%s ready, waits for: %s" % (ident, ", ".join(waits) or "nothing found"))
    for gid in chain.sequence(snap):
        g = snap.groups[gid]
        state = g.get("state")
        calm = (g.get("release_queued") or {}).get("calm_until")
        if state == "landed" and calm is not None and not g.get("job"):
            out.append("%s waits for the machine to calm down before its release runs once more "
                       "(devloop.max_load_per_cpu; gives up waiting at %s)" % (
                           gid, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(calm))))
        if state == "stuck":
            history = g.get("history") or []
            out.append("%s stuck: %s" % (gid, history[-1].get("event", "") if history else ""))
        elif g.get("paused") and state not in ("landed", "cancelled"):
            mark = g["paused"]
            out.append("%s paused (%s): %s" % (gid, mark.get("reason") or "?", _first_line(mark.get("text"))))
        elif state == "open":
            held = [i for i in g.get("members") or [] if (snap.tickets.get(i) or {}).get("state") == "stuck"
                    and snap.tickets[i].get("group") == gid and chain.stuck_holds(snap, i, gid)]
            if held:
                out.append("%s waits for the decision on #%s" % (gid, ", #".join(held)))
            if g.get("merge_wait"):   # #75
                out.append("%s waits for the main session: main %s did not merge into %s before its tickets start "
                           "(see its page; actl tickets ready %s [--note ...] merges it again)"
                           % (gid, str(g["merge_wait"])[:12], g.get("branch"), gid))
        chain_order, earlier = chain.order(snap), chain.waits_for(snap, gid)
        if earlier is not None:
            out.append("%s waits for %s to land (place %d in the chain)" % (gid, earlier, chain_order.index(gid) + 1))
    return out
