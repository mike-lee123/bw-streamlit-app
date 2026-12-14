"""個股篩選：基本面轉強＋籌碼相對集中，再看週線、月線與整理區。

順序是先用整批資料粗篩全市場（不耗 FinMind 額度），剩下的候選股才逐檔抓財報與股價。
"""
import pandas as pd

from . import datasource as ds
from . import technical
from .config import CFG, THEME_TO_INDUSTRY

FIN_WORDS = ("金融", "保險", "銀行", "證券")


def _bulk():
    info = ds.stock_info().set_index("stock_id")
    ds.log("1/5 月營收 …")
    rev = ds.monthly_revenue(CFG["rev_months"])
    yoy = rev.pivot_table(index="code", columns="ym", values="yoy")
    months = sorted(yoy.columns)
    ds.log(f"    月份：{', '.join(months)}")
    ds.log("2/5 單季毛利率 …")
    gm = ds.quarterly_gm(CFG["gm_improve_quarters"])
    ds.log(f"    季度：{', '.join(gm.columns)}")
    ds.log("3/5 三大法人 …")
    inst = ds.institutional(CFG["inst_days"])
    ds.log(f"    交易日：{', '.join(str(d) for d in inst.attrs['dates'])}")
    ds.log("4/5 千張大戶（最新一週）…")
    tdcc = ds.tdcc_latest()

    df = pd.DataFrame(index=yoy.index)
    df["名稱"] = info["name"].reindex(df.index)
    df["產業"] = info["industry"].reindex(df.index)
    for mth in months:
        df[f"營收年增 {mth}"] = yoy[mth]
    if CFG["rev_yoy_mode"] == "each":
        df["f_營收"] = (yoy[months] > CFG["rev_yoy_min"]).all(axis=1) & (yoy[months].notna().sum(axis=1) == len(months))
    else:
        df["f_營收"] = yoy[months].mean(axis=1) > CFG["rev_yoy_min"]
    for q in gm.columns:
        df[f"毛利率 {q}"] = gm[q].reindex(df.index)
    g = gm.reindex(df.index)
    df["f_毛利"] = (g.diff(axis=1).iloc[:, 1:] > 0).all(axis=1) & g.notna().all(axis=1)
    df["法人5日合計(張)"] = (inst["inst_net"].reindex(df.index) / 1000).round(0)
    df["法人買超天數"] = inst["inst_buy_days"].reindex(df.index)
    df["法人單日最大(張)"] = (inst["inst_max_day"].reindex(df.index) / 1000).round(0)
    df["f_法人"] = (df["法人5日合計(張)"] > 0) & (df["法人買超天數"] >= CFG["inst_min_buy_days"])
    df["千張大戶%"] = tdcc["big_pct"].reindex(df.index)
    df["f_大戶門檻"] = True if CFG["big_holder_min_pct"] is None else df["千張大戶%"] >= CFG["big_holder_min_pct"]
    if not CFG["include_financials"]:
        df = df[~df["產業"].fillna("").str.contains("|".join(FIN_WORDS))]
    df.attrs.update(months=months, quarters=list(gm.columns), inst_dates=inst.attrs["dates"],
                    tdcc_date=str(tdcc["date"].iloc[0]))
    return df


def _ok(v):
    """numpy 布林值、NaN 都安全的真假判斷。"""
    try:
        return bool(v) and not pd.isna(v)
    except (TypeError, ValueError):
        return False


