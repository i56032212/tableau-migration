"""檢查 NSIS 安裝檔的內容：把安裝檔裡壓縮的資料完整解開，確認來源資料夾的每個檔案都在裡面、內容相同。

    uv run python deploy/windows/check_installer.py <安裝檔> <來源資料夾或檔案>…

不必實際安裝就能確認安裝檔沒有少檔案、壓縮的資料解得開（改了壓縮設定或安裝內容之後）。伺服器版的
deploy/windows/build.py 打包後會自動檢查；桌面版見 desktop/README.md。

只認得整體壓縮的 LZMA（`SetCompressor /SOLID lzma`：Tauri 的 NSIS 範本與 installer.nsi 都是）。安裝檔的結構：
執行檔的本體之後（512 位元組的倍數處）是 firstheader（旗標、0xDEADBEEF、「NullsoftInst」、標頭的長度、
之後所有資料的長度），接著是一個 LZMA 資料流（5 位元組的參數，沒有長度欄位，以結束記號收尾）；解開後依序是
「4 位元組的長度＋內容」：第一項是安裝程式的標頭，其後每個檔案一項（內容相同的檔案只存一份）。只檢查檔案的
內容，不檢查安裝後的路徑。
"""

from __future__ import annotations

import argparse
import hashlib
import lzma
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

SIGNATURE = b"\xef\xbe\xad\xdeNullsoftInst"
FIRST_HEADER = 28


class InstallerError(RuntimeError):
    pass


@dataclass
class Payload:
    dict_size: int
    """LZMA 的字典大小（位元組）；解壓縮時要用這麼多記憶體。"""
    unpacked: int = 0
    """解開後的位元組數（含每一項前面的長度）。"""
    items: dict[bytes, int] = field(default_factory=dict)
    """每一項內容的 SHA-256 → 長度（第一項是安裝程式的標頭）。"""


def _first_header(data: Path) -> tuple[int, int]:
    """firstheader 的位置與其後所有資料的長度（含 firstheader 本身與檔尾的 CRC）。"""
    with data.open("rb") as f:
        offset = 0
        while True:
            f.seek(offset)
            head = f.read(FIRST_HEADER)
            if len(head) < FIRST_HEADER:
                raise InstallerError(f"{data.name} 不是 NSIS 安裝檔（找不到標頭）")
            if head[4:20] == SIGNATURE:
                return offset, struct.unpack("<I", head[24:28])[0]
            offset += 512


def read_payload(installer: Path) -> Payload:
    """解開安裝檔裡壓縮的資料，算出每一項的雜湊。資料流不完整或損壞時拋出 InstallerError。"""
    offset, following = _first_header(installer)
    with installer.open("rb") as f:
        f.seek(offset + FIRST_HEADER)
        props = f.read(5)
        # 整體壓縮的 LZMA 以參數開頭：lc=3、lp=0、pb=2（0x5D）與字典大小（64 KiB 的倍數），資料流的第一個位元組是 0。
        # 逐檔壓縮或其他壓縮法時這裡是第一項的長度
        solid = (
            len(props) == 5 and props[0] == 0x5D and props[1:3] == b"\0\0" and f.read(1) == b"\0"
        )
        if not solid:
            raise InstallerError(
                f"{installer.name} 不是整體壓縮的 LZMA（SetCompressor /SOLID lzma）"
            )
        f.seek(offset + FIRST_HEADER + len(props))
        payload = Payload(dict_size=struct.unpack("<I", props[1:])[0])
        decoder = lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW,
            filters=[
                {"id": lzma.FILTER_LZMA1, "dict_size": payload.dict_size, "lc": 3, "lp": 0, "pb": 2}
            ],
        )
        remaining = following - FIRST_HEADER - len(props)
        buffer = bytearray()
        left: int | None = None  # 目前這一項還沒讀到的位元組數；None 表示接下來是長度
        length = 0
        digest = hashlib.sha256()
        try:
            while remaining > 0 and not decoder.eof:
                chunk = f.read(min(1 << 22, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                unpacked = decoder.decompress(chunk)
                payload.unpacked += len(unpacked)
                buffer += unpacked
                while True:
                    if left is None:
                        if len(buffer) < 4:
                            break
                        length = left = struct.unpack("<I", buffer[:4])[0] & 0x7FFFFFFF
                        del buffer[:4]
                        digest = hashlib.sha256()
                    take = min(left, len(buffer))
                    digest.update(memoryview(buffer)[:take])
                    del buffer[:take]
                    left -= take
                    if left:
                        break
                    payload.items[digest.digest()] = length
                    left = None
        except lzma.LZMAError as exc:
            raise InstallerError(f"{installer.name} 壓縮的資料損壞：{exc}") from exc
    if not decoder.eof or left is not None or buffer:
        raise InstallerError(f"{installer.name} 壓縮的資料不完整（檔案被截斷？）")
    return payload


def _files(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    if not source.is_dir():
        raise InstallerError(f"找不到 {source}")
    return sorted(p for p in source.rglob("*") if p.is_file())


def missing_files(payload: Payload, sources: list[Path]) -> tuple[int, list[Path]]:
    """來源的檔案數，以及不在安裝檔裡（或內容不同）的檔案。空檔案沒有內容可比，不算。"""
    missing: list[Path] = []
    count = 0
    for source in sources:
        for file in _files(source):
            count += 1
            if file.stat().st_size == 0:
                continue
            with file.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").digest()
            if payload.items.get(digest) != file.stat().st_size:
                missing.append(file)
    return count, missing


def check(installer: Path, sources: list[Path]) -> list[Path]:
    """印出安裝檔的摘要，回傳不在安裝檔裡的來源檔案。"""
    payload = read_payload(installer)
    print(
        f"{installer.name}：{installer.stat().st_size / 2**20:.1f} MiB，"
        f"解開後 {payload.unpacked / 2**20:.1f} MiB、{len(payload.items) - 1} 個不同內容的檔案，"
        f"LZMA 字典 {payload.dict_size / 2**20:.0f} MiB"
    )
    count, missing = missing_files(payload, sources)
    if sources:
        print(f"來源的 {count} 個檔案中，{count - len(missing)} 個在安裝檔裡而且內容相同")
    return missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("installer", type=Path, help="NSIS 安裝檔")
    parser.add_argument("sources", type=Path, nargs="*", help="安裝內容的來源資料夾或檔案")
    args = parser.parse_args(argv)
    try:
        missing = check(args.installer, args.sources)
    except InstallerError as exc:
        print(f"失敗：{exc}", file=sys.stderr)
        return 1
    for file in missing[:50]:
        print(f"不在安裝檔裡或內容不同：{file}", file=sys.stderr)
    if missing:
        print(f"失敗：{len(missing)} 個檔案不在安裝檔裡", file=sys.stderr)
        return 1
    print("通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
