# 報表桌面版（D0）

裝在作者電腦上的桌面應用程式：開啟 Tableau 的 .twbx／.twb 或平台的報表套件 .tmigx，以平台的引擎檢視與查詢，
另存成報表套件，登入伺服器、發布與從伺服器開啟。規格見 Claude Docs 的「桌面版編輯器規格」；
這是第一階段的骨架（D0），編輯在 D1 之後。

```
desktop/
├── src-tauri/        外殼（Tauri 2，Rust）：啟動本機引擎、主視窗、選檔與存檔對話框（沒有原生選單，功能表列在頁面裡）
├── ui/index.html     引擎就緒前的啟動畫面
└── engine/           本機引擎的打包：entry.py（進入點）、tmig-engine.spec（PyInstaller）、smoke.py（冒煙測試）
```

## 運作方式

1. 外殼啟動本機引擎 `tmig desktop serve --port 0 --clean --exit-with-parent --workspace <工作區>`
   （安裝後是 `resources/engine/tmig-engine.exe`），從標準輸出讀第一行 JSON：`{"event":"ready","port":…,"token":…}`
2. 主視窗開啟 `http://127.0.0.1:<埠號>/?token=<權杖>`；引擎把權杖換成 cookie，之後只接受帶權杖的本機請求
3. 檢視器在桌面版模式（`/api/me` 的 mode 為 desktop）多了「開啟檔案…」「儲存」「另存新檔…」「關閉」；
   功能表列在頁面裡（外殼沒有原生選單，與 Tableau Desktop 相同只有一排）；檔案指令的快捷鍵
   （Ctrl+O、Ctrl+S、Ctrl+Shift+S、Ctrl+W）也由檢視器處理，呼叫 `window.tmigDesktop`
4. 外殼結束時關閉引擎；外殼異常結束時標準輸入關閉，引擎也會自行結束
5. 只執行一份：工作區只有一個，再次啟動時把已開著的視窗帶到前面，不會啟動第二個引擎

## 伺服器（登入、發布、從伺服器開啟）

1. 伺服器 → 登入…（或首頁的「登入伺服器」）：輸入伺服器網址；桌面版開啟系統瀏覽器到伺服器的核准頁，
   以平常的方式登入伺服器後按「允許」，瀏覽器導回本機引擎（`/desktop-auth/callback`），引擎換得權杖
2. 權杖存在 Windows 的認證管理員（`tmig-desktop:<伺服器網址>`），設定檔 `desktop-server.json` 只記網址與帳號；
   伺服器 → 登出 時在伺服器撤銷並刪除
3. 發布到伺服器…：選 Project 與名稱（或覆蓋從伺服器開啟、發布過的那一份），先在這台電腦檢查每張工作表，
   存成報表套件上傳，伺服器再檢查一次；伺服器上已有別人發布的新版本時列出差異，由作者決定覆蓋
4. 從伺服器開啟…：列出有權限下載的報表，下載後開啟並記下版本（之後發布以這一版為基準）
5. 發布資料源…（或資料源分頁的「發布到伺服器…」）：選報表中的資料源、Project 與名稱，存成資料源套件（.tmigds：
   定義、用到的參數與萃取）上傳；已經連到伺服器上的資料源時預設覆蓋它。「報表改用發布的資料源」時，之後發布的
   報表在伺服器上直接使用伺服器上的資料源

連線用作業系統的憑證存放區（公司內部 CA 簽發的伺服器憑證不必另外設定）；代理伺服器依系統設定
（Windows 的網際網路選項，或 `HTTPS_PROXY` 等環境變數），本機的網址與例外清單（Windows 的「不使用 Proxy 伺服器的位址」、
`NO_PROXY`）中的伺服器直接連線。

開啟的檔案會複製到工作區（`%LOCALAPPDATA%\tw.tmig.desktop\workspace`），原始檔不會被鎖住或改動；
引擎的記錄寫在應用程式的記錄資料夾（`engine.log`）。資料庫的帳號密碼不會寫進報表套件。

## 安裝檔

