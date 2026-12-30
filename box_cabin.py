# -*- coding: utf-8 -*-
"""第 28 艙「📦 箱型 × n² Gate艙」（由 sync_box_options.py 從 桌面\\箱型整理 產生，請勿直接修改）。

📈 單檔分析：箱型偵測與驗證 × n² 平方門檻 × 量價技術線四道 Gate（結構、趨勢、成交量、動能）＋ 進場判斷。
🔎 全市場掃描：上市櫃逐檔跑日 K 分析，依「可進場／接近門檻／已漲離」分類。
分析程式在 箱型整理\\python box_n2_analyzer_v2.py；永豐資料共用左側控制台的連線，只讀行情。
教學與研究用途，不構成投資建議。
"""
import datetime as dt
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

BOX_DIR = Path(__file__).resolve().parent / "箱型整理"
if str(BOX_DIR) not in sys.path:
    sys.path.insert(0, str(BOX_DIR))

from box_reload import refresh_local_modules  # noqa: E402

refresh_local_modules()

from box_common import (CACHE_DIR, DEFAULT_ENTRY_MAX_ATR, ENTRY_EARLY, ENTRY_EXTENDED,  # noqa: E402
                        ENTRY_NEAR, ENTRY_RETEST, LIVE_LOOKBACK, LIVE_MIN_TOUCH_GAP,
                        STOCK_INTERVALS, classify_entry, ensure_prices, entry_plan, fetch_stock,
                        fetch_universe, load_analyzer, load_price_cache, read_csv_bytes, tw_tick_size)
import box_sinopac as bs  # noqa: E402

BOX_PAGES = ["📈 單檔分析", "🔎 全市場掃描"]


def render_box_cabin(sj=lambda: None, sim=lambda: True, sj_retry=None):
    """sj()：左側控制台的永豐連線（沒有則 None）；sim()：是否模擬環境；
    sj_retry(fn)：呼叫 fn(api)，連線中斷時自動重新登入一次（由 app.py 的 bw_sj_retry 提供）"""
    refresh_local_modules()  # 箱型整理 的共用模組改過時自動重新載入
    if "box_mode_next" in st.session_state:          # 「在單檔分析中打開」：下一輪切到單檔分析
        st.session_state["box_mode"] = st.session_state.pop("box_mode_next")
    st.subheader("📦 箱型 × n² × 量價技術線 Gate")
    mode = st.radio("頁面", BOX_PAGES, horizontal=True, key="box_mode", label_visibility="collapsed")
    retry = sj_retry or (lambda fn: fn(sj()))
    if mode == BOX_PAGES[0]:
        _render_single(sj, sim, retry)
    else:
        _render_scan()


