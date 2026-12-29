"""估值計算。純函式、不連網。算不出來一律回傳 None，介面顯示「不確定」。"""
from __future__ import annotations

import math

import pandas as pd

TYPES = ["成長股", "周期股", "高股息股", "價值股"]

# 每一類優先看哪些指標
FOCUS = {
    "成長股": ["PEG", "本益比", "自由現金流收益率", "ROIC"],
    "周期股": ["股價淨值比", "EV/EBITDA", "自由現金流收益率", "淨負債/EBITDA"],
    "高股息股": ["殖利率", "股利現金覆蓋", "自由現金流收益率", "淨負債/EBITDA"],
    "價值股": ["本益比", "股價淨值比", "EV/EBITDA", "ROIC"],
}

CYCLICAL_WORDS = ["Semiconductor", "Steel", "Marine Shipping", "Chemical", "Oil", "Copper", "Aluminum",
                  "Metal", "Mining", "Building Materials", "Auto Manufacturers", "Airlines", "Paper",
                  "Electronic Components", "Solar"]

INC = {
    "revenue": ["Total Revenue", "Operating Revenue"],
    "cogs": ["Cost Of Revenue"],
    "op_income": ["Operating Income", "Total Operating Income As Reported"],
    "pretax": ["Pretax Income"],
    "tax": ["Tax Provision"],
    "net_income": ["Net Income Common Stockholders", "Net Income"],
    "interest": ["Interest Expense", "Interest Expense Non Operating"],
}
CF = {
    "da": ["Depreciation And Amortization", "Depreciation Amortization Depletion"],
    "ocf": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"],
    "capex": ["Capital Expenditure"],
    "fcf": ["Free Cash Flow"],
    "dividends": ["Cash Dividends Paid", "Common Stock Dividend Paid"],
}
BS = {
    "debt": ["Total Debt"],
    "cash": ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"],
    "equity": ["Stockholders Equity", "Common Stock Equity"],
    "minority": ["Minority Interest"],
    "invested": ["Invested Capital"],
    "inventory": ["Inventory"],
}
FLOWS = list(INC) + list(CF)


def num(x):
    """NaN / None / inf -> None"""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def div(a, b):
    a, b = num(a), num(b)
    return None if a is None or b is None or b == 0 else a / b


def _pick(df: pd.DataFrame, mapping: dict) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=list(mapping))
    out = {}
    for key, names in mapping.items():
        s = pd.Series(float("nan"), index=df.columns, dtype=float)
        for n in names:
            if n in df.index:
                s = s.combine_first(pd.to_numeric(df.loc[n], errors="coerce"))
        out[key] = s
    return pd.DataFrame(out)


def period_table(inc, cf, bs) -> pd.DataFrame:
    """把三張表整理成「一列一個期末日」。沒有淨利也沒有營收的期間會被丟掉。"""
    t = pd.concat([_pick(inc, INC), _pick(cf, CF), _pick(bs, BS)], axis=1, sort=True)
    if t.empty:
        return t
    t.index = pd.DatetimeIndex(t.index)
    t = t.sort_index()
    return t[t["revenue"].notna() | t["net_income"].notna()]


def rolling_ttm(q: pd.DataFrame) -> pd.DataFrame:
    """近四季合計。四季必須連續（首尾相差約 9 個月），中間缺季就不算。"""
    rows = {}
    for i in range(3, len(q)):
        w = q.iloc[i - 3:i + 1]
        if (w.index[-1] - w.index[0]).days > 290:
            continue
        r = w.iloc[-1].copy()
        for c in FLOWS:
            r[c] = w[c].sum(min_count=4)
        rows[w.index[-1]] = r
    return pd.DataFrame(rows).T.astype(float) if rows else pd.DataFrame(columns=q.columns)


