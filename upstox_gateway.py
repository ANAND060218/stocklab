"""
StockLab Upstox Gateway
Runs on EC2 (44.218.214.153) to fulfill Upstox Static IP whitelisting requirement.
Handles:
1. Upstox Market Quotes (Live Ticks)
2. Upstox Option Chain (Real strikes, LTP, OI, IV, Greeks)
3. Upstox Intraday & Historical Candles (IST Timestamps)
4. Order Update Webhook (Postback URL)
5. Token Update Webhook (Notifier URL)
"""

import os
import json
import logging
from urllib.parse import quote
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, HTTPException, Query, Request, Body
from fastapi.middleware.cors import CORSMiddleware
import httpx

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("upstox_gateway")

app = FastAPI(title="StockLab Upstox Gateway", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

TOKEN_FILE = os.path.expanduser("~/upstox_token.json")
WEBHOOK_LOG_FILE = os.path.expanduser("~/webhook_events.json")

# Token is loaded from the local token file or environment.

def get_token() -> Optional[str]:
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r", encoding="utf-8") as token_file:
            data = json.load(token_file)
        file_token = data.get("access_token")
        if file_token:
            return file_token
    return os.getenv("UPSTOX_ACCESS_TOKEN")

def save_token(token: str):
    with open(TOKEN_FILE, "w") as f:
        json.dump({"access_token": token, "updated_at": datetime.now().isoformat()}, f, indent=2)

def log_webhook_event(event_type: str, data: Any):
    events = []
    if os.path.exists(WEBHOOK_LOG_FILE):
        try:
            with open(WEBHOOK_LOG_FILE, "r") as f:
                events = json.load(f)
        except Exception:
            events = []
    events.insert(0, {
        "event_type": event_type,
        "received_at": datetime.now().isoformat(),
        "payload": data
    })
    events = events[:100]  # keep last 100
    with open(WEBHOOK_LOG_FILE, "w") as f:
        json.dump(events, f, indent=2)

UPSTOX_BASE = "https://api.upstox.com/v2"
UPSTOX_V3_BASE = "https://api.upstox.com/v3"

def get_headers() -> Dict[str, str]:
    token = get_token()
    if not token:
        raise HTTPException(
            status_code=503,
            detail="Upstox access token is not configured.",
        )
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }

# Symbol to Upstox instrument_key mapping
INSTRUMENT_KEYS = {
    # Indices
    "NIFTY": "NSE_INDEX|Nifty 50",
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "^NSEI": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "BANK NIFTY": "NSE_INDEX|Nifty Bank",
    "^NSEBANK": "NSE_INDEX|Nifty Bank",
    "FIN NIFTY": "NSE_INDEX|Nifty Fin Service",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "SENSEX": "BSE_INDEX|SENSEX",
    "^BSESN": "BSE_INDEX|SENSEX",
    
    # Stocks
    "RELIANCE": "NSE_EQ|INE002A01018",
    "HDFCBANK": "NSE_EQ|INE040A01034",
    "ICICIBANK": "NSE_EQ|INE090A01021",
    "BHARTIARTL": "NSE_EQ|INE397D01024",
    "TCS": "NSE_EQ|INE467B01029",
    "INFY": "NSE_EQ|INE009A01021",
    "SBIN": "NSE_EQ|INE062A01020",
    "LT": "NSE_EQ|INE018A01030",
    "AXISBANK": "NSE_EQ|INE238A01034",
    "KOTAKBANK": "NSE_EQ|INE237A01028",
    "BAJFINANCE": "NSE_EQ|INE296A01024",
    "MARUTI": "NSE_EQ|INE585B01010",
    "TITAN": "NSE_EQ|INE280A01028",
    "SUNPHARMA": "NSE_EQ|INE044A01036",
    "ITC": "NSE_EQ|INE154A01025",
    "TATASTEEL": "NSE_EQ|INE081A01020",
}

def resolve_key(sym: str) -> str:
    cleaned = sym.strip().upper()
    return INSTRUMENT_KEYS.get(cleaned, INSTRUMENT_KEYS.get(sym, sym))

@app.get("/health")
def health():
    return {
        "status": "online",
        "gateway_ip": "44.218.214.153",
        "broker": "Upstox",
        "token_available": bool(get_token())
    }

@app.get("/profile")
async def get_profile():
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(f"{UPSTOX_BASE}/user/profile", headers=get_headers())
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

