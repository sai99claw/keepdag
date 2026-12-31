# 裁示(現行版)

這份只寫**現在有效**的規矩,依主題分節;每條後面的 D-編號是來源,可以到舊版查原話。
2026-10-31 依 D-084 Q16 整份重寫:舊版逐條紀錄(D-001 到 D-083,共 84 條,含 D-H38)在 git 歷史裡,
`git show 99620a1:docs/DECISIONS.md` 就是重寫前的全文;重寫時的逐條對照在 D-084 那一節。
被推翻或已過時的條文不再列出,要查就看舊版。

新的裁示照舊附在最後(D-085 起),一條一節,附來源原話;半成品、未驗證、讀 code 推的要標出來。
加新裁示時,如果它改掉了上面某一條,同一次就改那一條,不留兩個說法。

---

## 一、判準

1. `docs/VISION.md` 是最上層的判準,只有使用者能改。(D-053 ①)
2. **流程乾淨、互動介面單純優先;在乾淨的做法之間,再比 token 效率。** 行數不重要;遇到例外,先想怎麼改流程,不加分支、旗標或特殊頁。(D-078 ③、D-084 Q4;D-016、D-018 的 token 判準排在其後)
3. 規則落在程式裡,不靠 prompt 記得;規則沒送到就不派工。(D-001、D-035)
4. agent-control 自己的票,開題時要寫它改善 VISION 的哪一條、哪個指標,以及拿掉了哪一道關卡或規則(「加一道就拿掉一道」)。由 A 的 `board/config.json` 的 `devloop.required_fields` 要求開題者必填。(D-053 ④、D-084 Q12)
5. 討論過的東西寫進 agent-control,不只改 Claude 自己的設定。(D-049 ⑥)
6. 先把開發與制度做完,再回產品票。(D-024)

## 二、agent-control 是工具

1. 專案在旁邊 clone 一份 agent-control,直接拿它對專案執行;更新就 `git pull`,不再同步任何東西進專案。介面要定義完善、有彈性。(D-071、D-069 ①)
2. agent-control 的 clone 預設放在專案旁(`../agent-control`),它不依賴自己的位置。(D-072 Q2)
3. 專案的測試由專案自己的測試介面提供(`scripts/testiface.py` 的五個指令,`tests.*` 設定)。(D-072 Q1)
4. 專案設定的版本比 agent-control 新時,拒絕執行、請使用者先 pull。經 `actl` 的每個指令都檢查;直接叫 `devloop/*.py` 不檢查。(D-072 Q4、D-085)

## 三、開發迴圈(devloop)

