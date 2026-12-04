# BTC Ledger bot v2: slow EMA trend + washout (dip) re-entry, capped sizing.
#
# Two entry engines per asset (full write-up in STRATEGY.md):
#   1. Trend: buy 45% of total holdings when EMA(24) is above EMA(96) and the
#      last 48 candles (12 hours) rose more than 1%; sell 100% when EMA(24)
#      crosses back below EMA(96); wait 48 steps after an exit. No trend
#      entries at step 216 or later: the window is a fixed 288 steps, and a
#      trend entry that late cannot earn back its 0.6% round-trip fee.
#   2. Washout: when the long regime is intact (close above EMA(96) less 3%)
#      but the last 24 candles fell at least 1.3% and the last 6 candles turn
#      up again, buy 33% -- the mid-trend dip is where this market pays best.
#      At most one washout entry per asset per 48 steps; exits use the same
#      EMA cross as trend positions.
# Buys are capped so the spend always fits the BTC balance less the spends
# still waiting to fill (with a 1% haircut), so the house never rejects one.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle per line on stdin,
# exactly one JSON decision per line on stdout, in lockstep, exit at EOF.
# Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit.
# Fill accounting mirrors the house rules exactly (integer pBTC, 0.3% fee,
# fills at the asset's next candle open), so the bot's own view of its
# balance and positions is the house's. Pure function of the candle closes:
# no randomness, no clock, no network -- the two grading runs agree.

import json
import sys

STEP_MS = 15 * 60_000
START_PBTC = 1_000_000_000_000  # 1.0 BTC
SCALE = 1_000_000_000_000  # 10^12, pBTC per BTC / units per whole unit

FAST_N = 24
SLOW_N = 96
RET_N = 48
RET_MIN = 0.01
BUY_PCT = 45
COOLDOWN = 48  # steps to wait after an exit before re-entering
LAST_ENTRY = 216  # no trend entries at this step or later (of 288)

WASH_DROP = 0.013  # 24-candle fall that marks a washout
WASH_BAND = 0.03  # close must stay above EMA(96) * (1 - band)
WASH_PCT = 33
WASH_CD = 48  # steps between washout entries on one asset

HOLD = {"action": "hold"}
ASSETS = ("ETH", "SOL", "RAY")


class AssetState:
    __slots__ = ("closes", "qty", "pending", "last_exit_idx",
                 "last_wash_idx", "idx", "ef", "ef_prev", "es", "es_prev")

    def __init__(self):
        self.closes = []          # close prices (int pBTC) in arrival order
        self.qty = 0              # position, in 10^-12 units
        self.pending = None       # None or (side, t_decided, spend | qty)
        self.last_exit_idx = -10 ** 9
        self.last_wash_idx = -10 ** 9
        self.idx = 0              # lines seen for this asset
        self.ef = None            # EMA(24) of the closes, seeded at closes[0]
        self.ef_prev = None
        self.es = None            # EMA(96) likewise
        self.es_prev = None


def main():
    balance = START_PBTC
    reserved = 0  # pBTC reserved by buy orders still waiting to fill
    states = {a: AssetState() for a in ASSETS}
    latest_close = {}
    first_t = None

    def total_holdings():
        return balance + sum(
            states[a].qty * latest_close[a] // SCALE
            for a in ASSETS
            if a in latest_close
        )

    def buy(st, t, pct_want):
        """A buy of pct_want % of total holdings, capped to the free balance
        (with a 1% haircut); returns the decision or None."""
        nonlocal reserved
        total = total_holdings()
        avail = balance - reserved
        if total <= 0 or avail <= 0:
            return None
        spend = min(total * pct_want // 100, avail * 99 // 100)
        pct = spend * 100 // total
        if pct < 20:
            return None
        spend = total * pct // 100
        if spend <= 0 or spend > avail:
            return None
        reserved += spend
        st.pending = ("buy", t, spend)
        return {"action": "buy", "pct": pct}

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

        if first_t is None:
            first_t = t
        step = (t - first_t) // STEP_MS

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
                    qty = (amt * 9970 // 10000) * SCALE // open_p
                    if qty > 0:
                        st.qty += qty
                        balance -= amt
                    reserved -= amt
                else:  # sell
                    qty = amt if amt <= st.qty else st.qty
                    if qty > 0:
                        balance += (qty * open_p // SCALE) * 9970 // 10000
                        st.qty -= qty
            elif side == "buy":
                reserved -= amt

        latest_close[asset] = close_p
        st.closes.append(close_p)

        # Incremental EMAs (the same recurrence the batch form computes).
        if st.ef is None:
            st.ef = st.es = float(close_p)
            st.ef_prev = st.es_prev = float(close_p)
        else:
            kf = 2.0 / (FAST_N + 1)
            ks = 2.0 / (SLOW_N + 1)
            st.ef_prev = st.ef
            st.ef = close_p * kf + st.ef * (1.0 - kf)
            st.es_prev = st.es
            st.es = close_p * ks + st.es * (1.0 - ks)

        decision = HOLD
        closes = st.closes
        if len(closes) >= SLOW_N + 2:
            ef, es = st.ef, st.es
            if st.qty > 0:
                # Exit everything on the EMA cross back down.
                if ef < es and st.ef_prev >= st.es_prev:
                    st.last_exit_idx = st.idx
                    st.pending = ("sell", t, st.qty)
                    decision = {"action": "sell", "pct": 100}
            else:
                # Washout entry: regime intact, sharp dip, first turn up.
                if (
                    st.idx - st.last_wash_idx >= WASH_CD
                    and len(closes) > 25
                    and close_p > es * (1.0 - WASH_BAND)
                    and closes[-1] / closes[-25] - 1.0 <= -WASH_DROP
                    and closes[-1] / closes[-7] - 1.0 > 0.0
                ):
                    d = buy(st, t, WASH_PCT)
                    if d is not None:
                        st.last_wash_idx = st.idx
                        decision = d
                # Trend entry: confirmed uptrend, not too late in the window.
                if decision is HOLD:
                    if (
                        step < LAST_ENTRY
                        and st.idx - st.last_exit_idx >= COOLDOWN
                        and len(closes) > RET_N
                        and ef > es
                        and closes[-1] / closes[-RET_N - 1] - 1.0 > RET_MIN
                    ):
                        d = buy(st, t, BUY_PCT)
                        if d is not None:
                            decision = d

        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
