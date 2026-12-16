"""A ticket's 'merged' write, and the check that its code already reached its target.

The issuer moves the target (int/gK) to t/<N>'s head first and writes 'merged' after. An issuer
stopped between the two (SIGTERM: ticket_issuer.release; gone: the controller's _release_orphan)
must not put the ticket back to ready while its commits sit in the target: that code would land
under a ticket that runs again (audit F2)."""

from .gitx import Git
from .pool import FROZEN_STATES, event, frozen_refusal


def record(t, target, costs=(), sha=None, **detail):
    """The merged write on ticket `t`: the issuer's normal one (Issuer._merged) and the recovered
    one after a stop; `detail` goes on the 'merged' event. `sha` (#93): the head the target was
    moved to (the recovered write: t/<N>'s head found in the target), kept as `merged_sha`."""
    t["state"], t["run"], t["feedback"] = "merged", None, []
    if sha:
        t["merged_sha"] = sha
    t.pop("handoff", None)
    t.setdefault("cost", []).extend(costs)
    if "approval_pending" in t:
        t["approval_pending"] = False   # end_approval: the approved change merged
    event(t, "merged", target=target, **detail)
    return t


def in_target(repo, t):
    """True when t/<N>'s head moved past the target sha its last round started on (branch_base,
    written by rebase_round before any agent) and is contained in the ticket's target. A branch
    with nothing of its own since that start is never taken as merged."""
    target, branch = t.get("target"), "t/%s" % t.get("id")
    base = (t.get("branch_base") or {}).get(branch)
    if not target or not base:
        return False
    head, tip = repo.sha("refs/heads/" + branch), repo.sha("refs/heads/" + target)
    if not head or not tip or not repo.sha(base):
        return False
    if repo.is_ancestor(head, base):
        return False
    return repo.is_ancestor(head, tip)


def missing(repo, tickets, sha):
    """#93: the tickets (dicts, in the order given) whose code is not in commit `sha`, as
    (id, merged_sha): merged_sha not an ancestor of (or equal to) `sha` (an unknown sha counts as
    missing), or (id, None) for a ticket merged before merged_sha was recorded whose t/<N> is not
    in its target (in_target; callers pass the target's head as `sha`). [] when all are present."""
    lost = []
    for t in tickets:
        got = t.get("merged_sha")
        if got:
            if not repo.is_ancestor(got, sha):
                lost.append((t.get("id"), got))
        elif not in_target(repo, t):
            lost.append((t.get("id"), None))
    return lost


def missing_lines(lost):
    """One page line per (id, merged_sha) of missing()."""
    return ["#%s merged_sha %s" % (i, s[:12]) if s else
            "#%s merged_sha none (merged before merged_sha was recorded; t/%s is not in its target)" % (i, i)
            for i, s in lost]


def landed_losses(repo, tickets, main_sha):
    """#93, for actl doctor: over the `landed` tickets of `tickets` (dicts), (lost, uncheckable,
    checked): lost = [(id, sha12, "merged_sha" | "t/<id>")] whose merged_sha, else t/<N>'s head, is
    not reachable from `main_sha`; uncheckable = ids with neither; checked = how many were checked.
    main's history and the t/ branches are read once each, not once per ticket."""
    landed = [t for t in tickets if t.get("state") == "landed"]
    if not landed:
        return [], [], 0
    reach = set(repo.out("rev-list", main_sha).split())
    heads = {}
    for line in repo.out("for-each-ref", "--format=%(refname) %(objectname)", "refs/heads/t/").splitlines():
        ref, _, obj = line.partition(" ")
        heads[ref[len("refs/heads/"):]] = obj
    lost, uncheckable, checked = [], [], 0
    for t in landed:
        ident = t.get("id")
        sha, where = t.get("merged_sha"), "merged_sha"
        if not sha:
            where = "t/%s" % ident
            sha = heads.get(where)
        if not sha:
            uncheckable.append(ident)
            continue
        checked += 1
        if sha not in reach:
            lost.append((ident, sha[:12], where))
    return lost, uncheckable, checked


def refusal(root, ident, t, to_state):
    """pool.frozen_refusal for ticket `t` going to `to_state`, its code checked against its target
    in the project repo at `root` (None: not checked) when it is not frozen already: a ticket
    whose 'merged' write was lost after its target moved is refused cancel and ready as a merged
    one is (its commits land with the group either way)."""
    state = t.get("state")
    held = bool(root) and state not in FROZEN_STATES and in_target(Git(root), t)
    return frozen_refusal(ident, state, to_state, t.get("group"), in_target=held)
