import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


STATUS_ZH = {
    "BOX_NOT_CONFIRMED": "箱型尚未成立",
    "IN_BOX": "仍在箱內整理",
    "AT_THRESHOLD": "貼近突破門檻，等待確認",
    "TEST_ONLY": "盤中試探，收盤未站上",
    "BOX_BREAKOUT_WAIT_N2": "已越過箱頂，但尚未越過下一平方價",
    "BREAKOUT_CANDIDATE": "突破候選，尚未滿足確認根數",
    "RETEST_WATCH": "突破後回測觀察中",
    "UP_ONE_STEP_CONFIRMED": "已確認上一階 n^2",
    "UP_ONE_STEP_CONFIRMED_RETEST": "已確認上一階，且回測守住",
    "NEXT_LEVEL_STABLE": "上一階已穩定，價格在新階形成支撐",
    "FALSE_BREAKOUT": "假突破，已跌回門檻下方",
    "BOX_BREAKDOWN": "跌破箱底",
}


@dataclass
class AnalyzerConfig:
    lookback: int = 20
    evaluation_bars: int = 6
    atr_period: int = 14
    min_touches: int = 2
    min_touch_gap: int = 3
    touch_tolerance_atr: float = 0.20
    containment_ratio_required: float = 0.80
    min_box_height_atr: float = 1.50
    max_box_height_atr: float = 6.00
    max_drift_ratio: float = 0.65
    trust_manual_box: bool = False
    breakout_buffer_atr: float = 0.10
    retest_tolerance_atr: float = 0.25
    confirm_closes: int = 2
    stable_bars: int = 5
    volume_period: int = 20
    volume_ratio_required: float = 1.30
    retest_volume_max_ratio: float = 0.80
    ma_short: int = 20
    ma_long: int = 60
    ema_short: int = 20
    ema_long: int = 60
    trend_slope_bars: int = 5
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    rsi_period: int = 14
    rvol_sessions: int = 20
    session_reset_hour: int = 0
    market_mode: str = "auto"
    tick_size: float = 1.0


@dataclass
class BoxInfo:
    top: float
    bottom: float
    height: float
    top_touches: int
    bottom_touches: int
    top_touch_bars: int
    bottom_touch_bars: int
    top_touch_positions: List[int]
    bottom_touch_positions: List[int]
    containment_ratio: float
    height_atr: float
    tolerance: float
    formation_atr: float
    drift_ratio: float
    valid: bool
    manual: bool
    manual_trusted: bool
    validation_failures: List[str]


@dataclass
class AnalysisResult:
    decision: str
    gate_score: int
    gate_total: int
    market_mode: str
    status: str
    status_zh: str
    reason: str
    latest_time: str
    latest_close: float
    latest_atr: float
    box_top: float
    box_bottom: float
    box_height: float
    box_valid: bool
    box_top_touches: int
    box_bottom_touches: int
    box_top_touch_bars: int
    box_bottom_touch_bars: int
    box_containment_ratio: float
    box_height_atr: float
    box_tolerance: float
    box_manual: bool
    box_manual_trusted: bool
    box_validation_failures: List[str]
    square_base_price: float
    square_n: int
    square_lower: float
    square_threshold: float
    square_after_next: float
    combined_barrier: float
    breakout_buffer: float
    mathematical_square_crossed: bool
    consecutive_closes_above: int
    max_consecutive_closes_above: int
    retest_held: bool
    technical_step_confirmed: bool
    structure_gate: bool
    trend_gate: Optional[bool]
    volume_gate: Optional[bool]
    momentum_gate: Optional[bool]
    breakout_time: Optional[str]
    confirmation_time: Optional[str]
    retest_time: Optional[str]
    breakout_volume_ratio: Optional[float]
    latest_volume_ratio: Optional[float]
    retest_volume_ratio_to_breakout: Optional[float]
    retest_volume_contracted: Optional[bool]
    ma_short_value: Optional[float]
    ma_long_value: Optional[float]
    ma_short_slope: Optional[float]
    ema_short_value: Optional[float]
    ema_long_value: Optional[float]
    vwap_value: Optional[float]
    vwap_slope: Optional[float]
    macd_value: Optional[float]
    macd_signal_value: Optional[float]
    macd_histogram: Optional[float]
    macd_histogram_rising: Optional[bool]
    rsi_value: Optional[float]
    obv_value: Optional[float]
    obv_rising: Optional[bool]
    measured_box_target: float
    aggressive_stop_reference: float
    structural_stop_reference: float
    warnings: List[str]


def normalize_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """統一常見中英文、券商與 FinMind 欄名。"""
    aliases = {
        "date": "date", "datetime": "date", "timestamp": "date", "ts": "date",
        "日期": "date", "時間": "date", "open": "open", "開盤": "open",
        "high": "high", "max": "high", "最高": "high",
        "low": "low", "min": "low", "最低": "low",
        "close": "close", "收盤": "close", "volume": "volume",
        "trading_volume": "volume", "成交量": "volume",
        "open_interest": "open_interest", "oi": "open_interest", "未平倉量": "open_interest",
    }
    rename: Dict[str, str] = {}
    for column in frame.columns:
        key = str(column).strip().lower()
        rename[column] = aliases.get(key, key)
    out = frame.rename(columns=rename).copy()
    missing = {"high", "low", "close"}.difference(out.columns)
    if missing:
        raise ValueError("CSV 缺少必要欄位：{}".format(", ".join(sorted(missing))))
    for column in ("open", "high", "low", "close", "volume", "open_interest"):
        if column in out:
            out[column] = pd.to_numeric(out[column], errors="coerce")
    out = out.dropna(subset=["high", "low", "close"]).copy()
    if "date" in out:
        parsed = pd.to_datetime(out["date"], errors="coerce")
        if parsed.notna().any():
            out["date"] = parsed
            out = out.sort_values("date")
    return out.reset_index(drop=True)


