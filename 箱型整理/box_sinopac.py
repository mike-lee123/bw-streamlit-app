"""永豐 Shioaji：登入、解析代號、下載 1 分 K（含成交量），再合成 5/15/60 分 K 或日 K。

只讀行情，不下單；登入不需要憑證（CA）。金鑰由呼叫端放在 session，本模組不儲存。
改寫自 13MA 專案的 sinopac_data.py，差別：多抓成交量、不依賴 ma13_system。
代號寫法：股票／ETF 2330、0050；指數 TSE001、OTC101；期貨 TXFR1、MXFR1（近月連續）。
"""
import datetime as dt
import time
from typing import Callable, List, Optional

import pandas as pd

LOADED_AT = time.time()  # 給 box_reload.refresh_local_modules() 判斷檔案是否改過

DAY_SESSION = (dt.time(8, 45), dt.time(13, 45))  # 期貨日盤；股票 9:00–13:30 也落在其中

SJ_INTERVALS = {  # 顯示名稱: (分鐘數，0 代表日 K, 預設天數)
    "日K": (0, 365),
    "60分K": (60, 120),
    "15分K": (15, 60),
    "5分K": (5, 30),
}


# ---------------------------------------------------------------- 登入 ----
def login(api_key: str, secret_key: str, simulation: bool = False):
    import shioaji as sj

    api = sj.Shioaji(simulation=simulation)
    accounts = api.login(api_key=api_key.strip(), secret_key=secret_key.strip(),
                         subscribe_trade=False)
    wait_contracts(api)
    return api, accounts


def logout(api) -> None:
    try:
        api.logout()
    except Exception:  # noqa: BLE001
        pass


def wait_contracts(api, timeout: float = 60.0) -> None:
    """確認合約表已下載完成（沒下載完時查代號會拿到空的或錯的物件）。"""
    def status():
        return str(getattr(api.Contracts, "status", "")).split(".")[-1]

    if status() != "Fetched":
        try:
            api.fetch_contracts(contract_download=True)
        except Exception:  # noqa: BLE001
            pass
    start = time.time()
    while status() not in ("Fetched", "") and time.time() - start < timeout:
        time.sleep(0.5)


def account_lines(accounts) -> List[str]:
    """帳號只顯示類別與末 4 碼。"""
    lines = []
    for account in accounts or []:
        kind = type(account).__name__.replace("Account", "") or "帳戶"
        account_id = str(getattr(account, "account_id", ""))
        lines.append("{}　***{}".format(kind, account_id[-4:]) if account_id else kind)
    return lines


def usage_text(api) -> str:
    try:
        usage = api.usage()
        used, limit = getattr(usage, "bytes", None), getattr(usage, "limit_bytes", None)
        if used is not None and limit:
            return "今日流量 {:,.1f} / {:,.0f} MB（{:.0%}）".format(used / 1e6, limit / 1e6, used / limit)
        return str(usage)
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------- 合約 ----
def _is_contract(obj) -> bool:
    """只接受單一合約，排除合約群組（Contracts.Indexs.TSE 這種）。"""
    if obj is None:
        return False
    try:
        import shioaji as sj
        kinds = tuple(t for t in (getattr(sj, n, None) for n in
                                  ("BaseContract", "Contract", "Stock", "Future", "Option", "Index",
                                   "ComboContract", "StockInfo", "IndexInfo", "FuturesInfo",
                                   "OptionInfo", "WarrantInfo"))
                      if isinstance(t, type))
        if kinds and isinstance(obj, kinds):
            return True
    except Exception:  # noqa: BLE001
        pass
    return bool(getattr(obj, "code", None)) and bool(getattr(obj, "security_type", None))


def resolve_contract(api, code: str):
    """指數 TSE/OTC 開頭、期貨（TXFR1…）、其餘當股票／ETF。"""
    code = code.strip().upper().split(".")[0]  # 2330.TW → 2330
    wait_contracts(api, timeout=30)
    contracts = api.Contracts
    tries = []
    is_index = code[:3] in ("TSE", "OTC") and code[3:].isdigit()
    if is_index:
        tries += [lambda: getattr(contracts.Indexs, code[:3])[code[3:]],
                  lambda: getattr(contracts.Indexs, code[:3])[code]]
    tries.append(lambda: contracts.Stocks[code])
    if not code.isdigit():
        tries += [lambda: contracts.Futures[code],
                  lambda: getattr(contracts.Futures, code[:3])[code]]
    for attempt in tries:
        try:
            contract = attempt()
        except Exception:  # noqa: BLE001
            continue
        if _is_contract(contract):
            return contract
    if is_index:  # 合約表找不到時直接指定（kbars 接受 BaseContract）
        import shioaji as sj
        return sj.BaseContract(security_type="IND", exchange=code[:3], code=code[3:])
    raise ValueError("找不到商品代號 {}。股票如 2330；指數如 TSE001；期貨如 TXFR1".format(code))


