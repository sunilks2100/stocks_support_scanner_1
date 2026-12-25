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

def _extract_rhp_details_from_news(company_name: str) -> dict:
    """
    Queries Google News RSS for RHP details: Open/Close dates, Price Band, Lot Size,
    Issue Size (₹ Cr), Subscription, Pre-IPO P/E, ROE %, Sales/PAT Growth %, D/E, GMP, and Verdict.
    """
    short_name = re.sub(r"\b(limited|ltd|india|industries|industry|technologies)\b", "", company_name, flags=re.I).strip()
    queries = [
        f'"{short_name}" IPO price band lot size issue size crore',
        f'"{short_name}" IPO review subscribe OR avoid OR PE OR ROE OR GMP',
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

    for q in queries:
        try:
            rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
            r = requests.get(rss_url, headers=HEADERS, timeout=14)
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.text)

            for item in root.findall(".//item")[:10]:
                raw_t = html.unescape(item.findtext("title") or "").strip()
                desc_t = html.unescape(re.sub(r"<[^>]+>", " ", item.findtext("description") or "")).strip()
                link = (item.findtext("link") or "").strip()
                parts = raw_t.rsplit(" - ", 1)
                clean_t = parts[0].strip()
                src_name = parts[1].strip() if len(parts) > 1 else "IPO News"
                combined = f"{clean_t} {desc_t}"
                low_t = combined.lower()

                # 1. Dates
                if out["open_date"] == "—":
                    od, cd, st = _parse_date_range(combined)
                    if od != "—":
                        out["open_date"], out["close_date"], out["status"] = od, cd, st

                # 2. Price band
                if out["price_band"] == "—":
                    m_pb = re.search(r"(?:₹|rs\.?\s*)(\d[\d,]*)\s*(?:[-–to]+)\s*(?:₹|rs\.?\s*)?(\d[\d,]*)", low_t)
                    if m_pb:
                        low_p = float(m_pb.group(1).replace(",", ""))
                        high_p = float(m_pb.group(2).replace(",", ""))
                        if 5 <= low_p <= high_p <= 20000:
                            out["price_band"] = f"₹{int(low_p):,} – ₹{int(high_p):,}"
                            out["price_high"] = high_p

                # 3. Lot size
                if out["lot_size"] is None:
                    m_lot = re.search(r"lot\s*(?:size)?\s*(?:of|is|:|-)?\s*(\d[\d,]*)\s*shares?", low_t)
                    if m_lot:
                        val_lot = int(m_lot.group(1).replace(",", ""))
                        if 1 <= val_lot <= 50000:
                            out["lot_size"] = val_lot

                # 4. Issue size in ₹ Crore
                if out["issue_size_cr"] is None:
                    m_sz = re.search(r"(?:issue\s*size|ipo\s*size|raise|worth|of)\s*(?:₹|rs\.?\s*)?(\d[\d,]*\.?\d*)\s*(?:crore|cr\b)", low_t)
                    if m_sz:
                        val_sz = float(m_sz.group(1).replace(",", ""))
                        if 1 <= val_sz <= 100000:
                            out["issue_size_cr"] = round(val_sz, 2)

                # 5. Live subscription multiplier
                if out["sub_total"] is None:
                    m_sub = re.search(r"subscribed\s*(\d+(?:\.\d+)?)\s*(?:times|x\b)", low_t)
                    if m_sub:
                        out["sub_total"] = round(float(m_sub.group(1)), 2)

                # 6. Pre-IPO Valuation & Ratios (P/E, ROE, Revenue/PAT Growth, D/E)
                if out["pe"] is None:
                    m_pe = re.search(r"(?:p/e|pe\s*ratio|price[- ]to[- ]earnings)\s*(?:of|at|is|:|-)?\s*(\d+(?:\.\d+)?)x?", low_t)
                    if m_pe:
                        pe_v = float(m_pe.group(1))
                        if 1 <= pe_v <= 300:
                            out["pe"] = round(pe_v, 1)

                if out["roe_pct"] is None:
                    m_roe = re.search(r"(?:roe|return on equity)\s*(?:of|at|is|stood at|:|-)?\s*(\d+(?:\.\d+)?)\s*%", low_t)
                    if m_roe:
                        out["roe_pct"] = round(float(m_roe.group(1)), 1)

                if out["rev_growth_pct"] is None:
                    m_rev = re.search(r"revenue\s*(?:grew|growth|rose|jumped|up)\s*(?:by)?\s*(\d+(?:\.\d+)?)\s*%", low_t)
                    if m_rev:
                        out["rev_growth_pct"] = round(float(m_rev.group(1)), 1)

                if out["profit_growth_pct"] is None:
                    m_pat = re.search(r"(?:pat|profit|net profit)\s*(?:grew|growth|rose|jumped|surged|up)\s*(?:by)?\s*(\d+(?:\.\d+)?)\s*%", low_t)
                    if m_pat:
                        out["profit_growth_pct"] = round(float(m_pat.group(1)), 1)

                if out["debt_to_equity"] is None:
                    m_de = re.search(r"debt[- ]to[- ]equity\s*(?:of|at|is|:|-)?\s*(\d+(?:\.\d+)?)", low_t)
                    if m_de:
                        out["debt_to_equity"] = round(float(m_de.group(1)), 2)

                # 7. GMP
                if out["gmp_text"] == "—":
                    m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", low_t)
                    if m_gmp:
                        out["gmp_text"] = f"₹{m_gmp.group(1)}"

                # 8. Review verdict & link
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
