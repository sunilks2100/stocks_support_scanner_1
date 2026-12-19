import io
import os
import re
import json
import time
from datetime import datetime, timezone, timedelta
import requests
import numpy as np
import pandas as pd
import yfinance as yf

INDICES_TO_SCAN = [
    "NIFTY 50", "NIFTY NEXT 50", "NIFTY MIDCAP 150", "NIFTY SMALLCAP 250",
    "NIFTY MICROCAP 250", "NIFTY 500", "NIFTY TOTAL MARKET",
    "NIFTY BANK", "NIFTY IT", "NIFTY PHARMA", "NIFTY AUTO", "NIFTY FMCG",
    "NIFTY METAL", "NIFTY ENERGY", "NIFTY REALTY", "NIFTY PSU BANK", "NIFTY PSE"
]

CUSTOM_SLUGS = {
    "NIFTY MICROCAP 250": "ind_niftymicrocap_250list.csv",
    "NIFTY TOTAL MARKET": "ind_niftytotalmarketlist.csv",
}

def build_index_slug(name: str) -> str:
    key = re.sub(r"\s+", " ", name.strip().upper())
    if key in CUSTOM_SLUGS:
        return CUSTOM_SLUGS[key]
    clean = key.lower().replace(" ", "")
    return f"ind_{clean}list.csv"

def get_index_symbols(index_name: str) -> tuple[list[str], str]:
    key = re.sub(r"\s+", " ", index_name.strip().upper())
    slug = build_index_slug(key)
    csv_url = "https://niftyindices.com" + "/IndexConstituent/" + slug
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://niftyindices.com",
        "api_url": "https://nseindia.com" + "/api/equity-stockIndices?index=" + requests.utils.quote(key),
    }

    try:
        resp = requests.get(csv_url, headers=headers, timeout=20)
        if resp.status_code == 200 and "Symbol" in resp.text[:300]:
            df_const = pd.read_csv(io.StringIO(resp.text))
            if "Series" in df_const.columns:
                df_const = df_const[df_const["Series"] == "EQ"]
            syms = [f"{s.strip()}.NS" for s in df_const["Symbol"].dropna().unique()]
            print(f"[{key}] CSV Link -> {csv_url} ({len(syms)} stocks)")
            return syms, csv_url
    except Exception as exc:
        print(f"[{key}] Skipped ({exc})")

    return [], csv_url

def download_closes_in_chunks(yf_symbols: list[str], chunk_size: int = 250) -> pd.DataFrame:
    """Downloads 10Y split-adjusted (dividend-unadjusted) daily closes in 250-stock batches."""
    frames = []
    for i in range(0, len(yf_symbols), chunk_size):
        batch = yf_symbols[i : i + chunk_size]
        raw = yf.download(
            tickers=batch, period="10y", interval="1d",
            auto_adjust=False, threads=True, progress=False
        )
        if raw.empty:
            continue
        closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
        if len(batch) == 1 and "Close" in closes.columns:
            closes.columns = [batch[0]]
        closes.columns = [c.replace(".NS", "") for c in closes.columns]
        frames.append(closes)
        time.sleep(1)

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, axis=1).loc[:, lambda df: ~df.columns.duplicated()]

def find_all_close_supports(closes: pd.Series, lookback: int = 2500, swing_window: int = 20,
                            tolerance_pct: float = 0.025) -> dict:
    s = closes.dropna().tail(lookback).reset_index(drop=True)
    if len(s) < (swing_window * 2 + 10):
        return {"supports": [], "resistances": []}

    troughs, peaks = [], []
    for i in range(swing_window, len(s) - swing_window):
        window = s.iloc[i - swing_window : i + swing_window + 1]
        if s.iloc[i] == window.min():
            troughs.append(float(s.iloc[i]))
        if s.iloc[i] == window.max():
            peaks.append(float(s.iloc[i]))

    abs_min = float(s.min())
    if not any(abs(t - abs_min) / abs_min <= tolerance_pct for t in troughs):
        troughs.append(abs_min)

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

    return {"supports": cluster(troughs), "resistances": cluster(peaks)}

