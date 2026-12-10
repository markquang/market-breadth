#!/usr/bin/env python3
"""Thêm nến VN-Index (mở, cao, thấp, đóng, khối lượng) của phiên mới vào data/vnindex.csv.

Nguồn (nguồn nào lỗi thì dùng nguồn còn lại):
  1. TradingView (cùng nguồn với bot sức mạnh thị trường) - nến của phiên hôm nay
  2. VCI (Vietcap) - vài phiên gần nhất, dùng để đối chiếu và bù phiên bị thiếu

Chạy thử, không ghi file:   python scripts/vnindex.py --dry
Gắn ngày thủ công:          python scripts/vnindex.py --date 2026-12-10   (hoặc biến môi trường UPDATE_DATE)
Ép chạy khi phiên chưa đóng hoặc nến nhảy bất thường: python scripts/vnindex.py --force
"""
import csv, json, os, sys, time, urllib.error, urllib.request, datetime as dt
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "vnindex.csv")
FIELDS = ["date", "open", "high", "low", "close", "volume"]
VN = ZoneInfo("Asia/Ho_Chi_Minh")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
LO, HI = 200, 5000     # VN-Index luôn nằm trong khoảng này (điểm). Ngoài khoảng = dữ liệu sai.
JUMP = 0.10            # nến đóng cách phiên trước quá 10% thì coi là bất thường
CLOSE_H, CLOSE_M = 14, 50   # trước giờ này (giờ VN) phiên hôm nay chưa đóng, nến còn dở
TV_COLS = ["name", "open", "high", "low", "close", "volume"]
VCI_URL = "https://trading.vietcap.com.vn/api/chart/OHLCChart/gap-chart"
VCI_H = {"Referer": "https://trading.vietcap.com.vn/", "Origin": "https://trading.vietcap.com.vn",
         "Accept-Language": "en-US,en;q=0.9,vi;q=0.8"}


def http(url, body=None, headers=None):
    """Gọi HTTP, trả về JSON. Thử lại 3 lần với lỗi tạm thời."""
    h = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    last = None
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=40) as r:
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


def same(a, b, tol=0.05):
    """Hai nến là một (so giá mở, cao, thấp, đóng)."""
    return all(abs(a[k] - b[k]) <= tol for k in ("open", "high", "low", "close"))


def fmt(b):
    return f"Mở {b['open']:.2f} Cao {b['high']:.2f} Thấp {b['low']:.2f} Đóng {b['close']:.2f} KL {b['volume']:,.0f}"


# ---------- Nguồn 1: TradingView ----------
def tv_bar(rows):
    """Chọn dòng VNINDEX trong kết quả (một dòng, hoặc lọc theo tên)."""
    for d in rows:
        r = dict(zip(TV_COLS, d["d"]))
        if str(r.get("name", "")).upper() == "VNINDEX" and isnum(r["open"], r["high"], r["low"], r["close"], r["volume"]):
            return bar(r["open"], r["high"], r["low"], r["close"], r["volume"]), r
    return None, None


def src_tv():
    """Nến hôm nay của VNINDEX từ bộ lọc TradingView. Thử vài cách gọi vì chưa chắc cách nào được."""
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
            b, raw = tv_bar(res.get("data", []))
            if b:
                print(f"TradingView ({market}): lấy được nến VNINDEX.")
                return b
            errs.append(f"{market}: không thấy dòng VNINDEX ({len(res.get('data', []))} dòng trả về)")
        except Exception as e:  # noqa: BLE001
            errs.append(f"{market}: {e}")
    print("TradingView: không lấy được nến VNINDEX ->", " | ".join(errs))
    return None


# ---------- Nguồn 2: VCI ----------
def vn_date(ts):
    """Mốc thời gian (giây) -> ngày theo giờ Việt Nam (UTC+7)."""
    return dt.datetime.fromtimestamp(int(float(ts)) + 7 * 3600, dt.timezone.utc).date().isoformat()


