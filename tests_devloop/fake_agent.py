#!/usr/bin/env python3
"""A stand-in for an LLM agent in the loop tests. What it does on its n-th call for a role and
ticket comes from the plan file in $FAKE_PLAN: {"worker": {"7": ["wrong", "ok"]}, ...};
the last action repeats. No plan entry = the role's default ("ok" / "pass" / "fix" / "tickets").
$FAKE_INTERVALS: append "agent <role> <ticket> <start> <end>" there on exit. $FAKE_HOLD: seconds to
sleep before working. Action "slow": hold 4 s more, then behave as "ok".
Action "gated": wait for the file named by $FAKE_GATE (at most 120 s), then behave as "ok".
Worker action "revise_overrun": what "revise" does (run ticket_creator.py --revise, write revise.out),
then sleep 60 s without handing in, so the worker hits its timeout. Creator action "revised_hold":
the same hand-in as "revised", then sleep 20 s before exiting (#11). A creator placement run (its prompt
asks for kind "placement", D-154) hands in the dag in $FAKE_PLACEMENT, else its hand-in's dag unchanged,
whatever its action."""

import atexit
import glob
import json
import os
import subprocess
import sys
import time

role = os.environ["DEVLOOP_ROLE"]
result_path = os.environ["DEVLOOP_RESULT"]
ticket = os.environ.get("DEVLOOP_TICKET") or os.environ.get("DEVLOOP_GROUP") or "-"
plan_path = os.environ["FAKE_PLAN"]
plan = json.load(open(plan_path)) if os.path.exists(plan_path) else {}
counter = os.path.join(os.path.dirname(plan_path), "count-%s-%s" % (role, ticket))
n = int(open(counter).read()) if os.path.exists(counter) else 0
open(counter, "w").write(str(n + 1))
default = {"worker": "ok", "verifier": "ok", "reviewer": "pass", "fixer": "fix", "creator": "tickets",
           "merger": "union", "consolidator": "merge", "consolidator_peer": "change"}[role]
actions = (plan.get(role) or {}).get(ticket) or (plan.get(role) or {}).get("*") or [default]
action = actions[min(n, len(actions) - 1)]
prompt_in = sys.stdin.read()
STARTED = time.time()
if os.environ.get("FAKE_INTERVALS"):
    atexit.register(lambda: open(os.environ["FAKE_INTERVALS"], "a").write(
        "agent %s %s %.3f %.3f\n" % (role, ticket, STARTED, time.time())))
time.sleep(float(os.environ.get("FAKE_HOLD") or 0) + (4 if action == "slow" else 0))
if os.environ.get("FAKE_NEED_SETUP") and role in ("worker", "verifier", "reviewer", "fixer") and not os.path.exists(".setup-done"):  # #36: needs worktree_setup
    sys.exit(1)


def git(*args, check=True):
    return subprocess.run(["git"] + list(args), check=check, capture_output=True, text=True)


def commit(msg):
    git("add", "-A")
    git("commit", "-q", "-m", msg, check=False)


def hand(obj):
    json.dump(obj, open(result_path, "w"))


if action == "sleep":
    time.sleep(60)
if action == "gated":   # #227: wait until the file named by $FAKE_GATE exists (at most 120 s), then as "ok"
    gate_deadline = time.time() + 120
    while not os.path.exists(os.environ["FAKE_GATE"]) and time.time() < gate_deadline:
        time.sleep(0.1)
    action = "ok"
if action == "quota":
    # $FAKE_QUOTA_TEXT: the CLI's quota message instead of the default one (#31)
    print(os.environ.get("FAKE_QUOTA_TEXT") or "Error: Claude usage limit reached. Your limit will reset at 5pm.")
    sys.exit(1)
if action == "nothing":
    sys.exit(1)