CI 的 desktop 工作流程（`.github/workflows/desktop.yml`）在 Windows 上打包並產生 NSIS 安裝檔，
在該次執行的 Artifacts 下載 `TmigDesktop-windows-installer`。安裝在使用者自己的資料夾，不需要系統管理員權限；
需要 WebView2（Windows 10／11 通常已內建，沒有時安裝程式會下載）。

本機引擎帶著所有資料庫驅動（kernel 的 optional-dependencies：PostgreSQL、Oracle、SQL Server、MySQL、Databricks、
Snowflake、Redshift、Trino／Presto、Athena、BigQuery、Teradata、Hive／Impala、Db2、SAP HANA），冒煙測試逐一檢查；
PyInstaller 不會自動帶上的 Db2 clidriver 與 Teradata 的原生程式庫由 `tmig-engine.spec` 與執行期掛鉤
`rthook_ibm_db.py` 帶上。冒煙測試載入模組時每個模組各用一個新的程序：同一個程序裡先載入的套件會讓後面的套件
找得到它的 DLL，一起載入會測不出少了檔案。

**離線安裝檔**：給不能連網路的電腦（例如公司內網）。以 `src-tauri/tauri.offline.conf.json` 建置時，安裝檔內附
WebView2 的固定版本（Fixed Version），裝在程式資料夾的 `webview2-fixed`，程式啟動時由 Tauri 設定
`WEBVIEW2_BROWSER_EXECUTABLE_FOLDER` 指向它。完全不必安裝 WebView2，不受群組原則或資安軟體擋下 WebView2 安裝的影響。
（之前內附的是 WebView2 的離線安裝程式，以一般使用者的權限在 `%TEMP%` 執行，公司內網的電腦上安裝失敗。）

固定版本要先從 Microsoft 的 WebView2 下載頁（https://developer.microsoft.com/microsoft-edge/webview2/ 的「Fixed Version」，
選 x64）下載 `.cab`（要接受授權條款），以 `expand` 解開，把裡面的資料夾改名成 `src-tauri/webview2-fixed`（不進版控）。
不要用檔案總管解壓縮，Microsoft 說資料夾結構可能不對：

```powershell
expand Microsoft.WebView2.FixedVersionRuntime.<版本>.x64.cab -F:* $env:TEMP\wv2
Move-Item $env:TEMP\wv2\Microsoft.WebView2.FixedVersionRuntime.<版本>.x64 desktop\src-tauri\webview2-fixed
cd desktop; pnpm tauri build --config src-tauri/tauri.offline.conf.json
```

產生的檔名與一般的相同（`TmigDesktop_<版本>_x64-setup.exe`），發布時改名成 `TmigDesktop_<版本>_x64-offline-setup.exe`。
安裝掛鉤 `src-tauri/windows/offline-hooks.nsh` 在安裝後以 `icacls` 讓「ALL APPLICATION PACKAGES」與「ALL RESTRICTED
APPLICATION PACKAGES」可以讀取這個資料夾：Microsoft 的說明是 Windows 10 上未封裝的程式使用固定版本 120 以後的版本必須這樣做
（https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution ）。

代價：固定版本解開後約 945 MB（158.0.4370.45；安裝後以 NTFS 的壓縮存放，磁碟上約 408 MiB），安裝檔約 486 MiB（其中 WebView2 約 300 MiB，見下面「安裝檔的容量」）；內附的 WebView2 **不會自動更新**，資安更新要靠重新建置、
發布安裝檔；固定版本不能從網路磁碟或 UNC 路徑執行（使用者資料夾被導到網路磁碟的電腦不能用）。

### 安裝檔的容量

2026-12-06 縮小之後（都在 Windows 11 上建置；括號內是之前的大小，MiB）：

| 安裝檔 | 安裝檔 | 安裝後的大小 | 安裝後在磁碟上（NTFS 壓縮） |
| --- | --- | --- | --- |
| 桌面版離線安裝檔（含 WebView2 固定版本） | 485.7（514.9） | 1,692（1,822） | 約 684 |
| 桌面版一般安裝檔（不含 WebView2；引擎帶所有資料庫驅動） | 186.2 | 747（2026-11-25 的引擎 882） | 約 276 |
| 伺服器版離線安裝檔（`deploy/windows`） | 296.9（314.0） | 1,284（1,392） | 不壓縮 |