@app.get("/funds")
async def get_funds():
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{UPSTOX_V3_BASE}/user/get-funds-and-margin",
            headers={**get_headers(), "Api-Version": "3.0"},
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

@app.get("/quote")
async def get_quote(symbol: str = Query("NIFTY 50")):
    key = resolve_key(symbol)
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{UPSTOX_BASE}/market-quote/quotes",
            params={"instrument_key": key},
            headers=get_headers()
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

@app.get("/option-contracts")
async def get_option_contracts(symbol: str = Query("NIFTY")):
    key = resolve_key(symbol)
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"{UPSTOX_BASE}/option/contract",
            params={"instrument_key": key},
            headers=get_headers()
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        data = resp.json().get("data", [])
        expiries = sorted(list({item["expiry"] for item in data if "expiry" in item}))
        return {"symbol": symbol, "instrument_key": key, "expiries": expiries}

@app.get("/option-chain")
async def get_option_chain(symbol: str = Query("NIFTY"), expiry_date: Optional[str] = Query(None)):
    key = resolve_key(symbol)
    async with httpx.AsyncClient(timeout=20.0) as client:
        # If expiry date not supplied, get nearest expiry
        if not expiry_date:
            c_resp = await client.get(
                f"{UPSTOX_BASE}/option/contract",
                params={"instrument_key": key},
                headers=get_headers()
            )
            if c_resp.status_code == 200:
                c_data = c_resp.json().get("data", [])
                expiries = sorted(list({item["expiry"] for item in c_data if "expiry" in item}))
                if expiries:
                    expiry_date = expiries[0]
        
        if not expiry_date:
            raise HTTPException(status_code=400, detail="Could not determine expiry date")

        resp = await client.get(
            f"{UPSTOX_BASE}/option/chain",
            params={"instrument_key": key, "expiry_date": expiry_date},
            headers=get_headers()
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        
        raw_data = resp.json().get("data", [])
        
        # Calculate summary metrics (PCR, Max Pain, ATM)
        tot_call_oi = 0
        tot_put_oi = 0
        tot_call_vol = 0
        tot_put_vol = 0
        underlying_price = 0.0

        formatted_strikes = []
        for item in raw_data:
            strike = item.get("strike_price", 0.0)
            underlying_price = item.get("underlying_spot_price", underlying_price)
            
            call_opt = item.get("call_options", {})
            put_opt = item.get("put_options", {})

            c_md = call_opt.get("market_data", {})
            p_md = put_opt.get("market_data", {})
            c_gk = call_opt.get("option_greeks", {})
            p_gk = put_opt.get("option_greeks", {})

            c_oi = c_md.get("oi", 0) or 0
            p_oi = p_md.get("oi", 0) or 0
            c_vol = c_md.get("volume", 0) or 0
            p_vol = p_md.get("volume", 0) or 0

            tot_call_oi += c_oi
            tot_put_oi += p_oi
            tot_call_vol += c_vol
            tot_put_vol += p_vol

            formatted_strikes.append({
                "strike": strike,
                "is_atm": False,
                "call_ltp": c_md.get("ltp", 0.0),
                "call_delta": c_gk.get("delta", 0.0),
                "call_gamma": c_gk.get("gamma", 0.0),
                "call_theta": c_gk.get("theta", 0.0),
                "call_vega": c_gk.get("vega", 0.0),
                "call_iv": c_gk.get("iv", 0.0),
                "call_oi": c_oi,
                "call_oi_change": c_md.get("oi_day_change", 0),
                "call_volume": c_vol,
                "put_ltp": p_md.get("ltp", 0.0),
                "put_delta": p_gk.get("delta", 0.0),
                "put_gamma": p_gk.get("gamma", 0.0),
                "put_theta": p_gk.get("theta", 0.0),
                "put_vega": p_gk.get("vega", 0.0),
                "put_iv": p_gk.get("iv", 0.0),
                "put_oi": p_oi,
                "put_oi_change": p_md.get("oi_day_change", 0),
                "put_volume": p_vol,
            })

        # Mark ATM
        if formatted_strikes and underlying_price > 0:
            formatted_strikes.sort(key=lambda s: s["strike"])
            closest = min(formatted_strikes, key=lambda s: abs(s["strike"] - underlying_price))
            closest["is_atm"] = True

        pcr = round(tot_put_oi / tot_call_oi, 2) if tot_call_oi > 0 else 1.0

        return {
            "symbol": symbol,
            "underlying_price": round(underlying_price, 2),
            "expiry_date": expiry_date,
            "pcr": pcr,
            "total_call_oi": tot_call_oi,
            "total_put_oi": tot_put_oi,
            "total_call_vol": tot_call_vol,
            "total_put_vol": tot_put_vol,
            "strikes": formatted_strikes
        }

@app.get("/candles")
async def get_candles(symbol: str = Query("NIFTY"), interval: str = Query("1minute")):
    """
    Fetches intraday candles directly from Upstox.
    interval: '1minute' or '30minute'
    """
    key = resolve_key(symbol)
    unit, value = {
        "1minute": ("minutes", "1"),
        "3minute": ("minutes", "3"),
        "5minute": ("minutes", "5"),
        "15minute": ("minutes", "15"),
        "30minute": ("minutes", "30"),
        "1hour": ("hours", "1"),
    }.get(interval, ("minutes", interval.removesuffix("minute")))
    url = f"{UPSTOX_V3_BASE}/historical-candle/intraday/{quote(key, safe='')}/{unit}/{value}"
    
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(url, headers=get_headers())
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()


@app.get("/historical-candles")
async def get_historical_candles(
    symbol: str = Query("NIFTY"),
    from_date: str = Query(..., description="YYYY-MM-DD"),
    to_date: str = Query(..., description="YYYY-MM-DD"),
    interval: str = Query("5minute"),
):
    """Fetch date-bounded V3 candles through the gateway's static IP."""
    key = resolve_key(symbol)
    unit, value = {
        "1m": ("minutes", "1"),
        "3m": ("minutes", "3"),
        "5m": ("minutes", "5"),
        "15m": ("minutes", "15"),
        "30m": ("minutes", "30"),
        "1h": ("hours", "1"),
        "1d": ("days", "1"),
    }.get(interval, ("minutes", interval.removesuffix("minute")))
    url = (
        f"{UPSTOX_V3_BASE}/historical-candle/{quote(key, safe='')}/"
        f"{unit}/{value}/{to_date}/{from_date}"
    )
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=get_headers())
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()

