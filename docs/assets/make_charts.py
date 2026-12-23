#!/usr/bin/env python3
"""Write the README's result charts (EN/ZH, light/dark). The numbers are explained in docs/BENCHMARKS.md.

Python 3.8+ standard library only. Reads CSVs from ./data/ next to this script
and writes NAME-{en,zh}-{light,dark}.svg next to this script.

Usage:
    python3 docs/assets/make_charts.py
"""

import csv
import os
from html import escape

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")

W = 840
PAD = 28
FONT = (
    "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',"
    "'PingFang TC','Noto Sans TC',sans-serif"
)

THEMES = {
    "light": {
        "bg": "#ffffff",
        "card": "#f6f8fa",
        "border": "#d1d9e0",
        "grid": "#eaeef2",
        "ink": "#1f2328",
        "soft": "#59636e",
        "blue": "#257de0",
        "blue_bar": "#5498e6",
        "blue_bg_bar": "#c5dcf8",
        "green": "#1a7f37",
        "green_fill_op": "0.10",
        "orange": "#d95b16",
        "band": "#eef6ff",
        "hm0": "#ebedf0",
        "hm0_stroke": "none",
        "hm1": "#9be9a8",
        "hm2": "#40c463",
        "hm3": "#30a14e",
        "hm4": "#216e39",
        "hm_out_stroke": "#d8dee4",
    },
    "dark": {
        "bg": "#0d1117",
        "card": "#161b22",
        "border": "#30363d",
        "grid": "#21262d",
        "ink": "#e6edf3",
        "soft": "#8b949e",
        "blue": "#58a6ff",
        "blue_bar": "#388bfd",
        "blue_bg_bar": "#264b75",
        "green": "#3fb950",
        "green_fill_op": "0.13",
        "orange": "#f0883e",
        "band": "#152336",
        "hm0": "#262c36",
        "hm0_stroke": "#21262d",
        "hm1": "#0e4429",
        "hm2": "#006d32",
        "hm3": "#26a641",
        "hm4": "#39d353",
        "hm_out_stroke": "#30363d",
    },
}

FOOTER_LEFT = {
    "en": "One developer, a limited token quota, one M4 Mac mini",
    "zh": "個人有限的 token 額度，一台 M4 Mac mini",
}
FOOTER_RIGHT = {
    "en": "53 days (54 calendar dates) · one production web + Android app",
    "zh": "53 天（橫跨 54 個日期）· 一個上線中的網頁 + Android App",
}


# ---------------------------------------------------------------------------
# SVG Primitives
# ---------------------------------------------------------------------------

def el_text(x, y, s, size, fill, weight=400, anchor="start"):
    assert size >= 12, f"Font size {size} < 12 for {s!r}"
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size:g}" fill="{fill}" '
        f'font-weight="{weight}" text-anchor="{anchor}">{escape(str(s))}</text>'
    )


def el_rect(x, y, w, h, fill, rx=0, stroke=None, sw=1, opacity=None, dash=None):
    parts = [
        f'x="{x:.1f}"',
        f'y="{y:.1f}"',
        f'width="{w:.1f}"',
        f'height="{h:.1f}"',
    ]
    if rx:
        parts.append(f'rx="{rx:g}"')
    parts.append(f'fill="{fill}"')
    if stroke and stroke != "none":
        parts.append(f'stroke="{stroke}" stroke-width="{sw:g}"')
    if dash:
        parts.append(f'stroke-dasharray="{dash}"')
    if opacity is not None:
        parts.append(f'opacity="{opacity}"')
    return f'<rect {" ".join(parts)}/>'


def el_line(x1, y1, x2, y2, stroke, sw=1, dash=None, cap=None, opacity=None):
    parts = [
        f'x1="{x1:.1f}"',
        f'y1="{y1:.1f}"',
        f'x2="{x2:.1f}"',
        f'y2="{y2:.1f}"',
        f'stroke="{stroke}"',
        f'stroke-width="{sw:g}"',
    ]
    if dash:
        parts.append(f'stroke-dasharray="{dash}"')
    if cap:
        parts.append(f'stroke-linecap="{cap}"')
    if opacity is not None:
        parts.append(f'opacity="{opacity}"')
    return f'<line {" ".join(parts)}/>'


def el_circle(cx, cy, r, fill, stroke=None, sw=1):
    parts = [f'cx="{cx:.1f}"', f'cy="{cy:.1f}"', f'r="{r:g}"', f'fill="{fill}"']
    if stroke:
        parts.append(f'stroke="{stroke}" stroke-width="{sw:g}"')
    return f'<circle {" ".join(parts)}/>'


def el_polyline(points, stroke, sw=2.4, opacity=None):
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    op = f' opacity="{opacity}"' if opacity is not None else ""
    return (
        f'<polyline points="{pts}" fill="none" stroke="{stroke}" '
        f'stroke-width="{sw:g}" stroke-linejoin="round" stroke-linecap="round"{op}/>'
    )


def wrap_svg(h, aria_label, body, c):
    frame = el_rect(0.5, 0.5, W - 1, h - 1, fill=c["bg"], rx=12, stroke=c["border"], sw=1)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" '
        f'width="{W}" height="{h}" role="img" aria-label="{escape(aria_label, quote=True)}" '
        f'font-family="{FONT}">\n'
        f"  {frame}\n"
        + "\n".join(f"  {item}" for item in body)
        + "\n</svg>\n"
    )


def add_header(body, title, subtitle, c):
    body.append(el_text(PAD, 36, title, 18, c["ink"], weight=700))
    body.append(el_text(PAD, 57, subtitle, 12.5, c["soft"], weight=400))


def add_cards(body, y, cards, c):
    """Draw 3 equal-width summary cards cleanly across PAD..W-PAD."""
    gap = 12
    total_w = W - 2 * PAD
    n = len(cards)
    cw = (total_w - gap * (n - 1)) / n
    ch = 78
    for i, (metric, label, sub) in enumerate(cards):
        cx = PAD + i * (cw + gap)
        body.append(el_rect(cx, y, cw, ch, fill=c["card"], rx=8, stroke=c["border"], sw=1))
        body.append(el_text(cx + 15, y + 27, metric, 19, c["ink"], weight=700))
        body.append(el_text(cx + 15, y + 47, label, 12.5, c["ink"], weight=600))
        body.append(el_text(cx + 15, y + 64, sub, 12, c["soft"], weight=400))


