"""第 36 艙介面測試，會連網。執行：python -m pytest tests/test_valuation_cabin.py"""
import os

import pytest
from streamlit.testing.v1 import AppTest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = f"import sys\nsys.path.insert(0, {ascii(ROOT)})\nfrom valuation_cabin import render_valuation_cabin\nrender_valuation_cabin()\n"


def open_cabin(page=0, symbol="2330"):
    at = AppTest.from_string(SRC, default_timeout=90)
    at.session_state["val_symbol"] = symbol
    at.run()
    return at.radio(key="val_page").set_value(at.radio(key="val_page").options[page]).run() if page else at


@pytest.mark.parametrize("symbol", ["2344", "2881", "GOOGL", "9999"])
def test_valuation(symbol):
    at = open_cabin(symbol=symbol)
    assert not at.exception and bool(at.error) == (symbol == "9999")


def test_etf():
    at = open_cabin(1, "9999")
    assert not at.exception and not [e for e in at.error if "OpenAPI" in e.value]


def test_trades_and_state_kept():
    at = open_cabin(2, "9999")
    at.text_area(key="val_reason").set_value("漲多乖離過大猜高點").run()
    assert not at.exception and any("相似度" in str(x.value) for x in [*at.error, *at.warning, *at.info])
    at.radio(key="val_page").set_value(at.radio(key="val_page").options[0]).run()
    assert at.text_input(key="val_symbol").value == "9999"


def test_whole_site_opens_cabin():
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=170)
    at.query_params["cabin"] = "valuation"
    at.run()
    assert not at.exception
    assert any("估值與空方復盤艙" in h.value for h in at.header)


def test_upload_survives_page_switch():
    at = open_cabin(2, "9999")
    if not hasattr(at, "file_uploader") or not at.get("file_uploader") or not hasattr(at.file_uploader[0], "upload"):
        pytest.skip("這版 Streamlit 的 AppTest 不支援上傳")
    csv = "日期,代號,進場時間,進場價,出場價,股數,手續費,交易稅\n2026-12-01,2330,9:05,100,98,1000,0,0\n"
    at.file_uploader(key="val_log_up").upload("log.csv", csv.encode("utf-8-sig"), "text/csv").run()
    pnl = lambda: next(m.value for m in at.metric if m.label == "淨損益")
    assert not at.exception and pnl() == "2,000"
    radio = lambda i: at.radio(key="val_page").set_value(at.radio(key="val_page").options[i]).run()
    radio(0); radio(2)
    assert pnl() == "2,000"
    at.button(key="val_log_clear").click().run()
    assert not at.exception and pnl() != "2,000"
