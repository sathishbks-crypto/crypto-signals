#!/usr/bin/env python3
"""
PRO PUMP / DUMP STRATEGY - 1 year backtest (LONG + SHORT), 5x, $1000 wallet, $50 per trade
Uses the 1h data in pump_data (downloaded by pump_backtest.py).

    python3 pro_pump_backtest.py

=== MONEY RULES (your rules) ===
 - Leverage 5x. Start trade with $50 margin. Account must be CROSS margin (wallet backs the trade).
 - DCA: after the trade is -100% (price -20% from entry) add $10, again at -22%, -24%, -26%, -28%
   -> max 5 adds -> max $100 in one trade.
 - Stop-loss: when total loss reaches $100 (= 200% of the first $50) -> close all.
 - LONG : at +1000% (of money in the trade) close 50%, stop moves to entry (no loss after that).
          remaining 50% runs; at +5000% close everything.
 - SHORT: 5x short can never reach +1000% (price cannot fall more than 100%), so:
          at +250% (price -50%) close 50%, stop to entry; at +450% (price -90%) close everything.

=== SIGNAL RULES (professional style, very strict, few trades) ===
LONG  (pump -> healthy correction -> second leg up):
 1. Impulse: price rose >= 50% (NORMAL) / >= 100% (STRICT) from its 3-day low.
 2. Real money behind it: last 24h volume >= 5x the coin's 30-day daily average, and >= $20M.
 3. Correction: price gives back 30%-65% of the move, lasting at least 12 hours.
    Deeper than 65% -> pump failed, forget it.
 4. Sellers are weak: average volume in the correction <= half of the impulse volume.
 5. Trigger: green 1h candle closes above the highest high of the last 12 hours,
    with volume >= 2x the correction average.
 6. Market filter: BTC not down more than 3% in last 24h.
 7. One setup per coin, then 14 days cooldown. Setup cancelled after 7 days.
SHORT (dump -> weak relief bounce -> second leg down): exact mirror
 1. Price fell >= 30% (NORMAL) / >= 45% (STRICT) from its 3-day high, with the same volume rules.
 2. Bounce gives back 30%-65% of the drop, >= 12h, weak volume.
 3. Trigger: red 1h candle closes below the lowest low of last 12h with volume >= 2x bounce average.
 4. BTC not up more than 3% in last 24h.
News can not be backtested (no historical news data) - only price, volume and BTC are used.
"""
import csv, heapq, json, os, sys, time
import pump_backtest as pb
from pump_backtest import get_symbols, get_klines, ist, HOUR_MS, DAYS

# Test an OLDER year:  python3 pro_pump_backtest.py prev
#   -> uses Dec 2024 - Dec 2025 (downloads it once into folder pump_data_prev, ~30 min first time)
# SHORT only:        python3 pro_pump_backtest.py prev short   (or without prev for last year)
# Which year:  (nothing) = last year, prev or 2 = 2 years back, 3 / 4 / 5 = 3, 4, 5 years back
#   example:  python3 pro_pump_backtest.py 3
YEAR = 2 if "prev" in sys.argv[1:] else 1
for _a in sys.argv[1:]:
    if _a.isdigit() and 1 <= int(_a) <= 5:
        YEAR = int(_a)
PREV = YEAR >= 2
SHORT_MODE = "short" in sys.argv[1:]
SIDE = -1 if SHORT_MODE else 1
SIDE_NAME = "SHORT" if SHORT_MODE else "LONG"
OFFSET_DAYS = 365 * (YEAR - 1)
CACHE_DIR = {1: pb.CACHE_DIR, 2: "pump_data_prev"}.get(YEAR, f"pump_data_y{YEAR}")
pb.CACHE_DIR = CACHE_DIR

_orig_get = pb.get


def _get_no_retry_on_400(path, params):
    import urllib.request, urllib.parse, urllib.error
    url = pb.BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 400:
            raise                      # bad/unknown coin: no point retrying
        return _orig_get(path, params)
    except Exception:
        return _orig_get(path, params)


