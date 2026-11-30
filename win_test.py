#!/usr/bin/env python3
"""
RULE Y TEST - BTCUSDT futures, last 365 days.
(uses the tested trade engine in both_test.py - keep both files in the same folder)

Points : +1%, +2% ... and -1%, -2% ... of each day's 05:30 IST opening price.
Trades : one at a time; each runs until TP or SL (even into the next day).
Rule Y : trade WINS (TP)  -> next trade is the OTHER side (follow the chart)
         trade LOSES (SL) -> next trade is the SAME side again
Start  : tested twice - first trade LONG, and first trade SHORT.
Models : A = TP 0.5 / SL 0.25,  B = TP 0.75 / SL 0.5,  C = TP 0.8 / SL 0.4
Money  : $100 x 10x = $1,000 per trade, $1 fee per trade, wallet $1,000 each.
Day    : 05:30 IST to next day 05:29 IST; a trade counts on the day it CLOSES.

Run:
  python3 win_test.py                  -> 1-year report (saved in win_report.txt)
  python3 win_test.py day 2026-11-29   -> every trade of that day (6 lists)
  python3 win_test.py x ...            -> rule X instead (TP same side, SL switch)
"""
import sys
from datetime import datetime, timedelta, timezone
import both_test as b

RULE = "y"
IST = timezone(timedelta(hours=5, minutes=30))
MODELS = [("A", 0.5, 0.25), ("B", 0.75, 0.5), ("C", 0.8, 0.4)]
STARTS = ["LONG", "SHORT"]
CONFIGS = [(f"{m}-{s[0]}", m, tp, sl, s) for m, tp, sl in MODELS for s in STARTS]
FEE = b.FEE_PER_TRADE
DAY_MS = b.DAY_MS


def rule_text():
    if RULE == "y":
        return "Rule Y: TP -> other side next, SL -> same side again"
    return "Rule X: TP -> same side next, SL -> other side"


