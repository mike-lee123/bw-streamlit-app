"""ETF 總表：資產類別 → 區域 → 主題 → 策略 → 風險屬性，五層分類與篩選。

分類是依代號尾碼與基金名稱關鍵字自動判斷，判斷不準的可以在 etf_manual.csv 覆寫。
費用率、追蹤誤差沒有免費的整批來源，請填在 etf_manual.csv；
成分股請放在 holdings/<代號>.csv（欄位 stock_id, weight），才能算集中度與重疊。
"""
import datetime as dt
from itertools import combinations
from pathlib import Path

import pandas as pd

from . import datasource as ds
from .config import CFG

BASE = Path(__file__).parent
ETF_CATS = ("ETF", "上櫃指數股票型基金(ETF)", "上櫃ETF")

REGION_KW = [
    ("美國", ["美國", "美股", "美債", "美元", "美A", "標普", "S&P", "那斯達克", "納斯達克", "NASDAQ", "費城", "道瓊", "北美", "US", "ARK", "NYSE", "FANG"]),
    ("中國/香港", ["中國", "A股", "滬深", "上證", "上証", "中證", "深証", "香港", "恒生", "恆生", "富時中國", "深100", "深証", "中概"]),
    ("日本", ["日本", "日經", "東證", "東証"]),
    ("印度", ["印度"]), ("越南", ["越南"]), ("韓國", ["韓國"]),
    ("歐洲", ["歐洲", "德國", "歐盟"]),
    ("新興市場", ["新興"]),
    ("全球", ["全球", "世界", "ACWI", "國際", "環球"]),
]
THEME_KW = [
    ("半導體", ["半導體", "晶片", "IC設計", "IC"]),
    ("AI", ["AI", "人工智慧", "智能", "機器人", "智慧", "FANG", "元宇宙", "雲端", "資安", "網安"]),
    ("通訊網通", ["5G", "通訊", "網通", "網路"]),
    ("電動車", ["電動車", "電車", "新能源車", "車", "電池", "儲能"]),
    ("生技", ["生技", "醫療", "醫藥", "基因"]),
    ("航運", ["航運"]),
    ("金融", ["金融", "銀行"]),
    ("ESG", ["ESG", "永續", "綠能", "低碳", "潔淨", "減碳", "公司治理"]),
    ("高股息", ["高股息", "高息", "優息", "股息", "息收", "收益", "價值", "優利", "高利"]),
    ("科技", ["科技", "電子", "資訊", "創新", "數位", "太空", "衛星", "支付"]),
    ("市值", ["50", "100", "市值", "摩台", "中型", "加權", "MSCI", "臺灣", "台灣", "指數"]),
]
COMMODITY_KW = ["黃金", "原油", "黃豆", "玉米", "銅", "白銀", "商品", "期貨"]
SECTOR_THEMES = {"半導體", "金融", "航運", "生技", "通訊網通", "電動車"}
THEMATIC = {"AI", "科技"}


def classify(code, name):
    code = str(code)
    n = str(name)
    lev = "槓桿" if code.endswith("L") or "正2" in n or "2倍" in n else (
        "反向" if code.endswith("R") or "反1" in n or "反向" in n else "")
    if code.endswith("B") or "債" in n:
        asset = "債券"
    elif code.endswith("U") or any(k in n for k in COMMODITY_KW) and not lev:
        asset = "商品期貨"
    elif "不動產" in n or "REIT" in n:
        asset = "不動產"
    else:
        asset = "股票"
    region = next((r for r, kws in REGION_KW if any(k in n for k in kws)), "台灣")
    if asset == "商品期貨":
        region = "全球"
    if asset == "債券" and region == "台灣" and not any(k in n for k in ("台灣", "臺灣", "新台幣")):
        region = "美國" if "美" in n else "全球"  # 在台上市的債券 ETF 幾乎都投資海外債
    if asset == "債券":
        if any(k in n for k in ("非投資等級", "非投等", "非投債", "非投", "高收益")):
            theme = "非投資等級債"
        elif "公債" in n or "政府" in n or "美債" in n or "國債" in n:
            theme = "公債"
        elif any(k in n for k in ("投資等級", "投資級", "投等", "公司債", "金融債", "銀行債", "AAA", "A債", "美A")):
            theme = "投資等級債"
        else:
            theme = "其他債券"
    elif asset == "商品期貨":
        theme = next((k for k in COMMODITY_KW if k in n), "商品")
    else:
        theme = next((t for t, kws in THEME_KW if any(k in n for k in kws)), "綜合")
    active = code.endswith("A") or "主動" in n
    if lev:
        strategy = lev + "型"
    elif active:
        strategy = "主動式"
    elif asset == "債券":
        strategy = "債券型"
    elif asset == "商品期貨":
        strategy = "期貨商品型"
    elif region != "台灣" and theme in ("市值", "綜合"):
        strategy = "海外市場型"
    elif theme == "市值":
        strategy = "市值型"
    elif theme == "高股息":
        strategy = "高股息型"
    elif theme == "ESG":
        strategy = "ESG"
    elif theme in SECTOR_THEMES:
        strategy = "產業型"
    elif theme in THEMATIC:
        strategy = "主題型"
    elif asset == "不動產":
        strategy = "不動產型"
    else:
        strategy = "策略指數型"
    if lev or asset == "商品期貨":
        risk = "高"
    elif asset == "債券":
        risk = "中" if theme == "非投資等級債" else "中低"
    elif strategy in ("產業型", "主題型", "主動式") or region in ("中國/香港", "越南", "印度", "韓國", "新興市場"):
        risk = "中高"
    else:
        risk = "中"
    return {"資產類別": asset, "區域": region, "主題": theme, "策略": strategy, "風險屬性": risk,
            "槓桿/反向": lev or "—"}


