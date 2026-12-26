import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote, urlparse
import requests

try:
    from googlenewsdecoder import new_decoderv1
except Exception:
    new_decoderv1 = None

IST = timezone(timedelta(hours=5, minutes=30))
NSE_BASE = "https://www." + "nseindia.com"
GNEWS_HOST = "https://news." + "google.com"
GNEWS_RSS_BASE = f"{GNEWS_HOST}/rss/search"
IPOWATCH_BASE = "https://ipowatch.in"
GROWW_IPO_BASE = "https://groww.in"
SCREENER_BASE = "https://www." + "screener.in"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://google.com",
}

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

def _clean_float(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = re.sub(r"[^0-9.\-]", "", str(val))
    if not s or s in ("-", ".", "-."):
        return None
    try:
        return float(s)
    except Exception:
        return None

def _compute_status(open_str: str, close_str: str, now_ist: datetime) -> str:
    for fmt in ("%d %b %y", "%d %b %Y"):
        try:
            dt_open = datetime.strptime(open_str, fmt).date()
            dt_close = datetime.strptime(close_str, fmt).date()
            today = now_ist.date()
            if today < dt_open:
                return "UPCOMING"
            if today == dt_close:
                return "CLOSING TODAY"
            if dt_open <= today <= dt_close:
                return "OPEN NOW"
            return "CLOSED"
        except Exception:
            continue
    return "UPCOMING"

def _parse_single_date(text: str) -> str:
    if not text:
        return "—"
    clean = re.sub(r"\s+", " ", str(text)).strip()
    if any(w in clean.lower() for w in ("tba", "to be", "soon", "yet to", "not announced", "null", "none")):
        return "—"

    now_ist = datetime.now(IST)
    yr_2d = str(now_ist.year)[-2:]

    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", clean)
    if m_iso:
        try:
            return datetime.strptime(m_iso.group(0), "%Y-%m-%d").strftime("%d %b %y")
        except Exception:
            pass

    m1 = re.search(r"\b(\d{1,2})[\s\-/]+([A-Za-z]{3,9})[\s,\-/]*(\d{2,4})?\b", clean)
    if m1:
        d, mon, yr = m1.groups()
        if mon[:3].lower() in MONTHS and 1 <= int(d) <= 31:
            y_out = str(yr)[-2:] if yr else yr_2d
            return f"{int(d):02d} {mon[:3].title()} {y_out}"

    m2 = re.search(r"\b([A-Za-z]{3,9})[\s\-]+(\d{1,2})(?:st|nd|rd|th)?[\s,\-]+(\d{2,4})?\b", clean)
    if m2:
        mon, d, yr = m2.groups()
        if mon[:3].lower() in MONTHS and 1 <= int(d) <= 31:
            y_out = str(yr)[-2:] if yr else yr_2d
            return f"{int(d):02d} {mon[:3].title()} {y_out}"

    return "—"

def _parse_date_range(date_text: str) -> tuple[str, str, str]:
    if not date_text:
        return "—", "—", "UPCOMING"
    clean = re.sub(r"\s+", " ", str(date_text)).strip()
    now_ist = datetime.now(IST)
    yr_2d = str(now_ist.year)[-2:]

    m = re.search(
        r"\b(\d{1,2})(?:[\s\-]+([A-Za-z]{3,9})(?:,?\s*\d{2,4})?)?\s*(?:[-–]|to)+\s*(\d{1,2})[\s\-]+([A-Za-z]{3,9})(?:,?\s*(\d{2,4}))?\b",
        clean,
        re.IGNORECASE,
    )
    if m:
        d1, mon1, d2, mon2, yr = m.groups()
        mon1_s = (mon1 or mon2)[:3].title()
        mon2_s = mon2[:3].title()
        if mon2_s.lower() in MONTHS and 1 <= int(d1) <= 31 and 1 <= int(d2) <= 31:
            y_out = str(yr)[-2:] if yr else yr_2d
            open_str = f"{int(d1):02d} {mon1_s} {y_out}"
            close_str = f"{int(d2):02d} {mon2_s} {y_out}"
            return open_str, close_str, _compute_status(open_str, close_str, now_ist)

    m2 = re.search(
        r"\b([A-Za-z]{3,9})\s+(\d{1,2})(?:,?\s*(\d{2,4}))?\s*(?:[-–]|to)+\s*(?:([A-Za-z]{3,9})\s+)?(\d{1,2})(?:,?\s*(\d{2,4}))?\b",
        clean,
        re.IGNORECASE,
    )
    if m2:
        mon1, d1, yr1, mon2, d2, yr2 = m2.groups()
        mon1_s = mon1[:3].title()
        mon2_s = (mon2[:3] if mon2 else mon1[:3]).title()
        if mon1_s.lower() in MONTHS and 1 <= int(d1) <= 31 and 1 <= int(d2) <= 31:
            y_raw = yr2 or yr1
            y_out = str(y_raw)[-2:] if y_raw else yr_2d
            open_str = f"{int(d1):02d} {mon1_s} {y_out}"
            close_str = f"{int(d2):02d} {mon2_s} {y_out}"
            return open_str, close_str, _compute_status(open_str, close_str, now_ist)

    return "—", "—", "UPCOMING"

def _decode_google_news_url(gnews_url: str) -> str:
    if "google.com" not in gnews_url:
        return gnews_url

    if new_decoderv1 is not None:
        try:
            res = new_decoderv1(gnews_url, interval=0.1)
            if isinstance(res, dict) and res.get("status") and res.get("decoded_url"):
                return res["decoded_url"]
        except Exception:
            pass

    try:
        sess = requests.Session()
        sess.headers.update(HEADERS)
        article_id = urlparse(gnews_url).path.split("/")[-1]
        page_resp = sess.get(f"{GNEWS_HOST}/articles/{article_id}", timeout=10)
        if page_resp.status_code == 200:
            m_sig = re.search(r'data-n-a-sg="([^"]+)"', page_resp.text)
            m_ts = re.search(r'data-n-a-ts="([^"]+)"', page_resp.text)
            if m_sig and m_ts:
                sg, ts = m_sig.group(1), m_ts.group(1)
                payload = [
                    "garturlreq",
                    [
                        ["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
                        "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0,
                    ],
                    article_id,
                    int(ts),
                    sg,
                ]
                freq = json.dumps([[["Fbv4je", json.dumps(payload), None, "generic"]]])
                batch_resp = sess.post(
                    f"{GNEWS_HOST}/_/DotsSplashUi/data/batchexecute",
                    headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                    data={"f.req": freq},
                    timeout=10,
                )
                if batch_resp.status_code == 200:
                    m_url = re.search(r'\["garturlres","(https?://[^"]+)"', batch_resp.text)
                    if m_url:
                        return m_url.group(1).encode("utf-8").decode("unicode_escape")
    except Exception:
        pass

    return gnews_url

def _walk_json_props(node, out: dict):
    if isinstance(node, dict):
        for k, v in node.items():
            kl = str(k).lower().replace("_", "")
            if isinstance(v, (str, int, float)):
                if out["open_date"] == "—" and kl in ("opendate", "biddingstartdate", "issuestartdate", "startdate"):
                    d = _parse_single_date(str(v))
                    if d != "—":
                        out["open_date"] = d
                elif out["close_date"] == "—" and kl in ("closedate", "biddingenddate", "issueenddate", "enddate"):
                    d = _parse_single_date(str(v))
                    if d != "—":
                        out["close_date"] = d
                elif out["lot_size"] is None and kl in ("lotsize", "minbidquantity", "marketlot"):
                    num = _clean_float(v)
                    if num and 1 <= num <= 50000:
                        out["lot_size"] = int(num)
                elif out["roe_pct"] is None and kl in ("roe", "ronw", "returnonequity", "returnonnetworth"):
                    num = _clean_float(v)
                    if num is not None and -100 <= num <= 200 and num != 0:
                        out["roe_pct"] = round(num, 1)
                elif out["pe"] is None and kl in ("pe", "peratio", "postpe", "postipope"):
                    num = _clean_float(v)
                    if num and 1 <= num <= 300:
                        out["pe"] = round(num, 1)
                elif out["debt_to_equity"] is None and kl in ("debttoequity", "deratio", "debtequity"):
                    num = _clean_float(v)
                    if num is not None and 0 <= num <= 25:
                        out["debt_to_equity"] = round(num, 2)
                elif out["rev_growth_pct"] is None and kl in ("revenuegrowth", "salesgrowth"):
                    num = _clean_float(v)
                    if num is not None and -100 <= num <= 1000 and num != 0:
                        out["rev_growth_pct"] = round(num, 1)
                elif out["profit_growth_pct"] is None and kl in ("patgrowth", "profitgrowth"):
                    num = _clean_float(v)
                    if num is not None and -100 <= num <= 1000 and num != 0:
                        out["profit_growth_pct"] = round(num, 1)
                elif out["gmp_text"] == "—" and kl in ("gmp", "latestgmp"):
                    num = _clean_float(v)
                    if num is not None and num != 0:
                        out["gmp_text"] = f"₹{int(num) if num.is_integer() else num}"
            else:
                _walk_json_props(v, out)
    elif isinstance(node, list):
        for item in node:
            _walk_json_props(item, out)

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

def _parse_ipo_html_page(html_text: str, out: dict):
    now_ist = datetime.now(IST)

    for script_json in re.findall(r'<script[^>]+type=["\']application/json["\'][^>]*>(.*?)</script>', html_text, flags=re.S | re.I):
        try:
            _walk_json_props(json.loads(script_json), out)
        except Exception:
            pass

    tables = _parse_html_tables(html_text)
    rev_series, pat_series, nw_series, debt_series = [], [], [], []

    for tbl in tables:
        if len(tbl) < 2:
            continue
        header_row = tbl[0]

        fy_cols = [i for i, h in enumerate(header_row) if re.search(r"(?:202\d|fy\d{2}|mar|sep|dec|jun)", h, re.I)]
        if len(fy_cols) >= 2:
            years_found = []
            for idx in fy_cols:
                ym = re.search(r"(202\d|fy\s*\d{2})", header_row[idx], re.I)
                yr_key = int(re.sub(r"\D", "", ym.group(1))) if ym else idx
                years_found.append((idx, yr_key))
            ordered_col_indices = [x[0] for x in sorted(years_found, key=lambda x: x[1])]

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
        else:
            rev_c = next((i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("revenue", "total income", "sales"))), None)
            pat_c = next((i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("profit after tax", "pat", "net profit"))), None)
            nw_c = next((i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("net worth", "networth", "equity"))), None)
            debt_c = next((i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("borrowing", "total debt", "debt"))), None)
            if rev_c is not None or pat_c is not None:
                dated_rows = []
                for row in tbl[1:]:
                    ym = re.search(r"(202\d|fy\s*\d{2})", row[0], re.I)
                    if ym:
                        dated_rows.append((int(re.sub(r"\D", "", ym.group(1))), row))
                dated_rows.sort(key=lambda x: x[0])
                if len(dated_rows) >= 2:
                    if rev_c is not None:
                        rev_series = [v for _, r in dated_rows if len(r) > rev_c and (v := _clean_float(r[rev_c])) is not None]
                    if pat_c is not None:
                        pat_series = [v for _, r in dated_rows if len(r) > pat_c and (v := _clean_float(r[pat_c])) is not None]
                    if nw_c is not None:
                        nw_series = [v for _, r in dated_rows if len(r) > nw_c and (v := _clean_float(r[nw_c])) is not None]
                    if debt_c is not None:
                        debt_series = [v for _, r in dated_rows if len(r) > debt_c and (v := _clean_float(r[debt_c])) is not None]

        for row in tbl:
            if len(row) < 2:
                continue
            k = row[0].lower().rstrip(":").strip()
            v = row[1].strip()

            if out["open_date"] == "—" and any(w in k for w in ("open date", "ipo open", "issue open", "bidding open")):
                d = _parse_single_date(v)
                if d != "—":
                    out["open_date"] = d

            if out["close_date"] == "—" and any(w in k for w in ("close date", "ipo close", "issue close", "bidding close")):
                d = _parse_single_date(v)
                if d != "—":
                    out["close_date"] = d

            if out["open_date"] == "—" and any(w in k for w in ("ipo date", "issue period", "bidding date")):
                od, cd, st = _parse_date_range(v)
                if od != "—":
                    out["open_date"], out["close_date"], out["status"] = od, cd, st

            if out["lot_size"] is None and any(w in k for w in ("lot size", "market lot", "minimum lot", "min lot")):
                num = _clean_float(v)
                if num and 1 <= num <= 50000:
                    out["lot_size"] = int(num)

            if out["issue_size_cr"] is None and any(w in k for w in ("issue size", "total issue", "ipo size")):
                num = _clean_float(v)
                if num and 1 <= num < 100000:
                    out["issue_size_cr"] = round(num, 2)

            if out["roe_pct"] is None and any(w in k for w in ("roe", "ronw", "return on net worth", "return on equity")):
                num = _clean_float(v)
                if num is not None and -100 <= num <= 200 and num != 0:
                    out["roe_pct"] = round(num, 1)

            if out["pe"] is None and any(w in k for w in ("p/e", "pe ratio", "price to earnings")):
                num = _clean_float(v)
                if num and 1 <= num <= 300:
                    out["pe"] = round(num, 1)

            if out["debt_to_equity"] is None and any(w in k for w in ("debt/equity", "debt to equity", "d/e")):
                num = _clean_float(v)
                if num is not None and 0 <= num <= 25:
                    out["debt_to_equity"] = round(num, 2)

            if out.get("_eps") is None and "eps" in k:
                num = _clean_float(v)
                if num and num > 0:
                    out["_eps"] = num

    cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", html_text, flags=re.S | re.I)
    cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", cleaned, flags=re.S | re.I)
    plain = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cleaned))).strip()
    low = plain.lower()

    if out["open_date"] == "—":
        m_o = re.search(r"(?:ipo\s*open\s*date|open\s*date|opens\s*on)\s*[:\-]\s*([A-Za-z0-9,\s\-]{6,22})", plain, re.I)
        if m_o:
            d = _parse_single_date(m_o.group(1))
            if d != "—":
                out["open_date"] = d

    if out["close_date"] == "—":
        m_c = re.search(r"(?:ipo\s*close\s*date|close\s*date|closes\s*on)\s*[:\-]\s*([A-Za-z0-9,\s\-]{6,22})", plain, re.I)
        if m_c:
            d = _parse_single_date(m_c.group(1))
            if d != "—":
                out["close_date"] = d

    if out["open_date"] != "—" and out["close_date"] != "—":
        out["status"] = _compute_status(out["open_date"], out["close_date"], now_ist)

    if out["lot_size"] is None:
        m_lot = re.search(r"(?:lot\s*size|market\s*lot)\s*[:\-]?\s*(\d[\d,]*)\s*shares?", low)
        if m_lot:
            v = _clean_float(m_lot.group(1))
            if v and 1 <= v <= 50000:
                out["lot_size"] = int(v)

    if out["pe"] is None:
        m_post = re.search(r"post[- ]?ipo\s*p/e\s*(?:ratio)?\s*(?:of|at|is|:|-)?\s*(\d+(?:\.\d+)?)x?", low)
        m_pe = m_post or re.search(r"(?:p/e\s*ratio|asking\s*p/e|p/e)\s*(?:of|at|is|:|-)?\s*(\d+(?:\.\d+)?)x?", low)
        if m_pe:
            v = float(m_pe.group(1))
            if 1 <= v <= 300:
                out["pe"] = round(v, 1)

    if out["roe_pct"] is None:
        m_roe = re.search(r"(?:roe|ronw|return\s*on\s*net\s*worth|return\s*on\s*equity)\s*(?:of|at|is|stood\s*at|:|-)?\s*(\d+(?:\.\d+)?)\s*%", low)
        if m_roe:
            v = float(m_roe.group(1))
            if 0 < v <= 150:
                out["roe_pct"] = round(v, 1)

    if out["rev_growth_pct"] is None:
        if len(rev_series) >= 2 and abs(rev_series[-2]) > 0:
            out["rev_growth_pct"] = round(((rev_series[-1] - rev_series[-2]) / abs(rev_series[-2])) * 100, 1)
        else:
            m_rev = re.search(r"(?:revenue|sales|topline)\s*(?:cagr|grew|growth|rose|jumped|increased)\s*(?:of|by)?\s*(\d+(?:\.\d+)?)\s*%", low)
            if m_rev:
                out["rev_growth_pct"] = round(float(m_rev.group(1)), 1)

    if out["profit_growth_pct"] is None:
        if len(pat_series) >= 2 and abs(pat_series[-2]) > 0:
            out["profit_growth_pct"] = round(((pat_series[-1] - pat_series[-2]) / abs(pat_series[-2])) * 100, 1)
        else:
            m_pat = re.search(r"(?:pat|net\s*profit|profit\s*after\s*tax)\s*(?:cagr|grew|growth|rose|jumped|surged|increased)\s*(?:of|by)?\s*(\d+(?:\.\d+)?)\s*%", low)
            if m_pat:
                out["profit_growth_pct"] = round(float(m_pat.group(1)), 1)

    if out["roe_pct"] is None and pat_series and nw_series and nw_series[-1] > 0:
        out["roe_pct"] = round((pat_series[-1] / nw_series[-1]) * 100, 1)

    if out["debt_to_equity"] is None:
        if debt_series and nw_series and nw_series[-1] > 0:
            out["debt_to_equity"] = round(debt_series[-1] / nw_series[-1], 2)
        else:
            m_de = re.search(r"(?:debt\s*(?:to|/)\s*equity|d/e\s*ratio)\s*(?:of|at|is|stood\s*at|:|-)?\s*(\d+(?:\.\d+)?)", low)
            if m_de:
                v = float(m_de.group(1))
                if 0 <= v <= 25:
                    out["debt_to_equity"] = round(v, 2)

    if out["pe"] is None and out.get("price_high") and out.get("_eps") and out["_eps"] > 0:
        out["pe"] = round(out["price_high"] / out["_eps"], 1)

    if out["gmp_text"] == "—":
        m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", low)
        if m_gmp:
            out["gmp_text"] = f"₹{m_gmp.group(1)}"

