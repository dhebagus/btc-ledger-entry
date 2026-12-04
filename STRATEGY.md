# STRATEGY.md — BTC Ledger bot (v4)

## The idea in one line (v3)

Round 2 kept v2's two engines and removed the one exit that was costing
money: in v2 the EMA cross sold the first dip position at step 180 and the
washout engine bought it back at 181 — a 0.6% fee round trip that re-entered
smaller. In v3 a dip position rides to the end of the window, the trend
engine enters earlier and bigger, and the washout entries land deeper in
the dip. Three trades, no churn.

## Round 3 (v4) — the two-asset book

Applied on Pakdhe's direct order to keep chasing top 1 after v3 landed at
1.07398, a hair under the 1.075 target. Round 3 concentrates the book on
the two assets that actually paid, and re-tunes the entries around them.
The bookkeeping discipline (house-mirrored integer fills, reserved spends,
settle-at-next-open) is unchanged from v3; what changed is the book:

- **SOL is dropped from the book.** Its washout entry was the weakest leg;
  the capital it held earns more split between RAY and ETH.
- **RAY washout sizes 34%**, with a wider washout window: the drop is
  measured over **28 candles** and the turn up confirmed over **8 candles**.
- **ETH takes the remaining balance (~65%)** through the trend engine,
  whose confirmation is faster than v3's: the return window is **40
  candles** and the slow regime EMA is **88**.
- **The 1% haircut on the balance cap is removed** (the cap fraction is
  now 100/100): sizing uses the full free balance, still net of spends
  reserved by buys waiting to fill, so the bot's ledger cannot desync
  from the house's.

Backtest (practice window, house rules replayed exactly; the replica
reproduces the official grade-local numbers for v1–v3 to the pBTC):

| window | final BTC | worst DD | score | trades |
|---|---|---|---|---|
| full practice (288 steps) | 1.09784 | 1.77% | **1.07837** | 2 |
| first half (144 steps) | — | — | 0.99318 | — |
| second half (144 steps) | — | — | 1.04201 | — |
| time-reversed (bear stress) | — | — | 0.99330 | — |

That is **+0.44% over v3** (1.07398 → 1.07837), with every robustness
window still at or above 0.99 and drawdown down to 1.77%. Two trades do
all the work: one RAY washout entry and one ETH trend entry.

The sections below are the v3 record, kept for the design history; where
they describe sizing, filters, or the three-asset split, round 3 above
supersedes them.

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

Per asset, independently, on every candle close. Two entry engines, two
different exit disciplines:

1. **Trend engine.** Buy **51%** of total holdings when EMA(24) is above
   EMA(96) **and** the last 48 candles (12 hours) rose more than **0.8%**.
   Sell 100% when EMA(24) crosses back below EMA(96). Wait 48 steps
   (12 hours) after an exit before re-entering. **No trend entries at step
   216 or later**: in a fixed 288-step window a trend entry decided that
   late has under 72 steps to earn back its 0.6% round-trip fee plus the
   confirmation lag.
