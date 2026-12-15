#!/usr/bin/env python3
"""
YOUR MANUAL METHOD - big last candle + limit order 40% inside it (fresh test)

    python3 manual_backtest.py          (last 1 year)
    python3 manual_backtest.py prev     (the year before)

Uses the 15m data already on the server (mtf_data / mtf_data_prev, top 100 coins) and
gainer_backtest.py (for loading).

RULES (from the user's description)
 1. Coins: the TOP 20 coins by 24-hour change, only if the 24h change is between +10% and +50%.
 2. Timeframe: tested 3 ways - the last 15m candle, the last 1h candle, the last 4h candle.
 3. "Clear chart" (big, clean last candle):
      - its size (high - low) is at least 1.5 x the average size of the last 20 candles
      - its body is at least 60% of its size (small wicks, no confusion)
 4. LONG test : last candle is GREEN -> LIMIT BUY 40% down from its high
                (high - 40% of the candle size).
    SHORT test: last candle is RED   -> LIMIT SELL 40% up from its low
                (low + 40% of the candle size).
    The order waits for the next 2 candles of that timeframe, then is cancelled.
 5. Exit (no fixed target):
      - Stop-loss: -30% of the trade money (10x -> price 3% against) - "don't let a loss grow".
      - Profit trail: once profit has reached +20%, close when it falls 20 points from its best
        (example: best +90% -> close at +70%).
      - Safety: close after 7 days at the latest.
 - Wallet $1000, $10 per trade x 10x = $100 trade size. One trade per coin. LONG and SHORT
   tested separately. Fees 0.05% per side. Checked on 15m candles (stop counted first).
"""
import sys
from array import array
from datetime import datetime, timezone, timedelta

import mtf_backtest as mb
import gainer_backtest as gb

WALLET, MARGIN, LEV = 1000.0, 10.0, 10
SIZE = MARGIN * LEV
FEE = 0.0005
TOP_N, GAIN_MIN, GAIN_MAX = 20, 0.10, 0.50
BIG, BODY = 1.5, 0.60
PULL = 0.40
WAIT = 2
SL_ROI, TRAIL_ON, TRAIL_GAP = 0.30, 0.20, 0.20
MAX_BARS = 7 * 96
M15, H1, H4 = mb.M15, mb.H1, mb.H4
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def agg(b, size):
    """15m Bars -> bigger candles: dict close_time -> (o, h, l, c), plus ordered list of close times"""
    out, keys = {}, []
    cur = None
    for i in range(len(b)):
        k = int(b.t[i]) - int(b.t[i]) % size
        if cur is None or k != cur[0]:
            if cur:
                out[cur[0] + size] = tuple(cur[1:])
                keys.append(cur[0] + size)
            cur = [k, b.o[i], b.h[i], b.l[i], b.c[i]]
        else:
            cur[2] = max(cur[2], b.h[i])
            cur[3] = min(cur[3], b.l[i])
            cur[4] = b.c[i]
    return out, keys


def find_setups(coins, start, end, tf):
    """returns {order start time: [(coin, side, limit)]} for LONG (+1) and SHORT (-1)"""
    setups = {}
    frames = {}
    for s, cd in coins.items():
        candles, keys = agg(cd["c"], tf)
        sizes = {}
        for n, k in enumerate(keys):
            if n >= 20:
                prev = keys[n - 20:n]
                sizes[k] = sum(candles[p][1] - candles[p][2] for p in prev) / 20
        frames[s] = (candles, sizes)
    t = start - start % tf + tf
    while t < end:
        gains = []
        for s, cd in coins.items():
            b = cd["c"]
            i = b.find(t - M15)
            if i is None or i < 97:
                continue
            g = b.c[i] / b.c[i - 96] - 1
            gains.append((g, s))
        gains.sort(reverse=True)
        for g, s in gains[:TOP_N]:
            if not (GAIN_MIN <= g <= GAIN_MAX):
                continue
            candles, sizes = frames[s]
            k = candles.get(t)
            avg = sizes.get(t)
            if not k or not avg:
                continue
            o, h, l, c = k
            rng = h - l
            if rng <= 0 or rng < BIG * avg or abs(c - o) < BODY * rng:
                continue
            if c > o:
                setups.setdefault(t, []).append((s, 1, h - PULL * rng))
            else:
                setups.setdefault(t, []).append((s, -1, l + PULL * rng))
        t += tf
    return setups


