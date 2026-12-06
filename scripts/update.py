#!/usr/bin/env python3
"""Cập nhật data/breadth.csv mỗi ngày từ bộ lọc TradingView (thị trường Việt Nam).

Chạy thử không ghi file:   python scripts/update.py --dry
Ép chạy cả cuối tuần:      python scripts/update.py --force
Chỉ lấy giá đóng cửa:      python scripts/update.py --prices   (chỉ ghi data/prices.json, không đụng breadth.csv)
"""
import csv, json, os, sys, datetime as dt, urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV, STATE, CFG, PRICES = (os.path.join(ROOT, p) for p in ("data/breadth.csv", "data/state.json", "config.json", "data/prices.json"))
NEAR = 0.15  # ngưỡng "gần đỉnh/gần đáy" = 15%
# grp, grp_n: nhóm Bluechip+Midcap+Smallcap trên MA200 (đang nạp từ file, chưa tự động)
FIELDS = ["date", "ma20", "ma50", "ma200", "high", "low", "total", "grp", "grp_n"]
# Tên cột của bộ lọc TradingView. Nếu TradingView đổi tên, chỉ cần sửa ở đây.
COLS = ["name", "exchange", "type", "typespecs", "close", "high", "low",
        "SMA20", "SMA50", "SMA200", "price_52_week_high", "price_52_week_low", "volume"]


def post(body):
    req = urllib.request.Request("https://scanner.tradingview.com/vietnam/scan",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def fetch():
    body = {"markets": ["vietnam"], "symbols": {"query": {"types": []}, "tickers": []},
            "options": {"lang": "en"}, "columns": COLS, "range": [0, 4000]}
    return [dict(zip(COLS, x["d"])) for x in post(body)["data"]]


def num(*v):
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)


def count(rows, exchanges, near=NEAR):
    st = [r for r in rows if r["type"] == "stock" and "common" in (r["typespecs"] or []) and r["exchange"] in exchanges]
    out = dict(ma20=0, ma50=0, ma200=0, high=0, low=0)
    for r in st:
        for k, f in (("ma20", "SMA20"), ("ma50", "SMA50"), ("ma200", "SMA200")):
            if num(r["close"], r[f]) and r["close"] > r[f]:
                out[k] += 1
        # Gần đỉnh 52 tuần: giá đóng cửa cách đỉnh 0-15%. Gần đáy 52 tuần: giá cao hơn đáy 0-15%.
        if num(r["close"], r["price_52_week_high"]) and r["close"] >= r["price_52_week_high"] * (1 - near) - 1e-9:
            out["high"] += 1
        if num(r["close"], r["price_52_week_low"]) and r["close"] <= r["price_52_week_low"] * (1 + near) + 1e-9:
            out["low"] += 1
    return st, out


def prices_of(st):
    """Giá đóng cửa của từng cổ phiếu thường (đơn vị đồng, như TradingView), để nhật ký trading tự điền giá hiện tại."""
    out = {}
    for r in st:
        if r["name"] and num(r["close"]) and r["close"] > 0:
            c = r["close"]
            out[str(r["name"]).upper()] = int(c) if float(c).is_integer() else round(c, 2)
    return out


def main():
    dry, force, only_prices = "--dry" in sys.argv, "--force" in sys.argv, "--prices" in sys.argv
    cfg = json.load(open(CFG))
    today = dt.datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
    if today.weekday() >= 5 and not force and not dry and not only_prices:
        print("Cuối tuần, bỏ qua."); return
    rows = fetch()
    st, out = count(rows, cfg["exchanges"])
    if len(st) < 500:
        sys.exit(f"Chỉ lọc được {len(st)} cổ phiếu thường, quá ít, có thể TradingView đã đổi dữ liệu. Dừng để không ghi số sai.")
    total = len(st) if cfg["total"] == "auto" else int(cfg["total"])
    sig = [round(sum(r["close"] for r in st if num(r["close"])), 2), round(sum(r["volume"] for r in st if num(r["volume"])))]
    print(f"{today}: {len(st)} cổ phiếu thường lọc được (mẫu số dùng: {total}) ->", out)
    if dry:
        print("Đối chiếu nhiều ngưỡng (để so với bộ lọc TradingView có sẵn 0-10% và 0-20%):")
        for n in (0.10, 0.15, 0.20):
            o = count(rows, cfg["exchanges"], n)[1]
            print(f"  trong {int(n * 100)}%: gần đỉnh {o['high']}, gần đáy {o['low']}")
        pr = prices_of(st)
        print(f"Giá đóng cửa ({len(pr)} mã), mẫu để so với TradingView:", {k: pr.get(k) for k in ("VCB", "HPG", "FPT", "VIC", "SSI")})
        print("Chế độ thử, không ghi file. So các số trên với bộ lọc TradingView của bạn."); return
    if only_prices:
        pr = prices_of(st)
        with open(PRICES, "w", encoding="utf-8") as f:
            json.dump({"date": today.isoformat(), "prices": dict(sorted(pr.items()))}, f, separators=(",", ":"))
        print(f"Đã ghi {len(pr)} giá đóng cửa vào", PRICES, "(không đụng breadth.csv)"); return
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    if state.get("sig") == sig and not force:
        print("Dữ liệu y hệt phiên trước (ngày nghỉ lễ), bỏ qua."); return
    data = {}
    for r in csv.DictReader(open(CSV)):
        data[r["date"]] = r
    data[today.isoformat()] = {"date": today.isoformat(), **{k: str(v) for k, v in out.items()}, "total": str(total)}
    with open(CSV, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n"); w.writeheader()
        for d in sorted(data):
            w.writerow({k: data[d].get(k, "") for k in FIELDS})
    pr = prices_of(st)
    with open(PRICES, "w", encoding="utf-8") as f:
        json.dump({"date": today.isoformat(), "prices": dict(sorted(pr.items()))}, f, separators=(",", ":"))
    json.dump({"sig": sig, "date": today.isoformat()}, open(STATE, "w"))
    print("Đã ghi", CSV, "và", PRICES)


if __name__ == "__main__":
    main()
