@echo off
title StockLab Backend API Server
color 0A
cd /d "%~dp0"
"..\backend\.venv\Scripts\python.exe" start_backend.py
pause

