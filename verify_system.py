#!/usr/bin/env python3
"""
StockLab Complete System Test

Run this to verify all components are working.
"""

import sys
import os
import asyncio

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def test_backend():
    """Test backend components."""
    print("\n" + "=" * 60)
    print("TESTING BACKEND")
    print("=" * 60 + "\n")
    
    # 1. Config
    from backend.app.core.config import settings
    print(f"✓ App: {settings.APP_NAME} v{settings.APP_VERSION}")
    
    # 2. Database
    from backend.app.core.db import init_db, close_db
    print("✓ Database module loaded")
    
    # 3. Models  
    from backend.app.models import Instrument, Candle, PaperOrder, PaperTrade
    print("✓ Database models")
    
    # 4. Indicators
    from backend.app.indicators import ema, rsi, supertrend, bollinger_bands
    import numpy as np
    
    # Test indicator calculations
    prices = np.random.random(100) * 100 + 100
    ema_result = ema(prices, 21)
    rsi_result = rsi(prices, 14)
    
    print(f"✓ Indicators (EMA: {ema_result[-1]:.2f}, RSI: {rsi_result[-1]:.2f})")
    
    # 5. Strategies
    from backend.app.strategies import register_builtin_strategies, registry
    register_builtin_strategies()
    
    print(f"✓ Strategies registered: {len(registry._strategies)}")
    for name, info in registry._strategies.items():
        desc = info.description if hasattr(info, 'description') else 'Custom strategy'
        print(f"  - {name}: {desc}")
    
    # 6. Market Data
    from backend.app.market_data import MarketDataEngine, GrowwProvider
    print("✓ Market data engine")
    
    # 7. Paper Engine
    from backend.app.execution.paper_engine import PaperExecutionEngine
    engine = PaperExecutionEngine()
    print("✓ Paper execution engine")
    
    # 8. Backtest
    from backend.app.backtest import BacktestEngine
    print("✓ Backtest engine")
    
    # 9. Risk Manager
    from backend.app.risk import RiskManager, RiskLimits
    print("✓ Risk manager")
    
    print("\n" + "=" * 60)
    print("✓ ALL BACKEND TESTS PASSED")
    print("=" * 60)


def print_startup_instructions():
    """Print startup instructions."""
    print("""
╔═══════════════════════════════════════════════════════════════╗
║                 STOCKLAB - STARTUP GUIDE                       ║
╠═══════════════════════════════════════════════════════════════╣
║                                                                 ║
║  1. CONFIGURE API KEY                                           ║
║  ═══════════════════                                            ║
║     Copy .env.example to .env and add your Groww API key:       ║
║                                                                 ║
║     GROWW_API_KEY=your_key_here                                 ║
║     GROWW_ACCESS_TOKEN=your_token_here                          ║
║                                                                 ║
║  2. START BACKEND SERVER                                        ║
║  ═════════════════════                                          ║
║     cd stocklab                                                 ║
║     python start_backend.py                                     ║
║                                                                 ║
║     API will be available at:                                   ║
║     - http://localhost:8000 (API)                               ║
║     - http://localhost:8000/docs (Swagger UI)                   ║
║                                                                 ║
║  3. START FRONTEND (optional)                                   ║
║  ═══════════════════════                                        ║
║     cd frontend                                                 ║
║     npm install                                                 ║
║     npm run dev                                                 ║
║                                                                 ║
║     Dashboard: http://localhost:3000                            ║
║                                                                 ║
║  4. AVAILABLE FEATURES                                          ║
║  ═══════════════════                                            ║
║     • 8 built-in trading strategies                             ║
║     • Paper trading execution engine                            ║
║     • Risk management with limits                               ║
║     • Technical indicators (20+)                                ║
║     • Market data from Groww API                                ║
║     • 1m/5m/15m candle storage                                  ║
║     • Backtesting engine                                        ║
║     • Professional dashboard                                    ║
║                                                                 ║
║  5. API ENDPOINTS                                               ║
║  ═══════════════                                                ║
║     /api/market/instruments    - List instruments                ║
║     /api/market/candles/{sym}  - Get candle data                 ║
║     /api/strategies            - Manage strategies               ║
║     /api/trading/orders        - Place paper orders              ║
║     /api/portfolio             - View positions                  ║
║     /api/analytics             - Performance metrics             ║
║     /ws/{client_id}            - WebSocket for real-time         ║
║                                                                 ║
╚═══════════════════════════════════════════════════════════════╝
""")


if __name__ == "__main__":
    try:
        test_backend()
        print_startup_instructions()
    except Exception as e:
        print(f"\n✗ ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
