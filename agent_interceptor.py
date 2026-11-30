import json
import datetime
import gspread
import streamlit as st
import yfinance as yf
import pytz
import pandas as pd
from oauth2client.service_account import ServiceAccountCredentials

def load_agent_rules(filepath="agent_rules.json"):
    with open(filepath, "r") as file:
        return json.load(file)

@st.cache_resource(ttl=3000)
def connect_to_shadow_log(sheet_id):
    scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
    credentials_dict = dict(st.secrets["gcp_service_account"])
    creds = ServiceAccountCredentials.from_json_keyfile_dict(credentials_dict, scope)
    client = gspread.authorize(creds)
    return client.open_by_key(sheet_id).worksheet("Agentic_Shadow_Log")

def fetch_todays_shadow_log(sheet_id):
    """Reads the Google Sheet to restore the engine's memory of what it already logged today."""
    try:
        worksheet = connect_to_shadow_log(sheet_id)
        data = worksheet.get_all_records()
        ist = pytz.timezone('Asia/Kolkata')
        today_str = datetime.datetime.now(ist).strftime("%Y-%m-%d")
        
        return [row['Ticker'] for row in data if str(row.get('Date_Time', '')).startswith(today_str)]
    except Exception as e:
        print(f"[AGENT MEMORY ERROR] Failed to fetch memory: {e}")
        return []

def evaluate_and_log_shadow_trade(ticker, entry_price, traditional_score, live_vix, nifty_intraday_pct, is_market_halted, rvol, rsi, sma200_dist, sma20_dist, wick_reject, nifty_5d, trap_score, momentum_velocity, sheet_id):
    ist = pytz.timezone('Asia/Kolkata')
    
    rules = load_agent_rules()
    macro = rules["macro_boundaries"]
    logic = rules["override_logic"]
    
    agent_decision, agent_thesis, is_phantom = "APPROVE", "Baseline: Math and Macro aligned.", False

    if is_market_halted or nifty_intraday_pct <= macro["nifty_bleed_threshold_percent"]:
        is_phantom = True
        halt_reason = "intraday bleed" if nifty_intraday_pct <= macro["nifty_bleed_threshold_percent"] else "Nifty below 20-SMA"
        if macro["phantom_trade_exploration_enabled"]:
            if traditional_score >= logic["min_traditional_score_for_phantom_buy"]:
                agent_decision, agent_thesis = "APPROVE", f"Phantom Trade: High conviction setup ({traditional_score}%) despite {halt_reason}."
            else:
                agent_decision, agent_thesis = "REJECT", f"Phantom Reject: Score ({traditional_score}%) < {logic['min_traditional_score_for_phantom_buy']}% required during {halt_reason}."
        else:
            agent_decision, agent_thesis = "REJECT", f"System Halted ({halt_reason}): Phantom exploration disabled."
    else:
        if logic["reject_if_vix_above_max"] and live_vix > macro["max_allowable_vix"]:
            agent_decision, agent_thesis = "REJECT", f"Macro Override: Live VIX ({live_vix}) exceeds allowable limit ({macro['max_allowable_vix']})."
        else:
            if traditional_score >= 60.0: 
                agent_decision, agent_thesis = "APPROVE", "Approved: Traditional math strong and macro environment stable."
            else:
                agent_decision, agent_thesis = "REJECT", "Rejected: Weak mathematical setup."

    now_ist = datetime.datetime.now(ist)
    today_prefix = now_ist.strftime("%Y-%m-%d")
    timestamp = now_ist.strftime("%Y-%m-%d %H:%M:%S")
    row_data = [
        timestamp, ticker, traditional_score, live_vix, nifty_intraday_pct, 
        rvol, rsi, sma200_dist, sma20_dist, wick_reject, nifty_5d, trap_score, momentum_velocity,
        str(is_phantom), agent_decision, agent_thesis, entry_price, "⏳ TBD"
    ]

    try:
        worksheet = connect_to_shadow_log(sheet_id)
        all_values = worksheet.get_all_values()
        recent_rows = all_values[-50:] if len(all_values) > 50 else all_values
        for r in recent_rows:
            if len(r) > 1 and str(r[0]).startswith(today_prefix) and str(r[1]).strip() == str(ticker).strip():
                print(f"[AGENTIC SKIP] {ticker} already logged today.")
                return agent_decision, agent_thesis

        worksheet.append_row(row_data, value_input_option='USER_ENTERED')
        print(f"[AGENTIC LOG] Recorded {ticker} -> {agent_decision}")
    except Exception as e:
        print(f"[AGENT ERROR] Failed to log: {e}")

    return agent_decision, agent_thesis

