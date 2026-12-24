#!/usr/bin/env python3
"""board_render : the board's HTML and SVG, built from board_data's plain values.

Each tab is one render_*_tab(cfg, snap, ...) function; render() puts the header, the four numbers,
the tab links and the asked tab into one page. Nothing here writes.
"""

import html
import os
import re
import sys
import time
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import chain as chainmod  # noqa: E402
from core import dag as dagmod  # noqa: E402
from core import memory, osx, phase, release_pause  # noqa: E402
from core import pages as pagemod  # noqa: E402
from core.config import aggressive_parallel_now  # noqa: E402
from board_data import (USAGE_WINDOWS, usage_breakdown, ASK_DEFAULT, ASK_DONE, ASK_PROCEEDS, answered_for_you, account_usage, cooldown_text, cooldowns, countdown, row_until,
    BLOCKED_TEXT, BLOCKER_TEXT, CATEGORY_TEXT, FILTER_STATES, HOST_CHARTS,
    HOST_NAMES, HOST_TOPS, HOST_WINDOWS, JOB_DIED, MEMBER_TEXT, NOTE_ACTIONS, RELEASE_TEXT, STATE_TEXT, TABLE_MEASURES, TOKEN_MEASURES, UNKNOWN,
    WAIT_PATH_TEXT, _clip, _num_key, _number, act_draft, act_label, cache_written, card_actions, cell, clock, cost_rows,
    cost_value, GROUP_EDGE_TEXT, TICKET_EDGE_TEXT, dag_blocked, dag_blockers, dag_group_edges, dag_group_rows,
    dag_lanes, dag_last_regression, dag_layers, dag_node_live,
    dag_now_parts, dag_opening, dag_shown, dag_wait_marks, dag_waits, decide_default, detail_wanted, feedback_text,
    group_category, group_shown, group_state_text, host_buckets, host_files, host_number, host_runs, host_samples, host_top,
    host_value, job_names, job_state, jobs_dir, last_acts, live_clock, live_decision_rows, live_elapsed,
    live_hold_rows, live_idle_reason, live_pid, live_rows, live_tail, live_ticket_rows, measure_sum, median_text,
    metrics, minutes, money, page_subject_finished, pool_seconds, row_day, run_count, seconds_text, subagent_tokens, ticket_category, ticket_complexity,
    ticket_dollars, ticket_filters, ticket_shown, ticket_tokens, timeline, token_days, tokens, user_waiting_cards, waiting_cards)  # noqa: E402


# ---------------------------------------------------------------- page

def e(text):
    return html.escape("" if text is None else str(text))


TABS = (
    ("decide", "要你判", lambda cfg, snap, key, query, now: render_decide_tab(cfg, snap, key, query, now)),
    ("live", "進行中", lambda cfg, snap, key, query, now: render_live_tab(cfg, snap, key, query, now)),
    ("tickets", "票", lambda cfg, snap, key, query, now: render_tickets_tab(cfg, snap, key, query, now)),
    ("dag", "DAG", lambda cfg, snap, key, query, now: render_dag_tab(cfg, snap, query, now)),
    ("tokens", "Token", lambda cfg, snap, key, query, now: render_tokens_tab(cfg, snap, query, now)),
    ("host", "主機", lambda cfg, snap, key, query, now: render_host_tab(cfg, snap, query, now)),
)


def shown_tab(query, default="tickets"):
    """The name of the tab a query asks for; anything unknown is `default`."""
    wanted = (query or {}).get("tab")
    return wanted if wanted in [name for name, _, _ in TABS] else default


def render_nav(shown, waiting=0):
    """The tab links; 要你判 carries the number of cards when there is any."""
    links = []
    for name, label, _ in TABS:
        current = ' aria-current="page"' if name == shown else ""
        if name == "decide" and waiting:
            label = "%s (%d)" % (label, waiting)
            current += ' class="has-wait"'
        links.append('<a href="?tab=%s"%s>%s</a>' % (e(name), current, e(label)))
    return '<div class="navbar"><nav class="tabs">%s</nav></div>' % "".join(links)


def render_phase(cfg, snap):
    """One small label under the four numbers: the project phase in force (D-114)."""
    name = phase.current(cfg, snap)
    return '<p id="phase" class="why" data-phase="%s">專案階段:%s(%s)</p>' % (e(name), e(phase.LABELS[name]), e(name))


def render_groups_mode(cfg):
    """One small label beside the phase: devloop.aggressive_parallel (#66, D-145) as board/config.json has it
    now (the controller reads it again every pass)."""
    if aggressive_parallel_now(cfg):
        return '<p id="groups-parallel" class="why" data-parallel="true">群組:積極平行(後面的群組可先開工;regression 與落地仍照鏈)</p>'
    return ('<p id="groups-parallel" class="why" data-parallel="false">群組:依序(前面的群組落地或取消後,'
            '下一組才開工)</p>')


def render_release_pause(snap):
    """One line under the four numbers while releases are paused; empty otherwise."""
    mark = release_pause.paused(snap)
    if mark is None:
        return ""
    return ('<p id="release-paused" class="why">發版暫停中(pause %s,%s 起,由 %s,原因:%s):'
            '落地照常,發版記為暫緩;actl release resume 只發最新一次落地</p>'
            % (e(mark.get("id")), e(mark.get("at")),
               e("-" if mark.get("by") is None else mark["by"]),
               e("-" if mark.get("reason") is None else mark["reason"])))


def render_metrics(snap, now=None):
    m = metrics(snap, now)
    out = ['<section><h2>四個指標</h2><div class="cards">']
    for label, name, note in (("每張落地票的 token(中位,含快取讀)", "tokens", "越少越好"),
                              ("每張落地票的時間(中位)", "minutes", "派工到落地"),
                              ("一次就過", "first_pass", "第 1 輪就合進、沒改過票"),
                              ("每張票停下來問幾次", "asks", "決定頁與環境頁 ÷ 落地或卡住的票"),
                              ("等你處理的", "waiting", "要你判的卡片數,與分頁標題相同")):
        out.append('<div class="card"><div class="k">%s</div><div class="v">%s</div><div class="n">%s</div></div>'
                   % (e(label), e(m[name]), e(note)))
    out.append("</div></section>")
    return "\n".join(out)


def render(cfg, snap, key=None, query=None, now=None):
    """The page: header and the four numbers on every tab, then the tab `query` asks for (?tab=)."""
    now = time.time() if now is None else now
    wanted = detail_wanted(query)
    if wanted:
        shown, body = "tickets", render_detail(snap, wanted, now)
    else:
        shown = shown_tab(query, decide_default(snap, query, now))
        body = dict((name, fn) for name, _, fn in TABS)[shown](cfg, snap, key, query, now)
    waiting = len(user_waiting_cards(snap, now))
    title = "devloop · " + cfg.name
    doc_title = ("(%d) " % waiting if waiting else "") + title
    badge = ('<a class="waitbadge i-decide" href="?tab=decide" aria-label="%s">%d</a>'
             % (e("要你判:%d 件" % waiting), waiting) if waiting else "")
    return "\n".join([PAGE_HEAD % {"title": e(title), "doc_title": e(doc_title), "now": e(clock(now)),
                                   "style": BASE_STYLE, "badge": badge},
                      render_metrics(snap, now), render_phase(cfg, snap), render_groups_mode(cfg),
                      render_release_pause(snap),
                      render_nav(shown, waiting),
                      '<div id="tab-%s" class="tab">' % e(shown), body, "</div>",
                      PAGE_SCRIPT + "</main></body></html>"])


# ---------------------------------------------------------------- tab: 要你判

DECIDE_STYLE = """<style>
#tab-decide>section{display:grid;gap:var(--s3)}#tab-decide>section>h2{margin:0}
section.wait{--kc:var(--warn);position:relative;display:grid;gap:var(--s2);background:var(--card);border:1px solid var(--line);border-left:4px solid var(--kc);border-radius:var(--r-lg);padding:var(--s3) var(--s4);box-shadow:var(--shadow);min-width:0}
section.wait[data-kind=env],section.wait[data-kind=ticket],section.wait[data-kind=group]{--kc:var(--bad)}
section.wait p.want{margin:0;font-weight:650;font-size:15px;line-height:1.45;display:flex;gap:8px;align-items:flex-start}
section.wait p.want::before{content:"";flex:none;width:16px;height:16px;margin-top:3px;background:var(--kc);-webkit-mask:var(--glyph) center/contain no-repeat;mask:var(--glyph) center/contain no-repeat}
section.wait{--glyph:var(--g-wait)}section.wait[data-kind=env],section.wait[data-kind=ticket],section.wait[data-kind=group]{--glyph:var(--g-stuck)}
section.wait span.cat{justify-self:start;font-size:12px;font-weight:600;color:var(--kc);background:color-mix(in srgb,var(--kc) 12%,transparent);border-radius:999px;padding:1px 10px}
section.wait span.audience{justify-self:start;font-size:12px;font-weight:600;color:var(--quiet);border:1px solid var(--line);border-radius:999px;padding:0 10px}
section.wait pre{margin:0;padding:var(--s2) var(--s3);background:var(--sunken);border-radius:var(--r-sm);max-height:22em;overflow:auto}
section.wait a.timeline{justify-self:start;font-size:13px}
section.wait p.last-act{margin:0;font-size:12.5px;color:var(--quiet)}
section.wait p.sent{margin:0;font-size:12.5px;color:var(--accent);font-weight:600}
section.wait p.question{margin:var(--s2) 0 0;font-weight:650}
.choices{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:var(--s2)}
.option{display:grid;gap:6px;align-content:start;padding:var(--s2) var(--s3);border:1px solid var(--line);border-radius:var(--r-md);background:var(--card)}
.option[data-recommended]{border-color:var(--accent);background:var(--accent-soft)}
.option span.label{font-weight:650}.option button{justify-self:start;order:-2}.option p.consequence{order:-1}
.option textarea{min-height:44px}
.option[data-action=cancel] button,.option[data-action=group-cancel] button{color:var(--bad);border-color:var(--bad)}
.option p.consequence{margin:0;font-size:12.5px;color:var(--quiet)}.option p.cli{margin:0;font:12px/1.5 var(--mono);overflow-wrap:anywhere}
section.wait p.recommendation{margin:0;font-size:12.5px;color:var(--quiet)}
form.act{display:grid;gap:var(--s2);padding-top:var(--s2);border-top:1px solid var(--line)}
form.act>div{display:flex;flex-wrap:wrap;gap:var(--s2)}
section.wait[data-ask]{--kc:var(--accent);--glyph:var(--g-wait)}
section.wait p.ask-default,section.wait p.ask-proceeds{margin:0}section.wait p.ask-proceeds{font-size:12.5px;color:var(--quiet)}
form.act.ask-change{border-top:0;padding-top:0}
details.for-main>summary{cursor:pointer;color:var(--accent);min-height:28px}details.for-main>section.wait{margin-top:var(--s3)}details.for-main>p{margin:var(--s2) 0 0;font-size:13px}
.answered{display:grid;gap:2px;padding:var(--s2) var(--s3);background:var(--card);border:1px solid var(--line);border-radius:var(--r-md)}
.answered p{margin:0}.answered p.who{font-size:12.5px;color:var(--quiet)}.answered span.action{font-weight:650}
</style>"""


# ---------------------------------------------------------------- tab: 進行中

LIVE_STYLE = """<style>
#tab-live table.live td{vertical-align:top}#tab-live td.detail pre{max-height:20em;overflow:auto;font-size:12px;margin:4px 0 0}
#tab-live table.live td.what{font-weight:600;min-width:12em}#tab-live td.model,#tab-live td.slots{white-space:nowrap}
#tab-live td.start,#tab-live td.elapsed{white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--quiet)}
#tab-live td.state{white-space:nowrap;font-weight:600;color:var(--sc,var(--ink))}
#tab-live td.state::before{content:"";display:inline-block;vertical-align:-2px;width:12px;height:12px;margin-right:6px;background:var(--sc,var(--quiet));-webkit-mask:var(--glyph,var(--g-ready)) center/contain no-repeat;mask:var(--glyph,var(--g-ready)) center/contain no-repeat}
#tab-live tr[data-state=running]{--sc:var(--st-running);--glyph:var(--g-running)}
#tab-live tr[data-state=slot],#tab-live tr[data-state=quota],#tab-live tr[data-state=memory],#tab-live tr[data-state=deps],#tab-live tr[data-state=decision],#tab-live tr[data-state=machine]{--sc:var(--st-wait);--glyph:var(--g-wait)}
#tab-live tr[data-state=ready]{--sc:var(--st-ready);--glyph:var(--g-ready)}
#tab-live tr[data-state=ended]{color:var(--quiet);--sc:var(--st-cancelled);--glyph:var(--g-cancelled)}
#tab-live td.detail code.run-dir{display:block;font-size:12px;color:var(--quiet)}
#tab-live details summary{cursor:pointer;color:var(--accent);font-size:12.5px;min-height:24px}
#tab-live p.why{margin:0 0 var(--s3);color:var(--quiet)}
</style>"""


