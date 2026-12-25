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

    # Flagpole peak occurred 4 to 25 trading days ago
    for peak_idx in range(n - 25, n - 3):
        pole_high = float(s.iloc[peak_idx])
        # 3-bar local peak check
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

        # Must not overshoot flagpole peak significantly or retrace > 50% of flagpole
        if flag_high > pole_high * 1.05:
            continue
        retrace_ratio = (pole_high - flag_low) / (pole_high - pole_low)
        if retrace_ratio > 0.50:
            continue

        # Fit channel midline on flag bars prior to today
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
    fund = evaluate_fundamentals(sym, fund_cache)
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

        # 3-bar local swing highs and lows (excluding today's bar)
        highs, lows = [], []
        for i in range(1, m - 2):
            v = float(seg.iloc[i])
            if v >= float(seg.iloc[i - 1]) and v > float(seg.iloc[i + 1]):
                highs.append((float(i), v))
            if v <= float(seg.iloc[i - 1]) and v < float(seg.iloc[i + 1]):
                lows.append((float(i), v))

        if len(highs) < 2 or len(lows) < 2:
            continue

        # Take earliest anchor pivot and most recent distinct pivot (separated by >= 4 bars)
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

        # Converging rays: upper slopes down, lower slopes up
        if m_h >= -1e-4 or m_l <= 1e-4:
            continue

        b_h = h1[1] - m_h * h1[0]
        b_l = l1[1] - m_l * l1[0]

        # Exact geometric apex intersection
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

        # Verify interior bars don't severely violate the triangle boundaries
        idx_arr = np.arange(m - 1, dtype=float)
        interior = seg.iloc[:-1].to_numpy(dtype=float)
        if np.any(interior > (m_h * idx_arr + b_h) * 1.02) or np.any(interior < (m_l * idx_arr + b_l) * 0.98):
            continue

        # Price must be inside triangle or breaking out above upper ray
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
    fund = evaluate_fundamentals(sym, fund_cache)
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
