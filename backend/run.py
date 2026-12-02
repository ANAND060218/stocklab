#!/usr/bin/env python3
"""
StockLab Dev Launcher
"""
import uvicorn
import sys
import os

backend_dir = os.path.dirname(os.path.abspath(__file__))
stocklab_dir = os.path.dirname(backend_dir)

if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
if stocklab_dir not in sys.path:
    sys.path.insert(0, stocklab_dir)

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        reload_dirs=[backend_dir],
        reload_excludes=[os.path.join(backend_dir, ".venv")],
        log_level="info"
    )
