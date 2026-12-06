"""伺服器版的 Windows 安裝檔（deploy/windows）：預設的 server.toml 與安裝程式的一致性。

實際的建置、冒煙測試與安裝在 Windows 上以 deploy/windows/build.py 進行（見 README「伺服器的安裝（Windows）」）；
服務主程式（Rust）的單元測試是 deploy/windows/host 的 cargo test。
"""

from __future__ import annotations

import importlib.util
import random
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

from tmig.cli import build_parser

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "deploy" / "windows"
DATA = r"C:\ProgramData\TmigServer"
INSTALL = r"C:\Program Files\TmigServer"


def _processes() -> list[dict[str, object]]:
    config = tomllib.loads((HERE / "server.toml").read_text(encoding="utf-8"))
    assert set(config) <= {"environment", "process"}
    return config["process"]


def _args(process: dict[str, object]) -> list[str]:
    args = process["args"]
    assert isinstance(args, list)
    return [str(a).replace("{data}", DATA).replace("{install}", INSTALL) for a in args]


@pytest.mark.parametrize("name", ["server", "scheduler"])
def test_default_processes_are_valid_tmig_commands(name: str) -> None:
    """預設的每個程序都是 tmig 認得的指令（參數改名時這裡會失敗）。"""
    process = next(p for p in _processes() if p["name"] == name)
    namespace = build_parser().parse_args(_args(process))
    assert namespace.handler is not None
    assert Path(str(namespace.fixtures)) == Path(DATA) / "workbooks"
    assert Path(str(namespace.store)) == Path(DATA) / "store"


def test_server_listens_only_locally_and_scheduler_is_off_by_default() -> None:
    """沒有設定身分驗證時連得到的人都能看所有的報表：預設只接受本機的連線，排程器預設不啟動。"""
    processes = {str(p["name"]): p for p in _processes()}
    server = build_parser().parse_args(_args(processes["server"]))
    assert server.host == "127.0.0.1"
    assert server.auth is None
    assert Path(str(server.usage_dir)) == Path(DATA) / "usage"
    assert processes["server"].get("enabled", True) is True
    assert processes["scheduler"].get("enabled") is False


def _build_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("deploy_windows_build", HERE / "build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_uninstaller_removes_everything_the_build_installs() -> None:
    script = (HERE / "installer.nsi").read_text(encoding="utf-8")
    uninstall = script[script.index('Section "Uninstall"') :]
    removed = set(re.findall(r'(?:RMDir /r|Delete) "\$INSTDIR[\\/]([^"\\/]+)"', uninstall))
    installed = set(_build_module().INSTALLED)
    assert installed <= removed, installed - removed
    # 升級時先刪掉的資料夾（避免留下舊版的套件）也都是安裝的內容
    install = script[: script.index('Section "Uninstall"')]
    replaced = set(re.findall(r'RMDir /r "\$INSTDIR[\\/]([^"\\/]+)"', install))
    assert replaced == {name for name in installed if "." not in name}


def test_command_wrapper_sets_the_same_locations_as_the_service() -> None:
    """tmig.cmd 與服務主程式給的檢視器、Chromium 位置相同（指令列執行訂閱時也找得到）。"""
    command = _build_module().CMD
    host = (HERE / "host" / "src" / "config.rs").read_text(encoding="utf-8")
    for variable in ("TMIG_WEB_DIST", "PLAYWRIGHT_BROWSERS_PATH", "PYTHONUTF8", "PYTHONNOUSERSITE"):
        assert f"{variable}=" in command
        assert f'"{variable}"' in host
    assert command.isascii()  # cmd.exe 以系統碼頁讀批次檔


def test_prune_unused_removes_tests_and_sources_but_keeps_runtime_files(tmp_path: Path) -> None:
    """縮小安裝檔：套件自己的測試、原始檔與標頭、連結用的程式庫不放進去；執行時要用的（.py、.pyd、DLL、資料檔、
    numpy.testing 這類不叫 tests 的模組，以及沒有列出的套件）都留著。"""
    build = _build_module()
    home = tmp_path / "python"
    site = home / "Lib" / "site-packages"
    kept = [
        "python.exe",
        "Lib/os.py",
        "Lib/site-packages/pip/__init__.py",
        "Lib/site-packages/numpy/__init__.py",
        "Lib/site-packages/numpy/testing/__init__.py",
        "Lib/site-packages/numpy/_core/_multiarray_umath.cp312-win_amd64.pyd",
        "Lib/site-packages/pandas/_testing/__init__.py",
        "Lib/site-packages/pyarrow/arrow.dll",
        "Lib/site-packages/pyarrow/lib.cp312-win_amd64.pyd",
        "Lib/site-packages/pyproj/proj_dir/share/proj/proj.db",
        "Lib/site-packages/pyogrio/gdal_data/gdalvrt.xsd",
        "Lib/site-packages/clidriver/include/sqlcli.h",  # 沒有列出的套件不動
        "Lib/site-packages/cffi/_cffi_include.h",
        "Lib/site-packages/sqlglot/tests/helpers.py",
    ]
    removed = [
        "include/Python.h",
        "libs/python312.lib",
        "Lib/ensurepip/_bundled/pip-25.0-py3-none-any.whl",
        "Lib/site-packages/Crypto/SelfTest/__main__.py",
        "Lib/site-packages/ibm_db_tests/test_001.py",
        "Lib/site-packages/numpy/tests/test_public_api.py",
        "Lib/site-packages/numpy/_core/tests/data/recarray.npy",
        "Lib/site-packages/numpy/_core/include/numpy/arrayobject.h",
        "Lib/site-packages/pandas/tests/frame/test_api.py",
        "Lib/site-packages/pandas/_libs/lib.cp312-win_amd64.lib",
        "Lib/site-packages/pyarrow/include/arrow/api.h",
        "Lib/site-packages/pyarrow/arrow.lib",
        "Lib/site-packages/pyarrow/lib.pyx",
        "Lib/site-packages/pyarrow/includes/libarrow.pxd",
        "Lib/site-packages/pyarrow/tests/test_array.py",
        "Lib/site-packages/pyproj/_crs.c",
        "Lib/site-packages/pyogrio/tests/fixtures/test.gpkg",
        "Lib/site-packages/psycopg_binary/_psycopg.c",
        "Lib/site-packages/snowflake/connector/nanoarrow_cpp/ArrowIterator/nanoarrow.h",
    ]
    for relative in [*kept, *removed]:
        file = home / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"x" * 10)

    size = build.prune_unused(home)

    assert size == 10 * len(removed)
    assert [r for r in kept if not (home / r).is_file()] == []
    assert [r for r in removed if (home / r).exists()] == []
    assert not (site / "numpy" / "_core" / "tests").exists()
    assert not (home / "include").exists()


