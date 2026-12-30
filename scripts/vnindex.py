#!/usr/bin/env python3
"""Thêm nến VN-Index (mở, cao, thấp, đóng, khối lượng) của phiên mới vào data/vnindex.csv.

Chỉ dùng một nguồn: bộ lọc TradingView (cùng nguồn với bot sức mạnh thị trường và file bạn xuất từ TradingView),
nên số liệu đồng nhất với biểu đồ TradingView.

Chạy thử, không ghi file:   python scripts/vnindex.py --dry
Gắn ngày thủ công:          python scripts/vnindex.py --date 2026-12-10   (hoặc biến môi trường UPDATE_DATE)
Sau khi ghi nến, chấm điểm RS của VN-Index (mạnh hơn bao nhiêu % cổ phiếu, 1-99) và lưu vào data/rs_vni.csv.
Ép chạy khi phiên chưa đóng hoặc nến nhảy bất thường: python scripts/vnindex.py --force
"""
import calendar, csv, json, os, sys, time, urllib.error, urllib.request, datetime as dt
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "vnindex.csv")
RS_IN, RS_OUT = os.path.join(ROOT, "data", "rs.json"), os.path.join(ROOT, "data", "rs_vni.csv")
RS_W = ((3, 40), (6, 30), (12, 30))   # (số tháng, trọng số), giống cách chấm RS cổ phiếu trong screener.py
FIELDS = ["date", "open", "high", "low", "close", "volume"]
VN = ZoneInfo("Asia/Ho_Chi_Minh")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
LO, HI = 200, 5000     # VN-Index luôn nằm trong khoảng này (điểm). Ngoài khoảng = dữ liệu sai.
JUMP = 0.10            # nến đóng cách phiên trước quá 10% thì coi là bất thường
CLOSE_H, CLOSE_M = 14, 50   # trước giờ này (giờ VN) phiên hôm nay chưa đóng, nến còn dở
TV_COLS = ["name", "open", "high", "low", "close", "volume"]


def http(url, body):
    """POST JSON, trả về JSON. Thử lại 3 lần với lỗi tạm thời."""
    h = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Content-Type": "application/json"}
    last = None
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode(), headers=h), timeout=40) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404):   # thử lại cũng vô ích
                break
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2 * (i + 1))
    raise last


def isnum(*v):
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v)


def bar(o, h, l, c, v):
    return {"open": float(o), "high": float(h), "low": float(l), "close": float(c), "volume": float(v)}


def same(a, b):
    """Hai nến là cùng một phiên (giá cao, giá đóng và khối lượng trùng nhau)."""
    return (abs(a["high"] - b["high"]) <= 0.05 and abs(a["close"] - b["close"]) <= 0.05
            and abs(a["volume"] - b["volume"]) <= 0.01 * max(a["volume"], b["volume"], 1))


def fmt(b):
    return f"Mở {b['open']:.2f} Cao {b['high']:.2f} Thấp {b['low']:.2f} Đóng {b['close']:.2f} KL {b['volume']:,.0f}"


# ---------- TradingView ----------
def tv_bar(rows):
    """Chọn dòng VNINDEX trong kết quả."""
    for d in rows:
        r = dict(zip(TV_COLS, d["d"]))
        if str(r.get("name", "")).upper() == "VNINDEX" and isnum(r["open"], r["high"], r["low"], r["close"], r["volume"]):
            return bar(r["open"], r["high"], r["low"], r["close"], r["volume"])
    return None


def src_tv():
    """Nến hôm nay của VNINDEX từ bộ lọc TradingView. Thử vài cách gọi, cách nào được thì dùng."""
    tries = [
        ("vietnam", {"symbols": {"tickers": ["HOSE:VNINDEX"], "query": {"types": []}}}),
        ("vietnam", {"symbols": {"query": {"types": ["index"]}, "tickers": []}}),
        ("global", {"symbols": {"tickers": ["HOSE:VNINDEX"], "query": {"types": []}}}),
    ]
    errs = []
    for market, part in tries:
        body = {**part, "options": {"lang": "en"}, "columns": TV_COLS, "range": [0, 500]}
        try:
            res = http(f"https://scanner.tradingview.com/{market}/scan", body)
            b = tv_bar(res.get("data", []))
            if b:
                print(f"TradingView ({market}): lấy được nến VNINDEX.")
                return b
            errs.append(f"{market}: không thấy dòng VNINDEX ({len(res.get('data', []))} dòng trả về)")
        except Exception as e:  # noqa: BLE001
            errs.append(f"{market}: {e}")
    print("TradingView: không lấy được nến VNINDEX ->", " | ".join(errs))
    return None


