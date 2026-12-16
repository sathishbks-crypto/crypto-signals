#!/usr/bin/env python3
"""
BITCOIN FOOTPRINT - ALL SETUPS, 2 YEARS, 10x  (new test, separate from the old one)

    python3 footprint12_backtest.py              (last 730 days = 2 years)
    python3 footprint12_backtest.py days=365     (1 year)
    python3 footprint12_backtest.py random       (S11 Big trade vs random trades - uses saved data, fast)
    python3 footprint12_backtest.py random start=2023-10-01 end=2024-03-31   (a chosen period, e.g. bull market)
    python3 footprint12_backtest.py trend=100    (S11 only in the direction of the 100-day average trend)

Better: run it in the background (it takes about 1 hour the first time):
    nohup python3 footprint12_backtest.py > fp12.log 2>&1 &
    tail -3 fp12.log                              (see progress any time)
    cat footprint12_result_BTCUSDT.txt            (the result, when finished)

Data: Binance's free aggTrades files (every BTCUSDT futures trade with its BUY / SELL side), one day at
a time; each big file is deleted after it is processed. A small summary per day is kept in the folder
fp2_cache_BTCUSDT, so if the run stops, start it again - finished days are not downloaded again.

15-minute footprint candles ($10 price levels). 11 setups (the 12th, iceberg / order book, needs
order-book data that Binance does not give for the past, so it cannot be tested):
  S1  Delta divergence   new 20-candle high, delta negative -> SHORT | new low, delta positive -> LONG
  S2  Absorption         new low, very big selling, closes in upper part -> LONG | mirror -> SHORT
  S3  Stacked imbalance  3+ levels in a row buyers 3x sellers, close near high -> LONG | mirror -> SHORT
  S4  Trapped traders    candle at a 20-candle high with buy imbalances near its top, next candle closes
                         below them (buyers trapped) -> SHORT | mirror at the low -> LONG
  S5  Exhaustion         new high with almost no volume at the very top, closes in lower half -> SHORT
                         | mirror at the low -> LONG
  S6  Unfinished auction new high with both buyers and sellers trading at the very top, closes in upper
                         half (price likely to come back up) -> LONG | mirror at the low -> SHORT
  S7  POC position       most-traded price (POC) in the top 25% of a green candle (P shape) -> LONG
                         | POC in the bottom 25% of a red candle (b shape) -> SHORT
  S8  Naked POC          price comes back to an old POC that was never touched (4+ candles, max 7 days
                         old): from above -> LONG (support) | from below -> SHORT (resistance)
  S9  CVD divergence     new 20-candle high but cumulative delta below its 20-candle high -> SHORT
                         | new low but cumulative delta above its low -> LONG
  S10 Delta flip         very negative delta candle, then very positive delta green candle -> LONG
                         | mirror -> SHORT
  S11 Big trade          one single trade 5x bigger than normal, buyer side -> LONG | seller -> SHORT

Money: wallet $1000, $10 per trade, 10x leverage ($100 position). Two exit methods:
  A: SL = -100% of the $10 (price 10% against) | TP +100% (1:1, price 10%) or +200% (1:2, price 20%)
  B: SL = price 2.5% against (-25% = -$2.50)  | TP price 2.5% (1:1, +$2.50) or 5% (1:2, +$5)
Entry at the next candle's open. No time limit. LONG and SHORT tested separately, each with its own
$1000 wallet: a new trade only if there is free money (open trades x $10 <= wallet).
Fees 0.05% per side. If SL and TP are inside the same 15 minutes, SL is counted.
"""
import heapq, io, json, os, sys, time, zipfile, urllib.request, urllib.error, urllib.parse
from array import array
from datetime import datetime, timedelta, timezone

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
SYM = ARGS.get("sym", "BTCUSDT").upper()
DAYS = int(ARGS.get("days", 730))
BIN = 10.0
CACHE = f"fp2_cache_{SYM}"
URL = "https://data.binance.vision/data/futures/um/daily/aggTrades/{s}/{s}-aggTrades-{d}.zip"
M15 = 900_000
LOOK = 20
IMB, IMB_MIN, STACK = 3.0, 0.5, 3
ABS_K = 1.5
WALLET, MARGIN, LEV, FEE = 1000.0, 10.0, 10, 0.0005
EXITS = (("A 1:1", 0.10, 0.10), ("A 1:2", 0.10, 0.20),        # A: SL -100% of the $10 (price 10%)
         ("B 1:1", 0.025, 0.025), ("B 1:2", 0.025, 0.05))    # B: SL at price 2.5% (-25%)
