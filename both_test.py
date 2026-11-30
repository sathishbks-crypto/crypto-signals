#!/usr/bin/env python3
"""
LONG + SHORT ladder test - Binance USDT-M futures BTCUSDT, last 365 days (every day).

Levels (frozen each day from the 05:30 IST opening price, no limit either way):
  Up   : +1%, +2%, +3% ...   price CROSSES UP through it   -> LONG
  Down : -1%, -2%, -3% ...   price CROSSES DOWN through it -> SHORT
  LONG  target = level + TP%, stop = level - SL%   (all % of the opening price)
  SHORT target = level - TP%, stop = level + SL%
  After a trade closes, the same level can trade again on its next cross.

Mode "all" (python3 both_test.py all): every level, up or down, trades both ways
  (cross up -> LONG, cross down -> SHORT).

Methods: TP/SL = 0.5/0.25, 0.75/0.5, 0.8/0.4, 2/1, 1.75/1
Money  : $1,000 wallet per method, $100 margin x 10x = $1,000 per trade.
Fees   : $1 per trade (Binance taker 0.05% in + 0.05% out).

Mode "alt": only one trade at a time; after a LONG closes the next
  trade must be a SHORT, after a SHORT closes the next must be a LONG.
Mode "split": python3 both_test.py split  (the earlier test, many trades at once)

Mode "flip": every level counts its own meetings: 1st LONG, 2nd SHORT,
  3rd LONG ... TP/SL 0.5/0.25, 0.75/0.5, 0.8/0.4.
Mode "alt": python3 both_test.py alt

Mode "one" (DEFAULT): like flip, but only ONE trade at a time; it runs until
  TP or SL (even into the next day); points met while busy are ignored.
Mode "flip": python3 both_test.py flip

Run:  python3 both_test.py        (one-at-a-time mode)
Report also saved to both_report.txt
"""
import json, sys, time, urllib.request
from datetime import datetime, timezone

SYMBOL = "BTCUSDT"
WALLET = 1000.0
MARGIN = 100.0
LEVERAGE = 10
NOTIONAL = MARGIN * LEVERAGE
FEE_PER_TRADE = NOTIONAL * 0.0005 * 2
DAYS_BACK = 365
METHODS = [(0.5, 0.25), (0.75, 0.5), (0.8, 0.4), (2.0, 1.0), (1.75, 1.0)]
FLIP_METHODS = [(0.5, 0.25), (0.75, 0.5), (0.8, 0.4)]     # TP, SL for flip mode
API = "https://fapi.binance.com/fapi/v1/klines"
DAY_MS = 86_400_000


def get(url):
    for i in range(5):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.load(r)
        except Exception:
            if i == 4:
                raise
            time.sleep(2 * (i + 1))


def minute_candles(day_ms):
    d = get(f"{API}?symbol={SYMBOL}&interval=1m&startTime={day_ms}&endTime={day_ms + DAY_MS - 1}&limit=1500")
    return [(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])) for k in d]


def money(x):
    x = round(x, 2) + 0.0
    return f"{x:+.2f}"


def build_levels(base, day_high, day_low, tp, sl, mode):
    """Each level: (key, side, entry, target, stop)."""
    up_n = max(1, int((day_high / base - 1) * 100) + 1)
    dn_n = max(1, int((1 - day_low / base) * 100) + 1)
    pct = [i for i in range(1, up_n + 1)] + [-i for i in range(1, dn_n + 1)]
    levels = []
    for p in pct:
        entry = base * (1 + p / 100)
        sides = ["LONG", "SHORT"] if mode == "all" else (["LONG"] if p > 0 else ["SHORT"])
        for side in sides:
            if side == "LONG":
                levels.append(((p, side), side, entry, base * (1 + (p + tp) / 100), base * (1 + (p - sl) / 100)))
            else:
                levels.append(((p, side), side, entry, base * (1 + (p - tp) / 100), base * (1 + (p + sl) / 100)))
    return levels


def pnl(side, entry, price):
    return NOTIONAL * (price / entry - 1) if side == "LONG" else NOTIONAL * (1 - price / entry)


