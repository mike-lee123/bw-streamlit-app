"""儀表板共用：資料載入（快取）與 K 線圖。"""
import altair as alt
import pandas as pd
import streamlit as st

from . import datasource as ds
from . import etf_screen
from . import realtime
from . import stock_screen
from . import technical
from .config import CFG

UP, DOWN = "#F87171", "#34D399"  # 台股紅漲綠跌


@st.cache_data(ttl="6h", show_spinner="讀取 ETF 總表 …")
def load_etf():
    return etf_screen.universe()


@st.cache_data(ttl="24h", show_spinner=False, max_entries=500)
def etf_detail(code, price):
    return etf_screen.enrich_one(code, price)


def source_settings():
    """側欄選的資料來源。"""
    s = st.session_state
    return {
        "price_source": "yahoo" if s.get("price_src") == "Yahoo 財經" else "finmind",
        "yahoo_adjust": bool(s.get("yahoo_adjust", True)),
        "live": {"Yahoo 財經": "yahoo", "永豐 Shioaji": "shioaji"}.get(s.get("live_src"), None),
    }


@st.cache_data(ttl="30m", show_spinner=False, max_entries=200)
def load_prices(code, source="finmind", adjust=True):
    return ds.price_history(code, CFG["price_years"], source=source, adjust=adjust)


@st.cache_resource(show_spinner="登入永豐 Shioaji …", max_entries=2)
def sj_api(api_key, secret_key, simulation):
    if not api_key or not secret_key:
        raise ValueError("請先填 API Key 與 Secret Key")
    return realtime.shioaji_login(api_key, secret_key, simulation)


@st.cache_data(ttl=30, show_spinner="更新即時報價 …", max_entries=20)
def live_quotes(codes, source, nonce=0):
    """codes 用 tuple；30 秒內重複呼叫直接回快取。nonce 用來強制更新。"""
    if source == "yahoo":
        return realtime.yahoo_today(list(codes))
    if source == "shioaji":
        s = st.session_state
        api = sj_api(s.get("sj_api_key"), s.get("sj_secret_key"), s.get("sj_simulation", False))
        return realtime.shioaji_today(api, list(codes))
    return pd.DataFrame(columns=realtime.COLS)


@st.cache_data(ttl=30, show_spinner=False)
def live_etf_nav(nonce=0):
    """證交所 ETF 即時預估淨值（各投信每 15 秒左右更新）。"""
    return ds.etf_snapshot(max_age_h=30 / 3600)[["nav", "premium", "date"]]


def run_stocks(params, inflow, log):
    """用側欄條件暫時覆寫 CFG 後執行篩選。資料都有磁碟快取，同一天重跑很快。"""
    old = dict(CFG)
    CFG.update(params)
    ds.LOG_HOOK = log
    try:
        return stock_screen.run(inflow)
    finally:
        CFG.clear()
        CFG.update(old)
        ds.LOG_HOOK = None


def deep_check(rows, params, log):
    """對「差一項」的個股補做完整檢查（ROE、現金流、大戶變化、週月線），並重新計算潛力分數。"""
    from . import potential
    from . import principles as pr
    old = dict(CFG)
    CFG.update(params)
    try:
        out = []
        for i, (code, r) in enumerate(rows.iterrows(), 1):
            log(f"{i}/{len(rows)} {code} {r.get('名稱', '')}")
            d = stock_screen.detail_one(code, r, always_technical=True)
            fails = [f for f in str(r.get("未過條件", "")).split("、") if f]
            for f, flag in (("ROE", "f_ROE"), ("現金流", "f_現金流"), ("大戶", "f_大戶")):
                if flag in d and not bool(d[flag]) and f not in fails:
                    fails.append(f)
                if flag in d and bool(d[flag]) and f in fails:
                    fails.remove(f)
            d["未過條件"] = "、".join(fails)
            if "週線向上" in d:
                d["分類"], d["簡要理由"] = stock_screen.classify_row(d)
            d["長期趨勢"] = pr.stock_trend(code, d.get("產業"))
            out.append(d)
        df = potential.score(pd.DataFrame(out))
        def flag(col):
            return df[col].map(lambda x: x is True or (isinstance(x, (bool,)) and x) or str(x) == "True") \
                if col in df else pd.Series(False, index=df.index)
        up = flag("週線向上") & flag("月線向上")
        df["結論"] = [
            "值得追蹤：時機未到，但週月線已向上" if u and q == "時機未到" else
            "時機未到，等週月線翻多" if q == "時機未到" else
            "體質有疑慮，先排除"
            for u, q in zip(up, df["問題性質"])]
        return df
    finally:
        CFG.clear()
        CFG.update(old)


