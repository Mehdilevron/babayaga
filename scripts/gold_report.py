#!/usr/bin/env python3
"""AMD gold report from SPOT candles (e.g. Vembit get_candles) -> ntfy.

The owner trades gold AMD / liquidity sweeps on Exness (spot XAUUSD). A COMEX
FUTURES feed (Yahoo GC=F) reads ~$15-20 ABOVE spot, so its session levels never
match the Exness chart -- that mismatch is what made the old report send "wrong"
setups. This builds the report from a SPOT feed, so the numbers match the broker
chart, and it attaches a labelled CHART (an SVG: candles, every level drawn and
named, the sweep marked) plus a concrete trade plan -- entry / SL / TP -- for the
live or pending setup. The chart is pure-Python SVG, so it needs no image libs.

Feed it two JSON files saved from a spot gold source (Vembit get_candles shape,
{"candles":[{"t":<unix ms>,"o","h","l","c"}]}, a bare list, or ts/time keys):
  --m5    intraday candles (5m or 1h)  -> today's session ranges + sweep check
  --daily daily candles               -> previous TRADING day + previous week

  python3 scripts/gold_report.py --m5 m5.json --daily daily.json --topic <ntfy>
  python3 scripts/gold_report.py ... --dry-run     # print text, save gold.svg
  python3 scripts/gold_report.py --self-test       # offline logic check

Previous-day uses the last day with data BEFORE today, so a Monday references
Friday, not the empty weekend. READ-ONLY: it never places a trade.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
DUBAI = ZoneInfo("Asia/Dubai")
SESSIONS = {"Asia": (0, 7), "London": (7, 12), "NewYork": (12, 20)}


# ---------------------------------------------------------------- data
def load_candles(path: str) -> list[dict]:
    raw = json.loads(Path(path).read_text())
    rows = raw.get("candles", raw) if isinstance(raw, dict) else raw
    out = []
    for r in rows:
        t = r.get("t", r.get("ts", r.get("time")))
        if t is None:
            continue
        t = int(t)
        if t > 10_000_000_000:  # ms -> s
            t //= 1000
        out.append({"ts": t, "o": float(r["o"]), "h": float(r["h"]),
                    "l": float(r["l"]), "c": float(r["c"])})
    out.sort(key=lambda b: b["ts"])
    return out


# ---------------------------------------------------------------- levels
def _day(ts: int) -> dt.date:
    return dt.datetime.fromtimestamp(ts, UTC).date()


def _session_of(ts: int):
    hr = dt.datetime.fromtimestamp(ts, UTC).hour
    for name, (a, b) in SESSIONS.items():
        if a <= hr < b:
            return name
    return None


def session_ranges(m5: list[dict], day: dt.date) -> dict:
    out = {}
    for name in SESSIONS:
        bars = [b for b in m5 if _day(b["ts"]) == day and _session_of(b["ts"]) == name]
        if bars:
            out[name] = (max(b["h"] for b in bars), min(b["l"] for b in bars))
    return out


def prev_day_range(daily: list[dict], today: dt.date):
    prior = [c for c in daily if _day(c["ts"]) < today]
    if not prior:
        return None
    c = prior[-1]
    return (_day(c["ts"]), c["h"], c["l"])


def prev_week_range(daily: list[dict], today: dt.date):
    cw = today.isocalendar()[:2]
    prior = [c for c in daily if _day(c["ts"]).isocalendar()[:2] < cw]
    if not prior:
        return None
    last_week = max(_day(c["ts"]).isocalendar()[:2] for c in prior)
    wk = [c for c in prior if _day(c["ts"]).isocalendar()[:2] == last_week]
    return (max(c["h"] for c in wk), min(c["l"] for c in wk))


def collect_levels(sess, pday, pweek) -> list[tuple[str, float, str]]:
    lv: list[tuple[str, float, str]] = []
    if pday:
        _, h, l = pday
        lv += [("Prev-Day High", h, "high"), ("Prev-Day Low", l, "low")]
    if pweek:
        h, l = pweek
        lv += [("Prev-Week High", h, "high"), ("Prev-Week Low", l, "low")]
    for name, (h, l) in sess.items():
        lv += [(f"{name} High", h, "high"), (f"{name} Low", l, "low")]
    return lv


# ---------------------------------------------------------------- detection
def detect_sweep(bar: dict, levels, min_sweep: float):
    """Deepest level this CLOSED bar swept and closed back inside -> trade."""
    best = None
    for name, lv, kind in levels:
        if kind == "high" and bar["h"] > lv + min_sweep and bar["c"] < lv:
            depth = bar["h"] - lv
            if best is None or depth > best["depth"]:
                best = {"side": "SHORT", "name": name, "level": lv, "depth": depth,
                        "entry": bar["c"], "sl": round(bar["h"] + 0.5, 1)}
        elif kind == "low" and bar["l"] < lv - min_sweep and bar["c"] > lv:
            depth = lv - bar["l"]
            if best is None or depth > best["depth"]:
                best = {"side": "LONG", "name": name, "level": lv, "depth": depth,
                        "entry": bar["c"], "sl": round(bar["l"] - 0.5, 1)}
    return best


def _targets(levels, entry, side, n=3):
    vals = sorted({round(v, 1) for _, v, _ in levels})
    tp = [v for v in vals if v > entry + 0.3] if side == "LONG" \
        else [v for v in vals if v < entry - 0.3][::-1]
    return tp[:n]


# ---------------------------------------------------------------- chart (SVG)
def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_chart(m5, levels, live, title, bars=32):
    data = m5[-bars:]
    if len(data) < 5:
        return None
    W, H, L, R, T, B = 880, 480, 56, 188, 48, 30
    pw, ph = W - L - R, H - T - B
    lvals = [v for _, v, _ in levels]
    ymin = min(min(b["l"] for b in data), min(lvals))
    ymax = max(max(b["h"] for b in data), max(lvals))
    pad = (ymax - ymin) * 0.04 or 1.0
    ymin -= pad
    ymax += pad

    def yv(p):
        return round(T + ph - (p - ymin) / (ymax - ymin) * ph, 1)

    n = len(data)

    def xv(i):
        return round(L + (i + 0.5) / n * pw, 1)

    cw = max(2.0, pw / n * 0.55)
    E = [f'<rect width="{W}" height="{H}" fill="#0e1116"/>',
         f'<text x="{L}" y="27" fill="#e8edf2" font-family="monospace" '
         f'font-size="17" font-weight="bold">{_esc(title)}</text>']
    for i, b in enumerate(data):
        x = xv(i)
        col = "#2e9e5b" if b["c"] >= b["o"] else "#d64545"
        yo, yc = yv(b["o"]), yv(b["c"])
        E.append(f'<line x1="{x}" y1="{yv(b["h"])}" x2="{x}" y2="{yv(b["l"])}" '
                 f'stroke="{col}" stroke-width="1"/>')
        E.append(f'<rect x="{round(x - cw / 2, 1)}" y="{min(yo, yc)}" '
                 f'width="{round(cw, 1)}" height="{max(1.0, abs(yc - yo))}" fill="{col}"/>')
    for name, v, kind in sorted(levels, key=lambda t: -t[1]):
        y = yv(v)
        col = "#e0564a" if kind == "high" else "#36b06a"
        E.append(f'<line x1="{L}" y1="{y}" x2="{L + pw}" y2="{y}" stroke="{col}" '
                 f'stroke-width="1" stroke-dasharray="5 4" opacity="0.85"/>')
        E.append(f'<text x="{L + pw + 6}" y="{y + 4}" fill="{col}" '
                 f'font-family="monospace" font-size="12">{_esc(name)} {v:.1f}</text>')
    if live:
        xi = n - 2
        if 0 <= xi < n:
            bx, my = xv(xi), yv(live["entry"])
            E.append(f'<circle cx="{bx}" cy="{my}" r="8" fill="none" '
                     f'stroke="#f2c14e" stroke-width="2"/>')
            ty = my + (20 if live["side"] == "LONG" else -12)
            E.append(f'<text x="{bx - 26}" y="{ty}" fill="#f2c14e" '
                     f'font-family="monospace" font-size="12" font-weight="bold">'
                     f'SWEEP {live["side"]}</text>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
           f'viewBox="0 0 {W} {H}">' + "".join(E) + "</svg>")
    return svg.encode()


# ---------------------------------------------------------------- message
def build_report(m5, daily):
    if len(m5) < 10:
        return None, "not enough intraday data", (None, "chart")
    now_ts = m5[-1]["ts"]
    today = _day(now_ts)
    price = m5[-1]["c"]
    sess = session_ranges(m5, today)
    pday = prev_day_range(daily, today)
    pweek = prev_week_range(daily, today)
    levels = collect_levels(sess, pday, pweek)
    tnow = dt.datetime.fromtimestamp(now_ts, UTC).astimezone(DUBAI)
    live = detect_sweep(m5[-2], levels, 0.3) if len(m5) >= 2 else None

    highs = sorted([(n, v) for n, v, k in levels if k == "high" and v > price],
                   key=lambda x: x[1])
    lows = sorted([(n, v) for n, v, k in levels if k == "low" and v < price],
                  key=lambda x: x[1], reverse=True)

    out = [f"Price {price:.1f}   {tnow:%H:%M} Dubai", "", "LIQUIDITY"]
    if highs:
        out.append("  sell-side (short): "
                   + "  ".join(f"{n.split()[0]} {v:.1f}" for n, v in highs[:3]))
    if lows:
        out.append("  buy-side (long):  "
                   + "  ".join(f"{n.split()[0]} {v:.1f}" for n, v in lows[:3]))
    out += ["", "TRADE PLAN"]

    if live:
        tps = _targets(levels, live["entry"], live["side"])
        risk = abs(live["entry"] - live["sl"])
        rr = (abs(tps[0] - live["entry"]) / risk) if (tps and risk) else 0.0
        tpstr = "  ".join(f"TP{i + 1} {v:.1f}" for i, v in enumerate(tps)) or "next level"
        out.append(f"  >> LIVE {live['side']} - {live['name']} swept + 5m reclaimed")
        out.append(f"     ENTRY {live['entry']:.1f}   SL {live['sl']:.1f}   {tpstr}")
        out.append(f"     (risk {risk:.1f}, R:R {rr:.1f} to TP1)")
    if highs:
        n, v = highs[0]
        tps = _targets(levels, v, "SHORT")
        tpstr = "  ".join(f"TP{i + 1} {t:.1f}" for i, t in enumerate(tps))
        out.append(f"  SHORT if {n.split()[0]} {v:.1f} swept + 5m closes under:")
        out.append(f"     entry ~{v:.1f}   SL ~{v + 3:.1f}   {tpstr}")
    if lows:
        n, v = lows[0]
        tps = _targets(levels, v, "LONG")
        tpstr = "  ".join(f"TP{i + 1} {t:.1f}" for i, t in enumerate(tps))
        out.append(f"  LONG if {n.split()[0]} {v:.1f} swept + 5m closes over:")
        out.append(f"     entry ~{v:.1f}   SL ~{v - 3:.1f}   {tpstr}")

    out += ["", "Spot = your Exness chart. Confirm the reclaim candle. Not an order."]

    title = "GOLD AMD - spot levels"
    tags = "chart"
    if live:
        title = f"GOLD {live['side']} setup - {live['name']} swept"
        tags = "rotating_light"
    img = render_chart(m5, levels, live, f"GOLD AMD (spot)   {tnow:%d %b %H:%M} Dubai")
    return title, "\n".join(out), (img, tags)


def send_ntfy(topic, title, text, img=None, tags="chart"):
    if img:
        try:
            q = urllib.parse.urlencode({"title": title, "message": text,
                                        "tags": tags, "priority": "4",
                                        "filename": "gold.svg"})
            req = urllib.request.Request(f"https://ntfy.sh/{topic}?{q}", data=img,
                                         method="PUT",
                                         headers={"Content-Type": "image/svg+xml"})
            with urllib.request.urlopen(req, timeout=25) as r:  # noqa: S310
                return r.status
        except Exception:
            pass  # fall back to text-only
    body = json.dumps({"topic": topic, "title": title, "message": text,
                       "tags": tags.split(","), "priority": 4}).encode()
    req = urllib.request.Request("https://ntfy.sh/", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310
        return r.status


# ---------------------------------------------------------------- self-test
def self_test() -> int:
    def d(datestr, h, l):
        ts = int(dt.datetime.fromisoformat(datestr + "T00:00:00+00:00").timestamp())
        return {"ts": ts, "o": (h + l) / 2, "h": h, "l": l, "c": (h + l) / 2}

    daily = [d("2026-12-14", 3747.4, 3652.4), d("2026-12-15", 3726.5, 3656.3),
             d("2026-12-16", 3703.8, 3613.4), d("2026-12-17", 3719.1, 3652.8),
             d("2026-12-18", 3712.2, 3627.5), d("2026-12-21", 3690.0, 3640.5)]
    today = dt.date(2026, 12, 21)

    pday = prev_day_range(daily, today)
    assert pday and abs(pday[1] - 3712.2) < 0.01 and abs(pday[2] - 3627.5) < 0.01, pday
    pweek = prev_week_range(daily, today)
    assert pweek and abs(pweek[0] - 3747.4) < 0.01 and abs(pweek[1] - 3613.4) < 0.01, pweek

    base = int(dt.datetime.fromisoformat("2026-12-21T01:00:00+00:00").timestamp())
    m5 = [{"ts": base, "o": 3674, "h": 3690, "l": 3644, "c": 3660},
          {"ts": base + 300, "o": 3660, "h": 3666, "l": 3650, "c": 3655}]
    sr = session_ranges(m5, today)
    assert "Asia" in sr and abs(sr["Asia"][0] - 3690) < 0.01 and abs(sr["Asia"][1] - 3644) < 0.01, sr

    levels = collect_levels(sr, pday, pweek)
    sw = detect_sweep({"ts": 0, "o": 3630, "h": 3632, "l": 3620, "c": 3631}, levels, 0.3)
    assert sw and sw["side"] == "LONG" and "Low" in sw["name"], sw
    assert sw["sl"] < 3620 + 0.01 and sw["entry"] == 3631, sw
    tps = _targets(levels, sw["entry"], "LONG")
    assert tps and tps[0] > sw["entry"], tps
    svg = render_chart([{"ts": base + i * 300, "o": 3650, "h": 3655, "l": 3645,
                         "c": 3652} for i in range(10)],
                       levels, sw, "test")
    assert svg and svg.startswith(b"<svg") and b"</svg>" in svg, "svg render"
    print("self-test OK: prev-day(Mon->Fri), prev-week, sessions, sweep, entry/SL/TP, svg.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--m5")
    ap.add_argument("--daily")
    ap.add_argument("--topic")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()

    if a.self_test:
        return self_test()
    if not (a.m5 and a.daily):
        print("need --m5 and --daily (or --self-test)")
        return 1
    title, text, (img, tags) = build_report(load_candles(a.m5), load_candles(a.daily))
    if title is None:
        print(text)
        return 1
    if a.dry_run or not a.topic:
        print(f"[{title}]  (chart: {'yes' if img else 'no'})\n{text}")
        if img:
            Path("gold.svg").write_bytes(img)
            print("gold.svg written")
        return 0
    status = send_ntfy(a.topic, title, text, img, tags)
    print(f"sent -> ntfy {status}: {title} ({'chart' if img else 'text'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
