"""第 33 艙：🌱 三條財富長期趨勢艙（台股＋ETF 篩選）

來源：桌面「三條財富長期趨勢\\tw_screener」（獨立 Streamlit 程式）。
- 篩選核心在 tw_screener/（由 13bw_ultimate_dashboard\\sync_wealth_trend.py 從桌面版同步，不要直接改）。
- 本檔是原本四個頁面（app_pages/*.py、streamlit_app.py）改寫成艙內函式：
  側欄條件改放艙內展開區；永豐即時報價共用左側控制台的 global_sj_api；session_state 鍵都加 wt_ 前綴。
- 決策日誌存在 data/wealth_journal.csv（data/ 不進 git；雲端重啟後會清空，請用「下載 CSV」備份）。
"""
import datetime as dt
import inspect
import io
import threading
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import pin_guard
from tw_screener import datasource as ds
from tw_screener import etf_screen, potential, realtime, technical
from tw_screener import principles as pr
from tw_screener.config import CFG
from tw_screener.dash_data import (TIMEFRAMES, candle_chart, deep_check, etf_detail, live_etf_nav, load_etf,
                                   load_prices, run_stocks)
from tw_screener.dash_data import live_quotes as _yahoo_quotes

APP_DIR = Path(__file__).resolve().parent
pr.JOURNAL = APP_DIR / "data" / "wealth_journal.csv"


class _SessionToken(threading.local):
    """FinMind token，每個執行緒（＝每個瀏覽工作階段）各一份。
    原版把 token 放在模組全域變數，公開網站上一位訪客填的 token 會被同時間其他人的查詢用到。
    datasource 只用 `FINMIND_TOKEN or …` 和 f"Bearer {token}"，所以實作 __bool__／__str__ 即可。"""
    value = None

    def __bool__(self):
        return bool(self.value)

    def __str__(self):
        return self.value or ""

    def __format__(self, spec):
        return format(str(self), spec)


_TOKEN = _SessionToken()
ds.FINMIND_TOKEN = _TOKEN
MY_PRINCIPLES = APP_DIR / "tw_screener" / "my_principles.md"
README = APP_DIR / "tw_screener" / "README.md"

KINDS = ["適合追蹤波段", "偏短線題材", "基本面強、股價趨勢未轉多（等週月線翻多）"]
SHORT = {KINDS[0]: "波段追蹤", KINDS[1]: "短線題材", KINDS[2]: "等週月線翻多"}
PAGES = ["個股篩選", "ETF 總表", "決策日誌", "條件說明"]
SS = st.session_state

# ---------------------------------------------------------------- 新舊版 Streamlit 相容
# 本機 start_dashboard.bat 用 Streamlit 1.50（segmented_control 沒有 required、metric 沒有 delta_arrow／
# delta_description）；雲端裝的是新版。新版照常使用，舊版就略過這些參數。
_SEG_PARAMS = set(inspect.signature(st.segmented_control).parameters)
_METRIC_PARAMS = set(inspect.signature(st.metric).parameters)


def _seg(label, options, default=None, **kw):
    """單選分段按鈕；舊版沒有 required，使用者取消選取時回到預設值。"""
    if "required" not in _SEG_PARAMS:
        kw.pop("required", None)
    v = st.segmented_control(label, options, default=default, **kw)
    return default if v is None else v


def _metric(label, value, delta=None, **kw):
    return st.metric(label, value, delta, **{k: v for k, v in kw.items() if k in _METRIC_PARAMS})


def _secret(name):
    try:
        return st.secrets.get(name, "")
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------- 資料來源（原本的側欄）
def _source_panel(sj):
    # Secrets 的 token 只在伺服器端使用，不放進輸入框（密碼框的值會傳到瀏覽器，公開網站會外洩）
    has_secret = bool(_secret("FINMIND_TOKEN"))
    with st.expander("資料來源與 API 金鑰", icon=":material/key:"):
        c1, c2 = st.columns(2)
        with c1:
            _seg("歷史股價", ["FinMind", "Yahoo 財經"], default="FinMind", required=True,
                                 key="wt_price_src")
            if SS.wt_price_src == "Yahoo 財經":
                st.toggle("使用還原股價（除權息不留缺口）", True, key="wt_yahoo_adjust")
            st.text_input("FinMind Token（選填）", type="password", key="wt_finmind_token",
                          help="免費註冊 finmindtrade.com 可取得；填了每小時額度從約 300 次提高到 600 次。"
                               "也可以在 secrets.toml 設 FINMIND_TOKEN。財報、配息一律由 FinMind 提供。",
                          placeholder="已使用 Secrets 的 Token，留空即可" if has_secret else None)
        with c2:
            _seg("盤中即時報價", ["不使用", "Yahoo 財經", "永豐 Shioaji"], default="不使用",
                                 required=True, key="wt_live_src")
            if SS.wt_live_src == "永豐 Shioaji":
                api, sim = sj()
                if api is None:
                    st.warning("左側控制台的永豐 Shioaji 尚未連線。請在左側選「自動」或「永豐」模式並填入金鑰。",
                               icon=":material/link_off:")
                else:
                    st.success(f"共用左側控制台的永豐連線（{'模擬' if sim else '正式'}環境）",
                               icon=":material/check_circle:")
                    if sim:
                        st.caption("模擬環境可能拿不到即時快照；抓不到時請改用正式環境或 Yahoo。")
            elif SS.wt_live_src == "Yahoo 財經":
                st.caption("Yahoo 不需要金鑰；台股報價可能有延遲。")
    _TOKEN.value = SS.get("wt_finmind_token") or _secret("FINMIND_TOKEN") or None
    return {
        "price_source": "yahoo" if SS.get("wt_price_src") == "Yahoo 財經" else "finmind",
        "yahoo_adjust": bool(SS.get("wt_yahoo_adjust", True)),
        "live": {"Yahoo 財經": "yahoo", "永豐 Shioaji": "shioaji"}.get(SS.get("wt_live_src")),
    }


