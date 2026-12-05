"""盤中警示推播到手機（Telegram 機器人，免費）。

兩種設定方式，Token 與 chat id 必須成對、不混用：
  1. 網頁上輸入 Token＋chat id（只存在這次瀏覽的記憶體，用自己的機器人）
  2. Streamlit Secrets／本機 .streamlit/secrets.toml，並設推播密碼：
       TELEGRAM_BOT_TOKEN = "123456:ABC..."
       TELEGRAM_CHAT_ID = "123456789"
       TELEGRAM_PIN = "自訂密碼"
     網站是公開的：要在網頁輸入正確的推播密碼才會使用 Secrets 的機器人，避免訪客推播到擁有者手機。
     沒設 TELEGRAM_PIN 時 Secrets 的設定不會啟用。「查詢 chat id」只用網頁上輸入的 Token。
金鑰不寫進任何檔案；錯誤訊息不顯示網址（網址含金鑰）。
"""

from __future__ import annotations


import requests
import streamlit as st

import pin_guard

API = "https://api.telegram.org/bot{token}/{method}"
# 只推「要動作」的訊號；⏳ 等待、⚪ 觀望／放棄／無資料 不推
IMPORTANT = ("🔴", "🟠", "🟡", "🟢", "⛔")


def _secret(name: str) -> str:
  try:
    return str(st.secrets.get(name, "") or "")
  except Exception:  # noqa: BLE001  沒有 secrets 檔
    return ""


def _ui_pair() -> tuple[str, str]:
  return (str(st.session_state.get("tg_token") or "").strip(), str(st.session_state.get("tg_chat") or "").strip())


def from_secrets() -> bool:
  """Secrets 有完整的一組（含推播密碼）"""
  return bool(_secret("TELEGRAM_BOT_TOKEN") and _secret("TELEGRAM_CHAT_ID") and _secret("TELEGRAM_PIN"))


def pin_ok() -> bool:
  return pin_guard.check("TELEGRAM_PIN", _secret("TELEGRAM_PIN"), str(st.session_state.get("tg_pin") or ""))


def config() -> tuple[str, str]:
  """回傳 (Token, chat id)；兩者成對來自同一個來源，否則回傳空字串"""
  tok, chat = _ui_pair()
  if tok or chat:                                    # 網頁上有填：只用網頁的這一組
    return (tok, chat) if tok and chat else ("", "")
  if from_secrets() and pin_ok():
    return _secret("TELEGRAM_BOT_TOKEN").strip(), _secret("TELEGRAM_CHAT_ID").strip()
  return "", ""


def _call(token: str, method: str, **params) -> dict:
  if not token:
    raise RuntimeError("還沒填機器人 Token")
  try:
    r = requests.post(API.format(token=token, method=method), json=params, timeout=8)
    data = r.json()
  except Exception as e:  # noqa: BLE001  例外訊息含網址（含金鑰），只回傳類型
    raise RuntimeError(f"連不上 Telegram（{type(e).__name__}）") from None
  if not data.get("ok"):
    desc = str(data.get("description", r.status_code))
    if r.status_code in (401, 404):
      desc = "Token 不正確"
    elif "chat not found" in desc:
      desc = "找不到 chat id：請先在 Telegram 對機器人按「開始」或傳一句話"
    raise RuntimeError(f"Telegram 回應錯誤：{desc}")
  return data


def send(text: str) -> None:
  tok, chat = config()
  if not (tok and chat):
    ui_tok, ui_chat = _ui_pair()
    if ui_tok and not ui_chat:
      raise RuntimeError("還沒填 chat id")
    if ui_chat and not ui_tok:
      raise RuntimeError("還沒填機器人 Token")
    raise RuntimeError("推播密碼不正確" if from_secrets() and st.session_state.get("tg_pin") else "還沒設定 Telegram")
  _call(tok, "sendMessage", chat_id=chat, text=text[:4000], disable_web_page_preview=True)


