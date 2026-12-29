"""資料抓取：Yahoo Finance（財報、股價）、FinMind（台股每日本益比）、證交所 OpenAPI（ETF）。

只負責抓，不做任何估值判斷。抓不到就回傳空表，由上層顯示「不確定」。
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pandas as pd
import requests
import yfinance as yf

# 試探 .TW／.TWO 時的 404 是預期行為，不必洗版
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

INFO_KEYS = [
    "longName", "shortName", "sector", "industry", "currency", "financialCurrency",
    "marketCap", "currentPrice", "forwardEps", "trailingEps", "pegRatio",
    "trailingPegRatio", "dividendYield", "longBusinessSummary",
]


class DataError(Exception):
    """找不到代號，或來源沒有回應。"""


def candidates(symbol: str) -> list[str]:
    """台股代號先試上市 (.TW)，再試上櫃 (.TWO)；其他代號照原樣。"""
    s = symbol.strip().upper()
    if re.fullmatch(r"\d{4,6}[A-Z]?", s):
        return [s + ".TW", s + ".TWO"]
    return [s]


def _safe(fn, default):
    try:
        out = fn()
        return default if out is None else out
    except Exception:
        return default


def fetch_company(symbol: str) -> dict:
    if not symbol.strip():
        raise DataError("請輸入股票代號")
    ticker = info = None
    for cand in candidates(symbol):
        t = yf.Ticker(cand)
        i = _safe(lambda: t.info, {})
        if i.get("marketCap") and i.get("currentPrice"):
            ticker, info, symbol = t, i, cand
            break
    if ticker is None:
        raise DataError(f"Yahoo 查不到 {symbol} 的市值與股價（代號錯誤、已下市，或來源暫時沒有回應）")

    empty = pd.DataFrame()
    jobs = {
        "inc_a": lambda: ticker.income_stmt,
        "bs_a": lambda: ticker.balance_sheet,
        "cf_a": lambda: ticker.cashflow,
        "inc_q": lambda: ticker.quarterly_income_stmt,
        "bs_q": lambda: ticker.quarterly_balance_sheet,
        "cf_q": lambda: ticker.quarterly_cashflow,
    }
    out = {k: _safe(fn, empty) for k, fn in jobs.items()}

    # auto_adjust=False 的 Close 只還原分割、不還原股利，才能乘股數得到市值
    hist = _safe(lambda: ticker.history(period="6y", interval="1mo", auto_adjust=False), empty)
    out["price"] = _naive(hist["Close"].dropna()) if "Close" in hist else pd.Series(dtype=float)

    cur, fin = info.get("currency"), info.get("financialCurrency")
    out["fx"] = None  # 每 1 單位股價幣別可換多少財報幣別
    if cur and fin and cur != fin:
        fx = _safe(lambda: yf.Ticker(f"{cur}{fin}=X").history(period="6y", interval="1mo"), empty)
        out["fx"] = _naive(fx["Close"].dropna()) if "Close" in fx else pd.Series(dtype=float)

    out["per"] = fetch_finmind_per(symbol) if symbol.endswith((".TW", ".TWO")) else empty
    out["info"] = {k: info.get(k) for k in INFO_KEYS}
    out["symbol"] = symbol
    out["fetched"] = date.today().isoformat()
    return out


def _naive(s: pd.Series) -> pd.Series:
    s = s.copy()
    s.index = pd.DatetimeIndex(s.index).tz_localize(None)
    return s


def fetch_many(symbols: list[str]) -> dict:
    """平行抓同業。回傳 {輸入代號: 資料或 DataError}。"""
    def one(s):
        try:
            return fetch_company(s)
        except Exception as e:  # 單一同業失敗不影響其他家
            return e if isinstance(e, DataError) else DataError(f"{s} 抓取失敗：{e}")
    with ThreadPoolExecutor(max_workers=4) as ex:
        return dict(zip(symbols, ex.map(one, symbols)))


def fetch_finmind_per(symbol: str, years: int = 10) -> pd.DataFrame:
    start = (date.today() - timedelta(days=365 * years)).isoformat()
    try:
        r = requests.get(
            "https://api.finmindtrade.com/api/v4/data",
            params={"dataset": "TaiwanStockPER", "data_id": symbol.split(".")[0], "start_date": start},
            timeout=30,
        )
        rows = r.json().get("data", [])
    except (requests.RequestException, ValueError):
        return pd.DataFrame()
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date")[["PER", "PBR", "dividend_yield"]].astype(float)
    # 證交所以 0 表示虧損或無資料，不能當成「本益比 0 倍」
    return df.where(df > 0)


def fetch_etfs() -> pd.DataFrame:
    base = "https://openapi.twse.com.tw/v1/"
    try:
        funds = requests.get(base + "opendata/t187ap47_L", timeout=30).json()
        quotes = requests.get(base + "exchangeReport/STOCK_DAY_ALL", timeout=30).json()
    except (requests.RequestException, ValueError) as e:
        raise DataError(f"證交所 OpenAPI 沒有回應：{e}")
    df = pd.DataFrame(funds)
    px = pd.DataFrame(quotes)[["Code", "ClosingPrice", "Date"]]
    df = df.merge(px, left_on="基金代號", right_on="Code", how="left")
    out = pd.DataFrame({
        "代號": df["基金代號"], "名稱": df["基金簡稱"], "全名": df["基金中文名稱"],
        "官方類型": df["基金類型"], "追蹤指數": df["標的指數/追蹤指數名稱"],
        "含國外成分": df["是否包含國外成分股"], "上市日期": df["上市日期"].map(roc_date),
        "收盤價": pd.to_numeric(df["ClosingPrice"], errors="coerce"),
        "單位數": pd.to_numeric(df["發行單位數/轉換數"], errors="coerce"),
    })
    out["估計規模(億)"] = out["收盤價"] * out["單位數"] / 1e8
    out.attrs["list_date"] = roc_date(df["出表日期"].iloc[0])
    out.attrs["price_date"] = roc_date(px["Date"].iloc[0])
    return out


def roc_date(s) -> str | None:
    """1151228 -> 2026-12-28"""
    m = re.fullmatch(r"(\d{2,3})(\d{2})(\d{2})", str(s).strip())
    return f"{int(m[1]) + 1911}-{m[2]}-{m[3]}" if m else None