已經有 WebView2 的電腦（Windows 11、更新過的 Windows 10）用一般安裝檔就可以，安裝時也不必連網路；離線安裝檔多出來的
約 300 MiB 都是 WebView2，只有沒有 WebView2 又不能連網路的電腦才需要。

做了的事：

- **安裝後以 NTFS 的壓縮存放檔案**（`src-tauri/windows/hooks.nsh` 的安裝後掛鉤，`compact /C /S /EXE:LZX`；Windows 10
  以後給不會再改的執行檔用的壓縮，讀取時由檔案系統解開）：不刪任何檔案，引擎在磁碟上 739 → 268 MiB，WebView2 固定版本
  945 → 408 MiB（改用 XPRESS16K 是 345 與 502 MiB）。檔案總管的「大小」與「設定＞應用程式」顯示的大小不變，少的是
  「磁碟大小」。在這台 Windows 11 上：壓縮後引擎的冒煙測試通過；離線版的主程式以壓縮過的引擎與 WebView2 在視窗裡
  開報表、查詢正常（WebView2 的程序確實從壓縮過的資料夾啟動）；機器閒置時引擎啟動到就緒 2.0–2.6 秒、開報表並查詢
  1.2–1.5 秒，壓縮與否（LZX、XPRESS16K、不壓縮）量不出差別。安裝多花一、兩分鐘。不是 NTFS、Windows 10 之前或被原則
  擋下時 compact 失敗，檔案照原樣放著、不影響安裝。**還沒驗證的**：重新開機後第一次啟動的時間（這裡量到的都不是
  冷啟動）、機械硬碟與較慢的電腦；掛鉤本身以測試用的小安裝程式實際執行過（安裝後檔案是壓縮的、離線版 WebView2
  資料夾的權限照樣設定），真正的安裝檔還沒有安裝過
- **LZMA 的字典加大到 64 MB**（同一個檔；NSIS 預設 8 MB，伺服器版本來就是 64 MB）：桌面版安裝檔變小主要靠這一項。
  以 liblzma 比較 8 與 64 MiB 的字典：引擎 198.7 → 187.9 MiB、msedge_renderer.dll 77.0 → 74.4 MiB（小 3%–5%）。
  安裝時解壓縮多用 56 MB 的記憶體
- **執行時用不到的檔案不收**：Cython 的原始檔與產生的 C、C／C++ 標頭、連結用的 `.lib`、套件自己的測試（引擎 28 MiB；
  伺服器版另外不放 Python 的 `include`、`libs`、ensurepip 與 numpy、pandas 等的測試，見 `deploy/windows/build.py` 的
  `prune_unused`：python 資料夾 1,116 → 1,008 MiB）。伺服器版安裝檔變小靠這一項
- **引擎不帶 pyarrow 的 Flight 與 Substrait**（18 MiB）：平台與所有驅動都沒有用到（只有 `pyarrow.flight`、
  `pyarrow.substrait` 自己載入那幾個 DLL），`import pyarrow.flight` 在桌面版裡會失敗。伺服器版照樣帶著
- **引擎不收重複的 DLL**：PyInstaller 的掛鉤把套件的 DLL 收在套件的資料夾，分析相依性時又在根目錄放一份（Arrow、
  OpenBLAS、PROJ 等，85 MiB）。`tmig-engine.spec` 讀每個 .pyd／DLL 的匯入表，根目錄的那一份只有別的套件也要從
  根目錄載入時才留著（`msvcp140-<雜湊>.dll`：GDAL、thrift、Snowflake 共用 numpy.libs 的那個檔名）。**這一項不會讓
  安裝檔變小**（NSIS 本來就把內容相同的檔案只存一份），少的是安裝後的大小：引擎連同上面兩項由 869 降到 739 MiB

容量花在哪裡（各部分分開以 LZMA、64 MiB 的字典壓縮的估計值，MiB）：

