"""Chứng khoán khung ngày: RSI 14 + EMA50, dừng lỗ đáy 10 phiên, chốt lời 3R. Chỉ quét các mã có kết quả tốt.

Luật mua: RSI14 lên trên 70 -> hồi xuống dưới 50 -> cắt lên lại 50, đồng thời giá đóng cửa cắt lên EMA50
(hai lần cắt lệch nhau tối đa 3 phiên). Mua ở giá mở cửa phiên kế tiếp. Dừng lỗ = đáy thấp nhất 10 phiên.
Chốt toàn bộ ở 3R. T+2: chưa bán được trước phiên thứ 3. Mỗi mã giữ 1 lệnh.
Kết quả % đã trừ phí + thuế khoảng 0,2% mỗi chiều. Lịch sử trước THEO_DOI_TU là backtest từ 2019.

Cách dùng: python scripts/vn1d.py <vn1d_status.csv> <vn1d_trades.csv>
"""
import csv, sys, time
from datetime import datetime, timezone, timedelta
import numpy as np, pandas as pd, requests

SYMBOLS = ["MSR", "MBB", "STB", "PVS", "HDB", "GVR", "PVT", "BID", "VCB", "HPG", "GAS"]
RSI_LEN, RSI_HIGH, EMA_LEN, WINDOW, SWING, TP_R, FEE, TPLUS = 14, 70, 50, 3, 10, 3, 0.002, 2
START = 1546300800                              # 01/01/2019
THEO_DOI_TU = pd.Timestamp("2026-12-03")
ENT = "https://services.entrade.com.vn/chart-api/v2/ohlcs/stock"
VN = timezone(timedelta(hours=7))


def daily(sym):
    for k in range(3):
        try:
            r = requests.get(ENT, params={"from": START, "to": int(time.time()), "symbol": sym, "resolution": "1D"}, timeout=60)
            r.raise_for_status()
            j = r.json()
            break
        except Exception:
            if k == 2:
                raise
            time.sleep(3)
    df = pd.DataFrame({k: j[k] for k in "tohlc"})
    df["t"] = pd.to_datetime(df.t, unit="s") + pd.Timedelta(hours=7)
    df = df.set_index("t").astype(float)
    df.index = df.index.normalize()
    now = datetime.now(VN)
    if len(df) and df.index[-1].date() == now.date() and (now.hour, now.minute) < (15, 5):
        df = df.iloc[:-1]                        # phiên hôm nay chưa đóng cửa
    return df


