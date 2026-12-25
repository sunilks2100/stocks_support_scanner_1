import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import requests

IST = timezone(timedelta(hours=5, minutes=30))
SCREENER_BASE = "https://www." + "screener.in"
GNEWS_RSS_BASE = "https://news." + "google.com" + "/rss/search"
NSE_BASE = "https://www." + "nseindia.com"
IG_API_URLS = [
    "https://web-api." + "investorgain.com" + "/cloud/ipogmp/list",
    "https://www." + "investorgain.com" + "/api/ipo-gmp-list",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

def _clean_float(val) -> float | None:
    if val is None:
        return None
    s = re.sub(r"[^0-9.\-]", "", str(val))
    if not s or s in ("-", ".", "-."):
        return None
    try:
        return float(s)
    except Exception:
        return None

def _compute_status(open_str: str, close_str: str, now_ist: datetime) -> str:
    try:
        dt_open = datetime.strptime(open_str, "%d %b %Y").date()
        dt_close = datetime.strptime(close_str, "%d %b %Y").date()
        today = now_ist.date()
        if today < dt_open:
            return "UPCOMING"
        if today == dt_close:
            return "CLOSING TODAY"
        if dt_open <= today <= dt_close:
            return "OPEN NOW"
        return "CLOSED"
    except Exception:
        return "UPCOMING"

def _parse_single_date(text: str) -> str:
    if not text:
        return "—"
    clean = re.sub(r"\s+", " ", str(text)).strip()
    now_ist = datetime.now(IST)
    year = now_ist.year

    # ISO YYYY-MM-DD
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", clean)
    if m_iso:
        try:
            dt = datetime.strptime(m_iso.group(0), "%Y-%m-%d")
            return dt.strftime("%d %b %Y")
        except Exception:
            pass

    # "28 Dec 2026" or "28-Dec-2026"
    m1 = re.search(r"(\d{1,2})[\s\-/]+([A-Za-z]{3,9})[\s,\-/]*(\d{4})?", clean)
    if m1:
        d, mon, yr = m1.groups()
        if mon[:3].lower() in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"):
            return f"{int(d):02d} {mon[:3].title()} {int(yr) if yr else year}"

    # "Dec 28, 2026"
    m2 = re.search(r"([A-Za-z]{3,9})[\s\-]+(\d{1,2})(?:st|nd|rd|th)?[\s,\-]+(\d{4})?", clean)
    if m2:
        mon, d, yr = m2.groups()
        if mon[:3].lower() in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"):
            return f"{int(d):02d} {mon[:3].title()} {int(yr) if yr else year}"

    return "—"

def _parse_date_range(date_text: str) -> tuple[str, str, str]:
    if not date_text:
        return "—", "—", "UPCOMING"
    clean = re.sub(r"\s+", " ", str(date_text)).strip()
    now_ist = datetime.now(IST)
    year = now_ist.year

    # "28 - 30 Dec" or "28 Dec - 30 Dec 2026"
    m = re.search(
        r"(\d{1,2})(?:[\s\-]+([A-Za-z]{3,9})(?:,?\s*\d{4})?)?\s*(?:[-–]|to)+\s*(\d{1,2})[\s\-]+([A-Za-z]{3,9})(?:,?\s*(\d{4}))?",
        clean,
        re.IGNORECASE,
    )
    if m:
        d1, mon1, d2, mon2, yr = m.groups()
        mon1_s = (mon1 or mon2)[:3].title()
        mon2_s = mon2[:3].title()
        if mon2_s.lower() in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"):
            yr_val = int(yr) if yr else year
            open_str = f"{int(d1):02d} {mon1_s} {yr_val}"
            close_str = f"{int(d2):02d} {mon2_s} {yr_val}"
            return open_str, close_str, _compute_status(open_str, close_str, now_ist)

    # "Dec 28, 2026 - Dec 30, 2026"
    m2 = re.search(
        r"([A-Za-z]{3,9})\s+(\d{1,2})(?:,?\s*(\d{4}))?\s*(?:[-–]|to)+\s*(?:([A-Za-z]{3,9})\s+)?(\d{1,2})(?:,?\s*(\d{4}))?",
        clean,
        re.IGNORECASE,
    )
    if m2:
        mon1, d1, yr1, mon2, d2, yr2 = m2.groups()
        mon1_s = mon1[:3].title()
        mon2_s = (mon2[:3] if mon2 else mon1[:3]).title()
        if mon1_s.lower() in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"):
            yr_final = int(yr2 or yr1 or year)
            open_str = f"{int(d1):02d} {mon1_s} {yr_final}"
            close_str = f"{int(d2):02d} {mon2_s} {yr_final}"
            return open_str, close_str, _compute_status(open_str, close_str, now_ist)

    return "—", "—", "UPCOMING"

def _norm_key(name: str) -> str:
    base = re.sub(r"\b(limited|ltd|ipo|sme|india|industries|industry|technologies|tech)\b", "", str(name), flags=re.I)
    return re.sub(r"[^a-z0-9]", "", base.lower())

def _fetch_investorgain_ipos() -> dict:
    """Fetches structured IPO dates, issue size (Cr), lot size, subscription, and GMP from InvestorGain JSON."""
    ig_map = {}
    for api_url in IG_API_URLS:
        try:
            resp = requests.get(api_url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            payload = resp.json()
            rows = (
                payload.get("reportTableData")
                or payload.get("data")
                or (payload if isinstance(payload, list) else [])
            )
            if not rows:
                continue

            for row in rows:
                if not isinstance(row, dict):
                    continue
                raw_name = re.sub(r"<[^>]+>", " ", str(row.get("Name") or row.get("ipo_name") or row.get("company_name") or "")).strip()
                if not raw_name:
                    continue
                k = _norm_key(raw_name)
                if not k:
                    continue

                open_raw = row.get("Open") or row.get("open_date") or row.get("issue_open_date") or ""
                close_raw = row.get("Close") or row.get("close_date") or row.get("issue_close_date") or ""
                open_d = _parse_single_date(open_raw)
                close_d = _parse_single_date(close_raw)

                size_num = _clean_float(row.get("IPO Size") or row.get("issue_size") or row.get("size"))
                lot_num = _clean_float(row.get("Lot") or row.get("lot_size") or row.get("min_lot"))
                price_raw = re.sub(r"<[^>]+>", " ", str(row.get("Price") or row.get("price_band") or "")).strip()
                sub_num = _clean_float(row.get("Sub") or row.get("subscription") or row.get("sub_total"))

                gmp_raw = re.sub(r"<[^>]+>", " ", str(row.get("GMP") or row.get("gmp") or "")).strip()
                est_raw = re.sub(r"<[^>]+>", " ", str(row.get("Est Listing") or row.get("est_listing") or "")).strip()
                gmp_val = _clean_float(gmp_raw)
                gmp_text = "—"
                if gmp_val is not None and gmp_val != 0:
                    pct_m = re.search(r"\(([\-+]?\d+(?:\.\d+)?%)\)", est_raw or gmp_raw)
                    gmp_text = f"₹{int(gmp_val) if gmp_val.is_integer() else gmp_val}" + (f" ({pct_m.group(1)})" if pct_m else "")

                href_m = re.search(r'href=["\']([^"\']+)["\']', str(row.get("Name") or row.get("url") or ""))
                detail_url = ""
                if href_m:
                    h = href_m.group(1)
                    detail_url = ("https://www." + "investorgain.com" + h) if h.startswith("/") else h

                ig_map[k] = {
                    "company": re.sub(r"\s+IPO.*$", "", raw_name, flags=re.I).strip(),
                    "open_date": open_d,
                    "close_date": close_d,
                    "issue_size_cr": round(size_num, 2) if (size_num and size_num < 100000) else None,
                    "lot_size": int(lot_num) if (lot_num and 1 <= lot_num <= 50000) else None,
                    "price_band": price_raw or "—",
                    "sub_total": round(sub_num, 2) if sub_num is not None else None,
                    "gmp_text": gmp_text,
                    "detail_url": detail_url,
                }
            if ig_map:
                print(f"[IPO] InvestorGain API loaded {len(ig_map)} IPO records")
                break
        except Exception as exc:
            print(f"[IPO] InvestorGain API warning: {exc}")
    return ig_map

def _parse_html_tables(html_text: str) -> list[list[list[str]]]:
    tables = []
    for tbl_html in re.findall(r"<table[^>]*>(.*?)</table>", html_text, flags=re.S | re.I):
        rows = []
        for tr_html in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl_html, flags=re.S | re.I):
            raw_cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr_html, flags=re.S | re.I)
            clean_cells = [
                re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                for c in raw_cells
            ]
            if clean_cells:
                rows.append(clean_cells)
        if rows:
            tables.append(rows)
    return tables