def evaluate_fundamentals(symbol: str) -> dict:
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

        is_financial = "financial" in sector
        roe_ok = (roe_pct is not None and roe_pct >= 15.0)
        growth_ok = (rev_g_pct is not None and rev_g_pct >= 10.0) and (
            earn_g_pct is None or earn_g_pct >= 10.0
        )
        debt_ok = True if is_financial else (dte is None or dte <= 1.0)

        return {
            "strong_fundamentals": bool(roe_ok and growth_ok and debt_ok),
            "roe_pct": roe_pct,
            "rev_growth_pct": rev_g_pct,
            "profit_growth_pct": earn_g_pct,
            "debt_to_equity": dte,
            "pe": pe_val,
        }
    except Exception:
        return {
            "strong_fundamentals": False,
            "roe_pct": None,
            "rev_growth_pct": None,
            "profit_growth_pct": None,
            "debt_to_equity": None,
            "pe": None,
        }

def scan_indices(index_names: list[str], near_pct: float = 0.03,
                 breakdown_pct: float = 0.015, lookback: int = 2500) -> tuple[list[dict], int]:
    meta = {}
    for idx in index_names:
        syms, used_url = get_index_symbols(idx)
        for yf_sym in syms:
            clean_sym = yf_sym.replace(".NS", "")
            if clean_sym not in meta:
                meta[clean_sym] = {"indices": [], "urls": {}}
            if idx.upper() not in meta[clean_sym]["indices"]:
                meta[clean_sym]["indices"].append(idx.upper())
                meta[clean_sym]["urls"][idx.upper()] = used_url

    closes_df = download_closes_in_chunks([f"{s}.NS" for s in meta], chunk_size=250)
    scanned_count = len(closes_df.columns)

    hits = []
    for sym in closes_df.columns:
        series = closes_df[sym].dropna()
        if len(series) < 60:
            continue

        curr_close, prev_close = float(series.iloc[-1]), float(series.iloc[-2])
        zones = find_all_close_supports(series, lookback=lookback)
        nearby = [
            z for z in zones["supports"]
            if z["low"] * (1 - breakdown_pct) <= curr_close <= z["high"] * (1 + near_pct)
        ]
        if not nearby:
            continue

        sup = sorted(nearby, key=lambda z: (-z["touches"], abs(curr_close - z["level"])))[0]
        above_res = [z for z in zones["resistances"] if z["level"] > curr_close]
        res = min(above_res, key=lambda x: x["level"]) if above_res else None
        dist_pct = round(((curr_close - sup["level"]) / sup["level"]) * 100, 2)
        primary_idx = meta[sym]["indices"][0]

        fund = evaluate_fundamentals(sym)
        screener_url = "https://screener.in" + "/company/" + sym + "/"

        hits.append({
            "index": primary_idx,
            "indices": meta[sym]["indices"],
            "symbol": sym,
            "close": round(curr_close, 2),
            "support": sup["level"],
            "touches": sup["touches"],
            "dist_pct": dist_pct,
            "resistance": res["level"] if res else None,
            "status": "FALLING_TO_SUPPORT" if curr_close < prev_close else "HOLDING_SUPPORT",
            "index_url": meta[sym]["urls"][primary_idx],
            "screener_url": screener_url,
            **fund,
        })

    return sorted(hits, key=lambda x: (-x["touches"], x["dist_pct"])), scanned_count

if __name__ == "__main__":
    results, total_scanned = scan_indices(INDICES_TO_SCAN)
    ist = timezone(timedelta(hours=5, minutes=30))
    payload = {
        "updated_at": datetime.now(ist).strftime("%d %b %Y, %I:%M %p IST") + " (10Y Horizon)",
        "indices": INDICES_TO_SCAN,
        "scanned_count": total_scanned,
        "count": len(results),
        "strong_count": sum(1 for r in results if r["strong_fundamentals"]),
        "stocks": results,
    }
    os.makedirs("docs", exist_ok=True)
    with open("docs/data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Scanned {total_scanned} unique stocks -> saved {len(results)} at support to docs/data.json")
