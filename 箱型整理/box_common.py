"""單檔分析頁與全市場掃描頁共用的載入、下載與快取工具。"""
import importlib.util
import io
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import pandas as pd
import streamlit as st

LOADED_AT = time.time()  # 給 refresh_local_modules() 判斷檔案是否在載入後改過

HERE = Path(__file__).resolve().parent
ANALYZER_PATH = HERE / "python box_n2_analyzer_v2.py"
CACHE_DIR = HERE / "scan_cache"

STOCK_INTERVALS = {  # 顯示名稱: (yfinance interval, 下載期間)
    "日K": ("1d", "2y"),
    "60分K": ("60m", "730d"),
    "15分K": ("15m", "60d"),
    "5分K": ("5m", "60d"),
}

# 實際行情預設（18 檔台股回測，箱型成立率約 8% → 22%）
LIVE_LOOKBACK = 35
LIVE_MIN_TOUCH_GAP = 2

TWSE_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
ISIN_URL = "https://isin.twse.com.tw/isin/C_public.jsp?strMode={}"


# ---------------------------------------------------------------- 分析程式 ----
@st.cache_resource
def _load_analyzer(mtime: float):
    name = "box_n2_analyzer_v2"
    spec = importlib.util.spec_from_file_location(name, ANALYZER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_analyzer():
    """依檔案修改時間快取；分析程式改過會自動重新載入。"""
    return _load_analyzer(ANALYZER_PATH.stat().st_mtime)


def tw_tick_size(price: float) -> float:
    """台股升降單位。"""
    for limit, tick in ((10, 0.01), (50, 0.05), (100, 0.1), (500, 0.5), (1000, 1.0)):
        if price < limit:
            return tick
    return 5.0


# ---------------------------------------------------------------- 進場判斷 ----
ENTRY_RETEST = "✅ 可進場（回測守住）"
ENTRY_EARLY = "✅ 可進場（突破初期）"
ENTRY_EXTENDED = "⏳ 已漲離，等回測"
ENTRY_NEAR = "👀 接近門檻，等突破"
DEFAULT_ENTRY_MAX_ATR = 1.0
_PRE_BREAKOUT = {"IN_BOX", "AT_THRESHOLD", "TEST_ONLY", "BOX_BREAKOUT_WAIT_N2",
                 "BREAKOUT_CANDIDATE", "RETEST_WATCH"}


def _is_true(value) -> bool:
    """True／numpy.bool_ True／讀回 CSV 後的字串 "True" 都算；NaN、None、"False" 不算。"""
    return str(value) == "True"


def classify_entry(decision: str, status: str, box_valid, retest_held,
                   distance_atr, max_atr: float = DEFAULT_ENTRY_MAX_ATR) -> str:
    """依決策與「收盤離聯合門檻幾個 ATR」判斷現在能不能照規則進場。

    PASS 且離門檻 ≤ max_atr → 可進場（有回測守住另外標示）；PASS 但更遠 → 已漲離。
    箱型成立、尚未突破、在門檻下方 max_atr 以內 → 接近門檻。其餘回傳空字串。
    """
    try:
        distance = float(distance_atr)
    except (TypeError, ValueError):
        return ""
    if distance != distance:  # NaN
        return ""
    if decision == "PASS":
        if distance <= max_atr:
            return ENTRY_RETEST if _is_true(retest_held) else ENTRY_EARLY
        return ENTRY_EXTENDED
    if _is_true(box_valid):
        if status in _PRE_BREAKOUT and -max_atr <= distance < 0:
            return ENTRY_NEAR
    return ""


def entry_plan(result) -> Dict[str, Optional[float]]:
    """從 AnalysisResult 算出進場相關數字：距門檻(ATR)、停損、風險%、目標、報酬風險比。"""
    close, atr = result.latest_close, result.latest_atr
    distance_atr = (close - result.combined_barrier) / atr if atr and atr > 0 else None
    stop = result.aggressive_stop_reference
    targets = [t for t in (result.square_after_next, result.measured_box_target) if t > close]
    target = min(targets) if targets else None
    risk = close - stop
    return {
        "distance_atr": distance_atr,
        "stop": stop,
        "risk_pct": risk / close * 100.0 if close > 0 else None,
        "target": target,
        "reward_risk": (target - close) / risk if target is not None and risk > 0 else None,
    }


# ---------------------------------------------------------------- 單檔 ----
@st.cache_data
def read_csv_bytes(data: bytes) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "utf-8", "cp950"):
        try:
            return pd.read_csv(io.BytesIO(data), encoding=encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("無法辨識 CSV 編碼（已嘗試 UTF-8 與 Big5/cp950）")


def _to_ohlcv(history: pd.DataFrame) -> pd.DataFrame:
    """yfinance 的 DataFrame（索引為日期）→ date/open/high/low/close/volume。"""
    history = history.reset_index()
    dates = pd.to_datetime(history.iloc[:, 0])
    if dates.dt.tz is not None:  # 轉成台北當地時間、去掉時區
        dates = dates.dt.tz_convert("Asia/Taipei").dt.tz_localize(None)
    frame = pd.DataFrame({
        "date": dates.to_numpy(), "open": history["Open"].to_numpy(),
        "high": history["High"].to_numpy(), "low": history["Low"].to_numpy(),
        "close": history["Close"].to_numpy(), "volume": history["Volume"].to_numpy(),
    })
    return frame.dropna(subset=["high", "low", "close"]).reset_index(drop=True)


@st.cache_data(ttl=600, show_spinner="從 Yahoo Finance 下載行情中…")
def fetch_stock(code: str, interval: str, period: str):
    """輸入 2330 會依序嘗試 2330.TW（上市）、2330.TWO（上櫃）；含「.」則原樣使用。"""
    import yfinance as yf

    code = code.strip().upper()
    candidates = [code] if "." in code else [code + ".TW", code + ".TWO"]
    for symbol in candidates:
        history = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=False)
        if history is None or history.empty:
            continue
        return symbol, _to_ohlcv(history)
    return None, None


