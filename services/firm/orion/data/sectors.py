"""Sector of each symbol, for the risk gate's sector exposure cap.

OpenAlgo does not expose sector classification, so this is a static map of
NSE large caps. A symbol not listed is treated as its own sector (the cap
then never groups it with others).
"""

SECTORS: dict[str, str] = {
    "RELIANCE": "energy", "NTPC": "power", "POWERGRID": "power",
    "HDFCBANK": "banks", "ICICIBANK": "banks", "SBIN": "banks", "KOTAKBANK": "banks", "AXISBANK": "banks",
    "BAJFINANCE": "financials",
    "INFY": "it", "TCS": "it",
    "BHARTIARTL": "telecom",
    "ITC": "fmcg", "HINDUNILVR": "fmcg",
    "LT": "infrastructure", "ULTRACEMCO": "cement",
    "MARUTI": "auto", "M&M": "auto",
    "SUNPHARMA": "pharma", "TITAN": "consumer",
    "HCLTECH": "it", "WIPRO": "it", "TECHM": "it",
    "ASIANPAINT": "consumer", "TRENT": "consumer", "TATACONSUM": "fmcg", "NESTLEIND": "fmcg", "BRITANNIA": "fmcg",
    "BAJAJFINSV": "financials", "SHRIRAMFIN": "financials", "SBILIFE": "insurance", "HDFCLIFE": "insurance",
    "INDUSINDBK": "banks",
    "ADANIENT": "infrastructure", "ADANIPORTS": "infrastructure", "BEL": "defence",
    "ONGC": "energy", "BPCL": "energy", "COALINDIA": "energy",
    "JSWSTEEL": "metals", "TATASTEEL": "metals", "HINDALCO": "metals", "GRASIM": "cement",
    "CIPLA": "pharma", "DRREDDY": "pharma", "DIVISLAB": "pharma", "APOLLOHOSP": "healthcare",
    "EICHERMOT": "auto", "HEROMOTOCO": "auto", "BAJAJ-AUTO": "auto",
}


def sector_of(symbol: str) -> str:
    return SECTORS.get(symbol, f"other:{symbol}")