def _live(codes, src, nonce, sj, sj_retry):
    """盤中即時 K 棒。Yahoo 走原本的快取函式；永豐用左側控制台的共用連線，30 秒內不重抓。"""
    codes = tuple(codes)
    if src == "yahoo":
        return _yahoo_quotes(codes, "yahoo", nonce)
    api, _ = sj()
    if api is None:
        raise RuntimeError("左側控制台的永豐 Shioaji 尚未連線")
    key = (codes, nonce)
    hit = SS.get("wt_sj_cache")
    if hit and hit[0] == key and time.time() - hit[1] < 30:
        return hit[2]
    with st.spinner("更新即時報價 …"):
        df = sj_retry(lambda a: realtime.shioaji_today(a, list(codes)))
    SS.wt_sj_cache = (key, time.time(), df)
    return df


def _live_header(src, nonce_key, btn_key, note):
    name = {"yahoo": "Yahoo 財經", "shioaji": "永豐 Shioaji"}[src["live"]]
    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge("盤中" if realtime.market_open() else "非交易時間", icon=":material/schedule:",
                 color="red" if realtime.market_open() else "gray")
        st.caption(f"即時報價：{name}（30 秒內不重抓）。{note}")
        if st.button("更新報價", icon=":material/refresh:", key=btn_key):
            SS[nonce_key] = SS.get(nonce_key, 0) + 1
    return SS.get(nonce_key, 0)


# ---------------------------------------------------------------- 個股篩選
def _page_stocks(src, sj, sj_retry):
    with st.expander("篩選條件", icon=":material/tune:", expanded="wt_stock_result" not in SS):
        with st.form("wt_stock_params"):
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**基本面**")
                rev = st.number_input("營收年增率門檻（%）", 0.0, 200.0, CFG["rev_yoy_min"], 1.0, key="wt_rev")
                mode = _seg("近三月判斷方式", ["每月都要", "平均"], default="每月都要", required=True,
                                            key="wt_rev_mode")
                gmq = st.number_input("毛利率連續改善季數", 1, 3, CFG["gm_improve_quarters"], key="wt_gmq")
                roe = st.number_input("ROE 門檻（%）", 0.0, 50.0, CFG["roe_min"], 0.5, key="wt_roe")
                ocf = st.toggle("營業現金流要為正", CFG["ocf_positive"], key="wt_ocf")
                fin = st.toggle("納入金融股（沒有毛利率）", CFG["include_financials"], key="wt_fin")
            with c2:
                st.markdown("**籌碼**")
                idays = st.number_input("法人看幾個交易日", 3, 20, CFG["inst_days"], key="wt_idays")
                ibuy = st.number_input("至少幾天買超", 1, 20, CFG["inst_min_buy_days"], key="wt_ibuy")
                bweeks = st.number_input("千張大戶和幾週前比", 1, 12, CFG["big_holder_weeks"], key="wt_bweeks")
                bdrop = st.number_input("大戶最多下降（百分點）", 0.0, 5.0, CFG["big_holder_max_drop"], 0.1, key="wt_bdrop")
                bmin = st.number_input("千張大戶持股下限（%，0 = 不限）", 0.0, 100.0, 0.0, 5.0, key="wt_bmin")
            run = st.form_submit_button("執行篩選", icon=":material/play_arrow:", type="primary", width="stretch")

    params = {
        "rev_yoy_min": rev, "rev_yoy_mode": "each" if mode == "每月都要" else "avg",
        "gm_improve_quarters": int(gmq), "roe_min": roe, "ocf_positive": ocf, "include_financials": fin,
        "inst_days": int(idays), "inst_min_buy_days": int(ibuy), "big_holder_weeks": int(bweeks),
        "big_holder_max_drop": bdrop, "big_holder_min_pct": bmin or None,
        "price_source": src["price_source"], "yahoo_adjust": src["yahoo_adjust"],
    }
    key = tuple(sorted(params.items()))

    if run:
        _, _, _, inflow = load_etf()
        with st.status("篩選中：第一次約 5～10 分鐘，之後會用快取 …", expanded=True) as status:
            result = run_stocks(params, inflow, lambda m: status.write(m.strip()))
            status.update(label="篩選完成", state="complete", expanded=False)
        SS.wt_stock_result, SS.wt_stock_key, SS.wt_stock_time = result, key, dt.datetime.now()

    if "wt_stock_result" not in SS:
        st.info("設定條件後按「執行篩選」。全市場掃描第一次約 5～10 分鐘，同一天再跑會用快取，幾乎立刻完成。",
                icon=":material/play_circle:")
        return
    passed, near, attrs = SS.wt_stock_result
    passed = passed.copy()
    months, quarters = attrs.get("months", []), attrs.get("quarters", [])
    if SS.get("wt_deep_key") != SS.wt_stock_key:
        SS.wt_deep_result = None  # 篩選條件變了，舊的深入檢查作廢
    if not passed.empty:
        passed["長期趨勢"] = [pr.stock_trend(c, passed.at[c, "產業"]) for c in passed.index]
    if SS.wt_stock_key != key:
        st.warning("篩選條件已改變，按「執行篩選」才會套用。", icon=":material/tune:")
    if attrs.get("inst_dates"):
        st.caption(f"營收：{'、'.join(months)}　毛利率：{'、'.join(quarters)}　"
                   f"法人：{attrs['inst_dates'][0]} 至 {attrs['inst_dates'][-1]}　集保：{attrs.get('tdcc_date', '')}　"
                   f"執行於 {SS.wt_stock_time:%m/%d %H:%M}")

    counts = passed["分類"].value_counts() if not passed.empty else pd.Series(dtype=int)
    with st.container(horizontal=True):
        _metric("條件全部通過", f"{len(passed)} 檔", border=True)
        _metric("適合追蹤波段", f"{counts.get(KINDS[0], 0)} 檔", border=True)
        _metric("偏短線題材", f"{counts.get(KINDS[1], 0)} 檔", border=True)
        _metric("等週月線翻多", f"{counts.get(KINDS[2], 0)} 檔", border=True)
        _metric("差一項", f"{len(near)} 檔", border=True)

    # ------------------------------------------------------------ 盤中即時報價
    live = pd.DataFrame()
    if src["live"] and not passed.empty:
        nonce = _live_header(src, "wt_live_nonce", "wt_stock_refresh", "盤中量比用目前累計量計算，收盤前會偏低。")
        try:
            live = _live(passed.index, src["live"], nonce, sj, sj_retry)
        except Exception as e:  # noqa: BLE001
            st.error(f"即時報價失敗：{str(e)[:200]}", icon=":material/error:")
        for c in passed.index.intersection(live.index):
            hist = load_prices(c, src["price_source"], src["yahoo_adjust"])
            if hist is None or hist.empty:
                continue
            prev = hist[hist["date"] < pd.Timestamp(dt.date.today())]["close"]
            a = technical.analyze(realtime.merge_today(hist, live.loc[c]))
            passed.at[c, "即時價"] = live.at[c, "close"]
            passed.at[c, "漲跌%"] = (live.at[c, "close"] / prev.iloc[-1] - 1) * 100 if len(prev) else None
            passed.at[c, "盤中日線狀態"] = a.get("日線狀態")
            passed.at[c, "盤中量比"] = a.get("日量比")
        if live.empty:
            st.caption("今天沒有即時報價（非交易日、來源尚未更新，或永豐未連線）。")

    if passed.empty:
        st.info("目前沒有全部條件都通過的個股，可以放寬條件，或看下方「差一項」名單。", icon=":material/search_off:")
    else:
        _stock_list(passed, live, months, quarters, src)

    _near_section(near, months, quarters, params)

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        passed.to_excel(xw, sheet_name="個股_通過", index_label="代號")
        if not near.empty:
            potential.score(near).to_excel(xw, sheet_name="差一項_潛力排行", index_label="代號")
        if SS.get("wt_deep_result") is not None:
            SS.wt_deep_result.to_excel(xw, sheet_name="差一項_深入檢查", index_label="代號")
    st.download_button("下載 Excel", buf.getvalue(), f"個股篩選_{dt.date.today():%Y%m%d}.xlsx",
                       icon=":material/download:", key="wt_stock_xlsx")


