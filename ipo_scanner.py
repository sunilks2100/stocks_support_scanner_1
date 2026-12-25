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
IPOWATCH_BASE = "https://ipowatch.in"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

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
    clean = re.sub(r"\s+", " ", text).strip()
    now_ist = datetime.now(IST)
    year = now_ist.year

    m1 = re.search(r"(\d{1,2})[\s\-]+([A-Za-z]{3,9})[\s,\-]+(\d{4})?", clean)
    if m1:
        d, mon, yr = m1.groups()
        return f"{int(d):02d} {mon[:3].title()} {int(yr) if yr else year}"

    m2 = re.search(r"([A-Za-z]{3,9})[\s\-]+(\d{1,2})(?:st|nd|rd|th)?[\s,\-]+(\d{4})?", clean)
    if m2:
        mon, d, yr = m2.groups()
        return f"{int(d):02d} {mon[:3].title()} {int(yr) if yr else year}"

    return "—"

def _parse_date_range(date_text: str) -> tuple[str, str, str]:
    if not date_text:
        return "—", "—", "UPCOMING"
    clean = re.sub(r"\s+", " ", date_text).strip()
    now_ist = datetime.now(IST)
    year = now_ist.year

    # Pattern 1: "28 - 30 Dec" or "28 Dec - 30 Dec 2026"
    m = re.search(
        r"(\d{1,2})(?:\s+([A-Za-z]{3,9})(?:,?\s*\d{4})?)?\s*(?:[-–]|to)+\s*(\d{1,2})\s+([A-Za-z]{3,9})(?:,?\s*(\d{4}))?",
        clean,
        re.IGNORECASE,
    )
    if m:
        d1, mon1, d2, mon2, yr = m.groups()
        mon1_s = (mon1 or mon2)[:3].title()
        mon2_s = mon2[:3].title()
        yr_val = int(yr) if yr else year
        open_str = f"{int(d1):02d} {mon1_s} {yr_val}"
        close_str = f"{int(d2):02d} {mon2_s} {yr_val}"
        return open_str, close_str, _compute_status(open_str, close_str, now_ist)

    # Pattern 2: "Dec 28, 2026 - Dec 30, 2026" or "December 28 to 30"
    m2 = re.search(
        r"([A-Za-z]{3,9})\s+(\d{1,2})(?:,?\s*(\d{4}))?\s*(?:[-–]|to)+\s*(?:([A-Za-z]{3,9})\s+)?(\d{1,2})(?:,?\s*(\d{4}))?",
        clean,
        re.IGNORECASE,
    )
    if m2:
        mon1, d1, yr1, mon2, d2, yr2 = m2.groups()
        mon1_s = mon1[:3].title()
        mon2_s = (mon2[:3] if mon2 else mon1[:3]).title()
        yr_final = int(yr2 or yr1 or year)
        open_str = f"{int(d1):02d} {mon1_s} {yr_final}"
        close_str = f"{int(d2):02d} {mon2_s} {yr_final}"
        return open_str, close_str, _compute_status(open_str, close_str, now_ist)

    return "—", "—", "UPCOMING"

def _parse_html_tables(html_text: str) -> list[list[list[str]]]:
    """Extracts all HTML tables as lists of rows -> cells."""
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

def _extract_num_list(cells: list[str]) -> list[float]:
    nums = []
    for c in cells:
        m = re.search(r"([\-+]?\d[\d,]*\.?\d*)", c)
        if m:
            try:
                nums.append(float(m.group(1).replace(",", "")))
            except Exception:
                pass
    return nums

