"""三條財富長期趨勢的判斷框架：把影片重點與它的盲點，變成程式裡的提醒。

三條趨勢
  1. 稀缺資產：貨幣超發時代，用印不出來的東西（黃金、銅、能源）對抗貨幣貶值
  2. AI 修路：第一波賺錢的是基礎設施（GPU、資料中心、電力、光模組）
  3. AI 應用：路修完後，跑在路上的車（AI agent、機器人、自駕、AI 醫療、軟體）

盲點（程式會依情境提醒）
  - 不要把雜訊當趨勢；但「看懂趨勢」常是後見之明
  - 看懂趨勢 ≠ 賺到錢：中間隔著估值、競爭格局、進場時機（新能源是反例）
  - 長期主義要撐得住回撤：資金不急用、部位不過重

產業對應是粗略的，可以在 trend_overrides.csv 逐檔覆寫（欄位：代號,長期趨勢,理由）。
"""
from pathlib import Path

import pandas as pd

from .config import CFG

BASE = Path(__file__).parent
TRENDS = ["稀缺資產", "AI 修路", "AI 應用", "非三大趨勢"]

# 個股產業 → 趨勢（FinMind 產業別）
INDUSTRY_TREND = {
    "稀缺資產": ["鋼鐵工業", "油電燃氣業", "電器電纜"],
    "AI 修路": ["半導體業", "電腦及週邊設備業", "電子零組件業", "通信網路業", "光電業", "電機機械"],
    "AI 應用": ["資訊服務業", "數位雲端", "電子商務業", "汽車工業"],
}
# ETF 主題 → 趨勢
ETF_THEME_TREND = {
    "黃金": "稀缺資產", "原油": "稀缺資產", "銅": "稀缺資產", "白銀": "稀缺資產", "商品": "稀缺資產",
    "半導體": "AI 修路", "科技": "AI 修路", "通訊網通": "AI 修路",
    "AI": "AI 應用", "電動車": "AI 應用",
}
NEW_ENERGY = ("綠能環保", "汽車工業", "電機機械")

PRINCIPLES = [
    ("不要把雜訊當趨勢", "升息、降息、戰爭、暴跌都會過去。先問：一年後這件事還重要嗎？"),
    ("順勢而為", "照自己的規則：週線、月線向上，帶量突破整理區才進場。"),
    ("看懂趨勢 ≠ 賺到錢", "中間隔著估值、競爭格局和進場時機。新能源就是趨勢對、個股大跌的例子。"),
    ("當心後見之明", "當年被看好的還有 3D 電視、元宇宙。寫下這次可能看錯的理由。"),
    ("長期主義要撐得住", "資金不急用、部位不過重、跌 30%～50% 也不會被迫賣出。"),
]

CHECKLIST = [
    "這是結構性趨勢，不是一則新聞或一次性的營收爆發",
    "我能說出它屬於哪條長期趨勢，以及在趨勢裡的位置（修路或應用）",
    "我看過估值，知道現在的價格已經反映了多少成長",
    "我知道競爭格局：有沒有產能過剩、價格戰的風險",
    "週線、月線向上，而且是帶量突破整理區（不是追高）",
    "部位在單檔上限內，跌 30%～50% 我也撐得住",
    "這筆錢一年內不會用到",
    "我寫下了反方理由，以及什麼情況代表我看錯",
]


def _overrides():
    p = BASE / "trend_overrides.csv"
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p, dtype={"代號": str}, comment="#").set_index("代號")


def stock_trend(code, industry):
    ov = _overrides()
    if code in ov.index and pd.notna(ov.at[code, "長期趨勢"]):
        return ov.at[code, "長期趨勢"]
    ind = str(industry)
    for trend, inds in INDUSTRY_TREND.items():
        if any(i in ind for i in inds):
            return trend
    return "非三大趨勢"


def etf_trend(code, asset, theme):
    ov = _overrides()
    if code in ov.index and pd.notna(ov.at[code, "長期趨勢"]):
        return ov.at[code, "長期趨勢"]
    if asset == "商品期貨" and theme in ("黃金", "銅", "白銀", "原油", "商品"):
        return "稀缺資產"
    return ETF_THEME_TREND.get(theme, "非三大趨勢")


