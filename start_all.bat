@echo off
title StockLab - Algo Trading Platform
color 0B
cls
echo ======================================================================
echo           STOCKLAB - QUANT & ALGO TRADING TERMINAL
echo ======================================================================
echo  1. Starting Backend FastAPI Server on http://127.0.0.1:8000
echo  2. Starting React Trading Terminal UI on http://localhost:3001
echo ======================================================================
echo.

start "StockLab Backend API" cmd /k "cd /d "%~dp0" && "..\backend\.venv\Scripts\python.exe" start_backend.py"
timeout /t 2 /nobreak >nul

start "StockLab Frontend Terminal" cmd /k "cd /d "%~dp0frontend" && npm run dev"
timeout /t 3 /nobreak >nul

start http://localhost:3001/

echo StockLab started! Dashboard opened in your default web browser.
pause

