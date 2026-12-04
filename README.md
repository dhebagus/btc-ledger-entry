# BTC Ledger entry

A slow-trend trading bot for "BTC Ledger: Trade 14 Assets, Keep the Most BTC"
($50, deadline 11 Dec 2026 19:00 WIB).

- `main.py` — the bot (Python 3.13, standard library only). Reads one JSON
  candle per line on stdin, answers one JSON decision per line on stdout.
- `STRATEGY.md` — how it decides, with backtest numbers.

Strategy (v4, round 3): a two-asset book — SOL is dropped. A washout
engine buys RAY at 34% of total holdings when the last 28 candles fell
inside an intact long regime and the last 8 turn up; a trend engine puts
the remaining balance (~65%) into ETH with a faster confirmation (return
over 40 candles, slow EMA 88). Positions ride to the end of the window;
sizing uses the full free balance (the old 1% haircut is gone), still net
of reserved spends. Full write-up in STRATEGY.md.

Practice-window backtest (exact replay of the house engine): score 1.07837
(final BTC 1.09784, worst drawdown 1.77%, 2 trades);
first half 0.99318, second half 1.04201, time-reversed 0.99330.
