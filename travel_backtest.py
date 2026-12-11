#!/usr/bin/env python3
"""
TRAVEL 5% TEST - BTC, total distance moved from the 5:30 AM IST price

    python3 travel_backtest.py              (BTC, last 365 days, travel 5%, SL 0.5%, TP 1%)
    python3 travel_backtest.py travel=5 sl=0.5 tp=1 days=365
    python3 travel_backtest.py stats        (no trades: how far BTC moved every day, 5:30 -> 5:30)
    python3 travel_backtest.py daylist      (same, every single date in a month x day grid)

RULES (user's)
 - Every day at 5:30 AM IST (= 00:00 UTC) the first candle's open = P0.
 - Levels are frozen right away every 0.5% of P0 (P0 = 1000 -> 990, 995, 1000, 1005, 1010 ...).
 - Every time price reaches the next level (up OR down) it counts as 0.5% of distance moved.
   Up and down are ADDED together: up 2% then down 3% = 5% moved.
   (moves smaller than 0.5% are not counted - they don't reach the next level)
 - When the total distance reaches 5% (= 10 level touches) -> trade at that price, $100, 5x.
   LONG and SHORT are tested separately.
 - LONG: SL 0.5% below, TP 1% above.  SHORT: SL 0.5% above, TP 1% below. (price change %)
 - Not hit by next 5:30 AM IST -> closed there (DayEnd). One trade per day.
   If 5% distance is not reached in the day -> no trade that day.
 - Fees 0.05% per side included. 1-minute candles (green: low first, red: high first).
"""
import json, os, sys, time, urllib.request, urllib.parse, urllib.error
from array import array
from datetime import datetime, timezone

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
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
TRAVEL = float(ARGS.get("travel", 5)) / 100  # total distance moved before the trade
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
    """count level touches (up or down) from the 5:30 AM open until TRAVEL is reached.
    returns (entry price, next candle index, ups, downs) or None"""
    p0 = a[5 * i0 + 1]
    step = p0 * STEP
    need = round(TRAVEL / STEP)
    k, ups, downs = 0, 0, 0
    prev = p0
    for j in range(i0, i1):
        o, h, l, c = a[5 * j + 1], a[5 * j + 2], a[5 * j + 3], a[5 * j + 4]
        for px in path(o, h, l, c):
            if px > prev:
                while px >= p0 + (k + 1) * step - 1e-12 and ups + downs < need:
                    k += 1
                    ups += 1
            elif px < prev:
                while px <= p0 + (k - 1) * step + 1e-12 and ups + downs < need:
                    k -= 1
                    downs += 1
            prev = px
            if ups + downs >= need:
                return p0 + k * step, j + 1, ups, downs
    return None


def day_travel(a, i0, i1):
    """whole day: number of level touches up and down, and the day's high / low"""
    p0 = a[5 * i0 + 1]
    step = p0 * STEP
    k, ups, downs = 0, 0, 0
    prev = p0
    hi, lo = p0, p0
    for j in range(i0, i1):
        o, h, l, c = a[5 * j + 1], a[5 * j + 2], a[5 * j + 3], a[5 * j + 4]
        hi, lo = max(hi, h), min(lo, l)
        for px in path(o, h, l, c):
            if px > prev:
                while px >= p0 + (k + 1) * step - 1e-12:
                    k += 1
                    ups += 1
            elif px < prev:
                while px <= p0 + (k - 1) * step + 1e-12:
                    k -= 1
                    downs += 1
            prev = px
    close = a[5 * (i1 - 1) + 4]
    return ups, downs, (hi - lo) / p0 * 100, (close - p0) / p0 * 100