def _render_single(_sj, _sim, _retry):
    UP_COLOR = "#e5484d"    # 台股慣例：漲紅
    DOWN_COLOR = "#30a46c"  # 跌綠

    DECISION_TEXT = {
        "PASS": ("PASS", "四道 Gate 全部通過"),
        "WATCH": ("WATCH", "條件尚未齊備，持續觀察"),
        "NO_TRADE": ("NO_TRADE", "不符合進場條件"),
    }

    DEMO_SCENARIOS = {"confirmed": "確認突破", "probe": "盤中試探", "false": "假突破"}

    az = load_analyzer()



    # ---------------------------------------------------------------- 永豐 ----
    @st.cache_data(ttl=300, show_spinner=False)
    def sj_fetch(_api, simulation: bool, code: str, minutes: int, days: int,
                 night: bool) -> pd.DataFrame:
        """_api 開頭底線：不參與快取鍵。5 分鐘內同樣的查詢不重抓。"""
        end = dt.date.today()
        m1 = bs.fetch_minutes(_api, code, end - dt.timedelta(days=days), end)
        if not night:
            m1 = bs.day_session_only(m1)
        return bs.to_interval(m1, minutes)


    def shioaji_login_panel() -> None:
        """沿用左側控制台的 Shioaji 連線（只讀行情，不下單）"""
        with st.container(border=True):
            st.markdown("**永豐 API**")
            if _sj() is None:
                st.caption("使用左側控制台的 Shioaji 連線：在「⚙️ 行情數據源配置」選自動雙軌或強制 Shioaji，"
                           "填入金鑰，並取消勾選「使用模擬環境」。")
            else:
                st.success("使用左側控制台的連線" + ("（模擬環境）" if _sim() else ""))
                usage = bs.usage_text(_sj())
                if usage:
                    st.caption(usage)


    def shioaji_sidebar() -> Tuple[Optional[pd.DataFrame], str, str]:
        """永豐下載介面。回傳 (行情, 標籤, 商品種類 stock/futures/index)。"""
        state = st.session_state
        api = _sj()
        if api is None:
            st.info("請先在左側控制台連線 Shioaji（建議取消勾選「使用模擬環境」）。")
            return None, "", "stock"
        simulation = bool(_sim())

        code = st.text_input("商品代號", key="box_sj_code", placeholder="2330、TXFR1、MXFR1、TSE001",
                             help="股票／ETF：2330、0050；期貨近月連續：TXFR1、MXFR1；指數：TSE001、OTC101")
        code = code.strip().upper()
        kind = "futures" if bs.is_futures_code(code) else (
            "index" if code[:3] in ("TSE", "OTC") and code[3:].isdigit() else "stock")
        interval_name = st.selectbox("K 棒週期", list(bs.SJ_INTERVALS), key="box_sj_interval")
        minutes, default_days = bs.SJ_INTERVALS[interval_name]
        days = st.number_input("下載天數", 5, 1500, default_days, key="box_sj_days_" + interval_name,
                               help="由 1 分 K 合成，天數越多下載越久、流量越大。")
        night = st.checkbox("含夜盤", key="box_sj_night", help="僅期貨有夜盤；日 K 會把夜盤歸到下一個交易日。") \
            if kind == "futures" else False
        if not code:
            return None, "", kind
        try:
            with st.spinner("從永豐下載 {} 1 分 K（{} 天）並合成 {}…".format(code, days, interval_name)):
                frame = _retry(lambda api_: sj_fetch(api_, simulation, code, minutes, int(days), bool(night)))
        except Exception as error:  # noqa: BLE001
            st.error("下載失敗：{}".format(error))
            return None, "", kind
        if frame.empty:
            st.error("抓回 0 根 K 棒。可能原因：用模擬環境登入（歷史資料很少）、代號錯誤或天數太短。")
            return None, "", kind
        label = "永豐 {}｜{}{}｜{} 根".format(code, interval_name, "（含夜盤）" if night else "", len(frame))
        st.caption("已載入 " + label)
        return frame, label, kind


    # ---------------------------------------------------------------- 側邊欄 ----
    with st.sidebar:
        shioaji_login_panel()
        st.header("資料")
        source = st.radio("資料來源", ["輸入股號", "永豐 Shioaji", "上傳 CSV", "示範資料"],
                          horizontal=True, key="box_data_source")
        raw: Optional[pd.DataFrame] = None
        is_demo = False
        data_label = ""
        sj_kind = "stock"
        if source == "永豐 Shioaji":
            raw, data_label, sj_kind = shioaji_sidebar()
        elif source == "輸入股號":
            code = st.text_input("股號", key="box_stock_code", placeholder="例如 2330、6488、0050",
                                 help="上市、上櫃自動判斷；也可直接輸入完整代號如 2330.TW、AAPL。")
            interval_name = st.selectbox("K 棒週期", list(STOCK_INTERVALS))
            if code.strip():
                try:
                    symbol, fetched = fetch_stock(code, *STOCK_INTERVALS[interval_name])
                except Exception as error:  # noqa: BLE001 — 網路或 Yahoo 端錯誤
                    symbol, fetched = None, None
                    st.error("下載失敗：{}".format(error))
                if fetched is None:
                    st.error("找不到「{}」的行情，請確認股號。".format(code.strip()))
                else:
                    raw = fetched
                    data_label = "{}｜{}｜{} 根".format(symbol, interval_name, len(fetched))
                    st.caption("已載入 " + data_label)
        elif source == "上傳 CSV":
            uploaded = st.file_uploader(
                "OHLC(V) CSV", type=["csv"],
                help="需有 high、low、close 欄（中英文欄名皆可）；open、volume、date、未平倉量為選填。",
            )
            if uploaded is not None:
                try:
                    raw = read_csv_bytes(uploaded.getvalue())
                    data_label = uploaded.name
                except ValueError as error:
                    st.error(str(error))
        else:
            scenario = st.selectbox("示範情境", list(DEMO_SCENARIOS),
                                    format_func=DEMO_SCENARIOS.get)
            raw = az.make_demo(scenario)
            is_demo = True
            data_label = "示範資料：{}".format(DEMO_SCENARIOS[scenario])

        latest_price: Optional[float] = None
        if raw is not None:
            try:
                latest_price = float(az.normalize_columns(raw)["close"].iloc[-1])
            except (ValueError, IndexError):
                latest_price = None

        mode = st.selectbox("週期模式", ["auto", "swing", "intraday"],
                            format_func={"auto": "自動判定", "swing": "波段（日K）",
                                         "intraday": "當沖（分K）"}.get)
        auto_tick = st.checkbox("依台股升降單位自動設定 tick",
                                value=source in ("輸入股號", "永豐 Shioaji"),
                                help="股票依最新收盤價：<10 為 0.01、<50 為 0.05、<100 為 0.1、"
                                     "<500 為 0.5、<1000 為 1、其餘 5。台指期／小台為 1，指數為 0.01。")
        if auto_tick and latest_price is not None:
            tick_size = {"futures": 1.0, "index": 0.01}.get(sj_kind) or tw_tick_size(latest_price)
            st.caption("tick = {}".format(tick_size))
        else:
            tick_size = st.number_input("最小跳動點（tick）", min_value=0.0001, value=1.0,
                                        step=0.05, format="%.4f",
                                        help="台指期 1；個股請依價位設定（例如 0.05、0.1、0.5）。")

        st.header("箱型與平方")
        manual_box = st.checkbox("手動指定箱型", value=is_demo)
        box_top = box_bottom = None
        trust_manual = False
        if manual_box:
            default_top, default_bottom = (30940.0, 30720.0) if is_demo else (0.0, 0.0)
            if raw is not None and not is_demo:
                try:
                    recent = az.normalize_columns(raw).tail(26)
                    default_top = float(recent["high"].max())
                    default_bottom = float(recent["low"].min())
                except ValueError:
                    pass
            box_top = st.number_input("箱頂", value=default_top, format="%.2f")
            box_bottom = st.number_input("箱底", value=default_bottom, format="%.2f")
            trust_manual = st.checkbox("強制信任手動箱型（略過驗證）")
        manual_square = st.checkbox("手動指定平方基準價", value=is_demo,
                                    help="未勾選時以形成期收盤中位數為基準。")
        square_base = None
        if manual_square:
            square_base = st.number_input("平方基準價", min_value=0.0001,
                                          value=30800.0 if is_demo else (latest_price or 100.0),
                                          format="%.2f")

        st.header("參數")
        with st.expander("視窗與箱型驗證"):
            # 示範資料是依 20 根／間隔 3 設計的，維持原值
            lookback = st.number_input("形成期 K 棒數", 5, 500, 20 if is_demo else LIVE_LOOKBACK)
            evaluation_bars = st.number_input("評估期 K 棒數", 1, 200, 6)
            atr_period = st.number_input("ATR 週期", 2, 100, 14)
            min_touches = st.number_input("箱頂/箱底各需獨立觸碰次數", 1, 20, 2)
            min_touch_gap = st.number_input("獨立觸碰最少間隔（根）", 1, 50, 3 if is_demo else LIVE_MIN_TOUCH_GAP,
                                            help="設為 1 時每根貼邊 K 棒都算一次，失去「獨立觸碰」的意義，不建議。")
            touch_tolerance_atr = st.number_input("觸碰容許誤差（ATR 倍數）", 0.0, 5.0, 0.20, 0.05)
            containment = st.slider("形成期箱內收盤比例下限", 0.0, 1.0, 0.80, 0.05)
            min_height_atr = st.number_input("箱高下限（ATR）", 0.0, 50.0, 1.50, 0.1)
            max_height_atr = st.number_input("箱高上限（ATR）", 0.0, 100.0, 6.00, 0.5)
            max_drift = st.number_input("趨勢漂移上限", 0.0, 10.0, 0.65, 0.05)
        with st.expander("突破確認"):
            confirm_closes = st.number_input("連續收盤確認根數", 1, 20, 2)
            stable_bars = st.number_input("穩定判定根數", 1, 50, 5)
            breakout_buffer_atr = st.number_input("突破緩衝（ATR 倍數）", 0.0, 5.0, 0.10, 0.05)
            retest_tolerance_atr = st.number_input("回測容許（ATR 倍數）", 0.0, 5.0, 0.25, 0.05)
        with st.expander("成交量"):
            volume_period = st.number_input("均量週期", 2, 200, 20)
            volume_ratio_required = st.number_input("突破量比下限", 0.0, 10.0, 1.30, 0.1)
            retest_volume_max = st.number_input("回測量 ÷ 突破量 上限", 0.0, 5.0, 0.80, 0.05)
            rvol_sessions = st.number_input("RVOL 參考時段數（當沖）", 1, 100, 20)
            session_reset_hour = st.number_input(
                "交易時段切換小時", 0, 23, 8 if st.session_state.get("box_sj_night") and sj_kind == "futures" else 0,
                help="台指日夜盤建議設 8（含夜盤時自動帶入）。")
        with st.expander("趨勢與動能"):
            ma_short = st.number_input("MA 短", 2, 300, 20)
            ma_long = st.number_input("MA 長", 2, 500, 60)
            ema_short = st.number_input("EMA 短（當沖）", 2, 300, 20)
            ema_long = st.number_input("EMA 長（當沖）", 2, 500, 60)
            trend_slope_bars = st.number_input("斜率計算根數", 1, 50, 5)
            macd_fast = st.number_input("MACD 快線", 2, 100, 12)
            macd_slow = st.number_input("MACD 慢線", 2, 200, 26)
            macd_signal = st.number_input("MACD 訊號線", 2, 100, 9)
            rsi_period = st.number_input("RSI 週期", 2, 100, 14)
        context_bars = st.slider("圖表往前多顯示的 K 棒數", 0, 300, 40, 10)


    # ---------------------------------------------------------------- 分析 ----

    if raw is None:
        if source == "永豐 Shioaji" and _sj() is None:
            st.info("請在左側控制台連線 Shioaji（建議取消勾選「使用模擬環境」），"
                    "再輸入商品代號（例如 2330、TXFR1）。")
        else:
            st.info("請在左側輸入股號（例如 2330）、上傳 CSV，或切換到「示範資料」。")
        st.stop()
    st.caption(data_label)

    config = az.AnalyzerConfig(
        lookback=int(lookback), evaluation_bars=int(evaluation_bars), atr_period=int(atr_period),
        min_touches=int(min_touches), min_touch_gap=int(min_touch_gap),
        touch_tolerance_atr=float(touch_tolerance_atr),
        containment_ratio_required=float(containment),
        min_box_height_atr=float(min_height_atr), max_box_height_atr=float(max_height_atr),
        max_drift_ratio=float(max_drift), trust_manual_box=bool(trust_manual),
        breakout_buffer_atr=float(breakout_buffer_atr),
        retest_tolerance_atr=float(retest_tolerance_atr),
        confirm_closes=int(confirm_closes), stable_bars=int(stable_bars),
        volume_period=int(volume_period), volume_ratio_required=float(volume_ratio_required),
        retest_volume_max_ratio=float(retest_volume_max),
        ma_short=int(ma_short), ma_long=int(ma_long),
        ema_short=int(ema_short), ema_long=int(ema_long),
        trend_slope_bars=int(trend_slope_bars),
        macd_fast=int(macd_fast), macd_slow=int(macd_slow), macd_signal=int(macd_signal),
        rsi_period=int(rsi_period), rvol_sessions=int(rvol_sessions),
        session_reset_hour=int(session_reset_hour), market_mode=mode, tick_size=float(tick_size),
    )

    try:
        result, annotated = az.analyze(raw, config, box_top, box_bottom, square_base)
        full = az.add_indicators(az.normalize_columns(raw), config)
    except ValueError as error:
        st.error("分析失敗：{}".format(error))
        st.stop()


    # ---------------------------------------------------------------- 工具 ----
    def gate_md(value: Optional[bool]) -> str:
        if value is True:
            return ":green[**PASS**]"
        if value is False:
            return ":red[**FAIL**]"
        return ":gray[**N/A**]"


    def fmt(value: Optional[float], digits: int = 2) -> str:
        return "—" if value is None else "{:,.{}f}".format(value, digits)


    def yes_no(value: Optional[bool]) -> str:
        return "是" if value is True else ("否" if value is False else "資料不足")


    # 圖表視窗：分析區段（形成期＋評估期）再往前 context_bars 根
    offset = min(int(context_bars), len(full) - len(annotated))
    window = full.iloc[len(full) - len(annotated) - offset:].reset_index(drop=True)
    has_date = "date" in window and pd.api.types.is_datetime64_any_dtype(window["date"])
    if has_date:
        date_format = "%m-%d %H:%M" if result.market_mode == "intraday" else "%Y-%m-%d"
        labels: List[str] = window["date"].dt.strftime(date_format).tolist()
    else:
        labels = [str(i) for i in range(len(window))]
    analysis_labels = labels[offset:]
    formation_labels = analysis_labels[:config.lookback]
    evaluation_labels = analysis_labels[config.lookback:]


    def label_for_time(value: Optional[str]) -> Optional[str]:
        """把 analyze() 回傳的時間字串對回圖表 x 軸標籤。"""
        if value is None:
            return None
        if has_date:
            iso = [ts.isoformat() for ts in window["date"].iloc[offset:]]
            return analysis_labels[iso.index(value)] if value in iso else None
        position = config.lookback + int(value)  # 無日期時是評估期內位置
        return analysis_labels[position] if position < len(analysis_labels) else None


    # ---------------------------------------------------------------- 總覽 ----
    title, subtitle = DECISION_TEXT[result.decision]
    banner = "**{}**　{}｜{}：{}".format(title, subtitle, result.status_zh, result.reason)
    {"PASS": st.success, "WATCH": st.warning, "NO_TRADE": st.error}[result.decision](banner)

    cols = st.columns(5)
    cols[0].metric("Gate 分數", "{}/{}".format(result.gate_score, result.gate_total),
                   help="結構、趨勢、成交量、動能四道 Gate 的通過數", border=True)
    cols[1].metric("最新收盤", fmt(result.latest_close), help=result.latest_time, border=True)
    cols[2].metric("聯合門檻", fmt(result.combined_barrier),
                   delta="{:+,.2f}".format(result.latest_close - result.combined_barrier),
                   help="max(箱頂, 下一平方價)；delta 為收盤減門檻", border=True)
    cols[3].metric("箱高目標", fmt(result.measured_box_target),
                   help="箱頂 + 箱高", border=True)
    cols[4].metric("週期模式", "當沖" if result.market_mode == "intraday" else "波段",
                   help="ATR {:,.2f}".format(result.latest_atr), border=True)

    gate_cols = st.columns(4)
    for column, (name, value, note) in zip(gate_cols, [
        ("結構", result.structure_gate, "已確認站上一階"),
        ("趨勢", result.trend_gate,
         "收盤>VWAP、EMA多頭、VWAP上彎" if result.market_mode == "intraday"
         else "收盤>MA短>MA長、MA短上彎"),
        ("成交量", result.volume_gate, "突破放量（回測需量縮）"),
        ("動能", result.momentum_gate, "MACD 柱 > 0 且走升"),
    ]):
        with column.container(border=True):
            st.markdown("{}　{}".format(name, gate_md(value)))
            st.caption(note)

    plan = entry_plan(result)
    entry = classify_entry(result.decision, result.status, result.box_valid, result.retest_held,
                           plan["distance_atr"])
    if entry:
        details = ["收盤離門檻 {:+.2f} ATR".format(plan["distance_atr"])]
        if entry in (ENTRY_RETEST, ENTRY_EARLY):
            details.append("停損 {}（風險 {:.1f}%）".format(fmt(plan["stop"]), plan["risk_pct"]))
            if plan["target"] is not None:
                details.append("目標 {}".format(fmt(plan["target"])))
            if plan["reward_risk"] is not None:
                details.append("報酬風險比 {:.2f}".format(plan["reward_risk"]))
        elif entry == ENTRY_EXTENDED:
            details.append("等回測到門檻 {} 附近、量縮守住再考慮".format(fmt(result.combined_barrier)))
        else:
            details.append("收盤有效站上 {} 才算突破".format(
                fmt(result.combined_barrier + result.breakout_buffer)))
        st.markdown("**進場判斷：{}**　{}".format(entry, "｜".join(details)))

    warnings = list(result.warnings)
    square_step_pct = (result.square_threshold - result.square_lower) / result.latest_close
    if square_step_pct > 0.05:
        warnings.append(
            "此價位相鄰平方價相距 {:.1%}（{}² → {}²），平方門檻距離偏遠，"
            "判讀時以箱頂為主較實際。".format(square_step_pct, result.square_n, result.square_n + 1))
    if warnings:
        with st.expander("提醒（{} 則）".format(len(warnings)), expanded=True):
            for warning in warnings:
                st.markdown("- {}".format(warning))


    # ---------------------------------------------------------------- 分頁 ----
    tab_chart, tab_ind, tab_box, tab_break, tab_data = st.tabs(
        ["K 線圖", "技術指標", "箱型驗證", "突破與量能", "明細資料"])

    with tab_chart:
        has_volume = "volume" in window and window["volume"].notna().any()
        fig = make_subplots(rows=2 if has_volume else 1, cols=1, shared_xaxes=True,
                            vertical_spacing=0.03,
                            row_heights=[0.75, 0.25] if has_volume else [1.0])
        open_series = window["open"] if "open" in window else window["close"].shift(1).fillna(window["close"])
        fig.add_trace(go.Candlestick(
            x=labels, open=open_series, high=window["high"], low=window["low"], close=window["close"],
            increasing_line_color=UP_COLOR, decreasing_line_color=DOWN_COLOR,
            increasing_fillcolor=UP_COLOR, decreasing_fillcolor=DOWN_COLOR, name="K 線"), 1, 1)

        if result.market_mode == "intraday":
            lines = [("ema_short", "EMA 短", "#f59e0b"), ("ema_long", "EMA 長", "#6366f1"),
                     ("vwap", "VWAP", "#0ea5e9")]
        else:
            lines = [("ma_short", "MA {}".format(config.ma_short), "#f59e0b"),
                     ("ma_long", "MA {}".format(config.ma_long), "#6366f1")]
        for column, name, color in lines:
            if window[column].notna().any():
                fig.add_trace(go.Scatter(x=labels, y=window[column], name=name, mode="lines",
                                         line=dict(color=color, width=1.4)), 1, 1)

        # 箱體（形成期）與評估期底色
        fig.add_shape(type="rect", x0=formation_labels[0], x1=formation_labels[-1],
                      y0=result.box_bottom, y1=result.box_top, xref="x", yref="y",
                      fillcolor="rgba(99,102,241,0.10)", line=dict(color="rgba(99,102,241,0.6)"),
                      row=1, col=1)
        if evaluation_labels:
            fig.add_shape(type="rect", x0=evaluation_labels[0], x1=evaluation_labels[-1],
                          y0=0, y1=1, xref="x", yref="y domain",
                          fillcolor="rgba(245,158,11,0.10)", line_width=0, layer="below")
            fig.add_annotation(x=evaluation_labels[0], y=1, xref="x", yref="y domain",
                               text="評估期", showarrow=False, xanchor="left", yanchor="top",
                               font=dict(size=11, color="#b45309"))

        levels = [
            (result.box_top, "箱頂", "#6366f1", "solid"),
            (result.box_bottom, "箱底", "#6366f1", "solid"),
            (result.square_threshold, "{}² 平方價".format(result.square_n + 1), "#a855f7", "dot"),
            (result.measured_box_target, "箱高目標", "#0ea5e9", "dash"),
            (result.aggressive_stop_reference, "積極停損", "#f97316", "dash"),
            (result.structural_stop_reference, "結構停損", "#ef4444", "dash"),
        ]
        if result.combined_barrier not in (result.box_top, result.square_threshold):
            levels.append((result.combined_barrier, "聯合門檻", "#111827", "solid"))
        for y, name, color, dash in levels:
            fig.add_hline(y=y, line=dict(color=color, width=1, dash=dash),
                          annotation_text="{} {:,.2f}".format(name, y),
                          annotation_position="right", annotation_font_size=11, row=1, col=1)

        # 觸碰事件
        segment = window.iloc[offset:].reset_index(drop=True)
        for flag, column, symbol, name in [
            ("top_touch_event", "high", "triangle-down", "觸頂事件"),
            ("bottom_touch_event", "low", "triangle-up", "觸底事件"),
        ]:
            hits = annotated.index[annotated[flag]].tolist()
            if hits:
                fig.add_trace(go.Scatter(
                    x=[analysis_labels[i] for i in hits], y=segment.loc[hits, column],
                    mode="markers", name=name,
                    marker=dict(symbol=symbol, size=10, color="#6366f1")), 1, 1)

        # 突破 / 確認 / 回測
        for time_value, name, color in [(result.breakout_time, "突破", "#e5484d"),
                                        (result.confirmation_time, "確認", "#b91c1c"),
                                        (result.retest_time, "回測", "#0ea5e9")]:
            label = label_for_time(time_value)
            if label is not None:
                # 類別軸上 add_vline 帶標註會出錯，改用 shape + annotation
                fig.add_shape(type="line", x0=label, x1=label, y0=0, y1=1, xref="x", yref="y domain",
                              line=dict(color=color, width=1, dash="dot"))
                fig.add_annotation(x=label, y=0, xref="x", yref="y domain", text=name,
                                   showarrow=False, yanchor="bottom", xanchor="left",
                                   font=dict(color=color, size=11))

        if has_volume:
            up = window["close"] >= open_series
            fig.add_trace(go.Bar(x=labels, y=window["volume"], name="成交量", showlegend=False,
                                 marker_color=[UP_COLOR if u else DOWN_COLOR for u in up]), 2, 1)
            if window["volume_ma"].notna().any():
                fig.add_trace(go.Scatter(x=labels, y=window["volume_ma"], name="均量",
                                         mode="lines", line=dict(color="#6b7280", width=1)), 2, 1)
        fig.update_xaxes(type="category", nticks=12, rangeslider_visible=False)
        fig.update_layout(height=640, margin=dict(l=10, r=110, t=30, b=10),
                          legend=dict(orientation="h", y=1.06, x=0), hovermode="x unified")
        st.plotly_chart(fig)
        st.caption("紫色框為形成期箱體，黃色底為評估期；▼▲ 為獨立觸頂／觸底事件。漲紅跌綠。")

    with tab_ind:
        fig2 = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.06,
                             subplot_titles=("MACD", "RSI", "OBV"))
        hist = window["macd_hist"]
        fig2.add_trace(go.Bar(x=labels, y=hist, name="MACD 柱",
                              marker_color=[UP_COLOR if v >= 0 else DOWN_COLOR for v in hist.fillna(0)]),
                       1, 1)
        fig2.add_trace(go.Scatter(x=labels, y=window["macd"], name="DIF", line=dict(color="#f59e0b")), 1, 1)
        fig2.add_trace(go.Scatter(x=labels, y=window["macd_signal"], name="訊號線",
                                  line=dict(color="#6366f1")), 1, 1)
        fig2.add_trace(go.Scatter(x=labels, y=window["rsi"], name="RSI", line=dict(color="#a855f7")), 2, 1)
        for level in (80, 70, 30):
            fig2.add_hline(y=level, line=dict(color="#9ca3af", width=1, dash="dot"), row=2, col=1)
        if window["obv"].notna().any():
            fig2.add_trace(go.Scatter(x=labels, y=window["obv"], name="OBV",
                                      line=dict(color="#0ea5e9")), 3, 1)
        fig2.update_xaxes(type="category", nticks=12)
        fig2.update_layout(height=620, margin=dict(l=10, r=10, t=40, b=10), showlegend=False,
                           hovermode="x unified")
        st.plotly_chart(fig2)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("MACD 柱", fmt(result.macd_histogram, 3), border=True)
        c2.metric("MACD 柱走升", yes_no(result.macd_histogram_rising), border=True)
        c3.metric("RSI", fmt(result.rsi_value, 1), border=True)
        c4.metric("OBV 上升", yes_no(result.obv_rising), border=True)

    with tab_box:
        formation = annotated[annotated["segment"] == "formation"]
        drift = az._linear_drift_ratio(formation["close"], result.box_height)
        checks = pd.DataFrame([
            ["獨立觸頂事件", "{} 次".format(result.box_top_touches),
             "≥ {}".format(config.min_touches), result.box_top_touches >= config.min_touches],
            ["獨立觸底事件", "{} 次".format(result.box_bottom_touches),
             "≥ {}".format(config.min_touches), result.box_bottom_touches >= config.min_touches],
            ["箱內收盤比例", "{:.1%}".format(result.box_containment_ratio),
             "≥ {:.0%}".format(config.containment_ratio_required),
             result.box_containment_ratio >= config.containment_ratio_required],
            ["箱高（ATR 倍數）", "{:.2f}".format(result.box_height_atr),
             "{:.2f} ～ {:.2f}".format(config.min_box_height_atr, config.max_box_height_atr),
             config.min_box_height_atr <= result.box_height_atr <= config.max_box_height_atr],
            ["趨勢漂移", "{:.2f}".format(drift), "≤ {:.2f}".format(config.max_drift_ratio),
             drift <= config.max_drift_ratio],
        ], columns=["項目", "實際", "要求", "通過"])
        left, right = st.columns([3, 2])
        with left:
            st.subheader("箱型驗證：{}".format("通過" if result.box_valid else "未通過"))
            st.dataframe(checks, hide_index=True, width="stretch")
            if result.box_manual_trusted and result.box_validation_failures:
                st.warning("手動箱型已強制信任，以上未通過項目不影響判定。")
        with right:
            st.subheader("箱體")
            st.markdown(
                "- 箱頂／箱底：**{}** ／ **{}**\n"
                "- 箱高：{}（容許誤差 ±{}）\n"
                "- 貼邊 K 棒：頂 {} 根、底 {} 根\n"
                "- 來源：{}".format(
                    fmt(result.box_top), fmt(result.box_bottom), fmt(result.box_height),
                    fmt(result.box_tolerance), result.box_top_touch_bars,
                    result.box_bottom_touch_bars,
                    ("手動（強制信任）" if result.box_manual_trusted else "手動")
                    if result.box_manual else "自動偵測"))
            st.subheader("平方價位")
            n = result.square_n
            st.markdown(
                "- 基準價：{}\n"
                "- {}² = {}\n"
                "- **{}² = {}**（下一平方價）\n"
                "- {}² = {}\n"
                "- 收盤已越過下一平方價：{}".format(
                    fmt(result.square_base_price), n, fmt(result.square_lower),
                    n + 1, fmt(result.square_threshold), n + 2, fmt(result.square_after_next),
                    yes_no(result.mathematical_square_crossed)))

    with tab_break:
        a, b, c = st.columns(3)
        with a.container(border=True):
            st.subheader("突破時序")
            st.markdown(
                "- 突破：{}\n- 確認：{}\n- 回測：{}\n"
                "- 目前連續站上：{} 根（最長 {} 根）\n- 回測守住：{}".format(
                    result.breakout_time or "尚未發生", result.confirmation_time or "尚未確認",
                    result.retest_time or "尚未回測", result.consecutive_closes_above,
                    result.max_consecutive_closes_above, yes_no(result.retest_held)))
        with b.container(border=True):
            st.subheader("量能")
            st.markdown(
                "- 突破量比：{}（要求 ≥ {:.2f}）\n- 最新量比：{}\n"
                "- 回測量 ÷ 突破量：{}（要求 ≤ {:.2f}）\n- 回測量縮：{}".format(
                    fmt(result.breakout_volume_ratio), config.volume_ratio_required,
                    fmt(result.latest_volume_ratio), fmt(result.retest_volume_ratio_to_breakout),
                    config.retest_volume_max_ratio, yes_no(result.retest_volume_contracted)))
            if result.market_mode == "intraday":
                st.caption("當沖模式的量比為「時段累計量 ÷ 過去同時點累計量」（RVOL）。")
        with c.container(border=True):
            st.subheader("價位參考")
            st.markdown(
                "- 聯合門檻：{}（緩衝 +{}）\n- 箱高目標：{}\n- 下一平方價：{}\n"
                "- 積極停損：{}\n- 結構停損：{}".format(
                    fmt(result.combined_barrier), fmt(result.breakout_buffer),
                    fmt(result.measured_box_target), fmt(result.square_after_next),
                    fmt(result.aggressive_stop_reference), fmt(result.structural_stop_reference)))

    with tab_data:
        st.dataframe(annotated, width="stretch", height=420)
        d1, d2 = st.columns(2)
        d1.download_button("下載明細 CSV", annotated.to_csv(index=False).encode("utf-8-sig"),
                           file_name="box_n2_detail.csv", mime="text/csv",
                           width="stretch")
        d2.download_button("下載分析結果 JSON",
                           json.dumps(asdict(result), ensure_ascii=False, indent=2).encode("utf-8"),
                           file_name="box_n2_result.json", mime="application/json",
                           width="stretch")


