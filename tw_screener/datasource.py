"""資料抓取：全部是免費公開來源，結果快取在 cache/ 資料夾。

來源
- 月營收：公開資訊觀測站彙總表（上市 sii／上櫃 otc）
- 毛利率：公開資訊觀測站「營益分析」彙總表（累計數，程式換算成單季）
- 三大法人：證交所 T86、櫃買中心三大法人日報
- 千張大戶：集保結算所開放資料（最新一週，全市場）＋集保查詢頁（個股歷史週）
- ROE、營業現金流、股價、配息、產業別：FinMind API（免費版每小時約 300 次；
  設定環境變數 FINMIND_TOKEN 可提高到 600 次）
- ETF 規模、單位數變化、折溢價：證交所基本市況報導站 all_etf.txt
- 當日成交量：證交所、櫃買中心 OpenAPI
"""
import datetime as dt
import io
import os
import re
import time
from pathlib import Path

import pandas as pd
import requests

BASE = Path(__file__).parent
CACHE = BASE / "cache"
CACHE.mkdir(exist_ok=True)
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (tw-screener)"})
FINMIND = "https://api.finmindtrade.com/api/v4/data"
MOPS = "https://mopsov.twse.com.tw"
finmind_calls = 0
FINMIND_TOKEN = None  # 儀表板側欄填入；沒填時讀環境變數 FINMIND_TOKEN


LOG_HOOK = None  # 儀表板可設定成把進度顯示在畫面上


def log(msg):
    print(msg, flush=True)
    if LOG_HOOK:
        LOG_HOOK(msg)


def _req(method, url, tries=3, **kw):
    for i in range(tries):
        try:
            r = S.request(method, url, timeout=60, **kw)
            r.raise_for_status()
            return r
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def cached(key, fetch, max_age_h=12):
    """同一份資料 max_age_h 小時內不重抓。
    快取用 pickle，只讀本程式自己寫進 cache/ 的檔案；不要放入別人給的 .pkl。"""
    p = CACHE / f"{key}.pkl"
    if p.exists() and time.time() - p.stat().st_mtime < max_age_h * 3600:
        return pd.read_pickle(p)
    df = fetch()
    df.to_pickle(p)
    return df


def num(s):
    return pd.to_numeric(pd.Series(s).astype(str).str.replace(",", "").str.strip(), errors="coerce")


def is_stock_code(code):
    return bool(re.fullmatch(r"\d{4}", str(code).strip()))


# ---------------------------------------------------------------- FinMind
def finmind(dataset, data_id=None, start=None):
    global finmind_calls
    params = {"dataset": dataset}
    if data_id:
        params["data_id"] = data_id
    if start:
        params["start_date"] = start
    headers = {}
    token = FINMIND_TOKEN or os.environ.get("FINMIND_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    finmind_calls += 1
    r = _req("GET", FINMIND, params=params, headers=headers)
    js = r.json()
    if js.get("status") != 200:
        raise RuntimeError(f"FinMind {dataset} {data_id}: {js.get('msg')}")
    return pd.DataFrame(js["data"])


def stock_info():
    def fetch():
        df = finmind("TaiwanStockInfo")
        g = df.groupby("stock_id").agg(
            name=("stock_name", "first"),
            market=("type", "first"),
            industry=("industry_category", lambda x: "、".join(sorted(set(x)))),
        ).reset_index()
        return g
    return cached("stock_info", fetch, 24 * 7)


def yahoo_symbol(code):
    """台股代號轉 Yahoo 代號：上市 .TW、上櫃 .TWO。"""
    info = stock_info().set_index("stock_id")
    market = str(info["market"].get(code, "twse"))
    return f"{code}.TWO" if market == "tpex" else f"{code}.TW"


def _yahoo_history(code, years, adjust):
    import yfinance as yf
    h = yf.Ticker(yahoo_symbol(code)).history(period=f"{years}y", auto_adjust=adjust)
    if h.empty:
        return pd.DataFrame()
    h = h.reset_index()
    h["date"] = pd.to_datetime(h["Date"]).dt.tz_localize(None).dt.normalize()
    h = h.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})
    now = dt.datetime.now()
    if now.time() < dt.time(14, 30):  # 收盤資料約 14:30 後才完整；之前今天這根交給即時報價
        h = h[h["date"] < pd.Timestamp(now.date())]
    return h[["date", "open", "high", "low", "close", "volume"]]


