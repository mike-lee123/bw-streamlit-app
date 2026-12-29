"""每日綜合戰情總結艙的「各艙訊號矩陣」與圖表式報告。

把各艙的核心判斷改寫成逐檔的多／空／中性訊號（+1／−1／0），讓總結艙一次看到：
  - 每檔股票在 22 個艙位規則下的訊號（熱力圖）
  - 每個艙位在族群裡偏多／偏空的比例（廣度圖）
  - 大盤 8 票、風控資金配置、加權指數支撐壓力（圖表）
全部是固定規則，每一格都能追回是哪一艙、哪條規則。app.py 的策略函式由 deps["bw"] 傳入。
36 個艙位在報告裡的角色見 COVERAGE（大盤層級的第 32 艙恐慌監測見 panic_status，不進個股矩陣）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

UP, DN, FLAT = "#e03131", "#2f9e44", "#868e96"   # 台灣習慣：紅多綠空

# (欄位鍵, 艙位, 規則說明)
CABINS = [
  ("spot", "📈 現貨大聯軍", "RSI 底背離、RSI≥75、或活躍籌碼≥65 且站上 CYC20 → 多；跌破 13MA 且 RSI<40 → 空"),
  ("escape", "📈 現貨・逃頂SOP", "MACD 柱由正翻負、或收盤跌破 CYC5 → 空；其餘中性（只出空方警報）"),
  ("cyc", "🎯 CYC回踩", "站上 60MA、低點回踩 20 日 CYC 成本線且量縮 → 多；收盤 < CYC20×0.95 → 空"),
  ("horse", "🚀 四維黑馬", "站上 CYC20、量增 1.1 倍、活躍籌碼≥75、KD 或 MACD 翻多：≥3 項 → 多；0 項 → 空"),
  ("mtf", "⚡ 多週期共振", "日 K 與週 K 都站上 60 期均線 → 多；都在下方 → 空（原艙用 15／60 分 K，這裡以日／週 K 代替）"),
  ("gap", "⚡ 第一缺口", "今日跳空向上 → 多；跳空向下 → 空"),
  ("s2560", "📊 2560量價共振", "收盤站上 25MA 且 25MA 上揚、5 日均量 > 60 日均量 → 多；跌破 25MA 且 25MA 下彎 → 空"),
  ("boll", "📈 布林雙軌共振", "站上 50 日布林中軌且收在 12 日中軌之上 → 多；跌破 50 日中軌且收在 12 日下軌（1.8σ）之下 → 空"),
  ("macd", "🎯 MACD強化版", "日線 EMA20 上揚＋MACD(6,13,9) 金叉＋盈虧比 ≥1.5 → 多；EMA20 下彎且 DIF<DEA → 空"),
  ("fib", "📈 Fibonacci回撤", "回撤 0.382～0.618 區止穩＋RSI／MACD 轉強＋實體紅 K → 多；收盤跌破 0.786 回撤 → 空"),
  ("comb", "💥 量能斜率扣底", "AAA 放量突破或 AA 量縮回穩 → 多；收盤跌破 60MA → 空"),
  ("master", "🌐 全策略總合指揮", "共振分數 ≥4 → 多；只有基本 1 分且跌破 13MA → 空"),
  ("ma13", "📐 13MA的魔力", "收盤站上 13MA、K>50、MACD 柱>0 三者同向 → 多；三者同為空 → 空"),
  ("box", "📦 箱型 × n² Gate", "PASS（確認突破上一階 n²）→ 多；假突破或跌破箱底 → 空"),
  ("opt", "🦅 選擇權大師・四正四誤", "布林突破／回測均線買點／大師起飛／強勢持有 → 多；高檔捨得或跌破 60 日高點×0.9 → 空"),
  ("radar", "📡 法說會籌碼雷達", "法人 5 日買超 → 多；賣超 → 空（只涵蓋雷達自選股，其餘中性）"),
  ("triple", "🧭 MACD×KD×RSI 三關", "MACD 零軸上方紅柱＋KD 乾淨交叉或鈍化後回檔＋RSI 無頂背離（三關全過）→ 多；"
   "頂部三到位（RSI 頂背離＋MACD 死叉＋K 跌破 80），或 MACD 零軸下方且柱狀體為負 → 空"),
  ("three", "🎯 MACD×布林×20MA 三條件", "C1～C6 六條件＋週線、流動性濾網同日成立 → 多；收盤跌破 20MA 且 20MA 下彎 → 空"
   "（大盤濾網改由總結艙燈號負責，這裡不重複套用）"),
  ("wealth", "🌱 三條財富・週月線", "週線向上（收 > 10 週線且上彎、10 週 > 30 週）且月線向上（收 > 6 月線且上彎）→ 多；"
   "週線、月線都不是向上 → 空"),
  ("after", "🕑 盤後定價", "最新一天盤後定價：收盤價買不到（未成交買量 > 賣量）→ 多；收盤價賣不掉 → 空（14:30 前用前一交易日）"),
  ("gapre", "🕳️ 首缺口・日線", "日線偏多（收盤 > 上彎 20MA）且這段波段的首個向上缺口尚未回補 → 多；日線偏空 → 空"
   "（盤中 09:30 回檔轉強要 5 分 K，請在原艙看）"),
  ("s0930", "🌅 0930強勢股", "列入 0930 艙盤前候選名單 → 多；不出空方（需先在 0930 艙按「產生盤前候選名單」，否則整欄中性）"),
]
CABIN_KEYS = [k for k, _, _ in CABINS]
CABIN_NAME = {k: n for k, n, _ in CABINS}

# 各艙在總結報告裡的角色（附錄表）
COVERAGE = [
  ("📈 現貨大聯軍", "大盤投票＋個股矩陣", "加權均線排列、櫃買（富櫃50）均線排列兩票；個股矩陣「現貨大聯軍」「逃頂SOP」兩欄"),
  ("🎯 CYC回踩", "個股矩陣", "CYC20 成本線回踩"),
  ("🚀 四維黑馬", "個股矩陣", "四維度共振"),
  ("⚡ 多週期共振短線艙", "個股矩陣（日／週 K 代替）", "原艙需 15／60 分 K，總結艙一次掃全族群改用日、週 K"),
  ("⚡ 分時狙擊艙", "盤中監控", "分 K 即時訊號在本艙「⏱️ 盤中監控」，不進收盤報告"),
  ("⚡ 第一缺口", "個股矩陣＋進場時機", "跳空缺口；第三段「進場時機」"),
  ("🌐 全商品指揮", "大盤投票＋開盤前預測", "費半趨勢、VIX 兩票；夜盤、KOSPI 在第七段開盤前預測（原艙夜盤為示範值，不採用）"),
  ("⚔️ 選擇權", "大盤投票", "期交所 PCR 一票（原艙的固定 PCR／VIX 不採用，改抓期交所與 Yahoo 真實數據）"),
  ("📊 回測艙", "未採用", "績效為示範值"),
  ("🌌 九宮推演", "未採用", "示範用推演，非市場數據"),
  ("📊 2560量價共振", "個股矩陣", "25MA 扣抵＋量能"),
  ("📈 布林雙軌共振", "個股矩陣", "50 日與 12 日雙布林"),
  ("⚖️ 風控管理", "風控", "MATradingManager 計算每檔股數；第四段"),
  ("🎯 MACD強化版系統", "大盤投票＋個股矩陣", "加權 MACD 動能一票；個股 MACD(6,13,9) 進場條件"),
  ("📊 MACD互動圖表艙", "同 MACD強化版", "圖表艙，判斷規則與 MACD強化版相同"),
  ("📈 Fibonacci 回撤戰法", "個股矩陣＋明日觀察", "個股回撤買點；加權指數費波那契支撐壓力"),
  ("💥 量能斜率扣底艙", "個股矩陣", "AAA／AA 級"),
  ("🌐 全策略大聯軍總合指揮艙", "選股主分數", "共振分數決定入選門檻"),
  ("🌅 0930強勢股艙", "個股矩陣（需先在原艙產生名單）", "沿用同一工作階段在 0930 艙產生的盤前候選名單（入選 → 多）；沒產生過則整欄中性，不另外下載 20 日證交所資料"),
  ("🧠 AI投資研究團隊艙", "AI 研判（選用）", "規則報告之外，第八段可請 Claude 撰寫研判"),
  ("📈 多源即時量化研報艙", "未採用", "互動研報，非固定規則"),
  ("📐 13MA的魔力艙", "大盤投票＋個股矩陣＋出場", "13MA 多空開關一票；個股 13MA 狀態；持股出場線"),
  ("📡 法說會籌碼雷達艙", "籌碼確認＋個股矩陣", "法人賣超者剔除入選名單"),
  ("⚖️ 期現對照・13MA艙", "開盤前預測", "台指期夜盤在第七段；期現價差需永豐連線，不計票"),
  ("💱 台幣匯率×台股艙", "大盤投票", "股匯象限一票"),
  ("📋 每日綜合戰情總結艙", "本艙", "彙整"),
  ("🕑 盤後定價艙", "個股矩陣", "最新一天盤後定價的未成交買賣量：收盤價買不到 → 多、賣不掉 → 空（14:30 前為前一交易日）"),
  ("📦 箱型 × n² Gate艙", "個股矩陣", "箱型 n² 四道 Gate 決策"),
  ("🦅 選擇權大師艙（四重共振）", "個股矩陣", "四正四誤戰術狀態"),
  ("🎯 MACD×布林×20MA 三條件艙", "個股矩陣", "六條件同日成立才偏多（訊號很少）；跌破下彎的 20MA 偏空。全市場掃描與回測請在原艙"),
  ("🧭 MACD×KD×RSI 三關過濾艙", "個股矩陣", "三關全過 → 多；頂部三到位或 MACD 零軸下方綠柱 → 空（不看第 ④ 關拉回量縮）"),
  ("😱 恐慌監測艙", "大盤環境（參考，不計票）", "第一段附恐慌溫度：台指 VIX、PCR、融資維持率、跌停家數、外資台指期淨空單的恐慌升溫／見底訊號；不改變 8 票燈號（PCR 已在投票內）"),
  ("🌱 三條財富長期趨勢艙", "個股矩陣＋長期趨勢標籤", "週月線同時向上 → 多；選股名單標出屬於稀缺資產、AI 修路、AI 應用或非三大趨勢。基本面全市場篩選（營收、毛利、ROE、法人、大戶）請在原艙"),
  ("🤖 多艙會診 Agent艙", "AI 會診（不計票）", "由 Claude 呼叫各艙函式交叉比對；不進收盤報告的規則計分"),
  ("🕳️ 首缺口回檔轉強艙", "個股矩陣", "日線首缺口守住 → 多、日線偏空 → 空；09:30 回檔轉強的盤中確認與全市場掃描請在原艙"),
  ("⚖️ 估值與空方復盤艙", "估值與紀律（不計票）", "估值只列框架與風險、空方復盤用自己上傳的日志；都不產生多空訊號，不進收盤報告的規則計分"),
]


# ---------- 逐檔訊號 ----------
_AZ = None


def load_box_analyzer():
  """箱型分析程式（第 28 艙）。在主執行緒先載入一次，掃描執行緒共用。失敗回傳 None。"""
  global _AZ
  if _AZ is None:
    try:
      box_dir = Path(__file__).resolve().parent / "箱型整理"
      if str(box_dir) not in sys.path:
        sys.path.insert(0, str(box_dir))
      from box_common import LIVE_LOOKBACK, LIVE_MIN_TOUCH_GAP, load_analyzer, tw_tick_size
      _AZ = (load_analyzer(), tw_tick_size, LIVE_LOOKBACK, LIVE_MIN_TOUCH_GAP)
    except Exception:  # noqa: BLE001
      _AZ = False
  return _AZ or None


def _box_signal(df: pd.DataFrame, az) -> int:
  if not az:
    return 0
  mod, tick, lookback, gap = az
  frame = df[["Open", "High", "Low", "Close", "Volume"]].rename(columns=str.lower)
  frame = frame.rename_axis("date").reset_index()
  frame["date"] = pd.to_datetime(frame["date"]).dt.tz_localize(None) if frame["date"].dt.tz is not None \
    else pd.to_datetime(frame["date"])
  close = float(frame["close"].iloc[-1])
  cfg = mod.AnalyzerConfig(tick_size=tick(close), lookback=lookback, min_touch_gap=gap, market_mode="swing")
  res, _ = mod.analyze(frame, cfg)
  if res.decision == "PASS":
    return 1
  if res.status in ("FALSE_BREAKOUT", "BOX_BREAKDOWN"):
    return -1
  return 0


def _opt_signal(df: pd.DataFrame) -> int:
  from options_master_cabin import calculate_bw_ultimate_metrics, get_bw_four_principles_analysis
  m = calculate_bw_ultimate_metrics(df[["Open", "High", "Low", "Close", "Volume"]])
  score, status, t_stop, defense, *_ = get_bw_four_principles_analysis(m)
  if "高檔捨得" in status or "絕對停損" in defense:
    return -1
  if any(s in status for s in ("布林突破", "回測均線", "大師起飛", "強勢持有")):
    return 1
  return 0


def _triple_signal(df: pd.DataFrame) -> int:
  import triple_filter_cabin as tf
  p = tf.Params()
  last = tf.add_indicators(df[["Open", "High", "Low", "Close", "Volume"]], p).iloc[-1]
  if bool(last["TOP3"]) or (last["HIST"] < 0 and last["DIF"] < -p.zero_near * last["Close"]):
    return -1
  return 1 if bool(last["G1"] and last["G2"] and last["G3"]) else 0


def _three_signal(df: pd.DataFrame) -> int:
  import three_signal_cabin as t3
  p = t3.Params(use_market=False)          # 大盤濾網由總結艙燈號負責
  d = t3.add_indicators(df[["Open", "High", "Low", "Close", "Volume"]], p)
  if bool(t3.final_signal(d, p).iloc[-1]):
    return 1
  ma20 = d["MA20"]
  return -1 if float(d["Close"].iloc[-1]) < float(ma20.iloc[-1]) < float(ma20.iloc[-1 - p.ma_slope_days]) else 0


def _wealth_signal(df: pd.DataFrame) -> int:
  from tw_screener import technical
  px = df[["Open", "High", "Low", "Close", "Volume"]].rename(columns=str.lower).rename_axis("date").reset_index()
  px["date"] = pd.to_datetime(px["date"])
  if px["date"].dt.tz is not None:
    px["date"] = px["date"].dt.tz_localize(None)
  a = technical.analyze(px)
  w, m = a.get("週線向上"), a.get("月線向上")
  if w is True and m is True:
    return 1
  return -1 if w is False and m is False else 0


def _gap_reclaim_signal(df: pd.DataFrame) -> int:
  from tw_gap import tw_gap_reclaim_v2 as g
  from datetime import datetime as _dt
  bars = [g.Bar(_dt.combine(pd.Timestamp(i).date(), g.SESSION_CLOSE), float(r.Open), float(r.High),
                float(r.Low), float(r.Close)) for i, r in zip(df.index, df.itertuples())]
  st_ = g.build_daily_states(bars, 20)[-1]          # 下一交易日的盤前狀態
  if st_.trend == g.UP and st_.first_gap is not None and st_.first_gap.direction == g.UP \
          and st_.first_gap.filled_on is None:
    return 1
  return -1 if st_.trend == g.DOWN else 0


def apply_external(scan: pd.DataFrame, key: str, signals: dict) -> pd.DataFrame:
  """把逐檔外部訊號（代號 → +1／−1／0）寫進矩陣的 key 欄，並重算多空艙數。沒列到的代號為中性。"""
  if scan.empty or "艙位訊號" not in scan:
    return scan
  scan = scan.copy()
  scan["艙位訊號"] = [{**s, key: int(signals.get(c, 0))} for s, c in zip(scan["艙位訊號"], scan["代號"])]
  scan["多方艙數"] = scan["艙位訊號"].map(lambda s: sum(x > 0 for x in s.values()))
  scan["空方艙數"] = scan["艙位訊號"].map(lambda s: sum(x < 0 for x in s.values()))
  scan["艙位共識"] = [f"多 {u}／空 {d}" for u, d in zip(scan["多方艙數"], scan["空方艙數"])]
  return scan


def after_hours_signals() -> tuple[dict, str]:
  """第 27 艙：最新一天上市＋上櫃盤後定價 → {代號: +1/−1/0}, 資料日。取不到回傳 ({}, 說明)。"""
  try:
    import after_hours_cabin as ah
    frames = [f for f in (ah.twse_latest(), ah.tpex_latest()) if not f.empty]
  except Exception as e:  # noqa: BLE001
    return {}, f"盤後定價取得失敗：{e}"
  if not frames:
    return {}, "盤後定價查無資料"
  out, days = {}, set()
  for f in frames:
    days |= set(map(str, f["日期"].dropna().unique()))
    b, a = f["未成交買量(張)"].fillna(0), f["未成交賣量(張)"].fillna(0)
    out.update(dict(zip(f["代號"].astype(str), np.sign(b - a).astype(int))))
  return out, "、".join(sorted(days))


def s0930_signals(cands) -> dict:
  """第 19 艙：0930 艙產生的盤前候選名單（list of dict，含 code）→ 入選 +1。"""
  return {str(c.get("code")): 1 for c in (cands or []) if c.get("code")}


def panic_status() -> dict | None:
  """第 32 艙恐慌溫度（不計票）：{"燈號", "升溫", "見底", "表"}；取不到回傳 None。"""
  try:
    import panic_monitor as pm
    ev = pm.evaluate(pm.build_frame(20))
    light, heat, bottom = pm.overall(ev)
  except Exception:  # noqa: BLE001
    return None
  table = ev.assign(恐慌升溫=ev["恐慌升溫"].map({True: "🔥 是", False: "—"}).fillna("無資料"),
                    見底訊號=ev["見底訊號"].map({True: "🌱 是", False: "—"}).fillna("無資料"))
  return {"燈號": light, "升溫": heat, "見底": bottom, "表": table}


def long_trends(codes) -> dict:
  """第 33 艙：代號 → 三條長期趨勢（稀缺資產、AI 修路、AI 應用、非三大趨勢）。產業表取不到回傳空 dict。"""
  try:
    from tw_screener import datasource as ds
    from tw_screener import principles as pr
    ind = ds.stock_info().set_index("stock_id")["industry"]
  except Exception:  # noqa: BLE001
    return {}
  return {c: pr.stock_trend(c, ind.get(c, "")) for c in codes}


def _safe(fn, *a) -> int:
  try:
    return int(fn(*a))
  except Exception:  # noqa: BLE001
    return 0


def stock_signals(df: pd.DataFrame, bw: dict, conf: dict, az=None) -> dict[str, int]:
  """一檔股票在各艙規則下的訊號（radar、after、s0930 另外補）。df：日 K（Open/High/Low/Close/Volume）。
  bw：app.py 的策略函式；conf：bw_master_confluence 的結果（避免重算）。"""
  c, v = df["Close"], df["Volume"]
  close = float(c.iloc[-1])
  eng = bw["engine"]().process(df)
  last, prev = eng.iloc[-1], eng.iloc[-2]
  ma13 = float(c.rolling(13).mean().iloc[-1])
  rsi = float(last["RSI_14"])
  sig: dict[str, int] = {}

  def spot():
    try:
      bull_div = bool(bw["rsi_div"](eng)[0])
    except Exception:  # noqa: BLE001
      bull_div = False
    if bull_div or rsi >= 75 or (float(last["MFI"]) >= 65 and float(last["CYC20"]) <= close):
      return 1
    return -1 if close < ma13 and rsi < 40 else 0
  sig["spot"] = _safe(spot)

  def escape():
    flip = float(last["MACD_Hist"]) < 0 < float(prev["MACD_Hist"])
    return -1 if flip or close < float(last["CYC5"]) else 0
  sig["escape"] = _safe(escape)

  def cyc():
    cyc20 = float(last["CYC20"])
    ma60 = float(c.rolling(60).mean().iloc[-1])
    vma5 = float(v.rolling(5).mean().iloc[-1])
    low = float(df["Low"].iloc[-1])
    if close >= ma60 and low <= cyc20 * 1.03 and close >= cyc20 * 0.95 and float(v.iloc[-1]) <= vma5 * 0.9:
      return 1
    return -1 if close < cyc20 * 0.95 else 0
  sig["cyc"] = _safe(cyc)

  def horse():
    d1 = close >= float(last["CYC20"]) * 0.98
    d2 = float(v.iloc[-1]) >= 1.1 * float(v.rolling(5).mean().iloc[-1])
    d3 = float(last["MFI"]) >= 75
    d4 = (prev["k"] <= prev["d"] and last["k"] > last["d"]) or (prev["MACD_Hist"] <= 0 < last["MACD_Hist"])
    n = sum(map(bool, (d1, d2, d3, d4)))
    return 1 if n >= 3 else -1 if n == 0 else 0
  sig["horse"] = _safe(horse)

  def mtf():
    d_bull = close >= float(c.rolling(60, min_periods=20).mean().iloc[-1])
    wk = c.resample("W").last().dropna()
    w_bull = float(wk.iloc[-1]) >= float(wk.rolling(60, min_periods=20).mean().iloc[-1])
    return 1 if d_bull and w_bull else -1 if not d_bull and not w_bull else 0
  sig["mtf"] = _safe(mtf)

  def gap():
    if float(df["Low"].iloc[-1]) > float(df["High"].iloc[-2]):
      return 1
    return -1 if float(df["High"].iloc[-1]) < float(df["Low"].iloc[-2]) else 0
  sig["gap"] = _safe(gap)

  def s2560():
    ma25 = c.rolling(25).mean()
    up = float(ma25.iloc[-1]) > float(ma25.iloc[-4])
    vol_ok = float(v.rolling(5).mean().iloc[-1]) > float(v.rolling(60).mean().iloc[-1])
    if close >= float(ma25.iloc[-1]) and up and vol_ok:
      return 1
    return -1 if close < float(ma25.iloc[-1]) and not up else 0
  sig["s2560"] = _safe(s2560)

  def boll():
    mid50 = float(c.rolling(50).mean().iloc[-1])
    mid12 = c.rolling(12).mean()
    low12 = float((mid12 - 1.8 * c.rolling(12).std()).iloc[-1])
    if close > mid50 and close > float(mid12.iloc[-1]):
      return 1
    return -1 if close < mid50 and close < low12 else 0
  sig["boll"] = _safe(boll)

  def macd():
    r = conf.get("macd_res") or {}
    if r.get("is_valid_trade"):
      return 1
    ema = c.ewm(span=20, adjust=False).mean()
    dif = c.ewm(span=6, adjust=False).mean() - c.ewm(span=13, adjust=False).mean()
    dea = dif.ewm(span=9, adjust=False).mean()
    return -1 if float(ema.iloc[-1]) < float(ema.iloc[-3]) and float(dif.iloc[-1]) < float(dea.iloc[-1]) else 0
  sig["macd"] = _safe(macd)

  def fib():
    r = conf.get("fib_res") or {}
    if r.get("is_valid"):
      return 1
    lv = r.get("fib_levels")
    return -1 if lv and close < float(lv["Fib_0786"]) else 0
  sig["fib"] = _safe(fib)

  def comb():
    r = conf.get("comb_res") or {}
    if r.get("is_valid"):
      return 1
    ma60 = r.get("ma60")
    return -1 if ma60 and close < float(ma60) else 0
  sig["comb"] = _safe(comb)

  sig["master"] = _safe(lambda: 1 if conf["score"] >= 4 else -1 if conf["score"] <= 1 and close < ma13 else 0)

  def ma13s():
    low9, high9 = df["Low"].rolling(9).min(), df["High"].rolling(9).max()
    rsv = ((c - low9) / (high9 - low9).replace(0, np.nan) * 100).fillna(50)
    k = float(rsv.ewm(alpha=1 / 3, adjust=False).mean().iloc[-1])
    hist = float(last["MACD_Hist"])
    if close > ma13 and k > 50 and hist > 0:
      return 1
    return -1 if close < ma13 and k < 50 and hist < 0 else 0
  sig["ma13"] = _safe(ma13s)

  sig["box"] = _safe(_box_signal, df, az)
  sig["opt"] = _safe(_opt_signal, df)
  sig["triple"] = _safe(_triple_signal, df)
  sig["three"] = _safe(_three_signal, df)
  sig["wealth"] = _safe(_wealth_signal, df)
  sig["gapre"] = _safe(_gap_reclaim_signal, df)
  sig["radar"] = sig["after"] = sig["s0930"] = 0     # 由 apply_radar／apply_external 補
  return sig


def apply_radar(scan: pd.DataFrame, chips: dict) -> pd.DataFrame:
  """把雷達艙法人籌碼補進矩陣，並重算多空艙數。"""
  if scan.empty or "艙位訊號" not in scan:
    return scan
  scan = scan.copy()

  def upd(row):
    s = dict(row["艙位訊號"])
    ch = chips.get(row["代號"]) or {}
    v = ch.get("inst_5d")
    s["radar"] = 0 if v is None else (1 if v > 0 else -1 if v < 0 else 0)
    return s
  scan["艙位訊號"] = scan.apply(upd, axis=1)
  scan["多方艙數"] = scan["艙位訊號"].map(lambda s: sum(x > 0 for x in s.values()))
  scan["空方艙數"] = scan["艙位訊號"].map(lambda s: sum(x < 0 for x in s.values()))
  scan["艙位共識"] = [f"多 {u}／空 {d}" for u, d in zip(scan["多方艙數"], scan["空方艙數"])]
  return scan


def matrix_table(scan: pd.DataFrame, top: int = 30) -> pd.DataFrame:
  """熱力圖用的矩陣（列＝股票，欄＝艙位），依淨多方艙數排序。"""
  if scan.empty or "艙位訊號" not in scan:
    return pd.DataFrame()
  d = scan.assign(淨=scan["多方艙數"] - scan["空方艙數"]).sort_values(["淨", "共振分數"], ascending=False).head(top)
  m = pd.DataFrame(list(d["艙位訊號"]), index=[f"{c} {n}" for c, n in zip(d["代號"], d["名稱"])])
  return m.reindex(columns=CABIN_KEYS).fillna(0).astype(int)


def breadth_table(scan: pd.DataFrame) -> pd.DataFrame:
  """每個艙位在族群中偏多／偏空的檔數與比例。"""
  if scan.empty or "艙位訊號" not in scan:
    return pd.DataFrame()
  m = pd.DataFrame(list(scan["艙位訊號"])).reindex(columns=CABIN_KEYS).fillna(0)
  n = len(m)
  out = pd.DataFrame({
    "艙位": [CABIN_NAME[k] for k in CABIN_KEYS],
    "偏多檔數": [int((m[k] > 0).sum()) for k in CABIN_KEYS],
    "偏空檔數": [int((m[k] < 0).sum()) for k in CABIN_KEYS],
  })
  out["偏多%"] = (out["偏多檔數"] / n * 100).round(1)
  out["偏空%"] = (out["偏空檔數"] / n * 100).round(1)
  out["淨多%"] = (out["偏多%"] - out["偏空%"]).round(1)
  return out


def rules_table() -> pd.DataFrame:
  return pd.DataFrame([{"艙位": n, "多／空規則": r} for _, n, r in CABINS])


def coverage_table() -> pd.DataFrame:
  return pd.DataFrame(COVERAGE, columns=["艙位", "在報告中的角色", "說明"])


# ---------- 圖表 ----------
def _layout(fig: go.Figure, title: str, height: int) -> go.Figure:
  fig.update_layout(title=dict(text=title, x=0.01, font=dict(size=16)), height=height, template="plotly_dark",
                    margin=dict(t=56, b=20, l=10, r=10), font=dict(family="Noto Sans TC, Microsoft JhengHei, sans-serif"),
                    legend=dict(orientation="h", y=1.02, x=1, xanchor="right", yanchor="bottom"))
  return fig


def fig_regime(votes: list[dict], total: int, regime: str) -> go.Figure:
  """大盤燈號儀表＋8 票長條。"""
  n = len(votes)
  fig = make_subplots(rows=1, cols=2, column_widths=[0.34, 0.66], horizontal_spacing=0.24,
                      specs=[[{"type": "indicator"}, {"type": "bar"}]])
  color = UP if total >= 3 else DN if total <= -3 else "#f59f00"
  fig.add_trace(go.Indicator(
    mode="gauge+number", value=total, number=dict(suffix=f" / {n}", font=dict(size=34)),
    title=dict(text=f"大盤燈號 {regime}", font=dict(size=15)),
    gauge=dict(axis=dict(range=[-n, n], tickvals=[-n, -3, 0, 3, n]), bar=dict(color=color, thickness=0.3),
               steps=[dict(range=[-n, -3], color="rgba(47,158,68,.35)"),
                      dict(range=[-3, 3], color="rgba(245,159,0,.25)"),
                      dict(range=[3, n], color="rgba(224,49,49,.35)")])), row=1, col=1)
  names = [v["項目"] for v in votes][::-1]
  sc = [v["票"] for v in votes][::-1]
  fig.add_trace(go.Bar(
    x=[s if s else 0.08 for s in sc], y=names, orientation="h",
    marker_color=[UP if s > 0 else DN if s < 0 else FLAT for s in sc],
    text=["+1 多" if s > 0 else "−1 空" if s < 0 else "0 中性" for s in sc], textposition="outside",
    hovertext=[v["讀數"] for v in votes][::-1], hoverinfo="text+y", showlegend=False), row=1, col=2)
  fig.update_xaxes(range=[-1.6, 1.6], tickvals=[-1, 0, 1], ticktext=["空", "0", "多"], row=1, col=2)
  fig = _layout(fig, "① 大盤 8 票投票（紅＝多、綠＝空）", 340)
  fig.update_layout(margin=dict(t=56, b=20, l=40, r=30))
  return fig


def fig_matrix(mat: pd.DataFrame, plan_codes: set | None = None) -> go.Figure:
  """個股 × 艙位 訊號熱力圖。"""
  plan_codes = plan_codes or set()
  y = [("★ " if r.split(" ")[0] in plan_codes else "") + r for r in mat.index]
  z = mat.to_numpy()
  txt = np.where(z > 0, "多", np.where(z < 0, "空", ""))
  fig = go.Figure(go.Heatmap(
    z=z, x=[CABIN_NAME[k] for k in mat.columns], y=y, zmin=-1, zmax=1, text=txt, texttemplate="%{text}",
    colorscale=[[0, DN], [0.5, "#343a40"], [1, UP]], showscale=False, xgap=2, ygap=2,
    hovertemplate="%{y}<br>%{x}：%{text}<extra></extra>"))
  fig.update_yaxes(autorange="reversed", tickfont=dict(size=11))
  fig.update_xaxes(side="top", tickangle=-40, tickfont=dict(size=11))
  fig = _layout(fig, "② 多策略共振矩陣：個股 × 艙位（★＝入選名單；依淨多方艙數排序）", 160 + 22 * len(mat))
  fig.update_layout(margin=dict(t=150, b=10, l=10, r=10))
  return fig


def fig_breadth(br: pd.DataFrame) -> go.Figure:
  """各艙位在族群中的多空廣度（左綠右紅）。"""
  b = br.iloc[::-1]
  fig = go.Figure()
  fig.add_trace(go.Bar(y=b["艙位"], x=-b["偏空%"], orientation="h", name="偏空 %", marker_color=DN,
                       text=[f"{p:.0f}%" if p else "" for p in b["偏空%"]], textposition="inside",
                       customdata=b["偏空檔數"], hovertemplate="%{y}<br>偏空 %{customdata} 檔<extra></extra>"))
  fig.add_trace(go.Bar(y=b["艙位"], x=b["偏多%"], orientation="h", name="偏多 %", marker_color=UP,
                       text=[f"{p:.0f}%" if p else "" for p in b["偏多%"]], textposition="inside",
                       customdata=b["偏多檔數"], hovertemplate="%{y}<br>偏多 %{customdata} 檔<extra></extra>"))
  fig.update_layout(barmode="relative")
  fig.update_xaxes(range=[-100, 100], tickvals=[-100, -50, 0, 50, 100], ticktext=["100%", "50%", "0", "50%", "100%"])
  return _layout(fig, "③ 艙位廣度：每個艙位在族群中偏多／偏空的比例", 120 + 26 * len(b))


def fig_consensus(scan: pd.DataFrame, top: int = 20) -> go.Figure:
  """前幾名股票的多空艙數與共振分數。"""
  d = scan.assign(淨=scan["多方艙數"] - scan["空方艙數"]).sort_values(["淨", "共振分數"], ascending=False).head(top)
  lab = [f"{c} {n}" for c, n in zip(d["代號"], d["名稱"])]
  fig = make_subplots(specs=[[{"secondary_y": True}]])
  fig.add_trace(go.Bar(x=lab, y=d["多方艙數"], name="多方艙數", marker_color=UP))
  fig.add_trace(go.Bar(x=lab, y=-d["空方艙數"], name="空方艙數", marker_color=DN))
  fig.add_trace(go.Scatter(x=lab, y=d["共振分數"], name="共振分數（右軸）", mode="markers+lines",
                           marker=dict(size=9, color="#ffd43b"), line=dict(width=1, dash="dot")), secondary_y=True)
  fig.update_layout(barmode="relative")
  fig.update_yaxes(title_text="艙數", secondary_y=False)
  fig.update_yaxes(title_text="共振分數", range=[0, 5.5], secondary_y=True, showgrid=False)
  fig.update_xaxes(tickangle=-45)
  return _layout(fig, f"④ 艙位共識前 {len(d)} 名：多方艙數 vs 空方艙數", 380)


def fig_risk(plan: pd.DataFrame, capital: float, cap_pct: float) -> go.Figure:
  """資金配置甜甜圈＋每檔停損距離。"""
  has = plan is not None and not plan.empty
  fig = make_subplots(rows=1, cols=2, column_widths=[0.42, 0.58], specs=[[{"type": "domain"}, {"type": "bar"}]],
                      subplot_titles=("資金配置", "停損距離（收盤到停損、到 13MA）"))
  used = float(plan["金額"].sum()) if has else 0.0
  budget = capital * cap_pct / 100
  labels = ([f"{c} {n}" for c, n in zip(plan["代號"], plan["名稱"])] if has else []) + ["燈號額度內未用", "燈號保留現金"]
  values = (list(plan["金額"].astype(float)) if has else []) + [max(budget - used, 0), capital - budget]
  palette = ["#e8590c", "#f76707", "#f59f00", "#d6336c", "#ae3ec9", "#7048e8", "#1c7ed6", "#1098ad"]
  colors = [palette[i % len(palette)] for i in range(len(labels) - 2)] + ["#495057", "#212529"]
  fig.add_trace(go.Pie(labels=labels, values=values, hole=0.55,
                       title=dict(text=f"已配置<br><b>{used / capital * 100:.1f}%</b><br>上限 {cap_pct}%",
                                  position="middle center", font=dict(size=13)), marker=dict(colors=colors), sort=False,
                       textinfo="label+percent", textposition="outside", showlegend=False, hovertemplate="%{label}<br>%{value:,.0f} 元（%{percent}）<extra></extra>"),
                row=1, col=1)
  if has:
    lab = [f"{c} {n}" for c, n in zip(plan["代號"], plan["名稱"])]
    stop = ((plan["停損"] / plan["收盤"] - 1) * 100).round(2)
    m13 = ((plan["13MA"] / plan["收盤"] - 1) * 100).round(2)
    fig.add_trace(go.Bar(x=lab, y=stop, name="停損 %", marker_color=DN, text=[f"{s:.1f}%" for s in stop],
                         textposition="outside"), row=1, col=2)
    fig.add_trace(go.Bar(x=lab, y=m13, name="13MA 防線 %", marker_color="#74c0fc", text=[f"{s:.1f}%" for s in m13],
                         textposition="outside"), row=1, col=2)
    low = float(min(stop.min(), m13.min(), 0))
    fig.update_yaxes(range=[low * 1.3 - 0.5, max(float(m13.max()), 0) + 1], ticksuffix="%", row=1, col=2)
  else:
    fig.add_annotation(text="今日無入選標的，資金全數保留", xref="paper", yref="paper", x=0.8, y=0.5,
                       showarrow=False, font=dict(size=15))
    fig.update_xaxes(visible=False, row=1, col=2)
    fig.update_yaxes(visible=False, row=1, col=2)
  fig.update_layout(barmode="group")
  fig = _layout(fig, f"⑤ 風控：部位上限 {cap_pct}%（{budget:,.0f} 元），已配置 {used:,.0f} 元", 400)
  fig.update_layout(legend=dict(orientation="h", y=-0.12, x=0.79, xanchor="center", yanchor="top"),
                    margin=dict(t=70, b=50, l=10, r=10))
  return fig


def fig_levels(twii: pd.DataFrame, levels: pd.DataFrame, days: int = 120) -> go.Figure:
  """加權指數近 120 日 K 線＋支撐／壓力水平線。"""
  d = twii.tail(days)
  fig = go.Figure(go.Candlestick(x=d.index, open=d.Open, high=d.High, low=d.Low, close=d.Close, name="加權指數",
                                 increasing_line_color=UP, decreasing_line_color=DN))
  for col, color, name in (("MA20", "#ffd43b", "MA20"), ("MA60", "#74c0fc", "MA60")):
    if col in d:
      fig.add_trace(go.Scatter(x=d.index, y=d[col], name=name, line=dict(color=color, width=1.2)))
  if levels is not None and not levels.empty:
    lv = levels[levels["位置"].isin(["支撐", "壓力"])].copy()
    lv["p"] = lv["價位"].astype(str).str.replace(",", "").astype(float)
    sup = lv[lv["位置"] == "支撐"].head(3)
    res = lv[lv["位置"] == "壓力"].tail(3)
    for _, r in pd.concat([sup, res]).iterrows():
      col = DN if r["位置"] == "支撐" else UP
      fig.add_hline(y=r["p"], line=dict(color=col, width=1, dash="dash"),
                    annotation_text=f"{r['位置']} {r['價位']} {str(r['類型']).split('（')[0].split('／')[0]}",
                    annotation_position="right", annotation_font=dict(size=10, color=col))
  fig.update_layout(xaxis_rangeslider_visible=False)
  fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
  fig = _layout(fig, "⑥ 加權指數：近 120 日與最近 3 道支撐／壓力", 430)
  fig.update_layout(margin=dict(t=56, b=20, l=10, r=170))
  return fig
