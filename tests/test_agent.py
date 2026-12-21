"""第 34 艙多艙會診 Agent 測試：不連 Claude、不用金鑰、不讀個人資料。執行：python tests/test_agent.py"""
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import anthropic  # noqa: E402
import httpx  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import agent_cabin as ac  # noqa: E402
import ai_brief  # noqa: E402

TABLE = {"2330": {"name": "台積電", "market": "上市", "group": "半導體業"}, "2408": {"name": "南亞科", "market": "上市", "group": "半導體業"},
         "1303": {"name": "南亞", "market": "上市", "group": "塑膠工業"}}
DAY = pd.Timestamp("2026-12-21")


def tools(private=False, now="2026-12-21 18:00", latest=DAY):
  t = ac.CabinTools({"fetch": None, "universe": lambda: TABLE, "names": {}, "groups": {"半導體": ["2330"], "全部": ["2330"] * 99}},
                    private, pd.Timestamp(now))
  t._latest = lambda: latest
  return t


def call(name, **a):
  return NS(type="tool_use", id="t_" + name, name=name, input=a)


def text(s):
  return NS(type="text", text=s)


def reply(*blocks, stop=None):
  return NS(content=list(blocks), stop_reason=stop or ("tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"),
            usage=NS(input_tokens=1000, output_tokens=100, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class Fake:
  def __init__(self, *script):
    self.script, self.sent = list(script), []
    self.beta = NS(messages=NS(stream=self.stream))

  def stream(self, **kw):
    self.sent.append({**kw, "messages": list(kw["messages"])})
    item = self.script.pop(0)
    if isinstance(item, Exception):
      raise item
    cm = mock.MagicMock()
    cm.__enter__.return_value.get_final_message.return_value = item
    return cm


class Tools(unittest.TestCase):
  def test_schema_matches_methods(self):
    for t in ac.TOOLS:
      self.assertTrue(callable(getattr(ac.CabinTools, t["name"])), t["name"])
      self.assertIn(t["name"], ac.LABELS)
      self.assertEqual(set(t["input_schema"]["required"]), set(t["input_schema"]["properties"]))
      for p in t["input_schema"]["properties"].values():     # API 不接受 enum 搭配多重型別（400）
        self.assertFalse("enum" in p and isinstance(p["type"], list), t["name"])

  def test_find_stock(self):
    out = json.loads(tools().run("find_stock", {"query": "南亞"})[0])
    self.assertEqual([x["代號"] for x in out], ["1303", "2408"])       # 完全相同的名稱排前面
    self.assertTrue(tools().run("find_stock", {"query": "蘋果"})[1])

  def test_data_age_is_judged_by_code(self):
    self.assertIn("盤中", tools(now="2026-12-21 11:00")._status(DAY))
    self.assertIn("落後", tools()._status("2026-12-18"))
    self.assertEqual(tools()._status(DAY), "2026-12-21 收盤")
    self.assertIn("無法", tools(latest=None)._status(DAY))

  def test_private_tools_are_locked(self):
    with mock.patch.object(ac.ts, "load_holdings") as a, mock.patch.object(ac.ts, "load_log") as b:
      for name in ("my_holdings", "signal_track_record"):
        out, bad = tools().run(name, {})
        self.assertTrue(bad and "沒有開放" in out)
      a.assert_not_called()
      b.assert_not_called()

  def test_bad_input_and_internal_errors(self):
    t = tools()
    for name, a in [("stock_checkup", {"code": "9999"}), ("compare_stocks", {"codes": ["2330"]}), ("scan_group", {"group": ""}),
                    ("scan_group", {"group": "全部"}), ("exit_check", {"code": "2330", "cost": -5}), ("run", {}), ("place_order", {})]:
      self.assertTrue(t.run(name, a)[1], name)
    with mock.patch.object(t, "_checkup", side_effect=RuntimeError("C:/secret/path")):
      out, bad = t.run("stock_checkup", {"code": "2330"})
    self.assertTrue(bad)
    self.assertNotIn("secret", out)

  def test_clean_and_samples(self):
    out = json.dumps(ac._clean({"a": np.nan, "b": np.int64(3), "c": pd.DataFrame([{"x": np.float64(1.23456), "y": np.bool_(True)}])}))
    self.assertEqual(json.loads(out), {"a": None, "b": 3, "c": [{"x": 1.23, "y": True}]})
    self.assertIn("不足", ac.sample_verdict(9))
    self.assertIn("偏少", ac.sample_verdict(10))
    self.assertNotIn("偏少", ac.sample_verdict(30))


class Loop(unittest.TestCase):
  def test_append_only_and_evidence(self):
    c = Fake(reply(call("find_stock", query="台積電"), call("stock_checkup", code="9999")), reply(text("好")))
    old = [{"role": "user", "content": "舊"}, {"role": "assistant", "content": "答"}]
    r = ac.run_turn(old, "問", tools(), c, "claude-opus-5-5")
    self.assertEqual(len(old), 2)
    self.assertEqual(c.sent[1]["messages"][:3], c.sent[0]["messages"])
    self.assertEqual([x.get("is_error", False) for x in c.sent[1]["messages"][-1]["content"]], [False, True])
    self.assertIn("2330", r["evidence"][0])
    self.assertAlmostEqual(r["cost"], (2000 * 4 + 200 * 20) / 1e6)

  def test_failures(self):
    for item in (reply(stop="refusal"), reply(stop="max_tokens"), anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))):
      with self.assertRaises(Exception) as e:
        ac.run_turn([], "問", tools(), Fake(item), "m")
      self.assertNotIn("未預期", ai_brief.error_text(e.exception))
    r = ac.run_turn([], "問", tools(), Fake(*[reply(call("find_stock", query="南亞"))] * ac.MAX_ROUNDS), "m")
    self.assertEqual(r["messages"][-1]["role"], "assistant")


