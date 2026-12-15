#!/usr/bin/env python3
"""
KPR MILL - INTRADAY LONG after a pull-back:  +2%  ->  back to +1.5%  ->  up to +2.5%  -> LONG

    python3 kpr_pullback.py              (TP 1%, SL 6%)
    python3 kpr_pullback.py sl=0.6       (another stop-loss %, e.g. 0.6)
    python3 kpr_pullback.py sym=TCS      (another NSE stock)

Rules (all % from the day's 9:15 OPEN price):
 1. Price must first reach +2%.
 2. Then come back down to +1.5%.
 3. Then go up again to +2.5%  -> LONG at that price.
 - TP 1% and SL 6% (of the entry price). Only 1 trade per day, LONG only.
 - If neither TP nor SL is hit, closed at the day's last price (3:30).
 - Rs 50,000 per trade (Rs 10,000 x 5x), charges included.
 - The table also shows the same entry with other stop-losses (0.5%, 1%, 2%) for comparison.

Two data sets:
 - 5-minute data, last 60 days  (accurate)
 - 1-hour data,  last 1 year    (inside one hour the order is guessed from the candle colour)
"""
import sys
from datetime import datetime

import kpr_intraday as ki

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
TP = 0.01
SL_MAIN = float(ARGS.get("sl", 6)) / 100
SL_ALL = sorted({SL_MAIN, 0.005, 0.01, 0.02, 0.06})
L1, L2, L3 = 0.02, 0.015, 0.025
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def one_day(bars, sl, tp):
    """returns None (no entry) or (entry, exit, why, entry bar index)"""
    op = bars[0][0]
    up1, back, up2 = op * (1 + L1), op * (1 + L2), op * (1 + L3)
    pts = []
    for k, b in enumerate(bars):
        for px in ki.path(*b):
            pts.append((px, k))
    state, e, kin = 0, None, None
    prev = pts[0][0]
    for px, k in pts[1:]:
        lo, hi = min(prev, px), max(prev, px)
        if state == 0:
            if hi >= up1:
                state = 1                      # reached +2% (moving up, cannot also dip in this move)
            prev = px
            continue
        if state == 1:
            if lo <= back:
                state = 2                      # came back to +1.5%
            prev = px
            continue
        if state == 2:
            if hi >= up2:
                e = max(up2, prev) if prev > up2 else up2
                kin = k
                state = 3
                stop, targ = e * (1 - sl), e * (1 + tp)
                prev = e
                lo, hi = min(prev, px), max(prev, px)
            else:
                prev = px
                continue
        # in the trade
        hs, ht = lo <= stop <= hi, lo <= targ <= hi
        if hs and ht:
            return (e, stop, "SL", kin) if abs(stop - prev) <= abs(targ - prev) else (e, targ, "TP", kin)
        if hs:
            return e, stop, "SL", kin
        if ht:
            return e, targ, "TP", kin
        prev = px
    if e is None:
        return None
    return e, pts[-1][0], "DAY END", kin


def test(data, label, show_trades):
    dates = sorted(data)
    say("")
    say(f"=== {label} | {dates[0]:%d-%m-%Y} -> {dates[-1]:%d-%m-%Y} ({len(dates)} trading days) ===")
    say(f"{'SL':>6}{'TP':>5}{'Trades':>8}{'TP hit':>8}{'SL hit':>8}{'Day end':>8}{'Win%':>6}{'Net Rs':>10}{'Net %':>8}")
    main_tr = None
    for sl in SL_ALL:
        tr = []
        for d in dates:
            r = one_day(data[d], sl, TP)
            if r:
                e, x, why, k = r
                tr.append((d, e, x, why, ki.SIZE * (x - e) / e - ki.charges(e, x), k))
        n = len(tr)
        w = sum(1 for t in tr if t[4] > 0)
        net = sum(t[4] for t in tr)
        mark = "  <- your rule" if sl == SL_MAIN else ""
        say(f"{sl * 100:>5.1f}%{TP * 100:>4.0f}%{n:>8}{sum(t[3] == 'TP' for t in tr):>8}{sum(t[3] == 'SL' for t in tr):>8}"
            f"{sum(t[3] == 'DAY END' for t in tr):>8}{(w / n * 100 if n else 0):>5.0f}%{net:>+10,.0f}"
            f"{net / ki.MARGIN * 100:>+7.1f}%{mark}")
        if sl == SL_MAIN:
            main_tr = tr
    if show_trades and main_tr:
        say("")
        say(f"Every trade (SL {SL_MAIN * 100:.1f}% / TP 1%):")
        say(f"{'Date':<7}{'Open':>9}{'Entry':>9}{'Exit':>9}{'Result':>9}{'Net Rs':>9}")
        for d, e, x, why, rs, k in main_tr:
            op = data[d][0][0]
            say(f"{d:%d-%m} {op:>9.1f}{e:>9.1f}{x:>9.1f}{why:>9}{rs:>+9,.0f}")
    return main_tr


def main():
    say("")
    say(f"{ki.SYM} INTRADAY LONG: open +2% -> back to +1.5% -> up to +2.5% = LONG | TP 1% | SL {SL_MAIN * 100:.1f}% | "
        f"1 trade per day | Rs 50,000 per trade, charges included")
    d5 = ki.days("5m", "60d")
    test(d5, "5-MINUTE DATA, 60 DAYS (accurate)", True)
    d60 = ki.days("60m", "1y")
    tr = test(d60, "1-HOUR DATA, 1 YEAR (order inside an hour is guessed)", False)
    if tr:
        say("")
        say(f"1 year, month by month (SL {SL_MAIN * 100:.1f}%):")
        say(f"{'Month':<9}{'Trades':>7}{'TP':>4}{'SL':>4}{'DE':>4}{'Net Rs':>9}")
        for mo in sorted({t[0].strftime("%Y-%m") for t in tr}):
            t = [x for x in tr if x[0].strftime("%Y-%m") == mo]
            say(f"{mo:<9}{len(t):>7}{sum(x[3] == 'TP' for x in t):>4}{sum(x[3] == 'SL' for x in t):>4}"
                f"{sum(x[3] == 'DAY END' for x in t):>4}{sum(x[4] for x in t):>+9,.0f}")
    say("")
    say("Net % = on your Rs 10,000 money. Day end = closed at the last price of the day.")
    with open(f"{ki.SYM.lower()}_pullback_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: {ki.SYM.lower()}_pullback_result.txt")


if __name__ == "__main__":
    main()
