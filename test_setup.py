#!/usr/bin/env python3
"""
Test all StockLab imports and verify setup
"""

import sys
import os

# Add stocklab to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

def test_imports():
    print("=" * 60)
    print("StockLab - Import Verification")
    print("=" * 60)
    print()
    
    errors = []
    
    # Test core imports
    try:
        from backend.app.core.config import settings
        print(f"✓ Config: {settings.APP_NAME} v{settings.APP_VERSION}")
    except Exception as e:
        errors.append(f"Config: {e}")
        print(f"✗ Config: {e}")
    
    try:
        from backend.app.core.db import init_db, close_db
        print("✓ Database module")
    except Exception as e:
        errors.append(f"Database: {e}")
        print(f"✗ Database: {e}")
    
    # Test models
    try:
        from backend.app.models import Instrument, Candle
        print("✓ Models (Instrument, Candle)")
    except Exception as e:
        errors.append(f"Models: {e}")
        print(f"✗ Models: {e}")
    
    # Test indicators
    try:
        from backend.app.indicators import ema, sma, rsi, macd, supertrend, bollinger_bands
        print("✓ Indicators (ema, sma, rsi, macd, supertrend, bollinger_bands)")
    except Exception as e:
        errors.append(f"Indicators: {e}")
        print(f"✗ Indicators: {e}")
    
    # Test strategies
    try:
        from backend.app.strategies import register_builtin_strategies, registry
        register_builtin_strategies()
        print(f"✓ Strategies ({len(registry._strategies)} registered)")
    except Exception as e:
        errors.append(f"Strategies: {e}")
        print(f"✗ Strategies: {e}")
    
    # Test market data
    try:
        from backend.app.market_data import MarketDataEngine, GrowwProvider
        print("✓ Market Data Engine")
    except Exception as e:
        errors.append(f"Market Data: {e}")
        print(f"✗ Market Data: {e}")
    
    # Test backtest
    try:
        from backend.app.backtest import BacktestEngine
        print("✓ Backtest Engine")
    except Exception as e:
        errors.append(f"Backtest: {e}")
        print(f"✗ Backtest: {e}")
    
    # Test risk
    try:
        from backend.app.risk import RiskManager, RiskLimits
        print("✓ Risk Manager")
    except Exception as e:
        errors.append(f"Risk: {e}")
        print(f"✗ Risk: {e}")
    
    print()
    print("=" * 60)
    
    if errors:
        print(f"FAILED: {len(errors)} errors")
        for e in errors:
            print(f"  - {e}")
        return False
    else:
        print("SUCCESS: All imports verified!")
        return True


if __name__ == "__main__":
    success = test_imports()
    sys.exit(0 if success else 1)
