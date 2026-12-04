# BTC Ledger bot: slow EMA trend, 12-hour return confirmation, 33% sizing.
#
# Strategy (full write-up in STRATEGY.md): per asset, enter 33% of total holdings
# when the 24-candle EMA is above the 96-candle EMA and the last 48 candles
# (12 hours) rose more than 1%; exit 100% on the EMA cross back down; wait 48
# steps (12 hours) after an exit before re-entering. Pure function of the candle
# closes: no randomness, no clock, no network, deterministic across runs.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle per line on stdin, exactly
# one JSON decision per line on stdout, in lockstep, then exit at EOF.
#   in:  {"asset":"ETH","t":<close ms>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}
#   out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}  (N whole 20..100)
# Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit.
#
# Fill accounting, mirrored from the house rules (competition.yaml):
#   - An order decided on an asset's line fills at the open of that asset's
#     next candle, i.e. when its next line closes exactly 15 minutes later.
#     A later line means the order was rejected (no candle at the next step).
#   - Buy N: spend = floor(E * N / 100), E = total holdings; fills at next open
#     with a 0.3% fee; balance falls by the spend at the fill.
#   - Sell 100: sells the whole position (the computed amount is always at
#     least the position); proceeds are the value at the next open less 0.3%.
#   - A buy is only sent when its spend fits the BTC balance less the spends of
#     buys still waiting to fill, so the replay never rejects it.
# All money math is exact integers (pBTC); only the EMA signal uses floats.

import json
import sys

STEP_MS = 15 * 60_000
START_PBTC = 1_000_000_000_000  # 1.0 BTC
FEE_NUM = 9970  # 0.3% fee: multiply by 9970/10000
FEE_DEN = 10_000
SCALE = 1_000_000_000_000  # 10^12, pBTC per BTC / units per whole unit

FAST_N = 24
SLOW_N = 96
RET_N = 48
RET_MIN = 0.01
BUY_PCT = 33
SELL_PCT = 100
COOLDOWN = 48  # steps to wait after an exit before re-entering

HOLD = {"action": "hold"}
ASSETS = ("ETH", "SOL", "RAY")


def value_pbtc(qty, price):
    """value(q, p) = floor(q * p / 10^12), the house's marking rule."""
    return qty * price // SCALE


class AssetState:
    __slots__ = ("closes", "qty", "pending", "last_exit_idx", "idx")

    def __init__(self):
        self.closes = []          # close prices (int pBTC) in arrival order
        self.qty = 0              # position, in 10^-12 units
        self.pending = None       # None or (side, t_decided, spend_pbtc | qty)
        self.last_exit_idx = -10 ** 9
        self.idx = 0              # lines seen for this asset


def ema_last_two(closes, n):
    """Return (ema[-1], ema[-2]) for period n, computed from the closes list."""
    k = 2.0 / (n + 1)
    e = float(closes[0])
    prev = e
    for c in closes[1:]:
        prev = e
        e = c * k + e * (1.0 - k)
    return e, prev


def main():
    balance = START_PBTC
    states = {a: AssetState() for a in ASSETS}
    latest_close = {}
    reserved = 0  # pBTC reserved by buy orders still waiting to fill

    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        try:
            c = json.loads(line)
        except ValueError:
            out.write('{"action":"hold"}\n')
            out.flush()
            continue
        if not isinstance(c, dict):
            out.write('{"action":"hold"}\n')
            out.flush()
            continue
        asset = c.get("asset")
        t = c.get("t")
        open_s = c.get("open")
        close_s = c.get("close")
        if (
            asset not in states
            or type(t) is not int
            or not isinstance(open_s, str)
            or not open_s.isascii()
            or not open_s.isdigit()
            or not isinstance(close_s, str)
            or not close_s.isascii()
            or not close_s.isdigit()
            or len(open_s) > 20
            or len(close_s) > 20
        ):
            out.write('{"action":"hold"}\n')
            out.flush()
            continue

        st = states[asset]
        open_p = int(open_s)
        close_p = int(close_s)
        st.idx += 1

        # Settle the pending order for this asset: it filled at this candle's
        # open only when this is the very next step; otherwise it was rejected.
        if st.pending is not None:
            side, pt, amt = st.pending
            st.pending = None
            if t == pt + STEP_MS:
                if side == "buy":
                    qty = (amt * FEE_NUM // FEE_DEN) * SCALE // open_p
                    if qty > 0:
                        st.qty += qty
                        balance -= amt
                    reserved -= amt
                else:  # sell
                    qty = amt if amt <= st.qty else st.qty
                    if qty > 0:
                        balance += value_pbtc(qty, open_p) * FEE_NUM // FEE_DEN
                        st.qty -= qty
            elif side == "buy":
                reserved -= amt

        latest_close[asset] = close_p
        st.closes.append(close_p)

        decision = HOLD
        closes = st.closes
        if len(closes) >= SLOW_N + 2 and len(closes) > RET_N:
            ef, ef_prev = ema_last_two(closes, FAST_N)
            es, es_prev = ema_last_two(closes, SLOW_N)
            if st.qty > 0:
                # Exit everything on the EMA cross back down.
                if ef < es and ef_prev >= es_prev:
                    st.last_exit_idx = st.idx
                    st.pending = ("sell", t, st.qty)
                    decision = {"action": "sell", "pct": SELL_PCT}
            elif st.idx - st.last_exit_idx >= COOLDOWN:
                # Enter only on a confirmed uptrend: fast above slow and the
                # last 48 candles up more than 1%.
                if ef > es and closes[-RET_N - 1] > 0 and closes[-1] / closes[-RET_N - 1] - 1.0 > RET_MIN:
                    total = balance + sum(
                        states[a].qty * latest_close[a] // SCALE
                        for a in ASSETS
                        if a in latest_close
                    )
                    spend = total * BUY_PCT // 100
                    if spend > 0 and spend <= balance - reserved:
                        reserved += spend
                        st.pending = ("buy", t, spend)
                        decision = {"action": "buy", "pct": BUY_PCT}

        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
