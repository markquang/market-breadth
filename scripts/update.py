#!/usr/bin/env python3
"""Cập nhật data/breadth.csv mỗi ngày từ bộ lọc TradingView (thị trường Việt Nam).

Chạy thử không ghi file:   python scripts/update.py --dry
Ép chạy cả cuối tuần:      python scripts/update.py --force
Chỉ lấy giá đóng cửa:      python scripts/update.py --prices   (chỉ ghi data/prices.json, không đụng breadth.csv)
Gắn ngày thủ công:         python scripts/update.py --date 2026-12-04   (dùng khi chạy bù vào cuối tuần)
Chỉ in số nhóm chỉ số:     python scripts/update.py --dry   (có in số mã của VN30, VNMIDCAP, VNSMALLCAP)
"""
import csv, json, os, re, sys, datetime as dt, urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV, STATE, CFG, PRICES, MA, VNI = (os.path.join(ROOT, p) for p in (
    "data/breadth.csv", "data/state.json", "config.json", "data/prices.json", "data/ma.json", "data/vnindex.csv"))
NEAR = 0.15  # ngưỡng "gần đỉnh/gần đáy" = 15%
# grp, grp_n: nhóm Bluechip+Midcap+Smallcap (VN30 + VNMIDCAP + VNSMALLCAP) có giá trên MA200 / số mã của nhóm
FIELDS = ["date", "ma20", "ma50", "ma200", "high", "low", "total", "grp", "grp_n"]
# Tên cột của bộ lọc TradingView. Nếu TradingView đổi tên, chỉ cần sửa ở đây.
COLS = ["name", "exchange", "type", "typespecs", "close", "high", "low",
        "SMA10", "SMA20", "SMA50", "SMA200", "price_52_week_high", "price_52_week_low", "volume"]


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


# Ba chỉ số tạo nên nhóm. Mỗi chỉ số thử vài cách gọi, vì không chắc TradingView dùng cách nào.
GROUP_INDEXES = ["VN30", "VNMIDCAP", "VNSMALLCAP"]


def index_members(name):
    """Danh sách mã thuộc một chỉ số, hoặc None nếu TradingView không trả về."""
    for tag in (f"SYML:HOSE;{name}", f"SYML:HNX;{name}"):
        try:
            body = {"markets": ["vietnam"], "symbols": {"query": {"types": []}, "tickers": [], "symbolset": [tag]},
                    "options": {"lang": "en"}, "columns": ["name"], "range": [0, 1000]}
            names = {str(x["d"][0]).upper() for x in post(body)["data"]}
            if 5 <= len(names) <= 800:  # nếu bộ lọc bị bỏ qua, sẽ trả về cả thị trường (>1000 mã)
                return names
        except Exception as e:  # noqa: BLE001
            print(f"  {name}: cách gọi {tag} lỗi: {e}")
    return None


def group_count(st):
    """(số mã nhóm trên MA200, số mã của nhóm) hoặc None nếu không lấy được thành phần chỉ số."""
    members, info = set(), []
    for n in GROUP_INDEXES:
        m = index_members(n)
        info.append(f"{n}={len(m) if m else 'KHÔNG LẤY ĐƯỢC'}")
        if not m:
            print("Nhóm chỉ số:", ", ".join(info), "-> bỏ qua cột nhóm hôm nay để không ghi số sai.")
            return None
        members |= m
    grp = [r for r in st if str(r["name"]).upper() in members]
    above = sum(1 for r in grp if num(r["close"], r["SMA200"]) and r["close"] > r["SMA200"])
    print("Nhóm chỉ số:", ", ".join(info), f"-> gộp {len(members)} mã, có dữ liệu {len(grp)} mã, trên MA200: {above}")
    if len(grp) < 100:
        print("Quá ít mã khớp, bỏ qua cột nhóm hôm nay.")
        return None
    return above, len(grp)


def num(*v):
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)


def _rank(r):
    """Càng nhỏ càng được giữ: bản có giá > bản không có giá; sàn HOSE (sàn mới) > sàn khác; khối lượng lớn hơn."""
    ok = num(r["close"]) and r["close"] > 0
    return (0 if ok else 1, 0 if r["exchange"] == "HOSE" else 1, -(r["volume"] if num(r["volume"]) else 0))


