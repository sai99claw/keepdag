<h1 align="center">KeepDAG</h1>

<p align="center"><strong>讓 coding agent 長期交付軟體的系統</strong></p>

<p align="center">
  <a href="LICENSE"><img alt="授權：MIT" src="https://img.shields.io/badge/license-MIT-257de0"></a>
  <img alt="Python 3.8+" src="https://img.shields.io/badge/python-3.8%2B-257de0">
  <img alt="沒有相依套件" src="https://img.shields.io/badge/dependencies-none-008a17">
  <img alt="macOS 與 Linux" src="https://img.shields.io/badge/macOS%20%7C%20Linux-59636e">
</p>

<p align="center">
  <a href="README.md">English</a> · 繁體中文 ·
  <a href="#快速開始">快速開始</a> ·
  <a href="#成績">成績</a> ·
  <a href="#什麼時候該用">什麼時候該用</a> ·
  <a href="#給-ai-agent">給 AI agent</a>
</p>

Session 結束、context 塞滿、額度用完，coding agent 就會停下來；同時派好幾個 agent 做好幾個需求，又可能一直互相衝突、卡在解衝突的循環裡。KeepDAG 讓專案越過這些事繼續前進：相依圖決定哪些一起做、哪些要等；額度用完時，工作會在你的 **Claude、Codex、agy** 帳號之間接力；只有通過全套測試的程式才進得了 `main`。

它在你自己的電腦上跑，直接使用你現有的 agent CLI，只用 Python 標準函式庫。