def scan(sym, df):
    o, h, l, c, idx = df.o.values, df.h.values, df.l.values, df.c.values, df.index
    d = df.c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / RSI_LEN, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / RSI_LEN, adjust=False).mean()
    r = (100 - 100 / (1 + up / dn)).values
    e = df.c.ewm(span=EMA_LEN, adjust=False).mean().values
    ec = np.r_[False, (c[1:] > e[1:]) & (c[:-1] <= e[:-1])]
    n, st, sig = len(c), 0, []
    for t in range(1, n):
        if st == 0 and r[t] > RSI_HIGH:
            st = 1
        elif st == 1 and r[t] < 50 and r[t - 1] >= 50:
            st = 2
        elif st == 2 and r[t] > 50 and r[t - 1] <= 50:
            st = 1 if r[t] > RSI_HIGH else 0
            cand = t if (c[t] > e[t] and ec[max(1, t - WINDOW):t + 1].any()) else None
            if cand is None:
                for k in range(t + 1, min(n, t + WINDOW + 1)):
                    if ec[k] and r[k] > 50:
                        cand = k
                        break
            if cand is not None:
                sig.append(cand)
    stage = {0: "Chờ RSI14 vượt 70", 1: "RSI14 đã trên 70, chờ hồi dưới 50",
             2: "RSI14 đã hồi dưới 50, chờ cắt lên 50 + giá cắt lên EMA50"}[st]
    last = n - 1
    trades, busy, live, open_pos = [], -1, None, None
    for s in sig:
        if s < busy:
            continue
        sl = l[max(0, s - SWING + 1):s + 1].min()
        if s == last:
            if c[s] - sl > c[s] * 0.001:
                live = dict(entry=c[s], sl=sl)
            break
        i = s + 1
        ent = o[i]
        risk = ent - sl
        if risk <= ent * 0.001:
            continue
        tp = ent + TP_R * risk
        res = None
        for j in range(i + TPLUS, n):
            if o[j] <= sl:
                res = ("Dừng lỗ (mở cửa thủng)", o[j], j); break
            if l[j] <= sl:
                res = ("Dừng lỗ", sl, j); break
            if o[j] >= tp:
                res = ("Chốt lời 3R (mở cửa vượt)", o[j], j); break
            if h[j] >= tp:
                res = ("Chốt lời 3R", tp, j); break
        if res is None:
            open_pos = dict(entry=ent, sl=sl, tp=tp, t=idx[i], days=last - i + 1)
            break
        kind, px, j = res
        busy = j
        trades.append(dict(ma=sym, ngay_mua=idx[i].strftime("%Y-%m-%d"), gia_mua=round(ent, 2), dung_lo=round(sl, 2),
                           chot_loi=round(tp, 2), ngay_ban=idx[j].strftime("%Y-%m-%d"), gia_ban=round(px, 2), ket_qua=kind,
                           so_phien=j - i + 1, lai_pct=round((px / ent - 1 - FEE * (1 + px / ent)) * 100, 2),
                           R=round((px - ent) / risk - FEE * (ent + px) / risk, 2),
                           nguon="Thực tế" if idx[i] >= THEO_DOI_TU else "Backtest", _j=j))

    price = c[last]
    row = dict(ma=sym, phien=idx[last].strftime("%Y-%m-%d"), gia=round(price, 2), rsi14=round(r[last], 1),
               ema50=round(e[last], 2), giai_doan=stage, gia_mua="", dung_lo="", dung_lo_pct="", chot_loi="",
               chot_loi_pct="", lai_hien_tai_pct="", ghi_chu="")
    pos = live or open_pos
    if live:
        row["trang_thai"] = "Mua mới"
        row["ghi_chu"] = "Tín hiệu phiên vừa đóng. Mua ở giá mở cửa phiên sau; % tính theo giá đóng cửa."
    elif open_pos:
        row["trang_thai"] = "Đang giữ"
        row["ghi_chu"] = f"Mua {open_pos['t']:%d/%m/%Y}, đã giữ {open_pos['days']} phiên."
    elif trades and trades[-1]["_j"] == last:
        t = trades[-1]
        row["trang_thai"] = "Thoát lệnh"
        row.update(gia_mua=t["gia_mua"], dung_lo=t["dung_lo"], chot_loi=t["chot_loi"], lai_hien_tai_pct=t["lai_pct"],
                   ghi_chu=f"{t['ket_qua']} ở giá {t['gia_ban']}.")
    else:
        row["trang_thai"] = "Chờ tín hiệu"
    if pos:
        ent, sl = pos["entry"], pos["sl"]
        tp = pos.get("tp", ent + TP_R * (ent - sl))
        row.update(gia_mua=round(ent, 2), dung_lo=round(sl, 2), dung_lo_pct=round((sl / ent - 1) * 100, 1),
                   chot_loi=round(tp, 2), chot_loi_pct=round((tp / ent - 1) * 100, 1),
                   lai_hien_tai_pct=round((price / ent - 1) * 100, 1))
    row["so_lenh"] = len(trades)
    row["ty_le_thang"] = round(sum(t["lai_pct"] > 0 for t in trades) / len(trades) * 100) if trades else ""
    row["lai_tb_pct"] = round(sum(t["lai_pct"] for t in trades) / len(trades), 1) if trades else ""
    return row, trades


def main(status_path, trades_path):
    rows, trades, fails = [], [], []
    for s in SYMBOLS:
        try:
            row, tr = scan(s, daily(s))
            rows.append(row)
            trades += tr
        except Exception as ex:
            fails.append(s)
            print(f"{s}: bỏ qua ({ex})", file=sys.stderr)
    if len(rows) < len(SYMBOLS) // 2:
        raise SystemExit("bỏ qua: không lấy được dữ liệu giá từ DNSE")
    cols = ["ma", "trang_thai", "giai_doan", "gia", "rsi14", "ema50", "gia_mua", "dung_lo", "dung_lo_pct", "chot_loi",
            "chot_loi_pct", "lai_hien_tai_pct", "so_lenh", "ty_le_thang", "lai_tb_pct", "phien", "ghi_chu"]
    with open(status_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(rows)
    trades.sort(key=lambda t: t["ngay_mua"])
    tcols = ["ma", "ngay_mua", "gia_mua", "dung_lo", "chot_loi", "ngay_ban", "gia_ban", "ket_qua", "so_phien", "lai_pct", "R", "nguon"]
    with open(trades_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, tcols, extrasaction="ignore")
        w.writeheader()
        w.writerows(trades)
    print(f"CK ngày: {len(rows)} mã, {len(trades)} lệnh đã đóng" + (f"; lỗi: {', '.join(fails)}" if fails else ""))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
