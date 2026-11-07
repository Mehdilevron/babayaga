#!/usr/bin/env python3
"""Forecast a ticker's next candles with Kronos, using Yahoo Finance data.

Run with the Python inside the Kronos venv (created by install-kronos.sh):

    ~/Kronos/.venv/bin/python scripts/kronos_forecast.py BTC-USD
    ~/Kronos/.venv/bin/python scripts/kronos_forecast.py GC=F                 # gold futures, hourly
    ~/Kronos/.venv/bin/python scripts/kronos_forecast.py GC=F --interval 1d --pred-len 10
    ~/Kronos/.venv/bin/python scripts/kronos_forecast.py BTC-USD --backtest

Gold: Yahoo has no spot XAUUSD, so use COMEX futures GC=F (trades Sunday
18:00 to Friday 17:00 New York time) or the GLD ETF (US market hours only).
GC=F is the front-month contract, so it jumps a little when the contract rolls.

Kronos is a sampling model: each run draws --paths possible futures. The
forecast is their median, and the band is the 10th-90th percentile range.

--backtest hides the last --pred-len candles, forecasts them, and scores the
forecast against what actually happened and against a "price stays flat"
baseline. Run that before trusting a live forecast for a ticker/interval.
"""

import argparse
import os
import sys
import time
import warnings
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # plain HTTPS downloads; see install-kronos.sh
# Kronos pins pandas 2.2.2 but not numpy; newer numpy makes old pandas emit this harmless warning.
warnings.filterwarnings("ignore", message="The 'generic' unit for NumPy timedelta", category=DeprecationWarning)

import numpy as np
import pandas as pd
import requests

KRONOS_DIR = Path(os.environ.get("KRONOS_DIR", Path.home() / "Kronos"))
sys.path.insert(0, str(KRONOS_DIR))

MODELS = {
    # name: (model repo, tokenizer repo, max context)
    "mini": ("NeoQuasar/Kronos-mini", "NeoQuasar/Kronos-Tokenizer-2k", 2048),
    "small": ("NeoQuasar/Kronos-small", "NeoQuasar/Kronos-Tokenizer-base", 512),
    "base": ("NeoQuasar/Kronos-base", "NeoQuasar/Kronos-Tokenizer-base", 512),
}
DEFAULT_RANGE = {"5m": "60d", "15m": "60d", "30m": "60d", "1h": "180d", "1d": "5y", "1wk": "10y"}
INTERVAL_DELTA = {
    "5m": pd.Timedelta(minutes=5), "15m": pd.Timedelta(minutes=15), "30m": pd.Timedelta(minutes=30),
    "1h": pd.Timedelta(hours=1), "1d": pd.Timedelta(days=1), "1wk": pd.Timedelta(weeks=1),
}
PRICE_COLS = ["open", "high", "low", "close"]


