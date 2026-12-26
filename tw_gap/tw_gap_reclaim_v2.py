"""台股日線首缺口與 09:30 回檔轉強研究 v2.0。Python 3.9 以上。

用法
  python tw_gap_reclaim_v2.py --demo
  python tw_gap_reclaim_v2.py --daily daily.csv --intraday 5min.csv --symbol 2330

輸入皆為 UTF-8 CSV，可含 Excel BOM。日 K 和 5 分 K 使用同一標的及同一價格口徑。
  日 K 欄位 date,open,high,low,close
  5 分 K 欄位 timestamp,open,high,low,close
  選用的市場背景欄位 available_at,foreign_net_short_delta,tsmc_points,advancers_pct
時間格式 YYYY-MM-DD HH:MM，未寫時區時用台北時間。日期格式 YYYY-MM-DD。
5 分 K 輸入普通盤已收完的 K 棒，預設以收盤時間標記，第一根標記 09:05。
第一根標記 09:00 的資料請使用 --time-label open。日 K 應逐交易日連續，並涵蓋
均線暖機期及觀察波段之前。日 K CSV 的下一個交易日用於計算隔日結果。

市場背景每列記錄截至 available_at 當時已取得的資料，可留空。外資淨空變動
以「本次已公布淨空口數減前次」表示。研究時取觀察時點前當日最近一列。
台積電貢獻用指數點數，上漲家數占比用 0 至 100。三項欄位均用於回看背景。

日線偏多以收盤高於上彎均線定義。波段起點以資料中每次切換至偏多或偏空的
交易日為準。首缺口是該段第一個完整不重疊的日線跳空，盤中新缺口先標為候選。
固定時點的對照層按缺口來源、回檔深度區間及研究期間建立。兩組都從固定時點
的收盤價量測後續 60 分鐘。隔日延續指隔日收盤高於當日收盤。結果為價格事件研究。
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import tempfile
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from itertools import groupby
from pathlib import Path
from statistics import median
from typing import Iterable, Optional


VERSION = "2.0"
STEP = timedelta(minutes=5)
FIRST_BAR = time(9, 5)
BASELINE_TIME = time(9, 30)
SESSION_CLOSE = time(13, 30)
TAIPEI = timezone(timedelta(hours=8))
HORIZON_BARS = 12
ATR_DAYS = 14
UP = "偏多"
DOWN = "偏空"
WARMUP = "日線暖機資料不足"
RECOVERED = "已站回"
STILL_BELOW = "仍在基準下"
GROUPS = (RECOVERED, STILL_BELOW)
PRICE_FIELDS = ("open", "high", "low", "close")
CONTEXT_FIELDS = ("available_at", "foreign_net_short_delta", "tsmc_points", "advancers_pct")


@dataclass(frozen=True)
class Bar:
    at: datetime
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Gap:
    day: date
    direction: str
    edge: float
    filled_on: Optional[date] = None

    def touched(self, bar: Bar) -> bool:
        return bar.low <= self.edge if self.direction == UP else bar.high >= self.edge


@dataclass(frozen=True)
class DailyState:
    trend: str = WARMUP
    average: Optional[float] = None
    pivot_low: Optional[float] = None
    first_gap: Optional[Gap] = None
    atr: Optional[float] = None
    wave_start: Optional[date] = None


@dataclass(frozen=True)
class Settings:
    ma_days: int = 20
    confirmation_bars: int = 2
    compare_time: time = time(10, 30)
    depth_bin: float = 0.5
    validation_start: Optional[date] = None


@dataclass(frozen=True)
class MarketContext:
    at: datetime
    net_short_delta: Optional[float]
    tsmc_points: Optional[float]
    advancers_pct: Optional[float]


@dataclass(frozen=True)
class Checkpoint:
    bar: Bar
    group: str
    depth_pct: Optional[float]
    range_ratio: Optional[float]


def local_stamp(value: str) -> datetime:
    stamp = value.strip()
    if len(stamp) < 16:
        raise ValueError("請輸入完整日期與時間，例如 2026-01-07 09:05")
    if stamp.endswith("Z"):
        stamp = stamp[:-1] + "+00:00"
    at = datetime.fromisoformat(stamp)
    if at.tzinfo is not None:
        at = at.astimezone(TAIPEI).replace(tzinfo=None)
    return at


def csv_records(path: Path, required: tuple[str, ...]) -> Iterable[tuple[int, dict]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        headings = reader.fieldnames or []
        missing = set(required) - set(headings)
        if missing:
            raise ValueError(f"{path.name} 缺少欄位 {', '.join(sorted(missing))}")
        if len(headings) != len(set(headings)):
            raise ValueError(f"{path.name} 有重複欄名")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name} 第 {reader.line_num} 行欄位數有誤")
            yield reader.line_num, row


def load_bars(path: Path, *, daily: bool, time_label: str = "close") -> list[Bar]:
    time_field = "date" if daily else "timestamp"
    by_time: dict[datetime, Bar] = {}
    for line, row in csv_records(path, (time_field, *PRICE_FIELDS)):
        try:
            if daily:
                at = datetime.combine(date.fromisoformat(row[time_field].strip()), SESSION_CLOSE)
            else:
                at = local_stamp(row[time_field])
                if time_label == "open":
                    at += STEP
                if (not FIRST_BAR <= at.time() <= SESSION_CLOSE
                        or at.minute % 5 or at.second or at.microsecond):
                    raise ValueError("5 分 K 須對齊普通盤時間。請確認 --time-label 設定")

            prices = [float(row[field]) for field in PRICE_FIELDS]
            bar = Bar(at, *prices)
            if not all(math.isfinite(price) and price > 0 for price in prices):
                raise ValueError("價格必須是有限正數")
            if bar.low > min(bar.open, bar.close) or bar.high < max(bar.open, bar.close):
                raise ValueError("OHLC 的高低價範圍有誤")
            if at in by_time:
                raise ValueError(f"K 棒時間重複 {at.isoformat(sep=' ')}")
        except ValueError as error:
            raise ValueError(f"{path.name} 第 {line} 行有誤。{error}") from error
        by_time[at] = bar

    if not by_time:
        raise ValueError(f"{path.name} 沒有 K 棒資料")
    return [by_time[at] for at in sorted(by_time)]


def load_context(path: Path) -> list[MarketContext]:
    by_time: dict[datetime, MarketContext] = {}
    for line, row in csv_records(path, CONTEXT_FIELDS):
        try:
            at = local_stamp(row["available_at"])
            values = [float(row[field]) if row[field].strip() else None for field in CONTEXT_FIELDS[1:]]
            if any(value is not None and not math.isfinite(value) for value in values):
                raise ValueError("市場背景數值必須有限")
            snapshot = MarketContext(at, *values)
            if snapshot.advancers_pct is not None and not 0 <= snapshot.advancers_pct <= 100:
                raise ValueError("advancers_pct 須介於 0 和 100")
            if at in by_time:
                raise ValueError("available_at 重複")
        except ValueError as error:
            raise ValueError(f"{path.name} 第 {line} 行有誤。{error}") from error
        by_time[at] = snapshot
    return [by_time[at] for at in sorted(by_time)]


def find_gap(previous: Bar, bar: Bar, trend: str, *, confirmed: bool) -> Optional[Gap]:
    if trend == UP and (bar.low if confirmed else bar.open) > previous.high:
        return Gap(bar.at.date(), UP, previous.high)
    if trend == DOWN and (bar.high if confirmed else bar.open) < previous.low:
        return Gap(bar.at.date(), DOWN, previous.low)
    return None


def build_daily_states(daily: list[Bar], ma_days: int) -> list[DailyState]:
    """索引 i 的狀態只來自前 i 根已收盤日 K。"""
    states = [DailyState()]
    initial_ranges = []
    atr = None
    for index, bar in enumerate(daily):
        prior = states[-1]
        previous_bar = daily[index - 1] if index else None
        true_range = bar.high - bar.low
        if previous_bar is not None:
            true_range = max(true_range, abs(bar.high - previous_bar.close), abs(bar.low - previous_bar.close))
        if atr is None:
            initial_ranges.append(true_range)
            if len(initial_ranges) == ATR_DAYS:
                atr = sum(initial_ranges) / ATR_DAYS
        else:
            atr += (true_range - atr) / ATR_DAYS

        pivot = prior.pivot_low
        if index >= 4:
            central_low = daily[index - 2].low
            neighbors = (daily[index - 4], daily[index - 3], daily[index - 1], bar)
            if central_low < min(neighbor.low for neighbor in neighbors):
                pivot = central_low

        average = None
        trend = WARMUP
        if index + 1 >= ma_days:
            window = daily[index + 1 - ma_days:index + 1]
            average = sum(item.close for item in window) / ma_days
            if prior.average is not None:
                trend = "整理"
                if bar.close > average > prior.average:
                    trend = UP
                elif bar.close < average < prior.average:
                    trend = DOWN

        gap = prior.first_gap if trend == prior.trend else None
        wave_start = None
        if trend in (UP, DOWN):
            wave_start = prior.wave_start if trend == prior.trend else bar.at.date()
            if gap is not None and gap.filled_on is None and gap.touched(bar):
                gap = replace(gap, filled_on=bar.at.date())
            if gap is None and previous_bar is not None:
                gap = find_gap(previous_bar, bar, trend, confirmed=True)

        states.append(DailyState(trend, average, pivot, gap, atr, wave_start))
    return states


def pct_change(start: float, end: float) -> float:
    return (end - start) / start * 100


def adverse_and_return(bars_by_time: dict[datetime, Bar],
                       anchor: Optional[Bar]) -> tuple[Optional[float], Optional[float]]:
    if anchor is None:
        return None, None
    window = [bars_by_time.get(anchor.at + STEP * offset) for offset in range(1, HORIZON_BARS + 1)]
    if any(bar is None for bar in window):
        return None, None
    minimum = min(bar.low for bar in window)
    return max(0.0, -pct_change(anchor.close, minimum)), pct_change(anchor.close, window[-1].close)


def atr_distance(state: DailyState, bar: Optional[Bar]) -> Optional[float]:
    if bar is None or state.pivot_low is None or not state.atr:
        return None
    return (bar.close - state.pivot_low) / state.atr


def gap_status(gap: Optional[Gap], touch: Optional[datetime], day: date,
               continuous: bool, complete: bool, has_bars: bool) -> str:
    if gap is None:
        return "等待首缺口"
    if gap.filled_on is not None:
        return "此前已回補"
    if touch is not None:
        return "盤中已回補"
    if not has_bars or not continuous:
        return "回補狀態待查"
    if gap.day == day:
        return "盤後已確認" if complete else "盤中新缺口候選"
    return "缺口仍保留" if complete else "截至目前守住"


def comparison_group(bar: Bar, baseline: Optional[float], trend: str, *, gap_holds: bool,
                     continuous: bool, pulled_back: bool, confirmed_above: bool,
                     signal: Optional[Bar]) -> str:
    if not continuous or baseline is None:
        return "對照前分 K 資料不足"
    if trend != UP:
        return "日線未偏多"
    if not gap_holds:
        return "向上首缺口未保持"
    if not pulled_back:
        return "尚未見回檔"
    if confirmed_above:
        return RECOVERED
    if bar.close < baseline:
        return STILL_BELOW if signal is None else "站回後再失守"
    return "站回待確認"


def review_session(day: date, bars: list[Bar], state: DailyState, prior_day: Optional[Bar],
                   next_day: Optional[Bar], settings: Settings, symbol: str) -> dict:
    gap = state.first_gap
    if gap is None and bars and prior_day is not None and bars[0].at.time() == FIRST_BAR:
        gap = find_gap(prior_day, bars[0], state.trend, confirmed=False)

    active_gap = gap if gap is not None and gap.filled_on is None else None
    baseline = pulled_back_at = touch = signal = checkpoint = early_low = None
    streak = 0
    continuous = True
    expected = datetime.combine(day, FIRST_BAR)
    ranges: deque[float] = deque(maxlen=6)
    for bar in bars:
        if bar.at != expected:
            continuous = False
        expected = bar.at + STEP

        if active_gap is not None and touch is None and active_gap.touched(bar):
            touch = bar.at
        if bar.at.time() == BASELINE_TIME and continuous:
            baseline = bar.close
            continue
        if bar.at.time() <= BASELINE_TIME:
            continue

        gap_holds = active_gap is not None and active_gap.direction == UP and touch is None
        if continuous and baseline is not None:
            early_low = bar.low if early_low is None else min(early_low, bar.low)
            ranges.append(bar.high - bar.low)
            if gap_holds and state.trend == UP:
                if pulled_back_at is None and bar.close < baseline:
                    pulled_back_at = bar.at
                if pulled_back_at is not None:
                    streak = streak + 1 if bar.close > baseline else 0
                    if streak == settings.confirmation_bars and signal is None:
                        signal = bar

        if bar.at.time() == settings.compare_time:
            group = comparison_group(
                bar, baseline, state.trend, gap_holds=gap_holds, continuous=continuous,
                pulled_back=pulled_back_at is not None, confirmed_above=streak >= settings.confirmation_bars,
                signal=signal,
            )
            depth = None
            range_ratio = None
            if continuous and baseline is not None and early_low is not None:
                depth = max(0.0, -pct_change(baseline, early_low))
                if len(ranges) == 6:
                    earlier = sum(list(ranges)[:3])
                    if earlier > 0:
                        range_ratio = (sum(ranges) - earlier) / earlier
            checkpoint = Checkpoint(bar, group, depth, range_ratio)

    last = bars[-1] if bars else None
    close_bar = last if last is not None and last.at.time() == SESSION_CLOSE else None
    complete = continuous and close_bar is not None
    status = gap_status(gap, touch, day, continuous, complete, bool(bars))
    if signal is not None:
        observation = "回檔轉強"
    elif not bars:
        observation = "全日缺分 K"
    elif state.trend != UP:
        observation = state.trend
    elif baseline is None:
        observation = "09:30 基準資料不足"
    elif active_gap is None or touch is not None:
        observation = status
    elif not continuous:
        observation = "盤中分 K 缺棒"
    elif pulled_back_at is not None:
        observation = "回檔待確認"
    else:
        observation = "尚未見回檔"

    by_time = {bar.at: bar for bar in bars}
    signal_mae, signal_return = adverse_and_return(by_time, signal)
    checkpoint_bar = checkpoint.bar if checkpoint is not None else None
    in_comparison = checkpoint is not None and checkpoint.group in GROUPS
    compare_mae, compare_return = adverse_and_return(by_time, checkpoint_bar if in_comparison else None)

    later_fill = None
    if signal is not None:
        if touch is not None:
            later_fill = "是"
        elif complete:
            later_fill = "否"

    structure = None
    if close_bar is not None and state.pivot_low is not None:
        structure = "待重評" if close_bar.close < state.pivot_low else "收盤守住前波低點"
    next_return = None
    if close_bar is not None and next_day is not None:
        next_return = pct_change(close_bar.close, next_day.close)

    if not bars:
        data_status = "全日缺資料"
    elif not continuous:
        data_status = "有缺棒"
    else:
        data_status = "完整" if complete else "盤中已取得"

    gap_source = None
    gap_direction = None
    if gap is not None:
        gap_source = "當日開盤候選" if gap.day == day else "已確認的日 K 缺口"
        gap_direction = "向上" if gap.direction == UP else "向下"
    latest_side = None
    if last is not None and baseline is not None:
        latest_side = "上方" if last.close > baseline else "下方" if last.close < baseline else "持平"
    period = "全期間"
    if settings.validation_start is not None:
        period = "驗證期" if day >= settings.validation_start else "探索期"
    group = "尚未取得對照時點" if checkpoint is None else checkpoint.group
    if checkpoint is None and last is not None and last.at.time() > settings.compare_time:
        group = "缺固定時點分 K"

    return {
        "交易日": day.isoformat(),
        "標的": symbol,
        "研究期間": period,
        "日線方向": state.trend,
        "日線波段起點": state.wave_start,
        "前一日均線": state.average,
        "前一日ATR14": state.atr,
        "日線前波低點": state.pivot_low,
        "首缺口日期": gap.day if gap is not None else None,
        "缺口方向": gap_direction,
        "首缺口下緣": gap.edge if gap is not None and gap.direction == UP else None,
        "首缺口上緣": gap.edge if gap is not None and gap.direction == DOWN else None,
        "缺口來源": gap_source,
        "缺口狀態": status,
        "09:30基準": baseline,
        "最新價相對基準": latest_side,
        "首次回檔時間": pulled_back_at,
        "觀察狀態": observation,
        "訊號確認時間": signal.at if signal is not None else None,
        "訊號收盤價": signal.close if signal is not None else None,
        "訊號距前波低點ATR倍數": atr_distance(state, signal),
        "觀察到缺口回補時間": touch,
        "訊號後當日缺口回補": later_fill,
        "訊號後60分最大不利變動%": signal_mae,
        "訊號後60分報酬%": signal_return,
        "當日收盤": close_bar.close if close_bar is not None else None,
        "盤後日線結構": structure,
        "隔日日K日期": next_day.at.date().isoformat() if next_return is not None else None,
        "隔日收盤對今日收盤變動%": next_return,
        "對照時點": checkpoint_bar.at if checkpoint_bar is not None else None,
        "對照時點收盤": checkpoint_bar.close if checkpoint_bar is not None else None,
        "對照組別": group,
        "對照前回檔幅度%": checkpoint.depth_pct if checkpoint is not None else None,
        "對照距前波低點ATR倍數": atr_distance(state, checkpoint_bar),
        "對照時點近3根對前3根振幅比": checkpoint.range_ratio if checkpoint is not None else None,
        "對照後60分最大不利變動%": compare_mae,
        "對照後60分報酬%": compare_return,
        "分K資料狀態": data_status,
        "最後一根已收分K": last.at if last is not None else None,
    }


def analyze(daily: list[Bar], intraday: list[Bar], *, symbol: str, ma_days: int = 20,
            confirmation_bars: int = 2, compare_time: time = time(10, 30),
            validation_start: Optional[date] = None,
            context: Iterable[MarketContext] = ()) -> list[dict]:
    """將已排序且無重複的普通盤 K 棒轉成研究明細。"""
    if not intraday:
        return []
    settings = Settings(ma_days, confirmation_bars, compare_time, validation_start=validation_start)
    states = build_daily_states(daily, settings.ma_days)
    daily_dates = [bar.at.date() for bar in daily]
    sessions = {day: list(bars) for day, bars in groupby(intraday, key=lambda bar: bar.at.date())}
    first_day, last_day = intraday[0].at.date(), intraday[-1].at.date()
    days = sorted(set(sessions) | {day for day in daily_dates if first_day <= day <= last_day})
    market = sorted(context, key=lambda snapshot: snapshot.at)
    market_times = [snapshot.at for snapshot in market]
    results = []

    for day in days:
        index = bisect_left(daily_dates, day)
        next_index = bisect_right(daily_dates, day)
        prior_day = daily[index - 1] if index else None
        next_day = daily[next_index] if next_index < len(daily) else None
        row = review_session(day, sessions.get(day, []), states[index], prior_day, next_day, settings, symbol)
        # 對照以固定時點取快照。當日較晚發布的背景資料仍留待後續觀察。
        as_at = row["對照時點"]
        snapshot = None
        if as_at is not None:
            market_index = bisect_right(market_times, as_at) - 1
            if market_index >= 0 and market[market_index].at.date() == day:
                snapshot = market[market_index]
        row["市場背景可取得時間"] = snapshot.at if snapshot is not None else None
        row["外資淨空變動口數"] = snapshot.net_short_delta if snapshot is not None else None
        row["台積電貢獻點數"] = snapshot.tsmc_points if snapshot is not None else None
        row["上市上漲家數占比%"] = snapshot.advancers_pct if snapshot is not None else None
        results.append(row)
    return results


SUMMARY_COLUMNS = (
    "標的", "固定時點", "研究期間", "缺口來源", "回檔幅度區間%", "同層有兩組", "組別", "樣本數",
    "完整60分樣本數", "60分最大不利變動中位數%", "60分報酬中位數%", "60分正報酬樣本占比%",
    "有隔日資料樣本數", "隔日上漲樣本占比%",
)


def summarize(rows: list[dict], settings: Settings) -> list[dict]:
    buckets = defaultdict(lambda: defaultdict(list))
    for row in rows:
        group = row["對照組別"]
        if group in GROUPS:
            depth_bucket = math.floor(row["對照前回檔幅度%"] / settings.depth_bin)
            key = row["標的"], row["研究期間"], row["缺口來源"], depth_bucket
            buckets[key][group].append(row)

    summary = []
    for (symbol, period, source, bucket), groups in sorted(buckets.items()):
        lower = bucket * settings.depth_bin
        upper = (bucket + 1) * settings.depth_bin
        comparable = "是" if all(groups.get(group) for group in GROUPS) else "否"
        for group in GROUPS:
            samples = groups.get(group, [])
            complete = [row for row in samples if row["對照後60分報酬%"] is not None]
            next_returns = [row["隔日收盤對今日收盤變動%"] for row in samples
                            if row["隔日收盤對今日收盤變動%"] is not None]
            returns = [row["對照後60分報酬%"] for row in complete]
            summary.append(dict(zip(SUMMARY_COLUMNS, (
                symbol, settings.compare_time.strftime("%H:%M"), period, source, f"[{lower:g}, {upper:g})",
                comparable, group, len(samples), len(complete),
                median(row["對照後60分最大不利變動%"] for row in complete) if complete else None,
                median(returns) if returns else None,
                sum(value > 0 for value in returns) * 100 / len(returns) if returns else None,
                len(next_returns),
                sum(value > 0 for value in next_returns) * 100 / len(next_returns) if next_returns else None,
            ))))
    return summary


def write_csv(path: Path, headers: Iterable[str], rows: Iterable[Iterable]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="",
                                         dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            writer = csv.writer(output)
            writer.writerow(headers)
            for row in rows:
                writer.writerow(f"{value:.6f}".rstrip("0").rstrip(".") if isinstance(value, float) else value
                                for value in row)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def demo_session(day: date, recovered: bool) -> list[Bar]:
    closes = {time(9, 30): 31_080, time(9, 55): 31_040, time(10): 31_060}
    if recovered:
        closes.update({time(10, 5): 31_095, time(10, 10): 31_110, time(13, 30): 31_130})
    lows = {time(9, 55): 31_020}
    if recovered:
        lows.update({time(10, 30): 31_060, time(12, 30): 31_000})

    bars = []
    at = datetime.combine(day, FIRST_BAR)
    opening = 31_100
    while at.time() <= SESSION_CLOSE:
        default_close = 31_120 if recovered or at.time() < time(9, 55) else 31_060
        close = closes.get(at.time(), default_close)
        low = lows.get(at.time(), min(opening, close) - 10)
        bars.append(Bar(at, opening, max(opening, close) + 10, low, close))
        opening = close
        at += STEP
    return bars


def demo_inputs() -> tuple[list[Bar], list[Bar], list[MarketContext]]:
    days = []
    day = date(2025, 7, 1)
    while len(days) < 28:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)

    daily = []
    for index, day in enumerate(days[:24]):
        close = 30_710 + 10 * index
        low = 30_850 if index == 20 else close - 35
        daily.append(Bar(datetime.combine(day, SESSION_CLOSE), close - 10, close + 60, low, close))
    daily.append(Bar(datetime.combine(days[24], SESSION_CLOSE), 31_090, 31_190, 31_020, 31_150))

    intraday = []
    context = []
    for day, recovered in zip(days[25:27], (False, True)):
        bars = demo_session(day, recovered)
        daily.append(Bar(datetime.combine(day, SESSION_CLOSE), bars[0].open,
                         max(bar.high for bar in bars), min(bar.low for bar in bars), bars[-1].close))
        intraday.extend(bars)
        context.append(MarketContext(datetime.combine(day, time(9, 35)), 1200, 85, 43))
        context.append(MarketContext(datetime.combine(day, time(10, 40)), 1200, 99, 80))
    daily.append(Bar(datetime.combine(days[27], SESSION_CLOSE), 31_150, 31_250, 31_080, 31_200))
    return daily, intraday, context


def save_demo(directory: Path, daily: list[Bar], bars: list[Bar], context: list[MarketContext]) -> None:
    write_csv(directory / "demo_daily.csv", ("date", *PRICE_FIELDS),
              ((bar.at.date(), bar.open, bar.high, bar.low, bar.close) for bar in daily))
    write_csv(directory / "demo_5min.csv", ("timestamp", *PRICE_FIELDS),
              ((bar.at, bar.open, bar.high, bar.low, bar.close) for bar in bars))
    write_csv(directory / "demo_context.csv", CONTEXT_FIELDS,
              ((item.at, item.net_short_delta, item.tsmc_points, item.advancers_pct) for item in context))


def compare_time(value: str) -> time:
    at = time.fromisoformat(value)
    if (at.tzinfo is not None or not BASELINE_TIME < at <= time(12, 30)
            or at.minute % 5 or at.second or at.microsecond):
        raise ValueError("對照時點須在 09:35 至 12:30，並對齊 5 分 K")
    return at


def main() -> None:
    parser = argparse.ArgumentParser(description="台股首缺口與 09:30 回檔轉強研究 v2.0")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--demo", action="store_true", help="用虛構行情試跑，並產生示範輸入 CSV")
    parser.add_argument("--daily", type=Path, help="日 K CSV")
    parser.add_argument("--intraday", type=Path, help="5 分 K CSV")
    parser.add_argument("--context", type=Path, help="選用的市場背景 CSV")
    parser.add_argument("--symbol", help="標的代號或名稱，供報表記錄")
    parser.add_argument("--output", type=Path, help="研究明細 CSV 路徑")
    parser.add_argument("--time-label", choices=("close", "open"), default="close", help="5 分 K 標記收盤或開盤時間")
    parser.add_argument("--ma-days", type=int, default=20, help="日線均線期數，預設 20")
    parser.add_argument("--confirm-bars", type=int, default=2, help="站回基準須連續幾根 5 分 K，預設 2")
    parser.add_argument("--compare-time", type=compare_time, default=time(10, 30), help="固定對照時點，預設 10:30")
    parser.add_argument("--depth-bin", type=float, default=0.5, help="回檔分層寬度，預設 0.5 個百分點")
    parser.add_argument("--validation-start", type=date.fromisoformat, help="由此日起列為驗證期，格式 YYYY-MM-DD")
    parser.add_argument("--as-of", type=local_stamp, help="回放截止時間，格式 YYYY-MM-DD HH:MM")
    args = parser.parse_args()

    if args.ma_days < 2 or args.confirm_bars < 1:
        parser.error("均線期數須至少為 2，確認根數須至少為 1")
    if not math.isfinite(args.depth_bin) or not 0.001 <= args.depth_bin <= 100:
        parser.error("回檔分層寬度須介於 0.001 和 100 個百分點")
    if args.demo and any(path is not None for path in (args.daily, args.intraday, args.context)):
        parser.error("請選用 --demo，或指定自己的 CSV")
    if not args.demo and (args.daily is None or args.intraday is None):
        parser.error("請同時指定 --daily 與 --intraday，或先用 --demo")

    output = args.output or Path("demo_research.csv" if args.demo else "research_results.csv")
    if output.suffix.lower() != ".csv":
        parser.error("--output 請指定副檔名為 .csv 的報表路徑")
    comparison = output.with_name(output.stem + "_comparison.csv")
    settings = Settings(args.ma_days, args.confirm_bars, args.compare_time, args.depth_bin, args.validation_start)

    try:
        if args.demo:
            sample_names = ("demo_daily.csv", "demo_5min.csv", "demo_context.csv")
            destinations = [output, comparison, *(output.parent / name for name in sample_names)]
            if len({path.resolve() for path in destinations}) != len(destinations):
                raise ValueError("報表路徑與示範輸入 CSV 重疊")
            daily, intraday, context = demo_inputs()
        else:
            inputs = {path.resolve() for path in (args.daily, args.intraday, args.context) if path is not None}
            if inputs & {output.resolve(), comparison.resolve()}:
                raise ValueError("報表路徑須與輸入 CSV 不同")
            daily = load_bars(args.daily, daily=True)
            intraday = load_bars(args.intraday, daily=False, time_label=args.time_label)
            context = load_context(args.context) if args.context is not None else []

        cutoff = args.as_of
        rows = analyze(
            [bar for bar in daily if cutoff is None or bar.at <= cutoff],
            [bar for bar in intraday if cutoff is None or bar.at <= cutoff],
            symbol=args.symbol or ("示範大盤" if args.demo else "未指定"),
            ma_days=settings.ma_days, confirmation_bars=settings.confirmation_bars,
            compare_time=settings.compare_time, validation_start=settings.validation_start, context=context,
        )
        if not rows:
            raise ValueError("指定截止時間以前沒有已收完的 5 分 K")
        summary = summarize(rows, settings)
        if args.demo:
            save_demo(output.parent, daily, intraday, context)
        write_csv(output, rows[0].keys(), (row.values() for row in rows))
        write_csv(comparison, SUMMARY_COLUMNS, (row.values() for row in summary))
    except PermissionError as error:
        parser.exit(2, f"無法讀寫檔案。請確認權限與 Excel 是否開啟 CSV。\n{error}\n")
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"處理失敗。{error}\n")

    hits = sum(row["訊號確認時間"] is not None for row in rows)
    counts = {group: sum(row["對照組別"] == group for row in rows) for group in GROUPS}
    latest = rows[-1]
    print(f"{'虛構行情示範。' if args.demo else ''}共 {len(rows)} 個交易日，回檔轉強 {hits} 筆。")
    print(f"{latest['交易日']} {latest['標的']}  {latest['日線方向']}  {latest['觀察狀態']}")
    if latest["訊號確認時間"] is not None:
        print(f"確認 {latest['訊號確認時間']:%H:%M}  價格 {latest['訊號收盤價']:g}")
    print(f"{settings.compare_time:%H:%M} 對照組別　已站回 {counts[RECOVERED]} 筆，仍在基準下 {counts[STILL_BELOW]} 筆。")
    print(f"研究明細 {output.resolve()}")
    print(f"對照統計 {comparison.resolve()}")


if __name__ == "__main__":
    main()
