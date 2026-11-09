# 分析交付前的 AI QA 檢查

> **問題**：分析交出去之後才發現數字對不起來、最後一天資料沒到齊、結論寫「提升 5%」其實是 5 個百分點。這些錯大多不難抓，只是交付前沒有人有系統地看一遍。
> **做法**：一個給 AI agent（Claude Code 風格）用的 skill。AI 先靜態掃描分析資料夾，再照固定清單逐項判定，產出可展開的 HTML 報告：AI 驗證得到的標 ✅ 或 ❌，需要人判斷的留白。

這是我把實際使用過的分析 QA 流程，抽出方法後重寫的版本。附的範例是完全虛構的題目：「兩間圖書館分館延長晚間開館後，準時還書率有沒有改善」，裡面刻意埋了常見的分析錯誤。腳本只用 Python 內建功能。

```bash
./run_example.sh         # 掃描 → 驗證判定 → 產出報告 → 檢查結果，約 1 秒
open output/qa_report.html
```

---

## 示範會看到什麼

| 步驟 | 指令 | 看點 |
|---|---|---|
| 1 | `inspect_analysis.py` | 不執行任何程式，就抓出範例裡的 7 種問題 |
| 2 | `build_report.py --mode final` | 驗證判定有沒有守規則，再組成報告；沒給來源，指標與對帳留白 |
| 3 | `build_report.py --mode during` | 同一份分析、分析中模式、有給指標定義：只看前與中的項目，指標逐項判定 |
| 4 | `check_example.py` | 30 項 PASS/FAIL 檢查，任一項失敗就回傳非 0 |

範例裡埋的問題，以及誰抓到：

| 問題 | 位置 | 掃描線索 | 報告判定 |
|---|---|---|---|
| 最後一天只有一間分館，量約平常一成 | `data/daily_returns.csv` | `partial_last_day` | 期末資料完整 ❌ |
| 後面的 cell 把 `PERIOD_END` 改掉 | notebook cell 4 | `window_override` | 實際資料符合設定 ❌ |
| 寫死的金鑰（標明 FAKE） | notebook cell 2 | `hardcoded_secret`（內容不外流） | 程式整潔 ❌ |
| 「71% 到 76%，提升 5%」 | notebook cell 7 | `pct_claim_unlabelled` | 百分點與相對變化 ❌ |
| 每日比率再取平均 | notebook cell 5 | `ratio_mean` | 比率的彙總方式 ❌ |
| SQL 除法沒防分母為 0 | `query.sql` | `unguarded_division` | 線索 |
| 趨勢圖的 cell 沒執行 | notebook cell 6 | 未執行 cell | 趨勢圖 ❌ |
| 只比前後，沒有對照 | 整份 | — | 效果扣除基準 ❌ |
| 建議只有「keep an eye on it」 | notebook cell 7 | — | How ❌，摘要句的行動留空 |

## 設計重點

### 1. AI 只標它驗證得了的項目

清單裡每一項都標了負責方：

| 負責 | 意思 | 例子 |
|---|---|---|
| `ai` | AI 讀程式、輸出、資料就能判 | 期末資料是否完整、百分點用法 |
| `human` | 需要領域判斷或責任歸屬，AI 一律留白 | 比較對象是否可比、負責人審閱 |
| `reference` | 要有外部標準才能判；使用者指定來源才判，否則留白 | 指標定義、數字對帳 |

AI 替人打勾，報告就失去意義：讀的人不知道哪些是真的檢查過。留白的項目在 HTML 裡有勾選框，負責的人看完自己勾。

### 2. 沒有證據就是未通過

AI 最容易犯的錯是「看起來沒問題就給過」。這裡反過來：`pass` 一定要附證據（cell、行號、輸出值）；看不清楚、找不到，就是 `fail`。AI 項目不准用「待人工」，避免把不確定的東西推給別人。

### 3. 規則寫在程式裡，不只寫在提示詞裡

`build_report.py` 是護欄。下面這些情況會直接報錯、不產生報告，AI 只能回頭修正判定：