def _ttm_roe(fin):
    inc, bs, cf = (fin[k] for k in ("TaiwanStockFinancialStatements", "TaiwanStockBalanceSheet",
                                    "TaiwanStockCashFlowsStatement"))
    out = {"ROE%": None, "營業現金流(億)": None, "財報季": None, "毛利率(FinMind)": None}
    if inc.empty or bs.empty:
        return out
    ip = inc.pivot_table(index="date", columns="type", values="value").sort_index()
    bp = bs.pivot_table(index="date", columns="type", values="value").sort_index()
    ni_col = "EquityAttributableToOwnersOfParent" if "EquityAttributableToOwnersOfParent" in ip else "IncomeAfterTaxes"
    eq_col = "EquityAttributableToOwnersOfParent" if "EquityAttributableToOwnersOfParent" in bp else "Equity"
    if len(ip) >= 4 and ni_col in ip and eq_col in bp:
        ni = ip[ni_col].iloc[-4:].sum()
        eq = bp[eq_col].dropna()
        avg_eq = (eq.iloc[-1] + eq.iloc[-5]) / 2 if len(eq) >= 5 else eq.iloc[-1]
        out["ROE%"] = round(ni / avg_eq * 100, 2) if avg_eq else None
    out["財報季"] = str(ip.index[-1])
    if {"GrossProfit", "Revenue"} <= set(ip.columns):
        gmq = (ip["GrossProfit"] / ip["Revenue"] * 100).iloc[-3:].round(2)
        out["毛利率(FinMind)"] = " → ".join(f"{v:.1f}" for v in gmq)
    if not cf.empty:
        cp = cf.pivot_table(index="date", columns="type", values="value").sort_index()
        if "CashFlowsFromOperatingActivities" in cp:
            out["營業現金流(億)"] = round(cp["CashFlowsFromOperatingActivities"].iloc[-1] / 1e8, 2)
    return out


def _big_holder_change(code, now_pct):
    dates = ds.tdcc_dates()
    k = CFG["big_holder_weeks"]
    if len(dates) <= k:
        return None, None
    prev = ds.tdcc_big_pct(code, dates[k])
    if prev is None or now_pct is None or pd.isna(now_pct):
        return prev, None
    return prev, round(now_pct - prev, 2)


def _classify(r):
    """波段追蹤／短線題材／觀察，附簡要理由。"""
    months = [c for c in r.index if c.startswith("營收年增 ")]
    yoys = [r[c] for c in months]
    quarters = [c for c in r.index if c.startswith("毛利率 20")]
    reasons = [f"營收年增 {'、'.join(f'{v:.0f}%' for v in yoys)}",
               f"毛利率 {' → '.join(f'{r[q]:.1f}' for q in quarters)}%"]
    if r.get("ROE%") is not None:
        reasons.append(f"ROE {r['ROE%']:.1f}%")
    reasons.append(f"法人5日 {r['法人5日合計(張)']:+,.0f} 張（{int(r['法人買超天數'])} 天買超）")
    if r.get("大戶變化(百分點)") is not None:
        reasons.append(f"千張大戶 {r['千張大戶%']:.1f}%（{CFG['big_holder_weeks']}週 {r['大戶變化(百分點)']:+.2f}）")

    short_flags = []
    if len(yoys) >= 3 and yoys[-1] > 2 * max(1, (yoys[0] + yoys[1]) / 2):
        short_flags.append("營收集中在最近一個月爆發")
    if r["法人5日合計(張)"] > 0 and r["法人單日最大(張)"] > 0.6 * r["法人5日合計(張)"]:
        short_flags.append("法人買超集中在單日")
    ext = r.get("距20日線")
    if ext is not None and pd.notna(ext) and ext > CFG["overextended"]:
        short_flags.append(f"股價高於20日線 {ext:.0%}，短線過熱")
    if r.get("主題") and r["主題"] != "—":
        reasons.append(f"屬 ETF 資金流入主題：{r['主題']}")

    w_up, m_up = _ok(r.get("週線向上")), _ok(r.get("月線向上"))
    trend = f"週線{'向上' if w_up else '未向上'}（{r.get('週線', '')}）、月線{'向上' if m_up else '未向上'}（{r.get('月線', '')}）"
    if w_up and m_up and not short_flags:
        kind = "適合追蹤波段"
        reasons.append(f"週線、月線向上；日線{r.get('日線狀態', '')}、週線{r.get('週線狀態', '')}")
    elif w_up and short_flags:
        kind = "偏短線題材"
        reasons.append("；".join(short_flags) + f"；{trend}")
    else:
        kind = "基本面強、股價趨勢未轉多（等週月線翻多）"
        reasons.append(trend + ("；" + "；".join(short_flags) if short_flags else ""))
    return kind, "；".join(reasons)


