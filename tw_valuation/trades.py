"""當沖空方復盤。純函式、不連網。"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import Counter

import numpy as np
import pandas as pd

REQUIRED = ["日期", "代號", "進場時間", "進場價", "出場價", "股數"]
OPTIONAL = ["出場日期", "出場時間", "方向", "名稱", "族群", "手續費", "交易稅", "預設停損價",
            "持有期間最高價", "進場時均價", "族群漲跌幅", "逆勢", "進場理由"]
ALIASES = {
    "日期": ["交易日期", "成交日期", "進場日期", "date"], "代號": ["股票代號", "證券代號", "symbol", "ticker"],
    "名稱": ["股票名稱", "證券名稱", "name"], "進場時間": ["entry_time", "賣出時間"],
    "出場時間": ["exit_time", "回補時間"], "進場價": ["進場價格", "放空價", "賣出價", "entry_price"],
    "出場價": ["出場價格", "回補價", "買進價", "exit_price"], "股數": ["數量", "成交股數", "qty", "shares"],
    "方向": ["多空", "side"], "族群": ["產業", "標的族群", "sector"], "手續費": ["fee"],
    "交易稅": ["證交稅", "tax"], "預設停損價": ["停損價", "stop"], "進場理由": ["理由", "reason"],
    "進場時均價": ["均價", "vwap"], "持有期間最高價": ["最高價", "high"], "出場日期": ["回補日期", "exit_date"],
}
SLOTS = ["開盤30分 (09:00–09:30)", "早盤 (09:30–10:30)", "盤中 (10:30–12:00)", "尾段 (12:00–13:30)", "未知"]

MAX_MB, MAX_UNZIPPED_MB = 5, 50
MAX_ROWS, MAX_COLS, MAX_CELL = 20_000, 60, 500


class LogError(Exception):
    pass


def read_file(name: str, blob: bytes) -> pd.DataFrame:
    """讀上傳的日志。網站公開，所以大小、列數、欄數與單格長度都設上限，超過就拒收。"""
    if len(blob) > MAX_MB * 1024 * 1024:
        raise LogError(f"檔案超過 {MAX_MB} MB。")
    if blob[:4] == b"PK\x03\x04":            # 依內容判斷 Excel，不信任副檔名
        rows = _excel_rows(blob)
    else:
        rows = _csv_rows(blob)
    out = []
    # 空白列也要計數：Excel 只要在第一百萬列放一格，前面的空列就會逐列補出來
    for n, row in enumerate(rows):
        if n > MAX_ROWS:
            raise LogError(f"日志超過 {MAX_ROWS:,} 列（含空白列），請刪除多餘的列或分段上傳。")
        if len(row) > MAX_COLS:
            raise LogError(f"日志超過 {MAX_COLS} 欄，請用範本的欄位。")
        if any(isinstance(c, str) and len(c) > MAX_CELL for c in row):
            raise LogError(f"有儲存格超過 {MAX_CELL} 個字，請縮短。")
        cells = [None if c is None or (isinstance(c, str) and not c.strip()) else c for c in row]
        if any(c is not None for c in cells):
            out.append(cells)
    if len(out) < 2:
        raise LogError("檔案沒有交易資料。")
    head = [str(c).strip() if c is not None else f"_空欄{i}" for i, c in enumerate(out[0])]
    dup = [c for c, n in Counter(head).items() if n > 1]
    if dup:
        raise LogError("欄名重複：" + "、".join(dup))
    body = [(r + [None] * len(head))[:len(head)] for r in out[1:]]
    return pd.DataFrame(body, columns=head, dtype=object)


def _csv_rows(blob: bytes):
    for enc in ("utf-8-sig", "cp950"):
        try:
            text = blob.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise LogError("無法辨識檔案編碼，請另存為 UTF-8 的 CSV 或 Excel。")
    try:
        yield from csv.reader(io.StringIO(text, newline=""))
    except csv.Error as e:
        raise LogError(f"CSV 格式有誤（{e}）。") from e


def _excel_rows(blob: bytes):
    """唯讀逐列讀第一張工作表，並先查解壓後大小，擋壓縮炸彈。"""
    from openpyxl import load_workbook
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED_MB * 1024 * 1024:
                raise LogError(f"Excel 解壓後超過 {MAX_UNZIPPED_MB} MB，請改存成 CSV。")
        wb = load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
    except LogError:
        raise
    except Exception as e:  # 壞檔、不是 Excel 的 zip
        raise LogError("不是有效的 Excel 檔。") from e
    try:
        ws = wb.worksheets[0]
        ws.reset_dimensions()  # 不信任檔案宣告的範圍
        yield from ws.iter_rows(values_only=True)
    finally:
        wb.close()


def _date(x):
    """接受 2026-12-28、2026/12/28、20261228、民國 115/12/28、1151228。"""
    if x is None or (not isinstance(x, str) and pd.isna(x)):
        return pd.NaT
    s = str(x).strip().removesuffix(".0")
    m = re.fullmatch(r"(\d{2,3})[/-](\d{1,2})[/-](\d{1,2})", s) or re.fullmatch(r"(\d{3})(\d{2})(\d{2})", s)
    if m:
        s = f"{int(m[1]) + 1911}-{m[2]}-{m[3]}"
    return pd.to_datetime(s, errors="coerce")


def _minutes(x):
    """時間轉成當日分鐘數。接受 9:05、09:05:30、datetime.time。"""
    m = re.search(r"(\d{1,2}):(\d{2})", str(x))
    return int(m[1]) * 60 + int(m[2]) if m else np.nan


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(r"[,%＄$\s]", "", regex=True), errors="coerce")


def _slot(m):
    if pd.isna(m):
        return SLOTS[4]
    return SLOTS[0] if m < 570 else SLOTS[1] if m < 630 else SLOTS[2] if m < 720 else SLOTS[3]


def prepare(raw: pd.DataFrame, fee_rate=0.001425, fee_discount=1.0, tax_rate=0.0015, tolerance=0.003):
    """標準化並計算每筆損益。回傳 (空單表, 提醒清單)。

    缺手續費或交易稅的列會用費率估算。交易稅只在賣出時課徵，空單的賣出就是進場。
    """
    df, warn = raw.copy(), []
    df.columns = [str(c).strip() for c in df.columns]
    lower = {c.lower(): c for c in df.columns}
    for std, alts in ALIASES.items():
        if std not in df.columns:
            hit = next((lower[a.lower()] for a in alts if a.lower() in lower), None)
            if hit:
                df = df.rename(columns={hit: std})
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise LogError("缺少必要欄位：" + "、".join(missing))
    for c in OPTIONAL:
        if c not in df.columns:
            df[c] = None
    df = df[REQUIRED + OPTIONAL].dropna(how="all").reset_index(drop=True)

    df["日期"] = pd.to_datetime(df["日期"].map(_date))
    df["出場日期"] = pd.to_datetime(df["出場日期"].map(_date)).fillna(df["日期"])
    for c in ["進場價", "出場價", "股數", "手續費", "交易稅", "預設停損價", "持有期間最高價", "進場時均價", "族群漲跌幅"]:
        df[c] = _num(df[c])
    df["代號"] = df["代號"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    for c in ("名稱", "進場理由"):
        df[c] = df[c].where(df[c].notna(), "").astype(str).str.strip()
    df["族群"] = df["族群"].where(df["族群"].notna(), "未分類").astype(str).str.strip().replace("", "未分類")

    bad = df["日期"].isna() | ~(df["進場價"] > 0) | ~(df["出場價"] > 0) | ~(df["股數"] > 0)
    if bad.any():
        rows = "、".join(str(i + 2) for i in df.index[bad][:10])
        warn.append(f"{int(bad.sum())} 筆因日期、價格或股數無法判讀而略過（檔案第 {rows} 列）。")
    df = df[~bad]

    is_long = df["方向"].astype(str).str.strip().str.lower().isin(["多", "做多", "多單", "long", "buy", "買"])
    if is_long.any():
        warn.append(f"已排除 {int(is_long.sum())} 筆多單，本頁只統計空方。")
    if df["方向"].isna().any():
        warn.append("部分交易沒有填「方向」，視為空單。")
    df = df[~is_long].copy()
    if df.empty:
        raise LogError("沒有可分析的空單。")

    sell, buy = df["進場價"] * df["股數"], df["出場價"] * df["股數"]
    est = df["手續費"].isna() | df["交易稅"].isna()
    if est.any():
        warn.append(f"{int(est.sum())} 筆缺手續費或交易稅，已用「費用與停損規則」的費率估算（未計每筆最低手續費）。")
    df["手續費"] = df["手續費"].fillna((sell + buy) * fee_rate * fee_discount)
    df["交易稅"] = df["交易稅"].fillna(sell * tax_rate)
    df["淨損益"] = sell - buy - df["手續費"] - df["交易稅"]
    df["報酬率"] = df["淨損益"] / sell

    df["_in"], df["_out"] = df["進場時間"].map(_minutes), df["出場時間"].map(_minutes)
    df["時段"] = df["_in"].map(_slot)
    df["留倉"] = df["出場日期"] > df["日期"]

    # 停損：空單的停損價在進場價之上才有效
    stop = df["預設停損價"]
    df["有設停損"] = stop > df["進場價"]
    if (stop.notna() & ~df["有設停損"]).any():
        warn.append("有停損價低於或等於進場價，對空單無效，視為未設停損。")
    worst = df[["持有期間最高價", "出場價"]].max(axis=1)
    df["觸及停損"] = df["有設停損"] & (worst >= stop)
    df["依停損出場"] = df["觸及停損"] & (df["出場價"] <= stop * (1 + tolerance)) & ~df["留倉"]

    df["逆勢單"] = _contrarian(df)
    return df.sort_values(["出場日期", "_out", "日期", "_in"], na_position="last").reset_index(drop=True), warn


def _contrarian(df: pd.DataFrame) -> pd.Series:
    """優先採用自己填的「逆勢」；沒填才用「進場價高於均價且族群上漲」推定；都沒有則未知。"""
    yes, no = ["是", "y", "yes", "1", "1.0", "true", "逆勢"], ["否", "n", "no", "0", "0.0", "false", "順勢"]
    said = df["逆勢"].astype(str).str.strip().str.lower()
    known = df["進場時均價"].notna() & df["族群漲跌幅"].notna()
    auto = (df["進場價"] > df["進場時均價"]) & (df["族群漲跌幅"] > 0)
    out = pd.Series([None] * len(df), index=df.index, dtype=object)
    out[known] = auto[known]
    out[said.isin(yes)] = True
    out[said.isin(no)] = False
    return out


def max_losing_streak(pnl) -> int:
    best = run = 0
    for x in pnl:
        run = run + 1 if x < 0 else 0
        best = max(best, run)
    return best


def summary(df: pd.DataFrame) -> dict:
    win, loss = df.loc[df["淨損益"] > 0, "淨損益"], df.loc[df["淨損益"] < 0, "淨損益"]
    n, hit = len(df), int(df["觸及停損"].sum())
    known = df["逆勢單"].notna()
    avg_w, avg_l = (win.mean() if len(win) else None), (loss.mean() if len(loss) else None)
    return {
        "筆數": n, "淨損益": df["淨損益"].sum(), "勝率": len(win) / n if n else None,
        "平均獲利": avg_w, "平均虧損": avg_l,
        "盈虧比": avg_w / abs(avg_l) if avg_w is not None and avg_l is not None else None,
        "期望值": df["淨損益"].mean() if n else None,
        "最大連續虧損": max_losing_streak(df["淨損益"]),
        "停損設定率": df["有設停損"].mean() if n else None,
        "觸及停損筆數": hit, "停損執行率": df["依停損出場"].sum() / hit if hit else None,
        "逆勢可判定筆數": int(known.sum()),
        "逆勢空單占比": df.loc[known, "逆勢單"].astype(bool).mean() if known.any() else None,
        "留倉筆數": int(df["留倉"].sum()),
    }


def by_group(df: pd.DataFrame, col: str) -> pd.DataFrame:
    cols = ["筆數", "淨損益", "勝率", "平均獲利", "平均虧損", "盈虧比", "最大連續虧損", "停損執行率", "逆勢空單占比"]
    rows = {k: {c: summary(g)[c] for c in cols} for k, g in df.groupby(col, sort=False)}
    out = pd.DataFrame(rows).T.rename_axis(col).reset_index()
    if col == "時段":
        return out.sort_values(col, key=lambda s: s.map(SLOTS.index)).reset_index(drop=True)
    return out.sort_values("淨損益").reset_index(drop=True)


def discipline(df: pd.DataFrame) -> pd.DataFrame:
    """三種紀律問題各自花了多少錢。同一筆可能同時屬於多類，不能相加。"""
    late = df["觸及停損"] & ~df["依停損出場"]
    contra = df["逆勢單"].map(lambda x: x is True or x is np.True_)
    rows = [("逆勢空強勢主題", contra), ("停損慢半拍", late), ("短線空單凹成留倉", df["留倉"]),
            ("沒有設停損", ~df["有設停損"])]
    return pd.DataFrame([{"問題": k, "筆數": int(m.sum()), "這些交易的淨損益": df.loc[m, "淨損益"].sum(),
                          "勝率": (df.loc[m, "淨損益"] > 0).mean() if m.any() else None} for k, m in rows])


def _grams(s: str) -> Counter:
    s = re.sub(r"[\W_]+", "", s.lower())
    return Counter(s[i:i + 2] for i in range(len(s) - 1))


def text_similarity(a: str, b: str) -> float:
    x, y = _grams(a), _grams(b)
    if not x or not y:
        return 0.0
    return sum(x[k] * y[k] for k in x) / (sum(v * v for v in x.values()) * sum(v * v for v in y.values())) ** .5


def similar_losses(df: pd.DataFrame, reason: str, sector: str, slot: str, contrarian: bool,
                   today, days: int = 30, top: int = 3) -> pd.DataFrame:
    """找近期虧損交易中最像的幾筆。權重：理由文字 60%、族群 15%、時段 10%、逆勢 15%。"""
    since = pd.Timestamp(today) - pd.Timedelta(days=days)
    d = df[(df["淨損益"] < 0) & (df["日期"] >= since) & (df["日期"] <= pd.Timestamp(today))].copy()
    if d.empty:
        return d.assign(相似度=pd.Series(dtype=float))
    d["相似度"] = (d["進場理由"].map(lambda r: text_similarity(reason, r)) * .60
                 + (d["族群"] == sector) * .15 + (d["時段"] == slot) * .10
                 + d["逆勢單"].map(lambda x: contrarian and bool(x)) * .15)
    return d.sort_values("相似度", ascending=False).head(top)


def demo(end, n: int = 48) -> pd.DataFrame:
    """隨機產生的示範日志，不是真實交易。固定亂數種子，每次結果相同。"""
    rng = np.random.default_rng(7)
    days = pd.bdate_range(end=end, periods=30)
    stocks = [("示範A", "半導體", 100), ("示範B", "AI伺服器", 250), ("示範C", "航運", 60), ("示範D", "生技", 45)]
    why = ["開高走低跌破均價線", "漲多乖離過大猜高點", "反彈不過前高量縮", "族群轉弱領跌", "爆量長上影線"]
    rows = []
    for i in range(n):
        name, sector, base = stocks[rng.integers(4)]
        k = int(rng.integers(5))
        contra = k == 1
        entry = round(base * (1 + rng.normal(0, .03)), 1)
        stop = round(entry * 1.015, 1)
        move = rng.normal(.008 if contra else -.003, .02)
        high = entry * (1 + max(move, 0) + abs(rng.normal(0, .004)))
        exit_ = entry * (1 + move)
        if high >= stop and rng.random() < .55:
            exit_ = stop
        t = int(rng.choice([545, 560, 590, 615, 660, 700, 740]))
        out = min(t + int(rng.integers(5, 90)), 805)
        d = days[int(i * len(days) / n)]
        held = move > .02 and rng.random() < .4
        rows.append({"日期": d.strftime("%Y-%m-%d"),
                     "出場日期": (d + pd.offsets.BDay(int(held))).strftime("%Y-%m-%d"), "代號": f"DEMO{name[-1]}", "名稱": name, "方向": "空",
                     "進場時間": f"{t // 60:02d}:{t % 60:02d}", "出場時間": f"{out // 60:02d}:{out % 60:02d}",
                     "進場價": entry, "出場價": round(exit_, 1), "股數": 1000, "族群": sector,
                     "預設停損價": stop if rng.random() < .85 else None,
                     "持有期間最高價": round(max(high, exit_), 1),
                     "逆勢": "是" if contra else "否", "進場理由": why[k]})
    return pd.DataFrame(rows)


def template_csv() -> bytes:
    cols = ["日期", "出場日期", "代號", "名稱", "方向", "進場時間", "出場時間", "進場價", "出場價", "股數", "族群",
            "手續費", "交易稅", "預設停損價", "持有期間最高價", "進場時均價", "族群漲跌幅", "逆勢", "進場理由"]
    return pd.DataFrame(columns=cols).to_csv(index=False).encode("utf-8-sig")