def render_live_row(row, now, slots_text):
    attrs = [("data-kind", row["kind"]), ("data-state", row["state"])]
    if not row.get("bare"):
        attrs += [("data-pid", live_pid(row["rec"])), ("data-started", row["started"])]
    attrs += sorted(row["attrs"].items())
    if slots_text is not None:
        attrs.append(("data-slots", slots_text))
    started = row["started"]
    detail = []
    if row["run_dir"]:
        detail.append('<code class="run-dir">%s</code>' % e(row["run_dir"]))
    if row.get("link"):
        detail.append('<a href="?tab=decide">去判</a>')
    left = countdown(row_until(row), now) if row["state"] == "quota" else None
    if left:
        attrs.append(("data-left", left))
        detail.insert(0, '<span class="left">到 %s</span>' % e(left))
    if row["tail"]:
        detail.append("<details><summary>log</summary><pre>%s</pre></details>" % e(live_tail(row["log"])))
    cells = [("what", e(row["what"])), ("state", e(row["text"])), ("model", e(row["model"])),
             ("start", e(live_clock(started)) if started is not None else ""),
             ("elapsed", e(live_elapsed(now - started)) if started is not None else ""),
             ("detail", "".join(detail))]
    if slots_text is not None:
        cells.append(("slots", e("名額 " + slots_text)))
    return "<tr %s>%s</tr>" % (" ".join('%s="%s"' % (k, e("" if v is None else v)) for k, v in attrs),
                               "".join('<td class="%s">%s</td>' % c for c in cells))


def render_live_tab(cfg, snap, key, query, now):
    """One row per running opener, agent, agent-less issuer, regression, fixer and release (and per
    record whose process ended without handing in), oldest first. Writes and creates nothing."""
    from core import host as hostmod
    rows = live_rows(cfg, snap, now)
    ended = [r for r in rows if r["state"] == "ended"]
    holds = live_hold_rows(cfg)
    rows = holds + [r for r in rows if r["state"] != "ended"] + live_ticket_rows(snap, cfg) + live_decision_rows(snap, now) + ended
    used = hostmod.slots_in_use(cfg)
    slots_text = None if used is None else "%d/%d" % (used, cfg.machine_slots)
    out = [LIVE_STYLE, '<section><a class="refresh" href="?tab=live">重新整理</a><h2>進行中</h2>']
    from core import inflight
    if not holds and not any(inflight.status(rec) == "running" for _, rec in inflight.records(cfg)):
        reason, sentence = live_idle_reason(cfg, snap, now)
        out.append('<p class="why" data-why="%s">%s</p>' % (e(reason), e(sentence)))
    if not rows:
        out.append(empty_state("沒有在跑的。", "controller 派出的 agent、regression、修補和發版,每一件會在這裡一列,附上 log。", "live"))
    out.append('<div class="scroll"%s><table class="live">' % ("" if rows else " hidden"))
    out.extend(render_live_row(r, now, slots_text) for r in rows)
    out.append("</table></div></section>")
    if key:
        # the page / opens when nothing waits, so it keeps the request form and the web jobs (#46, #47)
        out.append(REQUEST_FORM)
        out.append(render_jobs(cfg))
    return "\n".join(out)


def render_act_form(c, actions):
    """One card's form: POST act with its subject and page, a text box kept as a draft, and its buttons."""
    if not actions:
        return ""
    hidden = ('<input type="hidden" name="subject" value="%s"><input type="hidden" name="page" value="%s">'
              % (e(c["subject"]), e(c["page"])))
    if list(actions) == ["accept", "change"]:
        return ('<form method="post" action="act" class="act ask-accept">%s'
                '<div><button name="action" value="accept">%s</button></div></form>'
                '<form method="post" action="act" class="act ask-change">%s'
                '<textarea name="text" maxlength="8000" rows="2" required data-draft="%s" '
                'placeholder="你要改成什麼"></textarea>'
                '<div><button name="action" value="change">%s</button></div></form>'
                % (hidden, e(act_label(c, "accept")), hidden, e(act_draft(c["subject"], c["page"])),
                   e(act_label(c, "change"))))
    buttons = " ".join('<button name="action" value="%s">%s</button>' % (e(a), e(act_label(c, a))) for a in actions)
    box = ""
    if list(actions) != ["ack"]:
        box = ('<textarea name="text" maxlength="8000" rows="2" data-draft="%s" '
               'placeholder="你的話(照我的話改時必填;重驗時當作備註)"></textarea>'
               % e(act_draft(c["subject"], c["page"])))
    return '<form method="post" action="act" class="act">%s%s<div>%s</div></form>' % (hidden, box, buttons)


def render_options(c, may_submit):
    """A page card's question, one element per option (the recommended first, marked 建議) and the
    recommendation; '' when the card has no options. A viewer who may submit gets one form per option
    (POST act with option=<1-based index>, the note in an editable box kept as a draft); a read-only
    viewer gets the same text in div.option without a form."""
    if not c.get("options"):
        return ""
    out = ['<p class="question">%s</p><div class="choices">' % e(c["question"])]
    for i, o in enumerate(c["options"], 1):
        action = o["action"]
        attrs = 'class="option" data-action="%s"%s' % (e(action), ' data-recommended="1"' if i == 1 else "")
        label = act_label(c, action) + ("(建議)" if i == 1 else "")
        consequence = '<p class="consequence">%s</p>' % e(o["consequence"])
        if action == "approve":
            out.append('<div %s><span class="label">%s</span>%s<p class="cli">%s</p></div>'
                       % (attrs, e(label), consequence, e(pagemod.command("approve", c["subject"], c["page"], o.get("note") or ""))))
            continue
        if not may_submit:
            out.append('<div %s><span class="label">%s</span>%s</div>' % (attrs, e(label), consequence))
            continue
        box = ""
        if action in NOTE_ACTIONS:
            box = ('<textarea name="text" maxlength="8000" rows="2" data-draft="%s">%s</textarea>'
                   % (e(act_draft(c["subject"], c["page"]) + "-o%d" % i), e(o.get("note") or "")))
        out.append('<form method="post" action="act" %s>'
                   '<input type="hidden" name="subject" value="%s"><input type="hidden" name="page" value="%s">'
                   '<input type="hidden" name="action" value="%s"><input type="hidden" name="option" value="%d">'
                   '%s<button>%s</button>%s</form>'
                   % (attrs, e(c["subject"]), e(c["page"]), e(action), i, box, e(label), consequence))
    out.append('</div><p class="recommendation">%s</p>' % e(c["recommendation"]))
    return "".join(out)


AUDIENCE_TEXT = {"main": "給主線"}      # issue #67: a page meant for the main session, not the user


def page_head(p, name=None):
    """The inbox list's head line of page row `p`: [name · ]kind · ref · at, and who it is for when not the user."""
    head = "%s · %s · %s" % (p.get("kind"), p.get("ref"), p.get("at"))
    if name:
        head = "%s · %s" % (name, head)
    who = AUDIENCE_TEXT.get(p.get("audience"))
    return head + " · " + who if who else head


def render_request_answer_form(c):
    """For an opener question card (ref == 'request'): a small form that POSTs to request with its
    page id so answering acks the page."""
    if c.get("kind") != "other" or c.get("subject") != "request" or not c.get("page"):
        return ""
    if c.get("cause") != "question":
        return ""
    return ('<form method="post" action="request" class="ask">'
            '<input type="hidden" name="page" value="%s">'
            '<textarea name="text" data-draft="%s" rows="3" maxlength="8000" required '
            'placeholder="寫下你的回答，交給開題者繼續開票"></textarea>'
            '<div><button>回答並交代</button></div></form>'
            % (e(c["page"]), e(act_draft("request", c["page"]))))


def render_card(c, actions=(), last=None, may_submit=False, sent=False):
    who = AUDIENCE_TEXT.get(c.get("audience"))
    if c.get("audience") == "main":
        actions = ()
        may_submit = False
    parts = ['<section class="wait" data-kind="%s" data-subject="%s" data-page="%s"%s%s>'
             % (e(c["kind"]), e(c["subject"]), e(c["page"]),
                ' data-audience="%s"' % e(c["audience"]) if who else "", ' data-ask="1"' if c.get("ask") else ""),
             '<p class="want">%s</p>' % e(c["want"])]
    if c.get("ask"):
        parts.append('<p class="ask-default">%s</p>' % e(ASK_DEFAULT + c["ask_default"]))
        parts.append('<p class="ask-proceeds" data-done="%d">%s</p>'
                     % (bool(c["ask_done"]), e(ASK_DONE if c["ask_done"] else ASK_PROCEEDS)))
    if who:
        parts.append('<span class="audience">%s</span>' % e(who))
    if c["cat"]:
        parts.append('<span class="cat">%s</span>' % e(c["cat"]))
    if c["feedback"]:
        parts.append('<pre class="feedback">%s</pre>' % e(c["feedback"]))
    if c["text"] is not None and not c.get("ask"):
        parts.append('<pre class="page-text">%s</pre>' % e(c["text"]))
        parts.append(render_options(c, may_submit))
    if c["timeline"]:
        parts.append('<a class="timeline" href="%s">時間軸</a>' % e(c["timeline"]))
    if sent:
        parts.append('<p class="sent" data-sent="1">已送出,正在套用;稍後會自動更新。</p>')
    if last:
        parts.append('<p class="last-act">%s</p>' % e(last))
    if may_submit:
        parts.append(render_request_answer_form(c))
    parts.append(render_act_form(c, actions))
    parts.append("</section>")
    return "".join(parts)


def render_decide_tab(cfg, snap, key, query, now):
    """`key` true means the viewer may submit (as for the request form): each card then gets its buttons."""
    cards = waiting_cards(snap, now)
    out = [DECIDE_STYLE, "<section><h2>要你判</h2>"]
    mine, others = [c for c in cards if c["user"]], [c for c in cards if not c["user"]]
    if not mine:
        out.append(empty_state("沒有要你判的事。", "主線問你的問題、要你登入或付款、碰到禁區的票、等你看過的群組,才會出現在這裡。"))
    sent = (query or {}).get("sent") or ""
    last = last_acts(cfg) if cards else {}
    def card_sent(c):
        draft = act_draft(c["subject"], c["page"])
        return bool(sent) and (sent == draft or sent.startswith(draft + "-o"))
    def shown(some):
        return [render_card(c, card_actions(snap, c) if key else (),
                            last.get((str(c["subject"]), str(c.get("page") or ""))),
                            bool(key), sent=card_sent(c)) for c in some]
    out.extend(shown(mine))
    if others:
        out.append('<details class="for-main"%s><summary>主線在處理的 (%d)</summary>'
                   '<p class="quiet">卡住的票與群組、環境問題:主線會處理,你不用回;想自己決定也可以按。</p>'
                   % (" open" if any(card_sent(c) for c in others) else "", len(others)))
        out.extend(shown(others))
        out.append("</details>")
    out.append("</section>")
    users = (cfg.raw.get("board") or {}).get("allowed_users")
    answered = answered_for_you(snap, users if isinstance(users, list) else [])
    if answered:
        out.append('<section id="answered-for-you"><h2>代你答的</h2>')
        out.extend('<div class="answered" data-page="%s" data-action="%s" data-by="%s"><p class="q">%s</p>'
                   '<p class="a"><span class="action">%s</span>%s</p><p class="who">%s · %s</p></div>'
                   % (e(a["page"]), e(a["action"]), e(a["by"]), e(a["question"]), e(a["action"]),
                      " · " + e(a["why"]) if a["why"] else "", e(a["by"]), e(a["at"]))
                   for a in answered)
        out.append("</section>")
    return "\n".join(out)


FILTER_STYLE = """<style>
form.filters{display:flex;flex-wrap:wrap;gap:var(--s2) var(--s4);align-items:center;padding:var(--s3) var(--s4);margin-bottom:var(--s2);background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg)}
form.filters label{display:flex;gap:6px;align-items:center;color:var(--quiet);font-size:13px}
form.filters input[type=search]{min-width:12em}
#tab-tickets td:last-child{min-width:14em}
#tab-tickets section>p.quiet{margin:0 0 var(--s2);font-size:12.5px;font-variant-numeric:tabular-nums}
@media (max-width:640px){form.filters label{flex:1 1 100%}form.filters select,form.filters input[type=search]{flex:1;min-width:0}}
</style>"""


def render_filters(snap, f):
    """The filter form; its controls show the filters f."""
    def select(name, label, options):
        out = ['<label>%s <select name="%s">' % (e(label), e(name))]
        for value, text in options:
            chosen = " selected" if f[name] == value else ""
            out.append('<option value="%s"%s>%s</option>' % (e(value), chosen, e(text)))
        out.append("</select></label>")
        return "".join(out)

    groups = chainmod.sequence(snap)
    parts = ['<form method="get" class="filters"><input type="hidden" name="tab" value="tickets">',
             select("state", "狀態", [("", "全部")] + [(s, STATE_TEXT.get(s, s)) for s in FILTER_STATES]),
             select("group", "整合分支", [("", "全部")] + [(g, g) for g in groups] + [("none", "未分組")]),
             select("cat", "原因", [("", "全部")] + list(CATEGORY_TEXT.items())),
             '<label>找 <input type="search" name="q" value="%s" placeholder="標題或 #票號"></label>' % e(f["q"]),
             '<label><input type="checkbox" name="done" value="1"%s> 顯示已落地與已取消</label>'
             % (" checked" if f["done"] else ""),
             "<noscript><button>套用</button></noscript></form>"]
    return "".join(parts)


REQUEST_FORM = ("<section class='request'><h2>交代新的事</h2><form method='post' action='request' class='ask'>"
                "<textarea name='text' data-draft='request' rows='5' maxlength='8000' required "
                "placeholder='像跟主線說話一樣寫:要做什麼、為什麼'></textarea>"
                "<div><button>交給開題者</button> <span class='quiet'>跟在主線下 ticket_creator.py "
                "一樣;網頁來的文字會先做注入檢查。</span></div></form></section>")


