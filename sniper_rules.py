"""「⚡ 分時狙擊艙」早盤／尾盤掃描的評等規則（固定規則、不接 AI）。

兩種掃描各 5 個條件，通過 1 個得 1 分：S＝5、A＝4、B＝3、C＝2 以下；現價在均價線（VWAP）以下時最高只給 B。
  早盤（09:00 到最新一筆，09:30 之後才評等）
    站上均價  現價 > VWAP
    站上開盤  現價 > 開盤價
    漲幅      對昨收 ≥ +1%
    量能      預估量比 ≥ 1.5（累計量 ÷（20 日均量 × 已開盤時間比例））
    過開盤高  現價 > 09:00～09:14 的最高價
  尾盤（12:45～13:15，至少要有 5 分鐘）
    站上均價  現價 > 全日 VWAP
    尾盤走強  對 12:45 前最後一筆 ≥ +0.3%
    漲幅      對昨收 ≥ +1%
    尾盤放量  尾盤每分鐘均量 ≥ 09:30～12:45 每分鐘均量的 1.2 倍
    收在高檔  現價位在當日高低區間的上方 20%
資料：Yahoo 1 分 K（可能延遲約 20 分鐘；不含開盤集合競價量，量比會略低估）與日 K。
門檻是常見的經驗值，沒有回測過，不構成投資建議。
"""

from __future__ import annotations

import datetime as dt

import pandas as pd

MIN_GAIN = 1.0            # 對昨收漲幅 %
VOL_RATIO = 1.5           # 早盤預估量比
TAIL_GAIN = 0.3           # 尾盤漲幅 %
TAIL_VOL = 1.2            # 尾盤量 ÷ 盤中量（每分鐘）
HIGH_ZONE = 0.8           # 當日高低區間位置
NEAR_LIMIT = 9.5          # 漲幅超過此值視為接近漲停
GRADES = {5: "🌟 S級", 4: "🔥 A級", 3: "🟡 B級"}
OPEN, TAIL_START, TAIL_END = dt.time(9, 0), dt.time(12, 45), dt.time(13, 15)


def daily_ref(daily: pd.DataFrame, session: dt.date) -> dict | None:
  """當天之前的日 K → 昨收與 20 日均量（盤中的當日 K 不能算進去）"""
  if daily is None or daily.empty:
    return None
  d = daily[daily.index.date < session]
  if len(d) < 20:
    return None
  return {"prev": float(d["Close"].iloc[-1]), "vol20": float(d["Volume"].tail(20).mean())}


def _minutes(a: dt.time, b: dt.time) -> int:
  return (b.hour * 60 + b.minute) - (a.hour * 60 + a.minute)


def _grade(checks: dict[str, bool], gain: float) -> dict:
  n = sum(checks.values())
  if not checks["站上均價"]:
    n = min(n, 3)
  fails = [k for k, ok in checks.items() if not ok]
  return {"評等": GRADES.get(n, "⚪ C級"), "通過": f"{sum(checks.values())}/5", "_分數": sum(checks.values()),
          "未通過": "、".join(fails) or "—", "提醒": "接近漲停，可能買不到" if gain >= NEAR_LIMIT else ""}


def _base(tick: pd.DataFrame) -> tuple[pd.DataFrame, float, float]:
  """09:00～13:30 的分 K、最新價、VWAP"""
  t = tick.dropna(subset=["Close"]).sort_index().between_time("09:00", "13:30")
  if t.empty:
    return t, float("nan"), float("nan")
  v = t["Volume"].fillna(0)
  tp = (t["High"] + t["Low"] + t["Close"]) / 3
  last = float(t["Close"].iloc[-1])
  return t, last, float((tp * v).sum() / v.sum()) if v.sum() > 0 else last


def rate_morning(tick: pd.DataFrame, ref: dict | None) -> dict | None:
  """早盤評等；資料不足（還沒 09:30、沒有日 K）回傳 None"""
  t, last, vwap = _base(tick)
  if ref is None or len(t) < 5 or t.index[-1].time() < dt.time(9, 30):
    return None
  first = t.between_time("09:00", "09:14")
  if first.empty or ref["vol20"] <= 0:
    return None
  op, gain = float(t["Open"].iloc[0]), (last / ref["prev"] - 1) * 100
  part = min(1.0, _minutes(OPEN, t.index[-1].time()) / 270)
  vr = float(t["Volume"].fillna(0).sum()) / (ref["vol20"] * part)
  hi = float(first["High"].max())
  gain, vr = round(gain, 2), round(vr, 2)              # 用顯示的數字判斷，表格看到的和評等才一致
  res = _grade({"站上均價": last > vwap, "站上開盤": last > op, "漲幅": gain >= MIN_GAIN,
                "量能": vr >= VOL_RATIO, "過開盤高": last > hi}, gain)
  return {**res, "現價": round(last, 2), "漲跌%": round(gain, 2), "均價VWAP": round(vwap, 2), "開盤": round(op, 2),
          "前15分高": round(hi, 2), "預估量比": round(vr, 2), "資料時間": t.index[-1].strftime("%m/%d %H:%M")}


def rate_tail(tick: pd.DataFrame, ref: dict | None) -> dict | None:
  """尾盤評等：只用到 13:15 為止的資料；尾盤不到 5 分鐘或沒有日 K 回傳 None"""
  if tick is None or tick.empty:
    return None
  t, last, vwap = _base(tick[tick.index.time <= TAIL_END])
  if ref is None or t.empty:
    return None
  tail = t.between_time("12:45", "13:15")
  before, mid = t[t.index.time < TAIL_START], t.between_time("09:30", "12:44")
  mins = _minutes(TAIL_START, t.index[-1].time())
  if tail.empty or before.empty or mid.empty or mins < 5:
    return None
  gain = (last / ref["prev"] - 1) * 100
  tgain = (last / float(before["Close"].iloc[-1]) - 1) * 100
  mid_v = float(mid["Volume"].fillna(0).sum()) / 195               # 09:30～12:45 共 195 分鐘
  tv = float(tail["Volume"].fillna(0).sum()) / mins / mid_v if mid_v > 0 else 0.0
  hi, lo = float(t["High"].max()), float(t["Low"].min())
  pos = (last - lo) / (hi - lo) if hi > lo else 0.5
  gain, tgain, tv, pos = round(gain, 2), round(tgain, 2), round(tv, 2), round(pos, 2)   # 同上
  res = _grade({"站上均價": last > vwap, "尾盤走強": tgain >= TAIL_GAIN, "漲幅": gain >= MIN_GAIN,
                "尾盤放量": tv >= TAIL_VOL, "收在高檔": pos >= HIGH_ZONE}, gain)
  return {**res, "尾盤現價": round(last, 2), "漲跌%": round(gain, 2), "尾盤漲幅%": round(tgain, 2),
          "均價VWAP": round(vwap, 2), "尾盤量倍數": round(tv, 2), "高低位置%": round(pos * 100),
          "資料時間": t.index[-1].strftime("%m/%d %H:%M")}


def to_table(rows: list[dict]) -> pd.DataFrame:
  """依評等（S→C）、通過數、漲幅排序"""
  order = {g: i for i, g in enumerate([*GRADES.values(), "⚪ C級"])}
  d = pd.DataFrame(rows)
  d["_序"] = d["評等"].map(order)
  d = d.sort_values(["_序", "_分數", "漲跌%"], ascending=[True, False, False])
  return d.drop(columns=["_序", "_分數"]).reset_index(drop=True)
