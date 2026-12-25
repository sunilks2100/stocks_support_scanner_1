import io
import os
import re
import sys
import json
import time
from datetime import datetime, timezone, timedelta
import requests
import numpy as np
import pandas as pd
import yfinance as yf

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

def is_nse_open_today(ist_today) -> bool:
    """Checks weekends and NSE's official trading holiday calendar (works 24/7, even pre-open)."""
    if ist_today.weekday() >= 5:  # Saturday or Sunday
        return False
    try:
        headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://nseindia.com"}
        session = requests.Session()
        session.get("https://nseindia.com", headers=headers, timeout=10)
        url = "https://nseindia.com"
        resp = session.get(url, headers=headers, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            today_str = ist_today.strftime("%d-%b-%Y")  # e.g. '21-Dec-2026'
            cm_holidays = {h.get("tradingDate", "").strip() for h in data.get("CM", [])}
            if today_str in cm_holidays:
                return False
            return True
    except Exception:
        pass
    # Fallback: if market is past 9:30 AM IST, verify today's ^NSEI bar exists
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
    base_domain = "https://niftyindices.com"
    csv_url = f"{base_domain}/IndexConstituent/{slug}"
    headers = {"User-Agent": "Mozilla/5.0", "Referer": f"{base_domain}/"}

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
        nse_domain = "https://nseindia.com"
        session = requests.Session()
        session.get(nse_domain, headers=headers, timeout=10)
        api_url = f"{nse_domain}/api/equity-stockIndices?index={requests.utils.quote(key)}"
        data = session.get(api_url, headers=headers, timeout=15).json().get("data", [])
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


def classify_bottom_bounce(series: pd.Series, touches: int, status: str) -> str:
    """Classifies double/triple bottom bounce setups without altering core support logic."""
    c0, c1 = float(series.iloc[-1]), float(series.iloc[-2])
    c2 = float(series.iloc[-3]) if len(series) >= 3 else c1
    is_bouncing = (status == "HOLDING_SUPPORT") and (c0 > c1)

    if touches >= 3 and is_bouncing:
        return "TRIPLE_BOTTOM_BOUNCE"
    if touches == 2 and is_bouncing:
        return "DOUBLE_BOTTOM_BOUNCE"
    if touches >= 2 and c0 >= c2:
        return "DOUBLE_TRIPLE_BASE"
    return "NONE"


def evaluate_fundamentals(symbol: str, cache: dict) -> dict:
    if symbol in cache:
        return cache[symbol]
    default_res = {
        "strong_fundamentals": False, "roe_pct": None, "rev_growth_pct": None,
        "profit_growth_pct": None, "debt_to_equity": None, "pe": None,
    }
    try:
        info = yf.Ticker(f"{symbol}.NS").info or {}
        roe = info.get("returnOnEquity")
        rev_g = info.get("revenueGrowth")
        earn_g = info.get("earningsGrowth")
        dte_raw = info.get("debtToEquity")
        pe = info.get("trailingPE") or info.get("forwardPE")
        sector = (info.get("sector") or "").lower()

        roe_pct = round(roe * 100, 1) if isinstance(roe, (int, float)) else None
        rev_g_pct = round(rev_g * 100, 1) if isinstance(rev_g, (int, float)) else None
        earn_g_pct = round(earn_g * 100, 1) if isinstance(earn_g, (int, float)) else None
        dte = round(dte_raw / 100.0, 2) if isinstance(dte_raw, (int, float)) else None
        pe_val = round(pe, 1) if isinstance(pe, (int, float)) else None

        roe_ok = roe_pct is not None and roe_pct >= 15.0
        growth_ok = (rev_g_pct is not None and rev_g_pct >= 10.0) and (earn_g_pct is None or earn_g_pct >= 10.0)
        debt_ok = True if "financial" in sector else (dte is None or dte <= 1.0)

        res = {
            "strong_fundamentals": bool(roe_ok and growth_ok and debt_ok),
            "roe_pct": roe_pct, "rev_growth_pct": rev_g_pct, "profit_growth_pct": earn_g_pct,
            "debt_to_equity": dte, "pe": pe_val,
        }
        cache[symbol] = res
        return res
    except Exception:
        cache[symbol] = default_res
        return default_res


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
    fund = evaluate_fundamentals(sym, fund_cache)
    status = "FALLING_TO_SUPPORT" if curr_close < prev_close else "HOLDING_SUPPORT"

    return {
        "index": primary_idx,
        "indices": info_meta["indices"],
        "symbol": sym,
        "close": round(curr_close, 2),
        "support": sup["level"],
        "touches": sup["touches"],
        "dist_pct": round(((curr_close - sup["level"]) / sup["level"]) * 100, 2),
        "resistance": res["level"] if res else None,
        "status": status,
        "bottom_pattern": classify_bottom_bounce(series, sup["touches"], status),
        "index_url": info_meta["urls"][primary_idx],
        "screener_url": f"https://screener.in{requests.utils.quote(sym)}/",
        "chart_url": f"https://tradingview.com{requests.utils.quote(sym.lower())}",
        "strong_fundamentals": fund.get("strong_fundamentals", False),
        **fund,
    }


def scan_indices(index_names: list[str]) -> tuple[list[dict], list[dict], int]:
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
    long_hits, short_hits, fund_cache = [], [], {}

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

    long_sorted = sorted(long_hits, key=lambda x: (-x["touches"], x["dist_pct"]))
    short_sorted = sorted(short_hits, key=lambda x: (-x["touches"], x["dist_pct"]))
    return long_sorted, short_sorted, len(closes_df.columns)


if __name__ == "__main__":
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    force_run = os.getenv("FORCE_RUN", "false").lower() == "true"

    if not force_run and not is_nse_open_today(now_ist):
        print(f"NSE closed on {now_ist.strftime('%d %b %Y')} (weekend/holiday). Skipping data.json update.")
        sys.exit(0)

    long_results, short_results, total_scanned = scan_indices(INDICES_TO_SCAN)
    payload = {
        "updated_at": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "indices": INDICES_TO_SCAN,
        "scanned_count": total_scanned,
        "count": len(long_results),
        "short_count": len(short_results),
        "stocks": long_results,
        "short_term_stocks": short_results,
    }
    os.makedirs("docs", exist_ok=True)
    with open("docs/data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Scanned {total_scanned} stocks -> Long-term: {len(long_results)}, Short-term: {len(short_results)}")
