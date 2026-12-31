"""第 35 艙「🕳️ 首缺口回檔轉強艙」。

來源：桌面「股票缺口」（台股首缺口回檔轉強研究儀表板：app.py、gap_dashboard.py、scanner_page.py）。
分析邏輯在 tw_gap/ 套件（tw_gap_reclaim_v2、tw_data_convert、tw_gap_scanner），
桌面版更新後在 13bw_ultimate_dashboard 執行 `python sync_gap.py` 同步。
頁面（本檔）是手動改寫的；sync_gap.py 偵測到桌面版頁面變動時會提醒。

和桌面版的差別：
  - 兩個頁面（單檔研究、全市場掃描）改成艙內切換；掃描結果「在單檔研究打開」不再用 st.switch_page
  - 原本放在側欄的控制項移到艙內（側欄是併武的左側控制台）
  - session_state 與元件 key 一律加 gap_ 前綴，避免和其他艙衝突
"""
from __future__ import annotations

import csv
import io
import json
import re
import tempfile
import time as clock
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

from tw_gap import tw_data_convert as conv
from tw_gap import tw_gap_reclaim_v2 as gap
from tw_gap import tw_gap_scanner as sc

SS = st.session_state
UP_COLOR, DOWN_COLOR = "#e53935", "#2e7d32"      # 台股慣例：紅漲綠跌
COMPARE_CHOICES = [t.strftime("%H:%M") for t in pd.date_range("09:35", "13:30", freq="5min").time]
REPLAY_CHOICES = [t.strftime("%H:%M") for t in pd.date_range("09:05", "13:30", freq="5min").time]
PAGES = ["📈 單檔研究", "🔎 全市場掃描"]
SOURCES = ["Yahoo 下載", "上傳檔案", "示範資料"]


# ---------------------------------------------------------------- 資料

@st.cache_data(ttl=600, show_spinner="正在從 Yahoo 下載行情…")
def fetch_yahoo(symbol: str, years: int, days: int, keep_today: bool):
    return conv.fetch_frames(symbol, years, days, keep_today)


# ---- 上傳防護（公開網站）：tw_gap/ 由 sync_gap.py 同步會被覆蓋，所以防護寫在這裡
MAX_UPLOAD_MB = 20             # 上傳檔大小上限（.streamlit/config.toml 另把整站上限設為 50 MB）
MAX_XLSX_UNZIPPED_MB = 100     # Excel（zip）解壓後總大小上限，擋壓縮炸彈
MAX_SHEET_ROWS = 500_000       # Excel 工作表最多列數（實際讀到的列，不信任檔案宣告的範圍）
MAX_SHEET_COLS = 50            # Excel 工作表最多欄數
MAX_CONTEXT_ROWS = 200_000     # 市場背景 CSV 最多列數
MAX_CELL_CHARS = 100           # 單一儲存格最多字元（日期、開高低收用不到更長）
MAX_TEXT_MB = 50               # Excel 轉成文字後的總大小上限（擋共用字串放大）
MAX_INTRADAY_YEARS = 10        # 分 K 最長跨度：5 分 K 重新取樣是逐格展開，跨度太大會吃光記憶體
EXCEL_SUFFIXES = (".xlsx", ".xlsm", ".xls")


def _check_size(data: bytes, name: str) -> None:
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise conv.ConvertError(f"{name} 超過 {MAX_UPLOAD_MB} MB")


