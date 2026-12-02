@echo off
title StockLab - Live Paper Trading (Pine Script Strategy)
color 0A
cls
echo ======================================================================
echo           STOCKLAB - LIVE PAPER TRADING ENGINE (PINE SCRIPT)
echo ======================================================================
echo  Strategy: EMA 9/21 + Supertrend + RSI + VWAP + ATR Trailing SL
echo  Symbol:   NIFTY 50 (^NSEI)
echo  Mode:     Intraday Paper Trading (Real Market Data)
echo  Schedule: 09:30 AM to 15:00 PM IST (Auto Square-Off at 15:00)
echo ======================================================================
echo.

cd /d "%~dp0"
"..\backend\.venv\Scripts\python.exe" live_paper_trader.py --symbol ^NSEI --capital 100000 --interval 15

pause

