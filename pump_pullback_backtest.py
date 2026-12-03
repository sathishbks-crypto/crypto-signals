#!/usr/bin/env python3
"""
PUMP -> WAIT FOR 1 or 2 CORRECTIONS -> ENTER ON CONFIRMED BOUNCE
1-year backtest, LONG only, compounding. Uses data in pump_data (run pump_backtest.py first).

    python3 pump_pullback_backtest.py

How a trade forms (like a professional trader):
 1. Strong pump found (1h candle +5%, +15% in 24h, volume 5x, 48h breakout).
 2. DO NOT buy the pump. Wait for the price to correct 38% - 79% of the pump move
    (Fibonacci zone). If it falls more than 79% -> pump failed, forget it.
 3. Correction ends only when a green 1h candle closes above the previous candle's high (bounce).
 4. WAIT=1 -> buy after the 1st bounce.
    WAIT=2 -> after the 1st bounce the price must rise, correct again and make a HIGHER LOW,
              then bounce again -> buy.
 5. Stop-loss = just below the correction low (chart-based, not a fixed %).
 6. Risk = 1% of wallet per trade (compounding). Leverage is picked so liquidation is far below stop.
 7. Ladder: at TP_R x risk close 50%, stop moves to entry (no loss); every next TP_R step close half again.
    TP_R = 10 means 1:10 like your plan (+1000% of the risk).
 8. Setup is cancelled if no entry within 7 days of the pump.
"""
import csv, heapq, os, time
from pump_backtest import get_symbols, get_klines, ist, HOUR_MS, DAYS, CACHE_DIR
from pump_dca_backtest import find_signals, BREAKOUT_LOOKBACK

START_BALANCE = 1000.0
RISK_PCT = 1.0            # 1% of wallet lost if stop is hit
WAITS = [1, 2]            # number of corrections to wait for
TP_RS = [3, 5, 10]        # ladder step in R (risk multiples). 10 = your 1:10
FEE_RATE = 0.0005
SLIPPAGE = 0.001
MAX_LEV = 20
MAX_OPEN = 10             # max trades open at the same time

MIN_RETRACE = 0.382       # correction must be at least 38.2% of the pump move
MAX_RETRACE = 0.786       # deeper than 78.6% -> pump failed
SECOND_LEG_MIN = 0.05     # for WAIT=2: price must rise at least 5% from the 1st low before 2nd correction
STOP_BUFFER = 0.01        # stop 1% below the correction low
MIN_STOP_DIST = 0.02      # skip if stop is closer than 2% (noise)
MAX_STOP_DIST = 0.35      # skip if stop is further than 35%
TIMEOUT_H = 168           # 7 days

OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def find_entry(c, bi, wait):
    """From pump candle bi, walk forward. Returns (entry_index, correction_low) or None."""
    base = min(x[3] for x in c[max(0, bi - 24):bi + 1])
    high = c[bi][2]
    state, n, low, prev_low, sh = "PUMP", 0, None, None, None
    end = min(len(c) - 1, bi + TIMEOUT_H)
    for j in range(bi + 1, end):
        _, o, h, l, cl, _ = c[j]
        if state == "PUMP":
            high = max(high, h)
            rng = high - base
            if rng <= 0 or l <= high - MAX_RETRACE * rng:
                return None
            if l <= high - MIN_RETRACE * rng:
                state, low = "PULL", l
        elif state == "PULL":
            low = min(low, l)
            rng = high - base
            if low <= high - MAX_RETRACE * rng or (prev_low is not None and low <= prev_low):
                return None
            if cl > o and cl > c[j - 1][2]:          # confirmed bounce
                n += 1
                if n >= wait:
                    return (j + 1, low)
                prev_low, sh, state = low, h, "UP"
        elif state == "UP":
            sh = max(sh, h)
            if l <= prev_low:
                return None
            leg = sh - prev_low
            if leg >= prev_low * SECOND_LEG_MIN and l <= sh - MIN_RETRACE * leg:
                state, low = "PULL", l
    return None


