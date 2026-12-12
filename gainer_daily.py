#!/usr/bin/env python3
"""
TOP GAINER - STRICT + DAILY 5% TARGET (the user's method, picky version)

    python3 gainer_daily.py          (last 1 year)
    python3 gainer_daily.py prev     (the year before)

Needs gainer_backtest.py and the mtf_data / mtf_data_prev folders (already on the server).

RULES
 Wallet $100. Day = 5:30 AM IST -> next 5:30 AM IST.
 1. Coin choice: only the TOP 2 gainers of the last 24 hours, and only if up at least +20%.
 2. BTC filter: BTC's last 1-hour candle closed above its 20 EMA (market not falling).
 3. Trend: the coin's last 4h AND 1h candles closed above their 20 EMA.
 4. Setup (15m): green candle that closed above the previous candle's high.
 5. Entry: LIMIT BUY at the middle of that green candle. Waits up to 1 hour.
    Cancelled if price drops to the stop before it fills.
 6. Stop-loss: just under that candle's low (skipped if more than 4% away).
 7. Exit - 2 versions: A) +5% price   C) let it run, exit when a 15m candle closes below the
    previous candle's low. Max 24 hours.
 8. Size: 20% of the wallet per trade x 5x. Max 2 trades open. Max 4 new trades a day.
 9. DAILY TARGET: when the wallet (cash + open trades) is +5% over the day's start
    -> close everything, cancel orders, no more trades until the next 5:30 AM IST.
 Fees 0.05% per side. Stop counted first when a candle touches both.
"""
import sys
from datetime import datetime, timezone, timedelta

import mtf_backtest as mb
import gainer_backtest as gb

START = 100.0
SIZE_PCT, LEV = 0.20, 5
FEE = 0.0005
TOP_N, MIN_GAIN = 2, 0.20
MAX_OPEN, MAX_PER_DAY = 2, 4
DAY_TARGET = 0.05
M15, H1 = mb.M15, mb.H1
DAY = 86_400_000
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def find_setups(coins, start, end):
    btc = coins["BTCUSDT"]
    setups = {}
    for t in btc["c"].t:
        if not (start <= t < end):
            continue
        j = mb.last_closed(btc["f1"], t + M15, H1)
        if j is None or btc["f1"]["c"][j][4] <= btc["f1"]["e20"][j]:
            continue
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
            if not (c > o and c > b.h[i - 1]) or not gb.trend_ok(cd, t + M15):
                continue
            limit, stop = (o + c) / 2, l * 0.998
            risk = (limit - stop) / limit
            if 0 < risk <= gb.MAX_RISK:
                setups.setdefault(t + M15, []).append((s, limit, stop))
    return setups


