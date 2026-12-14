import datetime
import gspread
import numpy as np
import pandas as pd
import pytz
import streamlit as st
import yfinance as yf
from oauth2client.service_account import ServiceAccountCredentials


def _safe_float(val, default=0.0):
    try:
        cleaned = str(val).replace(",", "").replace("₹", "").replace("%", "").strip()
        if cleaned == "" or cleaned.lower() in ("nan", "none", "n/a"):
            return default
        num = float(cleaned)
        return default if np.isnan(num) or np.isinf(num) else num
    except (ValueError, TypeError):
        return default


def _connect_real_portfolio_sheet():
    scope = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/drive",
    ]
    credentials_dict = dict(st.secrets["gcp_service_account"])
    sheet_id = credentials_dict["sheet_id"]
    creds = ServiceAccountCredentials.from_json_keyfile_dict(credentials_dict, scope)
    client = gspread.authorize(creds)
    return client.open_by_key(sheet_id).worksheet("Real_Portfolio")


def load_real_portfolio_from_sheet():
    """Reads Symbol, Qty, Avg_Buy_Price from the Real_Portfolio tab."""
    try:
        ws = _connect_real_portfolio_sheet()
        records = ws.get_all_records()
    except gspread.exceptions.WorksheetNotFound:
        return None, "Tab 'Real_Portfolio' not found in Swing_Trading_DB. Create it with headers: Symbol, Qty, Avg_Buy_Price."
    except Exception as e:
        return None, f"Could not connect to Real_Portfolio tab: {e}"

    holdings = []
    for row in records:
        clean = {str(k).strip().lower(): v for k, v in row.items()}
        sym = str(clean.get("symbol", "")).strip().upper().replace(".NS", "")
        qty = _safe_float(clean.get("qty", 0.0), 0.0)
        avg_buy = _safe_float(clean.get("avg_buy_price", 0.0), 0.0)
        if sym and qty > 0 and avg_buy > 0:
            holdings.append({"Symbol": sym, "Qty": qty, "Avg_Buy_Price": avg_buy})

    if not holdings:
        return [], "Real_Portfolio tab is connected, but no valid rows (Symbol, Qty > 0, Avg_Buy_Price > 0) were found."
    return holdings, None


def parse_pasted_holdings(raw_text):
    """Parses lines formatted as: SYMBOL, QTY, AVG_BUY_PRICE (comma or tab separated)."""
    holdings = []
    for line in raw_text.strip().splitlines():
        line = line.strip()
        if not line or line.lower().startswith("symbol"):
            continue
        sep = "\t" if "\t" in line else ","
        parts = [p.strip() for p in line.split(sep)]
        if len(parts) < 3:
            continue
        sym = parts[0].upper().replace(".NS", "")
        qty = _safe_float(parts[1], 0.0)
        avg_buy = _safe_float(parts[2], 0.0)
        if sym and qty > 0 and avg_buy > 0:
            holdings.append({"Symbol": sym, "Qty": qty, "Avg_Buy_Price": avg_buy})
    return holdings


