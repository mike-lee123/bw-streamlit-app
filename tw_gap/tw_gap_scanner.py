"""
tw_gap_scanner.py
掃描全體上市櫃股票，找出符合「首缺口回檔轉強」條件的股票。

分兩段，避免對一千多檔都下載 5 分 K：
  1. 日線初篩：證交所／櫃買中心清單 → 成交值與股價門檻 → 批次下載日 K →
     用 tw_gap_reclaim_v2 的日線狀態找出「日線偏多、首個向上缺口尚未回補」的股票。
  2. 盤中確認：只對候選股下載最近幾天的 5 分 K，跑同一套 analyze，
     得到每天的觀察狀態（回檔轉強／回檔待確認／尚未見回檔…）。

命令列：
  python .\\tw_gap_scanner.py
  python .\\tw_gap_scanner.py --min-value 2 --days 10 --no-otc
輸出 scan_watchlist.csv（日線候選）與 scan_signals.csv（盤中結果）。
"""
from __future__ import annotations

import argparse
import json
import re
import time as clock
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable, Optional

import pandas as pd

from . import tw_data_convert as conv
from . import tw_gap_reclaim_v2 as gap
TWSE_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TPEX_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
STATUS_ORDER = ["回檔轉強", "回檔待確認", "尚未見回檔"]

Progress = Optional[Callable[[float, str], None]]


@dataclass
class ScanSettings:
    min_value_e8: float = 1.0          # 前一日成交值下限，單位億元
    min_price: float = 10.0
    include_otc: bool = True
    ma_days: int = 20
    confirmation_bars: int = 2
    compare_time: object = gap.time(10, 30)
    recent_days: int = 5               # 盤中確認看最近幾個交易日
    include_no_gap: bool = False       # 日線偏多但還沒有首缺口的也列入（等開盤跳空）
    fill_quiet: bool = False           # 用前一根收盤價補上無成交的 5 分 K


# ---------------------------------------------------------------- 清單

def _get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _num(value) -> float:
    try:
        return float(str(value).replace(",", "").replace("+", "").strip())
    except ValueError:
        return 0.0


def stock_universe(include_otc: bool = True) -> pd.DataFrame:
    """普通股清單（四碼、非 0 開頭，排除 ETF、權證、特別股）。"""
    rows = []
    for item in _get_json(TWSE_URL):
        rows.append(("上市", item.get("Code", ""), item.get("Name", ""),
                     _num(item.get("ClosingPrice")), _num(item.get("TradeValue"))))
    if include_otc:
        for item in _get_json(TPEX_URL):
            rows.append(("上櫃", item.get("SecuritiesCompanyCode", ""), item.get("CompanyName", ""),
                         _num(item.get("Close")), _num(item.get("TransactionAmount"))))
    df = pd.DataFrame(rows, columns=["市場", "代號", "名稱", "清單收盤", "成交值"])
    df["代號"] = df["代號"].str.strip()
    df = df[df["代號"].str.fullmatch(r"[1-9]\d{3}")].drop_duplicates("代號")
    df["yahoo"] = df["代號"] + df["市場"].map({"上市": ".TW", "上櫃": ".TWO"})
    df["成交值億"] = (df["成交值"] / 1e8).round(2)
    return df.drop(columns="成交值").reset_index(drop=True)


# ---------------------------------------------------------------- 下載

def _split(frame: pd.DataFrame, tickers: list[str]) -> dict[str, pd.DataFrame]:
    out = {}
    if frame is None or frame.empty:
        return out
    multi = isinstance(frame.columns, pd.MultiIndex)
    for t in tickers:
        try:
            df = frame[t] if multi else frame
        except KeyError:
            continue
        df = df.rename(columns=str.lower).dropna(how="all")
        if df.empty or "close" not in df:
            continue
        idx = df.index
        if idx.tz is not None:
            idx = idx.tz_convert(conv.TZ).tz_localize(None)
        out[t] = df.set_axis(idx)
    return out


def batch_download(tickers: list[str], *, period: str, interval: str, chunk: int = 120,
                   progress: Progress = None, start: float = 0.0, span: float = 1.0,
                   label: str = "下載") -> dict[str, pd.DataFrame]:
    import yfinance as yf
    result: dict[str, pd.DataFrame] = {}
    groups = [tickers[i:i + chunk] for i in range(0, len(tickers), chunk)]
    for n, group in enumerate(groups, 1):
        for attempt in range(3):
            try:
                frame = yf.download(group, period=period, interval=interval, group_by="ticker",
                                    auto_adjust=False, actions=False, threads=True, progress=False)
                result.update(_split(frame, group))
                break
            except Exception:              # 網路或限流，稍等再試
                clock.sleep(3 * (attempt + 1))
        if progress:
            progress(start + span * n / len(groups), f"{label} {min(n * chunk, len(tickers))}/{len(tickers)}")
    return result