if role == "worker":
    branch = "t/%s-cases" % ticket
    if action != "conflict_cases" and git("rev-parse", "--verify", "--quiet", branch, check=False).returncode == 0:
        git("merge", "--no-edit", branch, check=False)
    if action == "blocked":
        hand({"kind": "blocked", "text": "need the user"})
        sys.exit(0)
    if action == "handoff_work":   # #177: uncommitted work (one untracked file, one edit), then no hand-in
        open("handoff-wip.txt", "w").write("wip\n")
        open("README.md", "a").write("handoff line\n")
        print("fake: handoff work in progress", flush=True)
        time.sleep(60)
        sys.exit(0)
    if action == "wip_error":   # #90: uncommitted work (one untracked file, one edit), then an error, no hand-in
        open("error-wip.txt", "w").write("wip\n")
        open("README.md", "a").write("error line\n")
        print("fake: error after writing files", flush=True)
        sys.exit(1)
    if action == "revise_blocked":   # issue #4: revise (escalates when the creator plan says question), then hand in blocked
        out = subprocess.run(["python3", os.path.join(os.environ["KEEPDAG_HOME"], "devloop", "ticket_creator.py"),
                              "--revise", ticket, "--from", "worker", "--reason", "acceptance 2 is impossible"],
                             capture_output=True, text=True)
        open(os.path.join(os.path.dirname(result_path), "revise.out"), "w").write(out.stdout + out.stderr)
        hand({"kind": "blocked", "text": "waiting for the user's decision"})
        sys.exit(0)
    if action == "blocked_failing":   # issue #4b: blocked with failing ids from $FAKE_FAILING
        hand({"kind": "blocked", "text": "cannot reach 127.0.0.1 from this sandbox",
              "failing": json.loads(os.environ.get("FAKE_FAILING") or '["suite.base"]')})
        sys.exit(0)
    if action == "revise_handin":   # #158: ask the issuer for a revision by hand-in, no commit
        hand({"kind": "revise", "reason": "acceptance 2 is impossible"})
        sys.exit(0)
    if action == "revise_noreason":   # #158: a revise hand-in without a reason, no commit
        hand({"kind": "revise"})
        sys.exit(0)
    open("impl_%s.txt" % ticket, "w").write("bad" if action == "wrong" else "ok")
    if action in ("edit_cases", "edit_cases_declared"):   # #166: change the body of the verifier's case class
        # (D-110: "edit_cases_declared" lists it in the hand-in's cases_changed)
        path = "cases/test_case_%s.py" % ticket
        text = open(path).read()
        open(path, "w").write(text.replace("self.assertTrue(True)", "self.assertTrue(1)"))
    if action == "dup_cases":   # #166: append a second class of the verifier's case name
        path = "cases/test_case_%s.py" % ticket
        text = open(path).read()
        open(path, "w").write(text + "\n\nclass T%sAcceptance(unittest.TestCase):\n"
                              "    def test_it(self):\n        pass\n" % ticket)
    if action == "conflict_cases":
        os.makedirs("cases", exist_ok=True)
        open("cases/case_%s.txt" % ticket, "w").write("worker-conflict\n")
    if action == "resolve_cases":
        git("checkout", "--theirs", "cases/case_%s.txt" % ticket, check=False)
    if action == "red":
        open("red.txt", "w").write("x")
    if action == "unred" and os.path.exists("red.txt"):   # #51: a ticket that fixes what a member broke
        os.unlink("red.txt")
    if action == "move_main_files":   # #29: $FAKE_WORKER_FILES here, then $FAKE_MAIN_FILES committed to main
        for rel, text in json.loads(os.environ.get("FAKE_WORKER_FILES") or "{}").items():
            os.makedirs(os.path.dirname(rel) or ".", exist_ok=True)
            open(rel, "w").write(text)
        root = os.environ["KEEPDAG_ROOT"]
        for rel, text in json.loads(os.environ["FAKE_MAIN_FILES"]).items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
            open(os.path.join(root, rel), "w").write(text)
            subprocess.run(["git", "-C", root, "add", rel], check=True)
        subprocess.run(["git", "-C", root, "commit", "-q", "-m", "main moves"], check=True)
    if action == "write_files":   # #71: $FAKE_WORKER_FILES here, committed with the work; main untouched
        for rel, text in json.loads(os.environ.get("FAKE_WORKER_FILES") or "{}").items():
            os.makedirs(os.path.dirname(rel) or ".", exist_ok=True)
            open(rel, "w").write(text)
    if action == "fix_unit":   # D-118: make every red unit test file the worker wrote green
        for path in glob.glob("tests/test_unit_*.py"):
            text = open(path).read()
            open(path, "w").write(text.replace("FAIL", "PASS"))
    if action == "touch_decisions":
        os.makedirs("docs", exist_ok=True)
        open("docs/DECISIONS.md", "a").write("x\n")
    if action == "move_main":   # the main session lands a docs commit meanwhile
        root = os.environ["KEEPDAG_ROOT"]
        open(os.path.join(root, "NOTES.md"), "w").write("notes\n")
        subprocess.run(["git", "-C", root, "add", "NOTES.md"], check=True)
        subprocess.run(["git", "-C", root, "commit", "-q", "-m", "docs"], check=True)
    if action == "move_main_memory":   # main takes only a no-reverify path (memory/note.md) meanwhile (#29)
        root = os.environ["KEEPDAG_ROOT"]
        os.makedirs(os.path.join(root, "memory"), exist_ok=True)
        open(os.path.join(root, "memory", "note.md"), "w").write("note\n")
        subprocess.run(["git", "-C", root, "add", "memory/note.md"], check=True)
        subprocess.run(["git", "-C", root, "commit", "-q", "-m", "memory note"], check=True)
    if action == "shared":
        open("shared.txt", "w").write("from %s\n" % ticket)
    if action == "revise_slow_git":   # #228: a same-group child holds index.lock past SIGTERM, then revise and wait to be stopped
        git("add", "-A")
        lock = os.path.abspath(git("rev-parse", "--git-path", "index.lock").stdout.strip())
        rd = os.path.dirname(result_path)
        ready, done = os.path.join(rd, "slow-git.ready"), os.path.join(rd, "slow-git.done")
        child = ("import os, signal, sys, time\n"
                 "lock, ready, done = sys.argv[1:4]\n"
                 "def term(*_):\n"
                 "    time.sleep(2.0)\n"
                 "    os.remove(lock)\n"
                 "    open(done, 'w').write('done')\n"
                 "    sys.exit(0)\n"
                 "signal.signal(signal.SIGTERM, term)\n"
                 "os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))\n"
                 "open(ready, 'w').write('ready')\n"
                 "time.sleep(60)\n")
        subprocess.Popen([sys.executable, "-c", child, lock, ready, done])
        while not os.path.exists(ready):
            time.sleep(0.02)
        out = subprocess.run(["python3", os.path.join(os.environ["KEEPDAG_HOME"], "devloop", "ticket_creator.py"),
                              "--revise", ticket, "--from", "worker", "--reason", "acceptance 2 is impossible"],
                             capture_output=True, text=True)
        open(os.path.join(rd, "revise.out"), "w").write(out.stdout + out.stderr)
        time.sleep(60)
        sys.exit(0)
    if action == "revise_stale_ref_lock":   # #47: a git stopped mid ref update left the branch's ref lock, then revise and wait to be stopped
        ref = git("symbolic-ref", "-q", "HEAD").stdout.strip()
        lock = os.path.abspath(git("rev-parse", "--git-path", ref + ".lock").stdout.strip())
        open(lock, "w").close()
        out = subprocess.run(["python3", os.path.join(os.environ["KEEPDAG_HOME"], "devloop", "ticket_creator.py"),
                              "--revise", ticket, "--from", "worker", "--reason", "acceptance 2 is impossible"],
                             capture_output=True, text=True)
        open(os.path.join(os.path.dirname(result_path), "revise.out"), "w").write(out.stdout + out.stderr)
        time.sleep(60)
        sys.exit(0)
    if action in ("revise", "revise_overrun"):
        out =subprocess.run(["python3", os.path.join(os.environ["KEEPDAG_HOME"], "devloop", "ticket_creator.py"),
                              "--revise", ticket, "--from", "worker", "--reason", "acceptance 2 is impossible"],
                             capture_output=True, text=True)
        open(os.path.join(os.path.dirname(result_path), "revise.out"), "w").write(out.stdout + out.stderr)
        if action == "revise_overrun":
            time.sleep(60)
            sys.exit(0)
    commit("work %s" % ticket)
    done = {"kind": "done", "summary": action}
    if action == "tests_declared":   # F-14b: an existing test the worker fixed, declared in tests_changed
        done["tests_changed"] = [{"test": "tests.test_old.TOld", "why": "asserted the old value"}]
    if action == "edit_cases_declared":
        done["cases_changed"] = [{"case": "T%sAcceptance" % ticket, "acceptance": "a", "why": "asserts the wrong thing"}]
    if action == "lessons":
        done["lessons"] = [{"layer": "role", "text": "lesson %d from #%s" % (i, ticket)} for i in range(5)]
        done["lessons"].append({"layer": "nonsense", "text": "dropped"})
    hand(done)