# ---------------------------------------------------------------- 全市場 ----
def _is_common_stock(code: str) -> bool:
    return re.fullmatch(r"[1-9]\d{3}", code) is not None


def _is_etf(code: str) -> bool:
    return re.fullmatch(r"00\d{2,4}[A-Z]?", code) is not None


def _universe_row(code: str, name: str, market: str) -> Optional[dict]:
    code = str(code).strip()
    if _is_common_stock(code):
        kind = "股票"
    elif _is_etf(code):
        kind = "ETF"
    else:
        return None  # 權證、特別股、債券等
    return {"代號": code, "名稱": str(name).strip(), "市場": market, "類別": kind,
            "yahoo": code + (".TW" if market == "上市" else ".TWO")}


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _openapi_rows(market: str) -> List[dict]:
    """主要來源：交易所 OpenAPI 的當日收盤清單。暫時性錯誤會再試一次。"""
    import requests

    url, code_key, name_key = {"上市": (TWSE_URL, "Code", "Name"),
                               "上櫃": (TPEX_URL, "SecuritiesCompanyCode", "CompanyName")}[market]
    for attempt in range(2):
        try:
            response = requests.get(url, timeout=20)
            response.raise_for_status()
            rows = [_universe_row(item.get(code_key, ""), item.get(name_key, ""), market)
                    for item in response.json()]
            break
        except (requests.RequestException, ValueError):
            if attempt:
                raise
            time.sleep(2)
    rows = [row for row in rows if row]
    if not rows:
        raise ValueError("清單是空的")
    return rows


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _isin_rows(market: str) -> List[dict]:
    """備援來源：證交所 ISIN 網站的證券編碼清單（和櫃買中心是不同主機）。"""
    import html
    import requests

    response = requests.get(ISIN_URL.format({"上市": 2, "上櫃": 4}[market]), timeout=40)
    response.raise_for_status()
    pairs = re.findall(r"<td[^>]*>\s*([0-9A-Z]{4,7})\u3000+([^<]+?)\s*</td>",
                       response.content.decode("cp950", "replace"))
    rows = [row for row in (_universe_row(code, html.unescape(name), market) for code, name in pairs) if row]
    if not rows:
        raise ValueError("清單是空的")
    return rows