def simulate(candles, base, tp, sl, mode):
    day_high = max(k[2] for k in candles)
    day_low = min(k[3] for k in candles)
    levels = build_levels(base, day_high, day_low, tp, sl, mode)
    open_tr, trades, max_open = {}, [], 0
    prev_close = base
    for (t, o, h, l, c) in candles:
        closed_now = set()
        # exits for trades opened in earlier minutes
        for key, tr in list(open_tr.items()):
            side, entry, tgt, stp = tr["side"], tr["entry"], tr["tp"], tr["sl"]
            if side == "LONG":
                hit_tp, hit_sl = h >= tgt, l <= stp
            else:
                hit_tp, hit_sl = l <= tgt, h >= stp
            if hit_tp or hit_sl:
                finish(tr, hit_tp, hit_sl)
                del open_tr[key]
                closed_now.add(key)
        # new entries on a cross in this minute
        for key, side, entry, tgt, stp in levels:
            if key in open_tr or key in closed_now:
                continue
            if side == "LONG" and prev_close < entry <= h:
                hit_tp, hit_sl = h >= tgt, c <= stp      # high comes after an up-cross
            elif side == "SHORT" and prev_close > entry >= l:
                hit_tp, hit_sl = l <= tgt, c >= stp      # low comes after a down-cross
            else:
                continue
            tr = {"side": side, "entry": entry, "tp": tgt, "sl": stp}
            trades.append(tr)
            if hit_tp or hit_sl:
                finish(tr, hit_tp, hit_sl)
            else:
                open_tr[key] = tr
        max_open = max(max_open, len(open_tr))
        prev_close = c
    last_close = candles[-1][4]
    for tr in open_tr.values():
        tr["result"] = "OPEN"
        tr["pnl"] = pnl(tr["side"], tr["entry"], last_close)
    return trades, max_open


def simulate_alt(candles, base, tp, sl, need):
    """ALTERNATE mode: only ONE trade at a time, and sides must alternate.
    After a LONG closes, the next trade must be a SHORT, and the reverse.
    `need` = side the next trade must be ("LONG"/"SHORT"), or None = either.
    It carries over from one day to the next. Returns (trades, max_open, need)."""
    day_high = max(k[2] for k in candles)
    day_low = min(k[3] for k in candles)
    levels = build_levels(base, day_high, day_low, tp, sl, "split")
    cur, trades = None, []
    prev_close = base
    for (t, o, h, l, c) in candles:
        closed_now = False
        if cur is not None:                       # exit check for the open trade
            if cur["side"] == "LONG":
                hit_tp, hit_sl = h >= cur["tp"], l <= cur["sl"]
            else:
                hit_tp, hit_sl = l <= cur["tp"], h >= cur["sl"]
            if hit_tp or hit_sl:
                finish(cur, hit_tp, hit_sl)
                need = "SHORT" if cur["side"] == "LONG" else "LONG"
                cur, closed_now = None, True
        if cur is None and not closed_now:        # look for ONE entry of the allowed side
            hits = []
            for key, side, entry, tgt, stp in levels:
                if need is not None and side != need:
                    continue
                if side == "LONG" and prev_close < entry <= h:
                    hits.append((entry - prev_close, side, entry, tgt, stp))
                elif side == "SHORT" and prev_close > entry >= l:
                    hits.append((prev_close - entry, side, entry, tgt, stp))
            if hits:
                hits.sort()                       # nearest level is crossed first
                _, side, entry, tgt, stp = hits[0]
                tr = {"side": side, "entry": entry, "tp": tgt, "sl": stp}
                trades.append(tr)
                if side == "LONG":
                    hit_tp, hit_sl = h >= tgt, c <= stp
                else:
                    hit_tp, hit_sl = l <= tgt, c >= stp
                if hit_tp or hit_sl:
                    finish(tr, hit_tp, hit_sl)
                    need = "SHORT" if side == "LONG" else "LONG"
                else:
                    cur = tr
        prev_close = c
    if cur is not None:                           # still open at day end -> closed at last price
        cur["result"] = "OPEN"
        cur["pnl"] = pnl(cur["side"], cur["entry"], candles[-1][4])
        need = "SHORT" if cur["side"] == "LONG" else "LONG"
    return trades, (1 if trades else 0), need


