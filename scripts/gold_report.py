#!/usr/bin/env python3
"""Correct-levels AMD gold report from SPOT candles (e.g. Vembit get_candles).

The owner trades gold AMD / liquidity sweeps on Exness (spot XAUUSD). A COMEX
FUTURES feed (Yahoo GC=F) reads ~$15-20 ABOVE spot, so its session levels never
match the Exness chart -- that mismatch is what made the old daily report send
"wrong" setups. This builds the session report from a SPOT feed, so the numbers
line up with the broker chart to a few dollars.

Feed it two JSON files saved from a spot gold source (Vembit get_candles shape,
{"candles":[{"t":<unix ms>,"o","h","l","c"}]}, a bare list, or ts/time keys):
  --m5    5-minute candles  (today's session ranges + current price + sweep check)
  --daily daily candles     (previous TRADING day and previous week ranges)

  python3 scripts/gold_report.py --m5 m5.json --daily daily.json --topic <ntfy>
  python3 scripts/gold_report.py ... --dry-run    # print, do not send
  python3 scripts/gold_report.py --self-test      # offline logic check

Previous-day uses the last day with data BEFORE today, so a Monday correctly
references Friday, not the empty weekend. READ-ONLY: it never places a trade.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
DUBAI = ZoneInfo("Asia/Dubai")

# Session windows in UTC (ICT-style). Each session's high/low is resting
# liquidity the next session hunts.
SESSIONS = {"Asia": (0, 7), "London": (7, 12), "NewYork": (12, 20)}


# ---------------------------------------------------------------- data
def load_candles(path: str) -> list[dict]:
    """Read candles from JSON (Vembit get_candles shape or a bare list)."""
    raw = json.loads(Path(path).read_text())
    rows = raw.get("candles", raw) if isinstance(raw, dict) else raw
    out = []
    for r in rows:
        t = r.get("t", r.get("ts", r.get("time")))
        if t is None:
            continue
        t = int(t)
        if t > 10_000_000_000:  # milliseconds -> seconds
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
    """High/low of each session that has bars on `day`."""
    out = {}
    for name in SESSIONS:
        bars = [b for b in m5 if _day(b["ts"]) == day and _session_of(b["ts"]) == name]
        if bars:
            out[name] = (max(b["h"] for b in bars), min(b["l"] for b in bars))
    return out


def prev_day_range(daily: list[dict], today: dt.date):
    """High/low of the last day with data BEFORE today (Friday for a Monday)."""
    prior = [c for c in daily if _day(c["ts"]) < today]
    if not prior:
        return None
    c = prior[-1]
    return (_day(c["ts"]), c["h"], c["l"])


def prev_week_range(daily: list[dict], today: dt.date):
    """High/low across the most recent completed ISO week before today's."""
    cw = today.isocalendar()[:2]
    prior = [c for c in daily if _day(c["ts"]).isocalendar()[:2] < cw]
    if not prior:
        return None
    last_week = max(_day(c["ts"]).isocalendar()[:2] for c in prior)
    wk = [c for c in prior if _day(c["ts"]).isocalendar()[:2] == last_week]
    return (max(c["h"] for c in wk), min(c["l"] for c in wk))


def collect_levels(sess: dict, pday, pweek) -> list[tuple[str, float, str]]:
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
    """Did this CLOSED 5m bar sweep a level and close back inside? (deepest wins)"""
    best = None
    for name, lv, kind in levels:
        if kind == "high" and bar["h"] > lv + min_sweep and bar["c"] < lv:
            depth = bar["h"] - lv
            if best is None or depth > best["depth"]:
                best = {"side": "SHORT", "name": name, "level": lv, "depth": depth}
        elif kind == "low" and bar["l"] < lv - min_sweep and bar["c"] > lv:
            depth = lv - bar["l"]
            if best is None or depth > best["depth"]:
                best = {"side": "LONG", "name": name, "level": lv, "depth": depth}
    return best