def _extract_from_rhp_tables(tables: list[list[list[str]]], out: dict):
    now_ist = datetime.now(IST)
    rev_series, pat_series, nw_series, debt_series = [], [], [], []

    for tbl in tables:
        header_row = tbl[0] if tbl else []
        fy_cols = [i for i, h in enumerate(header_row) if re.search(r"(?:202\d|fy\d{2}|mar|sep|dec|jun)", h, re.I)]

        if len(fy_cols) >= 2:
            years_found = []
            for idx in fy_cols:
                ym = re.search(r"(202\d)", header_row[idx])
                years_found.append((idx, int(ym.group(1)) if ym else idx))
            years_sorted = sorted(years_found, key=lambda x: x[1])
            ordered_col_indices = [x[0] for x in years_sorted]

            for row in tbl[1:]:
                if len(row) <= max(ordered_col_indices):
                    continue
                label = row[0].lower()
                vals = [_clean_float(row[c_idx]) for c_idx in ordered_col_indices]
                valid_vals = [v for v in vals if v is not None]
                if len(valid_vals) < 2:
                    continue

                if any(k in label for k in ("revenue", "total income", "turnover", "sales")):
                    rev_series = valid_vals
                elif any(k in label for k in ("profit after tax", "pat", "net profit")):
                    pat_series = valid_vals
                elif any(k in label for k in ("net worth", "networth", "shareholders", "equity")):
                    nw_series = valid_vals
                elif any(k in label for k in ("borrowing", "total debt", "debt")):
                    debt_series = valid_vals

        for row in tbl:
            if len(row) < 2:
                continue
            k = row[0].lower()
            v = row[1]

            if out["open_date"] == "—" and ("open date" in k or "ipo open" in k or "issue open" in k):
                d = _parse_single_date(v)
                if d != "—":
                    out["open_date"] = d

            if out["close_date"] == "—" and ("close date" in k or "ipo close" in k or "issue close" in k):
                d = _parse_single_date(v)
                if d != "—":
                    out["close_date"] = d

            if out["open_date"] == "—" and ("ipo date" in k or "issue period" in k):
                od, cd, st = _parse_date_range(v)
                if od != "—":
                    out["open_date"], out["close_date"], out["status"] = od, cd, st

            if out["lot_size"] is None and ("lot size" in k or "market lot" in k or "min lot" in k):
                num = _clean_float(v)
                if num and 1 <= num <= 50000:
                    out["lot_size"] = int(num)

            if out["issue_size_cr"] is None and ("issue size" in k or "total issue" in k):
                num = _clean_float(v)
                if num and 1 <= num < 100000:
                    out["issue_size_cr"] = round(num, 2)

            if out["roe_pct"] is None and ("roe" in k or "ronw" in k or "return on net worth" in k):
                num = _clean_float(v)
                if num is not None and -100 <= num <= 200:
                    out["roe_pct"] = round(num, 1)

            if out["pe"] is None and ("p/e" in k or "pe ratio" in k):
                num = _clean_float(v)
                if num and 1 <= num <= 300:
                    out["pe"] = round(num, 1)

            if out["debt_to_equity"] is None and ("debt/equity" in k or "debt to equity" in k):
                num = _clean_float(v)
                if num is not None and 0 <= num <= 25:
                    out["debt_to_equity"] = round(num, 2)

            if out.get("_eps") is None and "eps" in k:
                num = _clean_float(v)
                if num and num > 0:
                    out["_eps"] = num

    if out["open_date"] != "—" and out["close_date"] != "—":
        out["status"] = _compute_status(out["open_date"], out["close_date"], now_ist)

    if out["rev_growth_pct"] is None and len(rev_series) >= 2 and abs(rev_series[-2]) > 0:
        out["rev_growth_pct"] = round(((rev_series[-1] - rev_series[-2]) / abs(rev_series[-2])) * 100, 1)

    if out["profit_growth_pct"] is None and len(pat_series) >= 2 and abs(pat_series[-2]) > 0:
        out["profit_growth_pct"] = round(((pat_series[-1] - pat_series[-2]) / abs(pat_series[-2])) * 100, 1)

    if out["roe_pct"] is None and pat_series and nw_series and nw_series[-1] > 0:
        out["roe_pct"] = round((pat_series[-1] / nw_series[-1]) * 100, 1)

    if out["debt_to_equity"] is None and debt_series and nw_series and nw_series[-1] > 0:
        out["debt_to_equity"] = round(debt_series[-1] / nw_series[-1], 2)

    if out["pe"] is None and out.get("price_high") and out.get("_eps") and out["_eps"] > 0:
        out["pe"] = round(out["price_high"] / out["_eps"], 1)

