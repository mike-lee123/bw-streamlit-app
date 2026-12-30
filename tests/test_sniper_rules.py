import datetime as dt
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sniper_rules as sr

REF = {"prev": 100.0, "vol20": 270_000.0}      # 平均每分鐘 1000 股


def ticks(end, price, vol):
  idx = pd.date_range("2026-12-30 09:00", f"2026-12-30 {end}", freq="1min")
  p = pd.Series([price(i) for i in range(len(idx))], index=idx, dtype=float)
  return pd.DataFrame({"Open": p, "High": p, "Low": p, "Close": p, "Volume": [float(vol(i)) for i in range(len(idx))]}, index=idx)


def test_morning_strong_and_weak():
  up = sr.rate_morning(ticks("10:00", lambda i: 101 + i * .03, lambda i: 2000), REF)
  assert up["評等"] == "🌟 S級" and up["通過"] == "5/5" and up["未通過"] == "—"
  dn = sr.rate_morning(ticks("10:00", lambda i: 101 - i * .05, lambda i: 500), REF)
  assert dn["評等"] == "⚪ C級" and dn["通過"] == "0/5"


def test_morning_too_early_or_no_ref():
  t = ticks("09:20", lambda i: 101, lambda i: 1000)
  assert sr.rate_morning(t, REF) is None
  assert sr.rate_morning(ticks("10:00", lambda i: 101, lambda i: 1), None) is None
  assert sr.rate_morning(t.iloc[0:0], REF) is None


def test_tail_strong_and_flat():
  s = sr.rate_tail(ticks("13:15", lambda i: 102 + max(0, i - 224) * .05, lambda i: 3000 if i >= 225 else 1000), REF)
  assert s["評等"] == "🌟 S級"
  f = sr.rate_tail(ticks("13:15", lambda i: 100, lambda i: 1000), REF)
  assert f["評等"] == "⚪ C級"


def test_tail_window():
  assert sr.rate_tail(ticks("12:40", lambda i: 102, lambda i: 1000), REF) is None
  assert sr.rate_tail(ticks("12:47", lambda i: 102, lambda i: 1000), REF) is None
  a = ticks("13:24", lambda i: 102 if i <= 255 else 90, lambda i: 1000)     # 13:15 之後的急跌不列入
  assert sr.rate_tail(a, REF)["尾盤現價"] == 102


def test_below_vwap_capped_at_b():
  c = {"站上均價": False, "a": True, "b": True, "c": True, "d": True}
  assert sr._grade(c, 2)["評等"] == "🟡 B級" and sr._grade(c, 2)["通過"] == "4/5"
  assert sr._grade(c, 9.8)["提醒"]


def test_daily_ref_excludes_today():
  idx = pd.date_range("2026-12-01", "2026-12-30", freq="D")
  d = pd.DataFrame({"Close": range(30), "Volume": 100}, index=idx)
  assert sr.daily_ref(d, dt.date(2026, 12, 30))["prev"] == 28
  assert sr.daily_ref(d.head(5), dt.date(2026, 12, 30)) is None


def test_table_sorted():
  mk = lambda g, n, c: {"評等": g, "_分數": n, "漲跌%": c}
  t = sr.to_table([mk("⚪ C級", 1, 9), mk("🌟 S級", 5, 1), mk("🌟 S級", 5, 3)])
  assert list(t["漲跌%"]) == [3, 1, 9]


def test_judged_on_displayed_numbers():
  # 尾盤量 1.196 倍顯示為 1.20，要算通過
  r = sr.rate_tail(ticks("13:15", lambda i: 102, lambda i: 1157.5 if i >= 225 else 1000), REF)
  assert r["尾盤量倍數"] == 1.20 and "尾盤放量" not in r["未通過"]
