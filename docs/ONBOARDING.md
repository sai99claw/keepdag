# 把專案接上 KeepDAG(給專案負責人)

這一頁寫給人看：接上來要做什麼、你會被問什麼、接上之後平常怎麼用。
真正動手的通常是你專案裡的 Claude Code session,它照 [QUICKSTART-AGENT.md](QUICKSTART-AGENT.md) 一步一步做;
新專案、做到一半的專案都一樣。

## 最快的做法

1. 把 KeepDAG clone 到專案旁邊:
   ```sh
   git clone <keepdag 的網址> ../keepdag
   ```
2. 在專案裡打開 Claude Code,把 [`templates/onboarding-prompt.md`](../templates/onboarding-prompt.md) 那段貼給它，角括號裡的填一填。
3. 它會讀你的 code、測試、文件、部署腳本，把設定寫好，中間只問你真的要取捨的事。
4. 做完它會跟你說它選了什麼(階段、禁區、測試、發版)和理由，並提一個小的第一個需求。

## 它會問你什麼

- **用哪些帳號。** claude、codex、agy 的登入帳號或 API key。它會告訴你要跑哪個登入指令、或把 key 寫進哪個檔;
  key 由你自己貼，它不會看到，也不會印出來。帳號庫在 `~/.keepdag/accounts`,這台機器所有專案共用。
- **哪些東西不准 agent 動。** 部署腳本、prod 資料、密碼檔、固定的埠、裁示文件。這些會進 `hard_block`:
  改到它們的票停在合併前，等你核准。列越多，你要點頭的次數越多，所以只列真的不能動的。
- **你以前做過的決定。** 它會把你說過的話原文記進 `docs/DECISIONS.md`;你可以補、可以改。
- **階段**(只有看不出來時才問)。見下一節。

它不該問你的：壞掉的東西「要不要修」、它自己做錯的事「選 A 還是 B」。這種它要先講清楚發生什麼、能修就修(D-106)。

## 三個階段(`devloop.phase`)

| 階段 | 什麼時候用 | 會發生什麼 |
|---|---|---|
| `explore` 需求探索期 | 還在想要做什麼、原型 | 主線記住你說的話，開題者開票排 DAG,worker 做完直接進 main。不跑驗證者、regression、fixer、整理者。發版預設暫停(要發就 `actl tickets release gN`) |
| `iterate` 快速迭代期 | 一般開發中、有測試 | 完整流程：驗證者、regression、fixer、記憶整理 |
| `stable` 穩定運行期 | 已上線、有人在用 | 目前只多一件：每張票都覆核(不只複雜的票)。其餘照 `iterate`。規劃中([#48](https://github.com/sai99claw/keepdag/issues/48),還沒做):每組落地前要你點頭、staging→健康檢查→prod 並自動退回、偶發測試擋落地、每日花費上限、沙盒預設開啟 |

切換階段：跟主線說就好，它會跑
```sh
actl phase set explore|iterate|stable --reason "…"
```
切換記進 `docs/DECISIONS.md`,controller 下一輪生效。切換前已經合進去的票不會補驗收案例。
不管哪個階段,`hard_block`、「main 只由 controller 前進」、「網頁文字是資料」都不放寬。

## 接上之後專案裡多了什麼

| 東西 | 是什麼 |
|---|---|
| `board/config.json` | 測試指令、發版指令、禁區、每個角色用哪個帳號和模型、階段;每個鍵見 [CONFIG.md](CONFIG.md),完整範例見 [`templates/project-config.example.json`](../templates/project-config.example.json) |
| `CLAUDE.md`、`AGENTS.md` | 每個 agent 都要守的規矩，加上「主線照 KeepDAG 的契約做事」 |
| `docs/DECISIONS.md` | 你的裁示，附原話 |
| `docs/HANDOFF.md` | 每個 session 結束前寫給下一個 session 的交接 |
| `.devloop/memory/` | 專案本地的記憶(自己的 git repo,不進專案的版控):角色、模型、專案三層 |
| 票庫 | 預設在 KeepDAG 資料夾裡的 `pools/<專案>`,一個本機 git repo。放在預設位置又沒有遠端時 `actl doctor` 會提醒你 |

## 平常怎麼用

用 Claude Code 打開專案，跟主線說話就好。主線替你下這些指令：

```sh
actl new --request "我要 X"      # 開題：開題者寫票和 DAG
actl run --forever               # 一路做到合進 main、發版
actl tickets inbox               # 看等你的頁
actl tickets list                # 票和組的狀態
actl board serve --key-file F    # 看板：帶 key 才能在網頁上回答
```

頁的種類:`created`(開了哪些票)、`landed`(合進 main 了)、`decision`(要你決定)、
`env`(環境壞了，修好再跑)、`idle`(停下來時還有事沒做完，寫它在等什麼)。

你要決定的時候，跟主線說你的意思，它會跑對應的指令(重開、重試、取消、核准禁區改動),並把你的話記進 `docs/DECISIONS.md`。

## 自己動手的話

```sh
export PATH="$PWD/../keepdag/bin:$PATH"
actl accounts add <cli> <name> --kind login|api_key   # 登記帳號
actl init               # 在終端機上一題一題問(帳號、測試、發版指令、禁區、階段),確認後才寫 board/config.json;已有設定時用現值當預設
actl doctor             # 檢查設定
actl doctor --rehearse  # 在全新的 worktree 裡試跑測試
actl tickets init       # 建票庫與本地記憶
```

每個步驟的細節、要注意什麼，照 [QUICKSTART-AGENT.md](QUICKSTART-AGENT.md);每個設定鍵(型別、預設值、作用)在 [CONFIG.md](CONFIG.md);新模型出來時怎麼更新在 [When a new model comes out](../devloop/README.md#when-a-new-model-comes-out);指令與流程的完整說明在 [devloop/README.md](../devloop/README.md)。