def price_history(code, years, source=None, adjust=None):
    """日 K（成交量單位：股）。source：finmind 或 yahoo；adjust：Yahoo 是否用還原股價。"""
    from .config import CFG
    source = source or CFG.get("price_source", "finmind")
    adjust = CFG.get("yahoo_adjust", True) if adjust is None else adjust
    start = (dt.date.today() - dt.timedelta(days=365 * years + 30)).isoformat()

    def fetch_finmind():
        df = finmind("TaiwanStockPrice", code, start)
        if df.empty:
            return df
        df = df.rename(columns={"max": "high", "min": "low", "Trading_Volume": "volume"})
        df["date"] = pd.to_datetime(df["date"])
        return df[["date", "open", "high", "low", "close", "volume"]]

    if source == "yahoo":
        closed = dt.datetime.now().time() >= dt.time(14, 30)  # 收盤前後分開快取，收盤後才會納入今天
        return cached(f"pxy{'a' if adjust else ''}{'c' if closed else ''}_{code}",
                      lambda: _yahoo_history(code, years, adjust), 6)
    return cached(f"px_{code}", fetch_finmind, 12)


def financials(code):
    start = (dt.date.today() - dt.timedelta(days=800)).isoformat()
    out = {}
    for ds in ("TaiwanStockFinancialStatements", "TaiwanStockBalanceSheet", "TaiwanStockCashFlowsStatement"):
        out[ds] = cached(f"{ds}_{code}", lambda ds=ds: finmind(ds, code, start), 24 * 3)
    return out


def dividends(code):
    start = (dt.date.today() - dt.timedelta(days=800)).isoformat()
    return cached(f"div_{code}", lambda: finmind("TaiwanStockDividend", code, start), 24 * 3)


# ---------------------------------------------------------------- 月營收
def _month_back(d, k):
    y, m = d.year, d.month - k
    while m <= 0:
        y, m = y - 1, m + 12
    return y, m


def _revenue_month(y, m):
    def fetch():
        frames = []
        for mkt in ("sii", "otc"):
            for suffix in ("0", "1"):  # 0 = 國內公司，1 = 外國公司（KY）
                url = f"{MOPS}/nas/t21/{mkt}/t21sc03_{y - 1911}_{m}_{suffix}.html"
                try:
                    r = _req("GET", url, tries=2)
                except Exception:
                    continue
                html = r.content.decode("cp950", errors="ignore")
                try:
                    tbs = pd.read_html(io.StringIO(html))
                except ValueError:
                    continue
                for t in tbs:
                    if t.shape[1] < 10:
                        continue
                    t = t.iloc[:, :7].copy()
                    t.columns = ["code", "name", "rev", "rev_prev", "rev_ly", "mom", "yoy"]
                    frames.append(t)
                time.sleep(0.5)
        if not frames:
            return pd.DataFrame()
        df = pd.concat(frames)
        df["code"] = df["code"].astype(str).str.strip()
        df = df[df["code"].map(is_stock_code)].copy()
        for c in ["rev", "rev_prev", "rev_ly", "mom", "yoy"]:
            df[c] = num(df[c]).values
        df["ym"] = f"{y}-{m:02d}"
        return df.drop_duplicates("code")
    return cached(f"rev_{y}_{m:02d}", fetch, 24 * 30)


def monthly_revenue(n_months):
    """回傳最近 n 個已公布月份（每月 10 日前公布上個月）。"""
    today = dt.date.today()
    got = []
    k = 1
    while len(got) < n_months and k < n_months + 4:
        y, m = _month_back(today, k)
        df = _revenue_month(y, m)
        if len(df) > 500:
            got.append(df)
        else:
            (CACHE / f"rev_{y}_{m:02d}.pkl").unlink(missing_ok=True)  # 還沒公布，不要快取空表
        k += 1
    return pd.concat(got) if got else pd.DataFrame()


# ---------------------------------------------------------------- 毛利率（單季）
def _quarter_back(y, q, k):
    idx = y * 4 + (q - 1) - k
    return idx // 4, idx % 4 + 1


