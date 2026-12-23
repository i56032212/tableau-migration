# CLAUDE.md

自建平台取代 Tableau Server 與 Tableau Desktop。目標是「無痛移轉」：移轉後的數字可以驗證與 Tableau 相同。
對照的版本是公司目前的 Tableau 2021.2.7。功能的說明在 `README.md`，編輯器的涵蓋範圍在
`docs/editor-coverage.md`，伺服器端與 Tableau Server 的對照在 `docs/server-coverage.md`，還沒做與還沒驗證的在
`docs/backlog.md`。

## 目標與範圍（使用者的決定）

- 最終的樣貌與 Tableau 相同：部署報表的伺服器，加上安裝在電腦上的桌面版編輯器（不是瀏覽器編輯器）
- 桌面版編輯器要還原 Tableau 的功能，以 2022 年以前的版本（2021.2.7）有的功能為主
- 先以 1–2 份真實報表做試點，從頭到尾移轉並比對數字
- 做完並驗證過再回報，過程中不必逐步確認；只有不可逆或改變範圍的決定才先問
- 對使用者的回報、文件、註解、介面文字與提交訊息都用繁體中文；回報中引用網路資料時附上來源

## 安全規則（一律遵守）

- repo 維持 private：裡面會放公司的真實報表與資料
- 憑證不進 IR、git、記錄檔與對話：連線設定只寫 `${環境變數}` 的參照；桌面版的密碼存在作業系統的認證管理員
- 資料庫一律用唯讀的服務帳號連線
- Tableau Server 的盤點（`tools/tableau_server`）由使用者用自己的 PAT 執行：不要求、不經手權杖
- 使用者的 email 只用來辨識身分，不送到任何外部服務
- 網路或代理伺服器擋下的請求不繞過，回報給使用者

## 專案結構

```text
kernel/src/tmig/   核心函式庫：ir（模型）、parser（.twb／.twbx → IR）、formula、planner、sqlgen（IR → SQL、方言）、
                   data（Hyper 匯入、DuckDB、Live 連線、Initial SQL）、render（Vega-Lite）、verify、census、cli.py
kernel/schema/     IR 的 JSON Schema（由程式產生，不手改）
service/           FastAPI 查詢服務 tmig_service：檢視器的 API、身分驗證、權限、發布、排程、桌面版的本機引擎與編輯 API
web/               React＋TypeScript 的檢視器與編輯器；建置結果 web/dist 進版控
desktop/           桌面版：Tauri 外殼（Rust）、本機引擎的打包（PyInstaller）與冒煙測試
deploy/windows/    伺服器版的 Windows 離線安裝檔：服務主程式（Rust）、預設的 server.toml、NSIS、建置腳本與冒煙測試
tools/             連 Tableau Server 的工具（盤點、下載、抓預期結果、畫面比對）
fixtures/<報表>/    .twbx、golden IR、cases、mapping、預期結果、SQL 與規格快照
scripts/           check.py（一鍵檢查）、check_commit.py、regen_ir.py、示範報表的建置
```

流程：.twb／.twbx → IR（pydantic，`ir_version` 0.3）→ DuckDB SQL → 來源資料庫的方言（sqlglot）→ Vega-Lite →
檢視器／編輯器。核心函式庫不依賴服務與前端。規格文件「Tableau 移轉 規格」「桌面版編輯器規格」在 Claude Docs，
不在 repo 裡。

## 指令

```bash
uv sync                                         # 安裝 Python 3.12 與相依套件
uv run pytest -q kernel/tests/data/test_x.py    # 跑相關的測試（不要加 -n）
uv run ruff check --fix . && uv run ruff format . && uv run pyright   # lint、格式、型別
uv run python scripts/check.py                  # 一鍵檢查：ruff、pyright、完整的 pytest（約 25 分鐘）
uv run python scripts/check_commit.py --require-engines --log <檔案>   # 在另一個工作目錄測 HEAD
uv run python scripts/regen_ir.py               # IR 欄位異動後重新產生 Schema、範例 IR、golden IR
cd web && pnpm install --frozen-lockfile && pnpm build                # 建置檢視器（含 tsc 型別檢查）
uv run playwright install chromium              # 端到端測試用的瀏覽器
uv run python deploy/windows/build.py           # 伺服器版的 Windows 離線安裝檔（含冒煙測試；桌面版見 desktop/README.md）
```

