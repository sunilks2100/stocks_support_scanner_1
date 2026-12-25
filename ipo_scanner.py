import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import requests

IST = timezone(timedelta(hours=5, minutes=30))
GNEWS_RSS_BASE = "https://news." + "google.com" + "/rss/search"
NSE_BASE = "https://www." + "nseindia.com"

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

    # "28 Dec 2026" or "28 December 2026" or "28-Dec-2026"
    m1 = re.search(r"(\d{1,2})[\s\-]+([A-Za-z]{3,9})[\s,\-]+(\d{4})?", clean)
    if m1:
        d, mon, yr = m1.groups()
        return f"{int(d):02d} {mon[:3].title()} {int(yr) if yr else year}"

    # "Dec 28, 2026" or "December 28 2026"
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

    # Pattern 1: "28 - 30 Dec" or "28 Dec - 30 Dec 2026" or "28 Dec 2026 to 30 Dec 2026"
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

    # Pattern 2: "Dec 28, 2026 - Dec 30, 2026" or "December 28 to 30, 2026"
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

def _scrape_article_body_text(google_news_link: str) -> str:
    """Follows redirect (when direct) and extracts plain text from the article body."""
    try:
        resp = requests.get(google_news_link, headers=HEADERS, timeout=12, allow_redirects=True)
        if resp.status_code == 200 and "google.com" not in resp.url:
            cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", resp.text, flags=re.S | re.I)
            cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", cleaned, flags=re.S | re.I)
            plain = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
            return re.sub(r"\s+", " ", plain).strip()[:25000]
    except Exception:
        pass
    return ""

def _extract_metrics_from_text(text: str, out: dict):
    """Extracts Dates, Lot Size, Issue Size, Subscription, P/E, ROE, Growth, D/E, and GMP from text."""
    if not text:
        return
    low = text.lower()
    now_ist = datetime.now(IST)

    # 1. Open / Close Dates
    if out["open_date"] == "—":
        od, cd, st = _parse_date_range(text)
        if od != "—":
            out["open_date"], out["close_date"], out["status"] = od, cd, st

    if out["open_date"] == "—":
        m_open = re.search(r"(?:open\s*date|opens\s*on|bidding\s*starts)\s*[:\-]?\s*([A-Za-z0-9,\s\-]{6,22})", text, re.I)
        m_close = re.search(r"(?:close\s*date|closes\s*on|bidding\s*ends)\s*[:\-]?\s*([A-Za-z0-9,\s\-]{6,22})", text, re.I)
        if m_open and m_close:
            od = _parse_single_date(m_open.group(1))
            cd = _parse_single_date(m_close.group(1))
            if od != "—" and cd != "—":
                out["open_date"] = od
                out["close_date"] = cd
                out["status"] = _compute_status(od, cd, now_ist)

    # 2. Lot Size
    if out["lot_size"] is None:
        m_lot = re.search(r"(?:lot\s*size|market\s*lot|minimum\s*order\s*quantity)\s*[:\-]?\s*(\d[\d,]*)\s*(?:shares|equity)?", low)
        if m_lot:
            v = int(m_lot.group(1).replace(",", ""))
            if 1 <= v <= 50000:
                out["lot_size"] = v

    # 3. Issue Size (₹ Cr)
    if out["issue_size_cr"] is None:
        m_sz = re.search(r"(?:issue\s*size|total\s*issue|ipo\s*size|aggregating\s*up\s*to)\s*[:\-]?\s*(?:₹|rs\.?\s*)?(\d[\d,]*\.?\d*)\s*(?:crore|cr\b)", low)
        if m_sz:
            v = float(m_sz.group(1).replace(",", ""))
            if 1 <= v <= 100000:
                out["issue_size_cr"] = round(v, 2)

    # 4. Subscription
    if out["sub_total"] is None:
        m_sub = re.search(r"(?:subscribed|total\s*subscription)\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*(?:times|x\b)", low)
        if m_sub:
            out["sub_total"] = round(float(m_sub.group(1)), 2)

    # 5. Valuation P/E
    if out["pe"] is None:
        m_pe = re.search(r"(?:p/e\s*ratio|post[- ]issue\s*p/e|asking\s*p/e|p/e)\s*[:\-]?\s*(\d+(?:\.\d+)?)x?", low)
        if m_pe:
            v = float(m_pe.group(1))
            if 1 <= v <= 300:
                out["pe"] = round(v, 1)

    # 6. ROE %
    if out["roe_pct"] is None:
        m_roe = re.search(r"(?:roe|return\s*on\s*equity|ronw)\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*%", low)
        if m_roe:
            v = float(m_roe.group(1))
            if 0 < v <= 150:
                out["roe_pct"] = round(v, 1)

    # 7. Revenue Growth %
    if out["rev_growth_pct"] is None:
        m_rev = re.search(r"(?:revenue|sales|topline)\s*(?:cagr|grew|growth|rose|increased)\s*(?:of|by)?\s*(\d+(?:\.\d+)?)\s*%", low)
        if m_rev:
            out["rev_growth_pct"] = round(float(m_rev.group(1)), 1)

    # 8. Profit / PAT Growth %
    if out["profit_growth_pct"] is None:
        m_pat = re.search(r"(?:pat|net\s*profit|profit\s*after\s*tax)\s*(?:cagr|grew|growth|rose|increased)\s*(?:of|by)?\s*(\d+(?:\.\d+)?)\s*%", low)
        if m_pat:
            out["profit_growth_pct"] = round(float(m_pat.group(1)), 1)

    # 9. Debt / Equity
    if out["debt_to_equity"] is None:
        m_de = re.search(r"(?:debt\s*(?:to|/)\s*equity|d/e\s*ratio)\s*[:\-]?\s*(\d+(?:\.\d+)?)", low)
        if m_de:
            v = float(m_de.group(1))
            if 0 <= v <= 20:
                out["debt_to_equity"] = round(v, 2)

    # 10. GMP
    if out["gmp_text"] == "—":
        m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", low)
        if m_gmp:
            out["gmp_text"] = f"₹{m_gmp.group(1)}"

