#!/usr/bin/env python3
"""Lưu mỗi phiên danh sách cổ phiếu gần đỉnh 52 tuần và gần đỉnh 3 tháng (bộ lọc TradingView của bạn).

Bộ lọc (giống TradingView, thị trường Việt Nam):
  - Khối lượng hôm nay > 50.000
  - "High, 52W above Price by 0% to 10%" -> bảng h52
  - "High, 3M above Price by 0% to 10%"  -> bảng h3m
Mỗi dòng có thêm "g" = đỉnh cao hơn giá bao nhiêu %, để trang web lọc ra 0-5% hoặc 0-10%.
(File các phiên cũ chỉ lưu 0-5% và không có "g".)

Chấm thêm điểm sức mạnh giá RS (1-99, kiểu O'Neil) cho mọi cổ phiếu thường: xem hàm rs_scores.
  - "rs" trong mỗi dòng của bảng lọc
  - data/rs.json: điểm phiên mới nhất của mọi mã; data/rs/YYYY-MM-DD.json: lịch sử từng phiên

Kết quả: data/screener/YYYY-MM-DD.json (mỗi ngày một file, chạy lại cùng ngày thì ghi đè) và data/screener/index.json.

Chạy thử không ghi file:   python scripts/screener.py --dry   (in số mã và danh sách để so với TradingView)
Ép chạy cả cuối tuần:      python scripts/screener.py --force
Gắn ngày thủ công:         python scripts/screener.py --date 2026-12-09   (hoặc biến môi trường UPDATE_DATE)
"""
import json, os, re, sys, urllib.error, datetime as dt
from bisect import bisect_left, bisect_right
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from update import post, num, ROOT, CFG, dedupe_stocks  # dùng lại cách gọi TradingView và cách gộp mã trùng của update.py

OUT = os.path.join(ROOT, "data", "screener")
RS_FILE, RS_DIR = os.path.join(ROOT, "data", "rs.json"), os.path.join(ROOT, "data", "rs")
RS_W = (("Perf.3M", 40), ("Perf.6M", 30), ("Perf.Y", 30))  # trọng số RS: 3, 6, 12 tháng
RS_BACK = 10        # so với điểm RS của bao nhiêu phiên trước
NEAR = 10           # đỉnh cao hơn giá tối đa 10% (trang web lọc tiếp ra 0-5% nếu cần)
NEAR_SMALL = 5      # mức nhỏ, dùng để đối chiếu và để so sánh với các phiên cũ
VOL_MIN = 50_000    # khối lượng hôm nay phải lớn hơn mức này
# Tên cột của bộ lọc TradingView. Nếu TradingView đổi tên, chỉ cần sửa ở đây.
BASE = ["name", "exchange", "type", "typespecs", "close", "volume", "change", "sector"]
EXTRA = ["price_52_week_high", "High.3M", "Perf.1M", "Perf.3M", "Perf.6M", "Perf.Y"]
COLS = BASE + EXTRA


def scan(cols, limit=4000):
    body = {"markets": ["vietnam"], "symbols": {"query": {"types": []}, "tickers": []},
            "options": {"lang": "en"}, "columns": cols, "range": [0, limit]}
    return [dict(zip(cols, x["d"])) for x in post(body)["data"]]


def fetch():
    """Lấy toàn bộ bảng. Nếu TradingView từ chối vì tên cột sai, thử từng cột để biết cột nào sai."""
    try:
        return scan(COLS)
    except urllib.error.HTTPError as e:
        print(f"TradingView trả lỗi {e.code}: {e.read().decode(errors='replace')[:300]}")
    except Exception as e:  # noqa: BLE001
        print("Lỗi khi gọi TradingView:", e)
    bad = []
    for c in COLS:
        try:
            scan(["name", c], 1)
        except Exception as e:  # noqa: BLE001
            bad.append(c)
            print(f"  Cột '{c}' bị từ chối: {e}")
    sys.exit("Không lấy được dữ liệu lọc. Cột bị từ chối: " + (", ".join(bad) or "không rõ") +
             ". Sửa tên cột ở đầu file scripts/screener.py.")


def money(v):
    return int(v) if float(v).is_integer() else round(float(v), 2)


def pct(v):
    return round(float(v), 2) if num(v) else None