def ratios(row: pd.Series, mcap, is_fin: bool = False) -> dict:
    """單一期間的估值與品質指標。mcap 必須已換成財報幣別。"""
    g = lambda k: num(row.get(k))
    ni, eq = g("net_income"), g("equity")
    ebitda = None if g("op_income") is None or g("da") is None else g("op_income") + g("da")
    ev = None
    if None not in (mcap, g("debt"), g("cash")):
        ev = mcap + g("debt") + (g("minority") or 0) - g("cash")
    tax = div(g("tax"), g("pretax"))
    tax = 0.2 if tax is None or not 0 <= tax <= 0.5 else tax
    nopat = None if g("op_income") is None else g("op_income") * (1 - tax)
    net_debt = None if None in (g("debt"), g("cash")) else g("debt") - g("cash")
    paid = None if g("dividends") is None else abs(g("dividends"))
    out = {
        "本益比": div(mcap, ni) if ni and ni > 0 else None,
        "股價淨值比": div(mcap, eq) if eq and eq > 0 else None,
        "EV/EBITDA": div(ev, ebitda) if ebitda and ebitda > 0 and ev and ev > 0 else None,
        "自由現金流收益率": div(g("fcf"), mcap),
        "ROIC": div(nopat, g("invested")),
        "淨負債/EBITDA": div(net_debt, ebitda) if ebitda and ebitda > 0 else None,
        "利息保障倍數": div(g("op_income"), abs(g("interest"))) if g("interest") else None,
        "股利現金覆蓋": div(g("fcf"), paid) if paid else None,
        "營業利益率": div(g("op_income"), g("revenue")),
        "資本支出/營收": div(abs(g("capex")), g("revenue")) if g("capex") is not None else None,
        "現金轉換(營業現金流/淨利)": div(g("ocf"), ni) if ni and ni > 0 else None,
    }
    if is_fin:  # 金融業的負債是營運原料，這些指標沒有意義
        for k in ("EV/EBITDA", "自由現金流收益率", "ROIC", "淨負債/EBITDA", "利息保障倍數",
                  "股利現金覆蓋", "資本支出/營收", "現金轉換(營業現金流/淨利)"):
            out[k] = None
    return out


def cagr(first, last, years):
    first, last = num(first), num(last)
    if first is None or last is None or first <= 0 or last <= 0 or years <= 0:
        return None
    return (last / first) ** (1 / years) - 1


def analyze(raw: dict) -> dict:
    """把 data.fetch_company 的原始資料變成一份分析結果。"""
    info = raw["info"]
    is_fin = info.get("sector") == "Financial Services"
    annual = period_table(raw["inc_a"], raw["cf_a"], raw["bs_a"])
    quarters = period_table(raw["inc_q"], raw["cf_q"], raw["bs_q"])
    ttm = rolling_ttm(quarters)
    notes = []

    # 目前基期：連續四季的 TTM 若比年報新就用，否則退回年報
    if len(ttm) and (annual.empty or ttm.index[-1] >= annual.index[-1]):
        cur, basis = ttm.iloc[-1], f"近四季合計（截至 {ttm.index[-1]:%Y-%m-%d}）"
    elif len(annual):
        cur, basis = annual.iloc[-1], f"年報（截至 {annual.index[-1]:%Y-%m-%d}）"
        notes.append("季報不連續或缺漏，無法算近四季合計，改用最近一份年報。")
    else:
        return {"error": "來源沒有提供可用的財報", "symbol": raw["symbol"], "info": info}
    basis_date = cur.name
    age = (pd.Timestamp(raw["fetched"]) - basis_date).days
    if age > 200:
        notes.append(f"財報基期距今 {age} 天，資料可能已落後最新公告。")

    # 幣別
    fx_now = 1.0
    if raw["fx"] is not None:
        if len(raw["fx"]):
            fx_now = float(raw["fx"].iloc[-1])
            notes.append(f"股價以 {info['currency']} 計、財報以 {info['financialCurrency']} 計，"
                         f"已用匯率 {fx_now:.4g} 換算。")
        else:
            fx_now = None
            notes.append("股價與財報幣別不同，且抓不到匯率，所有需要市值的指標都無法計算。")
    mcap = info["marketCap"] * fx_now if fx_now else None

    m = ratios(cur, mcap, is_fin)
    dy = num(info.get("dividendYield"))
    m["殖利率"] = None if dy is None else dy / 100

    # 成長
    g3 = r3 = None
    if len(annual) >= 4:
        a, b = annual.iloc[-4], annual.iloc[-1]
        yrs = (b.name - a.name).days / 365.25
        g3, r3 = cagr(a["net_income"], b["net_income"], yrs), cagr(a["revenue"], b["revenue"], yrs)
    m["PEG"] = div(m["本益比"], g3 * 100) if g3 and g3 > 0 else None
    growth = {
        "淨利三年年複合成長率": g3, "營收三年年複合成長率": r3,
        "期間": f"{annual.index[-4]:%Y}–{annual.index[-1]:%Y} 年報" if len(annual) >= 4 else None,
        "Yahoo PEG": num(info.get("pegRatio")) or num(info.get("trailingPegRatio")),
    }

    # 業外占比：業外大，本益比就會失真
    nonop = None
    if num(cur["pretax"]) and num(cur["op_income"]) is not None and cur["pretax"] > 0:
        nonop = (cur["pretax"] - cur["op_income"]) / cur["pretax"]

    res = {
        "symbol": raw["symbol"], "info": info, "is_fin": is_fin, "metrics": m, "basis": basis,
        "basis_date": basis_date, "annual": annual, "ttm": ttm, "current": cur, "growth": growth,
        "nonop": nonop, "notes": notes, "mcap": mcap, "fetched": raw["fetched"],
    }
    res["history"] = history(raw, res)
    res["cycle"] = cycle_position(res)
    res["type"], res["scores"], res["evidence"] = classify(res)
    return res


