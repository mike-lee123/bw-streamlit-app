"""🧠 AI 投資研究團隊艙的「⚡ 即時 AI 研判」分頁（來源：桌面\\ai-research\\ai-research-pod）。

輸入代號 → 抓 Yahoo 財務與均線 → 一次 AI 呼叫，由總經／產業／基本面／技術面／反方風控／投資總監
六個角色寫成研報 → 圖表＋HTML 研報下載。

AI 來源（依序）：
  1. 本機 Ollama（qwen2.5:7b，localhost:11434 有開就用，不耗額度；雲端沒有）
  2. Gemini：網頁輸入自己的金鑰（只存在這次瀏覽的記憶體），或 Secrets 的 GEMINI_API_KEY＋GEMINI_PIN。
     網站是公開的：要在網頁輸入正確的 GEMINI_PIN 才會用 Secrets 的金鑰，避免訪客用光擁有者的額度。
AI 沒回應或格式錯誤時不假裝有分析：直接顯示錯誤，不產生範本研報。
金鑰不寫進任何檔案。
"""

from __future__ import annotations

import threading
import html
import json
import os
import re
import time
from datetime import date, datetime

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
import yfinance as yf

import pin_guard

GEMINI_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash-lite")   # 主力額度用盡（429）自動換備援
OLLAMA_URL = "http://localhost:11434"
OLLAMA_MODEL = "qwen2.5:7b"
DAILY_LIMIT = 520                                                # 兩個模型免費額度合計的保守上限
_USAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".gemini_usage.json")
BULL, BEAR, NEUTRAL = "#e03131", "#2f9e44", "#868e96"            # 台股慣例：紅多綠空


# ───────────────────────── 金鑰 ─────────────────────────
def _secret(name: str) -> str:
  try:
    return str(st.secrets.get(name, "") or "")
  except Exception:  # noqa: BLE001  沒有 secrets 檔
    return ""


def _secrets_ready() -> bool:
  return bool(_secret("GEMINI_API_KEY") and _secret("GEMINI_PIN"))


def _pin_ok() -> bool:
  return pin_guard.check("GEMINI_PIN", _secret("GEMINI_PIN"), str(st.session_state.get("pod_pin") or ""))


def gemini_key() -> str:
  own = _own_key()
  if own:
    return own
  if _secret("GEMINI_API_KEY"):
    # Streamlit Cloud 會把 Secrets 也放進環境變數，所以有 Secrets 金鑰時一律要密碼，不退回環境變數
    return _secret("GEMINI_API_KEY").strip() if _secrets_ready() and _pin_ok() else ""
  return os.environ.get("GEMINI_API_KEY", "").strip()      # 本機自己設的環境變數


@st.cache_data(ttl=30, show_spinner=False)
def ollama_ready() -> bool:
  try:
    r = requests.get(f"{OLLAMA_URL}/api/tags", timeout=1)
    return r.status_code == 200 and any(m.get("name") == OLLAMA_MODEL for m in r.json().get("models", []))
  except Exception:  # noqa: BLE001
    return False


# ───────────────────────── 每日額度 ─────────────────────────
def _own_key() -> str:
  """訪客自己在網頁填的金鑰（用他自己的額度，不計入擁有者的每日次數）"""
  return str(st.session_state.get("pod_key") or "").strip()


_USAGE_LOCK = threading.Lock()


def usage_today() -> int:
  try:
    with open(_USAGE_FILE, encoding="utf-8") as f:
      d = json.load(f)
    return int(d.get("count", 0)) if d.get("date") == date.today().isoformat() else 0
  except Exception:  # noqa: BLE001
    return 0


def _add_usage() -> None:
  with _USAGE_LOCK:
    _write_usage()