pb.get = _get_no_retry_on_400

# Wallet: w2000 = $2000 wallet.  DCA count: dca10 = 10 adds.  example: python3 pro_pump_backtest.py w2000 dca10
START_BALANCE = 1000.0
N_DCA = 5
for _a in sys.argv[1:]:
    if _a.startswith("w") and _a[1:].isdigit():
        START_BALANCE = float(_a[1:])
    if _a.startswith("dca") and _a[3:].isdigit():
        N_DCA = int(_a[3:])
MARGIN = 50.0
# Leverage: default 5x. For 20x add 20x:   python3 pro_pump_backtest.py 20x   /   ... prev 20x
LEV = 5
for _a in sys.argv[1:]:
    if _a.lower().endswith("x") and _a[:-1].isdigit():
        LEV = int(_a[:-1])
DCA_ADD = 10.0
# DCA at -100%, -110%, -120%, -130%, -140% of the first $50 (5x: price -20%..-28%, 20x: -5%..-7%)
DCA_MOVES = [(1.0 + 0.1 * i) / LEV for i in range(N_DCA)]   # -100%, -110%, -120% ...
MAX_LOSS = MARGIN + DCA_ADD * N_DCA          # stop = all money in the trade ($100 with 5 adds, $150 with 10)
LONG_TP1, LONG_MAX = 10.0, 50.0               # +1000%, +5000% of margin in trade
SHORT_TP1, SHORT_MAX = 2.5, 4.5               # +250%, +450%
FEE = 0.0005
SLIP = 0.001
FUNDING_8H = 0.0001                           # normal funding 0.01% / 8h
MAX_OPEN = max(1, int(0.8 * START_BALANCE / MAX_LOSS))   # 8 for $1000 & 5 adds

LEVELS = {"NORMAL": (0.50, 0.30), "STRICT": (1.00, 0.45)}   # (long impulse, short impulse)
IMP_WINDOW = 72
VOL_SURGE = 5.0
VOL_BASE_H = 720
MIN_24H_QVOL = 20e6
RET_MIN, RET_MAX = 0.30, 0.65
PULL_MIN_H = 12
PULL_VOL_RATIO = 0.5
TRIG_LOOKBACK = 12
TRIG_VOL = 2.0
SETUP_TIMEOUT = 168
COOLDOWN = 336
BTC_LIMIT = 0.03

OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


# ---------------- BTC filter ----------------
BTC = {}


def load_btc():
    fn = os.path.join(CACHE_DIR, "BTCUSDT.json")
    if os.path.exists(fn):
        with open(fn) as f:
            for k in json.load(f):
                BTC[k[0]] = k[4]


def btc_ok(t, side):
    a, b = BTC.get(t), BTC.get(t - 24 * HOUR_MS)
    if not a or not b:
        return True
    ch = a / b - 1
    return ch > -BTC_LIMIT if side == 1 else ch < BTC_LIMIT


# ---------------- setup detection ----------------
def find_setups(c, side, imp):
    """side 1 = LONG, -1 = SHORT. Returns list of entry indexes."""
    n = len(c)
    P = [0.0]
    for x in c:
        P.append(P[-1] + x[5])
    out = []
    j = VOL_BASE_H + 24
    while j < n - 2:
        vol24 = P[j + 1] - P[j - 23]
        base = (P[j - 23] - P[j - 23 - VOL_BASE_H]) / 30
        if vol24 < MIN_24H_QVOL or base <= 0 or vol24 < VOL_SURGE * base:
            j += 1
            continue
        win = c[j - IMP_WINDOW:j + 1]
        if side == 1:
            k0 = min(range(len(win)), key=lambda i: win[i][3])
            start, ext = win[k0][3], c[j][2]
            ok = k0 < len(win) - 1 and start > 0 and ext / start - 1 >= imp
        else:
            k0 = max(range(len(win)), key=lambda i: win[i][2])
            start, ext = win[k0][2], c[j][3]
            ok = k0 < len(win) - 1 and start > 0 and 1 - ext / start >= imp
        if not ok:
            j += 1
            continue
        i0 = j - IMP_WINDOW + k0
        imp_vol = (P[j + 1] - P[i0]) / (j + 1 - i0)
        res, end = track(c, j, side, start, ext, imp_vol)
        if res is not None:
            out.append(res)
            j = res + COOLDOWN
        else:
            j = end + 1
    return out


