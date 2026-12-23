# Working with KeepDAG

English · [繁體中文](GUIDE.zh-TW.md) · [Back to the README](../README.md)

## A day with it

You talk to one session about the product. It opens the tickets and brings back only the decisions that are yours.
*(Illustrative.)*

```text
You:      People want to plan a week of meals and get a shopping list.
Session:  Opened 4 tickets: #5 plan API → #6 drag and drop, #7 shopping list → #8 share by link.

          … you do something else …

Page:     #8 needs you. Who may open a shared plan?
            1. Anyone with the link, read-only, expires after 30 days   (recommended)
            2. Signed-in users only
            3. No sharing in this version
You:      1
Page:     g3 landed: #5 #6 #7 #8.
```

`actl board serve` opens a local dashboard with open decisions, the ticket graph, running agents and token use. Its labels are in
Traditional Chinese for now.

<details>
<summary><b>See the ticket graph</b>: what is running, who works on it, what waits for what</summary>
<br>
<img alt="The dashboard's ticket graph with three integration branches: one in its full test run, two with tickets in progress, and one stuck ticket outlined in red" src="assets/board-dag.png" width="600">
<br><sub>The real dashboard, with made-up sample data.</sub>
</details>

## How strict it is

Choose how strict it is with `actl phase set`:

| Phase | For | What runs |
|---|---|---|
| `explore` | Prototypes | Tickets and workers; no verifier or full regression, and releases are held |
| `iterate` (default) | Active development | Everything in the [README's diagram](../README.md) |
| `stable` | Live systems | Also a reviewer on every ticket, sandboxed agents, and staged releases if you set them up |

## What the scripts enforce

Scheduling, merging and landing are plain Python scripts, not an LLM. Whatever an agent claims:

- **Acceptance tests are blind.** The verifier writes them from the ticket, never sees the worker's code, and they must fail on the old code first.
  Small changes to tests, docs or styling can go without a verifier; the full suite still runs.
- **Tests cannot be weakened to pass.** A fixer that deletes, skips or loosens a test has its round rolled back.
- **`main` moves only on green,** by fast-forward, after the full suite.
- **Protected paths stop.** A change to a file you protect waits until you approve that exact diff.
- **Lessons carry over.** What one run learned is merged into the project's memory and given to the next.

## Commands

| Command | What it does |
|---|---|
| `actl doctor --rehearse` | Checks the setup, then runs your tests the way an agent would, without spending quota |
| `actl new --request "…"` | Turns a request into tickets and dependencies |
| `actl run --forever` | Works the tickets until they land |
| `actl tickets inbox` / `actl tickets list` | What needs an answer / where everything stands |
| `actl phase set iterate --reason "…"` | Changes how strict the checks are: `explore`, `iterate` or `stable` |
| `actl release pause` / `resume` | Holds releases while work keeps landing |