def _stock_list(passed, live, months, quarters, src):
    pick = _seg("分類", ["全部"] + KINDS, default="全部", required=True,
                                format_func=lambda k: SHORT.get(k, k), key="wt_kind_filter")
    view = passed if pick == "全部" else passed[passed["分類"] == pick]
    if view.empty:
        st.info("這個分類沒有個股。")
        return
    table = view.reset_index(names="代號")
    table["分類"] = table["分類"].map(SHORT)
    table["營收年增"] = table[[f"營收年增 {m}" for m in months]].values.tolist()
    table["毛利率"] = table[[f"毛利率 {q}" for q in quarters]].values.tolist()
    cols = ["代號", "名稱", "分類", "長期趨勢", "即時價", "漲跌%", "盤中日線狀態", "盤中量比", "日線狀態", "週線狀態",
            "營收年增", "毛利率", "ROE%", "營業現金流(億)", "法人5日合計(張)", "法人買超天數", "千張大戶%",
            "大戶變化(百分點)", "距20日線", "產業", "主題"]
    event = st.dataframe(
        table[[c for c in cols if c in table]],
        hide_index=True, on_select="rerun", selection_mode="single-row", key="wt_stock_table",
        column_config={
            "營收年增": st.column_config.BarChartColumn(f"營收年增 {months[0][5:]}–{months[-1][5:]}", y_min=0),
            "毛利率": st.column_config.LineChartColumn(f"單季毛利率 {quarters[0]}–{quarters[-1]}"),
            "ROE%": st.column_config.NumberColumn(format="%.1f%%"),
            "千張大戶%": st.column_config.NumberColumn(format="%.1f%%"),
            "大戶變化(百分點)": st.column_config.NumberColumn("大戶4週變化", format="%+.2f"),
            "距20日線": st.column_config.NumberColumn(format="percent"),
            "法人5日合計(張)": st.column_config.NumberColumn("法人5日(張)", format="%+,d"),
            "營業現金流(億)": st.column_config.NumberColumn("營業現金流(億)", format="%.1f"),
            "漲跌%": st.column_config.NumberColumn(format="%+.2f%%"),
            "盤中量比": st.column_config.NumberColumn(format="%.2f"),
            "日線狀態": st.column_config.TextColumn("收盤日線狀態"),
        },
    )
    rows = event.selection.rows
    code = table.iloc[rows[0]]["代號"] if rows and rows[0] < len(table) else table.iloc[0]["代號"]
    r = passed.loc[code]

    with st.container(border=True):
        st.subheader(f"{code} {r['名稱']}", anchor=False)
        with st.container(horizontal=True):
            st.badge(SHORT.get(r["分類"], r["分類"]),
                     color={"波段追蹤": "blue", "短線題材": "orange"}.get(SHORT.get(r["分類"]), "gray"),
                     icon=":material/label:")
            st.badge(f"日線：{r.get('日線狀態', '')}", color="red" if "帶量突破" in str(r.get("日線狀態")) else "gray")
            st.badge(f"週線：{r.get('週線狀態', '')}", color="red" if "帶量突破" in str(r.get("週線狀態")) else "gray")
            if pd.notna(r.get("盤中日線狀態")):
                st.badge(f"盤中：{r['盤中日線狀態']}", color="red" if "帶量突破" in str(r["盤中日線狀態"]) else "orange",
                         icon=":material/bolt:")
            st.badge(str(r.get("產業", "")), color="violet")
            st.badge(f"長期趨勢：{r['長期趨勢']}", icon=":material/trending_up:",
                     color="green" if r["長期趨勢"] != "非三大趨勢" else "gray")
        st.markdown("\n".join(f"- {x}" for x in str(r["簡要理由"]).split("；")))
        tf = _seg("週期", list(TIMEFRAMES), default="日線", required=True, key="wt_timeframe")
        px = load_prices(code, src["price_source"], src["yahoo_adjust"])
        if px is not None and not px.empty and code in live.index:
            px = realtime.merge_today(px, live.loc[code])
        if px is None or px.empty:
            st.info("抓不到股價資料。")
        else:
            price_chart, vol_chart = candle_chart(px, tf)
            st.altair_chart(price_chart)
            st.altair_chart(vol_chart)
            st.caption(f"週線：{r.get('週線', '')}　月線：{r.get('月線', '')}　日線整理區：{r.get('日線整理區', '')}　"
                       f"量比：{r.get('日量比', '')}　虛線為整理區上下緣；"
                       + ("Yahoo 還原股價。" if src["price_source"] == "yahoo" and src["yahoo_adjust"] else "股價未還原除權息。")
                       + ("已併入今天即時 K 棒。" if code in live.index else ""))

    with st.container(border=True):
        st.subheader("判斷力提醒", anchor=False)
        for level, title, text in pr.stock_reminders(r):
            (st.warning if level == "warning" else st.info)(
                f"**{title}**：{text}", icon=":material/warning:" if level == "warning" else ":material/lightbulb:")
        price = float(r["即時價"]) if pd.notna(r.get("即時價")) else float(r.get("收盤") or 0)
        with st.expander("進場前檢查與部位計算", icon=":material/fact_check:"):
            _position_and_journal(code, r, price)


