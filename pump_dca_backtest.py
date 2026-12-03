#!/usr/bin/env python3
"""
PUMP + DCA BACKTEST - last 1 year - LONG only - with compounding
Uses the same downloaded data as pump_backtest.py (folder pump_data).
Run pump_backtest.py first (it downloads the data), then:

    python3 pump_dca_backtest.py

Compares two ways for leverage 3x, 5x, 10x:
  A) PLAIN : 1 entry, stop -100%, no DCA
  B) DCA   : entry + stop room up to -200% + max 2 DCA adds (only on a confirmed bounce)
Result -> printed + pump_dca_result.txt + dca_trades_<mode>_<lev>x.csv
"""
import csv, heapq
from pump_backtest import get_symbols, get_klines, ist, HOUR_MS, DAYS, CACHE_DIR
import os, time

# ================= MONEY SETTINGS =================
START_BALANCE = 1000.0
UNIT_PCT = 1.0            # 1 unit = 1% of wallet ($10 when wallet is $1000). Grows/shrinks with wallet.
LEVERAGES = [3, 5, 10]
FEE_RATE = 0.0005         # taker fee per side
SLIPPAGE = 0.001          # 0.1% worse price on entries and stop exits
MMR = 0.01                # maintenance margin (approx, small coins) -> used for liquidation price

# ================= TRADE RULES (all % are of the margin, like Binance ROI) =================
FIRST_STOP = 1.0          # -100% stop on the first unit
EXTEND_AT = 0.9           # at -90% (and pump base still holding) -> add 1 unit MARGIN only, stop room to -200%
MAX_STOP = 2.0            # never more than -200% of the first unit
DCA_ZONES = [0.9, 1.4]    # DCA add 1 after price reached -90%, add 2 after -140% (of first unit)
TP_STEP = 10.0            # every +1000% of total money used -> close 50% of what is left
MAX_UNITS_DCA = 4         # 1 entry + 1 stop-room margin + 2 DCA = max 4 units per trade (4% of wallet)

# ================= PUMP SIGNAL (strong pumps only, 1h candle) =================
VOL_MULT = 5.0            # hour volume >= 5x average of previous 24 hours
VOL_LOOKBACK = 24
BREAKOUT_LOOKBACK = 48    # close above highest high of previous 48 hours
MIN_CANDLE_GAIN = 0.05    # that hour closed at least +5%
MIN_24H_GAIN = 0.15       # and price is +15% or more vs 24 hours ago
MIN_CANDLE_QUOTE_VOL = 1_000_000

OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def find_signals(c):
    """returns (entry_index, pump_candle_index)"""
    sig = []
    start = max(VOL_LOOKBACK, BREAKOUT_LOOKBACK)
    for i in range(start, len(c) - 1):
        _, o, h, l, cl, qv = c[i]
        if o <= 0 or cl / o - 1 < MIN_CANDLE_GAIN or qv < MIN_CANDLE_QUOTE_VOL:
            continue
        if c[i - 24][4] <= 0 or cl / c[i - 24][4] - 1 < MIN_24H_GAIN:
            continue
        avg = sum(x[5] for x in c[i - VOL_LOOKBACK:i]) / VOL_LOOKBACK
        if avg <= 0 or qv < VOL_MULT * avg:
            continue
        if cl <= max(x[2] for x in c[i - BREAKOUT_LOOKBACK:i]):
            continue
        sig.append((i + 1, i))
    return sig


