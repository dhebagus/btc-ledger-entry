# STRATEGY.md — BTC Ledger bot (v2)

## The idea in one line

Keep v1's slow, confirmed trend engine, size it up, and add the module the
practice window pays for: buying the mid-trend dip. In this market the rise
comes in two waves with a washout between them; v1 waited for the trend to
re-confirm and entered the second wave late, while a disciplined dip entry
catches it near the bottom.

## Rules of the game (from competition.yaml)

- Start 1.0 BTC. Three assets (ETH, SOL, RAY), 15-minute candles quoted in BTC.
- Each line is answered buy / sell / hold with a size of 20–100% of total
  holdings; every trade pays 0.3% and fills at the asset's next candle open.
- Score = final BTC × (1 − worst drawdown), exact integers, floored once.
- At least one filled trade is required, or the entry ranks below every entry
  that traded and takes no prize.
- The bot runs twice on the same candles and both runs must agree exactly.
- The final window is a fixed 288 steps (2026-12-11T12:15Z → 2026-12-14T12:00Z),
  recorded after entries close; the practice window below is the 288 steps
  closing 2026-12-01T00:15Z → 2026-12-04T00:00Z.

## The bot (`main.py`, Python 3.13, standard library only)

Per asset, independently, on every candle close. Two entry engines share one
exit and one sizing discipline:

1. **Trend engine (as v1, sized up).** Buy **45%** of total holdings when
   EMA(24) is above EMA(96) **and** the last 48 candles (12 hours) rose more
   than 1%. Sell 100% when EMA(24) crosses back below EMA(96). Wait 48 steps
   (12 hours) after an exit before re-entering. **No trend entries at step
   216 or later**: in a fixed 288-step window a trend entry decided that late
   has under 72 steps to earn back its 0.6% round-trip fee plus the
   confirmation lag — in the reversed (bear) window exactly those late,
   weak-signal entries are all the trend engine loses on.
2. **Washout engine (new).** When the long regime is intact — the close is
   above EMA(96) less 3% — but the last 24 candles (6 hours) fell at least
   **1.3%** and the last 6 candles turn up again, buy **33%**. This is a
   short-horizon mean-reversion entry, so it is not subject to the step-216
   cutoff; it is limited to one entry per asset per 48 steps, and its
   positions exit on the same EMA cross as trend positions.
3. **Sizing discipline.** A buy's spend is capped at the BTC balance less the
   spends of buys still waiting to fill, with a 1% haircut, and the percent
   sent is recomputed from that cap — so the house never rejects an order
   and the bot's own ledger never desyncs from the house's. (In the practice
   run this is what sizes the SOL washout entry to ~23%: by then ETH and RAY
   already hold most of the account.)
4. **Fill accounting.** Mirrored from the house engine exactly, in integers:
   balance, per-position quantities, reserved spends; a pending order is
   settled at the asset's next candle open only when that candle closes
   exactly 15 minutes after the decision, otherwise it was rejected.

No randomness, no clock, no network. The bot is a pure function of the candle
lines, so its two grading runs agree by construction.

## Backtest (practice window, house rules replayed exactly)

The local replay is a line-for-line reimplementation of the house engine
(`ledger.ts`); it reproduces v1's official grade-local result to the pBTC
(score 1043700163530), so the v2 numbers below are the engine's own.

| window | final BTC | worst DD | score | trades | fees (BTC) |
|---|---|---|---|---|---|
| full practice (288 steps) | 1.09128 | 2.32% | **1.06594** | 5 | 0.00824 |
| first half (144 steps) | 1.00625 | 0.72% | 0.99898 | 1 | 0.00200 |
| second half (144 steps) | 1.04909 | 1.91% | 1.02909 | 2 | 0.00556 |
| time-reversed (bear stress) | 1.00617 | 1.30% | 0.99312 | 1 | 0.00200 |

Extra stress slices (not gates, reported for honesty): the other mirror
(rev2, no open/close swap) scores 0.99246 with 1 trade; the middle slice
(steps 72–215, a window that *ends* at the depth of the dip) scores 0.98330
with 2 trades — see Limits.

