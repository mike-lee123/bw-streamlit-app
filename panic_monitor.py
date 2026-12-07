"""第 32 艙「😱 恐慌監測艙」：台指 VIX、選擇權 PCR、融資維持率、跌停家數、外資台指期淨空單放在一起看。

資料（全部是官方公開資料，每天收盤後更新）：
  台指 VIX：期交所「臺指選擇權波動率指數」每月檔（log2data/YYYYMMnew.txt，取 13:45 收盤值）。
  PCR：期交所 pcRatio（沿用 taifex_pcr.py）。
  跌停家數、加權指數：證交所 MI_INDEX（「漲跌證券數合計」的「股票」欄，不含權證）。
  融資維持率：證交所 MI_MARGN × MI_INDEX 估算＝Σ(各檔融資餘額張數 × 1000 × 收盤價) ÷ 融資金額餘額。
             只算上市；券商實際算法逐戶不同，這是大盤估計值。融資資料約晚上 9 點後才完整。
  外資台指期淨未平倉：期交所三大法人 futContractsDate（臺股期貨 TXF，口數，負數＝淨空單）。

判讀規則（這段 docstring 是規則的唯一來源，畫面上的「📖 規則」照抄這裡）：

盤中即時（畫面上方，每分鐘更新）：
  VIX、加權指數、台指期近月：期交所即時報價（mis.taifex.com.tw）。
  PCR：盤中只有成交量，用全部台指選擇權的即時成交量加總（賣權 ÷ 買權）；和近 60 日收盤值比位置。
  融資維持率：盤中粗估＝昨天的維持率 × 今天加權指數漲跌幅（融資戶多持中小型股，實際可能更低）。
  跌停家數：永豐快照逐檔比對跌停價（需在左側控制台登入永豐；模擬環境沒有行情）。
  外資台指期未平倉、未平倉 PCR：盤中沒有官方資料，不計分。
  判讀規則和下面相同，只算盤中有資料的項目。

一、恐慌升溫（最新一天，每項 1 分）
  V 台指 VIX ≥ 近 60 日 80 百分位，或單日上升 ≥ 15%。
  P 未平倉 PCR ≤ 近 60 日 20 百分位（下方支撐變弱），或成交量 PCR ≥ 近 60 日 90 百分位（搶買 Put 避險）。
    （用相對位置而不是固定 80／100：不同年份 PCR 的水準差很多。）
  M 融資維持率 < 150%（逼近 130% 追繳線），或單日下降 ≥ 8 個百分點。
  L 跌停家數（上市股票）≥ 30 家，或下跌家數占上漲＋下跌的 80% 以上。
  F 外資淨空單 ≥ 近 60 日 80 百分位，或單日新增空單 ≥ 5,000 口。

二、見底訊號（每項 1 分）
  V VIX 近 10 日內曾達升溫門檻，今天比 10 日高點回落 ≥ 15%。
  P 未平倉 PCR 比 5 天前高 10 以上，而且回到近 60 日中位數之上（賣 Put 的人回來提供支撐）。
  M 融資維持率近 10 日曾 < 150%、今天比低點回升 ≥ 5 個百分點；或融資金額 5 日減少 ≥ 5%（斷頭賣壓清洗）。
  L 跌停家數近 5 日曾 ≥ 30 家，今天降到 < 5 家（跌停打開）。
  F 外資淨空單連續 3 天減少，且 3 天共減少 ≥ 3,000 口（空單回補）。

三、總燈號
  🔴 恐慌升溫：升溫 ≥ 3 項。
  🟠 警戒：升溫 2 項。
  🟢 見底訊號浮現：見底 ≥ 2 項，且升溫 ≤ 2 項。
  ⚪ 平靜：其他。
  資料缺漏的項目不計分，畫面上標「無資料」。

見底訊號只代表「恐慌可能在退」，不是買進訊號；搭配個股的進場規則（例如第 31 艙）使用。
教學與研究用途，不構成投資建議。
"""

from __future__ import annotations

import datetime as dt
import io
import time

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots

import taifex_pcr
import twse_data

UA = {"User-Agent": "Mozilla/5.0"}
UP, DN, GRAY = "#e03131", "#2f9e44", "#868e96"
VIX_URL = "https://www.taifex.com.tw/file/taifex/Dailydownload/vix/log2data/{ym}new.txt"
FUT_URL = "https://www.taifex.com.tw/cht/3/futContractsDateDown"