def _position_and_journal(code, r, price):
    st.markdown("**部位計算**（單檔上限與單筆風險取小）")
    with st.container(horizontal=True):
        cap = st.number_input("總投資資金（元）", 0, 10**10, 1_000_000, 100_000, key="wt_pos_cap")
        maxp = st.number_input("單檔上限（%）", 1.0, 100.0, 10.0, 1.0, key="wt_pos_max")
        stop = st.number_input("停損距離（%）", 1.0, 50.0, 8.0, 1.0, key="wt_pos_stop")
        risk = st.number_input("單筆最多虧總資金（%）", 0.1, 10.0, 1.0, 0.1, key="wt_pos_risk")
    pos = pr.position_size(cap, price, maxp, stop, risk)
    if pos:
        with st.container(horizontal=True):
            _metric("建議上限", f"{pos['金額']:,.0f} 元", f"{pos['占資金%']:.1f}% 資金",
                      delta_color="off", delta_arrow="off", border=True)
            _metric("股數", f"{pos['股數']:,.0f} 股", f"{pos['張數']:.2f} 張", delta_color="off",
                      delta_arrow="off", border=True)
            _metric("停損價", f"{pos['停損價']:.2f}", f"-{pos['停損虧損']:,.0f} 元", border=True)
            _metric("若跌 30% / 50%", f"-{pos['跌30%虧損']:,.0f} 元", f"-{pos['跌50%虧損']:,.0f} 元（跌 50%）",
                      border=True)
        st.caption(f"以 {price:.2f} 元計算；目前受「{pos['限制來源']}」限制。這是你自己設定的風險規則換算，不是買賣建議。")

    if not _journal_unlocked():
        st.caption("雲端版要先在「決策日誌」頁輸入日誌密碼，才能存入決策日誌。")
        return
    with st.form(f"wt_journal_{code}", clear_on_submit=True):
        st.markdown("**進場前檢查清單**")
        checks = [st.checkbox(q, key=f"wt_chk_{code}_{i}") for i, q in enumerate(pr.CHECKLIST)]
        why = st.text_area("進場理由（屬於哪條趨勢、為什麼是現在）")
        against = st.text_area("反方理由／什麼訊號代表我看錯")
        saved = st.form_submit_button("存入決策日誌", icon=":material/save:")
    if saved:
        n = sum(checks)
        j = pr.load_journal()
        j.loc[len(j)] = [pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"), code, r["名稱"], round(price, 2),
                         SHORT.get(r["分類"], r["分類"]), r["長期趨勢"], f"{n}/{len(pr.CHECKLIST)}",
                         round(pos.get("金額", 0)), pos.get("股數", 0), round(pos.get("停損價", 0), 2),
                         why, against, ""]
        _save_journal(j)
        if n < len(pr.CHECKLIST):
            st.warning(f"已存入日誌，但檢查清單只勾了 {n}/{len(pr.CHECKLIST)} 項。沒勾的項目，就是這筆交易最可能出錯的地方。",
                       icon=":material/warning:")
        else:
            st.success("已存入決策日誌。", icon=":material/check_circle:")


