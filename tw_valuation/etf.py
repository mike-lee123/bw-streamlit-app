"""ETF 六大類整理。依官方類型、簡稱與指數名稱的關鍵字判斷，屬於近似分類。

不看基金全名：全名常附「配息來源可能為收益平準金」等警語，會誤判成高股息。
"""
import re

import pandas as pd

CATS = ["市值型", "高股息型", "主題型", "債券型", "槓桿反向型", "主動式", "其他"]
_DIV = r"高股息|高息|股息|股利|優息|收益|息收|存股"
_CAP = (r"臺灣50指數|台灣50|中型100|加權|MSCI ?[臺台]灣|標普500|S&P ?500|市值|領袖|公司治理|"
        r"道瓊|NASDAQ-?100|那斯達克100|日經225|東證|滬深300|上証|上證|MSCI ?A股|A50|藍籌|韓國綜合|KOSPI")

_SECTOR = r"電動車|地產|不動產|金融|生技|科技|電子|半導體"  # 寬基指數名裡夾產業字，仍算主題型


def classify(row) -> str:
    kind, name = str(row["官方類型"]), f"{row['名稱']} {row['追蹤指數']}"
    if "槓桿" in kind or "反向" in kind or re.search(r"正2|反1", str(row["名稱"])):
        return "槓桿反向型"
    if "主動" in kind:
        return "主動式"
    if "債" in str(row["名稱"]) + str(row["追蹤指數"]) and "平衡" not in kind:
        return "債券型"
    if "期貨" in kind or "平衡" in kind:
        return "其他"
    if re.search(_DIV, name):
        return "高股息型"
    if re.search(_CAP, name, re.I) and not re.search(_SECTOR, name):
        return "市值型"
    return "主題型"


def theme(row) -> str:
    """半導體 ETF 與 AI ETF 範圍不同，分開標。"""
    name = f"{row['名稱']} {row['追蹤指數']}"
    if re.search(r"半導體|晶片|semiconductor", name, re.I):
        return "半導體"
    if re.search(r"(?<![A-Za-z])AI(?![A-Za-z])|人工智慧|機器人|robo", name, re.I):
        return "AI／機器人"
    return "—"


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["分類"], out["主題"] = out.apply(classify, axis=1), out.apply(theme, axis=1)
    out.attrs = df.attrs
    return out
