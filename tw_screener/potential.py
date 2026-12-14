"""「差一項」個股的潛力排行。

做法分兩段：
  1. 潛力分數（不耗 API 額度）：用已經有的營收、毛利率、法人、千張大戶資料打分數，
     並依「差在哪裡、差多少」標出潛力類型。
  2. 深入檢查（每檔約 4 次 FinMind）：對排名前面的股票補抓 ROE、現金流、大戶變化與週月線，
     套用和正式名單相同的分類（波段追蹤／短線題材／等週月線翻多）。

分數（滿分 100）
  營收動能 30：近三月平均年增（上限 100%）× 0.25，加上「最新月高於第一個月」5 分
  毛利趨勢 25：單季毛利率每改善一季 10 分，最近一季改善再加 5 分
  法人籌碼 20：買超天數 ÷ 天數 × 10，合計買超再加 10 分
  大戶集中 15：千張大戶持股（上限 80%）÷ 80 × 15；4 週明顯鬆動則 0 分
  ROE 10：有資料時 min(ROE ÷ 門檻, 1.5) ÷ 1.5 × 10；還沒深入檢查的先給 5 分

未過條件分兩類，體質問題要扣分：
  時機未到（不扣分）：等法人回流、籌碼差一點、毛利剛轉折、營收轉強、營收差一個月、ROE 接近門檻
  體質問題（扣分）：現金流為負 −20、ROE 偏低 −15、大戶鬆動 −10、營收動能不足 −15、
                    毛利下滑 −10、毛利改善中斷 −5
"""

PENALTY = {"營業現金流為負": 20, "ROE 偏低": 15, "千張大戶鬆動": 10, "營收動能不足": 15,
           "毛利下滑": 10, "毛利改善中斷": 5}
import pandas as pd

from .config import CFG


def _cols(df, prefix):
    return [c for c in df.columns if c.startswith(prefix)]


def score(df):
    df = df.copy()
    rev = df[_cols(df, "營收年增 ")]
    gm = df[_cols(df, "毛利率 20")]
    n_inst = CFG["inst_days"]

    s_rev = rev.mean(axis=1).clip(0, 100) * 0.25 + (rev.iloc[:, -1] > rev.iloc[:, 0]) * 5
    steps = gm.diff(axis=1).iloc[:, 1:]
    s_gm = (steps > 0).sum(axis=1) * 10 + (steps.iloc[:, -1] > 0) * 5
    s_inst = df["法人買超天數"].fillna(0) / n_inst * 10 + (df["法人5日合計(張)"].fillna(0) > 0) * 10
    loose = df.get("大戶變化(百分點)", pd.Series(index=df.index, dtype=float)) < -CFG["big_holder_max_drop"]
    s_big = (df["千張大戶%"].fillna(0).clip(0, 80) / 80 * 15).where(~loose, 0)
    roe = df.get("ROE%", pd.Series(index=df.index, dtype=float))
    s_roe = (roe / CFG["roe_min"]).clip(upper=1.5) / 1.5 * 10
    s_roe = s_roe.fillna(5).clip(lower=0)

    df["潛力類型"] = df.apply(_kind, axis=1)
    pen = df["潛力類型"].map(lambda k: sum(v for key, v in PENALTY.items() if key in k))
    df["問題性質"] = pen.map(lambda p: "體質問題" if p >= 10 else "時機未到")
    df["潛力分數"] = (s_rev + s_gm + s_inst + s_big + s_roe - pen).clip(lower=0).round(1)
    df["分項"] = [f"營收{a:.0f}／毛利{b:.0f}／法人{c:.0f}／大戶{d:.0f}／ROE{e:.0f}" + (f"／扣{p:.0f}" if p else "")
                for a, b, c, d, e, p in zip(s_rev, s_gm, s_inst, s_big, s_roe, pen)]
    df["潛力分級"] = pd.cut(df["潛力分數"], [-1, 55, 70, 101], labels=["低", "可觀察", "高潛力"]).astype(str)
    return df.sort_values("潛力分數", ascending=False)


def _kind(r):
    """依未過的條件與差距，說明這檔「差在哪裡」。"""
    fails = [f for f in str(r.get("未過條件", "")).split("、") if f]
    rev = [r[c] for c in r.index if str(c).startswith("營收年增 ")]
    gm = [r[c] for c in r.index if str(c).startswith("毛利率 20")]
    thr = CFG["rev_yoy_min"]
    out = []
    for f in fails:
        if f == "法人":
            out.append("籌碼差一點（合計買超但天數不足）" if r.get("法人5日合計(張)", 0) > 0
                       else "基本面到位，等法人回流")
        elif f == "毛利":
            if len(gm) >= 3 and gm[-1] > gm[-2]:
                out.append("毛利剛轉折向上")
            elif len(gm) >= 3 and gm[-2] > gm[-3]:
                out.append("毛利改善中斷")
            else:
                out.append("營收成長但毛利下滑（留意量增價跌）")
        elif f == "營收":
            hit = sum(v > thr for v in rev if pd.notna(v))
            if rev and pd.notna(rev[-1]) and rev[-1] > thr and rev[-1] > rev[0]:
                out.append("營收轉強（最新月已達標）")
            elif hit == len(rev) - 1:
                out.append("營收差一個月")
            else:
                out.append("營收動能不足")
        elif f == "ROE":
            roe = r.get("ROE%")
            out.append("ROE 接近門檻" if roe is not None and pd.notna(roe) and roe >= CFG["roe_min"] - 3
                       else "ROE 偏低")
        elif f == "現金流":
            out.append("營業現金流為負（獲利品質待確認）")
        elif f == "大戶":
            out.append("千張大戶鬆動")
        elif f == "大戶門檻":
            out.append("千張大戶持股低於下限")
    return "；".join(out)
