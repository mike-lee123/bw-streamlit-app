"""第 36 艙「⚖️ 估值與空方復盤艙」。

三頁：「個股估值」、「ETF 地圖」、「空方復盤」。計算都在 tw_valuation/，本檔只有介面。
原則：查不到就寫「不確定」；不給目標價，不給買賣建議。
session_state 與元件 key 一律加 val_ 前綴，避免和其他艙衝突。
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tw_valuation import data, etf, trades
from tw_valuation import valuation as v

SS = st.session_state
PAGES = ["⚖️ 個股估值", "🗺️ ETF 地圖", "📝 空方復盤"]
# 本站背景固定是深色（app.py 的 .stApp），圖表直接用深色配色
BLUE, INK, GRID, BAND = "#338ced", "#9c9c9c", "#333333", "rgba(51,140,237,.16)"

DEFAULT_PEERS = {
    "2330": "2303, GFS, INTC, 005930.KS", "TSM": "UMC, GFS, INTC", "2344": "2408, 2337, MU",
    "GOOGL": "META, MSFT, AMZN", "2881": "2882, 2891, 2886", "6488": "5483, 3532",
    "2454": "QCOM, AVGO, 3034", "2317": "2382, 3231, 4938", "2603": "2609, 2615", "2412": "3045, 4904",
}


# 本站背景固定深色，但訪客的 Streamlit 主題可能是淺色，元件文字會變成深字配深底。
# 提示框的底色也自己指定：新版 Streamlit 是不透明淺底，舊版是半透明。
# 只改這一艙（.st-key-val_root）裡的文字與按鈕，不影響其他艙。
_R = ".st-key-val_root"
CSS = f"""<style>
{_R} [data-testid="stWidgetLabel"] *, {_R} [role="radiogroup"] label *, {_R} [data-testid="stCheckbox"] label *,
{_R} [data-testid="stMetric"] *, {_R} [role="tab"][aria-selected="false"], {_R} [role="tab"][aria-selected="false"] *,
{_R} [data-testid="stSpinner"] *, {_R} [data-testid="stSlider"] * {{ color: #e2e8f0; }}
{_R} [data-testid="stAlertContainer"] {{ background-color: #14233b; border-left: 4px solid #338ced; }}
{_R} [data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) {{ background-color: #33290f; border-left-color: #d28e05; }}
{_R} [data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) {{ background-color: #3a1a1d; border-left-color: #eb6263; }}
{_R} [data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) {{ background-color: #10301a; border-left-color: #0aac23; }}
{_R} [data-testid="stAlertContainer"] [data-testid="stMarkdownContainer"] * {{ color: #f1f5f9; }}
{_R} [data-testid="stFileUploader"] button, {_R} [data-testid="stDownloadButton"] button, {_R} [data-testid="stButton"] button[kind="secondary"] {{
  background-color: #121826; border-color: #334155; }}
{_R} [data-testid="stFileUploader"] button, {_R} [data-testid="stFileUploader"] button *, {_R} [data-testid="stDownloadButton"] button *, {_R} [data-testid="stButton"] button[kind="secondary"] * {{ color: #f1f5f9; }}
{_R} [data-testid="stMetricValue"], {_R} [data-testid="stMetricValue"] * {{
  font-size: clamp(1.05rem, 1.7vw, 1.9rem); white-space: normal; overflow: visible; text-overflow: clip; }}
{_R} [data-testid="stMetricLabel"] * {{ white-space: normal; overflow: visible; text-overflow: clip; }}
{_R} [data-testid="stMetric"], {_R} [data-testid="stExpander"] details {{ border-color: #334155; }}
</style>"""


@st.cache_data(ttl=6 * 3600, max_entries=64, show_spinner=False)
def load_many(symbols: tuple) -> dict:
    return data.fetch_many(list(symbols))


@st.cache_data(ttl=6 * 3600, show_spinner="讀取證交所 ETF 清單…")
def load_etfs() -> pd.DataFrame:
    return etf.tidy(data.fetch_etfs())


def style(fig, height=320, yfmt=None):
    fig.update_layout(height=height, margin=dict(l=8, r=8, t=16, b=8), showlegend=False,
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=dict(color=INK),
                      hoverlabel=dict(font_size=13))
    fig.update_xaxes(showgrid=False, linecolor=GRID, tickfont=dict(color=INK), title_font=dict(color=INK))
    fig.update_yaxes(gridcolor=GRID, zerolinecolor=INK, tickformat=yfmt, tickfont=dict(color=INK), title_font=dict(color=INK))
    return fig


def money(x):
    return "不確定" if x is None or pd.isna(x) else f"{x:,.0f}"


def pct(x):
    return "不確定" if x is None or pd.isna(x) else f"{x:.1%}"


# ───────────────────────── 個股估值 ─────────────────────────
def _page_valuation():
    st.caption("把「貴不貴」拆成可驗證的問題。查不到就寫「不確定」；不提供目標價或買賣建議。")

    c1, c2, c3 = st.columns([1, 2, 1], vertical_alignment="bottom")
    symbol = c1.text_input("股票代號", key="val_symbol", help="台股輸入數字即可（自動判斷上市或上櫃）；美股輸入 GOOGL 等代號").strip().upper()
    peer_text = c2.text_input("同業（逗號分隔）", DEFAULT_PEERS.get(symbol, ""), key=f"val_peers_{symbol}",
                              placeholder="沒有預設同業，請自行填入", help="同業由你決定；預設值只是起點")
    c3.button("分析", key="val_go", type="primary", width="stretch")
    if not symbol:
        st.info("請輸入股票代號。")
        return
    peers_in = list(dict.fromkeys(p.strip().upper() for p in peer_text.replace("，", ",").split(",") if p.strip()))
    peers_in = [p for p in peers_in if p != symbol][:6]

    key = (symbol, *peers_in)
    with st.spinner("抓取財報與股價…"):
        raw = load_many(key)
    if any(isinstance(x, Exception) for x in raw.values()):
        load_many.clear(key)  # 失敗不留在快取，下次可以重試
    if isinstance(raw[symbol], Exception):
        st.error(str(raw[symbol]))
        return
    res = v.analyze(raw[symbol])
    if "error" in res:
        st.error(res["error"])
        return
    peers = []
    for p in peers_in:
        if isinstance(raw[p], Exception):
            st.warning(f"同業 {p} 略過：{raw[p]}")
            continue
        r = v.analyze(raw[p])
        if "error" in r:
            st.warning(f"同業 {p} 略過：{r['error']}")
        else:
            peers.append(r)

    info, m = res["info"], res["metrics"]
    st.header(f"{info.get('longName') or info.get('shortName') or res['symbol']}（{res['symbol']}）")
    st.caption(f"財報基期：{res['basis']}｜股價抓取日：{res['fetched']}｜股價 {info['currentPrice']:,.2f} {info['currency']}"
               f"｜來源：Yahoo Finance" + ("、FinMind" if len(raw[symbol]["per"]) else ""))
    for n in res["notes"]:
        st.warning(n)

    # 1 商業模式與周期
    st.subheader("1. 商業模式與所處周期")
    left, right = st.columns([3, 2])
    with left:
        opts = v.TYPES
        idx = opts.index(res["type"]) if res["type"] in opts else None
        kind = st.radio("股票類型（可自行更改）", opts, index=idx, horizontal=True,
                        key=f"val_kind_{res['symbol']}") or "不確定"
        st.markdown(f"規則判定為 **{res['type']}**。類型決定後面優先看哪些指標。")
        with st.expander("判定依據"):
            for t, p, why in res["evidence"]:
                st.markdown(f"- {t} +{p}：{why}")
            st.caption("門檻是本工具自訂的起點，不是業界標準。同分時優先視為周期股，避免本益比陷阱。")
        with st.expander("公司業務說明（Yahoo 原文）"):
            st.write(f"產業：{info.get('sector') or '不確定'}／{info.get('industry') or '不確定'}")
            st.write(info.get("longBusinessSummary") or "不確定")
    cyc = res["cycle"]
    with right, st.container(border=True):
        st.metric("獲利所處位置", cyc["label"])
        if cyc["now"] is not None and cyc.get("lo") is not None:
            st.markdown(f"營業利益率 **{cyc['now']:.1%}**，自身區間 {cyc['lo']:.1%}～{cyc['hi']:.1%}")
        if cyc["inv_now"]:
            st.markdown(f"存貨天數約 {cyc['inv_now']:.0f} 天，年報平均 "
                        + (f"{cyc['inv_avg']:.0f} 天" if cyc["inv_avg"] else "不確定"))
        if cyc["rev_vs_fy"] is not None:
            st.markdown(f"近四季營收較最近年報 {cyc['rev_vs_fy']:+.1%}")
        st.caption(f"只有 {cyc['years']} 個年度可比，未必涵蓋完整周期，也不預測轉折。")

    # 2 指標
    st.subheader("2. 估值與體質")
    keys = ["本益比", "PEG", "EV/EBITDA", "自由現金流收益率", "ROIC", "股價淨值比", "殖利率", "淨負債/EBITDA"]
    focus = v.FOCUS.get(kind, [])
    for row in (keys[:4], keys[4:]):
        for col, k in zip(st.columns(4), row):
            col.metric(("★ " if k in focus else "") + k, v.show(k, m[k]), border=True)
    st.caption(f"★ 為{kind}優先指標。淨負債為負值代表淨現金。" if focus else "淨負債為負值代表淨現金。")
    if res["is_fin"]:
        st.info("金融業的負債屬於營運原料，EV/EBITDA、自由現金流、ROIC 與淨負債不適用，因此列為不確定。")
    g = res["growth"]
    with st.expander("計算方式與成長率"):
        st.markdown(f"""
- **PEG** = 本益比 ÷ 淨利三年年複合成長率（{pct(g['淨利三年年複合成長率'])}，{g['期間'] or '期間不確定'}）。成長率為負或缺資料時不計算。
- Yahoo 另提供 PEG **{g['Yahoo PEG'] if g['Yahoo PEG'] is not None else '不確定'}**，用的是預估成長率，來源未在此揭露期間。
- **EBITDA** = 營業利益 + 折舊攤銷，不含業外損益。**EV** = 市值 + 總負債 + 少數股權 − 現金與短期投資。
- **ROIC** = 營業利益 ×（1 − 有效稅率）÷ 期末投入資本。稅率異常或缺漏時以 20% 代替。
- **自由現金流收益率** = 自由現金流 ÷ 市值。
""")

    # 3 自身歷史
    st.subheader("3. 對照自身歷史區間")
    hist = res["history"]
    if not hist:
        st.info("不確定：沒有足夠的歷史資料。")
    else:
        rows = []
        for k, (s, src) in hist.items():
            q = v.range_stats(s)
            rows.append({"指標": k, "期間": f"{q['起']:%Y-%m}～{q['迄']:%Y-%m}",
                         **{c: v.show(k, q[c]) for c in ("目前", "最低", "25%", "中位數", "75%", "最高")},
                         "百分位": q["百分位"] * 100, "來源": src})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
            "百分位": st.column_config.ProgressColumn(format="%.0f", min_value=0, max_value=100,
                                                   help="歷史上有多少比例的時間小於或等於目前數值")})
        pick = st.selectbox("歷史走勢", list(hist), key=f"val_hist_{res['symbol']}", index=next((i for i, k in enumerate(hist) if k in focus), 0))
        s, src = hist[pick]
        q, ispct = v.range_stats(s), v.FORMATS.get(pick) == "pct"
        f = ".1%" if ispct else ".1f"
        fig = go.Figure(go.Scatter(x=s.index, y=s, mode="lines", line=dict(color=BLUE, width=2),
                                   hovertemplate="%{x|%Y-%m-%d}<br>" + pick + " %{y:" + f + "}<extra></extra>"))
        fig.add_hrect(y0=q["25%"], y1=q["75%"], fillcolor=BAND, line_width=0, layer="below")
        fig.add_hline(y=q["中位數"], line=dict(color=INK, width=1, dash="dot"),
                      annotation_text=f"中位數 {format(q['中位數'], f)}", annotation_position="top left")
        fig.update_layout(hovermode="x")
        st.plotly_chart(style(fig, yfmt=".0%" if ispct else None))
        st.caption("淺色帶為 25%～75% 區間。自由現金流收益率與殖利率方向相反：數值越高，代表相對現金流或股利的價格越低。"
                   "虧損期間沒有本益比，不計入。推算值固定使用目前股數，曾大幅增資或減資的公司早期數值會有偏差。")

    # 4 同業
    st.subheader("4. 對照同業")
    if not peers:
        st.info("沒有可用的同業資料，請在上方填入同業代號。")
    else:
        cols = ["本益比", "PEG", "股價淨值比", "EV/EBITDA", "自由現金流收益率", "ROIC", "營業利益率", "淨負債/EBITDA"]
        table = [{"公司": r["info"].get("shortName") or r["symbol"], "代號": r["symbol"],
                  "財報截至": f"{r['basis_date']:%Y-%m-%d}", **{c: v.show(c, r["metrics"][c]) for c in cols}}
                 for r in [res, *peers]]
        table.append({"公司": "同業中位數", "代號": "", "財報截至": "",
                      **{c: v.show(c, v.peer_median(peers, c)) for c in cols}})
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
        st.caption("中位數不含本公司，至少兩家有數字才計算。各公司會計年度與基期可能不同，請看「財報截至」。")

    with st.expander("年度財務趨勢（年報）"):
        a = res["annual"].copy()
        a.index = a.index.strftime("%Y-%m-%d")
        t = (a[["revenue", "op_income", "net_income", "ocf", "capex", "fcf", "debt", "cash"]] / 1e8).round(1)
        t.columns = ["營收", "營業利益", "淨利", "營業現金流", "資本支出", "自由現金流", "總負債(有息)", "現金與短投"]
        st.dataframe(t.T, width="stretch")
        st.caption(f"單位：億 {info.get('financialCurrency') or ''}。空白代表來源沒有提供。")

    # 5 結論只有框架與風險
    st.subheader("5. 估值判斷框架與風險清單")
    fw, rk = v.framework(res, kind, peers), v.risks(res, kind)
    st.markdown(f"**這一類股票要回答的問題：{v.QUESTIONS.get(kind, '先確認類型，再決定指標。')}**")
    st.dataframe(fw, hide_index=True, width="stretch")
    a, b = st.columns(2)
    for col, tag, title in ((a, "數據", "由財報觸發的風險"), (b, "待查證", "本工具沒有資料，需自行查證")):
        with col, st.container(border=True):
            st.markdown(f"**{title}**")
            items = [t for s_, t in rk if s_ == tag]
            st.markdown("\n".join(f"- {t}" for t in items) or "目前沒有觸發。這不代表沒有風險。")
    md = [f"# {res['symbol']} 估值判斷框架", f"類型：{kind}｜{res['basis']}｜抓取日 {res['fetched']}", "",
          v.QUESTIONS.get(kind, ""), "", "| " + " | ".join(fw.columns) + " |", "|" + "---|" * len(fw.columns)]
    md += ["| " + " | ".join(r) + " |" for r in fw.astype(str).values] + ["", "## 風險清單"]
    md += [f"- [{s_}] {t}" for s_, t in rk] + ["", "本文件不含目標價與買賣建議。"]
    st.download_button("下載框架與風險清單", "\n".join(md), f"{res['symbol']}_估值框架_{res['fetched']}.md", key="val_dl_fw",
                       icon=":material/download:")


# ───────────────────────── ETF 地圖 ─────────────────────────
def _page_etf():
    try:
        df = load_etfs()
    except data.DataError as e:
        st.error(str(e))
        return
    st.caption(f"來源：證交所 OpenAPI｜清單日 {df.attrs.get('list_date') or '不確定'}｜收盤價日 "
               f"{df.attrs.get('price_date') or '不確定'}")
    a, b, c = st.columns(3)
    a.metric("上市 ETF", f"{len(df)} 檔", border=True)
    b.metric("估計規模合計", f"{df['估計規模(億)'].sum() / 1e4:.2f} 兆元", border=True)
    c.metric("受益人數", "不確定", border=True, help="這個來源沒有受益人數")
    st.info(f"規模以「發行單位數 × 收盤價」估算，與投信公布的淨資產會有落差；{int(df['估計規模(億)'].isna().sum())} 檔缺資料未計入。"
            "只含上市 ETF，多數債券 ETF 在上櫃市場，所以債券型明顯偏少。")

    g = df.groupby("分類")["估計規模(億)"].agg(["count", "sum"]).assign(count=df["分類"].value_counts())
    g = g.reindex([x for x in etf.CATS if x in g.index]).sort_values("sum")
    fig = go.Figure(go.Bar(x=g["sum"], y=g.index, orientation="h", marker=dict(color=BLUE, cornerradius=4), width=.55,
                           text=[f"{s:,.0f} 億（{int(n)} 檔）" for s, n in zip(g["sum"], g["count"])],
                           textposition="outside", cliponaxis=False,
                           hovertemplate="%{y}<br>%{x:,.0f} 億元<extra></extra>"))
    fig = style(fig, 330)
    fig.update_xaxes(range=[0, g["sum"].max() * 1.25], showticklabels=False)
    fig.update_yaxes(showgrid=False)
    st.plotly_chart(fig)

    x, y, z = st.columns(3)
    cat = x.multiselect("分類", etf.CATS, key="val_etf_cat")
    theme = y.multiselect("主題", ["半導體", "AI／機器人"], key="val_etf_theme",
                          help="半導體 ETF 集中在晶片供應鏈；AI ETF 可能還包含雲端、軟體與機器人")
    word = z.text_input("搜尋代號、名稱或指數", key="val_etf_word")
    show = df
    if cat:
        show = show[show["分類"].isin(cat)]
    if theme:
        show = show[show["主題"].isin(theme)]
    if word:
        hay = show["代號"] + show["名稱"] + show["追蹤指數"].fillna("")
        show = show[hay.str.contains(word, case=False, regex=False)]
    st.dataframe(show.sort_values("估計規模(億)", ascending=False).round({"估計規模(億)": 0})[
        ["代號", "名稱", "分類", "主題", "估計規模(億)", "收盤價", "追蹤指數", "含國外成分", "上市日期"]],
        hide_index=True, width="stretch",
        column_config={"估計規模(億)": st.column_config.NumberColumn(format="localized"),
                       "收盤價": st.column_config.NumberColumn(format="%.2f")})
    st.caption("分類由官方類型與名稱關鍵字推定，可能有誤。費用率、配息來源、收益平準金與前十大成分股不在這個來源，請查投信公告。")


# ───────────────────────── 空方復盤 ─────────────────────────
def _page_trades():
    st.caption("空方績效的問題常常不是看錯方向，而是紀律沒跟上。日志會送到執行本站的主機計算，只留在這次連線的記憶體，不寫入硬碟；上傳前請先刪掉帳號與個資。")
    with st.expander("費用與停損規則"):
        x, y, z = st.columns(3)
        disc = x.number_input("手續費折數（1 = 不打折）", .1, 1.0, 1.0, .05, key="val_disc")
        tax = y.number_input("賣出交易稅率 (%)", 0.0, 1.0, .15, .05, format="%.2f",
                              help="現股當沖優惠稅率 0.15%，一般賣出 0.3%。請依實際適用稅率調整") / 100
        tol = z.number_input("停損容許滑價 (%)", 0.0, 3.0, .3, .1, help="出場價超過停損價這個幅度內，仍算有執行") / 100
        st.caption("手續費折數與稅率只用在日志沒填手續費或交易稅的列。")

    up = st.file_uploader("上傳交易日志（CSV 或 Excel）", type=["csv", "xlsx"], key="val_log_up",
                          help=f"上限 {trades.MAX_MB} MB、{trades.MAX_ROWS:,} 列")
    st.download_button("下載空白範本", trades.template_csv(), "交易日志範本.csv", key="val_tpl", icon=":material/download:")
    with st.expander("欄位說明"):
        st.markdown("""
- **必填：** 日期、代號、進場時間、進場價、出場價、股數（一張填 1000）
- **算停損執行率：** 預設停損價。建議再填持有期間最高價，否則「盤中碰到停損卻沒走、後來回落」的交易抓不到
- **算逆勢占比：** 填「逆勢」（是／否），或填進場時均價與族群漲跌幅，由程式判定：進場價高於均價且族群上漲，就是逆勢
- **找相似虧損：** 進場理由、族群
- **抓凹單：** 出場日期（晚於進場日期就算留倉）
""")
    try:
        if up:
            SS["val_log"] = trades.read_file(up.name, up.getvalue())
        if "val_log" in SS:   # 切去看估值再回來，日志還在
            raw = SS["val_log"]
            if not up and st.button("清除這份日志，改看示範", key="val_log_clear"):
                del SS["val_log"]
                st.rerun()
        else:
            raw = trades.demo(pd.Timestamp(date.today()))
            st.warning("以下是**隨機產生的示範資料，不是真實交易**。上傳日志後會自動換成你的數字。")
        df, warns = trades.prepare(raw, fee_discount=disc, tax_rate=tax, tolerance=tol)
    except trades.LogError as e:
        st.error(str(e))
        return
    except Exception as e:
        st.error(f"檔案無法讀取：{e}")
        return
    for w in warns:
        st.info(w)

    lo, hi = df["日期"].min().date(), df["日期"].max().date()
    if lo < hi:
        rng = st.date_input("統計期間", (lo, hi), lo, hi, key=f"val_rng_{lo}_{hi}")
        if len(rng) != 2:
            return
        view = df[df["日期"].dt.date.between(*rng)]
    else:
        view = df
    if view.empty:
        st.info("這段期間沒有交易。")
        return
    s = trades.summary(view)

    tab1, tab2, tab3 = st.tabs(["績效總覽", "進場前檢查", "逐筆明細"])
    with tab1:
        ratio = "不確定" if s["盈虧比"] is None else f"{s['盈虧比']:.2f}"
        cards = [("淨損益", money(s["淨損益"])), ("勝率", pct(s["勝率"])), ("平均獲利", money(s["平均獲利"])),
                 ("平均虧損", money(s["平均虧損"])), ("盈虧比", ratio), ("最大連續虧損", f"{s['最大連續虧損']} 筆"),
                 ("停損執行率", pct(s["停損執行率"])), ("逆勢空單占比", pct(s["逆勢空單占比"]))]
        for part in (cards[:4], cards[4:]):
            for col, (k, val) in zip(st.columns(4), part):
                col.metric(k, val, border=True)
        st.caption(f"共 {s['筆數']} 筆，單位為元，已扣手續費與交易稅。停損執行率以 {s['觸及停損筆數']} 筆觸及停損的交易計算；"
                   f"逆勢占比以 {s['逆勢可判定筆數']} 筆可判定的交易計算；停損設定率 {pct(s['停損設定率'])}。")
        if s["筆數"] < 30:
            st.warning("樣本不到 30 筆，比率容易受單筆影響。")

        st.subheader("累計淨損益")
        cum = view["淨損益"].cumsum()
        fig = go.Figure(go.Scatter(
            x=list(range(1, len(view) + 1)), y=cum, mode="lines", line=dict(color=BLUE, width=2),
            customdata=list(zip(view["日期"].dt.strftime("%Y-%m-%d"), view["代號"], view["淨損益"])),
            hovertemplate="第 %{x} 筆　%{customdata[0]}　%{customdata[1]}<br>本筆 %{customdata[2]:,.0f}<br>累計 %{y:,.0f}<extra></extra>"))
        fig.update_layout(hovermode="x")
        fig.update_xaxes(title="交易筆數（依出場先後）")
        st.plotly_chart(style(fig, 300, ",.0f"))

        st.subheader("紀律檢查")
        st.dataframe(trades.discipline(view).round({"這些交易的淨損益": 0}).assign(勝率=lambda d: d["勝率"].map(pct)), hide_index=True, width="stretch",
                     column_config={"這些交易的淨損益": st.column_config.NumberColumn(format="localized")})
        st.caption("同一筆可能同時屬於多類，各列不能相加。")

        for col in ("時段", "族群"):
            st.subheader(f"依{'進場時段' if col == '時段' else '標的族群'}")
            t = trades.by_group(view, col)
            fig = go.Figure(go.Bar(x=t["淨損益"].astype(float), y=t[col], orientation="h", width=.5,
                                   marker=dict(color=BLUE, cornerradius=4),
                                   hovertemplate="%{y}<br>淨損益 %{x:,.0f} 元<extra></extra>"))
            fig = style(fig, 90 + 42 * len(t))
            fig.update_yaxes(autorange="reversed", showgrid=False)
            fig.update_xaxes(showgrid=True, gridcolor=GRID, zeroline=True, zerolinecolor=INK, tickformat=",.0f",
                             title=dict(text="淨損益（元）", font=dict(color=INK)))
            st.plotly_chart(fig)
            for c in ("勝率", "停損執行率", "逆勢空單占比"):
                t[c] = t[c].map(pct)
            for c in ("淨損益", "平均獲利", "平均虧損"):
                t[c] = t[c].map(money)
            t["盈虧比"] = t["盈虧比"].map(lambda x: "不確定" if pd.isna(x) else f"{x:.2f}")
            st.dataframe(t, hide_index=True, width="stretch")

    with tab2:
        st.markdown("**這筆交易的理由，跟你最近賠錢的那筆，有沒有很像？估值判斷有沒有偷懶？**")
        c1, c2 = st.columns(2)
        reason = c1.text_area("進場理由", key="val_reason", max_chars=500, placeholder="例如：漲多乖離過大猜高點")
        sector = c2.selectbox("族群", sorted(df["族群"].unique()), key="val_sector")
        slot = c2.selectbox("進場時段", trades.SLOTS[:4], key="val_slot")
        days = c1.slider("往回比對天數", 7, 180, 30, key="val_days")
        contra = c2.checkbox("這筆是逆勢空（股價在均價之上，族群也在漲）", key="val_contra")
        has_stop = c1.checkbox("已設定停損價，而且會用觸價單執行", key="val_stop")
        flat = c1.checkbox("當天一定出場，不留倉", key="val_flat")
        valued = c1.checkbox("看過這檔的類型與估值位置，不是只憑漲多", key="val_seen")
        if reason.strip():
            sim = trades.similar_losses(df, reason, sector, slot, contra, date.today(), days)
            if sim.empty:
                st.info(f"最近 {days} 天沒有虧損空單可以比對。")
            else:
                top = sim["相似度"].iloc[0]
                (st.error if top >= .6 else st.warning if top >= .35 else st.info)(
                    f"最像的虧損交易相似度 {top:.0%}。" + ("很像，先說清楚這次哪裡不同。" if top >= .6 else
                                                "部分相似，看一下當時怎麼賠的。" if top >= .35 else "沒有明顯相似。"))
                st.dataframe(sim[["相似度", "日期", "代號", "族群", "時段", "進場理由", "淨損益"]].assign(
                    相似度=sim["相似度"].map("{:.0%}".format), 日期=sim["日期"].dt.strftime("%Y-%m-%d"),
                    淨損益=sim["淨損益"].round()),
                    hide_index=True, width="stretch",
                    column_config={"淨損益": st.column_config.NumberColumn(format="localized")})
                st.caption("相似度由理由文字 60%、族群 15%、逆勢 15%、時段 10% 加權，只比對字面，不懂語意。")
            todo = [t for ok, t in ((has_stop, "停損還沒設定"), (flat, "還沒確認當天出場"), (valued, "估值位置還沒看"),
                                    (not contra, "這是逆勢單")) if not ok]
            if todo:
                st.warning("尚未通過：" + "、".join(todo))
            else:
                st.success("紀律檢查項目都已勾選。這不代表交易會獲利。")

    with tab3:
        cols = ["日期", "代號", "名稱", "族群", "時段", "進場價", "出場價", "股數", "淨損益", "報酬率", "預設停損價",
                "觸及停損", "依停損出場", "逆勢單", "留倉", "進場理由"]
        d = view[cols].assign(日期=view["日期"].dt.strftime("%Y-%m-%d"), 報酬率=view["報酬率"] * 100,
                              淨損益=view["淨損益"].round(),
                              逆勢單=view["逆勢單"].map({True: "是", False: "否"}).fillna("不確定"))
        st.dataframe(d, hide_index=True, width="stretch", column_config={
            "淨損益": st.column_config.NumberColumn(format="localized"),
            "報酬率": st.column_config.NumberColumn(format="%.2f%%")})
        st.download_button("下載復盤結果", d.to_csv(index=False).encode("utf-8-sig"), "空方復盤.csv", key="val_dl_tr",
                           icon=":material/download:")


def render_valuation_cabin():
    st.header("⚖️ 估值與空方復盤艙")
    # 切頁時 Streamlit 會清掉沒顯示的元件狀態；重新指定一次就會保留
    SS.setdefault("val_symbol", "2330")
    SS["val_symbol"] = SS["val_symbol"]
    st.markdown(CSS, unsafe_allow_html=True)
    with st.container(key="val_root"):
        page = st.radio("頁面", PAGES, horizontal=True, key="val_page", label_visibility="collapsed")
        {PAGES[0]: _page_valuation, PAGES[1]: _page_etf, PAGES[2]: _page_trades}[page]()