def dedupe_stocks(rows, exchanges):
    """Cổ phiếu (type=stock, thuộc các sàn trong config), mỗi mã chỉ một dòng.

    Từ 28/12/2026 toàn bộ mã HNX chuyển sang HOSE. Một thời gian TradingView trả cả bản HNX cũ (đứng yên ở giá phiên
    23/12) lẫn bản HOSE mới cho cùng một mã. Giữ bản HOSE; mã nào chỉ có một bản thì giữ nguyên bản đó."""
    groups, order = {}, []
    for r in rows:
        if r["type"] != "stock" or r["exchange"] not in exchanges:
            continue
        if not r["name"]:
            order.append(r)
            continue
        k = str(r["name"]).upper()
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(r)
    out = []
    for k in order:
        if isinstance(k, dict):
            out.append(k)
            continue
        g = groups[k]
        best = min(g, key=_rank)
        if len(g) > 1 and "common" not in (best["typespecs"] or []) and any("common" in (x["typespecs"] or []) for x in g):
            best = dict(best, typespecs=list(best["typespecs"] or []) + ["common"])
        out.append(best)
    return out


def diagnose(rows, exchanges, today):
    """Số liệu chẩn đoán ghi vào data/diag.json: bao nhiêu mã bị trùng, bao nhiêu mã chỉ còn bản HNX."""
    allst = [r for r in rows if r["type"] == "stock" and r["exchange"] in exchanges]
    kept = dedupe_stocks(rows, exchanges)
    by, kept_by = {}, {}
    for r in allst:
        by[r["exchange"]] = by.get(r["exchange"], 0) + 1
    for r in kept:
        kept_by[r["exchange"]] = kept_by.get(r["exchange"], 0) + 1
    groups = {}
    for r in allst:
        if r["name"]:
            groups.setdefault(str(r["name"]).upper(), []).append(r)
    dups = []
    for k in sorted(groups):
        g = groups[k]
        if len(g) < 2:
            continue
        best = min(g, key=_rank)
        others = [x for x in g if x is not best]
        dups.append({"s": k, "k": best["exchange"], "pk": best["close"], "d": [x["exchange"] for x in others],
                     "pd": [x["close"] for x in others]})
    hnx_only = sorted(str(r["name"]).upper() for r in kept if r["exchange"] == "HNX" and r["name"])
    return {"date": today, "rows": len(allst), "unique": len(kept), "dup_tickers": len(dups),
            "rows_by_exchange": dict(sorted(by.items())), "kept_by_exchange": dict(sorted(kept_by.items())),
            "hnx_only_count": len(hnx_only), "hnx_only": hnx_only[:600], "dups": dups[:600]}


def count(rows, exchanges, near=NEAR):
    st = [r for r in dedupe_stocks(rows, exchanges) if "common" in (r["typespecs"] or [])]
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


def write_ma(st, day):
    """data/ma.json cho bảng "Việc cần làm hôm nay" của nhật ký trading.

    ma: mã -> [MA10, MA20]; days: các phiên gần nhất (để đếm số phiên đã giữ); old: mã TradingView chỉ còn bản HNX, giá cũ."""
    ma = {str(r["name"]).upper(): [round(r[k], 2) if num(r[k]) else None for k in ("SMA10", "SMA20")]
          for r in st if r["name"] and (num(r["SMA10"]) or num(r["SMA20"]))}
    days = {day}
    for path in (CSV, VNI):
        if os.path.exists(path):
            days |= {r["date"] for r in csv.DictReader(open(path)) if r["date"] <= day}
    old = sorted(str(r["name"]).upper() for r in st if r["exchange"] == "HNX" and r["name"])
    with open(MA, "w", encoding="utf-8") as f:
        json.dump({"date": day, "days": sorted(days)[-250:], "old": old, "ma": dict(sorted(ma.items()))}, f, separators=(",", ":"))
    print(f"Đã ghi MA10, MA20 của {len(ma)} mã vào", MA)


