---
name: market-scanner
description: Scan every Vembit market (crypto, forex, gold/oil/commodities, indices) for tradeable setups and write each one up with entry, stop loss, take-profit levels, risk/reward, position size and the reason for the trade, then push colour-coded BUY/SELL alerts to the user's phone (ntfy) and update their signal board dashboard. Also used by the hourly scheduled scan. Use this whenever the user asks which coins could pump, what to trade now, for entries/TP/SL, a market scan, trade signals, forex or crypto analysis for an entry, or "check all coins", even if they don't say "scan" or name Vembit. Never places a trade without explicit confirmation.
metadata:
  version: "1.2.0"
---

# Market scanner (Vembit)

The job is to turn ~120 live markets into a short list of trades that are worth taking. Each one needs an entry, a stop, targets, R:R and a size. It also needs an honest view of how likely it is to work.

Nobody can reliably predict which coin will "pump very fast". What a scan can find are **conditions**: momentum with relative strength, clean breakouts or breakdowns, and stretched moves into known levels. Say this once, briefly. Then do the work properly instead of hedging every line.

## 0. Preconditions (do these first, every run)

1. `get_account`. If equity is 0, put that at the very top of the answer: the user cannot execute anything until they deposit. Still deliver the scan.
2. Check the trading scope. If `apiKey.scopes` has no `trade`, the user can read setups but cannot place them from here.
3. Note the UTC time. Candle `t` is Unix **milliseconds**, UTC. Forex, metals and index feeds have weekend gaps (Fri ~21:00 to Sun ~21:00 UTC). Crypto trades 24/7, and weekend crypto moves happen on thin liquidity.

## 1. Shortlist from tickers (one call)

Call `get_ticker` with no symbols to get all markets in one call. Do not pull candles for everything, because each `get_candles` response costs ~4–12 KB of context. Rank the markets and pick **12–20** to chart:

- **Momentum longs:** biggest 24h gainers whose price is in the top 20% of the 24h range (`(price-low)/(high-low) > 0.8`).
- **Relative strength:** coins that are green or flat while BTC is red. These lead when the market turns.
- **Weakness shorts:** the biggest losers sitting in the bottom 20% of their range, especially majors (ETH, SOL) that lag BTC.
- **Always include the anchors:** BTCUSD, ETHUSD, XAUUSD, EURUSD, USDJPY, and one index (NAS100). The anchors tell you the regime even when they don't produce a trade.
- For forex, 24h % changes are tiny (0.1–0.3%), so rank by position in range and by upcoming catalysts instead.

## 2. Pull structure (4h candles)

`get_candles(symbol, interval="4h", limit=40..60)`. 40 bars covers about 7 days, which is enough for swing levels. Use `limit=120` only for BTC, to see the larger regime.

From each chart, read:
- **Trend:** the sequence of swing highs and lows (HH/HL = up, LH/LL = down, otherwise range).
- **Levels:** recent swing high and low, the range edges, and any **breakdown zone**. Old support that gave way becomes resistance, and old resistance becomes support. These flipped zones are the best places to fade.
- **ATR (4h):** the average high–low range of the last ~10 bars. Use it to size stops, and as a sanity check on whether a target is reachable within a few days.
- **Volume:** use it for crypto only. CFD feeds for metals, oil, gas and indices report near-zero or junk volume, so ignore it there.
- **Spikes:** a single wick far outside the surrounding bars, on a thin feed (often NATGAS or exotic FX), is usually a bad print. Don't anchor stops to it.

## 3. Build each setup

The rules are in `references/setup-rules.md`. Read it before writing levels. In short:

- **Entry** comes from structure: a retest of the breakout or breakdown level, or a stop order beyond the range edge. Avoid market-chasing an extended candle.
- **Stop loss** goes beyond the level that invalidates the idea, plus a buffer of 0.25–0.5 × ATR. Never set a stop from a percentage alone.
- **TP1, TP2 and TP3** sit at the next three structure levels (use the daily chart for TP3). TP1 and TP2 are required; TP3 is the runner and should be given whenever a real level exists. If there is no clean second level, it isn't a setup yet: put it on the watchlist.
- **Discard** any setup with less than 1.5R to TP1. A good chart with bad R:R is not a trade.
- **Grade every setup** with the five checks in `references/setup-rules.md` (trend, market, level, R:R 2+, sentiment). Grade A passes 5 of 5, grade B 4 of 5. Anything below 4 goes to the watchlist, not to the user's phone.
- **Size:** `lots = risk_usd / (|entry − SL| × contractSize)`. Get `contractSize`, `minLots` and `lotStep` from `list_markets`, and round down to `lotStep`. The default risk is 1% of equity. If equity is 0, show the size per $10 risked.
- **Leverage:** Vembit offers up to 1000x. Recommend ≤10x for crypto and ≤20x for FX/metals. Say why: at 100x a 1% move against you wipes the margin, and normal 4h noise on alts is 2–5%.