def simulate(c, ei, bi, lev, dca):
    """Everything in 'units' (1 unit = margin of the first entry). Returns pnl in units."""
    base = c[bi][1]                       # price where the pump started (pump candle open)
    e1 = c[ei][1] * (1 + SLIPPAGE)
    qty = lev / e1
    avg, M = e1, 1.0                      # avg entry, margin units used
    pnl = -lev * FEE_RATE
    stop = e1 * (1 - FIRST_STOP / lev)
    extended, adds, zone_hit, pending = False, 0, False, False
    k, Q0 = 1, None
    for j in range(ei, len(c)):
        _, o, h, l, cl, _ = c[j]
        # ---- DCA add placed at this candle's open (decided on previous close)
        if pending:
            px = o * (1 + SLIPPAGE)
            nq = lev / px
            avg = (qty * avg + nq * px) / (qty + nq)
            qty += nq
            M += 1
            pnl -= lev * FEE_RATE
            adds += 1
            pending, zone_hit = False, False
        prev_close = c[j - 1][4] if j > ei else c[ei][1]
        if dca and k == 1:
            # ---- stop room: at -90% add margin only (no size) if pump base still holding
            if not extended and l <= e1 * (1 - EXTEND_AT / lev) and prev_close > base:
                extended = True
                M += 1
                stop = e1 * (1 - MAX_STOP / lev)
            # ---- price reached the next DCA zone?
            if extended and adds < len(DCA_ZONES) and l <= e1 * (1 - DCA_ZONES[adds] / lev):
                zone_hit = True
        # ---- stop / liquidation
        if k == 1:
            liq = avg - (M - MMR * qty * avg) / qty
            level = max(stop, liq)
            if l <= level:
                if liq >= stop:          # liquidation comes first -> lose all margin in the trade
                    return {"exit": j, "pnl": pnl - M, "units": M, "adds": adds,
                            "ext": extended, "steps": 0, "end": "LIQUIDATED"}
                px = (min(level, o) if j > ei else level) * (1 - SLIPPAGE)
                part = max(qty * (px - avg), -M)
                return {"exit": j, "pnl": pnl + part - qty * px * FEE_RATE, "units": M,
                        "adds": adds, "ext": extended, "steps": 0, "end": "STOP"}
        else:
            if l <= stop:
                px = min(stop, o) * (1 - SLIPPAGE)
                pnl += qty * (px - avg) - qty * px * FEE_RATE
                return {"exit": j, "pnl": pnl, "units": M, "adds": adds,
                        "ext": extended, "steps": k - 1, "end": "STOP AFTER TP"}
        # ---- ladder take-profit (+1000% of total money used, then every +1000% again)
        Q = qty if k == 1 else Q0
        while h >= avg + k * TP_STEP * M / Q:
            if k == 1:
                Q0 = Q = qty
            px = avg + k * TP_STEP * M / Q
            close = qty * 0.5
            pnl += close * (px - avg) - close * px * FEE_RATE
            qty -= close
            stop = avg + (k - 1) * TP_STEP * M / Q     # 1st TP -> stop at avg entry (no loss)
            k += 1
        # ---- DCA only on a CONFIRMED bounce: green candle, closes above previous high,
        #      still above the pump base, still below our avg entry
        if (dca and k == 1 and zone_hit and j > ei and j + 1 < len(c)
                and cl > o and cl > c[j - 1][2] and cl > base and cl < avg):
            pending = True
    px = c[-1][4]
    pnl += qty * (px - avg) - qty * px * FEE_RATE
    return {"exit": len(c) - 1, "pnl": pnl, "units": M, "adds": adds,
            "ext": extended, "steps": k - 1, "end": "STILL OPEN"}


def coin_trades(sym, c, lev, dca):
    res, busy = [], -1
    for ei, bi in find_signals(c):
        if ei <= busy:
            continue
        r = simulate(c, ei, bi, lev, dca)
        busy = r["exit"]
        res.append({"sym": sym, "t_in": c[ei][0], "t_out": c[r["exit"]][0], "entry": c[ei][1], **r})
    return res


def run_wallet(trades, reserve_units):
    """Compounding: unit size = 1% of wallet at the moment the trade opens."""
    trades.sort(key=lambda x: x["t_in"])
    cash, locked, heap, taken, skipped, uid = START_BALANCE, 0.0, [], [], 0, 0
    peak, maxdd, month_end = START_BALANCE, 0.0, {}

    def settle(upto):
        nonlocal cash, locked, peak, maxdd
        while heap and heap[0][0] <= upto:
            t_out, _, tr, u = heapq.heappop(heap)
            locked -= reserve_units * u
            cash += reserve_units * u + tr["pnl"] * u
            tr["usd"] = tr["pnl"] * u
            eq = cash + locked
            peak = max(peak, eq)
            maxdd = max(maxdd, (peak - eq) / peak * 100 if peak > 0 else 0)
            month_end[ist(t_out)[:7]] = eq

    for tr in trades:
        settle(tr["t_in"])
        u = (cash + locked) * UNIT_PCT / 100
        if u < 1 or cash < reserve_units * u:
            skipped += 1
            continue
        cash -= reserve_units * u
        locked += reserve_units * u
        tr["unit_usd"] = u
        uid += 1
        heapq.heappush(heap, (tr["t_out"], uid, tr, u))
        taken.append(tr)
    settle(float("inf"))
    return cash, taken, skipped, maxdd, month_end


