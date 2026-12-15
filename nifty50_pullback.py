#!/usr/bin/env python3
"""
NIFTY 50 - PULLBACK LONG on every stock:  open +2% -> back to +1.5% -> up to +2.5% -> LONG

    python3 nifty50_pullback.py           (TP 1%, SL 0.5%)
    python3 nifty50_pullback.py sl=6      (another stop-loss %)

Same rule as kpr_pullback.py, for all Nifty 50 stocks:
 - 1 trade per stock per day, LONG only, TP 1%, SL 0.5% (of the entry price), else closed at day end.
 - Rs 50,000 per trade (Rs 10,000 x 5x), charges included.
 - 5-minute data, last 60 days (accurate)  and  1-hour data, last 1 year (order inside an hour guessed).
"""
import sys, time
from datetime import datetime

import kpr_intraday as ki
import kpr_pullback as kp

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
TP = 0.01
SL = float(ARGS.get("sl", 0.5)) / 100
NIFTY50 = ["ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE",
           "BAJAJFINSV", "BEL", "BHARTIARTL", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL",
           "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK",
           "INDUSINDBK", "INFY", "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI",
           "NESTLEIND", "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN",
           "SUNPHARMA", "TATACONSUM", "TMPV", "TATASTEEL", "TCS", "TECHM", "TITAN", "TRENT",
           "ULTRACEMCO", "WIPRO"]
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def trades(data):
    out = []
    for d in sorted(data):
        r = kp.one_day(data[d], SL, TP)
        if r:
            e, x, why, k = r
            out.append((d, why, ki.SIZE * (x - e) / e - ki.charges(e, x)))
    return out


def summ(tr):
    return (len(tr), sum(t[1] == "TP" for t in tr), sum(t[1] == "SL" for t in tr),
            sum(t[1] == "DAY END" for t in tr), sum(t[2] for t in tr))


def main():
    rows, failed, all_year = [], [], []
    for n, sym in enumerate(NIFTY50, 1):
        print(f"  {n}/{len(NIFTY50)} {sym} ...", flush=True)
        ki.SYM = sym
        try:
            d5 = ki.days("5m", "60d")
            time.sleep(0.5)
            d60 = ki.days("60m", "1y")
            time.sleep(0.5)
        except Exception:
            failed.append(sym)
            continue
        t5, t1 = trades(d5), trades(d60)
        all_year += [(sym,) + t for t in t1]
        rows.append((sym, summ(t5), summ(t1)))
    say("")
    say(f"NIFTY 50 - PULLBACK LONG: open +2% -> back to +1.5% -> up to +2.5% = LONG | TP {TP * 100:.0f}% | "
        f"SL {SL * 100:.1f}% | 1 trade per stock per day | Rs 50,000 per trade, charges included")
    say(f"{len(rows)} stocks tested" + (f" | no data: {', '.join(failed)}" if failed else ""))
    say("")
    say(f"{'':<12}{'---- 60 DAYS, 5-min (accurate) ----':<38}{'---- 1 YEAR, 1-hour ----'}")
    say(f"{'Stock':<12}{'Trades':>6}{'TP':>4}{'SL':>4}{'DE':>4}{'Net Rs':>9}{'':>7}{'Trades':>6}{'TP':>4}{'SL':>4}{'DE':>4}{'Net Rs':>9}")
    rows.sort(key=lambda r: -r[2][4])
    tot5 = [0] * 5
    tot1 = [0] * 5
    for sym, a, b in rows:
        for i in range(5):
            tot5[i] += a[i]
            tot1[i] += b[i]
        say(f"{sym:<12}{a[0]:>6}{a[1]:>4}{a[2]:>4}{a[3]:>4}{a[4]:>+9,.0f}{'':>7}{b[0]:>6}{b[1]:>4}{b[2]:>4}{b[3]:>4}{b[4]:>+9,.0f}")
    say(f"{'ALL':<12}{tot5[0]:>6}{tot5[1]:>4}{tot5[2]:>4}{tot5[3]:>4}{tot5[4]:>+9,.0f}{'':>7}"
        f"{tot1[0]:>6}{tot1[1]:>4}{tot1[2]:>4}{tot1[3]:>4}{tot1[4]:>+9,.0f}")
    say("")
    p5 = sum(1 for r in rows if r[1][0] and r[1][4] > 0)
    n5 = sum(1 for r in rows if r[1][0])
    p1 = sum(1 for r in rows if r[2][0] and r[2][4] > 0)
    n1 = sum(1 for r in rows if r[2][0])
    say(f"Stocks with profit: 60 days {p5} of {n5} (with trades) | 1 year {p1} of {n1}")
    if tot5[0]:
        say(f"Average per trade: 60 days Rs {tot5[4] / tot5[0]:+,.0f} | 1 year Rs {tot1[4] / max(tot1[0], 1):+,.0f}")
    say("")
    say("1 year, all stocks together, month by month:")
    say(f"{'Month':<9}{'Trades':>7}{'TP':>5}{'SL':>5}{'DE':>5}{'Net Rs':>10}")
    for mo in sorted({t[1].strftime("%Y-%m") for t in all_year}):
        t = [x for x in all_year if x[1].strftime("%Y-%m") == mo]
        say(f"{mo:<9}{len(t):>7}{sum(x[2] == 'TP' for x in t):>5}{sum(x[2] == 'SL' for x in t):>5}"
            f"{sum(x[2] == 'DAY END' for x in t):>5}{sum(x[3] for x in t):>+10,.0f}")
    say("")
    say("DE = day end (closed at the last price). Net Rs after charges (~Rs 62 per trade).")
    with open("nifty50_pullback_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say("Saved: nifty50_pullback_result.txt")


if __name__ == "__main__":
    main()