def simulate(coins, setups, start, end, side, tf):
    pending, pos, trades = [], [], []
    wait_bars = WAIT * tf // M15

    def close(p, px, t, why):
        pct = p["side"] * (px - p["e"]) / p["e"]
        usd = SIZE * pct - SIZE * FEE - SIZE * (px / p["e"]) * FEE
        trades.append({"s": p["s"], "t_in": p["t"], "t_out": t, "e": p["e"], "x": px, "usd": usd,
                       "best": p["best"], "why": why})

    t = start
    while t < end:
        keep = []
        for p in pos:
            b = coins[p["s"]]["c"]
            i = b.find(t)
            if i is None:
                keep.append(p)
                continue
            o, h, l, c = b.bar(i)
            e, sd = p["e"], p["side"]
            bad, good = (l, h) if sd == 1 else (h, l)
            sl = e * (1 - sd * SL_ROI / LEV)
            if (bad <= sl) if sd == 1 else (bad >= sl):
                close(p, min(o, sl) if sd == 1 else max(o, sl), t, "SL")
                continue
            if p["best"] >= TRAIL_ON:                      # trailing stop from the best so far
                tr = e * (1 + sd * (p["best"] - TRAIL_GAP) / LEV)
                if (bad <= tr) if sd == 1 else (bad >= tr):
                    close(p, min(o, tr) if sd == 1 else max(o, tr), t, "TRAIL")
                    continue
            p["best"] = max(p["best"], sd * (good - e) / e * LEV)
            p["bars"] += 1
            if p["bars"] >= MAX_BARS:
                close(p, c, t, "7DAYS")
                continue
            keep.append(p)
        pos = keep
        keep = []
        for q in pending:
            b = coins[q["s"]]["c"]
            i = b.find(t)
            q["age"] += 1
            if i is not None:
                o, h, l, c = b.bar(i)
                hit = (l <= q["limit"]) if side == 1 else (h >= q["limit"])
                if hit and not any(p["s"] == q["s"] for p in pos) and len(pos) * MARGIN < WALLET:
                    e = min(o, q["limit"]) if side == 1 else max(o, q["limit"])
                    p = {"s": q["s"], "side": side, "e": e, "t": t, "bars": 0, "best": 0.0}
                    sl = e * (1 - side * SL_ROI / LEV)
                    if (l <= sl) if side == 1 else (h >= sl):   # same candle also hit the stop
                        close(p, sl, t, "SL")
                    else:
                        pos.append(p)
                    continue
            if q["age"] < wait_bars:
                keep.append(q)
        pending = keep
        for s, sd, limit in setups.get(t, []):
            if sd == side and not any(p["s"] == s for p in pos) and not any(q["s"] == s for q in pending):
                pending.append({"s": s, "limit": limit, "age": 0})
        t += M15
    for p in pos:
        close(p, coins[p["s"]]["c"].c[-1], end, "END")
    return trades


def main():
    coins, start, end = gb.load()
    ist = lambda ms: datetime.fromtimestamp(ms / 1000, IST)
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}YOUR MANUAL METHOD | {ist(start):%d-%m-%Y} -> {ist(end):%d-%m-%Y} | "
        f"top {TOP_N} gainers (+{GAIN_MIN * 100:.0f}% to +{GAIN_MAX * 100:.0f}%) | big clean last candle | "
        f"limit {PULL * 100:.0f}% inside | ${MARGIN:.0f} x {LEV}x | SL -{SL_ROI * 100:.0f}% | "
        f"trail: after +{TRAIL_ON * 100:.0f}%, close {TRAIL_GAP * 100:.0f} points below best")
    results = {}
    for tf, name in ((M15, "15m"), (H1, "1h"), (H4, "4h")):
        print(f"Testing {name} candles ...", flush=True)
        setups = find_setups(coins, start, end, tf)
        for side, sname in ((1, "LONG"), (-1, "SHORT")):
            results[(name, sname)] = simulate(coins, setups, start, end, side, tf)
    say("")
    say(f"{'Candle':<7}{'Side':<7}{'Trades':>7}{'Win%':>6}{'Avg win $':>10}{'Avg loss $':>11}{'Total $':>9}"
        f"{'Wallet $':>10}{'Best $':>8}{'Worst $':>9}")
    for (name, sname), tr in results.items():
        w = [x["usd"] for x in tr if x["usd"] > 0]
        lo = [x["usd"] for x in tr if x["usd"] <= 0]
        tot = sum(x["usd"] for x in tr)
        n = len(tr)
        say(f"{name:<7}{sname:<7}{n:>7}{(len(w) / n * 100 if n else 0):>5.0f}%{(sum(w) / len(w) if w else 0):>+10.2f}"
            f"{(sum(lo) / len(lo) if lo else 0):>+11.2f}{tot:>+9.0f}{WALLET + tot:>10.0f}"
            f"{max([x['usd'] for x in tr] or [0]):>+8.1f}{min([x['usd'] for x in tr] or [0]):>+9.1f}")
    say("")
    say("Profit $ by month:")
    keys = list(results)
    months = sorted({ist(x["t_out"]).strftime("%Y-%m") for k in keys for x in results[k]})
    say(f"{'Month':<9}" + "".join(f"{k[0] + ' ' + k[1]:>11}" for k in keys))
    for mo in months:
        say(f"{mo:<9}" + "".join(f"{sum(x['usd'] for x in results[k] if ist(x['t_out']).strftime('%Y-%m') == mo):>+11.0f}"
                                 for k in keys))
    say("")
    say("SL = stop-loss (-30%). TRAIL = profit closed after falling 20 points from its best. Total $ on a $1000 wallet.")
    tag = "_prev" if mb.PREV else ""
    with open(f"manual_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: manual_result{tag}.txt")


if __name__ == "__main__":
    main()