def detail_one(code, r, always_technical=False):
    """單檔細篩：ROE、營業現金流、千張大戶變化；通過（或 always_technical）才抓股價算週月線。"""
    def merge(base, new):  # 新值覆蓋舊欄位，避免重複欄名
        new = pd.Series(new)
        return pd.concat([base.drop(labels=[k for k in new.index if k in base.index]), new])

    r = r.copy()
    try:
        fin = ds.financials(code)
        r = merge(r, _ttm_roe(fin))
        prev, chg = _big_holder_change(code, r.get("千張大戶%"))
        r["大戶4週前%"], r["大戶變化(百分點)"] = prev, chg
        r["f_ROE"] = r["ROE%"] is not None and pd.notna(r["ROE%"]) and r["ROE%"] >= CFG["roe_min"]
        r["f_現金流"] = (not CFG["ocf_positive"]) or (r["營業現金流(億)"] is not None and r["營業現金流(億)"] > 0)
        r["f_大戶"] = chg is None or chg >= -CFG["big_holder_max_drop"]
        if always_technical or (r["f_ROE"] and r["f_現金流"] and r["f_大戶"]):
            r = merge(r, technical.analyze(ds.price_history(code, CFG["price_years"])))
    except Exception as e:  # 單檔失敗不影響其他檔
        r["錯誤"] = str(e)[:120]
    r = r[~r.index.duplicated(keep="last")]
    r.name = code
    return r


def classify_row(r):
    """供外部呼叫：回傳（分類, 簡要理由）。"""
    return _classify(r)


def run(inflow_themes=None):
    df = _bulk()
    bulk_flags = ["f_營收", "f_毛利", "f_法人", "f_大戶門檻"]
    df["粗篩未過"] = df[bulk_flags].apply(lambda r: "、".join(f[2:] for f in bulk_flags if not r[f]), axis=1)
    cand = df[df["粗篩未過"] == ""].copy()
    near = df[(df["粗篩未過"].str.count("、") == 0) & (df["粗篩未過"] != "")].copy()
    near = near[near["f_營收"] | (near["粗篩未過"] == "營收")]
    ds.log(f"5/5 粗篩後 {len(cand)} 檔，逐檔檢查 ROE、現金流、大戶變化與週月線 …")

    rows = []
    for i, (code, r) in enumerate(cand.iterrows(), 1):
        rows.append(detail_one(code, r))
        if i % 10 == 0:
            ds.log(f"    {i}/{len(cand)}（FinMind 已用 {ds.finmind_calls} 次）")
    detail = pd.DataFrame(rows)
    if detail.empty:
        return detail, near, df.attrs

    detail["主題"] = "—"
    if inflow_themes:
        def match(ind):
            hit = [t for t in inflow_themes if any(x in str(ind) for x in THEME_TO_INDUSTRY.get(t, []))]
            return "、".join(hit) if hit else "—"
        detail["主題"] = detail["產業"].map(match)

    fail_cols = ["f_ROE", "f_現金流", "f_大戶"]
    for c in fail_cols:
        if c not in detail:
            detail[c] = False
    detail["細篩未過"] = detail[fail_cols].apply(
        lambda r: "、".join(f[2:] for f in fail_cols if not _ok(r[f])), axis=1)
    passed = detail[detail["細篩未過"] == ""].copy()
    if not passed.empty:
        cls = passed.apply(_classify, axis=1, result_type="expand")
        passed["分類"], passed["簡要理由"] = cls[0], cls[1]
        order = {"適合追蹤波段": 0, "偏短線題材": 1, "基本面強、股價趨勢未轉多（等週月線翻多）": 2}
        passed = passed.sort_values(["分類", "營收年增 " + df.attrs["months"][-1]],
                                    key=lambda s: s.map(order) if s.name == "分類" else -s)
    failed = detail[detail["細篩未過"] != ""].copy()
    near["未過條件"] = near["粗篩未過"]
    failed["未過條件"] = failed["細篩未過"]
    near = pd.concat([failed, near])
    return passed, near, df.attrs