def _write_usage() -> None:
  count = usage_today() + 1                      # 先讀；用 "w" 開檔會先清空檔案
  try:
    with open(_USAGE_FILE, "w", encoding="utf-8") as f:
      json.dump({"date": date.today().isoformat(), "count": count}, f)
  except Exception:  # noqa: BLE001
    pass


# ───────────────────────── 資料 ─────────────────────────
@st.cache_data(ttl=600, show_spinner=False)
def resolve(code: str) -> tuple[str, pd.DataFrame]:
  """代號 → (Yahoo 代號, 近 1 年日 K)。台股自動試 .TW／.TWO。"""
  raw = code.strip().upper()
  base = raw.replace(".TWO", "").replace(".TW", "")
  if base.isdigit() or re.fullmatch(r"\d{4,6}[A-Z]?", base):
    cands = [f"{base}.TWO", f"{base}.TW"] if raw.endswith(".TWO") else [f"{base}.TW", f"{base}.TWO"]
  else:
    cands = [raw]
  for sym in cands:
    try:
      h = yf.Ticker(sym).history(period="1y", interval="1d")
    except Exception:  # noqa: BLE001
      continue
    if h is not None and not h.empty and len(h) >= 5:
      h = h[["Open", "High", "Low", "Close", "Volume"]].copy()
      h.index = pd.to_datetime(h.index).tz_localize(None)
      return sym, h
  return "", pd.DataFrame()


@st.cache_data(ttl=3600, show_spinner=False)
def fundamentals(sym: str) -> dict:
  try:
    info = yf.Ticker(sym).info or {}
  except Exception:  # noqa: BLE001
    info = {}

  def num(k, mul=1.0):
    v = info.get(k)
    return round(float(v) * mul, 2) if isinstance(v, (int, float)) else None

  return {"name": info.get("longName") or info.get("shortName") or "",
          "trailing_pe": num("trailingPE"), "forward_pe": num("forwardPE"), "eps": num("trailingEps"),
          "gross_margin": num("grossMargins", 100), "operating_margin": num("operatingMargins", 100),
          "revenue_growth_yoy": num("revenueGrowth", 100),
          "52w_high": num("fiftyTwoWeekHigh"), "52w_low": num("fiftyTwoWeekLow")}


def market_facts(sym: str, hist: pd.DataFrame, name: str) -> dict:
  c = hist["Close"]
  f = fundamentals(sym)
  f.update({"name": name or f["name"] or sym, "price": round(float(c.iloc[-1]), 2),
            "date": hist.index[-1].strftime("%Y-%m-%d"),
            "ma20": round(float(c.rolling(20).mean().iloc[-1]), 2) if len(c) >= 20 else None,
            "ma60": round(float(c.rolling(60).mean().iloc[-1]), 2) if len(c) >= 60 else None,
            "ret_20d": round((float(c.iloc[-1]) / float(c.iloc[-21]) - 1) * 100, 2) if len(c) > 21 else None,
            "vol_ratio": round(float(hist["Volume"].iloc[-1] / hist["Volume"].tail(20).mean()), 2)
            if hist["Volume"].tail(20).mean() > 0 else None})
  f["52w_high"] = f["52w_high"] or round(float(hist["High"].max()), 2)
  f["52w_low"] = f["52w_low"] or round(float(hist["Low"].min()), 2)
  return f