@st.cache_data(ttl=600, show_spinner="下載上市櫃股票清單中…")
def fetch_universe() -> pd.DataFrame:
    """上市櫃清單 → 代號、名稱、市場、Yahoo 代號、類別。

    每個市場先用 OpenAPI，失敗改用 ISIN 清單；只有一個市場完全抓不到時，仍回傳另一個市場。
    用到備援或缺市場時，說明放在 attrs["notes"]，由頁面顯示。兩個市場都失敗才丟出例外。
    """
    rows, notes, errors = [], [], []
    for market in ("上市", "上櫃"):
        try:
            rows += _openapi_rows(market)
            continue
        except Exception as error:  # noqa: BLE001 — 任何失敗都改走備援
            first = error
        try:
            rows += _isin_rows(market)
            notes.append("{}的 OpenAPI 暫時連不上，股票清單已改用證交所 ISIN 資料，不影響掃描。".format(market))
        except Exception as error:  # noqa: BLE001
            errors.append("{}：{}；備援也失敗：{}".format(market, first, error))
            notes.append("{}股票清單抓不到，這次掃描不含{}股票，請稍後再試。".format(market, market))
    if not rows:
        raise RuntimeError("；".join(errors))
    table = pd.DataFrame(rows).drop_duplicates("代號").reset_index(drop=True)
    table.attrs["notes"] = notes
    return table


def _cache_path(day: str) -> Path:
    return CACHE_DIR / "daily_{}.parquet".format(day)


def load_price_cache(day: Optional[str] = None) -> Dict[str, pd.DataFrame]:
    """讀取當天的行情快取（parquet，長表格：symbol + OHLCV）。"""
    path = _cache_path(day or datetime.now().strftime("%Y%m%d"))
    if not path.exists():
        return {}
    table = pd.read_parquet(path)
    return {symbol: group.drop(columns="symbol").reset_index(drop=True)
            for symbol, group in table.groupby("symbol", sort=False)}


def save_price_cache(prices: Dict[str, pd.DataFrame], day: Optional[str] = None) -> None:
    CACHE_DIR.mkdir(exist_ok=True)
    day = day or datetime.now().strftime("%Y%m%d")
    if prices:
        table = pd.concat([frame.assign(symbol=symbol) for symbol, frame in prices.items()],
                          ignore_index=True)
        table.to_parquet(_cache_path(day), index=False)
    cutoff = "daily_{}".format((pd.Timestamp(day) - pd.Timedelta(days=3)).strftime("%Y%m%d"))
    for old in CACHE_DIR.glob("daily_*.parquet"):  # 只保留最近 3 天
        if old.name < cutoff:
            old.unlink()


def download_daily(symbols: Iterable[str], period: str = "1y", batch_size: int = 100,
                   progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, pd.DataFrame]:
    """分批下載日 K；回傳 {yahoo 代號: OHLCV}。下載失敗或無資料的代號不會出現在結果中。"""
    import yfinance as yf

    symbols = list(symbols)
    result: Dict[str, pd.DataFrame] = {}
    for start in range(0, len(symbols), batch_size):
        batch = symbols[start:start + batch_size]
        data = None
        for attempt in range(3):
            try:
                data = yf.download(batch, period=period, interval="1d", group_by="ticker",
                                   auto_adjust=False, threads=True, progress=False)
                break
            except Exception:  # noqa: BLE001 — 限流或網路錯誤，稍候重試
                time.sleep(5 * (attempt + 1))
        if data is not None and not data.empty:
            for symbol in batch:
                if isinstance(data.columns, pd.MultiIndex):
                    if symbol not in data.columns.get_level_values(0):
                        continue
                    history = data[symbol]
                else:
                    history = data
                frame = _to_ohlcv(history)
                if len(frame):
                    result[symbol] = frame
        if progress:
            progress(min(start + batch_size, len(symbols)), len(symbols))
    return result


def ensure_prices(symbols: List[str],
                  progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, pd.DataFrame]:
    """今天已下載過的直接用硬碟快取，只補抓缺少的代號。"""
    prices = load_price_cache()
    missing = [symbol for symbol in symbols if symbol not in prices]
    if missing:
        prices.update(download_daily(missing, progress=progress))
        save_price_cache(prices)
    elif progress:
        progress(len(symbols), len(symbols))
    return prices