def send_document(token: str, chat: str, path, caption: str = "") -> None:
  """傳檔案（例如每日報告 HTML）。給 daily_report.py 用；網頁不會呼叫。"""
  try:
    with open(path, "rb") as f:
      r = requests.post(API.format(token=token, method="sendDocument"), timeout=60,
                        data={"chat_id": chat, "caption": caption[:1000]},
                        files={"document": (str(getattr(path, "name", path)).split("\\")[-1], f)})
    data = r.json()
  except Exception as e:  # noqa: BLE001  例外訊息含網址（含金鑰），只回傳類型
    raise RuntimeError(f"連不上 Telegram（{type(e).__name__}）") from None
  if not data.get("ok"):
    raise RuntimeError(f"Telegram 傳檔失敗：{data.get('description', r.status_code)}")


def find_chats(token: str) -> list[tuple[str, str]]:
  """最近傳訊息給機器人的對話 → [(chat id, 名稱)]"""
  data = _call(token, "getUpdates")
  out = {}
  for u in data.get("result", []):
    m = u.get("message") or u.get("channel_post") or {}
    c = m.get("chat") or {}
    if "id" in c:
      out[str(c["id"])] = c.get("title") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) \
        or c.get("username") or ""
  return list(out.items())


def important(signal: str) -> bool:
  return str(signal).startswith(IMPORTANT)


def render_settings() -> None:
  """Telegram 設定（放在 popover 裡；外層是 expander，不能再用 expander）"""
  if from_secrets():
    st.text_input("推播密碼（使用 Secrets 裡的機器人）", type="password", key="tg_pin",
                  help="Secrets 的 TELEGRAM_PIN。網站是公開的，輸入正確才會推到擁有者的手機。")
    wait = pin_guard.locked_minutes("TELEGRAM_PIN")
    if wait:
      st.error(f"推播密碼錯太多次，已鎖定，約 {wait} 分鐘後再試。")
    elif pin_ok() and not any(_ui_pair()):
      st.success("推播密碼正確，使用 Secrets 的機器人（下方不用再填）。")
    elif st.session_state.get("tg_pin") and not pin_ok():
      st.error("推播密碼不正確。")
    st.caption("或在下面填你自己的機器人：")
  st.markdown(
    "**第一次設定（約 3 分鐘）**\n"
    "1. 手機 Telegram 搜尋 **@BotFather** → 傳 `/newbot` → 依指示取名字，最後會給一串 **Token**（像 `123456:ABC-xyz`）。\n"
    "2. 搜尋你剛建的機器人 → 按 **開始（Start）**，再隨便傳一句話。\n"
    "3. 把 Token 貼到下面，按「🔍 查詢 chat id」→ 按「使用 …」→「📨 傳送測試訊息」。")
  st.text_input("機器人 Token", type="password", key="tg_token",
                help="只存在這次瀏覽的記憶體，關掉網頁就消失，不會寫進任何檔案。")
  st.text_input("chat id", key="tg_chat")
  c1, c2 = st.columns(2)
  if c1.button("🔍 查詢 chat id", key="tg_find"):
    try:
      chats = find_chats(_ui_pair()[0])               # 只用網頁上輸入的 Token，不用 Secrets
      if not chats:
        st.warning("查不到：請先在 Telegram 對機器人按「開始」並傳一句話，再按一次。")
      else:
        st.session_state["tg_found"] = chats
    except RuntimeError as e:
      st.error(str(e))
  for cid, name in st.session_state.get("tg_found", []):
    if st.button(f"使用 {cid}（{name}）", key=f"tg_use_{cid}"):
      st.session_state["tg_chat_pending"] = cid
      st.rerun()
  if c2.button("📨 傳送測試訊息", key="tg_test"):
    try:
      send("✅ 併武盤中監控：Telegram 推播設定成功。")
      st.success("已送出，請看手機。")
    except RuntimeError as e:
      st.error(str(e))
  st.caption("不想每次重填 Token：本機寫進 `.streamlit/secrets.toml`、Streamlit Cloud 寫在 App settings → Secrets，"
             "三行都要填：`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`、`TELEGRAM_PIN`（推播密碼）。"
             "之後只要在上方輸入推播密碼。這兩處都不會上傳到 GitHub。")


def apply_pending() -> None:
  """「使用這個 chat id」按鈕：在 text_input 建立前寫入（Streamlit 不能在建立後改 widget 值）"""
  cid = st.session_state.pop("tg_chat_pending", None)
  if cid:
    st.session_state["tg_chat"] = cid