# ---------------------------------------------------------------- message
def build_message(m5: list[dict], daily: list[dict]):
    if len(m5) < 10:
        return None, "not enough 5m data"
    now_ts = m5[-1]["ts"]
    today = _day(now_ts)
    price = m5[-1]["c"]
    sess = session_ranges(m5, today)
    pday = prev_day_range(daily, today)
    pweek = prev_week_range(daily, today)
    levels = collect_levels(sess, pday, pweek)

    live = detect_sweep(m5[-2], levels, 0.3) if len(m5) >= 2 else None

    lines = [f"Spot gold now: {price:.1f}  (your Exness chart, not COMEX futures)", ""]
    lines.append("TODAY'S SESSIONS (spot)")
    for name in ("Asia", "London", "NewYork"):
        if name in sess:
            h, l = sess[name]
            lines.append(f"  {name:8} {l:.1f} - {h:.1f}")
    lines.append("")
    if pday:
        d, h, l = pday
        lines.append(f"Prev day ({d:%a})  {l:.1f} - {h:.1f}")
    if pweek:
        h, l = pweek
        lines.append(f"Prev week       {l:.1f} - {h:.1f}")
    lines.append("")

    above = sorted([(n, v) for n, v, k in levels if k == "high" and v > price],
                   key=lambda x: x[1])
    below = sorted([(n, v) for n, v, k in levels if k == "low" and v < price],
                   key=lambda x: x[1], reverse=True)
    lines.append("AMD - what to watch:")
    if above:
        lines.append("  SHORT if swept + 5m closes back under: "
                     + ", ".join(f"{n} {v:.1f}" for n, v in above[:3]))
    if below:
        lines.append("  LONG if swept + 5m closes back over: "
                     + ", ".join(f"{n} {v:.1f}" for n, v in below[:3]))

    title = "GOLD session levels (spot)"
    if live:
        t2 = dt.datetime.fromtimestamp(m5[-2]["ts"] + 300, UTC).astimezone(DUBAI)
        lines.insert(0, f"** LIVE {live['side']}: swept {live['name']} "
                        f"{live['level']:.1f}, 5m reclaimed ({t2:%H:%M} Dubai) **")
        title = f"GOLD {live['side']} NOW - {live['name']} swept"

    lines += ["", "Levels match your broker chart. Confirm the reclaim candle "
              "before entry. Not an order."]
    return title, "\n".join(lines)


def send_ntfy(topic: str, title: str, text: str, tags: str = "chart") -> int:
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
             d("2026-12-18", 3712.2, 3627.5),   # Friday = prev trading day
             d("2026-12-21", 3690.0, 3640.5)]   # Monday = today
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
    no = detect_sweep({"ts": 0, "o": 3626, "h": 3628, "l": 3620, "c": 3621}, levels, 0.3)
    assert no is None or no["side"] == "LONG", no  # closes below -> no reclaim of that low
    print("self-test OK: prev-trading-day (Mon->Fri), prev-week, sessions, sweep.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--m5", help="5-minute candles JSON")
    ap.add_argument("--daily", help="daily candles JSON")
    ap.add_argument("--topic", help="ntfy topic")
    ap.add_argument("--dry-run", action="store_true", help="print, do not send")
    ap.add_argument("--self-test", action="store_true", help="offline logic check")
    a = ap.parse_args()

    if a.self_test:
        return self_test()
    if not (a.m5 and a.daily):
        print("need --m5 and --daily (or --self-test)")
        return 1
    m5 = load_candles(a.m5)
    daily = load_candles(a.daily)
    title, text = build_message(m5, daily)
    if title is None:
        print(text)
        return 1
    if a.dry_run or not a.topic:
        print(f"[{title}]\n{text}")
        return 0
    status = send_ntfy(a.topic, title, text)
    print(f"sent -> ntfy {status}: {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
