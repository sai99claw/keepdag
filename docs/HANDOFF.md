# 交接

## 2026-09-12 v0.1 建 repo
- 由 tabby_pool 主線(Fable)設計文件與契約;程式部分(`scripts/`、`board/`)由 Opus 從 tabby_pool 抽出並去專案名,見 `docs/TODO.md` §1 打勾狀況。
- **還沒有任何專案用過這個 repo。** 第一個使用者會是 tabby_pool 自己(TODO §0)。
- 下一個 session 該做的:照 `docs/TODO.md` §1 沒打勾的順序做,每做一項 `ticket.py` 開一張票、發事件,讓控制台從第一天就有資料。

## 2026-09-12 午前:程式部分落地,quickstart 在乾淨 clone 走通
- `scripts/{ticket,event,memory}.py`、`{land,gate,heartbeat,new-session}.sh`、`board/board.py`、`code-map/check-stale.py`、通用 `DISPATCH-TEMPLATE.md`,**145 條測試綠**(主線自己跑過),11 條變異各紅在對的地方。
- **真跑過**:乾淨 clone → `new-session.sh` → `ticket.py create` → `event.py tail` → `board.py --port 0` → `heartbeat.sh` → `ticket.py verify`。README 的 quickstart 就是那一趟的指令。
- 走的時候抓到兩個新來的人會卡的地方(子指令 `--help` 空、不認得的旗標不說認得哪些),已修;`--help` 裡的範例有測試真的拿去跑。
- 裁示:D-006(模型私有記憶 2K、老師帶學生、上限可打破但要理由)、D-007(模型討論標準格式,整理沒有討論檔不准跑)。
- `docs/REHEARSAL.md` 有七條「還只在演練裡成立」的保證——**下一個 session 第一次真的用到某條時,確認過就把那一列刪掉**。
- 還沒做:`docs/TODO.md` §0 遷移(第一個使用者是 tabby_pool 自己)、§2 第二版。控制台只綁 127.0.0.1、沒有 key 驗證。
- 主線自己踩的坑記在 `memory/model/fable.md`(`git add -A` 掃進別人未完成的檔)。

## 2026-09-21 流程定案:調度員退場、驗證者只寫案例、狀態檔進腳本
- **角色只剩七個**(`docs/ROLES.md`):產品負責人、主線、開題者、Worker/實作者、驗證者、落地器(腳本)、知識維護。
  **調度員 / 排程器整個拿掉**(D-010,不是瘦身):順序由主線決定或由腳本依 `allowed_write_paths` 提案;
  `memory/role/dispatcher.md` 已刪,`scripts/new-session.sh` 的 `scheduler` 角色換成 `opener` / `verifier`。
- **驗證者只寫案例**:證明案例是對的(乾淨主線紅、patch 綠)、登記 tag、把怎麼跑寫進票的 `verify` 欄、交
  `patch-verify.diff`、結束。**VERDICT 退場**;主線的「覆核 = 讀 patch 記 `review`」留著,那不是驗證者。
  票多兩格:`verify`({files,tags,run,notes})與 `review`,`ticket.py create` 有 `--verify-file/-tag/-run/-note`。
- **狀態檔已經是程式**:`scripts/status.py` + `gate.sh --ticket <n>` + `land.sh`,寫 `reports/t<n>-status.json`
  (state / rc / failures 逐條含 log 與 excerpt / flaky)。gate 紅了會把每條紅的案例**單獨重跑一次**判 flake,全 flaky 視為綠。
- **規格已定、腳本還沒做**(`docs/WORKFLOW.md` 有一張表逐列標著):落地器用 headless `claude -p` 自動起新 worker
  (三輪上限)、land 前檢查 `verify.files` 在不在分支上、land 那一側的 flake 重跑。**不要當成已經做了。**
- 下一個 session:`docs/TODO.md` §2 第一條(排序做成腳本)與上面那張表沒打勾的三項;測試 `python3 -m unittest discover -s tests`(現在 172 條)。

## 2026-09-21 外部審查處置(D-014)+ 記憶整理裁示(D-013)
- **上一節那句「全 flaky 視為綠」已經被推翻了。** 外部審查(Codex astra)的實測反例:
  第一條測試污染共用狀態、第二條檢查乾淨狀態 —— 整組必紅、乾淨程序單跑必綠,所以舊規則
  **每一次都把順序依賴的 bug 判成偶發**。現在單跑綠只標 `suspected_flaky`,rc 不動,
  再用原順序整組重跑一次判真紅。逐條處置:`docs/review/2026-09-21-astra-workflow-review.md`。
- **狀態檔換形狀了**:`reports/t<n>/<run_id>/status.json`,一輪一個目錄、不覆寫,
  log 複製一份進去,帶 `repair_context`(交接包)與 `phases`(gate/merge/push 分開記)。
  讀舊路徑 `reports/t<n>-status.json` 的東西要改。
- **land 多了三道拒絕**:互斥鎖(`.land.lock`)、覆核(`review` 要綁票版本與分支 sha)、
  未處置的阻擋反駁(`objections[]`)。land **不關票**,它印「已合併、尚未關票」。
- **新工具** `scripts/verify-case.py`:`check`(乾淨主線該紅 / candidate 該綠,證據寫進票的
  `verify.baseline`;import 失敗不算紅)、`extract`、`tags-merge`。新 tag 改成一票一個片段
  `verify/TAGS.d/<票號>.md`。
- **`ticket.py` 多了**:`objections[]`、`--expect-attempt` / `--expect-state-version`(過期回報 rc=4)、
  票庫寫入鎖、`round <n> <r> --red`(三輪耗盡轉 Blocked、owner=main)、
  `close` 與 `set state Done` 共用同一份必要條件(弱檢查不准自動關票)。
- **D-013 記憶整理**:任一層記憶超標由**兩個模型**討論後整理;整理後**只留原則,不寫案例**
  (案例用票號引用);記憶與紀錄分開,紀錄類用 grep 不整份讀。`memory/model/*.md` 已照這規矩重寫。
- **自動派新 worker 這一輪沒做**(主線裁示,照審查總評的順序)。`docs/WORKFLOW.md` 的能力表
  已經逐項對著真實入口重寫,**未實作的那幾列寫明現在由誰手動做** —— 不要當成已經做了。
- 下一個 session:`docs/TODO.md` §2 沒打勾的那幾項;測試 `sh scripts/gate.sh --full`(現在 215 條 + 回歸層)。

## 2026-09-21(晚):規格已定的那七件事現在都有入口(D-015)

上一節說「自動派新 worker 這一輪沒做」。**這一輪做了**,連同 D-014 留在「未處置清單」
裡的另外六項。每一支都有測試,全套 292 條綠(`sh scripts/gate.sh --full`)。