The full-window trades: a RAY washout buy at step 98 (0.33 BTC), an ETH trend
buy at step 148 (0.445 BTC), the RAY position cross-sold at step 180
(+1.0%), a RAY washout re-entry at step 181 (0.320 BTC) and a SOL washout buy
at step 198 (0.229 BTC, balance-capped); everything else is held to the end.

## How v2 was chosen (candidate comparison, same replay)

| candidate | full | first | second | reversed | verdict |
|---|---|---|---|---|---|
| v1 (live) | 1.04370 | 0.99115 | 1.03375 | 0.98457 | reversed window fails |
| v1 + trailing stop 1.5% | 1.01475 | 0.99169 | 1.00321 | 0.98475 | stops chop the trend's own dip |
| v1 + momentum-fade exit | 1.03231 | 0.99191 | 1.02555 | 0.99462 | bear fixed, trend pays for it |
| price-vs-EMA96 regime (best) | 1.04205 | 0.98923 | 1.03375 | 0.95124 | rejected |
| v1 + washout (drop 2.0%) | 1.05365 | 0.99115 | 1.03375 | 0.98155 | dip entry works; bear DD |
| v1 + washout (drop 1.2%), 33% trend | 1.06257 | 0.99898 | 1.03375 | 0.98155 | bear tail trades remain |
| **v2 (washout 1.3% + 45% trend + no trend entries ≥ step 216)** | **1.06594** | **0.99898** | **1.02909** | **0.99312** | **all windows ≥ 0.99** |

Parameter neighbourhoods are plateaus, not spikes: the washout drop works
from 1.1% to 1.4% (full 1.0626–1.0627 at 33% trend size), the step cutoff is
flat from 200 to 228 (at 240 the bear window breaks again), trend size 40%
scores 1.06536 and 45% scores 1.06594 while 50% drops to 1.05505 (the third
asset gets squeezed out by the balance cap). The 1% return filter is a hard
edge in both directions: 0.5% lets noise in (reversed 0.98481), 1.5% blocks
the ETH entry (full 1.03805). EMA 24/96 beat 20/80, 24/80, 28/112 and 24/120
on the gate set.

## What the bot does NOT do

- It never trades on volume (always "0") or on high/low (only open/close
  fill or mark anything).
- It never dip-buys a broken regime: the washout requires the close to hold
  above EMA(96) less 3%, which is what keeps it out of the reversed window's
  opening collapse (there it fires once, late, and finishes positive).
- It never risks more than the free balance: sequential signals share one
  BTC balance through the cap, so three simultaneous 45% signals cannot
  overdraw the account.

## Limits

- **The 1.085 target was not reached, and the gap looks structural.** Even a
  hindsight perfect equal-thirds buy-and-hold entered at the dip's bottom
  (step 220) scores only 1.07575 on this window; the live leaderboard's #1
  sits at 1.07721. The washout engine captures the dip systematically, but
  the position then has to ride the dip's own drawdown (the score's DD term
  peaks at 2.32% with all three positions on) and pay 0.00824 BTC of fees.
  Every rule family tested — trailing stops, fade exits, price-vs-EMA
  regimes, pyramiding, breadth filters, equity guards — either broke a
  robustness window or cost more on the full window than it bought. v2 is
  the best candidate that keeps every window at or above 0.99.
- **A window that ends mid-dip hurts.** The middle slice (steps 72–215)
  scores 0.98330 because open positions are liquidated at the dip's depth;
  the strategy needs the recovery leg that a truncated window denies it.
  (v1 makes no trades at all in that slice — a 1.0 that is prize-ineligible.)
  In a genuinely flat or bearish full-length window the reversed-window
  results (0.99312 / 0.99246, one trade each) are the relevant evidence.
- The second-half slice scores slightly below v1 (1.02909 vs 1.03375): the
  45% trend size concentrates a fresh window's capital in its first signals.
  Accepted in exchange for +2.2 points on the full window.
- The final window is recorded after entries close, so no backtest can see
  it. Parameters were chosen on plateaus across four window shapes, not on
  the single best full-window number.