def load_csv(path: str) -> pd.DataFrame:
    last_error: Optional[Exception] = None
    for encoding in ("utf-8-sig", "utf-8", "cp950"):
        try:
            return normalize_columns(pd.read_csv(path, encoding=encoding))
        except UnicodeDecodeError as error:
            last_error = error
    if last_error:
        raise last_error
    raise ValueError("無法讀取 CSV：{}".format(path))


def true_range(frame: pd.DataFrame) -> pd.Series:
    previous_close = frame["close"].shift(1)
    return pd.concat(
        [frame["high"] - frame["low"],
         (frame["high"] - previous_close).abs(),
         (frame["low"] - previous_close).abs()], axis=1
    ).max(axis=1)


def atr_series(frame: pd.DataFrame, period: int = 14) -> pd.Series:
    tr = true_range(frame)
    minimum = max(2, min(period, len(frame)))
    atr = tr.ewm(alpha=1.0 / period, adjust=False, min_periods=minimum).mean()
    return atr.fillna(tr.expanding(min_periods=1).mean())


def rsi_series(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    average_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    average_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    relative_strength = average_gain / average_loss.replace(0.0, np.nan)
    rsi = 100.0 - 100.0 / (1.0 + relative_strength)
    rsi = rsi.where(average_loss != 0.0, 100.0)
    return rsi.where(~((average_gain == 0.0) & (average_loss == 0.0)), 50.0)


def infer_market_mode(frame: pd.DataFrame, requested: str) -> str:
    if requested not in {"auto", "swing", "intraday"}:
        raise ValueError("market_mode 必須是 auto、swing 或 intraday")
    if requested != "auto":
        return requested
    if "date" not in frame or not pd.api.types.is_datetime64_any_dtype(frame["date"]):
        return "swing"
    seconds = frame["date"].diff().dt.total_seconds().dropna()
    if seconds.empty:
        return "swing"
    return "intraday" if float(seconds.median()) < 18 * 3600 else "swing"


def add_indicators(frame: pd.DataFrame, config: AnalyzerConfig) -> pd.DataFrame:
    out = frame.copy()
    close = out["close"]
    out["atr"] = atr_series(out, config.atr_period)
    out["ma_short"] = close.rolling(config.ma_short, min_periods=config.ma_short).mean()
    out["ma_long"] = close.rolling(config.ma_long, min_periods=config.ma_long).mean()
    out["ma_short_slope"] = out["ma_short"] - out["ma_short"].shift(config.trend_slope_bars)
    out["ema_short"] = close.ewm(span=config.ema_short, adjust=False).mean()
    out["ema_long"] = close.ewm(span=config.ema_long, adjust=False).mean()
    ema_fast = close.ewm(span=config.macd_fast, adjust=False).mean()
    ema_slow = close.ewm(span=config.macd_slow, adjust=False).mean()
    out["macd"] = ema_fast - ema_slow
    out["macd_signal"] = out["macd"].ewm(span=config.macd_signal, adjust=False).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]
    out["rsi"] = rsi_series(close, config.rsi_period)
    for column in ("volume_ma", "volume_ratio", "obv", "vwap", "vwap_slope",
                   "session_cum_volume", "rvol_same_time"):
        out[column] = np.nan
    if "volume" not in out or not out["volume"].notna().any():
        return out
    volume = out["volume"].fillna(0.0)
    out["volume_ma"] = volume.shift(1).rolling(
        config.volume_period, min_periods=config.volume_period
    ).mean()
    out["volume_ratio"] = volume / out["volume_ma"].replace(0.0, np.nan)
    out["obv"] = (np.sign(close.diff()).fillna(0.0) * volume).cumsum()
    typical_price = (out["high"] + out["low"] + close) / 3.0
    if "date" in out and pd.api.types.is_datetime64_any_dtype(out["date"]):
        shifted = out["date"] - pd.to_timedelta(config.session_reset_hour, unit="h")
        session_key = shifted.dt.floor("D")
        session_slot = shifted.dt.hour * 60 + shifted.dt.minute
        cumulative_pv = (typical_price * volume).groupby(session_key).cumsum()
        cumulative_volume = volume.groupby(session_key).cumsum()
        out["vwap"] = cumulative_pv / cumulative_volume.replace(0.0, np.nan)
        out["session_cum_volume"] = cumulative_volume
        reference = out.groupby(session_slot)["session_cum_volume"].transform(
            lambda series: series.shift(1).rolling(
                config.rvol_sessions, min_periods=min(3, config.rvol_sessions)
            ).mean()
        )
        out["rvol_same_time"] = out["session_cum_volume"] / reference.replace(0.0, np.nan)
    else:
        cumulative_volume = volume.cumsum()
        out["vwap"] = (typical_price * volume).cumsum() / cumulative_volume.replace(0.0, np.nan)
    out["vwap_slope"] = out["vwap"] - out["vwap"].shift(config.trend_slope_bars)
    return out


def square_levels(price: float) -> Tuple[int, float, float, float]:
    if not math.isfinite(price) or price <= 0:
        raise ValueError("平方基準價格必須是正數")
    n = int(math.floor(math.sqrt(price)))
    return n, float(n * n), float((n + 1) ** 2), float((n + 2) ** 2)


def _linear_drift_ratio(values: pd.Series, height: float) -> float:
    if len(values) < 2 or height <= 0:
        return float("inf")
    slope = float(np.polyfit(np.arange(len(values), dtype=float), values.to_numpy(dtype=float), 1)[0])
    return abs(slope * (len(values) - 1)) / height