def render_tickets_tab(cfg, snap, key, query, now):
    out = [FILTER_STYLE]
    f = ticket_filters(query)
    if key:
        out.append(REQUEST_FORM)

    order = [i for i in dagmod.topo(snap.dag) + sorted(set(snap.tickets) - set(snap.dag)) if i in snap.tickets]
    order = [i for i in order if ticket_shown(snap.tickets[i], f)]
    out.append('<section><h2>票</h2>%s<p class="quiet">顯示 %d / 共 %d 張票</p>' % (
        render_filters(snap, f), len(order), len(snap.tickets)))
    out.append('<div class="scroll"><table><tr><th>票</th><th>狀態</th><th>輪</th>'
               '<th>整合分支</th><th>相依</th><th>驗證者</th><th>覆核</th><th>token</th>'
               '<th>快取讀</th><th>快取寫</th><th>分鐘</th><th>估 token</th><th>說明</th><th>標題</th></tr>')
    for ident in order:
        t = snap.tickets[ident]
        fresh, cached = tokens(t)
        state = t.get("state")
        note = ""
        if state == "stuck":
            note = (t.get("stuck") or {}).get("text") or ""
            note = note[:120]
        elif state == "running" and (t.get("waiting") or {}).get("reason") == "quota":
            until = t["waiting"].get("until")
            note = "%s,等到 %s 再跑" % (CATEGORY_TEXT["quota"], countdown(until, now) or until or "?")
        elif state == "running":
            run = t.get("run") or {}
            note = "issuer 跑了 %d 分" % (osx.age(run.get("started")) / 60) if run.get("started") else "剛派出"
        elif t.get("feedback"):
            note = "上一輪:" + t["feedback"][-1][:120]
        category = ticket_category(t)
        if category:
            note = "%s:%s" % (CATEGORY_TEXT[category], note)
        written = cache_written(t)
        complex_ = t.get("complexity") == "complex" or (t.get("complexity") is None and t.get("needs_review"))
        out.append("<tr class='s-%s'><td>#%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                   "<td>%s</td><td>%s</td>"
                   "<td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td>"
                   "<td class='num'>%s</td><td>%s</td><td>%s</td></tr>" % (
                       e(state), e(ident), e(STATE_TEXT.get(state, state)), e(t.get("round", 0)),
                       e(t.get("group") or ""), e(" ".join("#" + d for d in dagmod.deps(snap.dag, ident))),
                       e("有" if t.get("needs_verifier", True) else "無"), e("有" if complex_ else "無"),
                       e(UNKNOWN if fresh is None else format(fresh, ",")),
                       e(UNKNOWN if cached is None else format(cached, ",")),
                       e(UNKNOWN if written is None else format(written, ",")),
                       e(minutes(t) if minutes(t) is not None else ""),
                       e(format(t["token_estimate"], ",") if isinstance(t.get("token_estimate"), int) else UNKNOWN),
                       e(note), '<a href="?ticket=%s">%s</a>' % (quote(str(ident)), e(t.get("title")))))
    out.append("</table></div></section>")

    out.append('<section><h2>整合分支(一條 = 一個 PR)</h2><div class="scroll"><table><tr><th>組</th><th>狀態</th><th>原因</th>'
               '<th>分支</th><th>票</th><th>修補輪</th><th>最後一次 regression</th><th>發版</th></tr>')
    for g in [snap.groups[gid] for gid in reversed(chainmod.sequence(snap))]:
        if not group_shown(snap, g, f):
            continue
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='num'>%s</td><td>%s</td><td>%s</td></tr>" % (
            e(g["id"]), e(group_state_text(g, now)), e(CATEGORY_TEXT.get(group_category(snap, g), "")),
            '<a href="?group=%s">%s</a>' % (quote(str(g["id"])), e(g.get("branch") or g["id"])),
            e(" ".join("#" + i for i in g.get("members") or [])), e(g.get("fix_round", 0)),
            e((g.get("last_regression") or "")[:160]), e(RELEASE_TEXT.get(g.get("release"), ""))))
    out.append("</table></div></section>")

    pages = [(k, v) for k, v in sorted(snap.inbox.items(), reverse=True)
             if not v.get("acked") and not page_subject_finished(snap, v)]
    out.append('<section><h2>等你處理(收件匣未讀)</h2>')
    if not pages:
        out.append(empty_state("沒有。", "未讀的頁會在這裡;要你決定的事在「要你判」分頁。"))
    for name, p in pages:
        out.append("<div class='page k-%s'><div class='ph'>%s</div><pre>%s</pre>" % (
            e(p.get("kind")), e(page_head(p, name)), e(p.get("text"))))
        if key and p.get("audience") != "main":     # F-15: the main session alone acks its pages
            subject = "" if p.get("ref") is None else str(p.get("ref"))
            out.append('<form method="post" action="act" class="act">'
                       '<input type="hidden" name="subject" value="%s">'
                       '<input type="hidden" name="page" value="%s">'
                       '<button name="action" value="ack">知道了</button></form>'
                       % (e(subject), e(name)))
        out.append("</div>")
    out.append("<p class='quiet'>要你決定的事在「要你判」分頁。收下:<code>python3 devloop/tickets.py ack &lt;頁名&gt;</code></p>"
               "</section>")
    if key:
        out.append(render_jobs(cfg))

    out.append('<section><h2>記憶</h2><div class="scroll"><table><tr><th>檔</th><th>字元</th><th>暫存區</th>'
               '<th>上次整理</th></tr>')
    last = (snap.memory_state or {}).get("last") or {}
    for path in sorted(memory.files(cfg)):
        layer = path.split("/")[1] if path.count("/") == 2 else "project"
        name = os.path.basename(path)[:-3] if layer != "project" else "project"
        text = memory.read(cfg, path) or ""
        out.append("<tr><td>%s</td><td class='num'>%s</td><td class='num'>%s</td><td>%s</td></tr>" % (
            e(path), e(len(text)), e(len(memory.pending(snap, layer, name))), e(last.get(path) or "")))
    out.append("</table></div></section>")
    return "\n".join(out)


def empty_state(sentence, hint, icon="empty"):
    """An empty state: the sentence as before (p.quiet) and one helpful line under it."""
    return '<div class="empty i-%s"><p class="quiet">%s</p><p class="hint">%s</p></div>' % (e(icon), e(sentence), e(hint))


def stub_tab(heading):
    return "<section><h2>%s</h2><p class='quiet'>還沒有內容。</p></section>" % e(heading)


# ---------------------------------------------------------------- detail views

DETAIL_STYLE = """<style>
section.detail{display:grid;gap:var(--s2)}section.detail h2{font-size:17px}
section.detail dt{color:var(--quiet);font-size:12.5px}section.detail dd{margin:0;min-width:0;overflow-wrap:anywhere}
section.detail dd ol,section.detail dd ul{margin:0;padding-left:20px}
ol.timeline{margin:0;padding:var(--s2) var(--s4) var(--s2) 36px;background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg);font-size:13px}
ol.timeline li{margin:3px 0;padding-left:4px;overflow-wrap:anywhere}ol.timeline li::marker{color:var(--quiet);font-variant-numeric:tabular-nums}
ol.timeline time{font-family:var(--mono);font-size:12px;color:var(--quiet)}
ol.timeline li[data-kind=run]{color:var(--quiet)}
table.cost td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}table.cost tr.total td{font-weight:650;background:var(--sunken)}
a.back{display:inline-flex;align-items:center;min-height:32px}
</style>"""
EVENT_FIELDS = ("round", "reason", "target", "group", "note", "source")
COST_COLUMNS = (("role", "角色"), ("model", "模型"), ("effort", "強度"), ("round", "輪"), ("seconds", "秒"),
                ("outcome", "結果"), ("input_tokens", "input"), ("output_tokens", "output"),
                ("cache_read_tokens", "快取讀"), ("cache_write_tokens", "快取寫"), ("subagent", "子代理"), ("usd", "美元"), ("at", "時間"))


def render_timeline(history, rows, t=None):
    out = ['<ol class="timeline">']
    for kind, at, item in timeline(history, rows):
        if kind == "event":
            parts = ["<b>%s</b>" % e(item.get("event"))]
            parts += ["%s=%s" % (e(k), e(item[k])) for k in EVENT_FIELDS if item.get(k) not in (None, "")]
            if item.get("event") == "feedback" and item.get("round") is not None:
                text = feedback_text(t, item["round"])
                if text:
                    parts.append("<q>%s</q>" % e(text))
        else:
            parts = ["<b>%s</b>" % e(item.get("role") or UNKNOWN), e(cost_value(item, "model")),
                     e(seconds_text(item.get("seconds"))), e(item.get("outcome") or UNKNOWN)]
        out.append('<li data-kind="%s" data-at="%s"><time>%s</time> %s</li>' % (
            e(kind), e(at or ""), e(at or UNKNOWN), " · ".join(parts)))
    out.append("</ol>")
    return "".join(out)


def render_cost_table(rows):
    from core import agents
    rows = [r for r in rows or [] if isinstance(r, dict)]
    out = ['<div class="scroll"><table class="cost"><tr>%s</tr>' % "".join(
        "<th>%s</th>" % e(label) for _, label in COST_COLUMNS)]
    for row in rows:
        out.append("<tr>%s</tr>" % "".join('<td class="n">%s</td>' % e(cost_value(row, k)) for k, _ in COST_COLUMNS))
    sums = agents.total(rows)
    known = [v for v in (subagent_tokens(r) for r in rows) if v is not None]
    if known:
        sums["subagent"] = sum(known)
    cells = []
    for k, _ in COST_COLUMNS:
        if k == "role":
            cells.append("<td>合計</td>")
        elif k == "subagent":
            cells.append('<td class="n">%s</td>' % e(format(sums[k], ",") if k in sums else UNKNOWN))
        elif k in sums:
            cells.append('<td class="n">%s</td>' % e(cost_value(sums, k)))
        elif k == "outcome":
            cells.append("<td>%s</td>" % e("%d 次" % sums["runs"]))
        else:
            cells.append("<td></td>")
    out.append('<tr class="total">%s</tr></table></div>' % "".join(cells))
    return "".join(out)


def _dl(pairs):
    return "<dl>%s</dl>" % "".join("<dt>%s</dt><dd>%s</dd>" % (e(k), v) for k, v in pairs)


def render_ticket_detail(snap, ident):
    t = snap.tickets.get(ident)
    if not isinstance(t, dict):
        return "<section><p>%s</p></section>" % e("沒有 #%s 這張票" % ident)
    state = t.get("state")
    category = ticket_category(t)
    acceptance = "".join("<li>%s</li>" % e(a) for a in t.get("acceptance") or [])
    pairs = [("狀態", e(STATE_TEXT.get(state, state)))]
    if category:
        pairs.append(("原因", e(CATEGORY_TEXT.get(category, category))))
    group = t.get("group")
    pairs += [("整合分支", '<a href="?group=%s">%s</a>' % (quote(str(group)), e(group)) if group else ""),
              ("輪", e(t.get("round", 0))), ("目標", e(t.get("objective"))),
              ("驗收", "<ol>%s</ol>" % acceptance)]
    return "".join(['<section class="detail" data-ticket="%s"><h2>#%s %s</h2>' % (e(ident), e(ident), e(t.get("title"))),
                    _dl(pairs), "<h3>時間線</h3>", render_timeline(t.get("history"), t.get("cost"), t),
                    "<h3>花費</h3>", render_cost_table(t.get("cost")), "</section>"])


def render_group_detail(snap, gid, now=None):
    g = snap.groups.get(gid)
    if not isinstance(g, dict):
        return "<section><p>%s</p></section>" % e("沒有 %s 這個整合分支" % gid)
    members = []
    for i in g.get("members") or []:
        t = snap.tickets.get(str(i)) or {}
        state = t.get("state")
        members.append('<li><a href="?ticket=%s">#%s</a> %s</li>' % (
            quote(str(i)), e(i), e(STATE_TEXT.get(state, state) if state else UNKNOWN)))
    notes = "".join("<li>%s</li>" % e(n.get("text") if isinstance(n, dict) else n) for n in g.get("notes") or [])
    pairs = [("狀態", e(group_state_text(g, now))),
             ("原因", e(CATEGORY_TEXT.get(group_category(snap, g), ""))),
             ("分支", e(g.get("branch"))), ("修補輪", e(g.get("fix_round", 0))),
             ("最後一次 regression", e(g.get("last_regression") or "")),
             ("發版", e(RELEASE_TEXT.get(g.get("release"), g.get("release") or ""))),
             ("票", "<ul>%s</ul>" % "".join(members))]
    if notes:
        pairs.append(("備註", "<ul>%s</ul>" % notes))
    return "".join(['<section class="detail" data-group="%s"><h2>%s</h2>' % (e(gid), e(gid)), _dl(pairs),
                    "<h3>時間線</h3>", render_timeline(g.get("history"), g.get("cost")),
                    "<h3>花費</h3>", render_cost_table(g.get("cost")), "</section>"])


def render_detail(snap, wanted, now=None):
    kind, ident = wanted
    body = render_ticket_detail(snap, ident) if kind == "ticket" else render_group_detail(snap, ident, now)
    return "\n".join([DETAIL_STYLE, '<p><a class="back" href="?tab=tickets">← 所有票</a></p>', body])


# ---------------------------------------------------------------- tab: DAG

DAG_NODE_W, DAG_NODE_H, DAG_COL_W = 236, 38, 252
DAG_LIVE_H, DAG_ROW_GAP = 15, 30
DAG_LANE_HEAD, DAG_LANE_GAP, DAG_PAD, DAG_LANE_FOOT = 30, 26, 12, 14
DAG_OPEN_H, DAG_RAIL, DAG_MIN_W = 22, 14, 640
DAG_COLS = 4                     # tickets in one row of a lane: with the rails this fits main's 1280 px
DAG_READABLE_W = 900             # a narrower page scrolls the graph instead of shrinking it further
GROUP_STATE_TONE = {"landed": "landed", "cancelled": "cancelled", "stuck": "stuck", "open": "ready",
                    "pr": "running", "fixing": "running", "verified": "merged"}
