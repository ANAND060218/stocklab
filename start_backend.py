#!/usr/bin/env python3
"""
StockLab - Start Backend Server
"""

import uvicorn
import sys
import os

stocklab_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, stocklab_dir)

if __name__ == "__main__":
    print("=" * 60)
    print("StockLab - Backend Server")
    print("=" * 60)
    print("API Docs: http://localhost:8000/docs")
    print("Health Check: http://localhost:8000/health")
    print("=" * 60)
    
    uvicorn.run(
        "backend.app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
        log_level="info"
    )
