#!/usr/bin/env python3
"""
KPR MILL - INTRADAY +2% / -2% from the day's OPEN (last 1 year)

    python3 kpr_intraday.py
    python3 kpr_intraday.py sym=TCS        (any other NSE stock)
    python3 kpr_intraday.py check          (last 60 days on 5-minute data: report + every trade)
    python3 kpr_intraday.py after          (last 60 days: after SL / TP, where did the price go?)

Rules
 - Day open = first price of the day (9:15).
 - Price goes +2% above the open -> LONG.   Price goes -2% below the open -> SHORT.
   Only 1 trade per day (whichever comes first).
 - Method A (1:2): stop-loss 0.5%, take-profit 1% (from the entry price).
 - Method B (1:1): stop-loss 1%,   take-profit 1%.
 - Intraday: if neither is hit, the trade is closed at the day's last price (3:30).
 - Money: Rs 10,000 x 5x = Rs 50,000 per trade. Charges ~Rs 40 brokerage + STT + others per trade.

Data: Yahoo 1-hour candles (5-minute data is only available for 60 days).
Inside one 1-hour candle the order is taken as: green candle open->low->high->close,
red candle open->high->low->close. If stop-loss and target are both inside the same hour
it is counted as described by that order.
"""
import json, sys, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
SYM = ARGS.get("sym", "KPRMILL").upper()
TRIG = 0.02
METHODS = (("A 1:2", 0.005, 0.01), ("B 1:1", 0.01, 0.01))
MARGIN, LEV = 10_000.0, 5
SIZE = MARGIN * LEV
IST = timezone(timedelta(hours=5, minutes=30))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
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