DAG_STYLE = """<style>
#tab-dag{--s-ready:#475569;--s-running:#1d4ed8;--s-merged:#137333;--s-landed:#14532d;--s-stuck:#b91c1c;--s-cancelled:#5b6676;--chain:#b91c1c;--wait:#a3530a;--gedge:#6d28d9}
@media (prefers-color-scheme:dark){#tab-dag{--s-ready:#9da7b3;--s-running:#6ea8fe;--s-merged:#56d364;--s-landed:#3fb950;--s-stuck:#ff7b72;--s-cancelled:#8b949e;--chain:#ff7b72;--wait:#e3b341;--gedge:#c4a5ff}}
#tab-dag>section>p.quiet{margin:0 0 var(--s2);font-size:13px;max-width:96ch}
#tab-dag .dagbox{padding:var(--s2)}#tab-dag svg#dag{display:block;max-width:100%;height:auto;font-family:inherit}
#tab-dag rect.lane-bg{fill:var(--sunken)}#tab-dag .lane rect.band{fill:none;stroke:var(--line)}
#tab-dag .lane text.lh{fill:var(--ink);font-size:12px;font-weight:600;paint-order:stroke;stroke:var(--sunken);stroke-width:6px;stroke-linejoin:round}
#tab-dag .lane text.lh a{fill:var(--accent);text-decoration:underline}
#tab-dag .lane[data-tone=stuck] rect.band{stroke:var(--s-stuck);stroke-width:1.5}#tab-dag .lane[data-tone=running] rect.band{stroke:var(--s-running)}
#tab-dag .lane[data-tone=landed] rect.band,#tab-dag .lane[data-tone=cancelled] rect.band{stroke-dasharray:4 3}
#tab-dag .opening rect.band{fill:var(--sunken);stroke:var(--wait);stroke-dasharray:4 3}#tab-dag .opening text.lh{fill:var(--wait);font-size:12px;font-weight:600}
#tab-dag .open-item rect{fill:var(--card);stroke:var(--wait)}#tab-dag .open-item text{fill:var(--ink);font-size:12px}
#tab-dag .node rect{fill:var(--card);fill:color-mix(in srgb,var(--sc,var(--line)) 7%,var(--card));stroke:var(--sc,var(--line));stroke-width:1.5;transition:stroke-width var(--dur) var(--ease)}
#tab-dag .node text{fill:var(--ink);font-size:12px}#tab-dag .node text:first-of-type{font-weight:600}
#tab-dag .node text.st{fill:var(--sc,var(--quiet));font-size:11px;font-weight:600}
#tab-dag .node use.glyph{color:var(--sc,var(--quiet))}
#tab-dag .node text.live{fill:var(--quiet);font-size:11px;font-weight:400}
#tab-dag .node text.wait{fill:var(--wait);font-size:11px;font-weight:600}
#tab-dag .s-ready{--sc:var(--s-ready)}#tab-dag .s-running{--sc:var(--s-running)}#tab-dag .s-merged{--sc:var(--s-merged)}
#tab-dag .s-landed{--sc:var(--s-landed)}#tab-dag .s-stuck{--sc:var(--s-stuck)}#tab-dag .s-cancelled{--sc:var(--s-cancelled)}
#tab-dag .node.blocked rect{stroke:var(--chain);stroke-dasharray:5 3;stroke-width:2}
#tab-dag .node.blocker rect{stroke:var(--chain);stroke-width:3.5}
#tab-dag svg a:hover .node rect{stroke-width:2.75}#tab-dag svg a:focus{outline:none}#tab-dag svg a:focus-visible .node rect{stroke:var(--focus);stroke-width:3.5}
#tab-dag path.edge{fill:none;stroke:var(--quiet);stroke-width:1.4}#tab-dag path.edge.wait{stroke:var(--wait);stroke-width:2.5}
#tab-dag path.edge.chain{stroke:var(--chain);stroke-width:3}
#tab-dag path.lanewait{fill:none;stroke:var(--wait);stroke-width:2;stroke-dasharray:6 3}#tab-dag path.lanewait.chain{stroke:var(--chain)}
#tab-dag path.far{pointer-events:none}#tab-dag path.far:not(.chain):not(.on){visibility:hidden}#tab-dag path.on{stroke-width:3.5}
#tab-dag path.gedge{fill:none;stroke:var(--gedge);stroke-width:2.25}#tab-dag path.gedge.ge-after{stroke-width:3}
#tab-dag path.gedge.ge-hold{stroke-width:1.75;stroke-dasharray:2 4;stroke-linecap:round}
#tab-dag marker polygon{fill:var(--quiet)}#tab-dag marker.m-wait polygon{fill:var(--wait)}#tab-dag marker.m-chain polygon{fill:var(--chain)}
#tab-dag marker.m-group polygon{fill:var(--gedge)}
#tab-dag .legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12.5px;align-items:center;margin-bottom:var(--s3)}
#tab-dag .legend span{display:inline-flex;gap:6px;align-items:center;white-space:nowrap}
#tab-dag .legend i{display:inline-block;width:16px;height:12px;border-radius:3px;border:2px solid var(--sc,var(--line));background:var(--card)}
#tab-dag .legend span[class*=g-] i{border:0;border-radius:0;width:12px;height:12px;background:var(--sc);-webkit-mask:var(--glyph) center/contain no-repeat;mask:var(--glyph) center/contain no-repeat}
#tab-dag .legend i.blocked{border:2px dashed var(--chain)}#tab-dag .legend i.blocker{border:3px solid var(--chain)}
#tab-dag .legend i.wait{border:2px solid var(--wait)}
#tab-dag .legend i.tline,#tab-dag .legend i.gline{width:22px;height:0;border:0;border-radius:0;border-top:2px solid var(--quiet);background:none}
#tab-dag .legend .ge-deps i.gline{border-top:2.5px solid var(--gedge)}#tab-dag .legend .ge-after i.gline{border-top:3.5px solid var(--gedge)}
#tab-dag .legend .ge-hold i.gline{border-top:2px dotted var(--gedge)}
#tab-dag .legend b{font-weight:600;color:var(--quiet);margin-right:2px}
</style>"""


def dag_lane_title(cfg, g, gid, label, rows, now, snap):
    """(markup inside the lane's <text class="lh">, extra attributes of the lane <g>); a group in
    the chain gets its place (and the group it waits for, if any) as the last parts."""
    if g is None or cfg is None or rows is None:
        return e(gid + " · " + label if gid else label), ""
    parts, attrs = [e(gid), e(group_state_text(g, now))], []
    mine = dag_group_rows(gid, rows)
    for row in mine:
        parts.extend(e(x) for x in dag_now_parts(row))
        if row["started"] is not None:
            parts.append(e(time.strftime("%H:%M", time.localtime(row["started"])) + " 起"))
            if now is not None:
                parts.append(e(live_elapsed(now - row["started"])))
    if mine:
        attrs.append(' data-now="%s"' % e(mine[0]["kind"]))
    last, red = dag_last_regression(g.get("last_regression"))
    if last:
        parts.append('<a href="?group=%s">%s</a>' % (e(quote(gid)), e(last)))
    if red is not None:
        attrs.append(' data-red="%s"' % e(red))
    members = "%d" % len(g.get("members") or [])
    parts.append(e(members + " 張"))
    attrs.insert(0, ' data-members="%s"' % e(members))
    chain_order = chainmod.order(snap)
    if gid in chain_order:
        place = "%d" % (chain_order.index(gid) + 1)
        parts.append(e("鏈上第 %s 個" % place))
        attrs.append(' data-place="%s"' % e(place))
        earlier = chainmod.waits_for(snap, gid)
        if earlier is not None:
            parts.append(e("等 %s 落地" % earlier))
            attrs.append(' data-waits="%s"' % e(earlier))
    return " · ".join(parts), "".join(attrs)


def _text_px(text):
    """A rough width in px of `text` at 12px: wide (CJK) characters 12, others 7."""
    return sum(12 if ord(ch) > 0x2e7f else 7 for ch in str(text))


def _clip_px(text, px):
    """`text` cut with "…" to about `px` wide at 12px."""
    text = str(text or "")
    if _text_px(text) <= px:
        return text
    while text and _text_px(text) > px - 12:
        text = text[:-1]
    return text.rstrip() + "…"


def _vcurve(x1, y1, x2, y2, bend):
    """A line from (x1, y1) to (x2, y2) that leaves and arrives vertically: the change of column happens
    within the first `bend` px (a gap between rows), the rest runs straight in the end's column."""
    if x1 == x2 or abs(y2 - y1) <= bend:
        mid = (y1 + y2) / 2.0
        return "M%g %g C%g %g %g %g %g %g" % (x1, y1, x1, mid, x2, mid, x2, y2)
    yb = y1 + (-bend if y2 < y1 else bend)
    mid = (y1 + yb) / 2.0
    return "M%g %g C%g %g %g %g %g %g L%g %g" % (x1, y1, x1, mid, x2, mid, x2, yb, x2, y2)


def _edge_ends(src, dst):
    """(x1, y1, x2, y2) of a line from box src to box dst (x, y, w, h): from the facing sides, so a
    line to a box above leaves the top of src and enters the bottom of dst."""
    (sx, sy, sw, sh), (dx, dy, dw, dh) = src, dst
    if sy >= dy + dh:          # dst above
        return sx + sw / 2.0, sy, dx + dw / 2.0, dy + dh
    if dy >= sy + sh:          # dst below
        return sx + sw / 2.0, sy + sh, dx + dw / 2.0, dy
    if sx <= dx:               # side by side
        return sx + sw, sy + sh / 2.0, dx, dy + dh / 2.0
    return sx, sy + sh / 2.0, dx + dw, dy + dh / 2.0


def dag_place(snap, idents, cols=None):
    """{id: (row, column)} of one lane's tickets, row 0 at the bottom: a ticket sits above the tickets of the
    lane it depends on, at most `cols` (DAG_COLS) in a row, so the graph never grows wider than the page. A
    ticket takes the column of one of its dependencies when that is free, else the leftmost one free up to its
    farthest dependency; that column stays free of nodes in between, so no line runs through a ticket. When no
    row offers one, the line passes under a ticket instead of widening the graph."""
    cols = cols or DAG_COLS
    lane = set(idents)
    below = dict((i, [d for d in dagmod.deps(snap.dag, i) if d in lane and d != i]) for i in idents)
    used, place, left = set(), {}, sorted(idents, key=_num_key)
    while left:
        ident = next((i for i in left if all(d in place for d in below[i])), left[0])    # a cycle: any of them
        left.remove(ident)
        deps = [d for d in below[ident] if d in place]
        low = 1 + max([place[d][0] for d in deps] or [-1])
        first = 1 + min([place[d][0] for d in deps] or [low - 1])
        wanted = [place[d][1] for d in sorted(deps, key=lambda d: (-place[d][0], _num_key(d)))]
        order = list(dict.fromkeys(wanted + list(range(cols))))
        top = 1 + max([r for r, _ in used] or [-1])

        def spot(clear):
            return next(((r, c) for r in range(low, max(low, top) + 1) for c in order
                         if (r, c) not in used and (not clear or all((k, c) not in used for k in range(first, r)))), None)
        r, c = spot(True) or spot(False)
        place[ident] = (r, c)
        used.update((k, c) for k in range(min(first, r), r + 1))
    return place


def _node_line(text):
    """A node's line under its title: cut to the node's width, the whole of it as the tooltip."""
    short = _clip_px(text, (DAG_NODE_W - 16) * 12 / 11.0)      # 11px text
    return e(short) + ("" if short == text else "<title>%s</title>" % e(text))


def _dag_defs():
    """Arrowheads (one per edge style) and one <symbol> per state glyph (no <path>: readers walk paths as edges)."""
    markers = "".join(
        '<marker id="dag-arrow%s" class="m%s" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="%s" markerHeight="%s" '
        'orient="auto" markerUnits="userSpaceOnUse"><polygon points="0,1 10,5 0,9"/></marker>'
        % (suffix, suffix, size, size) for suffix, size in (("", 9), ("-wait", 11), ("-chain", 12), ("-group", 12)))
    symbols = "".join(
        '<symbol id="dag-g-%s" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round">%s</symbol>' % (state, body.replace("C", "currentColor"))
        for state, body in STATE_GLYPHS.items())
    return "<defs>%s%s</defs>" % (markers, symbols)


