import io
import os
import re
import sys
import json
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import requests
import numpy as np
import pandas as pd
import yfinance as yf

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

SCREENER_BASE = "https://www." + "screener.in"
TV_BASE = "https://in." + "tradingview.com"
NSE_BASE = "https://www." + "nseindia.com"
NIFTY_BASE = "https://www." + "niftyindices.com"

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

SCREENER_SESSION = requests.Session()
SCREENER_SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
})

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
            NSE_SESSION.get(f"{NSE_BASE}/get-quotes/equity?symbol=INFY", timeout=12)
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

def _parse_float(text: str) -> float | None:
    if not text:
        return None
    cleaned = re.sub(r"[,%₹\s]", "", str(text))
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    return float(match.group(0)) if match else None

def _extract_table_row_numbers(soup, section_id: str, row_keywords: tuple[str, ...]) -> list[float]:
    sec = soup.find("section", {"id": section_id})
    if not sec:
        return []
    for tr in sec.find_all("tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all(["th", "td"])]
        if not cells:
            continue
        label = cells[0].lower().rstrip("+").strip()
        if any(kw in label for kw in row_keywords):
            nums = [_parse_float(c) for c in cells[1:]]
            return [n for n in nums if n is not None]
    return []

def fetch_nse_fundamentals(symbol: str) -> dict:
    """Fetches P/E, Sector, and YoY Quarterly Sales/Profit growth from NSE India APIs."""
    out = {
        "rev_growth_pct": None,
        "profit_growth_pct": None,
        "pe": None,
        "is_financial": False,
    }
    _warm_nse_session()
    enc = quote(symbol.upper(), safe="")

    # 1. Equity Quote API -> P/E and Sector
    try:
        time.sleep(0.18)
        r = NSE_SESSION.get(f"{NSE_BASE}/api/quote-equity?symbol={enc}", timeout=10)
        if r.status_code == 401 or r.status_code == 403:
            global _NSE_COOKIE_WARMED
            _NSE_COOKIE_WARMED = False
            _warm_nse_session()
            r = NSE_SESSION.get(f"{NSE_BASE}/api/quote-equity?symbol={enc}", timeout=10)
        if r.status_code == 200:
            data = r.json()
            meta = data.get("metadata", {})
            ind = data.get("industryInfo", {})
            pe_raw = meta.get("pdSymbolPe")
            if isinstance(pe_raw, (int, float)) and pe_raw > 0:
                out["pe"] = round(float(pe_raw), 1)
            sec_txt = f"{ind.get('macro', '')} {ind.get('sector', '')} {ind.get('industry', '')}".lower()
            if any(w in sec_txt for w in ("financial", "bank", "nbfc", "insurance", "housing")):
                out["is_financial"] = True
    except Exception:
        pass

    # 2. Integrated Filing / Financial Results API -> YoY Sales & Net Profit Growth
    try:
        time.sleep(0.18)
        r2 = NSE_SESSION.get(f"{NSE_BASE}/api/corporates-financial-results?index=equities&symbol={enc}", timeout=10)
        if r2.status_code == 200:
            rows = r2.json()
            if isinstance(rows, list) and len(rows) >= 2:
                # Filter quarterly audited/unaudited rows (<= 100 days period)
                q_rows = []
                for row in rows:
                    inc = _parse_float(row.get("re_total_inc") or row.get("re_net_sale"))
                    pat = _parse_float(row.get("re_net_profit"))
                    if inc is not None and pat is not None:
                        q_rows.append((inc, pat))
                # Compare latest quarter vs same quarter last year (index 0 vs index 4) or prior quarter
                if len(q_rows) >= 5 and q_rows[4][0] != 0 and q_rows[4][1] != 0:
                    out["rev_growth_pct"] = round(((q_rows[0][0] - q_rows[4][0]) / abs(q_rows[4][0])) * 100, 1)
                    out["profit_growth_pct"] = round(((q_rows[0][1] - q_rows[4][1]) / abs(q_rows[4][1])) * 100, 1)
                elif len(q_rows) >= 2 and q_rows[1][0] != 0 and q_rows[1][1] != 0:
                    out["rev_growth_pct"] = round(((q_rows[0][0] - q_rows[1][0]) / abs(q_rows[1][0])) * 100, 1)
                    out["profit_growth_pct"] = round(((q_rows[0][1] - q_rows[1][1]) / abs(q_rows[1][1])) * 100, 1)
    except Exception:
        pass

    return out

def fetch_screener_fundamentals(symbol: str) -> dict:
    """Backup scraper for Screener.in (uses optional SCREENER_COOKIE if set)."""
    out = {
        "roe_pct": None,
        "rev_growth_pct": None,
        "profit_growth_pct": None,
        "debt_to_equity": None,
        "pe": None,
        "is_financial": False,
    }
    cookie_hdr = os.getenv("SCREENER_COOKIE", "").strip()
    if cookie_hdr:
        SCREENER_SESSION.headers["Cookie"] = cookie_hdr

    encoded_sym = quote(symbol.upper(), safe="")
    urls = [
        f"{SCREENER_BASE}/company/{encoded_sym}/consolidated/",
        f"{SCREENER_BASE}/company/{encoded_sym}/",
    ]

    for url in urls:
        try:
            time.sleep(0.4)
            resp = SCREENER_SESSION.get(url, timeout=12)
            if resp.status_code != 200 or 'id="top-ratios"' not in resp.text:
                continue

            html = resp.text
            if BeautifulSoup is not None:
                soup = BeautifulSoup(html, "html.parser")
                roce_val = None
                for li in soup.select("#top-ratios li"):
                    name_el = li.select_one(".name")
                    val_el = li.select_one(".number") or li.select_one(".value")
                    if not name_el or not val_el:
                        continue
                    metric_name = name_el.get_text(" ", strip=True).lower()
                    val = _parse_float(val_el.get_text(" ", strip=True))
                    if val is None:
                        continue
                    if "stock p/e" in metric_name and out["pe"] is None:
                        out["pe"] = round(val, 1)
                    elif metric_name == "roe" and out["roe_pct"] is None:
                        out["roe_pct"] = round(val, 1)
                    elif metric_name == "roce" and roce_val is None:
                        roce_val = round(val, 1)

                if out["roe_pct"] is None and roce_val is not None:
                    out["roe_pct"] = roce_val

                peers_sec = soup.find("section", {"id": "peers"})
                if peers_sec:
                    peers_txt = peers_sec.get_text(" ", strip=True).lower()
                    if any(w in peers_txt for w in ("bank", "nbfc", "finance", "financial", "insurance", "housing")):
                        out["is_financial"] = True

                sales_vals = _extract_table_row_numbers(soup, "profit-loss", ("sales", "revenue", "interest earned"))
                if len(sales_vals) >= 2 and sales_vals[-2] != 0 and out["rev_growth_pct"] is None:
                    out["rev_growth_pct"] = round(((sales_vals[-1] - sales_vals[-2]) / abs(sales_vals[-2])) * 100, 1)

                profit_vals = _extract_table_row_numbers(soup, "profit-loss", ("net profit",))
                if len(profit_vals) >= 2 and profit_vals[-2] != 0 and out["profit_growth_pct"] is None:
                    out["profit_growth_pct"] = round(((profit_vals[-1] - profit_vals[-2]) / abs(profit_vals[-2])) * 100, 1)

                borrowings = _extract_table_row_numbers(soup, "balance-sheet", ("borrowings",))
                eq_cap = _extract_table_row_numbers(soup, "balance-sheet", ("equity capital", "share capital"))
                reserves = _extract_table_row_numbers(soup, "balance-sheet", ("reserves",))
                if borrowings and eq_cap and reserves and out["debt_to_equity"] is None:
                    total_equity = eq_cap[-1] + reserves[-1]
                    if total_equity > 0:
                        out["debt_to_equity"] = round(borrowings[-1] / total_equity, 2)

            if any(out[k] is not None for k in ("roe_pct", "pe", "rev_growth_pct")):
                break
        except Exception:
            continue

    return out

def _compute_strong_flag(roe_pct: float | None, rev_g_pct: float | None,
                         earn_g_pct: float | None, dte: float | None,
                         pe_val: float | None, is_financial: bool) -> bool:
    """
    Scores fundamental strength using all available metrics so rate-limited fields
    never force Strong Fundamentals to 0.
    """
    if not is_financial and dte is not None and dte > 1.0:
        return False

    pillars = []
    if roe_pct is not None:
        pillars.append(roe_pct >= 14.0)
    if rev_g_pct is not None:
        pillars.append(rev_g_pct >= 10.0)
    if earn_g_pct is not None:
        pillars.append(earn_g_pct >= 10.0)
    if pe_val is not None:
        pillars.append(0 < pe_val <= 30.0)

    if len(pillars) >= 3:
        return sum(pillars) >= 2
    if len(pillars) >= 1:
        return all(pillars)
    return False

def load_previous_fundamentals(json_path: str = "docs/data.json") -> dict:
    """Preserves valid non-null fundamentals from previous runs."""
    cache = {}
    if not os.path.exists(json_path):
        return cache
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            old_data = json.load(f)
        for group in ("stocks", "short_term_stocks", "flag_stocks", "triangle_stocks"):
            for item in old_data.get(group, []):
                roe = item.get("roe_pct")
                rev_g = item.get("rev_growth_pct")
                earn_g = item.get("profit_growth_pct")
                dte = item.get("debt_to_equity")
                pe = item.get("pe")
                if any(v is not None for v in (roe, rev_g, earn_g, pe)):
                    is_fin = any(idx in ("NIFTY BANK", "NIFTY PSU BANK") for idx in item.get("indices", []))
                    cache[item["symbol"]] = {
                        "strong_fundamentals": _compute_strong_flag(roe, rev_g, earn_g, dte, pe, is_fin),
                        "roe_pct": roe,
                        "rev_growth_pct": rev_g,
                        "profit_growth_pct": earn_g,
                        "debt_to_equity": dte,
                        "pe": pe,
                    }
    except Exception:
        pass
    return cache

def evaluate_fundamentals(symbol: str, cache: dict, indices: list[str] | None = None) -> dict:
    global _DEBUG_FUND_COUNT
    if symbol in cache:
        return cache[symbol]

    roe_pct = None
    rev_g_pct = None
    earn_g_pct = None
    dte = None
    pe_val = None
    is_financial = any(idx in ("NIFTY BANK", "NIFTY PSU BANK") for idx in (indices or []))

    # 1. Primary: NSE India Official APIs (reliable on cloud runners)
    nse = fetch_nse_fundamentals(symbol)
    pe_val = nse["pe"]
    rev_g_pct = nse["rev_growth_pct"]
    earn_g_pct = nse["profit_growth_pct"]
    if nse["is_financial"]:
        is_financial = True

    # 2. Secondary: Yahoo Finance Financial Statements (fundamentals-timeseries endpoint)
    try:
        tk = yf.Ticker(f"{symbol}.NS")
        inc = tk.get_income_stmt()
        bs = tk.get_balance_sheet()
        if inc is not None and not inc.empty and inc.shape[1] >= 2:
            if rev_g_pct is None and "TotalRevenue" in inc.index:
                r0, r1 = inc.loc["TotalRevenue"].iloc[0], inc.loc["TotalRevenue"].iloc[1]
                if pd.notna(r0) and pd.notna(r1) and r1 != 0:
                    rev_g_pct = round(float((r0 - r1) / abs(r1)) * 100, 1)
            if "NetIncome" in inc.index:
                n0, n1 = inc.loc["NetIncome"].iloc[0], inc.loc["NetIncome"].iloc[1]
                if earn_g_pct is None and pd.notna(n0) and pd.notna(n1) and n1 != 0:
                    earn_g_pct = round(float((n0 - n1) / abs(n1)) * 100, 1)
                if bs is not None and not bs.empty and "StockholdersEquity" in bs.index:
                    eq = bs.loc["StockholdersEquity"].iloc[0]
                    if pd.notna(n0) and pd.notna(eq) and eq > 0:
                        roe_pct = round(float(n0 / eq) * 100, 1)
        if bs is not None and not bs.empty and "TotalDebt" in bs.index and "StockholdersEquity" in bs.index:
            debt = bs.loc["TotalDebt"].iloc[0]
            eq = bs.loc["StockholdersEquity"].iloc[0]
            if pd.notna(debt) and pd.notna(eq) and eq > 0:
                dte = round(float(debt / eq), 2)
    except Exception:
        pass

    # 3. Backup: Screener.in if key fields are still missing
    if roe_pct is None or pe_val is None or rev_g_pct is None:
        scr = fetch_screener_fundamentals(symbol)
        if roe_pct is None:
            roe_pct = scr["roe_pct"]
        if rev_g_pct is None:
            rev_g_pct = scr["rev_growth_pct"]
        if earn_g_pct is None:
            earn_g_pct = scr["profit_growth_pct"]
        if dte is None:
            dte = scr["debt_to_equity"]
        if pe_val is None:
            pe_val = scr["pe"]
        if scr["is_financial"]:
            is_financial = True

    res = {
        "strong_fundamentals": _compute_strong_flag(roe_pct, rev_g_pct, earn_g_pct, dte, pe_val, is_financial),
        "roe_pct": roe_pct,
        "rev_growth_pct": rev_g_pct,
        "profit_growth_pct": earn_g_pct,
        "debt_to_equity": dte,
        "pe": pe_val,
    }

    if _DEBUG_FUND_COUNT < 5:
        print(f"[FUND DEBUG] {symbol}: {res}")
        _DEBUG_FUND_COUNT += 1

    cache[symbol] = res
    return res

def detect_upside_flag(sym: str, series: pd.Series, info_meta: dict, fund_cache: dict) -> dict | None:
    """
    Mathematical Bullish Flag detector:
    1. Impulse flagpole rally >= +8% over 3–25 bars.
    2. Consolidation of 4–25 bars retracing <= 50% of the flagpole height.
    3. Tight downward/sideways regression channel (std residual <= 3.5%) using 85th/15th percentile bands.
    """
    if len(series) < 40:
        return None

    s = series.tail(60).reset_index(drop=True)
    n = len(s)
    curr_close = float(s.iloc[-1])
    prev_close = float(s.iloc[-2])
    best_setup = None

    for peak_idx in range(n - 25, n - 3):
        pole_high = float(s.iloc[peak_idx])
        if pole_high < float(s.iloc[peak_idx - 1]) or pole_high < float(s.iloc[peak_idx + 1]):
            continue

        pole_start = max(0, peak_idx - 25)
        pole_seg = s.iloc[pole_start : peak_idx + 1]
        if len(pole_seg) < 4:
            continue

        pole_low = float(pole_seg.min())
        if pole_low <= 0 or pole_high <= pole_low:
            continue

        pole_gain_pct = ((pole_high - pole_low) / pole_low) * 100.0
        if pole_gain_pct < 8.0:
            continue

        flag_seg = s.iloc[peak_idx:]
        flag_len = len(flag_seg)
        if flag_len < 4:
            continue

        flag_low = float(flag_seg.min())
        flag_high = float(flag_seg.max())

        if flag_high > pole_high * 1.05:
            continue
        retrace_ratio = (pole_high - flag_low) / (pole_high - pole_low)
        if retrace_ratio > 0.50:
            continue

        fit_vals = flag_seg.iloc[:-1].to_numpy(dtype=float) if flag_len > 4 else flag_seg.to_numpy(dtype=float)
        x = np.arange(len(fit_vals), dtype=float)
        slope, intercept = np.polyfit(x, fit_vals, 1)

        daily_slope_pct = (slope / pole_high) * 100.0
        if daily_slope_pct > 0.25 or daily_slope_pct < -2.5:
            continue

        residuals = fit_vals - (slope * x + intercept)
        if (float(np.std(residuals)) / curr_close) > 0.035:
            continue

        upper_off = float(np.percentile(residuals, 85))
        lower_off = float(np.percentile(residuals, 15))

        today_mid = slope * float(flag_len - 1) + intercept
        upper_line = round(today_mid + upper_off, 2)
        lower_line = round(today_mid + lower_off, 2)

        if lower_line <= 0 or curr_close < lower_line * 0.98:
            continue

        is_breakout = (curr_close >= upper_line * 0.995) and (curr_close > prev_close)
        in_channel = (lower_line * 0.985 <= curr_close <= upper_line * 1.04)
        if not (is_breakout or in_channel):
            continue

        full_x = np.arange(flag_len, dtype=float)
        lower_band = (slope * full_x + intercept) + lower_off
        touches = int((np.abs(flag_seg.to_numpy(dtype=float) - lower_band) / lower_band <= 0.015).sum())

        status = "HOLDING_SUPPORT" if (is_breakout or curr_close >= prev_close) else "FALLING_TO_SUPPORT"

        if best_setup is None or (is_breakout and not best_setup["is_breakout"]) or pole_gain_pct > best_setup["pole_gain_pct"]:
            best_setup = {
                "pole_gain_pct": round(pole_gain_pct, 1),
                "support": lower_line,
                "resistance": upper_line,
                "touches": max(2, touches),
                "status": status,
                "is_breakout": is_breakout,
            }

    if not best_setup:
        return None

    primary_idx = info_meta["indices"][0]
    fund = evaluate_fundamentals(sym, fund_cache, info_meta["indices"])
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
        "pole_gain_pct": best_setup["pole_gain_pct"],
        "status": best_setup["status"],
        "index_url": info_meta["urls"][primary_idx],
        "screener_url": f"{SCREENER_BASE}/company/{encoded_sym}/",
        "chart_url": f"{TV_BASE}/chart/?symbol={encoded_sym}",
        "strong_fundamentals": fund.get("strong_fundamentals", False),
        **fund,
    }

