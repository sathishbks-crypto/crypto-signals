#!/usr/bin/env python3
"""
16 RULES TEST - 4 steps of 0.5% from the 5:30 AM IST open

    python3 grid16_backtest.py              (top 20 coins, last 365 days)
    python3 grid16_backtest.py coins=10     (fewer coins = faster download)
    python3 grid16_backtest.py days=90      (shorter period)
    python3 grid16_backtest.py btc days=30  (only BTC, last 30 days)
    python3 grid16_backtest.py btc days=365 sl=1 tp=1     (stop-loss 1%, take-profit 1%)
    python3 grid16_backtest.py btc days=365 step=1        (each change = 1% instead of 0.5%)

First run downloads 1-minute candles from Binance futures (about 1-2 minutes per coin,
saved in folder grid_data, so the next run is fast).

RULES (user's)
 - Every day at 5:30 AM IST (= 00:00 UTC) take the coin's price at the open of the first candle = P0.
 - Freeze the levels right away: one step = 0.5% of P0 (NOT recalculated later).
   Example P0 = 1000 -> levels ... 990, 995, 1000, 1005, 1010, 1015, 1020 ...
 - Follow the price: every time it reaches the next level up it is a "+" step, the next level
   down a "-" step. The first 4 steps make one of 16 patterns (Rule 1 = + + + +, ... see table).
 - When the 4th step happens -> trade at that level price, $100 per trade.
   Both are tested separately for every rule: a LONG trade and a SHORT trade.
 - LONG:  stop-loss 0.5% below entry, take-profit 1% above entry.
   SHORT: stop-loss 0.5% above entry, take-profit 1% below entry.
 - If neither is hit, the trade is closed at the end of the day (next 5:30 AM IST).
 - One pattern per coin per day. If 4 steps don't happen in the day -> no trade that day.
 - Wallet: no balance limit (every trade is counted). $100 per trade at 5x leverage
   (trade size $500). Fees 0.05% per side included.
 - Inside one 1-minute candle: green candle = low first then high, red candle = high first then low.
"""
import json, os, sys, time, urllib.request, urllib.parse, urllib.error
from array import array
from datetime import datetime, timezone

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
N_COINS = int(ARGS.get("coins", 20))
DAYS = int(ARGS.get("days", 365))
LEV = 5
TRADE_USD = 100.0
STEP = float(ARGS.get("step", 0.5)) / 100   # step=1 -> each change = 1% of the 5:30 AM price
SL = float(ARGS.get("sl", 0.5)) / 100       # sl=1  -> stop-loss 1%
TP = float(ARGS.get("tp", 1.0)) / 100       # tp=0.5 -> take-profit 0.5%
FEE = 0.0005
M1, DAY = 60_000, 86_400_000
BASE = "https://fapi.binance.com"
CACHE = "grid_data"
STABLE = {"USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "BUSDUSDT", "USDPUSDT", "DAIUSDT"}
OUT = []

RULES = ["++++", "+++-", "++-+", "++--", "+-++", "+-+-", "+--+", "+---",
         "----", "---+", "--+-", "--++", "-+--", "-+-+", "-++-", "-+++"]


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def get(path, params):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for a in range(5):
        try:
            time.sleep(0.15)
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 422):
                raise
            time.sleep(3 * (a + 1))
        except Exception:
            time.sleep(3 * (a + 1))
    raise RuntimeError("download failed " + url)


