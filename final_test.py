#!/usr/bin/env python3
"""
FINAL TEST - Binance USDT-M futures BTCUSDT, last 365 days.

Days tested : only days where BTC rose 3% or more above that day's
              opening price (Binance day = 05:30 IST to 05:29 IST).
Levels      : +3%, +4%, +5% ... with NO upper limit (as high as price goes),
              all from the opening price (frozen for the day).
              +1% and +2% are NOT traded.
Entry       : LONG only, and only when price CROSSES the level UPWARD
              (comes from below). Touching it on the way down = no trade.
              After a trade closes, the same level can trade again on
              its next upward cross.
Exit        : Target = level + TP% of opening price
              Stop   = level - SL% of opening price
Methods     : A = TP 0.5% / SL 0.25%
              B = TP 0.75% / SL 0.5%
              C = TP 0.8% / SL 0.4%
              D = TP 2% / SL 1%
Money       : $1,000 wallet per method, $100 margin x 10x = $1,000 per trade.
Fees        : shown separately (Binance taker 0.05% in + 0.05% out).

Run:   python3 final_test.py          (methods A, B, C)
       python3 final_test.py 2 1      (only TP 2% / SL 1%)
Report is also saved to final_report.txt
"""
import json, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

SYMBOL = "BTCUSDT"
WALLET = 1000.0
MARGIN = 100.0
LEVERAGE = 10
NOTIONAL = MARGIN * LEVERAGE
FIRST_STEP = 3            # no upper limit: levels go as high as the day goes
MIN_RISE = 3.0
FEE_RATE = 0.0005
DAYS_BACK = 365
METHODS = [("A", 0.5, 0.25), ("B", 0.75, 0.5), ("C", 0.8, 0.4), ("D", 2.0, 1.0)]
API = "https://fapi.binance.com/fapi/v1/klines"
DAY_MS = 86_400_000


def money(x):
    x = round(x, 2) + 0.0          # avoids "-0.00"
    return f"{x:+.2f}"


def get(url):
    for i in range(5):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.load(r)
        except Exception:
            if i == 4:
                raise
            time.sleep(2 * (i + 1))


def daily_candles(start_ms, end_ms):
    return get(f"{API}?symbol={SYMBOL}&interval=1d&startTime={start_ms}&endTime={end_ms}&limit=1500")


def minute_candles(day_ms):
    d = get(f"{API}?symbol={SYMBOL}&interval=1m&startTime={day_ms}&endTime={day_ms + DAY_MS - 1}&limit=1500")
    return [(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])) for k in d]


def build_levels(base, tp_pct, sl_pct, last_step):
    return [{"step": i,
             "entry": base * (1 + i / 100),
             "tp": base * (1 + (i + tp_pct) / 100),
             "sl": base * (1 + (i - sl_pct) / 100)}
            for i in range(FIRST_STEP, last_step + 1)]


def finish(tr, result):
    x = tr["lv"]
    win = NOTIONAL * (x["tp"] / x["entry"] - 1)
    loss = NOTIONAL * (x["sl"] / x["entry"] - 1)
    tr["result"] = result
    if result == "TP":
        tr["pnl"] = tr["pnl_best"] = win
    elif result == "SL":
        tr["pnl"] = tr["pnl_best"] = loss
    else:  # BOTH: TP and SL inside the same minute, order unknown -> worst case
        tr["pnl"], tr["pnl_best"] = loss, win


def simulate(candles, base, tp_pct, sl_pct):
    day_high = max(k[2] for k in candles)
    last_step = max(FIRST_STEP, int((day_high / base - 1) * 100) + 1)
    levels = build_levels(base, tp_pct, sl_pct, last_step)
    open_tr, trades = {}, []
    prev_close = base
    max_open = 0
    for (t, o, h, l, c) in candles:
        closed_now = set()
        # exits for trades opened in earlier minutes
        for step, tr in list(open_tr.items()):
            x = tr["lv"]
            hit_tp, hit_sl = h >= x["tp"], l <= x["sl"]
            if hit_tp or hit_sl:
                finish(tr, "BOTH" if (hit_tp and hit_sl) else ("TP" if hit_tp else "SL"))
                del open_tr[step]
                closed_now.add(step)
        # entries: price crosses the level upward in this minute
        for x in levels:
            s = x["step"]
            if s in open_tr or s in closed_now:
                continue
            if prev_close < x["entry"] <= h:
                tr = {"step": s, "time": t, "lv": x}
                trades.append(tr)
                # after an upward cross the high comes after entry; a stop needs the close to fall back
                hit_tp, hit_sl = h >= x["tp"], c <= x["sl"]
                if hit_tp or hit_sl:
                    finish(tr, "BOTH" if (hit_tp and hit_sl) else ("TP" if hit_tp else "SL"))
                else:
                    open_tr[s] = tr
        max_open = max(max_open, len(open_tr))
        prev_close = c
    last_close = candles[-1][4]
    for tr in open_tr.values():
        tr["result"] = "OPEN"
        tr["pnl"] = tr["pnl_best"] = NOTIONAL * (last_close / tr["lv"]["entry"] - 1)
    return trades, max_open