IST = timezone(timedelta(hours=5, minutes=30))
SETUPS = ["S1 Delta divergence", "S2 Absorption", "S3 Stacked imbalance", "S4 Trapped traders",
          "S5 Exhaustion", "S6 Unfinished auction", "S7 POC position", "S8 Naked POC",
          "S9 CVD divergence", "S10 Delta flip", "S11 Big trade"]
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def download(url, path):
    for a in range(4):
        try:
            with urllib.request.urlopen(url, timeout=180) as r, open(path, "wb") as f:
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


def features(c):
    """c = [t,o,h,l,c,buy,sell,bins,bigb,bigs] -> one compact row"""
    t, o, h, l, cl, buy, sell, bins, bigb, bigs = c
    if not bins:
        return None
    lo, hi = min(bins), max(bins)
    best_b = best_s = run_b = run_s = 0
    bi_lo = si_hi = 0.0
    rng = h - l
    top_zone, bot_zone = l + 0.7 * rng, l + 0.3 * rng
    poc_bin, poc_v, tot = lo, -1.0, 0.0
    for p in range(lo, hi + 1):
        b, s = bins.get(p, (0.0, 0.0))
        v = b + s
        tot += v
        if v > poc_v:
            poc_v, poc_bin = v, p
        below = bins.get(p - 1, (0.0, 0.0))[1]
        above = bins.get(p + 1, (0.0, 0.0))[0]
        is_b = b >= IMB_MIN and b >= IMB * max(below, 1e-9)
        is_s = s >= IMB_MIN and s >= IMB * max(above, 1e-9)
        run_b = run_b + 1 if is_b else 0
        run_s = run_s + 1 if is_s else 0
        best_b, best_s = max(best_b, run_b), max(best_s, run_s)
        price = p * BIN
        if is_b and price >= top_zone and (bi_lo == 0 or price < bi_lo):
            bi_lo = price
        if is_s and price <= bot_zone and price + BIN > si_hi:
            si_hi = price + BIN
    avgbin = tot / (hi - lo + 1)
    tb, ts = bins.get(hi, (0.0, 0.0))
    bb, bs = bins.get(lo, (0.0, 0.0))
    r = lambda x: round(x, 3)
    return [t, o, h, l, cl, r(buy), r(sell), best_b, best_s, (poc_bin + 0.5) * BIN, r(avgbin),
            r(tb), r(ts), r(bb), r(bs), bi_lo, si_hi, r(bigb), r(bigs)]