def row(r, hi):
    return {"s": str(r["name"]).upper(), "p": money(r["close"]), "g": round(gap(r, hi), 2), "c": pct(r["change"]), "v": int(r["volume"]),
            "m1": pct(r["Perf.1M"]), "m3": pct(r["Perf.3M"]), "m6": pct(r["Perf.6M"]), "y": pct(r["Perf.Y"]),
            "sec": r["sector"] or None}


def gap(r, hi, base="price"):
    """Đỉnh cao hơn giá bao nhiêu %. base='price': so với giá (cách TradingView gọi 'above Price by'); base='high': so với đỉnh."""
    p, h = r["close"], r[hi]
    return (h - p) / (p if base == "price" else h) * 100


def pick(universe, hi, near=NEAR, base="price"):
    out = []
    for r in universe:
        if not num(r["close"], r[hi], r["volume"]) or r["close"] <= 0 or r["volume"] <= VOL_MIN:
            continue
        if -1e-9 <= gap(r, hi, base) <= near + 1e-9:
            out.append(r)
    return out


def rs_scores(uni):
    """Điểm RS: cộng mức tăng giá 3/6/12 tháng theo trọng số, xếp hạng toàn thị trường rồi quy về 1-99.

    Trả về (điểm, lý do không chấm). "cu": TradingView chỉ còn bản HNX, giá cũ; "moi": thiếu số liệu 3, 6 hoặc 12 tháng."""
    score, no = {}, {}
    for r in uni:
        if "common" not in (r["typespecs"] or []) or not r["name"]:
            continue
        s = str(r["name"]).upper()
        if r["exchange"] == "HNX":
            no[s] = "cu"
        elif not num(*(r[k] for k, _ in RS_W)):
            no[s] = "moi"
        else:
            score[s] = sum(r[k] * w for k, w in RS_W) / 100
    n = len(score)
    if n < 300:
        print(f"Chỉ {n} mã đủ số liệu để chấm RS, quá ít nên bỏ qua phần RS."); return {}, {}
    vals = sorted(score.values())
    out = {s: 1 + int(98 * ((bisect_left(vals, v) + bisect_right(vals, v) - 1) / 2) / (n - 1) + 0.5) for s, v in score.items()}
    return out, no


def write_rs(day, uni, rs, no):
    os.makedirs(RS_DIR, exist_ok=True)
    old = sorted(n for n in os.listdir(RS_DIR) if re.fullmatch(r"\d{4}-\d\d-\d\d\.json", n) and n[:10] < day)
    back = old[-RS_BACK] if len(old) >= RS_BACK else None
    prev = json.load(open(os.path.join(RS_DIR, back), encoding="utf-8")) if back else {}
    by = {str(r["name"]).upper(): r for r in uni if r["name"]}
    full = {s: [v] + [pct(by[s][k]) for k, _ in RS_W] + [prev.get(s)] for s, v in sorted(rs.items())}
    with open(os.path.join(RS_DIR, day + ".json"), "w", encoding="utf-8") as f:
        json.dump(dict(sorted(rs.items())), f, separators=(",", ":"))
    with open(RS_FILE, "w", encoding="utf-8") as f:
        json.dump({"date": day, "n": len(rs), "back": back[:10] if back else None, "rs": full, "no": dict(sorted(no.items()))}, f, separators=(",", ":"))
    print(f"Đã chấm RS {len(rs)} mã; không chấm {len(no)} mã "
          f"({sum(v == 'moi' for v in no.values())} thiếu số liệu, {sum(v == 'cu' for v in no.values())} còn giá HNX cũ).")


def order(rows):
    """Sắp xếp để file ổn định: Perf 1 tháng giảm dần, thiếu số thì xuống cuối."""
    return sorted(rows, key=lambda x: (x["m1"] is None, -(x["m1"] or 0), x["s"]))


def signature(d):
    """So sánh chỉ phần 0-5% để file cũ (không có "g") và file mới so sánh được với nhau."""
    def part(rows):
        return [(x["s"], x["p"], x["v"]) for x in rows if x.get("g") is None or x["g"] <= NEAR_SMALL + 1e-9]
    return [part(d["h52"]), part(d["h3m"])]


def latest_before(day):
    names = sorted(n for n in os.listdir(OUT) if re.fullmatch(r"\d{4}-\d\d-\d\d\.json", n) and n[:10] < day) if os.path.isdir(OUT) else []
    return json.load(open(os.path.join(OUT, names[-1]), encoding="utf-8")) if names else None


