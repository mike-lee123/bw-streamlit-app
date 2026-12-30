# 併武 V18.83 dashboard FullMaster

以 `bingwu-stock-dashboard` 的 V18.82（`app.py`）為底，新增：

- 第 22 艙「📐 13MA的魔力艙」：走勢圖、開盤劇情、回測、閉環系統、零股隔日沖、費氏座標。
- 第 23 艙「📡 法說會籌碼雷達艙」（`radar_cabin.py`）。
- 第 24 艙「⚖️ 期現對照・13MA艙」：台指期 × 加權指數的期現多空、正逆價差、夜盤→開盤、現貨定方向回測。
- 第 25 艙「💱 台幣匯率×台股艙」（`fx_cabin.py`）：USD/TWD 技術分析（K 線、布林、MACD 交叉、RSI）與股匯連動（滾動相關、雙 MACD、報酬散佈圖），以及「🎯 主力痕跡・威科夫」分頁（開高低收量分工、威科夫階段底色、彈簧／上衝回落、背離、多方轉折檢查表），資料來自 Yahoo。網址加 `?cabin=fx` 直接打開。
- 第 26 艙「📋 每日綜合戰情總結艙」（`summary_cabin.py`）：用固定規則（不接 AI）把各艙結論合成一頁報告：8 票大盤燈號（含期交所選擇權 PCR） → 全策略共振選股＋13MA 防線＋雷達法人籌碼 → 依燈號決定部位上限與停損 → 明日觀察條件 → 開盤前趨勢預測（台積電 ADR、費半、道瓊、匯率、KOSPI、台指期夜盤 6 項投票，估 08:45／09:00 開盤）。另有「多策略共振矩陣」（`cabin_matrix.py`）：22 個艙位的核心規則逐檔判多／空（含第 35 艙首缺口日線狀態、第 31 艙三關過濾、第 30 艙三條件、第 33 艙週月線、第 27 艙盤後定價、第 19 艙 0930 盤前候選〔需先在 0930 艙產生名單〕），選股名單標出三條長期趨勢，大盤環境附第 32 艙恐慌溫度（不計票），附 35 艙整合對照表；報告以圖表呈現（大盤 8 票儀表、個股 × 艙位熱力圖、艙位共識、艙位廣度、資金配置與停損距離、加權指數支撐壓力），可下載 Markdown／HTML（HTML 內含互動圖表）。網址加 `?cabin=summary` 直接打開。
- 第 27 艙「🕑 盤後定價艙」（`after_hours_cabin.py`）：14:00～14:30 盤後定價交易，分「🎯 戰略分組」（各分組自選股的盤後成交、占盤中比例、收盤價買不到／賣不掉訊號）、「🏆 全市場排行」、「🔍 個股歷史」（上市可看近 5／10／20 日；上櫃只有最新一天）。資料直接抓證交所、櫃買中心公開資料，不需金鑰。網址加 `?cabin=after` 直接打開。
- 第 28 艙「📦 箱型 × n² Gate艙」（`box_cabin.py`＋`箱型整理/`）：「📈 單檔分析」箱型偵測與驗證 × n² 平方門檻 × 量價技術線四道 Gate（結構、趨勢、成交量、動能）與進場判斷，資料可用 Yahoo、永豐（共用左側連線）、上傳 CSV 或示範資料；「🔎 全市場掃描」上市櫃逐檔跑日 K，依可進場／接近門檻／已漲離分類，行情每天下載一次（約 4 分鐘）。
- 第 29 艙「🦅 選擇權大師艙（四重共振）」（`options_master_cabin.py`）：選擇權大師 V6.9.9——全球 AI 變盤預測、台積電 ADR 折溢價、台指選擇權（TXO）大師階梯防線與權利金估算、大聯軍四重籌碼共振掃描（可在側欄上傳自選股清單與集保股權分散表）。和第 8 艙「⚔️ 選擇權」是不同的程式。
- 第 30 艙「🎯 MACD×布林×20MA 三條件艙」（`three_signal_cabin.py`）：桌面「選股邏輯三條件.pdf」的補強版——MACD 柱狀體翻正不縮回 × 布林低檔開口向上 × 站上上彎 20MA 帶量 × 乖離 < 6% × KD > 20 × 5／10／20MA 黃金交叉（近 5 天內形成多頭排列；C5、C6 可關閉），加大盤、週線、流動性三道濾網。分「🔎 選股掃描」（全部上市櫃股票＋ETF〔約 2,000 檔，第一次下載約 5 分鐘，同一天再掃描約 40 秒〕、戰略分組或自訂代號；列出今天各條件通過檔數、卡關原因、最接近成立 Top 10 與每檔上次訊號日）、「📈 單檔訊號圖」、「🧪 回測」（隔日開盤進場；−3% 停損／跌破 20MA／+1.5R 停利一半＋10MA 移動停利／時間停損，扣手續費與證交稅）、「📏 部位計算」（每筆固定風險反推部位）、「📖 規則」。規則以模組 docstring 為準。資料來自 Yahoo。網址加 `?cabin=three` 直接打開。
- 第 33 艙「🌱 三條財富長期趨勢艙」（`wealth_trend_cabin.py`＋`tw_screener/`）：台股＋ETF 篩選。先看「ETF 總表」（五層分類、主題資金流向、成分股集中度）→「個股篩選」（營收年增、毛利率連續改善、ROE、營業現金流、法人、千張大戶，再看週月線與整理區突破，分成波段追蹤／短線題材／等週月線翻多；「差一項」潛力排行與深入檢查）→「決策日誌」（進場前檢查清單與部位計算，存在 `data/wealth_journal.csv`，雲端重啟會清空，請下載備份）。每檔標出屬於哪條長期趨勢（稀缺資產、AI 修路、AI 應用）並依情境跳出判斷力提醒。資料來自公開資訊觀測站、證交所、櫃買、集保、FinMind（Secrets 可設 `FINMIND_TOKEN`）、Yahoo；永豐即時報價共用左側控制台連線。網址加 `?cabin=wealth` 直接打開。來源是桌面「三條財富長期趨勢\tw_screener」：核心模組更新後在上層資料夾執行 `python sync_wealth_trend.py`，不要直接改 `tw_screener/`。
- 第 34 艙「🤖 多艙會診 Agent艙」（`agent_cabin.py`）：用中文問，例如「聯發科現在能進場嗎？各艙有沒有矛盾？」。Claude 自己挑工具查各艙（22 艙會診、大盤燈號、恐慌溫度、進場與出場條件、回測、族群掃描），比對矛盾後回答。**所有數字由各艙的程式計算**，回答裡的數字會和計算結果核對，對不上會警示；沒有下單功能。持股與戰績預設不開放，打開開關才會送出（不送股數）。每題約 40 秒，回答下方顯示用量與估計費用。金鑰：本機（`LOCAL_DATA_FILES` 開啟）直接用 Secrets 的 `ANTHROPIC_API_KEY`；公開網站要在 Secrets 加 `AGENT_PIN`（第 26 艙的 AI 研判也用同一組密碼），輸入正確密碼才會用擁有者的金鑰，否則訪客要填自己的金鑰。網址加 `?cabin=agent` 直接打開。
- 第 35 艙「🕳️ 首缺口回檔轉強艙」（`gap_cabin.py`＋`tw_gap/`）：追蹤每段日線偏多波段的首個向上缺口，盤中以 09:30 那根 5 分 K 收盤為基準，先回檔跌破、缺口守住、再連續 N 根站回 → 「回檔轉強」。兩頁：「單檔研究」（Yahoo 下載、上傳券商匯出的日 K／分 K〔中文欄名、民國年、1 分 K 自動轉換〕或示範資料；單日走勢、日線與缺口、研究明細、10:30 固定時點的「已站回／仍在基準下」對照統計、盤中回放）與「全市場掃描」（證交所＋櫃買清單 → 成交值與股價門檻 → 日線候選 → 只對候選抓 5 分 K，約 1～3 分鐘；狀態燈號 🟢🟡⚪🔴＋停損距離，🟢 另有綠燈評分〔乖離 MA20＋距前波低點 ATR 倍數的歷史百分位，A／B／C 三級，只用來排先後〕；點一列可在單檔研究打開）。與第 6 艙「⚡ 第一缺口」不同：那裡只看今天是否跳空。網址加 `?cabin=gapreclaim` 直接打開。來源是桌面「股票缺口」：核心模組更新後在上層資料夾執行 `python sync_gap.py`，不要直接改 `tw_gap/`。
- 第 36 艙「⚖️ 估值與空方復盤艙」（`valuation_cabin.py`＋`tw_valuation/`）：三頁。「個股估值」先分成長／周期／高股息／價值股，再看本益比、PEG、EV/EBITDA、自由現金流收益率、ROIC、負債，對照自身歷史區間與同業，最後只列判斷框架與風險清單；查不到就寫「不確定」，不給目標價或買賣建議。「ETF 地圖」用證交所公開資料分類上市 ETF（規模是估算值）。「空方復盤」上傳交易日志，算勝率、盈虧比、最大連續虧損、停損執行率、逆勢占比，並在進場前比對近期相似的虧損交易。日志只留在該次連線的記憶體。網址加 `?cabin=valuation` 直接打開。