def _touch_event_positions(mask: pd.Series, min_gap: int) -> List[int]:
    """把連續貼近邊界的 K 棒合併為一次獨立觸碰事件。"""
    if min_gap < 1:
        raise ValueError("min_touch_gap 必須至少為 1")
    positions = np.flatnonzero(mask.fillna(False).to_numpy())
    events: List[int] = []
    last_touched: Optional[int] = None
    for raw_position in positions:
        position = int(raw_position)
        # 與「上一根貼邊 K 棒」比較，連續貼邊只算一次
        if last_touched is None or position - last_touched >= min_gap:
            events.append(position)
        last_touched = position
    return events


def detect_box(formation: pd.DataFrame, formation_atr: float, config: AnalyzerConfig,
               manual_top: Optional[float] = None,
               manual_bottom: Optional[float] = None) -> BoxInfo:
    manual = manual_top is not None or manual_bottom is not None
    if manual and (manual_top is None or manual_bottom is None):
        raise ValueError("手動箱型必須同時提供 --box-top 與 --box-bottom")
    if manual:
        top, bottom = float(manual_top), float(manual_bottom)
    else:
        count = max(2, min(len(formation) // 4, int(math.ceil(len(formation) * 0.15))))
        top = float(formation["high"].nlargest(count).median())
        bottom = float(formation["low"].nsmallest(count).median())
    if not math.isfinite(top) or not math.isfinite(bottom) or top <= bottom:
        raise ValueError("箱頂必須大於箱底")
    height = top - bottom
    tolerance = max(config.tick_size, formation_atr * config.touch_tolerance_atr, height * 0.02)
    top_mask = formation["high"] >= top - tolerance
    bottom_mask = formation["low"] <= bottom + tolerance
    top_touch_bars = int(top_mask.sum())
    bottom_touch_bars = int(bottom_mask.sum())
    top_touch_positions = _touch_event_positions(top_mask, config.min_touch_gap)
    bottom_touch_positions = _touch_event_positions(bottom_mask, config.min_touch_gap)
    top_touches = len(top_touch_positions)
    bottom_touches = len(bottom_touch_positions)
    containment_ratio = float(
        formation["close"].between(bottom - tolerance, top + tolerance).mean()
    )
    height_atr = height / formation_atr if formation_atr > 0 else float("inf")
    drift_ratio = _linear_drift_ratio(formation["close"], height)
    failures: List[str] = []
    if top_touches < config.min_touches:
        failures.append(
            "獨立觸頂事件 {} 次，少於要求 {} 次".format(top_touches, config.min_touches)
        )
    if bottom_touches < config.min_touches:
        failures.append(
            "獨立觸底事件 {} 次，少於要求 {} 次".format(bottom_touches, config.min_touches)
        )
    if containment_ratio < config.containment_ratio_required:
        failures.append(
            "箱內收盤比例 {:.1%}，低於要求 {:.1%}".format(
                containment_ratio, config.containment_ratio_required
            )
        )
    if height_atr < config.min_box_height_atr:
        failures.append(
            "箱高 {:.2f} ATR，低於下限 {:.2f} ATR".format(
                height_atr, config.min_box_height_atr
            )
        )
    if height_atr > config.max_box_height_atr:
        failures.append(
            "箱高 {:.2f} ATR，高於上限 {:.2f} ATR".format(
                height_atr, config.max_box_height_atr
            )
        )
    if drift_ratio > config.max_drift_ratio:
        failures.append(
            "趨勢漂移 {:.2f}，高於上限 {:.2f}".format(
                drift_ratio, config.max_drift_ratio
            )
        )
    manual_trusted = bool(manual and config.trust_manual_box)
    valid = bool(manual_trusted or not failures)
    return BoxInfo(
        top=top,
        bottom=bottom,
        height=height,
        top_touches=top_touches,
        bottom_touches=bottom_touches,
        top_touch_bars=top_touch_bars,
        bottom_touch_bars=bottom_touch_bars,
        top_touch_positions=top_touch_positions,
        bottom_touch_positions=bottom_touch_positions,
        containment_ratio=containment_ratio,
        height_atr=height_atr,
        tolerance=tolerance,
        formation_atr=formation_atr,
        drift_ratio=drift_ratio,
        valid=valid,
        manual=manual,
        manual_trusted=manual_trusted,
        validation_failures=failures,
    )


def _trailing_true_count(series: pd.Series) -> int:
    count = 0
    for value in reversed(series.astype(bool).tolist()):
        if not value:
            break
        count += 1
    return count


def _max_true_run(series: pd.Series) -> int:
    best = current = 0
    for value in series.astype(bool).tolist():
        current = current + 1 if value else 0
        best = max(best, current)
    return best


def _first_run_end(series: pd.Series, required: int) -> Optional[int]:
    current = 0
    for position, value in enumerate(series.astype(bool).tolist()):
        current = current + 1 if value else 0
        if current >= required:
            return position
    return None


def _optional_float(value: object) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _row_time(frame: pd.DataFrame, position: int) -> str:
    if "date" not in frame:
        return str(position)
    value = frame["date"].iloc[position]
    return value.isoformat() if isinstance(value, pd.Timestamp) else str(value)


def _volume_ratio_for_row(row: pd.Series, mode: str,
                          formation_volume_mean: Optional[float]) -> Optional[float]:
    preferred = "rvol_same_time" if mode == "intraday" else "volume_ratio"
    value = _optional_float(row.get(preferred))
    if value is not None:
        return value
    if mode == "intraday":
        value = _optional_float(row.get("volume_ratio"))
        if value is not None:
            return value
    volume = _optional_float(row.get("volume"))
    if volume is not None and formation_volume_mean and formation_volume_mean > 0:
        return volume / formation_volume_mean
    return None


def _trend_gate(frame: pd.DataFrame, mode: str) -> Tuple[Optional[bool], Dict[str, Optional[float]]]:
    latest = frame.iloc[-1]
    values = {name: _optional_float(latest.get(name)) for name in
              ("ma_short", "ma_long", "ma_short_slope", "ema_short", "ema_long", "vwap", "vwap_slope")}
    close = float(latest["close"])
    if mode == "swing":
        required = (values["ma_short"], values["ma_long"], values["ma_short_slope"])
        if any(value is None for value in required):
            return None, values
        return bool(close > values["ma_short"] > values["ma_long"] and
                    values["ma_short_slope"] > 0), values
    required = (values["ema_short"], values["ema_long"], values["vwap"], values["vwap_slope"])
    if any(value is None for value in required):
        return None, values
    return bool(close > values["vwap"] and values["ema_short"] > values["ema_long"] and
                values["vwap_slope"] > 0), values


def analyze(raw_frame: pd.DataFrame, config: Optional[AnalyzerConfig] = None,
            box_top: Optional[float] = None, box_bottom: Optional[float] = None,
            square_base_price: Optional[float] = None) -> Tuple[AnalysisResult, pd.DataFrame]:
    config = config or AnalyzerConfig()
    normalized = normalize_columns(raw_frame)
    mode = infer_market_mode(normalized, config.market_mode)
    frame = add_indicators(normalized, config)
    minimum_rows = config.lookback + 2
    if len(frame) < minimum_rows:
        raise ValueError("至少需要 {} 根 K 棒，目前只有 {} 根".format(minimum_rows, len(frame)))
    evaluation_count = min(config.evaluation_bars, len(frame) - config.lookback)
    formation_end = len(frame) - evaluation_count
    formation = frame.iloc[formation_end - config.lookback:formation_end].copy()
    evaluation = frame.iloc[formation_end:].copy()
    formation_atr, latest_atr = float(frame["atr"].iloc[formation_end - 1]), float(frame["atr"].iloc[-1])
    box = detect_box(formation, formation_atr, config, box_top, box_bottom)
    base_price = float(square_base_price) if square_base_price is not None else float(formation["close"].median())
    n, square_lower, square_threshold, square_after_next = square_levels(base_price)
    barrier = max(box.top, square_threshold)
    buffer_size = max(config.tick_size, latest_atr * config.breakout_buffer_atr)
    retest_tolerance = max(config.tick_size, latest_atr * config.retest_tolerance_atr)
    accepted = evaluation["close"] > barrier + buffer_size
    below = evaluation["close"] < barrier - buffer_size
    touched = evaluation["high"] > barrier
    consecutive, max_consecutive = _trailing_true_count(accepted), _max_true_run(accepted)
    positions = np.flatnonzero(accepted.to_numpy())
    breakout_position = int(positions[0]) if len(positions) else None
    confirmation_position = _first_run_end(accepted, config.confirm_closes)
    retest_position: Optional[int] = None
    retest_held = False
    if confirmation_position is not None:
        post = evaluation.iloc[confirmation_position + 1:]
        if not post.empty:
            mask = (post["low"] <= barrier + retest_tolerance) & (post["close"] >= barrier)
            if bool(mask.any()):
                retest_position = confirmation_position + 1 + int(np.flatnonzero(mask.to_numpy())[0])
                retest_held = True
    latest_close = float(evaluation["close"].iloc[-1])
    latest_below, latest_accepted = bool(below.iloc[-1]), bool(accepted.iloc[-1])
    prior_accepted = bool(accepted.iloc[:-1].any()) if len(accepted) > 1 else False
    ever_confirmed = max_consecutive >= config.confirm_closes
    stable_window = evaluation.tail(config.stable_bars)
    stable = bool(ever_confirmed and len(stable_window) >= config.stable_bars and
                  (stable_window["close"] > barrier).all() and
                  stable_window["low"].min() >= barrier - retest_tolerance)

    if not box.valid:
        status = "BOX_NOT_CONFIRMED"
        reason = "箱型未通過驗證：{}。".format("；".join(box.validation_failures))
    elif latest_close < box.bottom - buffer_size:
        status, reason = "BOX_BREAKDOWN", "最新收盤已有效跌破箱底。"
    elif prior_accepted and latest_below:
        status, reason = "FALSE_BREAKOUT", "先前曾收上聯合門檻，但最新收盤已跌回門檻下方。"
    elif stable:
        status, reason = "NEXT_LEVEL_STABLE", "已連續確認突破，且最近數根 K 棒維持在門檻上方。"
    elif ever_confirmed and not latest_below:
        if retest_held:
            status, reason = "UP_ONE_STEP_CONFIRMED_RETEST", "連續收盤有效站上，後續回測仍守住門檻。"
        else:
            status, reason = "UP_ONE_STEP_CONFIRMED", "已達到連續收盤確認根數。"
    elif latest_accepted:
        status, reason = "BREAKOUT_CANDIDATE", "最新收盤已越過門檻與 ATR 緩衝，但確認根數不足。"
    elif prior_accepted and not latest_below:
        status, reason = "RETEST_WATCH", "突破後正在門檻附近回測。"
    elif bool(touched.any()) and latest_close <= barrier:
        status, reason = "TEST_ONLY", "盤中曾越過聯合門檻，但收盤沒有站上。"
    elif latest_close > box.top and latest_close < square_threshold:
        status, reason = "BOX_BREAKOUT_WAIT_N2", "已越過箱頂，但仍低於下一個平方價。"
    elif abs(latest_close - barrier) <= buffer_size:
        status, reason = "AT_THRESHOLD", "價格仍在突破緩衝區內。"
    else:
        status, reason = "IN_BOX", "最新價格尚未有效越過聯合門檻。"

    technical_confirmed = status in {"UP_ONE_STEP_CONFIRMED", "UP_ONE_STEP_CONFIRMED_RETEST", "NEXT_LEVEL_STABLE"}
    structure_gate = technical_confirmed
    formation_volume_mean = None
    if "volume" in formation and formation["volume"].notna().any():
        candidate = float(formation["volume"].mean())
        formation_volume_mean = candidate if candidate > 0 and math.isfinite(candidate) else None
    breakout_volume_ratio = breakout_volume = breakout_time = None
    if breakout_position is not None:
        breakout_row = evaluation.iloc[breakout_position]
        breakout_time = _row_time(evaluation, breakout_position)
        breakout_volume_ratio = _volume_ratio_for_row(breakout_row, mode, formation_volume_mean)
        breakout_volume = _optional_float(breakout_row.get("volume"))
    confirmation_time = _row_time(evaluation, confirmation_position) if confirmation_position is not None else None
    retest_time = _row_time(evaluation, retest_position) if retest_position is not None else None
    latest_volume_ratio = _volume_ratio_for_row(evaluation.iloc[-1], mode, formation_volume_mean)
    retest_volume_ratio = retest_volume_contracted = None
    if retest_position is not None and breakout_volume and breakout_volume > 0:
        retest_volume = _optional_float(evaluation.iloc[retest_position].get("volume"))
        if retest_volume is not None:
            retest_volume_ratio = retest_volume / breakout_volume
            retest_volume_contracted = bool(retest_volume_ratio <= config.retest_volume_max_ratio)
    if breakout_position is None:
        volume_gate: Optional[bool] = False
    elif breakout_volume_ratio is None:
        volume_gate = None
    else:
        volume_gate = bool(breakout_volume_ratio >= config.volume_ratio_required)
        if retest_held:
            volume_gate = None if retest_volume_contracted is None else bool(volume_gate and retest_volume_contracted)

    trend_gate, trend_values = _trend_gate(frame, mode)
    latest = frame.iloc[-1]
    macd_value = _optional_float(latest.get("macd"))
    macd_signal_value = _optional_float(latest.get("macd_signal"))
    macd_histogram = _optional_float(latest.get("macd_hist"))
    previous_histogram = _optional_float(frame["macd_hist"].iloc[-2]) if len(frame) >= 2 else None
    macd_histogram_rising = (bool(macd_histogram > previous_histogram)
                             if macd_histogram is not None and previous_histogram is not None else None)
    if macd_histogram is None:
        momentum_gate: Optional[bool] = None
    elif retest_held or stable:
        momentum_gate = bool(macd_histogram > 0)
    elif macd_histogram_rising is None:
        momentum_gate = None
    else:
        momentum_gate = bool(macd_histogram > 0 and macd_histogram_rising)
    rsi_value, obv_value = _optional_float(latest.get("rsi")), _optional_float(latest.get("obv"))
    obv_previous = (_optional_float(frame["obv"].iloc[-1 - config.trend_slope_bars])
                    if len(frame) > config.trend_slope_bars else None)
    obv_rising = (bool(obv_value > obv_previous)
                  if obv_value is not None and obv_previous is not None else None)
    gates = [structure_gate, trend_gate, volume_gate, momentum_gate]
    gate_score = sum(value is True for value in gates)
    hard_failure = status in {"BOX_NOT_CONFIRMED", "FALSE_BREAKOUT", "BOX_BREAKDOWN"}
    if hard_failure:
        decision = "NO_TRADE"
    elif all(value is True for value in gates):
        decision = "PASS"
    elif structure_gate and any(value is False for value in (trend_gate, volume_gate, momentum_gate)):
        decision = "NO_TRADE"
    else:
        decision = "WATCH"

    warnings: List[str] = []
    if config.market_mode == "auto": warnings.append("週期自動判定為 {}。".format(mode))
    if box.manual_trusted and box.validation_failures:
        warnings.append(
            "手動畫箱已強制信任，但原始驗證仍有：{}。".format(
                "；".join(box.validation_failures)
            )
        )
    if trend_gate is None: warnings.append("均線或 VWAP 歷史資料不足，趨勢 Gate 暫不評分。")
    if breakout_position is not None and breakout_volume_ratio is None: warnings.append("缺少可用成交量。")
    if retest_held and retest_volume_contracted is False:
        warnings.append("回測成交量未縮至突破量的 {:.0%} 以下。".format(config.retest_volume_max_ratio))
    if obv_rising is False: warnings.append("OBV 最近未同步上升，注意量價背離。")
    if rsi_value is not None and rsi_value >= 80: warnings.append("RSI 已達 80 以上，追價風險較高。")
    ma_short_value = trend_values["ma_short"]
    if ma_short_value is not None and latest_atr > 0 and latest_close > ma_short_value + 3 * latest_atr:
        warnings.append("價格距短均線超過 3 ATR，避免直接追價。")
    if "open_interest" in frame and frame["open_interest"].notna().sum() >= 2:
        oi_change = float(frame["open_interest"].iloc[-1] - frame["open_interest"].iloc[-2])
        if latest_close > float(frame["close"].iloc[-2]) and oi_change < 0:
            warnings.append("價格上漲但未平倉量下降，可能包含空單回補。")

    result = AnalysisResult(
        decision=decision,
        gate_score=gate_score,
        gate_total=4,
        market_mode=mode,
        status=status,
        status_zh=STATUS_ZH[status],
        reason=reason,
        latest_time=_row_time(frame, len(frame) - 1),
        latest_close=latest_close,
        latest_atr=latest_atr,
        box_top=box.top,
        box_bottom=box.bottom,
        box_height=box.height,
        box_valid=box.valid,
        box_top_touches=box.top_touches,
        box_bottom_touches=box.bottom_touches,
        box_top_touch_bars=box.top_touch_bars,
        box_bottom_touch_bars=box.bottom_touch_bars,
        box_containment_ratio=box.containment_ratio,
        box_height_atr=box.height_atr,
        box_tolerance=box.tolerance,
        box_manual=box.manual,
        box_manual_trusted=box.manual_trusted,
        box_validation_failures=box.validation_failures,
        square_base_price=base_price,
        square_n=n,
        square_lower=square_lower,
        square_threshold=square_threshold,
        square_after_next=square_after_next,
        combined_barrier=barrier,
        breakout_buffer=buffer_size,
        mathematical_square_crossed=latest_close >= square_threshold,
        consecutive_closes_above=consecutive,
        max_consecutive_closes_above=max_consecutive,
        retest_held=retest_held,
        technical_step_confirmed=technical_confirmed,
        structure_gate=structure_gate,
        trend_gate=trend_gate,
        volume_gate=volume_gate,
        momentum_gate=momentum_gate,
        breakout_time=breakout_time,
        confirmation_time=confirmation_time,
        retest_time=retest_time,
        breakout_volume_ratio=breakout_volume_ratio,
        latest_volume_ratio=latest_volume_ratio,
        retest_volume_ratio_to_breakout=retest_volume_ratio,
        retest_volume_contracted=retest_volume_contracted,
        ma_short_value=trend_values["ma_short"],
        ma_long_value=trend_values["ma_long"],
        ma_short_slope=trend_values["ma_short_slope"],
        ema_short_value=trend_values["ema_short"],
        ema_long_value=trend_values["ema_long"],
        vwap_value=trend_values["vwap"],
        vwap_slope=trend_values["vwap_slope"],
        macd_value=macd_value,
        macd_signal_value=macd_signal_value,
        macd_histogram=macd_histogram,
        macd_histogram_rising=macd_histogram_rising,
        rsi_value=rsi_value,
        obv_value=obv_value,
        obv_rising=obv_rising,
        measured_box_target=box.top + box.height,
        aggressive_stop_reference=barrier - retest_tolerance,
        structural_stop_reference=box.bottom - buffer_size,
        warnings=warnings,
    )

    formation_start = formation_end - config.lookback
    annotated = frame.iloc[formation_start:].copy().reset_index(drop=True)
    annotated["segment"] = "formation"
    annotated.loc[config.lookback:, "segment"] = "evaluation"
    annotated["box_top"] = box.top
    annotated["box_bottom"] = box.bottom
    annotated["box_tolerance"] = box.tolerance
    annotated["top_zone"] = annotated["high"] >= box.top - box.tolerance
    annotated["bottom_zone"] = annotated["low"] <= box.bottom + box.tolerance
    annotated["top_touch_event"] = False
    annotated["bottom_touch_event"] = False
    if box.top_touch_positions:
        annotated.loc[box.top_touch_positions, "top_touch_event"] = True
    if box.bottom_touch_positions:
        annotated.loc[box.bottom_touch_positions, "bottom_touch_event"] = True
    annotated["square_threshold"] = square_threshold
    annotated["combined_barrier"] = barrier
    annotated["accepted_above"] = False
    annotated["touched_barrier"] = False
    annotated.loc[config.lookback:, "accepted_above"] = accepted.to_numpy()
    annotated.loc[config.lookback:, "touched_barrier"] = touched.to_numpy()
    annotated["analysis_status"] = status
    annotated["gate_decision"] = decision
    return result, annotated


def make_demo(mode: str = "confirmed") -> pd.DataFrame:
    prelude_count, formation_count, extra_count = 60, 20, 6
    dates = pd.bdate_range("2025-10-01", periods=prelude_count + formation_count + extra_count)
    rows: List[Dict[str, object]] = []
    prelude = np.linspace(29900, 30775, prelude_count) + np.sin(np.arange(prelude_count) / 3.0) * 22
    previous = float(prelude[0] - 10)
    for i, value in enumerate(prelude):
        close = float(round(value, 2))
        rows.append({"date": dates[i], "open": previous, "high": close + 48, "low": close - 48,
                     "close": close, "volume": 880 + (i % 7) * 22, "open_interest": 20000 + i * 8})
        previous = close
    closes = [30810, 30835, 30870, 30895, 30820, 30770, 30805, 30850, 30900, 30860,
              30765, 30795, 30830, 30875, 30905, 30855, 30780, 30815, 30860, 30890]
    highs, lows = [min(30940, x + 55) for x in closes], [max(30720, x - 55) for x in closes]
    for i in (3, 8, 14, 19): highs[i] = 30940
    for i in (5, 10, 16): lows[i] = 30720
    for i, close in enumerate(closes, start=prelude_count):
        local = i - prelude_count
        rows.append({"date": dates[i], "open": previous, "high": highs[local], "low": lows[local],
                     "close": close, "volume": 1000 + (local % 4) * 30,
                     "open_interest": 20500 + local * 5})
        previous = float(close)
    scenarios = {
        "confirmed": [(30900,30960,30880,30930,1050,20605),(30970,31035,30960,31010,1650,20640),
                      (31015,31070,30995,31040,1500,20680),(31030,31055,30970,31020,1120,20700),
                      (31025,31080,31005,31055,1250,20730),(31050,31090,31015,31065,1320,20760)],
        "probe": [(30900,31020,30880,30930,1200,20605),(30930,31010,30900,30945,1150,20610),
                  (30940,30995,30910,30950,1050,20612),(30945,30990,30900,30935,1000,20608),
                  (30930,31005,30900,30940,1050,20605),(30935,31015,30905,30945,1100,20600)],
        "false": [(30970,31040,30950,31015,1650,20640),(31010,31060,30990,31035,1500,20680),
                  (31030,31055,30970,31005,1200,20690),(31000,31020,30940,30970,1100,20670),
                  (30965,30990,30920,30945,1050,20640),(30940,30970,30890,30920,1350,20600)],
    }
    if mode not in scenarios: raise ValueError("未知 demo mode：{}".format(mode))
    start = prelude_count + formation_count
    for offset, values in enumerate(scenarios[mode], start=start):
        open_, high, low, close, volume, oi = values
        rows.append({"date": dates[offset], "open": open_, "high": high, "low": low,
                     "close": close, "volume": volume, "open_interest": oi})
    return pd.DataFrame(rows)


def _gate_text(value: Optional[bool]) -> str:
    return "PASS" if value is True else ("FAIL" if value is False else "N/A")


def _format_optional(value: Optional[float], digits: int = 2) -> str:
    return "資料不足" if value is None else ("{:,." + str(digits) + "f}").format(value)


def print_report(result: AnalysisResult) -> None:
    print("\n=== 箱型 × n^2 × 量價技術線完整 Gate ===")
    print("最終決策：{}（Gate {}/{}, 模式 {}）".format(result.decision, result.gate_score,
                                                       result.gate_total, result.market_mode))
    print("結構狀態：{} [{}]".format(result.status_zh, result.status))
    print("理由：{}".format(result.reason))
    print("最新時間／收盤：{}／{:,.2f}".format(result.latest_time, result.latest_close))
    print("\nGate：結構 {}｜趨勢 {}｜成交量 {}｜動能 {}".format(
        _gate_text(result.structure_gate), _gate_text(result.trend_gate),
        _gate_text(result.volume_gate), _gate_text(result.momentum_gate)))
    print("\n箱型：{:,.2f} ～ {:,.2f}（高度 {:,.2f}）".format(
        result.box_bottom, result.box_top, result.box_height))
    print("箱型驗證：{}｜獨立觸頂/觸底 {} / {} 次｜貼邊K棒 {} / {} 根".format(
        "PASS" if result.box_valid else "FAIL",
        result.box_top_touches,
        result.box_bottom_touches,
        result.box_top_touch_bars,
        result.box_bottom_touch_bars,
    ))
    print("箱內收盤 {:.1%}｜箱高 {:.2f} ATR｜容許誤差 ±{:,.2f}".format(
        result.box_containment_ratio,
        result.box_height_atr,
        result.box_tolerance,
    ))
    if result.box_validation_failures:
        print("箱型未通過項目：{}".format("；".join(result.box_validation_failures)))
    print("平方：{}^2={:,.2f} ～ {}^2={:,.2f}".format(
        result.square_n, result.square_lower, result.square_n + 1, result.square_threshold))
    print("聯合門檻／ATR緩衝：{:,.2f}／+{:,.2f}".format(result.combined_barrier, result.breakout_buffer))
    print("\n突破／確認／回測：{}／{}／{}".format(
        result.breakout_time or "尚未發生", result.confirmation_time or "尚未確認",
        result.retest_time or "尚未回測"))
    print("突破量比／最新量比：{}／{}".format(
        _format_optional(result.breakout_volume_ratio), _format_optional(result.latest_volume_ratio)))
    print("回測量÷突破量：{}（量縮：{}）".format(
        _format_optional(result.retest_volume_ratio_to_breakout),
        "是" if result.retest_volume_contracted is True else
        ("否" if result.retest_volume_contracted is False else "資料不足")))
    if result.market_mode == "swing":
        print("\nMA短／MA長／短均斜率：{}／{}／{}".format(
            _format_optional(result.ma_short_value), _format_optional(result.ma_long_value),
            _format_optional(result.ma_short_slope)))
    else:
        print("\nEMA短／EMA長／VWAP／VWAP斜率：{}／{}／{}／{}".format(
            _format_optional(result.ema_short_value), _format_optional(result.ema_long_value),
            _format_optional(result.vwap_value), _format_optional(result.vwap_slope)))
    print("MACD柱／RSI／OBV上升：{}／{}／{}".format(
        _format_optional(result.macd_histogram, 3), _format_optional(result.rsi_value, 1),
        "是" if result.obv_rising is True else ("否" if result.obv_rising is False else "資料不足")))
    print("\n箱高目標／下一平方價：{:,.2f}／{:,.2f}".format(
        result.measured_box_target, result.square_after_next))
    print("積極停損／結構停損：{:,.2f}／{:,.2f}".format(
        result.aggressive_stop_reference, result.structural_stop_reference))
    if result.warnings:
        print("\n提醒")
        for warning in result.warnings: print("  - {}".format(warning))


def run_self_test() -> None:
    assert square_levels(30800) == (175, 30625.0, 30976.0, 31329.0)
    touch_mask = pd.Series([False, True, True, True, False, False, True])
    assert _touch_event_positions(touch_mask, min_gap=3) == [1, 6]
    assert _touch_event_positions(pd.Series([True] * 7), min_gap=3) == [0]
    config = AnalyzerConfig(lookback=20, evaluation_bars=6, market_mode="swing")
    confirmed, detail = analyze(make_demo("confirmed"), config, 30940, 30720, 30800)
    assert confirmed.technical_step_confirmed and confirmed.retest_held
    assert confirmed.box_valid
    assert confirmed.box_top_touches >= 2 and confirmed.box_bottom_touches >= 2
    assert confirmed.box_containment_ratio >= config.containment_ratio_required
    assert confirmed.box_validation_failures == []
    assert confirmed.breakout_volume_ratio is not None
    assert confirmed.breakout_volume_ratio >= config.volume_ratio_required
    assert confirmed.retest_volume_contracted is True
    assert confirmed.trend_gate is True and confirmed.volume_gate is True
    assert confirmed.momentum_gate is True and confirmed.decision == "PASS", confirmed
    assert {
        "ma_short", "ma_long", "macd_hist", "rsi", "obv", "segment",
        "top_zone", "bottom_zone", "top_touch_event", "bottom_touch_event",
    }.issubset(detail.columns)
    assert len(detail) == config.lookback + config.evaluation_bars
    assert int(detail["top_touch_event"].sum()) == confirmed.box_top_touches
    assert int(detail["bottom_touch_event"].sum()) == confirmed.box_bottom_touches

    prepared = add_indicators(normalize_columns(make_demo("confirmed")), config)
    formation = prepared.iloc[-config.evaluation_bars - config.lookback:-config.evaluation_bars]
    formation_atr = float(formation["atr"].iloc[-1])
    invalid_manual = detect_box(formation, formation_atr, config, 31500, 30000)
    assert not invalid_manual.valid and invalid_manual.validation_failures
    trusted_config = AnalyzerConfig(
        lookback=20,
        evaluation_bars=6,
        market_mode="swing",
        trust_manual_box=True,
    )
    trusted_manual = detect_box(formation, formation_atr, trusted_config, 31500, 30000)
    assert trusted_manual.valid and trusted_manual.manual_trusted
    probe, _ = analyze(make_demo("probe"), config, 30940, 30720, 30800)
    assert probe.status == "TEST_ONLY" and probe.decision == "WATCH", probe
    failed, _ = analyze(make_demo("false"), config, 30940, 30720, 30800)
    assert failed.status == "FALSE_BREAKOUT" and failed.decision == "NO_TRADE", failed
    intraday = make_demo("confirmed").copy()
    intraday["date"] = pd.date_range("2026-01-02 08:45", periods=len(intraday), freq="5min")
    assert infer_market_mode(intraday, "auto") == "intraday"
    intraday_config = AnalyzerConfig(lookback=20, evaluation_bars=6, market_mode="intraday",
                                     ema_short=10, ema_long=20, session_reset_hour=8)
    intraday_result, intraday_detail = analyze(intraday, intraday_config, 30940, 30720, 30800)
    assert intraday_result.market_mode == "intraday" and "vwap" in intraday_detail
    print(
        "Self-test passed: distinct touches, containment, manual validation, square, "
        "breakout/retest volume, MA/MACD/RSI/OBV, false breakout, VWAP"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="箱型 × n^2 × 量價技術線完整 Gate V2.1")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--csv", help="OHLC(V) CSV 路徑")
    source.add_argument("--demo", action="store_true")
    source.add_argument("--self-test", action="store_true")
    parser.add_argument("--mode", choices=["auto", "swing", "intraday"], default="auto")
    parser.add_argument("--box-top", type=float)
    parser.add_argument("--box-bottom", type=float)
    parser.add_argument("--square-base-price", type=float)
    parser.add_argument("--lookback", type=int, default=20)
    parser.add_argument("--evaluation-bars", type=int, default=6)
    parser.add_argument("--atr-period", type=int, default=14)
    parser.add_argument("--min-touches", type=int, default=2,
                        help="箱頂與箱底各自需要的獨立觸碰事件數")
    parser.add_argument("--min-touch-gap", type=int, default=3,
                        help="兩次獨立觸碰至少間隔幾根 K 棒")
    parser.add_argument("--containment-ratio", type=float, default=0.80,
                        help="形成期收盤留在箱內的最低比例")
    parser.add_argument("--min-box-height-atr", type=float, default=1.50)
    parser.add_argument("--max-box-height-atr", type=float, default=6.00)
    parser.add_argument("--max-drift-ratio", type=float, default=0.65)
    parser.add_argument("--trust-manual-box", action="store_true",
                        help="強制信任手動畫箱；預設仍會驗證手動高低點")
    parser.add_argument("--confirm-closes", type=int, default=2)
    parser.add_argument("--stable-bars", type=int, default=5)
    parser.add_argument("--breakout-buffer-atr", type=float, default=0.10)
    parser.add_argument("--retest-tolerance-atr", type=float, default=0.25)
    parser.add_argument("--volume-ratio-required", type=float, default=1.30)
    parser.add_argument("--retest-volume-max-ratio", type=float, default=0.80)
    parser.add_argument("--ma-short", type=int, default=20)
    parser.add_argument("--ma-long", type=int, default=60)
    parser.add_argument("--ema-short", type=int, default=20)
    parser.add_argument("--ema-long", type=int, default=60)
    parser.add_argument("--session-reset-hour", type=int, default=0,
                        help="台指日夜盤建議設 8")
    parser.add_argument("--tick-size", type=float, default=1.0)
    parser.add_argument("--output", help="輸出含完整指標的 CSV")
    parser.add_argument("--json", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.self_test:
        run_self_test()
        return
    if args.csv:
        frame = load_csv(args.csv)
    else:
        frame = make_demo("confirmed")
        args.box_top = 30940.0 if args.box_top is None else args.box_top
        args.box_bottom = 30720.0 if args.box_bottom is None else args.box_bottom
        args.square_base_price = 30800.0 if args.square_base_price is None else args.square_base_price
    config = AnalyzerConfig(
        lookback=args.lookback, evaluation_bars=args.evaluation_bars, atr_period=args.atr_period,
        min_touches=args.min_touches, min_touch_gap=args.min_touch_gap,
        containment_ratio_required=args.containment_ratio,
        min_box_height_atr=args.min_box_height_atr,
        max_box_height_atr=args.max_box_height_atr,
        max_drift_ratio=args.max_drift_ratio,
        trust_manual_box=args.trust_manual_box,
        confirm_closes=args.confirm_closes, stable_bars=args.stable_bars,
        breakout_buffer_atr=args.breakout_buffer_atr,
        retest_tolerance_atr=args.retest_tolerance_atr,
        volume_ratio_required=args.volume_ratio_required,
        retest_volume_max_ratio=args.retest_volume_max_ratio,
        ma_short=args.ma_short, ma_long=args.ma_long, ema_short=args.ema_short,
        ema_long=args.ema_long, session_reset_hour=args.session_reset_hour,
        market_mode=args.mode, tick_size=args.tick_size)
    result, annotated = analyze(frame, config, args.box_top, args.box_bottom, args.square_base_price)
    if args.output:
        annotated.to_csv(args.output, index=False, encoding="utf-8-sig")
    if args.json:
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
        if args.output:
            # 提示訊息走 stderr，避免汙染 JSON 輸出
            print("已輸出完整觀察明細：{}".format(args.output), file=sys.stderr)
    else:
        print_report(result)
        if args.output:
            print("已輸出完整觀察明細：{}".format(args.output))


if __name__ == "__main__":
    main()