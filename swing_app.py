import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import datetime
import pytz
import time
import threading
from streamlit.runtime.scriptrunner import add_script_run_ctx
from streamlit_autorefresh import st_autorefresh
from analysis import run_advanced_audit
from ghost_dashboard import render_ghost_portfolio  

# 🟢 THE MODULAR IMPORTS (Updated to include V3)
from ai_core import load_v3_brain, ask_v3_challenger
from indicators import calculate_rsi
from database import init_google_sheet, fetch_sheet_data, save_portfolio_cloud, log_trade_journal, log_ai_veto, log_signal_cloud, load_signals_from_cloud, sync_ghost_labels_to_cloud
from agent_interceptor import evaluate_and_log_shadow_trade, auto_grade_shadow_log, fetch_todays_shadow_log
from vision_analyzer import evaluate_and_log_vision_trade
from auto_ghost_labeler import run_automated_labeling
from backfill_metrics import run_historical_backfill

# --- 1. SYSTEM CONFIGURATION (MUST BE FIRST) ---
st.set_page_config(page_title="Elite Quant Terminal", layout="wide")

if 'special_session' not in st.session_state: 
    st.session_state.special_session = False

ist = pytz.timezone('Asia/Kolkata')
now = datetime.datetime.now(ist)
today_str = now.strftime("%Y-%m-%d")

# 🟢 LOAD V3 BRAIN INTO MEMORY
v3_model = load_v3_brain()

market_open = datetime.time(9, 15)
market_close = datetime.time(15, 30)
is_market_active = ((now.weekday() < 5) and (market_open <= now.time() < market_close)) or st.session_state.get('special_session', False)

if is_market_active:
    st_autorefresh(interval=300000, key="quant_v18_active_only")
else:
    st.info("🌙 Market is Closed. Auto-refresh is paused to save resources.")

# 🟢 AUTO-CONNECT: Initializes DB connection immediately on app startup
if 'db_connected' not in st.session_state:
    try:
        st.session_state.db_connected = init_google_sheet()
    except Exception:
        st.session_state.db_connected = False

# --- 3. SESSION STATE ---
if 'portfolio' not in st.session_state: st.session_state.portfolio = fetch_sheet_data("Portfolio")
if 'journal' not in st.session_state: st.session_state.journal = fetch_sheet_data("Journal")
if 'blacklist' not in st.session_state: st.session_state.blacklist = []
if 'notifications' not in st.session_state: st.session_state.notifications = []
if 'vetoed_today' not in st.session_state: st.session_state.vetoed_today = [] # 🟢 VULNERABILITY 2: Memory Bank added
if 'shadow_logged_today' not in st.session_state: st.session_state.shadow_logged_today = []
if 'vision_logged_today' not in st.session_state: st.session_state.vision_logged_today = [] # 🟢 NEW VISION MEMORY

# Reset everything if it is a new day
if 'last_run_date' not in st.session_state or st.session_state.last_run_date != today_str:
    st.session_state.last_run_date = today_str
    st.session_state.signal_history = load_signals_from_cloud()
    st.session_state.notifications = []
    
    # Seed blacklist from today's closed Journal trades so afternoon refreshes don't re-buy sold stocks
    st.session_state.blacklist = [
        str(j.get('Symbol', '')) for j in st.session_state.journal
        if str(j.get('ExitDate', '')) == today_str
    ]
    
    # 🟢 SEED THE MEMORY BANK FROM GOOGLE SHEETS
    if st.session_state.db_connected:
        try:
            sheet_id = st.secrets["gcp_service_account"]["sheet_id"]
            # 1. Fetch memory of what was already logged today (Agentic Log)
            st.session_state.shadow_logged_today = fetch_todays_shadow_log(sheet_id)
            
            # 🟢 FIX 2: Clone the Agentic cloud memory to the Vision AI so it survives page reloads!
            st.session_state.vision_logged_today = list(st.session_state.shadow_logged_today)
            
            # 2. Seed today's AI Vetoes so page reloads after 1:30 PM don't re-trigger veto toasts
            veto_rows = fetch_sheet_data("AI_Veto_Log")
            st.session_state.vetoed_today = [
                str(r.get('Symbol', '')) for r in veto_rows
                if str(r.get('Date', '')).startswith(today_str)
            ]
            
            # 3. Run the morning graders silently in a BACKGROUND THREAD
            def run_background_graders():
                try:
                    auto_grade_shadow_log(sheet_id)
                    run_automated_labeling()
                except Exception as e:
                    print(f"[BACKGROUND THREAD ERROR]: {e}")

            grader_thread = threading.Thread(target=run_background_graders)
            add_script_run_ctx(grader_thread) # Securely passes Streamlit's UI context to the thread
            grader_thread.start()
            
        except Exception as e:
            st.session_state.shadow_logged_today = []
            st.session_state.vision_logged_today = []
            st.session_state.vetoed_today = []

# --- 4. SIDEBAR & NOTIFICATIONS ---
with st.sidebar:
    st.header("⚙️ Control Panel")
    st.caption("Active Strategy: **🛡️ Swing (Sentinel)**")
    st.divider()
    
    st.subheader("🤖 Auto-Bot")
    if st.session_state.db_connected:
        bot_active = st.checkbox("Enable Auto-Buying", value=True)
        auto_sell = st.checkbox("Enable Auto-Sell-Off", value=True, help="Automatically sells when SL is hit")
    else:
        st.error("⚠️ Offline: Trading Disabled")
        bot_active, auto_sell = False, False
        
    risk_per_trade = st.slider("Swing Risk (%)", 1.0, 8.0, 3.0)
    
    st.divider()
    st.subheader("🔔 Notification Log")
    if not st.session_state.notifications:
        st.caption("No recent activity.")
    else:
        for note in reversed(st.session_state.notifications[-8:]):
            st.info(note)
            
    if st.button("🗑️ Clear Logs"):
        st.session_state.notifications = []
        st.rerun()
        
    st.divider()
    if st.button("💾 Force Save to Cloud"):
        save_portfolio_cloud(st.session_state.portfolio)
        if st.session_state.db_connected: st.success("Synced!")
        
    if st.button("🔄 Force Reload DB"):
        st.session_state.journal = fetch_sheet_data("Journal")
        st.session_state.portfolio = fetch_sheet_data("Portfolio")
        st.success("Data reloaded from Cloud!")
        st.rerun()

    with st.expander("🔧 Diagnostics"):
        show_all = st.checkbox("Show 'WAIT' Stocks", value=True) 
        if st.button("Test DB Connection"):
            if init_google_sheet(): 
                st.session_state.db_connected = True
                st.success("✅ Connected")
            else: 
                st.session_state.db_connected = False
                st.error("❌ Failed")
        
        st.divider()
        if st.button("⏳ Run Legacy Backfill"):
            with st.spinner("Simulating historical 8-day windows..."):
                try:
                    run_historical_backfill()
                    st.success("✅ Database backfill complete! Legacy trades are now fully standardized.")
                except Exception as e:
                    st.error(f"❌ Backfill failed: {e}")

    st.divider()
    st.subheader("🛠️ Emergency API Override")
    st.session_state.special_session = st.checkbox("🎇 Force Special Session (Muhurat)", value=st.session_state.get('special_session', False))
    use_manual_nifty = st.checkbox("Force Manual Nifty Data", help="Check this if yfinance is frozen or showing old dates.")
    manual_intraday = st.number_input("Enter Live Nifty % (e.g., -0.45)", value=0.00, step=0.05)
    manual_5d = st.number_input("Enter 5-Day Nifty % (e.g., -2.10)", value=0.00, step=0.05)

