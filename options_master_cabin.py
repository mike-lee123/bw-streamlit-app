# -*- coding: utf-8 -*-
"""第 29 艙「🦅 選擇權大師艙（四重共振）」（由 sync_box_options.py 從 桌面\\箱型整理\\A.txt 產生，請勿直接修改）。

原始程式：併武大聯軍選擇權核心決策終端 V6.9.9（BW_OptionsMaster_V6.9.9_QuadResonance）。
全球 AI 變盤預測、台積電 ADR 折溢價、台指選擇權（TXO）大師階梯防線、大聯軍四重籌碼共振掃描（可上傳集保股權分散表）。
教學與研究用途，不構成投資建議。
"""
import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import time
import io
import re
from datetime import datetime

# ==============================================================================
# 🛡️ 併武大聯軍四重籌碼共振完全體終端 V6.9.9 (BW_OptionsMaster_V6.9.9_QuadResonance.py)
# ==============================================================================

# ==========================================
# 0. 美股與 ADR 即時數據自動抓取與 AI 變盤預測模組
# ==========================================
@st.cache_data(ttl=300)  # 5分鐘內快取，兼顧即時性與防鎖IP
def fetch_us_market_live_data():
    tickers = {
        "TSM": "TSM",          # 台積電 ADR
        "SOX": "^SOX",          # 費城半導體指數
        "NASDAQ": "^IXIC",      # 那斯達克綜合指數
        "DJIA": "^DJI",         # 道瓊工業指數
        "USDTWD": "TWD=X",      # 美元兌台幣匯率
        "US10Y": "^TNX"         # 美債10年期殖利率 (科技股地心引力)
    }
    results = {}
    for key, symbol in tickers.items():
        try:
            ticker_obj = yf.Ticker(symbol)
            hist = ticker_obj.history(period="5d") # 抓取5天以利計算精準漲跌
            if not hist.empty and len(hist) >= 2:
                current_price = hist['Close'].iloc[-1]
                prev_price = hist['Close'].iloc[-2]
                pct_change = ((current_price - prev_price) / prev_price) * 100
                results[key] = {"price": current_price, "change": pct_change, "history": hist['Close'].tolist()}
            else:
                results[key] = {"price": 0.0, "change": 0.0, "history": [0.0]*5}
        except:
            results[key] = {"price": 0.0, "change": 0.0, "history": [0.0]*5}
            
    # 自動獲取昨日台灣台積電收盤價作為預設值
    try:
        tw_tsmc = yf.Ticker("2330.TW").history(period="1d")
        results["2330"] = tw_tsmc['Close'].iloc[-1] if not tw_tsmc.empty else 1100.0
    except:
        results["2330"] = 1100.0
        
    return results

def calculate_ai_global_predictions(live_data):
    """
    🔮 併武量化 AI 變盤預測引擎
    利用跨市場多因子、美債引力乖離及台股現貨領先機制，推算當晚美股開盤勝率與震盪區間
    """
    predictions = {}
    
    # 提取安全預設，防止 live_data 缺件漏項
    def get_live_chg(k): return live_data[k]["change"] if k in live_data else 0.0
    def get_live_price(k): return live_data[k]["price"] if k in live_data else 0.0
    
    sox_chg = get_live_chg("SOX")
    nas_chg = get_live_chg("NASDAQ")
    tsm_chg = get_live_chg("TSM")
    us10y = get_live_price("US10Y")
    
    # 1. 費城半導體 (SOX) 變盤預測
    sox_base_prob = 52.0 + (tsm_chg * 2.5) - (us10y * 0.5)
    sox_prob = max(5.0, min(95.0, sox_base_prob))
    sox_current = get_live_price("SOX") if get_live_price("SOX") != 0.0 else 5000.0
    predictions["SOX"] = {
        "prob": sox_prob,
        "ai_support": sox_current * (1 - 0.012),
        "ai_resistance": sox_current * (1 + 0.015),
        "status": "🔥 強勢多頭爆發" if sox_prob > 70 else ("🚨 空頭引力束縛" if sox_prob < 35 else "⚖️ 區間動能積蓄")
    }
    
    # 2. 那斯達克 (NASDAQ) 變盤預測
    nas_base_prob = 51.5 + (sox_chg * 0.4) - (us10y * 0.8)
    nas_prob = max(5.0, min(95.0, nas_base_prob))
    nas_current = get_live_price("NASDAQ") if get_live_price("NASDAQ") != 0.0 else 18000.0
    predictions["NASDAQ"] = {
        "prob": nas_prob,
        "ai_support": nas_current * (1 - 0.009),
        "ai_resistance": nas_current * (1 + 0.011),
        "status": "🚀 趨勢動能起飛" if nas_prob > 65 else ("📉 乖離修正警戒" if nas_prob < 40 else "⚖️ 橫盤換手洗盤")
    }
    
    # 3. 道瓊工業 (DJIA) 變盤預測
    djia_base_prob = 50.5 + (nas_chg * -0.2 if nas_chg > 1 else nas_chg * 0.3)
    djia_prob = max(5.0, min(95.0, djia_base_prob))
    djia_current = get_live_price("DJIA") if get_live_price("DJIA") != 0.0 else 40000.0
    predictions["DJIA"] = {
        "prob": djia_prob,
        "ai_support": djia_current * (1 - 0.007),
        "ai_resistance": djia_current * (1 + 0.008),
        "status": "🏦 價值防禦啟動" if djia_prob > 60 else "⚖️ 籌碼平穩沉澱"
    }
    
    # 4. 台積電 ADR (TSM) 變盤預測
    fx = get_live_price("USDTWD") if get_live_price("USDTWD") != 0.0 else 32.5
    tw_close = live_data["2330"] if "2330" in live_data else 1000.0
    tsm_price = get_live_price("TSM") if get_live_price("TSM") != 0.0 else 170.0
    adr_equivalent = (tsm_price * fx) / 5
    premium_rate = ((adr_equivalent - tw_close) / tw_close) * 100
    
    tsm_base_prob = 50.0 + (premium_rate * -1.2 if premium_rate > 8 else premium_rate * 1.5) + (sox_chg * 0.5)
    tsm_prob = max(5.0, min(95.0, tsm_base_prob))
    predictions["TSM"] = {
        "prob": tsm_prob,
        "ai_support": tsm_price * (1 - 0.015),
        "ai_resistance": tsm_price * (1 + 0.018),
        "status": "🦅 大師絕佳套利點" if tsm_prob > 72 else ("⚠️ 謹防利多出盡折價" if tsm_prob < 38 else "⚖️ 隨現貨平穩對齊")
    }
    
    return predictions

