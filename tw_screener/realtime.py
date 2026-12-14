"""盤中即時報價：Yahoo 財經或永豐 Shioaji，回傳今天這根日 K，可併入歷史資料重算突破。

- Yahoo：免金鑰，台股報價可能有延遲。
- Shioaji：需要永豐證券的 API Key 與 Secret Key（只取行情，不需要憑證、不會下單）。
"""
import datetime as dt

import pandas as pd

from . import datasource as ds
COLS = ["open", "high", "low", "close", "volume", "prev_close", "time"]


def market_open(now=None):
    now = now or dt.datetime.now()
    return now.weekday() < 5 and dt.time(9, 0) <= now.time() <= dt.time(13, 30)


def yahoo_today(codes):
    """回傳 DataFrame（index=代號），只保留日期是今天的 K 棒；成交量單位：股。"""
    import yfinance as yf
    if not codes:
        return pd.DataFrame(columns=COLS)
    sym = {ds.yahoo_symbol(c): c for c in codes}
    raw = yf.download(list(sym), period="5d", interval="1d", group_by="ticker",
                      auto_adjust=False, progress=False, threads=True)
    rows = {}
    today = dt.date.today()
    for s, code in sym.items():
        try:
            d = raw[s] if len(sym) > 1 else raw
            d = d.dropna(subset=["Close"])
            if d.empty or d.index[-1].date() != today:
                continue
            last = d.iloc[-1]
            prev = d["Close"].iloc[-2] if len(d) > 1 else None
            rows[code] = {"open": last["Open"], "high": last["High"], "low": last["Low"],
                          "close": last["Close"], "volume": last["Volume"], "prev_close": prev,
                          "time": dt.datetime.now()}
        except KeyError:
            continue
    return pd.DataFrame.from_dict(rows, orient="index", columns=COLS)


def shioaji_login(api_key, secret_key, simulation=False):
    """登入 Shioaji 並下載商品檔。回傳 api 物件。"""
    import shioaji as sj
    api = sj.Shioaji(simulation=simulation)
    api.login(api_key=api_key, secret_key=secret_key, subscribe_trade=False)
    try:
        api.Contracts.Stocks["2330"]
    except Exception:
        api.fetch_contracts(contract_download=True)
    return api


def shioaji_today(api, codes):
    """用 snapshots 取今天的開高低收量；成交量 total_volume 是張，轉成股。"""
    contracts = []
    for c in codes:
        try:
            k = api.Contracts.Stocks[c]
            if k is not None:
                contracts.append(k)
        except Exception:
            continue
    if not contracts:
        return pd.DataFrame(columns=COLS)
    rows = {}
    for s in api.snapshots(contracts):
        if not s.close:
            continue
        ts = pd.to_datetime(s.ts, unit="ns")  # Shioaji 的 ts 已是台灣當地時間
        if ts.date() != dt.date.today():
            continue
        rows[s.code] = {"open": s.open, "high": s.high, "low": s.low, "close": s.close,
                        "volume": s.total_volume * 1000, "prev_close": s.close - s.change_price,
                        "time": ts.to_pydatetime()}
    return pd.DataFrame.from_dict(rows, orient="index", columns=COLS)


def merge_today(px, bar):
    """把今天這根 K 棒併入歷史日 K：同一天就取代，較新就附加。"""
    if px is None or px.empty or bar is None:
        return px
    today = pd.Timestamp(dt.date.today())
    row = pd.DataFrame([{"date": today, "open": bar["open"], "high": bar["high"], "low": bar["low"],
                         "close": bar["close"], "volume": bar["volume"]}])
    px = px[px["date"] < today]
    return pd.concat([px, row], ignore_index=True)