def simulate(coins, setups, start, end, mode):
    cash, pos, pending, trades = START, [], [], []
    day_start, day_done, opened_today = START, False, 0
    days = hit = 0
    month_end = {}

    def last_px(p, t):
        b = coins[p["s"]]["c"]
        i = b.find(t)
        return b.c[i] if i is not None else p["e"]

    def close(p, px, t, why):
        nonlocal cash
        pnl = p["qty"] * (px - p["e"]) - p["qty"] * px * FEE
        cash += p["m"] + pnl
        trades.append({"s": p["s"], "t_in": p["t"], "t_out": t, "e": p["e"], "x": px, "usd": pnl, "why": why})

    t = start
    eq = START
    while t < end:
        if t % DAY == 0:
            day_start, day_done, opened_today = eq, False, 0
            days += 1
        keep = []
        for p in pos:                                   # open trades
            b = coins[p["s"]]["c"]
            i = b.find(t)
            if i is None:
                keep.append(p)
                continue
            o, h, l, c = b.bar(i)
            if l <= p["sl"]:
                close(p, min(o, p["sl"]), t, "SL")
                continue
            if mode == "A" and h >= p["tp"]:
                close(p, max(o, p["tp"]), t, "TP")
                continue
            p["bars"] += 1
            if mode == "C" and p["bars"] > 1 and c < b.l[i - 1]:
                close(p, c, t, "TRAIL")
                continue
            if p["bars"] >= 96:
                close(p, c, t, "24H")
                continue
            keep.append(p)
        pos = keep
        if not day_done:
            keep = []
            for q in pending:                           # limit orders
                b = coins[q["s"]]["c"]
                i = b.find(t)
                q["age"] += 1
                if i is not None:
                    o, h, l, c = b.bar(i)
                    if o <= q["stop"]:                  # already broke down -> cancel
                        continue
                    if l <= q["limit"]:
                        if len(pos) < MAX_OPEN and opened_today < MAX_PER_DAY and \
                                not any(p["s"] == q["s"] for p in pos):
                            e = min(o, q["limit"])
                            m = max(0.0, eq) * SIZE_PCT
                            if m >= 1 and cash >= m:
                                cash -= m + m * LEV * FEE
                                p = {"s": q["s"], "e": e, "sl": q["stop"], "tp": e * 1.05, "t": t, "bars": 0,
                                     "m": m, "qty": m * LEV / e}
                                opened_today += 1
                                if l <= p["sl"]:
                                    close(p, p["sl"], t, "SL")
                                else:
                                    pos.append(p)
                        continue
                if q["age"] < 4:
                    keep.append(q)
            pending = keep
            for s, limit, stop in setups.get(t, []):
                if not any(p["s"] == s for p in pos) and not any(q["s"] == s for q in pending):
                    pending.append({"s": s, "limit": limit, "stop": stop, "age": 0})
        eq = cash + sum(p["m"] + p["qty"] * (last_px(p, t) - p["e"]) for p in pos)
        if not day_done and eq >= day_start * (1 + DAY_TARGET):
            for p in pos:
                close(p, last_px(p, t), t, "DAY+5%")
            pos, pending = [], []
            eq, day_done = cash, True
            hit += 1
        month_end[datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m")] = eq
        t += M15
    for p in pos:
        close(p, coins[p["s"]]["c"].c[-1], end, "END")
    return cash, trades, days, hit, month_end


def main():
    coins, start, end = gb.load()
    print("Finding setups ...", flush=True)
    setups = find_setups(coins, start, end)
    ist = lambda ms: datetime.fromtimestamp(ms / 1000, IST)
    say("")
    say(f"{'YEAR BEFORE - ' if mb.PREV else ''}TOP GAINER STRICT + DAILY +5% | {ist(start):%d-%m-%Y} -> {ist(end):%d-%m-%Y} | "
        f"top {TOP_N} gainers >= +{MIN_GAIN * 100:.0f}% | BTC 1h up | wallet ${START:.0f}, "
        f"{SIZE_PCT * 100:.0f}% x {LEV}x per trade | max {MAX_PER_DAY} trades/day")
    say(f"Setups found: {sum(len(v) for v in setups.values())}")
    res = {m: simulate(coins, setups, start, end, m) for m in "AC"}
    names = {"A": "A) TP +5%", "C": "C) run+trail"}
    say("")
    say(f"{'Exit':<14}{'Final $':>9}{'Trades':>8}{'Win%':>6}{'Days +5% hit':>14}{'Days':>6}")
    for m in "AC":
        cash, tr, days, hit, _ = res[m]
        w = sum(x["usd"] > 0 for x in tr)
        say(f"{names[m]:<14}{cash:>9.2f}{len(tr):>8}{(w / len(tr) * 100 if tr else 0):>5.0f}%{hit:>14}{days:>6}")
    say("")
    say("Wallet at the end of each month ($100 at the start):")
    say(f"{'Month':<9}" + "".join(f"{names[m]:>14}" for m in "AC"))
    for mo in sorted(res["A"][4]):
        say(f"{mo:<9}" + "".join(f"{res[m][4].get(mo, 0):>14.2f}" for m in "AC"))
    say("")
    say("Last 10 trades (version C):")
    for x in res["C"][1][-10:]:
        say(f"  {x['s']:<14}{ist(x['t_in']):%d-%m %H:%M} -> {ist(x['t_out']):%d-%m %H:%M}  "
            f"{x['e']:.5g} -> {x['x']:.5g}  ${x['usd']:+.2f}  {x['why']}")
    tag = "_prev" if mb.PREV else ""
    with open(f"gainer_daily_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: gainer_daily_result{tag}.txt")


if __name__ == "__main__":
    main()
