#!/usr/bin/env python3
"""
NIFTY GAP + OPTION OI BACKTEST - last 2 years (each year shown separately)

    python3 nifty_gap_oi_backtest.py      (first run downloads ~500 NSE F&O bhavcopy files, 20-40 min)

What is used (free data):
 - Nifty 50 daily candles from Yahoo Finance (^NSEI). The 9:15 OPEN vs yesterday's CLOSE = the gap.
   (GIFT Nifty and the 9:00-9:08 pre-open are what predict this gap in real life. Their old data is
   not free, so the actual opening gap is used here.)
 - NSE F&O bhavcopy (end of day) for yesterday: Nifty options of the nearest weekly expiry ->
   PCR (put OI / call OI), biggest call OI strike (resistance), biggest put OI strike (support),
   and change in put OI vs call OI.

Trade (intraday, Nifty futures style): enter at 9:15 open, stop 0.4%, target 0.8% (index move),
otherwise close at 3:30 close. If stop and target are both touched the same day -> counted as stop.
Cost 0.05% per trade. Results shown as % index move and as Rs on Rs 2,00,000 traded value
(no leverage - futures leverage multiplies both profit and loss).

STRATEGIES compared:
 A  GAP + OI agree   : gap up >= 0.3% and PCR >= 1.0 and put OI added more than call OI -> LONG
                       gap down <= -0.3% and PCR <= 0.8 and call OI added more than put OI -> SHORT
 B  GAP + OI + room  : A, plus at least 0.8% room to the call wall (LONG) / put wall (SHORT)
 C  GAP FADE         : gap up >= 0.5% but PCR <= 0.8 (OI not supporting) -> SHORT
                       gap down <= -0.5% but PCR >= 1.2 -> LONG
 D  GAP only         : follow every gap >= 0.3% (for comparison)
 E  OI only          : PCR >= 1.2 -> LONG, PCR <= 0.7 -> SHORT (for comparison)
"""
import csv, io, json, os, time, zipfile, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
from nse_pump_backtest import candles

SL, TP, COST = 0.004, 0.008, 0.0005
CAPITAL = 200000.0
CACHE = "fo_oi"
IST = timezone(timedelta(hours=5, minutes=30))
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
       "Referer": "https://www.nseindia.com/", "Accept": "*/*"}
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def bhav_url(d):
    return ("https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_"
            f"{d.strftime('%Y%m%d')}_F_0000.csv.zip")


def fetch(url):
    last = None
    for a in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HDR), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:
            last = e
        time.sleep(3 * (a + 1))
    raise RuntimeError(f"{url} -> {last}")


def oi_summary(d):
    """Nifty option OI summary for trading day d (cached). None if no file."""
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, d.strftime("%Y%m%d") + ".json")
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    raw = fetch(bhav_url(d))
    time.sleep(0.5)
    if not raw:
        res = None
    else:
        z = zipfile.ZipFile(io.BytesIO(raw))
        text = z.read(z.namelist()[0]).decode("utf-8", "ignore")
        rows = [r for r in csv.DictReader(io.StringIO(text))
                if r.get("TckrSymb", "").strip() == "NIFTY" and r.get("OptnTp", "").strip() in ("CE", "PE")]
        res = None
        if rows:
            today = d.strftime("%Y-%m-%d")
            exps = sorted({r["XpryDt"].strip() for r in rows if r["XpryDt"].strip() > today})
            if exps:
                ex = exps[0]
                ce, pe, dce, dpe = {}, {}, 0.0, 0.0
                for r in rows:
                    if r["XpryDt"].strip() != ex:
                        continue
                    k = float(r["StrkPric"])
                    oi = float(r.get("OpnIntrst") or 0)
                    ch = float(r.get("ChngInOpnIntrst") or 0)
                    if r["OptnTp"].strip() == "CE":
                        ce[k] = ce.get(k, 0) + oi; dce += ch
                    else:
                        pe[k] = pe.get(k, 0) + oi; dpe += ch
                if ce and pe and sum(ce.values()) > 0:
                    res = {"pcr": sum(pe.values()) / sum(ce.values()),
                           "call_wall": max(ce, key=ce.get), "put_wall": max(pe, key=pe.get),
                           "d_ce": dce, "d_pe": dpe, "expiry": ex}
    with open(p, "w") as f:
        json.dump(res, f)
    return res


