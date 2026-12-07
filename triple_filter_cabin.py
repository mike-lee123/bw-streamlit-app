"""第 31 艙「🧭 MACD×KD×RSI 三關過濾艙」。

來源：桌面「MACD+KD+RSI.pdf」（把三個指標當過濾工具，不當預測工具：三關都過、量也對才進場，少一關就不做）。
文章沒給數字的地方（量縮、拉回、背離、出場）在這裡補成固定定義，才能掃描與回測。
這段 docstring 是規則的唯一來源，畫面上的「📖 規則」分頁照抄這裡。

一、做多四關（同一天全部成立才算訊號）
  ① MACD 關：MACD(12,26,9) 柱狀體 > 0（紅柱），且 DIF ≥ −收盤 × 0.3%（在零軸上方或快突破零軸）。
     零軸下方的黃金交叉只算「搶反彈」，不過關。
  ② KD 關：KD(9,3,3) 今天 K < 80，且符合下面任一種：
     乾淨交叉：近 3 天內 K 由下往上穿過 D，交叉當天 20 < K < 80，今天 K 仍 > D。
     鈍化回檔：先有 K 連續 ≥ 3 天 > 80 而且收盤在 20MA 之上（高檔鈍化＝強勢股），
               之後第一次跌出 80 發生在近 10 天內，今天收盤仍在 20MA 之上。
     K ≥ 80 正在鈍化：強但不追，列「🟣 強勢鈍化」觀察。K 連續 ≥ 3 天 < 20：低檔鈍化，不抄底。
  ③ RSI 關：沒有頂背離。RSI(14，Wilder 平滑)。
     頂背離＝近 5 天最高收盤 ≥ 前 6～30 天最高收盤（股價創新高），
             但近 5 天最高 RSI 比前 6～30 天最高 RSI 低 2 以上（RSI 沒創新高）。
     底背離（反過來看最低）只標示，不當進場理由。
  ④ 拉回量縮：今天收黑（收盤 ≤ 昨收）或盤中碰到 5MA；成交量 < 前 5 日均量；收盤仍在 20MA 之上。
     文章的「均價線」是盤中指標，日 K 用「收盤站在 20MA 之上」代替。
  交叉當天不進：今天剛發生 MACD 柱狀體翻正或 KD 黃金交叉，不算訊號（等隔天以後拉回）。

二、濾網（可在畫面上關閉）
  F1 大盤配合：加權指數收盤 > 20MA。
  F3 流動性：20 日平均成交值 > 5,000 萬元，且股價 > 20 元。

三、空方與底部（只標示，不做空、不回測）
  頂部三到位：近 3 天內 RSI 頂背離 ＋ MACD 死亡交叉 ＋ K 跌破 80 → 持股考慮減碼。
  底部三到位：近 3 天內 RSI 底背離 ＋ MACD 黃金交叉 ＋ K 帶量（量 ≥ 前 5 日均量）突破 20 → 開始觀察。

四、出場（文章沒寫，這裡補的；回測照這個順序判斷）
  進場：訊號日的隔天開盤價買進。
  X1 停損：盤中跌到「進場價 −5%」就出（跳空開更低則以開盤價出）。
  X2 MACD 死亡交叉：收盤時柱狀體轉負，隔天開盤出。
  X3 跌破 20MA：收盤 < 20MA，隔天開盤出。
  X4 持有上限：持有滿 10 個交易日（文章：三天到兩週），第 10 天收盤出。
  同一檔一次只持有一筆。交易成本：買賣手續費 0.1425%（可打折），賣出證交稅 0.3%。

教學與研究用途，不構成投資建議。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import three_signal_cabin as ts   # 共用下載、快取、回測統計

UP, DN = "#e03131", "#2f9e44"   # 台灣習慣：紅漲綠跌


@dataclass
class Params:
  zero_near: float = 0.003     # DIF ≥ −收盤 × 這個比例算「快突破零軸」
  kd_lo: float = 20.0
  kd_hi: float = 80.0
  kd_cross_days: int = 3       # 乾淨交叉需在近幾天內
  dull_days: int = 3           # 連續幾天算鈍化
  pullback_days: int = 10      # 跌出 80 需在近幾天內
  div_recent: int = 5
  div_window: int = 30
  div_tol: float = 2.0
  vol_shrink: float = 1.0      # 量 < 前 5 日均量 × 這個倍數
  use_market: bool = True
  use_liquidity: bool = True
  min_turnover: float = 5e7
  min_price: float = 20.0
  stop_pct: float = 0.05
  max_hold: int = 10
  fee: float = 0.001425
  fee_discount: float = 1.0
  tax: float = 0.003


def _run_length(mask: pd.Series) -> pd.Series:
  """連續幾天成立（今天不成立＝0）。"""
  m = mask.fillna(False).astype(bool)
  grp = (~m).cumsum()
  return m.astype(int).groupby(grp).cumsum()


def _recent(s: pd.Series, n: int) -> pd.Series:
  return s.fillna(False).astype(float).rolling(n, min_periods=1).max() > 0


def add_indicators(df: pd.DataFrame, p: Params) -> pd.DataFrame:
  d = df.copy()
  c, h, l, v = d["Close"], d["High"], d["Low"], d["Volume"].fillna(0)

  ema12 = c.ewm(span=12, adjust=False).mean()
  ema26 = c.ewm(span=26, adjust=False).mean()
  d["DIF"] = ema12 - ema26
  d["DEA"] = d["DIF"].ewm(span=9, adjust=False).mean()
  d["HIST"] = d["DIF"] - d["DEA"]
  d["MA5"] = c.rolling(5).mean()
  d["MA20"] = c.rolling(20).mean()
  d["VOL5"] = v.rolling(5).mean().shift(1)
  d["VOL_RATIO"] = v / d["VOL5"].replace(0, np.nan)
  d["TURNOVER20"] = (c * v).rolling(20).mean()

  low9, high9 = l.rolling(9).min(), h.rolling(9).max()
  rsv = ((c - low9) / (high9 - low9).replace(0, np.nan) * 100).fillna(50).to_numpy()
  k = np.full(len(d), 50.0)
  dd = np.full(len(d), 50.0)
  for i in range(1, len(d)):
    k[i] = k[i - 1] * 2 / 3 + rsv[i] / 3
    dd[i] = dd[i - 1] * 2 / 3 + k[i] / 3
  d["K"], d["D"] = k, dd
  K, D = d["K"], d["D"]

  delta = c.diff()
  gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
  loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
  d["RSI"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
  d["RSI"] = d["RSI"].fillna(100.0).where(loss.notna(), np.nan)
  rsi = d["RSI"]

  above20 = (c >= d["MA20"]).fillna(False)

  # ① MACD
  d["DIF_PCT"] = d["DIF"] / c * 100
  d["MACD_GC"] = (d["HIST"] > 0) & (d["HIST"].shift(1) <= 0)
  d["MACD_DC"] = (d["HIST"] < 0) & (d["HIST"].shift(1) >= 0)
  d["G1"] = (d["HIST"] > 0) & (d["DIF"] >= -p.zero_near * c)

  # ② KD
  kd_gc = (K > D) & (K.shift(1) <= D.shift(1))
  d["KD_GC"] = kd_gc
  clean_cross = kd_gc & (K > p.kd_lo) & (K < p.kd_hi)
  d["KD_CLEAN"] = _recent(clean_cross, p.kd_cross_days) & (K > D) & (K < p.kd_hi)
  hi = K > p.kd_hi
  run_hi = _run_length(hi & above20)
  d["KD_HI_RUN"] = _run_length(hi)
  d["KD_DULL_HI"] = d["KD_HI_RUN"] >= p.dull_days
  exit80 = (~hi) & (run_hi.shift(1, fill_value=0) >= p.dull_days)
  d["KD_EXIT80"] = exit80
  d["KD_PULLBACK"] = _recent(exit80, p.pullback_days) & (K < p.kd_hi) & above20
  d["KD_DULL_LO"] = _run_length(K < p.kd_lo) >= p.dull_days
  d["G2"] = (d["KD_CLEAN"] | d["KD_PULLBACK"]) & (K < p.kd_hi)

  # ③ RSI 背離
  w, W = p.div_recent, p.div_window
  c_hi, c_hi0 = c.rolling(w).max(), c.shift(w).rolling(W - w).max()
  r_hi, r_hi0 = rsi.rolling(w).max(), rsi.shift(w).rolling(W - w).max()
  c_lo, c_lo0 = c.rolling(w).min(), c.shift(w).rolling(W - w).min()
  r_lo, r_lo0 = rsi.rolling(w).min(), rsi.shift(w).rolling(W - w).min()
  d["TOP_DIV"] = ((c_hi >= c_hi0) & (r_hi < r_hi0 - p.div_tol)).fillna(False)
  d["BOT_DIV"] = ((c_lo <= c_lo0) & (r_lo > r_lo0 + p.div_tol)).fillna(False)
  d["G3"] = ~d["TOP_DIV"]

  # ④ 拉回量縮
  d["PULLBACK"] = ((c <= c.shift(1)) | (l <= d["MA5"])).fillna(False)
  d["VOL_SHRINK"] = (d["VOL_RATIO"] < p.vol_shrink).fillna(False)
  d["G4"] = d["PULLBACK"] & d["VOL_SHRINK"] & above20
  d["CROSS_DAY"] = d["MACD_GC"] | kd_gc

  d["F3"] = ((d["TURNOVER20"] > p.min_turnover) & (c > p.min_price)).fillna(False)

  # 空方／底部標示
  n = p.kd_cross_days
  k_dn80 = (K < p.kd_hi) & (K.shift(1) >= p.kd_hi)
  k_up20 = (K > p.kd_lo) & (K.shift(1) <= p.kd_lo) & (d["VOL_RATIO"] >= 1)
  d["TOP3"] = _recent(d["TOP_DIV"], n) & _recent(d["MACD_DC"], n) & _recent(k_dn80, n)
  d["BOT3"] = _recent(d["BOT_DIV"], n) & _recent(d["MACD_GC"], n) & _recent(k_up20, n)
  for col in ("G1", "G2", "G3", "G4", "CROSS_DAY", "MACD_GC", "MACD_DC", "KD_GC"):
    d[col] = d[col].fillna(False).astype(bool)
  return d


def attach_market(d: pd.DataFrame, market: Optional[pd.DataFrame]) -> pd.DataFrame:
  return ts.attach_market(d, market)


def setup_ok(d: pd.DataFrame) -> pd.Series:
  return d["G1"] & d["G2"] & d["G3"]


def filters_ok(d: pd.DataFrame, p: Params) -> pd.Series:
  ok = pd.Series(True, index=d.index)
  if p.use_market:
    ok &= d["F1"].astype(bool)
  if p.use_liquidity:
    ok &= d["F3"].astype(bool)
  return ok


def final_signal(d: pd.DataFrame, p: Params) -> pd.Series:
  return (setup_ok(d) & d["G4"] & ~d["CROSS_DAY"] & filters_ok(d, p)).fillna(False)


def kd_pattern(last: pd.Series, p: Params) -> str:
  if bool(last["KD_DULL_HI"]):
    return "高檔鈍化"
  if bool(last["KD_DULL_LO"]):
    return "低檔鈍化"
  if bool(last["KD_PULLBACK"]):
    return "鈍化後回檔"
  if bool(last["KD_CLEAN"]):
    return "乾淨交叉"
  return "K>D" if last["K"] > last["D"] else "K<D"


# ==============================================================================
# 回測
# ==============================================================================

def backtest(d: pd.DataFrame, p: Params, code: str = "") -> List[ts.Trade]:
  sig = final_signal(d, p).to_numpy()
  o, h, l, c = (d[x].to_numpy() for x in ("Open", "High", "Low", "Close"))
  hist, ma20 = d["HIST"].to_numpy(), d["MA20"].to_numpy()
  idx, n = d.index, len(d)
  buy_cost = p.fee * p.fee_discount
  sell_cost = p.fee * p.fee_discount + p.tax
  trades: List[ts.Trade] = []
  i = 0
  while i < n - 1:
    if not sig[i]:
      i += 1
      continue
    j = i + 1
    entry = o[j]
    if not entry or math.isnan(entry):
      i += 1
      continue
    t = ts.Trade(code, idx[j], float(entry))
    stop = entry * (1 - p.stop_pct)
    exit_px, reason, pending, k = None, "", None, j
    for k in range(j, n):
      if pending:
        exit_px, reason = o[k], pending
        break
      if l[k] <= stop:
        exit_px, reason = (min(o[k], stop) if k > j else stop), f"停損 −{p.stop_pct * 100:.0f}%"
        break
      if k - j + 1 >= p.max_hold:
        exit_px, reason = c[k], f"持有滿 {p.max_hold} 天"
        break
      if hist[k] < 0:
        pending = "MACD 死亡交叉"
      elif not math.isnan(ma20[k]) and c[k] < ma20[k]:
        pending = "跌破 20MA"
    if exit_px is None:
      exit_px, reason, k = c[n - 1], "持有中（以最新收盤計）", n - 1
    t.exit_date, t.exit_price, t.reason = idx[k], float(exit_px), reason
    t.ret = exit_px * (1 - sell_cost) / (entry * (1 + buy_cost)) - 1
    t.days = k - j + 1
    trades.append(t)
    i = k + 1
  return trades


# ==============================================================================
# 掃描
# ==============================================================================

STATUS_ORDER = {"🟢 今日進場訊號": 0, "🔵 三關過・等拉回量縮": 1, "🟣 強勢鈍化（不追）": 2,
                "🟡 差一關": 3, "⚪ 不做": 4}
MARK = lambda x: "✅" if bool(x) else "❌"


def gaps_of(last: pd.Series, p: Params) -> List[str]:
  g = []
  if not last["G1"]:
    if last["HIST"] <= 0:
      g.append("① MACD 柱狀體為負")
    else:
      g.append("① DIF 在零軸下方 %.1f%%（只是反彈）" % last["DIF_PCT"])
  if not last["G2"]:
    pat = kd_pattern(last, p)
    if pat == "高檔鈍化":
      g.append("② KD 高檔鈍化中，等第一次跌出 80")
    elif pat == "低檔鈍化":
      g.append("② KD 低檔鈍化，不抄底")
    elif last["K"] >= p.kd_hi:
      g.append("② K %.0f ≥ %.0f，強但不追（等鈍化後回檔）" % (last["K"], p.kd_hi))
    else:
      g.append("② KD 沒有近期乾淨交叉／鈍化回檔（K %.0f D %.0f）" % (last["K"], last["D"]))
  if not last["G3"]:
    g.append("③ RSI 頂背離，動能減弱不追")
  if not last["G4"]:
    why = []
    if not last["PULLBACK"]:
      why.append("沒拉回")
    if not last["VOL_SHRINK"]:
      why.append("量比 %.2f 沒縮" % last["VOL_RATIO"] if pd.notna(last["VOL_RATIO"]) else "量比無資料")
    if not (last["Close"] >= last["MA20"]):
      why.append("跌破 20MA")
    g.append("④ " + "、".join(why or ["未成立"]))
  if bool(last["CROSS_DAY"]):
    g.append("今天剛交叉，等隔天以後拉回")
  return g


def snapshot(code: str, d: pd.DataFrame, p: Params) -> dict:
  last = d.iloc[-1]
  sig = final_signal(d, p)
  flt = bool(filters_ok(d, p).iloc[-1])
  n_gate = int(last["G1"]) + int(last["G2"]) + int(last["G3"])
  if bool(sig.iloc[-1]):
    status = "🟢 今日進場訊號"
  elif n_gate == 3 and flt:
    status = "🔵 三關過・等拉回量縮"
  elif bool(last["KD_DULL_HI"]) and bool(last["G1"]) and last["Close"] >= last["MA20"]:
    status = "🟣 強勢鈍化（不追）"
  elif n_gate == 2 and flt:
    status = "🟡 差一關"
  else:
    status = "⚪ 不做"
  warns = [t for col, t in (("TOP3", "頂部三到位・考慮減碼"), ("TOP_DIV", "RSI 頂背離"),
                            ("BOT3", "底部三到位・開始觀察"), ("BOT_DIV", "RSI 底背離"),
                            ("KD_DULL_LO", "低檔鈍化")) if bool(last[col])]
  if "頂部三到位・考慮減碼" in warns:
    warns.remove("RSI 頂背離")
  if "底部三到位・開始觀察" in warns:
    warns.remove("RSI 底背離")
  gaps = gaps_of(last, p)
  if p.use_market and not last["F1"]:
    gaps.append("大盤在 20MA 之下")
  if p.use_liquidity and not last["F3"]:
    gaps.append("流動性不足")
  hits = sig[sig].index
  num = lambda x: float(x) if pd.notna(x) else np.nan
  return {
      "狀態": status, "代號": code, "收盤": num(last["Close"]),
      "① MACD": MARK(last["G1"]), "② KD": MARK(last["G2"]), "③ RSI": MARK(last["G3"]),
      "④ 拉回量縮": MARK(last["G4"]), "大盤": MARK(last["F1"]), "流動性": MARK(last["F3"]),
      "三關": f"{n_gate}/3", "KD 型態": kd_pattern(last, p),
      "DIF%": num(last["DIF_PCT"]), "K": num(last["K"]), "D": num(last["D"]), "RSI": num(last["RSI"]),
      "量比": num(last["VOL_RATIO"]), "警訊": "、".join(warns), "卡關": "；".join(gaps),
      "上次訊號": str(hits[-1].date()) if len(hits) else "期間內無",
      "停損價": num(last["Close"]) * (1 - p.stop_pct),
  }


# ==============================================================================
# 圖
# ==============================================================================

def chart(d: pd.DataFrame, p: Params, trades: List[ts.Trade], title: str) -> go.Figure:
  d = d.iloc[-250:]
  start = d.index[0]
  fig = make_subplots(rows=5, cols=1, shared_xaxes=True, vertical_spacing=0.025,
                      row_heights=[0.44, 0.12, 0.15, 0.145, 0.145],
                      subplot_titles=(title, "成交量（橘線＝前 5 日均量）", "① MACD（零軸上方才算趨勢）",
                                      "② KD(9,3,3)", "③ RSI(14)"))
  fig.add_trace(go.Candlestick(x=d.index, open=d["Open"], high=d["High"], low=d["Low"], close=d["Close"],
                               increasing_line_color=UP, decreasing_line_color=DN, name="K 線"), 1, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["MA20"], line=dict(color="#fab005", width=1.3), name="20MA"), 1, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["MA5"], line=dict(color="#ff8787", width=1, dash="dash"), name="5MA"), 1, 1)
  s = d[final_signal(d, p)]
  fig.add_trace(go.Scatter(x=s.index, y=s["Low"] * 0.97, mode="markers", name="進場訊號",
                           marker=dict(symbol="triangle-up", size=13, color="#fcc419",
                                       line=dict(color="#000", width=1))), 1, 1)
  td = d[d["TOP_DIV"] & ~d["TOP_DIV"].shift(1, fill_value=False)]
  fig.add_trace(go.Scatter(x=td.index, y=td["High"] * 1.03, mode="markers", name="RSI 頂背離",
                           marker=dict(symbol="triangle-down", size=9, color="#be4bdb")), 1, 1)
  bd = d[d["BOT_DIV"] & ~d["BOT_DIV"].shift(1, fill_value=False)]
  fig.add_trace(go.Scatter(x=bd.index, y=bd["Low"] * 0.95, mode="markers", name="RSI 底背離",
                           marker=dict(symbol="star", size=9, color="#20c997")), 1, 1)
  tr = [t for t in trades if t.entry_date >= start]
  if tr:
    fig.add_trace(go.Scatter(x=[t.entry_date for t in tr], y=[t.entry for t in tr], mode="markers", name="進場",
                             marker=dict(symbol="circle", size=9, color=UP)), 1, 1)
    fig.add_trace(go.Scatter(x=[t.exit_date for t in tr], y=[t.exit_price for t in tr], mode="markers", name="出場",
                             text=[f"{t.reason}｜{t.ret * 100:+.1f}%" for t in tr], hoverinfo="text+x",
                             marker=dict(symbol="x", size=10, color=DN)), 1, 1)

  vcol = [UP if c >= o else DN for c, o in zip(d["Close"], d["Open"])]
  fig.add_trace(go.Bar(x=d.index, y=d["Volume"], marker_color=vcol, showlegend=False, name="量"), 2, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["VOL5"], line=dict(color="#fd7e14", width=1.2), showlegend=False,
                           name="前 5 日均量"), 2, 1)
  fig.add_trace(go.Bar(x=d.index, y=d["HIST"], marker_color=[UP if v > 0 else DN for v in d["HIST"]],
                       showlegend=False, name="柱狀體"), 3, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["DIF"], line=dict(color="#fab005", width=1.2), showlegend=False, name="DIF"), 3, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["DEA"], line=dict(color="#4dabf7", width=1.2), showlegend=False, name="DEA"), 3, 1)
  fig.add_hline(y=0, line=dict(color="#adb5bd", width=1), row=3, col=1)
  fig.add_trace(go.Scatter(x=d.index, y=d["K"], line=dict(color="#fab005", width=1.2), showlegend=False, name="K"), 4, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["D"], line=dict(color="#4dabf7", width=1.2), showlegend=False, name="D"), 4, 1)
  for y in (p.kd_lo, p.kd_hi):
    fig.add_hline(y=y, line=dict(color="#868e96", width=1, dash="dot"), row=4, col=1)
  fig.add_trace(go.Scatter(x=d.index, y=d["RSI"], line=dict(color="#e599f7", width=1.2), showlegend=False, name="RSI"), 5, 1)
  for y in (30, 70):
    fig.add_hline(y=y, line=dict(color="#868e96", width=1, dash="dot"), row=5, col=1)

  gaps = pd.date_range(d.index[0], d.index[-1]).difference(d.index)
  fig.update_xaxes(rangebreaks=[dict(values=gaps)], rangeslider_visible=False)
  fig.update_layout(template="plotly_dark", height=980, margin=dict(l=10, r=10, t=40, b=70),
                    legend=dict(orientation="h", yanchor="top", y=-0.04, x=0, font=dict(size=11)),
                    hovermode="x unified")
  for ann in fig.layout.annotations:
    ann.font.size = 12
  return fig


# ==============================================================================
# 介面
# ==============================================================================

def _params_ui() -> Params:
  p = Params()
  with st.expander("⚙️ 參數（預設值就是 PDF 的規則；文章沒寫的數字是補上的）", expanded=False):
    a, b, c = st.columns(3)
    with a:
      st.markdown("**濾網**")
      p.use_market = st.checkbox("F1 大盤 > 20MA", value=True, key="tf_f1")
      p.use_liquidity = st.checkbox("F3 流動性", value=True, key="tf_f3")
      p.min_turnover = st.number_input("20 日均成交值下限（萬元）", 0, 1_000_000, 5000, 500, key="tf_turn") * 1e4
      p.min_price = st.number_input("股價下限", 0.0, 10000.0, 20.0, 5.0, key="tf_px")
    with b:
      st.markdown("**三關＋量**")
      p.zero_near = st.slider("「快突破零軸」容許 DIF 低於零軸（% 股價）", 0.0, 2.0, 0.3, 0.1, key="tf_zero") / 100
      p.dull_days = st.slider("鈍化天數", 2, 6, 3, 1, key="tf_dull")
      p.pullback_days = st.slider("跌出 80 需在近幾天內", 3, 20, 10, 1, key="tf_pbd")
      p.div_tol = st.slider("背離容差（RSI 點數）", 0.0, 10.0, 2.0, 0.5, key="tf_div")
      p.vol_shrink = st.slider("量縮：量 < 前 5 日均量 ×", 0.5, 1.2, 1.0, 0.05, key="tf_vs")
    with c:
      st.markdown("**出場與成本（補充規則）**")
      p.stop_pct = st.slider("停損 %", 2.0, 10.0, 5.0, 0.5, key="tf_stop") / 100
      p.max_hold = st.slider("持有上限（交易日）", 3, 20, 10, 1, key="tf_hold")
      p.fee_discount = st.slider("手續費折數", 0.2, 1.0, 1.0, 0.05, key="tf_disc")
  return p


def _prepare(df: pd.DataFrame, p: Params, market: pd.DataFrame) -> pd.DataFrame:
  return attach_market(add_indicators(df, p), market)


def render_triple_filter_cabin(fetch: Callable, groups: Dict[str, List[str]], names: Dict[str, str],
                               universe: Optional[Callable] = None):
  st.subheader("🧭 MACD×KD×RSI 三關過濾艙")
  st.caption("把指標當過濾工具，不當預測工具：① MACD 零軸上方紅柱 → ② KD 乾淨交叉或鈍化後回檔 → ③ RSI 沒有頂背離 → "
             "④ 拉回量縮才進。少一關就不做。規則見「📖 規則」分頁。教學與研究用途，不構成投資建議。")
  p = _params_ui()
  tab_scan, tab_chart, tab_bt, tab_rules = st.tabs(["🔎 選股掃描", "📈 單檔檢查", "🧪 回測", "📖 規則"])
  with tab_scan:
    _scan_tab(fetch, groups, names, p, universe)
  with tab_chart:
    _chart_tab(fetch, names, p)
  with tab_bt:
    _backtest_tab(fetch, names, p)
  with tab_rules:
    st.markdown("```text\n" + (__doc__ or "").strip() + "\n```")


def _scan_tab(fetch, groups, names, p: Params, universe: Optional[Callable] = None):
  uni = ts._universe_frame(universe)
  g_names = ([ts.ALL_MARKET] if not uni.empty else []) + list(groups.keys())
  default = next((i for i, g in enumerate(g_names) if "半導體" in g), 0)
  c1, c2 = st.columns([2, 3])
  grp = c1.selectbox("掃描清單", g_names + ["✍️ 自訂代號"], index=default, key="tf_scan_grp")
  meta = pd.DataFrame()
  if grp == ts.ALL_MARKET:
    a, b = c2.columns(2)
    markets = a.multiselect("市場", ["上市", "上櫃"], default=["上市", "上櫃"], key="tf_all_mkt")
    kinds_all = sorted(uni["類別"].unique())
    kinds = b.multiselect("類別", kinds_all, default=[k for k in ts.DEFAULT_KINDS if k in kinds_all], key="tf_all_kind")
    meta = uni[uni["市場"].isin(markets) & uni["類別"].isin(kinds)].reset_index(drop=True)
    codes = meta["代號"].tolist()
    st.caption(f"共 {len(codes):,} 檔。第一次下載約 {max(1, round(len(codes) / 100 * 15 / 60))} 分鐘；"
               "和第 30 艙共用同一天的下載快取，任一艙掃過後另一艙幾十秒就好。")
  elif grp == "✍️ 自訂代號":
    codes = ts.parse_codes(c2.text_input("代號（逗號或空白分隔）", "2330 2454 2317 3231 2382", key="tf_scan_codes"))
  else:
    codes = groups[grp]
    c2.caption(f"共 {len(codes)} 檔（Yahoo 日 K，快取 1 小時）。")

  if st.button("🚀 開始掃描", type="primary", key="tf_scan_go", disabled=not codes):
    _run_scan(fetch, names, p, grp, codes, meta)
  saved = st.session_state.get("tf_scan_saved")
  if not saved:
    st.info("選好清單後按「開始掃描」。")
    return
  if saved["params"] != vars(p):
    st.warning("參數已經改過，下面是用舊參數掃描的結果。要套用新參數請再按一次「開始掃描」。")
  _show_scan(saved, p)


def _run_scan(fetch, names, p: Params, grp: str, codes: List[str], meta: pd.DataFrame):
  market = ts._market(fetch, "2y")
  if grp == ts.ALL_MARKET:
    day = pd.Timestamp.now(tz="Asia/Taipei").strftime("%Y-%m-%d")
    raw = ts._batch_download(meta["yahoo"].tolist(), "1y", day)
    ymap = dict(zip(meta["yahoo"], meta["代號"]))
    data = {ymap[k]: v for k, v in raw.items() if k in ymap}
    info = meta.set_index("代號")
  else:
    data = ts.load_many(fetch, codes, "2y")
    info = None
  if not data:
    st.error("全部讀取失敗，可能是 Yahoo 限流，稍等幾分鐘再試。")
    return
  newest = max(df.index[-1] for df in data.values())
  items = [(c, df) for c, df in data.items() if df.index[-1] >= newest - pd.Timedelta(days=7)]
  rows = []
  bar = st.progress(0.0, text="分析中…")
  for i, (code, df) in enumerate(items, 1):
    try:
      row = snapshot(code, _prepare(df, p, market), p)
    except Exception:
      continue
    if info is not None and code in info.index:
      row["名稱"], row["類別"] = info.at[code, "名稱"], info.at[code, "類別"]
    else:
      row["名稱"] = names.get(code, "")
    rows.append(row)
    if i % 100 == 0 or i == len(items):
      bar.progress(i / len(items), text=f"分析中… {i:,}/{len(items):,}")
  bar.empty()
  res = pd.DataFrame(rows)
  if res.empty:
    st.error("沒有可分析的資料。")
    return
  res["_o"] = res["狀態"].map(STATUS_ORDER)
  res["_n"] = res["三關"].str[0].astype(int)
  res = res.sort_values(["_o", "_n", "RSI"], ascending=[True, False, False]).drop(columns=["_o", "_n"])
  front = [c for c in ("狀態", "代號", "名稱", "類別") if c in res.columns]
  res = res[front + [c for c in res.columns if c not in front]].reset_index(drop=True)
  st.session_state["tf_scan_saved"] = {
      "res": res, "params": dict(vars(p)), "group": grp, "asked": len(codes), "got": len(items),
      "time": pd.Timestamp.now(tz="Asia/Taipei").strftime("%Y-%m-%d %H:%M"), "data_date": str(newest.date()),
      "market": None if market.empty else (float(market["Close"].iloc[-1]),
                                           float(market["Close"].rolling(20).mean().iloc[-1])),
  }


GATE_COLS = [("① MACD", "① MACD 零軸上方紅柱"), ("② KD", "② KD 乾淨交叉／鈍化回檔"),
             ("③ RSI", "③ RSI 沒有頂背離"), ("④ 拉回量縮", "④ 拉回量縮站穩 20MA"),
             ("大盤", "F1 大盤 > 20MA"), ("流動性", "F3 流動性")]


def _show_scan(saved: dict, p: Params):
  res = saved["res"]
  st.caption(f"清單：{saved['group']}　｜　掃描時間 {saved['time']}　｜　資料日期 {saved['data_date']}")
  if saved["market"]:
    last, ma = saved["market"]
    st.markdown(f"**大盤**：加權 {last:.0f}，" + ("🔴 在 20MA 之上（大盤配合）" if last > ma else "🟢 在 20MA 之下（大盤不配合，少做）"))
  elif p.use_market:
    st.warning("抓不到加權指數，大盤濾網暫時視為通過。")
  k = st.columns(len(STATUS_ORDER))
  for col, s in zip(k, STATUS_ORDER):
    col.metric(s, int((res["狀態"] == s).sum()))

  n = len(res)
  stat = pd.DataFrame([{"關卡": label, "通過檔數": int((res[col] == "✅").sum()),
                        "通過比例": int((res[col] == "✅").sum()) / n if n else 0.0} for col, label in GATE_COLS])
  st.markdown("**📊 每一關通過幾檔**")
  st.dataframe(stat, hide_index=True, height=(len(stat) + 1) * 35 + 3, column_config={
      "通過比例": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1)})

  alerts = res[res["警訊"].str.contains("三到位", na=False)]
  if not alerts.empty:
    with st.expander(f"⚠️ 頂部／底部三到位 {len(alerts)} 檔", expanded=False):
      st.dataframe(alerts[["代號", "名稱", "收盤", "警訊", "RSI", "K"]], hide_index=True, width="stretch")

  st.markdown("**全部結果**（依狀態、過關數排序）")
  f1, f2 = st.columns([3, 2])
  pick = f1.multiselect("狀態", list(STATUS_ORDER), default=list(STATUS_ORDER)[:4], key="tf_view_status")
  q = f2.text_input("搜尋代號／名稱", "", key="tf_view_q").strip()
  view = res[res["狀態"].isin(pick)]
  if q:
    view = view[view["代號"].str.contains(q, case=False) | view["名稱"].astype(str).str.contains(q, case=False)]
  st.dataframe(view, width="stretch", hide_index=True, column_config={
      "收盤": st.column_config.NumberColumn(format="%.2f"),
      "DIF%": st.column_config.NumberColumn(format="%.2f"),
      "K": st.column_config.NumberColumn(format="%.0f"), "D": st.column_config.NumberColumn(format="%.0f"),
      "RSI": st.column_config.NumberColumn(format="%.0f"), "量比": st.column_config.NumberColumn(format="%.2f"),
      "停損價": st.column_config.NumberColumn(format="%.2f")})
  st.download_button("⬇️ 下載掃描結果 CSV", res.to_csv(index=False).encode("utf-8-sig"),
                     "triple_filter_scan.csv", "text/csv", key="tf_scan_dl")
  st.caption(f"成功分析 {saved['got']:,}／{saved['asked']:,} 檔，顯示 {len(view):,} 檔。"
             f"停損價＝收盤 −{p.stop_pct * 100:.0f}%。處置股、除權息、財報日請自行排除。")


def _chart_tab(fetch, names, p: Params):
  code = ts.parse_codes(st.text_input("代號", "2330", key="tf_chart_code") or "2330")
  if not code:
    return
  code = code[0]
  df = ts._cached_fetch(fetch, code, "2y")
  if df.empty or len(df) < 80:
    st.error(f"讀不到 {code} 的日 K（或資料不足 80 天）。")
    return
  d = _prepare(df, p, ts._market(fetch, "2y"))
  snap = snapshot(code, d, p)
  st.markdown(f"**{code} {names.get(code, '')}**　{snap['狀態']}")
  cols = st.columns(6)
  for col, key in zip(cols, ["① MACD", "② KD", "③ RSI", "④ 拉回量縮", "大盤", "流動性"]):
    col.metric(key, snap[key])
  st.caption(f"DIF {snap['DIF%']:+.2f}%｜KD 型態：{snap['KD 型態']}（K {snap['K']:.0f}／D {snap['D']:.0f}）｜"
             f"RSI {snap['RSI']:.0f}｜量比 {snap['量比']:.2f}｜上次訊號 {snap['上次訊號']}")
  if snap["卡關"]:
    st.info("卡關：" + snap["卡關"])
  if snap["警訊"]:
    st.warning("⚠️ " + snap["警訊"])
  st.plotly_chart(chart(d, p, backtest(d, p, code), f"{code} {names.get(code, '')}｜近一年"))
  st.caption("▲黃＝進場訊號（訊號日）　●紅＝隔日開盤進場　✕綠＝出場　▼紫＝RSI 頂背離　★青＝RSI 底背離")


def _backtest_tab(fetch, names, p: Params):
  c1, c2, c3 = st.columns([3, 1, 1])
  codes = ts.parse_codes(c1.text_input("回測代號（可多檔）", "2330 2454 2317 2382 3231 2308", key="tf_bt_codes"))
  rng = c2.selectbox("期間", ["2y", "5y", "10y"], index=1, key="tf_bt_rng")
  pos = c3.slider("每筆資金比例", 0.1, 1.0, 0.2, 0.1, key="tf_bt_pos")
  if not st.button("🧪 開始回測", type="primary", key="tf_bt_go"):
    st.info(f"回測規則：訊號隔天開盤進場；−{p.stop_pct * 100:.0f}% 停損／MACD 死亡交叉／跌破 20MA 隔天開盤出／"
            f"持有滿 {p.max_hold} 天出場，扣手續費與證交稅。")
    return
  market = ts._market(fetch, rng)
  data = ts.load_many(fetch, codes, rng)
  all_trades, per = [], []
  for code, df in data.items():
    tr = backtest(_prepare(df, p, market), p, code)
    all_trades += tr
    s = ts.stats(tr, pos)
    per.append({"代號": code, "名稱": names.get(code, ""), "交易次數": s.get("交易次數", 0),
                "勝率%": s["勝率"] * 100 if s else np.nan, "平均報酬%": s["平均報酬"] * 100 if s else np.nan,
                "獲利因子": s["獲利因子"] if s else np.nan})
  s = ts.stats(all_trades, pos)
  if not s:
    st.warning("這段期間沒有完成的交易。四關全過的訊號本來就少，可以加長期間、增加檔數或放寬參數。")
    return
  m = st.columns(5)
  m[0].metric("交易次數", s["交易次數"])
  m[1].metric("勝率", f"{s['勝率'] * 100:.1f}%")
  m[2].metric("平均每筆", f"{s['平均報酬'] * 100:+.2f}%")
  m[3].metric("獲利因子", "∞" if s["獲利因子"] == float("inf") else f"{s['獲利因子']:.2f}")
  m[4].metric("最大回撤", f"{s['最大回撤'] * 100:.1f}%")
  m = st.columns(4)
  m[0].metric("平均獲利", f"{s['平均獲利'] * 100:+.2f}%")
  m[1].metric("平均虧損", f"{s['平均虧損'] * 100:+.2f}%")
  m[2].metric("平均持有", f"{s['平均持有天數']:.1f} 天")
  m[3].metric("資金曲線", f"{(s['資金曲線終值'] - 1) * 100:+.1f}%")
  eq = ts.equity_curve(all_trades, pos)
  fig = go.Figure(go.Scatter(x=eq.index, y=(eq - 1) * 100, mode="lines+markers", line=dict(color="#fab005")))
  fig.update_layout(template="plotly_dark", height=320, margin=dict(l=10, r=10, t=40, b=10),
                    title=f"資金曲線（每筆投入 {pos * 100:.0f}% 資金複利，依出場日排序；忽略同時持倉）",
                    yaxis_title="累積報酬 %")
  st.plotly_chart(fig)
  st.dataframe(pd.DataFrame(per), width="stretch", hide_index=True, column_config={
      "勝率%": st.column_config.NumberColumn(format="%.1f"),
      "平均報酬%": st.column_config.NumberColumn(format="%.2f"),
      "獲利因子": st.column_config.NumberColumn(format="%.2f")})
  tf = ts.trades_frame(all_trades, names).drop(columns=["停利一半", "加碼點"]).sort_values("進場日", ascending=False)
  st.dataframe(tf, width="stretch", hide_index=True, column_config={
      "進場價": st.column_config.NumberColumn(format="%.2f"),
      "平均出場價": st.column_config.NumberColumn(format="%.2f"),
      "報酬%": st.column_config.NumberColumn(format="%.2f")})
  st.caption("出場原因：" + "、".join(f"{k} {v} 筆" for k, v in tf["出場原因"].value_counts().items()))
  st.download_button("⬇️ 下載交易明細 CSV", tf.to_csv(index=False).encode("utf-8-sig"),
                     "triple_filter_trades.csv", "text/csv", key="tf_bt_dl")