- 需要外部引擎的測試（PostgreSQL、MySQL、Spark 等，見 `kernel/tests/engines.py`）沒有引擎時略過；設
  `TMIG_REQUIRE_ENGINES=1`（或 `check_commit.py --require-engines`）時改為失敗。有引擎的環境一律要求
- SQL 與 Vega-Lite 規格的快照有變更時：`TMIG_UPDATE_SNAPSHOTS=1 uv run pytest` 後逐一檢查差異再提交

## 工作流程（每個功能）

1. 實作，同時寫測試：核心的單元測試、服務的 API 測試，介面的變更加 Playwright 端到端測試
   （`service/tests/*_viewer.py`）。資料庫的行為盡量在真的 PostgreSQL、MySQL 上跑
2. 動到 `web/src` 時重新建置並提交 `web/dist`（CI 會檢查兩者一致）
3. 動到 IR 的模型時執行 `scripts/regen_ir.py`，檢查 git diff 只有新欄位
4. ruff、格式、pyright 全部通過
5. 更新文件：`README.md`（功能說明；推定的行為寫進「已知限制與待驗證」）、`docs/editor-coverage.md`、
   `docs/backlog.md`
6. 提交後跑完整的測試（`check_commit.py` 可以在背景跑，主目錄繼續工作），**通過之後才推上 main**；
   沒通過的 commit 不推
7. 除錯用的暫時測試檔用完就刪，不提交

## 寫程式的規則

- IR 是唯一的報表定義：解析器寫入，其他模組只讀，不回頭讀 .twb
- 不支援的元素寫進 IR 的 `unsupported`（影響數字）或 `ignored`（不影響數字），不默默丟棄
- 只送出確定語意相同的 SQL：方言轉不了的函式列為不支援，不送出可能算錯的 SQL
- Tableau 的行為查不到文件、只能推定時照做，但在 README「已知限制與待驗證」註明是推定的
- 沒有實機驗證過的（資料庫、Windows 安裝檔、與 Tableau 的畫面比對）在文件與回報中照實寫，不寫成已驗證
- 其餘見 README 的「開發規則」

## 目前的狀態（2026-11-25）

- Linux 上的完整測試（3573fd6）：2752 項通過、2 項略過（PostgreSQL、MySQL、Spark 實跑，略過的 2 項是沒有 Trino 與
  BigQuery 模擬器）
- Windows 上的完整測試（8794d80，2026-12-07；Windows 11、沒有資料庫引擎）：ruff、pyright 通過，pytest 3031 項通過、145 項略過
  （都是需要 PostgreSQL、MySQL、Spark、Trino、BigQuery 或認證管理員的，在 Windows 上還沒跑過）；前端可以建置。
  3573fd6 之後的 commit 只在 Windows 上測過，還沒在有引擎的 Linux 環境跑過
- 2026-11-21 使用體驗稽核找到的程式錯誤已修（01f6a4c 桌面版與核心、baf7d8b 伺服器端、ac93b7e 桌面版裡的確認、
  392a424 刪除可以復原、手機版面、畫圖的附註、框選與多行文字的列高）；修這幾批時看到的 10 項在 2026-11-22 修了
  （3b07205 第四批：編輯器跟上引擎的改變、觸控的工具提示、列高與欄寬、註解的排序、附註的名稱、簡報模式的 Esc；
  ca7583a 捲軸蓋住右邊的數字；6ec93f4 第五批：對話框裡的復原、釘住的工具提示中的工作表、簡報模式的 F7／Ctrl+H、
  篩選範圍的預設值、離散座標軸上的註解、標籤的位置與欄寬、錯誤訊息裡的內部代號）。還沒處理的，以及
  「與 Tableau 不同」的項目在 `docs/backlog.md`
