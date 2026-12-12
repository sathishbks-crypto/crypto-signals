#!/usr/bin/env python3
"""
CYCLE TEST on an NSE stock (same rules as the BTC cycle test)

    python3 nse_cycle.py                     (KPRMILL, last 1 month, travel 5%, wait 1%)
    python3 nse_cycle.py sym=KPRMILL travel=5 wait=1 days=30

RULES (user's, same as BTC)
 - First trade at the first 5-minute candle of the period (9:15 AM), at its open price.
 - From the trade's open price, EVERY movement up and down is added (up 2% + down 3% = 5%),
   as % of the trade's open price. When the total reaches 5% -> close the trade there.
 - Wait until price has moved 1% more (up, down or mixed) -> open the next trade. Repeat.
 - Rule A = LONG every time.  Rule B = SHORT every time.  (Same open / close moments.)
 - The jump between yesterday's close and today's open also counts as movement.
 - A trade still open at the end is closed at the last price.
 - Money: Rs 10,000 per trade x 5 = Rs 50,000 trade size.
   Charges (approx): Rs 20 brokerage per order + 0.025% STT on the sell + ~0.01% other charges per side.
 - Data: Yahoo Finance 5-minute candles (green candle: low first then high, red: high first then low).
   Note: in the cash market a SHORT cannot be held overnight - Rule B here is only a "what if".
"""
import json, os, sys, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
SYM = ARGS.get("sym", "KPRMILL").upper()
TRAVEL = float(ARGS.get("travel", 5)) / 100
WAIT = float(ARGS.get("wait", 1)) / 100
DAYS = int(ARGS.get("days", 30))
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
    for a in range(4):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            err = e
            time.sleep(2 * (a + 1))
    raise RuntimeError(f"download failed: {err}")


def candles():
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(SYM)}.NS"
           f"?interval=5m&range=60d")
    d = json.loads(fetch(url))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    start = datetime.now(IST) - timedelta(days=DAYS)
    out = []
    for i, ts in enumerate(d.get("timestamp") or []):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or o <= 0:
            continue
        dt = datetime.fromtimestamp(ts, IST)
        if dt >= start:
            out.append((dt, o, h, l, c))
    return out


def path(o, h, l, c):
    return (o, l, h, c) if c >= o else (o, h, l, c)


def charges(e, x):
    """round-trip charges in Rs for a Rs 50,000 trade"""
    buy, sell = SIZE, SIZE * x / e
    return 40 + sell * 0.00025 + (buy + sell) * 0.0001


def run(bars):
    trades, state = [], "IN"
    ref = bars[0][1]
    entry, t_in = ref, bars[0][0]
    up = down = 0.0
    prev = ref
    for t, o, h, l, c in bars:
        for px in path(o, h, l, c):
            while px != prev:
                need = (TRAVEL if state == "IN" else WAIT) * ref - (up + down)
                move = px - prev
                if abs(move) < need:
                    if move > 0:
                        up += move
                    else:
                        down -= move
                    prev = px
                    break
                level = prev + (need if move > 0 else -need)
                if move > 0:
                    up += need
                else:
                    down += need
                if state == "IN":
                    trades.append((t_in, t, entry, level, up / ref * 100, down / ref * 100, False))
                    state = "WAIT"
                else:
                    entry, t_in = level, t
                    state = "IN"
                ref, up, down, prev = level, 0.0, 0.0, level
    if state == "IN":
        trades.append((t_in, bars[-1][0], entry, bars[-1][4], up / ref * 100, down / ref * 100, True))
    return trades


def main():
    print(f"Downloading {SYM} 5-minute candles ...", flush=True)
    bars = candles()
    if not bars:
        print("No data.")
        return
    trades = run(bars)
    say("")
    say(f"CYCLE TEST | {SYM} (NSE) | {bars[0][0]:%d-%m-%Y %H:%M} -> {bars[-1][0]:%d-%m-%Y %H:%M} | "
        f"close after {TRAVEL * 100:g}% travel (up + down), next trade after {WAIT * 100:g}% | "
        f"Rs 10,000 x {LEV}x | charges incl.")
    say(f"Price: first {bars[0][1]:,.2f}  last {bars[-1][4]:,.2f}  ({(bars[-1][4] / bars[0][1] - 1) * 100:+.1f}%)")
    say("")
    say(f"{'No':>3} {'Open':<17}{'Close':<17}{'Open Rs':>9}{'Close Rs':>10}{'Up%':>7}{'Down%':>7}"
        f"{'A LONG%':>9}{'A Rs':>8}{'B SHORT%':>10}{'B Rs':>8}")
    tot = {1: 0.0, -1: 0.0}
    win = {1: 0, -1: 0}
    for i, (ti, to, e, x, u, d, still) in enumerate(trades, 1):
        ch = charges(e, x)
        lp = (x - e) / e * 100
        lr = SIZE * lp / 100 - ch
        sr = -SIZE * lp / 100 - ch
        tot[1] += lr
        tot[-1] += sr
        win[1] += lr > 0
        win[-1] += sr > 0
        say(f"{i:>3} {ti:%d-%m %H:%M}      {to:%d-%m %H:%M}{'*' if still else ' '}     {e:>9,.2f}{x:>10,.2f}"
            f"{u:>7.2f}{d:>7.2f}{lp:>+8.2f}%{lr:>+8.0f}{-lp:>+9.2f}%{sr:>+8.0f}")
    n = len(trades)
    say("")
    say(f"Trades: {n}")
    say(f"Rule A - LONG every time:  {win[1]} profit, {n - win[1]} loss   total Rs {tot[1]:+,.0f}")
    say(f"Rule B - SHORT every time: {win[-1]} profit, {n - win[-1]} loss   total Rs {tot[-1]:+,.0f}")
    say(f"Charges paid (each rule): about Rs {sum(charges(t[2], t[3]) for t in trades):,.0f}")
    say("* = still open at the end, closed at the last price.")
    fn = f"nse_cycle_{SYM}_t{TRAVEL * 100:g}.txt"
    with open(fn, "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: {fn}")


if __name__ == "__main__":
    main()