def top_symbols(n):
    info = get("/fapi/v1/exchangeInfo", None)
    ok = {s["symbol"] for s in info["symbols"] if s.get("contractType") == "PERPETUAL"
          and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"}
    tick = [t for t in get("/fapi/v1/ticker/24hr", None) if t["symbol"] in ok and t["symbol"] not in STABLE]
    tick.sort(key=lambda t: float(t["quoteVolume"]), reverse=True)
    return [t["symbol"] for t in tick[:n]]


def candles(sym, start, end):
    """1m candles as one flat array: t, o, h, l, c, t, o, h, l, c ..."""
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, f"{sym}_{start}_{end}.bin")
    a = array("d")
    if os.path.exists(p):
        with open(p, "rb") as f:
            a.frombytes(f.read())
        return a
    t = start
    while t < end:
        try:
            d = get("/fapi/v1/klines", {"symbol": sym, "interval": "1m", "startTime": t,
                                        "endTime": end - 1, "limit": 1000})
        except urllib.error.HTTPError:
            break
        if not d:
            break
        for k in d:
            a.extend((k[0], float(k[1]), float(k[2]), float(k[3]), float(k[4])))
        t = d[-1][0] + M1
        if len(d) < 1000:
            break
    with open(p + ".tmp", "wb") as f:
        a.tofile(f)
    os.replace(p + ".tmp", p)
    return a


def path(o, h, l, c):
    return (o, l, h, c) if c >= o else (o, h, l, c)


def trade(a, i, n_end, entry, side):
    """walk candles from index i to n_end (exclusive). returns (result, exit price)"""
    sl = entry * (1 - side * SL)
    tp = entry * (1 + side * TP)
    last = entry
    for j in range(i, n_end):
        o, h, l, c = a[5 * j + 1], a[5 * j + 2], a[5 * j + 3], a[5 * j + 4]
        pts = path(o, h, l, c)
        for k, px in enumerate(pts):
            if side == 1:
                if px <= sl:
                    return "SL", (o if k == 0 else sl)
                if px >= tp:
                    return "TP", (o if k == 0 else tp)
            else:
                if px >= sl:
                    return "SL", (o if k == 0 else sl)
                if px <= tp:
                    return "TP", (o if k == 0 else tp)
        last = c
    return "END", last


def one_day(a, i0, i1):
    """from candle i0 (5:30 IST open) to i1: find the 4-step pattern.
    returns (pattern, entry price, next candle index) or None"""
    p0 = a[5 * i0 + 1]
    step = p0 * STEP
    k, moves = 0, ""
    prev = p0
    for j in range(i0, i1):
        o, h, l, c = a[5 * j + 1], a[5 * j + 2], a[5 * j + 3], a[5 * j + 4]
        for px in path(o, h, l, c):
            if px > prev:                                     # price moving up inside the candle
                while px >= p0 + (k + 1) * step - 1e-12 and len(moves) < 4:
                    k += 1
                    moves += "+"
            elif px < prev:                                   # moving down
                while px <= p0 + (k - 1) * step + 1e-12 and len(moves) < 4:
                    k -= 1
                    moves += "-"
            prev = px
            if len(moves) == 4:
                return moves, p0 + k * step, j + 1
    return None


