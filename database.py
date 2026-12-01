import os
import toml
import streamlit as st
import gspread
import pandas as pd
import datetime
import pytz
from oauth2client.service_account import ServiceAccountCredentials

PORTFOLIO_HEADERS = [
    "Date", "EntryTime", "Symbol", "Ticker", "Qty", "BuyPrice", "StopPrice",
    "Strategy", "VIX", "Nifty_Trend", "RVol", "RSI", "SMA200_Dist",
    "SMA20_Dist", "Wick_Reject", "Nifty_5D", "Trap_Score",
    "Momentum_Velocity", "Freshness_Score", "Max_Profit_%", "Max_Drawdown_%"
]

@st.cache_resource(ttl=3000)
def init_google_sheet():
    try:
        scope = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
        
        # 1. Try standard Streamlit approach first (for live UI app)
        try:
            creds_dict = dict(st.secrets["gcp_service_account"])
            creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
            client = gspread.authorize(creds)
            return client
        except Exception:
            # 2. Fallback for Bare Python Mode (VS Code Terminal / GitHub Actions)
            current_dir = os.path.dirname(os.path.abspath(__file__))
            secrets_path = os.path.join(current_dir, ".streamlit", "secrets.toml")
            
            if os.path.exists(secrets_path):
                with open(secrets_path, "r") as f:
                    secrets = toml.load(f)
                
                if "gcp_service_account" in secrets:
                    creds_dict = dict(secrets["gcp_service_account"])
                    creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
                    client = gspread.authorize(creds)
                    return client
            
            print(f"🔴 Fallback failed: Searched for secrets at: {secrets_path}")
            return None
    except Exception as e:
        print(f"🔴 Critical Sheet Auth Error: {e}")
        return None
        
def fetch_sheet_data(tab_name):
    try:
        client = init_google_sheet()
        if client: 
            st.session_state.db_connected = True 
            return client.open("Swing_Trading_DB").worksheet(tab_name).get_all_records()
    except: 
        st.session_state.db_connected = False 
        return []
    return []

def save_portfolio_cloud(data):
    if not st.session_state.get('db_connected', False): return
    if data is None: return
    try:
        client = init_google_sheet()
        if client:
            sheet = client.open("Swing_Trading_DB").worksheet("Portfolio")
            if len(data) > 0:
                df = pd.DataFrame(data).reindex(columns=PORTFOLIO_HEADERS, fill_value="").fillna("")
                write_data = [PORTFOLIO_HEADERS] + df.values.tolist()
            else:
                write_data = [PORTFOLIO_HEADERS]
            # Write FIRST, then trim extra old rows so a network error never wipes the sheet
            sheet.update(write_data)
            existing_rows = len(sheet.get_all_values())
            if existing_rows > len(write_data):
                sheet.delete_rows(len(write_data) + 1, existing_rows)
    except Exception as e:
        print(f"Cloud Save Error: {e}")

def log_trade_journal(trade):
    if not st.session_state.get('db_connected', False): return False
    
    def safe_float(val):
        try:
            if val == "" or val is None: return 0.0
            return float(val)
        except (ValueError, TypeError):
            return 0.0
            
    def safe_int(val):
        try:
            if val == "" or val is None: return 0
            return int(val)
        except (ValueError, TypeError):
            return 0

    row = [
        trade.get("Date", ""), trade.get("EntryTime", ""), trade.get("Symbol", ""), trade.get("Ticker", ""),
        safe_int(trade.get("Qty", 0)), safe_float(trade.get("BuyPrice", 0.0)), safe_float(trade.get("ExitPrice", 0.0)),
        trade.get("ExitDate", ""), trade.get("ExitTime", ""), safe_float(trade.get("PnL", 0.0)), 
        trade.get("Target_Label", ""), 
        trade.get("Strategy", ""), safe_float(trade.get("VIX", 0.0)), safe_float(trade.get("Nifty_Trend", 0.0)),
        safe_float(trade.get("RVol", 0.0)), safe_float(trade.get("RSI", 0.0)), safe_float(trade.get("SMA200_Dist", 0.0)),
        safe_float(trade.get("SMA20_Dist", 0.0)), safe_float(trade.get("Wick_Reject", 0.0)), safe_float(trade.get("Nifty_5D", 0.0)),
        safe_float(trade.get("Trap_Score", 0.0)), safe_float(trade.get("Momentum_Velocity", 0.0)), safe_float(trade.get("Freshness_Score", 0.0)),
        safe_float(trade.get("Max_Profit_%", 0.0)), safe_float(trade.get("Max_Drawdown_%", 0.0))
    ]
    
    try:
        client = init_google_sheet()
        if client:
            sheet = client.open("Swing_Trading_DB").worksheet("Journal")
            if not sheet.row_values(1):
                headers = ["Date", "EntryTime", "Symbol", "Ticker", "Qty", "BuyPrice", "ExitPrice", "ExitDate", "ExitTime", "PnL", "Target_Label", "Strategy", "VIX", "Nifty_Trend", "RVol", "RSI", "SMA200_Dist", "SMA20_Dist", "Wick_Reject", "Nifty_5D", "Trap_Score", "Momentum_Velocity", "Freshness_Score", "Max_Profit_%", "Max_Drawdown_%"]
                sheet.append_row(headers)
            
            sheet.append_row(row, value_input_option='USER_ENTERED')
            return True
    except Exception as e: 
        print(f"Journal Log Error: {e}")
        return False
        