def _now() -> dt.datetime:
  return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


def _num(x) -> float:
  s = str(x).replace(",", "").strip()
  try:
    return float(s)
  except ValueError:
    return float("nan")


# ==============================================================================
# 資料
# ==============================================================================

@st.cache_data(ttl=1800, show_spinner=False)
def fetch_vix(months: int = 4) -> pd.Series:
  """台指 VIX 每日收盤值（index＝日期）。"""
  rows = []
  first = _now().date().replace(day=1)
  for i in range(months):
    ym = (pd.Timestamp(first) - pd.DateOffset(months=i)).strftime("%Y%m")
    try:
      r = requests.get(VIX_URL.format(ym=ym), headers=UA, timeout=(5, 20))
      text = r.content.decode("big5", errors="replace")
    except Exception:  # noqa: BLE001
      continue
    for line in text.splitlines():
      parts = line.split()
      if len(parts) >= 3 and parts[0].isdigit() and len(parts[0]) == 8:
        rows.append((pd.Timestamp(parts[0]), _num(parts[2])))
    time.sleep(0.3)
  if not rows:
    return pd.Series(dtype=float, name="VIX")
  s = pd.Series(dict(rows), name="VIX").sort_index()
  return s[~s.index.duplicated(keep="last")].dropna()


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_foreign_futures(months: int = 4) -> pd.Series:
  """外資及陸資在臺股期貨的多空未平倉口數淨額（負＝淨空單）。"""
  parts = []
  end = _now().date()
  for i in range(months):
    # 結束日不能晚於最後一個有資料的交易日（今天收盤前、週末會回錯誤頁）→ 最近一段往前退著試
    for _ in range(7 if i == 0 else 1):
      start = end - dt.timedelta(days=29)
      try:
        r = requests.post(FUT_URL, headers=UA, timeout=(5, 20),
                          data={"queryStartDate": start.strftime("%Y/%m/%d"),
                                "queryEndDate": end.strftime("%Y/%m/%d"), "commodityId": "TXF"})
        text = r.content.decode("big5", errors="replace")
      except Exception:  # noqa: BLE001
        text = ""
      time.sleep(0.4)
      if text.startswith("日期"):
        parts.append(pd.read_csv(io.StringIO(text), index_col=False))
        break
      end -= dt.timedelta(days=1)
    end = start - dt.timedelta(days=1)
  if not parts:
    return pd.Series(dtype=float, name="外資淨未平倉")
  df = pd.concat(parts)
  df = df[df["身份別"].astype(str).str.contains("外資")]
  s = pd.Series(pd.to_numeric(df["多空未平倉口數淨額"], errors="coerce").to_numpy(),
                index=pd.to_datetime(df["日期"]), name="外資淨未平倉")
  return s[~s.index.duplicated(keep="last")].sort_index().dropna()


@st.cache_resource(show_spinner=False)
def _twse_store() -> dict:
  """證交所每日統計的記憶體快取（所有使用者共用）：{日期字串: dict}。只存抓成功的日子。"""
  return {}