def track(c, j, side, start, ext, imp_vol):
    """Walk forward from impulse candle j. Returns (entry_index or None, last index looked at)."""
    n = len(c)
    E, e_idx = ext, j
    state, P_ext, p_start = "RUN", None, None
    end = min(n - 2, j + SETUP_TIMEOUT)
    for k in range(j + 1, end):
        _, o, h, l, cl, qv = c[k]
        fav = h if side == 1 else l          # direction of the impulse
        adv = l if side == 1 else h          # against the impulse
        rng = abs(E - start)
        if state == "RUN":
            if (side == 1 and h > E) or (side == -1 and l < E):
                E, e_idx = fav, k
                continue
            if abs(E - adv) >= RET_MIN * rng:
                state, P_ext, p_start = "PULL", adv, e_idx
        else:
            if (side == 1 and h > E) or (side == -1 and l < E):
                state, E, e_idx = "RUN", fav, k
                continue
            P_ext = min(P_ext, l) if side == 1 else max(P_ext, h)
            if abs(E - P_ext) > RET_MAX * rng:
                return None, k                 # correction too deep -> move failed
            if k - p_start < PULL_MIN_H:
                continue
            pull = c[p_start + 1:k]
            if not pull:
                continue
            pull_vol = sum(x[5] for x in pull) / len(pull)
            if pull_vol > PULL_VOL_RATIO * imp_vol or qv < TRIG_VOL * pull_vol:
                continue
            recent = c[k - TRIG_LOOKBACK:k]
            if side == 1:
                trig = cl > o and cl > max(x[2] for x in recent)
            else:
                trig = cl < o and cl < min(x[3] for x in recent)
            if trig and btc_ok(c[k][0], side):
                return k + 1, k
    return None, end


# ---------------- trade management ----------------
def simulate(c, ei, side):
    tp1, mx = (LONG_TP1, LONG_MAX) if side == 1 else (SHORT_TP1, SHORT_MAX)
    e0 = c[ei][1] * (1 + side * SLIP)
    qty, avg, M = MARGIN * LEV / e0, e0, MARGIN
    pnl = -MARGIN * LEV * FEE
    adds, tp_done = 0, False

    def hit_adv(px_l, px_h, level):
        return px_l <= level if side == 1 else px_h >= level

    def hit_fav(px_l, px_h, level):
        return px_h >= level if side == 1 else px_l <= level

    for j in range(ei, len(c)):
        _, o, h, l, cl, _ = c[j]
        pnl -= qty * cl * FUNDING_8H / 8
        if not tp_done:
            while adds < len(DCA_MOVES):
                lvl = e0 * (1 - side * DCA_MOVES[adds])
                if not hit_adv(l, h, lvl):
                    break
                px = lvl
                if j > ei and ((side == 1 and o < lvl) or (side == -1 and o > lvl)):
                    px = o
                nq = DCA_ADD * LEV / px
                avg = (qty * avg + nq * px) / (qty + nq)
                qty += nq
                M += DCA_ADD
                pnl -= DCA_ADD * LEV * FEE
                adds += 1
            sp = avg - side * MAX_LOSS / qty
            if hit_adv(l, h, sp):
                px = sp
                if j > ei and ((side == 1 and o < sp) or (side == -1 and o > sp)):
                    px = o
                px *= (1 - side * SLIP)
                pnl += side * qty * (px - avg) - qty * px * FEE
                return {"exit": j, "pnl": pnl, "adds": adds, "money": M, "end": "STOP"}
        else:
            if hit_adv(l, h, avg):
                px = o if ((side == 1 and o < avg) or (side == -1 and o > avg)) else avg
                pnl += side * qty * (px - avg) - qty * px * FEE
                return {"exit": j, "pnl": pnl, "adds": adds, "money": M, "end": "TP1 then BE"}
        t1 = avg * (1 + side * tp1 / LEV)
        if not tp_done and hit_fav(l, h, t1):
            half = qty / 2
            pnl += side * half * (t1 - avg) - half * t1 * FEE
            qty -= half
            tp_done = True
        tm = avg * (1 + side * mx / LEV)
        if tp_done and hit_fav(l, h, tm):
            pnl += side * qty * (tm - avg) - qty * tm * FEE
            return {"exit": j, "pnl": pnl, "adds": adds, "money": M, "end": "MAX TARGET"}
    px = c[-1][4]
    pnl += side * qty * (px - avg) - qty * px * FEE
    return {"exit": len(c) - 1, "pnl": pnl, "adds": adds, "money": M,
            "end": "OPEN (TP1 done)" if tp_done else "OPEN"}