def write_index():
    dates = sorted(n[:10] for n in os.listdir(OUT) if re.fullmatch(r"\d{4}-\d\d-\d\d\.json", n))
    with open(os.path.join(OUT, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"latest": dates[-1] if dates else None, "dates": dates}, f, separators=(",", ":"))
    return dates


def main():
    dry, force = "--dry" in sys.argv, "--force" in sys.argv
    cfg = json.load(open(CFG))
    today = dt.datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
    given = os.environ.get("UPDATE_DATE", "").strip()
    if "--date" in sys.argv and sys.argv.index("--date") + 1 < len(sys.argv):
        given = sys.argv[sys.argv.index("--date") + 1]
    if given:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", given):
            sys.exit(f"Ngày '{given}' sai định dạng, cần dạng 2026-12-09.")
        today = dt.date.fromisoformat(given)
        print(f"Gắn ngày thủ công: {today} (dữ liệu là giá chốt phiên gần nhất của TradingView)")
    if today.weekday() >= 5 and not force and not dry and not given:
        print("Cuối tuần, bỏ qua."); return
    rows = fetch()
    uni = dedupe_stocks(rows, cfg["exchanges"])  # mỗi mã một dòng, ưu tiên bản HOSE (mã HNX chuyển sàn từ 28/12/2026)
    if len(uni) < 500:
        sys.exit(f"Chỉ lọc được {len(uni)} cổ phiếu, quá ít, có thể TradingView đã đổi dữ liệu. Dừng để không ghi số sai.")
    h52, h3m = pick(uni, "price_52_week_high"), pick(uni, "High.3M")
    n5 = (len(pick(uni, "price_52_week_high", NEAR_SMALL)), len(pick(uni, "High.3M", NEAR_SMALL)))
    print(f"{today}: {len(uni)} cổ phiếu ({sum(1 for r in uni if 'common' in (r['typespecs'] or []))} cổ phiếu thường). "
          f"Gần đỉnh 52 tuần: {len(h52)} mã (0-5%: {n5[0]}), gần đỉnh 3 tháng: {len(h3m)} mã (0-5%: {n5[1]}).")
    rs, no = rs_scores(uni)
    if dry:
        print("RS cao nhất:", " ".join(f"{s}={v}" for s, v in sorted(rs.items(), key=lambda x: (-x[1], x[0]))[:20]))
        print("Đối chiếu với bộ lọc TradingView của bạn (hôm 09/12 là 11 mã cho 52 tuần và 31 mã cho 3 tháng):")
        print(f"  Cách tính chính (đỉnh cao hơn GIÁ 0-5%):  52 tuần {n5[0]} mã, 3 tháng {n5[1]} mã  (0-10%: {len(h52)} và {len(h3m)} mã)")
        print(f"  Cách tính phụ (đỉnh cao hơn ĐỈNH 0-5%):   52 tuần {len(pick(uni, 'price_52_week_high', NEAR, 'high'))} mã, "
              f"3 tháng {len(pick(uni, 'High.3M', NEAR, 'high'))} mã")
        print("  52 tuần:", " ".join(sorted(str(r["name"]) for r in h52)))
        print("  3 tháng:", " ".join(sorted(str(r["name"]) for r in h3m)))
        print("  Mẫu một dòng:", row(h52[0], "price_52_week_high") if h52 else "(rỗng)")
        print("  Nhóm ngành gặp:", sorted({str(r["sector"]) for r in uni if r["sector"]}))
        print("Chế độ thử, không ghi file."); return
    data = {"date": today.isoformat(), "near": NEAR, "vol": VOL_MIN,
            "h52": order([row(r, "price_52_week_high") for r in h52]), "h3m": order([row(r, "High.3M") for r in h3m])}
    if rs:
        for x in data["h52"] + data["h3m"]:
            x["rs"] = rs.get(x["s"])
    prev = latest_before(today.isoformat())
    if prev and signature(prev) == signature(data) and not force:
        print(f"Dữ liệu y hệt phiên {prev['date']} (ngày nghỉ lễ), bỏ qua."); return
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, today.isoformat() + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    dates = write_index()
    if rs:
        write_rs(today.isoformat(), uni, rs, no)
    print(f"Đã ghi {path} ({len(data['h52'])} mã 52 tuần, {len(data['h3m'])} mã 3 tháng). Đã lưu {len(dates)} phiên.")


if __name__ == "__main__":
    main()