def _manual():
    p = BASE / "etf_manual.csv"
    if not p.exists():
        return pd.DataFrame()
    df = pd.read_csv(p, dtype={"代號": str}, comment="#").set_index("代號")
    return df


def _holdings():
    out = {}
    for f in (BASE / "holdings").glob("*.csv"):
        h = pd.read_csv(f, dtype={"stock_id": str})
        if {"stock_id", "weight"} <= set(h.columns):
            h["weight"] = pd.to_numeric(h["weight"], errors="coerce")
            out[f.stem] = h.dropna().groupby("stock_id")["weight"].sum()
    return out


def _flows(snap):
    """N 日資金流向 =（今天單位數 − N 日前單位數）× 今天淨值。快照不夠時用最舊的一份。"""
    hist = ds.etf_units_history()
    if len(hist) < 2:
        return snap["units_chg"] * snap["nav"] / 1e8, "1日（快照只有今天，之後每天執行會自動累積）"
    dates = sorted(hist)
    base = dates[max(0, len(dates) - 1 - CFG["etf_flow_days"])]
    old = hist[base]["units"].reindex(snap.index)
    return (snap["units"] - old) * snap["nav"] / 1e8, f"{base} 至今"


def _div_freq(divs):
    if divs is None or divs.empty or "CashExDividendTradingDate" not in divs:
        return "不配息/無資料", 0.0
    d = divs[divs["CashEarningsDistribution"].fillna(0) + divs.get("CashStatutorySurplus", 0) > 0].copy()
    d["ex"] = pd.to_datetime(d["CashExDividendTradingDate"], errors="coerce")
    one_year = pd.Timestamp(dt.date.today() - dt.timedelta(days=365))
    d = d[d["ex"] >= one_year]
    n = d["ex"].nunique()
    freq = "月配" if n >= 10 else "季配" if n >= 4 else "半年配" if n >= 2 else "年配" if n == 1 else "不配息"
    total = (d["CashEarningsDistribution"].fillna(0) + d.get("CashStatutorySurplus", 0)).sum()
    return freq, float(total)


ORDER = ["資產類別", "區域", "主題", "策略", "風險屬性"]


def universe():
    """ETF 總表＋主題資金流向。回傳 (總表, 主題表, 流向期間說明, 台股資金流入主題)。"""
    ds.log("ETF：取得清單、規模、折溢價與成交量 …")
    info = ds.stock_info()
    info = info[info["industry"].map(lambda x: any(c in str(x) for c in ETF_CATS))
                & ~info["industry"].str.contains("ETN")].set_index("stock_id")
    snap = ds.etf_snapshot()
    vol = ds.daily_volume()
    df = pd.DataFrame(index=sorted(set(info.index) | set(snap.index)))
    df.index.name = "代號"
    df["名稱"] = info["name"].reindex(df.index).fillna(snap["full_name"].reindex(df.index))
    cls = pd.DataFrame([classify(c, f"{df.at[c, '名稱']} {snap['full_name'].get(c, '')}") for c in df.index],
                       index=df.index)
    df = df.join(cls)
    snap = snap.reindex(df.index)
    df["市價"] = snap["price"]
    df["淨值"] = snap["nav"]
    df["折溢價%"] = snap["premium"]
    df["規模(億)"] = (snap["units"] * snap["nav"] / 1e8).round(1)
    flow, flow_label = _flows(snap)
    df["資金流向(億)"] = flow.round(2)
    df["成交量(張)"] = (vol["volume"].reindex(df.index) / 1000).round(0)

    man = _manual()
    for col in ORDER:  # 手動覆寫分類
        if col in man:
            df[col] = man[col].reindex(df.index).fillna(df[col])
    df["總費用率%"] = man["總費用率%"].reindex(df.index) if "總費用率%" in man else None
    df["追蹤誤差%"] = man["追蹤誤差%"].reindex(df.index) if "追蹤誤差%" in man else None

    theme = df.groupby(["資產類別", "區域", "主題"]).agg(
        檔數=("名稱", "size"), 規模合計億=("規模(億)", "sum"), 資金流向億=("資金流向(億)", "sum")).reset_index()
    theme["流向占規模%"] = (theme["資金流向億"] / theme["規模合計億"] * 100).round(2)
    theme = theme.sort_values("資金流向億", ascending=False)
    inflow = theme[(theme["資產類別"] == "股票") & (theme["區域"] == "台灣") & (theme["資金流向億"] > 0)]["主題"].tolist()
    return df.sort_values(ORDER), theme, flow_label, inflow