def main():
    if not os.path.isdir(CACHE_DIR) or len(os.listdir(CACHE_DIR)) < 50:
        print("Data not found. Run  python3 pump_backtest.py  first.")
        return
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - DAYS * 24 * HOUR_MS
    # one coin at a time -> low memory (small server friendly)
    combos = [(m, d, lev) for m, d in (("PLAIN", False), ("DCA", True)) for lev in LEVERAGES]
    all_trades = {cb: [] for cb in combos}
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
                all_trades[cb] += coin_trades(s, c, cb[2], cb[1])
        del c
        if n % 50 == 0:
            print(f"  checked {n}/{len(syms)}", flush=True)
    say(f"PUMP + DCA BACKTEST  {ist(start_ms)} -> {ist(end_ms)} IST   LONG only   coins: {ncoins}")
    say(f"Start ${START_BALANCE:.0f} | 1 unit = {UNIT_PCT}% of wallet (compounding) | "
        f"ladder: close 50% at every +1000%")
    summary = []
    for mode, dca in (("PLAIN", False), ("DCA", True)):
        for lev in LEVERAGES:
            allt = all_trades[(mode, dca, lev)]
            cash, taken, skipped, dd, months = run_wallet(allt, MAX_UNITS_DCA if dca else 1)
            tp = [t for t in taken if t["steps"] >= 1]
            liq = [t for t in taken if t["end"] == "LIQUIDATED"]
            st = [t for t in taken if t["end"] == "STOP"]
            summary.append((mode, lev, len(taken), len(tp), cash, dd))
            say("")
            say(f"========== {mode}  {lev}x ==========")
            say(f"Coins traded         : {len({t['sym'] for t in taken})}")
            say(f"Trades taken         : {len(taken)}   (skipped - no free balance: {skipped})")
            say(f"Hit +1000% (1st TP)  : {len(tp)}   win rate {len(tp) / max(1, len(taken)) * 100:.1f}%")
            say(f"Stop-loss            : {len(st)}")
            say(f"Liquidated           : {len(liq)}")
            if dca:
                say(f"Stop room used       : {sum(t['ext'] for t in taken)}")
                say(f"DCA 1 add / 2 adds   : {sum(t['adds'] == 1 for t in taken)} / "
                    f"{sum(t['adds'] == 2 for t in taken)}")
                dca_tr = [t for t in taken if t["adds"] > 0]
                say(f"  of DCA trades, reached TP: {sum(t['steps'] >= 1 for t in dca_tr)} / {len(dca_tr)}")
            say(f"FINAL BALANCE        : ${cash:,.2f}   ({(cash / START_BALANCE - 1) * 100:+.1f}%)")
            say(f"Max drawdown         : {dd:.1f}%")
            say("Balance at month end : " + "  ".join(f"{m}: ${v:,.0f}" for m, v in sorted(months.items())))
            say("Top 5 trades:")
            for t in sorted(taken, key=lambda t: t.get("usd", 0), reverse=True)[:5]:
                say(f"   {t['sym']:<16} {ist(t['t_in'])}  adds {t['adds']}  steps {t['steps']}  "
                    f"{t['end']:<13} ${t.get('usd', 0):,.2f}")
            with open(f"dca_trades_{mode}_{lev}x.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["coin", "entry_IST", "exit_IST", "entry_price", "unit_usd", "units_used",
                            "dca_adds", "stop_room", "tp_steps", "exit", "pnl_usd"])
                for t in taken:
                    w.writerow([t["sym"], ist(t["t_in"]), ist(t["t_out"]), t["entry"],
                                round(t["unit_usd"], 2), t["units"], t["adds"], t["ext"],
                                t["steps"], t["end"], round(t.get("usd", 0), 2)])
    say("")
    say("================ SUMMARY ================")
    say(f"{'mode':<6} {'lev':>4} {'trades':>7} {'TP hits':>8} {'final $':>12} {'max DD':>8}")
    for m, lev, n, tp, cash, dd in summary:
        say(f"{m:<6} {lev:>3}x {n:>7} {tp:>8} {cash:>12,.2f} {dd:>7.1f}%")
    with open("pump_dca_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say("Saved: pump_dca_result.txt and dca_trades_*.csv")


if __name__ == "__main__":
    main()
