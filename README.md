# BTC Ledger entry

A slow-trend trading bot for "BTC Ledger: Trade 14 Assets, Keep the Most BTC"
($50, deadline 11 Dec 2026 19:00 WIB).

- `main.py` — the bot (Python 3.13, standard library only). Reads one JSON
  candle per line on stdin, answers one JSON decision per line on stdout.
- `STRATEGY.md` — how it decides, with backtest numbers.

Strategy (v3): per asset, a trend engine buys 51% of total holdings when
EMA(24) is above EMA(96) and the last 48 candles rose more than 0.8% (no
trend entries at step 216 or later; sell 100% on the EMA cross back down),
and a washout engine buys 29% when the last 24 candles fell at least 1.6%
inside an intact long regime and the last 6 turn up. Washout positions are
not cross-sold — they ride to the end of the window, guarded only by a 6%
catastrophe stop. Wait 48 steps after an exit before re-entering.

Practice-window backtest (exact replay of the house engine): score 1.07398
(final BTC 1.09457, worst drawdown 1.88%, 3 trades, 0.00626 BTC fees);
first half 0.99441, second half 1.03183, time-reversed 0.99395.