# ---------------- wallet ----------------
def run_wallet(trades):
    trades = sorted(trades, key=lambda x: x["t_in"])
    cash, heap, taken, skipped, uid = START_BALANCE, [], [], 0, 0
    peak, maxdd, months = START_BALANCE, 0.0, {}
    reserve = MARGIN + DCA_ADD * len(DCA_MOVES)

    def settle(upto):
        nonlocal cash, peak, maxdd
        while heap and heap[0][0] <= upto:
            t_out, _, tr = heapq.heappop(heap)
            cash += reserve + tr["pnl"]
            eq = cash + reserve * len(heap)
            peak = max(peak, eq)
            maxdd = max(maxdd, (peak - eq) / peak * 100 if peak > 0 else 0)
            months[ist(t_out)[:7]] = eq

    for tr in trades:
        settle(tr["t_in"])
        if len(heap) >= MAX_OPEN or cash < reserve:
            skipped += 1
            continue
        cash -= reserve
        uid += 1
        heapq.heappush(heap, (tr["t_out"], uid, tr))
        taken.append(tr)
    settle(float("inf"))
    return cash, taken, skipped, maxdd, months


def report(name, trades):
    cash, taken, skipped, dd, months = run_wallet(trades)
    won = [t for t in taken if t["end"] in ("TP1 then BE", "MAX TARGET", "OPEN (TP1 done)")]
    say("")
    say(f"========== {name} ==========")
    say(f"Trades taken       : {len(taken)}   (skipped - wallet busy: {skipped})")
    say(f"Coins              : {len({t['sym'] for t in taken})}")
    say(f"Hit 1st target     : {len(won)}   win rate {len(won) / max(1, len(taken)) * 100:.1f}%")
    say(f"Hit MAX target     : {sum(t['end'] == 'MAX TARGET' for t in taken)}")
    say(f"Stop-loss          : {sum(t['end'] == 'STOP' for t in taken)}")
    say(f"Still open         : {sum(t['end'].startswith('OPEN') for t in taken)}")
    say(f"Trades with DCA    : {sum(t['adds'] > 0 for t in taken)}   (all 5 adds: {sum(t['adds'] == 5 for t in taken)})")
    say(f"FINAL BALANCE      : ${cash:,.2f}   ({(cash / START_BALANCE - 1) * 100:+.1f}%)")
    say(f"Max drawdown       : {dd:.1f}%")
    say("Month end balance  : " + "  ".join(f"{m[2:]}:${v:,.0f}" for m, v in sorted(months.items())))
    show = taken if len(taken) <= 25 else sorted(taken, key=lambda t: t["pnl"], reverse=True)[:15]
    say("All trades:" if len(taken) <= 25 else "Best 15 trades:")
    for t in sorted(show, key=lambda t: t["t_in"]):
        say(f"   {t['side']:<5} {t['sym']:<16} {ist(t['t_in'])} -> {ist(t['t_out'])}  "
            f"DCA {t['adds']}  {t['end']:<16} ${t['pnl']:,.2f}")
    return (name, len(taken), len(won), cash, dd)