def days(interval="60m", rng="1y"):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(SYM)}.NS"
           f"?interval={interval}&range={rng}")
    d = json.loads(fetch(url))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    out = {}
    for i, ts in enumerate(d.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or o <= 0:
            continue
        dt = datetime.fromtimestamp(ts, IST)
        out.setdefault(dt.date(), []).append((o, h, l, c))
    return out


def path(o, h, l, c):
    return (o, l, h, c) if c >= o else (o, h, l, c)


def charges(e, x):
    buy, sell = SIZE, SIZE * x / e
    return 40 + sell * 0.00025 + (buy + sell) * 0.0001


def one_day(bars, sl, tp):
    """returns None (no trade) or (side, entry, exit, why)"""
    op = bars[0][0]
    up, dn = op * (1 + TRIG), op * (1 - TRIG)
    pts = []
    for b in bars:
        pts.extend(path(*b))
    side = None
    prev = pts[0]
    for px in pts[1:]:
        lo, hi = min(prev, px), max(prev, px)
        if side is None:
            hit_up, hit_dn = lo <= up <= hi or prev >= up, lo <= dn <= hi or prev <= dn
            if hit_up or hit_dn:
                if hit_up and hit_dn:          # both inside one move: the nearer one first
                    first_up = abs(up - prev) <= abs(dn - prev)
                else:
                    first_up = hit_up
                side = 1 if first_up else -1
                e = up if first_up else dn
                if (first_up and prev > up) or (not first_up and prev < dn):
                    e = prev                   # gap past the level: filled at that price
                stop = e * (1 - side * sl)
                targ = e * (1 + side * tp)
                prev = e                       # continue the same move from the entry price
                lo, hi = min(prev, px), max(prev, px)
            else:
                prev = px
                continue
        # trade is open: check stop / target along this move
        hit_s = lo <= stop <= hi
        hit_t = lo <= targ <= hi
        if hit_s and hit_t:
            if abs(stop - prev) <= abs(targ - prev):
                return side, e, stop, "SL"
            return side, e, targ, "TP"
        if hit_s:
            return side, e, stop, "SL"
        if hit_t:
            return side, e, targ, "TP"
        prev = px
    if side is None:
        return None
    return side, e, pts[-1], "DAY END"


def check():
    """last ~60 days on 5-minute data (accurate): clear LONG / SHORT report + every trade"""
    d5 = days("5m", "60d")
    d60 = days("60m", "1y")
    common = sorted(set(d5) & set(d60))
    say("")
    say(f"{SYM} INTRADAY - 5 MINUTE DATA | {common[0]:%d-%m-%Y} -> {common[-1]:%d-%m-%Y} ({len(common)} days)")
    say(f"Open +2% -> LONG, open -2% -> SHORT | 1 trade per day | Rs {MARGIN:,.0f} x {LEV}x = Rs {SIZE:,.0f} per trade")
    say("Profit % = profit on your Rs 10,000 money (after charges).")
    allres = {}
    for name, sl, tp in METHODS:
        tr = []
        for d in common:
            r = one_day(d5[d], sl, tp)
            if r:
                side, e, x, why = r
                tr.append({"d": d, "side": side, "e": e, "x": x, "why": why,
                           "rs": SIZE * side * (x - e) / e - charges(e, x)})
        allres[name] = tr
    say("")
    say(f"{'Method':<7}{'Side':<7}{'Trades':>7}{'Win':>5}{'Loss':>6}{'Win%':>6}{'Profit Rs':>11}{'Loss Rs':>10}"
        f"{'Net Rs':>9}{'Net %':>8}")
    for name, tr in allres.items():
        for sname, sd in (("LONG", 1), ("SHORT", -1), ("TOTAL", 0)):
            t = [x for x in tr if sd == 0 or x["side"] == sd]
            w = [x["rs"] for x in t if x["rs"] > 0]
            lo = [x["rs"] for x in t if x["rs"] <= 0]
            net = sum(w) + sum(lo)
            say(f"{name:<7}{sname:<7}{len(t):>7}{len(w):>5}{len(lo):>6}{(len(w) / len(t) * 100 if t else 0):>5.0f}%"
                f"{sum(w):>+11,.0f}{sum(lo):>+10,.0f}{net:>+9,.0f}{net / MARGIN * 100:>+7.1f}%")
        say("")
    say("Every trade (5-minute data):")
    say(f"{'Date':<7}{'Side':<6}{'Entry':>8}" + "".join(f"{'  ' + n + ' exit':>14}{'result':>8}{'Rs':>7}" for n in allres))
    days_ = sorted({x["d"] for tr in allres.values() for x in tr})
    for d in days_:
        row = ""
        first = None
        for name, tr in allres.items():
            t = next((x for x in tr if x["d"] == d), None)
            first = first or t
            row += f"{t['x']:>14.1f}{t['why']:>8}{t['rs']:>+7,.0f}" if t else f"{'-':>14}{'':>8}{'':>7}"
        say(f"{d:%d-%m} {'LONG' if first['side'] == 1 else 'SHORT':<6}{first['e']:>8.1f}" + row)
    say("")
    say("TP = target hit, SL = stop-loss hit, DAY END = closed at 3:30.")
    with open(f"{SYM.lower()}_check_result.txt", "w") as fh:
        fh.write("\n".join(OUT) + "\n")
    say(f"Saved: {SYM.lower()}_check_result.txt")


def after_entry(bars):
    """entry like one_day; then for the rest of the day: when each level was first touched,
    best / worst move and day-end move (all in % from entry, + = in favour of the trade)"""
    op = bars[0][0]
    up, dn = op * (1 + TRIG), op * (1 - TRIG)
    pts = []
    for b in bars:
        pts.extend(path(*b))
    side, k = None, 0
    prev = pts[0]
    for k in range(1, len(pts)):
        px = pts[k]
        lo, hi = min(prev, px), max(prev, px)
        hu, hd = lo <= up <= hi or prev >= up, lo <= dn <= hi or prev <= dn
        if hu or hd:
            fu = (abs(up - prev) <= abs(dn - prev)) if (hu and hd) else hu
            side = 1 if fu else -1
            e = up if fu else dn
            if (fu and prev > up) or (not fu and prev < dn):
                e = prev
            break
        prev = px
    if side is None:
        return None
    levels = {"+1": 0.01, "-0.5": -0.005, "-1": -0.01}
    first = {}
    best = worst = 0.0
    prev = e
    for n, px in enumerate(pts[k:]):
        for name, lv in levels.items():
            lvl = e * (1 + side * lv)
            if name not in first and min(prev, px) <= lvl <= max(prev, px):
                # inside one move both a stop and the target cannot be crossed (one direction only)
                first[name] = n
        mv = side * (px - e) / e * 100
        best, worst = max(best, mv), min(worst, mv)
        prev = px
    close = side * (pts[-1] - e) / e * 100
    return side, e, first, best, worst, close


def story(first, sl):
    s, t = first.get(sl), first.get("+1")
    if s is None and t is None:
        return "no SL/TP", ""
    if t is None:
        return "SL", "SL only"
    if s is None:
        return "TP", "TP only"
    if s < t:
        return "SL", "SL then TP"
    if t < s:
        return "TP", "TP then SL"
    return "?", "same 5min"


def after():
    d5 = days("5m", "60d")
    dates = sorted(d5)
    rows = []
    for d in dates:
        r = after_entry(d5[d])
        if r:
            rows.append((d,) + r)
    say("")
    say(f"{SYM} - WHAT HAPPENED AFTER ENTRY (5-minute data) | {dates[0]:%d-%m-%Y} -> {dates[-1]:%d-%m-%Y}")
    say("Best % = highest move in your favour that day after entry, Worst % = most against you,")
    say("Close % = where it ended at 3:30 (all % of price from entry; + = good for the trade).")
    say("")
    say(f"{'Date':<6}{'Side':<6}{'Entry':>8}{'Best%':>7}{'Worst%':>7}{'Close%':>7}   {'A (SL 0.5 / TP 1)':<18}{'B (SL 1 / TP 1)':<18}")
    for d, side, e, first, best, worst, close in rows:
        a = story(first, "-0.5")[1] or "day end"
        b = story(first, "-1")[1] or "day end"
        say(f"{d:%d-%m} {'LONG' if side == 1 else 'SHORT':<6}{e:>8.1f}{best:>+7.2f}{worst:>+7.2f}{close:>+7.2f}   {a:<18}{b:<18}")
    say("")
    for name, sl in (("A (SL 0.5% / TP 1%)", "-0.5"), ("B (SL 1% / TP 1%)", "-1")):
        st = [story(r[3], sl)[1] for r in rows]
        say(f"{name}:")
        for lab in ("TP only", "TP then SL", "SL only", "SL then TP", "day end", "same 5min"):
            n = st.count(lab) + (st.count("") if lab == "day end" else 0)
            if n:
                say(f"   {lab:<12}{n:>4} trades")
        say("")
    say("TP only    = target hit, never came back to the stop that day")
    say("TP then SL = target hit first, later the same day price also went back to the stop level")
    say("SL only    = stop hit, never reached the target that day")
    say("SL then TP = stop hit first, later the same day price turned and reached the target")
    with open(f"{SYM.lower()}_after_result.txt", "w") as fh:
        fh.write("\n".join(OUT) + "\n")
    say(f"Saved: {SYM.lower()}_after_result.txt")


def main():
    if "after" in sys.argv[1:]:
        return after()
    if "check" in sys.argv[1:]:
        return check()
    data = days()
    dates = sorted(data)
    say("")
    say(f"{SYM} INTRADAY | {dates[0]:%d-%m-%Y} -> {dates[-1]:%d-%m-%Y} ({len(dates)} trading days) | "
        f"+2% from open -> LONG, -2% -> SHORT | 1 trade per day | Rs {MARGIN:,.0f} x {LEV}x")
    res = {}
    for name, sl, tp in METHODS:
        tr = []
        for d in dates:
            r = one_day(data[d], sl, tp)
            if r:
                side, e, x, why = r
                gross = SIZE * side * (x - e) / e
                tr.append({"d": d, "side": side, "e": e, "x": x, "why": why,
                           "rs": gross - charges(e, x)})
        res[name] = tr
    say("")
    say(f"{'Method':<8}{'Side':<7}{'Trades':>7}{'TP hit':>8}{'SL hit':>8}{'Day end':>8}{'Win%':>6}"
        f"{'Profit Rs':>11}")
    for name, tr in res.items():
        for sname, sd in (("LONG", 1), ("SHORT", -1), ("BOTH", 0)):
            t = [x for x in tr if sd == 0 or x["side"] == sd]
            n = len(t)
            w = sum(1 for x in t if x["rs"] > 0)
            say(f"{name:<8}{sname:<7}{n:>7}{sum(x['why'] == 'TP' for x in t):>8}{sum(x['why'] == 'SL' for x in t):>8}"
                f"{sum(x['why'] == 'DAY END' for x in t):>8}{(w / n * 100 if n else 0):>5.0f}%"
                f"{sum(x['rs'] for x in t):>+11,.0f}")
        say("")
    say("Profit Rs by month (LONG + SHORT together):")
    months = sorted({x["d"].strftime("%Y-%m") for tr in res.values() for x in tr})
    say(f"{'Month':<9}" + "".join(f"{k:>12}{'trades':>8}" for k in res))
    for mo in months:
        row = ""
        for name, tr in res.items():
            t = [x for x in tr if x["d"].strftime("%Y-%m") == mo]
            row += f"{sum(x['rs'] for x in t):>+12,.0f}{len(t):>8}"
        say(f"{mo:<9}" + row)
    say("")
    say("Charges included (brokerage + STT + others). Day end = closed at the day's last price.")
    with open(f"{SYM.lower()}_intraday_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: {SYM.lower()}_intraday_result.txt")


if __name__ == "__main__":
    main()