def simulate_flip(candles, base, tp, sl):
    """FLIP mode: levels +1%, +2% ... and -1%, -2% ... (no limit).
    Every time price MEETS a level (crosses it from either side), that level takes
    its next turn: 1st meeting LONG, 2nd SHORT, 3rd LONG, 4th SHORT ...
    Each level counts its own meetings. If that level already has an open trade on
    the same side, the turn is used up but no second trade is opened.
    TP/SL are % of the opening price, measured from the level."""
    day_high = max(k[2] for k in candles)
    day_low = min(k[3] for k in candles)
    up_n = max(1, int((day_high / base - 1) * 100) + 1)
    dn_n = max(1, int((1 - day_low / base) * 100) + 1)
    pcts = list(range(1, up_n + 1)) + [-i for i in range(1, dn_n + 1)]
    lv = {p: base * (1 + p / 100) for p in pcts}
    meets = {p: 0 for p in pcts}
    open_tr, trades, max_open = {}, [], 0          # key (p, side) -> trade
    prev_close = base
    for (t, o, h, l, c) in candles:
        closed_now = set()
        for key, tr in list(open_tr.items()):
            if tr["side"] == "LONG":
                hit_tp, hit_sl = h >= tr["tp"], l <= tr["sl"]
            else:
                hit_tp, hit_sl = l <= tr["tp"], h >= tr["sl"]
            if hit_tp or hit_sl:
                finish(tr, hit_tp, hit_sl)
                del open_tr[key]
                closed_now.add(key)
        for p in pcts:
            e = lv[p]
            if prev_close < e <= h:
                from_below = True
            elif prev_close > e >= l:
                from_below = False
            else:
                continue
            meets[p] += 1
            side = "LONG" if meets[p] % 2 == 1 else "SHORT"
            key = (p, side)
            if key in open_tr or key in closed_now:
                continue
            if side == "LONG":
                tgt, stp = base * (1 + (p + tp) / 100), base * (1 + (p - sl) / 100)
            else:
                tgt, stp = base * (1 + (p - tp) / 100), base * (1 + (p + sl) / 100)
            tr = {"side": side, "entry": e, "tp": tgt, "sl": stp}
            trades.append(tr)
            # inside the entry minute only the move AFTER the meeting counts:
            # met from below -> the high comes after; met from above -> the low comes after
            if from_below:
                hi_after, lo_after = h, min(e, c)
            else:
                hi_after, lo_after = max(e, c), l
            if side == "LONG":
                hit_tp, hit_sl = hi_after >= tgt, lo_after <= stp
            else:
                hit_tp, hit_sl = lo_after <= tgt, hi_after >= stp
            if hit_tp or hit_sl:
                finish(tr, hit_tp, hit_sl)
            else:
                open_tr[key] = tr
        max_open = max(max_open, len(open_tr))
        prev_close = c
    for tr in open_tr.values():
        tr["result"] = "OPEN"
        tr["pnl"] = pnl(tr["side"], tr["entry"], candles[-1][4])
    return trades, max_open


def after_close(state, tr):
    """Result-based next side (only when state["rule"] is set):
    rule "y"    : TP -> OTHER side next (follow the chart), SL -> SAME side again
    rule "wsls" : TP -> SAME side next, SL -> OTHER side"""
    if state is None or state.get("rule") not in ("wsls", "y"):
        return
    other = "SHORT" if tr["side"] == "LONG" else "LONG"
    won = tr["result"] == "TP"
    if state["rule"] == "y":
        state["next"] = other if won else tr["side"]
    else:
        state["next"] = tr["side"] if won else other