def stats():
    end = int(time.time() * 1000)
    end -= end % DAY
    start = end - DAYS * DAY
    print("Loading BTC 1-minute candles ...", flush=True)
    a = candles("BTCUSDT", start, end)
    cnt = len(a) // 5
    idx = {int(a[5 * j]): j for j in range(cnt) if int(a[5 * j]) % DAY == 0}
    rows = []
    for d in range(start, end, DAY):
        i0 = idx.get(d)
        if i0 is None:
            continue
        i1 = i0
        while i1 < cnt and a[5 * i1] < d + DAY:
            i1 += 1
        ups, downs, rng, net = day_travel(a, i0, i1)
        rows.append((d, (ups + downs) * STEP * 100, ups * STEP * 100, downs * STEP * 100, rng, net))
    if "daylist" in sys.argv[1:]:
        return daylist(rows, start, end)
    tr = sorted(r[1] for r in rows)
    n = len(tr)
    say("")
    say(f"BTC - HOW FAR PRICE MOVED EACH DAY (5:30 AM -> next 5:30 AM IST) | "
        f"{datetime.fromtimestamp(start / 1000, timezone.utc):%Y-%m-%d} -> "
        f"{datetime.fromtimestamp(end / 1000, timezone.utc):%Y-%m-%d} | {n} days")
    say(f"Distance = all moves up + all moves down added together, counted in {STEP * 100:g}% steps")
    say("")
    say(f"Average per day:  {sum(tr) / n:.1f}%")
    say(f"Middle day:       {tr[n // 2]:.1f}%   (half the days moved less than this)")
    say(f"Smallest day:     {tr[0]:.1f}%")
    say(f"Biggest day:      {tr[-1]:.1f}%")
    say(f"Average day range (high - low): {sum(r[4] for r in rows) / n:.1f}%")
    say("")
    say(f"{'Distance moved':<18}{'Days':>6}{'% of days':>11}")
    edges = [0, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 999]
    for lo_, hi_ in zip(edges, edges[1:]):
        c = sum(lo_ <= x < hi_ for x in tr)
        lab = f"{lo_}% - {hi_}%" if hi_ < 999 else f"{lo_}% or more"
        say(f"{lab:<18}{c:>6}{c / n * 100:>10.0f}%")
    say("")
    for t in (3, 5, 8, 10):
        c = sum(x >= t for x in tr)
        say(f"Days that moved {t}% or more: {c} of {n}  ({c / n * 100:.0f}%)")
    say("")
    say(f"{'Month':<9}{'Avg moved':>10}{'Biggest':>9}")
    months = {}
    for r in rows:
        months.setdefault(datetime.fromtimestamp(r[0] / 1000, timezone.utc).strftime("%Y-%m"), []).append(r[1])
    for m, v in sorted(months.items()):
        say(f"{m:<9}{sum(v) / len(v):>9.1f}%{max(v):>8.1f}%")
    say("")
    say("5 biggest days:")
    for r in sorted(rows, key=lambda r: -r[1])[:5]:
        say(f"  {datetime.fromtimestamp(r[0] / 1000, timezone.utc):%Y-%m-%d}  moved {r[1]:.1f}%  "
            f"(up {r[2]:.1f}% + down {r[3]:.1f}%)  day end {r[5]:+.1f}%")
    with open(f"travel_stats_{DAYS}d.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: travel_stats_{DAYS}d.txt")


def daylist(rows, start, end):
    """every date: distance moved %, printed as month rows x day columns (2 blocks: 1-16, 17-31)"""
    val = {}
    for r in rows:
        dt = datetime.fromtimestamp(r[0] / 1000, timezone.utc)
        val[(dt.strftime("%Y-%m"), dt.day)] = r[1]
    months = sorted({m for m, _ in val})
    say("")
    say(f"BTC - DISTANCE MOVED EACH DATE (% up + % down, 5:30 AM -> next 5:30 AM IST), "
        f"{datetime.fromtimestamp(start / 1000, timezone.utc):%Y-%m-%d} -> "
        f"{datetime.fromtimestamp(end / 1000, timezone.utc):%Y-%m-%d}")
    for lo_, hi_ in ((1, 16), (17, 31)):
        say("")
        say(f"{'Month':<8}" + "".join(f"{d:>6}" for d in range(lo_, hi_ + 1)))
        for m in months:
            say(f"{m:<8}" + "".join(f"{val[(m, d)]:>6g}" if (m, d) in val else f"{'':>6}"
                                    for d in range(lo_, hi_ + 1)))
    with open(f"travel_daylist_{DAYS}d.csv", "w") as f:
        f.write("Date,Moved %,Up %,Down %,Day end %\n")
        for r in rows:
            f.write(f"{datetime.fromtimestamp(r[0] / 1000, timezone.utc):%Y-%m-%d},{r[1]:g},{r[2]:g},{r[3]:g},{r[5]:.2f}\n")
    say("")
    say(f"Saved: travel_daylist_{DAYS}d.csv")


