# BTC Ledger bot r4: core-plus-satellite volatility-normalized trend rotation (ETH/SOL/RAY in BTC).
# Round 4 (10 Dec 2026): adds an early core lane and a breadth gate over the r3 rotation;
# satellite trailing stop widened to 11x vol and trend-break exit moved to z72 < -0.8
# (paired bootstrap vs r3b: practice +0.40pt, block-24 median +0.67pt).
#
# Score = final BTC x (1 - worst drawdown), so drawdown is budgeted first and risk is spent
# only on statistically clear trends. Two layers:
#   core: an early partial-horizon leader entry (z72 > 1.0 on as few as 12 bars, 12-step
#         breakout, positive 12-step return) sized 60%, held with a wide exit (trailing stop
#         max(2%, 12x 32-step vol) or z72 < -0.8) and pyramided toward full exposure while
#         z72 > 1.1. It captures young trends the slow lane enters late.
#   satellite: the r3 two-lane z-score rotation for the remaining capital (slow z72 > 0.55,
#         fast z24 > 1.8, 24-step breakout, breadth >= 2 assets with z72 > 0), volatility-
#         targeted sizing capped by signal strength, trailing stop max(1.5%, 11x vol),
#         z72 < -0.8 trend break, 4.5% equity drawdown cap. At most two assets held.
# A late fallback guarantees at least one filled trade.
#
# Portfolio tracking mirrors the ledger exactly: fills are applied when the asset's next candle
# arrives (at its open, with the 0.3% fee). Buys are only decided when every pending fill for
# the current step belongs to an asset whose line has already arrived this step, so total
# holdings are known exactly as the engine computes them; sell-100 decisions are always safe.
import json, math, sys

STEP_MS = 900_000
START = 1_000_000_000_000
QPU = 10 ** 12
ORDER = {"ETH": 0, "SOL": 1, "RAY": 2}

P = dict(ze_slow=0.55, ze_fast=1.8, z_strong=0.95, z_exit=-0.8, z_add=1.1, z_add_fast=2.2,
         add_gap=2, margin_z=0.5, stop_min=0.015, stop_vol_mult=11.0, dd_cap=0.045,
         dd_cooldown=16, cooldown=6, minhold=6, topn=2, exposure=1.0, voltarget=0.004,
         init_frac=0.45, init_frac_fast=0.25, init_frac_strong=0.85, zcap_base=15,
         zcap_slope=25, vol_floor=0.0025, breadth_min=2,
         core_z=1.0, core_pct=60, core_exit_z=-0.8, core_stop_min=0.02, core_stop_mult=12.0,
         core_cooldown=12,
         fallback_step=200, fallback_hard_step=280, fallback_pct=20)

def after_fee(x): return x * 9970 // 10000
def value(q, p): return q * p // QPU