def _gm_cum(y, q):
    """營益分析是當年累計數：回傳 code, 累計營收(百萬), 累計毛利率。"""
    def fetch():
        frames = []
        for typek in ("sii", "otc"):
            r = _req("POST", f"{MOPS}/mops/web/ajax_t163sb06", data={
                "encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1, "isQuery": "Y",
                "TYPEK": typek, "year": str(y - 1911), "season": f"{q:02d}"})
            try:
                tbs = pd.read_html(io.StringIO(r.text))
            except ValueError:
                continue
            for t in tbs:
                if t.shape[1] < 7:
                    continue
                t = t.iloc[:, :4].copy()
                t.columns = ["code", "name", "rev_cum", "gm_cum"]
                frames.append(t)
            time.sleep(1.5)
        if not frames:
            return pd.DataFrame()
        df = pd.concat(frames)
        df["code"] = df["code"].astype(str).str.strip()
        df = df[df["code"].map(is_stock_code)].copy()
        df["rev_cum"] = num(df["rev_cum"]).values
        df["gm_cum"] = num(df["gm_cum"]).values
        return df.drop_duplicates("code")[["code", "rev_cum", "gm_cum"]]
    return cached(f"gm_{y}Q{q}", fetch, 24 * 30)


def latest_quarter():
    """找出最近一個已經有財報的季度。"""
    today = dt.date.today()
    y, q = today.year, (today.month - 1) // 3 + 1
    for k in range(1, 4):
        yy, qq = _quarter_back(y, q, k)
        df = _gm_cum(yy, qq)
        if len(df) > 500:
            return yy, qq
        (CACHE / f"gm_{yy}Q{qq}.pkl").unlink(missing_ok=True)
    raise RuntimeError("找不到已公布的季報")


def quarterly_gm(n_quarters):
    """回傳單季毛利率寬表：欄位是 'YYYYQn'。"""
    y, q = latest_quarter()
    need = []
    for k in range(n_quarters + 1):
        need.append(_quarter_back(y, q, k))
    cum = {}
    for yy, qq in need:
        cum[(yy, qq)] = _gm_cum(yy, qq).set_index("code")
        if qq > 1 and (yy, qq - 1) not in cum:
            cum[(yy, qq - 1)] = _gm_cum(yy, qq - 1).set_index("code")
    out = {}
    for yy, qq in need[:n_quarters + 1]:
        c = cum[(yy, qq)]
        gp = c["rev_cum"] * c["gm_cum"] / 100
        rev = c["rev_cum"]
        if qq > 1:
            p = cum[(yy, qq - 1)]
            gp = gp - (p["rev_cum"] * p["gm_cum"] / 100)
            rev = rev - p["rev_cum"]
        out[f"{yy}Q{qq}"] = (gp / rev * 100).where(rev > 0)
    df = pd.DataFrame(out)
    return df[sorted(df.columns)]


# ---------------------------------------------------------------- 三大法人
def _inst_day(d):
    def fetch():
        rows = []
        r = _req("GET", "https://www.twse.com.tw/rwd/zh/fund/T86",
                 params={"date": d.strftime("%Y%m%d"), "selectType": "ALLBUT0999", "response": "json"})
        js = r.json()
        if js.get("data"):
            for x in js["data"]:
                rows.append((x[0].strip(), x[-1]))
        time.sleep(2)
        r = _req("GET", "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade",
                 params={"type": "Daily", "sect": "EW", "date": d.strftime("%Y/%m/%d"), "response": "json"})
        js = r.json()
        tabs = js.get("tables") or []
        if tabs and tabs[0].get("data"):
            for x in tabs[0]["data"]:
                rows.append((x[0].strip(), x[-1]))
        time.sleep(1)
        df = pd.DataFrame(rows, columns=["code", "net"])
        df["net"] = num(df["net"]).values
        return df
    return cached(f"inst_{d:%Y%m%d}", fetch, 24 * 30 if d < dt.date.today() else 3)


def institutional(n_days):
    """最近 n 個交易日：每檔的合計買賣超股數與買超天數。"""
    d = dt.date.today()
    if dt.datetime.now().hour < 16:  # 收盤資料約 16:00 後才齊
        d -= dt.timedelta(days=1)
    days = []
    tries = 0
    while len(days) < n_days and tries < n_days + 12:
        tries += 1
        if d.weekday() < 5:
            df = _inst_day(d)
            if len(df) > 100:
                df["date"] = d
                days.append(df)
            else:
                (CACHE / f"inst_{d:%Y%m%d}.pkl").unlink(missing_ok=True)
        d -= dt.timedelta(days=1)
    all_ = pd.concat(days)
    g = all_.groupby("code").agg(inst_net=("net", "sum"),
                                 inst_buy_days=("net", lambda x: int((x > 0).sum())),
                                 inst_max_day=("net", "max"))
    g.attrs["dates"] = sorted({x["date"].iloc[0] for x in days})
    return g