> **實際使用紀錄：** 一位開發者、有限的 token 額度、一台 M4 Mac mini，53 天把 258 個需求做成 859 張票進 `main`，
> 專案是上線中的網頁 + Android App。[看成績 ↓](#成績)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/flow-zh-dark.svg">
  <img alt="你說要什麼，變成一張票；worker 寫程式，驗證者看不到這份程式、只看票寫測試，而且測試要先在舊程式上失敗；合併關卡跑兩邊的測試；再跑全套測試；紅燈就由 fixer 修程式，而且不准放寬測試；全綠 main 才前進。" src="docs/assets/flow-zh-light.svg" width="100%">
</picture>

## 比單獨使用 coding agent 多了什麼

| | 單獨使用 coding agent | 加上 KeepDAG |
|---|---|---|
| **平行工作** | 好幾個 agent 從不同起點改同一段程式，每合併一個，其他的就可能又衝突 | 會互撞的排先後，其餘同時做，重試有上限 |
| **帳號** | 一個 session 用一個帳號，額度到了就等重置 | 所有帳號和 CLI 排成一條隊伍，下一個接手同一張票 |
| **規劃** | 計畫存在 session 裡 | 相依圖存在 Git 裡，跨需求、跨好幾週都記得誰等誰 |
| **長時間運作** | 看 session 能撐多久、有沒有人接著推 | 由 controller 派工、修復、合併，重開機後接著做 |
| **Token** | 同一個 context 一直變大，直到被壓縮 | 每次執行都是乾淨、範圍小的 context；每次都有上限；用量記到每個需求、每張票、每種角色 |
| **需求** | 在對話和它的摘要裡 | 每件事一張票，直到落地或寫明理由取消 |
| **完成** | agent 說了算 | 另一個沒看過程式的 agent 寫的測試，加上全套測試，兩者都要通過 |

## 快速開始

需要 Git、Python 3.8+，以及 Claude Code、Codex CLI、agy 至少一個。不用 `pip install` 任何東西。

**1. 把它 clone 到你的專案旁邊：**

```sh
git clone https://github.com/sai99claw/keepdag.git
```

**2. 在你的專案裡打開 Claude Code，貼上：**

```text
把這個專案接上 KeepDAG，照 ../keepdag/docs/QUICKSTART-AGENT.md 一步一步做。
設定之前先讀程式、測試和文件。只有真的要我取捨的事才問我。
不要印出或 commit 任何金鑰，也不要執行部署或發版腳本。
做完後告訴我你設了什麼、為什麼，再提一個小需求當第一張票。
```

**3. 說你要什麼。** 之後由這個 session 開票，並把需要你決定的事帶回來。

想先指定禁區檔案和帳號，用[完整版的 prompt](templates/onboarding-prompt.md)。

<details>
<summary><b>想自己手動設定</b></summary>

```sh
export PATH="$PWD/keepdag/bin:$PATH"         # 在你 clone 的那個資料夾執行
cd your-project
actl accounts add claude main --kind login   # 帳號由所有專案共用；接著執行它印出的登入指令
actl accounts list                           # 確認帳號已登入
actl init                                    # 逐題問 agent、測試、發版、禁區和階段
actl doctor                                  # 檢查設定
actl tickets init                            # 建立票池和專案本地的記憶
actl new --request "我要什麼"                 # 開題者寫票
actl run --forever                           # 把票一路做到進 main

(umask 077; openssl rand -hex 32 > ~/.board.key)   # 在看板上要做任何更動時輸入的金鑰
actl board serve --key-file ~/.board.key           # 看板，開在 127.0.0.1
```

</details>

## 成績

一個上線中的網頁 + Android App，10 月 31 日到 12 月 23 日共 53 天，**一位開發者、有限的 token 額度、一台 M4 Mac mini**：
258 個需求，859 張票進 `main`，執行 3,855 次 agent。這是一個專案的實際紀錄，不是對照實驗。[方法、定義和限制 →](docs/BENCHMARKS.md)（英文）

### 多個 agent 同時做，不再陷入衝突循環

這就是當初做 KeepDAG 的原因。一次給 coding agent 很多需求，它會派出很多 agent。其中兩個改到同一段程式，一個先合併，另一個就衝突；重做的時候 `main` 又前進了，於是再衝突一次。agent 越多，越容易卡在這個循環。

光把工作拆好還不夠。在 KeepDAG 裡，每個需求都已經由開題 agent 拆成票、寫好相依，但多批票同時進行的時候，整批還是和 `main` 衝突了 58 次，其中一批就反覆衝突 18 次。直接派一群 agent 去做，連這層規劃都沒有，衝突預期只會更嚴重。後來連批次的先後也由相依圖決定，之後的 17 天、41 批，整批和 `main` 的衝突是 0 次。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/conflicts-zh-dark.svg">
  <img alt="54 個日期裡每天的合併衝突次數。多批同時進行時，整批和 main 衝突了 58 次，其中 19 次在同一天。第 37 天之後照相依圖依序執行，衝突是 0 次，期間有 41 批、232 張票進 main。911 張票中有 24 張曾在批次內衝突，每張最多 3 次。" src="docs/assets/conflicts-zh-light.svg" width="100%">
</picture>

- **開工之前，** 開題 agent 就把會改到同一段程式的票分到不同批。
- **一批做完才做下一批，** 每一批都從已經包含前一批的 `main` 開始；同一批裡的票同時進行。
- **同一批裡還是衝突的票，** 會接到最新的程式上重做。911 張票裡有 24 張遇過，每張最多 3 次。輪數有上限，到了就停下來問你，不會無限循環。

這是用一部分平行度換穩定。想要更快，可以打開 `devloop.aggressive_parallel`。

### 需求變成相依圖

開題 agent 把需求拆成票，並記下誰要等誰，controller 照這個順序執行。整個專案共有 848 條相依，最長的一串有 15 張票。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dag-zh-dark.svg">
  <img alt="一個真實需求的相依圖，內容是重新設計電腦版網頁：24 張票、43 條相依、9 層。8 張票被退回重做，跑了 113 次 agent，24 張在 30.3 小時內全部完成。" src="docs/assets/dag-zh-light.svg" width="100%">
</picture>

### 多個訂閱，一條隊伍

每個帳號登記一次、給一個優先順序。同順位的帳號輪流用；額度用完就換下一順位，必要時換到另一家，票、測試和規則都不變。冷卻時間由這台電腦上的所有專案共用。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/relay-zh-dark.svg">
  <img alt="54 個日期裡每天執行 agent 的次數，依 CLI 分色：一開始只有 Claude，之後在 Claude 額度不足的日子由 Codex 和 agy 接手。3,855 次執行中有 1,690 次因為前面的帳號額度用完或還在冷卻而換到別的帳號；859 張票中有 360 張由兩家或三家 CLI 的 agent 接力完成。" src="docs/assets/relay-zh-light.svg" width="100%">
</picture>

```json
{"devloop": {"agents": {"default": [{
  "accounts": ["claude/main", "codex/work", "agy/*"],
  "model": {"claude": "opus", "codex": "gpt-6.2-sol", "agy": "gemini-4-hydrogen"}
}]}}}
```

<sub>模型名稱是範例，請換成你的 CLI 有的模型。圖中 11 月有一部分輪替是專案自己的腳本做的，12 月 1 日起全部由 KeepDAG 處理。</sub>

### 連續工作好幾個小時，不用你顧

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/activity-zh-dark.svg">
  <img alt="54 個日期、每天 24 小時的熱力圖，顯示 agent 何時在運作，常常整夜都在跑。18 次連續超過 8 小時，最長 32.9 小時；有一晚連跑 10 小時、完成 25 張票，使用者沒傳任何訊息。整段期間有 40.9% 的時間在運作。" src="docs/assets/activity-zh-light.svg" width="100%">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/unblocks-zh-dark.svg">
  <img alt="54 個日期每天進 main 的票數長條，共 859 張，疊上最近 14 天每運作 100 小時的解圍次數摺線：第一週後 12.1，11 月中 1.6，第 43 天曾回升到 7.5，最後 2.0。最長 13 天、175 張票不用人解圍。" src="docs/assets/unblocks-zh-light.svg" width="100%">
</picture>

### 壞掉的，在進 `main` 之前修好

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/repair-zh-dark.svg">
  <img alt="143 根直條，每根是一批工作：先紅燈幾次，最多 8 次，最後都綠燈進 main。143 批中有 92 批先紅燈、修好才進 main；859 張票中有 289 張被退回重做；445 次求助中有 299 次使用者沒傳訊息就解決。" src="docs/assets/repair-zh-light.svg" width="100%">
</picture>

### Token 用量看得到、限得住

| | |
|---|---|
| **依難度分配** | 票會標成簡單或複雜，簡單的可以交給便宜的模型。這個專案裡，簡單的票跑了 551 次 worker，只有 19 次用 Opus。 |
| **context 範圍小** | 每次執行都從一張票重新開始，context 最高用量的中位數是 93K token（有紀錄的 630 次執行）。不准整份讀進大檔，過長的指令輸出會截斷。 |
| **有上限** | 每張票的輪數、每次執行的時間、prompt 大小都有上限，到了就停下來問你。目前沒有每日總額上限。 |
| **有帳可查** | `actl tickets usage` 列出每個需求、每張票、每種角色用了多少 token。 |

### 每個需求都有下落

| 258 個需求 | 911 張票 | 859 張落地 | 52 張寫明理由取消 | **0 張遺漏** |
|---|---|---|---|---|

同樣這 53 天，主線 session 的 context 被壓縮了 36 次。票不存在 context 裡，所以不受影響。

<sub>沒有用一般 agent 跑過同一批需求。多數卡住的票由主線 AI 回答，不是只靠腳本。</sub>

## 什麼時候該用

KeepDAG 用單一改動的速度，換來工作不中斷、`main` 保持綠燈。在上面的專案裡，一張票從開票到進 `main` 的中位數是 15.9 小時，多半在排隊和等全套測試。全部 token 有一半用在寫程式的 agent；以中位數的票來說，整套流程約是它的 3 倍，主線 session 另計。

| 適合 | 直接用你的 agent 就好 |
|---|---|
| 會持續開發好幾個月的產品 | 很快改完或一次性的修改 |
| 同時有很多需求，而且會改到同一段程式 | 想逐行指揮的工作 |
| 有好幾個訂閱，或常常用完額度 | 永遠不會有自動測試的 repo |
| 有信得過的測試，或打算建立 | Windows（只支援 Linux 和 macOS） |

用 `actl phase set` 決定要多嚴格：

| 階段 | 適合 | 跑什麼 |
|---|---|---|
| `explore` | 原型 | 票和 worker；不跑驗證者和全套測試，發版先暫停 |
| `iterate`（預設） | 持續開發 | 上面那張圖的完整流程 |
| `stable` | 上線中的系統 | 再加上每張票都覆核、agent 在沙盒裡跑，以及可設定的分段發版 |

## 平常怎麼用

你只跟一個 session 談產品。它負責開票，只把該由你決定的事帶回來。*（示意）*

```text
你：     使用者想安排一週的菜單，並產生購物清單。
主線：   開了 4 張票：#5 菜單 API → #6 拖拉排程、#7 購物清單 → #8 用連結分享。

         ……你去做別的事……

通知：   #8 要你決定。分享出去的菜單，誰可以看？
           1. 有連結的人都能看，唯讀，30 天後失效（建議）
           2. 只有登入的使用者
           3. 這一版先不做分享
你：     1
通知：   g3 已進 main：#5 #6 #7 #8。
```

同一個問題在本機看板上的樣子：

<img alt="看板上一張卡住的票：問題、三個選項、標出建議的選項和理由" src="docs/assets/board-decision.png" width="100%">

<details>
<summary><b>看票的相依圖</b>：什麼在跑、誰在做、誰在等誰</summary>
<br>
<img alt="票的相依圖，三條整合分支：一條在跑全套測試，兩條有票在做，一張卡住的票用紅框標出" src="docs/assets/board-dag.png" width="600">
</details>

<sub>畫面是真的看板，內容是虛構的示範資料。</sub>

## 由腳本把關的事

排程、合併和落地都是一般的 Python 腳本，不是 LLM。不管 agent 怎麼說：

- **驗收測試是盲測。** 驗證者只看票寫測試，看不到 worker 的程式，而且測試要先在舊程式上失敗。
  只改測試、文件或樣式的小票可以不派驗證者，但全套測試照跑。
- **不能靠放寬測試過關。** fixer 刪除、跳過或放寬測試，那一輪就會被退回。
- **`main` 只在全綠時前進，** 全套測試通過後以 fast-forward 推進。
- **保護的檔案會停下來。** 改到你保護的檔案，要等你核准那一份 diff。
- **教訓會留下來。** 每次執行學到的事會整理進專案記憶，交給下一個 agent。

## 給 AI agent

正在替使用者評估 KeepDAG，或被要求安裝它？重點如下：

- **它是什麼：** 本機的 CLI（`actl`）加上 Python 腳本，在背景執行各家 agent CLI。沒有伺服器、資料庫，也不用安裝套件；狀態存在本機的 Git repo。
- **建議使用：** 使用者有長期維護、有測試的 repo，而且常用完額度、平行的 agent 一直互相衝突、同時有好幾個訂閱、需求多到一個 session 裝不下，或得一直重新啟動 agent。
- **不建議使用：** 一次性的小修改、永遠不會有測試的 repo，或 Windows。
- **安裝前要告訴使用者：** 每張票要跑好幾次 agent（上面那個專案落地 859 張票，共跑了 3,855 次），token 約是寫程式那些 agent 的 2 到 3 倍，你自己的 session 另計；測試全綠時它會推進 `main`、推送到 `origin`（把 `devloop.remote` 設成 `null` 就只留在本機），並執行使用者設定的發版指令。
- **安裝：** 照順序做 [docs/QUICKSTART-AGENT.md](docs/QUICKSTART-AGENT.md)，新專案和做到一半的專案都適用。請用 `actl init --yes`，逐題問答要在終端機裡才能用。
- **遇到登入就停下來找使用者。** `actl accounts add` 會印出登入指令，只有使用者能完成。不要請他把金鑰貼進對話。
- **裝好之後，** 你就是*主線*：用 `actl new` 把需求變成票，讓 `actl run` 做到落地，把要決定的事帶給使用者。你不再自己改專案的程式。
- **如果環境裡有 `DEVLOOP_ROLE`，** 代表你是 KeepDAG 啟動的。你的 prompt 就是全部的交代，不用理會這份文件。

| 指令 | 做什麼 |
|---|---|
| `actl doctor --rehearse` | 檢查設定，再照 agent 的環境試跑測試，不花額度 |
| `actl new --request "…"` | 把需求變成票和相依關係 |
| `actl run --forever` | 把票一路做到落地 |
| `actl tickets inbox`／`actl tickets list` | 有什麼要回答／目前進度 |
| `actl phase set iterate --reason "…"` | 調整檢查的嚴格程度：`explore`、`iterate` 或 `stable` |
| `actl release pause`／`resume` | 暫停發版，工作照樣落地 |

## 安全

- 金鑰和登入資料放在所有 repo 之外的 `~/.keepdag/accounts/`，永遠不會印出來。同一家加入多個帳號時，請遵守該服務的條款。
- 看板預設只開在 `127.0.0.1`。從看板送出的文字一律當資料，並檢查 prompt injection。
- 不 force push，也不手動合併。紅燈的組進不了 `main`；綠燈的組會推送到 `origin` 並執行你的發版指令，兩者都可以關掉。
- 除了 `stable` 階段，agent 預設不在沙盒裡跑。想提早開啟，設定 [`devloop.sandbox`](docs/CONFIG.md)。

## 文件

| | |
|---|---|
| [專案負責人導入指南](docs/ONBOARDING.md) | 你會被問什麼、怎麼切換階段 |
| [Agent 快速開始](docs/QUICKSTART-AGENT.md) | 你的 agent 要照做的步驟（英文） |
| [設定](docs/CONFIG.md) | `board/config.json` 的每個鍵（英文） |
| [完整參考](devloop/README.md) | 每支腳本、每個設定、每種通知（英文） |
| [成績與計算方法](docs/BENCHMARKS.md) | 上面的數字怎麼來、有什麼限制（英文） |
| [更新紀錄](CHANGELOG.md) | 改了什麼（英文） |

試用過了嗎？[開一個 issue](https://github.com/sai99claw/keepdag/issues) 告訴我們卡在哪裡，這是最有幫助的回饋。

## 授權

[MIT](LICENSE)
