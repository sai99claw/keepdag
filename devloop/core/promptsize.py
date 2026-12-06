"""An abnormally large prompt (D-147): what the main session reads about it.

Any role's prompt larger than devloop.prompt_max_bytes (checked once, before the run's first command
starts, agents.start), or one no command of the role's chain can take (#82, agents Hand.too_large),
starts no agent, is not counted as a round and is not retried: the caller writes one decision page
for the main session (audience "main") with page_text() and ask(). The record both cases share
(Hand.too_large):

    {"bytes": the prompt's size (UTF-8),
     "max_bytes": devloop.prompt_max_bytes when that is what it is over, else None,
     "commands": [{"command", "limit"}] each command that could not take it (empty when max_bytes),
     "sections": [{"heading", "bytes"}] the largest SECTIONS_SHOWN sections (sections()),
     "prompt": the prompt file in the run dir}

Stdlib and core.pages only.
"""

from . import pages

SECTIONS_SHOWN = 5
PREAMBLE = "(before the first heading)"


def sections(prompt, most=SECTIONS_SHOWN):
    """The `most` largest sections of `prompt`, split at lines that start with "## " (a section is
    its heading line and what follows up to the next one; the text before the first heading is
    PREAMBLE): [{"heading": heading text without "## ", "bytes": UTF-8 size}], largest first, ties
    in prompt order."""
    parts, name, lines = [], PREAMBLE, []
    for line in (prompt or "").splitlines(True):
        if line.startswith("## "):
            if lines:
                parts.append((name, "".join(lines)))
            name, lines = line[3:].strip() or "##", [line]
        else:
            lines.append(line)
    if lines:
        parts.append((name, "".join(lines)))
    rows = [{"heading": h, "bytes": len(text.encode("utf-8", "replace"))} for h, text in parts]
    order = sorted(range(len(rows)), key=lambda i: (-rows[i]["bytes"], i))
    return [rows[i] for i in order[:most]]


def _limits(too_large):
    if too_large.get("max_bytes") is not None:
        return "over devloop.prompt_max_bytes (%d bytes), the size above which a prompt is abnormal" % (
            too_large["max_bytes"])
    cmds = too_large.get("commands") or []
    return "larger than every command of the chain can take (%s)" % (", ".join(
        "%s takes at most %s" % (c.get("command"), "%d bytes" % c["limit"] if c.get("limit") else "less")
        for c in cmds) or "no command")


def headline(too_large, role, where):
    """One line: `role` for `where` (e.g. "#12", "group g3") did not start, its size and the limit."""
    size = too_large.get("bytes")
    return "%s for %s did not start: its prompt is %s, %s" % (
        role, where, "%d bytes" % size if size else "too large", _limits(too_large))


def page_text(too_large, role, where, then=None):
    """The decision page's text: the headline, the largest sections, the prompt file, what was not
    done (`then`: the caller's own line on what it did instead, e.g. that the round was not counted)
    and what the main session can do."""
    out = [headline(too_large, role, where) + "."]
    rows = too_large.get("sections") or []
    if rows:
        out.append("Largest sections of the prompt:")
        out += ["  %s: %d bytes" % (r.get("heading"), r.get("bytes") or 0) for r in rows]
    if too_large.get("prompt"):
        out.append("Prompt file: %s" % too_large["prompt"])
    out.append(then or "No agent started; it was not counted and is not retried by itself.")
    out.append("Options: shorten what fills the largest section (the source of the prompt, or revise the "
               "ticket); or raise devloop.prompt_max_bytes, or add a command that takes this size "
               "(devloop.prompt_limits / the role's chain), then retry; or cancel.")
    return "\n".join(out)


def ask(ref, too_large, role, kind, where=None):
    """The page's question (pages.ask keys) for `ref` (named `where` in the question). `kind`: "ticket" (revise | retry | cancel),
    "fix" (a fix round: rerun | group-cancel), "merge" (a merge before the group's tickets:
    group-ready | group-cancel), or anything else (one ack)."""
    size = too_large.get("bytes")
    question = "%s's prompt for %s is %s, too large: shorten its source, raise the limit, or cancel?" % (
        role, where or ref, "%d bytes" % size if size else "too large")
    why = "the prompt is the problem, not the agent: a run as it is would hit the same limit"
    if kind == "ticket":
        opts = [pages.option("revise", "the opener changes #%s per your words (so its prompt is shorter); it "
                                       "goes back to ready at round 0" % ref),
                pages.option("retry", "#%s goes back to ready as written; raise the limit named above first, "
                                      "or it stops the same way" % ref),
                pages.option("cancel", "#%s is cancelled; tickets that depend on it keep waiting" % ref)]
    elif kind == "fix":
        opts = [pages.option("rerun", "the fix round starts again; raise the limit or shorten the source "
                                      "first, or it stops the same way"),
                pages.option("group-cancel", "the group's tickets are cancelled")]
    elif kind == "merge":
        opts = [pages.option("group-ready", "the merge of main runs again; raise the limit or shorten the "
                                            "source first, or it stops the same way"),
                pages.option("group-cancel", "the group's tickets are cancelled")]
    else:
        opts = [pages.option("ack", "nothing ran; shorten the source or raise the limit, then run it again")]
    return pages.ask(question, opts, why)