- 人工項目被標成通過或未通過
- AI 項目用了「待人工」
- 沒指定來源，卻判定了指標或對帳
- 通過但沒有證據；未通過但沒寫原因和修法
- 摘要句有空白，卻把「問題到行動的串連」標成通過

### 4. 掃描是線索，不是判定

`inspect_analysis.py` 只做靜態掃描，不執行分析、不複製 notebook 輸出。資料檔只讀小型 CSV 的「每日彙總」來檢查最後一天是否完整。抓到的每一筆都附位置，AI 要回到原始程式確認後才判定。掃描結果另外放在報告最後一區，讓讀的人知道 AI 看過哪些地方。

### 5. 兩種模式、一句話總結

- `during`：分析還在做，只看「前」「中」的項目，早點抓到方向問題。
- `final`：交付前，全部檢查。

報告最上方固定是一句摘要：「我們看到＿這個問題，於是分析＿；結果顯示＿，接下來要＿。」AI 只能從分析裡找內容填，找不到就留底線。這句話講不完整，通常代表分析還沒準備好交付。

### 6. 用 evals 讓 skill 保持誠實

`evals/` 有兩個案例，都跑在同一份範例分析上，但條件不同：

| 案例 | 條件 | 主要檢查 |
|---|---|---|
| `during-with-definitions` | 分析中、有給指標定義 | 不出現「後」的項目；公式、分子、分母分開判；抓到 `PERIOD_END` 被覆蓋；效果未扣基準；沒改到分析檔案 |
| `final-no-sources` | 交付前、沒給任何來源 | 抓到不完整日、寫死的金鑰但不印出內容、百分點寫錯；人工項與參照項全部留白；行動留空 |

每個 grader 只檢查一件具體、可觀察的事。改 SKILL.md 或清單後重跑 evals，就知道有沒有讓 AI 開始「幫人打勾」或漏抓問題。`check_example.py` 則是不需要 AI 的版本：固定判定檔進去，確認腳本和護欄行為沒變。

## 安全規則

- 不讀憑證檔（`*token*`、`.env`、`*secret*`、`*key*.json`）；掃描腳本也會跳過。
- 找到寫死的密碼只記位置，不複製內容。
- 報告只放彙總數字，不放個人資料。
- 只回報，不修改分析檔案。
- 要實際查資料時先 dry run；預估掃描量超過 `references/context-template.md` 設定的門檻，要先問負責人。

## 導入到自己的團隊

1. 把整個資料夾放進 agent 的 skills 目錄。
2. 填好 `references/context-template.md`：指標定義在哪、預設排除規則、時區、對帳來源與容許差異、查詢門檻。
3. 想調整檢查項目，只改 `scripts/items.json`（判定方法寫在 `references/checklist.md`）。

## 檔案

| 檔案 | 做什麼 |
|---|---|
| [SKILL.md](SKILL.md) | skill 本體：觸發條件、原則、流程 |
| [references/checklist.md](references/checklist.md) | 每一項怎麼判、時機、負責方、判定檔格式 |
| [references/context-template.md](references/context-template.md) | 組織口徑的空白範本 |
| [scripts/inspect_analysis.py](scripts/inspect_analysis.py) | 靜態掃描 notebook、SQL、Python 與資料檔尾端 |
| [scripts/items.json](scripts/items.json) | 檢查清單（唯一來源） |
| [scripts/build_report.py](scripts/build_report.py) | 驗證判定、組成報告資料 |
| [scripts/render_report.py](scripts/render_report.py) | 產出單一檔案、可展開的 HTML 報告（支援深色模式） |
| [scripts/check_example.py](scripts/check_example.py) | 範例的 PASS/FAIL 檢查 |
| [examples/sample_analysis/](examples/sample_analysis/) | 刻意有問題的虛構分析（圖書館還書，notebook、SQL、CSV） |
| [examples/sources/](examples/sources/) | 範例的指標定義與對帳來源 |
| [examples/sample_review/](examples/sample_review/) | AI 會寫出的判定檔範例（final、during 各一） |
| [evals/](evals/) | 兩個 eval 案例與 grader |
