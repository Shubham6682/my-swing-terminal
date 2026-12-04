import datetime
import gspread
import pandas as pd
import pytz
import streamlit as st
import yfinance as yf
from oauth2client.service_account import ServiceAccountCredentials


def _connect_rule_veto_sheet():
    scope = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/drive",
    ]
    credentials_dict = dict(st.secrets["gcp_service_account"])
    sheet_id = credentials_dict["sheet_id"]
    creds = ServiceAccountCredentials.from_json_keyfile_dict(credentials_dict, scope)
    client = gspread.authorize(creds)
    return client.open_by_key(sheet_id).worksheet("Rule_Veto_Log")


def _extract_ohlc(live_data, yf_ticker):
    """Safely extracts High, Low, Close for both single-ticker and multi-ticker yfinance outputs."""
    if isinstance(live_data.columns, pd.MultiIndex):
        level_0 = live_data.columns.get_level_values(0)
        level_1 = live_data.columns.get_level_values(1)

        if "Close" in level_0 and yf_ticker in level_1:
            high_s = live_data["High"][yf_ticker]
            low_s = live_data["Low"][yf_ticker]
            close_s = live_data["Close"][yf_ticker]
        elif yf_ticker in level_0 and "Close" in level_1:
            high_s = live_data[yf_ticker]["High"]
            low_s = live_data[yf_ticker]["Low"]
            close_s = live_data[yf_ticker]["Close"]
        else:
            return pd.DataFrame()
    else:
        if not all(c in live_data.columns for c in ("High", "Low", "Close")):
            return pd.DataFrame()
        high_s = live_data["High"]
        low_s = live_data["Low"]
        close_s = live_data["Close"]

    return pd.DataFrame(
        {
            "High": pd.to_numeric(high_s.squeeze(), errors="coerce"),
            "Low": pd.to_numeric(low_s.squeeze(), errors="coerce"),
            "Close": pd.to_numeric(close_s.squeeze(), errors="coerce"),
        }
    ).dropna()


def _parse_date(raw_value):
    raw_date = str(raw_value).split(" ")[0].strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.datetime.strptime(raw_date, fmt).date()
        except ValueError:
            pass
    return None


def _safe_float(val, default=0.0):
    try:
        cleaned = str(val).replace(",", "").replace("₹", "").replace("%", "").strip()
        return float(cleaned) if cleaned != "" else default
    except (ValueError, TypeError):
        return default


