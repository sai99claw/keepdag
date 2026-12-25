#!/usr/bin/env python3
"""board_data : what the board shows, read from the pool and the run folders as plain values.

Every function here reads (the pool snapshot, runs/, the machine-wide cooldown file, the accounts
registry) and returns plain dicts, lists, numbers and strings; nothing renders HTML and nothing
writes. board_render.py turns these values into the page; board.py serves both the page and the
read-only JSON endpoints (/api/status, /api/inbox, /api/accounts, /api/usage).

A number nobody recorded stays None (shown as 「未知」), never 0. Nothing here returns a key, the
content of a key file or of a CLI's sign-in files: an account row says only which kind it is and
whether its files are present.
"""

import calendar
import hashlib
import os
import re
import statistics
import sys
import time
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import chain as chainmod  # noqa: E402
from core import dag as dagmod  # noqa: E402
from core import agents, logtail, memory, osx, slots  # noqa: E402
from core import pages as pagemod  # noqa: E402
from core import phase as phasemod  # noqa: E402
from core.config import aggressive_parallel_now  # noqa: E402
from core.pool import shown_state  # noqa: E402

UNKNOWN = "未知"
STATE_TEXT = {"ready": "待派", "running": "做中", "merged": shown_state("merged"), "landed": shown_state("landed"),
              "stuck": "卡住", "cancelled": "取消"}
GROUP_TEXT = {"open": "收票中", "pr": "PR(待驗)", "fixing": "修紅中", "verified": "已驗,待落地",
              "landed": "已落地", "stuck": "卡住", "cancelled": "取消"}
REASON_TEXT = {"quota": "額度用完"}


def group_state_text(g, now=None):
    """The state cell of a group's row; a fixer waiting for a quota reset says so and until when (with
    `now`, a reset still ahead as its local time and the time left: countdown())."""
    text = GROUP_TEXT.get(g.get("state"), g.get("state"))
    waiting = g.get("waiting") or {}
    if waiting.get("reason") == "quota":
        left = countdown(waiting.get("until"), now) if now is not None else None
        text = "%s(%s,等到 %s)" % (text, REASON_TEXT["quota"], left or waiting.get("until") or "?")
    return text


# ---------------------------------------------------------------- numbers

def tokens(t):
    """(non-cache tokens, cache-read tokens), each None when nothing was recorded."""
    fresh = cached = None
    for row in t.get("cost") or []:
        for key in ("input_tokens", "output_tokens"):
            if isinstance(row.get(key), int):
                fresh = (fresh or 0) + row[key]
        if isinstance(row.get("cache_read_tokens"), int):
            cached = (cached or 0) + row["cache_read_tokens"]
    return fresh, cached


def cache_written(t):
    total = None
    for row in t.get("cost") or []:
        if isinstance(row.get("cache_write_tokens"), int):
            total = (total or 0) + row["cache_write_tokens"]
    return total


def minutes(t):
    start = end = None
    for h in t.get("history") or []:
        if h.get("event") == "dispatched" and start is None:
            start = h.get("at")
        if h.get("event") == "landed":
            end = h.get("at")
    if not start or not end:
        return None
    return round((osx.age(start) - osx.age(end)) / 60.0, 1)


def first_pass(t):
    revised = any(h.get("event") == "revised" for h in t.get("history") or [])
    return int(t.get("round") or 0) == 1 and not revised


def metrics(snap, now=None):
    """The four numbers and what waits for the user: "waiting" is the number of 要你判 cards
    (user_waiting_cards), the same value as the tab title and the badge (#92)."""
    landed = [t for t in snap.tickets.values() if t.get("state") == "landed"]
    finished = [t for t in snap.tickets.values() if t.get("state") in ("landed", "stuck")]
    tok = [sum(x for x in tokens(t) if x is not None) for t in landed if any(x is not None for x in tokens(t))]
    mins = [m for m in (minutes(t) for t in landed) if m is not None]
    asks = [p for p in snap.inbox.values() if p.get("kind") in ("decision", "env")]
    return {
        "tokens": "%s" % format(int(statistics.median(tok)), ",") if tok else UNKNOWN,
        "minutes": "%s 分" % statistics.median(mins) if mins else UNKNOWN,
        "first_pass": "%d / %d" % (sum(first_pass(t) for t in landed), len(landed)) if landed else UNKNOWN,
        "asks": "%.2f" % (len(asks) / float(len(finished))) if finished else UNKNOWN,
        "waiting": "%d 件" % len(user_waiting_cards(snap, time.time() if now is None else now)),
    }


# ---------------------------------------------------------------- stuck categories

CATEGORY_TEXT = {"quota": "額度用完", "slot": "等機器名額", "timeout": "逾時", "red": "紅燈",
                 "decision": "要你決定", "env": "環境", "conflict": "合併衝突", "other": "其他"}


def merge_failed(text):
    """True when a stuck text says a merge of a branch failed (conflict)."""
    for lead in ("merging the latest ", "merging the verifier's branch "):
        i = text.find(lead)
        if i >= 0 and " failed (" in text[i + len(lead):]:
            return True
    return False


def ticket_category(t):
    """Why a stuck or quota-waiting ticket is held, as a CATEGORY_TEXT key; None when it is neither."""
    if (t.get("waiting") or {}).get("reason") == "quota":
        return "quota"
    if t.get("state") != "stuck":
        return None
    st = t.get("stuck") or {}
    reason = st.get("reason")
    text = st.get("text") or ""
    if t.get("feedback"):
        text = "%s\n%s" % (text, t["feedback"][-1])
    if reason in ("quota", "env", "decision"):
        return reason
    if reason in ("hard_block", "prompt"):     # D-147: an abnormally large prompt waits for the main session
        return "decision"
    if reason == "timeout":
        return "slot" if "machine slot" in text else "timeout"
    if reason == "rounds":
        if merge_failed(text):
            return "conflict"
        for row in t.get("cost") or []:
            if row.get("round") == t.get("round") and row.get("outcome") in ("out of quota", "quota"):
                return "quota"
        return "slot" if "no machine slot came free" in text else "red"
    return "other"


GROUP_EVENT_CATEGORY = (("red after", "red"), ("fixer needs a decision", "decision"),
                        ("main kept moving", "conflict"), ("no ticket of the group got merged", "member"),
                        ("waits for the user's manual check", "decision"))


def group_category(snap, g):
    """Why a group is held, as a CATEGORY_TEXT key; None when nothing holds it."""
    if (g.get("waiting") or {}).get("reason") == "quota":
        return "quota"
    if g.get("state") != "stuck":
        pages = [p for p in snap.inbox.values() if not p.get("acked") and str(p.get("ref")) == str(g.get("id"))]
        for kind in ("env", "decision"):
            if any(p.get("kind") == kind for p in pages):
                return kind
        return None
    for h in reversed(g.get("history") or []):
        text = str(h.get("event") or h.get("text") or "")
        for prefix, cat in GROUP_EVENT_CATEGORY:
            if text.startswith(prefix):
                if cat != "member":
                    return cat
                for ident in sorted(g.get("members") or [], key=lambda i: int(i)):
                    t = snap.tickets.get(str(ident))
                    if t and t.get("state") == "stuck":
                        return ticket_category(t)
                return "other"
    return "other"


