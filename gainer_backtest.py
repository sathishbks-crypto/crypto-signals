#!/usr/bin/env python3
"""
TOP GAINER PULLBACK TEST - the user's own manual method turned into rules

    python3 gainer_backtest.py          (last 1 year)
    python3 gainer_backtest.py prev     (the year before)

Uses the 15m data already downloaded by mtf_backtest.py (folders mtf_data / mtf_data_prev, top 100 coins).

RULES (from how the user trades by hand)
 1. Coin choice: every 15 minutes, the 5 coins that went up the most in the last 24 hours
    (at least +10%).
 2. Trend check: the coin's last 4-hour candle AND last 1-hour candle closed above their 20 EMA.
 3. Setup on 15 minutes: the last 15m candle is green and closed above the previous candle's high
    (it "climbed higher than the candle next to it").
 4. Entry: a LIMIT BUY at the middle of that green candle's body (where the pull-back wick usually
    reaches). The order waits up to 4 candles (1 hour), then is cancelled.
 5. Stop-loss: just below that green candle's low (the bottom of the wick). If that is more than
    4% away, the setup is skipped.
 6. Exit - 3 versions tested side by side (the user closes by feel, so we test 3 ways):
      A) take profit at +5% price
      B) take profit at 2 x the risk (1:2)
      C) let it run: exit when a 15m candle closes below the previous candle's low
    Every trade is closed after 24 hours at the latest.
 - LONG only, $10 per trade x 5x = $50 trade size, max 3 trades open, one per coin.
 - Fees 0.05% per side. Stop counted first when a candle touches both.
"""
import json, os, sys
from array import array
from datetime import datetime, timezone, timedelta

import mtf_backtest as mb

MARGIN, LEV = 10.0, 5
SIZE = MARGIN * LEV
FEE = 0.0005
TOP_N, MIN_GAIN = 5, 0.10
MAX_OPEN = 3
WAIT_BARS = 4
MAX_RISK = 0.04
MAX_HOLD = 96
DAYS = 365
M15, H1, H4 = mb.M15, mb.H1, mb.H4
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