def add_footer(body, h, lang, c):
    fy = h - 18
    body.append(el_text(PAD, fy, FOOTER_LEFT[lang], 12, c["soft"], weight=400, anchor="start"))
    body.append(el_text(W - PAD, fy, FOOTER_RIGHT[lang], 12, c["soft"], weight=400, anchor="end"))


# ---------------------------------------------------------------------------
# CSV Loaders
# ---------------------------------------------------------------------------

def load_csv(name):
    with open(os.path.join(DATA_DIR, name), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------------------
# Chart A: activity ("It keeps running" — 54d x 24h heatmap)
# ---------------------------------------------------------------------------

def build_activity(lang, theme, rows):
    c = THEMES[theme]
    h = 516
    body = []

    if lang == "en":
        title = "Agents run for hours on end — including overnight"
        subtitle = (
            "Each square is one hour, each column one day. "
            "Something was running 40.9% of the time (516.5 of 1,262 h)."
        )
        aria = "KeepDAG 54-day by 24-hour agent activity heatmap"
        leg_prefix = "Avg agents / hr:"
        leg_items = [("hm0", "idle"), ("hm1", "under 1, or tests only"), ("hm2", "1–2"), ("hm3", "2–3"), ("hm4", "3–6")]
        leg_out = "not measured"
        day_lbl = lambda d: f"Day {d}"
        cards = [
            ("18 runs", "over 8 continuous hours", "10 over 12 h · 3 over 24 h"),
            ("32.9 hours", "longest continuous run", "35 tickets landed on main"),
            ("10 h · 0 msgs", "overnight: 25 tickets landed", "no user message all night"),
        ]
    else:
        title = "Agent 能連續跑好幾個小時，半夜也在做"
        subtitle = (
            "一格是一小時，一直行是一天。"
            "整段期間有 40.9% 的時間在運作（1,262 小時中的 516.5 小時）。"
        )
        aria = "KeepDAG 54 天 × 24 小時 agent 運作熱力圖"
        leg_prefix = "每小時平均 agent 數："
        leg_items = [("hm0", "閒置"), ("hm1", "不到 1，或只跑測試"), ("hm2", "1–2"), ("hm3", "2–3"), ("hm4", "3–6")]
        leg_out = "未統計"
        day_lbl = lambda d: f"第 {d} 天"
        cards = [
            ("18 次", "連續運作超過 8 小時", "其中 10 次超過 12 小時、3 次超過 24 小時"),
            ("32.9 小時", "最長的一次連續運作", "期間 35 張票進 main"),
            ("10 小時 · 0 則訊息", "一個晚上，25 張票進 main", "整晚使用者沒傳任何訊息"),
        ]

    add_header(body, title, subtitle, c)

    # Legend row (y = 82)
    ly = 82
    body.append(el_text(PAD, ly, leg_prefix, 12, c["soft"], weight=500))
    lx = PAD + (108 if lang == "en" else 132)
    for key, lbl in leg_items:
        st = c["hm0_stroke"] if key == "hm0" else None
        body.append(el_rect(lx, ly - 10, 12, 12, fill=c[key], rx=2, stroke=st, sw=0.8))
        body.append(el_text(lx + 17, ly, lbl, 12, c["ink"], weight=400))
        # Estimate text width generously to avoid any overlap
        if lang == "en":
            step = 54 if key == "hm0" else (150 if key == "hm1" else 56)
        else:
            step = 56 if key == "hm0" else (142 if key == "hm1" else 56)
        lx += step

    # Right-aligned outside-window legend item
    out_w = 80 if lang == "en" else 52
    ox = W - PAD - out_w
    body.append(
        el_rect(ox - 17, ly - 10, 12, 12, fill="none", rx=2, stroke=c["hm_out_stroke"], sw=1, dash="2,1.5")
    )
    body.append(el_text(ox, ly, leg_out, 12, c["soft"], weight=400))

    # Heatmap grid: 54 columns x 24 rows
    x0 = 82.0
    y0 = 104.0
    pitch_x = 13.55
    cell_w = 11.2
    pitch_y = 10.0
    cell_h = 8.0

    for r in rows:
        day = int(r["day"])
        hr = int(r["hour"])
        in_win = int(r["in_window"])
        avg_a = float(r["avg_agents"])
        share = float(r["active_share"])

        cx = x0 + (day - 1) * pitch_x
        cy = y0 + hr * pitch_y

        if in_win == 0:
            body.append(
                el_rect(cx, cy, cell_w, cell_h, fill="none", rx=2, stroke=c["hm_out_stroke"], sw=0.7, opacity="0.65")
            )
            continue

        if avg_a == 0.0 and share == 0.0:
            fill = c["hm0"]
            st = c["hm0_stroke"]
            sw = 0.6
        elif avg_a <= 1.0:
            fill = c["hm1"]
            st = None
            sw = 0
        elif avg_a <= 2.0:
            fill = c["hm2"]
            st = None
            sw = 0
        elif avg_a <= 3.0:
            fill = c["hm3"]
            st = None
            sw = 0
        else:
            fill = c["hm4"]
            st = None
            sw = 0

        body.append(el_rect(cx, cy, cell_w, cell_h, fill=fill, rx=2, stroke=st, sw=sw))

    # Y-axis hour labels (00:00, 06:00, 12:00, 18:00, 23:00)
    for hr in (0, 6, 12, 18, 23):
        ty = y0 + hr * pitch_y + cell_h / 2 + 4
        body.append(el_text(x0 - 10, ty, f"{hr:02d}:00", 12, c["soft"], weight=400, anchor="end"))

    # X-axis day ticks (evenly spaced, zero crowding)
    tick_y = y0 + 24 * pitch_y + 18
    for d in (1, 14, 28, 42, 54):
        tx = x0 + (d - 1) * pitch_x + cell_w / 2
        anc = "start" if d == 1 else ("end" if d == 54 else "middle")
        tx_adj = x0 if d == 1 else (x0 + 53 * pitch_x + cell_w if d == 54 else tx)
        body.append(el_text(tx_adj, tick_y, day_lbl(d), 12, c["soft"], weight=400, anchor=anc))

    add_cards(body, 386, cards, c)
    add_footer(body, h, lang, c)
    return wrap_svg(h, aria, body, c)


# ---------------------------------------------------------------------------
# Chart B: unblocks ("It rarely needs you" — 54 daily bars + 14-day line)
# ---------------------------------------------------------------------------

def build_unblocks(lang, theme, rows):
    c = THEMES[theme]
    h = 502
    body = []

    # Compute trailing 14-day unblocks per 100 active hours from Day 8 (2026-11-07) to Day 54 (2026-12-23)
    days = [int(r["day"]) for r in rows]
    hours = [float(r["active_hours"]) for r in rows]
    landed = [int(r["landed"]) for r in rows]
    unblocks = [int(r["unblocks"]) for r in rows]
    total_landed = sum(landed)

    rate_points = []  # (day_index_0based, day_num, rate)
    for idx in range(7, len(rows)):  # idx=7 is Day 8 (2026-11-07)
        start = max(0, idx - 13)  # window up to 14 days
        u_sum = sum(unblocks[start : idx + 1])
        h_sum = sum(hours[start : idx + 1])
        rate = (u_sum / h_sum * 100.0) if h_sum > 0 else 0.0
        rate_points.append((idx, days[idx], rate))

    start_pt = rate_points[0]  # Day 8
    end_pt = rate_points[-1]  # Day 54
    # December peak (Day 32..54, i.e., idx >= 31 -> 2026-12-01 onward)
    dec_pts = [p for p in rate_points if p[1] >= 32]
    dec_peak = max(dec_pts, key=lambda p: p[2])

    start_str = f"{start_pt[2]:.1f}"
    peak_str = f"{dec_peak[2]:.1f}"
    end_str = f"{end_pt[2]:.1f}"

    if lang == "en":
        title = f"Human unblocks per 100 active hours: {start_str} at first, {end_str} at the end"
        subtitle = (
            f"Bars: tickets landed per day ({total_landed} in all). Line: unblocks over the last 14 days, "
            f"which rose to {peak_str} on day {dec_peak[1]}."
        )
        aria = "Daily tickets landed on main with trailing 14-day human unblocks per 100 active hours"
        leg_bars = "Tickets landed / day (left axis)"
        leg_line = "Human unblocks / 100 active h, 14-day trailing (right axis)"
        left_hdr = "Tickets / day"
        right_hdr = "Unblocks / 100 active h"
        day_lbl = lambda d: f"Day {d}"
        cards = [
            ("35.9 tickets", "merged per human unblock", "21.5 active h avg · 24 unblocks"),
            ("13 days", "longest stretch without an unblock", "115 active hours, 175 tickets merged"),
            (f"{start_str} → {end_str}", "unblocks / 100 active h", f"over 14 days; {peak_str} on day {dec_peak[1]}"),
        ]
    else:
        title = f"每運作 100 小時要人解圍幾次：初期 {start_str}，最後 {end_str}"
        subtitle = (
            f"長條：每天進 main 的票（共 {total_landed} 張）。"
            f"摺線：最近 14 天的解圍次數，第 {dec_peak[1]} 天曾回升到 {peak_str}。"
        )
        aria = "54 天每天進 main 的票數，疊上最近 14 天每運作 100 小時的解圍次數"
        leg_bars = "每天進 main 的票（左軸）"
        leg_line = "每運作 100 小時的解圍次數，最近 14 天（右軸）"
        left_hdr = "每天的票數"
        right_hdr = "解圍次數／100 小時"
        day_lbl = lambda d: f"第 {d} 天"
        cards = [
            ("35.9 張票", "平均每次解圍之間完成", "約每運作 21.5 小時一次，共 24 次"),
            ("13 天", "最長不用人解圍", "運作 115 小時，合併 175 張票"),
            (f"{start_str} → {end_str}", "每運作 100 小時的解圍次數", f"最近 14 天；第 {dec_peak[1]} 天為 {peak_str}"),
        ]

    add_header(body, title, subtitle, c)

    # Legend row (y = 82)
    ly = 82
    body.append(el_rect(PAD, ly - 9, 12, 10, fill=c["blue_bar"], rx=2))
    body.append(el_text(PAD + 18, ly, leg_bars, 12, c["ink"], weight=500))
    lx2 = PAD + (232 if lang == "en" else 206)
    body.append(el_line(lx2, ly - 4, lx2 + 18, ly - 4, c["orange"], sw=2.6, cap="round"))
    body.append(el_circle(lx2 + 9, ly - 4, 3.2, c["orange"]))
    body.append(el_text(lx2 + 25, ly, leg_line, 12, c["ink"], weight=500))

    # Plot coordinates
    px_l = 68.0
    px_r = 758.0
    py_t = 126.0
    py_b = 328.0
    plot_h = py_b - py_t
    y_max_l = 80.0
    y_max_r = 16.0

    # Axis headers
    body.append(el_text(px_l, py_t - 13, left_hdr, 12, c["soft"], weight=500, anchor="start"))
    # Right axis header with line-colour swatch so the right axis visually belongs to the line while text stays ink
    rh_x = px_r
    rh_swatch_offset = 136 if lang == "en" else 128
    body.append(el_line(rh_x - rh_swatch_offset - 18, py_t - 17, rh_x - rh_swatch_offset - 4, py_t - 17, c["orange"], sw=2.6, cap="round"))
    body.append(el_text(rh_x, py_t - 13, right_hdr, 12, c["ink"], weight=600, anchor="end"))

    # Gridlines + Left & Right Y ticks (aligned: 0/20/40/60/80 <-> 0/4/8/12/16)
    for k in range(5):
        v_l = k * 20
        v_r = k * 4
        yy = py_b - (v_l / y_max_l) * plot_h
        stroke_col = c["border"] if k == 0 else c["grid"]
        body.append(el_line(px_l, yy, px_r, yy, stroke_col, sw=1))
        body.append(el_text(px_l - 10, yy + 4, str(v_l), 12, c["soft"], weight=400, anchor="end"))
        # Right axis tick in line colour, tick text in ink colour
        body.append(el_line(px_r, yy, px_r + 6, yy, c["orange"], sw=1.6))
        body.append(el_text(px_r + 12, yy + 4, str(v_r), 12, c["ink"], weight=500, anchor="start"))

    # Right axis vertical spine in the line's colour
    body.append(el_line(px_r, py_t, px_r, py_b, c["orange"], sw=2.0))

    # 54 Daily Bars (x = 76..714, leaving 44px clear on the right for the end label "2.0")
    bx0 = 76.0
    pitch = 11.8
    bar_w = 8.4

    def cx_of(idx):
        return bx0 + idx * pitch + bar_w / 2.0

    for idx, val in enumerate(landed):
        if val <= 0:
            continue
        bh = (val / y_max_l) * plot_h
        bx = bx0 + idx * pitch
        by = py_b - bh
        body.append(
            el_rect(
                bx,
                by,
                bar_w,
                bh,
                fill=c["blue_bar"],
                rx=1.5,
                opacity="0.80" if theme == "light" else "0.70",
            )
        )

    # Trailing 14-day unblocks line (unsmoothed exact values)
    def y_r(val):
        return py_b - (val / y_max_r) * plot_h

    pts_xy = [(cx_of(idx), y_r(val)) for idx, _, val in rate_points]
    # Crisp halo behind line for effortless figure-ground separation over bars
    body.append(el_polyline(pts_xy, c["bg"], sw=5.2, opacity="0.88"))
    body.append(el_polyline(pts_xy, c["orange"], sw=2.6))

    # Direct labels at start (Day 8), December high (Day 43), and end (Day 54)
    for pt, lbl, placement in (
        (start_pt, start_str, "left"),
        (dec_peak, peak_str, "top"),
        (end_pt, end_str, "right"),
    ):
        idx, _, val = pt
        px = cx_of(idx)
        py = y_r(val)
        body.append(el_circle(px, py, 4.3, c["orange"], stroke=c["bg"], sw=1.8))
        if placement == "left":
            body.append(el_text(px - 10, py + 4, lbl, 12.5, c["ink"], weight=700, anchor="end"))
        elif placement == "top":
            body.append(el_text(px, py - 11, lbl, 12.5, c["ink"], weight=700, anchor="middle"))
        elif placement == "right":
            body.append(el_text(px + 9, py + 4, lbl, 12.5, c["ink"], weight=700, anchor="start"))

    # X-axis ticks (Days 1, 14, 28, 42, 54)
    tick_y = py_b + 20
    for d in (1, 14, 28, 42, 54):
        idx = d - 1
        tx = cx_of(idx)
        anc = "start" if d == 1 else ("end" if d == 54 else "middle")
        tx_adj = bx0 if d == 1 else (bx0 + 53 * pitch + bar_w if d == 54 else tx)
        body.append(el_text(tx_adj, tick_y, day_lbl(d), 12, c["soft"], weight=400, anchor=anc))

    add_cards(body, 372, cards, c)
    add_footer(body, h, lang, c)
    return wrap_svg(h, aria, body, c)


# ---------------------------------------------------------------------------
# Chart C: repair ("It repairs itself" — 143 batches stacked red + green base)
# ---------------------------------------------------------------------------

def build_repair(lang, theme, rows):
    c = THEMES[theme]
    h = 466
    body = []

    batches = [(int(r["batch"]), int(r["red_runs"])) for r in rows]
    max_batch, max_red = max(batches, key=lambda x: x[1])

    if lang == "en":
        title = "Failures are caught and repaired before reaching main"
        subtitle = (
            "All 143 batches that landed on main in order. "
            "Each column pairs a green landed cell with any red full-suite runs fixed first."
        )
        aria = "143 landed batches showing red test runs caught and repaired before landing green on main"
        leg_red = "Red full-suite run (caught & fixed)"
        leg_green = "Landed green on main (all 143 batches)"
        y_hdr = "Red runs before green"
        green_lbl = "Green"
        peak_lbl = f"{max_red} red runs → fixed"
        batch_first = "Batch 1"
        cards = [
            ("92 of 143", "batches went red, then fixed", "repaired before reaching main"),
            ("289 of 859", "tickets sent back & redone", "fixed and landed on main"),
            ("299 of 445", "calls for help closed without the user", "mostly answered by the main AI session"),
        ]
    else:
        title = "壞掉的在進 main 之前就擋下、修好"
        subtitle = (
            "每一直行是一批工作，共 143 批，依時間排列。"
            "橘色：先紅燈幾次；綠色：最後綠燈進 main。"
        )
        aria = "143 批工作各自紅燈幾次，最後都綠燈進 main"
        leg_red = "全套測試紅燈（擋下並修好）"
        leg_green = "綠燈進 main（143 批全部）"
        y_hdr = "變綠之前紅燈幾次"
        green_lbl = "綠燈"
        peak_lbl = f"{max_red} 次紅燈，最後修好"
        batch_first = "第 1 批"
        cards = [
            ("143 批中的 92 批", "先紅燈，修好才進 main", "其餘 51 批一次就綠"),
            ("859 張票中的 289 張", "被退回、重做後完成", "其餘 570 張沒被退回"),
            ("445 次求助中的 299 次", "使用者沒傳訊息就解決", "多數由主線 AI 回答"),
        ]

    add_header(body, title, subtitle, c)

    # Legend row (y = 82)
    ly = 82
    body.append(el_rect(PAD, ly - 10, 12, 12, fill=c["orange"], rx=2))
    body.append(el_text(PAD + 18, ly, leg_red, 12, c["ink"], weight=500))
    lx2 = PAD + (254 if lang == "en" else 212)
    body.append(el_rect(lx2, ly - 10, 12, 12, fill=c["green"], rx=2))
    body.append(el_text(lx2 + 18, ly, leg_green, 12, c["ink"], weight=500))

    # Plot coordinates
    px_l = 66.0
    px_r = 812.0
    y_zero = 266.0
    cell_h = 15.5
    cell_gap = 2.5
    step_y = cell_h + cell_gap  # 18.0 px per red run -> 8 runs = 144 px (top = 122)

    body.append(el_text(px_l, 110, y_hdr, 12, c["soft"], weight=500, anchor="start"))

    # Horizontal gridlines for 0, 2, 4, 6, 8 red runs
    for k in (0, 2, 4, 6, 8):
        yy = y_zero - k * step_y
        stroke_col = c["border"] if k == 0 else c["grid"]
        body.append(el_line(px_l, yy, px_r, yy, stroke_col, sw=1))
        body.append(el_text(px_l - 10, yy + 4, str(k), 12, c["soft"], weight=400, anchor="end"))

    # 143 batch columns
    bx0 = 69.0
    pitch = 5.2
    col_w = 4.0
    green_y = y_zero + 7.0
    green_h = 14.0

    # Left label for green landed row
    body.append(el_text(px_l - 10, green_y + 11.5, green_lbl, 12, c["ink"], weight=600, anchor="end"))

    for i, (bnum, reds) in enumerate(batches):
        bx = bx0 + i * pitch
        # Green base cell (every batch landed green)
        body.append(el_rect(bx, green_y, col_w, green_h, fill=c["green"], rx=1))
        # Stacked red-run cells above baseline
        for r_idx in range(reds):
            ry = y_zero - (r_idx + 1) * step_y + cell_gap
            body.append(el_rect(bx, ry, col_w, cell_h, fill=c["orange"], rx=1))

    # Clean direct callout for tallest stack (Batch 17, 8 red runs)
    peak_x = bx0 + (max_batch - 1) * pitch + col_w
    peak_top_y = y_zero - max_red * step_y + cell_gap + cell_h / 2.0
    body.append(el_line(peak_x + 4, peak_top_y, peak_x + 20, peak_top_y, c["soft"], sw=1.1))
    body.append(el_text(peak_x + 25, peak_top_y + 4, peak_lbl, 12, c["ink"], weight=600, anchor="start"))

    # X-axis ticks (1, 30, 60, 90, 120, 143)
    tick_y = green_y + green_h + 20
    for bnum in (1, 30, 60, 90, 120, 143):
        tx = bx0 + (bnum - 1) * pitch + col_w / 2.0
        lbl = batch_first if bnum == 1 else str(bnum)
        anc = "start" if bnum == 1 else ("end" if bnum == 143 else "middle")
        tx_adj = bx0 if bnum == 1 else (bx0 + 142 * pitch + col_w if bnum == 143 else tx)
        body.append(el_text(tx_adj, tick_y, lbl, 12, c["soft"], weight=400, anchor=anc))

    add_cards(body, 334, cards, c)
    add_footer(body, h, lang, c)
    return wrap_svg(h, aria, body, c)


# ---------------------------------------------------------------------------
# Chart D: best24h (144 10-min bins of agents under two cumulative lines)
# ---------------------------------------------------------------------------

def build_best24h(lang, theme, rows):
    c = THEMES[theme]
    h = 532
    body = []

    mins = [int(r["minute"]) for r in rows]
    agents = [float(r["avg_agents"]) for r in rows]
    passed = [int(r["gate_passed_cumulative"]) for r in rows]
    landed = [int(r["landed_cumulative"]) for r in rows]
    msgs = [int(r["user_messages"]) for r in rows]

    final_passed = passed[-1]
    final_landed = landed[-1]
    total_msgs = sum(msgs)

    # Exact quiet stretch: Hours 6..18 (minutes 360..1070, 12 hours)
    pre_idx = next(i for i, m in enumerate(mins) if m == 350)
    quiet_indices = [i for i, m in enumerate(mins) if 360 <= m < 1080]
    quiet_msgs = sum(msgs[i] for i in quiet_indices)
    quiet_landed_delta = landed[quiet_indices[-1]] - landed[pre_idx]

    if lang == "en":
        title = f"Inside the busiest 24 hours: {final_passed} verified, {final_landed} landed on main"
        subtitle = (
            "144 ten-minute bins (23.9 h, 94% busy, 421 agent runs). "
            f"{total_msgs} user messages across the full 24 hours."
        )
        aria = "Busiest 24-hour continuous run in 10-minute bins showing active agents, tickets verified, tickets landed, and user messages"
        leg_pass = f"Passed tests ({final_passed})"
        leg_land = f"Landed on main ({final_landed})"
        leg_ag = "Agents running (right axis)"
        leg_msg = f"User messages ({total_msgs})"
        left_hdr = "Cumulative tickets"
        right_hdr = "Active agents"
        msg_hdr = "User messages / 10 min"
        band_lbl = f"Hours 6–18: {quiet_msgs} user msgs · +{quiet_landed_delta} landed"
        cards = [
            (f"{final_passed} tickets", "passed acceptance tests", "421 agent runs · 94% busy"),
            (f"{final_landed} tickets", "landed on main", "in 23.9 continuous hours"),
            (f"{total_msgs} messages", "user messages in 24 h", f"only {quiet_msgs} during hours 6–18"),
        ]
    else:
        title = f"最忙的 24 小時：{final_passed} 張票通過驗收，{final_landed} 張進 main"
        subtitle = (
            "每一根長條是 10 分鐘。94% 的時間在運作，跑了 421 次 agent，"
            f"使用者傳了 {total_msgs} 則訊息。"
        )
        aria = "最忙的 24 小時，每 10 分鐘的 agent 數、累計通過驗收和進 main 的票數，以及使用者訊息"
        leg_pass = f"通過驗收測試（{final_passed}）"
        leg_land = f"進 main（{final_landed}）"
        leg_ag = "同時在跑的 agent（右軸）"
        leg_msg = f"使用者訊息（{total_msgs}）"
        left_hdr = "累計票數"
        right_hdr = "agent 數"
        msg_hdr = "每 10 分鐘使用者訊息"
        band_lbl = f"第 6–18 小時：{quiet_msgs} 則訊息，{quiet_landed_delta} 張票進 main"
        cards = [
            (f"{final_passed} 張票", "通過驗收測試", "跑了 421 次 agent"),
            (f"{final_landed} 張票", "進 main", "在 23.9 小時內完成"),
            (f"{total_msgs} 則訊息", "使用者傳的訊息", f"第 6–18 小時只有 {quiet_msgs} 則"),
        ]

    add_header(body, title, subtitle, c)

    # Legend row (y = 82)
    ly = 82
    lx = PAD
    # 1. Blue line
    body.append(el_line(lx, ly - 4, lx + 16, ly - 4, c["blue"], sw=2.6, cap="round"))
    body.append(el_text(lx + 22, ly, leg_pass, 12, c["ink"], weight=500))
    lx += 160 if lang == "en" else 152
    # 2. Green line
    body.append(el_line(lx, ly - 4, lx + 16, ly - 4, c["green"], sw=2.6, cap="round"))
    body.append(el_text(lx + 22, ly, leg_land, 12, c["ink"], weight=500))
    lx += 164 if lang == "en" else 136
    # 3. Soft blue bar
    body.append(el_rect(lx, ly - 9, 12, 10, fill=c["blue_bg_bar"], rx=2))
    body.append(el_text(lx + 18, ly, leg_ag, 12, c["ink"], weight=500))
    lx += 196 if lang == "en" else 174
    # 4. Orange bar
    body.append(el_rect(lx, ly - 9, 12, 10, fill=c["orange"], rx=2))
    body.append(el_text(lx + 18, ly, leg_msg, 12, c["ink"], weight=500))

    # Plot coordinates
    px_l = 68.0
    px_r = 758.0
    bx0 = 72.0
    n_bins = len(rows)  # 144
    data_w = 644.0
    pitch = data_w / n_bins  # 4.472 px
    bar_w = 3.4

    top_t = 126.0
    top_b = 294.0
    top_h = top_b - top_t
    y_max_l = 150.0
    y_max_r = 9.0

    msg_t = 324.0
    msg_b = 364.0
    msg_h = msg_b - msg_t
    y_max_m = 3.0

    def bx_of(i):
        return bx0 + i * pitch

    def cx_of(i):
        return bx0 + (i + 0.5) * pitch

    # Shaded quiet band: Hours 6..18 (bin index 36..108)
    band_x1 = bx_of(36)
    band_x2 = bx_of(108)
    body.append(el_rect(band_x1, top_t, band_x2 - band_x1, msg_b - top_t, fill=c["band"], rx=4, opacity="0.85"))

    # Axis headers
    body.append(el_text(px_l, top_t - 13, left_hdr, 12, c["soft"], weight=500, anchor="start"))
    rh_off = 80 if lang == "en" else 48
    body.append(el_rect(px_r - rh_off - 16, top_t - 22, 11, 10, fill=c["blue_bg_bar"], rx=2))
    body.append(el_text(px_r, top_t - 13, right_hdr, 12, c["soft"], weight=500, anchor="end"))

    # Gridlines & Left/Right ticks for top plot (0/50/100/150 <-> 0/3/6/9)
    for k in range(4):
        v_l = k * 50
        v_r = k * 3
        yy = top_b - (v_l / y_max_l) * top_h
        stroke_col = c["border"] if k == 0 else c["grid"]
        body.append(el_line(px_l, yy, px_r, yy, stroke_col, sw=1))
        body.append(el_text(px_l - 10, yy + 4, str(v_l), 12, c["soft"], weight=400, anchor="end"))
        body.append(el_text(px_r + 10, yy + 4, str(v_r), 12, c["soft"], weight=400, anchor="start"))

    # Right axis subtle spine
    body.append(el_line(px_r, top_t, px_r, top_b, c["border"], sw=1))

    # 144 bars of active agents (plotted on right axis 0..8, under the cumulative lines)
    for i, ag in enumerate(agents):
        if ag <= 0:
            continue
        bh = (ag / y_max_r) * top_h
        body.append(el_rect(bx_of(i), top_b - bh, bar_w, bh, fill=c["blue_bg_bar"], rx=1))

    # Cumulative lines
    def yl(v):
        return top_b - (v / y_max_l) * top_h

    pass_pts = [(cx_of(i), yl(v)) for i, v in enumerate(passed)]
    land_pts = [(cx_of(i), yl(v)) for i, v in enumerate(landed)]

    # Subtle green fill under landed line
    poly_pts = [(land_pts[0][0], top_b)] + land_pts + [(land_pts[-1][0], top_b)]
    pts_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in poly_pts)
    body.append(f'<polygon points="{pts_str}" fill="{c["green"]}" opacity="{c["green_fill_op"]}"/>')

    # Crisp lines (blue verified, green landed)
    body.append(el_polyline(pass_pts, c["blue"], sw=2.5))
    body.append(el_polyline(land_pts, c["green"], sw=2.5))

    # End markers + direct ink labels in the 42px right padding (zero overlap)
    px_end, py_pass = pass_pts[-1]
    _, py_land = land_pts[-1]
    body.append(el_circle(px_end, py_pass, 4.0, c["blue"], stroke=c["bg"], sw=1.6))
    body.append(el_text(px_end + 8, py_pass + 4, str(final_passed), 12.5, c["ink"], weight=700, anchor="start"))
    body.append(el_circle(px_end, py_land, 4.0, c["green"], stroke=c["bg"], sw=1.6))
    body.append(el_text(px_end + 8, py_land + 4, str(final_landed), 12.5, c["ink"], weight=700, anchor="start"))

    # Band label positioned safely at top of quiet band (y=142, well above blue line which is <= 99 -> y >= 155)
    body.append(
        el_text(
            (band_x1 + band_x2) / 2.0,
            top_t + 16,
            band_lbl,
            12,
            c["ink"],
            weight=600,
            anchor="middle",
        )
    )

    # Bottom strip: User messages / 10 min
    body.append(el_text(px_l, msg_t - 7, msg_hdr, 12, c["soft"], weight=500, anchor="start"))
    for mv in (0, 3):
        yy = msg_b - (mv / y_max_m) * msg_h
        stroke_col = c["border"] if mv == 0 else c["grid"]
        body.append(el_line(px_l, yy, px_r, yy, stroke_col, sw=1))
        body.append(el_text(px_l - 10, yy + 4, str(mv), 12, c["soft"], weight=400, anchor="end"))

    for i, mcount in enumerate(msgs):
        if mcount <= 0:
            continue
        mh = (mcount / y_max_m) * msg_h
        body.append(el_rect(bx_of(i) - 0.4, msg_b - mh, bar_w + 0.8, mh, fill=c["orange"], rx=1.2))

    # Shared X-axis ticks (0h, 4h, 8h, 12h, 16h, 20h, 24h)
    tick_y = msg_b + 19
    for hr in (0, 4, 8, 12, 16, 20, 24):
        tx = bx0 + (hr / 24.0) * data_w
        anc = "start" if hr == 0 else ("end" if hr == 24 else "middle")
        body.append(el_text(tx, tick_y, f"{hr}h", 12, c["soft"], weight=400, anchor=anc))

    add_cards(body, 404, cards, c)
    add_footer(body, h, lang, c)
    return wrap_svg(h, aria, body, c)