def clock(now):
    """`now` (seconds since the epoch) in the pool's timestamp format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))


RELEASE_TEXT = {"ok": "成功", "failed": "失敗", "pending": "發版中", "held": "暫緩", "superseded": "被取代"}
QUOTA_GRACE = 300
TICKET_PARAMS = ("ticket", "group", "state", "cat", "q", "done")


def pool_seconds(stamp):
    """A pool timestamp ('YYYY-MM-DDTHH:MM:SSZ') as seconds since the epoch; None when missing or malformed."""
    try:
        return calendar.timegm(time.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


page_subject_finished = pagemod.subject_finished    # the rule lives in core/pages.py (F-10)


def page_subject(snap, p):
    """('ticket', id), ('group', id) or ('other', ref): what an inbox page is about."""
    ref = "" if p.get("ref") is None else str(p.get("ref"))
    if ref in snap.tickets:
        return "ticket", ref
    if ref in snap.groups:
        return "group", ref
    return "other", ref


REQUEST_CAUSE_WANT = {
    "question": "開題者開票前有問題要你回答:在下面寫下回答送出,或按 知道了 關閉",
    "quota": "開題者額度用完,沒有開票:等額度重置後重送,按 知道了 關閉",
    "login": "開題者需要重新登入,沒有開票:登入並執行 login-ok 後重送,按 知道了 關閉",
    "credit": "開題者沒有儲值額度,沒有開票:儲值並執行 login-ok 後重送,按 知道了 關閉",
    "prompt": "開題者的 prompt 太大,沒有開票(給主線處理):按 知道了 關閉",
    "invalid": "開題者沒開出可用的票:看下面的原因,按 知道了 關閉",
    "rejected": "送來的需求被擋下(疑似注入),沒有開票:按 知道了 關閉",
}


def card_want(snap, kind, subject, ref=None, cause=None):
    """The one line a card asks of the user."""
    if kind == "ticket":
        if (snap.tickets[subject] or {}).get("state") == "stuck":
            return "#%s 卡住了:照你的話改、再試一次或取消" % subject
        return "#%s 有一頁要你看" % subject
    if kind == "group":
        g = snap.groups[subject] or {}
        if g.get("state") == "stuck" and g.get("manual_wait"):
            return "%s 綠了,等你看過:看過了就落地(不再重驗),或取消這組" % subject
        if g.get("state") == "stuck":
            return "%s 卡住了:帶著你的話重驗,或取消這組" % subject
        if g.get("paused"):
            return "%s 的 regression 沒跑成:環境修好後重跑" % subject
        return "%s 有一頁要你看" % subject
    if ref == "request":
        return REQUEST_CAUSE_WANT.get(cause, "開題者有一頁要你看")
    return "有一頁要你看(%s)" % ref


def card_details(snap, kind, subject):
    """(category text or None, feedback text or None) of a card about a ticket or group."""
    if kind == "ticket":
        t = snap.tickets[subject] or {}
        cat = ticket_category(t)
        feedback = (t.get("feedback") or [None])[-1]
        if feedback is None and t.get("state") == "stuck":
            feedback = (t.get("stuck") or {}).get("text")
        return (CATEGORY_TEXT.get(cat) if cat else None), feedback
    if kind == "group":
        g = snap.groups[subject] or {}
        cat = group_category(snap, g)
        return (CATEGORY_TEXT.get(cat) if cat else None), (g.get("last_regression") or None)
    return None, None


USER_PAGES = ("login-", "credit-", "human-")     # env pages only a person can settle: a sign-in, a payment


def for_user(snap, kind, subject, page=None):
    """Whether a card is the user's to settle; the main session settles the others. The user's: a
    question the main session asked, a sign-in or payment, a hard_block stop, a group held until the
    user looked at it, and what the opener said about a request the user typed on the board."""
    page = page or {}
    if page.get("audience") == pagemod.MAIN:
        return False
    if page.get("asked_by") == pagemod.MAIN:
        return True
    if kind == "ticket":
        t = snap.tickets.get(subject) or {}
        return t.get("state") == "stuck" and (t.get("stuck") or {}).get("reason") == "hard_block"
    if kind == "group":
        g = snap.groups.get(subject) or {}
        return g.get("state") == "stuck" and bool(g.get("manual_wait"))
    ref = str(page.get("ref") or "")
    return ref.startswith(USER_PAGES) or (ref == "request" and (
        page.get("cause") == "rejected"             # only board input is judged (prompts/web-guard.md)
        or any(isinstance(r, dict) and r.get("via") == "web" for r in page.get("rounds") or [])))


def waiting_cards(snap, now):
    """One dict per thing that waits for an answer, newest first; "user" is True when it is the user's
    (for_user), else the main session settles it. Keys: kind, subject, page ('' when none),
    at (when it began to wait), want, cat, feedback, text (the page's text or None), timeline (href or None);
    a page card whose row carries valid question keys (core/pages.problems() == []) also has question,
    options and recommendation. A question of the main session (asked_by main, #92) is an ask card:
    ask True, ask_question, ask_default, ask_done (its ticket or group has landed); its subject keeps
    its own card (a stuck ticket's buttons stay on that card)."""
    cards = []
    about = set()
    for name, p in snap.inbox.items():
        if p.get("acked") is True or p.get("kind") not in ("decision", "env"):
            continue
        if page_subject_finished(snap, p):
            continue
        kind, subject = page_subject(snap, p)
        if p.get("asked_by") == pagemod.MAIN:
            row = {"ticket": snap.tickets, "group": snap.groups}.get(kind, {}).get(subject) or {}
            cards.append({"kind": kind, "subject": subject, "page": name, "at": p.get("at"),
                          "want": ASK_WANT + str(p.get("ask_question") or ""), "cat": None, "feedback": None,
                          "text": "" if p.get("text") is None else str(p.get("text")), "ask": True, "user": True,
                          "ask_question": str(p.get("ask_question") or ""),
                          "ask_default": str(p.get("ask_default") or ""), "ask_done": row.get("state") == "landed"})
            continue
        about.add((kind, subject))
        cat, feedback = card_details(snap, kind, subject)
        card = {"kind": kind, "subject": subject, "page": name, "at": p.get("at"),
                "want": card_want(snap, kind, subject, subject, cause=p.get("cause")),
                "cat": cat, "feedback": feedback, "user": for_user(snap, kind, subject, p),
                "text": "" if p.get("text") is None else str(p.get("text"))}
        if p.get("cause"):
            card["cause"] = str(p.get("cause"))
        if p.get("audience"):          # issue #67: "main", a page for the main session
            card["audience"] = str(p.get("audience"))
        if p.get("options") and not pagemod.problems(p.get("ref"), p):
            card.update((k, p[k]) for k in pagemod.KEYS)
        cards.append(card)
    for ident, t in snap.tickets.items():
        if t.get("state") == "stuck" and ("ticket", ident) not in about:
            cat, feedback = card_details(snap, "ticket", ident)
            cards.append({"kind": "ticket", "subject": ident, "page": "", "at": (t.get("stuck") or {}).get("at"),
                          "want": card_want(snap, "ticket", ident), "cat": cat, "feedback": feedback, "text": None})
    for gid, g in snap.groups.items():
        if (g.get("state") == "stuck" or g.get("paused")) and ("group", gid) not in about:
            if g.get("paused"):
                at = (g.get("paused") or {}).get("at")
            else:
                at = ((g.get("history") or [{}])[-1] or {}).get("at")
            cat, feedback = card_details(snap, "group", gid)
            cards.append({"kind": "group", "subject": gid, "page": "", "at": at,
                          "want": card_want(snap, "group", gid), "cat": cat, "feedback": feedback, "text": None})
    held = [("ticket", i, t) for i, t in snap.tickets.items() if t.get("state") == "running"]
    held += [("group", i, g) for i, g in snap.groups.items() if g.get("state") == "fixing"]
    for kind, ident, row in held:
        waiting = row.get("waiting") or {}
        until = pool_seconds(waiting.get("until"))
        if waiting.get("reason") != "quota" or until is None or now - until <= QUOTA_GRACE:
            continue
        cat = ticket_category(row) if kind == "ticket" else group_category(snap, row)
        cards.append({"kind": "quota", "subject": ident, "page": "", "at": waiting.get("until"),
                      "want": "%s 等額度重置,已過了 %s 還在等" % ("#" + ident if kind == "ticket" else ident,
                                                             waiting.get("until")),
                      "cat": CATEGORY_TEXT.get(cat) if cat else None, "feedback": waiting.get("text"), "text": None,
                      "of": kind})
    for c in cards:
        c.setdefault("user", for_user(snap, c["kind"], c["subject"]))
        if c["kind"] == "group":
            g = snap.groups.get(c["subject"]) or {}
            c["manual"] = g.get("state") == "stuck" and bool(g.get("manual_wait"))
        of = c.get("of", c["kind"])
        c["timeline"] = None if of == "other" else "?%s=%s" % ("ticket" if of == "ticket" else "group",
                                                             quote(str(c["subject"])))

    def order(c):
        at = pool_seconds(c["at"])
        return (at is None, -(at or 0), str(c["subject"]))
    return sorted(cards, key=order)


def user_waiting_cards(snap, now):
    """The cards of `waiting_cards(snap, now)` that are the user's to settle (for_user)."""
    return [c for c in waiting_cards(snap, now) if c["user"]]


def answered_for_you(snap, users=()):
    """The 代你答的 list (#92): one dict (page, question, action, why, by, at) per acked decision page
    with an `answer` whose `by` is not the user (`user` or a board.allowed_users entry, case and
    surrounding spaces ignored), leaving out pages for the main session (audience main); newest
    acked_at first (ties: page name descending, an unreadable time last), at most ANSWERED_MAX."""
    mine = set(str(u).strip().lower() for u in users if isinstance(u, str))
    out = []
    for name, p in snap.inbox.items():
        answer = p.get("answer") if isinstance(p, dict) else None
        if (not isinstance(answer, dict) or p.get("kind") != "decision" or p.get("acked") is not True
                or p.get("audience") == pagemod.MAIN):
            continue
        by = str(answer.get("by") or "").strip()
        if by == "user" or by.lower() in mine:
            continue
        question = p.get("ask_question")
        if not (isinstance(question, str) and question):
            question = p.get("question")
        if not (isinstance(question, str) and question):
            question = _clip(p.get("text"), ANSWERED_TEXT_MAX)
        out.append({"page": name, "question": question, "action": answer.get("action"),
                    "why": answer.get("why"), "by": answer.get("by"), "at": p.get("acked_at")})
    out.sort(key=lambda r: r["page"], reverse=True)
    out.sort(key=lambda r: (pool_seconds(r["at"]) is None, -(pool_seconds(r["at"]) or 0)))
    return out[:ANSWERED_MAX]


def decide_default(snap, query, now):
    """The tab a page shows when its query names no known tab: 票 when a 票 filter is asked, else 要你判 when
    something waits, else 進行中."""
    query = query or {}
    if any(query.get(k) is not None for k in TICKET_PARAMS):
        return "tickets"
    if not user_waiting_cards(snap, now):
        return "live"
    return "decide"


LIVE_TAIL_LINES = 20
LIVE_TAIL_BYTES = logtail.TAIL_BYTES
LIVE_AGENT_STATE = {"running": "執行中", "slot": "等機器名額"}
LIVE_STAGE_TEXT = {"slot": "等機器名額", "machine": "等整台機器", "preflight": "preflight", "full": "full"}
LIVE_ENDED = "結束了,沒有交件"
LIVE_NO_AGENT = "沒有 agent 在跑"
LIVE_STAGE_MARK = logtail.STAGE_MARK


def live_clock(epoch):
    """A row's start time in local time: 'MM-DD HH:MM:SS'."""
    return time.strftime("%m-%d %H:%M:%S", time.localtime(epoch))


def live_elapsed(seconds):
    """'<m> 分' below an hour (negative counts as 0), '<h> 小時 <m> 分' from an hour on."""
    s = max(0, int(seconds))
    if s < 3600:
        return "%d 分" % (s // 60)
    return "%d 小時 %d 分" % (s // 3600, s % 3600 // 60)


def live_log_lines(path):
    """The lines of a log's last LIVE_TAIL_BYTES; None when it cannot be read."""
    return logtail.lines(path)


def live_tail(path):
    """The last LIVE_TAIL_LINES lines of a log as one text; '' when it cannot be read."""
    return logtail.tail(path, LIVE_TAIL_LINES)


def live_release_step(path):
    """The text after the stage mark on the log's last line that starts with it; None when there is none."""
    return logtail.stage(path)


LIVE_HOLD_MEMORY = ("記憶體不足:可用 %.1f GiB,低於 devloop.min_free_memory_gib %g GiB;"
                    "不派新的 agent,也不開新的 regression")


def live_pid(rec):
    return (rec.get("stamp") or {}).get("pid")


def live_model(rec, command=True):
    """'<command> · <model> · <effort>' of a record, leaving out what it does not have."""
    parts = [rec.get("command")] if command else []
    parts += [rec.get("model"), rec.get("effort")]
    return " · ".join(str(p) for p in parts if p not in (None, ""))


def live_agent_state_text(agent, now=None):
    """An agent's state as the 進行中 tab and the DAG say it; a quota wait names its reset and, while
    that is still ahead of `now` (None = the clock), the time left (#38)."""
    if agent.get("state") == "quota":
        until = pool_seconds(agent.get("until"))
        left = countdown(until, time.time() if now is None else now) if until is not None else None
        return "額度用完,到 %s" % (left or (live_clock(until) if until is not None else "?"))
    return LIVE_AGENT_STATE.get(agent.get("state"), str(agent.get("state")))


def row_until(row):
    """The quota reset stamp of a live row: its waiting agent's 'until' (the row's own record when it has
    no agent); None when there is none."""
    waiter = row.get("waiter")
    rec = waiter[1] if waiter else (row.get("rec") or {})
    return (rec or {}).get("until")


def live_ticket_text(snap, ticket):
    title = (snap.tickets.get(str(ticket)) or {}).get("title")
    return "#%s %s" % (ticket, title or "")


def live_round(rec):
    return "第 %s 輪" % rec.get("round") if rec.get("round") is not None else ""


def live_what(snap, kind, rec):
    """The td.what text of a record's row."""
    if kind == "opener":
        if rec.get("revise") is not None:
            return "改票 #%s" % rec.get("revise")
        return "開題:%s" % rec.get("title") if rec.get("title") is not None else "開題"
    if kind == "agent":
        parts = [rec.get("role")]
        if rec.get("ticket") is not None:
            parts.append(live_ticket_text(snap, rec.get("ticket")))
        elif rec.get("group") is not None:
            parts.append(rec.get("group"))
        parts.append(live_round(rec))
        return " ".join(str(p) for p in parts if p not in (None, ""))
    if kind == "issuer":
        return " ".join(p for p in (live_ticket_text(snap, rec.get("ticket")), live_round(rec)) if p)
    if kind == "regression":
        g = snap.groups.get(str(rec.get("group")))
        if g is None:
            which = UNKNOWN
        else:
            n = g.get("fix_round") or 0
            which = "修第 %s 輪後" % n if n >= 1 else "第一次"
        return "%s %s" % (rec.get("group"), which)
    if kind == "fixer":
        return "%s 第 %s/%s 輪" % (rec.get("group"), rec.get("round"), rec.get("max_rounds"))
    if kind == "merge":   # #75: main merged into an open group's branch before its tickets start
        return "%s 合併 main" % rec.get("group")
    if kind == "release":
        return "%s %s" % (rec.get("group"), str(rec.get("sha") or "")[:12])
    return str(kind)


def live_rows(cfg, snap, now=None):
    """One dict per row of the tab (read only: records, their status and their logs); `now` (None =
    the clock) dates a quota wait's time left."""
    from core import inflight
    recs = [(name, rec, inflight.status(rec)) for name, rec in inflight.records(cfg)]
    recs = [(n, r, s) for n, r, s in recs if s != "handed_in" and r.get("kind") != "hold"]
    running = [(n, r) for n, r, s in recs if s == "running"]
    agents = [(n, r) for n, r in running if r.get("kind") == "agent"]

    def children(rec):
        pid = live_pid(rec)
        return [(n, a) for n, a in agents if pid is not None and a.get("parent") == pid]

    def newest(kids):
        if not kids:
            return None
        best = max(kids, key=lambda na: (pool_seconds((na[1].get("stamp") or {}).get("started")) or 0, na[0]))
        waiters[id(best[1])] = best[0]
        return best[1]

    waiters = {}
    try:
        line = slots.line(cfg)
    except osx.OSFailure:
        line = []

    owned = set()
    for _, r in running:
        if r.get("kind") in ("opener", "fixer", "merge"):
            owned.update(n for n, _ in children(r))
    rows = []
    for name, rec, status in recs:
        kind = rec.get("kind")
        row = {"name": name, "kind": kind, "rec": rec, "what": live_what(snap, kind, rec),
               "model": "", "attrs": {}, "run_dir": None, "log": None, "tail": False}
        if status == "ended":
            row.update(state="ended", text=LIVE_ENDED)
            if kind == "agent":
                row.update(model=live_model(rec), run_dir=rec.get("run_dir"), log=rec.get("log"), tail=True)
            rows.append(row)
            continue
        if kind == "agent":
            if name in owned:
                continue
            row.update(state=rec.get("state"), text=live_agent_state_text(rec, now), agent=rec)
        elif kind == "opener":
            agent = newest(children(rec))
            if agent is None:
                row.update(state="running", text=LIVE_AGENT_STATE["running"], model=live_model(rec, command=False))
                if rec.get("model"):
                    row["attrs"]["data-model"] = rec.get("model")
            else:
                row.update(state="slot" if agent.get("state") == "slot" else "running",
                           text=live_agent_state_text(agent, now), agent=agent)
        elif kind == "issuer":
            if children(rec):
                continue
            row.update(state="running", text=live_line_text(line, rec) or LIVE_NO_AGENT)
        elif kind == "regression":
            stage = rec.get("stage")
            row.update(state="slot" if stage in ("slot", "machine") else "running",
                       text=live_machine_text(cfg) if stage == "machine" else LIVE_STAGE_TEXT.get(stage, str(stage)))
        elif kind in ("fixer", "merge"):
            agent = newest(children(rec))
            if agent is None:
                row.update(state="running", text=LIVE_NO_AGENT)
            else:
                text = live_agent_state_text(agent, now)
                row.update(state=agent.get("state"), agent=agent,
                           text=text if agent.get("state") == "quota" else "agent " + text)
        elif kind == "release" and rec.get("stage") in ("slot", "machine"):
            row.update(state="slot", text=live_machine_text(cfg) if rec["stage"] == "machine"
                       else LIVE_STAGE_TEXT[rec["stage"]])
        elif kind == "release":
            row.update(state="running", text=live_release_step(rec.get("log")) or LIVE_AGENT_STATE["running"],
                       log=rec.get("log"), tail=True)
        else:
            row.update(state="running", text=LIVE_AGENT_STATE["running"])
        agent = row.pop("agent", None)
        row["waiter"] = (waiters.get(id(agent), name), agent) if agent is not None else (name, rec)
        if agent is not None:
            row.update(model=live_model(agent), run_dir=agent.get("run_dir"), log=agent.get("log"), tail=True)
            for attr in ("model", "command"):
                if agent.get(attr):
                    row["attrs"]["data-" + attr] = agent.get(attr)
        rows.append(row)
    for row in rows:
        row["started"] = pool_seconds((row["rec"].get("stamp") or {}).get("started"))
    rows.sort(key=lambda r: (r["state"] == "ended", r["started"] is None, r["started"] or 0, r["name"]))
    live_queue(rows)
    return rows


def live_line_text(line, rec):
    """The position of the live record `rec`'s process in the line for a test place (slots.line), "" when it is not in it (#112)."""
    pid = (rec.get("stamp") or {}).get("pid")
    for k, st in enumerate(line, 1):
        if pid is not None and st.get("pid") == pid:
            return "等測試名額:第 %d 個(共 %d 個在等)" % (k, len(line))
    return ""


def live_machine_text(cfg):
    """The state of a run that waits for the whole machine, with the test runs it waits for (#110): those
    that hold a devloop.max_test_runs place (a light run holds none and is not named)."""
    text = LIVE_STAGE_TEXT["machine"]
    try:
        runs = [h for h in slots.holders(cfg) if h["lock"].startswith("test-")]
    except osx.OSFailure:
        runs = []
    if not runs:
        return text
    names = "、".join(" ".join(str(x) for x in (h.get("project"), h.get("what")) if x) or h["lock"] for h in runs)
    return "%s:等 %d 組測試跑完(%s)" % (text, len(runs), names)


def live_queue(rows):
    """Number the rows that wait for a machine slot (a regression or release waiting for the whole machine is not one):
    data-queue k/n by the waiting record's `since`, oldest first."""
    queued = [r for r in rows if r["state"] == "slot" and not (r["kind"] in ("regression", "release")
                                                              and r["rec"].get("stage") == "machine")]

    def order(r):
        name, rec = r["waiter"]
        since = pool_seconds(rec.get("since"))
        return (since is None, since or 0, name)
    for k, r in enumerate(sorted(queued, key=order), 1):
        r["text"] = "等機器名額:第 %d 個(共 %d 個在等)" % (k, len(queued))
        r["attrs"]["data-queue"] = "%d/%d" % (k, len(queued))


def dep_satisfied(snap, ident):
    """True when dependency `ident` no longer holds its dependents back: landed, or merged in a group
    that is still open (the dependent joins that group)."""
    t = snap.tickets.get(ident)
    if t is None:
        return False
    if t.get("state") == "landed":
        return True
    return t.get("state") == "merged" and (snap.groups.get(str(t.get("group"))) or {}).get("state") == "open"


def controller_alive(cfg):
    """True when <worktree_root>/controller.lock holds a JSON object whose stamp is not dead
    (a config without a worktree root has no lock)."""
    root = getattr(cfg, "worktree_root", None)
    if not root:
        return False
    try:
        lock = osx.read_json(os.path.join(root, "controller.lock"))
    except osx.OSFailure:
        lock = None
    return isinstance(lock, dict) and not osx.stamp_dead(lock)


def live_ticket_rows(snap, cfg=None):
    """One row per ready ticket: 待派, or 等 <unsatisfied dependencies / earlier group> 落地."""
    parallel = aggressive_parallel_now(cfg)
    rows = []
    for ident in sorted((i for i, t in snap.tickets.items() if t.get("state") == "ready"), key=_num_key):
        waits = []
        for d in dagmod.deps(snap.dag, ident):
            if not dep_satisfied(snap, d):
                t = snap.tickets.get(d)
                label = "不存在" if t is None else STATE_TEXT.get(t.get("state"), t.get("state"))
                waits.append("#%s(%s)" % (d, label))
        if not waits and not parallel:
            gid = str(snap.tickets[ident].get("group") or "")
            earlier = chainmod.start_wait(snap, gid) if gid else None
            if earlier is not None:
                waits.append(earlier)
        rows.append({"name": "ticket-" + ident, "kind": "ticket", "state": "deps" if waits else "ready",
                     "text": "等 %s 落地" % "、".join(waits) if waits else STATE_TEXT["ready"],
                     "what": live_ticket_text(snap, ident), "model": "", "attrs": {"data-ticket": ident},
                     "run_dir": None, "log": None, "tail": False, "rec": {}, "started": None, "bare": True})
    return rows


def live_hold_rows(cfg):
    """One row for a live hold-memory record (the controller holds new work back, #145); a dead one gives none."""
    from core import inflight
    rows = []
    for name, rec in inflight.records(cfg):
        if rec.get("kind") != "hold" or rec.get("reason") != "memory" or inflight.status(rec) != "running":
            continue
        try:
            text = LIVE_HOLD_MEMORY % (rec["available"] / 2 ** 30, rec["setting"])
        except (KeyError, TypeError):
            continue
        rows.append({"name": name, "kind": "hold", "state": "memory", "text": text, "what": "controller",
                     "model": "", "attrs": {}, "run_dir": None, "log": None, "tail": False, "rec": rec,
                     "started": pool_seconds(rec.get("since")), "bare": True})
    return rows


def live_decision_rows(snap, now):
    """One row per card, the user's and those the main session settles without a page of its own, with a
    link to the 要你判 tab."""
    rows = []
    for c in waiting_cards(snap, now):
        if c.get("audience") == pagemod.MAIN:
            continue
        what = live_ticket_text(snap, c["subject"]) if c["kind"] == "ticket" else str(c["subject"])
        rows.append({"name": "decision-" + str(c["subject"]), "kind": "decision", "state": "decision",
                     "text": c["want"], "what": what, "model": "", "attrs": {"data-subject": str(c["subject"])},
                     "run_dir": None, "log": None, "tail": False, "rec": {}, "started": None, "bare": True,
                     "link": True})
    return rows


def live_idle_reason(cfg, snap, now):
    """(reason, sentence): why nothing runs, the first of none, decision, controller, deps, dispatch."""
    ready = [i for i, t in snap.tickets.items() if t.get("state") == "ready"]
    work = bool(ready) or any(t.get("state") == "running" for t in snap.tickets.values()) or any(
        g.get("state") in ("open", "pr", "fixing", "verified") and not g.get("paused")
        for g in (v or {} for v in snap.groups.values()))
    cards = user_waiting_cards(snap, now)
    if not work:
        if not cards:
            held = len(waiting_cards(snap, now))
            if held:
                return "main", "沒有在跑的;剩下 %d 件等主線處理。" % held
            return "none", "沒有在跑的,也沒有待做的事。"
        return "decision", "沒有在跑的;剩下的都在等你判(要你判 %d 件)。" % len(cards)
    if not controller_alive(cfg):
        return "controller", "controller 沒在跑:actl run(或 actl run --forever)才會派工與驗證。"
    if ready:
        parallel = aggressive_parallel_now(cfg)
        blocked = {i: [d for d in dagmod.deps(snap.dag, i) if not dep_satisfied(snap, d)] for i in ready}
        group_wait = {}
        if not parallel:
            for i in ready:
                gid = str((snap.tickets.get(i) or {}).get("group") or "")
                earlier = chainmod.start_wait(snap, gid) if gid else None
                if earlier is not None:
                    group_wait[i] = earlier
        if all(blocked[i] or i in group_wait for i in ready):
            first = next(i for i in dagmod.topo(snap.dag) if i in blocked)
            if blocked[first]:
                return "deps", "沒有可派的票;下一張 #%s 在等 #%s 落地。" % (first, blocked[first][0])
            return "deps", "沒有可派的票;下一張 #%s 在等 %s 落地。" % (first, group_wait[first])
    return "dispatch", "沒有在跑的;controller 下一輪就會接手。"


ASK_WANT = "主線問你:"
ASK_DEFAULT = "建議:"
ASK_PROCEEDS = "不等你回:工作照建議先做下去。"
ASK_DONE = "已照建議做完(已落地);改成會當作新的改動。"
ANSWERED_MAX = 20           # entries in 代你答的
ANSWERED_TEXT_MAX = 300     # a 代你答的 entry's text when its page has no question
ACT_LABELS = {"revise": "照我的話改", "retry": "再試一次", "cancel": "取消", "approve": "核准(只在主線 CLI)", "group-ready": "帶著我的話重驗",
              "group-cancel": "取消這組", "rerun": "環境修好了,重跑", "release": "重跑發版", "ack": "知道了",
              "accept": "照建議", "change": "改成"}
MANUAL_READY_LABEL = "看過了,落地"   # group-ready on a group waiting for the manual check (#45): it lands, no re-verify


def act_label(c, action):
    """The button text of `action` on card `c`: group-ready lands a group waiting for the user's
    manual check without verifying it again, so it is not called 重驗 there."""
    if action == "group-ready" and c.get("manual"):
        return MANUAL_READY_LABEL
    return ACT_LABELS[action]


NOTE_ACTIONS = ("revise", "retry", "cancel", "group-ready", "group-cancel", "rerun")   # options with a note box


def card_actions(snap, c):
    """The button values a card offers, in order: by the card's kind and its subject's state, then ack
    when the card has a page. A quota card has none; a question of the main session (an ask card) has
    only its two answers, accept and change."""
    if c.get("ask"):
        return ["accept", "change"]
    if c["kind"] == "quota":
        return []
    out = []
    if c["kind"] == "ticket" and (snap.tickets.get(c["subject"]) or {}).get("state") == "stuck":
        out = ["revise", "retry", "cancel"]
    elif c["kind"] == "group":
        g = snap.groups.get(c["subject"]) or {}
        if g.get("state") == "stuck":
            out = ["group-ready", "group-cancel"]
        elif g.get("paused"):
            out = ["rerun"]
    if c["page"]:
        out.append("ack")
    return out


def last_act_text(meta, rc, tail):
    """The last-act line of a card: what was pressed, by whom, and how it ended."""
    status = {None: "處理中", "0": "完成", "3": "要你決定(看收件匣)", JOB_DIED: "中斷(程序已不在)"}.get(rc)
    if status is None:
        status = "沒有執行(rc %s):%s" % (rc, tail)
    who = " · %s" % meta["by"] if meta.get("by") else ""
    return "上次的動作:%s%s · %s" % (meta.get("what") or "", who, status)


def last_acts(cfg):
    """{(subject, page): last-act text} for the newest runs/web job of each card a button started."""
    out = {}
    for name in job_names(cfg):
        meta, rc, tail = job_state(os.path.join(jobs_dir(cfg), name))
        subject = meta.get("subject")
        if subject is None:
            continue
        key = (str(subject), str(meta.get("page") or ""))
        if key in out:
            continue
        out[key] = last_act_text(meta, rc, tail)
    return out


# ---------------------------------------------------------------- tab: 票

FILTER_STATES = ("ready", "running", "merged", "landed", "stuck", "cancelled")
DONE_STATES = ("landed", "cancelled")


def ticket_filters(query):
    """The 票 tab's filters from the page query: state, group, cat, q (stripped) and done (bool)."""
    query = query or {}
    return {"state": query.get("state") or "", "group": query.get("group") or "", "cat": query.get("cat") or "",
            "q": (query.get("q") or "").strip(), "done": query.get("done") == "1"}


def ticket_shown(t, f):
    """True when ticket t passes filters f (from ticket_filters); all given filters must hold."""
    state = t.get("state")
    if f["state"]:
        if state != f["state"]:
            return False
    elif state in DONE_STATES and not f["done"]:
        return False
    if f["group"] == "none":
        if t.get("group"):
            return False
    elif f["group"] and t.get("group") != f["group"]:
        return False
    if f["cat"] and ticket_category(t) != f["cat"]:
        return False
    if f["q"]:
        q = f["q"]
        ident = q[1:] if q.startswith("#") else q
        if q.lower() not in str(t.get("title") or "").lower() and str(t.get("id")) != ident:
            return False
    return True


def group_shown(snap, g, f):
    """True when group g passes filters f; state and q do not apply to groups."""
    if g.get("state") in DONE_STATES and not f["done"]:
        return False
    if f["group"] and g.get("id") != f["group"]:
        return False
    if f["cat"] and group_category(snap, g) != f["cat"]:
        return False
    return True


TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def detail_wanted(query):
    """('ticket', N), ('group', gN) or None. A group alone (no tab=) is a detail page; with tab= it is
    the 票 tab's filter, which the filter form always sends with tab=tickets."""
    query = query or {}
    if query.get("ticket"):
        return "ticket", str(query["ticket"])
    if query.get("group") and not query.get("tab"):
        return "group", str(query["group"])
    return None


def run_start(row):
    """A cost row's start in the pool's time format: 'at' minus 'seconds', rounded down to the
    whole second; 'at' itself when it has no seconds or cannot be read."""
    import calendar
    import math
    at = row.get("at")
    seconds = row.get("seconds")
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
        return at
    try:
        end = calendar.timegm(time.strptime(at, TIME_FORMAT))
    except (TypeError, ValueError, OverflowError):
        return at
    return clock(math.floor(end - seconds))


def timeline(history, rows):
    """[(kind, at, item)] of history events and cost rows in time order; at equal times events
    before runs; otherwise the stored order (the sort is stable)."""
    entries = [("event", h.get("at"), h) for h in history or [] if isinstance(h, dict)]
    entries += [("run", run_start(r), r) for r in rows or [] if isinstance(r, dict)]
    return sorted(entries, key=lambda x: (str(x[1] or ""), 0 if x[0] == "event" else 1))


def feedback_text(t, round_no):
    """The kept feedback entry of round `round_no` without its 'round R:' lead, or None."""
    lead = "round %s:" % round_no
    for entry in (t or {}).get("feedback") or []:
        if isinstance(entry, str) and entry.startswith(lead):
            return entry[len(lead):].strip()
    return None


def seconds_text(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return UNKNOWN
    return "%d 秒" % round(value)


def subagent_tokens(row):
    """A cost row's subagent input + output + cache read, or None unless all three are integers."""
    vals = [row.get(k) for k in ("subagent_input_tokens", "subagent_output_tokens", "subagent_cache_read_tokens")]
    if all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
        return sum(vals)
    return None


def cost_value(row, key):
    """One cell of the cost table; 未知 for a value nobody recorded, never 0."""
    if key == "model":
        return agents.model_text(row) or UNKNOWN
    if key == "subagent":
        v = subagent_tokens(row)
        return UNKNOWN if v is None else format(v, ",")
    v = row.get(key)
    if v is None or v == "":
        return UNKNOWN
    if key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
        return format(v, ",") if isinstance(v, int) and not isinstance(v, bool) else UNKNOWN
    if key == "usd":
        return money(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else UNKNOWN
    if key == "seconds":
        return "%d" % round(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else UNKNOWN
    return str(v)


DAG_ROLE_TEXT = {"worker": "worker", "worker_simple": "worker", "verifier": "驗證者寫案例", "verifier_simple": "驗證者寫案例", "reviewer": "覆核"}
NO_GROUP = "未分組"
BLOCKED_TEXT, BLOCKER_TEXT = "被卡住", "卡住的源頭"
WAIT_PATH_TEXT, MEMBER_TEXT = "等待路徑", "組內待做"


def _num_key(ident):
    ident = str(ident)
    return (0, int(ident), "") if ident.isdigit() else (1, 0, ident)


def dag_blockers(snap):
    """Ids of tickets that keep their dependents waiting for good: stuck, cancelled, or merged into a
    stuck group (ticket_controller.can_start_now only starts a ticket on landed or same-open-group
    merged dependencies)."""
    out = set()
    for ident, t in snap.tickets.items():
        state = t.get("state")
        if state in ("stuck", "cancelled"):
            out.add(ident)
        elif state == "merged" and (snap.groups.get(t.get("group") or "") or {}).get("state") == "stuck":
            out.add(ident)
    return out


def dag_blocked(snap, blockers):
    """{ready ticket id: sorted ids of the blockers its depends_on chain reaches}, stopping at landed
    tickets and at blockers; ready tickets that reach none are left out."""
    out = {}
    for ident, t in snap.tickets.items():
        if t.get("state") != "ready":
            continue
        found, seen, todo = set(), {ident}, list(dagmod.deps(snap.dag, ident))
        while todo:
            d = todo.pop()
            if d in seen:
                continue
            seen.add(d)
            if d in blockers:
                found.add(d)
                continue
            if (snap.tickets.get(d) or {}).get("state") == "landed":
                continue
            todo.extend(dagmod.deps(snap.dag, d))
        if found:
            out[ident] = sorted(found, key=_num_key)
    return out


def dag_shown(snap, blocked, done):
    """Ids the DAG tab draws: everything with done, else all but landed and cancelled tickets, plus
    the cancelled blockers a shown ticket waits on."""
    if done:
        return set(snap.tickets)
    shown = set(i for i, t in snap.tickets.items() if t.get("state") not in ("landed", "cancelled"))
    for ident in list(shown):
        shown.update(b for b in blocked.get(ident, ()) if b in snap.tickets)
    return shown


def dag_layers(snap, shown):
    """{id: layer}: 0 without shown dependencies, else 1 + the largest layer among them."""
    layers = {}

    def layer(ident, path):
        if ident in layers:
            return layers[ident]
        path = path | {ident}
        below = [layer(d, path) for d in dagmod.deps(snap.dag, ident) if d in shown and d not in path]
        layers[ident] = 1 + max(below) if below else 0
        return layers[ident]

    for ident in sorted(shown, key=_num_key):
        layer(ident, frozenset())
    return layers


def dag_lanes(snap, shown):
    """[(group id, label)] for the lanes that hold a shown ticket, newest first (the DAG flows top to
    bottom from new to old): 未分組 ('') first (tickets no group took yet), then ids the pool has no group
    for (natural order, highest first), then the pool's groups in reverse chain.sequence order: the
    group that lands last in the chain on top, the landed and cancelled groups at the bottom (newest
    creation first)."""
    gids = set((snap.tickets[i].get("group") or "") for i in shown)
    seq = chainmod.sequence(snap)
    out = [("", NO_GROUP)] if "" in gids else []
    unknown = sorted((g for g in gids if g and g not in seq), key=chainmod._natural, reverse=True)
    for gid in unknown + [g for g in reversed(seq) if g in gids]:
        g = snap.groups.get(gid)
        out.append((gid, group_state_text(g) if g else UNKNOWN))
    return out


TICKET_EDGE_TEXT = "票相依:箭頭從被依賴的票指向等它的票"
GROUP_EDGE_TEXT = {"deps": "組相依:組裡的票依賴另一組的票", "after": "組排在後(actl dag after)",
                   "hold": "鏈上等前一組落地"}


def dag_group_edges(snap, gids):
    """[(from group, to group, kinds)] between the lanes `gids`: `to` waits for `from`. kinds is a sorted
    tuple of 'deps' (a ticket of `to` depends on a ticket of `from`, neither ticket cancelled), 'after'
    (dag.json's group_after lists `from` under `to`, D-099) and, only when neither of those links the
    pair, 'hold' (`from` is the earlier group that holds the chain for `to`, chain.waits_for). Ordered
    by `to`, then `from`, in the order of `gids`."""
    gids = [g for g in gids if g]
    known = set(gids)
    kinds = {}
    for ident, t in snap.tickets.items():
        b = (t or {}).get("group")
        if b not in known or t.get("state") == "cancelled":
            continue
        for d in dagmod.deps(snap.dag, ident):
            dt = snap.tickets.get(d) or {}
            a = dt.get("group")
            if a in known and a != b and dt.get("state") != "cancelled":
                kinds.setdefault((a, b), set()).add("deps")
    for b, firsts in chainmod.after_edges(snap).items():
        for a in firsts:
            if a in known and b in known and a != b:
                kinds.setdefault((a, b), set()).add("after")
    for b in gids:
        if b not in snap.groups:
            continue
        a = chainmod.waits_for(snap, b)
        if a in known and (a, b) not in kinds:
            kinds[(a, b)] = {"hold"}
    place = dict((g, i) for i, g in enumerate(gids))
    return [(a, b, tuple(sorted(k))) for (a, b), k in sorted(kinds.items(), key=lambda kv: (place[kv[0][1]], place[kv[0][0]]))]


def _clip(text, n):
    text = "" if text is None else str(text)
    return text if len(text) <= n else text[:n - 1] + "…"


DAG_NOW_KINDS = ("regression", "fixer", "merge", "release")


def dag_group_rows(gid, rows):
    """The live rows of one group's regression / fixer / release, in live_rows order."""
    return [r for r in (rows or []) if r.get("kind") in DAG_NOW_KINDS and str(r["rec"].get("group")) == gid]


def dag_now_parts(row):
    """The title parts of one running row: what runs, then '<HH:MM> 起' and the elapsed text (added by the caller)."""
    kind, rec = row["kind"], row["rec"]
    if kind == "regression":
        return ["regression " + row["text"]]
    if kind == "fixer":
        return ["修補第 %s/%s 輪" % (rec.get("round"), rec.get("max_rounds")), row["text"]]
    if kind == "merge":
        return ["合併 main", row["text"]]
    return ["發版 " + row["text"]]


def dag_last_regression(summary):
    """(part text, red count or None) of a group's last regression summary; ('', None) when unknown."""
    text = "" if summary is None else str(summary).strip()
    if not text:
        return "", None
    first = text.splitlines()[0]
    prefix = "上次 regression:"
    m = re.match(r"^(\d+) failing:", first)
    if text == "green":
        return prefix + "綠", None
    if m:
        return prefix + "紅 %s 條" % m.group(1), m.group(1)
    if text.startswith("environment not usable"):
        return prefix + "環境不能用", None
    if text.startswith("could not measure"):
        return prefix + "沒量到", None
    return prefix + _clip(first, 30), None


def dag_node_live(ident, rows, cfg, now):
    """[(text, attrs)] one per live run of ticket `ident` (agent, issuer, revising opener), in live_rows order."""
    out = []
    mx = getattr(cfg, "max_rounds", None)
    for row in rows or []:
        rec, kind = row["rec"], row["kind"]
        if kind == "agent":
            mine = rec.get("ticket") is not None and str(rec.get("ticket")) == ident
        elif kind == "issuer":
            mine = rec.get("ticket") is not None and str(rec.get("ticket")) == ident
        elif kind == "opener":
            mine = rec.get("revise") is not None and str(rec.get("revise")) == ident
        else:
            mine = False
        if not mine or row["state"] == "ended":
            continue
        attrs = {}
        if kind == "agent":
            role = rec.get("role")
            attrs["data-role"] = str(role)
            head = DAG_ROLE_TEXT.get(role, str(role))
        elif kind == "issuer":
            attrs["data-role"] = "issuer"
            head = "issuer"
        else:
            attrs["data-role"] = "opener"
            head = "改題中"
        if kind != "opener" and rec.get("round") is not None:
            head += " 第 %s/%s 輪" % (rec.get("round"), mx)
        parts = [head]
        model = row["attrs"].get("data-model")
        if model:
            parts.append(str(model))
        if kind == "issuer":
            parts.append(row["text"])
        if row["started"] is not None and now is not None:
            parts.append(live_elapsed(now - row["started"]))
        if row["state"] in ("slot", "quota") and kind != "issuer":
            parts.append(row["text"])
            attrs["data-wait"] = row["state"]
            left = countdown(row_until(row), now) if row["state"] == "quota" and now is not None else None
            if left:
                attrs["data-left"] = left
            if row["attrs"].get("data-queue"):
                attrs["data-queue"] = row["attrs"]["data-queue"]
        out.append((" · ".join(parts), attrs))
    return out


def dag_group_now(cfg, g, gid, rows):
    """What group `gid` does right now, from its first live row (dag_group_rows); its state text when nothing runs."""
    for row in dag_group_rows(gid, rows):
        kind, rec = row["kind"], row["rec"]
        if kind == "regression":
            return "regression 等機器名額" if row["state"] == "slot" else "regression 跑中"
        if kind == "fixer":
            mx = rec.get("max_rounds")
            if mx is None:
                mx = getattr(cfg, "max_rounds", None)
            return "修補第 %s/%s 輪" % (rec.get("round"), mx)
        if kind == "merge":
            return "合併 main"
        return "發版中"
    return group_state_text(g)


def dag_dep_group(snap, ident):
    """(group id, group) when dependency `ident` is merged in a group of the pool that is not open, else None."""
    t = snap.tickets.get(ident) or {}
    gid = str(t.get("group") or "")
    g = snap.groups.get(gid) if gid else None
    if t.get("state") == "merged" and g is not None and g.get("state") != "open":
        return gid, g
    return None


def dag_unsatisfied(snap, ident):
    """The dependencies of `ident` that are not satisfied (dep_satisfied), in numeric order, once each."""
    return sorted(set(d for d in dagmod.deps(snap.dag, ident) if not dep_satisfied(snap, d)), key=_num_key)


def dag_dep_wait_text(cfg, snap, d, rows):
    """The wait part for one unsatisfied dependency `d` of a ready ticket."""
    t = snap.tickets.get(d)
    if t is None:
        return "#%s 不存在" % d
    state = t.get("state")
    if state == "stuck":
        return "等你判 #%s" % d
    if state == "cancelled":
        return "#%s 已取消,不會落地" % d
    if state == "merged":
        merged_in = dag_dep_group(snap, d)
        if merged_in is not None:
            gid, g = merged_in
            return "等 %s 落地 — %s" % (gid, dag_group_now(cfg, g, gid, rows))
        return "等 #%s 落地" % d
    return "等 #%s(%s)" % (d, STATE_TEXT.get(state, state))


def dag_waits(cfg, snap, shown, rows):
    """{shown ready id: (kind, text, unsatisfied dependency ids, member group or '')}; kind is deps, group,
    controller, parallel or next, in the order ticket_controller.dispatch waits for them."""
    ready = sorted((i for i in shown if (snap.tickets.get(i) or {}).get("state") == "ready"), key=_num_key)
    if not ready:
        return {}
    parallel = aggressive_parallel_now(cfg)
    alive = controller_alive(cfg)
    running = sum(1 for t in snap.tickets.values() if t.get("state") == "running")
    mx = getattr(cfg, "max_parallel", None)
    out = {}
    for ident in ready:
        member = str(snap.tickets[ident].get("group") or "")
        on = dag_unsatisfied(snap, ident)
        earlier = None if (parallel or not member) else chainmod.start_wait(snap, member)
        if on:
            parts = []
            for d in on:
                part = dag_dep_wait_text(cfg, snap, d, rows)
                if part not in parts:
                    parts.append(part)
            out[ident] = ("deps", "、".join(parts), on, member)
        elif earlier is not None:
            out[ident] = ("group", "等 %s 落地" % earlier, [], member)
        elif not alive:
            out[ident] = ("controller", "controller 沒在跑", [], member)
        elif mx is not None and running >= mx:
            out[ident] = ("parallel", "等空位(同時最多 %s 張在做)" % mx, [], member)
        else:
            out[ident] = ("next", "下一輪派出", [], member)
    return out


def dag_wait_marks(snap, shown, waits):
    """(set of (dependency, ready id) edges that get class 'wait', [(group id, ready id, stuck)] lane lines).
    An edge d->R gets 'wait' when the walk over unsatisfied dependencies from d reaches a moving source:
    a running ticket, a ready ticket without unsatisfied dependencies, or a ticket merged in a group
    that is neither open nor stuck. Dependencies merged in a not-open group get a lane line instead."""
    memo = {}

    def moving(x, path):
        if x in memo:
            return memo[x]
        t = snap.tickets.get(x)
        state = (t or {}).get("state")
        if t is None or state in ("stuck", "cancelled"):
            res = False
        elif state == "running":
            res = True
        elif state == "merged":
            merged_in = dag_dep_group(snap, x)
            res = merged_in is not None and merged_in[1].get("state") != "stuck"
        elif state == "ready":
            deps = dag_unsatisfied(snap, x)
            on = [d for d in deps if d not in path]
            res = not deps or any(moving(d, path | {x}) for d in on)
            if len(on) < len(deps) and not res:
                return False  # cut by a cycle: not final, do not memoize
        else:
            res = False
        memo[x] = res
        return res

    edges, lanes = set(), []
    for ident in sorted(waits, key=_num_key):
        kind, _, on, _ = waits[ident]
        if kind != "deps":
            continue
        for d in on:
            merged_in = dag_dep_group(snap, d)
            if merged_in is not None:
                gid, g = merged_in
                line = (gid, ident, g.get("state") == "stuck")
                if line not in lanes:
                    lanes.append(line)
                continue
            if d in shown and moving(d, frozenset([ident])):
                edges.add((d, ident))
    return edges, lanes


def opener_page_lead(snap, page):
    """Who answers an opener's page: the user or the main session."""
    return "要你判:" if for_user(snap, *page_subject(snap, page), page=page) else "等主線:"


def opener_pages(snap):
    """[(name, page)] of the unanswered decision pages an opener raised, newest first."""
    out = []
    for name, p in (getattr(snap, "inbox", None) or {}).items():
        if p.get("kind") != "decision" or p.get("acked") is True:
            continue
        text = str(p.get("text") or "")
        if (str(p.get("ref")) == "request" or text.startswith("input from the ")
                or (text.startswith("#%s needs your decision (raised by the " % p.get("ref")))):
            out.append((name, p))
    out.sort(key=lambda np: (pool_seconds(np[1].get("at")) or 0, np[0]), reverse=True)
    return out


def dag_opening(snap, live, now):
    """The 待開 lane's items: [(attrs, text, href)] for running openers, then their unanswered pages."""
    items = []
    for row in live or []:
        if row.get("kind") != "opener" or row.get("state") == "ended":
            continue
        started = row.get("started")
        text = "%s · %s" % (_clip(live_what(snap, "opener", row["rec"]), 40),
                            live_elapsed((now or 0) - started if started is not None and now is not None else 0))
        if row.get("state") in ("slot", "quota"):
            text += " · " + str(row.get("text"))
        items.append(({"data-kind": "opener", "data-name": row["name"]}, text, None))
    for name, p in opener_pages(snap):
        q = p.get("question")
        first = (str(p.get("text") or "").splitlines() or [""])[0]
        items.append(({"data-kind": "page", "data-page": name},
                      opener_page_lead(snap, p) + _clip(q if isinstance(q, str) and q else first, 40), "?tab=decide"))
    return items


# ---------------------------------------------------------------- tab: Token

TOKEN_DAYS = 30
TOKEN_MEASURES = (("input_tokens", "輸入"), ("output_tokens", "輸出"), ("cache_read_tokens", "快取讀"),
                  ("cache_write_tokens", "快取寫"), ("usd", "美元"))
NO_ROWS = "—"


def _number(value, measure):
    """The row's value for `measure` when it is a number, else None (bools are not numbers)."""
    if isinstance(value, bool):
        return None
    if measure == "usd":
        return value if isinstance(value, (int, float)) else None
    return value if isinstance(value, int) else None


def cost_rows(snap):
    """Every cost row the pool holds: tickets', integration branches', memory runs' and inbox pages'
    (an opener run that opened no ticket keeps its row on the decision page it wrote)."""
    return memory.cost_rows(snap)


def run_count(rows):
    """How many agent runs the rows stand for: the shares of one split opener run (rows that carry
    split_over) count once per distinct run_dir; every other row counts once."""
    split = set(r.get("run_dir") for r in rows if r.get("split_over"))
    return len(split) + sum(1 for r in rows if not r.get("split_over"))


def row_day(row):
    """The local date (YYYY-MM-DD) of a row's UTC 'at', or None when it cannot be read."""
    import calendar
    try:
        return time.strftime("%Y-%m-%d", time.localtime(
            calendar.timegm(time.strptime(row.get("at"), "%Y-%m-%dT%H:%M:%SZ"))))
    except (TypeError, ValueError, OverflowError):
        return None


def token_days(now):
    """The TOKEN_DAYS local dates ending on the local date of `now`, oldest first."""
    import datetime
    last = datetime.date(*time.localtime(now)[:3])
    return [(last - datetime.timedelta(days=i)).isoformat() for i in range(TOKEN_DAYS - 1, -1, -1)]


def measure_sum(rows, measure):
    """(sum, rows without a number); the sum is None when no row has one."""
    total, missing = None, 0
    for row in rows:
        v = subagent_tokens(row) if measure == "subagent" else _number(row.get(measure), measure)
        if v is None:
            missing += 1
        else:
            total = (total or 0) + v
    return total, missing


def money(value):
    return "$%.2f" % value


def measure_text(value, measure):
    return money(value) if measure == "usd" else format(value, ",")


def cell(rows, measure):
    """The cell rule: '—' for no rows, 未知 when no row has a number, else the sum and '(k 筆未知)'."""
    if not rows:
        return NO_ROWS
    total, missing = measure_sum(rows, measure)
    if total is None:
        return UNKNOWN
    return measure_text(total, measure) + ("(%d 筆未知)" % missing if missing else "")


def ticket_tokens(t):
    """input + output + cache read over the ticket's rows; None when none of them has any."""
    known = [x for x in tokens(t) if x is not None]
    return sum(known) if known else None


def ticket_dollars(t):
    return measure_sum(t.get("cost") or [], "usd")[0]


def ticket_complexity(t):
    if t.get("complexity"):
        return t["complexity"]
    return "complex" if t.get("needs_review") is True else "simple"


def median_text(values, fmt):
    if not values:
        return UNKNOWN
    return "%s(%d 張)" % (fmt(statistics.median(values)), len(values))


TABLE_MEASURES = TOKEN_MEASURES[:-1] + (("subagent", "子代理"),) + TOKEN_MEASURES[-1:]


# ---------------------------------------------------------------- tab: 主機

HOST_WINDOWS = (("24h", "近 24 小時", 288, 300), ("7d", "近 7 天", 168, 3600))   # name, label, buckets, seconds
# name, title, unit, fields, the newest sample's field drawn as the limit line
HOST_CHARTS = (("cpu", "CPU 用量", "%", ("cpu_percent",), None),
               ("load", "系統負載", "個程序", ("load1", "load5"), "cpus"),
               ("memory", "可用記憶體", "GiB", ("mem_available",), None),
               ("disk", "磁碟剩餘", "GiB", ("disk_free",), None),
               ("agents", "agent 與測試名額", "個", ("agents", "slots_used"), "slots"))
HOST_NAMES = {"cpu_percent": "CPU 用量", "load1": "1 分鐘平均", "load5": "5 分鐘平均", "cpus": "CPU 核心數",
              "mem_available": "可用記憶體", "disk_free": "磁碟剩餘", "agents": "在跑的 agent",
              "slots_used": "用掉的測試名額", "slots": "名額上限"}
HOST_TOPS = {"cpu": 100.0}       # charts with a fixed top; the others fit their data
HOST_GIB_FIELDS = ("mem_available", "disk_free")


def host_samples(path):
    """[(epoch, sample)] of one host file, read once; lines that are not JSON objects with a
    parseable 'at' are skipped."""
    import calendar
    import json
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    sample = json.loads(line)
                    at = calendar.timegm(time.strptime(sample["at"], "%Y-%m-%dT%H:%M:%SZ"))
                except (ValueError, TypeError, KeyError, OverflowError):
                    continue
                if isinstance(sample, dict):
                    out.append((at, sample))
    except OSError:
        return []
    return out


def host_files(cfg):
    """{NAME: path} for every NAME.jsonl in <worktrees>/runs/host/."""
    from core import host as hostmod
    folder = hostmod.host_dir(cfg)
    try:
        names = os.listdir(folder)
    except OSError:
        return {}
    return dict((n[:-len(".jsonl")], os.path.join(folder, n)) for n in names
                if n.endswith(".jsonl") and len(n) > len(".jsonl") and os.path.isfile(os.path.join(folder, n)))


def host_value(sample, field):
    """The field as a float (GiB for memory and disk), None when it is not a number."""
    v = sample.get(field)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v / float(2 ** 30) if field in HOST_GIB_FIELDS else float(v)


def host_buckets(samples, field, now, count, width):
    """The mean of each bucket's non-null values (None = none); bucket k covers
    [now - W + k*w, now - W + (k+1)*w) with W = count * width."""
    start = now - count * width
    sums, ns = [0.0] * count, [0] * count
    for at, sample in samples:
        k = int((at - start) // width)
        if 0 <= k < count:
            v = host_value(sample, field)
            if v is not None:
                sums[k] += v
                ns[k] += 1
    return [sums[k] / ns[k] if ns[k] else None for k in range(count)]


def host_runs(values):
    """[(first index, [values])] of the runs of consecutive non-None values."""
    runs, current = [], None
    for i, v in enumerate(values):
        if v is None:
            current = None
        else:
            if current is None:
                current = (i, [])
                runs.append(current)
            current[1].append(v)
    return runs


def host_number(v):
    """A chart or tile number: one decimal below 10, whole above, no trailing .0."""
    return UNKNOWN if v is None else ("%.1f" % v if abs(v) < 10 else "%.0f" % v).replace(".0", "")


def host_top(top):
    """The top of a chart's scale: the first of 1, 2, 4, 5, 8, 10 (times a power of ten) that holds `top`,
    so the half-way label is a short number too."""
    step = 1.0
    while step * 10 < top:
        step *= 10
    return next(step * k for k in (1, 2, 4, 5, 8, 10) if step * k >= top)


# ---------------------------------------------------------------- web input

def jobs_dir(cfg):
    return os.path.join(cfg.worktree_root, "runs", "web")


JOB_LOGS = ("job.log", "creator.log")     # tickets.py jobs write job.log; ticket_creator jobs (and older jobs) creator.log
JOB_STAMP = "stamp.json"                   # osx.stamp() of the job's process, written when it starts
JOB_DIED = "died"                          # job_state's rc of a job whose process is gone without an rc


def _job_rc(folder):
    try:
        with open(os.path.join(folder, "rc")) as fh:
            return fh.read().strip()
    except OSError:
        return None


def job_state(folder):
    """(job.json dict, rc text or None while it runs, last non-empty line of its log) of one web job.

    A job with no rc whose stamp says its process is gone ended without writing one: rc JOB_DIED.
    A job with no stamp (not started yet, or made before stamps) counts as running."""
    meta = osx.read_json(os.path.join(folder, "job.json"), {}) or {}
    rc = _job_rc(folder)
    if rc is None:
        st = osx.read_json(os.path.join(folder, JOB_STAMP), None)
        if isinstance(st, dict) and osx.stamp_dead(st):
            rc = _job_rc(folder) or JOB_DIED     # it may have written rc just before it exited
    tail = ""
    for name in JOB_LOGS:
        try:
            with open(os.path.join(folder, name), errors="replace") as fh:
                lines = [l for l in fh.read().splitlines() if l.strip()]
        except OSError:
            continue
        tail = lines[-1] if lines else ""
        break
    return (meta if isinstance(meta, dict) else {}), rc, tail


def job_names(cfg):
    """The web job folders, newest first (their names start with the time they were made)."""
    try:
        return sorted(os.listdir(jobs_dir(cfg)), reverse=True)
    except FileNotFoundError:
        return []


def act_draft(subject, page):
    """The draft key of a card's textarea, also what ?sent= names after its form was sent."""
    return "act-%s" % subject + ("-%s" % page if page else "")


# ---------------------------------------------------------------- per account, cooldowns, JSON views

USAGE_WINDOWS = (("5h", "近 5 小時", 5 * 3600), ("24h", "近 24 小時", 24 * 3600), ("7d", "近 7 天", 7 * 24 * 3600))
USAGE_MEASURES = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "subagent", "usd")
COOLDOWN_STATES = ("quota", "needs_login", "no_credit")


def left_text(seconds):
    """A time left as '1d 2h', '1h 23m' or '23m'; a part minute counts as a whole one, below 0 as 0."""
    left = max(0, (int(seconds) + 59) // 60)
    days, rest = divmod(left, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return "%dd %dh" % (days, hours)
    if hours:
        return "%dh %dm" % (hours, mins)
    return "%dm" % mins


def reset_clock(epoch, now):
    """A reset time in local time: 'HH:MM', or 'MM-DD HH:MM' when it is not on the local date of `now`."""
    when = time.localtime(epoch)
    if when[:3] == time.localtime(now)[:3]:
        return time.strftime("%H:%M", when)
    return time.strftime("%m-%d %H:%M", when)


def countdown(until, now):
    """'14:20(尚餘 1h 23m)' for a reset (a pool stamp or an epoch) still ahead of `now`; None when it
    has passed, is missing or cannot be read."""
    if isinstance(until, (int, float)) and not isinstance(until, bool):
        when = until
    else:
        when = pool_seconds(until)
    if when is None or when <= now:
        return None
    return "%s(尚餘 %s)" % (reset_clock(when, now), left_text(when - now))


def row_account(row):
    """The account a cost row ran on as the row records it (an adapter's account id, else the program's
    basename); None for a row without one."""
    v = row.get("command")
    return None if v in (None, "") else str(v)


def window_rows(rows, now, seconds):
    """The rows whose 'at' falls in (now - seconds, now]."""
    out = []
    for row in rows:
        at = pool_seconds(row.get("at"))
        if at is not None and now - seconds < at <= now:
            out.append(row)
    return out


def usage_sums(rows):
    """runs, tokens (input + output + cache read), each USAGE_MEASURES sum and unknown_rows (rows without
    input_tokens) of some cost rows; a sum no row recorded is None, never 0."""
    out = {"runs": run_count(rows)}
    for m in USAGE_MEASURES:
        out[m] = measure_sum(rows, m)[0]
    known = [out[k] for k in ("input_tokens", "output_tokens", "cache_read_tokens") if out[k] is not None]
    out["tokens"] = sum(known) if known else None
    out["unknown_rows"] = measure_sum(rows, "input_tokens")[1]
    return out


def window_sums(rows, now):
    """{window name: usage_sums} over USAGE_WINDOWS."""
    return dict((name, usage_sums(window_rows(rows, now, seconds))) for name, _, seconds in USAGE_WINDOWS)


def cooldown_command(key, rec):
    """(command, model) a cooldown record parks, named as cost rows name commands: a quota key is
    '<command> <model>'; a no_credit record names its account or program in 'page' (its key may be a
    whole configured command line, which is never shown); a needs_login key is the command itself."""
    state = rec.get("state")
    if state == "quota":
        parts = str(key).split(" ", 1)
        return parts[0], (parts[1] if len(parts) > 1 else None)
    if state == "no_credit":
        if rec.get("page"):
            return str(rec["page"]), None
        first = str(key).split(" ", 1)[0]
        return os.path.basename(first), None
    return str(key), None


def cooldowns(now):
    """One dict per cooldown record that still holds at `now` (core/cooldown.py: quota until a reset
    still ahead, needs_login, no_credit), by key: command, model, state, since, until, left_seconds
    (None without an until; 0 once it has passed), project, role. The record's key and text are left
    out: a no_credit key can be a whole configured command line."""
    from core import cooldown
    out = []
    for key, rec in sorted(cooldown.records().items()):
        state = rec.get("state")
        if state not in COOLDOWN_STATES:
            continue
        until = pool_seconds(rec.get("until"))
        if state == "quota" and (until is None or until <= now):
            continue
        command, model = cooldown_command(key, rec)
        out.append({"command": command, "model": model, "state": state, "since": rec.get("since"),
                    "until": rec.get("until"), "left_seconds": None if until is None else max(0, int(until - now)),
                    "project": rec.get("project"), "role": rec.get("role")})
    return out


COOLDOWN_TEXT = {"quota": "額度用完", "needs_login": "要重新登入", "no_credit": "沒有額度"}


def cooldown_text(c, now):
    """One cooldown record (from cooldowns) as the board says it, with the reset time and time left."""
    state = c.get("state")
    left = countdown(c.get("until"), now)
    if state == "quota":
        model = "(%s)" % c["model"] if c.get("model") else ""
        return "%s%s,到 %s" % (COOLDOWN_TEXT["quota"], model, left or c.get("until") or "?")
    if state == "no_credit":
        if c.get("until") is None:
            return "%s(wrapper 改用別的成員;actl tickets login-ok %s 清掉)" % (COOLDOWN_TEXT["no_credit"], c.get("command"))
        if left is None:
            return "%s,下次執行時再試" % COOLDOWN_TEXT["no_credit"]
        return "%s,到 %s 再試" % (COOLDOWN_TEXT["no_credit"], left)
    if state == "needs_login":
        return "%s(actl tickets login-ok %s)" % (COOLDOWN_TEXT["needs_login"], c.get("command"))
    return str(state)


def account_usage(rows, now, cools=()):
    """One dict per account (or command) that ran within the longest USAGE_WINDOWS window or has a
    cooldown record: account (None for rows without one, listed last), windows (window_sums) and
    cooldown (its records from cooldowns)."""
    span = max(seconds for _, _, seconds in USAGE_WINDOWS)
    recent = window_rows(rows, now, span)
    names = set(row_account(r) for r in recent) | set(c["command"] for c in cools)
    out = []
    for name in sorted(names, key=lambda n: (n is None, n or "")):
        mine = [r for r in recent if row_account(r) == name]
        out.append({"account": name, "windows": window_sums(mine, now),
                    "cooldown": [c for c in cools if c["command"] == name]})
    return out


# ---------------------------------------------------------------- per request, landed ticket, role (#73)

TOKENS_MEASURE = "input + output + cache read"   # what "tokens" sums (usage_sums), said next to every number


def request_key(row):
    """The request a ticket or an opener page belongs to (#73): its request_id (written by the opener
    since #73), else for older rows "text:" + a hash of the first 2000 characters of its request
    text (two requests sent with the same words count as one), else None."""
    rid = row.get("request_id")
    if isinstance(rid, str) and rid:
        return rid
    text = row.get("request")
    if isinstance(text, str) and text.strip():
        return "text:" + hashlib.sha1(text[:2000].encode("utf-8")).hexdigest()[:12]
    return None


def owned_rows(snap):
    """Every cost row of the pool (as cost_rows) as (owner, row): ("#<id>", row) on a ticket, ("g<id>"
    as the group's id, row) on a group, ("memory", row) for a memory run, ("page", row) on a page."""
    out = []
    for ident in sorted(snap.tickets, key=dagmod._order_key):
        out += [("#%s" % ident, r) for r in snap.tickets[ident].get("cost") or [] if isinstance(r, dict)]
    for gid in sorted(snap.groups):
        out += [(str(gid), r) for r in (snap.groups[gid] or {}).get("cost") or [] if isinstance(r, dict)]
    state = snap.memory_state if isinstance(snap.memory_state, dict) else {}
    for run in state.get("runs") or []:
        if isinstance(run, dict):
            out += [("memory", r) for r in run.get("cost") or [] if isinstance(r, dict)]
    for name in sorted(snap.inbox or {}):
        page = snap.inbox[name]
        if isinstance(page, dict):
            out += [("page", r) for r in page.get("cost") or [] if isinstance(r, dict)]
    return out


def run_rows(rows):
    """One row per agent run: of a split opener run's shares (split_over, one run_dir) the first only.
    The shares carry the run's turns, peak context and tool results unchanged, so that share stands
    for the run."""
    out, split = [], set()
    for r in rows:
        if r.get("split_over"):
            if r.get("run_dir") in split:
                continue
            split.add(r.get("run_dir"))
        out.append(r)
    return out


def _count_value(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def run_stats(rows):
    """Turns and peak context per run of some cost rows (agents.METRICS): runs, measured_runs (runs
    that recorded turns), turns_total / turns_mean / turns_max, peak_context_mean / peak_context_max
    (over runs that recorded one). A number no run recorded is None."""
    runs = run_rows(rows)
    turns = [t for t in (_count_value(r.get("turns")) for r in runs) if t is not None]
    peaks = [p for p in (_count_value(r.get("peak_context_tokens")) for r in runs) if p is not None]
    return {"runs": len(runs), "measured_runs": len(turns),
            "turns_total": sum(turns) if turns else None,
            "turns_mean": round(statistics.mean(turns), 1) if turns else None,
            "turns_max": max(turns) if turns else None,
            "peak_context_mean": int(round(statistics.mean(peaks))) if peaks else None,
            "peak_context_max": max(peaks) if peaks else None}


def _one_line(text, limit=120):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def usage_breakdown(snap, since=None, top=10):
    """The usage numbers of #73 from the pool's cost rows (rows whose 'at' is before `since`, an epoch,
    left out; None = every row). "tokens" is TOKENS_MEASURE; unknown stays None.

    requests: one entry per request (request_key) with its tickets (ids, how many landed), the opener
    pages' runs for it that opened nothing, and usage_sums of all their rows, most tokens first;
    landed: the landed tickets' own rows (their opener share, worker, verifier, reviewer, revisions;
    a group's merger, fixer and regression runs are the group's) as a count, totals and per ticket,
    and the `top` most expensive; roles: usage_sums and run_stats per role; runs: run_stats of every
    row; largest_tool_results: the `top` largest tool results any run recorded, with role and owner;
    outside_requests: usage_sums of the rows on no request (groups, memory runs, other pages)."""
    def keep(row):
        return since is None or (pool_seconds(row.get("at")) or 0) >= since

    pairs = [(o, r) for o, r in owned_rows(snap) if keep(r)]
    rows = [r for _, r in pairs]
    requests, outside = {}, []

    def entry(key, holder):
        return requests.setdefault(key, {"request": key, "request_id": holder.get("request_id"),
                                         "text": _one_line(holder.get("request")), "ticket_ids": [],
                                         "landed_ids": [], "rows": []})

    for ident in sorted(snap.tickets, key=dagmod._order_key):
        t = snap.tickets[ident]
        key = request_key(t)
        mine = [r for r in t.get("cost") or [] if isinstance(r, dict) and keep(r)]
        if key is None:
            outside += mine
            continue
        e = entry(key, t)
        e["ticket_ids"].append(ident)
        if t.get("state") == "landed":
            e["landed_ids"].append(ident)
        e["rows"] += mine
    for name in sorted(snap.inbox or {}):
        page = snap.inbox[name]
        if not isinstance(page, dict):
            continue
        mine = [r for r in page.get("cost") or [] if isinstance(r, dict) and keep(r)]
        key = request_key(page)
        if key is None:
            outside += mine
        elif mine:
            entry(key, page)["rows"] += mine
    outside += [r for o, r in pairs if not o.startswith("#") and o != "page"]

    req_out = []
    for e in requests.values():
        if since is not None and not e["rows"]:
            continue
        sums = usage_sums(e["rows"])
        req_out.append(dict(sums, request=e["request"], request_id=e["request_id"], text=e["text"],
                            tickets=len(e["ticket_ids"]), ticket_ids=e["ticket_ids"],
                            landed=len(e["landed_ids"])))
    req_out.sort(key=lambda e: (e["tokens"] is None, -(e["tokens"] or 0), e["request"]))

    landed = []
    for ident in sorted(snap.tickets, key=dagmod._order_key):
        t = snap.tickets[ident]
        if t.get("state") != "landed":
            continue
        mine = [r for r in t.get("cost") or [] if isinstance(r, dict) and keep(r)]
        if since is not None and not mine:
            continue
        landed.append(dict(usage_sums(mine), id=ident, title=_one_line(t.get("title"), 80)))
    known = [x["tokens"] for x in landed if x["tokens"] is not None]
    usd = [x["usd"] for x in landed if x["usd"] is not None]
    landed_out = {"tickets": len(landed), "unknown_tickets": len(landed) - len(known),
                  "tokens": sum(known) if known else None,
                  "tokens_per_ticket": int(round(statistics.mean(known))) if known else None,
                  "usd": sum(usd) if usd else None,
                  "usd_per_ticket": statistics.mean(usd) if usd else None,
                  "top": sorted((x for x in landed if x["tokens"] is not None),
                                key=lambda x: -x["tokens"])[:top]}

    roles = {}
    for r in rows:
        roles.setdefault(str(r.get("role") or UNKNOWN), []).append(r)
    roles_out = dict((name, dict(usage_sums(rs), **run_stats(rs))) for name, rs in sorted(roles.items()))

    tools = []
    seen = set()
    for owner, r in pairs:
        if r.get("split_over"):
            if r.get("run_dir") in seen:
                continue
            seen.add(r.get("run_dir"))
        for item in r.get("top_tool_results") or []:
            size = _count_value(item.get("bytes")) if isinstance(item, dict) else None
            if size is not None:
                tools.append({"bytes": size, "tool": item.get("tool"), "role": r.get("role"), "owner": owner,
                              "at": r.get("at"), "run_dir": r.get("run_dir")})
    tools.sort(key=lambda x: -x["bytes"])

    return {"tokens_measure": TOKENS_MEASURE, "since": clock(since) if since is not None else None,
            "requests": req_out, "landed": landed_out, "roles": roles_out,
            "runs": dict(usage_sums(rows), **run_stats(rows)), "largest_tool_results": tools[:top],
            "outside_requests": usage_sums(outside)}


def usage_summary(snap, now):
    """GET api/usage: the cost rows summed per window, in total and per account, role and model; and
    under "breakdown" the #73 numbers over every row (usage_breakdown: per request, per landed ticket,
    per role, turns and peak context per run, the largest tool results)."""
    rows = cost_rows(snap)
    span = max(seconds for _, _, seconds in USAGE_WINDOWS)
    recent = window_rows(rows, now, span)

    def split(key):
        groups = {}
        for row in recent:
            groups.setdefault(str(row.get(key) or UNKNOWN), []).append(row)
        return dict((name, window_sums(groups[name], now)) for name in sorted(groups))
    return {"now": clock(now),
            "windows": [{"name": name, "seconds": seconds} for name, _, seconds in USAGE_WINDOWS],
            "total": window_sums(rows, now), "accounts": account_usage(rows, now, cooldowns(now)),
            "roles": split("role"), "models": split("model"), "breakdown": usage_breakdown(snap)}


ACCOUNT_FIELDS = ("id", "cli", "name", "kind", "priority", "enabled", "model", "key_env", "problem")


def account_rows(cfg, now, cools=None):
    """One dict per account of the registry (core/accounts.py): ACCOUNT_FIELDS (key_env is the name of
    a variable, never its value), files_present (a sign-in account's files or an api_key account's key
    file exist: checked on disk, never read), state (broken, disabled, needs_login, no_credit, quota or
    ok) and cooldown (its records)."""
    from core import accounts
    cools = cooldowns(now) if cools is None else cools
    out = []
    for a in accounts.load_all(accounts.registry_dir(cfg)):
        row = dict((k, a.get(k)) for k in ACCOUNT_FIELDS)
        mine = [c for c in cools if c["command"] == a["id"]]
        present = None
        if a.get("problem") is None:
            if a.get("kind") == "api_key":
                present = os.path.isfile(os.path.join(a["dir"], "key"))
            else:
                present = bool(accounts.logged_in(a))
        states = [c["state"] for c in mine]
        if a.get("problem") is not None:
            state = "broken"
        elif a.get("enabled") is False:
            state = "disabled"
        else:
            state = next((s for s in ("needs_login", "no_credit", "quota") if s in states), "ok")
        row.update(files_present=present, state=state, cooldown=mine)
        out.append(row)
    return out


def accounts_summary(cfg, now):
    """GET api/accounts: the registry's accounts and every cooldown record that still holds."""
    cools = cooldowns(now)
    return {"now": clock(now), "accounts": account_rows(cfg, now, cools), "cooldown": cools}


def waiting_view(waiting, now):
    """A ticket's or group's 'waiting' mark without its text: reason, until, left_seconds; None without one."""
    if not isinstance(waiting, dict) or not waiting:
        return None
    until = pool_seconds(waiting.get("until"))
    return {"reason": waiting.get("reason"), "until": waiting.get("until"),
            "left_seconds": None if until is None else max(0, int(until - now))}


def status_summary(cfg, snap, now):
    """GET api/status: the project phase (D-114), devloop.aggressive_parallel (#66, D-145), the four numbers, the tickets (counts by state and one short row each), the
    integration branches and how many things wait for the user."""
    by_state, tickets = {}, []
    for ident in sorted(snap.tickets, key=_num_key):
        t = snap.tickets[ident] or {}
        state = t.get("state")
        by_state[state] = by_state.get(state, 0) + 1
        tickets.append({"id": ident, "title": t.get("title"), "state": state, "round": t.get("round", 0),
                        "group": t.get("group"), "deps": dagmod.deps(snap.dag, ident),
                        "category": ticket_category(t), "waiting": waiting_view(t.get("waiting"), now)})
    order = [gid for gid in chainmod.sequence(snap) if gid in snap.groups]
    order += sorted((gid for gid in snap.groups if gid not in order), key=str)
    groups = []
    for gid in order:
        g = snap.groups[gid] or {}
        groups.append({"id": gid, "state": g.get("state"), "branch": g.get("branch"),
                       "members": list(g.get("members") or []), "fix_round": g.get("fix_round", 0),
                       "release": g.get("release"), "paused": bool(g.get("paused")),
                       "last_regression": g.get("last_regression"), "category": group_category(snap, g),
                       "waiting": waiting_view(g.get("waiting"), now)})
    return {"project": cfg.name, "now": clock(now), "phase": phasemod.current(cfg, snap),
            "aggressive_parallel": aggressive_parallel_now(cfg), "metrics": metrics(snap, now),
            "tickets": {"total": len(tickets), "by_state": by_state, "rows": tickets},
            "groups": groups, "waiting": len(user_waiting_cards(snap, now))}


PAGE_FIELDS = ("kind", "ref", "at", "text")


def inbox_summary(snap):
    """GET api/inbox: the unread pages, newest name first: name, PAGE_FIELDS, and question, options and
    recommendation when the page carries valid ones."""
    pages = []
    for name, p in sorted(snap.inbox.items(), reverse=True):
        if not isinstance(p, dict) or p.get("acked"):
            continue
        row = {"name": name}
        row.update((k, p.get(k)) for k in PAGE_FIELDS)
        if p.get("options") and not pagemod.problems(p.get("ref"), p):
            row.update((k, p[k]) for k in pagemod.KEYS)
        pages.append(row)
    return {"pages": pages}