def _extract_rhp_details_from_news(company_name: str) -> dict:
    short_name = re.sub(r"\b(limited|ltd|india|industries|industry|technologies)\b", "", company_name, flags=re.I).strip()
    queries = [
        f'"{short_name}" IPO open date close date lot size issue size',
        f'"{short_name}" IPO review subscribe OR avoid OR PE OR ROE',
    ]

    out = {
        "open_date": "—",
        "close_date": "—",
        "status": "UPCOMING",
        "price_band": "—",
        "price_high": None,
        "lot_size": None,
        "issue_size_cr": None,
        "sub_total": None,
        "pe": None,
        "roe_pct": None,
        "rev_growth_pct": None,
        "profit_growth_pct": None,
        "debt_to_equity": None,
        "gmp_text": "—",
        "review_verdict": "NEUTRAL",
        "review_source": "IPO Review",
        "review_url": f"{GNEWS_RSS_BASE}?q={quote(queries[1])}",
    }

    apply_hits, avoid_hits = 0, 0
    found_review_link = False
    candidate_links = []

    for q in queries:
        try:
            rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
            r = requests.get(rss_url, headers=HEADERS, timeout=14)
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.text)

            for item in root.findall(".//item")[:8]:
                raw_t = html.unescape(item.findtext("title") or "").strip()
                desc_t = html.unescape(re.sub(r"<[^>]+>", " ", item.findtext("description") or "")).strip()
                link = (item.findtext("link") or "").strip()
                parts = raw_t.rsplit(" - ", 1)
                clean_t = parts[0].strip()
                src_name = parts[1].strip() if len(parts) > 1 else "IPO News"
                combined = f"{clean_t} {desc_t}"
                low_t = combined.lower()

                _extract_metrics_from_text(combined, out)

                if link and len(candidate_links) < 3:
                    candidate_links.append(link)

                if not found_review_link and ("review" in low_t or "subscribe" in low_t or "avoid" in low_t):
                    out["review_url"] = link
                    out["review_source"] = src_name
                    found_review_link = True

                if "avoid" in low_t or "skip" in low_t or "expensive" in low_t:
                    avoid_hits += 1
                elif "subscribe" in low_t or "apply" in low_t:
                    apply_hits += 1
        except Exception:
            continue

    # Fetch full article text for up to 2 links if key RHP fields are still missing
    for link in candidate_links[:2]:
        if all(out[k] is not None and out[k] != "—" for k in ("open_date", "lot_size", "issue_size_cr", "pe")):
            break
        body_txt = _scrape_article_body_text(link)
        if body_txt:
            _extract_metrics_from_text(body_txt, out)

    if apply_hits > avoid_hits and apply_hits >= 1:
        out["review_verdict"] = "APPLY"
    elif avoid_hits > apply_hits and avoid_hits >= 1:
        out["review_verdict"] = "AVOID"

    return out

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

        rhp = _extract_rhp_details_from_news(item["company"])
        open_d = item["open_date"] if item["open_date"] != "—" else rhp["open_date"]
        close_d = item["close_date"] if item["close_date"] != "—" else rhp["close_date"]
        status = rhp["status"] if item["open_date"] == "—" else item["status"]
        if status == "CLOSED":
            continue

        price_band = item["price_band"] if item["price_band"] != "—" else rhp["price_band"]
        price_high = item["price_high"] or rhp["price_high"]
        lot_size = item["lot_size"] or rhp["lot_size"]
        min_inv = int(price_high * lot_size) if (price_high and lot_size) else None
        issue_size_cr = item["issue_size_cr"] if item["issue_size_cr"] is not None else rhp["issue_size_cr"]
        sub_total = item["sub_total"] if item["sub_total"] is not None else rhp["sub_total"]

        val_label = _score_ipo_valuation(rhp["pe"], rhp["roe_pct"], rhp["profit_growth_pct"])

        ipos.append({
            "symbol": item["symbol"],
            "company": item["company"],
            "board": item["board"],
            "open_date": open_d,
            "close_date": close_d,
            "status": status,
            "price_band": price_band,
            "lot_size": lot_size,
            "min_investment": min_inv,
            "issue_size_cr": issue_size_cr,
            "sub_total": sub_total,
            "roe_pct": rhp["roe_pct"],
            "rev_growth_pct": rhp["rev_growth_pct"],
            "profit_growth_pct": rhp["profit_growth_pct"],
            "debt_to_equity": rhp["debt_to_equity"],
            "pe": rhp["pe"],
            "valuation_label": val_label,
            "gmp_text": rhp["gmp_text"],
            "review_verdict": rhp["review_verdict"],
            "review_source": rhp["review_source"],
            "review_url": rhp["review_url"],
        })

    status_rank = {"CLOSING TODAY": 0, "OPEN NOW": 1, "UPCOMING": 2}
    ipos.sort(key=lambda x: (status_rank.get(x.get("status", "UPCOMING"), 3), x.get("open_date", "9999")))
    print(f"[UPCOMING IPOS] Loaded {len(ipos)} Open & Upcoming IPOs (Mainboard + SME)")
    return ipos
