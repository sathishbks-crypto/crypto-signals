#!/usr/bin/env python3
"""
CYCLE TEST - BTC, trade closes when price has travelled 5% (up + down added), then wait 1%

    python3 cycle_backtest.py                    (11-12-2025 5:30 AM IST -> 12-12-2026 5:30 AM IST)
    python3 cycle_backtest.py travel=5 wait=1    (change the numbers)
    python3 cycle_backtest.py sweep              (travel 5%, 10%, 15% ... 100% in one table)
    python3 cycle_backtest.py sweep alt          (same, but sides take turns:
                                                  Rule A = LONG, SHORT, LONG ...  Rule B = SHORT, LONG, SHORT ...)
    python3 cycle_backtest.py analyze            (study the trades saved by the 5% run: by hour, weekday,
                                                  month, every date, best / worst trades)
    python3 cycle_backtest.py sweep pat=LLSS     (any order: Rule A = LONG, LONG, SHORT, SHORT, repeat;
                                                  Rule B = the opposite: SHORT, SHORT, LONG, LONG, repeat)

RULES (user's)
 Rule 1 (LONG):
  - 11-12-2025 5:30 AM IST: open a LONG trade on BTC at the candle's open price.
  - From the trade's open price, EVERY movement is added up, however small (no minimum),
    as % of the trade's open price. Up and down are ADDED: up 2% + down 3% = 5% travelled.
  - When travel reaches 5% -> close the trade at that price (profit or loss decided there).
  - Then wait: from the close price, count movement again. When price has travelled 1% more
    (up, down or mixed) -> open the next LONG at that price.
  - Repeat until 12-12-2026 5:30 AM IST. A trade still open then is closed at that time's price.
 Rule 2 (SHORT): exactly the same, but every trade is a SHORT.
 No separate stop-loss / take-profit. $100 per trade, 5x (trade size $500), fees 0.05% per side.
 1-minute candles (green candle: low first then high, red candle: high first then low).
"""
import json, os, sys, time, urllib.request, urllib.parse, urllib.error
from array import array
from datetime import datetime, timezone