# ---------------------------------------------------------------------------
# Chart E: relay ("one runs out, the next takes over": agent runs per day by CLI)
# ---------------------------------------------------------------------------

def build_relay(lang, theme, rows):
    c = THEMES[theme]
    h = 480
    body = []
    clis = (("claude", "Claude", "#d95b16" if theme == "light" else "#e76624"), ("codex", "Codex", "#008f7d" if theme == "light" else "#17a08f"), ("agy", "agy", "#257de0" if theme == "light" else "#338ced"))
    if lang == "en":
        title = "When one account runs out, the next one takes over"
        subtitle = "Agent runs per day, by the CLI that did the work. Same tickets, same tests, same rules for all of them."
        aria = "Agent runs per day by CLI: Claude, Codex and agy"
        hdr, day_lbl = "Runs / day", lambda d: f"Day {d}"
        cards = [
            ("1,690 of 3,855", "runs moved on to another account", "one before it was out or cooling down"),
            ("360 of 859", "tickets were a joint effort", "of agents from two or three CLIs"),
            ("5 logins + 2 API keys", "in one queue", "API keys did about 6% of the runs"),
        ]
    else:
        title = "一個帳號用完，下一個接手"
        subtitle = "每天執行 agent 的次數，依實際動手的 CLI 分色。不管誰接手，票、測試和規則都一樣。"
        aria = "每天執行 agent 的次數，分 Claude、Codex、agy"
        hdr, day_lbl = "每天幾次", lambda d: f"第 {d} 天"
        cards = [
            ("3,855 次中的 1,690 次", "自動換到別的帳號執行", "前面的帳號額度用完或冷卻中"),
            ("859 張票中的 360 張", "由不同家的 agent 接力完成", "兩家或三家 CLI"),
            ("5 個登入＋2 把 API 金鑰", "排在同一條隊伍裡", "API 金鑰約占 6% 的執行次數"),
        ]
    add_header(body, title, subtitle, c)
    lx = PAD
    for _, name, col in clis:
        body.append(el_rect(lx, 72, 12, 12, fill=col, rx=2))
        body.append(el_text(lx + 17, 82, name, 12, c["ink"]))
        lx += 86
    x0, base, top, vmax, pitch = 68.0, 312.0, 122.0, 250.0, 13.6
    y = lambda v: base - (base - top) * v / vmax
    body.append(el_text(x0, top - 12, hdr, 12, c["soft"]))
    for v in (0, 50, 100, 150, 200, 250):
        body.append(el_line(x0, y(v), W - PAD, y(v), c["grid"]))
        body.append(el_text(x0 - 10, y(v) + 4, v, 12, c["soft"], anchor="end"))
    for r in rows:
        x, at = x0 + 4 + (int(r["day"]) - 1) * pitch, 0
        for key, _, col in clis:
            n = int(r[key])
            if n:
                gap = 1 if at else 0
                body.append(el_rect(x, y(at + n), 10.4, max(y(at) - y(at + n) - gap, 1), fill=col, rx=1))
                at += n
    for d in (1, 14, 28, 42, 54):
        body.append(el_text(x0 + 9 + (d - 1) * pitch, base + 18, day_lbl(d), 12, c["soft"], anchor="end" if d == 54 else "middle"))
    add_cards(body, 350, cards, c)
    add_footer(body, h, lang, c)
    return wrap_svg(h, aria, body, c)