# ==========================================
# 1. 大聯軍戰略分流清單 (V6.9.9 終極強固版)
# ==========================================
STRATEGIC_GROUPS = {
    "大聯軍 - 半導體/電子/傳產/航運": [
        "1301", "1326", "3483", "3138", "1582", "4956", "6143", "6176", "5347", "3374", 
        "1101", "1102", "1216", "1303", "1319", "1402", "1476", "1504", "1513", "1560", 
        "1590", "1605", "1795", "1802", "2002", "2006", "2027", "2105", "2206", "2207", 
        "2301", "2303", "2308", "2313", "2317", "2324", "2327", "2330", "2344", "2345", 
        "2354", "2357", "2360", "2377", "2379", "2382", "2383", "2385", "2395", "2404", 
        "2408", "2409", "2412", "2449", "2454", "2474", "2603", "2609", "2610", "2615", 
        "2618", "2912", "3008", "3017", "3019", "3034", "3035", "3037", "3045", "3081", 
        "3231", "3653", "3661", "3665", "3702", "3711", "4904", "4919", "4938", "4958", 
        "6505", "6669", "7769", "6937", "7768", "6855", "4949", "3227", "4749", "4772", 
        "4908", "2451", "4931", "6409", "6197", "3015", "3211", "6285", "6271", "6449", 
        "6597", "6980", "3406", "3450", "8210", "3583", "2492", "6442", "6223", "2328", 
        "4971", "6257", "4979", "6451", "3163", "3224", "6146", "6515", "6163", "3363", 
        "4909", "2211", "2458", "6139", "2481", "6412", "3014"
    ],
    
    "大聯軍 - 光學鏡頭/通訊/蘋果供應鏈": [
        "2439", "2455", "3294", "3376", "3227", "3504", "3630", "3645", "3694", "6456", 
        "6269", "6517", "8039", "6742", "6789", "4938", "6209"
    ],
    
    "大聯軍 - 核心/高股息 ETF 群": [
        "0050", "0052", "00981A", "00403A", 
        "0051", "0053", "0055", "0056", "006203", "006204", "006208", 
        "00692", "00701", "00713", "00728", "00730", "00731", "00733", "00850", "00878", 
        "00881", "00891", "00892", "00894", "00896", "00900", "00901", "00904", 
        "00905", "00907", "00912", "00915", "00918", "00919", "00921", "00922", "00923", 
        "00927", "00930", "00932", "00934", "00935", "00936", "00939", "00940", 
        "00943", "00944", "00946"
    ],
    
    "併武特選波段軍刀 (含德淵)": ["4720", "3227", "2354", "4749", "4772", "4908"],
    
    "大聯軍 - 金融/金控防禦群": [
        "2809", "2880", "2881", "2882", "2883", "2884", "2885", "2886", "2887", "2891", 
        "2892", "5871", "5880"
    ]
}

ZHTW_MAP = {
    "1101": "台泥", "1102": "亞泥", "1216": "統一", "1301": "台塑", "1303": "南亞",
    "1319": "東陽", "1326": "台化", "1402": "遠東新", "1476": "儒鴻", "1504": "東元",
    "1513": "中興電", "1560": "中砂", "1590": "亞德客-KY", "1605": "華新", "1795": "美時",
    "1802": "台玻", "2002": "中鋼", "2006": "東鋼", "2027": "大成鋼", "2105": "正新",
    "2206": "三陽工業", "2207": "和泰車", "2301": "光寶科", "2303": "聯電", "2308": "台達電",
    "2313": "華通", "2317": "鴻海", "2324": "仁寶", "2327": "國巨", "2330": "台積電",
    "2344": "華邦電", "2345": "智邦", "2354": "鴻準", "2357": "華碩", "2360": "致茂", 
    "2377": "微星", "2379": "瑞昱", "2382": "廣達", "2383": "台光電", "2385": "群光", 
    "2395": "研華", "2404": "漢唐", "2408": "南亞科", "2409": "友達", "2412": "中華電", 
    "2449": "京元電子", "2454": "聯發科", "2474": "可成", "2467": "志聖", "2603": "長榮", "2609": "陽明", 
    "2610": "華航", "2615": "萬海", "2618": "長榮航", "2809": "京城銀", "2880": "華南金", 
    "2881": "富邦金", "2882": "國泰金", "2883": "開發金", "2884": "玉山金", "2885": "元大金", 
    "2886": "兆豐金", "2887": "台新金", "2891": "集中金", "2892": "第一金", "2912": "統一超", 
    "3008": "大立光", "3017": "奇鋐", "3034": "聯詠", "3035": "智原", "3037": "欣興", 
    "3045": "台灣大", "3081": "聯亞光", "3231": "緯創", "3653": "健策", "3661": "世芯-KY", 
    "3665": "貿聯-KY", "3702": "大聯大", "3711": "日月光投控", "4904": "遠傳", "4919": "新唐", 
    "4938": "和碩", "4958": "臻鼎-KY", "5871": "中租-KY", "5880": "合庫金", "6505": "台塑化", 
    "6669": "緯穎", "3227": "原相", "4749": "新應材", "4772": "台特化", "4720": "德淵", 
    "4908": "前鼎", "7768": "頌勝", "6937": "天虹", "6855": "數泓科", "4949": "有成精密",
    "2451": "創見", "4931": "新盛力", "6409": "旭隼", "6197": "佳必琪", "3015": "全漢", 
    "7769": "鴻勁", "3211": "順達", "6285": "啟碁", "6271": "同欣電", "6449": "鈺邦", 
    "6597": "立誠", "6980": "鐳洋科技", "3406": "玉晶光", "3450": "聯鈞", "8210": "勤誠", 
    "3583": "辛耘", "3019": "亞光", "2492": "華新科", "6442": "光盛", "6223": "旺矽", 
    "2328": "廣宇", "4971": "IET-KY", "6257": "矽格", "4979": "華星光", "6451": "訊芯-KY", 
    "3163": "波若威", "3224": "三顧", "6146": "耕興", "6515": "穎崴", "6163": "華電網", 
    "3363": "上詮", "4909": "前鼎", "2211": "長榮鋼", "2458": "義隆", "6139": "亞翔", 
    "2481": "強茂", "6412": "群電", "3014": "聯陽", "5347": "世界先進", 
    "3483": "力致", "4956": "光鋐", "3138": "耀登", "1582": "信錦", "6143": "振曜", "6176": "瑞儀",
    "3374": "精材",
    "1229": "聯華", "3715": "定穎投控", "5475": "德宏", "3443": "創意", "3675": "德微",
    "5425": "台半", "2486": "一詮", "3491": "聯亞", "2367": "燿華", "2355": "敬鵬",
    "6274": "台燿", "2314": "台揚", "7915": "福基創新", "7822": "頌勝生技", "3042": "晶技",
    "6202": "盛群", "3189": "景碩", "3529": "力旺", "8358": "金居", "3167": "大量",
    "3563": "牧德", "8046": "南電", "4739": "康普", "8299": "群聯", "3580": "級友",
    "6706": "惠特", "3131": "弘塑", "3595": "健亞", "7734": "敏盛設備", "7751": "日商先進", 
    "3680": "家登", "8028": "昇陽半", "5234": "達興材料", "1717": "東聯", "1773": "勝一", 
    "5434": "崇越", "5536": "聖暉*", "6830": "汎銓", "3587": "閎康", 
    "6213": "聯茂", "1815": "富喬",
    "2439": "美律", "2455": "全新", "3294": "英濟", "3376": "新日興", "3504": "揚明光",
    "3630": "新鉅光", "3645": "達邁", "3694": "海華", "6456": "GIS-KY", "6269": "台郡",
    "6517": "保勝光學", "8039": "台虹", "6742": "澤米", "6789": "采鈺", "6209": "今國光"
}

