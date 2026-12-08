#!/usr/bin/env python3
"""Send market-scanner setups to the user's phone through ntfy (https://ntfy.sh).

Usage:
  python3 ntfy_notify.py --topic TOPIC --setups scan.json [--click URL] [--server https://ntfy.sh] [--dry-run] [--all]

What it sends each run (plain text laid out for a phone screen: short lines,
one block per item, dividers between sections; no Markdown, which the iOS app
does not render):
  * one HIGH-priority card per setup that is NEW or CHANGED since the last run:
    entry, stop, TP1/TP2/TP3 with R multiples, sentiment, quality grade with the
    five checks, size, the full "why take it" breakdown and the cancel condition.
    Unchanged setups are not re-sent.
  * one LOW-priority summary every run: one 4-line block per setup, what was
    removed and why, the watchlist, the track record and the market regime.
  * one sentiment report when any label changed, or every 4 hours.
State (fingerprints, sentiment labels, last report time) is kept in the companion
topic "<TOPIC>-state", which ntfy caches for ~12h. The user does not subscribe to it.

The scan.json shape is documented in SKILL.md section 6a (see assets/latest-scan.json).
Only the standard library is used.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "market-scanner/1.1", "Content-Type": "application/json"}
LINE = "─" * 15
DIGEST_EVERY = 4 * 3600
YES, NO = "\u2705", "\u2B1C"
CHECKS = (("trend", "Trend"), ("market", "Market"), ("level", "Level"), ("rr", "R:R 2+"), ("sentiment", "Sentiment"))


def fmt(x):
    if isinstance(x, (int, float)):
        return f"{x:.6f}".rstrip("0").rstrip(".")
    return str(x)


def fingerprint(s):
    return f"{s['symbol']}|{s['side'].upper()}|{fmt(s['entry'])}|{fmt(s['sl'])}"


def get_state(server, topic):
    """Return (fingerprints, sentiment labels, last report time) from <topic>-state."""
    url = f"{server}/{topic}-state/json?poll=1&since=12h"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
            lines = [l for l in r.read().decode().splitlines() if l.strip()]
        msgs = [m for m in (json.loads(l) for l in lines) if m.get("event") == "message"]
        if not msgs:
            return set(), {}, 0
        st = json.loads(msgs[-1]["message"])
        return set(st.get("fps", [])), dict(st.get("sent", {})), float(st.get("dig", 0))
    except Exception as e:  # state is a convenience; never block alerts on it
        print(f"warn: could not read state: {e}", file=sys.stderr)
        return set(), {}, 0


def publish(server, payload, dry):
    if dry:
        print(f"\n=== {payload.get('title', '(state)')} ===\n{payload['message']}")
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


def kind(label):
    l = str(label).lower()
    return "bull" if l.startswith("bull") else "bear" if l.startswith("bear") else "neu"


DOT = {"bull": "\U0001F7E2", "bear": "\U0001F534", "neu": "⚪"}
SQ = {"bull": "\U0001F7E9", "bear": "\U0001F7E5", "neu": "\U0001F7E8"}


def bar(score, label):
    try:
        n = max(0, min(10, round(float(score) / 10)))
    except (TypeError, ValueError):
        n = 5
    return SQ[kind(label)] * n + "⬜" * (10 - n)


def grade(s):
    q = s.get("quality") or {}
    checks = q.get("checks") or {}
    passed = sum(1 for k, _ in CHECKS if checks.get(k))
    return q.get("grade", "-"), passed, checks


def base(topic, click, title, message, tags, priority):
    p = {"topic": topic, "title": title, "message": message[:3900], "tags": tags, "priority": priority}
    if click:
        p["click"] = click
    return p


def card(s, topic, click):
    buy = s["side"].upper() == "BUY"
    e, sl = float(s["entry"]), float(s["sl"])
    tp, rr = s.get("tp", []), s.get("rr", [])
    g, passed, checks = grade(s)
    sen = s.get("sentiment") or {}
    a = s.get("analysis") or {}
    risk_pct = abs(sl - e) / e * 100
    lines = [f"\U0001F3AF Entry: {fmt(s['entry'])} ({s.get('type', 'limit')})",
             f"\U0001F6D1 Stop: {fmt(s['sl'])} (risk {risk_pct:.1f}%)"]
    for i, t in enumerate(tp):
        r = f" ({fmt(rr[i])}R)" if i < len(rr) else ""
        lines.append(f"\U0001F4B0 TP{i + 1}: {fmt(t)}{r}")
    lines.append(LINE)
    if sen:
        lines.append(f"\U0001F321 Sentiment: {DOT[kind(sen.get('label'))]} {sen.get('label', '')} {sen.get('score', '-')}/100")
    if checks:
        lines.append(f"⭐ Grade {g}: {passed} of 5 checks")
        ticks = [f"{YES if checks.get(k) else NO} {n}" for k, n in CHECKS]
        lines += ["   ".join(ticks[:3]), "   ".join(ticks[3:])]
    if s.get("size_per_10"):
        lines.append(f"\U0001F4B5 Size: {s['size_per_10']} per $10 risk")
    lines += [LINE, "\U0001F4A1 WHY TAKE IT", s.get("reason", "")]
    for key, icon, name in (("chart", "\U0001F4C8", "Chart"), ("news", "\U0001F4F0", "News"),
                            ("sentiment", "\U0001F9ED", "Sentiment"), ("risk", "⚠️", "Risk"),
                            ("plan", "\U0001F4CB", "Plan")):
        if a.get(key):
            lines += ["", f"{icon} {name}", a[key]]
    lines += [LINE, f"\U0001F6AB Cancel if: {s.get('invalid', '')}", f"\U0001F50E Confidence: {s.get('confidence', '')}"]
    title = f"{'BUY' if buy else 'SELL'} {s['symbol']}  ·  Grade {g}"
    tags = ["green_circle"] if buy else ["red_circle"]
    return base(topic, click, title, "\n".join(lines), tags, 4)


def summary(d, topic, click, new_fps, dropped):
    rows = []
    for s in d.get("setups", []):
        buy = s["side"].upper() == "BUY"
        g, _, _ = grade(s)
        sen = s.get("sentiment") or {}
        new = "  \U0001F195" if fingerprint(s) in new_fps else ""
        rows += [f"{DOT['bull' if buy else 'bear']} {'BUY' if buy else 'SELL'} {s['symbol']}  ·  Grade {g}{new}",
                 f"Entry {fmt(s['entry'])}  |  SL {fmt(s['sl'])}",
                 "TP " + "  /  ".join(fmt(t) for t in s.get("tp", []))]
        if sen:
            rows.append(f"Sentiment: {sen.get('label', '')} {sen.get('score', '')}")
        rows.append("")
    if not d.get("setups"):
        rows += ["No setup passes the filters this hour.", "Standing aside is a position.", ""]
    removed = d.get("removed") or [{"symbol": x.split()[0], "side": x.split()[1], "why": ""} for x in sorted(dropped)]
    if removed:
        rows += [LINE, "\U0001F5D1 REMOVED"]
        rows += [f"• {r['side']} {r['symbol']}" + (f": {r['why']}" if r.get("why") else "") for r in removed]
    if d.get("watchlist"):
        rows += [LINE, "\U0001F440 WATCHLIST"] + [f"• {w}" for w in d["watchlist"][:5]]
    tr = d.get("track_record")
    if tr:
        rows += [LINE, "\U0001F4D2 TRACK RECORD"] + ([tr] if isinstance(tr, str) else list(tr))
    if d.get("regime") or d.get("next_event"):
        rows += [LINE, "\U0001F30D MARKET"]
        if d.get("regime"):
            rows.append(d["regime"])
        if d.get("next_event"):
            rows.append(f"⏰ Next: {d['next_event']}")
    n = len(d.get("setups", []))
    title = f"Scan {str(d.get('scan_time', '')).split(' ', 1)[-1]}  ·  {n} setup{'s' if n != 1 else ''}, {len(new_fps)} new"
    return base(topic, click, title, "\n".join(rows).strip(), ["bar_chart"], 2)


def sentiment_digest(d, topic, click, prev_sent):
    rows, changed = [], []
    for m in d.get("sentiment", []):
        lab = m.get("label", "")
        if prev_sent.get(m["symbol"]) not in (None, lab):
            changed.append(f"• {m['symbol']}: {prev_sent[m['symbol']]} → {lab}")
        rows += [f"{DOT[kind(lab)]} {m['symbol']}  ·  {lab} {m.get('score', '-')}",
                 bar(m.get("score"), lab), m.get("why", ""), ""]
    if changed:
        rows = ["\U0001F504 CHANGED"] + changed + [LINE] + rows
    title = f"Market sentiment  ·  {str(d.get('scan_time', '')).split(' ', 1)[-1]}"
    return base(topic, click, title, "\n".join(rows).strip(), ["thermometer"], 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--setups", required=True)
    ap.add_argument("--click", default="")
    ap.add_argument("--server", default="https://ntfy.sh")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--all", action="store_true", help="send every setup card and the sentiment report")
    a = ap.parse_args()

    with open(a.setups, encoding="utf-8") as f:
        d = json.load(f)
    prev, prev_sent, last_dig = (set(), {}, 0) if a.all else get_state(a.server, a.topic)
    cur = {fingerprint(s): s for s in d.get("setups", [])}
    new_fps = [fp for fp in cur if fp not in prev]
    pair = lambda fp: " ".join(fp.split("|")[:2])
    dropped = {pair(fp) for fp in prev} - {pair(fp) for fp in cur}
    cur_sent = {m["symbol"]: m.get("label", "") for m in d.get("sentiment", [])}
    now = time.time()
    send_dig = bool(cur_sent) and (a.all or cur_sent != prev_sent or now - last_dig >= DIGEST_EVERY)

    ok = True
    for fp in new_fps:
        ok &= publish(a.server, card(cur[fp], a.topic, a.click), a.dry_run)
    ok &= publish(a.server, summary(d, a.topic, a.click, set() if a.all else set(new_fps), dropped), a.dry_run)
    if send_dig:
        ok &= publish(a.server, sentiment_digest(d, a.topic, a.click, prev_sent), a.dry_run)
        last_dig = now
    if not a.dry_run:
        publish(a.server, {"topic": f"{a.topic}-state", "priority": 1,
                           "message": json.dumps({"fps": sorted(cur), "sent": cur_sent, "dig": last_dig})}, False)
    print(f"sent {len(new_fps)} new card(s) + summary{' + sentiment' if send_dig else ''}; "
          f"dropped={sorted(dropped)}; ok={ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
