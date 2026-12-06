# PyInstaller 規格：把本機引擎（tmig、tmig_service、相依套件與檢視器）打包成一個資料夾 tmig-engine/。
#
#   uv run --with pyinstaller pyinstaller desktop/engine/tmig-engine.spec \
#       --distpath desktop/engine/dist --workpath desktop/engine/build --noconfirm
#
# 資料夾形式（不是單一檔案）：啟動時不必先解壓縮，開啟桌面版比較快。
# 訂閱（playwright）、Spark 與測試用的套件不打包。
import importlib.util
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]  # noqa: F821（PyInstaller 提供 SPECPATH）
SKIPPED = ("subscriptions", ".tests")

datas = [
    (str(ROOT / "web" / "dist"), "web/dist"),
    # 地圖的地名資料與形狀（tmig.geo.DATA）
    (str(ROOT / "kernel" / "src" / "tmig" / "geo" / "data"), "tmig/geo/data"),
]
binaries = []
hiddenimports = []
# Hyper API 帶有 hyperd 與原生程式庫，全部帶上（萃取匯入 DuckDB 時用）
hyper_datas, hyper_binaries, hyper_imports = collect_all("tableauhyperapi")
datas += hyper_datas
binaries += hyper_binaries
hiddenimports += hyper_imports
# File Geodatabase、MapInfo 的 GDAL（pyogrio）與基準面轉換的 PROJ（pyproj）：原生程式庫與資料檔（proj.db 等）
for package in ("pyogrio", "pyproj"):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports
# 資料庫驅動中 PyInstaller 不會自動帶上的原生程式庫（離線的電腦上裝不了，安裝檔要帶齊；
# desktop/engine/smoke.py 逐一檢查）。沒有安裝這些驅動時略過（只開發檢視器時）。
#   Db2（ibm_db）：clidriver 整個資料夾；DLL 的搜尋路徑由執行期掛鉤 rthook_ibm_db.py 設定
#   Teradata（teradatasql）：呼叫時才以 ctypes 載入的 teradatasql.dll（其他平台的 .so、.dylib 不帶）
_clidriver = importlib.util.find_spec("clidriver")
_clidriver_dir = None
if _clidriver is not None and _clidriver.submodule_search_locations:
    _clidriver_dir = Path(list(_clidriver.submodule_search_locations)[0]).resolve()
    datas.append((str(_clidriver_dir), "clidriver"))
_teradata = importlib.util.find_spec("teradatasql")
if _teradata is not None and _teradata.origin:
    binaries.append((str(Path(_teradata.origin).parent / "teradatasql.dll"), "teradatasql"))
# 延遲匯入（函式內 import）與 SQLGlot 的方言、uvicorn 的協定實作
for package in ("tmig", "tmig_service", "sqlglot", "uvicorn"):
    hiddenimports += collect_submodules(
        package, filter=lambda name: not any(part in name for part in SKIPPED)
    )

a = Analysis(  # noqa: F821
    [str(ROOT / "desktop" / "engine" / "entry.py")],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    runtime_hooks=[str(ROOT / "desktop" / "engine" / "rthook_ibm_db.py")],
    excludes=[
        "playwright",
        "pyspark",
        "pytest",
        "tkinter",
        "tmig_service.subscriptions",
        # 沒有用到的 pyarrow 模組（原生程式庫在下面的 _UNUSED_PYARROW_DLLS 排除）
        "pyarrow.flight",
        "pyarrow._flight",
        "pyarrow.substrait",
        "pyarrow._substrait",
    ],
    noarchive=False,
)
if _clidriver_dir is not None:
    # 分析相依性時 PyInstaller 會把 clidriver\bin 的 DLL（DB2APP64.dll 等）另外複製到封裝的根目錄；在那裡找不到
    # 旁邊的組件資訊清單（IBM.DB2.*.manifest），載入時失敗（並列設定不正確）。只留 clidriver 資料夾中的那一份
    _root = str(_clidriver_dir).lower()
    a.binaries = [
        entry
        for entry in a.binaries
        if not (
            str(Path(entry[1]).resolve()).lower().startswith(_root)
            and not entry[0].replace("\\", "/").startswith("clidriver/")
        )
    ]


# 縮小封裝（安裝檔的容量）之一：執行時用不到的檔案不收——Cython 的原始檔與產生的 C、C／C++ 標頭、連結用的 .lib、
# 套件自己的測試（collect_all 與 pyarrow 的掛鉤會把套件資料夾裡的檔案全部收進來）
_UNUSED_PACKAGES = ("pyarrow", "pyogrio", "pyproj")
_UNUSED_SUFFIXES = (".c", ".cc", ".h", ".hpp", ".pyx", ".pxd", ".pxi", ".lib", ".cmake")
# pyarrow 的 Flight（RPC）與 Substrait（約 18 MiB）：平台與所有驅動都沒有用到——只有 pyarrow.flight、pyarrow.substrait
# 自己載入這幾個檔（Analysis 的 excludes 也排除了這兩個模組）。DLL 在 pyarrow\ 與根目錄各有一份，兩份都不收：
# 根目錄的留著的話，它載入的 arrow.dll 也得留在根目錄
_UNUSED_PYARROW_DLLS = ("arrow_flight.dll", "arrow_python_flight.dll", "arrow_substrait.dll")
_UNUSED_PYARROW_MODULES = ("_flight.", "_substrait.")