def simulate(c, ei, low, tp_r):
    """pnl in R (1R = the risk amount)."""
    entry = c[ei][1] * (1 + SLIPPAGE)
    stop = low * (1 - STOP_BUFFER)
    R = entry - stop
    if R <= 0:
        return None
    dist = R / entry
    if dist < MIN_STOP_DIST or dist > MAX_STOP_DIST:
        return None
    qty = 1.0 / R                      # loss at stop = 1R
    pnl = -qty * entry * FEE_RATE
    k = 1
    for j in range(ei, len(c)):
        _, o, h, l, cl, _ = c[j]
        if l <= stop:
            px = (min(stop, o) if j > ei else stop) * (1 - SLIPPAGE)
            pnl += qty * (px - entry) - qty * px * FEE_RATE
            return {"exit": j, "pnl": pnl, "steps": k - 1, "dist": dist,
                    "end": "STOP" if k == 1 else "STOP AFTER TP"}
        while h >= entry + k * tp_r * R:
            px = entry + k * tp_r * R
            close = qty * 0.5
            pnl += close * (px - entry) - close * px * FEE_RATE
            qty -= close
            stop = entry + (k - 1) * tp_r * R
            k += 1
    px = c[-1][4]
    pnl += qty * (px - entry) - qty * px * FEE_RATE
    return {"exit": len(c) - 1, "pnl": pnl, "steps": k - 1, "dist": dist, "end": "STILL OPEN"}


def coin_trades(sym, c, wait, tp_r, stats):
    res, busy = [], -1
    for _, bi in find_signals(c):
        if bi <= busy:
            continue
        stats["pumps"] += 1
        e = find_entry(c, bi, wait)
        if not e or e[0] >= len(c):
            busy = bi + 24                      # same pump: don't re-check every candle
            continue
        r = simulate(c, e[0], e[1], tp_r)
        if not r:
            busy = e[0]
            continue
        stats["setups"] += 1
        busy = r["exit"]
        res.append({"sym": sym, "t_in": c[e[0]][0], "t_out": c[r["exit"]][0],
                    "entry": c[e[0]][1], **r})
    return res


def run_wallet(trades):
    trades.sort(key=lambda x: x["t_in"])
    cash, locked, heap, taken, skipped, uid = START_BALANCE, 0.0, [], [], 0, 0
    peak, maxdd, months = START_BALANCE, 0.0, {}

    def settle(upto):
        nonlocal cash, locked, peak, maxdd
        while heap and heap[0][0] <= upto:
            t_out, _, tr, risk, margin = heapq.heappop(heap)
            locked -= margin
            cash += margin + tr["pnl"] * risk
            tr["usd"] = tr["pnl"] * risk
            eq = cash + locked
            peak = max(peak, eq)
            maxdd = max(maxdd, (peak - eq) / peak * 100 if peak > 0 else 0)
            months[ist(t_out)[:7]] = eq

    for tr in trades:
        settle(tr["t_in"])
        eq = cash + locked
        risk = eq * RISK_PCT / 100
        lev = max(1, min(MAX_LEV, int(0.5 / tr["dist"])))   # liquidation ~2x further than stop
        margin = risk / tr["dist"] / lev
        if len(heap) >= MAX_OPEN or cash < margin or risk < 0.5:
            skipped += 1
            continue
        cash -= margin
        locked += margin
        tr["risk_usd"], tr["lev"] = risk, lev
        uid += 1
        heapq.heappush(heap, (tr["t_out"], uid, tr, risk, margin))
        taken.append(tr)
    settle(float("inf"))
    return cash, taken, skipped, maxdd, months