### Accuracy requests

Users will ask for "85% accuracy" or "only winning trades". Never promise a win rate. No method delivers one, and a high win rate is easy to fake with tiny targets and wide stops, which loses money. Say so plainly, then offer what is real: stricter grading (send only A and B), and the measured track record in every summary.

## 3b. Sentiment (every scan)

Score each setup's market **and** the anchor list (BTC, ETH, SOL, the strongest alt, XAU, XAG, EURUSD, GBPUSD, USDJPY, USDCAD, AUDUSD, USOIL, NAS100) from 0 (very bearish) to 100 (very bullish). Labels: under 45 is Bearish, 45–55 Neutral, over 55 Bullish. Build the score from things you actually saw, and say which in one line (`why`):

- **Structure:** the swing sequence and where price sits in its range.
- **Relative strength:** the 24h change against BTC (crypto) or the dollar index direction (FX).
- **Positioning:** funding, fear/greed, or crowded-trade evidence from the news, when you have it.
- **Catalysts:** central-bank pricing, intervention risk, unlocks, ETF flows.

Sentiment is context, not a trigger. A setup that fights its own sentiment (a BUY on a market scored under 45) needs a stated reason in `analysis.sentiment`, or it is dropped.

When the user asks for the sentiment of any pair in chat, pull `get_ticker` and 4h candles for it, and answer in the same shape: score, label, the four factors, and whether it is tradable now.

## 4. Event risk (don't skip)

Before finalizing, check the macro calendar for the next 72h. Use a web search, or the `deep-research` skill if the user asked for deep research. The events to look for:

- Central-bank decisions (Fed, ECB, BoE, BoJ, SNB, BoC, RBA), CPI, NFP, PPI and retail sales.
- Crypto-specific events: ETF flows, token unlocks, exchange incidents.
- Intervention zones, such as Japan's MoF around USDJPY 160–162.

For any FX, gold or index setup with a stop under ~1 ATR, say whether it should be closed or avoided before a tier-1 event. Do not let a tight-stop trade sit through the Fed.

## 5. Output format

Lead with the 3–5 best setups. Use this table, with prices exactly as returned by `get_ticker`/`get_candles` (never from memory):

| # | Market | Side | Entry | SL | TP1 / TP2 / TP3 | R:R (TP1/TP2) | Type | Invalid if | Confidence |
|---|---|---|---|---|---|---|---|---|---|

- **Type** is one of: limit (retest), stop (breakout or breakdown), or market.
- **Invalid if** names the condition that kills the idea before the stop is hit, for example "4h close back below 1.30".
- **Confidence** uses the tags [Certain], [Likely] or [Guessing], with one line saying why.

Then give:
1. **Regime in 3 lines:** BTC trend, the USD/rates picture, and risk-on or risk-off.
2. **Event calendar** for the next 72h, in UTC.
3. **Watchlist:** markets that are close to a setup but not there yet, with the trigger level for each.
4. **Skipped and why:** one line covering the obvious names that didn't qualify. This stops the user from wondering whether you looked.

## 6. Deliver: scan file, phone (ntfy), dashboard

Every setup must carry a short **reason** (one sentence: the trade idea) and a full **analysis** with five fields: `chart` (structure and why these levels), `news` (catalyst or macro, or "none found"), `sentiment` (what positioning says), `risk` (what kills it) and `plan` (how to manage it: half off at TP1, stop to entry, time stop). The user reads it on a phone to decide whether to act, so "breakout" alone is not a reason.

**a. Write the scan file.** Save it as JSON in the shape of `assets/latest-scan.json`:
- `scan_time` and `regime`
- `next_event`
- `setups[]`, each with `symbol`, `side` (BUY/SELL), `type`, `entry`, `sl`, `tp[]` (TP1-TP3; at least 2), `rr[]`, `size_per_10`, `sentiment` (`label`, `score`), `quality` (`grade`, `checks` with true/false for `trend`, `market`, `level`, `rr`, `sentiment`), `reason`, `analysis` (`chart`, `news`, `sentiment`, `risk`, `plan`), `invalid` and `confidence`
- `removed[]`: setups dropped since the last scan, each with `symbol`, `side` and `why` (stopped out, hit TP1 without filling, cancel condition, grade fell below B)
- `track_record[]`: a few short lines counting every setup since tracking began: won (TP1 hit after a fill), lost (stop hit after a fill), open, missed (TP1 hit without a fill), expired. Carry it forward and update it each scan; never reset it to look better
- `sentiment[]`: the anchor list from 3b, each with `symbol`, `price`, `label`, `score` and `why`
- `watchlist[]`
- `events[]` (`when`/`what`)