# ───────────────────────── AI ─────────────────────────
SCHEMA = """{
  "macro": {"stance": "偏多/中性/偏空", "risk_score": 1～10 的數字, "liquidity_cycle": "...", "sovereign_capex_impact": "政策、補貼或監管對該產業的影響", "macro_transmission_logic": "總經對終端需求的傳導"},
  "industry": {"growth_sustainability": "成長週期階段", "supply_chain_health": "上游成本與交付現況", "demand_trend": "主要客戶／終端需求與訂單能見度", "moat": "競爭優勢與護城河", "concentration_risk": "客戶集中度與同業競爭"},
  "fundamental": {"fair_value_target": 數字, "revenue_quality": "...", "valuation_model": "估值邏輯與乘數", "catalysts": ["...", "...", "..."]},
  "technical": {"trend_structure": "...", "key_support_resistance": "...", "volatility_and_volume": "...", "entry_strategy": "..."},
  "risk_review": {"alert_level": "低度風險/中度風險/高度風險", "bear_case_target": 數字, "valuation_pushback": "...", "stress_test_scenario": "...", "structural_vulnerabilities": ["...", "...", "..."]},
  "final_verdict": {"rating": "評級（例：逢低布局 Accumulate）", "weighted_target_price": 數字, "bull_prob": 0～1, "base_prob": 0～1, "bear_prob": 0～1, "stop_loss_boundary": "...", "executive_summary": "..."}
}"""


def build_prompt(f: dict, context: str) -> str:
  def v(k, unit=""):
    return "無資料" if f.get(k) is None else f"{f[k]}{unit}"

  facts = (f"- 標的：{f['name']}（{f['symbol']}），資料日 {f['date']}\n- 收盤價：{f['price']}\n"
           f"- 本益比（近四季）：{v('trailing_pe', ' 倍')}；預估本益比：{v('forward_pe', ' 倍')}；近四季 EPS：{v('eps')}\n"
           f"- 毛利率：{v('gross_margin', '%')}；營業利益率：{v('operating_margin', '%')}；營收年增率：{v('revenue_growth_yoy', '%')}\n"
           f"- 52 週區間：{v('52w_low')} ～ {v('52w_high')}\n- 月線 20MA：{v('ma20')}；季線 60MA：{v('ma60')}；"
           f"近 20 日漲跌：{v('ret_20d', '%')}；今日量／20 日均量：{v('vol_ratio', ' 倍')}")
  return (
    "你是機構投資研究委員會，成員有總經、產業、基本面、技術面分析師、反方風控官與投資總監。"
    f"請針對【{f['name']}】寫一份繁體中文（台灣用語）研報。\n\n【客觀數據】\n{facts}\n\n"
    f"【使用者補充背景】\n{context.strip() or '（無）'}\n\n【規範】\n"
    "1. 先判斷這家公司真實所屬產業，用該產業適用的邏輯與術語；不相關時不得提半導體、雲端服務商等科技術語；不得拒答。\n"
    "2. 只能引用上面給的數字；沒有提供的數字（新聞、財測、法說內容）不要捏造，需要時寫「資料未提供」。\n"
    "3. 價位必須和收盤價在合理範圍內；三個情境機率加總為 1。\n"
    "4. 反方風控官要真的唱反調，指出樂觀假設的弱點。\n"
    f"5. 只輸出一個 JSON 物件，結構如下：\n{SCHEMA}"
  )


def _parse(text: str) -> dict:
  t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()
  m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.DOTALL)
  if m:
    t = m.group(1)
  a, b = t.find("{"), t.rfind("}")
  return json.loads(t[a:b + 1] if a != -1 and b > a else t)