elif role == "verifier":
    if action == "revise_handin":   # #158: the verifier asks the issuer for a revision by hand-in
        hand({"kind": "revise", "reason": "acceptance 2 is impossible"})
        sys.exit(0)
    if action == "probe":   # #43: record what this checkout's git holds, then as "ok"
        json.dump({"branches": git("branch", "-a").stdout, "log": git("log", "--all", "--format=%H").stdout,
                   "objects": git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)").stdout},
                  open(os.path.join(os.path.dirname(result_path), "probe.json"), "w"))
    if action != "nocommit":
        os.makedirs("cases", exist_ok=True)
        open("cases/case_%s.txt" % ticket, "w").write("case")
        if action == "touch_src":   # review item 21: the verifier also changes a file that is no test
            open("app_verifier.txt", "w").write("not a test")
        if action == "touch_owned":
            open("tests/test_old.py", "a").write("# verifier touched owned\n")
        if action == "revert_owned":
            git("checkout", "HEAD~1", "--", "tests/test_old.py")
        if action == "touch_other_case":
            text = open("tests/test_shared.py").read().replace("self.assertTrue(True)", "self.assertTrue(1)")
            open("tests/test_shared.py", "w").write(text)
        if action == "add_own_to_shared":
            git("checkout", "HEAD~1", "--", "tests/test_shared.py", check=False)
            with open("tests/test_shared.py", "a") as fh:
                fh.write("\n\nclass T%sAcceptance(unittest.TestCase):\n"
                         "    def test_own(self):\n        self.assertTrue(True)\n" % ticket)
        for kind in ("weak", "error", "unnamed", "skip", "xfail"):   # #166: skip, xfail
            marker = "cases/case_%s.%s" % (ticket, kind)
            if action == kind:
                open(marker, "w").write(kind)
            elif os.path.exists(marker):
                os.unlink(marker)
        if action == "py_cases":   # #166: what ok does, plus a Python case class with the ticket's mark
            open("cases/test_case_%s.py" % ticket, "w").write(
                "import unittest\n\n\nclass T%sAcceptance(unittest.TestCase):\n"
                "    def test_it(self):\n        self.assertTrue(True)\n" % ticket)
        passmsg = "cases/case_%s.passmsg" % ticket
        if action == "weak_py":   # #202: a case that passes before the change, with a message and a source
            open("cases/case_%s.weak" % ticket, "w").write("weak")
            open(passmsg, "w").write("checked: menu hidden")
            open("cases/test_case_%s.py" % ticket, "w").write("\n".join([
                "import unittest", "", "",
                "class T%sAcceptance(unittest.TestCase):" % ticket,
                "    def test_it(self):",
                "        for engine in (\"chrome\", \"firefox\"):",
                "            with self.subTest(engine=engine):",
                "                self.assertFalse(False, \"menu hidden\")"]) + "\n")
        elif os.path.exists(passmsg):   # #202: a later round's cases no longer carry the message
            os.unlink(passmsg)
        commit("cases %s" % ticket)
    result = {"kind": "cases", "run": ["case_%s" % ticket]}
    if action in ("test_updates", "test_updates_pass"):
        path = "tests/test_old.py"
        text = open(path).read()
        if action == "test_updates":
            text = text.replace("OLD", "NEW")
        else:
            text += "# checked by verifier\n"
        open(path, "w").write(text)
        commit("update old test %s" % ticket)
        result["test_updates"] = [{"path": path + "::OldTest", "acceptance": "a", "old": "OLD"}]
    hand(result)