def _near_section(near, months, quarters, params):
    with st.container(border=True):
        st.subheader(f"差一項：潛力排行（{len(near)} 檔）", anchor=False)
        st.caption("先用現有資料打潛力分數（不耗 API 額度），再對前幾名做完整檢查。"
                   "「時機未到」是條件差一點、之後可能補上；「體質問題」是現金流為負、ROE 偏低、大戶鬆動等，會扣分。")
        if near.empty:
            st.info("沒有差一項的個股。")
            return
        ranked = potential.score(near)
        with st.container(horizontal=True):
            nature = _seg("問題性質", ["時機未到", "體質問題", "全部"], default="時機未到",
                                          required=True, key="wt_near_nature")
            grade = st.pills("潛力分級", ["高潛力", "可觀察", "低"], default=["高潛力", "可觀察"],
                             selection_mode="multi", key="wt_near_grade")
        kinds = sorted({k for v in ranked["潛力類型"] for k in v.split("；") if k})
        pick_k = st.multiselect("潛力類型", kinds, placeholder="不限", key="wt_near_kind")
        v = ranked
        if nature != "全部":
            v = v[v["問題性質"] == nature]
        if grade:
            v = v[v["潛力分級"].isin(grade)]
        if pick_k:
            v = v[v["潛力類型"].map(lambda x: any(k in x for k in pick_k))]
        v = v.reset_index(names="代號")
        v["長期趨勢"] = [pr.stock_trend(c, i) for c, i in zip(v["代號"], v["產業"])]
        v["營收年增"] = v[[f"營收年增 {m}" for m in months]].values.tolist() if months and len(v) else None
        v["毛利率"] = v[[f"毛利率 {q}" for q in quarters]].values.tolist() if quarters and len(v) else None
        st.dataframe(
            v[["代號", "名稱", "潛力分數", "潛力分級", "潛力類型", "未過條件", "長期趨勢", "營收年增", "毛利率",
               "法人5日合計(張)", "法人買超天數", "千張大戶%", "分項", "產業"]],
            hide_index=True,
            column_config={
                "潛力分數": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
                "營收年增": st.column_config.BarChartColumn("營收年增（近三月）", y_min=0),
                "毛利率": st.column_config.LineChartColumn("單季毛利率"),
                "千張大戶%": st.column_config.NumberColumn(format="%.1f%%"),
                "法人5日合計(張)": st.column_config.NumberColumn("法人5日(張)", format="%+,d"),
            })
        st.caption(f"符合篩選：{len(v)} 檔。分項：營收 30、毛利 25、法人 20、大戶 15、ROE 10，體質問題另外扣分。")

        with st.container(horizontal=True, vertical_alignment="bottom"):
            top_n = st.slider("深入檢查前幾檔", 5, 40, 15, 5, key="wt_deep_n",
                              help="每檔約用 4 次 FinMind；免費版每小時約 300 次")
            go = st.button("深入檢查", icon=":material/manage_search:", type="primary", key="wt_deep_go")
        if go and len(v):
            rows = near.loc[v["代號"].head(top_n)]
            with st.status(f"深入檢查 {len(rows)} 檔 …", expanded=True) as status:
                SS.wt_deep_result = deep_check(rows, params, lambda m: status.write(m))
                SS.wt_deep_key = SS.wt_stock_key
                status.update(label="深入檢查完成", state="complete", expanded=False)
        deep = SS.get("wt_deep_result")
        if deep is not None and not deep.empty:
            st.markdown("**深入檢查結果**")
            d = deep.reset_index(names="代號")
            with st.container(horizontal=True):
                for label in ["值得追蹤：時機未到，但週月線已向上", "時機未到，等週月線翻多", "體質有疑慮，先排除"]:
                    _metric(label.split("：")[0].split("，")[0], f"{(d['結論'] == label).sum()} 檔", border=True)
            cols = ["代號", "名稱", "結論", "潛力分數", "潛力類型", "長期趨勢", "ROE%", "營業現金流(億)",
                    "大戶變化(百分點)", "週線", "月線", "日線狀態", "週線狀態", "分類", "簡要理由"]
            st.dataframe(
                d[[c for c in cols if c in d]], hide_index=True,
                column_config={
                    "潛力分數": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
                    "ROE%": st.column_config.NumberColumn(format="%.1f%%"),
                    "大戶變化(百分點)": st.column_config.NumberColumn("大戶4週變化", format="%+.2f"),
                    "營業現金流(億)": st.column_config.NumberColumn(format="%.1f"),
                })
            st.caption("「值得追蹤」代表差的那一項屬於時機問題，而且週線、月線已經向上。"
                       "等差的條件補上（例如法人回流、下一季毛利續升），再照你的規則等帶量突破。")


