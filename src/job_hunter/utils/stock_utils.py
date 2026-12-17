"""One year of weekly closing prices from Yahoo Finance's chart endpoint (only the ticker is sent)."""
import json
from datetime import datetime, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=1y&interval=1wk"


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
    """Raises urllib.error.HTTPError for an unknown ticker (404) or a refusal."""
    request = Request(CHART.format(quote(ticker)), headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=20) as r:
        return parse(json.load(r), ticker)