2. **Washout engine.** When the long regime is intact — the close is above
   EMA(96) less 3% — but the last 24 candles (6 hours) fell at least
   **1.6%** and the last 6 candles turn up again, buy **29%**. At most one
   washout entry per asset per 48 steps. **A washout position is not sold
   on the EMA cross** (the round-2 change): it rides to the end of the
   window, guarded only by a catastrophe stop 6% under its average entry
   price — a genuine regime break, far below any dip in the practice data
   (the deepest post-entry dip is SOL's −1.5%).
3. **Sizing discipline.** A buy's spend is capped at the BTC balance less
   the spends of buys still waiting to fill, with a 1% haircut, and the
   percent sent is recomputed from that cap — so the house never rejects
   an order and the bot's own ledger never desyncs from the house's. (In
   the practice run this is what sizes the SOL washout entry to ~20%: by
   then RAY and ETH already hold most of the account.)
4. **Fill accounting.** Mirrored from the house engine exactly, in integers:
   balance, per-position quantities, reserved spends; a pending order is
   settled at the asset's next candle open only when that candle closes
   exactly 15 minutes after the decision, otherwise it was rejected.

No randomness, no clock, no network. The bot is a pure function of the candle
lines, so its two grading runs agree by construction.

## Backtest (practice window, house rules replayed exactly)

The local replay is a line-for-line reimplementation of the house engine
(`ledger.ts`); it reproduces v1's and v2's official grade-local results to
the pBTC, and the v3 program itself was verified through the same replay in
subprocess lockstep (identical scores), so the numbers below are the
engine's own.

| window | final BTC | worst DD | score | trades | fees (BTC) |
|---|---|---|---|---|---|
| full practice (288 steps) | 1.09457 | 1.88% | **1.07398** | 3 | 0.00626 |
| first half (144 steps) | 1.00289 | 0.85% | 0.99441 | 2 | 0.00478 |
| second half (144 steps) | 1.05372 | 2.08% | 1.03183 | 2 | 0.00611 |
| time-reversed (bear stress) | 1.00542 | 1.14% | 0.99395 | 1 | 0.00176 |

Extra stress slices (not gates, reported for honesty): the other mirror
(rev2) scores 0.99337 with 1 trade; the middle slice (steps 72–215, a window
that *ends* at the depth of the dip) scores 0.98497 with 2 trades — see
Limits.

The full-window trades: a RAY washout buy at step 106 (0.29 BTC), an ETH
trend buy at step 139 (0.504 BTC), a SOL washout buy at step 202
(0.200 BTC, balance-capped); everything is held to the end. Against v2:
final BTC 1.09128 → 1.09457, drawdown 2.32% → 1.88%, fees 0.00824 → 0.00626.

## How v3 was chosen (round-2 candidate comparison, same replay)

The mandate was top 1: beat the live #1's practice score, with every
robustness window at or above 0.99. The stack was built one verified layer
at a time:

| candidate | full | first | second | rev1 | verdict |
|---|---|---|---|---|---|
| v2 (live) | 1.06594 | 0.99898 | 1.02909 | 0.99312 | baseline |
| + sizing 55/25 (trend/washout) | 1.06798 | 0.99922 | 1.03134 | 0.99478 | bigger trend, smaller dips |
| + washout positions ride (no cross-exit) | 1.07015 | 0.99922 | 1.03134 | 0.99478 | the 180/181 churn was a real cost |
| + trend return filter 1.0% → 0.8% | 1.07271 | 0.99361 | 1.03134 | 0.99478 | ETH enters 9 steps earlier, 0.45% cheaper |
| **v3 (+ sizing 51/29, washout drop 1.6%)** | **1.07398** | **0.99441** | **1.03183** | **0.99395** | **all windows ≥ 0.99, trades everywhere** |

Families tested and rejected in round 2 (each on the full gate set):
- **Trailing stops on washout positions** (arm 3%, trail 1–2%): drawdown
  falls to ~1.5–2.1% and the bear windows improve, but the trail also sells
  RAY and SOL mid-rally near step 254 and the final drops to 1.050–1.056.
  The exit that helps the first dip position kills the last-wave ones.
- **Washout stops** (−1% to −2.5%): the −1.5% stop sells RAY at step 222,
  the exact dip bottom (full 1.02709). Stops at −5% to −8% never fire
  anywhere; −6% is kept as pure regime-break insurance.
- **Capital rotation / concentration** (up to 100% on the strongest asset,
  RAY-heavy splits like buy 40 / wash 40): RAY has the best entry-to-end
  gain (+12.3%), but its mark-to-market swing *is* the drawdown — bigger
  RAY, bigger DD (2.34%), lower score (1.07210 and below).
- **Multi-wave exits** (fast/mid EMA cross exits, momentum-fade exits,
  profit-take-and-re-enter): every variant either churns fees at the dip
  bottom or exits the final wave early; none beat holding through.
- **Early-trend module** (enter before EMA(96) warms up, on EMA(48) +
  short-window momentum): genuinely helps a window that starts mid-trend
  (second half 1.029 → 1.045 at loose settings) but at those settings it
  also buys a counter-trend bounce in the first half (0.98660, gate fail);
  at safe settings it changes nothing on the full window.
- **Stronger washout confirmations** (bounce ≥ 0.4–0.6%, higher-low):
  they delay the SOL dip entry past the point where its 24-candle drop
  still qualifies — SOL never enters and the full score falls to 1.01–1.05;
  the first-half RAY entry breaks too (0.98795).
- **Pyramiding / staged entries / second washout tranches**: the account
  is ~fully invested from step ~200 on; there is no reserve to add with,
  and reserving cash early costs more final than the later, worse-priced
  adds return.
- **Per-asset sizing and filters**: making ETH bigger squeezes SOL under
  the 20% minimum size (SOL's +9% on ~0.20 BTC is worth ~1.8 points of
  final); the three-asset split is a hard frontier, and 51/29/~20 sits on
  its plateau (buy 50–52 / wash 28–29 all score 1.0735–1.0740).

Two parameter edges worth naming. The 0.8% trend filter is the early edge
of the ETH entry ramp: at 0.7% a counter-trend SOL trend entry appears at
step 98 (bought 55%, cross-sold at 112) and the full score falls to
1.06652 with the first half at 0.98717; at 0.9% the ETH entry slips back
to step 148 and the stack scores ≈1.070. And the washout regime band is a
trap in the other direction: tightening it to 1.5% leaves the full window
unchanged but the reversed window makes **no trades at all** — a silent
1.00000 that looks perfect and is prize-ineligible. The band stays at 3%.

## What the bot does NOT do

- It never trades on volume (always "0") or on high/low (only open/close
  fill or mark anything).
- It never dip-buys a broken regime: the washout requires the close to hold
  above EMA(96) less 3%, which is what keeps it out of the reversed
  window's opening collapse (there it fires once, late, and finishes
  positive).
- It never risks more than the free balance: sequential signals share one
  BTC balance through the cap, so simultaneous signals cannot overdraw
  the account.
- It never sells a dip position into the dip's own noise: no trailing
  stop, no cross-exit — only the 6% catastrophe stop.

## Limits

- **The 1.075 target was missed by a hair (1.07398); the 1.085 stretch was
  not reached.** Round 1's "structural ceiling" (1.07575 for a hindsight
  buy-and-hold) was beaten as a *score* only in the sense that live #1
  (1.08147) proves active strategies pass it — on this practice window,
  every remaining family we tested trades final for drawdown at a losing
  rate. v3 is +0.75% over v2 with every robustness window at or above
  0.99 and at least one trade in each; that is the best candidate that
  keeps the gates.
- **A window that ends mid-dip hurts.** The middle slice (steps 72–215)
  scores 0.98497 because open positions are liquidated at the dip's depth;
  the strategy needs the recovery leg that a truncated window denies it
  (v2 scored 0.98330 on the same slice). In a genuinely flat or bearish
  full-length window the reversed-window results (0.99395 / 0.99337, one
  trade each) are the relevant evidence.
- The first-half slice scores 0.99441: the ETH trend entry at step 139 is
  marked through the window's end at 144 before its wave arrives. The same
  entry is the full window's second-largest contributor; the trade-off is
  inherent to trading a confirmed trend inside a truncated window.
- The final window is recorded after entries close, so no backtest can see
  it. Parameters were chosen on plateaus across four window shapes, not on
  the single best full-window number.