def _extract_ohlcv(live_data, yf_ticker):
    """Safely extracts High, Low, Close, Volume for single- or multi-ticker yfinance outputs."""
    if live_data is None or live_data.empty:
        return pd.DataFrame()

    if isinstance(live_data.columns, pd.MultiIndex):
        lvl0 = live_data.columns.get_level_values(0)
        lvl1 = live_data.columns.get_level_values(1)

        if "Close" in lvl0 and yf_ticker in lvl1:
            high_s = live_data["High"][yf_ticker]
            low_s = live_data["Low"][yf_ticker]
            close_s = live_data["Close"][yf_ticker]
            vol_s = live_data["Volume"][yf_ticker] if "Volume" in lvl0 else pd.Series(0.0, index=close_s.index)
        elif yf_ticker in lvl0 and "Close" in lvl1:
            high_s = live_data[yf_ticker]["High"]
            low_s = live_data[yf_ticker]["Low"]
            close_s = live_data[yf_ticker]["Close"]
            vol_s = live_data[yf_ticker]["Volume"] if "Volume" in lvl1 else pd.Series(0.0, index=close_s.index)
        else:
            return pd.DataFrame()
    else:
        if not all(c in live_data.columns for c in ("High", "Low", "Close")):
            return pd.DataFrame()
        high_s = live_data["High"]
        low_s = live_data["Low"]
        close_s = live_data["Close"]
        vol_s = live_data["Volume"] if "Volume" in live_data.columns else pd.Series(0.0, index=close_s.index)

    df = pd.DataFrame(
        {
            "High": pd.to_numeric(high_s.squeeze(), errors="coerce"),
            "Low": pd.to_numeric(low_s.squeeze(), errors="coerce"),
            "Close": pd.to_numeric(close_s.squeeze(), errors="coerce"),
            "Volume": pd.to_numeric(vol_s.squeeze(), errors="coerce").fillna(0.0),
        }
    ).dropna(subset=["High", "Low", "Close"])
    return df


def _compute_wilder_rsi(close_series, period=14):
    if len(close_series) < period + 2:
        return 50.0
    delta = close_series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    last_loss = float(avg_loss.iloc[-1])
    last_gain = float(avg_gain.iloc[-1])
    if np.isnan(last_gain) or np.isnan(last_loss):
        return 50.0
    if last_loss == 0:
        return 100.0 if last_gain > 0 else 50.0
    rs = last_gain / last_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_fundamentals_cached(yf_ticker):
    """Fetches basic fundamental health metrics once per 24h per ticker."""
    try:
        info = yf.Ticker(yf_ticker).info or {}
        rev_g = info.get("revenueGrowth")
        earn_g = info.get("earningsQuarterlyGrowth")
        roe = info.get("returnOnEquity")
        dte = info.get("debtToEquity")  # yfinance reports as % (e.g., 45.0 = 0.45x)

        rev_pct = round(rev_g * 100.0, 1) if isinstance(rev_g, (int, float)) and not np.isnan(rev_g) else None
        earn_pct = round(earn_g * 100.0, 1) if isinstance(earn_g, (int, float)) and not np.isnan(earn_g) else None
        roe_pct = round(roe * 100.0, 1) if isinstance(roe, (int, float)) and not np.isnan(roe) else None
        dte_ratio = round(dte / 100.0, 2) if isinstance(dte, (int, float)) and not np.isnan(dte) else None

        strong_growth = (rev_pct is not None and rev_pct >= 5.0) or (earn_pct is not None and earn_pct >= 5.0)
        weak_growth = (rev_pct is not None and rev_pct < 0.0) and (earn_pct is not None and earn_pct < 0.0)
        high_debt = dte_ratio is not None and dte_ratio > 2.0
        weak_roe = roe_pct is not None and roe_pct < 5.0
        good_roe = roe_pct is not None and roe_pct >= 12.0
        manageable_debt = dte_ratio is None or dte_ratio <= 1.2

        if weak_growth or (weak_roe and high_debt):
            quality = "Weak"
        elif strong_growth and good_roe and manageable_debt:
            quality = "Strong"
        elif rev_pct is None and earn_pct is None and roe_pct is None:
            quality = "N/A"
        else:
            quality = "Mixed"

        return {
            "Quality": quality,
            "Rev_Growth_%": rev_pct,
            "Earn_Growth_%": earn_pct,
            "ROE_%": roe_pct,
            "Debt_Equity": dte_ratio,
        }
    except Exception:
        return {
            "Quality": "N/A",
            "Rev_Growth_%": None,
            "Earn_Growth_%": None,
            "ROE_%": None,
            "Debt_Equity": None,
        }