for ec in ["0050", "0051", "0052", "0053", "0055", "0056", "006203", "006204", "006208", "00692", "00701", "00713", "00728", "00730", "00731", "00733", "00850", "00878", "00881", "00891", "00892", "00894", "00896", "00900", "00901", "00904", "00905", "00907", "00912", "00915", "00918", "00919", "00921", "00922", "00923", "00927", "00930", "00932", "00934", "00935", "00936", "00939", "00940", "00943", "00944", "00946", "00981A", "00403A"]:
    if ec not in ZHTW_MAP: ZHTW_MAP[ec] = "精選大聯軍ETF"
ZHTW_MAP.update({"0050": "元大台灣50", "0052": "富邦科技", "006208": "富邦台50", "0056": "元大高股息", "00878": "國泰永續高股息", "00919": "群益台灣精選高股息", "00981A": "復華主動大臺灣", "00403A": "特選大聯軍科技ETF"})

# 上櫃名單隔離區 (🎯 3374 精材已完美移入此區對齊)
OTC_LIST = [
    "1815", "3081", "3131", "3163", "3211", "3224", "3227", "3363", "3491", "3529", 
    "3580", "3587", "3595", "3675", "3680", "4720", "4749", "4772", "4908", "4909", 
    "4931", "4971", "4979", "5347", "5425", "5475", "5536", "6146", "6163", "6223", 
    "6274", "6597", "6980", "7734", "7751", "7768", "7822", "7915", "8069", "8299",
    "3090", "5498", "8043", "3624", "3441", "4939", "6174", "3362", "8071", "3290", 
    "5410", "3236", "3152", "3303", "5457", "8042", "6465", "7722", "6510", "4113", 
    "4166", "3296", "5450", "7749", "3285", "6130", "4442", "5455",
    "6143", "3483", "6855", "8358", "3294", "3504", "3630", "6517", "6742",
    "3374"  # 🦅 精材上櫃身份錨定
]

# ==========================================
# 1.5 台灣集保所股權分散表自動化解析引擎 (超級強固相容版)
# ==========================================
def process_tdcc_shareholders_data(file_bytes):
    try:
        try:
            tdcc_df = pd.read_csv(io.BytesIO(file_bytes), dtype=str)
        except:
            tdcc_df = pd.read_csv(io.BytesIO(file_bytes), encoding="big5", dtype=str)
            
        tdcc_df.columns = [str(c).strip() for c in tdcc_df.columns]
        
        col_id = None       
        col_class = None    
        col_ratio = None    
        
        for c in tdcc_df.columns:
            if "代號" in c or "Code" in c or "STOCK" in c:
                col_id = c
            elif "分級" in c or "Class" in c:
                col_class = c
            elif "比例" in c or "Ratio" in c or "百分比" in c or "%" in c:
                col_ratio = c
                
        if not col_id or not col_class or not col_ratio:
            return {}, {}
            
        tdcc_df[col_id] = tdcc_df[col_id].str.strip()
        tdcc_df[col_class] = pd.to_numeric(tdcc_df[col_class], errors='coerce')
        tdcc_df[col_ratio] = pd.to_numeric(tdcc_df[col_ratio], errors='coerce')
        
        df_400 = tdcc_df[tdcc_df[col_class] >= 11].groupby(col_id)[col_ratio].sum().to_dict()
        df_1000 = tdcc_df[tdcc_df[col_class] == 15].groupby(col_id)[col_ratio].sum().to_dict()
        
        return df_400, df_1000
    except:
        return {}, {}

# ==========================================
# 2. 併武核心運算引擎 (多重濾網與大師能量學系統整合版)
# ==========================================
def calculate_bw_ultimate_metrics(df):
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex): 
        df.columns = df.columns.get_level_values(0)
        
    df['MA5'] = df['Close'].rolling(min(len(df), 5)).mean()
    df['MA10'] = df['Close'].rolling(min(len(df), 10)).mean()
    df['MA20'] = df['Close'].rolling(min(len(df), 20)).mean()
    df['MA60'] = df['Close'].rolling(min(len(df), 60)).mean()
    df['MA120'] = df['Close'].rolling(min(len(df), 120)).mean()
    df['Vol_5MA'] = df['Volume'].rolling(min(len(df), 5)).mean()
    df['MA377'] = df['Close'].rolling(min(len(df), 377)).mean()
    
    df['Day_Range'] = (df['High'] - df['Low']).replace(0, 1)
    df['Body_Dir'] = df['Close'] - df['Open']
    df['Net_Force'] = df['Body_Dir'] / df['Day_Range']
    df['Raw_Chip_Force'] = df['Net_Force'] * df['Volume']
    
    df['Chip_Conc_5D'] = (df['Raw_Chip_Force'].rolling(5).sum() / df['Volume'].rolling(5).sum().replace(0, 1)) * 100
    df['Chip_Conc_20D'] = (df['Raw_Chip_Force'].rolling(20).sum() / df['Volume'].rolling(20).sum().replace(0, 1)) * 100
    
    df['Chip_Conc_5D'] = df['Chip_Conc_5D'].fillna(0.0)
    df['Chip_Conc_20D'] = df['Chip_Conc_20D'].fillna(0.0)
    
    ema53 = df['Close'].ewm(span=53, adjust=False).mean()
    ema54 = df['Close'].ewm(span=54, adjust=False).mean()
    df['Master_MACD_Line'] = ema53 - ema54
    df['Master_Signal_Line'] = df['Master_MACD_Line'].ewm(span=55, adjust=False).mean()
    df['Master_MACD_Hist'] = df['Master_MACD_Line'] - df['Master_Signal_Line']
    
    df['BB_Mid'] = df['MA20']
    df['BB_Std'] = df['Close'].rolling(20).std()
    df['BB_Upper'] = df['BB_Mid'] + (df['BB_Std'] * 2)
    df['BB_Lower'] = df['BB_Mid'] - (df['BB_Std'] * 2)
    df['BB_Width'] = (df['BB_Upper'] - df['BB_Lower']) / df['BB_Mid']
    
    df['Rolling_High_20'] = df['High'].rolling(window=20, min_periods=1).max()
    df['Hit_High'] = df['High'] >= df['Rolling_High_20'].shift(1)
    df['Recent_New_High'] = df['Hit_High'].rolling(window=10, min_periods=1).max()
    
    actual_k_window = min(len(df), 377)
    low_p = df['Low'].rolling(window=actual_k_window, min_periods=1).min()
    high_p = df['High'].rolling(window=actual_k_window, min_periods=1).max()
    df['RSV'] = 100 * (df['Close'] - low_p) / (high_p - low_p).replace(0, 1)
    df['K377'] = df['RSV'].ewm(com=2, adjust=False).mean()
    df['D377'] = df['K377'].ewm(com=2, adjust=False).mean()
    df['J377'] = 3 * df['K377'] - 2 * df['D377']
    
    return df