def main():
    if "stats" in sys.argv[1:] or "daylist" in sys.argv[1:]:
        return stats()
    end = int(time.time() * 1000)
    end -= end % DAY
    start = end - DAYS * DAY
    s = "BTCUSDT"
    print("Loading BTC 1-minute candles ...", flush=True)
    a = candles(s, start, end)
    cnt = len(a) // 5
    idx = {int(a[5 * j]): j for j in range(cnt) if int(a[5 * j]) % DAY == 0}
    size = TRADE_USD * LEV
    res = {1: {"n": 0, "TP": 0, "SL": 0, "END": 0, "usd": 0.0}, -1: {"n": 0, "TP": 0, "SL": 0, "END": 0, "usd": 0.0}}
    days, missed, net_up, net_down = 0, 0, 0, 0
    for d in range(start, end, DAY):
        i0 = idx.get(d)
        if i0 is None:
            continue
        i1 = i0
        while i1 < cnt and a[5 * i1] < d + DAY:
            i1 += 1
        days += 1
        r = one_day(a, i0, i1)
        if not r:
            missed += 1
            continue
        entry, nxt, ups, downs = r
        if ups > downs:
            net_up += 1
        elif downs > ups:
            net_down += 1
        for side in (1, -1):
            how, px = trade(a, nxt, i1, entry, side)
            ret = side * (px - entry) / entry
            x = res[side]
            x["n"] += 1
            x[how] += 1
            x["usd"] += size * ret - size * FEE - size * (px / entry) * FEE
    say("")
    say(f"TRAVEL {TRAVEL * 100:g}% TEST | BTC | {datetime.fromtimestamp(start / 1000, timezone.utc):%Y-%m-%d} -> "
        f"{datetime.fromtimestamp(end / 1000, timezone.utc):%Y-%m-%d} ({DAYS} days) | levels every {STEP * 100:g}% | "
        f"SL {SL * 100:g}% TP {TP * 100:g}% | $100 x {LEV}x | fees incl.")
    say(f"Days checked: {days}   {TRAVEL * 100:g}% distance reached: {days - missed}   not reached: {missed}")
    say(f"When the trade started, price was above 5:30 AM price on {net_up} days, below on {net_down} days, "
        f"same on {days - missed - net_up - net_down} days")
    say("")
    say(f"{'Side':<6}{'Trades':>8}{'TP':>7}{'SL':>7}{'DayEnd':>8}{'Win%':>7}{'Profit $':>11}{'Avg %':>8}")
    for side, name in ((1, "LONG"), (-1, "SHORT")):
        x = res[side]
        win = x["TP"] / x["n"] * 100 if x["n"] else 0
        avg = x["usd"] / x["n"] / TRADE_USD * 100 if x["n"] else 0
        say(f"{name:<6}{x['n']:>8}{x['TP']:>7}{x['SL']:>7}{x['END']:>8}{win:>6.0f}%{x['usd']:>+11,.0f}{avg:>+7.1f}%")
    say("")
    say(f"TP = take-profit (+{TP * 100:g}% price), SL = stop-loss (-{SL * 100:g}% price), DayEnd = closed at next 5:30 AM.")
    say("Profit $ = total of all trades ($100 each, 5x). Avg % = average per trade on the $100.")
    name = f"travel_result_{DAYS}d_t{TRAVEL * 100:g}_sl{SL * 100:g}_tp{TP * 100:g}.txt"
    with open(name, "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: {name}")


if __name__ == "__main__":
    main()