def _twse_day(day: pd.Timestamp) -> dict | None:
  key = day.strftime("%Y%m%d")
  store = _twse_store()
  if key in store:
    return store[key]
  idx = twse_data._get("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX",
                       {"date": key, "type": "ALLBUT0999", "response": "json"})
  if idx.get("stat") != "OK":
    return None
  out: dict = {}
  closes: dict = {}
  for t in idx.get("tables", []):
    title = t.get("title") or ""
    if title.endswith("價格指數(臺灣證券交易所)"):
      for row in t.get("data", []):
        if row and row[0] == "發行量加權股價指數":
          out["加權指數"] = _num(row[1])
    elif title == "漲跌證券數合計":
      for row in t.get("data", []):
        col = row[2] if len(row) > 2 else row[1]          # 「股票」欄，不含權證
        n, _, lim = str(col).partition("(")
        if row[0].startswith("上漲"):
          out["上漲家數"], out["漲停家數"] = _num(n), _num(lim.rstrip(")") or 0)
        elif row[0].startswith("下跌"):
          out["下跌家數"], out["跌停家數"] = _num(n), _num(lim.rstrip(")") or 0)
    elif "每日收盤行情" in title:
      fields = t.get("fields", [])
      ci = fields.index("收盤價") if "收盤價" in fields else 8
      closes = {row[0].strip(): _num(row[ci]) for row in t.get("data", [])}
  if "跌停家數" not in out:
    return None

  mg = twse_data._get("https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN",
                      {"date": key, "selectType": "ALL", "response": "json"})
  margin_ready = False
  if mg.get("stat") == "OK":
    for t in mg.get("tables", []):
      title = t.get("title") or ""
      if "信用交易統計" in title:
        for row in t.get("data", []):
          if row[0].startswith("融資金額"):
            out["融資金額億"] = _num(row[5]) * 1000 / 1e8
      elif "融資融券彙總" in title and closes:
        mv = 0.0
        for row in t.get("data", []):
          px = closes.get(row[0].strip(), float("nan"))
          lots = _num(row[6])
          if not (np.isnan(px) or np.isnan(lots)):
            mv += lots * 1000 * px
        if out.get("融資金額億") and mv > 0:
          out["融資維持率"] = mv / (out["融資金額億"] * 1e8) * 100
          margin_ready = True
  # 融資資料晚上才出來：還沒出來的那天先不存，下次再抓
  if margin_ready or day.normalize() < pd.Timestamp(_now().date()) - pd.Timedelta(days=3):
    store[key] = out
  return out


def fetch_twse(days: list[pd.Timestamp], progress=None) -> pd.DataFrame:
  rows = {}
  for i, d in enumerate(days, 1):
    try:
      r = _twse_day(d)
    except Exception:  # noqa: BLE001
      r = None
    if r:
      rows[d] = r
    if progress:
      progress(i / len(days), f"證交所每日統計 {i}/{len(days)}")
  return pd.DataFrame.from_dict(rows, orient="index").sort_index()


def build_frame(days: int = 20, progress=None) -> pd.DataFrame:
  """合併成每日一列：加權指數、VIX、PCR、融資維持率、融資金額、漲跌停家數、外資淨未平倉。"""
  vix = fetch_vix(4)
  try:
    pcr = taifex_pcr.taifex_pcr(4)[["oi_pcr", "vol_pcr"]]
  except Exception:  # noqa: BLE001
    pcr = pd.DataFrame(columns=["oi_pcr", "vol_pcr"])
  fut = fetch_foreign_futures(4)
  base = vix.index.union(pcr.index).union(fut.index)
  df = pd.DataFrame(index=base)
  df["VIX"] = vix
  df["未平倉PCR"] = pcr["oi_pcr"] if not pcr.empty else np.nan
  df["成交量PCR"] = pcr["vol_pcr"] if not pcr.empty else np.nan
  df["外資淨未平倉"] = fut
  recent = list(df.index[-days:]) if len(df) else []
  tw = fetch_twse(recent, progress)
  for col in ["加權指數", "上漲家數", "下跌家數", "漲停家數", "跌停家數", "融資金額億", "融資維持率"]:
    df[col] = tw[col] if col in tw else np.nan
  return df.sort_index()


# ==============================================================================
# 判讀
# ==============================================================================

def _pct_rank(s: pd.Series, window: int = 60) -> float:
  s = s.dropna().iloc[-window:]
  if len(s) < 10:
    return float("nan")
  return float((s <= s.iloc[-1]).mean())


def _last(s: pd.Series) -> float:
  s = s.dropna()
  return float(s.iloc[-1]) if len(s) else float("nan")