def _bars(px, rule):
    if rule == "D":
        return px.set_index("date")[["open", "high", "low", "close", "volume"]]
    return technical._ohlcv(px, rule)


TIMEFRAMES = {
    "日線": {"rule": "D", "mas": (20, 60), "show": 250, "box": ("box_days", 20)},
    "週線": {"rule": "W-FRI", "mas": (10, 30), "show": 156, "box": ("box_weeks", None)},
    "月線": {"rule": "ME", "mas": (6, 12), "show": 72, "box": None},
}


def candle_chart(px, timeframe):
    tf = TIMEFRAMES[timeframe]
    bars = _bars(px, tf["rule"])
    full = bars.copy()
    for n in tf["mas"]:
        full[f"MA{n}"] = full["close"].rolling(n).mean()
    d = full.tail(tf["show"]).reset_index().rename(columns={"index": "date"})
    d["張"] = d["volume"] / 1000
    d["漲跌"] = (d["close"] >= d["open"]).map({True: "漲", False: "跌"})

    x = alt.X("date:T", title=None, axis=alt.Axis(format="%Y-%m"))
    color = alt.Color("漲跌:N", scale=alt.Scale(domain=["漲", "跌"], range=[UP, DOWN]), legend=None)
    tip = [alt.Tooltip("date:T", title="日期"), alt.Tooltip("open:Q", title="開"), alt.Tooltip("high:Q", title="高"),
           alt.Tooltip("low:Q", title="低"), alt.Tooltip("close:Q", title="收"), alt.Tooltip("張:Q", format=",.0f")]
    base = alt.Chart(d).encode(x=x)
    wick = base.mark_rule().encode(y=alt.Y("low:Q", scale=alt.Scale(zero=False), title="價格"), y2="high:Q",
                                   color=color, tooltip=tip)
    body = base.mark_bar(size=4 if tf["rule"] == "D" else 7).encode(y="open:Q", y2="close:Q", color=color, tooltip=tip)
    ma_cols = [f"MA{n}" for n in tf["mas"]]
    ma = base.transform_fold(ma_cols, as_=["均線", "值"]).mark_line(strokeWidth=1.4).encode(
        y="值:Q", color=alt.Color("均線:N", scale=alt.Scale(domain=ma_cols, range=["#FBBF24", "#A78BFA"]),
                                 legend=alt.Legend(orient="top", title=None)))
    layers = [wick, body, ma]
    if tf["box"]:
        n = CFG[tf["box"][0]]
        b = technical._box(bars.reset_index(drop=True), n, tf["box"][1] or n)
        if b:
            lines = pd.DataFrame({"y": [b["hi"], b["lo"]], "線": [f"整理區上緣 {b['hi']:.1f}", f"下緣 {b['lo']:.1f}"]})
            layers.append(alt.Chart(lines).mark_rule(strokeDash=[5, 4], color="#94A3B8").encode(
                y="y:Q", tooltip=[alt.Tooltip("線:N", title="")]))
    price = alt.layer(*layers).resolve_scale(color="independent").properties(height=340)
    vol = base.mark_bar(opacity=0.6).encode(y=alt.Y("張:Q", title="成交量(張)"), color=color).properties(height=110)
    return price, vol
