#!/usr/bin/env python3
"""Send market-scanner setups to the user's phone through ntfy (https://ntfy.sh).

Usage:
  python3 ntfy_notify.py --topic TOPIC --setups setups.json [--click URL] [--server https://ntfy.sh] [--dry-run] [--all]

What it sends each run:
  * one HIGH-priority card per setup that is NEW or CHANGED since the last run:
    green circle for BUY, red circle for SELL, with entry/SL/TPs, R:R, size, reason,
    invalidation and confidence. Unchanged setups are not re-sent (no spam).
  * one LOW-priority summary of all active setups (always), so the hourly
    analysis arrives quietly even when nothing changed.
State (fingerprints of the last run) is kept in the companion topic
"<TOPIC>-state", which ntfy caches for ~12h. The user does not subscribe to it.

setups.json shape:
{
  "scan_time": "2026-12-08 13:00 UTC",
  "regime": "BTC relief rally inside downtrend; Fed hike Wed",
  "next_event": "FOMC Wed 19:00 UTC",
  "setups": [
    {"symbol": "BCHUSD", "side": "BUY", "type": "limit", "entry": 186.0, "sl": 182.8,
     "tp": [193.5, 197.5], "rr": [2.3, 3.6], "size_per_10": "0.62 lots",
     "reason": "Strongest major, +28% off Dec 5 low; buy pullback into breakout base",
     "invalid": "4h close < 183.6", "confidence": "Likely"}
  ],
  "watchlist": ["BTCUSD long only > 48,800 4h close"]
}
Only the standard library is used.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "market-scanner/1.0", "Content-Type": "application/json"}


def fmt(x):
    if isinstance(x, (int, float)):
        s = f"{x:.6f}".rstrip("0").rstrip(".")
        return s
    return str(x)


def fingerprint(s):
    return f"{s['symbol']}|{s['side'].upper()}|{fmt(s['entry'])}|{fmt(s['sl'])}"


def get_state(server, topic):
    url = f"{server}/{topic}-state/json?poll=1&since=12h"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
            lines = [l for l in r.read().decode().splitlines() if l.strip()]
        msgs = [json.loads(l) for l in lines]
        msgs = [m for m in msgs if m.get("event") == "message"]
        if not msgs:
            return set()
        return set(json.loads(msgs[-1]["message"]).get("fps", []))
    except Exception as e:  # state is a convenience; never block alerts on it
        print(f"warn: could not read state: {e}", file=sys.stderr)
        return set()


def publish(server, payload, dry):
    if dry:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return True
    data = json.dumps(payload).encode()
    # ntfy.sh rate-limits bursts per IP (HTTP 429): pace every post and back off on 429.
    for wait in (0, 6, 15, 30, 60):
        time.sleep(wait or 2)
        req = urllib.request.Request(server, data=data, headers=UA, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return 200 <= r.status < 300
        except urllib.error.HTTPError as e:
            if e.code != 429:
                print(f"error: ntfy answered {e.code}", file=sys.stderr)
                return False
    print("error: ntfy kept answering 429 (rate limited)", file=sys.stderr)
    return False


def card(s, topic, click):
    buy = s["side"].upper() == "BUY"
    tps = " / ".join(fmt(t) for t in s.get("tp", []))
    rr = " / ".join(fmt(r) for r in s.get("rr", []))
    lines = [
        f"Entry: {fmt(s['entry'])} ({s.get('type', 'limit')})",
        f"Stop loss: {fmt(s['sl'])}",
        f"Take profit: {tps}",
        f"R:R  {rr}" + (f"   |   Size per $10 risk: {s['size_per_10']}" if s.get("size_per_10") else ""),
        "",
        f"WHY: {s.get('reason', '')}",
        f"INVALID IF: {s.get('invalid', '')}",
        f"Confidence: {s.get('confidence', '')}",
    ]
    p = {
        "topic": topic,
        "title": f"{'BUY' if buy else 'SELL'} {s['symbol']} @ {fmt(s['entry'])}",
        "message": "\n".join(lines),
        "tags": ["green_circle", "chart_with_upwards_trend"] if buy else ["red_circle", "chart_with_downwards_trend"],
        "priority": 4,
    }
    if click:
        p["click"] = click
    return p


def summary(d, topic, click, new_count, dropped):
    rows = []
    for s in d.get("setups", []):
        dot = "\U0001F7E2" if s["side"].upper() == "BUY" else "\U0001F534"
        tp1 = fmt(s["tp"][0]) if s.get("tp") else "-"
        rows.append(f"{dot} {s['side'].upper()} {s['symbol']}  {fmt(s['entry'])} / SL {fmt(s['sl'])} / TP {tp1}")
    if not rows:
        rows.append("No setup passes the filters this hour. Stand aside.")
    if dropped:
        rows.append("")
        rows.append("Removed since last scan: " + ", ".join(sorted(dropped)))
    if d.get("watchlist"):
        rows.append("")
        rows.append("Watch: " + " | ".join(d["watchlist"][:4]))
    if d.get("regime"):
        rows.append("")
        rows.append("Regime: " + d["regime"])
    if d.get("next_event"):
        rows.append("Next event: " + d["next_event"])
    p = {
        "topic": topic,
        "title": f"Scan {d.get('scan_time', '')}: {len(d.get('setups', []))} setups, {new_count} new",
        "message": "\n".join(rows),
        "tags": ["bar_chart"],
        "priority": 2,
    }
    if click:
        p["click"] = click
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--setups", required=True)
    ap.add_argument("--click", default="")
    ap.add_argument("--server", default="https://ntfy.sh")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--all", action="store_true", help="send every setup card, even unchanged ones")
    a = ap.parse_args()

    with open(a.setups, encoding="utf-8") as f:
        d = json.load(f)
    prev = set() if a.all else get_state(a.server, a.topic)
    cur = {fingerprint(s): s for s in d.get("setups", [])}
    new = [s for fp, s in cur.items() if fp not in prev]
    prev_syms = {fp.split("|")[0] + " " + fp.split("|")[1] for fp in prev}
    cur_syms = {fp.split("|")[0] + " " + fp.split("|")[1] for fp in cur}
    dropped = prev_syms - cur_syms

    ok = True
    for s in new:
        ok &= publish(a.server, card(s, a.topic, a.click), a.dry_run)
    ok &= publish(a.server, summary(d, a.topic, a.click, len(new), dropped), a.dry_run)
    if not a.dry_run:
        publish(a.server, {"topic": f"{a.topic}-state", "message": json.dumps({"fps": sorted(cur)}), "priority": 1}, False)
    print(f"sent {len(new)} new card(s) + summary; dropped={sorted(dropped)}; ok={ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