def auto_grade_shadow_log(sheet_id):
    """
    Autonomously scans Agentic_Shadow_Log, pulls bulk market history, 
    and stamps 1 (Winner) or 0 (Loser) based on strict 3-5-3 rules inside a T+8 window.
    """
    try:
        base_worksheet = connect_to_shadow_log(sheet_id)
        spreadsheet = base_worksheet.spreadsheet
        tabs_to_grade = ["Agentic_Shadow_Log"]
        
        for tab_name in tabs_to_grade:
            try:
                worksheet = spreadsheet.worksheet(tab_name)
            except gspread.exceptions.WorksheetNotFound:
                print(f"[GRADER ERROR] Missing tab in Google Sheets: '{tab_name}'")
                continue 
                
            data = worksheet.get_all_records()
            raw_headers = worksheet.row_values(1)
            
            headers = [str(h).strip() for h in raw_headers]
            
            price_col = "Entry_Price" if "Entry_Price" in headers else "Current_Price" if "Current_Price" in headers else None
            
            if "T8_Final_Outcome" not in headers or not price_col: 
                print(f"[GRADER ERROR] {tab_name}: Missing 'T8_Final_Outcome' or Price column.")
                continue
                
            outcome_col_index = headers.index("T8_Final_Outcome") + 1
            
            ist = pytz.timezone('Asia/Kolkata')
            today = datetime.datetime.now(ist).date()
            updates = []
            
            pending_rows = []
            unique_tickers = set()
            skipped_dates = 0 
            
            for index, row in enumerate(data):
                clean_row = {str(k).strip(): v for k, v in row.items()}
                current_outcome = str(clean_row.get('T8_Final_Outcome', '')).strip()
                
                if "TBD" in current_outcome or current_outcome == "":
                    raw_price = str(clean_row.get(price_col, '0')).replace(',', '').replace('₹', '').strip()
                    try:
                        entry_price = float(raw_price)
                    except ValueError:
                        continue 
                        
                    if entry_price == 0: continue
                    
                    ticker = str(clean_row.get('Ticker', '')).strip()
                    if not ticker: continue
                    
                    yf_ticker = f"{ticker}.NS" if not ticker.endswith(".NS") else ticker
                    unique_tickers.add(yf_ticker)
                    pending_rows.append((index, clean_row, yf_ticker, entry_price))
                    
            if not pending_rows: 
                print(f"[GRADER] {tab_name}: No pending trades found.")
                continue 
            
            print(f"[GRADER] {tab_name}: Analyzing {len(pending_rows)} pending trades...")
            
            live_data = yf.download(list(unique_tickers), period="3mo", threads=True, progress=False)
            
            if live_data.empty: continue

            for index, clean_row, yf_ticker, entry_price in pending_rows:
                raw_date = str(clean_row.get('Date_Time', clean_row.get('Date', ''))).split(" ")[0].strip()
                entry_date = None
                
                for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
                    try:
                        entry_date = datetime.datetime.strptime(raw_date, fmt).date()
                        break 
                    except ValueError:
                        pass
                
                if not entry_date:
                    skipped_dates += 1
                    continue 
                    
                days_passed = (today - entry_date).days
                
                try:
                    # MULTI-INDEX & SINGLE-INDEX SAFE EXTRACTION
                    if isinstance(live_data.columns, pd.MultiIndex):
                        if yf_ticker in live_data['Close'].columns:
                            high_series = live_data['High'][yf_ticker]
                            low_series = live_data['Low'][yf_ticker]
                            close_series = live_data['Close'][yf_ticker]
                        else:
                            continue
                    else:
                        high_series = live_data['High']
                        low_series = live_data['Low']
                        close_series = live_data['Close']

                    stock_df = pd.DataFrame({
                        'High': high_series,
                        'Low': low_series,
                        'Close': close_series
                    }).dropna()
                except Exception:
                    continue
                    
                if stock_df.empty: continue
                
                expiration_date = entry_date + datetime.timedelta(days=8)
                stock_dates = pd.to_datetime(stock_df.index).date 
                
                t8_window = stock_df[(stock_dates > entry_date) & (stock_dates <= expiration_date)]
                
                if t8_window.empty: continue
                
                # 3-5-3 Chronological Evaluation Loop
                last_close = float(t8_window['Close'].iloc[-1])
                highest_seen = entry_price
                trade_active = True
                trailing_active = False
                outcome = "⏳ TBD"
                
                for _, day_row in t8_window.iterrows():
                    if not trade_active: break
                    
                    day_high = float(day_row['High'])
                    day_low = float(day_row['Low'])
                    day_close = float(day_row['Close'])
                    
                    live_low_pct = ((day_low - entry_price) / entry_price) * 100
                    
                    # 1. Hard Stop BEFORE Trailing Activation
                    if not trailing_active and live_low_pct <= -3.0:
                        outcome = "0 (Loser)"
                        trade_active = False
                        break
                    
                    # 2. Check Trailing Stop (if already active)
                    if trailing_active:
                        if day_high > highest_seen:
                            highest_seen = day_high
                        trailing_sl = highest_seen * 0.97
                        if day_low <= trailing_sl:
                            outcome = "1 (Winner)"
                            trade_active = False
                            break
                    else:
                        # 3. Check for Trailing Activation (+5%)
                        if day_high > highest_seen:
                            highest_seen = day_high
                        peak_pct = ((highest_seen - entry_price) / entry_price) * 100
                        if peak_pct >= 5.0:
                            trailing_active = True
                            trailing_sl = highest_seen * 0.97
                            if day_close <= trailing_sl:
                                outcome = "1 (Winner)"
                                trade_active = False
                                break

                # 4. Time Decay (Wait until Day 8 session completes)
                if trade_active and days_passed > 8:
                    if trailing_active or last_close > entry_price:
                        outcome = "1 (Winner)"
                    else:
                        outcome = "0 (Loser)"
                        
                if outcome != "⏳ TBD":
                    row_number = index + 2 
                    updates.append({'range': gspread.utils.rowcol_to_a1(row_number, outcome_col_index), 'values': [[outcome]]})
                    
            if updates:
                worksheet.batch_update(updates)
                print(f"[GRADER] {tab_name} COMPLETE: Graded {len(updates)} trades!")
            elif skipped_dates > 0:
                print(f"[GRADER WARNING] {tab_name}: Couldn't read date format for {skipped_dates} rows.")
            else:
                print(f"[GRADER] {tab_name}: No trades hit targets or expired yet.")
                
    except Exception as e:
        print(f"[GRADER CRASH] {str(e)}")
```[cite: 5, 6]