def _enrich_from_detail_page(detail_url: str, out: dict):
    if not detail_url:
        return
    try:
        resp = requests.get(detail_url, headers=HEADERS, timeout=14)
        if resp.status_code == 200:
            tables = _parse_html_tables(resp.text)
            _extract_from_rhp_tables(tables, out)
    except Exception:
        pass

def _fetch_screener_ipo_metrics(company_name: str, symbol: str, out: dict):
    slugs_to_try = [symbol.upper()] if symbol else []
    try:
        search_resp = requests.get(f"{SCREENER_BASE}/api/company/search/?q={quote(company_name)}", headers=HEADERS, timeout=10)
        if search_resp.status_code == 200:
            items = search_resp.json()
            if items and isinstance(items, list):
                url_path = items[0].get("url", "")
                m_slug = re.search(r"/company/([^/]+)/", url_path)
                if m_slug and m_slug.group(1) not in slugs_to_try:
                    slugs_to_try.insert(0, m_slug.group(1))
    except Exception:
        pass

    for slug in slugs_to_try[:2]:
        try:
            r = requests.get(f"{SCREENER_BASE}/company/{quote(slug)}/", headers=HEADERS, timeout=12)
            if r.status_code != 200 or "top-ratios" not in r.text:
                continue
            txt = r.text

            def _extract_ratio(label_regex):
                m = re.search(label_regex + r'.*?<span class="number">\s*([\-0-9.,]+)\s*</span>', txt, flags=re.S | re.I)
                return _clean_float(m.group(1)) if m else None

            if out["pe"] is None:
                out["pe"] = _extract_ratio(r"Stock P/E")
            if out["roe_pct"] is None:
                out["roe_pct"] = _extract_ratio(r"ROE")
            if out["debt_to_equity"] is None:
                out["debt_to_equity"] = _extract_ratio(r"Debt to equity")

            if out["rev_growth_pct"] is None:
                m_sales = re.search(r"Compounded Sales Growth.*?(?:TTM|3 Years):\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
                if m_sales:
                    out["rev_growth_pct"] = round(float(m_sales.group(1)), 1)

            if out["profit_growth_pct"] is None:
                m_pat = re.search(r"Compounded Profit Growth.*?(?:TTM|3 Years):\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
                if m_pat:
                    out["profit_growth_pct"] = round(float(m_pat.group(1)), 1)
            break
        except Exception:
            continue

def _fetch_review_verdict_from_rss(company_name: str, out: dict):
    short_name = re.sub(r"\b(limited|ltd|india|industries|industry|technologies)\b", "", company_name, flags=re.I).strip()
    q = f'"{short_name}" IPO review subscribe OR avoid OR GMP'
    if not out["review_url"]:
        out["review_url"] = f"{GNEWS_RSS_BASE}?q={quote(q)}"

    try:
        rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
        r = requests.get(rss_url, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return
        root = ET.fromstring(r.text)
        apply_hits, avoid_hits = 0, 0
        found_link = bool(out["review_url"] and "google.com" not in out["review_url"])

        for item in root.findall(".//item")[:8]:
            raw_t = html.unescape(item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            parts = raw_t.rsplit(" - ", 1)
            clean_t = parts[0].strip()
            src_name = parts[1].strip() if len(parts) > 1 else "IPO Review"
            low_t = clean_t.lower()

            if out["open_date"] == "—":
                od, cd, st = _parse_date_range(clean_t)
                if od != "—":
                    out["open_date"], out["close_date"], out["status"] = od, cd, st

            if not found_link and ("review" in low_t or "subscribe" in low_t or "avoid" in low_t):
                out["review_url"] = link
                out["review_source"] = src_name
                found_link = True

            if "avoid" in low_t or "skip" in low_t:
                avoid_hits += 1
            elif "subscribe" in low_t or "apply" in low_t:
                apply_hits += 1

            if out["gmp_text"] == "—":
                m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", low_t)
                if m_gmp:
                    out["gmp_text"] = f"₹{m_gmp.group(1)}"

        if apply_hits > avoid_hits and apply_hits >= 1:
            out["review_verdict"] = "APPLY"
        elif avoid_hits > apply_hits and avoid_hits >= 2:
            out["review_verdict"] = "AVOID"
    except Exception:
        pass

def _fetch_nse_ipo_data() -> list[dict]:
    items_out = []
    try:
        sess = requests.Session()
        sess.headers.update(HEADERS)
        sess.get(NSE_BASE, timeout=15)
        for path in ("/api/ipo-current-issue", "/api/all-upcoming-issues?category=ipo"):
            resp = sess.get(f"{NSE_BASE}{path}", timeout=15)
            if resp.status_code != 200:
                continue
            data = resp.json()
            rows = data if isinstance(data, list) else data.get("data", [])
            for item in rows:
                sym = str(item.get("symbol") or "").upper().strip()
                comp = str(item.get("companyName") or sym).strip()
                if not comp:
                    continue

                start_dt = str(item.get("issueStartDate") or item.get("bidStartDate") or "").strip()
                end_dt = str(item.get("issueEndDate") or item.get("bidEndDate") or "").strip()
                open_d, close_d, st = _parse_date_range(f"{start_dt} - {end_dt}" if (start_dt or end_dt) else "")
                if st == "CLOSED":
                    continue

                series = str(item.get("series") or item.get("issueType") or "").upper()
                is_sme = "SME" in series or "EMERGE" in series

                price_band = str(item.get("priceRange") or item.get("issuePrice") or "—").strip()
                clean_pb = price_band.replace(",", "")
                nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", clean_pb)]
                price_high = max(nums) if nums else None

                lot_num = _clean_float(item.get("lotSize") or item.get("minBidQuantity"))
                lot_size = int(lot_num) if (lot_num and 1 <= lot_num <= 50000) else None

                # NSE issueSize is share count (e.g. "2,96,85,953") -> convert to ₹ Cr using price_high
                raw_size = _clean_float(item.get("issueSize") or item.get("totalIssueSize"))
                issue_size_cr = None
                if raw_size is not None and raw_size > 0:
                    if raw_size > 100000 and price_high:
                        issue_size_cr = round((raw_size * price_high) / 10_000_000, 2)
                    elif raw_size <= 100000:
                        issue_size_cr = round(raw_size, 2)

                sub_num = _clean_float(item.get("noOfTime") or item.get("subscription") or item.get("totalSubscription"))

                items_out.append({
                    "symbol": sym or re.sub(r"[^A-Z0-9]", "", comp.upper())[:16],
                    "company": comp,
                    "board": "SME" if is_sme else "Mainboard",
                    "open_date": open_d,
                    "close_date": close_d,
                    "status": st,
                    "price_band": price_band,
                    "price_high": price_high,
                    "lot_size": lot_size,
                    "issue_size_cr": issue_size_cr,
                    "sub_total": round(sub_num, 2) if sub_num is not None else None,
                })
    except Exception as exc:
        print(f"[IPO] NSE API warning: {exc}")
    return items_out

def _score_ipo_valuation(pe: float | None, roe_pct: float | None, profit_growth_pct: float | None) -> str:
    if pe is None or pe <= 0:
        return "Unrated / Moderate"
    if pe <= 24.0 or (pe <= 30.0 and (roe_pct or 0) >= 16.0 and (profit_growth_pct or 0) >= 15.0):
        return "Reasonable"
    if pe <= 40.0:
        return "Moderate"
    return "High Price"

def fetch_upcoming_ipos() -> list[dict]:
    """Main entry point imported by scanner.py."""
    nse_items = _fetch_nse_ipo_data()
    ig_map = _fetch_investorgain_ipos()
    now_ist = datetime.now(IST)
    seen = set()
    ipos = []

    for item in nse_items:
        key = item["symbol"] or item["company"].upper()
        if key in seen:
            continue
        seen.add(key)

        norm_c = _norm_key(item["company"])
        ig = ig_map.get(norm_c) or next(
            (v for k, v in ig_map.items() if norm_c and (norm_c in k or k in norm_c)),
            {},
        )

        open_d = item["open_date"] if item["open_date"] != "—" else ig.get("open_date", "—")
        close_d = item["close_date"] if item["close_date"] != "—" else ig.get("close_date", "—")
        status = _compute_status(open_d, close_d, now_ist) if (open_d != "—" and close_d != "—") else item["status"]
        if status == "CLOSED":
            continue

        out = {
            "symbol": item["symbol"],
            "company": item["company"],
            "board": item["board"],
            "open_date": open_d,
            "close_date": close_d,
            "status": status,
            "price_band": item["price_band"] if item["price_band"] != "—" else ig.get("price_band", "—"),
            "price_high": item["price_high"],
            "lot_size": item["lot_size"] or ig.get("lot_size"),
            "issue_size_cr": item["issue_size_cr"] if item["issue_size_cr"] is not None else ig.get("issue_size_cr"),
            "sub_total": item["sub_total"] if item["sub_total"] is not None else ig.get("sub_total"),
            "roe_pct": None,
            "rev_growth_pct": None,
            "profit_growth_pct": None,
            "debt_to_equity": None,
            "pe": None,
            "gmp_text": ig.get("gmp_text", "—"),
            "review_verdict": "NEUTRAL",
            "review_source": "InvestorGain RHP" if ig.get("detail_url") else "IPO Review",
            "review_url": ig.get("detail_url", ""),
        }

        if ig.get("detail_url"):
            _enrich_from_detail_page(ig["detail_url"], out)

        _fetch_screener_ipo_metrics(item["company"], item["symbol"], out)
        _fetch_review_verdict_from_rss(item["company"], out)

        if out["status"] == "CLOSED":
            continue

        min_inv = int(out["price_high"] * out["lot_size"]) if (out["price_high"] and out["lot_size"]) else None
        val_label = _score_ipo_valuation(out["pe"], out["roe_pct"], out["profit_growth_pct"])

        ipos.append({
            "symbol": out["symbol"],
            "company": out["company"],
            "board": out["board"],
            "open_date": out["open_date"],
            "close_date": out["close_date"],
            "status": out["status"],
            "price_band": out["price_band"],
            "lot_size": out["lot_size"],
            "min_investment": min_inv,
            "issue_size_cr": out["issue_size_cr"],
            "sub_total": out["sub_total"],
            "roe_pct": out["roe_pct"],
            "rev_growth_pct": out["rev_growth_pct"],
            "profit_growth_pct": out["profit_growth_pct"],
            "debt_to_equity": out["debt_to_equity"],
            "pe": out["pe"],
            "valuation_label": val_label,
            "gmp_text": out["gmp_text"],
            "review_verdict": out["review_verdict"],
            "review_source": out["review_source"],
            "review_url": out["review_url"],
        })

    status_rank = {"CLOSING TODAY": 0, "OPEN NOW": 1, "UPCOMING": 2}
    ipos.sort(key=lambda x: (status_rank.get(x.get("status", "UPCOMING"), 3), x.get("open_date", "9999")))
    print(f"[UPCOMING IPOS] Loaded {len(ipos)} Open & Upcoming IPOs (Mainboard + SME)")
    return ipos
