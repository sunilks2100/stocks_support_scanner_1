import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import requests

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

IST = timezone(timedelta(hours=5, minutes=30))
SCREENER_BASE = "https://www." + "screener.in"
GNEWS_RSS_BASE = "https://news." + "google.com" + "/rss/search"
CHITTORGARH_URL = "https://www." + "chittorgarh.com" + "/report/ipo-in-india-list-main-board-sme/82/"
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


def _parse_date_range(date_text: str) -> tuple[str, str, str]:
    if not date_text:
        return "—", "—", "UPCOMING"
    clean = re.sub(r"\s+", " ", date_text).strip()
    now_ist = datetime.now(IST)
    year = now_ist.year

    # Pattern 1: "28 - 30 Dec" or "28 Dec - 30 Dec 2026"
    m = re.search(
        r"(\d{1,2})(?:\s+([A-Za-z]{3}))?\s*[-–to]+\s*(\d{1,2})\s+([A-Za-z]{3})(?:,?\s*(\d{4}))?",
        clean,
        re.IGNORECASE,
    )
    if m:
        d1, mon1, d2, mon2, yr = m.groups()
        mon1 = (mon1 or mon2).title()
        mon2 = mon2.title()
        yr = int(yr) if yr else year
        open_str = f"{int(d1):02d} {mon1} {yr}"
        close_str = f"{int(d2):02d} {mon2} {yr}"
        return open_str, close_str, _compute_status(open_str, close_str, now_ist)

    # Pattern 2: "Dec 28, 2026 - Dec 30, 2026" or "December 28 to 30"
    m2 = re.search(
        r"([A-Za-z]{3,9})\s+(\d{1,2})(?:,?\s*(\d{4}))?\s*[-–to]+\s*(?:([A-Za-z]{3,9})\s+)?(\d{1,2})(?:,?\s*(\d{4}))?",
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


def _fetch_dates_and_reviews_from_news(company_name: str) -> dict:
    """Fetches IPO open/close dates, price band, GMP, and brokerage verdict from Google News RSS."""
    short_name = re.sub(r"\b(limited|ltd|india|industries|industry|technologies)\b", "", company_name, flags=re.I).strip()
    q = f'"{short_name}" IPO open close date price band OR GMP OR review'
    open_d, close_d, status = "—", "—", "UPCOMING"
    price_band = "—"
    verdict = "NEUTRAL"
    review_source = "IPO Review"
    review_url = f"{GNEWS_RSS_BASE}?q={quote(q)}"
    gmp_text = "—"

    try:
        rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
        r = requests.get(rss_url, headers=HEADERS, timeout=14)
        if r.status_code == 200:
            root = ET.fromstring(r.text)
            apply_hits, avoid_hits = 0, 0
            found_link = False

            for item in root.findall(".//item")[:10]:
                raw_t = html.unescape(item.findtext("title") or "").strip()
                desc_t = html.unescape(re.sub(r"<[^>]+>", " ", item.findtext("description") or "")).strip()
                link = (item.findtext("link") or "").strip()
                parts = raw_t.rsplit(" - ", 1)
                clean_t = parts[0].strip()
                src_name = parts[1].strip() if len(parts) > 1 else "IPO News"
                combined = f"{clean_t} {desc_t}"
                low_t = combined.lower()

                if open_d == "—":
                    od, cd, st = _parse_date_range(combined)
                    if od != "—":
                        open_d, close_d, status = od, cd, st

                if price_band == "—":
                    m_pb = re.search(r"(?:₹|rs\.?\s*)(\d[\d,]*)\s*(?:[-–to]+)\s*(?:₹|rs\.?\s*)?(\d[\d,]*)", low_t)
                    if m_pb:
                        price_band = f"₹{m_pb.group(1)} – ₹{m_pb.group(2)}"

                if not found_link and ("review" in low_t or "subscribe" in low_t or "avoid" in low_t or "gmp" in low_t):
                    review_url = link
                    review_source = src_name
                    found_link = True

                if "avoid" in low_t or "skip" in low_t or "expensive" in low_t:
                    avoid_hits += 1
                elif "subscribe" in low_t or "apply" in low_t:
                    apply_hits += 1

                if gmp_text == "—":
                    m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", low_t)
                    if m_gmp:
                        gmp_text = f"₹{m_gmp.group(1)}"

            if apply_hits > avoid_hits and apply_hits >= 1:
                verdict = "APPLY"
            elif avoid_hits > apply_hits and avoid_hits >= 1:
                verdict = "AVOID"
    except Exception:
        pass

    return {
        "open_date": open_d,
        "close_date": close_d,
        "status": status,
        "price_band": price_band,
        "review_verdict": verdict,
        "review_source": review_source,
        "review_url": review_url,
        "gmp_text": gmp_text,
    }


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
                    "price_band": str(item.get("priceRange") or item.get("issuePrice") or "—").strip(),
                    "sub_total": sub_num,
                })
    except Exception as exc:
        print(f"[IPO] NSE API warning: {exc}")
    return items_out