def history(raw: dict, res: dict) -> dict:
    """各指標的自身歷史序列。回傳 {指標: (Series, 來源說明)}。

    每個月只用當時已公布的財報：年報延後 90 天、季報延後 45 天才生效，避免偷看未來。
    股數固定用目前股數，因此大量增資或庫藏股的公司，較早期的數值會有偏差。
    """
    price, info = raw["price"], res["info"]
    out = {}
    if len(price) and res["mcap"]:
        shares = info["marketCap"] / info["currentPrice"]
        fx = raw["fx"]
        rate = 1.0 if fx is None else fx.reindex(price.index, method="ffill").bfill()
        mcaps = price * shares * rate
        pts = [(d + pd.Timedelta(days=90), d, r) for d, r in res["annual"].iterrows()]
        pts += [(d + pd.Timedelta(days=45), d, r) for d, r in res["ttm"].iterrows()]
        rows = {}
        for month, mc in mcaps.items():
            # 月線標在月初、價格是月底收盤，所以用月底判斷財報是否已公布
            known = [p for p in pts if p[0] <= month + pd.offsets.MonthEnd(0)]
            if known:
                rows[month] = ratios(max(known, key=lambda p: p[1])[2], float(mc), res["is_fin"])
        if rows:
            h = pd.DataFrame(rows).T
            for k in ("本益比", "股價淨值比", "EV/EBITDA", "自由現金流收益率"):
                s = pd.to_numeric(h[k], errors="coerce").dropna()
                if len(s) >= 12:
                    out[k] = (s, "由 Yahoo 月收盤價與當時已公布財報推算")
    per = raw["per"]
    if len(per):
        for col, k in (("PER", "本益比"), ("PBR", "股價淨值比")):
            s = per[col].dropna()
            if len(s) >= 250:
                out[k] = (s, "FinMind 每日資料（證交所／櫃買中心公布值）")
        s = per["dividend_yield"].dropna() / 100
        if len(s) >= 250:
            out["殖利率"] = (s, "FinMind 每日資料（證交所／櫃買中心公布值）")
    return out


def range_stats(s: pd.Series) -> dict:
    now = float(s.iloc[-1])
    return {"目前": now, "最低": float(s.min()), "25%": float(s.quantile(.25)), "中位數": float(s.median()),
            "75%": float(s.quantile(.75)), "最高": float(s.max()), "百分位": float((s <= now).mean()),
            "起": s.index[0], "迄": s.index[-1]}


def cycle_position(res: dict) -> dict:
    """營業利益率在自身區間的位置＋存貨天數。只描述位置，不預測轉折。"""
    a, cur = res["annual"], res["current"]
    margins = (a["op_income"] / a["revenue"]).dropna()
    now = div(cur["op_income"], cur["revenue"])
    out = {"pos": None, "label": "不確定", "now": now, "years": len(margins), "margins": margins}
    if now is not None and len(margins) >= 3:
        lo, hi = min(margins.min(), now), max(margins.max(), now)
        out.update(lo=lo, hi=hi)
        if hi > lo:
            p = (now - lo) / (hi - lo)
            out["pos"] = p
            out["label"] = "接近自身區間高檔" if p >= .8 else "接近自身區間低檔" if p <= .2 else "位於自身區間中段"
    days = (a["inventory"] / a["cogs"] * 365).dropna()
    out["inv_now"] = None if div(cur["inventory"], cur["cogs"]) is None else cur["inventory"] / cur["cogs"] * 365
    out["inv_avg"] = float(days.mean()) if len(days) >= 3 else None
    out["rev_vs_fy"] = None
    if len(a) and cur.name > a.index[-1] and num(a["revenue"].iloc[-1]):
        out["rev_vs_fy"] = div(cur["revenue"], a["revenue"].iloc[-1]) - 1 if div(
            cur["revenue"], a["revenue"].iloc[-1]) is not None else None
    return out


