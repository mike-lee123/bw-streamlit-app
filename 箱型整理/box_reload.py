"""讓執行中的 Streamlit 伺服器在共用模組改過後自動重新載入。

Streamlit 每次都會重讀頁面檔，但 box_common、box_sinopac 這類被 import 的模組會留在記憶體，
改了檔案也不會更新，結果頁面拿到舊版而出現 ImportError。

每個共用模組在載入時記下 LOADED_AT；頁面最前面呼叫 refresh_local_modules()：
記憶體裡的模組沒有 LOADED_AT（舊版）或檔案比 LOADED_AT 新，就 reload。
"""
import importlib
import sys
from pathlib import Path

_LOCAL_MODULES = ("box_common", "box_sinopac")


def refresh_local_modules() -> None:
    for name in _LOCAL_MODULES:
        module = sys.modules.get(name)
        if module is None or not getattr(module, "__file__", None):
            continue
        loaded_at = getattr(module, "LOADED_AT", None)
        if loaded_at is None or Path(module.__file__).stat().st_mtime > loaded_at:
            importlib.reload(module)