def main():
    end = int(time.time() * 1000)
    end -= end % DAY                                          # today 5:30 AM IST
    start = end - DAYS * DAY
    if "btc" in sys.argv[1:]:
        syms = ["BTCUSDT"]
    else:
        say(f"Getting top {N_COINS} coins ...")
        syms = top_symbols(N_COINS)
    stats = {r: {"seen": 0, 1: {"n": 0, "TP": 0, "SL": 0, "END": 0, "usd": 0.0},
                 -1: {"n": 0, "TP": 0, "SL": 0, "END": 0, "usd": 0.0}} for r in RULES}
    coin_days, no_pattern = 0, 0
    size = TRADE_USD * LEV
    for n, s in enumerate(syms, 1):
        print(f"  {n}/{len(syms)} {s} ...", flush=True)
        a = candles(s, start, end)
        cnt = len(a) // 5
        if cnt == 0:
            continue
        idx = {int(a[5 * j]): j for j in range(0, cnt) if int(a[5 * j]) % DAY == 0}
        for d in range(start, end, DAY):
            i0 = idx.get(d)
            if i0 is None:
                continue
            i1 = i0
            while i1 < cnt and a[5 * i1] < d + DAY:
                i1 += 1
            coin_days += 1
            r = one_day(a, i0, i1)
            if not r:
                no_pattern += 1
                continue
            pat, entry, nxt = r
            st = stats[pat]
            st["seen"] += 1
            for side in (1, -1):
                res, px = trade(a, nxt, i1, entry, side)
                ret = side * (px - entry) / entry
                usd = size * ret - size * FEE - size * (px / entry) * FEE
                x = st[side]
                x["n"] += 1
                x[res] += 1
                x["usd"] += usd
    say("")
    say(f"16 RULES | {'BTC only' if syms == ['BTCUSDT'] else f'top {len(syms)} coins'} | {datetime.fromtimestamp(start / 1000, timezone.utc):%Y-%m-%d} -> "
        f"{datetime.fromtimestamp(end / 1000, timezone.utc):%Y-%m-%d} ({DAYS} days) | step {STEP * 100:g}% of 5:30 AM price | "
        f"SL {SL * 100:g}% TP {TP * 100:g}% | $100 x {LEV}x | fees incl.")
    say(f"Coin-days checked: {coin_days}   4 steps completed: {coin_days - no_pattern}   not completed: {no_pattern}")
    for side, name in ((1, "LONG"), (-1, "SHORT")):
        say("")
        say(f"{name}:")
        say(f"{'Rule':>4} {'Pattern':>8}{'Trades':>8}{'TP':>7}{'SL':>7}{'DayEnd':>8}{'Win%':>7}{'Profit $':>11}{'Avg %':>8}")
        tot = {"n": 0, "TP": 0, "SL": 0, "END": 0, "usd": 0.0}
        for i, r in enumerate(RULES, 1):
            x = stats[r][side]
            for k in tot:
                tot[k] += x[k]
            win = x["TP"] / x["n"] * 100 if x["n"] else 0
            avg = x["usd"] / x["n"] / TRADE_USD * 100 if x["n"] else 0
            say(f"{i:>4} {' '.join(r):>8}{x['n']:>8}{x['TP']:>7}{x['SL']:>7}{x['END']:>8}{win:>6.0f}%"
                f"{x['usd']:>+11,.0f}{avg:>+7.1f}%")
        win = tot["TP"] / tot["n"] * 100 if tot["n"] else 0
        avg = tot["usd"] / tot["n"] / TRADE_USD * 100 if tot["n"] else 0
        say(f"{'ALL':>4} {'':>8}{tot['n']:>8}{tot['TP']:>7}{tot['SL']:>7}{tot['END']:>8}{win:>6.0f}%"
            f"{tot['usd']:>+11,.0f}{avg:>+7.1f}%")
    say("")
    say(f"TP = take-profit hit (+{TP * 100:g}%), SL = stop-loss hit (-{SL * 100:g}%), DayEnd = closed at next 5:30 AM.")
    say("Profit $ = total for all trades of that rule ($100 each, 5x). Avg % = average per trade on the $100.")
    with open(f"grid16_result_{DAYS}d_step{STEP * 100:g}_sl{SL * 100:g}_tp{TP * 100:g}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    with open(f"grid16_result_{DAYS}d_step{STEP * 100:g}_sl{SL * 100:g}_tp{TP * 100:g}.csv", "w") as f:
        f.write("Rule,Pattern,Side,Trades,TP,SL,DayEnd,Win%,Profit $,Avg %\n")
        for side, name in ((1, "LONG"), (-1, "SHORT")):
            for i, r in enumerate(RULES, 1):
                x = stats[r][side]
                f.write(f"{i},{' '.join(r)},{name},{x['n']},{x['TP']},{x['SL']},{x['END']},"
                        f"{x['TP'] / x['n'] * 100 if x['n'] else 0:.1f},{x['usd']:.2f},"
                        f"{x['usd'] / x['n'] / TRADE_USD * 100 if x['n'] else 0:.2f}\n")
    say(f"Saved: grid16_result_{DAYS}d_step{STEP * 100:g}_sl{SL * 100:g}_tp{TP * 100:g}.txt and .csv")


if __name__ == "__main__":
    main()
