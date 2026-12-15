#!/usr/bin/env python3
"""
SIDEWAYS (BOX) LONG - BACKTEST

    python3 sideways_backtest.py          (last 1 year)
    python3 sideways_backtest.py prev     (the year before)

Same rules as sideways_scan.py, checked every hour on the server's data (top 100 coins, 15m candles):
 BOX     : last 5 days of 1h candles. Box height 3%..20% of the price, start/end of the 5 days
           less than 50% of the box apart (no trend), top and bottom touched at least 2 times each
           (touch = inside the top / bottom 25% of the box).
 ENTRY   : price (1h close) inside the bottom 25% of the box.
           Version A: the last 1h candle must be GREEN (bounce confirmation).
           Version B: no confirmation (buy as soon as it is in the bottom 25%).
           Bought at the next candle's open.
 SL      : 1% below the box bottom.
 PROFIT  : half closed at the middle of the box (50%) -> stop of the other half moved to the entry
           price (no loss any more) -> other half closed at 90% of the box.
 TIME    : a trade is closed after 7 days at the latest.
 MONEY   : $10 x 5x per trade, wallet $1000, max 3 trades open, after 2 stop-losses in one day no
           new trades that day. Fees 0.05% per side. Stop is checked first inside each 15m candle.
"""
from datetime import datetime, timezone, timedelta

import mtf_backtest as mb
import gainer_backtest as gb
import manual_backtest as m

BOX_BARS = 5 * 24
BOX_MIN, BOX_MAX = 0.03, 0.20
ZONE, TREND_MAX, BUY_ZONE = 0.25, 0.50, 0.25
WALLET, MARGIN, LEV, FEE = 1000.0, 10.0, 5, 0.0005
SIZE = MARGIN * LEV
MAX_OPEN, MAX_SL_DAY = 3, 2
MAX_BARS = 7 * 96
M15, H1 = mb.M15, mb.H1
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def signals(coins, start, end):
    """{1h close time: [(coin, box low, box high, green)]}"""
    sig = {}
    for s, cd in coins.items():
        candles, keys = m.agg(cd["c"], H1)
        O = [candles[k][0] for k in keys]
        H = [candles[k][1] for k in keys]
        L = [candles[k][2] for k in keys]
        C = [candles[k][3] for k in keys]
        for j in range(BOX_BARS, len(keys)):
            t = keys[j - 1]                       # close time of candle j-1 (the last closed one)
            if t < start or t >= end:
                continue
            a = j - BOX_BARS
            hi = max(H[a:j])
            lo = min(L[a:j])
            box = hi - lo
            mid = (hi + lo) / 2
            if box <= 0 or not (BOX_MIN <= box / mid <= BOX_MAX):
                continue
            now = C[j - 1]
            pos = (now - lo) / box
            if pos > BUY_ZONE:
                continue
            if abs(C[j - 1] - O[a]) / box > TREND_MAX:
                continue
            lo_line, hi_line = lo + ZONE * box, hi - ZONE * box
            bot = top = 0
            where = None
            for i in range(a, j):
                if L[i] <= lo_line and where != "bot":
                    bot += 1
                    where = "bot"
                elif H[i] >= hi_line and where != "top":
                    top += 1
                    where = "top"
            if bot < 2 or top < 2:
                continue
            sig.setdefault(t, []).append((s, lo, hi, C[j - 1] > O[j - 1]))
    return sig