- 2026-11-22 補 Tableau 缺口（第一批，232f545；408be66、a050f0c 是描述預測對話框的版面）：Relationship 跨資料表的計算、Data Blending 次要資料源的
  條件與 Top N 篩選和 LOD、標題中的表計算、預測結果與描述預測的摘要、Live 連線上的 RAWSQL、表頭與合計／總計的
  框線、.xls 的具名範圍、單張工作表分頁列印、在檢視上拖曳標題與圖例排序、「N 個 Null」的「篩選資料」。推定的部分
  與待驗證的在 README「已知限制與待驗證」與 `docs/backlog.md`；**待使用者確認**：標題中的量值在檢視中有多個值時
  Tableau 顯示「範圍」還是合計（`docs/backlog.md`「四、待決定」）
- 2026-11-23 補 Tableau 缺口（第二批，d349097、c6aa856）：LOD 維度中的 FIXED（世代分析）、叢集的類別變數與取消彙總、
  預測「自動」改用較細的細度（文件沒寫明的情況列為不支援）、標題中的 Measure Names／Values、故事點記下的排序與
  欄列架等狀態、合併集合（寫法取自公開報表）、背景圖片、依欄位的值排序時的圖例順序、拖曳 Measure Names 與分格標題、
  「清除排序」、列印所有頁面、整張的圖片與 PowerPoint、「更新中…」、標記的動畫（.twb 的動畫設定還沒解析，見
  `docs/backlog.md`）
- 2026-11-24 補 Tableau 缺口（第三批，d59cd74、2fcd576）：MODEL_QUANTILE／MODEL_PERCENTILE（線性迴歸）、預測選項的
  彙總依據、故事點加上的欄位與量值／Top N 篩選、顯示集合中的成員、分格與地圖上的背景圖片；以 GitHub 上的公開報表
  核對 .twb 的寫法（預測區間的名稱改正、框線確認）並解析動畫、表計算的自訂排序、篩選控制項的自訂、顯示歷程、Story
  的格式與分頁顏色；叢集對話框加入維度、「更新中…」的停止、折線與座標軸的動畫。Snow Sports 開啟後動畫是開
- GitHub Actions 目前沒有在跑（使用者決定先不處理）；Windows 上的測試與安裝檔的建置在本機做。這台電腦閒置時會進入
  新式待機：完整測試、建置等長時間的工作要先讓電腦保持喚醒（2026-11-23 有一次完整測試因待機跑了 14 小時並失敗）
- 桌面版安裝檔（2fcd576）：2026-11-24 在 Windows 本機重建，引擎的冒煙測試通過，放在 GitHub Release
  `desktop-v0.1.0-20261124`（預先發行版；安裝檔超過 100 MB、不進 git，見 `desktop/README.md`「發布安裝檔」）；在真正的視窗中驗證過補 Tableau
  缺口三批的項目與第四、第五批的項目（以 WebView2 的除錯埠與 Win32 操作，見 `docs/backlog.md`；觸控的工具提示只在
  瀏覽器的手機模擬上看過；F7、Ctrl+H 是從除錯埠送的按鍵，實體鍵盤會不會先被 WebView2 拿走沒有驗證；分頁列印
  沒有經過真正的列印對話框）。之前
  幾批在視窗裡驗證過版面、功能表、拉 dashboard、刪除後復原與確認用的訊息方塊。還沒有實際執行安裝檔，原生的選檔與
  存檔對話框也還沒驗證。建置的做法在 `desktop/README.md`；動到桌面版的流程後要在真正的視窗裡再驗證（瀏覽器裡的
  測試看不到外殼特有的行為：捲軸占的寬度就是在視窗裡才看到的）
- 離線安裝檔（8622057）：2026-11-25 建置伺服器版（`deploy/windows`：Windows Server 的服務，內含 Python、所有套件與
  資料庫驅動、Chromium）與桌面版（內含 WebView2 的離線安裝程式，引擎帶所有資料庫驅動），放在 GitHub Release
  `offline-v0.1.0-20261125`（預先發行版）。同一天在這台 Windows 11 上實際安裝驗證：伺服器版安裝成服務、查詢、重新啟動、
  升級與解除安裝都正常（驗證後已解除安裝）；桌面版更新了使用者在 `D:\TableauX\TmigDesktop` 的安裝並在視窗裡開報表。
  **還沒在 Windows Server 上安裝過**，驅動只驗證到載入。桌面版的離線安裝檔內附的 WebView2 離線安裝程式在公司內網的電腦上安裝失敗，
  2026-11-28 改成內附 WebView2 的固定版本（040b79e，完整測試 3029 項通過、145 項略過；安裝檔放在 GitHub Release
  `offline-v0.1.0-20261128`（預先發行版）；不必安裝 WebView2；還沒在內網電腦上驗證，見 `desktop/README.md`）。見 README「伺服器的安裝（Windows）」與 `docs/backlog.md` 第三部分的 11