這兩艙由桌面 `箱型整理` 資料夾的原始程式產生：原始程式更新後，在上層資料夾執行 `python sync_box_options.py` 重新產生，不要直接改 `box_cabin.py`、`options_master_cabin.py`、`箱型整理/`。

13MA 與期現對照的程式、台股代號表都併在 `app.py` 裡（共用同一份 13MA 函式庫），兩艙的永豐資料都共用左側控制台的 Shioaji 連線。其餘艙原封不動。

**這個 repo 就是最新版**：之後的修改都直接改這裡的檔案，不要再用 `build_v1883.py` 從舊 repo 重建。

不設密碼，打開網址就能使用。教學與研究用途，不構成投資建議。

## 檔案

| 檔案／資料夾 | 用途 |
|---|---|
| `app.py` | 主程式（30 個艙） |
| `radar_cabin.py` | 第 23 艙 法說會籌碼雷達 |
| `fx_cabin.py` | 第 25 艙 台幣匯率×台股 |
| `summary_cabin.py` | 第 26 艙 每日綜合戰情總結 |
| `cabin_matrix.py` | 總結艙的多策略共振矩陣（各艙規則逐檔判讀）與圖表 |
| `after_hours_cabin.py` | 第 27 艙 盤後定價 |
| `box_cabin.py`、`箱型整理/` | 第 28 艙 箱型 × n² Gate（由 `sync_box_options.py` 產生） |
| `three_signal_cabin.py` | 第 30 艙 MACD×布林×20MA 三條件（選股掃描、訊號圖、回測、部位計算） |
| `triple_filter_cabin.py` | 第 31 艙 MACD×KD×RSI 三關過濾（選股掃描、單檔檢查、回測；重用第 30 艙的下載與回測統計） |
| `panic_monitor.py` | 第 32 艙 恐慌監測（台指 VIX、PCR、融資維持率估算、跌停家數、外資台指期淨空單 → 恐慌升溫／見底訊號；上方「⚡ 盤中即時」每分鐘更新：期交所即時 VIX、選擇權成交量 PCR、加權與台指期、融資維持率粗估，登入永豐再加即時跌停家數；`?cabin=panic`） |
| `options_master_cabin.py` | 第 29 艙 選擇權大師（四重共振）（由 `sync_box_options.py` 產生） |
| `wealth_trend_cabin.py`、`tw_screener/` | 第 33 艙 三條財富長期趨勢（台股＋ETF 篩選、決策日誌；`tw_screener/` 由 `sync_wealth_trend.py` 從桌面版同步） |
| `exit_rules.py` | 持股類型（核心／交易，依股性自動建議）與出場規則（13MA／60MA／120MA 加緩衝），隔日訊號與盤中監控共用 |
| `sniper_rules.py` | 「⚡ 分時狙擊艙」早盤／尾盤掃描的 S／A／B／C 評等規則（均價線、漲幅、量能等各 5 項條件；測試在 `tests/test_sniper_rules.py`） |
| `notify.py` | 盤中監控的手機推播（Telegram 機器人；Token 填在網頁，或 Secrets 的 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`、`TELEGRAM_PIN`（網站公開，要輸入推播密碼才會用 Secrets 的機器人），不寫進檔案） |
| `ai_pod.py` | 第 20 艙「⚡ 即時 AI 研判」分頁：輸入代號，用 Gemini（或本機 Ollama qwen2.5:7b）產生六角色研報＋圖表＋HTML 下載。金鑰填在網頁，或 Secrets 的 `GEMINI_API_KEY`、`GEMINI_PIN`（網站公開，要輸入研報密碼才會用 Secrets 的金鑰），不寫進檔案。AI 失敗時不產生範本研報 |
| `daily_report.py`、`setup_schedule.ps1` | 每日自動報告（只在本機跑，不影響雲端）：Windows 工作排程器週一～五 08:30 推開盤前預測、17:45 在背景跑第 26 艙並把 HTML 報告存進 `reports/`、推 Telegram（Secrets 的 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`）。休市日自動略過；失敗會重試 3 次。手動測試：`python daily_report.py post --no-send --force` |
| `preopen.py` | 開盤前 6 大指標投票與開盤點位預估（總結艙、全商品艙共用） |
| `taifex_pcr.py` | 期交所臺指選擇權 Put/Call Ratio（選擇權艙、總結艙共用） |
| `agent_cabin.py` | 第 34 艙 多艙會診 Agent（`SYSTEM` 是判讀規則，`TOOLS`／`CabinTools` 是工具） |
| `tests/test_agent.py` | 第 34 艙的測試：`python tests/test_agent.py`，不連 Claude、不用金鑰 |
| `gap_cabin.py`、`tw_gap/` | 第 35 艙 首缺口回檔轉強（單檔研究、全市場掃描；`tw_gap/` 由 `sync_gap.py` 從桌面「股票缺口」同步） |
| `valuation_cabin.py`、`tw_valuation/` | 第 36 艙 估值與空方復盤（介面／計算核心：`data.py` 抓資料、`valuation.py` 估值、`etf.py` 分類、`trades.py` 復盤） |
| `tests/test_valuation.py`、`tests/test_valuation_cabin.py` | 第 36 艙的測試：`python -m pytest tests/test_valuation.py`（不連網）、`tests/test_valuation_cabin.py`（連網，實際開頁面） |
| `requirements.txt` | 套件 |
| `0930強勢股/` | 第 19 艙的選股引擎 |
| `股票Agent skills/` | 第 20 艙 AI 投資研究團隊（研究程式、已完成的研報） |
| `.github/workflows/research.yml` | 「☁️ 在雲端啟動研究」用的 GitHub Actions |
| `.gitignore` | 排除 `.env`、金鑰檔、快取 |

