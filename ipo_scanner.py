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
CHITTO_API_BASE = "https://webnodejs." + "chittorgarh.com" + "/cloud/report/data-read/82/1"
CHITTO_WEB_BASE = "https://www." + "chittorgarh.com"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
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

def _norm_company_key(name: str) -> str:
    s = re.sub(r"<[^>]+>", " ", str(name or ""))
    s = re.sub(r"\b(limited|ltd|india|industries|industry|technologies|technology|private|pvt|ipo)\b", "", s, flags=re.I)
    return re.sub(r"[^a-z0-9]", "", s.lower())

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
    clean = re.sub(r"<[^>]+>", " ", str(text))
    clean = re.sub(r"\s+", " ", clean).strip()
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
    clean = re.sub(r"<[^>]+>", " ", str(date_text))
    clean = re.sub(r"\s+", " ", clean).strip()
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

def _fetch_chittorgarh_index() -> dict[str, dict]:
    now_ist = datetime.now(IST)
    yr = now_ist.year
    fy_str = f"{yr}-{str(yr + 1)[-2:]}" if now_ist.month >= 4 else f"{yr - 1}-{str(yr)[-2:]}"
    mapping = {}

    for url in (
        f"{CHITTO_API_BASE}/{now_ist.month}/{yr}/{fy_str}/0/all/0?search=&v=15-03",
        f"{CHITTO_API_BASE}/1/{yr}/{fy_str}/0/all/0?search=&v=15-03",
    ):
        try:
            r = requests.get(url, headers={**HEADERS, "Accept": "application/json"}, timeout=15)
            if r.status_code != 200:
                continue
            data = r.json()
            rows = data.get("reportTableData", []) if isinstance(data, dict) else []
            for row in rows:
                raw_comp = str(row.get("Company") or row.get("IPO") or "")
                key = _norm_company_key(raw_comp)
                if not key:
                    continue
                href_m = re.search(r'href=["\']([^"\']+)["\']', raw_comp, re.I)
                detail_url = ""
                if href_m:
                    h = href_m.group(1)
                    detail_url = h if h.startswith("http") else f"{CHITTO_WEB_BASE}{h}"

                open_d = _parse_single_date(row.get("Opening Date") or row.get("Open Date") or "")
                close_d = _parse_single_date(row.get("Closing Date") or row.get("Close Date") or "")
                lot_v = _clean_float(row.get("Lot Size"))
                sz_v = _clean_float(row.get("Issue Amount (Rs.cr.)") or row.get("Issue Size (Rs Cr)"))

                mapping[key] = {
                    "open_date": open_d,
                    "close_date": close_d,
                    "lot_size": int(lot_v) if (lot_v and 1 <= lot_v <= 50000) else None,
                    "issue_size_cr": round(sz_v, 2) if (sz_v and 1 <= sz_v < 100000) else None,
                    "detail_url": detail_url,
                }
            if mapping:
                break
        except Exception:
            pass
    return mapping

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

def _classify_verdict_label(text: str) -> str | None:
    t = str(text or "").strip().lower()
    if not t:
        return None
    if any(k in t for k in ("do not apply", "not apply", "avoid", "skip", "not recommended")):
        return "AVOID"
    if any(k in t for k in ("may apply", "neutral", "hold", "long term only", "risky")):
        return "NEUTRAL"
    if any(k in t for k in ("subscribe", "apply", "buy", "recommend")):
        return "APPLY"
    return None