def process_day(day):
    path = os.path.join(CACHE, f"{day}.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    tmp = os.path.join(CACHE, f"{day}.zip")
    if not download(URL.format(s=SYM, d=day), tmp):
        return None
    rows, cur = [], None
    with zipfile.ZipFile(tmp) as z:
        with z.open(z.namelist()[0]) as raw:
            for line in io.TextIOWrapper(raw):
                p = line.split(",")
                if not p[0][:1].isdigit():
                    continue
                price, qty, t = float(p[1]), float(p[2]), int(p[5])
                if t > 10 ** 14:
                    t //= 1000
                sell = p[6].strip().lower() == "true"
                k = t - t % M15
                if cur is None or k != cur[0]:
                    if cur:
                        f = features(cur)
                        if f:
                            rows.append(f)
                    cur = [k, price, price, price, price, 0.0, 0.0, {}, 0.0, 0.0]
                else:
                    if price > cur[2]:
                        cur[2] = price
                    if price < cur[3]:
                        cur[3] = price
                    cur[4] = price
                bi = int(price // BIN)
                b, s = cur[7].get(bi, (0.0, 0.0))
                if sell:
                    cur[6] += qty
                    cur[7][bi] = (b, s + qty)
                    if qty > cur[9]:
                        cur[9] = qty
                else:
                    cur[5] += qty
                    cur[7][bi] = (b + qty, s)
                    if qty > cur[8]:
                        cur[8] = qty
    if cur:
        f = features(cur)
        if f:
            rows.append(f)
    with open(path, "w") as f:
        json.dump(rows, f)
    os.remove(tmp)
    return rows


def signals(C):
    """list of (candle index to enter at its open, setup, side)"""
    sig = []
    n = len(C)
    cvd, run = [], 0.0
    for r in C:
        run += r[5] - r[6]
        cvd.append(run)
    naked = []
    for i in range(LOOK + 1, n - 1):
        t, o, h, l, c, buy, sell, sb, ss, poc, avgbin, tb, ts, bb, bs, bi_lo, si_hi, bigb, bigs = C[i]
        prev = C[i - LOOK:i]
        hh = max(x[2] for x in prev)
        ll = min(x[3] for x in prev)
        avgd = sum(abs(x[5] - x[6]) for x in prev) / LOOK
        d = buy - sell
        rng = h - l
        mid = (h + l) / 2
        pos = (c - l) / rng if rng > 0 else 0.5
        e = i + 1
        add = lambda name, side: sig.append((e, name, side))
        newhi, newlo = h >= hh, l <= ll
        # S1
        if newhi and c > o and d < 0:
            add("S1 Delta divergence", -1)
        if newlo and c < o and d > 0:
            add("S1 Delta divergence", 1)
        # S2
        if newlo and d <= -ABS_K * avgd and pos >= 0.6:
            add("S2 Absorption", 1)
        if newhi and d >= ABS_K * avgd and pos <= 0.4:
            add("S2 Absorption", -1)
        # S3
        if sb >= STACK and c > o and pos >= 0.7:
            add("S3 Stacked imbalance", 1)
        if ss >= STACK and c < o and pos <= 0.3:
            add("S3 Stacked imbalance", -1)
        # S4 (previous candle at an extreme with imbalances near its end, this candle closes through them)
        p1 = C[i - 1]
        prev2 = C[i - 1 - LOOK:i - 1]
        if p1[15] and p1[2] >= max(x[2] for x in prev2) and c < p1[15]:
            add("S4 Trapped traders", -1)
        if p1[16] and p1[3] <= min(x[3] for x in prev2) and c > p1[16]:
            add("S4 Trapped traders", 1)
        # S5
        if newhi and (tb + ts) <= 0.2 * avgbin and c <= mid:
            add("S5 Exhaustion", -1)
        if newlo and (bb + bs) <= 0.2 * avgbin and c >= mid:
            add("S5 Exhaustion", 1)
        # S6
        if newhi and min(tb, ts) >= 0.3 * avgbin and c >= mid:
            add("S6 Unfinished auction", 1)
        if newlo and min(bb, bs) >= 0.3 * avgbin and c <= mid:
            add("S6 Unfinished auction", -1)
        # S7
        if rng > 0 and poc >= l + 0.75 * rng and c >= mid and c > o:
            add("S7 POC position", 1)
        if rng > 0 and poc <= l + 0.25 * rng and c <= mid and c < o:
            add("S7 POC position", -1)
        # S8
        fired, keep = False, []
        for p, k in naked:
            if i - k > 672:
                continue
            if l <= p <= h:
                if i - k >= 4 and not fired:
                    add("S8 Naked POC", 1 if C[i - 1][4] > p else -1)
                    fired = True
                continue
            keep.append((p, k))
        naked = keep
        naked.append((poc, i))
        # S9
        if newhi and cvd[i] < max(cvd[i - LOOK:i]):
            add("S9 CVD divergence", -1)
        if newlo and cvd[i] > min(cvd[i - LOOK:i]):
            add("S9 CVD divergence", 1)
        # S10
        dp = p1[5] - p1[6]
        if dp <= -ABS_K * avgd and d >= ABS_K * avgd and c > o:
            add("S10 Delta flip", 1)
        if dp >= ABS_K * avgd and d <= -ABS_K * avgd and c < o:
            add("S10 Delta flip", -1)
        # S11
        ref = sum(max(x[17], x[18]) for x in C[max(0, i - 96):i]) / min(96, i)
        if ref > 0 and bigb >= 5 * ref and bigb > bigs:
            add("S11 Big trade", 1)
        if ref > 0 and bigs >= 5 * ref and bigs > bigb:
            add("S11 Big trade", -1)
    return sig


class Table:
    """fast 'first candle at or after i where high >= x' / 'low <= x' (sparse table)"""
    def __init__(self, H, L):
        self.n = len(H)
        self.mx, self.mn = [array("d", H)], [array("d", L)]
        k = 1
        while (1 << k) <= self.n:
            a, b = self.mx[-1], self.mn[-1]
            half = 1 << (k - 1)
            m = self.n - (1 << k) + 1
            self.mx.append(array("d", (max(a[j], a[j + half]) for j in range(m))))
            self.mn.append(array("d", (min(b[j], b[j + half]) for j in range(m))))
            k += 1

    def first_high(self, i, x):
        for k in range(len(self.mx) - 1, -1, -1):
            if i + (1 << k) <= self.n and self.mx[k][i] < x:
                i += 1 << k
        return i if i < self.n else None

    def first_low(self, i, x):
        for k in range(len(self.mn) - 1, -1, -1):
            if i + (1 << k) <= self.n and self.mn[k][i] > x:
                i += 1 << k
        return i if i < self.n else None


def run(C, T, sig, setup, side, sl, tp):
    pos = MARGIN * LEV
    cash, open_h = WALLET, []
    res = {"signals": 0, "skipped": 0, "TP": 0, "SL": 0, "OPEN": 0, "win": 0, "net": 0.0}
    last = C[-1][4]
    for e_i, name, sd in sig:
        if name != setup or sd != side:
            continue
        res["signals"] += 1
        while open_h and open_h[0][0] <= e_i:
            _, usd = heapq.heappop(open_h)
            cash += usd
        if cash - MARGIN * len(open_h) < MARGIN:
            res["skipped"] += 1
            continue
        e = C[e_i][1]
        if side == 1:
            js, jt = T.first_low(e_i, e * (1 - sl)), T.first_high(e_i, e * (1 + tp))
        else:
            js, jt = T.first_high(e_i, e * (1 + sl)), T.first_low(e_i, e * (1 - tp))
        if js is not None and (jt is None or js <= jt):
            why, x, done = "SL", e * (1 - side * sl), js
        elif jt is not None:
            why, x, done = "TP", e * (1 + side * tp), jt
        else:
            why, x, done = "OPEN", last, len(C)
        usd = max(-MARGIN, pos * side * (x - e) / e) - pos * FEE * (1 + x / e)
        res[why] += 1
        res["win"] += usd > 0
        res["net"] += usd
        heapq.heappush(open_h, (done + 1, usd))
    return res


def random_check(C, T, sig, first, last):
    """S11 Big trade vs RANDOM trades: same number of trades, same side, same exits, 30 random tries"""
    import random
    setup, tries = "S11 Big trade", 30
    say("")
    say(f"{SYM} - S11 BIG TRADE vs RANDOM | {first:%d-%m-%Y} -> {last:%d-%m-%Y} | {SYM[:-4]} {C[0][1]:,.0f} -> {C[-1][4]:,.0f}")
    say("Random = the same number of trades as S11, at random times (no footprint), same side, same exits,")
    say(f"same wallet rules. Done {tries} times. If S11 is really useful, it must beat almost all random tries.")
    say("")
    say(f"{'Side':<6}{'Exit':<7}{'S11 wallet $':>13}{'Random avg $':>14}{'Random worst':>13}{'Random best':>12}"
        f"{'Random beat S11':>17}")
    for side, sname in ((1, "LONG"), (-1, "SHORT")):
        n = sum(1 for s in sig if s[1] == setup and s[2] == side)
        for rname, sl, tp in EXITS:
            s11 = WALLET + run(C, T, sig, setup, side, sl, tp)["net"]
            vals = []
            for k in range(tries):
                rnd = random.Random(1000 * k + side + 7)
                idx = sorted(rnd.sample(range(LOOK + 2, len(C)), n))
                rs = [(i, "R", side) for i in idx]
                vals.append(WALLET + run(C, T, rs, "R", side, sl, tp)["net"])
            beat = sum(1 for v in vals if v >= s11)
            say(f"{sname:<6}{rname:<7}{s11:>13,.0f}{sum(vals) / tries:>14,.0f}{min(vals):>13,.0f}{max(vals):>12,.0f}"
                f"{str(beat) + ' of ' + str(tries):>17}")
        say("")
    say("Random beat S11 = how many of the random tries did as well as or better than S11.")
    say("0-1 of 30 -> S11 is probably really better. 10+ of 30 -> S11 is no better than luck / market direction.")
    with open(f"footprint12_random_{SYM}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: footprint12_random_{SYM}.txt")


def daily_trend(C, n):
    """{UTC day start ms: +1 if yesterday's close > its n-day average, -1 if below} (Binance daily candles)"""
    start = C[0][0] - (n + 5) * 86_400_000
    url = ("https://fapi.binance.com/fapi/v1/klines?" +
           urllib.parse.urlencode({"symbol": SYM, "interval": "1d", "startTime": start,
                                   "endTime": C[-1][0] + 86_400_000, "limit": 1500}))
    with urllib.request.urlopen(url, timeout=60) as r:
        k = json.loads(r.read())
    t = [int(x[0]) for x in k]
    c = [float(x[4]) for x in k]
    out = {}
    for i in range(n + 1, len(k)):
        avg = sum(c[i - 1 - n:i - 1]) / n
        out[t[i]] = 1 if c[i - 1] > avg else -1
    return out


def trend_check(C, T, sig, first, last, n):
    """S11 Big trade with a trend filter: SHORT only when the price is below its n-day average,
    LONG only when above. Compared with S11 without the filter and with random trades (same filter)."""
    import random
    setup, tries = "S11 Big trade", 30
    try:
        tr = daily_trend(C, n)
    except Exception as e:
        print(f"Could not download Binance daily candles: {e}")
        return
    day = lambda i: C[i][0] - C[i][0] % 86_400_000
    ok = lambda i, side: tr.get(day(i)) == side
    sigf = [s for s in sig if s[1] != setup or ok(s[0], s[2])]
    down = sum(1 for d in {day(i) for i in range(len(C))} if tr.get(d) == -1)
    alld = len({day(i) for i in range(len(C))})
    say("")
    say(f"{SYM} - S11 BIG TRADE + {n}-DAY TREND FILTER | {first:%d-%m-%Y} -> {last:%d-%m-%Y} | "
        f"{SYM[:-4]} {C[0][1]:,.0f} -> {C[-1][4]:,.0f}")
    say(f"Filter: SHORT only when yesterday's close is BELOW its {n}-day average, LONG only when ABOVE.")
    say(f"Days below the average: {down} of {alld}. Random = same number of trades, random times, same filter, "
        f"{tries} tries.")
    say("")
    say(f"{'Side':<6}{'Exit':<7}{'S11 no filter $':>16}{'S11+trend $':>13}{'Trades':>8}{'Random+trend avg':>18}"
        f"{'Random beat':>13}")
    for side, sname in ((1, "LONG"), (-1, "SHORT")):
        n_sig = sum(1 for s in sigf if s[1] == setup and s[2] == side)
        pool = [i for i in range(LOOK + 2, len(C)) if ok(i, side)]
        for rname, sl, tp in EXITS:
            plain = WALLET + run(C, T, sig, setup, side, sl, tp)["net"]
            r = run(C, T, sigf, setup, side, sl, tp)
            filt = WALLET + r["net"]
            vals = []
            if n_sig and len(pool) >= n_sig:
                for k in range(tries):
                    rnd = random.Random(1000 * k + side + 7)
                    idx = sorted(rnd.sample(pool, n_sig))
                    vals.append(WALLET + run(C, T, [(i, "R", side) for i in idx], "R", side, sl, tp)["net"])
            avg = sum(vals) / len(vals) if vals else WALLET
            beat = f"{sum(1 for v in vals if v >= filt)} of {len(vals)}" if vals else "-"
            say(f"{sname:<6}{rname:<7}{plain:>16,.0f}{filt:>13,.0f}{r['TP'] + r['SL'] + r['OPEN']:>8}{avg:>18,.0f}"
                f"{beat:>13}")
        say("")
    say("S11 no filter = old result. S11+trend = only trades in the direction of the trend.")
    say("Random beat = random tries (with the same filter) that did as well as or better than S11+trend.")
    with open(f"footprint12_trend_{SYM}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: footprint12_trend_{SYM}.txt")


def main():
    os.makedirs(CACHE, exist_ok=True)
    today = datetime.now(timezone.utc).date()
    days = [(today - timedelta(days=k)).isoformat() for k in range(DAYS, 0, -1)]
    if "start" in ARGS:                                         # a chosen period, e.g. a bull market
        d0 = datetime.strptime(ARGS["start"], "%Y-%m-%d").date()
        d1 = datetime.strptime(ARGS.get("end", today.isoformat()), "%Y-%m-%d").date()
        days = [(d0 + timedelta(days=k)).isoformat() for k in range((d1 - d0).days + 1)]
    C = []
    for n, d in enumerate(days, 1):
        t0 = time.time()
        r = process_day(d)
        if r is None:
            print(f"  {n}/{len(days)} {d}: no file (skipped)", flush=True)
            continue
        C += r
        print(f"  {n}/{len(days)} {d}: ok ({time.time() - t0:.0f}s)", flush=True)
    if len(C) < 500:
        print("Not enough data. Check that the server can reach data.binance.vision")
        return
    C.sort()
    print("Finding setups ...", flush=True)
    sig = signals(C)
    T = Table([r[2] for r in C], [r[3] for r in C])
    first = datetime.fromtimestamp(C[0][0] / 1000, IST)
    last = datetime.fromtimestamp(C[-1][0] / 1000, IST)
    if "trend" in ARGS:
        return trend_check(C, T, sig, first, last, int(ARGS["trend"]))
    if "random" in sys.argv[1:]:
        return random_check(C, T, sig, first, last)
    say("")
    say(f"{SYM} FOOTPRINT - 11 SETUPS | {first:%d-%m-%Y} -> {last:%d-%m-%Y} | {SYM[:-4]} {C[0][1]:,.0f} -> {C[-1][4]:,.0f} | "
        f"{len(C)} x 15m candles")
    say("Wallet $1000 | $10 per trade | 10x | LONG and SHORT separate | fees included")
    say("A: SL price 10% (-100%, -$10)  TP 10% (1:1) / 20% (1:2)   |   "
        "B: SL price 2.5% (-25%, -$2.50)  TP 2.5% (1:1) / 5% (1:2)")
    say("")
    say(f"{'Setup':<23}{'Side':<6}{'Exit':<7}{'Signals':>8}{'Trades':>7}{'Skip':>6}{'TP':>6}{'SL':>6}{'Open':>5}"
        f"{'Win%':>6}{'Net $':>10}{'Wallet $':>10}")
    for setup in SETUPS:
        for side, sname in ((1, "LONG"), (-1, "SHORT")):
            for rname, sl, tp in EXITS:
                r = run(C, T, sig, setup, side, sl, tp)
                tr = r["TP"] + r["SL"] + r["OPEN"]
                say(f"{setup:<23}{sname:<6}{rname:<7}{r['signals']:>8}{tr:>7}{r['skipped']:>6}{r['TP']:>6}"
                    f"{r['SL']:>6}{r['OPEN']:>5}{(r['win'] / tr * 100 if tr else 0):>5.0f}%{r['net']:>+10.1f}"
                    f"{WALLET + r['net']:>10.0f}")
        say("")
    say("Signals = times the setup appeared. Trades = taken. Skip = not taken (no free money in the wallet).")
    say("TP = target hit, SL = stop-loss hit, Open = still open at the end (valued at the last price).")
    say("S12 Iceberg / order book: not testable - Binance gives no past order-book data.")
    with open(f"footprint12_result_{SYM}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: footprint12_result_{SYM}.txt")


if __name__ == "__main__":
    main()