# --- 5. MARKET DATA & SHIELD ---
NIFTY_50 = ["ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL", "BSE", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL", "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDIGO", "INFY", "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI", "MAXHEALTH", "NESTLEIND", "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN", "SUNPHARMA", "TATACONSUM", "TATASTEEL", "TCS", "TECHM", "TITAN", "TMPV", "TRENT", "ULTRACEMCO"]
TICKERS = [f"{t}.NS" for t in NIFTY_50]

@st.cache_data(ttl=60)
def get_market_data():
    try:
        # 🟢 FIX 1: Extracted 'Open' prices to fix the Wick Math vulnerabilities globally
        if now.time() < datetime.time(9, 0): return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
        data = yf.download(TICKERS + ["^NSEI", "^INDIAVIX"], period="1y", threads=False, progress=False)
        return data['Close'], data['Volume'], data['High'], data['Open']
    except: return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

closes, volumes, highs, opens = get_market_data()

nifty_5d_trend = 0.0  
intraday_pct = 0.0    
is_safe_to_buy = False
market_status_msg = "⚪ MARKET DATA LOADING..."

if use_manual_nifty:
    intraday_pct = float(manual_intraday)
    nifty_5d_trend = float(manual_5d)
    is_bleeding = intraday_pct < -0.5
    is_macro_bullish = True 
    is_safe_to_buy = not is_bleeding
    if is_bleeding: market_status_msg = f"🔴 MANUAL OVERRIDE: Nifty Bleeding ({intraday_pct:.2f}%) - Buying Halted"
    else: market_status_msg = f"⚠️ MANUAL OVERRIDE ACTIVE: Intraday {intraday_pct}%, 5-Day {nifty_5d_trend}%"

elif not closes.empty and '^NSEI' in closes.columns:
    nifty_closes = closes['^NSEI'].dropna()
    if len(nifty_closes) > 20:
        last_data_date = nifty_closes.index[-1].tz_localize(None).strftime("%Y-%m-%d")
        if last_data_date != today_str:
            if now.weekday() >= 5 and not st.session_state.get('special_session', False): 
                market_status_msg = "🏖️ Chill! It's the weekend. The AI is sleeping, go enjoy your day off."
                is_safe_to_buy = False
            else:
                market_status_msg = f"⚠️ API LAG: yfinance stuck on {last_data_date}. Waiting for live sync..."
                is_safe_to_buy = False 
        else:
            nifty_sma20 = nifty_closes.rolling(20).mean().iloc[-1]
            nifty_curr = nifty_closes.iloc[-1]
            nifty_prev = nifty_closes.iloc[-2]
            if len(nifty_closes) > 5:
                nifty_5d_prev = nifty_closes.iloc[-6]
                nifty_5d_trend = ((nifty_curr - nifty_5d_prev) / nifty_5d_prev) * 100
            intraday_pct = ((nifty_curr - nifty_prev) / nifty_prev) * 100
            is_macro_bullish = nifty_curr > nifty_sma20
            is_bleeding = intraday_pct < -0.5
            is_safe_to_buy = is_macro_bullish and not is_bleeding
            if is_bleeding: market_status_msg = f"🔴 CRITICAL: NIFTY BLEEDING ({intraday_pct:.2f}%). ALL BUYING HALTED."
            elif not is_macro_bullish: market_status_msg = f"🔴 MARKET MOOD: BEARISH (Below 20 SMA). Buying Paused."
            else: market_status_msg = f"🟢 MARKET MOOD: BULLISH (Up {intraday_pct:.2f}%)"
else:
    if now.time() < datetime.time(9, 15): market_status_msg = "🌙 PRE-MARKET: Waiting for 9:15 AM..."
    else: market_status_msg = "⚠️ NIFTY DATA ERROR (Running Safe Mode)"

c1, c2 = st.columns([3, 1])
with c1:
    st.title("☁️ Elite Quant Terminal")
    if st.session_state.db_connected: st.caption("✅ Cloud Database: Connected")
    else: st.caption("🚫 Cloud Database: DISCONNECTED (Trading Disabled)")
    if "CRITICAL" in market_status_msg: st.error(market_status_msg)
    elif "BULLISH" in market_status_msg: st.success(market_status_msg)
    elif "BEARISH" in market_status_msg: st.warning(market_status_msg)
    elif "PRE-MARKET" in market_status_msg: st.info(market_status_msg)
    elif "Chill" in market_status_msg: st.success(market_status_msg) # 🟢 Renders the weekend message in green!
    else: st.warning(market_status_msg)

with c2:
    status_emoji = "🟢" if is_market_active else "🔴"
    st.metric("Market Time (IST)", f"{now.strftime('%H:%M:%S')}", f"{status_emoji} {'OPEN' if is_market_active else 'CLOSED'}")

indices = {"Nifty 50": "^NSEI", "Sensex": "^BSESN", "Bank Nifty": "^NSEBANK"}
cols = st.columns(len(indices))
for i, (name, ticker) in enumerate(indices.items()):
    try:
        df = yf.Ticker(ticker).history(period="5d")
        if not df.empty:
            curr, prev = df['Close'].iloc[-1], df['Close'].iloc[-2]
            pct = ((curr - prev) / prev) * 100
            color = "green" if pct >= 0 else "red"
            cols[i].markdown(f"<div style='border:1px solid #333; padding:10px; border-radius:5px; text-align:center;'><small>{name}</small><br><b style='font-size:18px;'>{curr:,.0f}</b><br><span style='color:{color}; font-size:14px;'>{pct:+.2f}%</span></div>", unsafe_allow_html=True)
    except: cols[i].write("-")
st.divider()

# --- 6. TABS ---
tab1, tab2, tab3 = st.tabs(["🔍 Market Scanner", "💼 Active Portfolio", "📊 Performance Audit"])

# --- TAB 1: SCANNER ---
with tab1:
    scan_placeholder = st.empty()
    try:
        scan_results = []
        new_trades_added = False
        # 🟢 FIX 3: Failsafe set to 999.0 so bleeding stocks do not accidentally pass the Relative Strength check during an API error
        nifty_perf = 999.0 
        
        if not closes.empty and '^NSEI' in closes.columns:
             nifty_closes = closes['^NSEI'].dropna()
             if not nifty_closes.empty and len(nifty_closes) > 60:
                nifty_perf = nifty_closes.iloc[-1] / nifty_closes.iloc[-60]
                 
        st.markdown("### 🔍 Custom Watchlist Analyzer")
        c_input = st.text_input("Type any NSE Ticker to test the math (e.g., SBIN, RVNL, SUZLON):", "").strip().upper()
        
        if c_input:
            custom_sym = c_input.replace('.NS', '')
            custom_ticker = f"{custom_sym}.NS"
            with st.spinner(f"Running quant engine on {custom_sym}..."):
                try:
                    c_data = yf.download(custom_ticker, period="1y", progress=False, threads=False)
                    # 🟢 FIX 1: Ensuring Open is pulled for Custom Ticker
                    if not c_data.empty and 'Close' in c_data.columns and 'Volume' in c_data.columns and 'Open' in c_data.columns:
                        c_closes = c_data['Close'].squeeze().dropna()
                        c_vols = c_data['Volume'].squeeze().dropna()
                        c_opens = c_data['Open'].squeeze().dropna()
                        
                        if len(c_closes) > 60:
                            c_curr_price = float(c_closes.iloc[-1])
                            c_curr_open = float(c_opens.iloc[-1]) # 🟢 Extracted
                            c_curr_vol = float(c_vols.iloc[-1])
                            c_vol_sma20 = float(c_vols.rolling(20).mean().iloc[-1])
                            c_rsi = float(calculate_rsi(c_closes).iloc[-1])
                            
                            c_status, c_trigger = "⏳ WAIT", 0.0
                            
                            # --- PHASE 1: TECHNICAL MATH (SWING ONLY) ---
                            c_high_5d = c_closes.tail(6).iloc[:-1].max()
                            c_sma200_base = c_closes.rolling(200).mean().iloc[-1] if len(c_closes) >= 200 else c_curr_price
                            c_perf = c_closes.iloc[-1] / c_closes.iloc[-60]
                            c_trigger = c_high_5d
                            
                            if c_curr_price > c_high_5d and c_curr_price > c_sma200_base and c_perf > nifty_perf:
                                c_status = "🎯 CONFIRMED" if is_safe_to_buy else "⛔ MKT WEAK"

                            # --- PHASE 2: WAKING UP THE AI BRAIN ---
                            c_rvol = round(float(c_curr_vol / c_vol_sma20), 2) if c_vol_sma20 > 0 else 1.0
                            c_sma200_val = c_closes.rolling(200).mean().iloc[-1] if len(c_closes) >= 200 else c_curr_price
                            c_dist = round(float(((c_curr_price - c_sma200_val) / c_sma200_val) * 100), 2) if c_sma200_val > 0 else 0.0
                            c_sma20 = c_closes.rolling(20).mean().iloc[-1]
                            c_sma20_dist = round(float(((c_curr_price - c_sma20) / c_sma20) * 100), 2) if c_sma20 > 0 else 0.0
                            
                            c_highs = c_data['High'].squeeze().dropna()
                            c_daily_high = float(c_highs.iloc[-1])
                            
                            # 🟢 FIX 1: True Wick Rejection Math
                            c_candle_top = max(c_curr_price, c_curr_open)
                            c_wick_reject = round(float(((c_daily_high - c_candle_top) / c_daily_high) * 100), 2) if c_daily_high > 0 else 0.0
                            
                            c_trap_score = round((c_rvol * c_wick_reject) / (1 + abs(c_sma20_dist)), 2)
                            c_mom_vel = round(c_rsi * c_rvol, 2)
                            
                            n_trend = round(float(intraday_pct), 2)
                            c_nifty_5d = round(float(nifty_5d_trend), 2) # 🟢 Added for V3
                            try: c_vix = round(float(closes['^INDIAVIX'].dropna().iloc[-1]), 2)
                            except: c_vix = 15.0
                            
                            stock_data_for_ai = {
                                'RVol': c_rvol, 'RSI': c_rsi, 'SMA200_Dist': c_dist,
                                'SMA20_Dist': c_sma20_dist, 'Wick_Reject': c_wick_reject,
                                'Trap_Score': c_trap_score, 'Momentum_Velocity': c_mom_vel
                            }
                            # 🟢 Added Nifty_5D to macro payload
                            macro_data_for_ai = {'VIX': c_vix, 'Nifty_Trend': n_trend, 'Nifty_5D': c_nifty_5d}
                            
                            # Get the AI Verdict from V3 Brain
                            v3_approved, v3_confidence = ask_v3_challenger(v3_model, stock_data_for_ai, macro_data_for_ai)
                            final_approval = v3_approved
                            
                            # --- UI UPDATES BASED ON AI ---
                            if c_status == "🎯 CONFIRMED":
                                if final_approval:
                                    bg_color, border_color = "#d4edda", "#28a745" 
                                else:
                                    bg_color, border_color = "#f8d7da", "#dc3545" 
                            else:
                                bg_color, border_color = "#f8f9fa", "#6c757d" 

                            vol_surge = (c_curr_vol / c_vol_sma20) * 100 if c_vol_sma20 > 0 else 0
                            
                            st.markdown(f"""
                            <div style='border: 2px solid {border_color}; border-radius: 8px; padding: 15px; background-color: {bg_color}; color: #333;'>
                                <h4 style='margin-top:0px; color: #111;'>{custom_sym} System Diagnostics</h4>
                                <b>Phase 1 Technical:</b> {c_status} &nbsp;|&nbsp; <b>LTP:</b> ₹{c_curr_price:.2f} &nbsp;|&nbsp; <b>Target:</b> ₹{c_trigger:.2f}<br>
                                <b>V3 AI Brain:</b> {v3_confidence:.2f}%<br>
                                <hr style='margin: 8px 0; border-top: 1px solid #ccc;'>
                                <small><b>RSI:</b> {c_rsi:.1f} &nbsp;|&nbsp; <b>Vol Surge:</b> {vol_surge:.0f}% &nbsp;|&nbsp; <b>Trap:</b> {c_trap_score} &nbsp;|&nbsp; <b>Reject:</b> {c_wick_reject}%</small>
                            </div>
                            """, unsafe_allow_html=True)
                        else: st.warning(f"Not enough historical data to calculate metrics on {custom_sym}.")
                    else: st.error("Invalid Ticker. Make sure it's an NSE stock.")
                except Exception as e: st.error(f"Error evaluating {custom_sym}: {e}")
        
        st.divider()

        active_symbols_now = []

        for ticker in TICKERS:
            try:
                if ticker not in closes.columns: continue
                series = closes[ticker].dropna()
                vol_series = volumes[ticker].dropna()
                o_series = opens[ticker].dropna() # 🟢 FIX 1: Open Prices for Scanner
                
                if series.empty: continue
                
                curr_price = series.iloc[-1]
                curr_open = o_series.iloc[-1]
                
                if pd.isna(curr_price): continue
                
                curr_vol = vol_series.iloc[-1]
                vol_sma20 = vol_series.rolling(20).mean().iloc[-1]
                
                status, trigger_price = "⏳ WAIT", 0.0
                symbol = ticker.replace(".NS", "")
                raw_technical_trigger = False 
                
                high_5d = series.tail(6).iloc[:-1].max()
                sma200 = series.rolling(200).mean().iloc[-1]
                if len(series) > 60: stock_perf = series.iloc[-1] / series.iloc[-60]
                else: stock_perf = 0
                trigger_price = high_5d
                
                if curr_price > high_5d and curr_price > sma200 and stock_perf > nifty_perf:
                    raw_technical_trigger = True
                    if is_safe_to_buy: status = "🎯 CONFIRMED"
                    else: status = "⛔ MKT WEAK"

                gap_pct = ((curr_price - trigger_price) / trigger_price) * 100 if trigger_price > 0 else 0
                signal_time = "-"
                
                n_trend = round(float(intraday_pct), 2) if 'intraday_pct' in locals() else 0.0
                c_nifty_5d = round(float(nifty_5d_trend), 2)
                
                try: c_vix = round(float(closes['^INDIAVIX'].dropna().iloc[-1]), 2)
                except: c_vix = 15.0
                
                # 🟢 SAFE TIME-NORMALIZED RVOL (Prevents 9:15 AM 375x stale-bar explosions)
                ticker_last_date = series.index[-1].tz_localize(None).strftime("%Y-%m-%d")
                is_live_bar_today = (ticker_last_date == today_str)

                if is_market_active and is_live_bar_today:
                    elapsed_mins = (now.hour * 60 + now.minute) - (9 * 60 + 15)
                    day_fraction = max(30, min(elapsed_mins, 375)) / 375.0
                else:
                    day_fraction = 1.0 # Uses full day volume if market is closed or bar hasn't rolled over

                expected_vol = vol_sma20 * day_fraction
                raw_rvol = float(curr_vol / expected_vol) if expected_vol > 0 else 1.0
                c_rvol = round(min(raw_rvol, 10.0), 2)
                c_rsi = round(float(calculate_rsi(series).iloc[-1]), 2)
                c_sma200 = series.rolling(200).mean().iloc[-1]
                c_dist = round(float(((curr_price - c_sma200) / c_sma200) * 100), 2) if c_sma200 > 0 else 0.0
                c_sma20 = series.rolling(20).mean().iloc[-1]
                c_sma20_dist = round(float(((curr_price - c_sma20) / c_sma20) * 100), 2) if c_sma20 > 0 else 0.0
                daily_high = highs[ticker].dropna().iloc[-1] if not highs[ticker].dropna().empty else curr_price
                
                # 🟢 FIX 1: True Wick Rejection Math
                candle_top = max(curr_price, curr_open)
                c_wick_reject = round(float(((daily_high - candle_top) / daily_high) * 100), 2) if daily_high > 0 else 0.0

                if raw_technical_trigger:
                    active_symbols_now.append(symbol)
                    if is_market_active:
                        if symbol not in st.session_state.signal_history:
                            current_time_str = now.strftime("%H:%M")
                            st.session_state.signal_history[symbol] = current_time_str
                            log_signal_cloud(symbol, current_time_str, status, n_trend, c_vix, c_rvol, c_rsi, c_dist, c_sma20_dist, c_wick_reject, c_nifty_5d, curr_price)
                    
                if symbol in st.session_state.signal_history:
                    signal_time = st.session_state.signal_history[symbol]
                    start_time_obj = datetime.datetime.strptime(signal_time, "%H:%M").time()
                    cutoff_start = datetime.time(10, 0)
                    cutoff_now = datetime.time(15, 0)
                    
                    if now.time() >= cutoff_now and start_time_obj <= cutoff_start:
                        if raw_technical_trigger:
                            if curr_vol > vol_sma20: status = "✅ STRONG BUY" if is_safe_to_buy else "⛔ MKT WEAK"
                            else: status = "⚠️ LOW VOL"
                        else: status = "❌ FAILED SETUP"

                scan_results.append({
                    "Stock": symbol, "Status": status, "Signal Time": signal_time,
                    "Price": round(curr_price, 2), "Entry": round(trigger_price, 2),
                    "Vol vs Avg": f"{(curr_vol/vol_sma20)*100:.0f}%" if vol_sma20 > 0 else "0%",
                    "Gap %": f"{gap_pct:.1f}%"
                })
    
                
                # 🟢 TIME WINDOWS (UPGRADED WITH LIVE-BAR SHIELD & 9:45 AM OPENING FILTER):
                # 1. Shadow logs wait until today's live Nifty candle arrives and 9:45 AM on regular days
                nifty_clean = closes['^NSEI'].dropna() if (not closes.empty and '^NSEI' in closes.columns) else pd.Series(dtype=float)
                has_live_today_data = use_manual_nifty or (
                    not nifty_clean.empty
                    and nifty_clean.index[-1].tz_localize(None).strftime("%Y-%m-%d") == today_str
                )
                is_market_hours = has_live_today_data and (
                    ((now.weekday() < 5) and (datetime.time(9, 45) <= now.time() < datetime.time(15, 30)))
                    or st.session_state.get('special_session', False)
                )
                
                # 2. Live Buying & AI_Veto_Log ONLY trigger from 1:30 PM onwards on confirmed setups
                is_execution_window = ((now.weekday() < 5) and (datetime.time(13, 30) <= now.time() < datetime.time(15, 30))) or st.session_state.get('special_session', False)

                # 🟢 1. GLOBAL AI EVALUATION (Re-evaluates live metrics on every scan)
                final_approval = False
                strategy_tag = "Legacy"
                v3_confidence = 0.0

                if raw_technical_trigger:
                    c_trap_score = round((c_rvol * c_wick_reject) / (1 + abs(c_sma20_dist)), 2)
                    c_mom_vel = round(c_rsi * c_rvol, 2)

                    stock_data_for_ai = {
                        'RVol': c_rvol, 'RSI': c_rsi, 'SMA200_Dist': c_dist,
                        'SMA20_Dist': c_sma20_dist, 'Wick_Reject': c_wick_reject,
                        'Trap_Score': c_trap_score, 'Momentum_Velocity': c_mom_vel
                    }
                    macro_data_for_ai = {'VIX': c_vix, 'Nifty_Trend': n_trend, 'Nifty_5D': c_nifty_5d}

                    v3_approved, v3_confidence = ask_v3_challenger(v3_model, stock_data_for_ai, macro_data_for_ai)

                    final_approval = v3_approved
                    strategy_tag = "V3_Only" if v3_approved else "Vetoed"

                # 🟢 2. DECOUPLED SHADOW LOGGING (Runs 9:45 AM - 3:30 PM on live data, pre-locked against duplicates)
                if is_market_hours and raw_technical_trigger:
                    
                    # Agentic Interceptor
                    if symbol not in st.session_state.shadow_logged_today:
                        st.session_state.shadow_logged_today.append(symbol)
                        try:
                            evaluate_and_log_shadow_trade(
                                ticker=symbol, entry_price=curr_price, traditional_score=v3_confidence, 
                                live_vix=c_vix, nifty_intraday_pct=n_trend, is_market_halted=not is_safe_to_buy,
                                rvol=c_rvol, rsi=c_rsi, sma200_dist=c_dist, sma20_dist=c_sma20_dist,
                                wick_reject=c_wick_reject, nifty_5d=c_nifty_5d, trap_score=c_trap_score,
                                momentum_velocity=c_mom_vel, sheet_id=st.secrets["gcp_service_account"]["sheet_id"] 
                            )
                            time.sleep(2) 
                        except Exception as e:
                            if symbol in st.session_state.shadow_logged_today:
                                st.session_state.shadow_logged_today.remove(symbol)
                            print(f"Shadow error: {e}")

                    # Vision AI Logger
                    if symbol not in st.session_state.vision_logged_today:
                        st.session_state.vision_logged_today.append(symbol)
                        try:
                            ticker_df = pd.DataFrame({'Close': closes[ticker], 'High': highs[ticker]}).dropna().tail(125) 
                            if not ticker_df.empty:
                                evaluate_and_log_vision_trade(symbol, ticker_df)
                                time.sleep(1.5)
                            else:
                                st.session_state.vision_logged_today.remove(symbol)
                        except Exception as e:
                            if symbol in st.session_state.vision_logged_today:
                                st.session_state.vision_logged_today.remove(symbol)
                            print(f"Vision error: {e}")

                # 🟢 3. REAL PORTFOLIO TRADER & VETO LOGGER (Strictly locked until 1:30 PM IST)
                if bot_active and is_execution_window and status in ["🎯 CONFIRMED", "✅ STRONG BUY"]:
                    current_holdings = [x['Symbol'] for x in st.session_state.portfolio]
                    
                    if symbol not in current_holdings and symbol not in st.session_state.blacklist:
                        if final_approval:
                            capital_per_trade = 10000 
                            calculated_qty = 1 if curr_price > capital_per_trade else int(capital_per_trade / curr_price)

                            new_trade = {
                                "Date": now.strftime("%Y-%m-%d"), "EntryTime": now.strftime("%H:%M:%S"),
                                "Symbol": symbol, "Ticker": ticker, 
                                "Qty": calculated_qty, 
                                "BuyPrice": curr_price,
                                "StopPrice": curr_price * (1 - (risk_per_trade/100)), 
                                "Strategy": strategy_tag, 
                                "VIX": c_vix, "Nifty_Trend": n_trend, "RVol": c_rvol,
                                "RSI": c_rsi, "SMA200_Dist": c_dist,
                                "SMA20_Dist": c_sma20_dist, "Wick_Reject": c_wick_reject, "Nifty_5D": c_nifty_5d,
                                "Trap_Score": round((c_rvol * c_wick_reject) / (1 + abs(c_sma20_dist)), 2), 
                                "Momentum_Velocity": round(c_rsi * c_rvol, 2), 
                                "AI_Confidence": v3_confidence,
                                "Max_Profit_%": 0.0, "Max_Drawdown_%": 0.0
                            }
                            st.session_state.portfolio.append(new_trade)
                            new_trades_added = True
                            st.session_state.notifications.append(f"🟢 {now.strftime('%H:%M')} - {strategy_tag}: Bought {calculated_qty}x {symbol}")
                            st.toast(f"🤖 Bot Bought: {calculated_qty} shares of {symbol}")
                        else:
                            if symbol not in st.session_state.vetoed_today:
                                st.session_state.notifications.append(f"🛑 {now.strftime('%H:%M')} - AI VETOED: {symbol}")
                                vetoed_setup = {
                                    "Date": now.strftime("%Y-%m-%d"), "Time": now.strftime("%H:%M:%S"),
                                    "Symbol": symbol, "Price": curr_price, "AI_Confidence": v3_confidence,
                                    "VIX": c_vix, "Nifty_Trend": n_trend, "RVol": c_rvol,
                                    "RSI": c_rsi, "SMA200_Dist": c_dist, "SMA20_Dist": c_sma20_dist, 
                                    "Wick_Reject": c_wick_reject, "Nifty_5D": c_nifty_5d,
                                    "Trap_Score": round((c_rvol * c_wick_reject) / (1 + abs(c_sma20_dist)), 2), 
                                    "Momentum_Velocity": round(c_rsi * c_rvol, 2)
                                }
                                log_ai_veto(vetoed_setup)
                                st.session_state.vetoed_today.append(symbol)
            except: continue

        if scan_results:
            df_scan = pd.DataFrame(scan_results)
            sort_map = {"✅ STRONG BUY": 0, "🎯 CONFIRMED": 1, "⚠️ LOW VOL": 2, "⛔ MKT WEAK": 3, "⏳ WAIT": 4}
            df_scan['Sort'] = df_scan['Status'].map(sort_map)
            df_scan = df_scan.sort_values('Sort').drop('Sort', axis=1)
            
            def highlight_status(s):
                if s['Status'] == '✅ STRONG BUY': return ['background-color: #d4edda; color: #155724'] * len(s)
                elif s['Status'] == '⛔ MKT WEAK': return ['background-color: #f8d7da; color: #721c24'] * len(s)
                elif s['Status'] == '⚠️ LOW VOL': return ['background-color: #fff3cd; color: #856404'] * len(s)
                else: return [''] * len(s)
            
            if not show_all: df_scan = df_scan[df_scan['Status'] != '⏳ WAIT']
            scan_placeholder.dataframe(df_scan.style.apply(highlight_status, axis=1), use_container_width=True, hide_index=True)
            
            if bot_active and new_trades_added:
                save_portfolio_cloud(st.session_state.portfolio)
        else: scan_placeholder.info("Scanner Active. No signals found yet.")
    except Exception as e: scan_placeholder.error(f"Scanner Error: {e}")

# --- TAB 2: PORTFOLIO & AUTO-EXIT ---
with tab2:
    if st.session_state.portfolio:
        tickers = [f"{str(p['Ticker']).replace(' ', '').replace('.NS', '')}.NS" for p in st.session_state.portfolio]
        try:
            # Replaced the rate-limited 1-minute interval fetch with a robust 1-day LTP fetch
            live_data = yf.download(tickers, period="1d", threads=False, progress=False)['Close']
        except: 
            live_data = pd.DataFrame()
        
        total_val, total_inv = 0, 0
        portfolio_changed = False
        remaining_stocks = []
        today_pnl = 0.0
        today_count = 0
        winners = 0
        losers = 0
        today_str = now.strftime("%Y-%m-%d") 
        
        for i, trade in enumerate(st.session_state.portfolio):
            api_glitch = False
            clean_ticker = f"{str(trade['Ticker']).replace(' ', '').replace('.NS', '')}.NS"
            try:
                if live_data.empty: raise ValueError("Empty data")
                if isinstance(live_data, pd.DataFrame): price = float(live_data[clean_ticker].dropna().iloc[-1])
                else: price = float(live_data.dropna().iloc[-1])
                if pd.isna(price): raise ValueError("NaN price")
            except Exception as e: 
                price = float(trade['BuyPrice'])
                api_glitch = True
            
            qty = int(trade['Qty'])
            buy = float(trade['BuyPrice'])
            sl = float(trade['StopPrice'])
            
            cur_val = price * qty
            inv_val = buy * qty
            pnl = cur_val - inv_val
            pnl_pct = (pnl / inv_val) * 100

            # 🟢 1. START MFE/MAE INJECTION (FIXED INFINITE RE-RUN BUG)
            current_pnl_pct = round(pnl_pct, 2)
            max_pnl = float(trade.get('Max_Profit_%', 0.0))
            max_dd = float(trade.get('Max_Drawdown_%', 0.0))

            if current_pnl_pct > max_pnl:
                trade['Max_Profit_%'] = current_pnl_pct
                portfolio_changed = True

            if current_pnl_pct < max_dd:
                trade['Max_Drawdown_%'] = current_pnl_pct
                portfolio_changed = True
            # 🟢 END MFE/MAE INJECTION
            
            total_val += cur_val
            total_inv += inv_val
            
            if not api_glitch:
                if pnl > 0: winners += 1
                elif pnl < 0: losers += 1
            
            if str(trade.get('Date')) == today_str:
                today_pnl += pnl
                today_count += 1
            
            msg, new_sl = "", sl
            
            if not api_glitch:
                # The 3-5-3 System: Activates at 5%, Trails by 3%
                if pnl_pct >= 5.0:
                    trail = round(price * 0.97, 2)
                    if trail > new_sl:
                        new_sl = trail
                        msg = "📈 TRAILING"
                
                if price <= new_sl: msg = "❌ STOP HIT"
                new_sl = round(new_sl, 2)
                if new_sl != sl:
                    trade['StopPrice'] = new_sl
                    portfolio_changed = True
            
            action_taken = False
            
            # 🟢 NEW: 8-Day Live Time Decay Check (Calculated before the if-statement)
            try:
                buy_date = datetime.datetime.strptime(str(trade.get('Date', today_str)), "%Y-%m-%d").date()
                days_held = (now.date() - buy_date).days
            except:
                days_held = 0
            time_exit_triggered = days_held >= 8

            is_already_sold = any(
                j.get('Symbol') == trade['Symbol'] and str(j.get('ExitDate')) == now.strftime("%Y-%m-%d") 
                for j in st.session_state.journal
            )

            if is_already_sold:
                portfolio_changed = True
                action_taken = True
                if trade['Symbol'] not in st.session_state.blacklist:
                    st.session_state.blacklist.append(trade['Symbol'])
            
            # 🟢 AUTO-SELL BLOCK: Protected by Market Hours + Time Decay Enforced
            elif auto_sell and is_market_active and not api_glitch and (price <= new_sl or time_exit_triggered):
                exit_reason = "Time Decay" if time_exit_triggered and price > new_sl else "Stop/Trail Hit"
                
                closed_trade = trade.copy()
                closed_trade.update({
                    'ExitPrice': price, 'ExitDate': now.strftime("%Y-%m-%d"), 
                    'ExitTime': now.strftime("%H:%M:%S"), 'PnL': pnl, 
                    'Target_Label': "1 (Winner)" if pnl > 0 else "0 (Loser)", 
                    'Max_Profit_%': trade.get('Max_Profit_%', 0.0),
                    'Max_Drawdown_%': trade.get('Max_Drawdown_%', 0.0)
                })
                if log_trade_journal(closed_trade):
                    st.session_state.notifications.append(f"🛑 {now.strftime('%H:%M')} - AUTO-SOLD ({exit_reason}): {trade['Symbol']} at ₹{price:.2f}")
                    st.session_state.journal.append(closed_trade)
                    st.session_state.blacklist.append(trade['Symbol'])
                    portfolio_changed = True
                    action_taken = True

            if not action_taken:
                c1, c2, c3, c4, c5 = st.columns(5)
                c1.write(f"**{trade['Symbol']}**")
                c2.write(f"Entry: {buy:.2f}")
                if api_glitch: c3.metric("LTP", "API Syncing...", "Holding...")
                else: c3.metric("LTP", f"{price:.2f}", f"{pnl_pct:.2f}%")
                c4.metric("Stop Loss", f"{new_sl:.2f}", help="Auto-Managed")
                
                # 🟢 MANUAL-SELL BLOCK: Quarantined from the AI
                if c5.button(f"✅ CLOSE {msg}", key=f"close_{trade['Symbol']}", disabled=api_glitch):
                    closed_trade = trade.copy()
                    closed_trade.update({
                        'ExitPrice': price, 'ExitDate': now.strftime("%Y-%m-%d"), 
                        'ExitTime': now.strftime("%H:%M:%S"), 'PnL': pnl, 
                        'Target_Label': "MANUAL_WIN" if pnl > 0 else "MANUAL_LOSS", # <--- UNIFIED HERE
                        'Max_Profit_%': trade.get('Max_Profit_%', 0.0),
                        'Max_Drawdown_%': trade.get('Max_Drawdown_%', 0.0)
                    })
                    if log_trade_journal(closed_trade):
                        st.session_state.notifications.append(f"👤 {now.strftime('%H:%M')} - MANUALLY CLOSED: {trade['Symbol']} at ₹{price:.2f}")
                        st.session_state.blacklist.append(trade['Symbol'])
                        st.session_state.journal.append(closed_trade)
                        portfolio_changed = True
                        action_taken = True

            if not action_taken:
                remaining_stocks.append(trade)
        
        if portfolio_changed:
            st.session_state.portfolio = remaining_stocks
            save_portfolio_cloud(st.session_state.portfolio)
            st.rerun()

        st.divider()
        if total_inv > 0:
            st.markdown("### 📊 Live Portfolio Health")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Total Capital Deployed", f"₹{total_inv:,.2f}")
            total_floating_pnl = total_val - total_inv
            total_roi_pct = (total_floating_pnl / total_inv) * 100 if total_inv > 0 else 0.0
            c2.metric("Total Floating PnL", f"₹{total_floating_pnl:,.2f}", f"{total_roi_pct:.2f}% Overall")
            if today_pnl >= 0: c3.metric(f"Today's PnL ({today_count} trades)", f"₹{today_pnl:,.2f}", "📈 Sourced Today")
            else: c3.metric(f"Today's PnL ({today_count} trades)", f"₹{today_pnl:,.2f}", "📉 Sourced Today")
            c4.metric("Live Market Heat", f"{winners} Green / {losers} Red", border=True)
    else: 
        st.info("Portfolio Empty. Go to Scanner to find stocks.")

# --- TAB 3: MASTER QUANT AUDIT & STRATEGY DASHBOARD ---
with tab3:
    st.header("📊 Master Quant Analytics")
    st.markdown("Audit mathematical edge across live portfolios, background shadow logs, and AI vetoes.")

    if st.button("🔄 Force Reload Database"):
        st.cache_resource.clear()
        st.cache_data.clear()
        # 🟢 Force a fresh pull for all databases and save to RAM
        st.session_state.journal = fetch_sheet_data("Journal")
        st.session_state.shadow_log_data = fetch_sheet_data("Agentic_Shadow_Log")
        st.rerun()
    st.divider()

    # Create distinct sub-tabs aligning with your databases and master analytics
    sub_tab1, sub_tab2, sub_tab3, sub_tab4 = st.tabs([
        "🕵️ Agentic Shadow Analyzer (Incubation)", 
        "📓 Journal Analyzer (Live Capital)", 
        "🛡️ AI Veto Tracker (Capital Saved)",
        "🔬 Institutional Edge Scorecard"
    ])

    # ==========================================
    # 1. AGENTIC SHADOW ANALYZER
    # ==========================================
    with sub_tab1:
        st.subheader("🕵️ Agentic Shadow Analyzer")
        st.caption("Evaluating the mathematical edge of T+8 paper trades from the Agentic_Shadow_Log.")
        
        try:
            # 🟢 Check if data is already in RAM. If not, fetch it ONCE.
            if 'shadow_log_data' not in st.session_state:
                st.session_state.shadow_log_data = fetch_sheet_data("Agentic_Shadow_Log")
                
            df_shadow = pd.DataFrame(st.session_state.shadow_log_data)
            
            if not df_shadow.empty and 'T8_Final_Outcome' in df_shadow.columns:
                df_shadow = df_shadow[~df_shadow['T8_Final_Outcome'].astype(str).str.contains("TBD")]
                
                if not df_shadow.empty:
                    # Clean data and outcomes (supports both '1'/'0' and '1 (Winner)'/'0 (Loser)')
                    df_shadow['Outcome_Num'] = pd.to_numeric(
                        df_shadow['T8_Final_Outcome'].astype(str).str.strip().str.extract(r'^([01])')[0],
                        errors='coerce'
                    )
                    df_shadow = df_shadow.dropna(subset=['Outcome_Num'])
                    
                    # Ensure Confidence is a clean numeric series
                    conf_col = df_shadow.get('Traditional_Conf_%', df_shadow.get('Traditional_Score', df_shadow.get('AI_Confidence', pd.Series(0, index=df_shadow.index))))
                    df_shadow['AI_Confidence'] = pd.to_numeric(
                        conf_col.astype(str).str.replace('%', '', regex=False).str.strip(),
                        errors='coerce'
                    ).fillna(0)
                    ticker_col = 'Ticker' if 'Ticker' in df_shadow.columns else 'Symbol'
                    df_shadow['Clean_Symbol'] = df_shadow[ticker_col].astype(str).str.replace('.NS', '', regex=False)

                    # Strictly isolate Nifty 50 setups (ignores any legacy Nifty 500 rows in the sheet)
                    df_target = df_shadow[df_shadow['Clean_Symbol'].isin(NIFTY_50)].copy()
                    display_title = "Nifty 50 (Large Cap)"
                    
                    if not df_target.empty:
                        wins = df_target[df_target['Outcome_Num'] == 1]
                        losses = df_target[df_target['Outcome_Num'] == 0]
                        total_shadow = len(df_target)
                        shadow_win_rate = (len(wins) / total_shadow * 100) if total_shadow > 0 else 0
                        
                        gross_profit_est = len(wins) * 5.0
                        gross_loss_est = len(losses) * 3.0
                        shadow_pf = (gross_profit_est / gross_loss_est) if gross_loss_est > 0 else float('inf')

                        st.markdown(f"### {display_title} Performance Overview")
                        c_sa1, c_sa2, c_sa3 = st.columns(3)
                        c_sa1.metric("Closed Shadow Trades", f"{total_shadow}")
                        c_sa2.metric("Win Rate", f"{shadow_win_rate:.1f}%", f"{len(wins)}W - {len(losses)}L")
                        pf_display = f"{shadow_pf:.2f}" if shadow_pf != float('inf') else "∞"
                        c_sa3.metric("Est. Profit Factor", pf_display, "Target: > 1.30")

                        st.markdown("**AI Confidence vs. Win Rate Breakdown**")
                        bins = [0, 50, 55, 60, 65, 70, 100]
                        labels = ['< 50%', '50% - 55%', '55% - 60%', '60% - 65%', '65% - 70%', '70%+']
                        df_target['Confidence_Tier'] = pd.cut(df_target['AI_Confidence'], bins=bins, labels=labels, include_lowest=True)
                        
                        tier_rows = []
                        for label in labels:
                            group = df_target[df_target['Confidence_Tier'] == label]
                            group_total = len(group)
                            if group_total > 0:
                                group_wins = len(group[group['Outcome_Num'] == 1])
                                group_wr = (group_wins / group_total * 100)
                                tier_rows.append({
                                    'Confidence Tier': label,
                                    'Total Setups': group_total,
                                    'Win Rate': f"{group_wr:.1f}%"
                                })
                        
                        if tier_rows:
                            st.dataframe(pd.DataFrame(tier_rows), use_container_width=True, hide_index=True)
                        else:
                            st.caption("No data available in confidence tiers yet.")
                    else:
                        st.info("No completed T+8 trades found for Nifty 50.")
                else:
                    st.info("Shadow log has no completed trades yet. All are pending.")
            else:
                st.info("Shadow log is empty or missing 'T8_Final_Outcome' column.")
        except Exception as e:
            st.error(f"Could not load Shadow Log Audit: {e}")

    # ==========================================
    # 2. JOURNAL ANALYZER (Live Capital)
    # ==========================================
    with sub_tab2:
        st.subheader("📓 Journal Analyzer (Live Capital)")
        st.caption("Evaluating deployed capital, Brain head-to-head metrics, and Risk efficiency.")
        
        df_j = pd.DataFrame(st.session_state.journal) if st.session_state.journal else pd.DataFrame()
        
        if not df_j.empty and 'PnL' in df_j.columns:
            # Clean Live Metrics
            df_j['PnL'] = df_j['PnL'].astype(str).str.replace(r'[₹,a-zA-Z\s]', '', regex=True)
            df_j['PnL'] = pd.to_numeric(df_j['PnL'], errors='coerce').fillna(0)
            df_j['AI_Confidence'] = pd.to_numeric(df_j.get('AI_Confidence', 70.0), errors='coerce').fillna(70.0)
            df_j['Strategy'] = df_j.get('Strategy', 'Legacy')
            
            # --- HEAD TO HEAD: V2 vs V3 ---
            st.markdown("### Brain Head-to-Head Scorecard")
            strat_rows = []
            for strat in df_j['Strategy'].unique():
                s_df = df_j[df_j['Strategy'] == strat]
                s_wins = s_df[s_df['PnL'] > 0]
                s_losses = s_df[s_df['PnL'] <= 0]
                s_total = len(s_df)
                s_wr = (len(s_wins) / s_total * 100) if s_total > 0 else 0
                s_gross_prof = s_wins['PnL'].sum()
                s_gross_loss = abs(s_losses['PnL'].sum())
                s_pf = (s_gross_prof / s_gross_loss) if s_gross_loss > 0 else float('inf')
                
                strat_rows.append({
                    'AI Strategy Tag': strat,
                    'Total Trades': s_total,
                    'Win Rate': f"{s_wr:.1f}%",
                    'Net PnL': f"₹{s_df['PnL'].sum():.2f}",
                    'Profit Factor': f"{s_pf:.2f}" if s_pf != float('inf') else "∞"
                })
            st.dataframe(pd.DataFrame(strat_rows), use_container_width=True, hide_index=True)
            st.divider()

            c1, c2 = st.columns(2)
            
            # --- THRESHOLD OPTIMIZER ---
            with c1:
                st.markdown("### 🎛️ Live Threshold Optimizer")
                sim_threshold = st.slider("Min. AI Confidence Threshold (%)", min_value=50.0, max_value=99.0, value=65.0, step=1.0)
                
                sim_trades = df_j[df_j['AI_Confidence'] >= sim_threshold]
                vetoed_by_sim = df_j[df_j['AI_Confidence'] < sim_threshold]
                
                sim_pnl = sim_trades['PnL'].sum()
                sim_total = len(sim_trades)
                sim_wins = len(sim_trades[sim_trades['PnL'] > 0])
                sim_rate = (sim_wins / sim_total * 100) if sim_total > 0 else 0.0
                
                s_c1, s_c2 = st.columns(2)
                s_c1.metric("Simulated Net PnL", f"₹{sim_pnl:,.2f}")
                s_c2.metric("Simulated Win Rate", f"{sim_rate:.1f}%")
                
                saved_losses = len(vetoed_by_sim[vetoed_by_sim['PnL'] < 0])
                missed_wins = len(vetoed_by_sim[vetoed_by_sim['PnL'] > 0])
                if sim_threshold > 50.0:
                    st.caption(f"Strict threshold avoided **{saved_losses} losses** but missed **{missed_wins} wins**.")

            # --- MFE TRAILING STOP AUDIT ---
            with c2:
                st.markdown("### 📈 Trailing Stop Audit (MFE)")
                if 'Max_Profit_%' in df_j.columns:
                    df_j['Max_Profit_%'] = pd.to_numeric(df_j['Max_Profit_%'], errors='coerce').fillna(0)
                    wins_live = df_j[df_j['PnL'] > 0]
                    losses_live = df_j[df_j['PnL'] <= 0]
                    
                    avg_mfe_wins = wins_live['Max_Profit_%'].mean() if not wins_live.empty else 0
                    avg_mfe_losses = losses_live['Max_Profit_%'].mean() if not losses_live.empty else 0
                    
                    st.metric("Avg Peak Profit on Losing Trades", f"+{avg_mfe_losses:.2f}%")
                    st.caption("If this is > 3%, your trailing stop is activating too late.")
                    st.metric("Avg Peak Profit on Winning Trades", f"+{avg_mfe_wins:.2f}%")
                else:
                    st.caption("MFE tracking active. Awaiting new closed trades.")
            
            st.divider()
            run_advanced_audit(df_j)
        else:
            st.info("Journal is empty. No live trades completed yet.")

    # ==========================================
    # 3. AI VETO TRACKER
    # ==========================================
    with sub_tab3:
        st.subheader("🛡️ AI Veto Tracker (AI_Veto_Log)")
        st.markdown("Monitors setups that looked good technically but were rejected by the AI gatekeepers, proving how much capital the models saved you.")
        
        # Load the existing Ghost Dashboard logic which connects to AI_Veto_Log
        try:
            render_ghost_portfolio()
        except Exception as e:
            st.error(f"Error loading AI Veto Tracker: {e}")

    # ==========================================
    # 4. INSTITUTIONAL EDGE SCORECARD
    # ==========================================
    with sub_tab4:
        st.subheader("🔬 Institutional Edge Scorecard")
        st.markdown("Automated quantitative audit to prove mathematical edge, AI calibration, and execution efficiency.")
        
        # Load datasets from RAM
        df_j_score = pd.DataFrame(st.session_state.journal) if st.session_state.journal else pd.DataFrame()
        
        # 🟢 Purge manual/legacy trades. Only evaluate setups with actual AI Confidence scores.
        if not df_j_score.empty and 'AI_Confidence' in df_j_score.columns:
            df_j_score['AI_Confidence'] = pd.to_numeric(df_j_score['AI_Confidence'], errors='coerce').fillna(0)
            df_j_score = df_j_score[df_j_score['AI_Confidence'] > 0]
            
            # 🟢 NEW: Strategy Isolation Filter
            st.markdown("**Filter by AI Brain**")
            strategy_filter = st.radio(
                "Isolate Model Performance:", 
                ["All Trades (Including Legacy)", "V3 Approved Only"],
                horizontal=True,
                label_visibility="collapsed"
            )
            st.divider()
            
            # Apply the mathematical filter
            if "V3" in strategy_filter:
                df_j_score = df_j_score[df_j_score['Strategy'].astype(str).str.contains('V3', na=False)]

        shadow_mem = st.session_state.get('shadow_log_data', [])
        df_s_score = pd.DataFrame(shadow_mem) if shadow_mem else pd.DataFrame()

        c1, c2 = st.columns(2)
        
        # --- 1. EXPECTANCY ENGINE ---
        with c1:
            st.markdown("### Step 1: Mathematical Expectancy ($E$)")
            st.latex(r"E = (W \times R) - (1 - W)")
            
            # Prefer Live Journal Data, fallback to Shadow Log
            eval_df = df_j_score if not df_j_score.empty and 'PnL' in df_j_score.columns else df_s_score
            is_live = not df_j_score.empty and 'PnL' in df_j_score.columns

            if not eval_df.empty:
                if is_live:
                    # Live Expectancy Math
                    eval_df['PnL'] = pd.to_numeric(eval_df['PnL'].astype(str).str.replace(r'[₹,a-zA-Z\s]', '', regex=True), errors='coerce').fillna(0)
                    wins = eval_df[eval_df['PnL'] > 0]
                    losses = eval_df[eval_df['PnL'] <= 0]
                    
                    W = len(wins) / len(eval_df) if len(eval_df) > 0 else 0
                    avg_win = wins['PnL'].mean() if not wins.empty else 0
                    avg_loss = abs(losses['PnL'].mean()) if not losses.empty else 0
                    R = (avg_win / avg_loss) if avg_loss > 0 else 0
                else:
                    # Shadow Expectancy Math (using fixed 5% and 3%)
                    if 'T8_Final_Outcome' in eval_df.columns:
                        eval_df = eval_df[~eval_df['T8_Final_Outcome'].astype(str).str.contains("TBD")]
                        eval_df['Outcome_Num'] = pd.to_numeric(
                            eval_df['T8_Final_Outcome'].astype(str).str.strip().str.extract(r'^([01])')[0],
                            errors='coerce'
                        )
                        eval_df = eval_df.dropna(subset=['Outcome_Num'])
                        
                        wins = eval_df[eval_df['Outcome_Num'] == 1]
                        W = len(wins) / len(eval_df) if len(eval_df) > 0 else 0
                        R = 5.0 / 3.0 # Hardcoded shadow targets
            
                E = (W * R) - (1 - W) if len(eval_df) > 0 else 0

                s_c1, s_c2, s_c3 = st.columns(3)
                s_c1.metric("Win Rate ($W$)", f"{W*100:.1f}%")
                s_c2.metric("Payoff Ratio ($R$)", f"{R:.2f}")
                s_c3.metric("Expectancy ($E$)", f"{E:.2f}", "Edge Confirmed" if E > 0.20 else "No Edge", delta_color="normal")
                
                source_txt = "Live Capital (Journal)" if is_live else "Paper (Shadow Log)"
                st.caption(f"Based on {len(eval_df)} completed trades from **{source_txt}**.")
            else:
                st.info("Insufficient data to calculate mathematical expectancy.")

        # --- 2. THE REVERSAL TRAP (MFE) ---
        with c2:
            st.markdown("### Step 4: The Reversal Trap Audit")
            if not df_j_score.empty and 'Max_Profit_%' in df_j_score.columns and 'PnL' in df_j_score.columns:
                df_j_score['PnL'] = pd.to_numeric(df_j_score['PnL'].astype(str).str.replace(r'[₹,a-zA-Z\s]', '', regex=True), errors='coerce').fillna(0)
                df_j_score['Max_Profit_%'] = pd.to_numeric(df_j_score['Max_Profit_%'], errors='coerce').fillna(0)
                
                real_losses = df_j_score[df_j_score['PnL'] <= 0]
                if not real_losses.empty:
                    trap_trades = real_losses[real_losses['Max_Profit_%'] >= 3.0]
                    trap_pct = (len(trap_trades) / len(real_losses)) * 100
                    avg_trap_peak = trap_trades['Max_Profit_%'].mean() if not trap_trades.empty else 0
                    
                    st.metric("Losing Trades that peaked > +3.0%", f"{trap_pct:.1f}%", f"{len(trap_trades)} out of {len(real_losses)} losses", delta_color="inverse")
                    if trap_pct > 30.0:
                        st.error(f"⚠️ **Reversal Trap Detected:** {trap_pct:.1f}% of your losses were actually up an average of +{avg_trap_peak:.2f}% before stopping out. You must tighten your trailing stop trigger to +3.5%.")
                    else:
                        st.success("✅ **Efficient Exits:** Your losing trades rarely hit deep profit before reversing.")
                else:
                    st.caption("No losing trades to audit yet.")
            else:
                st.caption("Waiting for Journal data to calculate MFE Reversal Traps.")

        st.divider()

        # --- 3. AI CALIBRATION & MONOTONICITY ---
        st.markdown("### Step 2 & 3: AI Monotonicity & Veto Counterfactual")
        if not df_s_score.empty and 'T8_Final_Outcome' in df_s_score.columns:
            # Re-clean for the chart
            df_s_score = df_s_score[~df_s_score['T8_Final_Outcome'].astype(str).str.contains("TBD")]
            df_s_score['Outcome_Num'] = pd.to_numeric(
                df_s_score['T8_Final_Outcome'].astype(str).str.strip().str.extract(r'^([01])')[0],
                errors='coerce'
            )
            df_s_score = df_s_score.dropna(subset=['Outcome_Num'])
            conf_col = df_s_score.get('Traditional_Conf_%', df_s_score.get('Traditional_Score', df_s_score.get('AI_Confidence', pd.Series(0, index=df_s_score.index))))
            df_s_score['AI_Confidence'] = pd.to_numeric(
                conf_col.astype(str).str.replace('%', '', regex=False).str.strip(),
                errors='coerce'
            ).fillna(0)

            bins = [0, 50, 55, 60, 65, 70, 100]
            labels = ['Veto Zone (<50%)', '50-55%', '55-60%', '60-65%', '65-70%', 'High Conviction (70%+)']
            df_s_score['Calibration_Tier'] = pd.cut(df_s_score['AI_Confidence'], bins=bins, labels=labels, include_lowest=True)
            
            calib_data = []
            for label in labels:
                group = df_s_score[df_s_score['Calibration_Tier'] == label]
                if len(group) > 0:
                    wr = (len(group[group['Outcome_Num'] == 1]) / len(group)) * 100
                    calib_data.append({"Confidence Tier": label, "Win Rate (%)": wr, "Sample Size": len(group)})
            
            if calib_data:
                chart_df = pd.DataFrame(calib_data).set_index("Confidence Tier")
                st.bar_chart(chart_df["Win Rate (%)"], color="#28a745")
                st.caption("If this chart slopes steadily upward from left to right, your XGBoost logic is perfectly calibrated. The 'Veto Zone' bar answers your **Step 3 Veto Counterfactual**: If it is high, your AI is too strict. If it is low, the AI is saving you money.")
            else:
                st.caption("Insufficient shadow data for calibration charting.")