| 部分 | 壓縮後 | 在哪一份 |
| --- | --- | --- |
| WebView2 固定版本（msedge.dll 115、msedge_renderer.dll 74、resources.pak 32、語系檔 21、Widevine 16） | 309 | 桌面版離線 |
| Chromium（訂閱的 PNG、PDF） | 81 | 伺服器版 |
| Hyper API（hyperd.exe；.twbx／.hyper 的萃取匯入） | 40 | 兩份 |
| Playwright（node.exe；訂閱） | 24 | 伺服器版 |
| pyarrow | 15 | 兩份 |
| Db2 的 clidriver | 15 | 兩份 |
| botocore（AWS 的服務定義，本身已經壓縮過；Athena、Redshift 的 IAM 驗證用） | 15 | 兩份 |
| GDAL 等（pyogrio.libs） | 14 | 兩份 |
| DuckDB | 10 | 兩份 |
| 平台本身（主要是內建的地名資料） | 10 | 兩份 |
| Teradata | 9 | 兩份 |
| Snowflake | 7 | 兩份 |

試過而沒有採用的：

- **執行檔專用的前置濾鏡（x86 BCJ）**：以 liblzma 的 BCJ＋LZMA2 壓 msedge_renderer.dll、hyperd.exe、
  chrome-headless-shell.exe、node.exe，只比 LZMA 小 0.1%–3%（74.4 → 74.3、34.0 → 33.6、62.4 → 62.0、22.2 → 21.5 MiB）；
  NSIS 也沒有內建，不值得為它改安裝的方式
- **刪 WebView2 固定版本裡的檔案**（語系檔、Widevine 等）：Microsoft 的文件寫固定版本的檔案要全部放進應用程式
  （https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution ，2026-12-06 查閱），沒有說可以刪，不動
- **只留用得到的 AWS 服務定義**（botocore 有 436 個服務）：驅動與 botocore 的憑證流程以變數指定服務名稱，
  哪些會被用到無法完全確定，這裡又沒有 AWS 可以實測，不刪

要再小只能少帶東西（WebView2、用不到的資料庫驅動、訂閱用的 Chromium），見 `docs/backlog.md`「四、待決定」。
各驅動在引擎裡的大小（NTFS 壓縮之前，MiB）：Db2 的 clidriver 83、Teradata 34、Snowflake 28、AWS（botocore 等）19、
BigQuery（grpc 等）13、SAP HANA 9、PostgreSQL 7、SQL Server 5、Oracle 5；合計約 200，其餘的驅動是純 Python（在引擎的
執行檔裡，各不到 1 MiB）。

### 在 Windows 本機建置安裝檔

GitHub Actions 沒有在跑時，可以在 Windows 電腦上自己建。需要 Rust（`winget install --id Rustlang.Rustup -e`）與
Visual Studio Build Tools 的 C++ 工作負載（`winget install --id Microsoft.VisualStudio.2022.BuildTools -e
--override "--passive --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"`，
約 9 GB，安裝時要系統管理員確認；公司用途要留意 Visual Studio 的授權）。步驟與 CI 相同，在 repo 根目錄：

```bash
cd web && pnpm install --frozen-lockfile && pnpm build && cd ..      # 檢視器（web/dist 已是最新時可以略過）
# 打包用另一個環境（含所有資料庫驅動），不動開發用的 .venv（裝了驅動之後，測驅動沒有安裝時的測試會不一樣）
export UV_PROJECT_ENVIRONMENT=desktop/engine/build/venv UV_PYTHON_PREFERENCE=only-system
uv sync --frozen --no-dev --all-packages --all-extras --python 3.12
uv run --no-sync --with pyinstaller pyinstaller desktop/engine/tmig-engine.spec --distpath desktop/engine/dist --workpath desktop/engine/build/pyinstaller --noconfirm
unset UV_PROJECT_ENVIRONMENT UV_PYTHON_PREFERENCE
python desktop/engine/smoke.py desktop/engine/dist/tmig-engine/tmig-engine.exe fixtures/superstore_demo/superstore_demo.twbx
cd desktop && pnpm install --frozen-lockfile && pnpm tauri build     # 第一次編譯約 8 分鐘；離線安裝檔加 --config src-tauri/tauri.offline.conf.json
cd ..
# 把安裝檔裡壓縮的資料完整解開，確認引擎（離線安裝檔再加上 WebView2）的每個檔案都在裡面、內容相同（不必實際安裝）。
# 主程式 tmig-desktop.exe 不列進去比對：Tauri 打包時在執行檔裡寫入安裝型態的標記，安裝檔裡的那一份與 target/release 的不同
uv run python deploy/windows/check_installer.py desktop/src-tauri/target/release/bundle/nsis/TmigDesktop_0.1.0_x64-setup.exe \
    desktop/engine/dist/tmig-engine   # 離線安裝檔再加 desktop/src-tauri/webview2-fixed
```

