# Memory

## Me
Owner of this repo (GitHub: Mehdilevron). Trades gold (XAUUSD) on TradingView, also
forex and US stocks. Uses Dubai time (UTC+4). Reads short, simple English best.

## Preferences
- **Every alert goes to ntfy on the phone**: every setup, every report. Not email,
  not the TradingView app. Saved 2026-11-29 at the owner's request.
- **Notify the moment a setup happens**, any time of day, every trading day.
- **The ntfy topic never goes in this repo.** The repo is public and anyone who knows
  the topic can read the alerts. The topic lives only in the scheduled tasks' prompts
  and in the TradingView alert's webhook URL. Ask the owner if it is needed.
- Reports: short and clean, colors (🟢 buy, 🔴 sell, 🟡 wait), most important first,
  win rates as percentages. Give times in New York and Dubai time.
- Research and backtest results: short summary in the chat, not on the phone.
- Honest numbers only: say when a setup has no proven edge.

## Active setups
| Name | What |
|------|------|
| **Morning report** | Scheduled task "Daily pre-market trading report", 8:32 AM Dubai, Mon-Fri. Runs `scripts/daily_report.py`: 3 ntfy messages (today's entries, forex & gold + 7-day news, stocks) |
| **RSI(2) alert** | Scheduled task "RSI(2) morning alert", 8:44 AM Dubai, Tue-Sat. Runs `scripts/rsi2_alert.py --at-open`: act at the next US open |
| **Setup alerts** | `tradingview/setup_alerts.pine` (ICT 4-step + ORB 8:30), one TradingView alert. To reach ntfy it needs a webhook (paid TradingView plan); not confirmed working |
| **Entries** | Every setup is sent with entry, stop, target and its 2-year record; ✅ marks ones that made money. The 80% filter was dropped on 2026-12-08: it blocked every entry and the owner wants entries |

Times moved to the Dubai morning on 2026-12-08: the owner said the New York-timed reports arrived too late.
Yahoo's gold futures (GC=F) are 10 minutes delayed; forex and PAXG-USD are live.

## Terms
| Term | Meaning |
|------|---------|
| **ICT 4-step** | The owner's gold model: liquidity sweep, CISD, inverted FVG tap (from the `claude/tradingview-mcp-setup-teosba` branch) |
| **ORB 8:30** | Opening-range breakout from 8:30 New York time |
| **RSI(2)** | Daily pullback rule on SPY, QQQ, IWM, DIA, GLD |
| **R** | One unit of risk per trade; +0.30R = won 30% of the risk on average |

## Research
`research/strategy-lab/RESULTS.md`: ORB, support/resistance and the ICT model had no
edge after costs (gold, 16 months: ICT 37% won, ORB 51% break-even). The daily RSI(2)
rule held up: 71% won 2005-2026, max drawdown 12%.

## Rules for Claude
- The scheduled tasks download `scripts/daily_report.py` and `scripts/rsi2_alert.py`
  from branch `claude/modest-cerf-qscdle` (or the default branch) and check a SHA-256.
  After changing either script, update the hash in the matching scheduled task.
- Do not delete `claude/modest-cerf-qscdle` until PR #8 is merged.
- Nothing here places trades. Never add order placement without the owner asking.