# ==========================================
# 3. 四正四誤戰術與大師階梯決策系統
# ==========================================
def get_bw_four_principles_analysis(df, buffer_percent=0.015):
    last = df.iloc[-1]
    prev = df.iloc[-2]
    
    c_close = float(last['Close'])
    c_open = float(last['Open'])
    c_volume = float(last['Volume'])
    c_vol_5ma = float(last['Vol_5MA'])
    
    c_ma5 = float(last['MA5'])
    c_ma10 = float(last['MA10']) if not pd.isna(last['MA10']) else c_close
    c_ma20 = float(last['MA20'])
    c_ma60 = float(last['MA60'])
    c_ma120 = float(last['MA120'])
    c_ma377 = float(last['MA377']) if not pd.isna(last['MA377']) else c_ma120
    c_master_hist = float(last['Master_MACD_Hist'])
    
    c_bbu = float(last['BB_Upper'])
    c_bbw = float(last['BB_Width'])
    
    c_k = float(last['K377'])
    c_d = float(last['D377'])
    is_recent_high = bool(last['Recent_New_High'])
    
    score = sum([c_close > c_ma20, c_close > c_ma60, c_close > c_ma120, c_k > c_d]) * 25
    
    rolling_max_60 = float(df['Close'].rolling(min(len(df), 60)).max().iloc[-1])
    t_stop = round(rolling_max_60 * 0.90, 2)
    
    if c_close > c_ma377:
        gravity_status = "🟢 脫離引力飛行"
    else:
        gravity_status = "🔴 受引力束縛"
        
    root = int(np.floor(np.sqrt(c_close)))
    master_support = root ** 2
    master_resistance = (root + 1) ** 2
    
    defense = "🛡️ 軌道安全"
    if c_close < c_ma20: defense = "⚠️ 跌破月線 (停止加碼)"
    if c_close < t_stop: defense = "🚨 絕對停損(全砍)"
    
    status = "波段觀望"
    
    if is_recent_high:
        broke_ma5 = c_close < c_ma5 and float(prev['Close']) >= float(prev['MA5'])
        # 🟢 【校對修正】原 JavaScript 風格的 && 已 100% 更正為 Python 運算子 and
        broke_bbu = c_close < c_bbu and float(prev['Close']) >= float(prev['BB_Upper'])
        if broke_ma5 or broke_bbu:
            status = "🚨 高檔捨得 (波段停利)"
            
    if status == "波段觀望" and c_close > c_bbu and c_volume > (c_vol_5ma * 1.8) and c_k > c_d and c_k < 70:
        status = "🚀 布林突破 (低檔取得)"
        
    elif status == "波段觀望" and c_close > c_ma60 and c_k > c_d:
        near_ma10 = abs(c_close - c_ma10) / c_ma10 <= buffer_percent
        near_ma20 = abs(c_close - c_ma20) / c_ma20 <= buffer_percent
        if (near_ma10 or near_ma20) and c_close >= c_open:
            status = "🏺 回測均線 (戰略買點)"
            
    if status in ["波段觀望", "🔥 強勢持有", "⚡ 動能銜接"] and c_close > c_ma377 and c_master_hist > 0 and c_close > c_ma5:
        status = "🦅 大師起飛 (買進續報)"
            
    if status == "波段觀望":
        if score == 100: status = "🔥 強勢持有"
        elif score == 75: status = "⚡ 動能銜接"
        
    return int(score), status, t_stop, defense, round(float(last['J377']), 1), round(c_bbw, 3), gravity_status, master_support, master_resistance, round(float(last['Chip_Conc_5D']), 1), round(float(last['Chip_Conc_20D']), 1)

# ==========================================
# 4. 併武台指選擇權 (TXO) 決策核心引擎
# ==========================================
def calculate_txo_master_strikes(taiex_close, ai_preds, safety_level=1, trade_side="賣方 (Short)"):
    root = int(np.floor(np.sqrt(taiex_close)))
    
    sox_prob = ai_preds["SOX"]["prob"] if "SOX" in ai_preds else 50.0
    tsm_prob = ai_preds["TSM"]["prob"] if "TSM" in ai_preds else 50.0
    avg_bull_prob = (sox_prob + tsm_prob) / 2
    
    shift_put = safety_level
    shift_call = safety_level
    
    if trade_side == "賣方 (Short)":
        if avg_bull_prob > 65:     
            shift_put = max(0, shift_put - 1)
            shift_call += 1
        elif avg_bull_prob < 35:   
            shift_put += 1
            shift_call = max(0, shift_call - 1)
            
        final_support = (root - shift_put) ** 2
        final_resistance = (root + 1 + shift_call) ** 2
    else:
        if avg_bull_prob > 60:     
            shift_call = safety_level
            shift_put = safety_level + 1
        elif avg_bull_prob < 40:   
            shift_put = safety_level
            shift_call = safety_level + 1
        else:
            shift_put = safety_level + 1
            shift_call = safety_level + 1
            
        final_support = (root - shift_put) ** 2
        final_resistance = (root + 1 + shift_call) ** 2
        
    sel_put_strike = int(round(final_support / 100) * 100)
    sel_call_strike = int(round(final_resistance / 100) * 100)
    
    if sel_put_strike >= sel_call_strike:
        sel_put_strike = int(round((taiex_close - 200) / 100) * 100)
        sel_call_strike = int(round((taiex_close + 200) / 100) * 100)
        
    return sel_put_strike, sel_call_strike, avg_bull_prob