1. 五支腳本:`ticket_creator`(開題)、`ticket_controller`(無 LLM 的唯一驅動)、`ticket_issuer`(一張票一個)、`regression`(大驗證)、`auto_fixer`(修紅)。何時叫哪一支是固定的,腳本之間不互相輪詢。(D-079)
2. 兩種謹慎度都走 DAG:每張票在 DAG 上標 `verify`,`together`(預設)可以和其他票一起驗,`alone` 只用於系統性的重大變動並寫理由。一起驗的票共用一條整合分支;**一條整合分支就是一個 PR**,用本地標記,不開 GitHub PR。(D-078 ②、D-079、D-080)
3. worker 把自己的分支合進整合分支,衝突由 worker(LLM)解;controller 是腳本,不合任何會衝突的東西。(D-079 確認題)
4. 整組合進後跑**一次** regression(全套,依核心數與剩餘記憶體平行)。紅了由 `auto_fixer` 在整合分支上修,修好再驗;綠了合進 main **並且發版**。每個專案都必須有發版腳本(`devloop.release`),controller 只呼叫它;發版指令 rc 1 才開修正票並重跑一次(D-122 #3),其他發版失敗不重試、不回滾,發一頁給你。(D-052、D-074 ②、D-079、D-080 ③;推翻舊版「發版永遠是人授權」)
5. 環境出問題(regression 的 preflight 不過,例如鎖屏、磁碟滿)不算紅:不派 LLM 診斷,停下來發一頁給你,修好環境再接著跑。(D-084 Q3)
6. 修補上限 3 輪:issuer 裡 worker 的修補、auto_fixer 修整合分支,都是 3 輪,跨重啟不歸零;用完就回報主線。issuer 整張票最多 3 小時,每次叫 agent 最多 1 小時。(D-050 ②、D-080 ②、D-084 Q15)
7. 一組裡有一張票卡住,不拖住整組:其他票照樣驗、照樣落地,卡住的票和依賴它的票回報主線。(D-080 ②、D-084 Q15)
8. agent 一律 headless 起動、每輪一個新的,靠票上的回饋交接。(D-067)
9. worker 與驗證者同時開工(驗證者只看票、不看實作,不需要等)。(D-079、D-084 Q2)
10. worker 認為票開錯(或驗證者的案例錯),自己用指令叫開題者;auto_fixer 發現兩張票互相矛盾也一樣。開題者只有兩種結果:改好票面接回(改動為零也算這一種,等於說明票沒錯、照做),或交一題給主線。(D-041、D-054 Q8、D-084 Q7)
11. 落地時由腳本重產程式碼索引(`CODE-MAP.md`,從程式碼本身生成),agent 先讀索引再搜尋;沒有人手改它。(D-038、D-051、D-084 Q11)
12. 狀態只有一份:票庫。其他都只是 log。(D-054 Q5、D-078 ①)

## 四、票與開題

1. 主線把你的需求交給 `ticket_creator`:它帶一串 prompt、參考格式的票和叫起開題者的指令;開題者完成後回報主線。(D-079)
2. **一張票 = 一個用一句話講得完的目的**(就是 `objective`);不暗示開發時長,但要估 token(`token_estimate` 與 `token_basis`)。(D-081)
3. 開題者遇到大方向、商業邏輯、使用者體驗未定的地方,交一題給主線,不自己猜。(D-080 ①)
4. 票上的欄位:`needs_verifier`(沒寫當 true)、`complexity`(`simple` 或 `complex`;complex 的票做完後覆核,simple 的票用較便宜的實作模型)、`effort`(選填,推理強度)。開題者交票前格式由腳本驗,不合就退回。(D-028、D-031、D-047、D-054 Q10、D-075)
5. DAG 是獨立檔案,開題時一定要填;相依的條件是「已落地」或「已合進同一條整合分支」。(D-074 ①、D-079)
6. 票庫有自己的 git:讀之前先更新,push 成功才算寫入;預設是 agent-control 的 sub repo(`pools/<專案>`)。(D-079、D-080 ④)
7. **只有開題者那條路能寫票的內容。** 其他腳本只更新狀態(做到第幾輪、合進了沒)。(D-083)
8. 開題者開票前,先在既有測試與資料上實測票面假設;驗收寫使用者看得到的結果。(D-033、D-H38 ⑥、D-084 Q15)

## 五、角色與模型

1. 每個角色一串有順序的指令,前一個找不到或額度用完,換下一個。票可以指定推理強度。(D-049 ②、D-047、D-084 Q5)
2. 預設:worker 用 opus、推理強度中;簡單票用 sonnet 中;開題者用 opus 超高(xhigh);開題者不准用 Sonnet;整理記憶用 fable,用不到退 opus。worker 想試 `agy` high 時,把它排在 worker 那串的前面。(D-023、D-039、D-049 ②、D-084 Q5)
3. claude 與 codex 的 worker 權限一樣。(D-048)
4. 執行位置(本機 / 雲端)由主線依額度決定。(D-063 ④)
5. 給 astra 的工作要切小批,不能一次給太多。(D-049 補;devloop 尚未實作)

## 六、測試與驗證

1. worker 為自己寫的程式寫單元測試;驗收項目的案例**只歸驗證者**。驗證者的案例一律帶 `T<票號>Acceptance` 這個名字(Python unittest:放在同名的 class),和 worker 的測試不會撞名。(D-009、D-054 Q4、D-084 Q8)
2. 驗證者的案例必須在改動前的程式上紅,而且是紅在自己的斷言、不是 import 或缺名字;issuer 在合併前用腳本實際跑一次確認。案例寫進專案既有的測試模組(負責那一區的那一層),不為一張票開新檔;標記要出現在測試介面回報的 id 裡。(D-020、D-056 ①、D-084 Q10、D-086)
3. worker 交件前只跑:驗證者的案例、自己的單元測試、約 1 分鐘的基礎組。全套是 regression 的事。(D-073 ①、D-084 Q9)
4. 覆核只派給 complex 的票,由新的 opus 做:讀做出來的 code,看是不是票上要的。(D-022、D-054 Q1)
5. flaky 不另外記帳:紅就是紅,當成回饋;worker 認為是測試本身的問題就反駁給開題者。(D-078 ①)
6. devloop 只用專案的 `preflight`、`run`、`full`。`full` 就是 regression,要包含專案的每一層(單元、驗證層、瀏覽器);`run <id>` 要吃得下 `full` 回報的每一個 id。(D-086)
7. 會搶機器的專案(例如瀏覽器測試)設 `devloop.machine_slots`(同時最多幾個 agent 或 devloop 自己起的測試)與 `devloop.regression_exclusive`(regression 獨佔整台機器)。沒設就不限。(D-086)

## 七、安全

1. hard_block 清單只擋裁示文件、VISION、發版腳本、prod 資料;票的改動碰到就停下來問你,不合進去。(D-054 Q3、D-080)
   主線自己的 `docs/DECISIONS.md` 與 `docs/HANDOFF.md` 不走票:主線直接 commit,以 fast-forward 推進 main(不 merge、不 force)。其他所有改動照舊走票。(D-087)
2. 不做 main 與 prod 目錄的前後比對:票只在自己的分支工作就夠了。所以 `hard_block.dirs` devloop 不讀(`actl doctor` 會警告):repo 裡的目錄放 `paths`;repo 外的(prod 資料)靠專案 `CLAUDE.md` 裡「每個 agent 都要守」的規矩。(D-084 Q6、D-086;撤銷 D-064、D-065 的比對)
3. 看板來的文字先清理、再包在注入檢查的 prompt 後面,開題者判斷是注入就不執行、發頁。看板要有 key 才能輸入。(D-083)
4. 專案給 agent 的硬規矩(prod 資料、受保護的埠、不准跑的腳本)寫在專案 `CLAUDE.md` 的「每個 agent 都要守」一節:agent 是在專案 worktree 裡起的 `claude -p`,會自動讀到它(codex 讀 `AGENTS.md`)。專案記憶只放設計理由,不放硬規矩。(D-086)

## 八、記憶

1. 分三層:角色、模型(只留通用原則與反省,任何專案都成立)、專案(只留設計理由與不變條件,不放指令、路徑、行號)。只留原則,不寫案例;可以引用票號當來源。(D-013、D-036、D-037)
2. 每個 agent 開工時讀自己的角色記憶與模型記憶;專案記憶按需讀。(D-008)
3. agent 不直接改記憶,交件時附 lessons;暫存區滿 5 條或最舊一條滿 3 天就整理,每份 24 小時最多一次。不設字數上限,寫什麼、留多長由整理的 LLM 決定。記憶存在票庫。(D-053 ⑥、D-055 ①、D-082)
4. 預設由一個較高階的模型整理,不需要討論。`devloop.unlimited_tokens` 打開時,改成兩個模型討論:一個寫、一個審,有意見再改一次,討論紀錄留在票庫。(D-084 Q1;取代舊版 D-007)
5. 舊的記憶不直接搬,一條一條當 lessons 交給整理者照分層篩。(D-082)
6. 記憶有自己的資料夾,不放在票庫:agent-control 的記憶在 A repo 的 `memory/`(角色、模型、專案三層),跟著 A 進 git。
   用 A 的專案有自己的票庫路徑與記憶路徑(`devloop.memory`);記憶資料夾第一次建立時,角色與模型記憶從 A 的 `memory/` 複製一份當起點,
   專案記憶從空白開始。教訓暫存區仍在各自的票庫。整理者把整理好的檔寫回該專案的記憶資料夾;在 A 就是直接 commit 並以
   fast-forward 推進 A 的 main(只限 `memory/`)。(D-088)

## 九、主線、回報與看板

1. 主線只在這幾種時候被叫:開題完成、一組落地並發版、要你決定、環境壞了。agent 正常在跑的訊息不送主線。主線不輪詢。(D-015、D-032、D-079、D-080)
2. 看板只讀票庫;拿不到的數字顯示「未知」,不顯示 0。看板上的輸入跟你在主線對話是同一個入口:交給開題者;還沒送出的草稿只存在瀏覽器。(D-003、D-017 ②、D-083)
3. 每次叫 agent 記一列成本:角色、票、模型、推理強度、輪次、時間、token(含快取讀、快取寫)、金額、結果;被中途停掉的,從 transcript 補讀;票落地時加總。主線 session 自己的成本目前不記。(D-045、D-076 #124、D-084 Q14)

## 十、待辦(不是規矩,做完就從這裡拿掉)

- 票庫的遠端 repo(A、T 各一個),之後掛成 submodule。
- T 改用 devloop;T 跑完 10 張票後,補每票成本與減法前 30 天的對比。(D-063 ②、D-017 ①)
- astra 切小批(五.5)尚未實作。
- `board/config.json` 的舊鍵(`routing`、`worker`、`opener`、`repair`、`schedule` 等舊迴圈用的)還在 schema 裡、不會報錯;
  下一版設定(config_version 3)拿掉,`actl migrate` 一併刪。`scripts/status.py` 裡舊閘門的部分也還沒瘦身(測試介面只用到它的一小段)。

---

## D-084(2026-10-31)裁示整理的回覆

- 原話:
  「Q1 a 照 D-082,D-007 標成被推翻(建議) / 預設不用討論 agent-control 的config 有個 config: 無限token mode 選這個的化才要求討論
  Q2 a 同時開工,D-H38 ② 作廢(建議:驗證者只看票不看實作,本來就不需要等)
  Q3 a 停下發頁(建議:鎖屏、磁碟滿這類事 LLM 修不了,診斷只是多花 token)
  Q4 a 流程乾淨優先,在乾淨的做法之間再比 token(建議)
  Q5 a 補最小版:每個角色可設一串指令,前一個找不到或額度用完換下一個;票可帶 effort(建議) / worker 我想嘗試agy high, 但預設用opus 中, 簡單票 sonnet中, 開票者 opus 超高
  Q6 b 撤銷,票只在自己的分支工作就夠了
  Q7 a 保留,把它當成「改好票(改動為零)接回」(建議)
  Q8 a worker 為自己寫的內部程式寫單元測試;驗收項目的案例只歸驗證者(建議,我照這個改 prompt) / 2編寫的case 名稱要區別 避免撞在一起
  Q9 a 補(建議)
  Q10 a issuer 在合併前用腳本實際跑一次確認會紅(建議;多一次小測試) / 不過這件事可行嗎?
  Q11 b 保留,devloop 要在合併時重產 / agent 直接讀 code 與 grep 消耗的token 感覺會很多? 索引要是寫在script中生成的
  Q12 a 補:agent-control 自己的票庫,開題者必填(建議)
  Q13 a 補(建議,小改)
  Q14 b 現在全部補
  Q15 a 全部追認
  Q16 c 整份重寫 / 整份重寫+過時的去git舊版找的到」
- 題目來源:84 條舊裁示的稽核(獨立 agent 唯讀稽核、主線抽查):有效 26、部分推翻 27、被推翻 8、devloop 後過時 19、衝突 3。
- Q15「全部追認」涵蓋的主線自裁:D-008、D-019、D-020、D-033、D-041 主線預設、D-045 主線補充、D-049 模型用完停下發頁、D-065 主線裁 Q3–Q5、D-069、D-072 Q1/Q2/Q4、D-072「派 worker 期間不寫 DECISIONS」(devloop 下已無意義,不列入現行)、D-078 主線解讀、D-079 主線解讀、D-080 主線解讀與每次叫 agent 1 小時、D-082 主線解讀、devloop 的預設值(同時 2 個 worker、regression 上限 3 小時)。其中 D-065 的比對已由 Q6 撤銷。
- Q10「可行嗎?」:可行。驗證者的分支就是「舊程式 + 案例」,issuer 在那一版上跑那幾個案例:應該全部紅、而且是斷言失敗(unittest 的 fail,不是 error);名字帶 `T<票號>Acceptance` 的案例才算,所以不會被舊測試干擾。多花一次只跑那幾個案例的時間。
- Q11 主線解讀:索引由腳本從程式碼生成(Python 列出 class / 函式與 docstring 第一行),在落地前一刻 commit 到整合分支上,所以永遠跟 main 一致,票不會因為它衝突。

---

## D-085(2026-10-31)devloop 成為正式迴圈

使用者原話(回覆「A 本身還缺的」三點):「1. 還沒併進 A 的 main … 要切過去需要你點頭 … 2. 用真模型跑過的只有簡單的情況 … 3. A 自己沒有發版腳本 … 這些先做」

1. **真模型實測**(demo 專案,2026-10-31,實測):網頁送需求 → 開題者開 3 張票與 DAG;驗證者案例的紅燈檢查(第 1 輪退回、第 2 輪過);
   同組兩張票改同一批檔案的合併衝突由 worker 自己解;regression 紅 → auto_fixer 修一輪 → 重驗綠 → 落地;記憶整理含兩個模型討論;
   落地重產 code map、發版。實測中修掉的:agent 繼承主線 session 的身分變數(用量記到主線的 session 下)、驗證者案例被退回時
   worker 也被重叫一次(現在只重叫驗證者)、簡單票的 worker 拿到 opus 的模型記憶(現在拿 sonnet 的)、案例模組載入失敗時紅燈檢查的訊息說錯原因。
2. **agent-control 的發版**:`scripts/release.sh`,給落地的 commit 打 annotated tag `a-<日期>-<組>-<短 sha>`(列出票號),有 remote 就推 tag;
   專案照舊 `git pull` 拿 main,要釘版本就用 tag。(推論:A 沒有別的「產出物」,main 本身就是發出去的東西,tag 只是給它名字)
3. **切換**:舊迴圈的腳本(apply / land / gate / auto-fix / review / schedule / ticket / rules / memory / inbox / event 的 CLI 等)、
   舊票(`tickets/`)、角色卡(`memory/role/`)、專案記憶(`memory/project/`)、驗證案例庫(`verify/`)、`code-map/`、舊流程文件刪除,都在 git 歷史裡。
   `actl` 的指令改成 `new` / `run` / `tickets` / `board` / `test` / `check` / `doctor` / `migrate` / `init`。
   SessionStart hook 只印「等你的頁」與票;devloop 起的 agent 不觸發。保留:測試介面(`testiface.py`、`adapter-unittest.py`,
   以及它們用到的 `status.py`、`event.py`)、`project_config.py`、`memory/model/`(新票庫的模型記憶從這裡匯入)。
4. A 的舊票與舊記憶沒有搬進 A 的票庫;A 的票庫在第一次 `actl tickets init` 時建立。(推論:舊記憶大多是舊迴圈的操作細節,已不適用)

---

## D-086(2026-10-31)T 開跑前的九個問題

來源:使用者轉來 T 主線讀 A 的 main(1de150a)後的提問(讀 code 推的,未實跑),原文九題:regression 不跑 `regression` 指令、驗證者案例放哪、
瀏覽器並行、`hard_block.dirs` 沒人讀、專案規矩怎麼送到 agent、舊票、T 自己的記憶、發版失敗後重發、舊設定鍵。

主線的回答(主線判斷;A 的改動走 devloop,8 張票一輪落地,main = dfc0e96,實測只在 Linux):
1. `full` 就是 regression,要包每一層;`regression` / `select` 指令 devloop 不用。→ 六.6
2. 案例寫進負責那一區的既有模組,不一票一檔;T 的「一票一檔」lint 要拿掉。→ 六.2
3. 新增 `devloop.machine_slots` 與 `devloop.regression_exclusive`(`devloop/core/slots.py`,flock)。T 建議 `machine_slots: 2`、`regression_exclusive: true`。→ 六.7
4. `dirs` 是 D-084 Q6 的結果,刻意不讀;`actl doctor` 現在會警告。→ 七.2
5. 專案 `CLAUDE.md` 第一行告訴 agent 主線段落不是給它的,另有「每個 agent 都要守」一節;範本已改。→ 七.4
6. 舊票不匯入(同 A):挑出還要做的寫進一個需求檔,一次 `actl new --request-file`,只付一次開題成本。
7. `actl tickets lessons --layer L --name N --file F`:把一份舊記憶的每條 bullet 排進整理暫存區。
8. `actl tickets release <group>`:對同一個 sha 重跑發版;`devloop.release_timeout_seconds`(預設 3600)。
9. 舊設定鍵可以現在手動刪;`actl migrate` 只處理版本 1 → 2,不受影響。

T 自己決定、主線同意的:`devloop.remote: null`(GitHub 上的 main 由使用者手動推,要自動推再說)、發版只做 `build.sh`、
worktree 放外接碟(絕對路徑)。

---

## D-087(2026-10-31)主線的文件直接進 main

使用者原話:「ok 推」(回覆主線的提議:「主線自己的這兩份文件可以由主線直接以 fast-forward 推進 main,其他所有改動照舊走票」)

- 原因:`docs/DECISIONS.md` 在 hard_block 裡,票不能改;而 main 只由 controller 前進,主線寫的裁示與交接沒有路進 main。
- 規矩寫在 七.1 與 `CLAUDE.md`。只限這兩份;`CLAUDE.md` 這次的一行例外說明隨這條裁示一起推,之後改 `CLAUDE.md` 照舊走票。

---

## D-088(2026-11-01)記憶獨立成資料夾

使用者原話:「怪怪的 多層記憶 應該是agent control repo 裡的一部分 不該在票庫」「把A記憶 獨立在一個資料夾」
「預期別人(例如T) 會clone A 去用 但是擁有自己不票庫路徑 跟記憶路徑(初始複製A的)」;整理者這個角色:「要新增這個角色感覺還不錯」。

- 規矩在 八.6。A 票庫裡已經整理好的記憶(角色 6、模型 3、專案 1)搬進 A 的 `memory/`,取代舊卡片(舊卡片在 git 歷史裡)。
- 整理者(consolidator)本來就是 devloop 的角色:`memory_keeper.py` 在暫存區滿 5 條、最舊滿 3 天時叫它(fable,退 opus),
  它照 `devloop/prompts/consolidator.md` 的分層契約重寫整份檔;無限 token 模式另有 consolidator_peer 審稿。這次把它寫進角色表與文件。
- 推論:記憶寫進 A 的 main 是 D-087 之外的第二個直接推進 main 的例外,只限 `memory/`。

---

## D-089(2026-11-01)票功能完成後鎖住;fixer 照票修

使用者原話:「可以 fixer 可以依據票上的內容 去做對應的修改。 但其實蠻怪的 進fixer 表示之前case 已經側過能動 。為什麼票還會被改？
可能我們票issue 到整段dag 落地之間， issue 驗證者 跟worker 過了一次 的時候 票要標示 功能完成， 整個 驗完之後 標記 驗證完成，
一般來說  功能完成之後就 不能改票了 要推翻舊票 的話另外開票 實作方式可能是revert 但 票上就是開新的」

1. 票合進整合分支 = **功能完成**(merged);整組驗過並落地 = **驗證完成**(landed)。
2. 功能完成之後票就鎖住:不能 revise(worker、驗證者、fixer、使用者都一樣)。要推翻就開新票,實作可以是 revert,票上是新的一張。
3. auto_fixer 可以照票上**目前**的驗收內容修程式,也可以把驗收案例改成和票一致(不能比票寬鬆),交件時列出改了哪條案例、對應哪條驗收。
4. auto_fixer 發現兩張票互相矛盾時不改票,停下來發一頁 decision,寫明矛盾在哪、建議開什麼新票。(主線提議,使用者在 D-090 前的對話同意 fixer 照票修)
- 背景(實測,T 的 #10):這次的問題不是票在合併後被改,是合併前改票(cases_wrong)後驗證者沒有重寫案例就合併了(A 的 bug,修正中)。

---

## D-090(2026-11-01)只動記憶與主線文件時,落地不重驗

使用者原話:「整理者每推一次記憶進 main,所有還沒落地的組就得多跑一次全套，為什麼會這樣？ 對於其他人來說應該就是rebase 就可以了？」
「同意 A，加進第二批一起做」

- main 在一組驗過之後前進,如果新進來的 commit 只動 `devloop.no_reverify_paths` 裡的路徑(預設 `memory/`、`docs/DECISIONS.md`、
  `docs/HANDOFF.md`),controller 自己把 main 合進整合分支,沒有衝突就直接落地,不再跑一次全套;動到別的檔或有衝突,照舊交給 auto_fixer 再驗。
- 實作:#29(g6,main = c115bda)。理由:測試不讀這些檔,重驗只是花時間(T 的全套 42 分鐘)。

---

## D-091(2026-11-06)看板改版;T 第一週回報的流程問題

使用者原話:「目前的看板不太好用 沒有filter 可以篩選票， 預設不用看已經完成的， 應該要有個tab 可以看dag 的視覺化圖片
有個tab 統計token 狀態 有個tab 可以檢測host 機器近期狀態曲線」;並轉來 T 的十項回報(T 的 docs/handoff/A-todo-2026-11-07.md,T 本機 commit fd476741,
A 讀不到原文,依使用者轉述)。

看板(使用者要求 + T 第 6–10 項):
1. 票可以篩選(狀態、組、文字);已落地與已取消的預設收起。
2. 分頁:票、DAG(圖)、token 統計、主機狀態曲線;票與組有時間軸(資料就是 history)。
3. 卡住的原因分類顯示:額度用完、等機器名額、逾時、紅燈、要你決定、環境、合併衝突。
4. 主線判斷:看板放在 portal 後面時,可以設定信任 portal 帶的使用者 email 標頭(只在看板綁 127.0.0.1、而且 email 在允許清單裡時才算);
   key 不再放在網址裡(避免留在瀏覽器歷史與 Referer);看板要能在路徑前綴(例如 /board/)底下運作。

流程(T 第 1–5 項,主線判斷):
5. 額度用完不算一輪:暫停到重置時間(讀得到就照它,讀不到就固定間隔再試),不計輪數。
6. 等機器名額的時間不算進 agent 與 issuer 的逾時。
7. 一組的票數有上限(`devloop.max_group_size`,預設 10);滿了就開下一組。
8. 使用者對卡住的組的裁示要交到 fixer 手上:`actl tickets ready g<N> --note "…"`,fixer 照它做;
   這段話也是唯一能讓 fixer 超出 D-089(只照票修案例)的授權,記成一次使用者介入。
9. fixer 改既有(非驗收)測試:只有在這組某張票明文改變了那個測試斷言的行為時才可以,交件時列出改了哪個測試、依據哪張票哪一條。
10. 每個新開的 worktree(issuer、驗證者、regression、發版、fixer)都先跑專案設定的 `devloop.worktree_setup`(例如連結 node_modules)。

---

## D-092(2026-11-06)看板用 Google 登入;要你判的事放最前面

使用者原話:「對了看板 網頁權限改成用 google 登入,  然後我找不到讓我寫裁決 跟判斷的地方，  我也無法明確找到需要我判的票」

1. 看板給人用的登入改成 Google(OpenID Connect,只認允許清單裡的 email)。key 只留給腳本;D-091 的 portal 標頭信任保留給放在 portal 後面的情況。
2. 「要你判」是看板的第一個分頁,有待判的事時預設打開,分頁標籤上有數字:每一件附上下文(為什麼停、卡住原因分類、最後的回饋、
   時間軸連結)與可以直接按的動作——票:照我的話改、再試一次、取消;組:帶著我的話重驗(`ready g<N> --note`)、取消這組;
   環境頁:環境修好了、重跑。寫的話記在票或組的歷史上,署名是登入的 email。
3. 主線判斷:看板上寫的裁決只作用在那一張票或那一組;要變成全專案的規矩,仍由主線寫進 DECISIONS。
- 實測(讀 code):原本的裁決表單只在有 key、而且是單張票的決策頁才出現;T 跑唯讀模式所以看不到,組的決策頁從來沒有表單。


---

## D-093(2026-11-07)看板不做使用者登入

使用者原話:「Google 登入 這個不需要你做， 你交的網頁不要包含使用者登入」

1. 撤回 D-092 第 1 點:看板不做 Google 登入,也不做任何使用者登入(沒有 /login、/logout、session cookie、`board.google`)。
2. 進看板的方式維持現狀:key(`X-Board-Key` 標頭,或 key 換來的 cookie,不出現在網址)與 D-091 的 portal 信任標頭
   (登入由 portal 負責)。主線判斷保留信任標頭:它不是看板自己的登入;使用者說過「OAuth 用戶 現在是已經可以用的了」,主線推論指的是 portal。
3. 「要你判」卡片上的動作署名:有 portal 信任標頭的使用者就用那個 email,否則記 `user`。D-092 第 2、3 點不變。
4. 處理(實測):g11(#48 Google 登入、#49 要你判分頁、#53 卡片按鈕)在落地前整組取消,Google 登入沒有進 main。
   #48 已功能完成,依 D-089 不改票;#49、#53 不含登入另開新票,可以參考 `int/g11` 上 #49 的實作(commit 10ea9ac)。

---

## D-094(2026-11-08)票與票矛盾時，主線可以代答

使用者原話:「跟這次一樣 明顯是哪張比較合我需求的 直接決定，事後跟我說」

1. fixer 因為兩張已功能完成的票互相矛盾而發 decision 頁(D-089 第 4 點)時,主線判斷哪張**明顯**比較合使用者原本的需求,
   就直接用 `actl tickets ready g<N> --by main-session --note "…"` 代答,事後跟使用者說:哪兩張、哪裡不一致、選了哪張、為什麼。
2. `--note` 要寫明照哪張票,並限制 fixer 只改跟矛盾有關的案例、不放寬其他驗收、列出改了什麼(同 D-091 第 8、9 點)。
3. 看不出哪張明顯比較合需求、或兩邊會改變使用者看得到的行為取捨時,照舊停下來問使用者。
- 背景(實測):g15 的 #66 與 #67 對「等機器名額」那一列的文字寫法不同,主線照 #67(較細、符合「寫清楚等什麼」)代答,
  fixer 改 3 條 T66 案例後落地(0be812b)。

---

## D-095(2026-11-08)看板畫面不花 LLM

使用者原話:「確認一下 網頁的DAG 不該讓LLM 額外花力氣去處理(讓誰去票庫寫一下狀態這種可以)， 是用DAG 狀態 或是script 過程填入的狀態轉換 生出來的」

1. 看板每一個分頁(DAG、進行中、要你判、票、Token、主機)都只由程式讀資料畫出來:票庫(票、組、DAG、頁、歷史)、
   腳本在執行過程寫的紀錄(`<worktrees>/runs/live/`、cost 列、regression 結果、host 取樣)。畫面不起任何 agent、不呼叫任何模型。
2. 需要新的狀態時,由產生那個狀態的腳本(controller、issuer、regression、fixer、release、開題者的外殼)在狀態轉換時寫進去;
   不另外派 LLM 去整理或摘要狀態。
3. 看板上會花 LLM 的只有使用者自己按的動作:送需求、「照我的話改」(都走開題者),以及帶著話重驗後 fixer 的那一輪。
- 實測(讀 code,2026-11-08 a413f78):board.py 只 import 標準庫與 core 的讀取模組(inflight、host、agents.total);
  唯一起程序的地方是使用者按鈕對應的 ticket_creator.py / tickets.py。

## D-096(2026-11-24)主線可以直接改相依圖

使用者原話:「票的內容只有開題者能寫沒錯， 但我覺得主現在看過票的內容之後也應該有權限可以去改動dag,你覺得呢？」;
主線提出條件後，使用者:「OK 照這樣開票」。

1. 相依圖(`depends_on`、票所屬的組，以及由此決定的組的順序)是排程，不是規格。「票的內容只有開題者能寫」不變:目標、驗收、
   測試計畫等欄位仍只有開題者那條路能寫。
2. 主線看過票之後，可以用 `actl dag` 直接加或拿掉相依、把票換組，不必經過開題者。只給主線用(CLI),看板不開放。
3. 指令擋的事：只能動還沒開工的票(已合併或落地的票凍結，D-089);不能繞成一圈；不能移進已經開始 regression 的組;
   要拿掉 #M 的相依，而票的內容提到 #M 時拒絕，改走 `actl new --revise`,由開題者判斷。每次改動都要 `--reason`,
   記在票與組的歷史裡。
4. 組的順序由相依圖決定(B 組有票依賴 A 組的票，B 就在 A 之後;沒有相依的組才按建立順序),組號只是名稱(GitHub issue #13)。
- 推論(未實測):主線改相依圖比繞開題者省一次開題者執行(約 1–3 美元),也較快;風險在拿掉程式上必要的相依,
  由第 3 點的「票的內容提到 #M」檢查擋住大部分。

## D-097(2026-11-24)卡住的票什麼時候不擋它的組
起因:GitHub issue #16。T 的一張卡住票被放回 ready 後自成一組排到鏈尾，依賴它的票也各自散成一組，推翻了主線用 `actl dag` 排的順序。
主線問「一張票卡住時，它那一組要怎麼辦?」,使用者原話:「卡住的票如果沒有票直接依賴他 而且那個組別的其他票都已經完成 整個組別可以先開始跑驗證，
這一張卡住的票變成ungroup, 等待主線 跟user 決定要怎麼處理」。

1. 組裡有票卡住時，只有在兩件事都成立時，這組才不等它、往下跑 regression:沒有任何票直接依賴這張卡住的票;這組其他的票都已完成(合入)。
   這時卡住的票離開這組，變成不屬於任何組。
2. 其他情況(有票直接依賴它，或這組還有票沒完成),這組等這張票的決定，不關組、不把成員移出去。
3. 不屬於任何組的票，由主線與使用者決定怎麼處理(放回 ready、放進哪一組、或取消)。controller 不自動替它開新組、不排到鏈尾。
- 推論(未實測):第 2 點代表一張卡住的票可能讓它那一組和鏈上後面各組的 regression 等人回覆;卡住的票一定有頁(#113),等待會顯示在頁上。

## D-098(2026-11-24)新的實作都從最新驗證過的點往後寫
使用者轉述 T 的回報(GitHub issue #16 的後續：卡住的票重排後散成 7 組，已合入組的票搬不動、順序修不回來)後，使用者原話:
「反正我希望group 跑完驗證後 新的實作 都是基於那個點 ，後續的commit 都要先rebase 或是基於最新驗證過的點往後寫， 這是我的大原則」。

1. 一組 regression 綠、落地後的 main,就是最新驗證過的點。之後每一輪新的實作(worker、fixer 開工)都要從含有這個點的分支往後寫。
2. 組分支在 main 前進時帶入 main(現有的 follow_main);票分支在每一輪開工前，先 rebase 到它的組分支上。
3. 票換組、或卡住後再排進組時，票分支只帶自己的 commit,rebase 到新組的分支上，不帶舊組還沒驗證的 commit。
- 推論(讀程式，未實測):今天票分支已存在時會原樣沿用(core/gitx.py `worktree`),只在一輪結束合進組分支前才帶入組分支。
  所以重試或換組的票，worker 是在舊的底上寫;換組時，舊組還沒驗證的 commit 會跟著合進新組。

## D-099(2026-11-24)主線也可以直接改組的順序
起因:T 的 g63、g70、g78 的票都已合入組分支(D-089 凍結，不能搬、不能加相依),所以沒辦法把這三組排到 #320 那組後面，違反主人排的順序。
主線問要不要讓 `actl dag` 只改組的順序、不動票，使用者原話:「Ok Dag 也要允許群組順序改動」。

1. 主線可以直接指定「A 組排在 B 組後面」,或拿掉自己加過的這種指定;只改組的順序，不改票的相依與內容，所以組裡的票已合入也可以改。
2. 擋：已經開始 regression 或已結束的組(有 regression 在跑、verified、landed、cancelled)不能再改順序;不能跟票的相依或其他指定繞成一圈;
   每次要 `--reason`,記在兩組的歷史裡。只給主線用(CLI),看板不開放，同 D-096。
3. 組被排到後面時，前面的組落地後它照常帶入 main(D-098),再跑 regression。

## D-100(2026-11-26)審查報告後的行動分兩階段
起因：一份外部深度審查報告(2026-11-25,main c1d706c)。主線逐項對程式碼覆核後寫了改善計畫，使用者原話:
「把我們的行動分成兩個階段第一個階段是修掉Bug跟優化效果 第二個階段是支援那個外層」。
1. 第一階段：修掉覆核成立的 bug,並做省 token、省時間的優化。
2. 第二階段：支援外層(多專案聚合面板 Hub 及它需要的 API、registry、認證、全機共用狀態)。
3. 第二階段裡和既有裁示衝突的部分(看板的文字交給自動主線代執行 `actl dag`,與 D-096、D-099 衝突)另外裁示，不因這條而算已同意。

## D-101(2026-11-26)記憶的長短依讀它的模型調整
使用者原話:「記憶的長短請llm依據目標的模型自己做調整」。
1. 不設固定字數上限(VISION 不變);整理記憶的 LLM 要依「哪些模型會讀這份記憶」決定留多長、寫多細。
2. 整理者要拿到這個資訊：每份 role 記憶被該角色指令鏈上的哪些模型讀，每份 model 記憶被哪個模型讀。
- 取代審查報告建議的「role/model 記憶建議 4KB 以內」軟提醒，那一條不做。

## D-102(2026-11-28)第一階段照計畫做；外層只留言；多帳號不做
使用者看過主線依 T 主線回饋改的第三版改善計畫後，原話:「請設定０７：３０ 開始做以下 ：第一階段的六組,  看板或 Hub 的文字只留言、不自動執行 .多帳號這一版不做 .那 7 點不要另外 GitHub issue」。
1. 第一階段的六組(機器資源、額度與登入、省 token 與少白跑一輪、驗收老實與可靠性、跑法與提醒、先量再做與減法)照計畫開票做，從 2026-11-28 07:30(台北)開始。
2. 看板或 Hub 送來的文字只放進給主線的留言佇列，主線讀了再處理，不自動執行;看板仍不改相依圖(D-096、D-099 不變)。審查報告的 `main_runner` 不做。
3. 多 CLI 轉接器與多帳號 `accounts.json` 這一版不做。
4. T 回饋的 7 點不另開 GitHub issue;開票時在票上寫明來源(T 主線 2026-11-26 回饋)。

## D-103(2026-11-28)hard_block 加「綁版本的核准」;雲端發版失敗等第一階段後本機補發
起因:#147(regression 停下時連測試一起停)一定要寫 `os.kill`/`killpg`,命中 A 的 hard_block;stuck 頁只有 revise/cancel/retry,
沒有核准的路(實測:`ticket_issuer.py` `hard_block()` 與 README 的 stuck 頁選項)。g12、g14–g17 的發版都是雲端 tag push 403。
主線列了兩件事各三個選項，使用者原話:「1 選a 2 選C」。
1. 先開票：命中 hard_block 的 stuck 頁多一個「核准」選項;核准綁在那張票當下的 sha,記下誰、何時核准;票之後再變動就要重新核准。
   這張票落地後，主線把 #147 新增的那幾行給使用者看，由使用者核准。
2. 雲端發版失敗的組先不重跑(頁已 ack);第一階段全部落地後，使用者在本機一次 `actl tickets release gN` 補發。

## D-104(2026-11-28)A 的發版不打 tag,改寫在 commit 上
起因:雲端 session 推 tag 一律 HTTP 403(實測：手動推 `a-20261128-g24-8f2cd2c` 也 403,推 main 正常;GitHub 上沒有任何 A 的發版 tag)。
推論：雲端環境的 GitHub 權限只放行分支，不放行 tag。使用者原話:「我要純雲端處理 tag 不能用就不要打 改寫在commit上」。
1. A 的發版(`scripts/release.sh`)不再建 tag、不再推 tag。
2. 發版資訊(發版名稱、群組、票號)寫在落地進 main 的那個 commit 的訊息上，用 `git log` 就查得到。
   主線的做法(推論，非使用者原話):寫進 controller 本來就會在驗證過的 sha 上加的 code map commit;code map 沒變、沒有這個 commit 時，加一個只有訊息、不改檔案的 commit。
3. 推 main 本來就能在雲端做，所以純雲端就能完成發版;D-103 第 2 點「本機補發」作廢，雲端已建、沒推上的 tag 不補推。

## D-105(2026-11-28)T 的新 issue 全做(推翻 D-102 第 3 點);多 A 的外層管理先不做
起因:T 開了 #18–#23。主線核對後:#20、#23 已由第一階段做完(已關);#18、#19、#21、#22 還沒做，其中多帳號輪流、自動換帳號、
agy/API key 轉接器與 D-102 第 3 點「多 CLI 轉接器與多帳號這一版不做」衝突。主線列了 A(守住 D-102)、B(全做)、C(先不做)。
使用者原話:「B, 做的時候記得 A 是一個通用方案 要留給T porting 的地方 介面要乾淨. 目前不做的是: 多個A 用外層東西統一管理多個主線」。
1. #18、#19、#21、#22 都開票做;D-102 第 3 點作廢(多 CLI 轉接器、多帳號輪流這一版要做)。
2. A 是通用方案:專案特有的東西(帳號名、路徑、哪些模型、門檻數字)放專案設定，不寫死在 A;A 提供乾淨的介面與文件，
   標出 T 要怎麼從自己的腳本(`rotate.sh`、`agy.sh`、`claude-api/claude`)改接到 A 的地方。
3. 不做：用外層統一管理多個 A / 多個主線(第二階段的 Hub 那一類)。
4. 轉接器範圍(使用者補充，原話:「A的轉接器 要包含  (agy Claude codex)(多帳號 多API) 要有明確的地方讓人 寫key 或是放登入黨 還有填優先度」):
   agy、Claude、codex 三種都做，每種都支援多個登入帳號與多個 API key;有一個固定、寫在文件裡的地方放 key 或登入檔(不在任何 repo 裡);
   每個帳號填優先度。主線的做法(推論):同優先度的帳號就是 #18 的輪流層，同一套機制，不另做一套。

## D-106(2026-11-29)主線問使用者之前，先檢查問題是不是在掩蓋問題
使用者原話:「主線的角色卡 把這事情加進去：問user之前看看想要問user的問題是否在嘗試掩蓋問題」。
1. 主線的角色卡就是 `CLAUDE.md`(主線契約;舊的 `memory/role/` 角色卡已在 D-085 切換時刪除)。這條規矩加進 `CLAUDE.md`。
2. 主線的解讀(推論，非使用者原話):問使用者之前先自問——這個問題是不是因為某件事壞了、卡住或主線自己做錯，
   卻用「要不要 X / 選 A 還是 B」把它包起來?是的話，先把問題本身講清楚(實測到什麼、原因推論是什麼、主線做錯了什麼),
   能自己修的先修;只有真的要使用者取捨時才問，而且問題裡要寫出那個被掩蓋的問題。
3. 使用者原話:「直接改就好」:主線直接改 `CLAUDE.md` 並推進 main(已開的 #196 取消)。

## D-107(2026-11-29)停掉 A 的 devloop 流程，主線直接把剩下的票和 issue 做完
使用者原話:「能先把Ａ的流程停掉嗎？ 直接用claude code 的流程 把所有票 跟issue做完」
1. 實測:2026-11-29 10:5x UTC 停掉 controller(`--forever`)與它起的 regression、shard;沒有 issuer 在跑。
2. 主線直接把 int/g34(fast-forward)、int/g35、int/g36 合進 main(README 衝突兩邊都留),沒走 regression gate;
   改由主線自己跑 full suite 驗證。這一次例外於「main 只由 controller 前進」。
3. 還沒做的票 #226、#227、#232 由主線(與它起的子代理)直接寫，不經 worker／驗證者。
4. 推論(非使用者原話):這是一次性的做法;要不要恢復 devloop、何時恢復，等使用者再說。
   沒有跑 `devloop.release`;agent-control 自己的發版(若有)之後再補。
5. 範圍：還開著的 issue #24–#33 都做;#3(花費用每週額度百分比)不做，使用者原話:「#3 先不要」。
6. 外部缺口清單核對後開成 issue #34–#45(清單 2、7 不成立;13 依 D-105 不做;14 是 D-083 的設計)。
   問:「#34–#45 要不要也在這一輪直接做？」使用者選「全部都做」。

## D-108(2026-11-29)記憶不設大小上限，由整理者權衡;每種記憶的範圍要寫清楚
使用者原話:「我希望不要規定記憶上限 由整理者去平衡token 使用 跟效率 跟重要度，也要注意每個記憶負責的範圍。每個記憶的定義有明確了嗎？」
1. 不設 byte 上限(主線先前提的每檔上限撤回)。整理者看讀者是誰、多常讀、每次花多少 token,自己決定每一行留不留、怎麼排。
2. 實測:層的定義(role/model/project/不收/過時)只寫在 `devloop/prompts/consolidator.md`;
   各角色記憶各自負責什麼、跟相鄰角色怎麼分，沒有寫;整理者也看不到讀者自己的 prompt。
3. 推論：檔案只長不縮，是因為整理者只在有新教訓時才跑、不知道成本、範圍外的只能丟不能搬。
4. 改在 issue #39(已改寫):寫下每個角色記憶的範圍、整理者權衡成本與重要度、沒新教訓也定期重整(可在 regression 時跑)、
   只動 memory/ 的 commit 不觸發 regression 重跑與 #227 的重啟。
7. 使用者原話:「我希望你現在這些票 不要用A的規則跑 直接用claude code 的原則去修，都修完再跑一次驗證」:
   剩下的票與 issue 不照 devloop 的票規(驗收案例格式、worker/驗證者分離、每步全套測試),直接修、寫一般單元測試;
   全部合進 main 後主線跑一次全套驗證，綠了才推 main、關 issue。

## D-109(2026-11-29)記憶不跨專案流通;角色卡寫粗不寫細;開題者只有一份角色檔
使用者原話:「開題者 應該也要是角色.md 為啥有三份？ 先不要做多專案流通，我預期 每個用a 的專案 都要維護一套本地記憶， 不影響A的內容。A的內容由A的開發者處理。 角色卡不要寫太死 太細  例如職責：worker  輸入是票 輸出是code +完成git 操作 預設走trunk base, 不過你管 ..... 後面的細節不需要 你起草新的角色卡」
1. 記憶不跨專案流通：每個專案維護自己的本地記憶(維持 D-088),不寫回 A;A 自己的記憶與 prompt 由 A 的開發者維護。回答了先前「A 的記憶要不要流回 T」:不要。
2. 角色卡只寫：職責、輸入、輸出、預設做法、不歸你管;細節不寫進角色卡。
3. 實測：開題者的 prompt 是 `devloop/prompts/creator/` 三份(01-role、02-rules、03-handin,依檔名順序串起來),另有 `reviser.md`(改票);DECISIONS 與設計文件沒找到分三份的理由。改成一份角色檔。
4. 主線起草新角色卡，給使用者看過再落地。

## D-110(2026-11-29)worker 多輪、可改壞掉的測試、不能改票;fixer 只修以前過現在壞的測試、不能改測試
使用者原話:「我修正我剛剛的說法 fixer的角色維持跟以前一樣 只會去修那一些以前已經通過 現在壞了的測試，維持多倫worker , 多輪的worker 如果確定是測試壞了 可以改測試， worker 不能改票， fixer 不能改測試」
(先前同一段對話裡的「worker 的輸入只有票 … 有錯的話開 fixer 來修」由這句取代;「worker 與驗證者一起跑、跑完各自結束」「驗證者的案例要跑很快」仍算數。)
1. worker:輸入是票(第二輪起另有上一輪的結果);多輪照舊;確定是測試本身錯了才可以改測試(含驗證者的案例),要申報;不能改票。
2. fixer:只修 regression 裡以前通過、現在壞掉的測試;不能改任何測試或驗收案例(現行 fixer prompt 允許申報後改，要收緊;認為測試錯了就交 decision)。
3. 實測：現在 worker 認為案例錯時只能交 revise 給開題者判;fixer prompt 第 44、47 行允許申報後改案例與測試(#36 用 git diff 核對申報)。

## D-111(2026-11-29)開題者沿用 creator;文件不寫測試
使用者原話:「Ok creater, 准 fixer 改某個 README 測試） 文件不應該有測試腳本。」
1. 開題者的角色檔沿用 `creator` 這個名字(不改成 opener)。
2. 文件(README、DECISIONS、HANDOFF 等 .md)不應該有測試去檢查它的內容。現有檢查 README 文字的測試要拿掉;
   開題者、驗證者、worker 的 prompt 也不再要求「文件要有測試」。

## D-112(2026-11-29)role 記憶可以放「這個角色在這個專案」的心得
問：role 層要不要只放跨專案通用的原則?A:改成「這個角色在這個專案的做法與原則」(記憶已是本地的,D-109);B:維持現狀。使用者原話:「選A」。
1. role/<角色>.md:這個角色在這個專案的做法與原則，只有該角色讀。
2. project.md:只留所有角色都要知道的設計理由與不變量。
3. 落地時整合者規則(consolidator.md)的層定義跟著改;各角色範圍改引用角色卡，不再另寫一份。

## D-113(2026-11-29)每個指令都要寫 --model;角色只寫自己的角色、模型、專案三層記憶
使用者原話:「--model 強制要寫 是不是就好了？」「喔不對 角色只能寫自己的角色 +模型+專案」
1. 設定檢查要求每個 agent 指令都有 `--model`(帳號條目要有 `model`);沒有就拒絕，不再用 adapter 名稱當模型名。
2. 實測：教訓的 `layer` 為 role/model/project,`role` 一律是交件者自己的角色檔，`model` 是它實際跑的模型(`memory.target_of`)。
   這正是使用者要的，不改。

## D-114(2026-11-30)專案階段 devloop.phase:explore / iterate / stable;README 講價值、連到給 agent 的導入指南
使用者原話:「我希望要有一個設定是在描述這個專案是在需求探索期 快速迭代期 穩定運行期 。需求探索的期間只有主線+開題者+工作者+dag , 目的是為了記住使用者說的話 然後相信工作者會好好的把工作完成，快速疊代期間 多加上驗證者 fixer regression 記憶整理者 就是現在他平常運作的樣子， 穩定期 我還不知道該怎麼樣 但感覺要有一些讓人家更心安更可控的軟體機制，最後這個部分給你想」;
對主線的提案回「以上餐點都同意」;另:「Readme 的目的是為了讓別人 人類跟 agent ,了解這個專案的價值，quick start guide for agent 在readme 有連結」。
1. explore:主線、開題者、worker、DAG;worker 做完直接合進 main;不跑驗證者、fixer、regression、整理者(教訓照收、先不整理);hard_block 照擋;發版預設暫停(手動 `actl tickets release gN`)。
2. iterate:現在的完整流程。
3. stable:iterate 再加：每張票覆核、每組落地前要使用者點頭(regression 綠後發頁,`tickets ready gN` 才合)、
   發版 staging→健康檢查→prod 並自動退回、沙盒預設 auto、偶發測試自動開修正票並擋落地、每日花費上限。
4. 不分階段都不放寬:hard_block、main 只由 controller 前進、網頁文字是資料。
5. 切換:`actl phase set explore|iterate|stable --reason "…"`,記進 DECISIONS,controller 下一個 tick 生效;切換前已合入的票不補案例。
6. 已有的 `devloop.unlimited_tokens`(兩模型討論式記憶整理)照舊。
7. README 改寫成給人與 agent 看的「這個專案的價值」,並連到給 agent 的 quick start / 導入指南(半路導入的專案也適用)。

## D-115(2026-12-01)外部 review 24 項照主線建議處理;防測試膨脹的規矩只寫進驗證者
使用者原話:「都照建議處理，24 的內容看起來ok但 是不是只要加到驗證者那邊就好了」
1. 實測核對:24 項中大多成立，有幾項比 review 說的窄;沒有一項不成立。正確性(1、2、3、4、5、12、14、15、17、18、19、21)、
   省成本(7、8、9、10、11、13)、清理(16、20、22、23)全部直接改(D-107 的方式)。
2. 第 6 項:CODE-MAP.md 移出 git,改成每個 agent 啟動前就地產生到 run_dir/code-map.md,所有角色都讀得到。
3. 第 24 項：不再新建 `*_units.py`、不用 `.__new__`+mock 內部呼叫的測試、每張票淨增測試軟上限 400 行，
   這些規矩只寫進驗證者的 prompt(不放進 CLAUDE.md);現有 `*_units.py` 併回同名整合測試檔。
4. A 範本 `memory/role/worker.md`、`fixer.md` 裡跟 D-110 矛盾的舊規則由主線直接刪(D-109:範本由 A 開發者維護)。

## D-116(2026-12-01)所有角色平常共用一套 agent 設定;特別指定的角色才用自己那套
使用者原話:「所有腳色的 模型現在是share 同一個config 嗎?  我希望他們平常是share, 如果特別指令才會用另一套優先權config」;
主線問「內建的各角色差異要怎麼處理」,使用者選「共用帳號，角色只調檔位」。
1. 實測：目前沒有共用，每個角色在 `devloop.agents.<role>` 各有一條 chain,沒寫的就用 A 內建、按角色分開的預設(D-084)。
2. 新的做法:`devloop.agents.default` 是一套共用的 chain(帳號、優先權、模型),所有角色平常都用它。
   某個角色在 `devloop.agents.<role>` 特別寫了 chain,才改用自己那套。
3. 角色只保留小設定：思考檔位(effort),以及簡單票改用的模型(worker_simple/verifier_simple 的模型)。
   整理者不再內建用 fable;要用的話在 `devloop.agents.consolidator` 特別指定。

## D-117(2026-12-01)每個角色都可以開多個子代理，大量簡單工作交給低一階的模型
使用者原話:「所有的腳色的prompt 都要加上 允許開多sub agent, 大量的簡單工作(搜尋 之類的) 請用低一階的模型」
1. 預設對所有角色開啟(原本的 `devloop.delegate_reading` 只對清單上的角色開;設成 [] 可以關掉)。
2. 低一階：依這次實際跑的模型，照 `devloop.model_tiers`(預設 fable → opus → sonnet → haiku,最低階維持不變)往下一階;
   若明確設了 `devloop.delegate_model`,以它為準。
3. ~~只有 claude 指令能開子代理~~(主線說錯了)。使用者更正原話:「codex 和 agy 都可以開 子代理 但名稱不一樣,  你用通用名詞寫就好」:
   這行 prompt 用通用名詞寫，所有 CLI 都加。只有 claude 另外自動加上子代理工具和模型環境變數;codex、agy 的對應參數主線沒查證，不加，只靠 prompt 指示。

## D-118(2026-12-01)worker 的 unit test 與驗證者的 functional test 分開;unit test 合併前就要跑綠
使用者原話:「worker 寫的 unit test 跟 驗證者寫的 真正functional test 應該要切開 吧? worker 寫的 unit test 在他提交前就該跑過 unit test 跟 functional test 會進 group regression」
(同一句裡的「unit test 不參與發版regression」,使用者後來說:「我搞錯了 我說的發版 regression 不要管他」。)
1. 實測：合併前 issuer 只跑驗證者的驗收案例(`run_cases`);worker 自己的測試只靠它自己回報，壞掉的要等 group regression 才會紅,
   再交給不准改測試的 fixer 就會卡住(#51 g132)。
2. 分開：驗證者的驗收案例(帶票號標記的類別)是 functional test;票的分支新增或修改、不帶標記的測試是 worker 的 unit test,兩者放不同檔案。
3. issuer 合併前也跑這張票新增或修改的 unit test,紅了就退回 worker,跟驗收案例沒過一樣處理。
4. group regression 照舊兩種都跑。

## D-119(2026-12-01)每次派角色前先查哪些帳號能用(issue #53)
使用者原話(T 轉述，見 #53):「我希望的是 每次發腳色之前 都會去檢查能用的有那些」;「這個要 A 改，T 這邊做不到」。
1. 實測(T 的回報):冷卻記錄裡的 `until` 過時了，週額度已經恢復，但輪替指令還是被停好幾天，每個角色都掉到 Claude 訂閱。
2. 新增 `devloop.availability`:由專案提供一個指令，以 A 定義的 JSON 格式輸出哪些帳號、成員、指令能用(A 不寫死任何服務)。
   每次派角色前跑一次，快取約 5 分鐘;回報能用的，就把它的冷卻記錄刪掉、拿去試。
3. 沒設定時照舊，但輪替指令的冷卻改成停到所有成員裡最早恢復的那個時間。
4. 讀額度要用的 key 由專案的指令自己處理;controller 能不能用那把 key,由專案的使用者決定。

## D-120(2026-12-01)test_issuer 洩漏 SIGTERM 忽略設定的修正，直接改、不開票
使用者原話:「直接改 你合進去八」
1. 實測:`test_issuer` 的 `run_go` 在測試程序內呼叫 `ticket_issuer._go()` 並拋 `Interrupted`,`_outcome` 把 SIGTERM/SIGINT 設成 SIG_IGN 後沒有還原;
   之後同一輪起的子程序繼承 SIG_IGN,bash 無法 trap 啟動時已被忽略的訊號，所以 T207 的 trap 不跑、`TimeoutGraceUnits` 也紅。
2. 只改測試:`run_go` 先記下兩個訊號的處理方式，測試結束還原。`ticket_issuer.py` 不改(真的 issuer 接著就結束，忽略是對的)。
3. 依使用者原話，這次不開票、不經 controller(一次性例外)。實測：修正 commit `dab6dcc` 在主線推之前已經由 merge `9f06122` 進了 main;主線只推這則記錄。

## D-121(2026-12-02)開源：對外名稱 KeepDAG,repo 改名 keepdag
使用者原話(貼上的開源計畫):「GitHub Repo Settings → Rename `agent-control` → `keepdag`」;「保留 `bin/actl` 與內部模組名，不做破壞相容的改名」。
1. 對外名稱 KeepDAG,GitHub repo 改名 `keepdag`;CLI 仍是 `bin/actl`,內部模組名、`~/.agent-control/` 帳號庫路徑、`AC_*` 環境變數都不改。
2. README 分兩份:`README.md`(英文)與 `README.zh-TW.md`(中文，原內容),互相連結;stable 期還沒做的五項標「規劃中」(#48)。
3. 授權 MIT(`LICENSE`,2026 sai99claw)。
4. 看板截圖之後補:`docs/assets/board.png`,README 裡的圖先註解掉。
5. A 自己的 `board/config.json` 拿掉 `delegate_reading`、`delegate_model`,改用 D-117 的預設(全部角色、低一階)。
6. 推論：舊網址 `github.com/sai99claw/agent-control` 由 GitHub 轉址;T 的 `../agent-control` 資料夾與 launchd 路徑不受影響。

## D-122(2026-12-02)issue #54–#56:agy 解鎖 keychain、回到 ready 的票自動開組、發版依賴走 worktree_setup
使用者原話:「看新issue 解他」
1. #54(實測：舊 wrapper 有、A 的 agy adapter 沒有):macOS 上啟動 agy 前，若帳號資料夾有 `Library/Keychains/login.keychain-db`,
   以 HOME=帳號資料夾跑 `security unlock-keychain -p ""`;只試空密碼，失敗一律忽略、不印。
2. #55(實測：單一成員的組關掉後 retry,票變成 ready 但 `group: null`,controller 永遠不派):
   retry、使用者 revise 後回到 ready、`tickets ready`、`tickets approve` 這幾條把票放回 ready 的路，若票已沒有開著的組，
   就用開題者同一個函式(`pool.new_group`)開一個只有它的新組，排在鏈尾(等同自動做 `actl dag move N --to new`)。
   這改了 D-097 第 3 點的一部分:controller 仍不自己重新分組;但「放回 ready」這個主線/使用者的動作，現在連帶給它一個組。
   組序會成環時不開組，票留在無組狀態，`tickets list` 標「waits for: actl dag move」。
3. #56(推論，由程式碼核對):發版不是在 main checkout 跑，而是在新建的 `release-<group>` worktree,
   跑發版指令前已先跑 `devloop.worktree_setup`;所以缺套件是專案的 worktree_setup 沒依該 checkout 的 lockfile 安裝。
   不加新設定;改成把 worktree_setup 的輸出寫進發版 log(失敗時頁上看得到),文件寫明依賴安裝放在 worktree_setup。
   發版失敗後的自動重跑不改:setup 失敗本來就不重跑;發版指令 rc 1 才開修正票並重跑一次。

## D-123(2026-12-03)舊測試卡住 group regression 的三個對策(issue #58)
使用者原話:「開題者先搜舊測試。票要改順序、格式、名稱、數量這類行為時，先找出檢查舊值的測試，列進票裡，允許這張票一起改。」
「修正者可以照票改測試。如果同組某張票的驗收條件明文改了某個行為，修正者就可以把對應的舊測試改過去，不必停下來問;其他測試照樣不准動。」
「worker 交件前多跑一點。把有用到被改字串或函式的測試檔都先跑一遍快速層。」「都要做」
1. 實測(T 的回報):一天內 g143、g144 在 group regression 紅了五次，都是別的檔案的舊測試還在檢查票故意改掉的行為;
   fixer 不准改測試(D-110),每次都要決策頁、補測試票、再跑一次 regression,產品程式每次都是對的。
2. 開題者：票改變順序、格式、名稱、數量這類可觀察行為時，先 grep 檢查舊值的測試，列進票的 `updates_tests` 欄位(引用哪一條驗收條件),
   worker 可以直接改這些測試。
3. 修正者：舊測試若被同組某張票的驗收條件明文改掉(列在該票的 `updates_tests`,或由修正者交件時在 `test_updates` 聲明票號與驗收條件),可以改;
   驗證者的驗收案例檔、刪測試、跳過測試仍然不准，其他測試照 D-110 不准動。每次這樣改都記事件並列在頁上。
   這修改了 D-110。
4. worker 交件後、合併前,issuer 從票的改動抓出改到的函式名稱與被改掉的舊字串，對引用它們的其他測試檔跑一次快速層
   (`devloop.affected_tests` 檔數上限，預設 30,0 關閉);在 base 上本來就紅的不算，其餘紅的退回 worker,算一輪。
5. (2026-12-03,issue #59)實測:第 4 點的檢查在共用檔案上選到整套瀏覽器層，撞到 issuer 期限，沒跑完的被算成紅，用光 worker 回合。
   改成只當提醒：只有真的跑完且紅、在 base 上是綠的才退回;沒跑完、沒跑到、超時、測不出結果都不算，留給 group regression。
   自己的時間上限 `devloop.affected_tests_seconds`(預設 300 秒，並留合併的時間);檔數上限預設改 10;
   超過 20 個測試檔都提到的字串不拿來搜;選出的 id 超過 200 就截掉。

## D-124(2026-12-03)issue #60、#61;測試 flake 一則
使用者原話:「處理新issue」
1. #61(實測：main 與組分支改了同一個測試檔的不同段落，git 自動合併後結果跟兩邊都不同，舊稽核把 main 的測試改動算成 fixer 的):
   fix round 的稽核逐一看這輪的 commit;合併 commit 只算跟每個 parent 都不同的段落(fixer 自己解的衝突或夾帶的改動),
   從 main 原樣帶進來的測試與驗收案例不算。非合併 commit 照舊全算，把 main 的改動改回去也算。fixer 在測試檔解衝突仍算改測試(照 D-123)。
2. #60:可用性檢查的列可以帶選填數字 `score`;同一個 chain 條目裡有分數的成員依分數由高到低先試，沒分數的排後面維持原輪替順序;
   條目之間的順序不變;沒結果、失敗、沒分數都照原順序。A 不寫死任何服務。
3. `test_pool_git` 的 push 退避測試在負載下常紅：它把整個 process 的 `time.sleep` 換掉，別的等鎖迴圈也被算進去。
   改成 pool 用自己的 `_backoff`,測試只換它(行為不變)。

## D-125(2026-12-03)issue #62:合併時兩邊的行原樣保留，不算 fixer 改測試
使用者原話:「處理新issue」
1. 實測:D-124 第 1 點仍把「兩邊各在同一個 tuple 尾端加一行、fixer 兩行都保留」算成 fixer 解衝突改了測試，組永遠落不了地。
2. 合併 commit 的某個檔案，只有出現「每個 parent 都沒有的新行」或「每個 parent 都有、卻被刪掉的行」才算 fixer 自己的改動;
   原樣保留兩邊(聯集)或只取一邊都不算。

## D-126(2026-12-03)工程品質 review 後的狀態機修補與小型重構
使用者原話:「最近修bug 常常留漏洞 請review 工程品質 function 獨立性是否完整? 需要小型重構嗎?」;
「確認一下 目前的控制程式 有幾種顯性 隱性 狀態機? ，他們的重要的狀態轉換是否都有正常處理」;「ok 做」
1. 推論(獨立審查):連續的後續 bug(#57→B5、#59→#58、#61→#62)同一個根因：同一條規則在多處各自判斷，測試多用假環境。
2. 實測(審查重現)/推論(讀程式):狀態機顯性 9、隱性 14;缺口 F1 取消 merged 票仍會落地、F2 issuer 在合併與寫 merged 之間被停會變回 ready、
   F6 派工與 dag move 競爭讓票同時在兩組、F4 main checkout 有改動時 `--forever` 仍結束並每次重啟發頁、F3 狀態與頁分兩次 commit。
3. 做法：每項先寫在現行程式上會紅的測試再改;狀態機缺口 F1–F4、F6 一批;重構三項：
   「這一輪改了什麼」只算一次(core/cases.py)、測試結果分類與時間預算統一(case/unit/affected/base)、
   「哪些類別能當測試」改問測試介面。之後 F5(pid 重用)、F7(清理)、id 重疊與案例判斷統一。
4. 實作時的選擇(實測：全套 2684 過):
   - F3 改成「狀態與頁同一個 pool commit」(`core.pool.page_in`),不採每輪補發，因為補發的頁會失去選項與 hard_block 細節。
   - 驗收案例或單元測試因期限沒跑完：退回 worker 但算免費回合(`unfinished`),票不合併;上限 2×max_rounds。
     代價：程式真的卡住時會多試幾輪。
   - 「哪些類別能當測試」改由測試介面的 `loadable` 指令回答(unittest 內建),沒有回答才用原本的 AST 推測。
5. 複查(獨立審查者)後再修(實測：全套 2700 過):沒有測試的 id 或 setUpModule 停下算紅，只有被期限截斷才算沒跑完;
   寫 merged 失敗時改記 merged,取消/重試的拒絕統一成一個函式;卡住頁組不出來時發簡單頁;
   驗收案例/單元測試沒時間跑直接記逾時(只在預算為 None 時，等 exclusive 的時間不算);
   `loadable` 的回答要是 id 清單，且在測試 slot 與預算內問;組狀態一律經 `set_group_state` 檢查。
   留到之後:regression 的 id 比對、red check 沒走 classify、F5、F7。

## D-127(2026-12-04)看板 UI 改版;DAG 改成上到下、新在上
使用者原話:「套用uiuxpromax 重做看板的ui」;「Dag 圖改成 上到下的，最上面是新的下面是舊的 group 的相依性要畫出來」;
看過前後對照圖後:「Ok 效果感覺可以」
1. 實測:ui-ux-pro-max 附的搜尋腳本被權限擋下沒跑;只把它的規則與資料檔當參考資料讀，沒有執行它的程式。
2. 所有分頁共用同一套樣式(系統字型、顏色 token、深色模式、對比 ≥4.5:1、焦點框、跳到內容、44px 按鈕、手機寬不橫捲);
   狀態加符號，不只靠顏色。仍是單檔、不用 CDN。
3. DAG:由上到下是 待開、未分組、最新的組 … 最舊的組，已落地/已取消在最底;票的箭頭從被依賴的票往上指到等它的票。
   組相依畫在左側紫線，三種:`actl dag after`(粗)、組內票依賴別組的票(實線)、鏈上等前一組落地(點線)。
4. 要你判卡片底下那排按鈕和選項重複，但那是 #79 驗收要的(每張卡保留 form.act),不動。

## D-128(2026-12-04)舊名 agent-control 全面拿掉,`AC_*` 改成 `KEEPDAG_*`,不留相容
使用者原話:「agent-control 這個就名稱不該在任何地方出現才對」;問「AC_* 環境變數也要改名嗎」時選「改成 KEEPDAG_*，不留相容」。
1. 實測(改名前):`agent-control` 字面 42 個檔、235 處(含 `~/.agent-control/`);`AC_*` 約 30 個變數、約 1,000 處。
2. 做法：程式與文件一律用 KeepDAG / `~/.keepdag/` / `KEEPDAG_*`;唯一留舊名的是把 `~/.agent-control/` 搬到 `~/.keepdag/` 的那段。
   git 歷史不改寫;DECISIONS 裡使用者原話照錄。
3. 代價(推論):T 的測試 adapter、launchd 設定、CLAUDE.md 的 `../agent-control` 必須跟 A 的更新同一步改，否則 regression 變 unmeasured。
4. 時機：等 CI、文件、init 精靈三項合入後才改，免得互相衝突。

## D-129(2026-12-05)issue #63:兩邊都改了同一個數字，合併成「基準 + 兩邊的增量」不算修正者改測試
使用者原話:「是不是有新issue?」
1. 實測:g153 合併 main 時，兩邊都把 `len(server.ROUTES)` 從 108 改成 109,修正者寫成 110(正確);D-125 只認原樣保留，所以判成修正者改測試，組永遠落不了地。
2. 規則(`core/cases.RoundChange._summed`):兩個 parent 的合併裡，一行把整數遮掉後的形狀在 base、兩邊各只有一行，
   每個數字都等於 我方 + 對方 − 基準，且至少一個數字兩邊都改過 → 這行與兩邊被它取代的舊行都不算修正者的。其餘照舊擋。
3. 沒做:修正者在合併以外的 commit 改這個數字仍會被擋(一般 commit 改測試一律算);issue 提的「主線核准被擋的回合」沒做，那等於開修正者改測試的口子，要使用者決定。

## D-130(2026-12-05)issue #64、#65:合併前的單元測試關卡不再把別人的紅與截止時間算到票頭上
使用者原話:「新issue 處理一下」
1. #64 實測(T 回報):g158 前兩張票把 3 個測試弄紅後合入,#662 被算紅 4 輪卡住。做法:worker 單元測試紅時，紅的 id 在票的起點
   (int/gN)重跑;同樣方式也紅的不算這張票(新測試起點沒有，照算)。每組每批新的起點紅測試發一頁 decision(`base_red`),不是每張票一頁。
   驗收案例關卡不變(red check 本來就要求案例在起點紅)。代價：每次單元測試紅多一次起點重跑。
2. #65 實測(T 回報):adapter 在時限前自己停下，沒開始的層記成 error,被算「3 real red」。做法:`testrun.cut_margin`
   = min(180 秒, 時限 1/10) 內結束的 run 算被截斷;「not started / stopped at the deadline」訊息認得;時限改用 testiface 實際執行的那個。
   這種回合是 `unfinished` 免費回合(上限 2×max_rounds),頁寫 timeout。專案 adapter 應把沒跑完的列標 `finished: false`。

## D-131(2026-12-05)issue #66:`devloop.groups_in_parallel`
使用者原話:「新issue 處理一下」(issue 由使用者的 T 主線代為提出)
1. 預設 true(現行行為)。false:鏈上排在前面的組全部落地或取消後，後面的組才派票;每次派工重讀設定。已在跑的票不停。
2. 照 issue 字面「落地或取消」:卡住的組也擋後面所有組(推論：卡住的票重試後還可能合入，會帶回跨組衝突)。使用者要放寬再改。

## D-132(2026-12-05)issue #67、#63:合併 main 交給 merger 角色，程式稽核數字只能是加總或平移
使用者原話:「新issue 處理一下」(#67 由使用者的 T 主線代為提出)
1. 實測:g153 在 a0c390f 後仍被擋;本機用 T 的真實測試檔重建，規則有對上，真正原因從這邊看不到(拒絕訊息沒說是哪幾行)。
2. 做法:int/gN 缺 main 時先由程式合併;乾淨就直接 commit;有衝突交給新角色 `merger`,只能改衝突區塊。
   稽核(`core/merging.py`):區塊外必須等於 git 自己的合併結果;區塊內每行要來自某一邊，數字只能是 我方+對方−基準，
   或(一邊新增的說明)照另一邊計數器的增量平移;兩邊做了同樣修改的行只能保持或改成兩邊增量的和。
   乾淨合併若有測試檔裡兩邊同樣改過的數字行，不直接 commit,交給 merger 判斷要不要加總(g153 的情況)。
3. 擋兩次或 merger 判定語意衝突 → 發頁給主線(`audience: "main"`,不推播、不提醒使用者)。修正者不再被叫去合併 main,
   測試稽核只看它自己的一般 commit;拒絕訊息列出被算進去的行與來源 commit。
4. 主線審查時退回一次(實測：第一版區塊內接受任何數字變體，能把測試的 5 改成 6),收緊後才合入。

## D-133(2026-12-05)issue #70、#68、#69:一組只一個 fixer;等額度的那輪不算;branch 已修好可直接送回 regression
使用者原話:「等這些完成 你自己去通知T那邊更新 然後請他繼續工作」(#68–#73 由使用者的 T 主線代為提出並轉交)
1. 實測(T 回報):g153 有三個 `auto_fixer` 同時醒來、在同一個 worktree 跑 agent;重啟 controller 把一輪從沒起過 agent 的 r2 變成用掉的一輪;
   主線自己修好 int/g153 後，`ready` 拒絕 fixing 的組。
2. 做法:每組一把 flock(`<worktrees>/locks/fixer-<gid>.lock`),fixer 從頭拿到尾;controller 起 fixer 時給一個 claim,fixer 在起 agent 前、
   等額度/登入的每次 poll 都確認「組是 fixing、輪次相符、claim 是我的」,不是就 exit 5(不寫 pool、不起 agent)。
   不靠掃程序、不用名稱比對殺程序(CLAUDE.md 重啟規則不變)。
3. 這些情況那一輪不算(fix_round 退一):exit 5(讓位)、exit 6(branch 已超過量測的 sha,直接回 regression)、
   fixer 在等額度時結束且 branch 還在這輪起點(同一輪號重來，不暫停、不發頁)。這推翻 #32 舊測試「SIGTERM 等待中那輪算數」的預期。
4. `actl tickets ready gN` 也接受 fixing 的組(或等開下一輪的 pr 組),條件：branch 是量測 sha 的後代且不相等、fixer 的 agent 沒在跑。
   通過後該輪不算、回 regression,fix 輪數不歸零(那輪沒算;D-050 輪數跨重啟不歸零)。agent 正在跑時拒絕(預設的安全做法)。
5. 等額度的 fixer 每個 poll 重新探帳號鏈，鏈上有帳號解除(login-ok、probe、no-credit 到期)就提早醒來、從鏈首重來。
6. 推論(未實測):#68 的根因可能是 macOS 上 `boot_id` 變動讓 stamp 被判死;鎖的接管不依賴 stamp,regression/release job 的同類風險另開票。
   升級前起的舊版 fixer 不拿鎖，新 controller 管不到，要手動停一次。

## D-134(2026-12-05)issue #71:agent 不准整份讀大檔，工具輸出設上限(預設開)
使用者原話：同 D-133。
1. 實測(T 回報):307 次 claude run 只用了 2 次 subagent;一個 `sed` 印 78 KB、一次整份 Read 28 KB,之後每輪都帶著。
2. 做法:claude run 的 `--settings` 加 PreToolUse hook(`devloop/hooks/large_read.py`):不帶範圍的 Read、單純的 `cat`,檔案超過
   `devloop.large_read_bytes`(預設 20000)就擋，理由附 `grep -n` 讀區段的做法與 DELEGATE_LINE;subagent 內不擋;擋的紀錄寫 `agent-<n>.hook.jsonl`。
   `devloop.bash_max_output`(預設 15000)→ claude 的 `BASH_MAX_OUTPUT_LENGTH`,codex 的 `tool_output_token_limit`(字元數 ÷ 4);agy 沒有對應設定，doctor 會說。
3. 預設就開，改變所有專案的行為:issue 明確要求(20 KB、15000)。null 或 0 關閉。
4. 推論(未實測):codex 的換算可能比 codex 自己的預設緊(codex 預設值沒查到);效果要看 #73 的指標。

## D-135(2026-12-05)issue #73:一張票 = 使用者看得到的一件事;一次需求超過 10 張要寫理由;記每個需求的 token
使用者原話：同 D-133。
1. 實測(T 回報):一個需求開了 34 張票;8 天裡開題、驗證、審查佔約六成 token。
2. 做法：開題者規則改成「先合併再拆」:同一需求、同一畫面、能一起驗的放一張;只有能單獨落地且本身大，或 DAG 需要時才拆。
   `devloop.max_tickets_per_request`(預設 10,null 關閉):超過就要 `split_reason`,沒有就退回一次，理由印在 created 頁。
3. 每張票記 `request_id`(只有開題路徑寫);每次 run 的 cost 記 `turns`、`peak_context_tokens`、`top_tool_results`(CLI 沒給就是 null,不猜)。
   `actl tickets usage`、`api/usage` 的 `breakdown`、看板 Token 分頁：每個需求、每張落地票、每個角色的 token,每次 run 的輪數與峰值 context。
4. 群組層級的 merger/fixer/regression 花費歸在 `outside_requests`,不平攤到票上(平攤的方法本身是推論)。

## D-136(2026-12-05)issue #72:測試 helper 進 code map,專案測試指南進 prompt
使用者原話：同 D-133。
1. 實測(T 回報):verifier 每張票都整份讀 28 KB 的 harness 檔，只為了知道函式簽名。
2. 做法:`tests.helpers`(路徑或 glob):這些檔在 code map 尾端列出公開函式、class、方法的簽名與 docstring 第一行(即使在 test root 裡);
   每檔 40 項、整段 12000 字元。`tests.guide`(repo 內的檔):放進 verifier 與 worker 的 prompt,8000 字元截斷。
   內容屬於專案,KeepDAG 只讀檔;doctor 檢查兩個 key。驗證者獨立出題的規則不變。

## D-137(2026-12-06)issue #74:merge main 的關卡改成「位置對 + 各票自己的測試過」,取代 D-132 的逐行稽核
使用者原話(T 主線轉述在 #74 的留言):「合併的 agent 他要把分枝遺照正確的位置+ 跑過該票各自的測試 才能提交去跑regression」
1. 實測(T 回報):兩邊都加了 migration `_V51`,主線用 `ready --note` 給了完整裁示(改成 `_V52`、改版本常數與三個測試、改兩個路由計數);
   merger 都照做了，但 D-132 的稽核因為改動在衝突區塊外而拒絕;頁面建議的路走不通，主線只好手動驗那個被拒的合併、把分支指過去。
2. 新關卡(`core/mergegate.py`、`core/merging.check`),全過才送 regression:
   (1) 只有一個 merge commit,parents 正好是 [group head, main](「位置對」);(2) merger 碰過的檔沒有衝突標記;
   (3) merger 自己寫的行沒碰 `hard_block`(新的保護，碰到發頁給主線);(4) 組內每張已合併的票，它的 `cases.run` 與 `unit_ids`
   在合併結果上都過，合併前就紅的不算(#64 的 `red_before(same=True)`);(5) 測試要有結論(env、unmeasured、全沒跑完都不算過)。
3. merger 可以、也應該在區塊外做必要的改動(重新編號、版本常數、計數);D-132 的逐行稽核(區塊外等於 git、區塊內每行來自一邊、
   數字只能加總或平移)改成只記在合併事件的 `findings`,不再拒絕。兩邊各改同一行為、無法合成時仍交 `semantic`。
4. gate 紅 → 被拒的合併存 `refs/devloop/refused/<gid>-<label>-merge<n>`,分支退回，帶著哪張票、哪個測試、訊息最後一行再給 merger 一次;
   再紅、沒結論、或碰 hard_block → 發頁給主線(`audience: "main"`),寫出 kept ref 與 `git update-ref` + `actl tickets ready gN` 的做法。
5. `devloop.merge_tests_clean`(預設 true):git 乾淨合併也要過同一道測試;main_moved 那輪乾淨合併且綠，fixer exit 7,不算 fix 輪數。
   例外(推論的取捨，未實測):平行模式的 open 組跟 main、只改 `no_reverify_paths` 的合併不經過測試(吞吐量)。
6. 已知缺口(推論):merger 改測試檔現在只記 findings,理論上能把測試改鬆來過這道關卡;後面的 group regression 仍跑全套。
   舊票沒有 `unit_ids` 時改讀 `runs/<id>/unit/result.json`,那份也不在就只跑 cases。

## D-138(2026-12-06)issue #75:依序模式下，組輪到時先合 main 再開票
使用者原話：無(由使用者的 T 主線代為提出;直接模式 D-107)
1. 實測(T 回報):`groups_in_parallel: false` 時 int/g155 在平行時期就建好，輪到時缺 g153、g154;票都在舊基底上做完，到 regression 才合 main 撞衝突。
2. 做法(`controller/dispatch.merge_first`):輪到的組分支缺 main、沒有成員在跑、有 ready 成員時，先起 `merge` 這種 group job(同 D-137 的關卡),
   合好才開票;發了頁就設 `merge_wait` 擋住這組，`actl tickets ready gN --note` 清掉後下一個 tick 重合。平行模式不變(分支在第一張票開始時從當下的 main 建)。

## D-139(2026-12-06)issue #76:測試的執行限制以主線 checkout 的 board/config.json 為準
使用者原話：無(由使用者的 T 主線代為提出;直接模式 D-107)
1. 查證(實測 code):KeepDAG 的 `tests.*` 本來就全從 `KEEPDAG_ROOT/board/config.json`(主線 checkout)讀,testiface 把時限用 `KEEPDAG_TEST_TIMEOUT` 傳給 adapter;
   issuer 卻用自己起動時讀到的值判斷。T 那次 1800 s 的確切來源從這邊看不到(推論:T 的舊 adapter 自己讀 worktree 的設定，或 controller 未重讀)。
2. 做法:`enforced()` 每次重讀主線設定;`docs/CONFIG.md` 把 `tests.*` 分成執行類(時限、平行度、fail-fast…)與描述類，都以主線為準;
   被測的樹帶不同的執行類值時，測試 log 多一行「the project's board/config.json … is in force」;`actl doctor` 每個 open 組的分支設定和主線不同時印一列 info。
3. T 的 adapter 若自己讀設定，要改讀 `KEEPDAG_TEST_TIMEOUT` 或主線 checkout 的檔。

## D-140(2026-12-06)issue #77、#78:沒跑完的那輪接著跑;同一個時限連兩輪截斷就發頁;不計時
使用者原話：無(由使用者的 T 主線代為提出;直接模式 D-107)
1. 實測(T 回報):#638 連 5 輪在同一個時限、同一處停下，每輪從頭跑，約 2.5 小時;最後用光 issuer 的 10800 s,stuck 文字像是 worker 太慢。
2. 接著跑(`ticket_issuer.carried_over`):上一輪是免費 `unfinished` 時，cases 與 unit 關卡沿用上一輪通過的 id(記下輪次與 sha),只跑其餘的;
   從那個 sha 到現在改過的檔用 `select` 與 affected 的 token 比對，涵蓋到的 id 重跑;對不出來(二進位、CSS、select 失敗)就整批重跑。判定仍涵蓋整個選取。
   group regression 從不接續(main 前進前的最後保底)。adapter 要把沒跑完的列標 `finished: false`(D-130 已要求)。
3. `devloop.max_unfinished_rounds`(預設 2,null 關):同一關卡、同一個時限(名稱與秒數)連續這麼多輪截斷 → stuck timeout 一頁，
   列出每輪跑了幾個、花幾秒、過幾個，估整批要多久，建議 `tests.timeout_seconds.run`(估計 ×1.25,取到 5 分鐘倍數);頁上選項是調高後 retry / revise / cancel。
4. #78 選「不計時」:被測試時限截斷的免費輪，issuer 自己跑的測試時間不算進 `issuer_timeout_seconds`(像等 slot、等額度);worker 的時間照算;
   被 issuer 剩餘時間截斷的照算(不然會一輪輪浪費到逾時)。上限仍有 2×max_rounds 與第 3 點。stuck 與 agent 的時限文字寫出時間花在哪(各角色、測試、其他)。
5. 範圍外發現的既有問題(未修):`_outcome` 處理一輪中途的 `Stuck` 時沒把 `round_costs` 傳給 `stuck()`,那輪 worker 的 cost 紀錄會遺失。

## D-141(2026-12-06)issue #79:登入失敗先重探一次;帳號能用了，login/credit 頁自己關
使用者原話：無(由使用者的 T 主線代為提出;直接模式 D-107)
1. 實測(T 回報):`login-agy/c` 一分鐘後就好了;幾張 login/credit 頁在帳號恢復後還掛著，`login-ok` 回「not waiting」關不掉。
2. `devloop.login_reprobe_seconds`(預設 60,null = 照舊立刻標記):登入失敗先等(不佔 slot、不算時限),每次 run 重探一次:
   有 `devloop.availability` 且有這個帳號的 row → 照 probe;沒有 probe、probe 失敗或沒有這個帳號 → 同一個指令再跑一次當重探。
   再失敗(或 probe 說不 ok)才標記並發頁，頁上寫重探過。主線審查時退回一次(實測：第一版只有設了 probe 才重探，T 沒設)。
3. 一次寫出 hand-in 的 run 關掉它那個帳號開著的 login/credit 頁(`core/envpages.py`,含舊的 basename 頁),頁上註明自己關的;
   `actl tickets login-ok X` 在沒在等時改成關掉 X 的過期 login-/credit-/human- 頁。
4. 推論的代價：等待期間那個 issuer 收其他 agent 的結果會晚最多 60 s(不會中斷它們)。

## D-142(2026-12-06)issue #82:prompt 超過帳號收得下的大小就換下一個;merger 的測試清單只列簡稱
使用者原話：無(由使用者的 T 主線代為提出;直接模式 D-107)
1. 實測(T 回報):g158 的 merger prompt 954 KB,其中「The tests that decide your merge」945 KB(2,666 個測試方法 id、只來自 15 個模組);
   agy adapter 因為超過 122880 bytes 拒收(rc 2),被算成合併失敗,10 秒內兩次機會用完，組 stuck。
2. merger 的清單(`mergegate.listing`):每張票的 id 逐層收合成上一層(`testids.parent`,同 `ids_overlap` 的巢狀規則，不假設是 Python)到最多 12 個名稱，
   附數量;整段上限 6000 字元;完整清單寫在合併 run dir 的 `ticket-tests.json`,prompt 指過去。關卡本身照跑完整清單(D-137 不變)。
3. 每個角色啟動每個指令前(`agents.Pending._spawn_next`)量實際 prompt 的 bytes:超過那個指令的上限就不起、換鏈上的下一個(`tried` 記
   `prompt too large`),不 park、不發頁;adapter 事後的拒收句或 E2BIG 也一樣處理，並記住這次 run 的上限。上限：內建 `agy` 120 KiB,
   `devloop.prompt_limits` 可加或覆寫(null = 不限)。整條鏈都收不下 → Hand `too_large`;merge 直接發頁給主線，不跑第二次。
4. 取捨(推論):worker/fixer 等角色整條鏈都收不下時，照各自流程算一輪(沒改成直接 stuck);claude 的 "Prompt is too long" 是 API context 錯誤、
   可能在 run 中途發生，不當成拒收。

## D-143(2026-12-06)issue #81:依序模式下，做完的組排在還沒開工的組前面
使用者原話：無(由使用者的 T 主線代為提出;直接模式 D-107)
1. 實測(T 回報):`groups_in_parallel: false` 時鏈照建立順序排,g158–g160 全部 merged 卻排在沒開工的 g156、g157 後面，沒有 regression;
   T 用 `actl dag after g156 --add g158…` 繞過。
2. 做法(`core/chain.place_key`,只在依序模式):有已合入成果要驗證或落地的組(pr、fixing、verified、有 merged 成員的 stuck、帶 `queued` 又重開的 open),
   而且它傳遞地等待的組裡沒有還沒建好的 open 組 → 排最前面;彼此之間照 `queued`(第一次離開 open 的時間，之後不改)排，正在 regression 的不會被後完成的超車。
   其餘照建立順序。票依賴與 `group_after` 仍然說了算;落地條件不變。
3. 平行模式不變:issue 的規則套到平行模式會推翻 #117 驗收 4(後建的組先做完要等先建的),要不要擴大由使用者決定。
4. `actl doctor` 印鏈的順序;依序模式下 pr/fixing 組排在 open 組後面時說明原因(`group_after` 邊給 warning 附 `actl dag after X --drop Y`,票依賴給 info)。

## D-144(2026-12-06)組的定義與順序：單一直鏈，只由依賴決定
使用者原話:「順序只由依賴決定 , dag 的一個group 定義是 一群可以一起做 不會造成強烈conflict的票 , group 之間 必然是 單一直鏈, 一般config 下 group 做完跑完regression 才會把下一個group 的票發出去做 接受跑平行度不滿地等待換取穩定性， 積極平行的config 才會讓後面的group 偷跑 . 針對當前有問題狀態的專案 交給cli 原生herness 把專案先修復到 能使用devloop 的狀態 再交給devloop 執行, 不要擔心這之間損失的時間 先整理好再開工, 把這些交給fable 規劃接下來的實作 直接改用claude code 規則就好」
1. 一個組是一群可以一起做、不會造成強烈衝突的票，由開題者決定。組之間是單一直鏈，順序只來自票的相依與 `group_after`;建立時間不再是排序原則。
2. 新組建立時寫一條 `group_after` 邊接到當時的鏈尾;中間的組取消時，後面的組改等它前面的組。主線可用 `actl dag chain --set` 重排整條鏈。
3. 實測(查 code):「沒有相依的組按建立時間排」是 #117 開題者自己選的排法(票的 notes),不是使用者裁示。
4. 取代:D-096 第 4 點「沒有相依的組才按建立順序」、#117 驗收 4 的「按建立順序」說法(先做完的組等鏈上前一組仍成立，改由鏈的邊保證)、D-143。
5. 實作由主線以 Claude Code 直接做(D-107),計畫由 Fable 擬(唯讀)。

## D-145(2026-12-06)預設依序；積極平行才讓後面的組偷跑
使用者原話：同 D-144。
1. 預設依序：前一組做完、regression 綠、落地後才發下一組的票，接受平行度不滿。積極平行時後面的組可以先開工;regression 與落地仍照鏈。
2. key 改名為 `devloop.aggressive_parallel`(預設 `false`)。使用者原話(回答 key 要不要改名):「1 改成 aggressive_parallel」。
   舊 key `groups_in_parallel` 當作別名照讀，doctor 提醒改名;兩個都寫且值不同時設定檢查報錯。沒寫的專案升級後變依序。
3. 取代 #66 的 key 與預設值。

## D-146(2026-12-06)壞掉的狀態由主線修好再交給 devloop
使用者原話：同 D-144。
1. devloop 不再用啟發式繞過混亂狀態:D-143 的 `place_key` 提前與 `queued` 移除。
2. 「devloop 能跑的狀態」由 `actl doctor` 與 controller 共用一份檢查:鏈沒有環也沒有缺口;依序模式下已開工的組是鏈的前綴;有成果的組 `int/gN` 存在。
   不成立 → controller 不起新工作(跑著的跑完),發一頁 `env` 給主線，逐條寫違規與修法。從平行切回依序造成違規也一樣擋;使用者原話:「2 擋 先整理好再開工」。
3. 主線用 Claude Code 自己的工具(git、`actl dag`、`actl tickets`)修到檢查全過，再 `actl run`;不計較這段時間。

## D-147(2026-12-06)prompt 異常大就擋下，交主線處理
使用者原話:「merger 的 prompt 是 954 KB  把造成這問題的問題解掉, 出現 prompt 異常大的話 擋下, 叫主線想想怎麼辦」
1. 根因(merger 把 2,666 個測試 id 逐一列進 prompt)已在 D-142 解掉(簡稱 + 檔案)。
2. 任何角色的 prompt 超過異常門檻，或整條鏈都收不下(`too_large`):不起 agent、不算一輪、不重試，發 `decision` 頁給主線(`audience: "main"`),
   列出大小、門檻或各指令上限、最大的幾段。取代 D-142 第 4 點。

## D-148(2026-12-07)角色衝突稽核與 T 的實測：fixer 可改舊驗收案例、決定頁保留合規 commit、先跑案例再覆核
來源:Gemini Neon 的角色衝突稽核(F-01..F-19)、issue #85 #86 #80 #47、tabby_pool(T)2026-12-05..07 的實測回報；Fable 規劃，第一波 L1、L4、L6 第 0 項、L10 直接模式合入。
1. 直接模式(D-107)。使用者原話:「直接模式 (Recommended)」。
2. fixer 可以改「已落地、非本組成員」票的驗收案例(放寬 D-123 #3)。使用者原話:「我同意有條件的放寬 fixer 如果認定 是以前的測試行為不對  可以讀這批票 確認後 把有問題的測試改掉」。
   條件(主線把「確認」做成可檢查的形式;T 審過):`test_updates` 寫 `path::Case`、成員票號與該成員驗收條件的逐字引文，碼比對引文；以案例標記為單位，不是整個檔；
   成員票自己的案例、刪除、跳過、移除測試一律拒絕；每筆改寫是一個事件，列在落地頁上。另有人工路徑 `tickets ready gN --allow-test PATH[::Case]`。
3. #86:decision 交件保留合規 commit(收窄 D-115 第 1 項)。使用者原話:「保留合規 commit (Recommended)」。逐 commit 稽核：保留乾淨的前段，後面乾淨且能 cherry-pick 的也保留，
   只丟違規的;dirty tree、rejected 或沒交件仍全丟。頁上列出保留與丟掉的 commit。
4. #80 維持 D-128,不留舊變數相容，只加 doctor 警告與「result.json 不見」的提示。使用者原話:「80 照建議」。
5. 先跑驗收案例、綠了才叫覆核者(改 D-079 的覆核在前)。使用者原話:「ok 走 Fable 的 Q3 方案」。案例紅交回 worker 下一輪，不叫覆核者;單張票的案例紅永遠是 worker 的事，不交 fixer。
   (實作排在第三波 L6 第 6 項，尚未做。)
6. #3 不做，已關閉。使用者原話:「#3 關掉 不要做」。
7. 實測與推論(本次查到，非使用者裁示):
   - 實測:T 的登入誤報來自「重探」其實是讀 ai-hub 的額度分數，`usable: true` 但沒有 `state: ok` 反而被判成登入失敗；改為真的用同帳號環境呼叫一次最小指令。
   - 實測:T 的舊測試沒在 worker 那輪出現，三張票三種原因(select 對到守衛模組而非檔案本身、10 個檔上限、結構性斷言只有泛用字詞)。第一種已修，後兩種排第二波。
   - 實測:F-17(發版失敗開修正票並重跑一次)是 D-122 的刻意設計，保留;CLAUDE.md「發版失敗不重試」的寫法過時，第三波 L8 更正。

## D-149(2026-12-07)第二波：組狀態只由 controller 推、開題者要交代舊值測試、#47 根因
延續 D-148 的計畫(直接模式)。本條沒有新的使用者裁示，全是實測與實作選擇。
1. 組的狀態只由 controller 推進(L3):`merge_wait` 只在還有能開工的 ready 成員時才把組留在 open,組關閉時一起清掉並關頁;狀態不能跑(D-146)時，不前進 main、不起 fixer、不發版也不續發、不起記憶整理，收已結束的工作照舊;
   已暫停、沒有工作在跑的 `pr` 組可以 `cancel`;因 prompt 太大暫停的組，沒有 `--forever` 時不算忙。
2. 開題者的新票檢查(L5):驗收條件寫了「舊值 → 新值」(引號內的字串或 id,配合「取代、不再、改成、instead of、->」等字詞)時，用 `git grep` 找提到舊值的測試檔，每個都要列在 `updates_tests` 或 `updates_tests_declined`(附理由),否則退回開題者重寫。
   實測:T 的 823 張舊票有 39 張會被標出，其中有誤判；誤判的代價是一行拒絕理由。改票(revise)不跑這條檢查。
3. issuer 的 affected run(L6b):帶別張票案例標記的檔先取、不算進檔數上限;分支改到的非測試檔檔名也當 token(一樣受「太泛」規則管)。
4. 票 worktree 的鎖(L5):開題者丟驗收案例前先拿票鎖;`ticketlock.take` 重試約 1 秒;改票套用前跑新票的檢查與 `mergedmod.refusal`。
5. 記憶整理(L7):第二輪(peer 或改稿)prompt 太大時不崩潰，照 D-147 發頁、退避;merger 列為記憶讀者。
6. #47(L9),實測:T20 卡住的是被停掉的 worker 留下的 `refs/heads/t/N.lock`(不是 index.lock,也不是 `group_members` 回 None);重現 1/300 → 0/600。`abort_in_progress` 也清 HEAD 與分支 ref 的鎖;
   git 鎖衝突的卡住文字會寫出鎖檔與當下同一 repo 的 git 程序。T213 改成等 slot 狀態出現再計時。T11 的原始症狀 90 次沒重現；T138、T118、T54、T150 並行 18–24 次沒重現，未改。

## D-150(2026-12-07)第三波：發版結果只由認領它的工作寫；先跑案例再覆核已實作；文件漂移
延續 D-148/D-149(直接模式)。沒有新的使用者裁示。
1. 發版歸屬(L2):收回發版工作時，組上的 `job.stamp` 已不是這個工作的(被 `tickets release` 搶走)就只記事件、不寫結果、不發頁、不重跑。暫停發版期間，排隊中的發版立刻轉成 held(保留「多跑一次」),恢復時跟其他 held 一樣被較新的取代；寫入時才發現暫停，就在同一次寫入裡 hold 並停掉剛起的子程序。
   實測修正計畫:「暫停時 `start_release` 回傳 False」會讓組停在 pending 沒有工作、下一輪被當成 release_lost,所以改成 hold。
2. D-148 第 5 點已實作(L6):每輪 worker → 跑案例 → 紅：交回 worker、不叫覆核者 → 綠：覆核者一次。
3. issuer(L6):worker 交 blocked 前先存驗證者這輪的有效案例;每次 Stuck 都記本輪成本;交接請求改用 `pool.peek` 讀;worker 申報的 `tests_changed` 記成事件。
   F-13 實測：登入頁只寫在「讓帳號停用的那次執行」所屬的 pool,所以只有本 pool 已有對應的未讀 `login-<key>` 頁時才省略票號的 env 頁，否則照舊發。
4. 文件:CLAUDE.md 與 README 改成 D-122 #2(回 ready 沒有開著的組會自己開組)與 D-122 #3(發版 rc 1 開修正票並重跑一次);本檔 D-079 摘要第 4 點同步改。

## D-151(2026-12-08)第四波：#87 授權單位、#47 鎖、#88 機器登記、#89 等平靜與發版帳本(直接模式)
使用者原話:「看一下issue 讓fable想想 怎麼修才是root cause, 不要東拼西補 要找到問題的根源」;做法選「直接模式」;
「不要一起跑全套測試 ，這樣其中一個跑完 先合進去 其他的 不是又要重跑嗎？ 你選一個繼續 跑完後rebase另一個 再跑」。
#88/#89 是 T 轉來的需求，使用者選「併進來，先請 Fable 找根因」。
1. #87 授權粒度：使用者選「驗收案例以外都可改」:`path::一般測試名稱` 授權該檔驗收案例(T<id>Acceptance)以外的部分，含模組層資料;刪除、跳過、移除測試仍拒絕;只給路徑 = 整檔;`path::T<id>Acceptance` = 只那個案例。
   根因(讀碼 + 實測):同一個授權在 `tickets._grant_tests`、`blocked_tests`、`grants_section`、`audit_round` 四處各有一套意思;`path::一般類別` 在任何情況都不會被承認。
   修法:`core/cases.py` 的 `grant_ref`/`grant_covers`/`grant_text`/`resolve` 是唯一的解析、比對、說明與入口檢查，四處都用它;解析不到的授權 CLI 拒收、頁面不列。刪掉 `files` 捷徑、`case_grant` 的 `manual`、`tickets.py` 的重複解析、`never_allowed`。儲存格式不變。
2. #47:實測根因 —— `fetch_back` 拿 `devloop-fetch-back.lock`,worktree 增刪拿 `devloop-worktree.lock`,兩者不互斥;fetch 的連通性檢查讀到別人增刪到一半的 worktree HEAD 而失敗，舊的重試把它蓋掉。改成一把 `devloop-repo.lock`(`Git.repo_lock`),刪掉舊鎖、重試與錯誤註解。
   T176 item 3 與 T11 v2 實測是 c152e884、d1ebf526 已修(修前 4/21、26/30 紅，修後 0);補了 T11 的強制交錯測試。
   T30/T31 實測不是產品錯：測試把 issuer 時限設 12 s,扣掉合併保留後只剩約 8 s 給要計時的工作(約 150 次 git),負載下超過。用「每次 git 慢 10 ms」決定性重現。T30 改成看到 worker 開始等 slot 才計時放 slot 並斷言真的等超過時限;兩者時限改 32 s(推論：用真實時鐘的測試，時限至少要容得下工作量的 1/0.75)。
3. #88:使用者原話「Keepdag 要讓同機器的 keepdag 知道彼此存在 但不決定要不要擋別人」。`core/machine.register/others/others_line`:測試(testiface、直接跑的 adapter full/run)、regression、release 在機器夾 `runs/` 登記並持 flock,只登記，不等也不拒;巢狀用 `KEEPDAG_MACHINE_RUN`。D-086 的 `machine_slots: null` 不擋的意思不變;既有共用 slot 檔與 exclusive 的跨專案擋法維持現狀(使用者選「維持現狀」)。
4. #89 等平靜:`devloop.max_load_per_cpu` 預設 null(使用者「預設關閉」);KeepDAG 自己設 1.5(使用者「開，1.5」)。`core/host.pressure()`/`wait_calm()` 是唯一的判斷，controller 記憶體閘也用它。設了門檻的專案:regression、release、未巢狀的 testiface 測試起跑前先等平靜(使用者「留著」);regression 有壓力時第二眼先等平靜、不受 RERUN_AT_MOST 限制，到期仍不平靜判 env 不判紅;release rc 1 仍照 D-122 #3 先開修正票(使用者「維持先開票，只多等平靜」),重跑排在 `release_queued.calm_until`,controller 不阻塞，之後的 tick 平靜或到期才跑。
5. #89 發版接續：每次發版追加一列到 `<worktrees>/runs/release/<gid>.attempts.jsonl`(在 DEVLOOP_RELEASE_DIR 外);同 sha 上次失敗且沒部署時給指令 `DEVLOOP_RELEASE_RESUME`、`DEVLOOP_RELEASE_DONE`,跳不跳由專案發版指令決定(README「Resuming」)。
- 流程裁示：平行的 agent 只跑相關測試;全套由主線一次跑一個分支，合了再 rebase 下一個。

## D-152(2026-12-16)剩下的 issue 走 KeepDAG 自己的 devloop,explore 階段，最後一次回歸測試放雲端虛擬機
使用者原話:「都排下去做 都處理下去 用keepdag 的最初階work flow」;階段選「explore」;#48 選「全都排 讓fable排 全做完再跑regression 我希望regression 你可以丟給你的雲端虛擬機跑」。
1. 範圍:#93 #92 #91 #90 #47 #48 全部開票，由 Fable 規劃根因、拆票與群組順序(plan5.md),主線照它 `actl new` 與 `actl dag chain --set`。
2. 階段:2026-12-16 phase iterate -> explore (actl phase set): owner (2026-12-16): fix issues #93 #92 #91 #90 #47 #48 through KeepDAG's own loop in explore; one full regression at the end on a cloud VM。explore 不寫驗收案例、各組不跑回歸、不發版;做完後主線在雲端虛擬機跑一次全套，紅了再開票修。
3. 修復票池(D-146,實測):本機沒有 `pools/agent-control`,從 origin `pool/keepdag` clone 回來;裡面 g34–g37 停在 11-29(int 分支已不在),其工作已在 D-107 第 2、3 點直接合進 main。g36、g37 用 `actl tickets cancel`,g34、g35(pr,無指令可取消)用 devloop 自己的 `core.pool` 狀態函式標成 cancelled,事件寫明原因。g36/g37 的取消理由誤寫成 D-110,應為 D-107。之後 `actl doctor` 無 error。
4. 裁示(2026-12-16,計畫 plan5b,13 個請求分 A–E 組，加 R16):
   - A 組(#93 兩張、#90 額度記錄)用 iterate 跑，落地後切回 explore;A 組照常發版(使用者選「讓它發版」)。
   - #92 提問，使用者原話:「不擋只顯示 如果我沒有回 就照建議跑下去 我完成以後才回的話 就當作改動改掉」。
   - #90 停滯判定：預設開，600 秒，所有專案適用。
   - #47:負載下每個目標 200 次以上 0 失敗，就附數字結案;之後再紅另開 issue。
   - #48:分段發版指令失敗時停下、不退回;每日上限 KeepDAG 自己不設;預設沙箱照設計，缺工具時發 env 頁說明。
   - #48 的 user_gate、flaky_gate、daily_cap:使用者原話「再review一次這些關卡 有沒有意義 會引入不需要的複雜度嗎?」;Fable 重審後建議三個都不做，使用者選「三個都不做」。R16 刪掉這三個沒人讀的開關，README 寫明各由哪個現有機制涵蓋。
   - tabby_pool 那半(#93 補回 #786 #795 #796、#90 帳號列帶 measured_at)由主線轉告 T,在 T 自己的專案開票。

## D-153(2026-12-16)改成 Claude 直接做，不走 KeepDAG;全部做完再驗證再上線
使用者原話:「這邊的所有工作 改成由claude 自主運作 不要keepdag」、「都跑完之後再跑驗證 再上線」。
1. 停掉開題批次(R13、R10、R16 尚未開成票),g38–g47(#235–#244)取消，票的內容留作規格;R13、R10、R16 照 plan5b 文字，R4 等 Fable 依開題者的實測重定(開題者量到 claude 的 log 只在結束時寫一次，健康的 run 常 10 分鐘以上沒輸出，最長 1488 s;600 s 會誤停)。
2. 做法同 D-151 的直接模式:Claude 子代理在各自 worktree 實作，只跑相關測試;主線依檔案衝突分批整合;全部整合後跑一次全套，綠了才 fast-forward 推 main。D-152 的 explore／iterate 階段安排不再適用。
3. 補記(2026-12-17)落地結果:main = 6197a7f3,#93 #92 #91 #90 #48 #47 已結。
   - 實測:全套驗證 a153d576(adapter full 3527 個，2 個跳過——沒裝 pytest、bwrap;`tests/` 213 OK)只紅 `test_legacy_env` 兩條。原因是測試沿用外面的 `KEEPDAG_CODE_ROOT`,testiface 於是跑到被測樹而不是假專案;CI 沒設這個變數所以沒抓到。6197a7f3 只改這個測試檔(拿掉繼承的 KEEPDAG_ROOT/KEEPDAG_CODE_ROOT),同樣環境經 adapter 重跑 5/5 綠。
   - 推論，未證實：雲端 agent(isolation remote)實際跑在本機 macOS,不是雲端虛擬機。
   - 不寫停滯判定(D-152 的「預設開 600 秒」作廢):使用者裁示「給FABLE 想」,Fable 依開題者的實測(claude log 只在結束時寫一次)改成：額度轉手時重設計時、issuer 傳外層時限、逾時訊息列出還在跑的程序。
   - 實測 #47:T138、T118、T54 item4/5 在 wave5 負載下各 400 次，失敗 0,沒改程式;結案留言附數字。推論(沒有量修前):46529dc8 的 devloop-repo.lock 可能是它們消失的原因。
   - `--by` 改成必填:ack、ready、cancel、rerun、release、approve,以及 `ticket_creator --page`。已轉告 T。

## D-154(2026-12-17)組 = 可以平行做的一組；開票要能平行
使用者原話:「這邊的問題是分組邏輯應該要改 記得相關的操作也不是多組合併而是把可以合併的東西放到同一個組裡面 組存在的意義就是為了區隔所有可以平行的東西跟有平行風險的東西」、「不同的票的開立也不該一張接一張那個應該也可以平行做啊」。
1. 分組：沒有平行風險的票(不碰同一段程式、彼此不依賴)放同一組，不管主題差多遠;只有平行風險才另開一組並排進鏈。不採用「多組合併跑一次回歸」。
2. 開票平行：多個請求同時開票，分組在所有票開好之後統一決定。
3. 實測:D-152 的 13 條線照 issue 分成 A–E 組依序跑;#235–#244 一張接一張開，10 張 2 小時 18 分。一張接一張是主線自己用 for 迴圈造成的;但 KeepDAG 本身也沒有安全的平行開票：每個開題者只看到開始時已有的票與組。
4. 改為直接改(使用者「不用 一樣直接改，開題者的規則 要修」);開到一半的開題者已停，沒開出票。
5. 票的定義，使用者原話:「票的定義是 合理的讓一組worker 跟 驗證 下去做的東西，要可以完整交付一個行為」。寫進 creator.md:一組 worker 與驗證者在時限內做得完、落地即完整交付一個行為;做一半不能落地;同一畫面能一起驗證的小改動算一個行為。
6. 平行開票，使用者原話:「寫dag 有鎖在處理 … 至少在他想要改自己的dag狀態的時候可以看到別人誰已經改好的內容， 然後他就可以根據這個內容去更動自己的dag 位置需不需要變更」。實作：寫入時(票池鎖內)發現開題者沒看過的未落地票就不寫，跑一次只重判 group 與 depends_on 的擺放(最多 3 次),之後照最後一次寫並在 created 頁註明可能過時;creator 的 run 資料夾加 pid,兩個開題者同秒啟動不再撞名。主線之後的多個請求可同時 `actl new`。
7. #94(affected tokens 抓 CSS 選擇器、custom property 與 JS const/let/var、方法)一起直接改。

## D-155(2026-12-17)#95:票的閘門也問專案的 select 改到的原始碼與資料檔
使用者原話:「回到原本的工作 看K 這邊新的issue」。照 D-153/D-154 的直接模式改(codex sol 在 worktree 實作，主線審過、補 docstring、跑全套)。
1. 實作:affected run 沒有退回後，把票改到的非測試檔交給專案的 `select --mode branch`,它回的 id 當作「selected」run 跑。不套 `GENERIC_FILES`、`affected_tests`、`MAX_IDS`(專案的明確答案，大小由專案負責);時限是另一份 `devloop.affected_tests_seconds`;重跑基底、不算數的規則與 affected run 相同;這一輪 cases/unit/已跑完的 affected id 不重跑。事件:`selected tests`、`selected tests not run before merging`、`selected tests not counted`、`selected tests red on the base too`。
2. 實測:新測試 `test_gate_selected` 6 條，改前 5 條紅(剩下那條「不重跑」在改前本來就成立),改後全綠;全套(adapter full 三層 227/243/321 OK,`tests/` OK)綠在 1f9ae7ec。
3. 推論，未實測:KeepDAG 自己的 `tests.unittest.map` 把 `devloop/*` 對到全部 87 個模組，所以 KeepDAG 自己每張改 `devloop/` 的票，閘門會多一段近乎全套、在 300 s 被切掉而不算數的 run。要不要縮小對應表由使用者決定，這次沒改。
4. issue 裡的另一個觀察(下游閘門上約 20 個 `test_browsers.T<n>Acceptance` 在分支與基底都紅、回歸測試卻綠):本機找不到下游票池，沒實測。讀程式碼(agy-a)推論：閘門跑專案的 `tests.run`(`KEEPDAG_TEST_MODE=branch`),回歸測試跑 `tests.full`,瀏覽器層要的伺服器／建置資源可能只有 `full` 準備;其次是閘門與其他測試共用機器、回歸測試獨佔機器。要確認得看下游 `runs/<票>/affected*/result.json`、`run.log` 與 `runs/setup/*.log`。

## D-156(2026-12-18)#96–#100 直接改;驗證者測「看得到的行為」,不測做法
使用者原話:「看新issue」;codex 額度,使用者:「codex 應該現在不能用才對?」(實測：兩條 codex 線做到一半撞額度，log「try again at Dec 24th, 2026 4:08 AM」);驗證者規則，使用者:「現在驗證常常出現舊的測試case 不合適了 ，我看case 好像會去要求實作的細節關聯? 感覺有點怪」,主線提議四條規則後，使用者:「ok 加」。
1. 做法同 D-153:四條線(A codex→主線收尾、B agy-a、C agy-a、D codex→agy-a→主線收尾)各自 worktree,主線審 diff、補修、自己驗證新測試改前紅改後綠，整合後跑全套。agy-c 額度用完(120 小時後重置)。
2. #99:額度停車頁改成每條鏈一頁(`parked-<role>`,once),該鏈下一次交件或 `login-ok` 自動關。審查時改回原條件：只有需要登入的停車才發頁(codex 改成連純額度停車也發，並改了既有驗收測試 T179 來配合;主線改回，T179 恢復原樣)。「頁上更新重置時間」沒做(pool 沒有原地改頁的方法)。
3. #100:flaky 修正請求附上之前落地的 flaky 修正(最多 5 張，含改過的測試檔);creator/verifier 指向測試指南的 e2e 等待規則，README 建議指南寫這三條;doctor 在有瀏覽器 e2e 層且沒設 `max_load_per_cpu` 時警告(偵測靠設定與測試檔名/內容的關鍵字，推論，非精確)。
4. #97:doctor 與 controller 啟動時，平均抽樣最多 20 個測試檔問 `tests.select`,沒設、出錯或全對不到 id 就警告會跳過的三道關;README 寫 `tests.select` 的契約與 e2e 例子;`affected_tests_seconds` 註明瀏覽器層常需要超過 300 s(只改文件，不改預設)。
5. #98:fixer 改測試被拒的頁改成審查清單(hard_block、每個單位的宣稱與驗收項原文、刪/跳/放寬斷言的機械判斷、授權指令、diff)。「該測試在基底與分支的結果」沒做:auto_fixer 沒有現成的限時跑測試工具，清單不列這一行。含點的名稱:Python 檔只切 `Class.method` 形式;實測審查只把 `.py` 依驗收測試切開，非 Python 檔永遠整檔，所以非 Python 檔的具名授權改成回清楚的錯誤、請授權整個檔(B 原本讓它「被接受」但實際不會生效，主線改掉)。
6. #96:驗證者另找被本票重新定義的舊測試，更新並以 `test_updates` 申報(或 `tests_kept` 說明理由);開題者 `updates_tests` 已列的留給 worker。issuer 用 select 對應成 id,加進紅色檢查(舊程式上要以斷言失敗，排除本票驗收列)與票的閘門，記在 `cases.test_updates`,fixer 審查視同已申報。
7. 驗證者規則(使用者「ok 加」):測使用者或呼叫端看得到的行為、走公開入口;只有驗收項本身把某個值當需求才綁死;元素用角色、標籤、可見文字找，不用 CSS class / DOM id(除非驗收項點名);否定檢查限在票關心的地方。實測:KeepDAG 自己 179 個驗收測試中 14 個 mock 了 devloop 內部函式;下游的測試沒看到。
8. 實測：整合分支全套 adapter full 只紅兩條(`test_board_server.WebInput…acked`、`test_issuer.T166Acceptance.test_a3…` 角色順序),單獨各重跑 5 次全綠;推論是負載下的時序競爭，與本批改動無關(兩者都不碰 board、retry、agent 起動順序)。

## D-157(2026-12-18)#101 驗證者的寫入邊界先講清楚，越界不扣真回合
使用者原話:「做完了嗎？」(主線發現新開的 #101,起因之一是 D-156 #96 加的檢查，直接接著改)。
1. 驗證者的提示詞在動手前列出不可改的路徑：票的 `updates_tests`(資料夾含其下全部);也不可改他票的 `T<n>Acceptance`,不把測試放進只屬於另一張票的測試檔。
2. issuer 在紅色檢查與合併前擋下越界的 cases 分支(改到 `updates_tests` 路徑，或改到他票驗收測試的定義),一行回饋只給驗證者，算免費 `red_check` 回合，保留 worker 的成果;cases 分支合併進 t/N 失敗算免費 `merge` 回合。
3. 主線取捨(未問使用者，可推翻):issue 要求「含有他票 `T<n>Acceptance` 的檔案」一律不可寫，但 D-115 要求測試放進既有模組，KeepDAG 自己 179 個驗收測試分在 50 個模組，照字面會逼驗證者幾乎每次開新檔。所以硬擋只擋「改他票的驗收測試」,「只屬於另一張票的檔」只寫在提示詞。
4. 實測：新測試 4 條改前紅、改後綠;全套只紅 `test_regression_fixer…test_a_verifier_case_file_is_refused_even_when_declared_or_listed`,原因是它把驗證者自己的驗收檔列進 `updates_tests`,新規則下驗證者被擋、走不到 fixer。改成迴圈測試只測「申報」,「列進 updates_tests 仍被擋」移到單元測試;該模組重跑 233 條全綠。

## D-158(2026-12-18)KeepDAG 自己的開發流程直接改;測試對應表不再一改全跑
使用者原話:「講中文 你需要我決定什麼 ，我們這邊的開發流程你可以直接改 不用跟跟隨keepdag」。
1. 之後 KeepDAG 自己的改動與開發流程設定，主線直接改(worker 在 worktree、主線審、跑一次全套、fast-forward main),不開票、不拿自家流程設定問使用者。
2. 實測：自家 `tests.unittest.map` 的 `devloop/*` 與 `tests_devloop/*` 兩列都列全部 88 個模組(2026-12-01 8aedcc14 加的，沒寫理由),任何一個檔都選到整套：票的合併前單元測試等於跑全套,#95 的 selected run 再跑一次直到 300 s 被切。
3. 拿掉這兩列：測試檔只選自己的模組，`devloop/` 原始碼不對應(selected run 不選;affected run 照舊用 grep 找)。全套只在組的回歸測試跑。D-155 第 3 點就此了結。
4. 實測:bd0713fe 全套綠(adapter full rc 0,`tests/` OK)。之前「map 要列出每個 tests_devloop 模組」的同步步驟不再需要。

## D-159(2026-12-19)worker 與 fixer 提示詞吸收 ponytail「最少程式」規則
使用者原話:「這邊還有啥事要做嗎？ Context Mode Ponytail 這2個repo 我感覺不錯 能吸收它們嗎？」;主線建議吸收 ponytail、Context Mode 只借做法後，使用者:「把你建議吸收的吸收 直接做」。
1. `worker.md` 第 1 步、`fixer.md`「Make the tests…」段加規則：寫新程式前依序停在第一個成立的——驗收不需要(不寫)、專案已有(重用)、標準庫、專案已有的套件(不新增套件)、一個運算式或幾行——最後才寫最少的程式。為了變小也不可省：信任邊界的輸入驗證、防資料遺失的錯誤處理、安全檢查、無障礙。worker 留的捷徑加 `shortcut:` 註解。改寫自 ponytail(MIT,https://github.com/DietrichGebert/ponytail),README 角色表下註明出處;不搬原文。
2. 效果是推論：ponytail 自家基準(不給 shell、只量寫出來的碼)行數 -53%、成本 -26%、隱藏檢查 87/90 對 86/90;KeepDAG 上沒量過。之後可比對 `actl tickets usage` 的每票 token 與 diff 大小。
3. Context Mode 不吸收程式也不安裝：ELv2、需 Node 24;它的 hook 掛在使用者層級，會攔到 KeepDAG 起的 `claude -p` worker。KeepDAG 已有 #71 的 `large_read_bytes`、`bash_max_output`。
4. 實測：新測試 `test_request_usage…test_worker_and_fixer_write_the_least_code` 改前紅、改後綠;agy-a 做，主線審 diff 並驗證。agy 的模型名已改成 `Gemini Hydrogen (Medium)`(去掉「4」,舊名回 invalid model selection)。

## D-160(2026-12-22)模型名失效換下一個指令;記錄實際模型版本
使用者原話:「現在有新模型了， keepdag 要如何處理？  使用者要怎用到新的？」;主線建議更新 CLI 並補兩個洞後，使用者:「Ok 都做」。
1. 實測:`--model opus` 由 CLI 解讀，Claude Code 2.1.349 是 `claude-opus-5-5`,2.1.354 是 `claude-opus-5-6`(sonnet 同時變 5.6)。已 `claude update` 到 2.1.354。設定維持別名，不寫死版本(模型記憶與 `model_tiers` 以別名為鍵)。
2. CLI 拒絕模型名(claude、agy 的實測字句;codex 沒量到，不猜):跳過、換鏈上下一個指令，不寫冷卻檔，發一張 env 頁 `model-<冷卻鍵>`。鏈上其他指令只是在等額度時照舊等;全都不能跑時票停成 env,不耗回合(worker、驗證者、覆核)。fixer、merger、開題者走各自原本的失敗路徑。
3. claude 的 cost 列多 `models_used`,看板顯示成 `opus (claude-opus-5-6)`;`model` 欄不變。
4. 實測：新測試改前紅、改後綠;用真的 claude 跑「不存在的名稱 → opus」成功交件。全套 3608 綠 3 紅:`test_53_a_failing_slow…`(兩份，第二份是重複繼承，已拿掉)單獨跑在分支與 main 各 10 次都紅 2 次(探測期限 1 s);`RedCheck…without_the_ticket_mark` 是角色順序，單獨 10 次全綠。三條都與本次改動無關，沒有修。
5. 使用者:「GitHub 不要付款 我沒打算用他的服務」:之後的規劃不依賴 GitHub Actions。

## D-161(2026-12-23)測試同時數的全機上限;run 結束不留程序;不准全機搜尋
來源：總控 session 轉達(它寫「使用者同意請 agent-control 限制同時跑的重型測試數量，並補上測試瀏覽器的收尾」;使用者沒有在主線這裡直接說)。照 D-158 直接改。
1. `devloop.max_test_runs`(預設 null = 每 8 GiB 記憶體 1 組，至少 1)跨專案計數，agent 名額裡自己跑的測試也算;要設了 `machine_slots` 才生效。`run_tests.py` 只為這個名額最多等 300 秒，遇到獨佔標記或沒有 slot 仍立刻回 machine busy。
2. 測試或 agent 結束後，停掉帶著該 run 環境變數的程序，以及執行期間每 5 秒記錄到的子孫程序。Gradle、Kotlin、adb 常駐程序共用，不停。
3. Claude agent 的 Bash 不准對 `/`、`/Users`、家目錄、`/Volumes` 做遞迴搜尋(掛在 #71 的 hook)。codex、agy 沒有這層，只靠第 2 點。
4. 實測：主機取樣 14,584 筆，同時 0 / 1 / 2 組測試時可用記憶體中位數 4.4 / 3.7 / 2.8 GiB，最多同時 7 組。真的 geckodriver + Firefox(7 個程序)全部收掉。macOS 的 `ps -E` 看不到 zsh、grep 的環境變數，所以需要子孫紀錄。
5. 實測:tccd 開檔數用盡前，同一個 `/usr/bin/grep` 在 controller 名下觸發 91 次授權詢問，都沒有結果。推論：它是 12-22 22:46 一個記憶整理 agent 留在背景、從 `/` 掃起的 grep(沒有 pid 可對);tccd 漏的約 125 對檔案裡約 34 對沒有解釋。
6. 實測：全套 3585 綠、2 略過。SSD 寫入量會降多少還沒量。

## D-162(2026-12-23)全機搜尋的根因：記憶整理 agent 拿到完整路徑;各角色提示詞寫明只搜專案
使用者原話:「記憶整理的 agent 用 grep 從根目錄 / 搜尋整台電腦 這問題要處理」。
1. 實測:claude 的 43,065 次 Bash 紀錄裡有 7 次從 `/` 搜尋：2 次是記憶整理 agent 找記憶檔，5 次是子 agent 找一份審查文件。提示詞只給相對路徑，工作資料夾裡的同名檔大小對不上。
2. 整理者與覆核者的提示詞改給記憶檔完整路徑，並說明別處同名檔是舊的或別的專案的。
3. `agents.SEARCH_LINE` 加進各角色提示詞(`render` 與開題者);codex、agy 沒有 D-161 的 hook，只靠這行與收尾。不加在 `prompt_for`:探測與沒有記憶標記的提示詞要照原樣送出(第一版加錯，全套紅 24 條)。
4. 實測：全套 3585 綠、2 略過。

## D-163(2026-12-24)#104:macOS 校正時鐘後，活著的工作不再被判死
主線發現自己推新版造成的重啟會觸發它，照 D-158 直接改(使用者沒有另外指示)。
1. 根因:`boot_id` 用 `kern.boottime`,系統校時它就變;controller 重啟後接手的 regression 因此被當成上次開機的程序。改用 `kern.bootsessionuuid`。
2. 舊格式的 stamp 改看該 pid 的啟動時間：比 stamp 早就是同一個程序，所以升級當下不會誤判。
3. 實測：新測試 5 條，改前紅 2 條、改後全綠;全套 3590 綠、2 略過。

## D-164(2026-12-24)接上別票的改動後重跑檢查，不再重跑 affected／selected
主線建議，使用者原話:「OK 都照建議」。
1. 票在合入前若別的票先合入，接上新 target 後只重跑驗收案例與單元測試;affected、selected 這一輪已跑過，留給整組的 regression。票上留一筆 `affected and selected tests not run again`。
2. 實測(某下游專案的全部歷史，從留下的 worker prompt 統計，可能漏算):重跑 163 次,affected／selected 抓到 2 次,驗收案例與單元測試抓到 13 次。20 小時內這種重跑用掉 2.8 小時。
3. 代價:那類問題晚到組的 regression 才抓到，仍在進 main 之前。SSD 寫入會少多少沒有量。

## D-165(2026-12-24)開題者開票前先把設計問清楚
使用者原話:「https://github.com/mattpocock/skills  找他的動手前先把我問清楚的skill 放入開題者prompt」。
1. 依 `grilling`(MIT)改寫進 `prompts/creator.md`:逐一走過未定的決定,事實自己查,一輪問完目前能答的，每題附建議答案。
2. 與原文不同(主線決定):小而答案明顯的不列成問題，寫「Unless you object」或記在票上(照原文試跑，第二輪問了 7 題);不要求最後再確認一次。
3. 補缺口:回答問題頁時，開題者原本只看到回答;現在帶上原始需求、每一輪問題與回答(頁的 `rounds`)。網頁來的文字各自過注入檢查。主線回答要帶 `--page`,`actl new` 印出整行指令。
4. 實測:真的開題者(opus medium)在暫存專案跑「Let me share my to-do list with my partner.」,一輪 2 題，回「Yes to both.」後開出 1 張票。只試了這一個需求。

## D-166(2026-12-24)#106:main 只動了文件時，不重測、不擋票開工
使用者原話:「也請開發工具修掉：只改文件時不該重測（sai99claw/keepdag#106）。優先處理」。照 D-158 直接改。
1. main 只動了 `devloop.no_reverify_paths` 裡的檔案時，開著的組當輪就把它接進來，不開合併工作、不重跑已合入票的測試，票立刻能開工。
2. 票合入前若 target 只動了這些檔案，接上後不重跑驗收案例與單元測試，票上留一筆 `tests not run again`。
3. 只要混了一個其他檔案，就照原本的流程測。哪些算文件由各專案自己設;沒設就沒有這個效果。
4. 沒做 issue 裡的「較小一步」(合併工作在跑時先讓票開工):有了第 1 點，只改文件的情況用不到。
5. 實測：兩條行為測試改前紅、改後綠;全套 3597 綠、2 略過，`tests/` 213 綠、1 略過。issue 裡的 35 分鐘是回報者量的，修好後省多少還沒量。

## D-167(2026-12-24)要你判只放使用者才能處理的事;看板放得下、有單位、有 CPU
使用者原話:「網頁會這樣卡掉一半」、「[要你判 (1)] 的東西 感覺都不對 或是沒有及時清掉? 我會讓主線去判大多數的東西」、「主機 使用這貼圖 都沒有單位 也沒有cpu 用量」、「這個圖 放到readme  demo 大量開需求的狀況」。照 D-158 直接改。
1. 要你判(件數、標題、預設分頁、`api/status` 的 `waiting`)只算這幾種:主線問使用者的問題、登入或付費、`hard_block` 停下的票、`manual_wait` 的組、開題者對看板來的需求的提問或拒絕。其他卡收在「主線在處理的」,按鈕照舊。界線是主線依使用者的話訂的，寫在 `board_data.for_user`。
2. 當時那一件是誤報。實測：run 資料夾被重用，`agent-N.log` 用附加模式開檔，前一次執行留下的「沒有額度」被當成這次的錯。現在每次執行用新的 log 編號。
3. DAG 每層一排最多 4 張、多的換行(實際資料 3672 → 1152 px);跨組的線滑鼠移到票上才顯示，卡住的鏈一直顯示。
4. 主機圖有單位、刻度、時間、上限線與讀數;取樣多一欄 `cpu_percent`,舊取樣沒有。
5. 看板程序會自己換新版(每 10 秒看 KeepDAG 的 HEAD，同一個 pid 與 port)。
6. README 的圖是實際的一批:19 小時內 24 個需求、53 張票、74 條相依;repo 公開，標題只留功能範圍。
7. 實測：全套 3608 綠、2 略過、1 紅(`test_board_api` 的等待數還照舊規則)。只改那個測試檔後，該檔 14 條全綠;產品程式沒再動，沒有重跑全套。

## D-168(2026-12-24)小測試不占測試名額;只改文件不換版;看板同一頁只讀一次
使用者原話(下游專案的 session 轉達):「不管幾張票在做，全機最多同時跑 2 組  這不對 這限制是對於完整測試說的」。照 D-158 直接改。
1. `devloop.heavy_tests`(#108):列出會開瀏覽器或模擬器的測試。設了之後，執行裡有這種測試、或一次超過 20 個 id，才占 `max_test_runs` 的名額;沒設時每次都算，因為 KeepDAG 分不出哪些吃記憶體。整組回歸、發版與預演一律算，`regression_exclusive` 不變。短的瀏覽器測試照算是主線與該 session 的判斷：這個上限保護的是記憶體(D-161)。
2. 實測(某下游專案的紀錄):10,321 次測試裡 8,431 次不到 1 分鐘;超過 5 分鐘的 311 次裡 284 次的紀錄出現瀏覽器或模擬器字樣。20 這個數字是照這批資料選的：超過 20 個模組的 123 次裡只有 13 次不到 1 分鐘。
3. KeepDAG 只動了 `home_version.NOT_LOADED`(文件、記憶、測試)時，controller 和看板不重啟，派工不停。實測：某專案 38 次換版裡 6 次是這種。
4. 看板同一頁同時只有一個讀取在等，超過 20 秒回 503「還在讀」。原因是 12-24 的登出:讀取卡住時，頁面每次重新載入都再加一個。
5. 實測：全套 3614 綠、2 略過。

## D-169(2026-12-25)擋住整條鏈的先拿名額;後一組的票接上落地點才合併;只差文件不重測
來源：下游專案的 session 開的 #107、#109、#110 與它轉達的使用者決定，加上主線看到的閒置;照 D-158 直接改。#109 的使用者決定是該 session 的整理(原話沒有轉達到這裡):提前開後面的組可以，但後一組的每張票都要用 merge 或 rebase 納入前一組回歸全綠的那個點，git 要收斂。
1. 名額分先後：修正代理、合併代理、合併前的關卡、非獨占的回歸與發版在等時，其他代理和測試把下一個空出的名額(與測試名額)留給它們(`slots/first`、`slots/first-test`);已在跑的不停。實測：某專案的修正代理等了 20 分鐘以上，中間空出的 3 個名額都被後面的組拿走。
2. #109:`aggressive_parallel` 時，票要等 `int/gN` 包含目前的 main 才併入，納入後重跑案例與自己的單元測試;等待不算票的時間，超過 `slot_wait_seconds` 就停成 `env`。main 衝突時立刻起合併工作，不等整組做完。沒有照 issue 原本的第一個願望做(把還沒驗過的前一組往後併)。
3. 組的分支包含上次整組回歸全綠的 sha，而且差異全在 `no_reverify_paths` 時，不再重跑回歸，人工解的衝突也算。後來有紅過、或那個 sha 是沒有回歸的階段給的，都不算。
4. #107:select 對不到驗證者改的舊測試時，用它交件 `run` 裡那個檔案的 id;都沒有、又是沒設或壞掉的 `tests.select`，就停成 `env` 並寫出設定名，不耗輪數。
5. #110:看板在等整台機器時，寫出在等哪幾組測試。
6. 實測：第一次全套 8 紅，都是第 1、2 點造成的，已修。最後一次全套 3634 綠、2 略過、2 紅：一條是第 3 點改掉的舊規則(`test_controller` 的衝突情境)，改了預期後該檔 123 條全綠;另一條是角色啟動順序(D-160 提過的那類)，單獨跑 10 次全綠。之後只改了那個測試檔，沒有重跑全套。

## D-170(2026-12-25)開修正票不擋控制器;修訂票只說真的改了什麼;測試記下當時的內容
來源：某下游專案落地後停止派工的實測、#102、#105;照 D-158 直接改。
1. 落地後替偶發失敗的測試開修正票，改成控制器的子程序(`opener:<gid>:<pid>`)，控制器照常派工，開完再收結果;重啟換版不等它，下一個控制器接手。實測：同步等的那一次停了 17 分 43 秒;先前 33 次的中位數 616 秒、最長 4462 秒(部分含發版時間)。發版指令 rc 1 時開票(`release_fix`)仍是同步等，還沒改。
2. #102:修訂票只改到修訂不能設的欄位時，直接拒絕(`REVISE FAILED`);其他情形印出真正改了哪些、哪些沒改到，並寫進票的 note。
3. #105 先只記錄：代理每次跑測試，在結果旁寫 `tree.json`(內容指紋與 id;執行中內容變了就記 null)，不改變要跑哪些測試。
4. 不叫 worker 少跑。實測(某專案 60 小時、50 張票、988 次、約 34 小時的測試):worker 自己跑占 13.3 小時;超過 500 個 id 的 138 次裡有 31 次有失敗。推論：少跑會把這些失敗留到關卡才發現，多花一輪。
5. 「內容完全相同就沿用結果」估計最多省約一成測試時間(推論，不是實測)。等 `tree.json` 累積一兩天，用實際符合的比例再決定。
6. 全套 3643 綠、2 略過、0 紅。

## D-171(2026-12-25)測試名額照等待的先後給;worker 沒能自己跑的紅燈不扣輪數
來源：#112、#111，兩個下游專案各自量到;照 D-158 直接改。
1. #112:等 `max_test_runs` 名額的測試排成一條隊(`slots/line`，跨專案共用)，照開始等的先後給。順序：擋住整組的(D-169 第 1 點)、只差合併的票與修正/合併代理自己的測試、其餘。只缺名額的才排在隊裡;還缺機器名額的不擋別人。實測：改之前一張只差合併的票等了至少 81 分鐘，另一個專案的紅燈檢查約等 75 分鐘。
2. 等超過 30 秒，票的歷史寫 `waiting to run tests`(附原因)與 `test run started`;看板寫第幾個。
3. #111:worker 用 `run_tests.py` 要求跑、卻沒拿到名額的 id 記在它的執行資料夾(`not-run.json`);開票者的單元測試若紅的全是這些，這一輪不扣(`agent_env`)，總輪數上限不變。
4. 代理再下同一個指令，沿用第一次開始等的時間。提示詞從「不要重試」改成「交件前再試，總共最多三次」。
5. 全套 3649 綠、2 略過、0 紅。

## D-172(2026-12-25)紅燈的回饋寫出每個測試為什麼失敗
來源：#113，兩個下游專案各有一張票因為只看到測試名稱、看不到原因而多花輪數;照 D-158 直接改。
1. 回饋裡每個失敗的測試後面寫原因(訊息的前三行，最多 300 字元;沒有訊息就用摘錄的最後一行)，最後附完整輸出 `run.log` 的路徑。
2. 能少掉多少輪還沒量過。
3. 四個把時間寫死的測試改掉，機器慢時不再紅：等額度最多等 150 秒(原本 30 秒);剩餘時間在詢問當下就記;發版持續到相依票的 worker 跑過為止(最多 120 秒);該被停下的測試改睡 300 秒。
4. 測試結果由三次合成，不是一次全套：第一次(`85d20d42`)機器太慢，兩個分片撞到 3600 秒上限，另有 1 紅;之後只改了測試檔，補跑這兩個模組、`test_agents_quota` 與 `test_release`。合計不重複 3643 個：3641 綠、2 略過、0 紅。
5. 實測：同樣 3074 個測試，前一次共 10709 秒，這次 19564 秒。推論：當時全機有三組完整測試同時跑，超過上限兩組(多的那組用自己的機器資料夾，沒有排隊)。
6. D-171 等處寫的測試總數把 `MergerLoop` 的 9 個算了兩次;3649 綠實際是 3640 個不重複的測試。之後都寫不重複的數字。

## D-173(2026-12-25)舊票的驗收測試搬家後，用現在的 id 跑
來源：#114，下游專案回報;照 D-158 直接改。
1. 合併前的「受影響測試」會加跑舊票記錄的驗收測試 id。記錄的 id 指向別的檔案時不再用，因為測試搬走後它可能載入不了，會被當成紅燈，還多跑一次 base。
2. 改成問測試介面的 `loadable`:這個檔案現在有哪些屬於那張票的測試。沒有 `loadable` 或答不出來，才照 issue 的建議交給 `select`。不直接交給 `select` 的理由：有的專案的 `select` 把驗收檔只對到守門測試(T-c)，搬走的測試會悄悄沒跑。
3. id 沒寫出檔案的(只有測試名稱)照舊使用。
4. #113 補強：原因除了前三行也留最後一行，太長時切中間，因為 unittest 把測試作者寫的說明放在最後。
5. 全套一次跑完，不重複 3646 個：3644 綠、2 略過、0 紅。

## D-174(2026-12-26)讀本機票池不再寫 reflog;舊工作資料夾已清(直接改)

- 沒有遠端的票池，每次讀取改用 `git read-tree --reset -u HEAD`，不用 `reset --hard`：後者每次都多一行 reflog。實測:一個下游專案的票池 reflog 有 114 萬行、179 MB。這個改動只讓它停止增加，不縮小既有的檔。
- `test_no_credit` 的一個測試在每天固定的十分鐘內會失敗(額度等待最少 60 秒)，已改成任何時間都成立。
- 使用者同意(原話:「都可以 照建議」)刪掉 86 個已合併、沒有未提交改動的舊工作資料夾;分支都還在。留下 13 個有未合併提交的、2 個有未提交改動的。

## D-175(2026-12-26)做完的票不被時限砍掉、合併順位、等待指令、修正代理的提示(直接改)

- **#115 時限**：一輪的代理都交件、進到測試關卡後，`devloop.issuer_timeout_seconds` 不再切斷這一輪：驗收測試、單元測試、reviewer、合併各受自己的時限管，跑完就合併。時限已過時不跑 affected 與 selected，交給群組回歸。測試紅了，下一輪開始時才停(timeout)。
  - 為什麼：時限是要停掉沒有進展的 issuer;被切斷的票重試時要從 worker 重跑，實際看到一次多花一小時以上。
- **#115 合併順位**：票要拿到整合分支的合併順位(`<worktrees>/locks/merge-<branch>.lock`)才能移動它。第二次因別人先合併而重測時一直握著順位，直到合併或變紅。其他票最多等 `devloop.slot_wait_seconds`，不算進自己的時限;等不到就照舊用比對後交換的方式合併。
  - 第一次重測不握：測試短的票通常一次就過，不必讓別人等。
- **#116**：`tickets wait` 迴圈裡讀票池失敗就下次再試，連續 15 分鐘沒有一次成功才結束。開頭第一次讀取失敗照舊馬上結束。
- **修正代理的提示**：`updates_tests` 每筆不再重抄驗收條件全文，改寫第幾條(`acceptance_item`)。實測 28 張票的群組：票清單 353 KB → 195 KB，整份 401 KB → 244 KB，回到 `devloop.prompt_max_bytes` 預設值以下。稽核讀的仍是原始資料。
- **#105 不做**：用 `tree.json` 算過(19 小時、26 張票、643 次代理測試)，同一份內容重跑的占代理測試時間 2.5%;連關卡一起算，最多省 10%(關卡那部分是上限，不是精確值)。沿用舊結果的風險不值得。`tree.json` 照樣記錄。
- 驗證：全套 3655 個不同的測試，3653 通過、2 略過、0 失敗(一次跑完)。

## D-176(2026-12-27)裁示直接回修正代理、紅燈原因留住不同的值、Linux 測試(直接改)

- **#117**：群組停在修正代理要求的裁示時，`tickets ready gN` 只要帶了裁示(`--note` 或測試授權),而且分支還在紅燈回歸測的那個 sha,就直接從同一份紅燈報告開下一輪修正，不先跑回歸。實際發生過：同一個 sha 又跑了約 80 分鐘，結果必定相同，還被算成第二次紅。
  - 沒帶裁示、分支動過、報告不見或不是紅的、群組因別的原因停住：照舊先驗。環境修好只想重驗，就不要帶 `--note`。
  - 指令印出是回修正代理還是回回歸。
- **#118**：紅燈原因在 300 字元內就放整段訊息;超過才挑行，先丟只有括號的行與 Node 的圖例，再取前三行與最後一行。
- **Linux 上的紅燈**：4 條都是測試的寫法，不是產品的錯：一條只在 macOS 成立(改成只在 macOS 跑)，兩條靠本機有沙箱程式，一條把整個程序的 `time.sleep` 換掉，連 `subprocess` 的等待也被換掉。在 Linux 容器(Python 3.14)實測通過;CI 用的 3.8 與 3.13 要推上去才知道。
- 驗證：全套 3663 個不同的測試，3661 通過、2 略過、0 失敗；`tests/` 213 個通過(1 略過)。分兩段在同一份程式上跑：中途讓出機器給下游專案的回歸與發版，沒跑到的模組之後補跑。

## D-177(2026-12-28)代理用 bash、輕重測試分開、合併更嚴、記憶看得到沒回報的錯(直接改)

使用者原話：「優化照建議做， 你先分析下去 然後跟我說分別會帶來多少改動」「其他那些可以修的 都去修  照建議」「重開機延後 要做啥直接做」。照 D-158 直接改。

1. Claude 代理的指令改在 `/bin/bash` 跑(`agents.with_bash`,設 `CLAUDE_CODE_SHELL`;環境已指定就不動)。實測：zsh 對沒加引號的 `grep --include=*.py` 直接報錯、沒有搜尋;最近 14 天 1,142 次執行裡 378 次碰到。用 `ZDOTDIR` 關掉這個行為實測無效。
2. `run_tests.py` 同時收到輕的和重的測試、又沒有名額時，輕的馬上跑，只有重的排隊;兩份摘要，結束碼取較差的。等名額卻什麼都沒跑的時間實測共 26.7 小時，是能省的上限。
3. 等合併順位時不再有「等不到就不拿鎖直接合併」。鎖在持有者結束時一定會還，所以等待上限改成 `slot_wait_seconds` 與 `issuer_timeout_seconds` 較長的那個;超過就停成 `env`。等待期間票被修改，這一輪不合併，重開一輪。
4. `tickets ready gN --page P`:回答過的頁不能再授權測試;重複授權同一個測試也算裁示;損壞的報告不再讓指令中止。
5. 紅燈原因保留空的預期值(`- []`);`tickets wait` 從第一次讀取失敗起算。
6. 記憶:每次執行的 cost 多一個 `failures`(失敗指令去掉名稱、路徑、數字後的樣子，最多五種);整理角色或模型記憶時，把至少 3 次執行且占 3% 以上的列給整理者。原因：代理只回報自己注意到的事，第 1 點那個錯沒有任何一條記憶提過。
7. 來源：第 2 至 5 點除了輕重測試之外，都是 Codex 和 Gemini 對 D-174 至 D-176 那幾批的第二意見;共 8 個不同的問題，全部處理(其中一個是補測試)。
8. #119:macOS 上，有設 `heavy_tests` 的專案在跑不是輕量的測試時，先喚醒螢幕並保持開著，跑完就放掉。原因：螢幕關著時瀏覽器畫面只有每秒 10 到 20 格，看時間的測試會誤紅。沒設 `heavy_tests` 的專案不受影響。沒有做成選項：它只在重的測試期間生效。
9. 驗證：全套 3685 個不同的測試，2 略過、0 失敗(一次跑完)；`tests/` 213 個通過(1 略過)。喚醒螢幕失敗的三種情況(馬上失敗、卡住、不能執行)用假程式實測，測試照常是綠、不會等;真的瀏覽器影格數還沒量。

## D-178(2027-01-01)能自動檢查的經驗，整理記憶時挑出來(直接改)

使用者原話：「Ok 把1 整進來」(指比較 noodle 後建議的第 1 項：經驗優先變成檢查，而不是筆記)。照 D-158 直接改。

1. 整理者交件可多帶 `checks`:程式不用判斷就能查出來、而且常犯或代價高的經驗，每次最多 3 條，寫明查什麼、什麼時候算失敗。
2. 這些建議寫成一頁給主線(`decision`、`audience: main`)，並記在 `memory/state.json` 的 `checks`(留最近 100 條)。同一個檢查、或同一檔案的同一條經驗，不重複提。
3. 不自動開票。那一行先留在記憶裡;檢查做好、有經驗說它存在了，整理者才刪那一行。原因：先刪會有一段時間既沒有記憶也沒有檢查。
4. 喚醒螢幕失敗時，在 stderr 記一行(D-177 第 8 點原本完全不留紀錄)。
5. 來源:noodle(MIT)的 `reflect` skill 先問「這能不能寫成 lint、腳本或執行時檢查」。只借做法，沒有拿程式碼。
6. 試跑(實測):用 KeepDAG 自己等著整理的兩份經驗(各 37 條)配 opus medium 各跑一次，結果沒有寫進記憶。專案記憶提出 3 條、開題者 1 條，都寫了查什麼、什麼時候算失敗，例如「測試 id 帶 `/` 或 `::` 就直接拒絕並印出正確寫法」。那幾條經驗都還在新檔案裡。
7. 驗證：全套 3694 個通過、2 略過、0 失敗(一次跑完)；`tests/` 213 個通過(1 略過)。