# ---------------------------------------------------------------- ETF 總表
def _page_etf(src, sj, sj_retry):
    df, theme, flow_label, inflow = load_etf()
    df = df.copy()
    df["長期趨勢"] = [pr.etf_trend(c, df.at[c, "資產類別"], df.at[c, "主題"]) for c in df.index]
    layers = etf_screen.ORDER  # 資產類別 → 區域 → 主題 → 策略 → 風險屬性

    with st.expander("篩選條件：五層分類＋量化條件", icon=":material/tune:"):
        picks, sub = {}, df
        for col, box in zip(layers, st.columns(len(layers))):  # 每一層的選項跟著上一層縮小
            with box:
                opts = sorted(sub[col].dropna().unique())
                picks[col] = st.multiselect(col, opts, placeholder="不限", key=f"wt_etf_{col}")
            if picks[col]:
                sub = sub[sub[col].isin(picks[col])]
        c1, c2, c3 = st.columns(3)
        with c1:
            aum = st.number_input("規模下限（億）", 0, 5000, CFG["etf_min_aum_e8"], 10, key="wt_etf_aum")
            vol = st.number_input("成交量下限（張）", 0, 100000, CFG["etf_min_volume_lots"], 100, key="wt_etf_vol")
        with c2:
            prem = st.slider("折溢價絕對值上限（%）", 0.1, 5.0, CFG["etf_max_abs_premium"], 0.1, key="wt_etf_prem")
            detail_n = st.slider("補抓配息與均量的檔數（依規模）", 5, 60, CFG["etf_detail_max"], 5, key="wt_etf_n",
                                 help="每檔要呼叫 FinMind 兩次，免費版每小時約 300 次")
        with c3:
            fee = st.number_input("總費用率上限（%，0 = 不限）", 0.0, 3.0, 0.0, 0.05, key="wt_etf_fee",
                                  help="需在 tw_screener/etf_manual.csv 填費用率，沒填的 ETF 會被排除")
            te = st.number_input("追蹤誤差上限（%，0 = 不限）", 0.0, 10.0, 0.0, 0.1, key="wt_etf_te",
                                 help="需在 tw_screener/etf_manual.csv 填追蹤誤差")
        freq = st.pills("配息頻率", ["月配", "季配", "半年配", "年配", "不配息"], selection_mode="multi",
                        key="wt_etf_freq")

    cfg = {"etf_min_aum_e8": aum, "etf_min_volume_lots": vol, "etf_max_abs_premium": prem,
           "etf_max_fee": fee or None, "etf_max_te": te or None,
           **{k: picks[c] or None for k, c in zip(["etf_asset", "etf_region", "etf_theme", "etf_strategy", "etf_risk"],
                                                  layers)}}
    passed = etf_screen.apply_filters(df, cfg)

    top_in = theme.iloc[0] if not theme.empty else None
    with st.container(horizontal=True):
        _metric("ETF 總數", f"{len(df)} 檔", border=True)
        _metric("通過條件", f"{len(passed)} 檔", border=True)
        _metric("全市場資金流向", f"{df['資金流向(億)'].sum():+,.1f} 億", border=True, delta_description=flow_label)
        if top_in is not None:
            _metric("流入最多主題", f"{top_in['區域']}・{top_in['主題']}", f"{top_in['資金流向億']:+,.1f} 億", border=True)
    st.caption(f"資金流向 = 已發行單位數變化 × 淨值，期間：{flow_label}。每天開啟一次會自動累積快照，最長算 "
               f"{CFG['etf_flow_days']} 日（快照存在本機 tw_screener/history/，雲端重啟後會重新累積）。")

    with st.container(border=True):
        st.subheader("主題資金流向", anchor=False)
        asset = _seg("資產類別", ["股票", "債券", "全部"], default="股票", required=True,
                                     key="wt_flow_asset")
        t = theme if asset == "全部" else theme[theme["資產類別"] == asset]
        t = t[t["資金流向億"].abs() > 0.01].copy()
        if t.empty:
            st.info("目前沒有可顯示的資金流向（快照只有 1 天，或沒有變化）。")
        else:
            t["主題別"] = t["區域"] + "・" + t["主題"]
            t["方向"] = t["資金流向億"].map(lambda v: "流入" if v > 0 else "流出")
            t = pd.concat([t.head(10), t.tail(5)]).drop_duplicates("主題別")
            chart = alt.Chart(t).mark_bar().encode(
                x=alt.X("資金流向億:Q", title="資金流向（億元）"),
                y=alt.Y("主題別:N", sort="-x", title=None),
                color=alt.Color("方向:N", scale=alt.Scale(domain=["流入", "流出"], range=["#F87171", "#34D399"]),
                                legend=None),
                tooltip=["主題別", "檔數", alt.Tooltip("規模合計億:Q", format=",.0f"),
                         alt.Tooltip("資金流向億:Q", format="+,.2f"), alt.Tooltip("流向占規模%:Q", format="+.2f")])
            st.altair_chart(chart.properties(height=max(200, 26 * len(t))))
        days = 1 if "1日" in flow_label else CFG["etf_flow_days"]
        if days < 5:
            st.info("**不要把雜訊當趨勢**：只有 1～4 日的資金流向，常是單日申購買回或除息前後的進出。"
                    "每天開一次累積到 20 日，再看主題是不是持續流入。", icon=":material/lightbulb:")
        trend_flow = df.groupby("長期趨勢")["資金流向(億)"].sum().reindex(pr.TRENDS).fillna(0)
        st.caption("三大長期趨勢的資金流向：" + "　".join(f"{k} {v:+,.1f} 億" for k, v in trend_flow.items()))
        if inflow:
            st.caption(f"台股資金流入主題：{'、'.join(inflow)}。個股篩選會標出屬於這些主題的個股。")

    with st.container(border=True):
        st.subheader(f"篩選結果（{len(passed)} 檔）", anchor=False)
        show = passed.sort_values("規模(億)", ascending=False).copy()
        top = show.head(detail_n)
        if len(top):
            with st.spinner("補抓配息與 60 日均量 …"):
                extra = pd.DataFrame({c: etf_detail(c, top.at[c, "市價"]) for c in top.index}).T
            show = show.join(extra)
        if freq and "配息頻率" in show:
            show = show[show["配息頻率"].isin(freq)]
        show = show.sort_values(layers + ["規模(億)"], ascending=[True] * len(layers) + [False])

        live_cols = []
        if src["live"] and not show.empty:
            nonce = _live_header(src, "wt_etf_live_nonce", "wt_etf_refresh", "即時預估淨值來自證交所（各投信約 15 秒更新）。")
            live = pd.DataFrame()
            try:
                live = _live(show.index[:300], src["live"], nonce, sj, sj_retry)
            except Exception as e:  # noqa: BLE001
                st.error(f"即時報價失敗：{str(e)[:200]}", icon=":material/error:")
            if not live.empty:
                nav = live_etf_nav(nonce)
                idx = show.index.intersection(live.index)
                show.loc[idx, "即時價"] = live.loc[idx, "close"]
                show.loc[idx, "漲跌%"] = (live.loc[idx, "close"] / live.loc[idx, "prev_close"] - 1) * 100
                show.loc[idx, "盤中量(張)"] = (live.loc[idx, "volume"] / 1000).round(0)
                show["即時預估淨值"] = nav["nav"].reindex(show.index)
                show["即時折溢價%"] = (show["即時價"] / show["即時預估淨值"] - 1) * 100
                live_cols = ["即時價", "漲跌%", "即時預估淨值", "即時折溢價%", "盤中量(張)"]
                over = show[show["即時折溢價%"].abs() > prem]
                if len(over):
                    st.warning(f"{len(over)} 檔即時折溢價超過 ±{prem:.1f}%：" +
                               "、".join(f"{c} {show.at[c, '名稱']}（{show.at[c, '即時折溢價%']:+.2f}%）"
                                        for c in over.index[:8]), icon=":material/warning:")
            else:
                st.caption("今天沒有即時報價（非交易日、來源尚未更新，或永豐未連線）。")

        risky = show[show["槓桿/反向"].isin(["槓桿", "反向"]) | (show["資產類別"] == "商品期貨")]
        if len(risky):
            for lvl, title, text in {(a, b, c) for i in risky.index for a, b, c in pr.etf_reminders(show.loc[i])}:
                (st.warning if lvl == "warning" else st.info)(
                    f"**{title}**（結果中有 {len(risky)} 檔槓桿、反向或期貨型）：{text}",
                    icon=":material/warning:" if lvl == "warning" else ":material/lightbulb:")
        cols = ["名稱", "長期趨勢"] + live_cols + layers + [
            "規模(億)", "成交量(張)", "60日均量(張)", "折溢價%", "資金流向(億)", "配息頻率", "近12月殖利率%",
            "近1年價格報酬%", "總費用率%", "追蹤誤差%", "槓桿/反向"]
        st.dataframe(
            show[[c for c in cols if c in show]],
            column_config={
                "規模(億)": st.column_config.NumberColumn(format="%,.0f"),
                "60日均量(張)": st.column_config.NumberColumn(format="%,d"),
                "資金流向(億)": st.column_config.NumberColumn(format="%+.2f"),
                "近12月殖利率%": st.column_config.NumberColumn(format="%.2f%%"),
                "近1年價格報酬%": st.column_config.NumberColumn(format="%+.1f%%"),
                "即時價": st.column_config.NumberColumn(format="%.2f"),
                "漲跌%": st.column_config.NumberColumn(format="%+.2f%%"),
                "即時預估淨值": st.column_config.NumberColumn(format="%.2f"),
                "即時折溢價%": st.column_config.NumberColumn(format="%+.2f%%"),
                "盤中量(張)": st.column_config.NumberColumn(format="%,d"),
                "折溢價%": st.column_config.NumberColumn("折溢價%（快照）" if live_cols else "折溢價%", format="%+.2f%%"),
                "成交量(張)": st.column_config.NumberColumn("前日成交量(張)" if live_cols else "成交量(張)", format="%,d"),
            },
        )
        st.caption(f"配息、均量只補抓規模前 {detail_n} 檔；費用率與追蹤誤差請填 tw_screener/etf_manual.csv。")
        st.download_button("下載 CSV", show.to_csv().encode("utf-8-sig"), "ETF篩選結果.csv",
                           icon=":material/download:", key="wt_etf_csv")

    with st.container(border=True):
        st.subheader("成分股集中度與重疊", anchor=False)
        hold, conc, overlap = etf_screen.holdings_analysis(df["名稱"])
        if not hold:
            st.info("把 ETF 成分股放進 tw_screener/holdings/<代號>.csv（欄位 stock_id, weight）後，這裡會顯示前十大權重、"
                    "HHI 集中度，以及兩兩 ETF 的權重重疊。", icon=":material/folder_open:")
        else:
            st.dataframe(conc, hide_index=True)
            if not overlap.empty:
                st.dataframe(overlap.sort_values("權重重疊%", ascending=False), hide_index=True,
                             column_config={"權重重疊%": st.column_config.ProgressColumn(
                                 min_value=0, max_value=100, format="%.1f%%")})

    with st.expander(f"ETF 總表（全部 {len(df)} 檔）", icon=":material/table:"):
        st.dataframe(df)