def _fetch_screener_ipo_metrics(company_name: str, symbol: str) -> dict:
    out = {"roe_pct": None, "rev_growth_pct": None, "profit_growth_pct": None, "debt_to_equity": None, "pe": None}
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

            out["pe"] = _extract_ratio(r"Stock P/E")
            out["roe_pct"] = _extract_ratio(r"ROE")
            out["debt_to_equity"] = _extract_ratio(r"Debt to equity")

            m_sales = re.search(r"Compounded Sales Growth.*?(?:TTM|3 Years):\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
            if m_sales:
                out["rev_growth_pct"] = round(float(m_sales.group(1)), 1)

            m_pat = re.search(r"Compounded Profit Growth.*?(?:TTM|3 Years):\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
            if m_pat:
                out["profit_growth_pct"] = round(float(m_pat.group(1)), 1)
            break
        except Exception:
            continue
    return out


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

        news_info = _fetch_dates_and_reviews_from_news(item["company"])
        open_d = item["open_date"] if item["open_date"] != "—" else news_info["open_date"]
        close_d = item["close_date"] if item["close_date"] != "—" else news_info["close_date"]
        status = news_info["status"] if item["open_date"] == "—" else item["status"]
        if status == "CLOSED":
            continue

        metrics = _fetch_screener_ipo_metrics(item["company"], item["symbol"])
        val_label = _score_ipo_valuation(
            metrics.get("pe"), metrics.get("roe_pct"), metrics.get("profit_growth_pct")
        )

        ipos.append({
            "symbol": item["symbol"],
            "company": item["company"],
            "board": item["board"],
            "open_date": open_d,
            "close_date": close_d,
            "status": status,
            "price_band": item["price_band"] if item["price_band"] != "—" else news_info["price_band"],
            "lot_size": None,
            "min_investment": None,
            "issue_size_cr": None,
            "sub_total": item.get("sub_total"),
            "roe_pct": metrics.get("roe_pct"),
            "rev_growth_pct": metrics.get("rev_growth_pct"),
            "profit_growth_pct": metrics.get("profit_growth_pct"),
            "debt_to_equity": metrics.get("debt_to_equity"),
            "pe": metrics.get("pe"),
            "valuation_label": val_label,
            "gmp_text": news_info["gmp_text"],
            "review_verdict": news_info["review_verdict"],
            "review_source": news_info["review_source"],
            "review_url": news_info["review_url"],
        })

    status_rank = {"CLOSING TODAY": 0, "OPEN NOW": 1, "UPCOMING": 2}
    ipos.sort(key=lambda x: (status_rank.get(x.get("status", "UPCOMING"), 3), x.get("open_date", "9999")))
    print(f"[UPCOMING IPOS] Loaded {len(ipos)} Open & Upcoming IPOs (Mainboard + SME)")
    return ipos
