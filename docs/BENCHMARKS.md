# Benchmarks: 53 days on one production app

Where the numbers in the [README](../README.md) and the [results](RESULTS.md) come from, how they were counted, and what they do not show.

**Source.** The ticket pool, group and run records of one production web + Android app with one developer,
2026-10-31 to 2026-12-23: 1,262 hours, or 53 days, touching 54 calendar dates (the charts number them day 1 to day 54). It is one project observed in use, not a controlled experiment.

**Hardware and quota.** One M4 Mac mini, and one person's accounts with a limited token quota: five logins across Claude,
Codex and agy, plus two pay-per-use API keys, which did 236 of the 3,855 runs (6%; 94 of the 421 runs in the best
24 hours). Waiting for a spent quota is part of the hours in which nothing ran.

## Results

| Metric | Value |
|---|---|
| Tickets merged into an integration branch | 862 (1.7 per active hour) |
| Commits | 2,906 (5.6 per active hour) |
| Tickets landed on `main` | 859 of 911 opened (94%), 16.2 per day |
| Active hours | 516.5 of 1,262 calendar hours (41%) |
| Agent runs | 3,855, at most 9 at once |
| Tickets sent back at least once, then landed | 289 (34%) |
| Red full regressions, stopped before `main` | 191 in the 143 groups that landed, at most 8 for one group |
| Groups landed | 143, of which 92 had been red first |
| Requests | 258, split into 911 tickets: 859 landed, 52 cancelled, none left over |
| Dependencies between tickets | 848; the longest chain is 15 tickets |
| Median time from opening a ticket to `main` | 15.9 hours |
| Median time from starting work on it to `main` | 7.1 hours; 88% within 24 hours |
| Full suite size | 9,435 tests at the start, 15,425 at the end |

### Human unblocks

| Period | Unblocks | Tickets merged per unblock | Active hours per unblock |
|---|---|---|---|
| Oct 31 – Nov 30 | 14 | 35.4 | 19.8 |
| Dec 1 – Dec 8 | 7 | 24.6 | 12.3 |
| Dec 9 – Dec 23 | 3 | 64.7 | 51.3 |
| **All** | **24** | **35.9** | **21.5** |

The longest stretch without one was 13.4 calendar days (Nov 7 – Nov 21): 115 active hours, 175 tickets merged.

The README's line is the same count over a moving window: unblocks in the last 14 days per 100 active hours. It starts after
the first eight days (5 unblocks in 41 active hours, 12.1), falls to 1.6 in mid-November, climbs back to 7.5 on day 43 and ends at 2.0 (3 in 150).

### The best 24 hours

119 tickets passed the merge gate and 63 landed, in 421 agent runs. The developer sent 23 messages during it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/best24h-en-dark.svg">
  <img alt="The busiest 24 hours in ten-minute bars: 119 tickets passed acceptance tests and 63 landed on main in 421 agent runs, with 23 user messages. In hours 6 to 18 there were 2 messages and 50 tickets landed." src="assets/best24h-en-light.svg" width="100%">
</picture>

### Long runs

A run ends when no agent or regression was active for more than 30 minutes; messages from the developer do not end it.

| | |
|---|---|
| Runs longer than 8 / 12 / 24 hours | 18 / 10 / 3 |
| Longest run | 32.9 hours, 35 tickets landed, 25 messages from the developer |
| One overnight run without a message | 10.0 hours, 25 tickets landed |
| Tickets landed during runs of 8 hours or more | 419 of 859 |

### Calls for help

The pipeline asked for help 445 times. 299 of those were closed with no message from the developer while they were open.

### Merge conflicts

| | Batches in parallel (until Dec 6) | In graph order (since Dec 6) |
|---|---|---|
| Batches landed | 102 | 41 |
| Times a batch conflicted with `main` | 58, in 13 batches | 0 |
| Most for one batch | 18 | 0 |

A batch is counted each time `main` moved and could not be merged into it, so one unresolved conflict can count several times.
Inside a batch, 24 of 911 tickets conflicted when replayed on newer code, 31 times in all (15 up to December 6, 16 after) and at most three times for one ticket; 23 of them landed and one was cancelled. This compares KeepDAG with its own earlier setting, not with a plain agent.
47 of the 58 fell on three days (days 30, 31 and 37). The switch came late on day 37; the 41 batches after it held 232 tickets.
In both periods an opener agent had already split the requests into tickets. That plain agents would conflict more is an expectation, not a measurement.
The one plain-agent week we could check, on a second project, says nothing either way: one session worked in sequence, with 40 commits and no merges. Other
changes were made in the same weeks.

### Accounts

| | |
|---|---|
| Runs that moved on to another account because one before it was out of quota or cooling down | 1,690 of 3,855 |
| Landed tickets worked on by agents of two or three CLIs | 360 of 859 |

In November the project rotated some accounts with its own wrapper scripts; since December 1 KeepDAG's accounts registry
does all of it. Runs through a wrapper are assigned to the CLI named in its log; 3 runs could not be assigned.

### Tokens

Median per landed ticket: 5.7 million tokens over all its agent runs, most of them cache reads. The runs of the agent that writes the
code are 1.8 million of that at the median, and half of the total. The main session and the full-suite fixers come on top.

The agent that writes the code ran 551 times on tickets rated simple; 19 of those runs were on Opus, and 25 went through wrappers whose model
the record does not name. Peak context is recorded for 630 runs: the median is 92,996 tokens, and one in ten went over 203,000.
The main session's context was compacted 36 times in the period, counted in its transcript.

### One request as a graph

The graph in the results is one real request: 24 tickets, 43 dependencies, 9 levels. From the first ticket opened to the last one landed took 30.3
hours and 113 agent runs, and 8 tickets were sent back at least once ([data](assets/data/one_request.csv)).

The charts are drawn by [`make_charts.py`](assets/make_charts.py) from the data in [`assets/data/`](assets/data).

## Definitions

- **Merged ticket:** a pull-request equivalent with its own branch, acceptance tests and merge gate. It is not a GitHub PR.
- **Active hours:** hours with at least one agent or regression running. The rest includes an empty queue, spent quotas and pauses.
- **Human unblock:** the developer had to step in to get stuck work moving. Requirements, product feedback,
  progress questions, planned upgrades, logins, permissions and release approvals are not counted.

## Limits

- **No comparison with a plain agent.** Nobody ran the same requests through a coding agent on its own. 570 of the 859 landed tickets were
  never sent back, and 560 of those needed only one round; a plain session would probably have done many of those faster and with fewer tokens.
- **One AI reader classified the unblocks,** going through all 425 of the developer's messages. Nobody has checked the count independently.
- **"No human unblock" is not "unattended".** A main AI session answers most stuck tickets, and the developer keeps talking to it.
- **The latest period has only three unblocks.** Treat 51 hours as a direction, not a rate.
- **Models, quotas and ticket sizes changed** during the 53 days, so the trend is not due to KeepDAG alone.
- **Not every red run was a defect.** Some were unstable tests, or old tests that had to follow an intended change.
- **96 of the 859 landed tickets had no verifier,** mostly small changes to tests, docs and styling. They still passed the full suite.
- **Red regressions are not zero bugs.** They are the failures the suite could see. Product bugs the developer reported later are not counted here.
- **Releases were not all clean.** Of 48 releases since December 5, two failed and passed on a rerun. Before that, 41 of 95 groups landed
  without a successful release, partly because releases were paused from November 28.
