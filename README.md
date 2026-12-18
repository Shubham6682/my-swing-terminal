# Elite Quant Terminal

A Streamlit-based quantitative swing-trading dashboard for NSE-listed Indian stocks. The app combines market regime checks, a deterministic RSI gate, paper portfolio management, Google Sheets persistence, shadow trades, veto analysis, and real-holding triage.

> [!IMPORTANT]
> This application is a research and paper-trading tool. It does **not** connect to a broker or place live orders. Stock signals and portfolio actions are based on Yahoo Finance data and should not be treated as financial advice.

## Features

- **Nifty 50 market scanner** for breakout setups, live RSI, relative volume, candle rejection, and 5-day/20-day/200-day distance metrics
- **Custom ticker analyzer** for any NSE symbol
- **Deterministic quant gatekeeper**: approves entries when RSI is 65 or below
- **Market shield**: pauses buying when Nifty is below its 20-day SMA or falls more than 0.5% intraday
- **Paper portfolio** with configurable risk, position limits, manual closes, hard stops, and a 3-5-3 trailing-stop system
- **Google Sheets database** for portfolio, journal, signal, veto, shadow-trade, and real-holding data
- **Shadow-trade logging** that records independent agent decisions and grades completed setups
- **Veto counterfactual tracking** that simulates what happened after an RSI gate rejected a breakout
- **Performance audit** with win rate, P&L, reward-to-risk, strategy comparison, and freshness calibration
- **Real portfolio triage** for optional read-only analysis of existing demat holdings

## Application Tabs

| Tab | Purpose |
|---|---|
| **Market Scanner** | Scan the configured Nifty 50 universe or enter a custom NSE ticker |
| **Active Portfolio** | Review paper positions, live P&L, stop levels, and close trades |
| **Performance Audit** | Audit the journal and shadow/veto logs; compare strategies and threshold behavior |
| **Real Portfolio Triage** | Analyze real holdings from a Google Sheet or pasted CSV-style data |

## How the Engine Works

1. The app reads one year of market history from Yahoo Finance.
2. A stock must break above its recent 5-day high and 200-day SMA, and outperform Nifty over 60 sessions.
3. The current market regime must be bullish: Nifty must be above its 20-day SMA and above the -0.5% intraday bleed threshold.
4. The permanent gatekeeper calculates a freshness score and approves RSI values at or below 65.
5. With auto-buy enabled, qualifying entries are evaluated in the 13:30-15:30 IST execution window.
6. Open paper positions use a fixed 3% hard stop, activate trailing at +5%, and trail 3% below the highest price reached.
7. Trades that reach the stop, tail off after 8 sessions, or are manually closed are written to the journal.

The execution window and market-session checks are based on Asia/Kolkata time.

## Project Structure

| File | Responsibility |
|---|---|
| `swing_app.py` | Streamlit UI, market scanner, paper trading loop, portfolio exits, and tab orchestration |
| `quant_rules.py` | Permanent RSI <= 65 entry gate and freshness-score calculation |
| `indicators.py` | Wilder RSI and Bollinger Band width helpers |
| `database.py` | Google Sheets authentication and portfolio/journal/signal/veto persistence |
| `agent_interceptor.py` | Shadow-trade logging, macro override rules, and T+8 outcome grading |
| `agent_rules.json` | VIX, Nifty-bleed, and phantom-trade policy values |
| `auto_ghost_labeler.py` | Labels rule-veto records and updates MFE/MAE fields |
| `ghost_dashboard.py` | Forward-return simulation for setups rejected by the quant gate |
| `analysis.py` | Closed-trade, strategy, time-of-day, MFE/MAE, and recommendation analytics |
| `portfolio_triage.py` | Read-only real-holding diagnostics with technical and optional fundamental data |
| `.devcontainer/devcontainer.json` | Python 3.11 Codespaces/dev-container configuration |

## Quick Start

### Prerequisites

- Python 3.11 recommended
- Google Cloud service account with Google Sheets and Drive access
- A Google Sheet named `Swing_Trading_DB`

### Install

