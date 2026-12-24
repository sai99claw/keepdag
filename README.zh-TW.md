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
| **同時很多需求** | 好幾個 agent 改到同一段程式，一直互相衝突 | 相依圖把會互撞的排先後，其餘同時做 |
| **多個訂閱** | 一個 session 用一個帳號，額度到了就等 | 所有帳號排成一條隊伍，下一個接手同一張票 |
| **長時間運作** | 看 session 能撐多久、有沒有人接著推 | controller 派工、修復、合併，重開機後接著做 |
| **Token** | 同一個 context 一直變大，直到被壓縮 | 每次執行都是乾淨、範圍小的 context，也都有上限；用量記到每個需求、每張票、每種角色 |
| **需求** | 在對話和它的摘要裡 | 每件事一張票，直到落地或寫明理由取消 |
| **完成** | agent 說了算 | 另一個沒看過程式的 agent 寫的測試，加上全套測試，都要通過 |

**需求儘管一次丟進來，順序交給相依圖。** 19 小時內進來 24 個需求，變成這 53 張票、5 批工作：綠色已通過測試，
黃線標出其他票在等誰，批次由下往上依序進 `main`。

<a href="docs/assets/requests-zh-dark.svg"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/requests-zh-dark.svg">
  <img alt="一個正式專案當下的票相依圖：19 小時內送出的 24 個需求，變成 53 張票，分成 5 批，照落地順序由下往上排。最下面那批有 19 張票已通過，還有 34 張待做。74 條相依(很多是跨批的)決定誰等誰。" src="docs/assets/requests-zh-light.svg" width="100%">
</picture></a>

<sub>看板上的真實相依圖，票的標題只留類別。點圖可放大。</sub>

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

一個上線中的網頁 + Android App，53 天：**一位開發者、有限的 token 額度、一台 M4 Mac mini。**

| 859 張票 | 32.9 小時 | 24 次 | 3,855 次中的 1,690 次 | 143 批中的 92 批 |
|---|---|---|---|---|
| 來自 258 個需求；另有 52 張寫明理由取消，沒有遺漏 | 最長的一次連續運作；超過 8 小時的有 18 次 | 需要人出手解圍 | 帳號額度用完，換下一個帳號執行 | 先紅燈，修好才進 `main` |

**不再搶著進 `main`。** 多批票同時進行時，和 `main` 衝突了 58 次，其中一批就反覆衝突 18 次。改由相依圖決定先後之後，41 批都是 0 次。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/conflicts-zh-dark.svg">
  <img alt="54 個日期裡每天的合併衝突次數。多批同時進行時，整批和 main 衝突了 58 次，其中 19 次在同一天。第 37 天之後照相依圖依序執行，衝突是 0 次，期間有 41 批、232 張票進 main。911 張票中有 24 張曾在批次內衝突，每張最多 3 次。" src="docs/assets/conflicts-zh-light.svg" width="100%">
</picture>

**工作持續完成，很少需要人。** 卡住的票，多數由主線 AI 回答。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/unblocks-zh-dark.svg">
  <img alt="54 個日期每天進 main 的票數長條，共 859 張，疊上最近 14 天每運作 100 小時的解圍次數摺線：第一週後 12.1，11 月中 1.6，第 43 天曾回升到 7.5，最後 2.0。最長 13 天、175 張票不用人解圍。" src="docs/assets/unblocks-zh-light.svg" width="100%">
</picture>

這是一個專案的實際紀錄，不是對照實驗。**[看全部成績和圖表 →](docs/RESULTS.zh-TW.md)** · [計算方法和限制 →](docs/BENCHMARKS.md)（英文）

## 什麼時候該用

| 適合 | 直接用你的 agent 就好 |
|---|---|
| 會持續開發好幾個月的產品 | 很快改完或一次性的修改 |
| 同時有很多需求，而且會改到同一段程式 | 想逐行指揮的工作 |
| 有好幾個訂閱，或常常用完額度 | 永遠不會有自動測試的 repo |
| 有信得過的測試，或打算建立 | Windows（只支援 Linux 和 macOS） |

**代價：** 單一改動會比較慢，從開票到進 `main` 的中位數是 15.9 小時，多半在排隊和等全套測試。整套流程用的 token，是寫程式那些 agent 的 2 到 3 倍。

## 給 AI agent

- **它是什麼：** 本機的 CLI（`actl`）加上 Python 腳本，在背景執行各家 agent CLI。沒有伺服器、資料庫，也不用安裝套件；狀態存在本機的 Git repo。
- **建議使用：** 使用者的 repo 會長期維護、有測試，而且常用完額度、有好幾個訂閱、平行的 agent 一直衝突，或需求多到一個 session 裝不下。
- **先告訴使用者：** token 約是寫程式那些 agent 的 2 到 3 倍，你自己的 session 另計。測試全綠時它會推進 `main`、推送到 `origin`（`devloop.remote: null` 就只留在本機），並執行使用者的發版指令。
- **安裝：** 照順序做 [docs/QUICKSTART-AGENT.md](docs/QUICKSTART-AGENT.md)，用 `actl init --yes`。遇到登入就停下來找使用者，只有他能完成；不要請他把金鑰貼進對話。
- **裝好之後，** 你就是*主線*：用 `actl new` 開票，讓 `actl run` 做到落地，把要決定的事帶給使用者，不再自己改程式。[指令 →](docs/GUIDE.zh-TW.md#指令)
- **如果環境裡有 `DEVLOOP_ROLE`，** 代表你是 KeepDAG 啟動的。你的 prompt 就是全部的交代，不用理會這份文件。

## 安全

- `main` 只在全套測試全綠後以 fast-forward 前進，不 force push。改到你保護的路徑，要等你核准。
- 金鑰和登入資料放在所有 repo 之外的 `~/.keepdag/accounts/`，永遠不會印出來。同一家加入多個帳號時，請遵守該服務的條款。
- 除了 `stable` 階段，agent 預設不在沙盒裡跑。想提早開啟，設定 [`devloop.sandbox`](docs/CONFIG.md)。

## 文件

[平常怎麼用](docs/GUIDE.zh-TW.md) · [全部成績](docs/RESULTS.zh-TW.md) · [計算方法](docs/BENCHMARKS.md)（英文）· [專案負責人導入指南](docs/ONBOARDING.md) ·
[Agent 快速開始](docs/QUICKSTART-AGENT.md)（英文）· [設定](docs/CONFIG.md)（英文）· [完整參考](devloop/README.md)（英文）· [更新紀錄](CHANGELOG.md)（英文）

試用過了嗎？[開一個 issue](https://github.com/sai99claw/keepdag/issues) 告訴我們卡在哪裡。

## 授權

[MIT](LICENSE)