def day_start_ms(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def hm(ms, day_ms):
    t = datetime.fromtimestamp(ms / 1000, IST)
    return t.strftime("%H:%M") + ("" if ms < day_ms + DAY_MS else "+1")


def one_day(date_text):
    d = datetime.strptime(date_text, "%Y-%m-%d").date()
    day_ms = day_start_ms(d)
    candles = b.minute_candles(day_ms)
    nxt = b.minute_candles(day_ms + DAY_MS)
    base = candles[0][1]
    out = []
    p = out.append
    p(f"BTC  {d}  05:30 IST -> {d + timedelta(days=1)} 05:29 IST")
    p(f"Opening: {base:,.2f}   High: {max(k[2] for k in candles):,.2f}"
      f"   Low: {min(k[3] for k in candles):,.2f}")
    p("Points: " + "   ".join(f"{s:+d}% = {base * (1 + s / 100):,.0f}" for s in (2, 1, -1, -2)) + " ...")
    p(rule_text())
    p("(Starts free at 05:30. '+1' = time on the next day.)")
    for label, m, tp, sl, start in CONFIGS:
        state = {"rule": RULE, "next": start}
        trades, _, cur = b.simulate_one(candles, base, tp, sl, None, state)
        if cur is not None and nxt:                 # let it finish, no new trades
            for (t, o, h, l, c) in nxt:
                if cur["side"] == "LONG":
                    hit_tp, hit_sl = h >= cur["tp"], l <= cur["sl"]
                else:
                    hit_tp, hit_sl = l <= cur["tp"], h >= cur["sl"]
                if hit_tp or hit_sl:
                    b.finish(cur, hit_tp, hit_sl)
                    cur["t_out"] = t
                    trades.append(cur)
                    cur = None
                    break
        p("")
        p(f"=== Model {m} (TP {tp}% / SL {sl}%), first trade {start} ===")
        p(f"{'#':>2} {'Side':<5} {'Point':>5} {'In':>7} {'Entry':>9} {'Out':>7} {'Exit':>9} {'Res':>4} {'P/L $':>7}")
        for i, t in enumerate(trades, 1):
            ex = t["tp"] if t["result"] == "TP" else t["sl"]
            res = "SL*" if t["result"] == "BOTH" else t["result"]
            p(f"{i:>2} {t['side']:<5} {t['p']:>+4d}% {hm(t['t_in'], day_ms):>7} {t['entry']:>9,.0f}"
              f" {hm(t['t_out'], day_ms):>7} {ex:>9,.0f} {res:>4} {b.money(t['pnl']):>7}")
        if cur is not None:
            p(f"   {cur['side']} at {cur['p']:+d}% still running after 2 days (not counted)")
        n = len(trades)
        tpn = sum(t["result"] == "TP" for t in trades)
        g = sum(t["pnl"] for t in trades)
        p(f"Trades {n} | TP {tpn} | SL {n - tpn} | P/L {b.money(g)} | fees -{n * FEE:.0f}"
          f" | net {b.money(g - n * FEE)}")
    p("")
    p("SL* = TP and SL touched in the same minute; counted as a loss.")
    text = "\n".join(out)
    with open(f"win_day_{d}.txt", "w") as f:
        f.write(text + "\n")
    print(text)


def year():
    now = datetime.now(timezone.utc)
    end_ms = day_start_ms(now.date())
    start_ms = end_ms - b.DAYS_BACK * DAY_MS
    k_n = len(CONFIGS)
    carry = [None] * k_n
    state = [{"rule": RULE, "next": c[4]} for c in CONFIGS]
    wallet = [b.WALLET] * k_n
    low = [b.WALLET] * k_n
    broke = [None] * k_n
    tot = [{"n": 0, "tp": 0, "gross": 0.0} for _ in CONFIGS]
    month = {}
    labels = [c[0] for c in CONFIGS]
    rows = [f"{'Date':<11}" + "".join(f"{l:>9}" for l in labels), "-" * (11 + 9 * k_n)]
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
        mk = d.strftime("%Y-%m")
        month.setdefault(mk, [0.0] * k_n)
        line = f"{str(d):<11}"
        for k, (label, m, tp, sl, start) in enumerate(CONFIGS):
            trades, _, carry[k] = b.simulate_one(candles, base, tp, sl, carry[k], state[k])
            n = len(trades)
            g = sum(t["pnl"] for t in trades)
            net = g - n * FEE
            wallet[k] += net
            low[k] = min(low[k], wallet[k])
            if broke[k] is None and wallet[k] < b.MARGIN:
                broke[k] = d
            tot[k]["n"] += n
            tot[k]["tp"] += sum(t["result"] == "TP" for t in trades)
            tot[k]["gross"] += g
            month[mk][k] += net
            line += f"{b.money(net):>9}"
        rows.append(line)
        if (i + 1) % 30 == 0 or i + 1 == b.DAYS_BACK:
            print(f"Checked {i + 1}/{b.DAYS_BACK} days...", flush=True)

    first = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    last = datetime.fromtimestamp((end_ms - DAY_MS) / 1000, timezone.utc).date()
    s = []
    s.append(f"BTC {first} to {last} | 1 trade at a time | $100x10x | $1 fee")
    s.append(rule_text())
    s.append("A = TP 0.5/SL 0.25   B = TP 0.75/SL 0.5   C = TP 0.8/SL 0.4")
    s.append("-L = first trade LONG    -S = first trade SHORT")
    s.append("")
    hdr = (f"{'Model':<7}{'Trades':>7}{'TP':>6}{'SL':>6}{'Win%':>6}"
           f"{'No fee $':>10}{'Fees $':>8}{'Net $':>10}{'Wallet $':>11}")
    s.append(hdr)
    s.append("-" * len(hdr))
    for k, label in enumerate(labels):
        t = tot[k]
        win = t["tp"] / t["n"] * 100 if t["n"] else 0.0
        fees = t["n"] * FEE
        net = t["gross"] - fees
        s.append(f"{label:<7}{t['n']:>7}{t['tp']:>6}{t['n'] - t['tp']:>6}{win:>6.1f}"
                 f"{b.money(t['gross']):>10}{-fees:>8.0f}{b.money(net):>10}{b.WALLET + net:>11,.2f}")
    s.append("-" * len(hdr))
    if any(broke):
        s.append("WALLET RAN OUT (below $100) on:")
        for k in range(k_n):
            if broke[k]:
                s.append(f"  {labels[k]:<6} {broke[k]}")
    still = [labels[k] for k in range(k_n) if carry[k] is not None]
    if still:
        s.append("Still running at the end (not counted): " + ", ".join(still))
    s.append("Data check: " + ("all days complete" if not warnings else f"{len(warnings)} day(s) incomplete"))
    s.append("")
    mh = f"{'Month':<9}" + "".join(f"{l:>11}" for l in labels)
    s.append("NET PROFIT/LOSS BY MONTH (after fees)")
    s.append(mh)
    s.append("-" * len(mh))
    for mk in sorted(month):
        s.append(f"{mk:<9}" + "".join(f"{b.money(x):>11}" for x in month[mk]))

    with open("win_report.txt", "w") as f:
        f.write("\n".join(s + ["", "=== DAILY NET $ (after fees) ==="] + rows) + "\n")
    print()
    print("\n".join(s))
    print("\nDaily rows saved in win_report.txt")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "x":
        RULE = "wsls"
        args = args[1:]
    if len(args) >= 2 and args[0] == "day":
        one_day(args[1])
    else:
        year()