# ----------------- WEBHOOKS -----------------

@app.post("/webhook/upstox/order-update")
@app.post("/webhook/order-update")
async def order_update_webhook(request: Request):
    """
    Postback URL: Upstox pushes real-time order updates here.
    """
    try:
        body = await request.json()
    except Exception:
        body = await request.body()
        body = body.decode(errors="ignore")

    logger.info(f"Received Upstox Order Update: {body}")
    log_webhook_event("ORDER_UPDATE", body)
    return {"status": "success", "message": "Order update received"}

@app.post("/webhook/upstox/token")
@app.post("/webhook/token")
async def token_notifier_webhook(request: Request):
    """
    Notifier Webhook: Upstox pushes new access tokens here.
    """
    try:
        body = await request.json()
    except Exception:
        body = await request.body()
        body = body.decode(errors="ignore")

    logger.info(f"Received Upstox Token Notifier: {body}")
    log_webhook_event("TOKEN_NOTIFICATION", body)

    # If body contains token
    if isinstance(body, dict):
        new_token = body.get("access_token") or body.get("token") or body.get("data", {}).get("access_token")
        if new_token:
            save_token(new_token)
            logger.info("Successfully updated Upstox Access Token from Webhook!")

    return {"status": "success", "message": "Token notification received"}

@app.get("/webhook/logs")
def get_webhook_logs():
    """View recent webhook events received by EC2."""
    if os.path.exists(WEBHOOK_LOG_FILE):
        try:
            with open(WEBHOOK_LOG_FILE, "r") as f:
                return json.load(f)
        except Exception as e:
            return {"error": str(e)}
    return []

@app.get("/api/upstox/callback")
@app.get("/upstox/callback")
async def oauth_callback(code: Optional[str] = Query(None)):
    """
    Redirect URL: When user logs in via Upstox OAuth, Upstox redirects here with ?code=...
    """
    logger.info(f"Received OAuth Callback code: {code}")
    log_webhook_event("OAUTH_CALLBACK", {"code": code})
    return {
        "status": "success",
        "message": "StockLab received OAuth authorization code successfully!",
        "code": code
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8088)

