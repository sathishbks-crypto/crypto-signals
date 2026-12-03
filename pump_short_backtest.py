#!/usr/bin/env python3
"""
FAILED PUMP -> SHORT   1-year backtest, compounding. Uses data in pump_data.

    python3 pump_short_backtest.py

How a trade forms:
 1. Strong pump found (1h candle +5%, +15% in 24h, volume 5x, 48h breakout) - same as before.
 2. Wait. The pump must correct at least 38.2% of its move (pullback low).
 3. Price bounces (green candle closing above previous high) but CANNOT make a new high
    = LOWER HIGH. If it makes a new high, the pump is still alive -> keep waiting.
 4. Entry (two ways tested):
      REJECT : at the lower high, a red candle closes below the previous candle's low -> SHORT (early)
      BREAK  : price closes below the pullback low (structure broken)            -> SHORT (safer, later)
 5. Stop-loss = 1% above the lower high (chart-based).
 6. Risk = 1% of wallet per trade (compounding), max 10 open trades.
 7. Ladder: at TP_R x risk close 50%, stop moves to entry; every next TP_R step close half again.
 8. Funding cost for shorts is charged (pumped coins often make shorts pay).
 9. Setup cancelled 7 days after the pump.
10. Time exit: trade closed at market after 3 or 7 days (both tested), so money is not stuck.
"""
import csv, os, time
from pump_backtest import get_symbols, get_klines, ist, HOUR_MS, DAYS, CACHE_DIR
from pump_dca_backtest import find_signals, BREAKOUT_LOOKBACK
import pump_pullback_backtest as pp            # reuse wallet (risk 1%, max 10 open, compounding)

ENTRY_TYPES = ["REJECT", "BREAK"]
TP_RS = [2, 3, 5, 10]
MAX_HOLDS = [72, 168]      # time exit: close after 3 days / 7 days if not finished
FEE_RATE = 0.0005
SLIPPAGE = 0.001
FUNDING_PER_8H = 0.0005     # 0.05% every 8h paid by the short (conservative guess)
MIN_RETRACE = 0.382
STOP_BUFFER = 0.01
MIN_STOP_DIST = 0.02
MAX_STOP_DIST = 0.35
TIMEOUT_H = 168

OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def find_entry(c, bi, etype):
    """Returns (entry_index, lower_high) or None."""
    base = min(x[3] for x in c[max(0, bi - 24):bi + 1])
    H = c[bi][2]
    state, pl, lh = "PUMP", None, None
    end = min(len(c) - 1, bi + TIMEOUT_H)
    for j in range(bi + 1, end):
        _, o, h, l, cl, _ = c[j]
        if state == "PUMP":
            H = max(H, h)
            if H - base > 0 and l <= H - MIN_RETRACE * (H - base):
                state, pl = "PULL", l
        elif state == "PULL":
            if h > H:
                state, H = "PUMP", h
                continue
            pl = min(pl, l)
            if cl > o and cl > c[j - 1][2]:            # bounce starts
                state, lh = "BOUNCE", h
        elif state == "BOUNCE":
            lh = max(lh, h)
            if lh >= H:                                  # new high -> pump alive
                state, H = "PUMP", lh
                continue
            if etype == "REJECT":
                if cl < o and cl < c[j - 1][3]:          # rejection candle under the lower high
                    return (j + 1, lh)
            else:
                if cl < pl:                              # broke the pullback low
                    return (j + 1, lh)
    return None


def simulate(c, ei, lh, tp_r, max_hold):
    entry = c[ei][1] * (1 - SLIPPAGE)
    stop = lh * (1 + STOP_BUFFER)
    R = stop - entry
    if R <= 0:
        return None
    dist = R / entry
    if dist < MIN_STOP_DIST or dist > MAX_STOP_DIST:
        return None
    qty = 1.0 / R
    pnl = -qty * entry * FEE_RATE
    k = 1
    for j in range(ei, len(c)):
        _, o, h, l, cl, _ = c[j]
        pnl -= qty * cl * FUNDING_PER_8H / 8             # hourly funding
        if h >= stop:
            px = (max(stop, o) if j > ei else stop) * (1 + SLIPPAGE)
            pnl += qty * (entry - px) - qty * px * FEE_RATE
            return {"exit": j, "pnl": pnl, "steps": k - 1, "dist": dist,
                    "end": "STOP" if k == 1 else "STOP AFTER TP"}
        while entry - k * tp_r * R > 0 and l <= entry - k * tp_r * R:
            px = entry - k * tp_r * R
            close = qty * 0.5
            pnl += close * (entry - px) - close * px * FEE_RATE
            qty -= close
            stop = entry - (k - 1) * tp_r * R
            k += 1
        if j - ei >= max_hold:                           # time exit at candle close
            px = cl * (1 + SLIPPAGE)
            pnl += qty * (entry - px) - qty * px * FEE_RATE
            return {"exit": j, "pnl": pnl, "steps": k - 1, "dist": dist, "end": "TIME EXIT"}
    px = c[-1][4]
    pnl += qty * (entry - px) - qty * px * FEE_RATE
    return {"exit": len(c) - 1, "pnl": pnl, "steps": k - 1, "dist": dist, "end": "STILL OPEN"}