def dag_svg(snap, shown, layers, blocked, blockers, cfg=None, live=None, now=None):
    """The <svg id="dag">, flowing top to bottom from new to old: the 待開 lane, then one band per
    lane in dag_lanes order (newest first). Inside a band a ticket sits above what it depends on
    (dag_place); a ticket edge runs from the dependency up to the ticket that waits for it, arrow at the
    waiting end. A line to another band's ticket is drawn only while the pointer is on one of its two
    tickets, or when it is stuck: always shown, those lines cover the graph. Group edges (dag_group_edges) run along rails left of
    the bands, from the group waited for to the group that waits, arrow at the waiting band."""
    lanes = dag_lanes(snap, shown)
    gedges = dag_group_edges(snap, [gid for gid, _ in lanes])
    members = {}
    for ident in shown:
        members.setdefault(snap.tickets[ident].get("group") or "", []).append(ident)
    rows, column = {}, {}            # {lane: {row: ids}}, row 0 at the bottom
    for gid, idents in members.items():
        for ident, (r, c) in dag_place(snap, idents).items():
            rows.setdefault(gid, {}).setdefault(r, []).append(ident)
            column[ident] = c
    lines = dict((i, dag_node_live(i, live, cfg, now)) for i in shown)
    waits = dag_waits(cfg, snap, shown, live) if cfg is not None else {}
    for ident, (kind, text, on, _) in waits.items():
        attrs = {"data-wait": kind}
        if kind == "deps":
            attrs["data-wait-on"] = " ".join(on)
        lines[ident] = lines[ident] + [(text, attrs)]
    wait_edges, lane_lines = dag_wait_marks(snap, shown, waits)
    node_h = dict((i, DAG_NODE_H + DAG_LIVE_H * len(lines[i])) for i in shown)

    band_x = DAG_PAD + (10 + DAG_RAIL * len(gedges) if gedges else 0)
    node_x0 = band_x + 14
    cols = 1 + max(column.values())
    titles = dict((gid, dag_lane_title(cfg, snap.groups.get(gid), gid, label, live, now, snap)) for gid, label in lanes)
    opening = dag_opening(snap, live, now)
    width = max(DAG_MIN_W, node_x0 + cols * DAG_COL_W - (DAG_COL_W - DAG_NODE_W) + 14 + DAG_PAD,
                max([band_x + 24 + _text_px(html.unescape(re.sub(r"<[^>]*>", "", t))) + DAG_PAD
                     for t, _ in titles.values()] or [0]),
                max([band_x + 40 + _text_px(text) + DAG_PAD for _, text, _ in opening] or [0]))
    band_w = width - band_x - DAG_PAD

    pos, lane_out, lane_box, backs, y = {}, [], {}, [], DAG_PAD
    if opening:
        oh = DAG_LANE_HEAD + len(opening) * (DAG_OPEN_H + 4) + 6
        part = ['<g class="opening" data-lane="待開">',
                '<rect class="band" x="%d" y="%d" width="%d" height="%d" rx="8"/>' % (band_x, y, band_w, oh),
                '<text class="lh" x="%d" y="%d">待開</text>' % (band_x + 12, y + 19)]
        iy = y + DAG_LANE_HEAD
        for attrs, text, href in opening:
            box = ('<g class="open-item"%s><rect x="%d" y="%d" width="%d" height="%d" rx="5"/>'
                   '<text x="%d" y="%d">%s</text></g>' % (
                       "".join(' %s="%s"' % (a, e(v)) for a, v in attrs.items()),
                       band_x + 12, iy, band_w - 24, DAG_OPEN_H, band_x + 22, iy + 15, e(text)))
            part.append('<a href="%s">%s</a>' % (e(href), box) if href else box)
            iy += DAG_OPEN_H + 4
        part.append("</g>")
        lane_out.append("\n".join(part))
        y += oh + DAG_LANE_GAP
    for gid, label in lanes:
        title, lane_attrs = titles[gid]
        g = snap.groups.get(gid)
        tone = GROUP_STATE_TONE.get((g or {}).get("state")) if gid else None
        part = []
        cur = y + DAG_LANE_HEAD
        for r in sorted(rows.get(gid, {}), reverse=True):
            idents = sorted(rows[gid][r], key=lambda i: column[i])
            row_h = max(node_h[i] for i in idents)
            for ident in idents:
                t = snap.tickets[ident]
                x, ny = node_x0 + column[ident] * DAG_COL_W, cur
                pos[ident] = (x, ny, DAG_NODE_W, node_h[ident])
                state = str(t.get("state") or "")
                cls = ["node", "s-" + state]
                extra = ""
                if ident in blocked:
                    cls.append("blocked")
                    extra = ' data-blocked-by="%s"' % e(" ".join(blocked[ident]))
                if ident in blockers:
                    cls.append("blocker")
                state_text = STATE_TEXT.get(state, state)
                if ident in waits:
                    kind, _, on, member = waits[ident]
                    extra += ' data-wait="%s"' % e(kind)
                    if kind == "deps":
                        extra += ' data-wait-on="%s"' % e(" ".join(on))
                    if member:
                        extra += ' data-member="%s"' % e(member)
                        state_text = MEMBER_TEXT
                nlive = len(lines[ident]) - (1 if ident in waits else 0)
                live_text = "".join(
                    '<text class="%s" x="%d" y="%d"%s>%s</text>' % (
                        "live" if k < nlive else "wait", x + 10, ny + 31 + DAG_LIVE_H * (k + 1),
                        "".join(' %s="%s"' % (a, e(v)) for a, v in attrs.items()), _node_line(text))
                    for k, (text, attrs) in enumerate(lines[ident]))
                glyph = ('<use class="glyph" href="#dag-g-%s" x="%d" y="%d" width="11" height="11"/>'
                         % (e(state), x + 10, ny + 21) if state in STATE_GLYPHS else "")
                part.append('<a href="?ticket=%s"><g class="%s" data-id="%s" data-state="%s" data-group="%s" '
                            'data-layer="%d"%s><title>#%s %s</title>'
                            '<rect x="%d" y="%d" width="%d" height="%d" rx="6"/>'
                            '<text x="%d" y="%d">#%s %s</text>%s<text class="st" x="%d" y="%d">%s</text>%s</g></a>' % (
                                e(ident), e(" ".join(cls)), e(ident), e(state), e(t.get("group") or ""),
                                layers[ident], extra, e(ident), e(t.get("title")),
                                x, ny, DAG_NODE_W, node_h[ident],
                                x + 10, ny + 16, e(ident), e(_clip_px(t.get("title"), DAG_NODE_W - 32 - _text_px(ident))), glyph,
                                x + 26 if glyph else x + 10, ny + 31, e(state_text), live_text))
            cur += row_h + DAG_ROW_GAP
        height = cur - DAG_ROW_GAP - y + DAG_LANE_FOOT
        lane_box[gid] = (band_x, y, band_w, height)
        backs.append('<rect class="lane-bg" x="%d" y="%d" width="%d" height="%d" rx="8"/>' % (band_x, y, band_w, height))
        head = ['<g class="lane" data-group="%s"%s%s>' % (e(gid), ' data-tone="%s"' % e(tone) if tone else "", lane_attrs),
                '<rect class="band" x="%d" y="%d" width="%d" height="%d" rx="8"/>' % (band_x, y, band_w, height),
                '<text class="lh" x="%d" y="%d">%s</text>' % (band_x + 12, y + 19, title)]
        lane_out.append("\n".join(head + part + ["</g>"]))
        y += height + DAG_LANE_GAP

    edges, far = [], []              # far: a line between two bands, seen on hover (DAG_SCRIPT) or when stuck
    for a in sorted(shown, key=_num_key):
        for b in dagmod.deps(snap.dag, a):
            if b not in shown:
                continue
            chain = a in blocked and (b in blocked or b in blockers)
            wait = (b, a) in wait_edges
            here = (snap.tickets[a].get("group") or "") == (snap.tickets[b].get("group") or "")
            (edges if here else far).append(
                '<path class="edge%s%s%s" data-from="%s" data-to="%s" d="%s" marker-end="url(#dag-arrow%s)"/>' % (
                    "" if here else " far", " wait" if wait else "", " chain" if chain else "", e(b), e(a),
                    _vcurve(*_edge_ends(pos[b], pos[a]), bend=DAG_ROW_GAP - 8 if here else float("inf")),
                    "-chain" if chain else ("-wait" if wait else "")))
    for gid, a, stuck in lane_lines:
        if gid not in lane_box or a not in pos:
            continue
        bx, by, _, bh = lane_box[gid]
        far.append('<path class="lanewait far%s" data-from="lane:%s" data-to="%s" d="%s" marker-end="url(#dag-arrow%s)"/>' % (
            " chain" if stuck else "", e(gid), e(a), _vcurve(*_edge_ends((bx + 18, by, 0, bh), pos[a]), bend=float("inf")),
            "-chain" if stuck else "-wait"))

    rails = []
    place = dict((gid, i) for i, (gid, _) in enumerate(lanes))
    for k, (frm, to, kinds) in enumerate(sorted(gedges, key=lambda ge: (abs(place[ge[0]] - place[ge[1]]), place[ge[1]]))):
        rx = band_x - 10 - DAG_RAIL * k
        y1, y2 = lane_box[frm][1] + 14 + 4 * (k % 3), lane_box[to][1] + 14 + 4 * (k % 3)
        r = min(6, abs(y2 - y1) / 2.0)
        sign = -1 if y2 < y1 else 1
        d = ("M%g %g H%g Q%g %g %g %g V%g Q%g %g %g %g H%g"
             % (band_x, y1, rx + r, rx, y1, rx, y1 + sign * r, y2 - sign * r, rx, y2, rx + r, y2, band_x - 1))
        text = "%s 等 %s:%s" % (to, frm, "、".join(GROUP_EDGE_TEXT[k_] for k_ in kinds))
        rails.append('<path class="gedge %s" data-from="group:%s" data-to="group:%s" data-kinds="%s" d="%s" '
                     'marker-end="url(#dag-arrow-group)"><title>%s</title></path>'
                     % (" ".join("ge-" + k_ for k_ in kinds), e(frm), e(to), e(" ".join(kinds)), d, e(text)))
    height = y - DAG_LANE_GAP + DAG_PAD
    # Paint order: lane fills, then the lines, then the lanes' frames, titles and nodes, so a line runs
    # under a node and ends at its border. Lines stay outside any <g>: the
    # first <g> of the svg is the 待開 lane, or the first lane.
    return ('<svg id="dag" xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" style="min-width:%dpx" '
            'role="img" aria-label="票的相依圖:上面是新的,下面是舊的">\n%s\n%s\n%s\n%s\n%s\n</svg>'
            % (width, height, width, height, min(width, DAG_READABLE_W), _dag_defs(), "".join(backs), "".join(rails), "".join(edges),
               "\n".join(lane_out) + "\n" + "".join(far)))


def render_dag_legend():
    items = ['<span class="s-%s g-%s"><i></i>%s</span>' % (e(s), e(s), e(text)) for s, text in STATE_TEXT.items()]
    items.append('<span><i class="blocked"></i>%s</span>' % e(BLOCKED_TEXT))
    items.append('<span><i class="blocker"></i>%s</span>' % e(BLOCKER_TEXT))
    items.append('<span><i class="wait"></i>%s</span>' % e(WAIT_PATH_TEXT))
    items.append('<span><i class="tline"></i>%s</span>' % e(TICKET_EDGE_TEXT))
    items.extend('<span class="ge-%s"><i class="gline"></i>%s</span>' % (e(k), e(text)) for k, text in GROUP_EDGE_TEXT.items())
    return '<div class="legend">%s</div>' % "".join(items)


DAG_SCRIPT = """<script>
(function () {
  var svg = document.getElementById('dag');
  function show(el) {
    var node = el && el.closest ? el.closest('.node') || (el.closest('a') || el).querySelector('.node') : null;
    var id = node ? node.dataset.id : null;
    svg.querySelectorAll('path.edge, path.lanewait').forEach(function (p) {
      p.classList.toggle('on', id !== null && (p.dataset.from === id || p.dataset.to === id));
    });
  }
  svg.addEventListener('pointerover', function (ev) { show(ev.target.closest('.node')); });
  svg.addEventListener('pointerleave', function () { show(null); });
  svg.addEventListener('focusin', function (ev) { show(ev.target); });
  svg.addEventListener('focusout', function () { show(null); });
})();
</script>"""


def render_dag_tab(cfg, snap, query, now):
    done = (query or {}).get("done") == "1"
    blockers = dag_blockers(snap)
    blocked = dag_blocked(snap, blockers)
    shown = dag_shown(snap, blocked, done)
    toggle = ('<a href="?tab=dag">收起已落地與已取消</a>' if done
              else '<a href="%s">顯示已落地與已取消</a>' % e("?tab=dag&done=1"))
    refresh = '<a class="refresh" href="%s">重新整理</a>' % e("?tab=dag&done=1" if done else "?tab=dag")
    out = [DAG_STYLE, '<section>%s<h2>DAG</h2><p class="quiet">由上到下是由新到舊:最上面是待開與未分組的票,'
           '往下是鏈上越早落地的整合分支,最下面是已落地的。一條帶 = 一個整合分支,票在它依賴的票上面;'
           '箭頭從被依賴的票往上指向等它的票。滑鼠移到票上,會畫出它跨組的相依;左側的紫線是組與組的相依;紅線是卡住的鏈。 %s</p>'
           % (refresh, toggle), render_dag_legend()]
    if not shown:
        out.append(empty_state("沒有要顯示的票", "還沒落地的票會畫在這裡;要看已落地與已取消的,按上面的連結。", "dag") + "</section>")
        return "\n".join(out)
    layers = dag_layers(snap, shown)
    out.append('<div class="scroll dagbox" tabindex="0" role="region" aria-label="DAG 圖(可捲動)">%s</div></section>' % dag_svg(
        snap, shown, layers, blocked, blockers, cfg, [r for r in live_rows(cfg, snap, now) if r["state"] != "ended"], now))
    out.append(DAG_SCRIPT)
    return "\n".join(out)


