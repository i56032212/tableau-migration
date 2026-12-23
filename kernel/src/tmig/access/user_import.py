"""匯入使用者的 CSV：Tableau Server「Import Users」的檔案格式（CSV Import File Guidelines，
https://help.tableau.com/current/server/en-us/csvguidelines.htm ）。

- 沒有標題列，每一行一位使用者；UTF-8（可以有 BOM），逗號分隔
- 欄位依序是：使用者名稱、密碼、顯示名稱、授權等級（License level）、管理員等級（Administrator level）、
  發布權限（Publishing capability）、email。只有使用者名稱必填；後面的欄位可以整個省略，中間的留空
- 授權等級 Creator、Explorer、Viewer、Unlicensed；管理員等級 System、Site、None；發布權限 yes／true／1 或
  no／false／0。三欄合起來決定站台角色（``site_role``，文件的對照表）
- 使用者名稱：``網域\\名稱`` 或 ``名稱@網域`` 帶網域；名稱裡真的有 @ 時寫成 ``\\0x40``

這個平台沒有本機密碼（登入走公司的 SSO），密碼那一欄不讀進來：只記下這一行有沒有填，讓畫面可以說明沒有用到。

文件沒有寫明、這裡推定的：

- 三欄都沒填時不指定站台角色（``site_role`` 為 None）：新的使用者由呼叫的地方給預設值，已經有的使用者不動
- 只填了一部分時，沒填的授權等級當成 Unlicensed、管理員等級當成 None、發布權限當成 no
- System（Tableau 的伺服器管理員）：這個平台只有一個站台，當成站台管理員
- 對照表沒有列出的組合：管理員等級優先（Site 要 Creator 或 Explorer 的授權，否則這一行不匯入）；Creator 一律
  可以發布；Viewer、Unlicensed 不能發布
- 第一行的第一欄是 username 之類的字樣時當成標題列略過（Tableau 會把它當成一位使用者）
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass

COLUMNS = ("使用者名稱", "密碼", "顯示名稱", "授權等級", "管理員等級", "發布權限", "email")
LICENSES = {
    "creator": "Creator",
    "explorer": "Explorer",
    "viewer": "Viewer",
    "unlicensed": "Unlicensed",
}
ADMIN_LEVELS = {"system": "System", "site": "Site", "none": "None"}
YES = frozenset({"yes", "true", "1"})
NO = frozenset({"no", "false", "0"})
HEADERS = frozenset({"username", "user name", "user", "使用者名稱", "使用者", "帳號"})
"""第一行的第一欄是這些字樣時當成標題列。"""
ESCAPED_AT = "\\0x40"
MAX_LINES = 20_000
"""一次最多匯入的行數（文件沒有寫上限；防止誤傳很大的檔案）。"""


class UserImportError(ValueError):
    """整個檔案讀不了（編碼不對、不是 CSV、太多行）。"""


@dataclass(frozen=True)
class ImportLine:
    """檔案裡的一行。problem 不是 None 時這一行不能匯入（其他欄位可能是空的）。"""

    number: int
    """在檔案裡的行號（從 1 起算，空白行也算）。"""
    name: str = ""
    domain: str | None = None
    full_name: str | None = None
    email: str | None = None
    site_role: str | None = None
    """站台角色；None 表示檔案沒有指定（三欄都沒填）。"""
    password: bool = False
    """這一行填了密碼（沒有讀進來，只用來說明）。"""
    problem: str | None = None


@dataclass(frozen=True)
class ImportFile:
    lines: list[ImportLine]
    header: bool = False
    """第一行是標題列，已經略過。"""


def decode(content: bytes) -> str:
    """檔案的位元組 → 文字。只接受 UTF-8（有沒有 BOM 都可以），與 Tableau 相同；Excel 直接另存的 CSV 在繁體中文
    的 Windows 上是 Big5，要另存成「CSV UTF-8」。"""
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UserImportError(
            "檔案不是 UTF-8 編碼（Excel 另存新檔時選「CSV UTF-8（逗號分隔）」，不要選一般的 CSV）"
        ) from exc


def site_role(license_level: str, admin_level: str, publisher: str) -> str | None:
    """授權等級、管理員等級、發布權限 → 站台角色；三欄都是空的回傳 None。值不正確時拋出 ValueError。"""
    raw = (license_level.strip(), admin_level.strip(), publisher.strip())
    if not any(raw):
        return None
    licensed = LICENSES.get(raw[0].casefold()) if raw[0] else "Unlicensed"
    if licensed is None:
        raise ValueError(f"授權等級「{raw[0]}」不正確（Creator、Explorer、Viewer 或 Unlicensed）")
    admin = ADMIN_LEVELS.get(raw[1].casefold()) if raw[1] else "None"
    if admin is None:
        raise ValueError(f"管理員等級「{raw[1]}」不正確（System、Site 或 None）")
    flag = raw[2].casefold()
    if flag and flag not in YES and flag not in NO:
        raise ValueError(f"發布權限「{raw[2]}」不正確（yes 或 no）")
    publish = flag in YES
    if admin == "System":
        return "SiteAdministratorExplorer" if licensed == "Explorer" else "SiteAdministratorCreator"
    if admin == "Site":
        if licensed == "Creator":
            return "SiteAdministratorCreator"
        if licensed == "Explorer":
            return "SiteAdministratorExplorer"
        raise ValueError("站台管理員（管理員等級 Site）的授權等級要是 Creator 或 Explorer")
    if licensed == "Explorer":
        return "ExplorerCanPublish" if publish else "Explorer"
    return licensed


def split_username(raw: str) -> tuple[str, str | None]:
    """使用者名稱欄 →（名稱, 網域）：``網域\\名稱``、``名稱@網域``；``\\0x40`` 是名稱裡的 @。"""
    text = raw.strip()
    marker = "\x00"
    text = text.replace(ESCAPED_AT, marker)
    domain: str | None = None
    if "\\" in text:
        domain, text = text.split("\\", 1)
    elif "@" in text:
        text, domain = text.rsplit("@", 1)
    name = text.replace(marker, "@").strip()
    domain = domain.replace(marker, "@").strip() if domain is not None else None
    return name, (domain or None)


def _line(number: int, cells: list[str]) -> ImportLine:
    cells = [c.strip() for c in cells]
    if any(cells[len(COLUMNS) :]):
        return ImportLine(
            number,
            name=cells[0],
            problem=f"欄位太多：最多 {len(COLUMNS)} 欄（{'、'.join(COLUMNS)}）",
        )
    cells = (cells + [""] * len(COLUMNS))[: len(COLUMNS)]
    raw_name, password, full_name, license_level, admin_level, publisher, email = cells
    if not raw_name:
        return ImportLine(number, password=bool(password), problem="沒有使用者名稱")
    name, domain = split_username(raw_name)
    if not name:
        return ImportLine(number, name=raw_name, password=bool(password), problem="沒有使用者名稱")
    try:
        role = site_role(license_level, admin_level, publisher)
    except ValueError as exc:
        return ImportLine(
            number, name=name, domain=domain, password=bool(password), problem=str(exc)
        )
    return ImportLine(
        number,
        name=name,
        domain=domain,
        full_name=full_name or None,
        email=email or None,
        site_role=role,
        password=bool(password),
    )


def parse(text: str) -> ImportFile:
    """CSV 的文字 → 每一行的使用者（空白行略過）。讀不了的檔案拋出 UserImportError；個別的行有問題時記在
    那一行的 problem。"""
    if "\x00" in text:
        raise UserImportError("檔案不是文字檔（要 UTF-8 編碼的 .csv）")
    lines: list[ImportLine] = []
    header = False
    try:
        for cells in (reader := csv.reader(io.StringIO(text, newline=""))):
            if not any(c.strip() for c in cells):
                continue
            if not lines and not header and cells[0].strip().casefold() in HEADERS:
                header = True
                continue
            if len(lines) >= MAX_LINES:
                raise UserImportError(f"檔案超過 {MAX_LINES} 行，請分成幾個檔案匯入")
            lines.append(_line(reader.line_num, cells))
    except csv.Error as exc:
        raise UserImportError(f"檔案不是正確的 CSV：{exc}") from exc
    if not lines:
        raise UserImportError("檔案裡沒有使用者")
    return ImportFile(lines, header)


__all__ = [
    "COLUMNS",
    "MAX_LINES",
    "ImportFile",
    "ImportLine",
    "UserImportError",
    "decode",
    "parse",
    "site_role",
    "split_username",
]
