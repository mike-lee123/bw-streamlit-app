"""第 30 艙「🎯 MACD×布林×20MA 三條件艙」。

來源：桌面「選股邏輯三條件.pdf」（MACD 柱狀體翻正、布林通道開口、20 日線向上），
補強成可量化、可回測的版本。這段 docstring 是規則的唯一來源，畫面上的「📖 規則」分頁照抄這裡。

一、前置濾網（可在畫面上逐項關閉）
  F1 大盤多頭：加權指數（^TWII）收盤 > 20MA。
  F2 週線不逆勢：週 K 收盤 > 週 20MA。
  F3 流動性：20 日平均成交值 > 5,000 萬元，且股價 > 20 元。
  （處置股、全額交割、財報／法說／除權息前後 3 天：公開資料抓不到，請自行排除。）

二、進場六條件（同一天全部成立才算訊號；C5、C6 可在參數關閉）
  C1 MACD 翻正不縮回：MACD(12,26,9) 柱狀體 2～5 天前由負轉正，之後一直 > 0，
     且最近 2 根連續遞增（今天 > 昨天 > 前天）。
  C2 布林低檔開口向上：BB(20,2) 帶寬＝(上軌−下軌)/中軌。過去 10 天內帶寬曾落在
     近 120 日最低的 20%（剛壓縮過）；今天帶寬 > 昨天；上軌往上、下軌往下；%B > 0.8。
  C3 趨勢＋量能：收盤 > 20MA；20MA 今天 > 5 天前；成交量 ≥ 前 5 日均量 × 1.5。
  C4 不追高：收盤與 20MA 的乖離 < 6%。
  C5 KD > 20：KD(9,3,3) 的 K 與 D 都 > 20（不在超賣區）。
  C6 均線黃金交叉：5MA > 10MA > 20MA（多頭排列），而且排列是近 5 天內才形成的
     （近 5 天內出現過 5MA↑10MA、5MA↑20MA 或 10MA↑20MA 任一黃金交叉）。

三、出場（回測照這個順序判斷）
  進場：訊號日的隔天開盤價買進（全部部位）。
  X1 初始停損：盤中跌到「進場價 −3%」就出（跳空開更低則以開盤價出）。
  X2 跌破 20MA：收盤 < 20MA，隔天開盤出。
  X3 停利一半：盤中碰到「進場價 +1.5R」（R＝3%，即 +4.5%）先賣一半，
     之後停損移到進場價（保本），剩下一半收盤 < 10MA 時隔天開盤出。
  X4 時間停損：進場後 5 天內最高價沒漲過 +2%，第 5 天收盤出。
  停損或跌破 20MA 出場後空手 1 天，同一檔一次只持有一筆。
  交易成本：買賣手續費 0.1425%（可打折），賣出證交稅 0.3%。

四、加碼與警訊（只標在圖上，回測不模擬加碼）
  加碼：持倉已獲利，盤中拉回碰到 5MA 或 10MA、收盤沒破 10MA，KD(9,3,3) 黃金交叉。
        加碼量 ≤ 首筆，虧損中的部位絕不加碼。
  減碼警訊：爆量（≥ 5 日均量 2 倍）長上影線，或 MACD 柱狀體連 2 根縮短。

五、掃描範圍與「卡關」「接近度」（只用來排序觀察名單，不是進場訊號）
  掃描清單：全部上市櫃（可選市場與類別：股票、創新板、ETF、ETN、特別股、TDR；預設股票＋創新板＋ETF），
    用 yfinance 每批 100 檔下載近一年日 K，同一天只下載一次；最後交易日比全體早 7 天以上（停牌、下市）略過。
    也可選戰略分組或自訂代號（逐檔抓近兩年日 K）。
  今天卡在哪一關：每個條件今天有幾檔通過，點出通過最少的兩項。
  接近度 0～100：每個開啟的條件各給 0～1 分，條件平均佔 80%，有開啟的濾網通過比例佔 20%。
    C1 剛翻正還沒滿 2 根 0.75；翻正後縮回 0.4；翻正超過 5 天 0.3；仍為負但連 2 根回升 0.4、回升 1 根 0.2。
    C2 壓縮 0.5（沒壓縮時依近 10 天最低帶寬分位離 20% 多遠給部分分數）＋通道上下張開 0.25＋%B 達 0.8 的比例 × 0.25。
    C3 站上 20MA、20MA 上彎、量比達 1.5 倍的比例，各 1/3。
    C4 乖離超過 6% 時，每多 1 個百分點扣約 1/6。
    C5 K、D 較小者 ÷ 20。
    C6 多頭排列但交叉已超過 5 天 0.5；未排列時依 5>10、10>20、5>20 成立幾組 × 0.2。
  另列每檔「上次訊號」日期與距今幾個交易日。

六、資金控管
  每筆固定風險：部位金額 = 總資金 × 風險% ÷ 停損距離。連虧 3 筆暫停一週檢查規則。

教學與研究用途，不構成投資建議。
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

UP, DN = "#e03131", "#2f9e44"   # 台灣習慣：紅漲綠跌


# ==============================================================================
# 參數
# ==============================================================================

@dataclass
class Params:
  # C1
  cross_min: int = 2          # 翻正後至少幾天（翻正日之後再 2 根）
  cross_max: int = 5          # 翻正最多幾天前
  # C2
  squeeze_lookback: int = 10  # 過去幾天內曾壓縮
  squeeze_window: int = 120   # 帶寬分位的比較區間
  squeeze_pct: float = 0.20   # 低於這個分位算壓縮
  pctb_min: float = 0.8
  # C3
  ma_slope_days: int = 5
  vol_ratio: float = 1.5
  # C4
  max_bias: float = 0.06
  # C5
  use_kd: bool = True
  kd_min: float = 20.0
  # C6
  use_ma_cross: bool = True
  ma_cross_days: int = 5
  # 濾網
  use_market: bool = True
  use_weekly: bool = True
  use_liquidity: bool = True
  min_turnover: float = 5e7   # 元
  min_price: float = 20.0
  # 出場
  stop_pct: float = 0.03
  take_r: float = 1.5
  time_stop_days: int = 5
  time_stop_gain: float = 0.02
  cooldown_days: int = 1
  # 成本
  fee: float = 0.001425
  fee_discount: float = 1.0
  tax: float = 0.003


# ==============================================================================
# 指標
# ==============================================================================

def add_indicators(df: pd.DataFrame, p: Params) -> pd.DataFrame:
  """加上所有指標與 C1～C4、F2、F3 的布林欄位。輸入要有 Open/High/Low/Close/Volume。"""
  d = df.copy()
  c, h, l, v = d["Close"], d["High"], d["Low"], d["Volume"].fillna(0)

  ema12 = c.ewm(span=12, adjust=False).mean()
  ema26 = c.ewm(span=26, adjust=False).mean()
  d["DIF"] = ema12 - ema26
  d["DEA"] = d["DIF"].ewm(span=9, adjust=False).mean()
  d["HIST"] = d["DIF"] - d["DEA"]

  d["MA5"] = c.rolling(5).mean()
  d["MA10"] = c.rolling(10).mean()
  d["MA20"] = c.rolling(20).mean()
  std = c.rolling(20).std(ddof=0)
  d["BB_UP"] = d["MA20"] + 2 * std
  d["BB_LO"] = d["MA20"] - 2 * std
  d["BW"] = (d["BB_UP"] - d["BB_LO"]) / d["MA20"]
  rng = (d["BB_UP"] - d["BB_LO"]).replace(0, np.nan)
  d["PCTB"] = (c - d["BB_LO"]) / rng
  # 今天的帶寬在近 120 日中的分位（0＝最窄）
  d["BW_RANK"] = d["BW"].rolling(p.squeeze_window, min_periods=60).rank(pct=True)

  d["VOL5"] = v.rolling(5).mean().shift(1)            # 前 5 日均量（不含今天）
  d["VOL_RATIO"] = v / d["VOL5"].replace(0, np.nan)
  d["TURNOVER20"] = (c * v).rolling(20).mean()         # Yahoo 成交量單位是股
  d["BIAS"] = c / d["MA20"] - 1

  # KD(9,3,3)，台灣算法
  low9, high9 = l.rolling(9).min(), h.rolling(9).max()
  rsv = ((c - low9) / (high9 - low9).replace(0, np.nan) * 100).fillna(50).to_numpy()
  k = np.full(len(d), 50.0)
  dd = np.full(len(d), 50.0)
  for i in range(1, len(d)):
    k[i] = k[i - 1] * 2 / 3 + rsv[i] / 3
    dd[i] = dd[i - 1] * 2 / 3 + k[i] / 3
  d["K"], d["D"] = k, dd

  # ---- C1：翻正 2～5 天，之後一直 > 0，最近 2 根遞增
  hist = d["HIST"].to_numpy()
  n = len(d)
  days_since = np.full(n, np.nan)
  last_cross = None
  for i in range(1, n):
    if hist[i] > 0 and hist[i - 1] <= 0:
      last_cross = i
    elif hist[i] <= 0:
      last_cross = None
    if last_cross is not None:
      days_since[i] = i - last_cross
  d["DAYS_SINCE_CROSS"] = days_since
  inc2 = (d["HIST"] > d["HIST"].shift(1)) & (d["HIST"].shift(1) > d["HIST"].shift(2))
  d["C1"] = (d["DAYS_SINCE_CROSS"].between(p.cross_min, p.cross_max)) & inc2

  # ---- C2：近期壓縮過＋今天開口向上
  squeezed = (d["BW_RANK"] <= p.squeeze_pct).astype(float).rolling(p.squeeze_lookback, min_periods=1).max() > 0
  d["SQUEEZED"] = squeezed
  d["C2"] = (squeezed & (d["BW"] > d["BW"].shift(1))
             & (d["BB_UP"] > d["BB_UP"].shift(1)) & (d["BB_LO"] < d["BB_LO"].shift(1))
             & (d["PCTB"] > p.pctb_min))

  # ---- C3：站上且 20MA 上彎＋量
  d["C3"] = ((c > d["MA20"]) & (d["MA20"] > d["MA20"].shift(p.ma_slope_days))
             & (d["VOL_RATIO"] >= p.vol_ratio))

  # ---- C4：不追高
  d["C4"] = d["BIAS"] < p.max_bias

  # ---- C5：KD > 20
  d["C5"] = (d["K"] > p.kd_min) & (d["D"] > p.kd_min)

  # ---- C6：5／10／20MA 多頭排列，且近 N 天內出現過黃金交叉
  def gc(a, b):
    return (d[a] > d[b]) & (d[a].shift(1) <= d[b].shift(1))
  any_gc = gc("MA5", "MA10") | gc("MA5", "MA20") | gc("MA10", "MA20")
  d["MA_ALIGNED"] = (d["MA5"] > d["MA10"]) & (d["MA10"] > d["MA20"])
  d["MA_GC_RECENT"] = any_gc.astype(float).rolling(p.ma_cross_days, min_periods=1).max() > 0
  d["C6"] = d["MA_ALIGNED"] & d["MA_GC_RECENT"]

  # ---- F2：週線
  wk = c.resample("W-FRI").last().dropna()
  wk_ok = (wk > wk.rolling(20).mean())
  # 週一～週四沿用上週五（已收完）的結果；週五用當週收盤＝當天收盤，不會偷看未來
  d["F2"] = wk_ok.astype(float).reindex(d.index, method="ffill").fillna(0).astype(bool)
  d["W_GAP"] = (wk / wk.rolling(20).mean() - 1).reindex(d.index, method="ffill")   # 週收盤離週 20MA 幾 %
  d["BW_RANK_MIN"] = d["BW_RANK"].rolling(p.squeeze_lookback, min_periods=1).min()

  # ---- F3：流動性
  d["F3"] = (d["TURNOVER20"] > p.min_turnover) & (c > p.min_price)

  # ---- 加碼／警訊
  kd_gc = (d["K"] > d["D"]) & (d["K"].shift(1) <= d["D"].shift(1))
  touched = (l <= d["MA5"]) | (l <= d["MA10"])
  d["ADD_SETUP"] = kd_gc & touched & (c >= d["MA10"])
  body = (c - d["Open"]).abs()
  upper = h - np.maximum(c, d["Open"])
  bar = (h - l).replace(0, np.nan)
  d["WARN_SHADOW"] = (d["VOL_RATIO"] >= 2) & (upper > 2 * body) & (upper / bar > 0.5)
  d["WARN_HIST"] = (d["HIST"] > 0) & (d["HIST"] < d["HIST"].shift(1)) & (d["HIST"].shift(1) < d["HIST"].shift(2))
  return d


def attach_market(d: pd.DataFrame, market: Optional[pd.DataFrame]) -> pd.DataFrame:
  """F1：加權指數收盤 > 20MA。沒有大盤資料時一律視為通過，並在畫面上提示。"""
  if market is None or market.empty:
    d["F1"] = True
    return d
  m = market["Close"]
  ok = (m > m.rolling(20).mean())
  d["F1"] = ok.astype(float).reindex(d.index, method="ffill").fillna(0).astype(bool)
  return d


def final_signal(d: pd.DataFrame, p: Params) -> pd.Series:
  sig = d["C1"] & d["C2"] & d["C3"] & d["C4"]
  if p.use_kd:
    sig &= d["C5"]
  if p.use_ma_cross:
    sig &= d["C6"]
  if p.use_market:
    sig &= d["F1"]
  if p.use_weekly:
    sig &= d["F2"]
  if p.use_liquidity:
    sig &= d["F3"]
  return sig.fillna(False)


# ==============================================================================
# 回測
# ==============================================================================

@dataclass
class Trade:
  code: str
  entry_date: pd.Timestamp
  entry: float
  exit_date: pd.Timestamp = None
  exit_price: float = float("nan")   # 加權平均出場價（含停利一半）
  reason: str = ""
  ret: float = float("nan")          # 扣成本後報酬
  days: int = 0
  half_taken: bool = False
  adds: List[pd.Timestamp] = field(default_factory=list)


def backtest(d: pd.DataFrame, p: Params, code: str = "") -> List[Trade]:
  sig = final_signal(d, p).to_numpy()
  o, h, l, c = (d[x].to_numpy() for x in ("Open", "High", "Low", "Close"))
  ma10, ma20 = d["MA10"].to_numpy(), d["MA20"].to_numpy()
  add_setup = d["ADD_SETUP"].to_numpy()
  idx = d.index
  n = len(d)
  buy_cost = p.fee * p.fee_discount
  sell_cost = p.fee * p.fee_discount + p.tax

  trades: List[Trade] = []
  i = 0
  blocked_until = -1
  while i < n - 1:
    if not sig[i] or i < blocked_until:
      i += 1
      continue
    j = i + 1
    entry = o[j]
    if not entry or math.isnan(entry):
      i += 1
      continue
    t = Trade(code, idx[j], float(entry))
    stop = entry * (1 - p.stop_pct)
    target = entry * (1 + p.take_r * p.stop_pct)
    max_high = -1.0
    half_px = None
    exit_px, reason, k = None, "", j
    pending_open_exit = None   # 前一天收盤觸發、今天開盤出
    for k in range(j, n):
      if pending_open_exit:
        exit_px, reason = o[k], pending_open_exit
        break
      # X1 停損（含保本停損）
      if l[k] <= stop:
        exit_px = min(o[k], stop) if k > j else stop
        reason = "保本出場" if half_px else "停損 −3%"
        break
      # X3 停利一半
      if half_px is None and h[k] >= target:
        half_px = max(o[k], target) if k > j else target
        stop = entry
      max_high = max(max_high, h[k])
      if half_px is not None and close_flag(c[k], ma10[k]) and k > j:
        pending_open_exit = "停利後跌破 10MA"
      if half_px is None and close_flag(c[k], ma20[k]):
        pending_open_exit = "跌破 20MA"
      if (half_px is None and pending_open_exit is None and k - j + 1 >= p.time_stop_days
          and max_high < entry * (1 + p.time_stop_gain)):
        exit_px, reason = c[k], "時間停損"
        break
      if k > j and c[k] > entry and add_setup[k]:
        t.adds.append(idx[k])
    if exit_px is None:          # 資料結束仍持有：以最後收盤價結算
      exit_px, reason, k = c[n - 1], "持有中（以最新收盤計）", n - 1
    avg_exit = (half_px + exit_px) / 2 if half_px is not None else exit_px
    t.exit_date, t.exit_price, t.reason = idx[k], float(avg_exit), reason
    t.half_taken = half_px is not None
    t.ret = avg_exit * (1 - sell_cost) / (entry * (1 + buy_cost)) - 1
    t.days = k - j + 1
    trades.append(t)
    blocked_until = k + 1 + (p.cooldown_days if reason in ("停損 −3%", "跌破 20MA") else 0)
    i = k + 1 if reason.startswith("持有中") else blocked_until
  return trades


def close_flag(close: float, ma: float) -> bool:
  return not math.isnan(ma) and close < ma


def trades_frame(trades: List[Trade], names: Dict[str, str]) -> pd.DataFrame:
  rows = [{
      "代號": t.code, "名稱": names.get(t.code, ""),
      "進場日": t.entry_date.date(), "進場價": t.entry,
      "出場日": t.exit_date.date(), "平均出場價": t.exit_price,
      "報酬%": t.ret * 100, "持有天數": t.days,
      "停利一半": "✅" if t.half_taken else "", "出場原因": t.reason,
      "加碼點": len(t.adds),
  } for t in trades]
  return pd.DataFrame(rows)


def stats(trades: List[Trade], position: float = 0.2) -> Dict[str, float]:
  done = [t for t in trades if not t.reason.startswith("持有中")]
  if not done:
    return {}
  r = np.array([t.ret for t in done])
  wins, losses = r[r > 0], r[r <= 0]
  pf = wins.sum() / abs(losses.sum()) if losses.sum() != 0 else float("inf")
  # 依出場日排序，每筆用固定比例資金（預設 2 成）複利，算資金曲線與最大回撤（近似：忽略同時持倉）
  order = sorted(done, key=lambda t: t.exit_date)
  eq = np.cumprod([1 + position * t.ret for t in order])
  peak = np.maximum.accumulate(np.concatenate([[1.0], eq]))[1:]
  mdd = float((eq / peak - 1).min())
  # 最長連虧
  streak = best = 0
  for t in order:
    streak = streak + 1 if t.ret <= 0 else 0
    best = max(best, streak)
  return {
      "交易次數": len(done), "勝率": len(wins) / len(done),
      "平均報酬": r.mean(), "平均獲利": wins.mean() if len(wins) else 0.0,
      "平均虧損": losses.mean() if len(losses) else 0.0,
      "獲利因子": pf, "平均持有天數": float(np.mean([t.days for t in done])),
      "資金曲線終值": float(eq[-1]), "最大回撤": mdd, "最長連虧": best,
  }


def equity_curve(trades: List[Trade], position: float = 0.2) -> pd.Series:
  done = sorted([t for t in trades if not t.reason.startswith("持有中")], key=lambda t: t.exit_date)
  if not done:
    return pd.Series(dtype=float)
  eq = np.cumprod([1 + position * t.ret for t in done])
  return pd.Series(eq, index=[t.exit_date for t in done])


# ==============================================================================
# 掃描
# ==============================================================================

def closeness(d: pd.DataFrame, p: Params):
  """最新一天離訊號多近：每個開啟的條件各給 0～1 分（部分達成給部分分數），濾網各 0/1。
  接近度＝條件平均 × 80% ＋ 有開啟的濾網通過比例 × 20%，換成 0～100。
  回傳 (接近度, 卡關說明清單)。"""
  last, prev, prev2 = d.iloc[-1], d.iloc[-2], d.iloc[-3]
  gaps: List[str] = []
  f = lambda x, default=0.0: float(x) if pd.notna(x) else default

  # C1
  hist, h1, h2 = f(last["HIST"]), f(prev["HIST"]), f(prev2["HIST"])
  ds = last["DAYS_SINCE_CROSS"]
  if bool(last["C1"]):
    s1 = 1.0
  elif hist > 0 and pd.notna(ds) and ds < p.cross_min:
    s1 = 0.75
    gaps.append("C1：剛翻正，等柱體再長 %d 根" % int(p.cross_min - ds))
  elif hist > 0 and pd.notna(ds) and ds <= p.cross_max:
    s1 = 0.4
    gaps.append("C1：翻正後柱體縮回")
  elif hist > 0:
    s1 = 0.3
    gaps.append("C1：翻正已超過 %d 天（不是剛發動）" % p.cross_max)
  elif hist > h1 > h2:
    s1 = 0.4
    gaps.append("C1：柱體仍為負但連 2 根回升")
  elif hist > h1:
    s1 = 0.2
    gaps.append("C1：柱體仍為負，剛開始回升")
  else:
    s1 = 0.0
    gaps.append("C1：柱體為負且還在擴大")

  # C2：壓縮 0.5＋開口方向 0.25＋%B 0.25
  if bool(last["C2"]):
    s2 = 1.0
  else:
    rmin = f(last["BW_RANK_MIN"], 1.0)
    if bool(last["SQUEEZED"]):
      sq = 0.5
    else:
      sq = 0.5 * max(0.0, 1 - (rmin - p.squeeze_pct) / (1 - p.squeeze_pct))
      gaps.append("C2：近 %d 天帶寬分位最低 %.2f（需 ≤ %.2f，通道太寬）" % (p.squeeze_lookback, rmin, p.squeeze_pct))
    widening = f(last["BW"]) > f(prev["BW"])
    both = widening and f(last["BB_UP"]) > f(prev["BB_UP"]) and f(last["BB_LO"]) < f(prev["BB_LO"])
    op = 0.25 if both else (0.12 if widening else 0.0)
    if not both:
      gaps.append("C2：通道今天沒有上下張開")
    pctb = f(last["PCTB"])
    pb = 0.25 * min(1.0, max(0.0, pctb) / p.pctb_min)
    if pctb <= p.pctb_min:
      gaps.append("C2：%%B %.2f（需 > %.2f）" % (pctb, p.pctb_min))
    s2 = sq + op + pb

  # C3：站上 1/3＋上彎 1/3＋量 1/3
  above = f(last["Close"]) > f(last["MA20"], np.inf)
  rising = f(last["MA20"]) > f(d["MA20"].iloc[-1 - p.ma_slope_days], np.inf)
  vr = f(last["VOL_RATIO"])
  s3 = (above + rising + min(1.0, vr / p.vol_ratio)) / 3
  if not above:
    gaps.append("C3：收盤在 20MA 之下（%.1f%%）" % (f(last["BIAS"]) * 100))
  if not rising:
    gaps.append("C3：20MA 還在下彎")
  if vr < p.vol_ratio:
    gaps.append("C3：量比 %.2f（需 ≥ %.1f）" % (vr, p.vol_ratio))

  # C4
  bias = f(last["BIAS"])
  if bias < p.max_bias:
    s4 = 1.0
  else:
    s4 = max(0.0, 1 - (bias - p.max_bias) / p.max_bias)
    gaps.append("C4：乖離 %.1f%%（需 < %.0f%%，等拉回）" % (bias * 100, p.max_bias * 100))

  parts = [s1, s2, s3, s4]

  # C5
  if p.use_kd:
    kmin = min(f(last["K"], 50), f(last["D"], 50))
    if bool(last["C5"]):
      parts.append(1.0)
    else:
      parts.append(max(0.0, kmin / p.kd_min))
      gaps.append("C5：K %.0f／D %.0f（需都 > %.0f）" % (f(last["K"]), f(last["D"]), p.kd_min))

  # C6
  if p.use_ma_cross:
    m5, m10, m20 = f(last["MA5"]), f(last["MA10"]), f(last["MA20"])
    if bool(last["C6"]):
      parts.append(1.0)
    elif bool(last["MA_ALIGNED"]):
      parts.append(0.5)
      gaps.append("C6：多頭排列已超過 %d 天（不是剛交叉）" % p.ma_cross_days)
    else:
      ok = int(m5 > m10) + int(m10 > m20) + int(m5 > m20)
      parts.append(0.2 * ok)
      miss = [t for t, c in (("5MA<10MA", m5 <= m10), ("10MA<20MA", m10 <= m20), ("5MA<20MA", m5 <= m20)) if c]
      gaps.append("C6：均線未多頭排列（" + "、".join(miss) + "）")

  core = sum(parts) / len(parts)
  fl = []
  if p.use_market:
    fl.append(bool(last["F1"]))
    if not last["F1"]:
      gaps.append("大盤：加權在 20MA 之下")
  if p.use_weekly:
    fl.append(bool(last["F2"]))
    if not last["F2"]:
      gaps.append("週線：週收盤離週 20MA %.1f%%" % (f(last["W_GAP"]) * 100))
  if p.use_liquidity:
    fl.append(bool(last["F3"]))
    if not last["F3"]:
      gaps.append("流動性：20 日均成交值 %.0f 萬" % (f(last["TURNOVER20"]) / 1e4))
  score = core * 0.8 + (sum(fl) / len(fl)) * 0.2 if fl else core
  return round(score * 100, 1), gaps


def snapshot(code: str, d: pd.DataFrame, p: Params) -> dict:
  """最新一天的條件狀態。"""
  last = d.iloc[-1]
  sig = final_signal(d, p)
  recent = sig.iloc[-5:]
  conds = ["C1", "C2", "C3", "C4"] + (["C5"] if p.use_kd else []) + (["C6"] if p.use_ma_cross else [])
  n_ok = int(sum(bool(last[x]) for x in conds))
  filters_ok = all([
      bool(last["F1"]) or not p.use_market,
      bool(last["F2"]) or not p.use_weekly,
      bool(last["F3"]) or not p.use_liquidity,
  ])
  if bool(sig.iloc[-1]):
    status = "🟢 今日訊號"
  elif recent.any():
    status = "🔵 近 5 日有訊號"
  elif n_ok == len(conds) - 1 and filters_ok:
    status = "🟡 差一個條件"
  else:
    status = "⚪ 未成立"
  warns = []
  if bool(last["WARN_SHADOW"]):
    warns.append("爆量長上影")
  if bool(last["WARN_HIST"]):
    warns.append("柱體連 2 縮")
  mark = lambda x: "✅" if bool(x) else "❌"
  score, gaps = closeness(d, p)
  hits = sig[sig].index
  last_sig = str(hits[-1].date()) if len(hits) else "期間內無"
  ago = int(len(d) - 1 - d.index.get_loc(hits[-1])) if len(hits) else None
  return {
      "狀態": status, "代號": code, "收盤": float(last["Close"]),
      "C1 MACD翻正": mark(last["C1"]), "C2 布林開口": mark(last["C2"]),
      "C3 趨勢量能": mark(last["C3"]), "C4 不追高": mark(last["C4"]),
      "C5 KD>20": mark(last["C5"]), "C6 均線金叉": mark(last["C6"]),
      "大盤": mark(last["F1"]), "週線": mark(last["F2"]), "流動性": mark(last["F3"]),
      "條件數": f"{n_ok}/{len(conds)}", "接近度": score, "卡關": "；".join(gaps),
      "上次訊號": last_sig, "距今(交易日)": ago,
      "乖離%": float(last["BIAS"]) * 100 if pd.notna(last["BIAS"]) else np.nan,
      "量比": float(last["VOL_RATIO"]) if pd.notna(last["VOL_RATIO"]) else np.nan,
      "帶寬分位": float(last["BW_RANK"]) if pd.notna(last["BW_RANK"]) else np.nan,
      "%B": float(last["PCTB"]) if pd.notna(last["PCTB"]) else np.nan,
      "停損價": float(last["Close"]) * (1 - p.stop_pct),
      "警訊": "、".join(warns),
  }


STATUS_ORDER = {"🟢 今日訊號": 0, "🔵 近 5 日有訊號": 1, "🟡 差一個條件": 2, "⚪ 未成立": 3}


# ==============================================================================
# 圖
# ==============================================================================

def chart(d: pd.DataFrame, p: Params, trades: List[Trade], title: str) -> go.Figure:
  d = d.iloc[-250:]
  start = d.index[0]
  fig = make_subplots(rows=4, cols=1, shared_xaxes=True, vertical_spacing=0.03,
                      row_heights=[0.52, 0.16, 0.16, 0.16],
                      subplot_titles=(title, "MACD 柱狀體", "成交量（橘線＝前 5 日均量×1.5）", "KD(9,3,3)"))
  fig.add_trace(go.Candlestick(x=d.index, open=d["Open"], high=d["High"], low=d["Low"], close=d["Close"],
                               increasing_line_color=UP, decreasing_line_color=DN, name="K 線"), 1, 1)
  for col, color, dash, name in [("BB_UP", "#74c0fc", "dot", "布林上軌"), ("MA20", "#fab005", "solid", "20MA（布林中軌）"),
                                 ("BB_LO", "#74c0fc", "dot", "布林下軌"), ("MA10", "#be4bdb", "dash", "10MA"),
                                 ("MA5", "#ff8787", "dash", "5MA")]:
    fig.add_trace(go.Scatter(x=d.index, y=d[col], line=dict(color=color, width=1.2, dash=dash), name=name), 1, 1)

  sig = final_signal(d, p)
  s = d[sig]
  fig.add_trace(go.Scatter(x=s.index, y=s["Low"] * 0.97, mode="markers", name="進場訊號",
                           marker=dict(symbol="triangle-up", size=13, color="#fcc419",
                                       line=dict(color="#000", width=1))), 1, 1)
  tr = [t for t in trades if t.entry_date >= start]
  if tr:
    fig.add_trace(go.Scatter(x=[t.entry_date for t in tr], y=[t.entry for t in tr], mode="markers", name="進場",
                             marker=dict(symbol="circle", size=9, color=UP)), 1, 1)
    fig.add_trace(go.Scatter(x=[t.exit_date for t in tr], y=[t.exit_price for t in tr], mode="markers", name="出場",
                             text=[f"{t.reason}｜{t.ret * 100:+.1f}%" for t in tr], hoverinfo="text+x",
                             marker=dict(symbol="x", size=10, color=DN)), 1, 1)
    adds = [a for t in tr for a in t.adds]
    if adds:
      fig.add_trace(go.Scatter(x=adds, y=d.loc[adds, "Low"] * 0.985, mode="markers", name="加碼條件",
                               marker=dict(symbol="diamond", size=8, color="#20c997")), 1, 1)

  colors = [UP if v > 0 else DN for v in d["HIST"]]
  fig.add_trace(go.Bar(x=d.index, y=d["HIST"], marker_color=colors, name="柱狀體", showlegend=False), 2, 1)
  vcol = [UP if c >= o else DN for c, o in zip(d["Close"], d["Open"])]
  fig.add_trace(go.Bar(x=d.index, y=d["Volume"], marker_color=vcol, name="成交量", showlegend=False), 3, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["VOL5"] * p.vol_ratio, line=dict(color="#fd7e14", width=1.2),
                           name="量門檻", showlegend=False), 3, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["K"], line=dict(color="#fab005", width=1.2), name="K", showlegend=False), 4, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["D"], line=dict(color="#4dabf7", width=1.2), name="D", showlegend=False), 4, 1)
  fig.add_hline(y=50, line=dict(color="#868e96", width=1, dash="dot"), row=4, col=1)
  fig.add_hline(y=p.kd_min, line=dict(color="#e03131", width=1, dash="dot"), row=4, col=1)

  # 非交易日不留空白
  all_days = pd.date_range(d.index[0], d.index[-1])
  gaps = all_days.difference(d.index)
  fig.update_xaxes(rangebreaks=[dict(values=gaps)], rangeslider_visible=False)
  # 圖例放在圖下方，避免和右上角工具列重疊
  fig.update_layout(template="plotly_dark", height=900, margin=dict(l=10, r=10, t=40, b=70),
                    legend=dict(orientation="h", yanchor="top", y=-0.04, x=0, font=dict(size=11)),
                    hovermode="x unified")
  for ann in fig.layout.annotations:
    ann.font.size = 12
  return fig


# ==============================================================================
# 資料
# ==============================================================================

@st.cache_data(ttl=3600, show_spinner=False)
def _cached_fetch(_fetch: Callable, code: str, range_str: str) -> pd.DataFrame:
  try:
    df = _fetch(code, range_str=range_str)
  except Exception:
    return pd.DataFrame()
  if df is None or df.empty:
    return pd.DataFrame()
  df = df[~df.index.duplicated(keep="last")].sort_index()
  return df[["Open", "High", "Low", "Close", "Volume"]].astype(float)


def load_many(fetch: Callable, codes: List[str], range_str: str) -> Dict[str, pd.DataFrame]:
  bar = st.progress(0.0, text="下載日 K…")
  out: Dict[str, pd.DataFrame] = {}
  with ThreadPoolExecutor(max_workers=8) as ex:
    futs = {code: ex.submit(_cached_fetch, fetch, code, range_str) for code in codes}
    for i, (code, fu) in enumerate(futs.items(), 1):
      df = fu.result()
      if not df.empty and len(df) >= 80:
        out[code] = df
      bar.progress(i / len(codes), text=f"下載日 K… {i}/{len(codes)}")
  bar.empty()
  return out


def parse_codes(text: str) -> List[str]:
  raw = text.replace("，", ",").replace("、", ",").replace("\n", ",").replace(" ", ",")
  seen, out = set(), []
  for x in raw.split(","):
    x = x.strip().upper().replace(".TWO", "").replace(".TW", "")
    if x and x not in seen:
      seen.add(x)
      out.append(x)
  return out


# ==============================================================================
# 介面
# ==============================================================================

def _params_ui() -> Params:
  p = Params()
  with st.expander("⚙️ 參數（預設值就是 PDF 補強版）", expanded=False):
    a, b, c = st.columns(3)
    with a:
      st.markdown("**濾網**")
      p.use_market = st.checkbox("F1 大盤 > 20MA", value=True, key="ts_f1")
      p.use_weekly = st.checkbox("F2 週 K > 週 20MA", value=True, key="ts_f2")
      p.use_liquidity = st.checkbox("F3 流動性", value=True, key="ts_f3")
      p.min_turnover = st.number_input("20 日均成交值下限（萬元）", 0, 1_000_000, 5000, 500, key="ts_turn") * 1e4
      p.min_price = st.number_input("股價下限", 0.0, 10000.0, 20.0, 5.0, key="ts_px")
    with b:
      st.markdown("**進場**")
      p.squeeze_pct = st.slider("壓縮分位（帶寬近 120 日最低 %）", 5, 50, 20, 5, key="ts_sq") / 100
      p.pctb_min = st.slider("%B 下限", 0.5, 1.0, 0.8, 0.05, key="ts_pctb")
      p.vol_ratio = st.slider("量比下限（÷ 前 5 日均量）", 1.0, 3.0, 1.5, 0.1, key="ts_vr")
      p.max_bias = st.slider("乖離上限 %", 2, 15, 6, 1, key="ts_bias") / 100
      p.use_kd = st.checkbox("C5 KD > 20", value=True, key="ts_c5")
      p.kd_min = st.slider("KD 下限", 0, 50, 20, 5, key="ts_kdmin", disabled=not p.use_kd)
      p.use_ma_cross = st.checkbox("C6 5／10／20MA 黃金交叉", value=True, key="ts_c6")
      p.ma_cross_days = st.slider("黃金交叉需在近幾天內", 1, 20, 5, 1, key="ts_macd", disabled=not p.use_ma_cross)
    with c:
      st.markdown("**出場與成本**")
      p.stop_pct = st.slider("停損 %", 1.0, 8.0, 3.0, 0.5, key="ts_stop") / 100
      p.take_r = st.slider("停利一半（幾 R）", 1.0, 3.0, 1.5, 0.25, key="ts_r")
      p.time_stop_days = st.slider("時間停損天數", 3, 15, 5, 1, key="ts_tsd")
      p.fee_discount = st.slider("手續費折數", 0.2, 1.0, 1.0, 0.05, key="ts_disc")
  return p


def _market(fetch: Callable, range_str: str) -> pd.DataFrame:
  return _cached_fetch(fetch, "^TWII", range_str)


def _prepare(df: pd.DataFrame, p: Params, market: pd.DataFrame) -> pd.DataFrame:
  return attach_market(add_indicators(df, p), market)


def render_three_signal_cabin(fetch: Callable, groups: Dict[str, List[str]], names: Dict[str, str],
                              universe: Optional[Callable] = None):
  """universe：回傳 {代號: {name, market, suffix, type}} 的全市場代號表（app.py 的 stock_table）。"""
  st.subheader("🎯 MACD×布林×20MA 三條件艙")
  st.caption("MACD 柱狀體翻正不縮回 × 布林低檔開口向上 × 站上上彎 20MA 帶量，再加不追高、KD > 20、5／10／20MA 黃金交叉與三道濾網。"
             "規則見「📖 規則」分頁。教學與研究用途，不構成投資建議。")
  p = _params_ui()
  tab_scan, tab_chart, tab_bt, tab_size, tab_rules = st.tabs(
      ["🔎 選股掃描", "📈 單檔訊號圖", "🧪 回測", "📏 部位計算", "📖 規則"])

  with tab_scan:
    _scan_tab(fetch, groups, names, p, universe)
  with tab_chart:
    _chart_tab(fetch, names, p)
  with tab_bt:
    _backtest_tab(fetch, groups, names, p)
  with tab_size:
    _size_tab(p)
  with tab_rules:
    st.markdown("```text\n" + (__doc__ or "").strip() + "\n```")


ALL_MARKET = "🌏 全部上市櫃（股票＋ETF）"
DEFAULT_KINDS = ["股票", "創新板", "ETF"]


def _universe_frame(universe: Optional[Callable]) -> pd.DataFrame:
  """全市場代號表 → DataFrame（代號、名稱、市場、類別、yahoo）。"""
  if universe is None:
    return pd.DataFrame()
  try:
    tbl = universe() or {}
  except Exception:
    return pd.DataFrame()
  rows = [{"代號": c, "名稱": v.get("name", ""), "市場": v.get("market", ""),
           "類別": v.get("type", ""), "yahoo": c + v.get("suffix", ".TW")} for c, v in tbl.items()]
  return pd.DataFrame(rows)


@st.cache_resource(show_spinner=False)
def _price_store() -> dict:
  """全市場日 K 的記憶體快取：{"day": 交易日字串, "period": 期間, "prices": {yahoo 代號: OHLCV}}。
  換日自動清空；所有使用者共用，同一天只下載一次。"""
  return {"day": None, "period": None, "prices": {}}


def _batch_download(symbols: List[str], period: str, day: str) -> Dict[str, pd.DataFrame]:
  """yfinance 每批 100 檔下載日 K，只補抓今天還沒抓過的代號。回傳 {yahoo 代號: OHLCV}。"""
  import logging
  import time as _time
  import yfinance as yf
  logging.getLogger("yfinance").setLevel(logging.CRITICAL)   # 下市／無資料代號的 404 訊息太多
  store = _price_store()
  if store["day"] != day or store["period"] != period:
    store.update(day=day, period=period, prices={})
  prices = store["prices"]
  missing = [x for x in symbols if x not in prices]
  if missing:
    bar = st.progress(0.0, text="下載日 K…")
    for i in range(0, len(missing), 100):
      batch = missing[i:i + 100]
      data = None
      for attempt in range(3):
        try:
          data = yf.download(batch, period=period, interval="1d", group_by="ticker",
                             auto_adjust=False, threads=True, progress=False)
          break
        except Exception:
          _time.sleep(3 * (attempt + 1))
      for sym in batch:
        frame = pd.DataFrame()
        if data is not None and not data.empty:
          try:
            h = data[sym] if isinstance(data.columns, pd.MultiIndex) else data
            h = h[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"]).astype(float)
            h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
            frame = h[~h.index.duplicated(keep="last")]
          except KeyError:
            pass
        prices[sym] = frame          # 沒資料也記下來，同一天不重抓
      done = min(i + 100, len(missing))
      bar.progress(done / len(missing), text=f"下載日 K… {done:,}/{len(missing):,}")
    bar.empty()
  return {x: prices[x] for x in symbols if x in prices and len(prices[x]) >= 80}


def _scan_tab(fetch, groups, names, p: Params, universe: Optional[Callable] = None):
  uni = _universe_frame(universe)
  g_names = ([ALL_MARKET] if not uni.empty else []) + list(groups.keys())
  default = next((i for i, g in enumerate(g_names) if "半導體" in g), 0)
  c1, c2 = st.columns([2, 3])
  grp = c1.selectbox("掃描清單", g_names + ["✍️ 自訂代號"], index=default, key="ts_scan_grp")
  meta = pd.DataFrame()
  if grp == ALL_MARKET:
    a, b = c2.columns(2)
    markets = a.multiselect("市場", ["上市", "上櫃"], default=["上市", "上櫃"], key="ts_all_mkt")
    kinds_all = sorted(uni["類別"].unique())
    kinds = b.multiselect("類別", kinds_all, default=[k for k in DEFAULT_KINDS if k in kinds_all], key="ts_all_kind")
    meta = uni[uni["市場"].isin(markets) & uni["類別"].isin(kinds)].reset_index(drop=True)
    codes = meta["代號"].tolist()
    st.caption(f"共 {len(codes):,} 檔（" + "、".join(f"{k} {n:,}" for k, n in meta["類別"].value_counts().items())
               + f"）。用 yfinance 每批 100 檔下載近一年日 K，約 {max(1, round(len(codes) / 100 * 15 / 60))} 分鐘；"
               "同一天再掃描會用快取，幾十秒就好。")
  elif grp == "✍️ 自訂代號":
    codes = parse_codes(c2.text_input("代號（逗號或空白分隔）", "2330 2454 2317 3231 2382", key="ts_scan_codes"))
  else:
    codes = groups[grp]
    c2.caption(f"共 {len(codes)} 檔。全軍掃描約需 1～2 分鐘（Yahoo 日 K，快取 1 小時）。")

  if st.button("🚀 開始掃描", type="primary", key="ts_scan_go", disabled=not codes):
    _run_scan(fetch, names, p, grp, codes, meta)

  saved = st.session_state.get("ts_scan_saved")
  if not saved:
    st.info("選好清單後按「開始掃描」。")
    return
  if saved["params"] != vars(p):
    st.warning("參數已經改過，下面是用舊參數掃描的結果。要套用新參數請再按一次「開始掃描」。")
  _show_scan(saved, p)


def _run_scan(fetch, names, p: Params, grp: str, codes: List[str], meta: pd.DataFrame):
  market = _market(fetch, "2y")
  if grp == ALL_MARKET:
    day = pd.Timestamp.now(tz="Asia/Taipei").strftime("%Y-%m-%d")
    raw = _batch_download(meta["yahoo"].tolist(), "1y", day)
    ymap = dict(zip(meta["yahoo"], meta["代號"]))
    data = {ymap[k]: v for k, v in raw.items() if k in ymap}
    info = meta.set_index("代號")
  else:
    data = load_many(fetch, codes, "2y")
    info = None
  if not data:
    st.error("全部讀取失敗，可能是 Yahoo 限流，稍等幾分鐘再試。")
    return
  # 停牌、下市：最後交易日比全體最新日早 7 天以上就略過
  newest = max(df.index[-1] for df in data.values())
  stale = [c for c, df in data.items() if df.index[-1] < newest - pd.Timedelta(days=7)]
  rows = []
  bar = st.progress(0.0, text="分析中…")
  items = [(c, df) for c, df in data.items() if c not in stale]
  for i, (code, df) in enumerate(items, 1):
    try:
      row = snapshot(code, _prepare(df, p, market), p)
    except Exception:
      continue
    if info is not None and code in info.index:
      row["名稱"] = info.at[code, "名稱"]
      row["市場"] = info.at[code, "市場"]
      row["類別"] = info.at[code, "類別"]
    else:
      row["名稱"] = names.get(code, "")
    rows.append(row)
    if i % 100 == 0 or i == len(items):
      bar.progress(i / len(items), text=f"分析中… {i:,}/{len(items):,}")
  bar.empty()
  res = pd.DataFrame(rows)
  res["_o"] = res["狀態"].map(STATUS_ORDER)
  res = res.sort_values(["_o", "接近度"], ascending=[True, False]).drop(columns="_o")
  front = [c for c in ("狀態", "代號", "名稱", "市場", "類別") if c in res.columns]
  res = res[front + [c for c in res.columns if c not in front]].reset_index(drop=True)
  st.session_state["ts_scan_saved"] = {
      "res": res, "params": dict(vars(p)), "group": grp, "asked": len(codes), "got": len(data),
      "stale": len(stale), "time": pd.Timestamp.now(tz="Asia/Taipei").strftime("%Y-%m-%d %H:%M"),
      "data_date": str(newest.date()),
      "market": None if market.empty else (float(market["Close"].iloc[-1]),
                                           float(market["Close"].rolling(20).mean().iloc[-1])),
  }


def _show_scan(saved: dict, p: Params):
  res = saved["res"]
  st.caption(f"清單：{saved['group']}　｜　掃描時間 {saved['time']}　｜　資料日期 {saved['data_date']}")
  if saved["market"]:
    last, ma = saved["market"]
    st.markdown(f"**大盤**：加權 {last:.0f}，{'🔴 在 20MA 之上（可開新倉）' if last > ma else '🟢 在 20MA 之下（不開新倉或部位減半）'}")
  elif p.use_market:
    st.warning("抓不到加權指數，大盤濾網暫時視為通過。")
  k = st.columns(4)
  for col, s in zip(k, ["🟢 今日訊號", "🔵 近 5 日有訊號", "🟡 差一個條件", "⚪ 未成立"]):
    col.metric(s, int((res["狀態"] == s).sum()))
  _pass_stats(res, p)
  _closest(res, top=20 if len(res) > 300 else 10)

  st.markdown("**全部結果**（依狀態、接近度排序）")
  view = res
  f1, f2, f3 = st.columns([2, 2, 2])
  status_pick = f1.multiselect("狀態", list(STATUS_ORDER), default=list(STATUS_ORDER), key="ts_view_status")
  view = view[view["狀態"].isin(status_pick)]
  if "類別" in res.columns:
    kind_pick = f2.multiselect("類別", sorted(res["類別"].dropna().unique()),
                               default=sorted(res["類別"].dropna().unique()), key="ts_view_kind")
    view = view[view["類別"].isin(kind_pick)]
  q = f3.text_input("搜尋代號／名稱", "", key="ts_view_q").strip()
  if q:
    view = view[view["代號"].str.contains(q, case=False) | view["名稱"].astype(str).str.contains(q, case=False)]
  st.dataframe(view, width="stretch", hide_index=True, column_config={
      "接近度": st.column_config.ProgressColumn(format="%.0f", min_value=0, max_value=100),
      "收盤": st.column_config.NumberColumn(format="%.2f"),
      "乖離%": st.column_config.NumberColumn(format="%.1f"),
      "量比": st.column_config.NumberColumn(format="%.2f"),
      "帶寬分位": st.column_config.ProgressColumn(format="%.2f", min_value=0, max_value=1),
      "%B": st.column_config.NumberColumn(format="%.2f"),
      "停損價": st.column_config.NumberColumn(format="%.2f"),
  })
  st.download_button("⬇️ 下載掃描結果 CSV", res.to_csv(index=False).encode("utf-8-sig"),
                     "three_signal_scan.csv", "text/csv", key="ts_scan_dl")
  extra = f"，略過停牌／久未交易 {saved['stale']} 檔" if saved["stale"] else ""
  st.caption(f"成功讀取 {saved['got']:,}／{saved['asked']:,} 檔{extra}，顯示 {len(view):,} 檔。"
             f"帶寬分位越低＝通道越窄；停損價＝收盤 −{p.stop_pct * 100:.1f}%。處置股、除權息、財報日請自行排除。")


PASS_COLS = [("C1 MACD翻正", "C1 MACD 翻正不縮回", None), ("C2 布林開口", "C2 布林低檔開口向上", None),
             ("C3 趨勢量能", "C3 站上上彎 20MA＋量", None), ("C4 不追高", "C4 乖離 < 6%", None),
             ("C5 KD>20", "C5 KD > 20", "use_kd"), ("C6 均線金叉", "C6 5／10／20MA 黃金交叉", "use_ma_cross"),
             ("大盤", "F1 大盤 > 20MA", "use_market"), ("週線", "F2 週線 > 週 20MA", "use_weekly"),
             ("流動性", "F3 流動性", "use_liquidity")]


def _pass_stats(res: pd.DataFrame, p: Params):
  """今天每個條件有幾檔通過，點出卡關最嚴重的兩項。"""
  n = len(res)
  rows = []
  for col, label, flag in PASS_COLS:
    on = flag is None or getattr(p, flag)
    k = int((res[col] == "✅").sum())
    rows.append({"條件": label + ("" if on else "（已關閉）"), "通過檔數": k, "通過比例": k / n if n else 0.0, "_on": on})
  stat = pd.DataFrame(rows)
  core2 = int(sum((res[c] == "✅") for c in ["C1 MACD翻正", "C2 布林開口", "C3 趨勢量能"]).ge(2).sum())
  worst = stat[stat["_on"]].nsmallest(2, "通過檔數")
  st.markdown("**📊 今天卡在哪一關**")
  lines = ["主要卡關：" + "、".join(f"**{r['條件']}**（{r['通過檔數']} 檔）" for _, r in worst.iterrows()),
           f"C1～C3 同時有 2 項以上通過：**{core2}** 檔。"]
  med = res["帶寬分位"].median()
  if pd.notna(med):
    lines.append(f"帶寬分位中位數 **{med:.2f}**" + ("：多數股票通道偏寬，還沒整理完，C2 不容易成立。" if med > 0.5 else "。"))
  st.markdown("　".join(lines))
  st.dataframe(stat.drop(columns="_on"), hide_index=True, height=(len(stat) + 1) * 35 + 3, column_config={
      "條件": st.column_config.TextColumn(width="medium"),
      "通過檔數": st.column_config.NumberColumn(width="small"),
      "通過比例": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1, width="medium")})


def _closest(res: pd.DataFrame, top: int = 10):
  """還沒成立的股票裡，最接近訊號的前幾名。"""
  pending = res[~res["狀態"].isin(["🟢 今日訊號", "🔵 近 5 日有訊號"])].nlargest(top, "接近度")
  if pending.empty:
    return
  st.markdown(f"**🎯 最接近成立 Top {len(pending)}**（接近度＝條件達成程度 80%＋濾網 20%）")
  view = pending[["代號", "名稱", "接近度", "上次訊號", "距今(交易日)", "卡關"]].copy()
  view["卡關"] = view["卡關"].str.split("；")
  st.dataframe(view, width="stretch", hide_index=True, column_config={
                   "接近度": st.column_config.ProgressColumn(format="%.0f", min_value=0, max_value=100, width="small"),
                   "卡關": st.column_config.ListColumn(width="large"),
                   "距今(交易日)": st.column_config.NumberColumn(format="%d")})


def _chart_tab(fetch, names, p: Params):
  code = parse_codes(st.text_input("代號", "2330", key="ts_chart_code") or "2330")
  if not code:
    return
  code = code[0]
  df = _cached_fetch(fetch, code, "2y")
  if df.empty or len(df) < 80:
    st.error(f"讀不到 {code} 的日 K（或資料不足 80 天）。")
    return
  d = _prepare(df, p, _market(fetch, "2y"))
  trades = backtest(d, p, code)
  snap = snapshot(code, d, p)
  st.markdown(f"**{code} {names.get(code, '')}**　{snap['狀態']}　"
              f"C1 {snap['C1 MACD翻正']}　C2 {snap['C2 布林開口']}　C3 {snap['C3 趨勢量能']}　C4 {snap['C4 不追高']}　"
              f"C5 {snap['C5 KD>20']}　C6 {snap['C6 均線金叉']}　｜　"
              f"大盤 {snap['大盤']}　週線 {snap['週線']}　流動性 {snap['流動性']}"
              + (f"　｜　⚠️ {snap['警訊']}" if snap["警訊"] else ""))
  last_sig = f"上次訊號 {snap['上次訊號']}（{snap['距今(交易日)']} 個交易日前）" if snap["距今(交易日)"] is not None else "近兩年沒有訊號"
  st.caption(f"接近度 {snap['接近度']:.0f}／100　｜　{last_sig}" + (f"　｜　卡關：{snap['卡關']}" if snap["卡關"] else ""))
  st.plotly_chart(chart(d, p, trades, f"{code} {names.get(code, '')}｜近一年"))
  st.caption("▲黃＝進場訊號（訊號日）　●紅＝隔日開盤進場　✕綠＝出場（滑鼠移上去看原因）　◆青＝持倉中的加碼條件")


def _backtest_tab(fetch, groups, names, p: Params):
  c1, c2, c3 = st.columns([3, 1, 1])
  codes = parse_codes(c1.text_input("回測代號（可多檔）", "2330 2454 2317 2382 3231 2308", key="ts_bt_codes"))
  rng = c2.selectbox("期間", ["2y", "5y", "10y"], index=1, key="ts_bt_rng")
  pos = c3.slider("每筆資金比例", 0.1, 1.0, 0.2, 0.1, key="ts_bt_pos")
  if not st.button("🧪 開始回測", type="primary", key="ts_bt_go"):
    st.info("回測規則：訊號隔天開盤進場，依 −3% 停損／跌破 20MA／+1.5R 停利一半＋10MA 移動停利／時間停損出場，扣手續費與證交稅。")
    return
  market = _market(fetch, rng)
  data = load_many(fetch, codes, rng)
  all_trades: List[Trade] = []
  per = []
  for code, df in data.items():
    tr = backtest(_prepare(df, p, market), p, code)
    all_trades += tr
    s = stats(tr, pos)
    per.append({"代號": code, "名稱": names.get(code, ""), "交易次數": s.get("交易次數", 0),
                "勝率%": s.get("勝率", np.nan) * 100 if s else np.nan,
                "平均報酬%": s.get("平均報酬", np.nan) * 100 if s else np.nan,
                "獲利因子": s.get("獲利因子", np.nan) if s else np.nan})
  s = stats(all_trades, pos)
  if not s:
    st.warning("這段期間沒有完成的交易。條件很嚴，訊號本來就少；可以加長期間、增加檔數，或在參數裡放寬。")
    return
  m = st.columns(5)
  m[0].metric("交易次數", s["交易次數"])
  m[1].metric("勝率", f"{s['勝率'] * 100:.1f}%")
  m[2].metric("平均每筆", f"{s['平均報酬'] * 100:+.2f}%")
  m[3].metric("獲利因子", "∞" if s["獲利因子"] == float("inf") else f"{s['獲利因子']:.2f}")
  m[4].metric("最大回撤", f"{s['最大回撤'] * 100:.1f}%")
  m = st.columns(5)
  m[0].metric("平均獲利", f"{s['平均獲利'] * 100:+.2f}%")
  m[1].metric("平均虧損", f"{s['平均虧損'] * 100:+.2f}%")
  m[2].metric("平均持有", f"{s['平均持有天數']:.1f} 天")
  m[3].metric("最長連虧", f"{s['最長連虧']} 筆")
  m[4].metric("資金曲線", f"{(s['資金曲線終值'] - 1) * 100:+.1f}%")
  eq = equity_curve(all_trades, pos)
  fig = go.Figure(go.Scatter(x=eq.index, y=(eq - 1) * 100, mode="lines+markers", line=dict(color="#fab005")))
  fig.update_layout(template="plotly_dark", height=320, margin=dict(l=10, r=10, t=40, b=10),
                    title=f"資金曲線（每筆投入 {pos * 100:.0f}% 資金複利，依出場日排序；忽略同時持倉）",
                    yaxis_title="累積報酬 %")
  st.plotly_chart(fig)
  st.markdown("**各檔表現**")
  st.dataframe(pd.DataFrame(per), width="stretch", hide_index=True, column_config={
      "勝率%": st.column_config.NumberColumn(format="%.1f"),
      "平均報酬%": st.column_config.NumberColumn(format="%.2f"),
      "獲利因子": st.column_config.NumberColumn(format="%.2f")})
  st.markdown("**交易明細**")
  tf = trades_frame(all_trades, names).sort_values("進場日", ascending=False)
  st.dataframe(tf, width="stretch", hide_index=True, column_config={
      "進場價": st.column_config.NumberColumn(format="%.2f"),
      "平均出場價": st.column_config.NumberColumn(format="%.2f"),
      "報酬%": st.column_config.NumberColumn(format="%.2f")})
  reasons = tf["出場原因"].value_counts()
  st.caption("出場原因：" + "、".join(f"{k} {v} 筆" for k, v in reasons.items()))
  st.download_button("⬇️ 下載交易明細 CSV", tf.to_csv(index=False).encode("utf-8-sig"),
                     "three_signal_trades.csv", "text/csv", key="ts_bt_dl")


def _size_tab(p: Params):
  st.markdown("用「每筆固定風險」反推部位：停損距離寬，部位自動變小。")
  a, b, c, d = st.columns(4)
  cap = a.number_input("總資金（元）", 10_000, 1_000_000_000, 150_000, 10_000, key="ts_sz_cap")
  risk = b.slider("每筆風險 %", 0.25, 3.0, 1.0, 0.25, key="ts_sz_risk") / 100
  price = c.number_input("進場價", 1.0, 100_000.0, 100.0, 0.5, key="ts_sz_px")
  stop = d.number_input("停損價", 0.5, 100_000.0, round(100.0 * (1 - p.stop_pct), 2), 0.5, key="ts_sz_stop")
  if stop >= price:
    st.error("停損價要低於進場價。")
    return
  dist = (price - stop) / price
  amount = cap * risk / dist
  cap20 = cap * 0.2
  shares = int(amount // price)
  m = st.columns(4)
  m[0].metric("停損距離", f"{dist * 100:.2f}%")
  m[1].metric("可承擔虧損", f"{cap * risk:.0f} 元")
  m[2].metric("風險法部位", f"{amount:.0f} 元")
  m[3].metric("可買股數", f"{shares} 股（{shares // 1000} 張＋{shares % 1000} 股）")
  if amount > cap20:
    st.info(f"風險法算出的部位超過總資金 2 成（{cap20:.0f} 元）。依 PDF 原則以 2 成為上限："
            f"{int(cap20 // price)} 股。")
  if amount > cap:
    st.warning("部位超過總資金，代表停損設得太近，請重新檢查停損價。")
  st.caption("連虧 3 筆：暫停一週，檢查規則是否失效，不要加大部位凹回來。")