def stock_reminders(r):
    """依個股情況挑出相關提醒。回傳 [(等級, 標題, 內容)]，等級：warning / info。"""
    out = []
    trend = r.get("長期趨勢", "非三大趨勢")
    kind = str(r.get("分類", ""))
    reason = str(r.get("簡要理由", ""))
    ext = r.get("距20日線")

    if "短線" in kind:
        out.append(("warning", "雜訊還是趨勢？",
                    "這檔被歸為短線題材。進場前先問：一年後，讓它上漲的理由還在嗎？"))
    if "爆發" in reason:
        out.append(("warning", "當心後見之明",
                    "營收集中在單月爆發。確認是訂單結構改變，而不是一次性的認列或轉單。"))
    if ext is not None and pd.notna(ext) and ext > CFG["overextended"]:
        out.append(("warning", "看懂趨勢 ≠ 賺到錢",
                    f"股價高於 20 日線 {ext:.0%}。趨勢可能是對的，但進場價位決定報酬。"))
    if "未轉多" in kind:
        out.append(("info", "長期主義不等於逆勢",
                    "基本面強但週線或月線還沒向上。照自己的規則，等趨勢翻多再說。"))
    if trend == "AI 修路":
        out.append(("info", "修路階段的風險",
                    "第一波賺錢的是修路的人，但訂單成長一放緩，估值會和營收一起被壓縮"
                    "（2000 年後的思科、光纖業者）。追蹤客戶的資本支出指引。"))
    elif trend == "AI 應用":
        out.append(("info", "應用層贏家集中",
                    "應用層的機會比修路更大，但最後的贏家很少、事前很難挑中。部位要分散。"))
    elif trend == "稀缺資產":
        out.append(("info", "稀缺資產是長週期",
                    "價格高會刺激新供給與替代品，報酬也取決於進場價位和實質利率。"))
    else:
        out.append(("info", "不屬三大長期趨勢",
                    "這是基本面題材，不是時代趨勢。寫清楚持有理由，持有期間可能較短。"))
    if any(x in str(r.get("產業", "")) for x in NEW_ENERGY):
        out.append(("warning", "新能源的教訓",
                    "趨勢對，但產能過剩、價格戰讓很多個股大跌。持續盯毛利率有沒有被壓縮。"))
    return out


def etf_reminders(row):
    out = []
    lev = str(row.get("槓桿/反向", "—"))
    if lev in ("槓桿", "反向"):
        out.append(("warning", f"{lev}型不適合長期持有",
                    "每日重新平衡會產生耗損，盤整時淨值會被侵蝕。它是短線工具，不是長期主義。"))
    if row.get("資產類別") == "商品期貨":
        out.append(("info", "期貨 ETF 有轉倉成本",
                    "稀缺資產的長期邏輯，未必等於期貨 ETF 的長期報酬（正價差時轉倉會虧損）。"))
    return out


# ---------------------------------------------------------------- 決策日誌
JOURNAL = BASE / "journal.csv"
JOURNAL_COLS = ["日期", "代號", "名稱", "價格", "分類", "長期趨勢", "檢查清單", "計畫部位(元)", "股數",
                "停損價", "進場理由", "反方理由／看錯的訊號", "檢討（之後回填）"]


def load_journal():
    if not JOURNAL.exists():
        return pd.DataFrame(columns=JOURNAL_COLS)
    return pd.read_csv(JOURNAL, dtype={"代號": str}, encoding="utf-8-sig")


def save_journal(df):
    df.to_csv(JOURNAL, index=False, encoding="utf-8-sig")


def position_size(capital, price, max_pct, stop_pct, risk_pct):
    """單檔上限與單筆風險，兩者取小。回傳 dict。"""
    if not price or price <= 0:
        return {}
    by_cap = capital * max_pct / 100
    risk_amount = capital * risk_pct / 100
    by_risk = risk_amount / (stop_pct / 100) if stop_pct > 0 else by_cap
    amount = min(by_cap, by_risk)
    lots = int(amount // (price * 1000))
    shares = lots * 1000 if lots >= 1 else int(amount // price)  # 不足一張就用零股
    value = shares * price
    return {"金額": value, "股數": shares, "張數": shares / 1000, "占資金%": value / capital * 100 if capital else 0,
            "停損價": price * (1 - stop_pct / 100), "停損虧損": value * stop_pct / 100,
            "跌30%虧損": value * 0.3, "跌50%虧損": value * 0.5,
            "限制來源": "單檔上限" if by_cap <= by_risk else "單筆風險"}