def main():
    dry, force, only_prices = "--dry" in sys.argv, "--force" in sys.argv, "--prices" in sys.argv
    cfg = json.load(open(CFG))
    today = dt.datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
    given = os.environ.get("UPDATE_DATE", "").strip()
    if "--date" in sys.argv and sys.argv.index("--date") + 1 < len(sys.argv):
        given = sys.argv[sys.argv.index("--date") + 1]
    if given:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", given):
            sys.exit(f"Ngày '{given}' sai định dạng, cần dạng 2026-12-04.")
        today = dt.date.fromisoformat(given)
        print(f"Gắn ngày thủ công: {today} (dữ liệu là giá chốt phiên gần nhất của TradingView)")
    if today.weekday() >= 5 and not force and not dry and not only_prices and not given:
        print("Cuối tuần, bỏ qua."); return
    rows = fetch()
    st, out = count(rows, cfg["exchanges"])
    if len(st) < 500:
        sys.exit(f"Chỉ lọc được {len(st)} cổ phiếu thường, quá ít, có thể TradingView đã đổi dữ liệu. Dừng để không ghi số sai.")
    total = len(st) if cfg["total"] == "auto" else int(cfg["total"])
    sig = [round(sum(r["close"] for r in st if num(r["close"])), 2), round(sum(r["volume"] for r in st if num(r["volume"])))]
    print(f"{today}: {len(st)} cổ phiếu thường lọc được (mẫu số dùng: {total}) ->", out)
    dg = diagnose(rows, cfg["exchanges"], today.isoformat())
    print(f"Gộp mã trùng: {dg['rows']} dòng -> {dg['unique']} mã ({dg['dup_tickers']} mã có 2 bản, giữ bản HOSE). "
          f"Dòng theo sàn: {dg['rows_by_exchange']}. Mã chỉ còn bản HNX (chưa có bản HOSE): {dg['hnx_only_count']}.")
    if dry:
        print("Đối chiếu nhiều ngưỡng (để so với bộ lọc TradingView có sẵn 0-10% và 0-20%):")
        for n in (0.10, 0.15, 0.20):
            o = count(rows, cfg["exchanges"], n)[1]
            print(f"  trong {int(n * 100)}%: gần đỉnh {o['high']}, gần đáy {o['low']}")
        pr = prices_of(st)
        print(f"Giá đóng cửa ({len(pr)} mã), mẫu để so với TradingView:", {k: pr.get(k) for k in ("VCB", "HPG", "FPT", "VIC", "SSI")})
        print("Thử lấy nhóm chỉ số:")
        group_count(st)
        print("Chế độ thử, không ghi file. So các số trên với bộ lọc TradingView của bạn."); return
    with open(os.path.join(ROOT, "data", "diag.json"), "w", encoding="utf-8") as f:
        json.dump(dg, f, ensure_ascii=False, separators=(",", ":"))
    if only_prices:
        pr = prices_of(st)
        with open(PRICES, "w", encoding="utf-8") as f:
            json.dump({"date": today.isoformat(), "prices": dict(sorted(pr.items()))}, f, separators=(",", ":"))
        write_ma(st, today.isoformat())
        print(f"Đã ghi {len(pr)} giá đóng cửa vào", PRICES, "(không đụng breadth.csv)"); return
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    if state.get("sig") == sig and not force:
        if not os.path.exists(MA) and state.get("date"):  # lần đầu có tính năng này: dữ liệu vẫn là của phiên đã lưu
            write_ma(st, state["date"])
        print("Dữ liệu y hệt phiên trước (ngày nghỉ lễ), bỏ qua."); return
    data = {}
    for r in csv.DictReader(open(CSV)):
        data[r["date"]] = r
    data[today.isoformat()] = {"date": today.isoformat(), **{k: str(v) for k, v in out.items()}, "total": str(total)}
    g = group_count(st)
    if g:
        data[today.isoformat()].update(grp=str(g[0]), grp_n=str(g[1]))
    with open(CSV, "w", newline="") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n"); w.writeheader()
        for d in sorted(data):
            w.writerow({k: data[d].get(k, "") for k in FIELDS})
    pr = prices_of(st)
    with open(PRICES, "w", encoding="utf-8") as f:
        json.dump({"date": today.isoformat(), "prices": dict(sorted(pr.items()))}, f, separators=(",", ":"))
    write_ma(st, today.isoformat())
    json.dump({"sig": sig, "date": today.isoformat()}, open(STATE, "w"))
    print("Đã ghi", CSV, "và", PRICES)


if __name__ == "__main__":
    main()