def fetch_yahoo(symbol: str, interval: str, period: str) -> tuple[pd.DataFrame, str]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    resp = requests.get(
        url,
        params={"interval": interval, "range": period, "includePrePost": "false"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=30,
    )
    resp.raise_for_status()
    chart = resp.json()["chart"]
    if chart.get("error") or not chart.get("result"):
        raise SystemExit(f"Yahoo Finance returned no data for {symbol}: {chart.get('error')}")
    result = chart["result"][0]
    tz = result["meta"].get("exchangeTimezoneName", "UTC")
    quote = result["indicators"]["quote"][0]

    df = pd.DataFrame({col: quote[col] for col in PRICE_COLS + ["volume"]})
    ts = pd.to_datetime(result["timestamp"], unit="s", utc=True)
    # Kronos's time features (hour, weekday, ...) should be in the exchange's local time.
    df["timestamps"] = ts.tz_convert(tz).tz_localize(None)
    df = df.dropna(subset=PRICE_COLS).reset_index(drop=True)
    df["volume"] = df["volume"].fillna(0.0)

    # Drop a final stub candle at a time of day that never occurs otherwise
    # (Yahoo appends a 16:00 closing tick to the latest day of hourly stock data).
    if interval != "1d" and interval != "1wk" and len(df) > 1:
        last_time = df["timestamps"].iloc[-1].time()
        if last_time not in set(df["timestamps"].iloc[:-1].dt.time):
            df = df.iloc[:-1]

    # Drop the still-forming candle, if any.
    now = pd.Timestamp.now(tz=tz).tz_localize(None)
    if len(df):
        last = df["timestamps"].iloc[-1]
        if interval == "1d":
            # Daily candles are stamped at the session open (09:30 for US stocks), so
            # "last + 1 day > now" would wrongly drop a finished Friday candle on Saturday.
            session = result["meta"].get("currentTradingPeriod", {}).get("regular", {})
            start = pd.Timestamp(session.get("start", 0), unit="s", tz="UTC").tz_convert(tz).tz_localize(None)
            end = pd.Timestamp(session.get("end", 0), unit="s", tz="UTC").tz_convert(tz).tz_localize(None)
            forming = now < end and last >= start - pd.Timedelta(hours=12)
        else:
            forming = last + INTERVAL_DELTA[interval] > now
        if forming:
            df = df.iloc[:-1]
    return df, tz


def future_timestamps(history: pd.Series, n: int, interval: str) -> pd.Series:
    """Next n candle times, only at (weekday, time of day) slots the market regularly trades.

    That skips nights and weekends for stocks, follows the Sunday-evening to
    Friday-afternoon week of futures like gold (GC=F), and keeps 24/7 for crypto.
    Exchange holidays are not known, so a forecast may land on one.
    """
    step = INTERVAL_DELTA[interval]
    slot_counts = pd.Series(list(zip(history.dt.weekday, history.dt.time))).value_counts()
    # Ignore slots seen only occasionally (daylight-saving shifts, odd extra candles).
    slots = set(slot_counts[slot_counts >= 0.25 * slot_counts.max()].index)
    out, t = [], history.iloc[-1]
    for _ in range(n * 500):
        t = t + step
        if interval in ("1d", "1wk"):
            t = t.normalize() + (history.iloc[-1] - history.iloc[-1].normalize())
        if (t.weekday(), t.time()) in slots:
            out.append(t)
            if len(out) == n:
                return pd.Series(out)
    raise SystemExit("Could not infer future candle times from the history.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbol", help="Yahoo Finance ticker, e.g. BTC-USD, AAPL, EURUSD=X, ^GSPC")
    ap.add_argument("--interval", default="1h", choices=list(INTERVAL_DELTA), help="candle size (default 1h)")
    ap.add_argument("--range", dest="period", help="history to download (default depends on interval)")
    ap.add_argument("--pred-len", type=int, default=24, help="candles to forecast (default 24)")
    ap.add_argument("--lookback", type=int, default=400, help="candles of context fed to the model (default 400)")
    ap.add_argument("--model", default="small", choices=list(MODELS), help="model size (default small)")
    ap.add_argument("--paths", type=int, default=10,
                    help="sampled futures to draw; more is smoother but slower (default 10)")
    ap.add_argument("--volume", default="auto", choices=["auto", "on", "off"],
                    help="feed volume to the model; auto drops it when >10%% of candles have zero volume, "
                         "as with Yahoo's intraday crypto feed (default auto)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--backtest", action="store_true", help="forecast the last --pred-len candles and score it")
    ap.add_argument("--out", default="kronos_forecast", help="output prefix for .png and .csv (default kronos_forecast)")
    args = ap.parse_args()

    try:
        import torch
        from model import Kronos, KronosPredictor, KronosTokenizer
    except ImportError as exc:
        raise SystemExit(
            f"Could not import Kronos from {KRONOS_DIR} ({exc}).\n"
            "Run ./scripts/install-kronos.sh first, then use ~/Kronos/.venv/bin/python to run this script."
        )

    model_repo, tok_repo, max_ctx = MODELS[args.model]
    lookback = min(args.lookback, max_ctx)

    df, tz = fetch_yahoo(args.symbol, args.interval, args.period or DEFAULT_RANGE[args.interval])
    actual = None
    if args.backtest:
        actual = df.iloc[-args.pred_len:].reset_index(drop=True)
        df = df.iloc[:-args.pred_len].reset_index(drop=True)
    if len(df) < 50:
        raise SystemExit(f"Only {len(df)} candles available; use a longer --range.")
    ctx = df.iloc[-lookback:].reset_index(drop=True)

    if actual is not None:
        y_ts = actual["timestamps"]
    else:
        y_ts = future_timestamps(ctx["timestamps"], args.pred_len, args.interval)

    zero_vol = (ctx["volume"] <= 0).mean()
    use_volume = args.volume == "on" or (args.volume == "auto" and zero_vol <= 0.10)
    print(f"{args.symbol} {args.interval}: {len(ctx)} candles of context "
          f"({ctx['timestamps'].iloc[0]} -> {ctx['timestamps'].iloc[-1]} {tz}), "
          f"forecasting {args.pred_len} with Kronos-{args.model}, {args.paths} paths")
    if not use_volume:
        print(f"Volume not used ({zero_vol:.0%} of context candles have zero volume)"
              if args.volume == "auto" else "Volume not used (--volume off)")

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    tokenizer = KronosTokenizer.from_pretrained(tok_repo)
    model = Kronos.from_pretrained(model_repo)
    predictor = KronosPredictor(model, tokenizer, device="cpu" if not torch.cuda.is_available() else None,
                                max_context=max_ctx)

    started = time.time()
    # Without a volume column, KronosPredictor feeds zeros for volume and amount.
    x = ctx[PRICE_COLS + (["volume"] if use_volume else [])]
    paths = predictor.predict_batch(
        df_list=[x] * args.paths,
        x_timestamp_list=[ctx["timestamps"]] * args.paths,
        y_timestamp_list=[y_ts] * args.paths,
        pred_len=args.pred_len, T=1.0, top_p=0.9, sample_count=1, verbose=False,
    )
    print(f"Inference took {time.time() - started:.1f}s")

    closes = np.stack([p["close"].to_numpy() for p in paths])  # (paths, pred_len)
    fc = pd.DataFrame({
        "timestamp": y_ts.to_numpy(),
        "close_p10": np.percentile(closes, 10, axis=0),
        "close_median": np.median(closes, axis=0),
        "close_p90": np.percentile(closes, 90, axis=0),
    })
    for col in ["open", "high", "low"] + (["volume"] if use_volume else []):
        fc[f"{col}_median"] = np.median(np.stack([p[col].to_numpy() for p in paths]), axis=0)
    last_close = ctx["close"].iloc[-1]
    if actual is not None:
        fc["close_actual"] = actual["close"].to_numpy()

    pd.set_option("display.width", 140)
    show = ["timestamp", "close_p10", "close_median", "close_p90"] + (["close_actual"] if actual is not None else [])
    print(f"\nLast close: {last_close:,.4f}")
    print(fc[show].to_string(index=False, float_format=lambda v: f"{v:,.4f}"))

    end_med = fc["close_median"].iloc[-1]
    up_share = (closes[:, -1] > last_close).mean()
    print(f"\nEnd of horizon: median {end_med:,.4f} ({(end_med / last_close - 1) * 100:+.2f}%), "
          f"10-90% band {fc['close_p10'].iloc[-1]:,.4f} .. {fc['close_p90'].iloc[-1]:,.4f}; "
          f"{up_share:.0%} of paths end above the last close")

    if actual is not None:
        act = fc["close_actual"].to_numpy()
        mae_model = np.abs(fc["close_median"].to_numpy() - act).mean()
        mae_flat = np.abs(last_close - act).mean()
        in_band = ((act >= fc["close_p10"]) & (act <= fc["close_p90"])).mean()
        dir_ok = np.sign(end_med - last_close) == np.sign(act[-1] - last_close)
        print("\nBacktest on the held-out candles:")
        print(f"  MAE Kronos median : {mae_model:,.4f}")
        print(f"  MAE flat baseline : {mae_flat:,.4f}  "
              f"({'Kronos better' if mae_model < mae_flat else 'baseline better'})")
        print(f"  Actual inside 10-90% band: {in_band:.0%} of candles (well calibrated is ~80%)")
        print(f"  Final direction correct: {'yes' if dir_ok else 'no'}")
        print("  One window is an anecdote, not evidence; repeat on other dates before relying on it.")

    out_csv = Path(f"{args.out}.csv")
    fc.to_csv(out_csv, index=False)

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    tail = ctx.iloc[-min(len(ctx), args.pred_len * 4):]
    fig, ax = plt.subplots(figsize=(11, 5.5))
    ax.plot(tail["timestamps"], tail["close"], color="#333", lw=1.4, label="History")
    ax.fill_between(fc["timestamp"], fc["close_p10"], fc["close_p90"], color="#e4572e", alpha=0.18,
                    label="Kronos 10-90% band")
    ax.plot(fc["timestamp"], fc["close_median"], color="#e4572e", lw=1.8, label="Kronos median")
    if actual is not None:
        ax.plot(fc["timestamp"], fc["close_actual"], color="#1f77b4", lw=1.6, label="Actual")
    ax.axvline(tail["timestamps"].iloc[-1], color="#999", ls="--", lw=1)
    mode = "backtest" if actual is not None else "forecast"
    ax.set_title(f"{args.symbol} {args.interval} close - Kronos-{args.model} {mode}, "
                 f"{args.pred_len} candles, {args.paths} paths")
    ax.set_ylabel(f"Price ({tz} time)")
    ax.grid(alpha=0.3)
    ax.legend(loc="best")
    fig.autofmt_xdate()
    fig.tight_layout()
    out_png = Path(f"{args.out}.png")
    fig.savefig(out_png, dpi=130)
    print(f"\nSaved {out_png} and {out_csv}")


if __name__ == "__main__":
    main()