def to_bars(df: pd.DataFrame, *, daily: bool) -> list[gap.Bar]:
    bars = []
    for row in df.itertuples():
        at = row.Index.to_pydatetime()
        if daily:
            at = datetime.combine(at.date(), gap.SESSION_CLOSE)
        bars.append(gap.Bar(at, float(row.open), float(row.high), float(row.low), float(row.close)))
    return bars


# ---------------------------------------------------------------- 第一段：日線

def _qualifies(state: gap.DailyState, include_no_gap: bool) -> bool:
    if state.trend != gap.UP:
        return False
    g = state.first_gap
    if g is None:
        return include_no_gap
    return g.direction == gap.UP and g.filled_on is None


def daily_screen(universe: pd.DataFrame, daily_map: dict[str, pd.DataFrame],
                 settings: ScanSettings) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """回傳 (候選清單, 整理後的日 K)。候選：最近 recent_days 個交易日或下一個交易日符合條件。"""
    rows, cleaned = [], {}
    for item in universe.itertuples():
        raw = daily_map.get(item.yahoo)
        if raw is None or len(raw) < settings.ma_days + 5:
            continue
        df = conv.clean_ohlc(raw)
        df.index = df.index.normalize()
        df, _, _ = conv.drop_unfinished_today(df, None)
        if len(df) < settings.ma_days + 5:
            continue
        states = gap.build_daily_states(to_bars(df, daily=True), settings.ma_days)
        window = states[-(settings.recent_days + 1):]       # 最近幾個交易日的盤前狀態 + 下一交易日
        if not any(_qualifies(s, settings.include_no_gap) for s in window):
            continue
        cleaned[item.yahoo] = df
        nxt = states[-1]
        g = nxt.first_gap
        last_close = float(df["close"].iloc[-1])
        edge = g.edge if g is not None else None
        rows.append({
            "代號": item.代號, "名稱": item.名稱, "市場": item.市場, "yahoo": item.yahoo,
            "最新日K": df.index[-1].date().isoformat(), "收盤": last_close,
            "成交值億": item.成交值億,
            "下一交易日適用": "是" if _qualifies(nxt, settings.include_no_gap) else "否（近日曾符合）",
            "日線方向": nxt.trend, "波段起點": nxt.wave_start,
            f"MA{settings.ma_days}": round(nxt.average, 2) if nxt.average else None,
            "首缺口日期": g.day if g is not None else None,
            "首缺口下緣": edge if g is not None and g.direction == gap.UP else None,
            "缺口已回補": (g.filled_on.isoformat() if g is not None and g.filled_on else "否") if g else None,
            "距缺口緣%": round((last_close / edge - 1) * 100, 2) if edge else None,
            "ATR14": round(nxt.atr, 2) if nxt.atr else None,
        })
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["下一交易日適用", "距缺口緣%"], ascending=[True, True]).reset_index(drop=True)
    return out, cleaned


# ---------------------------------------------------------------- 第二段：盤中

def intraday_confirm(watch: pd.DataFrame, daily_clean: dict[str, pd.DataFrame],
                     intraday_map: dict[str, pd.DataFrame], settings: ScanSettings) -> pd.DataFrame:
    rows = []
    for item in watch.itertuples():
        raw = intraday_map.get(item.yahoo)
        daily = daily_clean.get(item.yahoo)
        if raw is None or daily is None:
            continue
        five = conv.to_five_minutes(conv.clean_ohlc(raw), label="open")
        if five.empty:
            continue
        five, _ = conv.fill_close_auction(five, daily)
        if settings.fill_quiet:
            five = conv.fill_quiet_bars(five)
        result = gap.analyze(to_bars(daily, daily=True), to_bars(five, daily=False), symbol=item.代號,
                             ma_days=settings.ma_days, confirmation_bars=settings.confirmation_bars,
                             compare_time=settings.compare_time)
        if not result:
            continue
        signals = [r for r in result if r["訊號確認時間"] is not None]
        latest = result[-1]
        last_sig = signals[-1] if signals else None
        last_px = float(five["close"].iloc[-1])
        edge = latest["首缺口下緣"]
        rows.append({
            "代號": item.代號, "名稱": item.名稱, "市場": item.市場, "yahoo": item.yahoo,
            "最新交易日": latest["交易日"], "今日狀態": latest["觀察狀態"],
            "最新價": last_px, "最後一根": latest["最後一根已收分K"],
            "09:30基準": latest["09:30基準"], "最新價相對基準": latest["最新價相對基準"],
            "首缺口下緣": edge, "距缺口緣%": round((last_px / edge - 1) * 100, 2) if edge else None,
            "缺口狀態": latest["缺口狀態"], "缺口來源": latest["缺口來源"],
            f"近{settings.recent_days}日訊號數": len(signals),
            "最近訊號日": last_sig["交易日"] if last_sig else None,
            "訊號時間": last_sig["訊號確認時間"].strftime("%H:%M") if last_sig else None,
            "訊號價": last_sig["訊號收盤價"] if last_sig else None,
            "訊號後當日缺口回補": last_sig["訊號後當日缺口回補"] if last_sig else None,
            "訊號後60分報酬%": last_sig["訊號後60分報酬%"] if last_sig else None,
            "訊號距前波低點ATR倍數": last_sig["訊號距前波低點ATR倍數"] if last_sig else None,
            "成交值億": item.成交值億,
        })
    out = pd.DataFrame(rows).round(2)
    if not out.empty:
        rank = {s: i for i, s in enumerate(STATUS_ORDER)}
        out["_r"] = out["今日狀態"].map(rank).fillna(len(rank))
        out["_s"] = out[f"近{settings.recent_days}日訊號數"]
        out = out.sort_values(["_r", "_s", "距缺口緣%"], ascending=[True, False, True]).drop(columns=["_r", "_s"])
        out = out.reset_index(drop=True)
    return out