- 安裝檔的容量（2026-12-06，c4aecbb、8794d80）：桌面版離線安裝檔 514.9 → 485.7 MiB、伺服器版 314.0 → 296.9 MiB（LZMA 字典加大到 64 MB、
  不收執行時用不到的檔案）；桌面版一般安裝檔（不含 WebView2）186.2 MiB，離線安裝檔的六成是 WebView2 固定版本。
  桌面版安裝後 882 → 747 MiB（引擎不收重複的 DLL、不帶沒有程式用到的 pyarrow Flight），安裝程式再以 NTFS 的壓縮存放
  （`compact /EXE:LZX`，`desktop/src-tauri/windows/hooks.nsh`），磁碟上約 276 MiB（含 WebView2 約 684 MiB）。驗證到冒煙測試、
  `deploy/windows/check_installer.py`（安裝檔完整解開、逐檔比對）、以測試用的小安裝程式執行安裝掛鉤、壓縮過的引擎與
  WebView2 在視窗裡開報表。三份安裝檔（桌面版離線、桌面版一般、伺服器版）2026-12-07 經使用者同意放在 GitHub Release
  `offline-v0.1.0-20261207`（預先發行版）；**這幾份安裝檔還沒實際安裝過**，NTFS 壓縮在 Windows 10、機械硬碟
  與冷啟動的表現還沒驗證。試過沒用的（BCJ 濾鏡）、沒有動的（WebView2 的檔案、botocore 的服務定義）與各部分的大小在
  `desktop/README.md`「安裝檔的容量」；要再小得少帶東西（用不到的驅動等），由使用者決定（`docs/backlog.md`「四、待決定」）
