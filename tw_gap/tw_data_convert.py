"""
tw_data_convert.py
把行情整理成 tw_gap_reclaim_v2.py 要的 daily.csv 與 5min.csv。

兩種用法
1. 直接下載（yfinance）
   python .\tw_data_convert.py fetch 2330
   python .\tw_data_convert.py fetch ^TWII --daily-years 3
   Yahoo 的 5 分 K 只提供最近約 60 天。

2. 轉換自己匯出的檔案（CSV 或 Excel）
   python .\tw_data_convert.py file 匯出日K.csv --kind daily
   python .\tw_data_convert.py file 匯出1分K.xlsx --kind intraday
   會自動辨識中英文欄名、民國年、日期與時間分欄、Big5 編碼；
   1 分 K 或其他週期會合成 5 分 K。

輸出的 5 分 K 一律用「K 棒收盤時間」標記（第一根 09:05），
所以跑 tw_gap_reclaim_v2.py 時不用加 --time-label。
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, time
from pathlib import Path

import pandas as pd

TZ = "Asia/Taipei"
OPEN, LAST_BAR_OPEN = time(9, 0), time(13, 25)
STEP = pd.Timedelta(minutes=5)

ALIASES = {
    "date": ["date", "日期", "交易日期", "資料日期", "日"],
    "time": ["time", "時間", "成交時間", "時刻"],
    "datetime": ["datetime", "timestamp", "日期時間", "時間戳", "date time"],
    "open": ["open", "開盤", "開盤價", "開"],
    "high": ["high", "最高", "最高價", "高"],
    "low": ["low", "最低", "最低價", "低"],
    "close": ["close", "收盤", "收盤價", "收", "成交價", "成交", "price", "last"],
}


# ---------------------------------------------------------------- 共用

def clean_ohlc(df: pd.DataFrame) -> pd.DataFrame:
    df = df[["open", "high", "low", "close"]].apply(pd.to_numeric, errors="coerce")
    df = df.dropna()
    df = df[(df > 0).all(axis=1)]
    # 修正少數資料源高低價沒有涵蓋開收盤的情況
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    return df[~df.index.duplicated(keep="last")].sort_index()


def to_five_minutes(df: pd.DataFrame, label: str) -> pd.DataFrame:
    """df 的索引是台北時間的 K 棒時間；label 說明它標的是開盤還是收盤時間。"""
    idx = df.index
    if label == "close":
        idx = idx - infer_step(idx)
    df = df.set_axis(idx)
    keep = (df.index.time >= OPEN) & (df.index.time <= LAST_BAR_OPEN)
    df = df[keep]
    five = df.resample("5min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    five.index = five.index + STEP          # 改成收盤時間標記
    return five


def infer_step(idx: pd.DatetimeIndex) -> pd.Timedelta:
    gaps = pd.Series(idx).diff().dropna()
    gaps = gaps[gaps <= pd.Timedelta(minutes=60)]
    return gaps.mode().iloc[0] if not gaps.empty else STEP


def write_daily(df: pd.DataFrame, path: Path) -> None:
    out = df.copy()
    out.index = pd.Index([d.strftime("%Y-%m-%d") for d in out.index], name="date")
    out.round(4).to_csv(path, encoding="utf-8-sig")
    print(f"日 K  {len(out):>6} 根  {out.index[0]} ~ {out.index[-1]}  -> {path}")


def write_intraday(df: pd.DataFrame, path: Path) -> None:
    out = df.copy()
    out.index = pd.Index([t.strftime("%Y-%m-%d %H:%M:%S") for t in out.index], name="timestamp")
    out.round(4).to_csv(path, encoding="utf-8-sig")
    days = len({t[:10] for t in out.index})
    print(f"5分K {len(out):>6} 根  {days} 個交易日  {out.index[0]} ~ {out.index[-1]}  -> {path}")


# ---------------------------------------------------------------- yfinance

def yahoo_symbol(raw: str) -> list[str]:
    s = raw.strip().upper()
    if s.startswith("^") or "." in s:
        return [s]
    if s in ("TWII", "加權", "加權指數", "大盤"):
        return ["^TWII"]
    return [f"{s}.TW", f"{s}.TWO"]          # 先試上市，再試上櫃


def yf_download(symbol: str, **kw) -> pd.DataFrame:
    import yfinance as yf
    df = yf.Ticker(symbol).history(auto_adjust=False, actions=False, **kw)
    if df.empty:
        return df
    df = df.rename(columns=str.lower)
    idx = df.index
    idx = idx.tz_convert(TZ) if idx.tz is not None else idx.tz_localize(TZ)
    return df.set_axis(idx.tz_localize(None))


def drop_unfinished_today(daily: pd.DataFrame, intraday: pd.DataFrame | None, keep_today: bool = False):
    """下午 2 點前，今天的日 K 還沒收完，先拿掉以免被當成前一日。回傳 (日K, 分K, 是否有拿掉)。"""
    now = pd.Timestamp.now(tz=TZ).tz_localize(None)
    if keep_today or now.time() >= time(14, 0):
        return daily, intraday, False
    today = now.normalize()
    dropped = bool((daily.index >= today).any()
                   or (intraday is not None and (intraday.index >= today).any()))
    daily = daily[daily.index < today]
    if intraday is not None:
        intraday = intraday[intraday.index < today]
    return daily, intraday, dropped


def fill_close_auction(intraday: pd.DataFrame, daily: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Yahoo 沒有 13:25~13:30 收盤集合競價那一根，用日 K 收盤價補成 13:30 的單價 K 棒。"""
    added = []
    for day in sorted(set(intraday.index.normalize())):
        at = day + pd.Timedelta(hours=13, minutes=30)
        if at not in intraday.index and day in daily.index:
            px = daily.at[day, "close"]
            added.append(pd.DataFrame({"open": px, "high": px, "low": px, "close": px}, index=[at]))
    if added:
        intraday = pd.concat([intraday, *added]).sort_index()
    return intraday, len(added)


