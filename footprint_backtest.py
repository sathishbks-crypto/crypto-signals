#!/usr/bin/env python3
"""
BITCOIN FOOTPRINT (ORDER FLOW) BACKTEST - Binance USDT-M futures, every single trade

    python3 footprint_backtest.py            (last 30 days)
    python3 footprint_backtest.py days=60    (last 60 days)

How it works
 1. Downloads Binance's free "aggTrades" files (every trade, with BUY or SELL side) for each day,
    from data.binance.vision. Each day is processed and then the big file is deleted.
    A small summary per day is kept in the folder fp_cache_BTCUSDT, so if the run stops,
    just start it again - finished days are not downloaded again.
 2. Builds 15-minute FOOTPRINT candles: for every $10 price level inside the candle, how much was
    bought (aggressive buyers) and sold (aggressive sellers). Delta = buy - sell.
 3. Tests 3 footprint setups (LONG and SHORT):
    S1 DELTA DIVERGENCE : candle makes a new 20-candle HIGH but delta is NEGATIVE (buyers weak) -> SHORT
                          candle makes a new 20-candle LOW  but delta is POSITIVE (sellers weak) -> LONG
    S2 ABSORPTION       : new 20-candle LOW, very big selling (delta <= -1.5 x normal) but the candle
                          closes in its upper part (sellers absorbed) -> LONG   (mirror at the high -> SHORT)
    S0 NO FOOTPRINT     : baseline for comparison - a LONG and a SHORT every hour, no footprint at all.
                          A footprint setup is only useful if it beats this.
    S3 STACKED IMBALANCE: 3+ price levels in a row where buyers are 3x sellers, candle closes near its
                          high -> LONG   (mirror for sellers -> SHORT)
 4. Every signal = a new $10 trade (margin), entry at the next candle's open.
    Stop-loss = -100% of the $10 (lose $10), take-profit = +100% (1:1) or +200% (1:2).
    Tested with 5x, 10x and 20x leverage:
        5x : SL = price 20% against,  TP = price 20% (1:1) or 40% (1:2) in favour
        10x: SL = price 10% against,  TP = price 10% (1:1) or 20% (1:2) in favour
        20x: SL = price 5% against,   TP = price 5% (1:1)  or 10% (1:2) in favour
    No time limit: a trade stays open until SL or TP. Trades still open at the end are valued
    at the last price ("Open"). Exits checked on 1-minute candles (stop counted first). Fees 0.05% per side.
"""
import bisect, io, json, os, sys, time, zipfile, urllib.request
from datetime import datetime, timedelta, timezone

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
SYM = ARGS.get("sym", "BTCUSDT").upper()
DAYS = int(ARGS.get("days", 30))
BIN = float(ARGS.get("bin", 10))
CACHE = f"fp_cache_{SYM}"
URL = "https://data.binance.vision/data/futures/um/daily/aggTrades/{s}/{s}-aggTrades-{d}.zip"
LOOK = 20
IMB, IMB_MIN, STACK = 3.0, 0.5, 3
ABS_K = 1.5
MARGIN = 10.0
EXITS = (("5x", 5, 1.0), ("5x", 5, 2.0), ("10x", 10, 1.0), ("10x", 10, 2.0),
         ("20x", 20, 1.0), ("20x", 20, 2.0))   # (name, leverage, TP as x of SL)