def apply_filters(df, cfg):
    """五層分類與量化條件。cfg 用和 config.CFG 相同的鍵。"""
    m = pd.Series(True, index=df.index)
    for key, col in [("etf_asset", "資產類別"), ("etf_region", "區域"), ("etf_theme", "主題"),
                     ("etf_strategy", "策略"), ("etf_risk", "風險屬性")]:
        if cfg.get(key):
            m &= df[col].isin(cfg[key])
    m &= df["規模(億)"] >= cfg["etf_min_aum_e8"]
    m &= df["成交量(張)"] >= cfg["etf_min_volume_lots"]
    m &= df["折溢價%"].abs() <= cfg["etf_max_abs_premium"]
    if cfg.get("etf_max_fee") is not None:
        m &= df["總費用率%"] <= cfg["etf_max_fee"]
    if cfg.get("etf_max_te") is not None:
        m &= df["追蹤誤差%"] <= cfg["etf_max_te"]
    return df[m]


def enrich_one(code, price):
    """單檔 ETF 的配息頻率、近12月殖利率、60日均量、近1年價格報酬。"""
    out = {}
    try:
        freq, cash = _div_freq(ds.dividends(code))
        out["配息頻率"] = freq
        out["近12月殖利率%"] = round(cash / price * 100, 2) if price else None
        p = ds.price_history(code, 1)
        if not p.empty:
            out["60日均量(張)"] = round(p["volume"].iloc[-60:].mean() / 1000)
            out["近1年價格報酬%"] = round((p["close"].iloc[-1] / p["close"].iloc[0] - 1) * 100, 1)
    except Exception as e:
        out["錯誤"] = str(e)[:80]
    return out


def enrich(short):
    short = short.copy()
    for code in short.index:
        for k, v in enrich_one(code, short.at[code, "市價"]).items():
            short.at[code, k] = v
    return short


def holdings_analysis(names):
    """holdings/ 裡各 ETF 的集中度，以及兩兩權重重疊。"""
    hold = _holdings()
    conc, overlap = [], []
    for code, w in hold.items():
        w = w / w.sum() * 100
        conc.append({"代號": code, "名稱": names.get(code), "持股數": len(w),
                     "前10大權重%": round(w.nlargest(10).sum(), 1), "最大單一%": round(w.max(), 1),
                     "HHI": round(((w / 100) ** 2).sum() * 10000)})
    for a, b in combinations(sorted(hold), 2):
        wa, wb = hold[a] / hold[a].sum() * 100, hold[b] / hold[b].sum() * 100
        common = wa.index.intersection(wb.index)
        ov = sum(min(wa[s], wb[s]) for s in common)
        overlap.append({"ETF A": a, "ETF B": b, "共同持股數": len(common), "權重重疊%": round(ov, 1),
                        "主要共同持股": "、".join(wa[common].add(wb[common]).nlargest(5).index)})
    return hold, pd.DataFrame(conc), pd.DataFrame(overlap)


def run():
    df, theme, flow_label, inflow = universe()
    passed = apply_filters(df, CFG)
    short = passed.sort_values("規模(億)", ascending=False).head(CFG["etf_detail_max"])
    ds.log(f"ETF：{len(passed)} 檔通過量化條件，抓前 {len(short)} 檔的配息與 60 日均量 …")
    short = enrich(short)
    if CFG["etf_dividend_freq"]:
        short = short[short["配息頻率"].isin(CFG["etf_dividend_freq"])]
    short = short.sort_values(ORDER + ["規模(億)"], ascending=[True] * 5 + [False])
    hold, conc, overlap = holdings_analysis(df["名稱"])
    return {"all": df, "short": short, "theme": theme, "flow_label": flow_label,
            "inflow_themes": inflow, "conc": conc, "overlap": overlap, "holdings": hold}
