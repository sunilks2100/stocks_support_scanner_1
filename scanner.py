import html
import io
import os
import re
import sys
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote
import requests
import numpy as np
import pandas as pd
import yfinance as yf

SCREENER_BASE = "https://www." + "screener.in"
TV_BASE = "https://in." + "tradingview.com"
TV_SCAN_URL = "https://scanner." + "tradingview.com" + "/india/scan"
NSE_BASE = "https://www." + "nseindia.com"
NIFTY_BASE = "https://www." + "niftyindices.com"
GNEWS_RSS_BASE = "https://news." + "google.com" + "/rss/search"
BSE_ANN_URL = "https://api." + "bseindia.com" + "/BseIndiaAPI/api/AnnSubCategoryGetData/w"
BSE_PDF_BASE = "https://www." + "bseindia.com" + "/xml-data/corpfiling/AttachLive/"

INDICES_TO_SCAN = [
    "NIFTY 50", "NIFTY NEXT 50", "NIFTY MIDCAP 150", "NIFTY SMALLCAP 250",
    "NIFTY MICROCAP 250", "NIFTY 500", "NIFTY 1000",
    "NIFTY BANK", "NIFTY IT", "NIFTY PHARMA", "NIFTY AUTO", "NIFTY FMCG",
    "NIFTY METAL", "NIFTY ENERGY", "NIFTY REALTY", "NIFTY PSU BANK", "NIFTY PSE"
]

CUSTOM_SLUGS = {
    "NIFTY MICROCAP 250": "ind_niftymicrocap250_list.csv",
    "NIFTY 1000": "ind_nifty1000_list.csv",
}

CATALYST_RULES = [
    ("M&A / Acquisition", ("acquir", "acquisition", "merger", "merges", "takeover", "buyout", "stake buy", "strategic investment")),
    ("Order / Contract Win", ("order win", "bags order", "wins order", "contract worth", "loa ", "letter of award", "work order", "receipt of order", "award of order")),
    ("Demerger / Spin-off", ("demerger", "demerge", "spin-off", "spinoff", "restructuring")),
    ("Buyback / Bonus / Split", ("buyback", "share repurchase", "bonus issue", "stock split")),
    ("Regulatory / FDA", ("usfda", "fda approval", "regulatory approval", "nod for", "clearance")),
]

NEGATIVE_NEWS_BLOCKLIST = (
    "cancel", "terminat", "call off", "called off", "withdraw", "reject",
    "penalty", "fine ", "sebi order", "court order", "show cause", "fraud",
    "default", "insolvency", "nclt insolvency", "bankrupt", "fire ",
    "accident", "raid", "probe", "investigation", "plunge", "crash",
    "tumble", "slump", "drop", "fall ", "falls", "loss widens", "downgrade",
)

NSE_SESSION = requests.Session()
NSE_SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": f"{NSE_BASE}/",
})
_NSE_COOKIE_WARMED = False
_DEBUG_FUND_COUNT = 0

def _warm_nse_session():
    global _NSE_COOKIE_WARMED
    if not _NSE_COOKIE_WARMED:
        try:
            NSE_SESSION.get(NSE_BASE, timeout=12)
            _NSE_COOKIE_WARMED = True
        except Exception:
            pass

def is_nse_open_today(ist_today) -> bool:
    """Checks weekends and NSE's official trading holiday calendar (works 24/7, even pre-open)."""
    if ist_today.weekday() >= 5:
        return False
    try:
        _warm_nse_session()
        url = f"{NSE_BASE}/api/holiday-master?type=trading"
        resp = NSE_SESSION.get(url, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            today_str = ist_today.strftime("%d-%b-%Y")
            cm_holidays = {h.get("tradingDate", "").strip() for h in data.get("CM", [])}
            if today_str in cm_holidays:
                return False
            return True
    except Exception:
        pass
    if ist_today.hour > 9 or (ist_today.hour == 9 and ist_today.minute >= 30):
        nifty = yf.download("^NSEI", period="5d", interval="1d", progress=False)
        if not nifty.empty:
            return pd.to_datetime(nifty.index[-1]).date() == ist_today.date()
    return True

def build_index_slug(name: str) -> str:
    key = re.sub(r"\s+", " ", name.strip().upper())
    return CUSTOM_SLUGS.get(key, f"ind_{key.lower().replace(' ', '')}list.csv")

def get_index_symbols(index_name: str) -> tuple[list[str], str]:
    key = re.sub(r"\s+", " ", index_name.strip().upper())
    slug = build_index_slug(key)
    csv_url = f"{NIFTY_BASE}/IndexConstituent/{slug}"
    headers = {"User-Agent": "Mozilla/5.0", "Referer": f"{NIFTY_BASE}/"}

    try:
        resp = requests.get(csv_url, headers=headers, timeout=20)
        if resp.status_code == 200 and "Symbol" in resp.text[:300]:
            df_const = pd.read_csv(io.StringIO(resp.text))
            if "Series" in df_const.columns:
                df_const = df_const[df_const["Series"] == "EQ"]
            syms = [
                f"{s.strip()}.NS" for s in df_const["Symbol"].dropna().unique()
                if not str(s).strip().upper().startswith("DUMMY")
            ]
            print(f"[{key}] CSV -> {csv_url} ({len(syms)} stocks)")
            return syms, csv_url
    except Exception:
        pass

    try:
        _warm_nse_session()
        api_url = f"{NSE_BASE}/api/equity-stockIndices?index={quote(key)}"
        data = NSE_SESSION.get(api_url, timeout=15).json().get("data", [])
        syms = [
            f"{item['symbol'].strip()}.NS" for item in data
            if item.get("series") == "EQ" and not str(item.get("symbol", "")).upper().startswith("DUMMY")
        ]
        if syms:
            print(f"[{key}] API -> {api_url} ({len(syms)} stocks)")
            return syms, api_url
    except Exception as exc:
        print(f"[{key}] Skipped ({exc})")

    return [], csv_url

def download_closes_in_chunks(yf_symbols: list[str], chunk_size: int = 250) -> pd.DataFrame:
    frames = []
    for i in range(0, len(yf_symbols), chunk_size):
        batch = yf_symbols[i : i + chunk_size]
        raw = yf.download(batch, period="10y", interval="1d", auto_adjust=False, threads=True, progress=False)
        if raw.empty:
            continue
        closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
        closes.columns = [c.replace(".NS", "") for c in closes.columns]
        frames.append(closes)
        time.sleep(1)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, axis=1).loc[:, lambda df: ~df.columns.duplicated()]