# ---------- File csv ----------
def read_csv(path):
    if not os.path.exists(path):
        return {}
    return {r["date"]: r for r in csv.DictReader(open(path, encoding="utf-8"))}


def to_bar(r):
    return bar(r["open"], r["high"], r["low"], r["close"], r["volume"])


def write_csv(path, data):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n")
        w.writeheader()
        for d in sorted(data):
            w.writerow({k: data[d][k] for k in FIELDS})


def row_of(d, b):
    return {"date": d, "open": f"{b['open']:.2f}", "high": f"{b['high']:.2f}", "low": f"{b['low']:.2f}",
            "close": f"{b['close']:.2f}", "volume": str(int(round(b["volume"])))}


def check(d, b):
    """Trả về lý do nếu nến sai, ngược lại None."""
    if dt.date.fromisoformat(d).weekday() >= 5:
        return "rơi vào cuối tuần"
    if b["high"] > HI or b["low"] < LO:
        return "giá ngoài khoảng hợp lý"
    if b["high"] + 1e-9 < max(b["open"], b["close"]) or b["low"] - 1e-9 > min(b["open"], b["close"]):
        return "cao/thấp không bao được mở/đóng"
    if b["volume"] <= 0:
        return "khối lượng bằng 0"
    return None


def missing_days(data, today):
    """Các ngày thứ Hai-thứ Sáu nằm giữa phiên cuối trong file và hôm nay mà file chưa có (có thể là ngày nghỉ lễ hoặc bot bị lỡ)."""
    if not data:
        return []
    d, out = dt.date.fromisoformat(max(data)) + dt.timedelta(days=1), []
    while d < today:
        if d.weekday() < 5 and d.isoformat() not in data:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


# ---------- Quyết định ghi gì ----------
def plan(data, tv, today, wait_close=False, force=False):
    """data: {ngày: dòng csv}. Trả về (thay đổi, cảnh báo, dòng mới).
    Chỉ ghi nến của đúng ngày hôm nay (ghi đè nếu đã có, để các lần chạy sau cập nhật số cuối phiên); không bao giờ sửa lịch sử."""
    warns, t = [], today.isoformat()
    if not tv:
        return [], warns, data
    if wait_close:
        warns.append(f"Phiên {t} chưa đóng cửa (trước {CLOSE_H}:{CLOSE_M}), bỏ qua nến hôm nay của TradingView.")
        return [], warns, data
    last = max(data) if data else None
    if last and last != t and same(to_bar(data[last]), tv):
        # ngày nghỉ lễ: TradingView vẫn trả nến của phiên trước, không được gán nhầm sang hôm nay
        warns.append(f"Nến TradingView y hệt phiên {last} đã có trong file; hôm nay ({t}) có thể là ngày nghỉ, bỏ qua.")
        return [], warns, data
    why = check(t, tv)
    prev = [d for d in data if d < t]
    if not why and prev and not force:
        pc = float(data[max(prev)]["close"])
        if abs(tv["close"] / pc - 1) > JUMP:
            why = f"nhảy {tv['close'] / pc - 1:+.1%} so với phiên trước, bất thường"
    if why:
        warns.append(f"Bỏ nến {t}: {why}. {fmt(tv)}")
        return [], warns, data
    miss = missing_days(data, today)
    if miss:
        warns.append("File chưa có các ngày: " + ", ".join(miss[:10]) + " (có thể là ngày nghỉ lễ, hoặc bot bị lỡ phiên đó).")
    new, merged = row_of(t, tv), dict(data)
    if t not in merged:
        merged[t] = new
        return [(t, "thêm", tv)], warns, merged
    if any(merged[t][k] != new[k] for k in FIELDS):
        merged[t] = new
        return [(t, "ghi đè", tv)], warns, merged
    return [], warns, data


# ---------- RS của VN-Index ----------
def months_back(d, m):
    y, k = divmod(d.year * 12 + d.month - 1 - m, 12)
    return dt.date(y, k + 1, min(d.day, calendar.monthrange(y, k + 1)[1]))