def strategies(gap, oi, o):
    """returns dict name -> side (1 long, -1 short, 0 none)"""
    pcr = oi["pcr"]
    bull_oi = pcr >= 1.0 and oi["d_pe"] > oi["d_ce"]
    bear_oi = pcr <= 0.8 and oi["d_ce"] > oi["d_pe"]
    a = 1 if (gap >= 0.003 and bull_oi) else (-1 if (gap <= -0.003 and bear_oi) else 0)
    b = a
    if a == 1 and oi["call_wall"] < o * 1.008:
        b = 0
    if a == -1 and oi["put_wall"] > o * 0.992:
        b = 0
    c = -1 if (gap >= 0.005 and pcr <= 0.8) else (1 if (gap <= -0.005 and pcr >= 1.2) else 0)
    d = 1 if gap >= 0.003 else (-1 if gap <= -0.003 else 0)
    e = 1 if pcr >= 1.2 else (-1 if pcr <= 0.7 else 0)
    return {"A GAP+OI agree": a, "B GAP+OI+room": b, "C GAP fade": c, "D GAP only": d, "E OI only": e}


def trade(side, o, h, l, cl):
    sl = o * (1 - side * SL)
    tp = o * (1 + side * TP)
    hit_sl = l <= sl if side == 1 else h >= sl
    hit_tp = h >= tp if side == 1 else l <= tp
    if hit_sl:
        return -SL - COST, "SL"
    if hit_tp:
        return TP - COST, "TP"
    return side * (cl / o - 1) - COST, "CLOSE"


def main():
    nifty = candles("^NSEI")
    now = time.time()
    rows = []
    print(f"Nifty days: {len(nifty)}. Downloading NSE F&O bhavcopy (cached after first run) ...", flush=True)
    done = 0
    for i in range(1, len(nifty)):
        t = nifty[i][0]
        if t < now - 2 * 365 * 86400:
            continue
        prev_day = datetime.fromtimestamp(nifty[i - 1][0], IST)
        try:
            oi = oi_summary(prev_day)
        except Exception as e:
            print("skip", prev_day.date(), e, flush=True)
            continue
        done += 1
        if done % 25 == 0:
            print(f"  {done} days done", flush=True)
        if not oi:
            continue
        _, o, h, l, cl, _ = nifty[i]
        pc = nifty[i - 1][4]
        gap = o / pc - 1
        year = "LAST YEAR" if t >= now - 365 * 86400 else "YEAR BEFORE"
        for name, side in strategies(gap, oi, o).items():
            if side:
                r, how = trade(side, o, h, l, cl)
                rows.append({"year": year, "strategy": name,
                             "date": datetime.fromtimestamp(t, IST).strftime("%Y-%m-%d"),
                             "side": "LONG" if side == 1 else "SHORT", "gap_pct": round(gap * 100, 2),
                             "pcr": round(oi["pcr"], 2), "result": how, "pct": r})
    if not rows:
        print("No data. If every bhavcopy download failed, send a photo of the messages above.")
        return
    say("")
    say("NIFTY GAP + OPTION OI BACKTEST | intraday | stop 0.4%  target 0.8% | Rs 2,00,000 per trade (no leverage)")
    say("")
    say(f"{'year':<12} {'strategy':<16} {'trades':>6} {'TP':>4} {'SL':>4} {'close':>5} {'win%':>6} "
        f"{'avg %':>7} {'total %':>8} {'P/L Rs':>10}")
    for year in ("YEAR BEFORE", "LAST YEAR"):
        for name in ("A GAP+OI agree", "B GAP+OI+room", "C GAP fade", "D GAP only", "E OI only"):
            g = [r for r in rows if r["year"] == year and r["strategy"] == name]
            if not g:
                say(f"{year:<12} {name:<16} {0:>6}")
                continue
            tot = sum(r["pct"] for r in g)
            wins = sum(r["pct"] > 0 for r in g)
            say(f"{year:<12} {name:<16} {len(g):>6} {sum(r['result'] == 'TP' for r in g):>4} "
                f"{sum(r['result'] == 'SL' for r in g):>4} {sum(r['result'] == 'CLOSE' for r in g):>5} "
                f"{wins / len(g) * 100:>5.1f}% {tot / len(g) * 100:>+6.3f}% {tot * 100:>+7.1f}% "
                f"{tot * CAPITAL:>10,.0f}")
        say("")
    with open("nifty_gap_oi_trades.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        for r in rows:
            r = dict(r, pct=round(r["pct"] * 100, 3))
            w.writerow(r)
    with open("nifty_gap_oi_result.txt", "w") as f:
        f.write("\n".join(OUT) + "\n")
    say("Saved: nifty_gap_oi_result.txt and nifty_gap_oi_trades.csv")


if __name__ == "__main__":
    main()