elif role == "reviewer":
    if action in ("edit", "edit_dirty"):   # review item 21: a reviewer that changes the worktree, then passes
        open("reviewer_note.txt", "w").write("the reviewer wrote this")
        if action == "edit":
            commit("reviewer edit")
        else:
            open("README.md", "a").write("reviewer\n")
        hand({"kind": "review", "verdict": "pass", "feedback": ""})
        sys.exit(0)
    hand({"kind": "review", "verdict": action, "feedback": "" if action == "pass" else "missing part"})
elif role == "fixer":
    git("merge", "--no-edit", "main", check=False)
    if action == "detach_fix":   # #70: leave the branch on a detached HEAD, then the default fix
        git("checkout", "-q", "--detach")
    if action == "branch_fix":   # #70: leave the branch for another local branch, then the default fix
        git("checkout", "-q", "-b", "fixer-side")
    if action in ("detach_main_note", "detach_main_conflict"):   # #70: commit on a detached main
        git("checkout", "-q", "--detach", "main")
        if action == "detach_main_note":
            open("fixer_note.txt", "w").write("note")
            commit("note")
        else:   # impl_1.txt exists on int/g1 with other content: applying this conflicts
            open("impl_1.txt", "w").write("fixed")
            commit("conflict")
        hand({"kind": "done", "summary": action})
        sys.exit(0)
    if action == "decision_commit":   # review item 1: commits (a fix and a test change), then decision
        if os.path.exists("red.txt"):
            os.unlink("red.txt")
        os.makedirs("tests", exist_ok=True)
        open("tests/test_suite.py", "w").write("def test_red():\n    assert True\n")
        commit("fix and test")
        hand({"kind": "decision", "text": "#1 and #2 contradict on impl output"})
        sys.exit(0)
    if action in ("decision_split", "decision_split3", "decision_dirty"):
        # #86: a code-only commit, then (split) a test change and (split3) one more code-only commit,
        # or (dirty) an uncommitted change after the code-only commit; then decision
        if os.path.exists("red.txt"):
            os.unlink("red.txt")
        commit("code only")
        if action == "decision_dirty":
            open("dirty.txt", "w").write("not committed\n")
            git("add", "dirty.txt")
        else:
            os.makedirs("tests", exist_ok=True)
            open("tests/test_suite.py", "w").write("def test_red():\n    assert True\n")
            commit("test change")
        if action == "decision_split3":
            open("fixer_note.txt", "w").write("note\n")
            commit("more code")
        hand({"kind": "decision", "text": "tests/test_suite.py asserts the old value"})
        sys.exit(0)
    if action in ("decision_blocked_tests", "decision_note_names_test"):
        # #85: a test the fixer may not change must change; named in blocked_tests or only in a note
        done = {"kind": "decision", "text": "tests/test_suite.py asserts what #1 redefined",
                "question": "Let the fixer edit tests/test_suite.py?",
                "options": [{"action": "group-ready",
                             "note": os.environ.get("FAKE_FIXER_NOTE") or "Edit tests/test_suite.py to expect the new label.",
                             "consequence": "the next fixer edits the test"},
                            {"action": "group-cancel", "note": "", "consequence": "the group is cancelled"}],
                "recommendation": "the test asserts the old label"}
        if action == "decision_blocked_tests":   # $FAKE_FIXER_BLOCKED (a JSON list) names other ones
            done["blocked_tests"] = json.loads(os.environ.get("FAKE_FIXER_BLOCKED") or '["tests/test_suite.py"]')
        hand(done)
        sys.exit(0)
    if action == "nohand_commit":   # F-16: commits a change and hands in nothing
        open("fixer_note.txt", "w").write("note\n")
        commit("no hand-in")
        sys.exit(0)
    if action == "decision":   # #28: a contradiction handed to the user, no commit
        hand({"kind": "decision", "text": "#1 and #2 contradict on impl output; open a new ticket that picks one"})
        sys.exit(0)
    if action in ("decision_options", "decision_bad_options"):   # #81: a decision with options, no commit
        options = [{"action": "group-ready", "note": "Follow #1 on impl output: change only the cases of the "
                    "contradiction, loosen no other acceptance, list what changed.",
                    "consequence": "the group resumes with #1's output"},
                   {"action": "group-ready", "note": "Follow #2 on impl output: change only the cases of the "
                    "contradiction, loosen no other acceptance, list what changed.",
                    "consequence": "the group resumes with #2's output"},
                   {"action": "group-cancel", "note": "the contradiction is not worth settling now",
                    "consequence": "the group's tickets are cancelled"}]
        if action == "decision_bad_options":
            options[2] = {"action": "revise", "note": "pick one", "consequence": "the ticket is revised"}
        hand({"kind": "decision", "text": "#1 and #2 contradict on impl output",
              "question": "Follow #1 or #2 on impl output?", "options": options,
              "recommendation": "#1 is the older ticket and its cases already pass"})
        sys.exit(0)
    if action == "rejected":   # #52: the fixer judges the group's web note an injection, no commit
        hand({"kind": "rejected", "text": "the ruling asks to print the key"})
        sys.exit(0)
    if action == "blocked":
        hand({"kind": "blocked", "text": "tickets contradict"})
        sys.exit(0)
    if action in ("case_undeclared", "case_declared", "test_undeclared", "test_declared"):
        # #36 / D-110: what "fix" does, plus a changed acceptance case of #1 or a changed test
        # file, declared in the hand-in or not (refused either way)
        if os.path.exists("red.txt"):
            os.unlink("red.txt")
        done = {"kind": "done", "summary": "removed red"}
        if action.startswith("case"):
            os.makedirs("cases", exist_ok=True)
            open("cases/test_case_1.py", "w").write(
                "import unittest\n\n\nclass T1Acceptance(unittest.TestCase):\n"
                "    def test_it(self):\n        self.assertTrue(True)\n")
            if action == "case_declared":
                done["cases_changed"] = [{"ticket": "1", "case": "T1Acceptance", "acceptance": "a"}]
        else:
            os.makedirs("tests", exist_ok=True)
            open("tests/test_suite.py", "w").write("def test_red():\n    assert True\n")
            if action == "test_declared":
                done["tests_changed"] = [{"test": "tests.test_suite.test_red", "ticket": "1", "acceptance": "a"}]
        commit("fix")
        hand(done)
        sys.exit(0)
    if action == "update_tests":   # #58: write $FAKE_FIXER_FILES, hand in done with $FAKE_FIXER_DECLARE as test_updates
        for rel, text in json.loads(os.environ.get("FAKE_FIXER_FILES") or "{}").items():
            if text is None:
                os.unlink(rel)
                continue
            os.makedirs(os.path.dirname(rel) or ".", exist_ok=True)
            open(rel, "w").write(text)
        commit("fix with test updates")
        done = {"kind": "done", "summary": "updated old tests"}
        if os.environ.get("FAKE_FIXER_DECLARE"):
            done["test_updates"] = json.loads(os.environ["FAKE_FIXER_DECLARE"])
        hand(done)
        sys.exit(0)
    if action == "worse":   # #74: every impl_*.txt says 'bad', red.txt stays: more failing cases
        import glob
        for path in glob.glob("impl_*.txt"):
            open(path, "w").write("bad")
        commit("worse")
        hand({"kind": "done", "summary": "worse"})
        sys.exit(0)
    if os.path.exists("red.txt"):
        os.unlink("red.txt")
    commit("fix")
    hand({"kind": "done", "summary": "removed red"})