# ---------------------------------------------------------------- 整體流程

def scan(settings: ScanSettings, progress: Progress = None, universe: pd.DataFrame | None = None):
    """回傳 (清單, 日線候選, 盤中結果, 訊息)。"""
    notes = []
    if progress:
        progress(0.01, "取得上市櫃清單…")
    if universe is None:
        universe = stock_universe(settings.include_otc)
    total = len(universe)
    pool = universe[(universe["成交值億"] >= settings.min_value_e8) & (universe["清單收盤"] >= settings.min_price)]
    notes.append(f"普通股 {total} 檔，成交值 ≥ {settings.min_value_e8:g} 億且股價 ≥ {settings.min_price:g} 元的 {len(pool)} 檔進入掃描")

    daily_map = batch_download(pool["yahoo"].tolist(), period="1y", interval="1d",
                               progress=progress, start=0.02, span=0.6, label="日 K")
    notes.append(f"日 K 下載成功 {len(daily_map)}/{len(pool)} 檔")
    watch, daily_clean = daily_screen(pool, daily_map, settings)
    notes.append(f"日線候選 {len(watch)} 檔")
    if watch.empty:
        return universe, watch, pd.DataFrame(), notes

    days = max(1, min(59, settings.recent_days + 1))
    intraday_map = batch_download(watch["yahoo"].tolist(), period=f"{days}d", interval="5m",
                                  chunk=60, progress=progress, start=0.62, span=0.35, label="5 分 K")
    result = intraday_confirm(watch, daily_clean, intraday_map, settings)
    if progress:
        progress(1.0, "完成")
    return universe, watch, result, notes


def main() -> None:
    p = argparse.ArgumentParser(description="全市場掃描首缺口回檔轉強")
    p.add_argument("--min-value", type=float, default=1.0, help="前一日成交值下限（億元），預設 1")
    p.add_argument("--min-price", type=float, default=10.0, help="股價下限，預設 10 元")
    p.add_argument("--no-otc", action="store_true", help="只掃上市")
    p.add_argument("--days", type=int, default=5, help="盤中確認看最近幾個交易日，預設 5")
    p.add_argument("--ma-days", type=int, default=20)
    p.add_argument("--confirm-bars", type=int, default=2)
    p.add_argument("--include-no-gap", action="store_true", help="日線偏多但還沒有首缺口的也列入")
    p.add_argument("--fill-quiet", action="store_true", help="用前一根收盤價補上無成交的 5 分 K")
    args = p.parse_args()
    settings = ScanSettings(args.min_value, args.min_price, not args.no_otc, args.ma_days, args.confirm_bars,
                            recent_days=args.days, include_no_gap=args.include_no_gap, fill_quiet=args.fill_quiet)

    t0 = clock.time()
    _, watch, result, notes = scan(settings, lambda f, msg: print(f"\r{f:5.0%} {msg}    ", end="", flush=True))
    print()
    for note in notes:
        print(note)
    watch.to_csv("scan_watchlist.csv", index=False, encoding="utf-8-sig")
    result.to_csv("scan_signals.csv", index=False, encoding="utf-8-sig")
    if not result.empty:
        cols = ["代號", "名稱", "最新交易日", "今日狀態", "最新價", "距缺口緣%", f"近{settings.recent_days}日訊號數",
                "最近訊號日", "訊號時間", "訊號價"]
        print(result[cols].head(30).to_string(index=False))
    print(f"\n用時 {clock.time() - t0:.0f} 秒。輸出 scan_watchlist.csv、scan_signals.csv")


if __name__ == "__main__":
    main()
