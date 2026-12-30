"""
Convenience entry: `python main.py` runs the FastAPI app with uvicorn.
Railway uses the startCommand in railway.toml, not this file.
"""
from __future__ import annotations

import uvicorn

from app import config

if __name__ == "__main__":
    uvicorn.run(
        "app.server:app",
        host="0.0.0.0",
        port=config.PORT,
        reload=False,
    )