def _add_anchor_investor(out: dict, name: str, amount_cr: float | None = None):
    clean_name = re.sub(r"\s+", " ", str(name or "")).strip(" -–:•,")
    if len(clean_name) < 5 or len(clean_name) > 95:
        return
    low = clean_name.lower()
    blocked_terms = (
        "total", "investor name", "anchor investor", "anchor portion", "category",
        "sr. no", "s.no", "particulars", "scheme", "reservation", "shares offered",
        "sebi", "exchange", "book running", "lead manager", "registrar", "syndicate",
        "ipo", "issue", "bid", "cut-off", "allotment", "basis", "including",
        "qualified", "qib", "retail", "institutional", "non-institutional", "portion",
        "investment by"
    )
    if any(skip in low for skip in blocked_terms):
        return
    valid_inst_tags = (
        "mutual fund", "amc", "asset management", "insurance", "fund", "goldman",
        "morgan stanley", "nomura", "jpmorgan", "fidelity", "blackrock",
        "societe generale", "copthall", "citigroup", "bnp paribas",
        "abu dhabi", "government of singapore"
    )
    if not any(tag in low for tag in valid_inst_tags):
        return
    existing = out.setdefault("anchor_investors", [])
    norm_new = re.sub(r"[^a-z0-9]", "", low)
    if any(re.sub(r"[^a-z0-9]", "", item["name"].lower()) == norm_new for item in existing):
        return
    existing.append({
        "name": clean_name,
        "amount_cr": round(amount_cr, 2) if (amount_cr is not None and amount_cr > 0) else None,
    })