| 入口 | 一句話 | 退出碼要看的 |
|---|---|---|
| `sh scripts/apply.sh <n> <patch> [<patch-verify>]` | 套 patch → 開 `t<n>` 分支與副本 → commit(訊息帶票號 + patch sha256) | 3 檔頭 / 預檢、4 套完對不上、5 越界 |
| `sh scripts/apply.sh rebase <n> <patch>` | 三向合併(祖先 = 票的 base_sha,我方 = 當前主線,對方 = base_sha + patch),跑 `apply.regen_cmd`、出乾淨 diff | 2 祖先取不出 / 3 patch 套不回 base_sha 或衝突(指名檔與行號)/ 4 空 diff(#17;以前的『`.rej`≠0 一律失敗) |
| `sh scripts/auto-fix.sh <n>` | 讀最新狀態檔,紅就派**新** worker,三輪上限 | 0 綠(停在 InReview)、1 三輪耗盡、3 反駁、4 沒有歸因、5 沒交 patch |
| `sh scripts/gate.sh … --auto-fix` / `sh scripts/land.sh … --auto-fix` | 把上面那一支掛在閘門 / 落地後面 | 閘門自己的 rc **不會**因此變綠 |
| `python3 scripts/inbox.py list\|show\|ack` | 終態一頁四句,開場印一次 | — |
| `python3 scripts/rules.py pack <角色> --model <模型>` | ≤ 4 KB 的派工文前言,砍掉的會指名 | 1 = 壓不到上限(那是這一支壞了) |

其他:flake 累計達門檻**自動開修復票**(同一案例只開一張,`flaky_auto_ticket: false` 可關);
land 拒收 `verify.files` 沒帶進來的分支(**rc=4**);`verify.py` 在同一個 `AC_RUN_ID` + 同一個 sha
下只跑一次同一組標籤(`--no-cache` 關);遷移步驟寫成表(`docs/TODO.md` §0),
`sync-to-project.sh` 把控制腳本同步到專案的 `scripts/control/` 並印出接點。

**在乾淨 clone 裡走過兩遍**(2026-09-21):
① new-session → create → `apply.sh` → gate → inbox → review → `land.sh`(全套 289 條綠)→ `close`
(close 正確地擋下來:那張票沒有回歸證據 —— D-014 的 Done 契約在守);
② 紅的票走 `gate --auto-fix`:派工 → 第 2 輪 patch → `apply.sh` 進同一條分支 → 閘門綠 → 票停在
`InReview`、收件匣寫「等覆核」。走的過程抓到三個只在乾淨 clone 才會現形的 bug
(開場那一行的反引號、`apply`/`auto-fix` 在副本裡算錯 repo 根、同一輪兩則收件匣互蓋),
都已修並各補一條會紅的測試。

**還沒做、而且是刻意的**:一批多張票落地時的歸責(要票↔案例的對照;猜錯的歸責比不歸責更貴)。
`docs/TODO.md` §0 的遷移**步驟**做完了,遷移**本身**還沒開始 —— 那要在那個專案裡做。

下一個 session:`docs/TODO.md` §2 剩下的(控制台驗證、排序腳本、推測性佇列、token 歸因、
產品功能地圖、多 repo),或直接開始 §0 的遷移。

## 2026-10-21 交接給雲端主線

本機主線(Mac)在 2026-10-21 停工,之後由雲端 session 當主線。`reports/`、`board/events.jsonl`、`../agent-control-wt/` 都不進 git,雲端看不到;下面是它們裡面你需要知道的事。最上層判準是 `docs/VISION.md`;這一波減法的裁示是 D-053〜D-059。

### 減法(D-054)進度
已落地並關票:#134 #135 #136 #137 #138 #139 #140 #141 #142 #143 #144 #145 #148,以及試走票 #150(D-057 ② 的「新流程從開題走到落地」已通過)。#104、#106 Cancelled(分支 t104 8692063、t106 19c7c7c 已推上 origin 留存,不落地)。

### 開著的票
| 票 | 停在哪 | 分支 / 頭 | 閘門 / 覆核 | 證據 |
|---|---|---|---|---|
| #146 needs_verifier 缺 = true、小件清理(simple) | 閘門綠;**land 時合併衝突**:雲端 worker 從舊 clone 的 main(685af04)開分支,與 #139/#142/#143/#145 撞 6 檔(board/README.md、board/board.py、scripts/auto-fix.sh、tests/test_board.py、tests/test_ticket.py、tickets/SCHEMA.md)。已派雲端 rebase,**結果未收**:看 origin 有沒有 `t146-r2-cloud` 且含 `EVIDENCE-t146r2.md` | `t146` 77f591a(origin 已推;= `origin/t146-cloud~1`) | 閘門 rc 0(舊基底);simple 不覆核 | worker 證據在 `origin/t146-cloud:EVIDENCE-t146.md` |
| #149 主線驅動雲端流程固定進 agent-control(complex、needs_verifier) | Ready,票面已照實測重寫(05151e2);depends_on #146 | 無 | 未跑 | 票面本身 |
| #147 文件整併 + T 端配套清單(simple) | Ready;依賴減法其餘票(#146、#149 落地後做);T 端清單在 outline,另加:#143 的 `migrate_acked_jsonl` 在 T 同步並跑過一次後移除 | 無 | 未跑 | 票面本身 |
| #93 交件前主線對齊 | Blocked、凍結:「繼續凍結到 DAG 排程(#119)落地」 | 無 | — | — |
| #117 #118 #119 #120 #123 #124 #125 | Draft;VISION 待確認:#117、#120 等減法做完再做 | 無 | — | — |

### 雲端 worker 的做法(#149 落地前照手動做)
1. 主線用 routine API(`ac-worker`,trig_01QywoxG8TwSBMex4o6Rn9nR,opus,disabled、只手動 run)**先 update 派工文、再 run**(同時送會讀到舊的)。派工文第一步一定要 `git fetch origin`。
2. worker 推 `t<n>-cloud`,最後一個 commit 只加 `EVIDENCE-t<n>.md`;驗證者另起一個 session,從 `origin/t<n>-cloud~1` 開 `t<n>v-cloud`。
3. 等交件:每 20 分鐘 `git fetch` + `git cat-file -e origin/t<n>-cloud:EVIDENCE-t<n>.md`(使用者允許的輪詢,D-058 補)。
4. 收件:確認最後一個 commit 只有 EVIDENCE → `git branch -f t<n> origin/t<n>-cloud~1`、開 worktree、`ticket.py set <n> base_sha / branch` → `gate.sh --branch --ticket <n>` → complex 才 `review.sh` → `land.sh t<n>`(全套紅時本機用 `AC_LAND_DEPTH=9` 不自動派本機 worker)。
5. 下一張要等前一張落地再從 main 開,否則合併衝突(#143、#146 都撞過)。

### 一定要在 Mac 上做的
- tabby_pool 的瀏覽器測試(Safari / Chrome 引擎、`scripts/test-for.sh --checkin`)與發版(`scripts/build.sh` → `deploy-prod.sh`,prod 資料在 `~/tabby-data/prod/`)。
- 本機工具:`land.sh` 的落地全套(約 38 分鐘)、`gate.sh`、本機 worktree、`sync-to-project.sh` 同步到 tabby、codex / agy CLI。
- tabby 的收件匣(`../tabby_pool_ctl/`)與 launchd 服務。

### 還沒裁 / 待辦
- 使用者:VISION 的 worker 順序寫 sol→opus,現在雲端排第一格(D-058),VISION 由使用者回寫。
- 2026-11-19 前後:拿 T 的反駁往上送比例回來問使用者(D-054 Q8)。
- 減法前後對比報告(D-055 ③ / D-057 ①):增刪行數、token、落地全套耗時。減法前全套基準:unittest 1155 條 1606 s + 回歸 340 條 686 s ≈ 38 分鐘(2026-10-19)。
- 擱著的新規則(D-053 減法期間不開):worker 只跑 1 輪沒用工具沒交件時自動重起一次。
- tabby 端:A 整個改好後才改 T(使用者原話);T 的 guard-main 還在(A 已刪)。

## 2026-10-22 雲端主線第一輪(給下一個主線)

雲端主線從 2026-10-21 接手(D-059)。這一輪在雲端走通了完整流程,減法 A 端做完並宣告完成(D-063 ②)。

### 現況
- 落地:#151(root 下測試)、#146、#149(`auto-fix.sh <n> --prepare`,D-061)、#147(文件整併,減法最後一張)、#152(子 agent token 進 cost[])。
- 落地(續):**#153**(d1d3bf9,complex、覆核 pass)—— `scripts/main_guard.py` 四個比對(HEAD / origin / 主 repo 工作樹 / hard_block.dirs)取代 land_attribution 與 rc 8 快照守衛;`--prepare` 那條路收件拒收是 apply rc 7,每次收件只比收的那一輪自己的快照。auto-fix.sh 3,414 → 3,203 行(沒到 2,959:歸屬判斷約 310 行已移進 main_guard.py,再砍只剩本票沒碰的派工 / 驗證者註解,worker EVIDENCE 理由)。A 端開著的票只剩凍結的 #93 與 Draft。
- 待查(沒開票):apply.sh 反駁去重太粗 —— #153 驗證者那筆 ticket-wrong 與 worker 那筆被當成同一筆沒記進票,主線手動補記(ba8c41d)。
- 其他開著的:#93 與 7 張 Draft 照舊凍結。

### 雲端主線的做法(實測過)
- 派工:`auto-fix.sh <n> --prepare worker|verifier` 印出四件事,原樣貼給 Agent 工具的子 agent(背景跑,交件主動回報)。被擋或紅 → 用 SendMessage 叫回同一個子 agent,不重新 prepare。手派(開題者、反駁驗證者)直接給四件事。
- gate / land 一律帶 `--no-auto-fix`(不加,紅了會起 headless worker)。覆核由 gate 綠後自動叫 `review.sh`(headless `claude -p`,雲端可用)。
- 票檔 / DECISIONS 一律 `land.sh docs`;本機要在 `main` 分支上跑。落地時 docs 通道會被 `.land.lock` 擋,等落地完再推。
- 容器 2026-10-21〜22 重啟 3 次:背景工作會被殺、子 agent 結果要從 tasks/*.output 讀。每收完一步就把票檔推上 main,別讓狀態只留在容器。
- GitHub App 要有 Contents 寫入(D-060);沒有的話 push 與 API 都 403。

### 使用者待辦(在 Mac 上)
- `scripts/sync-to-project.sh` 第 466 行「(不進票 cost[])」:#152 落地後要加 --prepare 例外;hard_block 檔,使用者自己改(D-065 ③)。
- **同一支 `scripts/sync-to-project.sh` 的 SCRIPT_LIST 要加 `scripts/main_guard.py`**(#153 新模組):#153 落地後、下一次同步到 tabby 之前一定要加,否則 tabby 的 auto-fix.sh import 失敗、apply.sh 回 rc 7(#153 反駁,deferred)。
- VISION:使用者自己加「執行位置(本機/雲端/子 agent)由主線依額度決定」(D-063 ④)。
- T 端(tabby):第 6 題「何時開始、要不要搬雲端」還沒裁;主線建議報告後開 T 票,寫碼與 Chrome 測試放雲端,Safari、發版、同步留 Mac。
- 2026-11-19 前後:T 的反駁往上送比例(D-054 Q8)。減法報告第二段:T 端跑完 10 張票後補每票成本對比減法前 30 天(D-063 ②)。

### 減法簡報
Claude Docs 文件「Agent Control 減法改動簡報」:https://claude.ai/artifact/RQKo3FxGWL1oFxTetQVwKR(含一覽、流程前後、雲端主線、待決題與裁示、第一段報告)。

### #147 的 T 端配套清單(D-062;原文抄自 #147 worker EVIDENCE,該檔在 worktree 外、不進 git)
讀不到的條目標「未讀」,要在 Mac 上補(`../tabby_pool_ctl/tickets` 不在 GitHub)。

Source: `sai99claw/tabby_pool` default branch, commit 7a5c0cfb (read 2026-10-21 through the GitHub file-content tool; read-only, nothing written).
**Limits**: cloning T and processing the downloaded file in the shell were refused by this session's permission classifier, so line numbers below are hand-counted from the raw file (±1, marked) or missing (marked "未讀"). T's `tickets_dir` is `../tabby_pool_ctl/tickets` (outside the repo), so old tickets (item 11) cannot be read from GitHub.
`scripts/control/.synced-from` = `990d739a37f3b99f1dfdb79c3cf89aed24f0e623` (read). `scripts/control/` holds apply.sh, auto-fix.sh, event.py, guard-main.sh, heartbeat.sh, inbox.py, memory.py, new-session.sh, repo-map.py, review.sh, rules.py, session-hook.sh, status.py, ticket.py, verify-case.py, verify.py, wtbase.sh — no agent-cost-hook.py, transcript-cost.py, role-models.py (A's SCRIPT_LIST, scripts/sync-to-project.sh:102, has them).

| # | T 現況 (file:line) | 改成 |
|---|---|---|
| 1 | `board/config.json`: no `hard_block`; `protected_paths` :110-115 = DECISIONS.md, scripts/build.sh, scripts/deploy-prod.sh, demo/data/** ; kill/port regexes live in `verify_lint.forbid` :83-94 (os\.kill, killpg, pkill, kill -, 1890[3-5], 18889, 15349, TABBY_BROWSER_ENGINES=) (hand-counted ±1) | add `hard_block` {paths: docs/DECISIONS.md, docs/VISION.md, scripts/build.sh, scripts/deploy-prod.sh; dirs: ~/tabby-data/prod/; patterns: 4 kill + 18903/18904/18889}; drop demo/data/**; remove `protected_paths` and `verify_lint` (case lint retired #138); land-ticket.sh / test-for.sh call ticket.py's hard_block check. land-ticket.sh has 0 occurrences of `protected_paths` (Grep -o on the fetched file), so where T enforces it today is 未讀 (likely the synced ticket.py at 990d739). Open question for main: outline drops 18905 / 15349 / TABBY_BROWSER_ENGINES= that T forbids today. |
| 2 | `scripts/land-ticket.sh`: contains `review_problems` x3, no `complexity` (Grep -o, no line numbers; 未讀 line-level) | require review only for complexity=complex; drop review binding |
| 3 | `scripts/land-ticket.sh`: `verify_strings` x17, `waiver` x9 (Grep -o, no line numbers); `scripts/test-for.sh` 未讀 | delete verify_strings match, verify.files checks, waiver, second close gate |
| 4 | land-ticket.sh: 未讀 (no `patch.diff` token found by Grep -o); `docs/DISPATCH-COMMON-RULES.md` §6 :79 still says deliver `diff -ruN … > $W/patch.diff`; §10 :~118-122 "交付後清副本" assumes archive copies (hand-counted) | receive the ticket-branch commit, not a patch (#144/#145 form) |
| 5 | `.claude/settings.json` :15-26 PreToolUse matcher Bash\|Read -> `scripts/control/guard-main.sh` (:21); no SubagentStop / SessionEnd entries; agent-cost-hook.py not present in scripts/control (hand-counted) | `actl hooks install` (replaces the guard-main.sh hook, adds SubagentStop / SessionEnd into A's clone) |
| 6 | `docs/DISPATCH-COMMON-RULES.md` §1 "工作區" :36-41: "改 `$W/work` … 沒有 `.git`" (:37), "**禁止一切 git 寫入動詞**(add / commit / … / rebase / tag / clean)" (:38) (hand-counted ±1); T config `rules.sections.worker` starts with "工作區" (board/config.json:26) so this is what T workers read | rewrite §1 to the branch-commit rule (same moment as syncing #144's auto-fix.sh) |
| 7 | `board/config.json` `memory` :95-106: `cap_chars: 2000` :96, `consolidators` [fable, codex:gpt-6-astra] :101-104, `inbox_max_lines: 20` :105; no `unit` / `raise_allowed` keys (hand-counted ±1) | drop cap_chars and inbox_max_lines (#134/#148: no fixed cap; inbox trigger is ≥5 lines or 3 days); `consolidators` list is also an old key (#122: single consolidator from role table) |
| 8 | `docs/TICKET-OPENER-PROMPT.md` :21 asks for "in-scope 檔案清單、allowed_write_paths", :23 asks for `verify_strings`, :27 ticket shape with `verify_strings`; no complexity field (hand-counted); `docs/roles/` (synced) not read | opener marks every ticket simple/complex; stop asking for allowed_write_paths / verify_strings; check T's own docs against synced docs/roles |
| 9 | `scripts/board.py` exists (T-owned); index.jsonl readers 未讀 | if it reads index.jsonl, switch to the reports/inbox/ directory (#143) |
| 10 | 未讀 on T side; A side: `scripts/sync-to-project.sh:493` prints "非產出物 … 同步不管它" for files in docs/roles not on the manifest (read) | clone A beside T, `actl doctor` then `actl migrate`; no sync run |
| 11 | T tickets live in `../tabby_pool_ctl/tickets` (board/config.json:4), not in the repo: 未讀 | leave old tickets' allowed_write_paths / verify_strings / review binding as history |

## 2026-10-26 A 是安裝即用的工具;可以交給 T 遷移

### 現況
- D-071〜D-075 全部落地:#159〜#167、#172(A 當工具)、#168、#169、#170、#171、#173、#178、#119(排程)、#179;整理票 #174〜#177。開著的只剩凍結的 #93(解凍條件「DAG 排程落地」已滿足,等使用者決定)與減法前的 Draft #117、#120、#123、#124、#125(D-075 保留)。
- 單一入口 `bin/actl`(`actl --help`)。專案 clone A 放旁邊(../agent-control),從 A 的 clone 對專案執行;更新 A = git pull。sync-to-project.sh 已退役、hard_block.paths 只剩 docs/DECISIONS.md、docs/VISION.md。
- 2026-10-26 主線實測:A 自己 `actl doctor` 無發現、`actl hooks check` 無變更;一個全新的空專案 `actl init` → `doctor` → `hooks install/check` → `test preflight` → `ticket list` 全通。

### 主線怎麼跑(取代 2026-10-22 節的做法)
- 一律從 `bin/actl` 操作(直接叫 scripts/*.sh 沒有 AC_HOME,規則包會拒絕起 agent)。
- 派工與落地交給排程:主線依使用者要求寫 `board/batches.json`(不進 git;schema 見 scripts/schedule.py 檔頭),`actl schedule plan` 看計畫,`actl schedule run` 跑(派 auto-fix、同時上限 2、依檔案重疊拆落地、落地紅修好自動重落、狀態寫 reports/schedule/)。只在終態看收件匣。
- 長跑一律 `setsid nohup` 脫離背景工具(工具 2 小時上限、容器會重啟);等待用「檔案出現」判斷,不要用 pgrep(會比對到自己)。
- 派出 worker 到收件前不落 DECISIONS / VISION(main_guard 會拒收整輪,#157 撞過)。
- A 測自己的分支時要用分支自己的 `bin/actl`(主線的 actl 會載入 main 的腳本,#119 撞過)。
- 記憶整理票:`AC_HOME=… AC_ROOT=… sh scripts/consolidate-memory.sh <n>` → `actl land docs` 記憶檔 → `ticket.py close <n> --landed <sha>`(要先落再關)→ discussions/ 也走 docs 通道(#179)。

### 給 T 的遷移
- 設計文件 docs/design/project-runnable-entries.md §1、§2、§4、§5、§7(入口名已改 actl)。T 的步驟:§7 T side 六步;測試介面 §4,範本 templates/project-tests.example.sh。
- 使用者待辦(T 端):hard_block 的 18905 / 15349 / TABBY_BROWSER_ENGINES= 要不要留(建議留)。

## 2026-10-27 A 的票清空;可以交給 T

### 現況
- 開著的票:0。D-076 之後的收尾全部落地:#124、#117(b3)、#125(b4,f524206)、#180 + #181(b5,7247ecf / a4a3755)、#182(b6,5235369)。#93 / #120 / #123 依 D-076 取消。
- `actl doctor` 無發現、`actl hooks check` 無變更、收件匣清空(全部 ack)。

### 這一輪學到的(給下一個主線)
- **案例重複被覆核退回的根因**是 test_plan 沒寫「誰寫案例」:#178 的舊規則讓沒指派的契約 worker 自己判、驗證者照 acceptance 寫,兩邊都寫(#117、#125 各多一輪)。#180 已改成:沒指派的契約,有驗證者(needs_verifier 沒寫或 true)就只有驗證者寫,沒有驗證者就 worker 寫。開題時仍建議逐條寫明寫案例者。
- **派出的驗證者量紅不碰 git**(#181 反駁 0,主線裁 B):auto-fix 起驗證者前把 base_sha 的樹與 sha 標記放進副本,派工文的 red 指令用 `--ref <那個目錄>`(#182)。agent_env 的隔離沒動;給驗證者一個 git 指標(A)與每輪手動指路(C)都不採用。
- **落地的全套會抓到票外的舊案例**:#125 落地時 tests/test_testiface.py 一條釘舊行為(86 不派)的案例紅,auto-fix 第 2 輪修好、排程自動重落一次(reland 1)——排程的「落地紅 → 修 → 重落」實際走通一次。
- `ticket.py set <n> --state X` 以前會默默寫一個叫 `--state` 的欄位(#180 A5 已改成拒絕);正確寫法 `set <n> state X`。
- `ticket.py create --depends-on 181` 寫出的 condition 是空字串,`schedule.py` 只認 `landed`;lint 會抓到,手補成 `{"id": …, "condition": "landed"}`。**還沒開票修**(小;要修就讓 create 預設 landed)。
- 容器這一輪又重啟兩次:`setsid nohup` 的鏈會一起死,接手時看結果檔停在哪一步,從那一步重接(worker 的 commit 與 EVIDENCE 都在磁碟上,不必重派)。

### 接下來
- 使用者把 T 遷移的 prompt 交給 Mac 上的 tabby session(見上一節「給 T 的遷移」);T 會問 hard_block 的 18905 / 15349 / TABBY_BROWSER_ENGINES=(建議留)。
- T 遷移時回報的問題,照「該 A 改的開 A 票、T 該 porting 的交回 T」分。

## 2026-10-31 devloop 成為正式迴圈(D-085)

### 現況
- 舊迴圈(apply / land / gate / auto-fix / review / schedule / ticket.py / rules.py …)、舊票、`verify/`、`code-map/`、舊流程文件都刪了,
  在 git 歷史裡。入口是 `actl new` / `run` / `tickets` / `board` / `test` / `check` / `doctor`。主線契約是新的 `CLAUDE.md`。
- A 的發版:`scripts/release.sh`(給落地的 commit 打 tag)。
- **A 自己的票庫還沒建**:要先有一個遠端 repo(例如 `agent-control-pool`),再 `actl tickets init`、`git -C pools/agent-control remote add origin …`。
  雲端容器是暫時的,沒有 remote 的票庫會跟容器一起消失。

### 真模型實測(demo 專案 `loop-demo5`,7 張票、4 組,全部落地)
- 走過的路:網頁送需求 → 開題(3 張票、DAG);驗證者案例紅燈檢查退回一次;同組合併衝突由 worker 解;注入一條全套才跑的規則 →
  regression 紅 → auto_fixer 修一輪 → 綠;開題者自己把系統性改動標成 `alone` 並依賴前一張;g4 開著時有人推 main →
  落地前 auto_fixer 把 main 合進來 → 重驗 → 落地;記憶整理(含兩個模型討論)跑了 8 次;每組落地都重產 code map、發版。
- 花費:33 次 agent 呼叫,CLI 回報約 10 美元(開題 2.2、驗證者 3.2、worker 1.4、記憶 3.1、修紅 0.2),輸出約 12 萬 token。
  驗證者(opus)比 worker(sonnet)貴;記憶整理在無限 token 模式下最貴,正式專案預設關著。
- 修掉的:agent 繼承主線 session 的身分變數;驗證者案例被退回時 worker 也重跑(現在只重跑驗證者);簡單票的 worker 拿到 opus 的
  模型記憶;案例模組載入失敗時紅燈檢查說錯原因。

### 接下來
- 使用者建 A 和 T 的票庫遠端 repo。
- T 接上:`board/config.json` 加 `devloop`(release、base_tests、hard_block)、`tests.*` 要一個 case 一列的結果(紅燈檢查靠它);
  T 的發版腳本只做 build 加 tag 還是包含部署,要使用者決定。
- 舊的設定鍵還在 schema 裡(下一版 config_version 拿掉);`scripts/status.py` 舊閘門的部分還沒瘦身。

## 2026-10-31(續)A 第一次拿自己跑 devloop;給 T 的接手 prompt

- A 自己的兩張票(驗證者 prompt 的標記改成不限 Python;macOS 從 `vm_stat` 讀可用記憶體)走 devloop 落地,main = 1de150a,
  CODE-MAP.md 第一次由 controller 產生並 commit。花費約 7.2 美元,其中 4.9 是把舊角色卡、舊模型卡(104 條)整理成新記憶的一次性成本。
- **發版在雲端容器裡必定失敗**:git proxy 只讓推分支,推 tag 回 403(實測)。tag `a-20261031-g1-1de150a` 只在這個容器裡。
  在 Mac 上跑就沒這個問題;在雲端跑 A 的票會每組多一頁 decision,照規則不重試。
- **A 的票庫在這個容器的 `pools/agent-control`,沒有遠端**:容器回收就沒了,整理好的記憶也一起沒。要保留就得給它一個遠端。
- 給 T 的接手 prompt 在這次對話裡交給使用者;T 的票庫用本機 sub repo(使用者裁示),發版腳本做到哪由 T 判斷。

## 2026-10-31(續二)T 的九個問題

- 答案在 D-086。A 的改動 8 張票(#3–#10)一輪落地,main = dfc0e96,花費約 8.7 美元(3 張 complex 有覆核)。發版一樣卡在雲端推不了 tag。
- **還沒解的流程缺口**:`docs/DECISIONS.md` 與 `docs/HANDOFF.md` 是主線寫的(DECISIONS 在 hard_block 裡,票不能改),但 main 只由
  controller 前進——所以主線的文件沒有路進 main,現在只在 `claude/repo-access-check-s7faow` 分支上。要使用者裁示怎麼進 main。

## 2026-11-01 T 第一輪回報的 4 個 A 問題

- 走 devloop 修好(#11–#14,g3),main = 0826f0e,約 3.8 美元:worker 被停掉時,開題者已交的改票結果由 issuer 在下一輪前補寫進票庫;
  開題者 prompt 禁止要 worker / 驗證者跑全套,並帶上 agent 時限與最近一次全套秒數;`actl tickets ready g<N>` 讓卡住的組回去等
  regression(修補輪數歸零、記一次使用者介入);doctor 的失效 hook 改成叫人手動刪。
- T 那邊:使用者讓 T 主線「直接改」完成接上 devloop 的收尾(測試介面、main 上兩條舊紅、退掉舊迴圈),做完才走 devloop。
  T 的 g1 卡住,A 更新後可以用 `actl tickets ready g1`,或照 T 的收尾取消 #1–#4。
- 發版在雲端依舊推不了 tag(每組一頁 decision,已 ack)。

## 2026-11-01(續)記憶獨立成資料夾(D-088)

- #15–#19(g4)落地,main = 90e806c,約 7.5 美元。A 的記憶現在在 A repo 的 `memory/`(角色 6、模型 3、專案 1,和票庫裡整理好的版本逐字相同),
  `board/config.json` 的 `devloop.memory` = `memory`。整理者寫記憶時直接 fast-forward 推進 A 的 main(只限 `memory/`)。
- 其他專案設自己的 `devloop.memory`;第一次缺檔時從 A 的 `memory/` 複製角色與模型記憶,專案記憶從空白開始。沒設的話照舊在票庫裡。
- 舊卡片轉 lessons 的匯入拿掉了。`claude/repo-access-check-s7faow` 分支上的 `memory-backup/` 是落地前的備份,現在可以不管。

## 2026-11-01(續二)T 回報的第二批問題、D-089、D-090

- g5(#20–#25,約 7.4 美元):改票清掉案例後不再合併(實測在 #27 第 2 輪生效);發版輸出存 `runs/release/<group>.log`,產物可寫
  `DEVLOOP_RELEASE_DIR`;中斷時記下已花的用量(outcome interrupted);成員全取消的組自動結案、`actl tickets cancel g<N>`。
- g6、g7(#26–#29,約 8.3 美元):merged 顯示「功能完成」、landed 顯示「驗證完成」;功能完成後票鎖住(#27,第一次卡在合併衝突,
  用 retry 從新 main 重跑才落地);auto_fixer 照票修、記下改過的案例、矛盾時發 decision;main 只動記憶與主線文件時落地不重驗
  (D-090,在 g7 實測生效:主線推 D-090 進 main 後,g7 只跑一次全套)。main = 6cc1406。
- 發版在雲端依舊推不了 tag,每組一頁 decision,已 ack。

## 2026-11-07 看板改版、流程修正、取消 Google 登入(D-091–D-093)

- g9(22 張:#30–#47、#50–#52)落地,main = e076e44:額度用完時暫停到重置、不扣輪;等機器名額不計逾時;一組最多 10 張;
  `ready g<N> --note` 把使用者的話交給 fixer(先過注入檢查);fixer 改舊測試要寫依據;`devloop.worktree_setup`;env 壞的組暫停、
  `tickets.py rerun g<N>`;答覆署名並收掉那一頁。看板:票 / DAG / Token / 主機分頁、篩選、時間軸、卡住原因 8 類、key 不進網址、
  portal 信任標頭(`board.trusted_user_header` + `board.allowed_users`)。
- g9 第一次 regression 全紅,原因是雲端容器的全域 git 簽章在大量 commit 下失敗(環境問題)→ g10(#54、#55)讓測試用隔離的 git 設定,
  adapter 把這類錯誤算成環境問題;g10 落地 c9e923c,g9 之後才綠。
- D-093:使用者不要看板有任何使用者登入。g11(#48 Google 登入、#49、#53)在落地前整組取消(先停 controller、中斷 #53 那一輪);
  「要你判」改成 #56(分頁)、#57(卡片按鈕,署名 = 信任標頭的使用者或 `user`)重開,g12 落地 d499d34。main 上沒有 login/Google 的 code
  (實測 git grep)。portal 信任標頭是主線判斷保留的,已請使用者確認。
- 發版在雲端依舊推不了 tag(g9、g10、g12 各一頁,已 ack)。
- 下一步:把更新說明交給 T(不含 Google OAuth);等使用者確認要不要留 portal 信任標頭。

## 2026-11-07〜08 T 的回饋、進行中分頁、D-094

- g13(#58):WorktreeSetup 測試在 macOS(/var → /private/var)誤紅,只改測試。g14(#59–#63,約 7.5 美元):開題者記花費、
  codex 額度訊息的重置時間、codex 用量(`devloop.prices`)、hard_block 只看票自己的 commit、`actl run` 停下時有事沒做完就發 `idle` 頁。
- g15(#64–#68,約 18.9 美元):看板「進行中」分頁,程序在 `<worktrees>/runs/live/` 留紀錄;發版腳本可印 `devloop-stage: <文字>`。
  #66/#67 矛盾由主線代答(照 #67),使用者事後同意並定成 D-094。main = 0be812b。
- 給 T 的更新說明已交給使用者(pull、重啟看板與 controller、發版腳本加 stage 行)。

## 2026-11-08(續)T 的 13–15、看板安全、決定頁選項、tickets wait

- g16(10 張,#69–#78)、g17(3 張,#79–#81)都一輪落地,合計約 37 美元,main = 8e0b05e。g16 剛好 10 張:組上限現在擋得住。
- T 的 13–15:main 前進時 controller 直接把 main 合進還在等的整合分支(只有衝突才算一輪);修完更紅的那輪會被退掉
  (commit 留在 refs/devloop/dropped/…);fixer 離開分支時由 auto_fixer 把 commit 接回;沒跑到 agent 的修復輪不算輪、不跑 regression。
- 看板檢查 Host 與 Origin(擋 DNS rebinding 與跨站送出);放在 proxy 後面要設 `board.public_url` 或 `board.allowed_hosts`。
- 決定頁附問題、選項與推薦,看板上是按鈕;`actl tickets wait` 取代自己寫的等待迴圈(CLAUDE.md 已改)。
- 「答覆自動回到對話裡」(UserPromptSubmit hook)使用者問了好處,主線建議先不做,未定。

## 2026-11-08(續二)DAG 即時狀態、D-095

- g18(#82、#83、#86)、g19(#84、#85)落地,main = 70c5757,約 18.6 美元(#84 先用滿 3 輪卡住:第 3 輪 worker 改了驗收,
  主線照頁上推薦 retry,第二次一輪過)。DAG:組的標題是即時狀態列、節點標角色 / 輪 / 模型 / 已跑多久、每個待派寫等什麼並畫到源頭、
  組內待做畫在組裡(#86:票離開組時從名單移除)、最上面的「待開」帶、30 秒自動更新。
- D-095:看板畫面只由程式讀票庫與腳本寫的紀錄畫出來,不花 LLM。

## 2026-11-13 記憶加「只動必要的地方」「越簡單越好」

- 使用者給了一份外部 CLAUDE.md(四條寫程式原則)要我看哪些能進多層記憶,選完後說「直接改」。主線直接改了 `memory/role/`:
  worker 加「票可以讀成兩種時提出改票」與「Scope and size」三條,reviewer 一條(每段改動要有票上的理由、沒要求的東西算問題),
  fixer 一條(最小修補、不順手整理)。依據 #27、#48 的合併衝突。「目標驅動」本來就是 devloop 的骨架,沒加。
- `memory/` 在 no_reverify_paths 裡,不觸發重驗。之後整理者照常整理這幾份。

## 2026-11-19 README 改版、驗證文章的記憶

- README 改寫成給人看的版本(問題、流程、角色),fable 審過。d8eb365 把「repo 裡有什麼」整張表刪了,讓 T19Acceptance
  (根 README 要有 `memory/` 列)在 main 上變紅;這次補回精簡的表修好。教訓:改任何文件前先跑讀那份文件的測試。
- `devloop/README.md` 角色表:驗證者與 worker 同時開工(原寫 before the worker)。
- 使用者給一篇 Claude Code 團隊談驗證的文章,主線直接寫進記憶:verifier 三條(端對端優先、性質測試、不靠 sleep)、
  worker / fixer 各一條(flaky 不能跳過、加 sleep 或重試)、reviewer 兩條(問題分級含既有問題、後一輪從前一輪接著看)、
  consolidator 兩條(什麼值得記、每次整理都要刪)、project 一條(判定改動的設定從專案根讀,不從被測分支讀)。

## 2026-11-20〜21 票庫重建、T 的 13 項、拆大測試檔

- 新容器沒有舊的 A 票庫(#1–#86 遺失)。重建 `pools/agent-control`,`dag.json` 設 `first_ticket_id: 100`(f50b578 讓
  `next_ticket_id` 讀這個下限),票庫推到 A 遠端的 `pool/agent-control` 分支(`devloop.pool_branch`),容器再重建也不會丟。
- T 的 13 項:多數已做過;要做的開成 g1(#100–#106,約 13.7 美元,main = 261eb16):合併衝突與改票作廢測試的輪不算輪(上限 2 倍)、
  `devloop.notify`(decision / env / idle 頁跑使用者指定的指令)、認得 `usage_limit_reached`、開題者撞額度只試一次並直說、
  依賴已落地時組要先含最新 main 才能加入、「知道了」框裡有字就擋、發版失敗頁寫停在哪一步並附 log 最後 15 行。
- 使用者問「很多票往同一個測試檔尾巴加測試對嗎」,說「直接改」:verifier 記憶加三條(測試放功能自己的檔或新檔、共用設定放
  helper 模組;每個 case 獨立;每個 case 要快),creator 一條(測試計畫不寫「加到某檔尾巴」)。
- 「A 的大測試檔也開票拆掉」:#107(g2,單獨驗)把 19,446 行的 `test_devloop.py` 拆成 17 個 `test_<領域>.py`,共用的放
  `loop_harness.py`。實測:拆前拆後 989 個 class.method 完全相同。regression 期間 auto_fixer 另修了一個真 bug(0b5330f):
  平行的 `git worktree add/prune` 互相破壞,現在用 flock 串起來。main = 5e3d09b。
  實測:17 個檔各自單獨跑都 OK,共約 13 分鐘;最慢 test_live 158s、test_regression_fixer 109s、test_machine 106s。
- 雲端發版照舊卡在推 tag 403,g1、g2 的頁都已 ack。
- 未定:UserPromptSubmit hook(答覆自動回到對話裡);驗證文章衍生的票(觀察模式閘門、覆核者評估、依 diff 觸發的清單)。

## 2026-11-21(續)regression 的 quick 與偶發重跑

- T 回報 regression 三個浪費:便宜的錯要等整套才抓到、修完只錯一個也重跑整套、偶發失敗燒掉一輪。使用者同意 1、3,2 不清楚。
  主線建議 2 不做:fixer 交回前本來就跑過它修的那幾個;第 2、3 輪剩的那一個多半是別處被弄壞(只有整套抓得到)或偶發(#109 處理)。
  這是從程式推的,沒看到 T 的 g48 紀錄;已請 T 比對 g48 各輪失敗清單確認。
- g3(#108、#109,fix 一輪,main = 44e44b7):
  - #108 `tests.quick`(可選):regression 依序跑 preflight → quick → full,quick 紅就停,不跑 full。開題者實測 regression
    在最後一張票合入後約 20 秒開始,所以 quick 只在 regression 開頭跑、不在每次合入跑。A 自己不宣告 quick(full 只 280 秒)。
  - #109 quick 或 full 紅 1–5 個時,同一個 worktree 把那幾個重跑一次;重跑過的記為 flaky,不算紅,列在 result.json、
    group 事件與落地 / 發版失敗 / 修不好的頁上。6 個以上不重跑。
- 給 T 的說明重寫成一份(scratchpad 的 T-update-2026-11-21.md),之前那版沒交出去。

## 2026-11-23 GitHub issue #1–#7(T 開的)

- 使用者要主線看 GitHub issue,修好的回覆 commit 並關閉。T 從它的 A-todo 開了 #1–#7。使用者:「1245 這些聽起來都好解決先處理掉,
  6 跟7 蠻重要的 想一下該怎麼改」;主線提設計(#7 開題者不拿名額、#6 群組排成鏈),使用者回「Ok」。
- g4(#110–#115,一輪)修 #1(發版 rc 1 = 產品失敗 → 自動開修復票並重跑一次;rc 86 = 環境;A 的 release.sh 推 tag 失敗回 86)、
  #2(偶發測試自動開修復票)、#4(blocked 一定發頁;列出的失敗測試由 devloop 跑,過了就重做且不算輪)、#5(`--from main --decision` 生效)。
- g5(#116–#120,fix 一輪,main = b32e898)修 #7(開題者與整理者不拿機器名額;run_tests.py 在名額外不等,機器忙就回 2)
  與 #6(群組由開題者在開票時決定,依建立順序成鏈,後一組的 regression 等前一組落地;拿掉 max_group_size 與 verify alone/together)。
- #1、#2、#4、#5、#6、#7 已留言(含 commit)並關閉。#3(花費用每週額度百分比)使用者未決定,還開著。
- T 要配合:發版腳本產品失敗回 1、環境回 86;拉 A 時丟掉本機的 af32012(`devloop.serial_groups`)。
- 雲端發版照舊推 tag 403(現在回 86,不開票),g4、g5 頁已 ack。`actl run --forever` 在背景跑著。

## 2026-11-24 GitHub issue #8–#13、主線可改相依圖(D-096)

- T 開了 #8–#13。使用者問「主線看過票後也應該能改 dag?」,主線同意並提條件,使用者「OK 照這樣開票」,寫成 D-096(5564e9b)。
- g6(#121、#123、#124、#126,main = 4d3f475):
  - #8:regression 的時限從拿到名額或整台機器起算;等機器另外用 `regression_timeout_seconds` 當上限(沒有新增設定)。
  - #10:對票或組的任何處理(CLI、看板、revise、ready、rerun、release、cancel)都會關掉它回答到的頁;票或組自己往前走時，舊頁記成 superseded。
    `created` 頁不算進看板的「要你判」和等你的數字。
  - #11:開題者用 loop harness 實測，只停 controller 時 regression 會被新的 controller 接手;連子程序一起停才重現 T 的「unmeasured - None」。
    推論:T 停 controller 時把它起的程序也停了，原因不在 A。改成頁上寫出 regression 發生了什麼(訊號、回傳碼、程序不在了)。
- g7(#122、#125、#127,main = 2266d4e):
  - #13:組的順序由相依圖決定，組號只是名稱(`g62a` 不會再當掉)。
  - #12、#9:新增 `actl dag dep N --add|--drop M --reason …`、`actl dag move N --to gK|new --reason …`(只給主線用，看板沒有);
    `actl new --revise N` 交件可帶 `dag` 改相依與組。CLAUDE.md「怎麼做事」已加這兩行。
- g8(#128,main = b7bb3b7):g7 的 regression 出現一個偶發(test_a7),#2 的機制自動開了 #128。開題者實測 10 次錯 5 次，是測試的競態，不是產品的;
  改成在 stage 的指令裡複製 live record,10 次全綠。
- #8–#13 已留言(含 commit)並關閉。#3(花費用每週額度百分比)還開著，等使用者決定。
- 雲端發版照舊推 tag 403(rc 86),g6、g7、g8 的頁已 ack。目前沒有 `actl run` 在跑，也沒有未完成的票。
- `board/config.json` 的 tests 列了已在 c5024c7(D-085)刪掉的 `test_testiface` 與 `test_actl`。使用者「先修掉他」,#129(g9,main = e7dcd4b)拿掉它們，
  `bin/actl` 那一列改列現在真的會跑 actl 的測試模組，並在 test_adapter_unittest 加了一個檢查：設定列的測試模組不存在就紅。g9 發版頁已 ack。
- 給 T 的說明(scratchpad 的 T-update-2026-11-21.md)已補上 #8–#13、`actl dag` 與 #129,已交給使用者。

## 2026-11-24(續)issue #14–#16、D-097/098/099

- T 開了 #14(額度換指令時 worktree 不見)、#15(重啟後同一張票起了第二個 issuer)、#16(卡住的票放回 ready 後自成一組，依賴的票散成 7 組，順序被打亂)。
- 使用者對 #16 裁示 D-097:卡住的票只有在沒有票直接依賴它、且組裡其他票都已合入時才離組(變成不屬於任何組，等主線與使用者決定);其他情況組等它。
  接著定了大原則 D-098(新的實作從最新驗證過的點往後寫),並同意 D-099(`actl dag after` 改組的順序，票已合入的組也可以)。
- g10(#130–#133,main = e8434a0):每張票一個 issuer 鎖;票不歸自己的 issuer 什麼都不寫、退出;worktree 不見就從分支重建;起不來時寫「working directory does not exist」。
  開題者實測：只有 controller 把活著的 issuer 判成死的時才會出現雙 issuer(測試裡改寫 stamp 的 boot 造成);T 的 Mac 上為什麼誤判沒查到，鎖讓它不再重要。
- g11(#134–#141,main = 52386d5):D-097、D-098(每輪開工前票分支只帶自己的 commit 重接到組分支頂端，衝突就結束這輪、不算輪數)、D-099(dag.json 的 `group_after`)。
  CLAUDE.md「怎麼做事」已加 `actl dag after`。
- #14、#15、#16 已留言並關閉;#3 還開著。g10、g11 發版頁(推 tag 403)已 ack。
- T 要做的：拉 A、重啟;用 `actl dag after` 把 g63/g70/g78 排到 #320 那組後面(還沒開始 regression 才行);之後卡住的票不再自動另開組。


## 2026-11-26〜28 審查報告覆核、兩階段計畫(D-100、D-101、D-102)

- 外部審查報告逐項對程式碼覆核;T 主線給了實戰回饋;使用者定兩階段(D-100)、記憶長短依讀者模型(D-101)、第一階段六組 07:30(台北)開工、外層只留言、多帳號不做、不另開 issue(D-102)。
- 已用 send_later 排 2026-11-28 07:30(台北)回到這個 session 開始開票。新 session 接手時：照下面計畫第一階段的順序開票(先第 1、2 組)。
- 計畫全文如下(第三版):

<details><summary>改善計畫第三版</summary>

### agent-control 改善計畫(兩階段，第三版)

日期 2026-11-26,依據 main `3af6f51`。

**來源**
- 一份外部深度審查報告(2026-11-25),主線逐項對程式碼覆核過(附錄)。
- T 主線的實戰回饋(實際在用 agent-control 的 agent,2026-11-26)。

**使用者裁示**
- D-100:分兩階段。第一階段修 bug、優化效果;第二階段支援外層。
- D-101:記憶的長短由 LLM 依讀它的模型調整。

**這一版改了什麼**
- 依 T 的回饋，把機器資源保護從第二階段搬到第一階段，而且放在最前面。
- 新增登入過期、開題者的禁區規則、改票與正在跑的那一輪、worker 不自己改票、修正票的分組、launchd 標準做法、提醒漏看的頁。

**標記**
- **實測**:量過或跑過。
- **讀程式**:看程式碼推出來的。
- **T 實測**:T 那邊實際遇到的。

每張票照規矩寫 `vision`(改善哪個指標)與 `removes`(拿掉什麼)。

---

#### 第一階段：修 bug、優化效果

##### 第 1 組：機器不被壓垮(T 說這是最大的痛點)

**1.1 獨佔範圍包含發版與 agent 的瀏覽器測試**
- **問題**
  - T 實測:swap 用到 22/23 GB,Chrome 30 秒開不起來，很多紅和 unmeasured 的根源是記憶體耗盡。發版和另一組的完整測試同時跑時，每段都慢 40–55%。
  - 讀程式:`regression_exclusive` 只管 regression 之間。發版(`devloop/core/release.py`)不拿名額，worker 和 verifier 自己跑測試時拿的是一般名額。
- **做法**
  - 發版拿整台機器，跟獨佔的 regression 一樣。
  - 完整測試(regression 或發版)拿著機器時，agent 透過 `run_tests.py` 跑的測試要等，或直接回「機器忙」(開題者現在已經是這樣);agent 寫程式不受影響。
  - 開題者要先查清楚 T 的瀏覽器測試是不是都經過 `run_tests.py`,有沒有其他路徑會開瀏覽器。
- **指標**:一次就過的比例、每張票需要我介入幾次。

**1.2 記憶體壓力高時暫停派新的 agent**
- **現況(讀程式)**:`devloop/core/host.py` 已經在取樣可用記憶體，但沒有任何地方拿它做決定。
- **做法**
  - 可用記憶體低於門檻(`devloop.min_free_memory`,或以 swap 使用量判斷;預設值由開題者依 T 的取樣紀錄定)時，controller 不派新的 agent,也不開新的 regression。已經在跑的照跑。
  - 等待的原因寫在 idle 頁和看板的進行中。
  - macOS 怎麼讀記憶體壓力，開題者要實際查證(vm_stat / memory_pressure),不能猜。
- **指標**:同上。

**1.3 regression 被停時，連它起的測試一起停**
- **問題**
  - 讀程式:`devloop/regression.py` 的 docstring 自己寫「The test command it had started is not stopped」。`osx.run()` 只在逾時才殺進程樹，`scripts/testiface.py` 又開一層新 session。
  - T 實測:機器上一直有孤兒瀏覽器。20 小時前的無頭 Firefox 有 3 組，還有 15–20 天前的 geckodriver;每次清理都要使用者另外授權。
- **做法**
  - `regression.py` 收到 SIGTERM、SIGINT、SIGHUP 時，停掉 `testiface.py` 的程序群組。
  - `testiface.py` 收到訊號時，停掉 `ac-test` 的程序群組。
  - `osx.run()` 遇到逾時以外的例外，也停掉子程序樹。
  - 驗收：停掉 regression 後 5 秒內，兩層都不在。
- **注意**:這會碰到 `hard_block` 的 `os.kill`、`killpg`,合併前會停下來等使用者核准。
- **指標**:每張票需要我介入幾次。

**1.4 先記「已落地、發版中」,再發版，而且發版不卡住 controller**
- **問題**
  - T 實測:一次發版 70 分鐘以上，這段期間 controller 完全不派票。
  - 讀程式:`land()` 先把 main fast-forward,再同步跑發版、重發、開修復票，最後才寫 `landed`。推論:controller 中途掛掉，重啟後會再發一次版。
- **做法**
  - fast-forward 後立刻寫 `landed`、`release: "pending"` 與發版程序的 stamp。
  - 發版改成獨立的背景 job(跟 regression、fixer 一樣),controller 照常派票，下一輪 tick 再收它的結果。
  - 重啟時看到 `pending` 而發版已經不在，就改成 `failed` 並發一頁，不自動重發(D-080)。
  - `actl tickets release gN` 在發版還活著時拒絕。
  - 發版拿整台機器(1.1),所以「controller 照常派票」實際是 agent 照常寫程式，測試等發版跑完。
- **指標**:每張落地票的時間;不會重複部署 prod。

##### 第 2 組：額度與登入

**2.1 同機共用的額度冷卻**
- **問題**
  - T 實測:office 的 Opus 額度 12/1 前是 0,覆核每次都先試 agy、失敗再換 Claude;其中三次換的時候工作目錄不見了(#14,已修)。
  - 讀程式：每次起 agent 都從指令鏈的第一個試起，同機其他專案也不知道。
- **做法**
  - 撞到額度並解析出重置時間時，寫進 `~/.agent-control/cooldown.json`(獨立鎖檔，可用環境變數改位置)。
  - 起 agent 前跳過還在冷卻的指令;全部都在冷卻時，等最早解凍的那個。
  - 額度判斷改看 CLI 自己的錯誤格式，不看 agent 的輸出;T102(單純的 429 不算額度用完)照守。
  - 冷卻表以帳號(指令)為單位，第二階段的額度台直接讀它。

**2.2 登入過期和額度用完分開處理**
- **問題**:T 實測，agy b 兩天內過期兩次。現在被當成額度用完、換下一個指令，所以沒人知道，只是默默改用比較貴的 Claude。
- **做法**
  - 認得各 CLI 的「沒有登入、憑證過期」訊息，開題者要收集實際的錯誤文字。
  - 冷卻表記成 `needs_login`:不是等重置時間，而是等人處理。
  - 發一張 env 頁寫「<指令> 要重新登入」,並且推播。
  - 這段期間跳過那個指令。
  - 使用者登入後，用一個指令(例如 `actl tickets login-ok <指令>`)或下一次試跑成功就解除。
- **指標**:每張落地票的 token 與花費(不再默默用貴的)、每張票需要我介入幾次。

##### 第 3 組：省 token、少白跑一輪

**3.1 程式碼索引只列測試檔的路徑**
- **問題**
  - 實測:A 的 `CODE-MAP.md` 209,241 bytes,72.2% 是測試。T 的測試檔更大(`demo/test_browsers.py` 就有 25,265 行),效益更明顯。
  - 讀程式:`devloop/core/codemap.py` 的 docstring 說測試只列路徑，但 `build()` 沒做。
- **做法**
  - 測試根目錄與 `test_*.py` 只列一行路徑。
  - 補 `tests_devloop/test_codemap.py`。
  - 開題者先從 agent log 確認它們確實整份讀了。

**3.2 開題者事先知道禁區規則**
- **問題**
  - T 實測:#369、#375 都是開題者在測試計畫寫了 `os.kill`,做完才撞到禁區，卡住要使用者判、再改票，白跑一輪。
  - 讀程式：開題者的 prompt 完全沒有 `hard_block`。
- **做法**
  - 把專案的 `hard_block`(路徑與字樣)放進開題者的 prompt,並說明碰到它的票會停在合併前等使用者。
  - 計畫一定要碰時，在票上寫明，讓使用者開票時就知道。
  - 開題者交件時就檢查：票的測試計畫和大綱裡出現禁區字樣，退回重寫一次(跟其他必填欄位的檢查一樣)。

**3.3 改票後，下一輪一定讀新的票**
- **問題**:T 實測，#320 改完票後，第 2 輪 worker 拿到的是改票前的說明，又回報一模一樣的衝突。
- **做法**
  - 開題者先重現：主線在一輪進行中用 `actl new --revise` 改票，看下一輪的 prompt 是哪一版。
  - 修到下一輪一定讀新版本。
  - 正在跑的那一輪，如果改的是它在做的內容，就停掉並算成不計輪數的一輪(跟改票讓測試作廢那種一樣)。

**3.4 worker 不自己跑改票程式**
- **問題**:T 實測，worker 跑在 agy 的帳號環境裡，HOME 被換掉;它呼叫改票程式時，claude 讀不到登入、agy.sh 找錯路徑，失敗好幾次。
- **讀程式**:`devloop/prompts/worker.md` 叫 worker 自己跑 `{revise_cmd}`。
- **做法**
  - 照 #4(blocked 交件)的做法:worker 在交件時寫「要改票」和理由，由 issuer 在 agent 環境外跑開題者。
  - 結果是 REVISED 就用新的票開下一輪，UNCHANGED 就照原票開下一輪並附上說明，ESCALATED 就照現在發頁。
  - verifier 用同一條路。
- **拿掉**:agent 在自己的環境裡起另一個 agent。

**3.5 自動開的修正票放進下一個還沒開始驗的組**
- **問題**:T 實測，g90、g91、g92 都是 flaky 修正，每組只有一兩張票，卻各要跑一次完整測試(T 一次約 75 分鐘)。
- **做法**
  - controller 自動開票(flaky、發版紅)時，在給開題者的請求裡寫明：優先放進鏈上還沒開始驗的組，沒有才開新組。
  - 開題者的分組規則(02-rules.md)也加這一條。
- **指標**:每張落地票的時間。

**3.6 開題者 prompt 只放還沒落地的票的 DAG**
- **問題**:實測，A 的開題 prompt 25KB,裡面放了整份 `dag.json`,包括已落地的票;T 有 400 張票。
- **做法**:注入 prompt 的副本只放沒落地、沒取消的票，以及它們直接依賴的票。`check_new()` 照舊用完整的 DAG。

**3.7 記憶的長短依讀它的模型調整(D-101)**
- **做法**:整理者的 prompt 列出這份記憶的讀者(role 記憶是該角色指令鏈上的模型，model 記憶是那一個模型),由整理者依讀者決定長短與寫法。不設字數上限。

##### 第 4 組：驗收老實與可靠性

**4.1 驗收案例的結果要老實**
- **問題**
  - 讀程式:skip(rc 0)算綠，`red_check()` 把 skip 當紅，expectedFailure 記成 `pass`,沒有檢查 worker 是否改到 `T<N>Acceptance`。
  - T:沒遇到被利用，但同意要補。
- **第一層做法**
  - `run_cases()` 要求每個案例正好 `pass`,`red_check()` 要求正好 `fail`。
  - expectedFailure 記成 `xfail`。
- **第二層做法**
  - worker 第 2 輪起改到 `T<N>Acceptance` 定義就退回。
  - 用 AST 比對 class 和函式，並檢查同名定義的個數。
  - 走過 `--revise` 的那一輪不算違規。
  - verifier prompt 加一條：專屬這張票的 helper 放在 class 裡。

**4.2 controller 鎖改用 flock**
- **問題(讀程式)**:`PidLock` 先建空檔再寫 JSON,兩個 `actl run` 同時起動時可能都拿到鎖。
- **做法**:鎖檔不刪，改用 `fcntl.flock`,放開時清空 stamp;`controller_alive()` 與既有測試照過。

**4.3 開 fixer 一次寫入**
- **做法**:`start_fixer()` 在 spawn 之後一次寫入，並給 `auto_fixer.py` 傳 `--round`。

##### 第 5 組：跑法與提醒

**5.1 controller 用 launchd(macOS)跑，成為標準做法**
- **問題**:T 實測，Claude Code 在記憶體不足時把 controller 收掉過一次。改用 launchd 跑，並設 `AbandonProcessGroup` 和「只在當掉時重開」之後就穩了。
- **做法**
  - A 附一份 plist 範本(以 T 正在用的為準)和說明，放在 `devloop/README.md`。
  - 看板也一樣。
  - CLAUDE.md 寫明重啟方式：只停 controller 本身，不停整個程序群組(#11 的教訓)。
  - Linux 附一份 systemd user service 範本。

**5.2 要你判的頁一定推播，而且會提醒**
- **問題**:T 實測，最常犯的錯是漏看頁，有過一次 6 小時沒處理。
- **現況(讀程式)**:`devloop.notify` 已經有了(decision、env、idle 頁會跑使用者給的指令),但沒設就什麼都不做。
- **做法**
  - `actl doctor` 與 controller 起動時，沒設 `devloop.notify` 就警告一次。
  - README 的 macOS 與手機範例照舊。
  - 新增提醒：decision 或 env 頁超過 `devloop.notify_remind_hours`(預設由開題者提議，例如 2 小時)還沒處理，就再推一次，每頁最多推幾次。
- **不做**:自動執行頁上的選項。
- **指標**:等我處理的事積了多少。

##### 第 6 組：先量再做，還有減法
- **6.1** 量 `Pool.snapshot()` 在 T 大小的票庫上的成本，慢才依本機 HEAD sha 快取。
- **6.2** 清掉 `scripts/status.py` 的死碼(只有 `testiface.py`、`adapter-unittest.py` 用到少數函式),連同舊設定鍵。

##### 第一階段順序
1. **第 1 組**(機器資源)與**第 2 組**(額度、登入)先開。這兩組是 T 現在每天在付的成本。1.3 會停在合併前等使用者。
2. 接著**第 3 組**與**第 5 組**。
3. 再來**第 4 組**,最後**第 6 組**。

---

#### 第二階段：支援外層

目標：每個專案各自一套 agent-control,最外層一個薄的 Hub 看全部:總覽、統一的「要你判」、全機額度。
核心 `devloop/` 維持只用標準庫;Hub 放在獨立的 `hub/`,自己管第三方套件(FastAPI + 本地 htmx + 原生 CSS)。

- **7.1 看板拆出資料層與 JSON API**
  - `devloop/core/board_data.py`。
  - 唯讀的 `/api/summary`、`/decide`、`/live`、`/dag`、`/tokens`;確定性的 `POST /api/act`。
  - 路由比對尾段，能放在 `/p/<專案>/` 底下;沒有改 DAG 的端點(D-096、D-099)。
  - 順便合併重複的規則。
- **7.2 專案登記與認證**
  - `~/.agent-control/registry.json`(含 stamp)。
  - `X-Board-Key`(專案金鑰或全機的 `hub.key`)。
  - `Host`、`Origin` 放行規則。
  - cookie 加 `Path`。
- **7.3 輪詢不拖慢 controller**:用 6.1 的快取;遠端 fetch 節流只給唯讀的看板。
- **7.4 全機共用機器名額**:跨專案的 `slots/`,每個專案都遵守 1.1 的獨佔範圍;slot 等待有上限。
- **7.5 用量事件**
  - 依日期分檔的 `usage-events-YYYY-MM-DD.jsonl`(單行 append 不用鎖，刪舊檔就是剪枝)。
  - 用來算 5 小時 / 24 小時 / 7 天的消耗。
  - 同時解 GitHub issue #3(花費用每週額度百分比)。
- **7.6 留言給主線**
  - Hub 或看板把文字放進一個佇列，主線 session 開場時讀(像讀頁一樣)。
  - 不自動執行，看板仍不改 DAG。
- **7.7 Hub 本身**
  - 四個畫面：專案總覽、全部專案的要你判、全機額度與冷卻(含 2.2 的 `needs_login`)、機器名額。
  - `/p/<專案>/` 代理。
  - 只綁 127.0.0.1(遠端用 Tailscale 之類);要對外開放就要有自己的登入。
  - 終端對話交給現成工具。
- **不做(這一版)**:多 CLI 轉接器與多帳號 `accounts.json`。T 用 `agy.sh` 管帳號還應付得來，真正的痛點是登入過期(2.2)。等要從 Hub 切換帳號時再做。

##### 第二階段順序
1. 7.1、7.2、7.3。
2. 7.4、7.5、7.6。
3. 7.7。

---

#### 還要使用者確認的
1. **7.6 只做留言、不自動執行**:主線和 T 主線都這樣建議。你同意的話記成裁示，並註明 D-096、D-099 不變。
2. **多帳號這一版不做**:同上。
3. **T 回饋的 7 點要不要開成 GitHub issue?** 這份計畫已經把它們都收進來，開票時每張票會寫明來源。建議不另外開，免得同一件事有兩份紀錄。

---

#### 附：外部審查報告逐項判定

| 報告編號 | 判定 | 放在哪 |
| --- | --- | --- |
| P0-1 CODE-MAP 72% 是測試 | 成立(實測) | 3.1 |
| P0-2、P0-3 驗收案例可被繞過 | 成立(讀程式) | 4.1 |
| P0-4 先發版才記 landed | 成立;T 實測發版卡住 controller 70 分鐘以上 | 1.4 |
| P0-5 regression 被停時不停測試 | 成立;T 實測有孤兒瀏覽器 | 1.3 |
| P0-6 controller 鎖的競態 | 成立，機率低 | 4.2 |
| P0-7 stdin 64KB 死鎖 | 不成立;改成 token 浪費 | 3.6 |
| P1-1、P1-3 沒有共用冷卻、額度靠文字比對 | 成立 / 部分成立 | 2.1 |
| P1-2 參數、記憶綁 claude | 新功能，這一版不做 | — |
| P1-4 slot 不能跨專案 | 新需求 | 1.1(本機)、7.4(跨專案) |
| P1-5 看板繞過主線 | 跟 D-096 衝突 | 7.6(只留言) |
| P1-6 開 fixer 分兩次寫 | 成立，窗口極小 | 4.3 |
| P1-7 被踢出組的票收不回來 | 已被 D-097 取代 | — |
| P2-1、P2-3 `board.py` 太大、規則重複 | 第二階段需要 | 7.1 |
| P2-2 snapshot 全讀 | 未量 | 6.1、7.3 |
| P2-4 creator 記憶被污染 | 不成立 | 改成 3.7(D-101) |
| P2-5 `status.py` 死碼 | 大致成立 | 6.2 |

</details>

## 2026-11-28 第一階段 1、2、3、5 組落地;#147 卡在 hard_block

- 已合入 main(622733720a55):g12(#142–#146)、g14(#148–#151)、g15(#152–#156)、g16(#157、#158)、g17(#159–#161)。
  發版五組都是雲端 tag push 403(rc 86),頁已 ack;要發版請在使用者本機 `actl tickets release gN`。
- #147(regression 停下時連測試一起停)一定要加 `os.kill`/`killpg`,命中 A 的 hard_block;
  stuck 頁只有 revise/cancel/retry,沒有「核准」的路。已向使用者說明三個選項(先開票加「綁 sha 的核准」再核准 #147 /
  主線這次手動合 / 取消),**等使用者決定**。頁 20261128T005836Z-decision-147 未 ack。
- 第 4 組(誠實驗收、flock、start_fixer 寫一次)與第 6 組(快照成本、status.py 死碼)還沒開票。

## 2026-11-28 第一階段六組全部落地(main 8f2cd2c)
- 落地:g12、g14–g17(第 1、2、3、5 組)、g18(#162,issue #17:dispatch 照群組鏈順序給名額)、g19(#163–#165,hard_block 核准)、
  g20(#166–#168,第 4 組)、g21(#169、#170,第 6 組)、g22(#171,regression 自動開的修正票)、g24(#147)。
- #147 依 D-103 走新的核准:使用者原話「Ok 允許停自己相關的」,`actl tickets approve 147` 綁指紋 1a4db375…;舊頁(核准功能之前)沒有命中清單,
  照 README 先 `ready` 一次讓它重停出新頁再核准。核准後沒有群組要 `actl dag move 147 --to new`。
- 發版:上面 11 組在雲端都是 tag push 403(rc 86),頁已 ack。依 D-103 第 2 點,由使用者在本機補發:
  `actl tickets release gN`,N = 12 14 15 16 17 18 19 20 21 22 24(本機 A 要先更新到 main 8f2cd2c)。
- issue #17 可以關(修在 g18)。第二階段(7.1–7.7)還沒開票，等使用者說開始。

## 2026-11-28 D-104:發版改寫在落地 commit 上(g25,#172、#173,main 8d91fd0)
- 落地 commit 的訊息帶 `Release: <YYYYMMDD>-<gN>` 與 `Tickets: …` trailer;`scripts/release.sh` 只讀 trailer、不打 tag。查發版:`git log --grep '^Release:'`。
- g25 自己的發版頁 rc 86「carries no Release: trailer」是一次性的：落地它的 controller 還是舊程式(#172 之前起的),
  發版腳本卻已是新的。頁已 ack;下一組起就會有 trailer。之前雲端建的 22 個 tag 不補推(D-104 3)。

## 2026-11-28 第二階段先不開(使用者選 B)
- 使用者選「先讓 T 用一兩天第一階段，再開始第二階段」(原話:「B」)。給 T 的更新已交給使用者轉交(第一階段內容、D-103 核准、issue #17、落地 commit 的 Release trailer)。
- 下一步:等 T 回報(GitHub issue)。使用者說開始，才開第二階段 7.1–7.7 的票(D-102 的限制照舊)。

## 2026-11-28 D-105:issue #18 #19 #21 #22 開票(g26–g28)
- 開了 #174–#192 三組:g26 額度辨識/人工 parking/handoff/輪替;g27 委派讀檔、子代理 token、發版暫停;g28 帳號資料夾與 claude/codex/agy 轉接器(多帳號、優先度)。
- g26 已落地並發版(main 64d8c8b)。g27、g28 由 controller(`actl run --forever`,detached)繼續跑。
- 全部落地後：關 issue #18 #19 #21 #22(#22 第 2 點已由 #142 修),再給 T 寫更新(帳號、轉接器、porting、handoff、發版暫停)。

## 2026-11-29 g27 卡死(實測)與處理
- g26 落地後 main 與 int/g27 衝突;g27 還是 open,open 狀態不跑 fixer。#181 依賴已落地的 #180,要分支含 main 才能起 → 永遠起不了;
  #191 依賴 #181(ready)被算成「還能起」,g27 一直 open。--forever 不發 idle 頁，兩小時沒有任何進度也沒有頁。
- 處理(D-096 重排):`actl dag move 181 --to new`(→ g29)、`actl dag move 191 --to g29`。之後 g27 進 fixing(fixer 合 main),#181 在 g29 從新 main 起跑。
- 已開修正需求(scratchpad a-request41.md):can_still_start 要遞移、open 組與 main 衝突時要有頁、idle 行寫出原因。
- g27 落地並發版(#182 #183 #190 #192,main 4b01a00)。g29 現在是 #181 #191 與修卡死的 #193–#195;之後 g28。
- 2026-11-29 controller 曾因 `git fetch origin`(票庫)一次性失敗停下(decision 頁),重試成功、已 ack 並重啟。
- g29 落地並發版(#181 #191 #193–#195,main 2c0cc63):卡死修正已在 main。剩 g28(帳號與轉接器 #184–#189)。

## 2026-11-29 D-106 直接改 CLAUDE.md
- 使用者說「直接改就好」:主線直接改了 `CLAUDE.md`(e539fc4)。之前開的 #196 已經做完、合進 int/g28 才取消，所以它那條 commit(cab8e18)還在 int/g28。
- g28 落地後 `CLAUDE.md` 果然有兩條 D-106,已刪掉 #196 那條(已完成)。

## 2026-11-29 g28 落地:D-105 的票全部進 main(f0835f5)
- g28:#184 帳號資料夾(`actl accounts add/list`)、#185–#187 claude/codex/agy 轉接器、#188 額度/登入紀錄跟著帳號、#189 `{"accounts": [...]}` 依優先度。
- 主線查 A/T 的角色卡(實測):`devloop/prompts/` 與主線契約 A、T 共用;`memory/` 各一份(D-088)。T 的 memory 是 11-16 T 主線手動 commit 的(6628afc),
  沒跑過 `actl tickets init`,所以缺 `memory/role/consolidator.md`、`memory/model/fable.md`;要 T 跑一次 init(只補不蓋)。
- 問了使用者:A 之後的角色記憶要不要回流給 T(現在 D-088 是 init 複製一次後不同步)。等回覆。
- issue #18 #19 #21 #22 已附說明關閉。給 T 的更新(帳號/轉接器搬遷、handoff、發版暫停、卡死修正、T 要跑 `actl tickets init` 補 consolidator 記憶、D-106)已交使用者轉交。
- D-105 的票全部落地，現在沒有在跑的票;controller 仍以 `--forever` 看著。

## 2026-11-29 T 的新 issue #24–#30 與「多 project 共用 A」
- 使用者:「Ｔ回報了新東西 另外請確保多project 共用a 不會有問題」。
- 需求 a-request43–48(scratchpad)→ issue #25+#26、#24、#28(會碰 killpg,hard_block 會停)、#29、#27、#30;開題者在跑。
- 多 project 審查(子 agent,主線抽驗了 AC_ROOT 優先序、pool 用 basename、cooldown 用 $HOME 三處，屬實)→ a-request49:
  A 被 pull 時 controller 混跑新舊碼、`-C` 輸給繼承的 AC_ROOT、slots/regression 閘/輪替計數是各專案各一份(三個 controller 會超量)、
  同 basename 的兩個專案共用一個 pool、pool 在 A 的 checkout 裡(`git clean` 會刪)、cooldown 用 $HOME。
- 新 container:controller 重啟(pid 468,a-run36.log)。
- g30(#197–#200,issue #25 #26)、g31(#201–#204,#24)、g32(#205–#207,#28)落地並發版。g32 沒被 hard_block 擋：實測它的 diff 沒有新增命中樣式的行(沿用既有送訊號函式)。
- 需求 43–48 已開成 #197–#220(g33–g35 在排)。container 又重啟一次:controller 重起(pid 823,a-run37.log),需求 49(多 project 共用)重送。
  重啟時 controller 為 g32 起的 flaky 案例開題者(live 紀錄 opener-10979)被中斷，要看 controller 會不會重開。

## 2026-11-29 g33 regression unmeasured(主線)
- 實測：g33 的 full regression 跑到 3600s 被砍(unmeasured)。61 個 shard 有 60 個在 06:33 前跑完;shard-15(test_pages)在 06:28 停在 `T123Acceptance.test_item11_ack_inbox_wait_and_refusals_after_a_close`,之後沒有輸出。
- 實測：同一份 int/g33 在主線 worktree 跑 full 744s 跑完(只有 test_release_pause T190 一個紅);那個測試單獨重跑 15 次全綠，過去 25 次 regression 也都綠。
- 推論：偶發卡死，不是 g33 的票造成的;可能跟測試把全域 `time.sleep` 換成忙迴圈有關(未證實)。
- 已做:`actl tickets rerun g33`;開需求 50(scratchpad `a-request50.md`):shard 逾時先 faulthandler 印 stack、shard 自己的 stall 上限、修那個測試的 sleep patch。

## 2026-11-29 晚：devloop 停用，主線直接做完 #24–#45(D-107)
- devloop 已停(controller 沒在跑)。使用者要剩下的票和 issue 用一般 Claude Code 方式直接修，最後跑一次全套驗證(D-107 第 7 點)。
- main = 55d545f(已推)。合進來的:g34–g36、#226 #227 #232、issue #31–#37 #39–#45、拿掉文件測試(D-111)。
- 實測：全套 2471 個測試，1 個紅(test_issuer T138 test_3,單獨重跑 3/3 綠，高負載下的偶發)。
- GitHub:#24–#37、#39–#45 已留言並關閉。開著的:#3(使用者說先不要)、#38(進行中頁與 DAG 那句「額度用完,到 …」還沒加倒數)。
- 新裁示 D-107–D-113:記憶不設上限(D-108)、記憶不跨專案(D-109)、worker 可改壞掉的測試／fixer 不能改測試(D-110)、
  文件不寫測試(D-111)、role 記憶放「這個角色在這個專案」(D-112)、`--model` 必填(D-113)。
- 下一批(還沒做，直接改):角色卡第二版(scratchpad `role-cards-draft.md`,開題者沿用 creator,合成一份);
  worker／fixer 規則照 D-110;記憶改放專案本地 repo、A 的 memory/ 當範本並整理;consolidator 層定義照 D-112;
  `--model` 必填;#38 剩下的倒數。做完再跑一次全套。
- 偶發測試(高負載):test_issuer T20 test_3、T138 test_3;test_release_pause T190 d;test_group_members T118 dispatch;
  test_controller_restart T227 stamp。都是單獨跑會綠。
- 測試會從這個 checkout 起 controller(#227 會因 HEAD 移動重啟),跑全套時不要 commit。

## 2026-11-30 角色卡、本地記憶、--model 必填(主線直接改)
- main = e98e33a(已推)。devloop 仍停著。
- 落地：角色卡第二版(每個角色 prompt 開頭;開題者合成一份 `prompts/creator.md`,`reviser.md` 另存、自動帶 creator 的卡);
  worker 可改壞掉的測試要申報、fixer 動到任何測試就退回(D-110);consolidator 層定義照 D-112;
  記憶改為專案本地 repo `.devloop/memory/`,A 的 `memory/` 只當範本並整理成通用(D-109);
  `--model` 必填(D-113);#38 剩下的倒數。
- 推論後決定:`devloop.memory` 指到 checkout 內的舊設定不拒絕，改成警告並改用本地 repo(不然 T 一更新就起不來)。
- 實測：全套 2473 個，剩下的紅都是偶發，並且已確認舊 main 55d545f 也會失敗(T20 與 T11 在 55d545f 跑 15 次失敗 3 次)。
  記在 issue #47。一度以為是本地記憶 repo 的建立競態，關掉 ensure 後照樣失敗，排除。
- GitHub:#38 已關;新開 #47(偶發測試);還開著 #3(使用者說先不要)。
- 給 T 的更新說明：scratchpad `T-update-2026-11-30.md`(必做：補 `--model`;建議：拿掉 `"memory": "memory"`)。
- 以下沒做：要不要恢復 devloop,等使用者說。

## 2026-11-30 專案階段、README、導入指南(D-114)
- main 已推。全套驗證 2489 個全綠(這次沒有偶發失敗)。
- 落地:
  - `devloop.phase`:explore / iterate / stable,實際生效的值存在票庫的 `phase.json`。用 `actl phase` 看、`actl phase set X --reason R` 切換，切換會發一頁 `phase`;指令最後印的那行要記進 DECISIONS。
  - 各階段的開關集中在 `devloop/core/phase.py` 的 `rules()`。explore 只跑開題者與 worker,不跑 regression,發版也停著(可手動 `actl tickets release gN`)。
  - stable 目前只多了「每張票都覆核」,其餘五項開成 TODO issue #48。
- 文件:README 改寫成講這個專案的價值;新增 `docs/QUICKSTART-AGENT.md`(給 agent 照著導入專案)、`docs/ONBOARDING.md`(給負責人看)、`templates/onboarding-prompt.md`(可直接貼給專案主線的 prompt)。
- CLAUDE.md 補上 `phase` 這種頁和 `actl phase` 指令。
- GitHub 改用 `gh api`(REST),內建的 GitHub MCP 已停用。開著的 issue:#3、#47(偶發測試)、#48(stable TODO)。
- devloop 還停著，要不要恢復等使用者說。

## 2026-11-30 晚:issue #46、#49 修好(主線直接改)
- main = 24c5bbe 之後(已推)。全套驗證 2504 個全綠。
- #46:log 裡有 codex 事件、純文字寫著「額度用完」時，現在算額度用完，chain 會換下一個帳號(fbc0584)。
- #49:每個專案只准一個記憶整理程序(用 flock),被取代的那個自己退出;chain 只因 no_credit/needs_login 停住時，整理程序直接結束，不再重跑;同一筆記錄只發一頁(9feef2b)。
  T 那邊已經在跑的舊版整理程序要手動停一次(`memory_keeper.py`、ppid 1)。issuer 沒改，因為 #33 的等待本來就是這樣設計的;使用者要的話再改。
- 驗證時找到的 bug:兩個 issuer 同時從驗證者的淺 clone 抓回案例，會撞上 "did not send all necessary objects"。是 #43 帶進來的，已用鎖讓它們依序抓、失敗重試一次(24c5bbe)。
- 開著的 issue:#3、#47、#48。

## 2026-12-01 外部 review 24 項處理完(D-115)
- main 已推。最後一次全套驗證 2531 個，只紅 1 個:T20 test_3,是 #47 記錄過的偶發。
- 已做：正確性與安全(fixer 不論交件結果都要稽核、explore 的漏洞、發版鎖與一次只跑一個發版、git 不跑 hooks、bwrap 探測、
  Pending/osx/slots 的例外處理、子程序回收、PidLock 只認 flock、agy 純文字誤判、issuer 與票的狀態修正);
  省成本(改票帶記憶、沒人讀的記憶不重整、pool 不空寫並定期 gc、delegate 那行只給 claude、開題者不重複列票、agy prompt 上限);
  清理(看板人工驗收文字、projects root 解析統一、測試對照表涵蓋全部模組、設定範圍檢查、A 範本移除與 D-110 矛盾的規則)。
- CODE-MAP 不再進 git:每個 agent 啟動前在 run 目錄產生 `code-map.md`;設定改名為 `devloop.code_map`(bool,原本是 `index_path`)。
- 測試：驗證者 prompt 加上精簡規則;刪掉 3 個冗餘的 units 檔，其餘 17 個 `*_units.py` 併回同名整合檔(少約 870 行，刪掉 40 個重複測試)。
- 過程：子代理碰上每週額度上限兩次，主線接手收尾。其中 B 批中斷時留下約 730 行未 commit 的改動，主線先審過 diff 才合進來。
  A、B 兩批合在一起時 T179 會壞，原因是 A 刻意改了行為，所以改的是測試。
- 開著的 issue:#3、#47、#48。devloop 仍停著。

## 2026-12-01 review 遺漏項補齊(主線的疏失)
- 使用者指出 review 有 6 項沒做到。其中 5 項是主線拆工作時漏派或只修一半:#21 的看板、dag move 與提醒、發版暫停這三組沒派給任何子代理;核准提早被消耗只修了一半;fetch_back 鎖路徑沒照建議改。
  第 5 項(專案根目錄的優先順序)原本是刻意照 #221 的設計，這次一起改成同一條規則。
- 已修，在 main:
  - 看板：網頁 job 寫 stamp、清快取移進鎖內、加安全標頭、cookie 加 Path。
  - 頁:dag move 關掉舊頁;提醒跳過已經落地或取消的主體。
  - 發版：暫停時保留 release_rerun;發版結束後清掉 release_held。
  - 核准：改在合併時才消耗。
  - 根目錄規則:-C > (有 DEVLOOP_ROLE 時)AC_ROOT > CLAUDE_PROJECT_DIR > AC_ROOT > cwd 的主 repo。
  - fetch_back:鎖放在 --git-common-dir 底下。
  - 測試 harness 會清掉 CLAUDE_PROJECT_DIR(不然新規則會讓測試去動真的專案)。
- 全套驗證 2538 個，只紅 T20(#47 記錄的偶發)。
- 實測：設定裡留著舊的 `devloop.index_path`,`actl check` 一樣通過，不會被擋。
- 教訓：拆分工作時要逐項對照原清單，子代理回報後也要逐項核對，不能只看它說「做完了」。

## 2026-12-01 省 token 與記憶整理
- main 已推。全套驗證 2543 個，只紅 T54(#47 的偶發)。
- 省 token(依外部建議逐項實測後改):
  - code map 改成一檔一行,A 自己的從 89 KB 降到 8.6 KB。
  - 新增 `verifier_simple`(預設 sonnet medium)。
  - `devloop.revise_effort` 預設 medium。
  - A 開了 delegate_reading(creator/reviewer/consolidator,用 haiku)。
  - 開題者在 outline 寫明要動的檔案和符號。
  - controller 看 HEAD 改成先比對檔案指紋，最多每 60 秒才真的跑一次 git。
- 修好 T227 的偶發(#47):controller 改成先裝 SIGTERM 處理程序，再取鎖。
- 記憶由主線用整理者的方式手動整理過一遍(使用者要求):
  - A 的範本 `memory/`:44.5 → 22.7 KB,通用化，拿掉來源專案的票號，刪掉過時的條目。
  - A 的本地 `.devloop/memory`:60 → 45 KB,內容是範本加上「On this project」一節。
  - 主線自評：範本合格;本地記憶只算及格。`project.md` 和 creator 那節專案心得沒有逐條對照現在的程式，下一輪要逐條查證。
- 給 T:沒設定 `verifier_simple` 的話，簡單票的驗證者會從 opus 改成 sonnet。

## 2026-12-01 晚:共用 chain、子代理、測試路徑修正、worker unit test 把關
- main 已推。全套驗證 2573 個全綠。
- D-116:`devloop.agents.default` 是所有角色共用的 chain;各角色的檔位設在 `devloop.roles.<role>`;特別指定的角色寫在 `devloop.agents.<role>`。
- D-117:每個角色都可以開子代理，子代理用低一階的模型(`devloop.model_tiers`)。提示用通用說法寫，所有 CLI 都會收到;只有 claude 會額外加上工具和環境變數。
- #50/#51/#52 是 66368d4 帶進來的退化，已修:
  - 測試根目錄只把符合命名規則的檔案算成測試。
  - 新增 `tests.roots`,doctor 會在既有測試檔不符合規則時發警告。
  - 因為 fixer 交了 decision 而卡住的組，可以把修正票移進去。
- D-118:issuer 合併前也會跑 worker 的 unit test(票新增或修改的測試，不含驗證者的案例);紅了就退回 worker。
- 開著的 issue:#3、#47、#48。另外子代理開了一張建議任務卡:T207 的幾個測試跟 test_issuer 放在同一個 process 跑時會紅(main 本來就這樣)。
- 給 T 的說明在 scratchpad `T-migrate-accounts-2026-12-01.md`(精簡版)。

## 2026-12-01 修 test_issuer 洩漏 SIGTERM 忽略(D-120)
- 原因：見 D-120。只改 `tests_devloop/test_issuer.py` 的 `run_go`(還原 SIGTERM/SIGINT)。上一節提到的建議任務卡就是這件，已解決。
- 使用者說「直接改 你合進去八」,主線沒開票。修正 commit `dab6dcc` 已經由 merge `9f06122` 進了 main(不是主線推的)。
- 實測:`test_issuer test_regression_fixer.T207Acceptance`(235 個)與七個模組全跑(1021 個)都綠。
- 觀察到一次 `FreeRounds.test_only_free_rounds_stop_at_twice_max_rounds` 紅(`stuck/error` 而非 `stuck/rounds`),當時兩組測試同時跑;單獨重跑都綠。推論是負載下的偶發，未證實。

## 2026-12-02 開源準備(KeepDAG,D-121)
- 已做：英文 `README.md`、中文 `README.zh-TW.md`、`LICENSE`(MIT)、D-121;A 的 `board/config.json` 拿掉 `delegate_reading`/`delegate_model`。
- 已做(B5):`unit_paths()` 不再因為檔案帶 case 標記就跳過;worker 與驗證者共用的檔案，只跑 worker 自己的類別(`_split_shared`,目前沒有測試覆蓋這段拆分)。
- 已做(B7):`availability.refresh()` 快取命中且 `cooldown.json` 沒變時，不再拿 cooldown 鎖。
- 全套:2584 過、1 紅(T54 item4,#47 已知負載 flake,單獨重跑三次都過)。main 在 f04e471。
- **沒做成**:repo 改名 `keepdag`、About 說明與 topics。實測：這個雲端 session 的 GitHub proxy 擋 repo 設定寫入(HTTP 403),要使用者在 GitHub 網頁上自己改。改名後本機 `git remote set-url origin https://github.com/sai99claw/keepdag`。
- 還沒做：看板截圖 `docs/assets/board.png`(README 裡的圖先註解掉)。
- devloop 仍停著(D-107);開著的 issue:#3、#47、#48。

## 2026-12-02 issue #54–#56(D-122)
- repo 已由使用者改名 `sai99claw/keepdag`;本機 origin 已改新網址，issue API 要用 `repos/sai99claw/keepdag/...`。
- #54 agy adapter 在 macOS 先解鎖帳號 keychain(空密碼、失敗忽略)。
- #55 放回 ready 的票若組已關，自動開新組(改了 D-097 第 3 點的一部分);組序成環時留無組並在 list 標出。
- #56 診斷錯：發版本來就在新 worktree 跑、先跑 worktree_setup;只加了 setup 輸出進發版 log。該專案要改自己的 worktree_setup(依 lockfile 安裝)。
- 全套:2590 過;紅的 3 個裡，ApproveHardBlock 那個是 #55 改行為後的舊期待(已改);pool_git 兩個是負載 flake(#47),單獨重跑都過。main 在 bfb2716 之後。
- 三個 issue 都已留言並關閉。

## 2026-12-02 issue #57
- 我上一批 B5 的 `_split_shared` 把共用測試檔的每個頂層類別都當測試 id(含 `_Retired…` 命名空間、`_MigrationCase` mixin),unittest 載入丟 TypeError。
- 改成 `ticket_issuer.test_classes`:只取不以 `_` 開頭、且有非 `object` 父類別的類別;同檔的父類別要本身也能當測試才算(mixin 不算),外部匯入的父類別當作 TestCase。
- test_issuer 238 個只有 T11 v2 紅(#47 已知 flake,單獨重跑三次都過)。順手拿掉 test_issuer.py 中段一個多餘的 `if __name__ == "__main__"`。

## 2026-12-03 issue #58(D-123)
- 開題者：票新增 `updates_tests`(path、acceptance、old),只有開題者寫;worker 看得到、可直接改。
- 修正者:`auto_fixer.audit_round` 允許改同組成員票 `updates_tests` 列的測試，或交件 `test_updates` 聲明(票須在組內、驗收條件須存在);
  驗收案例檔、刪測試、加 skip、減少測試數一律退回。允許的改動記組事件，落地頁列出。D-110 因此修改。
- worker 交件後:`core/affected.py` 從非測試檔的 diff 抓函式名與被刪的舊字串,issuer 對引用它們的其他測試檔跑快速層
  (`devloop.affected_tests`,預設 30,0 關),base 上也紅的不算;紅了退回 worker。
- 全套 2617 過，只有 test_pool_git backoff 紅(#47 負載 flake,單獨重跑過)。

## 2026-12-03 issue #59(D-123 第 5 點)
- #58 的 affected run 改成只當提醒、限時(`affected_tests_seconds` 300)、範圍縮小(檔 10、常見字串 >20 檔丟掉、id 200)。
- 全套 2626 過，只有 T190 e 紅(負載 flake,單獨重跑三次都過)。
- T 的 #595 更新 A 後可以 retry。

## 2026-12-03 issue #60、#61(D-124)
- #61:`core/cases.own_paths` 讓 fixer 合併 main 時，main 原樣帶進的測試/案例不算 fixer 改的。T 的 g147 更新 A 後重跑 fixer。
- #60:probe 列的 `score` 排同一條目內成員(agents.chain_order);T 要把 looseness 輸出成 score 才會用到。
- test_pool_git backoff flake 已修(pool `_backoff`)。全套 2634 過，紅的只有這個 backoff 與連帶的 T54 item5。

## 2026-12-03 工程品質：狀態機修補與兩項重構(D-126)
- 新檔:`core/merged.py`(唯一寫 merged 的地方，含 F2 回收)、`tests_devloop/test_state_audit.py`(29 個，F1–F8)、`scripts/testids.py`(id 重疊、pytest `::`)。
- `core/cases.RoundChange`:fix round 改了什麼只算一次(--no-renames、合併只算對每個 parent 都不同的行、`dropped_main`);`never_allowed(rc, path)` 新簽名。
- `core/testrun.classify` + `Issuer.budget`/`gate_run`:case/unit/affected/base 共用;新的免費回合種類 `unfinished`。
- 全套 2684 過;合併後兩個測試用 `Controller.__new__` 沒設 repo,已補。T20 test_3 是已知 flake。
- 之後：F5(pid 重用)、F7(清理 worktree/分支)。請獨立審查者複查這批。
- 複查後的修正已合入(D-126 第 5 點):`pool.frozen_refusal`/`merged.refusal`、`pool.set_group_state`、`group_wait_line`、`Issuer.loadable`。
  合併後 T30 因第 4 項 off-by-one 紅(`seconds <= least`),已改成只擋 None。T20 test_2/test_3 是負載 flake,單獨重跑都過。

## 2026-12-04 看板改版(D-127)
- `devloop/board_render.py` 大改;`board_data.py` 新增 `dag_group_edges`、`dag_columns`;測試 `test_board_dag.DagTopDown`。
- DAG 上到下、新在上;組相依線 `path.gedge`(`data-from`/`data-to`,種類 after/deps/hold)。
- 已知：DAG 狀態色 CSS 重複一份(舊測試檢查字面的 `--chain` 區塊);每頁約多 19KB CSS;手機票表最後一欄卡住原因會讓該列變高。
- 全套 2705 過;紅的兩個是 test_chain 舊的車道順序(舊在上),照 D-127 改成新在上後 test_chain 47 個全過。tests/ 194 過。

## 2026-12-05 issue #63(D-129)與 D-128 改名決定
- `core/cases.RoundChange._summed`:兩邊都改了同一個數字、合併成 基準 + 兩邊增量，不算 fixer 改測試。全套 2711 過。
- T:更新 A 後只重啟 controller,對 g153 重試 fixer(retry 那頁)。
- D-128:舊名 agent-control 與 `AC_*` 全改成 KeepDAG / `KEEPDAG_*`,不留相容;等 CI、文件、init 精靈合入後做，T 要同步改。

## 2026-12-05 文件誠實化、設定說明、init 精靈
- 文件：stable 標成只有「每張票覆核」其餘規劃中(#48);修正 fixer 能否改測試、網頁文字檢查、memory 資料夾、doctor 遠端等說法;
  新增 `docs/CONFIG.md`(每個鍵，測試 `ConfigDocCoversSchema` 防走樣)與完整 `templates/project-config.example.json`。
- `actl init`:終端機上一題一題問(`scripts/init_wizard.py`),`--yes` 或無終端機時行為不變;新的 `scripts/adapter-command.py` 給 go/cargo/make/npm(整套一個 id `all`)。
- 待清：schema 裡有一批沒人讀的鍵(見 CONFIG.md「Keys typed but not read」);舊 init 仍寫 `port: 18905`、`tickets_dir` 等無用鍵。
- 全套 2726 過。CI/版號那項還在做。

## 2026-12-05 CI、版號、全面改名(D-128)
- CI:`.github/workflows/ci.yml` 每次推 main 在 3.8(ubuntu-22.04)與 3.13 跑全套;`aba26d6` 兩個都綠。
  第一次 3.8 紅在 `ApplyUnapplied`(檔案 mtime 比 time.time() 早一個 tick),已改成放寬 2 秒(`ticket_creator.MTIME_SLACK`)。
  CI log 可用 `gh api repos/sai99claw/keepdag/actions/jobs/<id>/logs` 讀(actions/runs 列表被代理擋)。
- 版號:`VERSION` 0.1.0、`CHANGELOG.md`、`docs/RELEASING.md`、`release.yml`(推 `v*` tag 建 release)。還沒打 tag。
- 改名:`agent-control` 與 `AC_*` 全改成 KeepDAG / `KEEPDAG_*`,不留相容;`~/.agent-control` 第一次用時自動搬到 `~/.keepdag`
  (`devloop/core/userdir.py`,唯一留舊名的程式);`tests/test_no_project_names.NoOldName` 擋舊名再出現。
  A 的票庫分支改成 `pool/keepdag`,已在 GitHub 從 `pool/agent-control` 原樣複製(e7f112e,使用者同意);舊分支還在，要刪由使用者決定。
- **T 要做的(同一步，否則 regression 變 unmeasured)**:照 `docs/MIGRATING-TO-KEEPDAG.md`:
  1. 停 controller(只停它),A 更新到新版;要把資料夾改名就 `../agent-control` → `../keepdag`(票庫在 `pools/tabby_pool` 會跟著搬)。
  2. T 的測試 adapter、`board/config.json` 指令字串裡的 `AC_*` → `KEEPDAG_*`,`ac_test_mode` → `keepdag_test_mode`。
  3. launchd plist:label `com.agent-control.*` → `com.keepdag.*`、環境變數、路徑;CLAUDE.md / AGENTS.md 的 `../agent-control`。
  4. `actl doctor` 確認，再起 controller。
- 改名時子任務的測試曾真的把容器的 `/root/.agent-control` 搬走(已還原並比對);harness 現在把三個 `KEEPDAG_*` 資料夾變數指進沙盒。

## 2026-12-05 issue #64、#65、#66(D-130、D-131)
- #64:`ticket_issuer.unit_run` 紅時在起點重跑(`base_failures`,kind `unit-base`),`testrun.red_before(same=True)`;`note_base_red` 每組每批發一頁。
- #65:`testrun.cut_margin`、`DEADLINE_RE`、`enforced()`;T 的 adapter 要把沒跑完的層標 `finished: false`,並讓選中的層塞得進時限。
- #66:`chain.start_wait`、`dispatch` 只派鏈首組;doctor/看板/api 顯示。
- 全套 2771 過。#67(merger 角色)還在收緊數字稽核，沒合。

## 2026-12-05 issue #67、#63(D-132)
- 新:`devloop/core/merging.py`、`devloop/prompts/merger.md`、`memory/role/merger.md`、`tests_devloop/test_merger.py`(40)。
  `auto_fixer.merge_main`、`controller/groups.merge_main` 都走 `merging.start`;main-audience 頁(`pool.MAIN`)。
- 全套 2814 過,1 紅 T176 item3(負載下等落地逾時，單獨 3/3 過、整個模組過)→ 加進 #47。
- T:更新 A、只重啟 controller;g153 若再被擋，頁上會列出被算的行。不需新設定(merger 用共用鏈)。

## 2026-12-05 v0.1.0 與 #47 的兩個競態
- CHANGELOG:未發的條目全併進 `## [0.1.0] - 2026-12-05`(這版沒打過 tag,所以合成一節),上面留空的 `[Unreleased]`。VERSION 仍 0.1.0。
- 打 tag 前 3.8 CI 紅兩次，不是隨機，是兩個真競態(實測):
  1. **T20 修訂回饋錯**(d1ebf52):`revision_seen` 不拿鎖讀票庫工作樹，會看到 creator 寫了還沒 commit 的修訂 → 停 worker 連 creator 一起停 →
     下一次 sync `reset --hard` 把修訂丟掉 → 回饋變成通用的 revised 而不是 cases thrown out。修法:`Pool.peek`(鎖被佔時回 `BUSY`),
     `revised_mid_round` 先 `apply_unapplied`。負載下 4/48 → 0/48。
  2. **stale index.lock**(56e1a97):worker 的 `git commit` 被 kill_tree 的 SIGTERM 停掉，留下 `index.lock`(實測 git 2.43:只送了 TERM、沒有 KILL,
     之後沒有程序持有那個鎖)→ 下一輪 `commit -a` 失敗 → 票 stuck error/env。修法:`abort_in_progress` 先刪 worktree 的 stale `index.lock`
     (它的呼叫點都在該票的 agent 結束之後)。負載下 2/96 → 0/96。
- 全套 2819 過。重現方法：同一個測試 `xargs -P 12` 跑 48–96 次。

## 2026-12-05 issue #68–#73(D-133–D-136)
- T 主線代使用者轉交六張 issue,分四條線由 subagent 在 worktree 做，主線逐項驗收後合入:
  #70/#68/#69 fixer 生命週期(組鎖 + claim、exit 5/6、等額度那輪不算、`ready` 接受 fixing 組、等額度時重探帳號鏈);
  #71 大檔 hook(`devloop/hooks/large_read.py`)與輸出上限;#72 `tests.helpers`/`tests.guide`;#73 開題合併規則、每需求上限、run 指標與 `actl tickets usage`。
- 合併時補了一個整合漏洞:#71 的 `test_context_limits` 沒進 `board/config.json` 的測試對照表(test_groups 擋下)。全套 2905 過、2 略過。
- 待使用者裁示(目前是安全預設):fixer agent 正在跑時 `ready` 拒絕;`ready` 不歸零 fix 輪數;codex 上限用字元 ÷ 4。
- 另開題候選:macOS `boot_id` 是否穩定(#68 的推論根因，同樣可能誤判 regression/release job)。
- T 要做的(已整理成訊息):先問使用者後停掉舊版孤兒 fixer(依 pid)→ 拉 A、`actl check`、只重啟 controller → g153 可 `actl tickets ready g153`;
  `tests` 加 `helpers`、`guide` 兩個 key 並 commit `docs/TESTING-CASES.md`。
- 這個雲端 session 傳不了訊息到使用者電腦上的 session(平台信任限制;核准因請求紀錄過長沒被計入),也推不了 tag(proxy 擋)。

## 2026-12-06 issue #74–#79(D-137–D-141)
- T 主線代使用者轉交六張 issue,分四條線(#74+#75、#76、#77+#78、#79)由 subagent 在 worktree 做，主線逐項驗收後合入。
  合併只有 CHANGELOG、`devloop/doctor.py`(#76 的 branch_config_rows + #79 的 login_probe_rows)、`ticket_issuer.py`(`_merged` 同時帶 `units` 與 `carried`)衝突。
- #74:`core/mergegate.py`(合併後跑各票 cases.run + unit_ids,紅的在合併前的 head 重跑)、`merging.check/own_edits`、`auto_fixer.merge_main` 重寫、
  `prompts/merger.md` 重寫;D-132 的稽核只記 findings。fixer 新 exit 7(乾淨合併 + 測試綠，不算輪數)。票合併時寫 `unit_ids`。
- #75:`dispatch.merge_first`、group job kind `merge`、`merge_wait`(`ready gN --note` 清)。只在依序模式。
- #76:`enforced()` 重讀;testiface 的 tree_note log 行;doctor `branch_config_rows`。
- #77/#78:`carried_over`/`covered_since`/`stop_unfinished`/`free_tested`/`time_use`;`testrun.passed_ids`;`Pending.ended`。
- #79:`_login_cleared`(probe 或同指令重跑)、`core/envpages.py`、`login-ok` 關過期頁。測試 harness 預設 `login_reprobe_seconds: None`。
- 待使用者裁示(目前是預設):merger 改測試檔只記不擋(D-137 第 6 點);平行 open 組與文件合併不經測試關卡;`max_unfinished_rounds` 預設 2、
  #78 選不計時;merge gate 每次 main 前進都多跑一次那組票的測試。
- 範圍外的既有 bug(D-140 第 5 點):`_outcome` 的中途 Stuck 沒帶 `round_costs`,可另開票。
- T 要做的：拉 A、`actl check`、只重啟 controller;不用新設定。T 的 adapter 若自己讀 `board/config.json` 的時限，改讀 `KEEPDAG_TEST_TIMEOUT`;
  沒跑完的列要標 `finished: false` 接續跑才有效。通知貼在 GitHub keepdag #74 的留言(雲端 session 傳不到使用者電腦上的 session)。

## 2026-12-06 issue #81、#82(D-142、D-143)
- #82(擋住 T 的合併):`mergegate.compact/listing`、`testids.parent`、`agents.prompt_limit/prompt_refused/_refused`、`devloop.prompt_limits`、
  `adapters/agy` 讀 `agents.PROMPT_LIMITS`;新模組 `tests_devloop/test_prompt_size.py`。`_record_cost` 不再寫 None。
- #81:`chain.place_key/unbuilt/open_path/edge_reasons`、組欄位 `queued`、`Snapshot(sequential=…)`、doctor `chain_rows`。
- 待使用者裁示:#81 要不要也套到平行模式;整條鏈收不下時一般角色仍算一輪;看板/idle 頁的「等誰」仍是 `waits_for`(真正原因看 doctor)。
- T:更新 A、只重啟 controller,不用新設定;g156 after g158 那幾條 workaround 邊可留可刪(`actl dag after g156 --drop g158 --reason …`)。
  通知貼在 keepdag #82 的留言(這個雲端 session 的 SendMessage 被擋，HTTP 401)。

## 2026-12-06 組的鏈、預設依序、修復再開工、prompt 異常大(D-144–D-147)
- 使用者裁示：組 = 可一起做、不強烈衝突的票;組之間單一直鏈，只由依賴決定;預設一組落地才發下一組(`devloop.aggressive_parallel` 預設 false,
  舊名 `groups_in_parallel` 當別名);狀態壞了由主線用 Claude Code 修好再交 devloop;prompt 異常大擋下交主線。計畫由 Fable 擬(唯讀),實作分 W1–W3 由 subagent 做。
- W1:`pool.new_group` 寫鏈尾 `group_after` 邊;`chain.waits` 穿過已結束的組;`chain.tail/linear`;`actl dag chain [--set]`;D-143 的 `place_key`/`queued` 移除。
  副作用(接受):被前面組依賴的票不能 `dag move --to new`(會成環)。開題者一次交多個新組時依它們之間的相依排。
- W2:`core/runnable.py`(R1 鏈無環無缺口、R2 依序模式已開工的組是鏈的前綴、R3 有成果的組 int/gN 存在)+ `controller/runnable.py`:違規就不起新工作、
  發一頁 env(ref `runnable`,audience main),修好自動恢復;非 --forever 的 run exit 3。`actl doctor` 違規是 error、exit 1。README「Repairing a project」。
  測試 harness `LoopCase.auto_chain` 自動補邊。`branch_missing` 路徑現在被 R3 先擋，留著沒刪。
- W3:`devloop.prompt_max_bytes`(預設 307200,依各角色上限估的最大 prompt 約 152 KB 的兩倍，推論、沒用真實 prompt 量過);`core/promptsize.py` 共用頁文字;
  各角色 `too_large` 都不算輪、不重試、頁給主線。consolidator 被擋後 24 小時才再試(頁只發一次)。
- T 要做的(已貼在 keepdag #82 留言):升級後先 `actl doctor`,照 README「Repairing a project」修(停 controller、`actl dag chain --set`、刪沒開工組的舊 int/ 分支…),
  doctor 沒 error 才 `actl run --forever`;`groups_in_parallel` 改名 `aggressive_parallel`。

## 2026-12-06 issue #83(已修)、#84(沒做，搬到 Mac 的 session)
- #83:`dag_edit.ended_jobs` + `dagedit.chain_check/chain_apply(ended=)`:程序確定已結束、controller 還沒收的 job,只要新鏈不改它前面的組就不擋 `--set`;job 不清，照常由 controller 收。main 879495b,全套 3092 過。
- #84(看板 14 項)在雲端 session 做到一半被停掉，沒有任何成果留下;issue 內容在 GitHub,從頭做。
- 這個雲端 session 的使用者層級設定(`~/.claude/settings.json` 的 language、`~/.claude/CLAUDE.md` 的台灣正體中文與 git 規則)只在容器裡，Mac 要自己設。

## 2026-12-06 issue #84 看板 14 項(直接模式 D-107,Mac 本機 session)
- 分三條線由本機 worker 在 worktree 做(codex sol 額度用完到 12/10 15:37,改由 agy-c 做 A、B,agy-a 做 C),主線逐項驗收後合入 `fix84`。
  A(1–4、12):`open_tickets(page=)`、`_report_and_ack`、頁的 `cause`、卡片上的「回答並交代」表單、`POST /request` 帶 `--page`、`_due_reminders` 依 `request_id` 停提醒。
  B(5–10):ack 接受 `/`、`metrics` 只算給使用者且主體未結束的頁、收件匣未讀印頁名並可網頁知道了(只在檢視層隱藏已結束的頁，不動收件匣)、只有 ack 的卡不放輸入框、
  `waiting_cards` 跳過主體已落地/取消的頁、`audience: main` 的頁唯讀不計數。C(11、13、14):依序模式用 `chain.start_wait` 顯示「等 gK 落地」、
  被 fixer/merger 擋下的 web note 標 `rejected`(只標 `via: web`)且之後不再送、fixer.md/merger.md 列出 `rejected`、整合分支欄用 `group`、`last_acts` 以 (subject, page) 為鍵、送出後卡片顯示「已送出,正在套用」。
- 驗收：用 main 的程式跑新測試，每項至少一個紅(33 fail + 1 error);合併後全套 3088 過，紅的與 main 基準相同(macOS 環境類:`/proc`、`/private` 路徑、計時)。
  基準紅的 `test_issuer.GateBudgetsAndUnfinished.test_a_slow_case_run…` 在 main 單獨跑也紅，不是這次造成的。
- 合併時補的:#84 第 14(a) 項讓票表也出現 `<td>g1</td>`,兩個以它找組列的舊測試(test_board_release T192、test_release T142)改成找 `<tr><td>g1</td>`。
- T 要做的(貼在 #84 留言):不用改設定;更新 A、只重啟 controller,另外要重啟 `actl board serve`;事件那頁 `20261206T033432Z-decision-request` 的 request_id 不同，要手動 `actl tickets ack` 一次。
- 新增全域 skill `~/.claude/skills/local-subagents`(本機帳號優先度派 worker),使用者要求其他 session 也套用。

## 2026-12-07 macOS 上的 regression 不再依環境而紅(直接模式)
- 使用者原話:「這邊的regression 不該有環境相依姓 讀不到 /proc、/private 路徑 聽起來不對，應該可以修好?」。main 在這台 Mac 原本 25 紅，現在全套 3121 個 id:3119 過、0 紅、2 略過(pytest、bwrap 沒裝，有寫原因)。
- 實測到的產品錯誤(P,各有改前紅改後綠的測試):
  1. `scripts/testiface.py signal_group`:macOS 對全員已成僵屍的程序組 `killpg` 回 EPERM 不是 ESRCH,testiface 崩潰 exit 1 → 跑到時限的測試被當「紅、0 個失敗」或 preflight 被當 env。只在 darwin 把 EPERM 當成組已結束(`osx.kill_tree` 早就這樣處理)。
  2. `osx.boot_id`/`host.memory_available`/`osx.group_members` 用裸名 `sysctl`、`ps`;PATH 沒有 `/usr/sbin` 時(launchd 也可能)找不到。加 `_bin()` 退回絕對路徑。
  3. `Controller.tick`:被接手的 issuer 在同一輪中把最後一張票改成 merged,`advance_groups` 沒看到、結尾判定沒事做 → 沒有 --forever 的 run 結束、組停在 open(main 上 T176 約 20% 紅)。open 但不該留著的組算忙碌，下一輪關掉。#118 第 9 項的測試改成用「卡在前一組後面的 ready 票」表達原意，另加一個測試記錄新規則。
  4. `adapter-unittest.py wait_child`:輪詢固定睡 0.5 秒會超過 deadline;改成不超過剩餘時間。
- 測試自己的問題(T):`/proc` 讀取改用 `loop_harness.proc_started/proc_argv`(Linux 讀 /proc、macOS 用 ps);`/private` 路徑比對用 realpath;T214 自建 PATH(不假設機器沒裝 codex);T66 用固定時間(跨午夜會紅);T180/T31/T30 的計時(T31、T30 把 issuer 時限放寬並寫明理由)。
- worker:agy-c、agy-a(codex 額度到 12/10)。一次 agy 在 headless 模式被拒絕讀檔、沒做事就結束，重跑就好，原因不明。

## 2026-12-07 角色衝突稽核 + T 實測：第一波(L1 L4 L6-0 L10)直接模式合入
- 來源與裁示見 D-148。計畫全文(Fable):`/private/tmp/claude-501/s/120626063713/scratchpad/neon/plan.md`,裁示與 T 的補充：同目錄 `addendum.md`(scratchpad 可能被清，要緊的都已寫進 D-148 與本節)。
- 已合入:
  - L1 fixer 回合契約:Q1 案例授權(`case_grant`、`--allow-test`)、#86 逐 commit 保留(`keep_clean_commits`)、#85 `blocked_tests` 由碼組選項、F-06 回合標記拆開、F-16 exit 9 `NOTHING_KEPT`、F-12、F-02 `reset_to`/`BranchMoved`、`ready gN` 記「main session changed int/gN」。
  - L4 頁的生命週期：選項裁短不丟、壞選項補預設、controller 每輪關掉「主體已不等人」的頁(靠寫頁時的 `subject_waits`,舊頁沒有這個欄位不會自動關)、主線頁看板只顯示不給 ack、同頁一次一個工作。
  - L6 第 0 項:affected run 會跑「選到的檔裡別張已落地票的案例」。
  - L10:登入頁前真的呼叫一次最小指令;`actl test select|run --changed|--since`;舊資料夾警告只印一次;doctor 警告舊變數名;`tickets list` 顯示跑中的 regression。
- 全套 3206 id:3204 pass、2 skip(pytest 沒裝、bwrap 只有 Linux),rc 0;`tests/` OK。
- 還沒做(依計畫):第二波 L3(沒人管的組狀態)、L5(票 worktree 歸屬 + 開題者對「改了引用字串」列 updates_tests 的規則)、L7(memory_keeper)、L9(#47 flaky);
  L6 第 0 項沒處理的兩件(10 檔上限不擋帶案例標記的檔、改到的檔名當 token);第三波 L2(發版歸屬)、L6 其餘(含 D-148 第 5 點先案例後覆核)、L8(文件漂移，含 CLAUDE.md「發版失敗不重試」)。
- T 那邊：不用改設定;舊的未讀決定頁要手動 ack 一次(沒有 `subject_waits`,不會被自動關)。

## 2026-12-07 第二波(L3 L5 L6b L7 L9)直接模式合入
- 內容見 D-149。#47 留著沒關:T11 原始症狀、T138/T118/T54/T150 都沒重現，現在失敗時會印更多資訊，下次紅了看卡住文字。
- 給 T 觀察：開題者「舊值測試」檢查的誤判率(T 舊票 39/823 會被標出)。誤判多就放寬字詞模式。
- 還沒做(第三波):L2 發版歸屬(F-01、F-07)、L6 其餘(D-148 第 5 點「先跑案例、綠了才覆核」、F-18b、U5、F-13、U1、F-14b)、L8 文件漂移(CLAUDE.md「發版失敗不重試」改成 D-122 的說法、U8)。計畫:`scratchpad/neon/plan.md` 與 `addendum.md`(可能被清；要點已在 D-148/D-149)。
- 本機 `.claude/worktrees/agent-*` 是這個 session 的 agent worktree,內容都已合入 main;被 harness 鎖住，session 結束後可 `git worktree remove -f -f` 清掉。

## 2026-12-07 第三波(L2 L6 其餘 L8)直接模式合入：稽核計畫做完
- 內容見 D-150。Neon 稽核與 T 的需求，計畫裡要做的都做完了；計畫判定不做的(F-17、F-19a/b、U3、U7、F-02 完整隔離)沒做，理由在 `scratchpad/neon/plan.md` 第 6 節(可能被清)。
- 還開著:#47(T11 原始症狀與幾個負載 flake 沒重現，等下次紅了看新的卡住文字)、#48(stable 階段其餘開關，沒排)。
- 已知取捨：開題者「舊值測試」檢查會誤判(T 舊票 39/823),請 T 回報；reviewer 退件但 worker 沒改動時，下一輪仍會在同一個 HEAD 重跑案例(沒做跳過)。

## 2026-12-08 第四波(#87 #47 #88 #89)直接模式合入
- 內容與裁示見 D-151。計畫(Fable):`/private/tmp/claude-501/s/120626063713/scratchpad/rc/plan.md`(#87 #47)、`plan2.md`(#88 #89),可能被清。
- T 要做的：拉新 main、`actl check`、重啟 controller;要用發版接續，得改自己的發版腳本讀 `DEVLOOP_RELEASE_RESUME`/`DEVLOOP_RELEASE_DONE`,跳過的階段也照印 stage 行;要等平靜，得在自己的 config 設 `devloop.max_load_per_cpu`(建議 1.5)。
- KeepDAG 自己設了 1.5:開發 session 用 testiface 跑未巢狀的 quick/run/full,機器忙時會先等(最多 slot_wait_seconds)。直接跑 `scripts/adapter-unittest.py full` 只登記、不等。
- 沒修，記著:T31 另有寫死的 20 s 觀察窗;`time_use` 的 verifier 時間與 quota 等待重疊時重複計算;案例關卡的 stuck 文字沒寫時間去向，且說「under 2 s」實際門檻是 1 s;發版等平靜的 `calm_until` 只在 controller 有在跑時才會到期。
- #47 的 T138、T118、T54 item 4/5、T150:推論是同一把鎖的問題，沒有個別量測;再紅就看新的卡住文字。

## 2026-12-17 第五波(#93 #92 #91 #90 #48 #47)直接模式合入並上線
- main = 6197a7f3,已推;六張 issue 都結了。細節在 D-153 第 3 點。
- 新用法:主線要問使用者，用 `actl tickets ask --question … --default …`(不擋);回頁、ready、cancel、approve 都要帶 `--by main-session`。
- 階段仍是 iterate(D-152 切的;D-153 後沒有再切)。
- 待辦 / 注意:
  - CI 沒設 `KEEPDAG_CODE_ROOT`,有一類環境外漏的測試錯誤 CI 抓不到。本機跑全套要照 adapter 的跑法，設 KEEPDAG_ROOT 與 KEEPDAG_CODE_ROOT。
  - 雲端驗證那條實際跑在本機;下次要真的雲端虛擬機，要先確認 remote isolation 能用。
  - g36/g37 取消理由寫成 D-110,應為 D-107(D-152 已記)。

## 2026-12-17 D-154:組與票的定義、平行開票、#94(直接改)
- main = 本節的 commit,已推。全套驗證在 cce0e135:3536 過、2 跳過、0 失敗;`tests/` 213 OK。
- 組 = 區隔可以平行的工作與有平行風險的工作;沒有平行風險的票放同一組，不看主題。票 = 一組 worker+驗證者做得完、完整交付一個行為。兩者都在 `devloop/prompts/creator.md`。
- 多個 `actl new` 可以同時跑：寫入時看到自己沒看過的票，會先跑擺放(最多 3 次)再寫。主線有多個請求時，用背景平行送，不要再用 for 迴圈一個一個送。
- #94 已結。沒做的:TypeScript、.jsx、.scss;JS 區域變數也會變成 token,實際專案上的雜訊沒量過。

## 2026-12-17 D-155:#95(直接改)
- main = 1f9ae7ec 之後的這次文件 commit;全套綠在 1f9ae7ec。#95 已結。
- 閘門多一段 selected run:改到的非測試檔 → 專案 `select` → 照跑，不設數量上限，參考性質(同 affected)。
- 待使用者決定:KeepDAG 自己的對應表 `devloop/*` → 87 個模組，會讓自己的票在閘門多跑一段會被切掉的 run(D-155 第 3 點)。
- 下游「基底也紅」的觀察沒實測，要確認的檔案列在 D-155 第 4 點，等下游提供資料。

## 2026-12-18 D-156:#96–#100(直接改)+ 驗證者規則
- main = ebc24be0 之後的文件 commit;#96–#100 已結。全套在 ebc24be0 只紅兩條時序競爭的測試(D-156 第 8 點),那兩個模組整個重跑 394 條全綠。
- 新行為：驗證者會更新被本票重新定義的舊測試(`test_updates`,紅色檢查);驗證者只測看得到的行為;額度停車頁每條鏈一頁;fixer 被拒頁是審查清單;doctor 警告 `tests.select` 對不到 id 與瀏覽器層沒設 `max_load_per_cpu`。
- 沒做的部分寫在 D-156 第 2、5 點(頁上更新重置時間;被拒頁列出基底/分支結果)。
- worker 額度:codex 到 2026-12-24 04:08、agy-c 約到 2026-12-23。可用:agy-a、agy-b、claude opus。
- 仍待使用者決定:D-155 第 3 點(KeepDAG 自己 `devloop/*` 對到 87 個模組)。

## 2026-12-18 D-157:#101(直接改)
- main 含 #101;#101 已結。驗證者寫入邊界先講，越界擋在紅色檢查前且不扣真回合。D-157 第 3 點是主線自己的取捨，使用者可推翻。

## 2026-12-18 D-158:自家流程直接改;測試對應表縮小
- 使用者授權:KeepDAG 自己的改動與流程直接改，不開票、不問。
- `board/config.json` 拿掉 `devloop/*`、`tests_devloop/*` 兩列：新測試模組不用再加進 map(舊的 syncmap 步驟作廢)。
- 沒有待使用者決定的事。worker 額度:codex 到 12-24 04:08、agy-c 約到 12-23。

## 2026-12-19 D-159:ponytail 規則進 worker / fixer 提示詞(直接改)
- worker 與 fixer 提示詞多了「先重用、標準庫、既有套件，最後才寫最少的程式」與不可省清單;出處註在 README 角色表下。
- Context Mode 不裝、不搬(D-159 第 3 點)。使用者的好 repo 清單在 `~/ai_workspace/good-repos.md`。
- agy 模型名去掉「4」:`Gemini Hydrogen (Medium)`、`Gemini Carbon (High)`;使用者全域 CLAUDE.md 與 local-subagents skill 還寫舊名。
- worker 額度:codex 到 12-24 04:08、agy-c 約到 12-23。沒有待使用者決定的事。

## 2026-12-22 D-160:模型名失效換手、記錄實際版本(直接改)
- 出新模型時怎麼做：`devloop/README.md`「When a new model comes out」。Claude Code 已在 2.1.354。
- 已知未修：(1)KeepDAG 的 CI 從 12-06 起在 Linux 連續紅，最近一次是 `test_signal_group_on_zombie_group_returns_false`,python 3.8 那格另有兩條(其一是缺 bwrap);(2)`test_53_a_failing_slow…` 探測期限 1 s,約 2/10 紅。
- 大型擴充：使用者要的是現成的 AI 總控台(看進度、看回應、下指令、給授權、app + 網頁、專案互通、多環境派工),正在比較 Paseo 與 Orca,還沒決定，什麼都沒裝。
- 使用者不用 GitHub 付費服務。worker 額度:codex 到 12-24 04:08、agy-c 約 12-23、agy-b 約 12-27。

## 2026-12-23 D-161:測試全機上限、收尾、擋全機搜尋(直接改，e8630447)
- 這台 16 GB，預設上限是 2 組;專案不用改設定。要調就在 `board/config.json` 設 `devloop.max_test_runs`。
- 待量：上線後的 swap 與 SSD 寫入，跟 12-23 17 點那一小時(總控量到 50.9 GB)比。
- 待使用者：要不要重啟 tccd(主線沒動);README 第四版(分支 `readme-v2`，worktree `wt-readme`)等使用者說可以才公開。

## 2026-12-23 D-162:全機搜尋根因(直接改，1d85c78c)
- 使用者的 tccd 已於 20:25 重啟，卡住的檔案都放掉了;兩個 controller 在 21:00 前都換到 D-161 的版本，這一版等它們自己重啟。
- README 第六版在 `readme-v2`(worktree `wt-readme`):使用者嫌長，README 只留重點，其餘搬到 `docs/RESULTS*.md`、`docs/GUIDE*.md`;預覽已傳給使用者。分支只剩文件與圖。等使用者說可以：rebase 到 main、跑全套、fast-forward、推送、收掉 worktree。
- 使用者 2026-12-24:「agy 帳號在這台電腦上的暱稱 要改掉」:公開的文件與測試檔一律寫 `agy-a`、`agy-b`、`agy-c`,不寫本機帳號的真名。舊的 git 紀錄沒有改寫。
- 待量:D-161 上線後的 swap 與 SSD 寫入。
- 2026-12-24(995bf2cb):`osx.processes_named` 不再用 3.9 的 `str.removeprefix`(這台沒有 3.8,沒實跑);`test_53…` 與額度等待的計時測試放寬期限(30 個忙碌程序下，舊的 8 次紅 1 次、新的 0 次)。全套 3585 綠、2 略過。

## 2026-12-24 D-163:#104(直接改，73bbb7dc)
- #103(tccd 開檔數用盡時 controller 在外接碟遇到 EPERM 就停)還沒處理。
- 在這台手動跑全套時，先佔一個 `~/.keepdag/machine/slots/test-<i>` 再跑;沒佔的話不算進上限，推論 12-24 02:38 有個下游專案的全套因此逾時。
- 待使用者:README 第六版能不能公開;該下游專案的 `tests.timeout_seconds.full` 要不要從 3600 調到 5400(它平常就要 48–62 分鐘)。

## 2026-12-24 README 第六版、D-164、D-165(直接改)
- README 兩個語言版改寫完成並公開(使用者:「OK 都照建議」);數據與圖表在 `docs/RESULTS*.md`,日常使用與指令在 `docs/GUIDE*.md`。圖由 `docs/assets/make_charts.py`、`make_flow.py` 產生,不要手改 SVG。
- 全套 3594 綠、2 略過(README、D-164、D-165 合在一起跑)。
- 要觀察:開題者會不會問太多。以前某下游專案 281 次開票對 16 次提問;若使用者嫌煩，調 `prompts/creator.md`「Ask what matters, state the rest」那條。
- 待使用者:下游專案的 `tests.timeout_seconds.full` 調到 5400,要使用者在那個專案的 session 直接同意。
- 還沒處理:#103。

## 2026-12-24 D-166:#106 只改文件不重測(直接改)
- 判斷集中在 `devloop/core/noreverify.py`;組那邊是 `controller/groups.py` 的 `gate_clean`,票那邊是 `ticket_issuer.py` 的 `integrate()`。
- 升級當下已經記成要跑合併測試的組(`main_how: "gate"`),會照舊跑完那一次，之後才是新行為。

## 2026-12-24 D-167:看板與 README 的圖(直接改)
- 主線要多看「主線在處理的」那一區(看板或 `actl tickets inbox`):那些卡不再算進使用者的件數，沒人處理就會一直放著。
- 真的要使用者決定的事，一律用 `actl tickets ask` 放進票池，才會出現在要你判。
- 看板會自己換新版。12-24 15:40 桌面被登出後，launchd 使用者服務全停;看板先臨時跑在 tmux 的 `board-18905` 視窗，等使用者安裝成不用登入的系統服務(設定檔在 `local/launchd/`,不進 git)。
- 實測:macOS 有一個「要不要讓某程式讀外接碟」的視窗沒人按時，之後新開的程序(早就核准過的也一樣)讀外接碟都會一直等。這次看板重啟後，進行中與 DAG 兩頁因此沒回應;`sample <tccd pid>` 看到 `CFUserNotificationReceiveResponse` 就是這個情況。只有使用者能按。
- README 的圖 `docs/assets/requests-*.svg` 是用改版前的寬版 DAG 畫的，沒有留產生的腳本。
- 還沒處理:#103、#105、#102,Linux 上 3 條 CI 紅燈;SSD 寫入量的比較還沒做。
- 待使用者：下游專案的 `tests.timeout_seconds.full` 調到 5400，要使用者在那個專案的 session 直接同意。
- 實測(當機報告):15:40 的登出是 WindowServer 40 秒沒回應被系統停掉;它在等 sandboxd,而 sandboxd 的 64 個執行緒全滿。推論：沒人按的權限視窗讓請求一直累積。源頭是 14:00 那一個沒人按的詢問(總控 session 轉達的 .spin 報告:64 條裡 63 條在等它);排在後面的請求主要來自看板頁面的自動重新載入(時間對得上，歸屬是推論)。所以看板有分頁沒回應時要馬上停掉它，不要放著。
- 沒有桌面登入時：只存在鑰匙圈的 Claude 登入帳號和 `gh` 不能用(模擬測的);codex、API key、SSH 的 git 可以。程式不呼叫 launchctl，換版不需要 root。

## 2026-12-24 D-168:集中發版一次(直接改)
- 使用者(總控 session 轉達):「我要我們的開發繼續下去 這2天有很多token   這是這2天的第一優先目標」。這兩天 KeepDAG 的改動集中發版;動到程式的每次落地都會讓兩個 controller 停止派工，直到手上的工作結束。
- 發版後要做：請兩個下游專案各自在 `board/config.json` 加 `devloop.heavy_tests`(清單由它們的 session 核對過);沒加就維持舊行為。
- 要觀察：小測試不占名額後的可用記憶體。有些沒列入清單的小測試也會短暫開瀏覽器;太低就補清單，或把 `machine_slots` 從 6 退回 5。
- 12-24 名額從 4 放寬到 6 之後，多的名額可能全被同一個專案用掉，另一個專案的回歸測試要排隊等(23:11 看到一次)。名額沒有分專案保留。
- 看板臨時跑在 tmux 的 `board-18905`;系統服務先不要裝(外接碟在沒有登入時的授權還沒解決)。
- 還沒處理:#107(D-169 已修)、#105、#103、#102、Linux 上 3 條 CI 紅燈。

## 2026-12-25 D-169:名額先後、#107、#109、#110、只差文件不重測(直接改)
- 額度：控制器在額度重置後會自己接續(實測:01:39 用完、03:50 重置、03:53 重新開工);互動 session 不會，要有人或別的 session 發訊息。
- 某專案那兩小時全停，是因為它的代理清單漏了一個還有額度的帳號。看到「全部在等額度」時，先拿 ai-hub 的清單跟 `devloop.agents` 比一次。
- 該專案 `agents.default` 最後一項的第一個 agy 帳號,Gemini 週額度低於 15% 時，要告訴該專案的 session(它的網站也用這份額度當備援)。
- 重啟 controller 時，在同一個 tmux 視窗多送的啟動指令會留在輸入緩衝，controller 一停就又跑起來。停掉後要再看一次 `controller.lock` 的 pid。
- 還沒處理:#105(同一批測試重複跑)、#103、#102、Linux 上 3 條 CI 紅燈、約 90 個舊工作資料夾(刪之前要確認沒有未合併的東西)、SSD 寫入量的比較、看板裝成系統服務(等外接碟授權)。

## 2026-12-25 D-170:開票不擋控制器、#102、#105 先記錄(直接改)
- 換版後看一次：落地且有偶發失敗的測試時，log 裡開票期間應該照常有派工;群組的 `openers` 欄位在開完後清空。這一點只有測試驗過，還沒在真的專案上看到。
- #105 的下一步：`tree.json` 累積一兩天後，算「同一個內容指紋、已經綠過的 id」占關卡測試時間多少，再決定要不要沿用結果。issue 保持開著。
- 還沒處理：發版 rc 1 時的同步開票(`release_fix`)、#103、Linux 上 3 條 CI 紅燈、約 90 個舊工作資料夾(刪之前要確認沒有未合併的東西)、SSD 寫入量的比較、看板裝成系統服務(等外接碟授權)。

## 2026-12-25 D-171:測試名額排隊、沒能自己跑的紅燈不扣輪數(直接改)
- 換版前就在跑的開票者是舊程式，不排隊;要等它們結束，順序才完全生效。
- 直接鎖 `slots/test-<i>` 的外部程式(例如下游專案的磁碟空間守門程式)不排隊，也不受影響。
- 換版後看兩件事：票的歷史有沒有出現很久的 `waiting to run tests`;worker 的 `not-run.json` 還多不多(多就表示名額真的不夠，不是順序問題)。
- #103 今天查過：使用者層級的 `tccd` 沒在跑，症狀沒有重現，先不改。其他還沒處理的同上一節。

## 2026-12-25 D-172:紅燈回饋寫原因(直接改)
- 換版後看第一個紅燈的回饋：每個失敗的 id 後面有原因，最後有 `run.log` 的路徑。
- 全套在機器忙時可能撞到 3600 秒上限;撞到時只補跑沒有結果的模組，在同一份產品程式上，並把這件事寫進裁示。
- 還沒處理的同前兩節。

## 2026-12-25 D-173:搬家的驗收測試(#114)、原因保留結尾(直接改)
- 換版後看：票的歷史裡 `affected tests red on the base too` 應該變少。還有的話，看是不是 id 沒寫出檔案的那一種。
- `loadable` 只有 unittest 轉接器內建;其他專案要自己在設定裡給，沒給就交給 `select`。
- 還沒處理的同 D-170、D-171 兩節。

## 2026-12-26 D-174、D-175:時限、合併順位、#116、提示大小(直接改)
- 換版後看三件事：票的歷史有沒有 `waits for its merge turn`，等多久;有沒有 `affected and selected tests not run`(時限過了仍做完的票);修正代理還會不會因提示過大而沒啟動。
- 修正代理的提示仍會隨票數變大。28 張票是 244 KB;群組再大一點就可能又超過預設上限。那時要考慮只放跟紅燈有關的票，其餘寫進檔案。
- 規劃 session 的分支也改了 `core/pool.py` 與 `ticket_issuer.py`，合併時留意 `_sync_locked`、`integrate`、`budget`、`deadline`。
- 還沒處理：發版 rc 1 時的同步開票(`release_fix`，少見)、#103(沒有重現)、Linux 上 3 條 CI 紅燈、SSD 寫入量的比較、看板裝成系統服務(等外接碟授權)、15 個舊工作資料夾(有未合併或未提交的內容)。

## 2026-12-27 D-176:裁示直接回修正代理、紅燈原因留住不同的值、Linux 的 4 條測試(直接改)
- 換版後看：修正代理要求裁示後，群組歷史裡 `ready again by the user` 的下一筆應該是 `fixer started`，不是 `regression started`(前提是有帶 `--note`、分支沒動過)。
- 推上後看 GitHub 的 CI：原本每次都紅的 3 條加上偶爾卡住的 1 條應該變綠。再紅就是別的原因。
- 給使用者看過一份 12 個 prompt 的清單，建議先做第 2、10、12、4 項;使用者還沒回答。第 2 項有時間性：代理用的 Claude 帳號沒設 `cleanupPeriodDays`，最舊的紀錄是 12-02，預設 30 天，元旦前後會開始被刪。
- 還沒處理的同上一節，扣掉 Linux 的 CI 紅燈。

## 2026-12-28 D-177 與重新開機的準備(直接改)
- 重新開機延後，時間由使用者定。重開前總控會再通知，那時先確認沒有工作在跑。
- 換版後看：代理紀錄裡 `no matches found` 應該幾乎消失;會不會冒出 bash 3.2 不支援的寫法(例如 `mapfile`、關聯陣列)。
- 換版後看：`machine busy` 的次數與等待時間有沒有下降;cost 列有沒有 `failures`;下一次整理角色記憶的 prompt 有沒有 `What went wrong in many of these runs`。
- 換版後看：瀏覽器測試跑的時候螢幕應該是開的(`pmset -g assertions` 有 `PreventUserIdleDisplaySleep`)，跑完就放掉(#119)。
- #119 已關：下游專案實測，螢幕關著時影格間距 83 到 100 毫秒，用新版跑測試會喚醒螢幕，回到約 17 毫秒。機器太忙是另一個原因，這個修正幫不上。還沒驗從螢幕關著開始的完整回歸。
- 下一批：喚醒螢幕失敗時記一行(目前完全不留紀錄)。
- 換版前的基準(下游專案提供，我沒有重算):30 天內 2,369 次前景 `run_tests.py`,共等 61.2 小時，其中 16.1 小時在測試開始之前;另有 2,749 次對不上紀錄，所以只是抽樣。拿來跟換版後比較輕重測試分開有沒有效。
- D-177 已推上 main(4eec8d09),GitHub 的 CI 在 Python 3.8 與 3.13 都是綠的。
- 記憶整理本身有在運作，但只增不太減：某專案 12-12 起整理 66 次、796 條，淨增 50 KB。沒有大小上限(D-108),要不要設由使用者決定。
- 代理用的 Claude 帳號登入快到期，需要使用者重新登入(日期已告訴使用者)。
- 看板(實測):目前跑在 tmux 的 `board-18905` 視窗，重開就停。開機後由使用者層級的 LaunchAgent `agent-control-board` 啟動(`RunAtLoad`、`KeepAlive`,launchd 記錄為 enabled)。它要有桌面登入才會跑;這台設了自動登入，推論開機後會自己起來，還沒真的重開驗過。
- 同一個 port 的舊看板 LaunchAgent 也設 18905,但在 launchd 是 disabled,不會搶。看板回來後不要再開 tmux 的看板視窗，也不要同時裝 `local/launchd/` 的系統服務版。
- 外接硬碟(實測):下游專案的工作資料夾搬回內接硬碟後，把看板六個分頁和四個 API 都跑一遍並記錄檔案存取，讀外接硬碟 0 次。所以看板不會再觸發那個授權視窗。之後若有專案把 `devloop.worktrees` 或票池設回外接硬碟，就會再碰到。
- sandboxd 正常值(實測):沒事時會自己結束，`launchctl print system/com.apple.sandboxd` 是 `not running`;有在跑時執行緒應該很少，超過 50 要處理，64 就全滿。量法:`ps -M -p "$(pgrep -x sandboxd | head -n 1)" | wc -l`(沒有程序時是 0)。塞住時先停看板，再看桌面有沒有沒按的視窗。
- 12 個 prompt 的清單：第 2、4、10、12 項已做，程式改動見 D-177。
- 暫存資料夾重開後可能清空。還要用的腳本、審查全文和 D-176 的測試結果在 `local/scratch-2026-12-28/`(不進 git)。
- 還沒處理的同 D-176 那一節。

## 2027-01-01 D-178:能自動檢查的經驗(直接改)
- 換版後看：下游專案下一次整理記憶後，主線收件匣有沒有「could be enforced by a program」那一頁，建議有沒有用。太空泛就改 `prompts/consolidator.md` 的「Lessons a program could check」。
- 喚醒螢幕失敗時，測試的 stderr 會有一行 `display: ...`。
- 還沒做、只是建議：大檔案的讀取擋法。實測 20 到 40 KB 的程式碼和文件被擋後，七成還是分次讀了八成以上;使用者還沒決定要不要放寬。
- 還沒處理的同前一節。