def _folder(dest):
    return tuple(dest.replace("\\", "/").split("/")[:-1])


def _unused(dest):
    folder = _folder(dest)
    name = dest.replace("\\", "/").split("/")[-1].lower()
    if name in _UNUSED_PYARROW_DLLS and folder in ((), ("pyarrow",)):
        return True
    if not folder or folder[0] not in _UNUSED_PACKAGES:
        return False
    if folder == ("pyarrow",) and name.startswith(_UNUSED_PYARROW_MODULES):
        return True
    return "tests" in folder or folder[1:2] == ("include",) or name.endswith(_UNUSED_SUFFIXES)


a.binaries = [entry for entry in a.binaries if not _unused(entry[0])]
a.datas = [entry for entry in a.datas if not _unused(entry[0])]


# 之二：同一個 DLL 收了兩份——掛鉤把套件的 DLL 收在套件的資料夾（pyarrow\、numpy.libs\、pyproj.libs\），分析相依性時
# 又在根目錄放一份（arrow.dll、OpenBLAS 等，約 85 MiB）。根目錄的那一份只有在「載入它的程式找不到套件資料夾裡的
# 那一份」時才需要，其餘不收。找得到的情況（Windows 載入 .pyd 時找它所在的資料夾與 os.add_dll_directory 加的路徑）：
#   - 載入它的 .pyd／DLL 與那一份在同一個資料夾（pyarrow\*.pyd → pyarrow\arrow.dll）
#   - 那一份在 <套件>.libs，載入它的在 <套件>\ 之下或 <套件>.libs 裡（delvewheel：套件的 __init__ 先把 .libs 加進搜尋路徑）
# 其他套件也載入同名的 DLL 時（msvcp140-<雜湊>.dll：GDAL、thrift、snowflake 都用 numpy.libs 的那個檔名）根目錄的要留著，
# 否則要看哪個套件先載入才找得到（desktop/engine/smoke.py 以獨立的程序逐一載入模組來檢查）
def _imported_dlls(path):
    """這個 PE 檔載入時要找的 DLL 的檔名（小寫），含延遲載入的。"""
    import pefile

    try:
        pe = pefile.PE(path, fast_load=True)
    except pefile.PEFormatError:
        return set()
    try:
        pe.parse_data_directories(
            directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ]
        )
        tables = getattr(pe, "DIRECTORY_ENTRY_IMPORT", []) + getattr(
            pe, "DIRECTORY_ENTRY_DELAY_IMPORT", []
        )
        return {table.dll.decode("ascii", "replace").lower() for table in tables}
    finally:
        pe.close()


def _reachable(importer, home):
    """在 importer 資料夾的 .pyd／DLL 找得到收在 home 資料夾的那一份嗎？"""
    if importer == home:
        return True
    package = home[0][: -len(".libs")] if len(home) == 1 and home[0].endswith(".libs") else None
    return package is not None and importer[:1] == (package,)


def _redundant_at_root(entries):
    """根目錄中不必收的重複 DLL：entries 是 (封裝內的位置, 來源, 類別)。"""
    homes = {}  # 來源 → 收在套件資料夾裡的那幾份所在的資料夾
    for dest, source, _kind in entries:
        if _folder(dest):
            homes.setdefault(os.path.normcase(os.path.realpath(source)), []).append(_folder(dest))
    candidates = {}  # 根目錄中重複的檔名（小寫）→ (來源, 套件資料夾裡那幾份所在的資料夾)
    for dest, source, _kind in entries:
        key = os.path.normcase(os.path.realpath(source))
        if not _folder(dest) and key in homes:
            candidates[dest.lower()] = (source, homes[key])
    needed = set()  # 根目錄的那一份要留著的
    for dest, source, _kind in entries:
        if dest.lower() in candidates or not dest.lower().endswith((".dll", ".pyd", ".exe")):
            continue
        for name in _imported_dlls(source) & candidates.keys():
            if not any(_reachable(_folder(dest), home) for home in candidates[name][1]):
                needed.add(name)
    # 留在根目錄的那一份自己載入的 DLL 也要在根目錄找得到
    pending = list(needed)
    while pending:
        for name in _imported_dlls(candidates[pending.pop()][0]) & candidates.keys():
            if name not in needed:
                needed.add(name)
                pending.append(name)
    return candidates.keys() - needed


if sys.platform == "win32":
    _redundant = _redundant_at_root([*a.binaries, *a.datas])
    a.binaries = [
        entry for entry in a.binaries if _folder(entry[0]) or entry[0].lower() not in _redundant
    ]
    print(f"根目錄不收的重複 DLL（{len(_redundant)} 個）：{', '.join(sorted(_redundant))}")
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    # UTF-8 模式（等同 python -X utf8）：Windows 的主控台與 open() 預設是系統碼頁（cp950、cp1252），
    # 中文訊息、未指定編碼的檔案在不同語系的電腦上結果會不同；外殼以 UTF-8 讀引擎的輸出
    [("X utf8", None, "OPTION")],
    exclude_binaries=True,
    name="tmig-engine",
    console=True,
    upx=False,
)
coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="tmig-engine",
)