```bash
git clone https://github.com/Shubham6682/my-swing-terminal.git
cd my-swing-terminal
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Configure Google Sheets

Create `.streamlit/secrets.toml`:

```toml
[gcp_service_account]
type = "service_account"
project_id = "YOUR_PROJECT_ID"
private_key_id = "YOUR_PRIVATE_KEY_ID"
private_key = "-----BEGIN PRIVATE KEY-----\nYOUR_PRIVATE_KEY\n-----END PRIVATE KEY-----\n"
client_email = "YOUR_SERVICE_ACCOUNT@YOUR_PROJECT.iam.gserviceaccount.com"
client_id = "YOUR_CLIENT_ID"
auth_uri = "https://accounts.google.com/o/oauth2/auth"
token_uri = "https://oauth2.googleapis.com/token"
auth_provider_x509_cert_url = "https://www.googleapis.com/oauth2/v1/certs"
client_x509_cert_url = "YOUR_CERT_URL"
sheet_id = "YOUR_GOOGLE_SHEET_ID"
```

Share the Google Sheet with the service-account email. The app opens the workbook by name for the main database and uses `sheet_id` for shadow and real-portfolio tabs.

### Required Sheets

Create these worksheet tabs in `Swing_Trading_DB`:

| Sheet tab | Used for |
|---|---|
| `Portfolio` | Open paper positions |
| `Journal` | Closed paper trades |
| `Signal_Log` | First-seen scanner signals |
| `Rule_Veto_Log` | Setups rejected by the RSI gate |
| `Agentic_Shadow_Log` | Independent shadow-trade decisions and T+8 outcomes |
| `Real_Portfolio` | Optional real-holding holdings for Triage |

The application initializes or appends several headers automatically. The real-holding sheet should contain:

| Symbol | Qty | Avg_Buy_Price |
|---|---:|---:|
| RVNL | 50 | 485.00 |
| TATAPOWER | 30 | 440.50 |

You can also paste holdings directly in the Real Portfolio Triage tab without storing them in Google Sheets.

### Run

```bash
streamlit run swing_app.py
```

The app defaults to `http://localhost:8501`.

## Controls

The sidebar provides:

- **Enable Auto-Buying**: allow the app to add paper positions
- **Enable Auto-Sell-Off**: allow stop-loss, trailing-stop, and T+8 exits
- **Swing Risk**: set the initial 1%-8% stop distance
- **Max Open Positions**: cap paper positions between 1 and 15
- **Force Special Session**: keep the session active outside normal NSE weekdays
- **Manual Nifty Override**: supply intraday and 5-day Nifty values when Yahoo Finance is stale
- **Force Save / Reload**: sync or refresh Google Sheets data
- **Run Graders**: grade pending shadow and veto records immediately

## Quant Rules

The permanent gate is implemented in `quant_rules.py`:

- `RSI <= 65`: approved
- `RSI > 65`: vetoed
- Freshness is mapped from RSI:
  - RSI 50: 90%
  - RSI 65: 60%
  - RSI 80: 30%

The gate is deterministic and does not currently load or retrain a machine-learning model.

## Market Data and Persistence

- Yahoo Finance supplies price, volume, and fundamental data.
- Market refresh is every five minutes during NSE market hours.
- The app caches recent market downloads for 60 seconds.
- Google Sheets acts as the database; no local SQL database is required.
- Portfolio changes are saved to the cloud only when the database connection is active.
- The Real Portfolio Triage tab is read-only and never modifies paper or real holdings.

## Deployment

The included `.devcontainer/devcontainer.json` configures Python 3.11, installs `requirements.txt`, and runs:

```bash
streamlit run swing_app.py --server.enableCORS false --server.enableXsrfProtection false
```

Forwarded port: `8501`.

## Limitations

- Yahoo Finance is a third-party source and can be delayed or unavailable.
- 1-minute historical analytics depend on Yahoo Finance and may hit rate limits.
- No backtest framework or automated test suite is included in the repository.
- Google Sheets is used as a coordination and persistence layer, not a transactional database.
- The auto-buy and auto-sell logic only updates the in-app paper portfolio.
- Real Portfolio Triage produces recommendations for review, not executable trades.

## License

No license file is currently included in this repository. All rights remain with the repository owner unless a license is added.