def index_score(data, day):
    """Mức tăng giảm 3/6/12 tháng của VN-Index tính theo trọng số RS. Thiếu lịch sử thì trả về None."""
    days, d, s = sorted(data), dt.date.fromisoformat(day), 0
    for m, w in RS_W:
        base = [x for x in days if x <= months_back(d, m).isoformat()]
        if not base:
            return None
        s += (float(data[day]["close"]) / float(data[base[-1]]["close"]) - 1) * 100 * w
    return s / 100


def save_rs(dry=False):
    """Chỉ chấm khi điểm RS cổ phiếu (data/rs.json) và nến VN-Index là của cùng một phiên đã đóng cửa."""
    if not os.path.exists(RS_IN):
        print("RS VN-Index: chưa có data/rs.json, bỏ qua."); return
    j, data = json.load(open(RS_IN, encoding="utf-8")), read_csv(OUT)
    day = j["date"]
    if day not in data:
        print(f"RS VN-Index: chưa có nến đóng cửa ngày {day}, bỏ qua."); return
    mine = index_score(data, day)
    allv = [sum(v[i + 1] * w for i, (_, w) in enumerate(RS_W)) / 100 for v in j["rs"].values() if isnum(*v[1:4])]
    if mine is None or len(allv) < 300:
        print("RS VN-Index: không đủ số liệu, bỏ qua."); return
    rs = max(1, min(99, int(100 * sum(x < mine for x in allv) / len(allv) + 0.5)))
    print(f"{'(thử) ' if dry else ''}RS VN-Index {day}: {rs} (so với {len(allv)} cổ phiếu, điểm {mine:.2f}).")
    if dry:
        return
    rows = {r["date"]: r["rs"] for r in csv.DictReader(open(RS_OUT, encoding="utf-8"))} if os.path.exists(RS_OUT) else {}
    rows[day] = str(rs)
    with open(RS_OUT, "w", newline="", encoding="utf-8") as f:
        f.write("date,rs\n" + "".join(f"{d},{rows[d]}\n" for d in sorted(rows)))


def main():
    argv = sys.argv[1:]
    dry, force = "--dry" in argv, "--force" in argv
    given = os.environ.get("UPDATE_DATE", "").strip()
    if "--date" in argv and argv.index("--date") + 1 < len(argv):
        given = argv[argv.index("--date") + 1]
    now = dt.datetime.now(VN)
    try:
        today = dt.date.fromisoformat(given) if given else now.date()
    except ValueError:
        sys.exit(f"Ngày '{given}' sai định dạng, cần dạng 2026-12-10.")
    if given:
        print(f"Gắn ngày thủ công: {today}")
    wait_close = (not given and not force and today == now.date() and today.weekday() < 5
                  and (now.hour, now.minute) < (CLOSE_H, CLOSE_M))
    data = read_csv(OUT)
    last = max(data) if data else None
    print(f"File hiện có: {len(data)} phiên" + (f", phiên cuối {last}: {fmt(to_bar(data[last]))}" if last else ""))
    tv = src_tv()
    if not tv:
        sys.exit("TradingView không trả được nến VNINDEX, không ghi gì. Xem dòng lỗi phía trên.")
    print("Nến TradingView:", fmt(tv))
    if str(today) in data:
        old = to_bar(data[str(today)])
        diff = {k: round(tv[k] - old[k], 2) for k in ("open", "high", "low", "close", "volume")}
        print(f"  So với dòng {today} đang có trong file: chênh lệch {diff}")
    changes, warns, merged = plan(data, tv, today, wait_close, force)
    for w in warns:
        print("Lưu ý:", w)
    if not changes:
        print("Không có nến mới để ghi.")
        return
    for d, how, b in changes:
        print(f"{'(thử) ' if dry else ''}{how} {d}: {fmt(b)}")
    if dry:
        print("Chế độ thử, không ghi file. So nến ở trên với nến thật của VN-Index.")
        return
    write_csv(OUT, merged)
    print(f"Đã ghi {OUT} ({len(merged)} phiên).")


if __name__ == "__main__":
    try:
        main()
    finally:   # nến lỗi hay không có nến mới thì vẫn thử chấm RS từ dữ liệu đã lưu
        try:
            save_rs("--dry" in sys.argv)
        except Exception as e:  # noqa: BLE001
            print("RS VN-Index: lỗi,", e)