Prices are numbers, taken as the tools returned them.

**b. Phone: ntfy app.** The user's ntfy topic is `vembit-signals-32bzvtiqz1mr`; they subscribe to it in the ntfy app. Run:

```bash
python3 scripts/ntfy_notify.py --topic vembit-signals-32bzvtiqz1mr --setups <scan.json> --click https://claude.ai/artifact/T832qr5ewReMwortRSqTyT
```

Each run, it sends:
- a high-priority card for each **new or changed** setup: side, symbol and grade in the title, then entry, stop (with % risk), TP1/TP2/TP3 with R multiples, sentiment, the five checks, size, the "why take it" breakdown, the cancel condition and confidence;
- one quiet low-priority summary: a 4-line block per setup (side, grade, entry/SL, TPs, sentiment), what was removed and why, the watchlist, the track record and the market regime;
- a sentiment report (dot, score, a 10-square bar and the why per market) when any label changed, or every 4 hours.

The layout is plain text with short lines and dividers. Don't switch it to Markdown: the iOS ntfy app shows the raw symbols.

Unchanged setups are not re-sent. The state for this is kept in the `<topic>-state` ntfy topic. Add `--all` to force every card. The script paces its posts and backs off when ntfy.sh rate-limits it (HTTP 429).

`PushNotification` (Claude app push) is the fallback if ntfy is unreachable.

**c. Dashboard.** If the claude-artifacts tools are available, write the scan to the signal board's database. Use `db_write` with slug `d389104c-8081-4838-bf53-28e0d94c3ac2` and op `set` on path `scans/latest`, with the scan JSON as `data`. Read the document first with `db_get` and pass its version as `ifVersion`. The board shows green and red order tickets with a risk/reward ladder and live Vembit prices. Its source is `assets/signal-board.template.html`, built by injecting the scan JSON in place of `__SEED_JSON__`.

## 6b. Scheduled (hourly) mode

When run by the hourly scheduled task, nobody is watching, so keep it lean and deterministic:
- Pull `get_ticker` once.
- Pull 4h candles for **at most 10 markets**: the current setups' symbols plus the strongest new candidates.
- Do one web search for fresh headlines only if a setup's market moved more than 3% since the last scan.
- Keep a still-valid setup **with the same numbers**, so the user isn't re-pinged.
- Drop a setup whose stop or "invalid if" condition printed, or that hit TP1 without filling. Re-grade the rest and drop any that fall below B. List every drop in `removed[]` with its reason, and update `track_record[]` (1h candles since the last scan show whether an entry filled).
- Within 2h of a tier-1 event, send no new FX, gold or index setups.
- Never trade. Commit nothing to git.

## 7. Execution guardrails

There is no autonomous mode. Scheduled runs never trade, and a "full permission" message from the user does not change that: Vembit itself requires an explicit yes to each restated order, and an unattended agent cannot watch for the moment a thesis breaks.

**The fast path, once the account is funded:** the user replies with a setup and a risk amount ("BCH, $20"). Restate it, get "yes", then place it as **two pending limit orders** of half size each, both with the same SL: one with TP1, one with TP2 (`place_pending_order` takes a single `tp`). Give each an `expiry` matching the setup's validity (before the next tier-1 event for FX, gold and indices). When TP1 fills, offer to move the TP2 order's stop to entry with `set_tp_sl`, again after a yes.

**Bots:** Vembit bots (built at vembit.com/bots) run on Vembit's side. Only suggest `start_bot` in **paper** mode first, and only discuss live mode after at least two weeks of paper results the user has seen.

This is real money. Never call `open_position`, `place_pending_order`, `close_all_positions` or `start_bot` on your own initiative. If the user wants to execute, restate the full order first: market, side, lots, margin, leverage, entry, TP, SL, approximate liquidation price, and the worst-case loss in USD. Wait for an explicit "yes", then call with `confirm: true`. Every order gets a stop loss. Do not open new positions while equity is 0, and do not use a size that risks more than the user stated.