安裝檔在 `desktop/src-tauri/target/release/bundle/nsis/TmigDesktop_<版本>_x64-setup.exe`。建置的中間產物
（`desktop/src-tauri/target` 約 2 GB、`desktop/engine/dist`、`desktop/engine/build`）都不進版控，可以刪。安裝檔沒有程式碼簽章，
第一次執行時 Windows SmartScreen 會警告。不安裝也可以直接執行 `desktop/src-tauri/target/release/tmig-desktop.exe`
（引擎在同一個資料夾的 `engine/`）。

### 發布安裝檔

安裝檔超過 GitHub 單一檔案 100 MB 的上限，不進 git：建好之後放在這個 repo 的 GitHub Release（repo 目前是公開的，Release 誰都下載得到），tag 寫成
`desktop-v<版本>-<日期>`，指向建置時的 commit，說明寫上 SHA-256、內容的 commit、驗證過與還沒驗證的；還沒實際安裝
執行過的標成預先發行版（prerelease）。伺服器版的離線安裝檔（`deploy/windows/build.py`）也照同樣的方式放，
tag 寫成 `offline-v<版本>-<日期>` 時兩份放在同一個 Release：

```bash
gh release create desktop-v0.1.0-20261124 desktop/src-tauri/target/release/bundle/nsis/TmigDesktop_0.1.0_x64-setup.exe   --target <commit> --title "桌面版 0.1.0（2026-11-24）" --notes-file <說明> --prerelease
```

## 開發

```bash
# 只開發檢視器與引擎：瀏覽器中沒有外殼，選檔改成輸入完整路徑
uv run tmig desktop serve --workspace /tmp/tmig-ws --port 8765   # 印出權杖後開 http://127.0.0.1:8765/?token=<權杖>

# 外殼：以環境變數指定引擎的指令（不必先打包）
cd desktop && pnpm install
TMIG_ENGINE="uv run --project .. tmig" pnpm tauri dev

# 打包引擎與冒煙測試（Linux、Windows 都可以）
uv run --with pyinstaller pyinstaller desktop/engine/tmig-engine.spec \
    --distpath desktop/engine/dist --workpath desktop/engine/build --noconfirm
python desktop/engine/smoke.py desktop/engine/dist/tmig-engine/tmig-engine fixtures/superstore_demo/superstore_demo.twbx
```

在 Linux 上開發時，權杖存在設定資料夾的 `credentials.json`（權限 0600）；CI 在 Windows 上另外測試認證管理員。

外殼自己的指令（`pick_open_path`、`pick_save_path`）要在 `src-tauri/build.rs` 宣告、在
`src-tauri/capabilities/default.json` 允許：主視窗載入的是引擎的頁面（遠端網址），沒有允許的指令一律被擋下
（錯誤訊息為「not allowed」），新增指令時兩處都要加。打包後的引擎以 UTF-8 模式執行（`tmig-engine.spec`）。

確認與訊息：外殼的對話框外掛（tauri-plugin-dialog）會把頁面的 `window.confirm`、`window.alert` 換成原生的訊息方塊，
而且 `window.confirm` 變成非同步的（回傳 Promise）。所以前端一律用 `web/src/confirm.ts` 的 `confirmBox`（等結果），
不直接寫 `if (!window.confirm(…))`——Promise 是真值，那樣寫在外殼中等於沒有問就做了；capabilities 要允許
`dialog:allow-message`，否則訊息方塊出不來（`confirmBox` 這時當作取消）。`service/tests/test_desktop_viewer.py` 以與外殼
相同的非同步 `window.confirm` 測試，並檢查前端沒有直接呼叫 `window.confirm`。

Linux 上建置外殼需要 WebKitGTK 等開發套件（`libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev
libayatana-appindicator3-dev`）。