class Bars:
    """compact candle store: arrays instead of lists (uses ~10x less memory)"""
    def __init__(self, c):
        self.t = array("d", (k[0] for k in c))
        self.o = array("d", (k[1] for k in c))
        self.h = array("d", (k[2] for k in c))
        self.l = array("d", (k[3] for k in c))
        self.c = array("d", (k[4] for k in c))
        self.t0 = self.t[0]

    def __len__(self):
        return len(self.t)

    def find(self, t):
        i = int((t - self.t0) // M15)
        if 0 <= i < len(self.t) and self.t[i] == t:
            return i
        lo, hi = 0, len(self.t) - 1                        # gap in data -> binary search
        while lo <= hi:
            m = (lo + hi) // 2
            if self.t[m] < t:
                lo = m + 1
            elif self.t[m] > t:
                hi = m - 1
            else:
                return m
        return None

    def bar(self, i):
        return self.o[i], self.h[i], self.l[i], self.c[i]


def load():
    if not os.path.isdir(mb.CACHE) or not os.listdir(mb.CACHE):
        print("No data. Run  python3 mtf_backtest.py" + (" prev" if mb.PREV else "") + "  first.")
        sys.exit()
    coins = {}
    files = sorted(f for f in os.listdir(mb.CACHE) if f.endswith(".json"))
    print(f"Loading {len(files)} coins ...", flush=True)
    for f in files:
        with open(os.path.join(mb.CACHE, f)) as fh:
            c = json.load(fh)
        if len(c) < 2000:
            continue
        s = f[:-5]
        f1, f4 = mb.frame(mb.aggregate(c, H1)), mb.frame(mb.aggregate(c, H4))
        for f in (f1, f4):                                   # keep only what is needed (saves memory)
            f.pop("e50", None); f.pop("e200", None); f.pop("rsi", None)
            f["c"] = [(k[0], 0, 0, 0, k[4]) for k in f["c"]]
        coins[s] = {"c": Bars(c), "f1": f1, "f4": f4}
        del c
    btc = coins["BTCUSDT"]["c"]
    end = btc.t[-1] + M15
    start = end - DAYS * 86_400_000
    return coins, start, end


def trend_ok(cd, t_close):
    for f, size in ((cd["f4"], H4), (cd["f1"], H1)):
        j = mb.last_closed(f, t_close, size)
        if j is None or j < 25 or f["c"][j][4] <= f["e20"][j]:
            return False
    return True


def find_setups(coins, start, end):
    """returns {time when the order becomes active: [(coin, limit, stop, tp5, tp2r)]}"""
    setups = {}
    times = [t for t in coins["BTCUSDT"]["c"].t if start <= t < end]
    for t in times:
        gains = []
        for s, cd in coins.items():
            b = cd["c"]
            i = b.find(t)
            if i is None or i < 97:
                continue
            g = b.c[i] / b.c[i - 96] - 1
            if g >= MIN_GAIN:
                gains.append((g, s, i))
        gains.sort(reverse=True)
        for g, s, i in gains[:TOP_N]:
            cd = coins[s]
            b = cd["c"]
            o, h, l, c = b.bar(i)
            if not (c > o and c > b.h[i - 1]):
                continue
            if not trend_ok(cd, t + M15):
                continue
            limit = (o + c) / 2
            stop = l * 0.998
            risk = (limit - stop) / limit
            if risk <= 0 or risk > MAX_RISK:
                continue
            setups.setdefault(t + M15, []).append((s, limit, stop, limit * 1.05, limit * (1 + 2 * risk)))
    return setups


def simulate(coins, setups, start, end, mode):
    pending, pos, trades = [], [], []

    def close(p, px, t, why):
        pct = (px - p["e"]) / p["e"]
        usd = SIZE * pct - SIZE * FEE - SIZE * (px / p["e"]) * FEE
        trades.append({"s": p["s"], "t_in": p["t"], "t_out": t, "e": p["e"], "x": px, "pct": pct * 100,
                       "usd": usd, "why": why})

    t = start
    while t < end:
        # 1) open trades
        keep = []
        for p in pos:
            cd = coins[p["s"]]
            i = cd["c"].find(t)
            if i is None:
                keep.append(p)
                continue
            o, h, l, c = cd["c"].bar(i)
            if l <= p["sl"]:
                close(p, min(o, p["sl"]), t, "SL")
                continue
            if mode in "AB" and h >= p["tp"]:
                close(p, max(o, p["tp"]), t, "TP")
                continue
            p["bars"] += 1
            if mode == "C" and p["bars"] > 1 and c < cd["c"].l[i - 1]:
                close(p, c, t, "TRAIL")
                continue
            if p["bars"] >= MAX_HOLD:
                close(p, c, t, "24H")
                continue
            keep.append(p)
        pos = keep
        # 2) waiting limit orders
        keep = []
        for q in pending:
            cd = coins[q["s"]]
            i = cd["c"].find(t)
            q["age"] += 1
            if i is not None:
                o, h, l, c = cd["c"].bar(i)
                if l <= q["limit"] and len(pos) < MAX_OPEN and not any(p["s"] == q["s"] for p in pos):
                    e = min(o, q["limit"])
                    p = {"s": q["s"], "e": e, "sl": q["stop"], "t": t, "bars": 0,
                         "tp": q["tp5"] if mode == "A" else q["tp2r"]}
                    if l <= p["sl"]:                       # same candle also hit the stop
                        close(p, min(e, p["sl"]), t, "SL")
                    else:
                        pos.append(p)
                    continue
            if q["age"] < WAIT_BARS:
                keep.append(q)
        pending = keep
        # 3) new setups become orders
        for s, limit, stop, tp5, tp2r in setups.get(t, []):
            if any(p["s"] == s for p in pos) or any(q["s"] == s for q in pending):
                continue
            pending.append({"s": s, "limit": limit, "stop": stop, "tp5": tp5, "tp2r": tp2r, "age": 0})
        t += M15
    for p in pos:
        close(p, coins[p["s"]]["c"].c[-1], end, "END")
    return trades


def main():
    coins, start, end = load()
    print("Finding setups ...", flush=True)
    setups = find_setups(coins, start, end)
    n_set = sum(len(v) for v in setups.values())
    res = {m: simulate(coins, setups, start, end, m) for m in "ABC"}
    ist = lambda ms: datetime.fromtimestamp(ms / 1000, IST)
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}TOP GAINER PULLBACK (your method) | {ist(start):%d-%m-%Y} -> "
        f"{ist(end):%d-%m-%Y} | top {TOP_N} gainers (24h >= +{MIN_GAIN * 100:.0f}%) | 4h + 1h trend | "
        f"limit buy at 15m candle middle | $10 x {LEV}x | fees incl.")
    say(f"Setups found: {n_set}")
    say("")
    names = {"A": "A) TP +5%", "B": "B) TP 1:2", "C": "C) run+trail"}
    say(f"{'Exit':<14}{'Trades':>7}{'Win':>6}{'Win%':>6}{'Avg win $':>10}{'Avg loss $':>11}{'Total $':>9}"
        f"{'Best $':>8}{'Worst $':>9}")
    for m in "ABC":
        tr = res[m]
        w = [x["usd"] for x in tr if x["usd"] > 0]
        lo = [x["usd"] for x in tr if x["usd"] <= 0]
        n = len(tr)
        say(f"{names[m]:<14}{n:>7}{len(w):>6}{(len(w) / n * 100 if n else 0):>5.0f}%"
            f"{(sum(w) / len(w) if w else 0):>+10.2f}{(sum(lo) / len(lo) if lo else 0):>+11.2f}"
            f"{sum(x['usd'] for x in tr):>+9.0f}{max([x['usd'] for x in tr] or [0]):>+8.1f}"
            f"{min([x['usd'] for x in tr] or [0]):>+9.1f}")
    say("")
    say("Profit $ by month:")
    months = sorted({ist(x["t_out"]).strftime("%Y-%m") for m in "ABC" for x in res[m]})
    say(f"{'Month':<9}" + "".join(f"{names[m]:>14}" for m in "ABC"))
    for mo in months:
        say(f"{mo:<9}" + "".join(f"{sum(x['usd'] for x in res[m] if ist(x['t_out']).strftime('%Y-%m') == mo):>+14.1f}"
                                 for m in "ABC"))
    say("")
    say("Last 10 trades (version C):")
    for x in res["C"][-10:]:
        say(f"  {x['s']:<14}{ist(x['t_in']):%d-%m %H:%M} -> {ist(x['t_out']):%d-%m %H:%M}  "
            f"{x['e']:.5g} -> {x['x']:.5g}  {x['pct']:+.2f}%  ${x['usd']:+.2f}  {x['why']}")
    tag = "_prev" if mb.PREV else ""
    with open(f"gainer_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: gainer_result{tag}.txt")


if __name__ == "__main__":
    main()