def evaluate(df: pd.DataFrame, live: bool = False) -> pd.DataFrame:
  """每個指標一列：最新值、恐慌升溫（True/False/None）、見底訊號、說明。
  live＝True：df 最後一列是盤中即時值，該列沒有值的項目標「盤中無資料」、不計分（不拿昨天的值冒充）。"""
  rows = []
  no_live = lambda col: live and pd.isna(df[col].iloc[-1])

  def add(name, value, fmt, heat, heat_why, bottom, bottom_why):
    empty = "盤中無資料（收盤後更新）" if live else "無資料"
    rows.append({"指標": name, "最新值": (fmt % value) if pd.notna(value) else empty,
                 "恐慌升溫": heat, "見底訊號": bottom,
                 "說明": "；".join(x for x in (heat_why if heat else "", bottom_why if bottom else "") if x)})

  # V
  v = df["VIX"].dropna()
  if len(v) >= 11:
    rank, chg = _pct_rank(v), v.iloc[-1] / v.iloc[-2] - 1
    hot = lambda i: _pct_rank(v.iloc[: i + 1]) >= 0.8 or (v.iloc[i] / v.iloc[i - 1] - 1) >= 0.15
    heat = bool(rank >= 0.8 or chg >= 0.15)
    hi10 = v.iloc[-10:].max()
    was_hot = any(hot(i) for i in range(len(v) - 10, len(v)))
    bottom = bool(was_hot and v.iloc[-1] <= hi10 * 0.85)
    add("台指 VIX", v.iloc[-1], "%.2f", heat, f"近 60 日 {rank * 100:.0f} 百分位、單日 {chg * 100:+.1f}%",
        bottom, f"比 10 日高點 {hi10:.1f} 回落 {(1 - v.iloc[-1] / hi10) * 100:.0f}%")
  else:
    add("台指 VIX", np.nan, "%.2f", None, "", None, "")

  # P
  oi, vol = df["未平倉PCR"].dropna(), df["成交量PCR"].dropna()
  if live:
    if no_live("成交量PCR") or len(vol) < 10:
      add("選擇權 PCR（盤中成交量）", np.nan, "%.1f", None, "", None, "")
    else:
      vrank = _pct_rank(vol, 60)
      add("選擇權 PCR（盤中成交量）", vol.iloc[-1], "%.1f", bool(vrank >= 0.9),
          f"盤中成交量 PCR 在近 60 日收盤值的 {vrank * 100:.0f} 百分位（搶買 Put 避險）", None, "")
  elif len(oi) >= 6:
    orank = _pct_rank(oi, 60)
    vrank = _pct_rank(vol, 60) if len(vol) >= 10 else float("nan")
    heat = bool((pd.notna(orank) and orank <= 0.2) or (pd.notna(vrank) and vrank >= 0.9))
    med = float(oi.iloc[-60:].median())
    bottom = bool(oi.iloc[-1] - oi.iloc[-6] >= 10 and oi.iloc[-1] >= med)
    add("選擇權 PCR（未平倉）", oi.iloc[-1], "%.1f", heat,
        f"未平倉 PCR 在近 60 日 {orank * 100:.0f} 百分位、成交量 PCR {_last(vol):.0f}（{vrank * 100:.0f} 百分位）",
        bottom, f"比 5 天前 {oi.iloc[-6]:.0f} 回升、高於 60 日中位數 {med:.0f}")
  else:
    add("選擇權 PCR（未平倉）", np.nan, "%.1f", None, "", None, "")

  # M
  m, amt = df["融資維持率"].dropna(), df["融資金額億"].dropna()
  if len(m) >= 2:
    drop = m.iloc[-1] - m.iloc[-2]
    heat = bool(m.iloc[-1] < 150 or drop <= -8)
    lo10 = m.iloc[-10:].min()
    amt5 = amt.iloc[-1] / amt.iloc[-6] - 1 if len(amt) >= 6 and not live else float("nan")
    bottom = bool((lo10 < 150 and m.iloc[-1] - lo10 >= 5) or (pd.notna(amt5) and amt5 <= -0.05))
    add("融資維持率（盤中粗估）" if live else "融資維持率（上市估算）", m.iloc[-1], "%.1f%%", heat,
        f"單日 {drop:+.1f} 個百分點",
        bottom, f"10 日低點 {lo10:.0f}%、融資金額 5 日 {amt5 * 100:+.1f}%" if pd.notna(amt5) else f"10 日低點 {lo10:.0f}%")
  else:
    add("融資維持率（上市估算）", np.nan, "%.1f%%", None, "", None, "")

  # L
  lim = df["跌停家數"].dropna()
  if len(lim) and not no_live("跌停家數"):
    up, dn = _last(df["上漲家數"]), _last(df["下跌家數"])
    ratio = dn / (up + dn) if (up + dn) else 0
    heat = bool(lim.iloc[-1] >= 30 or ratio >= 0.8)
    bottom = bool(lim.iloc[-5:].max() >= 30 and lim.iloc[-1] < 5)
    add("跌停家數（上市股票）", lim.iloc[-1], "%.0f 家", heat, f"下跌家數占 {ratio * 100:.0f}%",
        bottom, f"近 5 日最多 {lim.iloc[-5:].max():.0f} 家，今天跌停打開")
  else:
    add("跌停家數（上市股票）", np.nan, "%.0f 家", None, "", None, "")

  # F
  f = df["外資淨未平倉"].dropna()
  if len(f) >= 4 and not live:
    short = -f
    rank = _pct_rank(short)
    add_short = short.iloc[-1] - short.iloc[-2]
    heat = bool(rank >= 0.8 or add_short >= 5000)
    d3 = short.diff().iloc[-3:]
    bottom = bool((d3 < 0).all() and d3.sum() <= -3000)
    add("外資台指期淨空單", short.iloc[-1], "%.0f 口", heat, f"近 60 日 {rank * 100:.0f} 百分位、單日 {add_short:+.0f} 口",
        bottom, f"連 3 天回補共 {-d3.sum():.0f} 口")
  else:
    add("外資台指期淨空單", np.nan, "%.0f 口", None, "", None, "")
  return pd.DataFrame(rows)