def classify(res: dict):
    """規則式分類。門檻是本工具自訂的起點，不是業界標準；介面可手動覆寫。"""
    m, g, a = res["metrics"], res["growth"], res["annual"]
    score = dict.fromkeys(TYPES, 0)
    ev = []

    def add(t, pts, why):
        score[t] += pts
        ev.append((t, pts, why))

    r3 = g["營收三年年複合成長率"]
    if r3 is not None and not res["is_fin"]:  # 金融業營收口徑波動大，不拿來分類
        if r3 >= .15:
            add("成長股", 2, f"營收三年年複合成長 {r3:.1%}（≥15%）")
        elif r3 >= .08:
            add("成長股", 1, f"營收三年年複合成長 {r3:.1%}（≥8%）")
        else:
            add("價值股", 1, f"營收三年年複合成長 {r3:.1%}（<8%）")
    if m["ROIC"] is not None and m["ROIC"] >= .15:
        add("成長股", 1, f"ROIC {m['ROIC']:.1%}（≥15%）")

    margins = res["cycle"]["margins"]
    if len(margins) >= 3 and not res["is_fin"]:
        spread = margins.max() - margins.min()
        if spread >= .15:
            add("周期股", 2, f"年度營業利益率高低差 {spread * 100:.1f} 個百分點（≥15）")
        elif spread >= .08:
            add("周期股", 1, f"年度營業利益率高低差 {spread * 100:.1f} 個百分點（≥8）")
    ni = a["net_income"].dropna()
    if len(ni) and ni.min() < 0 < ni.max():
        add("周期股", 1, "年報期間內同時出現虧損與獲利")
    drop = a["revenue"].dropna().pct_change().min()
    if num(drop) is not None and drop <= -.10 and not res["is_fin"]:
        add("周期股", 1, f"曾有單年營收衰退 {abs(drop):.1%}（≥10%）")
    industry = res["info"].get("industry") or ""
    if any(w in industry for w in CYCLICAL_WORDS):
        add("周期股", 1, f"產業別「{industry}」景氣循環明顯")

    dy = m["殖利率"]
    if dy is not None and dy >= .03:
        add("高股息股", 2 if dy >= .04 else 1, f"殖利率 {dy:.1%}（≥{'4' if dy >= .04 else '3'}%）")
    payout = div(abs(num(a["dividends"].iloc[-1]) or 0), a["net_income"].iloc[-1]) if len(a) else None
    if payout is not None and payout >= .6:
        add("高股息股", 1, f"最近年度配發率 {payout:.0%}（≥60%）")
    if m["本益比"] is not None and m["本益比"] <= 12:
        add("價值股", 1, f"本益比 {m['本益比']:.1f} 倍（≤12）")
    if m["股價淨值比"] is not None and m["股價淨值比"] <= 1.2:
        add("價值股", 1, f"股價淨值比 {m['股價淨值比']:.2f} 倍（≤1.2）")

    # 同分時先當周期股：把周期股誤認成別類的代價最大（本益比陷阱）
    order = ["周期股", "成長股", "高股息股", "價值股"]
    best = max(order, key=lambda t: (score[t], -order.index(t)))
    return (best if score[best] else "不確定"), score, ev