def simulate_one(candles, base, tp, sl, cur, state=None):
    """ONE-AT-A-TIME FLIP mode (default).
    Points: +1%, +2% ... and -1%, -2% ... of the day's opening price (no limit).
    - Only ONE trade at a time. While it runs (any number of hours, even into the
      next day) no other trade is taken and touches of points are ignored.
    - When free, the first point price meets gets a trade.
    - Each point alternates by the trades taken AT THAT POINT: first trade LONG,
      next trade there SHORT, then LONG ...  (counts restart each new day)
    `cur` = trade still running from the day before (or None).
    `state` = {"rule": "wsls", "next": side} -> WIN = same side again, LOSS = switch.
    `state` = dict -> ONE LONG/SHORT order shared by ALL points (carried day to day):
              after a LONG the next trade is always a SHORT, wherever it happens.
    Returns (trades CLOSED today, max_open, trade still running or None)."""
    day_high = max(k[2] for k in candles)
    day_low = min(k[3] for k in candles)
    up_n = max(1, int((day_high / base - 1) * 100) + 1)
    dn_n = max(1, int((1 - day_low / base) * 100) + 1)
    pcts = list(range(1, up_n + 1)) + [-i for i in range(1, dn_n + 1)]
    lv = {p: base * (1 + p / 100) for p in pcts}
    last_side = {}                                   # point -> side of last trade taken there
    closed = []
    prev_close = base
    for (t, o, h, l, c) in candles:
        if cur is not None:                          # busy: only check TP / SL
            if cur["side"] == "LONG":
                hit_tp, hit_sl = h >= cur["tp"], l <= cur["sl"]
            else:
                hit_tp, hit_sl = l <= cur["tp"], h >= cur["sl"]
            if hit_tp or hit_sl:
                finish(cur, hit_tp, hit_sl)
                cur["t_out"] = t
                after_close(state, cur)
                closed.append(cur)
                cur = None
            prev_close = c
            continue                                 # free again only from the next minute
        hits = []
        for p in pcts:
            e = lv[p]
            if prev_close < e <= h:
                hits.append((e - prev_close, p, True))
            elif prev_close > e >= l:
                hits.append((prev_close - e, p, False))
        if hits:
            hits.sort()                              # nearest point is met first
            _, p, from_below = hits[0]
            e = lv[p]
            if state is not None and state.get("rule") in ("wsls", "y"):
                side = state.get("next", "LONG")     # decided by the last result
            elif state is not None:                  # ONE order for all points
                side = "SHORT" if state.get("last") == "LONG" else "LONG"
                state["last"] = side
            else:                                    # each point its own order
                side = "SHORT" if last_side.get(p) == "LONG" else "LONG"
                last_side[p] = side
            if side == "LONG":
                tgt, stp = base * (1 + (p + tp) / 100), base * (1 + (p - sl) / 100)
            else:
                tgt, stp = base * (1 + (p - tp) / 100), base * (1 + (p + sl) / 100)
            tr = {"side": side, "entry": e, "tp": tgt, "sl": stp, "p": p, "t_in": t}
            if from_below:
                hi_after, lo_after = h, min(e, c)
            else:
                hi_after, lo_after = max(e, c), l
            if side == "LONG":
                hit_tp, hit_sl = hi_after >= tgt, lo_after <= stp
            else:
                hit_tp, hit_sl = lo_after <= tgt, hi_after >= stp
            if hit_tp or hit_sl:
                finish(tr, hit_tp, hit_sl)
                tr["t_out"] = t
                after_close(state, tr)
                closed.append(tr)
            else:
                cur = tr
        prev_close = c
    return closed, (1 if (closed or cur) else 0), cur


def finish(tr, hit_tp, hit_sl):
    if hit_tp and hit_sl:          # both inside one minute: order unknown -> count as loss
        tr["result"] = "BOTH"
        tr["pnl"] = pnl(tr["side"], tr["entry"], tr["sl"])
    elif hit_tp:
        tr["result"] = "TP"
        tr["pnl"] = pnl(tr["side"], tr["entry"], tr["tp"])
    else:
        tr["result"] = "SL"
        tr["pnl"] = pnl(tr["side"], tr["entry"], tr["sl"])