def fill_quiet_bars(five: pd.DataFrame) -> pd.DataFrame:
    """補上沒有成交而缺少的 5 分 K：用前一根收盤價做成平盤 K 棒。輸入為收盤時間標記。"""
    parts = []
    for day, part in five.groupby(five.index.normalize()):
        full = pd.date_range(day + pd.Timedelta(hours=9, minutes=5), part.index.max(), freq="5min")
        part = part.reindex(full)
        part["close"] = part["close"].ffill()
        for col in ("open", "high", "low"):
            part[col] = part[col].fillna(part["close"])
        parts.append(part.dropna())
    return pd.concat(parts) if parts else five


class ConvertError(ValueError):
    """轉換失敗，訊息可以直接顯示給使用者。"""


def fetch_frames(raw_symbol: str, daily_years: int = 2, intraday_days: int = 59,
                 keep_today: bool = False) -> tuple[str, pd.DataFrame, pd.DataFrame, list[str]]:
    """從 Yahoo 下載並整理。回傳 (Yahoo 代號, 日 K, 5 分 K, 說明訊息)。"""
    notes = []
    for symbol in yahoo_symbol(raw_symbol):
        daily = yf_download(symbol, period=f"{daily_years}y", interval="1d")
        if not daily.empty:
            break
    else:
        raise ConvertError(f"Yahoo 找不到 {raw_symbol}。上櫃股請試 {raw_symbol}.TWO，指數請用 ^TWII")

    daily = clean_ohlc(daily)
    daily.index = daily.index.normalize()
    intraday = yf_download(symbol, period=f"{intraday_days}d", interval="5m")
    if intraday.empty:
        raise ConvertError("下載不到 5 分 K。Yahoo 只保留最近約 60 天，請把天數調小再試")
    intraday = to_five_minutes(clean_ohlc(intraday), label="open")   # Yahoo 標開盤時間

    daily, intraday, dropped = drop_unfinished_today(daily, intraday, keep_today)
    if dropped:
        notes.append("盤中執行，已先排除今天尚未收完的 K 棒")
    intraday, filled = fill_close_auction(intraday, daily)
    if filled:
        notes.append(f"已用日 K 收盤價補上 {filled} 天的 13:30 收盤集合競價 K 棒")
    return symbol, daily, intraday, notes


def cmd_fetch(args) -> None:
    symbol, daily, intraday, notes = fetch_frames(
        args.symbol, args.daily_years, args.intraday_days, args.keep_today)
    print(f"代號 {symbol}")
    for note in notes:
        print(note)
    write_daily(daily, Path(args.daily_out))
    write_intraday(intraday, Path(args.intraday_out))
    tag = args.symbol.lstrip("^")
    print(f"\n下一步：python .\\tw_gap_reclaim_v2.py --daily {args.daily_out} "
          f"--intraday {args.intraday_out} --symbol {tag}")


# ---------------------------------------------------------------- 檔案轉換

