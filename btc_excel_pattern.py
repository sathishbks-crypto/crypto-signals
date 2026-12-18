# BTC/USDT: monthly average price table (year x month), yearly % change, cycle view. Output: btc_pattern.xlsx
# Data: Binance public daily klines (2017-08 onward). Run on the server: python3 btc_excel_pattern.py
import sys, datetime as dt
import requests
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.chart import LineChart, Reference

SYM = "BTCUSDT"
URL = "https://api.binance.com/api/v3/klines"
MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
HEAD = PatternFill("solid", fgColor="1F4E79")
WHITE = Font(name="Arial", bold=True, color="FFFFFF")
BASE = Font(name="Arial")

def fetch_daily():
    rows, end = [], None
    for _ in range(12):                       # up to ~12000 days, more than enough
        p = {"symbol": SYM, "interval": "1d", "limit": 1000}
        if end: p["endTime"] = end
        data = requests.get(URL, params=p, timeout=30).json()
        if not data: break
        rows = data + rows
        end = data[0][0] - 1
    uniq = {r[0]: r for r in rows}
    return [uniq[k] for k in sorted(uniq)]

def build(daily):
    # monthly stats from daily candles: average of daily closes, month close, high, low
    m = {}
    for r in daily:
        d = dt.datetime.fromtimestamp(r[0] / 1000, dt.timezone.utc)
        key = (d.year, d.month)
        c, h, l = float(r[4]), float(r[2]), float(r[3])
        s = m.setdefault(key, {"sum": 0.0, "n": 0, "close": None, "high": 0.0, "low": 1e18})
        s["sum"] += c; s["n"] += 1; s["close"] = c
        s["high"] = max(s["high"], h); s["low"] = min(s["low"], l)
    for k in m:
        m[k]["avg"] = m[k]["sum"] / m[k]["n"]
    return m

def write(m, path):
    wb = Workbook()
    # Sheet 1: monthly list
    ws = wb.active; ws.title = "Monthly"
    hdr = ["Year", "Month", "Average price (USD)", "Month close", "Month high", "Month low"]
    ws.append(hdr)
    for k in sorted(m):
        s = m[k]
        ws.append([k[0], MONTHS[k[1]-1], round(s["avg"], 2), round(s["close"], 2), round(s["high"], 2), round(s["low"], 2)])
    style_header(ws, 6)
    for col, w in zip("ABCDEF", [8, 9, 20, 15, 15, 15]):
        ws.column_dimensions[col].width = w
    n = ws.max_row
    for row in ws.iter_rows(min_row=2, max_row=n):
        for c in row: c.font = BASE
        row[2].number_format = row[3].number_format = row[4].number_format = row[5].number_format = '#,##0.00'

    # Sheet 2: year x month matrix of average price, with yearly average and yearly % change
    ws2 = wb.create_sheet("Year x Month")
    ws2.append(["Year"] + MONTHS + ["Year average", "Yearly % change"])
    years = sorted({k[0] for k in m})
    for i, y in enumerate(years):
        r = i + 2
        vals = [round(m[(y, mo)]["avg"], 2) if (y, mo) in m else None for mo in range(1, 13)]
        ws2.append([y] + vals + [f"=AVERAGE(B{r}:M{r})", None])
        if i > 0:
            ws2.cell(row=r, column=15, value=f"=(N{r}-N{r-1})/N{r-1}")
            ws2.cell(row=r, column=15).number_format = '0.0%'
        for c in range(2, 15): ws2.cell(row=r, column=c).number_format = '#,##0'
    style_header(ws2, 14)
    ws2.column_dimensions["A"].width = 8
    for c in "BCDEFGHIJKLMNO": ws2.column_dimensions[c].width = 12
    for row in ws2.iter_rows(min_row=2, max_row=ws2.max_row):
        for c in row: c.font = BASE
    ws2.freeze_panes = "B2"

    # Sheet 3: cycle view - change over 2 and 3 years (from yearly averages)
    ws3 = wb.create_sheet("Cycles")
    ws3.append(["Year", "Year average", "Change vs 1 year before", "Change vs 2 years before", "Change vs 3 years before"])
    for i, y in enumerate(years):
        r = i + 2
        ws3.append([y, f"='Year x Month'!N{r}", None, None, None])
        for lag, col in ((1, 3), (2, 4), (3, 5)):
            if i >= lag:
                ws3.cell(row=r, column=col, value=f"=(B{r}-B{r-lag})/B{r-lag}")
                ws3.cell(row=r, column=col).number_format = '0.0%'
        ws3.cell(row=r, column=2).number_format = '#,##0'
    style_header(ws3, 5)
    for col, w in zip("ABCDE", [8, 16, 24, 24, 24]):
        ws3.column_dimensions[col].width = w
    for row in ws3.iter_rows(min_row=2, max_row=ws3.max_row):
        for c in row: c.font = BASE

    # Chart: monthly average line
    ch = LineChart()
    ch.title = "BTC monthly average price"
    ch.y_axis.title = "USD"; ch.x_axis.title = "Month"
    ch.height, ch.width = 9, 22
    data = Reference(wb["Monthly"], min_col=3, min_row=1, max_row=wb["Monthly"].max_row)
    ch.add_data(data, titles_from_data=True)
    ch.set_categories(Reference(wb["Monthly"], min_col=1, min_row=2, max_row=wb["Monthly"].max_row))
    ch.roundedCorners = False
    ch.legend = None
    ch.x_axis.delete = False; ch.y_axis.delete = False
    wb["Monthly"].add_chart(ch, "H2")

    wb.save(path)

def style_header(ws, ncols):
    for c in ws[1][:ncols]:
        c.font = WHITE; c.fill = HEAD
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    ws.row_dimensions[1].height = 30

def main():
    daily = fetch_daily()
    if len(daily) < 100:
        print("Not enough data. Check that the server can reach api.binance.com")
        return
    m = build(daily)
    write(m, "btc_pattern.xlsx")
    first = min(m); last = max(m)
    print(f"Months: {len(m)} | {first[0]}-{first[1]:02d} -> {last[0]}-{last[1]:02d}")
    print("Saved: btc_pattern.xlsx")

if __name__ == "__main__":
    main()
