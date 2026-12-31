#!/usr/bin/env python3
"""memory_keeper --layer role|model|project --name N : consolidate one memory file.

Started only by ticket_controller, one at a time. A consolidator agent reads the file and the
lessons waiting for it and writes the whole file again (D-013: not one session deleting alone -
the consolidator is the configured higher model). The lessons it was shown are removed; ones
that arrived meanwhile stay for next time. With no lesson waiting the file is re-weighed as it
stands, but only when devloop.memory_reweigh_days says it is due (else nothing runs). Lines the
consolidator hands in under "moved" are queued as lessons for the memory file they belong to; lessons
it lists under "checks" (a program could enforce them) go on one page for the main session (D-178). The attempt is recorded either way, so a failing
consolidation is retried after 24 hours, not in a loop.

The file is written in the memory folder (devloop.memory, through memory.write_files); the
record of the run (memory/state.json, memory/discussions/) and the lessons stay in the pool.

One keeper per project (#49): the keeper holds the flock <worktrees>/memory-keeper.lock from its
start until it exits and refuses to run (exit 2) while another keeper holds it. The controller
records the keeper it started in memory/state.json 'job'; at every wait step (a quota wait's poll)
a keeper that this record no longer names (cleared, or replaced by another controller's keeper)
stops its agent and exits 5, writing nothing. A consolidator chain parked only by no_credit or
needs_login records is not waited for (agents.start quota_waits_only): the attempt is recorded as
failed with the records it met ('parked'), the lessons stay and the controller starts a keeper
again after the usual 24 hours.

Exit: 0 consolidated · 1 the consolidator's hand-in was unusable or the file could not be written (lessons kept) · 2 refused (also: another keeper holds the lock) · 3 the chain is parked by no_credit / needs_login records (lessons kept) · 5 no longer the recorded keeper · 6 (D-147) the consolidator's prompt is abnormally large (over devloop.prompt_max_bytes, or no command of its chain takes it): no agent ran, the attempt is recorded with "too_large" (not as a failure), the lessons stay, one decision page for the main session · 4 interrupted by SIGTERM/SIGINT (the running agent is stopped; the attempt is
recorded in memory/state.json 'runs' with interrupted true, the lessons stay queued and the 24-hour wait does not start).
"""

import argparse
import json
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import agents, osx, phase, promptsize, ticketlock  # noqa: E402
from core import cooldown, memory, pages  # noqa: E402
from core.config import Config, pool_for  # noqa: E402
from core.pool import page_in  # noqa: E402


class NotRecorded(Exception):
    """memory/state.json 'job' no longer names this keeper (#49)."""


GRACE_SECONDS = 120   # the controller writes the job record right after the keeper starts


def recorded_check(pool, began=None):
    """A wait_check that raises NotRecorded once memory/state.json 'job' does not name this process
    (no job at all counts only after GRACE_SECONDS from `began`); an unreadable file passes."""
    began = time.time() if began is None else began

    def check():
        try:
            state = osx.read_json(os.path.join(pool.path, "memory", "state.json"), {})
        except osx.OSFailure:
            return
        job = state.get("job") if isinstance(state, dict) else None
        if not job and time.time() - began < GRACE_SECONDS:
            return
        pid = ((job or {}).get("stamp") or {}).get("pid") if isinstance(job, dict) else None
        if pid != os.getpid():
            raise NotRecorded("memory/state.json job names %s, not this keeper (pid %d)" % (
                "pid %s" % pid if pid else "no keeper", os.getpid()))
    return check


class PromptTooLarge(Exception):
    """discuss(): a second-model agent's prompt is abnormally large (D-147); `record` is
    core/promptsize.py's record, `role` the agent that did not start."""

    def __init__(self, record, role):
        super().__init__("%s prompt too large" % role)
        self.record, self.role = record, role


def _run(cfg, cur, role, prompt, cwd, run_dir, on_quota=None, check=None, rules=None):
    """agents.run, but the Pending stays in `cur` while the agent runs so a signal can stop it.
    `on_quota` (quota_hook) makes a run whose last command hit the usage limit wait for the reset;
    a chain parked only by no_credit / needs_login records raises agents.LongWait instead (#49).
    `check` is the Pending's wait_check (recorded_check); `rules` the phase's rules (the sandbox)."""
    p = agents.start(cfg, role, prompt, cwd, run_dir, cfg.agent_timeout_seconds, on_quota=on_quota,
                     wait_check=check, quota_waits_only=True, rules=rules)
    cur[:] = [p]
    return p.finish()