def risks(res: dict, kind: str) -> list[tuple[str, str]]:
    """(來源, 風險)。來源＝「數據」是由財報觸發；「待查證」是本工具沒有資料的項目。"""
    m, c, out = res["metrics"], res["cycle"], []
    add = lambda why: out.append(("數據", why))
    fcf, ni = num(res["current"]["fcf"]), num(res["current"]["net_income"])
    if kind == "周期股" and c["pos"] is not None and c["pos"] >= .8:
        add(f"本益比陷阱：營業利益率 {c['now']:.1%} 接近自身 {c['years']} 個年度區間的高檔，"
            "此時本益比偏低不能解讀為便宜。")
    if kind == "周期股" and c["pos"] is not None and c["pos"] <= .2:
        add("獲利接近自身區間低檔，本益比會偏高或無法計算，不能解讀為昂貴。")
    if ni is not None and ni <= 0:
        add("目前基期為虧損，本益比與 PEG 不適用。")
    if res["nonop"] is not None and abs(res["nonop"]) >= .25:
        add(f"業外損益占稅前淨利 {res['nonop']:.0%}，本益比受一次性或投資損益影響，可能失真。")
    if not res["is_fin"]:
        if fcf is not None and fcf < 0:
            add("自由現金流為負，獲利尚未轉成可分配現金。")
        conv = m["現金轉換(營業現金流/淨利)"]
        if conv is not None and conv < .8:
            add(f"營業現金流只有淨利的 {conv:.0%}，現金轉換偏弱。")
        nd = m["淨負債/EBITDA"]
        if nd is not None and nd >= 3:
            add(f"淨負債為 EBITDA 的 {nd:.1f} 倍，槓桿偏高。")
        ic = m["利息保障倍數"]
        if ic is not None and ic < 3:
            add(f"利息保障倍數 {ic:.2f} 倍，付息能力偏緊。")
        cov = m["股利現金覆蓋"]
        if cov is not None and cov < 0:
            add("自由現金流為負卻仍配息，股利來自存量現金或外部資金。")
        elif cov is not None and cov < 1:
            add(f"自由現金流只夠支付 {cov:.0%} 的股利，其餘來自存量現金或外部資金。")
        a = res["annual"]
        cap = (a["capex"].abs() / a["revenue"]).dropna()
        now = m["資本支出/營收"]
        if now is not None and len(cap) >= 3 and now > cap.mean() * 1.3:
            add(f"資本支出占營收 {now:.0%}，高於年報平均 {cap.mean():.0%}，須留意投資回收期。")
        if c["inv_now"] and c["inv_avg"] and c["inv_now"] > c["inv_avg"] * 1.2:
            add(f"存貨天數約 {c['inv_now']:.0f} 天，高於年報平均 {c['inv_avg']:.0f} 天。")
    todo = {
        "周期股": ["產品報價趨勢與供需缺口", "同業擴產時程", "產品組合變化"],
        "成長股": ["成長動能能否延續（各事業部營收）", "監管與反壟斷風險", "AI 等大型投資的回收期"],
        "高股息股": ["配息來源（盈餘、資本公積或一次性處分利益）", "未來股利政策"],
        "價值股": ["獲利是否結構性衰退（價值陷阱）", "資產品質與可能的減損"],
    }.get(kind, [])
    if res["is_fin"]:
        todo = todo + ["資本適足率、逾放比與利率敏感度（金融業關鍵指標，本工具未涵蓋）"]
    return out + [("待查證", t) for t in todo + ["客戶或地區集中度", "匯率與地緣政治"]]


FORMATS = {"殖利率": "pct", "自由現金流收益率": "pct", "ROIC": "pct", "營業利益率": "pct", "資本支出/營收": "pct"}
QUESTIONS = {
    "成長股": "成長品質能不能支撐估值？",
    "周期股": "現在位於周期的哪裡？資產與現金流撐不撐得住谷底？",
    "高股息股": "配息是由經營現金流支付，還是靠存量或一次性來源？",
    "價值股": "低倍數反映的是市場忽略，還是獲利正在衰退？",
}


def show(key: str, x) -> str:
    x = num(x)
    if x is None:
        return "不確定"
    return f"{x:.1%}" if FORMATS.get(key) == "pct" else f"{x:,.2f} 倍"


def peer_median(peers: list[dict], key: str):
    """至少要兩家有數字才算中位數。"""
    xs = [p["metrics"].get(key) for p in peers]
    xs = [x for x in xs if x is not None]
    return float(pd.Series(xs).median()) if len(xs) >= 2 else None


def framework(res: dict, kind: str, peers: list[dict]) -> pd.DataFrame:
    """判斷框架：只並列事實與待回答的問題，不下便宜或昂貴的結論。"""
    rows = []
    for k in FOCUS.get(kind, ["本益比", "股價淨值比", "EV/EBITDA", "自由現金流收益率"]):
        h = res["history"].get(k)
        pos = "不確定"
        if h:
            st = range_stats(h[0])
            pos = f"第 {st['百分位']:.0%} 百分位（{st['起']:%Y-%m}～{st['迄']:%Y-%m}）".replace("% 百分位", " 百分位")
        rows.append({"優先指標": k, "目前": show(k, res["metrics"].get(k)), "自身歷史位置": pos,
                     "同業中位數": show(k, peer_median(peers, k))})
    return pd.DataFrame(rows)