def _extract_from_rhp_tables(tables: list[list[list[str]]], out: dict):
    """
    Parses IPO Detail tables (Open Date, Close Date, Lot Size, Issue Size)
    and Financial Summary tables (Revenue, PAT, Net Worth, Debt -> computes Sales Gr %, Profit Gr %, ROE %, D/E).
    """
    now_ist = datetime.now(IST)
    rev_series = []
    pat_series = []
    nw_series = []
    debt_series = []

    for tbl in tables:
        # Check if columns are fiscal years (e.g., Period Ended | 31 Mar 2026 | 31 Mar 2025 | 31 Mar 2024)
        header_row = tbl[0] if tbl else []
        fy_cols = [i for i, h in enumerate(header_row) if re.search(r"(?:202\d|fy\d{2}|mar|sep|dec|jun)", h, re.I)]

        if len(fy_cols) >= 2:
            # Determine chronological order (left-to-right or right-to-left)
            years_found = []
            for idx in fy_cols:
                ym = re.search(r"(202\d)", header_row[idx])
                years_found.append((idx, int(ym.group(1)) if ym else idx))
            # Sort oldest -> newest
            years_sorted = sorted(years_found, key=lambda x: x[1])
            ordered_col_indices = [x[0] for x in years_sorted]

            for row in tbl[1:]:
                if len(row) <= max(ordered_col_indices):
                    continue
                label = row[0].lower()
                vals = []
                for c_idx in ordered_col_indices:
                    m = re.search(r"([\-+]?\d[\d,]*\.?\d*)", row[c_idx])
                    vals.append(float(m.group(1).replace(",", "")) if m else None)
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

        # Key-value rows (Open Date, Close Date, Lot Size, Issue Size, ROE, RONW, P/E, EPS, D/E)
        for row in tbl:
            if len(row) < 2:
                continue
            k = row[0].lower()
            v = row[1]
            v_low = v.lower()

            if out["open_date"] == "—" and ("open date" in k or "ipo open" in k):
                d = _parse_single_date(v)
                if d != "—":
                    out["open_date"] = d

            if out["close_date"] == "—" and ("close date" in k or "ipo close" in k):
                d = _parse_single_date(v)
                if d != "—":
                    out["close_date"] = d

            if out["lot_size"] is None and ("lot size" in k or "market lot" in k):
                nums = _extract_num_list([v])
                if nums and 1 <= nums[0] <= 50000:
                    out["lot_size"] = int(nums[0])

            if out["issue_size_cr"] is None and ("issue size" in k or "total issue" in k):
                nums = _extract_num_list([v])
                if nums and 1 <= nums[0] <= 100000:
                    out["issue_size_cr"] = round(nums[0], 2)

            if out["roe_pct"] is None and ("roe" in k or "ronw" in k or "return on net worth" in k):
                nums = _extract_num_list([v])
                if nums and -100 <= nums[0] <= 200:
                    out["roe_pct"] = round(nums[0], 1)

            if out["pe"] is None and ("p/e" in k or "pe ratio" in k):
                nums = _extract_num_list([v])
                if nums and 1 <= nums[0] <= 300:
                    out["pe"] = round(nums[0], 1)

            if out["debt_to_equity"] is None and ("debt/equity" in k or "debt to equity" in k):
                nums = _extract_num_list([v])
                if nums and 0 <= nums[0] <= 25:
                    out["debt_to_equity"] = round(nums[0], 2)

            if out.get("_eps") is None and "eps" in k:
                nums = _extract_num_list([v])
                if nums and nums[0] > 0:
                    out["_eps"] = nums[0]

    if out["open_date"] != "—" and out["close_date"] != "—":
        out["status"] = _compute_status(out["open_date"], out["close_date"], now_ist)

    # Compute YoY Sales Growth % from latest 2 fiscal years
    if out["rev_growth_pct"] is None and len(rev_series) >= 2 and abs(rev_series[-2]) > 0:
        out["rev_growth_pct"] = round(((rev_series[-1] - rev_series[-2]) / abs(rev_series[-2])) * 100, 1)

    # Compute YoY Profit Growth % from latest 2 fiscal years
    if out["profit_growth_pct"] is None and len(pat_series) >= 2 and abs(pat_series[-2]) > 0:
        out["profit_growth_pct"] = round(((pat_series[-1] - pat_series[-2]) / abs(pat_series[-2])) * 100, 1)

    # Compute ROE % = PAT / Net Worth if not explicitly stated
    if out["roe_pct"] is None and pat_series and nw_series and nw_series[-1] > 0:
        out["roe_pct"] = round((pat_series[-1] / nw_series[-1]) * 100, 1)

    # Compute D/E = Debt / Net Worth if not explicitly stated
    if out["debt_to_equity"] is None and debt_series and nw_series and nw_series[-1] > 0:
        out["debt_to_equity"] = round(debt_series[-1] / nw_series[-1], 2)

    # Compute P/E = Upper Price / EPS if not explicitly stated
    if out["pe"] is None and out.get("price_high") and out.get("_eps") and out["_eps"] > 0:
        out["pe"] = round(out["price_high"] / out["_eps"], 1)