# str.splitlines() 認得的所有換行字元；讀檔程式（read_any）解碼後就是用它切行
_LINE_BREAKS = re.compile("\r\n|[\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def _normalize_text(data: bytes, name: str, max_rows: int) -> bytes:
    """CSV／TXT：用和讀檔程式相同的編碼順序解碼，所有換行統一成 \\n，
    不建清單地數列數、逐列查欄數，回傳整理後的 UTF-8；之後只把這份交給轉檔程式。"""
    import io
    for enc in ("utf-8-sig", "cp950", "big5hkscs"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise conv.ConvertError(f"讀不懂 {name} 的編碼")
    text = _LINE_BREAKS.sub("\n", text.replace("\ufeff", ""))   # 刪掉所有 BOM，檢查與讀檔看到同一份文字
    if text.count("\n") > max_rows:
        raise conv.ConvertError(f"{name} 超過 {max_rows:,} 列，請分段上傳")
    # 用真正的 CSV 解析器逐筆檢查（不靠引號個數推斷）。分隔符號照讀檔程式 read_any 的選法：
    # 找第一列有 3 個以上可辨識欄名的標題列，Tab 比逗號多就用 Tab；只檢查它會讀的那一段。
    import csv as _csv
    lines = text.split("\n")
    for ln in lines:                 # 先粗查：分隔符號多到不可能是行情檔就直接拒絕，免得找標題列時逐欄比對太久
        if max(ln.count(","), ln.count("\t")) > 10 * MAX_SHEET_COLS:
            raise conv.ConvertError(f"{name} 有一列超過 {MAX_SHEET_COLS} 欄，請只保留日期與開高低收欄位")
    start = next((k for k, ln in enumerate(lines)
                  if sum(conv.find_header(c) is not None for c in re.split(r"[,\t]", ln)) >= 3), 0)
    sep = "\t" if lines and lines[start].count("\t") > lines[start].count(",") else ","
    body = "\n".join(lines[start:])
    del lines
    try:
        for row in _csv.reader(io.StringIO(body, newline="\n"), delimiter=sep, strict=True):
            if len(row) > MAX_SHEET_COLS:
                raise conv.ConvertError(f"{name} 有一列超過 {MAX_SHEET_COLS} 欄，請只保留日期與開高低收欄位")
            if any("\n" in f for f in row):
                raise conv.ConvertError(f"{name} 有跨行的引號欄位，請確認是行情檔")
    except _csv.Error as error:                   # 引號格式錯誤或欄位過長
        raise conv.ConvertError(f"{name} 的 CSV 格式有誤（{error}），請確認是行情檔") from error
    return body.encode("utf-8")                  # 只交出檢查過的那一段（從標題列起）


def _excel_to_csv(data: bytes, name: str) -> bytes:
    """用 openpyxl 唯讀模式逐列讀第一張工作表，超過列數或欄數上限就停；回傳 CSV 位元組。
    不交給 pd.read_excel：它會照檔案宣告的範圍補空格，小檔案也可能展開成巨量儲存格。"""
    import csv as _csv
    import io
    import zipfile
    from openpyxl import load_workbook
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_XLSX_UNZIPPED_MB * 1024 * 1024:
            raise conv.ConvertError(f"{name} 解壓後超過 {MAX_XLSX_UNZIPPED_MB} MB，請改存成 CSV 或縮小範圍")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:  # noqa: BLE001 — 壞檔、非 Excel 的 zip
        raise conv.ConvertError(f"{name} 不是有效的 Excel 檔") from error
    try:
        ws = wb.worksheets[0]
        ws.reset_dimensions()                 # 不信任檔案宣告的範圍，避免逐列補空格
        out = io.StringIO()
        writer = _csv.writer(out)
        chars = 0
        for n, row in enumerate(ws.iter_rows(values_only=True), 1):
            if n > MAX_SHEET_ROWS:
                raise conv.ConvertError(f"{name} 超過 {MAX_SHEET_ROWS:,} 列，請分段上傳")
            if len(row) > MAX_SHEET_COLS:
                raise conv.ConvertError(f"{name} 超過 {MAX_SHEET_COLS} 欄，請只保留日期與開高低收欄位")
            raw = ["" if v is None else str(v) for v in row]
            if any(len(c) > MAX_CELL_CHARS for c in raw):
                raise conv.ConvertError(f"{name} 第 {n} 列有超過 {MAX_CELL_CHARS} 字的儲存格，請確認是行情檔")
            cells = [_LINE_BREAKS.sub(" ", c).replace("\n", " ") for c in raw]     # 先查長度才處理
            chars += sum(map(len, cells)) + len(cells)
            if chars > MAX_TEXT_MB * 1024 * 1024:
                raise conv.ConvertError(f"{name} 內容超過 {MAX_TEXT_MB} MB，請分段上傳")
            writer.writerow(cells)
    finally:
        wb.close()
    return out.getvalue().encode("utf-8")


def _safe_bytes(data: bytes, name: str) -> tuple:
    """依檔案內容（不是副檔名）決定讀法。回傳 (位元組, 交給 convert_bytes 的檔名)；一律以 CSV 讀。"""
    import io
    import zipfile
    _check_size(data, name)
    if zipfile.is_zipfile(io.BytesIO(data)):              # xlsx／xlsm，不論副檔名
        return _normalize_text(_excel_to_csv(data, name), name, MAX_SHEET_ROWS), Path(name).stem + ".csv"
    if Path(name).suffix.lower() in EXCEL_SUFFIXES:
        raise conv.ConvertError(f"{name} 不是 .xlsx 格式（舊版 .xls 請在 Excel 另存成 .xlsx 或 CSV）")
    return _normalize_text(data, name, MAX_SHEET_ROWS), Path(name).stem + ".csv"


_raw_to_five = conv.to_five_minutes


def _guarded_to_five(df: pd.DataFrame, label: str) -> pd.DataFrame:
    if len(df):
        lo, hi = df.index.min(), df.index.max()
        if lo.year < 1990 or hi > pd.Timestamp.now() + pd.Timedelta(days=366):
            raise conv.ConvertError("分 K 的日期超出合理範圍（1990 年到明年），請確認日期欄位")
        if hi - lo > pd.Timedelta(days=366 * MAX_INTRADAY_YEARS):
            raise conv.ConvertError(f"分 K 跨度超過 {MAX_INTRADAY_YEARS} 年，請分段上傳")
    return _raw_to_five(df, label)


if getattr(conv.to_five_minutes, "__name__", "") != "_guarded_to_five":
    conv.to_five_minutes = _guarded_to_five      # convert_bytes 與全市場掃描都經過這裡


@st.cache_data(show_spinner="正在轉換檔案…", ttl=3600, max_entries=8)
def convert_upload(data: bytes, name: str, kind: str, label: str):
    data, name = _safe_bytes(data, name)
    return conv.convert_bytes(data, name, kind, label)


def frame_to_bars(df: pd.DataFrame, *, daily: bool) -> list:
    bars = []
    for row in df.itertuples():
        at = row.Index.to_pydatetime()
        if daily:
            at = datetime.combine(at.date(), gap.SESSION_CLOSE)
        bars.append(gap.Bar(at, float(row.open), float(row.high), float(row.low), float(row.close)))
    return bars


def bars_to_frame(bars: list, *, daily: bool) -> pd.DataFrame:
    idx = [pd.Timestamp(b.at.date()) if daily else pd.Timestamp(b.at) for b in bars]
    return pd.DataFrame({"open": [b.open for b in bars], "high": [b.high for b in bars],
                         "low": [b.low for b in bars], "close": [b.close for b in bars]}, index=idx)


def load_context_upload(upload) -> list:
    data = upload.getvalue()
    _check_size(data, upload.name)
    data = _normalize_text(data, upload.name, MAX_CONTEXT_ROWS)
    with tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False) as handle:
        handle.write(data)
        path = Path(handle.name)
    try:
        return gap.load_context(path)
    finally:
        path.unlink(missing_ok=True)


def csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8-sig")


def fmt(value, digits=2):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    if isinstance(value, datetime):
        return value.strftime("%H:%M") if value.time() != time(0) else value.strftime("%Y-%m-%d")
    if isinstance(value, float):
        return f"{value:,.{digits}f}"
    return str(value)


def candle(df: pd.DataFrame, name: str, x) -> go.Candlestick:
    return go.Candlestick(x=x, open=df["open"], high=df["high"], low=df["low"], close=df["close"], name=name,
                          increasing=dict(line=dict(color=UP_COLOR), fillcolor=UP_COLOR),
                          decreasing=dict(line=dict(color=DOWN_COLOR), fillcolor=DOWN_COLOR))


# ---------------------------------------------------------------- 單檔研究

def _load_inputs():
    """依資料來源取得 (日K, 分K, 市場背景, 標的名稱, 說明)；失敗回傳 None。"""
    daily_df = intraday_df = None
    context: list = []
    symbol = "示範大盤"
    notes: list = []
    source = st.radio("資料來源", SOURCES, horizontal=True, key="gap_source")
    try:
        if source == "Yahoo 下載":
            c = st.columns([2, 1, 1, 2, 1])
            raw_symbol = c[0].text_input("代號", key="gap_symbol",
                                         help="上市上櫃股直接打代號；加權指數打 ^TWII").strip()
            years = c[1].number_input("日 K 年數", 1, 20, 2, key="gap_years")
            days = c[2].number_input("5 分 K 天數", 5, 59, 59, key="gap_days", help="Yahoo 只保留最近約 60 天")
            keep_today = c[3].checkbox("盤中保留今天未收完的 K 棒", key="gap_keep_today",
                                       help="盤中即時觀察時勾選")
            if c[4].button("重新下載", key="gap_reload"):
                fetch_yahoo.clear()
            if raw_symbol:
                yahoo_code, daily_df, intraday_df, notes = fetch_yahoo(raw_symbol, int(years), int(days), keep_today)
                symbol = raw_symbol.lstrip("^")
                notes = [f"Yahoo 代號 {yahoo_code}", *notes]

        elif source == "上傳檔案":
            st.caption("可直接上傳券商或看盤軟體匯出的 CSV / Excel，中文欄名、民國年、1 分 K 都會自動轉換。")
            c = st.columns(2)
            symbol = c[0].text_input("標的名稱", "未指定", key="gap_up_name")
            label_name = c[1].radio("分 K 時間標記", ["自動判斷", "開盤時間", "收盤時間"], horizontal=True,
                                    key="gap_up_label",
                                    help="第一根標 09:00 是開盤時間；標 09:05（或 1 分 K 的 09:01）是收盤時間")
            label = {"自動判斷": "auto", "開盤時間": "open", "收盤時間": "close"}[label_name]
            c = st.columns(3)
            up_daily = c[0].file_uploader("日 K", type=["csv", "txt", "xlsx", "xlsm"], key="gap_up_daily")
            up_intraday = c[1].file_uploader("分 K（1 分或 5 分）", type=["csv", "txt", "xlsx", "xlsm"],
                                             key="gap_up_intraday")
            up_context = c[2].file_uploader("市場背景（選用）", type=["csv"], key="gap_up_context",
                                            help="欄位 available_at,foreign_net_short_delta,tsmc_points,advancers_pct")
            if up_daily is not None:
                _, daily_df, mapping, _ = convert_upload(up_daily.getvalue(), up_daily.name, "daily", "auto")
                notes.append("日 K 欄位：" + "，".join(f"{k}→{v}" for k, v in mapping.items()))
            if up_intraday is not None:
                _, intraday_df, mapping, used = convert_upload(up_intraday.getvalue(), up_intraday.name,
                                                               "intraday", label)
                notes.append("分 K 欄位：" + "，".join(f"{k}→{v}" for k, v in mapping.items())
                             + f"；時間標記採{'開盤' if used == 'open' else '收盤'}時間")
            if up_context is not None:
                context = load_context_upload(up_context)
                notes.append(f"市場背景 {len(context)} 列")

        else:
            d_bars, i_bars, context = gap.demo_inputs()
            daily_df = bars_to_frame(d_bars, daily=True)
            intraday_df = bars_to_frame(i_bars, daily=False)
            notes.append("虛構行情，只用來看介面與訊號長相")
    except (ValueError, OSError) as error:
        st.error(f"資料讀取失敗：{error}")
        return None
    return daily_df, intraday_df, context, symbol, notes


def _page_single():
    loaded = _load_inputs()
    if loaded is None:
        return
    daily_df, intraday_df, context, symbol, notes = loaded

    c = st.columns(2)
    with c[0].expander("研究參數", expanded=False):
        ma_days = st.number_input("日線均線期數", 2, 240, 20, key="gap_ma")
        confirm_bars = st.number_input("站回基準須連續幾根 5 分 K", 1, 12, 2, key="gap_confirm")
        compare_str = st.selectbox("固定對照時點", COMPARE_CHOICES, index=COMPARE_CHOICES.index("10:30"),
                                   key="gap_compare")
        depth_bin = st.number_input("回檔分層寬度（百分點）", 0.05, 10.0, 0.5, step=0.05, key="gap_depth")
        use_validation = st.checkbox("切分探索期 / 驗證期", key="gap_use_val")
        validation_start = (st.date_input("驗證期起日", date.today() - timedelta(days=30), key="gap_val_start")
                            if use_validation else None)
    with c[1].expander("盤中回放", expanded=False):
        replay = st.checkbox("只用到某個時間點為止的資料", key="gap_replay",
                             help="模擬當時盤中看到的狀態：之後的 K 棒、日 K 收盤都看不到")
        cutoff = None
        if replay and intraday_df is not None and not intraday_df.empty:
            replay_days = sorted({t.date() for t in intraday_df.index})
            r_day = st.selectbox("日期", replay_days, index=len(replay_days) - 1, key="gap_r_day")
            r_time = st.select_slider("時間", REPLAY_CHOICES, value="10:30", key="gap_r_time")
            cutoff = datetime.combine(r_day, datetime.strptime(r_time, "%H:%M").time())

    if notes:
        st.caption("　·　".join(notes))
    if daily_df is None or intraday_df is None:
        st.info("請選資料來源。上傳模式需要日 K 與分 K 兩個檔案。")
        return

    # ---------- 分析
    compare_t = datetime.strptime(compare_str, "%H:%M").time()
    settings = gap.Settings(int(ma_days), int(confirm_bars), compare_t, float(depth_bin), validation_start)
    daily_bars = frame_to_bars(daily_df, daily=True)
    intraday_bars = frame_to_bars(intraday_df, daily=False)
    if cutoff is not None:
        daily_bars = [b for b in daily_bars if b.at <= cutoff]
        intraday_bars = [b for b in intraday_bars if b.at <= cutoff]

    try:
        rows = gap.analyze(daily_bars, intraday_bars, symbol=symbol, ma_days=settings.ma_days,
                           confirmation_bars=settings.confirmation_bars, compare_time=settings.compare_time,
                           validation_start=settings.validation_start, context=context)
    except ValueError as error:
        st.error(f"分析失敗：{error}")
        return
    if not rows:
        st.warning("截止時間以前沒有已收完的 5 分 K。")
        return

    summary = gap.summarize(rows, settings)
    detail = pd.DataFrame(rows)
    summary_df = pd.DataFrame(summary, columns=gap.SUMMARY_COLUMNS)
    latest = rows[-1]

    # ---------- 頁首
    title = f"{symbol}　首缺口回檔轉強"
    if cutoff is not None:
        title += f"　（回放至 {cutoff:%Y-%m-%d %H:%M}）"
    st.subheader(title)

    hits = int(detail["訊號確認時間"].notna().sum())
    n_rec = int((detail["對照組別"] == gap.RECOVERED).sum())
    n_below = int((detail["對照組別"] == gap.STILL_BELOW).sum())
    m = st.columns(5)
    m[0].metric("交易日", len(rows), help=f"{rows[0]['交易日']} ~ {latest['交易日']}")
    m[1].metric("回檔轉強訊號", hits)
    m[2].metric(f"{compare_str} 已站回", n_rec)
    m[3].metric(f"{compare_str} 仍在基準下", n_below)
    m[4].metric("日線方向（最新）", latest["日線方向"])

    with st.container(border=True):
        st.markdown(f"**最新交易日 {latest['交易日']}**　觀察狀態：**{latest['觀察狀態']}**")
        c = st.columns(6)
        c[0].caption("缺口狀態");      c[0].write(fmt(latest["缺口狀態"]))
        c[1].caption("缺口方向／來源"); c[1].write(f"{fmt(latest['缺口方向'])}／{fmt(latest['缺口來源'])}")
        c[2].caption("09:30 基準");    c[2].write(fmt(latest["09:30基準"]))
        c[3].caption("最新價相對基準"); c[3].write(fmt(latest["最新價相對基準"]))
        c[4].caption("訊號確認");      c[4].write(fmt(latest["訊號確認時間"]))
        c[5].caption("訊號價");        c[5].write(fmt(latest["訊號收盤價"]))

    # ---------- 圖表
    def intraday_figure(row: dict) -> go.Figure:
        day = date.fromisoformat(row["交易日"])
        bars = [b for b in intraday_bars if b.at.date() == day]
        fig = go.Figure()
        if not bars:
            fig.add_annotation(text="這天沒有分 K", showarrow=False)
            return fig
        df = bars_to_frame(bars, daily=False)
        fig.add_trace(candle(df, "5 分 K", df.index))
        if row["09:30基準"] is not None:
            fig.add_hline(y=row["09:30基準"], line=dict(color="#1e88e5", dash="dash"),
                          annotation_text=f"09:30 基準 {row['09:30基準']:g}", annotation_position="top left")
        edge = row["首缺口下緣"] if row["首缺口下緣"] is not None else row["首缺口上緣"]
        if edge is not None:
            fig.add_hline(y=edge, line=dict(color="#8e24aa", dash="dot"),
                          annotation_text=f"首缺口{'下' if row['首缺口下緣'] is not None else '上'}緣 {edge:g}",
                          annotation_position="bottom left")
        if row["對照時點"] is not None:
            fig.add_vline(x=row["對照時點"], line=dict(color="#757575", dash="dot"))
            fig.add_annotation(x=row["對照時點"], y=1, yref="paper", text=f"對照 {compare_str}",
                               showarrow=False, yanchor="bottom")
        by_time = {pd.Timestamp(b.at): b for b in bars}
        marks = [("首次回檔時間", "首次跌破基準", "triangle-down", "#fb8c00", "low", 0.998),
                 ("訊號確認時間", "回檔轉強", "star", "#fdd835", "high", 1.002),
                 ("觀察到缺口回補時間", "缺口回補", "x", "#8e24aa", "low", 0.998)]
        for field, label, symbol_, color, side, k in marks:
            at = row[field]
            if at is not None and pd.Timestamp(at) in by_time:
                bar = by_time[pd.Timestamp(at)]
                y = (bar.high if side == "high" else bar.low) * k
                fig.add_trace(go.Scatter(x=[at], y=[y], mode="markers+text", name=label, text=[label],
                                         textposition="top center" if side == "high" else "bottom center",
                                         marker=dict(symbol=symbol_, size=16, color=color,
                                                     line=dict(width=1, color="#333"))))
        fig.update_layout(height=520, xaxis_rangeslider_visible=False, margin=dict(t=30, b=10, l=10, r=10),
                          legend=dict(orientation="h", y=-0.08), hovermode="x unified")
        return fig

    def daily_figure(lookback: int) -> go.Figure:
        df = daily_df[daily_df.index.date <= (cutoff.date() if cutoff else date.max)].copy()
        if cutoff is not None and cutoff.time() < gap.SESSION_CLOSE:
            df = df[df.index.date < cutoff.date()]
        df["ma"] = df["close"].rolling(int(ma_days)).mean()
        df = df.tail(lookback)
        x = df.index.strftime("%Y-%m-%d")
        fig = go.Figure(candle(df, "日 K", x))
        fig.add_trace(go.Scatter(x=x, y=df["ma"], name=f"MA{int(ma_days)}", line=dict(color="#fb8c00", width=1.5)))
        shown = set(x)
        sig = detail[detail["訊號確認時間"].notna() & detail["交易日"].isin(shown)]
        if not sig.empty:
            lows = df.set_axis(x).loc[sig["交易日"], "low"] * 0.99
            fig.add_trace(go.Scatter(x=sig["交易日"], y=lows, mode="markers", name="回檔轉強日",
                                     marker=dict(symbol="star", size=14, color="#fdd835", line=dict(width=1))))
        gaps = detail.dropna(subset=["首缺口日期"]).drop_duplicates("首缺口日期")
        for _, g in gaps.iterrows():
            gday = str(g["首缺口日期"])
            edge = g["首缺口下緣"] if pd.notna(g["首缺口下緣"]) else g["首缺口上緣"]
            if gday in shown and pd.notna(edge):
                fig.add_trace(go.Scatter(x=[gday, x[-1]], y=[edge, edge], mode="lines", showlegend=False,
                                         line=dict(color="#8e24aa", dash="dot", width=1),
                                         hovertext=f"首缺口 {gday} {g['缺口方向']} 緣 {edge:g}", hoverinfo="text"))
        fig.update_layout(height=520, xaxis_rangeslider_visible=False, xaxis_type="category",
                          xaxis=dict(nticks=12), margin=dict(t=30, b=10, l=10, r=10),
                          legend=dict(orientation="h", y=-0.12))
        return fig

    tab_day, tab_daily, tab_detail, tab_summary, tab_help = st.tabs(
        ["單日走勢", "日線與缺口", "研究明細", "對照統計", "說明"])

    with tab_day:
        only_signal = st.toggle("只列出有回檔轉強訊號的日子", value=False, key="gap_only_sig")
        pool = [r for r in rows if r["訊號確認時間"] is not None] if only_signal else rows
        if not pool:
            st.info("目前沒有任何回檔轉強訊號。")
        else:
            labels = [f"{r['交易日']}　{r['觀察狀態']}" for r in pool]
            pick = st.selectbox("交易日", range(len(pool)), index=len(pool) - 1, format_func=lambda i: labels[i],
                                key="gap_pick_day")
            pick = min(pick, len(pool) - 1)
            row = pool[pick]
            st.plotly_chart(intraday_figure(row), key="gap_fig_day")

            def pct(v):
                return fmt(v) + ("%" if v is not None else "")
            k = st.columns(4)
            k[0].metric("訊號後 60 分報酬", pct(row["訊號後60分報酬%"]))
            k[1].metric("訊號後 60 分最大不利", pct(row["訊號後60分最大不利變動%"]))
            k[2].metric(f"{compare_str} 對照組別", row["對照組別"])
            k[3].metric("隔日收盤變動", pct(row["隔日收盤對今日收盤變動%"]))
            with st.expander("這一天的完整欄位"):
                st.dataframe(pd.DataFrame({"欄位": list(row.keys()), "值": [fmt(v, 4) for v in row.values()]}),
                             hide_index=True, width="stretch")

    with tab_daily:
        n_daily = len(daily_df)
        if n_daily > 30:
            lookback = st.slider("顯示最近幾根日 K", 30, n_daily, min(150, n_daily), key="gap_lookback")
        else:
            lookback = n_daily
        st.plotly_chart(daily_figure(lookback), key="gap_fig_daily")
        st.caption("紫色虛線：每段日線波段的首缺口邊緣。星號：當天出現回檔轉強訊號。")

    with tab_detail:
        states = sorted(detail["觀察狀態"].dropna().unique())
        chosen = st.multiselect("篩選觀察狀態", states, key="gap_states")
        view = detail[detail["觀察狀態"].isin(chosen)] if chosen else detail
        st.dataframe(view, hide_index=True, width="stretch", height=520)
        st.download_button("下載研究明細 CSV", csv_bytes(detail), f"{symbol}_research.csv", "text/csv",
                           key="gap_dl_detail")

    with tab_summary:
        if summary_df.empty:
            st.info(f"{compare_str} 沒有可比較的樣本（需要日線偏多、首缺口守住、且有 09:30 基準）。")
        else:
            st.caption(f"兩組都從 {compare_str} 收盤起算，比較後續 60 分鐘。回檔幅度區間寬 {depth_bin:g} 個百分點。"
                       "「同層有兩組」為否的區間只有單邊樣本，不宜直接比較。")
            plot = summary_df.copy()
            if plot["研究期間"].nunique() > 1 or plot["缺口來源"].nunique() > 1:
                plot["區間"] = plot["研究期間"] + "｜" + plot["缺口來源"] + "｜" + plot["回檔幅度區間%"]
            else:
                plot["區間"] = plot["回檔幅度區間%"]
            metric = st.radio("圖表指標", ["60分報酬中位數%", "60分最大不利變動中位數%", "60分正報酬樣本占比%",
                                        "隔日上漲樣本占比%"], horizontal=True, key="gap_metric")
            fig = go.Figure()
            for group, color in ((gap.RECOVERED, UP_COLOR), (gap.STILL_BELOW, "#546e7a")):
                part = plot[plot["組別"] == group]
                fig.add_trace(go.Bar(x=part["區間"], y=part[metric], name=group, marker_color=color,
                                     text=[f"n={n}" for n in part["樣本數"]], textposition="outside"))
            fig.update_layout(barmode="group", height=420, yaxis_title=metric, xaxis_title="回檔幅度區間%",
                              margin=dict(t=30, b=10, l=10, r=10), legend=dict(orientation="h", y=1.1))
            st.plotly_chart(fig, key="gap_fig_summary")
            st.dataframe(summary_df, hide_index=True, width="stretch")
            st.download_button("下載對照統計 CSV", csv_bytes(summary_df), f"{symbol}_research_comparison.csv",
                               "text/csv", key="gap_dl_summary")

    with tab_help:
        st.markdown(f"""
**訊號定義**（來自 `tw_gap_reclaim_v2.py`）

1. 前一交易日日線偏多：收盤高於上彎的 {int(ma_days)} 日均線。
2. 追蹤這段波段的首個向上缺口，盤中缺口尚未回補。
3. 09:30 那根 5 分 K 的收盤價當作基準。
4. 之後價格先收在基準下方（回檔），缺口仍守住，再連續 {int(confirm_bars)} 根 5 分 K 收回基準上方，記為「回檔轉強」。

**固定時點對照**：在 {compare_str} 把符合條件的日子分成「已站回」與「仍在基準下」，
依回檔深度分層，比較後續 60 分鐘的最大不利變動、報酬和隔日延續率。

**資料提醒**
- Yahoo 的 5 分 K 只有最近約 60 天，樣本少，統計結論要保守看待。要更長的歷史，請改用券商匯出的分 K 上傳。
- Yahoo 沒有 13:25～13:30 收盤集合競價那一根，下載時以日 K 收盤價補上 13:30。
- 盤中回放會把截止時間之後的 K 棒全部拿掉，包含當天日 K，用來還原當時盤中能看到的狀態。
- 和第 6 艙「⚡ 第一缺口」不同：那裡看今天有沒有跳空；這裡追蹤一段日線波段的首個缺口，並看 09:30 後的回檔轉強。
- 這是價格事件研究，不是交易建議。
""")


# ---------------------------------------------------------------- 全市場掃描

LIGHTS = ["🟢 訊號成立", "🟡 盯盤中", "⚪ 未回檔", "🔴 失效"]
FAILED_STATES = {"盤中已回補", "此前已回補", "整理", "偏空", "日線暖機資料不足"}


def _light(row, latest_day) -> str:
    """狀態燈號：只描述這檔現在在型態的哪一步，不預測漲跌（參數比較中找不到穩定的預測因子）。"""
    status = row["今日狀態"]
    if status in FAILED_STATES or (status == "回檔轉強" and row["訊號後當日缺口回補"] == "是"):
        return LIGHTS[3]
    if row["最新交易日"] != latest_day:
        return LIGHTS[2]                     # 資料停在較早的交易日（多半當天沒成交或缺資料）
    if status == "回檔轉強":
        return LIGHTS[0]
    if status == "回檔待確認":
        return LIGHTS[1]
    return LIGHTS[2]


# 綠燈評分的分位表：2026-10-01～12-24 共 59 個交易日、601 筆綠燈訊號（3 億／4 根／補齊）的十分位數
SCORE_EXT_Q = [0.0, 2.5, 4.8, 6.5, 9.0, 11.9, 14.6, 17.8, 23.1, 32.3, 68.1]          # 前一日收盤乖離 MA20 %
SCORE_ATR_Q = [-1.33, 1.12, 1.9, 2.42, 3.07, 3.68, 4.21, 4.83, 5.69, 6.89, 15.41]   # 訊號距前波低點 ATR 倍數
_DECILES = np.linspace(0, 1, 11)


def _green_score(ext, atr):
    """綠燈評分 0～100：兩個因子在歷史綠燈樣本中的百分位平均。只拿來在綠燈之間排序。"""
    if ext is None or atr is None or pd.isna(ext) or pd.isna(atr):
        return None
    return int(round(50 * (np.interp(ext, SCORE_EXT_Q, _DECILES) + np.interp(atr, SCORE_ATR_Q, _DECILES))))


def _grade(score):
    if score is None or pd.isna(score):
        return None
    return "A 強" if score >= 67 else ("B 中" if score >= 34 else "C 弱")


def _ext_ma20(daily: pd.DataFrame | None, day: str):
    """訊號當天的前一交易日收盤乖離 MA20 %（盤前就知道，不用到當天資料）。"""
    if daily is None or not day:
        return None
    prior = daily["close"][daily.index.date < date.fromisoformat(day)]
    if len(prior) < 20:
        return None
    return round((prior.iloc[-1] / prior.iloc[-20:].mean() - 1) * 100, 2)


# 每個市場兩個來源，依序嘗試（代號、名稱、收盤、成交值的欄名）。櫃買先用輕量版：完整版含大量權證，
# 約 5.4 MB，櫃買中心忙碌時容易讀取逾時；輕量版股票相同，只是成交值不含零股。
LIST_SOURCES = {
    "上市": [(sc.TWSE_URL, ("Code", "Name", "ClosingPrice", "TradeValue")),
             ("https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data",
              ("證券代號", "證券名稱", "收盤價", "成交金額"))],
    "上櫃": [("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes",
              ("SecuritiesCompanyCode", "CompanyName", "Close", "TransactionAmount")),
             (sc.TPEX_URL, ("SecuritiesCompanyCode", "CompanyName", "Close", "TransactionAmount"))],
}
LIST_TIMEOUT = 15              # 秒；逾時就換下一個來源


def _fetch_list(url: str, keys: tuple) -> list:
    """一個來源的當日收盤清單 → [(代號, 名稱, 收盤, 成交值)]，JSON 或 CSV 都可以。"""
    response = requests.get(url, timeout=LIST_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    text = response.content.decode("utf-8-sig")
    items = json.loads(text) if text.lstrip().startswith("[") else csv.DictReader(io.StringIO(text))
    rows = [(str(i.get(keys[0]) or "").strip(), str(i.get(keys[1]) or "").strip(),
             sc._num(i.get(keys[2])), sc._num(i.get(keys[3]))) for i in items]
    rows = [row for row in rows if re.fullmatch(r"[1-9]\d{3}", row[0])]      # 只留普通股
    if not rows:
        raise ValueError("清單是空的")
    return rows


@st.cache_data(ttl=600, show_spinner=False)
def _market_rows(market: str) -> list:
    """依序試各來源，全部失敗再試一輪；仍失敗才丟出例外（例外不會被快取）。"""
    error = None
    for attempt in range(2):
        for url, keys in LIST_SOURCES[market]:
            try:
                return _fetch_list(url, keys)
            except (requests.RequestException, ValueError, csv.Error) as failed:
                error = failed
        if not attempt:
            clock.sleep(2)
    raise RuntimeError(f"{market}股票清單抓不到，請稍後再試（{type(error).__name__}）")


def _stock_universe(include_otc: bool) -> tuple:
    """同 sc.stock_universe，加上備援。回傳 (清單, 警告)；只有一個市場抓不到時仍回傳另一個市場。"""
    rows, warnings, error = [], [], None
    for market in ("上市", "上櫃") if include_otc else ("上市",):
        try:
            rows += [(market, *row) for row in _market_rows(market)]
        except RuntimeError as failed:
            error = failed
            warnings.append(f"{market}股票清單暫時抓不到，這次結果不含{market}股票，請稍後再掃一次。")
    if not rows:
        raise error
    df = pd.DataFrame(rows, columns=["市場", "代號", "名稱", "清單收盤", "成交值"]).drop_duplicates("代號")
    df["yahoo"] = df["代號"] + df["市場"].map({"上市": ".TW", "上櫃": ".TWO"})
    df["成交值億"] = (df["成交值"] / 1e8).round(2)
    return df.drop(columns="成交值").reset_index(drop=True), warnings


def _run_scan(settings, progress):
    """同 tw_gap_scanner.scan，多回傳整理後的日 K，用來算綠燈評分（sync_gap.py 會覆蓋套件，所以寫在艙裡）。"""
    notes = []
    progress(0.01, "取得上市櫃清單…")
    universe, warnings = _stock_universe(settings.include_otc)
    pool = universe[(universe["成交值億"] >= settings.min_value_e8) & (universe["清單收盤"] >= settings.min_price)]
    notes.append(f"普通股 {len(universe)} 檔，成交值 ≥ {settings.min_value_e8:g} 億且股價 ≥ "
                 f"{settings.min_price:g} 元的 {len(pool)} 檔進入掃描")
    daily_map = sc.batch_download(pool["yahoo"].tolist(), period="1y", interval="1d",
                                  progress=progress, start=0.02, span=0.6, label="日 K")
    notes.append(f"日 K 下載成功 {len(daily_map)}/{len(pool)} 檔")
    watch, daily_clean = sc.daily_screen(pool, daily_map, settings)
    notes.append(f"日線候選 {len(watch)} 檔")
    if watch.empty:
        return watch, pd.DataFrame(), notes, warnings
    days = max(1, min(59, settings.recent_days + 1))
    intraday_map = sc.batch_download(watch["yahoo"].tolist(), period=f"{days}d", interval="5m",
                                     chunk=60, progress=progress, start=0.62, span=0.35, label="5 分 K")
    result = sc.intraday_confirm(watch, daily_clean, intraday_map, settings)
    if not result.empty:
        result["乖離MA20%"] = [_ext_ma20(daily_clean.get(y), d) for y, d in zip(result["yahoo"], result["最新交易日"])]
    progress(1.0, "完成")
    return watch, result, notes, warnings


def _stop_pct(price, edge):
    """停損距離%：從現價跌到首缺口下緣（型態失效點）的幅度，也就是缺口失守時大約的虧損。"""
    if edge is None or price is None or pd.isna(edge) or pd.isna(price) or not price:
        return None
    return round((price - edge) / price * 100, 2)


def _with_lights(result: pd.DataFrame) -> pd.DataFrame:
    if result.empty:
        return result
    out = result.copy()
    latest_day = out["最新交易日"].max()
    out.insert(0, "燈號", [_light(r, latest_day) for _, r in out.iterrows()])
    green = out["燈號"] == LIGHTS[0]
    ext = out["乖離MA20%"] if "乖離MA20%" in out else pd.Series(None, index=out.index)
    score = [(_green_score(e, a) if g else None)
             for g, e, a in zip(green, ext, out["訊號距前波低點ATR倍數"])]
    out.insert(1, "綠燈評分", pd.array(score, dtype="Int64"))
    out.insert(2, "等級", [_grade(v) for v in score])
    out.insert(5, "停損距離%", [_stop_pct(p, e) for p, e in zip(out["最新價"], out["首缺口下緣"])])
    out["_l"] = out["燈號"].map({k: i for i, k in enumerate(LIGHTS)})
    out["_g"] = -out["綠燈評分"].astype("float").fillna(-1)
    out = out.sort_values(["_l", "_g", "停損距離%"], na_position="last").drop(columns=["_l", "_g"])
    return out.reset_index(drop=True)


def _open_in_single(code: str) -> None:
    SS["gap_jump"] = code
    st.rerun()


def _page_scan():
    st.caption("先用日線從全體上市櫃普通股篩出「日線偏多、首個向上缺口尚未回補」的股票，"
               "再只對這些候選股抓 5 分 K，判斷最近幾天的盤中狀態。全程約 1～3 分鐘。")
    st.caption("預設值（成交值 ≥ 3 億、連續 4 根站回、補齊無成交 5 分 K）來自 2026-10-01～12-24 共 59 個交易日、"
               "378 檔的參數比較：訊號價買進抱到隔日收盤平均 +0.25%（原預設 1 億／2 根／不補為 −0.22%）。"
               "樣本只有約 60 天、統計上還不顯著，只當起點。")

    with st.form("gap_scan_form"):
        c = st.columns(4)
        min_value = c[0].number_input("前一日成交值下限（億元）", 0.0, 100.0, 3.0, step=0.5,
                                      help="過濾冷門股。參數比較中 1～3 億的股票訊號後表現明顯較差；"
                                           "設 0 會掃全部，時間會拉長很多")
        min_price = c[1].number_input("股價下限（元）", 0.0, 1000.0, 10.0, step=5.0)
        recent = c[2].number_input("看最近幾個交易日", 1, 20, 5, help="盤中確認回看的天數")
        include_otc = c[3].checkbox("包含上櫃", True)
        c = st.columns(4)
        ma_days = c[0].number_input("日線均線期數", 2, 240, 20)
        confirm = c[1].number_input("站回基準須連續幾根", 1, 12, 4,
                                   help="根數越多訊號越少、但較可靠；想多看一些候選可改 3")
        include_no_gap = c[2].checkbox("日線偏多但尚無首缺口也列入",
                                       help="這些股票要等開盤跳空才可能成立，候選會變多")
        fill_quiet = c[3].checkbox("補齊無成交的 5 分 K", True,
                                   help="Yahoo 在 5 分鐘內沒有成交就不給那一根，會被判為「盤中分 K 缺棒」。"
                                        "勾選後用前一根收盤價補成平盤 K 棒")
        submitted = st.form_submit_button("開始掃描", type="primary")

    if submitted:
        settings = sc.ScanSettings(float(min_value), float(min_price), include_otc, int(ma_days), int(confirm),
                                   recent_days=int(recent), include_no_gap=include_no_gap, fill_quiet=fill_quiet)
        bar = st.progress(0.0, "準備中…")
        try:
            watch, result, notes, warnings = _run_scan(settings, lambda f, msg: bar.progress(min(1.0, f), msg))
        except Exception as error:          # 網路、證交所 API 或 Yahoo 出錯
            bar.empty()
            st.error(f"掃描失敗：{error}")
            return
        bar.empty()
        SS["gap_scan"] = dict(watch=watch, result=result, notes=notes, warnings=warnings, recent=int(recent), confirm=int(confirm),
                              at=pd.Timestamp.now(tz=conv.TZ).strftime("%Y-%m-%d %H:%M"))   # 雲端主機是 UTC，固定用台北時間

    scan = SS.get("gap_scan")
    if scan is None:
        st.info("設定好條件後按「開始掃描」。")
        return

    watch: pd.DataFrame = scan["watch"]
    result: pd.DataFrame = _with_lights(scan["result"])
    sig_col = f"近{scan['recent']}日訊號數"
    for warning in scan.get("warnings", []):
        st.warning(warning)
    st.caption(f"掃描時間 {scan['at']}　·　" + "　·　".join(scan["notes"]))

    tab_sig, tab_watch, tab_help = st.tabs(["盤中訊號", "日線候選（下一交易日觀察清單）", "怎麼看"])

    with tab_sig:
        if result.empty:
            st.info("候選股都沒有可用的 5 分 K。")
        else:
            latest_day = result["最新交易日"].max()
            today_hit = result[(result["今日狀態"] == "回檔轉強") & (result["最新交易日"] == latest_day)]
            waiting = result[(result["今日狀態"] == "回檔待確認") & (result["最新交易日"] == latest_day)]
            m = st.columns(4)
            m[0].metric("候選股", len(result))
            m[1].metric(f"{latest_day} 回檔轉強", len(today_hit))
            m[2].metric(f"{latest_day} 回檔待確認", len(waiting))
            m[3].metric(f"近 {scan['recent']} 日出現過訊號", int((result[sig_col] > 0).sum()))
            counts = result["燈號"].value_counts()
            st.markdown("　".join(f"**{k}** {int(counts.get(k, 0))} 檔" for k in LIGHTS)
                        + "　（燈號只看型態走到哪一步；🟢 另有綠燈評分，說明見「怎麼看」）")
            if "乖離MA20%" not in scan["result"]:
                st.caption("這份結果是舊版掃描留下的，沒有綠燈評分；重新掃描一次就會有。")

            f = st.columns([3, 2])
            lights = [k for k in LIGHTS if k in set(result["燈號"])]
            chosen = f[0].multiselect("燈號", lights, key="gap_scan_lights",
                                      default=[k for k in LIGHTS[:2] if k in lights])
            max_stop = f[1].slider("停損距離最多 %", 0.0, 100.0, 100.0, step=0.5, key="gap_scan_stop",
                                   help="現價跌到首缺口下緣的幅度。越小代表型態失效時虧損越少")

            view = result.copy()
            if chosen:
                view = view[view["燈號"].isin(chosen)]
            view = view[view["停損距離%"].isna() | (view["停損距離%"] <= max_stop)]
            shown = view.drop(columns=["yahoo"])
            st.caption(f"顯示 {len(shown)} 檔。點選一列可以在「單檔研究」打開這檔股票。")
            event = st.dataframe(shown, hide_index=True, width="stretch", height=520,
                                 on_select="rerun", selection_mode="single-row", key="gap_sig_table",
                                 column_config={
                                     "最新價": st.column_config.NumberColumn(format="%.2f"),
                                     "距缺口緣%": st.column_config.NumberColumn(format="%.2f%%"),
                                     "停損距離%": st.column_config.NumberColumn(
                                         format="%.2f%%", help="現價跌到首缺口下緣的幅度（型態失效點）"),
                                     "綠燈評分": st.column_config.ProgressColumn(
                                         min_value=0, max_value=100, format="%d",
                                         help="只給 🟢：乖離 MA20 與距前波低點 ATR 倍數的歷史百分位平均"),
                                     "乖離MA20%": st.column_config.NumberColumn(format="%.2f%%"),
                                     "訊號後60分報酬%": st.column_config.NumberColumn(format="%.2f%%"),
                                     "成交值億": st.column_config.NumberColumn("成交值(億)", format="%.2f"),
                                 })
            picked = event.selection.rows if event is not None else []
            if picked and picked[0] < len(shown):
                row = shown.iloc[picked[0]]
                if st.button(f"在單檔研究打開 {row['代號']} {row['名稱']}", type="primary", key="gap_open_sig"):
                    _open_in_single(str(row["代號"]))
            st.download_button("下載盤中結果 CSV", csv_bytes(result), "scan_signals.csv", "text/csv",
                               key="gap_dl_sig")

    with tab_watch:
        if watch.empty:
            st.info("沒有符合日線條件的股票。")
        else:
            only_next = st.checkbox("只看下一交易日仍適用的", True, key="gap_only_next")
            wv = watch[watch["下一交易日適用"] == "是"] if only_next else watch
            wv = wv.copy()
            wv.insert(3, "停損距離%", [_stop_pct(p, e) for p, e in zip(wv["收盤"], wv["首缺口下緣"])])
            st.caption(f"{len(wv)} 檔。依「距缺口緣%」由近到遠排序。這份清單只用日 K，盤前就能看。")
            event2 = st.dataframe(wv.drop(columns=["yahoo"]), hide_index=True, width="stretch",
                                  column_config={"停損距離%": st.column_config.NumberColumn(format="%.2f%%")},
                                  height=520, on_select="rerun", selection_mode="single-row", key="gap_watch_table")
            picked2 = event2.selection.rows if event2 is not None else []
            if picked2 and picked2[0] < len(wv):
                row = wv.iloc[picked2[0]]
                if st.button(f"在單檔研究打開 {row['代號']} {row['名稱']}", type="primary", key="gap_open_watch"):
                    _open_in_single(str(row["代號"]))
            st.download_button("下載日線候選 CSV", csv_bytes(watch), "scan_watchlist.csv", "text/csv",
                               key="gap_dl_watch")

    with tab_help:
        st.markdown(f"""
**兩張表的差別**

- **日線候選**：只看日 K。條件是前一交易日日線偏多，而且這段波段的首個向上缺口還沒回補。
  「下一交易日適用 = 是」的股票，就是下個交易日要盯盤的清單，盤前就能先看。
- **盤中訊號**：對日線候選抓 5 分 K，跑和單檔研究完全相同的判斷，列出每檔最新一天的狀態。

**燈號**（只描述型態走到哪一步，不預測漲跌）

| 燈號 | 意思 |
|---|---|
| 🟢 訊號成立 | 最新交易日「回檔轉強」：缺口守住、訊號後當日沒有回補 |
| 🟡 盯盤中 | 最新交易日「回檔待確認」：已跌破 09:30 基準，還沒連續站回 |
| ⚪ 未回檔 | 一直在基準上方、資料不足，或資料停在較早的交易日 |
| 🔴 失效 | 缺口已回補、訊號後當日回補，或日線已不是偏多 |

🟢 依 **綠燈評分** 由高到低排序，其他燈號依 **停損距離%** 由近到遠：現價跌到首缺口下緣（型態失效點）的幅度，
也就是缺口失守時大約的虧損。

**綠燈評分**（只給 🟢，0～100）

兩個因子在歷史綠燈樣本中的百分位，各占一半：

- **乖離MA20%**：訊號前一交易日收盤高於 20 日均線多少。越強勢的股票分數越高。
- **訊號距前波低點ATR倍數**：訊號價離日線前波低點有幾個 ATR。離得越遠分數越高。

等級：A 強（≥67）、B 中（34～66）、C 弱（≤33）。驗算：2026-10-01～12-24 共 59 個交易日、601 筆綠燈，
訊號價買進抱到隔日收盤，扣掉同一天所有綠燈的平均（去掉大盤漲跌）後：

| 等級 | 筆數 | 前半段 | 後半段 | 全部 | 原始平均 | 勝率 |
|---|---|---|---|---|---|---|
| A 強 | 191 | +0.62% | +0.28% | +0.45% | +0.29% | 48% |
| B 中 | 229 | +0.31% | +0.14% | +0.23% | +0.54% | 53% |
| C 弱 | 181 | −0.73% | −0.85% | −0.76% | −0.15% | 43% |

怎麼解讀：

- 前後兩段的排序方向一致，A 平均比 C 好約 1.2 個百分點，最明確的是 **C 弱通常較差**。
- 同一天 A 平均好過 C 的日子占 68%，但每日差異的 t 值只有 0.65，**統計上不顯著**。
- 不扣大盤時 B 的原始平均反而最高，所以分數適合用來**在同一天的綠燈之間排先後、優先剔除 C**，不是勝率預測。
- 這兩個因子是從 12 個候選因子中挑出前後兩段方向一致的，有事後挑選的成分；樣本只有約 60 天，
  距缺口緣、成交值、訊號時間、缺口大小等其他因子都沒有穩定效果。
- 分位表用均線 20 日校準；表單改成其他均線期數時，評分仍以 MA20 計算。

**今日狀態**

| 狀態 | 意思 |
|---|---|
| 回檔轉強 | 09:30 後跌破基準，缺口守住，再連續 {scan.get('confirm', 4)} 根收回基準上方。訊號成立 |
| 回檔待確認 | 已經跌破基準，還沒連續站回。盤中要繼續看的 |
| 尚未見回檔 | 一直在基準上方，還沒回檔 |
| 盤中已回補／此前已回補 | 缺口被吃掉，條件失效 |
| 盤中分 K 缺棒 | Yahoo 少了某根 K 棒（多半是那 5 分鐘沒成交），可勾選「補齊無成交的 5 分 K」 |
| 整理／偏空 | 日線已經不是偏多 |

**怎麼挑**

- **距缺口緣%**：最新價離缺口下緣多遠。數字小代表離支撐近、停損空間小；數字很大代表已經漲離缺口很遠。
- **近 N 日訊號數**：這個型態在同一檔反覆出現，代表盤中常在 09:30 附近來回震盪，訊號本身的分辨力較低。
- **訊號後當日缺口回補 = 是**：訊號後當天就跌回缺口，屬於失敗案例。

**資料限制**

- Yahoo 的台股盤中報價有延遲，盤中掃描看到的是幾分鐘前的狀態。
- 成交值門檻用的是證交所、櫃買中心公布的前一交易日資料。
- 13:30 那根是用日 K 收盤價補上的收盤集合競價。
- 這是型態篩選，不是買賣建議。進場前請在「單檔研究」看圖，並用「對照統計」確認這檔的歷史表現。
""")


# ---------------------------------------------------------------- 入口

def render_gap_cabin():
    st.header("🕳️ 首缺口回檔轉強艙")
    # 掃描頁按「在單檔研究打開」時先寫入 gap_jump，要在元件建立前處理
    if "gap_jump" in SS:
        SS["gap_page"] = PAGES[0]
        SS["gap_source"] = "Yahoo 下載"
        SS["gap_symbol"] = SS.pop("gap_jump")
    # 切頁時 Streamlit 會清掉沒顯示的元件狀態；重新指定一次就會保留
    for key in ("gap_source", "gap_symbol"):
        if key in SS:
            SS[key] = SS[key]
    SS.setdefault("gap_source", "Yahoo 下載")
    SS.setdefault("gap_symbol", "2330")

    page = st.radio("頁面", PAGES, horizontal=True, key="gap_page", label_visibility="collapsed")
    if page == PAGES[0]:
        _page_single()
    else:
        _page_scan()
