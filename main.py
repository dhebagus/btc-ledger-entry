"""Parameterized v3 bot family (round 2). BotV2 bookkeeping + new modules:
  grace          asset-steps after an entry fill during which the EMA
                 cross-exit does not fire (a washout entry decided one step
                 before a cross must not be stillborn)
  trail_arm      the plain `trail` exit only arms once peak close reaches
                 entry * (1 + trail_arm) (None = v2 behaviour, always on)
  wash_add       second washout tranche: while a washout position is open
                 and the close falls wash_add_drop below the average entry
                 and the last 6 candles turn up, add wash_add_pct once
                 (wash_add_cd asset-steps after the washout entry)
  conc_pct/conc_ret  concentration sizing: a trend entry whose ret_n return
                 is at least conc_ret while no other asset holds a position
                 sizes at conc_pct instead of buy_pct (None = off)
  wash_conc_pct  same idea for washout entries (only-position bonus)
"""
"""Parameterized v2 bot family. Same house-mirrored bookkeeping discipline as
v1 (settle pending at the asset's next line, reserved spends, balance-capped
sizing with a haircut), incremental EMAs identical in value to v1's batch EMA.

Params (global dict, optional per-asset overrides under key 'per_asset'):
  fast, slow     EMA periods
  ret_n          return-confirmation window (candles)
  ret_min        min return over ret_n to enter (float, e.g. 0.01)
  spread         min fast/slow EMA spread to enter (float, 0 = off)
  buy_pct        entry size, % of total holdings
  cooldown       asset-steps after an exit before re-entry
  trail          exit if close <= peak close since entry * (1-trail) (None=off)
  stop           exit if close <= avg entry fill * (1-stop) (None=off)
  fade_n/fade_min exit if return over fade_n candles < fade_min (None=off)
  fade_early     if set, the fade exit only applies within this many
                 asset-steps after the entry fill (None = always)
  last_entry     no new entries at bot-step >= this (None = off); the final
                 window is a fixed 288 steps, so a late entry cannot earn
                 back its 0.6% round-trip fee
  breadth        min number of assets (of 3) whose fast EMA is above their
                 slow EMA for any entry (0/1 = off): entries only in a
                 market-wide trend, not an isolated spike
  mode           'cross' (fast/slow EMA cross state) or 'pxema' (price vs
                 slow EMA with hysteresis bands band_in/band_out)
  wash           washout re-entry module (0 = off): in a long regime (close
                 above slow EMA * (1 - wash_band)), after a drop of wash_drop
                 over 24 candles, buy wash_pct when the last 6 candles turn
                 up; wash_cd asset-steps between washout entries
  add_pct        pyramid add size (0=off), add_n/add_min its confirmation,
                 add_gap min asset-steps between adds, max_adds cap
  guard          flatten all + pause if equity < peak equity*(1-guard) (None=off)
  guard_pause    global steps to pause entries after a guard flatten
"""
# Self-contained: stdlib only, no local module imports. The traded universe
# is defined inline here (identical to the research harness's constant).
UNIVERSE = ("ETH", "SOL", "RAY")

STEP_MS = 900_000
START = 10**12
SCALE = 10**12
HAIR_NUM, HAIR_DEN = 100, 100  # buy cap: fraction of free balance usable

DEFAULTS = dict(
    fast=24, slow=96, ret_n=48, ret_min=0.01, spread=0.0, buy_pct=33,
    cooldown=48, trail=None, stop=None, fade_n=None, fade_min=0.0,
    add_pct=0, add_n=24, add_min=0.01, add_gap=12, max_adds=0,
    guard=None, guard_pause=96, fade_early=None, last_entry=None, breadth=0,
    mode="cross", band_in=0.0, band_out=0.0,
    wash=0, wash_drop=0.025, wash_band=0.02, wash_pct=33, wash_cd=48,
    wash_stop=None, wash_trail=None, wash_trail_arm=0.06,
    grace=0, trail_arm=None, wash_add_pct=0, wash_add_drop=0.01,
    wash_add_cd=12, conc_pct=None, conc_ret=0.03, wash_conc_pct=None,
    wash_hl=0, wash_bounce=0.0, wash_noexit=0, wash_drop_n=24, wash_turn_n=6,
    rotate=0, rotate_pct=24, rotate_window=6, rotate_chase=0.015,
    early=0, early_mid=48, early_ret=0.02, early_ret48=0.0,
    early_pct=None, early_stop=0.03, early_es_min=None,
)


