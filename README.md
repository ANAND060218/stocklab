#!/usr/bin/env python3
"""
StockLab - Paper Trading Platform

A professional multi-strategy paper trading system with:
- Real-time market data from Groww API
- 8+ built-in trading strategies
- Paper execution engine
- React trading terminal dashboard
"""

import asyncio
import os
import sys

# Add stocklab to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.app.core.config import settings


def print_banner():
    print("""
    ╔════════════════════════════════════════════════════════════╗
    ║                                                            ║
    ║   ████████╗██╗███╗   ██╗ █████╗ ██╗                        ║
    ║   ╚══██╔══╝██║████╗  ██║██╔══██╗██║                        ║
    ║      ██║   ██║██╔██╗ ██║███████║██║                        ║
    ║      ██║   ██║██║╚██╗██║██╔══██║██║                        ║
    ║      ██║   ██║██║ ╚████║██║  ██║███████╗                   ║
    ║      ╚═╝   ╚═╝╚═╝  ╚═══╝╚═╝  ╚═╝╚══════╝                   ║
    ║                                                            ║
    ║   Paper Trading Platform - Algorithmic Trading Made Easy   ║
    ║                                                            ║
    ╚════════════════════════════════════════════════════════════╝
    """)


def print_info():
    print(f"""
    Configuration:
    ===============
    App Name: {settings.APP_NAME}
    Version: {settings.APP_VERSION}
    Environment: {settings.ENVIRONMENT}
    Database: {settings.DATABASE_URL}
    
    Getting Started:
    ================
    1. Configure your Groww API key in .env file:
       GROWW_API_KEY=your_api_key_here
       GROWW_ACCESS_TOKEN=your_access_token_here
    
    2. Start the backend:
       cd stocklab && python start_backend.py
    
    3. Start the frontend (in a new terminal):
       cd stocklab/frontend && npm install && npm run dev
    
    4. Open browser:
       http://localhost:3000

    5. Configure Algoverse AI:
       Set AI_PROVIDER_BASE_URL and AI_PROVIDER_MODEL in .env (Ollama defaults to
       http://localhost:11434/v1), then open Settings > Algoverse AI, test the
       connection, and run the tool-call probe before starting a conversation.
       For a provider API key, set a persistent AI_ENCRYPTION_KEY in .env first.
       See COMPLETE_SYSTEM.md for permissions and limitations.
    
    Available Strategies:
    =====================
    - EMA Crossover (Trend Following)
    - Supertrend EMA (Trend Following)
    - RSI Reversal (Mean Reversion)
    - VWAP Bounce (Intraday)
    - Breakout Pro (Momentum)
    - OI Buildup (Options)
    - Bollinger Squeeze (Volatility)
    - Open Range Breakout (Intraday)
    
    API Endpoints:
    ==============
    - http://localhost:8000/docs (Swagger UI)
    - http://localhost:8000/api/market/instruments
    - http://localhost:8000/api/strategies
    - http://localhost:8000/api/fundamentals/instruments
    - http://localhost:8000/api/portfolio
    
    WebSocket:
    ==========
    - ws://localhost:8000/ws/{client_id}
    """)


if __name__ == "__main__":
    print_banner()
    print_info()
