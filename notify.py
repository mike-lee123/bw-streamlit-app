"""盤中警示推播到手機（Telegram 機器人，免費）。

金鑰來源（依序）：網頁上輸入（只存在這次瀏覽的記憶體）→ Streamlit Secrets／本機 .streamlit/secrets.toml：
  TELEGRAM_BOT_TOKEN = "123456:ABC..."
  TELEGRAM_CHAT_ID = "123456789"
金鑰不寫進任何檔案；錯誤訊息不顯示網址（網址含金鑰）。
"""

from __future__ import annotations

import requests
import streamlit as st

API = "https://api.telegram.org/bot{token}/{method}"
# 只推「要動作」的訊號；⏳ 等待、⚪ 觀望／放棄／無資料 不推
IMPORTANT = ("🔴", "🟠", "🟡", "🟢", "⛔")


def _secret(name: str) -> str:
  try:
    return str(st.secrets.get(name, "") or "")
  except Exception:  # noqa: BLE001  沒有 secrets 檔
    return ""


def config() -> tuple[str, str]:
  tok = st.session_state.get("tg_token") or _secret("TELEGRAM_BOT_TOKEN")
  chat = st.session_state.get("tg_chat") or _secret("TELEGRAM_CHAT_ID")
  return str(tok).strip(), str(chat).strip()


def from_secrets() -> bool:
  return bool(_secret("TELEGRAM_BOT_TOKEN") and _secret("TELEGRAM_CHAT_ID"))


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
    if r.status_code == 401:
      desc = "Token 不正確"
    elif "chat not found" in desc:
      desc = "找不到 chat id：請先在 Telegram 對機器人按「開始」或傳一句話"
    raise RuntimeError(f"Telegram 回應錯誤：{desc}")
  return data


def send(text: str) -> None:
  tok, chat = config()
  if not chat:
    raise RuntimeError("還沒填 chat id")
  _call(tok, "sendMessage", chat_id=chat, text=text[:4000], disable_web_page_preview=True)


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
  if from_secrets() and not st.session_state.get("tg_token"):
    st.success("已從 Secrets 讀到 Telegram 設定。")
  st.markdown(
    "**第一次設定（約 3 分鐘）**\n"
    "1. 手機 Telegram 搜尋 **@BotFather** → 傳 `/newbot` → 依指示取名字，最後會給一串 **Token**（像 `123456:ABC-xyz`）。\n"
    "2. 搜尋你剛建的機器人 → 按 **開始（Start）**，再隨便傳一句話。\n"
    "3. 把 Token 貼到下面，按「🔍 查詢 chat id」→ 按「📨 傳送測試訊息」。")
  st.text_input("機器人 Token", type="password", key="tg_token",
                help="只存在這次瀏覽的記憶體，關掉網頁就消失，不會寫進任何檔案。")
  st.text_input("chat id", key="tg_chat")
  c1, c2 = st.columns(2)
  if c1.button("🔍 查詢 chat id", key="tg_find"):
    try:
      chats = find_chats(config()[0])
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
  st.caption("不想每次重填：本機寫進 `.streamlit/secrets.toml`、Streamlit Cloud 寫在 App settings → Secrets：\n"
             "`TELEGRAM_BOT_TOKEN = \"…\"`、`TELEGRAM_CHAT_ID = \"…\"`（這兩處都不會上傳到 GitHub）。")


def apply_pending() -> None:
  """「使用這個 chat id」按鈕：在 text_input 建立前寫入（Streamlit 不能在建立後改 widget 值）"""
  cid = st.session_state.pop("tg_chat_pending", None)
  if cid:
    st.session_state["tg_chat"] = cid
