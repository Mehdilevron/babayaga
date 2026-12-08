# Setup rules

These are the rules for turning a chart read into levels. They hold whatever the market. Only the ATR scale changes.

## Setup types (pick one per market)

| Type | When | Entry | Stop | Targets |
|---|---|---|---|---|
| **Momentum pullback (long)** | 3+ higher closes on 4h, strong relative strength, price just broke a level | Limit at the broken level (old resistance, now support) | Below the last higher low − 0.3 ATR | Next swing high, then the breakdown zone above, then measured move |
| **Range breakout** | Tight range (width < 2 ATR) for 4+ bars under resistance | Stop order 0.1–0.2 ATR beyond the range edge, entered on a 4h close | Inside the range: the opposite edge, or the midpoint if that gives better R:R | Range height projected from the breakout (TP1 = 1×, TP2 = 2×), capped by the next structure |
| **Bear-flag / breakdown short** | Down-trend with lower highs, weak bounce on falling volume | Stop order below the flag low, or limit at the retest of the broken support | Above the last lower high + 0.3 ATR | Prior swing low, then the crash low or next demand zone |
| **Fade into flipped zone** | Price rallies into old support that broke (or drops into old resistance that broke) | Limit inside the zone | Beyond the far side of the zone + 0.3 ATR | Midpoint of the recent range, then the opposite range edge |
| **Range edge (pre-event)** | FX, metals or indices sideways ahead of a tier-1 event | Limit at the range edge | Outside the range + 0.3 ATR | The other edge. Close before the event. |

## Filters (a setup must pass all of these)

1. **R:R to TP1 must be ≥ 1.5.** If the structure only allows 1.0R, it is not a trade, however good the chart looks.
2. **The stop must be ≥ 0.5 × ATR(4h).** That is roughly one 1h ATR, and anything tighter gets hit by ordinary hourly noise. Aim for 0.6–1.0. If the honest stop is wider than 3 ATR, reduce size rather than move the stop.
3. **The trade must agree with the higher timeframe, or be explicitly a counter-trend fade.** A counter-trend fade gets a smaller size, takes TP1 sooner, and is labelled as counter-trend.
4. **Check correlation.** Three long alt setups are one bet on crypto beta. Flag that, and suggest the user pick one or two.
5. **No tier-1 event inside the expected hold**, unless the stop is wide enough to survive a 2-ATR spike.

## Position sizing

```
risk_usd   = equity × risk_pct            (default risk_pct = 1%)
distance   = |entry − stop|               (in price units)
lots       = risk_usd / (distance × contractSize)
lots       = floor(lots / lotStep) × lotStep,  then ≥ minLots
notional   = lots × contractSize × entry
margin     = notional / leverage
```

If `lots` rounds below `minLots`, say so: the account is too small for that stop distance. Do not widen the risk to fit.

For FX pairs quoted in non-USD (for example USDJPY), the P/L per pip is in the quote currency. Convert by dividing by the price for USD-quoted risk.

## Management guidance to include with each setup

- At TP1, close 50% and move the stop to breakeven.
- At TP2, close another 30% and trail the rest under the 4h swing lows (or over the swing highs for shorts).
- If the "invalid if" condition prints before the stop is hit, exit at market. Don't wait for the full stop.
- Momentum trades in alts: if nothing has happened within 24h, the momentum is gone, so close the trade.

## Confidence tags

- **[Certain]** is only for facts: a price, a level printed on the chart, a scheduled event date that has been confirmed.
- **[Likely]** means the structure and the regime agree, and the setup type has a clear invalidation.
- **[Guessing]** covers counter-trend trades, thin feeds, coins with no news context, and anything going into a major event.

## Quality grade (five checks)

Grade every setup before it is sent. Each check is pass or fail; record them in `quality.checks`.

| Check | Passes when |
|---|---|
| `trend` | The trade is with the 4h swing structure (HH/HL for a buy, LH/LL for a sell), or is a range-edge fade with the range clearly intact |
| `market` | The wider market agrees: BTC's direction for crypto, the dollar and rates for FX, risk-on or risk-off for indices and gold |
| `level` | The entry sits on a tested level: a flipped support/resistance zone, a range edge, or a breakout retest |
| `rr` | Reward to TP1 is at least 2R |
| `sentiment` | The market's sentiment label agrees with the side (Bullish for a buy, Bearish for a sell) and no tier-1 event falls inside the hold without a close-before rule |

Grade A = 5 of 5, grade B = 4 of 5. Below 4 it goes on the watchlist only. A grade is a quality bar, not a probability: don't describe an A as "85% likely".

## Scaling out with three targets

Close half at TP1 and move the stop to entry. Close another quarter at TP2. Let the last quarter run to TP3, or close it at the setup's time stop.