# ---------------------------------------------------------------- 決策日誌
def _on_cloud():
    """Streamlit Community Cloud 的程式放在 /mount/src/<repo>。"""
    return str(APP_DIR).replace("\\", "/").startswith("/mount/src/")


def _journal_unlocked():
    """本機一律可用；雲端（公開網站）要 Secrets 設 WEALTH_PIN，且這個工作階段輸入正確密碼，
    才能讀寫決策日誌、修改投資原則（日誌是所有訪客共用同一個檔案）。"""
    if not _on_cloud():
        return True
    return pin_guard.check("WEALTH_PIN", _secret("WEALTH_PIN"), str(SS.get("wt_pin") or ""))


def _pin_box():
    """雲端版的日誌密碼欄；回傳是否已解鎖。"""
    if _journal_unlocked():
        return True
    if not _secret("WEALTH_PIN"):
        st.info("雲端版的決策日誌是所有訪客共用的檔案，所以預設關閉。"
                "要使用請在 Streamlit Cloud 的 Secrets 設定 WEALTH_PIN，或在本機執行儀表板。", icon=":material/lock:")
        return False
    st.text_input("日誌密碼", type="password", key="wt_pin", help="Secrets 的 WEALTH_PIN")
    wait = pin_guard.locked_minutes("WEALTH_PIN")
    if wait:
        st.error(f"密碼錯太多次，已鎖定，約 {wait} 分鐘後再試。", icon=":material/lock_clock:")
    elif SS.get("wt_pin"):
        st.error("密碼不正確。", icon=":material/error:")
    return False