class Bot:
    def __init__(self):
        self.btc = START
        self.qty = {}
        self.latest = {}
        self.hist = {}
        self.pending = []  # {asset, side, amount (spend|qty), t}
        self.cur_t = None
        self.step = -1
        self.trades = 0
        self.peak_eq = float(START)
        self.peak_px = {}
        self.entry_step = {}
        self.last_add = {}
        self.cooldown_until = {}
        self.force_exit = set()
        self.fallback_done = False
        self.core = None

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += value(q, self.latest[a])
        return e

    def apply_fills_for(self, asset, open_px, t):
        keep = []
        for o in self.pending:
            if o["asset"] != asset:
                keep.append(o); continue
            if t == o["t"] + STEP_MS:
                if o["side"] == "buy":
                    q = after_fee(o["amount"]) * QPU // open_px
                    if q > 0:
                        self.btc -= o["amount"]
                        self.qty[asset] = self.qty.get(asset, 0) + q
                        self.trades += 1
                else:
                    gross = value(o["amount"], open_px)
                    self.btc += after_fee(gross)
                    self.qty[asset] = self.qty.get(asset, 0) - o["amount"]
                    self.trades += 1
        self.pending = keep

    def drop_stale_pending(self):
        # A pending whose fill step has passed without its asset's line was rejected (no candle).
        self.pending = [o for o in self.pending if o["t"] + STEP_MS >= self.cur_t]

    def unseen_pending(self, asset):
        idx = ORDER.get(asset, 99)
        return any(ORDER.get(o["asset"], 99) > idx and o["t"] + STEP_MS == self.cur_t for o in self.pending)

    # ---------- signals ----------
    def vol(self, a, h):
        cs = self.hist.get(a, [])
        hh = min(h, len(cs) - 1)
        if hh < 8: return None
        rets = [math.log(cs[i] / cs[i-1]) for i in range(len(cs)-hh, len(cs))]
        m = sum(rets) / len(rets)
        return (sum((x-m)**2 for x in rets) / len(rets)) ** 0.5

    def ret(self, a, h):
        cs = self.hist.get(a, [])
        if len(cs) < h + 1: return None
        return math.log(cs[-1] / cs[-1-h])

    def zscore(self, a, h):
        cs = self.hist.get(a, [])
        hh = min(h, len(cs) - 1)
        if hh < 12: return None
        v = self.vol(a, 48); r = self.ret(a, hh)
        if v is None or r is None or v <= 0: return None
        return r / (v * math.sqrt(hh))

    def breakout(self, a, h):
        # True when the latest close exceeds every close of the previous h steps.
        cs = self.hist.get(a, [])
        return len(cs) >= h + 1 and cs[-1] > max(cs[-h-1:-1])

    def pos_value(self, a):
        q = self.qty.get(a, 0)
        return value(q, self.latest[a]) if q > 0 else 0

    def affordable(self, pct, eq):
        waiting = sum(x["amount"] for x in self.pending if x["side"] == "buy")
        return eq * pct / 100 <= self.btc - waiting

    def do_buy(self, asset, pct, eq):
        spend = int(eq) * pct // 100
        self.pending.append({"asset": asset, "side": "buy", "amount": spend, "t": self.cur_t})
        return {"action": "buy", "pct": pct}

    def do_sell_all(self, asset):
        q = self.qty.get(asset, 0)
        if q <= 0:
            return {"action": "hold"}
        self.pending.append({"asset": asset, "side": "sell", "amount": q, "t": self.cur_t})
        return {"action": "sell", "pct": 100}

    # ---------- decision ----------
    def decide(self, line):
        try:
            c = json.loads(line)
            asset = c["asset"]; t = c["t"]
            o = int(c["open"]); cl = int(c["close"])
            if not isinstance(asset, str) or type(t) is not int or o <= 0 or cl <= 0:
                return {"action": "hold"}
        except Exception:
            return {"action": "hold"}
        if t != self.cur_t:
            self.cur_t = t; self.step += 1
            self.drop_stale_pending()
        self.apply_fills_for(asset, o, t)
        self.latest[asset] = cl
        self.hist.setdefault(asset, []).append(cl)
        k = self.step
        eq = float(self.equity())
        if eq > self.peak_eq: self.peak_eq = eq
        held = [a for a in ORDER if self.qty.get(a, 0) > 0]
        pend_assets = {x["asset"] for x in self.pending}
        z72 = {a: self.zscore(a, 72) for a in ORDER}
        z24 = {a: self.zscore(a, 24) for a in ORDER}
        for a in held:
            px = float(self.hist[a][-1])
            if px > self.peak_px.get(a, 0): self.peak_px[a] = px
        dd = 1 - eq / self.peak_eq if self.peak_eq > 0 else 0.0
        breadth = sum(1 for a in ORDER if z72[a] is not None and z72[a] > 0)
        exact = not self.unseen_pending(asset)
        # eligibility fallback
        if not self.fallback_done and self.trades == 0 and asset not in pend_assets and exact:
            if k >= P["fallback_hard_step"]:
                self.fallback_done = True
                self.entry_step[asset] = k; self.last_add[asset] = k; self.peak_px[asset] = float(cl)
                return self.do_buy(asset, P["fallback_pct"], eq)
            if k >= P["fallback_step"]:
                cand = [(z72[a], a) for a in ORDER if z72[a] is not None]
                best_a = max(cand)[1] if cand else "ETH"
                if asset == best_a:
                    self.fallback_done = True
                    self.entry_step[asset] = k; self.last_add[asset] = k; self.peak_px[asset] = float(cl)
                    return self.do_buy(asset, P["fallback_pct"], eq)
        if asset in self.force_exit and asset in held and asset not in pend_assets:
            self.force_exit.discard(asset)
            self.cooldown_until[asset] = k + 2
            self.peak_px.pop(asset, None)
            if self.core == asset: self.core = None
            return self.do_sell_all(asset)
        if dd > P["dd_cap"] and asset in held and asset not in pend_assets:
            self.cooldown_until[asset] = k + P["dd_cooldown"]
            self.peak_px.pop(asset, None)
            if self.core == asset: self.core = None
            if len(held) == 1: self.peak_eq = eq
            return self.do_sell_all(asset)
        if asset in held and asset not in pend_assets:
            px = float(cl); age = k - self.entry_step.get(asset, k)
            v = self.vol(asset, 32) or 0.004
            z = z72.get(asset)
            if self.core == asset:
                cstop = max(P["core_stop_min"], P["core_stop_mult"] * v)
                peak = self.peak_px.get(asset, px)
                if age >= 2 and peak > 0 and px < peak * (1 - cstop):
                    self.cooldown_until[asset] = k + P["core_cooldown"]
                    self.peak_px.pop(asset, None); self.core = None
                    return self.do_sell_all(asset)
                if age >= 8 and z is not None and z < P["core_exit_z"]:
                    self.cooldown_until[asset] = k + P["core_cooldown"]
                    self.peak_px.pop(asset, None); self.core = None
                    return self.do_sell_all(asset)
                if exact and z is not None and z > P["z_add"] and k - self.last_add.get(asset, -99) >= P["add_gap"]:
                    target = P["exposure"] * eq * (1.0 if len(held) == 1 else 0.6)
                    need = target - self.pos_value(asset)
                    if need >= 0.20 * eq:
                        pct = int(min(100, max(20, round(need / eq * 100))))
                        if self.affordable(pct, eq):
                            self.last_add[asset] = k
                            return self.do_buy(asset, pct, eq)
                return {"action": "hold"}
            stop = max(P["stop_min"], P["stop_vol_mult"] * v)
            peak = self.peak_px.get(asset, px)
            if age >= 2 and peak > 0 and px < peak * (1 - stop):
                self.cooldown_until[asset] = k + P["cooldown"]; self.peak_px.pop(asset, None)
                return self.do_sell_all(asset)
            if age >= P["minhold"] and z is not None and z < P["z_exit"]:
                self.cooldown_until[asset] = k + P["cooldown"]; self.peak_px.pop(asset, None)
                return self.do_sell_all(asset)
            add_ok = (z is not None and z > P["z_add"]) or (z24.get(asset) is not None and z24[asset] > P["z_add_fast"])
            if exact and add_ok and k - self.last_add.get(asset, -99) >= P["add_gap"]:
                target = P["exposure"] * eq / max(1, len(held))
                need = target - self.pos_value(asset)
                if need >= 0.20 * eq:
                    pct = int(min(100, max(20, round(need / eq * 100))))
                    if self.affordable(pct, eq):
                        self.last_add[asset] = k
                        return self.do_buy(asset, pct, eq)
            return {"action": "hold"}
        # entry
        if asset in pend_assets or asset in held or not exact:
            return {"action": "hold"}
        # core lane: early partial-horizon leader entry
        if self.core is None:
            s72c = z72.get(asset)
            r12c = self.ret(asset, 12)
            if (s72c is not None and s72c > P["core_z"] and self.breakout(asset, 12)
                    and r12c is not None and r12c > 0
                    and k >= self.cooldown_until.get(asset, -1) and dd <= P["dd_cap"] * 0.7):
                cand = [(z72[a], a) for a in ORDER if z72[a] is not None]
                leader = max(cand)[1] if cand else None
                if asset == leader:
                    size = P["core_pct"]
                    if not self.affordable(size, eq):
                        waiting = sum(x["amount"] for x in self.pending if x["side"] == "buy")
                        size = int((self.btc - waiting) / eq * 100) if eq > 0 else 0
                    if size >= 20:
                        self.core = asset
                        self.entry_step[asset] = k; self.last_add[asset] = k; self.peak_px[asset] = float(cl)
                        return self.do_buy(asset, size, eq)
        s72 = z72.get(asset); s24 = z24.get(asset)
        slow = s72 is not None and s72 > P["ze_slow"]
        fast = s24 is not None and s24 > P["ze_fast"]
        strong = s72 is not None and s72 > P["z_strong"]
        if not (slow or fast):
            return {"action": "hold"}
        if k < self.cooldown_until.get(asset, -1):
            return {"action": "hold"}
        if dd > P["dd_cap"] * 0.7:
            return {"action": "hold"}
        if breadth < P["breadth_min"] and not strong:
            return {"action": "hold"}
        r12 = self.ret(asset, 12)
        if r12 is None or r12 <= 0:
            return {"action": "hold"}
        if not self.breakout(asset, 24):
            return {"action": "hold"}
        def rank_z(a):
            z = z72.get(a)
            return z if z is not None else (z24.get(a) if z24.get(a) is not None else -1e9)
        ranked = sorted([a for a in ORDER if (z72.get(a) is not None and z72[a] > P["ze_slow"]) or (z24.get(a) is not None and z24[a] > P["ze_fast"])], key=lambda a: -rank_z(a))
        if asset not in ranked[:P["topn"]]:
            return {"action": "hold"}
        if len(held) >= P["topn"]:
            weakest = min(held, key=rank_z)
            if rank_z(asset) <= rank_z(weakest) + P["margin_z"]:
                return {"action": "hold"}
            self.force_exit.add(weakest)
            return {"action": "hold"}
        v = max(self.vol(asset, 48) or 0.004, P["vol_floor"])
        frac = P["init_frac_strong"] if strong else (P["init_frac"] if slow else P["init_frac_fast"])
        size = int(max(20, min(100, round(100 * P["voltarget"] / v * frac))))
        zc = s72 if s72 is not None else s24
        if zc is not None and not strong:
            size = min(size, int(max(20, round(P["zcap_base"] + P["zcap_slope"] * zc))))
        if not self.affordable(size, eq):
            waiting = sum(x["amount"] for x in self.pending if x["side"] == "buy")
            size = int((self.btc - waiting) / eq * 100) if eq > 0 else 0
            if size < 20:
                return {"action": "hold"}
        self.entry_step[asset] = k; self.last_add[asset] = k; self.peak_px[asset] = float(cl)
        return self.do_buy(asset, size, eq)

def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()

main()