def _check_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "deploy_windows_check_installer", HERE / "check_installer.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass 要從 sys.modules 找到自己的模組
    spec.loader.exec_module(module)
    return module


def _make_installer(tmp_path: Path, source: Path, compressor: str) -> Path:
    try:
        makensis = _build_module().makensis()
    except SystemExit:
        pytest.skip("這台電腦沒有 NSIS（makensis）")
    installer = tmp_path / f"setup-{len(list(tmp_path.glob('setup-*')))}.exe"
    script = tmp_path / "test.nsi"
    script.write_text(
        "\n".join(
            [
                "Unicode true",
                compressor,
                f'OutFile "{installer}"',
                'InstallDir "$TEMP\\tmig-check-installer-test"',
                "Section",
                '  SetOutPath "$INSTDIR"',
                f'  File /r "{source}\\*.*"',
                "SectionEnd",
            ]
        ),
        encoding="utf-8",
    )
    subprocess.run(
        [str(makensis), "/V1", "/INPUTCHARSET", "UTF8", str(script)], check=True, timeout=300
    )
    return installer


@pytest.mark.skipif(sys.platform != "win32", reason="NSIS 的編譯器只在 Windows 上")
def test_check_installer_finds_every_source_file_in_the_installer(tmp_path: Path) -> None:
    """不必安裝就能檢查安裝檔：壓縮的資料解得開、來源的每個檔案都在裡面；少了、改了的檔案與截斷的安裝檔都抓得到。"""
    check = _check_module()
    source = tmp_path / "source"
    (source / "sub").mkdir(parents=True)
    (source / "說明.txt").write_text("報表平台\n" * 100, encoding="utf-8")
    (source / "sub" / "data.bin").write_bytes(random.Random(7).randbytes(300_000))
    (source / "sub" / "copy.bin").write_bytes((source / "sub" / "data.bin").read_bytes())
    (source / "empty").write_bytes(b"")
    installer = _make_installer(
        tmp_path, source, "SetCompressor /SOLID lzma\nSetCompressorDictSize 16"
    )

    payload = check.read_payload(installer)
    assert payload.dict_size == 16 << 20
    # 第一項是安裝程式的標頭；內容相同的兩個檔案只存一份，空檔案不算
    assert sorted(payload.items.values())[-1] == 300_000
    assert check.missing_files(payload, [source]) == (4, [])
    assert check.main([str(installer), str(source)]) == 0

    (source / "說明.txt").write_text("改過的內容", encoding="utf-8")
    (source / "sub" / "new.bin").write_bytes(b"\x01" * 5000)
    count, missing = check.missing_files(payload, [source])
    assert count == 5
    assert sorted(p.name for p in missing) == ["new.bin", "說明.txt"]
    assert check.main([str(installer), str(source)]) == 1

    truncated = tmp_path / "truncated.exe"
    truncated.write_bytes(installer.read_bytes()[:-2000])
    with pytest.raises(check.InstallerError, match="不完整"):
        check.read_payload(truncated)
    with pytest.raises(check.InstallerError, match="不是 NSIS 安裝檔"):
        check.read_payload(source / "sub" / "data.bin")
    # 逐檔壓縮的安裝檔不是這個工具認得的格式：照實說，不當成通過
    plain = _make_installer(tmp_path, source, "SetCompressor lzma")
    with pytest.raises(check.InstallerError, match="不是整體壓縮"):
        check.read_payload(plain)


def _smoke_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("deploy_windows_smoke", HERE / "smoke.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smoke_compares_raw_numbers_with_a_tolerance() -> None:
    """2026-11-25 安裝後的查詢：顯示的值相同，原始值差在第 16 位有效數字（DuckDB 平行加總的順序）。"""
    same_table = _smoke_module().same_table
    table = {
        "headers": ["Region", "Sales"],
        "rows": [["East", "208,291"]],
        "raw": [["East", "208291.20399999985"]],
    }
    assert same_table(table, {**table, "raw": [["East", "208291.20399999982"]]})
    assert not same_table(table, {**table, "raw": [["East", "208291.3"]]})
    assert not same_table(table, {**table, "raw": [["West", "208291.20399999985"]]})
    assert not same_table(table, {**table, "rows": [["East", "208,292"]]})
