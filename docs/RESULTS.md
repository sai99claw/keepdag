# Results: 53 days on one production app

English · [繁體中文](RESULTS.zh-TW.md) · [Back to the README](../README.md)

53 days (October 31 to December 23) on one production web + Android app, built by **one developer with a limited token quota and
a single M4 Mac mini**: 258 requests, 859 tickets landed on `main`, 3,855 agent runs. It is a record of one project in use, not a
controlled experiment. [Method, definitions and limits →](BENCHMARKS.md)

## Parallel agents without the conflict loop

This is the problem KeepDAG was built for. Give a coding agent many requests and it starts many agents. Two of them change the
same code; one merges, the other conflicts, and while it is being redone `main` moves again. The more agents, the longer the loop.

Splitting the work well is not enough. In KeepDAG an opener agent had already cut every request into tickets with their dependencies,
and while batches of tickets still ran side by side, a batch conflicted with `main` 58 times, one of them 18 times over. Agents started without
even that plan have nothing to keep them apart, so we would expect worse. Once the graph also set the order of the batches, conflicts with `main` went to zero for the remaining 17 days
and 41 batches.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/conflicts-en-dark.svg">
  <img alt="Merge conflicts per day over 54 calendar days. While batches ran in parallel, a batch conflicted with main 58 times, 19 of them on one day. After day 37, when batches began to run in dependency order, there were none, while 41 batches with 232 tickets landed. 24 of 911 tickets conflicted inside a batch, at most 3 times each." src="assets/conflicts-en-light.svg" width="100%">
</picture>

- **Before work starts,** the opener agent puts tickets that would touch the same code in different batches.
- **Batches run one after another,** each from a `main` that already holds the one before. Inside a batch, tickets run in parallel.
- **A ticket that still conflicts** with another in its batch is replayed on the newest code. It happened to 24 of 911 tickets, at most three times each. After a fixed number of rounds it stops and asks you, so it cannot loop forever.

This gives up some parallelism for stability. `devloop.aggressive_parallel` turns it back on.

## Requests become a dependency graph

An opener agent splits a request into tickets and records which ones wait for which. The controller runs them in that
order. Across the project: 848 dependencies, and a longest chain of 15 tickets.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/dag-en-dark.svg">
  <img alt="The dependency graph of one real request, a redesign of the desktop web app: 24 tickets, 43 dependencies, 9 levels. 8 tickets were sent back and redone. All 24 landed within 30.3 hours, after 113 agent runs." src="assets/dag-en-light.svg" width="100%">
</picture>

## All your accounts, one queue

Register each account once and give it a priority. Accounts of equal priority take turns; when they run out of quota, work moves
to the next ones, from another vendor if need be, with the same ticket, tests and rules. All projects on the machine share the cooldowns.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/relay-en-dark.svg">
  <img alt="Agent runs per day over 54 calendar days, stacked by CLI: Claude alone at first, then Codex and agy taking over on days when Claude was short of quota. 1,690 of 3,855 runs moved on to another account because one before it was out of quota or cooling down; 360 of 859 tickets were worked on by agents from two or three CLIs." src="assets/relay-en-light.svg" width="100%">
</picture>

```json
{"devloop": {"agents": {"default": [{
  "accounts": ["claude/main", "codex/work", "agy/*"],
  "model": {"claude": "opus", "codex": "gpt-6.2-sol", "agy": "gemini-4-hydrogen"}
}]}}}
```

<sub>Model names are examples: use the ones your CLIs offer. In November part of the rotation in the chart was done by the project's own scripts;
since December 1 KeepDAG does all of it.</sub>

## Hours of work without you

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/activity-en-dark.svg">
  <img alt="Heatmap of 54 calendar days by 24 hours showing when agents were running, often through the night. 18 runs lasted over 8 hours, the longest 32.9 hours; one 10-hour night landed 25 tickets with no user message. Something was running 40.9% of the time." src="assets/activity-en-light.svg" width="100%">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/unblocks-en-dark.svg">
  <img alt="Daily bars of tickets landed on main over 54 calendar days, 859 in total, with a line of human unblocks per 100 active hours over the trailing 14 days: 12.1 after the first week, 1.6 in mid-November, up again to 7.5 on day 43, 2.0 at the end. The longest stretch without an unblock was 13 days and 175 merged tickets." src="assets/unblocks-en-light.svg" width="100%">
</picture>

## Failures are repaired before `main`

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/repair-en-dark.svg">
  <img alt="143 columns, one per batch of work: the red full-suite runs before it, up to 8, and the green run with which every batch landed. 92 of 143 batches went red and were repaired first; 289 of 859 tickets were sent back and redone; 299 of 445 calls for help closed with no user message." src="assets/repair-en-light.svg" width="100%">
</picture>

## Token use you can see and limit

| | |
|---|---|
| **Matched to the job** | Tickets are rated simple or complex, and simple ones can go to a cheaper model. Here, 19 of 551 worker runs on simple tickets used Opus. |
| **Narrow context** | Every run starts fresh with one ticket. Median peak context: 93K tokens, over the 630 runs that recorded it. Reading a large file whole is refused, and long command output is cut. |
| **Limits** | Rounds per ticket, time per run and prompt size are capped. At the cap, work stops and asks you. There is no daily budget cap. |
| **Accounting** | `actl tickets usage` shows tokens per request, ticket and role. |

## Every request is accounted for

| 258 requests | 911 tickets | 859 landed | 52 cancelled, with a reason | **0 left over** |
|---|---|---|---|---|

In the same 53 days the main session's context was compacted 36 times. The tickets were not in it, so they were not affected.

<sub>A plain agent was not run on the same requests. A main AI session, not only the scripts, answers most stuck tickets.</sub>

## Time and tokens it cost

KeepDAG trades speed on a single change for work that keeps going and stays green. In this project a ticket took a median of
15.9 hours from opening to `main`, most of it waiting its turn and for the full suite. The agents that wrote the code used half of all
tokens; for the median ticket the whole process used about three times as many as they did. The main session comes on top.