FEE = 0.0005
M1, M15 = 60_000, 900_000
IST = timezone(timedelta(hours=5, minutes=30))
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def download(url, path):
    for a in range(4):
        try:
            with urllib.request.urlopen(url, timeout=120) as r, open(path, "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
            return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
            time.sleep(5 * (a + 1))
        except Exception:
            time.sleep(5 * (a + 1))
    return False


def stacked(bins):
    """longest run of buy imbalances and of sell imbalances (diagonal: buy at p vs sell one level below)"""
    if not bins:
        return 0, 0
    lo, hi = min(bins), max(bins)
    best_b = best_s = run_b = run_s = 0
    for p in range(lo, hi + 1):
        b, s = bins.get(p, (0.0, 0.0))
        below = bins.get(p - 1, (0.0, 0.0))[1]
        above = bins.get(p + 1, (0.0, 0.0))[0]
        run_b = run_b + 1 if b >= IMB_MIN and b >= IMB * max(below, 1e-9) else 0
        run_s = run_s + 1 if s >= IMB_MIN and s >= IMB * max(above, 1e-9) else 0
        best_b, best_s = max(best_b, run_b), max(best_s, run_s)
    return best_b, best_s


def process_day(day):
    """returns {'m1': [[t,o,h,l,c]...], 'c15': [[t,o,h,l,c,buy,sell,stackB,stackS]...]} or None"""
    path = os.path.join(CACHE, f"{day}.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    tmp = os.path.join(CACHE, f"{day}.zip")
    if not download(URL.format(s=SYM, d=day), tmp):
        return None
    m1, c15 = [], []
    cm = c5 = None
    with zipfile.ZipFile(tmp) as z:
        with z.open(z.namelist()[0]) as raw:
            for line in io.TextIOWrapper(raw):
                p = line.split(",")
                if not p[0][:1].isdigit():
                    continue                                   # header line
                price, qty, t = float(p[1]), float(p[2]), int(p[5])
                if t > 10 ** 14:
                    t //= 1000                                 # microseconds -> ms
                sell = p[6].strip().lower() == "true"          # buyer is maker = aggressive SELL
                k1 = t - t % M1
                if cm is None or k1 != cm[0]:
                    if cm:
                        m1.append(cm)
                    cm = [k1, price, price, price, price]
                else:
                    if price > cm[2]:
                        cm[2] = price
                    if price < cm[3]:
                        cm[3] = price
                    cm[4] = price
                k15 = t - t % M15
                if c5 is None or k15 != c5[0]:
                    if c5:
                        c15.append(c5)
                    c5 = [k15, price, price, price, price, 0.0, 0.0, {}]
                else:
                    if price > c5[2]:
                        c5[2] = price
                    if price < c5[3]:
                        c5[3] = price
                    c5[4] = price
                bi = int(price // BIN)
                b, s = c5[7].get(bi, (0.0, 0.0))
                if sell:
                    c5[6] += qty
                    c5[7][bi] = (b, s + qty)
                else:
                    c5[5] += qty
                    c5[7][bi] = (b + qty, s)
    if cm:
        m1.append(cm)
    if c5:
        c15.append(c5)
    out15 = []
    for c in c15:
        sb, ss = stacked(c[7])
        out15.append([c[0], c[1], c[2], c[3], c[4], round(c[5], 3), round(c[6], 3), sb, ss])
    res = {"m1": m1, "c15": out15}
    with open(path, "w") as f:
        json.dump(res, f)
    os.remove(tmp)
    return res


def signals(c15):
    """list of (time of entry, setup, side)"""
    sig = []
    for i in range(LOOK, len(c15)):
        t, o, h, l, c, buy, sell, sb, ss = c15[i]
        prev = c15[i - LOOK:i]
        hh = max(x[2] for x in prev)
        ll = min(x[3] for x in prev)
        avg = sum(abs(x[5] - x[6]) for x in prev) / LOOK
        d = buy - sell
        rng = h - l
        pos = (c - l) / rng if rng > 0 else 0.5
        te = t + M15                                            # enter at next candle open
        if t % (4 * M15) == 0:                                  # baseline: a trade every hour, no footprint
            sig.append((te, "S0 No footprint", 1))
            sig.append((te, "S0 No footprint", -1))
        if h >= hh and c > o and d < 0:
            sig.append((te, "S1 Delta divergence", -1))
        if l <= ll and c < o and d > 0:
            sig.append((te, "S1 Delta divergence", 1))
        if l <= ll and d <= -ABS_K * avg and pos >= 0.6:
            sig.append((te, "S2 Absorption", 1))
        if h >= hh and d >= ABS_K * avg and pos <= 0.4:
            sig.append((te, "S2 Absorption", -1))
        if sb >= STACK and c > o and pos >= 0.7:
            sig.append((te, "S3 Stacked imbalance", 1))
        if ss >= STACK and c < o and pos <= 0.3:
            sig.append((te, "S3 Stacked imbalance", -1))
    return sig


def simulate(m1, idx, c15, sig, setup, lev, tpx):
    """every signal is its own $10 trade; SL -100%, TP +100% x tpx of the margin"""
    pos = MARGIN * lev
    sl, tp = 1.0 / lev, tpx / lev
    i15 = {r[0]: k for k, r in enumerate(c15)}
    mt = [r[0] for r in m1]
    tr = []
    for te, name, side in sig:
        if name != setup or te not in idx or te not in i15:
            continue
        e = m1[idx[te]][1]
        stop, targ = e * (1 - side * sl), e * (1 + side * tp)
        res = None
        for k in range(i15[te], len(c15)):             # quick check on 15m candles ...
            h, l = c15[k][2], c15[k][3]
            if not (l <= stop or h >= targ) if side == 1 else not (h >= stop or l <= targ):
                continue
            for j in range(bisect.bisect_left(mt, c15[k][0]), len(m1)):   # ... then exact minute
                t, o, hh, ll, c = m1[j]
                if t >= c15[k][0] + M15:
                    break
                if (ll <= stop) if side == 1 else (hh >= stop):
                    res = (t, stop, "SL")
                    break
                if (hh >= targ) if side == 1 else (ll <= targ):
                    res = (t, targ, "TP")
                    break
            if res:
                break
        if res is None:
            res = (m1[-1][0], m1[-1][4], "OPEN")
        tx, x, why = res
        usd = max(-MARGIN, pos * side * (x - e) / e) - pos * FEE * (1 + x / e)
        tr.append((te, side, e, x, why, usd))
    return tr


def main():
    os.makedirs(CACHE, exist_ok=True)
    today = datetime.now(timezone.utc).date()
    days = [(today - timedelta(days=k)).isoformat() for k in range(DAYS, 0, -1)]
    m1, c15 = [], []
    for n, d in enumerate(days, 1):
        t0 = time.time()
        r = process_day(d)
        if r is None:
            print(f"  {n}/{len(days)} {d}: no file (skipped)", flush=True)
            continue
        m1 += r["m1"]
        c15 += r["c15"]
        print(f"  {n}/{len(days)} {d}: ok ({time.time() - t0:.0f}s)", flush=True)
    if not c15:
        print("No data downloaded. Check that the server can reach data.binance.vision")
        return
    m1.sort()
    c15.sort()
    idx = {r[0]: i for i, r in enumerate(m1)}
    sig = signals(c15)
    first = datetime.fromtimestamp(c15[0][0] / 1000, IST)
    last = datetime.fromtimestamp(c15[-1][0] / 1000, IST)
    say("")
    say(f"{SYM} FOOTPRINT BACKTEST | {first:%d-%m-%Y} -> {last:%d-%m-%Y} | {len(c15)} x 15m footprint candles | "
        f"$10 per trade | SL -100% ($10) | TP +100% (1:1) or +200% (1:2) | 5x, 10x, 20x | fees included")
    say("")
    say(f"{'Setup':<22}{'Side':<6}{'Lev':>4}{'Ratio':>6}{'Trades':>7}{'TP':>5}{'SL':>5}{'Open':>5}{'Win%':>6}"
        f"{'Net $':>9}{'Per trade':>10}")
    allrows = []
    for setup in ("S0 No footprint", "S1 Delta divergence", "S2 Absorption", "S3 Stacked imbalance"):
        for ename, lev, tpx in EXITS:
            tr = simulate(m1, idx, c15, sig, setup, lev, tpx)
            ratio = f"1:{tpx:.0f}"
            allrows += [(setup, f"{ename} {ratio}") + t for t in tr]
            for sname, sd in (("LONG", 1), ("SHORT", -1), ("BOTH", 0)):
                t = [x for x in tr if sd == 0 or x[1] == sd]
                n = len(t)
                w = sum(1 for x in t if x[5] > 0)
                net = sum(x[5] for x in t)
                say(f"{setup:<22}{sname:<6}{ename:>4}{ratio:>6}{n:>7}{sum(x[4] == 'TP' for x in t):>5}"
                    f"{sum(x[4] == 'SL' for x in t):>5}{sum(x[4] == 'OPEN' for x in t):>5}"
                    f"{(w / n * 100 if n else 0):>5.0f}%{net:>+9.2f}{(net / n if n else 0):>+10.2f}")
            say("")
    say("TP = target hit, SL = stop-loss hit (-$10), Open = still open at the end (valued at the last price).")
    say("Win% counts every trade in profit, open ones included. Net $ = after fees.")
    with open(f"footprint_trades_{SYM}.csv", "w") as f:
        f.write("setup,exit,entry_time_ist,side,entry,exit_price,result,usd\n")
        for s, en, te, side, e, x, why, usd in allrows:
            f.write(f"{s},{en},{datetime.fromtimestamp(te / 1000, IST):%d-%m-%Y %H:%M},"
                    f"{'LONG' if side == 1 else 'SHORT'},{e},{x},{why},{usd:.2f}\n")
    with open(f"footprint_result_{SYM}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: footprint_result_{SYM}.txt and footprint_trades_{SYM}.csv (every trade)")


if __name__ == "__main__":
    main()