def _parse_ipo_html_or_text(raw_content: str, out: dict, votes_by_source: dict):
    now_ist = datetime.now(IST)
    tables = _parse_html_tables(raw_content)
    rev_series, pat_series, nw_series, debt_series = [], [], [], []

    for tbl in tables:
        if len(tbl) < 2:
            continue
        header_row = tbl[0]
        header_joined = " ".join(header_row).lower()

        # 1. Anchor Investor Allocation Table
        if "anchor" in header_joined and any(k in header_joined for k in ("investor", "fund", "name", "amount", "shares", "allot")):
            name_col = next((i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("investor", "fund", "name", "entity"))), 0)
            amt_col = next((i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("amount", "rs", "cr", "value"))), None)
            for row in tbl[1:]:
                if len(row) <= name_col:
                    continue
                inv_name = row[name_col]
                if inv_name.isdigit() and len(row) > name_col + 1:
                    inv_name = row[name_col + 1]
                amt_val = _clean_float(row[amt_col]) if (amt_col is not None and len(row) > amt_col) else None
                _add_anchor_investor(out, inv_name, amt_val)

        # 2. Live Category Subscription Table (QIB / NII / Retail / Total)
        if any(k in header_joined for k in ("subscription", "times", "bidding", "qib", "retail")):
            sub_col = next((i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("subscription", "times", "total", "sub"))), len(header_row) - 1)
            for row in tbl[1:]:
                if len(row) <= sub_col:
                    continue
                cat = row[0].lower()
                val = _clean_float(row[sub_col])
                if val is None or val < 0 or val > 5000:
                    continue
                if any(k in cat for k in ("qualified", "qib")):
                    out["sub_qib"] = round(val, 2)
                elif any(k in cat for k in ("non-institutional", "non institutional", "nii", "hni")):
                    out["sub_nii"] = round(val, 2)
                elif any(k in cat for k in ("retail", "rii", "individual")):
                    out["sub_retail"] = round(val, 2)
                elif "total" in cat and out["sub_total"] is None:
                    out["sub_total"] = round(val, 2)

        # 3. Broker / Analyst Review Table
        if any(k in header_joined for k in ("recommend", "review", "broker", "rating", "verdict", "subscribe")):
            # Case A: Chittorgarh summary table ["Review By", "Subscribe", "Neutral", "Avoid"]
            sub_idx = next((i for i, h in enumerate(header_row) if "subscribe" in h.lower() and "may" not in h.lower()), None)
            neu_idx = next((i for i, h in enumerate(header_row) if any(w in h.lower() for w in ("neutral", "may apply"))), None)
            avo_idx = next((i for i, h in enumerate(header_row) if "avoid" in h.lower()), None)
            if sub_idx is not None and (neu_idx is not None or avo_idx is not None):
                for row in tbl[1:]:
                    if not row or "broker" not in row[0].lower():
                        continue
                    s_cnt = int(_clean_float(row[sub_idx]) or 0) if len(row) > sub_idx else 0
                    n_cnt = int(_clean_float(row[neu_idx]) or 0) if (neu_idx is not None and len(row) > neu_idx) else 0
                    a_cnt = int(_clean_float(row[avo_idx]) or 0) if (avo_idx is not None and len(row) > avo_idx) else 0
                    for idx_b in range(s_cnt):
                        votes_by_source[f"chitto_broker_apply_{idx_b}"] = "APPLY"
                    for idx_b in range(n_cnt):
                        votes_by_source[f"chitto_broker_neutral_{idx_b}"] = "NEUTRAL"
                    for idx_b in range(a_cnt):
                        votes_by_source[f"chitto_broker_avoid_{idx_b}"] = "AVOID"
            else:
                # Case B: Individual broker rows ["Brokerage Name", "Subscribe / Neutral / Avoid"]
                rec_col = next(
                    (i for i, h in enumerate(header_row) if any(k in h.lower() for k in ("recommend", "rating", "verdict", "status", "review"))),
                    1 if len(header_row) > 1 else 0,
                )
                for row in tbl[1:]:
                    if len(row) <= rec_col:
                        continue
                    reviewer = re.sub(r"[^a-z0-9]", "", row[0].lower())
                    if not reviewer or reviewer in ("total", "summary", "broker", "reviewer", "members"):
                        continue
                    vote = _classify_verdict_label(row[rec_col])
                    if vote:
                        votes_by_source[reviewer] = vote

        # 4. Multi-year Financial Summary Table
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
                nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", v) if 1 <= float(x) <= 300]
                if nums:
                    out["pe"] = round(nums[-1], 1)

            if out["debt_to_equity"] is None and any(w in k for w in ("debt/equity", "debt to equity", "d/e")):
                num = _clean_float(v)
                if num is not None and 0 <= num <= 25:
                    out["debt_to_equity"] = round(num, 2)

            if out.get("_eps") is None and "eps" in k:
                nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", v) if float(x) > 0]
                if nums:
                    out["_eps"] = nums[-1]

    cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", raw_content, flags=re.S | re.I)
    cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", cleaned, flags=re.S | re.I)
    plain = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cleaned))).strip()
    low = plain.lower()

    # Extract Mutual Fund / Institutional names mentioned in anchor investor news sentences
    for mf_match in re.finditer(
        r"\b([A-Z][A-Za-z&\.\s]{2,42}?(?:Mutual Fund|Asset Management|AMC|Life Insurance|General Insurance|Capital|Securities|Goldman Sachs|Morgan Stanley|Nomura|JPMorgan|Fidelity|BlackRock|Societe Generale|Copthall|Citigroup|BNP Paribas))\b",
        plain,
    ):
        if "anchor" in low[max(0, mf_match.start() - 250):min(len(low), mf_match.end() + 250)]:
            _add_anchor_investor(out, mf_match.group(1))

    if out["sub_qib"] is None:
        m_qib = re.search(r"\bqib\b[^0-9]{0,20}(\d+(?:\.\d+)?)\s*x\b", low)
        if m_qib:
            out["sub_qib"] = round(float(m_qib.group(1)), 2)

    if out["sub_nii"] is None:
        m_nii = re.search(r"\b(?:nii|hni)\b[^0-9]{0,20}(\d+(?:\.\d+)?)\s*x\b", low)
        if m_nii:
            out["sub_nii"] = round(float(m_nii.group(1)), 2)

    if out["sub_retail"] is None:
        m_rii = re.search(r"\b(?:retail|rii)\b[^0-9]{0,20}(\d+(?:\.\d+)?)\s*x\b", low)
        if m_rii:
            out["sub_retail"] = round(float(m_rii.group(1)), 2)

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
        m_lot = re.search(r"(?:lot\s*size|market\s*lot)\s*(?:of|is|:|-)?\s*(\d[\d,]*)\s*shares?", low)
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

