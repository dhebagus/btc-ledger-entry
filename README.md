# BTC Ledger entry

A slow-trend trading bot for "BTC Ledger: Trade 14 Assets, Keep the Most BTC"
($50, deadline 11 Dec 2026 19:00 WIB).

- `main.py` — the bot (Python 3.13, standard library only). Reads one JSON
  candle per line on stdin, answers one JSON decision per line on stdout.
- `STRATEGY.md` — how it decides, with backtest numbers.

Strategy (v2): per asset, a trend engine buys 45% of total holdings when
EMA(24) is above EMA(96) and the last 48 candles rose more than 1% (no trend
entries at step 216 or later), and a washout engine buys 33% when the last 24
candles fell at least 1.3% inside an intact long regime and the last 6 turn
up; sell 100% on the EMA cross back down; wait 48 steps after an exit.

Practice-window backtest (exact replay of the house engine): score 1.06594
(final BTC 1.09128, worst drawdown 2.32%, 5 trades, 0.00824 BTC fees);
first half 0.99898, second half 1.02909, time-reversed 0.99312.