def log_rule_veto(trade):
    if not st.session_state.get('db_connected', False): return False

    local_ist = pytz.timezone('Asia/Kolkata')
    real_today = datetime.datetime.now(local_ist).strftime("%Y-%m-%d")
    
    row_data = [
        real_today,  
        trade.get("Time", ""), 
        trade.get("Symbol", ""),
        float(trade.get("Price", 0.0)), 
        float(trade.get("Freshness_Score", 0.0)),
        float(trade.get("VIX", 0.0)), 
        float(trade.get("Nifty_Trend", 0.0)),
        float(trade.get("RVol", 0.0)), 
        float(trade.get("RSI", 0.0)), 
        float(trade.get("SMA200_Dist", 0.0)), 
        float(trade.get("SMA20_Dist", 0.0)), 
        float(trade.get("Wick_Reject", 0.0)), 
        float(trade.get("Nifty_5D", 0.0)),
        float(trade.get("Trap_Score", 0.0)), 
        float(trade.get("Momentum_Velocity", 0.0)),
        "⏳ TBD",
        0.0,
        0.0,
    ]
    
    try:
        client = init_google_sheet()
        if client:
            sheet = client.open("Swing_Trading_DB").worksheet("Rule_Veto_Log")
            
            all_values = sheet.get_all_values()
            recent_rows = all_values[-50:] if len(all_values) > 50 else all_values
            
            symbol = trade.get("Symbol", "")
            
            for row in recent_rows:
                if len(row) > 2 and row[0] == real_today and row[2] == symbol:
                    return True 
            
            if not all_values:
                headers = ["Date", "Time", "Symbol", "Price", "Freshness_Score", "VIX", "Nifty_Trend", "RVol", "RSI", "SMA200_Dist", "SMA20_Dist", "Wick_Reject", "Nifty_5D", "Trap_Score", "Momentum_Velocity", "Target_Label", "Max_Profit_%", "Max_Drawdown_%"]
                sheet.append_row(headers)
            
            sheet.append_row(row_data)
            return True 
    except Exception as e: 
        print(f"Veto Log Error: {e}")
    return False

def log_signal_cloud(symbol, signal_time, status, nifty_trend, vix, rvol, rsi, sma200_dist, sma20_dist, wick_reject, nifty_5d, price):
    if not st.session_state.get('db_connected', False): return False
    
    local_ist = pytz.timezone('Asia/Kolkata')
    real_today = datetime.datetime.now(local_ist).strftime("%Y-%m-%d")

    try:
        client = init_google_sheet()
        if client:
            sheet = client.open("Swing_Trading_DB").worksheet("Signal_Log")
            all_values = sheet.get_all_values()
            recent_rows = all_values[-20:] if len(all_values) > 20 else all_values
            
            for row in recent_rows:
                if len(row) > 1 and row[0] == real_today and row[1] == symbol:
                    return True 
            
            if not all_values:
                headers = ["Date", "Symbol", "Time", "Status", "Nifty_Trend", "VIX", "RVol", "RSI", "SMA200_Dist", "SMA20_Dist", "Wick_Reject", "Nifty_5D", "Price"]
                sheet.append_row(headers)
            
            sheet.append_row([real_today, symbol, signal_time, status, nifty_trend, vix, rvol, rsi, sma200_dist, sma20_dist, wick_reject, nifty_5d, price])
            return True 
    except Exception as e: 
        print(f"Cloud Log Error: {e}")
    return False

def load_signals_from_cloud():
    """Fetches ONLY today's signals to populate the session state memory."""
    try:
        client = init_google_sheet()
        if not client:
            return {}
        worksheet = client.open("Swing_Trading_DB").worksheet("Signal_Log")
        data = worksheet.get_all_records()
        
        ist = pytz.timezone('Asia/Kolkata')
        today_str = datetime.datetime.now(ist).strftime("%Y-%m-%d")
        
        history = {}
        for row in data:
            raw_date = str(row.get('Date', row.get('Date_Time', ''))).split(' ')[0]
            if raw_date == today_str:
                symbol = str(row.get('Symbol', row.get('Ticker', '')))
                time_val = str(row.get('Time', row.get('Signal Time', row.get('EntryTime', '10:00'))))
                history[symbol] = time_val
                
        return history
    except Exception as e:
        print(f"Error loading signals: {e}")
        return {}

def sync_ghost_labels_to_cloud(df_vetoes):
    """Safely updates Rule_Veto_Log with finalized 3-5-3 outcome labels."""
    if df_vetoes.empty: return False
    try:
        client = init_google_sheet()
        if client:
            sheet = client.open("Swing_Trading_DB").worksheet("Rule_Veto_Log")
            df_clean = df_vetoes.fillna("")
            write_data = [df_clean.columns.values.tolist()] + df_clean.values.tolist()
            sheet.update(write_data)
            existing_rows = len(sheet.get_all_values())
            if existing_rows > len(write_data):
                sheet.delete_rows(len(write_data) + 1, existing_rows)
            return True
    except Exception as e:
        print(f"Ghost Sync Error: {e}")
    return False