def find_all_close_supports(closes: pd.Series, lookback: int, swing_window: int,
                            tolerance_pct: float, floor_window: int) -> dict:
    s = closes.dropna().tail(lookback).reset_index(drop=True)
    if len(s) < (swing_window * 2 + 6):
        return {"supports": [], "resistances": []}

    troughs, peaks = [], []
    for i in range(swing_window, len(s) - swing_window):
        w = s.iloc[i - swing_window : i + swing_window + 1]
        if s.iloc[i] == w.min():
            troughs.append((float(s.iloc[i]), i))
        if s.iloc[i] == w.max():
            peaks.append((float(s.iloc[i]), i))

    abs_min = float(s.min())
    abs_min_idx = int(s.idxmin())
    if not any(abs(t[0] - abs_min) / abs_min <= tolerance_pct for t in troughs):
        troughs.append((abs_min, abs_min_idx))

    valid_troughs = [p for p, idx in troughs if s.iloc[idx:].min() >= p * 0.95]

    recent_floor = float(s.tail(floor_window).min())
    if not any(abs(t - recent_floor) / recent_floor <= tolerance_pct for t in valid_troughs):
        valid_troughs.append(recent_floor)

    def cluster(levels):
        if not levels:
            return []
        levels = sorted(levels)
        clusters = [[levels[0]]]
        for val in levels[1:]:
            mean_val = np.mean(clusters[-1])
            if abs(val - mean_val) / mean_val <= tolerance_pct:
                clusters[-1].append(val)
            else:
                clusters.append([val])
        return sorted(
            [{"level": round(float(np.mean(c)), 2), "low": round(float(min(c)), 2),
              "high": round(float(max(c)), 2), "touches": len(c)} for c in clusters],
            key=lambda x: (-x["touches"], x["level"]),
        )

    return {"supports": cluster(valid_troughs), "resistances": cluster([p[0] for p in peaks])}

def _normalize_company_alias(raw_name: str) -> str:
    cleaned = re.sub(
        r"\b(limited|ltd|india|industries|enterprises|corporation|corp|technologies|tech)\b",
        "",
        str(raw_name),
        flags=re.I,
    )
    cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip().upper()