def get_txo_estimated_premium(put_strike, call_strike, current_taiex, trade_side="賣方 (Short)", vix=18.5):
    dist_p = abs(current_taiex - put_strike) / current_taiex
    dist_c = abs(call_strike - current_taiex) / current_taiex
    vix_factor = vix / 18.5
    
    if trade_side == "賣方 (Short)":
        put_premium = max(4.0, round((55 - (dist_p * 1400)) * vix_factor, 1))
        call_premium = max(4.0, round((55 - (dist_c * 1400)) * vix_factor, 1))
    else:
        put_premium = max(6.0, round((75 - (dist_p * 1600)) * vix_factor, 1))
        call_premium = max(6.0, round((75 - (dist_c * 1600)) * vix_factor, 1))
        
    return put_premium, call_premium

# ==========================================
# 5. Streamlit UI 中央控制整合控制台
# ==========================================


def render_options_master_cabin():
    # 族群清單複製一份：上傳的自訂清單只在這次執行有效，不會寫進全域（雲端上別人看不到）
    groups = {k: list(v) for k, v in STRATEGIC_GROUPS.items()}

    st.subheader("🛡️ 併武大聯軍選擇權核心決策終端 V6.9.9 (四重共振完全體)")

    with st.spinner("🌍 正在自動同步全球宏觀經濟與 ADR 最新即時數據..."):
        live_us_data = fetch_us_market_live_data()
        ai_preds = calculate_ai_global_predictions(live_us_data)

    # ─── 🔮 🛡️ 【全域安全熔斷錨定檢查】 ───
    for ticker_key, default_price in [("SOX", 5000.0), ("NASDAQ", 18000.0), ("DJIA", 40000.0), ("TSM", 170.0)]:
        if ticker_key not in ai_preds:
            ai_preds[ticker_key] = {
                "prob": 50.0,
                "ai_support": default_price * 0.98,
                "ai_resistance": default_price * 1.02,
                "status": "⚖️ 數據傳輸波動保底"
            }

    # ─── 🔮 併武全球 AI 動能變盤預測控制台 (全局共享) ───
    st.write("### 🔮 併武全球 AI 動能變盤預測控制台")
    pred_col1, pred_col2, pred_col3, pred_col4 = st.columns(4)

    with pred_col1:
        st.markdown(f"""
    <div style='background-color:#1e1e1e; padding:15px; border-radius:10px; border-left: 5px solid #ff9100;'>
        <h5 style='margin:0; color:#aaa;'>💻 費城半導體 (SOX)</h5>
        <h2 style='margin:5px 0; color:#fff;'>{live_us_data['SOX']['price']:.2f} <span style='font-size:14px; color:#ff9100;'>{live_us_data['SOX']['change']:+.2f}%</span></h2>
        <p style='margin:0; font-size:13px; color:#fff;'>🔮 變盤上漲概率：<b>{ai_preds['SOX']['prob']:.1f}%</b></p>
        <p style='margin:0; font-size:12px; color:#888;'>AI 區間：{ai_preds['SOX']['ai_support']:.1f} - {ai_preds['SOX']['ai_resistance']:.1f}</p>
        <span style='font-size:11px; font-weight:bold; color:#ff9100;'>{ai_preds['SOX']['status']}</span>
    </div>
    """, unsafe_allow_html=True)

    with pred_col2:
        st.markdown(f"""
    <div style='background-color:#1e1e1e; padding:15px; border-radius:10px; border-left: 5px solid #00e5ff;'>
        <h5 style='margin:0; color:#aaa;'>🚀 那斯達克 (NASDAQ)</h5>
        <h2 style='margin:5px 0; color:#fff;'>{live_us_data['NASDAQ']['price']:.2f} <span style='font-size:14px; color:#00e5ff;'>{live_us_data['NASDAQ']['change']:+.2f}%</span></h2>
        <p style='margin:0; font-size:13px; color:#fff;'>🔮 變盤上漲概率：<b>{ai_preds['NASDAQ']['prob']:.1f}%</b></p>
        <p style='margin:0; font-size:12px; color:#888;'>AI 區間：{ai_preds['NASDAQ']['ai_support']:.1f} - {ai_preds['NASDAQ']['ai_resistance']:.1f}</p>
        <span style='font-size:11px; font-weight:bold; color:#00e5ff;'>{ai_preds['NASDAQ']['status']}</span>
    </div>
    """, unsafe_allow_html=True)

    with pred_col3:
        st.markdown(f"""
    <div style='background-color:#1e1e1e; padding:15px; border-radius:10px; border-left: 5px solid #ffea00;'>
        <h5 style='margin:0; color:#aaa;'>🏦 道瓊工業 (DJIA)</h5>
        <h2 style='margin:5px 0; color:#fff;'>{live_us_data['DJIA']['price']:.2f} <span style='font-size:14px; color:#ffea00;'>{live_us_data['DJIA']['change']:+.2f}%</span></h2>
        <p style='margin:0; font-size:13px; color:#fff;'>🔮 變盤上漲概率：<b>{ai_preds['DJIA']['prob']:.1f}%</b></p>
        <p style='margin:0; font-size:12px; color:#888;'>AI 區間：{ai_preds['DJIA']['ai_support']:.1f} - {ai_preds['DJIA']['ai_resistance']:.1f}</p>
        <span style='font-size:11px; font-weight:bold; color:#ffea00;'>{ai_preds['DJIA']['status']}</span>
    </div>
    """, unsafe_allow_html=True)

    with pred_col4:
        st.markdown(f"""
    <div style='background-color:#1e1e1e; padding:15px; border-radius:10px; border-left: 5px solid #00e676;'>
        <h5 style='margin:0; color:#aaa;'>🦅 台積電 ADR (TSM)</h5>
        <h2 style='margin:5px 0; color:#fff;'>{live_us_data['TSM']['price']:.2f} <span style='font-size:14px; color:#00e676;'>{live_us_data['TSM']['change']:+.2f}%</span></h2>
        <p style='margin:0; font-size:13px; color:#fff;'>🔮 變盤上漲概率：<b>{ai_preds['TSM']['prob']:.1f}%</b></p>
        <p style='margin:0; font-size:12px; color:#888;'>AI 區間：{ai_preds['TSM']['ai_support']:.2f} - {ai_preds['TSM']['ai_resistance']:.2f}</p>
        <span style='font-size:11px; font-weight:bold; color:#00e676;'>{ai_preds['TSM']['status']}</span>
    </div>
    """, unsafe_allow_html=True)

    # ─── 台積電 ADR 實時智能折溢價看板 ───
    st.markdown("##### 🔮 智能台積電 ADR 開盤折溢價決策")
    fx_rate = live_us_data["USDTWD"]["price"] if live_us_data["USDTWD"]["price"] != 0.0 else 32.5
    tw_tsmc_close = live_us_data["2330"]
    adr_equivalent = (live_us_data["TSM"]["price"] * fx_rate) / 5
    price_diff = adr_equivalent - tw_tsmc_close
    premium_rate = (price_diff / tw_tsmc_close) * 100

    c_adr1, c_adr2, c_adr3 = st.columns([1.5, 1.5, 2])
    with c_adr1:
        st.markdown(f"* **ADR換算台股合理價：** <span style='color:#0366d6;font-weight:bold;font-size:18px;'>{adr_equivalent:.2f} 元</span>", unsafe_allow_html=True)
        st.markdown(f"* **昨日台股台積電收盤：** **{tw_tsmc_close:.2f} 元**")
    with c_adr2:
        st.markdown(f"* **當前即時折溢價率：** <span style='color:#2e7d32;font-weight:bold;font-size:18px;'>{premium_rate:+.2f} %</span>", unsafe_allow_html=True)
        st.markdown(f"* **實質價差絕對金額：** **{price_diff:+.2f} 元**")
    with c_adr3:
        if price_diff > 10 and live_us_data['SOX']['change'] > 1.5:
            st.error("🔥 強烈多頭：美股半導體狂歡，預期台股今日大幅跳空開高！")
        elif price_diff > 2:
            st.success("📈 多頭補漲：預期開盤開高。注意抱緊持股。")
        elif price_diff < -10 or live_us_data['SOX']['change'] < -1.5:
            st.warning("🚨 空頭警戒：美股大殺，預期開盤大幅跳空開低補跌！")
        else:
            st.info("⚖️ 震盪平穩：折溢價處於合理區間，預期平盤附近開出。")

    # ─── 側邊欄控制項 ───
    st.sidebar.markdown("---")
    if st.sidebar.button("🔄 強制刷新全球最新即時行情"):
        fetch_us_market_live_data.clear()   # 只清這艙的美股行情快取
        st.rerun()

    st.sidebar.markdown("### 📥 自訂個股清單動態上傳")
    uploaded_file = st.sidebar.file_uploader("支援圖片、TXT或CSV個股清單", type=["png", "jpg", "jpeg", "txt", "csv"])

    custom_tickers = []
    if uploaded_file is not None:
        filename = uploaded_file.name.lower()
        if "txt" in filename or "csv" in filename:
            raw_bytes = uploaded_file.read()
            raw_text = raw_bytes.decode("utf-8", errors="ignore")
            custom_tickers = re.findall(r'\b\d{4}\b', raw_text)
        else:
            try:
                from PIL import Image
                img = Image.open(uploaded_file)
                import pytesseract
                img_text = pytesseract.image_to_string(img)
                custom_tickers = re.findall(r'\b\d{4}\b', img_text)
            except:
                try:
                    df_img = pd.read_csv(uploaded_file)
                    raw_str = "".join(df_img.astype(str).values.flatten())
                    custom_tickers = re.findall(r'\b\d{4}\b', raw_str)
                except:
                    st.sidebar.error("❌ 圖片核心元件未完整配置，請改用 TXT 或 CSV 上傳代號。")
                
        if custom_tickers:
            custom_tickers = sorted(list(set(custom_tickers)))
            groups["📂 使用者自訂上傳部隊"] = custom_tickers
            st.sidebar.success(f"🎉 成功匯入 {len(custom_tickers)} 檔個股！請至中央面板選擇族群。")

    # ─── 側邊欄集保股權分散表上傳 (記憶保險箱鎖定機制) ───
    st.sidebar.markdown("### 📊 集保股權分散表整合")
    tdcc_file = st.sidebar.file_uploader("請上傳台灣集保所官方股權分散 CSV 檔", type=["csv"])

    if "dict_400" not in st.session_state: st.session_state["dict_400"] = {}
    if "dict_1000" not in st.session_state: st.session_state["dict_1000"] = {}

    if tdcc_file is not None:
        tdcc_bytes = tdcc_file.read()
        d400, d1000 = process_tdcc_shareholders_data(tdcc_bytes)
        if d400:
            st.session_state["dict_400"] = d400
            st.session_state["dict_1000"] = d1000
            st.sidebar.success(f"🎉 成功鎖定集保記憶體！共導入 {len(d400)} 檔上市櫃長線大數據。")
        else:
            st.sidebar.error("❌ 集保 CSV 格式不符，請確認是否為集保所官方原始檔。")
    elif st.session_state["dict_400"]:
        st.sidebar.success(f"🔒 記憶保險箱鎖定中（共 {len(st.session_state['dict_400'])} 檔大戶數據）")

    st.write("---")

    # ==========================================
    # 🛡️ 雙分頁系統流向控制 (選擇權與現貨分流艙)
    # ==========================================
    tab_options, tab_stock = st.tabs(["⚔️ 併武選擇權大師交易艙", "📈 併武現貨大聯軍雷達"])

    # ──────────────────────────────────────────
    # 分頁 1：買賣雙棲 選擇權大師交易艙
    # ──────────────────────────────────────────
    with tab_options:
        st.write("### 🦅 併武台指選擇權 (TXO) 戰略外圍安全艙")
    
        try:
            taiex_df = yf.Ticker("^TWII").history(period="1d")
            current_taiex = taiex_df['Close'].iloc[-1] if not taiex_df.empty else 22150.0
        except:
            current_taiex = 22150.0
        
        st.markdown(f"#### 📊 當前台灣加權指數：<span style='color:#0366d6;font-weight:bold;font-size:22px;'>{current_taiex:.2f} 點</span> (同步自 Yahoo 財經)", unsafe_allow_html=True)
    
        oc1, oc2, oc3, oc4 = st.columns(4)
        with oc1:
            trade_side = st.radio("❶ 核心交易思維", ["賣方 (Short)", "買方 (Long)"])
        with oc2:
            if trade_side == "賣方 (Short)":
                op_intent = st.selectbox("❷ 戰術意圖鎖定", ["雙賣寬跨式策略 (Short Strangle)", "看不漲賣方策略 (Short Call)", "看不跌賣方策略 (Short Put)"])
            else:
                op_intent = st.selectbox("❷ 戰術意圖鎖定", ["雙買寬跨式策略 (Long Strangle)", "看大漲買方策略 (Long Call)", "看大跌買方策略 (Long Put)"])
        with oc3:
            safety_lvl = st.slider("❸ 大師階梯外推/緊貼級數", 0, 3, 1)
        with oc4:
            iv_vix = st.number_input("❹ 當前台股波動率 VIX", value=18.5, min_value=5.0, max_value=80.0, step=0.5)

        st.write("---")
    
        if st.button("⚔️ 啟動併武大師雙向選擇權防線推算", width='stretch'):
            put_strike, call_strike, avg_bull_prob = calculate_txo_master_strikes(current_taiex, ai_preds, safety_level=safety_lvl, trade_side=trade_side)
            put_p, call_p = get_txo_estimated_premium(put_strike, call_strike, current_taiex, trade_side=trade_side, vix=iv_vix)
        
            st.success(f"✅ 併武大師【{trade_side}】思維 ＆ 選擇權邊界推算成功！")
        
            res_oc1, res_oc2 = st.columns(2)
            put_card_title = "🟢 建議 Sell Put 支撐防線" if trade_side == "賣方 (Short)" else "🔵 建議 Buy Put 獵殺防線"
            call_card_title = "🔴 建議 Sell Call 壓力防線" if trade_side == "賣方 (Short)" else "🟣 建議 Buy Call 噴出防線"
            put_border_color = "#00e676" if trade_side == "賣方 (Short)" else "#2979ff"
            call_border_color = "#ff3d00" if trade_side == "賣方 (Short)" else "#d500f9"
        
            with res_oc1:
                st.markdown(f"""
            <div style='background-color:#1e1e1e; padding:20px; border-radius:10px; border-left: 8px solid {put_border_color};'>
                <h4 style='margin:0; color:#aaa;'>{put_card_title}</h4>
                <h1 style='margin:10px 0; color:{put_border_color};'>{put_strike} <span style='font-size:18px; color:#fff;'>點</span></h1>
                <p style='margin:0; font-size:15px; color:#fff;'>每口權利金點數：<b style='color:{put_border_color};'>{put_p}</b> 點 (約 NT$ {put_p*50:,.0f} 元)</p>
                <p style='margin:5px 0 0 0; font-size:12px; color:#888;'>距離目前現貨大盤：{((current_taiex - put_strike)/current_taiex)*100:.2f}%</p>
            </div>
            """, unsafe_allow_html=True)
            
            with res_oc2:
                st.markdown(f"""
            <div style='background-color:#1e1e1e; padding:20px; border-radius:10px; border-left: 8px solid {call_border_color};'>
                <h4 style='margin:0; color:#aaa;'>{call_card_title}</h4>
                <h1 style='margin:10px 0; color:{call_border_color};'>{call_strike} <span style='font-size:18px; color:#fff;'>點</span></h1>
                <p style='margin:0; font-size:15px; color:#fff;'>每口權利金點數：<b style='color:{call_border_color};'>{call_p}</b> 點 (約 NT$ {call_p*50:,.0f} 元)</p>
                <p style='margin:5px 0 0 0; font-size:12px; color:#888;'>距離目前現貨大盤：{((call_strike - current_taiex)/current_taiex)*100:.2f}%</p>
            </div>
            """, unsafe_allow_html=True)
            
            st.write("---")
            st.markdown("##### 🔮 併武大師戰術綜效回報")
        
            if trade_side == "賣方 (Short)":
                if "雙賣" in op_intent:
                    total_p = put_p + call_p
                    st.info(f"💰 **收租回報**：今日建立雙賣寬跨式策略，預計可穩收 **{total_p}** 點權利金（一口共計 **NT$ {total_p*50:,.0f}** 元）。只要大盤不突破兩側防線，時間價值 $\Theta$ 將全數歸你。")
                else:
                    p_val = call_p if "看不漲" in op_intent else put_p
                    st.info(f"💰 **收租回報**：今日建立單邊賣方策略，預計可穩收 **{p_val}** 點權利金（一口共計 **NT$ {p_val*50:,.0f}** 元）。")
            else:
                if "雙買" in op_intent:
                    total_cost = put_p + call_p
                    st.info(f"🚀 **以小博大回報**：今日建立雙買寬跨式策略，總權利金成本為 **{total_cost}** 點（一口共計 **NT$ {total_cost*50:,.0f}** 元）。最大虧損有限，只要大盤破大師防線將獲得數倍非對稱暴利！")
                else:
                    p_cost = call_p if "看大漲" in op_intent else put_p
                    st.info(f"🚀 **以小博大回報**：今日建立單邊買方狙擊策略，總權利金成本為 **{p_cost}** 點（一口共計 **NT$ {p_cost*50:,.0f}** 元）。")
                
            st.write("---")
            st.markdown("##### 🛡️ 併武 Greeks 跨市場動能風控最高指令")
        
            delta_neutral_tip = "⏱️ 買方最大天敵是時間流逝。若大盤開盤在 1~2 小時內無明顯量能噴出，橫盤導致的 $\Theta$ 流失會極快，買方應果斷分批退場，切勿盲目凹單抱到結算。"
            if trade_side == "賣方 (Short)":
                delta_neutral_tip = "⚖️ 目前全球動能趨近沉澱，維持賣方部位 Delta 中性，安心收乾權利金即可。"
                if avg_bull_prob > 65:
                    delta_neutral_tip = "⚠️ 全球多頭強勁！若台股開盤強勢上攻突破壓力，Sell Call 部位需密切監控 Delta 偏離，必要時買進台指期進行 Delta 避險對沖（Delta Hedging）！"
                elif avg_bull_prob < 35:
                    delta_neutral_tip = "🚨 全球空頭引力拉扯！若大盤開盤向下貫穿大師支撐，Sell Put 部位必須高度戒備，嚴格執行現貨大師停損或買進近月 Put 鎖住極端風險！"
            else:
                if avg_bull_prob > 65 and "Call" in op_intent:
                    delta_neutral_tip = "🔥 全球多頭狂歡與台積電溢價極大！Buy Call 部位正處於主場優勢，利用現貨開高的 Delta 暴衝擴大獲利，短線衝高後可順勢分批獲利入袋！"
                elif avg_bull_prob < 35 and "Put" in op_intent:
                    delta_neutral_tip = "💥 全球空頭引力拉扯！Buy Put 部位具備非對稱防禦優勢，一旦加權指數下殺跌破大師防線，部位 Vega 與 Delta 會產生共振暴衝，注意抱緊黑天鵝利潤！"
                
            st.warning(f"**Greeks 風控作戰指令：** {delta_neutral_tip}")

    # ──────────────────────────────────────────
    # 分頁 2：大聯軍現貨掃描雷達 (四重籌碼共振完全體)
    # ──────────────────────────────────────────
    with tab_stock:
        st.write("### ⚙️ 大聯軍雷達控制面板")
        c1, c2, c3, c4 = st.columns(4)

        with c1:
            strategy_group = st.selectbox("1. 核心監控族群", list(groups.keys()))
        with c2:
            strategy_filter = st.selectbox("2. 狀態篩選濾網", ["全部顯示", "🦅 大師起飛 (買進續報)", "🚀 布林突破 (低檔取得)", "🚨 高檔捨得 (波段停利)", "🏺 回測均線 (戰略買點)"])
        with c3:
            buffer_range = st.slider("3. 均線回測誤差(%)", 0.5, 3.0, 1.5) / 100
        with c4:
            delay_sec = st.slider("4. 防鎖IP延遲(秒)", 0.5, 3.0, 1.5)

        st.write("---")

        if st.button("⚔️ 啟動大聯軍四正與大師戰略掃描", width='stretch'):
            tickers = groups[strategy_group]
            results = []
            bar = st.progress(0)
        
            dict_400 = st.session_state["dict_400"]
            dict_1000 = st.session_state["dict_1000"]
        
            for i, t in enumerate(tickers):
                default_suffix = ".TWO" if t in OTC_LIST else ".TW"
                data = pd.DataFrame()
            
                try:
                    data = yf.Ticker(f"{t}{default_suffix}").history(period="max")
                except:
                    pass
                
                if data.empty:
                    alt_suffix = ".TW" if default_suffix == ".TWO" else ".TWO"
                    try:
                        data = yf.Ticker(f"{t}{alt_suffix}").history(period="max")
                    except:
                        pass

                if not data.empty and len(data) >= 5:
                    try:
                        data['MA10'] = data['Close'].rolling(min(len(data), 10)).mean()
                        df = calculate_bw_ultimate_metrics(data)
                        score, status, t_stop, defense, j_val, bb_width, gravity, m_support, m_resistance, conc_5d, conc_20d = get_bw_four_principles_analysis(df, buffer_percent=buffer_range)
                        last = df.iloc[-1]
                    
                        vol_ratio = round(float(last['Volume'] / last['Vol_5MA']), 2) if float(last['Vol_5MA']) != 0 else 1.0
                    
                        tdcc_400_ratio = dict_400.get(t, 0.0)
                        tdcc_1000_ratio = dict_1000.get(t, 0.0)
                    
                        # ─── 🎯 併武大師：四重籌碼共振算力核心矩陣 ───
                        r_1000 = min(100.0, max(0.0, tdcc_1000_ratio))
                        r_400 = min(100.0, max(0.0, tdcc_400_ratio))
                        r_5d = min(100.0, max(-100.0, conc_5d))
                        r_20d = min(100.0, max(-100.0, conc_20d))
                    
                        quad_resonance_score = round(
                            (r_1000 * 0.30) + 
                            (r_400 * 0.20) + 
                            (((r_5d + 100) / 2) * 0.30) + 
                            (((r_20d + 100) / 2) * 0.20), 1
                        )
                    
                        if tdcc_1000_ratio == 0.0 and tdcc_400_ratio == 0.0:
                            quad_resonance_score = round(((r_5d + 100) / 2) * 0.6 + ((r_20d + 100) / 2) * 0.4, 1)
                    
                        results.append({
                            "標的代號": f"[{t}] {ZHTW_MAP.get(t, '大聯軍標的')}",
                            "併武分數": score,
                            "四重籌碼共振分": quad_resonance_score,  
                            "當前現價": round(float(last['Close']), 2),
                            "引力狀態": gravity,
                            "5D籌碼集中度(%)": conc_5d,   
                            "20D籌碼集中度(%)": conc_20d, 
                            "[集保] 400張大戶(%)": round(tdcc_400_ratio, 2),  
                            "[集保] 1000張大戶(%)": round(tdcc_1000_ratio, 2), 
                            "大師支撐": m_support,
                            "大師壓力": m_resistance,
                            "戰術決策狀態": status,
                            "移動停損價": t_stop,
                            "防禦底線指令": defense,
                            "長線J值": j_val,
                            "今日量倍數": vol_ratio,
                            "布林頻寬": bb_width
                        })
                    except:
                        continue
                    
                bar.progress((i + 1) / len(tickers))
                time.sleep(delay_sec)
            
            if results:
                res_df = pd.DataFrame(results)
            
                if strategy_filter != "全部顯示":
                    res_df = res_df[res_df['戰術決策狀態'] == strategy_filter]
                
                if not res_df.empty:
                    res_df = res_df.sort_values(["併武分數", "四重籌碼共振分", "今日量倍數"], ascending=[False, False, False])
                    st.success(f"✅ 🛡️ 併武大聯軍 V6.9.9 四重長短籌碼共振掃盤完成！符合條件：{len(res_df)} 檔")
                
                    def color_pick(val):
                        if '🦅' in str(val) or '🟢' in str(val): return 'background-color: #fff9c4; color: #f57f17; font-weight: bold'
                        if '🚀' in str(val): return 'background-color: #e8f5e9; color: #2e7d32; font-weight: bold'
                        if '🏺' in str(val): return 'background-color: #f1f8ff; color: #0366d6; font-weight: bold'
                        if '🚨' in str(val): return 'background-color: #ffebee; color: #c62828; font-weight: bold'
                        if '⚠️' in str(val): return 'color: #ef6c00; font-weight: bold'
                        return ''
                    
                    st.dataframe(res_df.style.map(color_pick), width='stretch')
                
                    output = io.BytesIO()
                    with pd.ExcelWriter(output, engine='openpyxl') as writer:
                        res_df.to_excel(writer, index=False)
                    st.download_button("📥 匯出四重共振完全體報表", output.getvalue(), f"BW_QuadResonance_{datetime.now().strftime('%m%d')}.xlsx")
                else:
                    st.warning("⚠️ 目前選定群組或濾網中，無完全符合條件之標的。")