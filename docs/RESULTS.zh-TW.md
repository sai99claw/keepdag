# 成績：一個上線中的產品，53 天

[English](RESULTS.md) · 繁體中文 · [回 README](../README.zh-TW.md)

一個上線中的網頁 + Android App，10 月 31 日到 12 月 23 日共 53 天，**一位開發者、有限的 token 額度、一台 M4 Mac mini**：
258 個需求，859 張票進 `main`，執行 3,855 次 agent。這是一個專案的實際紀錄，不是對照實驗。[方法、定義和限制 →](BENCHMARKS.md)（英文）

## 多個 agent 同時做，不再陷入衝突循環

這就是當初做 KeepDAG 的原因。一次給 coding agent 很多需求，它會派出很多 agent。其中兩個改到同一段程式，一個先合併，另一個就衝突；重做的時候 `main` 又前進了，於是再衝突一次。agent 越多，越容易卡在這個循環。

光把工作拆好還不夠。在 KeepDAG 裡，每個需求都已經由開題 agent 拆成票、寫好相依，但多批票同時進行的時候，整批還是和 `main` 衝突了 58 次，其中一批就反覆衝突 18 次。直接派一群 agent 去做，連這層規劃都沒有，衝突預期只會更嚴重。後來連批次的先後也由相依圖決定，之後的 17 天、41 批，整批和 `main` 的衝突是 0 次。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/conflicts-zh-dark.svg">
  <img alt="54 個日期裡每天的合併衝突次數。多批同時進行時，整批和 main 衝突了 58 次，其中 19 次在同一天。第 37 天之後照相依圖依序執行，衝突是 0 次，期間有 41 批、232 張票進 main。911 張票中有 24 張曾在批次內衝突，每張最多 3 次。" src="assets/conflicts-zh-light.svg" width="100%">
</picture>

- **開工之前，** 開題 agent 就把會改到同一段程式的票分到不同批。
- **一批做完才做下一批，** 每一批都從已經包含前一批的 `main` 開始；同一批裡的票同時進行。
- **同一批裡還是衝突的票，** 會接到最新的程式上重做。911 張票裡有 24 張遇過，每張最多 3 次。輪數有上限，到了就停下來問你，不會無限循環。

這是用一部分平行度換穩定。想要更快，可以打開 `devloop.aggressive_parallel`。

## 需求變成相依圖

開題 agent 把需求拆成票，並記下誰要等誰，controller 照這個順序執行。整個專案共有 848 條相依，最長的一串有 15 張票。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/dag-zh-dark.svg">
  <img alt="一個真實需求的相依圖，內容是重新設計電腦版網頁：24 張票、43 條相依、9 層。8 張票被退回重做，跑了 113 次 agent，24 張在 30.3 小時內全部完成。" src="assets/dag-zh-light.svg" width="100%">
</picture>

## 多個訂閱，一條隊伍

每個帳號登記一次、給一個優先順序。同順位的帳號輪流用；額度用完就換下一順位，必要時換到另一家，票、測試和規則都不變。冷卻時間由這台電腦上的所有專案共用。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/relay-zh-dark.svg">
  <img alt="54 個日期裡每天執行 agent 的次數，依 CLI 分色：一開始只有 Claude，之後在 Claude 額度不足的日子由 Codex 和 agy 接手。3,855 次執行中有 1,690 次因為前面的帳號額度用完或還在冷卻而換到別的帳號；859 張票中有 360 張由兩家或三家 CLI 的 agent 接力完成。" src="assets/relay-zh-light.svg" width="100%">
</picture>

```json
{"devloop": {"agents": {"default": [{
  "accounts": ["claude/main", "codex/work", "agy/*"],
  "model": {"claude": "opus", "codex": "gpt-6.2-sol", "agy": "gemini-4-hydrogen"}
}]}}}
```

<sub>模型名稱是範例，請換成你的 CLI 有的模型。圖中 11 月有一部分輪替是專案自己的腳本做的，12 月 1 日起全部由 KeepDAG 處理。</sub>

## 連續工作好幾個小時，不用你顧

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/activity-zh-dark.svg">
  <img alt="54 個日期、每天 24 小時的熱力圖，顯示 agent 何時在運作，常常整夜都在跑。18 次連續超過 8 小時，最長 32.9 小時；有一晚連跑 10 小時、完成 25 張票，使用者沒傳任何訊息。整段期間有 40.9% 的時間在運作。" src="assets/activity-zh-light.svg" width="100%">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/unblocks-zh-dark.svg">
  <img alt="54 個日期每天進 main 的票數長條，共 859 張，疊上最近 14 天每運作 100 小時的解圍次數摺線：第一週後 12.1，11 月中 1.6，第 43 天曾回升到 7.5，最後 2.0。最長 13 天、175 張票不用人解圍。" src="assets/unblocks-zh-light.svg" width="100%">
</picture>

## 壞掉的，在進 `main` 之前修好

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/repair-zh-dark.svg">
  <img alt="143 根直條，每根是一批工作：先紅燈幾次，最多 8 次，最後都綠燈進 main。143 批中有 92 批先紅燈、修好才進 main；859 張票中有 289 張被退回重做；445 次求助中有 299 次使用者沒傳訊息就解決。" src="assets/repair-zh-light.svg" width="100%">
</picture>

## Token 用量看得到、限得住

| | |
|---|---|
| **依難度分配** | 票會標成簡單或複雜，簡單的可以交給便宜的模型。這個專案裡，簡單的票跑了 551 次 worker，只有 19 次用 Opus。 |
| **context 範圍小** | 每次執行都從一張票重新開始，context 最高用量的中位數是 93K token（有紀錄的 630 次執行）。不准整份讀進大檔，過長的指令輸出會截斷。 |
| **有上限** | 每張票的輪數、每次執行的時間、prompt 大小都有上限，到了就停下來問你。目前沒有每日總額上限。 |
| **有帳可查** | `actl tickets usage` 列出每個需求、每張票、每種角色用了多少 token。 |

## 每個需求都有下落

| 258 個需求 | 911 張票 | 859 張落地 | 52 張寫明理由取消 | **0 張遺漏** |
|---|---|---|---|---|

同樣這 53 天，主線 session 的 context 被壓縮了 36 次。票不存在 context 裡，所以不受影響。

<sub>沒有用一般 agent 跑過同一批需求。多數卡住的票由主線 AI 回答，不是只靠腳本。</sub>

## 花掉的時間和 token

KeepDAG 用單一改動的速度，換來工作不中斷、`main` 保持綠燈。在這個專案裡，一張票從開票到進 `main` 的中位數是 15.9 小時，多半在排隊和等全套測試。全部 token 有一半用在寫程式的 agent；以中位數的票來說，整套流程約是它的 3 倍，主線 session 另計。