def simulate(coins, sig, start, end, need_green):
    pos, trades = [], []
    sl_day = {}
    ist_day = lambda t: datetime.fromtimestamp(t / 1000, IST).date()

    def part(p, px, frac):
        return SIZE * frac * (px - p["e"]) / p["e"] - SIZE * frac * FEE * (1 + px / p["e"])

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
            p["bars"] += 1
            if l <= p["sl"]:
                px = min(o, p["sl"])
                p["usd"] += part(p, px, p["left"])
                p["why"] = "TP1 + BE" if p["half"] else "SL"
                if not p["half"]:
                    d = ist_day(t)
                    sl_day[d] = sl_day.get(d, 0) + 1
                p["t_out"] = t
                trades.append(p)
                continue
            if not p["half"] and h >= p["tp1"]:
                p["usd"] += part(p, max(o, p["tp1"]), 0.5)
                p["left"], p["half"], p["sl"] = 0.5, True, p["e"]
            if p["half"] and h >= p["tp2"]:
                p["usd"] += part(p, max(o, p["tp2"]), p["left"])
                p["why"], p["t_out"] = "TP1 + TP2", t
                trades.append(p)
                continue
            if p["bars"] >= MAX_BARS:
                p["usd"] += part(p, c, p["left"])
                p["why"], p["t_out"] = "7 DAYS", t
                trades.append(p)
                continue
            keep.append(p)
        pos = keep
        for s, lo, hi, green in sig.get(t, []):
            if len(pos) >= MAX_OPEN or sl_day.get(ist_day(t), 0) >= MAX_SL_DAY:
                break
            if need_green and not green:
                continue
            if any(p["s"] == s for p in pos):
                continue
            b = coins[s]["c"]
            i = b.find(t)
            if i is None:
                continue
            e = b.o[i]
            box = hi - lo
            if e <= lo * 0.99 or e >= lo + 0.5 * box:
                continue
            pos.append({"s": s, "e": e, "t_in": t, "sl": lo * 0.99, "tp1": lo + 0.5 * box,
                        "tp2": lo + 0.9 * box, "left": 1.0, "half": False, "bars": 0, "usd": 0.0})
        t += M15
    for p in pos:
        b = coins[p["s"]]["c"]
        p["usd"] += part(p, b.c[-1], p["left"])
        p["why"], p["t_out"] = "END", end
        trades.append(p)
    return trades


def main():
    coins, start, end = gb.load()
    ist = lambda ms: datetime.fromtimestamp(ms / 1000, IST)
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}SIDEWAYS BOX LONG | {ist(start):%d-%m-%Y} -> {ist(end):%d-%m-%Y} | "
        f"{len(coins)} coins | ${MARGIN:.0f} x {LEV}x | SL 1% under box | half at 50% of box, rest at 90%")
    print("Finding sideways boxes ...", flush=True)
    sig = signals(coins, start, end)
    res = {}
    for name, green in (("A green candle", True), ("B no confirm", False)):
        print(f"Testing {name} ...", flush=True)
        res[name] = simulate(coins, sig, start, end, green)
    say("")
    say(f"{'Version':<16}{'Trades':>7}{'Win':>5}{'Loss':>6}{'Win%':>6}{'Avg win $':>10}{'Avg loss $':>11}"
        f"{'Total $':>9}{'Wallet %':>9}{'Lowest $':>9}")
    for name, tr in res.items():
        w = [x["usd"] for x in tr if x["usd"] > 0]
        lo = [x["usd"] for x in tr if x["usd"] <= 0]
        tot = sum(w) + sum(lo)
        run, low = WALLET, WALLET
        for x in sorted(tr, key=lambda x: x["t_out"]):
            run += x["usd"]
            low = min(low, run)
        n = len(tr)
        say(f"{name:<16}{n:>7}{len(w):>5}{len(lo):>6}{(len(w) / n * 100 if n else 0):>5.0f}%"
            f"{(sum(w) / len(w) if w else 0):>+10.2f}{(sum(lo) / len(lo) if lo else 0):>+11.2f}"
            f"{tot:>+9.0f}{tot / WALLET * 100:>+8.1f}%{low:>9.0f}")
    say("")
    say("How the trades ended:")
    kinds = ("SL", "TP1 + BE", "TP1 + TP2", "7 DAYS", "END")
    say(f"{'Version':<16}" + "".join(f"{k:>11}" for k in kinds))
    for name, tr in res.items():
        say(f"{name:<16}" + "".join(f"{sum(x['why'] == k for x in tr):>11}" for k in kinds))
    say("")
    say("Profit $ by month:")
    months = sorted({ist(x["t_out"]).strftime("%Y-%m") for tr in res.values() for x in tr})
    say(f"{'Month':<9}" + "".join(f"{n:>17}{'trades':>8}" for n in res))
    for mo in months:
        row = ""
        for name, tr in res.items():
            t = [x for x in tr if ist(x["t_out"]).strftime("%Y-%m") == mo]
            row += f"{sum(x['usd'] for x in t):>+17.1f}{len(t):>8}"
        say(f"{mo:<9}" + row)
    say("")
    say("SL = stop-loss. TP1 + BE = half at the box middle, rest closed at entry price (no loss).")
    say("TP1 + TP2 = half at the middle, rest at the box top. 7 DAYS = closed after 7 days.")
    tag = "_prev" if mb.PREV else ""
    with open(f"sideways_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: sideways_result{tag}.txt")


if __name__ == "__main__":
    main()
