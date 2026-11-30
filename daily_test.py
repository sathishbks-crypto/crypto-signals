#!/usr/bin/env python3
"""
DAILY REPORT - BTCUSDT futures, last 365 days, "one trade at a time" point rule.
(uses the same tested logic as both_test.py - keep both files in the same folder)

Points  : +1%, +2% ... and -1%, -2% ... of each day's 05:30 IST opening price.
Rule    : one trade at a time; it runs until TP or SL (even into the next day).
          ONE order for all points: after a LONG the next trade is a SHORT and
          after a SHORT the next is a LONG, at whichever point it happens.
          First trade of all = SHORT (then LONG, SHORT ...).
          (python3 daily_test.py long ...   -> first trade LONG instead)
          (python3 daily_test.py point ...  -> old rule: each point its own order)
Models  : TP 0.5 / SL 0.25,  TP 0.75 / SL 0.5,  TP 0.8 / SL 0.4  (% of opening price)
Money   : $100 x 10x = $1,000 per trade, $1 fee per trade, start wallet $1,000.
Day     : 05:30 IST to next day 05:29 IST. A trade is counted on the day it CLOSES.

Run:
  python3 daily_test.py                  -> 1-year daily report (daily_report.txt)
  python3 daily_test.py day 2026-11-29   -> every trade of that one day
"""
import sys
from datetime import datetime, timedelta, timezone
import both_test as b

GLOBAL = True          # True = ONE order for all points (alternates overall)
FIRST = "SHORT"        # side of the very first trade ("SHORT" or "LONG")


def new_state():
    if not GLOBAL:
        return None
    return {"last": "LONG"} if FIRST == "SHORT" else {}

IST = timezone(timedelta(hours=5, minutes=30))
MODELS = [(0.5, 0.25), (0.75, 0.5), (0.8, 0.4)]
NAMES = ["A 0.5/0.25", "B 0.75/0.5", "C 0.8/0.4"]
FEE = b.FEE_PER_TRADE
DAY_MS = b.DAY_MS


def hm(ms, day_ms):
    t = datetime.fromtimestamp(ms / 1000, IST)
    extra = "" if ms < day_ms + DAY_MS else "+1"
    return t.strftime("%H:%M") + extra


