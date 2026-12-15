#!/usr/bin/env python3
"""
KPR MILL - 19 RULES, LONG from the morning open (one day, 1-minute data)

    python3 kpr_rules19.py                    (yesterday / last full trading day)
    python3 kpr_rules19.py day=14-12-2026     (a chosen day, last 7 days only)
    python3 kpr_rules19.py sym=TCS            (another NSE stock)

Rules (target / stop-loss in RUPEES per share, total always Rs 20):
    Rule 1 : TP Rs 19, SL Rs 1
    Rule 2 : TP Rs 18, SL Rs 2
    ...
    Rule 19: TP Rs 1,  SL Rs 19
 - LONG at the 9:15 open price.
 - ONE trade per day only: closed at TP / SL, or at 3:29 if neither. No new trade after it.
 - Quantity: Rs 50,000 worth of shares (Rs 10,000 x 5x). Gross = before charges,
   Net = after charges (~Rs 40 brokerage + STT + others per trade).
Inside one 1-minute candle the order is taken as: green open->low->high->close, red open->high->low->close.
"""
import json, sys, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta, time as dtime

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
SYM = ARGS.get("sym", "KPRMILL").upper()
DAY = ARGS.get("day")
BUDGET = 50_000.0
IST = timezone(timedelta(hours=5, minutes=30))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
LAST_ENTRY = dtime(15, 15)
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def fetch(url):
    err = None
    for a in range(4):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            err = e
            time.sleep(2 * (a + 1))
    raise RuntimeError(f"download failed: {err}")


def minute_bars():
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(SYM)}.NS"
           f"?interval=1m&range=7d")
    d = json.loads(fetch(url))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    days = {}
    for i, ts in enumerate(d.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or o <= 0:
            continue
        dt = datetime.fromtimestamp(ts, IST)
        days.setdefault(dt.date(), []).append((dt, o, h, l, c))
    return days


def path(o, h, l, c):
    return (o, l, h, c) if c >= o else (o, h, l, c)


def charges(qty, e, x):
    buy, sell = qty * e, qty * x
    return 40 + sell * 0.00025 + (buy + sell) * 0.0001


def run(bars, tp, sl, all_day):
    """returns list of trades: (time in, entry, time out, exit, why)"""
    trades = []
    i = 0
    while i < len(bars):
        t_in, o = bars[i][0], bars[i][1]
        e = o
        stop, targ = e - sl, e + tp
        done = None
        for j in range(i, len(bars)):
            t, bo, bh, bl, bc = bars[j]
            pts = path(bo, bh, bl, bc)
            if j == i:
                pts = pts[1:]                      # entry at this minute's open
            for px in pts:
                if px <= stop:
                    done = (j, stop, "SL")
                    break
                if px >= targ:
                    done = (j, targ, "TP")
                    break
            if done:
                break
        if not done:
            trades.append((t_in, e, bars[-1][0], bars[-1][4], "DAY END"))
            break
        j, x, why = done
        trades.append((t_in, e, bars[j][0], x, why))
        if not all_day:
            break
        i = j + 1
        if i >= len(bars) or bars[i][0].time() > LAST_ENTRY:
            break
    return trades


def main():
    days = minute_bars()
    today = datetime.now(IST).date()
    if DAY:
        day = datetime.strptime(DAY, "%d-%m-%Y").date()
    else:
        past = [d for d in sorted(days) if d < today]
        day = past[-1]
    if day not in days:
        print(f"No 1-minute data for {day:%d-%m-%Y}. Available: " + ", ".join(f"{d:%d-%m}" for d in sorted(days)))
        return
    bars = days[day]
    op = bars[0][1]
    qty = int(BUDGET // op)
    hi = max(b[2] for b in bars)
    lo = min(b[3] for b in bars)
    say("")
    say(f"{SYM} {day:%d-%m-%Y} | open Rs {op:.2f}  high Rs {hi:.2f}  low Rs {lo:.2f}  close Rs {bars[-1][4]:.2f} | "
        f"LONG at 9:15 open | {qty} shares (~Rs {qty * op:,.0f})")
    say("")
    say("ONE trade per day: LONG at 9:15 open, closed at TP or SL (or at 3:29 if neither). No new trade after it.")
    say("")
    say(f"{'Rule':<5}{'TP Rs':>6}{'SL Rs':>6}{'Entry':>9}{'Result':>9}{'Exit time':>10}{'Exit Rs':>9}"
        f"{'Per share':>10}{'Gross Rs':>10}{'Charges':>9}{'Net Rs':>9}")
    tot = 0.0
    for n in range(1, 20):
        tp, sl = 20 - n, n
        f = run(bars, tp, sl, False)[0]
        ch = charges(qty, f[1], f[3])
        fg = qty * (f[3] - f[1])
        tot += fg - ch
        say(f"{n:<5}{tp:>6}{sl:>6}{f[1]:>9.2f}{f[4]:>9}{f[2].strftime('%H:%M'):>10}{f[3]:>9.2f}"
            f"{f[3] - f[1]:>+10.2f}{fg:>+10,.0f}{ch:>9,.0f}{fg - ch:>+9,.0f}")
    say("")
    say(f"TP win: {sum(run(bars, 20 - n, n, False)[0][4] == 'TP' for n in range(1, 20))} rules   "
        f"SL loss: {sum(run(bars, 20 - n, n, False)[0][4] == 'SL' for n in range(1, 20))} rules")
    say("")
    say("TP / SL = rupees per share from the entry price. Gross = before charges, Net = after charges.")
    tag = f"{SYM.lower()}_rules19_{day:%d%m}"
    with open(tag + ".txt", "w") as fh:
        fh.write("\n".join(OUT) + "\n")
    say(f"Saved: {tag}.txt")


if __name__ == "__main__":
    main()