def detect_symmetrical_triangle(sym: str, series: pd.Series, info_meta: dict, fund_cache: dict) -> dict | None:
    """
    Mathematical Symmetrical Triangle detector:
    1. Extracts 3-bar swing highs and swing lows over 15–55 bar windows.
    2. Upper ray slopes downward (m_H < 0) and lower ray slopes upward (m_L > 0).
    3. Computes exact geometric apex intersection x_apex and requires price to be
       coiling 40%–115% toward the apex with current width narrowed to 10%–75% of base width.
    """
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
    fund = evaluate_fundamentals(sym, fund_cache, info_meta["indices"])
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
        "chart_url": f"{TV_BASE}/chart/?symbol={encoded_sym}",
        "strong_fundamentals": fund.get("strong_fundamentals", False),
        **fund,
    }

def evaluate_horizon(sym: str, series: pd.Series, info_meta: dict, fund_cache: dict,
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
    fund = evaluate_fundamentals(sym, fund_cache, info_meta["indices"])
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
        "chart_url": f"{TV_BASE}/chart/?symbol={encoded_sym}",
        "strong_fundamentals": fund.get("strong_fundamentals", False),
        **fund,
    }

def scan_indices(index_names: list[str]) -> tuple[list[dict], list[dict], list[dict], list[dict], int]:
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
    long_hits, short_hits, flag_hits, triangle_hits = [], [], [], []
    fund_cache = load_previous_fundamentals("docs/data.json")

    for sym in closes_df.columns:
        series = closes_df[sym].dropna()
        lt = evaluate_horizon(
            sym, series, meta[sym], fund_cache,
            lookback=2500, swing_window=20, tolerance_pct=0.025,
            near_pct=0.03, breakdown_pct=0.015, range_window=250,
            pullback_window=125, max_pullback_ratio=0.90
        )
        if lt:
            long_hits.append(lt)

        st = evaluate_horizon(
            sym, series, meta[sym], fund_cache,
            lookback=90, swing_window=5, tolerance_pct=0.015,
            near_pct=0.02, breakdown_pct=0.01, range_window=65,
            pullback_window=30, max_pullback_ratio=0.95
        )
        if st:
            short_hits.append(st)

        flg = detect_upside_flag(sym, series, meta[sym], fund_cache)
        if flg:
            flag_hits.append(flg)

        tri = detect_symmetrical_triangle(sym, series, meta[sym], fund_cache)
        if tri:
            triangle_hits.append(tri)

    long_sorted = sorted(long_hits, key=lambda x: (-x["touches"], x["dist_pct"]))
    short_sorted = sorted(short_hits, key=lambda x: (-x["touches"], x["dist_pct"]))
    flag_sorted = sorted(flag_hits, key=lambda x: (-x.get("pole_gain_pct", 0), x["dist_pct"]))
    tri_sorted = sorted(triangle_hits, key=lambda x: (-x["touches"], x["dist_pct"]))

    populated = sum(1 for v in fund_cache.values() if v.get("roe_pct") is not None or v.get("pe") is not None)
    strong_total = sum(1 for v in fund_cache.values() if v.get("strong_fundamentals"))
    print(f"Fundamentals populated: {populated}/{len(fund_cache)} stocks | Strong fundamentals: {strong_total}")

    return long_sorted, short_sorted, flag_sorted, tri_sorted, len(closes_df.columns)

if __name__ == "__main__":
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    force_run = os.getenv("FORCE_RUN", "false").lower() == "true"

    if not force_run and not is_nse_open_today(now_ist):
        print(f"NSE closed on {now_ist.strftime('%d %b %Y')} (weekend/holiday). Skipping data.json update.")
        sys.exit(0)

    long_results, short_results, flag_results, tri_results, total_scanned = scan_indices(INDICES_TO_SCAN)
    payload = {
        "updated_at": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "indices": INDICES_TO_SCAN,
        "scanned_count": total_scanned,
        "count": len(long_results),
        "short_count": len(short_results),
        "flag_count": len(flag_results),
        "triangle_count": len(tri_results),
        "stocks": long_results,
        "short_term_stocks": short_results,
        "flag_stocks": flag_results,
        "triangle_stocks": tri_results,
    }
    os.makedirs("docs", exist_ok=True)
    with open("docs/data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Scanned {total_scanned} stocks -> Long-term: {len(long_results)}, Short-term: {len(short_results)}, Upside Flags: {len(flag_results)}, Triangles: {len(tri_results)}")