def _fetch_nse_ipo_category_details(sess: requests.Session, symbol: str, out: dict):
    """Fetches category-wise QIB / NII / Retail subscription and Anchor details from NSE."""
    if not symbol:
        return
    try:
        r = sess.get(f"{NSE_BASE}/api/ipo-detail?symbol={quote(symbol)}", timeout=12)
        if r.status_code != 200:
            return
        data = r.json()
        bid_rows = (
            data.get("bidDetails")
            or (data.get("activeIpo") or {}).get("bidDetails")
            or data.get("categoryDetails")
            or []
        )
        if isinstance(bid_rows, list):
            for row in bid_rows:
                cat = str(row.get("category") or row.get("srNo") or "").lower()
                sub_v = _clean_float(row.get("noOfTimes") or row.get("subscription") or row.get("noofTimes"))
                if sub_v is None:
                    continue
                if "qualified" in cat or "qib" in cat:
                    out["sub_qib"] = round(sub_v, 2)
                elif "non institutional" in cat or "non-institutional" in cat or "nii" in cat:
                    out["sub_nii"] = round(sub_v, 2)
                elif "retail" in cat or "rii" in cat:
                    out["sub_retail"] = round(sub_v, 2)
                elif "total" in cat and out["sub_total"] is None:
                    out["sub_total"] = round(sub_v, 2)

        anchor_rows = data.get("anchorDetails") or data.get("anchorInvestors") or []
        if isinstance(anchor_rows, list):
            for a in anchor_rows:
                inv_name = a.get("investorName") or a.get("name") or a.get("mutualFundName")
                amt_v = _clean_float(a.get("amountCr") or a.get("amount"))
                if inv_name:
                    _add_anchor_investor(out, inv_name, amt_v)
    except Exception:
        pass

def _enrich_ipo_details(sess: requests.Session, company_name: str, symbol: str, chitto_map: dict, out: dict):
    comp_key = _norm_company_key(company_name)
    short_name = re.sub(r"\b(limited|ltd|india|industries|industry|technologies)\b", "", company_name, flags=re.I).strip()
    votes_by_source: dict[str, str] = {}

    _fetch_nse_ipo_category_details(sess, symbol, out)

    c_info = chitto_map.get(comp_key)
    if not c_info:
        for k, v in chitto_map.items():
            if comp_key and (comp_key in k or k in comp_key):
                c_info = v
                break
    if c_info:
        if out["open_date"] == "—" and c_info.get("open_date") != "—":
            out["open_date"] = c_info["open_date"]
        if out["close_date"] == "—" and c_info.get("close_date") != "—":
            out["close_date"] = c_info["close_date"]
        if out["lot_size"] is None and c_info.get("lot_size"):
            out["lot_size"] = c_info["lot_size"]
        if out["issue_size_cr"] is None and c_info.get("issue_size_cr"):
            out["issue_size_cr"] = c_info["issue_size_cr"]
        if c_info.get("detail_url"):
            out["review_url"] = c_info["detail_url"]
            out["review_source"] = "Chittorgarh"
            try:
                resp = requests.get(c_info["detail_url"], headers=HEADERS, timeout=14)
                if resp.status_code == 200 and len(resp.text) > 2000:
                    _parse_ipo_html_or_text(resp.text, out, votes_by_source)
            except Exception:
                pass

    rss_queries = [
        f"{short_name} IPO subscribe avoid review",
        f"{short_name} IPO brokerage recommendation rating",
    ]
    decoded_urls = []

    for q in rss_queries:
        try:
            rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
            r = requests.get(rss_url, headers=HEADERS, timeout=12)
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.text)

            for item in root.findall(".//item")[:8]:
                raw_t = html.unescape(item.findtext("title") or "").strip()
                raw_desc = html.unescape(item.findtext("description") or "").strip()
                raw_link = (item.findtext("link") or "").strip()
                parts = raw_t.rsplit(" - ", 1)
                clean_t = parts[0].strip()
                src_name = parts[1].strip() if len(parts) > 1 else "IPO Review"
                src_key = re.sub(r"[^a-z0-9]", "", src_name.lower())

                _parse_ipo_html_or_text(f"{clean_t}. {raw_desc}", out, votes_by_source)

                vote = _classify_verdict_label(f"{clean_t} {raw_desc}")
                if vote and src_key and src_key not in votes_by_source:
                    votes_by_source[src_key] = vote

                real_url = _decode_google_news_url(raw_link)
                if real_url and "google.com" not in real_url:
                    if not any(u == real_url for u, _ in decoded_urls):
                        decoded_urls.append((real_url, src_name))
                elif not out["review_url"]:
                    out["review_url"] = raw_link
                    out["review_source"] = src_name
        except Exception:
            continue

    for real_url, src_name in decoded_urls[:4]:
        if not out["review_url"] or "google.com" in out["review_url"]:
            out["review_url"] = real_url
            out["review_source"] = src_name
        try:
            art_resp = requests.get(real_url, headers=HEADERS, timeout=12)
            if art_resp.status_code == 200 and len(art_resp.text) > 2000:
                _parse_ipo_html_or_text(art_resp.text, out, votes_by_source)
        except Exception:
            continue

    if out["open_date"] != "—" and out["close_date"] != "—":
        out["status"] = _compute_status(out["open_date"], out["close_date"], datetime.now(IST))

    total_votes = len(votes_by_source)
    apply_votes = sum(1 for v in votes_by_source.values() if v == "APPLY")
    avoid_votes = sum(1 for v in votes_by_source.values() if v == "AVOID")

    out["apply_votes"] = apply_votes
    out["total_votes"] = total_votes

    if total_votes == 0:
        out["review_verdict"] = "NEUTRAL (0/0)"
    elif apply_votes > (total_votes / 2):
        out["review_verdict"] = f"APPLY ({apply_votes}/{total_votes})"
    elif avoid_votes > (total_votes / 2):
        out["review_verdict"] = f"AVOID ({apply_votes}/{total_votes})"
    else:
        out["review_verdict"] = f"NEUTRAL ({apply_votes}/{total_votes})"