def _call_ollama(prompt: str) -> str:
  r = requests.post(f"{OLLAMA_URL}/api/generate", timeout=600, json={
    "model": OLLAMA_MODEL, "prompt": prompt, "format": "json", "stream": False,
    "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 2500}})
  r.raise_for_status()
  return r.json().get("response", "")


def _call_gemini(prompt: str, key: str) -> tuple[str, str]:
  from google import genai
  from google.genai import errors, types
  client = genai.Client(api_key=key)
  cfg = types.GenerateContentConfig(temperature=0.2, response_mime_type="application/json")
  last = "沒有可用的模型"
  for model in GEMINI_MODELS:
    for attempt in range(2):
      try:
        resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
        return resp.text or "", model
      except errors.ClientError as e:
        code = getattr(e, "code", None)
        if code == 429:
          last = f"{model} 今日額度用完"
          break
        if code in (400, 401, 403):
          raise RuntimeError("Gemini 金鑰不正確或沒有權限") from None
        raise RuntimeError(f"Gemini 回應錯誤（{code}）") from None
      except errors.ServerError:
        last = f"{model} 暫時過載"
        if attempt == 0:
          time.sleep(5)
      except Exception as e:  # noqa: BLE001  例外訊息可能含金鑰，只回傳類型
        raise RuntimeError(f"連不上 Gemini（{type(e).__name__}）") from None
  raise RuntimeError(last)


def _num(x, default):
  try:
    v = float(x)
    return v if v == v else default
  except (TypeError, ValueError):
    return default


def normalize(d: dict, price: float) -> tuple[dict, list[str]]:
  """補齊欄位、修正機率、檢查價位是否離譜；回傳 (報告, 警示)"""
  warn = []
  out = {k: dict(d.get(k) or {}) for k in ("macro", "industry", "fundamental", "technical", "risk_review", "final_verdict")}
  fv = out["final_verdict"]
  probs = [max(0.0, _num(fv.get(k), 0)) for k in ("bull_prob", "base_prob", "bear_prob")]
  if sum(probs) <= 0:
    probs = [0.25, 0.5, 0.25]
    warn.append("AI 沒給情境機率，暫以 25／50／25 顯示。")
  if max(probs) > 1.5:                                   # 寫成百分比
    probs = [p / 100 for p in probs]
  s = sum(probs)
  fv["bull_prob"], fv["base_prob"], fv["bear_prob"] = (p / s for p in probs)
  for sec, key, label in (("fundamental", "fair_value_target", "基本面目標價"),
                          ("final_verdict", "weighted_target_price", "加權目標價"),
                          ("risk_review", "bear_case_target", "熊市防守價")):
    v = _num(out[sec].get(key), None)
    if v is None or v <= 0:
      out[sec][key] = None
      warn.append(f"AI 沒給{label}。")
    else:
      if not 0.3 * price <= v <= 3 * price:
        warn.append(f"{label} {v:,.2f} 與收盤價 {price:,.2f} 差太多，請存疑。")
      out[sec][key] = v
  out["macro"]["risk_score"] = min(10.0, max(0.0, _num(out["macro"].get("risk_score"), 5.0)))
  for sec, key in (("fundamental", "catalysts"), ("risk_review", "structural_vulnerabilities")):
    lst = out[sec].get(key)
    out[sec][key] = [str(x) for x in lst] if isinstance(lst, list) else ([str(lst)] if lst else [])
  return out, warn


def run_pod(f: dict, context: str, use_ollama: bool = False) -> dict:
  prompt = build_prompt(f, context)
  if use_ollama:
    try:
      text = _call_ollama(prompt)
    except requests.Timeout:
      raise RuntimeError("本機 Ollama 超過 10 分鐘沒回應（電腦太忙或模型還在處理上一份）") from None
    except Exception as e:  # noqa: BLE001
      raise RuntimeError(f"本機 Ollama 失敗（{type(e).__name__}）") from None
    engine = f"本機 Ollama（{OLLAMA_MODEL}）"
  else:
    key = gemini_key()
    if not key:
      if _secrets_ready():
        locked = "（錯太多次，已鎖定）" if pin_guard.locked_minutes("GEMINI_PIN") else ""
        raise RuntimeError(f"研報密碼不正確或還沒輸入{locked}")
      raise RuntimeError("還沒設定 Gemini 金鑰")
    owner = not _own_key()                       # 用的是 Secrets／環境變數的擁有者金鑰
    if owner and usage_today() >= DAILY_LIMIT:
      raise RuntimeError(f"今日 Gemini 額度（{DAILY_LIMIT} 次）已用完")
    text, model = _call_gemini(prompt, key)
    if owner:
      _add_usage()
    engine = f"Gemini（{model}）"
  try:
    data = _parse(text)
  except Exception:  # noqa: BLE001
    raise RuntimeError("AI 回傳的不是有效 JSON，請再按一次") from None
  rep, warn = normalize(data, f["price"])
  return {"report": rep, "warn": warn, "facts": f, "engine": engine,
          "time": datetime.now().strftime("%Y-%m-%d %H:%M")}


# ───────────────────────── 圖表 ─────────────────────────
def _levels(rep: dict) -> dict:
  return {k: v for k, v in (("加權目標價", rep["final_verdict"]["weighted_target_price"]),
                            ("基本面目標價", rep["fundamental"]["fair_value_target"]),
                            ("熊市防守價", rep["risk_review"]["bear_case_target"])) if v}


def fig_price(hist: pd.DataFrame, rep: dict, template: str) -> go.Figure:
  h = hist.tail(130)
  c = hist["Close"]
  fig = go.Figure(go.Candlestick(x=h.index, open=h["Open"], high=h["High"], low=h["Low"], close=h["Close"],
                                 name="日K", increasing_line_color=BULL, decreasing_line_color=BEAR))
  for n, col in ((20, "#f59f00"), (60, "#7048e8")):
    fig.add_trace(go.Scatter(x=h.index, y=c.rolling(n).mean().tail(len(h)), name=f"MA{n}", line=dict(width=1.3, color=col)))
  for (name, v), col in zip(_levels(rep).items(), (BULL, "#e8590c", BEAR)):
    fig.add_hline(y=v, line_dash="dash", line_color=col, annotation_text=f"{name} {v:,.2f}",
                  annotation_position="top left")
  fig.update_layout(template=template, height=420, margin=dict(l=10, r=10, t=40, b=10), xaxis_rangeslider_visible=False,
                    title="近半年走勢與 AI 價位", legend=dict(orientation="h", y=1.02, x=1, xanchor="right"))
  return fig


def fig_scenario(rep: dict, template: str) -> go.Figure:
  fv = rep["final_verdict"]
  fig = go.Figure()
  for name, k, col in (("牛市", "bull_prob", BULL), ("基準", "base_prob", NEUTRAL), ("熊市", "bear_prob", BEAR)):
    fig.add_trace(go.Bar(y=["情境"], x=[fv[k]], name=name, orientation="h", marker_color=col,
                         text=f"{name} {fv[k]:.0%}", textposition="inside", insidetextanchor="middle"))
  fig.update_layout(template=template, barmode="stack", height=140, showlegend=False, title="情境機率",
                    margin=dict(l=10, r=10, t=40, b=10), xaxis=dict(tickformat=".0%", range=[0, 1]), yaxis=dict(visible=False))
  return fig


def fig_ladder(price: float, rep: dict, template: str) -> go.Figure:
  rows = [("熊市防守價", rep["risk_review"]["bear_case_target"], BEAR), ("收盤價", price, NEUTRAL),
          ("基本面目標價", rep["fundamental"]["fair_value_target"], "#e8590c"),
          ("加權目標價", rep["final_verdict"]["weighted_target_price"], BULL)]
  rows = [r for r in rows if r[1]]
  fig = go.Figure(go.Bar(y=[r[0] for r in rows], x=[r[1] for r in rows], orientation="h",
                         marker_color=[r[2] for r in rows],
                         text=[f"{r[1]:,.2f}（{r[1] / price - 1:+.1%}）" for r in rows], textposition="auto"))
  lo = min(r[1] for r in rows)
  fig.update_layout(template=template, height=230, title="目標價階梯", margin=dict(l=10, r=10, t=40, b=10),
                    xaxis=dict(range=[lo * 0.9, max(r[1] for r in rows) * 1.05]))
  return fig


# ───────────────────────── HTML 研報 ─────────────────────────
SECTIONS = [
  ("🌐 總經策略", "macro", [("展望立場", "stance"), ("風險評分（/10）", "risk_score"), ("流動性與央行", "liquidity_cycle"),
                         ("政策與財政", "sovereign_capex_impact"), ("傳導邏輯", "macro_transmission_logic")]),
  ("🏭 產業分析", "industry", [("成長階段", "growth_sustainability"), ("供應鏈", "supply_chain_health"),
                           ("需求與訂單", "demand_trend"), ("護城河", "moat"), ("集中度與競爭", "concentration_risk")]),
  ("📊 基本面估值", "fundamental", [("基本面目標價", "fair_value_target"), ("營收品質", "revenue_quality"),
                              ("估值邏輯", "valuation_model"), ("催化劑", "catalysts")]),
  ("📈 技術面", "technical", [("趨勢架構", "trend_structure"), ("支撐與壓力", "key_support_resistance"),
                          ("量價與波動", "volatility_and_volume"), ("佈局與停損", "entry_strategy")]),
  ("🛡️ 反方風控", "risk_review", [("警戒等級", "alert_level"), ("熊市防守價", "bear_case_target"),
                              ("估值質疑", "valuation_pushback"), ("壓力測試", "stress_test_scenario"),
                              ("結構性脆弱點", "structural_vulnerabilities")]),
]


def _fmt(v) -> str:
  if isinstance(v, list):
    return "<ul>" + "".join(f"<li>{html.escape(str(x))}</li>" for x in v) + "</ul>"
  if isinstance(v, float):
    return f"{v:,.2f}"
  return html.escape(str(v if v not in (None, "") else "—"))


def to_html(res: dict, figs: list[go.Figure]) -> str:
  rep, f = res["report"], res["facts"]
  fv = rep["final_verdict"]
  wt = fv["weighted_target_price"]
  kpi = [("最終評級", fv.get("rating", "—")), ("收盤價", f"{f['price']:,.2f}"),
         ("加權目標價", f"{wt:,.2f}（{wt / f['price'] - 1:+.1%}）" if wt else "—"),
         ("風控等級", rep["risk_review"].get("alert_level", "—"))]
  charts = "".join(fig.to_html(full_html=False, include_plotlyjs="cdn" if i == 0 else False)
                   for i, fig in enumerate(figs))
  body = "".join(
    f"<h2>{t}</h2><table>" + "".join(f"<tr><th>{lab}</th><td>{_fmt(rep[sec].get(k))}</td></tr>" for lab, k in rows)
    + "</table>" for t, sec, rows in SECTIONS)
  warn = "".join(f"<li>{html.escape(w)}</li>" for w in res["warn"])
  return f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<title>{html.escape(f['name'])} AI 研報</title><style>
body{{font-family:"Microsoft JhengHei","Noto Sans TC",sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#212529}}
h1{{border-bottom:3px solid #1c3d6e;padding-bottom:6px}} h2{{border-left:5px solid #1c3d6e;padding-left:8px;margin-top:28px}}
.kpi{{display:flex;gap:10px}} .kpi div{{flex:1;border:1px solid #dee2e6;border-radius:8px;padding:10px}}
.kpi small{{color:#868e96}} .kpi b{{display:block;font-size:20px}}
table{{border-collapse:collapse;width:100%}} th{{width:150px;text-align:left;vertical-align:top;background:#f1f3f5}}
th,td{{border:1px solid #dee2e6;padding:8px}} .sum{{background:#f8f9fa;border-left:5px solid {BULL};padding:12px}}
.warn{{background:#fff4e6;padding:8px 12px}} footer{{color:#868e96;font-size:12px;margin-top:30px}}
</style></head><body>
<h1>{html.escape(f['name'])}（{html.escape(f['symbol'])}）AI 投研研報</h1>
<p>資料日 {f['date']}｜產生時間 {res['time']}｜AI：{html.escape(res['engine'])}</p>
<div class="kpi">{''.join(f'<div><small>{a}</small><b>{html.escape(str(b))}</b></div>' for a, b in kpi)}</div>
<h2>🎯 投資總監裁決</h2><div class="sum"><p>{_fmt(fv.get('executive_summary'))}</p>
<p><b>動態防守線：</b>{_fmt(fv.get('stop_loss_boundary'))}</p></div>
{f'<ul class="warn">{warn}</ul>' if warn else ''}
{charts}{body}
<footer>本研報由 AI 依 Yahoo 公開數據與使用者補充背景自動產生，數字可能有誤，僅供研究參考，不構成投資建議。</footer>
</body></html>"""


# ───────────────────────── 畫面 ─────────────────────────
def _key_settings() -> None:
  if _secrets_ready():
    st.text_input("研報密碼（使用 Secrets 的 Gemini 金鑰）", type="password", key="pod_pin",
                  help="Secrets 的 GEMINI_PIN。網站是公開的，輸入正確才會使用擁有者的金鑰。")
    wait = pin_guard.locked_minutes("GEMINI_PIN")
    if wait:
      st.error(f"密碼錯太多次，已鎖定，約 {wait} 分鐘後再試。")
    elif st.session_state.get("pod_pin"):
      (st.success if _pin_ok() else st.error)("研報密碼正確。" if _pin_ok() else "研報密碼不正確。")
    st.caption("或填自己的金鑰：")
  st.text_input("Gemini API Key", type="password", key="pod_key",
                help="到 Google AI Studio（aistudio.google.com）免費申請。只存在這次瀏覽的記憶體，不會寫進任何檔案。")
  st.caption("不想每次填：本機寫進 `.streamlit/secrets.toml`，Streamlit Cloud 寫在 App settings → Secrets，"
             "兩行都要填：`GEMINI_API_KEY`、`GEMINI_PIN`（研報密碼）。這兩處都不會上傳到 GitHub。")


def render(names: dict | None = None, template: str = "plotly_dark") -> None:
  names = names or {}
  st.caption("輸入代號 → 抓 Yahoo 財務與均線 → AI 以總經／產業／基本面／技術面／反方風控／投資總監六個角色寫成研報。"
             "AI 會出錯，價位與敘述請和其他艙交叉確認；不構成投資建議。")
  has_key = bool(gemini_key())
  e1, e2 = st.columns([2, 1])
  use_ollama = False
  if ollama_ready():
    opts = ["Gemini（快，約 20 秒）", f"本機 Ollama {OLLAMA_MODEL}（免額度，CPU 約 3～6 分鐘）"]
    use_ollama = e1.radio("AI 來源", opts, index=0 if has_key else 1, horizontal=True, key="pod_engine") == opts[1]
  with e2.popover("⚙️ Gemini 金鑰" + ("（✅ 已設定）" if has_key else "（尚未設定）")):
    _key_settings()
  if not use_ollama:
    st.caption(f"Gemini 今日已用 {usage_today()} / {DAILY_LIMIT} 次（主力 {GEMINI_MODELS[0]} 用完自動換 {GEMINI_MODELS[1]}）")

  c1, c2 = st.columns([1, 2])
  st.session_state.setdefault("pod_code", "2330")
  code = c1.text_input("股票代號", key="pod_code",
                       help="台股輸入 4 碼（自動判斷上市／上櫃），美股輸入代號如 NVDA")
  context = c2.text_area("補充背景（可留空）", key="pod_ctx", height=80,
                         placeholder="例如：法說會重點、最新月營收、你關心的題材。AI 只會引用這裡和 Yahoo 的數字。")
  results = st.session_state.setdefault("pod_results", {})
  history = st.session_state.setdefault("pod_history", [])

  if st.button("🚀 產生 AI 研報", type="primary", key="pod_run", disabled=not code.strip()):
    err = ""                                      # 錯誤訊息放在 status 外面，摺疊時也看得到
    with st.status(f"⏳ 抓資料並請 AI 分析 {code.strip()} …", expanded=False) as s:
      sym, hist = resolve(code)
      if not sym:
        err = f"Yahoo 查不到「{code.strip()}」的行情，請確認代號。"
      else:
        base = sym.split(".")[0]
        f = market_facts(sym, hist, names.get(base, ""))
        f["symbol"] = sym
        try:
          res = run_pod(f, context, use_ollama)
        except RuntimeError as e:
          hint = "按上方「⚙️ Gemini 金鑰」設定。" if ("金鑰" in str(e) or "密碼" in str(e)) else ""
          err = f"AI 分析失敗：{e}。{hint}沒有產生研報（不使用範本冒充 AI 分析）。"
      if err:
        s.update(label=err.split("。")[0], state="error")
    if err:
      st.error(err)
      return
    with s:
      results[sym] = res
      st.session_state["pod_last"] = sym
      fv = res["report"]["final_verdict"]
      history.insert(0, {"時間": res["time"], "代號": sym, "名稱": f["name"], "收盤價": f["price"],
                         "評級": fv.get("rating", ""), "加權目標價": fv["weighted_target_price"],
                         "風控等級": res["report"]["risk_review"].get("alert_level", ""), "AI": res["engine"]})
      s.update(label=f"✅ {f['name']} 研報完成（{res['engine']}）", state="complete")

  sym = st.session_state.get("pod_last")
  res = results.get(sym)
  if not res:
    return
  rep, f = res["report"], res["facts"]
  fv = rep["final_verdict"]
  hist = resolve(sym)[1]
  st.markdown(f"### 🎯 {f['name']}（{sym}）　<small>{res['time']}｜{res['engine']}</small>", unsafe_allow_html=True)
  k1, k2, k3, k4 = st.columns(4)
  k1.metric("最終評級", fv.get("rating", "—"))
  k2.metric("收盤價", f"{f['price']:,.2f}", help=f"資料日 {f['date']}")
  wt = fv["weighted_target_price"]
  k3.metric("加權目標價", f"{wt:,.2f}" if wt else "—", f"{wt / f['price'] - 1:+.1%}" if wt else None)
  k4.metric("風控等級", rep["risk_review"].get("alert_level", "—"), f"總經風險 {rep['macro']['risk_score']:.1f}/10",
            delta_color="off")
  for w in res["warn"]:
    st.warning(w)
  st.info(f"**📝 投資總監總結：** {fv.get('executive_summary', '')}\n\n**📌 動態防守線：** {fv.get('stop_loss_boundary', '')}")

  figs = [fig_price(hist, rep, template), fig_scenario(rep, template), fig_ladder(f["price"], rep, template)]
  st.plotly_chart(figs[0], key="pod_fig_price")
  g1, g2 = st.columns(2)
  g1.plotly_chart(figs[1], key="pod_fig_scn")
  g2.plotly_chart(figs[2], key="pod_fig_ladder")

  tabs = st.tabs([t for t, _, _ in SECTIONS])
  for tab, (_, sec, rows) in zip(tabs, SECTIONS):
    with tab:
      for lab, k in rows:
        v = rep[sec].get(k)
        if isinstance(v, list):
          st.markdown(f"**{lab}：**\n" + "\n".join(f"- {x}" for x in v))
        else:
          st.markdown(f"**{lab}：** {v if v not in (None, '') else '—'}")

  light = [go.Figure(fg).update_layout(template="plotly_white") for fg in figs]
  st.download_button("📥 下載 HTML 研報（可用瀏覽器列印成 PDF）", to_html(res, light).encode("utf-8"),
                     file_name=f"{sym}_AI研報_{datetime.now():%Y%m%d}.html", mime="text/html", key="pod_dl")
  if history:
    st.markdown("##### 🗂️ 本次分析紀錄")
    st.dataframe(pd.DataFrame(history), hide_index=True, width="stretch")
