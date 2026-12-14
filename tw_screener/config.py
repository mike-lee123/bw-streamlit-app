"""篩選條件設定。要改門檻，只改這個檔案。"""

CFG = {
    # ---------- 個股：基本面 ----------
    "rev_months": 3,              # 看最近幾個月的月營收
    "rev_yoy_min": 18.0,          # 營收年增率門檻（%）
    "rev_yoy_mode": "each",       # "each"=每個月都要大於門檻；"avg"=平均大於門檻
    "gm_improve_quarters": 2,     # 毛利率連續改善幾季（2 = Q1<Q2<Q3）
    "roe_min": 14.0,              # 近四季 ROE 門檻（%）
    "ocf_positive": True,         # 今年累計營業現金流要大於 0
    "include_financials": False,  # 金融股沒有毛利率，預設排除

    # ---------- 個股：籌碼 ----------
    "inst_days": 5,               # 法人看最近幾個交易日
    "inst_min_buy_days": 3,       # 至少幾天是買超
    "big_holder_weeks": 4,        # 千張大戶和幾週前比
    "big_holder_max_drop": 0.5,   # 持股比例最多可以下降幾個百分點，超過算「鬆動」
    "big_holder_min_pct": None,   # 千張大戶持股下限（%），None 表示不限

    # ---------- 個股：技術面（週線、月線、整理區） ----------
    "price_source": "finmind",    # 歷史日 K 來源："finmind" 或 "yahoo"
    "yahoo_adjust": True,         # Yahoo 用還原股價（除權息不會造成均線缺口）
    "price_years": 3,
    "box_days": 20,               # 日線整理區：最近幾個交易日
    "box_max_width": 0.15,        # 區間高低差小於 15% 才算整理
    "box_weeks": 8,               # 週線整理區：最近幾週
    "breakout_vol_mult": 1.5,     # 帶量 = 成交量 ≥ 20 日均量 × 1.5
    "near_box_top": 0.03,         # 距離區間上緣 3% 以內算「接近突破」
    "overextended": 0.15,         # 股價高於 20 日均線 15% 以上算過熱

    # ---------- ETF ----------
    "etf_min_aum_e8": 20,         # 規模下限（億元）
    "etf_min_volume_lots": 500,   # 當日成交量下限（張）
    "etf_max_abs_premium": 1.0,   # 折溢價絕對值上限（%）
    "etf_max_fee": None,          # 總費用率上限（%），需填 etf_manual.csv
    "etf_max_te": None,           # 追蹤誤差上限（%），需填 etf_manual.csv
    "etf_dividend_freq": None,    # 例如 ["月配", "季配"]；None 表示不限
    # 下面五層可留空（不限），或填清單，例如 "etf_asset": ["股票"]
    "etf_asset": None,
    "etf_region": None,
    "etf_theme": None,
    "etf_strategy": None,
    "etf_risk": None,
    "etf_detail_max": 30,         # 最多抓幾檔 ETF 的歷史價格與配息（省 API 額度）
    "etf_flow_days": 20,          # 資金流向看幾天（需要累積每日快照）
}

# ETF 主題 → 個股產業（用來把「資金流入的主題」對回個股）
THEME_TO_INDUSTRY = {
    "半導體": ["半導體業"],
    "AI": ["半導體業", "電腦及週邊設備業", "電子零組件業", "通信網路業", "其他電子業", "資訊服務業", "數位雲端"],
    "科技": ["半導體業", "電腦及週邊設備業", "電子零組件業", "光電業", "通信網路業", "其他電子業", "電子通路業", "資訊服務業"],
    "通訊網通": ["通信網路業"],
    "金融": ["金融保險", "金融業"],
    "航運": ["航運業"],
    "電動車": ["汽車工業", "電機機械", "電子零組件業", "電器電纜"],
    "生技": ["生技醫療業", "化學生技醫療"],
    "ESG": ["綠能環保", "油電燃氣業"],
}