def main():
    if not os.path.isdir(CACHE_DIR) or len(os.listdir(CACHE_DIR)) < 50:
        print("Data not found. Run  python3 pump_backtest.py  first.")
        return
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - DAYS * 24 * HOUR_MS
    # one coin at a time -> low memory (small server friendly)
    combos = [(w, tp) for w in WAITS for tp in TP_RS]
    all_trades = {cb: [] for cb in combos}
    all_stats = {cb: {"pumps": 0, "setups": 0} for cb in combos}
    syms = get_symbols()
    ncoins = 0
    print(f"Checking {len(syms)} coins ...", flush=True)
    for n, s in enumerate(syms, 1):
        if not os.path.exists(os.path.join(CACHE_DIR, s + ".json")):
            continue                              # no data from first run -> skip (no download)
        try:
            c = get_klines(s, start_ms, end_ms)
        except Exception as e:
            print("skip", s, e, flush=True)
            continue
        if len(c) > BREAKOUT_LOOKBACK + 30:
            ncoins += 1
            for cb in combos:
                all_trades[cb] += coin_trades(s, c, cb[0], cb[1], all_stats[cb])
        del c
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)
    say(f"PUMP -> CORRECTION -> BOUNCE BACKTEST  {ist(start_ms)} -> {ist(end_ms)} IST  LONG only  coins {ncoins}")
    say(f"Start ${START_BALANCE:.0f} | risk {RISK_PCT}% of wallet per trade (compounding) | max {MAX_OPEN} open")
    summary = []
    for wait in WAITS:
        for tp_r in TP_RS:
            stats = all_stats[(wait, tp_r)]
            cash, taken, skipped, dd, months = run_wallet(all_trades[(wait, tp_r)])
            tp = [t for t in taken if t["steps"] >= 1]
            wr = len(tp) / max(1, len(taken)) * 100
            summary.append((wait, tp_r, len(taken), wr, cash, dd))
            say("")
            say(f"========== WAIT {wait} correction(s) | ladder every 1:{tp_r} ==========")
            say(f"Pumps found          : {stats['pumps']}   -> entry setups formed: {stats['setups']}")
            say(f"Trades taken         : {len(taken)}   (skipped - max open / no balance: {skipped})")
            say(f"Coins traded         : {len({t['sym'] for t in taken})}")
            say(f"Hit 1st target       : {len(tp)}   win rate {wr:.1f}%")
            say(f"Stop-loss            : {sum(t['end'] == 'STOP' for t in taken)}")
            if taken:
                say(f"Avg stop distance    : {sum(t['dist'] for t in taken) / len(taken) * 100:.1f}%  "
                    f"avg leverage {sum(t['lev'] for t in taken) / len(taken):.1f}x")
            say(f"FINAL BALANCE        : ${cash:,.2f}   ({(cash / START_BALANCE - 1) * 100:+.1f}%)")
            say(f"Max drawdown         : {dd:.1f}%")
            say("Month end balance    : " + "  ".join(f"{m[2:]}:${v:,.0f}" for m, v in sorted(months.items())))
            say("Top 5 trades:")
            for t in sorted(taken, key=lambda t: t.get("usd", 0), reverse=True)[:5]:
                say(f"   {t['sym']:<16} {ist(t['t_in'])}  steps {t['steps']}  {t['end']:<13} ${t.get('usd', 0):,.2f}")
            with open(f"pullback_trades_w{wait}_tp{tp_r}.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["coin", "entry_IST", "exit_IST", "entry_price", "stop_dist_pct", "leverage",
                            "risk_usd", "tp_steps", "exit", "pnl_usd"])
                for t in taken:
                    w.writerow([t["sym"], ist(t["t_in"]), ist(t["t_out"]), t["entry"],
                                round(t["dist"] * 100, 2), t["lev"], round(t["risk_usd"], 2),
                                t["steps"], t["end"], round(t.get("usd", 0), 2)])
    say("")
    say("=================== SUMMARY ===================")
    say(f"{'wait':>4} {'ladder':>7} {'trades':>7} {'win%':>6} {'final $':>12} {'max DD':>7}")
    for wait, tp_r, n, wr, cash, dd in summary:
        say(f"{wait:>4} {'1:' + str(tp_r):>7} {n:>7} {wr:>5.1f}% {cash:>12,.2f} {dd:>6.1f}%")
    with open("pump_pullback_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say("Saved: pump_pullback_result.txt and pullback_trades_*.csv")


if __name__ == "__main__":
    main()