def run_automated_labeling():
    """
    Scans Rule_Veto_Log, updates rolling Max_Profit_% (MFE) and Max_Drawdown_% (MAE)
    from T+1 onward, and stamps 1 (Winner) or 0 (Loser) under strict 3-5-3 + T+8 rules.
    """
    try:
        worksheet = _connect_rule_veto_sheet()
        raw_headers = worksheet.row_values(1)
        headers = [str(h).strip() for h in raw_headers]
        data = worksheet.get_all_records()

        required_cols = ("Target_Label", "Max_Profit_%", "Max_Drawdown_%")
        missing = [c for c in required_cols if c not in headers]
        if missing:
            msg = f"[AUTO-LABELER ERROR] Missing columns in Rule_Veto_Log: {missing}"
            print(msg)
            return msg

        label_col = headers.index("Target_Label") + 1
        mfe_col = headers.index("Max_Profit_%") + 1
        mae_col = headers.index("Max_Drawdown_%") + 1

        ist = pytz.timezone("Asia/Kolkata")
        today = datetime.datetime.now(ist).date()

        pending_rows = []
        unique_tickers = set()

        for index, row in enumerate(data):
            clean_row = {str(k).strip(): v for k, v in row.items()}
            current_label = str(clean_row.get("Target_Label", "")).strip()

            if "TBD" in current_label or current_label == "":
                entry_price = _safe_float(clean_row.get("Price", 0.0), 0.0)
                symbol = str(clean_row.get("Symbol", "")).strip()
                if entry_price <= 0 or not symbol:
                    continue

                yf_ticker = f"{symbol}.NS" if not symbol.endswith(".NS") else symbol
                unique_tickers.add(yf_ticker)
                pending_rows.append((index, clean_row, yf_ticker, entry_price))

        if not pending_rows:
            msg = "[AUTO-LABELER] Rule_Veto_Log: No pending setups found."
            print(msg)
            return msg

        print(f"[AUTO-LABELER] Analyzing {len(pending_rows)} pending vetoes...")
        live_data = yf.download(
            list(unique_tickers), period="1mo", threads=False, progress=False
        )

        if live_data is None or live_data.empty:
            msg = "[AUTO-LABELER WARNING] yfinance returned empty data."
            print(msg)
            return msg

        updates = []
        updated_row_count = 0

        for index, clean_row, yf_ticker, entry_price in pending_rows:
            veto_date = _parse_date(clean_row.get("Date", ""))
            if not veto_date:
                continue

            stock_df = _extract_ohlc(live_data, yf_ticker)
            if stock_df.empty:
                continue

            expiration_date = veto_date + datetime.timedelta(days=8)
            stock_dates = pd.to_datetime(stock_df.index).date
            post_veto = stock_df[(stock_dates > veto_date) & (stock_dates <= expiration_date)]

            # Day 0 Contamination Shield: wait until T+1 session data exists
            if post_veto.empty:
                continue

            days_passed = (today - veto_date).days
            last_close = float(post_veto["Close"].iloc[-1])
            highest_seen = entry_price
            max_profit_pct = 0.0
            max_dd_pct = 0.0
            trade_active = True
            trailing_active = False
            outcome = "⏳ TBD"

            for _, day_row in post_veto.iterrows():
                if not trade_active:
                    break

                day_high = float(day_row["High"])
                day_low = float(day_row["Low"])
                day_close = float(day_row["Close"])

                live_high_pct = ((day_high - entry_price) / entry_price) * 100.0
                live_low_pct = ((day_low - entry_price) / entry_price) * 100.0

                if live_low_pct < max_dd_pct:
                    max_dd_pct = live_low_pct

                # 1. Hard Stop BEFORE Trailing Activation
                if not trailing_active and live_low_pct <= -3.0:
                    outcome = "0 (Loser)"
                    trade_active = False
                    break

                if live_high_pct > max_profit_pct:
                    max_profit_pct = live_high_pct

                # 2. Trailing Stop Check (if already active)
                if trailing_active:
                    if day_high > highest_seen:
                        highest_seen = day_high
                    trailing_sl = highest_seen * 0.97
                    if day_low <= trailing_sl:
                        outcome = "1 (Winner)"
                        trade_active = False
                        break
                else:
                    # 3. Trailing Stop Activation (+5%)
                    if day_high > highest_seen:
                        highest_seen = day_high
                    peak_pct = ((highest_seen - entry_price) / entry_price) * 100.0
                    if peak_pct >= 5.0:
                        trailing_active = True
                        trailing_sl = highest_seen * 0.97
                        if day_close <= trailing_sl:
                            outcome = "1 (Winner)"
                            trade_active = False
                            break

            # 4. Time Decay after Day 8 session completes
            if trade_active and days_passed > 8:
                if trailing_active or last_close > entry_price:
                    outcome = "1 (Winner)"
                else:
                    outcome = "0 (Loser)"

            new_mfe = round(max_profit_pct, 2)
            new_mae = round(max_dd_pct, 2)
            old_label = str(clean_row.get("Target_Label", "")).strip()
            old_mfe = round(_safe_float(clean_row.get("Max_Profit_%", 0.0), 0.0), 2)
            old_mae = round(_safe_float(clean_row.get("Max_Drawdown_%", 0.0), 0.0), 2)

            if outcome != old_label or new_mfe != old_mfe or new_mae != old_mae:
                row_num = index + 2
                updates.append({
                    "range": gspread.utils.rowcol_to_a1(row_num, label_col),
                    "values": [[outcome]],
                })
                updates.append({
                    "range": gspread.utils.rowcol_to_a1(row_num, mfe_col),
                    "values": [[new_mfe]],
                })
                updates.append({
                    "range": gspread.utils.rowcol_to_a1(row_num, mae_col),
                    "values": [[new_mae]],
                })
                updated_row_count += 1

        if updates:
            worksheet.batch_update(updates)
            msg = f"[AUTO-LABELER] SUCCESS: Updated {updated_row_count} Rule_Veto_Log row(s)."
            print(msg)
            return msg

        msg = "[AUTO-LABELER] Rule_Veto_Log: Checked pending rows; no new changes yet."
        print(msg)
        return msg

    except Exception as e:
        msg = f"[AUTO-LABELER CRASH] {e}"
        print(msg)
        return msg