# ---------------------------------------------------------------------------
# Chart F: dag (one real request, drawn as the graph it became)
# ---------------------------------------------------------------------------

def build_dag(lang, theme, rows):
    c = THEMES[theme]
    h = 500
    body = []
    if lang == "en":
        title = "One request, 24 tickets, in the right order"
        subtitle = "A real one: a redesign of the desktop web app. Each box is a ticket; lines run from a ticket to the ones that wait for it."
        aria = "Dependency graph of one request: 24 tickets, 43 dependencies, 9 levels, all landed"
        legend = ("landed", "sent back, redone, then landed")
        cards = [
            ("43 dependencies", "across 9 levels", "recorded when tickets are opened"),
            ("113 agent runs", "8 tickets sent back and redone", "all 24 landed"),
            ("30.3 hours", "from request to the last landing", "in two batches"),
        ]
    else:
        title = "一句需求，24 張票，照正確的順序做完"
        subtitle = "真實案例：重新設計電腦版網頁。一格是一張票，線從前一張連到要等它的票。"
        aria = "一個需求的相依圖：24 張票、43 條相依、9 層，全部落地"
        legend = ("完成", "被退回、重做後完成")
        cards = [
            ("43 條相依", "排成 9 層", "開票時就寫清楚誰等誰"),
            ("跑了 113 次 agent", "8 張票被退回、重做", "24 張全部完成"),
            ("30.3 小時", "從提出需求到最後一張完成", "分兩批進 main"),
        ]
    add_header(body, title, subtitle, c)
    lx = PAD
    for name, col in zip(legend, (c["green"], c["orange"])):
        body.append(el_rect(lx + 0.8, 72.8, 11, 11, fill=c["card"], rx=3, stroke=col, sw=1.6))
        body.append(el_text(lx + 18, 82, name, 12, c["ink"]))
        lx += 86
    levels = {}
    for r in rows:
        levels.setdefault(int(r["level"]), []).append(r)
    bw, bh, x0, pitch, mid = 40.0, 24.0, 40.0, 90.0, 226.0
    pos = {}
    for lv, items in levels.items():
        for i, r in enumerate(items):
            pos[r["ticket"]] = (x0 + (lv - 1) * pitch, mid + (i - (len(items) - 1) / 2.0) * 34)
    for r in rows:
        x2, y2 = pos[r["ticket"]]
        for b in r["depends_on"].split():
            x1, y1 = pos[b]
            a, m = x1 + bw, (x1 + bw + x2) / 2
            body.append(f'<path d="M{a:.1f} {y1:.1f}C{m:.1f} {y1:.1f} {m:.1f} {y2:.1f} {x2:.1f} {y2:.1f}" fill="none" '
                        f'stroke="{c["soft"]}" stroke-width="1" opacity="0.45"/>')
    for r in rows:
        x, y = pos[r["ticket"]]
        body.append(el_rect(x, y - bh / 2, bw, bh, fill=c["card"], rx=6, stroke=c["orange"] if r["sent_back"] == "1" else c["green"], sw=1.6))
        body.append(el_text(x + bw / 2, y + 4.5, r["ticket"], 12, c["ink"], weight=600, anchor="middle"))
    add_cards(body, 370, cards, c)
    add_footer(body, h, lang, c)
    return wrap_svg(h, aria, body, c)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Chart G: conflicts (per day, before and after batches ran in dependency order)
