"""週線、月線趨勢與整理區突破。股價未還原除權息，除息大的個股均線會有小缺口。"""
import pandas as pd

from .config import CFG


def _ohlcv(px, rule):
    g = px.set_index("date").resample(rule)
    return pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                         "close": g["close"].last(), "volume": g["volume"].sum()}).dropna()


def _trend(bars, fast, slow, slope_lag):
    if len(bars) < fast + slope_lag:
        return None, "資料不足"
    ma_f = bars["close"].rolling(fast).mean()
    ma_s = bars["close"].rolling(slow).mean() if len(bars) >= slow else None
    c, f_now, f_prev = bars["close"].iloc[-1], ma_f.iloc[-1], ma_f.iloc[-1 - slope_lag]
    up = c > f_now and f_now > f_prev and (ma_s is None or pd.isna(ma_s.iloc[-1]) or f_now > ma_s.iloc[-1])
    desc = f"收{c:.1f}／MA{fast} {f_now:.1f}{'↑' if f_now > f_prev else '↓'}"
    if ma_s is not None and pd.notna(ma_s.iloc[-1]):
        desc += f"／MA{slow} {ma_s.iloc[-1]:.1f}"
    return bool(up), desc


def _box(bars, n, vol_n):
    """以「今天之前的 n 根」為整理區，判斷今天有沒有帶量突破。"""
    if len(bars) < n + 1:
        return {}
    prior = bars.iloc[-n - 1:-1]
    hi, lo = prior["high"].max(), prior["low"].min()
    last = bars.iloc[-1]
    vol_avg = bars["volume"].iloc[-vol_n - 1:-1].mean()
    return {"hi": hi, "lo": lo, "width": hi / lo - 1, "close": last["close"],
            "vol_ratio": last["volume"] / vol_avg if vol_avg else None}


def _box_state(b):
    if not b:
        return "資料不足"
    in_box = b["width"] <= CFG["box_max_width"]
    vr = b["vol_ratio"] or 0
    if b["close"] > b["hi"]:
        if vr >= CFG["breakout_vol_mult"]:
            return "帶量突破" if in_box else "帶量創高（前段非整理）"
        return "突破但量不足"
    if in_box:
        if b["close"] >= b["hi"] * (1 - CFG["near_box_top"]):
            return "整理中，接近上緣"
        return "整理中"
    return "區間過寬，非整理"


def analyze(px):
    if px is None or px.empty or len(px) < 60:
        return {"週線趨勢": "資料不足"}
    w = _ohlcv(px, "W-FRI")
    m = _ohlcv(px, "ME")
    w_up, w_desc = _trend(w, 10, 30, 4)
    m_up, m_desc = _trend(m, 6, 12, 2)
    d_box = _box(px.reset_index(drop=True), CFG["box_days"], 20)
    w_box = _box(w, CFG["box_weeks"], CFG["box_weeks"])
    ma20 = px["close"].rolling(20).mean().iloc[-1]
    ext = px["close"].iloc[-1] / ma20 - 1
    return {
        "收盤": px["close"].iloc[-1],
        "資料日": px["date"].iloc[-1].date(),
        "週線向上": w_up, "週線": w_desc,
        "月線向上": m_up, "月線": m_desc,
        "日線整理區": f"{d_box['lo']:.1f}–{d_box['hi']:.1f}（寬 {d_box['width']:.0%}）" if d_box else "",
        "日線狀態": _box_state(d_box),
        "日量比": round(d_box.get("vol_ratio") or 0, 2) if d_box else None,
        "週線整理區": f"{w_box['lo']:.1f}–{w_box['hi']:.1f}（寬 {w_box['width']:.0%}）" if w_box else "",
        "週線狀態": _box_state(w_box),
        "距20日線": ext,
    }