TOKEN_STYLE = """<style>
#tab-tokens td.n{text-align:right;font-variant-numeric:tabular-nums}
#tab-tokens .charts{display:flex;flex-wrap:wrap;gap:var(--s3);margin-bottom:var(--s3)}
#tab-tokens figure{margin:0;padding:var(--s2) var(--s3);background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg);max-width:100%;overflow-x:auto}
#tab-tokens figcaption{font-size:12px;color:var(--quiet);margin-bottom:4px}
#tab-tokens svg.chart{display:block;background:var(--sunken);border-radius:var(--r-sm)}
#tab-tokens rect.bar{fill:var(--accent)}#tab-tokens rect.bar:hover{fill:var(--ink)}
#tab-tokens>p.quiet{margin:0}#tab-tokens table:not(.scroll table){background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg)}
</style>"""


def _measure_cells(rows):
    return "".join('<td class="n">%s</td>' % e(cell(rows, m)) for m, _ in TABLE_MEASURES)


def _measure_heads():
    return "".join("<th>%s</th>" % e(label) for _, label in TABLE_MEASURES)


def token_chart(measure, label, days, by_day):
    """One bar per day; data-value is the day's sum, '' when the day's cell is 未知 or '—'."""
    sums = [measure_sum(by_day[d], measure)[0] for d in days]
    top = max([v for v in sums if v] or [1])
    w, h, bw = 4 + 10 * len(days), 84, 8
    bars = []
    for i, (day, v) in enumerate(zip(days, sums)):
        value = "" if v is None else ("%.2f" % v if measure == "usd" else str(v))
        height = 0 if not v else max(1, round(80.0 * v / top))
        bars.append('<rect class="bar" data-day="%s" data-value="%s" x="%d" y="%d" width="%d" height="%d">'
                    '<title>%s %s</title></rect>' % (e(day), e(value), 2 + 10 * i, 82 - height, bw, height,
                                                     e(day), e(value or UNKNOWN)))
    return ('<figure><figcaption>%s</figcaption><svg class="chart" data-measure="%s" width="%d" height="%d" '
            'viewBox="0 0 %d %d">%s</svg></figure>' % (e(label), e(measure), w, h, w, h, "".join(bars)))


def render_split(heading, rows, key):
    groups = {}
    for row in rows:
        groups.setdefault(row.get(key) or UNKNOWN, []).append(row)
    out = ['<section><h2>%s</h2><div class="scroll"><table><tr><th>%s</th><th>次數</th>%s</tr>'
           % (e(heading), e("角色" if key == "role" else "模型"), _measure_heads())]
    for name in sorted(groups, key=str):
        out.append('<tr><td>%s</td><td class="n">%d</td>%s</tr>' % (e(name), run_count(groups[name]),
                                                                   _measure_cells(groups[name])))
    out.append("</table></div></section>")
    return "".join(out)


def render_accounts(usage, now):
    """The Token tab's per-account section: runs and tokens of each account (or command, as the cost rows
    name it) over each USAGE_WINDOWS window, and what its cooldown records wait for."""
    heads = "".join("<th>%s 次數</th><th>%s token</th>" % (e(label), e(label)) for _, label, _ in USAGE_WINDOWS)
    out = ['<section id="accounts"><h2>依帳號</h2>'
           "<p class='quiet'>帳號或指令照花費紀錄記的名字(adapter 的帳號 id,否則是程式名);"
           "token 是輸入 + 輸出 + 快取讀。冷卻中的帳號寫出重置時間與剩下多久。</p>"]
    if not usage:
        out.append("<p class='quiet'>近 7 天沒有執行,也沒有帳號在冷卻。</p></section>")
        return "".join(out)
    out.append('<div class="scroll"><table><tr><th>帳號 / 指令</th>%s<th>冷卻</th></tr>' % heads)
    for a in usage:
        cells = []
        for name, _, _ in USAGE_WINDOWS:
            w = a["windows"][name]
            cells.append('<td class="n">%d</td><td class="n">%s</td>'
                         % (w["runs"], e(UNKNOWN if w["tokens"] is None else format(w["tokens"], ","))))
        cools = ";".join(cooldown_text(c, now) for c in a["cooldown"])
        out.append('<tr data-account="%s"><td>%s</td>%s<td>%s</td></tr>'
                   % (e(a["account"] or ""), e(a["account"] or UNKNOWN), "".join(cells), e(cools)))
    out.append("</table></div></section>")
    return "".join(out)


def _num_text(value):
    return UNKNOWN if value is None else format(value, ",")


def render_breakdown(data):
    """The Token tab's #73 sections from usage_breakdown: tokens per request (the ten with the most) and
    turns and peak context per run, by role."""
    out = ['<section id="requests"><h2>依需求</h2><p class="quiet">一個需求開出的票(含開題、改票與沒開出票的'
           "開題執行)加總;token 是輸入 + 輸出 + 快取讀。群組的合併、修紅與 regression 不算在需求上。</p>"]
    if not data["requests"]:
        out.append("<p class='quiet'>還沒有需求的花費紀錄。</p></section>")
    else:
        out.append('<div class="scroll"><table><tr><th>需求</th><th>票</th><th>落地</th><th>次數</th>'
                   "<th>token</th><th>美元</th></tr>")
        for r in data["requests"][:10]:
            out.append('<tr data-request="%s"><td>%s</td><td class="n">%d</td><td class="n">%d</td>'
                       '<td class="n">%d</td><td class="n">%s</td><td class="n">%s</td></tr>'
                       % (e(r["request"]), e(r["text"] or r["request"]), r["tickets"], r["landed"], r["runs"],
                          e(_num_text(r["tokens"])), e(UNKNOWN if r["usd"] is None else money(r["usd"]))))
        out.append("</table></div></section>")
    out.append('<section id="runs"><h2>每次執行的輪數與 context</h2><p class="quiet">輪數與 context 峰值只有 claude '
               "的執行記得到(輪數照它的結果行,峰值照它的對話紀錄);記不到的算未知。</p>"
               '<div class="scroll"><table><tr><th>角色</th><th>次數</th><th>有輪數的</th><th>平均輪數</th>'
               "<th>最多輪數</th><th>平均峰值</th><th>最高峰值</th></tr>")
    for name, r in list(data["roles"].items()) + [("全部", data["runs"])]:
        out.append('<tr data-role="%s"><td>%s</td><td class="n">%d</td><td class="n">%d</td><td class="n">%s</td>'
                   '<td class="n">%s</td><td class="n">%s</td><td class="n">%s</td></tr>'
                   % (e(name), e(name), r["runs"], r["measured_runs"],
                      e(UNKNOWN if r["turns_mean"] is None else r["turns_mean"]), e(_num_text(r["turns_max"])),
                      e(_num_text(r["peak_context_mean"])), e(_num_text(r["peak_context_max"]))))
    out.append("</table></div></section>")
    return "".join(out)


def render_tokens_tab(cfg, snap, query, now):
    days = token_days(now)
    by_day = dict((d, []) for d in days)
    for row in cost_rows(snap):
        day = row_day(row)
        if day in by_day:
            by_day[day].append(row)
    recent = [row for d in days for row in by_day[d]]
    out = [TOKEN_STYLE, "<p class='quiet'>開題者開票與改票的執行都算在這些數字裡:開票那次分攤在它開的票上,"
           "改票記在被改的票上,沒開出票的記在它寫的決定頁上。</p>"]

    out.append('<section><h2>近 30 天</h2><div class="scroll"><table><tr><th>次數</th>%s</tr>'
               '<tr><td class="n">%d</td>%s</tr></table></div></section>'
               % (_measure_heads(), run_count(recent), _measure_cells(recent)))

    out.append('<section><h2>每天</h2><div class="charts">%s</div>'
               % "".join(token_chart(m, label, days, by_day) for m, label in TOKEN_MEASURES))
    out.append('<div class="scroll"><table><caption>每天</caption><tr><th>日期</th><th>次數</th>%s</tr>' % _measure_heads())
    for d in days:
        out.append('<tr><td>%s</td><td class="n">%d</td>%s</tr>' % (e(d), run_count(by_day[d]), _measure_cells(by_day[d])))
    out.append("</table></div></section>")

    out.append(render_split("依角色", recent, "role"))
    out.append(render_split("依模型", recent, "model"))

    landed = [t for t in snap.tickets.values() if t.get("state") == "landed"]
    tok = [v for v in (ticket_tokens(t) for t in landed) if v is not None]
    usd = [v for v in (ticket_dollars(t) for t in landed) if v is not None]
    out.append('<section><h2>每張落地票</h2><table><tr><th>token(中位)</th><th>美元(中位)</th></tr>'
               '<tr><td class="n">%s</td><td class="n">%s</td></tr></table></section>'
               % (e(median_text(tok, lambda m: format(int(m), ","))), e(median_text(usd, money))))

    priced = [t for t in snap.tickets.values() if ticket_dollars(t) is not None]
    priced.sort(key=lambda t: (-ticket_dollars(t), _num_key(t.get("id"))))
    out.append('<section><h2>最貴的十張</h2><div class="scroll"><table><tr><th>票</th><th>標題</th><th>狀態</th>'
               '<th>token</th><th>快取寫</th><th>美元</th><th>次數</th></tr>')
    for t in priced[:10]:
        tk, cw = ticket_tokens(t), cache_written(t)
        out.append('<tr><td><a href="?ticket=%s">#%s</a></td><td>%s</td><td>%s</td><td class="n">%s</td>'
                   '<td class="n">%s</td><td class="n">%s</td><td class="n">%d</td></tr>'
                   % (quote(str(t.get("id")), safe=""), e(t.get("id")), e(t.get("title")),
                      e(STATE_TEXT.get(t.get("state"), t.get("state"))),
                      e(UNKNOWN if tk is None else format(tk, ",")), e(UNKNOWN if cw is None else format(cw, ",")),
                      e(money(ticket_dollars(t))), len(t.get("cost") or [])))
    out.append("</table></div></section>")

    estimated = [t for t in landed if _number(t.get("token_estimate"), "tokens") is not None]
    estimated.sort(key=lambda t: _num_key(t.get("id")))
    out.append('<section><h2>估計與實際</h2><div class="scroll"><table><tr><th>票</th><th>估計</th><th>實際</th>'
               '<th>比</th></tr>')
    ratios = {"all": [], "simple": [], "complex": []}
    for t in estimated:
        tk, est = ticket_tokens(t), t["token_estimate"]
        ratio = tk / float(est) if tk is not None and est else None
        if ratio is not None:
            ratios["all"].append(ratio)
            ratios.setdefault(ticket_complexity(t), []).append(ratio)
        out.append('<tr><td>#%s</td><td class="n">%s</td><td class="n">%s</td><td class="n">%s</td></tr>'
                   % (e(t.get("id")), e(format(est, ",")), e(UNKNOWN if tk is None else format(tk, ",")),
                      e(UNKNOWN if ratio is None else "%.2f" % ratio)))
    out.append("</table></div>")
    ratio_fmt = lambda m: "%.2f" % m  # noqa: E731
    out.append('<table><tr><th>比的中位</th><th></th></tr>%s</table></section>' % "".join(
        '<tr><td>%s</td><td class="n">%s</td></tr>' % (e(label), e(median_text(ratios[k], ratio_fmt)))
        for k, label in (("all", "全部"), ("simple", "simple"), ("complex", "complex"))))
    out.append(render_breakdown(usage_breakdown(snap)))
    out.append(render_accounts(account_usage(cost_rows(snap), now, cooldowns(now)), now))
    return "\n".join(out)


HOST_STYLE = """<style>
#tab-host{--h1:#257de0;--h2:#f47230}
@media (prefers-color-scheme:dark){#tab-host{--h1:#338ced;--h2:#e76624}}
#tab-host section.host .charts{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));gap:var(--s3)}
#tab-host figure{margin:0;padding:var(--s3);background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg);min-width:0}
#tab-host figcaption{font-size:13px;font-weight:600}#tab-host figcaption span{font-weight:400;color:var(--quiet)}
#tab-host svg.chart{display:block;width:100%;height:auto;font-family:inherit}
#tab-host svg.chart text{fill:var(--quiet);font-size:11px;font-variant-numeric:tabular-nums}
#tab-host line.grid{stroke:var(--line);stroke-width:1}
#tab-host polyline{fill:none;stroke-width:2;stroke-linejoin:round}#tab-host g.series circle{stroke:none}
#tab-host g.s1{stroke:var(--h1);fill:var(--h1)}#tab-host g.s2{stroke:var(--h2);fill:var(--h2)}
#tab-host line.limit{stroke:var(--quiet);stroke-width:1.5;stroke-dasharray:5 4}
#tab-host line.cross{stroke:var(--quiet);stroke-width:1;visibility:hidden}
#tab-host .key{display:flex;flex-wrap:wrap;gap:2px var(--s3);min-height:20px;font-size:12px;color:var(--quiet);font-variant-numeric:tabular-nums}
#tab-host .key i{display:inline-block;width:14px;border-top:2px solid var(--h1);vertical-align:4px;margin-right:5px}
#tab-host .key i.s2{border-color:var(--h2)}#tab-host .key i.limit{border-top:2px dashed var(--quiet)}
#tab-host .readout{min-height:18px;font-size:12px;font-variant-numeric:tabular-nums}
#tab-host dl.newest{display:flex;flex-wrap:wrap;gap:var(--s2) var(--s5);margin:0 0 var(--s3);padding:var(--s3) var(--s4);background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg)}
#tab-host dl.newest dt{font-size:12px;color:var(--quiet)}#tab-host dl.newest dd{margin:0;font-variant-numeric:tabular-nums}
</style>"""
HOST_W, HOST_H = 380, 170
HOST_LEFT, HOST_RIGHT, HOST_HEAD, HOST_FOOT = 34, 8, 10, 20     # px around the plot: the scale left, the times below
HOST_TICKS = {"24h": (6, (0, 2, 4, 6), "%H:%M"), "7d": (7, (1, 2, 3, 4, 5, 6), "%m-%d")}    # window: parts, marks shown, format

