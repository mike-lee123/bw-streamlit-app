"""推播密碼／研報密碼的檢查與防猜：所有訪客共用一個失敗計數。

15 分鐘內累計錯 5 次 → 這個密碼鎖 15 分鐘：期間新的輸入一律判錯（連正確密碼也不接受）。
已經輸入正確的工作階段不受影響（例如開盤中正在跑的盤中監控推播），避免別人故意輸錯來中斷擁有者。
同一個訪客重複顯示同一組輸入只算一次（Streamlit 每次重新執行都會再檢查）。
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import deque

import streamlit as st

MAX_FAILS = 5
WINDOW = 15 * 60


@st.cache_resource
def _store() -> dict:
  return {"lock": threading.Lock(), "fails": {}}


def _recent(name: str) -> deque:
  q = _store()["fails"].setdefault(name, deque())
  now = time.time()
  while q and now - q[0] > WINDOW:
    q.popleft()
  return q


def locked_minutes(name: str) -> int:
  """還要鎖幾分鐘；0 表示沒鎖"""
  s = _store()
  with s["lock"]:
    q = _recent(name)
    if len(q) < MAX_FAILS:
      return 0
    return max(1, int((q[0] + WINDOW - time.time()) // 60) + 1)


def check(name: str, secret: str, typed: str) -> bool:
  if not secret or not typed:
    return False
  digest = hashlib.sha256(f"{name}\0{secret}\0{typed}".encode()).hexdigest()   # 換密碼後舊的判定失效
  cache = st.session_state.setdefault("_pin_guard", {})
  if cache.get(name, (None,))[0] == digest:            # 同一組輸入已經判過
    return cache[name][1]
  if locked_minutes(name):
    return False
  ok = hmac.compare_digest(secret.encode(), typed.encode())
  if not ok:
    s = _store()
    with s["lock"]:
      _recent(name).append(time.time())
  cache[name] = (digest, ok)
  return ok