def main():
    if not PREV and (not os.path.isdir(CACHE_DIR) or len(os.listdir(CACHE_DIR)) < 50):
        print("Data not found. Run  python3 pump_backtest.py  first.")
        return
    os.makedirs(CACHE_DIR, exist_ok=True)
    end_ms = int(time.time() * 1000) - OFFSET_DAYS * 24 * HOUR_MS
    start_ms = end_ms - DAYS * 24 * HOUR_MS
    if PREV:
        print("OLDER YEAR TEST - downloading data first time (about 30 min) ...", flush=True)
        try:
            get_klines("BTCUSDT", start_ms, end_ms)
        except Exception as ex:
            print("BTC data failed:", ex)
    load_btc()
    trades = {(lv, sd): [] for lv in LEVELS for sd in (1, -1)}
    syms = get_symbols()
    print(f"Checking {len(syms)} coins ... (BTC filter {'ON' if BTC else 'OFF - no BTC data'})", flush=True)
    for n, s in enumerate(syms, 1):
        if not PREV and not os.path.exists(os.path.join(CACHE_DIR, s + ".json")):
            continue
        try:
            c = get_klines(s, start_ms, end_ms)
        except Exception as ex:
            print("skip", s, ex, flush=True)
            if PREV:
                with open(os.path.join(CACHE_DIR, s + ".json"), "w") as f:
                    json.dump([], f)          # remember: no data, don't try again
            continue
        if len(c) > VOL_BASE_H + 100:
            for lv, (imp_l, imp_s) in LEVELS.items():
                for side, imp in ((SIDE, imp_l if SIDE == 1 else imp_s),):   # one side only
                    busy = -1
                    for ei in find_setups(c, side, imp):
                        if ei <= busy:
                            continue
                        r = simulate(c, ei, side)
                        busy = r["exit"]
                        trades[(lv, side)].append({"sym": s, "side": "LONG" if side == 1 else "SHORT",
                                                   "t_in": c[ei][0], "t_out": c[r["exit"]][0],
                                                   "entry": c[ei][1], **r})
        del c
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)

    say(f"{'YEAR -' + str(YEAR) + ' ' if PREV else ''}PRO PUMP/DUMP BACKTEST {ist(start_ms)} -> {ist(end_ms)} IST | {LEV}x | ${START_BALANCE:.0f} | $50 + DCA {N_DCA}x$10 | "
        f"stop at -${MAX_LOSS:.0f}")
    rows = []
    for lv in LEVELS:
        rows.append(report(f"{lv} - {SIDE_NAME} only", trades[(lv, SIDE)]))
    tag = ({1: "", 2: "_prev"}.get(YEAR, f"_y{YEAR}")) + ("" if LEV == 5 else f"_{LEV}x") \
        + ("" if START_BALANCE == 1000 else f"_w{START_BALANCE:.0f}") + ("" if N_DCA == 5 else f"_dca{N_DCA}") + ("_short" if SHORT_MODE else "")
    with open(f"pro_trades{tag}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["level", "side", "coin", "entry_IST", "exit_IST", "entry_price", "dca_adds",
                    "money_in_trade", "result", "pnl_usd"])
        for (lv, sd), lst in trades.items():
            for t in sorted(lst, key=lambda x: x["t_in"]):
                w.writerow([lv, t["side"], t["sym"], ist(t["t_in"]), ist(t["t_out"]), t["entry"],
                            t["adds"], t["money"], t["end"], round(t["pnl"], 2)])
    say("")
    say("======================== SUMMARY ========================")
    say(f"{'setup':<30} {'trades':>6} {'wins':>5} {'final $':>10} {'max DD':>7}")
    for name, n, wn, cash, dd in rows:
        say(f"{name:<30} {n:>6} {wn:>5} {cash:>10,.0f} {dd:>6.1f}%")
    with open(f"pro_result{tag}.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say(f"Saved: pro_result{tag}.txt and pro_trades{tag}.csv")


if __name__ == "__main__":
    main()