def coin_trades(sym, c, etype, tp_r, hold, stats):
    res, busy = [], -1
    for _, bi in find_signals(c):
        if bi <= busy:
            continue
        stats["pumps"] += 1
        e = find_entry(c, bi, etype)
        if not e or e[0] >= len(c):
            busy = bi + 24
            continue
        r = simulate(c, e[0], e[1], tp_r, hold)
        if not r:
            busy = e[0]
            continue
        stats["setups"] += 1
        busy = r["exit"]
        res.append({"sym": sym, "t_in": c[e[0]][0], "t_out": c[r["exit"]][0],
                    "entry": c[e[0]][1], **r})
    return res


def main():
    if not os.path.isdir(CACHE_DIR) or len(os.listdir(CACHE_DIR)) < 50:
        print("Data not found. Run  python3 pump_backtest.py  first.")
        return
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - DAYS * 24 * HOUR_MS
    combos = [(e, tp, hd) for e in ENTRY_TYPES for tp in TP_RS for hd in MAX_HOLDS]
    all_trades = {cb: [] for cb in combos}
    all_stats = {cb: {"pumps": 0, "setups": 0} for cb in combos}
    syms = get_symbols()
    ncoins = 0
    print(f"Checking {len(syms)} coins ...", flush=True)
    for n, s in enumerate(syms, 1):
        if not os.path.exists(os.path.join(CACHE_DIR, s + ".json")):
            continue
        try:
            c = get_klines(s, start_ms, end_ms)
        except Exception as ex:
            print("skip", s, ex, flush=True)
            continue
        if len(c) > BREAKOUT_LOOKBACK + 30:
            ncoins += 1
            for cb in combos:
                all_trades[cb] += coin_trades(s, c, cb[0], cb[1], cb[2], all_stats[cb])
        del c
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)

    say(f"FAILED PUMP SHORT BACKTEST  {ist(start_ms)} -> {ist(end_ms)} IST  coins {ncoins}")
    say(f"Start ${pp.START_BALANCE:.0f} | risk {pp.RISK_PCT}% per trade (compounding) | "
        f"max {pp.MAX_OPEN} open | funding {FUNDING_PER_8H * 100:.2f}%/8h charged")
    summary, results = [], {}
    for cb in combos:
        cash, taken, skipped, dd, months = pp.run_wallet(all_trades[cb])
        results[cb] = (cash, taken, skipped, dd, months)
        tp = [t for t in taken if t["steps"] >= 1]
        summary.append((cb, len(taken), len(tp) / max(1, len(taken)) * 100, cash, dd))
    best = sorted(combos, key=lambda cb: results[cb][0], reverse=True)[:3]
    for cb in best:
        etype, tp_r, hold = cb
        stats = all_stats[cb]
        cash, taken, skipped, dd, months = results[cb]
        tp = [t for t in taken if t["steps"] >= 1]
        say("")
        say(f"========== BEST: {etype} entry | ladder 1:{tp_r} | time exit {hold // 24} days ==========")
        say(f"Pumps found          : {stats['pumps']}   -> short setups formed: {stats['setups']}")
        say(f"Trades taken         : {len(taken)}   (skipped - max open / no balance: {skipped})")
        say(f"Coins traded         : {len({t['sym'] for t in taken})}")
        say(f"Hit 1st target       : {len(tp)}   win rate {len(tp) / max(1, len(taken)) * 100:.1f}%")
        say(f"Stop-loss            : {sum(t['end'] == 'STOP' for t in taken)}   "
            f"time exit: {sum(t['end'] == 'TIME EXIT' for t in taken)}")
        if taken:
            say(f"Avg stop distance    : {sum(t['dist'] for t in taken) / len(taken) * 100:.1f}%  "
                f"avg leverage {sum(t['lev'] for t in taken) / len(taken):.1f}x")
        say(f"FINAL BALANCE        : ${cash:,.2f}   ({(cash / pp.START_BALANCE - 1) * 100:+.1f}%)")
        say(f"Max drawdown         : {dd:.1f}%")
        say("Month end balance    : " + "  ".join(f"{m[2:]}:${v:,.0f}" for m, v in sorted(months.items())))
    for cb in combos:
        etype, tp_r, hold = cb
        with open(f"short_trades_{etype}_tp{tp_r}_{hold // 24}d.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["coin", "entry_IST", "exit_IST", "entry_price", "stop_dist_pct", "leverage",
                        "risk_usd", "tp_steps", "exit", "pnl_usd"])
            for t in results[cb][1]:
                w.writerow([t["sym"], ist(t["t_in"]), ist(t["t_out"]), t["entry"],
                            round(t["dist"] * 100, 2), t["lev"], round(t["risk_usd"], 2),
                            t["steps"], t["end"], round(t.get("usd", 0), 2)])
    say("")
    say("=================== SUMMARY (SHORT) ===================")
    say(f"{'entry':>6} {'ladder':>6} {'exit':>5} {'trades':>7} {'win%':>6} {'final $':>10} {'max DD':>7}")
    for (e, tp_r, hold), n, wr, cash, dd in summary:
        say(f"{e:>6} {'1:' + str(tp_r):>6} {str(hold // 24) + 'd':>5} {n:>7} {wr:>5.1f}% {cash:>10,.0f} {dd:>6.1f}%")
    with open("pump_short_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say("Saved: pump_short_result.txt and short_trades_*.csv")


if __name__ == "__main__":
    main()