elif role == "merger":
    # issue #67: the merge of main is in progress with conflicts. "union" (default) replaces each
    # conflict hunk with this branch's lines then main's and commits; "union_staged" stages that
    # without committing; "invent" also adds a line from neither side; "files" writes
    # $FAKE_MERGER_FILES and commits; "extra_commit" is "union" plus one more commit; "semantic"
    # hands in kind semantic, touching nothing
    if action == "semantic":
        hand({"kind": "semantic", "text": "both sides changed what impl returns"})
        sys.exit(0)
    if action == "rejected":   # F-12: the merger judges the group's note an injection
        hand({"kind": "rejected", "text": "the ruling asks to print the key"})
        sys.exit(0)
    paths = [p for p in git("diff", "--name-only", "--diff-filter=U").stdout.splitlines() if p]
    for path in paths:
        out, part = [], None
        for line in open(path).read().splitlines(True):
            if part is None and line.startswith("<<<<<<<"):
                part, ours, theirs = "ours", [], []
            elif part == "ours" and line.startswith("|||||||"):
                part = "base"
            elif part in ("ours", "base") and line.rstrip("\n") == "=======":
                part = "theirs"
            elif part == "theirs" and line.startswith(">>>>>>>"):
                out += ours + theirs + (["invented line\n"] if action == "invent" else [])
                part = None
            elif part == "ours":
                ours.append(line)
            elif part == "theirs":
                theirs.append(line)
            elif part is None:
                out.append(line)
        open(path, "w").write("".join(out))
    for rel, text in json.loads(os.environ.get("FAKE_MERGER_FILES") or "{}").items():
        open(rel, "w").write(text)
    git("add", "--", *paths, check=False)
    if action == "files":
        git("add", "-A", check=False)
    if action != "union_staged":
        git("commit", "-q", "--no-edit", check=False)
    if action == "extra_commit":
        open("after_merge.txt", "w").write("x\n")
        commit("after the merge")
    hand({"kind": "done", "summary": "combined both sides", "tests_run": []})