def _fetch_nse_ipo_data(sess: requests.Session) -> list[dict]:
    items_out = []
    try:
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
    sess = requests.Session()
    sess.headers.update(HEADERS)
    nse_items = _fetch_nse_ipo_data(sess)
    chitto_map = _fetch_chittorgarh_index()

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
            "sub_qib": None,
            "sub_nii": None,
            "sub_retail": None,
            "anchor_investors": [],
            "roe_pct": None,
            "rev_growth_pct": None,
            "profit_growth_pct": None,
            "debt_to_equity": None,
            "pe": None,
            "apply_votes": 0,
            "total_votes": 0,
            "review_verdict": "NEUTRAL (0/0)",
            "review_source": "IPO Review",
            "review_url": "",
        }

        _enrich_ipo_details(sess, item["company"], item["symbol"], chitto_map, out)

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
            "sub_qib": out["sub_qib"],
            "sub_nii": out["sub_nii"],
            "sub_retail": out["sub_retail"],
            "anchor_investors": out["anchor_investors"],
            "roe_pct": out["roe_pct"],
            "rev_growth_pct": out["rev_growth_pct"],
            "profit_growth_pct": out["profit_growth_pct"],
            "debt_to_equity": out["debt_to_equity"],
            "pe": out["pe"],
            "valuation_label": val_label,
            "apply_votes": out["apply_votes"],
            "total_votes": out["total_votes"],
            "review_verdict": out["review_verdict"],
            "review_source": out["review_source"],
            "review_url": out["review_url"],
        })

    status_rank = {"CLOSING TODAY": 0, "OPEN NOW": 1, "UPCOMING": 2}
    ipos.sort(key=lambda x: (status_rank.get(x.get("status", "UPCOMING"), 3), x.get("open_date", "9999")))
    print(f"[UPCOMING IPOS] Loaded {len(ipos)} Open & Upcoming IPOs (Mainboard + SME)")
    return ipos
