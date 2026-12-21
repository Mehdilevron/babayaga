"""Live gold sweep-reclaim alerter — pings the moment an entry triggers.

The AMD / liquidity-sweep method the owner trades: price runs past a key level
(a session or day high/low = resting liquidity), then a 5-minute candle closes
back INSIDE the level. That reclaim is the entry. A once-a-day report can't
catch it — the sweep happens hours later. This watches gold on 5m bars and
sends an ntfy alert the instant a sweep+reclaim prints, with entry, stop and
target already worked out.

    python3 scripts/gold_sweep_alert.py --topic claude-mt5-alerts-7f3k2
    python3 scripts/gold_sweep_alert.py --topic ... --loop 60   # check each minute
    python3 scripts/gold_sweep_alert.py --topic ... --test      # send a test ping
    python3 scripts/gold_sweep_alert.py --self-test             # verify the logic offline

Run it every ~1-5 minutes (a VPS task, or a loop). It evaluates the most
recently CLOSED 5m bars and de-dupes via a small state file, so each real setup
alerts once. Price feed defaults to your **Exness MT5** terminal (XAUUSD — the
exact price you trade), so the levels match your broker chart to the cent.
(--source yahoo is a COMEX-futures fallback, ~$10 off — not for live entries.)
READ-ONLY: it never places a trade — it tells you when YOUR setup is live.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

# Allow "python3 scripts/gold_sweep_alert.py" to import the babayaga package
# (used by the MT5 feed) without installing it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

UTC = dt.timezone.utc
DUBAI = ZoneInfo("Asia/Dubai")

# Session windows in UTC (ICT-style). Each session's high/low is liquidity the
# NEXT session hunts; price sweeping one then reclaiming is the setup.
SESSIONS = {
    "Asia":   (0, 7),    # 00:00-07:00 UTC (Tokyo/Sydney)
    "London": (7, 12),   # 07:00-12:00 UTC
    "NewYork": (12, 20),  # 12:00-20:00 UTC
}


# ---------------------------------------------------------------- data
def fetch_5m_mt5(symbol: str = "XAU/USD", suffix: str = "", bars: int = 1500) -> list[dict]:
    """5-minute candles straight from the Exness MT5 terminal (the price you
    actually trade). Requires MetaTrader5 + a logged-in terminal (the VPS).

    MT5 stamps bars in the BROKER'S server time, not UTC. We detect the offset
    from the newest bar vs real now and shift to true UTC, so the session
    windows below line up correctly whatever Exness's server timezone is.
    """
    import os
    from babayaga.integration.exness import load_mt5, to_mt5_symbol

    mt5 = load_mt5()
    login = os.environ.get("EXNESS_LOGIN")
    pw = os.environ.get("EXNESS_PASSWORD")
    srv = os.environ.get("EXNESS_SERVER")
    ok = (mt5.initialize(login=int(login), password=pw, server=srv)
          if (login and pw and srv) else mt5.initialize())
    if not ok:
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}. Open "
                           "MetaTrader 5, log into Exness, enable Algo Trading.")
    sym = to_mt5_symbol(symbol, suffix)
    sel = getattr(mt5, "symbol_select", None)
    if sel:
        sel(sym, True)
    tf = getattr(mt5, "TIMEFRAME_M5", 5)
    rates = mt5.copy_rates_from_pos(sym, tf, 0, bars)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"No MT5 data for {sym}. Check the symbol/suffix "
                           f"(e.g. XAUUSDm) is in Market Watch.")
    out = [{"ts": int(r["time"]), "o": float(r["open"]), "h": float(r["high"]),
            "l": float(r["low"]), "c": float(r["close"])} for r in rates]
    out.sort(key=lambda b: b["ts"])
    # Normalise broker server time -> UTC (offset rounded to the nearest hour).
    offset_h = round((out[-1]["ts"] - time.time()) / 3600.0)
    if offset_h:
        for b in out:
            b["ts"] -= offset_h * 3600
    return out


def fetch_5m_yahoo(symbol: str = "GC=F", days: int = 5) -> list[dict]:
    """Yahoo 5-minute candles (COMEX gold FUTURES) -> oldest first. FALLBACK
    ONLY: this is ~$8-12 away from Exness spot XAUUSD, so levels will not match
    your broker chart. Use --source mt5 for real trading."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?interval=5m&range={days}d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
        data = json.load(r)
    res = data["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        out.append({"ts": int(t), "o": o, "h": h, "l": l, "c": c})
    out.sort(key=lambda b: b["ts"])
    return out


def fetch_5m_file(path: str) -> list[dict]:
    """Read 5m candles from a JSON file (e.g. saved from Vembit get_candles).

    Accepts either a list of candles or {"candles":[...]}, where each candle is
    {t|ts|time: <unix ms or s>, o, h, l, c}. Timestamps in ms are converted to
    seconds. Oldest-first after sorting. Lets a no-VPS cloud Routine feed in a
    spot gold feed (Vembit/TradingView-style) that's close to Exness.
    """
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


def fetch_5m(source: str = "mt5", symbol: str = "XAU/USD", suffix: str = "",
             candles_file: str = "") -> list[dict]:
    """Dispatch to the chosen price feed. Default MT5 = your Exness execution."""
    if source == "mt5":
        return fetch_5m_mt5(symbol, suffix)
    if source == "yahoo":
        return fetch_5m_yahoo()
    if source == "file":
        return fetch_5m_file(candles_file)
    raise ValueError(f"unknown source {source!r} (use 'mt5', 'yahoo' or 'file')")


# ---------------------------------------------------------------- levels
def _day(ts: int) -> dt.date:
    return dt.datetime.fromtimestamp(ts, UTC).date()


def _session_of(ts: int) -> str | None:
    hr = dt.datetime.fromtimestamp(ts, UTC).hour
    for name, (a, b) in SESSIONS.items():
        if a <= hr < b:
            return name
    return None


def key_levels(bars: list[dict], now_ts: int) -> list[tuple[str, float, str]]:
    """Resting-liquidity levels to watch: prior day/week high-low and the most
    recent COMPLETED session highs/lows (the pools the next session sweeps).
    Each is tagged 'high' (buy-side, swept for shorts) or 'low' (sell-side)."""
    today = _day(now_ts)
    levels: list[tuple[str, float, str]] = []

    # Prior day high/low (the full UTC day before today).
    prev_day = today - dt.timedelta(days=1)
    pd = [b for b in bars if _day(b["ts"]) == prev_day]
    if pd:
        levels.append(("Prev-Day High", max(b["h"] for b in pd), "high"))
        levels.append(("Prev-Day Low", min(b["l"] for b in pd), "low"))

    # Prior week high/low (last 7 days before today).
    wk = [b for b in bars if prev_day - dt.timedelta(days=6) <= _day(b["ts"]) <= prev_day]
    if wk:
        levels.append(("Prev-Week High", max(b["h"] for b in wk), "high"))
        levels.append(("Prev-Week Low", min(b["l"] for b in wk), "low"))

    # Most recent COMPLETED session of each type (today's if finished, else
    # yesterday's). These are the session pools the current session hunts.
    now_hr = dt.datetime.fromtimestamp(now_ts, UTC).hour
    for name, (a, b) in SESSIONS.items():
        done_today = now_hr >= b
        sday = today if done_today else today - dt.timedelta(days=1)
        sb = [x for x in bars if _day(x["ts"]) == sday and _session_of(x["ts"]) == name]
        if sb:
            levels.append((f"{name} High", max(x["h"] for x in sb), "high"))
            levels.append((f"{name} Low", min(x["l"] for x in sb), "low"))
    return levels


# ---------------------------------------------------------------- detection
def detect_sweep(bar: dict, levels: list[tuple[str, float, str]], min_sweep: float
                 ) -> dict | None:
    """Did this CLOSED 5m bar sweep a level and close back inside?

    A 'high' level is buy-side liquidity: high pierces it by >= min_sweep and the
    close comes back BELOW -> SHORT. A 'low' level is sell-side: low pierces it
    and close comes back ABOVE -> LONG. Picks the deepest sweep.
    """
    best = None
    for name, lv, kind in levels:
        if kind == "high" and bar["h"] > lv + min_sweep and bar["c"] < lv:
            depth = bar["h"] - lv
            if best is None or depth > best["depth"]:
                best = {"side": "SHORT", "level_name": name, "level": lv, "depth": depth}
        elif kind == "low" and bar["l"] < lv - min_sweep and bar["c"] > lv:
            depth = lv - bar["l"]
            if best is None or depth > best["depth"]:
                best = {"side": "LONG", "level_name": name, "level": lv, "depth": depth}
    if best is None:
        return None
    entry = bar["c"]
    prices = [lv for _, lv, _ in levels]
    if best["side"] == "SHORT":
        stop = bar["h"] + 0.1
        below = [lv for lv in prices if lv < entry - 0.1]
        target = max(below) if below else entry - 2 * (stop - entry)
    else:
        stop = bar["l"] - 0.1
        above = [lv for lv in prices if lv > entry + 0.1]
        target = min(above) if above else entry + 2 * (entry - stop)
    risk = abs(entry - stop)
    rr = abs(target - entry) / risk if risk else 0.0
    best.update(entry=entry, stop=stop, target=target, rr=rr, bar_ts=bar["ts"])
    return best


# ---------------------------------------------------------------- alert
def build_message(sig: dict) -> tuple[str, str]:
    t = dt.datetime.fromtimestamp(sig["bar_ts"] + 300, UTC)
    tl = t.astimezone(DUBAI)
    title = f"GOLD {sig['side']} — swept {sig['level_name']}"
    text = (
        f"Gold swept {sig['level_name']} {sig['level']:.1f} and the 5m closed "
        f"back {'under' if sig['side']=='SHORT' else 'over'} it -> {sig['side']}.\n"
        f"  entry  {sig['entry']:.1f}\n"
        f"  stop   {sig['stop']:.1f}  (beyond the sweep)\n"
        f"  target {sig['target']:.1f}\n"
        f"  R:R    {sig['rr']:.1f}\n"
        f"bar close {t:%H:%M} UTC ({tl:%H:%M} Dubai)\n"
        f"Confirm on your chart before entry. Not an order — your setup is live."
    )
    return title, text


def send_ntfy(topic: str, title: str, text: str, tags: str = "dart,chart") -> int:
    body = json.dumps({"topic": topic, "title": title, "message": text,
                       "tags": tags.split(","), "priority": 4}).encode()
    req = urllib.request.Request("https://ntfy.sh/", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310
        return r.status


# ---------------------------------------------------------------- run
def run_once(topic: str, *, min_sweep: float, max_age_min: float, state_path: str,
             dry_run: bool, lookback: int = 2, source: str = "mt5",
             symbol: str = "XAU/USD", suffix: str = "", candles_file: str = "") -> str:
    bars = fetch_5m(source, symbol, suffix, candles_file)
    if len(bars) < 20:
        return "not enough data"
    now_ts = int(time.time())
    # Scan the last `lookback` CLOSED bars (index -2 is the newest closed; -1 is
    # still forming), so a slower runner doesn't miss a sweep between checks.
    closed = bars[:-1]
    sp = Path(state_path)
    try:
        seen = set(json.loads(sp.read_text()).get("seen", [])) if sp.exists() else set()
    except Exception:
        seen = set()

    newest_msg = "no sweep on the recent bars"
    for bar in closed[-lookback:]:
        age_min = (now_ts - (bar["ts"] + 300)) / 60.0
        if age_min > max_age_min:
            newest_msg = f"last closed bar {age_min:.0f}m old (market quiet/closed)"
            continue
        levels = key_levels(bars, bar["ts"])
        sig = detect_sweep(bar, levels, min_sweep)
        if not sig:
            newest_msg = f"no sweep on the {bar['ts']} bar ({len(levels)} levels)"
            continue
        key = f"{sig['bar_ts']}:{sig['level_name']}:{sig['side']}"
        if key in seen:
            newest_msg = "already alerted this setup"
            continue
        title, text = build_message(sig)
        if dry_run:
            print(f"[dry-run] {title}\n{text}")
            status = 0
        else:
            status = send_ntfy(topic, title, text)
        seen.add(key)
        try:
            sp.write_text(json.dumps({"seen": sorted(seen)[-50:]}))
        except Exception:
            pass
        newest_msg = f"ALERT {sig['side']} {sig['level_name']} -> ntfy {status}"
    return newest_msg


def self_test() -> int:
    """Verify sweep detection on crafted bars (no network)."""
    levels = [("Prev-Day High", 3707.0, "high"), ("Prev-Day Low", 3666.9, "low")]
    short_bar = {"ts": 0, "o": 3705, "h": 3709.5, "l": 3704, "c": 3703.0}
    s = detect_sweep(short_bar, levels, 0.2)
    assert s and s["side"] == "SHORT" and s["level_name"] == "Prev-Day High", s
    assert s["stop"] > short_bar["h"] and s["entry"] == 3703.0
    long_bar = {"ts": 0, "o": 3668, "h": 3669, "l": 3664.0, "c": 3669.5}
    lo = detect_sweep(long_bar, levels, 0.2)
    assert lo and lo["side"] == "LONG" and lo["level_name"] == "Prev-Day Low", lo
    # A bar that pierces but does NOT close back inside is not a setup.
    no = {"ts": 0, "o": 3706, "h": 3710, "l": 3705, "c": 3709.0}  # closed above
    assert detect_sweep(no, levels, 0.2) is None
    # A tiny poke below min_sweep is ignored.
    tiny = {"ts": 0, "o": 3706, "h": 3707.1, "l": 3705, "c": 3706.0}
    assert detect_sweep(tiny, levels, 0.2) is None
    print("self-test OK: sweep+reclaim detected, non-reclaim and noise rejected.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--topic", help="ntfy topic to alert (e.g. claude-mt5-alerts-7f3k2)")
    ap.add_argument("--loop", type=float, default=0.0,
                    help="seconds between checks; 0 = run once and exit")
    ap.add_argument("--min-sweep", type=float, default=0.3,
                    help="min $ a level must be pierced to count as a sweep")
    ap.add_argument("--max-age", type=float, default=7.0,
                    help="skip if the last closed bar is older than this (minutes)")
    ap.add_argument("--lookback", type=int, default=2,
                    help="how many recent closed 5m bars to scan each run")
    ap.add_argument("--state", default="/tmp/gold_sweep_state.json",
                    help="dedupe state file")
    ap.add_argument("--source", default="mt5", choices=("mt5", "yahoo", "file"),
                    help="price feed: 'mt5' = your Exness terminal (exact, default); "
                         "'yahoo' = COMEX futures fallback (~$10 off); 'file' = a saved "
                         "candles JSON (e.g. Vembit spot gold, for a no-VPS cloud run)")
    ap.add_argument("--symbol", default="XAU/USD", help="instrument (MT5 source)")
    ap.add_argument("--suffix", default="", help="Exness symbol suffix, e.g. m for XAUUSDm")
    ap.add_argument("--candles", default="", help="candles JSON path (--source file)")
    ap.add_argument("--test", action="store_true", help="send one test ping and exit")
    ap.add_argument("--dry-run", action="store_true", help="print, don't send")
    ap.add_argument("--self-test", action="store_true", help="verify logic offline")
    a = ap.parse_args()

    if a.self_test:
        return self_test()
    if a.test:
        if not a.topic:
            print("need --topic"); return 1
        s = send_ntfy(a.topic, "GOLD alerter online",
                      "Live sweep-reclaim alerts are set up. You'll get a ping the "
                      "moment gold sweeps a session/day level and the 5m closes back "
                      "inside.")
        print(f"test ping -> ntfy {s}")
        return 0
    if not a.topic:
        print("need --topic"); return 1

    while True:
        try:
            print(run_once(a.topic, min_sweep=a.min_sweep, max_age_min=a.max_age,
                           state_path=a.state, dry_run=a.dry_run, lookback=a.lookback,
                           source=a.source, symbol=a.symbol, suffix=a.suffix,
                           candles_file=a.candles))
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            print(f"check failed: {exc}")
        if a.loop <= 0:
            return 0
        time.sleep(a.loop)


if __name__ == "__main__":
    raise SystemExit(main())