def src_vci(n=15):
    """{ngày: nến} của n phiên gần nhất từ VCI, hoặc {} nếu lỗi."""
    try:
        res = http(VCI_URL, {"timeFrame": "ONE_DAY", "symbols": ["VNINDEX"],
                             "to": int(time.time()) + 86400, "countBack": n}, VCI_H)
        item = (res[0] if isinstance(res, list) else res.get("data", [res])[0])
        t, o, h, l, c, v = (item[k] for k in ("t", "o", "h", "l", "c", "v"))
        if not (len(t) == len(o) == len(h) == len(l) == len(c) == len(v) > 0):
            raise ValueError("các mảng không cùng độ dài")
        k = 1.0
        med = sorted(float(x) for x in c)[len(c) // 2]
        if med > HI and LO <= med / 1000 <= HI:   # nếu VCI trả giá nhân 1000 thì chia lại
            k = 1000.0
        out = {vn_date(t[i]): bar(float(o[i]) / k, float(h[i]) / k, float(l[i]) / k, float(c[i]) / k, v[i]) for i in range(len(t))}
        print(f"VCI: lấy được {len(out)} phiên ({min(out)} -> {max(out)}).")
        return out
    except Exception as e:  # noqa: BLE001
        print("VCI: không lấy được ->", e)
        return {}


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


# ---------- Quyết định ghi gì ----------
def plan(data, tv, vci, today, wait_close=False, force=False):
    """data: {ngày: dòng csv}. Trả về (thay đổi, cảnh báo, dòng mới).
    Quy tắc: nến hôm nay lấy từ TradingView (VCI nếu TradingView lỗi), ghi đè nếu đã có.
    Phiên cũ chỉ được VCI bù khi file chưa có, không bao giờ sửa lịch sử đã có."""
    notes, warns, cand = [], [], {}
    vci = dict(vci)
    t = today.isoformat()
    if wait_close:
        if t in vci:
            warns.append(f"Phiên {t} chưa đóng cửa (trước {CLOSE_H}:{CLOSE_M}), bỏ qua nến hôm nay của VCI.")
            vci.pop(t)
        if tv:
            warns.append(f"Phiên {t} chưa đóng cửa (trước {CLOSE_H}:{CLOSE_M}), bỏ qua nến hôm nay của TradingView.")
            tv = None
    # Nến TradingView luôn là "phiên gần nhất". Ngày nghỉ lễ thì nó trùng nến phiên trước, không được gán nhầm sang hôm nay.
    tvdate = None
    if tv:
        hit = [d for d, b in sorted(vci.items()) if same(b, tv)]
        last = max(data) if data else None
        if hit and hit[-1] != t:
            warns.append(f"Nến TradingView trùng phiên {hit[-1]} của VCI, không phải hôm nay ({t}); hôm nay có thể là ngày nghỉ.")
        elif not hit and last and last != t and same(to_bar(data[last]), tv):
            warns.append(f"Nến TradingView y hệt phiên {last} đã có trong file; hôm nay ({t}) có thể là ngày nghỉ, bỏ qua.")
        else:
            tvdate = t
    if tvdate:
        if dt.date.fromisoformat(t).weekday() >= 5 and not force:
            warns.append(f"{t} là cuối tuần, không thêm nến TradingView (dùng --date nếu muốn gắn ngày khác).")
        else:
            cand[tvdate] = (tv, "TradingView")
            if tvdate in vci and not same(vci[tvdate], tv):
                warns.append(f"Nến {tvdate} của TradingView và VCI lệch nhau: TV {fmt(tv)} | VCI {fmt(vci[tvdate])}. Dùng TradingView.")
    for d, b in sorted(vci.items()):
        if d in cand:
            continue
        if d == t or d not in data:
            cand[d] = (b, "VCI")
    changes, merged = [], dict(data)
    prev = None
    for d in sorted(set(data) | set(cand)):
        if d in cand:
            b, src = cand[d]
            why = check(d, b)
            if not why and prev and abs(b["close"] / prev - 1) > JUMP and not force:
                why = f"nhảy {b['close'] / prev - 1:+.1%} so với phiên trước, bất thường"
            if why:
                warns.append(f"Bỏ nến {d} ({src}): {why}. {fmt(b)}")
            else:
                new = row_of(d, b)
                if d not in merged:
                    changes.append((d, "thêm", src, b)); merged[d] = new
                elif any(merged[d][k] != new[k] for k in FIELDS):
                    changes.append((d, "ghi đè", src, b)); merged[d] = new
        prev = to_bar(merged[d])["close"] if d in merged else prev
    return changes, warns, merged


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
    tv, vci = src_tv(), src_vci()
    if not tv and not vci:
        sys.exit("Cả TradingView và VCI đều không lấy được, không ghi gì. Xem các dòng lỗi phía trên.")
    if tv:
        print("Nến TradingView:", fmt(tv))
        if str(today) in data:
            old = to_bar(data[str(today)])
            diff = {k: round(tv[k] - old[k], 2) for k in ("open", "high", "low", "close", "volume")}
            print(f"  So với dòng {today} đang có trong file: chênh lệch {diff}")
    for d in sorted(vci)[-5:]:
        print(f"Nến VCI {d}:", fmt(vci[d]))
    changes, warns, merged = plan(data, tv, vci, today, wait_close, force)
    for w in warns:
        print("Lưu ý:", w)
    if not changes:
        print("Không có nến mới để ghi.")
        return
    for d, how, src, b in changes:
        print(f"{'(thử) ' if dry else ''}{how} {d} từ {src}: {fmt(b)}")
    if dry:
        print("Chế độ thử, không ghi file. So nến TradingView/VCI ở trên với nến thật của VN-Index.")
        return
    write_csv(OUT, merged)
    print(f"Đã ghi {OUT} ({len(merged)} phiên).")


if __name__ == "__main__":
    main()