def read_any(data: bytes, name: str, sheet=0) -> pd.DataFrame:
    from io import BytesIO, StringIO
    if Path(name).suffix.lower() in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(BytesIO(data), sheet_name=sheet, dtype=str)
    for enc in ("utf-8-sig", "cp950", "big5hkscs"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ConvertError(f"讀不懂 {name} 的編碼")
    lines = text.splitlines()
    # 跳過標題列之前的說明文字（例如證交所下載檔的第一行）
    start = next((i for i, line in enumerate(lines)
                  if sum(find_header(c) is not None for c in re.split(r"[,\t]", line)) >= 3), 0)
    sep = "\t" if lines[start].count("\t") > lines[start].count(",") else ","
    return pd.read_csv(StringIO("\n".join(lines[start:])), sep=sep, dtype=str, thousands=",")


def find_header(name) -> str | None:
    key = re.sub(r"[\s\"'()（）\[\]]", "", str(name)).lower()
    for field, names in ALIASES.items():
        if key in [n.replace(" ", "").lower() for n in names]:
            return field
    return None


def parse_date(s: str) -> str:
    s = str(s).strip().replace("年", "/").replace("月", "/").replace("日", "")
    m = re.match(r"^(\d{2,3})[/\-.](\d{1,2})[/\-.](\d{1,2})(.*)$", s)   # 民國年
    if m and len(m.group(1)) <= 3 and int(m.group(1)) < 1000:
        s = f"{int(m.group(1)) + 1911}-{m.group(2)}-{m.group(3)}{m.group(4)}"
    if re.fullmatch(r"\d{8}", s):
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s


def convert_bytes(data: bytes, name: str, kind: str = "auto", time_label: str = "auto",
                  sheet=0) -> tuple[str, pd.DataFrame, dict]:
    """轉換一個匯出檔。回傳 (daily 或 intraday, 整理後的 K 棒, 欄位對應, 採用的時間標記)。"""
    raw = read_any(data, name, sheet)
    raw.columns = [str(c).strip() for c in raw.columns]
    mapping = {}
    for col in raw.columns:
        field = find_header(col)
        if field and field not in mapping.values():
            mapping[col] = field
    df = raw.rename(columns=mapping)

    if "close" not in df:
        raise ConvertError(f"{name} 找不到收盤價欄位。檔案欄名是：{list(raw.columns)}")
    for f in ("open", "high", "low"):          # 只有成交價的逐筆資料
        if f not in df:
            df[f] = df["close"]
    for f in ("open", "high", "low", "close"):
        df[f] = df[f].astype(str).str.replace(",", "").str.strip()

    if "datetime" in df:
        stamp = df["datetime"].map(parse_date)
    elif "date" in df and "time" in df:
        stamp = df["date"].map(parse_date) + " " + df["time"].astype(str).str.strip()
    elif "date" in df:
        stamp = df["date"].map(parse_date)
    else:
        raise ConvertError(f"{name} 找不到日期欄位。檔案欄名是：{list(raw.columns)}")
    idx = pd.to_datetime(stamp, errors="coerce")
    if getattr(idx.dt, "tz", None) is not None:
        idx = idx.dt.tz_convert(TZ).dt.tz_localize(None)
    df.index = pd.DatetimeIndex(idx)
    df = df[df.index.notna()]
    if df.empty:
        raise ConvertError(f"{name} 讀不到任何有效日期")

    if kind == "auto":
        kind = "intraday" if (df.index.normalize() != df.index).any() else "daily"
    df = clean_ohlc(df)
    if kind == "daily":
        df.index = df.index.normalize()
        time_label = None
    else:
        if time_label == "auto":       # 有 09:00 的 K 棒就是開盤時間標記
            time_label = "open" if (df.index.time == OPEN).any() else "close"
        df = to_five_minutes(df, label=time_label)
    if df.empty:
        raise ConvertError(f"{name} 轉換後沒有普通盤 K 棒，請確認時間標記與檔案內容")
    return kind, df, mapping, time_label


def cmd_file(args) -> None:
    path = Path(args.path)
    kind, df, mapping, label = convert_bytes(path.read_bytes(), path.name, args.kind, args.time_label, args.sheet)
    print("欄位對應：" + "，".join(f"{k}→{v}" for k, v in mapping.items()))
    if label:
        print("時間標記：" + ("開盤時間" if label == "open" else "收盤時間"))
    if kind == "daily":
        write_daily(df, Path(args.out or "daily.csv"))
    else:
        write_intraday(df, Path(args.out or "5min.csv"))


# ---------------------------------------------------------------- main

def main() -> None:
    p = argparse.ArgumentParser(description="整理行情給 tw_gap_reclaim_v2.py 使用")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="從 Yahoo 下載日 K 與 5 分 K")
    f.add_argument("symbol", help="例如 2330、6488、^TWII")
    f.add_argument("--daily-years", type=int, default=2, help="日 K 年數，預設 2")
    f.add_argument("--intraday-days", type=int, default=59, help="5 分 K 天數，最多約 59")
    f.add_argument("--daily-out", default="daily.csv")
    f.add_argument("--intraday-out", default="5min.csv")
    f.add_argument("--keep-today", action="store_true", help="盤中也保留今天未收完的 K 棒")
    f.set_defaults(func=cmd_fetch)

    c = sub.add_parser("file", help="轉換自己匯出的 CSV / Excel")
    c.add_argument("path")
    c.add_argument("--kind", choices=("auto", "daily", "intraday"), default="auto")
    c.add_argument("--time-label", choices=("auto", "open", "close"), default="auto",
                   help="原始分 K 標的是開盤或收盤時間，預設 auto（有 09:00 就當開盤時間）")
    c.add_argument("--sheet", default=0, help="Excel 工作表名稱或序號")
    c.add_argument("--rename", nargs="*", default=[], help="自訂欄名對應，例如 交易日=date 成交=close")
    c.add_argument("--out", help="輸出檔名，預設 daily.csv 或 5min.csv")
    c.set_defaults(func=cmd_file)

    args = p.parse_args()
    for pair in getattr(args, "rename", []):
        k, _, v = pair.partition("=")
        ALIASES.setdefault(v.strip(), []).insert(0, k.strip())
    try:
        args.func(args)
    except ConvertError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