def _fetch_wp_rest_ipo(short_name: str, out: dict):
    """Queries IPOWatch WordPress REST API directly (bypasses Cloudflare HTML 403 blocks)."""
    try:
        wp_api = f"{IPOWATCH_BASE}/wp-json/wp/v2/posts?search={quote(short_name)}&per_page=3"
        resp = requests.get(wp_api, headers={**HEADERS, "Accept": "application/json"}, timeout=12)
        print(f"[IPO WP-API] {short_name} -> status={resp.status_code}")
        if resp.status_code != 200:
            return
        posts = resp.json()
        if not isinstance(posts, list):
            return
        for post in posts:
            link = post.get("link", "")
            content_html = (post.get("content") or {}).get("rendered", "")
            if content_html:
                _parse_ipo_html_page(content_html, out)
                if link and (not out["review_url"] or "google.com" in out["review_url"]):
                    out["review_url"] = link
                    out["review_source"] = "IPO Watch"
    except Exception as exc:
        print(f"[IPO WP-API ERR] {short_name}: {exc}")

def _fetch_screener_ipo_metrics(company_name: str, symbol: str, out: dict):
    slugs = [symbol.upper()] if symbol else []
    try:
        sr = requests.get(f"{SCREENER_BASE}/api/company/search/?q={quote(company_name)}", headers=HEADERS, timeout=10)
        if sr.status_code == 200:
            items = sr.json()
            if items and isinstance(items, list):
                m_s = re.search(r"/company/([^/]+)/", items[0].get("url", ""))
                if m_s and m_s.group(1) not in slugs:
                    slugs.insert(0, m_s.group(1))
    except Exception:
        pass

    for slug in slugs[:2]:
        try:
            r = requests.get(f"{SCREENER_BASE}/company/{quote(slug)}/", headers=HEADERS, timeout=12)
            if r.status_code != 200 or "top-ratios" not in r.text:
                continue
            txt = r.text
            for label_rx, field in ((r"Stock P/E", "pe"), (r"ROE", "roe_pct"), (r"Debt to equity", "debt_to_equity")):
                if out[field] is None:
                    m = re.search(label_rx + r'.*?<span class="number">\s*([\-0-9.,]+)\s*</span>', txt, flags=re.S | re.I)
                    if m:
                        val = _clean_float(m.group(1))
                        if val is not None:
                            out[field] = round(val, 2 if field == "debt_to_equity" else 1)
            break
        except Exception:
            continue