def main():
    global METHODS
    args = sys.argv[1:]
    if args:                       # e.g. python3 final_test.py 2 1   -> TP 2% / SL 1%
        if len(args) != 2:
            sys.exit("Use: python3 final_test.py TP SL   (example: python3 final_test.py 2 1)")
        METHODS = [("TP" + args[0] + "/SL" + args[1], float(args[0]), float(args[1]))]
    now = datetime.now(timezone.utc)
    end_ms = int(datetime(now.year, now.month, now.day, tzinfo=timezone.utc).timestamp() * 1000)
    start_ms = end_ms - DAYS_BACK * DAY_MS
    days = [k for k in daily_candles(start_ms, end_ms - 1) if int(k[0]) < end_ms]

    big = []
    for k in days:
        o, h = float(k[1]), float(k[2])
        rise = (h / o - 1) * 100
        if rise >= MIN_RISE:
            big.append((int(k[0]), rise))

    out = []
    p = out.append
    first = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    last = datetime.fromtimestamp((end_ms - DAY_MS) / 1000, timezone.utc).date()
    p(f"BTCUSDT futures | {first} to {last} | {len(days)} days checked")
    p(f"Days with 3%+ rise: {len(big)}")
    p("Levels +3% and above (no limit) | LONG on upward cross | $100 x 10x")
    for n, tp, sl in METHODS:
        p(f"{n} = TP {tp:g}% / SL {sl:g}%")
    p("")
    single = len(METHODS) == 1
    if single:
        head = f"{'Date':<11}{'Rise%':>6} |{'Trades':>7}{'TP':>4}{'SL':>4}{'P/L $':>10}{'Wallet $':>11}"
    else:
        head = f"{'Date':<11}{'Rise%':>6} |" + "".join(f"{n + ' $':>10}" for n, _, _ in METHODS)
    p(head)
    p("-" * len(head))

    stats = {m[0]: {"trades": 0, "TP": 0, "SL": 0, "BOTH": 0, "OPEN": 0,
                    "pnl": 0.0, "best_pnl": 0.0, "days": [], "max_open": 0, "max_open_day": None} for m in METHODS}
    warnings = []
    for day_ms, rise in big:
        d = datetime.fromtimestamp(day_ms / 1000, timezone.utc).date()
        candles = minute_candles(day_ms)
        if len(candles) != 1440:
            warnings.append(f"{d}: got {len(candles)} of 1440 minute candles")
        base = candles[0][1]
        row = []
        for name, tp, sl in METHODS:
            trades, day_max_open = simulate(candles, base, tp, sl)
            st = stats[name]
            day_pnl = sum(t["pnl"] for t in trades)
            st["trades"] += len(trades)
            for t in trades:
                st[t["result"]] += 1
            st["pnl"] += day_pnl
            st["best_pnl"] += sum(t["pnl_best"] for t in trades)
            st["days"].append((d, day_pnl, len(trades)))
            if day_max_open > st["max_open"]:
                st["max_open"], st["max_open_day"] = day_max_open, d
            row.append(day_pnl)
        if single:
            st = stats[METHODS[0][0]]
            day_tp = sum(t["result"] == "TP" for t in trades)
            day_sl = sum(t["result"] == "SL" for t in trades)
            p(f"{str(d):<11}{rise:>6.1f} |{len(trades):>7}{day_tp:>4}{day_sl:>4}"
              f"{money(row[0]):>10}{WALLET + st['pnl']:>11,.2f}")
        else:
            p(f"{str(d):<11}{rise:>6.1f} |" + "".join(f"{money(x):>10}" for x in row))
    p("-" * len(head))
    if not single:
        p(f"{'TOTAL':<11}{'':>6} |" + "".join(f"{money(stats[n]['pnl']):>10}" for n, _, _ in METHODS))
    p("")

    for name, tp, sl in METHODS:
        st = stats[name]
        n = st["trades"]
        assert st["TP"] + st["SL"] + st["BOTH"] + st["OPEN"] == n, "count mismatch"
        closed = st["TP"] + st["SL"] + st["BOTH"]
        winrate = (st["TP"] / closed * 100) if closed else 0.0
        fees = n * NOTIONAL * FEE_RATE * 2
        net = st["pnl"] - fees
        trade_days = [x for x in st["days"] if x[2] > 0]
        p(f"=== Method {name}: TP {tp}% / SL {sl}% ===")
        p(f"Trades     : {n}  (TP {st['TP']} + SL {st['SL']} + BOTH {st['BOTH']} + OPEN {st['OPEN']})")
        p(f"Win rate   : {winrate:.1f}%  (TP / closed trades)")
        p(f"Trade days : {len(trade_days)} of {len(big)}")
        p(f"P/L no fee : {st['pnl']:>+9.2f}  -> wallet {WALLET + st['pnl']:,.2f}")
        if st["BOTH"]:
            p(f"  (if BOTH = win: {st['best_pnl']:+.2f})")
        mo = st["max_open"]
        flag = "OK" if mo * MARGIN <= WALLET else "NOT ENOUGH - wallet too small!"
        p(f"Max open   : {mo} trades together on {st['max_open_day']} (margin ${mo * MARGIN:,.0f}) {flag}")
        p(f"Fees       : {-fees:>+9.2f}  ({n} trades x ${NOTIONAL * FEE_RATE * 2:.2f})")
        p(f"P/L + fees : {net:>+9.2f}  -> wallet {WALLET + net:,.2f}")
        if trade_days:
            best = max(trade_days, key=lambda x: x[1])
            worst = min(trade_days, key=lambda x: x[1])
            p(f"Best day   : {best[0]}  {best[1]:+.2f}")
            p(f"Worst day  : {worst[0]}  {worst[1]:+.2f}")
        p("")

    # ---------- simple one-table summary ----------
    s = []
    s.append(f"BTC {first} to {last} | {len(big)} days 3%+ | $100x10x | fee $1/trade")
    s.append("")
    hdr = (f"{'Method':<12}{'Trades':>7}{'TP':>5}{'SL':>5}{'Open':>5}{'Win%':>6}"
           f"{'No fee $':>10}{'Fees $':>8}{'Net $':>9}{'Wallet $':>10}")
    s.append(hdr)
    s.append("-" * len(hdr))
    for name, tp, sl in METHODS:
        st = stats[name]
        n = st["trades"]
        closed = st["TP"] + st["SL"] + st["BOTH"]
        winrate = (st["TP"] / closed * 100) if closed else 0.0
        fees = n * NOTIONAL * FEE_RATE * 2
        net = st["pnl"] - fees
        label = f"{tp:g}/{sl:g}"
        s.append(f"{label:<12}{n:>7}{st['TP']:>5}{st['SL'] + st['BOTH']:>5}{st['OPEN']:>5}{winrate:>6.1f}"
                 f"{money(st['pnl']):>10}{-fees:>8.0f}{money(net):>9}{WALLET + net:>10,.2f}")
    s.append("-" * len(hdr))
    mo_all = ", ".join(str(stats[n]["max_open"]) for n, _, _ in METHODS)
    ok = all(stats[n]["max_open"] * MARGIN <= WALLET for n, _, _ in METHODS)
    s.append(f"Max open together: {mo_all}  -> {'wallet OK' if ok else 'WALLET TOO SMALL'}")
    s.append("Data check: " + ("all days complete" if not warnings else "; ".join(warnings)))

    if warnings:
        p("WARNINGS:")
        for w in warnings:
            p("  " + w)
    else:
        p("Data check : all days complete (1440 minutes each)")
    p("")
    p("=== SIMPLE SUMMARY ===")
    out.extend(s)

    text = "\n".join(out)
    with open("final_report.txt", "w") as f:
        f.write(text + "\n")
    if len(METHODS) > 1:
        print("\n".join(s))           # screen: only the simple table
        print("\n(Full day-by-day details saved in final_report.txt)")
    else:
        print(text)
        print("\nSaved: final_report.txt")


if __name__ == "__main__":
    main()
