"""每日自動台股報告（給 Windows 工作排程器呼叫，不開網頁）。

  python daily_report.py post      盤後總結報告（建議 17:45）：在背景執行 app.py 的第 26 艙、按「產生今日總結報告」，
                                   存 reports/ 的 HTML 與 Markdown，再推 Telegram（摘要＋HTML 附件）
  python daily_report.py preopen   開盤前 6 大指標預測（建議 08:30）：推 Telegram 文字
  加 --ai                          盤後報告另外請 Claude 寫第八段 AI 研判（會產生 API 費用）
  加 --no-send                     只存檔、不推播（測試用）
  加 --force                       休市日也照跑（測試用）

設計：
  - 不改 app.py 與任何策略程式：用 Streamlit 內建的 AppTest 在背景跑 app.py（?cabin=summary），
    資料源強制 Yahoo（不登入永豐，避免擠掉盤中監控的連線）。
  - 盤後報告只在「今天是交易日」才產生（以證交所加權指數的最新交易日判斷），休市日直接略過。
  - Telegram 讀本機 .streamlit/secrets.toml 的 TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID（本機自用，不需推播密碼）。
    沒設定就只存檔。失敗會等 5 分鐘重試，最多 3 次；都失敗才推一則錯誤通知。
  - 執行紀錄寫在 logs/daily_report_YYYYMMDD.log。
教學與研究用途，不構成投資建議。
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)                                   # st.secrets 從工作目錄讀 .streamlit/secrets.toml
sys.path.insert(0, str(ROOT))
os.environ.setdefault("STREAMLIT_LOGGER_LEVEL", "error")   # 背景執行沒有網頁，關掉「No runtime」警告
os.environ["LOCAL_DATA_FILES"] = "true"          # 持股讀 data/holdings.csv、訊號戰績寫 data/signal_log.csv

import pandas as pd  # noqa: E402

REPORT_DIR = ROOT / "reports"
LOG_DIR = ROOT / "logs"
YAHOO_MODE = "強制 Yahoo Finance (免金鑰全標的)"   # 必須和 app.py 的 mode_display_map 一字不差
RETRIES, RETRY_WAIT = 3, 300                     # 最多試 3 次，間隔 5 分鐘
APP_TIMEOUT = 1800                               # 秒；掃描大族群加上 16 艙判讀可能要數分鐘

log = logging.getLogger("daily_report")


def _now() -> pd.Timestamp:
  return pd.Timestamp.now(tz="Asia/Taipei")


def _setup_log() -> None:
  LOG_DIR.mkdir(exist_ok=True)
  logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                      handlers=[logging.FileHandler(LOG_DIR / f"daily_report_{_now():%Y%m%d}.log", encoding="utf-8"),
                                logging.StreamHandler(sys.stdout)])
  logging.getLogger("streamlit").setLevel(logging.ERROR)   # AppTest 在背景執行時的「no runtime」警告很多


# ---------- Telegram ----------
def _tg() -> tuple[str, str]:
  import streamlit as st
  try:
    return (str(st.secrets.get("TELEGRAM_BOT_TOKEN", "") or "").strip(),
            str(st.secrets.get("TELEGRAM_CHAT_ID", "") or "").strip())
  except Exception:  # noqa: BLE001
    return "", ""


def send(text: str, files: list[Path] | None = None, enabled: bool = True) -> None:
  import notify
  tok, chat = _tg()
  if not enabled:
    log.info("--no-send：不推播")
    return
  if not (tok and chat):
    log.warning("沒有設定 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID，只存檔不推播")
    return
  for i in range(0, len(text), 4000):            # Telegram 單則上限 4096 字
    notify._call(tok, "sendMessage", chat_id=chat, text=text[i:i + 4000], disable_web_page_preview=True)
  for f in files or []:
    notify.send_document(tok, chat, f)
  log.info("已推播 Telegram（%d 個附件）", len(files or []))


# ---------- 盤後總結報告 ----------
def _is_trading_day() -> bool:
  import twse_data
  latest = twse_data.latest_trading_day()
  if latest is None:
    raise RuntimeError("查不到證交所最新交易日（證交所連線失敗）")
  return latest.date() == _now().date()


def run_summary() -> tuple:
  """在背景執行 app.py 的總結艙並按下產生報告；回傳 (sm_report, sm_trade)"""
  from streamlit.testing.v1 import AppTest
  at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=APP_TIMEOUT)
  at.query_params["cabin"] = "summary"
  at.session_state["sb_data_mode_radio"] = YAHOO_MODE
  log.info("載入 app.py（總結艙）…")
  at.run()
  if at.exception:
    raise RuntimeError("app.py 載入失敗：" + at.exception[0].message)
  log.info("產生今日總結報告（大盤投票＋族群掃描）…")
  at.button(key="sm_run").click().run()
  if at.exception:
    raise RuntimeError("產生報告時發生錯誤：" + at.exception[0].message)
  if "sm_report" not in at.session_state:
    errs = "；".join(e.value for e in at.error) or "原因不明"
    raise RuntimeError(f"沒有產生報告：{errs}")
  return at.session_state["sm_report"], at.session_state["sm_trade"]


def _codes(df: pd.DataFrame | None, prefix: str = "") -> list[str]:
  if df is None or df.empty:
    return []
  d = df[df["訊號"].astype(str).str.startswith(prefix)] if prefix else df
  return [f"{c} {n}".strip() for c, n in zip(d["代號"], d["名稱"])]


def summary_text(rep: tuple, trade: tuple) -> str:
  title, sections, regime, total, info, n_votes = rep
  buys, sells, added = trade
  lines = [f"📋 {title}", "",
           f"大盤燈號：{regime}（{total:+d} / {n_votes} 票）",
           f"加權指數 {info['twii']:,.2f}（{info['twii_chg']:+.2f}%）　USD/TWD {info['usdtwd']:.3f}"
           + (f"　VIX {info['vix']:.1f}" if "vix" in info else "")]
  b = _codes(buys)
  lines += ["", f"🟢 隔日買進（{len(b)} 檔）：" + ("、".join(b) if b else "無")]
  if buys is not None and not buys.empty:
    for _, r in buys.iterrows():
      lines.append(f"   {r['代號']} {r['名稱']}：開盤 ≤ {r['開盤上限（不追）']:,.2f}，停損 {r['停損']:,.2f}，{r['張數']}")
  if sells is not None and not sells.empty:
    lines.append("")
    lines.append("💼 持股：" + "、".join(f"{k} {v} 檔" for k, v in sells["訊號"].value_counts().items()))
    act = sells[~sells["訊號"].astype(str).str.startswith(("🟢", "⚪"))]
    for _, r in act.iterrows():
      lines.append(f"   {r['訊號']} {r['代號']} {r['名稱']}（建議賣出 {r['建議賣出股數']}）：{r['理由']}")
  if added:
    lines += ["", f"📒 已記入戰績 {added} 筆"]
  lines += ["", "完整報告（含圖表）見附件 HTML。規則的機械輸出，不構成投資建議。"]
  return "\n".join(lines)


def ai_section(title: str, sections: list):
  import ai_brief
  import summary_cabin as sc
  key, why = ai_brief.key_status()
  if not key:
    log.warning("略過 AI 研判：%s", why)
    return None
  md = sc.to_markdown(title, sections)
  try:
    res = ai_brief.generate(md, ai_brief.model_name(), key)
  except Exception as e:  # noqa: BLE001
    log.warning("AI 研判失敗：%s", ai_brief.error_text(e))
    return None
  bad = ai_brief.unmatched_numbers(res["text"], md)
  note = ("⚠️ 數字核對未通過：" + "、".join(bad)) if bad else "數字核對：通過。"
  return ("八、AI 研判（Claude 撰寫，僅供參考）", [res["text"], f"{note}（模型 {res['model']}）"])


def do_post(send_on: bool, with_ai: bool, force: bool = False) -> None:
  if not force and not _is_trading_day():
    log.info("今天不是交易日（證交所最新交易日不是今天），略過盤後報告")
    return
  import summary_cabin as sc
  rep, trade = run_summary()
  title, sections = rep[0], list(rep[1])
  if with_ai:
    extra = ai_section(title, sections)
    if extra:
      sections.append(extra)
  REPORT_DIR.mkdir(exist_ok=True)
  html_path = REPORT_DIR / f"{title}.html"
  html_path.write_text(sc.to_html(title, sections), encoding="utf-8")
  (REPORT_DIR / f"{title}.md").write_text(sc.to_markdown(title, sections), encoding="utf-8")
  log.info("已存檔：%s", html_path)
  send(summary_text(rep, trade), [html_path], send_on)


# ---------- 開盤前預測 ----------
def preopen_text(fc: dict) -> str:
  est, table = fc["est"], fc["table"]
  icon = {1: "🔺", 0: "➖", -1: "🔻"}
  lines = [f"🌅 開盤前趨勢預測 {_now():%m/%d %H:%M}", "",
           f"判斷：{est['view']}（合計 {est['total']:+d}；≥ +2 偏多、≤ −2 偏空）"]
  if est.get("note"):
    lines.append(f"⚠️ {est['note']}")
  lines.append("")
  for _, r in table.iterrows():
    chg = "—" if r["漲跌%"] is None or r["漲跌%"] != r["漲跌%"] else f"{r['漲跌%']:+.2f}%"
    lines.append(f"{icon.get(int(r['票']), '➖')} {r['指標']} {chg}：{r['讀數']}")
  lines.append("")
  if "night_last" in est:
    lines.append(f"台指期 08:45：從夜盤 {est['night_last']:,.0f} 接續（{est['night_pts']:+,.0f} 點，{est['night_chg']:+.2f}%）")
    lines.append(f"加權指數 09:00：估約 {est['twii_open']:,.0f}（前收 {est['twii_close']:,.2f}，{est['twii_open'] - est['twii_close']:+,.0f} 點）")
  else:
    lines.append(f"夜盤資料還沒有，無法估算開盤；加權指數前收 {est['twii_close']:,.2f}")
  if "adr_prem" in est:
    lines.append(f"台積電 ADR 換算 {est['implied_2330']:,.1f} 元，對 2330 收盤 {est['c2330']:,.1f} 溢價 {est['adr_prem']:+.1f}%")
  lines += ["", "預測僅供參考，不構成投資建議。"]
  return "\n".join(lines)


def do_preopen(send_on: bool, force: bool = False) -> None:
  if not force and _now().weekday() >= 5:
    log.info("週末，略過開盤前預測")
    return
  import preopen
  fc = preopen.forecast()                        # 不接永豐：夜盤用期交所已收盤資料
  text = preopen_text(fc)
  REPORT_DIR.mkdir(exist_ok=True)
  path = REPORT_DIR / f"開盤前預測_{_now():%Y-%m-%d}.txt"
  path.write_text(text, encoding="utf-8")
  log.info("已存檔：%s", path)
  send(text, None, send_on)


# ---------- 進入點 ----------
def main() -> int:
  p = argparse.ArgumentParser(description="每日自動台股報告")
  p.add_argument("mode", choices=["post", "preopen"])
  p.add_argument("--ai", action="store_true", help="盤後報告加上 Claude AI 研判（會產生 API 費用）")
  p.add_argument("--no-send", action="store_true", help="只存檔、不推播")
  p.add_argument("--force", action="store_true", help="休市日也照跑（測試用）")
  a = p.parse_args()
  _setup_log()
  log.info("===== 開始 %s =====", a.mode)
  err = None
  for attempt in range(1, RETRIES + 1):            # 證交所／Yahoo 偶爾限流：失敗就等幾分鐘再試
    try:
      if a.mode == "post":
        do_post(not a.no_send, a.ai, a.force)
      else:
        do_preopen(not a.no_send, a.force)
      log.info("===== 完成 %s =====", a.mode)
      return 0
    except Exception as e:  # noqa: BLE001
      err = e
      log.error("第 %d 次失敗：%s\n%s", attempt, e, traceback.format_exc())
      if attempt < RETRIES:
        log.info("%d 分鐘後重試…", RETRY_WAIT // 60)
        time.sleep(RETRY_WAIT)
  try:
    send(f"⚠️ 每日台股報告（{a.mode}）試了 {RETRIES} 次仍失敗：{err}\n詳情見 logs 資料夾。", None, not a.no_send)
  except Exception:  # noqa: BLE001
    log.error("錯誤通知也推播失敗")
  return 1


if __name__ == "__main__":
  sys.exit(main())