def _render_scan():
    az = load_analyzer()

    RESULTS_PATH = CACHE_DIR / "scan_results_latest.csv"
    DECISION_ORDER = {"PASS": 0, "WATCH": 1, "NO_TRADE": 2}


    def gate_mark(value):
        return "✅" if value is True else ("❌" if value is False else "—")


    # ---------------------------------------------------------------- 側邊欄 ----
    with st.sidebar:
        st.header("掃描範圍")
        markets = st.multiselect("市場", ["上市", "上櫃"], default=["上市", "上櫃"])
        include_etf = st.checkbox("包含 ETF")
        st.header("流動性篩選")
        min_volume_lots = st.number_input("20 日均量至少（張）", 0, 1_000_000, 500, 100,
                                          help="均量太小的股票箱型容易失真，先排除。設 0 則不篩。")
        min_price = st.number_input("股價至少（元）", 0.0, 100_000.0, 10.0, 1.0)
        st.header("進場判斷")
        entry_max_atr = st.number_input(
            "可進場：離門檻最多幾個 ATR", 0.1, 5.0, DEFAULT_ENTRY_MAX_ATR, 0.1,
            help="PASS 且收盤離聯合門檻在此距離內才算「可進場」，更遠算「已漲離」；"
                 "尚未突破、在門檻下方此距離內算「接近門檻」。調整後立即生效，不必重新掃描。")
        st.header("分析參數")
        lookback = st.number_input("形成期 K 棒數", 5, 200, LIVE_LOOKBACK)
        min_touch_gap = st.number_input("獨立觸碰最少間隔（根）", 1, 50, LIVE_MIN_TOUCH_GAP)
        evaluation_bars = st.number_input("評估期 K 棒數", 1, 50, 6)
        with st.expander("更多參數"):
            min_touches = st.number_input("箱頂/箱底各需獨立觸碰次數", 1, 20, 2)
            containment = st.slider("形成期箱內收盤比例下限", 0.0, 1.0, 0.80, 0.05)
            min_height_atr = st.number_input("箱高下限（ATR）", 0.0, 50.0, 1.50, 0.1)
            max_height_atr = st.number_input("箱高上限（ATR）", 0.0, 100.0, 6.00, 0.5)
            max_drift = st.number_input("趨勢漂移上限", 0.0, 10.0, 0.65, 0.05)
            confirm_closes = st.number_input("連續收盤確認根數", 1, 20, 2)
            volume_ratio_required = st.number_input("突破量比下限", 0.0, 10.0, 1.30, 0.1)

    config_kwargs = dict(
        lookback=int(lookback), evaluation_bars=int(evaluation_bars),
        min_touches=int(min_touches), min_touch_gap=int(min_touch_gap),
        containment_ratio_required=float(containment),
        min_box_height_atr=float(min_height_atr), max_box_height_atr=float(max_height_atr),
        max_drift_ratio=float(max_drift), confirm_closes=int(confirm_closes),
        volume_ratio_required=float(volume_ratio_required), market_mode="swing",
    )


    # ---------------------------------------------------------------- 掃描 ----
    def run_scan(universe: pd.DataFrame, prices, progress) -> pd.DataFrame:
        latest_dates = [frame["date"].iloc[-1] for frame in prices.values() if len(frame)]
        market_date = max(latest_dates) if latest_dates else None
        rows = []
        total = len(universe)
        for index, item in enumerate(universe.itertuples(index=False)):
            if index % 25 == 0:
                progress(index, total)
            frame = prices.get(item.yahoo)
            row = {"代號": item.代號, "名稱": item.名稱, "市場": item.市場}
            if frame is None or frame.empty:
                rows.append(dict(row, 決策="略過", 狀態="Yahoo 無資料"))
                continue
            close = float(frame["close"].iloc[-1])
            volume_lots = float(frame["volume"].tail(20).mean()) / 1000.0
            row.update({"收盤": close, "均量(張)": round(volume_lots),
                        "資料日期": frame["date"].iloc[-1].strftime("%Y-%m-%d")})
            if market_date is not None and frame["date"].iloc[-1] < market_date - pd.Timedelta(days=7):
                rows.append(dict(row, 決策="略過", 狀態="近期無交易"))
                continue
            if volume_lots < min_volume_lots or close < min_price:
                rows.append(dict(row, 決策="略過", 狀態="未達流動性門檻"))
                continue
            try:
                config = az.AnalyzerConfig(tick_size=tw_tick_size(close), **config_kwargs)
                result, _ = az.analyze(frame, config)
            except Exception as error:  # noqa: BLE001 — 個股資料問題不影響整體掃描
                rows.append(dict(row, 決策="略過", 狀態="分析失敗：{}".format(error)))
                continue
            plan = entry_plan(result)
            row.update({
                "距門檻(ATR)": plan["distance_atr"], "停損": plan["stop"], "風險%": plan["risk_pct"],
                "目標": plan["target"], "報酬風險比": plan["reward_risk"],
                "ATR": result.latest_atr, "回測守住": result.retest_held, "狀態碼": result.status,
                "決策": result.decision, "狀態": result.status_zh, "Gate": result.gate_score,
                "結構": gate_mark(result.structure_gate), "趨勢": gate_mark(result.trend_gate),
                "量能": gate_mark(result.volume_gate), "動能": gate_mark(result.momentum_gate),
                "箱型成立": result.box_valid, "箱頂": result.box_top, "箱底": result.box_bottom,
                "聯合門檻": result.combined_barrier,
                "距門檻%": (close / result.combined_barrier - 1.0) * 100.0,
                "突破量比": result.breakout_volume_ratio, "RSI": result.rsi_value,
                "未通過原因": "；".join(result.box_validation_failures),
            })
            rows.append(row)
        progress(total, total)
        return pd.DataFrame(rows)


    st.caption("對上市櫃股票逐檔執行箱型 × n² Gate 分析（日 K，Yahoo Finance）。"
               "行情每天只下載一次，存在 scan_cache 資料夾；之後調整參數重新分析只需數十秒。")

    try:
        universe_all = fetch_universe()
    except Exception as error:  # noqa: BLE001
        st.error("無法取得股票清單（證交所、櫃買中心與備援來源都失敗），請稍後再試：{}".format(error))
        st.stop()
    for note in universe_all.attrs.get("notes", []):
        st.warning(note)

    universe = universe_all[universe_all["市場"].isin(markets)]
    if not include_etf:
        universe = universe[universe["類別"] == "股票"]
    universe = universe.reset_index(drop=True)

    cached = load_price_cache()
    cached_count = int(universe["yahoo"].isin(cached.keys()).sum())
    missing_count = len(universe) - cached_count

    c1, c2, c3 = st.columns(3)
    c1.metric("掃描標的", "{:,} 檔".format(len(universe)), border=True)
    c2.metric("今日已下載", "{:,} 檔".format(cached_count), border=True)
    c3.metric("需下載", "{:,} 檔".format(missing_count),
              help="約每 100 檔 12 秒", border=True)

    label = "開始掃描（需下載約 {:.0f} 分鐘）".format(missing_count / 100 * 12 / 60) \
        if missing_count else "開始掃描（使用今日快取）"
    if st.button(label, type="primary", disabled=universe.empty):
        bar = st.progress(0.0, text="準備中…")
        prices = ensure_prices(
            universe["yahoo"].tolist(),
            progress=lambda done, total: bar.progress(
                done / total, text="下載行情 {:,}/{:,}".format(done, total)))
        results = run_scan(
            universe, prices,
            progress=lambda done, total: bar.progress(
                done / max(total, 1), text="分析中 {:,}/{:,}".format(done, total)))
        bar.empty()
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        CACHE_DIR.mkdir(exist_ok=True)
        results.to_csv(RESULTS_PATH, index=False, encoding="utf-8-sig")
        (CACHE_DIR / "scan_results_latest.txt").write_text(stamp, encoding="utf-8")
        st.session_state["box_scan_results"] = results
        st.session_state["box_scan_time"] = stamp

    if "box_scan_results" not in st.session_state and RESULTS_PATH.exists():
        st.session_state["box_scan_results"] = pd.read_csv(RESULTS_PATH, dtype={"代號": str})
        stamp_file = CACHE_DIR / "scan_results_latest.txt"
        st.session_state["box_scan_time"] = stamp_file.read_text(encoding="utf-8") \
            if stamp_file.exists() else "先前"

    if "box_scan_results" not in st.session_state:
        st.info("按上方「開始掃描」。第一次需要下載全部行情，約 4 分鐘。")
        st.stop()


    # ---------------------------------------------------------------- 結果 ----
    results: pd.DataFrame = st.session_state["box_scan_results"]
    if "距門檻(ATR)" not in results:
        st.warning("這份結果是舊版掃描產生的，沒有進場判斷需要的欄位。"
                   "請按上方「開始掃描」重新分析（使用今日快取，約 40 秒）。")
        results = results.assign(**{"距門檻(ATR)": float("nan"), "回測守住": None, "狀態碼": ""})
    results = results.assign(進場判斷=[
        classify_entry(d, s, b, r, a, float(entry_max_atr)) for d, s, b, r, a in zip(
            results["決策"], results["狀態碼"], results.get("箱型成立"), results["回測守住"],
            results["距門檻(ATR)"])])
    # 停損／風險／報酬風險比只對已突破的（可進場、已漲離）有意義；尚未突破者停損會在現價之上
    not_broken = ~results["進場判斷"].isin([ENTRY_RETEST, ENTRY_EARLY, ENTRY_EXTENDED])
    for column in ("停損", "風險%", "報酬風險比"):
        if column in results:
            results.loc[not_broken, column] = float("nan")
    analyzed = results[results["決策"] != "略過"]
    box_ok = analyzed[analyzed["箱型成立"].astype(str) == "True"]
    ready_mask = results["進場判斷"].isin([ENTRY_RETEST, ENTRY_EARLY])

    st.subheader("掃描結果（{}）".format(st.session_state["box_scan_time"]))
    m = st.columns(6)
    m[0].metric("完成分析", "{:,}".format(len(analyzed)),
                help="略過 {:,} 檔（無資料、近期無交易或未達流動性門檻）".format(
                    len(results) - len(analyzed)), border=True)
    m[1].metric("箱型成立", "{:,}".format(len(box_ok)), border=True)
    m[2].metric("✅ 可進場", "{:,}".format(int(ready_mask.sum())),
                help="PASS 且離門檻 {} ATR 以內".format(entry_max_atr), border=True)
    m[3].metric("👀 接近門檻", "{:,}".format(int((results["進場判斷"] == ENTRY_NEAR).sum())), border=True)
    m[4].metric("⏳ 已漲離", "{:,}".format(int((results["進場判斷"] == ENTRY_EXTENDED).sum())), border=True)
    m[5].metric("PASS / WATCH", "{:,} / {:,}".format(int((analyzed["決策"] == "PASS").sum()),
                                                      int((analyzed["決策"] == "WATCH").sum())),
                border=True)

    VIEWS = {"✅ 可進場": [ENTRY_RETEST, ENTRY_EARLY], "👀 接近門檻": [ENTRY_NEAR],
             "⏳ 已漲離": [ENTRY_EXTENDED], "全部（自訂篩選）": None}
    view_name = st.radio("顯示", list(VIEWS), horizontal=True, key="box_scan_view")
    keyword = st.text_input("搜尋代號或名稱", key="box_scan_keyword")

    if VIEWS[view_name] is not None:
        view = results[results["進場判斷"].isin(VIEWS[view_name])]
        view = view.assign(_distance=view["距門檻(ATR)"].abs()).sort_values("_distance")
        view = view.drop(columns="_distance")
    else:
        f1, f2, f3 = st.columns([2, 3, 1.4])
        decisions = f1.multiselect("決策", ["PASS", "WATCH", "NO_TRADE", "略過"],
                                   default=["PASS", "WATCH"])
        statuses = sorted(results.loc[results["決策"].isin(decisions), "狀態"].dropna().unique())
        chosen_status = f2.multiselect("狀態", statuses, placeholder="全部狀態")
        only_box = f3.checkbox("只看箱型成立", value=True)
        view = results[results["決策"].isin(decisions)]
        if chosen_status:
            view = view[view["狀態"].isin(chosen_status)]
        if only_box:
            view = view[view["箱型成立"].astype(str) == "True"]
        view = view.assign(_order=view["決策"].map(DECISION_ORDER).fillna(9),
                           _distance=view.get("距門檻%", pd.Series(dtype=float)).abs())
        view = view.sort_values(["_order", "Gate", "_distance"], ascending=[True, False, True],
                                na_position="last").drop(columns=["_order", "_distance"])
    if keyword.strip():
        key = keyword.strip()
        view = view[view["代號"].astype(str).str.contains(key) | view["名稱"].astype(str).str.contains(key)]
    view = view.reset_index(drop=True)

    if view.empty and VIEWS[view_name] is not None:
        st.info("目前沒有「{}」的股票。可以到左側放寬「離門檻最多幾個 ATR」，"
                "或切到其他分類看看。".format(view_name))
    st.caption("共 {:,} 檔。點選一列可在「單檔分析」中查看 K 線圖與完整明細。".format(len(view)))
    columns = ["代號", "名稱", "市場", "收盤", "進場判斷", "距門檻(ATR)", "停損", "風險%", "目標",
               "報酬風險比", "決策", "狀態", "Gate", "結構", "趨勢", "量能", "動能",
               "距門檻%", "箱頂", "箱底", "聯合門檻", "突破量比", "RSI", "均量(張)", "未通過原因", "資料日期"]
    event = st.dataframe(
        view[[c for c in columns if c in view]], hide_index=True, height=520,
        on_select="rerun", selection_mode="single-row",
        column_config={
            "收盤": st.column_config.NumberColumn(format="%.2f"),
            "距門檻(ATR)": st.column_config.NumberColumn(
                format="%+.2f", help="(收盤 − 聯合門檻) ÷ ATR；正值代表已站上門檻"),
            "停損": st.column_config.NumberColumn(format="%.2f", help="積極停損：聯合門檻 − 回測容許誤差"),
            "風險%": st.column_config.NumberColumn(format="%.1f%%", help="以收盤買進、跌到停損的跌幅"),
            "目標": st.column_config.NumberColumn(
                format="%.2f", help="下一平方價與箱高目標中，高於收盤的較近者"),
            "報酬風險比": st.column_config.NumberColumn(
                format="%.2f", help="(目標 − 收盤) ÷ (收盤 − 停損)；大於 1.5 較理想"),
            "Gate": st.column_config.NumberColumn(format="%d/4"),
            "距門檻%": st.column_config.NumberColumn(format="%+.1f%%",
                                                   help="收盤相對聯合門檻；正值代表已站上"),
            "箱頂": st.column_config.NumberColumn(format="%.2f"),
            "箱底": st.column_config.NumberColumn(format="%.2f"),
            "聯合門檻": st.column_config.NumberColumn(format="%.2f"),
            "突破量比": st.column_config.NumberColumn(format="%.2f"),
            "RSI": st.column_config.NumberColumn(format="%.1f"),
            "均量(張)": st.column_config.NumberColumn(format="%d"),
        },
    )

    selected_rows = event.selection.rows if event and event.selection else []
    b1, b2 = st.columns([1, 1])
    if selected_rows:
        picked = view.iloc[selected_rows[0]]
        if b1.button("在單檔分析中打開 {} {}".format(picked["代號"], picked["名稱"]),
                     type="primary", width="stretch"):
            st.session_state["box_stock_code"] = str(picked["代號"])
            st.session_state["box_data_source"] = "輸入股號"
            st.session_state["box_mode_next"] = BOX_PAGES[0]
            st.rerun()
    b2.download_button("下載掃描結果 CSV", view.to_csv(index=False).encode("utf-8-sig"),
                       file_name="box_scan_{}.csv".format(datetime.now().strftime("%Y%m%d")),
                       mime="text/csv", width="stretch")
    st.caption("篩選結果僅為技術條件，不構成投資建議。")