def overall(ev: pd.DataFrame) -> tuple[str, int, int]:
  heat = int((ev["恐慌升溫"] == True).sum())     # noqa: E712
  bottom = int((ev["見底訊號"] == True).sum())   # noqa: E712
  if heat >= 3:
    light = "🔴 恐慌升溫"
  elif bottom >= 2 and heat <= 2:
    light = "🟢 見底訊號浮現"
  elif heat == 2:
    light = "🟠 警戒"
  else:
    light = "⚪ 平靜"
  return light, heat, bottom


# ==============================================================================
# 盤中即時
# ==============================================================================

MIS = "https://mis.taifex.com.tw/futures/api/"
MIS_HEAD = {"User-Agent": "Mozilla/5.0", "Referer": "https://mis.taifex.com.tw/futures/"}


def _mis(path: str, body: dict) -> list:
  r = requests.post(MIS + path, json=body, headers=MIS_HEAD, timeout=(5, 15))
  r.raise_for_status()
  return (r.json().get("RtData") or {}).get("QuoteList") or []


def _quote_body(kind: str, cid: str) -> dict:
  return {"MarketType": "0", "SymbolType": kind, "KindID": "1", "CID": cid, "ExpireMonth": "",
          "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A"}


@st.cache_data(ttl=45, show_spinner=False)
def live_taifex() -> dict:
  """期交所即時報價：台指 VIX、台指選擇權成交量 PCR、加權指數、台指期近月。
  日盤時段（MarketType 0）；收盤後回傳的是當天最後的值。"""
  out: dict = {}
  vix = _mis("getQuoteListVIX", {})
  if vix:
    v = vix[0]
    out.update(VIX=_num(v["CLastPrice"]), VIX昨收=_num(v["CRefPrice"]), VIX高=_num(v["CHighPrice"]),
               時間=v.get("CTime", ""), 日期=v.get("CDate", ""))
  call = put = 0.0
  for q in _mis("getQuoteList", _quote_body("O", "TXO")):
    sym = q.get("SymbolID", "")
    if sym.startswith("TXO-"):                       # 標的（加權指數）
      out.update(加權指數=_num(q["CLastPrice"]), 加權昨收=_num(q["CRefPrice"]))
      continue
    # 例：TX234300L6-O＝履約價 34300、L＝12 月買權（A～L 買權、M～X 賣權）
    tail = sym.split("-")[0]
    if len(tail) < 3 or not tail[-2].isalpha():
      continue
    vol = _num(q.get("CTotalVolume") or 0)
    if np.isnan(vol):
      continue
    if tail[-2] <= "L":
      call += vol
    else:
      put += vol
  if call > 0:
    out.update(成交量PCR=put / call * 100, 買權量=call, 賣權量=put)
  fut = [q for q in _mis("getQuoteList", _quote_body("F", "TXF")) if not q["SymbolID"].endswith("-S")]
  fut = [q for q in fut if q.get("CTotalVolume")]
  if fut:
    near = max(fut, key=lambda q: _num(q["CTotalVolume"]))
    out.update(台指期=_num(near["CLastPrice"]), 台指期昨收=_num(near["CRefPrice"]), 台指期名稱=near.get("DispCName", ""))
  return out