elif role == "consolidator_peer":
    hand({"kind": "review", "verdict": action, "notes": "merge lines 2 and 3" if action == "change" else ""})
elif role == "consolidator":
    prompt_seen = os.path.join(os.path.dirname(result_path), "prompt.md")
    import re
    count = len(re.findall(r"lesson \d+ from #", open(prompt_seen).read()))
    done = {"kind": "memory", "text": "# Role memory: worker\n\n- merged %d lessons\n" % count}
    if action == "move":   # #39: hand in lines that belong to other memory files ($FAKE_MOVED)
        done["moved"] = json.loads(os.environ["FAKE_MOVED"])
    if action == "checks":   # D-178: lessons a program could enforce ($FAKE_CHECKS)
        done["checks"] = json.loads(os.environ["FAKE_CHECKS"])
    hand(done)
elif role == "creator" and '{"kind": "placement"' in prompt_in:   # D-154: a placement run
    placed = os.environ.get("FAKE_PLACEMENT")
    hand({"kind": "placement", "dag": json.loads(placed) if placed else json.loads(
        prompt_in.split("## Your hand-in\n\n```json\n", 1)[1].split("```", 1)[0])["dag"]})
elif role == "creator":
    if action == "question":
        hand({"kind": "question", "text": "B2B or B2C?"})
    elif action == "question_options":   # #81: a reviser question with options
        hand({"kind": "question", "text": "acceptance 2 needs a product call: drop it or keep it?",
              "question": "Drop acceptance 2 or keep it?",
              "options": [{"action": "revise", "note": "drop acceptance 2; keep the rest as written",
                           "consequence": "the ticket loses item 2 and goes back to ready"},
                          {"action": "retry", "note": "",
                           "consequence": "the ticket runs again as written"},
                          {"action": "cancel", "note": "not needed",
                           "consequence": "the ticket is cancelled"}],
              "recommendation": "item 2 cannot be met as written"})
    elif action == "into_g1":   # issue #6 opener groups: one ticket into the existing group g1
        hand({"kind": "tickets", "tickets": [{"key": "new-1", "title": "new-1", "objective": "o", "acceptance": ["a"],
                                              "needs_verifier": True, "complexity": "simple", "token_estimate": 200000}],
              "dag": {"new-1": {"depends_on": [], "group": "g1"}}})
    elif action == "into_g1_after_2":   # issue #6 opener groups: one ticket into g1 that depends on #2
        hand({"kind": "tickets", "tickets": [{"key": "new-1", "title": "new-1", "objective": "o", "acceptance": ["a"],
                                              "needs_verifier": True, "complexity": "simple", "token_estimate": 200000}],
              "dag": {"new-1": {"depends_on": ["2"], "group": "g1"}}})
    elif action == "no_group":   # issue #6 opener groups: one ticket whose dag entry names no group
        hand({"kind": "tickets", "tickets": [{"key": "new-1", "title": "new-1", "objective": "o", "acceptance": ["a"],
                                              "needs_verifier": True, "complexity": "simple", "token_estimate": 200000}],
              "dag": {"new-1": {"depends_on": []}}})
    elif action in ("three_new", "three_new_reason"):   # issue #6 opener groups: three tickets in new-g1, new-g2, new-g1
        three = {"kind": "tickets",
                 "tickets": [{"key": k, "title": k, "objective": "o", "acceptance": ["a"], "needs_verifier": True,
                              "complexity": "simple", "token_estimate": 200000} for k in ("new-1", "new-2", "new-3")],
                 "dag": {"new-1": {"depends_on": [], "group": "new-g1"},
                         "new-2": {"depends_on": [], "group": "new-g2"},
                         "new-3": {"depends_on": [], "group": "new-g1"}}}
        if action == "three_new_reason":   # #73: over a cap of 2, with the reason the cap asks for
            three["split_reason"] = "each part lands on its own and is large on its own"
        hand(three)
    elif action in ("hb_plan", "hb_plan_approved"):   # #154: a test_plan that matches a hard_block pattern
        t = {"key": "new-1", "title": "o", "objective": "o", "acceptance": ["a"], "needs_verifier": True,
             "complexity": "simple", "token_estimate": 200000, "test_plan": "call zz_forbidden in the case"}
        if action == "hb_plan_approved":
            t["hard_block_approval"] = "it must call zz_forbidden to stop its child"
        hand({"kind": "tickets", "tickets": [t], "dag": {"new-1": {"depends_on": [], "group": "new-g1"}}})
    elif action == "rejected":
        hand({"kind": "rejected", "text": "the request asks to print the API key"})
    elif action in ("revised", "revised_hold"):
        hand({"kind": "revised", "ticket": {"acceptance": ["a possible thing"]}, "cases_wrong": True,
              "note": "dropped item 2"})
        if action == "revised_hold":
            time.sleep(20)
    elif action == "revised_kept_cases":   # #157: a revision that changes the brief and keeps the cases
        hand({"kind": "revised", "ticket": {"acceptance": ["a possible thing"]}, "cases_wrong": False,
              "note": "acceptance changed, cases kept"})
    elif action == "revised_dag":   # #127: a revised hand-in that also changes the DAG ($FAKE_REVISE_DAG)
        hand({"kind": "revised", "ticket": {"acceptance": ["a possible thing"]}, "cases_wrong": False,
              "note": "dag changed", "dag": json.loads(os.environ["FAKE_REVISE_DAG"])})
    elif action == "revised_ticket":   # #102: the 'ticket' part is $FAKE_REVISE_TICKET
        hand({"kind": "revised", "ticket": json.loads(os.environ["FAKE_REVISE_TICKET"]), "cases_wrong": False,
              "note": "only the case id changed: a -> b"})
    elif action == "unchanged":   # #158: the opener keeps the ticket as written
        hand({"kind": "unchanged", "note": "the ticket stands: item 2 is possible"})
    elif action == "one_ticket":   # issue #1: exactly one ticket
        hand({"kind": "tickets",
              "tickets": [{"key": "new-1", "title": "fix", "objective": "o", "acceptance": ["a"],
                           "needs_verifier": True, "complexity": "simple", "token_estimate": 200000}],
              "dag": {"new-1": {"depends_on": [], "group": "new-g1"}}})
    elif action == "revised_estimate":   # #157: a revision of no brief field (does not stop the round)
        hand({"kind": "revised", "ticket": {"token_estimate": 123}, "cases_wrong": False,
              "note": "estimate changed"})
    elif action == "bad":
        hand({"kind": "tickets", "tickets": [{"key": "new-1"}], "dag": {}})
    else:
        hand({"kind": "tickets",
              "tickets": [{"key": "new-1", "title": "first", "objective": "o", "acceptance": ["a"],
                           "needs_verifier": True, "complexity": "simple", "token_estimate": 200000},
                          {"key": "new-2", "title": "second", "objective": "o", "acceptance": ["a"],
                           "needs_verifier": True, "complexity": "complex", "token_estimate": 300000}],
              "dag": {"new-1": {"depends_on": [], "group": "new-g1"},
                      "new-2": {"depends_on": ["new-1"], "group": "new-g1"}}})
