"""第 36 艙計算核心測試，不連網。執行：python -m pytest tests/test_valuation.py"""
import datetime as dt
import io
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tw_valuation import data, etf, trades, valuation as v


def q(dates, ni=10.0):
    return pd.DataFrame({c: ni for c in v.FLOWS + list(v.BS)}, index=pd.to_datetime(dates))


def test_ttm_needs_four_consecutive_quarters():
    ok = q(["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"])
    assert v.rolling_ttm(ok)["net_income"].iloc[-1] == 40
    gap = q(["2025-06-30", "2025-12-31", "2026-03-31", "2026-06-30"])
    assert v.rolling_ttm(gap).empty


ROW = pd.Series(dict(revenue=1000, cogs=600, op_income=200, pretax=200, tax=40, net_income=160, interest=10, da=50,
                     ocf=210, capex=-90, fcf=120, dividends=-60, debt=300, cash=100, equity=800, minority=0,
                     invested=1000, inventory=60), dtype=float)


def test_ratios_by_hand():
    m = v.ratios(ROW, 2400.0)
    assert m["本益比"] == 15 and m["股價淨值比"] == 3
    assert m["EV/EBITDA"] == pytest.approx(2600 / 250)
    assert m["自由現金流收益率"] == .05 and m["ROIC"] == pytest.approx(.16)
    assert m["淨負債/EBITDA"] == pytest.approx(.8) and m["股利現金覆蓋"] == 2


def test_uncertain_not_invented():
    r = ROW.copy(); r["net_income"] = -5; r["cash"] = float("nan")
    m = v.ratios(r, 2400.0)
    assert m["本益比"] is None and m["EV/EBITDA"] is None and m["淨負債/EBITDA"] is None
    assert v.show("本益比", None) == "不確定"
    assert v.ratios(ROW, None)["本益比"] is None
    assert v.ratios(ROW, 2400.0, is_fin=True)["EV/EBITDA"] is None


def test_cagr_rejects_losses():
    assert v.cagr(100, 133.1, 3) == pytest.approx(.1)
    assert v.cagr(-5, 100, 3) is None


def test_history_has_no_lookahead():
    a = pd.DataFrame([ROW, ROW * 2], index=pd.to_datetime(["2024-12-31", "2025-12-31"]))
    price = pd.Series(10.0, index=pd.date_range("2025-01-01", "2026-12-01", freq="MS"))
    raw = {"price": price, "fx": None, "per": pd.DataFrame()}
    res = {"info": {"marketCap": 2400, "currentPrice": 10.0}, "mcap": 2400, "annual": a, "ttm": a.iloc[:0], "is_fin": False}
    pe = v.history(raw, res)["本益比"][0]
    assert pe.index[0] == pd.Timestamp("2025-03-01")
    assert pe["2026-02-01"] == 15 and pe["2026-03-01"] == 7.5  # 新年報 3/31 才生效


def log(**kw):
    base = {"日期": "2026-12-01", "代號": "2330", "進場時間": "9:05", "進場價": 100, "出場價": 98, "股數": 1000,
            "手續費": 0, "交易稅": 0}
    return {**base, **kw}


def test_short_pnl_and_costs():
    d, _ = trades.prepare(pd.DataFrame([log(手續費=None, 交易稅=None)]))
    assert d["淨損益"][0] == pytest.approx(2000 - 198000 * .001425 - 100000 * .0015)


def test_summary():
    rows = [log(日期=f"2026-12-{i + 1:02d}", 出場價=p) for i, p in enumerate([97, 101, 102, 101, 98, 100])]
    s = trades.summary(trades.prepare(pd.DataFrame(rows))[0])
    assert s["勝率"] == pytest.approx(2 / 6) and s["平均獲利"] == 2500
    assert s["平均虧損"] == pytest.approx(-4000 / 3) and s["盈虧比"] == pytest.approx(1.875)
    assert s["最大連續虧損"] == 3
    assert s["停損執行率"] is None and s["逆勢空單占比"] is None


def test_stop_discipline():
    rows = [log(出場價=102, 預設停損價=102), log(出場價=104, 預設停損價=102),
            log(出場價=99, 預設停損價=102, 持有期間最高價=101), log(出場價=99, 預設停損價=102, 持有期間最高價=103),
            log(出場價=99, 預設停損價=95), log(出場價=102, 預設停損價=102, 出場日期="2026-12-03")]
    d, warn = trades.prepare(pd.DataFrame(rows))
    s = trades.summary(d)
    assert s["觸及停損筆數"] == 4 and s["留倉筆數"] == 1
    assert s["停損執行率"] == .5  # 準時停損＋碰到後才回落；慢半拍與留倉不算
    assert any("停損價" in w for w in warn)