HOST_SCRIPT = """<script>
document.querySelectorAll('#tab-host svg.chart').forEach(function (svg) {
  var out = svg.parentNode.querySelector('.readout'), cross = svg.querySelector('line.cross');
  var n = +svg.dataset.count, start = +svg.dataset.start, step = +svg.dataset.step, unit = svg.dataset.unit;
  var left = +svg.dataset.left, wide = +svg.dataset.wide;
  var series = [].map.call(svg.querySelectorAll('g.series'), function (g) {
    return {name: g.dataset.name, values: g.dataset.values.split(',')};
  });
  svg.addEventListener('pointermove', function (ev) {
    var box = svg.getBoundingClientRect(), x = (ev.clientX - box.left) * svg.viewBox.baseVal.width / box.width;
    var k = Math.max(0, Math.min(n - 1, Math.floor((x - left) / wide * n)));
    var at = left + wide * (k + 0.5) / n;
    cross.setAttribute('x1', at); cross.setAttribute('x2', at); cross.style.visibility = 'visible';
    var when = new Date((start + k * step) * 1000), two = function (v) { return (v < 10 ? '0' : '') + v; };
    out.textContent = two(when.getMonth() + 1) + '-' + two(when.getDate()) + ' ' + two(when.getHours()) + ':' +
      two(when.getMinutes()) + ' · ' + series.map(function (s) {
        return s.name + ' ' + (s.values[k] === '' ? '沒有紀錄' : (+s.values[k]).toFixed(1) + ' ' + unit);
      }).join(' · ');
  });
  svg.addEventListener('pointerleave', function () { cross.style.visibility = 'hidden'; out.textContent = ''; });
});
</script>"""


def host_chart(chart, title, unit, fields, limit_field, window, samples, newest, now, count, width):
    series = [(f, [None if v is None else round(v, 2) for v in host_buckets(samples, f, now, count, width)])
              for f in fields]
    limit = host_value(newest, limit_field) if limit_field else None
    known = [v for _, vals in series for v in vals if v is not None]
    top = HOST_TOPS.get(chart) or host_top(max(known + [limit or 0]))
    wide, high = HOST_W - HOST_LEFT - HOST_RIGHT, HOST_H - HOST_HEAD - HOST_FOOT
    x = lambda i: HOST_LEFT + wide * (i + 0.5) / count  # noqa: E731
    y = lambda v: HOST_HEAD + high * (1 - v / top)  # noqa: E731
    start = now - count * width
    parts = []
    for v in (0, top / 2.0, top):
        parts.append('<line class="grid" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/><text x="%d" y="%.1f" text-anchor="end">%s</text>'
                     % (HOST_LEFT, HOST_LEFT + wide, y(v), y(v), HOST_LEFT - 5, y(v) + 4, e(host_number(v))))
    marks, at_marks, form = HOST_TICKS[window]
    for k in at_marks:
        at = start + count * width * k / float(marks)
        parts.append('<text x="%.1f" y="%d" text-anchor="%s">%s</text>' % (
            HOST_LEFT + wide * k / float(marks), HOST_H - 5, "start" if k == 0 else ("end" if k == marks else "middle"),
            e(time.strftime(form, time.localtime(at)))))
    if limit is not None:
        parts.append('<line class="limit" data-value="%s" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>'
                     % (e("%.2f" % limit), HOST_LEFT, HOST_LEFT + wide, y(limit), y(limit)))
    for n, (field, vals) in enumerate(series):
        shapes = []
        for first, run in host_runs(vals):
            points = " ".join("%.1f,%.1f" % (x(first + j), y(v)) for j, v in enumerate(run))
            shapes.append('<polyline points="%s"/>' % points)
            if len(run) == 1:
                shapes.append('<circle cx="%.1f" cy="%.1f" r="1.5"/>' % (x(first), y(run[0])))
        data = ",".join("" if v is None else "%.2f" % v for v in vals)
        parts.append('<g class="series s%d" data-series="%s" data-name="%s" data-values="%s">%s</g>'
                     % (n + 1, e(field), e(HOST_NAMES[field]), e(data), "".join(shapes)))
    parts.append('<line class="cross" x1="0" x2="0" y1="%d" y2="%d"/>' % (HOST_HEAD, HOST_HEAD + high))
    key = ['<span><i class="s%d"></i>%s</span>' % (n + 1, e(HOST_NAMES[f])) for n, f in enumerate(fields)] \
        if len(fields) > 1 else []
    if limit is not None:
        key.append('<span><i class="limit"></i>%s %s</span>' % (e(HOST_NAMES[limit_field]), e(host_number(limit))))
    if not known:
        key.append("<span>這段時間沒有紀錄</span>")
    return ('<figure><figcaption>%s <span>(%s)</span></figcaption><div class="key">%s</div>'
            '<svg class="chart" data-window="%s" data-chart="%s" data-unit="%s" data-count="%d" data-start="%d" '
            'data-step="%d" data-left="%d" data-wide="%d" viewBox="0 0 %d %d" role="img" aria-label="%s">%s</svg>'
            '<div class="readout"></div></figure>'
            % (e(title), e(unit), "".join(key), e(window), e(chart), e(unit), count, start, width, HOST_LEFT, wide,
               HOST_W, HOST_H, e("%s(%s)" % (title, unit)), "".join(parts)))


def host_newest(sample, now):
    """The newest sample in words: each value with its unit."""
    def value(field, unit):
        v = host_value(sample, field)
        return UNKNOWN if v is None else "%s %s" % (host_number(v), unit)
    at = pool_seconds(sample.get("at"))
    pairs = (("最新一筆", live_clock(at) if at is not None else UNKNOWN),
             ("CPU 用量", value("cpu_percent", "%")),
             ("系統負載,1 分鐘 / 5 分鐘平均", "%s / %s 個程序" % tuple(
                 host_number(host_value(sample, f)) for f in ("load1", "load5"))),
             ("CPU 核心數", value("cpus", "核")),
             ("可用記憶體", value("mem_available", "GiB")),
             ("磁碟剩餘", value("disk_free", "GiB")),
             ("在跑的 agent", value("agents", "個")),
             ("測試名額,用掉 / 上限", "%s / %s 個" % tuple(
                 host_number(host_value(sample, f)) for f in ("slots_used", "slots"))))
    return ('<dl class="newest">%s</dl>'
            % "".join('<div><dt>%s</dt><dd class="n">%s</dd></div>' % (e(k), e(v)) for k, v in pairs))


def render_host(name, samples, now):
    out = ['<section class="host" data-host="%s"><h2>%s</h2>' % (e(name), e(name))]
    if samples:
        out.append(host_newest(max(samples, key=lambda s: s[0])[1], now))
    recent = [s for s in samples if now - 7 * 86400 <= s[0] < now]
    if not recent:
        out.append("<p class='quiet'>近 7 天沒有紀錄</p></section>")
        return "".join(out)
    newest = max(samples, key=lambda s: s[0])[1]
    for window, label, count, width in HOST_WINDOWS:
        out.append('<h3>%s</h3><div class="charts">' % e(label))
        for chart, title, unit, fields, limit_field in HOST_CHARTS:
            out.append(host_chart(chart, title, unit, fields, limit_field, window, recent, newest, now,
                                  count, width))
        out.append("</div>")
    out.append("</section>")
    return "".join(out)


def render_host_tab(cfg, snap, query, now):
    files = host_files(cfg)
    out = [HOST_STYLE]
    if not files:
        out.append("<section><h2>主機</h2><p class='quiet'>還沒有主機紀錄。controller 執行時每 "
                   "<code>devloop.host_sample_seconds</code> 秒寫一行到 <code>&lt;worktrees&gt;/runs/host/</code>。"
                   "</p></section>")
        return "\n".join(out)
    for name in sorted(files):
        out.append(render_host(name, host_samples(files[name]), now))
    out.append(HOST_SCRIPT)
    return "\n".join(out)


def render_jobs(cfg):
    folder = jobs_dir(cfg)
    names = job_names(cfg)[:10]
    out = ["<section><h2>網頁送出的(最近 10 件)</h2>"]
    if not names:
        out.append(empty_state("還沒有。", "從這個看板送出的需求和按鈕,最近 10 件的結果會在這裡。"))
    for name in names:
        meta, rc, tail = job_state(os.path.join(folder, name))
        status = {None: "處理中", "0": "完成", "3": "要你決定(看收件匣)",
                  JOB_DIED: "中斷(程序已不在)"}.get(rc, "失敗(rc %s)" % rc)
        who = " · %s" % e(meta["by"]) if meta.get("by") else ""
        out.append("<div class='page'><div class='ph'>%s · %s%s · %s</div><pre>%s</pre></div>" % (
            e(meta.get("at")), e(meta.get("what")), who, e(status), e(tail[:300])))
    out.append("</section>")
    return "\n".join(out)


# ---------------------------------------------------------------- page shell: tokens, icons, base style
#
# One design system for every tab (a data-dense, Swiss-style operations console): semantic colour
# tokens on :root for light and dark, a system font stack (the board is local: no web fonts, no CDN,
# no framework), tabular numbers, icons as inline SVG (CSS masks built from the shapes below, or
# <symbol>s inside the DAG), visible focus rings and motion that honours prefers-reduced-motion.

def _shape_svg(body, color):
    return ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='%s' "
            "stroke-width='1.75' stroke-linecap='round' stroke-linejoin='round'>%s</svg>" % (color, body.replace("C", color)))


def _mask(body):
    """A CSS url() of the shape in black, for mask-image (the element's background gives its colour)."""
    return 'url("data:image/svg+xml,%s")' % quote(_shape_svg(body, "black"), safe="")


# Status glyphs: every state has its own shape as well as its colour and its text (never colour alone).
# Only circle / line / polyline / polygon / rect: no <path>, so DAG readers that walk paths see edges only.
STATE_GLYPHS = {
    "ready": "<circle cx='8' cy='8' r='5'/>",
    "running": "<polygon points='5,3.5 12.5,8 5,12.5' fill='C'/>",
    "merged": "<polygon points='8,2.5 13.5,8 8,13.5 2.5,8' fill='C'/>",
    "landed": "<polyline points='3,8.5 6.5,12 13,4.5' stroke-width='2.4'/>",
    "stuck": "<line x1='4' y1='4' x2='12' y2='12' stroke-width='2.4'/><line x1='12' y1='4' x2='4' y2='12' stroke-width='2.4'/>",
    "cancelled": "<circle cx='8' cy='8' r='5.5'/><line x1='4.2' y1='11.8' x2='11.8' y2='4.2'/>",
    "wait": "<circle cx='8' cy='8' r='5.75'/><polyline points='8,4.75 8,8 10.5,9.5'/>",
}
TAB_ICONS = {
    "decide": "<circle cx='8' cy='8' r='6.25'/><line x1='8' y1='4.75' x2='8' y2='8.75'/><circle cx='8' cy='11.25' r='.6' fill='C'/>",
    "live": "<polyline points='1.5,8.5 4.5,8.5 6.5,3.5 9.5,12.5 11.5,8.5 14.5,8.5'/>",
    "tickets": "<rect x='2' y='3' width='12' height='10' rx='1.5'/><line x1='5' y1='6.5' x2='11' y2='6.5'/><line x1='5' y1='9.5' x2='9' y2='9.5'/>",
    "dag": "<circle cx='8' cy='3.5' r='1.75'/><circle cx='4' cy='12.5' r='1.75'/><circle cx='12' cy='12.5' r='1.75'/>"
           "<polyline points='4,10.75 4,9 8,6.5 12,9 12,10.75'/><line x1='8' y1='5.25' x2='8' y2='6.5'/>",
    "tokens": "<line x1='3' y1='13' x2='3' y2='8'/><line x1='8' y1='13' x2='8' y2='3'/><line x1='13' y1='13' x2='13' y2='6'/>",
    "host": "<rect x='2' y='2.5' width='12' height='4.5' rx='1'/><rect x='2' y='9' width='12' height='4.5' rx='1'/>"
            "<circle cx='4.75' cy='4.75' r='.5' fill='C'/><circle cx='4.75' cy='11.25' r='.5' fill='C'/>",
    "logo": "<circle cx='4' cy='4' r='2'/><circle cx='12' cy='4' r='2'/><circle cx='8' cy='12.5' r='2'/>"
            "<line x1='5.2' y1='5.6' x2='7' y2='10.8'/><line x1='10.8' y1='5.6' x2='9' y2='10.8'/>",
    "clock": STATE_GLYPHS["wait"],
    "empty": "<rect x='2.5' y='3' width='11' height='10' rx='2'/><polyline points='2.5,9 5.5,9 6.5,10.5 9.5,10.5 10.5,9 13.5,9'/>",
    "link": "<polyline points='6,3.5 10.5,8 6,12.5'/>",
}