def _fetch_ipowatch_direct_page(company_name: str, out: dict) -> str:
    """Fetches IPOWatch IPO page directly via WordPress REST search API (bypasses Google News redirect)."""
    clean_q = re.sub(r"\b(limited|ltd)\b", "", company_name, flags=re.I).strip()
    try:
        wp_api = f"{IPOWATCH_BASE}/wp-json/wp/v2/posts?search={quote(clean_q + ' IPO')}&per_page=3"
        resp = requests.get(wp_api, headers=HEADERS, timeout=14)
        if resp.status_code == 200:
            posts = resp.json()
            for post in posts:
                title = html.unescape(post.get("title", {}).get("rendered", ""))
                if clean_q.split()[0].lower() not in title.lower():
                    continue
                link = post.get("link", "")
                content_html = post.get("content", {}).get("rendered", "")
                if content_html:
                    tables = _parse_html_tables(content_html)
                    _extract_from_rhp_tables(tables, out)
                    plain = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", content_html))).strip()
                    if out["open_date"] == "—":
                        od, cd, st = _parse_date_range(plain)
                        if od != "—":
                            out["open_date"], out["close_date"], out["status"] = od, cd, st
                    if out["gmp_text"] == "—":
                        m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", plain.lower())
                        if m_gmp:
                            out["gmp_text"] = f"₹{m_gmp.group(1)}"
                    return link
    except Exception as exc:
        print(f"[IPO] IPOWatch WP API warning for {company_name}: {exc}")
    return ""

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
                if m:
                    try:
                        return round(float(m.group(1).replace(",", "")), 2)
                    except Exception:
                        return None
                return None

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

            if "avoid" in low_t or "skip" in low_t or "expensive" in low_t:
                avoid_hits += 1
            elif "subscribe" in low_t or "apply" in low_t:
                apply_hits += 1

            if out["gmp_text"] == "—":
                m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", low_t)
                if m_gmp:
                    out["gmp_text"] = f"₹{m_gmp.group(1)}"

        if apply_hits > avoid_hits and apply_hits >= 1:
            out["review_verdict"] = "APPLY"
        elif avoid_hits > apply_hits and avoid_hits >= 1:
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
                nums = [float(x.replace(",", "")) for x in re.findall(r"\d+(?:,\d+)*(?:\.\d+)?", price_band)]
                price_high = max(nums) if nums else None

                lot_raw = str(item.get("lotSize") or item.get("minBidQuantity") or "").strip()
                lot_nums = re.findall(r"\d+", lot_raw.replace(",", ""))
                lot_size = int(lot_nums[0]) if lot_nums else None

                size_raw = str(item.get("issueSize") or item.get("totalIssueSize") or "").strip()
                size_nums = re.findall(r"\d+(?:,\d+)*(?:\.\d+)?", size_raw.replace(",", ""))
                issue_size_cr = round(float(size_nums[0]), 2) if size_nums else None

                sub_val = item.get("noOfTime") or item.get("subscription") or item.get("totalSubscription")
                try:
                    sub_num = round(float(str(sub_val).replace("x", "").strip()), 2) if sub_val not in (None, "", "-") else None
                except Exception:
                    sub_num = None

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
                    "sub_total": sub_num,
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
    seen = set()
    ipos = []

    for item in nse_items:
        key = item["symbol"] or item["company"].upper()
        if key in seen:
            continue
        seen.add(key)

        out = {
            "symbol": item["symbol"],
            "company": item["company"],
            "board": item["board"],
            "open_date": item["open_date"],
            "close_date": item["close_date"],
            "status": item["status"],
            "price_band": item["price_band"],
            "price_high": item["price_high"],
            "lot_size": item["lot_size"],
            "issue_size_cr": item["issue_size_cr"],
            "sub_total": item["sub_total"],
            "roe_pct": None,
            "rev_growth_pct": None,
            "profit_growth_pct": None,
            "debt_to_equity": None,
            "pe": None,
            "gmp_text": "—",
            "review_verdict": "NEUTRAL",
            "review_source": "IPO Watch",
            "review_url": "",
        }

        # 1. Fetch full RHP tables directly from IPOWatch WordPress JSON API (no Google redirect wall)
        wp_link = _fetch_ipowatch_direct_page(item["company"], out)
        if wp_link:
            out["review_url"] = wp_link
            out["review_source"] = "IPO Watch"

        # 2. Fill any remaining ratios from Screener.in
        _fetch_screener_ipo_metrics(item["company"], item["symbol"], out)

        # 3. Aggregate brokerage review consensus & GMP from Google News RSS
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