def analyze_single_holding(stock_df, avg_buy, qty, bench_60d_ret, bench_below_sma50, fund_info):
    """
    Scores a single holding across 5 quantitative pillars (0-100) and outputs a
    4-bucket Hold-vs-Sell verdict with Hard Floor and Bounce Exit levels.
    """
    close = stock_df["Close"]
    high = stock_df["High"]
    low = stock_df["Low"]

    ltp = float(close.iloc[-1])
    invested = qty * avg_buy
    current_val = qty * ltp
    pnl_rs = current_val - invested
    pnl_pct = ((ltp - avg_buy) / avg_buy) * 100.0
    breakeven_needed = ((avg_buy - ltp) / ltp) * 100.0 if ltp < avg_buy else 0.0

    # Moving averages & slopes (safe for recent listings < 200 bars)
    sma50_series = close.rolling(50).mean()
    sma50 = float(sma50_series.iloc[-1]) if len(close) >= 50 else float(close.mean())
    sma50_prev = float(sma50_series.iloc[-11]) if len(close) >= 61 and not np.isnan(sma50_series.iloc[-11]) else sma50
    sma50_rising = sma50 >= sma50_prev

    has_sma200 = len(close) >= 200
    if has_sma200:
        sma200_series = close.rolling(200).mean()
        sma200 = float(sma200_series.iloc[-1])
        sma200_prev = float(sma200_series.iloc[-21]) if len(close) >= 221 and not np.isnan(sma200_series.iloc[-21]) else sma200
        sma200_rising = sma200 >= sma200_prev
    else:
        sma200 = sma50
        sma200_rising = sma50_rising

    dist_sma200_pct = ((ltp - sma200) / sma200) * 100.0 if sma200 > 0 else 0.0
    dist_sma50_pct = ((ltp - sma50) / sma50) * 100.0 if sma50 > 0 else 0.0

    # Support floors & 52W high
    low_20d = float(low.tail(20).min())
    low_60d = float(low.tail(60).min())
    high_52w = float(high.tail(252).max())
    dist_20d_low_pct = ((ltp - low_20d) / low_20d) * 100.0 if low_20d > 0 else 0.0
    dist_60d_low_pct = ((ltp - low_60d) / low_60d) * 100.0 if low_60d > 0 else 0.0
    dd_52w_pct = ((ltp - high_52w) / high_52w) * 100.0 if high_52w > 0 else 0.0

    # Relative Strength vs Benchmark (60 trading days)
    if len(close) >= 61:
        stock_60d_ret = ((ltp - float(close.iloc[-61])) / float(close.iloc[-61])) * 100.0
    else:
        stock_60d_ret = ((ltp - float(close.iloc[0])) / float(close.iloc[0])) * 100.0
    rs_60d = stock_60d_ret - bench_60d_ret

    # Institutional Volume Ratio (20D Down-Day Avg Vol / Up-Day Avg Vol)
    recent_21 = stock_df.tail(21).copy()
    recent_21["Chg"] = recent_21["Close"].diff()
    down_vols = recent_21.loc[recent_21["Chg"] < 0, "Volume"]
    up_vols = recent_21.loc[recent_21["Chg"] > 0, "Volume"]
    avg_down_v = float(down_vols.mean()) if len(down_vols) > 0 else 0.0
    avg_up_v = float(up_vols.mean()) if len(up_vols) > 0 else 0.0
    down_up_ratio = round(avg_down_v / avg_up_v, 2) if (avg_up_v > 0 and avg_down_v > 0) else 1.0

    # Momentum / Oversold RSI
    rsi = _compute_wilder_rsi(close, 14)

    # --- 5-PILLAR STRUCTURAL HEALTH SCORE (0 to 100) ---
    # Pillar 1: Trend Regime & Slope (30 pts)
    if ltp >= sma200 and sma200_rising:
        p1 = 30 if ltp >= sma50 else 24
    elif ltp >= sma200:
        p1 = 20 if ltp >= sma50 else 15
    elif dist_sma200_pct >= -3.0 and sma200_rising:
        p1 = 16
    elif ltp >= sma50:
        p1 = 12
    elif sma200_rising:
        p1 = 6
    else:
        p1 = 0

    # Pillar 2: Relative Strength vs Nifty 500 (20 pts)
    if rs_60d >= 5.0:
        p2 = 20
    elif rs_60d >= 0.0:
        p2 = 15
    elif rs_60d >= -5.0:
        p2 = 10
    elif rs_60d >= -12.0:
        p2 = 5
    else:
        p2 = 0

    # Pillar 3: Institutional Volume Footprint (20 pts)
    if down_up_ratio <= 0.85:
        p3 = 20
    elif down_up_ratio <= 1.05:
        p3 = 14
    elif down_up_ratio <= 1.30:
        p3 = 7
    else:
        p3 = 0

    # Pillar 4: Support Floor & Breakdown Check (15 pts)
    if dist_60d_low_pct <= 1.5:
        p4 = 0
    elif dist_60d_low_pct <= 5.0 or dist_20d_low_pct <= 2.0:
        p4 = 8
    else:
        p4 = 15

    # Pillar 5: Recovery Asymmetry / Drawdown from 52W High (15 pts)
    if dd_52w_pct >= -10.0:
        p5 = 15
    elif dd_52w_pct >= -20.0:
        p5 = 11
    elif dd_52w_pct >= -30.0:
        p5 = 6
    elif dd_52w_pct >= -40.0:
        p5 = 3
    else:
        p5 = 0

    health_score = int(p1 + p2 + p3 + p4 + p5)
    fund_quality = fund_info.get("Quality", "N/A")

    # --- 4-BUCKET VERDICT & ACTION LEVELS ---
    reasons = []
    above_or_near_rising_200 = (ltp >= sma200) or (dist_sma200_pct >= -3.0 and sma200_rising)
    active_breakdown = (
        ltp < sma200
        and ltp < sma50
        and (not sma50_rising)
        and (dist_60d_low_pct <= 1.5 or down_up_ratio > 1.30)
    )

    if above_or_near_rising_200 and dist_60d_low_pct > 1.5 and health_score >= 55:
        verdict = "🟢 HOLD (Healthy)"
        hard_floor = round(min(low_60d, sma200) * 0.99, 2) if ltp >= sma200 else round(low_60d * 0.99, 2)
        bounce_target = f"Trail 50-SMA (₹{round(sma50, 2)})"
        reasons.append(f"Structure intact ({dist_sma200_pct:+.1f}% vs 200-SMA)")
        reasons.append(f"Holding {dist_60d_low_pct:.1f}% above 60D floor")
    elif active_breakdown:
        if rsi < 30.0:
            verdict = "🟡 WAIT FOR BOUNCE"
            hard_floor = round(low_20d * 0.985, 2)
            bounce_target = f"₹{round(sma50, 2)} (50-SMA)"
            reasons.append(f"Downtrend active, but RSI {rsi} is deeply oversold")
            reasons.append("Avoid panic-selling at lows; trim into relief bounce")
        elif bench_below_sma50 and fund_quality == "Strong" and rsi < 38.0:
            verdict = "🟡 WAIT FOR BOUNCE"
            hard_floor = round(low_20d * 0.985, 2)
            bounce_target = f"₹{round(sma50, 2)} (50-SMA)"
            reasons.append("Broad Nifty 500 is weak, but fundamentals are Strong")
            reasons.append("Downgraded from Cut Loss; honor Hard Floor strictly")
        else:
            verdict = "🔴 CUT LOSS"
            hard_floor = round(low_20d * 0.99, 2)
            bounce_target = f"Exit now / ≤ ₹{round(sma50, 2)}"
            if dist_60d_low_pct <= 1.5:
                reasons.append("Making fresh 60-day lows below falling 50 & 200-SMA")
            if down_up_ratio > 1.30:
                reasons.append(f"Heavy red-day volume ({down_up_ratio}x Down/Up)")
    elif ltp < sma200 and (rsi < 32.0 or (dist_20d_low_pct <= 4.0 and dist_60d_low_pct > 1.5 and down_up_ratio <= 1.25)):
        verdict = "🟡 WAIT FOR BOUNCE"
        hard_floor = round(low_20d * 0.985, 2)
        target_px = round(min(sma50, avg_buy), 2) if sma50 > ltp else round(ltp * 1.06, 2)
        bounce_target = f"₹{target_px} (Trim Zone)"
        if rsi < 32.0:
            reasons.append(f"Washed out (RSI {rsi}); relief bounce likely")
        else:
            reasons.append(f"Basing near 20D support (₹{round(low_20d, 2)}) without heavy selling")
    else:
        verdict = "🟠 DEAD MONEY / ROTATE"
        hard_floor = round(low_20d * 0.99, 2)
        target_px = round(sma50, 2) if sma50 > ltp else round(ltp * 1.04, 2)
        bounce_target = f"₹{target_px} (Exit on Green)"
        reasons.append(f"Below key averages ({dist_sma200_pct:+.1f}% vs 200-SMA) with weak momentum")
        if rs_60d < 0:
            reasons.append(f"Lagging Nifty 500 by {abs(rs_60d):.1f}% over 60D")

    if fund_quality == "Weak":
        reasons.append("⚠️ Weak fundamentals (shrinking growth or high debt/low ROE)")
    elif fund_quality == "Strong":
        reasons.append("✅ Solid fundamentals (growth + ROE intact)")

    if not has_sma200:
        reasons.append("ℹ️ Less than 200 trading days listed (used 50-SMA proxy)")

    return {
        "LTP": round(ltp, 2),
        "Invested": round(invested, 2),
        "Current_Val": round(current_val, 2),
        "PnL_Rs": round(pnl_rs, 2),
        "PnL_%": round(pnl_pct, 2),
        "Breakeven_%": round(breakeven_needed, 1),
        "Health_Score": health_score,
        "Verdict": verdict,
        "Hard_Floor": hard_floor,
        "Bounce_Target": bounce_target,
        "RSI": rsi,
        "SMA200_Dist_%": round(dist_sma200_pct, 1),
        "SMA50_Dist_%": round(dist_sma50_pct, 1),
        "RS_60D_%": round(rs_60d, 1),
        "Down_Up_Vol": down_up_ratio,
        "DD_52W_%": round(dd_52w_pct, 1),
        "Fund_Quality": fund_quality,
        "Rev_Growth_%": fund_info.get("Rev_Growth_%"),
        "Earn_Growth_%": fund_info.get("Earn_Growth_%"),
        "ROE_%": fund_info.get("ROE_%"),
        "Debt_Equity": fund_info.get("Debt_Equity"),
        "Reasoning": " | ".join(reasons),
    }