def _save_journal(df):
    pr.JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    pr.save_journal(df)


def _page_journal():
    st.subheader("判斷原則", anchor=False)
    with st.container(horizontal=True):
        for title, text in pr.PRINCIPLES:
            with st.container(border=True, width=230):
                st.markdown(f"**{title}**")
                st.caption(text)

    if not _pin_box():
        return
    with st.expander("我的投資原則（可編輯）", icon=":material/edit_note:"):
        text = MY_PRINCIPLES.read_text(encoding="utf-8") if MY_PRINCIPLES.exists() else ""
        st.markdown(text)
        new = st.text_area("編輯", text, height=320, label_visibility="collapsed", key="wt_my_principles")
        if st.button("儲存原則", icon=":material/save:", key="wt_save_principles"):
            MY_PRINCIPLES.write_text(new, encoding="utf-8")
            st.success("已儲存。", icon=":material/check_circle:")
            st.rerun()

    st.subheader("決策日誌", anchor=False)
    j = pr.load_journal()
    # 空白欄位從 CSV 讀回來會是 float（NaN），data_editor 的文字欄不接受，先轉成字串
    for c in ("名稱", "分類", "長期趨勢", "檢查清單", "進場理由", "反方理由／看錯的訊號", "檢討（之後回填）"):
        if c in j:
            j[c] = j[c].fillna("").astype(str)
    if j.empty:
        st.info("還沒有紀錄。在「個股篩選」點一檔股票，打開「進場前檢查與部位計算」，填完後按「存入決策日誌」。",
                icon=":material/menu_book:")
        return
    done = j["檢查清單"].astype(str).str.split("/", expand=True).astype(float)
    rate = (done[0] / done[1]).mean() * 100
    with st.container(horizontal=True):
        _metric("紀錄筆數", f"{len(j)} 筆", border=True)
        _metric("檢查清單平均完成度", f"{rate:.0f}%", border=True)
        _metric("已回填檢討", f"{j['檢討（之後回填）'].fillna('').astype(str).astype(bool).sum()} 筆", border=True)
        _metric("非三大趨勢的比例", f"{(j['長期趨勢'] == '非三大趨勢').mean() * 100:.0f}%", border=True)
    st.caption("每隔一段時間回來填「檢討」：當初的理由對嗎？反方理由有沒有出現？這是提升判斷力最直接的方法。"
               "日誌存在 data/wealth_journal.csv；雲端版重啟後會清空，記得下載備份。")
    edited = st.data_editor(
        j, hide_index=True, num_rows="dynamic", key="wt_journal_editor",
        disabled=["日期", "代號", "名稱", "價格", "分類", "長期趨勢", "檢查清單", "計畫部位(元)", "股數", "停損價"],
        column_config={
            "計畫部位(元)": st.column_config.NumberColumn(format="%,d"),
            "進場理由": st.column_config.TextColumn(width="medium"),
            "反方理由／看錯的訊號": st.column_config.TextColumn(width="medium"),
            "檢討（之後回填）": st.column_config.TextColumn(width="large"),
        })
    with st.container(horizontal=True):
        if st.button("儲存日誌", icon=":material/save:", type="primary", key="wt_save_journal"):
            _save_journal(pd.DataFrame(edited))
            st.success("已儲存。", icon=":material/check_circle:")
        st.download_button("下載 CSV", pr.JOURNAL.read_bytes(), "決策日誌.csv", icon=":material/download:",
                           key="wt_journal_csv")


def _page_about():
    st.markdown(README.read_text(encoding="utf-8").split("\n", 1)[1])


# ---------------------------------------------------------------- 艙入口
def render_wealth_trend_cabin(sj=lambda: (None, True), sj_retry=None):
    """sj()：回傳 (左側控制台的 global_sj_api 或 None, 是否模擬環境)。
    sj_retry(fn)：用共用連線執行 fn(api)，斷線時自動重登一次（app.py 的 bw_sj_retry）。"""
    if sj_retry is None:
        def sj_retry(fn):
            return fn(sj()[0])

    st.subheader("🌱 三條財富長期趨勢艙", anchor=False)
    st.caption("先看 ETF 總表（哪個主題資金流入）→ 回到個股條件 → 看週線、月線與整理區突破 → "
               "分成「適合追蹤波段」或「偏短線題材」。三條趨勢：稀缺資產、AI 修路、AI 應用。")
    title, text = pr.PRINCIPLES[dt.date.today().toordinal() % len(pr.PRINCIPLES)]
    st.info(f"**今日提醒｜{title}**　{text}", icon=":material/psychology:")

    src = _source_panel(sj)
    page = _seg("頁面", PAGES, default=PAGES[0], required=True, key="wt_page",
                                label_visibility="collapsed")
    if page == "個股篩選":
        _page_stocks(src, sj, sj_retry)
    elif page == "ETF 總表":
        _page_etf(src, sj, sj_retry)
    elif page == "決策日誌":
        _page_journal()
    else:
        _page_about()
    st.caption("資料來源：公開資訊觀測站、證交所、櫃買中心、集保結算所、FinMind、Yahoo 財經、永豐 Shioaji。"
               "本工具只做資料篩選，不構成投資建議。")