TOKENS = """
:root{color-scheme:light dark;
--bg:#f4f6f8;--card:#ffffff;--sunken:#eef1f4;--ink:#0f172a;--quiet:#475569;--line:#dde3ea;--line-strong:#7d8794;
--accent:#1d4ed8;--accent-ink:#ffffff;--accent-soft:#e8efff;--focus:#2563eb;
--bad:#b91c1c;--bad-soft:#fdecec;--warn:#a3530a;--warn-soft:#fdf3e4;--ok:#137333;--ok-soft:#e7f5ec;
--st-ready:#475569;--st-running:#1d4ed8;--st-merged:#137333;--st-landed:#14532d;--st-stuck:#b91c1c;--st-cancelled:#5b6676;--st-wait:#a3530a;
--shadow:0 1px 2px rgba(15,23,42,.06),0 1px 1px rgba(15,23,42,.04);
--r-sm:6px;--r-md:8px;--r-lg:10px;--s1:4px;--s2:8px;--s3:12px;--s4:16px;--s5:24px;--s6:32px;
--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;--dur:180ms;--ease:cubic-bezier(.2,0,0,1)}
@media (prefers-color-scheme:dark){:root{
--bg:#0d1117;--card:#161b22;--sunken:#0b0f14;--ink:#e6edf3;--quiet:#9da7b3;--line:#2a323c;--line-strong:#6b7685;
--accent:#6ea8fe;--accent-ink:#0d1117;--accent-soft:#14233d;--focus:#6ea8fe;
--bad:#ff7b72;--bad-soft:#3a1d1d;--warn:#e3b341;--warn-soft:#33280f;--ok:#56d364;--ok-soft:#12301b;
--st-ready:#9da7b3;--st-running:#6ea8fe;--st-merged:#56d364;--st-landed:#3fb950;--st-stuck:#ff7b72;--st-cancelled:#8b949e;--st-wait:#e3b341;
--shadow:0 1px 2px rgba(0,0,0,.4)}}
"""


def _glyph_rules():
    """:root holds one mask per state glyph (--g-<state>); classes and rows pick theirs from it."""
    out = [":root{%s}" % ";".join("--g-%s:%s" % (state, _mask(body)) for state, body in STATE_GLYPHS.items())]
    for state in STATE_GLYPHS:
        out.append(".g-%s{--glyph:var(--g-%s)}" % (state, state))
        if state != "wait":
            out.append("tr.s-%s{--sc:var(--st-%s)}tr.s-%s td:nth-child(2)::before{--glyph:var(--g-%s)}"
                       % (state, state, state, state))
    out.append(":root{%s}" % ";".join("--i-%s:%s" % (name, _mask(body)) for name, body in TAB_ICONS.items()))
    for name in TAB_ICONS:
        out.append(".i-%s{--icon:var(--i-%s)}" % (name, name))
    for name, _, _ in TABS:
        out.append('nav.tabs a[href="?tab=%s"]::before{--icon:var(--i-%s)}' % (name, name))
    return "\n".join(out)


BASE_STYLE = TOKENS + """
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 system-ui,-apple-system,"Segoe UI","PingFang TC","Noto Sans TC","Microsoft JhengHei",Roboto,sans-serif}
a{color:var(--accent);text-underline-offset:2px;text-decoration-thickness:1px}a:hover{text-decoration-thickness:2px}
:focus-visible{outline:2px solid var(--focus);outline-offset:2px;border-radius:4px}
.skip{position:absolute;left:-999px;top:8px;background:var(--card);padding:8px 12px;border-radius:var(--r-sm);z-index:20}.skip:focus{left:8px}
main{max-width:1280px;margin:0 auto;padding:var(--s5) var(--s4) 64px;display:grid;gap:var(--s5);min-width:0}
main>*{min-width:0}
header.top{display:flex;flex-wrap:wrap;align-items:center;gap:var(--s2) var(--s4)}
header.top .brand{display:flex;align-items:center;gap:10px;min-width:0}
header.top .brand i{flex:none;width:28px;height:28px;border-radius:var(--r-md);background:var(--accent-soft);display:grid;place-items:center}
header.top .brand i::before{content:"";width:18px;height:18px;background:var(--accent);-webkit-mask:var(--icon) center/contain no-repeat;mask:var(--icon) center/contain no-repeat}
h1{font-size:20px;line-height:1.3;margin:0;font-weight:650;letter-spacing:-.01em;overflow-wrap:anywhere}
header.top .meta{flex:1 1 280px;color:var(--quiet);font-size:12.5px;font-variant-numeric:tabular-nums}
a.waitbadge{display:inline-flex;align-items:center;gap:6px;min-height:32px;padding:4px 12px 4px 10px;border-radius:999px;background:var(--warn-soft);color:var(--warn);border:1px solid var(--warn);font-weight:650;text-decoration:none;font-variant-numeric:tabular-nums}
a.waitbadge::before{content:"";width:16px;height:16px;background:currentColor;-webkit-mask:var(--icon) center/contain no-repeat;mask:var(--icon) center/contain no-repeat}
h2{font-size:15px;line-height:1.35;margin:0 0 var(--s3);font-weight:650}h3{font-size:13.5px;margin:var(--s4) 0 var(--s2);font-weight:650}
.quiet{color:var(--quiet)}
a.refresh{float:right;display:inline-flex;align-items:center;min-height:32px;padding:0 4px;font-size:13px}
section>h2:first-child,section>a.refresh+h2{display:flex;align-items:center;gap:8px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:var(--s3)}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg);padding:var(--s3) var(--s4);box-shadow:var(--shadow);min-width:0}
.k{color:var(--quiet);font-size:12.5px;line-height:1.4}.v{font-size:24px;line-height:1.25;font-weight:700;font-variant-numeric:tabular-nums;margin:6px 0 2px;letter-spacing:-.01em;overflow-wrap:anywhere}.n{color:var(--quiet);font-size:12px}
section:has(>.cards)>h2{font-size:13px;color:var(--quiet);font-weight:600;margin-bottom:var(--s2)}
p.why{margin:0}
#phase,#groups-parallel{justify-self:start;display:inline-flex;align-items:center;gap:6px;margin:0;padding:2px 10px;border-radius:999px;background:var(--card);border:1px solid var(--line);color:var(--quiet);font-size:12.5px}
#release-paused{margin:0;padding:10px 14px;border-radius:var(--r-md);background:var(--warn-soft);border:1px solid var(--warn);color:var(--ink)}
.navbar{position:sticky;top:0;z-index:10;margin:0 calc(-1 * var(--s4));padding:0 var(--s4);background:var(--bg);border-bottom:1px solid var(--line)}
@supports (backdrop-filter:blur(4px)){.navbar{background:color-mix(in srgb,var(--bg) 88%,transparent);backdrop-filter:blur(8px)}}
nav.tabs{display:flex;gap:2px;overflow-x:auto;overflow-y:hidden;scrollbar-width:thin;-webkit-overflow-scrolling:touch}
nav.tabs a{flex:none;display:inline-flex;align-items:center;gap:7px;min-height:44px;padding:0 14px;color:var(--quiet);text-decoration:none;border-bottom:2px solid transparent;margin-bottom:-1px;font-weight:500;white-space:nowrap;font-variant-numeric:tabular-nums;transition:color var(--dur) var(--ease),border-color var(--dur) var(--ease),background-color var(--dur) var(--ease)}
nav.tabs a::before{content:"";width:16px;height:16px;flex:none;background:currentColor;-webkit-mask:var(--icon) center/contain no-repeat;mask:var(--icon) center/contain no-repeat}
nav.tabs a:hover{color:var(--ink);background:var(--sunken)}
nav.tabs a[aria-current=page]{color:var(--ink);font-weight:650;border-bottom-color:var(--accent)}
nav.tabs a.has-wait{color:var(--warn);font-weight:650}nav.tabs a.has-wait[aria-current=page]{border-bottom-color:var(--warn)}
.tab{display:grid;gap:var(--s6);min-width:0}.tab>*{min-width:0}
.scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg);box-shadow:var(--shadow);max-width:100%}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:8px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:baseline}
tr:last-child>td{border-bottom:0}
th{color:var(--quiet);font-weight:600;font-size:12px;background:var(--sunken);white-space:nowrap}
.scroll tr:hover>td{background:var(--sunken)}
td.num,td.n,dd.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
caption{text-align:left;padding:8px 12px;color:var(--quiet);font-size:12px}
tr[class^="s-"] td:nth-child(2){white-space:nowrap;color:var(--sc,var(--ink));font-weight:600}
tr[class^="s-"] td:nth-child(2)::before{content:"";display:inline-block;vertical-align:-2px;width:12px;height:12px;margin-right:6px;background:var(--sc);-webkit-mask:var(--glyph) center/contain no-repeat;mask:var(--glyph) center/contain no-repeat}
tr[class^="s-"] td:first-child,#tab-tickets td:first-child{font-family:var(--mono);font-size:12.5px;white-space:nowrap}
.page{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--warn);border-radius:var(--r-md);padding:10px 14px;margin-bottom:10px;box-shadow:var(--shadow)}
.page.k-landed,.page.k-created{border-left-color:var(--ok)}.page.k-env{border-left-color:var(--bad)}
.ph{color:var(--quiet);font-size:12px;font-variant-numeric:tabular-nums}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0 0;font:12.5px/1.5 var(--mono)}code{font-family:var(--mono);font-size:.92em;overflow-wrap:anywhere}
form.ask{display:grid;gap:var(--s2);margin-top:var(--s2)}form.ask>div{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
textarea,select,input[type=search],input[type=text]{font:inherit;color:var(--ink);background:var(--card);border:1px solid var(--line-strong);border-radius:var(--r-sm);padding:7px 10px;transition:border-color var(--dur) var(--ease)}
textarea{width:100%;line-height:1.5;resize:vertical;min-height:64px}
textarea:hover,select:hover,input:hover{border-color:var(--ink)}
input[type=checkbox]{width:16px;height:16px;accent-color:var(--accent)}
button{font:inherit;font-weight:600;min-height:36px;padding:6px 14px;border-radius:var(--r-sm);border:1px solid var(--line-strong);background:var(--card);color:var(--ink);cursor:pointer;transition:background-color var(--dur) var(--ease),border-color var(--dur) var(--ease),color var(--dur) var(--ease)}
button:hover{background:var(--sunken);border-color:var(--ink)}
button:active{background:var(--line)}
form.ask button,.option[data-recommended] button{background:var(--accent);border-color:var(--accent);color:var(--accent-ink)}
form.ask button:hover,.option[data-recommended] button:hover{background:color-mix(in srgb,var(--accent) 86%,var(--ink))}
button[value=cancel],button[value=group-cancel]{color:var(--bad);border-color:var(--bad)}
button[value=cancel]:hover,button[value=group-cancel]:hover{background:var(--bad-soft)}
button[value=ack]{border-color:transparent;color:var(--quiet)}button[value=ack]:hover{color:var(--ink);background:var(--sunken)}
.empty{display:grid;justify-items:center;gap:4px;text-align:center;padding:var(--s5) var(--s4);background:var(--card);border:1px dashed var(--line-strong);border-radius:var(--r-lg)}
.empty::before{content:"";width:28px;height:28px;background:var(--quiet);-webkit-mask:var(--icon) center/contain no-repeat;mask:var(--icon) center/contain no-repeat}
.empty p{margin:0}.empty p.quiet{color:var(--ink);font-weight:600}.empty .hint{color:var(--quiet);font-size:13px;max-width:52ch}
section.detail dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 16px;background:var(--card);border:1px solid var(--line);border-radius:var(--r-lg);padding:var(--s3) var(--s4);margin:0}
@media (max-width:640px){
main{padding:var(--s4) 12px 48px;gap:var(--s4)}
.navbar{margin:0 -12px;padding:0 12px}
h1{font-size:17px}header.top .meta{font-size:12px}
.cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--s2)}.card{padding:10px 12px}.v{font-size:18px}
.cards .card:last-child:nth-child(odd){grid-column:1/-1}
button,a.waitbadge{min-height:44px}textarea,select,input[type=search]{min-height:44px;font-size:16px}
nav.tabs a{padding:0 11px}
th,td{padding:7px 10px}
section.detail dl{grid-template-columns:minmax(0,1fr)}section.detail dt{margin-top:6px}
}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
""" + _glyph_rules()

PAGE_HEAD = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>%(doc_title)s</title><style>%(style)s</style></head><body><a class="skip" href="#content">跳到內容</a><main id="content">
<header class="top"><div class="brand"><i class="i-logo" aria-hidden="true"></i><h1>%(title)s</h1></div>%(badge)s<div class="meta quiet">%(now)s · 沒在打字時每 30 秒更新 · 只讀票庫,輸入交給開題者</div></header>"""

PAGE_SCRIPT = """<script>
(function () {
  var store = null;
  try { store = window.localStorage; } catch (e) { store = null; }
  function get(k) { try { return store ? store.getItem(k) : null; } catch (e) { return null; } }
  function set(k, v) { try { if (store) { v ? store.setItem(k, v) : store.removeItem(k); } } catch (e) {} }
  var sent = new URLSearchParams(location.search).get('sent');
  if (sent) { set('devloop-draft-' + sent, ''); }
  var boxes = document.querySelectorAll('textarea[data-draft]');
  boxes.forEach(function (box) {
    var k = 'devloop-draft-' + box.getAttribute('data-draft');
    var v = get(k); if (v && box.value === box.defaultValue) { box.value = v; }
    box.addEventListener('input', function () { set(k, box.value); });
  });
  var filters = document.querySelector('form.filters');
  var search = filters ? filters.querySelector('input[name=q]') : null;
  if (filters) {
    filters.querySelectorAll('select, input[type=checkbox]').forEach(function (c) {
      c.addEventListener('change', function () { filters.submit(); });
    });
  }
  if (search) {
    var pending = null;
    search.addEventListener('input', function () {
      if (pending) { clearTimeout(pending); }
      pending = setTimeout(function () { filters.submit(); }, 500);
    });
  }
  setInterval(function () {
    var busy = search !== null && search === document.activeElement;
    if (document.activeElement && document.activeElement.tagName === 'TEXTAREA') { busy = true; }
    boxes.forEach(function (b) { if (b === document.activeElement || b.value !== b.defaultValue) { busy = true; } });
    if (!busy) { location.reload(); }
  }, 30000);
})();
</script>"""