def live_limits(api) -> dict:
  """永豐快照：上市股票（4 碼、非 0 開頭）的漲停、跌停、上漲、下跌家數。"""
  stocks = [c for c in api.Contracts.Stocks.TSE if len(c.code) == 4 and not c.code.startswith("0")]
  if not stocks:
    raise RuntimeError("永豐合約表還沒載入完成")
  lim = {c.code: (float(c.limit_up), float(c.limit_down)) for c in stocks}
  up = dn = lu = ld = 0
  for i in range(0, len(stocks), 500):
    for s in api.snapshots(stocks[i:i + 500], timeout=8000):
      close, chg = float(s.close), float(s.change_price)
      if close <= 0:
        continue
      hi, lo = lim.get(s.code, (np.inf, 0))
      up += chg > 0
      dn += chg < 0
      lu += close >= hi
      ld += close <= lo
  return {"上漲家數": up, "下跌家數": dn, "漲停家數": lu, "跌停家數": ld, "檔數": len(stocks)}


def trading_now() -> bool:
  n = _now()
  return n.weekday() < 5 and dt.time(8, 45) <= n.time() <= dt.time(13, 50)


def live_frame(df: pd.DataFrame, lv: dict, limits: dict | None) -> pd.DataFrame:
  """在每日資料後面接一列「今天盤中」：有即時值的欄位填即時值，其他留空。
  融資維持率粗估＝昨天的維持率 × 今天加權指數漲跌幅。"""
  today = pd.Timestamp(_now().date())
  hist = df[df.index < today]
  row = {c: np.nan for c in df.columns}
  row.update({k: lv[k] for k in ("VIX", "成交量PCR", "加權指數") if k in lv})
  m_prev = hist["融資維持率"].dropna()
  if len(m_prev) and lv.get("加權指數") and lv.get("加權昨收"):
    row["融資維持率"] = float(m_prev.iloc[-1]) * lv["加權指數"] / lv["加權昨收"]
  if limits:
    row.update({k: limits[k] for k in ("上漲家數", "下跌家數", "漲停家數", "跌停家數")})
  return pd.concat([hist, pd.DataFrame([row], index=[today])])


