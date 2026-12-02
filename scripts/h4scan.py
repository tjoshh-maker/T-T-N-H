"""Bộ quét khung H4: RSI + EMA50, dừng lỗ đáy 10 nến, chốt lời 5R. Dùng cho Vàng (PAXG, RSI 21) và BNB (RSI 14).

Luật mua: RSI lên trên 70 -> hồi xuống dưới 50 -> cắt lên lại 50, đồng thời giá đóng cửa
cắt lên EMA50 (hai lần cắt lệch nhau tối đa 3 nến). Vào lệnh ở giá mở nến H4 kế tiếp.
Dừng lỗ = đáy thấp nhất 10 nến tính tới nến tín hiệu. Chốt toàn bộ ở 5R. Mỗi lúc giữ 1 lệnh.
R đã trừ phí 0,05% mỗi chiều. Lịch sử từ 2023 là backtest, từ ngày THEO_DOI_TU là theo dõi thật.

Cách dùng: python scripts/h4scan.py <status.csv> <trades.csv> [MÃ] [CHU_KỲ_RSI] [NGÀY_BẮT_ĐẦU] [TÊN]
  ví dụ:   python scripts/h4scan.py gold_status.csv gold_trades.csv PAXGUSDT 21 2023-01-01 "PAXG (vàng)"
"""
import csv, sys, time
import pandas as pd
import requests

SYMBOL, RSI_LEN, START, NAME = "PAXGUSDT", 21, "2023-01-01", "PAXG (vàng)"   # mặc định; run.py truyền tham số
RSI_HIGH, EMA_LEN, WINDOW, SWING, TP_R, FEE = 70, 50, 3, 10, 5, 0.0005
THEO_DOI_TU = pd.Timestamp("2026-12-02")       # trước ngày này là kết quả backtest
VN = pd.Timedelta(hours=7)


def klines():
    url = "https://data-api.binance.vision/api/v3/klines"
    st, rows = int(pd.Timestamp(START, tz="UTC").timestamp() * 1000), []
    while True:
        r = requests.get(url, params=dict(symbol=SYMBOL, interval="4h", startTime=st, limit=1000), timeout=30)
        r.raise_for_status()
        part = r.json()
        if not part:
            break
        rows += part
        st = part[-1][0] + 1
        if len(part) < 1000:
            break
    df = pd.DataFrame(rows).iloc[:, :7]
    df.columns = ["t", "o", "h", "l", "c", "v", "ct"]
    df = df[df.ct < time.time() * 1000]                # bỏ nến chưa đóng
    df["t"] = pd.to_datetime(df.t, unit="ms")
    df = df.set_index("t")[["o", "h", "l", "c"]].astype(float)
    if len(df) < 500:
        raise SystemExit(f"bỏ qua: không lấy được đủ dữ liệu giá {SYMBOL}")
    return df


def indicators(df):
    d = df.c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / RSI_LEN, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / RSI_LEN, adjust=False).mean()
    df["rsi"] = 100 - 100 / (1 + up / dn)
    df["ema"] = df.c.ewm(span=EMA_LEN, adjust=False).mean()
    df["ecross"] = (df.c > df.ema) & (df.c.shift() <= df.ema.shift())
    return df


def signals(df):
    r, c, e, ec = df.rsi.values, df.c.values, df.ema.values, df.ecross.values
    st, sig, n = 0, [], len(df)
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
    rn = f"RSI{RSI_LEN}"
    stage = {0: f"Chờ {rn} vượt 70",
             1: f"{rn} đã trên 70, chờ hồi xuống dưới 50",
             2: f"{rn} đã hồi dưới 50, chờ cắt lên 50 + giá cắt lên EMA50"}[st]
    return sig, stage


def vn(ts):
    return (ts + VN).strftime("%Y-%m-%d %H:%M")