def _fetch_benchmark_regime():
    """Fetches Nifty 500 (^CRSLDX) regime, falling back to Nifty 50 (^NSEI) if unavailable."""
    for ticker, label in (("^CRSLDX", "Nifty 500"), ("^NSEI", "Nifty 50 (Fallback)")):
        try:
            raw = yf.download(ticker, period="1y", progress=False, threads=False)
            df = _extract_ohlcv(raw, ticker)
            if len(df) >= 65:
                close = df["Close"]
                ltp = float(close.iloc[-1])
                sma50 = float(close.rolling(50).mean().iloc[-1])
                ret_60d = ((ltp - float(close.iloc[-61])) / float(close.iloc[-61])) * 100.0
                return {
                    "name": label,
                    "ltp": round(ltp, 2),
                    "sma50": round(sma50, 2),
                    "below_sma50": ltp < sma50,
                    "ret_60d": round(ret_60d, 2),
                }
        except Exception:
            continue
    return {"name": "Unavailable", "ltp": 0.0, "sma50": 0.0, "below_sma50": False, "ret_60d": 0.0}


def render_portfolio_triage_tab():
    """Renders Tab 4 (Real Portfolio Triage) completely isolated from the Nifty 50 paper bot."""
    st.subheader("🩺 Real Portfolio Triage (Nifty 500 Defense Engine)")
    st.caption(
        "Read-only exit and capital-protection diagnostics for your real demat holdings. "
        "Runs strictly on-demand—never touches your paper Portfolio, Journal, or Shadow logs."
    )

    source_mode = st.radio(
        "Holdings Source",
        ["Google Sheet (Real_Portfolio)", "Quick Paste (CSV / Tab-Separated)"],
        horizontal=True,
        key="triage_source_mode",
    )

    pasted_text = ""
    if source_mode == "Quick Paste (CSV / Tab-Separated)":
        pasted_text = st.text_area(
            "Paste one stock per line: Symbol, Qty, Avg_Buy_Price",
            placeholder="RVNL, 50, 485.00\nTATAPOWER, 30, 440.50",
            height=130,
            key="triage_paste_box",
        )

    col_btn1, col_btn2 = st.columns([1, 2])
    with col_btn1:
        run_clicked = st.button("🔍 Run Portfolio Triage", type="primary", use_container_width=True)
    with col_btn2:
        include_fundamentals = st.checkbox(
            "Include yfinance Fundamentals (24h cached)",
            value=True,
            key="triage_inc_fund",
        )

    if run_clicked:
        if source_mode == "Google Sheet (Real_Portfolio)":
            holdings, err = load_real_portfolio_from_sheet()
            if err:
                st.warning(err)
                return
        else:
            holdings = parse_pasted_holdings(pasted_text)
            if not holdings:
                st.warning("Paste at least one valid line formatted as: SYMBOL, QTY, AVG_BUY_PRICE")
                return

        with st.spinner(f"Analyzing {len(holdings)} real holdings against Nifty 500..."):
            bench = _fetch_benchmark_regime()
            yf_tickers = [f"{h['Symbol']}.NS" for h in holdings]

            bulk_data = yf.download(
                yf_tickers, period="2y", threads=False, progress=False
            )

            rows = []
            missing_syms = []
            for h in holdings:
                sym = h["Symbol"]
                yf_t = f"{sym}.NS"
                stock_df = _extract_ohlcv(bulk_data, yf_t)
                if len(stock_df) < 25:
                    missing_syms.append(sym)
                    continue

                fund_info = (
                    fetch_fundamentals_cached(yf_t)
                    if include_fundamentals
                    else {"Quality": "Skipped", "Rev_Growth_%": None, "Earn_Growth_%": None, "ROE_%": None, "Debt_Equity": None}
                )

                res = analyze_single_holding(
                    stock_df=stock_df,
                    avg_buy=h["Avg_Buy_Price"],
                    qty=h["Qty"],
                    bench_60d_ret=bench["ret_60d"],
                    bench_below_sma50=bench["below_sma50"],
                    fund_info=fund_info,
                )
                res["Symbol"] = sym
                res["Qty"] = h["Qty"]
                res["Avg_Buy"] = round(h["Avg_Buy_Price"], 2)
                rows.append(res)

            st.session_state["triage_results"] = {
                "rows": rows,
                "bench": bench,
                "missing": missing_syms,
                "timestamp": datetime.datetime.now(pytz.timezone("Asia/Kolkata")).strftime("%d %b %Y, %H:%M IST"),
            }

    cached = st.session_state.get("triage_results")
    if not cached:
        st.info("Click **🔍 Run Portfolio Triage** to evaluate your real holdings. Nothing runs automatically in the background.")
        return

    rows = cached["rows"]
    bench = cached["bench"]
    missing = cached["missing"]

    if missing:
        st.warning(f"Skipped (insufficient Yahoo Finance data): {', '.join(missing)}")
    if not rows:
        st.error("No holdings could be analyzed. Check NSE ticker spellings.")
        return

    df_res = pd.DataFrame(rows)
    verdict_order = {
        "🔴 CUT LOSS": 0,
        "🟠 DEAD MONEY / ROTATE": 1,
        "🟡 WAIT FOR BOUNCE": 2,
        "🟢 HOLD (Healthy)": 3,
    }
    df_res["_rank"] = df_res["Verdict"].map(verdict_order).fillna(4)
    df_res = df_res.sort_values(by=["_rank", "Health_Score"], ascending=[True, True]).drop(columns=["_rank"])

    # --- Top Summary Banner ---
    total_inv = df_res["Invested"].sum()
    total_val = df_res["Current_Val"].sum()
    total_pnl = total_val - total_inv
    total_pnl_pct = (total_pnl / total_inv * 100.0) if total_inv > 0 else 0.0

    regime_txt = "🔴 WEAK (< 50-SMA)" if bench["below_sma50"] else "🟢 HEALTHY (> 50-SMA)"
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Invested Capital", f"₹{total_inv:,.0f}")
    m2.metric("Current Value", f"₹{total_val:,.0f}", f"{total_pnl_pct:+.1f}%")
    m3.metric("Unrealized P&L", f"₹{total_pnl:+,.0f}")
    m4.metric(f"{bench['name']} Regime", regime_txt, f"60D: {bench['ret_60d']:+.1f}%")

    # Bucket counts
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("🔴 Cut Loss", int((df_res["Verdict"] == "🔴 CUT LOSS").sum()))
    c2.metric("🟠 Dead Money / Rotate", int((df_res["Verdict"] == "🟠 DEAD MONEY / ROTATE").sum()))
    c3.metric("🟡 Wait for Bounce", int((df_res["Verdict"] == "🟡 WAIT FOR BOUNCE").sum()))
    c4.metric("🟢 Hold (Healthy)", int((df_res["Verdict"] == "🟢 HOLD (Healthy)").sum()))

    st.markdown("---")
    st.markdown(f"### Triage Action Table *(Last run: {cached['timestamp']})*")

    display_cols = [
        "Symbol", "Verdict", "Health_Score", "LTP", "Avg_Buy", "PnL_%", "Breakeven_%",
        "Hard_Floor", "Bounce_Target", "RSI", "SMA200_Dist_%", "RS_60D_%", "Down_Up_Vol", "Fund_Quality"
    ]
    st.dataframe(df_res[display_cols], use_container_width=True, hide_index=True)

    st.markdown("### Per-Stock Diagnostic Breakdown")
    for _, r in df_res.iterrows():
        header = f"{r['Verdict']}  |  {r['Symbol']}  |  Score: {r['Health_Score']}/100  |  P&L: {r['PnL_%']:+.1f}% (Needs +{r['Breakeven_%']:.1f}% to breakeven)"
        with st.expander(header):
            st.write(f"**Action Levels:** Hard Floor (Close below = Exit): **₹{r['Hard_Floor']}**  |  Bounce / Trim Reference: **{r['Bounce_Target']}**")
            st.write(f"**Why:** {r['Reasoning']}")
            f_rev = f"{r['Rev_Growth_%']}%" if r["Rev_Growth_%"] is not None else "N/A"
            f_earn = f"{r['Earn_Growth_%']}%" if r["Earn_Growth_%"] is not None else "N/A"
            f_roe = f"{r['ROE_%']}%" if r["ROE_%"] is not None else "N/A"
            f_dte = f"{r['Debt_Equity']}x" if r["Debt_Equity"] is not None else "N/A"
            st.caption(
                f"Technicals -> RSI: {r['RSI']} | 200-SMA Dist: {r['SMA200_Dist_%']:+.1f}% | 50-SMA Dist: {r['SMA50_Dist_%']:+.1f}% | "
                f"60D RS vs Bench: {r['RS_60D_%']:+.1f}% | Down/Up Vol: {r['Down_Up_Vol']}x | 52W DD: {r['DD_52W_%']:.1f}%"
            )
            st.caption(
                f"Fundamentals ({r['Fund_Quality']}) -> Rev Growth: {f_rev} | Qtr Earnings Growth: {f_earn} | ROE: {f_roe} | Debt/Equity: {f_dte}"
            )