# ---------------------------------------------------------------------------

def build_conflicts(lang, theme, rows):
    c = THEMES[theme]
    h = 480
    body = []
    red = "#d95b16" if theme == "light" else "#e76624"
    blue = "#257de0" if theme == "light" else "#338ced"
    if lang == "en":
        title = "Batches stopped conflicting with main once the graph set their order"
        subtitle = "Merge conflicts per day. After day 37, a batch starts only once the one before it has landed."
        aria = "Merge conflicts per day, before and after batches ran in dependency order"
        names = ("a batch conflicts with main", "a ticket conflicts inside its batch, then retries")
        hdr, day_lbl = "Conflicts / day", lambda d: f"Day {d}"
        before, after = "batches in parallel", "in graph order"
        cards = [
            ("58 \u2192 0", "conflicts between a batch and main", "before and after the switch"),
            ("41 batches", "landed after the switch", "232 tickets, none of these conflicts"),
            ("24 of 911 tickets", "ever conflicted inside a batch", "3 times at most; none looped"),
        ]
    else:
        title = "由相依圖決定先後，整批就不再和 main 衝突"
        subtitle = "每天的合併衝突次數。第 37 天之後，前一批進了 main，下一批才開工。"
        aria = "每天的合併衝突次數，比較批次依序執行之前和之後"
        names = ("整批和 main 衝突", "單張票在批次內衝突，之後重試")
        hdr, day_lbl = "每天幾次", lambda d: f"第 {d} 天"
        before, after = "多批同時進行", "照相依圖依序"
        cards = [
            ("58 \u2192 0 次", "整批和 main 衝突", "改成依序之前和之後"),
            ("41 批", "改成依序之後進 main", "共 232 張票，沒再發生這種衝突"),
            ("911 張票中的 24 張", "曾在批次內衝突", "最多 3 次，沒有一張陷入循環"),
        ]
    add_header(body, title, subtitle, c)
    lx = PAD
    for name, col in zip(names, (red, blue)):
        body.append(el_rect(lx, 72, 12, 12, fill=col, rx=2))
        body.append(el_text(lx + 17, 82, name, 12, c["ink"]))
        lx += 220
    x0, base, top, vmax, pitch = 68.0, 312.0, 122.0, 25.0, 13.6
    y = lambda v: base - (base - top) * v / vmax
    body.append(el_text(x0, top - 12, hdr, 12, c["soft"]))
    for v in (0, 5, 10, 15, 20, 25):
        body.append(el_line(x0, y(v), W - PAD, y(v), c["grid"]))
        body.append(el_text(x0 - 10, y(v) + 4, v, 12, c["soft"], anchor="end"))
    for r in rows:
        x, at = x0 + 4 + (int(r["day"]) - 1) * pitch, 0
        for key, col in (("batch_vs_main", red), ("ticket_vs_batch", blue)):
            n = int(r[key])
            if n:
                gap = 1 if at else 0
                body.append(el_rect(x, y(at + n), 10.4, max(y(at) - y(at + n) - gap, 1), fill=col, rx=1))
                at += n
    sx = x0 + 4 + 37 * pitch - 1.6
    body.append(el_line(sx, top - 14, sx, base, c["soft"], sw=1.4, dash="4 3"))
    body.append(el_text(sx - 8, top - 6, before, 12, c["ink"], weight=600, anchor="end"))
    body.append(el_text(sx + 8, top - 6, after, 12, c["ink"], weight=600))
    for d in (1, 14, 28, 42, 54):
        body.append(el_text(x0 + 9 + (d - 1) * pitch, base + 18, day_lbl(d), 12, c["soft"], anchor="end" if d == 54 else "middle"))
    add_cards(body, 350, cards, c)
    add_footer(body, h, lang, c)
    return wrap_svg(h, aria, body, c)


def main():
    hourly_rows = load_csv("hourly_activity.csv")
    daily_rows = load_csv("daily.csv")
    batch_rows = load_csv("batches.csv")
    best24h_rows = load_csv("best_24h_10min.csv")

    charts = [
        ("activity", build_activity, hourly_rows),
        ("unblocks", build_unblocks, daily_rows),
        ("repair", build_repair, batch_rows),
        ("best24h", build_best24h, best24h_rows),
        ("relay", build_relay, load_csv("relay.csv")),
        ("dag", build_dag, load_csv("one_request.csv")),
        ("conflicts", build_conflicts, load_csv("conflicts.csv")),
    ]

    written = []
    for name, builder, data in charts:
        for lang in ("en", "zh"):
            for theme in ("light", "dark"):
                svg_str = builder(lang, theme, data)
                out_path = os.path.join(HERE, f"{name}-{lang}-{theme}.svg")
                with open(out_path, "w", encoding="utf-8") as f:
                    f.write(svg_str)
                written.append(out_path)

    print(f"Wrote {len(written)} SVG files to {HERE}")


if __name__ == "__main__":
    main()
