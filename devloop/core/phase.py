"""phase : the project phase (D-114) and what each phase runs.

    explore  main session, opener, worker and DAG: no verifier (no red check), no reviewer, no
             regression, no fixer, no memory consolidation (lessons are still collected); a group
             whose tickets are all merged lands without a regression, and its release is held
             (`actl tickets release gN` releases one group by hand)
    iterate  the full loop (the default)
    stable   iterate plus every ticket reviewed, agents run sandboxed ("auto") when
             devloop.sandbox is unset, and the release runs devloop.release_stages when it is set
             (core/release.py); more gates to come (see rules())

Never relaxed in any phase: hard_block, main only moves through the controller, web text is data.
Not a phase switch: devloop.aggressive_parallel (#66, whether later groups start tickets before
earlier ones land) keeps its board/config.json value in every phase.

Where the phase lives: devloop.phase in board/config.json is the starting phase; `actl phase set`
(devloop/phase_switch.py) writes the pool record phase.json, which wins once it exists:

    {"phase": "explore"|"iterate"|"stable", "at": stamp, "by": name|null, "reason": text,
     "history": [{"at", "from", "to", "by", "reason"}, ...]}

The pool is read on every controller tick, so a switch takes effect at the next tick without a
restart and without an edit of the project's committed config. Callers ask rules(cfg, snap) for
the switches below instead of comparing phase names.
"""

import collections

from . import osx

PHASES = ("explore", "iterate", "stable")
DEFAULT = "iterate"
RECORD = "phase.json"
LABELS = {"explore": "需求探索期", "iterate": "快速迭代期", "stable": "穩定運行期"}

Rules = collections.namedtuple("Rules", [
    "phase",            # the phase these rules are for
    "verifier",         # tickets get a verifier and a red check (when the ticket asks for one)
    "reviewer",         # complex tickets get the reviewer
    "reviewer_all",     # every ticket gets the reviewer (stable)
    "regression",       # a group runs the regression before it lands
    "fixer",            # a red regression or a main conflict starts auto_fixer
    "consolidate",      # the controller starts memory_keeper for due lessons
    "release_auto",     # landing runs devloop.release (else the release is held)
    "user_gate",        # a green group waits for the user's yes before it lands (stable, not yet)
    "sandbox_default",  # agents run sandboxed ("auto") when devloop.sandbox is unset (stable)
    "release_stages",   # the release runs devloop.release_stages when set (stable)
    "flaky_gate",       # a flaky case opens a fix ticket and holds the landing (stable, not yet)
    "daily_cap",        # a daily spending cap stops new agents (stable, not yet)
])

ITERATE = Rules("iterate", verifier=True, reviewer=True, reviewer_all=False, regression=True, fixer=True,
                consolidate=True, release_auto=True, user_gate=False, sandbox_default=False,
                release_stages=False, flaky_gate=False, daily_cap=False)
EXPLORE = ITERATE._replace(phase="explore", verifier=False, reviewer=False, regression=False, fixer=False,
                           consolidate=False, release_auto=False)
STABLE = ITERATE._replace(phase="stable", reviewer_all=True, sandbox_default=True,
                          release_stages=True)


def record(snap):
    """The pool's phase record (a dict) of a snapshot, or None when there is none or it is unusable."""
    rec = (getattr(snap, "raw", None) or {}).get("phase")
    return rec if isinstance(rec, dict) and rec.get("phase") in PHASES else None


def current(cfg, snap=None):
    """The phase in force: the pool record's when there is one, else devloop.phase."""
    rec = record(snap) if snap is not None else None
    if rec is not None:
        return rec["phase"]
    value = (getattr(cfg, "values", None) or {}).get("phase")
    return value if value in PHASES else DEFAULT


def rules(cfg, snap=None):
    """What runs in the phase in force (current(cfg, snap)).

    stable is iterate with reviewer_all on (every ticket gets the reviewer, not only complex ones),
    sandbox_default on (core/sandbox.py runs an unset devloop.sandbox as "auto") and release_stages
    on (core/release.py runs devloop.release_stages, when set, instead of devloop.release).
    TODO (D-114 item 3, later changes; each switch stays False until it takes effect): user_gate
    (a green group lands only after `actl tickets ready gN`), flaky_gate (a flaky case's fix
    ticket must land before the group lands) and daily_cap (devloop.daily_cost_cap_usd stops new
    agents for the day)."""
    name = current(cfg, snap)
    if name == "explore":
        return EXPLORE
    if name == "stable":
        return STABLE
    return ITERATE


def describe(cfg, snap=None):
    """One line: the phase in force and where it comes from."""
    name, rec = current(cfg, snap), record(snap) if snap is not None else None
    if rec is None:
        return "%s (%s; devloop.phase in board/config.json)" % (name, LABELS[name])
    return "%s (%s; set %s by %s: %s)" % (name, LABELS[name], rec.get("at"),
                                          rec.get("by") or "-", rec.get("reason") or "-")


def set_phase(tx, cfg, new, reason, by=None):
    """Inside the caller's change(tx): write phase.json with `new` in force. Returns (old, new, at).
    Raises osx.OSFailure (nothing written) for an unknown phase, an empty reason, or the phase
    already in force."""
    if new not in PHASES:
        raise osx.OSFailure("unknown phase %r; phases are %s" % (new, ", ".join(PHASES)))
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason:
        raise osx.OSFailure("--reason is required: say why the phase changes")
    old = current(cfg, tx.data)
    if old == new:
        raise osx.OSFailure("the phase is already %s" % new)
    by = by.strip() if isinstance(by, str) and by.strip() else None
    at = osx.now()
    rec = dict(tx.data.raw.get("phase") or {})
    rec.update(phase=new, at=at, by=by, reason=reason)
    rec["history"] = list(rec.get("history") or []) + [{"at": at, "from": old, "to": new, "by": by,
                                                         "reason": reason}]
    tx.write(RECORD, rec)
    return old, new, at
