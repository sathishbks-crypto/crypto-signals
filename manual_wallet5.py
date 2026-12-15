#!/usr/bin/env python3
"""
YOUR MANUAL METHOD - same entries, NEW EXIT: close ALL trades when the wallet is +5%

    python3 manual_wallet5.py          (last 1 year)
    python3 manual_wallet5.py prev     (the year before)

Entries are exactly as in manual_backtest.py (top 20 gainers +10..+50%, big clean last candle,
limit 40% inside, LONG and SHORT separately, 15m / 1h / 4h).

Exit:
 - No stop-loss, no take-profit, no time limit per trade.
 - Wallet value = cash + profit/loss of all open trades (checked every 15 minutes, at candle close).
 - When the wallet value is +5% above the start of this round -> close ALL open trades.
   A new round starts from the new wallet value (the target is again +5%).
 - A trade can lose at most its $50 (isolated margin, 10x -> liquidated when price goes ~10% against).
 - $50 per trade x 10x, one trade per coin. Fees 0.05% per side.
 - QUALITY: top 10 gainers (+15%..+50%), candle >= 2x normal with body >= 70%,
   max 4 trades open, max 2 new trades per day. Only 1h and 4h (15m lost money in both years).
"""
from datetime import datetime

import mtf_backtest as mb
import gainer_backtest as gb
import manual_backtest as m