def main():
    global METHODS
    arg = sys.argv[1] if len(sys.argv) > 1 else "one"
    mode = arg if arg in ("all", "split", "alt", "flip", "one") else "one"
    if mode in ("flip", "one"):
        METHODS = FLIP_METHODS
    carry = {f"{tp:g}/{sl:g}": None for tp, sl in METHODS}
    need = {n: None for n in [f"{tp:g}/{sl:g}" for tp, sl in METHODS]}
    now = datetime.now(timezone.utc)
    end_ms = int(datetime(now.year, now.month, now.day, tzinfo=timezone.utc).timestamp() * 1000)
    start_ms = end_ms - DAYS_BACK * DAY_MS

    names = [f"{tp:g}/{sl:g}" for tp, sl in METHODS]
    st = {n: {"trades": 0, "TP": 0, "SL": 0, "BOTH": 0, "OPEN": 0, "long": 0.0, "short": 0.0,
              "nl": 0, "ns": 0, "max_open": 0, "max_day": None,
              "run": WALLET, "low": WALLET, "broke": None} for n in names}
    detail, warnings = [], []
    detail.append(f"{'Date':<11}{'Move%':>12} |" + "".join(f"{n:>10}" for n in names))

    for i in range(DAYS_BACK):
        day_ms = start_ms + i * DAY_MS
        d = datetime.fromtimestamp(day_ms / 1000, timezone.utc).date()
        candles = minute_candles(day_ms)
        if len(candles) != 1440:
            warnings.append(f"{d}: {len(candles)} of 1440 minutes")
            if not candles:
                continue
        base = candles[0][1]
        up = (max(k[2] for k in candles) / base - 1) * 100
        dn = (min(k[3] for k in candles) / base - 1) * 100
        row = []
        for (tp, sl), n in zip(METHODS, names):
            if mode == "one":
                trades, mo, carry[n] = simulate_one(candles, base, tp, sl, carry[n])
            elif mode == "flip":
                trades, mo = simulate_flip(candles, base, tp, sl)
            elif mode == "alt":
                trades, mo, need[n] = simulate_alt(candles, base, tp, sl, need[n])
            else:
                trades, mo = simulate(candles, base, tp, sl, mode)
            s = st[n]
            s["trades"] += len(trades)
            for t in trades:
                s[t["result"]] += 1
                if t["side"] == "LONG":
                    s["long"] += t["pnl"]; s["nl"] += 1
                else:
                    s["short"] += t["pnl"]; s["ns"] += 1
            if mo > s["max_open"]:
                s["max_open"], s["max_day"] = mo, d
            day_pl = sum(t["pnl"] for t in trades)
            s["run"] += day_pl - len(trades) * FEE_PER_TRADE
            s["low"] = min(s["low"], s["run"])
            if s["broke"] is None and s["run"] < MARGIN:
                s["broke"] = d
            row.append(day_pl)
        detail.append(f"{str(d):<11}{up:>+6.1f}{dn:>+6.1f} |" + "".join(f"{money(x):>10}" for x in row))
        if (i + 1) % 30 == 0 or i + 1 == DAYS_BACK:
            print(f"Checked {i + 1}/{DAYS_BACK} days...", flush=True)
    # a trade still running after the last day: value it at the last price
    if mode == "one":
        for n in names:
            tr = carry[n]
            if tr is not None:
                tr["result"] = "OPEN"
                tr["pnl"] = pnl(tr["side"], tr["entry"], candles[-1][4])
                s = st[n]
                s["trades"] += 1; s["OPEN"] += 1
                if tr["side"] == "LONG":
                    s["long"] += tr["pnl"]; s["nl"] += 1
                else:
                    s["short"] += tr["pnl"]; s["ns"] += 1
                s["run"] += tr["pnl"] - FEE_PER_TRADE
    print()

    first = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    last = datetime.fromtimestamp((end_ms - DAY_MS) / 1000, timezone.utc).date()
    rule = {"all": "every level both ways", "split": "+levels LONG / -levels SHORT",
            "alt": "1 at a time, LONG-SHORT alternate",
            "flip": "each level: LONG, SHORT, LONG...",
            "one": "1 at a time, each point LONG/SHORT"}[mode]
    s_out = []
    s_out.append(f"BTC {first} to {last} | all days | {rule}")
    s_out.append("$100 x 10x per trade | fee $1/trade | start wallet $1,000")
    s_out.append("")
    hdr = (f"{'TP/SL':<9}{'Trades':>7}{'Win%':>6}{'Long $':>9}{'Short $':>9}"
           f"{'No fee $':>10}{'Fees $':>8}{'Net $':>10}{'Wallet $':>11}")
    s_out.append(hdr)
    s_out.append("-" * len(hdr))
    max_open_all = []
    for n in names:
        s = st[n]
        assert s["TP"] + s["SL"] + s["BOTH"] + s["OPEN"] == s["trades"] == s["nl"] + s["ns"], "count mismatch"
        closed = s["TP"] + s["SL"] + s["BOTH"]
        win = s["TP"] / closed * 100 if closed else 0.0
        gross = s["long"] + s["short"]
        fees = s["trades"] * FEE_PER_TRADE
        net = gross - fees
        s_out.append(f"{n:<9}{s['trades']:>7}{win:>6.1f}{money(s['long']):>9}{money(s['short']):>9}"
                     f"{money(gross):>10}{-fees:>8.0f}{money(net):>10}{WALLET + net:>11,.2f}")
        max_open_all.append(s["max_open"])
    s_out.append("-" * len(hdr))
    broke = [n for n in names if st[n]["broke"]]
    if broke:
        s_out.append("WALLET RAN OUT (below $100, could not trade any more):")
        for n in broke:
            s_out.append(f"  {n:<9} on {st[n]['broke']}")
    s_out.append("Lowest wallet: " + ", ".join(f"{st[n]['low']:,.0f}" for n in names))
    ok = max(max_open_all) * MARGIN <= WALLET
    s_out.append(f"Max open together: {', '.join(map(str, max_open_all))}"
                 f"  -> {'wallet OK' if ok else 'WALLET TOO SMALL (margin > $1,000)'}")
    s_out.append("Data check: " + ("all days complete" if not warnings else f"{len(warnings)} day(s) incomplete"))

    full = s_out + ["", "=== DAY BY DAY (net P/L $, before fees) ==="] + detail
    if warnings:
        full += ["", "WARNINGS:"] + ["  " + w for w in warnings]
    with open("both_report.txt", "w") as f:
        f.write("\n".join(full) + "\n")
    print("\n".join(s_out))
    print("\n(Day-by-day details saved in both_report.txt)")


if __name__ == "__main__":
    main()