ARGS = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
TRAVEL = float(ARGS.get("travel", 5)) / 100
WAIT = float(ARGS.get("wait", 1)) / 100
LEV = 5
TRADE_USD = 100.0
FEE = 0.0005
M1 = 60_000
BASE = "https://fapi.binance.com"
CACHE = "grid_data"
START = int(datetime(2025, 12, 11, tzinfo=timezone.utc).timestamp() * 1000)   # 5:30 AM IST
END = int(datetime(2026, 12, 12, tzinfo=timezone.utc).timestamp() * 1000)     # 5:30 AM IST
OUT = []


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
        if (len(a) // 5) % 50000 < 1000:
            print(f"  downloaded up to {datetime.fromtimestamp(t / 1000, timezone.utc):%Y-%m-%d}", flush=True)
    with open(p + ".tmp", "wb") as f:
        a.tofile(f)
    os.replace(p + ".tmp", p)
    return a


def path(o, h, l, c):
    return (o, l, h, c) if c >= o else (o, h, l, c)


def run(a, side):
    """walk every price point and add up EVERY movement (no minimum size).
    returns list of trades (t_in, t_out, entry, exit, up %, down %, open_at_end)"""
    cnt = len(a) // 5
    trades = []
    state = "IN"                                   # IN = trade open, WAIT = waiting for 1% travel
    ref = a[1]                                     # first candle open = first entry
    up = down = 0.0                                # distance moved up / down (in price units)
    entry, t_in = ref, a[0]
    prev = ref
    for j in range(cnt):
        t = a[5 * j]
        for px in path(a[5 * j + 1], a[5 * j + 2], a[5 * j + 3], a[5 * j + 4]):
            while px != prev:
                need = (TRAVEL if state == "IN" else WAIT) * ref - (up + down)
                move = px - prev
                if abs(move) < need:                      # target not reached on this piece
                    if move > 0:
                        up += move
                    else:
                        down -= move
                    prev = px
                    break
                level = prev + (need if move > 0 else -need)   # exact price where target is reached
                if move > 0:
                    up += need
                else:
                    down += need
                if state == "IN":                          # 5% travelled -> close trade
                    trades.append((t_in, t, entry, level, up / ref * 100, down / ref * 100, False))
                    state = "WAIT"
                else:                                      # 1% travelled -> open next trade
                    entry, t_in = level, t
                    state = "IN"
                ref, up, down, prev = level, 0.0, 0.0, level
    if state == "IN":
        last = a[5 * (cnt - 1) + 4]
        trades.append((t_in, END, entry, last, up / ref * 100, down / ref * 100, True))
    return trades


def report(trades, side, name):
    size = TRADE_USD * LEV
    rows = []
    for t_in, t_out, e, x, ups, downs, still in trades:
        pct = side * (x - e) / e * 100
        usd = size * pct / 100 - size * FEE - size * (x / e) * FEE
        rows.append((t_in, t_out, e, x, pct, usd, ups, downs, still))
    n = len(rows)
    win = sum(r[5] > 0 for r in rows)
    loss = sum(r[5] < 0 for r in rows)
    tot_pct = sum(r[4] for r in rows)
    tot_usd = sum(r[5] for r in rows)
    fees = n * size * FEE * 2
    say("")
    say(f"{name}:")
    say(f"  Trades: {n}   Profit: {win}   Loss: {loss}   ({win / n * 100:.0f}% profit trades)" if n else "  no trades")
    if not n:
        return rows
    say(f"  Total price move caught (all trades added): {tot_pct:+.1f}%")
    say(f"  Total profit: ${tot_usd:+,.2f}   (fees paid about ${fees:,.0f})   average per trade ${tot_usd / n:+.2f}")
    say(f"  Best trade: {max(r[4] for r in rows):+.1f}%   Worst trade: {min(r[4] for r in rows):+.1f}%")
    say("")
    done = [r for r in rows if not r[8]]
    mins = sum((r[1] - r[0]) / 60000 for r in done) / len(done) if done else 0
    say(f"  Average time a trade stays open: {mins:.0f} minutes")
    say("")
    say(f"  {'Result (price %)':<20}{'Trades':>8}")
    edges = [-5.01, -3, -2, -1, -0.5, -0.25, 0, 0.25, 0.5, 1, 2, 3, 5.01]
    for lo, hi in zip(edges, edges[1:]):
        c = sum(1 for r in done if lo <= r[4] < hi)
        say(f"  {max(lo, -5):>+6.2f}% to {min(hi, 5):>+6.2f}%{'':<4}{c:>8}")
    if rows[-1][8]:
        say(f"  (last trade was still open on 12-12-2026 5:30 AM -> closed there at {rows[-1][4]:+.2f}%)")
    return rows


def sweep(a):
    global TRAVEL
    size = TRADE_USD * LEV
    pat = ARGS.get("pat", "").upper()
    if "alt" in sys.argv[1:]:
        pat = "LS"
    pat = [1 if ch == "L" else -1 for ch in pat if ch in "LS"]
    alt = bool(pat)
    A, B = ("A", "B") if alt else ("L", "S")
    name = lambda sgn: ", ".join(("LONG" if sgn * x > 0 else "SHORT") for x in pat) + " ..."
    say("")
    say(f"CYCLE TEST - ALL TRAVEL SIZES | BTC | 11-12-2025 5:30 AM IST -> 12-12-2026 5:30 AM IST | "
        f"next trade after {WAIT * 100:g}% travel | every movement counted | $100 x {LEV}x | fees incl.")
    if alt:
        say(f"ORDER REPEATS:  Rule A = {name(1)}   Rule B = {name(-1)}")
    say("")
    say(f"{'Travel':>6}{'Trades':>7}{'Mins':>7} |{A + ' win':>6}{A + ' loss':>7}{A + ' move%':>9}{A + ' $':>9} |"
        f"{B + ' win':>6}{B + ' loss':>7}{B + ' move%':>9}{B + ' $':>9} |{'Fees $':>8}")
    rows = []
    for tr in range(5, 101, 5):
        TRAVEL = tr / 100
        trades = run(a, 1)
        n = len(trades)
        done = [t for t in trades if not t[6]]
        mins = sum((t[1] - t[0]) / 60000 for t in done) / len(done) if done else 0
        out = [tr, n, mins]
        for side in (1, -1):
            pcts = [(side * pat[i % len(pat)] if alt else side) * (x - e) / e * 100
                    for i, (_, _, e, x, *_) in enumerate(trades)]
            usd = [size * p / 100 - size * FEE - size * (x / e) * FEE
                   for p, (_, _, e, x, *_) in zip(pcts, trades)]
            out += [sum(u > 0 for u in usd), sum(u < 0 for u in usd), sum(pcts), sum(usd)]
        fees = sum(size * FEE * (2 + (x - e) / e) for _, _, e, x, *_ in trades)
        out.append(fees)
        rows.append(out)
        say(f"{tr:>5}%{n:>7}{mins:>7.0f} |{out[3]:>6}{out[4]:>7}{out[5]:>+8.1f}%{out[6]:>+9.0f} |"
            f"{out[7]:>6}{out[8]:>7}{out[9]:>+8.1f}%{out[10]:>+9.0f} |{fees:>8.0f}")
    say("")
    say("Travel = close the trade after this much movement (up + down added). Mins = average minutes a trade is open.")
    say(f"A = {name(1)}  B = {name(-1)}" if alt else
        "L = LONG every time, S = SHORT every time.")
    say("win/loss = trades in profit/loss after fees.")
    say("move% = all trades' price change added together. $ = total profit after fees ($100 x 5x per trade).")
    tag = "_" + "".join("L" if x > 0 else "S" for x in pat) if alt else ""
    fn = f"cycle_sweep{tag}_w{WAIT * 100:g}.csv"
    with open(fn, "w") as f:
        f.write(f"Travel %,Trades,Avg minutes,{A} win,{A} loss,{A} move %,{A} $,"
                f"{B} win,{B} loss,{B} move %,{B} $,Fees $\n")
        for r in rows:
            f.write(",".join(f"{v:.2f}" if isinstance(v, float) else str(v) for v in r) + "\n")
    say(f"Saved: {fn}")


def analyze():
    import csv
    from datetime import timedelta
    fn = f"cycle_result_t{TRAVEL * 100:g}_w{WAIT * 100:g}_trades.csv"
    if not os.path.exists(fn):
        print(f"{fn} not found. Run  python3 cycle_backtest.py  first.")
        return
    rows = []
    for r in csv.DictReader(open(fn)):
        t_open = datetime.strptime(r["Open (IST)"], "%Y-%m-%d %H:%M")
        rows.append({"open": t_open, "day": (t_open - timedelta(hours=5, minutes=30)).date(),
                     "close": r["Close (IST)"], "op": float(r["Open price"]), "cp": float(r["Close price"]),
                     "lp": float(r["LONG %"]), "l": float(r["LONG $"]), "s": float(r["SHORT $"])})
    say("")
    say(f"ANALYSIS OF {len(rows)} TRADES | BTC | travel {TRAVEL * 100:g}% | wait {WAIT * 100:g}% | $100 x 5x | after fees")

    def table(title, key, order, label):
        say("")
        say(title)
        say(f"{label:<10}{'Trades':>7}{'L win':>7}{'L win%':>8}{'LONG $':>9}{'SHORT $':>9}")
        groups = {}
        for r in rows:
            groups.setdefault(key(r), []).append(r)
        for k in order(groups):
            g = groups[k]
            lw = sum(r["l"] > 0 for r in g)
            say(f"{str(k):<10}{len(g):>7}{lw:>7}{lw / len(g) * 100:>7.0f}%{sum(r['l'] for r in g):>+9.0f}"
                f"{sum(r['s'] for r in g):>+9.0f}")

    table("1) BY HOUR the trade was opened (IST):", lambda r: f"{r['open'].hour:02d}:00",
          lambda g: sorted(g), "Hour")
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    table("2) BY WEEKDAY (trading day 5:30 AM -> 5:30 AM IST):", lambda r: days[r["day"].weekday()],
          lambda g: [d for d in days if d in g], "Day")
    table("3) BY MONTH:", lambda r: r["day"].strftime("%Y-%m"), lambda g: sorted(g), "Month")

    say("")
    say("4) EVERY DATE - LONG $ that day (SHORT $ is about the opposite minus $1 fees per trade)")
    val, cnt = {}, {}
    for r in rows:
        k = (r["day"].strftime("%Y-%m"), r["day"].day)
        val[k] = val.get(k, 0) + r["l"]
        cnt[k] = cnt.get(k, 0) + 1
    months = sorted({m for m, _ in val})
    for title, data, fmt in (("LONG $", val, "{:>+6.0f}"), ("Number of trades", cnt, "{:>6d}")):
        for lo, hi in ((1, 16), (17, 31)):
            say("")
            say(f"{title} - days {lo}-{hi}")
            say(f"{'Month':<8}" + "".join(f"{d:>6}" for d in range(lo, hi + 1)))
            for m in months:
                say(f"{m:<8}" + "".join(fmt.format(data[(m, d)]) if (m, d) in data else f"{'':>6}"
                                        for d in range(lo, hi + 1)))
    for title, key in (("5) 10 BEST LONG trades", lambda r: -r["l"]), ("6) 10 WORST LONG trades", lambda r: r["l"])):
        say("")
        say(title)
        say(f"{'Open (IST)':<18}{'Close (IST)':<18}{'Open price':>11}{'Close price':>12}{'LONG %':>8}{'LONG $':>8}")
        for r in sorted(rows, key=key)[:10]:
            say(f"{r['open']:%Y-%m-%d %H:%M}  {r['close']:<18}{r['op']:>11,.0f}{r['cp']:>12,.0f}"
                f"{r['lp']:>+7.2f}%{r['l']:>+8.2f}")
    out = f"cycle_analysis_t{TRAVEL * 100:g}_w{WAIT * 100:g}.txt"
    with open(out, "w") as f:
        f.write("\n".join(OUT) + "\n")
    say("")
    say(f"Saved: {out}")


def main():
    if "analyze" in sys.argv[1:]:
        return analyze()
    print("Loading BTC 1-minute candles (first time: download takes a few minutes) ...", flush=True)
    a = candles("BTCUSDT", START, END)
    if len(a) < 5:
        print("No data.")
        return
    if "sweep" in sys.argv[1:]:
        return sweep(a)
    say("")
    say(f"CYCLE TEST | BTC | 11-12-2025 5:30 AM IST -> 12-12-2026 5:30 AM IST | close after "
        f"{TRAVEL * 100:g}% travel (up + down), next trade after {WAIT * 100:g}% more travel | "
        f"every movement counted | $100 x {LEV}x | fees incl.")
    trades = run(a, 1)                              # same close points for LONG and SHORT
    all_rows = {}
    for side, name in ((1, "RULE 1 - LONG every time"), (-1, "RULE 2 - SHORT every time")):
        all_rows[side] = report(trades, side, name)
    say("")
    say("Note: LONG and SHORT open and close at exactly the same moments (travel counting does not")
    say("depend on the direction), so every LONG profit is the SHORT's loss, and both pay fees.")
    fn = f"cycle_result_t{TRAVEL * 100:g}_w{WAIT * 100:g}"
    with open(fn + ".txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    with open(fn + "_trades.csv", "w") as f:
        f.write("No,Open (IST),Close (IST),Open price,Close price,Up %,Down %,"
                "LONG %,LONG $,SHORT %,SHORT $\n")
        ist = lambda ms: datetime.fromtimestamp(ms / 1000 + 19800, timezone.utc).strftime("%Y-%m-%d %H:%M")
        for i, (L, S) in enumerate(zip(all_rows[1], all_rows[-1]), 1):
            f.write(f"{i},{ist(L[0])},{ist(L[1])},{L[2]:.2f},{L[3]:.2f},{L[6]:.3f},{L[7]:.3f},"
                    f"{L[4]:.2f},{L[5]:.2f},{S[4]:.2f},{S[5]:.2f}\n")
    say(f"Saved: {fn}.txt and {fn}_trades.csv")


if __name__ == "__main__":
    main()
