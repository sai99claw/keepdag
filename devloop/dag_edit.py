#!/usr/bin/env python3
"""dag_edit : the main session changes a ready ticket's dependencies or group (D-096), or the group order (D-099).

    python3 devloop/dag_edit.py dep N --add M --reason "..." [--by NAME]    # N waits for M
    python3 devloop/dag_edit.py dep N --drop M --reason "..." [--by NAME]
    python3 devloop/dag_edit.py move N --to gK|new --reason "..." [--by NAME]
    python3 devloop/dag_edit.py after gA --add gB --reason "..." [--by NAME]  # group gA comes after gB
    python3 devloop/dag_edit.py after gA --drop gB --reason "..." [--by NAME]
    python3 devloop/dag_edit.py chain                                       # print the chain and its gaps
    python3 devloop/dag_edit.py chain --set gA,gB,... --reason "..." [--by NAME]   # D-144: rewrite it

One pool write (core/dagedit.py checks it on the data it reads); the last stdout line is the group
chain after the change. A refusal is one stderr line, exit 2, nothing written. CLI only (`actl dag`).
`chain` alone writes nothing: it prints `chain: gA (state), ...` and `gaps: gA -> gB, ...` (neighbours
no edge links, core/chain.linear; `gaps: none` when edges decide the whole chain). `chain --set` must
list every group not landed or cancelled and is refused while the controller runs (its
controller.lock is held) or any group's job runs. A job whose process is provably gone (ended_jobs)
does not block a chain that keeps the same groups before its group (#83); the job stays on the group
for the controller to collect.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import chain, dagedit, inflight, osx, ticketlock  # noqa: E402
from core.config import Config, pool_for  # noqa: E402


def controller_running(cfg):
    """True when <worktree_root>/controller.lock holds a stamp that is not dead (board_data.controller_alive)."""
    try:
        lock = osx.read_json(os.path.join(cfg.worktree_root, "controller.lock"))
    except osx.OSFailure:
        return False
    return isinstance(lock, dict) and not osx.stamp_dead(lock)


def ended_jobs(cfg, snap):
    """#83: the groups whose job's process is provably gone, though the controller has not collected
    the job: its stamp is dead with no grace (another host's stamp never counts as dead here), a fixer
    or merge job's group fixer lock is free (#70: a fixer holding it lives, whatever the stamp says),
    no live record of the group's job kind is left in runs/live (a process that ends normally
    removes its own; a leftover one means it was stopped hard, so we do not guess), and no live
    record of the group still runs (an agent the job started may outlive a job stopped hard)."""
    left = set()
    for _name, rec in inflight.records(cfg):
        left.add((rec.get("group"), rec.get("kind")))
        if inflight.status(rec) == "running":
            left.add((rec.get("group"), None))
    out = set()
    for gid, g in snap.groups.items():
        job = g.get("job")
        if not isinstance(job, dict):
            continue
        stamp = job.get("stamp")
        if not isinstance(stamp, dict) or not osx.stamp_dead(stamp):
            continue
        if job.get("kind") in ("fixer", "merge") and ticketlock.fixer_held(cfg, gid):
            continue
        if (gid, job.get("kind")) in left or (gid, None) in left:
            continue
        out.add(gid)
    return out


def show_chain(cfg):
    """`actl dag chain` without --set: the chain and its gaps; exit 0."""
    snap = pool_for(cfg).snapshot()
    order = chain.order(snap)
    print("chain: " + (", ".join("%s (%s)" % (g, snap.groups[g].get("state")) for g in order) or "none"))
    gaps = chain.linear(snap)
    print("gaps: " + (", ".join("%s -> %s" % pair for pair in gaps) if gaps else "none"))
    return 0


def set_chain(cfg, args):
    gids = [g.strip() for g in args.set.split(",") if g.strip()]
    if controller_running(cfg):
        print("dag: the controller is running (controller.lock): stop it before actl dag chain --set",
              file=sys.stderr)
        return 2
    out = {}

    def write(tx):
        out["refused"] = dagedit.chain_apply(tx, gids, args.by, args.reason, ended=ended_jobs(cfg, tx.data))
        out["chain"] = chain.order(tx.data)
    pool_for(cfg).update(write, "dag: chain set (%s)" % args.by)
    if out["refused"]:
        print("dag: %s" % out["refused"], file=sys.stderr)
        return 2
    print("chain set")
    print("chain: " + ", ".join(out["chain"]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("dep")
    p.add_argument("id")
    one = p.add_mutually_exclusive_group(required=True)
    one.add_argument("--add")
    one.add_argument("--drop")
    p.add_argument("--reason", default=None)
    p.add_argument("--by", default="main-session")
    p = sub.add_parser("move")
    p.add_argument("id")
    p.add_argument("--to", required=True)
    p.add_argument("--reason", default=None)
    p.add_argument("--by", default="main-session")
    p = sub.add_parser("after")
    p.add_argument("id")
    one = p.add_mutually_exclusive_group(required=True)
    one.add_argument("--add")
    one.add_argument("--drop")
    p.add_argument("--reason", default=None)
    p.add_argument("--by", default="main-session")
    p = sub.add_parser("chain")
    p.add_argument("--set", default=None)
    p.add_argument("--reason", default=None)
    p.add_argument("--by", default="main-session")
    args = ap.parse_args(argv)
    if args.cmd == "chain":
        try:
            cfg = Config()
            return set_chain(cfg, args) if args.set is not None else show_chain(cfg)
        except osx.OSFailure as exc:
            print("dag: %s" % str(exc).replace("\n", " "), file=sys.stderr)
            return 2
    change = ({"to": args.to} if args.cmd == "move" else
              {"add": args.add} if args.add is not None else {"drop": args.drop})
    out = {}

    def write(tx):
        if args.cmd == "after":
            out["refused"] = dagedit.after_apply(tx, args.id, args.by, args.reason, **change)
        else:
            out["refused"] = dagedit.apply(tx, args.id, args.by, args.reason, **change)
        out["chain"] = chain.order(tx.data)
    try:
        pool = pool_for(Config())
        if args.cmd == "after":
            what = "after %s" % args.add if args.add is not None else "no longer after %s" % args.drop
        else:
            what = ("moved to %s" % args.to if args.cmd == "move" else
                    "depends on #%s" % args.add if args.add is not None else "no longer depends on #%s" % args.drop)
        subject = args.id if args.cmd == "after" else "#" + args.id
        pool.update(write, "dag: %s %s (%s)" % (subject, what, args.by))
    except osx.OSFailure as exc:
        print("dag: %s" % str(exc).replace("\n", " "), file=sys.stderr)
        return 2
    if out["refused"]:
        print("dag: %s" % out["refused"], file=sys.stderr)
        return 2
    print("%s %s" % (subject, what))
    print("chain: " + ", ".join(out["chain"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