def is_futures_code(code: str) -> bool:
    code = code.strip().upper()
    return bool(code) and not code.isdigit() and code[:3] not in ("TSE", "OTC") \
        and not code.startswith("00")


# ---------------------------------------------------------------- K 線 ----
def fetch_minutes(api, code: str, start: dt.date, end: dt.date, chunk_days: int = 30,
                  progress: Optional[Callable[[float], None]] = None) -> pd.DataFrame:
    """分段下載 1 分 K，回傳欄位 date（K 棒開始時間）、open、high、low、close、volume。"""
    contract = resolve_contract(api, code)
    spans, cursor = [], start
    while cursor <= end:
        stop = min(cursor + dt.timedelta(days=chunk_days - 1), end)
        spans.append((cursor, stop))
        cursor = stop + dt.timedelta(days=1)
    frames = []
    for index, (first, last) in enumerate(spans):
        kbars = api.kbars(contract=contract, start=first.isoformat(), end=last.isoformat())
        part = pd.DataFrame({key: list(getattr(kbars, key))
                             for key in ("ts", "Open", "High", "Low", "Close", "Volume")})
        if len(part):
            frames.append(part)
        if progress:
            progress((index + 1) / len(spans))
    columns = ["date", "open", "high", "low", "close", "volume"]
    if not frames:
        return pd.DataFrame(columns=columns)
    data = pd.concat(frames).drop_duplicates("ts")
    data["date"] = pd.to_datetime(data.pop("ts"))
    data = data.rename(columns=str.lower).sort_values("date").reset_index(drop=True)
    data[["open", "high", "low", "close", "volume"]] = \
        data[["open", "high", "low", "close", "volume"]].astype(float)

    # Shioaji 的 ts 是 K 棒「結束」分鐘（第一根為 09:01／08:46）→ 改成開始時間
    times = data["date"].dt.time
    day_mask = (times >= DAY_SESSION[0]) & (times < DAY_SESSION[1])
    reference = data.loc[day_mask, "date"] if day_mask.any() else data["date"]
    first_minute = reference.groupby(reference.dt.date).min().dt.minute
    if len(first_minute) and (first_minute % 5 == 1).mean() > 0.5:
        data["date"] = data["date"] - pd.Timedelta(minutes=1)
    return data[columns]


def day_session_only(m1: pd.DataFrame) -> pd.DataFrame:
    times = m1["date"].dt.time
    return m1[(times >= DAY_SESSION[0]) & (times < DAY_SESSION[1])].reset_index(drop=True)


def to_interval(m1: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """1 分 K → N 分 K（每個交易時段從第一根起切）或日 K（minutes=0）。

    日 K 以「交易日」歸屬：夜盤 15:00～隔天 05:00 算到下一個交易日（時間 +9 小時後取日期）。
    """
    if m1.empty:
        return m1
    agg = {"date": "first", "open": "first", "high": "max", "low": "min",
           "close": "last", "volume": "sum"}
    if minutes == 0:
        trade_date = (m1["date"] + pd.Timedelta(hours=9)).dt.normalize()
        daily = m1.groupby(trade_date).agg(agg)
        daily["date"] = daily.index
        return daily.reset_index(drop=True)
    if minutes == 1:
        return m1.reset_index(drop=True)
    gap = m1["date"].diff() > pd.Timedelta(minutes=30)  # 間隔超過 30 分鐘 → 新時段
    session = gap.cumsum()
    session_start = m1.groupby(session)["date"].transform("min")
    bucket = ((m1["date"] - session_start).dt.total_seconds() // (minutes * 60)).astype(int)
    out = m1.groupby([session, bucket], sort=True).agg(agg)
    out["date"] = session_start.groupby([session, bucket]).first().to_numpy() + \
        pd.to_timedelta(out.index.get_level_values(1) * minutes, unit="m")
    return out.reset_index(drop=True)