def _company_slug(company_name: str) -> str:
    base = re.sub(r"\b(limited|ltd)\b", "", company_name, flags=re.I).strip()
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")

def _enrich_ipo_details(company_name: str, symbol: str, out: dict):
    slug = _company_slug(company_name)
    short_name = re.sub(r"\b(limited|ltd|india|industries|industry|technologies)\b", "", company_name, flags=re.I).strip()

    # 1. WordPress REST API on IPOWatch (unblocked JSON with full rendered RHP tables)
    _fetch_wp_rest_ipo(short_name, out)

    # 2. Direct Groww IPO page fallback
    try:
        g_url = f"{GROWW_IPO_BASE}/{slug}-ipo"
        resp = requests.get(g_url, headers=HEADERS, timeout=12)
        if resp.status_code == 200 and len(resp.text) > 2000:
            _parse_ipo_html_page(resp.text, out)
            if not out["review_url"]:
                out["review_url"] = g_url
                out["review_source"] = "Groww"
    except Exception:
        pass

    # 3. Google News RSS decoded articles (Univest, Moneycontrol, Livemint, etc.)
    rss_queries = [
        f'site:ipowatch.in "{short_name}" IPO',
        f'"{short_name}" IPO financials revenue profit ROE PE review',
    ]
    apply_hits, avoid_hits = 0, 0
    decoded_urls = []

    for q in rss_queries:
        try:
            rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
            r = requests.get(rss_url, headers=HEADERS, timeout=12)
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.text)

            for item in root.findall(".//item")[:6]:
                raw_t = html.unescape(item.findtext("title") or "").strip()
                raw_link = (item.findtext("link") or "").strip()
                parts = raw_t.rsplit(" - ", 1)
                clean_t = parts[0].strip()
                src_name = parts[1].strip() if len(parts) > 1 else "IPO Review"
                low_t = clean_t.lower()

                real_url = _decode_google_news_url(raw_link)
                if real_url and "google.com" not in real_url:
                    if not any(u == real_url for u, _ in decoded_urls):
                        decoded_urls.append((real_url, src_name))
                elif not out["review_url"]:
                    out["review_url"] = raw_link
                    out["review_source"] = src_name

                if "avoid" in low_t or "skip" in low_t:
                    avoid_hits += 1
                elif "subscribe" in low_t or "apply" in low_t:
                    apply_hits += 1
        except Exception:
            continue

    for real_url, src_name in decoded_urls[:5]:
        if not out["review_url"] or "google.com" in out["review_url"]:
            out["review_url"] = real_url
            out["review_source"] = src_name
        if all(out[k] is not None and out[k] != "—" for k in ("open_date", "lot_size", "pe", "roe_pct", "profit_growth_pct")):
            break
        try:
            art_resp = requests.get(real_url, headers=HEADERS, timeout=12)
            print(f"[IPO FETCH] {symbol} -> {real_url} (status={art_resp.status_code}, len={len(art_resp.text)})")
            if art_resp.status_code == 200 and len(art_resp.text) > 2000:
                _parse_ipo_html_page(art_resp.text, out)
        except Exception as exc:
            print(f"[IPO FETCH ERR] {symbol} -> {real_url}: {exc}")

    _fetch_screener_ipo_metrics(company_name, symbol, out)

    if apply_hits > avoid_hits and apply_hits >= 1:
        out["review_verdict"] = "APPLY"
    elif avoid_hits > apply_hits and avoid_hits >= 2:
        out["review_verdict"] = "AVOID"

    print(
        f"[IPO SUMMARY] {symbol}: dates={out['open_date']}..{out['close_date']}, lot={out['lot_size']}, "
        f"roe={out['roe_pct']}, rev_gr={out['rev_growth_pct']}, pat_gr={out['profit_growth_pct']}, "
        f"de={out['debt_to_equity']}, pe={out['pe']}"
    )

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
    if pe <= 28.0 or (pe <= 35.0 and (roe_pct or 0) >= 16.0 and (profit_growth_pct or 0) >= 15.0):
        return "Reasonable"
    if pe <= 45.0:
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
            "review_source": "IPO Review",
            "review_url": "",
        }

        _enrich_ipo_details(item["company"], item["symbol"], out)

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