def _live_section(sj, sj_retry):
  df = st.session_state.get("pm_frame")
  if df is None or df.empty:
    return
  try:
    lv = live_taifex()
  except Exception as e:  # noqa: BLE001
    st.warning(f"期交所即時報價暫時抓不到：{type(e).__name__}。稍後會自動再試。")
    return
  limits, lim_msg = None, "跌停家數需要在左側控制台登入永豐（正式環境）"
  api = sj() if sj else None
  if api is not None:
    cache = st.session_state.get("pm_limits")
    if cache and time.time() - cache[0] < 55:
      limits, lim_msg = cache[1], cache[2]
    else:
      try:
        limits = (sj_retry or (lambda fn: fn(api)))(live_limits)
        lim_msg = f"永豐快照，{limits['檔數']} 檔上市股票"
      except Exception as e:  # noqa: BLE001
        lim_msg = f"永豐快照失敗：{str(e)[:80]}"
      st.session_state["pm_limits"] = (time.time(), limits, lim_msg)

  ev = evaluate(live_frame(df, lv, limits), live=True)
  light, heat, bottom = overall(ev)
  avail = int(ev["恐慌升溫"].notna().sum())
  stamp = lv.get("時間", "")
  stamp = f"{stamp[:2]}:{stamp[2:4]}:{stamp[4:6]}" if len(stamp) >= 6 else stamp
  st.markdown(f"### ⚡ 盤中即時：{light}")
  st.caption(f"期交所 {stamp}　｜　盤中可判讀 {avail}／5 項：恐慌升溫 {heat} 項、見底 {bottom} 項　｜　{lim_msg}"
             + ("" if trading_now() else "　｜　目前非日盤時段，顯示最後一筆"))
  pct = lambda a, b: (a / b - 1) * 100 if a and b else None
  c = st.columns(5)
  c[0].metric("台指 VIX", f"{lv.get('VIX', float('nan')):.2f}",
              f"{pct(lv.get('VIX'), lv.get('VIX昨收')):+.1f}%" if pct(lv.get('VIX'), lv.get('VIX昨收')) is not None else None,
              delta_color="inverse")
  c[1].metric("加權指數", f"{lv.get('加權指數', float('nan')):,.0f}",
              f"{pct(lv.get('加權指數'), lv.get('加權昨收')):+.2f}%" if pct(lv.get('加權指數'), lv.get('加權昨收')) is not None else None)
  c[2].metric(lv.get("台指期名稱", "台指期"), f"{lv.get('台指期', float('nan')):,.0f}",
              f"{pct(lv.get('台指期'), lv.get('台指期昨收')):+.2f}%" if pct(lv.get('台指期'), lv.get('台指期昨收')) is not None else None)
  c[3].metric("成交量 PCR", f"{lv.get('成交量PCR', float('nan')):.1f}",
              f"賣權 {lv.get('賣權量', 0):,.0f}／買權 {lv.get('買權量', 0):,.0f} 口", delta_color="off")
  c[4].metric("跌停家數", f"{limits['跌停家數']}" if limits else "—",
              f"漲停 {limits['漲停家數']}｜跌 {limits['下跌家數']}／漲 {limits['上漲家數']}" if limits else None,
              delta_color="off")
  mark = lambda x: "—" if x is None else ("🔴 是" if x else "")
  markb = lambda x: "—" if x is None else ("🟢 是" if x else "")
  st.dataframe(ev.assign(恐慌升溫=ev["恐慌升溫"].map(mark), 見底訊號=ev["見底訊號"].map(markb)),
               hide_index=True, width="stretch", column_config={"說明": st.column_config.TextColumn(width="large")})

  # 今天盤中走勢（這個瀏覽視窗打開期間累積的點）
  tl = st.session_state.setdefault("pm_live_hist", [])
  key = (lv.get("日期"), stamp)
  if lv.get("VIX") and (not tl or tl[-1]["key"] != key):
    tl.append({"key": key, "時間": stamp, "VIX": lv.get("VIX"), "加權指數": lv.get("加權指數"),
               "成交量PCR": lv.get("成交量PCR"), "跌停家數": limits["跌停家數"] if limits else np.nan})
  tl[:] = [x for x in tl if x["key"][0] == lv.get("日期")][-400:]
  if len(tl) >= 2:
    h = pd.DataFrame(tl)
    fig = make_subplots(rows=1, cols=3, subplot_titles=("VIX", "加權指數", "成交量 PCR"))
    for i, col in enumerate(["VIX", "加權指數", "成交量PCR"], 1):
      fig.add_trace(go.Scatter(x=h["時間"], y=h[col], mode="lines+markers", showlegend=False), 1, i)
    fig.update_layout(template="plotly_dark", height=230, margin=dict(l=10, r=10, t=30, b=10))
    st.plotly_chart(fig)
    st.caption("走勢是這個頁面打開期間每分鐘記下的點；關掉頁面就會重來。")


# ==============================================================================
# 圖與介面
# ==============================================================================

def chart(df: pd.DataFrame, days: int) -> go.Figure:
  d = df.iloc[-max(days, 60):]
  fig = make_subplots(rows=6, cols=1, shared_xaxes=True, vertical_spacing=0.03,
                      subplot_titles=("加權指數", "台指 VIX", "選擇權 PCR（未平倉／成交量）",
                                      "融資維持率（%，上市估算）", "漲停／跌停家數（上市股票）",
                                      "外資台指期淨未平倉（口，負＝淨空單）"))
  fig.add_trace(go.Scatter(x=d.index, y=d["加權指數"], line=dict(color="#fab005"), name="加權指數"), 1, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["VIX"], line=dict(color="#be4bdb"), name="VIX"), 2, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["未平倉PCR"], line=dict(color="#4dabf7"), name="未平倉 PCR"), 3, 1)
  fig.add_trace(go.Scatter(x=d.index, y=d["成交量PCR"], line=dict(color="#adb5bd", dash="dot"), name="成交量 PCR"), 3, 1)
  for y in (taifex_pcr.PCR_BEAR, taifex_pcr.PCR_BULL):
    fig.add_hline(y=y, line=dict(color=GRAY, dash="dot", width=1), row=3, col=1)
  fig.add_trace(go.Scatter(x=d.index, y=d["融資維持率"], line=dict(color="#ff922b"), mode="lines+markers",
                           name="融資維持率"), 4, 1)
  fig.add_hline(y=150, line=dict(color="#fab005", dash="dot", width=1), row=4, col=1)
  fig.add_hline(y=130, line=dict(color=UP, dash="dot", width=1), row=4, col=1)
  fig.add_trace(go.Bar(x=d.index, y=d["漲停家數"], marker_color=UP, name="漲停"), 5, 1)
  fig.add_trace(go.Bar(x=d.index, y=-d["跌停家數"], marker_color=DN, name="跌停（向下）"), 5, 1)
  fut = d["外資淨未平倉"]
  fig.add_trace(go.Bar(x=d.index, y=fut, marker_color=[UP if v > 0 else DN for v in fut.fillna(0)],
                       name="外資淨未平倉"), 6, 1)
  gaps = pd.date_range(d.index[0], d.index[-1]).difference(d.index)
  fig.update_xaxes(rangebreaks=[dict(values=gaps)])
  fig.update_layout(template="plotly_dark", height=1100, barmode="relative", showlegend=False,
                    margin=dict(l=10, r=10, t=40, b=20), hovermode="x unified")
  return fig


