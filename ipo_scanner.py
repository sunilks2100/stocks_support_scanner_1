import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote, parse_qs, urlparse, unquote
import requests

IST = timezone(timedelta(hours=5, minutes=30))
NSE_BASE = "https://www." + "nseindia.com"
DDG_HTML_URL = "https://html." + "duckduckgo.com" + "/html/"
GNEWS_RSS_BASE = "https://news." + "google.com" + "/rss/search"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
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

    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", clean)
    if m_iso:
        try:
            return datetime.strptime(m_iso.group(0), "%Y-%m-%d").strftime("%d %b %Y")
        except Exception:
            pass

    m1 = re.search(r"(\d{1,2})[\s\-/]+([A-Za-z]{3,9})[\s,\-/]*(\d{4})?", clean)
    if m1:
        d, mon, yr = m1.groups()
        if mon[:3].lower() in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"):
            return f"{int(d):02d} {mon[:3].title()} {int(yr) if yr else year}"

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

    # "28 - 30 Dec" or "28 Dec - 30 Dec 2026" or "28 Dec 2026 to 30 Dec 2026"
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

    # "Dec 28, 2026 - Dec 30, 2026" or "December 28 to 30"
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

def _unwrap_ddg_url(href: str) -> str:
    if "uddg=" in href:
        qs = parse_qs(urlparse(href).query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    if href.startswith("//"):
        return "https:" + href
    return href

def _extract_metrics_from_text(text: str, out: dict):
    if not text:
        return
    low = text.lower()
    now_ist = datetime.now(IST)

    # 1. Open & Close Dates
    if out["open_date"] == "—":
        od, cd, st = _parse_date_range(text)
        if od != "—":
            out["open_date"], out["close_date"], out["status"] = od, cd, st

    if out["open_date"] == "—":
        m_open = re.search(r"(?:open\s*date|opens\s*on|bidding\s*opens)\s*[:\-]?\s*([A-Za-z0-9,\s\-]{6,22})", text, re.I)
        m_close = re.search(r"(?:close\s*date|closes\s*on|bidding\s*closes)\s*[:\-]?\s*([A-Za-z0-9,\s\-]{6,22})", text, re.I)
        if m_open and m_close:
            od = _parse_single_date(m_open.group(1))
            cd = _parse_single_date(m_close.group(1))
            if od != "—" and cd != "—":
                out["open_date"], out["close_date"] = od, cd
                out["status"] = _compute_status(od, cd, now_ist)

    # 2. Lot Size
    if out["lot_size"] is None:
        m_lot = re.search(r"(?:lot\s*size|market\s*lot|minimum\s*lot|bid\s*lot)\s*(?:of|is|:|-)?\s*(\d[\d,]*)\s*(?:shares|equity)?", low)
        if m_lot:
            v = _clean_float(m_lot.group(1))
            if v and 1 <= v <= 50000:
                out["lot_size"] = int(v)

    # 3. Issue Size (₹ Cr)
    if out["issue_size_cr"] is None:
        m_sz = re.search(r"(?:issue\s*size|ipo\s*size|raise|worth|aggregating)\s*(?:of|to|up\s*to|is|:|-)?\s*(?:₹|rs\.?\s*)?(\d[\d,]*\.?\d*)\s*(?:crore|cr\b)", low)
        if m_sz:
            v = _clean_float(m_sz.group(1))
            if v and 1 <= v <= 100000:
                out["issue_size_cr"] = round(v, 2)

    # 4. Subscription
    if out["sub_total"] is None:
        m_sub = re.search(r"subscribed\s*(\d+(?:\.\d+)?)\s*(?:times|x\b)", low)
        if m_sub:
            out["sub_total"] = round(float(m_sub.group(1)), 2)

    # 5. P/E Ratio (prefers post-IPO P/E when both pre & post are mentioned)
    if out["pe"] is None:
        m_post_pe = re.search(r"post[- ]?ipo\s*p/e\s*(?:ratio)?\s*(?:of|at|is|:|-)?\s*(\d+(?:\.\d+)?)x?", low)
        m_gen_pe = re.search(r"(?:p/e\s*ratio|asking\s*p/e|p/e|price[- ]to[- ]earnings)\s*(?:of|at|is|ratio\s*is|:|-)?\s*(\d+(?:\.\d+)?)x?", low)
        m_pe = m_post_pe or m_gen_pe
        if m_pe:
            v = float(m_pe.group(1))
            if 1 <= v <= 300:
                out["pe"] = round(v, 1)

    # 6. ROE / RONW %
    if out["roe_pct"] is None:
        m_roe = re.search(r"(?:roe|ronw|return\s*on\s*equity|return\s*on\s*net\s*worth)\s*(?:of|at|is|stood\s*at|:|-)?\s*(\d+(?:\.\d+)?)\s*%", low)
        if m_roe:
            v = float(m_roe.group(1))
            if 0 < v <= 150:
                out["roe_pct"] = round(v, 1)

    # 7. Revenue Growth %
    if out["rev_growth_pct"] is None:
        m_rev = re.search(r"(?:revenue|sales|topline)\s*(?:cagr|grew|growth|rose|jumped|increased)\s*(?:of|by)?\s*(\d+(?:\.\d+)?)\s*%", low)
        if m_rev:
            out["rev_growth_pct"] = round(float(m_rev.group(1)), 1)

    # 8. Profit / PAT Growth %
    if out["profit_growth_pct"] is None:
        m_pat = re.search(r"(?:pat|net\s*profit|profit\s*after\s*tax|profit)\s*(?:cagr|grew|growth|rose|jumped|surged|increased)\s*(?:of|by)?\s*(\d+(?:\.\d+)?)\s*%", low)
        if m_pat:
            out["profit_growth_pct"] = round(float(m_pat.group(1)), 1)

    # 9. Debt / Equity
    if out["debt_to_equity"] is None:
        m_de = re.search(r"(?:debt\s*(?:to|/)\s*equity|d/e\s*ratio)\s*(?:of|at|is|stood\s*at|:|-)?\s*(\d+(?:\.\d+)?)", low)
        if m_de:
            v = float(m_de.group(1))
            if 0 <= v <= 25:
                out["debt_to_equity"] = round(v, 2)

    # 10. GMP
    if out["gmp_text"] == "—":
        m_gmp = re.search(r"gmp[^₹\d]{0,14}(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)", low)
        if m_gmp:
            out["gmp_text"] = f"₹{m_gmp.group(1)}"

def _enrich_from_web_search(company_name: str, out: dict):
    """Queries DuckDuckGo HTML (direct destination URLs + rich RHP snippets) + Google News RSS fallback."""
    short_name = re.sub(r"\b(limited|ltd|india|industries|industry|technologies)\b", "", company_name, flags=re.I).strip()
    ddg_queries = [
        f"{short_name} IPO open close date lot size issue size",
        f"{short_name} IPO PE ratio ROE PAT growth review",
    ]

    apply_hits, avoid_hits = 0, 0
    found_review_link = False
    direct_urls = []

    for q in ddg_queries:
        try:
            resp = requests.post(DDG_HTML_URL, data={"q": q}, headers=HEADERS, timeout=14)
            if resp.status_code != 200:
                continue
            html_txt = resp.text

            # Extract result links and snippets from DuckDuckGo HTML
            links = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html_txt, flags=re.S | re.I)
            snippets = re.findall(r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>', html_txt, flags=re.S | re.I)

            for idx, (raw_href, raw_title) in enumerate(links[:6]):
                real_url = _unwrap_ddg_url(raw_href)
                title_clean = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw_title))).strip()
                snip_clean = ""
                if idx < len(snippets):
                    snip_clean = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", snippets[idx]))).strip()

                combined = f"{title_clean} {snip_clean}"
                low = combined.lower()
                _extract_metrics_from_text(combined, out)

                if real_url.startswith("http") and len(direct_urls) < 3:
                    direct_urls.append(real_url)

                if not found_review_link and ("review" in low or "subscribe" in low or "avoid" in low or "ipo" in low):
                    out["review_url"] = real_url
                    domain = urlparse(real_url).netloc.replace("www.", "")
                    out["review_source"] = domain.split(".")[0].title() if domain else "IPO Review"
                    found_review_link = True

                if "avoid" in low or "skip" in low:
                    avoid_hits += 1
                elif "subscribe" in low or "apply" in low:
                    apply_hits += 1
        except Exception as exc:
            print(f"[IPO] DDG search warning for {company_name}: {exc}")

    # Scrape up to 2 direct pages for any remaining fields (dates, lot size, P/E, ROE, growth)
    for url in direct_urls[:2]:
        if all(out[k] is not None and out[k] != "—" for k in ("open_date", "lot_size", "pe", "roe_pct", "profit_growth_pct")):
            break
        try:
            art_resp = requests.get(url, headers=HEADERS, timeout=12)
            if art_resp.status_code == 200:
                cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", art_resp.text, flags=re.S | re.I)
                cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", cleaned, flags=re.S | re.I)
                plain = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cleaned))).strip()
                _extract_metrics_from_text(plain[:25000], out)
        except Exception:
            continue

    # Google News RSS fallback if no review URL or dates found yet
    if not out["review_url"] or out["open_date"] == "—":
        try:
            q_rss = f'"{short_name}" IPO open close date review'
            rss_url = f"{GNEWS_RSS_BASE}?q={quote(q_rss)}&hl=en-IN&gl=IN&ceid=IN:en"
            r = requests.get(rss_url, headers=HEADERS, timeout=12)
            if r.status_code == 200:
                root = ET.fromstring(r.text)
                for item in root.findall(".//item")[:5]:
                    raw_t = html.unescape(item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    parts = raw_t.rsplit(" - ", 1)
                    _extract_metrics_from_text(parts[0], out)
                    if not out["review_url"] and link:
                        out["review_url"] = link
                        out["review_source"] = parts[1].strip() if len(parts) > 1 else "IPO News"
        except Exception:
            pass

    if apply_hits > avoid_hits and apply_hits >= 1:
        out["review_verdict"] = "APPLY"
    elif avoid_hits > apply_hits and avoid_hits >= 2:
        out["review_verdict"] = "AVOID"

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

        _enrich_from_web_search(item["company"], out)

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
