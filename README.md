# BTC Ledger entry

A slow-trend trading bot for "BTC Ledger: Trade 14 Assets, Keep the Most BTC"
($50, deadline 11 Dec 2026 19:00 WIB).

- `main.py` — the bot (Python 3.13, standard library only). Reads one JSON
  candle per line on stdin, answers one JSON decision per line on stdout.
- `STRATEGY.md` — how it decides, with backtest numbers.

Strategy: per asset, buy 33% of total holdings when EMA(24) is above EMA(96)
and the last 48 candles rose more than 1%; sell 100% on the cross back down;
wait 48 steps after an exit before re-entering.

Practice-window backtest (local replay of the house rules): score 1.04369
(final BTC 1.06455, worst drawdown 1.96%, 5 trades, 0.00814 BTC fees).