def render_panic_monitor(sj=None, sj_retry=None):
  """sj：回傳左側控制台永豐連線的函式（沒登入回 None）；sj_retry：app.py 的 bw_sj_retry 包裝。"""
  st.subheader("😱 恐慌監測艙")
  st.caption("台指 VIX、選擇權 PCR、融資維持率、跌停家數、外資台指期淨空單放在一起，標出「恐慌升溫」與「見底訊號」。"
             "上半部是盤中即時（期交所即時報價＋永豐快照），下半部是收盤後的官方資料。教學與研究用途，不構成投資建議。")
  live_box = st.container(border=True)
  c1, c2 = st.columns([1, 3])
  days = c1.select_slider("證交所資料天數", [10, 20, 40, 60], value=20, key="pm_days")
  c2.caption("跌停家數與融資維持率要逐日向證交所查詢（每天 2 次、間隔 0.4 秒），第一次 20 天約 20 秒，"
             "之後同一天的資料會共用快取。融資資料約晚上 9 點後才會有當天的值。")
  if st.button("🔄 更新資料", key="pm_go", type="primary"):
    fetch_vix.clear()
    fetch_foreign_futures.clear()
    st.session_state.pop("pm_frame", None)
  if "pm_frame" not in st.session_state or st.session_state.get("pm_days_used") != days:
    bar = st.progress(0.0, text="下載期交所資料…")
    df = build_frame(days, progress=lambda x, t: bar.progress(x, text=t))
    bar.empty()
    st.session_state["pm_frame"], st.session_state["pm_days_used"] = df, days
  df = st.session_state["pm_frame"]
  if df.empty:
    st.error("期交所與證交所都抓不到資料，可能是網站暫時無法連線，稍後再按「更新資料」。")
    return

  with live_box:
    auto = st.toggle("每分鐘自動更新盤中即時", value=trading_now(), key="pm_live_auto")
    st.fragment(run_every=60 if auto else None)(lambda: _live_section(sj, sj_retry))()

  ev = evaluate(df)
  light, heat, bottom = overall(ev)
  last_day = df.dropna(how="all").index[-1].date()
  st.markdown(f"### 📅 收盤判讀：{light}")
  st.caption(f"資料日期 {last_day}　｜　恐慌升溫 {heat}／5 項　｜　見底訊號 {bottom}／5 項")
  mark = lambda x: "無資料" if x is None else ("🔴 是" if x else "—")
  markb = lambda x: "無資料" if x is None else ("🟢 是" if x else "—")
  view = ev.assign(恐慌升溫=ev["恐慌升溫"].map(mark), 見底訊號=ev["見底訊號"].map(markb))
  st.dataframe(view, hide_index=True, width="stretch", column_config={
      "說明": st.column_config.TextColumn(width="large")})
  st.plotly_chart(chart(df, days))
  tab_data, tab_rules = st.tabs(["📋 每日數據", "📖 規則"])
  with tab_data:
    show = df.iloc[::-1].dropna(how="all")
    st.dataframe(show, width="stretch", column_config={
        c: st.column_config.NumberColumn(format="%.1f") for c in ("VIX", "未平倉PCR", "成交量PCR", "融資維持率", "融資金額億")})
    st.download_button("⬇️ 下載 CSV", show.to_csv().encode("utf-8-sig"), "panic_monitor.csv", "text/csv", key="pm_dl")
  with tab_rules:
    st.markdown("```text\n" + (__doc__ or "").strip() + "\n```")