def _brief_page():
  import streamlit as st
  import summary_cabin
  st.session_state["out"] = summary_cabin.render_ai_section("報告", [("一", ["加權指數 100"])])


class Brief(unittest.TestCase):
  """第 26 艙 AI 研判：公開網站上，沒有密碼就不能用擁有者的金鑰。"""

  def page(self, local, pin):
    calls = []

    def generate(md, model, key):
      calls.append(key)
      return {"text": "加權指數 100", "model": model, "in_tok": 1, "out_tok": 1}
    for target, attr, value in [(ai_brief, "api_key", lambda: "sk-ant-owner"), (ac.ts, "files_enabled", lambda: local),
                                (ai_brief, "_secret", lambda name: pin), (ai_brief, "generate", generate)]:
      p = mock.patch.object(target, attr, value)
      p.start()
      self.addCleanup(p.stop)
    at = AppTest.from_function(_brief_page).run()
    self.assertFalse(at.exception, at.exception)
    return at, calls

  def test_public_without_pin_is_locked(self):
    at, calls = self.page(False, "")
    self.assertFalse(at.button)
    at, calls = self.page(False, "2468")
    at.text_input(key="sm_ai_pin").set_value("0000").run()
    self.assertFalse(at.button)
    at.text_input(key="sm_ai_pin").set_value("2468").run()
    at.button(key="sm_ai_run").click().run()
    self.assertEqual(calls, ["sk-ant-owner"])

  def test_visitor_key_and_local_use(self):
    at, calls = self.page(False, "")
    at.text_input(key="sm_ai_key").set_value("sk-ant-visitor").run()
    at.button(key="sm_ai_run").click().run()
    self.assertEqual(calls, ["sk-ant-visitor"])
    at, calls = self.page(True, "")
    self.assertFalse(at.text_input)                    # 本機自用不必輸入
    at.button(key="sm_ai_run").click().run()
    self.assertEqual(calls, ["sk-ant-owner"])


class Page(unittest.TestCase):
  """真的載入 app.py，但不連 Claude。"""

  def open(self, owner, local, pin=""):
    from daily_report import YAHOO_MODE
    for target, attr, value in [(ai_brief, "api_key", lambda: owner), (ac.ts, "files_enabled", lambda: local),
                                (ai_brief, "_secret", lambda name: pin if name == "AGENT_PIN" else "")]:
      p = mock.patch.object(target, attr, value)
      p.start()
      self.addCleanup(p.stop)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.query_params["cabin"] = "agent"
    at.session_state["sb_data_mode_radio"] = YAHOO_MODE
    at.run()
    self.assertFalse(at.exception, at.exception)
    return at

  def test_public_site_never_uses_owner_key_without_pin(self):
    at = self.open("sk-ant-owner", False)
    self.assertTrue(at.chat_input(key="ag_input").disabled)
    self.assertFalse([x for x in at.text_input if x.key == "ag_pin"])
    with mock.patch.object(ai_brief, "_secret", lambda name: "1234" if name == "AGENT_PIN" else ""):
      at.run()
      at.text_input(key="ag_pin").set_value("9999").run()
      self.assertTrue(at.chat_input(key="ag_input").disabled)
      at.text_input(key="ag_pin").set_value("1234").run()
      self.assertFalse(at.chat_input(key="ag_input").disabled)

  def test_chat_flags_invented_numbers(self):
    at = self.open("sk-ant-owner", True)
    fake = Fake(reply(call("find_stock", query="台積電")), reply(text("代號 2330，目標價 8888 元")), reply(text("代號 2330")))
    with mock.patch.object(anthropic, "Anthropic", return_value=fake):
      at.chat_input(key="ag_input").set_value("問一").run()
      self.assertFalse(at.exception, at.exception)
      self.assertTrue(any("8888" in w.value for w in at.warning))
      at.chat_input(key="ag_input").set_value("問二").run()
    log = at.session_state["ag"]["log"]
    self.assertEqual([m.get("bad") for m in log], [None, ["8888"], None, []])
    self.assertEqual(len(fake.sent[2]["messages"]), 5)                     # 第二題帶著前面的對話


if __name__ == "__main__":
  unittest.main()
