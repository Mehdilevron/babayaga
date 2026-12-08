#!/usr/bin/env python3
"""Send market-scanner setups to the user's phone through ntfy (https://ntfy.sh).

Usage:
  python3 ntfy_notify.py --topic TOPIC --setups scan.json [--click URL] [--server https://ntfy.sh] [--dry-run] [--all]

Each run sends ONE notification: the full report. The user asked for everything
together, never one alert per trade. It holds every trade (side, grade, entry,
SL, TP1-TP3, sentiment, why, risk, cancel condition), what was removed and why,
sentiment for every tracked market, the watchlist, the track record and the
market view. Plain text with short lines and dividers; no Markdown, which the
iOS app does not render. ntfy turns messages over ~4 KB into a file attachment,
so the report sheds detail in steps (sentiment reasons, then risk lines, then
long reasons) until it fits. Tapping it opens the dashboard with the full
analysis. Priority is high when a trade is new, removed or a sentiment label
flipped, normal otherwise.

State (fingerprints and sentiment labels) is kept in the companion topic
"<TOPIC>-state", which ntfy caches for ~12h. The user does not subscribe to it.

The scan.json shape is documented in SKILL.md section 6a (see assets/latest-scan.json).
Only the standard library is used.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "market-scanner/1.2", "Content-Type": "application/json"}
LINE = "─" * 15
MAX_BYTES = 3900  # ntfy turns longer messages into a file attachment
CHECKS = (("trend", "Trend"), ("market", "Market"), ("level", "Level"), ("rr", "R:R 2+"), ("sentiment", "Sentiment"))


def fmt(x):
    if isinstance(x, (int, float)):
        return f"{x:.6f}".rstrip("0").rstrip(".")
    return str(x)


def fingerprint(s):
    return f"{s['symbol']}|{s['side'].upper()}|{fmt(s['entry'])}|{fmt(s['sl'])}"


def get_state(server, topic):
    """Return (fingerprints, sentiment labels) from <topic>-state."""
    url = f"{server}/{topic}-state/json?poll=1&since=12h"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
            lines = [l for l in r.read().decode().splitlines() if l.strip()]
        msgs = [m for m in (json.loads(l) for l in lines) if m.get("event") == "message"]
        if not msgs:
            return set(), {}
        st = json.loads(msgs[-1]["message"])
        return set(st.get("fps", [])), dict(st.get("sent", {}))
    except Exception as e:  # state is a convenience; never block alerts on it
        print(f"warn: could not read state: {e}", file=sys.stderr)
        return set(), {}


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


def grade(s):
    q = s.get("quality") or {}
    checks = q.get("checks") or {}
    passed = sum(1 for k, _ in CHECKS if checks.get(k))
    return q.get("grade", "-"), passed, checks


def first_sentence(text, limit=None):
    t = str(text or "").strip()
    for stop in (". ", "; "):
        if stop in t:
            t = t.split(stop, 1)[0] + "."
            break
    if limit and len(t) > limit:
        t = t[: limit - 1].rstrip() + "\u2026"
    return t


def trade_block(s, new, level):
    buy = s["side"].upper() == "BUY"
    g, passed, checks = grade(s)
    missing = [n for k, n in CHECKS if checks and not checks.get(k)]
    sen = s.get("sentiment") or {}
    e, sl = float(s["entry"]), float(s["sl"])
    head = f"{DOT['bull' if buy else 'bear']} {'BUY' if buy else 'SELL'} {s['symbol']}  \u00B7  Grade {g}" + ("  \U0001F195" if new else "")
    tps = s.get("tp", [])
    rows = [head,
            f"Entry {fmt(s['entry'])}  |  SL {fmt(s['sl'])}  ({abs(sl - e) / e * 100:.1f}% risk)",
            "  \u00B7  ".join(f"TP{i + 1} {fmt(t)}" for i, t in enumerate(tps))]
    info = []
    if sen:
        info.append(f"{sen.get('label', '')} {sen.get('score', '')}")
    if missing:
        info.append("Fails: " + ", ".join(missing))
    if info:
        rows.append("Sentiment: " + "  \u00B7  ".join(info))
    why = s.get("reason", "")
    rows.append(f"\u2705 Why: {first_sentence(why, 110) if level >= 3 else why}")
    risk = (s.get("analysis") or {}).get("risk")
    if risk and level < 2:
        rows.append(f"\u26A0\uFE0F Risk: {first_sentence(risk)}")
    rows.append(f"\U0001F6AB Cancel if: {s.get('invalid', '')}")
    return rows


def report(d, topic, click, new_fps, dropped, prev_sent):
    """One notification with everything: trades, sentiment, removals, watchlist, record, market."""
    setups = sorted(d.get("setups", []), key=lambda s: (grade(s)[0], -grade(s)[1]))
    removed = d.get("removed") or [{"symbol": x.split()[0], "side": x.split()[1], "why": ""} for x in sorted(dropped)]
    changed = [f"{m['symbol']} {prev_sent[m['symbol']]} \u2192 {m.get('label', '')}" for m in d.get("sentiment", [])
               if prev_sent.get(m["symbol"]) not in (None, m.get("label", ""))]

    def build(level):
        rows = []
        for s in setups:
            rows += trade_block(s, fingerprint(s) in new_fps, level) + [""]
        if not setups:
            rows += ["No trade passes the filters this hour.", "Standing aside is a position.", ""]
        if removed:
            rows += [LINE, "\U0001F5D1 REMOVED"]
            rows += [f"\u2022 {r['side']} {r['symbol']}" + (f": {r['why']}" if r.get("why") else "") for r in removed]
        sent = d.get("sentiment", [])
        if sent:
            rows += [LINE, "\U0001F321 SENTIMENT  (0 bearish, 100 bullish)"]
            if changed:
                rows.append("\U0001F504 Changed: " + "; ".join(changed))
            if level == 0:
                rows += [f"{DOT[kind(m.get('label'))]} {m['symbol']} {m.get('score', '-')}: {first_sentence(m.get('why', ''))}" for m in sent]
            else:
                for k in ("bull", "neu", "bear"):
                    grp = [f"{m['symbol']} {m.get('score', '-')}" for m in sent if kind(m.get("label")) == k]
                    if grp:
                        rows.append(f"{DOT[k]} " + "  \u00B7  ".join(grp))
        if d.get("watchlist"):
            rows += [LINE, "\U0001F440 WATCHLIST"] + [f"\u2022 {w}" for w in d["watchlist"][:5]]
        tr = d.get("track_record")
        if tr:
            rows += [LINE, "\U0001F4D2 TRACK RECORD"] + ([tr] if isinstance(tr, str) else list(tr))
        if d.get("regime") or d.get("next_event"):
            rows += [LINE, "\U0001F30D MARKET"]
            if d.get("regime"):
                rows.append(d["regime"])
            if d.get("next_event"):
                rows.append(f"\u23F0 Next: {d['next_event']}")
        rows += ["", "Tap for the full chart, news and plan for each trade."]
        return "\n".join(rows).strip()

    for level in range(4):
        msg = build(level)
        if len(msg.encode()) <= MAX_BYTES:
            break
    while len(msg.encode()) > MAX_BYTES:  # last resort: trim the tail
        msg = msg[:-50]
    n = len(setups)
    title = (f"Report {str(d.get('scan_time', '')).split(' ', 1)[-1]}  \u00B7  {n} trade{'s' if n != 1 else ''}"
             + (f"  \u00B7  {len(new_fps)} new" if new_fps else ""))
    prio = 4 if (new_fps or removed or changed) else 3
    p = {"topic": topic, "title": title, "message": msg, "tags": ["bar_chart"], "priority": prio}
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
    ap.add_argument("--all", action="store_true", help="ignore saved state (nothing is marked new)")
    a = ap.parse_args()

    with open(a.setups, encoding="utf-8") as f:
        d = json.load(f)
    prev, prev_sent = (None, {}) if a.all else get_state(a.server, a.topic)
    cur = {fingerprint(s): s for s in d.get("setups", [])}
    new_fps = set() if prev is None else {fp for fp in cur if fp not in prev}
    pair = lambda fp: " ".join(fp.split("|")[:2])
    dropped = set() if prev is None else {pair(fp) for fp in prev} - {pair(fp) for fp in cur}
    cur_sent = {m["symbol"]: m.get("label", "") for m in d.get("sentiment", [])}

    msg = report(d, a.topic, a.click, new_fps, dropped, prev_sent)
    ok = publish(a.server, msg, a.dry_run)
    if not a.dry_run:
        publish(a.server, {"topic": f"{a.topic}-state", "priority": 1,
                           "message": json.dumps({"fps": sorted(cur), "sent": cur_sent})}, False)
    print(f"sent 1 report ({len(msg['message'].encode())} bytes, {len(cur)} trades, {len(new_fps)} new); "
          f"dropped={sorted(dropped)}; ok={ok}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