## 開新網址（Streamlit Community Cloud）

### 1. 建新的 GitHub repo

1. <https://github.com> → **+** → **New repository**，名稱例如 `bingwu-dashboard-v2`，選 **Private**，按 **Create repository**。
2. 用 GitHub Desktop：File → Add local repository 選這個資料夾 → 會提示不是 repo，按 **create a repository** → **Publish repository**（勾 Keep this code private）。
   - 用網頁上傳也可以，但資料夾多、檔名有中文，GitHub Desktop 比較不會漏。

### 2. 在 Streamlit Cloud 建新 App

1. <https://share.streamlit.io> → **Create app** → **Deploy a public app from GitHub**。
2. **Repository** 選新 repo，**Branch** `main`，**Main file path** `app.py`，**App URL** 自訂新網址。
3. **Advanced settings** → **Python version** 選 **3.12**。
4. 要用「☁️ 在雲端啟動研究」的話，在 **Secrets** 填（不用的話留空即可）：

   ```toml
   GITHUB_REPO = "你的帳號/bingwu-dashboard-v2"
   ```

   沒設 `GITHUB_REPO` 時，研究會送到舊的 `mike-lee123/bingwu-stock-dashboard`，結果也推回舊 repo，新網址看不到。
5. 按 **Deploy**。原本 `bingwu-stock-dashboard` 的網址不受影響。

### 3. 雲端研究（選用）

在新 repo 的 **Settings → Secrets and variables → Actions** 新增 `ANTHROPIC_API_KEY`（依用量計費，建議在 Anthropic console 設花費上限）。GitHub token 的設定方式與舊 repo 相同，但要改成授權新 repo。

## 注意事項

- **13MA 艙的永豐資料共用左側控制台的 Shioaji 連線**（只讀行情、不下單）。要抓分K請在左側**取消勾選「使用模擬環境」**，模擬環境幾乎沒有歷史 K 線。Streamlit Cloud 主機在美國，若永豐限制海外連線就會連不上，改用 Yahoo 即可。
- **網址是永久的**：只要不刪除 App 就一直有效。免費方案一段時間沒人使用會休眠，打開時按「Yes, get this app back up!」等約 30 秒就恢復。
- **0930 艙**第一次產生盤前名單要下載約 20 個交易日的證交所資料（1–2 分鐘），雲端重開機後要重新下載。
- **Yahoo 偶爾限流**，讀取失敗時稍等幾分鐘再試。
- 本機的 `bw_ultimate_dashboard_v18.83_dashboard_FullMaster.py` 與這裡的 `app.py` 內容相同，由 `build_v1883.py` 產生。
