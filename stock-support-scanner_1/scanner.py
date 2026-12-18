import io
import os
import re
import json
from datetime import datetime, timezone, timedelta
import requests
import numpy as np
import pandas as pd
import yfinance as yf

INDICES_TO_SCAN = ["NIFTY 50", "NIFTY MIDCAP 150"]

CUSTOM_SLUGS = {
    "NIFTY 50": "ind_nifty50list.csv",
    "NIFTY NEXT 50": "ind_niftynext50list.csv",
    "NIFTY 100": "ind_nifty100list.csv",
    "NIFTY 200": "ind_nifty200list.csv",
    "NIFTY 500": "ind_nifty500list.csv",
    "NIFTY MIDCAP 150": "ind_niftymidcap150list.csv",
    "NIFTY SMALLCAP 250": "ind_niftysmallcap250list.csv",
    "NIFTY BANK": "ind_niftybanklist.csv",
    "NIFTY IT": "ind_niftyitlist.csv",
}

def get_index_symbols(index_name: str) -> tuple[list[str], str]:
    key = re.sub(r"\s+", " ", index_name.strip().upper())
    slug = CUSTOM_SLUGS.get(key, f"ind_{key.lower().replace(' ', '')}list.csv")
    csv_url = f"https://niftyindices.com{slug}"
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://niftyindices.com"}

    try:
        resp = requests.get(csv_url, headers=headers, timeout=15)
        if resp.status_code == 200 and "Symbol" in resp.text[:200]:
            df_const = pd.read_csv(io.StringIO(resp.text))
            if "Series" in df_const.columns:
                df_const = df_const[df_const["Series"] == "EQ"]
            syms = [f"{s.strip()}.NS" for s in df_const["Symbol"].dropna().unique()]
            print(f"[{key}] CSV Link -> {csv_url} ({len(syms)} stocks)")
            return syms, csv_url
    except Exception:
        pass

    session = requests.Session()
    session.get("https://nseindia.com", headers=headers, timeout=10)
    api_url = f"https://nseindia.com{requests.utils.quote(key)}"
    data = session.get(api_url, headers=headers, timeout=15).json().get("data", [])
    syms = [f"{item['symbol'].strip()}.NS" for item in data if item.get("series") == "EQ"]
    print(f"[{key}] API Fallback -> {api_url} ({len(syms)} stocks)")
    return syms, api_url

def find_all_close_supports(closes: pd.Series, lookback: int = 250, swing_window: int = 5,
                            tolerance_pct: float = 0.015) -> dict:
    s = closes.dropna().tail(lookback).reset_index(drop=True)
    if len(s) < (swing_window * 2 + 5):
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

def scan_indices(index_names: list[str], near_pct: float = 0.025,
                 breakdown_pct: float = 0.01, lookback: int = 250) -> list[dict]:
    meta = {}
    for idx in index_names:
        syms, used_url = get_index_symbols(idx)
        for yf_sym in syms:
            meta[yf_sym.replace(".NS", "")] = {"index": idx.upper(), "url": used_url}

    raw = yf.download(
        tickers=[f"{s}.NS" for s in meta], period="1y", interval="1d",
        auto_adjust=True, threads=True, progress=False
    )
    closes_df = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    closes_df.columns = [c.replace(".NS", "") for c in closes_df.columns]

    hits = []
    for sym in closes_df.columns:
        series = closes_df[sym].dropna()
        if len(series) < 30:
            continue

        curr_close, prev_close = float(series.iloc[-1]), float(series.iloc[-2])
        zones = find_all_close_supports(series, lookback=lookback)
        nearby = [
            z for z in zones["supports"]
            if z["low"] * (1 - breakdown_pct) <= curr_close <= z["high"] * (1 + near_pct)
        ]
        if not nearby:
            continue

        sup = nearby[0]
        above_res = [z for z in zones["resistances"] if z["level"] > curr_close]
        res = min(above_res, key=lambda x: x["level"]) if above_res else None
        dist_pct = round(((curr_close - sup["level"]) / sup["level"]) * 100, 2)

        hits.append({
            "index": meta[sym]["index"],
            "symbol": sym,
            "close": round(curr_close, 2),
            "support": sup["level"],
            "touches": sup["touches"],
            "dist_pct": dist_pct,
            "resistance": res["level"] if res else None,
            "status": "FALLING_TO_SUPPORT" if curr_close < prev_close else "HOLDING_SUPPORT",
            "index_url": meta[sym]["url"],
        })

    return sorted(hits, key=lambda x: (x["dist_pct"], -x["touches"]))

if __name__ == "__main__":
    results = scan_indices(INDICES_TO_SCAN)
    ist = timezone(timedelta(hours=5, minutes=30))
    payload = {
        "updated_at": datetime.now(ist).strftime("%d %b %Y, %I:%M %p IST"),
        "indices": INDICES_TO_SCAN,
        "count": len(results),
        "stocks": results,
    }
    os.makedirs("docs", exist_ok=True)
    with open("docs/data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"Saved {len(results)} stocks to docs/data.json")