- 2026-12-19 開始依 `docs/server-coverage.md`「十四、對移轉影響最大的差異」修伺服器端與 Tableau Server 的差異。第一批：
  檢視的網址參數篩選（`?Region=West`，`tmig.verify.cases.url_state`）與工具列的「分享」（連結帶著目前的檢視狀態，
  `:share`），以及 Tableau 舊連結的路徑（`/views/<workbook>/<view>`、`/#/views/…`）換到對應的 view
  （`tmig_service.tableau_links`；有 Tableau Server 匯出的網址名稱時以它為準，沒有時依名稱推定）。規則依對 Tableau 的
  了解實作，**沒有與 Tableau 並排比對，也沒有拿公司真正的連結試過**。順便修了檢視器頁面的快取標頭（升級後不會拿到舊頁面）。
  第二批：首頁依 Project 瀏覽（`/?project=<代號>`、`GET /api/home/projects`）、排序（名稱、擁有者、最近修改、檢視次數）、
  每份報表的 Project／擁有者／修改時間／檢視次數、報表頁（`/w/<報表>/views`、`GET /api/workbooks/{wb}/summary`）、
  整份報表加入我的最愛與在首頁移除、瀏覽器分頁的標題；還沒有縮圖與格狀的檢視，報表多（幾百份）時沒有看過。
  第三批：報表頁的「管理」——擁有者與 Project 的負責人自己改名、移動、換擁有者、設權限、刪除，以及替報表排萃取更新
  （`GET /api/reports/{報表}/manage`、`/extract-tasks`；改名與換擁有者誰能做是推定的，見 README「已知限制與待驗證」）。
  第四批（管理面）：權限對話框裡的「有效權限」（`GET /api/admin/effective`、`tmig.access.permissions.explain`）、
  站台管理的「使用統計」分頁、使用者的「編輯」（顯示名稱與 email）。
  第五批（檢視者可以改的篩選與排序，B8、B9、B11、B26、B27）：相對日期與萬用字元比對的篩選卡可以改、依公式的條件
  篩選是成員清單（條件照樣套用）、篩選卡的選單（顯示的值、包含／排除；IR 新欄位 `ControlOptions.menu_exclude`）、
  座標軸與 Measure Names 量值標題的排序圖示（`tmig.planner.viewsort`、`QueryState.sorts`，render 回應的 `sorting`）、
  點色彩圖例醒目提示。檢視狀態只帶結構化的值，不帶公式。依 Tableau 目前版本的說明文件做（來源在 README「已知限制與
  待驗證」的「檢視者改篩選與排序」）。
  第五批的補齊（2026-12-20）：維度成員標題的排序圖示（IR 新欄位 `Sort.scope`，SQL 多一層 `sort_scope`）、欄位標籤的
  排序選單與多層列標題的欄位標籤、作者關掉排序控制項（`<hide-sort-controls />` → `Worksheet.sort_controls`）、圖例上的
  醒目提示按鈕與雙向（預設照 .twb 裡有沒有自動產生的醒目提示動作——文件說雙向是預設，與公開的檔案不一致，照檔案
  推定）、形狀的圖例可以點、相對日期實際的日期範圍（render 回應的 `relative_dates`）、卡片類型是萬用字元比對的篩選
  （控制項類型 `wildcard`）、篩選卡選單的「顯示的值」記進檢視狀態。推定的與還差的（作者在 Tableau 存下的「從標題
  排序」沒有 .twb 樣本、解析不出來等）在 README 同一段與 backlog。這一批只在瀏覽器（Chromium）裡看過，
  **桌面版的視窗裡還沒有驗證、安裝檔也沒有重建**；畫面與 Tableau 的對照頁給了使用者確認（`.claude/review/`，不進版控）。
  第六批（2026-12-20，站台管理照 Tableau Server 的結構）：左邊的導覽列（內容、使用者、群組、排程、工作、站台狀態；
  `/admin/<區域>/<分頁>`，舊網址照樣可以用）、使用者／群組／排程／工作的清單勾選後用「動作」選單一次處理多個、每一列的
  「…」選單（`web/src/adminList.tsx`）、工作分成萃取更新／訂閱／資料警示三個分頁、整個排程立即執行
  （`POST /api/admin/schedules/{id}/run`）、背景工作依類型與結果篩選；順便修了警示清單顯示報表代號（`report_name`、
  `view_name`）、執行紀錄的說明帶程式的例外名稱與 `--mail`（`tmig.schedule.runner.failure_text`）、排程器沒有執行時
  直接顯示命令列。依 Tableau Server 目前版本的說明文件做，導覽列的位置與順序是推定的（那一頁文件抓不到），見 README
  「已知限制與待驗證」的「站台管理的版面與操作方式」；權限對話框、內容清單、匯入使用者還沒動。
  第六批的重做（2026-12-21，使用者看過之後說與 Tableau Server 差太多）：改成對照說明文件裡的畫面截圖
  （`help.tableau.com/current/server/en-us/` 的 `users_view`、`navigate_admin_settings`、
  `server_backgrounder_job_management`、`schedule_manage_create`、`adminview` 等頁；**目前版本**的畫面，不是 2021.2）
  重做版面：淺灰的導覽列（首頁、探索｜使用者、群組、排程、作業、工作、站台狀態、設定；圖示、可以收合）、上方的搜尋與
  登入的人、白底與細的大字標題加數量、清單的工具列（「全選」，選取之後才有「清除全部」「已選取 N 個項目」「動作」）、
  名稱前面的圖示與後面一欄的「…」、欄名排序、右上的篩選按鈕與篩選面板、作業頁（`/admin/jobs`，原本是站台狀態的
  背景工作）、站台狀態改成分析的清單、設定頁（`/admin/settings`，排程的時區與同時執行的上限移到這裡）、探索（內容）
  每一列改用「…」選單、對話框的按鈕靠右；權限對話框改成規則列與能力的格子（點一下在未指定／允許／拒絕之間切換，
  `permissions` 那一頁；Project 的對話框有內容類型的分頁，有效權限在規則下面）。之後做管理頁面先看 Tableau 實際的畫面
  （說明文件裡的截圖），不要只照文字；還差的（有效權限的格子、群組與使用者自己的頁面）在 backlog。
  首頁、探索與報表頁（2026-12-21，同樣先看了說明文件「Tour Your Tableau Site」的畫面）：整個站台共用的外框
  （`web/src/Shell.tsx`：導覽列——首頁、探索，站台管理員在分隔線下面有管理的區域——與上方的搜尋、登入的人；右上的圓形
  標記是「我的訂閱」「桌面版的登入」的選單）、首頁改成我的最愛／最近檢視／報表的卡片、新的探索頁（`/explore`：
  內容類型、Project 的頁面 `?project=`、排序、搜尋 `?q=`、清單上的星號；之前的 `/?project=`、`/?q=` 會換過來）、
  報表頁改成圖示＋名稱＋星號、詳細資料、一排動作的按鈕與分頁（檢視、資料源、萃取更新），都在 `web/src/Site.tsx`；
  站台管理原本的「探索」改叫「內容與權限」（`/admin/content`）；路徑與連結的共用函式搬到 `web/src/nav.tsx`。桌面版
  不用這個外框（起始頁還在 `App.tsx` 的 `Home`，拿掉了伺服器才有的部分）。沒有縮圖、格狀的檢視、清單上的勾選與
  「…」，檢視器還是自己的工具列；只在瀏覽器（Chromium）裡看過，**桌面版的視窗裡沒有驗證、安裝檔沒有重建**。
  內容的管理併進探索（2026-12-21，先看了說明文件「Manage Web Content」的畫面）：探索的清單每一列名稱後面的「…」選單、
  勾選之後的「動作」（移動、權限、變更擁有者、刪除）、清單上面的「新增」（Project、發布資料源），報表頁與 Project 頁
  標題旁邊的「…」（報表頁原本那一排按鈕拿掉了；報表多了下載與版本紀錄），都由 `web/src/ContentManage.tsx` 的
  `useContentManage` 提供；能做什麼由伺服器決定（`GET /api/manage/reports`），什麼都不能做的人看不到。站台管理的
  「內容與權限」頁面拿掉（`/admin`、`/admin/content` 換到探索），站台管理員在探索看得到每一個 Project；資料源的管理
  搬到資料源頁面每一列的「…」。只在瀏覽器（Chromium）裡看過，桌面版的視窗裡沒有驗證、安裝檔沒有重建。
  Project 的負責人管理 Project（2026-12-22，依說明文件「Manage Permissions with Projects」與「Add Projects and Move
  Content Into Them」的文字）：Project 或上層的擁有者與 Project Leader——站台角色要能發布——可以在探索管理自己負責的
  Project（改名、設權限、在裡面新增 Project、移到自己負責的另一個 Project、刪除巢狀的）；最上層的 Project 只有
  站台管理員能新增與刪除，換擁有者只有現在的擁有者與站台管理員，新的擁有者要有能發布的站台角色；上層鎖定權限
  （含巢狀）時巢狀 Project 的權限要在上層設定。伺服器是 `/api/admin/projects` 放寬加上 `GET /api/manage/projects`、
  `GET /api/projects/{id}/manage`；核心的 `Permissions.leads`（原本的 `_is_leader`）。移動 Project 要目的地的負責人、
  不能發布的 Project Leader 不能管理是**推定的**（README「已知限制與待驗證」）；還沒發布的 Tableau workbook
  仍然只有站台管理員。只在瀏覽器（Chromium）裡看過。
  資料源併進探索、擁有者自己管理（2026-12-22，依說明文件「Manage Content Ownership」與 Permissions 的「Move content」）：
  資料源列在探索的清單（`/explore?type=datasources`、Project 的頁面與搜尋；之前的 `/datasources` 會換過去），
  名稱連到新的資料源頁（`/datasources/<資料源>`，`web/src/DatasourcePage.tsx`：用到的報表、欄位、版本）；擁有者、
  所在 Project 的負責人與站台管理員用每一列的「…」、勾選之後的「動作」與資料源頁的「…」改名、移動、設權限、
  換擁有者、刪除（`useContentManage` 的 `datasource` 類；`GET /api/manage/datasources`、
  `GET /api/datasources/{id}/manage`，`PATCH /api/datasources/{id}` 放寬）。新的擁有者要能發布；擁有者要能發布到
  目的地才能移動，Project 的負責人只能移到自己負責的 Project；鎖定權限的 Project 裡只有負責人與站台管理員能設
  資料源的權限（Tableau 是在 Project 上設資料源的範本，這裡沒有，**做法不同**）；改名誰能做是**推定的**。站台管理
  刪除使用者與 Project 時也看資料源。只在瀏覽器（Chromium）裡看過。
  資料源的萃取更新（2026-12-22，依說明文件「Refresh Data on a Schedule」「Quick Start: Refresh Extracts on a Schedule」
  「Manage Tasks」，對話框先看了第一頁的畫面）：資料源的擁有者、所在 Project 的負責人與站台管理員替萃取型的資料源
  排萃取更新——選單的「重新整理萃取…」（清單每一列與資料源頁的「…」、勾選一個之後的「動作」；
  `web/src/ReportManage.tsx` 的 `ScheduleExtractDialog`：排程的清單、完整／增量的單選）與資料源頁的「萃取更新」分頁
  （`useExtracts`，報表頁共用）；伺服器是 `GET /api/datasources/{id}/extract-tasks`，`/api/admin/extract-tasks` 與
  立即執行對 `pds:<資料源>` 放寬（`schedule_router` 的 `source_access`、`datasource_api.manages`）；優先順序只有
  站台管理員能設定（報表的也是）。Project 的負責人可以排是**推定的**；沒有 Tableau 對話框的「立即重新整理」
  （沒有排程也更新一次）、一次只能排一個、**報表的選單還沒有這一項**。只在瀏覽器（Chromium）裡看過，排的工作
  沒有實際執行過（排程器沒有啟動）。
  報表的選單與立即重新整理（2026-12-23，補上一批還差的兩項；對話框的兩個分頁看了「Refresh Data on a Schedule」的
  畫面，另依「Permission Capabilities and Templates」「Server Settings」的文字）：有萃取的報表，選單也有
  「重新整理萃取…」（`/api/manage/reports` 的 can 多了 `extract`，`admin_router` 的 `has_extract`）；對話框
  （`ScheduleExtractDialog`）改成兩個分頁——「立即重新整理」（Tableau 的 Refresh Now：不必先排程，排進排程器的
  佇列更新一次；`POST /api/reports/{id}/refresh-extracts`、`/api/datasources/{id}/refresh-extracts`）與「排程」；
  報表頁與資料源頁的「萃取更新」分頁多了「立即重新整理…」與上一次的結果。立即重新整理不是排程資料裡的工作：
  佇列裡的 id 是 `extract:now:<full|incremental>:<報表或 pds:資料源>`，排程器執行時才由
  `tmig.schedule.runner.once_job` 組出來（`Scheduler` 的 `once`、`Job.once`；不排定下次執行、不計連續失敗，失敗時
  照樣通知擁有者，成功之後資料警示照樣檢查）。「立即重新整理」分頁的內容、預設開在哪個分頁、誰能做是**推定的**；
  沒有 Refresh Extracts 的能力與關掉手動執行的設定（Tableau 的 Run Now）、一次只能一個。只在瀏覽器（Chromium）裡
  看過；測試裡的排程器執行過立即重新整理的要求，但萃取更新本身是假的處理程式。
  匯入使用者與 PDF 直接下載（2026-12-23，H3、C9、B20；依說明文件「Import Users」「CSV Import File Guidelines」
  「Export Views from Tableau」與「Create a Dashboard」的下載物件，匯入的選單與對話框先看了「Import Users」的畫面）：
  站台管理＞使用者的「新增使用者」改成選單（建立新使用者、從檔案匯入使用者），匯入 Tableau Server 格式的 CSV
  （`tmig.access.user_import`、`POST /api/admin/users/import`，`web/src/Admin.tsx` 的 `ImportUsersDialog`）：有問題的行
  略過、結果列出建立／更新／沒有變更與略過的原因；**密碼那一欄不使用、不儲存、不寫進記錄**（平台沒有本機密碼）。
  檢視器的「匯出＞PDF…」開「下載 PDF」對話框（包含、縮放、紙張大小、方向；`web/src/PdfDownload.tsx`），伺服器沿用
  訂閱的 `Renderer`（查詢服務的行程裡第一次用到才啟動內部服務與 Chromium）以登入者的身分、帶著畫面上的檢視狀態
  （頁面載入前放進 `window.tmigViewState`）印成 PDF 直接下載（`tmig_service.pdf_export`、
  `POST /api/workbooks/{報表}/pdf`，`/access` 的 `export_pdf`）；多個 view 接成一份，dashboard 的「匯出 PDF」按鈕
  也直接下載。原本的頁面設定加列印還在，選單上叫「列印…」（選項的值 `print`；沒有 `export_pdf` 時——桌面版、
  伺服器沒有 Playwright——叫「PDF（列印）」），Story 的 PDF 仍然走列印。新使用者沒有寫角色時是未授權、System 當成
  站台管理員、標題列會略過，PDF 對話框的選項、預設與按鈕是**推定的**（文件沒有列）；沒有與 AD 同步。只在瀏覽器
  （Chromium）裡看過、只看過 Windows 上 Chromium 產生的 PDF，伺服器版的安裝檔沒有重建。
  報表的網址代號（2026-12-21 使用者決定）：只留名稱裡的英數字（`tmig_service.store.new_id`、`url_name`；「Superstore 銷售」
  是 `/w/superstore`，一個英數字都沒有的名稱是 `report`、`report_2`…），只影響之後發布的，已經發布的不變。
  完整測試（都在這台 Windows 上、沒有資料庫引擎，略過的 145 項是需要引擎或認證管理員的）：6f7b4fc 3042 項通過、
  ae48ba0 3049 項、c767f55（第二、三批）3056 項、1de8b94（第四批與兩個小修正）3059 項、69f27ec（第五批）3082 項、ab54348（第五批的補齊，2026-12-20）3232 項通過
  （516364f 有 1 項沒過——新按鈕的淡入轉場被算成進行中的動畫——ab54348 修掉）、a43621d（第六批，2026-12-21）3232 項通過
  （aa77594 有 1 項沒過——檢視器「套用」按鈕的測試等到的是頁面剛開時的那一次 render，是測試的時序問題、單獨跑都通過，
  a43621d 改測試；第六批只在瀏覽器（Chromium）裡看過，安裝檔沒有重建）、5d84be4（報表的網址代號）3233 項通過、
  2157865（第六批的重做）與 73f27ae（權限對話框）各 3233 項通過、a70266e（首頁、探索與報表頁）3233 項通過、
  f2a28d7（內容的管理併進探索，2026-12-22 跑完）3234 項通過、1f4dea6（Project 的負責人管理 Project，2026-12-22）3236 項通過、
  fa88ff2（資料源併進探索、擁有者自己管理，2026-12-22）3238 項通過（2664c4f 有 1 項沒過——探索的搜尋沒有結果時的
  提示多了「資料源」，`test_viewer_tools` 還在等舊的文字——fa88ff2 改測試）、b6f0656（資料源的萃取更新，2026-12-22）
  3240 項通過、fd8d26f（報表的選單與立即重新整理，2026-12-23）3243 項通過、
  b12a013（匯入使用者與 PDF 直接下載，2026-12-24 跑完）3258 項通過；
  7266c18、a7e28d1、25d74d4 沒有單獨跑，由後面的 commit 一起測。**這幾批都還沒在有引擎的 Linux 環境跑過，也沒有與 Tableau Server 並排比對**。
  還沒做的（依第十四節）：與 AD 同步（H3 還差的）、
  內嵌與 API、維運；依檢視者身分連資料庫與 Web 編輯要使用者先決定。
  每修一批要同步更新 `docs/server-coverage.md` 的那幾列與開頭的統計
- **GitHub 上的 repo 是公開的**（2026-10-26 建立時就是公開，與上面安全規則的「維持 private」不同）。2026-11-25 告知
  使用者後，使用者決定照樣把離線安裝檔發布到公開的 Release；repo 的公開與否由使用者決定，不要自己改，也不要在
  回報中說它是 private
- `scripts/regen_ir.py`、`scripts/check_commit.py` 在 Linux 與 Windows 上都跑過
- 接下來的工作與待決定的事項見 `docs/backlog.md`
