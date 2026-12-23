#!/usr/bin/env python3
"""Writes the README's flow figure (light and dark) next to this file. Standard library only.

    python3 docs/assets/make_flow.py

The result charts come from make_charts.py.
"""

import os
from html import escape

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans','PingFang TC','Noto Sans TC',sans-serif"
MODES = {
    "light": dict(bg="#ffffff", card="#f6f8fa", line="#d1d9e0", ink="#191919", soft="#59636e",
                  blue="#257de0", orange="#f47230", green="#008a17", mute="#b6d5f8"),
    "dark": dict(bg="#0d1117", card="#161b22", line="#3d444d", ink="#efefef", soft="#9ca3ab",
                 blue="#338ced", orange="#e76624", green="#0aac23", mute="#1757ac"),
}

FLOW_TEXT = {
    "en": dict(ask=("You", "say what you want"), ticket=("Ticket", "goal + acceptance"),
               worker=("Worker agent", "writes the code"), verifier=("Verifier agent", "writes the tests from the ticket"),
               blind="never shown to the verifier", red="must fail on the old code",
               gate=("Merge gate", "runs both sets of tests"), suite=("Full test suite", "every test you have"),
               fixer=("Fixer agent", "may not weaken a test"), bad="red", good="green",
               main=("main", "moves only on green")),
    "zh": dict(ask=("你", "說你要什麼"), ticket=("票", "目標＋驗收條件"),
               worker=("Worker", "寫程式"), verifier=("驗證者", "只看票寫測試"),
               blind="驗證者看不到這份程式", red="測試要先在舊程式上失敗",
               gate=("合併關卡", "兩邊的測試都要過"), suite=("全套測試", "你所有的測試"),
               fixer=("Fixer", "修程式，不准放寬測試"), bad="紅燈", good="綠燈",
               main=("main", "全綠才前進")),
}


def text(x, y, s, size, fill, weight=400, anchor="start"):
    return ('<text x="%g" y="%g" font-size="%g" fill="%s" font-weight="%d" text-anchor="%s">%s</text>'
            % (x, y, size, fill, weight, anchor, escape(s)))


def svg(w, h, label, body, c):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" '
            'aria-label="%s" font-family="%s"><rect width="%d" height="%d" rx="12" fill="%s"/>%s</svg>\n'
            % (w, h, w, h, escape(label, quote=True), FONT, w, h, c["bg"], "".join(body)))


def flow(lang, c):
    t, out = FLOW_TEXT[lang], []

    def box(x, y, w, key, edge=None):
        out.append('<rect x="%g" y="%g" width="%g" height="64" rx="10" fill="%s" stroke="%s" stroke-width="%g"/>'
                   % (x, y, w, c["card"], edge or c["line"], 2 if edge else 1))
        out.append(text(x + w / 2, y + 28, t[key][0], 16.5, c["ink"], 600, "middle"))
        out.append(text(x + w / 2, y + 48, t[key][1], 13.5, c["soft"], anchor="middle"))

    def arrow(d):
        out.append('<path d="%s" fill="none" stroke="%s" stroke-width="1.5" marker-end="url(#a)"/>' % (d, c["soft"]))
    out.append('<defs><marker id="a" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">'
               '<path d="M0 0L8 4L0 8z" fill="%s"/></marker></defs>' % c["soft"])
    box(20, 98, 130, "ask")
    box(180, 98, 140, "ticket")
    box(362, 30, 216, "worker", c["blue"])
    box(362, 166, 216, "verifier", c["orange"])
    box(612, 98, 150, "gate")
    box(790, 98, 190, "suite")
    box(1024, 98, 140, "main", c["green"])
    box(790, 206, 190, "fixer", c["orange"])
    out.append(text(850, 188, t["bad"], 13.5, c["ink"], 600, "end") + text(1001, 121, t["good"], 13.5, c["ink"], 600, "middle"))
    out.append('<line x1="362" x2="578" y1="130" y2="130" stroke="%s" stroke-width="1"/>' % c["line"])
    width = 200 if lang == "en" else 160
    out.append('<rect x="%g" y="118" width="%g" height="24" fill="%s"/>' % (470 - width / 2, width, c["bg"]))
    out.append(text(470, 134, t["blind"], 13.5, c["ink"], anchor="middle"))
    out.append(text(470, 250, t["red"], 13.5, c["ink"], anchor="middle"))
    for d in ("M150 130H178", "M320 130H341V62H360", "M320 130H341V198H360", "M578 62H595V120H610", "M578 198H595V140H610",
              "M762 130H788", "M980 130H1022", "M860 162V204", "M910 206V164"):
        arrow(d)
    label = " → ".join("%s: %s" % t[k] for k in ("ask", "ticket", "worker", "verifier", "gate", "suite", "fixer", "main"))
    return svg(1184, 286, label, out, c)


for mode, colors in MODES.items():
    for lang in ("en", "zh"):
        for name, draw in (("flow", flow),):
            with open(os.path.join(HERE, "%s-%s-%s.svg" % (name, lang, mode)), "w", encoding="utf-8") as fh:
                fh.write(draw(lang, colors))
