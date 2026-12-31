"""第 35 艙全市場掃描的股票清單備援測試，不連網。執行：python -m pytest tests/test_gap_universe.py"""
import json
import os
import sys

import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gap_cabin as gc  # noqa: E402

TWSE_JSON = json.dumps([{"Code": "2330", "Name": "台積電", "ClosingPrice": "2170.00", "TradeValue": "300000000"},
                        {"Code": "0050", "Name": "ETF", "ClosingPrice": "1", "TradeValue": "1"}])
TWSE_CSV = '日期,證券代號,證券名稱,成交金額,收盤價\n"1151230","2330","台積電","300000000","2,170.00"\n'
TPEX_JSON = json.dumps([{"SecuritiesCompanyCode": "5475", "CompanyName": "德宏", "Close": "136.00",
                         "TransactionAmount": "350000000"}])


class Reply:
    def __init__(self, text):
        self.content = text.encode("utf-8")

    def raise_for_status(self):
        pass


@pytest.fixture
def net(monkeypatch):
    (twse, _), (www, _) = gc.LIST_SOURCES["上市"]
    (light, _), (full, _) = gc.LIST_SOURCES["上櫃"]
    names = {twse: "twse", www: "www", light: "light", full: "full"}
    body = {"twse": TWSE_JSON, "www": TWSE_CSV, "light": TPEX_JSON, "full": TPEX_JSON}
    state = {"down": set(), "body": body, "calls": []}

    def get(url, **kwargs):
        name = names[url]
        state["calls"].append(name)
        if name in state["down"]:
            raise requests.exceptions.ReadTimeout("The read operation timed out")
        return Reply(body[name])

    monkeypatch.setattr(gc.requests, "get", get)
    monkeypatch.setattr(gc.clock, "sleep", lambda s: None)
    gc._market_rows.clear()
    yield state
    gc._market_rows.clear()


def test_normal(net):
    df, warnings = gc._stock_universe(True)
    assert list(df["yahoo"]) == ["2330.TW", "5475.TWO"] and list(df["成交值億"]) == [3.0, 3.5]
    assert warnings == [] and net["calls"] == ["twse", "light"]


def test_timeout_uses_backup(net):
    net["down"] = {"twse", "light"}
    df, warnings = gc._stock_universe(True)
    assert list(df["清單收盤"]) == [2170.0, 136.0] and warnings == []


def test_bad_content_uses_backup(net):
    net["body"]["twse"], net["body"]["light"] = "<html>維護中</html>", "[]"
    assert len(gc._stock_universe(True)[0]) == 2


def test_one_market_down_still_scans(net):
    net["down"] = {"light", "full"}
    df, warnings = gc._stock_universe(True)
    assert list(df["代號"]) == ["2330"] and "不含上櫃" in warnings[0]
    net["down"] = set()                                  # 失敗不會被快取，恢復後立刻正常
    assert len(gc._stock_universe(True)[0]) == 2


def test_all_down_raises_readable(net):
    net["down"] = {"twse", "www", "light", "full"}
    with pytest.raises(RuntimeError, match="請稍後再試"):
        gc._stock_universe(True)


def test_without_otc(net):
    assert list(gc._stock_universe(False)[0]["市場"]) == ["上市"] and net["calls"] == ["twse"]