def quota_hook(pool, path, costs):
    """agents.start's on_quota for every agent of a consolidation: before the wait the run's row
    (outcome "quota") goes into `costs`, so it lands in the run's entry before the next row, and
    memory/state.json gets "waiting" (with `path`); after the wait "waiting" goes."""
    def on_quota(phase, row=None, until=None, text=None):
        if phase == "wait":
            if row is not None:           # None: every command was cooling, nothing ran
                costs.append(row)
            mark = {"reason": "quota", "path": path, "since": osx.now(),
                    "until": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(until)),
                    "text": (text or "")[:200]}

            def change(tx):
                state = dict(tx.data.memory_state or {})
                state["waiting"] = mark
                tx.write("memory/state.json", state)
            pool.update(change, "memory: consolidating %s waits for quota" % path)
        else:
            _drop_waiting(pool, "memory: consolidating %s - quota wait over" % path)
    return on_quota


def _drop_waiting(pool, message):
    def change(tx):
        state = dict(tx.data.memory_state or {})
        if "waiting" in state:
            state.pop("waiting")
            tx.write("memory/state.json", state)
    pool.update(change, message)


def _stop_all(cur, costs):
    for p in list(cur):
        row = p.stop()
        if row is None and p.hand is not None:
            row = p.hand.cost
        if row is not None and not any(row is c for c in costs):
            costs.append(row)


def keep(cfg, pool, layer, name, cur=None, check=None):
    """Returns the exit code. `cur` (a list) holds the running agent's Pending; `check` (main
    passes recorded_check) is called at every wait step."""
    cur = [] if cur is None else cur
    costs = []
    path = memory.rel(layer, name)
    rows = memory.pending(pool.snapshot(), layer, name)
    try:
        return _keep(cfg, pool, layer, name, cur, costs, check)
    except NotRecorded as exc:
        _stop_all(cur, costs)
        print("memory_keeper: %s: exiting, the lessons stay" % exc, file=sys.stderr)
        return 5
    except agents.LongWait as exc:
        if exc.row is not None and not any(exc.row is c for c in costs):
            costs.append(exc.row)
        _stop_all(cur, costs)
        parked = exc.parked

        def parked_change(tx):
            state = dict(tx.data.memory_state or {})
            state.pop("waiting", None)
            state.setdefault("last", {})[path] = osx.now()
            state.setdefault("runs", []).append({"path": path, "at": osx.now(), "ok": False, "parked": parked,
                                                 "lessons": len(rows), "cost": costs})
            del state["runs"][:-50]
            tx.write("memory/state.json", state)
        pool.update(parked_change, "memory: consolidating %s - every consolidator command is parked" % path)
        print("memory_keeper: every %s command is parked (%s): not waiting; the lessons stay" % (
            exc.role, "; ".join(cooldown.part(p["command"], p["state"], p["until"]) for p in parked)),
            file=sys.stderr)
        return 3
    except agents.Interrupted:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        _stop_all(cur, costs)

        def change(tx):
            state = dict(tx.data.memory_state or {})
            state.pop("waiting", None)
            state.setdefault("runs", []).append({"path": path, "at": osx.now(), "ok": False, "interrupted": True,
                                                 "lessons": len(rows), "cost": costs})
            del state["runs"][:-50]
            tx.write("memory/state.json", state)
        try:
            pool.update(change, "memory: consolidating %s interrupted" % path)
        except osx.OSFailure as exc:
            print("memory_keeper: could not record the interrupted run: %s" % exc, file=sys.stderr)
        return 4


