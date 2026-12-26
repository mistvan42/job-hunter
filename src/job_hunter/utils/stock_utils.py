"""One year of weekly closing prices from Yahoo Finance's chart endpoint (only the ticker is sent)."""
import json
import time
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=1y&interval=1wk"
RETRY_WAITS_S = (2, 8)  # before each further try of a request that failed in a passing way


class StockUnavailable(Exception):
    """Yahoo could not be reached or could not answer for now; a later try may work."""


def parse(chart: dict, ticker: str) -> dict:
    result = chart["chart"]["result"][0]
    meta = result["meta"]
    closes = result["indicators"]["quote"][0]["close"]
    points = [[datetime.fromtimestamp(t, timezone.utc).date().isoformat(), round(c, 2)]
              for t, c in zip(result["timestamp"], closes) if c is not None]
    return {"ticker": ticker, "name": meta.get("longName") or meta.get("shortName"), "currency": meta["currency"],
            "exchange": meta.get("fullExchangeName"), "points": points, "change": round(points[-1][1] / points[0][1] - 1, 4),
            "high": meta.get("fiftyTwoWeekHigh"), "low": meta.get("fiftyTwoWeekLow")}


def fetch(ticker: str) -> dict:
    """Blocks while it waits and retries. Raises StockUnavailable if the passing failure outlasts the retries,
    urllib.error.HTTPError for a refusal that would repeat (404: unknown ticker)."""
    request = Request(CHART.format(quote(ticker)), headers={"User-Agent": "Mozilla/5.0"})
    for wait in (*RETRY_WAITS_S, None):
        try:
            with urlopen(request, timeout=20) as r:
                return parse(json.load(r), ticker)
        except (OSError, HTTPException) as e:  # OSError covers HTTP errors, timeouts and dropped connections
            if isinstance(e, HTTPError) and e.code != 429 and e.code < 500:
                raise
            if wait is None:
                raise StockUnavailable(str(e)) from e
            time.sleep(wait)