def fetch_tv_india_fundamentals(symbols: list[str]) -> tuple[dict, dict]:
    """
    Fetches ROE %, Sales Growth %, Profit Growth %, D/E, P/E, Sector, and Company Description
    for all NSE symbols in ONE single JSON POST request.
    """
    results = {}
    name_to_sym = {s.upper(): s.upper() for s in symbols if len(s) >= 3}
    if not symbols:
        return results, name_to_sym

    tickers = [f"NSE:{s.upper()}" for s in symbols]
    payload = {
        "symbols": {"tickers": tickers, "query": {"types": []}},
        "columns": [
            "name",
            "return_on_equity",
            "total_revenue_yoy_growth_ttm",
            "earnings_per_share_diluted_yoy_growth_ttm",
            "debt_to_equity",
            "price_earnings_ttm",
            "sector",
            "description",
        ],
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(TV_SCAN_URL, json=payload, headers=headers, timeout=25)
        if resp.status_code == 200:
            rows = resp.json().get("data", [])
            for row in rows:
                d = row.get("d", [])
                if len(d) < 7:
                    continue
                sym = str(d[0]).upper().strip()
                roe = round(float(d[1]), 1) if isinstance(d[1], (int, float)) else None
                rev_g = round(float(d[2]), 1) if isinstance(d[2], (int, float)) else None
                earn_g = round(float(d[3]), 1) if isinstance(d[3], (int, float)) else None
                dte = round(float(d[4]), 2) if isinstance(d[4], (int, float)) else None
                pe = round(float(d[5]), 1) if isinstance(d[5], (int, float)) and d[5] > 0 else None
                sector = str(d[6] or "").lower()
                is_fin = any(w in sector for w in ("finance", "bank", "insurance"))

                results[sym] = {
                    "roe_pct": roe,
                    "rev_growth_pct": rev_g,
                    "profit_growth_pct": earn_g,
                    "debt_to_equity": dte,
                    "pe": pe,
                    "is_financial": is_fin,
                }

                if len(d) >= 8 and d[7]:
                    clean_name = _normalize_company_alias(d[7])
                    if len(clean_name) >= 4:
                        name_to_sym[clean_name] = sym
            print(f"[TV FUNDAMENTALS] Loaded real ratios for {len(results)}/{len(symbols)} NSE stocks in 1 request")
        else:
            print(f"[TV FUNDAMENTALS] HTTP {resp.status_code}")
    except Exception as exc:
        print(f"[TV FUNDAMENTALS] Warning: {exc}")

    brand_aliases = {
        "IXIGO": "IXIGO",
        "LE TRAVENUES": "IXIGO",
        "YATRA": "YATRA",
        "ZOMATO": "ETERNAL",
        "ETERNAL": "ETERNAL",
        "PAYTM": "PAYTM",
        "NYKAA": "NYKAA",
        "POLICYBAZAAR": "POLICYBZR",
    }
    for alias, target in brand_aliases.items():
        if target in results or target in name_to_sym.values():
            name_to_sym[alias] = target

    return results, name_to_sym

def _compute_strong_flag(roe_pct: float | None, rev_g_pct: float | None,
                         earn_g_pct: float | None, dte: float | None,
                         pe_val: float | None, is_financial: bool,
                         cagr_3y_pct: float | None = None,
                         ann_vol_pct: float | None = None,
                         indices: list[str] | None = None) -> bool:
    """Evaluates fundamental quality using real financial ratios (with 3Y CAGR fallback)."""
    if not is_financial and dte is not None and dte > 1.0:
        return False

    if any(v is not None for v in (roe_pct, rev_g_pct, earn_g_pct, pe_val)):
        if pe_val is not None and (pe_val <= 0 or pe_val > 50.0):
            return False

        roe_ok = roe_pct is not None and roe_pct >= 15.0
        rev_ok = rev_g_pct is not None and rev_g_pct >= 10.0
        pat_ok = earn_g_pct is not None and earn_g_pct >= 10.0

        if roe_ok and (rev_ok or pat_ok):
            return True
        if rev_ok and pat_ok and (roe_pct is None or roe_pct >= 12.0):
            return True
        return False

    idx_set = set(indices or [])
    in_quality_index = bool(idx_set & {"NIFTY 50", "NIFTY NEXT 50", "NIFTY MIDCAP 150", "NIFTY 500"})
    if not in_quality_index or cagr_3y_pct is None or cagr_3y_pct < 12.0:
        return False
    if ann_vol_pct is not None and ann_vol_pct > 42.0:
        return False
    return True

def evaluate_fundamentals(symbol: str, cache: dict, tv_map: dict,
                          indices: list[str] | None = None,
                          series: pd.Series | None = None) -> dict:
    global _DEBUG_FUND_COUNT
    if symbol in cache:
        return cache[symbol]

    raw = tv_map.get(symbol.upper(), {})
    roe_pct = raw.get("roe_pct")
    rev_g_pct = raw.get("rev_growth_pct")
    earn_g_pct = raw.get("profit_growth_pct")
    dte = raw.get("debt_to_equity")
    pe_val = raw.get("pe")
    is_financial = bool(raw.get("is_financial")) or any(
        idx in ("NIFTY BANK", "NIFTY PSU BANK") for idx in (indices or [])
    )

    cagr_3y_pct = None
    ann_vol_pct = None
    if series is not None and len(series) >= 60:
        s_clean = series.dropna()
        rets = s_clean.pct_change().dropna()
        if len(rets) >= 30:
            ann_vol_pct = round(float(rets.std() * np.sqrt(252) * 100), 1)
        lookback_3y = min(len(s_clean) - 1, 750)
        if lookback_3y >= 250:
            start_p = float(s_clean.iloc[-1 - lookback_3y])
            end_p = float(s_clean.iloc[-1])
            years = lookback_3y / 250.0
            if start_p > 0 and end_p > 0:
                cagr_3y_pct = round(((end_p / start_p) ** (1.0 / years) - 1.0) * 100, 1)

    res = {
        "strong_fundamentals": _compute_strong_flag(
            roe_pct, rev_g_pct, earn_g_pct, dte, pe_val, is_financial,
            cagr_3y_pct=cagr_3y_pct, ann_vol_pct=ann_vol_pct, indices=indices
        ),
        "roe_pct": roe_pct,
        "rev_growth_pct": rev_g_pct,
        "profit_growth_pct": earn_g_pct,
        "debt_to_equity": dte,
        "pe": pe_val,
    }

    if _DEBUG_FUND_COUNT < 5:
        print(f"[FUND DEBUG] {symbol}: roe={roe_pct}, salesGr={rev_g_pct}, patGr={earn_g_pct}, de={dte}, pe={pe_val}, strong={res['strong_fundamentals']}")
        _DEBUG_FUND_COUNT += 1

    cache[symbol] = res
    return res

def _classify_headline(title: str) -> str | None:
    low = f" {title.lower()} "
    if any(bad in low for bad in NEGATIVE_NEWS_BLOCKLIST):
        return None
    for label, keywords in CATALYST_RULES:
        if any(kw in low for kw in keywords):
            return label
    return None

def _parse_rss_pubdate(pub_date_str: str) -> tuple[str, str]:
    ist = timezone(timedelta(hours=5, minutes=30))
    if not pub_date_str:
        return "", ""
    try:
        dt = parsedate_to_datetime(pub_date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_ist = dt.astimezone(ist)
        return dt_ist.strftime("%d %b %Y"), dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return pub_date_str[:16], ""

def _parse_bse_datetime(dt_str: str) -> tuple[str, str]:
    ist = timezone(timedelta(hours=5, minutes=30))
    if not dt_str:
        return "", ""
    try:
        clean = str(dt_str).strip().split(".")[0]
        dt_naive = datetime.fromisoformat(clean)
        dt_ist = dt_naive.replace(tzinfo=ist)
        return dt_ist.strftime("%d %b %Y"), dt_ist.astimezone(timezone.utc).isoformat()
    except Exception:
        return str(dt_str)[:10], ""

def _fetch_bse_official_filings(days: int = 30) -> list[dict]:
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    from_str = (now_ist - timedelta(days=days)).strftime("%Y%m%d")
    to_str = now_ist.strftime("%Y%m%d")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://bseindia.com",
        "Accept": "application/json",
    }
    filings = []
    for page in range(1, 7):
        params = {
            "pageno": page,
            "strCat": "Company Update",
            "strPrevDate": from_str,
            "strScrip": "",
            "strSearch": "P",
            "strToDate": to_str,
            "strType": "C",
            "subcategory": "-1",
        }
        try:
            r = requests.get(BSE_ANN_URL, params=params, headers=headers, timeout=15)
            if r.status_code != 200:
                break
            rows = r.json().get("Table", [])
            if not rows:
                break
            for row in rows:
                subj = str(row.get("HEADLINE") or row.get("NEWSSUB") or "").strip()
                comp = str(row.get("SLONGNAME") or "").strip()
                dt_raw = str(row.get("NEWS_DT") or "").strip()
                att = str(row.get("ATTACHMENTNAME") or "").strip()
                pdf_url = f"{BSE_PDF_BASE}{att}" if att else "https://bseindia.com"
                filings.append({
                    "company": comp,
                    "headline": subj,
                    "dt_raw": dt_raw,
                    "url": pdf_url,
                })
        except Exception:
            break
    print(f"[BSE FILINGS] Retrieved {len(filings)} official exchange disclosures")
    return filings

def fetch_high_impact_news(meta: dict, closes_df: pd.DataFrame, fund_cache: dict,
                           tv_map: dict, name_to_sym: dict) -> list[dict]:
    sorted_aliases = sorted(name_to_sym.items(), key=lambda x: -len(x[0]))
    matched_by_sym = {}

    def _register_candidate(found_sym: str, catalyst: str, headline: str, link: str,
                            news_date_disp: str, news_ts: str, source_prefix: str = ""):
        if not found_sym or found_sym not in closes_df.columns or found_sym not in meta:
            return
        existing = matched_by_sym.get(found_sym)
        if existing and existing.get("news_ts", "") >= news_ts:
            return

        series = closes_df[found_sym].dropna()
        if len(series) < 2:
            return
        curr_close = float(series.iloc[-1])
        prev_close = float(series.iloc[-2])
        day_chg_pct = round(((curr_close - prev_close) / prev_close) * 100, 2) if prev_close > 0 else 0.0
        support_20d = round(float(series.tail(20).min()), 2)
        primary_idx = meta[found_sym]["indices"][0]
        fund = evaluate_fundamentals(found_sym, fund_cache, tv_map, meta[found_sym]["indices"], series=series)
        encoded_sym = quote(found_sym.upper(), safe="")

        matched_by_sym[found_sym] = {
            "index": primary_idx,
            "indices": meta[found_sym]["indices"],
            "symbol": found_sym,
            "close": round(curr_close, 2),
            "support": support_20d,
            "touches": 1,
            "dist_pct": day_chg_pct,
            "resistance": None,
            "status": "HOLDING_SUPPORT" if day_chg_pct >= 0 else "FALLING_TO_SUPPORT",
            "catalyst_type": f"{source_prefix}{catalyst}",
            "news_title": headline,
            "news_url": link,
            "news_date": news_date_disp,
            "news_ts": news_ts,
            "index_url": meta[found_sym]["urls"][primary_idx],
            "screener_url": f"{SCREENER_BASE}/company/{encoded_sym}/",
            "chart_url": f"{TV_BASE}/chart/?symbol=NSE:{encoded_sym}",
            "strong_fundamentals": fund.get("strong_fundamentals", False),
            **fund,
        }

    for filing in _fetch_bse_official_filings(days=30):
        headline = filing["headline"]
        catalyst = _classify_headline(headline)
        if not catalyst:
            continue

        comp_alias = _normalize_company_alias(filing["company"])
        found_sym = name_to_sym.get(comp_alias)
        if not found_sym and comp_alias:
            padded_comp = f" {comp_alias} "
            for alias, sym in sorted_aliases:
                if len(alias) >= 4 and f" {alias} " in padded_comp:
                    found_sym = sym
                    break

        if found_sym:
            date_disp, ts_iso = _parse_bse_datetime(filing["dt_raw"])
            _register_candidate(found_sym, catalyst, headline, filing["url"], date_disp, ts_iso, source_prefix="BSE Filing • ")

    ist = timezone(timedelta(hours=5, minutes=30))
    today_dt = datetime.now(ist).date()
    base_topics = [
        "NSE stock acquisition OR merger OR takeover",
        "NSE stock bags order OR wins order OR contract worth",
        "NSE stock buyback OR demerger OR USFDA approval",
    ]
    date_windows = []
    for start_ago in (0, 8, 16, 24):
        d_end = (today_dt - timedelta(days=start_ago - 1)).isoformat()
        d_start = (today_dt - timedelta(days=start_ago + 8)).isoformat()
        date_windows.append(f"after:{d_start} before:{d_end}")

    headers = {"User-Agent": "Mozilla/5.0"}

    for win_filter in date_windows:
        for topic in base_topics:
            q = f"{topic} {win_filter}"
            try:
                rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
                r = requests.get(rss_url, headers=headers, timeout=15)
                if r.status_code != 200:
                    continue
                root = ET.fromstring(r.text)
                for item in root.findall(".//item"):
                    raw_title = html.unescape(item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    pub_date_raw = (item.findtext("pubDate") or "").strip()
                    news_date_disp, news_ts = _parse_rss_pubdate(pub_date_raw)
                    headline = raw_title.rsplit(" - ", 1)[0].strip()

                    catalyst = _classify_headline(headline)
                    if not catalyst:
                        continue

                    cleaned_for_match = re.sub(r"\(\s*(?:BSE|NSE)\s*:[^)]+\)", " ", headline, flags=re.I)
                    upper_head = " " + re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9\s]", " ", cleaned_for_match.upper())).strip() + " "
                    found_sym = None
                    for alias, sym in sorted_aliases:
                        if f" {alias} " in upper_head:
                            found_sym = sym
                            break

                    if found_sym:
                        _register_candidate(found_sym, catalyst, headline, link, news_date_disp, news_ts)
            except Exception:
                continue

    news_list = sorted(matched_by_sym.values(), key=lambda x: x.get("news_ts", ""), reverse=True)
    print(f"[CATALYST NEWS] Matched {len(news_list)} positive-catalyst stocks across full 30 days (sorted newest first)")
    return news_list

def _fetch_screener_ipo_metrics(company_name: str, symbol: str) -> dict:
    """Scrapes Screener.in company page for pre-IPO ROE, Sales Growth, Profit Growth, D/E, and P/E."""
    out = {"roe_pct": None, "rev_growth_pct": None, "profit_growth_pct": None, "debt_to_equity": None, "pe": None, "screener_url": None}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    slugs_to_try = []
    if symbol:
        slugs_to_try.append(symbol.upper())
    try:
        search_resp = requests.get(f"{SCREENER_BASE}/api/company/search/?q={quote(company_name)}", headers=headers, timeout=10)
        if search_resp.status_code == 200:
            items = search_resp.json()
            if items and isinstance(items, list):
                url_path = items[0].get("url", "")
                if url_path:
                    out["screener_url"] = f"{SCREENER_BASE}{url_path}"
                    m_slug = re.search(r"/company/([^/]+)/", url_path)
                    if m_slug and m_slug.group(1) not in slugs_to_try:
                        slugs_to_try.insert(0, m_slug.group(1))
    except Exception:
        pass

    for slug in slugs_to_try[:2]:
        page_url = out["screener_url"] or f"{SCREENER_BASE}/company/{quote(slug)}/"
        try:
            r = requests.get(page_url, headers=headers, timeout=12)
            if r.status_code != 200 or "top-ratios" not in r.text:
                continue
            out["screener_url"] = page_url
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

            m_sales = re.search(r"Compounded Sales Growth.*?TTM:\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
            if not m_sales:
                m_sales = re.search(r"Compounded Sales Growth.*?3 Years:\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
            if m_sales:
                out["rev_growth_pct"] = round(float(m_sales.group(1)), 1)

            m_pat = re.search(r"Compounded Profit Growth.*?TTM:\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
            if not m_pat:
                m_pat = re.search(r"Compounded Profit Growth.*?3 Years:\s*</td>\s*<td[^>]*>\s*([\-0-9.]+)%", txt, flags=re.S | re.I)
            if m_pat:
                out["profit_growth_pct"] = round(float(m_pat.group(1)), 1)
            break
        except Exception:
            continue
    return out

def _fetch_ipo_review_and_gmp(company_name: str) -> dict:
    """Fetches brokerage review verdict (Apply / Avoid / Neutral) and GMP % from recent IPO coverage."""
    short_name = re.sub(r"\b(limited|ltd|india|industries|technologies)\b", "", company_name, flags=re.I).strip()
    q = f'"{short_name}" IPO review subscribe OR avoid OR GMP'
    headers = {"User-Agent": "Mozilla/5.0"}
    verdict = "NEUTRAL / REVIEW"
    verdict_tone = "NEUTRAL"
    review_title = ""
    review_url = f"{GNEWS_RSS_BASE}?q={quote(q)}"
    gmp_pct = None

    try:
        rss_url = f"{GNEWS_RSS_BASE}?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
        r = requests.get(rss_url, headers=headers, timeout=12)
        if r.status_code == 200:
            root = ET.fromstring(r.text)
            apply_hits, avoid_hits = 0, 0
            for item in root.findall(".//item")[:8]:
                raw_t = html.unescape(item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                clean_t = raw_t.rsplit(" - ", 1)[0].strip()
                low_t = clean_t.lower()

                if not review_title and ("review" in low_t or "subscribe" in low_t or "avoid" in low_t or "gmp" in low_t):
                    review_title = clean_t
                    review_url = link

                if "avoid" in low_t or "skip" in low_t or "expensive" in low_t:
                    avoid_hits += 1
                elif "subscribe" in low_t or "apply" in low_t:
                    apply_hits += 1

                if gmp_pct is None:
                    m_gmp = re.search(r"gmp[^0-9]{0,18}([+\-]?\d+(?:\.\d+)?)\s*%", low_t)
                    if m_gmp:
                        gmp_pct = round(float(m_gmp.group(1)), 1)

            if apply_hits > avoid_hits and apply_hits >= 1:
                verdict = "APPLY"
                verdict_tone = "APPLY"
            elif avoid_hits > apply_hits and avoid_hits >= 1:
                verdict = "AVOID"
                verdict_tone = "AVOID"
            elif apply_hits > 0 and avoid_hits > 0:
                verdict = "LISTING GAINS / MIXED"
                verdict_tone = "NEUTRAL"
    except Exception:
        pass

    return {
        "verdict": verdict,
        "verdict_tone": verdict_tone,
        "review_title": review_title or f"Read {short_name} IPO Reviews",
        "review_url": review_url,
        "gmp_pct": gmp_pct,
    }

def _score_ipo_valuation(pe: float | None, roe_pct: float | None, profit_growth_pct: float | None) -> tuple[str, str]:
    """Classifies IPO pricing as Reasonable, Moderate, or High / Expensive."""
    if pe is None or pe <= 0:
        return "Unrated / Loss", "MODERATE"
    if pe <= 24.0 or (pe <= 30.0 and (roe_pct or 0) >= 16.0 and (profit_growth_pct or 0) >= 15.0):
        return "Reasonable", "REASONABLE"
    if pe <= 40.0:
        return "Moderate", "MODERATE"
    return "High / Expensive", "HIGH"

def fetch_upcoming_ipos() -> list[dict]:
    """
    Fetches Open & Upcoming NSE Mainboard + SME IPOs with start/end dates, subscription,
    pre-IPO fundamentals, valuation rating (Reasonable vs High), and brokerage review verdict.
    """
    _warm_nse_session()
    ist = timezone(timedelta(hours=5, minutes=30))
    today_date = datetime.now(ist).date()
    raw_ipos = []

    for endpoint in (f"{NSE_BASE}/api/all-upcoming-issues?category=ipo", f"{NSE_BASE}/api/ipo-current-issue"):
        try:
            resp = NSE_SESSION.get(endpoint, timeout=15)
            if resp.status_code == 200:
                payload = resp.json()
                rows = payload if isinstance(payload, list) else payload.get("data", [])
                if rows:
                    raw_ipos.extend(rows)
        except Exception as exc:
            print(f"[IPO API] {endpoint} warning: {exc}")

    seen_keys = set()
    ipo_list = []

    for row in raw_ipos:
        comp_name = str(row.get("companyName") or row.get("company") or "").strip()
        sym = str(row.get("symbol") or "").strip().upper()
        if not comp_name:
            continue
        dedup_key = sym or comp_name.upper()
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        series_raw = str(row.get("series") or row.get("issueType") or "").upper()
        board = "SME" if ("SME" in series_raw or "EMERGE" in series_raw) else "Mainboard"

        start_str = str(row.get("issueStartDate") or row.get("bidStartDate") or "").strip()
        end_str = str(row.get("issueEndDate") or row.get("bidEndDate") or "").strip()
        price_band = str(row.get("priceRange") or row.get("issuePrice") or "—").strip()

        nums = [float(x.replace(",", "")) for x in re.findall(r"\d+(?:,\d+)*(?:\.\d+)?", price_band)]
        upper_price = max(nums) if nums else 0.0

        lot_raw = str(row.get("lotSize") or row.get("minBidQuantity") or "").strip()
        lot_nums = re.findall(r"\d+", lot_raw.replace(",", ""))
        lot_size = int(lot_nums[0]) if lot_nums else None
        min_invest = round(upper_price * lot_size) if (upper_price > 0 and lot_size) else None

        sub_raw = row.get("noOfTime") or row.get("subscription") or row.get("totalSubscription")
        try:
            sub_times = round(float(str(sub_raw).replace("x", "").strip()), 2) if sub_raw not in (None, "", "-") else None
        except Exception:
            sub_times = None

        issue_size_raw = str(row.get("issueSize") or row.get("totalIssueSize") or "").strip()

        # Determine OPEN NOW / CLOSING TODAY / UPCOMING status
        ipo_status = "UPCOMING"
        sort_ts = "9999-12-31"
        try:
            d_start = pd.to_datetime(start_str).date() if start_str else None
            d_end = pd.to_datetime(end_str).date() if end_str else None
            if d_start:
                sort_ts = d_start.isoformat()
            if d_end and d_end < today_date:
                continue  # Skip already closed IPOs
            if d_end and d_end == today_date:
                ipo_status = "CLOSING TODAY"
            elif d_start and d_start <= today_date and (not d_end or today_date <= d_end):
                ipo_status = "OPEN NOW"
        except Exception:
            pass

        fund = _fetch_screener_ipo_metrics(comp_name, sym)
        val_label, val_tone = _score_ipo_valuation(fund.get("pe"), fund.get("roe_pct"), fund.get("profit_growth_pct"))
        rev_info = _fetch_ipo_review_and_gmp(comp_name)

        encoded_sym = quote(sym or re.sub(r"[^A-Za-z0-9]", "", comp_name).upper(), safe="")
        screener_link = fund.get("screener_url") or f"{SCREENER_BASE}/company/{encoded_sym}/"

        ipo_list.append({
            "symbol": sym or comp_name[:12].upper(),
            "company_name": comp_name,
            "board": board,
            "start_date": start_str or "TBA",
            "end_date": end_str or "TBA",
            "sort_ts": sort_ts,
            "ipo_status": ipo_status,
            "price_band": price_band,
            "upper_price": upper_price,
            "lot_size": lot_size,
            "min_invest": min_invest,
            "issue_size": issue_size_raw or "—",
            "subscription_x": sub_times,
            "roe_pct": fund.get("roe_pct"),
            "rev_growth_pct": fund.get("rev_growth_pct"),
            "profit_growth_pct": fund.get("profit_growth_pct"),
            "debt_to_equity": fund.get("debt_to_equity"),
            "pe": fund.get("pe"),
            "valuation_label": val_label,
            "valuation_tone": val_tone,
            "gmp_pct": rev_info.get("gmp_pct"),
            "verdict": rev_info.get("verdict"),
            "verdict_tone": rev_info.get("verdict_tone"),
            "review_title": rev_info.get("review_title"),
            "review_url": rev_info.get("review_url"),
            "screener_url": screener_link,
        })

    status_rank = {"CLOSING TODAY": 0, "OPEN NOW": 1, "UPCOMING": 2}
    ipo_list.sort(key=lambda x: (status_rank.get(x["ipo_status"], 3), x["sort_ts"]))
    print(f"[UPCOMING IPOS] Loaded {len(ipo_list)} Open & Upcoming IPOs (Mainboard + SME)")
    return ipo_list

def detect_upside_flag(sym: str, series: pd.Series, info_meta: dict, fund_cache: dict, tv_map: dict,
                       pole_range: tuple[int, int] = (6, 12),
                       flag_range: tuple[int, int] = (4, 10),
                       pole_min_rise: float = 0.10,
                       min_up_days: float = 0.55,
                       max_retrace: float = 0.50,
                       max_flag_volatility: float = 0.08) -> dict | None:
    s = series.dropna().astype(float)
    vals = s.values
    min_needed = pole_range[0] + flag_range[0] + 5
    if len(vals) < min_needed:
        return None

    curr_close = float(vals[-1])
    best_setup = None

    for pole_len in range(pole_range[0], pole_range[1] + 1):
        for flag_len in range(flag_range[0], flag_range[1] + 1):
            if len(vals) < pole_len + flag_len:
                continue

            pole = vals[-flag_len - pole_len : -flag_len]
            flag = vals[-flag_len:]

            pole_start, pole_end = float(pole[0]), float(pole.max())
            if pole_start <= 0 or pole_end <= pole_start:
                continue

            rise = (pole_end - pole_start) / pole_start
            if rise < pole_min_rise:
                continue

            slope = float(np.polyfit(np.arange(pole_len), pole, 1)[0])
            up_days = float((np.diff(pole) > 0).mean())
            if slope <= 0 or up_days < min_up_days:
                continue

            flag_mean = float(flag.mean())
            flag_vol = float(flag.std()) / flag_mean if flag_mean > 0 else np.inf
            flag_slope = float(np.polyfit(np.arange(flag_len), flag, 1)[0])
            retrace = (pole_end - float(flag.min())) / (pole_end - pole_start)

            if (flag_vol <= max_flag_volatility
                    and flag_slope <= 0
                    and 0 <= retrace <= max_retrace
                    and float(flag.max()) <= pole_end * 1.02):

                prior_flag_high = float(flag[:-1].max()) if flag_len > 1 else float(flag.max())
                flag_low = float(flag.min())
                is_breakout = curr_close > prior_flag_high
                touches = int(((flag - flag_low) / flag_low <= 0.015).sum())

                if best_setup is None or (is_breakout and not best_setup["is_breakout"]) or rise > best_setup["rise"]:
                    best_setup = {
                        "rise": rise,
                        "pole_rise_pct": round(rise * 100, 1),
                        "support": round(flag_low, 2),
                        "resistance": round(prior_flag_high, 2),
                        "touches": max(1, touches),
                        "status": "HOLDING_SUPPORT" if is_breakout else "FALLING_TO_SUPPORT",
                        "is_breakout": is_breakout,
                    }

    if not best_setup:
        return None

    primary_idx = info_meta["indices"][0]
    fund = evaluate_fundamentals(sym, fund_cache, tv_map, info_meta["indices"], series=series)
    encoded_sym = quote(sym.upper(), safe="")

    return {
        "index": primary_idx,
        "indices": info_meta["indices"],
        "symbol": sym,
        "close": round(curr_close, 2),
        "support": best_setup["support"],
        "touches": best_setup["touches"],
        "dist_pct": round(((curr_close - best_setup["support"]) / best_setup["support"]) * 100, 2),
        "resistance": best_setup["resistance"],
        "pole_rise_pct": best_setup["pole_rise_pct"],
        "status": best_setup["status"],
        "index_url": info_meta["urls"][primary_idx],
        "screener_url": f"{SCREENER_BASE}/company/{encoded_sym}/",
        "chart_url": f"{TV_BASE}/chart/?symbol=NSE:{encoded_sym}",
        "strong_fundamentals": fund.get("strong_fundamentals", False),
        **fund,
    }

def detect_symmetrical_triangle(sym: str, series: pd.Series, info_meta: dict,
                                fund_cache: dict, tv_map: dict) -> dict | None:
    if len(series) < 45:
        return None

    s = series.tail(65).reset_index(drop=True)
    curr_close = float(s.iloc[-1])
    prev_close = float(s.iloc[-2])
    best_setup = None

    for win in range(15, 56):
        seg = s.iloc[-win:].reset_index(drop=True)
        m = len(seg)

        highs, lows = [], []
        for i in range(1, m - 2):
            v = float(seg.iloc[i])
            if v >= float(seg.iloc[i - 1]) and v > float(seg.iloc[i + 1]):
                highs.append((float(i), v))
            if v <= float(seg.iloc[i - 1]) and v < float(seg.iloc[i + 1]):
                lows.append((float(i), v))

        if len(highs) < 2 or len(lows) < 2:
            continue

        h1 = max(highs[: max(1, len(highs) // 2)], key=lambda p: p[1])
        h2_candidates = [p for p in highs if p[0] - h1[0] >= 4]
        if not h2_candidates:
            continue
        h2 = max(h2_candidates, key=lambda p: p[1])

        l1 = min(lows[: max(1, len(lows) // 2)], key=lambda p: p[1])
        l2_candidates = [p for p in lows if p[0] - l1[0] >= 4]
        if not l2_candidates:
            continue
        l2 = min(l2_candidates, key=lambda p: p[1])

        m_h = (h2[1] - h1[1]) / (h2[0] - h1[0])
        m_l = (l2[1] - l1[1]) / (l2[0] - l1[0])

        if m_h >= -1e-4 or m_l <= 1e-4:
            continue

        b_h = h1[1] - m_h * h1[0]
        b_l = l1[1] - m_l * l1[0]

        x_apex = (b_l - b_h) / (m_h - m_l)
        today_x = float(m - 1)
        if x_apex <= 0 or not (0.40 <= (today_x / x_apex) <= 1.15):
            continue

        start_width = b_h - b_l
        today_upper = m_h * today_x + b_h
        today_lower = m_l * today_x + b_l
        today_width = today_upper - today_lower

        if start_width <= 0 or today_width <= 0 or today_lower <= 0:
            continue

        width_ratio = today_width / start_width
        if not (0.10 <= width_ratio <= 0.75):
            continue

        idx_arr = np.arange(m - 1, dtype=float)
        interior = seg.iloc[:-1].to_numpy(dtype=float)
        if np.any(interior > (m_h * idx_arr + b_h) * 1.02) or np.any(interior < (m_l * idx_arr + b_l) * 0.98):
            continue

        if curr_close < today_lower * 0.985 or curr_close > today_upper * 1.05:
            continue

        is_breakout = (curr_close >= today_upper * 0.995) and (curr_close > prev_close)
        status = "HOLDING_SUPPORT" if (is_breakout or curr_close >= prev_close) else "FALLING_TO_SUPPORT"
        touches = len(highs) + len(lows)

        if best_setup is None or (is_breakout and not best_setup["is_breakout"]) or touches > best_setup["touches"]:
            best_setup = {
                "support": round(today_lower, 2),
                "resistance": round(today_upper, 2),
                "touches": touches,
                "status": status,
                "is_breakout": is_breakout,
            }

    if not best_setup:
        return None

    primary_idx = info_meta["indices"][0]
    fund = evaluate_fundamentals(sym, fund_cache, tv_map, info_meta["indices"], series=series)
    encoded_sym = quote(sym.upper(), safe="")

    return {
        "index": primary_idx,
        "indices": info_meta["indices"],
        "symbol": sym,
        "close": round(curr_close, 2),
        "support": best_setup["support"],
        "touches": best_setup["touches"],
        "dist_pct": round(((curr_close - best_setup["support"]) / best_setup["support"]) * 100, 2),
        "resistance": best_setup["resistance"],
        "status": best_setup["status"],
        "index_url": info_meta["urls"][primary_idx],
        "screener_url": f"{SCREENER_BASE}/company/{encoded_sym}/",
        "chart_url": f"{TV_BASE}/chart/?symbol=NSE:{encoded_sym}",
        "strong_fundamentals": fund.get("strong_fundamentals", False),
        **fund,
    }

def evaluate_horizon(sym: str, series: pd.Series, info_meta: dict, fund_cache: dict, tv_map: dict,
                     lookback: int, swing_window: int, tolerance_pct: float,
                     near_pct: float, breakdown_pct: float, range_window: int,
                     pullback_window: int, max_pullback_ratio: float) -> dict | None:
    if len(series) < max(60, swing_window * 2 + 10):
        return None
    curr_close, prev_close = float(series.iloc[-1]), float(series.iloc[-2])

    rng = series.tail(range_window)
    low_r, high_r = float(rng.min()), float(rng.max())
    if high_r <= low_r or ((curr_close - low_r) / (high_r - low_r)) > 0.35:
        return None
    if curr_close > float(series.tail(pullback_window).max()) * max_pullback_ratio:
        return None

    zones = find_all_close_supports(series, lookback, swing_window, tolerance_pct, range_window)
    nearby = [z for z in zones["supports"] if z["low"] * (1 - breakdown_pct) <= curr_close <= z["high"] * (1 + near_pct)]
    if not nearby:
        return None

    sup = sorted(nearby, key=lambda z: (-z["touches"], abs(curr_close - z["level"])))[0]
    above_res = [z for z in zones["resistances"] if z["level"] > curr_close]
    res = min(above_res, key=lambda x: x["level"]) if above_res else None
    primary_idx = info_meta["indices"][0]
    fund = evaluate_fundamentals(sym, fund_cache, tv_map, info_meta["indices"], series=series)
    encoded_sym = quote(sym.upper(), safe="")

    return {
        "index": primary_idx,
        "indices": info_meta["indices"],
        "symbol": sym,
        "close": round(curr_close, 2),
        "support": sup["level"],
        "touches": sup["touches"],
        "dist_pct": round(((curr_close - sup["level"]) / sup["level"]) * 100, 2),
        "resistance": res["level"] if res else None,
        "status": "FALLING_TO_SUPPORT" if curr_close < prev_close else "HOLDING_SUPPORT",
        "index_url": info_meta["urls"][primary_idx],
        "screener_url": f"{SCREENER_BASE}/company/{encoded_sym}/",
        "chart_url": f"{TV_BASE}/chart/?symbol=NSE:{encoded_sym}",
        "strong_fundamentals": fund.get("strong_fundamentals", False),
        **fund,
    }

def scan_indices(index_names: list[str]) -> tuple[list[dict], list[dict], list[dict], list[dict], list[dict], list[dict], list[dict], int]:
    meta = {}
    for idx in index_names:
        syms, used_url = get_index_symbols(idx)
        for yf_sym in syms:
            sym = yf_sym.replace(".NS", "")
            meta.setdefault(sym, {"indices": [], "urls": {}})
            if idx.upper() not in meta[sym]["indices"]:
                meta[sym]["indices"].append(idx.upper())
                meta[sym]["urls"][idx.upper()] = used_url

    closes_df = download_closes_in_chunks([f"{s}.NS" for s in meta], chunk_size=250)
    tv_map, name_to_sym = fetch_tv_india_fundamentals(list(closes_df.columns))
    long_hits, short_hits, short_flag_hits, long_flag_hits, triangle_hits = [], [], [], [], []
    fund_cache = {}

    for sym in closes_df.columns:
        series = closes_df[sym].dropna()
        lt = evaluate_horizon(
            sym, series, meta[sym], fund_cache, tv_map,
            lookback=2500, swing_window=20, tolerance_pct=0.025,
            near_pct=0.03, breakdown_pct=0.015, range_window=250,
            pullback_window=125, max_pullback_ratio=0.90
        )
        if lt:
            long_hits.append(lt)

        st = evaluate_horizon(
            sym, series, meta[sym], fund_cache, tv_map,
            lookback=90, swing_window=5, tolerance_pct=0.015,
            near_pct=0.02, breakdown_pct=0.01, range_window=65,
            pullback_window=30, max_pullback_ratio=0.95
        )
        if st:
            short_hits.append(st)

        st_flg = detect_upside_flag(
            sym, series, meta[sym], fund_cache, tv_map,
            pole_range=(6, 12), flag_range=(4, 10),
            pole_min_rise=0.10, min_up_days=0.55,
            max_retrace=0.50, max_flag_volatility=0.08
        )
        if st_flg:
            short_flag_hits.append(st_flg)

        lt_flg = detect_upside_flag(
            sym, series, meta[sym], fund_cache, tv_map,
            pole_range=(20, 45), flag_range=(10, 25),
            pole_min_rise=0.20, min_up_days=0.52,
            max_retrace=0.50, max_flag_volatility=0.10
        )
        if lt_flg:
            long_flag_hits.append(lt_flg)

        tri = detect_symmetrical_triangle(sym, series, meta[sym], fund_cache, tv_map)
        if tri:
            triangle_hits.append(tri)

    news_results = fetch_high_impact_news(meta, closes_df, fund_cache, tv_map, name_to_sym)
    ipo_results = fetch_upcoming_ipos()

    long_sorted = sorted(long_hits, key=lambda x: (-x["touches"], x["dist_pct"]))
    short_sorted = sorted(short_hits, key=lambda x: (-x["touches"], x["dist_pct"]))
    short_flag_sorted = sorted(short_flag_hits, key=lambda x: (-x.get("pole_rise_pct", 0), x["dist_pct"]))
    long_flag_sorted = sorted(long_flag_hits, key=lambda x: (-x.get("pole_rise_pct", 0), x["dist_pct"]))
    tri_sorted = sorted(triangle_hits, key=lambda x: (-x["touches"], x["dist_pct"]))

    populated = sum(1 for v in fund_cache.values() if v.get("roe_pct") is not None or v.get("pe") is not None)
    strong_total = sum(1 for v in fund_cache.values() if v.get("strong_fundamentals"))
    print(f"Fundamentals populated: {populated}/{len(fund_cache)} stocks | Strong fundamentals: {strong_total}")

    return long_sorted, short_sorted, short_flag_sorted, long_flag_sorted, tri_sorted, news_results, ipo_results, len(closes_df.columns)

if __name__ == "__main__":
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    force_run = os.getenv("FORCE_RUN", "true").lower() == "true"

    if not force_run and not is_nse_open_today(now_ist):
        print(f"NSE closed on {now_ist.strftime('%d %b %Y')} (weekend/holiday). Skipping data.json update.")
        sys.exit(0)

    long_results, short_results, short_flag_results, long_flag_results, tri_results, news_results, ipo_results, total_scanned = scan_indices(INDICES_TO_SCAN)
        payload = {
        "updated_at": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "indices": INDICES_TO_SCAN,
        "scanned_count": total_scanned,
        "count": len(long_results),
        "short_count": len(short_results),
        "flag_count": len(short_flag_results),
        "long_flag_count": len(long_flag_results),
        "triangle_count": len(tri_results),
        "news_count": len(news_results),
        "ipo_count": len(ipo_results),
        "stocks": long_results,
        "short_term_stocks": short_results,
        "flag_stocks": short_flag_results,
        "long_flag_stocks": long_flag_results,
        "triangle_stocks": tri_results,
        "news_stocks": news_results,
        "upcoming_ipos": ipo_results,
    }
    os.makedirs("docs", exist_ok=True)
    with open("docs/data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(
        f"Scanned {total_scanned} stocks -> Long-term: {len(long_results)}, Short-term: {len(short_results)}, "
        f"Short Flags: {len(short_flag_results)}, Long Flags: {len(long_flag_results)}, "
        f"Triangles: {len(tri_results)}, News: {len(news_results)}, IPOs: {len(ipo_results)}"
    )


if __name__ == "__main__":
    main()
ong_results)}, Short-term: {len(short_results)}, "
        f"Short Flags: {len(short_flag_results)}, Long Flags: {len(long_flag_results
