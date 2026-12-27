"""What an agent's commands failed with, as signatures that can be counted across runs.

An agent reports only the lessons it notices. A search that zsh refused reads like "nothing found", so no
lesson ever named it. Every run's tool results are looked at instead: a line in the form a shell, git, a
Python traceback or a tool refusal uses becomes a signature without its paths, names, quoted text and
numbers. The cost row keeps a run's most frequent ones (`failures`), and memory_keeper.py shows the
consolidator those that many runs share. An AssertionError is left out: a red test is the work itself."""

import collections
import re

KEPT = 5            # signatures on one run's cost row
LENGTH = 100
LINE_RE = re.compile(
    r"^(?:<tool_use_error>|PreToolUse:|fatal: |error: |run_tests: |zsh: |bash: |\(eval\):(?:\w+:)?\d+: |"
    r"[\w./-]+: line \d+: |[\w./-]+: (?:illegal|invalid|unrecognized) |[\w.]*(?:Error|Exception): ).*", re.M)
SKIP_RE = re.compile(r"[\w.]*AssertionError: ")
SHORT = ((re.compile(r"</?\w+>"), ""),
         (re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`"), "..."),
         (re.compile(r"(?:~|\.{0,2})/[\w@.+~/*-]+"), "PATH"),
         (re.compile(r"\b[\w-]+(?:\.[\w-]+)+\b|\b[\w-]{20,}\b"), "NAME"),
         (re.compile(r"\d+"), "N"),
         (re.compile(r"\s+"), " "))


def signature(line):
    for pattern, by in SHORT:
        line = pattern.sub(by, line)
    return line.strip()[:LENGTH]


def signatures(text):
    """The distinct signatures of one tool result's text."""
    return {signature(m.group()) for m in LINE_RE.finditer(text or "") if not SKIP_RE.match(m.group())}


def of_run(texts):
    """[{"what", "times"}] of a run's tool results, the most frequent KEPT; "times" counts results."""
    count = collections.Counter(s for text in texts for s in sorted(signatures(text)))
    return [{"what": what, "times": n} for what, n in sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:KEPT]]


def shared(rows, least=3, share=0.03, most=8):
    """(runs looked at, [(runs, times, signature)]) of cost rows: the signatures at least `least` runs and
    `share` of all runs had, the most widespread first, at most `most`. A row without `failures` was not
    looked at; the shares of one split opener run are one run."""
    runs = {}
    for n, row in enumerate(rows):
        if isinstance(row.get("failures"), list):
            runs[row.get("run_dir") if row.get("split_over") else n] = row["failures"]
    had, times = collections.Counter(), collections.Counter()
    for found in runs.values():
        for item in found:
            if isinstance(item, dict) and isinstance(item.get("what"), str) and isinstance(item.get("times"), int):
                had[item["what"]] += 1
                times[item["what"]] += item["times"]
    floor = max(least, share * len(runs))
    ranked = sorted(((n, times[what], what) for what, n in had.items() if n >= floor),
                    key=lambda r: (-r[0], -r[1], r[2]))
    return len(runs), ranked[:most]
