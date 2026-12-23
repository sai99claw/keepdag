# 平常怎麼用 KeepDAG

[English](GUIDE.md) · 繁體中文 · [回 README](../README.zh-TW.md)

## 實際用起來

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

<img alt="看板上一張卡住的票：問題、三個選項、標出建議的選項和理由" src="assets/board-decision.png" width="100%">

<details>
<summary><b>看票的相依圖</b>：什麼在跑、誰在做、誰在等誰</summary>
<br>
<img alt="票的相依圖，三條整合分支：一條在跑全套測試，兩條有票在做，一張卡住的票用紅框標出" src="assets/board-dag.png" width="600">
</details>

<sub>畫面是真的看板，內容是虛構的示範資料。</sub>

## 要多嚴格

用 `actl phase set` 決定要多嚴格：

| 階段 | 適合 | 跑什麼 |
|---|---|---|
| `explore` | 原型 | 票和 worker；不跑驗證者和全套測試，發版先暫停 |
| `iterate`（預設） | 持續開發 | [README 那張圖](../README.zh-TW.md)的完整流程 |
| `stable` | 上線中的系統 | 再加上每張票都覆核、agent 在沙盒裡跑，以及可設定的分段發版 |

## 由腳本把關的事

排程、合併和落地都是一般的 Python 腳本，不是 LLM。不管 agent 怎麼說：

- **驗收測試是盲測。** 驗證者只看票寫測試，看不到 worker 的程式，而且測試要先在舊程式上失敗。
  只改測試、文件或樣式的小票可以不派驗證者，但全套測試照跑。
- **不能靠放寬測試過關。** fixer 刪除、跳過或放寬測試，那一輪就會被退回。
- **`main` 只在全綠時前進，** 全套測試通過後以 fast-forward 推進。
- **保護的檔案會停下來。** 改到你保護的檔案，要等你核准那一份 diff。
- **教訓會留下來。** 每次執行學到的事會整理進專案記憶，交給下一個 agent。

## 指令

| 指令 | 做什麼 |
|---|---|
| `actl doctor --rehearse` | 檢查設定，再照 agent 的環境試跑測試，不花額度 |
| `actl new --request "…"` | 把需求變成票和相依關係 |
| `actl run --forever` | 把票一路做到落地 |
| `actl tickets inbox`／`actl tickets list` | 有什麼要回答／目前進度 |
| `actl phase set iterate --reason "…"` | 調整檢查的嚴格程度：`explore`、`iterate` 或 `stable` |
| `actl release pause`／`resume` | 暫停發版，工作照樣落地 |