# ---------------------------------------------------------------- 千張大戶
def tdcc_latest():
    def fetch():
        r = _req("GET", "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5")
        df = pd.read_csv(io.StringIO(r.content.decode("utf-8-sig")), dtype=str)
        df.columns = ["date", "code", "level", "people", "shares", "pct"]
        df["code"] = df["code"].str.strip()
        df = df[df["level"] == "15"].copy()
        df["big_pct"] = num(df["pct"]).values
        df["big_people"] = num(df["people"]).values
        return df[["date", "code", "big_pct", "big_people"]].set_index("code")
    return cached("tdcc_latest", fetch, 24)


_tdcc_dates = None


def tdcc_dates():
    global _tdcc_dates
    if _tdcc_dates is None:
        r = _req("GET", "https://www.tdcc.com.tw/portal/zh/smWeb/qryStock")
        _tdcc_dates = re.findall(r'<option value="(\d{8})"', r.text)
    return _tdcc_dates


def tdcc_big_pct(code, date):
    """集保查詢頁：某檔某週的千張大戶持股比例（%）。"""
    def fetch():
        r = _req("GET", "https://www.tdcc.com.tw/portal/zh/smWeb/qryStock")
        tok = re.search(r'name="SYNCHRONIZER_TOKEN" value="([^"]+)"', r.text).group(1)
        r = _req("POST", "https://www.tdcc.com.tw/portal/zh/smWeb/qryStock", data={
            "SYNCHRONIZER_TOKEN": tok, "SYNCHRONIZER_URI": "/portal/zh/smWeb/qryStock",
            "method": "submit", "firDate": date, "scaDate": date, "sqlMethod": "StockNo",
            "stockNo": code, "stockName": ""})
        val = None
        try:
            t = pd.read_html(io.StringIO(r.text))[-1]
            row = t[t.iloc[:, 0].astype(str) == "15"]
            if len(row):
                val = float(row.iloc[0, 4])
        except ValueError:
            pass
        time.sleep(1)
        return pd.Series({"big_pct": val})
    return cached(f"tdcc_{code}_{date}", fetch, 24 * 365)["big_pct"]


# ---------------------------------------------------------------- ETF
def etf_snapshot(max_age_h=6):
    """all_etf.txt：a 代號、b 名稱、c 已發行單位數、d 單位數變動、e 市價、f 預估淨值、g 折溢價%。"""
    def fetch():
        r = _req("GET", "https://mis.twse.com.tw/stock/data/all_etf.txt")
        js = r.json()
        rows = []
        for grp in js.get("a1", []):
            for x in grp.get("msgArray", []):
                rows.append(x)
        df = pd.DataFrame(rows).rename(columns={
            "a": "code", "b": "full_name", "c": "units", "d": "units_chg",
            "e": "price", "f": "nav", "g": "premium", "h": "nav_prev", "i": "date"})
        for c in ["units", "units_chg", "price", "nav", "premium", "nav_prev"]:
            df[c] = num(df[c]).values
        return df.drop_duplicates("code").set_index("code")
    df = cached("etf_snapshot", fetch, max_age_h)
    # 每天存一份快照，之後才能算 N 日資金流向
    hist = BASE / "history"
    hist.mkdir(exist_ok=True)
    d = str(df["date"].dropna().max()) if "date" in df else dt.date.today().strftime("%Y%m%d")
    df[["units", "nav"]].to_csv(hist / f"etf_{d}.csv", encoding="utf-8-sig")
    return df


def etf_units_history():
    files = sorted((BASE / "history").glob("etf_*.csv"))
    return {f.stem[4:]: pd.read_csv(f, dtype={"code": str}).set_index("code") for f in files}


def daily_volume():
    """當日成交股數（上市＋上櫃）。"""
    def fetch():
        rows = []
        r = _req("GET", "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL")
        for x in r.json():
            rows.append((x.get("Code"), x.get("TradeVolume")))
        r = _req("GET", "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes")
        for x in r.json():
            rows.append((x.get("SecuritiesCompanyCode"), x.get("TradingShares")))
        df = pd.DataFrame(rows, columns=["code", "volume"])
        df["code"] = df["code"].astype(str).str.strip()
        df["volume"] = num(df["volume"]).values
        return df.drop_duplicates("code").set_index("code")
    return cached("daily_volume", fetch, 6)