def main(status_path, trades_path):
    df = indicators(klines())
    o, h, l, c, idx = df.o.values, df.h.values, df.l.values, df.c.values, df.index
    last = len(df) - 1
    sig, stage = signals(df)
    trades, busy, live_signal, open_pos = [], -1, None, None
    for s in sig:
        if s < busy:
            continue
        sl = l[max(0, s - SWING + 1):s + 1].min()
        if s == last:                                  # tín hiệu ở nến vừa đóng: chưa có nến vào lệnh
            ent = c[s]
            if ent - sl > ent * 0.001:
                live_signal = dict(entry=ent, sl=sl, tp=ent + TP_R * (ent - sl), t=idx[s] + pd.Timedelta(hours=4))
            break
        i = s + 1
        ent = o[i]
        risk = ent - sl
        if risk <= ent * 0.001:
            continue
        tp = ent + TP_R * risk
        res = None
        for j in range(i, len(df)):
            if l[j] <= sl:
                res = ("Dừng lỗ", sl, j)
                break
            if h[j] >= tp:
                res = ("Chốt lời 5R", tp, j)
                break
        if res is None:
            open_pos = dict(entry=ent, sl=sl, tp=tp, t=idx[i], bars=last - i + 1)
            break
        kind, px, j = res
        busy = j
        R = (px - ent) / risk - FEE * (ent + px) / risk
        trades.append(dict(ngay_vao=vn(idx[i]), gia_vao=round(ent, 2), dung_lo=round(sl, 2), chot_loi=round(tp, 2),
                           ngay_thoat=vn(idx[j]), gia_thoat=round(px, 2), ket_qua=kind, so_nen=j - i + 1,
                           R=round(R, 2), lai_pct=round((px / ent - 1) * 100, 2),
                           nguon="Thực tế" if idx[i] >= THEO_DOI_TU else "Backtest", _j=j))

    price, row = c[last], dict(coin=NAME, gia_hien_tai=round(c[last], 2), rsi_len=RSI_LEN, rsi=round(df.rsi.iloc[-1], 1),
                                ema50=round(df.ema.iloc[-1], 2), giai_doan=stage, nen_dong_luc=vn(idx[last] + pd.Timedelta(hours=4)),
                                nen_tiep_luc=vn(idx[last] + pd.Timedelta(hours=8)),
                                gia_vao="", dung_lo="", chot_loi_5R="", R_hien_tai="", rui_ro_pct="", ghi_chu="")
    pos = live_signal or open_pos
    if live_signal:
        row["trang_thai"] = "Mua mới"
        row["ghi_chu"] = "Tín hiệu ở nến vừa đóng. Giá vào là giá mở nến kế tiếp (ước tính bằng giá đóng)."
    elif open_pos:
        row["trang_thai"] = "Đang giữ"
        row["ghi_chu"] = f"Vào lệnh {vn(open_pos['t'])}, đã giữ {open_pos['bars']} nến H4."
    elif trades and trades[-1]["_j"] == last:
        row["trang_thai"] = "Thoát lệnh"
        t = trades[-1]
        row.update(gia_vao=t["gia_vao"], dung_lo=t["dung_lo"], chot_loi_5R=t["chot_loi"], R_hien_tai=t["R"],
                   ghi_chu=f"{t['ket_qua']} ở nến vừa đóng, giá {t['gia_thoat']}.")
    else:
        row["trang_thai"] = "Chờ tín hiệu"
    if pos:
        risk = pos["entry"] - pos["sl"]
        row.update(gia_vao=round(pos["entry"], 2), dung_lo=round(pos["sl"], 2), chot_loi_5R=round(pos["tp"], 2),
                   rui_ro_pct=round(risk / pos["entry"] * 100, 2),
                   R_hien_tai=round((price - pos["entry"]) / risk, 2))
    w = sum(t["R"] for t in trades)
    row["tong_R"] = round(w, 1)
    row["so_lenh"] = len(trades)
    row["ty_le_thang"] = round(sum(t["R"] > 0 for t in trades) / len(trades) * 100, 1) if trades else ""

    cols = ["coin", "trang_thai", "giai_doan", "gia_hien_tai", "rsi_len", "rsi", "ema50", "gia_vao", "dung_lo", "chot_loi_5R",
            "R_hien_tai", "rui_ro_pct", "so_lenh", "ty_le_thang", "tong_R", "nen_dong_luc", "nen_tiep_luc", "ghi_chu"]
    with open(status_path, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, cols)
        wr.writeheader()
        wr.writerow({k: row.get(k, "") for k in cols})
    tcols = ["ngay_vao", "gia_vao", "dung_lo", "chot_loi", "ngay_thoat", "gia_thoat", "ket_qua", "so_nen", "R", "lai_pct", "nguon"]
    with open(trades_path, "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, tcols, extrasaction="ignore")
        wr.writeheader()
        wr.writerows(trades)
    print(f"{NAME} H4: {row['trang_thai']} | {stage} | {len(trades)} lệnh đã đóng, tổng {w:.1f}R")


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) > 2: SYMBOL = a[2]
    if len(a) > 3: RSI_LEN = int(a[3])
    if len(a) > 4: START = a[4]
    if len(a) > 5: NAME = a[5]
    main(a[0], a[1])
