import streamlit as st
import pandas as pd
import yfinance as yf
import datetime
import pytz

from database import fetch_sheet_data

def render_ghost_portfolio():
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.datetime.now(ist)

    st.markdown("### 👻 The Ghost Portfolio (Forward-Return Tracker)")
    st.caption("Tracks setups vetoed by the RSI <= 65 gatekeeper using exact intraday 3-5-3 simulation.")
    
    with st.expander("⚙️ Ghost Tracker Parameters (T+N Rules)", expanded=False):
        c1, c2, c3 = st.columns(3)
        target_pct = c1.slider("Target Profit (%)", 2.0, 10.0, 5.0, step=0.5)
        stop_pct = c2.slider("Stop Loss (%)", -1.0, -5.0, -3.0, step=0.5)
        max_days = c3.slider("Max Lifespan (T+N Days)", 3, 15, 8)

    # --- 1. LOAD THE VETO DATA ---
    with st.spinner("Loading Vetoes from Cloud..."):
        raw_veto_data = fetch_sheet_data("Rule_Veto_Log")

    if not raw_veto_data:
        st.info("Ghost Portfolio is empty. No vetoes logged yet.")
        return

    df = pd.DataFrame(raw_veto_data)
    
    df['Date'] = pd.to_datetime(df['Date'], errors='coerce')
    df['Price'] = pd.to_numeric(df['Price'], errors='coerce')
    df_active = df.dropna(subset=['Date', 'Price']).copy()

    if df_active.empty:
        st.info("No valid veto records with Date and Price found.")
        return

    # --- 2. FETCH LIVE MARKET DATA (High, Low, Close for accurate 3-5-3 simulation) ---
    unique_tickers = [f"{str(sym).replace('.NS', '').strip()}.NS" for sym in df_active['Symbol'].dropna().unique()]
    
    with st.spinner(f"Syncing live market data for {len(unique_tickers)} vetoed stocks..."):
        try:
            live_data = yf.download(unique_tickers, period="1y", progress=False)
        except Exception as e:
            st.error(f"Market Data Error: {e}")
            live_data = pd.DataFrame()

    # --- 3. THE 3-5-3 SIMULATION ENGINE ---
    results = []
    missed_winners = 0
    dodged_bullets = 0
    in_progress = 0
    
    trail_activation_pct = target_pct  
    
    for index, row in df_active.iterrows():
        sym = str(row['Symbol']).replace('.NS', '').strip()
        ticker = f"{sym}.NS"
        entry_price = float(row['Price'])
        veto_date = row['Date'].strftime("%Y-%m-%d")
        
        if not live_data.empty:
            if isinstance(live_data.columns, pd.MultiIndex):
                if ticker in live_data['Close'].columns:
                    stock_df = pd.DataFrame({
                        'High': live_data['High'][ticker],
                        'Low': live_data['Low'][ticker],
                        'Close': live_data['Close'][ticker]
                    }).dropna()
                else:
                    stock_df = pd.DataFrame()
            else:
                stock_df = live_data[['High', 'Low', 'Close']].dropna()
            
            if not stock_df.empty:
                expiration_date = row['Date'] + datetime.timedelta(days=max_days)
                idx_naive = stock_df.index.tz_localize(None)
                post_veto_data = stock_df[
                    (idx_naive.normalize() > row['Date'].normalize()) &
                    (idx_naive <= expiration_date)
                ]
                
                if not post_veto_data.empty:
                    current_price = float(post_veto_data['Close'].iloc[-1])
                    highest_seen = entry_price
                    trade_active = True
                    trailing_active = False
                    final_exit_price = current_price
                    status = "In Progress"
                    truth_label = "⏳ TBD"
                    current_active_sl = entry_price * (1 - (abs(stop_pct)/100))

                    for _, day_row in post_veto_data.iterrows():
                        if not trade_active: break
                        
                        day_high = float(day_row['High'])
                        day_low = float(day_row['Low'])
                        day_close = float(day_row['Close'])
                        live_low_pct = ((day_low - entry_price) / entry_price) * 100

                        # Condition 1: Hard Stop Loss Hit BEFORE trailing activates
                        if not trailing_active and live_low_pct <= stop_pct:
                            final_exit_price = current_active_sl
                            trade_active = False
                            status = "🛡️ Dodged Bullet (Stop Hit)"
                            truth_label = "0 (Loser)"
                            dodged_bullets += 1
                            break

                        # Condition 2: Trailing Stop Logic (Already Active)
                        if trailing_active:
                            if day_high > highest_seen:
                                highest_seen = day_high
                            current_active_sl = highest_seen * (1 - (abs(stop_pct)/100))
                            if day_low <= current_active_sl:
                                final_exit_price = current_active_sl
                                trade_active = False
                                status = "🚨 Missed Winner (Trailed Out)"
                                truth_label = "1 (Winner)"
                                missed_winners += 1
                                break
                        else:
                            # Condition 3: Check for Trailing Activation (+5%)
                            if day_high > highest_seen:
                                highest_seen = day_high
                            peak_pct = ((highest_seen - entry_price) / entry_price) * 100
                            if peak_pct >= trail_activation_pct:
                                trailing_active = True
                                current_active_sl = highest_seen * (1 - (abs(stop_pct)/100))
                                if day_close <= current_active_sl:
                                    final_exit_price = current_active_sl
                                    trade_active = False
                                    status = "🚨 Missed Winner (Trailed Out)"
                                    truth_label = "1 (Winner)"
                                    missed_winners += 1
                                    break

                    # Condition 4: Expiration Logic (Time Decay after Day 8 closes)
                    if trade_active:
                        if now.date() > expiration_date.date():
                            final_exit_price = current_price
                            if trailing_active or final_exit_price > entry_price:
                                status = "🚨 Missed Winner (Time Exit)"
                                truth_label = "1 (Winner)"
                                missed_winners += 1
                            else:
                                status = "🛡️ Dodged Bullet (Time Decay)"
                                truth_label = "0 (Loser)"
                                dodged_bullets += 1
                        else:
                            in_progress += 1

                    simulated_pnl = ((final_exit_price - entry_price) / entry_price) * 100
                    max_gain = ((highest_seen - entry_price) / entry_price) * 100
                    
                    results.append({
                        "Date Vetoed": veto_date,
                        "Symbol": sym,
                        "Veto Price": round(entry_price, 2),
                        "Simulated Exit": round(final_exit_price, 2),
                        "Current SL Price": round(current_active_sl, 2),
                        "Ghost PnL (%)": round(simulated_pnl, 2),
                        "Peak Reached (%)": round(max_gain, 2),
                        "Status": status,
                        "Freshness_Score": row.get('Freshness_Score', 0),
                        "Target_Label": truth_label
                    })
                else:
                    results.append({
                        "Date Vetoed": veto_date,
                        "Symbol": sym,
                        "Veto Price": round(entry_price, 2),
                        "Simulated Exit": round(entry_price, 2),
                        "Current SL Price": round(entry_price * (1 - (abs(stop_pct)/100)), 2),
                        "Ghost PnL (%)": 0.0,
                        "Peak Reached (%)": 0.0,
                        "Status": "📡 Syncing Market Data...",
                        "Freshness_Score": row.get('Freshness_Score', 0),
                        "Target_Label": "⏳ TBD"
                    })

    df_results = pd.DataFrame(results)
    
    # --- 4. RENDER UI DASHBOARD ---
    st.divider()
    c1, c2, c3 = st.columns(3)
    c1.metric("🚨 Missed Winners (Rule was wrong)", missed_winners)
    c2.metric("🛡️ Dodged Bullets (Rule was right)", dodged_bullets)
    c3.metric("⏳ Still Chopping", in_progress)
    
    def highlight_status(s):
        if 'Missed Winner' in str(s.get('Status', '')): return ['background-color: #f8d7da; color: #721c24'] * len(s)
        elif 'Dodged Bullet' in str(s.get('Status', '')): return ['background-color: #d4edda; color: #155724'] * len(s)
        else: return [''] * len(s)

    if not df_results.empty:
        st.dataframe(df_results.style.apply(highlight_status, axis=1), use_container_width=True, hide_index=True)

    # --- 5. VETO AUDIT EXPORT ---
    if not df_results.empty:
        completed_trades = df_results[df_results['Target_Label'] != "⏳ TBD"]
        if not completed_trades.empty:
            st.divider()
            st.markdown("### 💾 Veto Audit Export")
            st.caption(f"✅ {len(completed_trades)} finalized veto outcomes available for export. (Cloud Sync managed by Morning Startup)")
            
            csv = completed_trades.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="⬇️ Download Audit CSV",
                data=csv,
                file_name=f"veto_audit_{now.strftime('%Y%m%d')}.csv",
                mime="text/csv",
            )