def _keep(cfg, pool, layer, name, cur, costs, check=None):
    snap = pool.snapshot()
    path = memory.rel(layer, name)
    rows = memory.pending(snap, layer, name)
    if not rows and not memory.reweigh_due(cfg, snap, path):
        return 0
    run_dir = cfg.runs_dir("memory", "%s-%s-%s" % (layer, memory._safe(name), osx.now().replace(":", "")))
    reweigh = "" if rows else (
        "No lesson waits for this file: it was not consolidated for devloop.memory_reweigh_days (%s "
        "days), so this run re-weighs the file as it stands." % cfg.values.get("memory_reweigh_days"))
    values = {
        "layer": layer, "name": name, "path": path, "file": memory.file_path(cfg, path),
        "current": memory.read(cfg, path) or memory.seed_text(cfg, layer, name),
        "lessons": json.dumps([{"text": r.get("text"), "source": r.get("source"), "at": r.get("at")}
                               for r in rows.values()], indent=2, ensure_ascii=False),
        "result_path": os.path.join(run_dir, "result.json"),
        "loop_readme": os.path.join(cfg.home, "devloop", "README.md"),
        "contract_path": os.path.join(cfg.home, "devloop", "prompts", "consolidator.md"),
        "peer_notes": "",
        "readers": memory.readers_section(cfg, layer, name, snap),
        "reader_prompts": ", ".join(memory.prompt_paths(cfg, layer, name)) or "(none)",
        "reweigh": reweigh,
        "proposed_checks": memory.checks_section(snap, path),
        "memory": agents.MEMORY_MARK,
    }
    hook = quota_hook(pool, path, costs)
    rules = phase.rules(cfg, snap)
    hand = _run(cfg, cur, "consolidator", agents.render("consolidator.md", values), pool.path, run_dir, hook,
                check, rules=rules)
    if hand.cost is not None:
        costs.append(hand.cost)
    cur.clear()
    if hand.too_large is not None:
        return too_large(pool, path, rows, costs, hand.too_large)
    text = (hand.result or {}).get("text") if hand.kind == "memory" else None
    moved_from = hand
    discussion = None
    if cfg.unlimited_tokens and isinstance(text, str) and text.strip():
        try:
            text, discussion, _, moved_from = discuss(cfg, pool, values, text, run_dir, costs, cur, hand, check,
                                                         rules=rules)
        except PromptTooLarge as exc:
            return too_large(pool, path, rows, costs, exc.record, exc.role)
    ok = isinstance(text, str) and text.strip()
    stamp = osx.now()
    moved = memory.moved_rows((moved_from.result or {}).get("moved"), layer, name,
                              "moved by the consolidation of %s at %s" % (path, stamp)) if ok else []
    checks = memory.check_rows((moved_from.result or {}).get("checks"), snap, path) if ok else []
    problem = None
    if ok:
        try:
            memory.write_files(cfg, pool, {path: text.rstrip() + "\n"},
                               "memory: %s %s (%d lessons)" % ("consolidate" if rows else "re-weigh",
                                                               path, len(rows)))
        except osx.OSFailure as exc:
            ok, problem = False, "cannot write %s: %s" % (path, exc)

    def change(tx):
        state = dict(tx.data.memory_state or {})
        state.pop("waiting", None)
        state.setdefault("last", {})[path] = osx.now()
        state.setdefault("runs", []).append({"path": path, "at": osx.now(), "ok": bool(ok),
                                             "lessons": len(rows), "moved": len(moved), "checks": len(checks) if ok else 0,
                                             "cost": costs})
        del state["runs"][:-50]
        if ok and checks:
            state["checks"] = (memory.proposed_checks(tx.data) + checks)[-memory.CHECKS_KEPT:]
        tx.write("memory/state.json", state)
        if discussion:
            tx.write_text("memory/discussions/%s-%s-%s.md" % (
                osx.now().replace(":", ""), layer, memory._safe(name)), discussion)
        if ok:
            for key in rows:
                tx.delete("memory/inbox/%s.json" % key)
            prefix = "moved-%s-%s-%s" % (stamp.replace(":", ""), layer, memory._safe(name))
            for i, row in enumerate(moved):
                tx.write("memory/inbox/%s-%02d.json" % (prefix, i), row)
            if checks:
                page_in(tx, "decision", path, memory.checks_page(path, checks), audience=pages.MAIN, **pages.ask(
                    "Which of these %d lesson(s) of %s should become a check?" % (len(checks), path),
                    [pages.option("ack", "nothing is opened by this page; open tickets for the ones worth it")],
                    "a check cannot be forgotten and costs no prompt tokens"))
    pool.update(change, "memory: consolidated %s (%d lessons%s)%s" % (
        path, len(rows), ", %d moved" % len(moved) if moved else "", "" if ok else " - failed"))
    if not ok:
        print("memory_keeper: %s" % (problem or hand.problem() or "hand-in has no \"text\""), file=sys.stderr)
        return 1
    return 0


PROMPT_TOO_LARGE = 6