def test_contrarian_manual_beats_auto():
    rows = [log(進場時均價=99, 族群漲跌幅=1), log(進場時均價=99, 族群漲跌幅=1, 逆勢="否"), log(逆勢="是"), log()]
    d, _ = trades.prepare(pd.DataFrame(rows))
    assert sorted(map(str, d["逆勢單"])) == ["False", "None", "True", "True"]
    assert trades.summary(d)["逆勢空單占比"] == pytest.approx(2 / 3)


def test_parsing():
    for x in ("2026-12-28", "2026/12/28", "20261228", "115/12/28", "1151228", 1151228, dt.datetime(2026, 12, 28)):
        assert trades._date(x) == pd.Timestamp("2026-12-28"), x
    assert trades._minutes(dt.time(9, 5)) == 545 and trades._slot(570) == trades.SLOTS[1]
    raw = pd.DataFrame([log()]).rename(columns={"日期": "交易日期", "進場價": "放空價"})
    raw["股數"] = "1,000"
    blob = raw.to_csv(index=False).encode("cp950")
    assert trades.prepare(trades.read_file("a.csv", blob))[0]["淨損益"][0] == 2000


def test_bad_logs():
    with pytest.raises(trades.LogError):
        trades.prepare(pd.DataFrame({"日期": ["2026-12-01"]}))
    with pytest.raises(trades.LogError):
        trades.prepare(pd.DataFrame([log(方向="多")]))
    d, w = trades.prepare(pd.DataFrame([log(), log(進場價="x")]))
    assert len(d) == 1 and "略過" in w[0]


def test_similar_losses():
    rows = [log(出場價=103, 進場理由="漲多乖離過大猜高點", 族群="AI"), log(出場價=103, 進場理由="跌破均價線", 族群="航運"),
            log(出場價=97, 進場理由="漲多乖離過大猜高點", 族群="AI"), log(出場價=103, 日期="2026-08-01", 進場理由="漲多乖離過大猜高點")]
    d, _ = trades.prepare(pd.DataFrame(rows))
    s = trades.similar_losses(d, "乖離過大，猜高點", "AI", trades.SLOTS[0], False, "2026-12-10")
    assert len(s) == 2 and s["族群"].iloc[0] == "AI" and s["相似度"].iloc[0] > .6 > s["相似度"].iloc[1]


@pytest.mark.parametrize("name,index,kind,want", [
    ("元大台灣50", "臺灣50指數", "國內成分證券指數股票型基金", "市值型"),
    ("元大高股息", "臺灣高股息指數", "國內成分證券指數股票型基金", "高股息型"),
    ("野村全球航運龍頭", "全球航運龍頭指數", "國外成分證券指數股票型基金", "主題型"),
    ("元大台灣50正2", "臺灣50指數", "槓桿/反向指數股票型基金", "槓桿反向型"),
    ("主動國泰動能高息", "不適用", "國內成分證券主動式交易所交易基金(股票)", "主動式"),
    ("凱基美國非投等債", "彭博非投資等級債券指數", "國外成分證券指數股票型基金", "債券型")])
def test_etf(name, index, kind, want):
    assert etf.classify({"名稱": name, "全名": "配息來源可能為收益平準金", "追蹤指數": index, "官方類型": kind}) == want


def test_symbols():
    assert data.candidates(" 6488 ") == ["6488.TW", "6488.TWO"] and data.candidates("googl") == ["GOOGL"]


def test_upload_limits(monkeypatch):
    ok = pd.DataFrame([log()])
    buf = io.BytesIO(); ok.to_excel(buf, index=False)
    assert trades.prepare(trades.read_file("a.csv", buf.getvalue()))[0]["淨損益"][0] == 2000  # 看內容不看副檔名
    bad = [b"x" * (trades.MAX_MB * 1024 * 1024 + 1), b"PK\x03\x04junk", b"", "日期\n".encode(),
           ("日期\n" + "字" * 600).encode(), (",".join("abc" * 40) + "\n1").encode(), "日期,日期\n1,2".encode(),
           b"a\n" + b"1\n" * (trades.MAX_ROWS + 5)]
    for blob in bad:
        with pytest.raises(trades.LogError):
            trades.read_file("a.csv", blob)
    monkeypatch.setattr(trades, "MAX_UNZIPPED_MB", 0)
    with pytest.raises(trades.LogError):
        trades.read_file("a.xlsx", buf.getvalue())


def test_blank_rows_count_toward_limit():
    from openpyxl import Workbook
    wb = Workbook()
    wb.active["A1"], wb.active["A1048576"] = "日期", 1
    buf = io.BytesIO(); wb.save(buf)
    assert len(buf.getvalue()) < 10_000
    for blob in (buf.getvalue(), b"a\n" + b"\n" * 1_000_000 + b"1\n"):
        with pytest.raises(trades.LogError, match="空白列"):
            trades.read_file("a", blob)
