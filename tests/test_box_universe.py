"""第 28 艙股票清單備援測試，不連網。執行：python -m pytest tests/test_box_universe.py"""
import os
import sys

import pytest
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "箱型整理"))
import box_common as bc  # noqa: E402

ISIN = {2: "1101　台泥", 4: "1240　茂生農經"}


class Reply:
    def __init__(self, data=None, text="", status=200):
        self.data, self.content, self.status = data, text.encode("cp950"), status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"{self.status} Server Error")

    def json(self):
        return self.data


@pytest.fixture
def net(monkeypatch):
    """down：故障的來源（twse、tpex、isin2、isin4）；calls：各來源被呼叫幾次"""
    state = {"down": set(), "calls": [], "once": set()}

    def get(url, timeout):
        mode = 2 if url.endswith("=2") else 4
        key = "twse" if url == bc.TWSE_URL else "tpex" if url == bc.TPEX_URL else f"isin{mode}"
        state["calls"].append(key)
        if key in state["down"] or key in state["once"]:
            state["once"].discard(key)
            return Reply(status=525)
        if key == "twse":
            return Reply([{"Code": "1101", "Name": "台泥"}, {"Code": "0050", "Name": "元大台灣50"}, {"Code": "030001", "Name": "權證"}])
        if key == "tpex":
            return Reply([{"SecuritiesCompanyCode": "1240", "CompanyName": "茂生農經"}])
        return Reply(text=f"<tr><td bgcolor=#FAFAD2>{ISIN[mode]}</td><td>TW0001</td></tr>")

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(bc.time, "sleep", lambda s: None)
    for f in (bc.fetch_universe, bc._openapi_rows, bc._isin_rows):
        f.clear()
    return state


def test_normal(net):
    df = bc.fetch_universe()
    assert list(df["yahoo"]) == ["1101.TW", "0050.TW", "1240.TWO"] and df.attrs["notes"] == []


def test_temporary_error_is_retried(net):
    net["once"] = {"tpex"}
    assert bc.fetch_universe().attrs["notes"] == [] and "isin4" not in net["calls"]


def test_tpex_525_uses_isin(net):
    net["down"] = {"tpex"}
    df = bc.fetch_universe()
    assert "1240.TWO" in set(df["yahoo"]) and df.set_index("代號").loc["1240", "名稱"] == "茂生農經"
    assert "ISIN" in df.attrs["notes"][0]
    assert bc.fetch_universe().attrs["notes"]  # 從快取取回時說明還在


def test_one_market_missing_still_scans(net):
    net["down"] = {"tpex", "isin4"}
    df = bc.fetch_universe()
    assert set(df["市場"]) == {"上市"} and "不含上櫃" in df.attrs["notes"][0]


def test_all_down_raises(net):
    net["down"] = {"twse", "tpex", "isin2", "isin4"}
    with pytest.raises(RuntimeError, match="525"):
        bc.fetch_universe()