def day_start_ms(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def one_day(date_text):
    d = datetime.strptime(date_text, "%Y-%m-%d").date()
    day_ms = day_start_ms(d)
    candles = b.minute_candles(day_ms)
    nxt = b.minute_candles(day_ms + DAY_MS)       # to finish trades still running at 05:29
    base = candles[0][1]
    out = []
    p = out.append
    p(f"BTC  {d}  05:30 IST -> {d + timedelta(days=1)} 05:29 IST")
    p(f"Opening price: {base:,.2f}   High: {max(k[2] for k in candles):,.2f}"
      f"   Low: {min(k[3] for k in candles):,.2f}")
    pts = "   ".join(f"{s:+d}% = {base * (1 + s / 100):,.0f}" for s in (2, 1, -1, -2))
    p(f"Points: {pts} ...")
    p("Rule: " + (f"ONE order for all points, first {FIRST}, then alternate" if GLOBAL
                   else "each point its own LONG/SHORT order"))
    p(f"(Starts free at 05:30, first trade {FIRST if GLOBAL else 'LONG'}."
      " '+1' = time on the next day.)")
    for (tp, sl), name in zip(MODELS, NAMES):
        trades, _, cur = b.simulate_one(candles, base, tp, sl, None, new_state())
        late = []
        if cur is not None and nxt:               # let it run until TP/SL, no new trades
            for (t, o, h, l, c) in nxt:
                if cur["side"] == "LONG":
                    hit_tp, hit_sl = h >= cur["tp"], l <= cur["sl"]
                else:
                    hit_tp, hit_sl = l <= cur["tp"], h >= cur["sl"]
                if hit_tp or hit_sl:
                    b.finish(cur, hit_tp, hit_sl)
                    cur["t_out"] = t
                    late.append(cur)
                    cur = None
                    break
        all_tr = trades + late
        p("")
        p(f"=== Model {name}  (TP {tp}% / SL {sl}%) ===")
        p(f"{'#':>2} {'Side':<5} {'Point':>5} {'In':>7} {'Entry':>9} {'Out':>7} {'Exit':>9} {'Res':>4} {'P/L $':>7}")
        for i, t in enumerate(all_tr, 1):
            if t["result"] == "TP":
                ex = t["tp"]
            else:
                ex = t["sl"]
            p(f"{i:>2} {t['side']:<5} {t['p']:>+4d}% {hm(t['t_in'], day_ms):>7} {t['entry']:>9,.0f}"
              f" {hm(t['t_out'], day_ms):>7} {ex:>9,.0f} {t['result'] if t['result'] != 'BOTH' else 'SL*':>4}"
              f" {b.money(t['pnl']):>7}")
        if cur is not None:
            p(f"   {cur['side']} at {cur['p']:+d}% still running after 2 days (not counted)")
        n = len(all_tr)
        tp_n = sum(t["result"] == "TP" for t in all_tr)
        gross = sum(t["pnl"] for t in all_tr)
        p(f"Trades {n} | TP {tp_n} | SL {n - tp_n} | P/L {b.money(gross)}"
          f" | fees -{n * FEE:.0f} | net {b.money(gross - n * FEE)}")
    p("")
    p("SL* = TP and SL touched in the same minute; counted as a loss.")
    text = "\n".join(out)
    with open(f"day_{d}.txt", "w") as f:
        f.write(text + "\n")
    print(text)


def year():
    now = datetime.now(timezone.utc)
    end_ms = day_start_ms(now.date())
    start_ms = end_ms - b.DAYS_BACK * DAY_MS
    carry = [None] * len(MODELS)
    state = [new_state() for _ in MODELS]
    wallet = [b.WALLET] * len(MODELS)
    tot = [{"n": 0, "tp": 0, "gross": 0.0} for _ in MODELS]
    month = {}
    rows = []
    hdr = f"{'Date':<11}" + "".join(f" |{'Tr':>3}{'TP':>3}{'SL':>3}{'Net $':>8}" for _ in MODELS)
    rows.append(f"{'':<11}" + "".join(f" |{n:^17}" for n in NAMES))
    rows.append(hdr)
    rows.append("-" * len(hdr))
    warnings = []
    for i in range(b.DAYS_BACK):
        day_ms = start_ms + i * DAY_MS
        d = datetime.fromtimestamp(day_ms / 1000, timezone.utc).date()
        candles = b.minute_candles(day_ms)
        if len(candles) != 1440:
            warnings.append(f"{d}: {len(candles)} of 1440 minutes")
            if not candles:
                continue
        base = candles[0][1]
        line = f"{str(d):<11}"
        mkey = d.strftime("%Y-%m")
        month.setdefault(mkey, [0.0] * len(MODELS))
        for k, (tp, sl) in enumerate(MODELS):
            trades, _, carry[k] = b.simulate_one(candles, base, tp, sl, carry[k], state[k])
            n = len(trades)
            tp_n = sum(t["result"] == "TP" for t in trades)
            gross = sum(t["pnl"] for t in trades)
            net = gross - n * FEE
            wallet[k] += net
            tot[k]["n"] += n; tot[k]["tp"] += tp_n; tot[k]["gross"] += gross
            month[mkey][k] += net
            line += f" |{n:>3}{tp_n:>3}{n - tp_n:>3}{b.money(net):>8}"
        rows.append(line)
        if (i + 1) % 30 == 0 or i + 1 == b.DAYS_BACK:
            print(f"Checked {i + 1}/{b.DAYS_BACK} days...", flush=True)
    rows.append("-" * len(hdr))
    rows.append("Tr = trades closed that day, Net $ = profit/loss after $1 fee per trade")

    s = []
    first = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    last = datetime.fromtimestamp((end_ms - DAY_MS) / 1000, timezone.utc).date()
    s.append(f"BTC {first} to {last} | 1 trade at a time | $100x10x | $1 fee")
    s.append("Rule: " + (f"ONE order for all points, first trade {FIRST}" if GLOBAL
                         else "each point its own LONG/SHORT order"))
    s.append("")
    mh = f"{'Month':<9}" + "".join(f"{n:>14}" for n in NAMES)
    s.append(mh)
    s.append("-" * len(mh))
    for m in sorted(month):
        s.append(f"{m:<9}" + "".join(f"{b.money(x):>14}" for x in month[m]))
    s.append("-" * len(mh))
    s.append(f"{'Trades':<9}" + "".join(f"{t['n']:>14}" for t in tot))
    s.append(f"{'TP / SL':<9}" + "".join(f"{str(t['tp']) + ' / ' + str(t['n'] - t['tp']):>14}" for t in tot))
    s.append(f"{'Win %':<9}" + "".join(f"{(t['tp'] / t['n'] * 100 if t['n'] else 0):>14.1f}" for t in tot))
    s.append(f"{'No fee $':<9}" + "".join(f"{b.money(t['gross']):>14}" for t in tot))
    s.append(f"{'Wallet $':<9}" + "".join(f"{w:>14,.2f}" for w in wallet))
    open_now = [NAMES[k].split()[0] for k in range(len(MODELS)) if carry[k] is not None]
    if open_now:
        s.append(f"(Still running at the end, not counted: model {', '.join(open_now)})")
    s.append("Data check: " + ("all days complete" if not warnings else "; ".join(warnings)))
    with open("daily_report.txt", "w") as f:
        f.write("\n".join(s + ["", "=== DAILY ==="] + rows) + "\n")
    print()
    print("\n".join(s))
    print("\nDaily rows saved in daily_report.txt")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "point":
        GLOBAL = False
        args = args[1:]
    if args and args[0] in ("long", "short"):
        FIRST = args[0].upper()
        args = args[1:]
    if len(args) >= 2 and args[0] == "day":
        one_day(args[1])
    else:
        year()