class BotV4:
    def __init__(self, params=None):
        p = dict(DEFAULTS)
        if params:
            p.update(params)
        self.p = p
        self.per = {}
        for a in UNIVERSE:
            q = dict(p)
            q.pop("per_asset", None)
            if params and "per_asset" in params and a in params["per_asset"]:
                q.update(params["per_asset"][a])
            self.per[a] = q
        self.balance = START
        self.reserved = 0
        self.rotate_target = None  # asset whose washout entry awaits funding
        self.rotate_armed = False  # the funding trim has been decided
        self.latest_close = {}
        self.peak_equity = START
        self.pause_until = -1  # global step index
        self.st = {a: self._fresh() for a in UNIVERSE}

    @staticmethod
    def _fresh():
        return {
            "closes": [], "qty": 0, "pending": None, "last_exit_idx": -10**9,
            "idx": 0, "ef": None, "ef_prev": None, "es": None, "es_prev": None,
            "em": None, "em_prev": None,
            "entry_px": 0.0, "peak_close": 0, "adds": 0, "last_add_idx": -10**9,
            "entry_idx": -10**9, "last_wash_idx": -10**9,
            "wash_mem_step": -10**9, "wash_mem_close": 0,
            "wash_pos": False, "pend_wash": False, "wash_add_done": False,
            "early_pos": False, "pend_early": False,
        }

    # -- bookkeeping -----------------------------------------------------
    def _settle(self, st, t, open_p):
        if st["pending"] is None:
            return
        side, pt, amt = st["pending"]
        was_wash = st["pend_wash"]
        was_early = st["pend_early"]
        st["pending"] = None
        st["pend_wash"] = False
        st["pend_early"] = False
        if t == pt + STEP_MS:
            if side == "buy":
                qty = (amt * 9970 // 10000) * SCALE // open_p
                if qty > 0:
                    if was_wash and st["qty"] == 0:
                        st["wash_pos"] = True
                    if was_early and st["qty"] == 0:
                        st["early_pos"] = True
                    if st["qty"] > 0:
                        st["entry_px"] = (
                            st["entry_px"] * st["qty"] + open_p * qty
                        ) / (st["qty"] + qty)
                    else:
                        st["entry_px"] = float(open_p)
                        st["peak_close"] = 0
                        st["adds"] = 0
                        st["entry_idx"] = st["idx"]
                    st["qty"] += qty
                    self.balance -= amt
                self.reserved -= amt
            else:
                qty = amt if amt <= st["qty"] else st["qty"]
                if qty > 0:
                    self.balance += (qty * open_p // SCALE) * 9970 // 10000
                    st["qty"] -= qty
                    if st["qty"] == 0:
                        st["entry_px"] = 0.0
                        st["peak_close"] = 0
                        st["adds"] = 0
                        st["wash_pos"] = False
                        st["wash_add_done"] = False
                        st["early_pos"] = False
        elif side == "buy":
            self.reserved -= amt

    def _total(self):
        return self.balance + sum(
            self.st[a]["qty"] * self.latest_close[a] // SCALE
            for a in UNIVERSE
            if a in self.latest_close
        )

    def _buy(self, st, t, pct_want):
        """Balance-capped buy: returns decision or None."""
        total = self._total()
        avail = self.balance - self.reserved
        if total <= 0 or avail <= 0:
            return None
        spend = min(total * pct_want // 100, avail * HAIR_NUM // HAIR_DEN)
        pct = spend * 100 // total
        if pct < 20:
            return None
        spend = total * pct // 100
        if spend <= 0 or spend > avail:
            return None
        self.reserved += spend
        st["pending"] = ("buy", t, spend)
        return ("buy", pct)

    def _sell_all(self, st, t):
        st["last_exit_idx"] = st["idx"]
        st["pending"] = ("sell", t, st["qty"])
        return ("sell", 100)

    def _sell_pct(self, st, t, pct, close_p):
        """Partial sell of pct% of total holdings' worth of this asset,
        mirroring the house's sell sizing (want = equity*pct//100, then
        qty = want*SCALE//close, capped at the position)."""
        total = self._total()
        want = total * pct // 100
        q = want * SCALE // close_p
        if q <= 0:
            return None
        if q > st["qty"]:
            q = st["qty"]
        st["pending"] = ("sell", t, q)
        return ("sell", pct)

    def _others_in(self, asset):
        """True if any other asset holds a position or a pending buy."""
        for a in UNIVERSE:
            if a == asset:
                continue
            sa = self.st[a]
            if sa["qty"] > 0:
                return True
            if sa["pending"] is not None and sa["pending"][0] == "buy":
                return True
        return False

    # -- main ------------------------------------------------------------
    def decide(self, step, cd):
        asset = cd["asset"]
        q = self.per[asset]
        st = self.st[asset]
        t = cd["t"]
        close_p = cd["c"]
        st["idx"] += 1
        self._settle(st, t, cd["o"])
        self.latest_close[asset] = close_p
        st["closes"].append(close_p)
        if st["qty"] > 0 and close_p > st["peak_close"]:
            st["peak_close"] = close_p

        # incremental EMAs (same values as v1's batch computation)
        closes = st["closes"]
        if st["ef"] is None:
            st["ef"] = st["es"] = st["em"] = float(close_p)
            st["ef_prev"] = st["es_prev"] = st["em_prev"] = float(close_p)
        else:
            kf = 2.0 / (q["fast"] + 1)
            ks = 2.0 / (q["slow"] + 1)
            km = 2.0 / (q["early_mid"] + 1)
            st["ef_prev"] = st["ef"]
            st["ef"] = close_p * kf + st["ef"] * (1.0 - kf)
            st["es_prev"] = st["es"]
            st["es"] = close_p * ks + st["es"] * (1.0 - ks)
            st["em_prev"] = st["em"]
            st["em"] = close_p * km + st["em"] * (1.0 - km)

        # equity guard (portfolio level, evaluated on every line)
        total = self._total()
        if total > self.peak_equity:
            self.peak_equity = total
        guard_hit = (
            q["guard"] is not None
            and self.peak_equity > 0
            and total < self.peak_equity * (1.0 - q["guard"])
        )
        if guard_hit:
            self.pause_until = max(self.pause_until, step + q["guard_pause"])
            if st["qty"] > 0 and st["pending"] is None:
                return self._sell_all(st, t)
            return None

        # funding rotation: a washout signal on a flat asset could not be
        # funded from the free balance; trim the open trend position (never
        # a dip position) once so the dip entry can be funded when the
        # trim settles
        if (
            q["rotate"] > 0
            and self.rotate_target is not None
            and not self.rotate_armed
            and asset != self.rotate_target
            and st["qty"] > 0
            and not st["wash_pos"]
            and not st["early_pos"]
            and st["pending"] is None
        ):
            d = self._sell_pct(st, t, q["rotate_pct"], close_p)
            if d is not None:
                self.rotate_armed = True
                return d

        # early-trend position (entered before the slow EMA warmed up):
        # hard stop until it converts to a normal position at the gate
        if st["qty"] > 0 and st["early_pos"]:
            if len(closes) >= q["slow"] + 2:
                st["early_pos"] = False
            elif (
                q["early_stop"] is not None
                and st["entry_px"] > 0
                and close_p <= st["entry_px"] * (1.0 - q["early_stop"])
                and st["pending"] is None
            ):
                return self._sell_all(st, t)
        # early-trend entry: strong short-window momentum while the slow
        # EMA is still warming up (a window that starts mid-trend)
        if (
            q["early"] > 0
            and st["qty"] == 0
            and st["pending"] is None
            and len(closes) < q["slow"] + 2
            and len(closes) > 49
            and step > self.pause_until
            and (q["last_entry"] is None or step < q["last_entry"])
            and st["idx"] - st["last_exit_idx"] >= q["cooldown"]
            and close_p > st["em"]
            and (
                q["early_es_min"] is None
                or close_p > st["es"] * (1.0 + q["early_es_min"])
            )
            and closes[-1] / closes[-25] - 1.0 >= q["early_ret"]
            and closes[-1] / closes[-49] - 1.0 >= q["early_ret48"]
        ):
            d = self._buy(st, t, q["early_pct"] or q["buy_pct"])
            if d is not None:
                st["pend_early"] = True
                return d

        if len(closes) < q["slow"] + 2:
            return None
        ef, es = st["ef"], st["es"]
        ef_prev, es_prev = st["ef_prev"], st["es_prev"]

        if st["qty"] > 0:
            # exits
            if (
                q["wash_stop"] is not None
                and st["wash_pos"]
                and st["entry_px"] > 0
                and close_p <= st["entry_px"] * (1.0 - q["wash_stop"])
            ):
                return self._sell_all(st, t)
            if (
                q["wash_trail"] is not None
                and st["wash_pos"]
                and st["entry_px"] > 0
                and st["peak_close"] >= st["entry_px"] * (1.0 + q["wash_trail_arm"])
                and close_p <= st["peak_close"] * (1.0 - q["wash_trail"])
            ):
                return self._sell_all(st, t)
            if q["mode"] == "pxema":
                if close_p < es * (1.0 - q["band_out"]):
                    return self._sell_all(st, t)
            elif ef < es and ef_prev >= es_prev:
                # a washout (dip) position younger than `grace` asset-steps
                # ignores the cross: the cross at a dip bottom is the noise
                # the washout engine exists to buy through, and v2 already
                # keeps positions entered after a cross until the next one
                if q["wash_noexit"] and st["wash_pos"]:
                    pass  # dip positions ride; only wash_stop guards them
                elif not (
                    st["wash_pos"]
                    and st["idx"] - st["entry_idx"] <= q["grace"]
                ):
                    return self._sell_all(st, t)
            if q["trail"] is not None and st["peak_close"] > 0:
                armed = (
                    q["trail_arm"] is None
                    or st["entry_px"] <= 0
                    or st["peak_close"] >= st["entry_px"] * (1.0 + q["trail_arm"])
                )
                if armed and close_p <= st["peak_close"] * (1.0 - q["trail"]):
                    return self._sell_all(st, t)
            if q["stop"] is not None and st["entry_px"] > 0:
                if close_p <= st["entry_px"] * (1.0 - q["stop"]):
                    return self._sell_all(st, t)
            if q["fade_n"] is not None and len(closes) > q["fade_n"]:
                # the fade exit guards trend entries only: a washout (dip)
                # entry is expected to see weak short-window returns first
                early_ok = (
                    not st["wash_pos"]
                    and (
                        q["fade_early"] is None
                        or st["idx"] - st["entry_idx"] <= q["fade_early"]
                    )
                )
                if early_ok and closes[-1] / closes[-q["fade_n"] - 1] - 1.0 < q["fade_min"]:
                    return self._sell_all(st, t)
            # washout second tranche: the dip deepened after the first
            # entry and turns up again -> average in once, lower
            if (
                q["wash_add_pct"] > 0
                and st["wash_pos"]
                and not st["wash_add_done"]
                and st["entry_px"] > 0
                and st["idx"] - st["entry_idx"] >= q["wash_add_cd"]
                and len(closes) > 7
                and close_p <= st["entry_px"] * (1.0 - q["wash_add_drop"])
                and closes[-1] / closes[-7] - 1.0 > 0.0
            ):
                d = self._buy(st, t, q["wash_add_pct"])
                if d is not None:
                    st["wash_add_done"] = True
                    return d
            # pyramid add
            if (
                q["add_pct"] > 0
                and st["adds"] < q["max_adds"]
                and st["idx"] - st["last_add_idx"] >= q["add_gap"]
                and len(closes) > q["add_n"]
                and ef > es
                and closes[-1] / closes[-q["add_n"] - 1] - 1.0 > q["add_min"]
            ):
                d = self._buy(st, t, q["add_pct"])
                if d is not None:
                    st["adds"] += 1
                    st["last_add_idx"] = st["idx"]
                    return d
            return None

        # entries
        if step <= self.pause_until:
            return None
        # washout memory retry: a signal that fired while the balance was
        # committed elsewhere stays live for a few steps while the price
        # has not run away and the regime is intact; the funding trim (if
        # any) has settled by now
        if q["rotate"] > 0 and st["wash_mem_close"] > 0:
            if (
                step - st["wash_mem_step"] > q["rotate_window"]
                or close_p > st["wash_mem_close"] * (1.0 + q["rotate_chase"])
            ):
                st["wash_mem_close"] = 0
                if self.rotate_target == asset:
                    self.rotate_target = None
                    self.rotate_armed = False
            elif (
                st["pending"] is None
                and close_p > es * (1.0 - q["wash_band"])
            ):
                d = self._buy(st, t, q["wash_pct"])
                if d is not None:
                    st["last_wash_idx"] = st["idx"]
                    st["pend_wash"] = True
                    st["wash_mem_close"] = 0
                    if self.rotate_target == asset:
                        self.rotate_target = None
                        self.rotate_armed = False
                    return d
        # washout re-entry: long regime intact, sharp drop, first turn up
        # (short-horizon mean reversion: not subject to last_entry)
        if (
            q["wash"] > 0
            and st["idx"] - st["last_wash_idx"] >= q["wash_cd"]
            and len(closes) > q["wash_drop_n"] + 1
            and close_p > es * (1.0 - q["wash_band"])
            and closes[-1] / closes[-q["wash_drop_n"] - 1] - 1.0 <= -q["wash_drop"]
            and closes[-1] / closes[-q["wash_turn_n"] - 1] - 1.0 > q["wash_bounce"]
            and (
                q["wash_hl"] == 0
                or min(closes[-6:]) > min(closes[-12:-6])
            )
        ):
            wpct = q["wash_pct"]
            if q["wash_conc_pct"] is not None and not self._others_in(asset):
                wpct = q["wash_conc_pct"]
            d = self._buy(st, t, wpct)
            if d is not None:
                st["last_wash_idx"] = st["idx"]
                st["pend_wash"] = True
                return d
            # unfunded washout signal: remember it and ask the funding
            # rotation to free the balance from a trend position
            if (
                q["rotate"] > 0
                and st["pending"] is None
                and st["wash_mem_close"] == 0
                and self.rotate_target is None
            ):
                st["wash_mem_step"] = step
                st["wash_mem_close"] = close_p
                self.rotate_target = asset
                self.rotate_armed = False
        if q["last_entry"] is not None and step >= q["last_entry"]:
            return None
        if st["idx"] - st["last_exit_idx"] < q["cooldown"]:
            return None
        if len(closes) <= q["ret_n"]:
            return None
        if q["mode"] == "pxema":
            if not (close_p > es * (1.0 + q["band_in"])):
                return None
        elif not (ef > es and ef >= es * (1.0 + q["spread"])):
            return None
        if closes[-1] / closes[-q["ret_n"] - 1] - 1.0 <= q["ret_min"]:
            return None
        if q["breadth"] > 0:
            n_up = 0
            for a in UNIVERSE:
                sa = self.st[a]
                if sa["ef"] is not None and sa["es"] is not None and sa["ef"] > sa["es"]:
                    n_up += 1
            if n_up < q["breadth"]:
                return None
        bpct = q["buy_pct"]
        if (
            q["conc_pct"] is not None
            and not self._others_in(asset)
            and closes[-1] / closes[-q["ret_n"] - 1] - 1.0 >= q["conc_ret"]
        ):
            bpct = q["conc_pct"]
        return self._buy(st, t, bpct)