def too_large(pool, path, rows, costs, record, role="consolidator"):
    """D-147: the consolidator's prompt is abnormally large or no command of its chain can take it:
    no agent ran. The attempt is recorded, not as a failure (a run entry with "too_large", "ok"
    null), the lessons stay queued, 'last' is set so the controller does not start a keeper for this
    file again at once (the usual MIN_GAP), and one decision page for the main session (audience
    "main", core/promptsize.py; not written again while an unread one is in the inbox). Returns
    PROMPT_TOO_LARGE."""
    where = "memory file %s" % path
    text = promptsize.page_text(record, role, where,
                                "No %s ran; the %d lesson(s) stay queued and the attempt is not "
                                "counted as a failure. The controller tries this file again after the usual "
                                "gap; this page is not written again while it is unread." % (role, len(rows)))

    def change(tx):
        state = dict(tx.data.memory_state or {})
        state.pop("waiting", None)
        state.setdefault("last", {})[path] = osx.now()
        state.setdefault("runs", []).append({"path": path, "at": osx.now(), "ok": None, "too_large": record,
                                             "lessons": len(rows), "cost": costs})
        del state["runs"][:-50]
        tx.write("memory/state.json", state)
    pool.update(change, "memory: consolidating %s - the prompt is too large" % path)
    pool.report("decision", path, text, once=True, audience="main",
                **promptsize.ask(path, record, role, "other", where))
    print("memory_keeper: %s" % promptsize.headline(record, role, where), file=sys.stderr)
    return PROMPT_TOO_LARGE


def discuss(cfg, pool, values, draft, run_dir, costs=None, cur=None, first=None, check=None, rules=None):
    """Unlimited-token mode (D-084 Q1): a second model reviews the draft; if it asks for
    changes, the consolidator writes the file once more with those notes. The exchange is kept
    in the pool under memory/discussions/. Returns (final text, discussion text, costs, the hand-in
    the final text came from: `first`, the draft's, unless the revision was used); `costs` and `cur` are
    filled in place as agents finish, so an interrupted attempt keeps them."""
    costs = [] if costs is None else costs
    cur = [] if cur is None else cur
    peer_dir = os.path.join(run_dir, "peer")
    peer_values = dict(values, draft=draft, result_path=os.path.join(peer_dir, "result.json"))
    hook = quota_hook(pool, values["path"], costs)
    review = _run(cfg, cur, "consolidator_peer", agents.render("consolidator_peer.md", peer_values),
                  pool.path, peer_dir, hook, check, rules=rules)
    if review.cost is not None:
        costs.append(review.cost)
    cur.clear()
    if review.too_large is not None:
        raise PromptTooLarge(review.too_large, "consolidator_peer")
    verdict = (review.result or {}).get("verdict") if review.kind == "review" else None
    notes = (review.result or {}).get("notes") or ""
    final, final_hand = draft, first
    if verdict == "change" and notes.strip():
        again_dir = os.path.join(run_dir, "revised")
        again = dict(values, result_path=os.path.join(again_dir, "result.json"),
                     peer_notes="## A second model reviewed your first draft\n\nYour draft:\n\n%s\n\n"
                                "Its notes:\n\n%s\n\nWrite the file again, taking the notes into account "
                                "where they are right." % (draft, notes))
        hand = _run(cfg, cur, "consolidator", agents.render("consolidator.md", again), pool.path, again_dir,
                    hook, check, rules=rules)
        if hand.cost is not None:
            costs.append(hand.cost)
        cur.clear()
        if hand.too_large is not None:
            raise PromptTooLarge(hand.too_large, "consolidator")
        text = (hand.result or {}).get("text") if hand.kind == "memory" else None
        if isinstance(text, str) and text.strip():
            final, final_hand = text, hand
    record = "# Discussion: %s\n\n## Draft\n\n%s\n\n## Review (%s, %s)\n\n%s\n\n## Final\n\n%s\n" % (
        values["path"], draft, (review.cost or {}).get("model"), verdict or "no usable review", notes or "-",
        "(the draft, unchanged)" if final is draft else final)
    return final, record, costs, final_hand


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--layer", required=True, choices=memory.LAYERS)
    ap.add_argument("--name", required=True)
    args = ap.parse_args(argv)

    def on_signal(signum, frame):
        raise agents.Interrupted("signal %d" % signum)
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        cfg = Config()
        lock = ticketlock.take_keeper(cfg)   # held until exit; the kernel frees it (#49)
        if lock is None:
            print("memory_keeper: another memory_keeper holds %s; nothing done" % ticketlock.keeper_path(cfg),
                  file=sys.stderr)
            return 2
        pool = pool_for(cfg)
        return keep(cfg, pool, args.layer, args.name, check=recorded_check(pool))
    except osx.OSFailure as exc:
        print("memory_keeper: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
