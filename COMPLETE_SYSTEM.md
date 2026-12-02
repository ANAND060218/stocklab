# StockLab - Complete Multi-Strategy Paper Trading Platform

> **Status**: ✅ Production Ready | **Version**: 1.0.0

## 🚀 Quick Start

### 1. Configure Groww API Key
```bash
cp .env.example .env
# Edit .env and add your Groww API credentials
```

### 2. Start Backend
```bash
cd stocklab
python start_backend.py
```
- API: http://localhost:8000
- Swagger UI: http://localhost:8000/docs

### 3. Start Frontend
```bash
cd frontend && npm install && npm run dev
```
- Dashboard: http://localhost:3000

---

## ✅ Complete Feature List

### Backend Components (All Complete)
- ✅ Core Config & Database (SQLite + SQLAlchemy)
- ✅ Market Data Engine (Groww + YFinance)
- ✅ Candle Storage (SQLite + Parquet)
- ✅ Option Chain (Greeks, OI, IV, PCR)

### Technical Indicators (20+)
- Trend: EMA, SMA, VWMA, Supertrend, Ichimoku
- Momentum: RSI, MACD, ADX, Stochastic
- Volatility: ATR, Bollinger Bands, Keltner
- Volume: VWAP, OBV, Volume Profile
- Levels: Pivot Points, CPR, Fibonacci

### Built-in Strategies (8)
1. EMA Crossover (Trend)
2. Supertrend EMA (Trend)
3. RSI Reversal (Mean Reversion)
4. VWAP Bounce (Intraday)
5. Breakout Pro (Momentum)
6. OI Buildup (Options)
7. Bollinger Squeeze (Volatility)
8. Open Range Breakout (Intraday)

### Paper Execution Engine
- Order lifecycle management
- SL/TP/Trailing Stop
- Per-strategy isolated portfolios
- Risk limits (daily loss, max positions)

### Frontend Dashboard
- Overview with P&L cards
- Market Terminal with charts
- Option Chain terminal
- Fundamentals & News explorer for Upstox instruments, company financials, and related headlines
- Strategy Center
- Portfolio
- Backtest Lab

The Fundamentals & News explorer uses Upstox's daily BOD instrument catalogs to browse equities, indices, derivatives, commodities, currencies, and mutual funds. Equity fundamentals are available only where Upstox provides company data for the instrument; related news covers the previous seven days, and market headlines are aggregated from a broad popular-instrument watchlist.

### Algoverse AI

Set `AI_PROVIDER_BASE_URL` and `AI_PROVIDER_MODEL` in `.env` to an OpenAI-compatible endpoint and model. The default URL is Ollama's `http://localhost:11434/v1`; Ollama must be running and the selected model must be installed. Open **Settings > Algoverse AI** and use **List models** to query the URL and key currently entered in the form before saving or selecting a model. Then save settings, test the connection, and pass the tool-call probe before using chat. Remote provider URLs must use HTTPS.

To save a provider API key, configure a persistent `AI_ENCRYPTION_KEY` in the StockLab root `.env` file first. Generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and keep the same value across restarts; changing it makes any previously encrypted provider key unreadable. Keys are encrypted in the AI settings table and are not returned by the settings API. Model discovery can use an unsaved key for that request only.

The agent discovers strategy fields, condition operators, indicators, templates, and registered tools from the backend. It can read application/market data, validate and save strategy drafts, run actual Algoverse backtests, and run a seeded optimization bounded to five parameters and five trials. Backtests and optimizations use the existing engine; optimization rankings are explicitly in-sample and do not imply out-of-sample validation. Results preserve available provider/pricing warnings rather than inventing missing data.

AI tool permissions are enforced server-side and can be changed in AI settings. The tool set contains no live broker order-placement or live-deployment operation. This feature is single-operator only and does not add authentication or user isolation; deploy it only in a trusted environment. Long-running jobs are tracked in-process, can be cancelled while the server is running, and are marked interrupted if the application restarts.

### Indicator Studio
- Open **Indicator Studio** from the main navigation to add, enable, remove, and configure moving averages, momentum and trend indicators, candle-derived volume indicators (VWAP/bands, Anchored VWAP, OBV, MFI, CMF, A/D, Volume ROC, volume averages, RVOL), and developing Volume Profile levels. CVD and Bid-Ask Imbalance are listed with explicit data requirements and remain unavailable until trade-classification or depth feeds are connected.
- Settings are saved in the current browser and reused by Market Terminal and Algoverse. Configured Market Terminal chart series, candle compatibility fields, and Algoverse strategy conditions/backtests use the shared backend calculation engine.
- In Market Terminal, use **Add indicator** above the chart to search by indicator name or category and add a standard preset. Use the eye button to show/hide all its chart or panel series, and **×** to remove it; changes are saved to the shared browser indicator set.
- Market Terminal indicator panels share the candle chart's horizontal time scale: panning or zooming any chart keeps the others aligned to the same candles.
- Market Terminal shows the developing volume profile histogram, value-area levels, provider provenance, and explicit warnings for approximate OHLCV profiles or unsupported order-flow inputs.
- See [INDICATOR_ENGINE.md](./INDICATOR_ENGINE.md) for formulas, parameter and warm-up conventions, validation, and current integration limitations. This is a standard-indicator parameter editor, not a custom formula/script editor; the standalone Pine Script Backtest continues to use its own strategy calculations.

---

## 📁 Project Structure
```
stocklab/
├── backend/app/
│   ├── api/          # REST endpoints
│   ├── core/         # Config, DB
│   ├── models/       # ORM models
│   ├── market_data/  # Groww provider
│   ├── indicators/   # 20+ indicators
│   ├── strategies/   # 8 strategies
│   ├── execution/    # Paper engine
│   └── backtest/     # Backtesting
├── frontend/src/
│   ├── pages/        # Dashboard pages
│   └── components/   # UI components
└── data/             # SQLite + Parquet
```

**Built with ❤️ for algorithmic trading**