TARGET = 0.05
# ---- QUALITY settings (fewer, better trades) ----
m.MARGIN = 50.0                 # $50 per trade
m.SIZE = m.MARGIN * m.LEV       # x10 = $500 trade size
m.TOP_N = 10                    # only the top 10 gainers
m.GAIN_MIN = 0.15               # 24h gain +15% to +50%
m.BIG = 2.0                     # last candle at least 2x the normal candle size
m.BODY = 0.70                   # body at least 70% of the candle (very small wicks)
MAX_OPEN = 4                    # at most 4 trades open together
MAX_PER_DAY = 2                 # at most 2 new trades per day
LIQ = 0.095          # price move against the trade that liquidates it at 10x (with fees/maintenance)
M15, IST = m.M15, m.IST
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def simulate(coins, setups, start, end, side, tf):
    SIZE, MARGIN, FEE = m.SIZE, m.MARGIN, m.FEE
    cash = m.WALLET
    base = cash
    pending, pos = [], []
    wait_bars = m.WAIT * tf // M15
    st = {"trades": 0, "wins": 0, "liq": 0, "rounds": [], "low": cash, "month": {}, "day": {}}
    round_start = start

    def pnl(p, px):
        pct = p["side"] * (px - p["e"]) / p["e"]
        return SIZE * pct - SIZE * FEE - SIZE * (px / p["e"]) * FEE

    def book(t, usd):
        mo = datetime.fromtimestamp(t / 1000, IST).strftime("%Y-%m")
        st["month"].setdefault(mo, [0.0, 0])
        st["month"][mo][0] += usd

    t = start
    last_px = {}
    while t < end:
        # 1) liquidations of open trades
        keep = []
        for p in pos:
            b = coins[p["s"]]["c"]
            i = b.find(t)
            if i is None:
                keep.append(p)
                continue
            o, h, l, c = b.bar(i)
            last_px[p["s"]] = c
            bad = l if p["side"] == 1 else h
            if p["side"] * (bad - p["e"]) / p["e"] <= -LIQ:
                cash -= MARGIN
                book(t, -MARGIN)
                st["trades"] += 1
                st["liq"] += 1
                continue
            keep.append(p)
        pos = keep
        # 2) pending limit orders
        keep = []
        for q in pending:
            b = coins[q["s"]]["c"]
            i = b.find(t)
            q["age"] += 1
            if i is not None:
                o, h, l, c = b.bar(i)
                hit = (l <= q["limit"]) if side == 1 else (h >= q["limit"])
                free = cash - len(pos) * MARGIN
                day = int(t // 86400000)
                ok_day = st["day"].get(day, 0) < MAX_PER_DAY
                if hit and free >= MARGIN and len(pos) < MAX_OPEN and ok_day and not any(p["s"] == q["s"] for p in pos):
                    st["day"][day] = st["day"].get(day, 0) + 1
                    e = min(o, q["limit"]) if side == 1 else max(o, q["limit"])
                    pos.append({"s": q["s"], "side": side, "e": e})
                    last_px[q["s"]] = c
                    continue
            if q["age"] < wait_bars:
                keep.append(q)
        pending = keep
        # 3) wallet value check -> close everything at +5%
        equity = cash + sum(pnl(p, last_px.get(p["s"], p["e"])) for p in pos)
        st["low"] = min(st["low"], equity)
        if pos and equity >= base * (1 + TARGET):
            for p in pos:
                usd = pnl(p, last_px.get(p["s"], p["e"]))
                cash += usd
                book(t, usd)
                st["trades"] += 1
                st["wins"] += usd > 0
            pos = []
            mo = datetime.fromtimestamp(t / 1000, IST).strftime("%Y-%m")
            st["month"].setdefault(mo, [0.0, 0])
            st["month"][mo][1] += 1
            st["rounds"].append((t - round_start) / 86400000)
            round_start = t
            base = cash
        # 4) new setups
        for s, sd, limit in setups.get(t, []):
            if sd == side and not any(p["s"] == s for p in pos) and not any(q["s"] == s for q in pending):
                pending.append({"s": s, "limit": limit, "age": 0})
        t += M15
    open_pl = sum(pnl(p, coins[p["s"]]["c"].c[-1]) for p in pos)
    st["open_n"] = len(pos)
    st["open_pl"] = open_pl
    st["end"] = cash + open_pl
    st["stuck"] = (end - round_start) / 86400000
    return st


def main():
    coins, start, end = gb.load()
    ist = lambda ms: datetime.fromtimestamp(ms / 1000, IST)
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}MANUAL METHOD + WALLET +5% CLOSE-ALL | {ist(start):%d-%m-%Y} -> "
        f"{ist(end):%d-%m-%Y} | ${m.MARGIN:.0f} x {m.LEV}x | no SL / no TP | close all at wallet +5%")
    say(f"Quality: top {m.TOP_N} gainers +{m.GAIN_MIN*100:.0f}%..+{m.GAIN_MAX*100:.0f}% | candle >= {m.BIG}x normal, body >= {m.BODY*100:.0f}% | "
        f"max {MAX_OPEN} open | max {MAX_PER_DAY} new trades per day")
    res = {}
    for tf, name in ((m.H1, "1h"), (m.H4, "4h")):        # 15m dropped: lost money both years
        print(f"Testing {name} candles ...", flush=True)
        setups = m.find_setups(coins, start, end, tf)
        for side, sname in ((1, "LONG"), (-1, "SHORT")):
            res[(name, sname)] = simulate(coins, setups, start, end, side, tf)
    say("")
    say(f"{'Candle':<7}{'Side':<7}{'Trades':>7}{'+5% times':>10}{'Avg days':>9}{'Liquid.':>8}"
        f"{'Lowest $':>9}{'Still open':>11}{'Open P/L $':>11}{'Final $':>9}")
    for (name, sname), s in res.items():
        r = s["rounds"]
        say(f"{name:<7}{sname:<7}{s['trades']:>7}{len(r):>10}{(sum(r) / len(r) if r else 0):>9.1f}{s['liq']:>8}"
            f"{s['low']:>9.0f}{s['open_n']:>11}{s['open_pl']:>+11.0f}{s['end']:>9.0f}")
    say("")
    say("By month:  booked profit $ / how many times +5% was hit")
    keys = list(res)
    months = sorted({mo for k in keys for mo in res[k]["month"]})
    say(f"{'Month':<9}" + "".join(f"{k[0] + ' ' + k[1]:>12}" for k in keys))
    for mo in months:
        row = ""
        for k in keys:
            v = res[k]["month"].get(mo, [0.0, 0])
            row += f"{v[0]:>+8.0f}/{v[1]:<3}"
        say(f"{mo:<9}" + row)
    say("")
    say("+5% times = how often all trades were closed at wallet +5%.  Avg days = days per +5% round.")
    say("Lowest $ = lowest wallet value seen.  Still open = trades stuck open at the end (waiting for +5%).")
    say("Final $ = cash + profit/loss of the trades still open at the end.")
    tag = "_prev" if mb.PREV else ""
    with open(f"wallet5_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: wallet5_result{tag}.txt")


if __name__ == "__main__":
    main()
