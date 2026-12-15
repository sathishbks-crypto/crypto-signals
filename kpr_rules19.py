#!/usr/bin/env python3
"""
KPR MILL - 19 RULES, LONG from the morning open (one day, 1-minute data)

    python3 kpr_rules19.py                    (yesterday / last full trading day)
    python3 kpr_rules19.py day=14-12-2026     (a chosen day, last 7 days only)
    python3 kpr_rules19.py sym=TCS            (another NSE stock)
    python3 kpr_rules19.py month              (last 30 days, every day + total per rule)
    python3 kpr_rules19.py year               (last 1 year on 1-hour data: worst / guess / best)
    python3 kpr_rules19.py compare            (1 day + 30 days + 1 year in one table)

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


def minute_bars_30():
    """1-minute data for the last ~30 days (Yahoo gives 1m only in 7-day pieces, last 30 days)"""
    now = int(time.time())
    days = {}
    for k in range(5):
        p2 = now - k * 7 * 86400
        p1 = max(p2 - 7 * 86400, now - 29 * 86400)
        if p1 >= p2:
            break
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(SYM)}.NS"
               f"?interval=1m&period1={p1}&period2={p2}")
        try:
            d = json.loads(fetch(url))["chart"]["result"][0]
        except Exception as e:
            print(f"  piece {k + 1} failed: {e}", flush=True)
            continue
        q = d["indicators"]["quote"][0]
        for i, ts in enumerate(d.get("timestamp") or []):
            o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
            if None in (o, h, l, c) or o <= 0:
                continue
            dt = datetime.fromtimestamp(ts, IST)
            days.setdefault(dt.date(), {})[dt] = (dt, o, h, l, c)
    return {d: [v[t] for t in sorted(v)] for d, v in days.items()}


def month():
    days = minute_bars_30()
    today = datetime.now(IST).date()
    dates = [d for d in sorted(days) if d < today and len(days[d]) > 300]   # full trading days only
    if not dates:
        print("No 1-minute data found.")
        return
    say("")
    say(f"{SYM} - 19 RULES, 1 LONG per day at 9:15 open | {dates[0]:%d-%m-%Y} -> {dates[-1]:%d-%m-%Y} "
        f"({len(dates)} trading days, 1-minute data) | Rs 50,000 per trade")
    say("")
    say("Day by day:  T = target hit, S = stop-loss hit, D = day end (closed at 3:29)")
    say(f"{'Date':<7}{'Open':>8} " + "".join(f"{n:>3}" for n in range(1, 20)))
    res = {n: [] for n in range(1, 20)}
    for d in dates:
        bars = days[d]
        op = bars[0][1]
        qty = int(BUDGET // op)
        row = ""
        for n in range(1, 20):
            f = run(bars, 20 - n, n, False)[0]
            g = qty * (f[3] - f[1])
            res[n].append((f[4], g, charges(qty, f[1], f[3])))
            row += f"{f[4][0]:>3}"
        say(f"{d:%d-%m} {op:>8.1f} " + row)
    say("")
    say("Per rule (all days together):")
    say(f"{'Rule':<5}{'TP Rs':>6}{'SL Rs':>6}{'Days':>6}{'TP hit':>8}{'SL hit':>8}{'Day end':>8}{'Win%':>6}"
        f"{'Gross Rs':>10}{'Charges':>9}{'Net Rs':>9}")
    best = None
    for n in range(1, 20):
        r = res[n]
        g = sum(x[1] for x in r)
        c = sum(x[2] for x in r)
        w = sum(1 for x in r if x[1] - x[2] > 0)
        say(f"{n:<5}{20 - n:>6}{n:>6}{len(r):>6}{sum(x[0] == 'TP' for x in r):>8}{sum(x[0] == 'SL' for x in r):>8}"
            f"{sum(x[0] == 'DAY END' for x in r):>8}{w / len(r) * 100:>5.0f}%{g:>+10,.0f}{c:>9,.0f}{g - c:>+9,.0f}")
        if best is None or g - c > best[1]:
            best = (n, g - c)
    say("")
    say(f"Best rule over these days: Rule {best[0]} (TP Rs {20 - best[0]} / SL Rs {best[0]}) = Rs {best[1]:+,.0f}")
    say("Win% = days with profit after charges. Charges ~Rs 62 per trade.")
    tag = f"{SYM.lower()}_rules19_30days"
    with open(tag + ".txt", "w") as fh:
        fh.write("\n".join(OUT) + "\n")
    say(f"Saved: {tag}.txt")


def hour_days():
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(SYM)}.NS"
           f"?interval=60m&range=1y")
    d = json.loads(fetch(url))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    days = {}
    for i, ts in enumerate(d.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or o <= 0:
            continue
        dt = datetime.fromtimestamp(ts, IST)
        days.setdefault(dt.date(), []).append((o, h, l, c))
    return days


def one_day_hours(bars, tp, sl):
    """1-hour candles: returns (worst, guess, best) results, each (exit price, why), and ambiguous flag.
    worst = stop counted first when both are inside the same hour, best = target first,
    guess = by candle colour (green: open-low-high-close, red: open-high-low-close)."""
    e = bars[0][0]
    stop, targ = e - sl, e + tp
    for o, h, l, c in bars:
        hs, ht = l <= stop, h >= targ
        if hs and ht:
            first = None
            for px in path(o, h, l, c):
                if px <= stop:
                    first = "SL"
                    break
                if px >= targ:
                    first = "TP"
                    break
            g = (stop, "SL") if first == "SL" else (targ, "TP")
            return (stop, "SL"), g, (targ, "TP"), True
        if hs:
            r = (min(o, stop), "SL")
            return r, r, r, False
        if ht:
            r = (max(o, targ), "TP")
            return r, r, r, False
    r = (bars[-1][3], "DAY END")
    return r, r, r, False


def year():
    days = hour_days()
    today = datetime.now(IST).date()
    dates = [d for d in sorted(days) if d < today and len(days[d]) >= 6]
    say("")
    say(f"{SYM} - 19 RULES, 1 LONG per day at 9:15 open | {dates[0]:%d-%m-%Y} -> {dates[-1]:%d-%m-%Y} "
        f"({len(dates)} trading days, 1-HOUR data) | Rs 50,000 per trade")
    say("1-hour data cannot show the order inside one hour. When TP and SL are both inside the same hour:")
    say("  WORST = stop-loss counted first,  BEST = target counted first,  GUESS = by candle colour.")
    say("  The real result is somewhere between WORST and BEST.")
    say("")
    say(f"{'Rule':<5}{'TP':>4}{'SL':>4}{'Days':>6}{'Unsure':>7}   {'GUESS: TP':>9}{'SL':>5}{'DE':>4}"
        f"{'Net Rs':>10}   {'WORST Rs':>10}{'BEST Rs':>10}")
    res = {}
    for n in range(1, 20):
        tp, sl = 20 - n, n
        rows = []
        for d in dates:
            bars = days[d]
            e = bars[0][0]
            qty = int(BUDGET // e)
            w, g, b, amb = one_day_hours(bars, tp, sl)
            f = lambda r: qty * (r[0] - e) - charges(qty, e, r[0])
            rows.append((d, f(w), f(g), f(b), g[1], amb))
        res[n] = rows
        say(f"{n:<5}{tp:>4}{sl:>4}{len(rows):>6}{sum(r[5] for r in rows):>7}   "
            f"{sum(r[4] == 'TP' for r in rows):>9}{sum(r[4] == 'SL' for r in rows):>5}"
            f"{sum(r[4] == 'DAY END' for r in rows):>4}{sum(r[2] for r in rows):>+10,.0f}   "
            f"{sum(r[1] for r in rows):>+10,.0f}{sum(r[3] for r in rows):>+10,.0f}")
    best = max(res, key=lambda n: sum(r[1] for r in res[n]))
    say("")
    say(f"Best rule even in the WORST case: Rule {best} (TP Rs {20 - best} / SL Rs {best}) = "
        f"Rs {sum(r[1] for r in res[best]):+,.0f}")
    show = sorted({best, 10})
    say("")
    say("Month by month, Net Rs (GUESS):")
    say(f"{'Month':<9}" + "".join(f"{'Rule ' + str(n):>12}" for n in show))
    months = sorted({r[0].strftime("%Y-%m") for r in res[1]})
    for mo in months:
        say(f"{mo:<9}" + "".join(f"{sum(r[2] for r in res[n] if r[0].strftime('%Y-%m') == mo):>+12,.0f}" for n in show))
    say("")
    say("Unsure = days where TP and SL were both inside the same hour (order not known).")
    say("DE = day end (closed at the last price). Charges ~Rs 62 per trade included.")
    tag = f"{SYM.lower()}_rules19_1year"
    with open(tag + ".txt", "w") as fh:
        fh.write("\n".join(OUT) + "\n")
    say(f"Saved: {tag}.txt")


def compare():
    """1 day / 30 days (1-minute data) and 1 year (1-hour data) side by side, one table"""
    today = datetime.now(IST).date()
    m1 = minute_bars_30()
    mdays = [d for d in sorted(m1) if d < today and len(m1[d]) > 300]
    h1 = hour_days()
    ydays = [d for d in sorted(h1) if d < today and len(h1[d]) >= 6]
    last = mdays[-1]
    say("")
    say(f"{SYM} - 19 RULES COMPARE | 1 LONG per day at 9:15 open | Rs 50,000 per trade | charges included")
    say(f"1 DAY = {last:%d-%m-%Y} (1-min) | 30 DAYS = {mdays[0]:%d-%m} -> {last:%d-%m-%Y}, {len(mdays)} days (1-min) | "
        f"1 YEAR = {ydays[0]:%d-%m-%Y} -> {ydays[-1]:%d-%m-%Y}, {len(ydays)} days (1-hour)")
    say("")
    say(f"{'':<14}{'-- 1 DAY --':>14}  {'------ 30 DAYS ------':>22}  {'----------- 1 YEAR -----------':>44}")
    say(f"{'Rule':<5}{'TP':>4}{'SL':>4}{'Result':>8}{'Net':>7}  {'TP':>4}{'SL':>4}{'DE':>4}{'Net':>9}  "
        f"{'TP':>5}{'SL':>5}{'DE':>4}{'Unsure':>7}{'GUESS':>9}{'WORST':>9}{'BEST':>9}")
    tot = [0.0] * 5
    for n in range(1, 20):
        tp, sl = 20 - n, n
        # 1 day
        b = m1[last]
        q = int(BUDGET // b[0][1])
        f = run(b, tp, sl, False)[0]
        d1 = q * (f[3] - f[1]) - charges(q, f[1], f[3])
        # 30 days
        r30 = []
        for d in mdays:
            b = m1[d]
            q = int(BUDGET // b[0][1])
            x = run(b, tp, sl, False)[0]
            r30.append((x[4], q * (x[3] - x[1]) - charges(q, x[1], x[3])))
        n30 = sum(x[1] for x in r30)
        # 1 year
        ry = []
        for d in ydays:
            b = h1[d]
            e = b[0][0]
            q = int(BUDGET // e)
            w, g, bb, amb = one_day_hours(b, tp, sl)
            fn = lambda r: q * (r[0] - e) - charges(q, e, r[0])
            ry.append((g[1], fn(w), fn(g), fn(bb), amb))
        gy, wy, by = (sum(x[i] for x in ry) for i in (2, 1, 3))
        for i, v in enumerate((d1, n30, gy, wy, by)):
            tot[i] += v
        say(f"{n:<5}{tp:>4}{sl:>4}{f[4][:7]:>8}{d1:>+7,.0f}  "
            f"{sum(x[0] == 'TP' for x in r30):>4}{sum(x[0] == 'SL' for x in r30):>4}{sum(x[0] == 'DAY END' for x in r30):>4}"
            f"{n30:>+9,.0f}  {sum(x[0] == 'TP' for x in ry):>5}{sum(x[0] == 'SL' for x in ry):>5}"
            f"{sum(x[0] == 'DAY END' for x in ry):>4}{sum(x[4] for x in ry):>7}{gy:>+9,.0f}{wy:>+9,.0f}{by:>+9,.0f}")
    say(f"{'ALL 19':<13}{'':>8}{tot[0]:>+7,.0f}  {'':>12}{tot[1]:>+9,.0f}  {'':>21}{tot[2]:>+9,.0f}{tot[3]:>+9,.0f}{tot[4]:>+9,.0f}")
    say("")
    say("Net = Rs after charges. DE = day end. 1 YEAR TP/SL/DE counts are the GUESS case.")
    say("Unsure = days where TP and SL were both inside the same hour: WORST = SL first, BEST = TP first.")
    tag = f"{SYM.lower()}_rules19_compare"
    with open(tag + ".txt", "w") as fh:
        fh.write("\n".join(OUT) + "\n")
    say(f"Saved: {tag}.txt")


def main():
    if "compare" in sys.argv[1:]:
        return compare()
    if "year" in sys.argv[1:]:
        return year()
    if "month" in sys.argv[1:]:
        return month()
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
